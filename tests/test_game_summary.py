import datetime
import json
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from data_dragon_fixtures import fixture_patch_stats
from game_payloads import (
    DEFAULT_PLAYERS,
    all_game_data,
    champion_kill_event,
    dragon_kill_event,
    game_end_event,
    inhibitor_killed_event,
    turret_killed_event,
)
from games_with_deaths import FIVE_FALL, THREE_DOWN, Downtimes, answers_until
from leagueasymode.game_state import GameSnapshot
from leagueasymode.game_summary import (
    GameSummary,
    SummaryDeath,
    SummaryLead,
    SummaryMoment,
    SummaryOverstay,
    SummaryPoint,
    feed_moments,
    game_summary,
    win_swings,
)
from leagueasymode.recorder import GAME_DETAILS_PATH_TEMPLATE
from leagueasymode.recording.writer import RecordingWriter
from leagueasymode.scoring import read_recorded_game, score_game
from recorded_games import game_timeline, usual_gold, write_scored_recording

SCHEMA_PATH: Final = Path(__file__).parents[1] / "overlay" / "web" / "game_summary.schema.json"


def horde_kill_event(event_id: int, event_time: float, killer_name: str) -> dict[str, JsonValue]:
    return {
        "EventID": event_id,
        "EventName": "HordeKill",
        "EventTime": event_time,
        "KillerName": killer_name,
        "Assisters": [],
    }


FEED: Final = [
    dragon_kill_event(1, 330.0, "Jungle Diff"),
    champion_kill_event(2, 400.0, "Shadow Step", "Ahri", []),
    horde_kill_event(3, 500.0, "Gank Plz"),
    turret_killed_event(4, 610.0, "Turret_TChaos_L2_P3_1_0", "Garen Main"),
]


def summary_of(tmp_path: Path) -> GameSummary:
    recording = write_scored_recording(
        tmp_path,
        DEFAULT_PLAYERS,
        timeline=game_timeline(),
        winning_team_id=100,
        feed_events=FEED,
    )
    game = read_recorded_game(recording)
    return game_summary(recording.name, game, score_game(game, fixture_patch_stats()))


def test_the_summary_says_who_won_with_what_and_for_how_long(tmp_path: Path) -> None:
    summary = summary_of(tmp_path)
    assert (summary.result, summary.champion_name, summary.duration_seconds) == (
        "win",
        "Ahri",
        900.0,
    )
    assert summary.recording_name == "game.jsonl.xz"


def test_the_feed_becomes_the_games_moments_from_your_side(tmp_path: Path) -> None:
    moments = [(moment.kind, moment.side, moment.text) for moment in summary_of(tmp_path).moments]
    assert moments == [
        ("dragon", "ally", "your team took the Fire dragon"),
        ("kill", "enemy", "Zed killed Ahri"),
        ("voidgrubs", "enemy", "their team took the Voidgrubs"),
        ("turret", "ally", "your team took their top outer turret"),
    ]


@pytest.mark.parametrize("game_mode", ["KIWI", "SWIFTPLAY"])
def test_a_structure_a_minion_took_is_the_other_teams_moment(game_mode: str) -> None:
    # Minions took 5 of the 184 turrets of the recorded games of ARAM: Mayhem, and a turret or an
    # inhibitor in 5 of Swiftplay's 28. What Swiftplay fells by itself, nobody took.
    feed = [
        turret_killed_event(1, 600.0, "Turret_TOrder_L1_P3_1_0", "Minion_T200L1S04N0007"),
        inhibitor_killed_event(2, 900.0, "Inhib_TChaos_L1_P1_1_0", "Minion_T100L1S09N0002"),
        turret_killed_event(3, 1000.0, "Turret_TOrder_L1_P2_1_0", "Turret_TOrder_L1_P2_1_0"),
        inhibitor_killed_event(4, 1001.0, "Inhib_TOrder_L1_P1_1_0", "Unknown"),
    ]
    snapshot = GameSnapshot.model_validate(all_game_data(1100.0, events=feed, game_mode=game_mode))
    assert [(moment.kind, moment.side, moment.text) for moment in feed_moments(snapshot)] == [
        ("turret", "enemy", "their team took your mid outer turret"),
        ("inhibitor", "ally", "your team took their mid inhibitor"),
    ]


def test_the_win_chance_and_the_gold_lead_come_minute_by_minute(tmp_path: Path) -> None:
    summary = summary_of(tmp_path)
    assert [point.minute for point in summary.win_chance] == list(range(16))
    assert all(0.0 < point.value < 1.0 for point in summary.win_chance)
    # The first five players are yours, and the timeline's gold says how far they lead.
    assert [point.value for point in summary.gold_lead_true] == [
        sum(gold.total_gold for gold in usual_gold(minute)[:5])
        - sum(gold.total_gold for gold in usual_gold(minute)[5:])
        for minute in range(16)
    ]
    assert len(summary.gold_lead_estimated) == 16
    assert len(summary.swings) == 3


def test_every_estimator_scored_is_in_the_summary(tmp_path: Path) -> None:
    summary = summary_of(tmp_path)
    estimators = [score.estimator for score in summary.scores]
    assert "win chance" in estimators
    win_score = next(score for score in summary.scores if score.estimator == "win chance")
    assert win_score.text.startswith("win chance: 16 minutes, Brier score")


def test_off_the_rift_the_summary_tells_each_of_your_deaths(tmp_path: Path) -> None:
    writer = RecordingWriter(tmp_path / "game.jsonl")
    writer.write_started(
        started_at=datetime.datetime(2026, 11, 6, tzinfo=datetime.UTC),
        recorder_version="test",
        poll_interval_seconds=0.5,
    )
    downtimes: dict[str, Downtimes] = {
        "Ahri": [(40.0, 52.0), (110.0, 130.0)],
        "Garen": [(103.0, 125.0)],
    }
    for number, answer in enumerate(answers_until(150.0, downtimes)):
        writer.write_snapshot(received_at_seconds=number / 2, payload=answer)
    writer.write_ended(received_at_seconds=80.0, reason="game ended")
    recording = writer.close()
    summary = game_summary(recording.name, read_recorded_game(recording), [])
    assert summary.deaths == [
        SummaryDeath(
            died_at_seconds=40.0,
            back_at_seconds=52.0,
            ally_count=5,
            enemy_count=5,
            outnumbered_seconds=None,
            has_come_back_to_it=False,
        ),
        SummaryDeath(
            died_at_seconds=110.0,
            back_at_seconds=130.0,
            ally_count=4,
            enemy_count=5,
            outnumbered_seconds=7.0,
            has_come_back_to_it=False,
        ),
    ]


def test_on_the_rift_the_summary_tells_no_deaths(tmp_path: Path) -> None:
    # "3 v 4" says little of a death in a side lane.
    assert summary_of(tmp_path).deaths is None


def lead_summaries(
    tmp_path: Path,
    downtimes: dict[str, Downtimes],
    *,
    end_seconds: float,
    winning_team_id: int | None,
    has_surrendered: bool = False,
) -> list[SummaryLead]:
    """The big leads of an invented game in which their outer turret falls at 0:30.

    It answers for six seconds more after its end, as real ones do on the victory screen.
    """
    writer = RecordingWriter(tmp_path / "game.jsonl")
    writer.write_started(
        started_at=datetime.datetime(2026, 11, 6, tzinfo=datetime.UTC),
        recorder_version="test",
        poll_interval_seconds=0.5,
    )
    fall = turret_killed_event(900, 30.0, "Turret_TChaos_L1_P3_353_0", "Garen Main")
    answers = answers_until(
        end_seconds + 6.0, downtimes, other_events=[fall, game_end_event(end_seconds)]
    )
    for number, answer in enumerate(answers):
        writer.write_snapshot(received_at_seconds=number / 2, payload=answer)
    writer.write_client_resource(
        received_at_seconds=100.0,
        path=GAME_DETAILS_PATH_TEMPLATE.format(game_id=7_300_000_000),
        payload={
            "teams": [
                {"teamId": team_id, "win": "Win" if team_id == winning_team_id else "Fail"}
                for team_id in ((100, 200) if winning_team_id is not None else ())
            ],
            "participants": [
                {"participantId": number, "stats": {"gameEndedInSurrender": has_surrendered}}
                for number in range(1, 11)
            ],
        },
    )
    writer.write_ended(received_at_seconds=100.0, reason="game ended")
    recording = writer.close()
    summary = game_summary(recording.name, read_recorded_game(recording), [])
    assert summary.big_leads is not None
    return summary.big_leads


def test_in_aram_the_summary_tells_each_big_lead_and_what_staying_cost(tmp_path: Path) -> None:
    assert lead_summaries(
        tmp_path, {**THREE_DOWN, **FIVE_FALL}, end_seconds=100.0, winning_team_id=100
    ) == [
        SummaryLead(
            opened_at_seconds=22.0,
            ally_count=5,
            enemy_count=2,
            buildings=["outer_turret"],
            last_fell_at_seconds=30.0,
            # Won, but long after it.
            is_game_won=False,
            overstay=SummaryOverstay(
                began_at_seconds=47.0,
                ally_count=5,
                enemy_count=2,
                dead_count=5,
                last_death_at_seconds=54.0,
                buildings_lost=[],
            ),
        )
    ]


@pytest.mark.parametrize(
    ("winning_team_id", "has_surrendered", "buildings", "last_fell_at", "is_game_won"),
    [
        # The feed has no entry for a nexus: that it fell is read from how the game ended.
        pytest.param(100, False, ["outer_turret", "nexus"], 40.0, True, id="won"),
        pytest.param(100, True, ["outer_turret"], 30.0, True, id="won by their surrender"),
        pytest.param(200, False, ["outer_turret"], 30.0, False, id="lost"),
        pytest.param(None, False, ["outer_turret"], 30.0, False, id="the result is not known"),
    ],
)
def test_a_lead_the_game_ends_in_took_the_nexus_when_it_was_won_without_a_surrender(
    tmp_path: Path,
    winning_team_id: int | None,
    buildings: list[str],
    last_fell_at: float,
    *,
    has_surrendered: bool,
    is_game_won: bool,
) -> None:
    (lead,) = lead_summaries(
        tmp_path,
        THREE_DOWN,
        end_seconds=40.0,
        winning_team_id=winning_team_id,
        has_surrendered=has_surrendered,
    )
    assert (lead.buildings, lead.last_fell_at_seconds, lead.is_game_won) == (
        buildings,
        last_fell_at,
        is_game_won,
    )


@pytest.mark.parametrize(
    ("winning_team_id", "has_surrendered", "buildings_lost"),
    [(200, False, ["nexus"]), (200, True, []), (100, False, [])],
)
def test_an_overstay_the_game_was_lost_in_cost_the_nexus(
    tmp_path: Path, winning_team_id: int, buildings_lost: list[str], *, has_surrendered: bool
) -> None:
    (lead,) = lead_summaries(
        tmp_path,
        {**THREE_DOWN, **FIVE_FALL},
        end_seconds=70.0,
        winning_team_id=winning_team_id,
        has_surrendered=has_surrendered,
    )
    assert lead.overstay is not None
    assert lead.overstay.buildings_lost == buildings_lost


def test_on_the_rift_the_summary_tells_no_big_leads(tmp_path: Path) -> None:
    assert summary_of(tmp_path).big_leads is None


def moment_at(game_time_seconds: float, text: str) -> SummaryMoment:
    return SummaryMoment(game_time_seconds=game_time_seconds, kind="kill", side="ally", text=text)


def test_the_biggest_swings_name_what_happened_in_their_minute() -> None:
    chances = [0.5, 0.52, 0.7, 0.68, 0.4, 0.42]
    series = [SummaryPoint(minute=minute, value=value) for minute, value in enumerate(chances)]
    moments = [moment_at(100.0, "first"), moment_at(200.0, "second"), moment_at(230.0, "third")]
    swings = win_swings(series, moments, count=2)
    assert [swing.minute for swing in swings] == [4, 2]
    assert [swing.change for swing in swings] == pytest.approx([-0.28, 0.18])
    # Minute 2's swing is from 1:00 to 2:00; minute 4's from 3:00 to 4:00.
    assert swings[1].moments == ["first"]
    assert swings[0].moments == ["second", "third"]


def test_the_pages_contract_file_is_current() -> None:
    # overlay/web/src/summary.ts mirrors this schema. When the contract changes, run:
    # uv run python -m leagueasymode.game_summary > overlay/web/game_summary.schema.json
    assert json.loads(SCHEMA_PATH.read_text()) == GameSummary.model_json_schema()


def test_a_minute_whose_items_cannot_be_priced_draws_no_estimated_gold_lead(
    tmp_path: Path,
) -> None:
    # The recording holds no item list and Zed buys at 5:00: from then on the gold cannot be
    # priced, and a lead of 0 drawn there would read as an even game.
    recording = write_scored_recording(tmp_path, DEFAULT_PLAYERS, zed_buys_at_minute=5)
    game = read_recorded_game(recording)
    summary = game_summary(recording.name, game, score_game(game, fixture_patch_stats()))
    assert [point.minute for point in summary.gold_lead_estimated] == [0, 1, 2, 3, 4]
    assert [point.minute for point in summary.win_chance] == list(range(16))
