import dataclasses
import math
import random
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import pytest

from leagueasymode import refit
from leagueasymode.inference.fights import FIGHT_RULES
from leagueasymode.inference.fitting import brier_score, fit_logistic, solve_linear
from leagueasymode.inference.win_chance import (
    WIN_CHANCE_RULES,
    WinFeatures,
    weights_of,
    win_chance,
)
from leagueasymode.refit import (
    FOLD_COUNT,
    MIN_GAMES_TO_FIT,
    ModelWeights,
    load_model_weights,
    refit_fights,
    refit_win_chance,
    save_model_weights,
)

SEED: Final = 20261009


def test_a_linear_system_is_solved() -> None:
    solution = solve_linear(
        [[2.0, 1.0, -1.0], [-3.0, -1.0, 2.0], [-2.0, 1.0, 2.0]], [8.0, -11.0, -3.0]
    )
    assert solution == pytest.approx([2.0, 3.0, -1.0])


def logistic(log_odds: float) -> float:
    return 1 / (1 + math.exp(-log_odds))


def test_the_fit_finds_the_weights_the_data_came_from() -> None:
    draws = random.Random(SEED)  # noqa: S311  seeded, so that every case can be reproduced
    true_weights = [1.5, -0.8]
    samples = [
        (
            inputs,
            1.0
            if draws.random()
            < logistic(
                sum(weight * value for weight, value in zip(true_weights, inputs, strict=True))
            )
            else 0.0,
        )
        for inputs in ([draws.uniform(-2, 2), draws.uniform(-2, 2)] for _ in range(4000))
    ]
    fitted = fit_logistic(samples, prior=[0.0, 0.0], prior_strengths=[0.1, 0.1])
    assert fitted == pytest.approx(true_weights, abs=0.15)


def test_without_data_the_prior_stands_and_a_strong_prior_holds() -> None:
    assert fit_logistic([], prior=[0.4, 2.0], prior_strengths=[1.0, 1.0]) == pytest.approx(
        [0.4, 2.0]
    )
    samples = [([1.0], 1.0)] * 5 + [([1.0], 0.0)] * 5
    assert fit_logistic(samples, prior=[2.0], prior_strengths=[1e6]) == pytest.approx(
        [2.0], abs=1e-3
    )


def test_a_fit_that_starts_far_off_does_not_run_away() -> None:
    # A whole Newton step from 4 overshoots here, and the next ones went off to 25,000.
    draws = random.Random(SEED)  # noqa: S311  seeded, so that every case can be reproduced
    samples = [
        ([value], 1.0 if draws.random() < logistic(value) else 0.0)
        for value in (draws.uniform(-4.0, 4.0) for _ in range(400))
    ]
    (near,) = fit_logistic(samples, prior=[1.0], prior_strengths=[0.001])
    (far,) = fit_logistic(samples, prior=[12.0], prior_strengths=[0.001])
    assert near == pytest.approx(1.0, abs=0.3)
    assert far == pytest.approx(near, abs=0.02)


def test_each_weight_has_a_pull_of_its_own() -> None:
    samples = [([1.0, 0.0], 1.0), ([0.0, 1.0], 1.0)] * 10
    held, free = fit_logistic(samples, prior=[0.0, 0.0], prior_strengths=[1e6, 0.01])
    assert held == pytest.approx(0.0, abs=1e-3)
    assert free > 2.0


def test_a_sample_counts_as_much_as_its_weight() -> None:
    won, lost = ([1.0], 1.0), ([1.0], 0.0)
    three_to_one = fit_logistic([won, won, won, lost], prior=[0.0], prior_strengths=[1.0])
    weighed = fit_logistic(
        [won, lost], prior=[0.0], prior_strengths=[1.0], sample_weights=[3.0, 1.0]
    )
    assert weighed == pytest.approx(three_to_one)


def test_the_brier_score_is_the_mean_squared_miss() -> None:
    assert brier_score([0.5, 0.5], [1.0, 0.0]) == pytest.approx(0.25)
    assert brier_score([0.9, 0.2], [1.0, 0.0]) == pytest.approx((0.01 + 0.04) / 2)


def features_at(game_minutes: float, gold_lead: float) -> WinFeatures:
    return WinFeatures(
        game_minutes=game_minutes,
        is_blue_side=True,
        gold_lead=gold_lead,
        gold_lead_deviation=0.0,
        team_gold_scale=30_000.0,
        level_lead=0,
        turret_lead=0,
        inhibitor_lead=0,
        dragon_lead=0,
        soul=0,
        baron=0,
        elder=0,
        ally_alive=5,
        enemy_alive=5,
    )


def games_from(true_gold_weight: float, game_count: int) -> list[list[tuple[WinFeatures, float]]]:
    """Games whose results follow a gold weight other than the hand-set one."""
    draws = random.Random(SEED)  # noqa: S311  seeded, so that every case can be reproduced
    true_rules = dataclasses.replace(WIN_CHANCE_RULES, gold_share_weight=true_gold_weight)
    games: list[list[tuple[WinFeatures, float]]] = []
    for _ in range(game_count):
        lead = draws.uniform(-6000.0, 6000.0)
        features = [features_at(float(minute), lead * minute / 30.0) for minute in range(5, 31)]
        has_won = draws.random() < win_chance(features[-1], true_rules).ally_chance
        games.append([(feature, 1.0 if has_won else 0.0) for feature in features])
    return games


def test_the_win_chance_is_refit_when_held_out_games_score_better() -> None:
    result = refit_win_chance(games_from(true_gold_weight=25.0, game_count=60), WIN_CHANCE_RULES)
    assert result is not None
    assert (result.model, result.game_count, result.sample_count) == ("win chance", 60, 60 * 26)
    assert result.fitted_brier < result.current_brier
    assert result.is_kept
    assert result.rules.gold_share_weight > WIN_CHANCE_RULES.gold_share_weight


def test_many_games_outweigh_the_gold_weight_they_start_from() -> None:
    # The guess the first fit started from is not what comes out: the games are.
    games = games_from(true_gold_weight=9.0, game_count=400)
    from_below, from_above = (
        refit_win_chance(games, dataclasses.replace(WIN_CHANCE_RULES, gold_share_weight=guess))
        for guess in (4.0, 20.0)
    )
    assert from_below is not None
    assert from_above is not None
    assert from_above.rules.gold_share_weight == pytest.approx(
        from_below.rules.gold_share_weight, rel=0.1
    )


def test_a_game_counts_once_however_many_of_its_minutes_are_read() -> None:
    # The minutes of one game share one result, so reading it twice as often teaches no more.
    games = games_from(true_gold_weight=25.0, game_count=MIN_GAMES_TO_FIT)
    once = refit_win_chance(games, WIN_CHANCE_RULES)
    read_twice = refit_win_chance([[*game, *game] for game in games], WIN_CHANCE_RULES)
    assert once is not None
    assert read_twice is not None
    assert read_twice.sample_count == 2 * once.sample_count
    assert weights_of(read_twice.rules) == pytest.approx(weights_of(once.rules))


def test_too_few_games_are_not_refit() -> None:
    assert refit_win_chance(games_from(25.0, MIN_GAMES_TO_FIT - 1), WIN_CHANCE_RULES) is None


def test_games_the_built_in_weights_were_trained_on_judge_neither() -> None:
    # The built-in weights know the results of those games, so on them they beat any honest fit.
    seen_games = games_from(true_gold_weight=60.0, game_count=60)
    new_games = games_from(true_gold_weight=9.9, game_count=MIN_GAMES_TO_FIT)
    alone = refit_win_chance(new_games, WIN_CHANCE_RULES)
    result = refit_win_chance(new_games, WIN_CHANCE_RULES, seen_games=seen_games)
    assert alone is not None
    assert result is not None
    assert (result.game_count, result.seen_game_count) == (MIN_GAMES_TO_FIT, 60)
    assert result.sample_count == MIN_GAMES_TO_FIT * 26
    assert result.current_brier == alone.current_brier
    # They are learned from all the same.
    assert result.rules.gold_share_weight > alone.rules.gold_share_weight
    too_few = new_games[: MIN_GAMES_TO_FIT - 1]
    assert refit_win_chance(too_few, WIN_CHANCE_RULES, seen_games=seen_games) is None


def test_the_fights_steepness_is_refit_from_their_strength_ratios() -> None:
    draws = random.Random(SEED)  # noqa: S311  seeded, so that every case can be reproduced
    games: list[list[tuple[float, float]]] = []
    for _ in range(40):
        ratios = [draws.uniform(-1.0, 1.0) for _ in range(5)]
        games.append(
            [(ratio, 1.0 if draws.random() < logistic(5.0 * ratio) else 0.0) for ratio in ratios]
        )
    result = refit_fights(games, FIGHT_RULES)
    assert result is not None
    assert result.model == "fights"
    assert result.rules.steepness > FIGHT_RULES.steepness


def fight_games(steepness: float, game_count: int) -> list[list[tuple[float, float]]]:
    """Games of thirty fights, which the stronger side wins as often as `steepness` has it."""
    draws = random.Random(SEED)  # noqa: S311  seeded, so that every case can be reproduced
    return [
        [
            (ratio, 1.0 if draws.random() < logistic(steepness * ratio) else 0.0)
            for ratio in (draws.uniform(-1.0, 1.0) for _ in range(30))
        ]
        for _ in range(game_count)
    ]


def test_the_fights_built_in_steepness_is_judged_on_new_games_alone_too() -> None:
    new_games = fight_games(steepness=FIGHT_RULES.steepness, game_count=MIN_GAMES_TO_FIT)
    seen_games = fight_games(steepness=8.0, game_count=60)
    alone = refit_fights(new_games, FIGHT_RULES)
    result = refit_fights(new_games, FIGHT_RULES, seen_games=seen_games)
    assert alone is not None
    assert result is not None
    assert (result.game_count, result.seen_game_count) == (MIN_GAMES_TO_FIT, 60)
    assert result.current_brier == alone.current_brier
    assert result.rules.steepness > alone.rules.steepness + 1.0
    # The older games say otherwise, and each fold learned from them: the new ones turn it down.
    assert not result.is_kept
    assert result.fitted_brier > alone.fitted_brier
    assert refit_fights(new_games[1:], FIGHT_RULES, seen_games=seen_games) is None


def test_each_game_is_judged_by_a_fit_that_did_not_see_it(monkeypatch: pytest.MonkeyPatch) -> None:
    trained_on: list[list[float]] = []

    def noting_fit(
        samples: Sequence[tuple[Sequence[float], float]], **_options: object
    ) -> list[float]:
        trained_on.append([inputs[0] for inputs, _ in samples])
        return [1.0]

    monkeypatch.setattr(refit, "fit_logistic", noting_fit)
    # Each game has one fight, whose strength ratio is the game's number.
    new_numbers = [float(number) for number in range(1, 24)]
    seen_numbers = [101.0, 102.0]
    refit_fights(
        [[(number, 1.0)] for number in new_numbers],
        FIGHT_RULES,
        seen_games=[[(number, 1.0)] for number in seen_numbers],
    )
    # One fit a fold, in some order, and one on every game, which the engine would use.
    *fold_fits, last_fit = sorted(trained_on, key=len)
    assert sorted(last_fit) == [*new_numbers, *seen_numbers]
    assert len(fold_fits) == FOLD_COUNT
    held_out = [sorted({*new_numbers, *seen_numbers} - {*fold_fit}) for fold_fit in fold_fits]
    assert sorted(number for numbers in held_out for number in numbers) == new_numbers
    assert all(numbers for numbers in held_out)


def test_the_weights_are_kept_on_disk_and_read_back(tmp_path: Path) -> None:
    weights_path = tmp_path / "model-weights.json"
    weights = ModelWeights(
        win_rules=dataclasses.replace(WIN_CHANCE_RULES, gold_share_weight=12.5),
        fight_rules=dataclasses.replace(FIGHT_RULES, steepness=2.6),
    )
    save_model_weights(weights_path, weights)
    assert load_model_weights(weights_path) == weights
    assert load_model_weights(tmp_path / "none.json") is None
    (tmp_path / "broken.json").write_text("{not json")
    assert load_model_weights(tmp_path / "broken.json") is None


def test_only_a_model_that_was_kept_is_written_down(tmp_path: Path) -> None:
    # The other follows the built-in weights, also once a newer build brings better ones.
    weights_path = tmp_path / "model-weights.json"
    weights = ModelWeights(fight_rules=dataclasses.replace(FIGHT_RULES, steepness=1.1))
    save_model_weights(weights_path, weights)
    assert "win_chance" not in weights_path.read_text()
    assert load_model_weights(weights_path) == weights


def test_weights_fitted_against_older_built_in_ones_are_not_used(tmp_path: Path) -> None:
    # As version 1 wrote them, with the hand-set numbers of the model that was not kept.
    weights_path = tmp_path / "model-weights.json"
    save_model_weights(
        weights_path, ModelWeights(fight_rules=dataclasses.replace(FIGHT_RULES, steepness=1.4))
    )
    older_text = weights_path.read_text().replace('"version": 2', '"version": 1')
    assert '"version": 1' in older_text
    weights_path.write_text(older_text)
    assert load_model_weights(weights_path) is None
