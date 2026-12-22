"""Fetching the games played without the app: when it asks, what it asks, and when it goes on."""

import asyncio
import contextlib
import datetime
import errno
import itertools
import time
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from pydantic import JsonValue

from game_payloads import all_game_data
from leagueasymode import missed_games
from leagueasymode.atomic_write import write_whole
from leagueasymode.engine_status import StatusBoard
from leagueasymode.game_api import GameApiClient, NoAnswer
from leagueasymode.league_client import LeagueClient
from leagueasymode.missed_games import (
    MISSED_GAMES_TIMINGS,
    MissedGamesFetcher,
    MissedGamesTimings,
)
from leagueasymode.recording.file_format import ClientResource
from leagueasymode.recording.reader import iter_recording_lines
from leagueasymode.recording.sender import MISSED_GAMES_FOLDER
from local_servers import serve, unused_local_url
from match_history_client import (
    PlayedGame,
    StandInLeagueClient,
    details_path_of,
    history_identities,
    page_path,
    time_zone,
    timeline_path_of,
)
from test_missed_games import open_recording

FAST_TIMINGS: Final = MissedGamesTimings(
    look_seconds=0.01,
    question_pause_seconds=0.0,
    soon_again_seconds=0.02,
    later_again_seconds=0.02,
    longest_wait_seconds=0.05,
)
# The player's first recording, and the time the tests run at.
FIRST_START: Final = datetime.datetime(2026, 10, 28, 12, 0, 21, tzinfo=datetime.UTC)
NOW: Final = datetime.datetime(2026, 12, 22, 12, 0, tzinfo=datetime.UTC)
FIRST_GAME: Final = PlayedGame(5210000001, FIRST_START - datetime.timedelta(seconds=21))
# How many times a test looks, 5 ms apart, for what it waits for.
WAIT_STEPS: Final = 2000
SUMMONER_PATH: Final = "/lol-summoner/v1/current-summoner"


@pytest.fixture(autouse=True)
def a_machine_in_utc() -> Iterator[None]:
    with time_zone("UTC"):
        yield


def games_since(first: PlayedGame, count: int) -> list[PlayedGame]:
    """That many games after a first one, a day apart, and the first: newest first."""
    return [
        PlayedGame(first.game_id + number, first.created_at + datetime.timedelta(days=number))
        for number in range(count, -1, -1)
    ]


def note_recorded(recordings: Path, *games: PlayedGame) -> None:
    """Leave a recording's name in the folder for each game, as the recorder names it."""
    recordings.mkdir(parents=True, exist_ok=True)
    for game in games:
        started_at = game.created_at + datetime.timedelta(seconds=21)
        (recordings / f"game-{started_at:%Y-%m-%dT%H-%M-%SZ}.jsonl.xz").write_bytes(b"")


class SwitchedGame(GameApiClient):
    """The game's API, there only while the test says that a game runs."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        super().__init__(session, unused_local_url(), tls_context=None)
        self.is_running = False
        self.is_loading = False

    async def fetch_all_game_data(self) -> JsonValue | None:
        self.last_no_answer = NoAnswer(
            "no game", is_problem=False, is_nothing_listening=not self.is_loading
        )
        return all_game_data(60.0) if self.is_running else None


class Machine:
    """A player's Mac: the app's fetcher running, and the League client and the game around it."""

    def __init__(self, session: aiohttp.ClientSession, recordings: Path) -> None:
        self.recordings = recordings
        self.session = session
        self.game = SwitchedGame(session)
        self.board = StatusBoard(home_directory=recordings.parent)
        # Where the League client listens; None while it does not run.
        self.client_url: str | None = None
        self.client_password = "first"  # noqa: S105  a stand-in for the password the client picks
        self.look_count = 0
        self.sent_rounds: list[list[str]] = []

    async def connect(self) -> LeagueClient | None:
        self.look_count += 1
        if self.client_url is None:
            return None
        return LeagueClient(self.session, self.client_url, self.client_password, tls_context=None)

    async def send(self) -> None:
        self.sent_rounds.append(self.kept_names())

    def fetcher(self, timings: MissedGamesTimings = FAST_TIMINGS) -> MissedGamesFetcher:
        return MissedGamesFetcher(
            self.recordings,
            self.connect,
            self.game,
            send_games=self.send,
            status=self.board,
            timings=timings,
            clock=lambda: NOW,
        )

    def kept_names(self) -> list[str]:
        folder = self.recordings / MISSED_GAMES_FOLDER
        return sorted(path.name for path in folder.glob("*.jsonl.xz"))

    def part(self) -> tuple[str, str]:
        part = next(part for part in self.board.report().parts if part.key == "missed")
        return part.state, part.detail

    async def looks(self, count: int = 5) -> None:
        """Wait until the fetcher has looked for the client some more times."""
        awaited_count = self.look_count + count
        await until(lambda: self.look_count >= awaited_count)


async def until(is_reached: Callable[[], bool]) -> None:
    """Wait for something to be so, 10 seconds at most, or fail."""
    for _ in range(WAIT_STEPS):
        if is_reached():
            return
        await asyncio.sleep(0.005)
    pytest.fail("what the test waits for did not come")


def names_of(games: Sequence[PlayedGame]) -> list[str]:
    return sorted(f"missed-{game.created_at:%Y-%m-%dT%H-%M-%SZ}.jsonl.xz" for game in games)


def answered_paths(kept_path: Path) -> list[str]:
    return [
        line.path for line in iter_recording_lines(kept_path) if isinstance(line, ClientResource)
    ]


@contextlib.asynccontextmanager
async def a_machine(tmp_path: Path) -> AsyncIterator[Machine]:
    async with aiohttp.ClientSession() as session:
        yield Machine(session, tmp_path / "recordings")


@contextlib.asynccontextmanager
async def running(fetcher: MissedGamesFetcher) -> AsyncIterator[asyncio.Event]:
    stop_requested = asyncio.Event()
    job = asyncio.create_task(fetcher.run(stop_requested))
    try:
        yield stop_requested
    finally:
        stop_requested.set()
        await asyncio.wait_for(job, timeout=5)


async def test_the_missed_games_are_fetched_once_kept_and_sent(tmp_path: Path) -> None:
    [third, second, first] = games_since(FIRST_GAME, 2)
    client = StandInLeagueClient([third, second, first])
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
            await until(lambda: bool(machine.sent_rounds))
            # A catch-up that finished is not repeated while the same client runs.
            asked_paths = list(client.asked_paths)
            await machine.looks()
            assert client.asked_paths == asked_paths
        assert machine.kept_names() == names_of([second, third])
        assert machine.sent_rounds == [names_of([second, third])]
        assert machine.part() == (
            "ok",
            "Fetched 2 games played without the app since 28 October",
        )
    # Who plays, the list and a page that brings nothing new; then two questions a game, the
    # latest first.
    assert asked_paths == [
        SUMMONER_PATH,
        page_path(0),
        page_path(3),
        details_path_of(third),
        timeline_path_of(third),
        details_path_of(second),
        timeline_path_of(second),
    ]
    kept_path = machine.recordings / MISSED_GAMES_FOLDER / names_of([second])[0]
    assert answered_paths(kept_path) == [details_path_of(second), timeline_path_of(second)]


async def test_with_every_game_recorded_nothing_is_fetched_or_sent(tmp_path: Path) -> None:
    games = games_since(FIRST_GAME, 2)
    client = StandInLeagueClient(games)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, *games)
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == []
        assert machine.sent_rounds == []
        assert machine.part()[1] == "No game was played without the app since 28 October"


async def test_a_game_is_missed_though_the_next_one_recorded_is_not_in_the_list(
    tmp_path: Path,
) -> None:
    # The app was opened between two games: the second's recording starts three minutes after the
    # first ended, and the list does not hold the second, not yet or never.
    [missed, first] = games_since(FIRST_GAME, 1)
    recorded_at = missed.created_at + datetime.timedelta(seconds=missed.duration_seconds + 180)
    client = StandInLeagueClient([missed, first])
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)
        session: JsonValue = {"gameData": {"gameId": missed.game_id + 1}}
        recorded_name = f"game-{recorded_at:%Y-%m-%dT%H-%M-%SZ}"
        open_recording(machine.recordings, recorded_name, session).close()
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of([missed])


async def test_it_waits_for_the_client_and_looks_again_when_the_client_starts_anew(
    tmp_path: Path,
) -> None:
    [second, first] = games_since(FIRST_GAME, 1)
    client = StandInLeagueClient([second, first])
    async with a_machine(tmp_path) as machine, serve(client.application()) as client_url:
        note_recorded(machine.recordings, first)
        async with running(machine.fetcher()):
            await machine.looks()
            assert machine.part() == ("waiting", "Looked for once the League client runs")
            machine.client_url = client_url
            await until(lambda: machine.part()[0] == "ok")
            # The client was restarted: it listens with another password. A game was played.
            [third, *_] = games_since(FIRST_GAME, 2)
            client.games.insert(0, third)
            client.asked_paths.clear()
            machine.client_password = "second"  # noqa: S105  a stand-in
            await until(lambda: len(machine.kept_names()) == 2)
            await until(lambda: machine.part()[0] == "ok")
        assert machine.part()[1] == "Fetched 2 games played without the app since 28 October"
    assert [path for path in client.asked_paths if "products" not in path] == [
        SUMMONER_PATH,
        details_path_of(third),
        timeline_path_of(third),
    ]


async def test_a_second_start_fetches_nothing_twice_even_once_the_files_are_gone(
    tmp_path: Path,
) -> None:
    [third, second, first] = games_since(FIRST_GAME, 2)
    client = StandInLeagueClient([third, second, first])
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        client.asked_paths.clear()
        missed_folder = machine.recordings / MISSED_GAMES_FOLDER
        # One was sent and its file removed to make room.
        [sent_name, _] = machine.kept_names()
        (missed_folder / sent_name).unlink()
        (missed_folder / "sent-games.json").write_text(
            f'{{"sent": ["{sent_name.removesuffix(".jsonl.xz")}"]}}'
        )
        machine.board.set_part("missed", "waiting", "started again")
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.part()[1] == "Fetched 2 games played without the app since 28 October"
    assert client.asked_paths == [SUMMONER_PATH, page_path(0), page_path(3)]
    assert len(machine.sent_rounds) == 1


async def test_the_history_is_asked_page_by_page_until_it_brings_nothing_new(
    tmp_path: Path,
) -> None:
    games = games_since(FIRST_GAME, 44)
    client = StandInLeagueClient(games)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, games[-1])
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of(games[:-1])
    # The client gives 21 games a page, for it takes the last index in.
    assert [path for path in client.asked_paths if "products" in path] == [
        page_path(0),
        page_path(21),
        page_path(42),
        page_path(45),
    ]


async def test_no_page_is_asked_for_past_the_first_recording(tmp_path: Path) -> None:
    long_before = PlayedGame(5000000001, FIRST_GAME.created_at - datetime.timedelta(days=100))
    games = [*games_since(FIRST_GAME, 1), *games_since(long_before, 79)]
    client = StandInLeagueClient(games)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of(games[:1])
    assert [path for path in client.asked_paths if "products" in path] == [
        page_path(0),
        page_path(21),
    ]


async def test_a_history_that_does_not_go_back_far_enough_says_so(tmp_path: Path) -> None:
    games = games_since(FIRST_GAME, 10)
    # The client lists the latest four, played from 4 November on.
    client = StandInLeagueClient(games[:4])
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.part()[1] == (
            "Fetched 4 games played without the app since 28 October; the League client lists"
            " no game before 4 November"
        )


async def test_a_day_is_the_one_the_player_had(tmp_path: Path) -> None:
    client = StandInLeagueClient([FIRST_GAME])
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        # Noon in UTC on 28 October is past midnight in Auckland.
        with time_zone("Pacific/Auckland"):
            async with running(machine.fetcher()):
                await until(lambda: machine.part()[0] == "ok")
        assert machine.part()[1] == "No game was played without the app since 29 October"


async def test_a_player_without_recordings_has_nothing_swept_but_what_comes_after(
    tmp_path: Path,
) -> None:
    before = PlayedGame(5210000001, NOW - datetime.timedelta(days=3))
    after = PlayedGame(5210000002, NOW + datetime.timedelta(days=3))
    client = StandInLeagueClient([before])
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == []
        assert machine.part()[1] == "No game was played without the app since 22 December"
        client.games.insert(0, after)
        machine.board.set_part("missed", "waiting", "started again")
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of([after])


async def test_the_first_start_is_kept_before_the_client_ever_runs(tmp_path: Path) -> None:
    async with a_machine(tmp_path) as machine:
        async with running(machine.fetcher()):
            await machine.looks(1)
        kept_log = machine.recordings / MISSED_GAMES_FOLDER / missed_games.CATCH_UP_LOG_NAME
        assert '"2026-12-22T12:00:00Z"' in kept_log.read_text()


@pytest.mark.parametrize("is_loading", [False, True])
async def test_nothing_is_asked_during_a_game_and_it_goes_on_afterwards(
    tmp_path: Path, is_loading: bool
) -> None:
    [third, second, first] = games_since(FIRST_GAME, 2)
    client = StandInLeagueClient([third, second, first])
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)

        def start_a_game(path: str) -> None:
            if path == timeline_path_of(third):
                machine.game.is_loading = is_loading
                machine.game.is_running = not is_loading

        client.on_question = start_a_game
        async with running(machine.fetcher()):
            await until(lambda: machine.game.is_loading or machine.game.is_running)
            await machine.looks()
            # The question the game came upon was seen out, and its game kept.
            assert client.asked_paths[-1] == timeline_path_of(third)
            assert machine.kept_names() == names_of([third])
            assert machine.part() == (
                "waiting",
                "Fetched 1 game played without the app; 1 more is fetched after this game",
            )
            # The recorder's own round sends it, after the game.
            assert machine.sent_rounds == []
            client.on_question = lambda _path: None
            machine.game.is_loading = machine.game.is_running = False
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of([second, third])
        assert machine.sent_rounds == [names_of([second, third])]
    assert client.asked_paths.count(details_path_of(third)) == 1


async def test_with_a_game_running_from_the_start_it_waits_for_its_end(tmp_path: Path) -> None:
    client = StandInLeagueClient(games_since(FIRST_GAME, 1))
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        machine.game.is_running = True
        async with running(machine.fetcher()):
            await machine.looks()
            assert client.asked_paths == []
            assert machine.part() == ("waiting", "Looked for after this game")


async def test_a_client_that_quits_in_the_middle_is_gone_on_with_when_it_is_back(
    tmp_path: Path,
) -> None:
    [third, second, first] = games_since(FIRST_GAME, 2)
    client = StandInLeagueClient([third, second, first])
    async with a_machine(tmp_path) as machine:
        note_recorded(machine.recordings, first)
        async with running(machine.fetcher()):
            has_quit = asyncio.Event()

            def quit_after_the_first_game(path: str) -> None:
                if path == timeline_path_of(third):
                    has_quit.set()

            client.on_question = quit_after_the_first_game
            async with serve(client.application()) as machine.client_url:
                await has_quit.wait()
            # The lockfile of a client that crashed stays: the same address, and nobody there.
            await until(lambda: "once the League client" in machine.part()[1])
            assert machine.kept_names() in ([], names_of([third]))
            await machine.looks()
            client.on_question = lambda _path: None
            async with serve(client.application()) as machine.client_url:
                await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of([second, third])


async def test_a_stop_ends_it_between_two_questions(tmp_path: Path) -> None:
    games = games_since(FIRST_GAME, 30)
    client = StandInLeagueClient(games)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        # A second between two questions: this catch-up would take a minute.
        slow_timings = MissedGamesTimings(question_pause_seconds=1.0)
        async with running(machine.fetcher(slow_timings)) as stop_requested:
            await until(lambda: len(client.asked_paths) == 1)
            stopped_at_seconds = time.monotonic()
            stop_requested.set()
        assert time.monotonic() - stopped_at_seconds < 0.9
    assert client.asked_paths == [SUMMONER_PATH]


async def test_questions_are_asked_one_at_a_time_a_second_apart(tmp_path: Path) -> None:
    assert MISSED_GAMES_TIMINGS.question_pause_seconds >= 1.0
    client = StandInLeagueClient(games_since(FIRST_GAME, 2))
    asked_at_seconds: list[float] = []
    client.on_question = lambda _path: asked_at_seconds.append(time.monotonic())
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        spaced_timings = MissedGamesTimings(look_seconds=0.01, question_pause_seconds=0.05)
        async with running(machine.fetcher(spaced_timings)):
            await until(lambda: machine.part()[0] == "ok")
    gaps = [later - earlier for earlier, later in itertools.pairwise(asked_at_seconds)]
    assert len(gaps) == 6
    assert min(gaps) >= 0.045


async def test_without_the_current_summoner_the_history_is_asked_for_by_its_other_name(
    tmp_path: Path,
) -> None:
    client = StandInLeagueClient(games_since(FIRST_GAME, 1), is_summoner_known=False)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert len(machine.kept_names()) == 1
    assert client.asked_paths[1] == page_path(0, player="current-summoner")


@pytest.mark.parametrize(
    "page",
    [None, [], {"games": {"games": [{"id": 1}]}}, {"games": {"games": []}}, {"games": "none"}],
)
async def test_a_history_of_another_shape_fetches_nothing_and_is_asked_for_ever_less_often(
    tmp_path: Path, page: JsonValue
) -> None:
    client = StandInLeagueClient(games_since(FIRST_GAME, 1), answers_instead={page_path(0): page})
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        growing_waits = MissedGamesTimings(
            look_seconds=0.005,
            question_pause_seconds=0.0,
            soon_again_seconds=0.1,
            longest_wait_seconds=60.0,
        )
        async with running(machine.fetcher(growing_waits)):
            await until(lambda: client.asked_paths.count(page_path(0)) == 3)
            asked_after_seconds = time.monotonic()
            await machine.looks(20)
            # 0.1 s, then 0.2 s, and now 0.4 s.
            if time.monotonic() - asked_after_seconds < 0.35:
                assert client.asked_paths.count(page_path(0)) == 3
        assert machine.part() == (
            "waiting",
            "The League client did not give your match history: asked again later",
        )
        assert machine.kept_names() == []
        assert machine.sent_rounds == []


async def test_a_page_that_does_not_come_leaves_the_rest_for_later(tmp_path: Path) -> None:
    games = games_since(FIRST_GAME, 25)
    client = StandInLeagueClient(games, answers_instead={page_path(21): None})
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        async with running(machine.fetcher()):
            await until(lambda: "before 2 November" in machine.part()[1])
            assert machine.part() == (
                "waiting",
                "Fetched 21 games played without the app since 28 October; the League client"
                " lists no game before 2 November: asked again later",
            )
            assert machine.kept_names() == names_of(games[:21])
            client.answers_instead.clear()
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of(games[:-1])


@pytest.mark.parametrize(
    ("is_the_other_recorded", "said"),
    [
        (
            False,
            "Fetched 1 game played without the app since 28 October; 1 game in the League"
            " client's list could not be read",
        ),
        (
            True,
            "Fetched no game played without the app since 28 October; 1 game in the League"
            " client's list could not be read",
        ),
    ],
)
async def test_a_listed_game_that_cannot_be_read_is_said_and_asked_for_again(
    tmp_path: Path, is_the_other_recorded: bool, said: str
) -> None:
    [third, second, first] = games_since(FIRST_GAME, 2)
    long_before = PlayedGame(5000000001, FIRST_GAME.created_at - datetime.timedelta(days=100))
    client = StandInLeagueClient([third, second, first, long_before])
    # Neither game's length can be read; the older one is from before the first recording.
    client.lengths_instead = {third.game_id: None, long_before.game_id: None}
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first, *([second] if is_the_other_recorded else []))
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "problem")
            assert machine.part()[1] == said
            assert machine.kept_names() == names_of([] if is_the_other_recorded else [second])
            # The page after the first starts where the first ended, unread games counted.
            assert page_path(4) in client.asked_paths
            client.lengths_instead = {}
            await until(lambda: machine.part()[0] == "ok")
        assert set(names_of([third])) <= set(machine.kept_names())


async def test_a_game_whose_details_do_not_come_is_left_for_the_next_time(tmp_path: Path) -> None:
    [third, second, first] = games_since(FIRST_GAME, 2)
    other_game = {**third.details(), "gameId": 1}
    client = StandInLeagueClient(
        [third, second, first], answers_instead={details_path_of(second): other_game}
    )
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)
        async with running(machine.fetcher()):
            await until(lambda: "asked for again" in machine.part()[1])
            assert machine.part() == (
                "waiting",
                "Fetched 1 game played without the app; the League client did not give 1 more:"
                " asked for again later",
            )
            assert machine.kept_names() == names_of([third])
            # Its timeline is not asked for without them.
            assert timeline_path_of(second) not in client.asked_paths
            client.answers_instead.clear()
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of([second, third])


async def test_a_game_whose_question_breaks_the_connection_off_holds_up_no_other(
    tmp_path: Path,
) -> None:
    [fourth, third, second, first] = games_since(FIRST_GAME, 3)
    client = StandInLeagueClient(
        [fourth, third, second, first], broken_off_paths={details_path_of(third)}
    )
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)
        one_try = MissedGamesTimings(look_seconds=0.01, question_pause_seconds=0.0)
        async with running(machine.fetcher(one_try)):
            await until(lambda: len(machine.kept_names()) == 2)
            await machine.looks()
        assert machine.kept_names() == names_of([second, fourth])
        # The client runs, so it is not waited for: the game is asked for again, and not at once.
        assert machine.part() == (
            "waiting",
            "Fetched 2 games played without the app; the League client did not give 1 more:"
            " asked for again later",
        )
    assert client.asked_paths.count(SUMMONER_PATH) == 1


async def test_a_client_that_gives_no_games_details_is_asked_for_a_few_and_let_be(
    tmp_path: Path,
) -> None:
    games = games_since(FIRST_GAME, 15)
    client = StandInLeagueClient(
        games, answers_instead={details_path_of(game): None for game in games}
    )
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        patient_timings = MissedGamesTimings(look_seconds=0.01, question_pause_seconds=0.0)
        async with running(machine.fetcher(patient_timings)):
            await until(lambda: "did not give 15" in machine.part()[1])
            await machine.looks()
        assert machine.part()[1] == (
            "The League client did not give 15 games played without the app: asked for again later"
        )
    assert len([path for path in client.asked_paths if "/v1/games/" in path]) == 5


async def test_old_games_whose_details_are_gone_do_not_hold_up_the_newer_ones(
    tmp_path: Path,
) -> None:
    games = games_since(FIRST_GAME, 12)
    # The client lists all twelve, and gives the details of the latest four alone.
    client = StandInLeagueClient(
        games, answers_instead={details_path_of(game): None for game in games[4:]}
    )
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        one_try = MissedGamesTimings(look_seconds=0.01, question_pause_seconds=0.0)
        async with running(machine.fetcher(one_try)):
            await until(lambda: "did not give 8 more" in machine.part()[1])
        assert machine.kept_names() == names_of(games[:4])


async def test_the_next_start_of_the_app_asks_first_for_the_games_not_refused_yet(
    tmp_path: Path,
) -> None:
    games = games_since(FIRST_GAME, 7)
    client = StandInLeagueClient(
        games, answers_instead={details_path_of(game): None for game in games[:5]}
    )
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        one_try = MissedGamesTimings(look_seconds=0.01, question_pause_seconds=0.0)
        async with running(machine.fetcher(one_try)):
            await until(lambda: "did not give 7" in machine.part()[1])
        assert machine.kept_names() == []
        async with running(machine.fetcher(one_try)):
            await until(lambda: "did not give 5 more" in machine.part()[1])
        assert machine.kept_names() == names_of(games[5:7])


async def test_a_timeline_refused_twice_is_done_without(tmp_path: Path) -> None:
    [second, first] = games_since(FIRST_GAME, 1)
    client = StandInLeagueClient(
        [second, first], answers_instead={timeline_path_of(second): {"message": "not here"}}
    )
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)
        # Refused once before the app was closed: the count is kept.
        one_try = MissedGamesTimings(look_seconds=0.01, question_pause_seconds=0.0)
        async with running(machine.fetcher(one_try)):
            await until(lambda: "asked for again" in machine.part()[1])
            await machine.looks()
        assert machine.kept_names() == []
        assert client.asked_paths.count(timeline_path_of(second)) == 1
        async with running(machine.fetcher(one_try)):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of([second])
    assert client.asked_paths.count(timeline_path_of(second)) == 2
    kept_path = machine.recordings / MISSED_GAMES_FOLDER / names_of([second])[0]
    assert answered_paths(kept_path) == [details_path_of(second)]


@pytest.mark.parametrize("trouble", ["failing", "broken off"])
async def test_a_timeline_that_fails_is_not_taken_for_one_refused(
    tmp_path: Path, trouble: str
) -> None:
    [second, first] = games_since(FIRST_GAME, 1)
    client = StandInLeagueClient([second, first])
    troubled_paths = client.failing_paths if trouble == "failing" else client.broken_off_paths
    troubled_paths.add(timeline_path_of(second))
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)

        def recover_after_the_third(path: str) -> None:
            if client.asked_paths.count(details_path_of(second)) == 4:
                troubled_paths.discard(path)

        client.on_question = recover_after_the_third
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        kept_path = machine.recordings / MISSED_GAMES_FOLDER / names_of([second])[0]
    assert answered_paths(kept_path) == [details_path_of(second), timeline_path_of(second)]


async def test_a_timeline_that_fails_five_times_is_done_without(tmp_path: Path) -> None:
    [second, first] = games_since(FIRST_GAME, 1)
    client = StandInLeagueClient([second, first], failing_paths={timeline_path_of(second)})
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        kept_path = machine.recordings / MISSED_GAMES_FOLDER / names_of([second])[0]
    assert answered_paths(kept_path) == [details_path_of(second)]
    assert client.asked_paths.count(timeline_path_of(second)) == 5


async def test_a_full_disk_is_said_and_the_game_is_fetched_when_there_is_room(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    [second, first] = games_since(FIRST_GAME, 1)
    client = StandInLeagueClient([second, first])

    def full_disk(_file_path: Path, _contents: str | bytes) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(missed_games, "write_whole", full_disk)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "problem")
            assert machine.part()[1] == (
                "Could not write to the missed games' folder (the disk is full): tried again later"
            )
            assert machine.kept_names() == []
            assert machine.sent_rounds == []
            monkeypatch.setattr(missed_games, "write_whole", write_whole)
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of([second])


async def test_a_disk_that_fills_up_part_way_sends_what_was_kept_and_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    [third, second, first] = games_since(FIRST_GAME, 2)
    client = StandInLeagueClient([third, second, first])

    def room_for_one(file_path: Path, contents: str | bytes) -> None:
        if file_path.name in names_of([second]):
            raise OSError(errno.ENOSPC, "No space left on device")
        write_whole(file_path, contents)

    monkeypatch.setattr(missed_games, "write_whole", room_for_one)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, first)
        one_try = MissedGamesTimings(look_seconds=0.01, question_pause_seconds=0.0)
        async with running(machine.fetcher(one_try)):
            await until(lambda: bool(machine.sent_rounds))
            await machine.looks()
        assert machine.sent_rounds == [names_of([third])]
        assert machine.part()[0] == "problem"
    assert client.asked_paths.count(SUMMONER_PATH) == 1


async def test_a_disk_full_from_the_first_start_stops_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Without a recording the first start is written down, before the client is looked for.
    def full_disk(_file_path: Path, _contents: str | bytes) -> None:
        raise OSError(errno.EROFS, "Read-only file system")

    monkeypatch.setattr(missed_games, "write_whole", full_disk)
    async with a_machine(tmp_path) as machine, running(machine.fetcher()):
        await until(lambda: machine.part()[0] == "problem")
        assert machine.part()[1] == (
            "Could not write to the missed games' folder (OSError): tried again later"
        )


async def test_more_games_than_the_most_at_once_are_said_and_fetched_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert missed_games.MOST_GAMES_AT_ONCE == 200
    monkeypatch.setattr(missed_games, "MOST_GAMES_AT_ONCE", 3)
    games = games_since(FIRST_GAME, 5)
    client = StandInLeagueClient(games)
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        seen_details: set[str] = set()
        client.on_question = lambda _path: seen_details.add(machine.part()[1])
        async with running(machine.fetcher()):
            await until(lambda: machine.part()[0] == "ok")
        assert machine.kept_names() == names_of(games[:-1])
    assert "Fetching the games played without the app: 2 of 3 so far" in seen_details
    assert (
        "Fetched 3 games played without the app; no more than 3 are fetched at once, and the"
        " others come later" in seen_details
    )
    assert [len(names) for names in machine.sent_rounds] == [3, 5]


async def test_no_status_line_and_no_log_line_names_the_player(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    games = games_since(FIRST_GAME, 2)
    client = StandInLeagueClient(games, answers_instead={timeline_path_of(games[0]): None})
    details: set[str] = set()
    async with a_machine(tmp_path) as machine, serve(client.application()) as machine.client_url:
        note_recorded(machine.recordings, FIRST_GAME)
        client.on_question = lambda _path: details.add(machine.part()[1])
        with caplog.at_level("INFO", logger="leagueasymode"):
            async with running(machine.fetcher()):
                await until(lambda: machine.part()[0] == "ok")
        details.add(machine.part()[1])
    identities = [*history_identities(), *(str(game.game_id) for game in games)]
    said_text = "\n".join([*details, *(record.getMessage() for record in caplog.records)])
    assert "without its timeline" in said_text
    assert not [identity for identity in identities if identity in said_text]
