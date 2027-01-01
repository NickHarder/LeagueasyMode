"""Levels 19 to 21 are read, shown and worked with as any level below them.

A player passes level 18 in 8 of the 47 recorded games: in seven of ARAM: Mayhem, two of which have
all ten players above 18 and reach 21 (6,291 player cards above 18 in the 2,372 answers of one),
and in one Rift game, where one player reaches 19. Nothing there refused an answer or read a table
past its end, and the game's own armor and magic resist of the player on this machine grew by the
stats' formula across the level-ups 18 to 19, 19 to 20 and 20 to 21 (14 of 16 changes to 0.001).

These guards keep it so: no level has an upper bound in the models, a stat's growth is a formula
with no cap, an ultimate keeps its last rank, and a table of 18 levels gives its last for any level
above. What the Rift's experience estimate does with a level-up above 18 is pinned in
`test_experience.py`.
"""

import dataclasses
from typing import Final

import pytest

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import DEFAULT_PLAYERS, PlayerSeed, all_game_data, player_payload
from leagueasymode.engine import compute_overlay_state
from leagueasymode.game_state import GameSnapshot, ScoreboardPlayer
from leagueasymode.inference.combat_stats import estimated_combat_stats, stat_growth
from leagueasymode.inference.cooldowns import marked_cooldown, ultimate_rank
from leagueasymode.inference.experience import ExperienceTracker, experience_to_reach
from leagueasymode.past_games import death_timer_seconds

LEVELS_ABOVE_18: Final = (19, 20, 21)
HOWLING_ABYSS: Final = 12
GAREN: Final = DEFAULT_PLAYERS[0]
ZED: Final = DEFAULT_PLAYERS[7]
ZED_KEY: Final = ("CHAOS", "zed")
# The enemy's mid laner is the third of the enemy strip on the Rift.
MIDDLE_SLOT: Final = 3


def with_zed_at(level: int) -> tuple[PlayerSeed, ...]:
    """The players, the enemy's Zed at a level."""
    return tuple(
        dataclasses.replace(seed, level=level) if seed is ZED else seed for seed in DEFAULT_PLAYERS
    )


def test_a_mayhem_answer_with_levels_up_to_21_is_read_and_shown() -> None:
    # Everyone above 18, as late in two of the recorded games: three or four at each level.
    players = tuple(
        dataclasses.replace(seed, position="", level=LEVELS_ABOVE_18[place % 3])
        for place, seed in enumerate(DEFAULT_PLAYERS)
    )
    state = compute_overlay_state(
        all_game_data(900.0, players=players, map_number=HOWLING_ABYSS, game_mode="KIWI"),
        patch_stats=fixture_patch_stats(),
        experience_tracker=ExperienceTracker(),
    )
    assert state.is_game_running
    assert [card.level for card in state.players] == [19, 20, 21, 19, 20, 21, 19, 20, 21, 19]
    assert [(card.ultimate_rank, card.has_learned_ultimate) for card in state.players] == [
        (3, True)
    ] * 10
    assert all(card.combat_stats is not None for card in state.players)
    assert state.fight is not None
    # Off the Rift no experience is worked out, so no level above its cap reaches that estimate.
    assert [card.level_estimate for card in state.players] == [None] * 10


def test_stats_keep_growing_past_level_18() -> None:
    assert [stat_growth(level) for level in LEVELS_ABOVE_18] == pytest.approx(
        [18.315, 19.665, 21.05]
    )
    garen_at_21 = estimated_combat_stats(
        ScoreboardPlayer.model_validate(player_payload(dataclasses.replace(GAREN, level=21))),
        fixture_patch_stats(),
    )
    assert garen_at_21 is not None
    # The patch's Garen: 690 health and 98 a level, 38 armor and 4.2 a level; shown to a tenth.
    assert garen_at_21.health == pytest.approx(690 + 98 * 21.05, abs=0.05)
    assert garen_at_21.armor == pytest.approx(38 + 4.2 * 21.05, abs=0.05)


def test_an_ultimate_stays_at_its_last_rank_past_level_18() -> None:
    assert [ultimate_rank(level, 3) for level in LEVELS_ABOVE_18] == [3, 3, 3]
    # One learned at level 1, as Karma's: its fourth rank is its last.
    assert [ultimate_rank(level, 4) for level in LEVELS_ABOVE_18] == [4, 4, 4]
    # A Zed's ultimate takes 120, 100 and 80 seconds by rank: at level 21 the last of them.
    snapshot = GameSnapshot.model_validate(all_game_data(1500.0, players=with_zed_at(21)))
    timer = marked_cooldown(snapshot, MIDDLE_SLOT, "ultimate", fixture_patch_stats())
    assert timer is not None
    assert (timer.champion_name, timer.ready_at_game_time_seconds) == ("Zed", 1580.0)


@pytest.mark.parametrize("is_swiftplay", [False, True])
def test_a_death_past_level_18_takes_as_long_as_one_at_18(is_swiftplay: bool) -> None:
    # The death timers are tables of 18 levels: a level above them takes the last.
    seconds_at_17, seconds_at_18 = (
        death_timer_seconds(level, 1200.0, is_swiftplay=is_swiftplay) for level in (17, 18)
    )
    assert seconds_at_18 > seconds_at_17
    assert [
        death_timer_seconds(level, 1200.0, is_swiftplay=is_swiftplay) for level in LEVELS_ABOVE_18
    ] == [seconds_at_18] * 3


def test_a_player_first_seen_above_18_has_at_least_that_levels_experience() -> None:
    tracker = ExperienceTracker()
    estimates = tracker.update(
        GameSnapshot.model_validate(all_game_data(1500.0, players=with_zed_at(21)))
    )
    zed = estimates[ZED_KEY]
    # The formula gives 24,600 experience for level 21, each level 100 more than the last; in the
    # recorded Mayhem timelines 47 of 49 frames at level 21 are at or above it.
    assert zed.experience >= 24600
    assert (zed.progress_to_next_level, zed.next_power_level) == (None, None)
    assert [experience_to_reach(level) for level in LEVELS_ABOVE_18] == [20340, 22420, 24600]
