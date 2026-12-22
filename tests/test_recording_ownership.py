"""A recording belongs to the engine writing it: no other engine may finish it meanwhile."""

import datetime
import lzma
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Final

import pytest

from leagueasymode.recording.file_format import RecordingEnded, SnapshotDelta, SnapshotKeyframe
from leagueasymode.recording.reader import iter_recording_lines
from leagueasymode.recording.sender import (
    STALE_RECORDING_SECONDS,
    close_stale_recordings,
    finish_interrupted_recordings,
)
from leagueasymode.recording.writer import RecordingInUseError, RecordingWriter

STARTED_AT: Final = datetime.datetime(2026, 10, 8, 14, 0, tzinfo=datetime.UTC)
RECORDING_NAME: Final = "game-2026-10-08T14-00-00Z.jsonl"
# Another engine, as a process of its own: it writes five snapshots, says so, then one more for
# each line it is sent, and closes the recording when its input ends.
WRITING_ENGINE: Final = """
import datetime, sys
from pathlib import Path
from leagueasymode.recording.writer import RecordingWriter

writer = RecordingWriter(Path(sys.argv[1]), keyframe_interval_seconds=60.0)
writer.write_started(
    datetime.datetime(2026, 10, 8, 14, 0, tzinfo=datetime.UTC), "test", 0.5
)
written_count = 0
for _ in range(5):
    writer.write_snapshot(written_count * 0.5, {"gameData": {"gameTime": written_count * 0.5}})
    written_count += 1
print("writing", flush=True)
for _ in sys.stdin:
    writer.write_snapshot(written_count * 0.5, {"gameData": {"gameTime": written_count * 0.5}})
    written_count += 1
    print("written", flush=True)
writer.write_ended(written_count * 0.5, "game ended")
writer.close()
"""


def start_writing_engine(recording_path: Path) -> subprocess.Popen[str]:
    engine_process = subprocess.Popen(  # noqa: S603  the test's own interpreter and script
        [sys.executable, "-c", WRITING_ENGINE, str(recording_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert engine_process.stdout is not None
    assert engine_process.stdout.readline().strip() == "writing"
    return engine_process


def write_one_more_snapshot(engine_process: subprocess.Popen[str]) -> None:
    assert engine_process.stdin is not None
    assert engine_process.stdout is not None
    engine_process.stdin.write("more\n")
    engine_process.stdin.flush()
    assert engine_process.stdout.readline().strip() == "written"


def snapshot_count_of(recording_path: Path) -> int:
    return sum(
        isinstance(line, SnapshotKeyframe | SnapshotDelta)
        for line in iter_recording_lines(recording_path)
    )


def test_a_second_engines_start_leaves_alone_the_recording_a_live_engine_is_writing(
    tmp_path: Path,
) -> None:
    plain_path = tmp_path / RECORDING_NAME
    engine_process = start_writing_engine(plain_path)
    try:
        # What a second engine does first, at its start.
        assert finish_interrupted_recordings(tmp_path) == []
        assert plain_path.exists()
        assert not plain_path.with_name(RECORDING_NAME + ".xz").exists()
        for _ in range(45):
            write_one_more_snapshot(engine_process)
        assert finish_interrupted_recordings(tmp_path) == []
        engine_process.communicate(timeout=30)
    finally:
        engine_process.kill()
    assert engine_process.returncode == 0
    compressed_path = plain_path.with_name(RECORDING_NAME + ".xz")
    assert not plain_path.exists()
    assert snapshot_count_of(compressed_path) == 50
    assert isinstance(list(iter_recording_lines(compressed_path))[-1], RecordingEnded)


def test_a_send_round_leaves_alone_a_recording_a_live_engine_holds_however_old(
    tmp_path: Path,
) -> None:
    plain_path = tmp_path / RECORDING_NAME
    engine_process = start_writing_engine(plain_path)
    try:
        # A paused game: nothing written for longer than the wait for a stopped engine.
        long_ago_seconds = time.time() - STALE_RECORDING_SECONDS - 60
        os.utime(plain_path, (long_ago_seconds, long_ago_seconds))
        assert close_stale_recordings(tmp_path, time.time()) == []
        write_one_more_snapshot(engine_process)
        engine_process.communicate(timeout=30)
    finally:
        engine_process.kill()
    assert snapshot_count_of(plain_path.with_name(RECORDING_NAME + ".xz")) == 6


def test_the_recording_of_an_engine_that_was_killed_is_finished_by_the_next(
    tmp_path: Path,
) -> None:
    plain_path = tmp_path / RECORDING_NAME
    engine_process = start_writing_engine(plain_path)
    engine_process.send_signal(signal.SIGKILL)
    engine_process.wait(timeout=30)
    for pipe in (engine_process.stdin, engine_process.stdout):
        assert pipe is not None
        pipe.close()
    finished = finish_interrupted_recordings(tmp_path)
    assert [path.name for path in finished] == [RECORDING_NAME + ".xz"]
    assert not plain_path.exists()
    assert snapshot_count_of(finished[0]) == 5


def test_a_recording_one_writer_holds_cannot_be_opened_by_a_second(tmp_path: Path) -> None:
    first_writer = RecordingWriter(tmp_path / RECORDING_NAME)
    with pytest.raises(RecordingInUseError):
        RecordingWriter(tmp_path / RECORDING_NAME)
    first_writer.write_started(STARTED_AT, "test", 0.5)
    first_writer.close()


def test_a_recording_stays_its_writers_until_it_is_compressed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from leagueasymode.recording import writer as writer_module  # noqa: PLC0415  to patch it

    real_compress = writer_module.compress_recording
    finished_meanwhile: list[list[Path]] = []

    def compress_while_another_engine_starts(plain_path: Path) -> Path:
        finished_meanwhile.append(finish_interrupted_recordings(tmp_path))
        return real_compress(plain_path)

    monkeypatch.setattr(writer_module, "compress_recording", compress_while_another_engine_starts)
    recording_writer = RecordingWriter(tmp_path / RECORDING_NAME)
    recording_writer.write_started(STARTED_AT, "test", 0.5)
    recording_writer.write_ended(1.0, "game ended")
    compressed_path = recording_writer.close()
    assert finished_meanwhile == [[]]
    assert isinstance(list(iter_recording_lines(compressed_path))[-1], RecordingEnded)


def write_leftover(directory: Path, snapshot_count: int = 5) -> Path:
    """A plain recording an engine left when it was stopped in the middle of a game."""
    plain_path = directory / RECORDING_NAME
    recording_writer = RecordingWriter(plain_path, keyframe_interval_seconds=60.0)
    recording_writer.write_started(STARTED_AT, "test", 0.5)
    for index in range(snapshot_count):
        recording_writer.write_snapshot(index * 0.5, {"gameData": {"gameTime": index * 0.5}})
    recording_writer.abandon()
    return plain_path


def test_a_stop_while_a_leftover_is_compressed_leaves_no_half_recording_under_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    plain_path = write_leftover(tmp_path)
    real_open = lzma.open

    def open_a_file_that_fails_part_way(*arguments: object, **options: object) -> object:
        compressed_file = real_open(*arguments, **options)  # type: ignore[call-overload]  # passed on as given

        def write_then_fail(_chunk: bytes) -> int:
            compressed_file.flush()
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(compressed_file, "write", write_then_fail)
        return compressed_file

    monkeypatch.setattr(lzma, "open", open_a_file_that_fails_part_way)
    with caplog.at_level("WARNING"):
        # Not raised: an engine must start, and record the next game, with a leftover it
        # cannot finish.
        assert finish_interrupted_recordings(tmp_path) == []
    assert f"could not finish {RECORDING_NAME} (OSError)" in caplog.text
    monkeypatch.undo()
    assert plain_path.exists()
    assert not plain_path.with_name(RECORDING_NAME + ".xz").exists()
    finished = finish_interrupted_recordings(tmp_path)
    assert snapshot_count_of(finished[0]) == 5
    assert sorted(path.name for path in tmp_path.iterdir()) == [RECORDING_NAME + ".xz"]


def test_an_empty_leftover_is_removed_and_never_becomes_a_recording_that_cannot_be_read(
    tmp_path: Path,
) -> None:
    # What a full disk left where not even a recording's first line fitted.
    (tmp_path / RECORDING_NAME).touch()
    assert finish_interrupted_recordings(tmp_path) == []
    assert list(tmp_path.iterdir()) == []


def test_a_half_compressed_recording_beside_its_plain_file_is_made_again_from_it(
    tmp_path: Path,
) -> None:
    # What a kill during the compression left before recordings were compressed under another
    # name first: a cut .xz under the final name, and the whole plain file.
    plain_path = write_leftover(tmp_path)
    compressed_path = plain_path.with_name(RECORDING_NAME + ".xz")
    whole_compressed_bytes = lzma.compress(plain_path.read_bytes())
    compressed_path.write_bytes(whole_compressed_bytes[: len(whole_compressed_bytes) // 2])
    assert finish_interrupted_recordings(tmp_path) == [compressed_path]
    assert not plain_path.exists()
    assert snapshot_count_of(compressed_path) == 5
