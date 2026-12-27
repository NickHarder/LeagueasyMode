"""`leagueasymode run` after weeks without the app: the games missed are fetched and sent."""

import asyncio
import contextlib
import datetime
import json
import lzma
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from pydantic import SecretStr

from leagueasymode import cli
from leagueasymode.cli import run_overlay
from leagueasymode.config import Settings
from leagueasymode.engine_status import EngineStatus
from leagueasymode.league_client import ClientCredentials
from leagueasymode.missed_games import MissedGamesTimings
from leagueasymode.recording.sending_retries import RETRY_TIMINGS, RetryTimings
from local_servers import serve, unused_local_url
from match_history_client import (
    OWN_PUUID,
    PlayedGame,
    StandInLeagueClient,
    history_identities,
    puuid_of_player,
    time_zone,
)
from test_engine_status import part_of
from test_match_history import recording_of
from test_sender import REPOSITORY, TOKEN, FakeGitHub, write_games
from test_sending_retries import GitHubThatRefuses, HandClock

# The last game recorded before the app was closed, and three played since without it.
RECORDED: Final = PlayedGame(
    5210000001, datetime.datetime(2026, 11, 14, 18, 0, tzinfo=datetime.UTC)
)
MISSED: Final = [
    PlayedGame(5210000001 + days, RECORDED.created_at + datetime.timedelta(days=days))
    for days in (1, 9, 30)
]
MISSED_COPIES: Final = [
    f"missed-games/missed-{game.created_at:%Y-%m-%dT%H-%M-%SZ}-anonymized.jsonl.xz"
    for game in MISSED
]
RECORDED_NAME: Final = "game-2026-11-14T18-00-21Z"
FETCHED_WORDS: Final = "Fetched 3 games played without the app since 14 November"
FAST_TIMINGS: Final = MissedGamesTimings(look_seconds=0.05, question_pause_seconds=0.0)


@pytest.fixture(autouse=True)
def a_machine_in_utc() -> Iterator[None]:
    with time_zone("UTC"):
        yield


class RunningApp:
    """The engine's command while it runs, asked for its status as the status page asks."""

    def __init__(self, session: aiohttp.ClientSession, overlay_url: str) -> None:
        self.session = session
        self.overlay_url = overlay_url

    async def status_when(self, is_reached: Callable[[EngineStatus], bool]) -> EngineStatus:
        for _ in range(400):
            async with self.session.get(self.overlay_url + "status") as response:
                status = EngineStatus.model_validate(await response.json())
            if is_reached(status):
                return status
            await asyncio.sleep(0.025)
        pytest.fail(f"the status the test waits for did not come: {status.parts}")


@contextlib.asynccontextmanager
async def running_app(
    settings: Settings, retry_timings: RetryTimings = RETRY_TIMINGS
) -> AsyncIterator[RunningApp]:
    announced: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    stop_requested = asyncio.Event()
    overlay_task = asyncio.create_task(
        run_overlay(settings, stop_requested, announced.set_result, retry_timings=retry_timings)
    )
    try:
        overlay_url = await asyncio.wait_for(announced, timeout=10)
        async with aiohttp.ClientSession() as session:
            yield RunningApp(session, overlay_url)
    finally:
        stop_requested.set()
        await asyncio.wait_for(overlay_task, timeout=10)


def settings_for(tmp_path: Path, client_url: str, github_url: str, *, records: bool) -> Settings:
    return Settings(
        game_api_base_url=unused_local_url(),
        league_client_base_url=client_url,
        record_while_running=records,
        download_patch_stats=False,
        patch_data_directory=tmp_path / "patch-data",
        recordings_directory=tmp_path / "recordings",
        send_games_to=REPOSITORY,
        github_token=SecretStr(TOKEN),
        github_api_base_url=github_url,
    )


async def test_three_games_played_without_the_app_arrive_anonymized_and_only_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "MISSED_GAMES_TIMINGS", FAST_TIMINGS)
    recordings = tmp_path / "recordings"
    write_games(recordings, [RECORDED_NAME])
    client = StandInLeagueClient([*reversed(MISSED), RECORDED])
    github = FakeGitHub()
    async with (
        serve(client.application()) as client_url,
        serve(github.application()) as github_url,
    ):
        settings = settings_for(tmp_path, client_url, github_url, records=True)
        async with running_app(settings) as app:
            status = await app.status_when(
                lambda status: "4 sent in all" in part_of(status, "sending")[1]
            )
        state, detail = part_of(status, "missed")
        # The year follows once it is another than this one.
        assert state == "ok"
        assert detail.startswith(FETCHED_WORDS)
        assert part_of(status, "errors") == ("waiting", "None so far")
        # The recording first, then the three, the earliest first.
        assert list(github.puts) == [f"games/{RECORDED_NAME}-anonymized.jsonl.xz", *MISSED_COPIES]
        identities = [*history_identities(), *(str(game.game_id) for game in MISSED)]
        for missed_copy in MISSED_COPIES:
            copy_text = lzma.decompress(github.puts[missed_copy]).decode()
            assert '"championId":103' in copy_text
            assert not [identity for identity in identities if identity in copy_text]
        # The second start finds them fetched and sent, and asks for the list alone.
        github.puts.clear()
        client.asked_paths.clear()
        async with running_app(settings) as second_app:
            second_status = await second_app.status_when(
                lambda status: (
                    part_of(status, "missed")[0] == "ok" and part_of(status, "sending")[0] == "ok"
                )
            )
        assert github.puts == {}
        assert part_of(second_status, "missed")[1].startswith(FETCHED_WORDS)
        assert part_of(second_status, "sending")[1].startswith("Nothing new to send; 4 sent")
        assert not [path for path in client.asked_paths if "/v1/games/" in path]
    assert json.loads((recordings / "sent-games.json").read_text())["sent"] == [RECORDED_NAME]


async def test_a_game_the_client_lists_no_more_arrives_too_when_a_recording_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "MISSED_GAMES_TIMINGS", FAST_TIMINGS)
    recordings = tmp_path / "recordings"
    [first, older, gone] = [
        PlayedGame(5200000001 + days, RECORDED.created_at - datetime.timedelta(days=10 - days))
        for days in (0, 3, 6)
    ]
    strangers_game = PlayedGame(6000000001, older.created_at + datetime.timedelta(hours=1))
    recording_of(recordings, first, {}).close()
    # What was looked up when the last recorded game started: the player's games, and another's.
    lists = {puuid_of_player(2): [strangers_game], OWN_PUUID: [gone, older, first]}
    recording_of(recordings, RECORDED, lists).close()
    # The client lists the latest four alone, and answers for an older one by its id.
    client = StandInLeagueClient(
        [*reversed(MISSED), RECORDED, older, first, strangers_game], window_game_count=4
    )
    github = FakeGitHub()
    async with (
        serve(client.application()) as client_url,
        serve(github.application()) as github_url,
    ):
        settings = settings_for(tmp_path, client_url, github_url, records=True)
        async with running_app(settings) as app:
            status = await app.status_when(
                lambda status: "6 sent in all" in part_of(status, "sending")[1]
            )
    state, detail = part_of(status, "missed")
    assert state == "waiting"
    assert detail == (
        "Fetched 4 games played without the app; the League client did not give 1 more:"
        " asked for again later"
    )
    assert part_of(status, "errors") == ("waiting", "None so far")
    older_copy = f"missed-games/missed-{older.created_at:%Y-%m-%dT%H-%M-%SZ}-anonymized.jsonl.xz"
    assert [name for name in github.puts if name.startswith("missed-games/")] == [
        older_copy,
        *MISSED_COPIES,
    ]
    copy_text = lzma.decompress(github.puts[older_copy]).decode()
    identities = [*history_identities(), str(older.game_id)]
    assert not [identity for identity in identities if identity in copy_text]


async def test_the_games_missed_arrive_by_themselves_after_github_refused_some_rounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The app opened at login, before the network is up: the rounds of the start and of the
    # catch-up both fail, and neither a game nor a button brings another.
    monkeypatch.setattr(cli, "MISSED_GAMES_TIMINGS", FAST_TIMINGS)
    recordings = tmp_path / "recordings"
    write_games(recordings, [RECORDED_NAME])
    client = StandInLeagueClient([*reversed(MISSED), RECORDED])
    github = GitHubThatRefuses(HandClock(), refusal_count=5)
    fast_retries = RetryTimings(after_refusals_seconds=(0.02,), look_interval_seconds=0.01)
    async with (
        serve(client.application()) as client_url,
        serve(github.application()) as github_url,
    ):
        settings = settings_for(tmp_path, client_url, github_url, records=True)
        async with running_app(settings, fast_retries) as app:
            await app.status_when(lambda status: "4 sent in all" in part_of(status, "sending")[1])
    assert github.refusals_left == 0
    assert set(github.taken) == {f"games/{RECORDED_NAME}-anonymized.jsonl.xz", *MISSED_COPIES}


async def test_nothing_is_fetched_when_games_are_not_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "MISSED_GAMES_TIMINGS", FAST_TIMINGS)
    write_games(tmp_path / "recordings", [RECORDED_NAME])
    client = StandInLeagueClient([*reversed(MISSED), RECORDED])
    async with serve(client.application()) as client_url:
        settings = settings_for(tmp_path, client_url, unused_local_url(), records=False)
        async with running_app(settings) as app:
            status = await app.status_when(lambda _status: True)
            await asyncio.sleep(0.3)
        assert part_of(status, "missed") == (
            "off",
            "Off: LEAGUEASYMODE_RECORD_WHILE_RUNNING is false",
        )
    assert client.asked_paths == []


async def test_a_client_that_does_not_run_is_looked_for_without_a_word_in_the_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Looked for every minute, it would fill the log a problem report carries the end of.
    monkeypatch.setattr(cli, "MISSED_GAMES_TIMINGS", FAST_TIMINGS)

    async def no_client(_lockfile_paths: Sequence[Path]) -> ClientCredentials | None:
        return None

    monkeypatch.setattr(cli, "find_client_credentials", no_client)
    settings = settings_for(tmp_path, "", unused_local_url(), records=True)
    with caplog.at_level("INFO", logger="leagueasymode"):
        async with running_app(settings) as app:
            await asyncio.sleep(0.3)
            status = await app.status_when(lambda _status: True)
    assert part_of(status, "missed") == ("waiting", "Looked for once the League client runs")
    assert "the League client is not running" not in caplog.text
