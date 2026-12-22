"""Structures, from the kill feed: each side's turrets down per lane, and the inhibitors they open.

Exact: it restates the feed's `TurretKilled` and inhibitor announcements, read by the turret names
the gold and the clues already read (`structure_names.py`: "Turret_TChaos_L2_P3_…" is the
enemy's top outer turret, when you play on the blue side). The two nexus turrets are left out:
whether they come back, and when, the feed does not say.
"""

from typing import Final, Literal

from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.gold import TURRET_KILLED_EVENT
from leagueasymode.inference.objectives import (
    INHIBITOR_KILLED_EVENT,
    fell_by_itself,
    inhibitor_timers,
)
from leagueasymode.inference.structure_names import read_inhibitor_name, read_turret_name
from leagueasymode.overlay_state import LaneStructures

type Side = Literal["ally", "enemy"]
type Lane = Literal["top", "mid", "bot"]

SIDES: Final[tuple[Side, ...]] = ("ally", "enemy")
LANES: Final[tuple[Lane, ...]] = ("top", "mid", "bot")
# A lane's turrets, outer to inhibitor; the nexus turrets have no lane.
LANE_TURRET_TIERS: Final = frozenset({"outer", "inner", "inhibitor"})
INHIBITOR_TURRET_TIER: Final = "inhibitor"


def lane_structures(snapshot: GameSnapshot) -> list[LaneStructures]:
    """Return each lane that has lost a turret: how many, and whether its inhibitor is open.

    A turret the feed announces twice counts once; a name this module does not recognize, and
    a nexus turret, are left out. An inhibitor is open while its turret is down and it stands; while
    it is down itself, its timer shows instead. A turret that fell by itself (`fell_by_itself`, in
    Swiftplay) counts as down and opens nothing, and an inhibitor that fell so is not open either.

    Args:
        snapshot: The game's state.

    Returns:
        The lanes, the player's side first, top to bot.
    """
    ally_team = snapshot.ally_team()
    turrets_down: set[tuple[Side, Lane, str]] = set()
    # The lanes whose inhibitor turret a team took, and those whose inhibitor fell by itself.
    lanes_opened: set[tuple[Side, Lane]] = set()
    self_fallen_inhibitors: set[tuple[Side, Lane]] = set()
    for event in snapshot.event_list.events:
        turret = (
            read_turret_name(event.turret_killed_name)
            if event.event_name == TURRET_KILLED_EVENT
            else None
        )
        inhibitor = (
            read_inhibitor_name(event.inhibitor_killed_name)
            if event.event_name == INHIBITOR_KILLED_EVENT
            else None
        )
        if inhibitor is not None and fell_by_itself(snapshot, event):
            self_fallen_inhibitors.add(
                ("ally" if inhibitor.team == ally_team else "enemy", inhibitor.lane)
            )
        if turret is None or turret.tier not in LANE_TURRET_TIERS:
            continue
        owner_side: Side = "ally" if turret.team == ally_team else "enemy"
        turrets_down.add((owner_side, turret.lane, turret.tier))
        if turret.tier == INHIBITOR_TURRET_TIER and not fell_by_itself(snapshot, event):
            lanes_opened.add((owner_side, turret.lane))
    inhibitors_down = {
        (timer.side, timer.lane) for timer in inhibitor_timers(snapshot)
    } | self_fallen_inhibitors
    lanes: list[LaneStructures] = []
    for side in SIDES:
        for lane in LANES:
            tiers_down = {
                tier
                for down_side, down_lane, tier in turrets_down
                if (down_side, down_lane) == (side, lane)
            }
            if not tiers_down:
                continue
            lanes.append(
                LaneStructures(
                    side=side,
                    lane=lane,
                    turrets_down=len(tiers_down),
                    is_inhibitor_exposed=(side, lane) in lanes_opened
                    and (side, lane) not in inhibitors_down,
                )
            )
    return lanes
