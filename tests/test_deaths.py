"""Your deaths, followed over a game's answers: how long, and how many were alive on each side.

You are Ahri, with Garen, Lee Sin, Jinx and Thresh; against you Darius, Vi, Zed, Caitlyn and Lux.
"""

import dataclasses
from collections.abc import Mapping, Sequence

import pytest
from pydantic import JsonValue

from game_payloads import DEFAULT_PLAYERS, all_game_data
from games_with_deaths import Downtimes, answers_until
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.deaths import DeathFollower, FollowedDeath


def followed(answers: Sequence[JsonValue]) -> list[FollowedDeath] | None:
    follower = DeathFollower()
    for answer in answers:
        follower.update(GameSnapshot.model_validate(answer))
    return follower.your_deaths()


def deaths_in(
    downtimes_by_champion: Mapping[str, Downtimes], end_seconds: float = 100.0
) -> list[FollowedDeath]:
    deaths = followed(answers_until(end_seconds, downtimes_by_champion))
    assert deaths is not None
    return deaths


def test_a_death_runs_from_the_kill_to_the_respawn() -> None:
    # The kill is the feed's, between two answers; the respawn is what the timer says.
    assert deaths_in({"Ahri": [(20.2, 31.7), (60.0, 75.0)]}) == [
        FollowedDeath(died_at_seconds=20.2, back_at_seconds=31.7, ally_count=5, enemy_count=5),
        FollowedDeath(died_at_seconds=60.0, back_at_seconds=75.0, ally_count=5, enemy_count=5),
    ]


def test_a_death_the_game_ends_in_lasts_until_its_end() -> None:
    (death,) = deaths_in({"Ahri": [(90.0, 130.0)]})
    assert (death.died_at_seconds, death.back_at_seconds) == (90.0, 100.0)


def test_who_was_alive_counts_you_and_says_since_when_you_were_fewer() -> None:
    # Garen dies at 0:40, Zed at 0:42 and Jinx at 0:45: even again for three seconds.
    (death,) = deaths_in(
        {
            "Garen": [(40.0, 70.0)],
            "Zed": [(42.0, 72.0)],
            "Jinx": [(45.0, 75.0)],
            "Ahri": [(52.0, 80.0)],
        }
    )
    assert (death.ally_count, death.enemy_count) == (3, 4)
    assert death.outnumbered_seconds == pytest.approx(7.0)
    assert death.is_outnumbered
    assert not death.has_come_back_to_it


@pytest.mark.parametrize("fallen", [{}, {"Zed": [(40.0, 70.0)]}])
def test_a_death_while_even_or_ahead_is_not_outnumbered(
    fallen: dict[str, Downtimes],
) -> None:
    (death,) = deaths_in({**fallen, "Ahri": [(50.0, 60.0)]})
    assert not death.is_outnumbered
    assert death.outnumbered_seconds is None


def test_coming_back_to_a_team_that_is_fewer_counts_from_your_return() -> None:
    # Garen and Jinx are down from before you are back until after you die again.
    deaths = deaths_in(
        {"Ahri": [(10.0, 30.0), (51.0, 70.0)], "Garen": [(20.0, 60.0)], "Jinx": [(25.0, 65.0)]}
    )
    assert deaths[1].outnumbered_seconds == pytest.approx(21.0)
    assert deaths[1].has_come_back_to_it
    assert (deaths[1].ally_count, deaths[1].enemy_count) == (3, 5)


def test_a_teammate_who_dies_with_you_was_alive() -> None:
    (death,) = deaths_in({"Ahri": [(50.0, 60.0)], "Garen": [(50.0, 62.0)]})
    assert (death.ally_count, death.enemy_count) == (5, 5)


def test_a_respawn_timer_that_runs_is_a_death_whatever_the_champion_still_does() -> None:
    # Karthus casts for seven seconds after he dies, and Sion and Kog'Maw walk on. League says "not
    # dead" meanwhile, though the kill is in the feed and the timer runs: one of the three was in
    # 15 of the 48 recorded games.
    answers = answers_until(60.0, {"Ahri": [(20.0, 40.0)], "Garen": [(15.0, 35.0)]})
    for answer in answers:
        assert isinstance(answer, dict)
        assert isinstance(answer["allPlayers"], list)
        for player in answer["allPlayers"]:
            assert isinstance(player, dict)
            player["isDead"] = False
    deaths = followed(answers)
    assert deaths is not None
    (death,) = deaths
    assert (death.died_at_seconds, death.back_at_seconds) == (20.0, 40.0)
    assert (death.ally_count, death.enemy_count) == (4, 5)


def test_a_kill_the_feed_names_nobody_for_is_told_by_the_answer() -> None:
    answers = answers_until(60.0, {"Ahri": [(20.2, 40.0)]})
    for answer in answers:
        assert isinstance(answer, dict)
        answer["events"] = {"Events": []}
    deaths = followed(answers)
    assert deaths is not None
    assert [death.died_at_seconds for death in deaths] == [20.5]


def test_a_revive_ends_a_death_before_its_timer() -> None:
    answers = [
        *answers_until(30.0, {"Ahri": [(20.0, 60.0)]}),
        *answers_until(50.0, {"Ahri": [(20.0, 30.5)]}, start_seconds=30.5),
    ]
    deaths = followed(answers)
    assert deaths is not None
    assert [(death.died_at_seconds, death.back_at_seconds) for death in deaths] == [(20.0, 30.5)]


def test_deaths_nobody_followed_are_not_told_in_part() -> None:
    # The app was started at 1:00, after the first of two deaths: the scoreboard counts both.
    downtimes: dict[str, Downtimes] = {"Ahri": [(20.0, 30.0), (70.0, 80.0)]}
    assert followed(answers_until(100.0, downtimes, start_seconds=60.0)) is None


def test_a_game_taken_up_during_a_death_knows_it_from_the_feed() -> None:
    (death,) = followed(answers_until(60.0, {"Ahri": [(20.0, 40.0)]}, start_seconds=30.0)) or []
    assert (death.died_at_seconds, death.back_at_seconds) == (20.0, 40.0)


def test_only_a_game_of_two_teams_off_the_rift_is_told() -> None:
    downtimes: dict[str, Downtimes] = {"Ahri": [(20.0, 30.0)]}
    assert followed(answers_until(40.0, downtimes, map_number=11)) is None
    # Arena's teams are of two or three, and the game lists more than five to a side.
    arena_players = tuple(
        dataclasses.replace(seed, riot_id_game_name=f"{seed.riot_id_game_name} {copy}")
        for copy in range(2)
        for seed in DEFAULT_PLAYERS
    )
    assert followed(answers_until(40.0, {}, map_number=30, players=arena_players)) is None


def test_no_answer_and_an_answer_that_names_nobody_say_nothing() -> None:
    assert followed([]) is None
    loading_screen = all_game_data(0.0, map_number=12)
    assert isinstance(loading_screen, dict)
    nobody = {**loading_screen, "allPlayers": []}
    assert followed([nobody]) is None
    # Nor does the loading screen's answer undo what the next ones say.
    deaths = followed([nobody, *answers_until(40.0, {"Ahri": [(20.0, 30.0)]})])
    assert deaths is not None
    assert len(deaths) == 1


def test_a_spectated_game_has_no_deaths_of_yours() -> None:
    answers = answers_until(40.0, {"Ahri": [(20.0, 30.0)]})
    for answer in answers:
        assert isinstance(answer, dict)
        answer["activePlayer"] = {"error": "Spectator mode doesn't currently support this feature"}
    assert followed(answers) is None
