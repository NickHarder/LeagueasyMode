"""A stand-in League client that serves a player's match history, as the real one words it.

The answers have every field the client gave in the recorded games of 2026-10-29 to 2026-11-15:
the whole game with ten participants, and the page of the history that names one of them alone.
Every name, number and id is made up. That the client answers for the player here without a PUUID
is not from a recording: the stand-in does what other tools report. Unless told of a window, it
answers any page of the history; the owner's client gave the latest 21 games whatever page was
asked for (2026-12-22), and is reported to answer for an older game by its id: so does a stand-in
with a window.
"""

import contextlib
import datetime
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Final

import pytest
from aiohttp import web
from pydantic import JsonValue

OWN_PUUID: Final = "Kq7-made-up-puuid-of-the-player-here-0000000000000000000000000000000000000001"
OWN_ACCOUNT_NUMBER: Final = 2900000417
GAMES_A_PAGE: Final = 20
CHAMPION_IDS: Final = (24, 64, 103, 222, 117, 86, 254, 7, 145, 111)
# Statistics that are 0 for every player of the made-up games: true zeros, which a copy keeps.
ZERO_STATS: Final = (
    "combatPlayerScore",
    "objectivePlayerScore",
    "pentaKills",
    "quadraKills",
    "sightWardsBoughtInGame",
    "totalPlayerScore",
    "totalScoreRank",
    "unrealKills",
    *(f"playerAugment{number}" for number in range(1, 7)),
    *(f"playerScore{number}" for number in range(10)),
    "playerSubteamId",
    "subteamPlacement",
)


def puuid_of_player(player_number: int) -> str:
    """The PUUID of a made-up game's player; the first is the player here."""
    if player_number == 1:
        return OWN_PUUID
    return f"Zt3-made-up-puuid-of-another-player-{player_number:040d}"


def name_of_player(player_number: int) -> str:
    """The name of a made-up game's player."""
    return f"Moss Lantern {player_number}"


def summoner_number_of(player_number: int) -> int:
    """The summoner number of a made-up game's player."""
    return 81000300 + player_number


def history_identities() -> list[str]:
    """Everything that says who played a made-up game, as text."""
    return [
        *(puuid_of_player(number) for number in range(1, 11)),
        *(name_of_player(number) for number in range(1, 11)),
        *(str(summoner_number_of(number)) for number in range(1, 11)),
        *(f"MOSS{number}" for number in range(1, 11)),
        str(OWN_ACCOUNT_NUMBER),
    ]


@dataclass(frozen=True)
class PlayedGame:
    """A game in the made-up history."""

    game_id: int
    created_at: datetime.datetime
    duration_seconds: int = 1800

    @property
    def created_milliseconds(self) -> int:
        """When it was created, as the client writes it."""
        return round(self.created_at.timestamp() * 1000)

    def facts(self) -> dict[str, JsonValue]:
        """What the page of the history and the game's own answer both say of the game."""
        return {
            "endOfGameResult": "GameComplete",
            "gameCreation": self.created_milliseconds,
            "gameCreationDate": f"{self.created_at:%Y-%m-%dT%H:%M:%S}.000Z",
            "gameDuration": self.duration_seconds,
            "gameId": self.game_id,
            "gameMode": "CLASSIC",
            "gameModeMutators": [],
            "gameType": "MATCHED_GAME",
            "gameVersion": "16.22.1.0",
            "mapId": 11,
            "platformId": "NA1",
            "queueId": 420,
            "seasonId": 16,
            "teams": [team_line(100, is_win=False), team_line(200, is_win=True)],
        }

    def listed(self) -> dict[str, JsonValue]:
        """The game as a page of the history lists it: the player here alone."""
        return {
            **self.facts(),
            "participantIdentities": [identity_line(1)],
            "participants": [participant_line(1)],
        }

    def details(self) -> dict[str, JsonValue]:
        """The game's own answer: ten players."""
        return {
            **self.facts(),
            "participantIdentities": [identity_line(number) for number in range(1, 11)],
            "participants": [participant_line(number) for number in range(1, 11)],
        }

    def timeline(self) -> dict[str, JsonValue]:
        """The game's timeline: a frame at its start and one a minute later, with a kill."""
        return {
            "frames": [
                {"timestamp": 0, "events": [], "participantFrames": frame_lines(500, 1)},
                {
                    "timestamp": 60_013,
                    "events": [
                        {
                            "type": "CHAMPION_KILL",
                            "timestamp": 41_207,
                            "killerId": 8,
                            "victimId": 3,
                            "assistingParticipantIds": [],
                            "position": {"x": 7400, "y": 7100},
                        }
                    ],
                    "participantFrames": frame_lines(640, 2),
                },
            ]
        }


def team_line(team_number: int, *, is_win: bool) -> JsonValue:
    """One team's line in a game."""
    return {
        "bans": [{"championId": 200 + turn, "pickTurn": turn} for turn in range(1, 6)],
        "baronKills": 1 if is_win else 0,
        "dominionVictoryScore": 0,
        "dragonKills": 3 if is_win else 1,
        "firstBaron": is_win,
        "firstBlood": is_win,
        "firstDargon": is_win,
        "firstInhibitor": is_win,
        "firstTower": is_win,
        "hordeKills": 0,
        "inhibitorKills": 1 if is_win else 0,
        "riftHeraldKills": 0,
        "teamId": team_number,
        "towerKills": 9 if is_win else 2,
        "vilemawKills": 0,
        "win": "Win" if is_win else "Fail",
    }


def identity_line(player_number: int) -> JsonValue:
    """Who a participant was. The client gives every player but the one here account number 0."""
    account_number = OWN_ACCOUNT_NUMBER if player_number == 1 else 0
    return {
        "participantId": player_number,
        "player": {
            "accountId": account_number,
            "currentAccountId": account_number,
            "currentPlatformId": "NA1",
            "gameName": name_of_player(player_number),
            "matchHistoryUri": "",
            "platformId": "NA1",
            "profileIcon": 4000 + player_number,
            "puuid": puuid_of_player(player_number),
            "summonerId": summoner_number_of(player_number),
            "summonerName": name_of_player(player_number),
            "tagLine": f"MOSS{player_number}",
        },
    }


def participant_line(player_number: int) -> JsonValue:
    """What a participant played and did."""
    return {
        "championId": CHAMPION_IDS[player_number - 1],
        "highestAchievedSeasonTier": "",
        "participantId": player_number,
        "spell1Id": 4,
        "spell2Id": 14,
        "stats": {
            **dict.fromkeys(ZERO_STATS, 0),
            "assists": player_number + 2,
            "champLevel": 16,
            # The first player has no kill, and an empty item slot.
            "kills": player_number - 1,
            "deaths": 11 - player_number,
            "goldEarned": 11000 + player_number,
            "item0": 3157,
            "item1": 1056,
            "item2": 0,
            "item3": 3020,
            "item6": 3364,
            "participantId": player_number,
            "perk0": 8112,
            "totalDamageDealtToChampions": 20000 + player_number,
            "totalMinionsKilled": 180,
            "win": player_number > 5,
        },
        "teamId": 100 if player_number <= 5 else 200,
        "timeline": {"lane": "MIDDLE", "participantId": player_number, "role": "SOLO"},
    }


def frame_lines(gold: int, level: int) -> JsonValue:
    """Each participant's numbers in one frame of a timeline."""
    return {
        str(player_number): {
            "currentGold": gold,
            "dominionScore": 0,
            "jungleMinionsKilled": 0,
            "level": level,
            "minionsKilled": 0,
            "participantId": player_number,
            "position": {"x": 560 + player_number, "y": 580},
            "teamScore": 0,
            "totalGold": gold,
            "xp": 0,
        }
        for player_number in range(1, 11)
    }


@dataclass
class StandInLeagueClient:
    """A League client with a match history, and what it was asked."""

    # Newest first, as the client lists them.
    games: list[PlayedGame]
    # The client ignores the indices of a page and lists the latest games alone, this many; None for
    # one that answers any page.
    window_game_count: int | None = None
    is_summoner_known: bool = True
    # Who is signed in.
    player_puuid: str = OWN_PUUID
    # Answered in place of a page, a game or a timeline of the history, by path; None is a 404.
    answers_instead: dict[str, JsonValue] = field(default_factory=dict)
    # The length the list gives a game, by its id, in place of its own.
    lengths_instead: dict[int, JsonValue] = field(default_factory=dict)
    # The questions, by path, that break the connection off instead of an answer.
    broken_off_paths: set[str] = field(default_factory=set)
    # The questions, by path, that an error of the client's own answers instead.
    failing_paths: set[str] = field(default_factory=set)
    # Told of each question before it is answered: a test starts a game there, say.
    on_question: Callable[[str], None] = lambda _path: None
    asked_paths: list[str] = field(default_factory=list)

    def application(self) -> web.Application:
        """Serve the history as the client does."""
        application = web.Application()

        async def answer(request: web.Request) -> web.Response:
            self.asked_paths.append(request.path_qs)
            self.on_question(request.path_qs)
            if request.path_qs in self.broken_off_paths and request.transport is not None:
                request.transport.close()
            if request.path_qs in self.failing_paths:
                return web.json_response({"httpStatus": 500, "message": "Failed"}, status=500)
            payload = self._payload_of(request)
            if payload is None:
                return web.json_response({"httpStatus": 404, "message": "Not found"}, status=404)
            return web.json_response(payload)

        application.router.add_get("/{client_path:lol-.+}", answer)
        return application

    def _payload_of(self, request: web.Request) -> JsonValue:
        if request.path_qs in self.answers_instead:
            return self.answers_instead[request.path_qs]
        path = request.path
        if path == "/lol-summoner/v1/current-summoner":
            return own_summoner(self.player_puuid) if self.is_summoner_known else None
        for player in (self.player_puuid, "current-summoner"):
            if path == f"/lol-match-history/v1/products/lol/{player}/matches":
                # The client takes the last index in, as in 396 of 433 recorded pages.
                return self._page(int(request.query["begIndex"]), int(request.query["endIndex"]))
        for game in self.games:
            if path == details_path_of(game):
                return game.details()
            if path == timeline_path_of(game):
                return game.timeline()
        return None

    def _page(self, first_index: int, last_index: int) -> JsonValue:
        listed_games = (
            self.games[first_index : last_index + 1]
            if self.window_game_count is None
            else self.games[: self.window_game_count]
        )
        page_games: list[JsonValue] = [
            {**game.listed(), "gameDuration": self.lengths_instead[game.game_id]}
            if game.game_id in self.lengths_instead
            else game.listed()
            for game in listed_games
        ]
        return history_page(page_games, first_index, last_index)


def history_page(
    page_games: list[JsonValue], first_index: int = 0, last_index: int = GAMES_A_PAGE
) -> JsonValue:
    """One answer of the match history, with the games given."""
    return {
        "accountId": OWN_ACCOUNT_NUMBER,
        "platformId": "NA1",
        "games": {
            "gameBeginDate": "",
            "gameCount": len(page_games),
            "gameEndDate": "",
            "gameIndexBegin": first_index,
            "gameIndexEnd": last_index,
            "games": page_games,
        },
    }


def own_summoner(puuid: str = OWN_PUUID) -> JsonValue:
    """The player here, as other tools report the client answers it."""
    return {
        "accountId": OWN_ACCOUNT_NUMBER,
        "gameName": name_of_player(1),
        "puuid": puuid,
        "summonerId": summoner_number_of(1),
        "tagLine": "MOSS1",
    }


def details_path_of(game: PlayedGame) -> str:
    """The path of a game's own answer."""
    return f"/lol-match-history/v1/games/{game.game_id}"


def timeline_path_of(game: PlayedGame) -> str:
    """The path of a game's timeline."""
    return f"/lol-match-history/v1/game-timelines/{game.game_id}"


def page_path(first_index: int, player: str = OWN_PUUID) -> str:
    """The path of a page of a player's history."""
    return (
        f"/lol-match-history/v1/products/lol/{player}/matches"
        f"?begIndex={first_index}&endIndex={first_index + GAMES_A_PAGE}"
    )


@contextlib.contextmanager
def time_zone(zone_name: str) -> Iterator[None]:
    """Put this machine in a time zone: the status page says days as the player's clock has them."""
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("TZ", zone_name)
        time.tzset()
        yield
    time.tzset()
