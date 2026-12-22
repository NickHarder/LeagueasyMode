"""One engine records to a folder: two at once recorded, and sent, every game twice."""

import asyncio
import contextlib
import dataclasses
import errno
import fcntl
import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from aiohttp import web

from game_payloads import all_game_data
from leagueasymode.engine_status import StatusBoard
from leagueasymode.game_api import GameApiClient
from leagueasymode.league_client import LeagueClient
from leagueasymode.recorder import RecorderTimings, record_games
from leagueasymode.recording.reader import iter_game_frames
from leagueasymode.recording.recorder_lock import LOCK_FILE_NAME
from local_servers import serve

FAST_TIMINGS: Final = RecorderTimings(
    poll_interval_seconds=0.01,
    idle_poll_interval_seconds=0.01,
    sign_of_life_seconds=0.02,
    hung_recorder_seconds=30.0,
)


def an_endless_game() -> web.Application:
    application = web.Application()
    answer_count: list[int] = []

    async def all_game_data_route(_request: web.Request) -> web.Response:
        answer_count.append(1)
        return web.json_response(all_game_data(float(len(answer_count))))

    application.router.add_get("/liveclientdata/allgamedata", all_game_data_route)
    return application


@dataclasses.dataclass(frozen=True)
class RunningRecorder:
    """An engine's recorder: what it says of itself, and how to stop it."""

    status: StatusBoard
    stop_requested: asyncio.Event
    recording_task: asyncio.Task[list[Path]]

    def recording_part(self) -> tuple[str, str]:
        part = next(part for part in self.status.report().parts if part.key == "recording")
        return part.state, part.detail

    async def stop(self) -> list[Path]:
        self.stop_requested.set()
        return await asyncio.wait_for(self.recording_task, timeout=5)


@contextlib.asynccontextmanager
async def a_game_to_record(
    recordings_directory: Path,
) -> AsyncIterator[Callable[[RecorderTimings], RunningRecorder]]:
    """A game being played, and what starts an engine's recorder on it."""
    recorders: list[RunningRecorder] = []

    async def no_client() -> LeagueClient | None:
        return None

    async with serve(an_endless_game()) as game_url, aiohttp.ClientSession() as session:

        def start(timings: RecorderTimings) -> RunningRecorder:
            status = StatusBoard()
            stop_requested = asyncio.Event()
            recording_task = asyncio.create_task(
                record_games(
                    GameApiClient(session, game_url, tls_context=None),
                    no_client,
                    recordings_directory,
                    timings,
                    stop_requested,
                    status=status,
                )
            )
            recorders.append(RunningRecorder(status, stop_requested, recording_task))
            return recorders[-1]

        try:
            yield start
        finally:
            for recorder in recorders:
                recorder.recording_task.cancel()
            await asyncio.gather(
                *(recorder.recording_task for recorder in recorders), return_exceptions=True
            )


async def wait_until(condition: Callable[[], bool]) -> None:
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it did not come within 5 seconds")


def recordings_in(directory: Path) -> list[Path]:
    return sorted(directory.glob("game-*"))


def is_recording(recorder: RunningRecorder) -> bool:
    return recorder.recording_part()[1].startswith("Recording this game to ")


async def test_a_second_engine_does_not_record_the_game_and_says_so_until_the_first_stops(
    tmp_path: Path,
) -> None:
    async with a_game_to_record(tmp_path) as start:
        first = start(FAST_TIMINGS)
        await wait_until(lambda: is_recording(first))
        # So little patience with a hung engine that only the first one's signs of life hold it.
        second = start(dataclasses.replace(FAST_TIMINGS, hung_recorder_seconds=0.4))
        await asyncio.sleep(1.0)
        assert is_recording(first)
        assert second.recording_part() == (
            "waiting",
            "Not recording: another engine records the games to this folder; "
            "this one goes on once that one stops",
        )
        assert len(recordings_in(tmp_path)) == 1
        first_recordings = await first.stop()
        await wait_until(lambda: is_recording(second))
        second_recordings = await second.stop()
    # The rest of the game is the second engine's, and nothing of it is in both.
    assert len(first_recordings) == len(second_recordings) == 1
    first_times, second_times = (
        {str(frame.payload) for frame in iter_game_frames(recordings[0])}
        for recordings in (first_recordings, second_recordings)
    )
    assert first_times and second_times
    assert not first_times & second_times


async def test_an_engine_waiting_for_another_stops_when_asked(tmp_path: Path) -> None:
    async with a_game_to_record(tmp_path) as start:
        first = start(FAST_TIMINGS)
        await wait_until(lambda: is_recording(first))
        second = start(FAST_TIMINGS)
        await wait_until(lambda: second.recording_part()[1].startswith("Not recording: "))
        assert await second.stop() == []


async def test_an_engine_that_waited_waits_for_a_game_like_any_other(tmp_path: Path) -> None:
    async def no_client() -> LeagueClient | None:
        return None

    status = StatusBoard()
    stop_requested = asyncio.Event()
    with (tmp_path / LOCK_FILE_NAME).open("a") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        async with serve(web.Application()) as no_game_url, aiohttp.ClientSession() as session:
            recording_task = asyncio.create_task(
                record_games(
                    GameApiClient(session, no_game_url, tls_context=None),
                    no_client,
                    tmp_path,
                    FAST_TIMINGS,
                    stop_requested,
                    status=status,
                )
            )
            recorder = RunningRecorder(status, stop_requested, recording_task)
            await wait_until(lambda: recorder.recording_part()[1].startswith("Not recording: "))
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            await wait_until(lambda: recorder.recording_part() == ("waiting", "Waiting for a game"))
            assert await recorder.stop() == []


async def test_an_engine_that_hangs_does_not_keep_the_next_one_from_recording(
    tmp_path: Path,
) -> None:
    # Hung, it holds the lock and gives no sign of life, as one the app quit without ending.
    with (tmp_path / LOCK_FILE_NAME).open("a") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        async with a_game_to_record(tmp_path) as start:
            recorder = start(dataclasses.replace(FAST_TIMINGS, hung_recorder_seconds=0.3))
            await wait_until(lambda: is_recording(recorder))
            assert len(await recorder.stop()) == 1


async def test_without_locks_each_engine_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_file_descriptor: int, _operation: int) -> None:
        raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))

    monkeypatch.setattr(fcntl, "flock", refuse)
    async with a_game_to_record(tmp_path) as start:
        recorders = [start(FAST_TIMINGS), start(FAST_TIMINGS)]
        for recorder in recorders:
            await wait_until(lambda recorder=recorder: is_recording(recorder))  # type: ignore[misc]  # the loop's own recorder


async def test_a_lock_file_that_cannot_be_opened_costs_no_game(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # A folder under the lock file's name cannot be opened as a file, whoever asks.
    (tmp_path / LOCK_FILE_NAME).mkdir()
    async with a_game_to_record(tmp_path) as start:
        recorder = start(FAST_TIMINGS)
        await wait_until(lambda: is_recording(recorder))
        assert len(await recorder.stop()) == 1
    assert "could not ask who records to the folder (IsADirectoryError)" in caplog.text
