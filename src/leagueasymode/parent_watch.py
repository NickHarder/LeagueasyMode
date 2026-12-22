"""Stop the engine when the app that started it is gone.

The macOS app stops its engine only when it quits cleanly; after a crash or a force quit the
engine lived on, recording and sending every later game a second time beside the next app's
engine. The app reads the engine's standard output through a pipe (the overlay's address is
announced there), and it alone holds the reading end, also when `uv` stands between the two: so
the reading end closing is the app's death, whatever the engine's direct parent is. The engine
looks at that pipe once a second and asks for an ordinary stop, which closes the game being
recorded, when its reader is gone. Output that is no pipe (a terminal, a file) has no reader to
lose and is not watched.
"""

import asyncio
import logging
import os
import select
import stat
from typing import Final

STANDARD_OUTPUT_DESCRIPTOR: Final = 1
CHECK_INTERVAL_SECONDS: Final = 1.0
# What `poll` reports for the writing end of a pipe nobody reads any more: an error on Linux, a
# hang-up on macOS.
READER_GONE_EVENTS: Final = select.POLLERR | select.POLLHUP

logger = logging.getLogger(__name__)


def is_pipe(output_descriptor: int) -> bool:
    """Return whether an open descriptor is a pipe.

    Args:
        output_descriptor: The descriptor.

    Returns:
        Whether it is a pipe; False for a closed descriptor.
    """
    try:
        return stat.S_ISFIFO(os.fstat(output_descriptor).st_mode)
    except OSError:
        return False


def is_reader_gone(output_descriptor: int) -> bool:
    """Return whether the reading end of a pipe has been closed by every process that held it.

    Args:
        output_descriptor: The pipe's writing end.

    Returns:
        Whether nobody reads the pipe any more.
    """
    poller = select.poll()
    # Asking whether it can be written is what makes macOS report the hang-up at all.
    poller.register(output_descriptor, select.POLLOUT)
    return any(events & READER_GONE_EVENTS for _descriptor, events in poller.poll(0))


def ask_for_a_stop(stop_requested: asyncio.Event) -> None:
    """Ask for the ordinary stop because the app that started the engine is gone, and log it.

    Args:
        stop_requested: Set.
    """
    logger.warning("the app that started the engine is gone: stopping")
    stop_requested.set()


async def stop_when_reader_is_gone(
    stop_requested: asyncio.Event,
    output_descriptor: int = STANDARD_OUTPUT_DESCRIPTOR,
    *,
    check_interval_seconds: float = CHECK_INTERVAL_SECONDS,
) -> None:
    """Ask for a stop once the pipe the engine's output goes to has lost its reader.

    Returns at once when the output is no pipe, and when the stop has been asked for.

    Args:
        stop_requested: Set when the reader is gone.
        output_descriptor: Where the engine's output goes.
        check_interval_seconds: How often to look.
    """
    if not is_pipe(output_descriptor):
        return
    while not stop_requested.is_set():
        if is_reader_gone(output_descriptor):
            ask_for_a_stop(stop_requested)
            return
        await asyncio.sleep(check_interval_seconds)
