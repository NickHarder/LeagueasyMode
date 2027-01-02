"""The trends over every recorded game: the record, and the last games against all of them.

The numbers come from the end-of-game stats each finished recording holds, the one answer that has
everything a trend needs: who played what, who won, and each player's deaths, kills and damage. The
last game's summary holds one game, and the accuracy history holds the estimators' scores, so
neither can be asked. Reading a recording takes the better part of a second, so each is read once
and what it says is kept, a line a game, in `game-trends.jsonl` in the application's directory
(`LEAGUEASYMODE_GAME_TRENDS` moves it). A line that cannot be read costs only its own game, which
is read from its recording again; a game whose recording is gone stays. A line an older build kept,
before a number was added, is read from its recording again too, once, for that number.

Nothing is read until a page asks, the trends' own (`/trends.html`) or the post-game window
(`/summary.html`), which holds the last game's deaths against those of the games before it; and
nothing during a game: the page then shows what is kept, and the rest is read once the game is over.

Left out, and counted on the page: remakes and Practice Tool games, games whose end-of-game stats
never came, copies with the doctor's damage signs (`doctor.py`), whose numbers are not the game's,
and files that cannot be read. A line names the recording's file, the champion and the numbers;
never a player.
"""

import asyncio
import json
import logging
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from leagueasymode.atomic_write import write_whole
from leagueasymode.doctor import examine_recording
from leagueasymode.finished_games import finished_recordings_in, read_finished_game
from leagueasymode.recorder import END_OF_GAME_STATS_PATH
from leagueasymode.recording.file_format import RecordingFormatError
from leagueasymode.roast.end_of_game import quick_game_roast
from leagueasymode.scoring import counts_toward_thresholds, read_followed_game

SECONDS_PER_MINUTE: Final = 60.0
LAST_GAMES_COUNT: Final = 10
UNKNOWN_MODE: Final = "Unknown mode"
LAST_GAMES_NAME: Final = "Last 10 games"
ALL_GAMES_NAME: Final = "All games"
# Raised when a game's line gains a number, so that the games kept without it are read again:
# 2 added the deaths while outnumbered, 3 the times you stayed too long after a big lead.
KEPT_FACTS_VERSION: Final = 3

type LeftOutReason = Literal["not_a_full_game", "no_final_numbers", "damaged", "unreadable"]
# In the order the page tells them.
LEFT_OUT_REASONS: Final[tuple[LeftOutReason, ...]] = (
    "not_a_full_game",
    "no_final_numbers",
    "damaged",
    "unreadable",
)

logger = logging.getLogger(__name__)


class PlayedGame(BaseModel):
    """One game's numbers for the player on this machine."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # None when the numbers name none, or in a copy, whose ids are numbered afresh in each file.
    game_id: int | None
    started_at: AwareDatetime
    champion: str
    # The queue as the client calls it, such as "ARAM: Mayhem".
    mode: str
    has_won: bool
    duration_seconds: int
    deaths: int
    # How many of them came while your side had fewer alive than theirs; None where nobody counts
    # them, as on the Rift, and while only an older build has read the game.
    outnumbered_deaths: int | None = None
    # How often you stayed too long after a big lead (`inference/big_leads.py`); None off the
    # Howling Abyss, and while only an older build has read the game.
    overstays: int | None = None
    # Shares from 0 to 1; None when the team did no damage or got no kill.
    damage_share: float | None
    kill_participation: float | None


class KeptGame(BaseModel):
    """What one recording says, as `game-trends.jsonl` keeps it: a game, or why it is left out."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    recording_name: str
    left_out: LeftOutReason | None
    played: PlayedGame | None
    # Which numbers the line was kept with; the lines of builds before this field do not say.
    facts_version: int = 1

    @property
    def lacks_a_number(self) -> bool:
        """Whether an older build kept this game, without a number a line has now.

        Returns:
            True for a game to read again; never for one that is left out.
        """
        return self.played is not None and self.facts_version < KEPT_FACTS_VERSION


class TrendRow(BaseModel):
    """One game's line on the page."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # By which the post-game window finds the last game among the others.
    recording_name: str
    started_at: AwareDatetime
    champion: str
    mode: str
    has_won: bool
    duration_seconds: int
    deaths_per_minute: float
    outnumbered_deaths: int | None
    overstays: int | None
    damage_share: float | None
    kill_participation: float | None


class TrendGroup(BaseModel):
    """Some of the games together: their record, and each number's average over them."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # "All games", "Last 10 games", a champion or a mode.
    name: str
    game_count: int
    win_count: int
    loss_count: int
    # The plain average of the games' own numbers; None without a game that has the number.
    deaths_per_minute: float | None
    damage_share: float | None
    kill_participation: float | None


class LeftOutCount(BaseModel):
    """How many recordings are left out for one reason."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reason: LeftOutReason
    count: int


class GameTrends(BaseModel):
    """The trends page's contract."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Newest first.
    games: list[TrendRow]
    all_games: TrendGroup
    # None up to ten games, when they are all of them.
    last_games: TrendGroup | None
    # The most played first.
    by_champion: list[TrendGroup]
    by_mode: list[TrendGroup]
    left_out: list[LeftOutCount]
    # Finished recordings still to be read, and whether they wait for the game on now to end.
    unread_count: int
    is_waiting: bool
    # The newest of those, read first: the post-game window waits while it is newer than a game it
    # would show. Recordings are named by when they began, so their names sort by time.
    newest_unread_recording_name: str | None


class TrendsKeeper:
    """Reads each finished recording once, in the background, and keeps what it says."""

    def __init__(self, trends_path: Path, recordings_directory: Path) -> None:
        """Load the games kept so far; it blocks on the file.

        Args:
            trends_path: Where the games are kept.
            recordings_directory: The recordings' folder.
        """
        self._trends_path: Final = trends_path
        self._recordings_directory: Final = recordings_directory
        self._games_by_recording: Final = {
            game.recording_name: game for game in load_kept_games(trends_path)
        }
        self._reading: asyncio.Task[None] | None = None

    async def current_trends(self, *, is_game_running: Callable[[], bool]) -> GameTrends:
        """Return the trends over the games read so far, and have the rest read.

        Args:
            is_game_running: Whether a game is on now, in which nothing is read.

        Returns:
            The trends, with how many recordings are still to be read.
        """
        recording_paths = await asyncio.to_thread(
            finished_recordings_in, self._recordings_directory
        )
        # The newest first: the post-game window waits for the last game and the few before it.
        unread_paths = [
            path
            for path in reversed(recording_paths)
            if (kept_game := self._games_by_recording.get(path.name)) is None
            or kept_game.lacks_a_number
        ]
        is_waiting = is_game_running()
        is_reading = self._reading is not None and not self._reading.done()
        if unread_paths and not is_waiting and not is_reading:
            self._reading = asyncio.create_task(self._read_games(unread_paths, is_game_running))
        return await asyncio.to_thread(
            trends_of,
            list(self._games_by_recording.values()),
            unread_recording_names=[path.name for path in unread_paths],
            is_waiting=is_waiting and bool(unread_paths),
        )

    async def stop(self) -> None:
        """Stop reading recordings; at most the one in hand is still kept."""
        if self._reading is not None:
            self._reading.cancel()
            await asyncio.gather(self._reading, return_exceptions=True)

    async def _read_games(
        self, recording_paths: Sequence[Path], is_game_running: Callable[[], bool]
    ) -> None:
        """Read recordings one at a time, until a game starts, keeping what each says.

        Args:
            recording_paths: The recordings.
            is_game_running: Whether a game is on now.
        """
        for recording_path in recording_paths:
            if is_game_running():
                return
            read_game = await asyncio.to_thread(read_kept_game, recording_path)
            game = _with_what_was_kept(read_game, self._games_by_recording.get(recording_path.name))
            other_games = [
                kept_game
                for name, kept_game in self._games_by_recording.items()
                if name != recording_path.name
            ]
            try:
                await asyncio.to_thread(save_kept_games, self._trends_path, [*other_games, game])
            except OSError as error:
                # A full or read-only disk costs the next engine the reading, not this page.
                logger.warning("could not keep the trends: %s", type(error).__name__)
            # Only now, so that a game the page no longer counts as unread has been kept.
            self._games_by_recording[game.recording_name] = game


def load_kept_games(trends_path: Path) -> list[KeptGame]:
    """Return the games kept so far.

    Args:
        trends_path: Where they are kept.

    Returns:
        The games; none when the file is missing or cannot be opened. A line that cannot be read,
        one that is not UTF-8 or of another version among them, is left out.
    """
    try:
        lines = trends_path.read_bytes().splitlines()
    except FileNotFoundError:
        return []
    except OSError as error:
        logger.warning("could not read %s: %s", trends_path.name, type(error).__name__)
        return []
    games: list[KeptGame] = []
    for line in lines:
        try:
            games.append(KeptGame.model_validate_json(line))
        except ValidationError:
            logger.warning("left out a line of %s that could not be read", trends_path.name)
    return games


def save_kept_games(trends_path: Path, games: Sequence[KeptGame]) -> None:
    """Keep the games, a line each; the file is written whole.

    A recording that could not be read is not kept: it may be whole the next time, as one the
    engine was still closing is.

    Args:
        trends_path: Where they are kept.
        games: The games.
    """
    write_whole(
        trends_path,
        "".join(game.model_dump_json() + "\n" for game in games if game.left_out != "unreadable"),
    )


def read_kept_game(recording_path: Path) -> KeptGame:
    """Read one finished recording for its game's numbers.

    Args:
        recording_path: The recording.

    Returns:
        The game's numbers, or why it is left out.
    """
    try:
        return _kept_game_of(recording_path)
    except (RecordingFormatError, ValueError, OSError, EOFError) as error:
        # One bad file must not keep the others from the page; it is counted there.
        logger.warning("could not read %s: %s", recording_path.name, type(error).__name__)
        return _left_out(recording_path, "unreadable")


def trends_of(
    kept_games: Sequence[KeptGame], *, unread_recording_names: Sequence[str], is_waiting: bool
) -> GameTrends:
    """Return the trends over the games kept.

    Args:
        kept_games: What each recording says.
        unread_recording_names: The finished recordings still to be read, newest first.
        is_waiting: Whether those wait for the game on now to end.

    Returns:
        The trends.
    """
    named_games = sorted(
        _each_game_once(
            [(game.recording_name, game.played) for game in kept_games if game.played is not None]
        ),
        key=lambda named_game: named_game[1].started_at,
        reverse=True,
    )
    newest_first = [game for _, game in named_games]
    left_out_counts = Counter(game.left_out for game in kept_games)
    return GameTrends(
        games=[
            TrendRow(
                recording_name=recording_name,
                started_at=game.started_at,
                champion=game.champion,
                mode=game.mode,
                has_won=game.has_won,
                duration_seconds=game.duration_seconds,
                deaths_per_minute=_deaths_per_minute(game),
                outnumbered_deaths=game.outnumbered_deaths,
                overstays=game.overstays,
                damage_share=game.damage_share,
                kill_participation=game.kill_participation,
            )
            for recording_name, game in named_games
        ],
        all_games=_group_of(ALL_GAMES_NAME, newest_first),
        last_games=(
            _group_of(LAST_GAMES_NAME, newest_first[:LAST_GAMES_COUNT])
            if len(newest_first) > LAST_GAMES_COUNT
            else None
        ),
        by_champion=_groups_by(newest_first, lambda game: game.champion),
        by_mode=_groups_by(newest_first, lambda game: game.mode),
        left_out=[
            LeftOutCount(reason=reason, count=left_out_counts[reason])
            for reason in LEFT_OUT_REASONS
            if left_out_counts[reason]
        ],
        unread_count=len(unread_recording_names),
        is_waiting=is_waiting,
        newest_unread_recording_name=next(iter(unread_recording_names), None),
    )


def _kept_game_of(recording_path: Path) -> KeptGame:
    """Read one recording that is expected to be whole.

    Args:
        recording_path: The recording.

    Returns:
        The game's numbers, or why it is left out.
    """
    finished_game = read_finished_game(recording_path)
    if not counts_toward_thresholds(finished_game.game):
        return _left_out(recording_path, "not_a_full_game")
    # The roast reads the same stats for its quick case: the player here and every exhibit wanted.
    roast = quick_game_roast(finished_game.game.client_resources.get(END_OF_GAME_STATS_PATH))
    if roast is None:
        return _left_out(recording_path, "no_final_numbers")
    checkup = examine_recording(recording_path)
    if checkup.damage_signs:
        return _left_out(recording_path, "damaged")
    own_id = roast.defendant_participant_id
    own_player = next(player for player in roast.game.players if player.participant_id == own_id)
    values = {key: exhibit.value for key, exhibit in roast.game.ledger.exhibits.items()}
    deaths = values.get(f"deaths/p{own_id}")
    duration_seconds = values.get("game_length")
    damage_share = values.get(f"damage_share/p{own_id}")
    kill_participation = values.get(f"kill_participation/p{own_id}")
    is_result_known = any(player.won for player in roast.game.players)
    if (
        not is_result_known
        or not isinstance(deaths, int)
        or not isinstance(duration_seconds, int)
        or duration_seconds <= 0
    ):
        return _left_out(recording_path, "no_final_numbers")
    followed_game = read_followed_game(recording_path)
    return KeptGame(
        recording_name=recording_path.name,
        left_out=None,
        facts_version=KEPT_FACTS_VERSION,
        played=PlayedGame(
            game_id=None if checkup.is_copy else roast.game.ledger.game_id or None,
            started_at=finished_game.started_at,
            champion=own_player.champion,
            mode=checkup.queue_description or checkup.game_mode or UNKNOWN_MODE,
            has_won=own_player.won,
            duration_seconds=duration_seconds,
            deaths=deaths,
            outnumbered_deaths=(
                None
                if followed_game.your_deaths is None
                else sum(1 for death in followed_game.your_deaths if death.is_outnumbered)
            ),
            overstays=(
                None
                if followed_game.big_leads is None
                else sum(1 for lead in followed_game.big_leads if lead.overstay is not None)
            ),
            damage_share=damage_share if isinstance(damage_share, float) else None,
            kill_participation=(
                kill_participation if isinstance(kill_participation, float) else None
            ),
        ),
    )


def _left_out(recording_path: Path, reason: LeftOutReason) -> KeptGame:
    """Return a recording that is not one of the trends' games.

    Args:
        recording_path: The recording.
        reason: Why.

    Returns:
        What is kept of it.
    """
    return KeptGame(recording_name=recording_path.name, left_out=reason, played=None)


def _with_what_was_kept(read_game: KeptGame, kept_game: KeptGame | None) -> KeptGame:
    """Return what to keep of a recording just read, when an older build had kept its game.

    Args:
        read_game: What the recording says now.
        kept_game: What was kept of it; None for a recording read the first time.

    Returns:
        What it says now; what was kept, and not asked for again, when it can be read no more.
    """
    if kept_game is None or kept_game.played is None or read_game.left_out != "unreadable":
        return read_game
    return kept_game.model_copy(update={"facts_version": KEPT_FACTS_VERSION})


def _each_game_once(named_games: Sequence[tuple[str, PlayedGame]]) -> list[tuple[str, PlayedGame]]:
    """Return the games, one that two recordings hold only once.

    Two engines running at the same time each record the game.

    Args:
        named_games: The games, each with its recording's name.

    Returns:
        Each game with an id once, and every game without one.
    """
    game_by_id = {
        game.game_id: (recording_name, game)
        for recording_name, game in named_games
        if game.game_id is not None
    }
    return [
        *game_by_id.values(),
        *(named_game for named_game in named_games if named_game[1].game_id is None),
    ]


def _groups_by(
    games: Sequence[PlayedGame], name_of: Callable[[PlayedGame], str]
) -> list[TrendGroup]:
    """Return the games in groups, each with its record and averages.

    Args:
        games: The games.
        name_of: The group a game belongs to.

    Returns:
        The groups, the most played first, and by name among those played as often.
    """
    names = {name_of(game) for game in games}
    groups = [_group_of(name, [game for game in games if name_of(game) == name]) for name in names]
    return sorted(groups, key=lambda group: (-group.game_count, group.name))


def _group_of(name: str, games: Sequence[PlayedGame]) -> TrendGroup:
    """Return some games' record, and each number's average over them.

    Args:
        name: What the group is called.
        games: Its games.

    Returns:
        The group.
    """
    win_count = sum(1 for game in games if game.has_won)
    return TrendGroup(
        name=name,
        game_count=len(games),
        win_count=win_count,
        loss_count=len(games) - win_count,
        deaths_per_minute=_average([_deaths_per_minute(game) for game in games]),
        damage_share=_average([game.damage_share for game in games]),
        kill_participation=_average([game.kill_participation for game in games]),
    )


def _deaths_per_minute(game: PlayedGame) -> float:
    """Return how often the player died, in deaths a minute."""
    return game.deaths / (game.duration_seconds / SECONDS_PER_MINUTE)


def _average(values: Sequence[float | None]) -> float | None:
    """Return the plain average of the values there are.

    Args:
        values: The values, None for a game without one.

    Returns:
        The average; None when no game has one.
    """
    known_values = [value for value in values if value is not None]
    return sum(known_values) / len(known_values) if known_values else None


if __name__ == "__main__":
    # `python -m leagueasymode.game_trends` prints the page's contract, kept in
    # overlay/web/game_trends.schema.json beside the TypeScript that mirrors it.
    sys.stdout.write(json.dumps(GameTrends.model_json_schema(), indent=2) + "\n")
