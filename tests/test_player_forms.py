"""A player stays the player they are while the scoreboard shows them in another champion's form.

What the forms look like comes from the recorded games. Viego is given the champion he possesses
and that champion's items, which the scoreboard goes on showing after he let go until he is next in
sight (13 to 55 seconds in the Draft Pick of 2026-10-29T20-04-25Z); Neeko the teammate she looks
like, or "Red_Minion_Wizard" with the minion's level; Gnar "GnarBig".

The last three tests pin what those games show besides, on answers named as the game names players
(`named_as_the_game_names`): the player on this machine in a form beside the champion they took it
from, a kill the feed gives to a player in a form (by their own name in 83 of 83), and a scoreboard
in another order (the player on this machine moves from the top to their place in 21 games).
"""

import dataclasses
import datetime
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import (
    ACTIVE_PLAYER_INDEX,
    DEFAULT_PLAYERS,
    ORDER,
    PlayerSeed,
    all_game_data,
    champion_kill_event,
    game_start_event,
    named_as_the_game_names,
)
from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import GameApiClient
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.gold import GoldTracker, player_key
from leagueasymode.overlay_state import PlayerCard, RankedStanding
from leagueasymode.patch_data import CatalogItem, ItemCatalog
from leagueasymode.player_forms import PlayerFormTracker
from leagueasymode.player_intel import GamePlayerRecord, PlayerRecord
from leagueasymode.recording.writer import RecordingWriter
from leagueasymode.scoring import read_recorded_game
from leagueasymode.tuning import Tuning

LONG_SWORD: Final = (1036, "Long Sword", 350)
CLOAK: Final = (1018, "Cloak of Agility", 600)
INFINITY_EDGE: Final = (3031, "Infinity Edge", 3500)
CATALOG: Final = ItemCatalog(
    [
        CatalogItem.model_validate({"id": 1036, "name": "Long Sword", "priceTotal": 350}),
        CatalogItem.model_validate({"id": 1018, "name": "Cloak of Agility", "priceTotal": 600}),
        CatalogItem.model_validate(
            {"id": 3031, "name": "Infinity Edge", "priceTotal": 3500, "from": [1036, 1018]}
        ),
    ]
)
VI_PLACE: Final = 6
ZED_PLACE: Final = 7
CAITLYN_PLACE: Final = 8


def with_player(
    place: int, players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS, **changes: object
) -> tuple[PlayerSeed, ...]:
    """The players, the one at a place of the scoreboard changed."""
    return tuple(
        dataclasses.replace(seed, **changes) if index == place else seed  # type: ignore[arg-type]  # a seed's own fields
        for index, seed in enumerate(players)
    )


def answer(players: tuple[PlayerSeed, ...], game_time_seconds: float = 600.0) -> GameSnapshot:
    return GameSnapshot.model_validate(all_game_data(game_time_seconds, players=players))


def with_names_hidden(payload: JsonValue, shown_names: tuple[str, ...]) -> JsonValue:
    """The answer as the game gives it, everyone hidden behind the name of their own champion."""
    assert isinstance(payload, dict)
    players = payload["allPlayers"]
    assert isinstance(players, list)
    hidden_players: list[JsonValue] = []
    for player, shown_name in zip(players, shown_names, strict=True):
        assert isinstance(player, dict)
        hidden_players.append(
            {**player, "riotId": "#", "riotIdGameName": "", "summonerName": shown_name}
        )
    return {**payload, "allPlayers": hidden_players}


def item_ids(snapshot: GameSnapshot, place: int) -> list[int]:
    return [item.item_id for item in snapshot.players[place].items]


def test_an_answer_with_everyone_on_their_own_champion_is_left_as_it_is() -> None:
    forms = PlayerFormTracker()
    for game_time_seconds in (0.5, 600.0):
        snapshot = answer(DEFAULT_PLAYERS, game_time_seconds)
        assert forms.in_own_forms(snapshot) is snapshot


def test_a_viego_keeps_his_champion_and_items_while_he_possesses_another() -> None:
    forms = PlayerFormTracker()
    own_items = (LONG_SWORD,)
    copied_items = (INFINITY_EDGE, CLOAK)
    viego = with_player(VI_PLACE, champion_name="Viego", items=own_items)
    as_garen = with_player(VI_PLACE, viego, champion_name="Garen", items=copied_items)
    let_go_unseen = with_player(VI_PLACE, viego, items=copied_items)
    seen_again = with_player(VI_PLACE, viego, items=(LONG_SWORD, CLOAK))
    shown: list[tuple[str, tuple[str, str], list[int]]] = []
    for players in (viego, as_garen, as_garen, let_go_unseen, as_garen, let_go_unseen, seen_again):
        snapshot = forms.in_own_forms(answer(players))
        player = snapshot.players[VI_PLACE]
        shown.append((player.champion_name, player_key(player), item_ids(snapshot, VI_PLACE)))
    as_himself = ("Viego", ("CHAOS", "viego"), [1036])
    assert shown == [as_himself] * 6 + [("Viego", ("CHAOS", "viego"), [1036, 1018])]


def test_a_neeko_disguised_as_a_minion_keeps_her_level_and_shows_what_she_buys() -> None:
    forms = PlayerFormTracker()
    neeko = with_player(VI_PLACE, champion_name="Neeko", level=8)
    as_a_minion = with_player(
        VI_PLACE, neeko, champion_name="Red_Minion_Wizard", level=3, items=(LONG_SWORD,)
    )
    herself_again = with_player(VI_PLACE, neeko, level=9, items=(LONG_SWORD,))
    snapshots = [
        forms.in_own_forms(answer(players)) for players in (neeko, as_a_minion, herself_again)
    ]
    assert [snapshot.players[VI_PLACE].champion_alias() for snapshot in snapshots] == ["Neeko"] * 3
    assert [snapshot.players[VI_PLACE].level for snapshot in snapshots] == [8, 8, 9]
    assert [item_ids(snapshot, VI_PLACE) for snapshot in snapshots] == [[], [1036], [1036]]


def test_a_neeko_listed_before_the_teammate_she_looks_like_leaves_them_their_key() -> None:
    forms = PlayerFormTracker()
    neeko = with_player(ZED_PLACE, champion_name="Neeko")
    forms.in_own_forms(answer(neeko))
    as_caitlyn = answer(with_player(ZED_PLACE, neeko, champion_name="Caitlyn"))
    # The answer read on its own takes the first of the two for the real one.
    assert player_key(as_caitlyn.players[CAITLYN_PLACE]) == ("CHAOS", "caitlyn#2")
    snapshot = forms.in_own_forms(as_caitlyn)
    assert player_key(snapshot.players[ZED_PLACE]) == ("CHAOS", "neeko")
    assert player_key(snapshot.players[CAITLYN_PLACE]) == ("CHAOS", "caitlyn")
    # The names of the feed lead to the players as they are, too.
    shadow_step = snapshot.player_named(DEFAULT_PLAYERS[ZED_PLACE].riot_id)
    assert shadow_step is not None
    assert player_key(shadow_step) == ("CHAOS", "neeko")


def test_two_hidden_players_on_one_champion_keep_their_own_items() -> None:
    # One for All: the game gives both the same names, so their order tells them apart.
    forms = PlayerFormTracker()
    names = tuple("Viego" if seed.team == "CHAOS" else "Garen" for seed in DEFAULT_PLAYERS)

    def snapshot_of(
        second_champion: str, second_items: tuple[tuple[int, str, int], ...]
    ) -> GameSnapshot:
        players = tuple(
            dataclasses.replace(seed, champion_name=name, items=(LONG_SWORD,))
            for seed, name in zip(DEFAULT_PLAYERS, names, strict=True)
        )
        changed = with_player(VI_PLACE, players, champion_name=second_champion, items=second_items)
        payload = with_names_hidden(all_game_data(600.0, players=changed), names)
        return forms.in_own_forms(GameSnapshot.model_validate(payload))

    snapshot_of("Viego", (CLOAK,))
    snapshot = snapshot_of("Garen", (INFINITY_EDGE,))
    keys = [player_key(player) for player in snapshot.players[5:]]
    assert keys == [
        ("CHAOS", "viego"),
        *(("CHAOS", f"viego#{place}") for place in range(2, 6)),
    ]
    assert [item_ids(snapshot, place) for place in range(5, 8)] == [[1036], [1018], [1036]]


def test_a_form_the_overlay_first_saw_a_player_in_gives_way_to_their_own_champion() -> None:
    # The overlay started while Viego was someone else; the game hides him behind his own name.
    forms = PlayerFormTracker()
    names = tuple(
        "Viego" if index == VI_PLACE else seed.champion_name
        for index, seed in enumerate(DEFAULT_PLAYERS)
    )
    aliases: list[str] = []
    for champion_name in ("Garen", "Viego", "Garen"):
        players = with_player(VI_PLACE, champion_name=champion_name)
        payload = with_names_hidden(all_game_data(600.0, players=players), names)
        snapshot = forms.in_own_forms(GameSnapshot.model_validate(payload))
        aliases.append(snapshot.players[VI_PLACE].champion_alias())
    assert aliases == ["Garen", "Viego", "Viego"]


def aliases_shown(
    shown_champions: list[tuple[float, str]], *, place: int = VI_PLACE
) -> list[tuple[float, str]]:
    """The champion a player whose own name shows is given, at each time they are shown on one."""
    forms = PlayerFormTracker()
    return [
        (
            game_time_seconds,
            forms.in_own_forms(
                answer(with_player(place, champion_name=champion_name), game_time_seconds)
            )
            .players[place]
            .champion_alias(),
        )
        for game_time_seconds, champion_name in shown_champions
    ]


def test_a_named_player_first_seen_in_another_form_mid_game_gets_their_own_champion_back() -> None:
    # The overlay started while the owner's Viego was someone else. Their own name shows, so only
    # time tells: no form of the recorded games lasted longer than 24 seconds.
    before = [(600.0, "Garen"), (605.0, "Garen"), (610.0, "Viego"), (630.0, "Viego")]
    after = [(650.0, "Viego"), (655.0, "Ahri"), (679.0, "Ahri"), (679.5, "Viego")]
    assert aliases_shown([*before, *after]) == [
        *((game_time_seconds, "Garen") for game_time_seconds, _ in before),
        *((game_time_seconds, "Viego") for game_time_seconds, _ in after),
    ]


def test_a_named_player_first_seen_mid_game_as_themselves_stays_so_through_their_forms() -> None:
    shown = [(600.0, "Viego")]
    for start_seconds, form in ((610.0, "Garen"), (640.0, "Ahri"), (670.0, "Garen")):
        shown.extend((start_seconds + step, form) for step in (0.0, 12.0, 24.0))
        shown.append((start_seconds + 25.0, "Viego"))
    assert {alias for _, alias in aliases_shown(shown)} == {"Viego"}


@pytest.mark.parametrize("disguise", ["Caitlyn", "Red_Minion_Wizard"])
def test_a_named_neeko_first_seen_mid_game_as_herself_stays_so_in_a_long_disguise(
    disguise: str,
) -> None:
    # As her teammate Caitlyn, or as a minion, for as long as nothing breaks it.
    shown = [
        (600.0, "Neeko"),
        *((610.0 + step, disguise) for step in range(0, 90, 2)),
        (700.0, "Neeko"),
    ]
    assert {alias for _, alias in aliases_shown(shown)} == {"Neeko"}


def test_time_in_which_the_game_did_not_answer_does_not_make_a_form_a_champion() -> None:
    # Two short possessions of one champion, before and after the game was silent for 45 seconds.
    shown = [
        (600.0, "Viego"),
        *((620.0 + step, "Garen") for step in range(5)),
        *((670.0 + step, "Garen") for step in range(5)),
        (675.0, "Viego"),
    ]
    assert {alias for _, alias in aliases_shown(shown)} == {"Viego"}


def test_a_player_seen_from_the_games_start_keeps_their_champion_in_any_form_however_long() -> None:
    # A Neeko walks about as a teammate for as long as nothing breaks the disguise.
    shown = [(0.5, "Neeko"), *((300.0 + step, "Garen") for step in range(0, 200, 10))]
    assert {alias for _, alias in aliases_shown(shown)} == {"Neeko"}


class ScriptedGame(GameApiClient):
    """The game's API, answering from a list."""

    def __init__(self, answers: list[JsonValue]) -> None:
        self.answers: Final = answers
        self.last_no_answer = None

    async def fetch_all_game_data(self) -> JsonValue | None:
        return self.answers.pop(0) if self.answers else None


def records_by_place(
    own_players: tuple[PlayerSeed, ...],
) -> dict[tuple[str, str], GamePlayerRecord]:
    """A record for each player: ranked, with as many points as their place among the players."""
    return {
        (seed.team, seed.champion_name.lower()): GamePlayerRecord(
            champion_id=1,
            record=PlayerRecord(
                ranked=RankedStanding(
                    queue="solo",
                    tier="GOLD",
                    division="II",
                    league_points=place,
                    wins=1,
                    losses=1,
                ),
                recent_games=(),
            ),
        )
        for place, seed in enumerate(own_players)
    }


async def cards_of_each_answer(
    answers: list[JsonValue], own_players: tuple[PlayerSeed, ...]
) -> list[dict[str, PlayerCard]]:
    """The cards of each answer by champion, from an engine that has the patch's data, and each
    player's record from the second answer on: ranked, with as many points as their place."""
    engine = OverlayEngine(ScriptedGame(list(answers)), poll_interval_seconds=0.5)
    engine._item_catalog = CATALOG
    engine._patch_stats = fixture_patch_stats()
    cards: list[dict[str, PlayerCard]] = []
    for _ in answers:
        await engine._take_one_answer()
        engine._player_records = records_by_place(own_players)
        cards.append({card.champion_name: card for card in engine.current_state.players})
    return cards


def points_shown(card: PlayerCard) -> int | None:
    return card.intel.ranked.league_points if card.intel and card.intel.ranked else None


async def test_everyone_keeps_their_own_card_while_a_neeko_looks_like_a_teammate() -> None:
    neeko = with_player(ZED_PLACE, champion_name="Neeko", creep_score=90)
    as_caitlyn = with_player(ZED_PLACE, neeko, champion_name="Caitlyn")
    answers = [
        all_game_data(game_time_seconds, players=players)
        for game_time_seconds, players in (
            (600.0, neeko),
            (600.5, neeko),
            (601.0, as_caitlyn),
            (601.5, neeko),
        )
    ]
    _, before, disguised, after = await cards_of_each_answer(answers, neeko)
    for cards in (before, disguised, after):
        assert len(cards) == len(DEFAULT_PLAYERS)
        assert points_shown(cards["Neeko"]) == ZED_PLACE
        assert points_shown(cards["Caitlyn"]) == CAITLYN_PLACE
        for champion_name in ("Neeko", "Caitlyn"):
            gold, gold_before = cards[champion_name].gold, before[champion_name].gold
            assert gold is not None and gold_before is not None
            assert 0 <= gold.total_gold - gold_before.total_gold <= 10


async def test_a_possessed_champions_items_are_no_shopping_of_viegos() -> None:
    viego = with_player(VI_PLACE, champion_name="Viego", items=(LONG_SWORD,))
    as_garen = with_player(
        VI_PLACE, viego, champion_name="Garen", items=(INFINITY_EDGE, CLOAK, CLOAK)
    )
    let_go_unseen = with_player(VI_PLACE, viego, items=(INFINITY_EDGE, CLOAK, CLOAK))
    engine = OverlayEngine(
        ScriptedGame(
            [
                all_game_data(600.0 + index, players=players)
                for index, players in enumerate(
                    (viego, viego, as_garen, as_garen, let_go_unseen, let_go_unseen, viego)
                )
            ]
        ),
        poll_interval_seconds=0.5,
    )
    engine._item_catalog = CATALOG
    for _ in range(7):
        await engine._take_one_answer()
        card = next(card for card in engine.current_state.players if card.champion_name == "Viego")
        assert (card.item_gold, card.finished_item_names, card.last_back) == (350, [], None)
        assert not any("Viego" in callout.text for callout in engine.current_state.callouts)


async def test_a_gnar_in_his_other_form_can_be_marked_and_keeps_his_mark() -> None:
    gnar = with_player(ZED_PLACE, champion_name="Gnar")
    mega_gnar = with_player(ZED_PLACE, gnar, champion_name="GnarBig")
    engine = OverlayEngine(
        ScriptedGame(
            [
                all_game_data(600.0 + index, players=players)
                for index, players in enumerate((gnar, mega_gnar, gnar))
            ]
        ),
        poll_interval_seconds=0.5,
    )
    engine._patch_stats = fixture_patch_stats()
    await engine._take_one_answer()
    await engine._take_one_answer()
    timer = engine.mark_cooldown(3, "flash")
    assert timer is not None
    assert timer.champion_name == "Gnar"
    await engine._take_one_answer()
    assert [timer.champion_name for timer in engine.current_state.cooldowns] == ["Gnar"]


def test_a_recorded_game_is_scored_on_the_champions_they_play(tmp_path: Path) -> None:
    # Against the match timeline, whose players are on their own champions, as the engine reads it.
    viego = with_player(VI_PLACE, champion_name="Viego")
    as_garen = with_player(VI_PLACE, viego, champion_name="Garen")
    writer = RecordingWriter(tmp_path / "game.jsonl", keyframe_interval_seconds=60.0)
    writer.write_started(
        started_at=datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC),
        recorder_version="test",
        poll_interval_seconds=0.5,
    )
    for minute, players in enumerate((viego, as_garen, viego)):
        writer.write_snapshot(
            received_at_seconds=minute * 60.0,
            payload=all_game_data(minute * 60.0, players=players),
        )
    writer.write_ended(received_at_seconds=130.0, reason="game ended")
    game = read_recorded_game(writer.close(), Tuning())
    assert [snapshot.players[VI_PLACE].champion_alias() for snapshot in game.minute_snapshots] == [
        "Viego"
    ] * 3
    assert all(
        ("CHAOS", "viego") in gold_estimates
        for gold_estimates in game.minute_gold_estimates.values()
    )


async def test_you_stay_you_on_your_own_champion_through_a_form() -> None:
    # You play Viego and possess the enemy's Darius, who stays on the scoreboard beside you.
    viego = with_player(ACTIVE_PLAYER_INDEX, champion_name="Viego")
    as_darius = with_player(ACTIVE_PLAYER_INDEX, viego, champion_name="Darius")
    own_names = tuple(seed.champion_name for seed in viego)
    answers = [
        named_as_the_game_names(all_game_data(600.0 + index / 2, players=players), own_names)
        for index, players in enumerate((viego, as_darius, as_darius, viego))
    ]
    engine = OverlayEngine(ScriptedGame(list(answers)), poll_interval_seconds=0.5)
    own_cards = sorted(
        ("ally" if seed.team == ORDER else "enemy", seed.champion_name) for seed in viego
    )
    for _ in answers:
        await engine._take_one_answer()
        cards = engine.current_state.players
        assert [card.champion_name for card in cards if card.is_you] == ["Viego"]
        assert sorted((card.side, card.champion_name) for card in cards) == own_cards


def test_a_kill_by_a_player_in_another_form_is_theirs() -> None:
    # The enemy's Viego kills your Garen while the scoreboard shows him as a Garen too. The feed
    # names him by his own champion, as it did every player in another form in the recorded games.
    viego = with_player(VI_PLACE, champion_name="Viego")
    as_garen = with_player(VI_PLACE, viego, champion_name="Garen")
    own_names = tuple(seed.champion_name for seed in viego)
    kill = champion_kill_event(1, 601.0, "Viego", "Garen", [])
    forms = PlayerFormTracker()
    gold_tracker = GoldTracker()
    before = forms.in_own_forms(
        GameSnapshot.model_validate(
            named_as_the_game_names(all_game_data(600.0, players=viego), own_names)
        )
    )
    gold_before = gold_tracker.update(before, None)
    after = forms.in_own_forms(
        GameSnapshot.model_validate(
            named_as_the_game_names(
                all_game_data(601.5, [game_start_event(), kill], players=as_garen), own_names
            )
        )
    )
    gold_after = gold_tracker.update(after, None)
    killer = after.player_named("Viego")
    assert killer is not None
    assert player_key(killer) == ("CHAOS", "viego")
    # Nobody is kept under the form's champion, and the kill's gold is the killer's alone.
    assert set(gold_after) == {(seed.team, seed.champion_name.lower()) for seed in viego}
    paid_for_the_kill = [
        key
        for key, estimate in gold_after.items()
        if estimate.total_gold - gold_before[key].total_gold >= 300
    ]
    assert paid_for_the_kill == [("CHAOS", "viego")]


async def test_another_order_of_the_scoreboard_keeps_marks_and_records() -> None:
    # An ARAM, as the recorded ones begin: you at the top of the list, then in your place. Then
    # the enemies in another order, which no recorded game had.
    seeds = tuple(
        dataclasses.replace(seed, position="", summoner_spells=("Flash", "Mark"))
        for seed in DEFAULT_PLAYERS
    )
    you = seeds[ACTIVE_PLAYER_INDEX]
    you_first = (you, *seeds[:ACTIVE_PLAYER_INDEX], *seeds[ACTIVE_PLAYER_INDEX + 1 :])
    enemies_turned = (*seeds[:5], *reversed(seeds[5:]))
    answers = [
        named_as_the_game_names(
            all_game_data(
                600.0 + index / 2,
                players=players,
                active_player_index=players.index(you),
                map_number=12,
                game_mode="KIWI",
            )
        )
        for index, players in enumerate((you_first, seeds, enemies_turned))
    ]
    engine = OverlayEngine(ScriptedGame(list(answers)), poll_interval_seconds=0.5)
    engine._patch_stats = fixture_patch_stats()
    await engine._take_one_answer()
    trackers = engine._trackers
    engine._player_records = records_by_place(seeds)
    timer = engine.mark_cooldown(1, "flash")
    assert timer is not None
    assert timer.champion_name == "Darius"
    for _ in answers[1:]:
        await engine._take_one_answer()
        state = engine.current_state
        assert [card.champion_name for card in state.players if card.is_you] == ["Ahri"]
        # The mark stays on the enemy it was set on, and everyone keeps their own record.
        assert [running.champion_name for running in state.cooldowns] == ["Darius"]
        assert {card.champion_name: points_shown(card) for card in state.players} == {
            seed.champion_name: place for place, seed in enumerate(seeds)
        }
    # One game throughout: what the engine follows of it goes on.
    assert engine._trackers is trackers
    # The strip, and so the slot the next mark counts, follows the list.
    enemy_slots = {
        card.champion_name: card.enemy_slot
        for card in engine.current_state.players
        if card.side == "enemy"
    }
    assert enemy_slots == {"Lux": 1, "Caitlyn": 2, "Zed": 3, "Vi": 4, "Darius": 5}
