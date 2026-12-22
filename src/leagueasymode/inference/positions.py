"""Positions (estimator 7): where each player likely is now, from their latest clue.

The plan names a particle filter. Over the map's 81 points, the exact filter it approximates, a
chance for each point (a histogram filter), does the same work without sampling noise, so that is
what runs. From a player's latest clue (`clues.py`) they can be at any point they could have
walked to since at their move speed, and from their fountain at the head start its boost gives.
Each such point is weighed by how much a player of their role is found in its region at this stage
of the game (`ROLE_REGION_SHARES`): a laner in their lane until the lanes open, and hardly more
there than elsewhere late. With no clue for long, the reach covers the map and the role's habits
alone remain. Around 4:00, a jungler's own habit from past games, the half of the map they are
usually on then (`jungle_starts.py`), weighs each half too. The soonest they could reach each
lane is the walk from the clue's place at full speed, less the time since.
"""

import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict

from leagueasymode.game_state import ScoreboardPlayer
from leagueasymode.inference.rift_map import RIFT_MAP, TEAM_PREFIX, fountain_of, region_center
from leagueasymode.jungle_starts import (
    MAP_HALF_BY_REGION,
    FourMinuteSides,
    four_minute_half_weights,
)
from leagueasymode.overlay_state import PositionClue, PositionEstimate, RegionChance

# The regions as they stand to a player's team ("own" and "enemy" stand for its prefix), in the
# order of the rows below.
SHARED_REGIONS: Final = (
    "top_lane",
    "mid_lane",
    "bot_lane",
    "top_river",
    "bot_river",
    "own_top_jungle",
    "own_bot_jungle",
    "enemy_top_jungle",
    "enemy_bot_jungle",
    "own_base",
    "enemy_base",
)
# When the laning phase ends, and when the teams mostly move together: the rows' three stages.
PHASE_ENDS_SECONDS: Final = (840.0, 1260.0)
# Swiftplay gets there sooner. Ends chosen on one half of the 123 past Swiftplay games score, on the
# other, a Brier of 0.187 and 0.192 for a laner being away; the standard game's 0.207 and 0.206.
SWIFTPLAY_PHASE_ENDS_SECONDS: Final = (660.0, 900.0)
# The percentage of their living time a player of each role spends in each region: until 14:00,
# until 21:00, and after. Counted over 171,692 positions, one a minute, in the timelines of 693
# past Rift games of the recordings, the recorded games themselves left out.
ROLE_REGION_SHARES: Final[Mapping[str, tuple[tuple[float, ...], ...]]] = {
    "TOP": (
        (75.5, 1.2, 0.5, 13.4, 0.4, 0.8, 0.2, 0.6, 0.1, 7.2, 0.1),
        (51.1, 10.3, 5.7, 9.5, 3.8, 3.6, 2.2, 2.9, 1.4, 8.8, 0.6),
        (21.0, 18.7, 11.6, 7.2, 6.5, 4.8, 4.2, 3.8, 3.5, 12.3, 6.3),
    ),
    "MIDDLE": (
        (0.9, 75.7, 1.6, 2.8, 5.7, 0.9, 1.7, 0.5, 0.8, 9.3, 0.1),
        (6.2, 43.0, 13.2, 4.7, 9.5, 3.0, 5.3, 1.6, 2.9, 9.9, 0.7),
        (8.5, 27.6, 13.7, 5.5, 7.8, 4.2, 6.5, 2.4, 3.7, 14.1, 5.9),
    ),
    "BOTTOM": (
        (0.2, 1.4, 72.5, 0.1, 16.6, 0.1, 1.3, 0.1, 0.5, 7.4, 0.1),
        (3.0, 23.2, 40.3, 1.9, 12.5, 1.5, 4.6, 0.6, 2.1, 9.9, 0.6),
        (6.0, 32.6, 12.4, 5.2, 7.6, 4.3, 6.7, 2.3, 3.1, 14.4, 5.3),
    ),
    "UTILITY": (
        (0.6, 2.1, 63.1, 0.7, 21.1, 0.3, 2.7, 0.2, 0.9, 8.2, 0.1),
        (3.4, 21.0, 29.3, 4.1, 16.1, 3.2, 7.1, 1.7, 3.5, 10.2, 0.5),
        (4.1, 28.3, 8.6, 6.8, 9.4, 5.8, 8.5, 3.2, 4.7, 14.9, 5.7),
    ),
    "JUNGLE": (
        (3.3, 6.5, 4.0, 8.4, 12.4, 26.6, 27.8, 2.6, 2.7, 5.8, 0.1),
        (5.4, 11.9, 6.0, 9.5, 12.3, 18.5, 19.1, 3.9, 4.6, 8.2, 0.5),
        (5.4, 15.7, 6.0, 7.5, 9.1, 13.6, 15.2, 4.4, 5.6, 11.9, 5.7),
    ),
}
HOME_REGIONS: Final[Mapping[str, frozenset[str]]] = {
    "TOP": frozenset({"top_lane"}),
    "MIDDLE": frozenset({"mid_lane"}),
    "BOTTOM": frozenset({"bot_lane"}),
    "UTILITY": frozenset({"bot_lane"}),
    "JUNGLE": frozenset({"own_top_jungle", "own_bot_jungle"}),
}
# The middle of each lane, where its fights are.
LANE_MIDDLES: Final = {"top": "top_lane_corner", "mid": "mid_center", "bot": "bot_lane_corner"}
REGION_WORDS: Final = {
    "top_lane": "top lane",
    "mid_lane": "mid lane",
    "bot_lane": "bot lane",
    "top_river": "top river",
    "bot_river": "bot river",
}
SHOWN_REGION_COUNT: Final = 3
# How many of the map's points each region has.
POINT_COUNT_BY_REGION: Final = Counter(point.region for point in RIFT_MAP.points.values())


class PositionRules(BaseModel):
    """How far a champion may have gone, and when a jungler's habit weighs.

    `tuning.json`'s "positions".
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The farthest a champion may be is what they walk without a pause. (At 0.8 with no head start,
    # until 2026-12-22, the true region was out of reach in 94 of 1,133 player-minutes; now 28.)
    moving_share: float = 1.0
    # Out of their fountain they run faster for some seconds (Homeguard): half of them have covered
    # 6,300 units after 12 seconds, where a walk at 380 covers 4,600.
    fountain_head_start_units: float = 3000.0
    # A jungler's 4:00 habit weighs the halves of the map from 3:00 to 5:00.
    four_minute_habit_from_seconds: float = 180.0
    four_minute_habit_until_seconds: float = 300.0
    # An enemy seen this recently (`sightings.py`) is in sight: the minimap draws no likely place.
    seen_for_seconds: float = 3.0
    # A laner at least this likely to be away from their lane is roaming: the minimap's "jungler
    # and roamers only" setting shows them, and the jungler.
    roaming_chance: float = 0.5


# The roles that play in a lane; the jungler roams by trade.
LANE_ROLES: Final = frozenset({"TOP", "MIDDLE", "BOTTOM", "UTILITY"})


POSITION_RULES: Final = PositionRules()


def is_roaming(role: str, location: PositionEstimate | None, rules: PositionRules) -> bool:
    """Return whether a laner is likely away from their lane, as a lane gank or a roam is.

    Args:
        role: Their role.
        location: Where they likely are; None while dead or not estimated.
        rules: The positions' rules, for how likely is roaming.

    Returns:
        Whether they are a laner at least `rules.roaming_chance` likely to be away from it.
    """
    return (
        role in LANE_ROLES and location is not None and location.away_chance >= rules.roaming_chance
    )


def position_estimate(
    player: ScoreboardPlayer,
    role: str,
    clues: Sequence[PositionClue],
    *,
    move_speed: float,
    game_time_seconds: float,
    ally_team: str,
    is_swiftplay: bool = False,
    seen_at_seconds: float | None = None,
    four_minute_sides: FourMinuteSides | None = None,
    rules: PositionRules = POSITION_RULES,
) -> PositionEstimate | None:
    """Return where a player likely is now.

    Args:
        player: The player.
        role: Their role, given or worked out; empty when unknown.
        clues: Their clues so far, oldest first.
        move_speed: Their move speed, in game units a second.
        game_time_seconds: The game's clock.
        ally_team: The team of the player on this machine, to put regions in their words.
        is_swiftplay: Whether the game is Swiftplay, whose lanes open sooner.
        seen_at_seconds: When the other team last saw them (`sightings.py`), which names no place
            but ends the time they were unseen; None when unknown.
        four_minute_sides: Where their past jungle games found them at 4:00; None when unknown.
        rules: How far a champion may have gone.

    Returns:
        The estimate; None while they are dead, since their respawn is known.
    """
    if player.is_dead:
        return None
    last_clue = clues[-1] if clues else None
    start_points = _start_points(player.team, last_clue)
    since_seconds = max(
        0.0, game_time_seconds - (last_clue.game_time_seconds if last_clue is not None else 0.0)
    )
    chances = point_chances(
        player.team,
        role,
        clues,
        move_speed=move_speed,
        game_time_seconds=game_time_seconds,
        is_swiftplay=is_swiftplay,
        four_minute_sides=four_minute_sides,
        rules=rules,
    )
    chance_by_region = {
        region: total_chance(
            chance for name, chance in chances.items() if RIFT_MAP.points[name].region == region
        )
        for region in dict.fromkeys(RIFT_MAP.points[name].region for name in chances)
    }
    # The head start out of the fountain, as time already walked.
    ahead_seconds = since_seconds + _head_start_units(last_clue, rules) / move_speed
    home_regions = home_regions_of(role, player.team)
    likeliest = sorted(chance_by_region.items(), key=lambda entry: entry[1], reverse=True)
    return PositionEstimate(
        regions=[
            RegionChance(
                region=region,
                label=_region_label(region, ally_team),
                chance=chance,
                x_position=region_center(region)[0],
                y_position=region_center(region)[1],
            )
            for region, chance in likeliest[:SHOWN_REGION_COUNT]
        ],
        away_chance=(
            total_chance(
                chance
                for name, chance in chances.items()
                if RIFT_MAP.points[name].region not in home_regions
            )
            if home_regions
            else 0.0
        ),
        unseen_seconds=_unseen_seconds(last_clue, seen_at_seconds, game_time_seconds),
        reach_top_seconds=_reach_seconds(start_points, "top", move_speed, ahead_seconds),
        reach_mid_seconds=_reach_seconds(start_points, "mid", move_speed, ahead_seconds),
        reach_bot_seconds=_reach_seconds(start_points, "bot", move_speed, ahead_seconds),
    )


def point_chances(
    team: str,
    role: str,
    clues: Sequence[PositionClue],
    *,
    move_speed: float,
    game_time_seconds: float,
    is_swiftplay: bool = False,
    four_minute_sides: FourMinuteSides | None = None,
    rules: PositionRules = POSITION_RULES,
) -> dict[str, float]:
    """Return the chance a living player is at each of the map's points now.

    Args:
        team: Their team.
        role: Their role, given or worked out; empty when unknown.
        clues: Their clues so far, oldest first.
        move_speed: Their move speed, in game units a second.
        game_time_seconds: The game's clock.
        is_swiftplay: Whether the game is Swiftplay, whose lanes open sooner.
        four_minute_sides: Where a jungler's past games found them at 4:00, which weighs the
            halves of the map from 3:00 to 5:00; None when unknown.
        rules: How far a champion may have gone.

    Returns:
        The chances by point name, adding up to 1; a point they cannot be at is left out.
    """
    last_clue = clues[-1] if clues else None
    start_points = _start_points(team, last_clue)
    since_seconds = max(
        0.0, game_time_seconds - (last_clue.game_time_seconds if last_clue is not None else 0.0)
    )
    nearest_start = {
        name: min(RIFT_MAP.distances_from(start).get(name, math.inf) for start in start_points)
        for name in RIFT_MAP.points
    }
    reach_units = move_speed * rules.moving_share * since_seconds + _head_start_units(
        last_clue, rules
    )
    is_four_minute_habit_on = (
        four_minute_sides is not None
        and role == "JUNGLE"
        and rules.four_minute_habit_from_seconds
        <= game_time_seconds
        <= rules.four_minute_habit_until_seconds
    )
    half_weights: Mapping[str, float] = (
        four_minute_half_weights(four_minute_sides, team)
        if four_minute_sides is not None and is_four_minute_habit_on
        else {}
    )
    region_weights = _region_weights(role, team, game_time_seconds, is_swiftplay=is_swiftplay)
    reachable_weights = {
        name: region_weights[RIFT_MAP.points[name].region]
        * _half_weight(RIFT_MAP.points[name].region, half_weights)
        for name, distance in nearest_start.items()
        if distance <= reach_units
    }
    point_weights = (
        reachable_weights
        if sum(reachable_weights.values()) > 0
        else dict.fromkeys(start_points, 1.0)
    )
    total_weight = sum(point_weights.values())
    return {name: weight / total_weight for name, weight in point_weights.items()}


def home_regions_of(role: str, team: str) -> frozenset[str]:
    """Return the map's regions where a player of a role plays.

    Args:
        role: Their role.
        team: Their team.

    Returns:
        Their lane, or both halves of their team's jungle; none for an unknown role.
    """
    return frozenset(_team_region(region, team) for region in HOME_REGIONS.get(role, frozenset()))


def region_shares(
    role: str, team: str, game_time_seconds: float, *, is_swiftplay: bool
) -> dict[str, float]:
    """Return how much of their living time a player of a role spends in each of the map's regions.

    Args:
        role: Their role; empty when unknown, when the five roles' shares are added up.
        team: Their team.
        game_time_seconds: The game's clock.
        is_swiftplay: Whether the game is Swiftplay, whose lanes open sooner.

    Returns:
        Each region's share, on the scale of `ROLE_REGION_SHARES`.
    """
    phase_ends = SWIFTPLAY_PHASE_ENDS_SECONDS if is_swiftplay else PHASE_ENDS_SECONDS
    phase = sum(game_time_seconds >= end for end in phase_ends)
    known_roles = [role] if role in ROLE_REGION_SHARES else list(ROLE_REGION_SHARES)
    rows = [ROLE_REGION_SHARES[known_role][phase] for known_role in known_roles]
    return {
        _team_region(region, team): math.fsum(row[index] for row in rows)
        for index, region in enumerate(SHARED_REGIONS)
    }


def total_chance(chances: Iterable[float]) -> float:
    """Return the chance of any one of several places, a player being at one of them at most.

    Args:
        chances: Each place's chance.

    Returns:
        Their sum, at most 1: rounding can take the sum of every place a hair past it.
    """
    return min(1.0, math.fsum(chances))


def reach_seconds_of(estimate: PositionEstimate, lane: str) -> float | None:
    """Return the soonest a player could be in a lane's middle.

    Args:
        estimate: Their position.
        lane: "top", "mid" or "bot".

    Returns:
        The seconds; None for another word.
    """
    return {
        "top": estimate.reach_top_seconds,
        "mid": estimate.reach_mid_seconds,
        "bot": estimate.reach_bot_seconds,
    }.get(lane)


def _unseen_seconds(
    clue: PositionClue | None, seen_at_seconds: float | None, game_time_seconds: float
) -> float | None:
    """Return how long a player has been unseen: since their latest clue or sighting.

    Args:
        clue: Their latest clue; None without one.
        seen_at_seconds: When the other team last saw them; None when unknown.
        game_time_seconds: The game's clock.

    Returns:
        The seconds since the later of the two; None with neither.
    """
    known_at_seconds = [
        seconds
        for seconds in (clue.game_time_seconds if clue is not None else None, seen_at_seconds)
        if seconds is not None
    ]
    return max(0.0, game_time_seconds - max(known_at_seconds)) if known_at_seconds else None


def _start_points(team: str, clue: PositionClue | None) -> list[str]:
    """Return the points a player was at, or among, at their latest clue.

    Args:
        team: Their team.
        clue: Their latest clue; None without one, when they started in their fountain.

    Returns:
        The points' names.
    """
    if clue is None:
        return [fountain_of(team)]
    if clue.kind not in {"lane", "jungle"} and clue.point_name is not None:
        return [clue.point_name]
    regions = _clue_regions(clue)
    in_regions = [name for name, point in RIFT_MAP.points.items() if point.region in regions]
    return in_regions or [fountain_of(team)]


def _clue_regions(clue: PositionClue) -> frozenset[str]:
    """Return the map's regions a clue that names no single point puts a player in.

    Args:
        clue: The clue: a lane's region, or a team's jungle ("chaos_jungle").

    Returns:
        The regions: the lane, or both halves of the team's jungle.
    """
    if clue.kind != "jungle":
        return frozenset({clue.region})
    team_prefix = clue.region.removesuffix("_jungle")
    return frozenset({f"{team_prefix}_top_jungle", f"{team_prefix}_bot_jungle"})


def _team_region(region: str, team: str) -> str:
    """Return a region of the habits' words ("own_top_jungle") as the map names it.

    Args:
        region: The region, with "own" or "enemy" for a team.
        team: The player's team.

    Returns:
        The map's region.
    """
    own_prefix = TEAM_PREFIX.get(team, "order")
    enemy_prefix = "chaos" if own_prefix == "order" else "order"
    return region.replace("own_", f"{own_prefix}_").replace("enemy_", f"{enemy_prefix}_")


def _half_weight(region: str, half_weights: Mapping[str, float]) -> float:
    """Return how much a habit weighs a region by the half of the map it is in.

    Args:
        region: The map's region.
        half_weights: The weight of each half; empty for none.

    Returns:
        The weight; 1 for a base, which is in no half, or without a habit.
    """
    half = MAP_HALF_BY_REGION.get(region)
    return half_weights.get(half, 1.0) if half is not None else 1.0


def _region_weights(
    role: str, team: str, game_time_seconds: float, *, is_swiftplay: bool
) -> dict[str, float]:
    """Return how much each of a region's points weighs for a player of a role and team.

    A region's share of the role's time is spread over its points, so that a region does not weigh
    more for having more of them.

    Args:
        role: Their role; empty when unknown, when the five roles' shares are averaged.
        team: Their team.
        game_time_seconds: The game's clock.
        is_swiftplay: Whether the game is Swiftplay, whose lanes open sooner.

    Returns:
        The weight of one point, by region.
    """
    shares = region_shares(role, team, game_time_seconds, is_swiftplay=is_swiftplay)
    return {region: share / POINT_COUNT_BY_REGION[region] for region, share in shares.items()}


def _head_start_units(clue: PositionClue | None, rules: PositionRules) -> float:
    """Return how much farther than their walk a player may be, from what their clue says.

    Args:
        clue: Their latest clue; None without one.
        rules: How far a champion may have gone.

    Returns:
        The fountain's head start when the clue put them in it, else 0. At the game's start, with
        no clue, they wait for the minions.
    """
    return rules.fountain_head_start_units if clue is not None and clue.kind == "fountain" else 0.0


def _region_label(region: str, ally_team: str) -> str:
    """Return a region in words, from the side of the player on this machine.

    Args:
        region: The map's region.
        ally_team: Their team.

    Returns:
        Such as "bot lane", "their top jungle" or "your base".
    """
    if region in REGION_WORDS:
        return REGION_WORDS[region]
    team_prefix, _, rest = region.partition("_")
    whose = "your" if team_prefix == TEAM_PREFIX.get(ally_team, "order") else "their"
    return f"{whose} {rest.replace('_', ' ')}"


def _reach_seconds(
    start_points: list[str], lane: str, move_speed: float, ahead_seconds: float
) -> float:
    """Return the soonest a player could be in a lane's middle, walking at full speed.

    Args:
        start_points: Where they were at their latest clue.
        lane: "top", "mid" or "bot".
        move_speed: Their move speed.
        ahead_seconds: The time since that clue, with any head start they had.

    Returns:
        The seconds from now; 0 when they could be there already.
    """
    target = LANE_MIDDLES[lane]
    walk_units = min(RIFT_MAP.distance(start, target) for start in start_points)
    return max(0.0, walk_units / move_speed - ahead_seconds)
