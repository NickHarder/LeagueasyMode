"""Problem reports: one click on the Mac sends what is needed to find what went wrong.

The owner (2026-10-28) asked for "a snap shot way to upload issues for you easily": after the
first tests, each problem took rounds of describing, screenshots and guesses. "Report a problem…"
in the app's menu, or its shortcut, asks the engine for a report, which goes to
`reports/report-<time>/` beside the recordings and is sent to the games' repository at once
(`recording/sender.py`):

- `report.json`: when, the build, the player's note if they wrote one, the app's own lines from
  its menu (the engine, the overlay page, League's window, the keyboard), the status page's report,
  and the names of the crash reports so far;
- `engine-log.txt` and `previous-engine-log.txt`: the end of this run's engine log and of the run
  before, which holds the reason when the engine stopped and the app started it again;
- `game-so-far.jsonl.xz`: the newest recording, anonymized as every sent game is.

Every name the engine has seen in a game's answer, and the player's home folder, are scrubbed from
the note and the logs; the game is anonymized or left out, never sent as it is. The names of the
run before are gone with it, so its log goes without what may hold one: of each error it keeps the
kind and the lines of code it passed through, as a crash report does, not the message.
"""

import datetime
import logging
import re
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, JsonValue

from leagueasymode.build_info import build_label
from leagueasymode.crash_reports import CRASH_REPORTS_FOLDER
from leagueasymode.engine_status import EngineStatus
from leagueasymode.recording.anonymize import (
    AlreadyAnonymizedError,
    CopyStoppedError,
    anonymize_recording,
)
from leagueasymode.recording.file_format import COMPRESSED_SUFFIX, PLAIN_SUFFIX

REPORTS_FOLDER: Final = "reports"
LOG_TAIL_LINES: Final = 500
SCRUBBED_NAME: Final = "[player]"
# A name shorter than this is a part of too many words, or one itself ("in", "at"), to be replaced
# wherever it stands.
SHORTEST_NAME_NO_WORD_HOLDS: Final = 3
LEFT_OUT: Final = "[left out: may hold a name]"
# How a line the engine logs begins (`logging.basicConfig` in `cli.py`): its time and level.
LOGGED_LINE_PATTERN: Final = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} [A-Z]+ ")
TRACEBACK_START: Final = "Traceback (most recent call last):"
# The line under a traceback's code: the error's kind, and its message when it has one.
ERROR_LINE_PATTERN: Final = re.compile(r"([\w.]+)(: .*)?")
# What Python writes between an error and the one it led to.
BETWEEN_TRACEBACKS: Final = frozenset(
    {
        "",
        "The above exception was the direct cause of the following exception:",
        "During handling of the above exception, another exception occurred:",
    }
)
# How Python draws a group of errors: its first line, the frame its lines stand in, and the rule
# before each error of the group and after the last.
GROUP_START_PATTERN: Final = re.compile(
    r" *[+|] Exception Group Traceback \(most recent call last\):"
)
GROUP_FRAME_PATTERN: Final = re.compile(r"( *\| ?)(.*)")
GROUP_RULE_PATTERN: Final = re.compile(r" *\+(?:(?:-\+)?-{16} (?:\d+|\.\.\.) -{16}|-{36})")
NAME_FIELDS: Final = ("summonerName", "riotId", "riotIdGameName")
RIOT_ID_SEPARATOR: Final = "#"

logger = logging.getLogger(__name__)


class RecordingFile(BaseModel):
    """A file in the recordings' folder, by name: a recording's name holds its time, no player."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    size_bytes: int
    modified_at: datetime.datetime


class ProblemReport(BaseModel):
    """What a problem report says, beside the logs and the game it carries."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    made_at: datetime.datetime
    build: str
    note: str
    app_facts: dict[str, str]
    status: EngineStatus
    crash_reports: list[str]
    # What was recorded, closed (`.jsonl.xz`) or left open (`.jsonl`), and the sent log.
    recordings: list[RecordingFile] = []


def player_identities(payload: JsonValue | None) -> set[str]:
    """Return every name a game's answer gives its players.

    Args:
        payload: The game's answer; None when there was none.

    Returns:
        Each summoner name, Riot ID, and Riot ID's game name.
    """
    players = payload.get("allPlayers") if isinstance(payload, dict) else None
    identities: set[str] = set()
    for player in players if isinstance(players, list) else []:
        if not isinstance(player, dict):
            continue
        for field_name in NAME_FIELDS:
            name = player.get(field_name)
            if isinstance(name, str) and name:
                identities.update({name, name.partition(RIOT_ID_SEPARATOR)[0]})
    return identities


def scrub(text: str, identities: Iterable[str], home_directory: Path) -> str:
    """Return a text without the players' names and the player's home folder.

    A name of one or two letters may be a word of the text's own, so it goes only where it stands
    as a value: alone in quotes, as errors write what they were given, or before a Riot ID's tag.

    Args:
        text: The text.
        identities: The names to take out.
        home_directory: The home folder, shown as `~`.

    Returns:
        The text, each name `[player]`.
    """
    scrubbed = text.replace(str(home_directory), "~")
    for identity in sorted(identities, key=len, reverse=True):
        if len(identity) >= SHORTEST_NAME_NO_WORD_HOLDS or not identity.isascii():
            scrubbed = scrubbed.replace(identity, SCRUBBED_NAME)
        elif identity:
            name = re.escape(identity)
            value_pattern = rf"""(?<=['"]){name}(?=\\?['"])|(?<!\w){name}(?=#\w)"""
            scrubbed = re.sub(value_pattern, SCRUBBED_NAME, scrubbed)
    return scrubbed


def without_possible_names(log_text: str) -> str:
    """Return a log without what may hold a player's name, for a run whose names are not known.

    What stays is the engine's own words, which name no player: the lines it logs, and of an error
    its kind and the code it passed through. An error's message goes, whole, also that of an error
    in a group, which Python draws inside a frame. In any other line,
    such as one of `uv`'s or a traceback's note, what is from the first quote on goes, since a value
    is written in quotes. A line that still holds a "#" may hold a Riot ID, and goes.

    Args:
        log_text: The log, from its start: a line's place says whether it is an error's message.

    Returns:
        The log, `LEFT_OUT` in the place of what was left out.
    """
    kept_lines: list[str] = []
    is_in_code = False
    is_in_message = False
    is_in_group = False
    for whole_line in log_text.splitlines():
        logged_start = LOGGED_LINE_PATTERN.match(whole_line)
        if logged_start is not None:
            is_in_code = is_in_message = is_in_group = False
            kept_lines.append(
                f"{logged_start.group()}{LEFT_OUT}" if "#" in whole_line else whole_line
            )
            continue
        framed_line = GROUP_FRAME_PATTERN.fullmatch(whole_line) if is_in_group else None
        frame, line = framed_line.groups() if framed_line is not None else ("", whole_line)
        if GROUP_START_PATTERN.fullmatch(whole_line):
            is_in_code = is_in_group = True
            is_in_message = False
            kept_lines.append(whole_line)
        elif line == TRACEBACK_START or (is_in_group and GROUP_RULE_PATTERN.fullmatch(line)):
            # Under a rule an error with no code of its own follows at once.
            is_in_code = True
            is_in_message = False
            kept_lines.append(whole_line)
        elif is_in_code and line.startswith(" "):
            kept_lines.append(whole_line)
        elif is_in_code:
            is_in_code = False
            is_in_message = True
            kept_lines.append(f"{frame}{_error_kind(line)}")
        elif not is_in_message:
            kept_lines.append(_before_a_value(whole_line))
        elif line in BETWEEN_TRACEBACKS:
            kept_lines.append(whole_line)
    return "".join(f"{line}\n" for line in kept_lines)


def _error_kind(error_line: str) -> str:
    """Return the line under a traceback's code without the error's message.

    Args:
        error_line: The line, such as `ValueError: no such player`.

    Returns:
        The error's kind, and that its message was left out when it has one.
    """
    error_match = ERROR_LINE_PATTERN.fullmatch(error_line)
    if error_match is None:
        return LEFT_OUT
    kind, message = error_match.groups()
    return kind if message is None else f"{kind}: {LEFT_OUT}"


def _before_a_value(line: str) -> str:
    """Return a line that is not the engine's own up to the first value it may hold.

    Args:
        line: The line.

    Returns:
        The line up to its first quote; nothing of it when a Riot ID may stand before that.
    """
    before_quote = re.split(r"['\"]", line, maxsplit=1)[0]
    if "#" in before_quote:
        return LEFT_OUT
    return line if before_quote == line else f"{before_quote}{LEFT_OUT}"


def make_problem_report(
    *,
    recordings_directory: Path,
    note: str,
    app_facts: dict[str, str],
    status_report: EngineStatus,
    engine_log: Path | None,
    identities: set[str],
    home_directory: Path,
    now: datetime.datetime,
    is_stop_requested: Callable[[], bool] = lambda: False,
) -> Path:
    """Write a problem report into its own folder, ready to be sent.

    Args:
        recordings_directory: The recordings' folder; the report goes in its `reports/`.
        note: What the player wrote; empty when nothing.
        app_facts: The app's own lines, by name.
        status_report: The status page's report.
        engine_log: This run's engine log; None when the app keeps none.
        identities: Every name seen in a game's answer this run.
        home_directory: The home folder, scrubbed from every text.
        now: The time.
        is_stop_requested: Asked at each line of the game copied; a yes leaves the game out, so
            that an engine asked to stop does not wait for the copy.

    Returns:
        The report's folder.
    """
    report_directory = recordings_directory / REPORTS_FOLDER / f"report-{now:%Y-%m-%dT%H-%M-%SZ}"
    report_directory.mkdir(parents=True, exist_ok=True)
    crash_directory = recordings_directory / CRASH_REPORTS_FOLDER
    report = ProblemReport(
        made_at=now,
        build=build_label(),
        note=scrub(note, identities, home_directory),
        app_facts={
            name: scrub(value, identities, home_directory) for name, value in app_facts.items()
        },
        status=status_report,
        crash_reports=sorted(path.name for path in crash_directory.glob("*.json"))
        if crash_directory.is_dir()
        else [],
        recordings=_recording_files(recordings_directory),
    )
    (report_directory / "report.json").write_text(report.model_dump_json(indent=2) + "\n")
    if engine_log is not None:
        _copy_the_logs(engine_log, report_directory, identities, home_directory)
    _copy_the_game_so_far(recordings_directory, report_directory, is_stop_requested)
    return report_directory


def _recording_files(recordings_directory: Path) -> list[RecordingFile]:
    """Return the files directly in the recordings' folder, by name.

    Args:
        recordings_directory: The recordings' folder.

    Returns:
        Each file's name, size and time, by name.
    """
    files: list[RecordingFile] = []
    for path in sorted(recordings_directory.iterdir()):
        if not path.is_file():
            continue
        file_stat = path.stat()
        files.append(
            RecordingFile(
                name=path.name,
                size_bytes=file_stat.st_size,
                modified_at=datetime.datetime.fromtimestamp(file_stat.st_mtime, tz=datetime.UTC),
            )
        )
    return files


def _copy_the_logs(
    engine_log: Path, report_directory: Path, identities: set[str], home_directory: Path
) -> None:
    """Put the end of this run's engine log, and of the run before's, into the report.

    Args:
        engine_log: This run's engine log; the run before's is beside it.
        report_directory: The report's folder.
        identities: Every name seen in a game's answer this run.
        home_directory: The home folder, scrubbed from both.
    """
    if engine_log.is_file():
        log_end = _tail(engine_log.read_text(errors="replace"))
        (report_directory / "engine-log.txt").write_text(scrub(log_end, identities, home_directory))
    previous_log = engine_log.with_name("engine.1.log")
    if previous_log.is_file():
        scrubbed_log = scrub(previous_log.read_text(errors="replace"), identities, home_directory)
        (report_directory / "previous-engine-log.txt").write_text(
            _tail(without_possible_names(scrubbed_log))
        )


def _tail(log_text: str) -> str:
    """Return the last lines of a log.

    Args:
        log_text: The log.

    Returns:
        Its last `LOG_TAIL_LINES` lines.
    """
    lines = log_text.splitlines(keepends=True)
    return "".join(lines[-LOG_TAIL_LINES:])


def _copy_the_game_so_far(
    recordings_directory: Path, report_directory: Path, is_stop_requested: Callable[[], bool]
) -> None:
    """Put an anonymized copy of the newest recording into the report, if one can be made safely.

    Args:
        recordings_directory: The recordings' folder.
        report_directory: The report's folder.
        is_stop_requested: Asked at each line; a yes leaves the game out.
    """
    recordings = [
        *recordings_directory.glob(f"*{PLAIN_SUFFIX}"),
        *recordings_directory.glob(f"*{COMPRESSED_SUFFIX}"),
    ]
    games = [path for path in recordings if "-anonymized" not in path.name]
    if not games:
        return
    newest = max(games, key=lambda path: path.stat().st_mtime)
    with tempfile.TemporaryDirectory(prefix="leagueasymode-report-") as temporary_directory:
        try:
            copy = anonymize_recording(
                newest,
                Path(temporary_directory) / "game-so-far.jsonl",
                is_strict=False,
                is_stop_requested=is_stop_requested,
            )
        except CopyStoppedError:
            logger.info("left the game out of the report: the engine was asked to stop")
            return
        except AlreadyAnonymizedError as error:
            logger.warning("left the game out of the report: %s", error)
            return
        except Exception:
            logger.exception("left the game out of the report: it could not be read")
            return
        (report_directory / "game-so-far.jsonl.xz").write_bytes(copy.read_bytes())
