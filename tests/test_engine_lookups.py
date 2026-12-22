"""When the engine asks the League client about a game's players, and which answers it keeps."""

import asyncio
from collections import Counter
from collections.abc import Mapping
from typing import Final

import pytest
from pydantic import JsonValue

from game_payloads import champion_summary, gameflow_session, ranked_stats
from leagueasymode.data_dragon import PatchStats
from leagueasymode.engine import OverlayEngine, PatchStatsLoader
from leagueasymode.engine_status import EngineStatus
from leagueasymode.game_api import POLLING_RULES
from leagueasymode.league_client import GAMEFLOW_SESSION_PATH, LeagueClient
from leagueasymode.patch_data import CHAMPION_SUMMARY_PATH, GAME_VERSION_PATH, ITEMS_PATH
from leagueasymode.player_intel import (
    PLAYER_LOOKUP_PATH_PREFIXES,
    RANKED_STATS_PATH_TEMPLATE,
    puuids_in_game,
)
from test_engine_gaps import OTHER_GAMES_PLAYERS, ScriptedGame, game_at

LONG_SWORD_ID: Final = 1036
SILENCE: Final[tuple[None, ...]] = (None,) * POLLING_RULES.unanswered_polls_before_no_game


class ScriptedClient(LeagueClient):
    """The League client, answering from a mapping; a path it does not hold is no answer."""

    def __init__(self, answers: Mapping[str, JsonValue]) -> None:
        self.answers: Final[dict[str, JsonValue]] = dict(answers)
        self.asked_paths: Final[list[str]] = []
        # While it is not set, a question about a player waits.
        self.is_answering_about_players: Final = asyncio.Event()
        self.is_answering_about_players.set()
        # How many of the next questions about players it leaves unanswered.
        self.refused_question_count = 0

    async def get_json(self, path: str) -> JsonValue | None:
        self.asked_paths.append(path)
        if path.startswith(PLAYER_LOOKUP_PATH_PREFIXES):
            await self.is_answering_about_players.wait()
            if self.refused_question_count > 0:
                self.refused_question_count -= 1
                return None
        return self.answers.get(path)


def client_in_a_game(league_points: int) -> ScriptedClient:
    """A client in a game with the ten usual players, each ranked with those points."""
    return ScriptedClient(
        {
            GAMEFLOW_SESSION_PATH: gameflow_session(),
            CHAMPION_SUMMARY_PATH: champion_summary(),
            ITEMS_PATH: [{"id": LONG_SWORD_ID, "name": "Long Sword", "priceTotal": 350}],
            GAME_VERSION_PATH: "16.20.1",
            **{
                RANKED_STATS_PATH_TEMPLATE.format(puuid=puuid): ranked_stats(
                    "GOLD", "II", league_points, 10, 10
                )
                for puuid in puuids_in_game(gameflow_session())
            },
        }
    )


def engine_with(
    client: LeagueClient,
    answers: list[JsonValue | None],
    *,
    client_missed_count: int = 0,
    load_patch_stats: PatchStatsLoader | None = None,
) -> OverlayEngine:
    """An engine on a game that gives these answers, and on that client, found after so many
    tries."""
    missed_tries = [None] * client_missed_count

    async def connect_to_client() -> LeagueClient | None:
        return missed_tries.pop() if missed_tries else client

    return OverlayEngine(
        ScriptedGame(answers),
        poll_interval_seconds=0.5,
        connect_to_client=connect_to_client,
        load_patch_stats=load_patch_stats,
        intel_pause_seconds=0.0,
        intel_retry_seconds=0.0,
    )


async def take_answers(engine: OverlayEngine, answer_count: int) -> None:
    """Take that many answers, with time after each for the lookups to go as far as they can."""
    for _ in range(answer_count):
        await engine._take_one_answer()
        for _ in range(200):
            await asyncio.sleep(0)


def points_shown(engine: OverlayEngine) -> set[int | None]:
    """The league points on the ten cards, None for a card without a record."""
    return {
        card.intel.ranked.league_points if card.intel and card.intel.ranked else None
        for card in engine.current_state.players
    }


def long_sword_price(engine: OverlayEngine) -> int | None:
    """What a Long Sword costs, by the items the client has given; None while it has not."""
    catalog = engine.item_catalog
    return catalog.total_price(LONG_SWORD_ID) if catalog is not None else None


def part_of(status: EngineStatus, key: str) -> tuple[str, str]:
    """The state and the text of one part of the status page."""
    return next((part.state, part.detail) for part in status.parts if part.key == key)


def players_part(status: EngineStatus) -> tuple[str, str]:
    """The state and the text of the status page's part on the player lookups."""
    return part_of(status, "players")


async def test_a_new_game_drops_the_last_ones_lookups_and_starts_its_own() -> None:
    # The client had not answered about the last game's players when the next game started, on the
    # same champions with other people.
    client = client_in_a_game(league_points=1)
    client.is_answering_about_players.clear()
    engine = engine_with(
        client,
        [
            game_at(600.0),
            *SILENCE,
            *(game_at(clock, OTHER_GAMES_PLAYERS) for clock in (1.0, 2.0, 3.0)),
        ],
    )
    await take_answers(engine, 1 + len(SILENCE))
    assert client.asked_paths.count(GAMEFLOW_SESSION_PATH) == 1
    client.answers.update(client_in_a_game(league_points=2).answers)
    asked_before_the_next_game = len(client.asked_paths)
    await take_answers(engine, 1)
    # The next game's own lookups are under way: its session, its champions, its first player.
    assert client.asked_paths[asked_before_the_next_game:].count(GAMEFLOW_SESSION_PATH) == 1
    client.is_answering_about_players.set()
    await take_answers(engine, 2)
    assert points_shown(engine) == {2}


async def test_each_game_asks_again_what_a_player_met_before_is_now() -> None:
    # The same ten people play a second game, whose client has the first one's result in it.
    client = client_in_a_game(league_points=1)
    engine = engine_with(
        client,
        [game_at(600.0), game_at(601.0), *SILENCE, *(game_at(clock) for clock in (1.0, 2.0))],
    )
    await take_answers(engine, 2 + len(SILENCE))
    client.answers.update(client_in_a_game(league_points=2).answers)
    await take_answers(engine, 2)
    assert points_shown(engine) == {2}


async def test_a_game_that_comes_back_asks_nothing_about_players_it_knows() -> None:
    client = client_in_a_game(league_points=1)
    engine = engine_with(client, [game_at(600.0), *SILENCE, game_at(640.0), game_at(641.0)])
    await take_answers(engine, 1 + len(SILENCE))
    client.answers.update(client_in_a_game(league_points=2).answers)
    asked_before = len(client.asked_paths)
    await take_answers(engine, 2)
    assert points_shown(engine) == {1}
    assert client.asked_paths[asked_before:].count(GAMEFLOW_SESSION_PATH) == 1
    assert not any(
        path.startswith(PLAYER_LOOKUP_PATH_PREFIXES) for path in client.asked_paths[asked_before:]
    )


async def test_lookups_are_dropped_with_their_game_when_the_patchs_stats_failed_too() -> None:
    async def broken_loader(_game_version: str | None) -> PatchStats | None:
        raise OSError

    client = client_in_a_game(league_points=1)
    client.is_answering_about_players.clear()
    engine = engine_with(
        client,
        [
            game_at(600.0),
            *SILENCE,
            *(game_at(clock, OTHER_GAMES_PLAYERS) for clock in (1.0, 2.0, 3.0)),
        ],
        load_patch_stats=broken_loader,
    )
    await take_answers(engine, 1 + len(SILENCE) + 1)
    client.is_answering_about_players.set()
    await take_answers(engine, 2)
    assert points_shown(engine) == {1}
    # Each game's lookups reached its first player; only the second game's went on to the last.
    ranked_counts = [
        client.asked_paths.count(RANKED_STATS_PATH_TEMPLATE.format(puuid=puuid))
        for puuid in puuids_in_game(gameflow_session())
    ]
    assert (ranked_counts[0], ranked_counts[-1]) == (2, 1)


async def test_lookups_still_running_go_on_when_their_own_game_comes_back() -> None:
    client = client_in_a_game(league_points=1)
    client.is_answering_about_players.clear()
    engine = engine_with(
        client, [game_at(600.0), *SILENCE, *(game_at(clock) for clock in (640.0, 641.0, 642.0))]
    )
    await take_answers(engine, 1 + len(SILENCE) + 1)
    client.is_answering_about_players.set()
    await take_answers(engine, 2)
    assert points_shown(engine) == {1}
    assert client.asked_paths.count(GAMEFLOW_SESSION_PATH) == 1


async def test_records_on_screen_stay_when_the_client_lists_no_game_after_a_silence() -> None:
    # A reconnect: the game comes back before the client, started again, lists it.
    client = client_in_a_game(league_points=1)
    engine = engine_with(client, [*(game_at(600.0 + step) for step in range(2)), *SILENCE])
    await take_answers(engine, 2)
    assert points_shown(engine) == {1}
    status_before = engine.status.report()
    client.answers.clear()
    assert isinstance(engine.game_api, ScriptedGame)
    engine.game_api.answers.extend([game_at(640.0), game_at(641.0)])
    await take_answers(engine, len(SILENCE) + 2)
    assert engine.current_state.game_time_seconds == 641.0
    assert points_shown(engine) == {1}
    assert players_part(engine.status.report()) == players_part(status_before)


@pytest.mark.parametrize("client_missed_count", [0, 3])
async def test_a_session_that_lists_no_game_is_asked_for_again_while_the_game_answers(
    client_missed_count: int,
) -> None:
    client = client_in_a_game(league_points=1)
    session = client.answers.pop(GAMEFLOW_SESSION_PATH)
    engine = engine_with(
        client,
        [game_at(600.0 + step) for step in range(4)],
        client_missed_count=client_missed_count,
    )
    await take_answers(engine, 2)
    assert client.asked_paths.count(GAMEFLOW_SESSION_PATH) > 1
    assert points_shown(engine) == {None}
    assert players_part(engine.status.report())[0] == "problem"
    client.answers[GAMEFLOW_SESSION_PATH] = session
    await take_answers(engine, 2)
    assert points_shown(engine) == {1}
    assert players_part(engine.status.report()) == (
        "ok",
        "Looked up 10 players; 10 with a rank",
    )
    # Once it has answered, it is left alone.
    asked_before = len(client.asked_paths)
    await take_answers(engine, 1)
    assert len(client.asked_paths) == asked_before


async def test_the_client_is_no_longer_asked_once_the_game_is_over() -> None:
    client = ScriptedClient({})
    engine = engine_with(client, [game_at(600.0), *SILENCE])
    await take_answers(engine, 1 + len(SILENCE))
    assert not engine.current_state.is_game_running
    asked_before = len(client.asked_paths)
    await take_answers(engine, 1)
    assert len(client.asked_paths) == asked_before


async def test_a_client_that_refuses_the_player_questions_is_asked_them_twice_a_game() -> None:
    # As when Riot does not answer the client, or the client will not answer for other players.
    # The owner accepted about 70 questions a game; each of these games answers for a long while.
    client = client_in_a_game(league_points=1)
    for puuid in puuids_in_game(gameflow_session()):
        del client.answers[RANKED_STATS_PATH_TEMPLATE.format(puuid=puuid)]
    engine = engine_with(
        client,
        [
            *(game_at(600.0 + step) for step in range(30)),
            *SILENCE,
            *(game_at(640.0 + step) for step in range(10)),
            *SILENCE,
            *(game_at(1.0 + step) for step in range(30)),
        ],
    )
    await take_answers(engine, 30)
    player_questions = Counter(
        path for path in client.asked_paths if path.startswith(PLAYER_LOOKUP_PATH_PREFIXES)
    )
    assert len(player_questions) == 20
    assert set(player_questions.values()) == {2}
    assert players_part(engine.status.report()) == (
        "problem",
        "Not looked up: the League client answered no question about the players",
    )
    # Nothing more is asked of it: not while the game goes on, nor when it is back from a silence.
    asked_before = len(client.asked_paths)
    await take_answers(engine, 1)
    assert len(client.asked_paths) == asked_before
    await take_answers(engine, len(SILENCE) + 8)
    asked_again = client.asked_paths[asked_before:]
    assert not any(path.startswith(PLAYER_LOOKUP_PATH_PREFIXES) for path in asked_again)
    # The next game is another chance.
    client.answers.update(client_in_a_game(league_points=2).answers)
    await take_answers(engine, len(SILENCE) + 3)
    assert points_shown(engine) == {2}


async def test_a_client_that_answers_about_the_players_the_second_time_gives_their_records() -> (
    None
):
    client = client_in_a_game(league_points=1)
    client.refused_question_count = 20
    engine = engine_with(client, [game_at(600.0 + step) for step in range(3)])
    await take_answers(engine, 3)
    assert client.refused_question_count == 0
    assert points_shown(engine) == {1}


@pytest.mark.parametrize("client_missed_count", [0, 3])
@pytest.mark.parametrize("are_players_answered_for", [False, True])
async def test_items_a_late_client_had_not_given_are_asked_for_again(
    client_missed_count: int, are_players_answered_for: bool
) -> None:
    client = client_in_a_game(league_points=1)
    all_answers = dict(client.answers)
    client.answers.clear()
    if are_players_answered_for:
        client.answers.update(all_answers)
        del client.answers[ITEMS_PATH]
    engine = engine_with(
        client,
        [game_at(600.0 + step) for step in range(4)],
        client_missed_count=client_missed_count,
    )
    await take_answers(engine, 2)
    assert long_sword_price(engine) is None
    assert part_of(engine.status.report(), "client")[0] == "problem"
    client.answers.update(all_answers)
    await take_answers(engine, 1)
    assert long_sword_price(engine) == 350
    assert part_of(engine.status.report(), "client") == (
        "ok",
        "Answering: game version 16.20.1, 1 items",
    )
    # Once they are here, it is left alone.
    asked_before = len(client.asked_paths)
    await take_answers(engine, 1)
    assert len(client.asked_paths) == asked_before
    assert points_shown(engine) == {1}


async def test_items_that_cannot_be_read_are_asked_for_once() -> None:
    client = client_in_a_game(league_points=1)
    client.answers[ITEMS_PATH] = {"items": "in another shape"}
    engine = engine_with(client, [game_at(600.0 + step) for step in range(3)])
    await take_answers(engine, 3)
    assert client.asked_paths.count(ITEMS_PATH) == 1
    assert part_of(engine.status.report(), "client") == (
        "problem",
        "Found, but it gave no item catalog (game version 16.20.1)",
    )
