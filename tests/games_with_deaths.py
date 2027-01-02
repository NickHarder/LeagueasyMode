"""Invented games told by when each champion died and was back, as the game's answers say it."""

import dataclasses
from collections.abc import Mapping, Sequence
from typing import Final

from pydantic import JsonValue

from game_payloads import (
    DEFAULT_PLAYERS,
    PlayerSeed,
    all_game_data,
    champion_kill_event,
    game_start_event,
)

HOWLING_ABYSS: Final = 12
# As often as the app asks the game.
ANSWER_STEP_SECONDS: Final = 0.5

# When someone died and when they are back, in game seconds.
type Downtimes = Sequence[tuple[float, float]]

# Ahri, the player here, dies twice while Garen is down, and once while nobody is.
TWICE_OUTNUMBERED: Final[dict[str, Downtimes]] = {
    "Ahri": [(20.0, 30.0), (50.0, 60.0), (90.0, 100.0)],
    "Garen": [(15.0, 55.0)],
}

# Darius, Vi and Zed die in two seconds: five against two from 0:22, and even again at 0:52. Then
# all five of Ahri's team die within seven seconds of when that lead's time was up, 0:47.
THREE_DOWN: Final[dict[str, Downtimes]] = {
    "Darius": [(20.0, 50.0)],
    "Vi": [(21.0, 51.0)],
    "Zed": [(22.0, 52.0)],
}
FIVE_FALL: Final[dict[str, Downtimes]] = {
    "Garen": [(49.0, 69.0)],
    "LeeSin": [(51.0, 71.0)],
    "Ahri": [(52.5, 72.5)],
    "Jinx": [(53.0, 73.0)],
    "Thresh": [(54.0, 74.0)],
}


def seed_at(seed: PlayerSeed, downtimes: Downtimes, game_time_seconds: float) -> PlayerSeed:
    """The player's line of the scoreboard at one moment."""
    respawn_timer_seconds = max(
        (
            back_at - game_time_seconds
            for died_at, back_at in downtimes
            if died_at <= game_time_seconds < back_at
        ),
        default=0.0,
    )
    return dataclasses.replace(
        seed,
        is_dead=respawn_timer_seconds > 0,
        respawn_timer_seconds=respawn_timer_seconds,
        deaths=sum(1 for died_at, _back_at in downtimes if died_at <= game_time_seconds),
    )


def kill_feed(
    downtimes_by_champion: Mapping[str, Downtimes],
    players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS,
) -> list[dict[str, JsonValue]]:
    """Each death as the feed has it, oldest first, the killer a tower's."""
    name_by_champion = {seed.champion_name: seed.riot_id_game_name for seed in players}
    deaths = sorted(
        (died_at, name_by_champion[champion])
        for champion, downtimes in downtimes_by_champion.items()
        for died_at, _back_at in downtimes
    )
    return [
        champion_kill_event(number, died_at, "Turret_TChaos_L1_P3_1_0", victim_name, [])
        for number, (died_at, victim_name) in enumerate(deaths, start=1)
    ]


def answer_at(
    game_time_seconds: float,
    downtimes_by_champion: Mapping[str, Downtimes],
    *,
    map_number: int = HOWLING_ABYSS,
    players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS,
    other_events: Sequence[dict[str, JsonValue]] = (),
) -> JsonValue:
    """The game's whole answer at one moment."""
    events = sorted(
        [*kill_feed(downtimes_by_champion, players), *other_events],
        key=lambda event: float(str(event["EventTime"])),
    )
    return all_game_data(
        game_time_seconds,
        [
            game_start_event(),
            *(event for event in events if float(str(event["EventTime"])) <= game_time_seconds),
        ],
        players=tuple(
            seed_at(seed, downtimes_by_champion.get(seed.champion_name, ()), game_time_seconds)
            for seed in players
        ),
        map_number=map_number,
        game_mode="KIWI" if map_number == HOWLING_ABYSS else "CLASSIC",
    )


def answers_until(
    end_seconds: float,
    downtimes_by_champion: Mapping[str, Downtimes],
    *,
    start_seconds: float = 0.0,
    map_number: int = HOWLING_ABYSS,
    players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS,
    other_events: Sequence[dict[str, JsonValue]] = (),
) -> list[JsonValue]:
    """Every answer of a game, half a second apart."""
    answer_count = int((end_seconds - start_seconds) / ANSWER_STEP_SECONDS) + 1
    return [
        answer_at(
            start_seconds + number * ANSWER_STEP_SECONDS,
            downtimes_by_champion,
            map_number=map_number,
            players=players,
            other_events=other_events,
        )
        for number in range(answer_count)
    ]
