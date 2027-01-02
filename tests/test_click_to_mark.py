"""Click to mark: each enemy's card carries what a click needs to mark the same enemy and spell."""

import dataclasses

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import DEFAULT_PLAYERS, all_game_data
from leagueasymode.engine import compute_overlay_state
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.cooldowns import enemies_in_strip_order, marked_cooldown
from leagueasymode.overlay_state import OverlayPreferences


def test_each_enemy_card_has_its_place_in_role_order_as_the_marks_count_it() -> None:
    payload = all_game_data(600.0)
    state = compute_overlay_state(payload)
    slots_by_champion = {
        card.champion_name: card.enemy_slot for card in state.players if card.side == "enemy"
    }
    in_role_order = enemies_in_strip_order(GameSnapshot.model_validate(payload))
    # The keyboard's ⌃⌥1 to 5 and a click name the same enemy.
    assert slots_by_champion == {
        enemy.champion_name: slot for slot, enemy in enumerate(in_role_order, start=1)
    }
    assert all(card.enemy_slot is None for card in state.players if card.side == "ally")


def test_off_the_rift_a_mark_counts_the_enemies_as_the_strip_lists_them() -> None:
    # ARAM has no roles: the strip lists the enemies as the game does. Counted in the order of
    # guessed roles, four marks in five named another enemy than the row in that place, in the
    # owner's 38 recorded games of ARAM: Mayhem.
    enemies_backwards = [
        dataclasses.replace(seed, position="") for seed in reversed(DEFAULT_PLAYERS[5:])
    ]
    payload = all_game_data(
        600.0,
        players=(*DEFAULT_PLAYERS[:5], *enemies_backwards),
        map_number=12,
        game_mode="KIWI",
    )
    enemy_cards = [card for card in compute_overlay_state(payload).players if card.side == "enemy"]
    assert [card.champion_name for card in enemy_cards] == ["Lux", "Caitlyn", "Zed", "Vi", "Darius"]
    assert [card.enemy_slot for card in enemy_cards] == [1, 2, 3, 4, 5]
    snapshot = GameSnapshot.model_validate(payload)
    timers = [marked_cooldown(snapshot, slot, "flash", fixture_patch_stats()) for slot in (1, 5)]
    assert [timer.champion_name for timer in timers if timer is not None] == ["Lux", "Darius"]


def test_each_enemy_card_names_the_spells_its_buttons_mark() -> None:
    # Flash second: the "Flash" button is still their Flash, the other button the other spell.
    lux = dataclasses.replace(DEFAULT_PLAYERS[9], summoner_spells=("Exhaust", "Flash"))
    players = (*DEFAULT_PLAYERS[:9], lux)
    state = compute_overlay_state(all_game_data(600.0, players=players))
    lux_card = next(card for card in state.players if card.champion_name == "Lux")
    assert [spell.name for spell in lux_card.marked_spells] == ["Flash", "Exhaust"]
    ally_card = next(card for card in state.players if card.side == "ally")
    assert ally_card.marked_spells == []


def test_clicking_to_mark_is_off_until_the_player_turns_it_on() -> None:
    assert OverlayPreferences().click_to_mark is False
