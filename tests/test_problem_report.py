"""Problem reports: one click on the Mac sends what is needed to find what went wrong."""

import datetime
import itertools
import json
import lzma
from pathlib import Path
from typing import Final

import aiohttp
import pytest

from game_payloads import DEFAULT_PLAYERS, all_game_data
from leagueasymode.engine import OverlayEngine
from leagueasymode.engine_status import StatusBoard
from leagueasymode.game_api import GameApiClient
from leagueasymode.overlay_server import create_overlay_application
from leagueasymode.problem_report import (
    REPORTS_FOLDER,
    make_problem_report,
    player_identities,
    scrub,
)
from leagueasymode.recording.anonymize import anonymize_recording
from local_servers import serve, unused_local_url
from test_anonymize import (
    LATE_IDENTITIES,
    identity_strings,
    late_line,
    plain_recording,
    write_source_recording,
)

NOW: Final = datetime.datetime(2026, 10, 28, 21, 40, tzinfo=datetime.UTC)
SHADOW_STEP: Final = DEFAULT_PLAYERS[7]


def test_each_name_the_game_gave_is_known() -> None:
    identities = player_identities(all_game_data(60.0))
    assert SHADOW_STEP.riot_id in identities
    assert SHADOW_STEP.riot_id_game_name in identities
    assert player_identities(None) == set()


def test_names_and_the_home_folder_are_scrubbed(tmp_path: Path) -> None:
    text = (
        f"Traceback in /Users/someone/Library/x.py: {SHADOW_STEP.riot_id} killed "
        f"{SHADOW_STEP.riot_id_game_name}\n"
    )
    scrubbed = scrub(
        text, {SHADOW_STEP.riot_id, SHADOW_STEP.riot_id_game_name}, Path("/Users/someone")
    )
    assert scrubbed == "Traceback in ~/Library/x.py: [player] killed [player]\n"


def test_a_report_holds_the_facts_the_log_and_the_game_so_far_without_a_name(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    game = write_source_recording(tmp_path)
    game.rename(recordings / "game-now.jsonl.xz")
    (recordings / "crash-reports").mkdir()
    (recordings / "crash-reports" / "crash-1.json").write_text("{}")
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "engine.1.log").write_text(f"the last run, {SHADOW_STEP.riot_id} in it\nTraceback\n")
    (logs / "engine.log").write_text("".join(f"line {index}\n" for index in range(900)))
    board = StatusBoard(home_directory=tmp_path)
    report_directory = make_problem_report(
        recordings_directory=recordings,
        note=f"keys stopped, {SHADOW_STEP.riot_id_game_name} was there",
        app_facts={"engine": "Engine: running", "keyboard": "Keyboard: handed back once"},
        status_report=board.report(),
        engine_log=logs / "engine.log",
        identities={SHADOW_STEP.riot_id, SHADOW_STEP.riot_id_game_name},
        home_directory=tmp_path,
        now=NOW,
    )
    assert report_directory == recordings / REPORTS_FOLDER / "report-2026-10-28T21-40-00Z"
    names = sorted(path.name for path in report_directory.iterdir())
    assert names == [
        "engine-log.txt",
        "game-so-far.jsonl.xz",
        "previous-engine-log.txt",
        "report.json",
    ]
    report = json.loads((report_directory / "report.json").read_text())
    assert report["note"] == "keys stopped, [player] was there"
    assert report["app_facts"]["keyboard"] == "Keyboard: handed back once"
    assert report["crash_reports"] == ["crash-1.json"]
    # The recordings' folder, as names and sizes: what was recorded, closed and sent shows
    # without asking the owner to look (none of their games had reached the repository).
    assert [(item["name"], item["size_bytes"] > 0) for item in report["recordings"]] == [
        ("game-now.jsonl.xz", True)
    ]
    assert report["status"]["parts"]
    log_text = (report_directory / "engine-log.txt").read_text()
    assert log_text.startswith("line 400\n") and log_text.endswith("line 899\n")
    assert "[player]" in (report_directory / "previous-engine-log.txt").read_text()
    every_text = "\n".join(
        [
            (report_directory / "report.json").read_text(),
            (report_directory / "previous-engine-log.txt").read_text(),
            lzma.decompress((report_directory / "game-so-far.jsonl.xz").read_bytes()).decode(),
        ]
    )
    assert not [identity for identity in identity_strings() if identity in every_text]


def test_a_report_made_while_the_engine_stops_goes_without_its_game(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    write_source_recording(tmp_path).rename(recordings / "game-now.jsonl.xz")
    with caplog.at_level("INFO"):
        report_directory = make_problem_report(
            recordings_directory=recordings,
            note="",
            app_facts={},
            status_report=StatusBoard(home_directory=tmp_path).report(),
            engine_log=None,
            identities=set(),
            home_directory=tmp_path,
            now=NOW,
            is_stop_requested=lambda: True,
        )
    assert [path.name for path in report_directory.iterdir()] == ["report.json"]
    assert [record.getMessage() for record in caplog.records] == [
        "left the game out of the report: the engine was asked to stop"
    ]


def test_a_report_made_while_the_game_is_recorded_holds_no_name_added_meanwhile(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    plain_path = plain_recording(recordings)
    line_count = len(plain_path.read_bytes().splitlines())
    questions = itertools.count()

    def add_a_line_while_the_copy_is_written() -> bool:
        # The passes that find the identities come first; from the fourth on, any line will do.
        if next(questions) == 4 * line_count:
            with plain_path.open("a", encoding="utf-8") as recording_file:
                recording_file.write(late_line())
        return False

    report_directory = make_problem_report(
        recordings_directory=recordings,
        note="",
        app_facts={},
        status_report=StatusBoard(home_directory=tmp_path).report(),
        engine_log=None,
        identities=set(),
        home_directory=tmp_path,
        now=NOW,
        is_stop_requested=add_a_line_while_the_copy_is_written,
    )
    assert "Late Heron" in plain_path.read_text()
    game_text = lzma.decompress((report_directory / "game-so-far.jsonl.xz").read_bytes()).decode()
    assert not [identity for identity in LATE_IDENTITIES if identity in game_text]


def test_a_copy_lying_among_the_recordings_is_left_out_of_a_report_for_what_it_is(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    anonymize_recording(write_source_recording(tmp_path), recordings / "game-copy.jsonl")
    report_directory = make_problem_report(
        recordings_directory=recordings,
        note="",
        app_facts={},
        status_report=StatusBoard(home_directory=tmp_path).report(),
        engine_log=None,
        identities=set(),
        home_directory=tmp_path,
        now=NOW,
    )
    assert [path.name for path in report_directory.iterdir()] == ["report.json"]
    assert [(record.getMessage(), record.exc_info) for record in caplog.records] == [
        (
            "left the game out of the report: game-copy.jsonl.xz is already an anonymized copy;"
            " anonymize the recording it was made from",
            None,
        )
    ]


async def test_the_app_asks_for_a_report_and_nothing_else_can() -> None:
    asked: list[tuple[str, dict[str, str]]] = []

    async def make_report(note: str, app_facts: dict[str, str]) -> str:
        asked.append((note, app_facts))
        return "report-2026-10-28T21-40-00Z"

    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        async with serve(create_overlay_application(engine, make_report=make_report)) as url:
            body = {"note": "keys stopped", "app": {"engine": "Engine: running"}}
            async with session.post(url + "/report", json=body) as refused:
                refused_status = refused.status
            async with session.post(
                url + "/report", json=body, headers={"X-LeagueasyMode-Request": "report"}
            ) as made:
                made_status = made.status
                made_body = await made.json()
            async with session.post(
                url + "/report",
                json={"note": 5},
                headers={"X-LeagueasyMode-Request": "report"},
            ) as malformed:
                malformed_status = malformed.status
    assert (refused_status, made_status, malformed_status) == (403, 201, 400)
    assert made_body == {"report": "report-2026-10-28T21-40-00Z"}
    assert asked == [("keys stopped", {"engine": "Engine: running"})]


@pytest.mark.parametrize(
    "app_lines",
    [
        {"engine": "x" * 2001},
        {"k" * 101: "Engine: running"},
    ],
)
async def test_a_report_request_with_a_line_of_the_apps_too_long_is_refused(
    app_lines: dict[str, str],
) -> None:
    asked: list[str] = []

    async def make_report(note: str, _app_facts: dict[str, str]) -> str:
        asked.append(note)
        return "report-2026-10-28T21-40-00Z"

    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        async with serve(create_overlay_application(engine, make_report=make_report)) as url:
            headers = {"X-LeagueasyMode-Request": "report"}
            async with session.post(
                url + "/report", json={"note": "too long", "app": app_lines}, headers=headers
            ) as too_long:
                too_long_status = too_long.status
            longest_taken = {"k" * 100: "x" * 2000}
            async with session.post(
                url + "/report", json={"note": "fits", "app": longest_taken}, headers=headers
            ) as fitting:
                fitting_status = fitting.status
    assert (too_long_status, fitting_status) == (400, 201)
    assert asked == ["fits"]
