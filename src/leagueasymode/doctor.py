"""Look recordings over: what each holds, how it ended, and the signs of a damaged copy.

`leagueasymode doctor <file or folder>` prints one line per recording: whether it is a recording
or an anonymized copy, the game's mode and queue, its map, patch and length, whether the game's
timeline, end-of-game block and details are in it, the kinds of events the game sent, and how the
recording ended. After those come the damage signs, which an anonymizer of an earlier version
left in the copies it made (review of 2026-12-22, A1 to A4):

- no integer zero in the game's whole answers that list players: zero was taken for an account
  number, and every 0 became its pseudonym, so nobody starts a game with 0 kills;
- champion aliases that read `Player N`: each champion's name was taken for a player's;
- the gameflow session's server address or spectator key kept in a copy;
- a JWT kept in a copy: the end-of-game block's chat token names the real game and account.

The last two belong in a recording as the game wrote it, so they are signs only in a copy. A file
that cannot be read is damaged too. The command ends with a summary line, and with a failure when
any recording shows a sign.
"""

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from leagueasymode.clock_text import game_time_text
from leagueasymode.kept_feed import feed_entries
from leagueasymode.league_client import GAMEFLOW_SESSION_PATH
from leagueasymode.patch_data import GAME_VERSION_PATH, game_version_of
from leagueasymode.recorder import (
    END_OF_GAME_STATS_PATH,
    GAME_DETAILS_PATH_TEMPLATE,
    TIMELINE_PATH_TEMPLATE,
)
from leagueasymode.recording.anonymize import (
    CHAMPION_DATA_PATH_PATTERN,
    JWT_PATTERN,
    NAME_PSEUDONYM_PREFIX,
    SESSION_SECRET_FIELDS,
    is_anonymized_copy,
)
from leagueasymode.recording.delta import apply_patch
from leagueasymode.recording.file_format import (
    COMPRESSED_SUFFIX,
    PLAIN_SUFFIX,
    ClientResource,
    RecordingEnded,
    RecordingFormatError,
    SnapshotDelta,
    SnapshotKeyframe,
)
from leagueasymode.recording.reader import iter_recording_lines

NO_INTEGER_ZERO_SIGN: Final = "no integer zero in the live snapshots"
RENAMED_ALIAS_SIGN: Final = 'champion aliases read "Player N"'
SERVER_ADDRESS_KEPT_SIGN: Final = "the server address or spectator key is kept"
JWT_KEPT_SIGN: Final = "a JWT is kept"
UNREADABLE_SIGN: Final = "cannot be read"
CHAMPION_ALIAS_FIELD: Final = "alias"
NAME_PSEUDONYM_PATTERN: Final = re.compile(rf"{NAME_PSEUDONYM_PREFIX}\d+")
NOT_KNOWN: Final = "?"


@dataclass(frozen=True)
class PayloadSigns:
    """What one payload of a recording shows of the damage signs."""

    has_integer_zero: bool
    has_token: bool
    has_session_secret: bool
    renamed_alias_count: int


@dataclass(frozen=True)
class RecordingCheckup:
    """What one recording holds, how it ended, and the damage signs it shows."""

    name: str
    is_copy: bool
    game_mode: str | None
    queue_description: str | None
    map_number: int | None
    game_version: str | None
    game_length_seconds: float | None
    has_timeline: bool
    has_end_of_game_block: bool
    has_game_details: bool
    event_counts: dict[str, int]
    ending: str | None
    damage_signs: tuple[str, ...]

    def describe(self) -> str:
        """Return the recording's line.

        Returns:
            One line: what the recording is and holds, then its damage signs or `no damage signs`.
        """
        length = (
            NOT_KNOWN
            if self.game_length_seconds is None
            else game_time_text(int(self.game_length_seconds))
        )
        events = ", ".join(f"{name} {count}" for name, count in sorted(self.event_counts.items()))
        parts = [
            "copy" if self.is_copy else "recording",
            f"mode {self.game_mode or NOT_KNOWN}, queue {self.queue_description or NOT_KNOWN}",
            f"map {NOT_KNOWN if self.map_number is None else self.map_number}",
            f"patch {self.game_version or NOT_KNOWN}",
            f"length {length}",
            f"timeline {_yes_or_no(self.has_timeline)},"
            f" end-of-game block {_yes_or_no(self.has_end_of_game_block)},"
            f" game details {_yes_or_no(self.has_game_details)}",
            f"events: {events or 'none'}",
            f"ended: {self.ending or 'no last line (cut off)'}",
            f"DAMAGE: {'; '.join(self.damage_signs)}" if self.damage_signs else "no damage signs",
        ]
        return f"{self.name}: {' | '.join(parts)}"


@dataclass(frozen=True)
class DoctorReport:
    """The doctor's lines for a file or a folder, and whether any recording is damaged."""

    lines: tuple[str, ...]
    is_any_damaged: bool


def examine_recordings(file_or_folder: Path) -> DoctorReport:
    """Look over one recording, or every recording of a folder, by name.

    Args:
        file_or_folder: A `.jsonl` or `.jsonl.xz` recording, or a folder of them.

    Returns:
        One line per recording and a summary line, and whether any shows a damage sign.
    """
    recording_paths = (
        sorted(
            path
            for path in file_or_folder.iterdir()
            if path.name.endswith((PLAIN_SUFFIX, COMPRESSED_SUFFIX))
        )
        if file_or_folder.is_dir()
        else [file_or_folder]
    )
    lines: list[str] = []
    sign_counts: Counter[str] = Counter()
    damaged_count = 0
    for recording_path in recording_paths:
        try:
            checkup = examine_recording(recording_path)
        except (RecordingFormatError, ValueError, OSError, EOFError) as error:
            # One bad file must not hide the others: it is counted, named, and the rest go on.
            lines.append(
                f"{recording_path.name}: DAMAGE: {UNREADABLE_SIGN} ({type(error).__name__})"
            )
            sign_counts[UNREADABLE_SIGN] += 1
            damaged_count += 1
            continue
        lines.append(checkup.describe())
        sign_counts.update(_sign_kind(sign) for sign in checkup.damage_signs)
        damaged_count += 1 if checkup.damage_signs else 0
    counts_by_sign = "; ".join(f"{sign}: {count}" for sign, count in sign_counts.items())
    summary = (
        f"{len(recording_paths)} recording(s): {damaged_count} with damage signs"
        + (f" ({counts_by_sign})" if counts_by_sign else "")
        + f", {len(recording_paths) - damaged_count} without"
    )
    return DoctorReport(lines=(*lines, summary), is_any_damaged=damaged_count > 0)


def examine_recording(recording_path: Path) -> RecordingCheckup:
    """Look one recording over.

    Args:
        recording_path: The recording.

    Returns:
        What it holds, how it ended, and its damage signs.

    Raises:
        RecordingFormatError: The file is not a recording.
        ValueError: A change cannot be applied to the answer before it.
    """
    is_copy = is_anonymized_copy(recording_path)
    client_answers: dict[str, JsonValue] = {}
    last_snapshot: JsonValue = None
    # The feed last seen, and the names of those a reconnect ended (`kept_feed.py`).
    last_feed: list[JsonValue] = []
    earlier_event_names: list[str] = []
    ending: str | None = None
    snapshot_with_players_count = 0
    has_integer_zero = False
    has_token = False
    has_session_secret = False
    renamed_alias_count = 0
    for record in iter_recording_lines(recording_path):
        if isinstance(record, RecordingEnded):
            ending = record.reason
        if isinstance(record, SnapshotDelta):
            last_snapshot = apply_patch(last_snapshot, record.operations)
        if isinstance(record, SnapshotKeyframe):
            last_snapshot = record.payload
        if isinstance(record, SnapshotKeyframe | SnapshotDelta):
            feed = feed_entries(last_snapshot)
            if feed and last_feed and feed[0] != last_feed[0]:
                earlier_event_names.extend(_event_names(last_feed))
            last_feed = feed or last_feed
        if not isinstance(record, SnapshotKeyframe | ClientResource):
            continue
        is_champion_data = (
            isinstance(record, ClientResource)
            and CHAMPION_DATA_PATH_PATTERN.search(record.path) is not None
        )
        signs = payload_signs(record.payload, is_champion_data=is_champion_data)
        has_token = has_token or signs.has_token
        if isinstance(record, SnapshotKeyframe):
            # An answer with no players (the loading screen, a spectated game) has no counters
            # that start at 0, so it says nothing about the zeros.
            has_players = bool(_child(record.payload, "allPlayers"))
            snapshot_with_players_count += 1 if has_players else 0
            has_integer_zero = has_integer_zero or (has_players and signs.has_integer_zero)
        else:
            client_answers[record.path] = record.payload
            has_session_secret = has_session_secret or signs.has_session_secret
            renamed_alias_count += signs.renamed_alias_count
    damage_signs_and_whether_shown = {
        NO_INTEGER_ZERO_SIGN: snapshot_with_players_count > 0 and not has_integer_zero,
        f"{renamed_alias_count} {RENAMED_ALIAS_SIGN}": renamed_alias_count > 0,
        SERVER_ADDRESS_KEPT_SIGN: is_copy and has_session_secret,
        JWT_KEPT_SIGN: is_copy and has_token,
    }
    session_game_data = _child(client_answers.get(GAMEFLOW_SESSION_PATH), "gameData")
    queue = _child(session_game_data, "queue")
    live_game_data = _child(last_snapshot, "gameData")
    game_id = _child(session_game_data, "gameId")
    game_mode = _child(live_game_data, "gameMode") or _child(queue, "gameMode")
    queue_description = _child(queue, "description")
    map_number = _child(live_game_data, "mapNumber") or _child(queue, "mapId")
    game_time_seconds = _child(live_game_data, "gameTime")
    return RecordingCheckup(
        name=recording_path.name,
        is_copy=is_copy,
        game_mode=game_mode if isinstance(game_mode, str) else None,
        queue_description=queue_description if isinstance(queue_description, str) else None,
        map_number=map_number if isinstance(map_number, int) else None,
        game_version=game_version_of(client_answers.get(GAME_VERSION_PATH)),
        game_length_seconds=(
            float(game_time_seconds) if isinstance(game_time_seconds, int | float) else None
        ),
        has_timeline=_is_answered(client_answers, TIMELINE_PATH_TEMPLATE.format(game_id=game_id)),
        has_end_of_game_block=_is_answered(client_answers, END_OF_GAME_STATS_PATH),
        has_game_details=_is_answered(
            client_answers, GAME_DETAILS_PATH_TEMPLATE.format(game_id=game_id)
        ),
        event_counts=dict(Counter([*earlier_event_names, *_event_names(last_feed)])),
        ending=ending,
        damage_signs=tuple(
            sign for sign, is_shown in damage_signs_and_whether_shown.items() if is_shown
        ),
    )


def payload_signs(payload: JsonValue, *, is_champion_data: bool) -> PayloadSigns:
    """Return what one payload shows of the damage signs.

    Args:
        payload: A whole answer of the game, or an answer of the client.
        is_champion_data: Whether it is the client's champion summary or a champion's file.

    Returns:
        Whether it holds an integer zero, a JWT and a session secret that is not blank, and how
        many of its champion aliases read as a player's pseudonym.
    """
    has_integer_zero = False
    has_token = False
    has_session_secret = False
    renamed_alias_count = 0
    for field_name, leaf in _leaves(payload, None):
        if isinstance(leaf, str):
            has_token = has_token or JWT_PATTERN.search(leaf) is not None
            is_renamed_alias = (
                is_champion_data
                and field_name == CHAMPION_ALIAS_FIELD
                and NAME_PSEUDONYM_PATTERN.fullmatch(leaf) is not None
            )
            renamed_alias_count += 1 if is_renamed_alias else 0
        elif isinstance(leaf, int) and not isinstance(leaf, bool):
            has_integer_zero = has_integer_zero or leaf == 0
        # A blanked secret is "" or 0; anything else under its field was kept.
        if field_name in SESSION_SECRET_FIELDS and isinstance(leaf, str | int) and leaf:
            has_session_secret = True
    return PayloadSigns(
        has_integer_zero=has_integer_zero,
        has_token=has_token,
        has_session_secret=has_session_secret,
        renamed_alias_count=renamed_alias_count,
    )


def _leaves(value: JsonValue, field_name: str | None) -> Iterator[tuple[str | None, JsonValue]]:
    """Yield every value inside a JSON value that is not an object or an array, with its key.

    Args:
        value: The value.
        field_name: The key it sits under, or None at the top.

    Yields:
        Each such value and the nearest key above it.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _leaves(item, key)
    elif isinstance(value, list):
        for item in value:
            yield from _leaves(item, field_name)
    else:
        yield field_name, value


def _child(value: JsonValue, key: str) -> JsonValue:
    """Return what an object holds under a key, or None when it is no object or has no such key.

    Args:
        value: The value.
        key: The key.

    Returns:
        The child, or None.
    """
    return value.get(key) if isinstance(value, dict) else None


def _is_answered(client_answers: dict[str, JsonValue], path: str) -> bool:
    """Return whether the client answered a path with something, and not with an error.

    Args:
        client_answers: The client's answers by path.
        path: The path.

    Returns:
        Whether the answer is an object that holds something and names no HTTP error.
    """
    answer = client_answers.get(path)
    return isinstance(answer, dict) and bool(answer) and "httpStatus" not in answer


def _event_names(feed: list[JsonValue]) -> list[str]:
    """Return the name of each event a feed lists.

    Args:
        feed: The feed's entries.

    Returns:
        The events' names, in order.
    """
    names = [_child(event, "EventName") for event in feed]
    return [name for name in names if isinstance(name, str)]


def _sign_kind(sign: str) -> str:
    """Return a damage sign without its count, to count the recordings that show it.

    Args:
        sign: The sign as a recording's line gives it.

    Returns:
        The sign's kind.
    """
    return RENAMED_ALIAS_SIGN if sign.endswith(RENAMED_ALIAS_SIGN) else sign


def _yes_or_no(is_present: bool) -> str:
    """Return `yes` or `no`.

    Args:
        is_present: The answer.

    Returns:
        The word.
    """
    return "yes" if is_present else "no"
