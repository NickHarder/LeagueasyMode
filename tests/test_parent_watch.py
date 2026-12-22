"""The engine stops by itself when the app that started it is gone."""

import asyncio
import contextlib
import datetime
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest
from aiohttp import web

from game_payloads import all_game_data
from leagueasymode import cli
from leagueasymode.config import Settings
from leagueasymode.parent_watch import is_reader_gone, stop_when_reader_is_gone
from leagueasymode.recording.file_format import RecordingEnded
from leagueasymode.recording.reader import iter_recording_lines
from local_servers import serve, unused_local_url

# How long to wait for what another process does, which on a machine with far more to do than it has
# cores takes many times as long: with 36 busy processes on the one core of this test, 25 seconds
# for the engine to start and 9 to exit, 7 of them after its last line in the log.
PATIENCE_SECONDS: Final = 120
# How soon after the app's death the engine has stopped, by its own log, so its exit not counted.
MOST_SECONDS_TO_STOP: Final = 10
LOG_TIME_FORMAT: Final = "%Y-%m-%d %H:%M:%S,%f"
# The app, as a process of its own: it starts the engine the way the macOS app does (the
# engine's output on a pipe the app reads, its log on the app's standard error), says which
# process the engine is, passes on the overlay's address, and then lives until it is killed.
APP_STAND_IN: Final = """
import subprocess, sys, time

engine_process = subprocess.Popen(
    [sys.executable, "-c", "from leagueasymode.cli import main; raise SystemExit(main(['run']))"],
    stdout=subprocess.PIPE,
    text=True,
)
print(engine_process.pid, flush=True)
print(engine_process.stdout.readline().strip(), flush=True)
time.sleep(600)
"""
# The engine as the app starts it, and the same with the app's death not yet noticed: the watch
# looks once a second, so the app can go between a look and the overlay's announcement.
STARTING_ENGINE: Final = """
from leagueasymode.cli import main
raise SystemExit(main(["run"]))
"""
STARTING_ENGINE_BETWEEN_TWO_LOOKS: Final = """
import asyncio
from leagueasymode import cli

async def see_nothing_yet(stop_requested):
    await asyncio.sleep(600)

cli.stop_when_reader_is_gone = see_nothing_yet
raise SystemExit(cli.main(["run"]))
"""


def logged_at(engine_log: str, message: str) -> datetime.datetime:
    """When the engine logged the line that ends with a message."""
    line = next(line for line in engine_log.splitlines() if line.endswith(message))
    return datetime.datetime.strptime(" ".join(line.split()[:2]), LOG_TIME_FORMAT)


def test_a_pipe_whose_reader_closed_is_seen_and_an_open_one_is_not() -> None:
    read_descriptor, write_descriptor = os.pipe()
    try:
        assert not is_reader_gone(write_descriptor)
        os.close(read_descriptor)
        assert is_reader_gone(write_descriptor)
    finally:
        os.close(write_descriptor)


async def test_output_that_is_no_pipe_is_not_watched(tmp_path: Path) -> None:
    stop_requested = asyncio.Event()
    with (tmp_path / "output.txt").open("w") as output_file:
        # Returns at once, asking for nothing: a file or a terminal has no reader to lose.
        await asyncio.wait_for(
            stop_when_reader_is_gone(
                stop_requested, output_file.fileno(), check_interval_seconds=0.01
            ),
            timeout=5,
        )
    assert not stop_requested.is_set()


async def test_a_stop_is_asked_once_the_pipes_reader_is_gone() -> None:
    read_descriptor, write_descriptor = os.pipe()
    stop_requested = asyncio.Event()
    try:
        watch = asyncio.create_task(
            stop_when_reader_is_gone(stop_requested, write_descriptor, check_interval_seconds=0.01)
        )
        await asyncio.sleep(0.1)
        assert not stop_requested.is_set()
        os.close(read_descriptor)
        await asyncio.wait_for(watch, timeout=5)
    finally:
        os.close(write_descriptor)
    assert stop_requested.is_set()


async def test_the_engine_closes_its_recording_and_exits_when_its_app_is_killed(
    tmp_path: Path,
) -> None:
    game = web.Application()

    async def answer(_request: web.Request) -> web.Response:
        return web.json_response(all_game_data(60.0))

    game.router.add_get("/liveclientdata/allgamedata", answer)
    recordings_directory = tmp_path / "recordings"
    async with serve(game) as game_url:
        engine_environment = {
            **os.environ,
            "HOME": str(tmp_path),
            "LEAGUEASYMODE_GAME_API_BASE_URL": game_url,
            "LEAGUEASYMODE_LEAGUE_CLIENT_BASE_URL": game_url,
            "LEAGUEASYMODE_GITHUB_API_BASE_URL": unused_local_url(),
            "LEAGUEASYMODE_POLL_INTERVAL_SECONDS": "0.05",
            "LEAGUEASYMODE_DOWNLOAD_PATCH_STATS": "False",
            "LEAGUEASYMODE_PATCH_DATA_DIRECTORY": str(tmp_path / "patch-data"),
            "LEAGUEASYMODE_RECORDINGS_DIRECTORY": str(recordings_directory),
        }
        app_process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            APP_STAND_IN,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=engine_environment,
        )
        assert app_process.stdout is not None
        engine_process_id = int(
            await asyncio.wait_for(app_process.stdout.readline(), timeout=PATIENCE_SECONDS)
        )
        try:
            announcement = await asyncio.wait_for(
                app_process.stdout.readline(), timeout=PATIENCE_SECONDS
            )
            assert announcement.startswith(b"LEAGUEASYMODE_OVERLAY_URL=http://127.0.0.1:")
            for _ in range(PATIENCE_SECONDS * 20):
                if list(recordings_directory.glob("*.jsonl")):
                    break
                await asyncio.sleep(0.05)
            assert list(recordings_directory.glob("*.jsonl"))
            killed_at = datetime.datetime.now()
            app_process.send_signal(signal.SIGKILL)
            # The engine's log is on the app's standard error, which stays open for as long as
            # the engine lives: its end is the engine's exit.
            _, log_bytes = await asyncio.wait_for(
                app_process.communicate(), timeout=PATIENCE_SECONDS
            )
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.kill(engine_process_id, signal.SIGKILL)
            with contextlib.suppress(ProcessLookupError):
                app_process.kill()
    engine_log = log_bytes.decode()
    assert "the app that started the engine is gone" in engine_log
    seconds_to_stop = (logged_at(engine_log, " INFO stopped") - killed_at).total_seconds()
    assert seconds_to_stop < MOST_SECONDS_TO_STOP
    assert list(recordings_directory.glob("*.jsonl")) == []
    recordings = list(recordings_directory.glob("*.jsonl.xz"))
    assert len(recordings) == 1
    last_line = list(iter_recording_lines(recordings[0]))[-1]
    assert isinstance(last_line, RecordingEnded)
    assert last_line.reason == "recording stopped"


@pytest.mark.parametrize(
    ("engine_script", "unbuffered"),
    [
        pytest.param(STARTING_ENGINE, "", id="the watch sees it first"),
        # The announcement fails when it is flushed or, with nothing kept back, when written.
        pytest.param(STARTING_ENGINE_BETWEEN_TWO_LOOKS, "", id="the flush sees it first"),
        pytest.param(STARTING_ENGINE_BETWEEN_TWO_LOOKS, "1", id="the write sees it first"),
    ],
)
def test_an_app_that_quits_while_its_engine_starts_is_no_crash(
    tmp_path: Path, engine_script: str, unbuffered: str
) -> None:
    recordings_directory = tmp_path / "recordings"
    read_descriptor, write_descriptor = os.pipe()
    os.close(read_descriptor)
    try:
        engine = subprocess.run(  # noqa: S603  the test's own interpreter and script
            [sys.executable, "-c", engine_script],
            stdout=write_descriptor,
            stderr=subprocess.PIPE,
            env={
                **os.environ,
                "HOME": str(tmp_path),
                "PYTHONUNBUFFERED": unbuffered,
                "LEAGUEASYMODE_GAME_API_BASE_URL": unused_local_url(),
                "LEAGUEASYMODE_LEAGUE_CLIENT_BASE_URL": unused_local_url(),
                "LEAGUEASYMODE_GITHUB_API_BASE_URL": unused_local_url(),
                "LEAGUEASYMODE_DOWNLOAD_PATCH_STATS": "False",
                "LEAGUEASYMODE_PATCH_DATA_DIRECTORY": str(tmp_path / "patch-data"),
                "LEAGUEASYMODE_RECORDINGS_DIRECTORY": str(recordings_directory),
            },
            text=True,
            timeout=PATIENCE_SECONDS,
            check=False,
        )
    finally:
        os.close(write_descriptor)
    assert "the app that started the engine is gone" in engine.stderr
    assert engine.stderr.rstrip().endswith("stopped")
    assert "BrokenPipeError" not in engine.stderr
    assert engine.returncode == 0
    assert list(recordings_directory.rglob("crash-*.json")) == []


async def test_the_overlay_is_not_announced_once_a_stop_is_requested(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(
        game_api_base_url=unused_local_url(),
        league_client_base_url=unused_local_url(),
        download_patch_stats=False,
        patch_data_directory=tmp_path / "patch-data",
        recordings_directory=tmp_path / "recordings",
        send_games_to="",
    )
    stop_requested = asyncio.Event()
    stop_requested.set()
    await asyncio.wait_for(cli._run_watched(settings, stop_requested, ()), timeout=30)
    assert capsys.readouterr().out == ""
