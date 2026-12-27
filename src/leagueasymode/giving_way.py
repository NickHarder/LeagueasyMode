"""Work in a thread that gives way when a game starts or the engine is asked to stop.

A thread cannot be ended from outside, and Python waits for it before it exits. So work that takes
seconds asks, between its parts, whether to go on.
"""

from collections.abc import Callable, Iterable, Iterator


class GaveWayError(Exception):
    """The work was asked to end before it was done; what it had so far is dropped."""


def never_gives_way() -> bool:
    """Return that nothing asks the work to end, for work nobody waits on."""
    return False


def until_asked[Item](items: Iterable[Item], must_give_way: Callable[[], bool]) -> Iterator[Item]:
    """Yield each item, asking before each whether to go on.

    Args:
        items: The items.
        must_give_way: The question, asked from the thread the work runs in.

    Yields:
        The items.

    Raises:
        GaveWayError: The work has to end.
    """
    for item in items:
        if must_give_way():
            raise GaveWayError
        yield item
