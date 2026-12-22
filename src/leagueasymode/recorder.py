"""Record games: wait for one, keep every answer of the game's API and what the League client knows.

At the start of a game the League client is asked for the game's id and for this patch's game data
(items, champions, summoner spells, runes), so that a recording can be replayed and scored on its
own later. After the game it is asked for the match timeline, which the client fetches from Riot
some time after the game ends: that is the ground truth every estimator is scored against.
"""

import asyncio
import datetime
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from leagueasymode import __version__
from leagueasymode.engine_status import (
    FIRST_DETAILS,
    PartKey,
    PartState,
    StatusBoard,
    duration_text,
)
from leagueasymode.game_api import GameApiClient
from leagueasymode.game_state import champion_alias_of
from leagueasymode.league_client import (
    GAMEFLOW_SESSION_PATH,
    ClientConnector,
    LeagueClient,
    game_id_of,
)
from leagueasymode.patch_data import CHAMPION_SUMMARY_PATH, GAME_VERSION_PATH, ITEMS_PATH
from leagueasymode.player_intel import (
    DEFAULT_PAUSE_SECONDS,
    LOOKUP_RULES,
    MATCH_HISTORY_PATH_TEMPLATE,
    RANKED_STATS_PATH_TEMPLATE,
    LookupRules,
    puuids_in_game,
    recent_games_of,
    timeline_paths,
)
from leagueasymode.recording.file_format import PLAIN_SUFFIX, RecordingFormatError
from leagueasymode.recording.recorder_lock import only_recorder_of
from leagueasymode.recording.writer import DEFAULT_KEYFRAME_INTERVAL_SECONDS, RecordingWriter

# This patch's game data, as the client serves it. A path the client does not have is skipped.
STATIC_CLIENT_PATHS: Final = (
    GAME_VERSION_PATH,
    ITEMS_PATH,
    CHAMPION_SUMMARY_PATH,
    "/lol-game-data/assets/v1/summoner-spells.json",
    "/lol-game-data/assets/v1/perks.json",
    "/lol-game-data/assets/v1/perkstyles.json",
)
CHAMPION_DETAILS_PATH_TEMPLATE: Final = "/lol-game-data/assets/v1/champions/{champion_id}.json"
TIMELINE_PATH_TEMPLATE: Final = "/lol-match-history/v1/game-timelines/{game_id}"
GAME_DETAILS_PATH_TEMPLATE: Final = "/lol-match-history/v1/games/{game_id}"
END_OF_GAME_STATS_PATH: Final = "/lol-end-of-game/v1/eog-stats-block"
GAME_END_EVENT_NAME: Final = "GameEnd"
# The game keeps answering on the victory screen; this is long enough to see it out.
POST_GAME_RECORDING_SECONDS: Final = 30.0

REASON_GAME_ENDED: Final = "game ended"
REASON_GAME_STOPPED_ANSWERING: Final = "the game stopped answering"
REASON_RECORDING_STOPPED: Final = "recording stopped"
REASON_RECORDING_CANCELLED: Final = "recording cancelled"
REASON_RECORDING_FAILED: Final = "recording failed"

ANOTHER_ENGINE_RECORDS_TEXT: Final = (
    "Not recording: another engine records the games to this folder; "
    "this one goes on once that one stops"
)

# Given a recording once it is closed, to score it or show it.
type RecordingHandler = Callable[[Path], Awaitable[None]]
# Given the end-of-game stats as soon as they come, before the timeline (phase 11.7).
type EndOfGameHandler = Callable[[JsonValue], Awaitable[None]]
# Told of an error that stops no job: where it happened, in words, and the error.
type ErrorHandler = Callable[[str, BaseException], None]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RecorderTimings:
    """How often the recorder asks, and how long it waits."""

    poll_interval_seconds: float = 0.5
    idle_poll_interval_seconds: float = 2.0
    game_end_grace_seconds: float = 120.0
    timeline_wait_seconds: float = 600.0
    timeline_retry_seconds: float = 15.0
    keyframe_interval_seconds: float = DEFAULT_KEYFRAME_INTERVAL_SECONDS
    # The pause after each question about a player, to stay gentle on the client and on Riot.
    lookup_pause_seconds: float = DEFAULT_PAUSE_SECONDS
    # Which past games' timelines to record, the ones the engine's lookups read.
    lookup_rules: LookupRules = LOOKUP_RULES
    # How often the engine that records shows that it lives, and how long another one waits for
    # such a sign before it records too (`recording/recorder_lock.py`).
    sign_of_life_seconds: float = 10.0
    hung_recorder_seconds: float = 60.0


class _SharedRecording:
    """One open recording, written from more than one task, one line at a time."""

    def __init__(
        self, writer: RecordingWriter, client: LeagueClient | None, status: StatusBoard | None
    ) -> None:
        """Keep the writer and the client of one game.

        Args:
            writer: The recording's writer.
            client: The League client, or None when it is not running.
            status: Told how the recording and the timeline stand; None to tell nothing.
        """
        self.writer: Final = writer
        self.client: Final = client
        self.status: Final = status
        self.started_at_monotonic: Final = time.monotonic()
        self._lock: Final = asyncio.Lock()

    def elapsed_seconds(self) -> float:
        """Return how long ago the recording started.

        Returns:
            Seconds since the recording started.
        """
        return time.monotonic() - self.started_at_monotonic

    def note(self, key: PartKey, state: PartState, detail: str) -> None:
        """Tell the status board how a part stands, when there is one.

        Args:
            key: The part: the recording or the timeline.
            state: How it stands.
            detail: Why.
        """
        if self.status is not None:
            self.status.set_part(key, state, detail)

    async def write_snapshot(self, payload: JsonValue) -> None:
        """Write one answer of the game's API.

        Args:
            payload: The answer.
        """
        async with self._lock:
            await asyncio.to_thread(self.writer.write_snapshot, self.elapsed_seconds(), payload)

    async def write_client_resource(self, path: str, payload: JsonValue) -> None:
        """Write one answer of the League client.

        Args:
            path: The path that was asked for.
            payload: The answer.
        """
        async with self._lock:
            await asyncio.to_thread(
                self.writer.write_client_resource, self.elapsed_seconds(), path, payload
            )

    async def finish(self, reason: str) -> Path:
        """Write the last line, close the file and compress it.

        Args:
            reason: Why the recording stopped.

        Returns:
            The compressed recording's path.
        """
        async with self._lock:
            await asyncio.to_thread(self.writer.write_ended, self.elapsed_seconds(), reason)
            return await asyncio.to_thread(self.writer.close)

    async def close_after_error(self) -> None:
        """Close the recording with what it has after an error, or at least let go of it.

        A recording that can still be written gets its last line and is compressed, so it is
        sent like any other. One that cannot (a full disk) is closed as it is, which frees it
        for whatever finishes leftovers later (`writer.claimed_leftover`); an empty one, which
        not even its first line reached, is removed.
        """
        async with self._lock:
            try:
                await asyncio.to_thread(
                    self.writer.write_ended, self.elapsed_seconds(), REASON_RECORDING_FAILED
                )
                await asyncio.to_thread(self.writer.close)
            except (OSError, RecordingFormatError) as error:
                logger.warning(
                    "could not close %s after an error (%s): left as it is",
                    self.writer.plain_path.name,
                    type(error).__name__,
                )
                await asyncio.to_thread(_let_go_of, self.writer)

    async def abandon(self) -> None:
        """Close the plain file as it is, so that it can be finished later."""
        async with self._lock:
            await asyncio.to_thread(self.writer.abandon)


def _let_go_of(writer: RecordingWriter) -> None:
    """Close a recording's plain file as it is, and remove it when it holds nothing.

    Args:
        writer: The recording's writer.
    """
    writer.abandon()
    try:
        if writer.plain_path.stat().st_size == 0:
            writer.plain_path.unlink()
    except OSError:
        # Gone already, or not to be removed: nothing is lost either way.
        return


@dataclass(frozen=True)
class _GameOver:
    """A recording whose game is over, waiting for what the client gives after a game."""

    recording: _SharedRecording
    reason: str
    game_id: int | None


async def record_one_game(
    game_api: GameApiClient,
    connect_to_client: ClientConnector,
    recordings_directory: Path,
    timings: RecorderTimings,
    stop_requested: asyncio.Event | None = None,
    *,
    on_recorded: RecordingHandler | None = None,
    on_end_of_game: EndOfGameHandler | None = None,
    status: StatusBoard | None = None,
) -> Path | None:
    """Wait for a game, record it, wait for its timeline, and return the recording's path.

    Args:
        game_api: The game's API.
        connect_to_client: Finds the League client, or returns None when it is not running.
        recordings_directory: Where recordings are kept.
        timings: How often to ask and how long to wait.
        stop_requested: Set to stop: a game being recorded is closed with what it has.
        on_recorded: Given the recording once it is closed, to score it; None for nothing.
        on_end_of_game: Given the end-of-game stats as soon as they come; None for nothing.
        status: Told how the recording and the timeline stand; None to tell nothing.

    Returns:
        The recording's path, or None when the stop came before any game.
    """
    stop_event = stop_requested if stop_requested is not None else asyncio.Event()
    game_over = await _record_until_game_over(
        game_api, connect_to_client, recordings_directory, timings, stop_event, status=status
    )
    if game_over is None:
        return None
    return await _finish_after_game(game_over, timings, stop_event, on_recorded, on_end_of_game)


async def record_games(
    game_api: GameApiClient,
    connect_to_client: ClientConnector,
    recordings_directory: Path,
    timings: RecorderTimings,
    stop_requested: asyncio.Event,
    *,
    on_recorded: RecordingHandler | None = None,
    on_end_of_game: EndOfGameHandler | None = None,
    status: StatusBoard | None = None,
    on_error: ErrorHandler | None = None,
) -> list[Path]:
    """Record every game until stopped; a game's timeline is waited for while the next is awaited.

    A failure after a game is over (while waiting for its timeline, or closing its recording)
    is shown and reported when it happens and stops nothing: the next game is recorded all the
    same, and the recording left open is finished later.

    Of the engines on one folder only one records: any other waits here until that one stops, and
    says so on its status page. Its turn comes once that one, asked to stop, takes no more of
    the game, not after the scores that one then still works out.

    Args:
        game_api: The game's API.
        connect_to_client: Finds the League client, or returns None when it is not running.
        recordings_directory: Where recordings are kept.
        timings: How often to ask and how long to wait.
        stop_requested: Set to stop.
        on_recorded: Given each recording once it is closed, to score it; None for nothing.
        on_end_of_game: Given each game's end-of-game stats as soon as they come, for a quick
            case before the timeline; None for nothing.
        status: Told how the recording and the timeline stand; None to tell nothing.
        on_error: Told of a failure after a game is over; None to log it only.

    Returns:
        The paths of the recordings made and closed.
    """
    finishing_tasks: list[asyncio.Task[Path | None]] = []

    def note_waiting(is_waiting: bool) -> None:
        """Say whether another engine records in this one's place.

        Args:
            is_waiting: Whether it does, or has stopped.
        """
        if status is not None:
            status.set_part(
                "recording",
                "waiting",
                ANOTHER_ENGINE_RECORDS_TEXT if is_waiting else FIRST_DETAILS["recording"],
            )

    async with only_recorder_of(
        recordings_directory,
        stop_requested,
        check_interval_seconds=timings.idle_poll_interval_seconds,
        sign_of_life_seconds=timings.sign_of_life_seconds,
        hung_recorder_seconds=timings.hung_recorder_seconds,
        note_waiting=note_waiting,
    ):
        while not stop_requested.is_set():
            game_over = await _record_until_game_over(
                game_api,
                connect_to_client,
                recordings_directory,
                timings,
                stop_requested,
                status=status,
            )
            if game_over is None:
                break
            finishing_tasks.append(
                asyncio.create_task(
                    _finish_and_tell_of_a_failure(
                        game_over,
                        timings,
                        stop_requested,
                        on_recorded=on_recorded,
                        on_end_of_game=on_end_of_game,
                        on_error=on_error,
                    )
                )
            )
    finished_paths = await asyncio.gather(*finishing_tasks)
    return [recording_path for recording_path in finished_paths if recording_path is not None]


async def _finish_and_tell_of_a_failure(
    game_over: _GameOver,
    timings: RecorderTimings,
    stop_requested: asyncio.Event,
    *,
    on_recorded: RecordingHandler | None,
    on_end_of_game: EndOfGameHandler | None,
    on_error: ErrorHandler | None,
) -> Path | None:
    """Finish a game's recording after the game; a failure is shown at once and stops nothing.

    The task this runs in is looked at again only when the recorder stops, so an error raised
    here would show hours later, the status meanwhile saying nothing went wrong.

    Args:
        game_over: The finished game's recording.
        timings: How long to wait for the timeline, and how often to ask.
        stop_requested: Set to stop waiting for the timeline.
        on_recorded: Given the closed recording.
        on_end_of_game: Given the end-of-game stats when they come.
        on_error: Told of the failure; None to log it only.

    Returns:
        The compressed recording's path, or None when it could not be closed.
    """
    recording = game_over.recording
    try:
        return await _finish_after_game(
            game_over, timings, stop_requested, on_recorded, on_end_of_game
        )
    except Exception as error:
        # One game's failure must not wait for the recorder's stop, nor end the other games'.
        await recording.abandon()
        recording.note(
            "recording",
            "problem",
            f"Could not close {recording.writer.plain_path.name} ({type(error).__name__}): "
            "it is closed later",
        )
        if on_error is not None:
            on_error("closing a recording", error)
        else:
            logger.exception("could not close %s", recording.writer.plain_path.name)
        return None


async def _record_until_game_over(
    game_api: GameApiClient,
    connect_to_client: ClientConnector,
    recordings_directory: Path,
    timings: RecorderTimings,
    stop_requested: asyncio.Event,
    *,
    status: StatusBoard | None,
) -> _GameOver | None:
    """Wait for a game and record it until it is over or a stop is requested.

    Args:
        game_api: The game's API.
        connect_to_client: Finds the League client.
        recordings_directory: Where recordings are kept.
        timings: How often to ask and how long to wait.
        stop_requested: Set to stop.
        status: Told how the recording stands; None to tell nothing.

    Returns:
        The finished game's recording, still open, or None when the stop came before any game.
    """
    first_payload = await _wait_for_game(game_api, timings, stop_requested)
    if first_payload is None:
        return None
    client = await connect_to_client()
    started_at = datetime.datetime.now(datetime.UTC)
    recording_path = await asyncio.to_thread(_new_recording_path, recordings_directory, started_at)
    writer = RecordingWriter(recording_path, timings.keyframe_interval_seconds)
    recording = _SharedRecording(writer, client, status)
    try:
        return await _record_open_game(
            game_api,
            recording,
            first_payload,
            started_at=started_at,
            timings=timings,
            stop_requested=stop_requested,
        )
    except asyncio.CancelledError:
        await recording.finish(REASON_RECORDING_CANCELLED)
        raise
    except Exception as error:
        # Said first, so that nothing the closing runs into can leave "Recording this game".
        recording.note(
            "recording",
            "problem",
            f"Recording {recording_path.name} stopped on an error ({type(error).__name__}); "
            "it starts again by itself",
        )
        # Whatever starts the recorder again finds this recording closed, not held open.
        await recording.close_after_error()
        raise


async def _record_open_game(
    game_api: GameApiClient,
    recording: _SharedRecording,
    first_payload: JsonValue,
    *,
    started_at: datetime.datetime,
    timings: RecorderTimings,
    stop_requested: asyncio.Event,
) -> _GameOver:
    """Write a game into its open recording until the game is over or a stop is requested.

    Args:
        game_api: The game's API.
        recording: The open recording, nothing written to it yet.
        first_payload: The game's first answer.
        started_at: When the recording started.
        timings: How often to ask and how long to wait.
        stop_requested: Set to stop.

    Returns:
        The finished game's recording, still open.
    """
    await asyncio.to_thread(
        recording.writer.write_started, started_at, __version__, timings.poll_interval_seconds
    )
    logger.info("recording a game to %s", recording.writer.plain_path)
    recording.note("recording", "ok", f"Recording this game to {recording.writer.plain_path.name}")
    await recording.write_snapshot(first_payload)
    start_task = asyncio.create_task(
        _record_client_data_at_start(recording, first_payload, timings, stop_requested)
    )
    try:
        reason = await _record_snapshots(
            game_api, recording, first_payload, timings, stop_requested
        )
        game_id = await start_task
    finally:
        # Done already unless the game's recording stopped on an error or was cancelled.
        start_task.cancel()
    return _GameOver(recording=recording, reason=reason, game_id=game_id)


async def _wait_for_game(
    game_api: GameApiClient, timings: RecorderTimings, stop_requested: asyncio.Event
) -> JsonValue | None:
    """Ask the game's API until a game that has not ended answers.

    A game that has ended and still answers is its victory screen, which the recording of that
    game has seen out for `POST_GAME_RECORDING_SECONDS`: it is not another game, however long it
    stays up, and starts no recording.

    Args:
        game_api: The game's API.
        timings: How often to ask while no game runs.
        stop_requested: Set to stop waiting.

    Returns:
        The first answer of the game, or None when the stop came first.
    """
    while not stop_requested.is_set():
        payload = await game_api.fetch_all_game_data()
        is_game_answer = isinstance(payload, dict) and isinstance(payload.get("gameData"), dict)
        if is_game_answer and not _has_game_ended(payload):
            return payload
        await _sleep_unless_stopped(timings.idle_poll_interval_seconds, stop_requested)
    return None


async def _record_snapshots(
    game_api: GameApiClient,
    recording: _SharedRecording,
    first_payload: JsonValue,
    timings: RecorderTimings,
    stop_requested: asyncio.Event,
) -> str:
    """Write every answer of the game until the game is over or a stop is requested.

    Args:
        game_api: The game's API.
        recording: The open recording.
        first_payload: The answer already written.
        timings: How often to ask, and how long a silent game is waited for.
        stop_requested: Set to stop.

    Returns:
        Why the recording of snapshots stopped.
    """
    last_answer_at_seconds = recording.elapsed_seconds()
    game_end_seen_at_seconds: float | None = (
        last_answer_at_seconds if _has_game_ended(first_payload) else None
    )
    while True:
        await _sleep_unless_stopped(timings.poll_interval_seconds, stop_requested)
        if stop_requested.is_set():
            return REASON_RECORDING_STOPPED
        payload = await game_api.fetch_all_game_data()
        now_seconds = recording.elapsed_seconds()
        if game_end_seen_at_seconds is not None and (
            payload is None or now_seconds - game_end_seen_at_seconds >= POST_GAME_RECORDING_SECONDS
        ):
            return REASON_GAME_ENDED
        if payload is None:
            if now_seconds - last_answer_at_seconds >= timings.game_end_grace_seconds:
                return REASON_GAME_STOPPED_ANSWERING
            continue
        await recording.write_snapshot(payload)
        last_answer_at_seconds = now_seconds
        if game_end_seen_at_seconds is None and _has_game_ended(payload):
            game_end_seen_at_seconds = now_seconds


async def _record_client_data_at_start(
    recording: _SharedRecording,
    first_payload: JsonValue,
    timings: RecorderTimings,
    stop_requested: asyncio.Event,
) -> int | None:
    """Write what the League client knows at the start of a game, and return the game's id.

    That is the gameflow session, the patch's data, each champion's details, and each player's
    ranked stats and recent games, and their newest games' timelines (and a likely jungler's
    jungle games'): the answers the engine's loading-screen intel reads. All of it can take most
    of a minute, so once a stop is requested nothing more is asked for: the engine closes the
    recording and exits, and the app's next one does not record the same game beside it.

    Args:
        recording: The open recording.
        first_payload: The game's first answer, which names the champions in the game.
        timings: The pause after each question about a player, and which past games' timelines
            to ask for.
        stop_requested: Set to stop asking.

    Returns:
        The game's id, or None when the client is not running or does not say, or the stop came
        before it was asked.
    """
    client = recording.client
    if client is None:
        return None

    async def ask(path: str) -> JsonValue | None:
        """Record one resource of the client, unless a stop is requested.

        The question a stop comes upon is seen out, 5 seconds at most: cancelling it could cut
        its answer's line, being written in another thread, or the engine's own share of it.

        Args:
            path: The resource's path.

        Returns:
            The resource, or None when the client did not give it or was not asked.
        """
        if stop_requested.is_set():
            return None
        return await _record_client_resource(recording, client, path)

    session = await ask(GAMEFLOW_SESSION_PATH)
    static_resources = {path: await ask(path) for path in STATIC_CLIENT_PATHS}
    for champion_id in _champion_ids_in_game(
        static_resources[CHAMPION_SUMMARY_PATH], first_payload, session
    ):
        await ask(CHAMPION_DETAILS_PATH_TEMPLATE.format(champion_id=champion_id))
    for puuid in puuids_in_game(session):
        await ask(RANKED_STATS_PATH_TEMPLATE.format(puuid=puuid))
        await _sleep_unless_stopped(timings.lookup_pause_seconds, stop_requested)
        history = await ask(MATCH_HISTORY_PATH_TEMPLATE.format(puuid=puuid))
        await _sleep_unless_stopped(timings.lookup_pause_seconds, stop_requested)
        for timeline_path in timeline_paths(recent_games_of(history, puuid), timings.lookup_rules):
            await ask(timeline_path)
            await _sleep_unless_stopped(timings.lookup_pause_seconds, stop_requested)
    return game_id_of(session)


async def _finish_after_game(
    game_over: _GameOver,
    timings: RecorderTimings,
    stop_requested: asyncio.Event,
    on_recorded: RecordingHandler | None,
    on_end_of_game: EndOfGameHandler | None = None,
) -> Path:
    """Write what the League client gives after a game, close the recording, and hand it on.

    Args:
        game_over: The finished game's recording.
        timings: How long to wait for the timeline, and how often to ask.
        stop_requested: Set to stop waiting for the timeline.
        on_recorded: Given the closed recording; a failure in it is logged, and the recording
            stays as it is.
        on_end_of_game: Given the end-of-game stats when they come; a failure in it is logged.

    Returns:
        The compressed recording's path.
    """
    recording = game_over.recording
    client = recording.client
    is_worth_waiting = game_over.reason in {REASON_GAME_ENDED, REASON_GAME_STOPPED_ANSWERING}
    if client is None:
        recording.note(
            "timeline",
            "problem",
            "Not asked for: the League client was not found when the game started",
        )
    elif not is_worth_waiting:
        recording.note(
            "timeline", "waiting", "Not asked for: the recording stopped before the game ended"
        )
    elif game_over.game_id is None:
        recording.note(
            "timeline", "problem", "Not asked for: the League client did not give the game's id"
        )
    else:
        end_of_game_stats = await _record_client_resource(recording, client, END_OF_GAME_STATS_PATH)
        if end_of_game_stats is not None and on_end_of_game is not None:
            try:
                await on_end_of_game(end_of_game_stats)
            except Exception:
                logger.exception("could not use the end-of-game stats")
        recording.note(
            "timeline", "waiting", "Asking the League client for the last game's timeline"
        )
        has_timeline = await _wait_for_timeline(
            recording, client, game_over.game_id, timings, stop_requested
        )
        if has_timeline:
            recording.note("timeline", "ok", "Saved the timeline of the last game")
        else:
            recording.note(
                "timeline",
                "problem",
                "The timeline of the last game did not come within "
                f"{duration_text(timings.timeline_wait_seconds)}; the game is scored without it",
            )
    recording_path = await recording.finish(game_over.reason)
    logger.info("recorded a game: %s (%s)", recording_path, game_over.reason)
    recording.note("recording", "ok", f"Recorded {recording_path.name} ({game_over.reason})")
    if on_recorded is not None:
        try:
            await on_recorded(recording_path)
        except Exception:
            logger.exception("could not use the recording %s once closed", recording_path.name)
    return recording_path


async def _wait_for_timeline(
    recording: _SharedRecording,
    client: LeagueClient,
    game_id: int,
    timings: RecorderTimings,
    stop_requested: asyncio.Event,
) -> bool:
    """Ask the client for the match timeline until it has it, then for the game's details.

    Args:
        recording: The open recording.
        client: The League client.
        game_id: The game's id.
        timings: How long to wait, and how often to ask.
        stop_requested: Set to stop waiting.

    Returns:
        Whether the timeline came.
    """
    deadline_seconds = recording.elapsed_seconds() + timings.timeline_wait_seconds
    timeline_path = TIMELINE_PATH_TEMPLATE.format(game_id=game_id)
    while not stop_requested.is_set() and recording.elapsed_seconds() < deadline_seconds:
        timeline = await _record_client_resource(recording, client, timeline_path)
        if timeline is not None:
            await _record_client_resource(
                recording, client, GAME_DETAILS_PATH_TEMPLATE.format(game_id=game_id)
            )
            logger.info("saved the match timeline of game %d", game_id)
            return True
        await _sleep_unless_stopped(timings.timeline_retry_seconds, stop_requested)
    logger.warning("the match timeline of game %d did not come; recording without it", game_id)
    return False


async def _record_client_resource(
    recording: _SharedRecording, client: LeagueClient, path: str
) -> JsonValue | None:
    """Ask the client for one resource and write it when there is one.

    Args:
        recording: The open recording.
        client: The League client.
        path: The resource's path.

    Returns:
        The resource, or None when the client did not give it.
    """
    payload = await client.get_json(path)
    if payload is not None:
        await recording.write_client_resource(path, payload)
    return payload


def _has_game_ended(payload: JsonValue) -> bool:
    """Return whether an answer of the game's API holds the GameEnd event.

    Args:
        payload: The answer.

    Returns:
        Whether the game has ended.
    """
    events = payload.get("events") if isinstance(payload, dict) else None
    event_list = events.get("Events") if isinstance(events, dict) else None
    if not isinstance(event_list, list):
        return False
    return any(
        isinstance(event, dict) and event.get("EventName") == GAME_END_EVENT_NAME
        for event in event_list
    )


def _champion_ids_in_game(
    champion_summary: JsonValue | None, first_payload: JsonValue, session: JsonValue | None
) -> list[int]:
    """Return the client's ids of the champions in a game.

    The game names a champion by its alias inside `rawChampionName`; the client's champion summary
    pairs each alias with an id. A first answer from the loading screen has no players yet (the
    owner's ARAM of 2026-10-29 18:07, audit DQ-02), so the gameflow session's teams, which give
    each champion's id, add any the scoreboard does not name.

    Args:
        champion_summary: The answer of `champion-summary.json`, or None.
        first_payload: The game's first answer.
        session: The gameflow session, or None.

    Returns:
        The ids, in the scoreboard's order then the session's, without repeats.
    """
    session_ids = _session_champion_ids(session)
    if not isinstance(champion_summary, list) or not isinstance(first_payload, dict):
        return session_ids
    id_by_alias = {
        str(champion.get("alias")).lower(): champion["id"]
        for champion in champion_summary
        if isinstance(champion, dict) and isinstance(champion.get("id"), int)
    }
    players = first_payload.get("allPlayers")
    raw_names = [
        player.get("rawChampionName")
        for player in (players if isinstance(players, list) else [])
        if isinstance(player, dict)
    ]
    aliases = [
        champion_alias_of(raw_name).lower() for raw_name in raw_names if isinstance(raw_name, str)
    ]
    champion_ids = [
        *(id_by_alias[alias] for alias in aliases if alias in id_by_alias),
        *session_ids,
    ]
    return [
        champion_id
        for position, champion_id in enumerate(champion_ids)
        if isinstance(champion_id, int) and champion_id not in champion_ids[:position]
    ]


def _session_champion_ids(session: JsonValue | None) -> list[int]:
    """Return the ids of the champions the gameflow session's two teams play.

    Args:
        session: The gameflow session, or None.

    Returns:
        The ids, team one then team two, without repeats; none for an id of 0 or less (not yet
        picked).
    """
    game_data = session.get("gameData") if isinstance(session, dict) else None
    if not isinstance(game_data, dict):
        return []
    team_ids = [
        player.get("championId")
        for team_key in ("teamOne", "teamTwo")
        for team in [game_data.get(team_key)]
        if isinstance(team, list)
        for player in team
        if isinstance(player, dict)
    ]
    champion_ids = [
        champion_id for champion_id in team_ids if isinstance(champion_id, int) and champion_id > 0
    ]
    return [
        champion_id
        for position, champion_id in enumerate(champion_ids)
        if champion_id not in champion_ids[:position]
    ]


def _new_recording_path(recordings_directory: Path, started_at: datetime.datetime) -> Path:
    """Create the directory if needed and return a recording path that is not taken.

    Args:
        recordings_directory: Where recordings are kept.
        started_at: When the recording starts, which names it.

    Returns:
        The path to write the recording to, ending in `.jsonl`.
    """
    recordings_directory.mkdir(parents=True, exist_ok=True)
    stem = f"game-{started_at:%Y-%m-%dT%H-%M-%SZ}"
    candidate_stems = [stem, *(f"{stem}-{number}" for number in range(2, 1000))]
    for candidate_stem in candidate_stems:
        candidate_path = recordings_directory / (candidate_stem + PLAIN_SUFFIX)
        if (
            not candidate_path.exists()
            and not candidate_path.with_name(candidate_path.name + ".xz").exists()
        ):
            return candidate_path
    raise FileExistsError(f"no free recording name for {stem} in {recordings_directory}")


async def _sleep_unless_stopped(seconds: float, stop_requested: asyncio.Event) -> None:
    """Wait for some seconds, or less if a stop is requested meanwhile.

    Args:
        seconds: How long to wait.
        stop_requested: Ends the wait early when set.
    """
    try:
        await asyncio.wait_for(stop_requested.wait(), timeout=seconds)
    except TimeoutError:
        return
