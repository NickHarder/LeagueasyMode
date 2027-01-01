"""A game whose feed starts over after a reconnect keeps what the feed said before it.

One of the 47 recorded games did that (the ARAM: Mayhem of 2026-10-29T01-25-31Z, silent from 989.8
to 1016.3 on its clock): its next answer held one entry in the place of 87, a new "GameStart" of
the reconnect's time, numbered from 0. The scoreboard kept everything.

No recorded Rift game had a reconnect. The last four tests pin, on made-up games, what the kept feed
means there and beyond the one that was recorded: a kill after it paid at its own victim's level,
though the game gives it the number of a kill before it; the dragons and turrets still counted; a
second reconnect; and the last game's moments told once each.
"""

import dataclasses
import datetime
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from game_payloads import (
    ACTIVE_PLAYER_INDEX,
    DEFAULT_PLAYERS,
    PlayerSeed,
    all_game_data,
    champion_kill_event,
    dragon_kill_event,
    game_start_event,
    inhibitor_killed_event,
    turret_killed_event,
)
from leagueasymode.doctor import examine_recording
from leagueasymode.engine import OverlayEngine
from leagueasymode.finished_games import read_finished_game
from leagueasymode.game_state import GameSnapshot
from leagueasymode.game_summary import feed_moments
from leagueasymode.inference.gold import GoldTracker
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


# A Rift game's feed, by the names its scoreboard has: you kill the enemy's Zed, your jungler takes
# a dragon and you the enemy's outer mid turret. After the reconnect Zed kills you.
YOUR_NAME: Final = DEFAULT_PLAYERS[ACTIVE_PLAYER_INDEX].riot_id_game_name
ZEDS_NAME: Final = DEFAULT_PLAYERS[7].riot_id_game_name
RIFT_FEED_BEFORE: Final = [
    game_start_event(),
    champion_kill_event(1, 300.0, YOUR_NAME, ZEDS_NAME, []),
    dragon_kill_event(2, 400.0, DEFAULT_PLAYERS[1].riot_id_game_name),
    turret_killed_event(3, 600.0, "Turret_TChaos_L1_P3_1_0", YOUR_NAME),
]
# The game numbers the new feed from 0, so this kill has the number the first kill had.
RIFT_LATER_KILL: Final = champion_kill_event(1, 1040.0, ZEDS_NAME, YOUR_NAME, [])
RIFT_FEED_AFTER: Final = [RECONNECTED, RIFT_LATER_KILL]
RECONNECTED_AGAIN: Final[dict[str, JsonValue]] = {**game_start_event(), "EventTime": 1500.0}
LAST_KILL: Final = champion_kill_event(1, 1520.0, "Ahri Player", "Zed", [])


def rift_players(your_level: int, zeds_level: int) -> tuple[PlayerSeed, ...]:
    levels = {"Ahri": your_level, "Zed": zeds_level}
    return tuple(
        dataclasses.replace(seed, level=levels.get(seed.champion_name, seed.level))
        for seed in DEFAULT_PLAYERS
    )


def zeds_gold_after(feeds: list[list[dict[str, JsonValue]]]) -> int:
    """Zed's estimated gold after three answers of a Rift game, each with one of the feeds.

    Zed is level 3 at the first answer, where his death to the first kill is first seen. You are
    level 11 at the second, where your death to the later kill is first seen, and 13 at the third.
    """
    feed_tracker = FeedTracker()
    gold_tracker = GoldTracker()
    answers = zip((989.8, 1045.0, 1100.0), feeds, ((9, 3), (11, 9), (13, 9)), strict=True)
    estimates = [
        gold_tracker.update(
            feed_tracker.with_whole_feed(
                GameSnapshot.model_validate(
                    all_game_data(game_time_seconds, feed, players=rift_players(*levels))
                )
            ),
            None,
        )
        for game_time_seconds, feed, levels in answers
    ]
    return estimates[-1][("CHAOS", "zed")].total_gold


def test_a_kill_after_a_reconnect_is_paid_at_its_own_victims_level() -> None:
    # A kill pays by the level its victim had when it was first seen, kept by the kill's number.
    # Under the number the game gives it, the later kill would be paid at the first one's level 3.
    restarted = zeds_gold_after([RIFT_FEED_BEFORE, RIFT_FEED_AFTER, RIFT_FEED_AFTER])
    # The same game told in one feed, the later kill under a number of its own.
    one_feed = [*RIFT_FEED_BEFORE, {**RIFT_LATER_KILL, "EventID": 4}]
    never_restarted = zeds_gold_after([RIFT_FEED_BEFORE, one_feed, one_feed])
    assert restarted == never_restarted


async def test_the_rifts_dragon_and_turret_from_before_a_reconnect_are_still_counted() -> None:
    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    engine = OverlayEngine(
        ScriptedGame(
            [
                all_game_data(989.8, RIFT_FEED_BEFORE),
                *silence,
                all_game_data(1016.3, [RECONNECTED]),
                all_game_data(1045.0, RIFT_FEED_AFTER),
            ]
        ),
        poll_interval_seconds=0.5,
    )
    await engine._take_one_answer()
    before = engine.current_state
    assert before.dragon is not None
    assert before.dragon.ally_dragon_count == 1
    assert [(lane.side, lane.lane, lane.turrets_down) for lane in before.structures] == [
        ("enemy", "mid", 1)
    ]
    for _ in silence:
        await engine._take_one_answer()
    assert not engine.current_state.is_game_running
    for _ in range(2):
        await engine._take_one_answer()
        state = engine.current_state
        assert state.dragon is not None
        assert state.dragon.ally_dragon_count == 1
        assert state.structures == before.structures


def test_two_reconnects_keep_all_three_feeds() -> None:
    feeds = [
        FEED_BEFORE,
        [RECONNECTED],
        FEED_AFTER,
        [RECONNECTED_AGAIN],
        [RECONNECTED_AGAIN, LAST_KILL],
    ]
    assert feed_kept(feeds) == [
        *WHOLE_FEED,
        (5, "GameStart", 1500.0),
        (6, "ChampionKill", 1520.0),
    ]


def test_the_last_games_moments_tell_each_kill_once_on_both_sides_of_a_reconnect() -> None:
    tracker = FeedTracker()
    snapshots = [
        tracker.with_whole_feed(GameSnapshot.model_validate(all_game_data(game_time_seconds, feed)))
        for game_time_seconds, feed in (
            (989.8, RIFT_FEED_BEFORE),
            (1016.3, [RECONNECTED]),
            (1045.0, RIFT_FEED_AFTER),
        )
    ]
    moments = feed_moments(snapshots[-1])
    assert [(moment.game_time_seconds, moment.kind, moment.side) for moment in moments] == [
        (300.0, "kill", "ally"),
        (400.0, "dragon", "ally"),
        (600.0, "turret", "ally"),
        (1040.0, "kill", "enemy"),
    ]
