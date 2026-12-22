"""Sending games: each finished recording, anonymized, to a private GitHub repository.

The owner (2026-10-28) wanted the games played with the overlay to reach the estimators' scoring
without a step of theirs. Once a GitHub token is in the Keychain (on a Mac: `security
add-generic-password -s LeagueasyMode-GitHub -a recordings -w`, which asks for the token) or in
`LEAGUEASYMODE_GITHUB_TOKEN`, `leagueasymode run` sends every finished recording not yet sent when
it starts and after each game, and the status page can ask for a round at any time. A round that
was refused, or found no token, is followed by another by itself (`sending_retries.py`).

Only an anonymized copy is sent (`anonymize.py`), never the recording itself. Every name the
anonymizer knows is replaced, but a name it could not remove no longer holds a game back (the owner,
2026-10-29: "i dont care about player names being anonmized tbh"); the log says where it was left.
A game that cannot be read, or a copy lying among the recordings, is withheld, and not tried again
until the app is updated. A disk with no room for the copy says nothing about the game: the round
stops there, as it does when GitHub refuses, and the next one tries again. The copy goes to
`games/<name>-anonymized.jsonl.xz` in the repository that `LEAGUEASYMODE_SEND_GAMES_TO` names,
through GitHub's contents API; empty sends nothing. `sent-games.json` beside the recordings lists
what was sent and what was withheld, so each game is sent once; a copy there already is replaced
only by `leagueasymode resend` (`resend.py`). The token is read from the Keychain for each round,
and is never written anywhere, shown or logged.

After the recordings go the games fetched from the match history (`missed_games.py`), each copy to
`missed-games/<name>-anonymized.jsonl.xz`. What was sent of these is in a sent log of the same form
in their own folder: an older build would refuse a field it does not know in `sent-games.json`, and
would then send every game anew.
"""

import asyncio
import base64
import errno
import hashlib
import json
import logging
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

import aiohttp
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from leagueasymode.atomic_write import write_whole
from leagueasymode.clock_text import SECONDS_PER_MINUTE
from leagueasymode.crash_reports import CRASH_REPORTS_FOLDER
from leagueasymode.engine_status import PartState, StatusBoard
from leagueasymode.problem_report import REPORTS_FOLDER
from leagueasymode.recording.anonymize import AlreadyAnonymizedError, anonymize_recording
from leagueasymode.recording.file_format import (
    COMPRESSED_SUFFIX,
    PLAIN_SUFFIX,
    RecordingFormatError,
)
from leagueasymode.recording.reader import iter_recording_lines
from leagueasymode.recording.writer import (
    STALE_RECORDING_SECONDS,
    claimed_leftover,
    close_unfinished_recording,
    compress_recording,
)

GITHUB_API_BASE_URL: Final = "https://api.github.com"
# The owner's private repository for the games (2026-10-28).
DEFAULT_SEND_GAMES_TO: Final = "NickHarder/LeagueasyMode-recordings"
# The Keychain item the token is kept in.
KEYCHAIN_SERVICE: Final = "LeagueasyMode-GitHub"
SENT_LOG_NAME: Final = "sent-games.json"
ANONYMIZED_SUFFIX: Final = "-anonymized"
GAMES_FOLDER: Final = "games"
# Where the games fetched from the match history are (`missed_games.py`): in the recordings'
# folder, with a sent log of their own, and in the repository.
MISSED_GAMES_FOLDER: Final = "missed-games"
REQUEST_TIMEOUT_SECONDS: Final = 120.0
HTTP_CREATED: Final = 201
HTTP_OK: Final = 200
# The contents API's answer when the file is already there, and when it cannot take the request.
HTTP_UNPROCESSABLE: Final = 422
HTTP_UNAUTHORIZED: Final = 401
HTTP_FORBIDDEN: Final = 403
HTTP_NOT_FOUND: Final = 404
HTTP_TOO_MANY_REQUESTS: Final = 429
# GitHub's documentation of the REST API's limits: at most 80 requests a minute that create
# content, and a 403 or a 429 for the rest. The games fetched after weeks without the app are many
# small files, which can go faster than that.
MOST_FILES_A_MINUTE: Final = 60
FILE_COUNT_SECONDS: Final = 60.0
# What GitHub's 422 says when the file is already there: a file is replaced only with its "sha".
# A 422 for anything else (content it cannot take) has put no file there.
ALREADY_THERE_WORDS: Final = ("sha", "wasn't supplied")
# How the status page's line on a refusal ends: another round starts by itself, and the engine puts
# here when (`sending_retries.py`).
SENDING_AGAIN_LATER: Final = "sending again later"
# What writing a file answers when the disk, or the user's share of it, is full.
DISK_FULL_ERROR_NUMBERS: Final = frozenset({errno.ENOSPC, errno.EDQUOT})
REASON_CLOSED_LATER: Final = "closed later: the engine stopped before it closed the recording"
REASON_LEFT_OPEN_LATELY: Final = (
    f"left open less than {STALE_RECORDING_SECONDS / SECONDS_PER_MINUTE:g} minutes ago"
)

logger = logging.getLogger(__name__)

type CommandRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]
# What sending a game again did to its copy in the repository.
type SentAgain = Literal["replaced", "added", "unchanged"]
# What a finished round left the games waiting for: another try, after the network, GitHub or the
# disk refused, a GitHub token, or the end of the game that the round gave way to.
type WaitsFor = Literal["another try", "a token", "the game's end"]


@dataclass(frozen=True)
class FinishedRound:
    """How a round of sending ended: what the status page says of it, and what the games wait for.

    Attributes:
        state: How sending stands.
        detail: Why.
        waits_for: What the games it left wait for; None when another round would change nothing:
            all went or are withheld, or sending is off.
    """

    state: PartState
    detail: str
    waits_for: WaitsFor | None


class SentLog(BaseModel):
    """Which games were sent, and which withheld, by their recording's name without suffix."""

    model_config = ConfigDict(extra="forbid")

    sent: list[str] = Field(default_factory=list)
    withheld: list[str] = Field(default_factory=list)
    # The build that withheld them: another build tries them again.
    withheld_by: str = ""
    # The crash reports sent (`crash_reports.py`), by file name.
    crash_reports: list[str] = Field(default_factory=list)
    # The problem reports' files sent (`problem_report.py`), as `report-<time>/<file>`.
    reports: list[str] = Field(default_factory=list)


def _run_command(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a command and return what it printed, without raising on failure.

    Args:
        arguments: The command and its arguments.

    Returns:
        The finished command.
    """
    return subprocess.run(arguments, capture_output=True, text=True, check=False)  # noqa: S603


def keychain_token(run: CommandRunner = _run_command, platform: str = sys.platform) -> str | None:
    """Return the GitHub token kept in the macOS Keychain.

    Args:
        run: Runs a command; `security`, macOS's own, reads the Keychain.
        platform: The system; only a Mac has the Keychain.

    Returns:
        The token; None off a Mac, or when the Keychain has none.
    """
    if platform != "darwin":
        return None
    finished = run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"])
    token = finished.stdout.strip()
    return token if finished.returncode == 0 and token else None


def recording_stem(recording_path: Path) -> str:
    """Return a recording's name without its suffix.

    Args:
        recording_path: The recording.

    Returns:
        The name.
    """
    return recording_path.name.removesuffix(COMPRESSED_SUFFIX).removesuffix(PLAIN_SUFFIX)


def finish_interrupted_recordings(directory: Path) -> list[Path]:
    """Compress each recording the engine stopped in the middle of, so that it can be sent.

    A recording is written plain and compressed when it is closed; one a crash left plain is
    never closed. Its lines are kept as they are, the reader skipping a last one cut off part
    way. A recording a live engine holds, this one or another, is left alone
    (`writer.claimed_leftover`): a second engine on the same folder cuts no game in two. One that
    cannot be opened, locked or compressed is named in the log and passed over.

    The compressed file gets its name only when it is complete (`writer.compress_recording`), so
    a stop in the middle leaves the plain file and nothing under the recording's name. A
    compressed file found beside its plain file is made again from it: the plain file holds
    all there is, and the other may be one cut short before this was so. An empty plain file,
    as a full disk leaves one, holds no game: it is removed, not made a recording nothing reads.
    A plain anonymized copy is no recording but what an interrupted `leagueasymode anonymize`
    left, perhaps beside a whole copy: it is left alone.

    Args:
        directory: The recordings' folder.

    Returns:
        The compressed recordings.
    """
    if not directory.is_dir():
        return []
    finished = []
    for plain_path in sorted(directory.glob(f"*{PLAIN_SUFFIX}")):
        if recording_stem(plain_path).endswith(ANONYMIZED_SUFFIX):
            continue
        try:
            with claimed_leftover(plain_path) as is_claimed:
                if not is_claimed:
                    logger.info("left %s alone: a running engine may write it", plain_path.name)
                    continue
                if plain_path.stat().st_size == 0:
                    plain_path.unlink()
                    logger.info("removed %s, which holds nothing", plain_path.name)
                    continue
                finished.append(compress_recording(plain_path))
        except OSError as error:
            # A leftover that cannot be finished now (a full disk, a file that does not open)
            # must not keep the engine from starting: it stays plain, whole, for the next start.
            logger.warning(
                "could not finish %s (%s): left as it is", plain_path.name, type(error).__name__
            )
            continue
        logger.info("finished %s, which a stop of the engine had left open", plain_path.name)
    return finished


def finished_recordings(directory: Path) -> list[Path]:
    """Return the finished recordings in a folder, oldest name first, anonymized copies left out.

    A recording is finished once it is compressed; one still being written is plain.

    Args:
        directory: The recordings' folder.

    Returns:
        The recordings.
    """
    if not directory.is_dir():
        return []
    return sorted(
        path
        for path in directory.glob(f"*{COMPRESSED_SUFFIX}")
        if not recording_stem(path).endswith(ANONYMIZED_SUFFIX)
    )


def close_stale_recordings(
    directory: Path, now_seconds: float, *, on_left_open: Callable[[str], None] | None = None
) -> list[Path]:
    """Close the recordings an engine left open, so that they are finished and can be sent.

    A recording stays open after its game until the League client gives the match timeline, up to
    ten minutes; an app quit or updated in that time left it open for good, and none of the owner's
    games was sent. One untouched for `STALE_RECORDING_SECONDS` is taken to be written by no
    engine any more, and is closed only when no live engine holds it (`writer.claimed_leftover`):
    a game paused for longer than that stays its engine's.

    Args:
        directory: The recordings' folder.
        now_seconds: The time now, as `time.time()` gives it.
        on_left_open: Told why, in a few words, for each recording that a later call may close: the
            disk would not take it, or it was touched too lately though no engine holds it. Not
            for one that is no recording, or that the system gives nobody to read; None to tell
            nothing.

    Returns:
        The recordings closed.
    """
    if not directory.is_dir():
        return []
    closed: list[Path] = []
    for plain_path in sorted(directory.glob(f"*{PLAIN_SUFFIX}")):
        stem = plain_path.name.removesuffix(PLAIN_SUFFIX)
        if stem.endswith(ANONYMIZED_SUFFIX):
            continue
        try:
            untouched_seconds = now_seconds - plain_path.stat().st_mtime
            with claimed_leftover(plain_path) as is_claimed:
                if not is_claimed:
                    continue
                if untouched_seconds < STALE_RECORDING_SECONDS:
                    # Its first line tells whether it is a recording, and so ever closed.
                    next(iter_recording_lines(plain_path))
                    if on_left_open is not None:
                        on_left_open(REASON_LEFT_OPEN_LATELY)
                    continue
                closed.append(close_unfinished_recording(plain_path, REASON_CLOSED_LATER))
        except (OSError, RecordingFormatError) as error:
            # One file that cannot be read must not stop the round: it is named, and passed over.
            logger.warning(
                "the recording %s left open could not be closed (%s): passed over",
                plain_path.name,
                type(error).__name__,
            )
            if on_left_open is not None and isinstance(error, OSError) and _can_be_read(plain_path):
                on_left_open(_disk_refusal_text(error))
            continue
        logger.info("closed %s, which an engine had left open", plain_path.name)
    return closed


class SendRefusedError(Exception):
    """GitHub would not take a game, or the disk its copy: the round stops, the next tries again."""


class WithheldError(Exception):
    """No copy of a game can be made, so it is not sent; the message says why in a few words."""


class GameSender:
    """Sends the finished recordings not yet sent, anonymized, one round at a time."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        recordings_directory: Path,
        repository: str,
        *,
        token_source: Callable[[], str | None],
        api_base_url: str = GITHUB_API_BASE_URL,
        tls_context: ssl.SSLContext | None = None,
        status: StatusBoard | None = None,
        build: str = "",
        setting_problem: str | None = None,
        is_game_running: Callable[[], bool] = lambda: False,
    ) -> None:
        """Keep where the games are and where they go.

        Args:
            session: The HTTP session.
            recordings_directory: The recordings' folder, where the sent log is kept too.
            repository: `owner/name` of the repository the games go to; empty sends nothing.
            token_source: Returns the GitHub token, or None while there is none.
            api_base_url: GitHub's API, or a stand-in's.
            tls_context: The context for HTTPS, which trusts the system's certificates; None for
                a stand-in over plain HTTP.
            status: Told how sending stands; None to tell nothing.
            build: The running build (`build_info.build_label`); the games another build withheld
                are tried again.
            setting_problem: What is wrong with a setting that says where games go, for the
                status page; nothing is sent then. None when they are all right.
            is_game_running: Whether a game is on now, to which a round may give way.
        """
        self.session: Final = session
        self.recordings_directory: Final = recordings_directory
        self.repository: Final = repository
        self.token_source: Final = token_source
        self.api_base_url: Final = api_base_url.rstrip("/")
        self.tls_context: Final = tls_context
        self.status: Final = status
        self.build: Final = build
        self.setting_problem: Final = setting_problem
        self.is_game_running: Final = is_game_running
        self._round_lock: Final = asyncio.Lock()
        # When each of the latest files was put, by the event loop's clock.
        self._put_at_seconds: Final[deque[float]] = deque(maxlen=MOST_FILES_A_MINUTE)
        # How the last round ended, a new object each time; None before the first one's end.
        self.last_round: FinishedRound | None = None

    @property
    def is_sending(self) -> bool:
        """Return whether a round is on its way.

        Returns:
            Whether it is.
        """
        return self._round_lock.locked()

    async def send_unsent(self, *, gives_way_to_a_game: bool = False) -> None:
        """Send every game not yet sent or withheld, recorded or fetched, and say how it went.

        Nothing that goes wrong here stops the overlay: it is logged and shown, and the next round
        tries again; `last_round` says whether one should start by itself (`sending_retries.py`).

        Args:
            gives_way_to_a_game: Whether to make no further copy once a game is running, and leave
                the games not sent yet to the round after it. Not for a round the player asks for.
        """
        async with self._round_lock:
            try:
                await self._send_round(gives_way_to_a_game=gives_way_to_a_game)
            except Exception as error:
                logger.exception("could not send the games")
                self._note(
                    "problem",
                    f"Could not send games ({type(error).__name__}): {SENDING_AGAIN_LATER}",
                    waits_for="another try",
                )

    def ask_for_another_round(self, reason: str) -> None:
        """Ask for a round after a pause, as after a refused one, for a game no round has seen yet.

        Nothing is asked for where no round sends anything: sending is off, or its setting refused.

        Args:
            reason: Why, for the status page, in words that "sending again later" may follow.
        """
        if self.setting_problem is None and self.repository:
            self._note("problem", f"{reason}: {SENDING_AGAIN_LATER}", waits_for="another try")

    async def _send_round(self, *, gives_way_to_a_game: bool) -> None:
        """Send every game not yet sent or withheld, recorded or fetched, and say how it went.

        Args:
            gives_way_to_a_game: Whether to make no further copy once a game is running.
        """
        if self.setting_problem is not None:
            self._note("problem", f"Nothing is sent: {self.setting_problem}")
            return
        if not self.repository:
            self._note("off", "Off: LEAGUEASYMODE_SEND_GAMES_TO is empty")
            return
        left_open_reasons: list[str] = []
        await asyncio.to_thread(
            close_stale_recordings,
            self.recordings_directory,
            time.time(),
            on_left_open=left_open_reasons.append,
        )
        log_path = self.recordings_directory / SENT_LOG_NAME
        sent_log, unsent_recordings = await asyncio.to_thread(
            self._log_and_unsent_in, self.recordings_directory
        )
        missed_log, unsent_missed_games = await asyncio.to_thread(
            self._log_and_unsent_in, self.recordings_directory / MISSED_GAMES_FOLDER
        )
        # Each game with where its copy goes, and the log that says so.
        unsent = [
            *((path, GAMES_FOLDER, sent_log) for path in unsent_recordings),
            *((path, MISSED_GAMES_FOLDER, missed_log) for path in unsent_missed_games),
        ]
        token = await asyncio.to_thread(self.token_source)
        if token is None:
            waiting_count = len(unsent) + len(left_open_reasons)
            unsent_text = f" ({waiting_count} not sent)" if waiting_count else ""
            self._note(
                "waiting",
                f"No GitHub token in the Keychain: games stay on this Mac{unsent_text}",
                waits_for="a token" if waiting_count else None,
            )
            return
        sent_count = 0
        withheld_reasons: list[str] = []
        reports_now: list[str] = []
        try:
            for game_index, (recording_path, repository_folder, games_log) in enumerate(unsent):
                if game_index > 0 and gives_way_to_a_game and self.is_game_running():
                    break
                stem = recording_stem(recording_path)
                self._say_on_the_page(
                    "waiting",
                    f"Sending games to {self.repository}: {sent_count} of {len(unsent)} sent",
                )
                try:
                    await self._send_one(recording_path, repository_folder, token)
                except WithheldError as reason:
                    withheld_reasons.append(str(reason))
                    games_log.withheld.append(stem)
                else:
                    sent_count += 1
                    games_log.sent.append(stem)
                games_log_path = recording_path.with_name(SENT_LOG_NAME)
                await asyncio.to_thread(_write_sent_log, games_log_path, games_log)
            for report_path in await asyncio.to_thread(self._unsent_crash_reports, sent_log):
                report_bytes = await asyncio.to_thread(report_path.read_bytes)
                await self._put(f"{CRASH_REPORTS_FOLDER}/{report_path.name}", report_bytes, token)
                sent_log.crash_reports.append(report_path.name)
                reports_now.append(report_path.name)
                await asyncio.to_thread(_write_sent_log, log_path, sent_log)
            for report_file in await asyncio.to_thread(self._unsent_report_files, sent_log):
                relative_name = f"{report_file.parent.name}/{report_file.name}"
                file_bytes = await asyncio.to_thread(report_file.read_bytes)
                await self._put(f"{REPORTS_FOLDER}/{relative_name}", file_bytes, token)
                sent_log.reports.append(relative_name)
                reports_now.append(relative_name)
                await asyncio.to_thread(_write_sent_log, log_path, sent_log)
        except SendRefusedError as refusal:
            self._note("problem", str(refusal), waits_for="another try")
            return
        self._note_round(
            sent_count,
            withheld_reasons,
            len(sent_log.sent) + len(missed_log.sent),
            left_open_reasons,
            held_back_count=len(unsent) - sent_count - len(withheld_reasons),
            report_count=len(reports_now),
        )

    def _log_and_unsent_in(self, directory: Path) -> tuple[SentLog, list[Path]]:
        """Return the sent log of a folder of games, and its games not yet sent or withheld.

        Args:
            directory: The recordings' folder, or that of the games fetched.

        Returns:
            The log, and the games, oldest name first.
        """
        sent_log = read_sent_log(directory / SENT_LOG_NAME)
        if sent_log.withheld_by != self.build:
            # Another build may hold the fix that this one's anonymizer lacked: try them again.
            sent_log.withheld = []
            sent_log.withheld_by = self.build
        done = {*sent_log.sent, *sent_log.withheld}
        return sent_log, [
            path for path in finished_recordings(directory) if recording_stem(path) not in done
        ]

    def _unsent_report_files(self, sent_log: SentLog) -> list[Path]:
        """Return the problem reports' files not yet sent, oldest report first.

        Args:
            sent_log: What was sent.

        Returns:
            The files.
        """
        reports_directory = self.recordings_directory / REPORTS_FOLDER
        if not reports_directory.is_dir():
            return []
        sent_names = set(sent_log.reports)
        return sorted(
            path
            for path in reports_directory.glob("*/*")
            if path.is_file() and f"{path.parent.name}/{path.name}" not in sent_names
        )

    def _unsent_crash_reports(self, sent_log: SentLog) -> list[Path]:
        """Return the crash reports not yet sent, oldest first.

        Args:
            sent_log: What was sent.

        Returns:
            The reports.
        """
        reports_directory = self.recordings_directory / CRASH_REPORTS_FOLDER
        if not reports_directory.is_dir():
            return []
        sent_names = set(sent_log.crash_reports)
        return sorted(
            path for path in reports_directory.glob("*.json") if path.name not in sent_names
        )

    async def _send_one(self, recording_path: Path, repository_folder: str, token: str) -> None:
        """Send one game's anonymized copy, unless it is there already.

        Args:
            recording_path: The recording.
            repository_folder: The folder of the repository its copy goes to.
            token: The GitHub token.

        Raises:
            WithheldError: No copy of it can be made.
            SendRefusedError: GitHub, or the way to it, would not take it, or the disk its copy.
        """
        copy_bytes = await _copy_to_send(recording_path)
        await self._put(
            _copy_path_in_repository(recording_path, repository_folder), copy_bytes, token
        )

    async def send_again(self, recording_path: Path, token: str) -> SentAgain:
        """Make one game's copy again and put it in the place of the one in the repository.

        GitHub replaces a file only for who names the content they replace, by its "sha". That is
        a new commit on that one file: the copy replaced stays in the repository's history, and no
        other file is asked for or put. A copy already the same makes no commit.

        Args:
            recording_path: The recording.
            token: The GitHub token.

        Returns:
            What became of the copy in the repository.

        Raises:
            WithheldError: No copy of it can be made.
            SendRefusedError: GitHub, or the way to it, would not take it, or the disk its copy.
        """
        async with self._round_lock:
            copy_bytes = await _copy_to_send(recording_path)
            repository_path = _copy_path_in_repository(recording_path, GAMES_FOLDER)
            replaced_sha = await self._sha_of(repository_path, token)
            if replaced_sha == git_blob_sha(copy_bytes):
                return "unchanged"
            is_put = await self._put(repository_path, copy_bytes, token, replaced_sha=replaced_sha)
            if not is_put:
                raise SendRefusedError("another copy of it was put there meanwhile")
            return "added" if replaced_sha is None else "replaced"

    async def _sha_of(self, repository_path: str, token: str) -> str | None:
        """Ask GitHub for the "sha" of a file's content, which replacing it takes.

        Args:
            repository_path: The file's path in the repository.
            token: The GitHub token.

        Returns:
            The sha; None when GitHub finds no such file, which it also says of a repository the
            token cannot see: putting the file there is then refused.

        Raises:
            SendRefusedError: GitHub, or the way to it, did not say.
        """
        answer_status, answer = await self._ask_github("GET", repository_path, token)
        if answer_status == HTTP_NOT_FOUND:
            return None
        sha = answer.get("sha") if isinstance(answer, dict) else None
        if answer_status != HTTP_OK or not isinstance(sha, str):
            raise SendRefusedError(self._refusal_text(answer_status, repository_path))
        return sha

    async def _put(
        self,
        repository_path: str,
        file_bytes: bytes,
        token: str,
        *,
        replaced_sha: str | None = None,
    ) -> bool:
        """Put a file in the repository, unless one is there already that is not to be replaced.

        Only a created or replaced file, and GitHub's 422 for a file already there, count as
        there; any other answer is a refusal said as what it is.

        Args:
            repository_path: Its path in the repository.
            file_bytes: Its content.
            token: The GitHub token.
            replaced_sha: The sha of the content it replaces; None to replace none.

        Returns:
            Whether it was put; False when one was there already, which is left as it is.

        Raises:
            SendRefusedError: GitHub, or the way to it, would not take it.
        """
        await self._wait_until_github_takes_another()
        file_name = repository_path.rpartition("/")[2]
        body = {"content": base64.b64encode(file_bytes).decode("ascii")}
        answer_status, answer = await self._ask_github(
            "PUT",
            repository_path,
            token,
            {**body, "message": f"Add {file_name}"}
            if replaced_sha is None
            else {
                **body,
                "message": f"Replace {file_name} with a copy made again",
                "sha": replaced_sha,
            },
        )
        if answer_status in {HTTP_CREATED, HTTP_OK}:
            return True
        answer_message = answer.get("message") if isinstance(answer, dict) else None
        is_already_there = (
            answer_status == HTTP_UNPROCESSABLE
            and isinstance(answer_message, str)
            and all(words in answer_message for words in ALREADY_THERE_WORDS)
        )
        if is_already_there:
            return False
        raise SendRefusedError(self._refusal_text(answer_status, repository_path))

    async def _wait_until_github_takes_another(self) -> None:
        """Wait while GitHub was given as many files in the last minute as it is given at most."""
        loop = asyncio.get_running_loop()
        if len(self._put_at_seconds) == self._put_at_seconds.maxlen:
            await asyncio.sleep(self._put_at_seconds[0] + FILE_COUNT_SECONDS - loop.time())
        self._put_at_seconds.append(loop.time())

    async def _ask_github(
        self,
        method: Literal["GET", "PUT"],
        repository_path: str,
        token: str,
        body: dict[str, str] | None = None,
    ) -> tuple[int, JsonValue]:
        """Ask GitHub's contents API about one file, or to put it.

        Args:
            method: Whether to ask or to put.
            repository_path: The file's path in the repository.
            token: The GitHub token.
            body: What is put; None to ask.

        Returns:
            The answer's HTTP status, and its JSON; None for an answer that is none.

        Raises:
            SendRefusedError: GitHub could not be reached.
        """
        quoted_path = urllib.parse.quote(repository_path)
        url = f"{self.api_base_url}/repos/{self.repository}/contents/{quoted_path}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "LeagueasyMode",
        }
        try:
            async with self.session.request(
                method,
                url,
                json=body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS),
                ssl=self.tls_context if self.tls_context is not None else True,
            ) as response:
                return response.status, await _json_of(response)
        except (aiohttp.ClientError, TimeoutError) as error:
            raise SendRefusedError(
                f"Could not reach GitHub ({type(error).__name__}): {SENDING_AGAIN_LATER}"
            ) from None

    def _refusal_text(self, answer_status: int, repository_path: str) -> str:
        """Say what an answer of GitHub's that took no file means, for the status page.

        Args:
            answer_status: The answer's HTTP status.
            repository_path: The file's path in the repository.

        Returns:
            The line.
        """
        if answer_status == HTTP_UNAUTHORIZED:
            return f"GitHub refused the token (401): nothing sent to {self.repository}"
        if answer_status == HTTP_FORBIDDEN:
            return (
                f"GitHub answered 403: the token may not write to {self.repository}, "
                "or too many requests"
            )
        if answer_status == HTTP_NOT_FOUND:
            return (
                f"GitHub answered 404: the token cannot see {self.repository}, or it does not exist"
            )
        if answer_status == HTTP_UNPROCESSABLE:
            file_name = repository_path.rpartition("/")[2]
            return f"GitHub answered 422: it would not take {file_name}; {SENDING_AGAIN_LATER}"
        if answer_status == HTTP_TOO_MANY_REQUESTS:
            return f"GitHub answered 429: too many requests; {SENDING_AGAIN_LATER}"
        return f"GitHub answered {answer_status}: {SENDING_AGAIN_LATER}"

    def _note_round(
        self,
        sent_count: int,
        withheld_reasons: list[str],
        total_sent: int,
        left_open_reasons: list[str],
        *,
        held_back_count: int = 0,
        report_count: int = 0,
    ) -> None:
        """Say how a round went.

        Args:
            sent_count: Games sent this round.
            withheld_reasons: Why each game withheld this round was.
            total_sent: Games sent in all.
            left_open_reasons: Why each recording left open could not be closed: another round
                follows for these.
            held_back_count: Games not copied because the round gave way to a game, after whose end
                another round follows.
            report_count: Crash and problem report files sent this round.
        """
        reports_text = f"; {report_count} report files sent" if report_count else ""
        if sent_count == 0 and not withheld_reasons and not left_open_reasons:
            if report_count:
                self._note("ok", f"No new games{reports_text}")
                return
            self._note("ok", f"Nothing new to send; {total_sent} sent to {self.repository} in all")
            return
        game_word = "game" if sent_count == 1 else "games"
        withheld_text = (
            f"; {len(withheld_reasons)} withheld: {', '.join(sorted(set(withheld_reasons)))}"
            if withheld_reasons
            else ""
        )
        sent_text = (
            f"Sent {sent_count} {game_word} to {self.repository}; {total_sent} sent in all"
            + withheld_text
            + reports_text
        )
        waiting_texts = [
            *([_left_open_text(left_open_reasons)] if left_open_reasons else []),
            *([f"{held_back_count} still to go"] if held_back_count else []),
        ]
        if not waiting_texts:
            self._note("problem" if withheld_reasons else "ok", sent_text)
            return
        has_done_anything = bool(sent_count or withheld_reasons or report_count)
        said_texts = [*([sent_text] if has_done_anything else []), *waiting_texts]
        self._note(
            "problem" if withheld_reasons or left_open_reasons else "waiting",
            f"{'; '.join(said_texts)}: {SENDING_AGAIN_LATER}",
            waits_for="the game's end" if held_back_count else "another try",
        )

    def _note(self, state: PartState, detail: str, *, waits_for: WaitsFor | None = None) -> None:
        """Say how a round ended, on the status page and in the log, and keep it.

        Args:
            state: The part's state.
            detail: What to say.
            waits_for: What the games it left wait for; None when no round should follow by itself.
        """
        logger.info("sending games: %s", detail)
        self.last_round = FinishedRound(state, detail, waits_for)
        self._say_on_the_page(state, detail)

    def _say_on_the_page(self, state: PartState, detail: str) -> None:
        """Say how sending stands, on the status page only.

        Args:
            state: The part's state.
            detail: What to say.
        """
        if self.status is not None:
            self.status.set_part("sending", state, detail)


def _left_open_text(left_open_reasons: list[str]) -> str:
    """Say how many recordings could not be closed, for the status page.

    Args:
        left_open_reasons: Why each could not, one or more.

    Returns:
        The words.
    """
    recordings_text = (
        "1 recording is"
        if len(left_open_reasons) == 1
        else f"{len(left_open_reasons)} recordings are"
    )
    reasons_text = ", ".join(sorted(set(left_open_reasons)))
    return f"{recordings_text} not closed yet ({reasons_text})"


def _copy_path_in_repository(recording_path: Path, repository_folder: str) -> str:
    """Return where a game's anonymized copy goes in the repository.

    Args:
        recording_path: The recording.
        repository_folder: The folder of the repository: a recording's, or a fetched game's.

    Returns:
        The path, `<folder>/<name>-anonymized.jsonl.xz`.
    """
    copy_name = f"{recording_stem(recording_path)}{ANONYMIZED_SUFFIX}{COMPRESSED_SUFFIX}"
    return f"{repository_folder}/{copy_name}"


async def _copy_to_send(recording_path: Path) -> bytes:
    """Make a game's anonymized copy, logging why when none can be made.

    Args:
        recording_path: The recording.

    Returns:
        The copy, compressed.

    Raises:
        WithheldError: No copy can be made of it: it is a copy already, or cannot be read.
        SendRefusedError: The copy could not be written, as on a full disk; the recording is fine.
    """
    try:
        return await _anonymized_copy_of(recording_path)
    except AlreadyAnonymizedError as error:
        logger.warning("withheld: %s", error)
        raise WithheldError("already an anonymized copy") from error
    except RecordingFormatError as error:
        logger.warning("withheld %s: %s", recording_path.name, error)
        raise WithheldError("could not be read") from error
    except OSError as error:
        # The system names no side: the recording read or the copy written. Reading it tells.
        if not await asyncio.to_thread(_can_be_read, recording_path):
            logger.warning("withheld %s: %s", recording_path.name, error)
            raise WithheldError("could not be read") from error
        logger.warning("no copy of %s could be written: %s", recording_path.name, error)
        raise SendRefusedError(
            f"Could not write a copy of a game ({_disk_refusal_text(error)}): {SENDING_AGAIN_LATER}"
        ) from error
    except Exception as error:
        logger.exception("withheld %s: it could not be read", recording_path.name)
        raise WithheldError("could not be read") from error


def _disk_refusal_text(error: OSError) -> str:
    """Say in a few words why the disk took no file, for the status page.

    Args:
        error: What writing the file raised.

    Returns:
        The words.
    """
    if error.errno in DISK_FULL_ERROR_NUMBERS:
        return "the disk is full"
    return f"{type(error).__name__}; the disk may be full"


def _can_be_read(recording_path: Path) -> bool:
    """Return whether the system gives every byte of a recording.

    Args:
        recording_path: The recording.

    Returns:
        Whether it opens and reads to its end; what it holds is not looked at.
    """
    try:
        recording_path.read_bytes()
    except OSError:
        return False
    return True


async def _anonymized_copy_of(recording_path: Path) -> bytes:
    """Make a game's anonymized copy in a thread, and end that thread when the caller is cancelled.

    Cancelling the wait for a thread leaves the thread running: an engine asked to stop lived on,
    at full CPU, for the rest of a copy whose folder was already gone. So the copy is told, and
    seen out, before the cancellation goes on; it ends at the line it is at.

    Args:
        recording_path: The recording.

    Returns:
        The copy, compressed.
    """
    is_given_up = threading.Event()
    with tempfile.TemporaryDirectory(prefix="leagueasymode-send-") as temporary_directory:
        plain_copy_path = Path(temporary_directory) / f"copy{PLAIN_SUFFIX}"

        def copy_bytes() -> bytes:
            return anonymize_recording(
                recording_path,
                plain_copy_path,
                is_strict=False,
                is_stop_requested=is_given_up.is_set,
            ).read_bytes()

        copying = asyncio.ensure_future(asyncio.to_thread(copy_bytes))
        try:
            return await asyncio.shield(copying)
        except asyncio.CancelledError:
            is_given_up.set()
            await asyncio.gather(copying, return_exceptions=True)
            raise


async def _json_of(response: aiohttp.ClientResponse) -> JsonValue:
    """Return what an answer of GitHub's API holds.

    Args:
        response: The answer.

    Returns:
        Its JSON; None when it is none.
    """
    try:
        answer: JsonValue = await response.json(content_type=None)
    except ValueError:
        return None
    return answer


def git_blob_sha(file_bytes: bytes) -> str:
    """Return the "sha" git, and so GitHub's contents API, knows a file's content by.

    Args:
        file_bytes: The content.

    Returns:
        The sha, in hexadecimal.
    """
    header = f"blob {len(file_bytes)}\0".encode()
    # git names content by SHA-1; it protects nothing here.
    return hashlib.sha1(header + file_bytes, usedforsecurity=False).hexdigest()


def note_sent(recordings_directory: Path, stem: str) -> None:
    """Note a game as sent in the sent log, so that no later round sends it.

    The log is read again for each game: the engine may be running, and writes it too.

    Args:
        recordings_directory: The recordings' folder.
        stem: The recording's name without its suffix.
    """
    log_path = recordings_directory / SENT_LOG_NAME
    sent_log = read_sent_log(log_path)
    if stem in sent_log.sent and stem not in sent_log.withheld:
        return
    if stem not in sent_log.sent:
        sent_log.sent.append(stem)
    sent_log.withheld = [withheld for withheld in sent_log.withheld if withheld != stem]
    _write_sent_log(log_path, sent_log)


def read_sent_log(log_path: Path) -> SentLog:
    """Return the sent log, empty when there is none or it cannot be read.

    Args:
        log_path: The log.

    Returns:
        The log.
    """
    try:
        return SentLog.model_validate_json(log_path.read_text())
    except (OSError, ValueError):
        return SentLog()


def _write_sent_log(log_path: Path, sent_log: SentLog) -> None:
    """Write the sent log, whole or not at all.

    Args:
        log_path: The log.
        sent_log: What it holds.
    """
    write_whole(log_path, json.dumps(sent_log.model_dump()) + "\n")
