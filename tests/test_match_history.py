"""The games of a player that the app has seen in a list of theirs, kept between two starts."""

import datetime
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from game_payloads import all_game_data
from leagueasymode.league_client import GAMEFLOW_SESSION_PATH
from leagueasymode.match_history import (
    KNOWN_GAMES_NAME,
    KnownGames,
    ListedGame,
    games_on_page,
)
from leagueasymode.player_intel import MATCH_HISTORY_PATH_TEMPLATE
from leagueasymode.recording.writer import RecordingWriter
from match_history_client import OWN_PUUID, PlayedGame, history_page, page_path, puuid_of_player

EVENING: Final = datetime.datetime(2026, 11, 1, 18, 0, tzinfo=datetime.UTC)
FIRST: Final = PlayedGame(5210000001, EVENING)
SECOND: Final = PlayedGame(5210000002, EVENING + datetime.timedelta(days=1), 1300)
OTHER_PUUID: Final = puuid_of_player(2)


def as_listed(*games: PlayedGame) -> list[ListedGame]:
    """The games as an answer of the client lists them."""
    listed = games_on_page(history_page([game.listed() for game in games]))
    assert listed is not None
    return listed


def known_ids(file_path: Path, puuid: str = OWN_PUUID) -> list[int]:
    return sorted(game.game_id for game in KnownGames.read(file_path, puuid).games)


def test_a_listed_game_is_known_at_the_next_start_with_its_creation_and_length(
    tmp_path: Path,
) -> None:
    file_path = tmp_path / "missed-games" / KNOWN_GAMES_NAME
    assert KnownGames.read(file_path, OWN_PUUID).games == []
    KnownGames.read(file_path, OWN_PUUID).remember(as_listed(SECOND, FIRST))
    known = KnownGames.read(file_path, OWN_PUUID)
    assert sorted(known.games, key=lambda game: game.game_id) == as_listed(FIRST, SECOND)
    # What is listed later is added.
    third = PlayedGame(5210000003, EVENING + datetime.timedelta(days=2))
    known.remember(as_listed(third, SECOND))
    assert known_ids(file_path) == [FIRST.game_id, SECOND.game_id, third.game_id]


def test_each_player_has_games_of_their_own_and_the_file_names_nobody(tmp_path: Path) -> None:
    file_path = tmp_path / KNOWN_GAMES_NAME
    KnownGames.read(file_path, OWN_PUUID).remember(as_listed(FIRST))
    KnownGames.read(file_path, OTHER_PUUID).remember(as_listed(SECOND))
    assert known_ids(file_path) == [FIRST.game_id]
    assert known_ids(file_path, OTHER_PUUID) == [SECOND.game_id]
    assert OWN_PUUID not in file_path.read_text()
    assert OTHER_PUUID not in file_path.read_text()


def test_what_a_second_engine_wrote_meanwhile_is_kept(tmp_path: Path) -> None:
    file_path = tmp_path / KNOWN_GAMES_NAME
    one_engine, another_engine = (KnownGames.read(file_path, OWN_PUUID) for _ in range(2))
    another_engine.remember(as_listed(FIRST))
    one_engine.remember(as_listed(SECOND))
    assert known_ids(file_path) == [FIRST.game_id, SECOND.game_id]


def test_what_is_known_already_is_not_written_again(tmp_path: Path) -> None:
    file_path = tmp_path / KNOWN_GAMES_NAME
    KnownGames.read(file_path, OWN_PUUID).remember([])
    assert not file_path.exists()
    KnownGames.read(file_path, OWN_PUUID).remember(as_listed(FIRST))
    file_path.chmod(0o400)
    written_at = file_path.stat().st_mtime_ns
    KnownGames.read(file_path, OWN_PUUID).remember(as_listed(FIRST))
    assert file_path.stat().st_mtime_ns == written_at


def test_what_a_newer_build_adds_is_kept(tmp_path: Path) -> None:
    file_path = tmp_path / KNOWN_GAMES_NAME
    KnownGames.read(file_path, OWN_PUUID).remember(as_listed(FIRST))
    contents = json.loads(file_path.read_text())
    [player_key] = contents["players"]
    contents["a_later_field"] = {"kept": True}
    contents["players"][player_key]["another"] = [1, 2]
    file_path.write_text(json.dumps(contents))
    KnownGames.read(file_path, OWN_PUUID).remember(as_listed(SECOND))
    assert known_ids(file_path) == [FIRST.game_id, SECOND.game_id]
    kept = json.loads(file_path.read_text())
    assert kept["a_later_field"] == {"kept": True}
    assert kept["players"][player_key]["another"] == [1, 2]


def test_what_a_newer_build_adds_to_a_game_or_a_recording_read_is_kept(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    file_path = tmp_path / KNOWN_GAMES_NAME
    recorded_path = recording_of(recordings, FIRST, {OWN_PUUID: [FIRST]}).close()
    read_anew(file_path, recordings)
    contents = json.loads(file_path.read_text())
    [player] = contents["players"].values()
    player["games"][0]["queueId"] = 420
    game_worded_anew: JsonValue = {"id": "NA1_5210000009", "createdAt": "2026-11-05T18:00:00Z"}
    player["games"].append(game_worded_anew)
    player["recordings_read"][recorded_path.name]["had_list"] = True
    file_path.write_text(json.dumps(contents))
    # One more game, and the first is listed again: with another length, now that it is over.
    longer_first = PlayedGame(FIRST.game_id, FIRST.created_at, 2222)
    KnownGames.read(file_path, OWN_PUUID).remember(as_listed(SECOND, longer_first))
    [kept] = json.loads(file_path.read_text())["players"].values()
    [first_entry] = [game for game in kept["games"] if game.get("gameId") == FIRST.game_id]
    assert (first_entry["queueId"], first_entry["gameDuration"]) == (420, 2222)
    assert game_worded_anew in kept["games"]
    assert len(kept["games"]) == 3
    assert kept["recordings_read"][recorded_path.name]["had_list"] is True
    # It was read by that build, so it need not be by this one,
    assert read_anew(file_path, recordings) == []
    # until it changes: what was said of it as it was goes then.
    recorded_path.touch()
    assert read_anew(file_path, recordings) == [recorded_path.name]
    [kept_then] = json.loads(file_path.read_text())["players"].values()
    assert "had_list" not in kept_then["recordings_read"][recorded_path.name]


@pytest.mark.parametrize("odd_player", [None, 7, {"games": {"5210000001": 1800}}])
def test_a_player_whose_entry_cannot_be_read_hides_no_other(
    tmp_path: Path, odd_player: JsonValue
) -> None:
    file_path = tmp_path / KNOWN_GAMES_NAME
    KnownGames.read(file_path, OTHER_PUUID).remember(as_listed(SECOND))
    contents = json.loads(file_path.read_text())
    [others_key] = contents["players"]
    contents["players"][others_key] = odd_player
    file_path.write_text(json.dumps(contents))
    KnownGames.read(file_path, OWN_PUUID).remember(as_listed(FIRST))
    # The odd one stays as it is, whoever's games are written down.
    assert known_ids(file_path) == [FIRST.game_id]
    assert json.loads(file_path.read_text())["players"][others_key] == odd_player
    assert known_ids(file_path, OTHER_PUUID) == []
    # Its own player's games are written in its place.
    KnownGames.read(file_path, OTHER_PUUID).remember(as_listed(SECOND))
    assert known_ids(file_path, OTHER_PUUID) == [SECOND.game_id]
    assert known_ids(file_path) == [FIRST.game_id]


def test_a_recording_read_that_is_not_worded_so_is_read_again_and_hides_no_game(
    tmp_path: Path,
) -> None:
    recordings = tmp_path / "recordings"
    file_path = tmp_path / KNOWN_GAMES_NAME
    first_path = recording_of(recordings, FIRST, {OWN_PUUID: [FIRST]}).close()
    recording_of(recordings, SECOND, {OWN_PUUID: [SECOND]}).close()
    read_anew(file_path, recordings)
    contents = json.loads(file_path.read_text())
    [player] = contents["players"].values()
    player["recordings_read"][first_path.name] = "yes"
    file_path.write_text(json.dumps(contents))
    assert known_ids(file_path) == [FIRST.game_id, SECOND.game_id]
    assert read_anew(file_path, recordings) == [first_path.name]
    assert read_anew(file_path, recordings) == []


@pytest.mark.parametrize("contents", ["", "not JSON", "[]", '{"players": 3}'])
def test_a_file_that_cannot_be_read_holds_no_game_and_is_written_anew(
    tmp_path: Path, contents: str
) -> None:
    file_path = tmp_path / KNOWN_GAMES_NAME
    file_path.write_text(contents)
    KnownGames.read(file_path, OWN_PUUID).remember(as_listed(FIRST))
    assert known_ids(file_path) == [FIRST.game_id]


def test_a_game_in_the_file_that_is_not_worded_as_one_hides_no_other(tmp_path: Path) -> None:
    file_path = tmp_path / KNOWN_GAMES_NAME
    KnownGames.read(file_path, OWN_PUUID).remember(as_listed(FIRST))
    contents = json.loads(file_path.read_text())
    [player] = contents["players"].values()
    odd_games: list[JsonValue] = [{"gameId": "seven"}, "a game", None]
    player["games"].extend(odd_games)
    file_path.write_text(json.dumps(contents))
    assert known_ids(file_path) == [FIRST.game_id]


def recording_of(
    directory: Path,
    game: PlayedGame,
    lists_by_puuid: Mapping[str, Sequence[PlayedGame]],
    *,
    names_its_game: bool = True,
) -> RecordingWriter:
    """A game's recording, still open, with the match histories looked up when it started."""
    directory.mkdir(parents=True, exist_ok=True)
    started_at = game.created_at + datetime.timedelta(seconds=21)
    writer = RecordingWriter(directory / f"game-{started_at:%Y-%m-%dT%H-%M-%SZ}.jsonl")
    writer.write_started(started_at=started_at, recorder_version="test", poll_interval_seconds=1.0)
    writer.write_snapshot(received_at_seconds=0.0, payload=all_game_data(10.0))
    if names_its_game:
        session: JsonValue = {"gameData": {"gameId": game.game_id}}
        writer.write_client_resource(0.1, GAMEFLOW_SESSION_PATH, session)
    for puuid, games in lists_by_puuid.items():
        writer.write_snapshot(received_at_seconds=1.0, payload=all_game_data(11.0))
        listed: list[JsonValue] = [listed_game.listed() for listed_game in games]
        # By the path the recorder asks for it, which must stay one that a list is looked for by.
        list_path = MATCH_HISTORY_PATH_TEMPLATE.format(puuid=puuid)
        writer.write_client_resource(1.5, list_path, history_page(listed))
    writer.write_snapshot(received_at_seconds=2.0, payload=all_game_data(12.0))
    return writer


def games_from(first_id: int, count: int) -> list[PlayedGame]:
    """That many games, an hour apart, the first created with the others' first."""
    return [
        PlayedGame(first_id + number, EVENING + datetime.timedelta(hours=number))
        for number in range(count)
    ]


def read_anew(file_path: Path, recordings: Path, puuid: str = OWN_PUUID) -> list[str]:
    """Read what a start of the app would, and return which recordings that were."""
    known = KnownGames.read(file_path, puuid)
    unread = known.recordings_to_read(list(recordings.iterdir()))
    for recording_path in unread:
        known.read_recording(recording_path)
    known.save()
    return [recording_path.name for recording_path in unread]


def test_a_recordings_list_of_the_player_is_known_and_no_other_players(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    file_path = tmp_path / KNOWN_GAMES_NAME
    own_games, other_games = games_from(100, 3), games_from(200, 3)
    lists = {OTHER_PUUID: other_games, OWN_PUUID: own_games, puuid_of_player(3): other_games}
    recording_of(recordings, PlayedGame(300, EVENING), lists).close()
    # One a crash left open, its last line cut off; and one with no list of the player's.
    later = PlayedGame(301, EVENING + datetime.timedelta(days=1))
    open_writer = recording_of(recordings, later, {OWN_PUUID: games_from(110, 2)})
    open_writer.abandon()
    with open_writer.plain_path.open("ab") as plain_file:
        plain_file.write(b'{"kind":"client_resource","received_at_seconds":3.0,"pa')
    last = PlayedGame(302, EVENING + datetime.timedelta(days=2))
    recording_of(recordings, last, {OTHER_PUUID: other_games}).close()
    assert len(read_anew(file_path, recordings)) == 3
    assert known_ids(file_path) == [100, 101, 102, 110, 111]
    assert known_ids(file_path, OTHER_PUUID) == []
    kept_text = file_path.read_text()
    assert '"gameId": 100,' in kept_text
    assert not [game for game in other_games if f'"gameId": {game.game_id},' in kept_text]


def test_only_the_path_a_list_was_asked_for_by_says_whose_it_is(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    [others_game] = games_from(200, 1)
    writer = recording_of(recordings, FIRST, {})
    # Another player's list, whose game has the address of the player's here in its text.
    own_address = page_path(0).partition("?")[0]
    mentioning: JsonValue = {**others_game.listed(), "matchHistoryUri": own_address}
    writer.write_client_resource(1.5, page_path(0, player=OTHER_PUUID), history_page([mentioning]))
    writer.write_client_resource(1.6, page_path(0), history_page([SECOND.listed()]))
    writer.close()
    file_path = tmp_path / KNOWN_GAMES_NAME
    read_anew(file_path, recordings)
    assert known_ids(file_path) == [SECOND.game_id]


def test_a_recording_is_read_once_and_again_only_when_it_changed(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    file_path = tmp_path / KNOWN_GAMES_NAME
    first, second, third = (
        PlayedGame(300 + day, EVENING + datetime.timedelta(days=day)) for day in range(3)
    )
    closed_path = recording_of(recordings, first, {OWN_PUUID: games_from(100, 1)}).close()
    open_writer = recording_of(recordings, second, {OWN_PUUID: games_from(110, 1)})
    assert sorted(read_anew(file_path, recordings)) == [
        closed_path.name,
        open_writer.plain_path.name,
    ]
    assert read_anew(file_path, recordings) == []
    # The open one goes on, and is closed under another name; a third is made.
    open_writer.write_snapshot(received_at_seconds=3.0, payload=all_game_data(13.0))
    assert read_anew(file_path, recordings) == [open_writer.plain_path.name]
    closed_later_path = open_writer.close()
    third_path = recording_of(recordings, third, {OWN_PUUID: games_from(120, 1)}).close()
    assert sorted(read_anew(file_path, recordings)) == [closed_later_path.name, third_path.name]
    # Another player's lists are looked for in all of them.
    assert len(read_anew(file_path, recordings, OTHER_PUUID)) == 3
    assert read_anew(file_path, recordings) == []
    # What a recording named is known without it, and its name is not kept.
    closed_path.unlink()
    assert read_anew(file_path, recordings) == []
    own_part, _other_part = json.loads(file_path.read_text())["players"].values()
    assert closed_path.name not in own_part["recordings_read"]
    assert known_ids(file_path) == [100, 110, 120]


def test_a_recording_that_cannot_be_read_stops_no_other(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    file_path = tmp_path / KNOWN_GAMES_NAME
    good_path = recording_of(recordings, FIRST, {OWN_PUUID: games_from(100, 1)}).close()
    (recordings / "game-2026-11-06T18-00-21Z.jsonl.xz").write_bytes(b"")
    (recordings / "game-2026-11-07T18-00-21Z.jsonl.xz").write_bytes(b"not xz")
    cut_short_path = recordings / "game-2026-11-08T18-00-21Z.jsonl.xz"
    cut_short_path.write_bytes(good_path.read_bytes()[:200])
    (recordings / "game-2026-11-09T18-00-21Z.jsonl").mkdir()
    assert len(read_anew(file_path, recordings)) == 5
    assert known_ids(file_path) == [100]
    # A damaged file stays so and is let be. What the system would not open is tried again.
    assert read_anew(file_path, recordings) == ["game-2026-11-09T18-00-21Z.jsonl"]


def test_a_recording_gone_before_it_is_read_is_passed_over(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    known = KnownGames.read(tmp_path / KNOWN_GAMES_NAME, OWN_PUUID)
    closed_path = recording_of(recordings, FIRST, {OWN_PUUID: games_from(100, 1)}).close()
    [unread_path] = known.recordings_to_read([closed_path])
    closed_path.unlink()
    known.read_recording(unread_path)
    assert known.recordings_to_read([closed_path]) == []
    assert known.games == []
