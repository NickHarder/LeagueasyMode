"""You (estimator 13): facts about your game, from your own exact numbers and theirs.

- **Their damage:** how much of what the enemy team deals is physical and how much magic, so that
  you can choose between armor and magic resist (`their_damage.py`).
- **Holding gold:** how long your unspent gold has stayed at 1,300 or more while you are alive,
  about a component and a ward, a first guess.
- **Your lane opponent:** until 10:00, the enemy in your role and their usual creep score and gold
  at 10:00 in it, from their recent games' timelines, beside your own pace.
"""

from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict

from leagueasymode.data_dragon import PatchStats
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.gold import NEW_GAME_SLACK_SECONDS
from leagueasymode.inference.their_damage import physical_share_of_the_enemy
from leagueasymode.overlay_state import LaneOpponent, PlayerCard, YouPanel
from leagueasymode.patch_data import ItemCatalog

SECONDS_PER_MINUTE: Final = 60.0


class YouRules(BaseModel):
    """The You panel's thresholds: `tuning.json`'s "you"."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    holding_gold_threshold: float = 1300.0
    # Creep score a minute is shown from this time; before it, too little has died.
    creep_pace_from_seconds: float = 180.0
    # Your lane opponent's usual numbers at 10:00 are shown until then.
    lane_opponent_until_seconds: float = 600.0


YOU_RULES: Final = YouRules()


def lane_opponent(cards: Sequence[PlayerCard]) -> LaneOpponent | None:
    """Return the enemy in your role, and their usual creep score and gold at 10:00 in it.

    Args:
        cards: Every player's card.

    Returns:
        The opponent; None when your role or theirs is a guess, or their games read have no
        numbers at 10:00.
    """
    you = next((card for card in cards if card.is_you), None)
    if you is None or you.role_confidence == "guess":
        return None
    opponent = next(
        (
            card
            for card in cards
            if card.side == "enemy" and card.role == you.role and card.role_confidence != "guess"
        ),
        None,
    )
    intel = opponent.intel if opponent is not None else None
    if (
        opponent is None
        or intel is None
        or intel.ten_minute_creep_score is None
        or intel.ten_minute_gold is None
    ):
        return None
    return LaneOpponent(
        champion_name=opponent.champion_name,
        ten_minute_creep_score=intel.ten_minute_creep_score,
        ten_minute_gold=intel.ten_minute_gold,
        ten_minute_games=intel.ten_minute_games,
    )


class YouTracker:
    """Follows how long you have held your gold, one answer of the game's API after another.

    A game time well before the last one seen starts a new game, and the tracker over.
    """

    def __init__(self, rules: YouRules = YOU_RULES) -> None:
        """Start with no game.

        Args:
            rules: The threshold of gold held.
        """
        self.rules: Final = rules
        self._holding_since_seconds: float | None = None
        self._last_game_time_seconds = 0.0

    def update(self, snapshot: GameSnapshot) -> float | None:
        """Take in one answer of the game's API, and return how long you have held your gold.

        Args:
            snapshot: The game's state.

        Returns:
            The seconds your unspent gold has stayed at the threshold or more while alive; None
            while it is below, while you are dead, or when spectating.
        """
        game_time_seconds = snapshot.game_data.game_time_seconds
        if game_time_seconds < self._last_game_time_seconds - NEW_GAME_SLACK_SECONDS:
            self._holding_since_seconds = None
        self._last_game_time_seconds = game_time_seconds
        active_player = snapshot.active_player
        you = next(
            (player for player in snapshot.players if snapshot.is_active_player(player)), None
        )
        is_holding = (
            active_player is not None
            and you is not None
            and not you.is_dead
            and active_player.current_gold >= self.rules.holding_gold_threshold
        )
        if not is_holding:
            self._holding_since_seconds = None
            return None
        if self._holding_since_seconds is None:
            self._holding_since_seconds = game_time_seconds
        return game_time_seconds - self._holding_since_seconds


def you_panel(
    snapshot: GameSnapshot,
    *,
    holding_gold_seconds: float | None,
    item_catalog: ItemCatalog | None,
    patch_stats: PatchStats | None,
    cards: Sequence[PlayerCard] = (),
    rules: YouRules = YOU_RULES,
) -> YouPanel | None:
    """Return the facts about your game.

    Args:
        snapshot: The game's state.
        holding_gold_seconds: How long you have held your gold (`YouTracker`).
        item_catalog: The patch's items, for what the enemies' are worth; None while unknown.
        patch_stats: The patch's stats, for a champion too new to have an average; None while
            unknown.
        cards: Every player's card, for your lane opponent.
        rules: The thresholds.

    Returns:
        The panel; None when spectating.
    """
    active_player = snapshot.active_player
    you = next((player for player in snapshot.players if snapshot.is_active_player(player)), None)
    if active_player is None or you is None:
        return None
    game_time_seconds = snapshot.game_data.game_time_seconds
    return YouPanel(
        enemy_physical_share=physical_share_of_the_enemy(snapshot, item_catalog, patch_stats),
        unspent_gold=round(active_player.current_gold),
        holding_gold_seconds=holding_gold_seconds,
        creep_score_per_minute=(
            you.scores.creep_score / (game_time_seconds / SECONDS_PER_MINUTE)
            if game_time_seconds >= rules.creep_pace_from_seconds
            else None
        ),
        lane_opponent=(
            lane_opponent(cards) if game_time_seconds < rules.lane_opponent_until_seconds else None
        ),
    )
