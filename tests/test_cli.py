import asyncio
import datetime
import lzma
from pathlib import Path

import pytest
from aiohttp import web
from pydantic import JsonValue

from game_payloads import all_game_data, game_start_event
from leagueasymode.cli import main, record_until_stopped
from leagueasymode.config import (
    Settings,
    default_patch_data_directory,
    default_recordings_directory,
)
from leagueasymode.recording.reader import iter_game_frames
from leagueasymode.recording.writer import RecordingWriter
from local_servers import serve


def write_recording(directory: Path, player_name: str) -> Path:
    writer = RecordingWriter(directory / "game.jsonl")
    writer.write_started(
        started_at=datetime.datetime(2026, 10, 8, tzinfo=datetime.UTC),
        recorder_version="test",
        poll_interval_seconds=0.5,
    )
    writer.write_snapshot(received_at_seconds=0.0, payload=all_game_data(1.0))
    writer.write_client_resource(
        received_at_seconds=0.1, path="/lol-chat/v1/note", payload={"body": f"gg {player_name}"}
    )
    writer.write_ended(received_at_seconds=1.0, reason="game ended")
    return writer.close()


def test_anonymize_writes_a_copy_beside_the_recording(tmp_path: Path) -> None:
    source_path = write_recording(tmp_path, player_name="nobody in particular")
    assert main(["anonymize", str(source_path)]) == 0
    copy_path = tmp_path / "game-anonymized.jsonl.xz"
    assert len(list(iter_game_frames(copy_path))) == 1


def test_anonymize_refuses_when_a_name_would_stay(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    source_path = write_recording(tmp_path, player_name="Shadow Step")
    assert main(["anonymize", str(source_path)]) == 1
    assert "an identity would stay" in caplog.text
    assert "/body: a player's name" in caplog.text
    assert "Shadow Step" not in caplog.text
    assert not (tmp_path / "game-anonymized.jsonl.xz").exists()


def test_anonymize_refuses_a_copy_with_one_line(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    source_path = write_recording(tmp_path, player_name="nobody in particular")
    assert main(["anonymize", str(source_path)]) == 0
    caplog.clear()
    assert main(["anonymize", str(tmp_path / "game-anonymized.jsonl.xz")]) == 1
    assert [record.getMessage() for record in caplog.records] == [
        "game-anonymized.jsonl.xz is already an anonymized copy;"
        " anonymize the recording it was made from"
    ]
    assert not (tmp_path / "game-anonymized-anonymized.jsonl.xz").exists()


def test_anonymize_refuses_to_write_over_the_recording_with_one_line(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    compressed_path = write_recording(tmp_path, player_name="nobody in particular")
    source_path = tmp_path / "game.jsonl"
    source_path.write_bytes(lzma.decompress(compressed_path.read_bytes()))
    source_bytes = source_path.read_bytes()
    assert main(["anonymize", str(source_path), "--output", str(compressed_path)]) == 1
    assert [record.getMessage() for record in caplog.records] == [
        "the copy would be written over game.jsonl, the recording it is made from;"
        " give it another name"
    ]
    assert source_path.read_bytes() == source_bytes


@pytest.mark.parametrize("output_name", ["copy.xz", "copy", "copy.jsonl.gz", "."])
def test_anonymize_refuses_a_copys_name_without_its_ending_with_one_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], output_name: str
) -> None:
    source_path = write_recording(tmp_path, player_name="nobody in particular")
    output_path = Path(output_name) if output_name == "." else tmp_path / output_name
    assert main(["anonymize", str(source_path), "--output", str(output_path)]) == 1
    printed = capsys.readouterr()
    assert printed.out == ""
    assert printed.err.splitlines() == [
        f"leagueasymode: {output_path}: the copy's name must end in .jsonl.xz"
    ]
    assert list(tmp_path.iterdir()) == [source_path]


def test_anonymize_takes_a_copys_name_with_its_ending(tmp_path: Path) -> None:
    source_path = write_recording(tmp_path, player_name="nobody in particular")
    copy_path = tmp_path / "copy.jsonl.xz"
    assert main(["anonymize", str(source_path), "--output", str(copy_path)]) == 0
    assert len(list(iter_game_frames(copy_path))) == 1


def test_anonymize_refuses_the_folder_it_is_run_in_with_one_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["anonymize", "."]) == 1
    assert capsys.readouterr().err.splitlines() == ["leagueasymode: .: Is a directory"]


def test_the_command_list_is_shown_without_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == 2
    assert "record" in capsys.readouterr().err


def test_recordings_go_to_application_support_on_a_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "darwin")
    assert default_recordings_directory() == (
        Path.home() / "Library" / "Application Support" / "LeagueasyMode" / "recordings"
    )


def test_patch_data_goes_to_application_support_on_a_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "darwin")
    assert default_patch_data_directory() == (
        Path.home() / "Library" / "Application Support" / "LeagueasyMode" / "patch-data"
    )


async def test_record_records_a_game_until_stopped(tmp_path: Path) -> None:
    game_over: JsonValue = all_game_data(
        2.0,
        [
            game_start_event(),
            {"EventID": 1, "EventName": "GameEnd", "EventTime": 2.0, "Result": "Win"},
        ],
    )
    answers: list[JsonValue] = [all_game_data(1.0), game_over]
    application = web.Application()

    async def game_route(_request: web.Request) -> web.Response:
        if answers:
            return web.json_response(answers.pop(0))
        return web.json_response({"errorCode": "RESOURCE_NOT_FOUND"}, status=404)

    application.router.add_get("/liveclientdata/allgamedata", game_route)
    async with serve(application) as game_url:
        settings = Settings(
            game_api_base_url=game_url,
            poll_interval_seconds=0.01,
            recordings_directory=tmp_path,
            league_client_lockfile=tmp_path / "no-lockfile",
        )
        stop_requested = asyncio.Event()
        recording_task = asyncio.create_task(
            record_until_stopped(settings, stop_requested, idle_poll_interval_seconds=0.01)
        )
        for _ in range(200):
            if await asyncio.to_thread(lambda: list(tmp_path.glob("*.jsonl.xz"))):
                break
            await asyncio.sleep(0.02)
        stop_requested.set()
        recording_paths = await recording_task
    assert len(recording_paths) == 1
    assert len(list(iter_game_frames(recording_paths[0]))) == 2


def a_compressed_recording_cut_short(tmp_path: Path) -> Path:
    whole_path = write_recording(tmp_path, player_name="nobody in particular")
    cut_path = tmp_path / "cut.jsonl.xz"
    cut_path.write_bytes(whole_path.read_bytes()[:-40])
    return cut_path


def a_recording_with_a_change_that_does_not_fit(tmp_path: Path) -> Path:
    # Every line reads, but a line between the two is missing: the change is to what it held.
    recording_path = tmp_path / "gap.jsonl"
    writer = RecordingWriter(recording_path)
    writer.write_started(
        started_at=datetime.datetime(2026, 10, 8, tzinfo=datetime.UTC),
        recorder_version="test",
        poll_interval_seconds=0.5,
    )
    writer.write_snapshot(received_at_seconds=0.0, payload=all_game_data(1.0))
    writer.write_ended(received_at_seconds=1.0, reason="game ended")
    writer.abandon()
    *first_lines, last_line = recording_path.read_text().splitlines()
    change_line = (
        '{"kind": "snapshot_delta", "received_at_seconds": 0.5, '
        '"operations": [{"op": "replace", "path": "/never/there", "value": 1}]}'
    )
    recording_path.write_text("\n".join([*first_lines, change_line, last_line]) + "\n")
    return recording_path


@pytest.mark.parametrize("command", ["score", "thresholds", "fit", "anonymize"])
def test_a_recording_with_a_line_missing_gets_one_line_too(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    gap_path = a_recording_with_a_change_that_does_not_fit(tmp_path)
    assert main([command, str(gap_path)]) == 1
    printed = capsys.readouterr()
    assert printed.out == ""
    assert printed.err.splitlines() == [
        f"leagueasymode: {gap_path} has a change that does not fit the answer before it"
    ]


@pytest.mark.parametrize("command", ["score", "thresholds", "fit", "anonymize", "replay", "doctor"])
def test_a_file_that_is_not_there_gets_one_line_and_a_failing_exit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    missing_path = tmp_path / "missing.jsonl.xz"
    assert main([command, str(missing_path)]) == 1
    printed = capsys.readouterr()
    assert printed.out == ""
    assert printed.err.splitlines() == [f"leagueasymode: {missing_path}: No such file or directory"]


@pytest.mark.parametrize("command", ["thresholds", "fit"])
def test_one_bad_recording_among_good_ones_is_named_and_nothing_is_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    good_path = write_recording(tmp_path, player_name="nobody in particular")
    missing_path = tmp_path / "missing.jsonl.xz"
    assert main([command, str(good_path), str(missing_path), "--write"]) == 1
    printed = capsys.readouterr()
    assert printed.out == ""
    assert str(missing_path) in printed.err
    assert len(printed.err.splitlines()) == 1


@pytest.mark.parametrize("command", ["score", "thresholds", "fit", "anonymize", "replay"])
def test_a_file_that_is_no_recording_gets_one_line_and_a_failing_exit_not_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    junk_path = tmp_path / "junk.jsonl"
    junk_path.write_text("junk\n")
    for unreadable_path in (junk_path, a_compressed_recording_cut_short(tmp_path)):
        assert main([command, str(unreadable_path)]) == 1
        error_lines = capsys.readouterr().err.splitlines()
        assert len(error_lines) == 1
        assert error_lines[0].startswith(f"leagueasymode: {unreadable_path}")
