import dataclasses
import datetime
import math
import re
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from data_dragon_fixtures import FIXTURE_FILES, fixture_patch_stats
from game_payloads import (
    ARAM_QUEUE_ID,
    CHAMPION_IDS,
    CHAOS,
    DEFAULT_PLAYERS,
    GAME_ID,
    RANKED_SOLO_QUEUE_ID,
    PastGame,
    all_game_data,
    champion_summary,
    gameflow_session,
    jungle_start_timeline,
    loading_screen_answer,
    match_history,
    past_game_id,
    puuid_of,
)
from leagueasymode.accuracy_history import read_accuracy_history
from leagueasymode.cli import after_the_game, main
from leagueasymode.data_dragon import PatchStats, PatchStatsStore
from leagueasymode.game_summary import GameSummary, game_summary
from leagueasymode.inference.fights import FIGHT_RULES
from leagueasymode.inference.fitting import logistic
from leagueasymode.inference.rift_map import RIFT_MAP, MapPoint, RiftMap
from leagueasymode.inference.their_damage import physical_share_of_the_enemy
from leagueasymode.inference.win_chance import WIN_CHANCE_RULES, win_chance
from leagueasymode.jungle_starts import JungleStarts
from leagueasymode.league_client import GAMEFLOW_SESSION_PATH
from leagueasymode.patch_data import CHAMPION_SUMMARY_PATH
from leagueasymode.player_intel import MATCH_HISTORY_PATH_TEMPLATE
from leagueasymode.recorder import GAME_DETAILS_PATH_TEMPLATE, TIMELINE_PATH_TEMPLATE
from leagueasymode.recording.writer import RecordingWriter
from leagueasymode.refit import (
    MIN_GAMES_TO_FIT,
    ModelWeights,
    load_model_weights,
    save_model_weights,
)
from leagueasymode.scoring import (
    ESTIMATOR_NAMES,
    counts_toward_thresholds,
    lines_on_enemy_jungler,
    lines_on_enemy_places,
    read_recorded_game,
    score_backs,
    score_combat_stats,
    score_contests,
    score_control_wards,
    score_damage_mix,
    score_experience,
    score_fights,
    score_game,
    score_gold,
    score_gold_lead,
    score_jungle_habits,
    score_jungle_path,
    score_map,
    score_next_items,
    score_positions,
    score_recording,
    score_roles,
    score_win_chance,
    win_samples,
)
from past_game_payloads import NEW_GAME_AT
from recorded_games import (
    game_details,
    game_timeline,
    kill,
    monster_kill,
    players_at,
    recording_with_a_fight,
    write_scored_recording,
)


def test_the_role_estimator_finds_every_role_the_game_gave_once_they_are_hidden(
    tmp_path: Path,
) -> None:
    game = read_recorded_game(
        write_scored_recording(tmp_path, players_at(are_positions_given=True))
    )
    score = score_roles(game)
    assert score is not None
    assert (score.sample_count, score.value) == (10, 1.0)
    assert score.measure == "share_correct"


def test_without_positions_the_game_details_are_the_truth(tmp_path: Path) -> None:
    # The details say Ahri and Thresh swapped, which the signals do not show.
    swapped = {seed.champion_name: seed.position for seed in DEFAULT_PLAYERS}
    swapped["Ahri"], swapped["Thresh"] = "UTILITY", "MIDDLE"
    recording = write_scored_recording(tmp_path, players_at(are_positions_given=False), swapped)
    score = score_roles(read_recorded_game(recording))
    assert score is not None
    assert (score.sample_count, score.value) == (10, 0.8)


def test_a_recording_without_truth_scores_no_roles(tmp_path: Path) -> None:
    writer = RecordingWriter(tmp_path / "bare.jsonl", keyframe_interval_seconds=60.0)
    writer.write_started(
        started_at=datetime.datetime(2026, 10, 8, tzinfo=datetime.UTC),
        recorder_version="test",
        poll_interval_seconds=0.5,
    )
    writer.write_snapshot(
        received_at_seconds=0.0,
        payload=all_game_data(600.0, players=players_at(are_positions_given=False)),
    )
    writer.write_ended(received_at_seconds=1.0, reason="game ended")
    assert score_roles(read_recorded_game(writer.close())) is None


def test_your_exact_stats_score_the_combat_stats_estimate(tmp_path: Path) -> None:
    # At level 1 with no items, the estimate is the base stats, which are the exact ones here.
    level_one = write_scored_recording(tmp_path, players_at(are_positions_given=True, level=1))
    score = score_combat_stats(read_recorded_game(level_one), fixture_patch_stats())
    assert score is not None
    assert score.measure == "mean_absolute_percent_error"
    assert score.sample_count == 16
    assert score.value == pytest.approx(0.0)


def test_an_estimate_off_from_your_exact_stats_scores_its_error(tmp_path: Path) -> None:
    # At level 9 the estimate grows; the built game's exact stats stay at level 1's.
    level_nine = write_scored_recording(tmp_path, players_at(are_positions_given=True))
    score = score_combat_stats(read_recorded_game(level_nine), fixture_patch_stats())
    assert score is not None
    assert score.value > 10.0


def test_score_prints_each_estimators_score(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = write_scored_recording(tmp_path, players_at(are_positions_given=True, level=1))
    patch_data_directory = tmp_path / "patch-data"
    PatchStatsStore(patch_data_directory).save("16.19.1", FIXTURE_FILES)
    monkeypatch.setenv("LEAGUEASYMODE_PATCH_DATA_DIRECTORY", str(patch_data_directory))
    monkeypatch.setenv("LEAGUEASYMODE_DOWNLOAD_PATCH_STATS", "false")
    assert main(["score", str(recording)]) == 0
    printed = capsys.readouterr().out
    assert "roles: 10/10 correct (100%)" in printed
    assert "combat stats (yours): 16 moments, 0.0% off on average" in printed


def test_score_says_which_estimators_the_timeline_cannot_score(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Review A7: the timeline the League client gives has no purchase and no ward in it, in any of
    # the owner's 1,020; the three estimators went unmentioned, as if nothing were missing.
    monkeypatch.setenv("LEAGUEASYMODE_PATCH_DATA_DIRECTORY", str(tmp_path / "patch-data"))
    monkeypatch.setenv("LEAGUEASYMODE_DOWNLOAD_PATCH_STATS", "false")
    recording = write_scored_recording(tmp_path, DEFAULT_PLAYERS, timeline=game_timeline())
    assert main(["score", str(recording)]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert "next item: cannot be scored, the timeline holds no purchase" in printed
    assert "backs: cannot be scored, the timeline holds no purchase" in printed
    assert "control wards: cannot be scored, the timeline holds no ward placed" in printed


def test_scores_come_together_for_a_recording(tmp_path: Path) -> None:
    recording = write_scored_recording(tmp_path, players_at(are_positions_given=True, level=1))
    scores = score_recording(recording, fixture_patch_stats())
    assert [score.estimator for score in scores] == ["roles", "combat stats (yours)"]


def test_off_the_rift_only_what_the_overlay_shows_there_is_scored(tmp_path: Path) -> None:
    # The owner's ARAMs (map 12) scored the Rift's roles, gold, experience, positions, map and
    # win chance, none of which the overlay works out off the Rift: roles 0/10 and a win chance
    # worse than a coin flip in game after game, which would have set the thresholds and the
    # fits. Off the Rift only the estimators the overlay uses there are scored.
    recording = write_scored_recording(
        tmp_path,
        players_at(are_positions_given=True, level=1),
        timeline=game_timeline(),
        winning_team_id=100,
        map_number=12,
    )
    scores = score_recording(recording, fixture_patch_stats())
    assert [score.estimator for score in scores] == ["combat stats (yours)"]
    # Nor does an ARAM refit the Rift's win chance.
    assert win_samples(read_recorded_game(recording)) == []


def details_with_damage(physical_damage: int, magic_damage: int) -> JsonValue:
    """The built game's details, every enemy having dealt this much damage to champions."""
    details = game_details({seed.champion_name: seed.position for seed in DEFAULT_PLAYERS})
    assert isinstance(details, dict) and isinstance(details["participants"], list)
    return {
        **details,
        "participants": [
            {
                **participant,
                "stats": {
                    # Your own team's damage is not theirs.
                    "physicalDamageDealtToChampions": (
                        physical_damage if participant["teamId"] == 200 else 90_000
                    ),
                    "magicDamageDealtToChampions": (
                        magic_damage if participant["teamId"] == 200 else 0
                    ),
                    "trueDamageDealtToChampions": 5_000,
                },
            }
            for participant in details["participants"]
            if isinstance(participant, dict)
        ],
    }


@pytest.mark.parametrize("map_number", [11, 12])
def test_their_damage_mix_is_scored_against_the_damage_they_dealt(
    tmp_path: Path, map_number: int
) -> None:
    # "70% of their damage is physical" says whether to buy armor or magic resist, in ARAM too.
    recording = write_scored_recording(
        tmp_path,
        players_at(are_positions_given=True),
        details=details_with_damage(physical_damage=3_000, magic_damage=9_000),
        map_number=map_number,
    )
    game = read_recorded_game(recording)
    shown_share = physical_share_of_the_enemy(
        game.minute_snapshots[-1], None, fixture_patch_stats()
    )
    assert shown_share is not None
    assert shown_share > 0.25
    score = score_damage_mix(game, fixture_patch_stats())
    assert score is not None
    # One sample, not one for each of the 16 minutes: all are held against the whole game's damage,
    # so a long game counts no more than a short one in the accuracy history.
    assert (score.estimator, score.sample_count) == ("damage mix (theirs)", 1)
    # They dealt a quarter of it as physical damage, and the same share was shown every minute.
    assert score.value == pytest.approx((shown_share - 0.25) * 100)
    assert score.describe() == (
        f"damage mix (theirs): {score.value:.0f} points off on average over the game"
    )
    assert score in score_game(game, fixture_patch_stats())


def test_a_game_whose_details_hold_no_damage_scores_no_damage_mix(tmp_path: Path) -> None:
    game = read_recorded_game(
        write_scored_recording(tmp_path, players_at(are_positions_given=True))
    )
    assert score_damage_mix(game, fixture_patch_stats()) is None


def test_the_damage_mix_needs_no_patch_stats(tmp_path: Path) -> None:
    # Until 2027-01 it was worked out from the patch's attack damage. The champions' averages come
    # with the app.
    game = read_recorded_game(
        write_scored_recording(
            tmp_path, players_at(are_positions_given=True), details=details_with_damage(1, 1)
        )
    )
    assert score_damage_mix(game, None) is not None


def test_gold_is_scored_for_every_player_but_you_against_the_timeline(tmp_path: Path) -> None:
    recording = write_scored_recording(tmp_path, DEFAULT_PLAYERS, timeline=game_timeline())
    scores = score_gold(read_recorded_game(recording))
    # Nine players (your own gold is exact) at each of 15 minutes, all exactly right.
    assert [(score.estimator, score.sample_count, score.value) for score in scores] == [
        ("gold earned", 135, 0.0),
        ("gold unspent", 135, 0.0),
        ("gold band", 135, 1.0),
        ("gold unspent band", 135, 1.0),
    ]


def test_gold_off_by_more_than_the_band_is_scored_as_outside_it(tmp_path: Path) -> None:
    recording = write_scored_recording(
        tmp_path, DEFAULT_PLAYERS, timeline=game_timeline(gold_off_by=100)
    )
    earned, unspent, band, unspent_band = score_gold(read_recorded_game(recording))
    assert (earned.value, unspent.value) == (100.0, 100.0)
    # The band grows with the clock, and passes 100 gold from 5:00 on: 11 of the 15 minutes.
    assert band.value == pytest.approx(11 / 15)
    assert band.describe() == "gold band: holds the truth 99/135 times (73%)"
    # What the enemies hold is less sure, so its band holds 100 gold more often.
    assert unspent_band.value > band.value
    assert earned.describe() == "gold earned: 135 player-minutes, 100 gold off on average"


def test_the_teams_gold_lead_is_scored_with_the_way_it_leans(tmp_path: Path) -> None:
    # Each enemy has earned 100 more than the estimate says, so your team seems 500 better off.
    recording = write_scored_recording(
        tmp_path, DEFAULT_PLAYERS, timeline=game_timeline(enemy_gold_off_by=100)
    )
    lean, band, side = score_gold_lead(read_recorded_game(recording))
    assert (lean.estimator, lean.sample_count) == ("gold lead lean", 15)
    assert lean.value == pytest.approx(500.0)
    assert lean.describe() == ("gold lead lean: 15 minutes, +500 gold toward your team on average")
    # The lead's band grows with the clock, and passes 500 gold on the way.
    assert (band.estimator, band.measure) == ("gold lead band", "share_within_band")
    assert 0.0 < band.value < 1.0
    # Your gold stands still in the built game, so your team is behind, as the estimate says.
    assert (side.estimator, side.value) == ("gold lead side", 1.0)


def test_a_gold_lead_estimated_for_the_wrong_side_is_scored_as_wrong(tmp_path: Path) -> None:
    # Each enemy has earned 400 less than the estimate says: your team is ahead, unseen.
    recording = write_scored_recording(
        tmp_path, DEFAULT_PLAYERS, timeline=game_timeline(enemy_gold_off_by=-400)
    )
    lean, _, side = score_gold_lead(read_recorded_game(recording))
    assert lean.value == pytest.approx(-2000.0)
    assert side.value == 0.0


def test_gold_off_alike_on_both_teams_is_no_error_of_the_lead(tmp_path: Path) -> None:
    recording = write_scored_recording(
        tmp_path, DEFAULT_PLAYERS, timeline=game_timeline(gold_off_by=5000)
    )
    lean, band, side = score_gold_lead(read_recorded_game(recording))
    assert (lean.value, band.value, side.value) == (0.0, 1.0, 1.0)


def test_a_game_whose_players_are_not_all_known_scores_no_gold_lead(tmp_path: Path) -> None:
    # A lead missing a player is off by their whole gold.
    details = game_details({seed.champion_name: seed.position for seed in DEFAULT_PLAYERS})
    assert isinstance(details, dict) and isinstance(details["participants"], list)
    recording = write_scored_recording(
        tmp_path,
        DEFAULT_PLAYERS,
        timeline=game_timeline(),
        details={**details, "participants": details["participants"][1:]},
    )
    game = read_recorded_game(recording)
    assert score_gold(game) != []
    assert score_gold_lead(game) == []


def test_the_games_own_timeline_is_scored_not_a_past_game_recorded_before_it(
    tmp_path: Path,
) -> None:
    recording = write_scored_recording(
        tmp_path,
        DEFAULT_PLAYERS,
        timeline=game_timeline(),
        past_timelines={GAME_ID - 1: {"frames": []}},
    )
    earned = score_gold(read_recorded_game(recording))[0]
    assert (earned.sample_count, earned.value) == (135, 0.0)


def vi_jungling_answers() -> dict[str, JsonValue]:
    """The client's answers about Vi, the red team's jungler: four jungle games, three started
    at red buff, three on her blue buff's half of the map at 4:00."""
    vi_seed = DEFAULT_PLAYERS[6]
    starts = (
        (100, "order_red_buff", "top_river_scuttle"),
        (200, "chaos_red_buff", "bot_river_scuttle"),
        (100, "order_blue_buff", "mid_center"),
        (200, "chaos_red_buff", "order_bot_lane_2"),
    )
    answers: dict[str, JsonValue] = {
        MATCH_HISTORY_PATH_TEMPLATE.format(puuid=puuid_of(vi_seed)): match_history(
            puuid_of(vi_seed),
            [
                PastGame(CHAMPION_IDS["Vi"], "JUNGLE", "NONE", is_win=True, team_id=team_id)
                for team_id, _, _ in starts
            ],
        )
    }
    for index, (_, start_point_name, four_minute_point_name) in enumerate(starts):
        start_point = RIFT_MAP.points[start_point_name]
        four_minute_point = RIFT_MAP.points[four_minute_point_name]
        answers[TIMELINE_PATH_TEMPLATE.format(game_id=past_game_id(index))] = jungle_start_timeline(
            start_point.x_position,
            start_point.y_position,
            (four_minute_point.x_position, four_minute_point.y_position),
        )
    return answers


def timeline_with_vi_at(start_point_name: str, four_minute_point_name: str) -> JsonValue:
    """This game's timeline, with Vi (participant 7) at one point at 1:00 and one at 4:00."""
    timeline = game_timeline()
    assert isinstance(timeline, dict)
    frames = timeline["frames"]
    assert isinstance(frames, list)
    for minute, point_name in ((1, start_point_name), (4, four_minute_point_name)):
        frame = frames[minute]
        assert isinstance(frame, dict)
        participant_frames = frame["participantFrames"]
        assert isinstance(participant_frames, dict)
        vi_frame = participant_frames["7"]
        assert isinstance(vi_frame, dict)
        map_point = RIFT_MAP.points[point_name]
        vi_frame["position"] = {"x": map_point.x_position, "y": map_point.y_position}
    return timeline


def test_a_junglers_habits_are_scored_against_this_games_timeline(tmp_path: Path) -> None:
    # Vi starts at her red buff this game, as she usually does, and is on her blue buff's half at
    # 4:00 (the bottom, for the red team), as she usually is.
    recording = write_scored_recording(
        tmp_path,
        DEFAULT_PLAYERS,
        timeline=timeline_with_vi_at("chaos_red_buff", "bot_river_scuttle"),
        client_answers=vi_jungling_answers(),
    )
    start, four_minutes = score_jungle_habits(read_recorded_game(recording))
    assert (start.estimator, start.sample_count, start.value) == ("jungle start (habit)", 1, 1.0)
    assert (four_minutes.estimator, four_minutes.sample_count, four_minutes.value) == (
        "jungle at 4:00 (habit)",
        1,
        1.0,
    )


def test_a_habit_broken_this_game_scores_a_miss(tmp_path: Path) -> None:
    recording = write_scored_recording(
        tmp_path,
        DEFAULT_PLAYERS,
        timeline=timeline_with_vi_at("chaos_blue_buff", "top_river_scuttle"),
        client_answers=vi_jungling_answers(),
    )
    start, four_minutes = score_jungle_habits(read_recorded_game(recording))
    assert (start.sample_count, start.value) == (1, 0.0)
    assert (four_minutes.sample_count, four_minutes.value) == (1, 0.0)


def test_a_jungler_in_another_role_this_game_has_no_habit_scored(tmp_path: Path) -> None:
    # The scoreboard gives Vi top this game; the game's details call her a jungler, as they do
    # half of the top laners.
    positions = {"Vi": "TOP", "Darius": "JUNGLE"}
    recording = write_scored_recording(
        tmp_path,
        tuple(
            dataclasses.replace(seed, position=positions.get(seed.champion_name, seed.position))
            if seed.team == "CHAOS"
            else seed
            for seed in DEFAULT_PLAYERS
        ),
        timeline=timeline_with_vi_at("chaos_red_buff", "bot_river_scuttle"),
        client_answers=vi_jungling_answers(),
    )
    assert score_jungle_habits(read_recorded_game(recording)) == []


def test_without_positions_the_details_give_each_players_place_in_their_team(
    tmp_path: Path,
) -> None:
    # A queue that gives positions, on a scoreboard without them: the details' lane and role call
    # everyone a support without a lane, as they do in a game too short to tell.
    details = game_details({seed.champion_name: seed.position for seed in DEFAULT_PLAYERS})
    assert isinstance(details, dict)
    participants = details["participants"]
    assert isinstance(participants, list)
    for participant in participants:
        assert isinstance(participant, dict)
        participant["timeline"] = {"lane": "NONE", "role": "SUPPORT"}
    recording = write_scored_recording(
        tmp_path,
        players_at(are_positions_given=False),
        details={**details, "queueId": RANKED_SOLO_QUEUE_ID},
    )
    score = score_roles(read_recorded_game(recording))
    assert score is not None
    assert (score.sample_count, score.value) == (10, 1.0)


def test_without_a_jungler_record_no_habit_is_scored(tmp_path: Path) -> None:
    recording = write_scored_recording(
        tmp_path, DEFAULT_PLAYERS, timeline=timeline_with_vi_at("chaos_red_buff", "mid_center")
    )
    assert score_jungle_habits(read_recorded_game(recording)) == []


def test_scoring_reads_the_players_records_from_the_recording(tmp_path: Path) -> None:
    recording = write_scored_recording(
        tmp_path, DEFAULT_PLAYERS, timeline=game_timeline(), client_answers=vi_jungling_answers()
    )
    vi_record = read_recorded_game(recording).player_records[("CHAOS", "vi")].record
    assert vi_record.jungle_starts == JungleStarts(blue_count=1, red_count=3)


def test_a_recording_without_a_timeline_scores_no_gold(tmp_path: Path) -> None:
    recording = write_scored_recording(tmp_path, DEFAULT_PLAYERS)
    assert score_gold(read_recorded_game(recording)) == []


def test_experience_is_scored_for_every_player_against_the_timeline(tmp_path: Path) -> None:
    # Everyone stays level 1 with no experience to the end, so each estimate is off by the whole of
    # itself: ten players at each of the 15 minute starts, the first 55 seconds after 1:05.
    recording = write_scored_recording(tmp_path, DEFAULT_PLAYERS, timeline=game_timeline())
    game = read_recorded_game(recording)
    experience, band = score_experience(game)
    amounts_off = [
        estimate.experience
        for minute in range(1, 16)
        for estimate in game.minute_level_estimates[minute].values()
    ]
    assert experience.sample_count == len(amounts_off) == 150
    assert experience.value == pytest.approx(sum(amounts_off) / 150)
    # Below level 2's 280 throughout, and most of the way there from 3:00.
    assert 200 < experience.value < 280
    assert experience.describe().startswith("experience: 150 player-minutes, 249 experience off")
    assert band.estimator == "experience band"


def purchase(participant_id: int, game_time_seconds: float) -> JsonValue:
    return {
        "type": "ITEM_PURCHASED",
        "timestamp": round(game_time_seconds * 1000),
        "participantId": participant_id,
        "itemId": 1036,
    }


def test_backs_are_scored_against_the_timelines_purchases(tmp_path: Path) -> None:
    # Zed (participant 8) shops at 8:00 alive, which the tracker sees. Caitlyn (9) shops at 10:00,
    # which the built scoreboard never shows, and at 12:30 after dying at 12:00, which is the
    # death's shopping. Vi (7) buys two things within 30 seconds: one trip.
    kill_on_caitlyn: JsonValue = {
        "type": "CHAMPION_KILL",
        "timestamp": 720000,
        "victimId": 9,
        "killerId": 1,
    }
    events_by_minute: dict[int, list[JsonValue]] = {
        8: [purchase(8, 480.5)],
        10: [purchase(9, 600.0), purchase(7, 610.0), purchase(7, 625.0)],
        12: [kill_on_caitlyn, purchase(9, 750.0)],
    }
    recording = write_scored_recording(
        tmp_path,
        DEFAULT_PLAYERS,
        timeline=game_timeline(events_by_minute=events_by_minute),
        zed_buys_at_minute=8,
        # A trip is read at the patch's prices, so the recording holds the client's catalog.
        items_payload=ITEMS_FOR_THE_BUILD_PATH,
    )
    of_the_timeline, of_those_seen = score_backs(read_recorded_game(recording))
    assert of_the_timeline.describe() == "backs (of the timeline's): 1/3 matched (33%)"
    assert of_those_seen.describe() == "backs (of those seen): 1/1 matched (100%)"


ITEMS_FOR_THE_BUILD_PATH: Final[JsonValue] = [
    {"id": 1036, "name": "Long Sword", "priceTotal": 350, "to": [3031]},
    {"id": 1038, "name": "B. F. Sword", "priceTotal": 1300, "to": [3031]},
    {"id": 1018, "name": "Cloak of Agility", "priceTotal": 600, "to": [3031]},
    {"id": 1029, "name": "Cloth Armor", "priceTotal": 300, "to": [3068]},
    {"id": 1058, "name": "Needlessly Large Rod", "priceTotal": 1200, "to": [3089]},
    {
        "id": 3031,
        "name": "Infinity Edge",
        "priceTotal": 3400,
        "from": [1038, 1018, 1036],
        "categories": ["Damage", "CriticalStrike"],
    },
    {
        "id": 3089,
        "name": "Rabadon's Deathcap",
        "priceTotal": 3600,
        "from": [1058, 1058],
        "categories": ["SpellDamage"],
    },
    {
        "id": 3068,
        "name": "Sunfire Aegis",
        "priceTotal": 2700,
        "from": [1029],
        "categories": ["Health", "Armor"],
    },
]


def item_purchase(participant_id: int, game_time_seconds: float, item_id: int) -> JsonValue:
    return {
        "type": "ITEM_PURCHASED",
        "timestamp": round(game_time_seconds * 1000),
        "participantId": participant_id,
        "itemId": item_id,
    }


def test_next_items_are_scored_against_the_next_finished_item_bought(tmp_path: Path) -> None:
    # Caitlyn (participant 9) holds a B. F. Sword and buys Infinity Edge at 15:00: right at each
    # of minutes 0 to 14. Lux (10) buys Sunfire Aegis at 10:00, where a mage is taken to buy
    # Rabadon's: wrong at minutes 0 to 9.
    players = tuple(
        dataclasses.replace(seed, items=((1038, "B. F. Sword", 1300),))
        if seed.champion_name == "Caitlyn"
        else seed
        for seed in DEFAULT_PLAYERS
    )
    events_by_minute: dict[int, list[JsonValue]] = {
        10: [item_purchase(10, 600.0, 3068)],
        15: [item_purchase(9, 900.0, 3031)],
    }
    recording = write_scored_recording(
        tmp_path,
        players,
        timeline=game_timeline(events_by_minute=events_by_minute),
        items_payload=ITEMS_FOR_THE_BUILD_PATH,
    )
    score = score_next_items(read_recorded_game(recording), fixture_patch_stats())
    assert score is not None
    assert score.describe() == "next item: 15/25 correct (60%)"


def test_the_map_is_scored_by_how_far_the_timelines_positions_lie_from_its_paths(
    tmp_path: Path,
) -> None:
    # A map of one path along the x axis; one position on it, one 300 units off it.
    one_path = RiftMap(
        [MapPoint("west", 0.0, 0.0, "lane"), MapPoint("east", 1000.0, 0.0, "lane")],
        [("west", "east")],
    )
    frames: JsonValue = {
        "frames": [
            {
                "timestamp": 60000,
                "participantFrames": {
                    "1": {"participantId": 1, "position": {"x": 500, "y": 0}},
                    "2": {"participantId": 2, "position": {"x": 500, "y": 300}},
                },
            }
        ]
    }
    recording = write_scored_recording(tmp_path, DEFAULT_PLAYERS, timeline=frames)
    score = score_map(read_recorded_game(recording), one_path)
    assert score is not None
    assert score.describe() == "map: 2 positions, 150 units off on average"


def test_positions_are_scored_against_the_timelines(tmp_path: Path) -> None:
    # With no clue all game, each player's role decides: Zed (participant 8) is likeliest in the
    # mid lane, where the timeline has him; Caitlyn (9) likeliest in the bot lane, but she is there
    # too, in the middle of the map.
    at_center: JsonValue = {"x": 7400, "y": 7400}
    frames: JsonValue = {
        "frames": [
            {
                "timestamp": minute * 60000,
                "participantFrames": {
                    "8": {"participantId": 8, "position": at_center},
                    "9": {"participantId": 9, "position": at_center},
                },
            }
            for minute in (5, 6)
        ]
    }
    recording = write_scored_recording(tmp_path, DEFAULT_PLAYERS, timeline=frames)
    likeliest, chance_on_truth = score_positions(read_recorded_game(recording))
    assert likeliest.describe() == "positions (likeliest region): 2/4 correct (50%)"
    assert 0.0 < chance_on_truth.value < 1.0


def test_enemies_places_are_judged_apart_beside_their_roles_habits(tmp_path: Path) -> None:
    # The overlay draws the places of enemies alone. Ahri (3), Zed (8) and Caitlyn (9) stand in the
    # middle of the map at 5:00 and 6:00: likeliest for Zed, not for Caitlyn. Zed was seen at 5:00,
    # with a new item, and so was unseen for a minute at 6:00; nobody else was ever seen.
    at_center: JsonValue = {"x": 7400, "y": 7400}
    frames: JsonValue = {
        "frames": [
            {
                "timestamp": minute * 60000,
                "participantFrames": {
                    str(participant_id): {"participantId": participant_id, "position": at_center}
                    for participant_id in (3, 8, 9)
                },
            }
            for minute in (5, 6)
        ]
    }
    recording = write_scored_recording(
        tmp_path, DEFAULT_PLAYERS, timeline=frames, zed_buys_at_minute=5
    )
    # Zed is away 24.3% of the time by then, Caitlyn 27.7%: 0.243 and 0.723 off, squared.
    assert lines_on_enemy_places(read_recorded_game(recording)) == [
        "enemies' places: likeliest region 2/4 correct, their role's usual one 2/4; "
        "away from their lane: Brier score 0.291 over 4 player-minutes, "
        "their role's usual share 0.291",
        "enemies' places, unseen 0:10 or more: likeliest region 1/1 correct, "
        "their role's usual one 1/1; away from their lane: Brier score 0.059 over 1 "
        "player-minutes, their role's usual share 0.059",
    ]


def write_jungle_recording(
    directory: Path, timeline: JsonValue | None, farming_champion: str = "Vi"
) -> Path:
    """A game in which a jungler (Vi, participant 7) farms one burst, finished at 1:42."""
    directory.mkdir()
    writer = RecordingWriter(directory / "game.jsonl", keyframe_interval_seconds=60.0)
    writer.write_started(
        started_at=datetime.datetime(2026, 10, 8, tzinfo=datetime.UTC),
        recorder_version="test",
        poll_interval_seconds=0.5,
    )
    for path, payload in [
        (GAMEFLOW_SESSION_PATH, gameflow_session()),
        (CHAMPION_SUMMARY_PATH, champion_summary()),
    ]:
        writer.write_client_resource(received_at_seconds=0.0, path=path, payload=payload)
    for game_time_seconds in (0.0, 60.0, 102.0, 115.0, 120.0):
        players = tuple(
            dataclasses.replace(seed, creep_score=4 if game_time_seconds >= 102.0 else 0)
            if seed.champion_name == farming_champion
            else seed
            for seed in DEFAULT_PLAYERS
        )
        writer.write_snapshot(
            received_at_seconds=game_time_seconds,
            payload=all_game_data(game_time_seconds, players=players),
        )
    writer.write_client_resource(
        received_at_seconds=200.0,
        path=GAME_DETAILS_PATH_TEMPLATE.format(game_id=GAME_ID),
        payload=game_details({seed.champion_name: seed.position for seed in DEFAULT_PLAYERS}),
    )
    if timeline is not None:
        writer.write_client_resource(
            received_at_seconds=200.0,
            path=TIMELINE_PATH_TEMPLATE.format(game_id=GAME_ID),
            payload=timeline,
        )
    writer.write_ended(received_at_seconds=200.0, reason="game ended")
    return writer.close()


def test_the_jungle_path_is_scored_by_how_far_the_timeline_puts_the_jungler_from_its_camp(
    tmp_path: Path,
) -> None:
    without_timeline = read_recorded_game(write_jungle_recording(tmp_path / "first", None))
    camp, _ = without_timeline.minute_jungle_camps[2][("CHAOS", "vi")]
    camp_point = RIFT_MAP.points[camp]
    # At 2:00 the timeline puts Vi 300 units from the camp her burst was decoded as.
    frames: JsonValue = {
        "frames": [
            {
                "timestamp": 120000,
                "participantFrames": {
                    "7": {
                        "participantId": 7,
                        "position": {
                            "x": round(camp_point.x_position + 300),
                            "y": round(camp_point.y_position),
                        },
                    }
                },
            }
        ]
    }
    game = read_recorded_game(write_jungle_recording(tmp_path / "second", frames))
    score = score_jungle_path(game)
    assert score is not None
    assert score.sample_count == 1
    assert score.value == pytest.approx(300.0, abs=1)
    # Vi is an enemy, whose path alone the overlay shows: said apart, beside a guess that needs no
    # path, the middle of her jungle.
    jungle_points = [
        point
        for point in RIFT_MAP.points.values()
        if point.region in {"chaos_top_jungle", "chaos_bot_jungle"}
    ]
    middle_distance = math.dist(
        (camp_point.x_position + 300, camp_point.y_position),
        (
            sum(point.x_position for point in jungle_points) / len(jungle_points),
            sum(point.y_position for point in jungle_points) / len(jungle_points),
        ),
    )
    assert lines_on_enemy_jungler(game) == [
        "enemy jungler's path: 300 units off on average over 1 positions, "
        f"the middle of their jungle {middle_distance:.0f}"
    ]


def test_your_own_junglers_path_says_nothing_of_the_enemys(tmp_path: Path) -> None:
    # Lee Sin (participant 2), your jungler, farms the burst instead.
    recording = write_jungle_recording(tmp_path / "ally", None, farming_champion="LeeSin")
    camp, _ = read_recorded_game(recording).minute_jungle_camps[2][("ORDER", "leesin")]
    camp_point = RIFT_MAP.points[camp]
    position: JsonValue = {"x": round(camp_point.x_position), "y": round(camp_point.y_position)}
    frames: JsonValue = {
        "frames": [
            {
                "timestamp": 120000,
                "participantFrames": {"2": {"participantId": 2, "position": position}},
            }
        ]
    }
    game = read_recorded_game(
        write_jungle_recording(tmp_path / "timed", frames, farming_champion="LeeSin")
    )
    score = score_jungle_path(game)
    assert score is not None
    assert score.sample_count == 1
    assert lines_on_enemy_jungler(game) == []


def ward_placed(participant_id: int, game_time_seconds: float, ward_type: str) -> JsonValue:
    return {
        "type": "WARD_PLACED",
        "timestamp": round(game_time_seconds * 1000),
        "creatorId": participant_id,
        "wardType": ward_type,
    }


def test_control_wards_are_scored_against_the_timelines_placements(tmp_path: Path) -> None:
    # Vi (participant 7) holds a control ward until 8:00, which the tracker sees placed. Caitlyn
    # (9) places one at 10:00 the built scoreboard never shows; a trinket ward does not count.
    players_by_minute = {
        minute: tuple(
            dataclasses.replace(seed, items=((2055, "Control Ward", 75),) if minute < 8 else ())
            if seed.champion_name == "Vi"
            else seed
            for seed in DEFAULT_PLAYERS
        )
        for minute in range(16)
    }
    events_by_minute: dict[int, list[JsonValue]] = {
        7: [ward_placed(7, 479.5, "CONTROL_WARD"), ward_placed(7, 470.0, "YELLOW_TRINKET")],
        10: [ward_placed(9, 600.0, "CONTROL_WARD")],
    }
    writer = RecordingWriter(tmp_path / "game.jsonl", keyframe_interval_seconds=60.0)
    writer.write_started(
        started_at=datetime.datetime(2026, 10, 8, tzinfo=datetime.UTC),
        recorder_version="test",
        poll_interval_seconds=0.5,
    )
    for path, payload in [
        (GAMEFLOW_SESSION_PATH, gameflow_session()),
        (CHAMPION_SUMMARY_PATH, champion_summary()),
    ]:
        writer.write_client_resource(received_at_seconds=0.0, path=path, payload=payload)
    for minute in range(16):
        writer.write_snapshot(
            received_at_seconds=minute * 60.0,
            payload=all_game_data(minute * 60.0, players=players_by_minute[minute]),
        )
    writer.write_client_resource(
        received_at_seconds=1000.0,
        path=GAME_DETAILS_PATH_TEMPLATE.format(game_id=GAME_ID),
        payload=game_details({seed.champion_name: seed.position for seed in DEFAULT_PLAYERS}),
    )
    writer.write_client_resource(
        received_at_seconds=1000.0,
        path=TIMELINE_PATH_TEMPLATE.format(game_id=GAME_ID),
        payload=game_timeline(events_by_minute=events_by_minute),
    )
    writer.write_ended(received_at_seconds=1000.0, reason="game ended")
    of_the_timeline, of_those_seen = score_control_wards(read_recorded_game(writer.close()))
    assert of_the_timeline.describe() == "control wards (of the timeline's): 1/2 matched (50%)"
    assert of_those_seen.describe() == "control wards (of those seen): 1/1 matched (100%)"


def test_the_win_chance_is_scored_against_the_games_result(tmp_path: Path) -> None:
    # Ahri's exact gold stays at 500 while the others' estimates grow: her team looks behind.
    (tmp_path / "lost").mkdir()
    won = score_win_chance(
        read_recorded_game(write_scored_recording(tmp_path, DEFAULT_PLAYERS, winning_team_id=100))
    )
    lost = score_win_chance(
        read_recorded_game(
            write_scored_recording(tmp_path / "lost", DEFAULT_PLAYERS, winning_team_id=200)
        )
    )
    assert won is not None
    assert lost is not None
    assert (won.estimator, won.sample_count, won.measure) == ("win chance", 16, "brier_score")
    assert 0.0 < lost.value < 0.25 < won.value < 1.0
    assert won.describe().startswith("win chance: 16 minutes, Brier score 0.")
    assert won.describe().endswith("(a coin flip scores 0.250)")


def test_the_win_chance_at_the_start_is_the_blue_sides_lean(tmp_path: Path) -> None:
    game = read_recorded_game(write_scored_recording(tmp_path, DEFAULT_PLAYERS))
    start = game.minute_win_features[0]
    assert (start.gold_lead, start.level_lead, start.is_blue_side) == (0.0, 0, True)
    assert win_chance(start).ally_chance == pytest.approx(
        logistic(WIN_CHANCE_RULES.blue_side_weight)
    )


# Zed, the enemy's mid laner in the built game: here the player on this machine, on the red side.
ZED_INDEX: Final = 7


def write_recording_of_a_game_won_on_the_red_side(
    directory: Path, *, starts_on_the_loading_screen: bool
) -> Path:
    """A recording of a built Rift game that Zed's player wins on CHAOS, one answer a minute to
    15:00. The first answer with players comes 0.03 s into the clock, as a real game's does, after
    the loading screen's answer or with none before it."""
    directory.mkdir(parents=True, exist_ok=True)
    writer = RecordingWriter(directory / "game.jsonl", keyframe_interval_seconds=60.0)
    writer.write_started(
        started_at=datetime.datetime(2026, 10, 8, tzinfo=datetime.UTC),
        recorder_version="test",
        poll_interval_seconds=0.5,
    )
    for path, payload in [
        (GAMEFLOW_SESSION_PATH, gameflow_session()),
        (CHAMPION_SUMMARY_PATH, champion_summary()),
    ]:
        writer.write_client_resource(received_at_seconds=0.0, path=path, payload=payload)
    if starts_on_the_loading_screen:
        writer.write_snapshot(
            received_at_seconds=0.0,
            payload=loading_screen_answer(map_number=11, game_mode="CLASSIC"),
        )
    for minute in range(16):
        writer.write_snapshot(
            received_at_seconds=minute * 60.0 + 0.5,
            payload=all_game_data(
                minute * 60.0 + (0.03 if minute == 0 else 0.0), active_player_index=ZED_INDEX
            ),
        )
    writer.write_client_resource(
        received_at_seconds=1000.0,
        path=GAME_DETAILS_PATH_TEMPLATE.format(game_id=GAME_ID),
        payload=game_details(
            {seed.champion_name: seed.position for seed in DEFAULT_PLAYERS}, winning_team_id=200
        ),
    )
    writer.write_client_resource(
        received_at_seconds=1000.0,
        path=TIMELINE_PATH_TEMPLATE.format(game_id=GAME_ID),
        payload=game_timeline(),
    )
    writer.write_ended(received_at_seconds=1000.0, reason="game ended")
    return writer.close()


def test_a_minutes_start_is_not_read_from_the_loading_screens_answer(tmp_path: Path) -> None:
    # The loading screen's answer names nobody, so it does not say which side is yours: read as
    # minute 0's start, it put a player on CHAOS on the blue side with nobody alive.
    game = read_recorded_game(
        write_recording_of_a_game_won_on_the_red_side(tmp_path, starts_on_the_loading_screen=True)
    )
    start = game.minute_win_features[0]
    assert game.minute_snapshots[0].ally_team() == CHAOS
    assert (start.is_blue_side, start.ally_alive, start.enemy_alive) == (False, 5, 5)
    assert win_chance(start).ally_chance == pytest.approx(
        logistic(-WIN_CHANCE_RULES.blue_side_weight)
    )
    assert len(game.minute_gold_estimates[0]) == len(DEFAULT_PLAYERS)


def test_a_game_first_recorded_on_its_loading_screen_scores_and_teaches_as_one_that_was_not(
    tmp_path: Path,
) -> None:
    from_the_loading_screen = read_recorded_game(
        write_recording_of_a_game_won_on_the_red_side(
            tmp_path / "loading", starts_on_the_loading_screen=True
        )
    )
    from_the_first_players = read_recorded_game(
        write_recording_of_a_game_won_on_the_red_side(
            tmp_path / "players", starts_on_the_loading_screen=False
        )
    )
    first_features, result = win_samples(from_the_loading_screen)[0]
    # Zed's team won, and the first sample training reads says so from its own side.
    assert result == 1.0
    assert first_features.values() == win_samples(from_the_first_players)[0][0].values()
    assert score_win_chance(from_the_loading_screen) == score_win_chance(from_the_first_players)
    assert (
        game_summary("game", from_the_loading_screen, []).win_chance
        == game_summary("game", from_the_first_players, []).win_chance
    )


def test_a_game_without_its_result_scores_no_win_chance(tmp_path: Path) -> None:
    recording = write_scored_recording(tmp_path, DEFAULT_PLAYERS)
    assert score_win_chance(read_recorded_game(recording)) is None


def test_fights_are_scored_against_the_timelines_kills(tmp_path: Path) -> None:
    timeline = game_timeline(
        events_by_minute={
            # Garen, Lee Sin and Ahri (1 to 3) kill Vi and Zed (7, 8): your team wins it 3 on 2.
            10: [kill(605.0, 1, 7, [2, 3]), kill(610.0, 3, 8, [1])],
            # One kill alone is no fight; nor two at once across the map, nor a trade.
            12: [
                kill(725.0, 6, 1, []),
                kill(785.0, 4, 9, [], place=(2000, 2000)),
                kill(786.0, 10, 5, [], place=(12000, 12000)),
                kill(845.0, 8, 3, [7]),
                kill(850.0, 2, 7, [8]),
            ],
        }
    )
    recording = write_scored_recording(
        tmp_path, players_at(are_positions_given=True), timeline=timeline
    )
    score = score_fights(read_recorded_game(recording), fixture_patch_stats())
    assert score is not None
    assert (score.estimator, score.sample_count, score.measure) == (
        "fights",
        1,
        "fight_brier_score",
    )
    # Three level-9 champions against two: your team was likely to win it, and did. The chance is
    # 68% since the steepness is trained (1.3); by the first guess, 2, it was above it.
    assert 0.0 < score.value < 0.15
    assert score.describe().startswith("fights: 1 fights, Brier score 0.1")


def test_without_the_patchs_stats_fights_are_not_scored(tmp_path: Path) -> None:
    timeline = game_timeline(
        events_by_minute={10: [kill(605.0, 1, 7, [2, 3]), kill(610.0, 3, 8, [1])]}
    )
    recording = write_scored_recording(
        tmp_path, players_at(are_positions_given=True), timeline=timeline
    )
    assert score_fights(read_recorded_game(recording), None) is None


def test_objective_contests_are_scored_on_your_teams_takes(tmp_path: Path) -> None:
    timeline = game_timeline(
        events_by_minute={
            # Your team takes Dragon at 10:30 while Zed (8) dies at the pit: contested.
            10: [
                monster_kill(630.0, 100, "DRAGON", "FIRE_DRAGON"),
                kill(625.0, 2, 8, [], place=(9800, 4500)),
            ],
            # Their team takes Dragon at 12:30: not your take, not scored.
            12: [monster_kill(750.0, 200, "DRAGON", "WATER_DRAGON")],
            # Your team takes the next Dragon at 15:00 with nobody in its way.
            14: [monster_kill(870.0, 100, "DRAGON", "EARTH_DRAGON")],
        }
    )
    recording = write_scored_recording(
        tmp_path, players_at(are_positions_given=True), timeline=timeline
    )
    score = score_contests(read_recorded_game(recording), fixture_patch_stats())
    assert score is not None
    assert (score.estimator, score.sample_count, score.measure) == (
        "objective contests",
        2,
        "contest_brier_score",
    )
    assert 0.0 < score.value < 1.0
    assert score.describe().startswith("objective contests: 2 takes, Brier score ")


def test_without_the_patchs_stats_contests_are_not_scored(tmp_path: Path) -> None:
    timeline = game_timeline(events_by_minute={10: [monster_kill(630.0, 100, "DRAGON")]})
    recording = write_scored_recording(
        tmp_path, players_at(are_positions_given=True), timeline=timeline
    )
    assert score_contests(read_recorded_game(recording), None) is None


def fit_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    patch_data_directory = tmp_path / "patch-data"
    PatchStatsStore(patch_data_directory).save("16.19.1", FIXTURE_FILES)
    monkeypatch.setenv("LEAGUEASYMODE_PATCH_DATA_DIRECTORY", str(patch_data_directory))
    monkeypatch.setenv("LEAGUEASYMODE_DOWNLOAD_PATCH_STATS", "false")
    weights_path = tmp_path / "model-weights.json"
    monkeypatch.setenv("LEAGUEASYMODE_MODEL_WEIGHTS", str(weights_path))
    return weights_path


def test_fit_needs_twenty_games(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    weights_path = fit_settings(tmp_path, monkeypatch)
    recording = write_scored_recording(
        tmp_path,
        DEFAULT_PLAYERS,
        winning_team_id=100,
        queue_id=RANKED_SOLO_QUEUE_ID,
        created_at_milliseconds=NEW_GAME_AT,
    )
    assert main(["fit", str(recording), "--write"]) == 0
    printed = capsys.readouterr().out
    assert (
        "win chance: needs 20 Rift games newer than the built-in weights (2026-12-27), "
        "has 1 beside 0 older ones"
    ) in printed
    assert (
        "fights: needs 20 recorded games with fights newer than the built-in weights "
        "(2026-12-27), has 0 beside 0 older ones"
    ) in printed
    assert "no stats for the patch" not in printed
    assert (
        "the engine uses: win chance, the built-in weights; fights, the built-in weights" in printed
    )
    assert not weights_path.exists()


def test_fit_refits_on_twenty_games_and_writes_what_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    weights_path = fit_settings(tmp_path, monkeypatch)
    # An earlier fit: today's games judge its win chance, and are too few to judge its fights.
    earlier = ModelWeights(
        win_rules=dataclasses.replace(WIN_CHANCE_RULES, blue_side_weight=0.4),
        fight_rules=dataclasses.replace(FIGHT_RULES, steepness=1.1),
    )
    save_model_weights(weights_path, earlier)
    recordings = []
    for index in range(MIN_GAMES_TO_FIT):
        directory = tmp_path / f"game-{index}"
        directory.mkdir()
        # Ahri's team, behind on gold in every built game, wins one game in ten.
        recordings.append(
            str(
                write_scored_recording(
                    directory,
                    DEFAULT_PLAYERS,
                    winning_team_id=100 if index % 10 == 0 else 200,
                    queue_id=RANKED_SOLO_QUEUE_ID,
                    created_at_milliseconds=NEW_GAME_AT + index,
                )
            )
        )
    assert main(["fit", *recordings, "--write"]) == 0
    printed = capsys.readouterr().out
    win_line = next(line for line in printed.splitlines() if line.startswith("win chance:"))
    assert win_line.startswith("win chance: 20 games, 320 samples: built-in 0.")
    assert win_line.endswith("(each game held out): kept")
    assert (
        f"wrote {weights_path}; the engine uses: win chance, this fit's weights; fights, an "
        "earlier fit's weights"
    ) in printed
    weights = load_model_weights(weights_path)
    assert weights is not None
    assert weights.fight_rules == earlier.fight_rules
    # Your blue side won less than the built-in weights expected: the fit leans against it.
    assert weights.win_rules.blue_side_weight < WIN_CHANCE_RULES.blue_side_weight
    # Without --write the same fit is kept in word only.
    weights_path.unlink()
    assert main(["fit", *recordings]) == 0
    printed_again = capsys.readouterr().out
    assert "(each game held out): kept" in printed_again
    assert "add --write to use what was kept" in printed_again
    assert not weights_path.exists()


def test_fit_says_when_a_patchs_stats_are_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fit_settings(tmp_path, monkeypatch)
    monkeypatch.setenv("LEAGUEASYMODE_PATCH_DATA_DIRECTORY", str(tmp_path / "no-patch-data"))
    recording = write_scored_recording(tmp_path, DEFAULT_PLAYERS, winning_team_id=100)
    assert main(["fit", str(recording)]) == 0
    assert (
        "no stats for the patch of 1 of 1 recordings: their fights could not be weighed"
    ) in capsys.readouterr().out


def test_fit_says_how_many_games_it_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fit_settings(tmp_path, monkeypatch)
    recordings = []
    for index, (game_mode, last_minute) in enumerate(
        (("PRACTICETOOL", 15), ("CLASSIC", 4), ("CLASSIC", 15))
    ):
        directory = tmp_path / f"game-{index}"
        directory.mkdir()
        recordings.append(
            str(
                write_scored_recording(
                    directory,
                    DEFAULT_PLAYERS,
                    winning_team_id=100,
                    game_mode=game_mode,
                    last_minute=last_minute,
                    queue_id=RANKED_SOLO_QUEUE_ID,
                    created_at_milliseconds=NEW_GAME_AT + index,
                )
            )
        )
    assert main(["fit", *recordings]) == 0
    printed = capsys.readouterr().out
    assert (
        "2 of 3 recordings' own games left out: remakes and Practice Tool games teach nothing"
    ) in printed
    assert "(2026-12-27), has 1 beside 0 older ones" in printed


def test_fit_says_when_an_earlier_fit_stays_in_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    weights_path = fit_settings(tmp_path, monkeypatch)
    earlier = ModelWeights(fight_rules=dataclasses.replace(FIGHT_RULES, steepness=1.1))
    save_model_weights(weights_path, earlier)
    recording = write_scored_recording(tmp_path, DEFAULT_PLAYERS, winning_team_id=100)
    assert main(["fit", str(recording), "--write"]) == 0
    printed = capsys.readouterr().out
    assert (
        "the engine uses: win chance, the built-in weights; fights, an earlier fit's weights"
    ) in printed
    assert "wrote" not in printed
    assert load_model_weights(weights_path) == earlier


def test_a_scored_game_is_kept_in_the_history_and_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fit_settings(tmp_path, monkeypatch)
    history_path = tmp_path / "accuracy-history.jsonl"
    monkeypatch.setenv("LEAGUEASYMODE_ACCURACY_HISTORY", str(history_path))
    assert main(["history"]) == 0
    assert "no game scored yet" in capsys.readouterr().out
    recording = write_scored_recording(
        tmp_path, players_at(are_positions_given=True, level=1), winning_team_id=100
    )
    assert main(["score", str(recording), "--keep"]) == 0
    capsys.readouterr()
    history = read_accuracy_history(history_path)
    assert [game.recording_name for game in history] == [recording.name]
    assert (history[0].game_id, history[0].game_version) == (GAME_ID, "16.19.712.1234")
    assert [score.estimator for score in history[0].scores][:2] == ["roles", "combat stats (yours)"]
    assert main(["history"]) == 0
    printed = capsys.readouterr().out
    assert "roles: last game 100%; 1 games 100%" in printed


async def test_a_game_is_scored_by_the_numbers_it_was_played_with(tmp_path: Path) -> None:
    async def load_patch_stats(_game_version: str | None) -> PatchStats | None:
        return fixture_patch_stats()

    recording = recording_with_a_fight(tmp_path)
    sure = ModelWeights(
        win_rules=dataclasses.replace(WIN_CHANCE_RULES, blue_side_weight=3.0),
        fight_rules=dataclasses.replace(FIGHT_RULES, steepness=9.0),
    )
    values: list[dict[str, float]] = []
    first_chances: list[float] = []
    for name, weights in (("built-in", None), ("trained", sure)):
        history_path, summary_path = tmp_path / f"{name}.jsonl", tmp_path / f"{name}.json"
        await after_the_game(
            recording,
            load_patch_stats,
            history_path=history_path,
            summary_path=summary_path,
            weights=weights,
        )
        (game,) = read_accuracy_history(history_path)
        values.append({score.estimator: score.value for score in game.scores})
        summary = GameSummary.model_validate_json(summary_path.read_text())
        first_chances.append(summary.win_chance[0].value)
    # Your team, the blue one, won the game and its fight: the second numbers were surer of both.
    assert values[1]["win chance"] < values[0]["win chance"]
    assert values[1]["fights"] < values[0]["fights"]
    assert first_chances[1] > first_chances[0]


def test_an_arams_fights_are_scored_by_the_trained_steepness(tmp_path: Path) -> None:
    game = read_recorded_game(recording_with_a_fight(tmp_path, ARAM_QUEUE_ID, map_number=12))
    sure = ModelWeights(fight_rules=dataclasses.replace(FIGHT_RULES, steepness=9.0))
    scores = [
        {score.estimator: score.value for score in score_game(game, fixture_patch_stats(), weights)}
        for weights in (None, sure)
    ]
    assert "win chance" not in scores[0]
    assert scores[1]["fights"] < scores[0]["fights"]


def test_a_game_scored_by_hand_uses_the_numbers_in_use_now(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = recording_with_a_fight(tmp_path)
    weights_path = tmp_path / "model-weights.json"
    monkeypatch.setenv("LEAGUEASYMODE_MODEL_WEIGHTS", str(weights_path))
    monkeypatch.setenv("LEAGUEASYMODE_PATCH_DATA_DIRECTORY", str(tmp_path / "patch-data"))
    monkeypatch.setenv("LEAGUEASYMODE_DOWNLOAD_PATCH_STATS", "false")
    printed: list[str] = []
    for blue_side_weight in (3.0, -3.0):
        save_model_weights(
            weights_path,
            ModelWeights(
                win_rules=dataclasses.replace(WIN_CHANCE_RULES, blue_side_weight=blue_side_weight)
            ),
        )
        assert main(["score", str(recording)]) == 0
        printed.append(capsys.readouterr().out)
    assert printed[0] != printed[1]


async def test_a_game_recorded_while_running_is_scored_and_summed_up(tmp_path: Path) -> None:
    recording = write_scored_recording(tmp_path, players_at(are_positions_given=True, level=1))
    history_path = tmp_path / "history" / "accuracy-history.jsonl"

    async def load_patch_stats(game_version: str | None) -> PatchStats | None:
        assert game_version == "16.19.712.1234"
        return fixture_patch_stats()

    summary_path = tmp_path / "history" / "last-game.json"
    await after_the_game(
        recording, load_patch_stats, history_path=history_path, summary_path=summary_path
    )
    (game,) = read_accuracy_history(history_path)
    assert game.recording_name == recording.name
    assert "combat stats (yours)" in [score.estimator for score in game.scores]
    summary = GameSummary.model_validate_json(summary_path.read_text())
    assert summary.recording_name == recording.name


def test_the_list_of_estimators_is_every_name_the_harness_scores() -> None:
    source = (Path(__file__).parents[1] / "src" / "leagueasymode" / "scoring.py").read_text()
    assert set(re.findall(r'estimator="([^"]+)"', source)) == ESTIMATOR_NAMES


def remade_details() -> JsonValue:
    # As the two recorded remakes' details say it (both ended at 1:15).
    details = game_details({seed.champion_name: seed.position for seed in DEFAULT_PLAYERS})
    assert isinstance(details, dict) and isinstance(details["participants"], list)
    for participant in details["participants"]:
        assert isinstance(participant, dict)
        participant["stats"] = {"gameEndedInEarlySurrender": True}
    return details


def recording_in(
    directory: Path,
    *,
    game_mode: str = "CLASSIC",
    details: JsonValue | None = None,
    last_minute: int = 15,
) -> Path:
    directory.mkdir()
    return write_scored_recording(
        directory,
        players_at(are_positions_given=True, level=1),
        game_mode=game_mode,
        details=details,
        last_minute=last_minute,
    )


def test_a_remake_and_a_practice_tool_game_are_not_games_for_the_thresholds(
    tmp_path: Path,
) -> None:
    def counts(recording: Path) -> bool:
        return counts_toward_thresholds(read_recorded_game(recording))

    assert counts(recording_in(tmp_path / "whole"))
    assert not counts(recording_in(tmp_path / "practice", game_mode="PRACTICETOOL"))
    assert not counts(recording_in(tmp_path / "remake", details=remade_details(), last_minute=1))
    # A game that long is not a remake, whatever its details lack; one that short is, even when
    # the client never gave its details.
    assert counts(recording_in(tmp_path / "no-details", details={}))
    assert not counts(recording_in(tmp_path / "short", details={}, last_minute=1))


def test_the_thresholds_command_leaves_out_remakes_and_practice_tool_games(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fit_settings(tmp_path, monkeypatch)
    recordings = [
        recording_in(tmp_path / "whole"),
        recording_in(tmp_path / "practice", game_mode="PRACTICETOOL"),
        recording_in(tmp_path / "remake", details=remade_details(), last_minute=1),
    ]
    thresholds_path = tmp_path / "accuracy_thresholds.json"
    recording_arguments = [str(recording) for recording in recordings]
    assert main(["thresholds", *recording_arguments, "--file", str(thresholds_path)]) == 0
    printed = capsys.readouterr().out
    assert "no estimator has 20 games yet: roles has 1" in printed
    assert "2 of 3 recordings left out: remakes and Practice Tool games" in printed


def test_thresholds_need_twenty_games(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fit_settings(tmp_path, monkeypatch)
    thresholds_path = tmp_path / "accuracy_thresholds.json"
    recording = write_scored_recording(tmp_path, players_at(are_positions_given=True, level=1))
    assert main(["thresholds", str(recording), "--file", str(thresholds_path), "--write"]) == 0
    printed = capsys.readouterr().out
    assert "no estimator has 20 games yet: roles has 1" in printed
    assert not thresholds_path.exists()


@pytest.mark.parametrize("items_payload", [None, {"not": "a list of items"}])
def test_a_recording_without_its_item_list_keeps_no_gold_once_someone_holds_an_item(
    tmp_path: Path, items_payload: JsonValue | None
) -> None:
    # As the engine shows none: the scoreboard's price of an item is what combining its parts
    # costs, so gold built on it would be scored, drawn and taught thousands short.
    game = read_recorded_game(
        write_scored_recording(
            tmp_path, DEFAULT_PLAYERS, zed_buys_at_minute=5, items_payload=items_payload
        )
    )
    every_minute = list(range(16))
    assert sorted(game.minute_gold_estimates) == [0, 1, 2, 3, 4]
    assert sorted(game.minute_level_estimates) == every_minute
    assert sorted(game.minute_win_features) == every_minute
    # The win chance is given no gold lead for those minutes, as the engine gives it none.
    assert {game.minute_win_features[minute].team_gold_scale for minute in (5, 10, 15)} == {0.0}


def test_a_recording_with_its_item_list_keeps_the_gold_of_every_minute(tmp_path: Path) -> None:
    game = read_recorded_game(
        write_scored_recording(
            tmp_path,
            DEFAULT_PLAYERS,
            zed_buys_at_minute=5,
            items_payload=ITEMS_FOR_THE_BUILD_PATH,
        )
    )
    assert sorted(game.minute_gold_estimates) == list(range(16))
    assert all(game.minute_win_features[minute].team_gold_scale > 0 for minute in (5, 10, 15))


def test_a_minute_that_keeps_no_gold_still_starts_with_its_first_answer(tmp_path: Path) -> None:
    # No item list and an item held, so the minute keeps no gold. It starts with its first answer
    # all the same: three come within its first two seconds, and Garen gains a level in each.
    writer = RecordingWriter(tmp_path / "game.jsonl", keyframe_interval_seconds=60.0)
    writer.write_started(
        started_at=datetime.datetime(2026, 10, 8, tzinfo=datetime.UTC),
        recorder_version="test",
        poll_interval_seconds=0.5,
    )
    for path, payload in [
        (GAMEFLOW_SESSION_PATH, gameflow_session()),
        (CHAMPION_SUMMARY_PATH, champion_summary()),
    ]:
        writer.write_client_resource(received_at_seconds=0.0, path=path, payload=payload)
    for answer, game_time_seconds in enumerate((60.0, 60.5, 61.0)):
        players = tuple(
            dataclasses.replace(
                seed,
                level=1 + answer if seed.champion_name == "Garen" else seed.level,
                items=((1036, "Long Sword", 350),) if seed.champion_name == "Zed" else seed.items,
            )
            for seed in DEFAULT_PLAYERS
        )
        writer.write_snapshot(
            received_at_seconds=game_time_seconds,
            payload=all_game_data(game_time_seconds, players=players),
        )
    writer.write_ended(received_at_seconds=100.0, reason="game ended")
    game = read_recorded_game(writer.close())
    assert 1 not in game.minute_gold_estimates
    start = game.minute_win_features[1]
    assert (start.game_minutes, start.level_lead) == (1.0, 0)
