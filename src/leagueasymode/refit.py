"""Refitting the models on recorded games (phase 5.5), and keeping their weights.

The win chance (estimator 12) is refit on every minute of every Rift game with its result, those
recorded and the past ones a recording holds (`past_games.py`); the fights (estimator 10) on every
fight of the recorded games' timelines, by the logarithm of the two sides' strengths. The minutes
of a game share one result, so each game counts once however long it ran.

Each fit is judged against the built-in weights, those the models carry in their rules, on games
neither has seen: only games newer than those the built-in weights were trained on, split into ten
folds, each scored by a fit made without its fold. The older games are learned from too, and judge
nothing: on them the built-in weights score better than any honest fit, for they know the results.
The fitted weights are kept only when they score better, and a model is not refit on fewer than 20
new games. The weights kept are written to a file the engine reads at its start
(`LEAGUEASYMODE_MODEL_WEIGHTS`); without it, the built-in weights stand.
"""

import dataclasses
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from leagueasymode.atomic_write import write_whole
from leagueasymode.giving_way import never_gives_way, until_asked
from leagueasymode.inference.fights import FIGHT_RULES, FightRules
from leagueasymode.inference.fitting import brier_score, fit_logistic, logistic
from leagueasymode.inference.win_chance import (
    WEIGHT_FIELDS,
    WIN_CHANCE_RULES,
    WinChanceRules,
    WinFeatures,
    feature_vector,
    rules_with_weights,
    weights_of,
    win_chance,
)

MIN_GAMES_TO_FIT: Final = 20
# Games are held out in this many folds: each game is scored by a fit made without its fold.
FOLD_COUNT: Final = 10
# How hard each fit is pulled toward the built-in weights, in log-likelihood (`fit_logistic`), so
# that a few games do not carry it off and hundreds do. The gold's weight is held by what a usual
# lead is worth, a tenth of the gold, as the others are by one turret or one dragon: held by its
# own size, and at ten times this, it stood wherever it was first guessed, whatever 693 games
# said.
WIN_PRIOR_STRENGTH: Final = 0.5
USUAL_GOLD_SHARE: Final = 0.1
FIGHT_PRIOR_STRENGTH: Final = 5.0
# To raise whenever the built-in weights change: a fit was judged against those of its day.
WEIGHTS_FILE_VERSION: Final = 2

logger = logging.getLogger(__name__)

# One game's samples: what a model read, and the result (1 for your team, 0 for the other).
type WinSamples = Sequence[tuple[WinFeatures, float]]
type FightSamples = Sequence[tuple[float, float]]


@dataclass(frozen=True)
class RefitResult[Rules]:
    """One model refit: its scores before and after, and the weights fitted on every game."""

    model: str
    # The new games it was judged on, their samples, and the older ones it learned from besides.
    game_count: int
    sample_count: int
    seen_game_count: int
    # The Brier score of the weights in use, and of fits each made without the game scored.
    current_brier: float
    fitted_brier: float
    rules: Rules

    @property
    def is_kept(self) -> bool:
        """Whether the fitted weights scored better on games they did not see."""
        return self.fitted_brier < self.current_brier

    def describe(self) -> str:
        """Return the refit in one line, as `leagueasymode fit` prints it.

        Returns:
            Such as "win chance: 24 games, 712 samples: built-in 0.201, refit 0.188 (each game
            held out, 693 older ones learned from too): kept".
        """
        older_text = (
            f", {self.seen_game_count} older ones learned from too" if self.seen_game_count else ""
        )
        verdict = "kept" if self.is_kept else "not kept, the built-in weights are better"
        return (
            f"{self.model}: {self.game_count} games, {self.sample_count} samples: built-in "
            f"{self.current_brier:.3f}, refit {self.fitted_brier:.3f} (each game held "
            f"out{older_text}): {verdict}"
        )


@dataclass(frozen=True)
class ModelWeights:
    """The weights the engine uses for the refit models."""

    win_rules: WinChanceRules = WIN_CHANCE_RULES
    fight_rules: FightRules = FIGHT_RULES


def refit_win_chance(
    games: Sequence[WinSamples],
    rules: WinChanceRules = WIN_CHANCE_RULES,
    *,
    seen_games: Sequence[WinSamples] = (),
    must_give_way: Callable[[], bool] = never_gives_way,
) -> RefitResult[WinChanceRules] | None:
    """Refit the win chance's weights, and check them game by game.

    Args:
        games: Each game's minutes and its result: games the weights in use were not trained on.
        rules: The weights in use, which the fit is pulled toward and compared with.
        seen_games: The games they were trained on, learned from and not judged on.
        must_give_way: Asked before each fit; the first yes ends the refit.

    Returns:
        The refit; None on fewer than 20 games with samples, the seen ones aside.

    Raises:
        GaveWayError: The refit was asked to end.
    """
    games_with_samples = [game for game in games if game]
    seen_with_samples = [game for game in seen_games if game]
    if len(games_with_samples) < MIN_GAMES_TO_FIT:
        return None
    current_weights = weights_of(rules)
    prior = [current_weights[feature] for feature in WEIGHT_FIELDS]
    prior_strengths = [
        WIN_PRIOR_STRENGTH * (USUAL_GOLD_SHARE**2 if feature == "gold_share" else 1.0)
        for feature in WEIGHT_FIELDS
    ]

    def fitted(training: Sequence[WinSamples]) -> WinChanceRules:
        samples = [
            (feature_vector(features, rules), result)
            for game in training
            for features, result in game
        ]
        weights = fit_logistic(
            samples,
            prior=prior,
            prior_strengths=prior_strengths,
            sample_weights=[1 / len(game) for game in training for _ in game],
        )
        return rules_with_weights(rules, weights)

    def chances(game: WinSamples, game_rules: WinChanceRules) -> list[float]:
        return [win_chance(features, game_rules).ally_chance for features, _ in game]

    held_out_chances = _held_out(
        games_with_samples, seen_with_samples, fitted, chances, must_give_way
    )
    results = [result for game in _by_fold(games_with_samples) for _, result in game]
    return RefitResult(
        model="win chance",
        game_count=len(games_with_samples),
        sample_count=len(results),
        seen_game_count=len(seen_with_samples),
        current_brier=brier_score(
            [chance for game in _by_fold(games_with_samples) for chance in chances(game, rules)],
            results,
        ),
        fitted_brier=brier_score(held_out_chances, results),
        rules=fitted([*seen_with_samples, *games_with_samples]),
    )


def refit_fights(
    games: Sequence[FightSamples],
    rules: FightRules = FIGHT_RULES,
    *,
    seen_games: Sequence[FightSamples] = (),
    must_give_way: Callable[[], bool] = never_gives_way,
) -> RefitResult[FightRules] | None:
    """Refit the fights' steepness, and check it game by game.

    Args:
        games: Each game's fights: the logarithm of the two sides' strengths, and the result. Games
            the steepness in use was not trained on.
        rules: The rules in use, whose steepness the fit is pulled toward and compared with.
        seen_games: The games it was trained on, learned from and not judged on.
        must_give_way: Asked before each fit; the first yes ends the refit.

    Returns:
        The refit; None on fewer than 20 games with fights, the seen ones aside.

    Raises:
        GaveWayError: The refit was asked to end.
    """
    games_with_samples = [game for game in games if game]
    seen_with_samples = [game for game in seen_games if game]
    if len(games_with_samples) < MIN_GAMES_TO_FIT:
        return None

    def fitted(training: Sequence[FightSamples]) -> FightRules:
        samples = [([log_ratio], result) for game in training for log_ratio, result in game]
        (steepness,) = fit_logistic(
            samples, prior=[rules.steepness], prior_strengths=[FIGHT_PRIOR_STRENGTH]
        )
        return dataclasses.replace(rules, steepness=steepness)

    def chances(game: FightSamples, game_rules: FightRules) -> list[float]:
        return [logistic(game_rules.steepness * log_ratio) for log_ratio, _ in game]

    results = [result for game in _by_fold(games_with_samples) for _, result in game]
    return RefitResult(
        model="fights",
        game_count=len(games_with_samples),
        sample_count=len(results),
        seen_game_count=len(seen_with_samples),
        current_brier=brier_score(
            [chance for game in _by_fold(games_with_samples) for chance in chances(game, rules)],
            results,
        ),
        fitted_brier=brier_score(
            _held_out(games_with_samples, seen_with_samples, fitted, chances, must_give_way),
            results,
        ),
        rules=fitted([*seen_with_samples, *games_with_samples]),
    )


def save_model_weights(weights_path: Path, weights: ModelWeights) -> None:
    """Write the weights the engine uses, replacing the file whole.

    Args:
        weights_path: The file.
        weights: The weights. A model with the built-in ones is left out of the file, so that it
            follows them once a newer build brings others.
    """
    refit_sections = {
        section: dataclasses.asdict(rules)
        for section, rules, built_in_rules in (
            ("win_chance", weights.win_rules, WIN_CHANCE_RULES),
            ("fights", weights.fight_rules, FIGHT_RULES),
        )
        if rules != built_in_rules
    }
    write_whole(
        weights_path,
        json.dumps({"version": WEIGHTS_FILE_VERSION, **refit_sections}, indent=2) + "\n",
    )


def load_model_weights(weights_path: Path) -> ModelWeights | None:
    """Read the weights the engine uses.

    Args:
        weights_path: The file.

    Returns:
        The weights, the built-in ones for a model the file leaves out; None when the file is
        missing, cannot be read, or was fitted against older built-in weights, so that today's
        stand.
    """
    try:
        payload = json.loads(weights_path.read_text())
        if payload["version"] != WEIGHTS_FILE_VERSION:
            logger.info("the model weights in %s are of an older build", weights_path)
            return None
        return ModelWeights(
            win_rules=WinChanceRules(**payload.get("win_chance", {})),
            fight_rules=FightRules(**payload.get("fights", {})),
        )
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning(
            "could not read the model weights in %s; the built-in ones stand", weights_path
        )
        return None


def _by_fold[Game](games: Sequence[Game]) -> list[Game]:
    """Return the games in the order the held-out scores take them: fold by fold.

    Args:
        games: The games.

    Returns:
        The games, those of the first fold first.
    """
    return [game for fold in range(FOLD_COUNT) for game in _fold(games, fold)]


def _fold[Game](games: Sequence[Game], fold: int) -> list[Game]:
    """Return the games of one fold: every tenth, from the fold's number.

    Args:
        games: The games.
        fold: The fold, from 0.

    Returns:
        Its games.
    """
    return [game for index, game in enumerate(games) if index % FOLD_COUNT == fold]


def _held_out[Game, Rules](
    games: Sequence[Game],
    seen_games: Sequence[Game],
    fitted: Callable[[Sequence[Game]], Rules],
    chances: Callable[[Game, Rules], list[float]],
    must_give_way: Callable[[], bool],
) -> list[float]:
    """Return each game's chances from a fit made without its fold, fold by fold.

    Args:
        games: The games.
        seen_games: Games every fit learns from, and that are not scored.
        fitted: Fits rules on some games.
        chances: Gives a game's chances under some rules.
        must_give_way: Asked before each fold.

    Returns:
        The chances, in the order of `_by_fold`.

    Raises:
        GaveWayError: The refit was asked to end.
    """
    return [
        chance
        for fold in until_asked(range(FOLD_COUNT), must_give_way)
        for fold_rules in [
            fitted(
                [
                    *seen_games,
                    *(game for index, game in enumerate(games) if index % FOLD_COUNT != fold),
                ]
            )
        ]
        for game in _fold(games, fold)
        for chance in chances(game, fold_rules)
    ]
