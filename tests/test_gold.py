import dataclasses
from itertools import pairwise
from typing import Final, TypedDict

import pytest
from pydantic import JsonValue

from game_payloads import (
    DEFAULT_PLAYERS,
    PlayerSeed,
    all_game_data,
    baron_kill_event,
    champion_kill_event,
    dragon_kill_event,
    game_start_event,
    inhibitor_killed_event,
    raw_summoner_spell_name,
    turret_killed_event,
)
from leagueasymode.engine import compute_overlay_state
from leagueasymode.game_state import GameSnapshot, SummonerSpell
from leagueasymode.inference.gold import (
    GOLD_RULES,
    FeedGold,
    GoldRules,
    GoldTracker,
    PlayerKey,
    base_bounty_gold,
    chance_of_affording,
    creep_kind_of,
    feed_gold,
    passive_gold,
    team_gold,
)
from leagueasymode.overlay_state import GoldEstimate, PlayerCard
from leagueasymode.patch_data import CatalogItem, ItemCatalog

LONG_SWORD: Final = (1036, "Long Sword", 350)
BF_SWORD: Final = (1038, "B. F. Sword", 1300)
INFINITY_EDGE: Final = (3031, "Infinity Edge", 3400)
DORANS_BLADE: Final = (1055, "Doran's Blade", 450)
HEALTH_POTION: Final = (2003, "Health Potion", 50)
JUNGLE_PET: Final = (1101, "Scorchclaw Pup", 450)
GIVEN_BOOTS: Final = (2422, "Slightly Magical Footwear", 300)
BERSERKERS_GREAVES: Final = (3006, "Berserker's Greaves", 1100)
GIVEN_BISCUIT: Final = (2010, "Total Biscuit of Everlasting Will", 50)
WORLD_ATLAS: Final = (3865, "World Atlas", 400)
RUNIC_COMPASS: Final = (3866, "Runic Compass", 0)
CATALOG: Final = ItemCatalog(
    [
        CatalogItem.model_validate(item)
        for item in list[dict[str, JsonValue]](
            [
                {"id": 1036, "name": "Long Sword", "priceTotal": 350, "to": [3031]},
                {"id": 1038, "name": "B. F. Sword", "priceTotal": 1300, "to": [3031]},
                {"id": 1018, "name": "Cloak of Agility", "priceTotal": 600, "to": [3031]},
                {"id": 3031, "name": "Infinity Edge", "priceTotal": 3400, "from": [1038, 1018]},
                {
                    "id": 1055,
                    "name": "Doran's Blade",
                    "priceTotal": 450,
                    "categories": ["Damage", "Lane"],
                },
                {
                    "id": 1101,
                    "name": "Scorchclaw Pup",
                    "priceTotal": 450,
                    "categories": ["Jungle"],
                },
                {
                    "id": 2422,
                    "name": "Slightly Magical Footwear",
                    "priceTotal": 300,
                    "to": [3006],
                    "categories": ["Boots"],
                    "inStore": False,
                },
                {"id": 3006, "name": "Berserker's Greaves", "priceTotal": 1100, "from": [2422]},
                {
                    "id": 2010,
                    "name": "Total Biscuit of Everlasting Will",
                    "priceTotal": 50,
                    "inStore": False,
                },
                {
                    "id": 2003,
                    "name": "Health Potion",
                    "priceTotal": 50,
                    "categories": ["Consumable"],
                },
                {"id": 3865, "name": "World Atlas", "priceTotal": 400, "to": [3866]},
                # The later stages are worth what World Atlas cost, whatever the catalog says.
                {
                    "id": 3866,
                    "name": "Runic Compass",
                    "priceTotal": 0,
                    "from": [3865],
                    "inStore": False,
                },
            ]
        )
    ]
)
GAREN: Final = ("ORDER", "garen")
LEE_SIN: Final = ("ORDER", "leesin")
AHRI: Final = ("ORDER", "ahri")
DARIUS: Final = ("CHAOS", "darius")
VI_JUNGLER: Final = ("CHAOS", "vi")
ZED: Final = ("CHAOS", "zed")
LUX: Final = ("CHAOS", "lux")
CHAOS_TEAM: Final = (DARIUS, VI_JUNGLER, ZED, ("CHAOS", "caitlyn"), LUX)


class SeedChanges(TypedDict, total=False):
    items: tuple[tuple[int, str, int], ...]
    creep_score: int
    summoner_spells: tuple[str, str]


def players_with(**changes_by_champion: SeedChanges) -> tuple[PlayerSeed, ...]:
    return tuple(
        dataclasses.replace(seed, **changes_by_champion.get(seed.champion_name, {}))
        for seed in DEFAULT_PLAYERS
    )


def snapshot_at(
    game_time_seconds: float,
    *,
    players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS,
    events: list[dict[str, JsonValue]] | None = None,
    current_gold: float = 500.0,
) -> GameSnapshot:
    return GameSnapshot.model_validate(
        all_game_data(game_time_seconds, events=events, players=players, current_gold=current_gold)
    )


def gold_of(estimates: dict[PlayerKey, GoldEstimate], key: PlayerKey) -> GoldEstimate:
    return estimates[key]


def test_passive_gold_is_the_same_all_game_from_1_05() -> None:
    # As the player's own exact gold grew in three recorded games of standard Rift, minute 2 as
    # minute 30: the raises at 15:00 and 25:00 that were here are not in any of them.
    assert passive_gold(65.0) == 0.0
    assert passive_gold(165.0) == pytest.approx(204.0)
    assert passive_gold(1865.0) - passive_gold(1765.0) == pytest.approx(204.0)


def test_the_base_bounty_grows_by_level_from_7_to_420_at_18() -> None:
    assert [base_bounty_gold(level) for level in (1, 6, 7, 12, 18)] == [300, 300, 310, 360, 420]


def test_a_kill_pays_the_killer_and_half_of_it_to_the_assisters() -> None:
    first_kill = champion_kill_event(1, 200.0, "Bot Gap", "Headshot", [])
    kill = champion_kill_event(2, 300.0, "Garen Main", "Top Dog", ["Jungle Diff", "Ahri"])
    gold = feed_gold(snapshot_at(310.0, events=[game_start_event(), first_kill, kill]))
    assert gold[GAREN].champion_gold == 300.0
    assert gold[LEE_SIN].champion_gold == 75.0
    assert gold[AHRI].champion_gold == 75.0
    assert DARIUS not in gold


def test_the_first_kill_of_the_game_pays_100_more() -> None:
    kills = [
        champion_kill_event(1, 200.0, "Garen Main", "Top Dog", ["Ahri"]),
        champion_kill_event(2, 260.0, "Bot Gap", "Headshot", []),
    ]
    gold = feed_gold(snapshot_at(310.0, events=[game_start_event(), *kills]))
    assert gold[GAREN].champion_gold == 400.0
    assert gold[AHRI].champion_gold == 150.0
    assert gold[("ORDER", "jinx")].champion_gold == 300.0


def test_a_kill_is_worth_what_it_was_when_it_happened() -> None:
    # A kill at level 6 pays 300; that the victim is 18 by the end does not make it 420.
    kill = champion_kill_event(1, 300.0, "Garen Main", "Top Dog", [])
    at_level = {
        level: tuple(
            dataclasses.replace(seed, level=level) if seed.champion_name == "Darius" else seed
            for seed in DEFAULT_PLAYERS
        )
        for level in (6, 18)
    }
    tracker = GoldTracker()
    events = [game_start_event(), kill]
    tracker.update(snapshot_at(301.0, players=at_level[6], events=events), CATALOG)
    seen_then = tracker.update(snapshot_at(1800.0, players=at_level[18], events=events), CATALOG)
    seen_late = GoldTracker().update(
        snapshot_at(1800.0, players=at_level[18], events=events), CATALOG
    )
    assert seen_late[GAREN].total_gold - seen_then[GAREN].total_gold == 120


def darius_kills(count: int) -> list[dict[str, JsonValue]]:
    victims = ["Garen Main", "Jungle Diff", "Ahri", "Bot Gap", "Warded"]
    return [
        champion_kill_event(index + 1, 100.0 + 10 * index, "Top Dog", victims[index % 5], [])
        for index in range(count)
    ]


def test_a_bounty_pays_as_far_as_the_victims_team_leads() -> None:
    # Darius's 1,000 gold from kills, the first one's 100 among it, is a bounty of a third of it
    # less 100, paid in full once his team leads by 2,000 gold and in the same share below it.
    kills = darius_kills(3)
    shutdown = champion_kill_event(4, 400.0, "Garen Main", "Top Dog", ["Jungle Diff"])
    gold = feed_gold(snapshot_at(510.0, events=[game_start_event(), *kills, shutdown]))
    # His team leads by those 1,000: half of the bounty is paid.
    assert gold[GAREN].champion_gold == pytest.approx(300 + (1000 / 3 - 100) / 2)
    # Assists share half the base, and nothing of the bounty.
    assert gold[LEE_SIN].champion_gold == 150.0


def test_no_bounty_is_paid_for_a_player_whose_team_is_behind() -> None:
    order_kills = [
        champion_kill_event(index + 10, 50.0 + index, "Garen Main", victim, [])
        for index, victim in enumerate(["Headshot", "Light Binder", "Shadow Step", "Gank Plz"])
    ]
    shutdown = champion_kill_event(20, 400.0, "Ahri", "Top Dog", [])
    gold = feed_gold(
        snapshot_at(510.0, events=[game_start_event(), *order_kills, *darius_kills(3), shutdown])
    )
    assert gold[AHRI].champion_gold == 300.0


def test_a_player_who_keeps_dying_is_worth_less() -> None:
    deaths = [
        champion_kill_event(index + 1, 100.0 * (index + 1), "Garen Main", "Top Dog", [])
        for index in range(7)
    ]
    events = [game_start_event(), champion_kill_event(0, 50.0, "Bot Gap", "Headshot", []), *deaths]
    paid = [
        feed_gold(snapshot_at(1000.0, events=events[: count + 2]))[GAREN].champion_gold
        for count in range(1, 8)
    ]
    assert [later - earlier for earlier, later in pairwise([0.0, *paid])] == [
        300.0,
        270.0,
        215.0,
        175.0,
        150.0,
        120.0,
        120.0,
    ]


def test_a_takedown_makes_a_player_worth_the_whole_again() -> None:
    events = [
        game_start_event(),
        champion_kill_event(1, 50.0, "Bot Gap", "Headshot", []),
        champion_kill_event(2, 100.0, "Garen Main", "Top Dog", []),
        champion_kill_event(3, 200.0, "Garen Main", "Top Dog", []),
        champion_kill_event(4, 250.0, "Gank Plz", "Bot Gap", ["Top Dog"]),
        champion_kill_event(5, 300.0, "Ahri", "Top Dog", []),
    ]
    assert feed_gold(snapshot_at(310.0, events=events))[AHRI].champion_gold == 300.0


def test_an_outer_turret_pays_its_takers_its_plates_too_until_they_fall() -> None:
    def top_outer_at(game_time_seconds: float) -> dict[PlayerKey, FeedGold]:
        turret = turret_killed_event(
            1, game_time_seconds, "Turret_TOrder_L2_P3_1_0", "Top Dog", ["Gank Plz"]
        )
        return feed_gold(snapshot_at(1500.0, events=[game_start_event(), turret]))

    early, late = top_outer_at(600.0), top_outer_at(1200.0)
    assert early[DARIUS].objective_gold == 50.0 + 350.0
    assert early[VI_JUNGLER].objective_gold == 50.0 + 350.0
    assert early[ZED].objective_gold == 50.0
    assert GAREN not in early
    assert late[DARIUS].objective_gold == 50.0 + 125.0


def test_a_turret_named_as_the_game_names_it_pays_too() -> None:
    # Order's top outer turret, by the name the feed gave it in the owner's games.
    outer_top = turret_killed_event(
        1, 600.0, "Turret_TOrder_L2_P3_1509986696_0", "Top Dog", ["Gank Plz"]
    )
    gold = feed_gold(snapshot_at(610.0, events=[game_start_event(), outer_top]))
    assert gold[DARIUS].objective_gold == 50.0 + 350.0
    assert gold[ZED].objective_gold == 50.0


def test_inner_turrets_inhibitors_and_baron_pay_their_own_amounts() -> None:
    events = [
        game_start_event(),
        turret_killed_event(1, 1300.0, "Turret_TChaos_L1_P2_1_0", "Ahri"),
        inhibitor_killed_event(2, 1400.0, "Inhib_TChaos_L1_P1_1_0", "Ahri"),
        baron_kill_event(3, 1500.0, "Jungle Diff"),
        dragon_kill_event(4, 2300.0, "Jungle Diff", "Elder"),
    ]
    gold = feed_gold(snapshot_at(2310.0, events=events))
    assert gold[AHRI].objective_gold == 25.0 + 500.0 + 150.0 + 150.0 + 150.0
    assert gold[GAREN].objective_gold == 25.0 + 150.0 + 150.0
    assert DARIUS not in gold


def test_a_dragon_but_the_elder_pays_nobody() -> None:
    dragon = dragon_kill_event(1, 600.0, "Jungle Diff", "Fire")
    assert feed_gold(snapshot_at(610.0, events=[game_start_event(), dragon])) == {}


def test_a_turret_a_minion_takes_alone_pays_only_the_global_gold() -> None:
    turret = turret_killed_event(1, 700.0, "Turret_TOrder_L0_P3_1_0", "Minion_T200L1S04N0007")
    gold = feed_gold(snapshot_at(710.0, events=[game_start_event(), turret]))
    assert [gold[key].objective_gold for key in CHAOS_TEAM] == [50.0] * 5


def test_everyone_starts_with_500_gold_exactly() -> None:
    estimates = GoldTracker().update(
        snapshot_at(20.0, players=players_with(Darius={"items": (DORANS_BLADE,)})), CATALOG
    )
    assert gold_of(estimates, DARIUS) == GoldEstimate(
        source="estimate", total_gold=500, unspent_gold=50, band_gold=0
    )


def test_with_nothing_else_gold_grows_by_passive_gold() -> None:
    darius = GoldTracker().update(snapshot_at(600.0), CATALOG)[DARIUS]
    assert darius.total_gold == round(500 + 535 * 2.04)
    assert darius.unspent_gold == darius.total_gold
    assert 0 < darius.band_gold < 200


def test_the_band_is_as_wide_as_the_recorded_games_measured() -> None:
    # The band held the truth 63% of 35 player-minutes on the owner's three Rift recordings of
    # 2026-10-29, though meant to hold it 4 times in 5; widened by the measured 1.7 it holds 80%.
    assert GOLD_RULES.band_width_scale == pytest.approx(1.7)
    narrow = GoldTracker(rules=GoldRules(band_width_scale=1.0)).update(snapshot_at(600.0), CATALOG)
    wide = GoldTracker(rules=GoldRules(band_width_scale=2.0)).update(snapshot_at(600.0), CATALOG)
    assert wide[DARIUS].band_gold == pytest.approx(2 * narrow[DARIUS].band_gold, abs=1)
    assert wide[DARIUS].total_gold == narrow[DARIUS].total_gold


def test_creeps_pay_by_when_they_died() -> None:
    tracker = GoldTracker()
    tracker.update(snapshot_at(300.0, players=players_with(Zed={"creep_score": 40})), CATALOG)
    zed = tracker.update(
        snapshot_at(1000.0, players=players_with(Zed={"creep_score": 90})), CATALOG
    )[ZED]
    # 40 creeps by 5:00, counted at 2:30's rate; 50 more by 16:40, at 10:50's.
    creep_gold = 40 * 20.0 + 50 * 20.0
    assert zed.total_gold == round(500 + passive_gold(1000.0) + creep_gold)


def test_a_jungler_is_paid_by_the_jungles_rate() -> None:
    vi_gold = GoldTracker().update(
        snapshot_at(600.0, players=players_with(Vi={"creep_score": 50})), CATALOG
    )[VI_JUNGLER]
    assert vi_gold.total_gold == round(500 + passive_gold(600.0) + 50 * 22.7)


# Every summoner spell id the 47 recorded games send (their `rawDisplayName`, augments' spells
# left out), with the base spell each is a variant of. Smite is renamed when the jungle pet
# evolves (first seen 4:29 to 6:01, then again 9:06 to 18:21) and Teleport when it is upgraded
# (8:02 in Swiftplay, 10:02 in Draft Pick).
BASE_SPELL_ID_BY_RECORDED_SPELL_ID: Final = {
    "SummonerBarrier": "SummonerBarrier",
    "SummonerBoost": "SummonerBoost",
    "SummonerDot": "SummonerDot",
    "SummonerExhaust": "SummonerExhaust",
    "SummonerFlash": "SummonerFlash",
    "SummonerHaste": "SummonerHaste",
    "SummonerHeal": "SummonerHeal",
    "SummonerMana": "SummonerMana",
    "SummonerSnowball": "SummonerSnowball",
    "SummonerSmite": "SummonerSmite",
    "S5_SummonerSmitePlayerGanker": "SummonerSmite",
    "SummonerSmiteAvatarOffensive": "SummonerSmite",
    "SummonerSmiteAvatarDefensive": "SummonerSmite",
    "SummonerSmiteAvatarUtility": "SummonerSmite",
    "SummonerTeleport": "SummonerTeleport",
    "S12_SummonerTeleportUpgrade": "SummonerTeleport",
}


def spell_with_id(spell_id: str) -> SummonerSpell:
    return SummonerSpell.model_validate(
        {"displayName": spell_id, "rawDisplayName": raw_summoner_spell_name(spell_id)}
    )


def test_every_recorded_smite_and_teleport_variant_is_its_base_spell() -> None:
    assert {
        spell_id: spell_with_id(spell_id).base_spell_id()
        for spell_id in BASE_SPELL_ID_BY_RECORDED_SPELL_ID
    } == BASE_SPELL_ID_BY_RECORDED_SPELL_ID
    # The id itself is still the game's own, which the patch's files may know.
    assert spell_with_id("S12_SummonerTeleportUpgrade").spell_id() == "S12_SummonerTeleportUpgrade"


@pytest.mark.parametrize(
    "smite_spell_id",
    [
        spell_id
        for spell_id, base_spell_id in BASE_SPELL_ID_BY_RECORDED_SPELL_ID.items()
        if base_spell_id == "SummonerSmite"
    ],
)
def test_a_jungler_stays_a_jungler_when_smite_is_renamed(smite_spell_id: str) -> None:
    tracker = GoldTracker()
    tracker.update(snapshot_at(240.0, players=players_with(Vi={"creep_score": 20})), CATALOG)
    evolved = players_with(Vi={"creep_score": 50, "summoner_spells": ("Flash", smite_spell_id)})
    snapshot = snapshot_at(600.0, players=evolved)
    assert creep_kind_of(snapshot.players[6]) == "jungle"
    vi_gold = tracker.update(snapshot, CATALOG)[VI_JUNGLER]
    assert vi_gold.total_gold == round(500 + passive_gold(600.0) + 50 * 22.7)


def test_nobody_owns_more_than_they_earned() -> None:
    darius = GoldTracker().update(
        snapshot_at(180.0, players=players_with(Darius={"items": (INFINITY_EDGE,)})), CATALOG
    )[DARIUS]
    assert (darius.total_gold, darius.unspent_gold) == (3400, 0)


def test_a_finished_shopping_trip_is_weighed_against_the_model() -> None:
    kills = [
        champion_kill_event(index + 1, 200.0 + index, "Top Dog", victim, [])
        for index, victim in enumerate(["Garen Main", "Ahri", "Bot Gap"])
    ]
    events = [game_start_event(), *kills]
    tracker = GoldTracker()
    before = tracker.update(snapshot_at(479.0, events=events), CATALOG)[DARIUS]
    bought = players_with(Darius={"items": (BF_SWORD,)})
    while_shopping = tracker.update(snapshot_at(480.0, players=bought, events=events), CATALOG)
    after = tracker.update(snapshot_at(486.0, players=bought, events=events), CATALOG)[DARIUS]
    # While the trip lasts, only the floor applies.
    assert while_shopping[DARIUS].band_gold == pytest.approx(before.band_gold, abs=2)
    assert while_shopping[DARIUS].unspent_gold == pytest.approx(before.total_gold - 1300, abs=3)
    # Once it ends, little is left in hand: the estimate moves toward that, and is surer.
    assert after.unspent_gold < while_shopping[DARIUS].unspent_gold - 200
    assert after.band_gold < before.band_gold


def test_the_item_catalogs_arrival_is_not_a_shopping_trip() -> None:
    # The overlay starts mid-game. Darius holds an Infinity Edge, 725 by the scoreboard (its
    # combine cost) and 3,400 by the catalog, which arrives one answer in.
    infinity_edge_at_its_combine_cost = (3031, "Infinity Edge", 725)
    holding = players_with(Darius={"items": (infinity_edge_at_its_combine_cost,)})
    with_the_catalog_late = GoldTracker()
    with_the_catalog_late.update(snapshot_at(990.0, players=holding), None)
    with_the_catalog_late.update(snapshot_at(990.5, players=holding), CATALOG)
    with_the_catalog_all_along = GoldTracker()
    with_the_catalog_all_along.update(snapshot_at(990.0, players=holding), CATALOG)
    with_the_catalog_all_along.update(snapshot_at(990.5, players=holding), CATALOG)
    # Well after a shopping trip would have ended and been weighed.
    later = snapshot_at(1100.0, players=holding)
    late = with_the_catalog_late.update(later, CATALOG)[DARIUS]
    all_along = with_the_catalog_all_along.update(later, CATALOG)[DARIUS]
    # The same but for the half second of passive gold between the two answers the worth is
    # first known at; a shopping trip weighed at the catalog's arrival narrowed the band.
    assert late.total_gold == pytest.approx(all_along.total_gold, abs=2)
    assert late.band_gold == all_along.band_gold


def test_a_small_purchase_is_not_a_shopping_trip() -> None:
    tracker = GoldTracker()
    with_potion = players_with(Darius={"items": (HEALTH_POTION,)})
    tracker.update(snapshot_at(479.0), CATALOG)
    tracker.update(snapshot_at(480.0, players=with_potion), CATALOG)
    darius = tracker.update(snapshot_at(486.0, players=with_potion), CATALOG)[DARIUS]
    assert darius.unspent_gold == round(500 + passive_gold(486.0) - 50)


def test_your_own_gold_is_exact() -> None:
    estimates = GoldTracker().update(
        snapshot_at(
            600.0, players=players_with(Ahri={"items": (LONG_SWORD,)}), current_gold=1234.0
        ),
        CATALOG,
    )
    assert estimates[AHRI] == GoldEstimate(
        source="exact", total_gold=1584, unspent_gold=1234, band_gold=0
    )


def test_a_drunk_potion_stays_spent() -> None:
    tracker = GoldTracker()
    two_potions = players_with(Ahri={"items": (HEALTH_POTION, HEALTH_POTION)})
    one_potion = players_with(Ahri={"items": (HEALTH_POTION,)})
    tracker.update(snapshot_at(100.0, players=two_potions, current_gold=0.0), CATALOG)
    ahri = tracker.update(snapshot_at(101.0, players=one_potion, current_gold=0.0), CATALOG)[AHRI]
    assert ahri.total_gold == 100


def test_a_sale_gives_back_seventy_percent() -> None:
    tracker = GoldTracker()
    with_edge = players_with(Darius={"items": (INFINITY_EDGE,)})
    tracker.update(snapshot_at(180.0, players=with_edge), CATALOG)
    darius = tracker.update(snapshot_at(181.0), CATALOG)[DARIUS]
    assert darius.unspent_gold == pytest.approx(0.7 * 3400, abs=5)


def test_a_starter_item_sold_gives_back_forty_percent() -> None:
    # A recorded Doran's Shield sold for 180 of its 450, where a finished item gave 70%.
    tracker = GoldTracker()
    with_blade = players_with(Darius={"items": (DORANS_BLADE,)})
    before = tracker.update(snapshot_at(60.0, players=with_blade), CATALOG)[DARIUS]
    after = tracker.update(snapshot_at(61.0), CATALOG)[DARIUS]
    assert after.unspent_gold - before.unspent_gold == pytest.approx(0.4 * 450, abs=5)


def test_a_grown_jungle_pet_is_used_up_not_sold() -> None:
    # The pet leaves the inventory when it is fully grown, and gives nothing back.
    tracker = GoldTracker()
    with_pet = players_with(Vi={"items": (JUNGLE_PET, LONG_SWORD)})
    without_pet = players_with(Vi={"items": (LONG_SWORD,)})
    before = tracker.update(snapshot_at(60.0, players=with_pet), CATALOG)[VI_JUNGLER]
    after = tracker.update(snapshot_at(61.0, players=without_pet), CATALOG)[VI_JUNGLER]
    assert after.unspent_gold == pytest.approx(before.unspent_gold, abs=5)


def test_what_a_rune_gives_was_not_paid_for() -> None:
    # Magical Footwear gives its boots: 300 on the scoreboard, and not in any shop.
    tracker = GoldTracker()
    given = players_with(Ahri={"items": (GIVEN_BOOTS,)})
    upgraded = players_with(Ahri={"items": (BERSERKERS_GREAVES,)})
    tracker.update(snapshot_at(700.0, current_gold=1000.0), CATALOG)
    with_boots = tracker.update(snapshot_at(701.0, players=given, current_gold=1002.0), CATALOG)
    with_greaves = tracker.update(snapshot_at(702.0, players=upgraded, current_gold=204.0), CATALOG)
    assert with_boots[AHRI].total_gold == 1002
    # The boots go into the next pair for the 800 they still cost.
    assert with_greaves[AHRI].total_gold == 1004


def test_a_given_biscuit_eaten_leaves_the_gold_as_it_was() -> None:
    tracker = GoldTracker()
    with_biscuit = players_with(Ahri={"items": (GIVEN_BISCUIT,)})
    tracker.update(snapshot_at(200.0, current_gold=300.0), CATALOG)
    tracker.update(snapshot_at(201.0, players=with_biscuit, current_gold=300.0), CATALOG)
    ahri = tracker.update(snapshot_at(202.0, current_gold=300.0), CATALOG)[AHRI]
    assert ahri.total_gold == 300


def test_your_own_gold_spent_on_what_never_shows_stays_earned() -> None:
    # An elixir drunk in the shop never reaches the inventory: 500 gold less, and no item more.
    tracker = GoldTracker()
    tracker.update(snapshot_at(1500.0, current_gold=2000.0), CATALOG)
    ahri = tracker.update(snapshot_at(1500.5, current_gold=1501.0), CATALOG)[AHRI]
    assert (ahri.total_gold, ahri.unspent_gold) == (2000, 1501)
    later = tracker.update(snapshot_at(1520.0, current_gold=1561.0), CATALOG)[AHRI]
    assert (later.total_gold, later.unspent_gold) == (2060, 1561)


def test_the_support_items_quest_pins_its_gold_at_each_stage() -> None:
    with_atlas = players_with(Lux={"items": (WORLD_ATLAS,)})
    with_compass = players_with(Lux={"items": (RUNIC_COMPASS,)})
    upgraded = GoldTracker()
    upgraded.update(snapshot_at(60.0, players=with_atlas), CATALOG)
    upgraded.update(snapshot_at(359.0, players=with_atlas), CATALOG)
    upgraded.update(snapshot_at(360.0, players=with_compass), CATALOG)
    lux_upgraded = upgraded.update(snapshot_at(480.0, players=with_compass), CATALOG)[LUX]
    still_atlas = GoldTracker()
    still_atlas.update(snapshot_at(60.0, players=with_atlas), CATALOG)
    lux_atlas = still_atlas.update(snapshot_at(480.0, players=with_atlas), CATALOG)[LUX]
    base_gold = 500 + passive_gold(480.0) - 400
    # The quest's 400 gold at 6:00 is a rate of 400 / 270 s, carried on to 8:00.
    assert lux_upgraded.unspent_gold == pytest.approx(base_gold + 400 + 120 * 400 / 270, abs=2)
    assert lux_atlas.unspent_gold == pytest.approx(base_gold + 0.75 * 390, abs=2)


def test_the_first_stages_quest_gold_stops_at_its_threshold() -> None:
    lux = GoldTracker().update(
        snapshot_at(1200.0, players=players_with(Lux={"items": (WORLD_ATLAS,)})), CATALOG
    )[LUX]
    assert lux.unspent_gold == round(500 + passive_gold(1200.0) - 400 + 400)


def test_your_own_gold_tunes_creep_gold_for_players_of_your_kind() -> None:
    farmed = players_with(
        Ahri={"creep_score": 100}, Zed={"creep_score": 100}, Vi={"creep_score": 100}
    )
    modelled_ahri_gold = 500 + passive_gold(600.0) + 100 * 20.0
    honest = GoldTracker().update(
        snapshot_at(600.0, players=farmed, current_gold=modelled_ahri_gold), CATALOG
    )
    richer = GoldTracker().update(
        snapshot_at(600.0, players=farmed, current_gold=modelled_ahri_gold + 1000), CATALOG
    )
    assert honest[ZED].total_gold == round(modelled_ahri_gold)
    # Ahri's creeps paid 3000 rather than 2000: weighed against the model, that is +33% at most.
    assert richer[ZED].total_gold == pytest.approx(500 + passive_gold(600.0) + 2000 * 1.33, abs=1)
    assert richer[VI_JUNGLER].total_gold == honest[VI_JUNGLER].total_gold


def test_a_new_game_starts_the_tracker_over() -> None:
    tracker = GoldTracker()
    tracker.update(
        snapshot_at(1200.0, players=players_with(Darius={"items": (INFINITY_EDGE,)})), CATALOG
    )
    darius = tracker.update(snapshot_at(10.0), CATALOG)[DARIUS]
    assert darius.total_gold == 500


def test_a_clock_a_few_seconds_back_is_the_same_game_and_one_further_back_is_not() -> None:
    def darius_after(second_answer_seconds: float) -> int:
        tracker = GoldTracker()
        rich = players_with(Darius={"items": (INFINITY_EDGE,)})
        tracker.update(snapshot_at(60.0, players=rich), CATALOG)
        return tracker.update(snapshot_at(second_answer_seconds), CATALOG)[DARIUS].total_gold

    # What he is known to have spent stays known within one game. A remake's clock is back by less
    # than a minute, and he starts it with 500 like everyone.
    assert darius_after(55.0) > 1000
    assert darius_after(54.9) == 500


def test_the_chance_of_affording_follows_the_band() -> None:
    # A band of 256 gold is 200 gold of standard deviation.
    estimate = GoldEstimate(source="estimate", total_gold=3000, unspent_gold=1000, band_gold=256)
    assert chance_of_affording(estimate, 1000) == pytest.approx(0.5, abs=0.01)
    assert chance_of_affording(estimate, 600) == pytest.approx(0.977, abs=0.01)
    assert chance_of_affording(estimate, 1400) == pytest.approx(0.023, abs=0.01)
    exact = GoldEstimate(source="exact", total_gold=3000, unspent_gold=1000, band_gold=0)
    assert [chance_of_affording(exact, cost) for cost in (999, 1000, 1001)] == [1.0, 1.0, 0.0]


def card_with_gold(side: str, total_gold: int, band_gold: int) -> PlayerCard:
    return PlayerCard.model_validate(
        {
            "champion_name": "Garen",
            "side": side,
            "position": "",
            "level": 1,
            "is_dead": False,
            "respawns_at_game_time_seconds": None,
            "gold": {
                "source": "exact" if band_gold == 0 else "estimate",
                "total_gold": total_gold,
                "unspent_gold": 0,
                "band_gold": band_gold,
            },
        }
    )


def test_team_gold_sums_each_side_and_the_bands_in_quadrature() -> None:
    cards = [
        card_with_gold("ally", 5000, 0),
        card_with_gold("ally", 4000, 300),
        card_with_gold("enemy", 6000, 400),
    ]
    totals = team_gold(cards)
    assert totals is not None
    assert (totals.ally_total_gold, totals.enemy_total_gold, totals.lead_band_gold) == (
        9000,
        6000,
        500,
    )
    assert team_gold([*cards, cards[0].model_copy(update={"gold": None})]) is None


def test_the_overlay_shows_each_players_gold_and_the_teams() -> None:
    tracker = GoldTracker()
    state = compute_overlay_state(all_game_data(600.0), CATALOG, gold_tracker=tracker)
    gold_by_champion = {card.champion_name: card.gold for card in state.players}
    assert all(gold is not None for gold in gold_by_champion.values())
    assert gold_by_champion["Ahri"] == GoldEstimate(
        source="exact", total_gold=500, unspent_gold=500, band_gold=0
    )
    zed_gold = gold_by_champion["Zed"]
    assert zed_gold is not None
    assert zed_gold.source == "estimate"
    assert state.team_gold is not None
    assert state.team_gold.enemy_total_gold == 5 * zed_gold.total_gold
    assert compute_overlay_state(all_game_data(600.0), CATALOG).team_gold is None
