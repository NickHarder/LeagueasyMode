"""Swiftplay (gameMode SWIFTPLAY): the Rift's map without the standard Rift's objective rules.

The two recorded Swiftplay games (2026-10-29T04-00-16Z and 2026-10-30T00-32-22Z) contradict the
standard rules: the Elder Dragon died after two elemental dragons (932.3 s and 999.7 s) while the
timer showed an elemental dragon respawning, Baron died at 1161.6 s while "not spawned" until
20:00 and again 335.7 s after his first death while "respawning" for 360, and neither game has
one Herald or Voidgrub event though both were announced and suggested. From 25:26 the second
game's structures fall by themselves: a turret's killer is the turret, an inhibitor's "Unknown".
The event names and times below are those games'.
"""

from typing import Final

from pydantic import JsonValue

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import (
    DEFAULT_PLAYERS,
    all_game_data,
    baron_kill_event,
    dragon_kill_event,
    game_start_event,
    inhibitor_killed_event,
    turret_killed_event,
)
from leagueasymode.engine import compute_overlay_state
from leagueasymode.inference.callouts import CalloutTracker
from leagueasymode.inference.clues import ClueTracker
from leagueasymode.overlay_state import OverlayState

ALLY_TOP: Final = DEFAULT_PLAYERS[0].riot_id_game_name
ENEMY_JUNGLER: Final = DEFAULT_PLAYERS[6].riot_id_game_name
# The player's team is Order in these games.
ALLY_MID_INHIBITOR_TURRET: Final = "Turret_TOrder_L1_P1_1209122387_0"
ALLY_MID_INHIBITOR: Final = "Inhib_TOrder_L1_P1_2786523670_0"
ENEMY_TOP_INHIBITOR_TURRET: Final = "Turret_TChaos_L2_P1_2555066350_0"
ENEMY_TOP_INHIBITOR: Final = "Inhib_TChaos_L2_P1_2351107073_0"
ALLY_BOT_INHIBITOR: Final = "Inhib_TOrder_L0_P1_2971077479_0"


def state_at(
    game_time_seconds: float, *later_events: dict[str, JsonValue], game_mode: str = "SWIFTPLAY"
) -> OverlayState:
    events: list[dict[str, JsonValue]] = [game_start_event(), *later_events]
    return compute_overlay_state(
        all_game_data(game_time_seconds, events, game_mode=game_mode),
        patch_stats=fixture_patch_stats(),
        clue_tracker=ClueTracker(),
    )


def callout_texts(states: list[OverlayState]) -> list[str]:
    # What is said of objectives and structures; the other kinds are not this file's.
    tracker = CalloutTracker()
    texts: list[str] = []
    for state in states:
        for callout in tracker.update(state):
            is_about_objectives = callout.kind in {"objective_soon", "inhibitor_open", "suggestion"}
            if is_about_objectives and callout.text not in texts:
                texts.append(callout.text)
    return texts


def test_swiftplay_shows_no_dragon_or_epic_monster_timer() -> None:
    # 19:10, 11 seconds before the first recorded game's Baron died.
    swiftplay = state_at(1150.0)
    assert swiftplay.is_summoners_rift
    assert swiftplay.dragon is None
    assert swiftplay.objectives == []
    assert swiftplay.contests == []
    # The standard Rift keeps every timer, at the settled spawn times.
    standard = state_at(1150.0, game_mode="CLASSIC")
    assert standard.dragon is not None
    assert standard.dragon.spawns_at_game_time_seconds == 300.0
    assert [
        (timer.objective, timer.spawns_at_game_time_seconds) for timer in standard.objectives
    ] == [("voidgrubs", None), ("rift_herald", 900.0), ("baron", 1200.0)]
    assert [contest.objective for contest in standard.contests] == ["dragon"]


def test_swiftplay_announces_and_suggests_no_objective() -> None:
    # The seconds at which the standard rules announced Dragon, Voidgrubs, Herald and Baron.
    announced_seconds = (239.0, 240.5, 419.0, 420.1, 839.0, 840.5, 1139.0, 1140.4)
    assert callout_texts([state_at(seconds) for seconds in announced_seconds]) == []
    standard = callout_texts(
        [state_at(seconds, game_mode="CLASSIC") for seconds in announced_seconds]
    )
    assert standard == ["Dragon in 1:00", "Voidgrubs in 1:00", "Herald in 1:00", "Baron in 1:00"]


def test_swiftplay_still_shows_the_buffs_the_feed_announces() -> None:
    elder_and_baron = (
        dragon_kill_event(1, 932.3, ENEMY_JUNGLER, "Elder"),
        baron_kill_event(2, 1161.6, ENEMY_JUNGLER),
    )
    assert [buff.buff for buff in state_at(940.0, *elder_and_baron[:1]).buffs] == ["elder"]
    assert [buff.buff for buff in state_at(1170.0, *elder_and_baron).buffs] == ["baron"]


def test_a_structure_players_take_in_swiftplay_is_timed_and_called_out() -> None:
    # The first game: the mid inhibitor turret fell to a player at 18:21, the inhibitor at 18:27.
    turret_down = turret_killed_event(1, 1101.6, ALLY_MID_INHIBITOR_TURRET, ENEMY_JUNGLER)
    inhibitor_down = inhibitor_killed_event(2, 1107.5, ALLY_MID_INHIBITOR, ENEMY_JUNGLER)
    open_state = state_at(1102.0, turret_down)
    assert callout_texts([state_at(1101.0), open_state]) == ["Your mid inhibitor is open"]
    (timer,) = state_at(1108.0, turret_down, inhibitor_down).inhibitors
    assert (timer.side, timer.lane, timer.respawns_at_game_time_seconds) == ("ally", "mid", 1407.5)


def test_swiftplays_structures_falling_by_themselves_start_no_timer_and_no_callout() -> None:
    # The second game, from 25:26: a turret named as its own killer, an inhibitor's as "Unknown".
    player_took_turret = turret_killed_event(1, 1293.8, ALLY_MID_INHIBITOR_TURRET, ENEMY_JUNGLER)
    turret_fell = turret_killed_event(
        2, 1546.3, ENEMY_TOP_INHIBITOR_TURRET, ENEMY_TOP_INHIBITOR_TURRET
    )
    inhibitors_fell = (
        inhibitor_killed_event(3, 1562.2, ALLY_MID_INHIBITOR, "Unknown"),
        inhibitor_killed_event(4, 1608.2, ENEMY_TOP_INHIBITOR, "Unknown"),
        inhibitor_killed_event(5, 1618.4, ALLY_BOT_INHIBITOR, "Unknown"),
    )
    before = state_at(1545.0, player_took_turret)
    after_turret = state_at(1547.0, player_took_turret, turret_fell)
    after_all = state_at(1620.0, player_took_turret, turret_fell, *inhibitors_fell)
    assert callout_texts([before, after_turret, after_all]) == []
    assert after_all.inhibitors == []
    # The turrets are down all the same, and an inhibitor that fell is not shown as open.
    assert [
        (lane.side, lane.lane, lane.turrets_down, lane.is_inhibitor_exposed)
        for lane in after_all.structures
    ] == [("ally", "mid", 1, False), ("enemy", "top", 1, False)]
    assert [lane.is_inhibitor_exposed for lane in before.structures] == [True]


def test_on_the_standard_rift_the_same_killer_names_are_read_as_ever() -> None:
    # No recorded standard game has such a kill, so nothing is assumed about one there.
    inhibitor_down = inhibitor_killed_event(1, 1562.2, ALLY_MID_INHIBITOR, "Unknown")
    (timer,) = state_at(1570.0, inhibitor_down, game_mode="CLASSIC").inhibitors
    assert timer.respawns_at_game_time_seconds == 1862.2
