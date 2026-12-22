"""Objective timers, from the kill feed: epic monsters, the buffs they give, and inhibitors.

These restate what the game announces (a monster's death, an inhibitor falling, the rift changing
for the soul) with the spawn rules applied; nothing is estimated. A rule is written as verified once
it is long-standing or the owner has confirmed it for this season; a rule that changes with a new
season goes back to unverified, and the overlay marks its times as provisional, until it is
confirmed again.
"""

from dataclasses import dataclass
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from leagueasymode.game_state import GameEvent, GameSnapshot
from leagueasymode.inference.structure_names import read_inhibitor_name
from leagueasymode.overlay_state import BuffTimer, DragonTimer, InhibitorTimer, ObjectiveTimer

DRAGON_KILL_EVENT: Final = "DragonKill"
BARON_KILL_EVENT: Final = "BaronKill"
HERALD_KILL_EVENT: Final = "HeraldKill"
# One for each Voidgrub: the three standard Rift games recorded with them (2026-10-29 and
# 2026-11-14) send three, all within 8 to 20 seconds, from 8:35.
VOIDGRUB_KILL_EVENT: Final = "HordeKill"
VOIDGRUB_COUNT: Final = 3
INHIBITOR_KILLED_EVENT: Final = "InhibKilled"
INHIBITOR_RESPAWNED_EVENT: Final = "InhibRespawned"
INHIBITOR_RESPAWNING_SOON_EVENT: Final = "InhibRespawningSoon"
ELDER_DRAGON_TYPE: Final = "Elder"
DEFAULT_MAP_TERRAIN: Final = "Default"
# The rift's element, as the game's terrain names it, by the feed's type of an elemental dragon.
# From the third dragon on every dragon is of the rift's element, which is the soul's: in the 5
# recorded full Rift games the terrain stayed "Default" throughout, while the dragons died as
# Water, Earth, then Chemtech three times; Air, Earth, then Water twice.
TERRAIN_BY_DRAGON_TYPE: Final = {
    "Fire": "Infernal",
    "Water": "Ocean",
    "Earth": "Mountain",
    "Air": "Cloud",
    "Hextech": "Hextech",
    "Chemtech": "Chemtech",
}
# The dragon whose element is the rift's and the soul's: the third to spawn.
RIFT_ELEMENT_DRAGON_NUMBER: Final = 3
BARON_BUFF_SECONDS: Final = 180.0
ELDER_BUFF_SECONDS: Final = 150.0
INHIBITOR_RESPAWN_SECONDS: Final = 300.0
# ARAM's map, the Howling Abyss, and its inhibitors' respawn: in the owner's 38 recorded games of
# ARAM: Mayhem each of the 32 that came back did so 249.88 to 250.01 seconds after it fell.
HOWLING_ABYSS_MAP_NUMBER: Final = 12
HOWLING_ABYSS_INHIBITOR_RESPAWN_SECONDS: Final = 250.0
# How long before an inhibitor is back the feed announces it. In the 47 recorded games all 8
# announcements came 234.99 to 235.08 seconds after the fall and 14.89 to 14.98 before the
# respawn, each on the Howling Abyss and none for an inhibitor's first fall of the game.
INHIBITOR_ANNOUNCED_BEFORE_RESPAWN_SECONDS: Final = 15.0
# An announcement this close to the rule's time confirms it. The rule's time then stands: counted
# from the fall it was within 0.06 seconds of the 8 respawns, from the announcement within 0.11.
CONFIRMING_ANNOUNCEMENT_SECONDS: Final = 1.0
# Who the feed names as the killer of a structure that fell by itself. From 25:26 of the recorded
# Swiftplay of 2026-10-30 every standing turret and inhibitor of both teams fell that way, with
# the game still on: a turret's killer was a turret (its own name), an inhibitor's "Unknown".
SELF_FALLEN_TURRET_KILLER_PREFIX: Final = "Turret_"
SELF_FALLEN_INHIBITOR_KILLER: Final = "Unknown"


class DragonRules(BaseModel):
    """When dragons spawn, in game seconds.

    `tuning.json`'s "dragon".
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    first_spawn_seconds: float = 300.0
    respawn_seconds: float = 300.0
    elder_respawn_seconds: float = 360.0
    dragons_for_soul: int = 4


DRAGON_RULES: Final = DragonRules()


def dragon_timer(snapshot: GameSnapshot, rules: DragonRules = DRAGON_RULES) -> DragonTimer:
    """Return the next dragon's timer, and each team's dragons, as of a snapshot.

    Args:
        snapshot: The game's state.
        rules: The spawn rules.

    Returns:
        The timer of the next dragon, which is the Elder Dragon once a team has the soul. The
        soul's element is the terrain's when the game names one, else the third dragon's.
    """
    game_time_seconds = snapshot.game_data.game_time_seconds
    dragon_kills = sorted(
        (event for event in snapshot.event_list.events if event.event_name == DRAGON_KILL_EVENT),
        key=lambda event: event.event_time_seconds,
    )
    ally_team = snapshot.ally_team()
    elemental_kills = [event for event in dragon_kills if event.dragon_type != ELDER_DRAGON_TYPE]
    elemental_kill_teams = [snapshot.team_of(event.killer_name) for event in elemental_kills]
    ally_dragon_count = sum(1 for team in elemental_kill_teams if team == ally_team)
    enemy_dragon_count = sum(
        1 for team in elemental_kill_teams if team is not None and team != ally_team
    )
    soul_holder = _soul_holder(ally_dragon_count, enemy_dragon_count, rules)
    spawns_at_seconds = _next_spawn_seconds(dragon_kills, soul_holder is not None, rules)
    terrain = snapshot.game_data.map_terrain
    soul_type = (
        terrain if terrain and terrain != DEFAULT_MAP_TERRAIN else _soul_type_of(elemental_kills)
    )
    return DragonTimer(
        objective="elder_dragon" if soul_holder is not None else "dragon",
        status=_status(game_time_seconds, spawns_at_seconds, has_any_kill=bool(dragon_kills)),
        spawns_at_game_time_seconds=spawns_at_seconds,
        ally_dragon_count=ally_dragon_count,
        enemy_dragon_count=enemy_dragon_count,
        soul_type=soul_type,
        soul_holder=soul_holder,
    )


def _soul_type_of(elemental_kills: list[GameEvent]) -> str | None:
    """Return the soul's element, read from the dragons that have died.

    The game's `mapTerrain` should name it and, in every recorded game, says "Default" all game
    long. The third dragon is of the rift's element, and so is every later one.

    Args:
        elemental_kills: Every elemental dragon's kill so far, oldest first.

    Returns:
        The element as the terrain would name it ("Infernal", "Ocean"); the feed's own word for
        a type not known here; None until the third dragon has died, or when its kill names no
        type.
    """
    if len(elemental_kills) < RIFT_ELEMENT_DRAGON_NUMBER:
        return None
    dragon_type = elemental_kills[RIFT_ELEMENT_DRAGON_NUMBER - 1].dragon_type
    if not dragon_type:
        return None
    return TERRAIN_BY_DRAGON_TYPE.get(dragon_type, dragon_type)


def _soul_holder(
    ally_dragon_count: int, enemy_dragon_count: int, rules: DragonRules
) -> Literal["ally", "enemy"] | None:
    """Return which side has the dragon soul, if either.

    Args:
        ally_dragon_count: Elemental dragons the player's team has taken.
        enemy_dragon_count: Elemental dragons the other team has taken.
        rules: How many dragons make the soul.

    Returns:
        "ally", "enemy", or None.
    """
    if ally_dragon_count >= rules.dragons_for_soul:
        return "ally"
    if enemy_dragon_count >= rules.dragons_for_soul:
        return "enemy"
    return None


def _next_spawn_seconds(
    dragon_kills: list[GameEvent], has_soul_been_taken: bool, rules: DragonRules
) -> float:
    """Return when the next dragon spawns.

    Args:
        dragon_kills: Every dragon kill so far, oldest first.
        has_soul_been_taken: Whether a team has the soul, after which only the Elder spawns.
        rules: The spawn rules.

    Returns:
        The game time of the next spawn, in seconds.
    """
    if not dragon_kills:
        return rules.first_spawn_seconds
    last_kill_seconds = dragon_kills[-1].event_time_seconds
    if has_soul_been_taken:
        return last_kill_seconds + rules.elder_respawn_seconds
    return last_kill_seconds + rules.respawn_seconds


def _status(
    game_time_seconds: float, spawns_at_seconds: float, has_any_kill: bool
) -> Literal["not_spawned", "respawning", "alive"]:
    """Return whether the next dragon is waiting to spawn for the first time, respawning or up.

    Args:
        game_time_seconds: The game's clock.
        spawns_at_seconds: When the next dragon spawns.
        has_any_kill: Whether any dragon has died yet.

    Returns:
        The dragon's status.
    """
    if game_time_seconds >= spawns_at_seconds:
        return "alive"
    return "respawning" if has_any_kill else "not_spawned"


@dataclass(frozen=True)
class ObjectiveRule:
    """When an epic monster other than the dragons spawns, respawns and leaves, in game seconds."""

    objective: Literal["baron", "rift_herald", "voidgrubs"]
    first_spawn_seconds: float
    # None: it does not come back once taken.
    respawn_seconds: float | None
    # When it leaves the map if nobody has taken it; None: it stays.
    leaves_at_seconds: float | None
    # The feed's event for its death; None while that event has not been seen in a recording.
    kill_event_name: str | None
    is_verified: bool
    source: str
    # How many of that event the monster's death is: one for each Voidgrub of the camp.
    kills_to_take: int = 1


# The 2026 season's rules. Each leaves 15 seconds before the next monster takes its pit, as in
# past seasons; a community guide of patch 26.15 gives the same 14:45 and 19:45.
OBJECTIVE_RULES: Final = (
    ObjectiveRule(
        objective="voidgrubs",
        first_spawn_seconds=480.0,
        respawn_seconds=None,
        leaves_at_seconds=885.0,
        kill_event_name=VOIDGRUB_KILL_EVENT,
        is_verified=True,
        source="8:00, confirmed by the owner on 2026-10-08; they leave at 14:45",
        kills_to_take=VOIDGRUB_COUNT,
    ),
    ObjectiveRule(
        objective="rift_herald",
        first_spawn_seconds=900.0,
        respawn_seconds=None,
        leaves_at_seconds=1185.0,
        kill_event_name=HERALD_KILL_EVENT,
        is_verified=True,
        source="15:00, confirmed by the owner on 2026-10-08; she leaves at 19:45",
    ),
    ObjectiveRule(
        objective="baron",
        first_spawn_seconds=1200.0,
        respawn_seconds=360.0,
        leaves_at_seconds=None,
        kill_event_name=BARON_KILL_EVENT,
        is_verified=True,
        source="20:00, confirmed by the owner on 2026-10-08; respawn the long-standing 6:00",
    ),
)


def objective_timers(
    snapshot: GameSnapshot, rules: tuple[ObjectiveRule, ...] = OBJECTIVE_RULES
) -> list[ObjectiveTimer]:
    """Return the timer of each epic monster other than the dragons, as of a snapshot.

    Args:
        snapshot: The game's state.
        rules: The spawn rules.

    Returns:
        One timer per rule, in the rules' order.
    """
    return [_objective_timer(snapshot, rule) for rule in rules]


def buff_timers(snapshot: GameSnapshot) -> list[BuffTimer]:
    """Return the Baron and Elder buffs still running, with the side that holds each.

    The buff goes to the team of the player who took the monster; a monster taken by nobody on the
    scoreboard gives no buff shown here.

    Args:
        snapshot: The game's state.

    Returns:
        The buffs still running, oldest first.
    """
    game_time_seconds = snapshot.game_data.game_time_seconds
    ally_team = snapshot.ally_team()
    candidate_buffs = [
        (buff_name, event, event.event_time_seconds + duration_seconds)
        for event in snapshot.event_list.events
        for buff_name, duration_seconds in _buff_given_by(event)
    ]
    return [
        BuffTimer(
            buff=buff_name,
            holder="ally" if holder_team == ally_team else "enemy",
            ends_at_game_time_seconds=ends_at_seconds,
        )
        for buff_name, event, ends_at_seconds in candidate_buffs
        if ends_at_seconds > game_time_seconds
        and (holder_team := snapshot.team_of(event.killer_name)) is not None
    ]


def fell_by_itself(snapshot: GameSnapshot, structure_kill: GameEvent) -> bool:
    """Return whether a turret or inhibitor fell by itself, as Swiftplay's do late in a game.

    Such a fall is not something a team did or can answer: it starts no respawn timer and opens
    no inhibitor to call out. Read in Swiftplay only, the one mode whose recordings show it; a
    minion's kill, which every mode has, is an ordinary one.

    Args:
        snapshot: The game's state.
        structure_kill: A `TurretKilled` or `InhibKilled` event of its feed.

    Returns:
        Whether the feed names a turret or "Unknown" as the killer, in a Swiftplay.
    """
    killer_name = structure_kill.killer_name or ""
    return snapshot.game_data.is_swiftplay and (
        killer_name == SELF_FALLEN_INHIBITOR_KILLER
        or killer_name.startswith(SELF_FALLEN_TURRET_KILLER_PREFIX)
    )


def inhibitor_timers(snapshot: GameSnapshot) -> list[InhibitorTimer]:
    """Return the inhibitors that are down, with when each comes back.

    An inhibitor is back when its respawn time passes or the feed says it respawned, whichever
    comes first. A name this module does not recognize is left out, and so is an inhibitor that
    fell by itself (`fell_by_itself`), which no rule known here brings back.

    The respawn time is the Rift's 5:00 there and ARAM's 4:10 on the Howling Abyss, both
    confirmed; on any other map the Rift's stands in, unconfirmed. The feed's announcement that
    an inhibitor respawns soon confirms that time, or corrects it (`_announced_respawn_seconds`).

    Args:
        snapshot: The game's state.

    Returns:
        The inhibitors down, in the order they fell.
    """
    game_time_seconds = snapshot.game_data.game_time_seconds
    is_aram = snapshot.game_data.map_number == HOWLING_ABYSS_MAP_NUMBER
    respawn_seconds = (
        HOWLING_ABYSS_INHIBITOR_RESPAWN_SECONDS if is_aram else INHIBITOR_RESPAWN_SECONDS
    )
    is_rule_verified = is_aram or snapshot.game_data.is_summoners_rift
    ally_team = snapshot.ally_team()
    last_kill_by_name = {
        event.inhibitor_killed_name: event
        for event in snapshot.event_list.events
        if event.event_name == INHIBITOR_KILLED_EVENT and event.inhibitor_killed_name
    }
    timers: list[InhibitorTimer] = []
    for inhibitor_name, kill_event in last_kill_by_name.items():
        inhibitor = read_inhibitor_name(inhibitor_name)
        ruled_respawn_seconds = kill_event.event_time_seconds + respawn_seconds
        announced_respawn_seconds = _announced_respawn_seconds(snapshot, kill_event)
        is_rule_confirmed = (
            announced_respawn_seconds is not None
            and abs(announced_respawn_seconds - ruled_respawn_seconds)
            <= CONFIRMING_ANNOUNCEMENT_SECONDS
        )
        corrected_respawn_seconds = None if is_rule_confirmed else announced_respawn_seconds
        respawns_at_seconds = (
            ruled_respawn_seconds
            if corrected_respawn_seconds is None
            else corrected_respawn_seconds
        )
        has_respawned = any(
            event.event_name == INHIBITOR_RESPAWNED_EVENT
            and event.inhibitor_respawned_name == inhibitor_name
            and event.event_time_seconds >= kill_event.event_time_seconds
            for event in snapshot.event_list.events
        )
        if (
            inhibitor is None
            or has_respawned
            or game_time_seconds >= respawns_at_seconds
            or fell_by_itself(snapshot, kill_event)
        ):
            continue
        timers.append(
            InhibitorTimer(
                side="ally" if inhibitor.team == ally_team else "enemy",
                lane=inhibitor.lane,
                respawns_at_game_time_seconds=respawns_at_seconds,
                # How long before the respawn the announcement comes was seen on the Howling
                # Abyss only, so a time corrected by it elsewhere is provisional.
                is_rule_verified=is_rule_confirmed
                or (is_rule_verified and (is_aram or corrected_respawn_seconds is None)),
            )
        )
    return timers


def _announced_respawn_seconds(snapshot: GameSnapshot, inhibitor_kill: GameEvent) -> float | None:
    """Return when the feed's announcement says a fallen inhibitor is back.

    Args:
        snapshot: The game's state.
        inhibitor_kill: The `InhibKilled` event of its latest fall.

    Returns:
        The game time, from the latest "respawning soon" of that inhibitor since that fall; None
        without one.
    """
    announced_at_seconds = [
        event.event_time_seconds
        for event in snapshot.event_list.events
        if event.event_name == INHIBITOR_RESPAWNING_SOON_EVENT
        and event.inhibitor_respawning_soon_name == inhibitor_kill.inhibitor_killed_name
        and event.event_time_seconds >= inhibitor_kill.event_time_seconds
    ]
    if not announced_at_seconds:
        return None
    return announced_at_seconds[-1] + INHIBITOR_ANNOUNCED_BEFORE_RESPAWN_SECONDS


def _objective_timer(snapshot: GameSnapshot, rule: ObjectiveRule) -> ObjectiveTimer:
    """Return one epic monster's timer.

    A monster that takes several kills (the Voidgrubs' camp of three) stays up until the last of
    them is killed, and is gone from then on.

    Args:
        snapshot: The game's state.
        rule: The monster's spawn rule.

    Returns:
        The timer.
    """
    game_time_seconds = snapshot.game_data.game_time_seconds
    kill_events = [
        event
        for event in snapshot.event_list.events
        if rule.kill_event_name is not None and event.event_name == rule.kill_event_name
    ]
    kills = kill_events if len(kill_events) >= rule.kills_to_take else []
    has_left = rule.leaves_at_seconds is not None and game_time_seconds >= rule.leaves_at_seconds
    if has_left or (kills and rule.respawn_seconds is None):
        return ObjectiveTimer(
            objective=rule.objective,
            status="gone",
            spawns_at_game_time_seconds=None,
            is_rule_verified=rule.is_verified,
        )
    spawns_at_seconds = (
        max(event.event_time_seconds for event in kills) + rule.respawn_seconds
        if kills and rule.respawn_seconds is not None
        else rule.first_spawn_seconds
    )
    return ObjectiveTimer(
        objective=rule.objective,
        status=_status(game_time_seconds, spawns_at_seconds, has_any_kill=bool(kills)),
        spawns_at_game_time_seconds=spawns_at_seconds,
        is_rule_verified=rule.is_verified,
    )


def _buff_given_by(event: GameEvent) -> list[tuple[Literal["baron", "elder"], float]]:
    """Return the buff a feed event gives, with how long it lasts; empty for any other event.

    Args:
        event: One event of the feed.

    Returns:
        The buff and its duration in seconds, or nothing.
    """
    if event.event_name == BARON_KILL_EVENT:
        return [("baron", BARON_BUFF_SECONDS)]
    if event.event_name == DRAGON_KILL_EVENT and event.dragon_type == ELDER_DRAGON_TYPE:
        return [("elder", ELDER_BUFF_SECONDS)]
    return []
