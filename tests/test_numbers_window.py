import dataclasses

from game_payloads import DEFAULT_PLAYERS, all_game_data
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.players import enemies_staying_down, numbers_window, player_cards

# DEFAULT_PLAYERS: 0-4 are the player's team (ORDER), 5-9 the enemy (CHAOS).


def snapshot_with_dead(
    game_time_seconds: float, respawn_seconds_by_index: dict[int, float]
) -> GameSnapshot:
    players = tuple(
        dataclasses.replace(
            seed, is_dead=True, respawn_timer_seconds=respawn_seconds_by_index[index]
        )
        if index in respawn_seconds_by_index
        else seed
        for index, seed in enumerate(DEFAULT_PLAYERS)
    )
    return GameSnapshot.model_validate(all_game_data(game_time_seconds, [], players=players))


def test_nobody_dead_is_no_window() -> None:
    assert numbers_window(snapshot_with_dead(900.0, {})) is None


def test_two_enemies_down_last_until_the_later_respawn() -> None:
    window = numbers_window(snapshot_with_dead(900.0, {6: 10.0, 8: 25.0}))
    assert window is not None
    assert (window.ally_dead_count, window.enemy_dead_count) == (0, 2)
    assert window.ends_at_game_time_seconds == 925.0


def test_the_window_closes_when_the_counts_even_out() -> None:
    window = numbers_window(snapshot_with_dead(900.0, {6: 10.0, 8: 25.0, 2: 15.0}))
    assert window is not None
    assert (window.ally_dead_count, window.enemy_dead_count) == (1, 2)
    assert window.ends_at_game_time_seconds == 910.0


def test_the_window_says_when_each_dead_enemy_is_back() -> None:
    window = numbers_window(snapshot_with_dead(900.0, {8: 25.0, 6: 10.0, 7: 14.0, 2: 30.0}))
    assert window is not None
    assert window.enemies_back_at_game_time_seconds == [910.0, 914.0, 925.0]


def test_the_time_said_is_one_that_many_enemies_stay_down_for() -> None:
    # A recorded ARAM: Mayhem fight at 6:31: "4 enemies down for 0:14", with one of them back in
    # half a second and another in two.
    window = numbers_window(snapshot_with_dead(391.0, {5: 0.5, 6: 2.25, 7: 6.5, 8: 13.75}))
    assert window is not None
    assert enemies_staying_down(window, 391.0, least_seconds=0.0) == (4, 0.5)
    assert enemies_staying_down(window, 391.0, least_seconds=5.0) == (2, 6.5)
    assert enemies_staying_down(window, 391.0, least_seconds=10.0) == (1, 13.75)
    assert enemies_staying_down(window, 391.0, least_seconds=20.0) is None


def test_as_many_enemies_as_allies_down_is_no_advantage_to_name() -> None:
    window = numbers_window(snapshot_with_dead(900.0, {6: 2.0, 8: 25.0, 9: 26.0, 1: 30.0, 2: 31.0}))
    assert window is not None
    assert enemies_staying_down(window, 900.0, least_seconds=5.0) is None


def test_an_even_count_is_no_window() -> None:
    assert numbers_window(snapshot_with_dead(900.0, {6: 10.0, 1: 30.0})) is None


def test_more_of_your_team_down_is_no_window() -> None:
    assert numbers_window(snapshot_with_dead(900.0, {1: 10.0, 2: 12.0, 7: 5.0})) is None


def test_each_player_card_says_side_level_and_respawn() -> None:
    leveled_players = tuple(
        dataclasses.replace(seed, level=index + 3) for index, seed in enumerate(DEFAULT_PLAYERS)
    )
    dead_mid = tuple(
        dataclasses.replace(seed, is_dead=True, respawn_timer_seconds=12.5)
        if seed.champion_name == "Zed"
        else seed
        for seed in leveled_players
    )
    snapshot = GameSnapshot.model_validate(all_game_data(600.0, [], players=dead_mid))
    cards = player_cards(snapshot)
    zed = next(card for card in cards if card.champion_name == "Zed")
    garen = next(card for card in cards if card.champion_name == "Garen")
    assert (zed.side, zed.position, zed.level, zed.is_dead, zed.respawns_at_game_time_seconds) == (
        "enemy",
        "MIDDLE",
        10,
        True,
        612.5,
    )
    assert (garen.side, garen.is_dead, garen.respawns_at_game_time_seconds) == ("ally", False, None)
    assert [card.side for card in cards] == ["ally"] * 5 + ["enemy"] * 5


def test_a_killed_player_who_still_acts_is_not_yet_in_the_window() -> None:
    # Karthus acts on for seven seconds after he is killed, and League calls him alive: the Rift's
    # numbers wait until he is down, while his card already says when he is back.
    players = [
        dataclasses.replace(player, respawn_timer_seconds=30.0) if index == 6 else player
        for index, player in enumerate(DEFAULT_PLAYERS)
    ]
    snapshot = GameSnapshot.model_validate(all_game_data(900.0, [], players=tuple(players)))
    assert numbers_window(snapshot) is None
    cards = player_cards(snapshot)
    assert [card.respawns_at_game_time_seconds for card in cards if not card.is_dead] == [
        *([None] * 6),
        930.0,
        *([None] * 3),
    ]
