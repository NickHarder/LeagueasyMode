"""When the engine asks the League client about a game's players, and which answers it keeps."""

import asyncio
from collections.abc import Mapping
from typing import Final

from pydantic import JsonValue

from game_payloads import champion_summary, gameflow_session, ranked_stats
from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import POLLING_RULES
from leagueasymode.league_client import GAMEFLOW_SESSION_PATH, LeagueClient
from leagueasymode.patch_data import CHAMPION_SUMMARY_PATH
from leagueasymode.player_intel import (
    PLAYER_LOOKUP_PATH_PREFIXES,
    RANKED_STATS_PATH_TEMPLATE,
    puuids_in_game,
)
from test_engine_gaps import OTHER_GAMES_PLAYERS, ScriptedGame, game_at

SILENCE: Final[tuple[None, ...]] = (None,) * POLLING_RULES.unanswered_polls_before_no_game


class ScriptedClient(LeagueClient):
    """The League client, answering from a mapping; a path it does not hold is no answer."""

    def __init__(self, answers: Mapping[str, JsonValue]) -> None:
        self.answers: Final[dict[str, JsonValue]] = dict(answers)
        self.asked_paths: Final[list[str]] = []
        # While it is not set, a question about a player waits.
        self.is_answering_about_players: Final = asyncio.Event()
        self.is_answering_about_players.set()

    async def get_json(self, path: str) -> JsonValue | None:
        self.asked_paths.append(path)
        if path.startswith(PLAYER_LOOKUP_PATH_PREFIXES):
            await self.is_answering_about_players.wait()
        return self.answers.get(path)


def client_in_a_game(league_points: int) -> ScriptedClient:
    """A client in a game with the ten usual players, each ranked with those points."""
    return ScriptedClient(
        {
            GAMEFLOW_SESSION_PATH: gameflow_session(),
            CHAMPION_SUMMARY_PATH: champion_summary(),
            **{
                RANKED_STATS_PATH_TEMPLATE.format(puuid=puuid): ranked_stats(
                    "GOLD", "II", league_points, 10, 10
                )
                for puuid in puuids_in_game(gameflow_session())
            },
        }
    )


def engine_with(client: LeagueClient, answers: list[JsonValue | None]) -> OverlayEngine:
    """An engine on a game that gives these answers, and on that client."""

    async def connect_to_client() -> LeagueClient | None:
        return client

    return OverlayEngine(
        ScriptedGame(answers),
        poll_interval_seconds=0.5,
        connect_to_client=connect_to_client,
        intel_pause_seconds=0.0,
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
