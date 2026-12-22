"""Who each player of an answer is, whatever form the scoreboard shows them in.

A few champions take another form in play, and the game then gives the form as the player's
champion: Viego the champion he possesses, Gnar "GnarBig", Neeko the teammate or the minion she
looks like, Sylas a dragon while he has Shyvana's ultimate. That happened 153 times in 11 of the 47
recorded games. A player's place in the list is no identity either: in 21 of those games the first
answers list the player on this machine first, and then in their place. Their team, Riot ID and
summoner name never changed in any of them, and since the game hides the other players behind
their champion's name, those tell two games apart too.

The engine keeps everything else by champion (`gold.player_key`), so `PlayerFormTracker` gives each
player back the champion they play before the estimators read an answer. Read as it came, a player
in another form lost their record, gold and trips, and a Neeko listed before the teammate she looks
like took that teammate's.
"""

from collections import Counter
from dataclasses import dataclass
from typing import Final

from leagueasymode.game_state import GameSnapshot, ScoreboardItem, ScoreboardPlayer

# A player by team, Riot ID and summoner name, and which of the team's players of those names
# they are, in scoreboard order: the game hides two teammates on one champion alike.
type PlayerIdentity = tuple[str, str, str, int]

# Whose other form comes with that champion's items: a Viego carries what the champion he possesses
# did. Gnar, Neeko and Sylas went on showing their own in every recorded game.
ITEM_TAKING_CHAMPION_ALIASES: Final = frozenset({"viego"})
# A player first seen this early in a game is on the champion they play: the first form of the
# recorded games was taken at 72 seconds.
FORMS_FROM_SECONDS: Final = 60.0
# A player shown on one champion for this long without a break plays it, when they were first seen
# later than that: the longest form of the recorded games lasted 24.2 seconds.
LONGEST_FORM_SECONDS: Final = 40.0


def identities_of(snapshot: GameSnapshot) -> list[PlayerIdentity]:
    """Return who each player of an answer is, in the scoreboard's order.

    Args:
        snapshot: The answer.

    Returns:
        One identity per player, no two the same; the same in every answer of one game.
    """
    seen_counts: Counter[tuple[str, str, str]] = Counter()
    identities: list[PlayerIdentity] = []
    for player in snapshot.players:
        names = (player.team, player.riot_id, player.summoner_name)
        seen_counts[names] += 1
        identities.append((*names, seen_counts[names]))
    return identities


def champions_by_identity(snapshot: GameSnapshot) -> dict[PlayerIdentity, str]:
    """Return the alias of the champion an answer gives each player.

    Args:
        snapshot: The answer.

    Returns:
        The aliases, by who the players are; empty on the loading screen, which names nobody.
    """
    return {
        identity: player.champion_alias()
        for identity, player in zip(identities_of(snapshot), snapshot.players, strict=True)
    }


@dataclass(frozen=True)
class _OwnForm:
    """A player as themselves, as last known."""

    player: ScoreboardPlayer
    # Whether the champion is theirs for sure, and not perhaps a form they were first seen in.
    is_sure: bool
    # The items another form came with, until the scoreboard shows the player's own again.
    taken_items: list[ScoreboardItem] | None = None
    # The other champion the scoreboard shows them on, and since when; None on their own.
    other_champion_alias: str | None = None
    other_champion_since_seconds: float = 0.0


class PlayerFormTracker:
    """Remembers the champion each player of a game plays, and what they carry, answer by answer."""

    def __init__(self) -> None:
        """Start with no player seen."""
        self._own_forms: Final[dict[PlayerIdentity, _OwnForm]] = {}

    def in_own_forms(self, snapshot: GameSnapshot) -> GameSnapshot:
        """Take in one answer, and return it with every player as themselves.

        Args:
            snapshot: The game's answer, as it came.

        Returns:
            The answer; a player shown in another form has their own champion and items, and at
            least the level they had.
        """
        game_time_seconds = snapshot.game_data.game_time_seconds
        own_players = [
            self._as_themselves(identity, player, game_time_seconds)
            for identity, player in zip(identities_of(snapshot), snapshot.players, strict=True)
        ]
        if own_players == snapshot.players:
            return snapshot
        return snapshot.with_players(own_players)

    def _as_themselves(
        self, identity: PlayerIdentity, player: ScoreboardPlayer, game_time_seconds: float
    ) -> ScoreboardPlayer:
        """Return a player as themselves, and remember them so.

        Args:
            identity: Who they are.
            player: The player, as the answer shows them.
            game_time_seconds: The answer's game time.

        Returns:
            The player, on the champion they play.
        """
        known = self._own_forms.get(identity)
        own_form = (
            _OwnForm(player, is_sure=game_time_seconds < FORMS_FROM_SECONDS)
            if known is None
            else _own_form_of(player, known, game_time_seconds)
        )
        self._own_forms[identity] = own_form
        return own_form.player


def _own_form_of(player: ScoreboardPlayer, known: _OwnForm, game_time_seconds: float) -> _OwnForm:
    """Return a player as themselves, given how they were last known.

    The champion a player was first seen on is theirs, unless the overlay started while they were
    in another form. The game hides a player behind the name of the champion they play, so an
    answer that gives them the champion of that name settles it. A player whose own name shows,
    as the one on this machine and their friends, has no such sign: for them it is the champion
    they are then shown on for longer than any form lasts.

    Args:
        player: The player, as the answer shows them.
        known: The player as themselves, as last known.
        game_time_seconds: The answer's game time.

    Returns:
        The player as themselves now.
    """
    own_player = known.player
    shown_alias = player.champion_alias()
    is_named_after_champion = player.champion_name == player.summoner_name
    if is_named_after_champion or shown_alias == own_player.champion_alias():
        is_sure = known.is_sure or is_named_after_champion
        # The scoreboard shows an enemy's items as your team last saw them, so after a possession
        # it shows the possessed champion's until the Viego is next in sight.
        if known.taken_items is None or player.items != known.taken_items:
            return _OwnForm(player, is_sure=is_sure)
        return _OwnForm(
            player.model_copy(update={"items": own_player.items}),
            is_sure=is_sure,
            taken_items=known.taken_items,
        )
    shown_since_seconds = (
        known.other_champion_since_seconds
        if shown_alias == known.other_champion_alias
        else game_time_seconds
    )
    if not known.is_sure and game_time_seconds - shown_since_seconds >= LONGEST_FORM_SECONDS:
        return _OwnForm(player, is_sure=False)
    has_taken_items = own_player.champion_alias().lower() in ITEM_TAKING_CHAMPION_ALIASES
    return _OwnForm(
        player.model_copy(
            update={
                "champion_name": own_player.champion_name,
                "raw_champion_name": own_player.raw_champion_name,
                # A Neeko who looks like a minion is shown at the minion's level.
                "level": max(player.level, own_player.level),
                "items": own_player.items if has_taken_items else player.items,
            }
        ),
        is_sure=known.is_sure,
        taken_items=player.items if has_taken_items else None,
        other_champion_alias=shown_alias,
        other_champion_since_seconds=shown_since_seconds,
    )
