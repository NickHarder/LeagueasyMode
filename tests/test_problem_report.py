"""Problem reports: one click on the Mac sends what is needed to find what went wrong."""

import asyncio
import datetime
import itertools
import json
import logging
import lzma
import traceback
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from pydantic import BaseModel, ValidationError

from game_payloads import DEFAULT_PLAYERS, all_game_data
from leagueasymode import cli
from leagueasymode.config import Settings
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


@pytest.mark.parametrize(
    ("text", "scrubbed"),
    [
        # As an error writes a value it was given.
        (
            "[type=int_type, input_value='Bo', input_type=str]",
            "[type=int_type, input_value='[player]', input_type=str]",
        ),
        ("{'riotIdGameName': 'Bo', 'level': 3}", "{'riotIdGameName': '[player]', 'level': 3}"),
        ('{"riotIdGameName": "Bo"}', '{"riotIdGameName": "[player]"}'),
        (r"{\"riotIdGameName\": \"Bo\"}", r"{\"riotIdGameName\": \"[player]\"}"),
        ("looked for Bo#EUW, of another tag", "looked for [player]#EUW, of another tag"),
        # A part of a word, or of another name.
        ("Body of 'Bobby', 'Jumbo' and Rainbo#NA1", "Body of 'Bobby', 'Jumbo' and Rainbo#NA1"),
    ],
)
def test_a_two_letter_name_is_scrubbed_where_it_stands_as_a_value(text: str, scrubbed: str) -> None:
    assert scrub(text, {"Bo"}, Path("/Users/someone")) == scrubbed


def test_a_two_letter_name_that_is_a_word_leaves_the_logs_own_words_alone() -> None:
    log = (
        "2026-10-28 21:40:12,345 ERROR an error in the engine at 21:40\n"
        "Traceback (most recent call last):\n"
        '  File "leagueasymode/engine.py", line 21, in run\n'
        "    if answer is None or as_of in answers:\n"
        "ValueError: no value at '/gameData' to add, 21 in all\n"
    )
    assert scrub(log, {"in", "at", "is", "or", "to", "21", "a"}, Path("/Users/someone")) == log


def test_a_player_with_a_tag_and_no_name_changes_nothing() -> None:
    identities = player_identities({"allPlayers": [{"riotId": "#NA1", "summonerName": ""}]})
    text = "[type=string_type, input_value='', input_type=str] at #1"
    assert scrub(text, identities, Path("/Users/someone")) == text


def test_a_two_letter_name_outside_ascii_is_no_word_of_the_logs_and_goes_everywhere() -> None:
    assert scrub("시우 killed 시우's rival", {"시우"}, Path("/Users/someone")) == (
        "[player] killed [player]'s rival"
    )


def an_error_naming(name: str) -> str:
    """What the engine's log holds of an error whose cause, message and note give a name."""

    class Player(BaseModel):
        level: int

    try:
        try:
            Player.model_validate({"level": name})
        except ValidationError as error:
            error.add_note(f"while reading {name}")
            raise RuntimeError(f"{name} has no level\n  nor has {name} a team") from error
    except RuntimeError as error:
        record = logging.LogRecord(
            "leagueasymode", logging.ERROR, __file__, 1, "an error in %s", ("the engine",),
            (type(error), error, error.__traceback__),
        )  # fmt: skip
        return logging.Formatter("%(asctime)s %(levelname)s %(message)s").format(record) + "\n"
    raise AssertionError("no error was raised")


def previous_log_of_a_report(tmp_path: Path, previous_log: str, identities: set[str]) -> str:
    """Return what a report holds of the last run's log."""
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "engine.log").write_text("")
    (logs / "engine.1.log").write_text(previous_log)
    (tmp_path / "recordings").mkdir()
    report_directory = make_problem_report(
        recordings_directory=tmp_path / "recordings",
        note="",
        app_facts={},
        status_report=StatusBoard(home_directory=tmp_path).report(),
        engine_log=logs / "engine.log",
        identities=identities,
        home_directory=tmp_path,
        now=NOW,
    )
    return (report_directory / "previous-engine-log.txt").read_text()


def test_the_last_runs_log_holds_no_name_this_run_does_not_know(tmp_path: Path) -> None:
    # The names of the run before are gone with it: what may hold one is left out, and the rest
    # still says what went wrong and where.
    own_line = "2026-10-28 21:39:00,120 INFO"
    asked_page = f'{own_line} 127.0.0.1 "GET /state.js HTTP/1.1" 200 512 "-" "Mozilla/5.0"\n'
    previous_log = previous_log_of_a_report(
        tmp_path,
        "Installed 26 packages in 40ms\n"
        + asked_page
        + an_error_naming("Past Rival")
        + f"{own_line} marked LeBlanc's Flash\n"
        + "error: input_value='Past Rival#NA1'\n"
        + 'future: <Task finished exception=ValueError("Past Rival")>\n'
        + "nobody is called Past Rival#NA1\n"
        + f"{own_line} looked up Past Rival#NA1\n"
        + f"{own_line} stopped\n",
        identities={SHADOW_STEP.riot_id},
    )
    assert "Past" not in previous_log
    assert "Rival" not in previous_log
    kept_lines = previous_log.splitlines()
    assert kept_lines[0] == "Installed 26 packages in 40ms"
    assert kept_lines[1] + "\n" == asked_page
    assert kept_lines[2].endswith("ERROR an error in the engine")
    assert kept_lines.count("Traceback (most recent call last):") == 2
    assert "pydantic_core._pydantic_core.ValidationError: [left out: may hold a name]" in kept_lines
    assert "The above exception was the direct cause of the following exception:" in kept_lines
    assert sum(line.endswith(", in an_error_naming") for line in kept_lines) == 2
    assert kept_lines[-7:] == [
        "RuntimeError: [left out: may hold a name]",
        f"{own_line} marked LeBlanc's Flash",
        "error: input_value=[left out: may hold a name]",
        "future: <Task finished exception=ValueError([left out: may hold a name]",
        "[left out: may hold a name]",
        f"{own_line} [left out: may hold a name]",
        f"{own_line} stopped",
    ]


def test_errors_that_came_together_keep_their_kinds_and_none_of_their_messages(
    tmp_path: Path,
) -> None:
    # What a group of tasks raises is a group of errors, which Python draws inside a frame.
    name = "Past Rival"
    message_of_three_lines = f"{name}\nPast\n  {name}"
    raised_errors: list[Exception] = [KeyError(name)]
    try:
        raise ValueError(message_of_three_lines)
    except ValueError as error:
        raised_errors.append(error)
    try:
        inner_group = ExceptionGroup(f"of {name}", raised_errors)
        raise ExceptionGroup(f"for {name}", [OSError(name), inner_group])
    except ExceptionGroup as group:
        drawn_group = "".join(traceback.format_exception(group))
    assert drawn_group.count("Past") == 7
    own_line = "2026-10-28 21:39:00,120 INFO"
    previous_log = previous_log_of_a_report(
        tmp_path,
        f"{own_line} an error\n{drawn_group}{own_line} marked LeBlanc's Flash\n",
        identities=set(),
    )
    assert "Past" not in previous_log
    assert "Rival" not in previous_log
    kept_lines = previous_log.splitlines()
    assert "  + Exception Group Traceback (most recent call last):" in kept_lines
    assert "  | ExceptionGroup: [left out: may hold a name]" in kept_lines
    assert "    | OSError: [left out: may hold a name]" in kept_lines
    assert "      | KeyError: [left out: may hold a name]" in kept_lines
    assert "      | ValueError: [left out: may hold a name]" in kept_lines
    assert "    +---------------- 2 ----------------" in kept_lines
    assert sum("test_problem_report.py" in line for line in kept_lines) == 2
    assert kept_lines[-1] == f"{own_line} marked LeBlanc's Flash"


def test_a_last_runs_log_cut_in_the_middle_of_an_errors_message_holds_none_of_it(
    tmp_path: Path,
) -> None:
    long_message = "".join(f"  Past Rival did {count}\n" for count in range(600))
    previous_log = previous_log_of_a_report(
        tmp_path,
        "Traceback (most recent call last):\n"
        '  File "engine.py", line 5, in run\n'
        f"ValueError: too much\n{long_message}",
        identities=set(),
    )
    assert previous_log.splitlines() == [
        "Traceback (most recent call last):",
        '  File "engine.py", line 5, in run',
        "ValueError: [left out: may hold a name]",
    ]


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


@pytest.mark.parametrize(
    ("is_stopping", "expected_names"),
    [(False, ["game-so-far.jsonl.xz", "report.json"]), (True, ["report.json"])],
)
async def test_the_engines_reports_go_without_the_game_once_it_is_asked_to_stop(
    tmp_path: Path, *, is_stopping: bool, expected_names: list[str]
) -> None:
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    write_source_recording(tmp_path).rename(recordings / "game-now.jsonl.xz")
    settings = Settings(recordings_directory=recordings, send_games_to="")
    status = StatusBoard(home_directory=tmp_path)
    stop_requested = asyncio.Event()
    if is_stopping:
        stop_requested.set()
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        game_sender = cli._game_sender(session, settings, status)
        make_report = cli._report_maker(engine, status, game_sender, settings, stop_requested)
        report_name = await make_report("", {})
    report_directory = recordings / REPORTS_FOLDER / report_name
    assert sorted(path.name for path in report_directory.iterdir()) == expected_names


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
