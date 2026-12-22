"""The missed games that the client's list holds no more, asked for by the ids known of them."""

import asyncio
import datetime
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest
from pydantic import BaseModel, ConfigDict, Field

from leagueasymode import missed_games
from leagueasymode.match_history import KNOWN_GAMES_NAME
from leagueasymode.missed_games import CATCH_UP_LOG_NAME, MissedGamesTimings
from leagueasymode.recording.sender import MISSED_GAMES_FOLDER
from local_servers import serve
from match_history_client import (
    PlayedGame,
    StandInLeagueClient,
    details_path_of,
    history_identities,
    time_zone,
    timeline_path_of,
)
from test_missed_games_catch_up import (
    FIRST_GAME,
    Machine,
    a_machine,
    games_since,
    names_of,
    note_recorded,
    running,
    until,
)

# What the owner's client gave, whatever page was asked for.
WINDOW: Final = 21
# One catch-up for each start of the app: the next try is ten minutes away.
ONE_TRY: Final = MissedGamesTimings(look_seconds=0.01, question_pause_seconds=0.0)


@pytest.fixture(autouse=True)
def a_machine_in_utc() -> Iterator[None]:
    with time_zone("UTC"):
        yield


def games_played_since(last: PlayedGame, count: int) -> list[PlayedGame]:
    """That many games after a last one, an hour apart: newest first."""
    return [
        PlayedGame(last.game_id + number, last.created_at + datetime.timedelta(hours=number))
        for number in range(count, 0, -1)
    ]


async def catch_up_once(machine: Machine, client: StandInLeagueClient) -> None:
    """Start the app, let it catch up once, and close it."""
    machine.board.set_part("missed", "waiting", "started again")
    async with running(machine.fetcher(ONE_TRY)):
        await until(lambda: said_how_it_went(machine))
        await machine.looks()


def said_how_it_went(machine: Machine) -> bool:
    state, detail = machine.part()
    return state == "ok" or "later" in detail or "once the League client" in detail


def asked_count(client: StandInLeagueClient, game: PlayedGame) -> int:
    return client.asked_paths.count(details_path_of(game))


async def test_a_catch_up_cut_short_goes_on_by_id_once_the_list_holds_the_rest_no_more(
    tmp_path: Path,
) -> None:
    games = games_since(FIRST_GAME, 6)
    client = StandInLeagueClient(list(games), window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        has_stopped = asyncio.Event()
        async with running(machine.fetcher(ONE_TRY)) as stop_requested:

            def stop_after_the_second(path: str) -> None:
                if path == timeline_path_of(games[1]):
                    stop_requested.set()
                    has_stopped.set()

            client.on_question = stop_after_the_second
            await has_stopped.wait()
        assert machine.kept_names() == names_of(games[:2])
        # Weeks go by without the app, and 21 more games: the list holds none of the four left.
        client.on_question = lambda _path: None
        newer_games = games_played_since(games[0], WINDOW)
        client.games[:0] = newer_games
        client.asked_paths.clear()
        await catch_up_once(machine, client)
        assert machine.kept_names() == names_of([*newer_games, *games[:-1]])
        assert machine.part() == (
            "ok",
            "Fetched 27 games played without the app since 28 October; the League client lists"
            " no game before 3 November",
        )
    # The latest first, and none a second time.
    assert [path for path in client.asked_paths if "/v1/games/" in path] == [
        details_path_of(game) for game in [*newer_games, *games[2:-1]]
    ]


async def test_a_list_read_only_in_part_is_remembered_as_far_as_it_came(tmp_path: Path) -> None:
    games = games_since(FIRST_GAME, 3)
    client = StandInLeagueClient(list(games), window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        async with running(machine.fetcher(ONE_TRY)) as stop_requested:

            def stop_at_the_list(path: str) -> None:
                if "products" in path:
                    stop_requested.set()

            client.on_question = stop_at_the_list
            await stop_requested.wait()
        assert machine.kept_names() == []
        client.on_question = lambda _path: None
        client.games[:0] = games_played_since(games[0], WINDOW)
        await catch_up_once(machine, client)
        assert machine.kept_names() == names_of(client.games[:-1])


async def test_games_over_the_most_at_once_are_not_lost_when_the_list_moves_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(missed_games, "MOST_GAMES_AT_ONCE", 3)
    games = games_since(FIRST_GAME, 5)
    client = StandInLeagueClient(list(games), window_game_count=5)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        await catch_up_once(machine, client)
        assert machine.kept_names() == names_of(games[:3])
        newer_games = games_played_since(games[0], 5)
        client.games[:0] = newer_games
        # What is known by id counts among the most at once, after the newer ones.
        await catch_up_once(machine, client)
        assert machine.kept_names() == names_of([*newer_games[:3], *games[:3]])
        assert "no more than 3 are fetched at once" in machine.part()[1]
        await catch_up_once(machine, client)
        await catch_up_once(machine, client)
        assert machine.kept_names() == names_of(client.games[:-1])
        assert machine.part()[0] == "ok"


async def test_a_game_refused_often_while_listed_is_asked_for_anew_by_its_id(
    tmp_path: Path,
) -> None:
    [refused, first] = games_since(FIRST_GAME, 1)
    client = StandInLeagueClient(
        [refused, first],
        window_game_count=WINDOW,
        answers_instead={details_path_of(refused): None},
    )
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)
        for _ in range(missed_games.MOST_TRIES_BY_ID + 2):
            await catch_up_once(machine, client)
        # What the client lists is asked for each time.
        assert asked_count(client, refused) == missed_games.MOST_TRIES_BY_ID + 2
        client.games[:0] = games_played_since(refused, WINDOW)
        client.answers_instead.clear()
        await catch_up_once(machine, client)
        assert machine.kept_names() == names_of(client.games[:-1])


async def machine_with_older_games(
    machine: Machine, client: StandInLeagueClient, older_count: int
) -> list[PlayedGame]:
    """Let the app see a first list and fetch none of it; then the list moves on past it."""
    older_games = games_since(FIRST_GAME, older_count)
    note_recorded(machine.recordings, FIRST_GAME)
    client.games[:] = older_games
    async with running(machine.fetcher(ONE_TRY)) as stop_requested:

        def stop_at_the_list(path: str) -> None:
            if "products" in path:
                stop_requested.set()

        client.on_question = stop_at_the_list
        await stop_requested.wait()
    client.on_question = lambda _path: None
    client.games[:0] = games_played_since(older_games[0], WINDOW)
    client.asked_paths.clear()
    return older_games[:-1]


async def test_a_game_the_client_gives_no_more_is_asked_for_five_times_in_all(
    tmp_path: Path,
) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        [*_, gone, oldest] = await machine_with_older_games(machine, client, 4)
        client.answers_instead = {details_path_of(gone): None}
        await catch_up_once(machine, client)
        # It holds up no other, not the older one either.
        everything_else = [game for game in client.games[:-1] if game != gone]
        assert machine.kept_names() == names_of(everything_else)
        assert asked_count(client, oldest) == 1
        assert machine.part() == (
            "waiting",
            "Fetched 24 games played without the app; the League client did not give 1 more:"
            " asked for again later",
        )
        # Each start of the app asks once more, and knows how often it was asked before.
        for try_number in range(2, missed_games.MOST_TRIES_BY_ID + 3):
            await catch_up_once(machine, client)
            assert asked_count(client, gone) == min(try_number, missed_games.MOST_TRIES_BY_ID)
        assert missed_games.MOST_TRIES_BY_ID == 5
        assert machine.kept_names() == names_of(everything_else)
        assert machine.part() == (
            "ok",
            "Fetched 24 games played without the app since 28 October; the League client lists"
            " no game before 1 November",
        )


async def test_the_fifth_try_is_the_end_of_it_for_the_same_client(tmp_path: Path) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        [gone] = await machine_with_older_games(machine, client, 1)
        client.answers_instead = {details_path_of(gone): None}
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
            await machine.looks()
        assert asked_count(client, gone) == missed_games.MOST_TRIES_BY_ID


async def test_with_nothing_fetched_it_is_not_said_that_no_game_was_played(
    tmp_path: Path,
) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        [gone] = await machine_with_older_games(machine, client, 1)
        client.answers_instead = {details_path_of(gone): None}
        # The newer ones were all recorded.
        note_recorded(machine.recordings, *client.games[:WINDOW])
        said = (
            "ok",
            "Fetched no game played without the app since 28 October; the League client lists"
            " no game before 29 October",
        )
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.part() == said
        # Nor by the next start, which asks for it no more.
        await catch_up_once(machine, client)
        assert machine.part() == said
        assert asked_count(client, gone) == missed_games.MOST_TRIES_BY_ID


async def test_many_older_games_gone_do_not_hold_up_those_behind_them(tmp_path: Path) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        older_games = await machine_with_older_games(machine, client, 12)
        gone_games = older_games[:9]
        client.answers_instead = {details_path_of(game): None for game in gone_games}
        await catch_up_once(machine, client)
        # The client answers, each time, that it has no such game: that is no reason to let it be.
        assert machine.kept_names() == names_of([*client.games[:WINDOW], *older_games[9:]])
        assert [asked_count(client, game) for game in gone_games] == [1] * 9


async def test_a_client_that_fails_over_older_games_is_let_be_after_five(tmp_path: Path) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        older_games = await machine_with_older_games(machine, client, 12)
        client.failing_paths = {details_path_of(game) for game in older_games}
        await catch_up_once(machine, client)
        assert machine.kept_names() == names_of(client.games[:WINDOW])
        assert sum(asked_count(client, game) for game in older_games) == 5


async def test_without_a_puuid_no_game_is_asked_for_by_an_id_known_before(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        older_games = await machine_with_older_games(machine, client, 3)
        client.is_summoner_known = False
        known_path = machine.recordings / MISSED_GAMES_FOLDER / KNOWN_GAMES_NAME
        known_before = known_path.read_text()
        with caplog.at_level("INFO", logger="leagueasymode"):
            await catch_up_once(machine, client)
        assert "the League client gives no PUUID" in caplog.text
        assert machine.kept_names() == names_of(client.games[:WINDOW])
        assert [asked_count(client, game) for game in older_games] == [0, 0, 0]
        # Nor is what it lists put down to anybody.
        assert known_path.read_text() == known_before


async def test_no_line_names_the_player_or_a_game_by_its_id(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    details: set[str] = set()
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        with caplog.at_level("INFO", logger="leagueasymode"):
            [_, gone] = await machine_with_older_games(machine, client, 2)
            client.answers_instead = {details_path_of(gone): None}
            client.on_question = lambda _path: details.add(machine.part()[1])
            async with running(machine.fetcher()):
                await until(lambda: machine.part()[0] == "ok")
        details.add(machine.part()[1])
    said_text = "\n".join([*details, *(record.getMessage() for record in caplog.records)])
    assert "did not give missed-2026-10-29T12-00-00Z by its id 5 times" in said_text
    identities = [*history_identities(), *(str(game.game_id) for game in client.games)]
    assert not [identity for identity in identities if identity in said_text]


class OlderCatchUpLog(BaseModel):
    """The catch-up log as build 270 reads it: any other field, and it takes the log for empty."""

    class GameNotGiven(BaseModel):
        model_config = ConfigDict(extra="forbid", frozen=True)

        without_details: int = 0
        without_timeline: int = 0
        timeline_refused: int = 0

    model_config = ConfigDict(extra="forbid", frozen=True)

    looked_since: datetime.datetime | None = None
    not_given: dict[str, GameNotGiven] = Field(default_factory=dict)


async def test_an_older_build_reads_the_catch_up_log_this_one_leaves(tmp_path: Path) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        [newer_older, gone] = await machine_with_older_games(machine, client, 2)
        client.answers_instead = {
            details_path_of(gone): None,
            timeline_path_of(newer_older): None,
        }
        await catch_up_once(machine, client)
        log_path = machine.recordings / MISSED_GAMES_FOLDER / CATCH_UP_LOG_NAME
        catch_up_log = OlderCatchUpLog.model_validate_json(log_path.read_text())
    assert sorted(
        (tries.without_details, tries.without_timeline) for tries in catch_up_log.not_given.values()
    ) == [(0, 1), (1, 0)]
