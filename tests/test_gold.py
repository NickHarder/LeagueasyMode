import dataclasses
import math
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
    BAND_STANDARD_DEVIATIONS,
    GOLD_RULES,
    SWIFTPLAY_GOLD_RULES,
    FeedGold,
    GoldRules,
    GoldTracker,
    PlayerKey,
    SwiftplayGoldRules,
    base_bounty_gold,
    chance_of_affording,
    creep_kind_of,
    feed_gold,
    gold_per_creep,
    passive_gold,
    team_gold,
    team_gold_of,
    unseen_role_gold,
)
from leagueasymode.overlay_state import GoldEstimate, PlayerCard
from leagueasymode.patch_data import CatalogItem, ItemCatalog

LONG_SWORD: Final = (1036, "Long Sword", 350)
BF_SWORD: Final = (1038, "B. F. Sword", 1300)
INFINITY_EDGE: Final = (3031, "Infinity Edge", 3400)
DORANS_BLADE: Final = (1055, "Doran's Blade", 450)
HEALTH_POTION: Final = (2003, "Health Potion", 50)
REFILLABLE_POTION: Final = (2031, "Refillable Potion", 150)
CONTROL_WARD: Final = (2055, "Control Ward", 75)
ELIXIR_OF_IRON: Final = (2138, "Elixir of Iron", 500)
JUNGLE_PET: Final = (1101, "Scorchclaw Pup", 450)
GIVEN_BOOTS: Final = (2422, "Slightly Magical Footwear", 300)
PLAIN_BOOTS: Final = (1001, "Boots", 300)
BERSERKERS_GREAVES: Final = (3006, "Berserker's Greaves", 1100)
MANAMUNE: Final = (3004, "Manamune", 2900)
MURAMANA: Final = (3042, "Muramana", 2900)
GIVEN_BISCUIT: Final = (2010, "Total Biscuit of Everlasting Will", 50)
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
                {"id": 1001, "name": "Boots", "priceTotal": 300, "categories": ["Boots"]},
                {
                    "id": 3006,
                    "name": "Berserker's Greaves",
                    "priceTotal": 1100,
                    "from": [2422],
                    "categories": ["Boots", "AttackSpeed"],
                },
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
                # The catalog calls it a consumable, the scoreboard does not; and a jungler may
                # start with it, but it is no pet.
                {
                    "id": 2031,
                    "name": "Refillable Potion",
                    "priceTotal": 150,
                    "categories": ["HealthRegen", "Consumable", "Active", "Lane", "Jungle"],
                },
                {
                    "id": 2055,
                    "name": "Control Ward",
                    "priceTotal": 75,
                    "categories": ["Consumable", "Lane", "Stealth", "Vision"],
                },
                {
                    "id": 2138,
                    "name": "Elixir of Iron",
                    "priceTotal": 500,
                    "categories": ["Consumable"],
                },
                {"id": 3004, "name": "Manamune", "priceTotal": 2900, "to": [3042]},
                {
                    "id": 3042,
                    "name": "Muramana",
                    "priceTotal": 2900,
                    "from": [3004],
                    "inStore": False,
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
    level: int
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


# An enemy's items taken as up to date, for what the inventory alone says of the gold they hold.
UP_TO_DATE_ITEMS: Final = GoldRules(unseen_spending_share=0.0, unseen_spending_spread_share=0.0)


def usual_gold(role: str, game_time_seconds: float) -> float:
    """What a player whose scoreboard shows nothing has: the start's gold, passive gold, what their
    role earns unseen, and the 4.5 creeps a creep score of 0 leaves out on average."""
    return (
        500
        + passive_gold(game_time_seconds)
        + unseen_role_gold(role, game_time_seconds)
        + 4.5 * (22.7 if role == "JUNGLE" else 20.0)
    )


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
    # The rest is the 4.5 creeps nobody shows, dearer when they are first counted late.
    assert seen_late[GAREN].total_gold - seen_then[GAREN].total_gold == pytest.approx(120, abs=10)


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


def test_an_assist_on_a_player_who_keeps_dying_pays_less_too() -> None:
    # Half of what the kill is worth without its bounty: 150, 135 and 107.5 for the first three.
    deaths = [
        champion_kill_event(index + 1, 100.0 * (index + 1), "Garen Main", "Top Dog", ["Ahri"])
        for index in range(3)
    ]
    paid = [
        feed_gold(snapshot_at(1000.0, events=[game_start_event(), *deaths[:count]]))[
            AHRI
        ].champion_gold
        for count in (1, 2, 3)
    ]
    assert paid == [150.0, 150.0 + 135.0, 150.0 + 135.0 + 107.5]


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
    assert early[DARIUS].objective_gold == 50.0 + 300.0
    assert early[VI_JUNGLER].objective_gold == 50.0 + 300.0
    assert early[ZED].objective_gold == 50.0
    assert GAREN not in early
    assert late[DARIUS].objective_gold == 50.0 + 125.0


def test_a_turret_named_as_the_game_names_it_pays_too() -> None:
    # Order's top outer turret, by the name the feed gave it in the owner's games.
    outer_top = turret_killed_event(
        1, 600.0, "Turret_TOrder_L2_P3_1509986696_0", "Top Dog", ["Gank Plz"]
    )
    gold = feed_gold(snapshot_at(610.0, events=[game_start_event(), outer_top]))
    assert gold[DARIUS].objective_gold == 50.0 + 300.0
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
    assert gold[AHRI].objective_gold == 25.0 + 500.0 + 35.0 + 150.0 + 150.0
    assert gold[GAREN].objective_gold == 25.0 + 150.0 + 150.0
    assert DARIUS not in gold


@pytest.mark.parametrize("role", ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"])
def test_no_role_earns_more_unseen_from_25_minutes_on_than_before(role: str) -> None:
    # Over the past games the scoreboard and the feed miss less from then on, not more.
    before = unseen_role_gold(role, 1500.0) - unseen_role_gold(role, 1200.0)
    after = unseen_role_gold(role, 1800.0) - unseen_role_gold(role, 1500.0)
    assert after <= before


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
        source="estimate", total_gold=500, unspent_gold=50, band_gold=0, unspent_band_gold=0
    )


def test_with_nothing_on_the_scoreboard_gold_grows_as_the_roles_does() -> None:
    darius = GoldTracker(UP_TO_DATE_ITEMS).update(snapshot_at(600.0), CATALOG)[DARIUS]
    # Passive gold since 1:05, a top laner's unseen 0.3 a second since 5:00, and 4.5 creeps.
    assert darius.total_gold == round(500 + 535 * 2.04 + 300 * 0.3 + 4.5 * 20)
    assert darius.unspent_gold == darius.total_gold
    # 0.3 gold for each second since 2:30, and the 2.9 creeps' gold the score may be off by.
    standard_deviation = math.hypot(0.3 * 450, 2.9 * 20)
    assert darius.band_gold == round(1.06 * BAND_STANDARD_DEVIATIONS * standard_deviation)


def test_the_band_is_as_wide_as_the_recorded_games_measured() -> None:
    # As wide as the spreads alone make it, the band held the truth 78% of 1,179 player-minutes on
    # the owner's five full Rift recordings; widened by the 1.00 to 1.08 measured on four, it held
    # it 76, 75, 84, 79 and 86% of the time on the fifth. The 1.7 before was measured on damaged
    # copies, and the band it gave held the truth 26 to 65% of the time on sound ones.
    assert GOLD_RULES.band_width_scale == pytest.approx(1.06)
    narrow = GoldTracker(rules=GoldRules(band_width_scale=1.0)).update(snapshot_at(600.0), CATALOG)
    wide = GoldTracker(rules=GoldRules(band_width_scale=2.0)).update(snapshot_at(600.0), CATALOG)
    assert wide[DARIUS].band_gold == pytest.approx(2 * narrow[DARIUS].band_gold, abs=1)
    assert wide[DARIUS].total_gold == narrow[DARIUS].total_gold


def test_creeps_pay_by_when_they_died() -> None:
    tracker = GoldTracker()
    tracker.update(snapshot_at(900.0, players=players_with(Zed={"creep_score": 100})), CATALOG)
    zed = tracker.update(
        snapshot_at(1100.0, players=players_with(Zed={"creep_score": 130})), CATALOG
    )[ZED]
    # 100 creeps by 15:00, counted at 7:30's rate; 30 more by 18:20, at 16:40's.
    creep_gold = 100 * 20.0 + 30 * 21.5
    assert zed.total_gold == round(usual_gold("MIDDLE", 1100.0) + creep_gold)


def test_a_creep_score_leaves_out_up_to_nine_creeps() -> None:
    # The scoreboard gives every creep score in tens, rounded down: 40 is 40 to 49.
    zed = GoldTracker().update(
        snapshot_at(300.0, players=players_with(Zed={"creep_score": 40})), CATALOG
    )[ZED]
    assert zed.total_gold == round(500 + 235 * 2.04 + 44.5 * 20)


def test_a_jungler_is_paid_by_the_jungles_rate() -> None:
    vi_gold = GoldTracker().update(
        snapshot_at(600.0, players=players_with(Vi={"creep_score": 50})), CATALOG
    )[VI_JUNGLER]
    assert vi_gold.total_gold == round(usual_gold("JUNGLE", 600.0) + 50 * 22.7)


def test_an_enemy_jungler_farms_what_their_level_says_when_nobody_sees_them() -> None:
    # At 10:00 five recorded enemy junglers' creep scores read 10 or 20, and were 46 to 73.
    def level_nine(champion_name: str) -> tuple[PlayerSeed, ...]:
        return tuple(
            dataclasses.replace(seed, level=9, creep_score=10)
            if seed.champion_name == champion_name
            else seed
            for seed in DEFAULT_PLAYERS
        )

    enemy = GoldTracker().update(snapshot_at(600.0, players=level_nine("Vi")), CATALOG)
    ally = GoldTracker().update(snapshot_at(600.0, players=level_nine("LeeSin")), CATALOG)
    without_creeps = 500 + passive_gold(600.0) + unseen_role_gold("JUNGLE", 600.0)
    assert enemy[VI_JUNGLER].total_gold == round(without_creeps + 83 * 22.7)
    # An ally's score is short of the last ten at most.
    assert ally[LEE_SIN].total_gold == round(without_creeps + 14.5 * 22.7)


@pytest.mark.parametrize(("game_mode", "level"), [("CLASSIC", 1), ("SWIFTPLAY", 3)])
def test_an_enemy_jungler_has_farmed_nothing_before_the_camps_are_there(
    game_mode: str, level: int
) -> None:
    players = tuple(dataclasses.replace(seed, level=level) for seed in DEFAULT_PLAYERS)
    tracker = GoldTracker()
    for game_time_seconds in (0.0, 60.0):
        gold = tracker.update(
            GameSnapshot.model_validate(
                all_game_data(game_time_seconds, players=players, game_mode=game_mode)
            ),
            CATALOG,
        )
        assert gold[VI_JUNGLER].total_gold == gold[ZED].total_gold


def test_an_enemy_jungler_goes_on_farming_within_a_level_up_to_the_next() -> None:
    tracker = GoldTracker()
    level_nine = tuple(
        dataclasses.replace(seed, level=9) if seed.champion_name == "Vi" else seed
        for seed in DEFAULT_PLAYERS
    )

    def farmed_gold(game_time_seconds: float) -> float:
        vi_gold = tracker.update(snapshot_at(game_time_seconds, players=level_nine), CATALOG)
        return (
            vi_gold[VI_JUNGLER].total_gold
            - passive_gold(game_time_seconds)
            - unseen_role_gold("JUNGLE", game_time_seconds)
        )

    at_first, a_minute_on, long_after = (farmed_gold(seconds) for seconds in (600.0, 660.0, 1200.0))
    # 6.4 creeps a minute, and 14 at most, which is what level 10 takes on top of level 9.
    assert a_minute_on - at_first == pytest.approx(6.42 * 23.6, abs=2)
    assert long_after - at_first == pytest.approx(6.42 * 23.6 + 7.58 * 24.6, abs=2)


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
    tracker.update(snapshot_at(240.0, players=players_with(Vi={"creep_score": 40})), CATALOG)
    evolved = players_with(Vi={"creep_score": 90, "summoner_spells": ("Flash", smite_spell_id)})
    snapshot = snapshot_at(600.0, players=evolved)
    assert creep_kind_of(snapshot.players[6]) == "jungle"
    vi_gold = tracker.update(snapshot, CATALOG)[VI_JUNGLER]
    assert vi_gold.total_gold == round(usual_gold("JUNGLE", 600.0) + 90 * 22.7)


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
    tracker = GoldTracker(UP_TO_DATE_ITEMS)
    before = tracker.update(snapshot_at(1399.0, events=events), CATALOG)[DARIUS]
    bought = players_with(Darius={"items": (BF_SWORD,)})
    while_shopping = tracker.update(snapshot_at(1400.0, players=bought, events=events), CATALOG)
    after = tracker.update(snapshot_at(1406.0, players=bought, events=events), CATALOG)[DARIUS]
    # While the trip lasts, only the floor applies.
    assert while_shopping[DARIUS].band_gold == pytest.approx(before.band_gold, abs=2)
    assert while_shopping[DARIUS].unspent_gold == pytest.approx(before.total_gold - 1300, abs=3)
    # Once it ends, little is left in hand: the estimate moves toward that, and is surer.
    assert after.unspent_gold < while_shopping[DARIUS].unspent_gold - 200
    assert after.band_gold < before.band_gold


def test_an_enemys_shopping_trip_leaves_them_more_than_a_teammates() -> None:
    # An enemy's items are shown as last seen, so what they bought is seen some time after, and they
    # have earned more since. The same two top laners, the same creeps, the same purchase.
    tracker = GoldTracker(UP_TO_DATE_ITEMS)
    farmed = players_with(Garen={"creep_score": 150}, Darius={"creep_score": 150})
    bought = players_with(
        Garen={"creep_score": 150, "items": (BF_SWORD,)},
        Darius={"creep_score": 150, "items": (BF_SWORD,)},
    )
    before = tracker.update(snapshot_at(1199.0, players=farmed), CATALOG)
    tracker.update(snapshot_at(1200.0, players=bought), CATALOG)
    after = tracker.update(snapshot_at(1206.0, players=bought), CATALOG)
    assert before[GAREN].total_gold == before[DARIUS].total_gold
    assert after[DARIUS].unspent_gold > after[GAREN].unspent_gold + 200
    # What is left with a teammate is known better.
    assert after[GAREN].band_gold < after[DARIUS].band_gold


def test_part_of_what_an_enemy_earned_beyond_a_seen_trip_is_already_spent() -> None:
    # In the minutes that began just after an enemy's trip was seen, they had earned 523 more than
    # the items shown cost, and held 309 of it. Swiftplay's enemies held about all of it.
    def gold_after_a_trip(rules: GoldRules) -> tuple[GoldEstimate, float]:
        tracker = GoldTracker(rules)
        with_edge = players_with(Darius={"items": (INFINITY_EDGE,), "creep_score": 200})
        without_edge = players_with(Darius={"creep_score": 200})
        tracker.update(snapshot_at(1195.0, players=without_edge), CATALOG)
        tracker.update(snapshot_at(1200.0, players=with_edge), CATALOG)
        after = tracker.update(snapshot_at(1206.0, players=with_edge), CATALOG)[DARIUS]
        model_spread = 0.3 * (1206.0 - 150.0)
        gain = model_spread**2 / (model_spread**2 + rules.enemy_leftover_standard_deviation_gold**2)
        return after, gain

    all_in_hand = UP_TO_DATE_ITEMS.model_copy(
        update={"enemy_held_after_trip_gold": UP_TO_DATE_ITEMS.enemy_leftover_mean_gold}
    )
    earned, _ = gold_after_a_trip(all_in_hand)
    held, gain = gold_after_a_trip(UP_TO_DATE_ITEMS)
    assert earned.unspent_gold == earned.total_gold - 3400
    assert held.total_gold == earned.total_gold
    assert earned.unspent_gold - held.unspent_gold == pytest.approx(gain * (550 - 300), abs=1)
    swiftplay_rules = SwiftplayGoldRules()
    assert swiftplay_rules.enemy_held_after_trip_gold == swiftplay_rules.enemy_leftover_mean_gold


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
    tracker = GoldTracker(UP_TO_DATE_ITEMS)
    with_potion = players_with(Darius={"items": (HEALTH_POTION,)})
    tracker.update(snapshot_at(479.0), CATALOG)
    tracker.update(snapshot_at(480.0, players=with_potion), CATALOG)
    darius = tracker.update(snapshot_at(486.0, players=with_potion), CATALOG)[DARIUS]
    assert darius.unspent_gold == round(usual_gold("TOP", 486.0) - 50)


def test_your_own_gold_is_exact() -> None:
    estimates = GoldTracker().update(
        snapshot_at(
            600.0, players=players_with(Ahri={"items": (LONG_SWORD,)}), current_gold=1234.0
        ),
        CATALOG,
    )
    assert estimates[AHRI] == GoldEstimate(
        source="exact", total_gold=1584, unspent_gold=1234, band_gold=0, unspent_band_gold=0
    )


@pytest.mark.parametrize(("game_mode", "starting_gold"), [("CLASSIC", 500), ("SWIFTPLAY", 1400)])
def test_no_team_is_behind_on_the_loading_screen(game_mode: str, starting_gold: int) -> None:
    # The game gives your gold as 0 until its clock runs, for up to 221 seconds of real time in the
    # recordings, and the starting gold from then on.
    def answer(game_time_seconds: float, current_gold: float) -> GameSnapshot:
        return GameSnapshot.model_validate(
            all_game_data(game_time_seconds, current_gold=current_gold, game_mode=game_mode)
        )

    tracker = GoldTracker()
    loading = answer(0.03, 0.0)
    while_loading = tracker.update(loading, CATALOG)
    lead = team_gold_of(loading, while_loading)
    assert lead is not None
    assert lead.ally_total_gold == lead.enemy_total_gold == 5 * starting_gold
    assert while_loading[AHRI].unspent_gold == starting_gold
    started = tracker.update(answer(0.47, float(starting_gold)), CATALOG)
    assert started[AHRI].total_gold == starting_gold
    # All of it spent on what never shows is another matter.
    spent = tracker.update(answer(10.0, 0.0), CATALOG)
    assert (spent[AHRI].total_gold, spent[AHRI].unspent_gold) == (starting_gold, 0)


def test_a_drunk_potion_stays_spent() -> None:
    tracker = GoldTracker()
    two_potions = players_with(Ahri={"items": (HEALTH_POTION, HEALTH_POTION)})
    one_potion = players_with(Ahri={"items": (HEALTH_POTION,)})
    tracker.update(snapshot_at(100.0, players=two_potions, current_gold=0.0), CATALOG)
    ahri = tracker.update(snapshot_at(101.0, players=one_potion, current_gold=0.0), CATALOG)[AHRI]
    assert ahri.total_gold == 100


def own_total_after_losing(
    item: tuple[int, str, int], *, held_seconds: float, gold_back: float
) -> int:
    """Your total once an item bought from 2,000 gold is gone, with some of its price back."""
    tracker = GoldTracker()
    left_in_hand = 2000.0 - item[2]
    holding = players_with(Ahri={"items": (item,)})
    gone_at_seconds = 701.0 + held_seconds
    for snapshot in (
        snapshot_at(700.0, current_gold=2000.0),
        snapshot_at(701.0, players=holding, current_gold=left_in_hand),
        snapshot_at(gone_at_seconds, current_gold=left_in_hand + gold_back),
    ):
        tracker.update(snapshot, CATALOG)
    last = snapshot_at(gone_at_seconds + 1.0, current_gold=left_in_hand + gold_back)
    return tracker.update(last, CATALOG)[AHRI].total_gold


@pytest.mark.parametrize("item", [HEALTH_POTION, CONTROL_WARD, ELIXIR_OF_IRON, LONG_SWORD])
def test_your_own_undone_purchase_earned_you_nothing(item: tuple[int, str, int]) -> None:
    # Two potions undone in a recorded game were booked as drunk, though their price came back.
    assert own_total_after_losing(item, held_seconds=11.5, gold_back=item[2]) == 2000


@pytest.mark.parametrize("item", [HEALTH_POTION, CONTROL_WARD, ELIXIR_OF_IRON])
def test_what_you_used_up_soon_after_you_bought_it_stays_earned(item: tuple[int, str, int]) -> None:
    # A recorded control ward was placed 8 seconds after it was bought.
    assert own_total_after_losing(item, held_seconds=8.0, gold_back=0.0) == 2000


def test_your_own_gold_tells_an_undone_purchase_however_long_you_held_it() -> None:
    assert own_total_after_losing(LONG_SWORD, held_seconds=45.0, gold_back=350.0) == 2000
    assert own_total_after_losing(LONG_SWORD, held_seconds=45.0, gold_back=0.7 * 350) == 2000


def test_a_kill_as_you_drink_a_potion_is_no_undone_purchase() -> None:
    assert own_total_after_losing(HEALTH_POTION, held_seconds=60.0, gold_back=300.0) == 2300


def test_a_refillable_potion_is_sold_not_drunk() -> None:
    # In the recordings it leaves the inventory only when it is sold, for 60 of its 150.
    assert own_total_after_losing(REFILLABLE_POTION, held_seconds=600.0, gold_back=60.0) == 2000
    tracker = GoldTracker()
    with_potion = players_with(Garen={"items": (REFILLABLE_POTION,)})
    before = tracker.update(snapshot_at(900.0, players=with_potion), CATALOG)[GAREN]
    after = tracker.update(snapshot_at(901.0), CATALOG)[GAREN]
    assert after.unspent_gold - before.unspent_gold == pytest.approx(60, abs=5)


def test_a_teammates_potion_gone_soon_after_they_bought_it_was_drunk() -> None:
    # Your own on the recorded Rift: four consumables left within 30 seconds, all used.
    tracker = GoldTracker()
    with_ward = players_with(Garen={"items": (CONTROL_WARD,)})
    before = tracker.update(snapshot_at(900.0), CATALOG)[GAREN]
    tracker.update(snapshot_at(901.0, players=with_ward), CATALOG)
    after = tracker.update(snapshot_at(911.0), CATALOG)[GAREN]
    assert before.unspent_gold - after.unspent_gold == pytest.approx(75 - 25, abs=8)


def test_a_sale_gives_back_seventy_percent() -> None:
    tracker = GoldTracker(UP_TO_DATE_ITEMS)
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


def test_an_item_that_grows_into_one_no_shop_sells_was_paid_for() -> None:
    # Muramana is in no shop, as what a rune gives is not, but the Manamune it grew from was bought.
    tracker = GoldTracker(UP_TO_DATE_ITEMS)
    with_manamune = players_with(Darius={"items": (MANAMUNE,)})
    with_muramana = players_with(Darius={"items": (MURAMANA,)})
    before = tracker.update(snapshot_at(1500.0, players=with_manamune), CATALOG)[DARIUS]
    after = tracker.update(snapshot_at(1501.0, players=with_muramana), CATALOG)[DARIUS]
    assert after.total_gold == pytest.approx(before.total_gold, abs=5)
    assert after.unspent_gold == pytest.approx(before.unspent_gold, abs=5)


def test_a_given_biscuit_eaten_leaves_the_gold_as_it_was() -> None:
    tracker = GoldTracker()
    with_biscuit = players_with(Ahri={"items": (GIVEN_BISCUIT,)})
    tracker.update(snapshot_at(200.0, current_gold=300.0), CATALOG)
    tracker.update(snapshot_at(201.0, players=with_biscuit, current_gold=300.0), CATALOG)
    ahri = tracker.update(snapshot_at(202.0, current_gold=300.0), CATALOG)[AHRI]
    assert ahri.total_gold == 300


def test_what_was_given_an_enemy_and_then_vanished_was_neither_bought_nor_sold() -> None:
    tracker = GoldTracker(UP_TO_DATE_ITEMS)
    with_boots = players_with(Zed={"items": (GIVEN_BOOTS,)})
    before = tracker.update(snapshot_at(720.0), CATALOG)[ZED]
    tracker.update(snapshot_at(721.0, players=with_boots), CATALOG)
    after = tracker.update(snapshot_at(780.0), CATALOG)[ZED]
    assert after.unspent_gold - before.unspent_gold == after.total_gold - before.total_gold


def test_your_own_gold_spent_on_what_never_shows_stays_earned() -> None:
    # An elixir drunk in the shop never reaches the inventory: 500 gold less, and no item more.
    tracker = GoldTracker()
    tracker.update(snapshot_at(1500.0, current_gold=2000.0), CATALOG)
    ahri = tracker.update(snapshot_at(1500.5, current_gold=1501.0), CATALOG)[AHRI]
    assert (ahri.total_gold, ahri.unspent_gold) == (2000, 1501)
    later = tracker.update(snapshot_at(1520.0, current_gold=1561.0), CATALOG)[AHRI]
    assert (later.total_gold, later.unspent_gold) == (2060, 1561)


def test_an_undone_purchase_gives_everything_back() -> None:
    # A recorded jungler tried five items in the shop within half a minute and kept one.
    tracker = GoldTracker()
    with_sword = players_with(Darius={"items": (BF_SWORD,)})
    before = tracker.update(snapshot_at(500.0), CATALOG)[DARIUS]
    tracker.update(snapshot_at(501.0, players=with_sword), CATALOG)
    undone = tracker.update(snapshot_at(503.0), CATALOG)[DARIUS]
    assert undone.unspent_gold == pytest.approx(before.unspent_gold, abs=10)


@pytest.mark.parametrize(
    ("champion_name", "bought"), [("Caitlyn", PLAIN_BOOTS), ("Vi", JUNGLE_PET)]
)
def test_undone_boots_and_pets_give_everything_back_too(
    champion_name: str, bought: tuple[int, str, int]
) -> None:
    # They were booked as moved by the quest, for 1,100 gold, and as grown up, for 450.
    tracker = GoldTracker()
    key = ("CHAOS", champion_name.lower())
    with_item = tuple(
        dataclasses.replace(seed, items=(bought,)) if seed.champion_name == champion_name else seed
        for seed in DEFAULT_PLAYERS
    )
    before = tracker.update(snapshot_at(300.0), CATALOG)[key]
    tracker.update(snapshot_at(301.0, players=with_item), CATALOG)
    undone = tracker.update(snapshot_at(303.0), CATALOG)[key]
    assert undone.unspent_gold == pytest.approx(before.unspent_gold, abs=10)
    assert undone.total_gold == pytest.approx(before.total_gold, abs=10)


def test_your_own_gold_stays_exact_when_your_boots_leave_the_inventory() -> None:
    # You are the bottom laner here. Your gold in hand tells an undone purchase, which gives it
    # back, from the quest, which gives nothing.
    def total_after_losing(
        boots: tuple[int, str, int],
        *,
        bought_at_seconds: float,
        gone_at_seconds: float,
        gold_back: float,
    ) -> int:
        def seeds(items: tuple[tuple[int, str, int], ...]) -> tuple[PlayerSeed, ...]:
            return tuple(
                dataclasses.replace(seed, position="BOTTOM", items=items)
                if seed.champion_name == "Ahri"
                else dataclasses.replace(seed, position="MIDDLE")
                if seed.champion_name == "Jinx"
                else seed
                for seed in DEFAULT_PLAYERS
            )

        tracker = GoldTracker()
        left_in_hand = 2000.0 - boots[2]
        tracker.update(
            snapshot_at(bought_at_seconds - 1, players=seeds(()), current_gold=2000.0), CATALOG
        )
        tracker.update(
            snapshot_at(bought_at_seconds, players=seeds((boots,)), current_gold=left_in_hand),
            CATALOG,
        )
        gone = snapshot_at(
            gone_at_seconds, players=seeds(()), current_gold=left_in_hand + gold_back
        )
        return tracker.update(gone, CATALOG)[AHRI].total_gold

    for bought_at in (300.0, 780.0):
        undone = total_after_losing(
            PLAIN_BOOTS, bought_at_seconds=bought_at, gone_at_seconds=bought_at + 3, gold_back=300.0
        )
        assert undone == 2000
    for boots in (PLAIN_BOOTS, BERSERKERS_GREAVES):
        for held_seconds in (10.0, 60.0):
            moved = total_after_losing(
                boots, bought_at_seconds=780.0, gone_at_seconds=780.0 + held_seconds, gold_back=0.0
            )
            assert moved == 2000


def test_a_bottom_laners_boots_that_leave_the_inventory_are_still_theirs() -> None:
    # The bottom lane's quest gives the boots a place of their own. They were booked as sold.
    def gold_after_losing(boots: tuple[int, str, int], champion_name: str) -> int:
        tracker = GoldTracker(UP_TO_DATE_ITEMS)
        key = ("CHAOS", champion_name.lower())
        with_boots = tuple(
            dataclasses.replace(seed, items=(boots,))
            if seed.champion_name == champion_name
            else seed
            for seed in DEFAULT_PLAYERS
        )
        before = tracker.update(snapshot_at(780.0, players=with_boots), CATALOG)[key]
        after = tracker.update(snapshot_at(840.0), CATALOG)[key]
        income = (
            passive_gold(840.0)
            - passive_gold(780.0)
            + unseen_role_gold("BOTTOM" if champion_name == "Caitlyn" else "TOP", 840.0)
            - unseen_role_gold("BOTTOM" if champion_name == "Caitlyn" else "TOP", 780.0)
        )
        return round(after.unspent_gold - before.unspent_gold - income)

    assert gold_after_losing(BERSERKERS_GREAVES, "Caitlyn") == pytest.approx(0, abs=1)
    # A basic pair is finished there, out of sight, for 800 more.
    assert gold_after_losing(PLAIN_BOOTS, "Caitlyn") == pytest.approx(-800, abs=1)
    # Anyone else's were sold.
    assert gold_after_losing(BERSERKERS_GREAVES, "Darius") == pytest.approx(0.7 * 1100, abs=1)


def test_the_quest_moves_boots_from_11_30_on_but_not_a_pair_just_bought() -> None:
    # In the recordings it moved boots at 11:32 at the earliest, each pair 52 seconds or more after
    # it came; the player's own undone purchases, three pairs of boots among them, all left within
    # 15 seconds.
    def held_after_losing_boots(gone_at_seconds: float, held_seconds: float) -> float:
        tracker = GoldTracker(UP_TO_DATE_ITEMS)
        with_boots = players_with(Caitlyn={"items": (BERSERKERS_GREAVES,), "creep_score": 90})
        without_boots = players_with(Caitlyn={"creep_score": 90})
        key = ("CHAOS", "caitlyn")
        tracker.update(
            snapshot_at(gone_at_seconds - held_seconds - 1, players=without_boots), CATALOG
        )
        tracker.update(snapshot_at(gone_at_seconds - held_seconds, players=with_boots), CATALOG)
        before = tracker.update(snapshot_at(gone_at_seconds - 0.5, players=with_boots), CATALOG)
        after = tracker.update(snapshot_at(gone_at_seconds, players=without_boots), CATALOG)
        return after[key].unspent_gold - before[key].unspent_gold

    assert held_after_losing_boots(720.0, 52.0) == pytest.approx(0, abs=5)
    assert held_after_losing_boots(720.0, 12.0) == pytest.approx(1100, abs=5)
    assert held_after_losing_boots(600.0, 12.0) == pytest.approx(1100, abs=5)
    assert held_after_losing_boots(600.0, 200.0) == pytest.approx(0.7 * 1100, abs=5)


def test_an_enemys_gold_in_hand_allows_for_what_they_bought_unseen() -> None:
    # The scoreboard gives an enemy's items as last seen. In 1 of 4 minutes of the recorded games
    # their timeline had over 300 gold more of them, and the more we said they held, the more of
    # it was spent: said 2,300, they held 1,500.
    farmed = players_with(Garen={"creep_score": 100}, Darius={"creep_score": 100})
    gold = GoldTracker().update(snapshot_at(600.0, players=farmed), CATALOG)
    ally, enemy = gold[GAREN], gold[DARIUS]
    assert ally.total_gold == enemy.total_gold == round(usual_gold("TOP", 600.0) + 2000)
    assert ally.unspent_gold == ally.total_gold
    assert enemy.unspent_gold == pytest.approx(
        enemy.total_gold - 0.25 * (enemy.total_gold - 500), abs=1
    )
    # What they hold is less sure than what they earned; your team's items are always up to date.
    assert enemy.band_gold == ally.band_gold == ally.unspent_band_gold
    assert enemy.unspent_band_gold == pytest.approx(
        math.hypot(
            enemy.band_gold,
            1.06 * BAND_STANDARD_DEVIATIONS * 0.55 * (enemy.total_gold - 500),
        ),
        abs=1,
    )


def test_a_little_gold_in_an_enemys_hand_is_taken_as_it_is() -> None:
    bought = players_with(Darius={"items": (BF_SWORD,), "creep_score": 10})
    darius = GoldTracker().update(snapshot_at(500.0, players=bought), CATALOG)[DARIUS]
    assert 0 < darius.unspent_gold < 500
    assert darius.unspent_gold == darius.total_gold - 1300
    assert darius.unspent_band_gold == darius.band_gold


def test_your_own_gold_changes_nobody_elses() -> None:
    # Over 300 past games of standard Rift, how far the model is off for one player says nothing of
    # how far it is off for another: one player's luck was handed to nine.
    farmed = players_with(Ahri={"creep_score": 100}, Zed={"creep_score": 100})
    poor, rich = (
        GoldTracker().update(snapshot_at(600.0, players=farmed, current_gold=current_gold), CATALOG)
        for current_gold in (3000.0, 4000.0)
    )
    assert rich[AHRI].total_gold - poor[AHRI].total_gold == 1000
    assert rich[ZED] == poor[ZED]


def test_the_model_is_less_sure_the_later_it_is() -> None:
    def band_after(shopped_at_seconds: float, seconds_on: float) -> int:
        tracker = GoldTracker()
        bought = players_with(Darius={"items": (INFINITY_EDGE,)})
        tracker.update(snapshot_at(shopped_at_seconds - 6), CATALOG)
        tracker.update(snapshot_at(shopped_at_seconds, players=bought), CATALOG)
        tracker.update(snapshot_at(shopped_at_seconds + 6, players=bought), CATALOG)
        later = snapshot_at(shopped_at_seconds + seconds_on, players=bought)
        return tracker.update(later, CATALOG)[DARIUS].band_gold

    def widening(shopped_at_seconds: float) -> float:
        return (
            band_after(shopped_at_seconds, 300.0) ** 2 - band_after(shopped_at_seconds, 10.0) ** 2
        )

    # The past games' error grows by larger steps later on: five minutes from 25:00 add about
    # twice what five from 10:00 do. They added the same before, wherever they were.
    assert widening(1500.0) > 1.9 * widening(600.0)


SWIFTPLAY: Final = "SWIFTPLAY"


def swiftplay_at(
    game_time_seconds: float,
    *,
    players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS,
    events: list[dict[str, JsonValue]] | None = None,
    current_gold: float = 1400.0,
) -> GameSnapshot:
    return GameSnapshot.model_validate(
        all_game_data(
            game_time_seconds,
            events=events,
            players=players,
            current_gold=current_gold,
            game_mode=SWIFTPLAY,
        )
    )


def test_swiftplay_starts_everyone_with_1400_gold() -> None:
    garen = GoldTracker().update(swiftplay_at(20.0), CATALOG)[GAREN]
    assert (garen.total_gold, garen.unspent_gold, garen.band_gold) == (1400, 1400, 0)


def test_swiftplay_raises_every_price_with_the_clock() -> None:
    first_kill = champion_kill_event(1, 100.0, "Bot Gap", "Headshot", [])
    kill_at_eight = champion_kill_event(2, 480.0, "Garen Main", "Top Dog", ["Ahri"])
    gold = feed_gold(
        swiftplay_at(490.0, events=[game_start_event(), first_kill, kill_at_eight]),
        SWIFTPLAY_GOLD_RULES,
    )
    assert gold[GAREN].champion_gold == pytest.approx(300 * 1.40)
    assert gold[AHRI].champion_gold == pytest.approx(150 * 1.40)
    assert gold_per_creep("lane", 1680.0, SWIFTPLAY_GOLD_RULES) == pytest.approx(25.0 * 1.61)
    assert gold_per_creep("lane", 1680.0) == pytest.approx(25.0)


def test_a_swiftplay_kill_pays_the_same_whatever_the_victims_level_or_the_games_first() -> None:
    kill = champion_kill_event(1, 480.0, "Garen Main", "Top Dog", ["Ahri"])
    players = players_with(Darius={"level": 18})
    events = [game_start_event(), kill]
    swiftplay = feed_gold(swiftplay_at(490.0, players=players, events=events), SWIFTPLAY_GOLD_RULES)
    assert swiftplay[GAREN].champion_gold == pytest.approx(300 * 1.40)
    assert swiftplay[AHRI].champion_gold == pytest.approx(150 * 1.40)
    # Standard Rift pays 420 at level 18, and 100 for the game's first.
    standard = feed_gold(snapshot_at(490.0, players=players, events=events))
    assert standard[GAREN].champion_gold == pytest.approx(520.0)
    assert standard[AHRI].champion_gold == pytest.approx(210.0)


def test_swiftplays_baron_and_elder_pay_standards_gold_raised_with_the_clock() -> None:
    events = [
        game_start_event(),
        baron_kill_event(1, 1680.0, "Jungle Diff"),
        dragon_kill_event(2, 1690.0, "Jungle Diff", "Elder"),
    ]
    gold = feed_gold(swiftplay_at(1700.0, events=events), SWIFTPLAY_GOLD_RULES)
    assert gold[GAREN].objective_gold == pytest.approx(2 * 150 * 1.61)


def test_a_swiftplay_jungle_creep_pays_less_than_standards() -> None:
    assert gold_per_creep("jungle", 480.0, SWIFTPLAY_GOLD_RULES) == pytest.approx(20.5 * 1.40)
    assert gold_per_creep("jungle", 480.0) == pytest.approx(23.6)


def test_swiftplay_pays_those_behind() -> None:
    # 0.0033 gold a second for each gold behind the ten players' average, as the player's own gold
    # grew in a recorded game they were 1,500 behind in.
    rich = tuple(
        dataclasses.replace(seed, items=(INFINITY_EDGE, INFINITY_EDGE))
        if seed.team == "ORDER"
        else seed
        for seed in DEFAULT_PLAYERS
    )

    def growth(rules: GoldRules) -> int:
        tracker = GoldTracker(swiftplay_rules=rules)
        first = tracker.update(swiftplay_at(300.0, players=rich), CATALOG)[DARIUS]
        average = sum(
            estimate.total_gold
            for estimate in tracker.update(swiftplay_at(300.0, players=rich), CATALOG).values()
        )
        assert average / 10 - first.total_gold > 1500
        return (
            tracker.update(swiftplay_at(310.0, players=rich), CATALOG)[DARIUS].total_gold
            - first.total_gold
        )

    paid_when_behind = growth(SwiftplayGoldRules()) - growth(
        SwiftplayGoldRules(catch_up_gold_per_second=0.0)
    )
    assert 0.0033 * 1500 * 10 < paid_when_behind < 0.0033 * 3000 * 10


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
    # A band of 256 gold is 200 gold of standard deviation. The band of what they hold counts, not
    # that of what they earned.
    estimate = GoldEstimate(
        source="estimate", total_gold=3000, unspent_gold=1000, band_gold=100, unspent_band_gold=256
    )
    assert chance_of_affording(estimate, 1000) == pytest.approx(0.5, abs=0.01)
    assert chance_of_affording(estimate, 600) == pytest.approx(0.977, abs=0.01)
    assert chance_of_affording(estimate, 1400) == pytest.approx(0.023, abs=0.01)
    exact = GoldEstimate(
        source="exact", total_gold=3000, unspent_gold=1000, band_gold=0, unspent_band_gold=0
    )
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
                "unspent_band_gold": 0,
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
        source="exact", total_gold=500, unspent_gold=500, band_gold=0, unspent_band_gold=0
    )
    zed_gold = gold_by_champion["Zed"]
    assert zed_gold is not None
    assert zed_gold.source == "estimate"
    assert state.team_gold is not None
    assert state.team_gold.enemy_total_gold == sum(
        card.gold.total_gold
        for card in state.players
        if card.side == "enemy" and card.gold is not None
    )
    assert compute_overlay_state(all_game_data(600.0), CATALOG).team_gold is None


# As the scoreboard prices it: what combining its parts costs. Its worth, 3,400, is only in the
# patch's catalog.
INFINITY_EDGE_AT_ITS_COMBINE_COST: Final = (3031, "Infinity Edge", 725)


@pytest.mark.parametrize("holder", ["Ahri", "Darius"])
def test_without_the_item_catalog_no_gold_is_shown_once_anyone_holds_an_item(holder: str) -> None:
    # Ahri is the player on this machine, with 300 gold in hand. Her Infinity Edge at the
    # scoreboard's price made her gold "exact, 1,025", which is 2,675 short of what she earned;
    # an enemy's is as wrong in their estimate, and so in the teams' gold.
    changes: dict[str, SeedChanges] = {holder: {"items": (INFINITY_EDGE_AT_ITS_COMBINE_COST,)}}
    answer = all_game_data(900.0, players=players_with(**changes), current_gold=300.0)
    state = compute_overlay_state(answer, None, gold_tracker=GoldTracker())
    gold_by_champion = {card.champion_name: card.gold for card in state.players}
    assert gold_by_champion["Ahri"] is None
    assert list(gold_by_champion.values()) == [None] * len(DEFAULT_PLAYERS)
    assert state.team_gold is None
    # The win chance, shown only with the experimental estimates on, is then given no gold lead.
    assert state.win_chance is not None
    assert [reason.label for reason in state.win_chance.reasons if "gold" in reason.label] == []


def test_without_the_item_catalog_the_starting_gold_is_shown_while_nobody_holds_an_item() -> None:
    # No inventory, so nothing to price: no number here rests on the catalog.
    state = compute_overlay_state(all_game_data(60.0), None, gold_tracker=GoldTracker())
    gold_by_champion = {card.champion_name: card.gold for card in state.players}
    assert len(gold_by_champion) == len(DEFAULT_PLAYERS)
    assert all(gold is not None for gold in gold_by_champion.values())
    assert gold_by_champion["Ahri"] == GoldEstimate(
        source="exact", total_gold=500, unspent_gold=500, band_gold=0, unspent_band_gold=0
    )
    assert state.team_gold is not None


def test_the_gold_is_shown_at_the_catalogs_prices_once_it_has_come() -> None:
    tracker = GoldTracker()
    holding = players_with(Ahri={"items": (INFINITY_EDGE_AT_ITS_COMBINE_COST,)})
    compute_overlay_state(
        all_game_data(900.0, players=holding, current_gold=300.0), None, gold_tracker=tracker
    )
    state = compute_overlay_state(
        all_game_data(900.5, players=holding, current_gold=300.0), CATALOG, gold_tracker=tracker
    )
    gold_by_champion = {card.champion_name: card.gold for card in state.players}
    assert len(gold_by_champion) == len(DEFAULT_PLAYERS)
    assert all(gold is not None for gold in gold_by_champion.values())
    assert gold_by_champion["Ahri"] == GoldEstimate(
        source="exact", total_gold=300 + 3400, unspent_gold=300, band_gold=0, unspent_band_gold=0
    )
    assert state.team_gold is not None


def test_the_gold_is_followed_while_it_is_not_shown() -> None:
    # Ahri drinks a potion before the catalog comes: 50 gold she earned and spent, which only a
    # tracker that saw her hold it can know of.
    tracker = GoldTracker()
    with_a_potion = players_with(Ahri={"items": (INFINITY_EDGE_AT_ITS_COMBINE_COST, HEALTH_POTION)})
    potion_drunk = players_with(Ahri={"items": (INFINITY_EDGE_AT_ITS_COMBINE_COST,)})
    for game_time_seconds, players in ((900.0, with_a_potion), (930.0, potion_drunk)):
        compute_overlay_state(
            all_game_data(game_time_seconds, players=players, current_gold=300.0),
            None,
            gold_tracker=tracker,
        )
    state = compute_overlay_state(
        all_game_data(930.5, players=potion_drunk, current_gold=300.0),
        CATALOG,
        gold_tracker=tracker,
    )
    ahri_gold = next(card.gold for card in state.players if card.champion_name == "Ahri")
    assert ahri_gold is not None
    assert (ahri_gold.total_gold, ahri_gold.unspent_gold) == (300 + 3400 + 50, 300)
