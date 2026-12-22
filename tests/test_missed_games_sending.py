"""Sending the games fetched from the match history: anonymized, once, to a folder of their own."""

import datetime
import json
import lzma
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from leagueasymode.engine_status import StatusBoard
from leagueasymode.match_history import games_on_page
from leagueasymode.missed_games import write_missed_game
from leagueasymode.recording import sender
from leagueasymode.recording.anonymize import anonymize_recording, is_anonymized_copy
from leagueasymode.recording.file_format import (
    ClientResource,
    RecordingEnded,
    RecordingLine,
    RecordingStarted,
)
from leagueasymode.recording.reader import iter_recording_lines
from leagueasymode.recording.sender import MISSED_GAMES_FOLDER, SENT_LOG_NAME, SentLog
from match_history_client import (
    CHAMPION_IDS,
    ZERO_STATS,
    PlayedGame,
    details_path_of,
    history_identities,
    timeline_path_of,
)
from test_sender import REPOSITORY, TOKEN, FakeGitHub, send_with, sending_part, write_games
from test_sending_retries import GitHubThatRefuses, HandClock, retrying

FIRST_GAME: Final = PlayedGame(
    5210000001, datetime.datetime(2026, 11, 20, 18, 0, tzinfo=datetime.UTC)
)
SECOND_GAME: Final = PlayedGame(
    5210000002, datetime.datetime(2026, 11, 21, 18, 0, tzinfo=datetime.UTC)
)
FIRST_COPY: Final = "missed-games/missed-2026-11-20T18-00-00Z-anonymized.jsonl.xz"
SECOND_COPY: Final = "missed-games/missed-2026-11-21T18-00-00Z-anonymized.jsonl.xz"


def write_fetched(recordings: Path, *played_games: PlayedGame) -> list[Path]:
    """Keep each game as the catch-up does, two days after it was played."""
    kept_paths = []
    for played in played_games:
        [listed] = games_on_page({"games": {"games": [played.listed()]}}) or []
        kept_paths.append(
            write_missed_game(
                recordings / MISSED_GAMES_FOLDER,
                listed,
                [
                    (details_path_of(played), played.details()),
                    (timeline_path_of(played), played.timeline()),
                ],
                played.created_at + datetime.timedelta(days=2),
            )
        )
    return kept_paths


async def test_fetched_games_go_after_the_recordings_to_a_folder_of_their_own_once(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    write_fetched(recordings, SECOND_GAME, FIRST_GAME)
    github = FakeGitHub()
    board = StatusBoard(home_directory=tmp_path)
    await send_with(github, recordings, TOKEN, board)
    assert list(github.puts) == ["games/game-1-anonymized.jsonl.xz", FIRST_COPY, SECOND_COPY]
    assert sending_part(board) == ("ok", f"Sent 3 games to {REPOSITORY}; 3 sent in all")
    # The recordings' log is what an older build wrote and reads: nothing of these is in it.
    sent_log = json.loads((recordings / SENT_LOG_NAME).read_text())
    assert sent_log["sent"] == ["game-1"]
    assert set(sent_log) == {"sent", "withheld", "withheld_by", "crash_reports", "reports"}
    missed_log = SentLog.model_validate_json(
        (recordings / MISSED_GAMES_FOLDER / SENT_LOG_NAME).read_text()
    )
    assert missed_log.sent == ["missed-2026-11-20T18-00-00Z", "missed-2026-11-21T18-00-00Z"]
    github.puts.clear()
    await send_with(github, recordings, TOKEN, board)
    assert github.puts == {}
    assert sending_part(board) == ("ok", f"Nothing new to send; 3 sent to {REPOSITORY} in all")


async def test_without_a_token_the_fetched_games_are_counted_among_those_not_sent(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    write_fetched(recordings, FIRST_GAME, SECOND_GAME)
    board = StatusBoard(home_directory=tmp_path)
    await send_with(FakeGitHub(), recordings, None, board)
    assert sending_part(board) == (
        "waiting",
        "No GitHub token in the Keychain: games stay on this Mac (3 not sent)",
    )


async def test_fetched_games_wait_for_a_token_and_give_way_to_a_game_as_recordings_do(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    write_fetched(recordings, FIRST_GAME, SECOND_GAME)
    tokens: list[str | None] = [None, TOKEN]
    is_game_running = False
    async with retrying(
        github := GitHubThatRefuses(HandClock(), refusal_count=0),
        recordings,
        token_source=lambda: tokens.pop(0) if len(tokens) > 1 else tokens[0],
        is_game_running=lambda: is_game_running,
    ) as retries:

        def start_a_game() -> None:
            nonlocal is_game_running
            is_game_running = True

        github.on_asked = start_a_game
        await retries.round_from_elsewhere()
        assert github.taken == {}
        # The token is there half an hour later; a game starts as the first of the two arrives.
        await retries.clock.pass_minutes(31)
        assert set(github.taken) == {FIRST_COPY}
        assert "1 still to go" in sending_part(retries.board)[1]
        github.on_asked = lambda: None
        is_game_running = False
        await retries.clock.pass_minutes(1)
        assert set(github.taken) == {FIRST_COPY, SECOND_COPY}


async def test_a_refusal_leaves_the_fetched_games_for_the_next_round(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_fetched(recordings, FIRST_GAME, SECOND_GAME)
    board = StatusBoard(home_directory=tmp_path)
    await send_with(FakeGitHub(refused=True), recordings, TOKEN, board)
    assert sending_part(board)[0] == "problem"
    github = FakeGitHub(already_there=frozenset({FIRST_COPY}))
    await send_with(github, recordings, TOKEN, board)
    assert set(github.puts) == {SECOND_COPY}
    assert sending_part(board) == ("ok", f"Sent 2 games to {REPOSITORY}; 2 sent in all")


async def test_a_fetched_game_that_cannot_be_read_is_withheld_until_another_build_tries(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    [damaged, _] = write_fetched(recordings, FIRST_GAME, SECOND_GAME)
    whole_bytes = damaged.read_bytes()
    damaged.write_bytes(whole_bytes[:-40])
    github = FakeGitHub()
    board = StatusBoard(home_directory=tmp_path)
    await send_with(github, recordings, TOKEN, board)
    assert set(github.puts) == {SECOND_COPY}
    assert sending_part(board) == (
        "problem",
        f"Sent 1 game to {REPOSITORY}; 1 sent in all; 1 withheld: could not be read",
    )
    await send_with(github, recordings, TOKEN, board)
    assert sending_part(board)[1].startswith("Nothing new to send; 1 sent")
    damaged.write_bytes(whole_bytes)
    await send_with(github, recordings, TOKEN, board, build="0.1.0 (build 2, def5678)")
    assert set(github.puts) == {FIRST_COPY, SECOND_COPY}


def lines_of(file_bytes: bytes, folder: Path) -> list[RecordingLine]:
    copy_path = folder / "copy.jsonl.xz"
    copy_path.write_bytes(file_bytes)
    return list(iter_recording_lines(copy_path))


async def test_the_copy_names_nobody_and_keeps_what_was_played(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    [kept_path] = write_fetched(recordings, FIRST_GAME)
    raw_text = lzma.decompress(kept_path.read_bytes()).decode()
    identities = [*history_identities(), str(FIRST_GAME.game_id)]
    assert all(identity in raw_text for identity in identities)
    github = FakeGitHub()
    await send_with(github, recordings, TOKEN, StatusBoard(home_directory=tmp_path))
    copy_bytes = github.puts[FIRST_COPY]
    copy_text = lzma.decompress(copy_bytes).decode()
    # All ten players' names, Riot IDs, PUUIDs and numbers, the owner's included, and the game's.
    assert not [identity for identity in identities if identity in copy_text]
    # The anonymizer's own search finds none left either, or this would raise.
    strict_copy = anonymize_recording(kept_path, tmp_path / "strict.jsonl", is_strict=True)
    assert lzma.decompress(strict_copy.read_bytes()).decode() == copy_text
    assert is_anonymized_copy(strict_copy)

    header, details, timeline, ending = lines_of(copy_bytes, tmp_path)
    assert isinstance(header, RecordingStarted)
    assert header.started_at == FIRST_GAME.created_at
    assert isinstance(ending, RecordingEnded)
    assert isinstance(details, ClientResource) and isinstance(timeline, ClientResource)
    # The game's own number is the first the anonymizer meets.
    assert details.path == "/lol-match-history/v1/games/1"
    assert timeline.path == "/lol-match-history/v1/game-timelines/1"
    assert timeline.payload == FIRST_GAME.timeline()
    payload = details.payload
    assert isinstance(payload, dict)
    # All but who played is as the client gave it: champions, items, and every true zero.
    raw_details = FIRST_GAME.details()
    for field_name in raw_details.keys() - {"gameId", "participantIdentities"}:
        assert payload[field_name] == raw_details[field_name]
    participants = objects_in(payload["participants"])
    assert [line["championId"] for line in participants] == list(CHAMPION_IDS)
    first_stats = participants[0]["stats"]
    assert isinstance(first_stats, dict)
    assert (first_stats["kills"], first_stats["item0"], first_stats["item2"]) == (0, 3157, 0)
    assert {first_stats[field_name] for field_name in ZERO_STATS} == {0}
    players = [line["player"] for line in objects_in(payload["participantIdentities"])]
    assert [player["gameName"] for player in objects_in(players)] == [
        f"Player {number}" for number in range(1, 11)
    ]
    # Account number 0 is what the client gives of everyone else: it is no one's.
    assert [player["accountId"] for player in objects_in(players)][1:] == [0] * 9


def objects_in(value: JsonValue) -> list[dict[str, JsonValue]]:
    """A JSON list's objects, held to being objects."""
    assert isinstance(value, list)
    objects = [item for item in value if isinstance(item, dict)]
    assert len(objects) == len(value)
    return objects


def test_an_older_address_of_a_players_history_loses_its_number(tmp_path: Path) -> None:
    # Empty in every recorded answer; other tools show it holding the account's number.
    played = FIRST_GAME
    details = played.details()
    identity = objects_in(details["participantIdentities"])[0]
    player = identity["player"]
    assert isinstance(player, dict)
    player["matchHistoryUri"] = f"/v1/stats/player_history/NA1/{player['accountId']}"
    [listed] = games_on_page({"games": {"games": [played.listed()]}}) or []
    kept_path = write_missed_game(
        tmp_path, listed, [(details_path_of(played), details)], played.created_at
    )
    strict_copy = anonymize_recording(kept_path, tmp_path / "strict.jsonl", is_strict=True)
    copy_text = lzma.decompress(strict_copy.read_bytes()).decode()
    assert not [identity for identity in history_identities() if identity in copy_text]


async def test_a_long_round_gives_github_no_more_files_a_minute_than_it_takes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # GitHub's documentation: at most 80 requests a minute that create content.
    assert sender.MOST_FILES_A_MINUTE / sender.FILE_COUNT_SECONDS < 80 / 60
    monkeypatch.setattr(sender, "MOST_FILES_A_MINUTE", 3)
    monkeypatch.setattr(sender, "FILE_COUNT_SECONDS", 0.5)
    recordings = tmp_path / "recordings"
    games = [
        PlayedGame(5210000001 + days, FIRST_GAME.created_at + datetime.timedelta(days=days))
        for days in range(7)
    ]
    write_fetched(recordings, *games)
    github = FakeGitHub()
    await send_with(github, recordings, TOKEN, StatusBoard(home_directory=tmp_path))
    assert len(github.puts) == 7
    arrived_at_seconds = github.put_at_seconds
    # Three at once, and from then on never four within the time.
    assert arrived_at_seconds[2] - arrived_at_seconds[0] < 0.45
    assert all(
        later - earlier > 0.45
        for earlier, later in zip(arrived_at_seconds, arrived_at_seconds[3:], strict=False)
    )
