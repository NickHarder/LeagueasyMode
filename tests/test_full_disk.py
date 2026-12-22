"""A disk that fills up while a game is recorded: the recording is let go of, and it shows.

What a failed write could not put on the disk stays in the file object's buffer, so closing the
file writes again and fails again. An error raised by hand before anything is buffered does not
show that; the file here does what a file on a full disk does, below Python's own buffers.
"""

import asyncio
import datetime
import errno
import io
import os
import traceback
from pathlib import Path
from typing import IO, Any, Final

import aiohttp
import pytest

from leagueasymode.crash_reports import code_frames
from leagueasymode.engine_status import EngineStatus, StatusBoard
from leagueasymode.game_api import GameApiClient
from leagueasymode.recorder import record_games
from leagueasymode.recording.writer import RecordingWriter, claimed_leftover
from local_servers import serve
from test_recorder import (
    FAST_TIMINGS,
    a_game_of,
    an_endless_game,
    no_client,
    scripted_game,
)

STARTED_AT: Final = datetime.datetime(2026, 12, 22, 5, 0, tzinfo=datetime.UTC)
ROOM_FOR_THE_FIRST_LINES: Final = 6000


class Disk:
    """How many more bytes the disk takes."""

    def __init__(self, free_bytes: int) -> None:
        self.free_bytes = free_bytes


class FileOnADisk(io.FileIO):
    """A file on a disk with only so much room, which answers a write past it as the system does."""

    def __init__(self, file_path: Path, disk: Disk) -> None:
        super().__init__(file_path, "a")
        self.disk = disk

    def write(self, data: Any) -> int:  # what a buffer hands a raw file, as `FileIO` types it
        taken_bytes = bytes(data)[: self.disk.free_bytes]
        if not taken_bytes:
            raise OSError(errno.ENOSPC, "No space left on device")
        self.disk.free_bytes -= len(taken_bytes)
        return super().write(taken_bytes)


def record_onto(monkeypatch: pytest.MonkeyPatch, disk: Disk) -> None:
    """Put every recording opened for writing on the disk."""
    real_open = Path.open

    def open_on_the_disk(file_path: Path, mode: str = "r", **options: Any) -> IO[Any]:
        if mode == "a":
            return io.TextIOWrapper(
                io.BufferedWriter(FileOnADisk(file_path, disk)), encoding="utf-8"
            )
        return real_open(file_path, mode, **options)

    monkeypatch.setattr(Path, "open", open_on_the_disk)


def recording_part_of(status: EngineStatus) -> tuple[str, str]:
    part = next(part for part in status.parts if part.key == "recording")
    return part.state, part.detail


@pytest.mark.parametrize("text_length", [500, 3000, 20000])
def test_a_recording_on_a_full_disk_can_be_let_go_of(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text_length: int
) -> None:
    disk = Disk(free_bytes=300)
    record_onto(monkeypatch, disk)
    plain_path = tmp_path / "game.jsonl"
    writer = RecordingWriter(plain_path)
    writer.write_started(STARTED_AT, "test", 0.5)
    with pytest.raises(OSError, match="No space left"):
        writer.write_snapshot(0.0, {"text": "x" * text_length})
    writer.abandon()
    with claimed_leftover(plain_path) as is_claimed:
        assert is_claimed


@pytest.mark.parametrize(
    ("free_bytes", "left_count"), [(0, 0), (ROOM_FOR_THE_FIRST_LINES, 1)], ids=["none", "some"]
)
async def test_a_full_disk_shows_as_a_problem_where_it_happened_and_leaves_no_empty_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, free_bytes: int, left_count: int
) -> None:
    record_onto(monkeypatch, Disk(free_bytes))
    board = StatusBoard(home_directory=tmp_path)
    recordings_directory = tmp_path / "recordings"
    async with serve(an_endless_game()) as game_url, aiohttp.ClientSession() as session:
        with pytest.raises(OSError, match="No space left") as raised:
            await record_games(
                GameApiClient(session, game_url, tls_context=None),
                no_client(),
                recordings_directory,
                FAST_TIMINGS,
                asyncio.Event(),
                status=board,
            )
    # The crash report names where the disk was found full, not where the file was closed.
    frames = code_frames(traceback.extract_tb(raised.value.__traceback__))
    assert not [frame for frame in frames if frame.endswith((" in abandon", " in _let_go_of"))]
    state, detail = recording_part_of(board.report())
    assert state == "problem"
    assert detail.endswith("stopped on an error (OSError); it starts again by itself")
    left_names = await asyncio.to_thread(os.listdir, recordings_directory)
    assert len(left_names) == left_count


async def test_a_disk_found_full_when_a_game_is_closed_shows_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    disk = Disk(free_bytes=10_000_000)
    record_onto(monkeypatch, disk)
    real_write_ended = RecordingWriter.write_ended

    def write_the_end_on_a_full_disk(
        writer: RecordingWriter, received_at_seconds: float, reason: str
    ) -> None:
        disk.free_bytes = 0
        real_write_ended(writer, received_at_seconds, reason)

    monkeypatch.setattr(RecordingWriter, "write_ended", write_the_end_on_a_full_disk)
    board = StatusBoard(home_directory=tmp_path)
    reported: list[tuple[str, str]] = []
    stop_requested = asyncio.Event()
    async with (
        serve(scripted_game(a_game_of(3, ends_with_game_end=True))) as game_url,
        aiohttp.ClientSession() as session,
    ):
        recording_task = asyncio.create_task(
            record_games(
                GameApiClient(session, game_url, tls_context=None),
                no_client(),
                tmp_path,
                FAST_TIMINGS,
                stop_requested,
                status=board,
                on_error=lambda where, error: reported.append((where, type(error).__name__)),
            )
        )
        for _ in range(200):
            if reported or recording_task.done():
                break
            await asyncio.sleep(0.02)
        assert reported == [("closing a recording", "OSError")]
        assert recording_part_of(board.report())[0] == "problem"
        stop_requested.set()
        assert await recording_task == []
