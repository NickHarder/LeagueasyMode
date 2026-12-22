"""An unanswered poll is not the end of a game, and a game that comes back is the same game.

The engine asks the game twice a second with a 1 second timeout. Of 98,879 poll gaps in the 47
recorded games 20 were long enough to miss one answer, and one game (2026-10-29T01-25-31Z) was
silent for 26.5 seconds mid-game, its clock going from 989.8 to 1016.3.
"""

import asyncio
import dataclasses
from typing import Final

import aiohttp
from pydantic import JsonValue

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import DEFAULT_PLAYERS, PlayerSeed, all_game_data
from leagueasymode.data_dragon import PatchStats
from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import POLLING_RULES, GameApiClient, PollingRules
from leagueasymode.league_client import LeagueClient
from leagueasymode.tuning import Tuning
from local_servers import serve
from test_player_intel import fake_league_client

ZED_SLOT: Final = 3
MISSES_BEFORE_NO_GAME: Final = POLLING_RULES.unanswered_polls_before_no_game
OTHER_GAMES_PLAYERS: Final = tuple(
    dataclasses.replace(seed, riot_id_game_name=f"Other {index}")
    for index, seed in enumerate(DEFAULT_PLAYERS)
)


class ScriptedGame(GameApiClient):
    """The game's API, answering from a list; None, or running out, is no answer."""

    def __init__(self, answers: list[JsonValue | None]) -> None:
        self.answers: Final = answers
        self.last_no_answer = None

    async def fetch_all_game_data(self) -> JsonValue | None:
        return self.answers.pop(0) if self.answers else None


async def load_fixture_patch_stats(_game_version: str | None) -> PatchStats | None:
    return fixture_patch_stats()


async def engine_on(game: ScriptedGame, tuning: Tuning | None = None) -> OverlayEngine:
    """An engine that has taken the game's first answer and loaded the patch's cooldowns."""
    engine = OverlayEngine(
        game,
        poll_interval_seconds=0.5,
        load_patch_stats=load_fixture_patch_stats,
        tuning=tuning or Tuning(),
    )
    await engine._take_one_answer()
    for _ in range(100):
        if engine.patch_stats is not None:
            break
        await asyncio.sleep(0.01)
    return engine


async def new_callout_texts(engine: OverlayEngine, answer_count: int) -> list[str]:
    """Take that many answers, and return the text of each callout as it first shows."""
    seen_callout_ids = {callout.callout_id for callout in engine.current_state.callouts}
    texts: list[str] = []
    for _ in range(answer_count):
        await engine._take_one_answer()
        for callout in engine.current_state.callouts:
            if callout.callout_id not in seen_callout_ids and callout.kind != "team_call":
                seen_callout_ids.add(callout.callout_id)
                texts.append(callout.text)
    return texts


def is_game_running(engine: OverlayEngine) -> bool:
    return engine.current_state.is_game_running


def game_at(
    game_time_seconds: float, players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS
) -> JsonValue:
    return all_game_data(game_time_seconds, players=players)


async def test_one_unanswered_poll_does_not_end_the_game() -> None:
    # The dragon spawns at 5:00, so it is announced at 4:00.
    engine = await engine_on(
        ScriptedGame([game_at(239.0), game_at(240.0), game_at(241.0), None, game_at(272.0)])
    )
    assert await new_callout_texts(engine, 1) == ["Dragon in 1:00"]
    assert engine.mark_cooldown(ZED_SLOT, "flash") is not None
    assert await new_callout_texts(engine, 1) == ["Zed has no Flash for 4:59: punish it"]
    assert await new_callout_texts(engine, 1) == []
    assert is_game_running(engine)
    assert engine.current_state.game_time_seconds == 241.0
    # The game answers again: the mark still runs, and nothing is called out a second time.
    assert await new_callout_texts(engine, 1) == []
    assert engine.current_state.game_time_seconds == 272.0
    assert [timer.label for timer in engine.current_state.cooldowns] == ["F"]


async def test_the_game_is_over_after_several_unanswered_polls_in_a_row() -> None:
    assert MISSES_BEFORE_NO_GAME > 1
    almost = [None] * (MISSES_BEFORE_NO_GAME - 1)
    engine = await engine_on(
        ScriptedGame([game_at(600.0), *almost, game_at(601.0), *almost, None, None])
    )
    for _ in almost:
        await engine._take_one_answer()
    assert is_game_running(engine)
    # An answer in between starts the count again.
    await engine._take_one_answer()
    for _ in almost:
        await engine._take_one_answer()
    assert is_game_running(engine)
    await engine._take_one_answer()
    assert not is_game_running(engine)
    assert engine.mark_cooldown(ZED_SLOT, "flash") is None


async def test_how_many_unanswered_polls_end_the_game_is_a_tuning_value() -> None:
    patient = Tuning(polling=PollingRules(unanswered_polls_before_no_game=30))
    engine = await engine_on(ScriptedGame([game_at(600.0), *[None] * 29, None]), patient)
    for _ in range(29):
        await engine._take_one_answer()
    assert is_game_running(engine)
    await engine._take_one_answer()
    assert not is_game_running(engine)


async def test_a_game_that_comes_back_after_a_long_silence_keeps_its_marks_and_callouts() -> None:
    # The recorded silence: 989.8 on the clock, 26.5 seconds without an answer, then 1016.3.
    silence: list[JsonValue | None] = [None] * 53
    before_the_silence = [game_at(839.0), game_at(840.0), game_at(989.3), game_at(989.8)]
    engine = await engine_on(ScriptedGame([*before_the_silence, *silence, game_at(1016.3)]))
    assert await new_callout_texts(engine, 1) == ["Herald in 1:00"]
    await engine._take_one_answer()
    assert engine.mark_cooldown(ZED_SLOT, "flash") is not None
    assert await new_callout_texts(engine, 1) == ["Zed has no Flash for 5:00: punish it"]
    assert await new_callout_texts(engine, len(silence)) == []
    assert not is_game_running(engine)
    assert await new_callout_texts(engine, 1) == []
    assert engine.current_state.game_time_seconds == 1016.3
    assert [timer.label for timer in engine.current_state.cooldowns] == ["F"]


async def test_a_new_game_after_the_silence_starts_without_the_last_games_marks() -> None:
    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    for next_game in (
        # A new game's clock starts over; one first seen later than the last has other players.
        [game_at(239.0), game_at(240.0)],
        [game_at(1100.0, OTHER_GAMES_PLAYERS), game_at(1101.0, OTHER_GAMES_PLAYERS)],
    ):
        engine = await engine_on(
            ScriptedGame([game_at(239.0), game_at(240.0), game_at(989.8), *silence, *next_game])
        )
        await new_callout_texts(engine, 2)
        assert engine.mark_cooldown(ZED_SLOT, "flash") is not None
        await new_callout_texts(engine, len(silence))
        assert not is_game_running(engine)
        new_texts = await new_callout_texts(engine, 2)
        assert is_game_running(engine)
        assert engine.current_state.cooldowns == []
        if next_game[0] == game_at(239.0):
            assert new_texts == ["Dragon in 1:00"]


async def test_a_game_that_comes_back_keeps_its_players_records() -> None:
    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    game = ScriptedGame([game_at(600.0), game_at(601.0), *silence, game_at(640.0)])
    connect_count = 0
    async with (
        serve(fake_league_client([], set())) as client_url,
        aiohttp.ClientSession() as session,
    ):

        async def connect_once() -> LeagueClient | None:
            # The client answers when the game starts, and is not found after the silence.
            nonlocal connect_count
            connect_count += 1
            if connect_count > 1:
                return None
            return LeagueClient(session, client_url, password="", tls_context=None)

        engine = OverlayEngine(
            game, poll_interval_seconds=0.5, connect_to_client=connect_once, intel_pause_seconds=0.0
        )
        await engine._take_one_answer()
        for _ in range(200):
            await asyncio.sleep(0.01)
            if engine._player_records:
                break
        await engine._take_one_answer()
        assert all(card.intel is not None for card in engine.current_state.players)
        for _ in silence:
            await engine._take_one_answer()
        assert not is_game_running(engine)
        await engine._take_one_answer()
        for _ in range(200):
            await asyncio.sleep(0.01)
            if connect_count > 1:
                break
        assert engine.current_state.game_time_seconds == 640.0
        assert all(card.intel is not None for card in engine.current_state.players)


async def test_a_new_game_first_seen_past_the_last_ones_clock_starts_every_tracker_over() -> None:
    # A game remade at 1:15 (two recorded games ended so), then the overlay first sees the next
    # game at 1:20: its clock did not start over, so no tracker noticed a new game by itself.
    def game_with_zed_at(
        game_time_seconds: float, zed_creep_score: int, players: tuple[PlayerSeed, ...]
    ) -> JsonValue:
        return game_at(
            game_time_seconds,
            tuple(
                dataclasses.replace(seed, creep_score=zed_creep_score)
                if seed.champion_name == "Zed"
                else seed
                for seed in players
            ),
        )

    def zed_gold(engine: OverlayEngine) -> int:
        zed_card = next(
            card for card in engine.current_state.players if card.champion_name == "Zed"
        )
        assert zed_card.gold is not None
        return zed_card.gold.total_gold

    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    next_game = [
        game_with_zed_at(80.0, 2, OTHER_GAMES_PLAYERS),
        game_with_zed_at(140.0, 12, OTHER_GAMES_PLAYERS),
    ]
    after_a_remake = await engine_on(
        ScriptedGame(
            [
                game_with_zed_at(40.0, 0, DEFAULT_PLAYERS),
                game_with_zed_at(75.0, 30, DEFAULT_PLAYERS),
                *silence,
                *next_game,
            ]
        )
    )
    for _ in range(1 + len(silence) + len(next_game)):
        await after_a_remake._take_one_answer()
    only_the_next_game = await engine_on(ScriptedGame(list(next_game)))
    await only_the_next_game._take_one_answer()
    assert zed_gold(after_a_remake) == zed_gold(only_the_next_game)
