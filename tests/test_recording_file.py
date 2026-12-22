import datetime
import json
import lzma
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from leagueasymode.recording.file_format import (
    ClientResource,
    RecordingEnded,
    RecordingFormatError,
    RecordingStarted,
    SnapshotDelta,
    SnapshotKeyframe,
)
from leagueasymode.recording.reader import iter_game_frames, iter_recording_lines
from leagueasymode.recording.writer import RecordingWriter, close_unfinished_recording

STARTED_AT: Final = datetime.datetime(2026, 10, 8, 14, 0, tzinfo=datetime.UTC)


def game_state(game_time_seconds: float, creep_score: int) -> JsonValue:
    return {
        "gameData": {"gameTime": game_time_seconds, "gameMode": "CLASSIC"},
        "allPlayers": [{"championName": "Ahri", "scores": {"creepScore": creep_score}}],
        "events": {"Events": [{"EventID": 0, "EventName": "GameStart", "EventTime": 0.0}]},
    }


def write_game(path: Path, snapshot_count: int, keyframe_interval_seconds: float) -> Path:
    writer = RecordingWriter(path, keyframe_interval_seconds=keyframe_interval_seconds)
    writer.write_started(started_at=STARTED_AT, recorder_version="test", poll_interval_seconds=0.5)
    for index in range(snapshot_count):
        writer.write_snapshot(
            received_at_seconds=index * 0.5, payload=game_state(index * 0.5, index)
        )
    writer.write_client_resource(
        received_at_seconds=99.0, path="/lol-gameflow/v1/session", payload={"phase": "EndOfGame"}
    )
    writer.write_ended(received_at_seconds=100.0, reason="game ended")
    return writer.close()


def test_every_snapshot_comes_back_as_it_was_written(tmp_path: Path) -> None:
    recording_path = write_game(
        tmp_path / "game.jsonl", snapshot_count=30, keyframe_interval_seconds=5.0
    )
    frames = list(iter_game_frames(recording_path))
    assert [frame.received_at_seconds for frame in frames] == [index * 0.5 for index in range(30)]
    assert [frame.payload for frame in frames] == [
        game_state(index * 0.5, index) for index in range(30)
    ]


def test_a_closed_recording_is_compressed_and_the_plain_file_is_gone(tmp_path: Path) -> None:
    recording_path = write_game(
        tmp_path / "game.jsonl", snapshot_count=3, keyframe_interval_seconds=60.0
    )
    assert recording_path == tmp_path / "game.jsonl.xz"
    assert not (tmp_path / "game.jsonl").exists()
    with lzma.open(recording_path, "rt", encoding="utf-8") as compressed_file:
        first_line = json.loads(compressed_file.readline())
    assert first_line["kind"] == "recording_started"


def test_the_first_snapshot_and_one_per_interval_are_whole(tmp_path: Path) -> None:
    recording_path = write_game(
        tmp_path / "game.jsonl", snapshot_count=30, keyframe_interval_seconds=5.0
    )
    lines = list(iter_recording_lines(recording_path))
    keyframe_times = [
        line.received_at_seconds for line in lines if isinstance(line, SnapshotKeyframe)
    ]
    delta_count = sum(1 for line in lines if isinstance(line, SnapshotDelta))
    assert keyframe_times == [0.0, 5.0, 10.0]
    assert delta_count == 27


def test_the_lines_say_what_happened_in_order(tmp_path: Path) -> None:
    recording_path = write_game(
        tmp_path / "game.jsonl", snapshot_count=2, keyframe_interval_seconds=60.0
    )
    lines = list(iter_recording_lines(recording_path))
    assert isinstance(lines[0], RecordingStarted)
    assert lines[0].started_at == STARTED_AT
    assert lines[0].poll_interval_seconds == 0.5
    assert isinstance(lines[-2], ClientResource)
    assert lines[-2].payload == {"phase": "EndOfGame"}
    assert isinstance(lines[-1], RecordingEnded)
    assert lines[-1].reason == "game ended"


def test_a_recording_cut_off_mid_line_reads_up_to_the_cut(tmp_path: Path) -> None:
    plain_path = tmp_path / "game.jsonl"
    writer = RecordingWriter(plain_path, keyframe_interval_seconds=60.0)
    writer.write_started(started_at=STARTED_AT, recorder_version="test", poll_interval_seconds=0.5)
    writer.write_snapshot(received_at_seconds=0.0, payload=game_state(0.0, 0))
    writer.write_snapshot(received_at_seconds=0.5, payload=game_state(0.5, 1))
    writer.abandon()
    with plain_path.open("a", encoding="utf-8") as plain_file:
        plain_file.write('{"kind": "snapshot_delta", "received_at_sec')
    frames = list(iter_game_frames(plain_path))
    assert [frame.payload for frame in frames] == [game_state(0.0, 0), game_state(0.5, 1)]


def test_only_the_lines_that_hold_a_text_are_read_when_one_is_given(tmp_path: Path) -> None:
    writer = RecordingWriter(tmp_path / "game.jsonl")
    writer.write_started(STARTED_AT, "0.1.0", 0.5)
    writer.write_client_resource(0.1, "/one", {"wanted": 1})
    writer.write_client_resource(0.2, "/two", {"wanted": 2})
    writer.abandon()
    # A line damaged in the middle is not looked at, and a last one cut off is skipped.
    with writer.plain_path.open("ab") as plain_file:
        plain_file.write(b'{"kind": damaged}\n')
        plain_file.write(b'{"kind":"client_resource","received_at_seconds":0.3,"path":"/two')
    held = list(iter_recording_lines(writer.plain_path, holding=b'"/two'))
    assert held == [ClientResource(received_at_seconds=0.2, path="/two", payload={"wanted": 2})]
    # A file that is no recording is refused all the same.
    not_a_recording = tmp_path / "notes.jsonl"
    not_a_recording.write_text('{"path": "/two"}\n')
    with pytest.raises(RecordingFormatError):
        list(iter_recording_lines(not_a_recording, holding=b'"/two'))


def test_a_file_that_is_not_a_recording_is_refused(tmp_path: Path) -> None:
    not_a_recording = tmp_path / "notes.jsonl"
    not_a_recording.write_text('{"hello": "world"}\n')
    with pytest.raises(RecordingFormatError, match="recording_started"):
        list(iter_recording_lines(not_a_recording))


def test_a_newer_format_is_refused_rather_than_misread(tmp_path: Path) -> None:
    future_recording = tmp_path / "future.jsonl"
    future_recording.write_text(
        json.dumps(
            {
                "kind": "recording_started",
                "format_version": 99,
                "recorder_version": "later",
                "started_at": STARTED_AT.isoformat(),
                "poll_interval_seconds": 0.5,
            }
        )
        + "\n"
    )
    with pytest.raises(RecordingFormatError, match="version 99"):
        list(iter_recording_lines(future_recording))


def test_writing_starts_with_the_header(tmp_path: Path) -> None:
    writer = RecordingWriter(tmp_path / "game.jsonl", keyframe_interval_seconds=60.0)
    with pytest.raises(RecordingFormatError, match="write_started"):
        writer.write_snapshot(received_at_seconds=0.0, payload=game_state(0.0, 0))


def test_a_recording_left_open_is_closed_with_what_it_has(tmp_path: Path) -> None:
    # An engine stopped before it closed a game (none of the owner's games was ever sent): the
    # recording is cut at its last whole line, ends with why, and is compressed like any other.
    plain_path = tmp_path / "game.jsonl"
    writer = RecordingWriter(plain_path, keyframe_interval_seconds=60.0)
    writer.write_started(started_at=STARTED_AT, recorder_version="test", poll_interval_seconds=0.5)
    writer.write_snapshot(received_at_seconds=0.0, payload=game_state(0.0, 0))
    writer.write_snapshot(received_at_seconds=0.5, payload=game_state(0.5, 1))
    writer.abandon()
    with plain_path.open("a", encoding="utf-8") as plain_file:
        plain_file.write('{"kind": "snapshot_delta", "received_at_sec')
    compressed_path = close_unfinished_recording(plain_path, "closed after the engine stopped")
    assert compressed_path == tmp_path / "game.jsonl.xz"
    assert not plain_path.exists()
    records = list(iter_recording_lines(compressed_path))
    assert records[-1] == RecordingEnded(
        received_at_seconds=0.5, reason="closed after the engine stopped"
    )
    frames = list(iter_game_frames(compressed_path))
    assert [frame.payload for frame in frames] == [game_state(0.0, 0), game_state(0.5, 1)]


def test_a_recording_that_ended_but_was_not_compressed_keeps_its_end(tmp_path: Path) -> None:
    plain_path = tmp_path / "game.jsonl"
    writer = RecordingWriter(plain_path, keyframe_interval_seconds=60.0)
    writer.write_started(started_at=STARTED_AT, recorder_version="test", poll_interval_seconds=0.5)
    writer.write_snapshot(received_at_seconds=0.0, payload=game_state(0.0, 0))
    writer.write_ended(received_at_seconds=3.0, reason="game ended")
    writer.abandon()
    compressed_path = close_unfinished_recording(plain_path, "closed after the engine stopped")
    records = list(iter_recording_lines(compressed_path))
    assert records[-1] == RecordingEnded(received_at_seconds=3.0, reason="game ended")


def write_game_cut_inside_a_character(plain_path: Path) -> None:
    """A recording a kill left cut in the middle of a two-byte character of its last line."""
    writer = RecordingWriter(plain_path, keyframe_interval_seconds=60.0)
    writer.write_started(started_at=STARTED_AT, recorder_version="test", poll_interval_seconds=0.5)
    writer.write_snapshot(received_at_seconds=0.0, payload=game_state(0.0, 0))
    writer.write_snapshot(received_at_seconds=0.5, payload=game_state(0.5, 1))
    writer.abandon()
    cut_line = '{"kind": "client_resource", "received_at_seconds": 1.0, "path": "/caf\u00e9'
    with plain_path.open("ab") as plain_file:
        plain_file.write(cut_line.encode("utf-8")[:-1])


def test_a_recording_cut_inside_a_character_reads_up_to_the_cut(tmp_path: Path) -> None:
    plain_path = tmp_path / "game.jsonl"
    write_game_cut_inside_a_character(plain_path)
    frames = list(iter_game_frames(plain_path))
    assert [frame.payload for frame in frames] == [game_state(0.0, 0), game_state(0.5, 1)]


def test_a_recording_cut_inside_a_character_and_compressed_as_it_is_still_reads(
    tmp_path: Path,
) -> None:
    plain_path = tmp_path / "game.jsonl"
    write_game_cut_inside_a_character(plain_path)
    compressed_path = tmp_path / "game.jsonl.xz"
    compressed_path.write_bytes(lzma.compress(plain_path.read_bytes()))
    frames = list(iter_game_frames(compressed_path))
    assert [frame.payload for frame in frames] == [game_state(0.0, 0), game_state(0.5, 1)]


def test_a_recording_cut_inside_a_character_is_closed_with_what_it_has(tmp_path: Path) -> None:
    plain_path = tmp_path / "game.jsonl"
    write_game_cut_inside_a_character(plain_path)
    compressed_path = close_unfinished_recording(plain_path, "closed after the engine stopped")
    records = list(iter_recording_lines(compressed_path))
    assert records[-1] == RecordingEnded(
        received_at_seconds=0.5, reason="closed after the engine stopped"
    )


def test_a_character_damaged_before_the_last_line_is_an_error(tmp_path: Path) -> None:
    plain_path = tmp_path / "game.jsonl"
    write_game_cut_inside_a_character(plain_path)
    with plain_path.open("ab") as plain_file:
        plain_file.write(
            b'\n{"kind": "recording_ended", "received_at_seconds": 2.0, "reason": "x"}\n'
        )
    with pytest.raises(RecordingFormatError, match=r"game\.jsonl:4"):
        list(iter_recording_lines(plain_path))


def test_a_compressed_recording_cut_short_is_refused_as_no_recording(tmp_path: Path) -> None:
    whole_path = write_game(
        tmp_path / "game.jsonl", snapshot_count=30, keyframe_interval_seconds=5.0
    )
    cut_path = tmp_path / "cut.jsonl.xz"
    cut_path.write_bytes(whole_path.read_bytes()[:-40])
    with pytest.raises(RecordingFormatError, match="cut short or damaged"):
        list(iter_recording_lines(cut_path))


def test_a_compressed_file_of_anything_else_is_refused_as_no_recording(tmp_path: Path) -> None:
    garbage_path = tmp_path / "garbage.jsonl.xz"
    garbage_path.write_bytes(b"not xz data at all, only its name says so\n" * 4)
    with pytest.raises(RecordingFormatError, match="cut short or damaged"):
        list(iter_recording_lines(garbage_path))


@pytest.mark.parametrize("file_name", ["empty.jsonl", "empty.jsonl.xz"])
def test_an_empty_file_is_refused_as_no_recording(tmp_path: Path, file_name: str) -> None:
    (tmp_path / file_name).write_bytes(b"")
    with pytest.raises(RecordingFormatError):
        list(iter_recording_lines(tmp_path / file_name))
