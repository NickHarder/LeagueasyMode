"""Finished recordings of invented games with the end-of-game numbers the trends are read from."""

import datetime
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from game_payloads import all_game_data, game_start_event
from games_with_deaths import Downtimes, answer_at, answers_until
from leagueasymode.league_client import GAMEFLOW_SESSION_PATH
from leagueasymode.patch_data import CHAMPION_SUMMARY_PATH
from leagueasymode.recorder import END_OF_GAME_STATS_PATH
from leagueasymode.recording.writer import RecordingWriter

FIRST_GAME_AT: Final = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.UTC)
# What each of our four teammates did in every one of these games.
TEAMMATE_KILLS: Final = 5
TEAMMATE_DAMAGE: Final = 10_000
OWN_PUUID: Final = "invented-puuid-0"


def end_of_game_numbers(
    *,
    game_id: int,
    champion: str,
    has_won: bool,
    duration_seconds: int,
    kills: int,
    deaths: int,
    assists: int,
    damage: int,
    teammate_kills: int = TEAMMATE_KILLS,
) -> JsonValue:
    def player(index: int) -> JsonValue:
        is_own = index == 0
        return {
            "puuid": f"invented-puuid-{index}",
            "championId": 100 + index,
            "championName": champion if is_own else f"Teammate {index}",
            "stats": {
                "CHAMPIONS_KILLED": kills if is_own else teammate_kills,
                "NUM_DEATHS": deaths if is_own else 6,
                "ASSISTS": assists if is_own else 9,
                "TOTAL_DAMAGE_DEALT_TO_CHAMPIONS": damage if is_own else TEAMMATE_DAMAGE,
            },
        }

    return {
        "gameId": game_id,
        "gameLength": duration_seconds,
        "localPlayer": {"puuid": OWN_PUUID},
        "teams": [
            {
                "teamId": team_id,
                "isWinningTeam": has_won == (team_id == 100),
                "players": [player(index) for index in indexes],
            }
            for team_id, indexes in ((100, range(5)), (200, range(5, 10)))
        ],
    }


def write_finished_game(
    directory: Path,
    number: int = 0,
    *,
    champion: str = "Ahri",
    mode: str = "Ranked Solo/Duo",
    has_won: bool = True,
    duration_seconds: int = 1200,
    kills: int = 4,
    deaths: int = 5,
    assists: int = 8,
    damage: int = 10_000,
    teammate_kills: int = TEAMMATE_KILLS,
    game_id: int | None = None,
    game_mode: str = "CLASSIC",
    has_final_numbers: bool = True,
    is_damaged: bool = False,
    is_compressed: bool = True,
    downtimes_by_champion: Mapping[str, Downtimes] | None = None,
) -> Path:
    """Write the invented game number `number`, an hour after the one before it.

    With `downtimes_by_champion` it is an ARAM: Mayhem whose answers follow those deaths to 2:30;
    without, it has the one answer at its end."""
    started_at = FIRST_GAME_AT + datetime.timedelta(hours=number)
    own_game_id = 7_300_000_000 + number if game_id is None else game_id
    writer = RecordingWriter(directory / f"game-{number:03d}.jsonl")
    writer.write_started(started_at=started_at, recorder_version="test", poll_interval_seconds=0.5)
    resources: list[tuple[str, JsonValue]] = [
        (GAMEFLOW_SESSION_PATH, {"gameData": {"queue": {"id": 420, "description": mode}}})
    ]
    if is_damaged:
        # The sign an earlier anonymizer left: a champion's alias replaced as a player's name.
        resources.append(
            (CHAMPION_SUMMARY_PATH, [{"id": 103, "name": "Ahri", "alias": "Player 3"}])
        )
    if has_final_numbers:
        resources.append(
            (
                END_OF_GAME_STATS_PATH,
                end_of_game_numbers(
                    game_id=own_game_id,
                    champion=champion,
                    has_won=has_won,
                    duration_seconds=duration_seconds,
                    kills=kills,
                    deaths=deaths,
                    assists=assists,
                    damage=damage,
                    teammate_kills=teammate_kills,
                ),
            )
        )
    for answer in (
        answers_until(150.0, downtimes_by_champion) if downtimes_by_champion is not None else ()
    ):
        writer.write_snapshot(received_at_seconds=1.0, payload=answer)
    writer.write_snapshot(
        received_at_seconds=1.0,
        payload=(
            answer_at(float(duration_seconds), downtimes_by_champion)
            if downtimes_by_champion is not None
            else all_game_data(float(duration_seconds), [game_start_event()], game_mode=game_mode)
        ),
    )
    for path, payload in resources:
        writer.write_client_resource(received_at_seconds=2.0, path=path, payload=payload)
    if not is_compressed:
        writer.abandon()
        return writer.plain_path
    writer.write_ended(received_at_seconds=3.0, reason="game ended")
    return writer.close()
