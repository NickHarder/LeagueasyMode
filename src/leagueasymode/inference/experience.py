"""Hidden experience (estimator 4): how far each player is to their next level, and to 6, 11, 16.

The scoreboard gives every player's level and nobody's experience, yours included. A level-up
seen pins a player's experience at that moment: they have just what the level takes. Between
level-ups it grows at the rate a player of their role gains it at that level, a little faster or
slower with the pace they kept over the levels before. It grows only while they are alive, and
never leaves the level the scoreboard gives, until 18: from there no level is left to hold it.

How far off it is grows with the root of what was gained since the level-up, since experience
comes in lumps (a wave, a camp, a kill) and the errors of many lumps partly cancel. That the next
level is not there yet is a proof as well: the estimate is the mean of what the rate says, among
the amounts that leave the player at their level.

Swiftplay starts everyone at level 3 and pays more experience, so it has rates of its own.
"""

import math
from dataclasses import dataclass
from statistics import NormalDist
from typing import Final

from pydantic import BaseModel, ConfigDict

from leagueasymode.game_state import GameSnapshot, ScoreboardPlayer
from leagueasymode.inference.gold import (
    BAND_STANDARD_DEVIATIONS,
    NEW_GAME_SLACK_SECONDS,
    PlayerKey,
    player_key,
)
from leagueasymode.inference.roles import assign_roles
from leagueasymode.overlay_state import LevelEstimate

# Experience a second while alive, each rate from its level until the next one's.
type LevelRates = tuple[tuple[int, float], ...]

# The levels that rank up an ultimate.
POWER_LEVELS: Final = (6, 11, 16)
# No progress is shown from this level: the next is out of reach but for the top lane's quest.
LEVEL_CAP: Final = 18
STANDARD_NORMAL: Final = NormalDist()
# Less of a normal distribution than this in a range is too little to divide by.
NEGLIGIBLE_SHARE: Final = 1e-6
# How many of the last levels a player's pace is read from.
PACE_LEVEL_COUNT: Final = 2


class ExperienceRules(BaseModel):
    """When experience starts, how fast each role gains it at each level, and how sure that is.

    The rates are what a completed level took the players of each role, on 529 past games of
    standard Rift of patches 16.20 to 16.22 (150,000 player-minutes, from the match timelines in
    the owner's recordings; the recorded games the estimates are judged on are not among them).

    `tuning.json`'s "experience".
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The first wave and camps pay from about 1:05.
    starts_at_seconds: float = 65.0
    # The level everyone has when the game starts, with just the experience it takes.
    starting_level: int = 1
    top_rates: LevelRates = ((1, 9.3), (9, 12.6))
    jungle_rates: LevelRates = ((1, 9.5), (3, 6.0), (6, 8.0), (9, 10.5), (12, 12.5), (15, 13.8))
    middle_rates: LevelRates = ((1, 9.7), (5, 8.8), (10, 10.0), (14, 11.6))
    bottom_rates: LevelRates = ((1, 6.4), (8, 8.2), (11, 10.4), (14, 12.8))
    support_rates: LevelRates = ((1, 6.0), (3, 5.2), (7, 6.4), (10, 8.7), (13, 11.0), (15, 12.8))
    # How much of a player's own pace over the last two levels carries on into this one: on the
    # same past games 0.3 did best, and taking none of it was only half a percent worse.
    own_pace_weight: float = 0.3
    own_pace_bounds: tuple[float, float] = (0.4, 2.5)
    # The size of the lumps experience comes in, for each level: a kill pays more the higher the
    # levels. At 11 a band without the widening below held the truth on 83% of the past games'
    # player-minutes of standard Rift and 79% of Swiftplay's, about as often at each level, and
    # just after a level-up as late in a level.
    lump_experience_per_level: float = 11.0
    # The band, as wide as the lumps make it, is widened by this much: the 80th percentile of the
    # error over the band below level 18 in the owner's five full Rift recordings, three standard
    # and two Swiftplay. Each left out in turn, the others' 1.23 to 1.33 held the truth in it 79,
    # 83, 86, 70 and 80% of the time. That is five games and 50 players, not the 1,220
    # player-minutes they make, for a player's error lasts from one minute to the next. The rates,
    # the pace and the lumps above come from the past games instead. It is above 1 because the past
    # games' timelines give a minute's experience as one figure, its lumps smoothed out, and since
    # the scoreboard shows the level of an enemy nobody sees late.
    band_width_scale: float = 1.3


class SwiftplayExperienceRules(ExperienceRules):
    """The same for Swiftplay, whose players start at level 3 and gain experience faster.

    The rates are read the same way, on 117 past Swiftplay games of the same patches.

    `tuning.json`'s "swiftplay_experience".
    """

    starting_level: int = 3
    top_rates: LevelRates = ((3, 10.8), (5, 13.0), (8, 15.5), (11, 18.5), (14, 22.0))
    jungle_rates: LevelRates = ((3, 12.0), (4, 9.3), (7, 12.5), (9, 16.0), (12, 20.0), (14, 24.5))
    middle_rates: LevelRates = ((3, 11.3), (5, 13.0), (8, 15.5), (11, 18.5), (14, 22.5))
    bottom_rates: LevelRates = ((3, 8.6), (5, 11.0), (8, 14.3), (11, 19.0), (14, 23.5))
    support_rates: LevelRates = ((3, 8.2), (5, 10.2), (8, 14.0), (11, 18.8), (14, 22.8))


EXPERIENCE_RULES: Final = ExperienceRules()
SWIFTPLAY_EXPERIENCE_RULES: Final = SwiftplayExperienceRules()


@dataclass(frozen=True)
class _Anchor:
    """The last moment a player's experience was estimated afresh."""

    # The player's time alive since experience started, at that moment.
    alive_seconds: float
    experience: float
    variance: float


@dataclass
class _PlayerExperience:
    """What the tracker remembers of one player between answers."""

    level: int
    role: str
    anchor: _Anchor
    observed_at_seconds: float
    alive_seconds: float
    # The last levels whose start was seen, each with the player's time alive then.
    levels_reached: tuple[tuple[int, float], ...]


def experience_to_reach(level: int) -> int:
    """Return the experience a champion needs for a level: 280 for 2, then 100 more each level.

    Args:
        level: The level.

    Returns:
        The experience from the game's start; 0 for level 1.
    """
    steps = level - 1
    return 180 * steps + 50 * steps * level


class ExperienceTracker:
    """Follows every player's experience through a game, one answer of the game's API after another.

    A game time well before the last one seen starts a new game, and the tracker over.
    """

    def __init__(
        self,
        rules: ExperienceRules = EXPERIENCE_RULES,
        swiftplay_rules: ExperienceRules = SWIFTPLAY_EXPERIENCE_RULES,
    ) -> None:
        """Start with no game.

        Args:
            rules: The rates and how sure they are.
            swiftplay_rules: The same for a Swiftplay.
        """
        self.rules: Final = rules
        self.swiftplay_rules: Final = swiftplay_rules
        self._players: Final[dict[PlayerKey, _PlayerExperience]] = {}
        self._last_game_time_seconds = 0.0

    def update(self, snapshot: GameSnapshot) -> dict[PlayerKey, LevelEstimate]:
        """Take in one answer of the game's API, and return every player's experience.

        Args:
            snapshot: The game's state.

        Returns:
            Each player's experience, by key.
        """
        game_time_seconds = snapshot.game_data.game_time_seconds
        if game_time_seconds < self._last_game_time_seconds - NEW_GAME_SLACK_SECONDS:
            self._players.clear()
        self._last_game_time_seconds = game_time_seconds
        rules = self.swiftplay_rules if snapshot.game_data.is_swiftplay else self.rules
        estimates: dict[PlayerKey, LevelEstimate] = {}
        for player, role_guess in zip(snapshot.players, assign_roles(snapshot), strict=True):
            key = player_key(player)
            known = self._players.get(key)
            state = (
                _first_sight(player.level, role_guess.role, game_time_seconds, rules)
                if known is None or player.level < known.level
                else _follow(known, player, role_guess.role, game_time_seconds, rules)
            )
            self._players[key] = state
            estimates[key] = _estimate(state, player, game_time_seconds, rules)
        return estimates


def _role_rate(role: str, level: int, rules: ExperienceRules) -> float:
    """Return the experience a second a player of a role gains at a level.

    Args:
        role: The role, given or worked out; empty when unknown, taken as the middle lane.
        level: The level.
        rules: The rates.

    Returns:
        The rate.
    """
    rates_by_role = {
        "TOP": rules.top_rates,
        "JUNGLE": rules.jungle_rates,
        "BOTTOM": rules.bottom_rates,
        "UTILITY": rules.support_rates,
    }
    rates = rates_by_role.get(role, rules.middle_rates)
    return next((rate for start, rate in reversed(rates) if level >= start), rates[0][1])


def _usual_experience(role: str, alive_seconds: float, rules: ExperienceRules) -> float:
    """Return what a player of a role usually has after some time alive.

    Args:
        role: The role.
        alive_seconds: The time alive since experience started.
        rules: The rates.

    Returns:
        The experience from the game's start.
    """
    seconds_left = alive_seconds
    for level in range(rules.starting_level, LEVEL_CAP):
        level_floor = experience_to_reach(level)
        rate = _role_rate(role, level, rules)
        level_seconds = (experience_to_reach(level + 1) - level_floor) / rate
        if seconds_left < level_seconds:
            return level_floor + rate * seconds_left
        seconds_left -= level_seconds
    return experience_to_reach(LEVEL_CAP) + _role_rate(role, LEVEL_CAP, rules) * seconds_left


def _first_sight(
    level: int, role: str, game_time_seconds: float, rules: ExperienceRules
) -> _PlayerExperience:
    """Return what is known of a player seen for the first time.

    At the level the game starts everyone at, their experience is known. Above it, they are
    somewhere in their level: where their role usually is by now when that falls inside it, and
    halfway through it when it does not, since the rates are then wrong for them.

    Args:
        level: Their level.
        role: Their role.
        game_time_seconds: The game's clock.
        rules: The rates.

    Returns:
        Their state.
    """
    alive_seconds = max(0.0, game_time_seconds - rules.starts_at_seconds)
    level_floor = experience_to_reach(level)
    level_ceiling = experience_to_reach(level + 1)
    if level <= rules.starting_level:
        return _PlayerExperience(
            level=level,
            role=role,
            anchor=_Anchor(alive_seconds=0.0, experience=float(level_floor), variance=0.0),
            observed_at_seconds=game_time_seconds,
            alive_seconds=alive_seconds,
            levels_reached=((level, 0.0),),
        )
    usual_experience = _usual_experience(role, alive_seconds, rules)
    return _PlayerExperience(
        level=level,
        role=role,
        anchor=_Anchor(
            alive_seconds=alive_seconds,
            experience=(
                usual_experience
                if level_floor <= usual_experience < level_ceiling
                else (level_floor + level_ceiling) / 2
            ),
            variance=float(level_ceiling - level_floor) ** 2,
        ),
        observed_at_seconds=game_time_seconds,
        alive_seconds=alive_seconds,
        levels_reached=(),
    )


def _follow(
    state: _PlayerExperience,
    player: ScoreboardPlayer,
    role: str,
    game_time_seconds: float,
    rules: ExperienceRules,
) -> _PlayerExperience:
    """Count a player's time alive since the last answer, and take in a level-up.

    A level-up pins the experience, up to level 18. A top laner's 19 and 20 come when their quest
    is done, however much they had by then, so those only say that they have at least that much.

    Args:
        state: The player's state.
        player: The player now.
        role: Their role now.
        game_time_seconds: The game's clock.
        rules: The rates.

    Returns:
        The same state, brought up to date.
    """
    counted_from_seconds = max(state.observed_at_seconds, rules.starts_at_seconds)
    if not player.is_dead:
        state.alive_seconds += max(0.0, game_time_seconds - counted_from_seconds)
    state.observed_at_seconds = game_time_seconds
    state.role = role
    if player.level == state.level:
        return state
    level_floor = float(experience_to_reach(player.level))
    if player.level > LEVEL_CAP:
        grown_mean, grown_variance = _grown(state, rules)
        state.anchor = _Anchor(state.alive_seconds, max(grown_mean, level_floor), grown_variance)
    else:
        state.anchor = _Anchor(state.alive_seconds, level_floor, 0.0)
        state.levels_reached = (
            *state.levels_reached[-PACE_LEVEL_COUNT:],
            (player.level, state.alive_seconds),
        )
    state.level = player.level
    return state


def _own_pace(state: _PlayerExperience, rules: ExperienceRules) -> float:
    """Return how fast a player gains experience beside the usual rate of their role.

    Args:
        state: The player's state.
        rules: The rates, and how much of a player's own pace carries on.

    Returns:
        The factor on their role's rates: 1 while no whole level of theirs was seen.
    """
    if len(state.levels_reached) <= 1:
        return 1.0
    first_level, first_alive_seconds = state.levels_reached[0]
    last_level, last_alive_seconds = state.levels_reached[-1]
    own_seconds = last_alive_seconds - first_alive_seconds
    usual_seconds = _usual_seconds(state.role, first_level, last_level, rules)
    lowest_pace, highest_pace = rules.own_pace_bounds
    own_pace = (
        min(max(usual_seconds / own_seconds, lowest_pace), highest_pace)
        if own_seconds > 0
        else highest_pace
    )
    return 1.0 + rules.own_pace_weight * (own_pace - 1.0)


def _usual_seconds(role: str, from_level: int, to_level: int, rules: ExperienceRules) -> float:
    """Return how long a player of a role usually takes from the start of a level to another's.

    Args:
        role: The role.
        from_level: The first level.
        to_level: The last level.
        rules: The rates.

    Returns:
        The seconds alive.
    """
    return sum(
        (experience_to_reach(level + 1) - experience_to_reach(level))
        / _role_rate(role, level, rules)
        for level in range(from_level, to_level)
    )


def _grown(state: _PlayerExperience, rules: ExperienceRules) -> tuple[float, float]:
    """Return a player's experience by the rates alone, and its variance.

    Args:
        state: The player's state.
        rules: The rates.

    Returns:
        The mean and variance, whatever the scoreboard's level leaves room for.
    """
    rate = _own_pace(state, rules) * _role_rate(state.role, state.level, rules)
    gained_experience = rate * (state.alive_seconds - state.anchor.alive_seconds)
    lump_experience = rules.lump_experience_per_level * state.level
    return (
        state.anchor.experience + gained_experience,
        state.anchor.variance + lump_experience * gained_experience,
    )


def _within(mean: float, variance: float, lowest: float, highest: float) -> tuple[float, float]:
    """Return a normal estimate's mean and spread once it is known to lie in a range.

    Args:
        mean: The estimate's mean.
        variance: Its variance.
        lowest: The range's lowest value.
        highest: The range's highest value; infinity when nothing bounds it above.

    Returns:
        The mean and standard deviation of the part of the normal distribution in the range; when
        next to nothing of it is there, those of a value near the end it lies beyond.
    """
    if variance <= 0:
        return min(max(mean, lowest), highest), 0.0
    spread = math.sqrt(variance)
    lowest_score = (lowest - mean) / spread
    highest_score = (highest - mean) / spread
    share_inside = STANDARD_NORMAL.cdf(highest_score) - STANDARD_NORMAL.cdf(lowest_score)
    lowest_density = STANDARD_NORMAL.pdf(lowest_score)
    highest_density = STANDARD_NORMAL.pdf(highest_score)
    if share_inside <= NEGLIGIBLE_SHARE:
        # So far beyond the end, what is left inside falls off from it as an exponential does.
        overshoot = max(mean - highest, lowest - mean)
        depth = min(variance / overshoot, (highest - lowest) / 2)
        return (highest - depth if mean > highest else lowest + depth), depth
    shift = (lowest_density - highest_density) / share_inside
    highest_term = highest_score * highest_density if math.isfinite(highest) else 0.0
    shape = 1 + (lowest_score * lowest_density - highest_term) / share_inside
    return mean + spread * shift, spread * math.sqrt(max(0.0, shape - shift**2))


def _estimate(
    state: _PlayerExperience,
    player: ScoreboardPlayer,
    game_time_seconds: float,
    rules: ExperienceRules,
) -> LevelEstimate:
    """Return a player's experience, and when they reach their next power level.

    Args:
        state: The player's state.
        player: The player now, for when a dead one respawns.
        game_time_seconds: The game's clock.
        rules: The rates.

    Returns:
        Their experience.
    """
    level_floor = experience_to_reach(state.level)
    level_ceiling = experience_to_reach(state.level + 1)
    is_below_the_cap = state.level < LEVEL_CAP
    grown_mean, grown_variance = _grown(state, rules)
    experience, spread_experience = _within(
        grown_mean,
        grown_variance,
        lowest=float(level_floor),
        highest=float(level_ceiling) if is_below_the_cap else math.inf,
    )
    pace = _own_pace(state, rules)
    rate = pace * _role_rate(state.role, state.level, rules)
    next_power_level = next((level for level in POWER_LEVELS if level > state.level), None)
    respawns_at_seconds = game_time_seconds + (
        max(player.respawn_timer_seconds, 0.0) if player.is_dead else 0.0
    )
    grows_from_seconds = max(respawns_at_seconds, rules.starts_at_seconds)
    return LevelEstimate(
        experience=(
            min(round(experience), level_ceiling - 1) if is_below_the_cap else round(experience)
        ),
        band_experience=round(
            rules.band_width_scale * BAND_STANDARD_DEVIATIONS * spread_experience
        ),
        progress_to_next_level=(
            (experience - level_floor) / (level_ceiling - level_floor) if is_below_the_cap else None
        ),
        next_power_level=next_power_level,
        power_level_at_game_time_seconds=(
            grows_from_seconds
            + (level_ceiling - experience) / rate
            + _usual_seconds(state.role, state.level + 1, next_power_level, rules) / pace
            if next_power_level is not None
            else None
        ),
        power_level_band_seconds=(
            rules.band_width_scale * BAND_STANDARD_DEVIATIONS * spread_experience / rate
            if next_power_level is not None
            else None
        ),
    )
