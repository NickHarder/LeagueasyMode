"""The trends over every recorded game: each game read once, kept, and averaged."""

import asyncio
import json
from pathlib import Path
from typing import Final

import aiohttp
import pytest

from games_with_deaths import FIVE_FALL, THREE_DOWN, TWICE_OUTNUMBERED
from leagueasymode import game_trends as game_trends_module
from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import GameApiClient
from leagueasymode.game_trends import (
    GameTrends,
    KeptGame,
    LeftOutCount,
    TrendsKeeper,
    read_kept_game,
    trends_of,
)
from leagueasymode.overlay_server import create_overlay_application
from local_servers import serve, unused_local_url
from trend_games import FIRST_GAME_AT, write_finished_game

SCHEMA_PATH: Final = Path(__file__).parents[1] / "overlay" / "web" / "game_trends.schema.json"


def trends_from(recording_paths: list[Path]) -> GameTrends:
    return trends_of(
        [read_kept_game(path) for path in recording_paths],
        unread_recording_names=[],
        is_waiting=False,
    )


async def read_every_game(keeper: TrendsKeeper) -> GameTrends:
    """Ask for the trends as the page does, until every recording is read."""
    for _ in range(400):
        trends = await keeper.current_trends(is_game_running=lambda: False)
        if trends.unread_count == 0:
            return trends
        await asyncio.sleep(0.01)
    raise AssertionError("the recordings were not all read")


def test_a_game_is_read_from_its_end_of_game_numbers(tmp_path: Path) -> None:
    recording_path = write_finished_game(
        tmp_path, champion="Sion", mode="ARAM: Mayhem", deaths=9, duration_seconds=1080
    )
    kept = read_kept_game(recording_path)
    assert kept.recording_name == "game-000.jsonl.xz"
    assert kept.left_out is None
    (row,) = trends_from([recording_path]).games
    assert row.started_at == FIRST_GAME_AT
    assert (row.champion, row.mode, row.has_won) == ("Sion", "ARAM: Mayhem", True)
    assert row.duration_seconds == 1080
    # 9 deaths in 18 minutes; 10,000 of the team's 50,000 damage; 12 of the team's 24 kills.
    assert row.deaths_per_minute == pytest.approx(0.5)
    assert row.damage_share == pytest.approx(0.2)
    assert row.kill_participation == pytest.approx(0.5)


def test_the_record_is_told_by_champion_and_by_mode(tmp_path: Path) -> None:
    trends = trends_from(
        [
            write_finished_game(tmp_path, 0, champion="Sion", mode="ARAM: Mayhem"),
            write_finished_game(tmp_path, 1, champion="Ahri", mode="Draft Pick", has_won=False),
            write_finished_game(tmp_path, 2, champion="Sion", mode="Draft Pick", has_won=False),
            write_finished_game(tmp_path, 3, champion="Zed", mode="ARAM: Mayhem"),
        ]
    )
    assert [(group.name, group.win_count, group.loss_count) for group in trends.by_champion] == [
        ("Sion", 1, 1),
        ("Ahri", 0, 1),
        ("Zed", 1, 0),
    ]
    assert [(group.name, group.win_count, group.loss_count) for group in trends.by_mode] == [
        ("ARAM: Mayhem", 2, 0),
        ("Draft Pick", 0, 2),
    ]
    # The newest game is the first row.
    assert [row.champion for row in trends.games] == ["Zed", "Sion", "Ahri", "Sion"]


def test_the_last_ten_games_are_averaged_beside_all_of_them(tmp_path: Path) -> None:
    # Two games of 12 deaths in 20 minutes, then ten of 6.
    paths = [
        write_finished_game(tmp_path, number, deaths=12 if number < 2 else 6)
        for number in range(12)
    ]
    trends = trends_from(paths)
    assert trends.last_games is not None
    assert trends.last_games.game_count == 10
    assert trends.last_games.deaths_per_minute == pytest.approx(0.3)
    assert trends.all_games.game_count == 12
    assert trends.all_games.deaths_per_minute == pytest.approx((2 * 0.6 + 10 * 0.3) / 12)
    # Up to ten games the last ten are all of them, and are not told twice.
    assert trends_from(paths[:10]).last_games is None


def test_a_share_that_cannot_be_worked_out_is_left_out_of_the_average(tmp_path: Path) -> None:
    trends = trends_from(
        [
            write_finished_game(tmp_path, 0),
            write_finished_game(tmp_path, 1, kills=0, assists=0, teammate_kills=0),
        ]
    )
    assert trends.games[0].kill_participation is None
    assert trends.games[1].kill_participation == pytest.approx(0.5)
    assert trends.all_games.kill_participation == pytest.approx(0.5)


def test_games_that_say_nothing_are_left_out_and_counted(tmp_path: Path) -> None:
    junk_path = tmp_path / "junk.jsonl.xz"
    junk_path.write_bytes(b"junk")
    trends = trends_from(
        [
            write_finished_game(tmp_path, 0),
            write_finished_game(tmp_path, 1, duration_seconds=75),
            write_finished_game(tmp_path, 2, game_mode="PRACTICETOOL"),
            write_finished_game(tmp_path, 3, has_final_numbers=False),
            write_finished_game(tmp_path, 4, is_damaged=True),
            junk_path,
        ]
    )
    assert trends.all_games.game_count == 1
    assert trends.left_out == [
        LeftOutCount(reason="not_a_full_game", count=2),
        LeftOutCount(reason="no_final_numbers", count=1),
        LeftOutCount(reason="damaged", count=1),
        LeftOutCount(reason="unreadable", count=1),
    ]


def test_a_game_says_how_many_of_your_deaths_came_outnumbered(tmp_path: Path) -> None:
    trends = trends_from(
        [
            write_finished_game(tmp_path, 0),
            write_finished_game(tmp_path, 1, downtimes_by_champion=TWICE_OUTNUMBERED),
        ]
    )
    assert [(row.recording_name, row.outnumbered_deaths) for row in trends.games] == [
        ("game-001.jsonl.xz", 2),
        # On the Rift nobody counts them.
        ("game-000.jsonl.xz", None),
    ]


def test_a_game_says_how_often_you_stayed_too_long_after_a_big_lead(tmp_path: Path) -> None:
    trends = trends_from(
        [
            write_finished_game(tmp_path, 0),
            write_finished_game(tmp_path, 1, downtimes_by_champion=THREE_DOWN),
            write_finished_game(tmp_path, 2, downtimes_by_champion={**THREE_DOWN, **FIVE_FALL}),
        ]
    )
    assert [(row.recording_name, row.overstays) for row in trends.games] == [
        ("game-002.jsonl.xz", 1),
        ("game-001.jsonl.xz", 0),
        # On the Rift nobody counts them.
        ("game-000.jsonl.xz", None),
    ]


async def test_a_game_build_284_kept_is_read_again_for_the_overstays_it_did_not_keep(
    tmp_path: Path,
) -> None:
    trends_path = tmp_path / "game-trends.jsonl"
    write_finished_game(tmp_path, 0, downtimes_by_champion={**THREE_DOWN, **FIVE_FALL})
    await read_every_game(TrendsKeeper(trends_path, tmp_path))
    old_line = json.loads(trends_path.read_text())
    assert old_line["facts_version"] == 3
    old_line["facts_version"] = 2
    del old_line["played"]["overstays"]
    trends_path.write_text(json.dumps(old_line) + "\n")
    trends = await read_every_game(TrendsKeeper(trends_path, tmp_path))
    assert [row.overstays for row in trends.games] == [1]


async def test_a_game_kept_by_an_older_build_is_read_again_for_what_it_did_not_keep(
    tmp_path: Path,
) -> None:
    trends_path = tmp_path / "game-trends.jsonl"
    paths = [
        write_finished_game(tmp_path, number, downtimes_by_champion=TWICE_OUTNUMBERED)
        for number in range(3)
    ]
    await read_every_game(TrendsKeeper(trends_path, tmp_path))
    # As build 280 kept them: neither the count nor the version is on the line.
    old_lines = [json.loads(line) for line in trends_path.read_bytes().splitlines()]
    for old_line in old_lines:
        del old_line["facts_version"]
        del old_line["played"]["outnumbered_deaths"]
    trends_path.write_text("".join(json.dumps(old_line) + "\n" for old_line in old_lines))
    # One recording is gone and one is damaged since: what their lines say stays.
    paths[0].unlink()
    paths[1].write_bytes(b"junk")
    trends = await read_every_game(TrendsKeeper(trends_path, tmp_path))
    assert [(row.recording_name, row.outnumbered_deaths) for row in trends.games] == [
        ("game-002.jsonl.xz", 2),
        ("game-001.jsonl.xz", None),
        ("game-000.jsonl.xz", None),
    ]
    assert trends.left_out == []
    # And none is read a third time.
    next_trends = await TrendsKeeper(trends_path, tmp_path).current_trends(
        is_game_running=lambda: False
    )
    assert next_trends.unread_count == 0


def test_no_game_gives_no_average(tmp_path: Path) -> None:
    trends = trends_from([])
    assert trends.games == []
    assert trends.all_games.game_count == 0
    assert trends.all_games.deaths_per_minute is None


def test_a_game_recorded_twice_counts_once(tmp_path: Path) -> None:
    # Two engines on one Mac each recorded the game of 2026-10-29.
    trends = trends_from(
        [
            write_finished_game(tmp_path, 0, game_id=7300000042, champion="Sion"),
            write_finished_game(tmp_path, 1, game_id=7300000042, champion="Sion"),
        ]
    )
    assert trends.all_games.game_count == 1


async def test_each_recording_is_read_once_and_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_names: list[str] = []

    def read_and_note(recording_path: Path) -> KeptGame:
        read_names.append(recording_path.name)
        return read_kept_game(recording_path)

    monkeypatch.setattr(game_trends_module, "read_kept_game", read_and_note)
    recordings_directory = tmp_path / "recordings"
    recordings_directory.mkdir()
    trends_path = tmp_path / "trends" / "game-trends.jsonl"
    paths = [write_finished_game(recordings_directory, number) for number in range(2)]
    # A game still being recorded is not finished, and is not read.
    write_finished_game(recordings_directory, 2, is_compressed=False)
    first_keeper = TrendsKeeper(trends_path, recordings_directory)
    assert (await read_every_game(first_keeper)).all_games.game_count == 2
    # The newest first, since the post-game window waits for the last game and the few before it.
    assert read_names == ["game-001.jsonl.xz", "game-000.jsonl.xz"]
    # The next engine finds both kept, one of them with its recording gone, and reads the new one.
    paths[0].unlink()
    write_finished_game(recordings_directory, 3)
    next_trends = await read_every_game(TrendsKeeper(trends_path, recordings_directory))
    assert next_trends.all_games.game_count == 3
    assert read_names == ["game-001.jsonl.xz", "game-000.jsonl.xz", "game-003.jsonl.xz"]


async def test_a_damaged_line_of_the_kept_games_costs_only_its_own_game(tmp_path: Path) -> None:
    trends_path = tmp_path / "game-trends.jsonl"
    for number in range(3):
        write_finished_game(tmp_path, number)
    await read_every_game(TrendsKeeper(trends_path, tmp_path))
    lines = trends_path.read_bytes().splitlines()
    assert len(lines) == 3
    trends_path.write_bytes(b"\n".join([lines[0][:40], b"\xff\xfe not text", lines[2]]) + b"\n")
    # The two games whose lines are lost are read from their recordings again.
    trends = await read_every_game(TrendsKeeper(trends_path, tmp_path))
    assert trends.all_games.game_count == 3
    assert len(trends_path.read_bytes().splitlines()) == 3


async def test_a_recording_that_cannot_be_read_is_tried_again_by_the_next_engine(
    tmp_path: Path,
) -> None:
    trends_path = tmp_path / "game-trends.jsonl"
    whole_path = write_finished_game(tmp_path, 0)
    whole_bytes = whole_path.read_bytes()
    whole_path.write_bytes(whole_bytes[:-40])
    keeper = TrendsKeeper(trends_path, tmp_path)
    assert (await read_every_game(keeper)).left_out == [LeftOutCount(reason="unreadable", count=1)]
    whole_path.write_bytes(whole_bytes)
    trends = await read_every_game(TrendsKeeper(trends_path, tmp_path))
    assert (trends.all_games.game_count, trends.left_out) == (1, [])


async def test_no_recording_is_read_during_a_game(tmp_path: Path) -> None:
    write_finished_game(tmp_path, 0)
    keeper = TrendsKeeper(tmp_path / "game-trends.jsonl", tmp_path)
    for _ in range(3):
        trends = await keeper.current_trends(is_game_running=lambda: True)
        assert (trends.unread_count, trends.is_waiting) == (1, True)
        await asyncio.sleep(0.02)
    assert (await read_every_game(keeper)).all_games.game_count == 1


async def test_a_game_that_starts_stops_the_reading_after_the_recording_in_hand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(3):
        write_finished_game(tmp_path, number)
    read_names: list[str] = []

    def read_and_note(recording_path: Path) -> KeptGame:
        read_names.append(recording_path.name)
        return read_kept_game(recording_path)

    monkeypatch.setattr(game_trends_module, "read_kept_game", read_and_note)
    keeper = TrendsKeeper(tmp_path / "game-trends.jsonl", tmp_path)
    # The game starts while the first recording is read.
    await keeper.current_trends(is_game_running=lambda: bool(read_names))
    await asyncio.sleep(0.5)
    assert read_names == ["game-002.jsonl.xz"]


async def test_trends_that_cannot_be_kept_still_show(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    write_finished_game(tmp_path, 0)
    blocked_parent = tmp_path / "a-file"
    blocked_parent.write_text("")
    trends = await read_every_game(TrendsKeeper(blocked_parent / "game-trends.jsonl", tmp_path))
    assert trends.all_games.game_count == 1
    assert "could not keep the trends" in caplog.text


async def test_the_trends_are_served_to_this_machine_only(tmp_path: Path) -> None:
    write_finished_game(tmp_path, 0, champion="Sion")
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        keeper = TrendsKeeper(tmp_path / "game-trends.jsonl", tmp_path)
        async with serve(create_overlay_application(engine, trends_keeper=keeper)) as overlay_url:
            async with session.get(
                overlay_url + "/trends", headers={"Host": "attacker.example:80"}
            ) as refused_response:
                assert refused_response.status == 403
            async with session.get(overlay_url + "/trends") as first_response:
                assert GameTrends.model_validate(await first_response.json()).unread_count == 1
            await read_every_game(keeper)
            async with session.get(overlay_url + "/trends") as response:
                assert response.status == 200
                trends = GameTrends.model_validate(await response.json())
            async with session.get(overlay_url + "/trends.html") as page_response:
                assert page_response.status == 200
                assert "/trends.js" in await page_response.text()
    assert [row.champion for row in trends.games] == ["Sion"]


async def test_with_nowhere_to_read_games_from_the_trends_are_empty() -> None:
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        async with (
            serve(create_overlay_application(engine)) as overlay_url,
            session.get(overlay_url + "/trends") as response,
        ):
            assert GameTrends.model_validate(await response.json()).games == []


async def test_the_server_stops_while_recordings_are_still_unread(tmp_path: Path) -> None:
    for number in range(30):
        write_finished_game(tmp_path, number)
    trends_path = tmp_path / "game-trends.jsonl"
    keeper = TrendsKeeper(trends_path, tmp_path)

    def kept_line_count() -> int:
        return len(trends_path.read_bytes().splitlines()) if trends_path.exists() else 0

    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        async with (
            serve(create_overlay_application(engine, trends_keeper=keeper)) as overlay_url,
            session.get(overlay_url + "/trends") as response,
        ):
            assert response.status == 200
    kept_count_at_the_stop = await asyncio.to_thread(kept_line_count)
    await asyncio.sleep(0.5)
    # The recording in hand at the stop may still be kept; none after it is.
    assert await asyncio.to_thread(kept_line_count) <= kept_count_at_the_stop + 1 < 30


def test_the_pages_contract_file_is_current() -> None:
    # overlay/web/src/trends_state.ts mirrors this schema. When the contract changes, run:
    # uv run python -m leagueasymode.game_trends > overlay/web/game_trends.schema.json
    assert json.loads(SCHEMA_PATH.read_text()) == GameTrends.model_json_schema()
