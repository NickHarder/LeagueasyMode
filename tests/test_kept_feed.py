"""A game whose feed starts over after a reconnect keeps what the feed said before it.

One of the 47 recorded games did that (the ARAM: Mayhem of 2026-10-29T01-25-31Z, silent from 989.8
to 1016.3 on its clock): its next answer held one entry in the place of 87, a new "GameStart" of
the reconnect's time, numbered from 0. The scoreboard kept everything.
"""

import datetime
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from game_payloads import (
    all_game_data,
    champion_kill_event,
    game_start_event,
    inhibitor_killed_event,
)
from leagueasymode.doctor import examine_recording
from leagueasymode.engine import OverlayEngine
from leagueasymode.finished_games import read_finished_game
from leagueasymode.game_state import GameSnapshot
from leagueasymode.kept_feed import FeedTracker
from leagueasymode.recording.writer import RecordingWriter
from leagueasymode.scoring import read_recorded_game
from test_engine_gaps import MISSES_BEFORE_NO_GAME, ScriptedGame

HOWLING_ABYSS: Final = 12
FIRST_KILL: Final = champion_kill_event(1, 300.0, "Ahri Player", "Zed", [])
INHIBITOR_DOWN: Final = inhibitor_killed_event(
    2, 900.0, "Inhib_TChaos_L1_P1_2432143522_0", "Ahri Player"
)
RECONNECTED: Final[dict[str, JsonValue]] = {**game_start_event(), "EventTime": 1015.9}
LATER_KILL: Final = champion_kill_event(1, 1040.0, "Zed", "Ahri Player", [])
FEED_BEFORE: Final = [game_start_event(), FIRST_KILL, INHIBITOR_DOWN]
FEED_AFTER: Final = [RECONNECTED, LATER_KILL]


def mayhem_at(game_time_seconds: float, feed: list[dict[str, JsonValue]]) -> JsonValue:
    return all_game_data(game_time_seconds, events=feed, map_number=HOWLING_ABYSS, game_mode="KIWI")


def feed_kept(feeds: list[list[dict[str, JsonValue]]]) -> list[tuple[int, str, float]]:
    """The number, name and time of each entry kept after an answer with each of the feeds."""
    tracker = FeedTracker()
    snapshots = [
        tracker.with_whole_feed(GameSnapshot.model_validate(mayhem_at(1000.0 + index, feed)))
        for index, feed in enumerate(feeds)
    ]
    return [
        (event.event_id, event.event_name, event.event_time_seconds)
        for event in snapshots[-1].event_list.events
    ]


WHOLE_FEED: Final = [
    (0, "GameStart", 0.0),
    (1, "ChampionKill", 300.0),
    (2, "InhibKilled", 900.0),
    (3, "GameStart", 1015.9),
    (4, "ChampionKill", 1040.0),
]


def test_a_feed_that_goes_on_is_left_as_it_is() -> None:
    tracker = FeedTracker()
    for feed in ([], FEED_BEFORE[:1], FEED_BEFORE):
        snapshot = GameSnapshot.model_validate(mayhem_at(950.0, feed))
        assert tracker.with_whole_feed(snapshot) is snapshot


def test_a_feed_that_starts_over_goes_on_from_the_one_before() -> None:
    assert feed_kept([FEED_BEFORE, [RECONNECTED]]) == WHOLE_FEED[:4]
    assert feed_kept([FEED_BEFORE, [RECONNECTED], FEED_AFTER]) == WHOLE_FEED


def test_an_empty_feed_on_the_way_back_loses_nothing() -> None:
    assert feed_kept([FEED_BEFORE, []]) == WHOLE_FEED[:3]
    assert feed_kept([FEED_BEFORE, [], FEED_AFTER]) == WHOLE_FEED


def test_a_feed_that_comes_back_whole_is_not_told_twice() -> None:
    assert feed_kept([FEED_BEFORE, [], FEED_BEFORE]) == WHOLE_FEED[:3]
    assert feed_kept([FEED_BEFORE, [RECONNECTED], FEED_BEFORE]) == WHOLE_FEED[:3]


async def test_an_inhibitor_down_before_a_reconnect_is_still_down_after_it() -> None:
    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    engine = OverlayEngine(
        ScriptedGame([mayhem_at(989.8, FEED_BEFORE), *silence, mayhem_at(1016.3, [RECONNECTED])]),
        poll_interval_seconds=0.5,
    )
    await engine._take_one_answer()
    timers_before = engine.current_state.inhibitors
    assert [timer.respawns_at_game_time_seconds for timer in timers_before] == [1150.0]
    for _ in silence:
        await engine._take_one_answer()
    assert not engine.current_state.is_game_running
    await engine._take_one_answer()
    assert engine.current_state.inhibitors == timers_before


async def test_a_new_game_starts_without_the_last_ones_feed() -> None:
    # A game's feed begins at a time of its own (45 different ones in 46 recorded games). Beginning
    # at the last game's it would pass for that feed gone on, kept or not.
    new_games_start: dict[str, JsonValue] = {**game_start_event(), "EventTime": 0.03}
    engine = OverlayEngine(
        ScriptedGame([mayhem_at(989.8, FEED_BEFORE), mayhem_at(20.0, [new_games_start])]),
        poll_interval_seconds=0.5,
    )
    await engine._take_one_answer()
    assert engine.current_state.inhibitors
    await engine._take_one_answer()
    assert engine.current_state.inhibitors == []


def write_a_game_with_a_reconnect(directory: Path) -> Path:
    writer = RecordingWriter(directory / "game.jsonl", keyframe_interval_seconds=60.0)
    writer.write_started(
        started_at=datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC),
        recorder_version="test",
        poll_interval_seconds=0.5,
    )
    for index, payload in enumerate(
        (
            mayhem_at(989.8, FEED_BEFORE),
            mayhem_at(1016.3, [RECONNECTED]),
            mayhem_at(1045.0, FEED_AFTER),
        )
    ):
        writer.write_snapshot(received_at_seconds=float(index), payload=payload)
    writer.write_ended(received_at_seconds=130.0, reason="game ended")
    return writer.close()


def test_a_recording_with_a_reconnect_ends_with_the_whole_games_feed(tmp_path: Path) -> None:
    recording_path = write_a_game_with_a_reconnect(tmp_path)
    last_snapshots = [
        read_recorded_game(recording_path).minute_snapshots[-1],
        read_finished_game(recording_path).last_snapshot,
    ]
    for last_snapshot in last_snapshots:
        assert last_snapshot is not None
        assert [
            (event.event_id, event.event_name, event.event_time_seconds)
            for event in last_snapshot.event_list.events
        ] == WHOLE_FEED


def test_the_doctor_counts_the_events_from_before_a_reconnect(tmp_path: Path) -> None:
    checkup = examine_recording(write_a_game_with_a_reconnect(tmp_path))
    assert checkup.event_counts == {"GameStart": 2, "ChampionKill": 2, "InhibKilled": 1}
