import asyncio
import dataclasses
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from aiohttp import web
from pydantic import JsonValue

from game_payloads import (
    ARAM_MAYHEM_QUEUE_ID,
    ARAM_QUEUE_ID,
    CHAMPION_IDS,
    DEFAULT_PLAYERS,
    RANKED_SOLO_QUEUE_ID,
    PastGame,
    PlayerSeed,
    all_game_data,
    champion_summary,
    gameflow_session,
    jungle_start_timeline,
    match_history,
    past_game_id,
    puuid_of,
    ranked_stats,
    ten_minute_timeline,
)
from leagueasymode.cli import run_overlay
from leagueasymode.config import Settings
from leagueasymode.engine import OverlayEngine, compute_overlay_state
from leagueasymode.game_api import GameApiClient
from leagueasymode.game_state import ScoreboardPlayer
from leagueasymode.inference.callouts import CalloutTracker
from leagueasymode.inference.intel import player_intel, queue_record_of
from leagueasymode.inference.rift_map import RIFT_MAP
from leagueasymode.jungle_starts import FourMinuteSides, JungleStarts
from leagueasymode.league_client import GAMEFLOW_SESSION_PATH, LeagueClient
from leagueasymode.overlay_state import (
    OverlayState,
    PlayerCard,
    PlayerIntel,
    QueueRecord,
    RankedStanding,
)
from leagueasymode.patch_data import CHAMPION_SUMMARY_PATH
from leagueasymode.player_intel import (
    MATCH_HISTORY_PATH_TEMPLATE,
    PLAYER_LOOKUP_PATH_PREFIXES,
    EarlyGame,
    GamePlayerRecord,
    LookupRules,
    PlayerRecord,
    PlayerRecords,
    QueueGame,
    RecentGame,
    games_off_the_rift_of,
    history_position,
    jungle_timeline_paths,
    load_player_records,
    player_record,
    ranked_standing_of,
    recent_games_of,
    recorded_player_records,
    timeline_paths,
)
from local_servers import serve

ZED: Final = DEFAULT_PLAYERS[7]
ZED_ID: Final = CHAMPION_IDS["Zed"]
AHRI_ID: Final = CHAMPION_IDS["Ahri"]
VI_SEED: Final = DEFAULT_PLAYERS[6]
VI_ID: Final = CHAMPION_IDS["Vi"]
FIRST_GAME_ID: Final = past_game_id(0)
# Zed's past games have ids of their own, and a timeline each with his creep score and gold at
# 10:00, newest first.
ZED_FIRST_GAME_ID: Final = 6000000000
ZED_TEN_MINUTES: Final = {
    ZED_FIRST_GAME_ID: (80, 3600),
    ZED_FIRST_GAME_ID + 1: (76, 3400),
    ZED_FIRST_GAME_ID + 2: (84, 3700),
    ZED_FIRST_GAME_ID + 3: (70, 3200),
    ZED_FIRST_GAME_ID + 4: (72, 3300),
}
# Where Vi was at 1:00 in each of her four jungle games, by game id: red, red, blue, red.
VI_START_POINTS: Final = {
    FIRST_GAME_ID: "order_red_buff",
    FIRST_GAME_ID + 1: "chaos_red_buff",
    FIRST_GAME_ID + 2: "order_blue_buff",
    FIRST_GAME_ID + 3: "chaos_red_buff",
}
# Where she was at 4:00: on her blue buff's side three times (the blue team's top, the red team's
# bottom), and mid once.
VI_FOUR_MINUTE_POINTS: Final = {
    FIRST_GAME_ID: "top_river_scuttle",
    FIRST_GAME_ID + 1: "bot_river_scuttle",
    FIRST_GAME_ID + 2: "mid_center",
    FIRST_GAME_ID + 3: "order_bot_lane_2",
}


def zed_history() -> JsonValue:
    # Newest first: three wins on Zed in mid, then two losses on Ahri in mid.
    return match_history(
        puuid_of(ZED),
        [
            PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=True),
            PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=True),
            PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=True),
            PastGame(AHRI_ID, "MIDDLE", "SOLO", is_win=False),
            PastGame(AHRI_ID, "MIDDLE", "SOLO", is_win=False),
        ],
        first_game_id=ZED_FIRST_GAME_ID,
    )


def test_a_ranked_answer_gives_solo_queue_first() -> None:
    assert ranked_standing_of(ranked_stats("GOLD", "II", 45, 30, 25)) == RankedStanding(
        queue="solo", tier="GOLD", division="II", league_points=45, wins=30, losses=25
    )


def test_an_unranked_player_has_no_standing() -> None:
    assert ranked_standing_of(ranked_stats("", "NA", 0, 0, 0)) is None
    assert ranked_standing_of(ranked_stats("NONE", "NA", 0, 0, 0)) is None
    assert ranked_standing_of({"message": "not found"}) is None
    assert ranked_standing_of(None) is None


def test_flex_stands_in_when_there_is_no_solo_rank() -> None:
    flex_only: JsonValue = {
        "queueMap": {
            "RANKED_FLEX_SR": {
                "queueType": "RANKED_FLEX_SR",
                "tier": "SILVER",
                "division": "I",
                "leaguePoints": 10,
                "wins": 4,
                "losses": 6,
            }
        }
    }
    standing = ranked_standing_of(flex_only)
    assert standing is not None
    assert (standing.queue, standing.tier, standing.division) == ("flex", "SILVER", "I")


def test_history_gives_each_game_newest_first_with_its_champion_position_and_result() -> None:
    games = recent_games_of(zed_history(), puuid_of(ZED))
    assert games[0] == RecentGame(
        champion_id=ZED_ID,
        position="MIDDLE",
        is_win=True,
        duration_seconds=1800,
        game_id=ZED_FIRST_GAME_ID,
        team_id=100,
        participant_id=3,
    )
    assert [game.is_win for game in games] == [True, True, True, False, False]


def test_remakes_and_games_off_the_rift_are_left_out() -> None:
    history = match_history(
        puuid_of(ZED),
        [
            PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=True),
            PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=False, duration_seconds=190),
            PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=False, map_id=12),
        ],
    )
    assert len(recent_games_of(history, puuid_of(ZED))) == 1


def test_only_the_looked_up_players_own_line_counts() -> None:
    history = match_history("someone-else", [PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=True)])
    assert recent_games_of(history, puuid_of(ZED)) == []


def test_a_history_answer_that_is_not_one_has_no_games() -> None:
    assert recent_games_of({"message": "not found"}, puuid_of(ZED)) == []
    assert recent_games_of(None, puuid_of(ZED)) == []


def test_lane_and_role_give_the_position() -> None:
    assert history_position("TOP", "SOLO", "") == "TOP"
    assert history_position("JUNGLE", "NONE", "") == "JUNGLE"
    assert history_position("MIDDLE", "SOLO", "") == "MIDDLE"
    assert history_position("BOTTOM", "CARRY", "") == "BOTTOM"
    assert history_position("BOTTOM", "DUO_CARRY", "") == "BOTTOM"
    assert history_position("BOTTOM", "SUPPORT", "") == "UTILITY"
    assert history_position("BOTTOM", "DUO_SUPPORT", "") == "UTILITY"
    assert history_position("NONE", "DUO", "") == ""
    # The game's own position, where the answer has it, wins.
    assert history_position("BOTTOM", "DUO", "UTILITY") == "UTILITY"


def position_in_history(past_game: PastGame) -> str:
    (game,) = recent_games_of(match_history(puuid_of(ZED), [past_game]), puuid_of(ZED))
    return game.position


@pytest.mark.parametrize(
    ("lane", "role", "seat", "team_id", "position"),
    [
        # A top laner the match history calls a jungler, as it does more than half of them.
        ("JUNGLE", "NONE", 1, 100, "TOP"),
        ("JUNGLE", "NONE", 2, 100, "JUNGLE"),
        # What it says of nearly a player in three.
        ("NONE", "SUPPORT", 2, 200, "JUNGLE"),
        ("NONE", "SUPPORT", 4, 200, "BOTTOM"),
        ("TOP", "SOLO", 3, 100, "MIDDLE"),
        ("BOTTOM", "SOLO", 5, 100, "UTILITY"),
    ],
)
def test_a_past_games_position_is_the_players_place_in_their_team(
    lane: str, role: str, seat: int, team_id: int, position: str
) -> None:
    past_game = PastGame(ZED_ID, lane, role, is_win=True, seat=seat, team_id=team_id)
    assert position_in_history(past_game) == position


def test_in_a_queue_that_gives_no_positions_the_lane_and_role_say_it() -> None:
    blind = PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=True, seat=1, queue_id=430)
    assert position_in_history(blind) == "MIDDLE"
    with_smite = PastGame(ZED_ID, "JUNGLE", "NONE", is_win=True, seat=2, queue_id=430)
    assert position_in_history(with_smite) == "JUNGLE"
    # No jungler goes without Smite, and the history calls many a top laner one.
    without_smite = dataclasses.replace(with_smite, seat=1)
    assert position_in_history(without_smite) == ""


def test_a_top_laner_the_history_calls_a_jungler_is_not_looked_up_as_one() -> None:
    top_games = [PastGame(ZED_ID, "JUNGLE", "NONE", is_win=True, seat=1) for _ in range(5)]
    games = recent_games_of(match_history(puuid_of(ZED), top_games), puuid_of(ZED))
    assert jungle_timeline_paths(games) == []
    intel = player_intel(PlayerRecord(ranked=None, recent_games=tuple(games)), ZED_ID, "TOP")
    assert (intel.usual_position, intel.is_off_role) == ("TOP", False)


def zed_record() -> PlayerRecord:
    return PlayerRecord(
        ranked=ranked_standing_of(ranked_stats("PLATINUM", "IV", 12, 40, 38)),
        recent_games=tuple(recent_games_of(zed_history(), puuid_of(ZED))),
    )


def test_intel_counts_recent_games_the_streak_and_games_on_the_champion() -> None:
    intel = player_intel(zed_record(), ZED_ID, "MIDDLE")
    assert (intel.recent_game_count, intel.recent_win_count) == (5, 3)
    assert intel.streak == 3
    assert (intel.champion_game_count, intel.champion_win_count) == (3, 3)
    assert intel.ranked is not None
    assert intel.ranked.tier == "PLATINUM"


def test_a_losing_streak_is_negative() -> None:
    record = PlayerRecord(
        ranked=None,
        recent_games=(
            RecentGame(champion_id=ZED_ID, position="MIDDLE", is_win=False),
            RecentGame(champion_id=ZED_ID, position="MIDDLE", is_win=False),
            RecentGame(champion_id=ZED_ID, position="MIDDLE", is_win=True),
        ),
    )
    assert player_intel(record, ZED_ID, "MIDDLE").streak == -2


def test_a_player_away_from_their_usual_position_is_off_role() -> None:
    intel = player_intel(zed_record(), ZED_ID, "TOP")
    assert intel.usual_position == "MIDDLE"
    assert intel.is_off_role is True
    assert player_intel(zed_record(), ZED_ID, "MIDDLE").is_off_role is False


def test_too_few_games_or_no_clear_favourite_gives_no_usual_position() -> None:
    few = PlayerRecord(
        ranked=None,
        recent_games=tuple(RecentGame(ZED_ID, "MIDDLE", is_win=True) for _ in range(3)),
    )
    assert player_intel(few, ZED_ID, "TOP").usual_position == ""
    spread = PlayerRecord(
        ranked=None,
        recent_games=tuple(
            RecentGame(ZED_ID, position, is_win=True)
            for position in ("TOP", "MIDDLE", "TOP", "MIDDLE", "JUNGLE", "BOTTOM")
        ),
    )
    intel = player_intel(spread, ZED_ID, "TOP")
    assert intel.usual_position == ""
    assert intel.is_off_role is False


def games_on(game_counts: dict[int, int]) -> PlayerRecord:
    return PlayerRecord(
        ranked=None,
        recent_games=tuple(
            RecentGame(champion_id, "MIDDLE", is_win=True)
            for champion_id, game_count in game_counts.items()
            for _ in range(game_count)
        ),
    )


def test_a_champion_played_more_than_any_other_is_their_main() -> None:
    # Zed's history: three games on Zed, two on Ahri.
    intel = player_intel(zed_record(), ZED_ID, "MIDDLE")
    assert (intel.champion_pool_size, intel.is_main_champion, intel.is_one_trick) == (
        2,
        True,
        False,
    )
    assert player_intel(zed_record(), AHRI_ID, "MIDDLE").is_main_champion is False


def test_a_main_needs_a_few_games_and_no_tie_for_the_most() -> None:
    assert player_intel(games_on({ZED_ID: 2}), ZED_ID, "MIDDLE").is_main_champion is False
    tie = games_on({ZED_ID: 3, AHRI_ID: 3})
    assert player_intel(tie, ZED_ID, "MIDDLE").is_main_champion is False


def test_most_of_many_recent_games_on_one_champion_is_a_one_trick() -> None:
    intel = player_intel(games_on({ZED_ID: 14, AHRI_ID: 6}), ZED_ID, "MIDDLE")
    assert (intel.is_one_trick, intel.is_main_champion) == (True, True)
    under_the_share = games_on({ZED_ID: 13, AHRI_ID: 7})
    assert player_intel(under_the_share, ZED_ID, "MIDDLE").is_one_trick is False
    too_few_games = games_on({ZED_ID: 7})
    assert player_intel(too_few_games, ZED_ID, "MIDDLE").is_one_trick is False


def vi_history() -> JsonValue:
    # Newest first: four jungle games on Vi, on alternating sides, then one game in top.
    return match_history(
        puuid_of(VI_SEED),
        [
            *(
                PastGame(
                    VI_ID, "JUNGLE", "NONE", is_win=True, team_id=100 if index % 2 == 0 else 200
                )
                for index in range(4)
            ),
            PastGame(VI_ID, "TOP", "SOLO", is_win=False),
        ],
    )


def start_timeline(point_name: str, four_minute_point_name: str | None = None) -> JsonValue:
    start_point = RIFT_MAP.points[point_name]
    four_minute_point = (
        RIFT_MAP.points[four_minute_point_name] if four_minute_point_name is not None else None
    )
    return jungle_start_timeline(
        start_point.x_position,
        start_point.y_position,
        (four_minute_point.x_position, four_minute_point.y_position)
        if four_minute_point is not None
        else None,
    )


def test_history_keeps_each_games_id_team_and_participant() -> None:
    games = recent_games_of(vi_history(), puuid_of(VI_SEED))
    assert [(game.game_id, game.team_id, game.participant_id) for game in games[:2]] == [
        (FIRST_GAME_ID, 100, 2),
        (FIRST_GAME_ID + 1, 200, 7),
    ]


def test_a_likely_junglers_jungle_games_have_their_timelines_read() -> None:
    assert jungle_timeline_paths(recent_games_of(vi_history(), puuid_of(VI_SEED))) == [
        f"/lol-match-history/v1/game-timelines/{FIRST_GAME_ID + index}" for index in range(4)
    ]


def test_a_player_who_rarely_jungles_has_no_timelines_read() -> None:
    assert jungle_timeline_paths(recent_games_of(zed_history(), puuid_of(ZED))) == []
    one_jungle_game = [
        RecentGame(VI_ID, "JUNGLE", is_win=True, game_id=FIRST_GAME_ID),
        *(
            RecentGame(VI_ID, "TOP", is_win=True, game_id=FIRST_GAME_ID + index)
            for index in range(1, 5)
        ),
    ]
    assert jungle_timeline_paths(one_jungle_game) == []


def test_the_lookup_rules_decide_who_counts_as_a_likely_jungler() -> None:
    vi_games = recent_games_of(vi_history(), puuid_of(VI_SEED))
    assert jungle_timeline_paths(vi_games, LookupRules(fewest_jungle_games=5)) == []
    assert len(jungle_timeline_paths(vi_games, LookupRules(jungler_games_read=3))) == 3


def test_past_games_timelines_are_shared_between_the_engine_and_the_recorder() -> None:
    assert "/lol-match-history/v1/game-timelines/" in PLAYER_LOOKUP_PATH_PREFIXES


def test_the_intel_says_where_a_jungler_usually_starts() -> None:
    record = PlayerRecord(
        ranked=None,
        recent_games=(RecentGame(VI_ID, "JUNGLE", is_win=True),),
        jungle_starts=JungleStarts(blue_count=1, red_count=3),
    )
    intel = player_intel(record, VI_ID, "JUNGLE", team="CHAOS")
    assert (
        intel.jungle_start_side,
        intel.jungle_start_half,
        intel.jungle_start_count,
        intel.jungle_start_games,
    ) == ("red", "top", 3, 4)
    assert player_intel(record, VI_ID, "JUNGLE").jungle_start_half is None
    assert (
        player_intel(
            dataclasses.replace(record, jungle_starts=None), VI_ID, "JUNGLE"
        ).jungle_start_side
        is None
    )


async def test_a_junglers_usual_start_is_read_from_their_past_games() -> None:
    requested_paths: list[str] = []
    async with (
        serve(fake_league_client(requested_paths, set(), with_vi_jungling=True)) as client_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, client_url, password="", tls_context=None)
        records = await load_player_records(client, {}, pause_seconds=0.0)
    vi_record = records[("CHAOS", "vi")]
    assert vi_record.record.jungle_starts == JungleStarts(blue_count=1, red_count=3)
    assert records[("CHAOS", "zed")].record.jungle_starts is None
    # Her four jungle games are among her newest five, each read once.
    assert len(vi_timeline_requests(requested_paths)) == 5


def test_the_intel_says_where_a_jungler_usually_is_at_four_minutes() -> None:
    record = PlayerRecord(
        ranked=None,
        recent_games=(RecentGame(VI_ID, "JUNGLE", is_win=True),),
        four_minute_sides=FourMinuteSides(blue_count=3, red_count=0, mid_count=1),
    )
    intel = player_intel(record, VI_ID, "JUNGLE", team="CHAOS")
    assert (intel.four_minute_half, intel.four_minute_count, intel.four_minute_games) == (
        "bot",
        3,
        4,
    )
    assert player_intel(record, VI_ID, "JUNGLE").four_minute_half is None
    assert (
        player_intel(
            dataclasses.replace(record, four_minute_sides=None), VI_ID, "JUNGLE", team="CHAOS"
        ).four_minute_half
        is None
    )


async def test_where_a_jungler_usually_is_at_four_minutes_is_read_from_the_same_games() -> None:
    requested_paths: list[str] = []
    async with (
        serve(fake_league_client(requested_paths, set(), with_vi_jungling=True)) as client_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, client_url, password="", tls_context=None)
        records = await load_player_records(client, {}, pause_seconds=0.0)
    vi_record = records[("CHAOS", "vi")].record
    assert vi_record.four_minute_sides == FourMinuteSides(blue_count=3, red_count=0, mid_count=1)
    assert records[("CHAOS", "zed")].record.four_minute_sides is None
    # No more questions than for the starts: the same timelines.
    assert len(vi_timeline_requests(requested_paths)) == 5


def test_a_recordings_answers_give_the_records_the_engine_had() -> None:
    client_resources: dict[str, JsonValue] = {
        "/lol-gameflow/v1/session": gameflow_session(),
        "/lol-game-data/assets/v1/champion-summary.json": champion_summary(),
        f"/lol-match-history/v1/products/lol/{puuid_of(VI_SEED)}/matches?begIndex=0&endIndex=20": (
            vi_history()
        ),
        f"/lol-match-history/v1/products/lol/{puuid_of(ZED)}/matches?begIndex=0&endIndex=20": (
            zed_history()
        ),
        **{
            f"/lol-match-history/v1/game-timelines/{game_id}": start_timeline(
                point_name, VI_FOUR_MINUTE_POINTS[game_id]
            )
            for game_id, point_name in VI_START_POINTS.items()
        },
    }
    records = recorded_player_records(client_resources)
    vi_record = records[("CHAOS", "vi")].record
    assert vi_record.jungle_starts == JungleStarts(blue_count=1, red_count=3)
    assert vi_record.four_minute_sides == FourMinuteSides(blue_count=3, red_count=0, mid_count=1)
    assert len(records[("CHAOS", "zed")].record.recent_games) == len(
        recent_games_of(zed_history(), puuid_of(ZED))
    )
    # A player the recording holds nothing about has no record.
    assert ("ORDER", "garen") not in records


def vi_timeline_requests(requested_paths: list[str]) -> list[str]:
    return [
        path
        for path in requested_paths
        if path.startswith("/lol-match-history/v1/game-timelines/")
        and int(path.rsplit("/", 1)[1]) < ZED_FIRST_GAME_ID
    ]


def test_each_players_newest_games_have_their_timelines_read() -> None:
    zed_games = recent_games_of(zed_history(), puuid_of(ZED))
    assert timeline_paths(zed_games) == [
        f"/lol-match-history/v1/game-timelines/{ZED_FIRST_GAME_ID + index}" for index in range(5)
    ]
    # Vi's four jungle games are among her newest five: five timelines, not nine.
    vi_games = recent_games_of(vi_history(), puuid_of(VI_SEED))
    assert timeline_paths(vi_games) == [
        f"/lol-match-history/v1/game-timelines/{FIRST_GAME_ID + index}" for index in range(5)
    ]
    assert timeline_paths(zed_games, LookupRules(laner_games_read=0)) == []


async def test_creep_score_and_gold_at_ten_minutes_are_read_from_each_players_games() -> None:
    requested_paths: list[str] = []
    async with (
        serve(fake_league_client(requested_paths, set())) as client_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, client_url, password="", tls_context=None)
        records = await load_player_records(client, {}, pause_seconds=0.0)
    zed_record = records[("CHAOS", "zed")].record
    assert zed_record.early_games == tuple(
        EarlyGame(position="MIDDLE", creep_score=creep_score, gold=gold)
        for creep_score, gold in ZED_TEN_MINUTES.values()
    )
    assert len([path for path in requested_paths if "game-timelines" in path]) == 5


def test_a_ten_minute_frame_without_gold_is_left_out() -> None:
    history = match_history(puuid_of(ZED), [PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=True)] * 2)
    # The first game's frame at 10:00 has a position but none of the numbers: no real game has
    # earned nothing by then, so the shape is not the one read.
    shapeless: JsonValue = {
        "frames": [
            {
                "timestamp": 600_025,
                "participantFrames": {
                    "1": {"participantId": 1, "position": {"x": 7000, "y": 7000}}
                },
            }
        ]
    }
    record = player_record(
        puuid_of(ZED),
        None,
        history,
        {
            f"/lol-match-history/v1/game-timelines/{past_game_id(0)}": shapeless,
            f"/lol-match-history/v1/game-timelines/{past_game_id(1)}": ten_minute_timeline(
                80, 3600
            ),
        },
    )
    assert record is not None
    assert record.early_games == (EarlyGame(position="MIDDLE", creep_score=80, gold=3600),)


def test_the_intel_says_a_players_usual_creep_score_and_gold_at_ten_minutes() -> None:
    record = PlayerRecord(
        ranked=None,
        recent_games=(),
        early_games=(
            EarlyGame(position="MIDDLE", creep_score=80, gold=3600),
            EarlyGame(position="MIDDLE", creep_score=76, gold=3400),
            EarlyGame(position="TOP", creep_score=60, gold=3000),
        ),
    )
    intel = player_intel(record, ZED_ID, "MIDDLE")
    assert (intel.ten_minute_creep_score, intel.ten_minute_gold, intel.ten_minute_games) == (
        78.0,
        3500.0,
        2,
    )
    # With this game's position unknown, every game counts; with none in it, nothing shows.
    assert player_intel(record, ZED_ID, "").ten_minute_games == 3
    assert player_intel(record, ZED_ID, "BOTTOM").ten_minute_creep_score is None


def fake_league_client(
    requested_paths: list[str],
    failing_puuids: set[str],
    *,
    with_vi_jungling: bool = False,
    zed_past_games: JsonValue | None = None,
    queue_id: int = RANKED_SOLO_QUEUE_ID,
    players: tuple[PlayerSeed, ...] = DEFAULT_PLAYERS,
) -> web.Application:
    application = web.Application()
    history_by_puuid = {puuid_of(seed): match_history(puuid_of(seed), []) for seed in players}
    history_by_puuid[puuid_of(ZED)] = zed_past_games or zed_history()
    if with_vi_jungling:
        history_by_puuid[puuid_of(VI_SEED)] = vi_history()

    async def session_route(_request: web.Request) -> web.Response:
        return web.json_response(gameflow_session(queue_id=queue_id, players=players))

    async def summary_route(_request: web.Request) -> web.Response:
        return web.json_response(champion_summary())

    async def ranked_route(request: web.Request) -> web.Response:
        requested_paths.append(request.path_qs)
        if request.match_info["puuid"] in failing_puuids:
            return web.json_response({"message": "busy"}, status=429)
        return web.json_response(ranked_stats("GOLD", "I", 75, 20, 18))

    async def history_route(request: web.Request) -> web.Response:
        requested_paths.append(request.path_qs)
        if request.match_info["puuid"] in failing_puuids:
            return web.json_response({"message": "busy"}, status=429)
        return web.json_response(history_by_puuid[request.match_info["puuid"]])

    application.router.add_get("/lol-gameflow/v1/session", session_route)
    application.router.add_get("/lol-game-data/assets/v1/champion-summary.json", summary_route)
    application.router.add_get("/lol-ranked/v1/ranked-stats/{puuid}", ranked_route)

    async def timeline_route(request: web.Request) -> web.Response:
        requested_paths.append(request.path_qs)
        game_id = int(request.match_info["game_id"])
        if game_id in ZED_TEN_MINUTES:
            return web.json_response(ten_minute_timeline(*ZED_TEN_MINUTES[game_id]))
        point_name = VI_START_POINTS.get(game_id)
        if point_name is None:
            return web.json_response({"message": "not found"}, status=404)
        return web.json_response(start_timeline(point_name, VI_FOUR_MINUTE_POINTS.get(game_id)))

    application.router.add_get("/lol-match-history/v1/products/lol/{puuid}/matches", history_route)
    application.router.add_get("/lol-match-history/v1/game-timelines/{game_id}", timeline_route)
    return application


async def test_each_player_is_looked_up_once_and_not_again_while_known() -> None:
    requested_paths: list[str] = []
    cache: dict[str, PlayerRecord] = {}
    async with (
        serve(fake_league_client(requested_paths, set())) as client_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, client_url, password="", tls_context=None)
        first = await load_player_records(client, cache, pause_seconds=0.0)
        paths_after_the_first = list(requested_paths)
        second = await load_player_records(client, cache, pause_seconds=0.0)
    # Two questions per player, ten players, Zed's five timelines (the other players have no past
    # games), and nothing more the second time.
    assert len(paths_after_the_first) == 25
    assert requested_paths == paths_after_the_first
    assert f"/lol-ranked/v1/ranked-stats/{puuid_of(ZED)}" in requested_paths
    assert (
        f"/lol-match-history/v1/products/lol/{puuid_of(ZED)}/matches?begIndex=0&endIndex=20"
        in requested_paths
    )
    zed = first.get(("CHAOS", "zed"))
    assert zed is not None
    assert zed.champion_id == ZED_ID
    assert len(zed.record.recent_games) == 5
    assert second == first


async def test_a_player_the_client_will_not_answer_for_is_left_out_and_asked_again_later() -> None:
    requested_paths: list[str] = []
    cache: dict[str, PlayerRecord] = {}
    async with (
        serve(fake_league_client(requested_paths, {puuid_of(ZED)})) as client_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, client_url, password="", tls_context=None)
        records = await load_player_records(client, cache, pause_seconds=0.0)
    assert ("CHAOS", "zed") not in records
    assert ("CHAOS", "caitlyn") in records
    assert puuid_of(ZED) not in cache


async def test_without_a_game_in_the_client_there_are_no_records() -> None:
    application = web.Application()

    async def lobby_route(_request: web.Request) -> web.Response:
        return web.json_response({"phase": "Lobby", "gameData": {"teamOne": [], "teamTwo": []}})

    application.router.add_get("/lol-gameflow/v1/session", lobby_route)
    async with serve(application) as client_url, aiohttp.ClientSession() as session:
        client = LeagueClient(session, client_url, password="", tls_context=None)
        assert await load_player_records(client, {}, pause_seconds=0.0) == {}


async def test_cards_carry_each_players_intel_once_the_records_are_known() -> None:
    requested_paths: list[str] = []
    async with (
        serve(fake_league_client(requested_paths, set())) as client_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, client_url, password="", tls_context=None)
        records = await load_player_records(client, {}, pause_seconds=0.0)
    players = tuple(
        dataclasses.replace(seed, position="TOP") if seed is ZED else seed
        for seed in DEFAULT_PLAYERS
    )
    state = compute_overlay_state(all_game_data(600.0, players=players), player_records=records)
    zed_card = next(card for card in state.players if card.champion_name == "Zed")
    assert zed_card.intel is not None
    assert zed_card.intel.champion_game_count == 3
    assert zed_card.intel.is_off_role is True
    assert all(card.intel is not None for card in state.players)
    assert compute_overlay_state(all_game_data(600.0)).players[0].intel is None


def aram_game(
    champion_id: int,
    *,
    is_win: bool,
    queue_id: int = ARAM_MAYHEM_QUEUE_ID,
    duration_seconds: int = 1200,
) -> PastGame:
    return PastGame(
        champion_id,
        "MIDDLE",
        "NONE",
        is_win=is_win,
        map_id=12,
        duration_seconds=duration_seconds,
        queue_id=queue_id,
    )


def zed_aram_history() -> JsonValue:
    # Newest first: in ARAM: Mayhem three wins, one of them on Zed, a remake, and a loss on Zed;
    # between them, a win in ARAM itself and three losses on the Rift.
    return match_history(
        puuid_of(ZED),
        [
            aram_game(ZED_ID, is_win=True),
            aram_game(AHRI_ID, is_win=True),
            PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=False),
            aram_game(ZED_ID, is_win=True, queue_id=ARAM_QUEUE_ID),
            aram_game(VI_ID, is_win=False, duration_seconds=104),
            aram_game(VI_ID, is_win=True),
            PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=False),
            PastGame(ZED_ID, "MIDDLE", "SOLO", is_win=False),
            aram_game(ZED_ID, is_win=False),
        ],
        first_game_id=ZED_FIRST_GAME_ID,
    )


ZED_MAYHEM_RECORD: Final = QueueRecord(
    recent_game_count=4,
    recent_win_count=3,
    streak=3,
    champion_game_count=2,
    champion_win_count=1,
    is_main_champion=False,
    is_one_trick=False,
)


def aram_client(requested_paths: list[str], queue_id: int) -> web.Application:
    return fake_league_client(
        requested_paths, set(), zed_past_games=zed_aram_history(), queue_id=queue_id
    )


def test_games_off_the_rift_are_kept_with_their_queue_newest_first() -> None:
    assert games_off_the_rift_of(zed_aram_history(), puuid_of(ZED)) == [
        QueueGame(queue_id=ARAM_MAYHEM_QUEUE_ID, champion_id=ZED_ID, is_win=True),
        QueueGame(queue_id=ARAM_MAYHEM_QUEUE_ID, champion_id=AHRI_ID, is_win=True),
        QueueGame(queue_id=ARAM_QUEUE_ID, champion_id=ZED_ID, is_win=True),
        QueueGame(queue_id=ARAM_MAYHEM_QUEUE_ID, champion_id=VI_ID, is_win=True),
        QueueGame(queue_id=ARAM_MAYHEM_QUEUE_ID, champion_id=ZED_ID, is_win=False),
    ]
    assert len(recent_games_of(zed_aram_history(), puuid_of(ZED))) == 3
    assert games_off_the_rift_of({"message": "not found"}, puuid_of(ZED)) == []


def test_a_queues_record_counts_the_games_of_that_queue_alone() -> None:
    record = player_record(puuid_of(ZED), None, zed_aram_history(), {})
    assert record is not None
    assert queue_record_of(record, ZED_ID, ARAM_MAYHEM_QUEUE_ID) == ZED_MAYHEM_RECORD
    in_aram = queue_record_of(record, ZED_ID, ARAM_QUEUE_ID)
    assert (in_aram.recent_game_count, in_aram.recent_win_count) == (1, 1)
    never_played = queue_record_of(record, ZED_ID, 1750)
    assert (never_played.recent_game_count, never_played.streak) == (0, 0)


# ARAM: Mayhem's other queues by the game's own list: three more matchmade ones, a tournament's
# and two custom games'; and the two of its "Classic-ish" variant, a mode of its own.
OTHER_MAYHEM_QUEUE_IDS: Final = (2401, 2403, 2405, 2410, 3240, 3270)
CLASSIC_ISH_QUEUE_IDS: Final = (2450, 3280)


@pytest.mark.parametrize("queue_id", OTHER_MAYHEM_QUEUE_IDS)
def test_a_mayhem_of_any_of_its_queues_counts_the_games_of_all_of_them(queue_id: int) -> None:
    # All 38 recorded Mayhem games are of queue 2400. In one of another queue every record read
    # empty, because a past game counted only in the very queue of this game.
    record = player_record(puuid_of(ZED), None, zed_aram_history(), {})
    assert record is not None
    assert queue_record_of(record, ZED_ID, queue_id) == ZED_MAYHEM_RECORD


def test_a_mayhems_record_counts_past_games_in_its_other_queues() -> None:
    history = match_history(
        puuid_of(ZED),
        [
            aram_game(ZED_ID, is_win=True, queue_id=2401),
            aram_game(AHRI_ID, is_win=False, queue_id=2410),
            aram_game(ZED_ID, is_win=True, queue_id=3240),
            aram_game(ZED_ID, is_win=True, queue_id=ARAM_QUEUE_ID),
            aram_game(ZED_ID, is_win=True, queue_id=CLASSIC_ISH_QUEUE_IDS[0]),
        ],
    )
    record = player_record(puuid_of(ZED), None, history, {})
    assert record is not None
    in_mayhem = queue_record_of(record, ZED_ID, ARAM_MAYHEM_QUEUE_ID)
    assert (
        in_mayhem.recent_game_count,
        in_mayhem.recent_win_count,
        in_mayhem.champion_game_count,
    ) == (3, 2, 2)


def test_classic_ish_mayhems_two_queues_share_a_record_of_their_own() -> None:
    matchmade_queue_id, custom_queue_id = CLASSIC_ISH_QUEUE_IDS
    history = match_history(
        puuid_of(ZED),
        [
            aram_game(ZED_ID, is_win=True, queue_id=matchmade_queue_id),
            aram_game(ZED_ID, is_win=False, queue_id=custom_queue_id),
            aram_game(ZED_ID, is_win=True),
        ],
    )
    record = player_record(puuid_of(ZED), None, history, {})
    assert record is not None
    for queue_id in CLASSIC_ISH_QUEUE_IDS:
        in_classic_ish = queue_record_of(record, ZED_ID, queue_id)
        assert (in_classic_ish.recent_game_count, in_classic_ish.recent_win_count) == (2, 1)
    assert queue_record_of(record, ZED_ID, ARAM_MAYHEM_QUEUE_ID).recent_game_count == 1


@pytest.mark.parametrize("queue_id", OTHER_MAYHEM_QUEUE_IDS)
def test_off_the_rift_each_card_carries_the_record_in_this_games_mode(queue_id: int) -> None:
    records = recorded_player_records(
        {
            GAMEFLOW_SESSION_PATH: gameflow_session(queue_id=queue_id),
            CHAMPION_SUMMARY_PATH: champion_summary(),
            MATCH_HISTORY_PATH_TEMPLATE.format(puuid=puuid_of(ZED)): zed_aram_history(),
        }
    )
    state = compute_overlay_state(
        all_game_data(600.0, map_number=12, game_mode="KIWI"), player_records=records
    )
    zed_card = next(card for card in state.players if card.champion_name == "Zed")
    assert zed_card.queue_record == ZED_MAYHEM_RECORD


async def test_off_the_rift_each_card_carries_the_record_in_this_games_queue() -> None:
    requested_paths: list[str] = []
    cache: dict[str, PlayerRecord] = {}
    async with (
        serve(aram_client(requested_paths, ARAM_MAYHEM_QUEUE_ID)) as mayhem_url,
        serve(aram_client(requested_paths, ARAM_QUEUE_ID)) as aram_url,
        aiohttp.ClientSession() as session,
    ):
        mayhem_client = LeagueClient(session, mayhem_url, password="", tls_context=None)
        in_mayhem = await load_player_records(mayhem_client, cache, pause_seconds=0.0)
        paths_after_the_first = list(requested_paths)
        aram = LeagueClient(session, aram_url, password="", tls_context=None)
        in_aram = await load_player_records(aram, cache, pause_seconds=0.0)
    # Two questions per player, ten players, and the timelines of Zed's three games on the Rift:
    # the games off it ask for nothing more, nor does a later game in another queue.
    assert len(paths_after_the_first) == 23
    assert requested_paths == paths_after_the_first
    zed_card = zed_card_of(12, in_mayhem)
    assert zed_card.queue_record == ZED_MAYHEM_RECORD
    # What the record says of the Rift is left as it was.
    assert zed_card.intel is not None
    assert (zed_card.intel.recent_game_count, zed_card.intel.recent_win_count) == (3, 0)
    later_card = zed_card_of(12, in_aram)
    assert later_card.queue_record is not None
    assert later_card.queue_record.recent_game_count == 1
    assert zed_card_of(11, in_mayhem).queue_record is None


def test_off_the_rift_no_card_says_what_a_player_does_in_a_jungle_or_a_lane() -> None:
    # A Vi who usually starts at her red buff starts nowhere in ARAM, which has no jungle and no
    # lane to have 78 creeps in; two of the recorded games of ARAM: Mayhem called such a start out.
    record = PlayerRecord(
        ranked=None,
        recent_games=tuple(RecentGame(VI_ID, "JUNGLE", is_win=True) for _ in range(6)),
        jungle_starts=JungleStarts(blue_count=0, red_count=3),
        four_minute_sides=FourMinuteSides(blue_count=3, red_count=0, mid_count=0),
        early_games=(EarlyGame(position="JUNGLE", creep_score=78, gold=3500),),
    )
    records = {("CHAOS", "vi"): GamePlayerRecord(VI_ID, record, ARAM_MAYHEM_QUEUE_ID)}

    def vi_on(map_number: int) -> tuple[PlayerIntel, list[str]]:
        state = compute_overlay_state(
            all_game_data(20.0, map_number=map_number), player_records=records
        )
        callouts = CalloutTracker().update(state)
        (intel,) = [card.intel for card in state.players if card.intel is not None]
        return intel, [callout.text for callout in callouts]

    on_the_rift, rift_callouts = vi_on(11)
    assert (on_the_rift.jungle_start_side, on_the_rift.four_minute_half) == ("red", "bot")
    assert on_the_rift.ten_minute_creep_score == 78.0
    assert rift_callouts == ["Vi usually starts red, top side (3 of 3)"]
    in_aram, aram_callouts = vi_on(12)
    assert (in_aram.jungle_start_side, in_aram.four_minute_half) == (None, None)
    assert (in_aram.jungle_start_games, in_aram.four_minute_games) == (0, 0)
    assert (in_aram.ten_minute_creep_score, in_aram.ten_minute_gold) == (None, None)
    assert in_aram.is_off_role is False
    assert aram_callouts == []
    # Her games on the Rift are still counted, as they were.
    assert in_aram.recent_game_count == 6
    assert in_aram.usual_position == "JUNGLE"


async def test_a_game_of_no_known_queue_has_no_queue_record() -> None:
    # A queue of 0 is no queue: the client did not say which the game is of.
    async with (
        serve(aram_client([], 0)) as client_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, client_url, password="", tls_context=None)
        records = await load_player_records(client, {}, pause_seconds=0.0)
    zed_card = zed_card_of(12, records)
    assert zed_card.intel is not None
    assert zed_card.queue_record is None


def zed_card_of(map_number: int, player_records: PlayerRecords) -> PlayerCard:
    state = compute_overlay_state(
        all_game_data(600.0, map_number=map_number), player_records=player_records
    )
    return next(card for card in state.players if card.champion_name == "Zed")


@pytest.mark.parametrize(
    ("raw_champion_name", "alias"),
    [
        ("game_character_displayname_MonkeyKing", "MonkeyKing"),
        # The form 10 of the 47 recorded games send, for Seraphine (9) and Aatrox (1).
        ("Character_Seraphine_Name", "Seraphine"),
        ("Character_Aatrox_Name", "Aatrox"),
        ("", "Shown Name"),
    ],
)
def test_a_champions_alias_is_read_from_either_form_of_the_raw_name(
    raw_champion_name: str, alias: str
) -> None:
    player = ScoreboardPlayer.model_validate(
        {"championName": "Shown Name", "rawChampionName": raw_champion_name, "team": "ORDER"}
    )
    assert player.champion_alias() == alias


async def test_a_champion_named_in_the_other_raw_form_gets_their_record() -> None:
    async with (
        serve(fake_league_client([], set())) as client_url,
        aiohttp.ClientSession() as session,
    ):
        client = LeagueClient(session, client_url, password="", tls_context=None)
        records = await load_player_records(client, {}, pause_seconds=0.0)
    payload = all_game_data(600.0)
    assert isinstance(payload, dict) and isinstance(payload["allPlayers"], list)
    zed_payload = payload["allPlayers"][DEFAULT_PLAYERS.index(ZED)]
    assert isinstance(zed_payload, dict)
    zed_payload["rawChampionName"] = "Character_Zed_Name"
    state = compute_overlay_state(payload, player_records=records)
    zed_card = next(card for card in state.players if card.champion_name == "Zed")
    assert zed_card.intel is not None
    assert zed_card.intel.champion_game_count == 3


async def test_the_engine_looks_the_players_up_when_a_game_starts() -> None:
    requested_paths: list[str] = []
    client_application = fake_league_client(requested_paths, set())
    game_application = web.Application()
    answers: list[JsonValue] = [all_game_data(60.0 + index) for index in range(80)]

    async def answer(_request: web.Request) -> web.Response:
        return web.json_response(answers.pop(0) if answers else None)

    game_application.router.add_get("/liveclientdata/allgamedata", answer)
    async with (
        serve(game_application) as game_url,
        serve(client_application) as client_url,
        aiohttp.ClientSession() as session,
    ):

        async def connect_to_client() -> LeagueClient | None:
            return LeagueClient(session, client_url, password="", tls_context=None)

        engine = OverlayEngine(
            GameApiClient(session, game_url, tls_context=None),
            poll_interval_seconds=0.01,
            connect_to_client=connect_to_client,
            intel_pause_seconds=0.0,
        )
        stop_requested = asyncio.Event()
        engine_task = asyncio.create_task(engine.run(stop_requested))
        for _ in range(200):
            if any(card.intel for card in engine.current_state.players):
                break
            await asyncio.sleep(0.01)
        stop_requested.set()
        await engine_task
    zed_card = next(card for card in engine.current_state.players if card.champion_name == "Zed")
    assert zed_card.intel is not None
    assert zed_card.intel.champion_game_count == 3
    # Two questions for each of the ten players, and Zed's five timelines.
    assert len(requested_paths) == 25


async def test_running_and_recording_together_ask_about_each_player_once(tmp_path: Path) -> None:
    requested_paths: list[str] = []
    client_application = fake_league_client(requested_paths, set())
    game_application = web.Application()
    answers: list[JsonValue] = [all_game_data(60.0 + index * 0.1) for index in range(400)]

    async def answer(_request: web.Request) -> web.Response:
        return web.json_response(answers.pop(0) if answers else None)

    game_application.router.add_get("/liveclientdata/allgamedata", answer)
    overlay_urls: list[str] = []
    async with (
        serve(game_application) as game_url,
        serve(client_application) as client_url,
        aiohttp.ClientSession() as session,
    ):
        settings = Settings(
            game_api_base_url=game_url,
            league_client_base_url=client_url,
            recordings_directory=tmp_path / "recordings",
            download_patch_stats=False,
            patch_data_directory=tmp_path / "patch-data",
            poll_interval_seconds=0.01,
            player_lookup_pause_seconds=0.0,
        )
        stop_requested = asyncio.Event()
        overlay_task = asyncio.create_task(
            run_overlay(settings, stop_requested, overlay_urls.append)
        )
        state = OverlayState(is_game_running=False)
        for _ in range(300):
            await asyncio.sleep(0.01)
            if not overlay_urls:
                continue
            async with session.get(overlay_urls[0] + "state") as response:
                state = OverlayState.model_validate(await response.json())
            if len(requested_paths) >= 25 and any(card.intel for card in state.players):
                break
        # Give the slower of the two time to ask, had it not shared the answers.
        await asyncio.sleep(0.3)
        stop_requested.set()
        await overlay_task
    assert any(card.intel for card in state.players)
    assert len(requested_paths) == 25
    assert len(set(requested_paths)) == 25
