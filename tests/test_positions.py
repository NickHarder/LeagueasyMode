import dataclasses
from typing import Final

import pytest

from game_payloads import CHAMPION_IDS, DEFAULT_PLAYERS, all_game_data, player_payload
from leagueasymode.engine import compute_overlay_state
from leagueasymode.game_state import ScoreboardPlayer
from leagueasymode.inference.callouts import CalloutTracker
from leagueasymode.inference.clues import ClueTracker
from leagueasymode.inference.positions import (
    PositionRules,
    is_roaming,
    point_chances,
    position_estimate,
)
from leagueasymode.inference.rift_map import RIFT_MAP, region_center
from leagueasymode.inference.sightings import SightingTracker
from leagueasymode.jungle_starts import MAP_HALF_BY_REGION, FourMinuteSides
from leagueasymode.overlay_state import (
    OverlayPreferences,
    OverlayState,
    PlayerCard,
    PositionClue,
    PositionEstimate,
    RegionChance,
)
from leagueasymode.player_intel import GamePlayerRecord, PlayerRecord

MOVE_SPEED: Final = 380.0
# Three of Vi's four recent jungle games found her on her blue buff's half at 4:00, one mid; on
# the red team, her blue buff's half is the bottom one.
VI_FOUR_MINUTES: Final = FourMinuteSides(blue_count=3, red_count=0, mid_count=1)


def scoreboard_player(champion_name: str, *, is_dead: bool = False) -> ScoreboardPlayer:
    seed = next(seed for seed in DEFAULT_PLAYERS if seed.champion_name == champion_name)
    return ScoreboardPlayer.model_validate(
        player_payload(dataclasses.replace(seed, is_dead=is_dead, respawn_timer_seconds=10.0))
    )


def at_point(point_name: str, game_time_seconds: float) -> PositionClue:
    return PositionClue(
        kind="turret",
        game_time_seconds=game_time_seconds,
        place="at a turret",
        point_name=point_name,
        region=RIFT_MAP.points[point_name].region,
    )


def estimate(
    champion_name: str,
    role: str,
    clues: list[PositionClue],
    game_time_seconds: float,
    *,
    is_dead: bool = False,
) -> PositionEstimate:
    result = position_estimate(
        scoreboard_player(champion_name, is_dead=is_dead),
        role,
        clues,
        move_speed=MOVE_SPEED,
        game_time_seconds=game_time_seconds,
        ally_team="ORDER",
    )
    assert result is not None
    return result


def test_a_player_just_pinned_is_where_the_clue_put_them() -> None:
    zed = estimate("Zed", "MIDDLE", [at_point("chaos_mid_outer_turret", 600.0)], 600.0)
    mid_x, mid_y = region_center("mid_lane")
    assert zed.regions == [
        RegionChance(
            region="mid_lane", label="mid lane", chance=1.0, x_position=mid_x, y_position=mid_y
        )
    ]
    assert (zed.away_chance, zed.unseen_seconds) == (0.0, 0.0)
    assert zed.reach_mid_seconds == pytest.approx(
        RIFT_MAP.distance("chaos_mid_outer_turret", "mid_center") / MOVE_SPEED
    )


def test_the_places_they_could_be_widen_with_time() -> None:
    clue = at_point("chaos_mid_outer_turret", 600.0)
    zed = estimate("Zed", "MIDDLE", [clue], 615.0)
    assert len(zed.regions) > 1
    assert zed.regions[0].region == "mid_lane"
    assert 0.0 < zed.away_chance < 0.5
    assert zed.unseen_seconds == 15.0


def test_unseen_for_long_only_the_roles_habits_remain() -> None:
    zed = estimate("Zed", "MIDDLE", [at_point("chaos_fountain", 100.0)], 1000.0)
    assert zed.regions[0].region == "mid_lane"
    caitlyn = estimate("Caitlyn", "BOTTOM", [at_point("chaos_fountain", 100.0)], 1000.0)
    assert caitlyn.regions[0].region == "bot_lane"


def test_once_the_lanes_open_a_player_leaves_the_lane_they_began_in() -> None:
    # In 693 past games' timelines, a bottom laner is in the bottom lane for 72% of the first
    # 14 minutes, and after 21:00 more often in the middle one than there.
    clue = [at_point("chaos_fountain", 100.0)]
    laning = estimate("Caitlyn", "BOTTOM", clue, 780.0)
    late = estimate("Caitlyn", "BOTTOM", clue, 1800.0)
    assert (laning.regions[0].region, late.regions[0].region) == ("bot_lane", "mid_lane")
    assert laning.away_chance < 0.35
    assert late.away_chance > 0.8


def test_in_swiftplay_the_lanes_open_sooner() -> None:
    # At 12:00 a bottom laner of a past Swiftplay game is in the bottom lane 42% of the time, one
    # of a standard game 65%; at 16:00, 24% and 53%.
    def away_chance(game_time_seconds: float, game_mode: str) -> float:
        state = compute_overlay_state(
            all_game_data(game_time_seconds, game_mode=game_mode), clue_tracker=ClueTracker()
        )
        location = next(card for card in state.players if card.champion_name == "Caitlyn").location
        assert location is not None
        return location.away_chance

    assert away_chance(600.0, "SWIFTPLAY") == away_chance(600.0, "CLASSIC") < 0.35
    assert away_chance(720.0, "CLASSIC") < 0.35 < 0.55 < away_chance(720.0, "SWIFTPLAY") < 0.65
    assert away_chance(960.0, "CLASSIC") < 0.65 < 0.8 < away_chance(960.0, "SWIFTPLAY")


def test_a_region_weighs_the_same_however_many_points_the_map_gives_it() -> None:
    # With the whole map in reach, the chance of a region is the share of time spent there.
    chances = point_chances(
        "ORDER",
        "TOP",
        [at_point("order_fountain", 100.0)],
        move_speed=MOVE_SPEED,
        game_time_seconds=700.0,
    )
    in_top_lane = sum(
        chance for name, chance in chances.items() if RIFT_MAP.points[name].region == "top_lane"
    )
    assert in_top_lane == pytest.approx(0.755, abs=0.005)


def at_fountain(game_time_seconds: float) -> PositionClue:
    return PositionClue(
        kind="fountain",
        game_time_seconds=game_time_seconds,
        place="in base",
        point_name="chaos_fountain",
        region="chaos_base",
    )


def test_out_of_base_they_run_ahead_of_their_walk() -> None:
    walk_units = RIFT_MAP.distance("chaos_fountain", "chaos_mid_outer_turret")
    seconds = (walk_units - 2500.0) / MOVE_SPEED
    from_base, from_a_turret = (
        point_chances(
            "CHAOS",
            "MIDDLE",
            [clue],
            move_speed=MOVE_SPEED,
            game_time_seconds=600.0 + seconds,
        )
        for clue in (at_fountain(600.0), at_point("chaos_fountain", 600.0))
    )
    assert from_base.get("chaos_mid_outer_turret", 0.0) > 0.0
    assert "chaos_mid_outer_turret" not in from_a_turret
    # The soonest to a lane counts it too.
    zed = estimate("Zed", "MIDDLE", [at_fountain(600.0)], 605.0)
    walk_to_mid = RIFT_MAP.distance("chaos_fountain", "mid_center")
    assert zed.reach_mid_seconds == pytest.approx((walk_to_mid - 3000.0) / MOVE_SPEED - 5.0)


@pytest.mark.parametrize("role", ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY", ""])
@pytest.mark.parametrize("champion_name", ["Zed", "Ahri"])
def test_a_chance_is_never_below_0_or_above_1(champion_name: str, role: str) -> None:
    farming = [
        PositionClue(
            kind="jungle" if region.endswith("jungle") else "lane",
            game_time_seconds=600.0,
            place="farming",
            point_name=None,
            region=region,
        )
        for region in ("top_lane", "mid_lane", "bot_lane", "order_jungle", "chaos_jungle")
    ]
    clues = [*farming, *(at_point(name, 600.0) for name in RIFT_MAP.points)]
    for clue in clues:
        for since_seconds in (0.0, 1.0, 7.0, 20.0, 60.0, 900.0):
            found = estimate(champion_name, role, [clue], 600.0 + since_seconds)
            assert 0.0 <= found.away_chance <= 1.0
            assert all(0.0 <= region.chance <= 1.0 for region in found.regions)


def test_a_jungler_seen_farming_is_somewhere_in_their_jungle() -> None:
    farming = PositionClue(
        kind="jungle",
        game_time_seconds=600.0,
        place="in the jungle",
        point_name=None,
        region="chaos_jungle",
    )
    vi_jungler = estimate("Vi", "JUNGLE", [farming], 600.0)
    assert {region.label for region in vi_jungler.regions} == {
        "their top jungle",
        "their bot jungle",
    }
    assert sum(region.chance for region in vi_jungler.regions) == pytest.approx(1.0)
    assert vi_jungler.away_chance == pytest.approx(0.0)


def test_the_soonest_to_a_lane_counts_down_from_the_clue() -> None:
    clue = at_point("chaos_mid_outer_turret", 600.0)
    zed = estimate("Zed", "MIDDLE", [clue], 605.0)
    walk_seconds = RIFT_MAP.distance("chaos_mid_outer_turret", "bot_lane_corner") / MOVE_SPEED
    assert zed.reach_bot_seconds == pytest.approx(walk_seconds - 5.0)
    assert estimate("Zed", "MIDDLE", [clue], 700.0).reach_bot_seconds == 0.0


def test_without_a_clue_they_started_in_their_fountain() -> None:
    # Five seconds in, no walk from the fountain has left the base yet.
    zed = estimate("Zed", "MIDDLE", [], 5.0)
    assert zed.unseen_seconds is None
    assert zed.regions[0].label == "their base"


def test_a_dead_player_has_no_position() -> None:
    assert (
        position_estimate(
            scoreboard_player("Zed", is_dead=True),
            "MIDDLE",
            [],
            move_speed=MOVE_SPEED,
            game_time_seconds=600.0,
            ally_team="ORDER",
        )
        is None
    )


def test_the_overlay_shows_where_each_player_likely_is() -> None:
    state = compute_overlay_state(all_game_data(600.0), clue_tracker=ClueTracker())
    zed = next(card for card in state.players if card.champion_name == "Zed")
    assert zed.location is not None
    assert [card.champion_name for card in state.players if card.is_you] == ["Ahri"]
    assert compute_overlay_state(all_game_data(600.0)).players[0].location is None


def test_a_player_is_unseen_since_they_were_last_seen_not_since_their_last_place() -> None:
    clue = at_point("chaos_mid_outer_turret", 600.0)

    def unseen_seconds(clues: list[PositionClue], seen_at_seconds: float | None) -> float | None:
        zed = position_estimate(
            scoreboard_player("Zed"),
            "MIDDLE",
            clues,
            move_speed=MOVE_SPEED,
            game_time_seconds=912.0,
            ally_team="ORDER",
            seen_at_seconds=seen_at_seconds,
        )
        assert zed is not None
        return zed.unseen_seconds

    assert unseen_seconds([clue], 900.0) == 12.0
    # A place found since the last sighting, such as a respawn, is the later of the two.
    assert unseen_seconds([clue], 500.0) == 312.0
    assert unseen_seconds([clue], None) == 312.0
    assert unseen_seconds([], 900.0) == 12.0


def test_an_enemy_seen_farming_late_is_not_missing_since_their_last_respawn() -> None:
    # Zed respawns at 10:00. At 15:00 his creep score rises: with the lanes open that names no
    # place, but your team sees him.
    clue_tracker, sighting_tracker, callouts = ClueTracker(), SightingTracker(), CalloutTracker()

    def zed_at(game_time_seconds: float, *, is_dead: bool, creep_score: int) -> OverlayState:
        players = tuple(
            dataclasses.replace(seed, is_dead=is_dead, creep_score=creep_score)
            if seed.champion_name == "Zed"
            else seed
            for seed in DEFAULT_PLAYERS
        )
        return compute_overlay_state(
            all_game_data(game_time_seconds, players=players),
            clue_tracker=clue_tracker,
            sighting_tracker=sighting_tracker,
        )

    zed_at(599.0, is_dead=True, creep_score=60)
    zed_at(600.0, is_dead=False, creep_score=60)
    callouts.update(zed_at(899.0, is_dead=False, creep_score=60))
    zed_at(900.0, is_dead=False, creep_score=70)
    soon_after = zed_at(912.0, is_dead=False, creep_score=70)
    zed = next(card for card in soon_after.players if card.champion_name == "Zed")
    assert zed.location is not None
    assert (zed.location.unseen_seconds, zed.seen_seconds_ago) == (12.0, 12.0)
    assert [callout for callout in callouts.update(soon_after) if callout.kind == "missing"] == []


def you_in_mid() -> PlayerCard:
    return PlayerCard(
        champion_name="Ahri",
        side="ally",
        is_you=True,
        position="MIDDLE",
        role="MIDDLE",
        role_confidence="given",
        level=9,
        is_dead=False,
        respawns_at_game_time_seconds=None,
    )


def missing_enemy(
    champion_name: str, unseen_seconds: float, reach_mid_seconds: float
) -> PlayerCard:
    return PlayerCard(
        champion_name=champion_name,
        side="enemy",
        position="JUNGLE",
        role="JUNGLE",
        role_confidence="given",
        level=9,
        is_dead=False,
        respawns_at_game_time_seconds=None,
        location=PositionEstimate(
            regions=[
                RegionChance(
                    region="top_river",
                    label="top river",
                    chance=0.6,
                    x_position=4700.0,
                    y_position=9800.0,
                )
            ],
            away_chance=0.8,
            unseen_seconds=unseen_seconds,
            reach_top_seconds=30.0,
            reach_mid_seconds=reach_mid_seconds,
            reach_bot_seconds=40.0,
        ),
    )


def state_with(game_time_seconds: float, *enemies: PlayerCard) -> OverlayState:
    return OverlayState(
        is_game_running=True,
        game_time_seconds=game_time_seconds,
        players=[you_in_mid(), *enemies],
    )


def test_a_missing_enemy_who_could_reach_your_lane_soon_is_called_out() -> None:
    callouts = CalloutTracker()
    assert callouts.update(state_with(600.0, missing_enemy("Vi", 10.0, 12.0))) == []
    made = callouts.update(state_with(601.0, missing_enemy("Vi", 25.0, 11.5)))
    assert [(callout.kind, callout.text) for callout in made] == [
        ("missing", "Vi missing 0:25: can reach mid in ~0:12")
    ]


def test_missing_callouts_come_at_most_once_every_30_seconds() -> None:
    callouts = CalloutTracker()
    callouts.update(state_with(600.0))
    first = callouts.update(state_with(601.0, missing_enemy("Vi", 25.0, 11.5)))
    assert len(first) == 1
    soon_after = callouts.update(state_with(620.0, missing_enemy("Zed", 25.0, 5.0)))
    assert [callout.kind for callout in soon_after] == []
    later = callouts.update(state_with(640.0, missing_enemy("Zed", 45.0, 5.0)))
    assert [callout.text for callout in later] == ["Zed missing 0:45: can reach mid in ~0:05"]


def test_an_enemy_far_from_your_lane_is_not_called_out() -> None:
    callouts = CalloutTracker()
    callouts.update(state_with(600.0))
    assert callouts.update(state_with(601.0, missing_enemy("Vi", 25.0, 35.0))) == []


def bot_half_chance(chances: dict[str, float]) -> float:
    return sum(
        chance
        for name, chance in chances.items()
        if MAP_HALF_BY_REGION.get(RIFT_MAP.points[name].region) == "bot"
    )


def vi_point_chances(
    game_time_seconds: float, four_minute_sides: FourMinuteSides | None, role: str = "JUNGLE"
) -> dict[str, float]:
    return point_chances(
        "CHAOS",
        role,
        [],
        move_speed=MOVE_SPEED,
        game_time_seconds=game_time_seconds,
        four_minute_sides=four_minute_sides,
    )


def test_an_enemy_junglers_four_minute_habit_weighs_where_they_likely_are_then() -> None:
    with_habit = vi_point_chances(240.0, VI_FOUR_MINUTES)
    assert bot_half_chance(with_habit) > bot_half_chance(vi_point_chances(240.0, None))
    assert sum(with_habit.values()) == pytest.approx(1.0)


def test_the_four_minute_habit_weighs_nothing_away_from_four_minutes_or_the_jungle() -> None:
    for game_time_seconds in (120.0, 600.0):
        assert vi_point_chances(game_time_seconds, VI_FOUR_MINUTES) == vi_point_chances(
            game_time_seconds, None
        )
    assert vi_point_chances(240.0, VI_FOUR_MINUTES, role="TOP") == vi_point_chances(
        240.0, None, role="TOP"
    )


def test_the_overlay_weighs_the_enemy_junglers_four_minute_habit() -> None:
    records = {
        ("CHAOS", "vi"): GamePlayerRecord(
            champion_id=CHAMPION_IDS["Vi"],
            record=PlayerRecord(ranked=None, recent_games=(), four_minute_sides=VI_FOUR_MINUTES),
        )
    }

    def vi_location(with_records: bool) -> PositionEstimate | None:
        state = compute_overlay_state(
            all_game_data(240.0),
            player_records=records if with_records else None,
            clue_tracker=ClueTracker(),
        )
        return next(card for card in state.players if card.champion_name == "Vi").location

    assert vi_location(with_records=True) != vi_location(with_records=False)


def test_the_four_minute_window_comes_from_the_rules() -> None:
    narrow = PositionRules(four_minute_habit_until_seconds=200.0)
    with_habit = point_chances(
        "CHAOS",
        "JUNGLE",
        [],
        move_speed=MOVE_SPEED,
        game_time_seconds=240.0,
        four_minute_sides=VI_FOUR_MINUTES,
        rules=narrow,
    )
    assert with_habit == vi_point_chances(240.0, None)


def location_with_away_chance(away_chance: float) -> PositionEstimate:
    return PositionEstimate(
        regions=[
            RegionChance(
                region="top_river",
                label="top river",
                chance=0.6,
                x_position=4700.0,
                y_position=9800.0,
            )
        ],
        away_chance=away_chance,
        unseen_seconds=20.0,
        reach_top_seconds=30.0,
        reach_mid_seconds=20.0,
        reach_bot_seconds=40.0,
    )


def test_a_laner_likelier_away_from_their_lane_than_in_it_is_roaming() -> None:
    rules = PositionRules()
    assert is_roaming("MIDDLE", location_with_away_chance(0.7), rules)
    assert not is_roaming("MIDDLE", location_with_away_chance(0.3), rules)
    # A jungler roams by trade: the minimap's "jungler and roamers" shows them as the jungler.
    assert not is_roaming("JUNGLE", location_with_away_chance(0.9), rules)
    # Dead, or with no estimate, no one is anywhere.
    assert not is_roaming("TOP", None, rules)
    assert is_roaming("UTILITY", location_with_away_chance(0.5), rules)


def test_each_card_says_whether_they_are_roaming() -> None:
    state = compute_overlay_state(all_game_data(600.0), clue_tracker=ClueTracker())
    for card in state.players:
        assert card.is_roaming == is_roaming(card.role, card.location, PositionRules())


def test_the_minimap_shows_everyone_until_the_player_narrows_it() -> None:
    assert OverlayPreferences().minimap_roamers_only is False
