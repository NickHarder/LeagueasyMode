"""A round of sending that failed is tried again by itself while the engine runs."""

import asyncio
import base64
import contextlib
import datetime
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
from pydantic import JsonValue, SecretStr

from game_payloads import all_game_data, game_start_event
from leagueasymode.cli import run_overlay
from leagueasymode.config import Settings
from leagueasymode.engine_status import EngineStatus, StatusBoard
from leagueasymode.recording import sender as sender_module
from leagueasymode.recording import writer as writer_module
from leagueasymode.recording.sender import SENT_LOG_NAME, GameSender, SentLog
from leagueasymode.recording.sending_retries import RetryTimings, retry_failed_rounds
from leagueasymode.recording.writer import RecordingWriter
from local_servers import serve, unused_local_url
from test_recorder import game_end_event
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
        # What a test does as each put arrives.
        self.on_asked: Callable[[], None] = lambda: None

    def application(self) -> web.Application:
        application = web.Application()

        async def put_contents(request: web.Request) -> web.Response:
            self.asked_at_minutes.append(self.clock.now_seconds / 60)
            self.is_asked.set()
            self.on_asked()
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
            is_game_running=is_game_running,
        )
        stop_requested = asyncio.Event()
        started_at_minutes: list[float] = []

        async def send_round() -> None:
            started_at_minutes.append(github.clock.now_seconds / 60)
            await sender.send_unsent(gives_way_to_a_game=True)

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
        for minutes in (0, 1, 1, 1.5, 2):
            await retries.clock.pass_minutes(minutes)
            said.append(sending_part(retries.board))
        [sending] = [part for part in retries.board.report().parts if part.key == "sending"]
        # Looked at again with nothing new to say, the line keeps the time it last changed.
        await retries.clock.pass_minutes(0)
        assert sending in retries.board.report().parts
    assert said == [
        ("problem", f"GitHub answered 503: trying again in {wait}")
        for wait in ("1 minute", "5 minutes", "4 minutes", "3 minutes", "1 minute")
    ]


async def test_a_mac_that_wakes_up_has_a_minute_to_find_its_network_again(tmp_path: Path) -> None:
    # A round at the moment of waking finds no network yet, and the next was half an hour away.
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = GitHubThatRefuses(HandClock(), refusal_count=5)
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        for _ in range(25):
            await retries.clock.pass_minutes(1)
        await retries.clock.pass_minutes(8 * 60)
        assert github.asked_at_minutes == [0, 1, 6, 21]
        assert sending_part(retries.board)[1] == "GitHub answered 503: trying again in 1 minute"
        for _ in range(6):
            await retries.clock.pass_minutes(1)
    assert github.asked_at_minutes == [0, 1, 6, 21, 506, 511]
    assert set(github.taken) == {copy_name("game-1")}


async def test_a_mac_that_only_wakes_for_moments_still_sends_its_games(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = GitHubThatRefuses(HandClock(), refusal_count=1)
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        for _ in range(4):
            await retries.clock.pass_minutes(15)
    # The first waking puts the round off by a minute; the second finds it due.
    assert github.asked_at_minutes == [0, 30]
    assert set(github.taken) == {copy_name("game-1")}


async def test_a_round_that_takes_minutes_is_not_taken_for_a_sleep(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = GitHubThatRefuses(HandClock(), refusal_count=1000)
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        github.is_asked.clear()
        github.may_answer.clear()
        retries.clock.now_seconds += 60
        await asyncio.wait_for(github.is_asked.wait(), timeout=20)
        retries.clock.now_seconds += 10 * 60
        github.may_answer.set()
        await retries.clock.pass_minutes(0)
        assert sending_part(retries.board)[1] == "GitHub answered 503: trying again in 5 minutes"


async def test_the_status_page_counts_the_games_while_a_round_sends_them(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1", "game-2", "game-3"])
    github = GitHubThatRefuses(HandClock(), refusal_count=1)
    said_when_asked: list[tuple[str, str]] = []
    async with retrying(github, recordings) as retries:
        github.on_asked = lambda: said_when_asked.append(sending_part(retries.board))
        await retries.round_from_elsewhere()
        await retries.clock.pass_minutes(1)
        assert sending_part(retries.board) == (
            "ok",
            f"Sent 3 games to {REPOSITORY}; 3 sent in all",
        )
    assert said_when_asked == [
        ("waiting", f"Sending games to {REPOSITORY}: {sent_count} of 3 sent")
        for sent_count in (0, 0, 1, 2)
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


def make_an_hour_old(plain_path: Path) -> None:
    an_hour_ago_seconds = time.time() - 3600
    os.utime(plain_path, (an_hour_ago_seconds, an_hour_ago_seconds))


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


async def test_a_game_left_open_a_moment_ago_goes_once_it_is_old_enough_to_close(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    left_open = write_unfinished_game(recordings, "game-open", minutes_ago=5)
    github = GitHubThatRefuses(HandClock(), refusal_count=0)
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        assert sending_part(retries.board) == (
            "problem",
            "1 recording is not closed yet (left open less than 20 minutes ago): "
            "trying again in 1 minute",
        )
        await retries.clock.pass_minutes(1)
        assert github.taken == {}
        make_an_hour_old(left_open)
        for _ in range(5):
            await retries.clock.pass_minutes(1)
        assert set(github.taken) == {copy_name("game-open")}
        assert retries.started_at_minutes == [1, 6]


async def test_a_recording_being_written_is_not_waited_for(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    game_writer = RecordingWriter(recordings / "game-now.jsonl")
    game_writer.write_started(datetime.datetime.now(datetime.UTC), "test", 0.5)
    github = GitHubThatRefuses(HandClock(), refusal_count=0)
    async with retrying(github, recordings) as retries:
        await retries.round_from_elsewhere()
        await retries.clock.pass_minutes(60)
        assert sending_part(retries.board)[0] == "ok"
        assert retries.started_at_minutes == []
    game_writer.abandon()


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
    junk = write_unfinished_game(recordings, "game-junk", minutes_ago=60)
    junk.write_bytes(b"no recording\n")
    make_an_hour_old(junk)
    # Nothing under a recording's name that the system will not give the bytes of, either.
    folder = recordings / "game-folder.jsonl"
    folder.mkdir()
    make_an_hour_old(folder)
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


async def test_a_game_that_starts_in_a_round_holds_back_the_games_not_copied_yet(
    tmp_path: Path,
) -> None:
    # Weeks of games are minutes of copying, which slows the game's own overlay.
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1", "game-2", "game-3"])
    github = GitHubThatRefuses(HandClock(), refusal_count=1)
    games_running: list[str] = []
    async with retrying(github, recordings, is_game_running=lambda: bool(games_running)) as retries:
        await retries.round_from_elsewhere()
        github.on_asked = lambda: games_running.append("a game")
        await retries.clock.pass_minutes(1)
        assert set(github.taken) == {copy_name("game-1")}
        for _ in range(35):
            await retries.clock.pass_minutes(1)
        assert sending_part(retries.board) == (
            "waiting",
            f"Sent 1 game to {REPOSITORY}; 1 sent in all; 2 still to go: "
            "trying again once the game is over",
        )
        github.on_asked = lambda: None
        games_running.clear()
        await retries.clock.pass_minutes(0)
        assert retries.started_at_minutes == [1, 36]
        assert sending_part(retries.board) == (
            "ok",
            f"Sent 2 games to {REPOSITORY}; 3 sent in all",
        )


async def test_a_round_the_player_asks_for_goes_on_through_a_game(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1", "game-2"])
    github = GitHubThatRefuses(HandClock(), refusal_count=0)
    async with retrying(github, recordings, is_game_running=lambda: True) as retries:
        await retries.sender.send_unsent()
    assert set(github.taken) == {copy_name("game-1"), copy_name("game-2")}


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


@pytest.mark.parametrize(
    ("repository", "setting_problem"),
    [("", None), (REPOSITORY, "a setting nobody can read")],
    ids=["sending is off", "a refused setting"],
)
async def test_a_round_asked_for_after_an_error_is_none_where_nothing_is_sent(
    tmp_path: Path, repository: str, setting_problem: str | None
) -> None:
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    github = GitHubThatRefuses(HandClock(), refusal_count=0)
    async with retrying(
        github, recordings, repository=repository, setting_problem=setting_problem
    ) as retries:
        await retries.round_from_elsewhere()
        said = sending_part(retries.board)
        retries.sender.ask_for_another_round("A recording stopped on an error")
        await retries.clock.pass_minutes(60)
        assert retries.started_at_minutes == []
        assert sending_part(retries.board) == said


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
        # What the last round ran into may be over: the line says what this one does.
        assert sending_part(retries.board) == (
            "waiting",
            f"Sending games to {REPOSITORY}: 0 of 1 sent",
        )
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


def settings_of_an_engine(tmp_path: Path, game_url: str, github_url: str) -> Settings:
    return Settings(
        game_api_base_url=game_url,
        league_client_base_url=unused_local_url(),
        poll_interval_seconds=0.02,
        record_while_running=False,
        download_patch_stats=False,
        patch_data_directory=tmp_path / "patch-data",
        recordings_directory=tmp_path / "recordings",
        accuracy_history=tmp_path / "accuracy-history.jsonl",
        last_game_summary=tmp_path / "last-game.json",
        send_games_to=REPOSITORY,
        github_token=SecretStr(TOKEN),
        github_api_base_url=github_url,
    )


@contextlib.asynccontextmanager
async def running_engine(settings: Settings) -> AsyncIterator[str]:
    """The whole engine, retrying after hundredths of a second; gives the overlay's address."""
    stop_requested = asyncio.Event()
    overlay_urls: asyncio.Queue[str] = asyncio.Queue()
    overlay_task = asyncio.create_task(
        run_overlay(
            settings,
            stop_requested,
            overlay_urls.put_nowait,
            retry_timings=RetryTimings(after_refusals_seconds=(0.02,), look_interval_seconds=0.01),
        )
    )
    try:
        yield await asyncio.wait_for(overlay_urls.get(), timeout=20)
        stop_requested.set()
        await asyncio.wait_for(overlay_task, timeout=5)
    finally:
        stop_requested.set()
        overlay_task.cancel()


async def wait_for_status(
    session: aiohttp.ClientSession, overlay_url: str, is_shown: Callable[[str], bool]
) -> str:
    """The first line on sending that is as asked for, or the last of ten seconds."""
    for _ in range(500):
        shown_line = await status_line(session, overlay_url)
        if is_shown(shown_line):
            break
        await asyncio.sleep(0.02)
    return shown_line


class StandInGame:
    """The game's API: one answer again and again, until the game is gone and nothing listens."""

    def __init__(self, answer: JsonValue) -> None:
        # None for the 404 of a game that loads.
        self.answer = answer
        self.request_count = 0
        # Set once the engine has read an answer, and so asks for the next.
        self.is_read = asyncio.Event()
        self._server = contextlib.AsyncExitStack()

    async def __aenter__(self) -> str:
        application = web.Application()
        application.router.add_get("/liveclientdata/allgamedata", self._give_the_answer)
        return await self._server.enter_async_context(serve(application))

    async def __aexit__(self, *_error: object) -> None:
        await self.quit()

    async def quit(self) -> None:
        await self._server.aclose()

    async def _give_the_answer(self, _request: web.Request) -> web.Response:
        self.request_count += 1
        if self.request_count > 1:
            self.is_read.set()
        if self.answer is None:
            return web.json_response({"errorCode": "RESOURCE_NOT_FOUND"}, status=404)
        return web.json_response(self.answer)


def answer_nobody_can_read() -> JsonValue:
    """A running game's answer with a field of another kind, as a patch may bring."""
    game_answer = all_game_data(60.0)
    assert isinstance(game_answer, dict)
    return {**game_answer, "gameData": {"gameTime": {"seconds": 60.0}}}


@pytest.mark.parametrize(
    "game_answer",
    [all_game_data(60.0), answer_nobody_can_read(), None],
    ids=["a game", "a game nobody can read", "a loading screen"],
)
async def test_the_engine_sends_a_refused_game_by_itself_once_no_game_is_running(
    tmp_path: Path, game_answer: JsonValue
) -> None:
    write_games(tmp_path / "recordings", ["game-1"])
    game = StandInGame(game_answer)
    github = GitHubThatRefuses(HandClock(), refusal_count=2)
    # GitHub refuses the start's round only once the engine has read the game's first answer.
    github.may_answer.clear()
    async with (
        game as game_url,
        serve(github.application()) as github_url,
        aiohttp.ClientSession() as session,
        running_engine(settings_of_an_engine(tmp_path, game_url, github_url)) as overlay_url,
    ):
        await asyncio.wait_for(game.is_read.wait(), timeout=20)
        github.may_answer.set()
        shown_line = await wait_for_status(
            session, overlay_url, lambda line: line.endswith("the game is over")
        )
        assert shown_line == "GitHub answered 503: trying again once the game is over"
        assert len(github.asked_at_minutes) == 1
        await game.quit()
        await asyncio.wait_for(github.has_taken_one.wait(), timeout=20)
        assert set(github.taken) == {copy_name("game-1")}
        assert len(github.asked_at_minutes) == 3


async def test_the_engines_round_at_the_start_gives_way_to_a_game_too(tmp_path: Path) -> None:
    # Back after weeks, with a backlog: the app is opened, and a game begun before all are copied.
    write_games(tmp_path / "recordings", ["game-1", "game-2", "game-3"])
    game = StandInGame(all_game_data(60.0))
    github = GitHubThatRefuses(HandClock(), refusal_count=0)
    github.may_answer.clear()
    async with (
        game as game_url,
        serve(github.application()) as github_url,
        aiohttp.ClientSession() as session,
        running_engine(settings_of_an_engine(tmp_path, game_url, github_url)) as overlay_url,
    ):
        await asyncio.wait_for(game.is_read.wait(), timeout=20)
        github.may_answer.set()
        shown_line = await wait_for_status(
            session, overlay_url, lambda line: line.endswith("the game is over")
        )
        assert shown_line == (
            f"Sent 1 game to {REPOSITORY}; 1 sent in all; 2 still to go: "
            "trying again once the game is over"
        )
        assert set(github.taken) == {copy_name("game-1")}
        await game.quit()
        await wait_for_status(session, overlay_url, lambda line: line.endswith("3 sent in all"))
        assert len(github.taken) == 3


@pytest.mark.parametrize("is_mid_game", [True, False], ids=["while recording", "when closing"])
async def test_a_game_the_recorder_left_open_on_a_full_disk_is_sent_by_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, is_mid_game: bool
) -> None:
    recordings = tmp_path / "recordings"
    game = StandInGame(all_game_data(60.0))
    github = GitHubThatRefuses(HandClock(), refusal_count=0)
    async with (
        game as game_url,
        serve(github.application()) as github_url,
        aiohttp.ClientSession() as session,
    ):
        settings = settings_of_an_engine(tmp_path, game_url, github_url).model_copy(
            update={"record_while_running": True}
        )
        async with running_engine(settings) as overlay_url:
            for _ in range(500):
                left_open = [path for path in recordings.glob("*.jsonl") if path.stat().st_size]
                if left_open:
                    break
                await asyncio.sleep(0.02)
            with no_room_among(recordings), monkeypatch.context() as full_disk:
                if is_mid_game:
                    full_disk.setattr(RecordingWriter, "write_snapshot", no_room_for_a_line)
                    held_back_line = await wait_for_status(
                        session, overlay_url, lambda line: line.endswith("the game is over")
                    )
                    assert held_back_line == (
                        "A recording stopped on an error: trying again once the game is over"
                    )
                game.answer = all_game_data(61.0, [game_start_event(), game_end_event(61.0)])
                await asyncio.sleep(0.2)
                await game.quit()
                waiting_line = await wait_for_status(
                    session, overlay_url, lambda line: "not closed yet" in line
                )
                assert "left open less than 20 minutes ago" in waiting_line
            make_an_hour_old(left_open[0])
            # The error's crash report goes too, and may have gone first.
            while copy_name(left_open[0].name.removesuffix(".jsonl")) not in github.taken:
                github.has_taken_one.clear()
                await asyncio.wait_for(github.has_taken_one.wait(), timeout=20)


def no_room_for_a_line(
    _writer: RecordingWriter, _received_at_seconds: float, _payload: JsonValue
) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")
