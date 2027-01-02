"""The `leagueasymode` command: run the overlay's engine; record, replay and anonymize games."""

import argparse
import asyncio
import datetime
import errno
import logging
import os
import signal
import sys
from collections import Counter
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from pathlib import Path
from typing import Final

import aiohttp
from aiohttp import web
from pydantic import JsonValue

from leagueasymode.accuracy_history import (
    append_game_accuracy,
    game_accuracy_of,
    history_lines,
    read_accuracy_history,
)
from leagueasymode.accuracy_thresholds import (
    MIN_GAMES_FOR_THRESHOLDS,
    load_thresholds,
    proposed_thresholds,
    save_thresholds,
    stricter_thresholds,
)
from leagueasymode.atomic_write import write_whole
from leagueasymode.build_info import build_label, engine_log_path
from leagueasymode.config import (
    REPOSITORY_ROOT,
    SETTINGS_FILES,
    SettingProblem,
    Settings,
    default_accuracy_history_path,
    default_claude_take_path,
    default_friends_path,
    default_game_trends_path,
    default_last_game_summary_path,
    default_layout_path,
    default_lessons_path,
    default_model_weights_path,
    default_patch_data_directory,
    default_preferences_path,
    default_recordings_directory,
    default_tuning_path,
    load_settings,
)
from leagueasymode.crash_reports import CRASH_REPORTS_FOLDER, ErrorReporter, keep_running
from leagueasymode.data_dragon import (
    DataDragonClient,
    PatchStats,
    PatchStatsStore,
    create_system_tls_context,
    load_patch_stats,
)
from leagueasymode.doctor import examine_recordings
from leagueasymode.engine import OverlayEngine, PatchStatsLoader, SpellPicturesLoader
from leagueasymode.engine_status import StatusBoard
from leagueasymode.finished_games import recordings_in
from leagueasymode.friends import load_friends
from leagueasymode.game_api import GameApiClient
from leagueasymode.game_summary import game_summary
from leagueasymode.game_trends import TrendsKeeper
from leagueasymode.giving_way import GaveWayError
from leagueasymode.league_client import (
    DEFAULT_LOCKFILE_PATHS,
    GAMEFLOW_SESSION_PATH,
    ClientConnector,
    LeagueClient,
    SharedAnswers,
    find_client_credentials,
    game_id_of,
)
from leagueasymode.league_settings import DEFAULT_GAME_CONFIG_PATH, read_minimap_layout
from leagueasymode.lessons import (
    BUILT_IN_TRAINED_AT,
    Lesson,
    LessonsLearned,
    learn,
    lesson_of,
)
from leagueasymode.missed_games import MISSED_GAMES_TIMINGS, MissedGamesFetcher, start_in_name
from leagueasymode.objective_rules_check import check_recorded_objectives
from leagueasymode.overlay_server import create_overlay_application
from leagueasymode.overlay_state import MinimapLayout
from leagueasymode.parent_watch import (
    STANDARD_OUTPUT_DESCRIPTOR,
    ask_for_a_stop,
    stop_when_reader_is_gone,
)
from leagueasymode.patch_data import GAME_VERSION_PATH, game_version_of
from leagueasymode.player_intel import PLAYER_LOOKUP_PATH_PREFIXES
from leagueasymode.preferences import load_layout, load_preferences
from leagueasymode.problem_report import make_problem_report
from leagueasymode.recorder import ErrorHandler, RecorderTimings, record_games
from leagueasymode.recording.anonymize import (
    AlreadyAnonymizedError,
    CopyOverSourceError,
    IdentityLeakError,
    anonymize_recording,
)
from leagueasymode.recording.file_format import (
    COMPRESSED_SUFFIX,
    PLAIN_SUFFIX,
    ClientResource,
    RecordingFormatError,
)
from leagueasymode.recording.reader import iter_recording_lines
from leagueasymode.recording.resend import (
    ResendPlan,
    missing_recordings_text,
    plan_resend,
    resend_games,
)
from leagueasymode.recording.sender import (
    MISSED_GAMES_FOLDER,
    GameSender,
    finish_interrupted_recordings,
    keychain_token,
    recording_stem,
)
from leagueasymode.recording.sending_retries import (
    RETRY_TIMINGS,
    RetryTimings,
    retry_failed_rounds,
)
from leagueasymode.refit import (
    MIN_GAMES_TO_FIT,
    ModelWeights,
    RefitResult,
    load_model_weights,
    save_model_weights,
)
from leagueasymode.replay import DEFAULT_REPLAY_PORT, RecordingReplay, create_replay_application
from leagueasymode.riot_tls import create_riot_tls_context
from leagueasymode.roast.claude_take import (
    ClaudeTake,
    find_claude_command,
    load_claude_take_settings,
)
from leagueasymode.roast.end_of_game import quick_game_roast
from leagueasymode.roast.last_game import LastGameRoast, last_game_roast, roast_path_beside
from leagueasymode.scoring import (
    RecordedGame,
    counts_toward_thresholds,
    lines_on_enemy_jungler,
    lines_on_enemy_places,
    lines_on_missing_truth,
    read_recorded_game,
    score_game,
)
from leagueasymode.self_training import (
    TRAINING_LOOK_SECONDS,
    SelfTrainer,
    TrainingFiles,
    numbers_text,
)
from leagueasymode.spell_pictures import SpellPictureStore, load_spell_pictures
from leagueasymode.tuning import (
    Tuning,
    load_tuning,
    note_tuning,
    passed_over_text,
    read_tuning_file,
    write_tuning,
)

EXIT_SUCCESS: Final = 0
EXIT_FAILURE: Final = 1
ANONYMIZED_SUFFIX: Final = "-anonymized"
LOCAL_HOST: Final = "127.0.0.1"
RUN_COMMAND: Final = "run"
# The line `leagueasymode run` prints for the macOS app, which reads the overlay's address from it.
OVERLAY_URL_ANNOUNCEMENT: Final = "LEAGUEASYMODE_OVERLAY_URL="

logger = logging.getLogger("leagueasymode")


def main(arguments: Sequence[str] | None = None) -> int:
    """Run one command.

    A setting the checks refuse fails every command but `run`, in one line that names it; `run`,
    which the macOS app starts with nobody there to read the line, goes on without it.

    Args:
        arguments: The command line without the program's name; None reads `sys.argv`.

    Returns:
        The exit code.
    """
    parser = _build_parser()
    parsed = parser.parse_args(arguments)
    loaded_settings = load_settings(SETTINGS_FILES)
    settings = loaded_settings.settings
    if loaded_settings.problems and parsed.command != RUN_COMMAND:
        problems_text = "; ".join(problem.describe() for problem in loaded_settings.problems)
        sys.stderr.write(f"leagueasymode: {problems_text}\n")
        return EXIT_FAILURE
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(message)s")
    for problem in loaded_settings.problems:
        logger.warning("%s; %s", problem.describe(), problem.consequence)
    commands: dict[str, Callable[[], int]] = {
        "score": lambda: _score(Path(parsed.recording), settings, should_keep=parsed.keep),
        "history": lambda: _history(settings, parsed.games),
        "thresholds": lambda: _thresholds(
            [Path(recording) for recording in parsed.recordings],
            settings,
            thresholds_path=Path(parsed.file),
            should_write=parsed.write,
        ),
        "fit": lambda: _fit(
            [Path(recording) for recording in parsed.recordings],
            settings,
            should_write=parsed.write,
        ),
        "tuning": lambda: _tuning(settings, should_write=parsed.write),
        "anonymize": lambda: _anonymize(
            Path(parsed.recording), Path(parsed.output) if parsed.output else None
        ),
        "doctor": lambda: _doctor(Path(parsed.recordings)),
        "resend": lambda: _resend(settings, is_confirmed=parsed.confirm),
        "objectives": lambda: _objectives(
            [Path(file_or_folder) for file_or_folder in parsed.recordings], settings
        ),
        "record": lambda: asyncio.run(
            _until_interrupted(
                lambda stop_requested: record_until_stopped(settings, stop_requested)
            )
        ),
        RUN_COMMAND: lambda: _run_and_report_a_crash(settings, loaded_settings.problems),
    }
    if parsed.command in commands:
        return commands[parsed.command]()
    try:
        replay = RecordingReplay(Path(parsed.recording), speed=parsed.speed)
    except (RecordingFormatError, OSError) as error:
        return _refuse_unreadable_recording(error)
    return asyncio.run(
        _until_interrupted(
            lambda stop_requested: _serve_replay(replay, parsed.port, stop_requested)
        )
    )


def _refuse_unreadable_recording(error: RecordingFormatError | OSError) -> int:
    """Say in one line that a file is missing, or is not a recording this version can read.

    Args:
        error: What the reader found, or the system answered; either names the file.

    Returns:
        The exit code of a failure.
    """
    reason = (
        f"{error.filename}: {error.strerror}"
        if isinstance(error, OSError) and error.filename is not None
        else str(error)
    )
    return _refuse(reason)


def _refuse(problem: str) -> int:
    """Say in one line why a command cannot do what was asked.

    Args:
        problem: Why.

    Returns:
        The exit code of a failure.
    """
    sys.stderr.write(f"leagueasymode: {problem}\n")
    return EXIT_FAILURE


async def run_overlay(
    settings: Settings,
    stop_requested: asyncio.Event,
    announce_url: Callable[[str], None],
    setting_problems: Sequence[SettingProblem] = (),
    *,
    retry_timings: RetryTimings = RETRY_TIMINGS,
) -> None:
    """Run the engine and the overlay's local server, and record games too, until stopped.

    With recording on, the games played while this did not run are fetched as well, once the
    League client is found (`missed_games.py`).

    Args:
        settings: Where the game is, which port to serve on, and whether to record.
        stop_requested: Set to stop.
        announce_url: Called once with the overlay page's address, when the server is up.
        setting_problems: The settings refused, for the status page to say why no game is sent.
        retry_timings: How long after a failed round of sending the next one starts.
    """
    # The engine and the recorder both ask about each player; they share the answers, each kept
    # until both have had it.
    shared_answers = SharedAnswers(
        PLAYER_LOOKUP_PATH_PREFIXES, sharer_count=2 if settings.record_while_running else 1
    )
    preferences_path = settings.preferences or default_preferences_path()
    layout_path = settings.layout or default_layout_path()
    status = StatusBoard()
    game_config_path = settings.league_game_config or DEFAULT_GAME_CONFIG_PATH
    minimap_layout = await asyncio.to_thread(read_minimap_layout, game_config_path)
    await asyncio.to_thread(note_league_settings, status, game_config_path, minimap_layout)
    model_weights_path = settings.model_weights or default_model_weights_path()
    model_weights = await asyncio.to_thread(load_model_weights, model_weights_path)
    status.set_part("models", "ok", numbers_text(model_weights or ModelWeights()))
    tuning_path = settings.tuning or default_tuning_path()
    tuning_file = await asyncio.to_thread(read_tuning_file, tuning_path)
    note_tuning(
        status,
        tuning_path,
        tuning_file.tuning,
        tuning_file.problem,
        tuning_file.passed_over,
    )
    reporter = ErrorReporter(_crash_reports_directory(settings), status)
    # A recording the last run stopped in the middle of is finished, and so sent like the others.
    await asyncio.to_thread(
        finish_interrupted_recordings,
        settings.recordings_directory or default_recordings_directory(),
    )
    if not settings.record_while_running:
        for part_key in ("recording", "timeline", "missed", "scoring"):
            status.set_part(part_key, "off", "Off: LEAGUEASYMODE_RECORD_WHILE_RUNNING is false")
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            _game_api(session, settings),
            settings.poll_interval_seconds,
            _client_connector(session, settings, shared_answers),
            _patch_stats_loader(session, settings),
            settings.player_lookup_pause_seconds,
            load_spell_pictures=_spell_pictures_loader(session, settings),
            minimap_layout=minimap_layout,
            model_weights=model_weights,
            preferences=await asyncio.to_thread(load_preferences, preferences_path),
            layout=await asyncio.to_thread(load_layout, layout_path),
            friends=await asyncio.to_thread(load_friends, _friends_path(settings)),
            claude_take=ClaudeTake(
                await asyncio.to_thread(load_claude_take_settings, _claude_take_path(settings)),
                command=await asyncio.to_thread(find_claude_command, settings.claude_command),
            ),
            status=status,
            tuning=tuning_file.tuning,
            on_error=reporter.report,
        )
        history_path = settings.accuracy_history or default_accuracy_history_path()
        summary_path = settings.last_game_summary or default_last_game_summary_path()
        game_sender = _game_sender(
            session, settings, status, setting_problems, is_game_running=_game_check(engine)
        )
        runner = web.AppRunner(
            create_overlay_application(
                engine,
                summary_path=summary_path,
                history_path=history_path,
                trends_keeper=await asyncio.to_thread(
                    TrendsKeeper,
                    settings.game_trends or default_game_trends_path(),
                    settings.recordings_directory or default_recordings_directory(),
                ),
                preferences_path=preferences_path,
                layout_path=layout_path,
                friends_path=_friends_path(settings),
                claude_take_path=_claude_take_path(settings),
                send_games=game_sender.send_unsent,
                make_report=_report_maker(engine, status, game_sender, settings, stop_requested),
            )
        )
        await runner.setup()
        site = web.TCPSite(runner, LOCAL_HOST, settings.overlay_port)
        await site.start()
        bound_port = runner.addresses[0][1]
        announce_url(f"http://{LOCAL_HOST}:{bound_port}/")

        scoring_patch_stats = _patch_stats_loader(session, settings)

        async def score_recorded_game(recording_path: Path) -> None:
            try:
                await after_the_game(
                    recording_path,
                    scoring_patch_stats,
                    history_path=history_path,
                    summary_path=summary_path,
                    tuning=tuning_file.tuning,
                    friend_riot_ids=engine.friends.riot_id_keys,
                    weights=_weights_played_with(engine, recording_path),
                )
            except Exception as error:
                status.set_part(
                    "scoring",
                    "problem",
                    f"Could not score {recording_path.name}: {type(error).__name__}",
                )
                raise
            finally:
                # Scored or not, the game goes to the games' repository, anonymized.
                await _send_until_stopped(game_sender, stop_requested)
            status.set_part(
                "scoring",
                "ok",
                f"Scored {recording_path.name}: the last game's window and the accuracy "
                "history are up to date",
            )

        async def record_in_background(on_error: ErrorHandler) -> None:
            await record_games(
                _game_api(session, settings),
                _client_connector(session, settings, shared_answers),
                settings.recordings_directory or default_recordings_directory(),
                RecorderTimings(
                    poll_interval_seconds=settings.poll_interval_seconds,
                    lookup_pause_seconds=settings.player_lookup_pause_seconds,
                    lookup_rules=tuning_file.tuning.lookups,
                ),
                stop_requested,
                on_recorded=score_recorded_game,
                on_end_of_game=_quick_case_keeper(summary_path, engine),
                status=status,
                on_error=on_error,
            )

        background_tasks = [
            asyncio.create_task(
                keep_running(
                    "the engine", lambda: engine.run(stop_requested), reporter, stop_requested
                )
            ),
            # The games recorded before this start, or before a token was set up, go too.
            asyncio.create_task(_send_until_stopped(game_sender, stop_requested)),
            asyncio.create_task(
                keep_running(
                    "sending the games again",
                    lambda: retry_failed_rounds(
                        game_sender,
                        lambda: _send_until_stopped(game_sender, stop_requested),
                        is_game_running=game_sender.is_game_running,
                        stop_requested=stop_requested,
                        timings=retry_timings,
                    ),
                    reporter,
                    stop_requested,
                )
            ),
        ]
        if settings.record_while_running:
            background_tasks.extend(
                [
                    asyncio.create_task(
                        keep_running(
                            "the recorder",
                            lambda: _record_and_send_after_errors(
                                record_in_background, reporter, game_sender
                            ),
                            reporter,
                            stop_requested,
                        )
                    ),
                    asyncio.create_task(
                        keep_running(
                            "the missed games",
                            _missed_games_fetching(
                                session, settings, game_sender, status, stop_requested
                            ),
                            reporter,
                            stop_requested,
                        )
                    ),
                    asyncio.create_task(
                        keep_running(
                            "the training",
                            _training_on_recorded_games(
                                settings,
                                engine,
                                scoring_patch_stats,
                                tuning_file.tuning,
                                on_error=reporter.report,
                                stop_requested=stop_requested,
                            ),
                            reporter,
                            stop_requested,
                        )
                    ),
                ]
            )
        try:
            await asyncio.gather(*background_tasks)
        finally:
            await runner.cleanup()


def _missed_games_fetching(
    session: aiohttp.ClientSession,
    settings: Settings,
    game_sender: GameSender,
    status: StatusBoard,
    stop_requested: asyncio.Event,
) -> Callable[[], Awaitable[None]]:
    """Return what fetches the games played while this did not run, until a stop is requested.

    Its fetcher is made once: started again after an error, it still knows which client it asked.

    Args:
        session: The HTTP session.
        settings: Where the recordings, the game and the client are.
        game_sender: Sends the games once some were fetched.
        status: Told how the missed games stand.
        stop_requested: Set to stop.

    Returns:
        The background task's function.
    """
    fetcher = MissedGamesFetcher(
        settings.recordings_directory or default_recordings_directory(),
        _client_connector(session, settings, is_absence_logged=False),
        _game_api(session, settings),
        send_games=lambda: _send_until_stopped(game_sender, stop_requested),
        status=status,
        timings=MISSED_GAMES_TIMINGS,
    )
    return lambda: fetcher.run(stop_requested)


def _game_check(engine: OverlayEngine) -> Callable[[], bool]:
    """Return what says whether a game is on now, which nothing in the background may slow down.

    Args:
        engine: The engine. Its state shows no game while one loads, or answers what it cannot
            read; its game API tells then.

    Returns:
        The check.
    """
    return lambda: engine.current_state.is_game_running or engine.game_api.is_something_there


def _weights_played_with(engine: OverlayEngine, recording_path: Path) -> ModelWeights:
    """Return the numbers a game was played with, which a training may have replaced since.

    Args:
        engine: The engine, which knows since when it uses which.
        recording_path: The game's recording, whose name holds when it started.

    Returns:
        The numbers.
    """
    started_at = start_in_name(recording_stem(recording_path))
    return engine.model_weights if started_at is None else engine.weights_at(started_at)


def _training_on_recorded_games(
    settings: Settings,
    engine: OverlayEngine,
    load_stats: PatchStatsLoader,
    tuning: Tuning,
    *,
    on_error: Callable[[str, Exception], None],
    stop_requested: asyncio.Event,
) -> Callable[[], Awaitable[None]]:
    """Return what trains the models on every game saved here, until a stop is requested.

    Its trainer is made once: started again after an error, it still knows what it has read.

    Args:
        settings: Where the recordings, the lessons and the weights are.
        engine: The engine, which uses the weights and holds the status board.
        load_stats: Loads a patch's stats.
        tuning: The tuning the recordings are read with.
        on_error: Told of a recording that failed in a way not foreseen.
        stop_requested: Set to stop.

    Returns:
        The background task's function.
    """

    async def read_lesson(recording_path: Path, must_give_way: Callable[[], bool]) -> Lesson | None:
        # The stats first: without them, the whole recording would be read for nothing.
        game_version = await asyncio.to_thread(_game_version_in, recording_path)
        patch_stats = await _unless_stopped(load_stats(game_version), stop_requested)
        if patch_stats is None:
            return None
        game = await asyncio.to_thread(
            read_recorded_game, recording_path, tuning, must_give_way=must_give_way
        )
        return await asyncio.to_thread(lesson_of, game, patch_stats)

    recordings_directory = settings.recordings_directory or default_recordings_directory()
    trainer = SelfTrainer(
        TrainingFiles(
            recording_folders=(recordings_directory, recordings_directory / MISSED_GAMES_FOLDER),
            lessons_path=settings.lessons or default_lessons_path(),
            weights_path=settings.model_weights or default_model_weights_path(),
        ),
        read_lesson,
        is_game_running=_game_check(engine),
        use_weights=engine.use_weights,
        on_error=on_error,
        status=engine.status,
    )
    return lambda: trainer.run(stop_requested, TRAINING_LOOK_SECONDS)


def _game_version_in(recording_path: Path) -> str | None:
    """Return the version of the game a recording is of, without reading the rest of it.

    Args:
        recording_path: The recording.

    Returns:
        The version; None when the client never gave it.

    Raises:
        OSError: The recording cannot be opened.
        RecordingFormatError: It is no recording, or is damaged before the version.
    """
    version_lines = iter_recording_lines(recording_path, holding=GAME_VERSION_PATH.encode())
    return next(
        (
            game_version_of(line.payload)
            for line in version_lines
            if isinstance(line, ClientResource) and line.path == GAME_VERSION_PATH
        ),
        None,
    )


async def _record_and_send_after_errors(
    record: Callable[[ErrorHandler], Awaitable[None]],
    reporter: ErrorReporter,
    game_sender: GameSender,
) -> None:
    """Record games, and ask for a later round of sending after each error.

    A recording that an error stopped is handed to nobody, so no round follows for its game.

    Args:
        record: Records games until stopped, given what to tell of an error that stops no job; one
            that stops it is raised, and reported by who runs this.
        reporter: Reports the errors `record` tells of.
        game_sender: Sends the games.
    """
    reason = "A recording stopped on an error"

    def report_and_ask_for_a_round(where: str, error: BaseException) -> None:
        reporter.report(where, error)
        game_sender.ask_for_another_round(reason)

    try:
        await record(report_and_ask_for_a_round)
    except Exception:
        game_sender.ask_for_another_round(reason)
        raise


async def _unless_stopped[Answer](
    request: Awaitable[Answer], stop_requested: asyncio.Event
) -> Answer:
    """Wait for an answer from the network, or for a stop, whichever comes first.

    Args:
        request: What waits for the answer; ended by a stop.
        stop_requested: Set to stop.

    Returns:
        The answer.

    Raises:
        GaveWayError: The stop came first.
    """
    answer = asyncio.ensure_future(request)
    stop_wait = asyncio.ensure_future(stop_requested.wait())
    try:
        await asyncio.wait({answer, stop_wait}, return_when=asyncio.FIRST_COMPLETED)
        if not answer.done():
            raise GaveWayError
        return answer.result()
    finally:
        stop_wait.cancel()
        answer.cancel()


async def _send_until_stopped(game_sender: GameSender, stop_requested: asyncio.Event) -> None:
    """Send the games not yet sent, giving the round up when a stop is requested.

    A round can wait two minutes for one answer of GitHub's, and a copy takes seconds to make; an
    engine asked to stop waits for neither. What the round had sent is in the sent log; the rest
    goes at the next start. The round is the engine's own, and gives way to a game that starts.

    Args:
        game_sender: Sends the games.
        stop_requested: Set to stop; a round is not started once it is set.
    """
    if stop_requested.is_set():
        return
    sending_round = asyncio.ensure_future(game_sender.send_unsent(gives_way_to_a_game=True))
    stop_wait = asyncio.ensure_future(stop_requested.wait())
    try:
        await asyncio.wait({sending_round, stop_wait}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        stop_wait.cancel()
        sending_round.cancel()
    await asyncio.gather(sending_round, return_exceptions=True)


def _report_maker(
    engine: OverlayEngine,
    status: StatusBoard,
    game_sender: GameSender,
    settings: Settings,
    stop_requested: asyncio.Event,
) -> Callable[[str, dict[str, str]], Awaitable[str]]:
    """Return what makes a problem report when the app asks, and sends it at once.

    Args:
        engine: The engine, for the names it has seen.
        status: The status board, whose report goes in.
        game_sender: Sends the report with the games.
        settings: Where the recordings, and so the reports, are.
        stop_requested: Set to stop; a report being made then goes without its game.

    Returns:
        A function making a report from the player's note and the app's lines, returning its name.
    """
    sending_rounds: set[asyncio.Future[None]] = set()

    async def make_report(note: str, app_facts: dict[str, str]) -> str:
        report_directory = await asyncio.to_thread(
            lambda: make_problem_report(
                recordings_directory=settings.recordings_directory
                or default_recordings_directory(),
                note=note,
                app_facts=app_facts,
                status_report=status.report(),
                engine_log=engine_log_path(),
                identities=set(engine.seen_identities),
                home_directory=Path.home(),
                now=datetime.datetime.now(datetime.UTC),
                is_stop_requested=stop_requested.is_set,
            )
        )
        sending_round: asyncio.Future[None] = asyncio.ensure_future(game_sender.send_unsent())
        sending_rounds.add(sending_round)
        sending_round.add_done_callback(sending_rounds.discard)
        return report_directory.name

    return make_report


def _github_token_source(settings: Settings) -> Callable[[], str | None]:
    """Return what reads the GitHub token: the setting when it is set, else the Keychain.

    Args:
        settings: The settings.

    Returns:
        A function returning the token, or None while there is none.
    """
    settings_token = settings.github_token
    return lambda: settings_token.get_secret_value() if settings_token else keychain_token()


def _game_sender(
    session: aiohttp.ClientSession,
    settings: Settings,
    status: StatusBoard | None,
    setting_problems: Sequence[SettingProblem] = (),
    *,
    is_game_running: Callable[[], bool] = lambda: False,
) -> GameSender:
    """Return what sends the recorded games, anonymized, to the games' repository.

    Args:
        session: The HTTP session.
        settings: The repository, GitHub's address, the token if set there, and where the
            recordings are.
        status: The status board, told how sending stands; None to tell nothing.
        setting_problems: The settings refused; one that says where games go stops sending.
        is_game_running: Whether a game is on now, to which the engine's own rounds give way.

    Returns:
        The sender.
    """
    sending_problem = next(
        (problem.describe() for problem in setting_problems if problem.stops_sending), None
    )
    api_base_url = settings.github_api_base_url
    return GameSender(
        session,
        settings.recordings_directory or default_recordings_directory(),
        settings.send_games_to,
        token_source=_github_token_source(settings),
        api_base_url=api_base_url,
        tls_context=create_system_tls_context() if api_base_url.startswith("https") else None,
        status=status,
        build=build_label(),
        setting_problem=sending_problem,
        is_game_running=is_game_running,
    )


def note_league_settings(
    status: StatusBoard, game_config_path: Path, minimap_layout: MinimapLayout
) -> None:
    """Say whether League's settings file was read, and where it puts the minimap.

    Args:
        status: The status board.
        game_config_path: League's `game.cfg`.
        minimap_layout: What was read from it, or the default.
    """
    shown_path = status.path_text(game_config_path)
    if not game_config_path.is_file():
        status.set_part(
            "settings",
            "waiting",
            f"Not found at {shown_path}: the minimap layer takes its default place",
        )
        return
    flipped_text = ", flipped" if minimap_layout.is_flipped else ""
    status.set_part(
        "settings",
        "ok",
        f"Read {shown_path}: minimap scale {minimap_layout.scale:g}{flipped_text}",
    )


async def record_until_stopped(
    settings: Settings,
    stop_requested: asyncio.Event,
    idle_poll_interval_seconds: float = RecorderTimings.idle_poll_interval_seconds,
) -> list[Path]:
    """Record every game until a stop is requested.

    Args:
        settings: Where the game is, where recordings go and how often to ask.
        stop_requested: Set to stop; a game being recorded is closed with what it has.
        idle_poll_interval_seconds: How often to look for a game while none runs.

    Returns:
        The recordings made.
    """
    recordings_directory = settings.recordings_directory or default_recordings_directory()
    timings = RecorderTimings(
        poll_interval_seconds=settings.poll_interval_seconds,
        idle_poll_interval_seconds=idle_poll_interval_seconds,
        lookup_pause_seconds=settings.player_lookup_pause_seconds,
        lookup_rules=_tuning_of(settings).lookups,
    )
    async with aiohttp.ClientSession() as session:
        logger.info("waiting for a game; recordings go to %s", recordings_directory)
        return await record_games(
            _game_api(session, settings),
            _client_connector(session, settings),
            recordings_directory,
            timings,
            stop_requested,
        )


def _game_api(session: aiohttp.ClientSession, settings: Settings) -> GameApiClient:
    """Return a client of the game's API, over HTTPS to the game or plain HTTP to a replay.

    Args:
        session: The HTTP session.
        settings: Where the game's API is.

    Returns:
        The client.
    """
    is_https = settings.game_api_base_url.startswith("https")
    return GameApiClient(
        session,
        settings.game_api_base_url,
        tls_context=create_riot_tls_context() if is_https else None,
    )


def _client_connector(
    session: aiohttp.ClientSession,
    settings: Settings,
    shared_answers: SharedAnswers | None = None,
    *,
    is_absence_logged: bool = True,
) -> ClientConnector:
    """Return what finds the League client when a game starts, or when games were missed.

    With `league_client_base_url` set, the client is that address, such as a replay's, reached
    over plain HTTP without a password; otherwise it is the running client, found by its lockfile.

    Args:
        session: The HTTP session.
        settings: Where the client's lockfile is, or a stand-in's address.
        shared_answers: Answers shared with other clients of the same League client, or None.
        is_absence_logged: Whether the log says each time that the client is not running; not for
            whoever looks every minute.

    Returns:
        A function returning the client, or None when it is not running.
    """
    stand_in_base_url = settings.league_client_base_url
    if stand_in_base_url:

        async def connect_to_stand_in() -> LeagueClient | None:
            return LeagueClient(
                session,
                stand_in_base_url,
                password="",
                tls_context=None,
                shared_answers=shared_answers,
            )

        return connect_to_stand_in

    lockfile_paths = (
        [settings.league_client_lockfile]
        if settings.league_client_lockfile is not None
        else list(DEFAULT_LOCKFILE_PATHS)
    )

    async def connect_to_client() -> LeagueClient | None:
        credentials = await find_client_credentials(lockfile_paths)
        if credentials is None:
            if is_absence_logged:
                logger.warning("the League client is not running; going on without its data")
            return None
        return LeagueClient(
            session,
            credentials.base_url,
            credentials.password,
            create_riot_tls_context(),
            shared_answers=shared_answers,
        )

    return connect_to_client


def _patch_stats_loader(session: aiohttp.ClientSession, settings: Settings) -> PatchStatsLoader:
    """Return what loads a patch's stats: from disk, or from Data Dragon when downloads are on.

    Args:
        session: The HTTP session.
        settings: Whether to download, from where, and where patches are kept.

    Returns:
        A function returning the stats of the game's patch, given the game's version.
    """
    store = PatchStatsStore(settings.patch_data_directory or default_patch_data_directory())
    client = _data_dragon_client(session, settings)

    async def load(game_version: str | None) -> PatchStats | None:
        return await load_patch_stats(client, store, game_version)

    return load


def _spell_pictures_loader(
    session: aiohttp.ClientSession, settings: Settings
) -> SpellPicturesLoader:
    """Return what loads a patch's pictures of the summoner spells, as its stats are loaded.

    Args:
        session: The HTTP session.
        settings: Whether to download, from where, and where patches are kept.

    Returns:
        A function returning the pictures of a patch, by the spell's id.
    """
    store = SpellPictureStore(settings.patch_data_directory or default_patch_data_directory())
    client = _data_dragon_client(session, settings)

    async def load(patch_stats: PatchStats) -> Mapping[str, bytes]:
        return await load_spell_pictures(client, store, patch_stats)

    return load


def _data_dragon_client(
    session: aiohttp.ClientSession, settings: Settings
) -> DataDragonClient | None:
    """Return what asks Data Dragon for a patch's files.

    Args:
        session: The HTTP session.
        settings: Whether to download, and from where.

    Returns:
        The client; None when downloads are off.
    """
    if not settings.download_patch_stats:
        return None
    base_url = settings.data_dragon_base_url
    return DataDragonClient(
        session,
        base_url,
        tls_context=create_system_tls_context() if base_url.startswith("https") else None,
    )


def _score(recording_path: Path, settings: Settings, *, should_keep: bool) -> int:
    """Print how far each estimator is from the truth on a recorded game.

    Args:
        recording_path: The recording.
        settings: Where the patch's stats and the accuracy history are kept.
        should_keep: Whether to add the scores to the accuracy history.

    Returns:
        The exit code: 1, after one line saying why, when the file is not a readable recording.
    """
    try:
        game = read_recorded_game(recording_path, _tuning_of(settings))
    except (RecordingFormatError, OSError) as error:
        return _refuse_unreadable_recording(error)
    game_version = game_version_of(game.client_resources.get(GAME_VERSION_PATH))
    patch_stats = asyncio.run(_load_patch_stats_once(settings, game_version))
    weights = load_model_weights(settings.model_weights or default_model_weights_path())
    scores = score_game(game, patch_stats, weights)
    for line in (
        *(score.describe() for score in scores),
        *lines_on_enemy_places(game),
        *lines_on_enemy_jungler(game),
        *lines_on_missing_truth(game),
    ):
        print(line)  # noqa: T201 - the command's output
    if patch_stats is None:
        print("combat stats (yours): no stats for this game's patch")  # noqa: T201 - as above
    if should_keep:
        history_path = settings.accuracy_history or default_accuracy_history_path()
        append_game_accuracy(
            history_path, game_accuracy_of(recording_path, game, scores, _now_text())
        )
        print(f"kept in {history_path}")  # noqa: T201 - as above
    return EXIT_SUCCESS


def _thresholds(
    recording_paths: list[Path], settings: Settings, *, thresholds_path: Path, should_write: bool
) -> int:
    """Propose each estimator's threshold from recorded games, and tighten the file's with it.

    Args:
        recording_paths: The recordings, 20 or more.
        settings: Where the patch's stats are kept.
        thresholds_path: The thresholds file CI holds the recordings to.
        should_write: Whether to write the thresholds, each only ever made stricter.

    Returns:
        The exit code: 1, after one line saying why, when a file is not a readable recording.
    """
    tuning = _tuning_of(settings)
    try:
        recorded_games = [
            read_recorded_game(recording_path, tuning) for recording_path in recording_paths
        ]
    except (RecordingFormatError, OSError) as error:
        return _refuse_unreadable_recording(error)
    games = [
        (
            game,
            asyncio.run(
                _load_patch_stats_once(
                    settings, game_version_of(game.client_resources.get(GAME_VERSION_PATH))
                )
            ),
        )
        for game in recorded_games
    ]
    # A remake or a Practice Tool game is no game to set a threshold from, or to count as one.
    counted_games = [
        (game, patch_stats) for game, patch_stats in games if counts_toward_thresholds(game)
    ]
    left_out_count = len(games) - len(counted_games)
    if left_out_count:
        print(  # noqa: T201 - the command's output
            f"{left_out_count} of {len(games)} recordings left out: remakes and Practice Tool "
            "games set no threshold"
        )
    scored_games = [score_game(game, patch_stats) for game, patch_stats in counted_games]
    proposed = proposed_thresholds(scored_games)
    if not proposed:
        game_counts = Counter(score.estimator for scores in scored_games for score in scores)
        counts_text = ", ".join(f"{name} has {count}" for name, count in game_counts.items())
        print(  # noqa: T201 - the command's output
            f"no estimator has {MIN_GAMES_FOR_THRESHOLDS} games yet: {counts_text or 'none'}"
        )
        return EXIT_SUCCESS
    measures = {score.estimator: score.measure for scores in scored_games for score in scores}
    thresholds = stricter_thresholds(load_thresholds(thresholds_path), proposed, measures)
    for estimator, threshold in sorted(thresholds.items()):
        print(f"{estimator}: {threshold}")  # noqa: T201 - as above
    if should_write:
        save_thresholds(thresholds_path, thresholds)
        print(f"wrote {thresholds_path}")  # noqa: T201 - as above
    return EXIT_SUCCESS


def _history(settings: Settings, last_games: int) -> int:
    """Print each estimator's accuracy over the latest games scored.

    Args:
        settings: Where the accuracy history is kept.
        last_games: How many of the latest games to take.

    Returns:
        The exit code.
    """
    history = read_accuracy_history(settings.accuracy_history or default_accuracy_history_path())
    lines = history_lines(history, last_games) or [
        "no game scored yet: `leagueasymode run` scores each game it records, and "
        "`leagueasymode score <recording> --keep` one by hand"
    ]
    for line in lines:
        print(line)  # noqa: T201 - the command's output
    return EXIT_SUCCESS


async def after_the_game(
    recording_path: Path,
    load_patch_stats: PatchStatsLoader,
    *,
    history_path: Path,
    summary_path: Path,
    tuning: Tuning | None = None,
    friend_riot_ids: frozenset[str] = frozenset(),
    weights: ModelWeights | None = None,
) -> None:
    """Score a recorded game, add its scores to the accuracy history, and write its summary.

    Args:
        recording_path: The recording, closed.
        load_patch_stats: Returns the stats of the game's patch.
        history_path: The accuracy history.
        summary_path: The last game's summary, for the post-game window.
        tuning: The hand-set thresholds the engine ran with; None for the defaults.
        friend_riot_ids: The owner's friends' Riot IDs, in lower case, marked in the case.
        weights: The trained numbers it was played with; None for the built-in ones.
    """
    model_weights = weights or ModelWeights()
    game = await asyncio.to_thread(read_recorded_game, recording_path, tuning or Tuning())
    patch_stats = await load_patch_stats(
        game_version_of(game.client_resources.get(GAME_VERSION_PATH))
    )
    scores = await asyncio.to_thread(score_game, game, patch_stats, model_weights)
    await asyncio.to_thread(
        append_game_accuracy,
        history_path,
        game_accuracy_of(recording_path, game, scores, _now_text()),
    )
    summary = await asyncio.to_thread(
        game_summary, recording_path.name, game, scores, model_weights.win_rules
    )
    await asyncio.to_thread(write_whole, summary_path, summary.model_dump_json())
    await asyncio.to_thread(
        _keep_last_game_roast, game, summary_path, tuning or Tuning(), friend_riot_ids
    )
    logger.info("scored %s: %d estimators", recording_path.name, len(scores))


def _quick_case_keeper(
    summary_path: Path, engine: OverlayEngine
) -> Callable[[JsonValue], Awaitable[None]]:
    """Return what keeps a quick case when a game's end-of-game stats come (phase 11.7).

    Args:
        summary_path: The last game's summary; the case is kept beside it.
        engine: The engine, for the owner's friends as they are when the game ends.

    Returns:
        The handler the recorder calls.
    """

    async def keep_quick_case(end_of_game_stats: JsonValue) -> None:
        await asyncio.to_thread(
            _keep_quick_roast, end_of_game_stats, summary_path, engine.friends.riot_id_keys
        )

    return keep_quick_case


def _keep_quick_roast(
    end_of_game_stats: JsonValue, summary_path: Path, friend_riot_ids: frozenset[str]
) -> None:
    """Keep a quick case from the end-of-game stats beside the summary, until the full one comes.

    Args:
        end_of_game_stats: The client's end-of-game stats.
        summary_path: The last game's summary.
        friend_riot_ids: The owner's friends' Riot IDs, in lower case, marked in the case.
    """
    roast = quick_game_roast(end_of_game_stats, friend_riot_ids=friend_riot_ids)
    if roast is not None:
        write_whole(roast_path_beside(summary_path), roast.model_dump_json())


def _is_quick_roast_of(roast_path: Path, game_id: int | None) -> bool:
    """Return whether the kept case is a quick case of this game.

    Args:
        roast_path: The kept case.
        game_id: The game's id; None when unknown.

    Returns:
        Whether it is; never when the file is missing or cannot be read.
    """
    try:
        kept = LastGameRoast.model_validate_json(roast_path.read_text())
    except (OSError, ValueError):
        return False
    return game_id is not None and kept.is_quick and kept.game.ledger.game_id == game_id


def _keep_last_game_roast(
    game: RecordedGame, summary_path: Path, tuning: Tuning, friend_riot_ids: frozenset[str]
) -> None:
    """Keep what the last game's case is built from beside its summary, or forget the one before.

    A game with no case (no details yet, or not two teams of five) leaves no older game's case in
    the post-game window.

    Args:
        game: The recorded game.
        summary_path: The last game's summary.
        tuning: The hand-set thresholds, among them the lanes' for the roast.
        friend_riot_ids: The owner's friends' Riot IDs, in lower case, marked in the case.
    """
    roast_path = roast_path_beside(summary_path)
    roast = last_game_roast(
        game.client_resources,
        game.minute_snapshots[-1] if game.minute_snapshots else None,
        lane_rules=tuning.roast.lanes,
        friend_riot_ids=friend_riot_ids,
    )
    if roast is None:
        # A quick case of this very game stays when its details never came; any other goes.
        game_id = game_id_of(game.client_resources.get(GAMEFLOW_SESSION_PATH))
        if not _is_quick_roast_of(roast_path, game_id):
            roast_path.unlink(missing_ok=True)
        return
    write_whole(roast_path, roast.model_dump_json())


def _tuning(settings: Settings, *, should_write: bool) -> int:
    """Print every hand-set threshold the engine would use, or write them all to the file.

    Args:
        settings: Where the tuning file is.
        should_write: Whether to write every value to the file, to edit; never over a file
            already there.

    Returns:
        The exit code: 1 when the file cannot be read, or is already there to write.
    """
    tuning_path = settings.tuning or default_tuning_path()
    if should_write:
        if tuning_path.exists():
            sys.stderr.write(f"{tuning_path} is already there; edit it, or move it away first\n")
            return 1
        write_tuning(tuning_path, Tuning())
        sys.stdout.write(f"wrote every value to {tuning_path}; the app reads it when it opens\n")
        return 0
    tuning_file = read_tuning_file(tuning_path)
    sys.stdout.write(tuning_file.tuning.model_dump_json(indent=2) + "\n")
    if tuning_file.problem is not None:
        sys.stderr.write(
            f"{tuning_path} could not be read ({tuning_file.problem}); these are the defaults\n"
        )
        return 1
    if tuning_file.passed_over:
        sys.stderr.write(f"{tuning_path}: {passed_over_text(tuning_file.passed_over)}\n")
    return 0


def _tuning_of(settings: Settings) -> Tuning:
    """Return the tuning the settings name, the defaults when its file cannot be read.

    Args:
        settings: Where the tuning file is.

    Returns:
        The tuning.
    """
    tuning_path = settings.tuning or default_tuning_path()
    tuning, problem = load_tuning(tuning_path)
    if problem is not None:
        logger.warning("could not read %s (%s); the hand-set values stand", tuning_path, problem)
    return tuning


def _claude_take_path(settings: Settings) -> Path:
    """Return where Claude's take's settings are kept.

    Args:
        settings: The settings, which can move them.

    Returns:
        The file.
    """
    return settings.claude_take or default_claude_take_path()


def _friends_path(settings: Settings) -> Path:
    """Return where the owner's friends list is kept.

    Args:
        settings: The settings, which can move it.

    Returns:
        The file.
    """
    return settings.friends or default_friends_path()


def _now_text() -> str:
    """Return the time now, as an ISO time in UTC.

    Returns:
        The time.
    """
    return datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="seconds")


def _fit(recording_paths: list[Path], settings: Settings, *, should_write: bool) -> int:
    """Refit the models on recorded games, print how each scores, and keep what is better.

    The win chance learns from the past Rift games the recordings hold as well.

    Args:
        recording_paths: The recordings.
        settings: Where the patch's stats and the weights are kept.
        should_write: Whether to write the weights kept, for the engine to read.

    Returns:
        The exit code: 1, after one line saying why, when a file is not a readable recording.
    """
    tuning = _tuning_of(settings)
    try:
        games = [read_recorded_game(recording_path, tuning) for recording_path in recording_paths]
    except (RecordingFormatError, OSError) as error:
        return _refuse_unreadable_recording(error)
    game_versions = [
        game_version_of(game.client_resources.get(GAME_VERSION_PATH)) for game in games
    ]
    patch_stats_by_version = {
        game_version: asyncio.run(_load_patch_stats_once(settings, game_version))
        for game_version in dict.fromkeys(game_versions)
    }
    lessons = [
        lesson_of(game, patch_stats_by_version[game_version])
        for game, game_version in zip(games, game_versions, strict=True)
    ]
    learned = learn(lessons)
    left_out_count = sum(1 for lesson in lessons if lesson.is_left_out)
    if left_out_count:
        print(  # noqa: T201 - the command's output
            f"{left_out_count} of {len(games)} recordings' own games left out: remakes and "
            "Practice Tool games teach nothing"
        )
    without_stats_count = sum(
        1 for version in game_versions if patch_stats_by_version[version] is None
    )
    if without_stats_count:
        print(  # noqa: T201 - the command's output
            f"no stats for the patch of {without_stats_count} of {len(games)} recordings: their "
            "fights could not be weighed"
        )
    trained_on = f"{BUILT_IN_TRAINED_AT:%Y-%m-%d}"
    win_line = (
        learned.win_refit.describe()
        if learned.win_refit is not None
        else (
            f"win chance: needs {MIN_GAMES_TO_FIT} Rift games newer than the built-in weights "
            f"({trained_on}), has {learned.new_rift_game_count} beside "
            f"{learned.seen_rift_game_count} older ones"
        )
    )
    fight_line = (
        learned.fight_refit.describe()
        if learned.fight_refit is not None
        else (
            f"fights: needs {MIN_GAMES_TO_FIT} recorded games with fights newer than the built-in "
            f"weights ({trained_on}), has {learned.new_fight_game_count} beside "
            f"{learned.seen_fight_game_count} older ones"
        )
    )
    weights_line = _keep_better_weights(
        learned,
        settings.model_weights or default_model_weights_path(),
        should_write=should_write,
    )
    for line in (win_line, fight_line, weights_line):
        print(line)  # noqa: T201 - the command's output
    return EXIT_SUCCESS


def _keep_better_weights(learned: LessonsLearned, weights_path: Path, *, should_write: bool) -> str:
    """Write the weights the engine is to use after a fit, and say whose they are.

    Args:
        learned: The refits.
        weights_path: The file the engine reads.
        should_write: Whether to write it.

    Returns:
        What was done, in one line.
    """
    if not should_write:
        return "add --write to use what was kept"
    current = load_model_weights(weights_path) or ModelWeights()
    weights = learned.better_weights(current)
    if weights != current:
        save_model_weights(weights_path, weights)

    built_in = ModelWeights()
    win_source = _weights_source(
        learned.win_refit, is_built_in=weights.win_rules == built_in.win_rules
    )
    fight_source = _weights_source(
        learned.fight_refit, is_built_in=weights.fight_rules == built_in.fight_rules
    )
    written_text = f"wrote {weights_path}; " if weights != current else ""
    return f"{written_text}the engine uses: win chance, {win_source}; fights, {fight_source}"


def _weights_source[Rules](refit: RefitResult[Rules] | None, *, is_built_in: bool) -> str:
    """Return whose weights the engine uses for one model after a fit.

    Args:
        refit: Its refit; None on too few new games.
        is_built_in: Whether the weights in use are the built-in ones.

    Returns:
        Such as "this fit's weights".
    """
    if is_built_in:
        return "the built-in weights"
    if refit is not None and refit.is_kept:
        return "this fit's weights"
    return "an earlier fit's weights"


async def _load_patch_stats_once(settings: Settings, game_version: str | None) -> PatchStats | None:
    """Load the stats of a game's patch, as the engine would.

    Args:
        settings: Where patches are kept, and whether they may be downloaded.
        game_version: The game's version, or None when unknown.

    Returns:
        The stats, or None when they cannot be had.
    """
    async with aiohttp.ClientSession() as session:
        return await _patch_stats_loader(session, settings)(game_version)


async def _serve_replay(replay: RecordingReplay, port: int, stop_requested: asyncio.Event) -> None:
    """Serve a replay as a stand-in for the game's API until stopped.

    Args:
        replay: The replay.
        port: The port on 127.0.0.1.
        stop_requested: Set to stop.
    """
    runner = web.AppRunner(create_replay_application(replay))
    await runner.setup()
    site = web.TCPSite(runner, LOCAL_HOST, port)
    await site.start()
    bound_port = runner.addresses[0][1]
    logger.info(
        "replaying at %sx; point the engine at it with LEAGUEASYMODE_GAME_API_BASE_URL and"
        " LEAGUEASYMODE_LEAGUE_CLIENT_BASE_URL both set to http://%s:%d",
        replay.speed,
        LOCAL_HOST,
        bound_port,
    )
    try:
        await stop_requested.wait()
    finally:
        await runner.cleanup()


def _crash_reports_directory(settings: Settings) -> Path:
    """Return where crash reports are kept: beside the recordings, so that they are sent too.

    Args:
        settings: Where the recordings are.

    Returns:
        The folder.
    """
    return (settings.recordings_directory or default_recordings_directory()) / CRASH_REPORTS_FOLDER


def _run_and_report_a_crash(settings: Settings, setting_problems: Sequence[SettingProblem]) -> int:
    """Run the overlay until stopped; an error that stops it leaves a crash report first.

    Args:
        settings: The settings.
        setting_problems: The settings refused, which the overlay runs without.

    Returns:
        The exit code.
    """
    try:
        return asyncio.run(
            _until_interrupted(
                lambda stop_requested: _run_watched(settings, stop_requested, setting_problems)
            )
        )
    except Exception as error:
        ErrorReporter(_crash_reports_directory(settings), None).report("running the engine", error)
        raise


async def _run_watched(
    settings: Settings, stop_requested: asyncio.Event, setting_problems: Sequence[SettingProblem]
) -> None:
    """Run the overlay until stopped, or until the app reading its output is gone.

    Args:
        settings: The settings.
        stop_requested: Set to stop; set here when the app is gone (`parent_watch.py`).
        setting_problems: The settings refused, which the overlay runs without.
    """

    def announce_or_stop(overlay_url: str) -> None:
        # An app that asked for a stop, or is gone, reads no more.
        if stop_requested.is_set():
            return
        try:
            _announce_overlay_url(overlay_url)
        except BrokenPipeError:
            # The app went since the watch last looked: an ordinary stop, not a crash.
            ask_for_a_stop(stop_requested)
            _drop_unread_output()

    parent_watch = asyncio.create_task(stop_when_reader_is_gone(stop_requested))
    try:
        await run_overlay(settings, stop_requested, announce_or_stop, setting_problems)
    finally:
        parent_watch.cancel()


async def _until_interrupted(
    command: Callable[[asyncio.Event], Coroutine[object, object, object]],
) -> int:
    """Run a command until Ctrl-C or a termination signal asks it to stop.

    Args:
        command: The command, given the event that asks it to stop.

    Returns:
        The exit code.
    """
    stop_requested = asyncio.Event()
    event_loop = asyncio.get_running_loop()
    for stop_signal in (signal.SIGINT, signal.SIGTERM):
        event_loop.add_signal_handler(stop_signal, stop_requested.set)
    await command(stop_requested)
    logger.info("stopped")
    return EXIT_SUCCESS


def _announce_overlay_url(overlay_url: str) -> None:
    """Print the overlay's address on its own line, for the macOS app to read.

    Args:
        overlay_url: The overlay page's address.

    Raises:
        BrokenPipeError: Nobody reads the output any more.
    """
    sys.stdout.write(f"{OVERLAY_URL_ANNOUNCEMENT}{overlay_url}\n")
    sys.stdout.flush()
    logger.info("overlay at %s", overlay_url)


def _drop_unread_output() -> None:
    """Send the output nowhere, once nobody reads it.

    A line that could not be written is kept back, and Python tries it again as it exits, which
    would fail the same way and turn an ordinary stop into a failing exit.
    """
    nowhere_descriptor = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere_descriptor, STANDARD_OUTPUT_DESCRIPTOR)
    os.close(nowhere_descriptor)


def _anonymize(recording_path: Path, output_path: Path | None) -> int:
    """Write an anonymized copy of a recording.

    Args:
        recording_path: The recording.
        output_path: The copy's path, ending in `.jsonl.xz`; None for `<name>-anonymized.jsonl.xz`
            beside the recording.

    Returns:
        The exit code: 1, after one line saying why, when no copy is made.
    """
    stem = recording_path.name.removesuffix(COMPRESSED_SUFFIX).removesuffix(PLAIN_SUFFIX)
    destination_path = output_path or recording_path.parent / (
        stem + ANONYMIZED_SUFFIX + COMPRESSED_SUFFIX
    )
    if not destination_path.name.endswith((COMPRESSED_SUFFIX, PLAIN_SUFFIX)):
        return _refuse(f"{destination_path}: the copy's name must end in {COMPRESSED_SUFFIX}")
    destination_plain_path = destination_path.with_name(destination_path.name.removesuffix(".xz"))
    try:
        written_path = anonymize_recording(recording_path, destination_plain_path)
    except (IdentityLeakError, AlreadyAnonymizedError, CopyOverSourceError) as error:
        logger.error("%s", error)
        return EXIT_FAILURE
    except (RecordingFormatError, OSError) as error:
        return _refuse_unreadable_recording(error)
    logger.info("wrote %s", written_path)
    return EXIT_SUCCESS


def _doctor(file_or_folder: Path) -> int:
    """Print what each recording holds and the damage signs it shows.

    Args:
        file_or_folder: A recording, or a folder of recordings.

    Returns:
        The exit code: a failure when any recording shows a damage sign, or there is nothing
        there to look over.
    """
    if not file_or_folder.exists():
        # A name typed wrong is no damaged recording.
        return _refuse_unreadable_recording(
            FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(file_or_folder))
        )
    report = examine_recordings(file_or_folder)
    for line in report.lines:
        print(line)  # noqa: T201 - the command's output
    return EXIT_FAILURE if report.is_any_damaged else EXIT_SUCCESS


def _resend(settings: Settings, *, is_confirmed: bool) -> int:
    """List the games whose copies would be made and sent again, or, confirmed, send them.

    Args:
        settings: Where the recordings are, the repository and the token.
        is_confirmed: Whether to send; otherwise nothing is written, and nothing asked of GitHub.

    Returns:
        The exit code: a failure when a copy is not up to date in the repository at the end, or
        there is no recording where they are looked for.
    """
    if not settings.send_games_to:
        return _refuse("LEAGUEASYMODE_SEND_GAMES_TO is empty: games go nowhere")
    recordings_directory = settings.recordings_directory or default_recordings_directory()
    missing_text = missing_recordings_text(recordings_directory)
    if missing_text is not None:
        return _refuse(missing_text)
    plan = plan_resend(recordings_directory, settings.send_games_to)
    if not is_confirmed:
        for line in plan.preview_lines(settings.send_games_to):
            print(line)  # noqa: T201 - the command's output
        return EXIT_SUCCESS
    token = _github_token_source(settings)()
    if token is None:
        return _refuse("no GitHub token in the Keychain: nothing was sent")
    try:
        is_all_up_to_date = asyncio.run(_send_again(settings, plan, token))
    except KeyboardInterrupt:
        return _refuse("stopped; run it again to go on from here")
    return EXIT_SUCCESS if is_all_up_to_date else EXIT_FAILURE


async def _send_again(settings: Settings, plan: ResendPlan, token: str) -> bool:
    """Send each game of a plan again, printing one line a game as it goes.

    Args:
        settings: The repository and GitHub's address.
        plan: The games.
        token: The GitHub token.

    Returns:
        Whether every copy is up to date in the repository.
    """
    async with aiohttp.ClientSession() as session:
        return await resend_games(
            _game_sender(session, settings, None),
            plan,
            token,
            say=lambda line: print(line, flush=True),  # noqa: T201 - the command's output
        )


def _objectives(files_and_folders: list[Path], settings: Settings) -> int:
    """Print every recorded epic monster kill against the overlay's spawn rules, and each rule.

    Args:
        files_and_folders: Recordings, and folders of them.
        settings: Where the tuning file is, which holds the dragons' rules.

    Returns:
        The exit code: a failure when a kill contradicts a rule or a file cannot be read.
    """
    report = check_recorded_objectives(
        [path for file_or_folder in files_and_folders for path in recordings_in(file_or_folder)],
        _tuning_of(settings).dragon,
    )
    for line in report.lines:
        print(line)  # noqa: T201 - the command's output
    return EXIT_FAILURE if report.has_contradiction or report.has_unreadable_file else EXIT_SUCCESS


def _build_parser() -> argparse.ArgumentParser:
    """Return the command line's parser.

    Returns:
        The parser.
    """
    parser = argparse.ArgumentParser(
        prog="leagueasymode",
        description="A macOS overlay for League of Legends: what the scoreboard hides.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        RUN_COMMAND,
        help="run the overlay's engine and local server (the macOS app starts this), recording too",
    )
    commands.add_parser(
        "record",
        help="record every game played until stopped (Ctrl-C), with the match timeline after each",
    )
    replay_command = commands.add_parser(
        "replay", help="serve a recording as if the game were running, for development"
    )
    replay_command.add_argument("recording", help="the recording (.jsonl.xz)")
    replay_command.add_argument(
        "--speed", type=float, default=1.0, help="game seconds per real second (default: 1)"
    )
    replay_command.add_argument(
        "--port",
        type=int,
        default=DEFAULT_REPLAY_PORT,
        help=f"the port on 127.0.0.1 (default: {DEFAULT_REPLAY_PORT})",
    )
    score_command = commands.add_parser(
        "score",
        help="score each estimator, with the numbers in use now, against what a recorded game "
        "shows to be true",
    )
    score_command.add_argument("recording", help="the recording (.jsonl.xz)")
    score_command.add_argument(
        "--keep", action="store_true", help="add the scores to the accuracy history"
    )
    thresholds_command = commands.add_parser(
        "thresholds",
        help="propose each estimator's threshold from 20 or more recorded games; never loosens",
    )
    thresholds_command.add_argument("recordings", nargs="+", help="the recordings (.jsonl.xz)")
    thresholds_command.add_argument(
        "--file",
        default=str(REPOSITORY_ROOT / "tests" / "accuracy_thresholds.json"),
        help="the thresholds file (default: tests/accuracy_thresholds.json)",
    )
    thresholds_command.add_argument(
        "--write", action="store_true", help="write the thresholds, each only made stricter"
    )
    history_command = commands.add_parser(
        "history", help="print each estimator's accuracy over the latest games scored"
    )
    history_command.add_argument(
        "--games", type=int, default=10, help="how many of the latest games (default: 10)"
    )
    fit_command = commands.add_parser(
        "fit",
        help="refit the win chance and the fights on 20 or more new games each, if that is better",
    )
    fit_command.add_argument("recordings", nargs="+", help="the recordings (.jsonl.xz)")
    fit_command.add_argument(
        "--write",
        action="store_true",
        help="write the weights kept, which the engine reads at its start",
    )
    tuning_command = commands.add_parser(
        "tuning", help="print every hand-set threshold the engine uses, from tuning.json or default"
    )
    tuning_command.add_argument(
        "--write",
        action="store_true",
        help="write every value to tuning.json, to edit, when there is no such file yet",
    )
    anonymize_command = commands.add_parser(
        "anonymize", help="write a copy of a recording with every player's name and id replaced"
    )
    anonymize_command.add_argument("recording", help="the recording (.jsonl.xz)")
    anonymize_command.add_argument(
        "--output", help="the copy's path (.jsonl.xz); default: <recording>-anonymized.jsonl.xz"
    )
    doctor_command = commands.add_parser(
        "doctor",
        help="print what each recording holds and the signs of a damaged copy, a line each",
    )
    doctor_command.add_argument("recordings", help="a recording (.jsonl.xz) or a folder of them")
    resend_command = commands.add_parser(
        "resend",
        help="list the recorded games whose copies in the games' repository would be made again",
    )
    resend_command.add_argument(
        "--confirm",
        action="store_true",
        help="anonymize each again and replace its copy, a line a game; run again to go on",
    )
    objectives_command = commands.add_parser(
        "objectives",
        help="hold the overlay's dragon, Baron, Herald and Voidgrub rules against recorded kills",
    )
    objectives_command.add_argument(
        "recordings", nargs="+", help="recordings (.jsonl.xz), or folders of them"
    )
    return parser
