"""Games played without the app: which of a match history they are, and what is kept of each."""

import datetime
import json
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from game_payloads import all_game_data
from leagueasymode.doctor import examine_recordings
from leagueasymode.engine_status import StatusBoard
from leagueasymode.finished_games import recordings_in
from leagueasymode.league_client import GAMEFLOW_SESSION_PATH
from leagueasymode.match_history import ListedGame, games_on_page
from leagueasymode.missed_games import (
    REASON_FETCHED,
    fetched_stems,
    missed_game_stem,
    missed_games,
    recorded_game_ids,
    recorded_starts,
    write_missed_game,
)
from leagueasymode.problem_report import make_problem_report
from leagueasymode.recording.file_format import (
    ClientResource,
    RecordingEnded,
    RecordingStarted,
)
from leagueasymode.recording.reader import iter_recording_lines
from leagueasymode.recording.resend import plan_resend
from leagueasymode.recording.sender import (
    MISSED_GAMES_FOLDER,
    SENT_LOG_NAME,
    close_stale_recordings,
    finish_interrupted_recordings,
    finished_recordings,
)
from leagueasymode.recording.writer import RecordingWriter
from match_history_client import PlayedGame, details_path_of, timeline_path_of

EVENING: Final = datetime.datetime(2026, 11, 20, 18, 0, tzinfo=datetime.UTC)
LONG_AGO: Final = EVENING - datetime.timedelta(days=30)


def minutes(number: float) -> datetime.timedelta:
    return datetime.timedelta(minutes=number)


def listed(
    game_id: int, created_at: datetime.datetime, *, lasted_minutes: float = 30
) -> ListedGame:
    played = PlayedGame(game_id, created_at, round(lasted_minutes * 60))
    page: list[JsonValue] = [played.listed()]
    [game] = games_on_page({"games": {"games": page}}) or []
    return game


@pytest.mark.parametrize(
    ("started_after_minutes", "is_missed"),
    [
        (-2, True),
        # The two clocks may differ a little.
        (-0.5, False),
        # 44 of 45 recorded games: 17 to 25 seconds after the game was created.
        (0.35, False),
        # The app opened in the middle of the game: 487 seconds in one recorded game.
        (487 / 60, False),
        # The duration leaves out the loading, so a game ends up to 4 minutes later than it says.
        (33, False),
        (36, True),
    ],
)
def test_a_game_is_missed_when_no_recording_starts_within_its_time(
    started_after_minutes: float, is_missed: bool
) -> None:
    game = listed(7, EVENING, lasted_minutes=30)
    recorded = [EVENING + minutes(started_after_minutes)]
    assert missed_games([game], recorded, LONG_AGO) == ([game] if is_missed else [])


def test_a_recording_counts_for_one_game_the_last_created_before_it() -> None:
    # The app was opened between two games: the second's recording starts three minutes after the
    # first ended, within the first's margin, and is not the first's.
    first = listed(7, EVENING, lasted_minutes=30)
    second = listed(8, EVENING + minutes(33), lasted_minutes=30)
    recorded = [EVENING + minutes(33.3)]
    assert missed_games([second, first], recorded, LONG_AGO) == [first]


def test_a_game_recorded_in_two_parts_leaves_the_others_missed() -> None:
    first, second, third = (listed(hour, EVENING + minutes(60 * hour)) for hour in (1, 2, 3))
    recorded = [EVENING + minutes(120.3), EVENING + minutes(130)]
    assert missed_games([third, second, first], recorded, LONG_AGO) == [first, third]


def test_a_recording_that_names_its_game_counts_for_that_one_alone() -> None:
    first = listed(7, EVENING, lasted_minutes=30)
    second = listed(8, EVENING + minutes(60), lasted_minutes=30)
    # Three minutes after the first ended, of a game the history does not list, or not yet.
    unlisted_start = EVENING + minutes(33)
    assert missed_games([second, first], [unlisted_start], LONG_AGO, {unlisted_start: 9}) == [
        first,
        second,
    ]
    # The clocks of the Mac and of the game's server are two minutes apart.
    early_start = EVENING + minutes(58)
    assert missed_games([second, first], [early_start], LONG_AGO, {early_start: 8}) == [first]


def test_no_game_older_than_the_start_is_missed() -> None:
    old = listed(7, EVENING - minutes(1))
    new = listed(8, EVENING + minutes(1))
    assert missed_games([new, old], [], EVENING) == [new]


def test_the_recordings_and_the_sent_log_both_say_what_was_recorded(tmp_path: Path) -> None:
    for name in (
        "game-2026-11-01T18-00-21Z.jsonl.xz",
        # A second recording begun in the same second, one still open, and a copy.
        "game-2026-11-02T18-00-21Z-2.jsonl.xz",
        "game-2026-11-03T18-00-21Z.jsonl",
        "game-2026-11-04T18-00-21Z-anonymized.jsonl.xz",
        # None of these is a recording, or says when it started.
        "game-2026-11-05T18-00-21Z.jsonl.xz.partial",
        "game-2026-13-45T18-00-21Z.jsonl.xz",
        "my-game.jsonl.xz",
        "notes.txt",
    ):
        (tmp_path / name).write_bytes(b"")
    # Its recording was removed from the Mac since.
    sent_log = {"sent": ["game-2026-10-31T18-00-21Z", "2026-10-27-game-1"]}
    (tmp_path / SENT_LOG_NAME).write_text(json.dumps(sent_log))
    assert [f"{start:%m-%d %H:%M:%S %Z}" for start in recorded_starts(tmp_path)] == [
        "10-31 18:00:21 UTC",
        "11-01 18:00:21 UTC",
        "11-02 18:00:21 UTC",
        "11-03 18:00:21 UTC",
        "11-04 18:00:21 UTC",
    ]
    assert recorded_starts(tmp_path / "no-such-folder") == []


def open_recording(directory: Path, name: str, session: JsonValue | None) -> RecordingWriter:
    """A recording still open, with the client's answer on which game it is when there is one."""
    writer = RecordingWriter(directory / f"{name}.jsonl")
    writer.write_started(started_at=EVENING, recorder_version="test", poll_interval_seconds=1.0)
    writer.write_snapshot(received_at_seconds=0.0, payload=all_game_data(10.0))
    if session is not None:
        writer.write_client_resource(0.1, GAMEFLOW_SESSION_PATH, session)
    writer.write_snapshot(received_at_seconds=1.0, payload=all_game_data(11.0))
    return writer


def test_a_recording_names_its_game_where_the_client_said_it(tmp_path: Path) -> None:
    session: JsonValue = {"phase": "InProgress", "gameData": {"gameId": 5210000042}}
    # One left open by an engine that stopped, and one closed.
    open_recording(tmp_path, "game-2026-11-01T18-00-21Z", session).abandon()
    open_recording(tmp_path, "game-2026-11-02T18-00-21Z", session).close()
    # The client did not run, or named no game; a copy's ids are made up.
    open_recording(tmp_path, "game-2026-11-03T18-00-21Z", None).close()
    open_recording(tmp_path, "game-2026-11-04T18-00-21Z", {"gameData": {"gameId": 0}}).close()
    open_recording(tmp_path, "game-2026-11-05T18-00-21Z-anonymized", session).close()
    # None of these can be read.
    (tmp_path / "game-2026-11-06T18-00-21Z.jsonl.xz").write_bytes(b"")
    (tmp_path / "game-2026-11-07T18-00-21Z.jsonl.xz").write_bytes(b"not xz")
    (tmp_path / "game-2026-11-08T18-00-21Z.jsonl").mkdir()
    assert recorded_game_ids(tmp_path) == {
        datetime.datetime(2026, 11, day, 18, 0, 21, tzinfo=datetime.UTC): 5210000042
        for day in (1, 2)
    }
    assert recorded_game_ids(tmp_path / "no-such-folder") == {}


@pytest.mark.parametrize(
    "page",
    [
        None,
        [],
        "a page",
        {"games": []},
        {"games": {"gameCount": 0}},
        {"games": {"games": {"0": {}}}},
        # A list of games none of which is worded as one.
        {"games": {"games": ["a game", {"gameId": 7}]}},
        {"games": {"games": [{"gameId": 7, "gameCreation": 10**17, "gameDuration": 1800}]}},
        {"games": {"games": [{"gameId": 7, "gameCreation": "soon", "gameDuration": 1800}]}},
    ],
)
def test_a_page_of_another_shape_is_none(page: JsonValue) -> None:
    assert games_on_page(page) is None


def test_a_page_is_read_game_by_game() -> None:
    good = PlayedGame(7, EVENING)
    odd: dict[str, JsonValue] = {**good.listed(), "gameId": 8, "gameDuration": None}
    games = games_on_page({"games": {"games": [good.listed(), odd]}})
    assert games is not None
    assert [(game.game_id, game.created_at, game.duration_seconds) for game in games] == [
        (7, EVENING, 1800)
    ]
    assert games_on_page({"games": {"games": []}}) == []


def write_one(missed_directory: Path, played: PlayedGame) -> Path:
    return write_missed_game(
        missed_directory,
        listed(played.game_id, played.created_at),
        [
            (details_path_of(played), played.details()),
            (timeline_path_of(played), played.timeline()),
        ],
        played.created_at + datetime.timedelta(days=2),
    )


def test_a_fetched_game_is_kept_in_the_format_of_a_recording(tmp_path: Path) -> None:
    played = PlayedGame(5210000007, EVENING)
    missed_directory = tmp_path / MISSED_GAMES_FOLDER
    kept_path = write_one(missed_directory, played)
    assert kept_path.name == "missed-2026-11-20T18-00-00Z.jsonl.xz"
    assert [path.name for path in missed_directory.iterdir()] == [kept_path.name]
    header, details, timeline, ending = iter_recording_lines(kept_path)
    assert isinstance(header, RecordingStarted)
    assert header.started_at == EVENING
    assert isinstance(details, ClientResource) and isinstance(timeline, ClientResource)
    assert (details.path, details.payload) == (details_path_of(played), played.details())
    assert (timeline.path, timeline.payload) == (timeline_path_of(played), played.timeline())
    # When it was fetched, as every line of a recording says when it came.
    assert details.received_at_seconds == 2 * 24 * 60 * 60
    assert isinstance(ending, RecordingEnded)
    assert ending.reason == REASON_FETCHED
    assert "match history" in ending.reason


def test_what_was_fetched_is_known_by_its_file_or_once_sent_by_the_log(tmp_path: Path) -> None:
    missed_directory = tmp_path / MISSED_GAMES_FOLDER
    assert fetched_stems(missed_directory) == frozenset()
    kept_path = write_one(missed_directory, PlayedGame(7, EVENING))
    sent_stem = missed_game_stem(listed(8, EVENING + minutes(60)))
    (missed_directory / SENT_LOG_NAME).write_text(json.dumps({"sent": [sent_stem]}))
    assert fetched_stems(missed_directory) == {
        kept_path.name.removesuffix(".jsonl.xz"),
        "missed-2026-11-20T19-00-00Z",
    }


def test_nothing_that_reads_recordings_takes_a_fetched_game_for_one(tmp_path: Path) -> None:
    write_one(tmp_path / MISSED_GAMES_FOLDER, PlayedGame(7, EVENING))
    assert finished_recordings(tmp_path) == []
    assert recordings_in(tmp_path) == []
    assert recorded_starts(tmp_path) == []
    assert finish_interrupted_recordings(tmp_path) == []
    assert close_stale_recordings(tmp_path, EVENING.timestamp() + 10**9) == []
    assert examine_recordings(tmp_path).lines == ("0 recording(s): 0 with damage signs, 0 without",)
    assert plan_resend(tmp_path, "owner/games").games_to_send == ()
    report_directory = make_problem_report(
        recordings_directory=tmp_path,
        note="",
        app_facts={},
        status_report=StatusBoard().report(),
        engine_log=None,
        identities=set(),
        home_directory=tmp_path,
        now=EVENING,
    )
    assert [path.name for path in report_directory.iterdir()] == ["report.json"]
    assert json.loads((report_directory / "report.json").read_text())["recordings"] == []
