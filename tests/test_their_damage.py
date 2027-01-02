import dataclasses
import runpy
from collections.abc import Collection
from pathlib import Path
from typing import Final

import pytest

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import DEFAULT_PLAYERS, all_game_data
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.their_damage import (
    physical_share_of_the_enemy,
    usual_damage_of_champions,
)
from leagueasymode.patch_data import ItemCatalog
from leagueasymode.player_intel import ARAM_MAYHEM_QUEUE_IDS

MAGES: Final = ("Ahri", "Lux", "Brand", "Veigar", "Zyra")
FIGHTERS: Final = ("Darius", "Garen", "Zed", "Jinx", "Caitlyn")
BIG_ITEM: Final = (3089, "Rabadon's Deathcap", 1000)
CATALOG: Final = ItemCatalog.from_client_items(
    [{"id": BIG_ITEM[0], "name": BIG_ITEM[1], "priceTotal": 3500}]
)


def snapshot_against(
    champion_names: tuple[str, ...], *, with_big_item: Collection[str] = (), map_number: int = 12
) -> GameSnapshot:
    enemies = tuple(
        dataclasses.replace(
            seed,
            champion_name=champion_name,
            items=(BIG_ITEM,) if champion_name in with_big_item else (),
        )
        for seed, champion_name in zip(DEFAULT_PLAYERS[5:], champion_names, strict=True)
    )
    return GameSnapshot.model_validate(
        all_game_data(900.0, players=(*DEFAULT_PLAYERS[:5], *enemies), map_number=map_number)
    )


@pytest.mark.parametrize("map_number", [11, 12])
def test_five_mages_deal_magic_damage_and_five_fighters_physical(map_number: int) -> None:
    # Worked out from attack damage, as until 2027-01, mages who also attack read as physical.
    against_mages = physical_share_of_the_enemy(
        snapshot_against(MAGES, map_number=map_number), None, None
    )
    against_fighters = physical_share_of_the_enemy(
        snapshot_against(FIGHTERS, map_number=map_number), None, None
    )
    assert against_mages is not None
    assert against_mages < 0.1
    assert against_fighters is not None
    assert against_fighters > 0.85


def test_the_share_is_the_champions_usual_damage_added_up() -> None:
    usual_damage = usual_damage_of_champions("howling_abyss")
    mixed_team = ("Ahri", "Lux", "Zed", "Jinx", "Garen")
    damages = [usual_damage[name.casefold()] for name in mixed_team]
    physical = sum(damage.physical for damage in damages)
    magic = sum(damage.magic for damage in damages)
    assert physical_share_of_the_enemy(
        snapshot_against(mixed_team), CATALOG, None
    ) == pytest.approx(physical / (physical + magic))


def test_an_enemy_with_more_in_items_counts_for_more() -> None:
    def share_with_the_item_on(*champion_names: str) -> float:
        share = physical_share_of_the_enemy(
            snapshot_against(("Ahri", "Lux", "Zed", "Jinx", "Garen"), with_big_item=champion_names),
            CATALOG,
            None,
        )
        assert share is not None
        return share

    even_share = share_with_the_item_on()
    assert share_with_the_item_on("Ahri") < even_share < share_with_the_item_on("Zed")
    # Five with the same are five without.
    assert share_with_the_item_on("Ahri", "Lux", "Zed", "Jinx", "Garen") == pytest.approx(
        even_share
    )


def test_without_the_patchs_prices_the_scoreboards_count() -> None:
    fed_mage = snapshot_against(("Ahri", "Lux", "Zed", "Jinx", "Garen"), with_big_item=("Ahri",))
    at_the_patchs_price = physical_share_of_the_enemy(fed_mage, CATALOG, None)
    at_the_scoreboards_price = physical_share_of_the_enemy(fed_mage, None, None)
    nobody_fed = physical_share_of_the_enemy(
        snapshot_against(("Ahri", "Lux", "Zed", "Jinx", "Garen")), None, None
    )
    assert at_the_patchs_price is not None
    assert at_the_scoreboards_price is not None
    assert nobody_fed is not None
    # 3,500 by the patch and 1,000, the cost of combining its parts, by the scoreboard.
    assert at_the_patchs_price < at_the_scoreboards_price < nobody_fed


def test_a_champion_too_new_for_an_average_counts_by_riots_ratings() -> None:
    patch_stats = fixture_patch_stats()
    newest = patch_stats.champions_by_key["ahri"].model_copy(
        update={"name": "Newcomer", "champion_id": "Newcomer"}
    )
    patch_stats.champions_by_key["newcomer"] = newest
    against_newcomers = snapshot_against(("Newcomer",) * 5)
    # Riot rates this one 3 for attack and 8 for magic.
    assert physical_share_of_the_enemy(against_newcomers, None, patch_stats) == pytest.approx(
        3 / 11
    )
    # With nothing known of it, no share is better than one that leaves it out.
    assert physical_share_of_the_enemy(against_newcomers, None, None) is None
    assert (
        physical_share_of_the_enemy(
            snapshot_against(("Ahri", "Lux", "Zed", "Jinx", "Newcomer")), None, None
        )
        is None
    )


def test_every_champion_is_known_on_both_maps_by_the_games_own_name() -> None:
    abyss, rift = (usual_damage_of_champions(name) for name in ("howling_abyss", "summoners_rift"))
    assert set(abyss) == set(rift)
    assert len(abyss) >= 170
    # The game's name for Wukong, and one whose capitals differ between the game's files.
    assert {"monkeyking", "fiddlesticks"} <= set(abyss)
    assert all(damage.physical + damage.magic > 0 for damage in (*abyss.values(), *rift.values()))


def test_a_champion_known_from_howling_abyss_alone_counts_at_the_rifts_size() -> None:
    # A review, 2027-01-02: 42 champions with too few Rift games stood in the Rift's table with
    # what they deal in ARAM: Mayhem, three times as much, so a Ryze counted as three.
    script = runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "scripts" / "make_champion_damage.py")
    )
    line = script["DamageLine"]
    rift_queue, mayhem_queue = 420, min(ARAM_MAYHEM_QUEUE_IDS)
    lines = [
        *[line(1, rift_queue, 100.0, 300.0), line(1, mayhem_queue, 300.0, 900.0)] * 3,
        *[line(2, mayhem_queue, 200.0, 1000.0)] * 3,
    ]
    usual_damage = script["usual_damage"](lines, {1: "Lux", 2: "Ryze"})
    damage_of = {
        (damage_map, alias): (damage.physical, damage.magic)
        for damage_map, damage_by_alias in usual_damage.items()
        for alias, damage in damage_by_alias.items()
    }
    assert damage_of["summoners_rift", "Lux"] == (100.0, 300.0)
    assert damage_of["howling_abyss", "Ryze"] == (200.0, 1000.0)
    # A third of it, as Lux deals there; five sixths of it still magic.
    assert damage_of["summoners_rift", "Ryze"] == pytest.approx((200.0 / 3, 1000.0 / 3))


def test_everyone_deals_less_in_a_minute_on_the_rift() -> None:
    # Nobody fights all game there. One who does not was averaged over another map's games.
    abyss, rift = (usual_damage_of_champions(name) for name in ("howling_abyss", "summoners_rift"))
    assert [
        alias
        for alias, damage in rift.items()
        if damage.physical + damage.magic >= abyss[alias].physical + abyss[alias].magic
    ] == []


def test_nobody_to_fight_has_no_share() -> None:
    alone = GameSnapshot.model_validate(all_game_data(60.0, players=DEFAULT_PLAYERS[:5]))
    assert physical_share_of_the_enemy(alone, None, None) is None
