import pytest

from leagueasymode.inference.callouts import CALLOUT_RULES, CalloutRules, CalloutTracker
from leagueasymode.overlay_state import (
    CooldownTimer,
    DragonTimer,
    LevelEstimate,
    NumbersWindow,
    ObjectiveTimer,
    OverlayState,
    PlayerCard,
    PlayerIntel,
)


def enemy(champion_name: str, level: int) -> PlayerCard:
    return PlayerCard(
        champion_name=champion_name,
        side="enemy",
        position="MIDDLE",
        level=level,
        is_dead=False,
        respawns_at_game_time_seconds=None,
    )


def dragon_spawning_at(spawns_at_seconds: float) -> DragonTimer:
    return DragonTimer(
        objective="dragon",
        status="respawning",
        spawns_at_game_time_seconds=spawns_at_seconds,
        ally_dragon_count=0,
        enemy_dragon_count=1,
        soul_type=None,
        soul_holder=None,
    )


def state_at(
    game_time_seconds: float,
    players: list[PlayerCard] | None = None,
    numbers_window: NumbersWindow | None = None,
    dragon: DragonTimer | None = None,
    objectives: list[ObjectiveTimer] | None = None,
) -> OverlayState:
    return OverlayState(
        is_game_running=True,
        game_time_seconds=game_time_seconds,
        dragon=dragon,
        objectives=objectives or [],
        players=players or [],
        numbers_window=numbers_window,
    )


def test_an_enemy_reaching_level_six_is_called_out_once() -> None:
    tracker = CalloutTracker()
    assert tracker.update(state_at(400.0, [enemy("Zed", 5)])) == []
    first = tracker.update(state_at(401.0, [enemy("Zed", 6)]))
    assert [callout.text for callout in first] == ["Zed is level 6"]
    assert first[0].kind == "level_spike"
    again = tracker.update(state_at(402.0, [enemy("Zed", 6)]))
    assert [callout.callout_id for callout in again] == [first[0].callout_id]


def test_a_callout_is_shown_for_a_few_seconds_then_gone() -> None:
    tracker = CalloutTracker()
    tracker.update(state_at(400.0, [enemy("Zed", 10)]))
    shown = tracker.update(state_at(401.0, [enemy("Zed", 11)]))
    assert shown[0].shown_until_game_time_seconds == 401.0 + CALLOUT_RULES.shown_seconds
    assert (
        tracker.update(state_at(401.0 + CALLOUT_RULES.shown_seconds + 0.5, [enemy("Zed", 11)]))
        == []
    )


def test_levels_already_reached_when_the_overlay_starts_are_not_called_out() -> None:
    assert CalloutTracker().update(state_at(1200.0, [enemy("Zed", 16)])) == []


def test_a_numbers_window_opening_is_called_out() -> None:
    tracker = CalloutTracker()
    tracker.update(state_at(900.0))
    window = NumbersWindow(
        ally_dead_count=0,
        enemy_dead_count=2,
        ends_at_game_time_seconds=925.0,
        enemies_back_at_game_time_seconds=[925.0, 925.0],
    )
    callouts = tracker.update(state_at(901.0, numbers_window=window))
    assert [(callout.kind, callout.text) for callout in callouts] == [
        ("numbers_window", "2 enemies down for 0:24")
    ]


def test_an_objective_a_minute_away_is_called_out() -> None:
    tracker = CalloutTracker()
    tracker.update(state_at(630.0, dragon=dragon_spawning_at(700.0)))
    callouts = tracker.update(state_at(640.5, dragon=dragon_spawning_at(700.0)))
    assert [(callout.kind, callout.text) for callout in callouts] == [
        ("objective_soon", "Dragon in 1:00")
    ]


def test_an_objective_first_seen_inside_its_last_minute_is_called_out_with_the_time_left() -> None:
    # The overlay starts mid-game, or the game answers again after a silence: at 4:39 the first
    # dragon is 21 seconds away, not a minute.
    tracker = CalloutTracker()
    callouts = tracker.update(state_at(279.0, dragon=dragon_spawning_at(300.0)))
    assert [callout.text for callout in callouts] == ["Dragon in 0:21"]
    baron = ObjectiveTimer(
        objective="baron",
        status="respawning",
        spawns_at_game_time_seconds=1860.0,
        is_rule_verified=False,
    )
    late_callouts = tracker.update(state_at(1829.5, objectives=[baron]))
    assert [callout.text for callout in late_callouts] == ["Baron in ~0:31"]


def test_a_provisional_spawn_time_is_called_out_as_such() -> None:
    baron = ObjectiveTimer(
        objective="baron",
        status="not_spawned",
        spawns_at_game_time_seconds=1200.0,
        is_rule_verified=False,
    )
    tracker = CalloutTracker()
    tracker.update(state_at(1130.0, objectives=[baron]))
    callouts = tracker.update(state_at(1140.5, objectives=[baron]))
    assert [callout.text for callout in callouts] == ["Baron in ~1:00"]


def test_a_new_game_starts_the_callouts_over() -> None:
    tracker = CalloutTracker()
    tracker.update(state_at(400.0, [enemy("Zed", 5)]))
    tracker.update(state_at(401.0, [enemy("Zed", 6)]))
    tracker.update(state_at(10.0, [enemy("Zed", 5)]))
    callouts = tracker.update(state_at(11.0, [enemy("Zed", 6)]))
    assert [callout.text for callout in callouts] == ["Zed is level 6"]


def test_what_changed_while_the_game_was_silent_is_not_called_out_as_news() -> None:
    # A reconnect of three minutes, in which two enemies reached 11, one finished an item and a
    # marked Flash came back.
    tracker = CalloutTracker()
    before = state_at(719.0, [enemy("Zed", 10), enemy_with_items("Caitlyn", [])])
    tracker.update(before.model_copy(update={"cooldowns": [zed_flash_timer()]}))
    tracker.update(OverlayState(is_game_running=False))
    caitlyn = enemy_with_items("Caitlyn", ["Infinity Edge"]).model_copy(update={"level": 11})
    after = state_at(901.0, [enemy("Zed", 11), caitlyn])
    assert tracker.update(after) == []
    # From there on what changes is news again.
    callouts = tracker.update(state_at(901.5, [enemy("Zed", 16), caitlyn]))
    assert [callout.text for callout in callouts] == ["Zed is level 16"]


def test_what_is_so_right_after_a_silence_is_called_out_unless_it_was_before() -> None:
    baron = ObjectiveTimer(
        objective="baron",
        status="respawning",
        spawns_at_game_time_seconds=940.0,
        is_rule_verified=True,
    )
    tracker = CalloutTracker()
    tracker.update(state_at(719.0, dragon=dragon_spawning_at(770.0)))
    callouts = tracker.update(state_at(765.0, dragon=dragon_spawning_at(770.0), objectives=[baron]))
    # The dragon was called out before the silence.
    assert callouts == []
    late_callouts = tracker.update(state_at(900.0, objectives=[baron]))
    assert [callout.text for callout in late_callouts] == ["Baron in 0:40"]


def test_a_few_missed_answers_do_not_cost_a_callout() -> None:
    tracker = CalloutTracker()
    tracker.update(state_at(900.0, [enemy("Zed", 10)]))
    callouts = tracker.update(state_at(909.0, [enemy("Zed", 11)]))
    assert [callout.text for callout in callouts] == ["Zed is level 11"]


def test_no_game_is_no_callout() -> None:
    assert CalloutTracker().update(OverlayState(is_game_running=False)) == []


def enemy_with_items(champion_name: str, finished_item_names: list[str]) -> PlayerCard:
    return enemy(champion_name, 9).model_copy(
        update={
            "item_gold": 3400 * len(finished_item_names),
            "finished_item_names": finished_item_names,
        }
    )


def test_an_enemy_finishing_an_item_is_called_out_once() -> None:
    tracker = CalloutTracker()
    tracker.update(state_at(900.0, [enemy_with_items("Caitlyn", [])]))
    callouts = tracker.update(state_at(901.0, [enemy_with_items("Caitlyn", ["Infinity Edge"])]))
    assert [(callout.kind, callout.text) for callout in callouts] == [
        ("item_spike", "Caitlyn finished Infinity Edge")
    ]
    later = tracker.update(state_at(920.0, [enemy_with_items("Caitlyn", ["Infinity Edge"])]))
    assert later == []


def test_items_owned_when_the_catalog_arrives_are_not_called_out() -> None:
    tracker = CalloutTracker()
    before_catalog = enemy("Caitlyn", 9)  # item_gold None: the catalog is not known yet
    after_catalog = enemy("Caitlyn", 9).model_copy(
        update={"item_gold": 3400, "finished_item_names": ["Infinity Edge"]}
    )
    tracker.update(state_at(900.0, [before_catalog]))
    assert tracker.update(state_at(901.0, [after_catalog])) == []


def zed_flash_timer() -> CooldownTimer:
    return CooldownTimer(
        cooldown_id="Zed-flash-600.0",
        champion_name="Zed",
        spell="flash",
        spell_name="Flash",
        label="F",
        marked_at_game_time_seconds=600.0,
        ready_at_game_time_seconds=900.0,
    )


def test_a_marked_spell_coming_back_is_called_out_once() -> None:
    tracker = CalloutTracker()
    running = state_at(899.5).model_copy(update={"cooldowns": [zed_flash_timer()]})
    assert tracker.update(running) == []
    back = tracker.update(state_at(900.0))
    assert [callout.text for callout in back] == ["Zed's Flash is up"]
    assert back[0].kind == "cooldown_ready"
    assert [callout.text for callout in tracker.update(state_at(900.5))] == ["Zed's Flash is up"]


def test_a_marked_ultimate_coming_back_is_called_out_by_name() -> None:
    tracker = CalloutTracker()
    ultimate = zed_flash_timer().model_copy(
        update={"cooldown_id": "Zed-ultimate-600.0", "spell": "ultimate", "spell_name": "ultimate"}
    )
    tracker.update(state_at(899.5).model_copy(update={"cooldowns": [ultimate]}))
    assert [callout.text for callout in tracker.update(state_at(900.0))] == ["Zed's ultimate is up"]


def enemy_close_to_six(
    game_time_seconds: float, seconds_to_six: float, band_seconds: float
) -> PlayerCard:
    return enemy("Zed", 5).model_copy(
        update={
            "level_estimate": LevelEstimate(
                experience=2300,
                band_experience=round(band_seconds * 9),
                progress_to_next_level=580 / 680,
                next_power_level=6,
                power_level_at_game_time_seconds=game_time_seconds + seconds_to_six,
                power_level_band_seconds=band_seconds,
            )
        }
    )


def test_an_enemy_close_to_a_power_level_is_called_out_once() -> None:
    tracker = CalloutTracker()
    assert tracker.update(state_at(300.0, [enemy_close_to_six(300.0, 30.0, 10.0)])) == []
    soon = tracker.update(state_at(310.0, [enemy_close_to_six(310.0, 15.0, 10.0)]))
    assert [(callout.kind, callout.text) for callout in soon] == [
        ("level_soon", "Zed hits 6 in ~0:15")
    ]
    again = tracker.update(state_at(312.0, [enemy_close_to_six(312.0, 13.0, 10.0)]))
    assert [callout.callout_id for callout in again] == [soon[0].callout_id]


def test_an_unsure_estimate_of_a_power_level_is_not_called_out() -> None:
    tracker = CalloutTracker()
    tracker.update(state_at(300.0, [enemy_close_to_six(300.0, 30.0, 40.0)]))
    assert tracker.update(state_at(310.0, [enemy_close_to_six(310.0, 15.0, 40.0)])) == []


def enemy_jungler(
    start_count: int,
    start_games: int,
    role: str = "JUNGLE",
    *,
    is_dead: bool = False,
    kill_involvement_count: int = 0,
) -> PlayerCard:
    return PlayerCard(
        champion_name="Vi",
        side="enemy",
        position="",
        role=role,
        role_confidence="likely",
        level=1,
        is_dead=is_dead,
        kill_involvement_count=kill_involvement_count,
        respawns_at_game_time_seconds=None,
        intel=PlayerIntel(
            ranked=None,
            recent_game_count=start_games,
            recent_win_count=0,
            streak=0,
            champion_game_count=0,
            champion_win_count=0,
            usual_position="JUNGLE",
            is_off_role=False,
            jungle_start_side="red",
            jungle_start_half="top",
            jungle_start_count=start_count,
            jungle_start_games=start_games,
        ),
    )


def test_where_the_enemy_jungler_usually_starts_is_called_out_before_the_camps_spawn() -> None:
    tracker = CalloutTracker()
    first = tracker.update(state_at(20.0, [enemy_jungler(3, 4)]))
    assert [(callout.kind, callout.text) for callout in first] == [
        ("jungle_start", "Vi usually starts red, top side (3 of 4)")
    ]
    again = tracker.update(state_at(21.0, [enemy_jungler(3, 4)]))
    assert [callout.callout_id for callout in again] == [first[0].callout_id]


def test_a_jungle_start_is_not_called_out_once_the_camps_are_up() -> None:
    assert CalloutTracker().update(state_at(95.0, [enemy_jungler(3, 4)])) == []


def test_a_jungler_with_no_clear_habit_or_another_role_is_not_called_out() -> None:
    assert CalloutTracker().update(state_at(20.0, [enemy_jungler(3, 5)])) == []
    assert CalloutTracker().update(state_at(20.0, [enemy_jungler(1, 1)])) == []
    assert CalloutTracker().update(state_at(20.0, [enemy_jungler(3, 4, role="TOP")])) == []


def test_where_the_enemy_jungler_often_goes_second_is_called_out_at_two_thirty() -> None:
    # In place of where they usually are at 4:00, which was right for 11 of 33 recorded junglers:
    # this was right for 26 of 32.
    tracker = CalloutTracker()
    assert tracker.update(state_at(149.0, [enemy_jungler(4, 5)])) == []
    first = tracker.update(state_at(150.0, [enemy_jungler(4, 5)]))
    assert [(callout.kind, callout.text) for callout in first] == [
        ("jungle_second_side", "Vi usually starts top (4 of 5): often bot side 3:00 to 3:45")
    ]
    again = tracker.update(state_at(151.0, [enemy_jungler(4, 5)]))
    assert [callout.callout_id for callout in again] == [first[0].callout_id]


@pytest.mark.parametrize(
    ("game_time_seconds", "jungler"),
    [
        (181.0, enemy_jungler(4, 5)),
        # Three of five is no habit, and one game is none either.
        (160.0, enemy_jungler(3, 5)),
        (160.0, enemy_jungler(1, 1)),
        (160.0, enemy_jungler(4, 5, role="TOP")),
        # In a kill already, or dead: this clear is not their usual one.
        (160.0, enemy_jungler(4, 5, kill_involvement_count=1)),
        (160.0, enemy_jungler(4, 5, is_dead=True)),
    ],
)
def test_a_second_side_is_not_called_out_late_or_when_unsure(
    game_time_seconds: float, jungler: PlayerCard
) -> None:
    assert CalloutTracker().update(state_at(game_time_seconds, [jungler])) == []


def enemy_one_trick(champion_game_count: int, recent_game_count: int) -> PlayerCard:
    return PlayerCard(
        champion_name="Zed",
        side="enemy",
        position="MIDDLE",
        level=1,
        is_dead=False,
        respawns_at_game_time_seconds=None,
        intel=PlayerIntel(
            ranked=None,
            recent_game_count=recent_game_count,
            recent_win_count=0,
            streak=0,
            champion_game_count=champion_game_count,
            champion_win_count=0,
            usual_position="MIDDLE",
            is_off_role=False,
            champion_pool_size=3,
            is_main_champion=True,
            is_one_trick=True,
        ),
    )


def test_an_enemy_one_trick_is_called_out_before_the_camps_spawn() -> None:
    tracker = CalloutTracker()
    first = tracker.update(state_at(20.0, [enemy_one_trick(15, 20)]))
    assert [(callout.kind, callout.text) for callout in first] == [
        ("one_trick", "Zed is a one-trick (15 of 20 games)")
    ]
    assert CalloutTracker().update(state_at(95.0, [enemy_one_trick(15, 20)])) == []


def test_the_habit_thresholds_come_from_the_rules() -> None:
    # Three of five is not a habit by default, but is when 60% is enough.
    assert CalloutTracker().update(state_at(20.0, [enemy_jungler(3, 5)])) == []
    lenient = CalloutTracker(rules=CalloutRules(habit_min_share=0.6))
    assert [callout.kind for callout in lenient.update(state_at(20.0, [enemy_jungler(3, 5)]))] == [
        "jungle_start"
    ]


def enemies_with_dead(dead_count: int, zed_level: int = 10) -> list[PlayerCard]:
    """Five enemies, the first `dead_count` of them dead; Zed is the last."""
    names = ["Darius", "Vi", "Caitlyn", "Lux", "Zed"]
    return [
        enemy(name, zed_level if name == "Zed" else 10).model_copy(
            update={"is_dead": index < dead_count}
        )
        for index, name in enumerate(names)
    ]


def window_of(enemy_dead_count: int) -> NumbersWindow:
    return NumbersWindow(
        ally_dead_count=0,
        enemy_dead_count=enemy_dead_count,
        ends_at_game_time_seconds=940.0,
        enemies_back_at_game_time_seconds=[940.0] * enemy_dead_count,
    )


def test_a_team_fight_is_called_out_once_after_the_dying_stops() -> None:
    # The owner, after a game: each death in a fight made a callout, "its like i know".
    tracker = CalloutTracker()
    tracker.update(state_at(900.0, enemies_with_dead(0)))
    for game_time_seconds, dead_count in ((901.0, 1), (903.0, 2), (905.0, 3), (912.0, 3)):
        during = tracker.update(
            state_at(game_time_seconds, enemies_with_dead(dead_count), window_of(dead_count))
        )
        assert [callout.kind for callout in during] == [], game_time_seconds
    after = tracker.update(state_at(914.0, enemies_with_dead(3), window_of(3)))
    assert [callout.text for callout in after] == ["3 enemies down for 0:26"]


def test_the_enemies_down_callout_says_how_long_that_many_stay_down() -> None:
    # Over recorded games, half of these callouts gave a time 5 seconds or more too long: it was
    # the whole advantage's, not the time until the first of them is back.
    tracker = CalloutTracker()
    tracker.update(state_at(900.0, enemies_with_dead(0)))
    window = NumbersWindow(
        ally_dead_count=0,
        enemy_dead_count=4,
        ends_at_game_time_seconds=940.0,
        enemies_back_at_game_time_seconds=[911.0, 922.0, 931.0, 940.0],
    )
    tracker.update(state_at(901.0, enemies_with_dead(4), window))
    after = tracker.update(state_at(910.0, enemies_with_dead(4), window))
    # Four are down for one second more: not worth a word. Three are for 12.
    assert [callout.text for callout in after] == ["3 enemies down for 0:12"]


def test_a_fight_is_not_called_out_again_as_the_enemies_come_back() -> None:
    tracker = CalloutTracker()
    tracker.update(state_at(900.0, enemies_with_dead(0)))
    made_ids = set()
    for game_time_seconds in range(901, 941):
        back_at_seconds = [second for second in (915.0, 925.0, 940.0) if second > game_time_seconds]
        window = (
            NumbersWindow(
                ally_dead_count=0,
                enemy_dead_count=len(back_at_seconds),
                ends_at_game_time_seconds=940.0,
                enemies_back_at_game_time_seconds=back_at_seconds,
            )
            if back_at_seconds
            else None
        )
        state = state_at(float(game_time_seconds), enemies_with_dead(len(back_at_seconds)), window)
        made_ids |= {callout.callout_id for callout in tracker.update(state)}
    assert len(made_ids) == 1


def test_enemies_who_are_all_but_back_are_not_called_out() -> None:
    tracker = CalloutTracker()
    tracker.update(state_at(900.0, enemies_with_dead(0)))
    window = NumbersWindow(
        ally_dead_count=0,
        enemy_dead_count=2,
        ends_at_game_time_seconds=914.0,
        enemies_back_at_game_time_seconds=[912.0, 914.0],
    )
    tracker.update(state_at(901.0, enemies_with_dead(2), window))
    assert tracker.update(state_at(910.0, enemies_with_dead(2), window)) == []


def test_one_enemy_down_is_not_called_out() -> None:
    tracker = CalloutTracker()
    tracker.update(state_at(900.0, enemies_with_dead(0)))
    first = tracker.update(state_at(901.0, enemies_with_dead(1), window_of(1)))
    later = tracker.update(state_at(915.0, enemies_with_dead(1), window_of(1)))
    assert [callout for callout in [*first, *later] if callout.kind == "numbers_window"] == []


def test_a_level_spike_in_a_fight_shows_once_the_fight_is_over() -> None:
    tracker = CalloutTracker()
    tracker.update(state_at(900.0, enemies_with_dead(0, zed_level=10)))
    tracker.update(state_at(901.0, enemies_with_dead(1, zed_level=10)))
    assert tracker.update(state_at(902.0, enemies_with_dead(1, zed_level=11))) == []
    after = tracker.update(state_at(910.0, enemies_with_dead(1, zed_level=11)))
    assert [callout.text for callout in after] == ["Zed is level 11"]
    assert after[0].shown_until_game_time_seconds == 910.0 + CALLOUT_RULES.shown_seconds


def test_what_waited_too_long_in_a_fight_is_dropped() -> None:
    rules = CalloutRules(held_callout_seconds=5.0)
    tracker = CalloutTracker(rules=rules)
    tracker.update(state_at(900.0, enemies_with_dead(0, zed_level=10)))
    tracker.update(state_at(901.0, enemies_with_dead(1, zed_level=11)))
    # A second death keeps the fight going; by its end, Zed's level 11 is old news.
    tracker.update(state_at(906.0, enemies_with_dead(2, zed_level=11)))
    assert tracker.update(state_at(915.0, enemies_with_dead(2, zed_level=11))) == []
