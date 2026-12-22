"""ARAM's snowball, the summoner spell "Mark": which one was dashed with, and is back sooner.

A snowball that hits lets its owner dash to the target for 3 seconds, and the scoreboard gives the
spell no name for as long. The dash takes a quarter off what is left of the cooldown: the League
wiki and the notes of the test server that brought the spell in April 2015 say so, as a web search
quoted them on 2026-12-22, and the 38 recorded games of ARAM: Mayhem agree. Where the name was blank
for less than the 3 seconds, the player's next hit came 35 seconds or more after for all but 13 of
760 (11 of the 13 are one player's); where it was blank for all of them, 47 seconds or more after
for all but 20 of 392. A dash in the window's last half second looks like none at two answers a
second, so such a snowball is back up to 12 seconds sooner than shown.

The timer itself still starts from the player's mark (`cooldowns.py`). This only says how long it
runs, and gives the spell its name back, without which it could not be marked in those seconds.
"""

from dataclasses import dataclass, replace
from typing import Final

from leagueasymode.game_state import GameSnapshot, ScoreboardPlayer, SummonerSpell, SummonerSpells
from leagueasymode.inference.gold import PlayerKey, player_key
from leagueasymode.overlay_state import CooldownTimer

SNOWBALL_SPELL_ID: Final = "SummonerSnowball"
DASH_WINDOW_SECONDS: Final = 3.0
# What a dash leaves of the cooldown still to run.
SHARE_LEFT_BY_A_DASH: Final = 0.75


@dataclass(frozen=True)
class _Snowball:
    """An enemy's snowball, as last seen."""

    spell: SummonerSpell
    # The last answer that gave its name.
    named_at_seconds: float
    # Whether the name has been blank since.
    is_blank: bool = False


class SnowballTracker:
    """Follows each enemy's snowball through a game, answer by answer."""

    def __init__(self) -> None:
        """Start with no snowball seen."""
        # By who holds it, and in which of their two places.
        self._snowballs: Final[dict[tuple[PlayerKey, int], _Snowball]] = {}
        self._last_dash_seconds: Final[dict[PlayerKey, float]] = {}
        # Those whose dash the last answer showed.
        self._just_dashed: Final[set[PlayerKey]] = set()
        # Whose snowball each mark is of, by the timer's id.
        self._marked_enemies: Final[dict[str, PlayerKey]] = {}

    def with_every_name(self, snapshot: GameSnapshot) -> GameSnapshot:
        """Take in one answer, and return it with each enemy's blank snowball named.

        Args:
            snapshot: The game's answer, every player on the champion they play.

        Returns:
            The answer; a snowball whose dash is open has the name it had before.
        """
        self._just_dashed.clear()
        ally_team = snapshot.ally_team()
        game_time_seconds = snapshot.game_data.game_time_seconds
        named_players = [
            self._with_names(player, game_time_seconds) if player.team != ally_team else player
            for player in snapshot.players
        ]
        if named_players == snapshot.players:
            return snapshot
        return snapshot.with_players(named_players)

    def last_dash_seconds(self, enemy: ScoreboardPlayer) -> float | None:
        """Return when an enemy dashed to what the snowball they last hit with had hit.

        Args:
            enemy: The enemy.

        Returns:
            The game time of the first answer after the dash; None when none was seen, or while the
            name is blank: they have hit anew, and the last dash was another snowball's.
        """
        enemy_key = player_key(enemy)
        is_dash_open = any(
            snowball.is_blank for (key, _), snowball in self._snowballs.items() if key == enemy_key
        )
        return None if is_dash_open else self._last_dash_seconds.get(enemy_key)

    def note_mark(self, timer: CooldownTimer, enemy: ScoreboardPlayer) -> None:
        """Remember whose snowball a mark is of, so that their next dash shortens it.

        Args:
            timer: The mark's timer.
            enemy: Whose snowball was marked.
        """
        self._marked_enemies[timer.cooldown_id] = player_key(enemy)

    def shortened(
        self, timers: list[CooldownTimer], game_time_seconds: float
    ) -> list[CooldownTimer]:
        """Return the marked timers, a snowball's cut by what a dash just seen takes off it.

        Args:
            timers: Every timer marked this game.
            game_time_seconds: The clock of the answer last taken in.

        Returns:
            The timers, in the order they were marked.
        """
        return [
            timer.model_copy(
                update={
                    "ready_at_game_time_seconds": game_time_seconds
                    + SHARE_LEFT_BY_A_DASH * (timer.ready_at_game_time_seconds - game_time_seconds)
                }
            )
            if self._marked_enemies.get(timer.cooldown_id) in self._just_dashed
            and timer.ready_at_game_time_seconds > game_time_seconds
            else timer
            for timer in timers
        ]

    def _with_names(self, enemy: ScoreboardPlayer, game_time_seconds: float) -> ScoreboardPlayer:
        """Return an enemy with their snowball named, and remember what the answer shows of it.

        Args:
            enemy: The enemy, as the answer shows them.
            game_time_seconds: The answer's game time.

        Returns:
            The enemy; the same one when no name was blank.
        """
        shown_spells = (enemy.summoner_spells.first, enemy.summoner_spells.second)
        first, second = (
            self._named(enemy, place, spell, game_time_seconds)
            for place, spell in enumerate(shown_spells)
        )
        if (first, second) == shown_spells:
            return enemy
        return enemy.model_copy(
            update={
                "summoner_spells": SummonerSpells(summonerSpellOne=first, summonerSpellTwo=second)
            }
        )

    def _named(
        self, enemy: ScoreboardPlayer, place: int, spell: SummonerSpell, game_time_seconds: float
    ) -> SummonerSpell:
        """Return one of an enemy's spells by its name, and remember it if it is a snowball.

        A dash is seen by the name coming back before the window can have run out: the two answers
        that name it, before and after, are less than its 3 seconds apart.

        Args:
            enemy: The enemy.
            place: Which of their two spells it is, from 0.
            spell: The spell, as the answer shows it.
            game_time_seconds: The answer's game time.

        Returns:
            The spell; the snowball it was when its name is blank now.
        """
        snowball_key = (player_key(enemy), place)
        known = self._snowballs.get(snowball_key)
        if known is not None and not spell.raw_display_name:
            self._snowballs[snowball_key] = replace(known, is_blank=True)
            return known.spell
        if spell.spell_id() != SNOWBALL_SPELL_ID:
            self._snowballs.pop(snowball_key, None)
            return spell
        if (
            known is not None
            and known.is_blank
            and game_time_seconds - known.named_at_seconds < DASH_WINDOW_SECONDS
        ):
            self._last_dash_seconds[player_key(enemy)] = game_time_seconds
            self._just_dashed.add(player_key(enemy))
        self._snowballs[snowball_key] = _Snowball(spell, named_at_seconds=game_time_seconds)
        return spell
