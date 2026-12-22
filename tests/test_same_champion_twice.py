"""Two players on one champion in one team stay two players (One for All, Practice Tool bots).

A player was known by team and champion alone, so two Zeds on a team shared one gold figure, one
experience estimate and one trip to base. None of the 47 recorded games has such a team; one has a
Neeko who looks like a teammate, who is given back her own champion first (`test_player_forms.py`).
"""

import dataclasses
from typing import Final

from pydantic import JsonValue

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import DEFAULT_PLAYERS, PlayerSeed, all_game_data, champion_kill_event
from leagueasymode.engine import compute_overlay_state
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.backs import BackTracker
from leagueasymode.inference.clues import ClueTracker
from leagueasymode.inference.experience import ExperienceTracker
from leagueasymode.inference.gold import GoldTracker, feed_gold, player_key
from leagueasymode.inference.jungle_path import JunglePathTracker
from leagueasymode.inference.sightings import SightingTracker
from leagueasymode.inference.wards import WardTracker
from leagueasymode.inference.you import YouTracker
from leagueasymode.overlay_state import OverlayState
from leagueasymode.patch_data import CatalogItem, ItemCatalog

LONG_SWORD: Final = (1036, "Long Sword", 350)
CATALOG: Final = ItemCatalog(
    [CatalogItem.model_validate({"id": 1036, "name": "Long Sword", "priceTotal": 350})]
)
FIRST_ZED_KEY: Final = ("CHAOS", "zed")
SECOND_ZED_KEY: Final = ("CHAOS", "zed#2")
SECOND_ZED_NAME: Final = "Second Shadow"


def with_two_zeds(
    first_zed_creep_score: int = 0,
    second_zed_creep_score: int = 0,
    second_zed_items: tuple[tuple[int, str, int], ...] = (),
) -> tuple[PlayerSeed, ...]:
    # Chaos's bottom laner plays Zed too, with a name and a scoreboard line of their own.
    return tuple(
        dataclasses.replace(
            seed,
            champion_name="Zed",
            riot_id_game_name=SECOND_ZED_NAME,
            creep_score=second_zed_creep_score,
            items=second_zed_items,
        )
        if seed.champion_name == "Caitlyn"
        else dataclasses.replace(seed, creep_score=first_zed_creep_score)
        if seed.champion_name == "Zed"
        else seed
        for seed in DEFAULT_PLAYERS
    )


def snapshot_at(
    game_time_seconds: float,
    players: tuple[PlayerSeed, ...],
    events: list[dict[str, JsonValue]] | None = None,
) -> GameSnapshot:
    return GameSnapshot.model_validate(all_game_data(game_time_seconds, events, players=players))


def test_each_of_two_players_on_one_champion_has_a_key_of_their_own() -> None:
    snapshot = snapshot_at(600.0, with_two_zeds())
    keys = [player_key(player) for player in snapshot.players]
    assert len(set(keys)) == 10
    assert (keys[7], keys[8]) == (FIRST_ZED_KEY, SECOND_ZED_KEY)
    # The same champion on the other team, or a team without a double, is keyed as ever.
    assert [player_key(player) for player in snapshot_at(600.0, DEFAULT_PLAYERS).players][7:9] == [
        FIRST_ZED_KEY,
        ("CHAOS", "caitlyn"),
    ]


def test_every_tracker_keeps_the_two_apart() -> None:
    gold_tracker = GoldTracker()
    experience_tracker = ExperienceTracker()
    back_tracker = BackTracker()
    before = snapshot_at(400.0, with_two_zeds(40, 5))
    after = snapshot_at(460.0, with_two_zeds(90, 5, second_zed_items=(LONG_SWORD,)))
    gold_tracker.update(before, CATALOG)
    experience_tracker.update(before)
    back_tracker.update(before, CATALOG)
    gold_estimates = gold_tracker.update(after, CATALOG)
    assert len(gold_estimates) == 10
    # The first Zed has the creeps, the second the sword.
    assert gold_estimates[FIRST_ZED_KEY].total_gold > gold_estimates[SECOND_ZED_KEY].total_gold
    assert len(experience_tracker.update(after)) == 10
    assert set(back_tracker.update(after, CATALOG)) == {SECOND_ZED_KEY}


def test_a_kill_pays_the_one_the_feed_names() -> None:
    kill = champion_kill_event(1, 300.0, SECOND_ZED_NAME, DEFAULT_PLAYERS[0].riot_id_game_name, [])
    paid = feed_gold(snapshot_at(310.0, with_two_zeds(), [kill]))
    assert set(paid) == {SECOND_ZED_KEY}


def test_the_overlay_shows_each_of_the_two_their_own_numbers() -> None:
    gold_tracker = GoldTracker()
    experience_tracker = ExperienceTracker()
    back_tracker = BackTracker()
    clue_tracker = ClueTracker()
    sighting_tracker = SightingTracker()
    jungle_tracker = JunglePathTracker()
    ward_tracker = WardTracker()
    you_tracker = YouTracker()

    def state_of(players: tuple[PlayerSeed, ...], game_time_seconds: float) -> OverlayState:
        return compute_overlay_state(
            all_game_data(game_time_seconds, players=players),
            CATALOG,
            patch_stats=fixture_patch_stats(),
            gold_tracker=gold_tracker,
            experience_tracker=experience_tracker,
            back_tracker=back_tracker,
            clue_tracker=clue_tracker,
            sighting_tracker=sighting_tracker,
            jungle_tracker=jungle_tracker,
            ward_tracker=ward_tracker,
            you_tracker=you_tracker,
        )

    state_of(with_two_zeds(40, 5), 400.0)
    state = state_of(with_two_zeds(90, 5, second_zed_items=(LONG_SWORD,)), 460.0)
    assert len(state.players) == 10
    first_zed, second_zed = (card for card in state.players if card.champion_name == "Zed")
    assert first_zed.gold is not None and second_zed.gold is not None
    assert first_zed.gold.total_gold > second_zed.gold.total_gold
    assert (first_zed.last_back, second_zed.last_back is not None) == (None, True)
    assert (first_zed.item_gold, second_zed.item_gold) == (0, 350)
    # Each can be marked on their own.
    assert {first_zed.enemy_slot, second_zed.enemy_slot} <= {1, 2, 3, 4, 5}
    assert first_zed.enemy_slot != second_zed.enemy_slot
