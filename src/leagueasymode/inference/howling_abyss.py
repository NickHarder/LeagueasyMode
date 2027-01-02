"""The two bases of the Howling Abyss, ARAM's map, from the kill feed: what stands, what is next.

Exact: it restates the feed's turret and inhibitor announcements. In the owner's 38 recorded games
of ARAM: Mayhem the buildings fell in one order, and no turret fell twice: a nexus turret stays
down, as the nexus falling up to nine minutes later without it shows. In their 76 such games in
Riot's match history all 151 nexus turrets fell while that side's inhibitor was down, and 65 of 66
nexuses; the other fell 1.5 seconds after it was due back.
"""

from typing import Final, Literal

from leagueasymode.game_state import EventList, GameSnapshot
from leagueasymode.inference.gold import TURRET_KILLED_EVENT
from leagueasymode.inference.objectives import (
    HOWLING_ABYSS_MAP_NUMBER,
    INHIBITOR_KILLED_EVENT,
    inhibitor_timers,
)
from leagueasymode.inference.structure_names import (
    TurretTier,
    read_inhibitor_name,
    read_turret_name,
)
from leagueasymode.overlay_state import HowlingAbyssBase

type Side = Literal["ally", "enemy"]
type NextBuilding = Literal[
    "outer_turret", "inhibitor_turret", "inhibitor", "nexus_turret", "nexus"
]

SIDES: Final[tuple[Side, ...]] = ("ally", "enemy")
GAME_START_EVENT: Final = "GameStart"
# A feed that starts by then has missed no building: in the owner's 80 games of ARAM and its Mayhem
# whose history tells, the first fell at 3:35 at the earliest.
NO_BUILDING_FALLS_BEFORE_SECONDS: Final = 180.0
OUTER_TURRET_TIER: Final[TurretTier] = "outer"
# The lane has two turrets, and the game numbers the one before the inhibitor as the Rift's inner.
INHIBITOR_TURRET_TIER: Final[TurretTier] = "inner"
NEXUS_TURRET_TIER: Final[TurretTier] = "nexus"
NEXUS_TURRET_COUNT: Final = 2


def howling_abyss_bases(
    snapshot: GameSnapshot, feed_as_sent: EventList | None = None
) -> list[HowlingAbyssBase]:
    """Return what still stands of each side's base, on the Howling Abyss.

    Args:
        snapshot: The game's state, with the game's whole feed.
        feed_as_sent: The feed of the game's answer as it came, where the snapshot's has entries
            from before a reconnect put back in front (`kept_feed.py`); None when it is the same.

    Returns:
        The player's base and the enemy's; none on any other map, or when the feed may have missed
        a building's fall (`_holds_every_fall`).
    """
    is_on_the_abyss = snapshot.game_data.map_number == HOWLING_ABYSS_MAP_NUMBER
    if not is_on_the_abyss or not _holds_every_fall(
        feed_as_sent if feed_as_sent is not None else snapshot.event_list
    ):
        return []
    inhibitors_down = {timer.side for timer in inhibitor_timers(snapshot)}
    return [_base_of(snapshot, side, is_inhibitor_down=side in inhibitors_down) for side in SIDES]


def _holds_every_fall(feed_as_sent: EventList) -> bool:
    """Return whether the feed can have missed no building's fall.

    After a reconnect the game starts the feed over, with a "GameStart" of that moment. What fell
    while the game was silent is then in no feed, nor what fell before when this engine was not
    running yet. So an answer whose feed is empty or has no start says nothing either.

    Args:
        feed_as_sent: The feed, as the game sent it last.

    Returns:
        Whether the feed has a start, and every start in it is from before any building can fall.
    """
    start_times_seconds = [
        event.event_time_seconds
        for event in feed_as_sent.events
        if event.event_name == GAME_START_EVENT
    ]
    return bool(start_times_seconds) and max(start_times_seconds) < NO_BUILDING_FALLS_BEFORE_SECONDS


def _base_of(snapshot: GameSnapshot, side: Side, *, is_inhibitor_down: bool) -> HowlingAbyssBase:
    """Return what still stands of one side's base.

    A building that fell says that the turrets before it are down, also when the feed lacks them.
    The inhibitor comes back, so only its own fall says that it is down.

    Args:
        snapshot: The game's state.
        side: Whose base.
        is_inhibitor_down: Whether its inhibitor is down now.

    Returns:
        The base.
    """
    events = snapshot.event_list.events
    ally_team = snapshot.ally_team()
    is_allied = side == "ally"
    # By name, for a turret the feed announces twice has fallen once.
    tier_by_fallen_turret = {
        event.turret_killed_name: turret.tier
        for event in events
        if event.event_name == TURRET_KILLED_EVENT
        and (turret := read_turret_name(event.turret_killed_name)) is not None
        and (turret.team == ally_team) == is_allied
    }
    fallen_tiers = list(tier_by_fallen_turret.values())
    nexus_turrets_standing = max(NEXUS_TURRET_COUNT - fallen_tiers.count(NEXUS_TURRET_TIER), 0)
    has_inhibitor_fallen = any(
        event.event_name == INHIBITOR_KILLED_EVENT
        and (inhibitor := read_inhibitor_name(event.inhibitor_killed_name)) is not None
        and (inhibitor.team == ally_team) == is_allied
        for event in events
    )
    next_building: NextBuilding
    if is_inhibitor_down:
        next_building = "nexus_turret" if nexus_turrets_standing > 0 else "nexus"
    elif (
        has_inhibitor_fallen
        or INHIBITOR_TURRET_TIER in fallen_tiers
        or NEXUS_TURRET_TIER in fallen_tiers
    ):
        next_building = "inhibitor"
    elif OUTER_TURRET_TIER in fallen_tiers:
        next_building = "inhibitor_turret"
    else:
        next_building = "outer_turret"
    return HowlingAbyssBase(
        side=side, next_building=next_building, nexus_turrets_standing=nexus_turrets_standing
    )
