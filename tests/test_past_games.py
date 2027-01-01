"""What the timelines of past games teach the win chance."""

from typing import Final

import pytest
from pydantic import JsonValue

from leagueasymode.inference.win_chance import WinFeatures
from leagueasymode.past_games import death_timer_seconds, past_games_in
from leagueasymode.recorder import GAME_DETAILS_PATH_TEMPLATE, TIMELINE_PATH_TEMPLATE
from past_game_payloads import (
    CREATED_AT_MILLISECONDS,
    DRAFT_QUEUE_ID,
    answers_with,
    building_kill,
    past_game,
)
from recorded_games import game_timeline, kill, monster_kill

SWIFTPLAY_QUEUE_ID: Final = 480
PRACTICE_TOOL_QUEUE_ID: Final = 3140


def features_by_minute(
    events_by_minute: dict[int, list[JsonValue]], queue_id: int = DRAFT_QUEUE_ID
) -> dict[int, WinFeatures]:
    (game,) = past_games_in(
        answers_with(
            past_game(7, queue_id=queue_id),
            timelines={7: game_timeline(events_by_minute=events_by_minute)},
        )
    )
    return {round(features.game_minutes): features for features, _ in game.samples}


def test_a_past_game_gives_each_minute_with_its_result() -> None:
    (game,) = past_games_in(answers_with(past_game(7), timelines={7: game_timeline()}))
    # The start says nothing yet, and the last frame, at 15:00, comes as the game ends: by then
    # the result is on the board, and knowing it is no estimate.
    assert [round(features.game_minutes) for features, _ in game.samples] == list(range(1, 15))
    assert {result for _, result in game.samples} == {1.0}
    assert all(features.is_blue_side for features, _ in game.samples)


def test_a_game_the_red_side_won_is_a_loss_seen_from_the_blue() -> None:
    (game,) = past_games_in(
        answers_with(past_game(7, winning_team_id=200), timelines={7: game_timeline()})
    )
    assert {result for _, result in game.samples} == {0.0}


def test_the_gold_and_levels_are_the_timelines() -> None:
    (even,) = past_games_in(answers_with(past_game(7), timelines={7: game_timeline()}))
    (behind,) = past_games_in(
        answers_with(past_game(7), timelines={7: game_timeline(enemy_gold_off_by=300)})
    )
    even_features, _ = even.samples[9]
    behind_features, _ = behind.samples[9]
    # Five enemies with 300 more each: exact gold, so no band.
    assert behind_features.gold_lead == even_features.gold_lead - 1500.0
    assert behind_features.team_gold_scale == even_features.team_gold_scale + 750.0
    assert behind_features.gold_lead_deviation == 0.0
    assert behind_features.level_lead == 0
    leveled = with_levels(game_timeline(), 9, red_level=7)
    (ahead,) = past_games_in(answers_with(past_game(7), timelines={7: leveled}))
    assert {features.level_lead for features, _ in ahead.samples} == {10}


def test_the_structures_count_for_the_team_that_did_not_lose_them() -> None:
    by_minute = features_by_minute(
        {
            4: [building_kill(250.0, 200), building_kill(255.0, 200), building_kill(260.0, 100)],
            5: [building_kill(310.0, 200, "INHIBITOR_BUILDING")],
        }
    )
    assert (by_minute[4].turret_lead, by_minute[5].turret_lead) == (0, 1)
    # An inhibitor is back 5:00 after it falls, at 10:10.
    assert [by_minute[minute].inhibitor_lead for minute in (5, 6, 10, 11)] == [0, 1, 1, 0]


def test_the_dragons_the_soul_and_the_buffs_are_their_takers() -> None:
    by_minute = features_by_minute(
        {
            1: [monster_kill(70.0, 200, "DRAGON", "FIRE_DRAGON")],
            2: [monster_kill(130.0 + index, 100, "DRAGON", "WATER_DRAGON") for index in range(4)],
            5: [monster_kill(310.0, 200, "BARON_NASHOR")],
            10: [monster_kill(610.0, 100, "DRAGON", "ELDER_DRAGON")],
        }
    )
    assert [by_minute[minute].dragon_lead for minute in (1, 2, 3)] == [0, -1, 3]
    assert (by_minute[2].soul, by_minute[3].soul) == (0, 1)
    # Baron's buff lasts 3:00, the Elder's 2:30; the Elder is no dragon toward the soul.
    assert [by_minute[minute].baron for minute in (5, 6, 8, 9)] == [0, -1, -1, 0]
    assert [by_minute[minute].elder for minute in (10, 11, 12, 13)] == [0, 1, 1, 0]
    assert by_minute[11].dragon_lead == 3


def test_the_dead_are_away_as_long_as_their_level_says() -> None:
    # Everyone is level 1 in the built timeline: ten seconds down.
    by_minute = features_by_minute({4: [kill(295.0, 1, 8, []), kill(280.0, 7, 2, [])]})
    assert (by_minute[5].ally_alive, by_minute[5].enemy_alive) == (5, 4)
    assert (by_minute[6].ally_alive, by_minute[6].enemy_alive) == (5, 5)


@pytest.mark.parametrize(
    ("level", "died_at_seconds", "seen_seconds"),
    [  # `respawnTimer` as the owner's Draft and Ranked games gave it at a death
        (2, 106.0, 10.0),
        (6, 351.0, 16.0),
        (9, 731.0, 28.0),
        (12, 1290.0, 39.5),
        (13, 1947.0, 45.4),
        (17, 1939.0, 57.0),
    ],
)
def test_a_death_timer_is_what_real_games_gave(
    level: int, died_at_seconds: float, seen_seconds: float
) -> None:
    assert death_timer_seconds(level, died_at_seconds, is_swiftplay=False) == pytest.approx(
        seen_seconds, abs=0.5
    )


@pytest.mark.parametrize(
    ("level", "died_at_seconds", "seen_seconds"),
    [  # as above, in the owner's two Swiftplay games
        (3, 60.0, 11.8),
        (8, 413.0, 19.9),
        (13, 706.0, 30.0),
        (18, 1477.0, 40.0),
        (18, 1553.0, 46.9),
        (18, 1657.0, 60.0),
    ],
)
def test_swiftplays_death_timers_are_its_own(
    level: int, died_at_seconds: float, seen_seconds: float
) -> None:
    assert death_timer_seconds(level, died_at_seconds, is_swiftplay=True) == pytest.approx(
        seen_seconds, abs=0.7
    )


def test_a_swiftplay_death_is_shorter() -> None:
    # At level 15 and 13:20 a death takes 45 seconds on the Rift, and 34 in Swiftplay.
    timeline = with_levels(game_timeline(events_by_minute={13: [kill(800.0, 1, 8, [])]}), 15)
    enemies_alive_at_14 = {
        queue_id: past_games_in(
            answers_with(past_game(7, queue_id=queue_id), timelines={7: timeline})
        )[0]
        .samples[-1][0]
        .enemy_alive
        for queue_id in (DRAFT_QUEUE_ID, SWIFTPLAY_QUEUE_ID)
    }
    assert enemies_alive_at_14 == {DRAFT_QUEUE_ID: 4, SWIFTPLAY_QUEUE_ID: 5}


def with_levels(timeline: JsonValue, level: int, red_level: int | None = None) -> JsonValue:
    """The timeline with every player at a level throughout, the red side's at theirs if given."""
    assert isinstance(timeline, dict)
    frames = timeline["frames"]
    assert isinstance(frames, list)
    leveled_frames: list[JsonValue] = []
    for frame in frames:
        assert isinstance(frame, dict)
        participant_frames = frame["participantFrames"]
        assert isinstance(participant_frames, dict)
        leveled_frames.append(
            {
                **frame,
                "participantFrames": {
                    participant_id: {
                        **participant_frame,
                        "level": level
                        if red_level is None or int(participant_id) <= 5
                        else red_level,
                    }
                    for participant_id, participant_frame in participant_frames.items()
                    if isinstance(participant_frame, dict)
                },
            }
        )
    return {**timeline, "frames": leveled_frames}


@pytest.mark.parametrize(
    "game",
    [
        past_game(7, queue_id=PRACTICE_TOOL_QUEUE_ID),
        past_game(7, queue_id=2400, map_id=12),  # ARAM: Mayhem
        past_game(7, queue_id=890),  # against bots
        past_game(7, was_remade=True),
        past_game(7, duration_seconds=250),
        past_game(7, winning_team_id=None),
    ],
)
def test_a_game_that_teaches_nothing_of_the_rift_is_left_out(game: JsonValue) -> None:
    assert past_games_in(answers_with(game, timelines={7: game_timeline()})) == []


@pytest.mark.parametrize("queue_id", [2401, 2403, 2405, 2410, 3240, 3270, 2450, 3280])
def test_a_past_mayhem_of_any_of_its_queues_teaches_nothing_of_the_rift(queue_id: int) -> None:
    # A guard, which passed before: a past Mayhem is left out whichever of its queues it was in,
    # by its queue, which teaches nothing of the Rift, and by its map as well.
    game = past_game(7, queue_id=queue_id, map_id=12)
    assert past_games_in(answers_with(game, timelines={7: game_timeline()})) == []


def test_a_game_without_its_timeline_or_a_readable_one_is_left_out() -> None:
    assert past_games_in(answers_with(past_game(7), timelines={})) == []
    assert past_games_in(answers_with(past_game(7), timelines={7: {"frames": "none"}})) == []
    assert past_games_in({}) == []


def test_a_game_in_two_players_lists_comes_once() -> None:
    answers = {
        **answers_with(past_game(7), timelines={7: game_timeline()}, puuid="one"),
        **answers_with(past_game(7), timelines={7: game_timeline()}, puuid="another"),
    }
    assert len(past_games_in(answers)) == 1


def test_a_fetched_games_own_details_and_timeline_teach_too() -> None:
    (game,) = past_games_in(
        {
            GAME_DETAILS_PATH_TEMPLATE.format(game_id=1): past_game(1),
            TIMELINE_PATH_TEMPLATE.format(game_id=1): game_timeline(),
        }
    )
    assert game.key == (CREATED_AT_MILLISECONDS, 960)
    assert len(game.samples) == 14
