"""Your team's big leads over one game of ARAM: what each took, and when you stayed too long.

For the post-game window and the trends, read from the same answers as your deaths (`deaths.py`) and
by the rules of the overlay's box (`overlay/web/src/big_lead.ts`): a lead opens where the box would
name a building to a player alive. That is with three more of your team than of theirs alive and ten
seconds or more until the next of theirs is back, or where there is "Time for" it. Its time is up
five seconds before both teams are even by the respawns known then.

You stayed too long when the box said that the time was up while you were alive, which it says only
after a lead of the first kind, they then came back, and within twenty seconds you were dead and
your team had lost more players than it killed, with no building of theirs fallen for it. Where you
stood nobody can tell, for no answer of the game says it, so a death that had another reason counts
too. By this rule it happened 32 times in the owner's 76 games of ARAM: Mayhem in Riot's match
history, in 27 of them.

On the Howling Abyss only, whose buildings fall in one order.
"""

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from leagueasymode.game_state import EventList, GameSnapshot
from leagueasymode.inference.deaths import DeathFollower, Downtime
from leagueasymode.inference.gold import OTHER_TEAM, TURRET_KILLED_EVENT, PlayerKey, player_key
from leagueasymode.inference.howling_abyss import (
    GAME_START_EVENT,
    NextBuilding,
    howling_abyss_bases,
)
from leagueasymode.inference.objectives import INHIBITOR_KILLED_EVENT, inhibitor_timers
from leagueasymode.inference.structure_names import (
    TurretTier,
    read_inhibitor_name,
    read_turret_name,
)
from leagueasymode.overlay_state import HowlingAbyssBase

# The feed's last entry, as the nexus falls or a team gives up.
GAME_END_EVENT: Final = "GameEnd"

# The box's own numbers, in `big_lead.ts` and `off_rift.ts`; what each is from is said there.
BIG_LEAD: Final = 3
NEXT_BACK_SECONDS: Final = 10.0
PUSHING_COUNT: Final = 2
TIMES_UP_BEFORE_EVEN_SECONDS: Final = 5.0
DEFENDER_COUNT: Final = 3
SECONDS_NEEDED: Final[dict[NextBuilding, float]] = {
    "outer_turret": 20.0,
    "inhibitor_turret": 20.0,
    "inhibitor": 5.0,
    "nexus_turret": 15.0,
    "nexus": 5.0,
}
# A building that falls this soon after the time was up is still the lead's, and the time past it
# was worth it. Of those that fell in the 30 seconds after, in the 76 games, nine in ten did.
STILL_THE_LEADS_SECONDS: Final = 15.0
# How long after the time was up your team's deaths count as the price of staying. They came back
# five seconds into it, so these are deaths to a team that was whole again for fifteen.
PRICE_SECONDS: Final = 20.0

BUILDING_BY_TIER: Final[dict[TurretTier, NextBuilding]] = {
    "outer": "outer_turret",
    "inner": "inhibitor_turret",
    "nexus": "nexus_turret",
}


@dataclass(frozen=True)
class FallenBuilding:
    """A building of one side that fell, and when."""

    building: NextBuilding
    fell_at_seconds: float


@dataclass(frozen=True)
class Overstay:
    """What it cost to stay until they were back."""

    # When the time was up, five seconds before both teams were even, and who was alive then.
    began_at_seconds: float
    ally_count: int
    enemy_count: int
    # How many of your team died within twenty seconds, you among them, and when the last one did.
    dead_count: int
    last_death_at_seconds: float
    # What your team lost before you were back, oldest first.
    buildings_lost: tuple[NextBuilding, ...]
    # Whether the game ended before you were.
    is_until_the_end: bool


@dataclass(frozen=True)
class BigLead:
    """One big lead of your team."""

    opened_at_seconds: float
    # Who was alive as it opened, you among yours unless you were dead.
    ally_count: int
    enemy_count: int
    # What your team took with it, oldest first.
    buildings: tuple[FallenBuilding, ...]
    # None when you did not stay too long after it.
    overstay: Overstay | None
    # Whether the game ended in it, or so soon after that its end is the lead's too.
    is_until_the_end: bool


@dataclass(frozen=True)
class _Stretch:
    """A time in which nobody died or came back and their base stood as it did, as of its start."""

    start_seconds: float
    end_seconds: float
    ally_count: int
    enemy_count: int
    is_you_alive: bool
    # When each of theirs who was dead is back, the next one first.
    enemies_back_seconds: tuple[float, ...]
    # When your team is no longer ahead; None when it still is with everyone back.
    even_at_seconds: float | None
    # What your team can hit next, and until when: the nexus and its turrets stand open only while
    # the inhibitor is down. None for no end.
    next_building: NextBuilding
    closes_at_seconds: float | None

    @property
    def is_building_named(self) -> bool:
        """Whether the box would name a building for a big lead, were you alive.

        Returns:
            True three or more ahead, with time left and a second player to push with.
        """
        return (
            self.ally_count - self.enemy_count >= BIG_LEAD
            and self.ally_count >= PUSHING_COUNT
            and bool(self.enemies_back_seconds)
            and self.enemies_back_seconds[0] - self.start_seconds >= NEXT_BACK_SECONDS
        )

    @property
    def is_time_for_a_building(self) -> bool:
        """Whether the box would say "Time for" the next building, were you alive.

        Returns:
            True when it can fall before three of them are back, or before it can be hit no more:
            the inhibitor from three ahead, any other building only with all of them dead.
        """
        is_open_to_you = self.enemy_count == 0 or (
            self.next_building == "inhibitor" and self.ally_count - self.enemy_count >= BIG_LEAD
        )
        if (
            not is_open_to_you
            or self.ally_count < PUSHING_COUNT
            or len(self.enemies_back_seconds) < DEFENDER_COUNT
            or self.times_up_seconds == self.start_seconds
        ):
            return False
        third_back_seconds = self.enemies_back_seconds[DEFENDER_COUNT - 1]
        until_seconds = min(third_back_seconds, self.closes_at_seconds or third_back_seconds)
        return until_seconds - self.start_seconds >= SECONDS_NEEDED[self.next_building]

    @property
    def times_up_seconds(self) -> float | None:
        """When the time of a lead is up, if that is within this stretch.

        Returns:
            Five seconds before both teams are even, or the stretch's start when that is past.
        """
        if self.even_at_seconds is None:
            return None
        times_up_seconds = max(
            self.start_seconds, self.even_at_seconds - TIMES_UP_BEFORE_EVEN_SECONDS
        )
        return times_up_seconds if times_up_seconds < self.end_seconds else None

    @property
    def lead_over_seconds(self) -> float | None:
        """When an open lead is over, if that is within this stretch.

        While you are dead the box says nothing of its time, and keeps the lead for when you are
        back. Against a smaller team, as in a custom game, it is over once they are all back.

        Returns:
            When its time is up; while you are dead, the start of a stretch in which your team is
            not ahead; and of any in which none of theirs is down.
        """
        if not self.enemies_back_seconds:
            return self.start_seconds
        if self.is_you_alive:
            return self.times_up_seconds
        return self.start_seconds if self.ally_count <= self.enemy_count else None


def big_leads(follower: DeathFollower) -> list[BigLead] | None:
    """Return your team's big leads, oldest first.

    Args:
        follower: What was followed of the game's deaths.

    Returns:
        The leads; None for a game that has none to tell: on any other map, when spectating, and
        when a death or a building's fall may have been missed.
    """
    last_snapshot = follower.last_snapshot()
    downtimes_by_player = follower.every_downtime()
    if (
        last_snapshot is None
        or downtimes_by_player is None
        or not howling_abyss_bases(last_snapshot)
    ):
        return None
    snapshot = _snapshot_at(last_snapshot, game_end_seconds_of(last_snapshot))
    your_key = next(
        (player_key(player) for player in snapshot.players if snapshot.is_active_player(player)),
        None,
    )
    if your_key is None:
        return None
    stretches_by_lead = _stretches_by_lead(_stretches(downtimes_by_player, your_key, snapshot))
    openings_seconds = [stretches[0].start_seconds for stretches in stretches_by_lead]
    return [
        _big_lead(stretches, next_opened_seconds, snapshot, downtimes_by_player, your_key)
        for stretches, next_opened_seconds in itertools.zip_longest(
            stretches_by_lead, openings_seconds[1:]
        )
    ]


def game_end_seconds_of(snapshot: GameSnapshot) -> float:
    """Return when the game was over.

    Its clock runs on over the victory screen, up to eight seconds in the recorded games.

    Args:
        snapshot: The game's last answer, whose feed holds the whole game.

    Returns:
        When the feed says that it ended; the answer's own time where it does not.
    """
    return next(
        (
            event.event_time_seconds
            for event in reversed(snapshot.event_list.events)
            if event.event_name == GAME_END_EVENT
        ),
        snapshot.game_data.game_time_seconds,
    )


def _stretches(
    downtimes_by_player: Mapping[PlayerKey, Sequence[Downtime]],
    your_key: PlayerKey,
    snapshot: GameSnapshot,
) -> list[_Stretch]:
    """Return the game cut where someone died or came back and where their base changed.

    Args:
        downtimes_by_player: When each player was down.
        your_key: The player on this machine.
        snapshot: The game's last answer, whose feed holds the whole game.

    Returns:
        The stretches, oldest first.
    """
    game_end_seconds = snapshot.game_data.game_time_seconds
    falls_seconds = [
        fallen.fell_at_seconds for fallen in _fallen_buildings(snapshot, OTHER_TEAM[your_key[0]])
    ]
    inhibitor_returns_seconds = [
        closes_at_seconds
        for fell_at_seconds in falls_seconds
        if (closes_at_seconds := _inhibitor_back_seconds(_snapshot_at(snapshot, fell_at_seconds)))
        is not None
    ]
    changes = sorted(
        {
            0.0,
            game_end_seconds,
            *(
                change
                for change in itertools.chain(
                    falls_seconds,
                    inhibitor_returns_seconds,
                    *(
                        (downtime.died_at_seconds, downtime.back_at_seconds)
                        for downtimes in downtimes_by_player.values()
                        for downtime in downtimes
                    ),
                )
                if 0.0 < change < game_end_seconds
            ),
        }
    )
    return [
        _stretch(downtimes_by_player, your_key, _snapshot_at(snapshot, start_seconds), end_seconds)
        for start_seconds, end_seconds in itertools.pairwise(changes)
    ]


def _stretch(
    downtimes_by_player: Mapping[PlayerKey, Sequence[Downtime]],
    your_key: PlayerKey,
    snapshot: GameSnapshot,
    end_seconds: float,
) -> _Stretch:
    """Return who was alive from one change on, and what the respawns said of the time ahead.

    Args:
        downtimes_by_player: When each player was down.
        your_key: The player on this machine.
        snapshot: The game as the stretch began.
        end_seconds: When the next change came.

    Returns:
        The stretch.
    """
    start_seconds = snapshot.game_data.game_time_seconds
    your_team = your_key[0]
    back_at_by_player = {
        key: downtime.back_at_seconds
        for key, downtimes in downtimes_by_player.items()
        for downtime in downtimes
        if downtime.died_at_seconds <= start_seconds < downtime.back_at_seconds
    }

    def counts_at(seconds: float) -> tuple[int, int]:
        """Count who is alive at a time by the respawns known at the stretch's start.

        Args:
            seconds: The time.

        Returns:
            Your side and theirs.
        """
        alive_teams = [
            key[0] for key in downtimes_by_player if back_at_by_player.get(key, 0.0) <= seconds
        ]
        return alive_teams.count(your_team), alive_teams.count(OTHER_TEAM[your_team])

    ally_count, enemy_count = counts_at(start_seconds)
    return _Stretch(
        start_seconds=start_seconds,
        end_seconds=end_seconds,
        ally_count=ally_count,
        enemy_count=enemy_count,
        is_you_alive=your_key not in back_at_by_player,
        enemies_back_seconds=tuple(
            sorted(back_at for key, back_at in back_at_by_player.items() if key[0] != your_team)
        ),
        even_at_seconds=next(
            (
                seconds
                for seconds in sorted({start_seconds, *back_at_by_player.values()})
                if (counts := counts_at(seconds))[0] <= counts[1]
            ),
            None,
        ),
        next_building=_their_base(snapshot).next_building,
        closes_at_seconds=_inhibitor_back_seconds(snapshot),
    )


def _stretches_by_lead(stretches: Sequence[_Stretch]) -> list[list[_Stretch]]:
    """Return the stretches of each big lead, from the one it opens in to the one it is over in.

    Args:
        stretches: The game's.

    Returns:
        The stretches of each lead, oldest first; the last lead's go on to the game's end when it
        was not over by then.
    """
    leads: list[list[_Stretch]] = []
    is_open = False
    for stretch in stretches:
        if is_open:
            leads[-1].append(stretch)
        elif stretch.is_building_named or stretch.is_time_for_a_building:
            leads.append([stretch])
            is_open = True
        is_open = is_open and stretch.lead_over_seconds is None
    return leads


def _big_lead(
    stretches: Sequence[_Stretch],
    next_opened_seconds: float | None,
    snapshot: GameSnapshot,
    downtimes_by_player: Mapping[PlayerKey, Sequence[Downtime]],
    your_key: PlayerKey,
) -> BigLead:
    """Return one lead with what it took, and what staying too long after it cost.

    Args:
        stretches: The lead's.
        next_opened_seconds: When the next lead opened; None for the last.
        snapshot: The game's last answer, whose feed holds the whole game.
        downtimes_by_player: When each player was down.
        your_key: The player on this machine.

    Returns:
        The lead.
    """
    game_end_seconds = snapshot.game_data.game_time_seconds
    opening, last = stretches[0], stretches[-1]
    lead_over_seconds = last.lead_over_seconds
    over_seconds = (
        game_end_seconds
        if lead_over_seconds is None
        else lead_over_seconds + STILL_THE_LEADS_SECONDS
    )
    belongs_until_seconds = min(over_seconds, next_opened_seconds or over_seconds)
    return BigLead(
        opened_at_seconds=opening.start_seconds,
        ally_count=opening.ally_count,
        enemy_count=opening.enemy_count,
        buildings=tuple(
            fallen
            for fallen in _fallen_buildings(snapshot, OTHER_TEAM[your_key[0]])
            if opening.start_seconds < fallen.fell_at_seconds <= belongs_until_seconds
        ),
        overstay=(
            _overstay(last, lead_over_seconds, snapshot, downtimes_by_player, your_key)
            # The box says that the time is up only after a lead it named a building to you for.
            if lead_over_seconds is not None
            and any(stretch.is_building_named and stretch.is_you_alive for stretch in stretches)
            else None
        ),
        is_until_the_end=next_opened_seconds is None and game_end_seconds <= over_seconds,
    )


def _overstay(
    stretch: _Stretch,
    times_up_seconds: float,
    snapshot: GameSnapshot,
    downtimes_by_player: Mapping[PlayerKey, Sequence[Downtime]],
    your_key: PlayerKey,
) -> Overstay | None:
    """Return what staying cost after a lead's time was up.

    Args:
        stretch: The one in which it was up.
        times_up_seconds: When.
        snapshot: The game's last answer.
        downtimes_by_player: When each player was down.
        your_key: The player on this machine.

    Returns:
        The price; None when you did not stay too long, as the module has it.
    """
    your_team = your_key[0]
    deaths_after = [
        (key, downtime)
        for key, downtimes in downtimes_by_player.items()
        for downtime in downtimes
        if times_up_seconds < downtime.died_at_seconds <= times_up_seconds + PRICE_SECONDS
    ]
    your_death = next((downtime for key, downtime in deaths_after if key == your_key), None)
    ally_deaths = [(key, downtime) for key, downtime in deaths_after if key[0] == your_team]
    has_taken_one = any(
        times_up_seconds < fallen.fell_at_seconds <= times_up_seconds + STILL_THE_LEADS_SECONDS
        for fallen in _fallen_buildings(snapshot, OTHER_TEAM[your_team])
    )
    # Even at once, it was your own deaths that ended the lead, and nobody came back.
    were_they_coming_back = (
        stretch.even_at_seconds is not None and stretch.even_at_seconds > times_up_seconds
    )
    if (
        your_death is None
        or not stretch.is_you_alive
        or not were_they_coming_back
        or len(ally_deaths) <= len(deaths_after) - len(ally_deaths)
        or has_taken_one
        or _is_at_their_last(snapshot, times_up_seconds)
    ):
        return None
    return Overstay(
        began_at_seconds=times_up_seconds,
        ally_count=stretch.ally_count,
        enemy_count=stretch.enemy_count,
        dead_count=len({key for key, _downtime in ally_deaths}),
        last_death_at_seconds=max(downtime.died_at_seconds for _key, downtime in ally_deaths),
        buildings_lost=tuple(
            fallen.building
            for fallen in _fallen_buildings(snapshot, your_team)
            if times_up_seconds < fallen.fell_at_seconds <= your_death.back_at_seconds
        ),
        is_until_the_end=snapshot.game_data.game_time_seconds < your_death.back_at_seconds,
    )


def _fallen_buildings(snapshot: GameSnapshot, team: str) -> list[FallenBuilding]:
    """Return the buildings of one team that the feed says fell.

    Args:
        snapshot: The game's last answer, whose feed holds the whole game.
        team: Whose buildings.

    Returns:
        The turrets and the inhibitors, oldest first; the nexus is in no feed.
    """
    events = snapshot.event_list.events
    # By name, for a turret the feed announces twice has fallen once.
    first_fall_by_turret = {
        event.turret_killed_name: FallenBuilding(
            BUILDING_BY_TIER[turret.tier], event.event_time_seconds
        )
        for event in reversed(events)
        if event.event_name == TURRET_KILLED_EVENT
        and (turret := read_turret_name(event.turret_killed_name)) is not None
        and turret.team == team
        and turret.tier in BUILDING_BY_TIER
    }
    inhibitor_falls = [
        FallenBuilding("inhibitor", event.event_time_seconds)
        for event in events
        if event.event_name == INHIBITOR_KILLED_EVENT
        and (inhibitor := read_inhibitor_name(event.inhibitor_killed_name)) is not None
        and inhibitor.team == team
    ]
    return sorted(
        [*first_fall_by_turret.values(), *inhibitor_falls],
        key=lambda fallen: fallen.fell_at_seconds,
    )


def _is_at_their_last(snapshot: GameSnapshot, game_time_seconds: float) -> bool:
    """Return whether only the nexus, or one turret before it, was left to take.

    The box does not say that the time is up there, where staying won games.

    Args:
        snapshot: The game's last answer.
        game_time_seconds: The moment.

    Returns:
        True at the last nexus turret and at the nexus.
    """
    base = _their_base(_snapshot_at(snapshot, game_time_seconds))
    return base.next_building == "nexus" or (
        base.next_building == "nexus_turret" and base.nexus_turrets_standing <= 1
    )


def _their_base(snapshot: GameSnapshot) -> HowlingAbyssBase:
    """Return what stood of the enemy's base.

    Args:
        snapshot: The game at a moment, of a game whose bases are known.

    Returns:
        The base.
    """
    return next(base for base in howling_abyss_bases(snapshot) if base.side == "enemy")


def _inhibitor_back_seconds(snapshot: GameSnapshot) -> float | None:
    """Return when the enemy's inhibitor is back.

    Args:
        snapshot: The game at a moment.

    Returns:
        The game time; None while it stands.
    """
    return next(
        (
            timer.respawns_at_game_time_seconds
            for timer in inhibitor_timers(snapshot)
            if timer.side == "enemy"
        ),
        None,
    )


def _snapshot_at(snapshot: GameSnapshot, game_time_seconds: float) -> GameSnapshot:
    """Return the game as its feed had it at a moment.

    Args:
        snapshot: The game's last answer, whose feed holds the whole game.
        game_time_seconds: The moment.

    Returns:
        That answer with the moment's time and the events until then, and the feed's start, which
        comes a moment into the game and without which nothing says what stands.
    """
    earlier_events = [
        event
        for event in snapshot.event_list.events
        if event.event_time_seconds <= game_time_seconds or event.event_name == GAME_START_EVENT
    ]
    return snapshot.model_copy(
        update={
            "game_data": snapshot.game_data.model_copy(
                update={"game_time_seconds": game_time_seconds}
            ),
            "event_list": EventList(Events=earlier_events),
        }
    )
