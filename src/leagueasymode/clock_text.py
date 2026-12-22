"""Times as minutes and seconds, "2:41", in one place: how long is left, and when something was.

The two round differently on purpose. A countdown rounds up, so "0:24" is never less time than is
left and "0:00" means now. A game time is a moment on the game's clock, so it is the nearest second.
A caller that wants neither, such as a clock that shows the seconds passed, rounds first.
"""

import math
from typing import Final

SECONDS_PER_MINUTE: Final = 60


def countdown_text(seconds_left: float) -> str:
    """Write how long is left, rounded up.

    Args:
        seconds_left: The time left; below zero counts as none.

    Returns:
        The text, such as "1:00" or "0:24".
    """
    return _minutes_and_seconds(math.ceil(seconds_left))


def game_time_text(seconds: float) -> str:
    """Write a game time, or how long something lasted, to the nearest second.

    Args:
        seconds: The time; below zero counts as zero.

    Returns:
        The text, such as "31:42".
    """
    return _minutes_and_seconds(round(seconds))


def _minutes_and_seconds(whole_seconds: int) -> str:
    """Return whole seconds as minutes and two digits of seconds, never below zero."""
    minutes, seconds = divmod(max(0, whole_seconds), SECONDS_PER_MINUTE)
    return f"{minutes}:{seconds:02d}"
