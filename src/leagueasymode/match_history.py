"""The player's match history: the games the League client lists, and those it listed before.

The client's list is short: on the owner's Mac it held the player's latest 21 games, whatever part
of it was asked for (2026-12-22). For an older game the client is reported to answer by the game's
id. So every game seen in a list of the player's is remembered here, in `known-games.json` beside
the fetched games: which it is, when it was created and how long it lasted. Such a list is what the
client answers now, and what it answered when a recorded game started: the recorder asks for the
latest games of all ten players then, and the raw recordings keep each answer under the PUUID it
was asked for by.

A recording is up to several megabytes, and holds the player's list somewhere among the first two
hundred lines or so. Each is read once for a player, no further than that list, and again only when
its size or its time has changed; which were read is remembered with the games.

`known-games.json` is a file of its own, and no field of the catch-up log beside it, because a build
that does not know a field of that log takes the whole log for empty. Such a build leaves this file
alone, and what a newer build adds to it is kept.
"""

import datetime
import hashlib
import json
import logging
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from leagueasymode.atomic_write import write_whole
from leagueasymode.game_state import RiotPayloadModel
from leagueasymode.recording.file_format import ClientResource, RecordingFormatError
from leagueasymode.recording.reader import iter_recording_lines

# The year 3000 and a day: a number past either is no time of creation, or no duration in seconds.
LATEST_CREATION_MILLISECONDS: Final = 32_503_680_000_000
LONGEST_GAME_SECONDS: Final = 86_400
# A player's match history. What the recorder asks for ends in the part of the list it wants.
PLAYER_HISTORY_PATH_TEMPLATE: Final = "/lol-match-history/v1/products/lol/{player}/matches"
# In the fetched games' folder: the games seen in the lists of each player who was signed in.
KNOWN_GAMES_NAME: Final = "known-games.json"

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


def games_in_recording(recording_path: Path, puuid: str) -> list[ListedGame]:
    """Return the games a recording's list of one player's latest games holds.

    Args:
        recording_path: The recording, open or closed.
        puuid: The player's PUUID: a list asked for by any other is not looked at.

    Returns:
        The games; none when the recording has no list of theirs.

    Raises:
        OSError: The file cannot be opened.
        RecordingFormatError: It is no recording, or damaged before the list.
    """
    list_path = PLAYER_HISTORY_PATH_TEMPLATE.format(player=puuid)
    for record in iter_recording_lines(recording_path, holding=list_path.encode()):
        if isinstance(record, ClientResource) and record.path.partition("?")[0] == list_path:
            entries = entries_on_page(record.payload) or []
            return [game for game in map(_listed_game, entries) if game is not None]
    return []


class _RecordingRead(BaseModel):
    """A recording as it was when it was read: one that is so still need not be read again."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    size_bytes: int
    changed_at_nanoseconds: int

    @classmethod
    def as_it_is(cls, recording_path: Path) -> Self:
        """Return how a recording is now.

        Args:
            recording_path: The recording.

        Returns:
            Its size and time.

        Raises:
            OSError: It is not there any more.
        """
        file_facts = recording_path.stat()
        return cls(size_bytes=file_facts.st_size, changed_at_nanoseconds=file_facts.st_mtime_ns)


class _KnownPlayer(BaseModel):
    """What the file holds of one player."""

    # Not "forbid", as elsewhere: what a newer build adds is written back, not lost.
    model_config = ConfigDict(extra="allow", frozen=True)

    # Each worded as the client words a game, and read one by one: an odd one hides no other.
    games: list[JsonValue] = Field(default_factory=list)
    # The recordings that their lists were looked for in, by file name.
    recordings_read: dict[str, _RecordingRead] = Field(default_factory=dict)


class _KnownGamesFile(BaseModel):
    """The whole file: each player by a digest of their PUUID, so that it names nobody."""

    model_config = ConfigDict(extra="allow", frozen=True)

    players: dict[str, _KnownPlayer] = Field(default_factory=dict)


class KnownGames:
    """The games of one player that were seen in a list of theirs, by this start or an earlier."""

    def __init__(self, file_path: Path, puuid: str, known_player: _KnownPlayer) -> None:
        """Keep what the file holds of the player; `read` is how to get one.

        Args:
            file_path: The file.
            puuid: The player's PUUID.
            known_player: What the file holds of them.
        """
        self.file_path: Final = file_path
        self.puuid: Final = puuid
        self._games_by_id: Final = {
            game.game_id: game for game in map(_listed_game, known_player.games) if game is not None
        }
        self._recordings_read: Final = dict(known_player.recordings_read)

    @classmethod
    def read(cls, file_path: Path, puuid: str) -> Self:
        """Return what is known of a player's games.

        Args:
            file_path: The file; one that is missing or cannot be read holds no game.
            puuid: The player's PUUID.

        Returns:
            The games known.
        """
        players = _read_known_games_file(file_path).players
        return cls(file_path, puuid, players.get(_player_key(puuid), _KnownPlayer()))

    @property
    def games(self) -> list[ListedGame]:
        """The games, in no order."""
        return list(self._games_by_id.values())

    def remember(self, games: Iterable[ListedGame]) -> None:
        """Add games to those known, and write them down when that changed anything.

        Args:
            games: Games that a list of this player's holds.

        Raises:
            OSError: The file cannot be written.
        """
        self._games_by_id.update((game.game_id, game) for game in games)
        self.save()

    def recordings_to_read(self, recording_paths: Sequence[Path]) -> list[Path]:
        """Return which recordings the player's list was not looked for in, as they are now.

        Args:
            recording_paths: The raw recordings there are; any other is forgotten.

        Returns:
            Those to read, the latest name first.
        """
        names = {recording_path.name for recording_path in recording_paths}
        for gone_name in self._recordings_read.keys() - names:
            del self._recordings_read[gone_name]
        return sorted(
            (path for path in recording_paths if not self._is_read(path)),
            key=lambda path: path.name,
            reverse=True,
        )

    def read_recording(self, recording_path: Path) -> None:
        """Add the games that a recording's list of the player's holds; `save` writes them down.

        Args:
            recording_path: The recording. One damaged before that list names no game, and is let
                be until it changes; one that the system does not open is left for another time.
        """
        try:
            # Looked at first: what is added to an open recording meanwhile is read the next time.
            as_it_is = _RecordingRead.as_it_is(recording_path)
            games = games_in_recording(recording_path, self.puuid)
        except OSError as error:
            logger.debug("could not open %s (%s)", recording_path.name, type(error).__name__)
            return
        except RecordingFormatError:
            logger.debug("%s cannot be read, and names no game", recording_path.name)
            self._recordings_read[recording_path.name] = as_it_is
            return
        # What the client says now of a game goes before what it said then.
        for game in games:
            self._games_by_id.setdefault(game.game_id, game)
        self._recordings_read[recording_path.name] = as_it_is

    def _is_read(self, recording_path: Path) -> bool:
        """Return whether a recording was read as it is now.

        Args:
            recording_path: The recording.

        Returns:
            Whether it was; also when it is gone.
        """
        try:
            as_it_is = _RecordingRead.as_it_is(recording_path)
        except OSError:
            return True
        return self._recordings_read.get(recording_path.name) == as_it_is

    def save(self) -> None:
        """Write what is known of the player, unless the file says so already.

        The file is read again first: it holds other players too, and a second engine may have
        written it meanwhile. No game it holds of this player is lost.

        Raises:
            OSError: The file cannot be written.
        """
        known_file = _read_known_games_file(self.file_path)
        player_key = _player_key(self.puuid)
        player_before = known_file.players.get(player_key, _KnownPlayer())
        for game in map(_listed_game, player_before.games):
            if game is not None:
                self._games_by_id.setdefault(game.game_id, game)
        games_by_creation = sorted(self.games, key=lambda game: game.created_milliseconds)
        player_now = player_before.model_copy(
            update={
                "games": [
                    game.model_dump(mode="json", by_alias=True) for game in games_by_creation
                ],
                "recordings_read": self._recordings_read,
            }
        )
        if player_now == player_before:
            return
        file_now = known_file.model_copy(
            update={"players": {**known_file.players, player_key: player_now}}
        )
        write_whole(self.file_path, json.dumps(file_now.model_dump(mode="json")) + "\n")


def _player_key(puuid: str) -> str:
    """Return what stands for a player in the file.

    Args:
        puuid: The player's PUUID.

    Returns:
        A digest of it, which is the same at each start and does not say whose it is.
    """
    return hashlib.sha256(puuid.encode()).hexdigest()


def _read_known_games_file(file_path: Path) -> _KnownGamesFile:
    """Return what the file holds, nothing when there is none or it cannot be read.

    Args:
        file_path: The file.

    Returns:
        Its contents.
    """
    try:
        return _KnownGamesFile.model_validate_json(file_path.read_text())
    except (OSError, ValueError):
        return _KnownGamesFile()
