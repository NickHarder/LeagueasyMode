import dataclasses
from typing import Final

import pytest
from pydantic import JsonValue

from game_payloads import (
    DEFAULT_PLAYERS,
    all_game_data,
    baron_kill_event,
    dragon_kill_event,
    game_start_event,
    herald_kill_event,
    inhibitor_killed_event,
    inhibitor_respawned_event,
    inhibitor_respawning_soon_event,
    voidgrub_kill_event,
)
from leagueasymode.engine import compute_overlay_state
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.callouts import CalloutTracker
from leagueasymode.inference.objectives import buff_timers, inhibitor_timers, objective_timers
from leagueasymode.overlay_state import ObjectiveTimer

ALLY_JUNGLER: Final = DEFAULT_PLAYERS[1].riot_id_game_name
ENEMY_JUNGLER: Final = DEFAULT_PLAYERS[6].riot_id_game_name
ALLY_TOP: Final = DEFAULT_PLAYERS[0].riot_id_game_name


def snapshot_at(game_time_seconds: float, *later_events: dict[str, JsonValue]) -> GameSnapshot:
    events: list[dict[str, JsonValue]] = [game_start_event(), *later_events]
    return GameSnapshot.model_validate(all_game_data(game_time_seconds, events))


def timer_of(snapshot: GameSnapshot, objective: str) -> ObjectiveTimer:
    return next(timer for timer in objective_timers(snapshot) if timer.objective == objective)


def test_baron_waits_for_its_first_spawn() -> None:
    baron = timer_of(snapshot_at(600.0), "baron")
    assert baron.status == "not_spawned"
    assert baron.spawns_at_game_time_seconds == 1200.0
    # Confirmed by the owner for this season, so shown without the provisional mark.
    assert baron.is_rule_verified is True


def test_a_taken_baron_respawns_six_minutes_later() -> None:
    baron = timer_of(snapshot_at(1600.0, baron_kill_event(1, 1500.0, ENEMY_JUNGLER)), "baron")
    assert baron.status == "respawning"
    assert baron.spawns_at_game_time_seconds == 1860.0


def test_the_herald_spawns_once_and_is_gone_once_taken() -> None:
    assert timer_of(snapshot_at(600.0), "rift_herald").spawns_at_game_time_seconds == 900.0
    assert timer_of(snapshot_at(901.0), "rift_herald").status == "alive"
    taken = timer_of(snapshot_at(1000.0, herald_kill_event(1, 950.0, ALLY_JUNGLER)), "rift_herald")
    assert taken.status == "gone"
    assert taken.spawns_at_game_time_seconds is None


# The three "HordeKill" events of each recorded standard Rift game that carries them, in game
# seconds: 2026-10-29T20-04-25Z, 2026-11-14T21-50-10Z and 2026-11-14T22-36-25Z.
RECORDED_VOIDGRUB_KILL_SECONDS: Final = (
    (528.0, 540.8, 548.3),
    (515.8, 522.4, 524.3),
    (515.6, 522.3, 532.4),
)


@pytest.mark.parametrize("kill_seconds", RECORDED_VOIDGRUB_KILL_SECONDS)
def test_voidgrubs_are_gone_once_the_third_is_killed(
    kill_seconds: tuple[float, float, float],
) -> None:
    kills = [
        voidgrub_kill_event(index + 1, kill_time, ALLY_JUNGLER)
        for index, kill_time in enumerate(kill_seconds)
    ]
    # Each was killed while the timer said the Voidgrubs were up.
    for kill_index, kill_time in enumerate(kill_seconds):
        before_the_kill = snapshot_at(kill_time - 0.1, *kills[:kill_index])
        assert timer_of(before_the_kill, "voidgrubs").status == "alive"
    after_the_last = timer_of(snapshot_at(kill_seconds[-1], *kills), "voidgrubs")
    assert after_the_last.status == "gone"
    assert after_the_last.spawns_at_game_time_seconds is None
    assert timer_of(snapshot_at(700.0, *kills), "voidgrubs").status == "gone"


def test_dead_voidgrubs_are_not_suggested_while_enemies_are_down() -> None:
    # The first recorded game, at 10:34: two enemies down for 24 seconds, the Voidgrubs dead
    # since 9:08. Before the feed's event was read this said "Voidgrubs up, ... take it".
    def suggestions_at_634_seconds(*voidgrub_kills: dict[str, JsonValue]) -> list[str]:
        players = tuple(
            dataclasses.replace(seed, is_dead=True, respawn_timer_seconds=24.0)
            if seed.champion_name in {"Zed", "Lux"}
            else seed
            for seed in DEFAULT_PLAYERS
        )
        tracker = CalloutTracker()
        callouts = [
            callout
            for game_time_seconds in (633.0, 634.0)
            for callout in tracker.update(
                compute_overlay_state(
                    all_game_data(game_time_seconds, [game_start_event(), *voidgrub_kills], players)
                )
            )
        ]
        return [callout.text for callout in callouts if callout.kind == "suggestion"]

    kills = [
        voidgrub_kill_event(index + 1, kill_time, ENEMY_JUNGLER)
        for index, kill_time in enumerate(RECORDED_VOIDGRUB_KILL_SECONDS[0])
    ]
    assert any("Voidgrubs" in text for text in suggestions_at_634_seconds())
    assert not any("Voidgrubs" in text for text in suggestions_at_634_seconds(*kills))


def test_voidgrubs_leave_at_fourteen_forty_five_before_the_herald_comes() -> None:
    assert timer_of(snapshot_at(300.0), "voidgrubs").spawns_at_game_time_seconds == 480.0
    assert timer_of(snapshot_at(500.0), "voidgrubs").status == "alive"
    assert timer_of(snapshot_at(884.0), "voidgrubs").status == "alive"
    assert timer_of(snapshot_at(885.0), "voidgrubs").status == "gone"


def test_an_untaken_herald_leaves_at_nineteen_forty_five_before_baron_comes() -> None:
    assert timer_of(snapshot_at(1184.0), "rift_herald").status == "alive"
    assert timer_of(snapshot_at(1185.0), "rift_herald").status == "gone"


@pytest.mark.parametrize(
    ("objective", "spawns_at_seconds"),
    [("voidgrubs", 480.0), ("rift_herald", 900.0), ("baron", 1200.0)],
)
def test_an_epic_monster_is_up_from_the_moment_it_spawns(
    objective: str, spawns_at_seconds: float
) -> None:
    assert timer_of(snapshot_at(spawns_at_seconds - 0.1), objective).status == "not_spawned"
    assert timer_of(snapshot_at(spawns_at_seconds), objective).status == "alive"


def test_a_taken_baron_is_up_again_from_the_moment_it_respawns() -> None:
    baron_kill = baron_kill_event(1, 1500.0, ENEMY_JUNGLER)
    assert timer_of(snapshot_at(1859.9, baron_kill), "baron").status == "respawning"
    assert timer_of(snapshot_at(1860.0, baron_kill), "baron").status == "alive"


def test_every_spawn_rule_is_confirmed_for_this_season() -> None:
    timers = objective_timers(snapshot_at(600.0))
    assert [timer.is_rule_verified for timer in timers] == [True, True, True]


def test_the_baron_buff_lasts_three_minutes_for_the_team_that_took_it() -> None:
    buffs = buff_timers(snapshot_at(1600.0, baron_kill_event(1, 1500.0, ENEMY_JUNGLER)))
    assert [(buff.buff, buff.holder, buff.ends_at_game_time_seconds) for buff in buffs] == [
        ("baron", "enemy", 1680.0)
    ]


def test_an_expired_buff_is_not_shown() -> None:
    assert buff_timers(snapshot_at(1700.0, baron_kill_event(1, 1500.0, ENEMY_JUNGLER))) == []


def test_a_buff_is_over_the_moment_it_ends() -> None:
    baron_kill = baron_kill_event(1, 1500.0, ENEMY_JUNGLER)
    assert len(buff_timers(snapshot_at(1679.9, baron_kill))) == 1
    assert buff_timers(snapshot_at(1680.0, baron_kill)) == []


def test_the_elder_buff_lasts_two_and_a_half_minutes() -> None:
    elder_kill = dragon_kill_event(1, 2100.0, ALLY_JUNGLER, "Elder")
    buffs = buff_timers(snapshot_at(2150.0, elder_kill))
    assert [(buff.buff, buff.holder, buff.ends_at_game_time_seconds) for buff in buffs] == [
        ("elder", "ally", 2250.0)
    ]


def test_a_destroyed_inhibitor_respawns_five_minutes_later() -> None:
    inhibitor_kill = inhibitor_killed_event(1, 1800.0, "Inhib_TChaos_L2_P1_1_0", ALLY_TOP)
    inhibitors = inhibitor_timers(snapshot_at(1900.0, inhibitor_kill))
    assert [
        (timer.side, timer.lane, timer.respawns_at_game_time_seconds) for timer in inhibitors
    ] == [("enemy", "top", 2100.0)]


def test_an_inhibitor_is_back_the_moment_its_time_is_up() -> None:
    inhibitor_kill = inhibitor_killed_event(1, 1800.0, "Inhib_TChaos_L2_P1_1_0", ALLY_TOP)
    assert len(inhibitor_timers(snapshot_at(2099.9, inhibitor_kill))) == 1
    assert inhibitor_timers(snapshot_at(2100.0, inhibitor_kill)) == []


def test_an_inhibitor_named_as_the_game_names_it_is_timed() -> None:
    # The feed's name in the owner's Swiftplay of 2026-10-29: Chaos's bot inhibitor.
    inhibitor_kill = inhibitor_killed_event(1, 1800.0, "Inhib_TChaos_L0_P1_2971077479_0", ALLY_TOP)
    respawned = inhibitor_respawned_event(2, 2100.0, "Inhib_TChaos_L0_P1_2971077479_0")
    inhibitors = inhibitor_timers(snapshot_at(1900.0, inhibitor_kill))
    assert [
        (timer.side, timer.lane, timer.respawns_at_game_time_seconds) for timer in inhibitors
    ] == [("enemy", "bot", 2100.0)]
    assert inhibitor_timers(snapshot_at(2050.0, inhibitor_kill, respawned)) == []


def test_a_respawned_inhibitor_is_no_longer_shown() -> None:
    inhibitor_kill = inhibitor_killed_event(1, 1800.0, "Inhib_TOrder_L1_P1_1_0", ENEMY_JUNGLER)
    respawned = inhibitor_respawned_event(2, 2100.0, "Inhib_TOrder_L1_P1_1_0")
    assert inhibitor_timers(snapshot_at(2101.0, inhibitor_kill, respawned)) == []
    assert inhibitor_timers(snapshot_at(2101.0, inhibitor_kill)) == []


def test_an_inhibitor_announced_to_be_back_soon_is_timed_from_the_announcement() -> None:
    # The feed's word is the game's own: where it and the 5:00 of the rule disagree, it wins. How
    # long before the respawn it comes was seen on the Howling Abyss only, so it is provisional.
    name = "Inhib_TOrder_L1_P1_1_0"
    kill = inhibitor_killed_event(1, 1800.0, name, ENEMY_JUNGLER)
    early = inhibitor_respawning_soon_event(2, 2060.0, name)
    late = inhibitor_respawning_soon_event(2, 2095.0, name)
    (sooner,) = inhibitor_timers(snapshot_at(2061.0, kill, early))
    assert sooner.respawns_at_game_time_seconds == 2075.0
    assert not sooner.is_rule_verified
    # Past the rule's 2100 s, an inhibitor announced for later is still down.
    (later,) = inhibitor_timers(snapshot_at(2105.0, kill, late))
    assert later.respawns_at_game_time_seconds == 2110.0


def test_an_announcement_at_the_rules_time_leaves_the_timer_as_it_was() -> None:
    name = "Inhib_TOrder_L1_P1_1_0"
    kill = inhibitor_killed_event(1, 1800.0, name, ENEMY_JUNGLER)
    soon = inhibitor_respawning_soon_event(2, 2085.08, name)
    assert inhibitor_timers(snapshot_at(2086.0, kill, soon)) == inhibitor_timers(
        snapshot_at(2086.0, kill)
    )


def test_an_announcement_counts_for_its_own_inhibitor_and_its_latest_fall_only() -> None:
    name = "Inhib_TOrder_L1_P1_1_0"
    events = [
        inhibitor_killed_event(1, 1500.0, name, ENEMY_JUNGLER),
        inhibitor_respawning_soon_event(2, 1770.0, name),
        inhibitor_respawned_event(3, 1785.0, name),
        inhibitor_killed_event(4, 1800.0, name, ENEMY_JUNGLER),
        inhibitor_respawning_soon_event(5, 1810.0, "Inhib_TOrder_L2_P1_1_0"),
    ]
    (timer,) = inhibitor_timers(snapshot_at(1820.0, *events))
    assert (timer.lane, timer.respawns_at_game_time_seconds) == ("mid", 2100.0)
    assert timer.is_rule_verified


def test_an_inhibitor_name_never_seen_is_ignored() -> None:
    odd_kill = inhibitor_killed_event(1, 1800.0, "Barracks_Something_New", ALLY_TOP)
    assert inhibitor_timers(snapshot_at(1900.0, odd_kill)) == []
