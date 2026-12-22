import dataclasses
from typing import Final

import pytest

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import DEFAULT_PLAYERS, PlayerSeed, all_game_data
from leagueasymode.engine import compute_overlay_state
from leagueasymode.game_state import GameSnapshot, SummonerSpell
from leagueasymode.inference.cooldowns import (
    enemies_in_strip_order,
    has_learned_ultimate,
    marked_cooldown,
    running_cooldowns,
    ultimate_rank,
)

ZED: Final = DEFAULT_PLAYERS[7]
BLACK_CLEAVER: Final = (3071, "Black Cleaver", 3000)
IONIAN_BOOTS: Final = (3158, "Ionian Boots of Lucidity", 900)
MIDDLE_SLOT: Final = 3


def snapshot_with(zed: PlayerSeed, game_time_seconds: float = 600.0) -> GameSnapshot:
    players = tuple(zed if seed is ZED else seed for seed in DEFAULT_PLAYERS)
    return GameSnapshot.model_validate(all_game_data(game_time_seconds, players=players))


def test_a_summoner_spell_is_known_by_its_raw_name() -> None:
    flash = SummonerSpell.model_validate(
        {
            "displayName": "Destello",
            "rawDisplayName": "GeneratedTip_SummonerSpell_SummonerFlash_DisplayName",
        }
    )
    assert flash.spell_id() == "SummonerFlash"
    assert SummonerSpell.model_validate({"displayName": "Flash"}).spell_id() == ""


def test_enemies_are_numbered_in_role_order() -> None:
    enemies = enemies_in_strip_order(snapshot_with(ZED))
    assert [enemy.champion_name for enemy in enemies] == ["Darius", "Vi", "Zed", "Caitlyn", "Lux"]


def test_a_marked_flash_is_back_after_its_cooldown() -> None:
    timer = marked_cooldown(snapshot_with(ZED), MIDDLE_SLOT, "flash", fixture_patch_stats())
    assert timer is not None
    assert (timer.champion_name, timer.label, timer.spell_name) == ("Zed", "F", "Flash")
    assert timer.marked_at_game_time_seconds == 600.0
    assert timer.ready_at_game_time_seconds == pytest.approx(900.0)


def test_the_other_summoner_spell_is_the_one_that_is_not_flash() -> None:
    timer = marked_cooldown(snapshot_with(ZED), MIDDLE_SLOT, "summoner", fixture_patch_stats())
    assert timer is not None
    assert (timer.label, timer.spell_name) == ("IGN", "Ignite")
    assert timer.ready_at_game_time_seconds == pytest.approx(780.0)


def test_an_upgraded_teleport_or_smite_can_be_marked_by_its_base_spells_cooldown() -> None:
    # The patch's files in the repository know "SummonerTeleport" and "SummonerSmite" only; the
    # game renames both in play (recorded: "S12_SummonerTeleportUpgrade" from 8:02,
    # "S5_SummonerSmitePlayerGanker" from 4:29, "SummonerSmiteAvatarOffensive" from 9:06).
    patch_stats = fixture_patch_stats()
    for upgraded_spell_id, base_spell_id, label in (
        ("S12_SummonerTeleportUpgrade", "SummonerTeleport", "TP"),
        ("S5_SummonerSmitePlayerGanker", "SummonerSmite", "SMT"),
        ("SummonerSmiteAvatarOffensive", "SummonerSmite", "SMT"),
    ):
        upgraded_zed = dataclasses.replace(ZED, summoner_spells=("Flash", upgraded_spell_id))
        timer = marked_cooldown(snapshot_with(upgraded_zed), MIDDLE_SLOT, "summoner", patch_stats)
        base_cooldown_seconds = patch_stats.summoner_spell_cooldown(base_spell_id)
        assert timer is not None
        assert base_cooldown_seconds is not None
        assert timer.label == label
        assert timer.ready_at_game_time_seconds == pytest.approx(600.0 + base_cooldown_seconds)


def test_the_ultimates_cooldown_goes_by_its_rank_from_the_level() -> None:
    patch_stats = fixture_patch_stats()
    for level, cooldown_seconds in ((6, 120.0), (11, 100.0), (16, 80.0), (3, 120.0)):
        zed = dataclasses.replace(ZED, level=level)
        timer = marked_cooldown(snapshot_with(zed), MIDDLE_SLOT, "ultimate", patch_stats)
        assert timer is not None
        assert timer.label == "R"
        assert timer.ready_at_game_time_seconds == pytest.approx(600.0 + cooldown_seconds), level


def test_haste_from_items_shortens_the_cooldown() -> None:
    zed = dataclasses.replace(ZED, level=6, items=(BLACK_CLEAVER, IONIAN_BOOTS))
    patch_stats = fixture_patch_stats()
    ultimate = marked_cooldown(snapshot_with(zed), MIDDLE_SLOT, "ultimate", patch_stats)
    flash = marked_cooldown(snapshot_with(zed), MIDDLE_SLOT, "flash", patch_stats)
    assert ultimate is not None
    assert flash is not None
    # 35 ability haste from the two items; 10 summoner spell haste from the boots.
    assert ultimate.ready_at_game_time_seconds == pytest.approx(600.0 + 120.0 * 100 / 135)
    assert flash.ready_at_game_time_seconds == pytest.approx(600.0 + 300.0 * 100 / 110)


def test_in_aram_the_maps_own_haste_brings_a_summoner_spell_back_sooner() -> None:
    # In 37 of the owner's games of ARAM: Mayhem 104 of 354 spells were cast more often than the
    # patch's cooldown allows; by the 70 haste the map gives everyone, one was. Those are the spells
    # but the snowball (`test_snowballs.py`), cast at least twice, of players without haste boots,
    # Cosmic Insight or an augment in the spell's place.
    players = tuple(
        dataclasses.replace(ZED, items=(IONIAN_BOOTS,)) if seed is ZED else seed
        for seed in DEFAULT_PLAYERS
    )
    in_aram = GameSnapshot.model_validate(
        all_game_data(600.0, players=players, map_number=12, game_mode="KIWI")
    )
    slot = [enemy.champion_name for enemy in enemies_in_strip_order(in_aram)].index("Zed") + 1
    flash = marked_cooldown(in_aram, slot, "flash", fixture_patch_stats())
    ultimate = marked_cooldown(in_aram, slot, "ultimate", fixture_patch_stats())
    assert flash is not None
    assert ultimate is not None
    assert flash.ready_at_game_time_seconds == pytest.approx(600.0 + 300.0 * 100 / (100 + 70 + 10))
    # It is no haste of an ultimate's: the boots' 15 alone shortens that one.
    on_the_rift = marked_cooldown(
        snapshot_with(dataclasses.replace(ZED, items=(IONIAN_BOOTS,))),
        MIDDLE_SLOT,
        "ultimate",
        fixture_patch_stats(),
    )
    assert on_the_rift is not None
    assert ultimate.ready_at_game_time_seconds == on_the_rift.ready_at_game_time_seconds


def test_a_player_without_flash_has_their_first_spell_marked_as_flash() -> None:
    zed = dataclasses.replace(ZED, summoner_spells=("Ghost", "Ignite"))
    timer = marked_cooldown(snapshot_with(zed), MIDDLE_SLOT, "flash", fixture_patch_stats())
    assert timer is not None
    assert timer.spell_name == "Ghost"


def test_an_empty_slot_or_unknown_patch_gives_no_timer() -> None:
    assert marked_cooldown(snapshot_with(ZED), 6, "flash", fixture_patch_stats()) is None
    assert marked_cooldown(snapshot_with(ZED), 0, "flash", fixture_patch_stats()) is None
    assert marked_cooldown(snapshot_with(ZED), MIDDLE_SLOT, "flash", None) is None


def test_a_timer_is_shown_until_its_spell_is_back() -> None:
    timer = marked_cooldown(snapshot_with(ZED), MIDDLE_SLOT, "summoner", fixture_patch_stats())
    assert timer is not None
    assert running_cooldowns([timer], 779.0) == [timer]
    assert running_cooldowns([timer], 780.0) == []


def test_an_ultimates_rank_goes_by_the_level_and_how_many_ranks_it_has() -> None:
    # Three ranks, as most champions' ultimates: none before 6, then 1, 2 and 3.
    assert [ultimate_rank(level, 3) for level in (1, 5, 6, 10, 11, 15, 16, 18)] == [
        0,
        0,
        1,
        1,
        2,
        2,
        3,
        3,
    ]
    # Four ranks, as Karma's, Jayce's, Elise's and Nidalee's: learned at 1, then 6, 11 and 16.
    assert [ultimate_rank(level, 4) for level in (1, 6, 11, 16)] == [1, 2, 3, 4]
    # Any other count, as an ultimate ranked like a basic ability: not known, so not shown.
    assert ultimate_rank(9, 5) is None


def test_each_enemys_card_shows_their_ultimates_rank() -> None:
    zed = dataclasses.replace(ZED, level=11)
    players = tuple(zed if seed is ZED else seed for seed in DEFAULT_PLAYERS)
    cards = compute_overlay_state(
        all_game_data(600.0, players=players), patch_stats=fixture_patch_stats()
    ).players
    zed_card = next(card for card in cards if card.champion_name == "Zed")
    assert zed_card.ultimate_rank == 2
    # Without the patch's files, how many ranks the ultimate has is not known.
    assert (
        compute_overlay_state(all_game_data(600.0, players=players)).players[7].ultimate_rank
        is None
    )


@pytest.mark.parametrize(
    ("raw_champion_name", "first_level_with_an_ultimate"),
    [
        ("game_character_displayname_Zed", 6),
        ("Character_Seraphine_Name", 6),
        # A form named apart from its champion: Gnar's ultimate is learned as any other.
        ("game_character_displayname_GnarBig", 6),
        ("game_character_displayname_Elise", 1),
        ("game_character_displayname_Jayce", 1),
        ("game_character_displayname_Karma", 1),
        ("game_character_displayname_Nidalee", 1),
        # Four basic abilities and no ultimate, at any level.
        ("game_character_displayname_Udyr", None),
    ],
)
def test_an_ultimate_is_learned_at_6_but_by_the_champions_who_start_with_it_or_have_none(
    raw_champion_name: str, first_level_with_an_ultimate: int | None
) -> None:
    levels_with_an_ultimate = [
        level for level in range(1, 19) if has_learned_ultimate(raw_champion_name, level)
    ]
    assert levels_with_an_ultimate == (
        []
        if first_level_with_an_ultimate is None
        else list(range(first_level_with_an_ultimate, 19))
    )


def test_every_card_says_whether_the_ultimate_is_learned_without_the_patchs_files() -> None:
    levels = (5, 6, 11, 1, 18, 6, 5, 3, 18, 7)
    allies = ("Garen", "LeeSin", "Ahri", "Karma", "Udyr")
    enemies = ("Darius", "Vi", "Nidalee", "Udyr", "Lux")
    players = tuple(
        dataclasses.replace(seed, level=level, champion_name=champion_name)
        for seed, level, champion_name in zip(
            DEFAULT_PLAYERS, levels, allies + enemies, strict=True
        )
    )
    cards = compute_overlay_state(all_game_data(600.0, players=players)).players
    learned = {(card.side, card.champion_name): card.has_learned_ultimate for card in cards}
    assert learned == {
        ("ally", "Garen"): False,
        ("ally", "LeeSin"): True,
        ("ally", "Ahri"): True,
        ("ally", "Karma"): True,
        ("ally", "Udyr"): False,
        ("enemy", "Darius"): True,
        ("enemy", "Vi"): False,
        ("enemy", "Nidalee"): True,
        ("enemy", "Udyr"): False,
        ("enemy", "Lux"): True,
    }
