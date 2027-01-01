"""What each recording teaches the models, and which games count."""

import dataclasses
import datetime
from pathlib import Path
from typing import Final

import pytest

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import DEFAULT_PLAYERS, GAME_ID, RANKED_SOLO_QUEUE_ID
from leagueasymode import lessons as lessons_module
from leagueasymode.inference.fights import FIGHT_RULES, FightRules
from leagueasymode.lessons import BUILT_IN_TRAINED_AT, Lesson, is_new, learn, lesson_of
from leagueasymode.refit import MIN_GAMES_TO_FIT, ModelWeights, RefitResult
from leagueasymode.scoring import read_recorded_game
from past_game_payloads import CREATED_AT_MILLISECONDS, NEW_GAME_AT, answers_with, past_game
from recorded_games import (
    game_timeline,
    kill,
    players_at,
    recording_with_a_fight,
    write_scored_recording,
)


def lesson_from(recording: Path) -> Lesson:
    return lesson_of(read_recorded_game(recording), fixture_patch_stats())


def test_a_recorded_rift_game_teaches_its_minutes_and_its_fights(tmp_path: Path) -> None:
    lesson = lesson_from(recording_with_a_fight(tmp_path))
    assert not lesson.is_left_out
    ((strength_ratio, result),) = lesson.fights
    assert strength_ratio > 0
    assert result == 1.0
    assert lesson.own_rift_game is not None
    # As the engine read it, from 0:00 to 15:00.
    assert len(lesson.own_rift_game.samples) == 16
    assert {result for _, result in lesson.own_rift_game.samples} == {1.0}


@pytest.mark.parametrize(("game_mode", "last_minute"), [("PRACTICETOOL", 15), ("CLASSIC", 4)])
def test_a_remake_or_a_practice_tool_game_teaches_nothing(
    tmp_path: Path, game_mode: str, last_minute: int
) -> None:
    recording = write_scored_recording(
        tmp_path,
        DEFAULT_PLAYERS,
        # A fight before the shorter of the two ends, which it would teach.
        timeline=game_timeline(
            events_by_minute={3: [kill(185.0, 1, 7, [2, 3]), kill(190.0, 3, 8, [1])]}
        ),
        winning_team_id=100,
        queue_id=RANKED_SOLO_QUEUE_ID,
        game_mode=game_mode,
        last_minute=last_minute,
    )
    lesson = lesson_from(recording)
    assert lesson.is_left_out
    assert lesson.own_rift_game is None
    assert lesson.fights == ()


def test_a_game_against_bots_teaches_nothing(tmp_path: Path) -> None:
    lesson = lesson_from(recording_with_a_fight(tmp_path, queue_id=890))
    assert (lesson.fights, lesson.own_rift_game) == ((), None)


def test_a_mode_with_rules_of_its_own_teaches_only_its_fights(tmp_path: Path) -> None:
    lesson = lesson_from(recording_with_a_fight(tmp_path, queue_id=900))  # URF, on the Rift
    assert len(lesson.fights) == 1
    assert lesson.own_rift_game is None


# ARAM: Mayhem's queues and its "Classic-ish" variant's, by the game's own list of queues.
EVERY_MAYHEM_QUEUE_ID: Final = (2400, 2401, 2403, 2405, 2410, 3240, 3270, 2450, 3280)


@pytest.mark.parametrize("queue_id", EVERY_MAYHEM_QUEUE_ID)
def test_a_mayhem_of_any_of_its_queues_teaches_its_fights_and_not_the_win_chance(
    tmp_path: Path, queue_id: int
) -> None:
    # A guard, which passed before: no queue of Mayhem's needs naming. None is among the queues
    # that teach the win chance or the bots' queues, and their map gives no win samples either.
    lesson = lesson_from(recording_with_a_fight(tmp_path, queue_id=queue_id, map_number=12))
    assert len(lesson.fights) == 1
    assert lesson.own_rift_game is None


def test_an_aram_brings_the_past_rift_games_of_its_players(tmp_path: Path) -> None:
    recording = write_scored_recording(
        tmp_path,
        DEFAULT_PLAYERS,
        winning_team_id=100,
        map_number=12,
        game_mode="ARAM",
        queue_id=2400,
        client_answers=answers_with(past_game(7), timelines={7: game_timeline()}),
    )
    lesson = lesson_from(recording)
    assert lesson.own_rift_game is None
    assert [game.key for game in lesson.past_games] == [(CREATED_AT_MILLISECONDS, 960)]


def test_each_game_counts_once_however_many_recordings_hold_it(tmp_path: Path) -> None:
    game_ids = range(100, 103)
    answers = answers_with(
        *(
            past_game(game_id, created_at_milliseconds=CREATED_AT_MILLISECONDS + game_id)
            for game_id in game_ids
        ),
        timelines={game_id: game_timeline() for game_id in game_ids},
    )
    lessons = []
    for name in ("raw", "anonymized-copy"):
        (tmp_path / name).mkdir()
        recording = write_scored_recording(
            tmp_path / name,
            players_at(are_positions_given=True),
            timeline=game_timeline(
                events_by_minute={10: [kill(605.0, 1, 7, [2, 3]), kill(610.0, 3, 8, [1])]}
            ),
            winning_team_id=100,
            queue_id=RANKED_SOLO_QUEUE_ID,
            created_at_milliseconds=NEW_GAME_AT,
            client_answers=answers,
        )
        lessons.append(lesson_from(recording))
    learned = learn(lessons)
    assert (learned.new_rift_game_count, learned.seen_rift_game_count) == (1, 3)
    assert (learned.new_fight_game_count, learned.seen_fight_game_count) == (1, 0)


def test_your_own_game_counts_as_the_engine_read_it_not_as_your_match_list_has_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    learned_from: list[object] = []
    monkeypatch.setattr(
        lessons_module, "refit_win_chance", lambda games, **_seen: learned_from.extend(games)
    )
    # Your own game comes back in your match list once it is over.
    own_game = past_game(GAME_ID, created_at_milliseconds=NEW_GAME_AT)
    recording = write_scored_recording(
        tmp_path,
        DEFAULT_PLAYERS,
        timeline=game_timeline(),
        details=own_game,
        client_answers=answers_with(own_game, timelines={GAME_ID: game_timeline()}),
    )
    lesson = lesson_from(recording)
    assert lesson.own_rift_game is not None
    assert [game.key for game in lesson.past_games] == [lesson.own_rift_game.key]
    assert lesson.past_games[0].samples != lesson.own_rift_game.samples
    assert learn([lesson]).new_rift_game_count == 1
    assert learned_from == [lesson.own_rift_game.samples]


def test_new_games_judge_the_fit_and_older_ones_only_teach_it(tmp_path: Path) -> None:
    game_ids = range(100, 100 + 2 * MIN_GAMES_TO_FIT)
    answers = answers_with(
        *(
            past_game(
                game_id,
                # Every other game is older than the built-in weights.
                created_at_milliseconds=(
                    (NEW_GAME_AT if game_id % 2 else CREATED_AT_MILLISECONDS) + game_id
                ),
                winning_team_id=100 if game_id % 3 else 200,
            )
            for game_id in game_ids
        ),
        timelines={game_id: game_timeline() for game_id in game_ids},
    )
    recording = write_scored_recording(tmp_path, DEFAULT_PLAYERS, client_answers=answers)
    learned = learn([lesson_from(recording)])
    assert learned.win_refit is not None
    assert (learned.win_refit.game_count, learned.win_refit.seen_game_count) == (20, 20)
    assert learned.win_refit.sample_count == 20 * 14
    assert learned.fight_refit is None


def test_a_game_is_new_once_the_built_in_weights_cannot_know_it() -> None:
    trained_at = round(BUILT_IN_TRAINED_AT.timestamp() * 1000)
    assert not is_new((trained_at - 1, 1800))
    assert is_new((trained_at, 1800))
    assert trained_at < NEW_GAME_AT
    assert BUILT_IN_TRAINED_AT.tzinfo is datetime.UTC


def test_new_fights_judge_the_steepness_and_older_ones_only_teach_it() -> None:
    def lesson_of_fights(created_at_milliseconds: int) -> Lesson:
        # Won by the stronger side three times in four.
        fights = tuple((0.5, 1.0 if index % 4 else 0.0) for index in range(20))
        return Lesson(
            own_key=(created_at_milliseconds, 1200),
            is_left_out=False,
            fights=fights,
            own_rift_game=None,
            past_games=(),
        )

    learned = learn(
        [
            *(lesson_of_fights(NEW_GAME_AT + index) for index in range(MIN_GAMES_TO_FIT)),
            *(lesson_of_fights(CREATED_AT_MILLISECONDS + index) for index in range(3)),
        ]
    )
    assert learned.fight_refit is not None
    assert learned.fight_refit.game_count == MIN_GAMES_TO_FIT
    assert learned.fight_refit.seen_game_count == 3
    assert learned.fight_refit.sample_count == MIN_GAMES_TO_FIT * 20


def test_a_model_judged_worse_goes_back_to_the_built_in_weights() -> None:
    def refit(rules: FightRules, fitted_brier: float) -> RefitResult[FightRules]:
        return RefitResult(
            model="fights",
            game_count=MIN_GAMES_TO_FIT,
            sample_count=300,
            seen_game_count=0,
            current_brier=0.22,
            fitted_brier=fitted_brier,
            rules=rules,
        )

    learned = learn([])
    earlier = ModelWeights(fight_rules=dataclasses.replace(FIGHT_RULES, steepness=1.1))
    fitted_rules = dataclasses.replace(FIGHT_RULES, steepness=2.2)
    better = dataclasses.replace(learned, fight_refit=refit(fitted_rules, 0.21))
    worse = dataclasses.replace(learned, fight_refit=refit(fitted_rules, 0.23))
    # Too few games to judge by: what an earlier fit kept stays.
    assert learned.better_weights(earlier) == earlier
    assert better.better_weights(earlier).fight_rules == fitted_rules
    assert worse.better_weights(earlier) == ModelWeights()
