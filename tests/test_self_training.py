"""The training by itself: each recording read once, never in a game, and only better numbers."""

import asyncio
import dataclasses
import datetime
import functools
import itertools
import random
import shutil
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from pathlib import Path
from typing import Final, cast

import aiohttp
import pytest

from data_dragon_fixtures import fake_data_dragon, fixture_patch_stats
from game_payloads import all_game_data
from leagueasymode import cli, scoring, self_training
from leagueasymode.config import Settings
from leagueasymode.data_dragon import PatchStats
from leagueasymode.engine import OverlayEngine
from leagueasymode.engine_status import StatusBoard
from leagueasymode.game_api import GameApiClient
from leagueasymode.giving_way import GaveWayError
from leagueasymode.inference.fights import FIGHT_RULES, FightRules
from leagueasymode.inference.fitting import logistic
from leagueasymode.inference.win_chance import WIN_CHANCE_RULES
from leagueasymode.lessons import Lesson, LessonsLearned, learn
from leagueasymode.overlay_state import OverlayPreferences
from leagueasymode.past_games import PastGame
from leagueasymode.recording.file_format import RecordingFormatError, RecordingLine
from leagueasymode.recording.reader import iter_recording_lines
from leagueasymode.recording.sender import MISSED_GAMES_FOLDER
from leagueasymode.refit import (
    MIN_GAMES_TO_FIT,
    ModelWeights,
    load_model_weights,
    save_model_weights,
)
from leagueasymode.scoring import RecordedGame, read_recorded_game
from leagueasymode.self_training import (
    LESSONS_VERSION,
    KeptLesson,
    SelfTrainer,
    TrainingFiles,
    kept_lesson_of,
    load_kept_lessons,
    numbers_text,
    save_kept_lessons,
    taught_lesson,
)
from leagueasymode.tuning import Tuning
from local_servers import serve, unused_local_url
from past_game_payloads import CREATED_AT_MILLISECONDS, NEW_GAME_AT
from recorded_games import recording_with_a_fight
from test_engine_status import part_of, scripted_game
from test_missed_games_run import running_app
from test_win_chance import EVEN_GAME

FIGHTS_A_GAME: Final = 30
WIRING_LOOK_SECONDS: Final = 0.02


def lesson_with_fights(index: int, steepness: float, created_at: int = NEW_GAME_AT) -> Lesson:
    """A game whose fights the stronger side wins as often as `steepness` has it."""
    generator = random.Random(index)  # noqa: S311 - a test's fixed fights
    log_ratios = [generator.uniform(-1, 1) for _ in range(FIGHTS_A_GAME)]
    return Lesson(
        own_key=(created_at + index, 1200),
        is_left_out=False,
        fights=tuple(
            (log_ratio, 1.0 if generator.random() < logistic(steepness * log_ratio) else 0.0)
            for log_ratio in log_ratios
        ),
        own_rift_game=None,
        past_games=(),
    )


class Recordings:
    """A folder of recordings that each hold one lesson, with a trainer over them."""

    def __init__(self, directory: Path) -> None:
        self.files = TrainingFiles(
            recording_folders=(directory / "recordings", directory / "recordings/missed-games"),
            lessons_path=directory / "lessons.jsonl",
            weights_path=directory / "model-weights.json",
        )
        self.files.recording_folders[1].mkdir(parents=True)
        self.lesson_by_name: dict[str, Lesson | Exception | None] = {}
        self.read_names: list[str] = []
        self.texts_while_reading: list[str] = []
        self.used: list[ModelWeights] = []
        self.errors: list[tuple[str, Exception]] = []
        self.status = StatusBoard()
        self.is_game_running: Callable[[], bool] = lambda: False

    def add(self, name: str, lesson: Lesson | Exception | None, *, is_missed: bool = False) -> None:
        (self.files.recording_folders[1 if is_missed else 0] / name).write_bytes(b"")
        self.lesson_by_name[name] = lesson

    async def read(self, recording_path: Path, must_give_way: Callable[[], bool]) -> Lesson | None:
        self.read_names.append(recording_path.name)
        self.texts_while_reading.append(self.models_text())
        if must_give_way():
            raise GaveWayError
        lesson = self.lesson_by_name[recording_path.name]
        if isinstance(lesson, Exception):
            raise lesson
        return lesson

    def trainer(self) -> SelfTrainer:
        return SelfTrainer(
            self.files,
            self.read,
            is_game_running=self.check_for_a_game,
            use_weights=self.used.append,
            on_error=lambda where, error: self.errors.append((where, error)),
            status=self.status,
        )

    def check_for_a_game(self) -> bool:
        return self.is_game_running()

    def models_text(self) -> str:
        return next(part.detail for part in self.status.report().parts if part.key == "models")


def add_games(recordings: Recordings, count: int, steepness: float, first: int = 0) -> None:
    for index in range(first, first + count):
        recordings.add(f"game-{index:03}.jsonl.xz", lesson_with_fights(index, steepness))


async def test_twenty_new_games_that_say_otherwise_change_the_fights(tmp_path: Path) -> None:
    recordings = Recordings(tmp_path)
    add_games(recordings, MIN_GAMES_TO_FIT - 1, steepness=6.0)
    trainer = recordings.trainer()
    await trainer.train()
    assert recordings.used == [ModelWeights()]
    assert "with 19 of the 20 new games" in recordings.models_text()
    # Nothing changed, so nothing is written.
    assert not recordings.files.weights_path.exists()

    add_games(recordings, 1, steepness=6.0, first=MIN_GAMES_TO_FIT - 1)
    await trainer.train()
    weights = recordings.used[-1]
    assert weights.fight_rules.steepness > FIGHT_RULES.steepness + 1
    assert load_model_weights(recordings.files.weights_path) == weights
    assert "Fights: trained on 20 games" in recordings.models_text()


def rift_games(first: int, count: int) -> tuple[PastGame, ...]:
    """Past Rift games whose results the win chance cannot tell from their minutes."""
    return tuple(
        PastGame(key=(first + index, 1700), samples=((EVEN_GAME, float(index % 2)),))
        for index in range(count)
    )


async def test_the_status_counts_each_models_own_games_old_and_new(tmp_path: Path) -> None:
    recordings = Recordings(tmp_path)
    add_games(recordings, MIN_GAMES_TO_FIT, steepness=6.0)
    recordings.add("old-1.jsonl.xz", lesson_with_fights(1, 6.0, created_at=CREATED_AT_MILLISECONDS))
    # Two recordings of one evening hold much the same past games, and each counts once.
    for name, own_index in (("evening-1", 101), ("evening-2", 102)):
        recordings.add(
            f"{name}.jsonl.xz",
            dataclasses.replace(
                lesson_with_fights(own_index, 6.0), fights=(), past_games=rift_games(NEW_GAME_AT, 7)
            ),
        )
    await recordings.trainer().train()
    assert recordings.models_text() == (
        "Fights: trained on 21 games, better than the built-in numbers on the 20 newest. "
        "Win chance: built-in numbers, with 7 of the 20 new games it takes to test trained ones."
    )
    kept_lessons = load_kept_lessons(recordings.files.lessons_path)
    assert sum(len(lesson.past_games) for lesson in kept_lessons) == 7


async def test_an_earlier_trainings_numbers_stay_while_new_games_are_few(tmp_path: Path) -> None:
    recordings = Recordings(tmp_path)
    earlier = ModelWeights(fight_rules=dataclasses.replace(FIGHT_RULES, steepness=6.0))
    save_model_weights(recordings.files.weights_path, earlier)
    add_games(recordings, 2, steepness=6.0)
    await recordings.trainer().train()
    assert recordings.used == [earlier]
    assert load_model_weights(recordings.files.weights_path) == earlier
    assert recordings.models_text().startswith(
        "Fights: an earlier training's numbers, with 2 of the 20 new games it takes"
    )


async def test_the_running_app_says_whose_numbers_each_model_uses(tmp_path: Path) -> None:
    assert numbers_text(ModelWeights()) == (
        "Fights: built-in numbers. Win chance: built-in numbers."
    )
    trained = ModelWeights(win_rules=dataclasses.replace(WIN_CHANCE_RULES, blue_side_weight=1.0))
    trained_text = "Fights: built-in numbers. Win chance: an earlier training's numbers."
    assert numbers_text(trained) == trained_text
    weights_path = tmp_path / "model-weights.json"
    save_model_weights(weights_path, trained)
    settings = Settings(
        game_api_base_url=unused_local_url(),
        league_client_base_url=unused_local_url(),
        record_while_running=False,
        model_weights=weights_path,
    )
    async with running_app(settings) as app:
        status = await app.status_when(lambda _status: True)
    assert part_of(status, "models") == ("ok", trained_text)


async def test_the_built_in_numbers_come_back_when_games_bear_them_out(tmp_path: Path) -> None:
    recordings = Recordings(tmp_path)
    save_model_weights(
        recordings.files.weights_path,
        ModelWeights(fight_rules=dataclasses.replace(FIGHT_RULES, steepness=6.0)),
    )
    add_games(recordings, MIN_GAMES_TO_FIT, steepness=FIGHT_RULES.steepness)
    await recordings.trainer().train()
    assert "Fights: built-in numbers, better than trained ones on 20" in recordings.models_text()
    assert recordings.used == [ModelWeights()]
    assert load_model_weights(recordings.files.weights_path) == ModelWeights()


async def test_each_recording_is_read_once_over_two_starts(tmp_path: Path) -> None:
    recordings = Recordings(tmp_path)
    recordings.add("first.jsonl.xz", lesson_with_fights(1, 2.0))
    recordings.add("missed.jsonl.xz", lesson_with_fights(2, 2.0), is_missed=True)
    trainer = recordings.trainer()
    await trainer.train()
    await trainer.train()
    # A look that finds nothing new trains nothing.
    assert len(recordings.used) == 1
    recordings.add("second.jsonl.xz", lesson_with_fights(3, 2.0))
    # One still being written is not read.
    (recordings.files.recording_folders[0] / "now.jsonl").write_bytes(b"")
    await recordings.trainer().train()
    assert recordings.read_names == ["first.jsonl.xz", "missed.jsonl.xz", "second.jsonl.xz"]
    assert len(recordings.used) == 2


async def test_what_a_build_before_the_loading_screen_fix_kept_is_read_again(
    tmp_path: Path,
) -> None:
    # Until 2027-01-01 a game first recorded on its loading screen taught a wrong first minute: one
    # of the owner's 94 saved games. A line that build kept is passed over, so that its recording
    # is read again by the code that reads it right.
    recordings = Recordings(tmp_path)
    recordings.add("first.jsonl.xz", lesson_with_fights(1, 2.0))
    await recordings.trainer().train()
    kept_by_this_build = recordings.files.lessons_path.read_text()
    assert '"version":2' in kept_by_this_build
    recordings.files.lessons_path.write_text(
        kept_by_this_build.replace('"version":2', '"version":1')
    )
    await recordings.trainer().train()
    assert recordings.read_names == ["first.jsonl.xz", "first.jsonl.xz"]
    assert recordings.files.lessons_path.read_text() == kept_by_this_build


async def test_a_game_that_starts_stops_the_reading_and_the_training(tmp_path: Path) -> None:
    recordings = Recordings(tmp_path)
    add_games(recordings, MIN_GAMES_TO_FIT, steepness=6.0)
    trainer = recordings.trainer()
    # The game starts while the second recording is read, which is dropped.
    recordings.is_game_running = lambda: len(recordings.read_names) >= 2
    await trainer.train()
    assert (len(recordings.read_names), recordings.used) == (2, [])
    assert len(load_kept_lessons(recordings.files.lessons_path)) == 1
    waiting_text = "Learning from your recorded games goes on once this game is over"
    assert recordings.models_text() == waiting_text

    # Whenever another starts in the reading or the training that follow, no number changes.
    reads_and_fits_asked = 0
    for asked_before_the_game in range(200):
        answers = itertools.chain([False] * asked_before_the_game, itertools.repeat(True))
        recordings.is_game_running = functools.partial(next, answers)
        await trainer.train()
        if recordings.used:
            break
        reads_and_fits_asked = asked_before_the_game
        assert not recordings.files.weights_path.exists()
        assert asked_before_the_game == 0 or recordings.models_text() == waiting_text
    # Asked before each of the ten fits of the check, and once more before the change.
    assert reads_and_fits_asked >= 10
    assert len(recordings.used) == 1
    assert "Fights: trained on 20 games" in recordings.models_text()


async def test_a_game_that_starts_as_the_training_ends_keeps_its_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recordings = Recordings(tmp_path)
    add_games(recordings, MIN_GAMES_TO_FIT, steepness=6.0)
    is_game_on = threading.Event()
    recordings.is_game_running = is_game_on.is_set

    def learn_as_a_game_starts(
        lessons: Sequence[Lesson], *, must_give_way: Callable[[], bool]
    ) -> LessonsLearned:
        assert recordings.models_text() == "Training on your recorded games"
        learned = learn(lessons, must_give_way=must_give_way)
        is_game_on.set()
        return learned

    monkeypatch.setattr(self_training, "learn", learn_as_a_game_starts)
    await recordings.trainer().train()
    assert recordings.used == []
    assert not recordings.files.weights_path.exists()
    assert [recordings.texts_while_reading[index] for index in (0, -1)] == [
        "Learning from your recorded games: 20 to read",
        "Learning from your recorded games: 1 to read",
    ]


async def test_a_stop_ends_the_reading_and_the_training(tmp_path: Path) -> None:
    recordings = Recordings(tmp_path)
    add_games(recordings, 2, steepness=2.0)
    trainer = recordings.trainer()
    # Once the first recording's line is kept, the second is not even opened.
    await trainer.train(recordings.files.lessons_path.exists)
    assert (len(recordings.read_names), recordings.used) == (1, [])
    stop_requested = asyncio.Event()
    stop_requested.set()
    await trainer.run(stop_requested, look_interval_seconds=60)
    assert (len(recordings.read_names), recordings.used) == (1, [])


async def test_a_recording_that_cannot_be_read_leaves_the_words_as_they_were(
    tmp_path: Path,
) -> None:
    recordings = Recordings(tmp_path)
    add_games(recordings, MIN_GAMES_TO_FIT, steepness=6.0)
    trainer = recordings.trainer()
    await trainer.train()
    trained_text = recordings.models_text()
    recordings.add("z-cut-off.jsonl.xz", RecordingFormatError("cut off"))
    await trainer.train()
    assert recordings.read_names[-1] == "z-cut-off.jsonl.xz"
    assert recordings.models_text() == trained_text


async def test_a_recording_that_fails_keeps_none_of_the_others_back(tmp_path: Path) -> None:
    recordings = Recordings(tmp_path)
    mistake = KeyError("a mistake in the code")
    recordings.add("a-cut-off.jsonl.xz", RecordingFormatError("cut off"))
    recordings.add("b-mistake.jsonl.xz", mistake)
    recordings.add("c-whole.jsonl.xz", lesson_with_fights(1, 2.0))
    trainer = recordings.trainer()
    await trainer.train()
    await trainer.train()
    assert len(recordings.read_names) == 3
    assert recordings.errors == [("learning from a recording", mistake)]
    assert len(recordings.used) == 1
    # They are not kept as read: the next start tries them again.
    kept_names = [lesson.recording_name for lesson in load_kept_lessons(tmp_path / "lessons.jsonl")]
    assert kept_names == ["c-whole.jsonl.xz"]


async def test_without_a_patchs_stats_the_reading_waits(tmp_path: Path) -> None:
    recordings = Recordings(tmp_path)
    recordings.add("game.jsonl.xz", None)
    trainer = recordings.trainer()
    await trainer.train()
    assert recordings.used == []
    assert recordings.models_text() == (
        "Learning from your recorded games waits for a patch's stats"
    )
    recordings.lesson_by_name["game.jsonl.xz"] = lesson_with_fights(1, 2.0)
    await trainer.train()
    assert len(recordings.used) == 1


async def test_a_full_disk_costs_the_file_and_not_the_training(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    recordings = Recordings(tmp_path)
    add_games(recordings, MIN_GAMES_TO_FIT, steepness=6.0)
    # A folder where each file belongs: neither can be written.
    recordings.files.lessons_path.mkdir()
    recordings.files.weights_path.mkdir()
    await recordings.trainer().train()
    assert recordings.used[-1] != ModelWeights()
    assert "could not keep the lessons" in caplog.text
    assert "could not keep the model weights" in caplog.text


def test_a_lesson_comes_back_from_its_line_as_it_was(tmp_path: Path) -> None:
    rift_game = PastGame(key=(NEW_GAME_AT, 1500), samples=((EVEN_GAME, 1.0), (EVEN_GAME, 1.0)))
    past_games = (
        PastGame(key=(CREATED_AT_MILLISECONDS, 1700), samples=((EVEN_GAME, 0.0),)),
        PastGame(key=(CREATED_AT_MILLISECONDS + 1, 1700), samples=((EVEN_GAME, 1.0),)),
    )
    lesson = Lesson(
        own_key=rift_game.key,
        is_left_out=False,
        fights=((0.25, 1.0), (-0.5, 0.0)),
        own_rift_game=rift_game,
        past_games=past_games,
    )
    lessons_path = tmp_path / "lessons.jsonl"
    first_line = kept_lesson_of("first.jsonl.xz", lesson, frozenset())
    # The second recording holds a past game the first one's line has.
    second_line = kept_lesson_of("second.jsonl.xz", lesson, {past_games[0].key})
    save_kept_lessons(lessons_path, [first_line, second_line])
    # A line cut off, one of another version, and those with a number too few or too many for a
    # minute are left out.
    whole_line = first_line.model_dump_json()
    minute = first_line.past_games[0].minutes[0]
    wrong_lines = [
        whole_line[:40],
        *(
            whole_line.replace(f'"version":{LESSONS_VERSION}', f'"version":{other_version}')
            for other_version in (0, LESSONS_VERSION - 1, LESSONS_VERSION + 1)
        ),
        *(
            first_line.model_copy(
                update={
                    "past_games": [
                        first_line.past_games[0].model_copy(update={"minutes": [wrong_minute]})
                    ]
                }
            ).model_dump_json()
            for wrong_minute in (minute[:-1], [*minute, 0.0])
        ),
    ]
    assert whole_line not in wrong_lines
    lessons_path.write_text(lessons_path.read_text() + "\n".join(wrong_lines) + "\n")
    first, second = load_kept_lessons(lessons_path)
    assert taught_lesson(first) == lesson
    assert taught_lesson(second).past_games == past_games[1:]


async def test_the_running_app_trains_on_its_recordings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "TRAINING_LOOK_SECONDS", 0.05)
    used: list[ModelWeights] = []
    monkeypatch.setattr(OverlayEngine, "use_weights", lambda _engine, given: used.append(given))
    # Nineteen games learned from before, and the twentieth as a recording.
    recordings_directory = tmp_path / "recordings"
    recordings_directory.mkdir()
    recording = recording_with_a_fight(recordings_directory)
    # One fetched after its game, of the same game here, so that it adds a line and no game.
    fetched_directory = recordings_directory / MISSED_GAMES_FOLDER
    fetched_directory.mkdir()
    fetched = fetched_directory / "missed-2026-12-28T10-00-00Z.jsonl.xz"
    shutil.copy(recording, fetched)
    lessons_path, weights_path = tmp_path / "lessons.jsonl", tmp_path / "model-weights.json"
    save_kept_lessons(
        lessons_path,
        [
            kept_lesson_of(f"game-{index}.jsonl.xz", lesson_with_fights(index, 6.0), frozenset())
            for index in range(MIN_GAMES_TO_FIT - 1)
        ],
    )
    async with serve(fake_data_dragon([], ["16.19.1"])) as data_dragon_url:
        settings = Settings(
            game_api_base_url=unused_local_url(),
            league_client_base_url=unused_local_url(),
            data_dragon_base_url=data_dragon_url,
            patch_data_directory=tmp_path / "patch-data",
            recordings_directory=recordings_directory,
            lessons=lessons_path,
            model_weights=weights_path,
        )
        async with running_app(settings) as app:
            await app.status_when(
                lambda status: "Fights: trained on 20 games" in part_of(status, "models")[1]
            )
    kept_names = [lesson.recording_name for lesson in load_kept_lessons(lessons_path)]
    assert kept_names[-2:] == [recording.name, fetched.name]
    assert used == [load_model_weights(weights_path)]


class Wiring:
    """What `run_overlay` gives the training, with one recording waiting and an engine at rest."""

    def __init__(self, directory: Path, session: aiohttp.ClientSession) -> None:
        self.recordings_directory = directory / "recordings"
        self.recordings_directory.mkdir()
        self.recording = recording_with_a_fight(self.recordings_directory)
        self.lessons_path = directory / "lessons.jsonl"
        self.settings = Settings(
            recordings_directory=self.recordings_directory,
            lessons=self.lessons_path,
            model_weights=directory / "model-weights.json",
        )
        self.engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        self.patch_stats: PatchStats | None = fixture_patch_stats()
        self.asked_versions: list[str | None] = []
        self.errors: list[tuple[str, str]] = []

    async def load_stats(self, game_version: str | None) -> PatchStats | None:
        self.asked_versions.append(game_version)
        return self.patch_stats

    async def run_for(
        self, seconds: float, tuning: Tuning | None = None, *, until_a_line_is_kept: bool = False
    ) -> list[KeptLesson]:
        """Run the training for some time, or until it kept a line if that comes first."""
        stop_requested = asyncio.Event()
        training = cli._training_on_recorded_games(
            self.settings,
            self.engine,
            self.load_stats,
            tuning or Tuning(),
            on_error=lambda where, error: self.errors.append((where, type(error).__name__)),
            stop_requested=stop_requested,
        )
        training_task = asyncio.ensure_future(training())
        for _step in range(round(seconds / WIRING_LOOK_SECONDS)):
            await asyncio.sleep(WIRING_LOOK_SECONDS)
            if until_a_line_is_kept and load_kept_lessons(self.lessons_path):
                break
        stop_requested.set()
        await asyncio.wait_for(training_task, timeout=5)
        return load_kept_lessons(self.lessons_path)


@pytest.fixture
async def wiring(tmp_path: Path) -> AsyncIterator[Wiring]:
    async with aiohttp.ClientSession() as session:
        waiting = Wiring(tmp_path, session)
        # Before the first request a game is taken to be on.
        assert await waiting.engine.game_api.fetch_all_game_data() is None
        yield waiting


async def test_nothing_is_read_while_the_engine_sees_a_game(
    wiring: Wiring, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(GameApiClient, "is_something_there", True)
    assert await wiring.run_for(0.5) == []
    assert wiring.asked_versions == []


async def test_no_line_is_kept_without_the_fights_that_stats_would_have_weighed(
    wiring: Wiring, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "TRAINING_LOOK_SECONDS", 0.05)
    wiring.patch_stats = None
    with monkeypatch.context() as without_stats:
        # The recording is not read through either, look after look, before its stats are there.
        without_stats.setattr(cli, "read_recorded_game", None)
        assert await wiring.run_for(0.5) == []
    assert len(wiring.asked_versions) > 1
    assert set(wiring.asked_versions) == {"16.19.712.1234"}
    assert wiring.errors == []
    wiring.patch_stats = fixture_patch_stats()
    (kept_lesson,) = await wiring.run_for(15, until_a_line_is_kept=True)
    assert len(kept_lesson.fights) == 1


async def test_a_mistake_in_the_reading_is_reported_and_the_tuning_reaches_it(
    wiring: Wiring, monkeypatch: pytest.MonkeyPatch
) -> None:
    given_tunings: list[Tuning] = []

    def fail(_recording: Path, tuning: Tuning, **_options: object) -> RecordedGame:
        given_tunings.append(tuning)
        raise KeyError("a mistake in the code")

    monkeypatch.setattr(cli, "read_recorded_game", fail)
    own_tuning = Tuning()
    await wiring.run_for(0.5, own_tuning)
    assert [tuning is own_tuning for tuning in given_tunings] == [True]
    assert wiring.errors == [("learning from a recording", "KeyError")]


async def test_a_stop_does_not_wait_for_the_patchs_stats(
    wiring: Wiring, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Data Dragon may take a connection and never answer: a request waits fifteen seconds for it.
    is_asked = asyncio.Event()

    async def never_answer(_game_version: str | None) -> PatchStats | None:
        is_asked.set()
        await asyncio.Event().wait()
        return None

    monkeypatch.setattr(wiring, "load_stats", never_answer)
    assert await wiring.run_for(0.5) == []
    assert is_asked.is_set()
    assert wiring.errors == []


def test_a_reading_gives_way_between_two_answers_of_the_game_too(tmp_path: Path) -> None:
    recording = recording_with_a_fight(tmp_path)
    line_count = len(list(iter_recording_lines(recording)))
    # A recording is read twice: for the client's answers, and then for the game's.
    answers = itertools.chain([False] * line_count, itertools.repeat(True))
    with pytest.raises(GaveWayError):
        read_recorded_game(recording, must_give_way=functools.partial(next, answers))


def test_the_training_of_either_model_gives_way() -> None:
    fights = [lesson_with_fights(index, 2.0) for index in range(MIN_GAMES_TO_FIT)]
    rift = dataclasses.replace(
        lesson_with_fights(0, 2.0), fights=(), past_games=rift_games(NEW_GAME_AT, MIN_GAMES_TO_FIT)
    )
    for lessons in (fights, [rift]):
        with pytest.raises(GaveWayError):
            learn(lessons, must_give_way=lambda: True)


async def test_a_reading_ends_at_once_when_the_engine_is_asked_to_stop(
    wiring: Wiring, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Reading a long game takes some ten seconds, in a thread that a stop has to wait for.
    is_test_over = threading.Event()
    line_count = 0

    def lines_without_an_end(recording_path: Path) -> Iterator[RecordingLine]:
        nonlocal line_count
        first_line, *_other_lines = iter_recording_lines(recording_path)
        while not is_test_over.is_set():
            line_count += 1
            yield first_line
            time.sleep(0.001)

    monkeypatch.setattr(scoring, "iter_recording_lines", lines_without_an_end)
    try:
        assert await wiring.run_for(0.5) == []
    finally:
        is_test_over.set()
    assert line_count > 0
    assert wiring.errors == []


async def test_a_game_scored_late_gets_the_numbers_it_was_played_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A recording waits minutes for its timeline, and a training may end meanwhile.
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None),
            poll_interval_seconds=1,
            model_weights=(earlier := ModelWeights(fight_rules=FightRules(steepness=6.0))),
        )
        engine.use_weights(later := ModelWeights(fight_rules=FightRules(steepness=7.0)))
        now = datetime.datetime.now(datetime.UTC)
        for minutes, weights in ((-5, earlier), (5, later)):
            started_at = now + datetime.timedelta(minutes=minutes)
            recording = tmp_path / f"game-{started_at:%Y-%m-%dT%H-%M-%SZ}.jsonl.xz"
            assert cli._weights_played_with(engine, recording) == weights
        assert cli._weights_played_with(engine, tmp_path / "a-game.jsonl.xz") == later

    # And the running app asks for them.
    asked: list[Path] = []
    given: list[object] = []

    def weights_of(_engine: OverlayEngine, recording_path: Path) -> ModelWeights:
        asked.append(recording_path)
        return earlier

    async def note_weights(_recording: Path, _load_stats: object, **options: object) -> None:
        given.append(options["weights"])

    async def record_one_game(*_arguments: object, **options: object) -> None:
        await cast("Callable[[Path], Awaitable[None]]", options["on_recorded"])(recording)

    monkeypatch.setattr(cli, "_weights_played_with", weights_of)
    monkeypatch.setattr(cli, "after_the_game", note_weights)
    monkeypatch.setattr(cli, "record_games", record_one_game)
    settings = Settings(
        game_api_base_url=unused_local_url(),
        league_client_base_url=unused_local_url(),
        download_patch_stats=False,
        patch_data_directory=tmp_path / "patch-data",
        recordings_directory=tmp_path / "recordings",
    )
    async with running_app(settings) as app:
        await app.status_when(lambda status: part_of(status, "scoring")[1].startswith("Scored"))
    assert (asked[0], given[0]) == (recording, earlier)


async def test_the_engine_uses_new_numbers_from_the_next_answer_on() -> None:
    async def fixture_stats(_game_version: str | None) -> PatchStats:
        return fixture_patch_stats()

    seen: dict[float, float] = {}
    game = scripted_game([all_game_data(600.0)] * 2000, 404)
    async with serve(game) as game_url, aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, game_url, tls_context=None),
            poll_interval_seconds=0.01,
            load_patch_stats=fixture_stats,
            # The fight's chance is only there with the experimental estimates on.
            preferences=OverlayPreferences(show_experimental_estimates=True),
        )
        stop_requested = asyncio.Event()
        engine_task = asyncio.create_task(engine.run(stop_requested))
        for steepness in (1.0, 4.0):
            engine.use_weights(
                ModelWeights(fight_rules=dataclasses.replace(FIGHT_RULES, steepness=steepness))
            )
            await asyncio.sleep(0.3)
            fight = engine.current_state.fight
            assert fight is not None
            seen[steepness] = fight.ally_chance
        stop_requested.set()
        await engine_task
    assert abs(seen[4.0] - 0.5) > abs(seen[1.0] - 0.5)
