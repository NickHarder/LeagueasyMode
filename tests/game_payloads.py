"""Answers of the game's API and the League client, built for tests.

The shapes follow the game's Live Client Data API (`/liveclientdata/allgamedata`) and the client's
gameflow session. Every name here is invented. A field the code does not read yet is still here, so
that a test sees an answer as large and as nested as a real one.
"""

from dataclasses import dataclass, field
from typing import Final

from pydantic import JsonValue

ORDER: Final = "ORDER"
CHAOS: Final = "CHAOS"


@dataclass(frozen=True)
class PlayerSeed:
    """One player of a built game: who they are and what they play."""

    riot_id_game_name: str
    riot_id_tag_line: str
    champion_name: str
    team: str
    position: str
    summoner_spells: tuple[str, str] = ("Flash", "Ignite")
    level: int = 1
    creep_score: int = 0
    items: tuple[tuple[int, str, int], ...] = field(default=())
    is_dead: bool = False
    respawn_timer_seconds: float = 0.0
    deaths: int = 0

    @property
    def riot_id(self) -> str:
        return f"{self.riot_id_game_name}#{self.riot_id_tag_line}"


DEFAULT_PLAYERS: Final = (
    PlayerSeed("Garen Main", "NA1", "Garen", ORDER, "TOP", ("Flash", "Teleport")),
    PlayerSeed("Jungle Diff", "EUW", "LeeSin", ORDER, "JUNGLE", ("Flash", "Smite")),
    PlayerSeed("Ahri", "NA1", "Ahri", ORDER, "MIDDLE"),
    PlayerSeed("Bot Gap", "NA1", "Jinx", ORDER, "BOTTOM", ("Flash", "Heal")),
    PlayerSeed("Warded", "NA1", "Thresh", ORDER, "UTILITY"),
    PlayerSeed("Top Dog", "KR1", "Darius", CHAOS, "TOP", ("Flash", "Teleport")),
    PlayerSeed("Gank Plz", "NA1", "Vi", CHAOS, "JUNGLE", ("Flash", "Smite")),
    PlayerSeed("Shadow Step", "NA1", "Zed", CHAOS, "MIDDLE"),
    PlayerSeed("Headshot", "NA1", "Caitlyn", CHAOS, "BOTTOM", ("Flash", "Heal")),
    PlayerSeed("Light Binder", "NA1", "Lux", CHAOS, "UTILITY", ("Flash", "Exhaust")),
)
ACTIVE_PLAYER_INDEX: Final = 2


def game_start_event() -> dict[str, JsonValue]:
    return {"EventID": 0, "EventName": "GameStart", "EventTime": 0.0}


def game_end_event(event_time: float) -> dict[str, JsonValue]:
    return {"EventID": 999, "EventName": "GameEnd", "EventTime": event_time, "Result": "Win"}


def dragon_kill_event(
    event_id: int, event_time: float, killer_name: str, dragon_type: str = "Fire"
) -> dict[str, JsonValue]:
    return {
        "EventID": event_id,
        "EventName": "DragonKill",
        "EventTime": event_time,
        "DragonType": dragon_type,
        "Stolen": "False",
        "KillerName": killer_name,
        "Assisters": [],
    }


def champion_kill_event(
    event_id: int, event_time: float, killer_name: str, victim_name: str, assisters: list[str]
) -> dict[str, JsonValue]:
    return {
        "EventID": event_id,
        "EventName": "ChampionKill",
        "EventTime": event_time,
        "KillerName": killer_name,
        "VictimName": victim_name,
        "Assisters": list[JsonValue](assisters),
    }


# Data Dragon's id of each summoner spell, by the name the game shows.
SUMMONER_SPELL_IDS: Final = {
    "Flash": "SummonerFlash",
    "Ignite": "SummonerDot",
    "Teleport": "SummonerTeleport",
    "Smite": "SummonerSmite",
    "Heal": "SummonerHeal",
    "Exhaust": "SummonerExhaust",
    "Barrier": "SummonerBarrier",
    "Cleanse": "SummonerBoost",
    "Ghost": "SummonerHaste",
    "Mark": "SummonerSnowball",
}


def raw_summoner_spell_name(display_name: str) -> str:
    if not display_name:
        # A snowball's names are all blank while its owner can dash to what it hit.
        return ""
    spell_id = SUMMONER_SPELL_IDS.get(display_name, display_name)
    return f"GeneratedTip_SummonerSpell_{spell_id}_DisplayName"


# What the game calls consumable: a Health Potion, a biscuit, a Control Ward, an elixir. A
# Refillable Potion (2031) is not, as it fills up again.
CONSUMABLE_ITEM_IDS: Final = frozenset({2003, 2010, 2055, 2138})


def player_payload(seed: PlayerSeed) -> dict[str, JsonValue]:
    return {
        "championName": seed.champion_name,
        "isBot": False,
        "isDead": seed.is_dead,
        "items": [
            {
                "canUse": False,
                "consumable": item_id in CONSUMABLE_ITEM_IDS,
                "count": 1,
                "displayName": display_name,
                "itemID": item_id,
                "price": price,
                "rawDescription": f"GeneratedTip_Item_{item_id}_Description",
                "rawDisplayName": f"Item_{item_id}_Name",
                "slot": slot,
            }
            for slot, (item_id, display_name, price) in enumerate(seed.items)
        ],
        "level": seed.level,
        "position": seed.position,
        "rawChampionName": f"game_character_displayname_{seed.champion_name}",
        "respawnTimer": seed.respawn_timer_seconds,
        "riotId": seed.riot_id,
        "riotIdGameName": seed.riot_id_game_name,
        "riotIdTagLine": seed.riot_id_tag_line,
        "runes": {
            "keystone": {
                "displayName": "Electrocute",
                "id": 8112,
                "rawDescription": "perk_tooltip_Electrocute",
                "rawDisplayName": "perk_displayname_Electrocute",
            },
            "primaryRuneTree": {
                "displayName": "Domination",
                "id": 8100,
                "rawDescription": "perkstyle_tooltip_7200",
                "rawDisplayName": "perkstyle_displayname_7200",
            },
            "secondaryRuneTree": {
                "displayName": "Sorcery",
                "id": 8200,
                "rawDescription": "perkstyle_tooltip_7202",
                "rawDisplayName": "perkstyle_displayname_7202",
            },
        },
        "scores": {
            "assists": 0,
            "creepScore": seed.creep_score,
            "deaths": seed.deaths,
            "kills": 0,
            "wardScore": 0.0,
        },
        "skinID": 0,
        "summonerName": seed.riot_id,
        "summonerSpells": {
            "summonerSpellOne": {
                "displayName": seed.summoner_spells[0],
                "rawDescription": "",
                "rawDisplayName": raw_summoner_spell_name(seed.summoner_spells[0]),
            },
            "summonerSpellTwo": {
                "displayName": seed.summoner_spells[1],
                "rawDescription": "",
                "rawDisplayName": raw_summoner_spell_name(seed.summoner_spells[1]),
            },
        },
        "team": seed.team,
    }


def all_game_data(
    game_time_seconds: float,
    events: list[dict[str, JsonValue]] | None = None,
    players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS,
    active_player_index: int = ACTIVE_PLAYER_INDEX,
    map_terrain: str = "Default",
    current_gold: float = 500.0,
    map_number: int = 11,
    game_mode: str = "CLASSIC",
) -> JsonValue:
    active_seed = players[active_player_index]
    return {
        "activePlayer": {
            "abilities": {
                key: {
                    "abilityLevel": 1,
                    "displayName": key,
                    "id": f"Ahri{key}",
                    "rawDescription": "",
                    "rawDisplayName": "",
                }
                for key in ("Q", "W", "E", "R")
            },
            "championStats": {
                "abilityHaste": 0.0,
                "abilityPower": 0.0,
                "armor": 21.0,
                "attackDamage": 53.0,
                "attackRange": 550.0,
                "attackSpeed": 0.668,
                "currentHealth": 590.0,
                "magicResist": 30.0,
                "maxHealth": 590.0,
                "moveSpeed": 330.0,
                "resourceType": "MANA",
                "resourceValue": 418.0,
            },
            "currentGold": current_gold,
            "fullRunes": {
                "generalRunes": [],
                "keystone": {},
                "primaryRuneTree": {},
                "secondaryRuneTree": {},
                "statRunes": [],
            },
            "level": active_seed.level,
            "riotId": active_seed.riot_id,
            "riotIdGameName": active_seed.riot_id_game_name,
            "riotIdTagLine": active_seed.riot_id_tag_line,
            "summonerName": active_seed.riot_id,
            "teamRelativeColors": True,
        },
        "allPlayers": [player_payload(seed) for seed in players],
        "events": {
            "Events": list[JsonValue](events if events is not None else [game_start_event()])
        },
        "gameData": {
            "gameMode": game_mode,
            "gameTime": game_time_seconds,
            "mapName": f"Map{map_number}",
            "mapNumber": map_number,
            "mapTerrain": map_terrain,
        },
    }


# What the game gives in the place of the Riot ID of a player it hides.
HIDDEN_RIOT_ID: Final[dict[str, JsonValue]] = {
    "riotId": "#",
    "riotIdGameName": "",
    "riotIdTagLine": "",
}


def named_as_the_game_names(
    payload: JsonValue, own_champion_names: tuple[str, ...] | None = None
) -> JsonValue:
    """An answer of `all_game_data`, its players named as most recorded games name them.

    The game hides every player but the one on this machine, and the friends in their party, behind
    their champion's name: their `riotId` is "#", and everyone's `summonerName`, the active
    player's too, is the name of the champion they play (a Practice Tool's bots bear a name of
    their own). This builds the common case, with nobody else's Riot ID shown. `own_champion_names`
    says who plays what, in the scoreboard's order, for an answer that shows a player in another
    form; left out, everyone plays what the answer shows.
    """
    assert isinstance(payload, dict)
    players, active_player = payload["allPlayers"], payload["activePlayer"]
    assert isinstance(players, list)
    assert isinstance(active_player, dict)
    named_players: list[JsonValue] = []
    named_active_player: dict[str, JsonValue] = dict(active_player)
    for place, player in enumerate(players):
        assert isinstance(player, dict)
        own_name = own_champion_names[place] if own_champion_names else player["championName"]
        if player["riotId"] == active_player["riotId"]:
            named_players.append({**player, "summonerName": own_name})
            named_active_player["summonerName"] = own_name
        else:
            named_players.append({**player, "summonerName": own_name, **HIDDEN_RIOT_ID})
    return {**payload, "allPlayers": named_players, "activePlayer": named_active_player}


GAME_ID: Final = 5123456789


# The client's champion ids, by the alias the game uses in `rawChampionName`.
CHAMPION_IDS: Final = {
    "Garen": 86,
    "LeeSin": 64,
    "Ahri": 103,
    "Jinx": 222,
    "Thresh": 412,
    "Darius": 122,
    "Vi": 254,
    "Zed": 238,
    "Caitlyn": 51,
    "Lux": 99,
}


def puuid_of(seed: PlayerSeed) -> str:
    return f"puuid-{seed.riot_id_game_name.lower().replace(' ', '-')}-0000"


def champion_summary() -> JsonValue:
    champions: list[JsonValue] = [{"id": -1, "name": "None", "alias": "None"}]
    champions.extend(
        {"id": champion_id, "name": alias, "alias": alias}
        for alias, champion_id in CHAMPION_IDS.items()
    )
    return champions


# The client's queue ids: solo queue, and the two ARAM queues of the recorded games' histories.
RANKED_SOLO_QUEUE_ID: Final = 420
ARAM_QUEUE_ID: Final = 450
ARAM_MAYHEM_QUEUE_ID: Final = 2400


def gameflow_session(
    phase: str = "InProgress",
    queue_id: int = RANKED_SOLO_QUEUE_ID,
    players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS,
) -> JsonValue:
    return {
        "phase": phase,
        "gameData": {
            "gameId": GAME_ID,
            "queue": {"id": queue_id},
            "teamOne": [
                {
                    "summonerName": seed.riot_id,
                    "puuid": puuid_of(seed),
                    "summonerId": 41000000 + index,
                    "championId": CHAMPION_IDS[seed.champion_name],
                }
                for index, seed in enumerate(players[:5])
            ],
            "teamTwo": [
                {
                    "summonerName": seed.riot_id,
                    "puuid": puuid_of(seed),
                    "summonerId": 42000000 + index,
                    "championId": CHAMPION_IDS[seed.champion_name],
                }
                for index, seed in enumerate(players[5:])
            ],
        },
    }


def ranked_stats(tier: str, division: str, league_points: int, wins: int, losses: int) -> JsonValue:
    solo_entry: dict[str, JsonValue] = {
        "queueType": "RANKED_SOLO_5x5",
        "tier": tier,
        "division": division,
        "leaguePoints": league_points,
        "wins": wins,
        "losses": losses,
        "isProvisional": False,
    }
    flex_entry: dict[str, JsonValue] = {
        "queueType": "RANKED_FLEX_SR",
        "tier": "",
        "division": "NA",
        "leaguePoints": 0,
        "wins": 0,
        "losses": 0,
        "isProvisional": False,
    }
    return {
        "queues": [solo_entry, flex_entry],
        "queueMap": {"RANKED_SOLO_5x5": solo_entry, "RANKED_FLEX_SR": flex_entry},
    }


# The summoner spells' ids in the match history.
FLASH_SPELL_ID: Final = 4
SMITE_SPELL_ID: Final = 11
IGNITE_SPELL_ID: Final = 14
# A team's players in the order the match history lists them, by the lane and role it gives them
# when it is right.
SEAT_BY_LANE_AND_ROLE: Final = {
    ("TOP", "SOLO"): 1,
    ("JUNGLE", "NONE"): 2,
    ("MIDDLE", "SOLO"): 3,
    ("BOTTOM", "CARRY"): 4,
    ("BOTTOM", "SUPPORT"): 5,
}


@dataclass(frozen=True)
class PastGame:
    """One game of a player's history: what they played, where, and whether they won."""

    champion_id: int
    lane: str
    role: str
    is_win: bool
    map_id: int = 11
    duration_seconds: int = 1800
    item_ids: tuple[int, ...] = ()
    creep_score: int = 0
    team_id: int = 100
    queue_id: int = RANKED_SOLO_QUEUE_ID
    # The player's place in their team, 1 to 5; None for the one their lane and role go with.
    seat: int | None = None
    # None for Smite and Flash in the jungle's place, Ignite and Flash elsewhere.
    spell_ids: tuple[int, int] | None = None

    @property
    def seat_in_team(self) -> int:
        """The player's place in their team, in the order the match history lists it."""
        return self.seat or SEAT_BY_LANE_AND_ROLE.get((self.lane, self.role), 1)

    @property
    def participant_id(self) -> int:
        """The player's participant id: 1 to 5 in the blue team, 6 to 10 in the red."""
        return self.seat_in_team + (5 if self.team_id == 200 else 0)

    @property
    def spells(self) -> tuple[int, int]:
        """The player's two summoner spells, by the match history's ids."""
        own_spell = SMITE_SPELL_ID if self.seat_in_team == 2 else IGNITE_SPELL_ID
        return self.spell_ids or (FLASH_SPELL_ID, own_spell)


def match_history(
    puuid: str, past_games: list[PastGame], first_game_id: int | None = None
) -> JsonValue:
    """A player's recent games, newest first; their ids count up from `first_game_id`."""
    return {
        "accountId": 9000001,
        "platformId": "NA1",
        "games": {
            "gameCount": len(past_games),
            "games": [
                {
                    "gameId": past_game_id(index, first_game_id),
                    "gameCreation": 1790000000000 - index * 3600000,
                    "gameDuration": past_game.duration_seconds,
                    "gameMode": "CLASSIC",
                    "mapId": past_game.map_id,
                    "queueId": past_game.queue_id,
                    "participantIdentities": [
                        {
                            "participantId": past_game.participant_id,
                            "player": {"puuid": puuid, "accountId": 9000001},
                        }
                    ],
                    "participants": [
                        {
                            "participantId": past_game.participant_id,
                            "spell1Id": past_game.spells[0],
                            "spell2Id": past_game.spells[1],
                            "championId": past_game.champion_id,
                            "teamId": past_game.team_id,
                            "stats": {
                                "win": past_game.is_win,
                                "kills": 5,
                                "deaths": 3,
                                "totalMinionsKilled": past_game.creep_score,
                                "neutralMinionsKilled": 0,
                                **{
                                    f"item{slot}": item_id
                                    for slot, item_id in enumerate(past_game.item_ids)
                                },
                            },
                            "timeline": {"lane": past_game.lane, "role": past_game.role},
                        }
                    ],
                }
                for index, past_game in enumerate(past_games)
            ],
        },
    }


FIRST_PAST_GAME_ID: Final = 5000000000


def past_game_id(index: int, first_game_id: int | None = None) -> int:
    """The id `match_history` gives a player's past game, by its place in their history."""
    return (first_game_id if first_game_id is not None else FIRST_PAST_GAME_ID) + index


def ten_minute_timeline(creep_score: int, gold: int, participant_id: int = 3) -> JsonValue:
    """A past game's timeline with a participant's creep score and gold at 10:00.

    The third participant is the blue team's mid laner.
    """
    return {
        "frames": [
            {"timestamp": 0, "participantFrames": {}},
            {
                "timestamp": 600_025,
                "participantFrames": {
                    str(participant_id): {
                        "participantId": participant_id,
                        "minionsKilled": creep_score - 4,
                        "jungleMinionsKilled": 4,
                        "totalGold": gold,
                        "currentGold": 250,
                    }
                },
            },
        ]
    }


# The blue team's jungler and the red team's, in a queue that gives each player their position.
JUNGLER_PARTICIPANT_IDS: Final = (2, 7)


def jungle_start_timeline(
    x_position: float,
    y_position: float,
    four_minute_position: tuple[float, float] | None = None,
) -> JsonValue:
    """A past game's timeline that places both junglers at a point at 1:00, and one at 4:00."""
    frames: list[JsonValue] = [
        {"timestamp": 0, "participantFrames": {}},
        {
            "timestamp": 60_000,
            "participantFrames": {
                str(jungler_id): {
                    "participantId": jungler_id,
                    "position": {"x": round(x_position), "y": round(y_position)},
                }
                for jungler_id in JUNGLER_PARTICIPANT_IDS
            },
        },
    ]
    if four_minute_position is not None:
        frames.append(
            {
                "timestamp": 240_000,
                "participantFrames": {
                    str(jungler_id): {
                        "participantId": jungler_id,
                        "position": {
                            "x": round(four_minute_position[0]),
                            "y": round(four_minute_position[1]),
                        },
                    }
                    for jungler_id in JUNGLER_PARTICIPANT_IDS
                },
            }
        )
    return {"frames": frames}


def baron_kill_event(event_id: int, event_time: float, killer_name: str) -> dict[str, JsonValue]:
    return {
        "EventID": event_id,
        "EventName": "BaronKill",
        "EventTime": event_time,
        "Stolen": "False",
        "KillerName": killer_name,
        "Assisters": [],
    }


def herald_kill_event(event_id: int, event_time: float, killer_name: str) -> dict[str, JsonValue]:
    return {
        "EventID": event_id,
        "EventName": "HeraldKill",
        "EventTime": event_time,
        "Stolen": "False",
        "KillerName": killer_name,
        "Assisters": [],
    }


def voidgrub_kill_event(event_id: int, event_time: float, killer_name: str) -> dict[str, JsonValue]:
    # One "HordeKill" for each of the three Voidgrubs, as the recorded Draft Pick games send it.
    return {
        "EventID": event_id,
        "EventName": "HordeKill",
        "EventTime": event_time,
        "Stolen": "False",
        "KillerName": killer_name,
        "Assisters": [],
    }


def inhibitor_killed_event(
    event_id: int, event_time: float, inhibitor_name: str, killer_name: str
) -> dict[str, JsonValue]:
    return {
        "EventID": event_id,
        "EventName": "InhibKilled",
        "EventTime": event_time,
        "InhibKilled": inhibitor_name,
        "KillerName": killer_name,
        "Assisters": [],
    }


def inhibitor_respawned_event(
    event_id: int, event_time: float, inhibitor_name: str
) -> dict[str, JsonValue]:
    return {
        "EventID": event_id,
        "EventName": "InhibRespawned",
        "EventTime": event_time,
        "InhibRespawned": inhibitor_name,
    }


def inhibitor_respawning_soon_event(
    event_id: int, event_time: float, inhibitor_name: str
) -> dict[str, JsonValue]:
    return {
        "EventID": event_id,
        "EventName": "InhibRespawningSoon",
        "EventTime": event_time,
        "InhibRespawningSoon": inhibitor_name,
    }


def turret_killed_event(
    event_id: int,
    event_time: float,
    turret_name: str,
    killer_name: str,
    assisters: list[str] | None = None,
) -> dict[str, JsonValue]:
    return {
        "EventID": event_id,
        "EventName": "TurretKilled",
        "EventTime": event_time,
        "TurretKilled": turret_name,
        "KillerName": killer_name,
        "Assisters": list[JsonValue](assisters or []),
    }


def loading_screen_answer(map_number: int = 12, game_mode: str = "KIWI") -> JsonValue:
    """The game's first answer on the loading screen, as the owner's ARAM of 2026-10-29 18:07 gave
    it: no players yet, and an error in place of the player on this machine."""
    return {
        "activePlayer": {"error": "Spectator mode doesn't currently support this feature"},
        "allPlayers": [],
        "events": {"Events": []},
        "gameData": {
            "gameMode": game_mode,
            "gameTime": 0.0,
            "mapName": f"Map{map_number}",
            "mapNumber": map_number,
            "mapTerrain": "Default",
        },
    }
