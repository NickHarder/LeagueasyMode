"""An unanswered poll is not the end of a game, and a game that comes back is the same game.

Nor is a champion in another form another player: Viego, Gnar, Neeko and Sylas took one 153 times in
11 of the 47 recorded games, and the scoreboard then gives them another champion.

The engine asks the game twice a second with a 1 second timeout. Of 98,879 poll gaps in the 47
recorded games 20 were long enough to miss one answer, and one game (2026-10-29T01-25-31Z) was
silent for 26.5 seconds mid-game, its clock going from 989.8 to 1016.3.
"""

import asyncio
import dataclasses
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from pydantic import JsonValue

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import (
    DEFAULT_PLAYERS,
    PlayerSeed,
    all_game_data,
    champion_kill_event,
    game_start_event,
    loading_screen_answer,
)
from leagueasymode.data_dragon import PatchStats
from leagueasymode.engine import OverlayEngine
from leagueasymode.friends import FriendsList
from leagueasymode.game_api import POLLING_RULES, GameApiClient, PollingRules
from leagueasymode.league_client import LeagueClient
from leagueasymode.recording.reader import iter_game_frames
from leagueasymode.tuning import Tuning
from local_servers import serve
from test_player_intel import fake_league_client
from test_real_recordings import ARAM_GAME, RIFT_GAME

ZED_SLOT: Final = 3
MISSES_BEFORE_NO_GAME: Final = POLLING_RULES.unanswered_polls_before_no_game
OTHER_GAMES_PLAYERS: Final = tuple(
    dataclasses.replace(seed, riot_id_game_name=f"Other {index}")
    for index, seed in enumerate(DEFAULT_PLAYERS)
)
# The same ten people, the enemy's mid laner in the form of an ally of theirs, as a Viego is while
# he possesses one of yours.
ZED_IN_ANOTHER_FORM: Final = tuple(
    dataclasses.replace(seed, champion_name="Garen") if seed.champion_name == "Zed" else seed
    for seed in DEFAULT_PLAYERS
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


async def test_a_reconnect_brings_no_callouts_of_what_happened_meanwhile() -> None:
    # Every enemy reached 11 and the marked Flash came back in the three minutes of a reconnect.
    def at_level(level: int) -> tuple[PlayerSeed, ...]:
        return tuple(dataclasses.replace(seed, level=level) for seed in DEFAULT_PLAYERS)

    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    engine = await engine_on(
        ScriptedGame(
            [
                game_at(1100.0, at_level(10)),
                game_at(1100.5, at_level(10)),
                *silence,
                game_at(1500.0, at_level(11)),
                game_at(1500.5, at_level(11)),
                game_at(1501.0, at_level(16)),
            ]
        )
    )
    assert engine.mark_cooldown(ZED_SLOT, "flash") is not None
    await new_callout_texts(engine, 1 + len(silence))
    assert not is_game_running(engine)
    assert await new_callout_texts(engine, 2) == []
    assert is_game_running(engine)
    assert engine.current_state.cooldowns == []
    # What happens from then on is news again.
    assert len(await new_callout_texts(engine, 1)) == 5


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


async def records_loaded(engine: OverlayEngine) -> None:
    for _ in range(200):
        await asyncio.sleep(0.01)
        if engine._player_records:
            return


async def test_a_champion_in_another_form_for_a_while_is_no_new_game() -> None:
    game = ScriptedGame(
        [
            game_at(239.0),
            game_at(240.0),
            game_at(241.0),
            *(game_at(242.0 + step / 2, ZED_IN_ANOTHER_FORM) for step in range(4)),
            game_at(244.0),
            game_at(245.0),
        ]
    )
    async with (
        serve(fake_league_client([], set())) as client_url,
        aiohttp.ClientSession() as session,
    ):
        connect_count = 0

        async def connect_to_client() -> LeagueClient:
            nonlocal connect_count
            connect_count += 1
            return LeagueClient(session, client_url, password="", tls_context=None)

        engine = OverlayEngine(
            game,
            poll_interval_seconds=0.5,
            connect_to_client=connect_to_client,
            load_patch_stats=load_fixture_patch_stats,
            intel_pause_seconds=0.0,
        )
        await engine._take_one_answer()
        await records_loaded(engine)
        trackers = engine._trackers
        records = engine._player_records
        assert await new_callout_texts(engine, 1) == ["Dragon in 1:00"]
        assert engine.mark_cooldown(ZED_SLOT, "flash") is not None
        assert await new_callout_texts(engine, 1) == ["Zed has no Flash for 4:59: punish it"]
        while game.answers:
            # Nothing is called out a second time, in the other form or back in their own.
            assert await new_callout_texts(engine, 1) == []
            assert [timer.label for timer in engine.current_state.cooldowns] == ["F"]
            assert engine._trackers is trackers
            assert engine._player_records is records
        assert engine.current_state.game_time_seconds == 245.0
        assert all(card.intel is not None for card in engine.current_state.players)
        assert connect_count == 1


async def test_a_bot_added_or_a_form_taken_in_the_practice_tool_is_no_new_game() -> None:
    # Alone in the Practice Tool as Gnar, who is "GnarBig" every so often, then with a bot added.
    gnar = dataclasses.replace(DEFAULT_PLAYERS[2], champion_name="Gnar")
    mega_gnar = dataclasses.replace(gnar, champion_name="GnarBig")
    answers = [
        all_game_data(game_time_seconds, players=players, active_player_index=0)
        for game_time_seconds, players in (
            (60.0, (gnar,)),
            (60.5, (mega_gnar,)),
            (61.0, (gnar,)),
            (61.5, (gnar, DEFAULT_PLAYERS[7])),
            (62.0, (mega_gnar, DEFAULT_PLAYERS[7])),
        )
    ]
    engine = await engine_on(ScriptedGame(answers))
    trackers = engine._trackers
    while isinstance(engine.game_api, ScriptedGame) and engine.game_api.answers:
        await engine._take_one_answer()
        assert engine._trackers is trackers
    assert engine.current_state.game_time_seconds == 62.0


async def test_many_bots_added_at_once_in_the_practice_tool_are_no_new_game() -> None:
    # Ahri against a Zed bot, whose Flash is marked; then eight more bots between two answers.
    ahri_and_zed = (DEFAULT_PLAYERS[2], DEFAULT_PLAYERS[7])
    engine = await engine_on(
        ScriptedGame(
            [
                all_game_data(60.0, players=ahri_and_zed, active_player_index=0),
                game_at(60.5),
                game_at(61.0),
            ]
        )
    )
    trackers = engine._trackers
    # The only enemy there is.
    assert engine.mark_cooldown(1, "flash") is not None
    for _ in range(2):
        await engine._take_one_answer()
        assert engine._trackers is trackers
        assert [timer.champion_name for timer in engine.current_state.cooldowns] == ["Zed"]
    assert len(engine.current_state.players) == len(DEFAULT_PLAYERS)


async def test_a_real_game_after_the_practice_tool_is_a_new_game() -> None:
    # The same person on the same champion, first seen later than the Practice Tool was left:
    # nobody known before is missing, but after a silence that says too little.
    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    alone = all_game_data(60.0, players=(DEFAULT_PLAYERS[2],), active_player_index=0)
    engine = await engine_on(ScriptedGame([alone, *silence, game_at(80.0)]))
    trackers = engine._trackers
    for _ in range(len(silence) + 1):
        await engine._take_one_answer()
    assert is_game_running(engine)
    assert engine._trackers is not trackers


async def test_the_same_people_on_other_champions_after_a_silence_are_a_new_game() -> None:
    # A custom game played again by the same ten, first seen later than the last one ended.
    on_other_champions = tuple(
        dataclasses.replace(seed, champion_name=other_seed.champion_name)
        for seed, other_seed in zip(DEFAULT_PLAYERS, reversed(DEFAULT_PLAYERS), strict=True)
    )
    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    engine = await engine_on(
        ScriptedGame([game_at(90.0), *silence, game_at(100.0, on_other_champions)])
    )
    trackers = engine._trackers
    for _ in range(len(silence) + 1):
        await engine._take_one_answer()
    assert is_game_running(engine)
    assert engine._trackers is not trackers


@pytest.mark.parametrize("recording_path", [RIFT_GAME, ARAM_GAME], ids=["rift", "aram"])
async def test_a_recorded_game_is_one_game_from_its_first_answer_to_its_last(
    recording_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every answer of the first half minute, in which the scoreboard moves the player on this
    # machine from the top of the list to their place, then one in twenty.
    payloads = [frame.payload for frame in iter_game_frames(recording_path)]
    answers: list[JsonValue | None] = [
        payload for index, payload in enumerate(payloads) if index < 60 or index % 20 == 0
    ]
    forgotten_games: list[OverlayEngine] = []
    forget_the_last_game = OverlayEngine._forget_the_last_game

    def counting(engine: OverlayEngine) -> None:
        forgotten_games.append(engine)
        forget_the_last_game(engine)

    monkeypatch.setattr(OverlayEngine, "_forget_the_last_game", counting)
    engine = OverlayEngine(ScriptedGame(list(answers)), poll_interval_seconds=0.5)
    for _ in answers:
        await engine._take_one_answer()
    assert is_game_running(engine)
    assert len(forgotten_games) == 1


async def test_a_game_that_comes_back_after_a_long_silence_keeps_its_lines_to_copy() -> None:
    # The dragon spawns at 5:00: at 3:59 the team's call for it is made, once a game.
    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    first_blood = champion_kill_event(1, 161.0, "Gank Plz", "Ahri", [])

    def with_first_blood(game_time_seconds: float) -> JsonValue:
        return all_game_data(game_time_seconds, [game_start_event(), first_blood])

    engine = OverlayEngine(
        ScriptedGame(
            [with_first_blood(170.0), with_first_blood(239.0), *silence, with_first_blood(243.0)]
        ),
        poll_interval_seconds=0.5,
        friends=FriendsList(riot_ids=(DEFAULT_PLAYERS[2].riot_id,)),
    )
    await engine._take_one_answer()
    await engine._take_one_answer()
    lines_before = engine.lines_to_copy
    assert [line.split(" ")[0] for line in lines_before] == ["Ahri", "Dragon"]
    call_ids = {
        callout.callout_id
        for callout in engine.current_state.callouts
        if callout.kind == "team_call"
    }
    assert len(call_ids) == 1
    for _ in silence:
        await engine._take_one_answer()
    # Nothing is copied from a game that does not answer.
    assert not is_game_running(engine)
    assert engine.lines_to_copy == ()
    await engine._take_one_answer()
    assert is_game_running(engine)
    assert engine.lines_to_copy == lines_before
    assert call_ids <= {callout.callout_id for callout in engine.current_state.callouts}


async def test_a_new_game_starts_without_the_last_ones_lines_to_copy() -> None:
    # First seen later than the last game was, so no clock says that it is another.
    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    engine = OverlayEngine(
        ScriptedGame([game_at(239.0), *silence, game_at(700.0, OTHER_GAMES_PLAYERS)]),
        poll_interval_seconds=0.5,
    )
    await engine._take_one_answer()
    assert engine.lines_to_copy != ()
    for _ in range(len(silence) + 1):
        await engine._take_one_answer()
    assert is_game_running(engine)
    assert not any(line.startswith("Dragon") for line in engine.lines_to_copy)


async def test_a_game_first_seen_on_its_loading_screen_is_new_once() -> None:
    # The loading screen names nobody, and what is loaded on it is kept when it names the players.
    silence: list[JsonValue | None] = [None] * MISSES_BEFORE_NO_GAME
    engine = await engine_on(
        ScriptedGame(
            [
                game_at(600.0),
                *silence,
                loading_screen_answer(),
                game_at(0.5, OTHER_GAMES_PLAYERS),
                game_at(1.0, OTHER_GAMES_PLAYERS),
            ]
        )
    )
    last_games_trackers = engine._trackers
    for _ in range(len(silence) + 1):
        await engine._take_one_answer()
    new_games_trackers = engine._trackers
    assert new_games_trackers is not last_games_trackers
    for _ in range(2):
        await engine._take_one_answer()
        assert engine._trackers is new_games_trackers
    assert engine.current_state.game_time_seconds == 1.0


async def test_the_overlay_reads_a_game_alike_whether_or_not_its_loading_screen_answered() -> None:
    # Four of the owner's 48 recorded games begin with the loading screen's answer, which names
    # nobody. From the second answer with players on, the overlay shows the same with it and
    # without: the side, the cards and the trackers do not start from the empty answer.
    async def states_of(answers: list[JsonValue | None]) -> list[dict[str, object]]:
        engine = await engine_on(ScriptedGame(list(answers)))
        states = []
        for _ in answers[1:]:
            await engine._take_one_answer()
            states.append(engine.current_state.model_dump(mode="json"))
        return states

    zed_on_the_red_side = 7
    game: list[JsonValue | None] = [
        all_game_data(seconds, [game_start_event()], active_player_index=zed_on_the_red_side)
        for seconds in (0.03, 0.5, 1.0, 60.0, 240.0, 241.0, 600.0)
    ]
    loading_screen = loading_screen_answer(map_number=11, game_mode="CLASSIC")
    from_the_loading_screen = await states_of([loading_screen, *game])
    from_the_first_players = await states_of(game)
    assert from_the_loading_screen[-1]["you"] is not None
    assert from_the_loading_screen[1:] == from_the_first_players
