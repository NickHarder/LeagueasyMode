import dataclasses
from typing import Final, TypedDict

import pytest
from pydantic import JsonValue

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import DEFAULT_PLAYERS, all_game_data
from leagueasymode.data_dragon import PatchStats
from leagueasymode.engine import compute_overlay_state
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.backs import BackTracker
from leagueasymode.inference.callouts import CalloutTracker
from leagueasymode.inference.gold import PlayerKey
from leagueasymode.inference.rift_map import RIFT_MAP, fountain_of, role_point_of
from leagueasymode.overlay_state import BackEstimate, OverlayState, PlayerCard
from leagueasymode.patch_data import CatalogItem, ItemCatalog

ZED: Final = ("CHAOS", "zed")
CAITLYN: Final = ("CHAOS", "caitlyn")
VI_JUNGLER: Final = ("CHAOS", "vi")
LUX: Final = ("CHAOS", "lux")
LONG_SWORD: Final = (1036, "Long Sword", 350)
BF_SWORD: Final = (1038, "B. F. Sword", 1300)
HEALTH_POTION: Final = (2003, "Health Potion", 50)
# What runes give, wherever the player is: the store does not sell them, but the patch prices them.
BISCUIT: Final = (2010, "Total Biscuit", 50)
MAGICAL_FOOTWEAR: Final = (2422, "Magical Footwear", 300)
# The support item and what its quest makes of it: the store sells the first, and the last, for no
# gold, to whoever holds the one before.
WORLD_ATLAS: Final = (3865, "World Atlas", 400)
RUNIC_COMPASS: Final = (3866, "Runic Compass", 400)
BOUNTY_OF_WORLDS: Final = (3867, "Bounty of Worlds", 400)
BLOODSONG: Final = (3877, "Bloodsong", 0)
# The patch's items: a trip to base is read from a rise in an inventory's worth at its prices.
CATALOG: Final = ItemCatalog(
    [
        CatalogItem.model_validate(item)
        for item in list[dict[str, JsonValue]](
            [
                {"id": 1036, "name": "Long Sword", "priceTotal": 350, "to": [3031]},
                {"id": 1038, "name": "B. F. Sword", "priceTotal": 1300, "to": [3031]},
                {"id": 2003, "name": "Health Potion", "priceTotal": 50},
                {"id": 3031, "name": "Infinity Edge", "priceTotal": 3400, "from": [1038, 1036]},
                {"id": 2010, "name": "Total Biscuit", "priceTotal": 50, "inStore": False},
                {"id": 2422, "name": "Magical Footwear", "priceTotal": 300, "inStore": False},
                {"id": 3865, "name": "World Atlas", "priceTotal": 400},
                {"id": 3866, "name": "Runic Compass", "priceTotal": 400, "inStore": False},
                {"id": 3867, "name": "Bounty of Worlds", "priceTotal": 400, "inStore": False},
                {"id": 3877, "name": "Bloodsong", "priceTotal": 400, "from": [3867]},
            ]
        )
    ]
)
# As the scoreboard prices it: a built item's price there is its combine cost alone.
INFINITY_EDGE_AT_ITS_COMBINE_COST: Final = (3031, "Infinity Edge", 725)
# Without the patch's stats, a player moves at 380 a second.
DEFAULT_MOVE_SPEED: Final = 380.0
SHOPPING_SECONDS: Final = 5.0


def walk_home_to(team: str, role: str) -> float:
    return RIFT_MAP.distance(fountain_of(team), role_point_of(team, role))


class SeedChanges(TypedDict, total=False):
    items: tuple[tuple[int, str, int], ...]
    is_dead: bool
    respawn_timer_seconds: float


def observe(
    tracker: BackTracker,
    game_time_seconds: float,
    patch_stats: PatchStats | None = None,
    item_catalog: ItemCatalog | None = CATALOG,
    **changes_by_champion: SeedChanges,
) -> dict[PlayerKey, BackEstimate]:
    players = tuple(
        dataclasses.replace(seed, **changes_by_champion.get(seed.champion_name, {}))
        for seed in DEFAULT_PLAYERS
    )
    snapshot = GameSnapshot.model_validate(all_game_data(game_time_seconds, players=players))
    return tracker.update(snapshot, item_catalog, patch_stats)


def test_without_the_item_catalog_no_trip_is_read_and_its_arrival_is_not_one() -> None:
    # The overlay starts mid-game: the catalog arrives a few answers in. Zed holds an Infinity
    # Edge, 725 by the scoreboard and 3,400 by the catalog.
    tracker = BackTracker()
    holding: SeedChanges = {"items": (INFINITY_EDGE_AT_ITS_COMBINE_COST,)}
    assert observe(tracker, 990.0, item_catalog=None, Zed=holding) == {}
    # A purchase priced by the scoreboard is not read as a trip.
    with_a_sword: SeedChanges = {"items": (INFINITY_EDGE_AT_ITS_COMBINE_COST, LONG_SWORD)}
    assert observe(tracker, 1000.0, item_catalog=None, Zed=with_a_sword) == {}
    # The catalog arrives: every inventory is worth more at once, and nobody went back.
    assert observe(tracker, 1000.5, Zed=with_a_sword) == {}
    assert observe(tracker, 1001.0, Zed=with_a_sword) == {}
    # From then on a purchase is a trip.
    with_two_swords: SeedChanges = {
        "items": (INFINITY_EDGE_AT_ITS_COMBINE_COST, LONG_SWORD, BF_SWORD)
    }
    assert set(observe(tracker, 1100.0, Zed=with_two_swords)) == {ZED}


def test_what_a_rune_gives_is_no_trip_to_base() -> None:
    tracker = BackTracker()
    assert observe(tracker, 119.5, Zed={"items": (LONG_SWORD,)}) == {}
    # Biscuits come at 2:00, 4:00 and 6:00, the footwear by 12:00, in lane as in base.
    assert observe(tracker, 120.0, Zed={"items": (LONG_SWORD, BISCUIT)}) == {}
    assert observe(tracker, 600.0, Zed={"items": (LONG_SWORD, MAGICAL_FOOTWEAR)}) == {}
    # A purchase beside them is one.
    bought = observe(tracker, 700.0, Zed={"items": (LONG_SWORD, MAGICAL_FOOTWEAR, BF_SWORD)})
    assert bought[ZED].shopped_at_game_time_seconds == 700.0


def test_the_support_items_free_upgrades_are_no_trip_to_base() -> None:
    tracker = BackTracker()
    for game_time_seconds, support_item in (
        (300.0, WORLD_ATLAS),
        (400.0, RUNIC_COMPASS),
        (548.0, BOUNTY_OF_WORLDS),
        (555.0, BLOODSONG),
    ):
        assert observe(tracker, game_time_seconds, Lux={"items": (support_item,)}) == {}
    # What they buy beside it is one.
    assert set(observe(tracker, 700.0, Lux={"items": (BLOODSONG, LONG_SWORD)})) == {LUX}


def test_a_purchase_while_alive_is_a_back() -> None:
    tracker = BackTracker()
    assert observe(tracker, 400.0) == {}
    zed = observe(tracker, 460.0, Zed={"items": (LONG_SWORD,)})[ZED]
    assert zed.shopped_at_game_time_seconds == 460.0
    # The walk along the map from their fountain to their mid outer turret.
    assert zed.returns_at_game_time_seconds == pytest.approx(
        460.0 + SHOPPING_SECONDS + walk_home_to("CHAOS", "MIDDLE") / DEFAULT_MOVE_SPEED
    )


def test_shopping_at_the_start_is_not_a_back() -> None:
    tracker = BackTracker()
    observe(tracker, 5.0)
    assert observe(tracker, 20.0, Zed={"items": (LONG_SWORD,)}) == {}


def test_shopping_while_dead_is_not_a_back() -> None:
    tracker = BackTracker()
    observe(tracker, 400.0, Zed={"is_dead": True, "respawn_timer_seconds": 20.0})
    dead_and_shopping = SeedChanges(items=(LONG_SWORD,), is_dead=True, respawn_timer_seconds=10.0)
    assert observe(tracker, 410.0, Zed=dead_and_shopping) == {}


def test_shopping_right_after_respawning_is_not_a_back() -> None:
    tracker = BackTracker()
    observe(tracker, 400.0, Zed={"is_dead": True, "respawn_timer_seconds": 20.0})
    observe(tracker, 420.0)
    assert observe(tracker, 425.0, Zed={"items": (LONG_SWORD,)}) == {}
    # Once they have been alive a while, a purchase is a back again.
    assert ZED in observe(tracker, 600.0, Zed={"items": (LONG_SWORD, BF_SWORD)})


def test_one_trip_is_one_back_and_the_next_trip_another() -> None:
    tracker = BackTracker()
    observe(tracker, 400.0)
    observe(tracker, 460.0, Zed={"items": (LONG_SWORD,)})
    same_trip = observe(tracker, 465.0, Zed={"items": (LONG_SWORD, HEALTH_POTION)})
    assert same_trip[ZED].shopped_at_game_time_seconds == 460.0
    next_trip = observe(tracker, 700.0, Zed={"items": (LONG_SWORD, HEALTH_POTION, BF_SWORD)})
    assert next_trip[ZED].shopped_at_game_time_seconds == 700.0


def test_a_potion_drunk_is_not_a_back() -> None:
    tracker = BackTracker()
    observe(tracker, 400.0, Zed={"items": (HEALTH_POTION,)})
    assert observe(tracker, 460.0) == {}


def test_the_way_back_depends_on_where_they_play() -> None:
    tracker = BackTracker()
    observe(tracker, 400.0)
    backs = observe(tracker, 460.0, Caitlyn={"items": (LONG_SWORD,)}, Vi={"items": (LONG_SWORD,)})
    assert backs[CAITLYN].returns_at_game_time_seconds == pytest.approx(
        460.0 + SHOPPING_SECONDS + walk_home_to("CHAOS", "BOTTOM") / DEFAULT_MOVE_SPEED
    )
    assert backs[VI_JUNGLER].returns_at_game_time_seconds == pytest.approx(
        460.0 + SHOPPING_SECONDS + walk_home_to("CHAOS", "JUNGLE") / DEFAULT_MOVE_SPEED
    )


def test_the_way_back_is_at_their_estimated_move_speed() -> None:
    tracker = BackTracker()
    observe(tracker, 400.0, fixture_patch_stats())
    zed = observe(tracker, 460.0, fixture_patch_stats(), Zed={"items": (LONG_SWORD,)})[ZED]
    assert zed.returns_at_game_time_seconds == pytest.approx(
        460.0 + SHOPPING_SECONDS + walk_home_to("CHAOS", "MIDDLE") / 345
    )


def test_a_new_game_starts_the_tracker_over() -> None:
    tracker = BackTracker()
    observe(tracker, 400.0)
    observe(tracker, 460.0, Zed={"items": (LONG_SWORD,)})
    assert observe(tracker, 10.0) == {}


def test_the_overlay_shows_each_players_last_back() -> None:
    tracker = BackTracker()
    compute_overlay_state(all_game_data(400.0), CATALOG, back_tracker=tracker)
    players = tuple(
        dataclasses.replace(seed, items=(LONG_SWORD,)) if seed.champion_name == "Zed" else seed
        for seed in DEFAULT_PLAYERS
    )
    state = compute_overlay_state(
        all_game_data(460.0, players=players), CATALOG, back_tracker=tracker
    )
    last_backs = {card.champion_name: card.last_back for card in state.players}
    assert last_backs["Zed"] is not None
    assert last_backs["Caitlyn"] is None


def jungler_card(last_back: BackEstimate | None) -> PlayerCard:
    return PlayerCard(
        champion_name="Vi",
        side="enemy",
        position="JUNGLE",
        role="JUNGLE",
        role_confidence="given",
        level=7,
        is_dead=False,
        respawns_at_game_time_seconds=None,
        last_back=last_back,
    )


def state_with(game_time_seconds: float, card: PlayerCard) -> OverlayState:
    return OverlayState(is_game_running=True, game_time_seconds=game_time_seconds, players=[card])


def test_the_enemy_junglers_back_is_called_out() -> None:
    callouts = CalloutTracker()
    assert callouts.update(state_with(459.0, jungler_card(None))) == []
    back = BackEstimate(shopped_at_game_time_seconds=460.0, returns_at_game_time_seconds=479.5)
    made = callouts.update(state_with(460.0, jungler_card(back)))
    assert [(callout.kind, callout.text) for callout in made] == [
        ("went_back", "Vi went back: in the jungle again in ~0:20")
    ]


def test_a_back_already_made_when_the_overlay_starts_is_not_called_out() -> None:
    callouts = CalloutTracker()
    back = BackEstimate(shopped_at_game_time_seconds=460.0, returns_at_game_time_seconds=479.5)
    assert callouts.update(state_with(470.0, jungler_card(back))) == []
    assert callouts.update(state_with(471.0, jungler_card(back))) == []
