import asyncio
import base64
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from aiohttp import web
from pydantic import JsonValue

from leagueasymode.league_client import (
    GAMEFLOW_SESSION_PATH,
    ClientCredentials,
    LeagueClient,
    SharedAnswers,
    find_client_credentials,
    parse_lockfile,
    parse_process_arguments,
)
from leagueasymode.player_intel import MATCH_HISTORY_PATH_TEMPLATE, RANKED_STATS_PATH_TEMPLATE
from local_servers import serve

CLIENT_PASSWORD: Final = "AbC-123_xyz"  # noqa: S105  a stand-in for the password the client picks
CLIENT_DIRECTORY: Final = "/Applications/League of Legends.app/Contents/LoL"
PS_OUTPUT_WITH_CLIENT: Final = "\n".join(
    [
        "/sbin/launchd",
        f"{CLIENT_DIRECTORY}/LeagueClient.app/Contents/MacOS/LeagueClient"
        " --riotclient-app-port=50000",
        f"{CLIENT_DIRECTORY}/LeagueClient.app/Contents/Frameworks/LeagueClientUx Helper.app"
        "/Contents/MacOS/LeagueClientUx Helper --type=renderer",
        f"{CLIENT_DIRECTORY}/LeagueClient.app/Contents/MacOS/LeagueClientUx"
        ' "--riotclient-auth-token=other" "--app-port=54321"'
        f' "--remoting-auth-token={CLIENT_PASSWORD}" "--install-directory={CLIENT_DIRECTORY}"',
    ]
)

SERVER_PASSWORD: Final = "secret"  # noqa: S105  the stand-in server's password
WRONG_PASSWORD: Final = "guess"  # noqa: S105  a password the stand-in server refuses


def test_the_lockfile_gives_the_port_and_the_password() -> None:
    assert parse_lockfile(f"LeagueClient:12345:54321:{CLIENT_PASSWORD}:https") == ClientCredentials(
        port=54321, password=CLIENT_PASSWORD
    )


def test_a_damaged_lockfile_gives_nothing() -> None:
    assert parse_lockfile("LeagueClient:12345") is None
    assert parse_lockfile("LeagueClient:12345:not-a-port:secret:https") is None


def test_the_client_process_arguments_give_the_port_and_the_password() -> None:
    assert parse_process_arguments(PS_OUTPUT_WITH_CLIENT) == ClientCredentials(
        port=54321, password=CLIENT_PASSWORD
    )


def test_no_client_process_gives_nothing() -> None:
    assert parse_process_arguments("/sbin/launchd\n/usr/bin/zsh\n") is None


async def test_the_lockfile_is_read_first(tmp_path: Path) -> None:
    lockfile = tmp_path / "lockfile"
    lockfile_password = "from-lockfile"  # noqa: S105  a stand-in for the password the client picks
    lockfile.write_text(f"LeagueClient:1:40000:{lockfile_password}:https")

    async def list_processes() -> str:
        raise AssertionError("the process list is read only when no lockfile is found")

    credentials = await find_client_credentials([tmp_path / "missing", lockfile], list_processes)
    assert credentials == ClientCredentials(port=40000, password=lockfile_password)


async def test_without_a_lockfile_the_process_list_is_read(tmp_path: Path) -> None:
    async def list_processes() -> str:
        return PS_OUTPUT_WITH_CLIENT

    credentials = await find_client_credentials([tmp_path / "missing"], list_processes)
    assert credentials == ClientCredentials(port=54321, password=CLIENT_PASSWORD)


def client_application(password: str) -> web.Application:
    application = web.Application()
    expected_header = "Basic " + base64.b64encode(f"riot:{password}".encode()).decode()

    async def gameflow_session(request: web.Request) -> web.Response:
        if request.headers.get("Authorization") != expected_header:
            return web.json_response({"message": "unauthorized"}, status=401)
        return web.json_response({"phase": "InProgress", "gameData": {"gameId": 7}})

    application.router.add_get("/lol-gameflow/v1/session", gameflow_session)
    return application


async def test_the_client_answers_with_the_password() -> None:
    async with (
        serve(client_application(SERVER_PASSWORD)) as base_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, base_url, password=SERVER_PASSWORD, tls_context=None)
        answer = await client.get_json("/lol-gameflow/v1/session")
    assert answer == {"phase": "InProgress", "gameData": {"gameId": 7}}


async def test_a_wrong_password_or_a_missing_path_is_no_answer() -> None:
    async with (
        serve(client_application(SERVER_PASSWORD)) as base_url,
        aiohttp.ClientSession() as session,
    ):
        wrong_password = LeagueClient(session, base_url, password=WRONG_PASSWORD, tls_context=None)
        right_password = LeagueClient(session, base_url, password=SERVER_PASSWORD, tls_context=None)
        assert await wrong_password.get_json("/lol-gameflow/v1/session") is None
        assert await right_password.get_json("/lol-match-history/v1/game-timelines/7") is None


async def test_a_client_that_refuses_is_there_and_one_that_quit_is_gone() -> None:
    async with aiohttp.ClientSession() as session:
        async with serve(client_application(SERVER_PASSWORD)) as base_url:
            client = LeagueClient(session, base_url, SERVER_PASSWORD, tls_context=None)
            assert not client.is_gone
            assert await client.get_json("/lol-match-history/v1/game-timelines/7") is None
            assert not client.is_gone
            statuses = [client.last_status]
            assert await client.get_json("/lol-gameflow/v1/session") is not None
            statuses.append(client.last_status)
        assert await client.get_json("/lol-gameflow/v1/session") is None
        assert [*statuses, client.last_status] == [404, 200, None]
        assert client.is_gone


async def test_a_client_that_takes_too_long_is_still_there() -> None:
    application = web.Application()

    async def hang(_request: web.Request) -> web.Response:
        await asyncio.sleep(1)
        return web.json_response({})

    application.router.add_get("/slow", hang)
    async with serve(application) as base_url, aiohttp.ClientSession() as session:
        client = LeagueClient(
            session, base_url, SERVER_PASSWORD, tls_context=None, request_timeout_seconds=0.1
        )
        assert await client.get_json("/slow") is None
    assert not client.is_gone
    assert client.last_status is None


async def test_a_client_that_breaks_the_connection_off_is_still_there() -> None:
    application = web.Application()

    async def break_off(request: web.Request) -> web.Response:
        assert request.transport is not None
        request.transport.close()
        return web.json_response({})

    application.router.add_get("/broken", break_off)
    async with serve(application) as base_url, aiohttp.ClientSession() as session:
        client = LeagueClient(session, base_url, SERVER_PASSWORD, tls_context=None)
        assert await client.get_json("/broken") is None
        assert not client.is_gone
        assert client.last_status is None


def test_the_credentials_never_print_the_password() -> None:
    assert CLIENT_PASSWORD not in repr(ClientCredentials(port=54321, password=CLIENT_PASSWORD))


def counting_client_application(
    requested_paths: list[str], failing: bool = False
) -> web.Application:
    application = web.Application()

    async def ranked_route(request: web.Request) -> web.Response:
        requested_paths.append(request.path_qs)
        if failing:
            return web.json_response({"message": "busy"}, status=429)
        return web.json_response({"queues": []})

    application.router.add_get("/lol-ranked/v1/ranked-stats/{puuid}", ranked_route)
    application.router.add_get("/lol-patch/v1/game-version", ranked_route)
    return application


async def test_clients_sharing_answers_ask_a_shared_question_once() -> None:
    requested_paths: list[str] = []
    shared_answers = SharedAnswers(("/lol-ranked/",))
    async with (
        serve(counting_client_application(requested_paths)) as base_url,
        aiohttp.ClientSession() as session,
    ):
        engines_client = LeagueClient(session, base_url, "", None, shared_answers=shared_answers)
        recorders_client = LeagueClient(session, base_url, "", None, shared_answers=shared_answers)
        first = await engines_client.get_json("/lol-ranked/v1/ranked-stats/puuid-1")
        second = await recorders_client.get_json("/lol-ranked/v1/ranked-stats/puuid-1")
        # A question outside the shared ones is asked each time.
        await engines_client.get_json("/lol-patch/v1/game-version")
        await recorders_client.get_json("/lol-patch/v1/game-version")
    assert first == second == {"queues": []}
    assert requested_paths.count("/lol-ranked/v1/ranked-stats/puuid-1") == 1
    assert requested_paths.count("/lol-patch/v1/game-version") == 2


async def test_a_shared_question_left_unanswered_is_asked_again() -> None:
    requested_paths: list[str] = []
    shared_answers = SharedAnswers(("/lol-ranked/",))
    async with (
        serve(counting_client_application(requested_paths, failing=True)) as base_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, base_url, "", None, shared_answers=shared_answers)
        assert await client.get_json("/lol-ranked/v1/ranked-stats/puuid-1") is None
        assert await client.get_json("/lol-ranked/v1/ranked-stats/puuid-1") is None
    assert len(requested_paths) == 2


async def test_only_the_latest_shared_answers_are_kept() -> None:
    requested_paths: list[str] = []
    shared_answers = SharedAnswers(("/lol-ranked/",), kept_answer_count=2)
    async with (
        serve(counting_client_application(requested_paths)) as base_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, base_url, "", None, shared_answers=shared_answers)
        for puuid in ("puuid-1", "puuid-2", "puuid-3", "puuid-3", "puuid-1"):
            await client.get_json(f"/lol-ranked/v1/ranked-stats/{puuid}")
    # The third answer pushed out the first, which is asked again; the third is still kept.
    assert requested_paths.count("/lol-ranked/v1/ranked-stats/puuid-1") == 2
    assert requested_paths.count("/lol-ranked/v1/ranked-stats/puuid-3") == 1


async def test_a_shared_answer_is_forgotten_once_every_sharer_has_had_it() -> None:
    requested_paths: list[str] = []
    shared_answers = SharedAnswers(("/lol-ranked/",), sharer_count=2)
    async with (
        serve(counting_client_application(requested_paths)) as base_url,
        aiohttp.ClientSession() as session,
    ):
        engines_client = LeagueClient(session, base_url, "", None, shared_answers=shared_answers)
        recorders_client = LeagueClient(session, base_url, "", None, shared_answers=shared_answers)
        for client in (engines_client, recorders_client, recorders_client):
            await client.get_json("/lol-ranked/v1/ranked-stats/puuid-1")
    # Asked once for the two, then again: the answer is not kept once both have it.
    assert requested_paths.count("/lol-ranked/v1/ranked-stats/puuid-1") == 2


async def test_a_shared_answer_is_not_kept_for_a_later_game() -> None:
    # The recorder had an answer the engine never asked for: a game later it is no longer true.
    clock_seconds = [100.0]
    shared_answers = SharedAnswers(("/lol-ranked/",), clock=lambda: clock_seconds[0])
    league_points = [1]

    async def ask() -> JsonValue | None:
        return {"leaguePoints": league_points[0]}

    path = "/lol-ranked/v1/ranked-stats/puuid-1"
    assert await shared_answers.answer(path, ask) == {"leaguePoints": 1}
    league_points[0] = 2
    clock_seconds[0] += 78.0
    # The two may be a game's whole lookups apart, 78 seconds in the slowest recorded game.
    assert await shared_answers.answer(path, ask) == {"leaguePoints": 1}
    assert await shared_answers.answer(path, ask) == {"leaguePoints": 2}
    league_points[0] = 3
    clock_seconds[0] += 300.0
    assert await shared_answers.answer(path, ask) == {"leaguePoints": 3}


@pytest.mark.parametrize("trouble", ["not JSON", "an error", "no answer"])
@pytest.mark.parametrize("path_template", [RANKED_STATS_PATH_TEMPLATE, MATCH_HISTORY_PATH_TEMPLATE])
@pytest.mark.parametrize(
    "puuid",
    ["3f0c9a52-1d7e-4b86-9c04-5ae1d2b7f690", "Kq7_made-up" + "0a-B_9" * 11 + "x"],
)
async def test_no_log_line_says_whose_answer_did_not_come(
    caplog: pytest.LogCaptureFixture, trouble: str, path_template: str, puuid: str
) -> None:
    async def answer(request: web.Request) -> web.Response:
        if trouble == "no answer" and request.transport is not None:
            request.transport.close()
        return web.Response(
            status=500 if trouble == "an error" else 200, text="<html>", content_type="text/html"
        )

    application = web.Application()
    application.router.add_get("/{client_path:.+}", answer)
    async with serve(application) as base_url, aiohttp.ClientSession() as session:
        client = LeagueClient(session, base_url, SERVER_PASSWORD, tls_context=None)
        with caplog.at_level("DEBUG", logger="leagueasymode"):
            assert await client.get_json(path_template.format(puuid=puuid)) is None
            assert await client.get_json(GAMEFLOW_SESSION_PATH) is None
    [players_line, session_line] = caplog.messages
    assert puuid not in players_line
    assert path_template.format(puuid="<player>") in players_line
    # What names nobody is said whole.
    assert GAMEFLOW_SESSION_PATH in session_line


async def test_one_who_stops_waiting_for_a_shared_answer_leaves_it_to_the_other() -> None:
    # The engine drops its lookups when a new game starts; the recorder goes on with its own.
    shared_answers = SharedAnswers(("/lol-ranked/",))
    asked_paths: list[str] = []
    can_answer = asyncio.Event()

    async def ask() -> JsonValue | None:
        asked_paths.append("asked")
        await can_answer.wait()
        return {"queues": []}

    path = "/lol-ranked/v1/ranked-stats/puuid-1"
    engine_task = asyncio.create_task(shared_answers.answer(path, ask))
    recorder_task = asyncio.create_task(shared_answers.answer(path, ask))
    await asyncio.sleep(0)
    engine_task.cancel()
    await asyncio.wait([engine_task])
    assert engine_task.cancelled()
    can_answer.set()
    assert await recorder_task == {"queues": []}
    assert len(asked_paths) == 1
