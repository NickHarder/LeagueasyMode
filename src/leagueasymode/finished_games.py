"""A finished recording, read for how its game ended and with no estimator run on it.

`scoring.read_recorded_game` runs every tracker through a recording, some 3 to 10 seconds a game on
the recorded ones. What asks only for the game's last answer, whose feed and scoreboard hold the
whole game, and for what the League client said of it reads the recording here instead, in under
half a second.
"""

import collections
import datetime
import itertools
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from leagueasymode.game_state import GameSnapshot
from leagueasymode.kept_feed import FeedTracker, feed_entries
from leagueasymode.recording.file_format import (
    COMPRESSED_SUFFIX,
    PLAIN_SUFFIX,
    ClientResource,
    GameFrame,
    RecordingStarted,
)
from leagueasymode.recording.reader import iter_game_frames, iter_recording_lines
from leagueasymode.recording.sender import ANONYMIZED_SUFFIX, recording_stem
from leagueasymode.scoring import RecordedGame


@dataclass(frozen=True)
class FinishedGame:
    """A recording's start, its game's last answer and the client's answers."""

    started_at: datetime.datetime
    # The game's last answer alone, or none when no answer could be read, and what the trackers
    # would have seen left empty: enough for whatever reads only how the game ended.
    game: RecordedGame

    @property
    def last_snapshot(self) -> GameSnapshot | None:
        """The game's last answer.

        Returns:
            It; None when the recording holds no answer that can be read.
        """
        return self.game.minute_snapshots[-1] if self.game.minute_snapshots else None


def recordings_in(file_or_folder: Path) -> list[Path]:
    """Return the recordings a path names: itself, or those of a folder, by name.

    In a folder that holds a recording and its anonymized copy, the copy is left out: both are one
    game.

    Args:
        file_or_folder: A recording, or a folder of them.

    Returns:
        The recordings.
    """
    if not file_or_folder.is_dir():
        return [file_or_folder]
    recording_paths = sorted(
        path
        for path in file_or_folder.iterdir()
        if path.name.endswith((PLAIN_SUFFIX, COMPRESSED_SUFFIX))
    )
    stems = {recording_stem(path) for path in recording_paths}
    return [
        path
        for path in recording_paths
        if not (
            recording_stem(path).endswith(ANONYMIZED_SUFFIX)
            and recording_stem(path).removesuffix(ANONYMIZED_SUFFIX) in stems
        )
    ]


def finished_recordings_in(recordings_directory: Path) -> list[Path]:
    """Return the finished recordings of a folder; one still being written is plain, and is not.

    Args:
        recordings_directory: The folder.

    Returns:
        The recordings, by name; none without the folder.
    """
    if not recordings_directory.is_dir():
        return []
    return [
        path
        for path in recordings_in(recordings_directory)
        if path.name.endswith(COMPRESSED_SUFFIX)
    ]


def read_finished_game(recording_path: Path) -> FinishedGame:
    """Read when a recording started, its game's last answer and the client's answers.

    Args:
        recording_path: The recording.

    Returns:
        The finished game.

    Raises:
        RecordingFormatError: The file is not a recording this version can read.
        ValueError: A change cannot be applied to the answer before it.
    """
    lines = iter_recording_lines(recording_path)
    header = next(lines)
    # The reader yields nothing before it has checked that the first line is a header.
    assert isinstance(header, RecordingStarted)
    client_resources = {
        line.path: line.payload for line in lines if isinstance(line, ClientResource)
    }
    return FinishedGame(
        started_at=header.started_at,
        game=RecordedGame(
            minute_snapshots=tuple(_last_snapshots(recording_path)),
            client_resources=client_resources,
            minute_gold_estimates={},
            minute_level_estimates={},
            trips_seen={},
            minute_position_estimates={},
            minute_jungle_camps={},
            control_wards_seen={},
            minute_win_features={},
            fight_snapshots={},
            contest_moments={},
        ),
    )


def _last_snapshots(recording_path: Path) -> list[GameSnapshot]:
    """Return a recording's last answer, alone, with the game's whole feed.

    Of the answers before it only the last of each feed is read: a feed that a reconnect started
    over holds nothing from before it (`kept_feed.py`).

    Args:
        recording_path: The recording.

    Returns:
        The last answer; nothing without one, or when it cannot be read.
    """
    feed_tracker = FeedTracker()
    whole_answers = [
        [feed_tracker.with_whole_feed(snapshot) for snapshot in _snapshots_of(frame)]
        for _, frames in itertools.groupby(
            iter_game_frames(recording_path), key=lambda frame: feed_entries(frame.payload)[:1]
        )
        for frame in collections.deque(frames, maxlen=1)
    ]
    return whole_answers[-1] if whole_answers else []


def _snapshots_of(frame: GameFrame) -> list[GameSnapshot]:
    """Return an answer of the game read, alone; nothing when it cannot be.

    Args:
        frame: The answer.

    Returns:
        The snapshot, or nothing.
    """
    try:
        return [GameSnapshot.model_validate(frame.payload)]
    except ValidationError:
        return []
