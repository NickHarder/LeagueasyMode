"""What still stands of each base on the Howling Abyss, ARAM's map, from the kill feed.

The names, and the order the buildings fall in, are those of the owner's 38 recorded games of ARAM:
Mayhem: the outer turret (place 3), the inhibitor's turret (place 2), the inhibitor, then the two
nexus turrets (places 4 and 5) while the inhibitor is down.
"""

from typing import Final

import pytest
from pydantic import JsonValue

from game_payloads import (
    DEFAULT_PLAYERS,
    all_game_data,
    game_start_event,
    inhibitor_killed_event,
    inhibitor_respawned_event,
    turret_killed_event,
)
from leagueasymode.engine import OverlayEngine, compute_overlay_state
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.howling_abyss import howling_abyss_bases
from leagueasymode.overlay_state import HowlingAbyssBase
from test_engine_gaps import MISSES_BEFORE_NO_GAME, ScriptedGame

HOWLING_ABYSS: Final = 12
ALLY: Final = DEFAULT_PLAYERS[0].riot_id_game_name
ENEMY: Final = DEFAULT_PLAYERS[6].riot_id_game_name

type FeedEntry = dict[str, JsonValue]


def their_turret(event_id: int, event_time: float, place: int) -> FeedEntry:
    return turret_killed_event(event_id, event_time, f"Turret_TChaos_L1_P{place}_35{place}_0", ALLY)


def our_turret(event_id: int, event_time: float, place: int) -> FeedEntry:
    return turret_killed_event(
        event_id, event_time, f"Turret_TOrder_L1_P{place}_41{place}_0", ENEMY
    )


def their_inhibitor(event_id: int, event_time: float) -> FeedEntry:
    return inhibitor_killed_event(event_id, event_time, "Inhib_TChaos_L1_P1_2432143522_0", ALLY)


# The enemy's base falling, as in the recorded game of 2026-10-29, 01:45.
THEIR_BASE_FALLS: Final[tuple[FeedEntry, ...]] = (
    their_turret(1, 430.0, 3),
    their_turret(2, 540.0, 2),
    their_inhibitor(3, 830.0),
    their_turret(4, 843.0, 4),
    their_turret(5, 851.0, 5),
)


def answer_at(
    game_time_seconds: float,
    *later_events: FeedEntry,
    map_number: int = HOWLING_ABYSS,
    game_mode: str = "KIWI",
) -> JsonValue:
    events: list[FeedEntry] = [game_start_event(), *later_events]
    return all_game_data(game_time_seconds, events, map_number=map_number, game_mode=game_mode)


def snapshot_at(
    game_time_seconds: float,
    *later_events: FeedEntry,
    map_number: int = HOWLING_ABYSS,
    game_mode: str = "KIWI",
) -> GameSnapshot:
    return GameSnapshot.model_validate(
        answer_at(game_time_seconds, *later_events, map_number=map_number, game_mode=game_mode)
    )


def their_base(snapshot: GameSnapshot) -> tuple[str, int]:
    """The enemy's next building, and how many of their nexus turrets stand."""
    (base,) = [base for base in howling_abyss_bases(snapshot) if base.side == "enemy"]
    return base.next_building, base.nexus_turrets_standing


@pytest.mark.parametrize(
    ("fallen_count", "expected"),
    [
        (0, ("outer_turret", 2)),
        (1, ("inhibitor_turret", 2)),
        (2, ("inhibitor", 2)),
        (3, ("nexus_turret", 2)),
        (4, ("nexus_turret", 1)),
        (5, ("nexus", 0)),
    ],
)
def test_the_next_building_follows_the_order_they_fall_in(
    fallen_count: int, expected: tuple[str, int]
) -> None:
    assert their_base(snapshot_at(860.0, *THEIR_BASE_FALLS[:fallen_count])) == expected


def test_each_side_has_its_own_base_the_players_first() -> None:
    bases = howling_abyss_bases(
        snapshot_at(860.0, our_turret(1, 400.0, 3), their_turret(2, 430.0, 3))
    )
    assert bases == [
        HowlingAbyssBase(side="ally", next_building="inhibitor_turret", nexus_turrets_standing=2),
        HowlingAbyssBase(side="enemy", next_building="inhibitor_turret", nexus_turrets_standing=2),
    ]
    only_ours = howling_abyss_bases(snapshot_at(860.0, our_turret(1, 400.0, 3)))
    assert [base.next_building for base in only_ours] == ["inhibitor_turret", "outer_turret"]


def test_once_the_inhibitor_is_back_it_is_next_again_and_the_nexus_turrets_stay_down() -> None:
    one_turret_left = THEIR_BASE_FALLS[:4]
    # It is back 4:10 after it fell, whether or not the feed has said so yet.
    assert their_base(snapshot_at(1079.0, *one_turret_left)) == ("nexus_turret", 1)
    assert their_base(snapshot_at(1081.0, *one_turret_left)) == ("inhibitor", 1)
    back = inhibitor_respawned_event(6, 1080.0, "Inhib_TChaos_L1_P1_2432143522_0")
    assert their_base(snapshot_at(1085.0, *THEIR_BASE_FALLS, back)) == ("inhibitor", 0)
    down_again = their_inhibitor(7, 1200.0)
    assert their_base(snapshot_at(1210.0, *THEIR_BASE_FALLS, back, down_again)) == ("nexus", 0)


def test_a_player_on_the_red_side_has_the_bases_the_other_way_round() -> None:
    # Half of all games are played from there, and this is the same game seen from it.
    answer = all_game_data(
        845.0,
        [game_start_event(), *THEIR_BASE_FALLS[:4]],
        active_player_index=6,
        map_number=HOWLING_ABYSS,
        game_mode="KIWI",
    )
    assert howling_abyss_bases(GameSnapshot.model_validate(answer)) == [
        HowlingAbyssBase(side="ally", next_building="nexus_turret", nexus_turrets_standing=1),
        HowlingAbyssBase(side="enemy", next_building="outer_turret", nexus_turrets_standing=2),
    ]


def test_a_building_deeper_in_says_those_before_it_are_down() -> None:
    # No recorded game lacks one of them, but for the one whose feed started over, where nothing is
    # said. Should a feed lack one all the same, the next fall puts it right.
    assert their_base(snapshot_at(560.0, their_turret(1, 540.0, 2))) == ("inhibitor", 2)
    assert their_base(snapshot_at(840.0, their_inhibitor(1, 830.0))) == ("nexus_turret", 2)
    assert their_base(snapshot_at(1100.0, their_inhibitor(1, 830.0))) == ("inhibitor", 2)


def test_what_is_no_turret_of_either_base_changes_nothing() -> None:
    # Two of the recorded games of ARAM: Mayhem name an "Obelisk" as a turret killed.
    obelisk = turret_killed_event(2, 507.0, "Obelisk", ALLY)
    assert their_base(snapshot_at(510.0, their_turret(1, 430.0, 3), obelisk)) == (
        "inhibitor_turret",
        2,
    )
    # A turret announced twice has fallen once.
    twice = [*THEIR_BASE_FALLS[:4], their_turret(5, 844.0, 4)]
    assert their_base(snapshot_at(860.0, *twice)) == ("nexus_turret", 1)


def test_nothing_is_said_when_the_feed_may_have_missed_a_fall() -> None:
    # After a reconnect the game starts its feed over: what fell before is not in it, nor what
    # fell while the game was silent.
    restarted = {**game_start_event(), "EventID": 6, "EventTime": 1015.9}
    assert howling_abyss_bases(snapshot_at(1020.0, *THEIR_BASE_FALLS, restarted)) == []
    only_since = GameSnapshot.model_validate(
        all_game_data(1020.0, [restarted], map_number=HOWLING_ABYSS, game_mode="KIWI")
    )
    assert howling_abyss_bases(only_since) == []
    without_a_start = GameSnapshot.model_validate(
        all_game_data(600.0, [their_turret(1, 430.0, 3)], map_number=HOWLING_ABYSS)
    )
    assert howling_abyss_bases(without_a_start) == []


@pytest.mark.parametrize(
    "first_feed_after",
    [
        pytest.param([], id="an empty feed"),
        pytest.param([their_turret(0, 1016.0, 5)], id="a feed without a start"),
    ],
)
async def test_nothing_is_said_from_the_first_answer_after_a_reconnect_on(
    first_feed_after: list[FeedEntry],
) -> None:
    # The engine puts the entries from before in front of it, and by those alone it looked whole:
    # a nexus turret that fell in the silence still stood.
    before = answer_at(989.8, *THEIR_BASE_FALLS[:4])
    after = [
        all_game_data(time, first_feed_after, map_number=HOWLING_ABYSS, game_mode="KIWI")
        for time in (1016.3, 1016.8)
    ]
    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    back_whole = answer_at(1017.3, *THEIR_BASE_FALLS)
    engine = OverlayEngine(
        ScriptedGame([before, *silence, *after, back_whole]), poll_interval_seconds=0.5
    )
    await engine._take_one_answer()
    assert [base.next_building for base in engine.current_state.howling_abyss_bases] == [
        "outer_turret",
        "nexus_turret",
    ]
    for _ in silence:
        await engine._take_one_answer()
    for _ in after:
        await engine._take_one_answer()
        assert engine.current_state.is_game_running
        assert engine.current_state.howling_abyss_bases == []
    # A feed that comes back with all it had has missed nothing.
    await engine._take_one_answer()
    assert [base.next_building for base in engine.current_state.howling_abyss_bases] == [
        "outer_turret",
        "nexus",
    ]


def test_a_feed_started_over_before_any_building_can_fall_has_missed_none() -> None:
    early = {**game_start_event(), "EventID": 1, "EventTime": 95.0}
    snapshot = snapshot_at(560.0, early, their_turret(2, 430.0, 3))
    assert their_base(snapshot) == ("inhibitor_turret", 2)


@pytest.mark.parametrize("map_number", [11, 14, 30, 35])
def test_on_any_other_map_nothing_is_said(map_number: int) -> None:
    snapshot = snapshot_at(860.0, *THEIR_BASE_FALLS, map_number=map_number, game_mode="CLASSIC")
    assert howling_abyss_bases(snapshot) == []


def test_the_overlay_is_told_of_both_bases_in_plain_aram_and_mayhem() -> None:
    for game_mode in ("ARAM", "KIWI"):
        state = compute_overlay_state(answer_at(845.0, *THEIR_BASE_FALLS[:4], game_mode=game_mode))
        assert [
            (base.side, base.next_building, base.nexus_turrets_standing)
            for base in state.howling_abyss_bases
        ] == [("ally", "outer_turret", 2), ("enemy", "nexus_turret", 1)]
    assert compute_overlay_state(answer_at(845.0, map_number=11)).howling_abyss_bases == []
