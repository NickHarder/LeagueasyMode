"""A nexus that can be hit on Summoner's Rift, and until when.

Exact: it restates the kill feed by League's own rules. A nexus can be hit while both of its turrets
and at least one of its side's inhibitors are down. A nexus turret stands again 3:00 after its fall,
at part of its health, and an inhibitor after 5:00. In the finished games the recordings know of,
all 924 nexus turrets fell with an inhibitor of their side down, and none while this rule said that
none stood; of 379 nexuses 377 fell with an inhibitor down and 374 with no turret standing by it.

Standard games only: Swiftplay's buildings also fall by themselves, and ARAM's nexus turrets never
come back (`howling_abyss.py`).
"""

from typing import Final, Literal

from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.gold import TURRET_KILLED_EVENT
from leagueasymode.inference.objectives import inhibitor_timers
from leagueasymode.inference.structure_names import read_turret_name
from leagueasymode.overlay_state import OpenNexus

type Side = Literal["ally", "enemy"]

SIDES: Final[tuple[Side, ...]] = ("ally", "enemy")
# Since patch 25.S1.1.
NEXUS_TURRET_RESPAWN_SECONDS: Final = 180.0
NEXUS_TURRET_COUNT: Final = 2


def open_nexuses(snapshot: GameSnapshot) -> list[OpenNexus]:
    """Return each nexus that can be hit now.

    A fall the feed lacks, as after a reconnect, can only hide an open nexus, never make one up:
    both turrets' falls and the inhibitor's have to be in it.

    Args:
        snapshot: The game's state.

    Returns:
        The open ones, the player's own first; none off the standard Rift.
    """
    if not snapshot.game_data.has_standard_rift_objectives:
        return []
    return [
        OpenNexus(side=side, closes_at_game_time_seconds=closes_at_seconds)
        for side in SIDES
        for closes_at_seconds in [_closes_at_seconds(snapshot, side)]
        if closes_at_seconds is not None
    ]


def _closes_at_seconds(snapshot: GameSnapshot, side: Side) -> float | None:
    """Return when a side's open nexus can no longer be hit.

    Args:
        snapshot: The game's state.
        side: Whose nexus.

    Returns:
        When the first of its turrets stands again, or the last of its side's inhibitors when that
        is sooner; None when it cannot be hit now.
    """
    ally_team = snapshot.ally_team()
    # By name: the last fall of each, for a turret that came back can fall again.
    last_fall_by_turret = {
        event.turret_killed_name: event.event_time_seconds
        for event in snapshot.event_list.events
        if event.event_name == TURRET_KILLED_EVENT
        and (turret := read_turret_name(event.turret_killed_name)) is not None
        and turret.tier == "nexus"
        and (turret.team == ally_team) == (side == "ally")
    }
    turrets_back_at = [
        back_at_seconds
        for fell_at_seconds in last_fall_by_turret.values()
        for back_at_seconds in [fell_at_seconds + NEXUS_TURRET_RESPAWN_SECONDS]
        if back_at_seconds > snapshot.game_data.game_time_seconds
    ]
    inhibitors_back_at = [
        timer.respawns_at_game_time_seconds
        for timer in inhibitor_timers(snapshot)
        if timer.side == side
    ]
    if len(turrets_back_at) < NEXUS_TURRET_COUNT or not inhibitors_back_at:
        return None
    return min(*turrets_back_at, max(inhibitors_back_at))
