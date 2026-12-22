"""A round of sending that failed is tried again by itself while the engine runs."""

import asyncio
import base64
import contextlib
import errno
import json
import os
import time
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from aiohttp import web
from pydantic import SecretStr

from game_payloads import all_game_data
from leagueasymode.cli import run_overlay
from leagueasymode.config import Settings
from leagueasymode.engine_status import EngineStatus, StatusBoard
from leagueasymode.recording import sender as sender_module
from leagueasymode.recording import writer as writer_module
from leagueasymode.recording.sender import SENT_LOG_NAME, GameSender, SentLog
from leagueasymode.recording.sending_retries import RetryTimings, retry_failed_rounds
from local_servers import serve, unused_local_url
from test_sender import REPOSITORY, TOKEN, sending_part, write_games, write_unfinished_game

# The pauses as they are, looked at every millisecond: the tests move the clock on by hand.
REAL_PAUSES: Final = RetryTimings(look_interval_seconds=0.001)
BUILD: Final = "0.1.0 (build 1, abc1234)"


class HandClock:
    """A clock a test moves on; each look of the retries reads it once."""

    def __init__(self) -> None:
        self.now_seconds = 0.0
        self.has_been_read = asyncio.Event()

    def __call__(self) -> float:
        self.has_been_read.set()
        return self.now_seconds

    async def pass_minutes(self, minutes: float) -> None:
        # Once the second look has read the clock, what the first one started is over and shown.
        self.now_seconds += minutes * 60
        for _look in range(2):
            self.has_been_read.clear()
            await asyncio.wait_for(self.has_been_read.wait(), timeout=20)


class GitHubThatRefuses:
    """GitHub's contents API, refusing so many puts before it takes every one."""

    def __init__(self, clock: HandClock, refusal_count: int, *, status: int = 503) -> None:
        self.clock = clock
        self.refusals_left = refusal_count
        self.status = status
        self.asked_at_minutes: list[float] = []
        self.taken: dict[str, bytes] = {}
        self.may_answer = asyncio.Event()
        self.may_answer.set()
        self.is_asked = asyncio.Event()
        self.has_taken_one = asyncio.Event()

    def application(self) -> web.Application:
        application = web.Application()

        async def put_contents(request: web.Request) -> web.Response:
            self.asked_at_minutes.append(self.clock.now_seconds / 60)
            self.is_asked.set()
            await self.may_answer.wait()
            if self.refusals_left > 0:
                self.refusals_left -= 1
                return web.json_response({"message": "no"}, status=self.status)
            body = await request.json()
            self.taken[request.match_info["path"]] = base64.b64decode(body["content"])
            self.has_taken_one.set()
            return web.json_response({}, status=201)

        application.router.add_put("/repos/owner/games/contents/{path:.*}", put_contents)
        return application


@dataclass
class RunningRetries:
    """The retries at work beside a sender, and the rounds they started, by the minute."""

    sender: GameSender
    board: StatusBoard
    clock: HandClock
    stop_requested: asyncio.Event
    task: asyncio.Task[None]
    started_at_minutes: list[float] = field(default_factory=list)

    async def round_from_elsewhere(self) -> None:
        """Run a round none of the retries started, and let them see how it ended."""
        await self.sender.send_unsent()
        await self.clock.pass_minutes(0)


@contextlib.asynccontextmanager
async def retrying(
    github: GitHubThatRefuses,
    recordings: Path,
    *,
    repository: str = REPOSITORY,
    token_source: Callable[[], str | None] = lambda: TOKEN,
    setting_problem: str | None = None,
    is_game_running: Callable[[], bool] = lambda: False,
    timings: RetryTimings = REAL_PAUSES,
) -> AsyncIterator[RunningRetries]:
    async with serve(github.application()) as github_url, aiohttp.ClientSession() as session:
        board = StatusBoard(home_directory=recordings.parent)
        sender = GameSender(
            session,
            recordings,
            repository,
            token_source=token_source,
            api_base_url=github_url,
            status=board,
            build=BUILD,
            setting_problem=setting_problem,
        )
        stop_requested = asyncio.Event()
        started_at_minutes: list[float] = []

        async def send_round() -> None:
            started_at_minutes.append(github.clock.now_seconds / 60)
            await sender.send_unsent()

        task = asyncio.create_task(
            retry_failed_rounds(
                sender,
                send_round,
                is_game_running=is_game_running,
                stop_requested=stop_requested,
                timings=timings,
                clock=github.clock,
            )
        )
        try:
            yield RunningRetries(
                sender, board, github.clock, stop_requested, task, started_at_minutes
            )
        finally:
            github.may_answer.set()
            stop_requested.set()
            await asyncio.wait_for(task, timeout=5)


def copy_name(name: str) -> str:
    return f"games/{name}-anonymized.jsonl.xz"


async def test_a_refused_round_is_tried_again_after_1_5_15_and_then_every_30_minutes(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = GitHubThatRefuses(HandClock(), refusal_count=1000)
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        for _ in range(115):
            await retries.clock.pass_minutes(1)
    assert github.asked_at_minutes == [0, 1, 6, 21, 51, 81, 111]


async def test_games_refused_twice_go_with_the_third_round_which_is_the_last(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1", "game-2"])
    github = GitHubThatRefuses(HandClock(), refusal_count=2)
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        for _ in range(10):
            await retries.clock.pass_minutes(1)
        assert set(github.taken) == {copy_name("game-1"), copy_name("game-2")}
        assert sending_part(retries.board) == (
            "ok",
            f"Sent 2 games to {REPOSITORY}; 2 sent in all",
        )
        for _ in range(4):
            await retries.clock.pass_minutes(60)
        assert retries.started_at_minutes == [1, 6]


async def test_the_status_page_says_when_the_next_round_is(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = GitHubThatRefuses(HandClock(), refusal_count=1000)
    said: list[tuple[str, str]] = []
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        for minutes in (0, 1, 1, 3.5):
            await retries.clock.pass_minutes(minutes)
            said.append(sending_part(retries.board))
        [sending] = [part for part in retries.board.report().parts if part.key == "sending"]
        # Looked at again with nothing new to say, the line keeps the time it last changed.
        await retries.clock.pass_minutes(0)
        assert sending in retries.board.report().parts
    assert said == [
        ("problem", f"GitHub answered 503: trying again in {wait}")
        for wait in ("1 minute", "5 minutes", "4 minutes", "1 minute")
    ]


async def test_a_refused_token_is_tried_again_and_its_line_stays_as_it_is(tmp_path: Path) -> None:
    # The player may put a new token in the old one's place at any time.
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = GitHubThatRefuses(HandClock(), refusal_count=1, status=401)
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        assert sending_part(retries.board) == (
            "problem",
            f"GitHub refused the token (401): nothing sent to {REPOSITORY}",
        )
        await retries.clock.pass_minutes(1)
    assert set(github.taken) == {copy_name("game-1")}


async def test_a_round_the_disk_stopped_is_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = GitHubThatRefuses(HandClock(), refusal_count=0)

    def no_room_for_the_log(_log_path: Path, _sent_log: SentLog) -> None:
        raise OSError("No space left on device")

    async with retrying(github, recordings) as retries:
        with monkeypatch.context() as full_disk:
            full_disk.setattr(sender_module, "_write_sent_log", no_room_for_the_log)
            await retries.round_from_elsewhere()
        assert sending_part(retries.board) == (
            "problem",
            "Could not send games (OSError): trying again in 1 minute",
        )
        await retries.clock.pass_minutes(1)
        assert sending_part(retries.board)[0] == "ok"
    assert json.loads((recordings / SENT_LOG_NAME).read_text())["sent"] == ["game-1"]


@contextlib.contextmanager
def no_room_among(recordings: Path) -> Iterator[None]:
    """A disk too full for a recording to be closed; a copy to send is made on another disk."""
    write_compressed = writer_module._replace_with_compressed

    def write_if_there_is_room(plain_path: Path, chunks: Iterable[bytes]) -> Path:
        if plain_path.parent == recordings:
            raise OSError(errno.ENOSPC, "No space left on device")
        return write_compressed(plain_path, chunks)

    with pytest.MonkeyPatch.context() as full_disk:
        full_disk.setattr(writer_module, "_replace_with_compressed", write_if_there_is_room)
        yield


async def test_a_game_the_full_disk_kept_from_being_closed_is_tried_again(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_unfinished_game(recordings, "game-open", minutes_ago=60)
    github = GitHubThatRefuses(HandClock(), refusal_count=0)
    async with retrying(github, recordings) as retries:
        with no_room_among(recordings):
            await retries.round_from_elsewhere()
            assert sending_part(retries.board) == (
                "problem",
                "1 recording is not closed yet (the disk is full): trying again in 1 minute",
            )
        # A game that could be closed goes all the same, and the line says both.
        write_games(recordings, ["game-closed"])
        with no_room_among(recordings):
            await retries.clock.pass_minutes(1)
            assert sending_part(retries.board) == (
                "problem",
                f"Sent 1 game to {REPOSITORY}; 1 sent in all; 1 recording is not closed yet "
                "(the disk is full): trying again in 5 minutes",
            )
        for _ in range(5):
            await retries.clock.pass_minutes(1)
        assert set(github.taken) == {copy_name("game-closed"), copy_name("game-open")}
        assert sending_part(retries.board)[0] == "ok"
        await retries.clock.pass_minutes(60)
        assert retries.started_at_minutes == [1, 6]


async def test_a_token_is_looked_for_while_only_a_game_left_open_waits(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_unfinished_game(recordings, "game-open", minutes_ago=60)
    github = GitHubThatRefuses(HandClock(), refusal_count=0)
    async with retrying(github, recordings, token_source=lambda: None) as retries:
        with no_room_among(recordings):
            await retries.round_from_elsewhere()
        assert sending_part(retries.board) == (
            "waiting",
            "No GitHub token in the Keychain: games stay on this Mac (1 not sent)",
        )
        await retries.clock.pass_minutes(30)
        assert retries.started_at_minutes == [30]


async def test_a_file_left_open_that_is_no_recording_is_not_tried_again(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_unfinished_game(recordings, "game-junk", minutes_ago=60).write_bytes(b"no recording\n")
    an_hour_ago_seconds = time.time() - 3600
    os.utime(recordings / "game-junk.jsonl", (an_hour_ago_seconds, an_hour_ago_seconds))
    # Nothing under a recording's name that the system will not give the bytes of, either.
    (recordings / "game-folder.jsonl").mkdir()
    os.utime(recordings / "game-folder.jsonl", (an_hour_ago_seconds, an_hour_ago_seconds))
    github = GitHubThatRefuses(HandClock(), refusal_count=0)
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        await retries.clock.pass_minutes(60)
        assert retries.started_at_minutes == []


async def test_a_token_that_comes_later_is_found_at_the_next_look_for_it(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = GitHubThatRefuses(HandClock(), refusal_count=1)
    tokens: list[str] = []
    async with retrying(
        github, recordings, token_source=lambda: tokens[0] if tokens else None
    ) as retries:
        await retries.round_from_elsewhere()
        await retries.clock.pass_minutes(29)
        assert retries.started_at_minutes == []
        await retries.clock.pass_minutes(1)
        assert sending_part(retries.board) == (
            "waiting",
            "No GitHub token in the Keychain: games stay on this Mac (1 not sent)",
        )
        tokens.append(TOKEN)
        await retries.clock.pass_minutes(29)
        assert github.asked_at_minutes == []
        await retries.clock.pass_minutes(1)
        # GitHub's first refusal: its pauses start at their first.
        assert sending_part(retries.board) == (
            "problem",
            "GitHub answered 503: trying again in 1 minute",
        )
        await retries.clock.pass_minutes(1)
        assert retries.started_at_minutes == [30, 60, 61]
    assert set(github.taken) == {copy_name("game-1")}


async def test_a_running_game_holds_the_next_round_back_until_it_is_over(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = GitHubThatRefuses(HandClock(), refusal_count=1)
    games_running = ["a game"]
    async with retrying(github, recordings, is_game_running=lambda: bool(games_running)) as retries:
        await retries.round_from_elsewhere()
        for _ in range(35):
            await retries.clock.pass_minutes(1)
        assert retries.started_at_minutes == []
        assert sending_part(retries.board) == (
            "problem",
            "GitHub answered 503: trying again once the game is over",
        )
        games_running.clear()
        await retries.clock.pass_minutes(0)
        assert retries.started_at_minutes == [35]
    assert set(github.taken) == {copy_name("game-1")}


@pytest.mark.parametrize(
    ("repository", "setting_problem"),
    [("", None), (REPOSITORY, "a setting nobody can read"), (REPOSITORY, None)],
    ids=["sending is off", "a refused setting", "withheld"],
)
async def test_a_round_that_left_nothing_to_send_is_followed_by_none(
    tmp_path: Path, repository: str, setting_problem: str | None
) -> None:
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    # Withheld when the round comes to it: only the next build tries it again.
    (recordings / "game-junk.jsonl.xz").write_bytes(b"no recording")
    github = GitHubThatRefuses(HandClock(), refusal_count=1000)
    async with retrying(
        github, recordings, repository=repository, setting_problem=setting_problem
    ) as retries:
        await retries.round_from_elsewhere()
        for _ in range(4):
            await retries.clock.pass_minutes(60)
        assert retries.started_at_minutes == []


async def test_no_token_is_looked_for_while_no_game_waits(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    github = GitHubThatRefuses(HandClock(), refusal_count=0)
    async with retrying(github, recordings, token_source=lambda: None) as retries:
        await retries.round_from_elsewhere()
        for _ in range(4):
            await retries.clock.pass_minutes(60)
        assert retries.started_at_minutes == []


async def test_a_round_asked_for_in_between_counts_and_starts_the_pauses_anew(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = GitHubThatRefuses(HandClock(), refusal_count=1000)
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        for _ in range(8):
            await retries.clock.pass_minutes(1)
        assert retries.started_at_minutes == [1, 6]
        # The third pause is of 15 minutes; two of them have passed when the button is pressed.
        await retries.round_from_elsewhere()
        for _ in range(6):
            await retries.clock.pass_minutes(1)
        assert retries.started_at_minutes == [1, 6, 9, 14]


async def test_no_round_starts_while_another_is_on_its_way(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = GitHubThatRefuses(HandClock(), refusal_count=2)
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        github.is_asked.clear()
        github.may_answer.clear()
        pressed_round = asyncio.create_task(retries.sender.send_unsent())
        await asyncio.wait_for(github.is_asked.wait(), timeout=20)
        await retries.clock.pass_minutes(10)
        assert retries.started_at_minutes == []
        assert sending_part(retries.board) == ("problem", "GitHub answered 503: trying again now")
        github.may_answer.set()
        await pressed_round
        await retries.clock.pass_minutes(0)
        assert sending_part(retries.board)[1] == "GitHub answered 503: trying again in 1 minute"
        await retries.clock.pass_minutes(1)
        assert retries.started_at_minutes == [11]
    assert set(github.taken) == {copy_name("game-1")}


async def test_a_stop_ends_the_wait_at_once(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    github = GitHubThatRefuses(HandClock(), refusal_count=0)
    an_hour_between_looks = RetryTimings(look_interval_seconds=3600)
    async with retrying(github, recordings, timings=an_hour_between_looks) as retries:
        await asyncio.sleep(0.01)
        assert not retries.task.done()
        retries.stop_requested.set()
        await asyncio.wait_for(retries.task, timeout=1)


async def status_line(session: aiohttp.ClientSession, overlay_url: str) -> str:
    async with session.get(overlay_url + "status") as response:
        report = EngineStatus.model_validate_json(await response.read())
    return next(part.detail for part in report.parts if part.key == "sending")


async def test_the_engine_sends_a_refused_game_by_itself_once_no_game_is_running(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    games_running = ["a game"]
    game = web.Application()
    github = GitHubThatRefuses(HandClock(), refusal_count=2)
    # GitHub refuses the start's round only once the engine has read the game's first answer.
    github.may_answer.clear()
    game_requests: list[str] = []

    async def answer(request: web.Request) -> web.Response:
        game_requests.append(request.path)
        if len(game_requests) > 1:
            github.may_answer.set()
        if games_running:
            return web.json_response(all_game_data(60.0))
        return web.json_response({"errorCode": "RESOURCE_NOT_FOUND"}, status=404)

    game.router.add_get("/liveclientdata/allgamedata", answer)
    async with (
        serve(game) as game_url,
        serve(github.application()) as github_url,
        aiohttp.ClientSession() as session,
    ):
        settings = Settings(
            game_api_base_url=game_url,
            league_client_base_url=unused_local_url(),
            poll_interval_seconds=0.02,
            record_while_running=False,
            download_patch_stats=False,
            patch_data_directory=tmp_path / "patch-data",
            recordings_directory=recordings,
            send_games_to=REPOSITORY,
            github_token=SecretStr(TOKEN),
            github_api_base_url=github_url,
        )
        stop_requested = asyncio.Event()
        overlay_urls: asyncio.Queue[str] = asyncio.Queue()
        overlay_task = asyncio.create_task(
            run_overlay(
                settings,
                stop_requested,
                overlay_urls.put_nowait,
                retry_timings=RetryTimings(
                    after_refusals_seconds=(0.02,), look_interval_seconds=0.01
                ),
            )
        )
        try:
            overlay_url = await asyncio.wait_for(overlay_urls.get(), timeout=20)
            for _ in range(500):
                shown_line = await status_line(session, overlay_url)
                if shown_line.endswith("the game is over"):
                    break
                await asyncio.sleep(0.02)
            assert shown_line == "GitHub answered 503: trying again once the game is over"
            assert len(github.asked_at_minutes) == 1
            games_running.clear()
            await asyncio.wait_for(github.has_taken_one.wait(), timeout=20)
            assert set(github.taken) == {copy_name("game-1")}
            assert len(github.asked_at_minutes) == 3
            stop_requested.set()
            await asyncio.wait_for(overlay_task, timeout=5)
        finally:
            stop_requested.set()
            overlay_task.cancel()
