"""Your deaths, followed over a game: how long each lasted, and how many were alive on each side.

An exact read of the game's own answers, for the post-game window and the trends. A player is down
from the kill in the feed until their respawn timer is out. The timer decides, not `isDead`:
Karthus casts on for seven seconds after he dies and Sion walks on, and League calls them alive
meanwhile, though the kill is in the feed and the timer runs.

You died outnumbered when, just before your death, fewer were alive on your side, you among them,
than on the other. For how long goes back to when your side became the smaller one, or to your
return when it was already: you came back to it.

Off Summoner's Rift only, where everyone is in one fight. On the Rift "3 v 4" says little of a
death in a side lane. In Arena the two lists are not two teams.
"""

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from leagueasymode.game_state import GameSnapshot, ScoreboardPlayer
from leagueasymode.inference.gold import (
    CHAMPION_KILL_EVENT,
    OTHER_TEAM,
    PlayerKey,
    player_key,
)

LARGEST_TEAM: Final = 5
# A kill in the feed this much before the last answer that had the victim alive is still theirs:
# the feed and the scoreboard of one answer can be a moment apart.
FEED_SLACK_SECONDS: Final = 1.0


@dataclass(frozen=True)
class FollowedDeath:
    """One of your deaths."""

    died_at_seconds: float
    # When you were back, or when the game ended if it ended first.
    back_at_seconds: float
    # How many were alive on each side just before it, you among yours.
    ally_count: int
    enemy_count: int
    # How long your side had been the smaller one; None when it was not.
    outnumbered_seconds: float | None = None
    # Whether it was so already when you came back from the death before.
    has_come_back_to_it: bool = False

    @property
    def is_outnumbered(self) -> bool:
        """Whether your side was the smaller one.

        Returns:
            True when more of them than of you were alive.
        """
        return self.ally_count < self.enemy_count


@dataclass(frozen=True)
class Downtime:
    """When a player was down: from their death until their respawn timer was out."""

    died_at_seconds: float
    back_at_seconds: float


class DeathFollower:
    """Follows who is down over a game's answers."""

    def __init__(self) -> None:
        """Start with nobody down."""
        self._downtimes: Final[dict[PlayerKey, list[Downtime]]] = {}
        # When each player not down now was last seen alive.
        self._alive_at_seconds: Final[dict[PlayerKey, float]] = {}
        self._last_snapshot: GameSnapshot | None = None

    def update(self, snapshot: GameSnapshot) -> None:
        """Follow one answer.

        Args:
            snapshot: The game's answer, later than the one before; one that names nobody, as on
                the loading screen, is passed over.
        """
        if not snapshot.players:
            return
        self._last_snapshot = snapshot
        game_time_seconds = snapshot.game_data.game_time_seconds
        for player in snapshot.players:
            key = player_key(player)
            downtimes = self._downtimes.setdefault(key, [])
            is_followed_down = key not in self._alive_at_seconds and bool(downtimes)
            if _is_down(player):
                back_at_seconds = game_time_seconds + player.respawn_timer_seconds
                if is_followed_down:
                    downtimes[-1] = Downtime(downtimes[-1].died_at_seconds, back_at_seconds)
                else:
                    alive_at_seconds = self._alive_at_seconds.pop(key, 0.0)
                    died_at_seconds = _died_at_seconds(snapshot, player, alive_at_seconds)
                    downtimes.append(Downtime(died_at_seconds, back_at_seconds))
            else:
                if is_followed_down:
                    # Back when the timer said, a moment ago; a revive is sooner than that.
                    last = downtimes[-1]
                    downtimes[-1] = Downtime(
                        last.died_at_seconds, min(last.back_at_seconds, game_time_seconds)
                    )
                self._alive_at_seconds[key] = game_time_seconds

    def last_snapshot(self) -> GameSnapshot | None:
        """Return the last answer followed.

        Returns:
            The answer; None before one that names the players.
        """
        return self._last_snapshot

    def every_downtime(self) -> dict[PlayerKey, list[Downtime]] | None:
        """Return when each player was down, oldest first.

        Returns:
            Each player's times; None where they are not told, as `your_deaths` has it, and when
            the scoreboard counts another number of anyone's deaths than were followed.
        """
        snapshot = self._last_snapshot
        if snapshot is None or not _is_told(snapshot):
            return None
        is_every_death_followed = all(
            len(self._downtimes[player_key(player)]) == player.scores.deaths
            for player in snapshot.players
        )
        if not is_every_death_followed:
            return None
        return {key: list(downtimes) for key, downtimes in self._downtimes.items()}

    def your_deaths(self) -> list[FollowedDeath] | None:
        """Return the deaths of the player on this machine, oldest first.

        Returns:
            The deaths; None for a game that has none to tell (on Summoner's Rift, in Arena, when
            spectating), and for one in which the scoreboard counts another number of them than
            were followed, as when the app was started late.
        """
        snapshot = self._last_snapshot
        if snapshot is None or not _is_told(snapshot):
            return None
        your_player = next(
            (player for player in snapshot.players if snapshot.is_active_player(player)), None
        )
        if your_player is None:
            return None
        your_key = player_key(your_player)
        your_downtimes = self._downtimes[your_key]
        if len(your_downtimes) != your_player.scores.deaths:
            return None
        others = {key: times for key, times in self._downtimes.items() if key != your_key}
        end_seconds = snapshot.game_data.game_time_seconds
        returned_at_seconds = [0.0, *(downtime.back_at_seconds for downtime in your_downtimes)]
        return [
            _followed_death(downtime, returned_at, your_player.team, others, end_seconds)
            for downtime, returned_at in zip(your_downtimes, returned_at_seconds, strict=False)
        ]


def _is_down(player: ScoreboardPlayer) -> bool:
    """Return whether a player has died and is not back, whatever their champion still does.

    Args:
        player: Their line of the scoreboard.

    Returns:
        True while League says they are dead or their respawn timer runs.
    """
    return player.is_dead or player.respawn_timer_seconds > 0


def _is_told(snapshot: GameSnapshot) -> bool:
    """Return whether a game's deaths are told: one fight of two teams, off the Rift.

    Args:
        snapshot: The game's last answer.

    Returns:
        False on Summoner's Rift and in Arena.
    """
    team_sizes = [
        sum(1 for player in snapshot.players if player.team == team) for team in OTHER_TEAM
    ]
    return not snapshot.game_data.is_summoners_rift and max(team_sizes) <= LARGEST_TEAM


def _died_at_seconds(
    snapshot: GameSnapshot, player: ScoreboardPlayer, alive_at_seconds: float
) -> float:
    """Return when a player who is down died.

    Args:
        snapshot: The first answer that has them down.
        player: The player.
        alive_at_seconds: When they were last seen alive.

    Returns:
        The time of their kill in the feed, or of the answer when the feed has none.
    """
    game_time_seconds = snapshot.game_data.game_time_seconds
    return max(
        (
            event.event_time_seconds
            for event in snapshot.event_list.events
            if event.event_name == CHAMPION_KILL_EVENT
            and player.is_named(event.victim_name or "")
            and alive_at_seconds - FEED_SLACK_SECONDS
            <= event.event_time_seconds
            <= game_time_seconds
        ),
        default=game_time_seconds,
    )


def _followed_death(
    downtime: Downtime,
    returned_at_seconds: float,
    your_team: str,
    others: Mapping[PlayerKey, Sequence[Downtime]],
    end_seconds: float,
) -> FollowedDeath:
    """Return one of your deaths, with who was alive and since when.

    Args:
        downtime: When you were down.
        returned_at_seconds: When you were back from the death before; 0 for the first.
        your_team: Your team.
        others: When each other player was down.
        end_seconds: When the game ended.

    Returns:
        The death.
    """
    died_at_seconds = downtime.died_at_seconds
    # Between two of these times nobody dies and nobody comes back.
    changes = sorted(
        {
            returned_at_seconds,
            died_at_seconds,
            *(
                change
                for downtimes in others.values()
                for other in downtimes
                for change in (other.died_at_seconds, other.back_at_seconds)
                if returned_at_seconds < change < died_at_seconds
            ),
        }
    )
    counts = [
        (earlier, *_alive_counts(your_team, others, (earlier + later) / 2))
        for earlier, later in itertools.pairwise(changes)
    ]
    _, ally_count, enemy_count = counts[-1] if counts else (0.0, 1, 0)
    smaller_since = list(itertools.takewhile(lambda count: count[1] < count[2], reversed(counts)))
    since_seconds = smaller_since[-1][0] if smaller_since else died_at_seconds
    return FollowedDeath(
        died_at_seconds=died_at_seconds,
        back_at_seconds=min(downtime.back_at_seconds, end_seconds),
        ally_count=ally_count,
        enemy_count=enemy_count,
        outnumbered_seconds=died_at_seconds - since_seconds if smaller_since else None,
        has_come_back_to_it=(
            bool(smaller_since) and returned_at_seconds > 0 and since_seconds == returned_at_seconds
        ),
    )


def _alive_counts(
    your_team: str, others: Mapping[PlayerKey, Sequence[Downtime]], game_time_seconds: float
) -> tuple[int, int]:
    """Return how many were alive on each side at a moment you were.

    Args:
        your_team: Your team.
        others: When each other player was down.
        game_time_seconds: The moment.

    Returns:
        Your side, you among them, and theirs.
    """
    alive_teams = [
        team
        for (team, _name), downtimes in others.items()
        if not any(
            downtime.died_at_seconds < game_time_seconds < downtime.back_at_seconds
            for downtime in downtimes
        )
    ]
    ally_count = sum(1 for team in alive_teams if team == your_team)
    return ally_count + 1, len(alive_teams) - ally_count
