import cProfile
import datetime
import itertools
import lzma
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from game_payloads import (
    DEFAULT_PLAYERS,
    GAME_ID,
    PastGame,
    all_game_data,
    champion_kill_event,
    dragon_kill_event,
    game_start_event,
    gameflow_session,
    match_history,
    puuid_of,
    ranked_stats,
)
from leagueasymode.recording.anonymize import (
    NUMBER_LEAK,
    AlreadyAnonymizedError,
    CopyOverSourceError,
    CopyStoppedError,
    IdentityLeakError,
    IdentityMap,
    anonymize_recording,
    is_anonymized_copy,
)
from leagueasymode.recording.file_format import ClientResource, RecordingFormatError
from leagueasymode.recording.reader import iter_game_frames, iter_recording_lines
from leagueasymode.recording.writer import RecordingWriter, compress_recording
from synthetic_recordings import (
    CHAMPION_FILE_PATH,
    CHAMPION_SUMMARY_PATH,
    END_OF_GAME_PATH,
    ITEMS_PATH,
    SERVER_ADDRESS,
    SERVER_PORT,
    SPECTATOR_KEY,
    SYNTHETIC_PLAYERS,
    integer_zero_pointers,
    leaves_of,
    live_snapshot,
    recording_payloads,
    synthetic_jwt,
    values_under,
    write_raw_recording,
)
from synthetic_recordings import GAME_ID as RAW_GAME_ID

STARTED_AT: Final = datetime.datetime(2026, 10, 8, 14, 0, tzinfo=datetime.UTC)
TIMELINE_PATH: Final = f"/lol-match-history/v1/game-timelines/{GAME_ID}"
FIXTURES_DIRECTORY: Final = Path(__file__).parent / "fixtures" / "recorded-games"


def write_source_recording(directory: Path, extra_payload: JsonValue = None) -> Path:
    events: list[dict[str, JsonValue]] = [
        game_start_event(),
        champion_kill_event(1, 200.0, "Gank Plz", "Garen Main", ["Top Dog"]),
        dragon_kill_event(2, 320.0, "Jungle Diff"),
        {
            "EventID": 3,
            "EventName": "TurretKilled",
            "EventTime": 600.0,
            "TurretKilled": "Turret_TChaos_L2_P3_1_0",
            "KillerName": "Turret_TOrder_L2_P3_1_0",
            "Assisters": [],
        },
    ]
    writer = RecordingWriter(directory / "game.jsonl", keyframe_interval_seconds=60.0)
    writer.write_started(started_at=STARTED_AT, recorder_version="test", poll_interval_seconds=0.5)
    writer.write_client_resource(
        received_at_seconds=0.0, path="/lol-gameflow/v1/session", payload=gameflow_session()
    )
    writer.write_snapshot(received_at_seconds=0.5, payload=all_game_data(10.0, events[:1]))
    writer.write_snapshot(received_at_seconds=1.0, payload=all_game_data(610.0, events))
    if extra_payload is not None:
        writer.write_client_resource(
            received_at_seconds=1.2, path="/lol-chat/v1/whatever", payload=extra_payload
        )
    writer.write_client_resource(
        received_at_seconds=1.5, path=TIMELINE_PATH, payload={"gameId": GAME_ID, "frames": []}
    )
    writer.write_ended(received_at_seconds=2.0, reason="game ended")
    return writer.close()


def recording_text(recording_path: Path) -> str:
    with lzma.open(recording_path, "rt", encoding="utf-8") as recording_file:
        return recording_file.read()


def identity_strings() -> list[str]:
    riot_ids = [seed.riot_id for seed in DEFAULT_PLAYERS]
    # "Ahri" is also a champion's name, which stays.
    game_names = [
        seed.riot_id_game_name for seed in DEFAULT_PLAYERS if seed.riot_id_game_name != "Ahri"
    ]
    puuids = [
        f"puuid-{seed.riot_id_game_name.lower().replace(' ', '-')}-0000" for seed in DEFAULT_PLAYERS
    ]
    return [*riot_ids, *game_names, *puuids, str(GAME_ID), "41000000", "42000004"]


def test_no_name_id_or_game_id_survives(tmp_path: Path) -> None:
    source_path = write_source_recording(tmp_path)
    anonymized_path = anonymize_recording(source_path, tmp_path / "anonymized.jsonl")
    anonymized_text = recording_text(anonymized_path)
    for identity in identity_strings():
        assert identity not in anonymized_text, identity


def test_each_player_keeps_one_pseudonym_everywhere(tmp_path: Path) -> None:
    source_path = write_source_recording(tmp_path)
    anonymized_path = anonymize_recording(source_path, tmp_path / "anonymized.jsonl")
    last_frame = list(iter_game_frames(anonymized_path))[-1].payload
    assert isinstance(last_frame, dict)
    active_player = last_frame["activePlayer"]
    all_players = last_frame["allPlayers"]
    events = last_frame["events"]
    assert (
        isinstance(active_player, dict)
        and isinstance(all_players, list)
        and isinstance(events, dict)
    )
    first_player = all_players[0]
    assert isinstance(first_player, dict)
    assert first_player["riotId"] == "Player 1#ANON"
    assert first_player["riotIdGameName"] == "Player 1"
    assert first_player["riotIdTagLine"] == "ANON"
    assert active_player["riotId"] == "Player 3#ANON"
    event_list = events["Events"]
    assert isinstance(event_list, list)
    champion_kill = event_list[1]
    assert isinstance(champion_kill, dict)
    assert champion_kill["KillerName"] == "Player 7"
    assert champion_kill["VictimName"] == "Player 1"
    assert champion_kill["Assisters"] == ["Player 6"]


def test_game_content_is_left_as_it_was(tmp_path: Path) -> None:
    source_path = write_source_recording(tmp_path)
    anonymized_path = anonymize_recording(source_path, tmp_path / "anonymized.jsonl")
    last_frame = list(iter_game_frames(anonymized_path))[-1].payload
    assert isinstance(last_frame, dict)
    all_players = last_frame["allPlayers"]
    events = last_frame["events"]
    assert isinstance(all_players, list) and isinstance(events, dict)
    # A player called Ahri plays Ahri: the champion keeps its name.
    assert [player["championName"] for player in all_players if isinstance(player, dict)][
        2
    ] == "Ahri"
    event_list = events["Events"]
    assert isinstance(event_list, list)
    turret_kill = event_list[3]
    assert isinstance(turret_kill, dict)
    assert turret_kill["KillerName"] == "Turret_TOrder_L2_P3_1_0"
    assert last_frame["gameData"] == {
        "gameMode": "CLASSIC",
        "gameTime": 610.0,
        "mapName": "Map11",
        "mapNumber": 11,
        "mapTerrain": "Default",
    }


def test_the_frames_and_their_times_are_kept(tmp_path: Path) -> None:
    source_path = write_source_recording(tmp_path)
    anonymized_path = anonymize_recording(source_path, tmp_path / "anonymized.jsonl")
    assert [frame.received_at_seconds for frame in iter_game_frames(anonymized_path)] == [0.5, 1.0]


def test_the_client_paths_lose_the_game_id(tmp_path: Path) -> None:
    source_path = write_source_recording(tmp_path)
    anonymized_path = anonymize_recording(source_path, tmp_path / "anonymized.jsonl")
    resource_paths = [
        line.path
        for line in iter_recording_lines(anonymized_path)
        if isinstance(line, ClientResource)
    ]
    assert resource_paths == ["/lol-gameflow/v1/session", "/lol-match-history/v1/game-timelines/1"]


def test_a_name_left_in_free_text_stops_the_copy(tmp_path: Path) -> None:
    source_path = write_source_recording(
        tmp_path, extra_payload={"body": "gg Shadow Step, well played"}
    )
    with pytest.raises(IdentityLeakError, match="body"):
        anonymize_recording(source_path, tmp_path / "anonymized.jsonl")
    assert not (tmp_path / "anonymized.jsonl").exists()
    assert not (tmp_path / "anonymized.jsonl.xz").exists()


def test_unless_strict_a_name_left_over_is_kept_and_only_where_it_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # The owner, 2026-10-29: "i dont care about player names being anonmized tbh". A game the
    # anonymizer cannot fully clean is sent anyway; every name it knows is still replaced, and
    # the log says where a name was left, never the name.
    source_path = write_source_recording(
        tmp_path, extra_payload={"body": "gg Shadow Step, well played"}
    )
    copy_path = anonymize_recording(source_path, tmp_path / "anonymized.jsonl", is_strict=False)
    copy_text = lzma.decompress(copy_path.read_bytes()).decode()
    assert "Shadow Step" in copy_text
    assert "Gank Plz" not in copy_text
    assert "/body" in caplog.text
    assert "Shadow Step" not in caplog.text


def test_each_players_looked_up_record_is_anonymized_path_and_all(tmp_path: Path) -> None:
    zed_puuid = puuid_of(DEFAULT_PLAYERS[7])
    history_path = f"/lol-match-history/v1/products/lol/{zed_puuid}/matches?begIndex=0&endIndex=20"
    writer = RecordingWriter(tmp_path / "game.jsonl", keyframe_interval_seconds=60.0)
    writer.write_started(started_at=STARTED_AT, recorder_version="test", poll_interval_seconds=0.5)
    writer.write_client_resource(
        received_at_seconds=0.0, path="/lol-gameflow/v1/session", payload=gameflow_session()
    )
    writer.write_snapshot(received_at_seconds=0.5, payload=all_game_data(10.0))
    writer.write_client_resource(
        received_at_seconds=0.6,
        path=f"/lol-ranked/v1/ranked-stats/{zed_puuid}",
        payload=ranked_stats("GOLD", "I", 75, 20, 18),
    )
    writer.write_client_resource(
        received_at_seconds=0.7,
        path=history_path,
        payload=match_history(zed_puuid, [PastGame(238, "MIDDLE", "SOLO", is_win=True)]),
    )
    writer.write_ended(received_at_seconds=1.0, reason="game ended")
    copy_path = anonymize_recording(writer.close(), tmp_path / "copy.jsonl")
    text = recording_text(copy_path)
    assert zed_puuid not in text
    paths = [
        line.path for line in iter_recording_lines(copy_path) if isinstance(line, ClientResource)
    ]
    assert any(path.startswith("/lol-ranked/v1/ranked-stats/anonymous-puuid-") for path in paths)
    assert any("/matches?begIndex=0&endIndex=20" in path for path in paths)


def test_the_sessions_server_address_and_spectator_key_are_left_out(tmp_path: Path) -> None:
    # Audit DQ-08: the gameflow session carries the game server's address and the key to spectate
    # it, per-game values the copies kept (the anonymizer promised only names). They are blanked,
    # keeping their shape.
    session_secrets: JsonValue = {
        "gameClient": {
            "serverIp": "192.0.2.10",
            "serverPort": 5123,
            "observerServerIp": "192.0.2.20",
            "observerServerPort": 8088,
            "running": True,
        },
        "gameData": {"spectatorKey": "stand-in-spectator-key", "gameId": GAME_ID},
    }
    source_path = write_source_recording(tmp_path, extra_payload=session_secrets)
    copy_path = anonymize_recording(source_path, tmp_path / "anonymized.jsonl")
    copy_text = lzma.decompress(copy_path.read_bytes()).decode().replace(" ", "")
    for secret in ["192.0.2.10", "192.0.2.20", "5123", "8088", "stand-in-spectator-key"]:
        assert secret not in copy_text
    assert '"serverIp":""' in copy_text
    assert '"serverPort":0' in copy_text
    assert '"running":true' in copy_text


def test_every_true_zero_survives_when_an_account_number_is_zero(tmp_path: Path) -> None:
    # Review A1: match history gives every player the account number 0. Zero was given a pseudonym
    # and every integer 0 of the file became it: kills, event ids, prices, timeline timestamps.
    source_path = write_raw_recording(tmp_path, account_id=0)
    zero_pointers = integer_zero_pointers(source_path)
    assert len(zero_pointers) > 50
    copy_path = anonymize_recording(source_path, tmp_path / "copy.jsonl", is_strict=False)
    assert set(zero_pointers) <= set(integer_zero_pointers(copy_path))
    assert set(values_under(copy_path, "accountId")) == {0}


def test_a_number_that_equals_an_id_is_replaced_only_where_ids_are_written(tmp_path: Path) -> None:
    # Review A1: a Practice Tool game has summoner numbers as small as 3; a level of 3 is no id.
    small_ids: JsonValue = {"summonerId": 3, "level": 3, "kills": 3, "nested": {"gameId": 3}}
    source_path = write_raw_recording(tmp_path, extra_resources=[("/lol-test/v1/small", small_ids)])
    copy_path = anonymize_recording(source_path, tmp_path / "copy.jsonl", is_strict=False)
    copied_answer = recording_payloads(copy_path)[-1][1]
    assert isinstance(copied_answer, dict)
    assert copied_answer["level"] == 3 and copied_answer["kills"] == 3
    assert copied_answer["summonerId"] != 3
    assert copied_answer["nested"] == {"gameId": copied_answer["summonerId"]}
    assert values_under(copy_path, "level") == values_under(source_path, "level")


def test_a_champions_name_is_not_taken_for_a_players(tmp_path: Path) -> None:
    # Review A2 and A6: the game hides the other players behind their champion's name, so each
    # champion got a `Player N` pseudonym that then replaced its alias in the champion summary,
    # the default skin's name and an item's required champion.
    source_path = write_raw_recording(tmp_path)
    copy_path = anonymize_recording(source_path, tmp_path / "copy.jsonl", is_strict=False)
    game_content_keys = [
        "alias",
        "skinName",
        "rawSkinName",
        "requiredChampion",
        "championName",
        "KillerName",
        "VictimName",
        "Assisters",
        "Acer",
        "Recipient",
    ]
    for key in game_content_keys:
        assert values_under(source_path, key), key
        assert values_under(copy_path, key) == values_under(source_path, key), key
    last_snapshot = list(iter_game_frames(copy_path))[-1].payload
    assert [name for _, name in leaves_of(last_snapshot) if name == "Jarvan IV"]
    copied_names = {
        pointer.rpartition("/")[2]: name
        for pointer, name in leaves_of(last_snapshot)
        if "/activePlayer/" in pointer
    }
    assert copied_names["summonerName"] == "Jarvan IV"
    assert copied_names["riotId"] == "Player 1#ANON"


def test_the_players_names_are_still_replaced_beside_the_champions(tmp_path: Path) -> None:
    source_path = write_raw_recording(tmp_path)
    copy_path = anonymize_recording(source_path, tmp_path / "copy.jsonl", is_strict=False)
    copy_text = recording_text(copy_path)
    for player in SYNTHETIC_PLAYERS:
        assert player.puuid not in copy_text
    for game_name in ["Quiet Otter", "Maple Syrup", "Tall Glass"]:
        assert game_name not in copy_text, game_name
    # A player called like a champion another plays: replaced where a player's name is written.
    game_names = values_under(copy_path, "gameName")
    assert "Ahri" in values_under(source_path, "gameName")
    assert all(name == "" or str(name).startswith("Player ") for name in game_names)
    assert set(values_under(copy_path, "tagLine")) == {"ANON"}


def client_answer(recording_path: Path, path: str) -> JsonValue:
    """The one answer of the League client a recording holds for a path."""
    [payload] = [
        line.payload
        for line in iter_recording_lines(recording_path)
        if isinstance(line, ClientResource) and line.path == path
    ]
    return payload


@pytest.mark.parametrize("is_strict", [True, False])
def test_a_player_called_like_game_content_loses_their_name_after_the_game(
    tmp_path: Path, *, is_strict: bool
) -> None:
    # The live answers write a hidden player's champion under `summonerName`; the end-of-game
    # block writes the player's own name there. One called like a champion, or like any skin or
    # ability of a champion in the game, kept theirs, and the strict copy passed it.
    source_path = write_raw_recording(tmp_path)
    copy_path = anonymize_recording(source_path, tmp_path / "copy.jsonl", is_strict=is_strict)
    end_of_game = client_answer(copy_path, END_OF_GAME_PATH)
    assert isinstance(end_of_game, dict) and isinstance(end_of_game["teams"], list)
    copied_players = [
        player
        for team in end_of_game["teams"]
        if isinstance(team, dict) and isinstance(team["players"], list)
        for player in team["players"]
        if isinstance(player, dict)
    ]
    assert [player["championName"] for player in copied_players] == [
        player.champion_name for player in SYNTHETIC_PLAYERS
    ]
    copied_names = [player["summonerName"] for player in copied_players]
    assert copied_names == [player["riotIdGameName"] for player in copied_players]
    assert len(set(copied_names)) == len(SYNTHETIC_PLAYERS)
    assert all(str(name).startswith("Player ") for name in copied_names)
    # The game's own files, and what the live answers say of the champions, stay as they were.
    for path in (CHAMPION_FILE_PATH, CHAMPION_SUMMARY_PATH, ITEMS_PATH):
        assert client_answer(copy_path, path) == client_answer(source_path, path)
    live_names = [
        [name for pointer, name in leaves_of(frame.payload) if pointer.endswith("/summonerName")]
        for frame in iter_game_frames(copy_path)
    ]
    champion_names = [player.champion_name for player in SYNTHETIC_PLAYERS]
    assert live_names == [[champion_names[0], *champion_names]] * len(live_names)


@pytest.mark.parametrize("game_name", ["Popstar", "Popstar Ahri", "Boots", "Dragon Strike"])
def test_a_player_called_like_a_skin_or_an_item_does_not_stop_the_strict_copy(
    tmp_path: Path, game_name: str
) -> None:
    # Riot's own files and the skin's name in the live answers hold these words for everyone.
    named: JsonValue = {"gameName": game_name, "tagLine": "NA1", "summonerName": game_name}
    source_path = write_raw_recording(tmp_path, extra_resources=[("/lol-test/v1/name", named)])
    copy_path = anonymize_recording(source_path, tmp_path / "copy.jsonl")
    assert client_answer(copy_path, "/lol-test/v1/name") == {
        "gameName": "Player 6",
        "tagLine": "ANON",
        "summonerName": "Player 6",
    }
    assert values_under(copy_path, "skinName") == values_under(source_path, "skinName")


def test_a_name_like_an_abilitys_still_stops_the_strict_copy_in_free_text(tmp_path: Path) -> None:
    said: JsonValue = {"body": "gg Charm"}
    source_path = write_raw_recording(tmp_path, extra_resources=[("/lol-test/v1/chat", said)])
    with pytest.raises(IdentityLeakError, match="/body: a player's name"):
        anonymize_recording(source_path, tmp_path / "copy.jsonl")


def test_a_tag_line_is_replaced_only_where_a_tag_line_is_written(tmp_path: Path) -> None:
    # In one sent game a champion's alias equalled a player's tag line and became `ANON`.
    tagged: JsonValue = {"gameName": "Loud Heron", "tagLine": "Belveth", "puuid": "raw-puuid-x-9"}
    source_path = write_raw_recording(tmp_path, extra_resources=[("/lol-test/v1/tag", tagged)])
    copy_path = anonymize_recording(source_path, tmp_path / "copy.jsonl", is_strict=False)
    assert values_under(copy_path, "alias") == values_under(source_path, "alias")
    assert recording_payloads(copy_path)[-1][1] == {
        "gameName": "Player 6",
        "tagLine": "ANON",
        "puuid": "anonymous-puuid-6",
    }


def test_a_chat_token_is_left_out_of_the_copy(tmp_path: Path) -> None:
    # Review A3: the end-of-game block's chat token is a JWT whose payload, in base64, names the
    # real game, the region and the owner's account. The strict copy passed it unchanged.
    token = synthetic_jwt({"sub": puuid_of(DEFAULT_PLAYERS[2]), "gameId": str(GAME_ID)})
    end_of_game: JsonValue = {
        "mucJwtDto": {"jwt": token, "targetRegion": "na1"},
        "multiUserChatPassword": token,
        "somewhereNew": [f"  {token}\n"],
        "description": token,
    }
    source_path = write_source_recording(tmp_path, extra_payload=end_of_game)
    copy_path = anonymize_recording(source_path, tmp_path / "anonymized.jsonl")
    assert "eyJ" not in recording_text(copy_path)
    assert values_under(copy_path, "jwt") == [""]
    assert values_under(copy_path, "multiUserChatPassword") == [""]
    assert values_under(copy_path, "somewhereNew") == [""]


def test_a_token_inside_other_text_stops_the_strict_copy(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    token = synthetic_jwt({"sub": "someone"})
    source_path = write_source_recording(tmp_path, extra_payload={"note": f"Bearer {token}"})
    with pytest.raises(IdentityLeakError, match="/note: a JWT"):
        anonymize_recording(source_path, tmp_path / "anonymized.jsonl")
    assert not (tmp_path / "anonymized.jsonl.xz").exists()
    anonymize_recording(source_path, tmp_path / "anonymized.jsonl", is_strict=False)
    assert "/note" in caplog.text
    assert token not in caplog.text


def test_a_strict_copy_of_a_realistic_raw_game_succeeds(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Review A-new1: blanking the session's ports wrote a 0 that, 0 being taken for an id, the
    # leak check then reported; so no strict copy of any real game could be made, and every sent
    # game logged a false "a name was left".
    source_path = write_raw_recording(tmp_path, account_id=0)
    copy_path = anonymize_recording(source_path, tmp_path / "strict.jsonl")
    copy_text = recording_text(copy_path)
    secrets = [
        str(RAW_GAME_ID),
        SERVER_ADDRESS,
        str(SERVER_PORT),
        SPECTATOR_KEY,
        "eyJ",
        "raw-puuid",
    ]
    for secret in [*secrets, "Quiet Otter", "Maple Syrup", "Tall Glass"]:
        assert secret not in copy_text, secret
    assert set(values_under(copy_path, "serverPort")) == {0}
    assert values_under(copy_path, "reportGameId") == values_under(copy_path, "gameId")[:1]
    lenient_path = anonymize_recording(source_path, tmp_path / "lenient.jsonl", is_strict=False)
    assert recording_text(lenient_path) == copy_text
    assert "left in the copy" not in caplog.text


def test_a_leftover_identity_stops_the_strict_copy_without_being_printed(tmp_path: Path) -> None:
    # Review A5: the error named each identity it found, so on a raw recording it printed the
    # real name and number to the terminal. It names the place and the kind of value.
    leftovers: JsonValue = {
        "body": "gg Quiet Otter",
        "spectatedGame": RAW_GAME_ID,
        "Maple Syrup said": "hello",
    }
    source_path = write_raw_recording(tmp_path, extra_resources=[("/lol-test/v1/chat", leftovers)])
    with pytest.raises(IdentityLeakError) as raised:
        anonymize_recording(source_path, tmp_path / "copy.jsonl")
    message = str(raised.value)
    assert "/lol-test/v1/chat" in message
    assert "/body: a player's name" in message
    assert "/spectatedGame: an account, summoner or game number" in message
    assert "(a place whose own name holds it): a player's name" in message
    for identity in ["Quiet Otter", "Maple Syrup", str(RAW_GAME_ID)]:
        assert identity not in message, identity
    assert not (tmp_path / "copy.jsonl").exists()
    assert not (tmp_path / "copy.jsonl.xz").exists()


@pytest.mark.parametrize(
    ("answer", "place"),
    [
        ({"game": {"id": RAW_GAME_ID}}, "/game/id: an account, summoner or game number"),
        ({"game": {"id": str(RAW_GAME_ID)}}, "/game/id: an account, summoner or game number"),
        ({"id": SYNTHETIC_PLAYERS[1].puuid}, "/id: a PUUID"),
        (
            {"description": [{"playedIn": RAW_GAME_ID}]},
            "/description/0/playedIn: an account, summoner or game number",
        ),
    ],
    ids=["number", "digits", "puuid", "nested"],
)
def test_an_id_under_a_key_of_the_games_own_words_stops_the_strict_copy(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, answer: JsonValue, place: str
) -> None:
    # `id`, `name` and `description` are Riot's own words for a champion or an item, and were
    # searched for a token alone: a game's number under one was written to a public copy.
    source_path = write_raw_recording(tmp_path, extra_resources=[("/lol-test/v1/new", answer)])
    with pytest.raises(IdentityLeakError, match=place):
        anonymize_recording(source_path, tmp_path / "copy.jsonl")
    assert not (tmp_path / "copy.jsonl.xz").exists()
    # A copy that is sent keeps it, as under any key not known yet, and the log says where.
    anonymize_recording(source_path, tmp_path / "copy.jsonl", is_strict=False)
    [record] = caplog.records
    pointer = place.partition(":")[0]
    assert record.getMessage().startswith(f"a name was left in the copy at {pointer}")


@pytest.mark.parametrize("is_strict", [True, False])
def test_an_anonymized_copy_is_not_anonymized_again(tmp_path: Path, *, is_strict: bool) -> None:
    # Review A-new3: a copy's ids are the small numbers 1..N and its names `Player N`. Taken for
    # a raw recording they were collected as identities and numbered afresh, and the strict run
    # reported the pseudonyms as leaks.
    source_path = write_raw_recording(tmp_path)
    assert not is_anonymized_copy(source_path)
    copy_path = anonymize_recording(source_path, tmp_path / "copy.jsonl")
    assert is_anonymized_copy(copy_path)
    with pytest.raises(AlreadyAnonymizedError) as raised:
        anonymize_recording(copy_path, tmp_path / "again.jsonl", is_strict=is_strict)
    assert str(raised.value) == (
        "copy.jsonl.xz is already an anonymized copy; anonymize the recording it was made from"
    )
    assert sorted(path.name for path in tmp_path.iterdir()) == ["copy.jsonl.xz", "game.jsonl.xz"]


def test_a_copy_of_a_game_with_no_client_answers_is_recognised(tmp_path: Path) -> None:
    # The player on this machine always has a Riot ID in the game's answers.
    writer = RecordingWriter(tmp_path / "live-only.jsonl")
    writer.write_started(started_at=STARTED_AT, recorder_version="test", poll_interval_seconds=0.5)
    writer.write_snapshot(received_at_seconds=0.5, payload=live_snapshot(1.0))
    source_path = writer.close()
    assert not is_anonymized_copy(source_path)
    assert is_anonymized_copy(anonymize_recording(source_path, tmp_path / "copy.jsonl"))


@pytest.mark.parametrize("fixture_path", sorted(FIXTURES_DIRECTORY.glob("*.jsonl.xz")), ids=str)
def test_a_copy_made_before_copies_were_recognised_is_recognised(fixture_path: Path) -> None:
    assert is_anonymized_copy(fixture_path)


def test_a_leftover_of_an_interrupted_run_is_replaced_not_appended_to(tmp_path: Path) -> None:
    # Review I10: the writer appends, so a copy.jsonl left by a killed run got the new copy
    # written after it: a file with two headers that no reader takes, and no error.
    source_path = write_raw_recording(tmp_path)
    clean_text = recording_text(anonymize_recording(source_path, tmp_path / "clean.jsonl"))
    leftover_path = tmp_path / "copy.jsonl"
    leftover_path.write_text(clean_text[: len(clean_text) // 2], encoding="utf-8")
    copy_path = anonymize_recording(source_path, leftover_path)
    assert recording_text(copy_path) == clean_text
    assert len(list(iter_game_frames(copy_path))) == 3
    assert not leftover_path.exists()


def pattern_searches_of_a_strict_copy(directory: Path, *, quiet_snapshot_count: int) -> int:
    """How many times a strict copy of a game with 200 long ids runs a regular expression."""
    directory.mkdir()
    source_path = write_raw_recording(
        directory, past_game_count=200, quiet_snapshot_count=quiet_snapshot_count
    )
    profile = cProfile.Profile()
    profile.runcall(anonymize_recording, source_path, directory / "copy.jsonl")
    return sum(
        entry.callcount
        for entry in profile.getstats()
        if isinstance(entry.code, str) and "'re.Pattern' objects" in entry.code
    )


def test_a_string_seen_before_is_not_searched_again(tmp_path: Path) -> None:
    # Every string of every rebuilt answer went through one search per long number, twice. A real
    # game holds about 200 (the ids in the players' match histories) and 2,000 to 4,000 answers,
    # nearly the same each time: its copy took a core of the owner's Mac 4 to 18 minutes.
    searches_of_short_game = pattern_searches_of_a_strict_copy(
        tmp_path / "short", quiet_snapshot_count=10
    )
    searches_of_long_game = pattern_searches_of_a_strict_copy(
        tmp_path / "long", quiet_snapshot_count=60
    )
    assert searches_of_long_game - searches_of_short_game < 50
    # Each distinct string is searched a few times in all, not once per long number.
    assert searches_of_short_game < 5000


def test_what_a_string_became_is_forgotten_when_an_identity_is_added() -> None:
    identity_map = IdentityMap()
    text = "/lol-match-history/v1/games/7300000042"
    assert identity_map.replace_text(text) == text
    assert identity_map.leaks_in(text) == []
    name_in_copy = identity_map.value_in_copy("Quiet Otter", "gameName", is_live_answer=False)
    assert name_in_copy == "Quiet Otter"
    identity_map.add_number(7300000042)
    identity_map.add_player_name("Quiet Otter")
    assert identity_map.replace_text(text) == "/lol-match-history/v1/games/1"
    assert identity_map.leaks_in(text) == ["an account, summoner or game number"]
    new_name_in_copy = identity_map.value_in_copy("Quiet Otter", "gameName", is_live_answer=False)
    assert new_name_in_copy == "Player 1"
    assert identity_map.leaks_in("gg Quiet Otter") == ["a player's name"]


@pytest.mark.parametrize(
    ("text", "expected_text"),
    [
        ("game 7300000042, then 7300000042.", "game 1, then 1."),
        # A longer run of digits is another number, and so is one with a zero before it.
        ("17300000042 73000000421 07300000042", "17300000042 73000000421 07300000042"),
        ("\u0661" + "7300000042", "\u0661" + "7300000042"),
        ("8100000 is short of nothing, 81000001 is", "8100000 is short of nothing, 2 is"),
        # Too short to be an id wherever it stands.
        ("12345", "12345"),
    ],
)
def test_a_long_number_is_replaced_where_it_stands_whole(text: str, expected_text: str) -> None:
    identity_map = IdentityMap()
    for number_id in (7300000042, 81000001, 12345):
        identity_map.add_number(number_id)
    assert identity_map.replace_text(text) == expected_text
    is_replaced = text != expected_text
    assert identity_map.leaks_in(text) == [NUMBER_LEAK] * is_replaced
    assert identity_map.leaks_in(expected_text) == []


def test_a_stop_ends_the_copy_at_whatever_line_it_is(tmp_path: Path) -> None:
    source_path = write_raw_recording(tmp_path)
    line_count = len(list(iter_recording_lines(source_path)))
    questions_asked = 0
    for questions_before_stop in itertools.count():
        questions = itertools.count()
        try:
            anonymize_recording(
                source_path,
                tmp_path / "copy.jsonl",
                is_stop_requested=lambda: next(questions) >= questions_before_stop,  # noqa: B023  called before the loop goes on
            )
        except CopyStoppedError:
            assert [path.name for path in tmp_path.iterdir()] == ["game.jsonl.xz"]
        else:
            questions_asked = questions_before_stop
            break
    # Asked at each line of the pass that writes the copy, and of each pass before it.
    assert questions_asked >= 4 * line_count


def plain_recording(directory: Path) -> Path:
    """A raw recording as it is while it is written: not compressed, in its own folder."""
    directory.mkdir()
    compressed_path = write_raw_recording(directory)
    plain_path = directory / "game.jsonl"
    plain_path.write_bytes(lzma.decompress(compressed_path.read_bytes()))
    compressed_path.unlink()
    return plain_path


def late_line() -> str:
    """A line the recorder adds while a copy is made: identities nothing before it holds."""
    answer = ClientResource(
        received_at_seconds=906.0,
        path="/lol-test/v1/late",
        payload={"gameName": "Late Heron", "puuid": "raw-puuid-late", "gameId": 7399999999},
    )
    return answer.model_dump_json() + "\n"


LATE_IDENTITIES: Final = ("Late Heron", "raw-puuid-late", "7399999999")


@pytest.mark.parametrize("is_strict", [True, False])
def test_what_the_recorder_adds_while_a_copy_is_made_is_never_copied_as_it_is(
    tmp_path: Path, *, is_strict: bool
) -> None:
    # The recording is read several times, to find the identities and then to write the copy. A
    # line added between the two was copied with its names and numbers, and the leak search, which
    # knows what the first reading found, passed it, strict or not.
    source_path = plain_recording(tmp_path / "recordings")
    recorded_bytes = source_path.read_bytes()
    copies_with_an_identity: list[int] = []
    for question_of_the_addition in itertools.count():
        source_path.write_bytes(recorded_bytes)
        questions = itertools.count()

        def add_a_line_at_one_question() -> bool:
            if next(questions) == question_of_the_addition:  # noqa: B023  called before the loop goes on
                with source_path.open("a", encoding="utf-8") as recording_file:
                    recording_file.write(late_line())
            return False

        copy_path = anonymize_recording(
            source_path,
            tmp_path / "copy.jsonl",
            is_strict=is_strict,
            is_stop_requested=add_a_line_at_one_question,
        )
        copy_text = recording_text(copy_path)
        if any(identity in copy_text for identity in LATE_IDENTITIES):
            copies_with_an_identity.append(question_of_the_addition)
        if source_path.read_bytes() == recorded_bytes:
            break
    assert copies_with_an_identity == []


def test_a_recording_closed_while_a_copy_is_made_is_copied_all_the_same(tmp_path: Path) -> None:
    # Closing it compresses it and removes the plain file the copy is made from.
    source_path = plain_recording(tmp_path / "recordings")
    questions = itertools.count()

    def close_it_after_the_first_line() -> bool:
        if next(questions) == 1:
            compress_recording(source_path)
        return False

    copy_path = anonymize_recording(
        source_path, tmp_path / "copy.jsonl", is_stop_requested=close_it_after_the_first_line
    )
    assert not source_path.exists()
    assert len(list(iter_game_frames(copy_path))) == 3


def test_an_error_in_a_plain_recording_names_the_recording(tmp_path: Path) -> None:
    source_path = plain_recording(tmp_path / "recordings")
    first_line = source_path.read_bytes().splitlines(keepends=True)[0]
    source_path.write_bytes(first_line + b"junk\n" + first_line)
    with pytest.raises(RecordingFormatError) as raised:
        anonymize_recording(source_path, tmp_path / "copy.jsonl")
    assert str(raised.value) == f"{source_path}:2 is not a recording line"


@pytest.mark.parametrize("source_name", ["game.jsonl", "game.jsonl.xz"])
def test_a_copy_is_never_written_over_its_own_recording(tmp_path: Path, source_name: str) -> None:
    # `anonymize game.jsonl --output game.jsonl.xz` works in game.jsonl, the recording itself, and
    # emptied it before a line was read; from game.jsonl.xz the copy would take its place.
    compressed_path = write_raw_recording(tmp_path)
    source_path = tmp_path / source_name
    if source_path != compressed_path:
        source_path.write_bytes(lzma.decompress(compressed_path.read_bytes()))
        compressed_path.unlink()
    source_bytes = source_path.read_bytes()
    (tmp_path / "elsewhere").symlink_to(tmp_path)
    for destination_plain_path in (
        tmp_path / "game.jsonl",
        tmp_path / "elsewhere" / "game.jsonl",
    ):
        with pytest.raises(CopyOverSourceError) as raised:
            anonymize_recording(source_path, destination_plain_path)
        assert str(raised.value) == (
            f"the copy would be written over {source_name}, the recording it is made from;"
            " give it another name"
        )
        assert source_path.read_bytes() == source_bytes
        assert sorted(path.name for path in tmp_path.iterdir()) == ["elsewhere", source_name]


def test_a_name_left_in_every_answer_is_logged_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # A player called like a word of every answer (the Rift's `mapTerrain` is "Default") had a
    # line logged for each of the game's thousands of answers.
    named: JsonValue = {"gameName": "Default", "tagLine": "NA1"}
    source_path = write_raw_recording(
        tmp_path, extra_resources=[("/lol-test/v1/name", named)], quiet_snapshot_count=20
    )
    anonymize_recording(source_path, tmp_path / "copy.jsonl", is_strict=False)
    assert [record.getMessage() for record in caplog.records] == [
        "a name was left in the copy at /gameData/mapTerrain"
    ]
