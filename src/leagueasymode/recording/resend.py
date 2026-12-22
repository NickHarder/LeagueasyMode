"""Sending games again: a repaired copy in the place of each one already in the repository.

The copies an earlier anonymizer made are damaged for good (a true zero cannot be told from the
small number put in its place), so the repair is a new copy of each raw recording still on this
machine. `leagueasymode resend` lists them, and with `--confirm` sends each through the sender's own
code (`GameSender.send_again`): a new commit on that game's file, never a deletion, and nothing else
in the repository is touched. A game whose raw recording is gone keeps the copy it has.

`resent-games.json` beside the recordings lists the games sent again and by which anonymizer
(`ANONYMIZER_VERSION`), so a round that was stopped goes on where it was. It is a file of its own,
not a part of `sent-games.json`, because an engine older than this command refuses a sent log with
a field it does not know, and would then send every game anew.
"""

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from leagueasymode.atomic_write import write_whole
from leagueasymode.recording.anonymize import ANONYMIZER_VERSION
from leagueasymode.recording.sender import (
    SENDING_AGAIN_LATER,
    SENT_LOG_NAME,
    GameSender,
    SendRefusedError,
    SentAgain,
    WithheldError,
    finished_recordings,
    note_sent,
    read_sent_log,
    recording_stem,
)

RESENT_LOG_NAME: Final = "resent-games.json"
NOTHING_TO_SEND_LINE: Final = "Nothing to send again."
OUTCOME_TEXTS: Final[dict[SentAgain, str]] = {
    "replaced": "copy replaced",
    "added": "sent",
    "unchanged": "its copy was this one already",
}


class ResentLog(BaseModel):
    """Which games were sent again by one version of the anonymizer, by recording name."""

    model_config = ConfigDict(extra="forbid")

    anonymizer_version: int = ANONYMIZER_VERSION
    games: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ResendPlan:
    """What sending again would do, found on this machine alone."""

    # The raw recordings here not yet sent again, oldest name first.
    games_to_send: tuple[Path, ...]
    # Of all games, those sent before, by recording name.
    sent_before: frozenset[str]
    already_sent_again_count: int
    # The games sent whose recording is not here any more, by name.
    without_a_recording: tuple[str, ...]

    def preview_lines(self, repository: str) -> list[str]:
        """Return what would be done, a line a game.

        Args:
            repository: Where the games would go.

        Returns:
            The lines.
        """
        game_lines = [
            f"{stem}: would be anonymized again, and its copy replaced"
            if stem in self.sent_before
            else f"{stem}: not sent yet, would be anonymized and sent"
            for stem in map(recording_stem, self.games_to_send)
        ]
        closing_line = (
            f"{_games_text(len(self.games_to_send))} would go to {repository}."
            " Nothing was sent: add --confirm to send them."
            if self.games_to_send
            else NOTHING_TO_SEND_LINE
        )
        return [*self.left_alone_lines(), *game_lines, *self.lost_lines(), closing_line]

    def left_alone_lines(self) -> list[str]:
        """Return the line on the games already sent again, or none."""
        if not self.already_sent_again_count:
            return []
        return [f"{_games_text(self.already_sent_again_count)} already sent again: left alone"]

    def lost_lines(self) -> list[str]:
        """Return a line for each game sent whose recording is gone."""
        return [
            f"{stem}: sent, but its recording is not on this machine any more:"
            " its copy stays as it is"
            for stem in self.without_a_recording
        ]


def plan_resend(recordings_directory: Path) -> ResendPlan:
    """Return what sending again would do. Nothing is asked of GitHub, and nothing written.

    Args:
        recordings_directory: The recordings' folder.

    Returns:
        The plan.
    """
    recordings = finished_recordings(recordings_directory)
    sent_before = read_sent_log(recordings_directory / SENT_LOG_NAME).sent
    sent_again = set(_read_resent_log(recordings_directory / RESENT_LOG_NAME).games)
    games_to_send = tuple(path for path in recordings if recording_stem(path) not in sent_again)
    stems_here = {recording_stem(path) for path in recordings}
    return ResendPlan(
        games_to_send=games_to_send,
        sent_before=frozenset(sent_before),
        already_sent_again_count=len(recordings) - len(games_to_send),
        without_a_recording=tuple(sorted(set(sent_before) - stems_here)),
    )


async def resend_games(
    game_sender: GameSender, plan: ResendPlan, token: str, say: Callable[[str], None]
) -> bool:
    """Send each game of a plan again, saying one line a game, and stop at GitHub's first refusal.

    Args:
        game_sender: The sender.
        plan: What to send.
        token: The GitHub token.
        say: Told each line.

    Returns:
        Whether every game's copy is now the one made here.
    """
    for line in plan.left_alone_lines():
        say(line)
    game_count = len(plan.games_to_send)
    up_to_date_count = 0
    closing_words = ""
    for game_number, recording_path in enumerate(plan.games_to_send, start=1):
        stem = recording_stem(recording_path)
        line_start = f"{game_number}/{game_count} {stem}: "
        try:
            outcome = await game_sender.send_again(recording_path, token)
        except WithheldError as reason:
            say(f"{line_start}left out, {reason}")
            continue
        except SendRefusedError as refusal:
            # The engine tries again by itself; this command does when it is run again.
            refusal_text = str(refusal).removesuffix(SENDING_AGAIN_LATER).rstrip(" ;:")
            say(f"{line_start}stopped here: {refusal_text}")
            closing_words = " Run it again to go on."
            break
        await asyncio.to_thread(_note_sent_again, game_sender.recordings_directory, stem)
        up_to_date_count += 1
        say(line_start + OUTCOME_TEXTS[outcome])
    for line in plan.lost_lines():
        say(line)
    say(
        f"{up_to_date_count} of {_games_text(game_count)} up to date in"
        f" {game_sender.repository}.{closing_words}"
        if game_count
        else NOTHING_TO_SEND_LINE
    )
    return up_to_date_count == game_count


def _games_text(game_count: int) -> str:
    """Return a number of games in words.

    Args:
        game_count: The number.

    Returns:
        `1 game`, `2 games`.
    """
    return f"{game_count} {'game' if game_count == 1 else 'games'}"


def _note_sent_again(recordings_directory: Path, stem: str) -> None:
    """Note a game as sent, and as sent again by this anonymizer.

    Args:
        recordings_directory: The recordings' folder.
        stem: The recording's name without its suffix.
    """
    note_sent(recordings_directory, stem)
    log_path = recordings_directory / RESENT_LOG_NAME
    earlier_games = _read_resent_log(log_path).games
    resent_log = ResentLog(games=[*earlier_games, stem])
    write_whole(log_path, json.dumps(resent_log.model_dump()) + "\n")


def _read_resent_log(log_path: Path) -> ResentLog:
    """Return the games sent again by this version of the anonymizer.

    Args:
        log_path: The log.

    Returns:
        The log; an empty one when there is none, it cannot be read, or an earlier version's
        copies are what it lists.
    """
    try:
        resent_log = ResentLog.model_validate_json(log_path.read_text())
    except (OSError, ValueError):
        return ResentLog()
    return resent_log if resent_log.anonymizer_version == ANONYMIZER_VERSION else ResentLog()
