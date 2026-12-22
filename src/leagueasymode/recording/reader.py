"""Read a recording back: its lines as records, or its game snapshots whole again."""

import lzma
from collections.abc import Iterator
from pathlib import Path
from typing import IO

from pydantic import JsonValue, ValidationError

from leagueasymode.recording.delta import apply_patch
from leagueasymode.recording.file_format import (
    COMPRESSED_SUFFIX,
    FORMAT_VERSION,
    RECORDING_LINE_ADAPTER,
    GameFrame,
    RecordingFormatError,
    RecordingLine,
    RecordingStarted,
    SnapshotDelta,
    SnapshotKeyframe,
)


def iter_recording_lines(
    recording_path: Path, *, holding: bytes | None = None
) -> Iterator[RecordingLine]:
    """Yield each record of a recording, compressed or not, in the order it was written.

    A last line cut off part way, as a crash leaves it, is skipped, also when the cut falls
    inside a character of more than one byte; a damaged line anywhere else is an error.

    Args:
        recording_path: A `.jsonl` or `.jsonl.xz` recording.
        holding: Yield only the records whose line has this in it. No other line but the first is
            looked at, whole or damaged: that takes a small part of the time reading them does.
            None yields every record.

    Yields:
        The records, the header first.

    Raises:
        RecordingFormatError: The file is not a recording, is in a newer format, has a damaged
            line before its last, or is a compressed file cut short or damaged.
    """
    with _open_lines(recording_path) as recording_file:
        is_first_line = True
        for line_number, raw_line in enumerate(_whole_lines(recording_file, recording_path), 1):
            is_wanted = holding is None or holding in raw_line
            if not is_wanted and not is_first_line:
                continue
            is_complete_line = raw_line.endswith(b"\n")
            try:
                record = RECORDING_LINE_ADAPTER.validate_json(raw_line)
            except ValidationError as error:
                if not is_complete_line and not is_first_line:
                    return
                raise RecordingFormatError(
                    f"{recording_path}:{line_number} is not a recording line"
                    + (": a recording starts with recording_started" if is_first_line else "")
                ) from error
            if is_first_line:
                _check_header(record, recording_path)
                is_first_line = False
            if is_wanted:
                yield record
        if is_first_line:
            raise RecordingFormatError(
                f"{recording_path} is empty: a recording starts with recording_started"
            )


def iter_game_frames(recording_path: Path) -> Iterator[GameFrame]:
    """Yield each answer of the game's API in a recording, whole, in the order it arrived.

    Args:
        recording_path: A `.jsonl` or `.jsonl.xz` recording.

    Yields:
        The frames. Each payload is a separate object, which the caller may keep or change.

    Raises:
        RecordingFormatError: A delta comes before any keyframe, or does not fit the answer
            before it.
    """
    current_payload: JsonValue = None
    has_keyframe = False
    for record in iter_recording_lines(recording_path):
        if isinstance(record, SnapshotKeyframe):
            current_payload = record.payload
            has_keyframe = True
        elif isinstance(record, SnapshotDelta):
            if not has_keyframe:
                raise RecordingFormatError(f"{recording_path} has a delta before any keyframe")
            current_payload = changed_payload(current_payload, record, recording_path)
        else:
            continue
        yield GameFrame(received_at_seconds=record.received_at_seconds, payload=current_payload)


def changed_payload(
    previous_payload: JsonValue, change: SnapshotDelta, recording_path: Path
) -> JsonValue:
    """Return an answer of the game's API that a recording holds as a change to the one before.

    Args:
        previous_payload: The answer before it, whole.
        change: What changed.
        recording_path: The recording, for the error message.

    Returns:
        The answer, whole.

    Raises:
        RecordingFormatError: The change does not fit the answer before it, as when a line
            between the two is missing.
    """
    try:
        return apply_patch(previous_payload, change.operations)
    except ValueError as error:
        raise RecordingFormatError(
            f"{recording_path} has a change that does not fit the answer before it"
        ) from error


def _whole_lines(recording_file: IO[bytes], recording_path: Path) -> Iterator[bytes]:
    """Yield each line of an open recording, naming the recording when it cannot be decompressed.

    Args:
        recording_file: The open recording.
        recording_path: The recording, for the error message.

    Yields:
        The lines, each with its line break but perhaps the last.

    Raises:
        RecordingFormatError: The compressed file is cut short, or is not xz data.
    """
    lines = iter(recording_file)
    while True:
        try:
            raw_line = next(lines)
        except StopIteration:
            return
        except (EOFError, lzma.LZMAError) as error:
            raise RecordingFormatError(
                f"{recording_path} cannot be decompressed: it is cut short or damaged"
            ) from error
        yield raw_line


def _open_lines(recording_path: Path) -> IO[bytes]:
    """Open a recording for reading its lines, decompressing it when it ends in `.jsonl.xz`.

    The lines are read as bytes and decoded as each is parsed, so that a character cut in two at
    the end of the file fails with its line, which is skipped, and not the whole file.

    Args:
        recording_path: The recording.

    Returns:
        The open file.
    """
    if recording_path.name.endswith(COMPRESSED_SUFFIX):
        return lzma.open(recording_path, "rb")
    return recording_path.open("rb")


def _check_header(record: RecordingLine, recording_path: Path) -> None:
    """Refuse a first line that is not a header this version can read.

    Args:
        record: The first record of the file.
        recording_path: The file, for the error message.

    Raises:
        RecordingFormatError: The record is not a header, or names a format this version cannot
            read.
    """
    if not isinstance(record, RecordingStarted):
        raise RecordingFormatError(f"{recording_path} does not start with recording_started")
    if record.format_version != FORMAT_VERSION:
        raise RecordingFormatError(
            f"{recording_path} is in recording format version {record.format_version};"
            f" this version reads version {FORMAT_VERSION}"
        )
