"""Games played while the app was not running, fetched from the League client's match history.

The game's own API answers only while a game runs, so nothing records a game played without the
app. The League client keeps the list of the player's games, each game's end-of-game answer and
its timeline: once the app and the client both run, and no game does, the games the recordings
lack are fetched from there and sent like the recorded ones (the owner, 2026-12-22: "It still
should upload games even if it wasn't active as soon as I come back / start it back up").

A game is missed when no recording is of it, and it is not older than the player's first
recording. A recording says which game it is of by the id the client gave when it started; where
the file is gone, or the client gave none, its start tells, which its name and the sent log hold.
Each missed game is kept as one file of `missed-games/` in the recordings' folder, in the format of
a recording (`file_format.py`) with the client's answers alone. It has no answer of the game's API,
so it can be neither replayed nor scored, and the folder is its own so that nothing takes it for a
recorded game.

On the owner's Mac (2026-12-22) the list came, and each listed game with its own answer and its
timeline. The list held the latest 21 games, and the page after the first brought no other. That
fits what other developers report: the client ignores the indices and lists a window of about 20
games. So a game played without the app is lost once some 20 newer ones were played, unless its id
is known: for an older game the client is reported to answer by the id, which was not seen here.
Any other answer than the one looked for fetches nothing, and is asked for again later.

By which of its two names the list came that day is not known: the PUUID that the client gives for
the player signed in, or, when it gives none, `current-summoner` in its place. The status page read
the same for both then. A list comes by a PUUID during a game, as the recordings show; that the
client says whose PUUID to ask for was not seen, and without it no older game is asked for.

The ids are known from two places (`match_history.py`): each game the client listed is remembered,
and the raw recordings hold the list of the player's latest games as each recorded game found it. A
game that the client's list does not hold is asked for by its id, by the same rules as the others,
and five times at most, since the client may have it no more. Only the lists of the player signed
in now count, by the PUUID the client gives for them.
"""

import asyncio
import datetime
import enum
import json
import logging
import lzma
import re
import urllib.parse
from bisect import bisect_right
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from leagueasymode import __version__
from leagueasymode.atomic_write import write_whole
from leagueasymode.engine_status import PartState, StatusBoard, utc_now
from leagueasymode.game_api import GameApiClient
from leagueasymode.league_client import (
    GAMEFLOW_SESSION_PATH,
    ClientConnector,
    LeagueClient,
    game_id_of,
)
from leagueasymode.match_history import (
    KNOWN_GAMES_NAME,
    PLAYER_HISTORY_PATH_TEMPLATE,
    KnownGames,
    ListedGame,
    entries_on_page,
    games_on_page,
    unread_game_count,
)
from leagueasymode.recorder import (
    GAME_DETAILS_PATH_TEMPLATE,
    TIMELINE_PATH_TEMPLATE,
    sleep_unless_stopped,
)
from leagueasymode.recording.file_format import (
    COMPRESSED_SUFFIX,
    FORMAT_VERSION,
    PLAIN_SUFFIX,
    ClientResource,
    RecordingEnded,
    RecordingFormatError,
    RecordingStarted,
)
from leagueasymode.recording.reader import iter_recording_lines
from leagueasymode.recording.resend import games_text
from leagueasymode.recording.sender import (
    ANONYMIZED_SUFFIX,
    DISK_FULL_ERROR_NUMBERS,
    MISSED_GAMES_FOLDER,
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
# The recorder asks the client which game it is before all else: the answer was the third line of
# each of 47 recordings. One that has no such answer is read no further than this.
MOST_LINES_BEFORE_THE_GAME_ID: Final = 50
REASON_FETCHED: Final = "fetched from the match history: the game was played without the app"
CURRENT_SUMMONER_PATH: Final = "/lol-summoner/v1/current-summoner"
# In the place of a PUUID in the path of the match history: the player the client is signed in as.
CURRENT_SUMMONER_NAME: Final = "current-summoner"
# The client takes the last index in, and gives 21 games for this; what it gave says where the
# next page starts.
HISTORY_PAGE_PATH_TEMPLATE: Final = (
    PLAYER_HISTORY_PATH_TEMPLATE + "?begIndex={first_index}&endIndex={last_index}"
)
GAMES_A_PAGE: Final = 20
# A catch-up fetches no more games than this; the others wait for the next.
MOST_GAMES_AT_ONCE: Final = 200
# A client that gives no details of this many games in a row is asked for no more of them this
# time: the games it lists, and those known by their ids alone, each have their own five.
MOST_REFUSALS_IN_A_ROW: Final = 5
# What the client answers when it does not have what it is asked for: that there is none, or
# something else. After a timeout or an error of the client's own it may still have it.
HAS_NONE_STATUSES: Final = frozenset({200, 404})
# A game is kept without its timeline once the client has said so this often,
REFUSALS_OF_A_TIMELINE: Final = 2
# or once it has not come this often, for whatever reason. The waits between two tries grow, so
# the fifth is some two hours after the first.
MOST_TRIES_FOR_A_TIMELINE: Final = 5
# A game the client's list does not hold is asked for by its id, and no more once it has not come
# this often, for whatever reason: how far back the client answers by id is not known. As with a
# timeline, the fifth try is some two hours after the first while the same client runs, if it says
# each time that it has no such game. After any other answer five such games end the catch-up, so
# that many of them take longer: about a catch-up for each.
MOST_TRIES_BY_ID: Final = 5
# A client that does not say who is signed in is asked again this often, a minute later and then
# twice as long each time: it may be still starting. Then its list is all there is to fetch from.
MOST_TRIES_WITHOUT_A_PUUID: Final = 5
# Put after a game's name in the catch-up log for the tries made while the list did not hold it.
# They are counted apart, so that a game refused often while it was listed has all five to come.
BY_ID_SUFFIX: Final = "-by-id"
# In the fetched games' folder: since when games are looked for, and what the client did not give.
CATCH_UP_LOG_NAME: Final = "catch-up.json"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MissedGamesTimings:
    """How often the League client is looked for, and how gently it is asked."""

    # How often to look whether the client runs, and whether a game does.
    look_seconds: float = 60.0
    # The pause between two questions, which are asked one at a time.
    question_pause_seconds: float = 1.0
    # The wait before a client that gave no list of games, or did not say who is signed in, is
    # asked again, as one still starting.
    soon_again_seconds: float = 60.0
    # The wait before what the client did not give of some games is asked for again.
    later_again_seconds: float = 600.0
    # Each wait is twice the one before while nothing more comes, up to this.
    longest_wait_seconds: float = 3600.0


MISSED_GAMES_TIMINGS: Final = MissedGamesTimings()


def recorded_starts(recordings_directory: Path) -> list[datetime.datetime]:
    """Return when each game recorded on this machine started to be recorded.

    A recording's name holds its start. The recordings in the folder count, open or closed, and
    those the sent log names, whose files may be gone.

    Args:
        recordings_directory: The recordings' folder.

    Returns:
        The starts, in UTC, the earliest first.
    """
    stems = {recording_stem(path) for path in _recording_files(recordings_directory)}
    stems.update(read_sent_log(recordings_directory / SENT_LOG_NAME).sent)
    starts = (_start_in_name(stem) for stem in stems)
    return sorted(start for start in starts if start is not None)


def recorded_game_ids(recordings_directory: Path) -> dict[datetime.datetime, int]:
    """Return which game each recording in the folder is of, where it says so itself.

    Args:
        recordings_directory: The recordings' folder.

    Returns:
        The game's id by when its recording started, in UTC. A recording made without the client,
        one that cannot be read, and a copy, whose ids are made up, are left out.
    """
    game_ids: dict[datetime.datetime, int] = {}
    for path in _raw_recordings(recordings_directory):
        start = _start_in_name(recording_stem(path))
        if start is None:
            continue
        game_id = _game_id_in(path)
        if game_id is not None:
            game_ids[start] = game_id
    return game_ids


def _recording_files(recordings_directory: Path) -> list[Path]:
    """Return the files of a folder that are recordings by their name, open, closed or copies.

    Args:
        recordings_directory: The recordings' folder.

    Returns:
        The files, in no order.
    """
    if not recordings_directory.is_dir():
        return []
    return [
        path
        for path in recordings_directory.iterdir()
        if path.name.endswith((PLAIN_SUFFIX, COMPRESSED_SUFFIX))
    ]


def _raw_recordings(recordings_directory: Path) -> list[Path]:
    """Return the recordings of a folder but the anonymized copies, whose ids are made up.

    Args:
        recordings_directory: The recordings' folder.

    Returns:
        The files, in no order.
    """
    return [
        path
        for path in _recording_files(recordings_directory)
        if not recording_stem(path).endswith(ANONYMIZED_SUFFIX)
    ]


def _game_id_in(recording_path: Path) -> int | None:
    """Return the id the client gave the game when its recording started.

    Args:
        recording_path: The recording.

    Returns:
        The id; None when the client gave none, or the file cannot be read.
    """
    first_lines = islice(iter_recording_lines(recording_path), MOST_LINES_BEFORE_THE_GAME_ID)
    try:
        for line in first_lines:
            if isinstance(line, ClientResource) and line.path == GAMEFLOW_SESSION_PATH:
                return game_id_of(line.payload)
    except (OSError, RecordingFormatError):
        logger.debug("could not read which game %s is of", recording_path.name)
    return None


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
    game_ids: Mapping[datetime.datetime, int] | None = None,
) -> list[ListedGame]:
    """Return the games of the match history that no recording was made of.

    A recording that says which game it is of counts for that one alone, listed or not. Any other
    is of the last game created before it started, if it started before that game was over. So it
    counts for one game too: with the app opened between two games, the recording of the second
    may start within the first's margin, and must not hide that the first is missed.

    Args:
        listed_games: The games the match history lists.
        starts: When each recording started.
        since: Games created before this are left out.
        game_ids: Which game a recording is of, by its start, where that is known.

    Returns:
        The missed games, the earliest first.
    """
    known_ids = game_ids or {}
    games_by_creation = sorted(listed_games, key=lambda game: game.created_milliseconds)
    earliest_starts = [game.created_at - CLOCK_MARGIN for game in games_by_creation]
    recorded_ids = set(known_ids.values())
    for start in starts:
        if start in known_ids:
            continue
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


class GameNotGiven(BaseModel):
    """How often the client did not give all of one missed game."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Its own answer did not come.
    without_details: int = 0
    # Its own answer came and its timeline did not, for whatever reason,
    without_timeline: int = 0
    # and, of those, because the client said that it has none.
    timeline_refused: int = 0


class CatchUpLog(BaseModel):
    """What one start of the app leaves for the next, beside the fetched games."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # When games were first looked for by a player who had no recording: none before is fetched.
    looked_since: datetime.datetime | None = None
    # The missed games, by `_GameToFetch.name_in_log`, that did not come whole.
    not_given: dict[str, GameNotGiven] = Field(default_factory=dict)


class _End(enum.Enum):
    """How a catch-up ended, or what cut it short."""

    # Every game missed is fetched.
    FINISHED = enum.auto()
    # The client gave no list of games.
    NO_HISTORY = enum.auto()
    # The client did not give all of it, or there were more games than are fetched at once.
    INCOMPLETE = enum.auto()
    # Every game listed is fetched; the client did not say whose older ones to ask for.
    PLAYER_UNKNOWN = enum.auto()
    # What was fetched could not be written.
    NOT_WRITTEN = enum.auto()
    GAME_STARTED = enum.auto()
    CLIENT_GONE = enum.auto()
    STOP_REQUESTED = enum.auto()


class _CutShortError(Exception):
    """A catch-up cannot ask any more now: a game started, the client is gone, or a stop came."""

    def __init__(self, end: _End) -> None:
        """Keep what cut it short.

        Args:
            end: What did.
        """
        super().__init__(end.name)
        self.end: Final = end


class _Questions:
    """Asks the League client one question at a time, with a pause between two, and in no game."""

    def __init__(
        self,
        client: LeagueClient,
        game_api: GameApiClient,
        pause_seconds: float,
        stop_requested: asyncio.Event,
    ) -> None:
        """Keep whom to ask, and when not to.

        Args:
            client: The League client.
            game_api: The game's API, which says whether a game runs.
            pause_seconds: The pause between two questions.
            stop_requested: Set to stop.
        """
        self.client: Final = client
        self.game_api: Final = game_api
        self.pause_seconds: Final = pause_seconds
        self.stop_requested: Final = stop_requested
        self._has_asked = False

    async def raise_if_cut_short(self) -> None:
        """Stop the catch-up here when it cannot go on now, and do nothing when it can.

        Raises:
            _CutShortError: A stop is requested, or a game runs.
        """
        if self.stop_requested.is_set():
            raise _CutShortError(_End.STOP_REQUESTED)
        if await is_a_game_there(self.game_api):
            raise _CutShortError(_End.GAME_STARTED)

    async def ask(self, path: str) -> JsonValue | None:
        """Ask for one resource of the client.

        Args:
            path: The resource's path.

        Returns:
            The answer, or None when the client is there and gave none.

        Raises:
            _CutShortError: A stop is requested, a game runs, or the client is not there any more.
        """
        if self._has_asked:
            await sleep_unless_stopped(self.pause_seconds, self.stop_requested)
        await self.raise_if_cut_short()
        self._has_asked = True
        answer = await self.client.get_json(path)
        if self.client.is_gone:
            raise _CutShortError(_End.CLIENT_GONE)
        return answer


async def is_a_game_there(game_api: GameApiClient) -> bool:
    """Return whether a game runs on this machine, one that loads or has just ended included.

    Args:
        game_api: The game's API.

    Returns:
        Whether anything listens on the game's port.
    """
    if await game_api.fetch_all_game_data() is not None:
        return True
    no_answer = game_api.last_no_answer
    return no_answer is None or not no_answer.is_nothing_listening


@dataclass(frozen=True)
class _RecordedGames:
    """What says which games were recorded."""

    # When each recording started.
    starts: list[datetime.datetime]
    # Which game a recording is of, by its start, where it says so.
    game_ids: dict[datetime.datetime, int]

    @classmethod
    def in_folder(cls, recordings_directory: Path) -> Self:
        """Read what the recordings say.

        Args:
            recordings_directory: The recordings' folder.

        Returns:
            Which games were recorded.
        """
        return cls(recorded_starts(recordings_directory), recorded_game_ids(recordings_directory))


@dataclass(frozen=True)
class _GameToFetch:
    """A missed game, and whether the client's list holds it."""

    game: ListedGame
    # If not, it was seen in a list before, and is asked for by its id alone.
    is_listed: bool

    @property
    def name_in_log(self) -> str:
        """The name its tries are counted under in the catch-up log."""
        stem = missed_game_stem(self.game)
        return stem if self.is_listed else stem + BY_ID_SUFFIX

    def is_given_up(self, catch_up_log: CatchUpLog) -> bool:
        """Return whether the client did not give it so often that it is asked for no more.

        Args:
            catch_up_log: Says how often it did not come.

        Returns:
            Whether it is given up; never while the client lists it.
        """
        tries = catch_up_log.not_given.get(self.name_in_log, GameNotGiven())
        return not self.is_listed and tries.without_details >= MOST_TRIES_BY_ID


@dataclass
class _CatchUp:
    """How far one catch-up has come."""

    # Games created before this are not missed.
    since: datetime.datetime
    # The names of the games fetched before, by this start of the app or an earlier one.
    fetched_before: frozenset[str]
    # Whether the match history has been read, which says how many games there are to fetch now.
    is_history_read: bool = False
    to_fetch_count: int = 0
    fetched_count: int = 0
    # The earliest game the client listed, when its list ended later than `since`.
    earliest_listed_at: datetime.datetime | None = None
    # Whether a page of the list did not come, so that the list may go on.
    is_page_missing: bool = False
    # The listed games that may be missed, but are not worded as a game is.
    unread_count: int = 0
    # Whether more games are missed than are fetched at once.
    is_capped: bool = False
    # The missed games that are asked for no more (`_GameToFetch.is_given_up`).
    given_up_count: int = 0
    # Whether the client did not say who is signed in, so that only the games it lists are known.
    is_player_unknown: bool = False

    @property
    def is_older_unasked(self) -> bool:
        """Whether there may be games older than the list that nobody could ask for by their ids."""
        return self.is_player_unknown and self.earliest_listed_at is not None


class MissedGamesFetcher:
    """Fetches the games played without the app, once for each start of the League client."""

    def __init__(
        self,
        recordings_directory: Path,
        connect_to_client: ClientConnector,
        game_api: GameApiClient,
        *,
        send_games: Callable[[], Awaitable[None]],
        status: StatusBoard,
        timings: MissedGamesTimings = MISSED_GAMES_TIMINGS,
        clock: Callable[[], datetime.datetime] = utc_now,
    ) -> None:
        """Keep where the games are, and whom to ask.

        Args:
            recordings_directory: The recordings' folder.
            connect_to_client: Finds the League client, or returns None when it is not running.
            game_api: The game's API, which says whether a game runs.
            send_games: Starts a round of sending, once games were fetched.
            status: Told how it stands.
            timings: How often to look, and how gently to ask.
            clock: Returns the time now, in UTC.
        """
        self.recordings_directory: Final = recordings_directory
        self.missed_directory: Final = recordings_directory / MISSED_GAMES_FOLDER
        self.connect_to_client: Final = connect_to_client
        self.game_api: Final = game_api
        self.send_games: Final = send_games
        self.status: Final = status
        self.timings: Final = timings
        self.clock: Final = clock
        # The address and the password of the client last found, which a new start of it changes.
        self._client_key: tuple[str, str] | None = None
        # How the last catch-up with that client ended; None before there was one.
        self._last_end: _End | None = None
        # When that client is asked again, by the event loop's clock, and how long that wait is.
        self._next_try_at_seconds = 0.0
        self._wait_seconds = 0.0
        # How often that client did not say who is signed in.
        self._tries_without_a_puuid = 0
        self._is_start_kept = False
        # What was said last: it is said and logged once, however often it is looked again.
        self._last_detail = ""

    async def run(self, stop_requested: asyncio.Event) -> None:
        """Look for the League client about once a minute, and catch up when it is found anew.

        Args:
            stop_requested: Set to stop; the question being asked is seen out.
        """
        while not stop_requested.is_set():
            try:
                await self._look_once(stop_requested)
            except OSError as error:
                self._note_not_written(error)
            await sleep_unless_stopped(self.timings.look_seconds, stop_requested)

    async def _look_once(self, stop_requested: asyncio.Event) -> None:
        """Catch up if the client is there, no game is, and it was not done with this client.

        Args:
            stop_requested: Set to stop.

        Raises:
            OSError: The first start could not be written down.
        """
        if not self._is_start_kept:
            await asyncio.to_thread(self._start_of_the_search)
            self._is_start_kept = True
        client = await self.connect_to_client()
        if client is None:
            return
        client_key = (client.base_url, client.authorization_header)
        if client_key != self._client_key:
            self._client_key = client_key
            self._last_end = None
            self._next_try_at_seconds = 0.0
            self._wait_seconds = 0.0
            self._tries_without_a_puuid = 0
        now_seconds = asyncio.get_running_loop().time()
        if self._last_end is _End.FINISHED or now_seconds < self._next_try_at_seconds:
            return
        if await is_a_game_there(self.game_api):
            # What a game cut short has said how far it came, and that it goes on after the game.
            if self._last_end is not _End.GAME_STARTED:
                self._note("waiting", "Looked for after this game")
            return
        await self._catch_up_with(client, stop_requested)

    async def _catch_up_with(self, client: LeagueClient, stop_requested: asyncio.Event) -> None:
        """Fetch what is missed, say how it went, and send what was fetched.

        Args:
            client: The League client.
            stop_requested: Set to stop.

        Raises:
            OSError: The first search could not be written down.
        """
        catch_up = _CatchUp(
            since=await asyncio.to_thread(self._start_of_the_search),
            fetched_before=await asyncio.to_thread(fetched_stems, self.missed_directory),
        )
        questions = _Questions(
            client, self.game_api, self.timings.question_pause_seconds, stop_requested
        )
        try:
            end = await self._fetch_missed_games(catch_up, questions)
        except _CutShortError as cut_short:
            end = cut_short.end
        except OSError as error:
            end = _End.NOT_WRITTEN
            self._note_not_written(error)
        self._note_end(catch_up, end)
        self._plan_next_try(catch_up, end)
        self._last_end = end
        if catch_up.fetched_count and end not in {_End.GAME_STARTED, _End.STOP_REQUESTED}:
            await self.send_games()

    async def _fetch_missed_games(self, catch_up: _CatchUp, questions: _Questions) -> _End:
        """Read the match history, and fetch each game of it that was not recorded.

        Args:
            catch_up: Told how far it comes.
            questions: Asks the client.

        Returns:
            How it ended.

        Raises:
            _CutShortError: Nothing more can be asked now.
            OSError: What was fetched could not be written.
        """
        puuid = await self._own_puuid(questions)
        if puuid is None:
            catch_up.is_player_unknown = True
            self._tries_without_a_puuid += 1
            logger.info(
                "the League client gives no PUUID (%s): no game is asked for by its id alone",
                _last_answer_text(questions.client),
            )
        self._note("waiting", "Looking through the League client's match history")
        known_games = (
            None
            if puuid is None
            else await asyncio.to_thread(
                KnownGames.read, self.missed_directory / KNOWN_GAMES_NAME, puuid
            )
        )
        missed = await self._missed_in_history(catch_up, questions, known_games)
        if missed is None:
            return _End.NO_HISTORY
        catch_up_log = await asyncio.to_thread(
            _read_catch_up_log, self.missed_directory / CATCH_UP_LOG_NAME
        )
        still_asked_for = [game for game in missed if not game.is_given_up(catch_up_log)]
        catch_up.given_up_count = len(missed) - len(still_asked_for)
        games_to_fetch = _in_the_order_to_ask(still_asked_for, catch_up_log)[:MOST_GAMES_AT_ONCE]
        catch_up.is_capped = len(still_asked_for) > len(games_to_fetch)
        catch_up.to_fetch_count = len(games_to_fetch)
        catch_up.is_history_read = True
        # Apart, so that neither those the client lists and does not give, which are asked for
        # without end, nor the older ones it fails over keep the others from being asked for.
        for is_listed in (True, False):
            games_of_a_kind = [game for game in games_to_fetch if game.is_listed == is_listed]
            await self._fetch_in_turn(catch_up, questions, games_of_a_kind)
        is_all_there = not (catch_up.is_capped or catch_up.is_page_missing or catch_up.unread_count)
        is_all_fetched = catch_up.fetched_count == catch_up.to_fetch_count
        if not (is_all_there and is_all_fetched):
            return _End.INCOMPLETE
        if catch_up.is_older_unasked and self._tries_without_a_puuid < MOST_TRIES_WITHOUT_A_PUUID:
            return _End.PLAYER_UNKNOWN
        return _End.FINISHED

    async def _fetch_in_turn(
        self, catch_up: _CatchUp, questions: _Questions, games_to_fetch: Sequence[_GameToFetch]
    ) -> None:
        """Fetch some missed games, one after the other, until too many in a row do not come.

        Args:
            catch_up: Told how many came, and how many are asked for no more.
            questions: Asks the client.
            games_to_fetch: The games, in the order to ask for them.

        Raises:
            _CutShortError: Nothing more can be asked now.
            OSError: What was fetched could not be written.
        """
        refused_in_a_row = 0
        for game_to_fetch in games_to_fetch:
            self._note(
                "waiting",
                f"Fetching the games played without the app: {catch_up.fetched_count} of "
                f"{catch_up.to_fetch_count} so far",
            )
            details_path = GAME_DETAILS_PATH_TEMPLATE.format(game_id=game_to_fetch.game.game_id)
            details = await questions.ask(details_path)
            if _is_whole_game(details, game_to_fetch.game):
                refused_in_a_row = 0
                if await self._keep_with_timeline(
                    questions, game_to_fetch, (details_path, details)
                ):
                    catch_up.fetched_count += 1
                continue
            is_said_to_be_none = questions.client.last_status in HAS_NONE_STATUSES
            log_now = await asyncio.to_thread(
                self._note_not_given, game_to_fetch.name_in_log, GameNotGiven(without_details=1)
            )
            if game_to_fetch.is_given_up(log_now):
                logger.info(
                    "the League client did not give %s by its id %d times (%s the last time):"
                    " asked for no more",
                    missed_game_stem(game_to_fetch.game),
                    MOST_TRIES_BY_ID,
                    _last_answer_text(questions.client),
                )
                catch_up.given_up_count += 1
                catch_up.to_fetch_count -= 1
            if is_said_to_be_none and not game_to_fetch.is_listed:
                # The client answers, and says that it has this old game no more: that is no
                # reason to let it be, and must not hold up the games after it.
                continue
            refused_in_a_row += 1
            if refused_in_a_row >= MOST_REFUSALS_IN_A_ROW:
                return

    async def _own_puuid(self, questions: _Questions) -> str | None:
        """Return the PUUID of the player signed in to the client.

        Args:
            questions: Asks the client.

        Returns:
            Their PUUID; None when the client does not give one.
        """
        summoner = await questions.ask(CURRENT_SUMMONER_PATH)
        puuid = summoner.get("puuid") if isinstance(summoner, dict) else None
        return puuid if isinstance(puuid, str) and puuid else None

    async def _missed_in_history(
        self,
        catch_up: _CatchUp,
        questions: _Questions,
        known_games: KnownGames | None,
    ) -> list[_GameToFetch] | None:
        """Return the games of the player that were missed: those listed now, and those known.

        Args:
            catch_up: Told how far the client's list goes back.
            questions: Asks the client.
            known_games: The games seen in a list of the player's before, told of those listed
                now and in the recordings made since; None when the client does not say who the
                player is, whose games are then those it lists and no others.

        Returns:
            The games neither recorded nor fetched, the earliest first; None when the client gave
            no list of games.
        """
        recorded = await asyncio.to_thread(_RecordedGames.in_folder, self.recordings_directory)
        listed_games = await self._listed_games(catch_up, questions, known_games, recorded)
        if not listed_games:
            return None
        if known_games is not None:
            await self._look_through_the_recordings(questions, known_games)
        listed_ids = {game.game_id for game in listed_games}
        known_before = [] if known_games is None else known_games.games
        games_not_listed = [game for game in known_before if game.game_id not in listed_ids]
        return [
            _GameToFetch(game, is_listed=game.game_id in listed_ids)
            for game in _neither_recorded_nor_fetched(
                [*listed_games, *games_not_listed], recorded, catch_up
            )
        ]

    async def _look_through_the_recordings(
        self, questions: _Questions, known_games: KnownGames
    ) -> None:
        """Learn the games that the player's own lists in the recordings hold.

        A recording not read before takes some hundredths of a second, in a thread of its own.
        Before each it is asked whether a game started; what was read until then is kept.

        Args:
            questions: Says whether the catch-up may go on.
            known_games: Told of the games.

        Raises:
            _CutShortError: A stop is requested, or a game runs.
            OSError: What was learned could not be written down.
        """
        raw_recordings = await asyncio.to_thread(_raw_recordings, self.recordings_directory)
        unread_recordings = await asyncio.to_thread(known_games.recordings_to_read, raw_recordings)
        try:
            for recording_path in unread_recordings:
                await questions.raise_if_cut_short()
                await asyncio.to_thread(known_games.read_recording, recording_path)
        finally:
            await asyncio.to_thread(known_games.save)

    async def _listed_games(
        self,
        catch_up: _CatchUp,
        questions: _Questions,
        known_games: KnownGames | None,
        recorded: _RecordedGames,
    ) -> list[ListedGame]:
        """Read the client's list of games page by page, and remember each game in it.

        The reading ends at a page that brings no new game, at one whose games are all older than
        the search goes back, or once more games are missed than are fetched at once. A game is
        remembered before anything else is asked: whatever keeps it from being fetched now, it can
        be asked for by its id when the list holds it no more.

        Args:
            catch_up: Told how far the list goes back.
            questions: Asks the client.
            known_games: Told of each game listed; None when it is not known whose they are.
            recorded: Which games were recorded.

        Returns:
            The games listed; none when the client gave no list of games.

        Raises:
            _CutShortError: Nothing more can be asked now.
            OSError: The games could not be written down.
        """
        since = catch_up.since
        player_name = (
            CURRENT_SUMMONER_NAME
            if known_games is None
            else urllib.parse.quote(known_games.puuid, safe="")
        )
        games_by_id: dict[int, ListedGame] = {}
        missed_count = 0
        given_count = 0
        while missed_count <= MOST_GAMES_AT_ONCE:
            page = await questions.ask(
                HISTORY_PAGE_PATH_TEMPLATE.format(
                    player=player_name,
                    first_index=given_count,
                    last_index=given_count + GAMES_A_PAGE,
                )
            )
            games = games_on_page(page)
            catch_up.is_page_missing = games is None
            new_games = [game for game in games or [] if game.game_id not in games_by_id]
            if not new_games:
                earliest_at = min((game.created_at for game in games_by_id.values()), default=since)
                catch_up.earliest_listed_at = earliest_at if earliest_at > since else None
                break
            if known_games is not None:
                await asyncio.to_thread(known_games.remember, new_games)
            given_count += len(entries_on_page(page) or [])
            catch_up.unread_count += unread_game_count(page, since)
            games_by_id.update((game.game_id, game) for game in new_games)
            missed_count = len(
                _neither_recorded_nor_fetched(list(games_by_id.values()), recorded, catch_up)
            )
            if all(game.created_at < since for game in new_games):
                break
        return list(games_by_id.values())

    async def _keep_with_timeline(
        self, questions: _Questions, game_to_fetch: _GameToFetch, details: tuple[str, JsonValue]
    ) -> bool:
        """Ask for a game's timeline, and keep the game, without it once it was asked for enough.

        Args:
            questions: Asks the client.
            game_to_fetch: The game.
            details: The path of the game's own answer, and that answer.

        Returns:
            Whether the game was kept; if not, it is left for the next time.

        Raises:
            _CutShortError: Nothing more can be asked now.
            OSError: The game could not be written.
        """
        game = game_to_fetch.game
        timeline_path = TIMELINE_PATH_TEMPLATE.format(game_id=game.game_id)
        timeline = await questions.ask(timeline_path)
        has_timeline = isinstance(timeline, dict) and isinstance(timeline.get("frames"), list)
        if not has_timeline:
            is_refused = questions.client.last_status in HAS_NONE_STATUSES
            log_now = await asyncio.to_thread(
                self._note_not_given,
                game_to_fetch.name_in_log,
                GameNotGiven(without_timeline=1, timeline_refused=int(is_refused)),
            )
            not_given = log_now.not_given[game_to_fetch.name_in_log]
            if (
                not_given.timeline_refused < REFUSALS_OF_A_TIMELINE
                and not_given.without_timeline < MOST_TRIES_FOR_A_TIMELINE
            ):
                return False
        answers = [details, (timeline_path, timeline)] if has_timeline else [details]
        await asyncio.to_thread(
            write_missed_game, self.missed_directory, game, answers, self.clock()
        )
        logger.info(
            "fetched %s from the match history%s",
            missed_game_stem(game),
            "" if has_timeline else " without its timeline, which did not come",
        )
        return True

    def _start_of_the_search(self) -> datetime.datetime:
        """Return since when games are looked for: the first recording, or the first search.

        A player who had no recording when games were first looked for has none fetched from
        before then; that time is written down, for the next start of the app.

        Returns:
            The time.

        Raises:
            OSError: It could not be written down.
        """
        log_path = self.missed_directory / CATCH_UP_LOG_NAME
        catch_up_log = _read_catch_up_log(log_path)
        known_starts = recorded_starts(self.recordings_directory)
        if catch_up_log.looked_since is not None:
            return min([catch_up_log.looked_since, *known_starts])
        if known_starts:
            return known_starts[0]
        first_look_at = self.clock()
        _write_catch_up_log(
            log_path, catch_up_log.model_copy(update={"looked_since": first_look_at})
        )
        return first_look_at

    def _note_not_given(self, name_in_log: str, not_given_now: GameNotGiven) -> CatchUpLog:
        """Count what the client did not give of a game, for the next start of the app too.

        Args:
            name_in_log: The name the game's tries are counted under.
            not_given_now: What it did not give this time.

        Returns:
            The log, which says how often it did not, by this start of the app or an earlier one,
            now included.

        Raises:
            OSError: It could not be written down.
        """
        log_path = self.missed_directory / CATCH_UP_LOG_NAME
        catch_up_log = _read_catch_up_log(log_path)
        before = catch_up_log.not_given.get(name_in_log, GameNotGiven())
        not_given = GameNotGiven(
            without_details=before.without_details + not_given_now.without_details,
            without_timeline=before.without_timeline + not_given_now.without_timeline,
            timeline_refused=before.timeline_refused + not_given_now.timeline_refused,
        )
        log_now = catch_up_log.model_copy(
            update={"not_given": {**catch_up_log.not_given, name_in_log: not_given}}
        )
        _write_catch_up_log(log_path, log_now)
        return log_now

    def _plan_next_try(self, catch_up: _CatchUp, end: _End) -> None:
        """Say when the same client is asked again: ever later while nothing more comes.

        Args:
            catch_up: How far the catch-up came.
            end: How it ended.
        """
        if catch_up.fetched_count:
            self._wait_seconds = 0.0
        first_wait_seconds = {
            _End.NO_HISTORY: self.timings.soon_again_seconds,
            _End.PLAYER_UNKNOWN: self.timings.soon_again_seconds,
            _End.INCOMPLETE: self.timings.later_again_seconds,
            _End.NOT_WRITTEN: self.timings.later_again_seconds,
        }.get(end)
        if first_wait_seconds is None:
            return
        self._wait_seconds = min(
            max(self._wait_seconds * 2, first_wait_seconds), self.timings.longest_wait_seconds
        )
        self._next_try_at_seconds = asyncio.get_running_loop().time() + self._wait_seconds

    def _note_end(self, catch_up: _CatchUp, end: _End) -> None:
        """Say on the status page how a catch-up went.

        Args:
            catch_up: How far it came.
            end: How it ended.
        """
        if end in {_End.STOP_REQUESTED, _End.NOT_WRITTEN}:
            # The engine is on its way out; what could not be written was said with its reason.
            return
        if end is _End.NO_HISTORY:
            self._note(
                "waiting", "The League client did not give your match history: asked again later"
            )
            return
        if not catch_up.is_history_read:
            # A crashed client's lockfile stays, and is tried every minute: what was said of the
            # games still to fetch holds.
            if end is not self._last_end:
                self._note(
                    "waiting",
                    "Looked for after this game"
                    if end is _End.GAME_STARTED
                    else "Looked for once the League client runs again",
                )
            return
        fetched_count = len(catch_up.fetched_before) + catch_up.fetched_count
        left_count = catch_up.to_fetch_count - catch_up.fetched_count
        if catch_up.is_capped:
            listed_text = (
                f"Fetched {games_text(fetched_count)} played without the app; no more than "
                f"{MOST_GAMES_AT_ONCE} are fetched at once, and the others come later"
            )
        elif left_count:
            listed_text = _left_text(fetched_count, left_count, end)
        else:
            listed_text = _caught_up_text(catch_up, fetched_count, self.clock())
        detail = listed_text + _older_games_text(catch_up, end)
        if catch_up.unread_count:
            unread_games = games_text(catch_up.unread_count)
            self._note(
                "problem", f"{detail}; {unread_games} in the League client's list could not be read"
            )
        else:
            self._note("ok" if end is _End.FINISHED else "waiting", detail)

    def _note_not_written(self, error: OSError) -> None:
        """Say that the folder of the fetched games could not be written to.

        Args:
            error: What the system answered.
        """
        reason = (
            "the disk is full" if error.errno in DISK_FULL_ERROR_NUMBERS else type(error).__name__
        )
        self._note(
            "problem", f"Could not write to the missed games' folder ({reason}): tried again later"
        )

    def _note(self, state: PartState, detail: str) -> None:
        """Say how the missed games stand on the status page, and in the log, once.

        Args:
            state: The part's state.
            detail: What to say; it names no player.
        """
        if detail == self._last_detail:
            return
        self._last_detail = detail
        logger.info("missed games: %s", detail)
        self.status.set_part("missed", state, detail)


def _neither_recorded_nor_fetched(
    games: Sequence[ListedGame], recorded: _RecordedGames, catch_up: _CatchUp
) -> list[ListedGame]:
    """Return the games that no recording was made of, and that were not fetched before.

    Args:
        games: The player's games.
        recorded: Which games were recorded.
        catch_up: Since when games are looked for, and which were fetched before.

    Returns:
        The missed games, the earliest first.
    """
    return [
        game
        for game in missed_games(games, recorded.starts, catch_up.since, recorded.game_ids)
        if missed_game_stem(game) not in catch_up.fetched_before
    ]


def _in_the_order_to_ask(
    missed: Sequence[_GameToFetch], catch_up_log: CatchUpLog
) -> list[_GameToFetch]:
    """Return the missed games in the order to ask for them.

    Those the client lists come before those known by their ids alone, which it may have no more,
    and the latest first: were the client to give the details of old games no more, though it
    lists them, the old ones would be refused in a row and hold up the others. One that did not
    come before is asked for after those that did so less often, so that each has its turn.

    Args:
        missed: The missed games.
        catch_up_log: Says how often each did not come.

    Returns:
        The games.
    """

    def turn_of(game_to_fetch: _GameToFetch) -> tuple[bool, int, int]:
        """Return what puts a game before another: the smaller goes first.

        Args:
            game_to_fetch: The game.

        Returns:
            Whether the client lists it no more, then how often it did not come, then its
            creation, the latest smallest.
        """
        not_given = catch_up_log.not_given.get(game_to_fetch.name_in_log, GameNotGiven())
        return (
            not game_to_fetch.is_listed,
            not_given.without_details + not_given.without_timeline,
            -game_to_fetch.game.created_milliseconds,
        )

    return sorted(missed, key=turn_of)


def _is_whole_game(details: JsonValue, game: ListedGame) -> bool:
    """Return whether an answer is a missed game's own, with its players.

    Args:
        details: The client's answer, or None when there was none.
        game: The game asked for.

    Returns:
        Whether it is.
    """
    return (
        isinstance(details, dict)
        and details.get("gameId") == game.game_id
        and isinstance(details.get("participants"), list)
        and bool(details["participants"])
    )


def _last_answer_text(client: LeagueClient) -> str:
    """Say what kind of answer the client's last was, for the log.

    Args:
        client: The League client.

    Returns:
        Its HTTP status, or that there was none; nothing of what it holds.
    """
    return "no answer" if client.last_status is None else f"HTTP {client.last_status}"


def _left_text(fetched_count: int, left_count: int, end: _End) -> str:
    """Say how many games were fetched, and when the others are.

    Args:
        fetched_count: The games fetched so far.
        left_count: The games left.
        end: Why they are left.

    Returns:
        The line for the status page.
    """
    left_games = (
        f"{left_count} more"
        if fetched_count
        else f"{games_text(left_count)} played without the app"
    )
    verb = "is" if left_count == 1 else "are"
    if end is _End.GAME_STARTED:
        left_text = f"{left_games} {verb} fetched after this game"
    elif end is _End.CLIENT_GONE:
        left_text = f"{left_games} {verb} fetched once the League client runs again"
    else:
        left_text = f"the League client did not give {left_games}: asked for again later"
    if fetched_count:
        return f"Fetched {games_text(fetched_count)} played without the app; {left_text}"
    return left_text[0].upper() + left_text[1:]


def _older_games_text(catch_up: _CatchUp, end: _End) -> str:
    """Say what is to be known of the games older than the client's list, if anything is.

    Args:
        catch_up: The catch-up.
        end: How it ended; of one cut short nothing is said, for it goes on.

    Returns:
        What to put after the line for the status page, or nothing.
    """
    if end not in {_End.FINISHED, _End.INCOMPLETE, _End.PLAYER_UNKNOWN}:
        return ""
    if catch_up.is_older_unasked:
        return "; older games are not asked for, as the client does not say who is signed in" + (
            ": asked again later" if end is _End.PLAYER_UNKNOWN else ""
        )
    if catch_up.given_up_count == 1:
        return "; 1 older game asked for by its id did not come, and is asked for no more"
    if catch_up.given_up_count:
        return (
            f"; {catch_up.given_up_count} older games asked for by their ids did not come, and"
            " are asked for no more"
        )
    return ""


def _caught_up_text(catch_up: _CatchUp, fetched_count: int, now: datetime.datetime) -> str:
    """Say that no missed game is left to fetch, of those the client lists.

    Args:
        catch_up: The catch-up.
        fetched_count: The games fetched, by every catch-up so far.
        now: The time now.

    Returns:
        The line for the status page.
    """
    if fetched_count:
        games_words = f"Fetched {games_text(fetched_count)}"
    else:
        # Of a game that could not be read, it is not known whether it was one; one that was given
        # up was.
        is_any_left_out = catch_up.unread_count or catch_up.given_up_count
        games_words = "Fetched no game" if is_any_left_out else "No game was"
    limit_text = (
        "; the League client lists no game before " + _day_text(catch_up.earliest_listed_at, now)
        if catch_up.earliest_listed_at is not None
        else ""
    )
    return (
        f"{games_words} played without the app since {_day_text(catch_up.since, now)}{limit_text}"
        + (": asked again later" if catch_up.is_page_missing else "")
    )


def _day_text(moment: datetime.datetime, now: datetime.datetime) -> str:
    """Return the day of a moment as a person says it, where this machine is.

    Args:
        moment: The moment.
        now: The time now, whose year is not said.

    Returns:
        The day, such as "28 October", or "28 October 2025" in another year.
    """
    local_moment = moment.astimezone()
    year_text = "" if local_moment.year == now.astimezone().year else f" {local_moment.year}"
    return f"{local_moment.day} {local_moment:%B}{year_text}"


def _read_catch_up_log(log_path: Path) -> CatchUpLog:
    """Return what the last start of the app left, empty when there is none or it cannot be read.

    Args:
        log_path: The log.

    Returns:
        The log.
    """
    try:
        return CatchUpLog.model_validate_json(log_path.read_text())
    except (OSError, ValueError):
        return CatchUpLog()


def _write_catch_up_log(log_path: Path, catch_up_log: CatchUpLog) -> None:
    """Write the log, whole or not at all.

    Args:
        log_path: The log.
        catch_up_log: What it holds.

    Raises:
        OSError: It cannot be written.
    """
    write_whole(log_path, json.dumps(catch_up_log.model_dump(mode="json")) + "\n")
