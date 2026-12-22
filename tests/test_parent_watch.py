"""The engine stops by itself when the app that started it is gone."""

import asyncio
import contextlib
import os
import signal
import sys
from pathlib import Path
from typing import Final

from aiohttp import web

from game_payloads import all_game_data
from leagueasymode.parent_watch import is_reader_gone, stop_when_reader_is_gone
from leagueasymode.recording.file_format import RecordingEnded
from leagueasymode.recording.reader import iter_recording_lines
from local_servers import serve, unused_local_url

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
        engine_process_id = int(await asyncio.wait_for(app_process.stdout.readline(), timeout=30))
        try:
            announcement = await asyncio.wait_for(app_process.stdout.readline(), timeout=30)
            assert announcement.startswith(b"LEAGUEASYMODE_OVERLAY_URL=http://127.0.0.1:")
            for _ in range(200):
                if list(recordings_directory.glob("*.jsonl")):
                    break
                await asyncio.sleep(0.05)
            assert list(recordings_directory.glob("*.jsonl"))
            app_process.send_signal(signal.SIGKILL)
            # The engine's log is on the app's standard error, which stays open for as long as
            # the engine lives: its end is the engine's exit.
            _, engine_log = await asyncio.wait_for(app_process.communicate(), timeout=10)
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.kill(engine_process_id, signal.SIGKILL)
            with contextlib.suppress(ProcessLookupError):
                app_process.kill()
    assert b"the app that started the engine is gone" in engine_log
    assert list(recordings_directory.glob("*.jsonl")) == []
    recordings = list(recordings_directory.glob("*.jsonl.xz"))
    assert len(recordings) == 1
    last_line = list(iter_recording_lines(recordings[0]))[-1]
    assert isinstance(last_line, RecordingEnded)
    assert last_line.reason == "recording stopped"
