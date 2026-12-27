"""What recordings teach the models: the fights and the Rift games to train them on.

A recording teaches twice. Its own game gives its fights and, on the Rift, what the win chance read
each minute as the game was played. And it holds past Rift games of the players met, from their
timelines (`past_games.py`). A game counts once however many recordings hold it, and one recorded as
it was played counts as the engine read it then.

Left out: remakes and Practice Tool games, and games by other rules or against bots, whose results
say nothing about the player's games.
"""

import datetime
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from leagueasymode.data_dragon import PatchStats
from leagueasymode.giving_way import never_gives_way
from leagueasymode.inference.fights import FIGHT_RULES, FightRules
from leagueasymode.inference.win_chance import WIN_CHANCE_RULES, WinChanceRules
from leagueasymode.past_games import (
    TAUGHT_QUEUE_IDS,
    GameKey,
    PastGame,
    key_of,
    past_games_in,
    recorded_game_in,
)
from leagueasymode.refit import ModelWeights, RefitResult, refit_fights, refit_win_chance
from leagueasymode.scoring import (
    RecordedGame,
    counts_toward_thresholds,
    fight_samples,
    win_samples,
)

# The built-in weights were trained on the games of the owner's recordings made before this, so
# only a later game can say whether a new fit is better than they are. To move with the weights.
BUILT_IN_TRAINED_AT: Final = datetime.datetime(2026, 12, 27, 20, tzinfo=datetime.UTC)
# Co-op vs. AI, by the client's ids old and new.
BOT_QUEUE_IDS: Final = frozenset({830, 840, 850, 870, 880, 890})
MILLISECONDS_PER_SECOND: Final = 1000.0


@dataclass(frozen=True)
class Lesson:
    """What one recording teaches."""

    # Its own game; None when the client never gave its details, and it then teaches nothing.
    own_key: GameKey | None
    # Whether its own game was left out: a remake or a Practice Tool game.
    is_left_out: bool
    # Its own game's fights: the logarithm of the two sides' strengths, and the result.
    fights: tuple[tuple[float, float], ...]
    # Its own game as the win chance read it, on the Rift.
    own_rift_game: PastGame | None
    past_games: tuple[PastGame, ...]


@dataclass(frozen=True)
class LessonsLearned:
    """Both models refit, each None on too few new games, and how many there were."""

    win_refit: RefitResult[WinChanceRules] | None
    fight_refit: RefitResult[FightRules] | None
    new_rift_game_count: int
    seen_rift_game_count: int
    new_fight_game_count: int
    seen_fight_game_count: int

    def better_weights(self, current: ModelWeights) -> ModelWeights:
        """Return the weights to use from now on.

        Args:
            current: Those in use: the built-in ones, or an earlier fit's.

        Returns:
            For each model its refit where it did better than the built-in weights, those where it
            did not, and the ones in use where there were too few new games to tell.
        """
        return ModelWeights(
            win_rules=_better_rules(self.win_refit, WIN_CHANCE_RULES, current.win_rules),
            fight_rules=_better_rules(self.fight_refit, FIGHT_RULES, current.fight_rules),
        )


def lesson_of(game: RecordedGame, patch_stats: PatchStats | None) -> Lesson:
    """Return what a recording teaches.

    Args:
        game: The recording, read. One fetched once the game was over has no answers of its own,
            and teaches by its timeline alone.
        patch_stats: The stats of the game's patch, without which its fights cannot be weighed.

    Returns:
        The lesson.
    """
    own_game = recorded_game_in(game.client_resources)
    own_key = key_of(own_game) if own_game is not None else None
    queue_id = own_game.queue_id if own_game is not None else 0
    is_counted = counts_toward_thresholds(game)
    own_samples = win_samples(game) if is_counted and queue_id in TAUGHT_QUEUE_IDS else []
    return Lesson(
        own_key=own_key,
        is_left_out=bool(game.minute_snapshots) and not is_counted,
        fights=(
            tuple(fight_samples(game, patch_stats))
            if is_counted and queue_id not in BOT_QUEUE_IDS
            else ()
        ),
        own_rift_game=(
            PastGame(key=own_key, samples=tuple(own_samples))
            if own_key is not None and own_samples
            else None
        ),
        past_games=tuple(past_games_in(game.client_resources)),
    )


def learn(
    lessons: Sequence[Lesson], *, must_give_way: Callable[[], bool] = never_gives_way
) -> LessonsLearned:
    """Refit both models on what recordings teach, each game counted once.

    Args:
        lessons: What each recording teaches.
        must_give_way: Asked before each fit; the first yes ends the training.

    Returns:
        The refits, judged on the games the built-in weights were not trained on.

    Raises:
        GaveWayError: The training was asked to end.
    """
    past_game_by_key = {game.key: game for lesson in lessons for game in lesson.past_games}
    own_game_by_key = {
        lesson.own_rift_game.key: lesson.own_rift_game
        for lesson in lessons
        if lesson.own_rift_game is not None
    }
    rift_game_by_key = {**past_game_by_key, **own_game_by_key}
    fights_by_key = {
        lesson.own_key: lesson.fights
        for lesson in lessons
        if lesson.own_key is not None and lesson.fights
    }
    new_rift_games = [game.samples for key, game in rift_game_by_key.items() if is_new(key)]
    seen_rift_games = [game.samples for key, game in rift_game_by_key.items() if not is_new(key)]
    new_fight_games = [fights for key, fights in fights_by_key.items() if is_new(key)]
    seen_fight_games = [fights for key, fights in fights_by_key.items() if not is_new(key)]
    return LessonsLearned(
        win_refit=refit_win_chance(
            new_rift_games, seen_games=seen_rift_games, must_give_way=must_give_way
        ),
        fight_refit=refit_fights(
            new_fight_games, seen_games=seen_fight_games, must_give_way=must_give_way
        ),
        new_rift_game_count=len(new_rift_games),
        seen_rift_game_count=len(seen_rift_games),
        new_fight_game_count=len(new_fight_games),
        seen_fight_game_count=len(seen_fight_games),
    )


def is_new(key: GameKey) -> bool:
    """Return whether a game was made after the built-in weights were trained.

    Args:
        key: The game.

    Returns:
        Whether it was, so that they cannot know its result.
    """
    created_at_milliseconds, _ = key
    return created_at_milliseconds >= BUILT_IN_TRAINED_AT.timestamp() * MILLISECONDS_PER_SECOND


def _better_rules[Rules](
    refit: RefitResult[Rules] | None, built_in: Rules, current: Rules
) -> Rules:
    """Return one model's rules to use from now on.

    Args:
        refit: Its refit; None on too few new games.
        built_in: The built-in rules.
        current: The rules in use.

    Returns:
        The rules.
    """
    if refit is None:
        return current
    return refit.rules if refit.is_kept else built_in
