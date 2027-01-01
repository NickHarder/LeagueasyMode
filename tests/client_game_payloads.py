"""Client-shaped game details and timeline for the roast's tests (phases 11.2 and 11.3).

Ten players in the client's older shape: blue side loses, and our Ahri (participant 3) is in the
middle; red side pulls ahead, and Ahri dies alone to LeBlanc a little before a red dragon.
"""

import re
from typing import Final

from pydantic import JsonValue

GAME_ID: Final = 9000000202
MIDDLE_ID: Final = 3
# Champion ids and the names the champion summary gives them.
CHAMPIONS: Final = {
    1: (24, "Jax"),
    2: (64, "Lee Sin"),
    3: (103, "Ahri"),
    4: (222, "Jinx"),
    5: (117, "Lulu"),
    6: (86, "Garen"),
    7: (254, "Vi"),
    8: (7, "LeBlanc"),
    9: (145, "Kai'Sa"),
    10: (111, "Nautilus"),
}
# Each participant's lane and role, as the client's older shape writes them.
LANES: Final = {
    1: ("TOP", "SOLO"),
    2: ("JUNGLE", "NONE"),
    3: ("MIDDLE", "SOLO"),
    4: ("BOTTOM", "CARRY"),
    5: ("BOTTOM", "SUPPORT"),
}
# What no recorded game's details hold, and every recorded end-of-game stats do, by these names.
FIELDS_ONLY_THE_END_OF_GAME_STATS_HOLD: Final = (
    "totalTimeSpentDead",
    "enemyMissingPings",
    "allInPings",
    "detectorWardsPlaced",
)
SUMMONERS_RIFT_MAP_ID: Final = 11
HOWLING_ABYSS_MAP_ID: Final = 12


def summary_payload() -> JsonValue:
    entries: list[JsonValue] = [{"id": -1, "name": "None", "alias": "None"}]
    entries.extend(
        {"id": champion_id, "name": name, "alias": re.sub(r"[^A-Za-z]", "", name)}
        for champion_id, name in CHAMPIONS.values()
    )
    return entries


def details_payload(
    *,
    states_win: bool = True,
    team_position_of_first: str | None = None,
    fields_missing_for_second: tuple[str, ...] = (),
    remade_by_fifth: bool = False,
) -> JsonValue:
    """Return ten players' details: blue side loses, and our Ahri is in the middle.

    Args:
        states_win: Whether each player's stats say whether they won, or only the teams do.
        team_position_of_first: A team position for the first participant, beside lane and role.
        fields_missing_for_second: Stats fields the second participant's answer leaves out.
        remade_by_fifth: Whether the fifth participant's stats say the game was remade.
    """
    participants: list[JsonValue] = []
    identities: list[JsonValue] = []
    for participant_id in range(1, 11):
        lane, role = LANES[(participant_id - 1) % 5 + 1]
        blue = participant_id <= 5
        stats: dict[str, JsonValue] = {
            "kills": participant_id,
            "deaths": 11 - participant_id,
            "assists": 2,
            "visionScore": 10 + participant_id,
            "detectorWardsPlaced": participant_id % 3,
            "enemyMissingPings": 4 if participant_id == 2 else 0,
            "totalDamageDealtToChampions": 1000 * participant_id,
            "totalTimeSpentDead": 30 * (11 - participant_id),
            "longestTimeSpentLiving": 400 + participant_id,
            "gameEndedInSurrender": True,
            "gameEndedInEarlySurrender": remade_by_fifth and participant_id == 5,
        }
        stated: dict[str, JsonValue] = {"win": not blue} if states_win else {}
        missing = fields_missing_for_second if participant_id == 2 else ()
        position: dict[str, JsonValue] = (
            {"teamPosition": team_position_of_first}
            if team_position_of_first and participant_id == 1
            else {}
        )
        participants.append(
            {
                "participantId": participant_id,
                "teamId": 100 if blue else 200,
                "championId": CHAMPIONS[participant_id][0],
                "timeline": {"lane": lane, "role": role},
                **position,
                "stats": {
                    **stated,
                    **{name: value for name, value in stats.items() if name not in missing},
                },
            }
        )
        identities.append(
            {
                "participantId": participant_id,
                "player": {
                    "puuid": f"placeholder-puuid-{participant_id}",
                    "gameName": f"Player {participant_id}",
                    "tagLine": "TEST",
                },
            }
        )
    return {
        "gameId": GAME_ID,
        "gameDuration": 1834,
        "participants": participants,
        "participantIdentities": identities,
        "teams": [
            {"teamId": 100, "win": "Fail", "dragonKills": 1, "baronKills": 0, "towerKills": 2},
            {"teamId": 200, "win": "Win", "dragonKills": 3, "baronKills": 1, "towerKills": 9},
        ],
    }


def real_shaped_details(*, map_id: int | None = SUMMONERS_RIFT_MAP_ID) -> JsonValue:
    """Return the ten players' details in the shape every recorded game's have.

    They name the map, and hold none of the fields that only the end-of-game stats hold.

    Args:
        map_id: The map the game was played on; None for details that name no map.
    """
    details = details_payload()
    assert isinstance(details, dict)
    participants = details["participants"]
    assert isinstance(participants, list)
    for participant in participants:
        assert isinstance(participant, dict)
        stats = participant["stats"]
        assert isinstance(stats, dict)
        for field_name in FIELDS_ONLY_THE_END_OF_GAME_STATS_HOLD:
            stats.pop(field_name, None)
    return {**details, "mapId": map_id} if map_id is not None else details


def timeline_payload(*, listed: bool = False) -> JsonValue:
    """Return a frame a minute to 20:00; red side pulls ahead, and Ahri dies alone to LeBlanc.

    Args:
        listed: Whether each frame lists the participants' numbers rather than keying them by id.
    """
    frames: list[JsonValue] = []
    for minute in range(21):
        participant_frames: dict[str, JsonValue] = {
            str(participant_id): {
                "participantId": participant_id,
                "totalGold": 500 + minute * (300 if participant_id <= 5 else 400),
                "currentGold": 1600 if participant_id == MIDDLE_ID else 200,
                "minionsKilled": minute * (6 if participant_id <= 5 else 7),
                "jungleMinionsKilled": 0,
                "level": min(18, 1 + minute // 2) - (1 if participant_id == MIDDLE_ID else 0),
            }
            for participant_id in range(1, 11)
        }
        events: list[JsonValue] = []
        if minute == 6:
            events.append(
                {
                    "type": "CHAMPION_KILL",
                    "timestamp": 6 * 60_000 + 5_000,
                    "killerId": 8,
                    "victimId": MIDDLE_ID,
                    "assistingParticipantIds": [],
                }
            )
            events.append(
                {
                    "type": "ELITE_MONSTER_KILL",
                    "timestamp": 6 * 60_000 + 35_000,
                    "killerTeamId": 200,
                    "monsterType": "DRAGON",
                }
            )
        frames.append(
            {
                # The client's frames land a little after the minute.
                "timestamp": minute * 60_000 + 250,
                "participantFrames": list(participant_frames.values())
                if listed
                else participant_frames,
                "events": events,
            }
        )
    return {"frames": frames}


def end_of_game_payload(
    *,
    names_given: bool = True,
    blue_players: int = 5,
    local_puuid: str = "placeholder-puuid-3",
    more_stats_by_participant_id: dict[int, dict[str, JsonValue]] | None = None,
) -> JsonValue:
    """Return the end-of-game stats of the same game, as the client is documented to send them.

    Args:
        names_given: Whether each player's stats name their champion.
        blue_players: How many players the blue team has.
        local_puuid: The PUUID of the player on this machine.
        more_stats_by_participant_id: Counters a player's stats hold besides, or hold otherwise.
    """
    teams: list[JsonValue] = []
    for team_id, participant_ids in ((100, range(1, blue_players + 1)), (200, range(6, 11))):
        players: list[JsonValue] = []
        for participant_id in participant_ids:
            lane, role = LANES[(participant_id - 1) % 5 + 1]
            position = {"SOLO": lane, "NONE": lane, "CARRY": "BOTTOM", "SUPPORT": "UTILITY"}[role]
            champion_id, champion = CHAMPIONS[participant_id]
            players.append(
                {
                    "puuid": f"placeholder-puuid-{participant_id}",
                    "riotIdGameName": f"Player {participant_id}",
                    "riotIdTagLine": "TEST",
                    "championId": champion_id,
                    **({"championName": champion} if names_given else {}),
                    "detectedTeamPosition": position,
                    "stats": {
                        "CHAMPIONS_KILLED": participant_id,
                        "NUM_DEATHS": 11 - participant_id,
                        "ASSISTS": 2,
                        "VISION_SCORE": 10 + participant_id,
                        "TOTAL_DAMAGE_DEALT_TO_CHAMPIONS": 1000 * participant_id,
                        "totalTimeSpentDead": 30 * (11 - participant_id),
                        **(more_stats_by_participant_id or {}).get(participant_id, {}),
                    },
                }
            )
        teams.append({"teamId": team_id, "isWinningTeam": team_id == 200, "players": players})
    return {
        "gameId": GAME_ID,
        "gameLength": 1834,
        "localPlayer": {"puuid": local_puuid},
        "teams": teams,
    }


def carried_game_payload() -> JsonValue:
    """The quick case's stats with the player here at 12/1/8: every teammate is fair game."""
    payload = end_of_game_payload()
    assert isinstance(payload, dict)
    local_player = payload["localPlayer"]
    assert isinstance(local_player, dict)
    teams = payload["teams"]
    assert isinstance(teams, list)
    for team in teams:
        assert isinstance(team, dict)
        team_players = team["players"]
        assert isinstance(team_players, list)
        for player in team_players:
            assert isinstance(player, dict)
            player_stats = player["stats"]
            assert isinstance(player_stats, dict)
            if player.get("puuid") == local_player.get("puuid"):
                player_stats.update(
                    {
                        "NUM_DEATHS": 1,
                        "CHAMPIONS_KILLED": 12,
                        "ASSISTS": 8,
                        "totalTimeSpentDead": 25,
                    }
                )
    return payload
