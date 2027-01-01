"""The last game kept for its case after the game, and `/case` serving it (phase 11.3)."""

import asyncio
import dataclasses
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import aiohttp
from aiohttp import web
from pydantic import JsonValue

from client_game_payloads import (
    CHAMPIONS,
    HOWLING_ABYSS_MAP_ID,
    SUMMONERS_RIFT_MAP_ID,
    carried_game_payload,
    details_payload,
    end_of_game_payload,
    real_shaped_details,
    summary_payload,
    timeline_payload,
)
from data_dragon_fixtures import fixture_patch_stats
from game_payloads import ACTIVE_PLAYER_INDEX, DEFAULT_PLAYERS, all_game_data, champion_kill_event
from leagueasymode.cli import _keep_quick_roast, after_the_game
from leagueasymode.data_dragon import PatchStats
from leagueasymode.engine import OverlayEngine
from leagueasymode.friends import FriendsList
from leagueasymode.game_api import GameApiClient
from leagueasymode.game_state import GameSnapshot
from leagueasymode.overlay_server import create_overlay_application
from leagueasymode.overlay_state import OverlayPreferences
from leagueasymode.patch_data import CHAMPION_SUMMARY_PATH
from leagueasymode.recorder import (
    END_OF_GAME_STATS_PATH,
    GAME_DETAILS_PATH_TEMPLATE,
    TIMELINE_PATH_TEMPLATE,
)
from leagueasymode.roast.case import CaseOptions, build_case
from leagueasymode.roast.case_view import case_view
from leagueasymode.roast.end_of_game import quick_game_roast
from leagueasymode.roast.exhibits import Exhibit
from leagueasymode.roast.last_game import LastGameRoast, last_game_roast, roast_path_beside
from leagueasymode.roast.rules import LaneRules, RoastRules
from leagueasymode.scoring import read_recorded_game
from local_servers import serve, unused_local_url
from recorded_games import game_details, game_timeline, players_at, write_scored_recording

CLIENT_GAME_ID: Final = 9000000202
# Ahri, the active player of the built games, is their third participant.
AHRI_ID: Final = 3
LEBLANC_ID: Final = 8
# The statistics no recorded details hold: only the end-of-game stats give them.
ONLY_IN_THE_END_OF_GAME_STATS: Final = frozenset(
    {"time_dead", "enemy_missing_pings", "all_in_pings", "control_wards"}
)


def snapshot_as(game_name: str, tag_line: str) -> GameSnapshot:
    """An answer of the game's API whose active player has this Riot ID."""
    players = tuple(
        dataclasses.replace(seed, riot_id_game_name=game_name, riot_id_tag_line=tag_line)
        if index == ACTIVE_PLAYER_INDEX
        else seed
        for index, seed in enumerate(DEFAULT_PLAYERS)
    )
    return GameSnapshot.model_validate(all_game_data(600.0, players=players))


def client_resources(details: JsonValue, timeline: JsonValue | None = None) -> dict[str, JsonValue]:
    return {
        CHAMPION_SUMMARY_PATH: summary_payload(),
        GAME_DETAILS_PATH_TEMPLATE.format(game_id=CLIENT_GAME_ID): details,
        TIMELINE_PATH_TEMPLATE.format(game_id=CLIENT_GAME_ID): timeline or timeline_payload(),
    }


def full_case(
    details: JsonValue,
    end_of_game_stats: JsonValue | None = None,
    *,
    timeline: JsonValue | None = None,
) -> LastGameRoast:
    """The full case on Ahri's machine, from a recording that may hold the end-of-game stats."""
    recorded = client_resources(details, timeline)
    if end_of_game_stats is not None:
        recorded[END_OF_GAME_STATS_PATH] = end_of_game_stats
    roast = last_game_roast(recorded, snapshot_as("Player 3", "TEST"), lane_rules=LaneRules())
    assert roast is not None
    assert roast.defendant_participant_id == AHRI_ID
    return roast


def template_ids(roast: LastGameRoast, *, target: str = "team", spice: int = 1) -> list[str]:
    """The templates that write the lines of a case about a target."""
    case = build_case(
        list(roast.game.players),
        roast.game.ledger,
        roast.defendant_participant_id,
        remade=roast.game.remade,
        options=CaseOptions(target=target, spice=spice),
        rules=RoastRules(),
    )
    return [line.template_id for line in case.lines]


def players_of(end_of_game_stats: JsonValue, team_index: int) -> list[JsonValue]:
    """One team's players in the end-of-game stats, to change where they are."""
    assert isinstance(end_of_game_stats, dict)
    teams = end_of_game_stats["teams"]
    assert isinstance(teams, list)
    team = teams[team_index]
    assert isinstance(team, dict)
    players = team["players"]
    assert isinstance(players, list)
    return players


def keys_named(exhibits: Mapping[str, Exhibit], exhibit_name: str) -> list[str]:
    """The keys of one statistic's exhibits, such as every player's "time_dead/p<id>"."""
    return sorted(key for key in exhibits if key.split("/")[0] == exhibit_name)


async def no_patch_stats(_game_version: str | None) -> PatchStats | None:
    return fixture_patch_stats()


def test_the_player_here_is_found_by_their_riot_id() -> None:
    roast = last_game_roast(
        client_resources(details_payload()),
        snapshot_as("PLAYER 8", "test"),
        lane_rules=LaneRules(),
    )
    assert roast is not None
    assert roast.defendant_participant_id == LEBLANC_ID
    assert len(roast.game.players) == 10


def test_without_names_the_player_here_is_found_by_team_and_champion(tmp_path: Path) -> None:
    recording = write_scored_recording(
        tmp_path, players_at(are_positions_given=True), timeline=game_timeline()
    )
    game = read_recorded_game(recording)
    roast = last_game_roast(
        game.client_resources, game.minute_snapshots[-1], lane_rules=LaneRules()
    )
    assert roast is not None
    assert roast.defendant_participant_id == AHRI_ID
    assert [player.champion for player in roast.game.players][AHRI_ID - 1] == "Ahri"


def test_a_game_not_of_two_teams_of_five_has_no_case() -> None:
    details = details_payload()
    assert isinstance(details, dict)
    participants = details["participants"]
    assert isinstance(participants, list)
    arena_details: dict[str, JsonValue] = {**details, "participants": participants[:8]}
    assert (
        last_game_roast(
            client_resources(arena_details), snapshot_as("Player 3", "TEST"), lane_rules=LaneRules()
        )
        is None
    )


def test_without_details_or_an_answer_there_is_no_case() -> None:
    resources = client_resources(details_payload())
    without_details = {
        path: payload for path, payload in resources.items() if "/games/" not in path
    }
    snapshot = snapshot_as("Player 3", "TEST")
    assert last_game_roast(without_details, snapshot, lane_rules=LaneRules()) is None
    assert last_game_roast(resources, None, lane_rules=LaneRules()) is None


def test_the_full_case_takes_the_time_dead_from_the_end_of_game_stats() -> None:
    exhibits = full_case(real_shaped_details(), end_of_game_payload()).game.ledger.exhibits
    assert exhibits["time_dead/p3"].value == 30 * (11 - 3)
    assert exhibits["time_dead/p3"].display == "4:00"
    assert exhibits["time_dead/p3"].source.kind == "game"
    assert exhibits["time_dead/p3"].source.path == "teams[0].players[2].stats.totalTimeSpentDead"
    assert len(keys_named(exhibits, "time_dead")) == 10


def test_a_grey_screen_line_of_the_quick_case_stays_in_the_full_case() -> None:
    quick = quick_game_roast(end_of_game_payload())
    assert quick is not None
    assert "self-grey-screen" in template_ids(quick)
    full = full_case(real_shaped_details(), end_of_game_payload())
    assert "self-grey-screen" in template_ids(full)


def test_a_line_the_stats_add_takes_the_place_of_a_later_one_about_the_same_teammate() -> None:
    # Ahri went 12/1/8, so her teammates are fair game, and of them only Jax had a short longest
    # life. A teammate is named in at most three lines of the team's case, in the templates' order.
    details = real_shaped_details()
    assert isinstance(details, dict)
    participants = details["participants"]
    assert isinstance(participants, list)
    for participant in participants:
        assert isinstance(participant, dict)
        stats = participant["stats"]
        assert isinstance(stats, dict)
        if participant["participantId"] == AHRI_ID:
            stats.update({"kills": 12, "deaths": 1, "assists": 8})
        elif participant["participantId"] in (2, 4, 5):
            stats["longestTimeSpentLiving"] = 900
    about_jax = ["deaths-receipt", "low-kill-participation", "short-lives"]
    assert [
        template_id for template_id in template_ids(full_case(details)) if template_id in about_jax
    ] == about_jax
    # The stats add the time Jax spent dead, whose template comes before the other two: it takes
    # one of his three places, and his last line, on his short lives, gives way.
    with_the_stats = template_ids(full_case(details, carried_game_payload()))
    assert [
        template_id for template_id in with_the_stats if template_id in [*about_jax, "grey-screen"]
    ] == ["deaths-receipt", "grey-screen", "low-kill-participation"]


def timeline_in_which_ahri_wins_her_lane() -> JsonValue:
    """The built timeline, with Ahri 400 gold a minute further ahead: her lane is won, the others
    are lost as they were."""
    timeline = timeline_payload()
    assert isinstance(timeline, dict)
    frames = timeline["frames"]
    assert isinstance(frames, list)
    for minute, frame in enumerate(frames):
        assert isinstance(frame, dict)
        participant_frames = frame["participantFrames"]
        assert isinstance(participant_frames, dict)
        ahris_frame = participant_frames[str(AHRI_ID)]
        assert isinstance(ahris_frame, dict)
        gold = ahris_frame["totalGold"]
        assert isinstance(gold, int)
        ahris_frame["totalGold"] = gold + 400 * minute
    return timeline


def test_a_full_case_with_the_end_of_game_stats_can_write_the_carry_line() -> None:
    # The line needs the carry index, and the index every teammate's time dead, which only the
    # end-of-game stats hold. Ahri won her lane here, so the verdict lets the line be written.
    details, timeline = real_shaped_details(), timeline_in_which_ahri_wins_her_lane()
    assert "carry-impossibility" not in template_ids(full_case(details, timeline=timeline))
    with_the_stats = full_case(details, end_of_game_payload(), timeline=timeline)
    assert "carry-impossibility" in template_ids(with_the_stats)


def test_the_carry_index_adds_the_teammates_time_dead_from_the_end_of_game_stats() -> None:
    exhibits = full_case(real_shaped_details(), end_of_game_payload()).game.ledger.exhibits
    assert exhibits["teammates_time_dead/p3"].value == 30 * (10 + 9 + 7 + 6)
    assert "carry_impossibility_index/p3" in exhibits


def test_players_are_matched_by_team_and_champion_not_by_their_order() -> None:
    stats = end_of_game_payload()
    for team_index in (0, 1):
        players_of(stats, team_index).reverse()
    exhibits = full_case(real_shaped_details(), stats).game.ledger.exhibits
    assert exhibits["time_dead/p3"].value == 30 * (11 - 3)
    assert exhibits["time_dead/p3"].source.path == "teams[0].players[2].stats.totalTimeSpentDead"
    assert exhibits["time_dead/p1"].value == 30 * (11 - 1)
    assert exhibits["time_dead/p1"].source.path == "teams[0].players[4].stats.totalTimeSpentDead"
    assert exhibits["time_dead/p6"].value == 30 * (11 - 6)
    assert exhibits["time_dead/p6"].source.path == "teams[1].players[4].stats.totalTimeSpentDead"


def test_the_same_champion_on_both_teams_is_matched_within_each_team() -> None:
    ahri_champion_id = CHAMPIONS[AHRI_ID][0]
    details = real_shaped_details()
    assert isinstance(details, dict)
    participants = details["participants"]
    assert isinstance(participants, list)
    sixth_participant = participants[5]
    assert isinstance(sixth_participant, dict)
    sixth_participant["championId"] = ahri_champion_id
    stats = end_of_game_payload()
    sixth_player = players_of(stats, 1)[0]
    assert isinstance(sixth_player, dict)
    sixth_player["championId"] = ahri_champion_id
    exhibits = full_case(details, stats).game.ledger.exhibits
    assert exhibits["time_dead/p3"].value == 30 * (11 - 3)
    assert exhibits["time_dead/p3"].source.path == "teams[0].players[2].stats.totalTimeSpentDead"
    assert exhibits["time_dead/p6"].value == 30 * (11 - 6)
    assert exhibits["time_dead/p6"].source.path == "teams[1].players[0].stats.totalTimeSpentDead"


def test_a_champion_twice_in_a_team_takes_nothing_from_the_end_of_game_stats() -> None:
    stats = end_of_game_payload()
    first_player = players_of(stats, 0)[0]
    assert isinstance(first_player, dict)
    # The stats now hold Ahri twice on the blue team and no Jax: which of the two is the details'
    # Ahri cannot be told, and the details' Jax is not found at all.
    first_player["championId"] = CHAMPIONS[AHRI_ID][0]
    exhibits = full_case(real_shaped_details(), stats).game.ledger.exhibits
    assert keys_named(exhibits, "time_dead") == sorted(
        f"time_dead/p{participant_id}" for participant_id in (2, 4, 5, 6, 7, 8, 9, 10)
    )


def test_a_champion_twice_in_the_details_takes_nothing_from_stats_that_hold_it_once() -> None:
    details = real_shaped_details()
    assert isinstance(details, dict)
    participants = details["participants"]
    assert isinstance(participants, list)
    first_participant = participants[0]
    assert isinstance(first_participant, dict)
    # The details now hold Ahri twice on the blue team, and the stats hold her once: whose those
    # stats are cannot be told, so neither takes them.
    first_participant["championId"] = CHAMPIONS[AHRI_ID][0]
    exhibits = full_case(details, end_of_game_payload()).game.ledger.exhibits
    assert keys_named(exhibits, "time_dead") == sorted(
        f"time_dead/p{participant_id}" for participant_id in (2, 4, 5, 6, 7, 8, 9, 10)
    )


def test_the_pings_come_from_the_end_of_game_stats() -> None:
    stats = end_of_game_payload(
        more_stats_by_participant_id={2: {"enemyMissingPings": 12, "allInPings": 6}}
    )
    roast = full_case(real_shaped_details(), stats)
    exhibits = roast.game.ledger.exhibits
    assert exhibits["enemy_missing_pings/p2"].value == 12
    assert exhibits["enemy_missing_pings/p2"].source.path == (
        "teams[0].players[1].stats.enemyMissingPings"
    )
    assert exhibits["all_in_pings/p2"].value == 6
    assert exhibits["all_in_pings/p2"].source.path == "teams[0].players[1].stats.allInPings"
    assert "question-marks" in template_ids(roast, target="player:2")
    # The evidence list names each kind of ping, so that the two counts can be told apart.
    assert [
        (exhibits[key].label, exhibits[key].display, exhibits[key].unit)
        for key in ("enemy_missing_pings/p2", "all_in_pings/p2")
    ] == [
        ("Lee Sin's enemy-missing pings", "12", "enemy-missing pings"),
        ("Lee Sin's all-in pings", "6", "all-in pings"),
    ]


def test_control_wards_come_from_the_end_of_game_stats_on_summoners_rift() -> None:
    stats = end_of_game_payload(
        more_stats_by_participant_id={
            1: {"detectorWardsPlaced": 0},
            2: {"detectorWardsPlaced": 3},
        }
    )
    details = real_shaped_details(map_id=SUMMONERS_RIFT_MAP_ID)
    exhibits = full_case(details, stats).game.ledger.exhibits
    assert exhibits["control_wards/p1"].value == 0
    assert exhibits["control_wards/p2"].value == 3
    assert exhibits["control_wards/p2"].source.path == (
        "teams[0].players[1].stats.detectorWardsPlaced"
    )
    # A player whose stats hold no count gets no exhibit, never a zero.
    assert keys_named(exhibits, "control_wards") == ["control_wards/p1", "control_wards/p2"]


def test_a_map_without_control_wards_gets_no_control_ward_exhibit_or_line() -> None:
    stats = end_of_game_payload(
        more_stats_by_participant_id={
            participant_id: {"detectorWardsPlaced": 0} for participant_id in range(1, 11)
        }
    )
    # On another map than Summoner's Rift, and in details that do not say which map it was.
    for map_id in (HOWLING_ABYSS_MAP_ID, None):
        roast = full_case(real_shaped_details(map_id=map_id), stats)
        assert keys_named(roast.game.ledger.exhibits, "control_wards") == []
        for spice in (1, 2, 3, 4):
            for target in ("team", "enemy", "player:1", "player:2"):
                assert "no-control-wards" not in template_ids(roast, target=target, spice=spice)


def test_a_map_without_control_wards_still_gets_the_time_dead_and_the_pings() -> None:
    stats = end_of_game_payload(
        more_stats_by_participant_id={
            2: {"enemyMissingPings": 12, "allInPings": 6, "detectorWardsPlaced": 0}
        }
    )
    details = real_shaped_details(map_id=HOWLING_ABYSS_MAP_ID)
    exhibits = full_case(details, stats).game.ledger.exhibits
    assert len(keys_named(exhibits, "time_dead")) == 10
    assert exhibits["enemy_missing_pings/p2"].value == 12
    assert exhibits["all_in_pings/p2"].value == 6
    assert keys_named(exhibits, "control_wards") == []


def test_details_alone_give_none_of_the_four_and_never_a_zero() -> None:
    # A fetched game: its details and timeline, and no end-of-game stats.
    exhibits = full_case(real_shaped_details()).game.ledger.exhibits
    assert not {key.split("/")[0] for key in exhibits} & ONLY_IN_THE_END_OF_GAME_STATS
    assert "carry_impossibility_index/p3" not in exhibits
    assert "longest_alive/p3" in exhibits


def test_the_end_of_game_stats_of_another_game_are_not_used() -> None:
    details = real_shaped_details()
    stats = end_of_game_payload()
    assert isinstance(details, dict)
    assert isinstance(stats, dict)
    details_naming_no_game = {name: value for name, value in details.items() if name != "gameId"}
    stats_of_another_game: dict[str, JsonValue] = {**stats, "gameId": CLIENT_GAME_ID + 1}
    stats_naming_no_game = {name: value for name, value in stats.items() if name != "gameId"}
    for details_given, stats_given in (
        (details, stats_of_another_game),
        (details, stats_naming_no_game),
        (details_naming_no_game, stats),
        (details_naming_no_game, stats_naming_no_game),
    ):
        exhibits = full_case(details_given, stats_given).game.ledger.exhibits
        assert not {key.split("/")[0] for key in exhibits} & ONLY_IN_THE_END_OF_GAME_STATS


def test_a_field_the_details_hold_is_cited_from_the_details() -> None:
    details = details_payload()
    assert isinstance(details, dict)
    stats = end_of_game_payload(
        more_stats_by_participant_id={
            AHRI_ID: {"totalTimeSpentDead": 999, "detectorWardsPlaced": 9, "enemyMissingPings": 9}
        }
    )
    exhibits = full_case({**details, "mapId": SUMMONERS_RIFT_MAP_ID}, stats).game.ledger.exhibits
    assert exhibits["time_dead/p3"].value == 30 * (11 - 3)
    assert exhibits["time_dead/p3"].source.path == "participants[2].stats.totalTimeSpentDead"
    assert exhibits["control_wards/p3"].value == 0
    assert exhibits["control_wards/p3"].source.path == "participants[2].stats.detectorWardsPlaced"
    assert exhibits["enemy_missing_pings/p3"].value == 0


def test_only_what_the_details_lack_comes_from_the_end_of_game_stats() -> None:
    # These details hold the time dead and not the all-in pings; the stats hold both.
    details = details_payload()
    assert isinstance(details, dict)
    stats = end_of_game_payload(
        more_stats_by_participant_id={AHRI_ID: {"totalTimeSpentDead": 999, "allInPings": 7}}
    )
    exhibits = full_case({**details, "mapId": SUMMONERS_RIFT_MAP_ID}, stats).game.ledger.exhibits
    assert exhibits["time_dead/p3"].source.path == "participants[2].stats.totalTimeSpentDead"
    assert exhibits["all_in_pings/p3"].value == 7
    assert exhibits["all_in_pings/p3"].source.path == "teams[0].players[2].stats.allInPings"


def test_the_roast_is_kept_beside_the_summary() -> None:
    assert roast_path_beside(Path("history") / "last-game.json") == (
        Path("history") / "last-game-roast.json"
    )


async def test_after_a_game_its_roast_is_kept_and_a_game_without_one_forgets_it(
    tmp_path: Path,
) -> None:
    summary_path = tmp_path / "history" / "last-game.json"
    history_path = tmp_path / "history" / "accuracy-history.jsonl"
    first = tmp_path / "first"
    first.mkdir()
    recording = write_scored_recording(
        first, players_at(are_positions_given=True), timeline=game_timeline()
    )
    await after_the_game(
        recording, no_patch_stats, history_path=history_path, summary_path=summary_path
    )
    roast_path = roast_path_beside(summary_path)
    kept = LastGameRoast.model_validate_json(roast_path.read_text())
    assert kept.defendant_participant_id == AHRI_ID
    # The file names no one: champions only.
    assert "#" not in roast_path.read_text()

    # A recording with eight players stands in for Arena: no case, and the last one is forgotten.
    trimmed = tmp_path / "third"
    trimmed.mkdir()
    details = game_details({seed.champion_name: seed.position for seed in DEFAULT_PLAYERS})
    assert isinstance(details, dict)
    participants = details["participants"]
    assert isinstance(participants, list)
    eight_players = write_scored_recording(
        trimmed,
        players_at(are_positions_given=True),
        timeline=game_timeline(),
        details={**details, "participants": participants[:8]},
    )
    await after_the_game(
        eight_players, no_patch_stats, history_path=history_path, summary_path=summary_path
    )
    assert not roast_path.exists()


async def test_after_a_game_the_full_case_kept_holds_the_time_dead_of_the_quick_one(
    tmp_path: Path,
) -> None:
    summary_path = tmp_path / "history" / "last-game.json"
    summary_path.parent.mkdir()
    roast_path = roast_path_beside(summary_path)
    # As `leagueasymode run` does: the quick case when the stats come, the full one after scoring.
    _keep_quick_roast(end_of_game_payload(), summary_path, frozenset())
    quick = LastGameRoast.model_validate_json(roast_path.read_text())
    recording = write_scored_recording(
        tmp_path,
        players_at(are_positions_given=True),
        timeline=timeline_payload(),
        details=real_shaped_details(),
        client_answers={
            CHAMPION_SUMMARY_PATH: summary_payload(),
            END_OF_GAME_STATS_PATH: end_of_game_payload(),
        },
    )
    await after_the_game(
        recording,
        no_patch_stats,
        history_path=tmp_path / "history" / "accuracy-history.jsonl",
        summary_path=summary_path,
    )
    kept = LastGameRoast.model_validate_json(roast_path.read_text())
    assert quick.is_quick
    assert not kept.is_quick
    assert kept.defendant_participant_id == quick.defendant_participant_id == AHRI_ID
    time_dead_key = f"time_dead/p{AHRI_ID}"
    assert kept.game.ledger.exhibits[time_dead_key] == quick.game.ledger.exhibits[time_dead_key]
    # The kept file still names no one.
    assert "#" not in roast_path.read_text()


async def test_the_case_is_served_for_any_target(tmp_path: Path) -> None:
    summary_path = tmp_path / "last-game.json"
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        application = create_overlay_application(engine, summary_path=summary_path)
        async with serve(application) as overlay_url:
            async with session.get(overlay_url + "/case") as no_game_response:
                no_game_status = no_game_response.status
            roast = last_game_roast(
                client_resources(details_payload()),
                snapshot_as("Player 3", "TEST"),
                lane_rules=LaneRules(),
            )
            assert roast is not None
            roast_path_beside(summary_path).write_text(roast.model_dump_json())
            async with session.get(overlay_url + "/case?spice=9") as refused_response:
                refused_status = refused_response.status
            async with session.get(
                overlay_url + "/case?target=player:8&spice=3&take=1"
            ) as case_response:
                case_status = case_response.status
                case = await case_response.json()
    assert no_game_status == 404
    assert refused_status == 400
    assert case_status == 200
    assert (case["target"], case["spice"], case["take"]) == ("player:8", 3, 1)
    assert len(case["players"]) == 10
    assert case["risk_warning"]


def a_game_in_progress() -> web.Application:
    """The game's API, answering that a game is on at every ask."""
    application = web.Application()

    async def answer(_request: web.Request) -> web.Response:
        return web.json_response(all_game_data(600.0))

    application.router.add_get("/liveclientdata/allgamedata", answer)
    return application


def keep_a_case_beside(summary_path: Path) -> None:
    roast = last_game_roast(
        client_resources(details_payload()),
        snapshot_as("Player 3", "TEST"),
        lane_rules=LaneRules(),
    )
    assert roast is not None
    roast_path_beside(summary_path).write_text(roast.model_dump_json())


async def test_the_shortcut_copies_the_closing_line_the_window_shows(tmp_path: Path) -> None:
    summary_path = tmp_path / "last-game.json"
    keep_a_case_beside(summary_path)
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        application = create_overlay_application(engine, summary_path=summary_path)
        async with serve(application) as overlay_url:
            async with session.get(overlay_url + "/closing-line") as default_response:
                default_line = await default_response.json()
            async with session.get(overlay_url + "/case") as default_case_response:
                default_case = await default_case_response.json()
            async with session.get(
                overlay_url + "/case?target=player:8&spice=3&take=1"
            ) as shown_response:
                shown = await shown_response.json()
            async with session.get(overlay_url + "/closing-line") as copied_response:
                copied = await copied_response.json()
            async with session.get(overlay_url + "/closing-line?next=1") as next_response:
                next_line = await next_response.json()
            async with session.get(
                overlay_url + "/case?target=player:8&spice=3&take=2"
            ) as next_case_response:
                next_case = await next_case_response.json()
            async with session.get(overlay_url + "/closing-line?next=x") as refused_response:
                refused_status = refused_response.status
    # Before the window picks anything, the whole team at Salty, as the window opens on.
    assert default_line == {"text": default_case["closing_line"], "take": 0}
    assert copied == {"text": shown["closing_line"], "take": 1}
    assert next_line == {"text": next_case["closing_line"], "take": 2}
    assert refused_status == 400


async def test_without_a_case_there_is_nothing_to_copy(tmp_path: Path) -> None:
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        application = create_overlay_application(engine, summary_path=tmp_path / "last-game.json")
        async with (
            serve(application) as overlay_url,
            session.get(overlay_url + "/closing-line") as response,
        ):
            assert response.status == 404


async def test_during_a_game_the_last_games_line_is_not_copied(tmp_path: Path) -> None:
    summary_path = tmp_path / "last-game.json"
    keep_a_case_beside(summary_path)
    async with serve(a_game_in_progress()) as game_url, aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, game_url, tls_context=None), poll_interval_seconds=0.01
        )
        stop_requested = asyncio.Event()
        engine_task = asyncio.create_task(engine.run(stop_requested))
        for _ in range(200):
            if engine.current_state.is_game_running:
                break
            await asyncio.sleep(0.01)
        try:
            application = create_overlay_application(engine, summary_path=summary_path)
            async with (
                serve(application) as overlay_url,
                session.get(overlay_url + "/closing-line") as response,
            ):
                status = response.status
                message = (await response.json())["message"]
        finally:
            stop_requested.set()
            await engine_task
    assert status == 409
    assert "during a game" in message


async def test_after_a_game_the_case_marks_the_friends(tmp_path: Path) -> None:
    summary_path = tmp_path / "history" / "last-game.json"
    recording = write_scored_recording(
        tmp_path,
        players_at(are_positions_given=True),
        timeline=timeline_payload(),
        details=details_payload(),
        client_answers={CHAMPION_SUMMARY_PATH: summary_payload()},
    )
    await after_the_game(
        recording,
        no_patch_stats,
        history_path=tmp_path / "history" / "accuracy-history.jsonl",
        summary_path=summary_path,
        friend_riot_ids=FriendsList(riot_ids=("PLAYER 4#test",)).riot_id_keys,
    )
    kept = LastGameRoast.model_validate_json(roast_path_beside(summary_path).read_text())
    assert [player.participant_id for player in kept.game.players if player.is_friend] == [4]
    view = case_view(kept, CaseOptions(), RoastRules())
    assert [player.champion for player in view.players if player.is_friend] == ["Jinx"]
    # The kept file marks the friend, and still names no one.
    assert "#" not in roast_path_beside(summary_path).read_text()


async def test_during_a_game_the_newest_moment_about_a_friend_is_copied(tmp_path: Path) -> None:
    application_of_game = web.Application()

    async def answer(_request: web.Request) -> web.Response:
        return web.json_response(
            all_game_data(170.0, [champion_kill_event(1, 161.0, "Gank Plz", "Ahri", [])])
        )

    application_of_game.router.add_get("/liveclientdata/allgamedata", answer)
    async with serve(application_of_game) as game_url, aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, game_url, tls_context=None),
            poll_interval_seconds=0.01,
            friends=FriendsList(riot_ids=("Ahri#NA1",)),
        )
        stop_requested = asyncio.Event()
        engine_task = asyncio.create_task(engine.run(stop_requested))
        for _ in range(200):
            if engine.moments:
                break
            await asyncio.sleep(0.01)
        try:
            application = create_overlay_application(
                engine, summary_path=tmp_path / "last-game.json"
            )
            async with (
                serve(application) as overlay_url,
                session.get(overlay_url + "/closing-line") as response,
            ):
                copied = await response.json()
            shown = [callout.kind for callout in engine.current_state.callouts]
        finally:
            stop_requested.set()
            await engine_task
    assert copied == {"text": "Ahri gave up first blood at 2:41. Setting the tone.", "take": 0}
    assert "moment" in shown


async def test_during_a_game_a_team_call_is_copied_too(tmp_path: Path) -> None:
    application_of_game = web.Application()

    async def answer(_request: web.Request) -> web.Response:
        # 3:45: the first dragon is up at 5:00, in 1:15.
        return web.json_response(all_game_data(225.0))

    application_of_game.router.add_get("/liveclientdata/allgamedata", answer)
    async with serve(application_of_game) as game_url, aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, game_url, tls_context=None), poll_interval_seconds=0.01
        )
        stop_requested = asyncio.Event()
        engine_task = asyncio.create_task(engine.run(stop_requested))
        for _ in range(200):
            if engine.lines_to_copy:
                break
            await asyncio.sleep(0.01)
        try:
            application = create_overlay_application(
                engine, summary_path=tmp_path / "last-game.json"
            )
            async with (
                serve(application) as overlay_url,
                session.get(overlay_url + "/closing-line") as response,
            ):
                copied = await response.json()
            shown = [callout.kind for callout in engine.current_state.callouts]
        finally:
            stop_requested.set()
            await engine_task
    assert copied == {
        "text": "Dragon in 1:15. Let's not die, ward around it and start moving.",
        "take": 0,
    }
    assert "team_call" in shown


async def test_a_team_call_is_not_copied_when_its_switch_is_off() -> None:
    application_of_game = web.Application()

    async def answer(_request: web.Request) -> web.Response:
        # 3:45: the first dragon is up at 5:00, in 1:15, so a team call is made.
        return web.json_response(all_game_data(225.0))

    application_of_game.router.add_get("/liveclientdata/allgamedata", answer)
    async with serve(application_of_game) as game_url, aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, game_url, tls_context=None), poll_interval_seconds=0.01
        )
        engine.set_preferences(OverlayPreferences(show_team_calls=False))
        stop_requested = asyncio.Event()
        engine_task = asyncio.create_task(engine.run(stop_requested))
        for _ in range(200):
            if any(callout.kind == "team_call" for callout in engine.current_state.callouts):
                break
            await asyncio.sleep(0.01)
        try:
            made = [callout.kind for callout in engine.current_state.callouts]
            copied = engine.lines_to_copy
        finally:
            stop_requested.set()
            await engine_task
    # Made, since the switch only says whether ⌃⌥C copies it; never on screen either way.
    assert "team_call" in made
    assert copied == ()
