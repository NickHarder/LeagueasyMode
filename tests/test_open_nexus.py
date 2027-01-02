"""When a nexus on the Rift can be hit, and until when, from the kill feed."""

from typing import Final

import pytest
from pydantic import JsonValue

from game_payloads import (
    DEFAULT_PLAYERS,
    all_game_data,
    game_start_event,
    inhibitor_killed_event,
    inhibitor_respawned_event,
    turret_killed_event,
)
from leagueasymode.engine import compute_overlay_state
from leagueasymode.overlay_state import OpenNexus

ALLY: Final = DEFAULT_PLAYERS[0].riot_id_game_name
ENEMY: Final = DEFAULT_PLAYERS[6].riot_id_game_name
THEIR_TOP_INHIBITOR: Final = "Inhib_TChaos_L2_P1_2432143522_0"
THEIR_MID_INHIBITOR: Final = "Inhib_TChaos_L1_P1_2432143523_0"

type FeedEntry = dict[str, JsonValue]


def their_nexus_turret(event_id: int, event_time: float, place: int) -> FeedEntry:
    return turret_killed_event(event_id, event_time, f"Turret_TChaos_L1_P{place}_35{place}_0", ALLY)


def our_nexus_turret(event_id: int, event_time: float, place: int) -> FeedEntry:
    return turret_killed_event(
        event_id, event_time, f"Turret_TOrder_L1_P{place}_41{place}_0", ENEMY
    )


def open_at(
    game_time_seconds: float,
    *events: FeedEntry,
    map_number: int = 11,
    game_mode: str = "CLASSIC",
) -> list[OpenNexus]:
    return compute_overlay_state(
        all_game_data(
            game_time_seconds,
            [game_start_event(), *events],
            map_number=map_number,
            game_mode=game_mode,
        )
    ).open_nexuses


# The enemy's top inhibitor at 30:00, then both nexus turrets.
THEIR_NEXUS_OPENS: Final = (
    inhibitor_killed_event(1, 1800.0, THEIR_TOP_INHIBITOR, ALLY),
    their_nexus_turret(2, 1830.0, 4),
    their_nexus_turret(3, 1849.0, 5),
)


def test_the_enemy_nexus_is_open_until_its_first_turret_is_back() -> None:
    # The turret that fell at 30:30 stands again at 33:30.
    assert open_at(1850.0, *THEIR_NEXUS_OPENS) == [
        OpenNexus(side="enemy", closes_at_game_time_seconds=2010.0)
    ]
    assert open_at(2009.0, *THEIR_NEXUS_OPENS) != []
    assert open_at(2010.0, *THEIR_NEXUS_OPENS) == []


def test_it_is_not_open_while_a_turret_or_every_inhibitor_stands() -> None:
    inhibitor, first_turret, second_turret = THEIR_NEXUS_OPENS
    assert open_at(1850.0, inhibitor, first_turret) == []
    assert open_at(1850.0, first_turret, second_turret) == []


def test_it_closes_sooner_when_the_last_inhibitor_is_back_first() -> None:
    # The inhibitor of 27:00 is back at 32:00, before the turrets.
    older_inhibitor = inhibitor_killed_event(1, 1620.0, THEIR_TOP_INHIBITOR, ALLY)
    _, *turrets = THEIR_NEXUS_OPENS
    assert open_at(1850.0, older_inhibitor, *turrets) == [
        OpenNexus(side="enemy", closes_at_game_time_seconds=1920.0)
    ]
    # With a second one down longer, the turrets decide again.
    newer_inhibitor = inhibitor_killed_event(4, 1849.5, THEIR_MID_INHIBITOR, ALLY)
    assert open_at(1850.0, older_inhibitor, *turrets, newer_inhibitor) == [
        OpenNexus(side="enemy", closes_at_game_time_seconds=2010.0)
    ]
    # And the feed can say that it is back.
    assert (
        open_at(
            1930.0,
            older_inhibitor,
            *turrets,
            inhibitor_respawned_event(5, 1920.0, THEIR_TOP_INHIBITOR),
        )
        == []
    )


def test_a_turret_that_came_back_has_to_fall_again() -> None:
    inhibitor, first_turret, _ = THEIR_NEXUS_OPENS
    other_turret_later = their_nexus_turret(3, 2020.0, 5)
    newer_inhibitor = inhibitor_killed_event(4, 2015.0, THEIR_MID_INHIBITOR, ALLY)
    # The first stood again at 33:30, ten seconds before the other fell.
    assert open_at(2025.0, inhibitor, first_turret, newer_inhibitor, other_turret_later) == []
    first_turret_again = their_nexus_turret(5, 2030.0, 4)
    assert open_at(
        2031.0, inhibitor, first_turret, newer_inhibitor, other_turret_later, first_turret_again
    ) == [OpenNexus(side="enemy", closes_at_game_time_seconds=2200.0)]


def test_your_own_nexus_is_told_apart() -> None:
    our_inhibitor = inhibitor_killed_event(1, 1800.0, "Inhib_TOrder_L0_P1_2432143524_0", ENEMY)
    our_turrets = (our_nexus_turret(2, 1810.0, 4), our_nexus_turret(3, 1820.0, 5))
    assert open_at(1821.0, our_inhibitor, *our_turrets) == [
        OpenNexus(side="ally", closes_at_game_time_seconds=1990.0)
    ]


@pytest.mark.parametrize(
    ("map_number", "game_mode"), [(12, "ARAM"), (12, "KIWI"), (11, "SWIFTPLAY")]
)
def test_only_the_standard_rift_has_this_rule(map_number: int, game_mode: str) -> None:
    assert open_at(1850.0, *THEIR_NEXUS_OPENS, map_number=map_number, game_mode=game_mode) == []
