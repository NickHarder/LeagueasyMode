"""Training by itself: after each recorded game the models learn from every game saved on the Mac.

`leagueasymode run` reads each finished recording once, a game fetched after it was played too, and
keeps what it teaches (`lessons.py`) in `lessons.jsonl` in the application's directory
(`LEAGUEASYMODE_LESSONS` moves it), a line a recording. Then both models are trained on all of it,
as `leagueasymode fit --write` does by hand, and the engine uses from the next game on whichever
numbers did better on games neither was trained on: the new ones or the built-in ones. The built-in
numbers stand until 20 games newer than them are there to judge by, and come back when later games
show them to be better.

Nothing is read or trained while a game is on: work under way when one starts is dropped, and done
again after it. Nothing leaves the Mac. Reading a recording takes
some seconds, so the first round, over every game saved so far, takes some minutes; each later one
reads the new game alone. A line names the recording's file and holds numbers of games; never a
player.
"""

import asyncio
import dataclasses
import logging
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter

from leagueasymode.atomic_write import write_whole
from leagueasymode.engine_status import StatusBoard
from leagueasymode.finished_games import finished_recordings_in
from leagueasymode.giving_way import GaveWayError
from leagueasymode.inference.win_chance import WinFeatures
from leagueasymode.lessons import Lesson, LessonsLearned, learn
from leagueasymode.past_games import GameKey, PastGame
from leagueasymode.recording.file_format import RecordingFormatError
from leagueasymode.refit import (
    MIN_GAMES_TO_FIT,
    ModelWeights,
    RefitResult,
    load_model_weights,
    save_model_weights,
)

# To raise whenever `lessons.py` or what it calls reads a recording otherwise: the recordings are
# then read again, and the lines an older build kept passed over. 2: a game first recorded on its
# loading screen teaches its first minute from its first answer that names the players.
LESSONS_VERSION: Final = 2
# How long after one look for new recordings the next one comes.
TRAINING_LOOK_SECONDS: Final = 60.0
FEATURE_NAMES: Final = tuple(field.name for field in dataclasses.fields(WinFeatures))
WIN_FEATURES: Final = TypeAdapter(WinFeatures)

logger = logging.getLogger(__name__)


class KeptRiftGame(BaseModel):
    """One Rift game's minutes and its result, as a line holds them."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: GameKey
    result: float
    # Each minute's features, in the order of `WinFeatures`: with their names, the file would be
    # some four times as large.
    minutes: list[list[float]]


class KeptLesson(BaseModel):
    """What one recording teaches, as a line of the file."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[2] = LESSONS_VERSION
    recording_name: str
    own_key: GameKey | None
    is_left_out: bool
    fights: list[tuple[float, float]]
    own_rift_game: KeptRiftGame | None
    past_games: list[KeptRiftGame]


@dataclass(frozen=True)
class TrainingFiles:
    """What the training reads and writes."""

    # Each folder of recordings: the games recorded, and those fetched.
    recording_folders: tuple[Path, ...]
    lessons_path: Path
    weights_path: Path


class SelfTrainer:
    """Reads each finished recording once, and trains the models on all of them."""

    def __init__(
        self,
        files: TrainingFiles,
        read_lesson: Callable[[Path, Callable[[], bool]], Awaitable[Lesson | None]],
        *,
        is_game_running: Callable[[], bool],
        use_weights: Callable[[ModelWeights], None],
        on_error: Callable[[str, Exception], None],
        status: StatusBoard,
    ) -> None:
        """Start with nothing read.

        Args:
            files: The recordings, and where the lessons and the weights are kept.
            read_lesson: Reads what one recording teaches, given what to ask whether to give way,
                and raises `GaveWayError` when it has to; None when it cannot be told yet, since
                no patch's stats are to be had.
            is_game_running: Whether a game is on now, in which nothing is read or trained.
            use_weights: Gives the engine the numbers for the games to come.
            on_error: Told of a recording that failed in a way not foreseen, and where.
            status: Told how the models stand.
        """
        self.files: Final = files
        self.read_lesson: Final = read_lesson
        self.is_game_running: Final = is_game_running
        self.use_weights: Final = use_weights
        self.on_error: Final = on_error
        self.status: Final = status
        self._lesson_by_recording: dict[str, KeptLesson] | None = None
        # The recordings that could not be read, tried again when the engine next starts.
        self._unreadable_names: Final[set[str]] = set()
        self._is_trained_on_all: bool = False
        # Which numbers are in use and why, as the last training had it.
        self._standing_text: str = ""

    async def run(self, stop_requested: asyncio.Event, look_interval_seconds: float) -> None:
        """Train whenever a recording has come that was not learned from, until a stop.

        A look costs two folder listings. It finds a game however it came: recorded, fetched, or
        put there by hand.

        Args:
            stop_requested: Set to stop.
            look_interval_seconds: How long after one look the next one comes.
        """
        while not stop_requested.is_set():
            await self.train(stop_requested.is_set)
            try:
                await asyncio.wait_for(stop_requested.wait(), timeout=look_interval_seconds)
            except TimeoutError:
                continue

    async def train(self, is_stop_requested: Callable[[], bool] = lambda: False) -> None:
        """Learn from the recordings not learned from yet, and use what is better.

        A game that starts ends it, and the next look after that game goes on from the last
        recording kept.

        Args:
            is_stop_requested: Whether to give it up.
        """

        def must_wait() -> bool:
            return is_stop_requested() or self.is_game_running()

        if must_wait():
            return
        try:
            await self._train_unless_asked_to_wait(must_wait)
        except GaveWayError:
            self._note("Learning from your recorded games goes on once this game is over")

    async def _train_unless_asked_to_wait(self, must_wait: Callable[[], bool]) -> None:
        """Do what `train` says, until it has to give way.

        Args:
            must_wait: Whether it has to, asked from the event loop and from the working threads.

        Raises:
            GaveWayError: It had to.
        """
        if self._lesson_by_recording is None:
            kept_lessons = await asyncio.to_thread(load_kept_lessons, self.files.lessons_path)
            self._lesson_by_recording = {lesson.recording_name: lesson for lesson in kept_lessons}
        if not await self._read_new_recordings(self._lesson_by_recording, must_wait):
            return
        if self._is_trained_on_all:
            # Told again, after a recording that could not be read.
            self._note(self._standing_text)
            return
        self._note("Training on your recorded games")
        lessons = [taught_lesson(kept) for kept in self._lesson_by_recording.values()]
        learned = await asyncio.to_thread(learn, lessons, must_give_way=must_wait)
        kept_weights = await asyncio.to_thread(load_model_weights, self.files.weights_path)
        current = kept_weights or ModelWeights()
        weights = learned.better_weights(current)
        # A game that started meanwhile is played with one set of numbers throughout.
        if must_wait():
            raise GaveWayError
        self.use_weights(weights)
        self._is_trained_on_all = True
        self._standing_text = training_text(learned, weights)
        self._note(self._standing_text)
        logger.info("trained on %d recordings: %s", len(lessons), self._standing_text)
        if weights == current:
            return
        try:
            await asyncio.to_thread(save_model_weights, self.files.weights_path, weights)
        except OSError as error:
            # The next engine trains again at its start; this one has the numbers.
            logger.warning("could not keep the model weights: %s", type(error).__name__)

    async def _read_new_recordings(
        self, lesson_by_recording: dict[str, KeptLesson], must_wait: Callable[[], bool]
    ) -> bool:
        """Read each recording not read yet, one at a time, and keep what it teaches.

        Args:
            lesson_by_recording: What was kept so far, which this adds to.
            must_wait: Whether to give way.

        Returns:
            Whether every recording that can be read is; False when no patch's stats are to be had
            yet, without which no recording's fights can be weighed.

        Raises:
            GaveWayError: A recording had to be left before it was read.
        """
        recording_paths = await asyncio.to_thread(
            lambda: [
                path
                for folder in self.files.recording_folders
                for path in finished_recordings_in(folder)
            ]
        )
        unread_paths = [
            path
            for path in recording_paths
            if path.name not in lesson_by_recording and path.name not in self._unreadable_names
        ]
        for read_count, recording_path in enumerate(unread_paths):
            if must_wait():
                raise GaveWayError
            self._note(
                f"Learning from your recorded games: {len(unread_paths) - read_count} to read"
            )
            try:
                lesson = await self.read_lesson(recording_path, must_wait)
            except GaveWayError:
                raise
            except (OSError, RecordingFormatError) as error:
                logger.warning("could not read %s: %s", recording_path.name, type(error).__name__)
                self._unreadable_names.add(recording_path.name)
                continue
            except Exception as error:
                # One recording that a mistake in the code stops at does not keep the others back.
                self.on_error("learning from a recording", error)
                self._unreadable_names.add(recording_path.name)
                continue
            if lesson is None:
                self._note("Learning from your recorded games waits for a patch's stats")
                return False
            kept_lesson = kept_lesson_of(
                recording_path.name,
                lesson,
                {game.key for kept in lesson_by_recording.values() for game in kept.past_games},
            )
            lesson_by_recording[recording_path.name] = kept_lesson
            self._is_trained_on_all = False
            try:
                await asyncio.to_thread(
                    save_kept_lessons, self.files.lessons_path, list(lesson_by_recording.values())
                )
            except OSError as error:
                # A full or read-only disk costs the next engine the reading, not this one.
                logger.warning("could not keep the lessons: %s", type(error).__name__)
        return True

    def _note(self, text: str) -> None:
        """Say how the models stand on the status page.

        Args:
            text: The words.
        """
        self.status.set_part("models", "ok", text)


def kept_lesson_of(
    recording_name: str, lesson: Lesson, kept_past_keys: Collection[GameKey]
) -> KeptLesson:
    """Return a lesson as a line holds it.

    Args:
        recording_name: The recording's file name.
        lesson: What it teaches.
        kept_past_keys: The past games other lines hold already, which this one leaves out: the
            recordings of one evening hold much the same ones.

    Returns:
        The line.
    """
    return KeptLesson(
        recording_name=recording_name,
        own_key=lesson.own_key,
        is_left_out=lesson.is_left_out,
        fights=list(lesson.fights),
        own_rift_game=(
            _kept_rift_game(lesson.own_rift_game) if lesson.own_rift_game is not None else None
        ),
        past_games=[
            _kept_rift_game(game) for game in lesson.past_games if game.key not in kept_past_keys
        ],
    )


def taught_lesson(kept: KeptLesson) -> Lesson:
    """Return the lesson a line holds.

    Args:
        kept: The line.

    Returns:
        The lesson, without the past games other lines hold.
    """
    return Lesson(
        own_key=kept.own_key,
        is_left_out=kept.is_left_out,
        fights=tuple(kept.fights),
        own_rift_game=_past_game(kept.own_rift_game) if kept.own_rift_game is not None else None,
        past_games=tuple(_past_game(game) for game in kept.past_games),
    )


def load_kept_lessons(lessons_path: Path) -> list[KeptLesson]:
    """Return the lessons kept so far.

    Args:
        lessons_path: Where they are kept.

    Returns:
        The lessons; none when the file is missing or cannot be opened. A line that cannot be read,
        one of another version among them, is left out, and its recording is read again.
    """
    try:
        lines = lessons_path.read_bytes().splitlines()
    except FileNotFoundError:
        return []
    except OSError as error:
        logger.warning("could not read %s: %s", lessons_path.name, type(error).__name__)
        return []
    lessons: list[KeptLesson] = []
    for line in lines:
        try:
            lesson = KeptLesson.model_validate_json(line)
            # Read now, so that a line whose minutes cannot be is left out here too.
            taught_lesson(lesson)
        except ValueError:
            logger.warning("left out a line of %s that could not be read", lessons_path.name)
            continue
        lessons.append(lesson)
    return lessons


def save_kept_lessons(lessons_path: Path, lessons: Sequence[KeptLesson]) -> None:
    """Keep the lessons, a line each; the file is written whole.

    Args:
        lessons_path: Where they are kept.
        lessons: The lessons.
    """
    write_whole(lessons_path, "".join(lesson.model_dump_json() + "\n" for lesson in lessons))


def numbers_text(weights: ModelWeights) -> str:
    """Return whose numbers each model uses, for the status page before a training.

    Args:
        weights: The numbers in use.

    Returns:
        A sentence for each model.
    """
    built_in = ModelWeights()
    return " ".join(
        f"{model}: {_source_of(is_built_in=is_built_in)} numbers."
        for model, is_built_in in (
            ("Fights", weights.fight_rules == built_in.fight_rules),
            ("Win chance", weights.win_rules == built_in.win_rules),
        )
    )


def _source_of(*, is_built_in: bool) -> str:
    """Return whose numbers a model uses, in words.

    Args:
        is_built_in: Whether they are the built-in ones.

    Returns:
        The words.
    """
    return "built-in" if is_built_in else "an earlier training's"


def training_text(learned: LessonsLearned, weights: ModelWeights) -> str:
    """Return how the models stand after a training, for the status page.

    Args:
        learned: What was learned.
        weights: The numbers used from now on.

    Returns:
        A sentence for each model.
    """
    built_in = ModelWeights()
    return " ".join(
        (
            _model_text(
                "Fights",
                learned.fight_refit,
                learned.new_fight_game_count,
                is_built_in=weights.fight_rules == built_in.fight_rules,
            ),
            _model_text(
                "Win chance",
                learned.win_refit,
                learned.new_rift_game_count,
                is_built_in=weights.win_rules == built_in.win_rules,
            ),
        )
    )


def _model_text[Rules](
    model: str, refit: RefitResult[Rules] | None, new_game_count: int, *, is_built_in: bool
) -> str:
    """Return which numbers one model uses, and why.

    Args:
        model: The model's name.
        refit: Its refit; None on too few new games.
        new_game_count: How many new games there were.
        is_built_in: Whether the numbers used are the built-in ones.

    Returns:
        The sentence.
    """
    if refit is None:
        return (
            f"{model}: {_source_of(is_built_in=is_built_in)} numbers, with {new_game_count} of "
            f"the {MIN_GAMES_TO_FIT} new games it takes to test trained ones."
        )
    if refit.is_kept:
        trained_count = refit.game_count + refit.seen_game_count
        return (
            f"{model}: trained on {trained_count} games, better than the built-in numbers on the "
            f"{refit.game_count} newest."
        )
    return f"{model}: built-in numbers, better than trained ones on {refit.game_count} new games."


def _kept_rift_game(game: PastGame) -> KeptRiftGame:
    """Return a Rift game as a line holds it.

    Args:
        game: The game, with a minute at least.

    Returns:
        Its minutes' numbers and its result, which every minute shares.
    """
    return KeptRiftGame(
        key=game.key,
        result=game.samples[0][1],
        minutes=[
            [float(getattr(features, name)) for name in FEATURE_NAMES]
            for features, _ in game.samples
        ],
    )


def _past_game(kept: KeptRiftGame) -> PastGame:
    """Return the Rift game a line holds.

    Args:
        kept: The game as kept.

    Returns:
        The game.

    Raises:
        ValueError: When a minute does not hold each of the features, and no other.
    """
    return PastGame(
        key=kept.key,
        samples=tuple(
            (
                WIN_FEATURES.validate_python(dict(zip(FEATURE_NAMES, minute, strict=True))),
                kept.result,
            )
            for minute in kept.minutes
        ),
    )
