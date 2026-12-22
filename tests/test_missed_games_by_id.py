"""The missed games that the client's list holds no more, asked for by the ids known of them."""

import asyncio
import datetime
import json
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final

import pytest
from pydantic import BaseModel, ConfigDict, Field

from leagueasymode import missed_games
from leagueasymode.match_history import KNOWN_GAMES_NAME, KnownGames
from leagueasymode.missed_games import CATCH_UP_LOG_NAME, MissedGamesTimings
from leagueasymode.recording.sender import MISSED_GAMES_FOLDER
from local_servers import serve
from match_history_client import (
    OWN_PUUID,
    PlayedGame,
    StandInLeagueClient,
    details_path_of,
    history_identities,
    page_path,
    puuid_of_player,
    time_zone,
    timeline_path_of,
)
from test_match_history import recording_of
from test_missed_games_catch_up import (
    FIRST_GAME,
    SUMMONER_PATH,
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
            # The fifth settles it at once: nothing is left to wait for.
            is_settled = try_number >= missed_games.MOST_TRIES_BY_ID
            assert machine.part()[0] == ("ok" if is_settled else "waiting")
        assert missed_games.MOST_TRIES_BY_ID == 5
        assert machine.kept_names() == names_of(everything_else)
        assert machine.part() == (
            "ok",
            "Fetched 24 games played without the app since 28 October; the League client lists"
            " no game before 1 November; 1 older game asked for by its id did not come, and is"
            " asked for no more",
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
            " no game before 29 October; 1 older game asked for by its id did not come, and is"
            " asked for no more",
        )
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.part() == said
        # Nor by the next start, which asks for it no more.
        await catch_up_once(machine, client)
        assert machine.part() == said
        assert asked_count(client, gone) == missed_games.MOST_TRIES_BY_ID


@pytest.mark.parametrize(
    ("trouble", "last_answer"),
    [("gone", "HTTP 404"), ("failing", "HTTP 500"), ("broken off", "no answer")],
)
async def test_how_the_client_refused_a_game_given_up_is_in_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, trouble: str, last_answer: str
) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        older_games = await machine_with_older_games(machine, client, 3)
        older_paths = {details_path_of(game) for game in older_games}
        client.answers_instead = dict.fromkeys(older_paths if trouble == "gone" else ())
        client.failing_paths = older_paths if trouble == "failing" else set()
        client.broken_off_paths = older_paths if trouble == "broken off" else set()
        with caplog.at_level("INFO", logger="leagueasymode"):
            async with running(machine.fetcher()):
                await until(lambda: machine.part()[0] == "ok")
        assert machine.part()[1].endswith(
            "; 3 older games asked for by their ids did not come, and are asked for no more"
        )
    given_up_lines = [line for line in caplog.messages if "did not give missed-" in line]
    assert given_up_lines == [
        f"the League client did not give missed-{game.created_at:%Y-%m-%dT%H-%M-%SZ} by its id"
        f" 5 times ({last_answer} the last time): asked for no more"
        for game in older_games
    ]


async def test_while_a_listed_game_is_left_the_page_says_what_is_given_up_too(
    tmp_path: Path,
) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        older_games = await machine_with_older_games(machine, client, 2)
        # The client lists the newest and never gives it: that one is waited for without end.
        refused_games = [client.games[0], *older_games]
        client.answers_instead = {details_path_of(game): None for game in refused_games}
        for _ in range(missed_games.MOST_TRIES_BY_ID):
            await catch_up_once(machine, client)
        assert machine.part() == (
            "waiting",
            "Fetched 20 games played without the app; the League client did not give 1 more:"
            " asked for again later; 2 older games asked for by their ids did not come, and are"
            " asked for no more",
        )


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
        assert [asked_count(client, game) for game in older_games] == [1] * 5 + [0] * 7
        # The next five have their turn before any is asked for again, and so on.
        await catch_up_once(machine, client)
        assert [asked_count(client, game) for game in older_games] == [1] * 10 + [0] * 2
        await catch_up_once(machine, client)
        assert [asked_count(client, game) for game in older_games] == [2] * 3 + [1] * 9


async def test_older_games_that_fail_do_not_hold_up_a_listed_one_asked_for_again(
    tmp_path: Path,
) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        older_games = await machine_with_older_games(machine, client, 12)
        [newest, *others] = client.games[:WINDOW]
        client.failing_paths = {
            timeline_path_of(newest),
            *(details_path_of(game) for game in older_games),
        }
        await catch_up_once(machine, client)
        assert machine.kept_names() == names_of(others)
        client.failing_paths.discard(timeline_path_of(newest))
        # Seven older games were not asked for yet, and it was: it comes first all the same.
        client.asked_paths.clear()
        await catch_up_once(machine, client)
        assert machine.kept_names() == names_of([newest, *others])
    asked_games = [path for path in client.asked_paths if "/v1/games/" in path]
    assert asked_games == [
        details_path_of(newest),
        *(details_path_of(game) for game in older_games[5:10]),
    ]


async def test_listed_games_that_are_refused_do_not_hold_up_the_older_ones(tmp_path: Path) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        older_games = await machine_with_older_games(machine, client, 3)
        # The client lists them, and gives none: they are asked for each time, without end.
        listed_games = client.games[:WINDOW]
        client.answers_instead = {details_path_of(game): None for game in listed_games}
        await catch_up_once(machine, client)
        assert machine.kept_names() == names_of(older_games)
        assert sum(asked_count(client, game) for game in listed_games) == 5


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


async def test_a_client_that_fails_to_say_once_who_is_signed_in_is_asked_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    games = played_since_october()
    client = StandInLeagueClient(list(games), window_game_count=WINDOW)
    client.failing_paths = {SUMMONER_PATH}
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded_with_lists(machine.recordings, games, 59, 39)
        with caplog.at_level("INFO", logger="leagueasymode"):
            # The games it lists are fetched all the same, and it is said that this is not all.
            await catch_up_once(machine, client)
        assert "the League client gives no PUUID (HTTP 500)" in caplog.text
        assert machine.kept_names() == names_of(games[:WINDOW])
        assert machine.part() == (
            "waiting",
            "Fetched 21 games played without the app since 28 October; the League client lists"
            " no game before 17 November; older games are not asked for, as the client does not"
            " say who is signed in: asked again later",
        )

        def know_the_player_the_next_time(path: str) -> None:
            if path == page_path(0, player="current-summoner"):
                client.failing_paths.clear()

        client.on_question = know_the_player_the_next_time
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of([*games[:WINDOW], *games[40:59]])
        assert "signed in" not in machine.part()[1]


async def test_a_client_that_never_says_who_is_signed_in_is_let_be_after_five(
    tmp_path: Path,
) -> None:
    client = StandInLeagueClient([], window_game_count=WINDOW, is_summoner_known=False)
    client.games = played_since_october()
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
            await machine.looks()
            assert client.asked_paths.count(SUMMONER_PATH) == 5
            # The page goes on saying so, for nothing older was asked for.
            assert machine.part() == (
                "ok",
                "Fetched 21 games played without the app since 28 October; the League client"
                " lists no game before 17 November; older games are not asked for, as the client"
                " does not say who is signed in",
            )
            # The next start of the client is asked anew.
            client.is_summoner_known = True
            machine.client_password = "second"  # noqa: S105  a stand-in
            await until(lambda: machine.part()[0] == "ok" and "signed in" not in machine.part()[1])


async def test_who_is_signed_in_is_no_matter_when_the_list_holds_every_game(
    tmp_path: Path,
) -> None:
    client = StandInLeagueClient(games_since(FIRST_GAME, 3), is_summoner_known=False)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
            await machine.looks()
        assert client.asked_paths.count(SUMMONER_PATH) == 1
        assert machine.part()[1] == "Fetched 3 games played without the app since 28 October"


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


# Another player's games, which the recordings' other lists hold: none created when one of the
# player's was, for a fetched game is known by its creation.
OTHERS_GAMES: Final = [
    PlayedGame(
        6000000001 + number, FIRST_GAME.created_at + datetime.timedelta(hours=5 * number, minutes=7)
    )
    for number in range(30)
]


def note_recorded_with_lists(recordings: Path, games: Sequence[PlayedGame], *places: int) -> None:
    """Record some of a player's games, each with the ten players' lists as its start found them.

    The games are newest first, and the player's own list holds the 21 created before.
    """
    for place in places:
        lists = {puuid_of_player(number): OTHERS_GAMES[number:][:WINDOW] for number in range(2, 11)}
        lists[OWN_PUUID] = list(games[place + 1 :][:WINDOW])
        recording_of(recordings, games[place], lists).close()


def played_since_october() -> list[PlayedGame]:
    """Sixty games, newest first, twelve hours apart; the oldest is the first one recorded."""
    return [
        PlayedGame(
            FIRST_GAME.game_id + number,
            FIRST_GAME.created_at + datetime.timedelta(hours=12 * number),
        )
        for number in range(59, -1, -1)
    ]


async def test_games_named_by_the_recordings_alone_are_fetched_by_their_ids(
    tmp_path: Path,
) -> None:
    games = played_since_october()
    client = StandInLeagueClient(list(games), window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        # Recorded: the first, and one of 7 November, whose list goes back 21 games. The games
        # after it are named by nothing, down to where the client's list starts.
        note_recorded_with_lists(machine.recordings, games, 59, 39)
        await catch_up_once(machine, client)
        [unknown_first, unknown_last] = [21, 38]
        assert machine.kept_names() == names_of([*games[:unknown_first], *games[40:59]])
        assert machine.part() == (
            "ok",
            "Fetched 40 games played without the app since 28 October; the League client lists"
            " no game before 17 November",
        )
        assert [asked_count(client, game) for game in games[unknown_first : unknown_last + 1]] == [
            0
        ] * 18
    asked_ids = {int(path.rsplit("/", 1)[1]) for path in client.asked_paths if "/v1/game" in path}
    assert not asked_ids.intersection(game.game_id for game in OTHERS_GAMES)
    # The latest first, the listed ones before those known by their id alone.
    assert [path for path in client.asked_paths if "/v1/games/" in path] == [
        details_path_of(game) for game in [*games[:unknown_first], *games[40:59]]
    ]


async def test_a_restart_midway_goes_on_and_some_are_gone_for_good(tmp_path: Path) -> None:
    games = played_since_october()
    gone_games = [games[42], games[50], games[57]]
    client = StandInLeagueClient(
        list(games),
        window_game_count=WINDOW,
        answers_instead={details_path_of(game): None for game in gone_games},
    )
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded_with_lists(machine.recordings, games, 59, 39)
        has_stopped = asyncio.Event()
        async with running(machine.fetcher(ONE_TRY)) as stop_requested:

            def stop_among_the_older(path: str) -> None:
                if path == timeline_path_of(games[45]):
                    stop_requested.set()
                    has_stopped.set()

            client.on_question = stop_among_the_older
            await has_stopped.wait()
        kept_before = machine.kept_names()
        assert names_of([games[45]])[0] in kept_before
        assert names_of([games[46]])[0] not in kept_before
        client.on_question = lambda _path: None
        for _ in range(missed_games.MOST_TRIES_BY_ID + 1):
            await catch_up_once(machine, client)
        given_games = [game for game in games[40:59] if game not in gone_games]
        assert machine.kept_names() == names_of([*games[:21], *given_games])
        assert [asked_count(client, game) for game in gone_games] == [5, 5, 5]
        assert {asked_count(client, game) for game in given_games} == {1}
        assert machine.part()[0] == "ok"


async def test_what_a_recording_holds_or_was_fetched_or_is_too_old_is_not_asked_for(
    tmp_path: Path,
) -> None:
    games = played_since_october()
    client = StandInLeagueClient(list(games), window_game_count=WINDOW)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        # The first recording is the 55th: the list of it names older games.
        note_recorded_with_lists(machine.recordings, games, 54, 39)
        # Known by its id alone, for the Mac's clock was two hours off;
        off_by_hours = PlayedGame(
            games[50].game_id, games[50].created_at - datetime.timedelta(hours=2)
        )
        recording_of(machine.recordings, off_by_hours, {}).close()
        # by its start alone, for the client gave no id; and by its start in the sent log.
        recording_of(machine.recordings, games[48], {}, names_its_game=False).close()
        sent_start = games[46].created_at + datetime.timedelta(seconds=21)
        (machine.recordings / "sent-games.json").write_text(
            json.dumps({"sent": [f"game-{sent_start:%Y-%m-%dT%H-%M-%SZ}"]})
        )
        # And one was fetched and sent before, by its name in the sent log beside the others.
        missed_directory = machine.recordings / MISSED_GAMES_FOLDER
        missed_directory.mkdir()
        fetched_stem = names_of([games[44]])[0].removesuffix(".jsonl.xz")
        (missed_directory / "sent-games.json").write_text(json.dumps({"sent": [fetched_stem]}))
        await catch_up_once(machine, client)
        assert machine.part()[0] == "ok"
    assert [asked_count(client, game) for game in games[39:]] == [
        # 39: recorded; 44, 46, 48 and 50 as above; from 54 on recorded or older than the first.
        *[0, 1, 1, 1, 1, 0, 1, 0, 1, 0, 1, 0, 1, 1, 1],
        *[0] * 6,
    ]


async def test_a_recording_is_not_read_again_by_the_next_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    games = played_since_october()
    client = StandInLeagueClient(list(games), window_game_count=WINDOW)
    read_names: list[str] = []
    reading_threads: set[threading.Thread] = set()
    read_recording = KnownGames.read_recording

    def noting_read(known: KnownGames, recording_path: Path) -> None:
        read_names.append(recording_path.name)
        reading_threads.add(threading.current_thread())
        read_recording(known, recording_path)

    monkeypatch.setattr(KnownGames, "read_recording", noting_read)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded_with_lists(machine.recordings, games, 59, 39)
        # A copy lies among them, whose players and ids are made up.
        copy = PlayedGame(4, games[38].created_at)
        copied_path = recording_of(machine.recordings, copy, {OWN_PUUID: OTHERS_GAMES}).close()
        copied_path.rename(
            copied_path.with_name(copied_path.name.replace(".jsonl", "-anonymized.jsonl"))
        )
        await catch_up_once(machine, client)
        assert len(read_names) == 2
        # Never by the thread the overlay is served from.
        assert threading.main_thread() not in reading_threads
        kept_names = machine.kept_names()
        read_names.clear()
        await catch_up_once(machine, client)
        assert read_names == []
        # One more game was recorded since.
        note_recorded_with_lists(machine.recordings, games, 21)
        await catch_up_once(machine, client)
        assert len(read_names) == 1
        # Its list names the 17 that nothing named before; the copy hides the one it is of.
        assert len(machine.kept_names()) == len(kept_names) + 16


async def test_the_reading_is_given_up_for_a_game_and_goes_on_where_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    games = played_since_october()
    client = StandInLeagueClient(list(games), window_game_count=WINDOW)
    read_names: list[str] = []
    read_recording = KnownGames.read_recording
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded_with_lists(machine.recordings, games, 59, 50, 39)

        def reading_as_a_game_starts(known: KnownGames, recording_path: Path) -> None:
            read_names.append(recording_path.name)
            read_recording(known, recording_path)
            machine.game.is_running = len(read_names) == 1

        monkeypatch.setattr(KnownGames, "read_recording", reading_as_a_game_starts)
        async with running(machine.fetcher()):
            await until(lambda: machine.game.is_running)
            await machine.looks()
            assert len(read_names) == 1
            assert machine.part() == ("waiting", "Looked for after this game")
            assert not [path for path in client.asked_paths if "/v1/games/" in path]
            machine.game.is_running = False
            await until(lambda: machine.part()[0] == "ok")
        # Each was read once in all.
        assert len(read_names) == len(set(read_names)) == 3
        assert machine.kept_names() == names_of([*games[:21], *games[40:50], *games[51:59]])


async def test_the_games_asked_for_by_id_are_those_of_whoever_is_signed_in(tmp_path: Path) -> None:
    games = played_since_october()
    others_puuid = puuid_of_player(2)
    async with a_machine(tmp_path) as machine:
        note_recorded_with_lists(machine.recordings, games, 59, 39)
        # Another player of those games has signed in to the client here.
        client = StandInLeagueClient(
            [*OTHERS_GAMES[::-1], *games], window_game_count=5, player_puuid=others_puuid
        )
        async with serve(client.application()) as machine.client_url:
            await catch_up_once(machine, client)
            asked_ids = {int(p.rsplit("/", 1)[1]) for p in client.asked_paths if "/v1/games/" in p}
            # The five listed, and those that the lists of theirs in the recordings hold.
            others_known = [*OTHERS_GAMES[2 : 2 + WINDOW], *OTHERS_GAMES[-5:]]
            assert asked_ids == {game.game_id for game in others_known}
            # The player here signs in again.
            client.games = list(games)
            client.window_game_count = WINDOW
            client.player_puuid = OWN_PUUID
            client.asked_paths.clear()
            await catch_up_once(machine, client)
            own_ids = {int(p.rsplit("/", 1)[1]) for p in client.asked_paths if "/v1/games/" in p}
        assert own_ids == {game.game_id for game in [*games[:21], *games[40:59]]}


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
