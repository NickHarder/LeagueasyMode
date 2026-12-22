"""Games played while the app was not running, fetched from the League client's match history.

The game's own API answers only while a game runs, so nothing records a game played without the
app. The League client keeps the list of the player's games, each game's end-of-game answer and
its timeline: once the app and the client both run, and no game does, the games the recordings
lack are fetched from there and sent like the recorded ones (the owner, 2026-12-22: "It still
should upload games even if it wasn't active as soon as I come back / start it back up").

A game is missed when no recording starts within its time, told by the recordings' names and the
sent log, and it is not older than the player's first recording. Each is kept as one file of
`missed-games/` in the recordings' folder, in the format of a recording (`file_format.py`) with
the client's answers alone. It has no answer of the game's API, so it can be neither replayed nor
scored, and the folder is its own so that nothing takes it for a recorded game.

That a game's answer and its timeline can be had, and the list by a PUUID, is known from the
recorded games. Not known from any recording: `/lol-summoner/v1/current-summoner`, the path of the
list that says `current-summoner` in the place of a PUUID, the pages after the first, and how far
back the list goes. Any other answer than the one looked for fetches nothing, and is asked for
again later.
"""

import datetime
import logging
import lzma
import re
from bisect import bisect_right
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from pydantic import Field, JsonValue, ValidationError

from leagueasymode import __version__
from leagueasymode.atomic_write import write_whole
from leagueasymode.game_state import RiotPayloadModel
from leagueasymode.recording.file_format import (
    COMPRESSED_SUFFIX,
    FORMAT_VERSION,
    PLAIN_SUFFIX,
    ClientResource,
    RecordingEnded,
    RecordingStarted,
)
from leagueasymode.recording.sender import (
    SENT_LOG_NAME,
    finished_recordings,
    read_sent_log,
    recording_stem,
)
from leagueasymode.recording.writer import XZ_PRESET

# A recording starts 17 to 25 seconds after its game was created, by the clocks of two machines.
CLOCK_MARGIN: Final = datetime.timedelta(minutes=1)
# The duration leaves out the loading: 45 recorded games ended 18 to 244 seconds later than their
# creation and duration say, and a recording may start as late as that.
LOADING_MARGIN: Final = datetime.timedelta(minutes=5)
# The start in a recording's name, as the recorder writes it.
RECORDING_START_PATTERN: Final = re.compile(r"game-(\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}Z)")
NAME_TIME_FORMAT: Final = "%Y-%m-%dT%H-%M-%SZ"
REASON_FETCHED: Final = "fetched from the match history: the game was played without the app"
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
    games = page.get("games") if isinstance(page, dict) else None
    entries = games.get("games") if isinstance(games, dict) else None
    if not isinstance(entries, list):
        return None
    listed_games: list[ListedGame] = []
    for entry in entries:
        try:
            listed_games.append(ListedGame.model_validate(entry))
        except ValidationError:
            # One game the client words otherwise must not hide the others: it is counted below.
            continue
    if len(listed_games) < len(entries):
        logger.warning(
            "%d of %d games of the match history could not be read",
            len(entries) - len(listed_games),
            len(entries),
        )
    return listed_games if listed_games or not entries else None


def recorded_starts(recordings_directory: Path) -> list[datetime.datetime]:
    """Return when each game recorded on this machine started to be recorded.

    A recording's name holds its start. The recordings in the folder count, open or closed, and
    those the sent log names, whose files may be gone.

    Args:
        recordings_directory: The recordings' folder.

    Returns:
        The starts, in UTC, the earliest first.
    """
    stems = {
        recording_stem(path)
        for path in (recordings_directory.iterdir() if recordings_directory.is_dir() else ())
        if path.name.endswith((PLAIN_SUFFIX, COMPRESSED_SUFFIX))
    }
    stems.update(read_sent_log(recordings_directory / SENT_LOG_NAME).sent)
    starts = (_start_in_name(stem) for stem in stems)
    return sorted(start for start in starts if start is not None)


def _start_in_name(stem: str) -> datetime.datetime | None:
    """Return the start a recording's name holds.

    Args:
        stem: The name without its suffix.

    Returns:
        The start, in UTC; None when the name holds none.
    """
    name_match = RECORDING_START_PATTERN.match(stem)
    if name_match is None:
        return None
    try:
        return datetime.datetime.strptime(name_match.group(1), NAME_TIME_FORMAT).replace(
            tzinfo=datetime.UTC
        )
    except ValueError:
        return None


def missed_games(
    listed_games: Sequence[ListedGame],
    starts: Sequence[datetime.datetime],
    since: datetime.datetime,
) -> list[ListedGame]:
    """Return the games of the match history that no recording was made of.

    A recording is of the last game created before it started, if it started before that game was
    over. So it counts for one game alone: with the app opened between two games, the recording
    of the second may start within the first's margin, and must not hide that the first is missed.

    Args:
        listed_games: The games the match history lists.
        starts: When each recording started.
        since: Games created before this are left out.

    Returns:
        The missed games, the earliest first.
    """
    games_by_creation = sorted(listed_games, key=lambda game: game.created_milliseconds)
    earliest_starts = [game.created_at - CLOCK_MARGIN for game in games_by_creation]
    recorded_ids: set[int] = set()
    for start in starts:
        game_index = bisect_right(earliest_starts, start) - 1
        if game_index < 0:
            continue
        game = games_by_creation[game_index]
        latest_start = (
            game.created_at + datetime.timedelta(seconds=game.duration_seconds) + LOADING_MARGIN
        )
        if start <= latest_start:
            recorded_ids.add(game.game_id)
    return [
        game
        for game in games_by_creation
        if game.game_id not in recorded_ids and game.created_at >= since
    ]


def missed_game_stem(game: ListedGame) -> str:
    """Return the name, without suffix, of the file a missed game is kept in.

    Args:
        game: The game.

    Returns:
        The name, which holds when the game was created and is no recording's.
    """
    return f"missed-{game.created_at:{NAME_TIME_FORMAT}}"


def fetched_stems(missed_directory: Path) -> frozenset[str]:
    """Return the names of the games fetched before: those kept here, and those sent.

    Args:
        missed_directory: The folder the fetched games are kept in.

    Returns:
        The names, as `missed_game_stem` gives them.
    """
    kept_stems = {recording_stem(path) for path in finished_recordings(missed_directory)}
    return frozenset(kept_stems.union(read_sent_log(missed_directory / SENT_LOG_NAME).sent))


def write_missed_game(
    missed_directory: Path,
    game: ListedGame,
    answers: Sequence[tuple[str, JsonValue]],
    fetched_at: datetime.datetime,
) -> Path:
    """Keep what the client answered of a missed game, as one file that is whole or not there.

    Args:
        missed_directory: The folder the fetched games are kept in; made when missing.
        game: The game.
        answers: Each path asked for, with its answer.
        fetched_at: When they came.

    Returns:
        The file, a compressed recording with no answer of the game's API.

    Raises:
        OSError: The file cannot be written, as on a full disk; nothing of it is left behind.
    """
    seconds_since_creation = (fetched_at - game.created_at).total_seconds()
    records = [
        RecordingStarted(
            format_version=FORMAT_VERSION,
            recorder_version=__version__,
            started_at=game.created_at,
            # The game's API was never asked.
            poll_interval_seconds=0.0,
        ),
        *(
            ClientResource(received_at_seconds=seconds_since_creation, path=path, payload=payload)
            for path, payload in answers
        ),
        RecordingEnded(received_at_seconds=seconds_since_creation, reason=REASON_FETCHED),
    ]
    file_text = "".join(record.model_dump_json() + "\n" for record in records)
    kept_path = missed_directory / (missed_game_stem(game) + COMPRESSED_SUFFIX)
    write_whole(kept_path, lzma.compress(file_text.encode(), preset=XZ_PRESET))
    return kept_path
