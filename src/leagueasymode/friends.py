"""The owner's friends (phase 11.5): their Riot IDs, which the settings page changes.

The overlay marks the players in a game whose Riot ID is on the list, from the IDs the game's API
already sends, and after the game the case marks them too. The list is kept in `friends.json` in
the application's directory (`LEAGUEASYMODE_FRIENDS` moves it), apart from the preferences: the
preferences go to the overlay with every state, and these are real people's names, so only the
flag `is_friend` leaves the engine. A file that is missing or cannot be read is an empty list; a
line in it that is no Riot ID, or a name this build does not know, costs no other friend.
"""

import logging
import re
from pathlib import Path
from typing import Annotated, Final

from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError, field_validator

from leagueasymode.atomic_write import write_whole
from leagueasymode.choices_file import load_choices

logger = logging.getLogger(__name__)

MOST_FRIENDS: Final = 50
# A Riot ID as Riot allows it: a game name of 3 to 16 characters, "#", and a tag of 3 to 5.
RIOT_ID_PATTERN: Final = re.compile(r"[^#]{3,16}#[^#\s]{3,5}")


def _riot_id_of(text: str) -> str:
    """Return a Riot ID trimmed, refusing text that is not one.

    Args:
        text: The Riot ID as sent.

    Returns:
        The Riot ID.

    Raises:
        ValueError: If it is not one.
    """
    riot_id = text.strip()
    if not RIOT_ID_PATTERN.fullmatch(riot_id):
        message = f"not a Riot ID (name#tag): {riot_id!r}"
        raise ValueError(message)
    return riot_id


# Checked one by one, so that one refused in the file is left out alone.
type RiotId = Annotated[str, AfterValidator(_riot_id_of)]


class FriendsList(BaseModel):
    """The friends' Riot IDs, as the owner wrote them, each once."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    riot_ids: tuple[RiotId, ...] = ()

    @field_validator("riot_ids")
    @classmethod
    def _each_once(cls, riot_ids: tuple[str, ...]) -> tuple[str, ...]:
        """Drop repeats in any case.

        Args:
            riot_ids: The Riot IDs.

        Returns:
            The first spelling of each.

        Raises:
            ValueError: If there are more than `MOST_FRIENDS`.
        """
        first_spelling_by_key: dict[str, str] = {}
        for riot_id in riot_ids:
            first_spelling_by_key.setdefault(riot_id.lower(), riot_id)
        first_spellings = tuple(first_spelling_by_key.values())
        if len(first_spellings) > MOST_FRIENDS:
            message = f"at most {MOST_FRIENDS} friends"
            raise ValueError(message)
        return first_spellings

    @property
    def riot_id_keys(self) -> frozenset[str]:
        """The Riot IDs in lower case, as players are matched against them."""
        return frozenset(riot_id.lower() for riot_id in self.riot_ids)


def load_friends(friends_path: Path) -> FriendsList:
    """Return the friends list.

    Args:
        friends_path: The friends file.

    Returns:
        The list, without what this build does not take; empty when the file is missing or cannot
        be read, as one that is cut or is not UTF-8.
    """
    try:
        return load_choices(FriendsList, friends_path)
    except FileNotFoundError:
        return FriendsList()
    except (OSError, ValidationError):
        logger.warning("could not read the friends list; no one is marked as a friend")
        return FriendsList()


def save_friends(friends_path: Path, friends: FriendsList) -> None:
    """Keep the friends list, replacing the file whole.

    Args:
        friends_path: The friends file.
        friends: The list.
    """
    write_whole(friends_path, friends.model_dump_json(indent=2) + "\n")
