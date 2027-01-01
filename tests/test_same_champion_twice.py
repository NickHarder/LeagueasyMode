"""Two players on one champion in one team stay two players (One for All, Practice Tool bots).

A player was known by team and champion alone, so two Zeds on a team shared one gold figure, one
experience estimate and one trip to base. None of the 47 recorded games has such a team; one has a
Neeko who looks like a teammate, who is given back her own champion first (`test_player_forms.py`).

An enemy on the champion you play is not you either. The game gives every player their champion's
name as their summoner name, the player on this machine too, so that name fits both; only your own
line of the scoreboard bears your Riot ID. No recorded game has the same champion on both teams.
"""

import asyncio
import dataclasses
from collections.abc import Awaitable, Callable
from typing import Final

import aiohttp
from aiohttp import web
from pydantic import JsonValue

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import (
    ACTIVE_PLAYER_INDEX,
    CHAMPION_IDS,
    DEFAULT_PLAYERS,
    HIDDEN_RIOT_ID,
    PlayerSeed,
    all_game_data,
    champion_kill_event,
    champion_summary,
    gameflow_session,
    named_as_the_game_names,
    puuid_of,
    ranked_stats,
)
from leagueasymode.engine import OverlayEngine, compute_overlay_state
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.backs import BackTracker
from leagueasymode.inference.clues import ClueTracker
from leagueasymode.inference.experience import ExperienceTracker
from leagueasymode.inference.gold import GoldTracker, feed_gold, player_key
from leagueasymode.inference.jungle_path import JunglePathTracker
from leagueasymode.inference.sightings import SightingTracker
from leagueasymode.inference.wards import WardTracker
from leagueasymode.inference.you import YouTracker
from leagueasymode.league_client import LeagueClient
from leagueasymode.overlay_state import OverlayState, RankedStanding
from leagueasymode.patch_data import ITEMS_PATH, CatalogItem, ItemCatalog
from leagueasymode.player_intel import (
    GamePlayerRecord,
    PlayerRecord,
    load_player_records,
    recorded_player_records,
)
from local_servers import serve
from test_engine_gaps import ScriptedGame
from test_player_intel import fake_league_client

LONG_SWORD: Final = (1036, "Long Sword", 350)
CATALOG: Final = ItemCatalog(
    [CatalogItem.model_validate({"id": 1036, "name": "Long Sword", "priceTotal": 350})]
)
FIRST_ZED_KEY: Final = ("CHAOS", "zed")
SECOND_ZED_KEY: Final = ("CHAOS", "zed#2")
SECOND_ZED_NAME: Final = "Second Shadow"
ENEMY_TOP_PLACE: Final = 5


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


async def test_the_client_cannot_say_whose_record_is_whose_so_neither_has_one() -> None:
    # The client lists each player's champion and account, and nothing the scoreboard has too.
    players = tuple(
        # The other team's one Zed is nobody's double.
        dataclasses.replace(seed, champion_name="Zed") if seed.champion_name == "Ahri" else seed
        for seed in with_two_zeds()
    )
    client_resources: dict[str, JsonValue] = {
        "/lol-gameflow/v1/session": gameflow_session(players=players),
        "/lol-game-data/assets/v1/champion-summary.json": champion_summary(),
        **{
            f"/lol-ranked/v1/ranked-stats/{puuid_of(seed)}": ranked_stats("GOLD", "I", 75, 20, 18)
            for seed in players
        },
    }
    everyone_else = {
        (seed.team, seed.champion_name.lower())
        for seed in players
        if (seed.team, seed.champion_name) != ("CHAOS", "Zed")
    }
    assert len(everyone_else) == 8
    assert set(recorded_player_records(client_resources)) == everyone_else
    async with (
        serve(fake_league_client([], set(), players=players)) as client_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, client_url, password="", tls_context=None)
        assert set(await load_player_records(client, {}, pause_seconds=0.0)) == everyone_else


def test_a_bot_on_a_teammates_champion_leaves_neither_a_record() -> None:
    # The client's list leaves the bots out: only the scoreboard says that there are two Zeds.
    record = GamePlayerRecord(
        champion_id=CHAMPION_IDS["Zed"],
        record=PlayerRecord(
            ranked=RankedStanding(
                queue="solo", tier="GOLD", division="I", league_points=75, wins=20, losses=18
            ),
            recent_games=(),
        ),
    )
    records = {FIRST_ZED_KEY: record, ("CHAOS", "vi"): record}
    state = compute_overlay_state(
        all_game_data(600.0, players=with_two_zeds()), player_records=records
    )
    champions_with_intel = [card.champion_name for card in state.players if card.intel is not None]
    assert champions_with_intel == ["Vi"]
    # With one Zed, it is known whose it is.
    usual_state = compute_overlay_state(all_game_data(600.0), player_records=records)
    assert sum(card.intel is not None for card in usual_state.players) == 2


async def test_in_one_for_all_the_players_are_asked_about_once_and_nobody_has_a_record() -> None:
    one_for_all = tuple(
        dataclasses.replace(seed, champion_name="Zed" if seed.team == "CHAOS" else "Ahri")
        for seed in DEFAULT_PLAYERS
    )
    session_request_count = 0

    @web.middleware
    async def count_the_sessions(
        request: web.Request, handler: Callable[[web.Request], Awaitable[web.StreamResponse]]
    ) -> web.StreamResponse:
        nonlocal session_request_count
        session_request_count += request.path == "/lol-gameflow/v1/session"
        return await handler(request)

    async def items_route(_request: web.Request) -> web.Response:
        return web.json_response([{"id": 1036, "name": "Long Sword", "priceTotal": 350}])

    client_application = fake_league_client([], set(), players=one_for_all)
    client_application.middlewares.append(count_the_sessions)
    # With the items given too, there is nothing left to ask again for.
    client_application.router.add_get(ITEMS_PATH, items_route)
    async with serve(client_application) as client_url, aiohttp.ClientSession() as session:

        async def connect_to_client() -> LeagueClient:
            return LeagueClient(session, client_url, password="", tls_context=None)

        engine = OverlayEngine(
            ScriptedGame([all_game_data(60.0 + index, players=one_for_all) for index in range(2)]),
            poll_interval_seconds=0.5,
            connect_to_client=connect_to_client,
            intel_pause_seconds=0.0,
            intel_retry_seconds=0.01,
        )
        await engine._take_one_answer()
        lookups = engine._game_data_task
        assert lookups is not None
        # Ends by itself: a client that has answered is not asked again and again.
        await asyncio.wait_for(lookups, timeout=20)
        await engine._take_one_answer()
    assert session_request_count == 1
    assert [card.intel for card in engine.current_state.players] == [None] * 10
    players_part = next(part for part in engine.status.report().parts if part.key == "players")
    assert (players_part.state, players_part.detail) == (
        "ok",
        "Looked up 10 players; no record is shown: each shares a champion with a teammate, and "
        "the League client does not say who is who",
    )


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


def players_of(payload: JsonValue) -> list[dict[str, JsonValue]]:
    """The players of a built answer, in the scoreboard's order."""
    assert isinstance(payload, dict)
    players = payload["allPlayers"]
    assert isinstance(players, list)
    return [player for player in players if isinstance(player, dict)]


def who_is_you(payload: JsonValue) -> list[int]:
    """The places of the scoreboard whose player an answer takes for the one on this machine."""
    snapshot = GameSnapshot.model_validate(payload)
    return [
        place for place, player in enumerate(snapshot.players) if snapshot.is_active_player(player)
    ]


def test_an_enemy_on_your_champion_is_not_you() -> None:
    # Chaos's top laner is on Ahri, as you are, which a blind pick allows.
    mirror = tuple(
        dataclasses.replace(seed, champion_name="Ahri") if place == ENEMY_TOP_PLACE else seed
        for place, seed in enumerate(DEFAULT_PLAYERS)
    )
    payload = named_as_the_game_names(
        all_game_data(600.0, players=mirror, game_mode="SWIFTPLAY", current_gold=725.0)
    )
    assert who_is_you(payload) == [ACTIVE_PLAYER_INDEX]
    state = compute_overlay_state(payload, gold_tracker=GoldTracker())
    both_ahris = [card for card in state.players if card.champion_name == "Ahri"]
    assert [(card.side, card.is_you) for card in both_ahris] == [("ally", True), ("enemy", False)]
    # The gold in your hand is the game's own figure, and yours alone.
    assert [
        (card.gold.source, card.gold.unspent_gold == 725) for card in both_ahris if card.gold
    ] == [("exact", True), ("estimate", False)]


def test_an_enemy_on_your_champion_listed_above_you_is_not_you() -> None:
    # You are Zed on Chaos, and Order's first player is on Zed too: theirs is the first line of
    # the scoreboard with your summoner name, and it is not yours.
    zed_on_chaos = 7
    creep_score_by_place = {0: 120, zed_on_chaos: 60}
    mirror = tuple(
        dataclasses.replace(
            seed,
            champion_name="Zed" if place == 0 else seed.champion_name,
            creep_score=creep_score_by_place.get(place, seed.creep_score),
        )
        for place, seed in enumerate(DEFAULT_PLAYERS)
    )
    payload = named_as_the_game_names(
        all_game_data(600.0, players=mirror, active_player_index=zed_on_chaos)
    )
    assert who_is_you(payload) == [zed_on_chaos]
    assert GameSnapshot.model_validate(payload).ally_team() == "CHAOS"
    state = compute_overlay_state(
        payload,
        patch_stats=fixture_patch_stats(),
        gold_tracker=GoldTracker(),
        you_tracker=YouTracker(),
    )
    both_zeds = sorted(
        (card for card in state.players if card.champion_name == "Zed"), key=lambda card: card.side
    )
    assert [(card.side, card.is_you) for card in both_zeds] == [("ally", True), ("enemy", False)]
    # Your exact health and armor are your own: the enemy's are an estimate.
    assert [card.combat_stats.source for card in both_zeds if card.combat_stats] == [
        "exact",
        "estimate",
    ]
    # The You panel reads your line of the scoreboard, 60 creeps in 10 minutes, and not theirs.
    assert state.you is not None
    assert state.you.creep_score_per_minute == 6.0


def test_a_riot_id_with_a_tag_and_no_game_name_still_finds_you() -> None:
    # Only the bare placeholder is on every hidden line. A Riot ID that has a tag is on your own
    # line alone and decides as any other does, here with an enemy on your champion listed above.
    zed_on_chaos = 7
    mirror = tuple(
        dataclasses.replace(seed, champion_name="Zed") if place == 0 else seed
        for place, seed in enumerate(DEFAULT_PLAYERS)
    )
    as_the_game_names = named_as_the_game_names(
        all_game_data(600.0, players=mirror, active_player_index=zed_on_chaos)
    )
    assert isinstance(as_the_game_names, dict)
    active_player = as_the_game_names["activePlayer"]
    assert isinstance(active_player, dict)
    tag_alone: dict[str, JsonValue] = {
        "riotId": "#TAG",
        "riotIdGameName": "",
        "riotIdTagLine": "TAG",
    }
    payload: dict[str, JsonValue] = {
        **as_the_game_names,
        "activePlayer": {**active_player, **tag_alone},
        "allPlayers": [
            {**player, **tag_alone} if place == zed_on_chaos else player
            for place, player in enumerate(players_of(as_the_game_names))
        ],
    }
    assert who_is_you(payload) == [zed_on_chaos]
    assert GameSnapshot.model_validate(payload).ally_team() == "CHAOS"


def test_a_list_in_which_nobody_bears_your_riot_id_finds_you_by_summoner_name() -> None:
    as_the_game_names = named_as_the_game_names(all_game_data(600.0))
    assert isinstance(as_the_game_names, dict)
    # Your own line hidden behind your champion's name, as everyone else's is.
    hidden_like_everyone: dict[str, JsonValue] = {
        **as_the_game_names,
        "allPlayers": [{**player, **HIDDEN_RIOT_ID} for player in players_of(as_the_game_names)],
    }
    # An answer that knows no Riot ID at all, yours neither: the summoner name is all there is.
    built = all_game_data(600.0)
    assert isinstance(built, dict)
    active_player = built["activePlayer"]
    assert isinstance(active_player, dict)
    without_riot_ids: dict[str, JsonValue] = {
        **built,
        "activePlayer": {
            name: value for name, value in active_player.items() if name not in HIDDEN_RIOT_ID
        },
        "allPlayers": [
            {name: value for name, value in player.items() if name not in HIDDEN_RIOT_ID}
            for player in players_of(built)
        ],
    }
    payloads = (hidden_like_everyone, without_riot_ids)
    assert [who_is_you(payload) for payload in payloads] == [[ACTIVE_PLAYER_INDEX]] * 2


def test_the_placeholder_of_a_hidden_player_names_nobody_as_you() -> None:
    # "#" is what the game gives for the Riot ID of a player it hides, so every hidden line bears
    # it. Should the game give it for the player on this machine too, it says nothing of who they
    # are: the summoner name decides, and their team is their own. No recorded answer has it.
    zed_on_chaos = 7
    as_the_game_names = named_as_the_game_names(
        all_game_data(600.0, active_player_index=zed_on_chaos)
    )
    assert isinstance(as_the_game_names, dict)
    active_player = as_the_game_names["activePlayer"]
    assert isinstance(active_player, dict)
    only_you_hidden: dict[str, JsonValue] = {
        **as_the_game_names,
        "activePlayer": {**active_player, **HIDDEN_RIOT_ID},
    }
    everyone_hidden: dict[str, JsonValue] = {
        **only_you_hidden,
        "allPlayers": [{**player, **HIDDEN_RIOT_ID} for player in players_of(as_the_game_names)],
    }
    for payload in (only_you_hidden, everyone_hidden):
        assert who_is_you(payload) == [zed_on_chaos]
        assert GameSnapshot.model_validate(payload).ally_team() == "CHAOS"
