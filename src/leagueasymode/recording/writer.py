"""Write a recording a line at a time, and compress it when it is closed.

A recording belongs to the process writing it: the writer holds an exclusive lock of the
system's (`flock`) on the open plain file until the recording is compressed, and whatever
finishes a leftover (`claimed_leftover`) must get that lock first. The system drops the lock
when its holder dies, however it dies, so a crashed engine's recording is free at once and a
live engine's never is, with no lock file to go stale and no age to guess from.

Some file systems have no such locks (a network share, usually). A game is recorded there all the
same, and a leftover there is finished once it is old enough that no engine can be writing it
(`STALE_RECORDING_SECONDS`).
"""

import contextlib
import datetime
import enum
import errno
import fcntl
import logging
import lzma
import os
import time
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import IO, Final, TextIO

from pydantic import BaseModel, JsonValue

from leagueasymode.recording.delta import compute_patch
from leagueasymode.recording.file_format import (
    COMPRESSED_SUFFIX,
    FORMAT_VERSION,
    PLAIN_SUFFIX,
    ClientResource,
    RecordingEnded,
    RecordingFormatError,
    RecordingLine,
    RecordingStarted,
    SnapshotDelta,
    SnapshotKeyframe,
)
from leagueasymode.recording.reader import iter_recording_lines

DEFAULT_KEYFRAME_INTERVAL_SECONDS: Final = 60.0
# xz's preset 6 keeps an 8 MiB dictionary, so a snapshot is compressed against the keyframes and
# snapshots before it, not only against the last 32 KiB as gzip would.
XZ_PRESET: Final = 6
# A recording untouched for this long is written by no engine: one writes each answer of the game,
# twice a second, and after the game waits ten minutes for the timeline.
STALE_RECORDING_SECONDS: Final = 20 * 60.0
# What asking for a lock answers on a file system that has none.
NO_LOCKS_ERROR_NUMBERS: Final = frozenset(
    {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOLCK, errno.ENOSYS}
)

logger = logging.getLogger(__name__)


class RecordingInUseError(Exception):
    """Another live writer, in this process or another, holds the recording."""


class _LockAnswer(enum.Enum):
    """What the system says when a recording's lock is asked for."""

    # Held from now until the file is closed or its process dies.
    TAKEN = enum.auto()
    HELD_BY_ANOTHER = enum.auto()
    NO_LOCKS_HERE = enum.auto()


def _ask_for_lock(recording_file: IO[str] | IO[bytes]) -> _LockAnswer:
    """Take the system's exclusive lock on an open recording, if it is free and there are locks.

    Args:
        recording_file: The open plain recording.

    Returns:
        Whether the lock was taken, and if not, why.

    Raises:
        OSError: The lock could not be asked for.
    """
    try:
        fcntl.flock(recording_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return _LockAnswer.HELD_BY_ANOTHER
    except OSError as error:
        if error.errno in NO_LOCKS_ERROR_NUMBERS:
            return _LockAnswer.NO_LOCKS_HERE
        raise
    return _LockAnswer.TAKEN


@contextlib.contextmanager
def claimed_leftover(plain_path: Path) -> Iterator[bool]:
    """Claim a plain recording found in the folder, to finish it, if no live writer holds it.

    Args:
        plain_path: The `.jsonl` recording.

    Yields:
        Whether the recording is the caller's to finish, and stays so inside the block: False
        while a live process writes or compresses it, and when it is gone (its writer finished
        it meanwhile). On a file system with no locks, whether it is too old to be written still.

    Raises:
        OSError: The recording cannot be opened, or its lock not asked for.
    """
    try:
        leftover_file = plain_path.open("rb")
    except FileNotFoundError:
        yield False
        return
    with leftover_file:
        lock_answer = _ask_for_lock(leftover_file)
        leftover_status = os.fstat(leftover_file.fileno())
        untouched_seconds = time.time() - leftover_status.st_mtime
        is_free = lock_answer is _LockAnswer.TAKEN or (
            lock_answer is _LockAnswer.NO_LOCKS_HERE
            and untouched_seconds >= STALE_RECORDING_SECONDS
        )
        # A file its writer removed between the listing and the lock has no name any more.
        yield is_free and leftover_status.st_nlink > 0


class RecordingWriter:
    """Appends the lines of one recording to `<name>.jsonl`, flushing each one.

    The methods block on the file. Code running in an event loop calls them through
    `asyncio.to_thread`.
    """

    def __init__(
        self, plain_path: Path, keyframe_interval_seconds: float = DEFAULT_KEYFRAME_INTERVAL_SECONDS
    ) -> None:
        """Open `plain_path` for appending.

        Args:
            plain_path: Where the recording is written while it is open; it ends in `.jsonl`.
            keyframe_interval_seconds: How long after one whole snapshot the next is written whole.

        Raises:
            ValueError: The path does not end in `.jsonl`.
            RecordingInUseError: Another live writer holds the recording.
            OSError: The file cannot be opened, or its lock not asked for.
        """
        if not plain_path.name.endswith(PLAIN_SUFFIX):
            raise ValueError(f"a recording is written to a {PLAIN_SUFFIX} file: {plain_path}")
        self.plain_path: Final = plain_path
        self.keyframe_interval_seconds: Final = keyframe_interval_seconds
        self._file: Final[TextIO] = plain_path.open("a", encoding="utf-8")
        try:
            lock_answer = _ask_for_lock(self._file)
        except OSError:
            self._file.close()
            raise
        if lock_answer is _LockAnswer.HELD_BY_ANOTHER:
            self._file.close()
            raise RecordingInUseError(f"another writer holds the recording {plain_path.name}")
        if lock_answer is _LockAnswer.NO_LOCKS_HERE:
            logger.warning(
                "no file locks where %s is written: only its age keeps another engine from it",
                plain_path.name,
            )
        self._has_started = False
        self._previous_payload: JsonValue = None
        self._last_keyframe_at_seconds: float | None = None

    def write_started(
        self, started_at: datetime.datetime, recorder_version: str, poll_interval_seconds: float
    ) -> None:
        """Write the first line, which every reader checks.

        Args:
            started_at: When the recording started, with a time zone.
            recorder_version: The version of the program that records.
            poll_interval_seconds: How often the game's API is asked.
        """
        self._write_line(
            RecordingStarted(
                format_version=FORMAT_VERSION,
                recorder_version=recorder_version,
                started_at=started_at,
                poll_interval_seconds=poll_interval_seconds,
            )
        )
        self._has_started = True

    def write_snapshot(self, received_at_seconds: float, payload: JsonValue) -> None:
        """Write one answer of the game's API, whole or as what changed since the previous one.

        Args:
            received_at_seconds: When it arrived, in seconds since the recording started.
            payload: The answer.
        """
        self._require_started()
        is_keyframe_due = (
            self._last_keyframe_at_seconds is None
            or received_at_seconds - self._last_keyframe_at_seconds
            >= self.keyframe_interval_seconds
        )
        if is_keyframe_due:
            self._write_line(
                SnapshotKeyframe(received_at_seconds=received_at_seconds, payload=payload)
            )
            self._last_keyframe_at_seconds = received_at_seconds
        else:
            self._write_line(
                SnapshotDelta(
                    received_at_seconds=received_at_seconds,
                    operations=compute_patch(self._previous_payload, payload),
                )
            )
        self._previous_payload = payload

    def write_client_resource(
        self, received_at_seconds: float, path: str, payload: JsonValue
    ) -> None:
        """Write one answer of the League client's local API.

        Args:
            received_at_seconds: When it arrived, in seconds since the recording started.
            path: The path that was asked for.
            payload: The answer.
        """
        self._require_started()
        self._write_line(
            ClientResource(received_at_seconds=received_at_seconds, path=path, payload=payload)
        )

    def write_ended(self, received_at_seconds: float, reason: str) -> None:
        """Write the last line.

        Args:
            received_at_seconds: When the recording stopped, in seconds since it started.
            reason: Why it stopped, in a few words.
        """
        self._require_started()
        self._write_line(RecordingEnded(received_at_seconds=received_at_seconds, reason=reason))

    def close(self) -> Path:
        """Close the file, compress it to `<name>.jsonl.xz`, and remove the plain file.

        The plain file is removed only after the compressed one is complete, so a crash while
        compressing leaves the plain file to read. The file stays open, and so this writer's,
        until then: an engine starting meanwhile must not compress it too.

        Returns:
            The compressed recording's path.
        """
        self._file.flush()
        try:
            return compress_recording(self.plain_path)
        finally:
            self._file.close()

    def abandon(self) -> None:
        """Close the file and leave it uncompressed, as a crash would; never raises for the disk.

        What a full disk did not take is still in the file's buffer, so closing the file writes
        it again and fails again. The file is closed all the same, and the lock let go of; the
        write that failed first has raised its own error.
        """
        with contextlib.suppress(OSError):
            self._file.close()

    def _require_started(self) -> None:
        """Refuse to write a record before the first line.

        Raises:
            RecordingFormatError: `write_started` has not been called.
        """
        if not self._has_started:
            raise RecordingFormatError("call write_started before writing anything else")

    def _write_line(self, record: BaseModel) -> None:
        """Write one record as one line, and flush it.

        Args:
            record: The record.
        """
        self._file.write(record.model_dump_json() + "\n")
        self._file.flush()


def compress_recording(plain_path: Path) -> Path:
    """Compress a closed recording to `<name>.jsonl.xz`, and remove the plain file.

    The plain file is removed only after the compressed one is complete, so a crash while
    compressing leaves the plain file to read.

    Args:
        plain_path: The closed `.jsonl` recording.

    Returns:
        The compressed recording's path.
    """
    with plain_path.open("rb") as plain_file:
        return _replace_with_compressed(plain_path, iter(lambda: plain_file.read(1 << 20), b""))


def _replace_with_compressed(plain_path: Path, chunks: Iterable[bytes]) -> Path:
    """Write a recording's compressed file, then remove its plain one.

    The compressed file is written beside the plain one and gets its name only when it is whole;
    until then the plain file is not touched. When the write fails, what there is of it is
    removed: a full disk is not made fuller.

    Args:
        plain_path: The `.jsonl` recording.
        chunks: What the compressed file holds.

    Returns:
        The compressed recording's path.
    """
    stem = plain_path.name.removesuffix(PLAIN_SUFFIX)
    compressed_path = plain_path.with_name(stem + COMPRESSED_SUFFIX)
    partial_path = compressed_path.with_name(compressed_path.name + ".partial")
    try:
        with lzma.open(partial_path, "wb", preset=XZ_PRESET) as compressed_file:
            for chunk in chunks:
                compressed_file.write(chunk)
        partial_path.replace(compressed_path)
    except BaseException:
        partial_path.unlink(missing_ok=True)
        raise
    plain_path.unlink()
    return compressed_path


def close_unfinished_recording(plain_path: Path, reason: str) -> Path:
    """Close a recording an engine left open, as when the app quit before the game's timeline came.

    The recording keeps every whole line; a last line cut part way is dropped. One with no last
    line gets one, at the time of its last record, saying why; then it is compressed like any.
    The plain file is never written to: a kill part way leaves it as it was, to close again.

    Args:
        plain_path: The open `.jsonl` recording, which nothing writes any more.
        reason: Why it stopped, for its last line.

    Returns:
        The compressed recording's path.

    Raises:
        RecordingFormatError: The file is not a recording.
    """
    records = list(iter_recording_lines(plain_path))
    written_bytes = plain_path.read_bytes()
    whole_lines = written_bytes[: written_bytes.rfind(b"\n") + 1]
    return _replace_with_compressed(plain_path, [whole_lines, _ending_line(records, reason)])


def _ending_line(records: list[RecordingLine], reason: str) -> bytes:
    """Return the last line a recording lacks, or nothing when it has one.

    Args:
        records: The recording's records.
        reason: Why it stopped.

    Returns:
        The line, at the time of the last record, or empty bytes.
    """
    if isinstance(records[-1], RecordingEnded):
        return b""
    last_seconds = max(
        (
            record.received_at_seconds
            for record in records
            if not isinstance(record, RecordingStarted)
        ),
        default=0.0,
    )
    ended = RecordingEnded(received_at_seconds=last_seconds, reason=reason)
    return (ended.model_dump_json() + "\n").encode()
