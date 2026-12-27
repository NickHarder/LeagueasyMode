"""Answers of the League client about past games: match lists, details and timelines."""

from typing import Final

from pydantic import JsonValue

from leagueasymode.player_intel import MATCH_HISTORY_PATH_TEMPLATE
from leagueasymode.recorder import TIMELINE_PATH_TEMPLATE

DRAFT_QUEUE_ID: Final = 400
CREATED_AT_MILLISECONDS: Final = 1_793_000_000_000
# A game made after the built-in weights were trained: 2027-01-15.
NEW_GAME_AT: Final = 1_800_000_000_000


def building_kill(
    game_time_seconds: float, losing_team_id: int, building_type: str = "TOWER_BUILDING"
) -> JsonValue:
    return {
        "type": "BUILDING_KILL",
        "timestamp": round(game_time_seconds * 1000),
        "buildingType": building_type,
        "teamId": losing_team_id,
        "killerId": 0,
    }


def past_game(
    game_id: int,
    *,
    queue_id: int = DRAFT_QUEUE_ID,
    map_id: int = 11,
    winning_team_id: int | None = 100,
    duration_seconds: int = 960,
    was_remade: bool = False,
    created_at_milliseconds: int = CREATED_AT_MILLISECONDS,
) -> JsonValue:
    return {
        "gameId": game_id,
        "gameCreation": created_at_milliseconds,
        "gameDuration": duration_seconds,
        "mapId": map_id,
        "queueId": queue_id,
        "participants": [
            {
                "participantId": 3,
                "teamId": 100,
                "championId": 1,
                "stats": {"gameEndedInEarlySurrender": was_remade},
            }
        ],
        "teams": [
            {
                "teamId": team_id,
                "win": ""
                if winning_team_id is None
                else ("Win" if team_id == winning_team_id else "Fail"),
            }
            for team_id in (100, 200)
        ],
    }


def answers_with(
    *games: JsonValue, timelines: dict[int, JsonValue], puuid: str = "someone"
) -> dict[str, JsonValue]:
    return {
        MATCH_HISTORY_PATH_TEMPLATE.format(puuid=puuid): {"games": {"games": list(games)}},
        **{
            TIMELINE_PATH_TEMPLATE.format(game_id=game_id): timeline
            for game_id, timeline in timelines.items()
        },
    }
