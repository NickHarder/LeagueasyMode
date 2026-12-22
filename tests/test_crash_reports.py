"""Crash reports: what went wrong in the engine, with nothing of the game in it."""

import asyncio
import datetime
import itertools
import json
import lzma
import traceback
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from aiohttp import web

from game_payloads import all_game_data
from leagueasymode import cli, crash_reports, engine
from leagueasymode.config import Settings
from leagueasymode.crash_reports import (
    CRASH_REPORTS_FOLDER,
    ErrorReporter,
    code_frames,
    crash_report,
    keep_running,
)
from leagueasymode.engine import OverlayEngine
from leagueasymode.engine_status import EngineStatus, StatusBoard
from leagueasymode.game_api import GameApiClient
from leagueasymode.recording.reader import iter_recording_lines
from leagueasymode.recording.sender import finish_interrupted_recordings
from local_servers import serve
from test_anonymize import write_source_recording

NOW: Final = datetime.datetime(2026, 10, 28, 2, 30, tzinfo=datetime.UTC)
PLAYER_NAME: Final = "Shadow Step"


def a_raised_error() -> KeyError:
    try:
        raise KeyError(PLAYER_NAME)
    except KeyError as error:
        return error


def test_the_frames_name_the_code_and_no_folder_of_the_player() -> None:
    frames = [
        traceback.FrameSummary(
            "/Users/someone/project/.venv/lib/python3.12/asyncio/tasks.py", 314, "step"
        ),
        traceback.FrameSummary(
            "/Users/someone/.cache/uv/archive/site-packages/leagueasymode/engine.py", 433, "run"
        ),
        traceback.FrameSummary(
            "/Users/someone/.cache/uv/archive/site-packages/aiohttp/client.py", 703, "_request"
        ),
        traceback.FrameSummary("/Users/someone/Desktop/notes/script.py", 7, "main"),
    ]
    assert code_frames(frames) == [
        "asyncio/tasks.py:314 in step",
        "leagueasymode/engine.py:433 in run",
        "aiohttp/client.py:703 in _request",
        "script.py:7 in main",
    ]


def test_a_report_holds_the_errors_kind_and_never_its_message() -> None:
    report = crash_report("the engine", a_raised_error(), now=NOW)
    assert report.where == "the engine"
    assert report.error_type == "KeyError"
    assert report.happened_at == NOW
    assert report.frames[-1].endswith("in a_raised_error")
    report_json = report.model_dump_json()
    assert PLAYER_NAME not in report_json
    assert "/home/" not in report_json and "/Users/" not in report_json


def test_each_new_error_is_written_once_and_shown(tmp_path: Path) -> None:
    board = StatusBoard(home_directory=tmp_path)
    reporter = ErrorReporter(tmp_path / CRASH_REPORTS_FOLDER, board, clock=lambda: NOW)
    for _ in range(3):
        reporter.report("the engine", a_raised_error())
    reporter.report("the recorder", ValueError("bad"))
    written = sorted((tmp_path / CRASH_REPORTS_FOLDER).iterdir())
    assert len(written) == 2
    assert {json.loads(path.read_text())["where"] for path in written} == {
        "the engine",
        "the recorder",
    }
    part = next(part for part in board.report().parts if part.key == "errors")
    assert part.state == "problem"
    assert part.detail.startswith("4 so far; the last in the recorder: ValueError at ")


async def test_a_job_that_fails_is_reported_and_started_again(tmp_path: Path) -> None:
    board = StatusBoard(home_directory=tmp_path)
    reporter = ErrorReporter(tmp_path / CRASH_REPORTS_FOLDER, board, clock=lambda: NOW)
    runs: list[int] = []

    async def flaky_job() -> None:
        runs.append(len(runs))
        if len(runs) < 3:
            raise RuntimeError("not yet")

    await keep_running(
        "the recorder", flaky_job, reporter, asyncio.Event(), restart_pause_seconds=0.0
    )
    assert runs == [0, 1, 2]
    assert len(list((tmp_path / CRASH_REPORTS_FOLDER).iterdir())) == 1


async def test_the_engine_goes_on_after_an_answer_it_could_not_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    board = StatusBoard(home_directory=tmp_path)
    reporter = ErrorReporter(tmp_path / CRASH_REPORTS_FOLDER, board, clock=lambda: NOW)
    real_compute = engine.compute_overlay_state
    calls: list[int] = []

    def failing_once(*arguments: object, **options: object) -> object:
        calls.append(1)
        if len(calls) == 1:
            raise ZeroDivisionError("division by zero")
        return real_compute(*arguments, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(engine, "compute_overlay_state", failing_once)
    game = web.Application()

    async def answer(_request: web.Request) -> web.Response:
        return web.json_response(all_game_data(60.0))

    game.router.add_get("/liveclientdata/allgamedata", answer)
    async with serve(game) as game_url, aiohttp.ClientSession() as session:
        overlay_engine = OverlayEngine(
            GameApiClient(session, game_url, tls_context=None),
            poll_interval_seconds=0.01,
            status=board,
            on_error=reporter.report,
        )
        stop_requested = asyncio.Event()
        engine_task = asyncio.create_task(overlay_engine.run(stop_requested))
        for _ in range(200):
            if overlay_engine.current_state.is_game_running:
                break
            await asyncio.sleep(0.01)
        stop_requested.set()
        await engine_task
    assert overlay_engine.current_state.is_game_running
    reports = list((tmp_path / CRASH_REPORTS_FOLDER).iterdir())
    assert [json.loads(path.read_text())["error_type"] for path in reports] == ["ZeroDivisionError"]


def test_a_recording_cut_off_by_a_crash_is_finished_so_it_can_be_sent(tmp_path: Path) -> None:
    source = write_source_recording(tmp_path)
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    # The plain file a crash leaves: every line but the last whole, and no end.
    whole_text = lzma.decompress(source.read_bytes()).decode("utf-8")
    cut_text = whole_text.rsplit("\n", 2)[0] + '\n{"kind": "snapsh'
    (recordings / "game-cut.jsonl").write_text(cut_text)
    finished = finish_interrupted_recordings(recordings)
    assert [path.name for path in finished] == ["game-cut.jsonl.xz"]
    assert not (recordings / "game-cut.jsonl").exists()
    kinds = [type(line).__name__ for line in iter_recording_lines(finished[0])]
    assert kinds[0] == "RecordingStarted"
    assert "RecordingEnded" not in kinds


def test_a_crash_at_start_leaves_a_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def crashing_run_overlay(*_arguments: object) -> None:
        raise OSError("the port is taken")

    monkeypatch.setattr(cli, "run_overlay", crashing_run_overlay)
    monkeypatch.setenv("LEAGUEASYMODE_RECORDINGS_DIRECTORY", str(tmp_path))
    with pytest.raises(OSError, match="port"):
        cli.main(["run"])
    reports = list((tmp_path / CRASH_REPORTS_FOLDER).iterdir())
    assert [json.loads(path.read_text())["where"] for path in reports] == ["running the engine"]


def test_the_status_page_and_each_crash_report_name_the_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LEAGUEASYMODE_BUILD", "0.1.0 (build 62, b0d63a8)")
    board = StatusBoard(home_directory=tmp_path)
    assert board.report().version == "0.1.0 (build 62, b0d63a8)"
    assert crash_report("the engine", a_raised_error(), now=NOW).engine_version == (
        "0.1.0 (build 62, b0d63a8)"
    )
    monkeypatch.delenv("LEAGUEASYMODE_BUILD")
    assert board.report().version.endswith("(from source)")


def a_folder_nothing_can_be_written_to(tmp_path: Path) -> Path:
    # A folder under a regular file fails like a full or read-only disk does: with an OSError.
    blocking_file = tmp_path / "not-a-folder"
    blocking_file.write_text("in the way")
    return blocking_file / "recordings"


def test_an_error_whose_report_cannot_be_written_is_still_counted_and_shown(
    tmp_path: Path,
) -> None:
    board = StatusBoard(home_directory=tmp_path)
    unwritable_directory = a_folder_nothing_can_be_written_to(tmp_path) / CRASH_REPORTS_FOLDER
    reporter = ErrorReporter(unwritable_directory, board, clock=lambda: NOW)
    reporter.report("the recorder", a_raised_error())
    part = next(part for part in board.report().parts if part.key == "errors")
    assert part.state == "problem"
    assert part.detail.startswith("1 so far; the last in the recorder: KeyError at ")
    assert part.detail.endswith("; its report could not be written (NotADirectoryError)")


def test_a_report_that_could_not_be_written_is_written_when_the_folder_takes_it_again(
    tmp_path: Path,
) -> None:
    blocked_directory = a_folder_nothing_can_be_written_to(tmp_path)
    reporter = ErrorReporter(blocked_directory / CRASH_REPORTS_FOLDER, None, clock=lambda: NOW)
    error = a_raised_error()
    reporter.report("the recorder", error)
    blocked_directory.parent.unlink()
    reporter.report("the recorder", error)
    reporter.report("the recorder", error)
    assert len(list((blocked_directory / CRASH_REPORTS_FOLDER).iterdir())) == 1


def test_a_crash_report_is_written_whole_or_not_at_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing_part_way(file_path: Path, _contents: str | bytes) -> None:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(crash_reports, "write_whole", failing_part_way)
    reporter = ErrorReporter(tmp_path / CRASH_REPORTS_FOLDER, None, clock=lambda: NOW)
    reporter.report("the recorder", a_raised_error())
    assert list((tmp_path / CRASH_REPORTS_FOLDER).iterdir()) == []


async def test_a_job_goes_on_while_its_errors_reports_cannot_be_written(tmp_path: Path) -> None:
    board = StatusBoard(home_directory=tmp_path)
    unwritable_directory = a_folder_nothing_can_be_written_to(tmp_path) / CRASH_REPORTS_FOLDER
    reporter = ErrorReporter(unwritable_directory, board, clock=lambda: NOW)
    runs: list[int] = []

    async def flaky_job() -> None:
        runs.append(len(runs))
        if len(runs) < 3:
            raise RuntimeError("not yet")

    await keep_running(
        "the recorder", flaky_job, reporter, asyncio.Event(), restart_pause_seconds=0.0
    )
    assert runs == [0, 1, 2]


async def test_the_overlay_keeps_answering_while_the_recordings_folder_takes_nothing(
    tmp_path: Path,
) -> None:
    game = web.Application()

    async def answer(_request: web.Request) -> web.Response:
        return web.json_response(all_game_data(60.0))

    game.router.add_get("/liveclientdata/allgamedata", answer)
    overlay_urls: list[str] = []
    async with serve(game) as game_url, aiohttp.ClientSession() as session:
        settings = Settings(
            game_api_base_url=game_url,
            league_client_base_url=game_url,
            poll_interval_seconds=0.02,
            download_patch_stats=False,
            patch_data_directory=tmp_path / "patch-data",
            recordings_directory=a_folder_nothing_can_be_written_to(tmp_path),
            send_games_to="",
        )
        stop_requested = asyncio.Event()
        overlay_task = asyncio.create_task(
            cli.run_overlay(settings, stop_requested, overlay_urls.append)
        )
        errors_detail = ""
        for _ in range(250):
            await asyncio.sleep(0.02)
            if overlay_task.done() or not overlay_urls:
                continue
            async with session.get(overlay_urls[0] + "status") as response:
                status = EngineStatus.model_validate(await response.json())
            errors_detail = next(part.detail for part in status.parts if part.key == "errors")
            if "could not be written" in errors_detail:
                break
        # Still answering after the error: the engine's own job was not taken down with it.
        await asyncio.sleep(0.2)
        assert not overlay_task.done()
        async with session.get(overlay_urls[0] + "state") as state_response:
            assert state_response.status == 200
        stop_requested.set()
        await overlay_task
    assert "the last in the recorder: NotADirectoryError" in errors_detail
    assert errors_detail.endswith("; its report could not be written (NotADirectoryError)")


def test_a_crash_at_start_keeps_its_own_error_when_no_report_can_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def crashing_run_overlay(*_arguments: object) -> None:
        raise OSError("the port is taken")

    monkeypatch.setattr(cli, "run_overlay", crashing_run_overlay)
    monkeypatch.setenv(
        "LEAGUEASYMODE_RECORDINGS_DIRECTORY", str(a_folder_nothing_can_be_written_to(tmp_path))
    )
    with pytest.raises(OSError, match="the port is taken"):
        cli.main(["run"])


async def test_the_wait_before_a_restart_doubles_while_the_same_error_comes_back(
    tmp_path: Path,
) -> None:
    reporter = ErrorReporter(tmp_path / CRASH_REPORTS_FOLDER, None, clock=lambda: NOW)
    stop_requested = asyncio.Event()
    run_times_seconds: list[float] = []
    event_loop = asyncio.get_running_loop()

    async def failing_job() -> None:
        run_times_seconds.append(event_loop.time())
        raise RuntimeError("the same again")

    keeping = asyncio.create_task(
        keep_running(
            "the recorder",
            failing_job,
            reporter,
            stop_requested,
            restart_pause_seconds=0.05,
            most_restart_pause_seconds=0.2,
        )
    )
    await asyncio.sleep(1.0)
    stop_requested.set()
    await keeping
    waits_seconds = [later - earlier for earlier, later in itertools.pairwise(run_times_seconds)]
    # 0.05, 0.1, then 0.2 for good: 6 or 7 runs in the second, where every 0.05 s gives 20.
    assert 3 <= len(run_times_seconds) <= 8
    assert waits_seconds[1] >= 0.09
    assert all(wait_seconds < 0.35 for wait_seconds in waits_seconds)


async def test_another_error_is_waited_for_no_longer_than_the_first(tmp_path: Path) -> None:
    reporter = ErrorReporter(tmp_path / CRASH_REPORTS_FOLDER, None, clock=lambda: NOW)
    errors: list[Exception] = [
        RuntimeError("one"),
        RuntimeError("one"),
        RuntimeError("one"),
        ValueError("another"),
    ]
    run_times_seconds: list[float] = []
    event_loop = asyncio.get_running_loop()

    async def job_failing_in_turn() -> None:
        run_times_seconds.append(event_loop.time())
        if errors:
            raise errors.pop(0)

    await keep_running(
        "the recorder",
        job_failing_in_turn,
        reporter,
        asyncio.Event(),
        restart_pause_seconds=0.05,
        most_restart_pause_seconds=5.0,
    )
    waits_seconds = [later - earlier for earlier, later in itertools.pairwise(run_times_seconds)]
    assert len(waits_seconds) == 4
    assert waits_seconds[2] > 0.18
    assert waits_seconds[3] < 0.15
