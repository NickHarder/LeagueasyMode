"""The games of a player that the app has seen in a list of theirs, kept between two starts."""

import datetime
import json
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from leagueasymode.match_history import (
    KNOWN_GAMES_NAME,
    KnownGames,
    ListedGame,
    games_on_page,
)
from match_history_client import OWN_PUUID, PlayedGame, history_page, puuid_of_player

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
