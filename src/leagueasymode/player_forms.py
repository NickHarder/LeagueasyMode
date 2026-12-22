"""Who each player of an answer is, whatever form the scoreboard shows them in.

A few champions take another form in play, and the game then gives the form as the player's
champion: Viego the champion he possesses, Gnar "GnarBig", Neeko the teammate or the minion she
looks like, Sylas a dragon while he has Shyvana's ultimate. That happened 153 times in 11 of the 47
recorded games. A player's place in the list is no identity either: in 21 of those games the first
answers list the player on this machine first, and then in their place. Their team, Riot ID and
summoner name never changed in any of them, and since the game hides the other players behind
their champion's name, those tell two games apart too.
"""

from collections import Counter

from leagueasymode.game_state import GameSnapshot

# A player by team, Riot ID and summoner name, and which of the team's players of those names
# they are, in scoreboard order: the game hides two teammates on one champion alike.
type PlayerIdentity = tuple[str, str, str, int]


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
