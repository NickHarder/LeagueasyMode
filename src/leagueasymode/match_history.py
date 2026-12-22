"""The player's match history: the games that one answer of the League client lists."""

import datetime
import logging
from typing import Final

from pydantic import Field, JsonValue, ValidationError

from leagueasymode.game_state import RiotPayloadModel

# The year 3000 and a day: a number past either is no time of creation, or no duration in seconds.
LATEST_CREATION_MILLISECONDS: Final = 32_503_680_000_000
LONGEST_GAME_SECONDS: Final = 86_400

logger = logging.getLogger(__name__)


class ListedGame(RiotPayloadModel):
    """A game of the match history: which it is, and when it was played."""

    game_id: int = Field(alias="gameId", gt=0)
    created_milliseconds: int = Field(alias="gameCreation", gt=0, le=LATEST_CREATION_MILLISECONDS)
    duration_seconds: int = Field(alias="gameDuration", ge=0, le=LONGEST_GAME_SECONDS)

    @property
    def created_at(self) -> datetime.datetime:
        """When the game was created, some 20 seconds before its loading screen, in UTC."""
        return datetime.datetime.fromtimestamp(self.created_milliseconds / 1000, tz=datetime.UTC)


def games_on_page(page: JsonValue) -> list[ListedGame] | None:
    """Return the games one answer of the match history lists.

    Args:
        page: The client's answer, or None when there was none.

    Returns:
        The games, in the page's order; one that is not worded as a game is left out, and counted
        in the log. None when the answer is not a list of games, or holds none worded as one.
    """
    entries = entries_on_page(page)
    if entries is None:
        return None
    listed_games = [game for game in map(_listed_game, entries) if game is not None]
    if len(listed_games) < len(entries):
        logger.warning(
            "%d of %d games of the match history could not be read",
            len(entries) - len(listed_games),
            len(entries),
        )
    return listed_games if listed_games or not entries else None


def unread_game_count(page: JsonValue, since: datetime.datetime) -> int:
    """Return how many games of one answer of the match history could be missed, but not be read.

    Args:
        page: The client's answer, or None when there was none.
        since: A game known to be created before this is none that could be missed.

    Returns:
        The number of games not worded as one.
    """
    since_milliseconds = since.timestamp() * 1000
    unread_count = 0
    for entry in entries_on_page(page) or []:
        created = entry.get("gameCreation") if isinstance(entry, dict) else None
        is_older = isinstance(created, int) and 0 < created < since_milliseconds
        if _listed_game(entry) is None and not is_older:
            unread_count += 1
    return unread_count


def entries_on_page(page: JsonValue) -> list[JsonValue] | None:
    """Return what one answer of the match history lists, each entry as it is.

    Args:
        page: The client's answer, or None when there was none.

    Returns:
        The entries, in the page's order; None when the answer is not a list of games.
    """
    games = page.get("games") if isinstance(page, dict) else None
    entries = games.get("games") if isinstance(games, dict) else None
    return entries if isinstance(entries, list) else None


def _listed_game(entry: JsonValue) -> ListedGame | None:
    """Return one entry of the match history as a game.

    Args:
        entry: The entry.

    Returns:
        The game; None when it is not worded as one, which must not hide the others.
    """
    try:
        return ListedGame.model_validate(entry)
    except ValidationError:
        return None
