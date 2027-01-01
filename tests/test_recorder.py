import asyncio
import dataclasses
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from aiohttp import web
from pydantic import JsonValue

from game_payloads import (
    CHAMPION_IDS,
    DEFAULT_PLAYERS,
    GAME_ID,
    PastGame,
    all_game_data,
    champion_summary,
    game_start_event,
    gameflow_session,
    loading_screen_answer,
    match_history,
    past_game_id,
    puuid_of,
    ranked_stats,
)
from leagueasymode import recorder
from leagueasymode.crash_reports import ErrorReporter, keep_running
from leagueasymode.engine_status import StatusBoard
from leagueasymode.game_api import GameApiClient
from leagueasymode.league_client import LeagueClient
from leagueasymode.recorder import RecorderTimings, record_games, record_one_game
from leagueasymode.recording.file_format import ClientResource, RecordingEnded
from leagueasymode.recording.reader import iter_game_frames, iter_recording_lines
from leagueasymode.recording.sender import finish_interrupted_recordings
from leagueasymode.recording.writer import RecordingWriter
from local_servers import serve, unused_local_url

FAST_TIMINGS: Final = RecorderTimings(
    poll_interval_seconds=0.01,
    idle_poll_interval_seconds=0.01,
    game_end_grace_seconds=0.3,
    timeline_wait_seconds=1.0,
    timeline_retry_seconds=0.02,
    lookup_pause_seconds=0.0,
)
STAND_IN_PASSWORD: Final = "stand-in"  # noqa: S105  the stand-in client's password
TIMELINE: Final[JsonValue] = {"frames": [{"timestamp": 0, "participantFrames": {}}]}


def game_time_of(payload: JsonValue) -> JsonValue:
    game_data = payload.get("gameData") if isinstance(payload, dict) else None
    return game_data.get("gameTime") if isinstance(game_data, dict) else None


def game_end_event(event_time: float) -> dict[str, JsonValue]:
    return {"EventID": 9, "EventName": "GameEnd", "EventTime": event_time, "Result": "Win"}


def scripted_game(answers: list[JsonValue | None]) -> web.Application:
    """Answer each request with the next item; None, or running out, is the game not answering."""
    remaining_answers = list(answers)
    application = web.Application()

    async def all_game_data_route(_request: web.Request) -> web.Response:
        answer = remaining_answers.pop(0) if remaining_answers else None
        if answer is None:
            return web.json_response({"errorCode": "RESOURCE_NOT_FOUND"}, status=404)
        return web.json_response(answer)

    application.router.add_get("/liveclientdata/allgamedata", all_game_data_route)
    return application


END_OF_GAME_STATS: Final[JsonValue] = {"gameId": GAME_ID, "gameLength": 1834, "teams": []}


def stand_in_client(timeline_misses: int, session: JsonValue | None = None) -> web.Application:
    """A League client whose timeline turns up after a few tries, as it does after a real game. Its
    gameflow session is the built game's unless one is given."""
    application = web.Application()
    timeline_requests: list[int] = []

    async def session_route(_request: web.Request) -> web.Response:
        return web.json_response(session if session is not None else gameflow_session())

    async def items_route(_request: web.Request) -> web.Response:
        return web.json_response([{"id": 1001, "name": "Boots", "priceTotal": 300}])

    async def timeline_route(_request: web.Request) -> web.Response:
        timeline_requests.append(1)
        if len(timeline_requests) <= timeline_misses:
            return web.json_response({"message": "not found"}, status=404)
        return web.json_response(TIMELINE)

    application.router.add_get("/lol-gameflow/v1/session", session_route)
    application.router.add_get("/lol-game-data/assets/v1/items.json", items_route)

    async def end_of_game_route(_request: web.Request) -> web.Response:
        return web.json_response(END_OF_GAME_STATS)

    application.router.add_get(f"/lol-match-history/v1/game-timelines/{GAME_ID}", timeline_route)
    application.router.add_get("/lol-end-of-game/v1/eog-stats-block", end_of_game_route)
    return application


def a_game_of(snapshot_count: int, ends_with_game_end: bool) -> list[JsonValue | None]:
    loading: list[JsonValue | None] = [None, None]
    snapshots: list[JsonValue | None] = [
        all_game_data(float(index), [game_start_event()]) for index in range(snapshot_count)
    ]
    if ends_with_game_end:
        snapshots.append(
            all_game_data(
                float(snapshot_count), [game_start_event(), game_end_event(float(snapshot_count))]
            )
        )
    return loading + snapshots


async def record(
    tmp_path: Path,
    game_answers: list[JsonValue | None],
    client_application: web.Application | None,
) -> Path:
    async with serve(scripted_game(game_answers)) as game_url, aiohttp.ClientSession() as session:
        game_api = GameApiClient(session, game_url, tls_context=None)
        if client_application is None:
            recording_path = await record_one_game(game_api, no_client(), tmp_path, FAST_TIMINGS)
        else:
            async with serve(client_application) as client_url:
                recording_path = await record_one_game(
                    game_api, client_at(session, client_url), tmp_path, FAST_TIMINGS
                )
    assert recording_path is not None
    return recording_path


def client_at(
    session: aiohttp.ClientSession, client_url: str
) -> Callable[[], Awaitable[LeagueClient | None]]:
    async def connect() -> LeagueClient | None:
        return LeagueClient(session, client_url, password=STAND_IN_PASSWORD, tls_context=None)

    return connect


def no_client() -> Callable[[], Awaitable[LeagueClient | None]]:
    async def connect() -> LeagueClient | None:
        return None

    return connect


async def test_a_whole_game_is_recorded_with_the_clients_data_and_timeline(tmp_path: Path) -> None:
    recording_path = await record(
        tmp_path, a_game_of(5, ends_with_game_end=True), stand_in_client(timeline_misses=2)
    )
    assert recording_path.name.startswith("game-") and recording_path.name.endswith(".jsonl.xz")
    game_times = [game_time_of(frame.payload) for frame in iter_game_frames(recording_path)]
    assert game_times == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
    lines = list(iter_recording_lines(recording_path))
    resources = {line.path: line.payload for line in lines if isinstance(line, ClientResource)}
    assert resources["/lol-gameflow/v1/session"] == gameflow_session()
    assert resources["/lol-game-data/assets/v1/items.json"] == [
        {"id": 1001, "name": "Boots", "priceTotal": 300}
    ]
    assert resources[f"/lol-match-history/v1/game-timelines/{GAME_ID}"] == TIMELINE
    assert isinstance(lines[-1], RecordingEnded)
    assert lines[-1].reason == "game ended"


async def test_without_the_client_the_game_is_still_recorded(tmp_path: Path) -> None:
    recording_path = await record(tmp_path, a_game_of(3, ends_with_game_end=True), None)
    lines = list(iter_recording_lines(recording_path))
    assert len(list(iter_game_frames(recording_path))) == 4
    assert not [line for line in lines if isinstance(line, ClientResource)]


async def test_a_game_that_stops_answering_is_closed_after_the_grace_period(tmp_path: Path) -> None:
    recording_path = await record(tmp_path, a_game_of(3, ends_with_game_end=False), None)
    last_line = list(iter_recording_lines(recording_path))[-1]
    assert isinstance(last_line, RecordingEnded)
    assert last_line.reason == "the game stopped answering"


async def test_a_timeline_that_never_comes_is_given_up_on(tmp_path: Path) -> None:
    recording_path = await record(
        tmp_path, a_game_of(2, ends_with_game_end=True), stand_in_client(timeline_misses=10_000)
    )
    paths = [
        line.path
        for line in iter_recording_lines(recording_path)
        if isinstance(line, ClientResource)
    ]
    assert f"/lol-match-history/v1/game-timelines/{GAME_ID}" not in paths
    assert "/lol-gameflow/v1/session" in paths


async def test_stopping_mid_game_keeps_what_was_recorded(tmp_path: Path) -> None:
    endless_game = [all_game_data(float(index), [game_start_event()]) for index in range(200)]
    async with (
        serve(scripted_game(list(endless_game))) as game_url,
        aiohttp.ClientSession() as session,
    ):
        game_api = GameApiClient(session, game_url, tls_context=None)
        stop_requested = asyncio.Event()
        recording_task = asyncio.create_task(
            record_one_game(game_api, no_client(), tmp_path, FAST_TIMINGS, stop_requested)
        )
        await asyncio.sleep(0.3)
        stop_requested.set()
        recording_path = await recording_task
    assert recording_path is not None
    last_line = list(iter_recording_lines(recording_path))[-1]
    assert isinstance(last_line, RecordingEnded)
    assert last_line.reason == "recording stopped"
    assert len(list(iter_game_frames(recording_path))) > 3


async def test_a_stop_early_in_a_game_does_not_wait_for_the_questions_about_its_players(
    tmp_path: Path,
) -> None:
    # An engine asked to stop in the game's first minute went through all its questions first, up
    # to 40 seconds of them, while the app's next engine recorded the same game beside it.
    client_application = stand_in_client(timeline_misses=0)
    asked_about: list[str] = []
    is_asking_about_players = asyncio.Event()

    async def about_a_player_route(request: web.Request) -> web.Response:
        asked_about.append(request.path)
        is_asking_about_players.set()
        # The stop comes while this one is being answered.
        await asyncio.sleep(0.05)
        return web.json_response(ranked_stats("GOLD", "I", 75, 20, 18))

    client_application.router.add_get("/lol-ranked/v1/ranked-stats/{puuid}", about_a_player_route)
    client_application.router.add_get(
        "/lol-match-history/v1/products/lol/{puuid}/matches", about_a_player_route
    )
    status = StatusBoard()
    stop_requested = asyncio.Event()
    async with (
        serve(an_endless_game()) as game_url,
        serve(client_application) as client_url,
        aiohttp.ClientSession() as session,
    ):
        recording_task = asyncio.create_task(
            record_one_game(
                GameApiClient(session, game_url, tls_context=None),
                client_at(session, client_url),
                tmp_path,
                dataclasses.replace(FAST_TIMINGS, lookup_pause_seconds=0.02),
                stop_requested,
                status=status,
            )
        )
        await asyncio.wait_for(is_asking_about_players.wait(), timeout=5)
        stop_requested.set()
        recording_path = await asyncio.wait_for(recording_task, timeout=5)
    assert len(asked_about) == 1
    assert recording_path is not None
    lines = list(iter_recording_lines(recording_path))
    assert isinstance(lines[-1], RecordingEnded)
    assert lines[-1].reason == "recording stopped"
    # The answer the stop came upon is kept.
    recorded_paths = [line.path for line in lines if isinstance(line, ClientResource)]
    assert asked_about[0] in recorded_paths


async def test_nothing_is_written_until_a_game_answers(tmp_path: Path) -> None:
    async with aiohttp.ClientSession() as session:
        game_api = GameApiClient(session, unused_local_url(), tls_context=None)
        stop_requested = asyncio.Event()
        waiting = asyncio.create_task(
            record_one_game(game_api, no_client(), tmp_path, FAST_TIMINGS, stop_requested)
        )
        await asyncio.sleep(0.2)
        stop_requested.set()
        recording_path = await waiting
    assert recording_path is None
    assert await asyncio.to_thread(lambda: list(tmp_path.iterdir())) == []


async def test_each_players_rank_and_recent_games_are_recorded(tmp_path: Path) -> None:
    client_application = stand_in_client(timeline_misses=0)
    zed_puuid = puuid_of(DEFAULT_PLAYERS[7])

    async def summary_route(_request: web.Request) -> web.Response:
        return web.json_response(champion_summary())

    async def ranked_route(_request: web.Request) -> web.Response:
        return web.json_response(ranked_stats("GOLD", "I", 75, 20, 18))

    async def history_route(request: web.Request) -> web.Response:
        return web.json_response(match_history(request.match_info["puuid"], []))

    client_application.router.add_get(
        "/lol-game-data/assets/v1/champion-summary.json", summary_route
    )
    client_application.router.add_get("/lol-ranked/v1/ranked-stats/{puuid}", ranked_route)
    client_application.router.add_get(
        "/lol-match-history/v1/products/lol/{puuid}/matches", history_route
    )
    recording_path = await record(
        tmp_path, a_game_of(5, ends_with_game_end=True), client_application
    )
    paths = {
        line.path
        for line in iter_recording_lines(recording_path)
        if isinstance(line, ClientResource)
    }
    assert f"/lol-ranked/v1/ranked-stats/{zed_puuid}" in paths
    assert f"/lol-match-history/v1/products/lol/{zed_puuid}/matches?begIndex=0&endIndex=20" in paths


async def test_a_likely_junglers_past_jungle_timelines_are_recorded(tmp_path: Path) -> None:
    client_application = stand_in_client(timeline_misses=0)
    vi_puuid = puuid_of(DEFAULT_PLAYERS[6])
    vi_id = CHAMPION_IDS["Vi"]
    past_timeline_ids: list[str] = []

    async def summary_route(_request: web.Request) -> web.Response:
        return web.json_response(champion_summary())

    async def history_route(request: web.Request) -> web.Response:
        puuid = request.match_info["puuid"]
        past_games = (
            [PastGame(vi_id, "JUNGLE", "NONE", is_win=True) for _ in range(3)]
            if puuid == vi_puuid
            else []
        )
        return web.json_response(match_history(puuid, past_games))

    async def past_timeline_route(request: web.Request) -> web.Response:
        past_timeline_ids.append(request.match_info["game_id"])
        return web.json_response(TIMELINE)

    client_application.router.add_get(
        "/lol-game-data/assets/v1/champion-summary.json", summary_route
    )
    client_application.router.add_get(
        "/lol-match-history/v1/products/lol/{puuid}/matches", history_route
    )
    client_application.router.add_get(
        "/lol-match-history/v1/game-timelines/{game_id}", past_timeline_route
    )
    recording_path = await record(
        tmp_path, a_game_of(5, ends_with_game_end=True), client_application
    )
    paths = {
        line.path
        for line in iter_recording_lines(recording_path)
        if isinstance(line, ClientResource)
    }
    past_game_paths = {
        f"/lol-match-history/v1/game-timelines/{past_game_id(index)}" for index in range(3)
    }
    assert past_game_paths <= paths
    assert len(past_timeline_ids) == len(past_game_paths)


async def test_each_recorded_game_is_handed_on_once_its_recording_is_closed(tmp_path: Path) -> None:
    handed_on: list[Path] = []

    async def on_recorded(recording_path: Path) -> None:
        handed_on.append(recording_path)
        message = "scoring failed"
        raise RuntimeError(message)

    async with (
        serve(scripted_game(a_game_of(3, ends_with_game_end=True))) as game_url,
        aiohttp.ClientSession() as session,
    ):
        game_api = GameApiClient(session, game_url, tls_context=None)
        recording_path = await record_one_game(
            game_api, no_client(), tmp_path, FAST_TIMINGS, on_recorded=on_recorded
        )
    # A failure after the recording is closed leaves the recording as it is.
    assert recording_path is not None
    assert handed_on == [recording_path]
    assert isinstance(list(iter_recording_lines(recording_path))[-1], RecordingEnded)


async def test_the_end_of_game_stats_are_handed_on_before_the_timeline(tmp_path: Path) -> None:
    handed_on: list[tuple[JsonValue, bool]] = []

    def recording_has_a_timeline() -> bool:
        return any("game-timelines" in path.read_text() for path in tmp_path.glob("*.jsonl"))

    async def on_end_of_game(stats: JsonValue) -> None:
        # The timeline is not in the recording yet when the stats are handed on (phase 11.7).
        handed_on.append((stats, await asyncio.to_thread(recording_has_a_timeline)))

    async with (
        serve(scripted_game(a_game_of(3, ends_with_game_end=True))) as game_url,
        aiohttp.ClientSession() as session,
        serve(stand_in_client(timeline_misses=2)) as client_url,
    ):
        await record_one_game(
            GameApiClient(session, game_url, tls_context=None),
            client_at(session, client_url),
            tmp_path,
            FAST_TIMINGS,
            on_end_of_game=on_end_of_game,
        )
    assert handed_on == [(END_OF_GAME_STATS, False)]


async def test_champion_details_are_asked_for_when_the_first_answer_is_the_loading_screen(
    tmp_path: Path,
) -> None:
    # Audit DQ-02: the owner's ARAM of 2026-10-29 18:07 first answered from the loading screen,
    # with no players, and its recording got no champion details. The gameflow session names every
    # champion already.
    client_application = stand_in_client(timeline_misses=0)

    async def summary_route(_request: web.Request) -> web.Response:
        return web.json_response(champion_summary())

    async def details_route(request: web.Request) -> web.Response:
        return web.json_response({"id": int(request.match_info["champion_id"])})

    client_application.router.add_get(
        "/lol-game-data/assets/v1/champion-summary.json", summary_route
    )
    client_application.router.add_get(
        "/lol-game-data/assets/v1/champions/{champion_id}.json", details_route
    )
    answers = [None, loading_screen_answer(), *a_game_of(3, ends_with_game_end=True)[2:]]
    recording_path = await record(tmp_path, answers, client_application)
    paths = {
        line.path
        for line in iter_recording_lines(recording_path)
        if isinstance(line, ClientResource)
    }
    assert {
        f"/lol-game-data/assets/v1/champions/{CHAMPION_IDS[seed.champion_name]}.json"
        for seed in DEFAULT_PLAYERS
    } <= paths


def session_whose_teams_leave_two_players_out() -> JsonValue:
    """A gameflow session as real ones are: every pick under `playerChampionSelections`, and each
    team one player short (the teams of 10 of 45 recorded games left players out)."""
    session = gameflow_session()
    assert isinstance(session, dict)
    game_data = session["gameData"]
    assert isinstance(game_data, dict)
    team_one, team_two = game_data["teamOne"], game_data["teamTwo"]
    assert isinstance(team_one, list)
    assert isinstance(team_two, list)
    return {
        **session,
        "gameData": {
            **game_data,
            "teamOne": team_one[:4],
            "teamTwo": team_two[:4],
            "playerChampionSelections": [
                {
                    "championId": CHAMPION_IDS[seed.champion_name],
                    "puuid": puuid_of(seed),
                    "selectedSkinIndex": 0,
                    "spell1Id": 4,
                    "spell2Id": 14,
                }
                for seed in DEFAULT_PLAYERS
            ],
        },
    }


def serve_champion_files(client_application: web.Application) -> None:
    """Give a stand-in client the champion summary, and a file for any champion's id."""

    async def summary_route(_request: web.Request) -> web.Response:
        return web.json_response(champion_summary())

    async def details_route(request: web.Request) -> web.Response:
        return web.json_response({"id": int(request.match_info["champion_id"])})

    client_application.router.add_get(
        "/lol-game-data/assets/v1/champion-summary.json", summary_route
    )
    client_application.router.add_get(
        "/lol-game-data/assets/v1/champions/{champion_id}.json", details_route
    )


def test_the_sessions_picks_name_the_champions_its_teams_leave_out() -> None:
    # The Rift game recorded from its loading screen had four players in each of the session's
    # teams, and details for eight of its ten champions. The session's picks named all ten.
    first_four_ids, last_four_ids = (
        [CHAMPION_IDS[seed.champion_name] for seed in team[:4]]
        for team in (DEFAULT_PLAYERS[:5], DEFAULT_PLAYERS[5:])
    )
    left_out_ids = [CHAMPION_IDS[seed.champion_name] for seed in DEFAULT_PLAYERS[4::5]]
    asked_ids = recorder._champion_ids_in_game(
        champion_summary(), loading_screen_answer(), session_whose_teams_leave_two_players_out()
    )
    # The teams first, then the picks they left out, none twice.
    assert asked_ids == [*first_four_ids, *last_four_ids, *left_out_ids]


async def test_every_champions_details_are_recorded_when_the_loading_screen_answers_first(
    tmp_path: Path,
) -> None:
    client_application = stand_in_client(
        timeline_misses=0, session=session_whose_teams_leave_two_players_out()
    )
    serve_champion_files(client_application)
    answers = [None, loading_screen_answer(), *a_game_of(3, ends_with_game_end=True)[2:]]
    recording_path = await record(tmp_path, answers, client_application)
    recorded_paths = {
        line.path
        for line in iter_recording_lines(recording_path)
        if isinstance(line, ClientResource)
    }
    wanted_paths = {
        f"/lol-game-data/assets/v1/champions/{CHAMPION_IDS[seed.champion_name]}.json"
        for seed in DEFAULT_PLAYERS
    }
    assert wanted_paths - recorded_paths == set()


def test_a_champion_is_found_by_either_form_of_its_raw_name() -> None:
    # Ten of the 47 recorded games name Seraphine or Aatrox "Character_<alias>_Name". The session
    # is not always there to name them.
    answer = all_game_data(600.0)
    assert isinstance(answer, dict)
    players = answer["allPlayers"]
    assert isinstance(players, list)
    in_the_other_form: JsonValue = {
        **answer,
        "allPlayers": [
            {**player, "rawChampionName": f"Character_{player['championName']}_Name"}
            for player in players
            if isinstance(player, dict)
        ],
    }
    every_id = [CHAMPION_IDS[seed.champion_name] for seed in DEFAULT_PLAYERS]
    for first_payload in (answer, in_the_other_form):
        assert recorder._champion_ids_in_game(champion_summary(), first_payload, None) == every_id


def a_game_that_answers_for_good_after_its_end(snapshot_count: int) -> web.Application:
    """A game whose victory screen stays up: after its snapshots, the ended game answers on."""
    snapshots = [
        all_game_data(float(index), [game_start_event()]) for index in range(snapshot_count)
    ]
    ended_game = all_game_data(
        float(snapshot_count), [game_start_event(), game_end_event(float(snapshot_count))]
    )
    application = web.Application()

    async def all_game_data_route(_request: web.Request) -> web.Response:
        return web.json_response(snapshots.pop(0) if snapshots else ended_game)

    application.router.add_get("/liveclientdata/allgamedata", all_game_data_route)
    return application


async def test_a_game_that_answers_on_past_the_post_game_window_is_one_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recorder, "POST_GAME_RECORDING_SECONDS", 0.1)
    async with (
        serve(a_game_that_answers_for_good_after_its_end(3)) as game_url,
        aiohttp.ClientSession() as session,
    ):
        stop_requested = asyncio.Event()
        recording_task = asyncio.create_task(
            record_games(
                GameApiClient(session, game_url, tls_context=None),
                no_client(),
                tmp_path,
                FAST_TIMINGS,
                stop_requested,
            )
        )
        await asyncio.sleep(1.0)
        stop_requested.set()
        recording_paths = await recording_task
    assert len(recording_paths) == 1
    assert await asyncio.to_thread(os.listdir, tmp_path) == [recording_paths[0].name]
    last_line = list(iter_recording_lines(recording_paths[0]))[-1]
    assert isinstance(last_line, RecordingEnded)
    assert last_line.reason == "game ended"


async def test_the_next_game_after_a_lingering_victory_screen_is_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recorder, "POST_GAME_RECORDING_SECONDS", 0.1)
    ended_game = all_game_data(3.0, [game_start_event(), game_end_event(3.0)])
    first_game: list[JsonValue | None] = [all_game_data(1.0, [game_start_event()])]
    lingering_screen: list[JsonValue | None] = [ended_game] * 40
    next_game: list[JsonValue | None] = [
        all_game_data(float(index), [game_start_event()]) for index in range(3)
    ]
    async with (
        serve(scripted_game([*first_game, *lingering_screen, *next_game])) as game_url,
        aiohttp.ClientSession() as session,
    ):
        stop_requested = asyncio.Event()
        recording_task = asyncio.create_task(
            record_games(
                GameApiClient(session, game_url, tls_context=None),
                no_client(),
                tmp_path,
                FAST_TIMINGS,
                stop_requested,
            )
        )
        await asyncio.sleep(1.5)
        stop_requested.set()
        recording_paths = await recording_task
    assert len(recording_paths) == 2
    next_game_times = [
        game_time_of(frame.payload) for frame in iter_game_frames(recording_paths[1])
    ]
    assert next_game_times == [0.0, 1.0, 2.0]


def an_endless_game() -> web.Application:
    application = web.Application()
    answer_count: list[int] = []

    async def all_game_data_route(_request: web.Request) -> web.Response:
        answer_count.append(1)
        return web.json_response(all_game_data(float(len(answer_count)), [game_start_event()]))

    application.router.add_get("/liveclientdata/allgamedata", all_game_data_route)
    return application


def fail_each_nth_snapshot(monkeypatch: pytest.MonkeyPatch, nth: int, error: Exception) -> None:
    real_write_snapshot = RecordingWriter.write_snapshot
    write_count: list[int] = []

    def write_or_fail(
        writer: RecordingWriter, received_at_seconds: float, payload: JsonValue
    ) -> None:
        write_count.append(1)
        if len(write_count) % nth == 0:
            raise error
        real_write_snapshot(writer, received_at_seconds, payload)

    monkeypatch.setattr(RecordingWriter, "write_snapshot", write_or_fail)


async def test_an_error_in_the_middle_of_a_game_closes_its_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fail_each_nth_snapshot(monkeypatch, 5, RuntimeError("a bug met on the fifth answer"))
    board = StatusBoard(home_directory=tmp_path)
    async with serve(an_endless_game()) as game_url, aiohttp.ClientSession() as session:
        with pytest.raises(RuntimeError, match="fifth answer"):
            await record_games(
                GameApiClient(session, game_url, tls_context=None),
                no_client(),
                tmp_path,
                FAST_TIMINGS,
                asyncio.Event(),
                status=board,
            )
    file_names = await asyncio.to_thread(os.listdir, tmp_path)
    assert len(file_names) == 1 and file_names[0].endswith(".jsonl.xz")
    lines = list(iter_recording_lines(tmp_path / file_names[0]))
    assert isinstance(lines[-1], RecordingEnded)
    assert lines[-1].reason == "recording failed"
    assert len(list(iter_game_frames(tmp_path / file_names[0]))) == 4
    recording_part = next(part for part in board.report().parts if part.key == "recording")
    assert recording_part.state == "problem"
    assert recording_part.detail == (
        f"Recording {file_names[0].removesuffix('.xz')} stopped on an error (RuntimeError); "
        "it starts again by itself"
    )


async def test_a_recording_that_cannot_even_be_closed_is_let_go_for_a_later_start_to_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    disk_full = OSError(28, "No space left on device")
    fail_each_nth_snapshot(monkeypatch, 5, disk_full)

    def fail_to_write_the_end(
        _writer: RecordingWriter, _received_at_seconds: float, _reason: str
    ) -> None:
        raise disk_full

    monkeypatch.setattr(RecordingWriter, "write_ended", fail_to_write_the_end)
    async with serve(an_endless_game()) as game_url, aiohttp.ClientSession() as session:
        with pytest.raises(OSError, match="No space left"):
            await record_games(
                GameApiClient(session, game_url, tls_context=None),
                no_client(),
                tmp_path,
                FAST_TIMINGS,
                asyncio.Event(),
            )
    # Let go of, so what finishes leftovers may take it: nothing holds it any more.
    finished = await asyncio.to_thread(finish_interrupted_recordings, tmp_path)
    assert len(finished) == 1
    assert len(list(iter_game_frames(finished[0]))) == 4


async def test_an_error_that_keeps_coming_does_not_start_a_recording_every_few_seconds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fail_each_nth_snapshot(monkeypatch, 3, RuntimeError("met on every third answer"))
    reporter = ErrorReporter(tmp_path / "crash-reports", None)
    stop_requested = asyncio.Event()
    recordings_directory = tmp_path / "recordings"
    async with serve(an_endless_game()) as game_url, aiohttp.ClientSession() as session:

        async def record_in_background() -> None:
            await record_games(
                GameApiClient(session, game_url, tls_context=None),
                no_client(),
                recordings_directory,
                FAST_TIMINGS,
                stop_requested,
            )

        recorder_task = asyncio.create_task(
            keep_running(
                "the recorder",
                record_in_background,
                reporter,
                stop_requested,
                restart_pause_seconds=0.05,
            )
        )
        await asyncio.sleep(2.0)
        stop_requested.set()
        await recorder_task
    # Each try fails after 0.03 s; at one try every 0.08 s there would be about 25 recordings.
    # The pause doubles while the same error comes back: 0.05, 0.1, 0.2, 0.4, 0.8, 1.6.
    recording_names = await asyncio.to_thread(os.listdir, recordings_directory)
    assert 2 <= len(recording_names) <= 7
    assert all(name.endswith(".jsonl.xz") for name in recording_names)


async def test_a_failure_to_close_a_finished_game_shows_at_once_and_stops_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_to_close(_writer: RecordingWriter) -> Path:
        raise FileNotFoundError("the plain file is gone")

    monkeypatch.setattr(RecordingWriter, "close", fail_to_close)
    board = StatusBoard(home_directory=tmp_path)
    reported: list[tuple[str, str]] = []
    stop_requested = asyncio.Event()
    async with (
        serve(scripted_game(a_game_of(3, ends_with_game_end=True))) as game_url,
        aiohttp.ClientSession() as session,
    ):
        recording_task = asyncio.create_task(
            record_games(
                GameApiClient(session, game_url, tls_context=None),
                no_client(),
                tmp_path,
                FAST_TIMINGS,
                stop_requested,
                status=board,
                on_error=lambda where, error: reported.append((where, type(error).__name__)),
            )
        )
        for _ in range(200):
            if reported:
                break
            await asyncio.sleep(0.02)
        # The recorder still runs, waiting for the next game, and the failure already shows.
        assert not recording_task.done()
        recording_part = next(part for part in board.report().parts if part.key == "recording")
        stop_requested.set()
        assert await recording_task == []
    assert reported == [("closing a recording", "FileNotFoundError")]
    assert recording_part.state == "problem"
    assert recording_part.detail.startswith("Could not close game-")
    assert recording_part.detail.endswith(".jsonl (FileNotFoundError): it is closed later")
