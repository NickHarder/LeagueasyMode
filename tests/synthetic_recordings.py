"""A whole raw recording of an invented game, shaped as a real game leaves it, for tests.

Nothing here comes from a played game: every name, id and number is made up. The shapes follow what
the 47 sent recordings show a real game to hold, which the smaller builders in `game_payloads.py`
do not: the game hides every other player behind their champion's name (`riotId` is `#`, and
`summonerName` is the champion's name, the active player's too), match history gives every player
an account number of 0, the champion summary's aliases differ from the shown names, a champion's
file names its skins and abilities, and the end-of-game block names every player by their own
name, under `summonerName` too, and carries a chat token. Each of those once damaged the anonymized
copies or left a name in one, so the anonymizer's and the doctor's tests are built on this
recording, not on the committed fixtures.
"""

import base64
import datetime
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from leagueasymode.recording.file_format import ClientResource
from leagueasymode.recording.reader import iter_game_frames, iter_recording_lines
from leagueasymode.recording.writer import RecordingWriter

STARTED_AT: Final = datetime.datetime(2026, 12, 1, 20, 0, tzinfo=datetime.UTC)
GAME_ID: Final = 7300000042
PAST_GAME_ID: Final = 7200000007
GAME_VERSION: Final = "16.24.700.1234"
GAME_LENGTH_SECONDS: Final = 905.0
SERVER_ADDRESS: Final = "192.0.2.44"
SERVER_PORT: Final = 5187
SPECTATOR_KEY: Final = "stand-in-spectator-key"
SESSION_PATH: Final = "/lol-gameflow/v1/session"
GAME_VERSION_PATH: Final = "/lol-patch/v1/game-version"
CHAMPION_SUMMARY_PATH: Final = "/lol-game-data/assets/v1/champion-summary.json"
CHAMPION_FILE_PATH: Final = "/lol-game-data/assets/v1/champions/103.json"
ITEMS_PATH: Final = "/lol-game-data/assets/v1/items.json"
END_OF_GAME_PATH: Final = "/lol-end-of-game/v1/eog-stats-block"
DETAILS_PATH: Final = f"/lol-match-history/v1/games/{GAME_ID}"
TIMELINE_PATH: Final = f"/lol-match-history/v1/game-timelines/{GAME_ID}"


@dataclass(frozen=True)
class SyntheticPlayer:
    """One invented player: who they are, what they play, and whether the game shows their name."""

    game_name: str
    tag_line: str
    champion_name: str
    champion_alias: str
    champion_id: int
    team: str
    summoner_id: int
    skin_name: str | None = None
    is_name_shown: bool = False

    @property
    def riot_id(self) -> str:
        return f"{self.game_name}#{self.tag_line}"

    @property
    def puuid(self) -> str:
        return f"raw-puuid-{self.game_name.lower().replace(' ', '-')}-{self.summoner_id}"


# The first is the player on this machine, the only one whose Riot ID the game shows. The last two
# are called like a champion another player plays and like one of that champion's abilities, which
# must rename neither anywhere, and must not keep their own names either.
SYNTHETIC_PLAYERS: Final = (
    SyntheticPlayer(
        "Quiet Otter", "NA1", "Jarvan IV", "JarvanIV", 59, "ORDER", 81000001, None, True
    ),
    SyntheticPlayer(
        "Maple Syrup", "EUW", "LeBlanc", "Leblanc", 7, "ORDER", 81000002, "Elderwood LeBlanc"
    ),
    SyntheticPlayer("Tall Glass", "NA1", "Ahri", "Ahri", 103, "CHAOS", 81000003, "Popstar Ahri"),
    SyntheticPlayer("Ahri", "KR1", "Bel'Veth", "Belveth", 200, "CHAOS", 81000004),
    SyntheticPlayer("Charm", "KR1", "Lee Sin", "LeeSin", 64, "CHAOS", 81000005),
)
ACTIVE_PLAYER: Final = SYNTHETIC_PLAYERS[0]


def synthetic_jwt(claims: dict[str, JsonValue]) -> str:
    """Return a string shaped like a JSON Web Token, built here so that none is written down."""

    def encoded(part: JsonValue) -> str:
        return base64.urlsafe_b64encode(json.dumps(part).encode()).rstrip(b"=").decode()

    return ".".join([encoded({"alg": "RS256", "typ": "JWT"}), encoded(claims), encoded("signed")])


def chat_token() -> str:
    """The end-of-game block's chat token: its payload names the real game and the account."""
    return synthetic_jwt({"sub": ACTIVE_PLAYER.puuid, "metadata": {"gameId": str(GAME_ID)}})


def player_answer(player: SyntheticPlayer, kills: int) -> dict[str, JsonValue]:
    return {
        "championName": player.champion_name,
        "isBot": False,
        "isDead": False,
        "items": [],
        "level": 1 + kills,
        "position": "NONE",
        "rawChampionName": f"game_character_displayname_{player.champion_alias}",
        "rawSkinName": f"game_character_displayname_{player.champion_alias}",
        "respawnTimer": 0.0,
        "riotId": player.riot_id if player.is_name_shown else "#",
        "riotIdGameName": player.game_name if player.is_name_shown else "",
        "riotIdTagLine": player.tag_line if player.is_name_shown else "",
        "runes": None,
        "scores": {"assists": 0, "creepScore": 0, "deaths": 0, "kills": kills, "wardScore": 0.0},
        "skinID": 0,
        # The default skin is called like the champion.
        "skinName": player.skin_name or player.champion_name,
        "summonerName": player.champion_name,
        "team": player.team,
    }


def live_snapshot(game_time_seconds: float, *, kills_of_first: int = 0) -> JsonValue:
    events: list[JsonValue] = [{"EventID": 0, "EventName": "GameStart", "EventTime": 0.0}]
    if kills_of_first:
        events.extend(
            [
                {
                    "EventID": 1,
                    "EventName": "ChampionKill",
                    "EventTime": 300.0,
                    "KillerName": "Jarvan IV",
                    "VictimName": "Ahri",
                    "Assisters": ["LeBlanc"],
                },
                {
                    "EventID": 2,
                    "EventName": "FirstBlood",
                    "EventTime": 300.0,
                    "Recipient": "Jarvan IV",
                },
                {
                    "EventID": 3,
                    "EventName": "Ace",
                    "EventTime": 301.0,
                    "Acer": "Jarvan IV",
                    "AcingTeam": "ORDER",
                },
            ]
        )
    return {
        "activePlayer": {
            "abilities": {
                "Q": {"abilityLevel": 0, "displayName": "Dragon Strike", "id": "JarvanIVQ"}
            },
            "currentGold": 500.0,
            "level": 1 + kills_of_first,
            "riotId": ACTIVE_PLAYER.riot_id,
            "riotIdGameName": ACTIVE_PLAYER.game_name,
            "riotIdTagLine": ACTIVE_PLAYER.tag_line,
            "summonerName": ACTIVE_PLAYER.champion_name,
            "teamRelativeColors": True,
        },
        "allPlayers": [
            player_answer(player, kills_of_first if player == ACTIVE_PLAYER else 0)
            for player in SYNTHETIC_PLAYERS
        ],
        "events": {"Events": events},
        "gameData": {
            "gameMode": "CLASSIC",
            "gameTime": game_time_seconds,
            "mapName": "Map11",
            "mapNumber": 11,
            "mapTerrain": "Default",
        },
    }


def session_answer() -> JsonValue:
    def team(team_name: str) -> list[JsonValue]:
        return [
            {
                "championId": player.champion_id,
                "lastSelectedSkinIndex": 0,
                "puuid": player.puuid,
                "summonerId": player.summoner_id,
                "summonerInternalName": "",
                "summonerName": "",
            }
            for player in SYNTHETIC_PLAYERS
            if player.team == team_name
        ]

    return {
        "gameClient": {
            "observerServerIp": SERVER_ADDRESS,
            "observerServerPort": SERVER_PORT + 1,
            "running": True,
            "serverIp": SERVER_ADDRESS,
            "serverPort": SERVER_PORT,
            "visible": False,
        },
        "gameData": {
            "gameId": GAME_ID,
            "gameName": "",
            "isCustomGame": False,
            "queue": {
                "description": "Ranked Solo/Duo",
                "gameMode": "CLASSIC",
                "id": 420,
                "mapId": 11,
                "minimumParticipantListSize": 0,
            },
            "spectatorKey": SPECTATOR_KEY,
            "teamOne": team("ORDER"),
            "teamTwo": team("CHAOS"),
        },
        "phase": "InProgress",
    }


def champion_summary_answer() -> JsonValue:
    champions: list[JsonValue] = [{"id": -1, "name": "None", "alias": "None"}]
    champions.extend(
        {"id": player.champion_id, "name": player.champion_name, "alias": player.champion_alias}
        for player in SYNTHETIC_PLAYERS
    )
    return champions


def champion_file_answer() -> JsonValue:
    """Ahri's own file: her name at the top, her skins' and abilities' below it, and texts."""
    return {
        "id": 103,
        "name": "Ahri",
        "alias": "Ahri",
        "title": "the Nine-Tailed Fox",
        "skins": [
            {"id": 103000, "name": "Ahri", "splashPath": "/lol-game-data/assets/Ahri/Base.jpg"},
            {"id": 103006, "name": "Popstar Ahri", "skinType": ""},
        ],
        "passive": {"name": "Essence Theft", "description": "Ahri heals from her abilities."},
        "spells": [
            {
                "spellKey": "e",
                "name": "Charm",
                "description": "Ahri blows a kiss.",
                "dynamicDescription": "Charm damages the first enemy hit.",
            }
        ],
    }


def items_answer() -> JsonValue:
    return [
        {
            "id": 1001,
            "name": "Boots",
            "price": 300,
            "priceTotal": 300,
            "requiredChampion": "",
            "iconPath": "/lol-game-data/assets/Boots.png",
        },
        {
            "id": 3599,
            "name": "Black Spear",
            "price": 0,
            "priceTotal": 0,
            "requiredChampion": "Ahri",
        },
    ]


def identity_answer(player: SyntheticPlayer, participant_id: int, account_id: int) -> JsonValue:
    return {
        "participantId": participant_id,
        "player": {
            "accountId": account_id,
            "currentAccountId": account_id,
            "currentPlatformId": "NA1",
            "gameName": player.game_name,
            "platformId": "NA1",
            "profileIcon": 0,
            "puuid": player.puuid,
            "summonerId": player.summoner_id,
            "summonerName": "",
            "tagLine": player.tag_line,
        },
    }


def details_answer(game_id: int, account_id: int) -> JsonValue:
    return {
        "gameDuration": int(GAME_LENGTH_SECONDS),
        "gameId": game_id,
        "gameMode": "CLASSIC",
        "mapId": 11,
        "participantIdentities": [
            identity_answer(player, participant_id, account_id)
            for participant_id, player in enumerate(SYNTHETIC_PLAYERS, start=1)
        ],
        "participants": [
            {
                "championId": player.champion_id,
                "participantId": participant_id,
                "stats": {"assists": 0, "deaths": 0, "kills": 0, "item0": 1001, "item1": 0},
                "teamId": 100 if player.team == "ORDER" else 200,
            }
            for participant_id, player in enumerate(SYNTHETIC_PLAYERS, start=1)
        ],
    }


def timeline_answer() -> JsonValue:
    return {
        "frames": [
            {
                "timestamp": 0,
                "participantFrames": {
                    "1": {"participantId": 1, "totalGold": 500, "xp": 0, "minionsKilled": 0}
                },
                "events": [],
            },
            {
                "timestamp": 300000,
                "participantFrames": {
                    "1": {"participantId": 1, "totalGold": 900, "xp": 280, "minionsKilled": 0}
                },
                "events": [
                    {"type": "CHAMPION_KILL", "timestamp": 300000, "killerId": 1, "victimId": 3}
                ],
            },
        ]
    }


def end_of_game_player(player: SyntheticPlayer) -> dict[str, JsonValue]:
    """A player as the end-of-game block gives them: everyone's own name, hidden or not."""
    return {
        "championId": player.champion_id,
        "championName": player.champion_name,
        "isLocalPlayer": player == ACTIVE_PLAYER,
        "puuid": player.puuid,
        "riotIdGameName": player.game_name,
        "riotIdTagLine": player.tag_line,
        "skinSplashPath": f"/lol-game-data/assets/{player.champion_alias}/Base.jpg",
        "summonerId": player.summoner_id,
        "summonerName": player.game_name,
        "stats": {
            "ASSISTS": 0,
            "CHAMPIONS_KILLED": 1 if player == ACTIVE_PLAYER else 0,
            "NUM_DEATHS": 0,
            "PERK0": 0,
        },
    }


def end_of_game_answer() -> JsonValue:
    return {
        "gameId": GAME_ID,
        "gameLength": int(GAME_LENGTH_SECONDS),
        "reportGameId": GAME_ID,
        "localPlayer": end_of_game_player(ACTIVE_PLAYER),
        "teams": [
            {
                "teamId": team_id,
                "players": [
                    end_of_game_player(player)
                    for player in SYNTHETIC_PLAYERS
                    if player.team == team_name
                ],
            }
            for team_id, team_name in ((100, "ORDER"), (200, "CHAOS"))
        ],
        "mucJwtDto": {"channelClaim": "", "jwt": chat_token(), "targetRegion": "na1"},
        "multiUserChatPassword": chat_token(),
    }


def write_raw_recording(
    directory: Path,
    *,
    account_id: int = 0,
    extra_resources: Sequence[tuple[str, JsonValue]] = (),
    past_game_count: int = 1,
    quiet_snapshot_count: int = 0,
    name: str = "game",
) -> Path:
    """Write the invented game as a raw recording and return its compressed path.

    Args:
        directory: Where it is written.
        account_id: The account number match history gives every player: 0, as in a real game.
        extra_resources: Further client answers, each a path and its payload, written after the
            game's own.
        past_game_count: How many past games the match history holds, each with its own long id;
            a real game's recording holds about 200 of them.
        quiet_snapshot_count: Further answers of the game, one every half second, in which only
            the clock moves, as in most of a real game's 2,000 to 4,000.
        name: The file's name before `.jsonl.xz`.
    """
    past_games: JsonValue = {
        "accountId": account_id,
        "games": {
            "gameCount": past_game_count,
            "games": [
                details_answer(PAST_GAME_ID + index, account_id) for index in range(past_game_count)
            ],
        },
        "platformId": "NA1",
    }
    resources_before_the_game: list[tuple[str, JsonValue]] = [
        (SESSION_PATH, session_answer()),
        (GAME_VERSION_PATH, GAME_VERSION),
        (ITEMS_PATH, items_answer()),
        (CHAMPION_SUMMARY_PATH, champion_summary_answer()),
        (CHAMPION_FILE_PATH, champion_file_answer()),
        (
            f"/lol-match-history/v1/products/lol/{SYNTHETIC_PLAYERS[1].puuid}/matches"
            "?begIndex=0&endIndex=20",
            past_games,
        ),
    ]
    resources_after_the_game: list[tuple[str, JsonValue]] = [
        (TIMELINE_PATH, timeline_answer()),
        (END_OF_GAME_PATH, end_of_game_answer()),
        (DETAILS_PATH, details_answer(GAME_ID, account_id)),
        *extra_resources,
    ]
    writer = RecordingWriter(directory / f"{name}.jsonl", keyframe_interval_seconds=60.0)
    writer.write_started(started_at=STARTED_AT, recorder_version="test", poll_interval_seconds=0.5)
    for path, payload in resources_before_the_game:
        writer.write_client_resource(received_at_seconds=0.0, path=path, payload=payload)
    writer.write_snapshot(received_at_seconds=1.0, payload=live_snapshot(1.0))
    writer.write_snapshot(received_at_seconds=30.0, payload=live_snapshot(302.0, kills_of_first=1))
    writer.write_snapshot(
        received_at_seconds=90.0, payload=live_snapshot(GAME_LENGTH_SECONDS, kills_of_first=1)
    )
    for index in range(quiet_snapshot_count):
        writer.write_snapshot(
            received_at_seconds=90.0 + index / 1000,
            payload=live_snapshot(GAME_LENGTH_SECONDS + index / 2, kills_of_first=1),
        )
    for path, payload in resources_after_the_game:
        writer.write_client_resource(received_at_seconds=95.0, path=path, payload=payload)
    writer.write_ended(received_at_seconds=96.0, reason="game ended")
    return writer.close()


def recording_payloads(recording_path: Path) -> list[tuple[str, JsonValue]]:
    """Return every payload of a recording, snapshots whole, each labelled with which it is."""
    frames: list[tuple[str, JsonValue]] = [
        (f"snapshot {index}", frame.payload)
        for index, frame in enumerate(iter_game_frames(recording_path))
    ]
    resources: list[tuple[str, JsonValue]] = [
        (f"resource {index}", line.payload)
        for index, line in enumerate(
            line
            for line in iter_recording_lines(recording_path)
            if isinstance(line, ClientResource)
        )
    ]
    return [*frames, *resources]


def leaves_of(value: JsonValue, pointer: str = "") -> list[tuple[str, JsonValue]]:
    """Return every value of a JSON value that is not a list or an object, with its pointer."""
    if isinstance(value, dict):
        return [leaf for key, item in value.items() for leaf in leaves_of(item, f"{pointer}/{key}")]
    if isinstance(value, list):
        return [
            leaf
            for index, item in enumerate(value)
            for leaf in leaves_of(item, f"{pointer}/{index}")
        ]
    return [(pointer, value)]


def integer_zero_pointers(recording_path: Path) -> list[str]:
    """Return where a recording holds the integer 0, by payload and pointer."""
    return [
        f"{label}{pointer}"
        for label, payload in recording_payloads(recording_path)
        for pointer, leaf in leaves_of(payload)
        if isinstance(leaf, int) and not isinstance(leaf, bool) and leaf == 0
    ]


def values_under(recording_path: Path, key: str) -> list[JsonValue]:
    """Return every value a recording holds under a key, at any depth."""
    return [
        leaf
        for _, payload in recording_payloads(recording_path)
        for pointer, leaf in leaves_of(payload)
        if key in pointer.split("/")
    ]
