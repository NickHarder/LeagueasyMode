"""The doctor: what each recording holds, how it ended, and the signs of a damaged copy."""

import lzma
import re
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from leagueasymode.cli import main
from leagueasymode.doctor import (
    JWT_KEPT_SIGN,
    NO_INTEGER_ZERO_SIGN,
    SERVER_ADDRESS_KEPT_SIGN,
    examine_recording,
    examine_recordings,
    payload_signs,
)
from leagueasymode.recording.anonymize import anonymize_recording
from leagueasymode.recording.file_format import ClientResource, SnapshotKeyframe
from leagueasymode.recording.reader import iter_recording_lines
from leagueasymode.recording.writer import RecordingWriter
from synthetic_recordings import (
    CHAMPION_SUMMARY_PATH,
    END_OF_GAME_PATH,
    GAME_VERSION,
    SERVER_ADDRESS,
    SESSION_PATH,
    STARTED_AT,
    chat_token,
    live_snapshot,
    write_raw_recording,
)

FIXTURES_DIRECTORY: Final = Path(__file__).parent / "fixtures" / "recorded-games"


def with_zeros_as(value: JsonValue, stand_in: int) -> JsonValue:
    if isinstance(value, dict):
        return {key: with_zeros_as(item, stand_in) for key, item in value.items()}
    if isinstance(value, list):
        return [with_zeros_as(item, stand_in) for item in value]
    is_integer_zero = isinstance(value, int) and not isinstance(value, bool) and value == 0
    return stand_in if is_integer_zero else value


def with_renamed_aliases(summary: JsonValue) -> JsonValue:
    assert isinstance(summary, list)
    return [
        {**entry, "alias": f"Player {index}"} if isinstance(entry, dict) and index else entry
        for index, entry in enumerate(summary)
    ]


def with_damage(path: str, payload: JsonValue) -> JsonValue:
    if path == CHAMPION_SUMMARY_PATH:
        return with_renamed_aliases(payload)
    if path == SESSION_PATH:
        assert isinstance(payload, dict)
        return {**payload, "gameClient": {"serverIp": SERVER_ADDRESS, "serverPort": 0}}
    if path == END_OF_GAME_PATH:
        assert isinstance(payload, dict)
        return {**payload, "multiUserChatPassword": chat_token()}
    return payload


def write_damaged_copy(directory: Path) -> Path:
    """Write a copy as the earlier anonymizer left one: a clean copy with each damage put back."""
    raw_path = write_raw_recording(directory, name="source")
    clean_copy_path = anonymize_recording(raw_path, directory / "clean-copy.jsonl")
    writer = RecordingWriter(directory / "damaged-copy.jsonl", keyframe_interval_seconds=0.0)
    writer.write_started(started_at=STARTED_AT, recorder_version="test", poll_interval_seconds=0.5)
    for line in iter_recording_lines(clean_copy_path):
        if isinstance(line, SnapshotKeyframe):
            writer.write_snapshot(
                received_at_seconds=line.received_at_seconds,
                payload=with_zeros_as(line.payload, 13),
            )
        elif isinstance(line, ClientResource):
            writer.write_client_resource(
                received_at_seconds=line.received_at_seconds,
                path=line.path,
                payload=with_damage(line.path, line.payload),
            )
    writer.write_ended(received_at_seconds=96.0, reason="game ended")
    return writer.close()


def test_a_clean_copy_gets_one_line_saying_what_it_holds(tmp_path: Path) -> None:
    raw_path = write_raw_recording(tmp_path)
    copy_path = anonymize_recording(raw_path, tmp_path / "game-anonymized.jsonl")
    checkup = examine_recording(copy_path)
    assert checkup.damage_signs == ()
    assert checkup.describe() == (
        "game-anonymized.jsonl.xz: copy | mode CLASSIC, queue Ranked Solo/Duo | map 11"
        f" | patch {GAME_VERSION} | length 15:05"
        " | timeline yes, end-of-game block yes, game details yes"
        " | events: Ace 1, ChampionKill 1, FirstBlood 1, GameStart 1"
        " | ended: game ended | no damage signs"
    )


def test_a_raw_recording_may_hold_its_server_address_and_token(tmp_path: Path) -> None:
    # They are the game's own; only a copy must not have them.
    checkup = examine_recording(write_raw_recording(tmp_path))
    assert not checkup.is_copy
    assert checkup.damage_signs == ()
    assert checkup.describe().startswith("game.jsonl.xz: recording | mode CLASSIC")


def test_each_damage_sign_of_an_earlier_copy_is_named(tmp_path: Path) -> None:
    checkup = examine_recording(write_damaged_copy(tmp_path))
    assert checkup.is_copy
    assert checkup.damage_signs == (
        NO_INTEGER_ZERO_SIGN,
        '5 champion aliases read "Player N"',
        SERVER_ADDRESS_KEPT_SIGN,
        JWT_KEPT_SIGN,
    )
    assert checkup.describe().endswith(
        "DAMAGE: no integer zero in the live snapshots; 5 champion aliases read"
        ' "Player N"; the server address or spectator key is kept; a JWT is kept'
    )
    assert chat_token() not in checkup.describe()


def test_what_is_missing_is_said(tmp_path: Path) -> None:
    writer = RecordingWriter(tmp_path / "cut.jsonl")
    writer.write_started(started_at=STARTED_AT, recorder_version="test", poll_interval_seconds=0.5)
    writer.write_snapshot(received_at_seconds=0.5, payload=live_snapshot(61.0))
    writer.abandon()
    assert examine_recording(tmp_path / "cut.jsonl").describe() == (
        "cut.jsonl: recording | mode CLASSIC, queue ? | map 11 | patch ? | length 1:01"
        " | timeline no, end-of-game block no, game details no"
        " | events: GameStart 1 | ended: no last line (cut off) | no damage signs"
    )


def test_the_public_games_are_sound_and_do_not_say_which_server_they_were_on() -> None:
    # Until 2026-12-22 both were damaged copies, and so hid most of what the estimators miss.
    report = examine_recordings(FIXTURES_DIRECTORY)
    assert not report.is_any_damaged, report.lines
    for recording_path in sorted(FIXTURES_DIRECTORY.glob("*.jsonl.xz")):
        with lzma.open(recording_path, "rt") as recording_file:
            recording_text = recording_file.read()
        servers = set(re.findall(r'"(?:current)?[pP]latformId":\s*"([^"]*)"', recording_text))
        assert servers == {""}


def test_a_folder_gets_a_line_each_and_a_summary(tmp_path: Path) -> None:
    write_damaged_copy(tmp_path)
    (tmp_path / "source.jsonl.xz").unlink()
    with lzma.open(tmp_path / "not-a-recording.jsonl.xz", "wt") as broken_file:
        broken_file.write('{"kind": "something else"}\n')
    (tmp_path / "notes.txt").write_text("not a recording")
    report = examine_recordings(tmp_path)
    assert report.is_any_damaged
    assert [line.partition(":")[0] for line in report.lines[:-1]] == [
        "clean-copy.jsonl.xz",
        "damaged-copy.jsonl.xz",
        "not-a-recording.jsonl.xz",
    ]
    assert report.lines[2] == (
        "not-a-recording.jsonl.xz: DAMAGE: cannot be read (RecordingFormatError)"
    )
    assert report.lines[-1] == (
        "3 recording(s): 2 with damage signs (no integer zero in the live snapshots: 1;"
        ' champion aliases read "Player N": 1; the server address or spectator key is kept: 1;'
        " a JWT is kept: 1; cannot be read: 1), 1 without"
    )


def test_the_command_fails_when_a_recording_is_damaged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    damaged_path = write_damaged_copy(tmp_path)
    assert main(["doctor", str(damaged_path)]) == 1
    output_lines = capsys.readouterr().out.splitlines()
    assert output_lines[0].startswith("damaged-copy.jsonl.xz: copy | ")
    assert output_lines[-1].startswith("1 recording(s): 1 with damage signs (")


def test_the_command_succeeds_on_clean_recordings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raw_path = write_raw_recording(tmp_path)
    anonymize_recording(raw_path, tmp_path / "game-anonymized.jsonl")
    assert main(["doctor", str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        "2 recording(s): 0 with damage signs, 2 without"
    )


@pytest.mark.parametrize("fixture_path", sorted(FIXTURES_DIRECTORY.glob("*.jsonl.xz")), ids=str)
def test_no_public_fixture_holds_a_session_secret_or_a_token(fixture_path: Path) -> None:
    # Review A4: the two public fixtures were committed before the anonymizer blanked the
    # gameflow session's server address, ports and spectator key, and kept them.
    kept_secrets = [
        type(line).__name__
        for line in iter_recording_lines(fixture_path)
        if isinstance(line, ClientResource | SnapshotKeyframe)
        and any(
            [
                payload_signs(line.payload, is_champion_data=False).has_session_secret,
                payload_signs(line.payload, is_champion_data=False).has_token,
            ]
        )
    ]
    assert kept_secrets == []
    checkup = examine_recording(fixture_path)
    assert SERVER_ADDRESS_KEPT_SIGN not in checkup.damage_signs
    assert JWT_KEPT_SIGN not in checkup.damage_signs
