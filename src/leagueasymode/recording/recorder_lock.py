"""One recorder for a recordings folder: two engines at once recorded, and sent, every game twice.

A second copy of the app, or an engine run from a clone beside the app, recorded each game to the
same folder as the first, and the history and the statistics then counted it twice. The engine
that records holds the system's lock (`flock`) on `.recorder.lock` in the folder; another one
waits, and records once the lock is free. The system drops the lock when its holder dies, however
it dies.

A holder that hangs keeps its lock, and an app that quits cannot make it stop. So the holder also
gives signs of life, the lock file's time, from the event loop it records in, and an engine that
has watched the lock for a minute without one records without it. That, a file system with no
locks and a lock file that cannot be opened all end in the same way, for a game recorded twice can
be told apart later and a game not recorded is lost.
"""

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Final, TextIO

from leagueasymode.recording.writer import LockAnswer, ask_for_lock

LOCK_FILE_NAME: Final = ".recorder.lock"

logger = logging.getLogger(__name__)


@contextlib.asynccontextmanager
async def only_recorder_of(
    recordings_directory: Path,
    stop_requested: asyncio.Event,
    *,
    check_interval_seconds: float,
    sign_of_life_seconds: float,
    hung_recorder_seconds: float,
    note_waiting: Callable[[bool], None],
) -> AsyncIterator[None]:
    """Wait until no other live engine records to a folder, and keep others from it inside.

    Args:
        recordings_directory: The recordings' folder, made if it is not there.
        stop_requested: Set to stop waiting; the block is then entered without the lock.
        check_interval_seconds: How often to ask for the lock while another engine holds it.
        sign_of_life_seconds: How often to give a sign of life while holding it.
        hung_recorder_seconds: How long another engine may give none before it counts as hung.
        note_waiting: Told once that another engine records, and once that the wait is over.

    Yields:
        Once this engine is the one to record.
    """
    lock_path = recordings_directory / LOCK_FILE_NAME
    try:
        lock_file = await asyncio.to_thread(_open_lock_file, lock_path)
    except OSError as error:
        # What keeps the folder from being written shows when a game cannot be recorded.
        logger.warning("could not ask who records to the folder (%s)", type(error).__name__)
        yield
        return
    with lock_file:
        await _wait_for_the_lock(
            lock_file,
            stop_requested,
            check_interval_seconds=check_interval_seconds,
            hung_recorder_seconds=hung_recorder_seconds,
            note_waiting=note_waiting,
        )
        signs_of_life = asyncio.create_task(_give_signs_of_life(lock_path, sign_of_life_seconds))
        try:
            yield
        finally:
            signs_of_life.cancel()


def _open_lock_file(lock_path: Path) -> TextIO:
    """Open a folder's lock file, making the folder and the file if needed.

    Args:
        lock_path: The lock file.

    Returns:
        The open file.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    return lock_path.open("a", encoding="utf-8")


async def _wait_for_the_lock(
    lock_file: TextIO,
    stop_requested: asyncio.Event,
    *,
    check_interval_seconds: float,
    hung_recorder_seconds: float,
    note_waiting: Callable[[bool], None],
) -> None:
    """Take the lock, waiting while a live engine holds it.

    Returns without the lock when a stop is requested, when there are no locks here, and when
    its holder hangs. The time without a sign of life is counted by this engine's own clock,
    which stands still while the Mac sleeps as the holder does.

    Args:
        lock_file: The open lock file.
        stop_requested: Set to stop waiting.
        check_interval_seconds: How often to ask again.
        hung_recorder_seconds: How long the holder may give no sign of life.
        note_waiting: Told of the wait's start and of its end.
    """
    event_loop = asyncio.get_running_loop()
    last_sign_of_life: int | None = None
    last_sign_seen_at_seconds = event_loop.time()
    is_waiting = False
    while not stop_requested.is_set():
        try:
            lock_answer = await asyncio.to_thread(ask_for_lock, lock_file)
        except OSError as error:
            logger.warning("could not ask who records to the folder (%s)", type(error).__name__)
            break
        if lock_answer is not LockAnswer.HELD_BY_ANOTHER:
            break
        sign_of_life = os.fstat(lock_file.fileno()).st_mtime_ns
        if sign_of_life != last_sign_of_life:
            last_sign_of_life = sign_of_life
            last_sign_seen_at_seconds = event_loop.time()
        elif event_loop.time() - last_sign_seen_at_seconds >= hung_recorder_seconds:
            logger.warning("the engine that records to this folder hangs: recording beside it")
            break
        if not is_waiting:
            is_waiting = True
            logger.info("another engine records to this folder: waiting until it stops")
            note_waiting(True)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_requested.wait(), timeout=check_interval_seconds)
    if is_waiting:
        note_waiting(False)


async def _give_signs_of_life(lock_path: Path, sign_of_life_seconds: float) -> None:
    """Set the lock file's time again and again, for as long as this event loop runs.

    Args:
        lock_path: The lock file.
        sign_of_life_seconds: The pause between two.
    """
    while True:
        # A file somebody removed or a folder gone has nobody waiting on it.
        with contextlib.suppress(OSError):
            await asyncio.to_thread(os.utime, lock_path)
        await asyncio.sleep(sign_of_life_seconds)
