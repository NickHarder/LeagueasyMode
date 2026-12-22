"""What must hold in every standard game on the Rift, whatever the estimators make of it.

The audit of 2026-12-22 found three ways the engine contradicted the game itself, none of which
a test caught, because each test built the game it expected:

- an epic monster killed while its timer said it had not spawned, or was respawning (Swiftplay's
  rules, E4), or still alive long after it died (the Voidgrubs, E10);
- a scoreboard champion whose alias the patch does not know (`Character_<Alias>_Name`, E5);
- a jungler paid at the lane's rate once Smite is renamed (E1).

These hold the engine to all three at once. The feeds below are the monsters' kills of the three
full Draft Pick and Ranked games among the owner's recordings, by event name, time and dragon
type, which is all of them this needs; who killed each is made up (the teams take turns). When
the recordings themselves are at hand, every one of them is replayed too: point
`LEAGUEASYMODE_RECORDED_GAMES_DIRECTORY` at them, or keep the recordings' repository beside this
one. Without them that test is skipped.
"""

import dataclasses
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import (
    CHAMPION_IDS,
    DEFAULT_PLAYERS,
    PlayerSeed,
    all_game_data,
    game_start_event,
)
from leagueasymode.engine import compute_overlay_state
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.gold import creep_kind_of
from leagueasymode.overlay_state import OverlayState
from leagueasymode.recording.reader import iter_game_frames

OBJECTIVE_BY_KILL_EVENT: Final = {
    "DragonKill": "dragon",
    "HordeKill": "voidgrubs",
    "HeraldKill": "rift_herald",
    "BaronKill": "baron",
}
# Each game's monster kills: the event's name, its time in game seconds, and a dragon's type.
RECORDED_MONSTER_KILLS: Final[dict[str, tuple[tuple[str, float, str], ...]]] = {
    "2026-10-29T20-04-25Z": (
        ("DragonKill", 441.6, "Water"),
        ("HordeKill", 528.0, ""),
        ("HordeKill", 540.8, ""),
        ("HordeKill", 548.3, ""),
        ("DragonKill", 889.5, "Earth"),
        ("HeraldKill", 1021.6, ""),
        ("DragonKill", 1215.9, "Chemtech"),
        ("BaronKill", 1355.2, ""),
        ("DragonKill", 1544.0, "Chemtech"),
        ("DragonKill", 1848.2, "Chemtech"),
        ("BaronKill", 1900.3, ""),
    ),
    "2026-11-14T21-50-10Z": (
        ("DragonKill", 414.6, "Water"),
        ("HordeKill", 515.8, ""),
        ("HordeKill", 522.4, ""),
        ("HordeKill", 524.3, ""),
        ("DragonKill", 892.6, "Earth"),
        ("HeraldKill", 964.0, ""),
        ("DragonKill", 1229.9, "Air"),
    ),
    "2026-11-14T22-36-25Z": (
        ("DragonKill", 346.6, "Air"),
        ("HordeKill", 515.6, ""),
        ("HordeKill", 522.3, ""),
        ("HordeKill", 532.4, ""),
        ("DragonKill", 721.3, "Earth"),
        ("HeraldKill", 988.1, ""),
        ("DragonKill", 1049.5, "Water"),
        ("DragonKill", 1421.2, "Water"),
        ("BaronKill", 1472.9, ""),
    ),
}
# Smite under each name the recordings give it, in the order a jungler's pet takes them.
SMITE_SPELL_IDS_THROUGH_A_GAME: Final = (
    "SummonerSmite",
    "S5_SummonerSmitePlayerGanker",
    "SummonerSmiteAvatarOffensive",
    "SummonerSmiteAvatarDefensive",
    "SummonerSmiteAvatarUtility",
)
JUNGLER_CHAMPION_NAMES: Final = frozenset({"LeeSin", "Vi"})
# The state is read this long before each kill: what the overlay showed as the monster died.
BEFORE_THE_KILL_SECONDS: Final = 1.0
# A recorded game's players are read this often: every answer of 47 games takes a minute.
READ_THE_PLAYERS_EVERY_SECONDS: Final = 5.0
RECORDED_GAMES_VARIABLE: Final = "LEAGUEASYMODE_RECORDED_GAMES_DIRECTORY"
RECORDED_GAMES_BESIDE_THE_REPOSITORY: Final = (
    Path(__file__).parents[2] / "LeagueasyMode-recordings" / "games"
)


def status_of(state: OverlayState, objective: str) -> str | None:
    """What the overlay says of a monster: None when it shows no timer for it."""
    if objective == "dragon":
        # A dragon's kill is of the dragon the timer names, never of an Elder Dragon to come.
        if state.dragon is None or state.dragon.objective != "dragon":
            return None
        return state.dragon.status
    return next((timer.status for timer in state.objectives if timer.objective == objective), None)


def monster_feed(kills: tuple[tuple[str, float, str], ...]) -> list[dict[str, JsonValue]]:
    """The game's feed with every kill; the teams take turns at each kind of monster, so that
    neither has four dragons, as in none of the three games (no Elder Dragon died in them)."""
    feed = [game_start_event()]
    kill_count_by_event_name: dict[str, int] = {}
    for event_id, (event_name, event_time_seconds, dragon_type) in enumerate(kills, start=1):
        kill_count = kill_count_by_event_name.get(event_name, 0)
        kill_count_by_event_name[event_name] = kill_count + 1
        event: dict[str, JsonValue] = {
            "EventID": event_id,
            "EventName": event_name,
            "EventTime": event_time_seconds,
            "KillerName": DEFAULT_PLAYERS[1 if kill_count % 2 else 6].riot_id_game_name,
            "Assisters": [],
            "Stolen": "False",
        }
        if dragon_type:
            event["DragonType"] = dragon_type
        feed.append(event)
    return feed


def players_with_smite(smite_spell_id: str) -> tuple[PlayerSeed, ...]:
    return tuple(
        dataclasses.replace(seed, summoner_spells=("Flash", smite_spell_id))
        if seed.champion_name in JUNGLER_CHAMPION_NAMES
        else seed
        for seed in DEFAULT_PLAYERS
    )


@pytest.mark.parametrize("game_name", sorted(RECORDED_MONSTER_KILLS))
def test_no_monster_dies_while_its_timer_says_it_is_not_there(game_name: str) -> None:
    kills = RECORDED_MONSTER_KILLS[game_name]
    feed = monster_feed(kills)
    for index, (event_name, event_time_seconds, _) in enumerate(kills):
        smite_spell_id = SMITE_SPELL_IDS_THROUGH_A_GAME[index % len(SMITE_SPELL_IDS_THROUGH_A_GAME)]
        payload = all_game_data(
            event_time_seconds - BEFORE_THE_KILL_SECONDS,
            feed[: index + 1],
            players=players_with_smite(smite_spell_id),
        )
        state = compute_overlay_state(payload)
        objective = OBJECTIVE_BY_KILL_EVENT[event_name]
        assert status_of(state, objective) == "alive", (
            f"{game_name}: {event_name} at {event_time_seconds} s, while the overlay said "
            f"{status_of(state, objective)}"
        )
        snapshot = GameSnapshot.model_validate(payload)
        assert {player.champion_name: creep_kind_of(player) for player in snapshot.players} == {
            seed.champion_name: "jungle" if seed.champion_name in JUNGLER_CHAMPION_NAMES else "lane"
            for seed in DEFAULT_PLAYERS
        }


def test_the_voidgrubs_are_gone_once_the_third_has_died() -> None:
    for game_name, kills in RECORDED_MONSTER_KILLS.items():
        third_voidgrub_index = [
            index for index, (event_name, _, _) in enumerate(kills) if event_name == "HordeKill"
        ][2]
        feed = monster_feed(kills)
        died_at_seconds = kills[third_voidgrub_index][1]
        state = compute_overlay_state(
            all_game_data(died_at_seconds + 1.0, feed[: third_voidgrub_index + 2])
        )
        assert status_of(state, "voidgrubs") == "gone", game_name


@pytest.mark.parametrize(
    "raw_champion_name_form", ["game_character_displayname_{alias}", "Character_{alias}_Name"]
)
def test_every_scoreboard_champion_is_one_the_patch_knows(raw_champion_name_form: str) -> None:
    payload = all_game_data(600.0)
    assert isinstance(payload, dict)
    player_payloads = payload["allPlayers"]
    assert isinstance(player_payloads, list)
    for player_payload in player_payloads:
        assert isinstance(player_payload, dict)
        alias = str(player_payload["championName"])
        player_payload["rawChampionName"] = raw_champion_name_form.format(alias=alias)
        # As in a client not in English, where the shown name is no alias.
        player_payload["championName"] = f"{alias} in another language"
    snapshot = GameSnapshot.model_validate(payload)
    patch_stats = fixture_patch_stats()
    aliases = [player.champion_alias() for player in snapshot.players]
    assert aliases == [seed.champion_name for seed in DEFAULT_PLAYERS]
    assert set(aliases) <= set(CHAMPION_IDS)
    assert [
        alias for alias in aliases if alias.casefold() not in patch_stats.champions_by_key
    ] == []
    state = compute_overlay_state(payload, patch_stats=patch_stats)
    assert [card.champion_name for card in state.players if card.combat_stats is None] == []


def recorded_games() -> list[Path]:
    directory = Path(
        os.environ.get(RECORDED_GAMES_VARIABLE) or RECORDED_GAMES_BESIDE_THE_REPOSITORY
    )
    return sorted(directory.glob("*.jsonl.xz"))


def answers_of(recording_path: Path) -> Iterator[dict[str, JsonValue]]:
    for frame in iter_game_frames(recording_path):
        if isinstance(frame.payload, dict) and "gameData" in frame.payload:
            yield frame.payload


def events_of(payload: dict[str, JsonValue]) -> list[dict[str, JsonValue]]:
    events = payload.get("events")
    listed = events.get("Events") if isinstance(events, dict) else None
    return (
        [event for event in listed if isinstance(event, dict)] if isinstance(listed, list) else []
    )


def game_time_of(payload: dict[str, JsonValue]) -> float:
    game_data = payload["gameData"]
    game_time_seconds = game_data.get("gameTime") if isinstance(game_data, dict) else None
    return float(game_time_seconds) if isinstance(game_time_seconds, int | float) else 0.0


def broken_invariants_of(recording_path: Path) -> list[str]:
    """Each way one recorded game contradicts what the engine made of it, in words.

    Not whether its champions are ones the patch knows: the recordings' copies of the client's
    champion summary name each alias "Player N", so that is held on built games alone.
    """
    broken: set[str] = set()
    jungler_names: set[tuple[int, str, str]] = set()
    last_payload: dict[str, JsonValue] | None = None
    seen_event_count = 0
    players_read_at_seconds = -READ_THE_PLAYERS_EVERY_SECONDS
    for payload in answers_of(recording_path):
        game_time_seconds = game_time_of(payload)
        if abs(game_time_seconds - players_read_at_seconds) >= READ_THE_PLAYERS_EVERY_SECONDS:
            players_read_at_seconds = game_time_seconds
            for place, player in enumerate(GameSnapshot.model_validate(payload).players):
                # Not by name: an anonymized recording may give two players the same one.
                name = (place, player.team, player.champion_name)
                if creep_kind_of(player) == "jungle":
                    jungler_names.add(name)
                elif name in jungler_names:
                    broken.add(f"{player.champion_name} had Smite, and is paid as a laner later")
        events = events_of(payload)
        new_kills = [
            event
            for event in events[seen_event_count:]
            if event.get("EventName") in OBJECTIVE_BY_KILL_EVENT
        ]
        seen_event_count = len(events)
        # Off the standard Rift (Swiftplay, the Howling Abyss) the overlay shows no timer.
        if (
            new_kills
            and last_payload is not None
            and GameSnapshot.model_validate(last_payload).game_data.has_standard_rift_objectives
        ):
            state_before = compute_overlay_state(last_payload)
            for kill in new_kills:
                objective = OBJECTIVE_BY_KILL_EVENT[str(kill["EventName"])]
                status = status_of(state_before, objective)
                if status != "alive":
                    broken.add(
                        f"{kill['EventName']} at {kill['EventTime']} s, while the overlay said "
                        f"{status}"
                    )
        last_payload = payload
    return sorted(broken)


def test_the_owners_recorded_games_break_none_of_it() -> None:
    recordings = recorded_games()
    if not recordings:
        pytest.skip(f"no recorded games: set {RECORDED_GAMES_VARIABLE} to their directory")
    broken = {
        recording.name: broken_invariants
        for recording in recordings
        if (broken_invariants := broken_invariants_of(recording))
    }
    assert broken == {}
