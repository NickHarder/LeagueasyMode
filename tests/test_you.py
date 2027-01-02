import dataclasses

import pytest

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import CHAMPION_IDS, DEFAULT_PLAYERS, all_game_data
from leagueasymode.engine import compute_overlay_state
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.you import YouTracker
from leagueasymode.overlay_state import LaneOpponent
from leagueasymode.player_intel import EarlyGame, GamePlayerRecord, PlayerRecord


def snapshot_at(
    game_time_seconds: float, current_gold: float, *, is_dead: bool = False
) -> GameSnapshot:
    players = tuple(
        dataclasses.replace(seed, is_dead=is_dead, respawn_timer_seconds=10.0)
        if seed.champion_name == "Ahri"
        else seed
        for seed in DEFAULT_PLAYERS
    )
    return GameSnapshot.model_validate(
        all_game_data(game_time_seconds, players=players, current_gold=current_gold)
    )


def test_holding_gold_counts_from_when_it_passed_the_threshold() -> None:
    tracker = YouTracker()
    assert tracker.update(snapshot_at(590.0, 900.0)) is None
    assert tracker.update(snapshot_at(600.0, 1500.0)) == 0.0
    assert tracker.update(snapshot_at(700.0, 1600.0)) == 100.0
    # Spending ends it; a death does not start it.
    assert tracker.update(snapshot_at(710.0, 200.0)) is None
    assert tracker.update(snapshot_at(720.0, 1500.0, is_dead=True)) is None
    assert tracker.update(snapshot_at(730.0, 1500.0)) == 0.0


def test_a_new_game_starts_the_holding_over() -> None:
    tracker = YouTracker()
    tracker.update(snapshot_at(600.0, 1500.0))
    tracker.update(snapshot_at(700.0, 1500.0))
    assert tracker.update(snapshot_at(30.0, 1500.0)) == 0.0


def test_the_overlay_shows_your_panel() -> None:
    players = tuple(
        dataclasses.replace(seed, creep_score=90) if seed.champion_name == "Ahri" else seed
        for seed in DEFAULT_PLAYERS
    )
    state = compute_overlay_state(
        all_game_data(600.0, players=players, current_gold=1500.0),
        patch_stats=fixture_patch_stats(),
        you_tracker=YouTracker(),
    )
    assert state.you is not None
    assert state.you.creep_score_per_minute == pytest.approx(9.0)
    assert (state.you.unspent_gold, state.you.holding_gold_seconds) == (1500, 0.0)
    assert state.you.enemy_physical_share is not None
    assert 0.0 <= state.you.enemy_physical_share <= 1.0
    assert compute_overlay_state(all_game_data(600.0)).you is None


def zed_with_early_games() -> dict[tuple[str, str], GamePlayerRecord]:
    # Two games in mid, the position Zed is in, and one in top that is not counted.
    record = PlayerRecord(
        ranked=None,
        recent_games=(),
        early_games=(
            EarlyGame(position="MIDDLE", creep_score=80, gold=3600),
            EarlyGame(position="MIDDLE", creep_score=76, gold=3400),
            EarlyGame(position="TOP", creep_score=120, gold=5000),
        ),
    )
    return {("CHAOS", "zed"): GamePlayerRecord(champion_id=CHAMPION_IDS["Zed"], record=record)}


def test_before_ten_minutes_the_panel_has_your_lane_opponents_usual_numbers() -> None:
    def lane_opponent_at(game_time_seconds: float) -> LaneOpponent | None:
        state = compute_overlay_state(
            all_game_data(game_time_seconds),
            player_records=zed_with_early_games(),
            you_tracker=YouTracker(),
        )
        assert state.you is not None
        return state.you.lane_opponent

    # Your Ahri is in mid against Zed.
    assert lane_opponent_at(300.0) == LaneOpponent(
        champion_name="Zed", ten_minute_creep_score=78.0, ten_minute_gold=3500.0, ten_minute_games=2
    )
    # From 10:00 the numbers are past.
    assert lane_opponent_at(600.0) is None


def test_without_their_early_games_or_a_sure_role_there_is_no_lane_opponent() -> None:
    state = compute_overlay_state(all_game_data(300.0), you_tracker=YouTracker())
    assert state.you is not None
    assert state.you.lane_opponent is None
    # In a queue that names no positions, two minutes in, the roles are guesses from the spells.
    players = tuple(dataclasses.replace(seed, position="") for seed in DEFAULT_PLAYERS)
    unsure_state = compute_overlay_state(
        all_game_data(120.0, players=players),
        player_records=zed_with_early_games(),
        you_tracker=YouTracker(),
    )
    assert unsure_state.you is not None
    assert unsure_state.you.lane_opponent is None
