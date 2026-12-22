"""Off the Rift: on ARAM, its Mayhem or Arena, the Rift's own widgets are left out."""

import dataclasses
from typing import Final

import pytest
from pydantic import JsonValue

from game_payloads import (
    DEFAULT_PLAYERS,
    PlayerSeed,
    all_game_data,
    dragon_kill_event,
    game_start_event,
    inhibitor_killed_event,
    inhibitor_respawning_soon_event,
    turret_killed_event,
)
from leagueasymode.engine import compute_overlay_state
from leagueasymode.inference.backs import BackTracker
from leagueasymode.inference.clues import ClueTracker
from leagueasymode.inference.experience import ExperienceTracker
from leagueasymode.inference.gold import GoldTracker
from leagueasymode.inference.jungle_path import JunglePathTracker
from leagueasymode.inference.wards import WardTracker
from leagueasymode.overlay_state import OverlayState

HOWLING_ABYSS: Final = 12
ENEMY_KILLER: Final = DEFAULT_PLAYERS[7].riot_id_game_name
ALLY_INHIBITOR: Final = "Inhib_TOrder_L1_P1_1_0"
# When an inhibitor fell, was announced to be back soon and was back, in game seconds: every
# "InhibRespawningSoon" of the 47 recorded games, all in ARAM: Mayhem (2026-10-29 to 2026-11-06).
RECORDED_ANNOUNCED_RESPAWNS: Final = (
    (1470.358, 1705.345, 1720.302),
    (1420.951, 1655.963, 1670.943),
    (960.046, 1195.069, 1210.029),
    (802.933, 1037.945, 1052.899),
    (1606.153, 1841.161, 1856.128),
    (1899.319, 2134.350, 2149.295),
    (887.176, 1122.253, 1137.143),
    (1056.286, 1291.364, 1306.282),
)


def answer(
    map_number: int, game_mode: str, players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS
) -> JsonValue:
    events = [
        game_start_event(),
        dragon_kill_event(1, 300.0, ENEMY_KILLER),
        turret_killed_event(2, 400.0, "Turret_TOrder_L2_P3_1_0", ENEMY_KILLER),
        inhibitor_killed_event(3, 500.0, "Inhib_TOrder_L1_P1_1_0", ENEMY_KILLER),
    ]
    return all_game_data(600.0, events, players=players, map_number=map_number, game_mode=game_mode)


def state_of(
    map_number: int, game_mode: str, players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS
) -> OverlayState:
    return compute_overlay_state(
        answer(map_number, game_mode, players),
        clue_tracker=ClueTracker(),
        jungle_tracker=JunglePathTracker(),
        ward_tracker=WardTracker(),
        gold_tracker=GoldTracker(),
        experience_tracker=ExperienceTracker(),
        back_tracker=BackTracker(),
    )


def test_on_the_rift_its_widgets_are_there() -> None:
    state = state_of(11, "CLASSIC")
    assert state.is_summoners_rift
    assert state.dragon is not None
    assert state.objectives
    assert state.structures
    assert all(card.gold is not None for card in state.players)
    assert all(card.level_estimate is not None for card in state.players)
    assert state.team_gold is not None
    assert state.win_chance is not None


def test_off_the_rift_only_what_holds_everywhere_is_shown() -> None:
    state = state_of(HOWLING_ABYSS, "ARAM")
    assert state.is_game_running
    assert not state.is_summoners_rift
    assert state.dragon is None
    assert state.objectives == []
    assert state.buffs == []
    assert state.structures == []
    assert state.jungle_paths == []
    assert state.camp_timers == []
    assert state.control_wards == []
    assert state.contests == []
    assert all(card.location is None for card in state.players)
    # The players hold on any map. The gold, experience and backs models and the win chance
    # were set for the Rift's income, levels and fountain, so they stay hidden until tuned on
    # ARAM's games (the owner, 2026-10-28: "yes hide them in aram until tuned").
    assert len(state.players) == len(DEFAULT_PLAYERS)
    assert all(card.gold is None for card in state.players)
    assert all(card.level_estimate is None for card in state.players)
    assert all(card.last_back is None for card in state.players)
    assert state.team_gold is None
    assert state.win_chance is None


@pytest.mark.parametrize(
    ("map_number", "game_mode"), [(30, "CHERRY"), (12, "ARAM"), (11, "CUSTOM")]
)
def test_eight_players_a_side_without_positions_all_have_a_card(
    map_number: int, game_mode: str
) -> None:
    # What Arena may send: 16 players in the two teams its past games list, and no positions.
    without_positions = [dataclasses.replace(seed, position="") for seed in DEFAULT_PLAYERS]
    teams = (without_positions[:5], without_positions[5:])
    eight_a_side = tuple(
        dataclasses.replace(team[place % 5], riot_id_game_name=f"{side} {place}")
        for side, team in enumerate(teams)
        for place in range(8)
    )
    state = state_of(map_number, game_mode, eight_a_side)
    assert state.is_game_running
    assert [card.side for card in state.players] == ["ally"] * 8 + ["enemy"] * 8
    assert {(card.role, card.role_confidence) for card in state.players} == {("", "guess")}


def test_on_the_rift_an_inhibitors_timer_is_confirmed() -> None:
    (timer,) = state_of(11, "CLASSIC").inhibitors
    assert timer.is_rule_verified


def test_in_aram_an_inhibitor_comes_back_after_four_minutes_ten() -> None:
    # The owner, 2026-10-29: "no ARAM timers except inhib". The Rift's 5:00 stood in, unconfirmed,
    # until recorded ARAMs set it: in the owner's 38 games of ARAM: Mayhem each of the 32
    # inhibitors that came back did so 250 seconds after it fell, to the second. Now confirmed.
    (timer,) = state_of(HOWLING_ABYSS, "ARAM").inhibitors
    assert timer.side == "ally"
    assert timer.lane == "mid"
    assert timer.respawns_at_game_time_seconds == 750.0
    assert timer.is_rule_verified


def test_on_another_map_the_rifts_inhibitor_time_stands_in_unconfirmed() -> None:
    (timer,) = state_of(30, "CHERRY").inhibitors
    assert timer.respawns_at_game_time_seconds == 800.0
    assert not timer.is_rule_verified


@pytest.mark.parametrize(("fell_at", "announced_at", "back_at"), RECORDED_ANNOUNCED_RESPAWNS)
def test_an_announced_inhibitor_is_timed_to_when_the_recorded_games_had_it_back(
    fell_at: float, announced_at: float, back_at: float
) -> None:
    events = [
        game_start_event(),
        inhibitor_killed_event(1, fell_at, ALLY_INHIBITOR, ENEMY_KILLER),
        inhibitor_respawning_soon_event(2, announced_at, ALLY_INHIBITOR),
    ]
    in_aram = compute_overlay_state(
        all_game_data(announced_at + 1.0, events, map_number=HOWLING_ABYSS, game_mode="KIWI")
    )
    (timer,) = in_aram.inhibitors
    assert timer.respawns_at_game_time_seconds == pytest.approx(back_at, abs=0.1)
    assert timer.is_rule_verified
    # On a map whose respawn time is not known, the announcement corrects the Rift's 5:00 that
    # stands in, 50 seconds late here.
    elsewhere = compute_overlay_state(
        all_game_data(announced_at + 1.0, events, map_number=30, game_mode="CHERRY")
    )
    (corrected_timer,) = elsewhere.inhibitors
    assert corrected_timer.respawns_at_game_time_seconds == pytest.approx(back_at, abs=0.15)


def test_on_another_map_an_announcement_at_the_rifts_time_confirms_it() -> None:
    events = [
        game_start_event(),
        inhibitor_killed_event(1, 500.0, ALLY_INHIBITOR, ENEMY_KILLER),
        inhibitor_respawning_soon_event(2, 785.0, ALLY_INHIBITOR),
    ]
    (timer,) = compute_overlay_state(
        all_game_data(790.0, events, map_number=30, game_mode="CHERRY")
    ).inhibitors
    assert timer.respawns_at_game_time_seconds == 800.0
    assert timer.is_rule_verified


def test_an_answer_without_a_map_counts_as_the_rift() -> None:
    assert state_of(0, "").is_summoners_rift
