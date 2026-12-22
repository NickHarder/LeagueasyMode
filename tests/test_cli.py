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


@pytest.mark.parametrize("command", ["score", "anonymize", "replay"])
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
