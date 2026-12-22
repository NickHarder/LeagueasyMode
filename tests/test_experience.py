import dataclasses
from typing import Final, TypedDict

import pytest

from game_payloads import DEFAULT_PLAYERS, PlayerSeed, all_game_data
from leagueasymode.engine import compute_overlay_state
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.experience import (
    ExperienceRules,
    ExperienceTracker,
    experience_to_reach,
)
from leagueasymode.inference.gold import PlayerKey
from leagueasymode.overlay_state import LevelEstimate

ZED: Final = ("CHAOS", "zed")
CAITLYN: Final = ("CHAOS", "caitlyn")
VI_JUNGLER: Final = ("CHAOS", "vi")
DARIUS: Final = ("CHAOS", "darius")


class SeedChanges(TypedDict, total=False):
    level: int
    is_dead: bool


def players_with(**changes_by_champion: SeedChanges) -> tuple[PlayerSeed, ...]:
    return tuple(
        dataclasses.replace(seed, **changes_by_champion.get(seed.champion_name, {}))
        for seed in DEFAULT_PLAYERS
    )


def observe(
    tracker: ExperienceTracker,
    game_time_seconds: float,
    game_mode: str = "CLASSIC",
    everyone_at: int = 1,
    **changes_by_champion: SeedChanges,
) -> dict[PlayerKey, LevelEstimate]:
    players = tuple(
        dataclasses.replace(seed, level=max(seed.level, everyone_at))
        for seed in players_with(**changes_by_champion)
    )
    snapshot = GameSnapshot.model_validate(
        all_game_data(game_time_seconds, players=players, game_mode=game_mode)
    )
    return tracker.update(snapshot)


def test_each_level_takes_100_more_experience_than_the_last() -> None:
    assert [experience_to_reach(level) for level in (1, 2, 3, 6, 11, 16, 18)] == [
        0,
        280,
        660,
        2400,
        7300,
        14700,
        18360,
    ]


def test_everyone_starts_at_level_one_with_no_experience() -> None:
    estimates = observe(ExperienceTracker(), 20.0)
    zed = estimates[ZED]
    assert (zed.experience, zed.band_experience, zed.progress_to_next_level) == (0, 0, 0.0)
    assert zed.next_power_level == 6


def test_the_rate_before_any_level_up_is_the_roles() -> None:
    estimates = observe(ExperienceTracker(), 20.0)
    # From 1:05, each level at its role's own rate: a solo laner 9.7 a second and 8.8 from level 5,
    # a duo laner 6.4, a jungler 9.5 over the first camps and 6 from level 3.
    assert estimates[ZED].power_level_at_game_time_seconds == pytest.approx(
        65 + 1720 / 9.7 + 680 / 8.8
    )
    assert estimates[CAITLYN].power_level_at_game_time_seconds == pytest.approx(65 + 2400 / 6.4)
    assert estimates[VI_JUNGLER].power_level_at_game_time_seconds == pytest.approx(
        65 + 660 / 9.5 + 1740 / 6
    )


def test_a_level_up_pins_the_experience() -> None:
    tracker = ExperienceTracker()
    observe(tracker, 60.0)
    zed = observe(tracker, 120.0, Zed={"level": 2})[ZED]
    assert (zed.experience, zed.band_experience, zed.progress_to_next_level) == (280, 0, 0.0)


def test_between_level_ups_experience_grows_at_the_roles_rate_and_the_players_pace() -> None:
    tracker = ExperienceTracker()
    observe(tracker, 60.0)
    observe(tracker, 85.0, Zed={"level": 2})
    zed = observe(tracker, 95.0, Zed={"level": 2})[ZED]
    # Level 1 takes a middle laner 28.9 seconds; Zed took 20, 1.44 times the pace, of which three
    # tenths count: 9.7 a second becomes 10.99.
    pace = 1 + 0.3 * (280 / 9.7 / 20 - 1)
    # That they are at level 2 at all rules out less than 280, which adds a point or two.
    assert zed.experience == pytest.approx(280 + 9.7 * pace * 10, abs=3)
    assert zed.power_level_at_game_time_seconds == pytest.approx(
        95 + (1720 - zed.experience) / (9.7 * pace) + 680 / (8.8 * pace), abs=0.2
    )


def test_the_band_grows_with_the_root_of_the_experience_since_the_level_up() -> None:
    # Experience comes in lumps, a wave, a camp or a kill, so its error grows as a sum of lumps
    # does: as the root of what was gained. The band grew in proportion to it before, too narrow
    # just after a level-up and too wide late in a level.
    rules = ExperienceRules(own_pace_weight=0.0)
    tracker = ExperienceTracker(rules=rules)
    observe(tracker, 60.0)
    observe(tracker, 500.0, Zed={"level": 12})
    after_five_seconds = observe(tracker, 505.0, Zed={"level": 12})[ZED]
    after_45_seconds = observe(tracker, 545.0, Zed={"level": 12})[ZED]
    lump_experience = rules.lump_experience_per_level * 12
    assert after_45_seconds.band_experience == pytest.approx(
        1.3 * 1.2816 * (10.0 * 45 * lump_experience) ** 0.5, rel=0.15
    )
    assert after_five_seconds.band_experience > after_45_seconds.band_experience / 4


def test_the_band_is_as_wide_as_the_recorded_games_measured() -> None:
    # As wide as the lumps alone make it, the band held the truth 67% of the time on the owner's
    # five full Rift recordings; widened by the 1.3 measured on four, it held it 79, 83, 86, 70
    # and 80% of the time on the fifth.
    assert ExperienceRules().band_width_scale == pytest.approx(1.3)
    narrow = observe(ExperienceTracker(rules=ExperienceRules(band_width_scale=1.0)), 600.0)
    wide = observe(ExperienceTracker(rules=ExperienceRules(band_width_scale=2.0)), 600.0)
    assert wide[ZED].band_experience == pytest.approx(2 * narrow[ZED].band_experience, abs=1)
    assert wide[ZED].experience == narrow[ZED].experience


def test_a_dead_player_gains_no_experience() -> None:
    tracker = ExperienceTracker()
    observe(tracker, 60.0)
    observe(tracker, 120.0, Zed={"level": 2})
    before_death = observe(tracker, 130.0, Zed={"level": 2, "is_dead": True})[ZED]
    observe(tracker, 140.0, Zed={"level": 2, "is_dead": True})
    zed = observe(tracker, 150.0, Zed={"level": 2, "is_dead": True})[ZED]
    assert zed.experience == before_death.experience == 280
    assert zed.band_experience == 0


def test_the_estimate_stays_within_the_level_the_scoreboard_gives() -> None:
    tracker = ExperienceTracker()
    observe(tracker, 60.0)
    observe(tracker, 120.0, Zed={"level": 2})
    zed = observe(tracker, 600.0, Zed={"level": 2})[ZED]
    # 480 seconds would bring 4,000 experience. That the level is still 2 says it did not, and
    # that they are likely, not surely, near the end of the level: 280 to 659.
    assert 560 < zed.experience < 659
    assert 0 < zed.band_experience < 130
    assert zed.power_level_at_game_time_seconds is not None
    assert zed.power_level_at_game_time_seconds > 600 + (2400 - 659) / 9.7


def test_a_player_first_seen_mid_game_is_somewhere_in_their_level() -> None:
    zed = observe(ExperienceTracker(), 600.0, Zed={"level": 8})[ZED]
    # The role's rates from 1:05 land inside level 8 (4060 to 5040), at 4880; that says little of
    # where in the level one player is, so the estimate leans to its middle, with nearly the
    # whole level as the band.
    assert 4550 < zed.experience < 4700
    assert 0.8 * 980 / 2 < zed.band_experience < 980 / 2
    assert zed.next_power_level == 11


def test_a_player_behind_the_prior_is_taken_as_halfway_through_their_level() -> None:
    zed = observe(ExperienceTracker(), 1395.0, Zed={"level": 5})[ZED]
    assert zed.experience == (1720 + 2400) // 2
    assert zed.power_level_at_game_time_seconds == pytest.approx(1395 + 340 / 8.8)


def test_past_16_there_is_no_power_level_and_at_18_no_next_level() -> None:
    tracker = ExperienceTracker()
    estimates = observe(tracker, 2400.0, Zed={"level": 17}, Caitlyn={"level": 18})
    assert estimates[ZED].next_power_level is None
    assert estimates[ZED].power_level_at_game_time_seconds is None
    assert estimates[ZED].progress_to_next_level is not None
    assert estimates[CAITLYN].progress_to_next_level is None


def test_experience_goes_on_past_the_last_level() -> None:
    # The client's timelines count experience on at level 18, where no level is left to hold it:
    # to 30,000 and more. Held under level 19's 20,340, the estimate stood still while they played.
    tracker = ExperienceTracker()
    observe(tracker, 1500.0, Zed={"level": 17})
    observe(tracker, 1600.0, Zed={"level": 18})
    zed = observe(tracker, 2200.0, Zed={"level": 18})[ZED]
    assert zed.experience == pytest.approx(18360 + 600 * 11.6, rel=0.12)
    assert zed.band_experience > 0
    assert zed.progress_to_next_level is None


def test_a_top_laner_past_18_keeps_the_experience_they_had() -> None:
    # The top lane's quest lets a top laner pass level 18, whatever they had gathered by then.
    tracker = ExperienceTracker()
    observe(tracker, 1600.0, Darius={"level": 18})
    at_18 = observe(tracker, 2200.0, Darius={"level": 18})[DARIUS]
    at_19 = observe(tracker, 2201.0, Darius={"level": 19})[DARIUS]
    assert at_18.experience > experience_to_reach(19)
    assert at_19.experience >= at_18.experience


def test_swiftplay_starts_at_level_three_and_levels_faster() -> None:
    # Swiftplay puts everyone on the Rift at level 3, with just the 660 experience it takes.
    tracker = ExperienceTracker()
    at_the_start = observe(tracker, 20.0, game_mode="SWIFTPLAY", everyone_at=3)[ZED]
    assert (at_the_start.experience, at_the_start.band_experience) == (660, 0)
    # A middle laner gains 11.3 a second to level 5 there, and 13 from it.
    assert at_the_start.power_level_at_game_time_seconds == pytest.approx(
        65 + (1720 - 660) / 11.3 + 680 / 13.0
    )
    at_two_minutes = observe(tracker, 95.0, game_mode="SWIFTPLAY", everyone_at=3)[ZED]
    assert at_two_minutes.experience == pytest.approx(660 + 11.3 * 30, abs=30)


def test_a_new_game_starts_the_tracker_over() -> None:
    tracker = ExperienceTracker()
    observe(tracker, 600.0, Zed={"level": 8})
    assert observe(tracker, 10.0)[ZED].experience == 0


def test_the_overlay_shows_each_players_experience() -> None:
    state = compute_overlay_state(all_game_data(20.0), experience_tracker=ExperienceTracker())
    assert all(card.level_estimate is not None for card in state.players)
    assert compute_overlay_state(all_game_data(20.0)).players[0].level_estimate is None
