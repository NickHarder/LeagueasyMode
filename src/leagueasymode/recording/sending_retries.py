"""Another round of sending by itself, after one that left games waiting on this Mac.

A round runs when the engine starts, after each recorded game, and when the status page or a
problem report asks for one. Until 2026-12-22 nothing followed a round that failed: an app opened
at login, before the network was up, kept its games until the next recorded game or the next start.
Now, after a round that the network, GitHub or the disk refused, the next one starts in 1 minute,
then in 5, in 15, and every 30 minutes until one goes through; after one that found no GitHub token
while games wait, the token is looked for again every 30 minutes. A round started for any other
reason counts, and starts the pauses anew. A round that left nothing to send, or only games that
another build may be able to send, is followed by none; nor is one that found sending turned off.
A Mac that wakes up has no network for a moment: the pauses start anew then too, with a minute, and
no round is spent at once on a network that is not back.

A round makes a copy of each game, which takes seconds of one core: none is started here while a
game is running, but as soon as it is over. A round of the engine's own that a game begins in stops
after the copy it is making, and the rest go once that game is over.
"""

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final

from leagueasymode.clock_text import SECONDS_PER_MINUTE
from leagueasymode.recording.sender import SENDING_AGAIN_LATER, GameSender

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetryTimings:
    """How long after a failed round the next one starts, and how often to look whether it is time.

    Attributes:
        after_refusals_seconds: The pause after the first refused round in a row, after the
            second, and so on; the last one stands for every round after it.
        without_a_token_seconds: The pause after a round that found no token.
        look_interval_seconds: How often to look at how the last round ended, and at the clock.
        sleep_gap_seconds: Two looks further apart than this had the Mac asleep between them.
    """

    after_refusals_seconds: tuple[float, ...] = (60.0, 300.0, 900.0, 1800.0)
    without_a_token_seconds: float = 1800.0
    look_interval_seconds: float = 5.0
    sleep_gap_seconds: float = 120.0


RETRY_TIMINGS: Final = RetryTimings()


def seconds_awake_or_asleep() -> float:
    """Return a clock that only goes forward, and on a Mac goes on while the Mac sleeps.

    The event loop's own clock stands still in a sleeping Mac: a pause of 30 minutes begun before
    the night would have most of them left in the morning, and nothing would tell of the night. This
    one is `mach_continuous_time` there, by Apple's own `clock_gettime`.

    Returns:
        Seconds since some moment before the engine started.
    """
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)


async def retry_failed_rounds(
    game_sender: GameSender,
    send_round: Callable[[], Awaitable[None]],
    *,
    is_game_running: Callable[[], bool],
    stop_requested: asyncio.Event,
    timings: RetryTimings = RETRY_TIMINGS,
    clock: Callable[[], float] = seconds_awake_or_asleep,
) -> None:
    """Start another round after each one that left games waiting, until a stop is requested.

    Whoever started the last round, its end says whether another follows; so a round started
    elsewhere meanwhile is never doubled by one from here.

    Args:
        game_sender: The sender whose rounds to watch, and to follow.
        send_round: Runs one round of its, giving it up when a stop is requested.
        is_game_running: Whether a game is on now, in which no round is started here.
        stop_requested: Set to stop, which ends the wait at once.
        timings: The pauses.
        clock: Returns the seconds now; read once a look.
    """
    followed_round = None
    round_started_here = None
    round_put_off_after = None
    refusals_in_a_row = 0
    due_at_seconds = 0.0
    said_when = ""
    last_look_at_seconds = math.inf
    while not await _is_stopped_within(timings.look_interval_seconds, stop_requested):
        now_seconds = clock()
        has_slept = now_seconds - last_look_at_seconds > timings.sleep_gap_seconds
        last_look_at_seconds = now_seconds
        last_round = game_sender.last_round
        if game_sender.is_sending or last_round is None or last_round.waits_for is None:
            # A round on its way says itself how it stands.
            continue
        # Not for a token, which is looked for in the Keychain; and once only after each round, or
        # a Mac that never wakes for more than a moment would never send.
        is_put_off = (
            has_slept
            and last_round.waits_for == "another try"
            and last_round is not round_put_off_after
        )
        if is_put_off:
            round_put_off_after = last_round
        if last_round is not followed_round or is_put_off:
            followed_round = last_round
            if last_round.waits_for == "a token":
                refusals_in_a_row = 0
                pause_seconds = timings.without_a_token_seconds
            elif last_round.waits_for == "the game's end":
                refusals_in_a_row = 0
                pause_seconds = 0.0
            else:
                is_one_more_refusal = last_round is round_started_here and not has_slept
                refusals_in_a_row = refusals_in_a_row + 1 if is_one_more_refusal else 1
                pause_seconds = _pause_after(refusals_in_a_row, timings)
            due_at_seconds = now_seconds + pause_seconds
            said_when = ""
            logger.info("sending games: another round in %s", _minutes_text(pause_seconds))
        seconds_left = due_at_seconds - now_seconds
        if seconds_left > 0:
            when = f"in {_minutes_text(seconds_left)}"
        else:
            when = "once the game is over" if is_game_running() else "now"
        if when != said_when:
            _say_when(game_sender, when)
            said_when = when
        if when == "now":
            await send_round()
            round_started_here = game_sender.last_round
            # The round may have taken minutes, and the Mac was awake for it.
            last_look_at_seconds = math.inf


async def _is_stopped_within(seconds: float, stop_requested: asyncio.Event) -> bool:
    """Wait for some seconds, or until a stop is requested.

    Args:
        seconds: How long to wait at most.
        stop_requested: Ends the wait early when set.

    Returns:
        Whether a stop is requested.
    """
    try:
        return await asyncio.wait_for(stop_requested.wait(), timeout=seconds)
    except TimeoutError:
        return False


def _pause_after(refusals_in_a_row: int, timings: RetryTimings) -> float:
    """Return how long to wait after so many refused rounds in a row.

    Args:
        refusals_in_a_row: The number of rounds, 1 or more.
        timings: The pauses.

    Returns:
        The pause in seconds.
    """
    pauses_seconds = timings.after_refusals_seconds
    return pauses_seconds[min(refusals_in_a_row, len(pauses_seconds)) - 1]


def _minutes_text(seconds: float) -> str:
    """Return a wait in whole minutes, a minute begun counted as one.

    Args:
        seconds: The wait.

    Returns:
        "1 minute", "5 minutes".
    """
    minute_count = max(1, math.ceil(seconds / SECONDS_PER_MINUTE))
    return "1 minute" if minute_count == 1 else f"{minute_count} minutes"


def _say_when(game_sender: GameSender, when: str) -> None:
    """Say on the status page when the next round is, where its line promises another.

    Args:
        game_sender: The sender, whose last round's line it is.
        when: When, in words that follow "trying again".
    """
    last_round = game_sender.last_round
    if (
        game_sender.status is None
        or last_round is None
        or not last_round.detail.endswith(SENDING_AGAIN_LATER)
    ):
        return
    reason = last_round.detail.removesuffix(SENDING_AGAIN_LATER)
    game_sender.status.set_part("sending", last_round.state, f"{reason}trying again {when}")
