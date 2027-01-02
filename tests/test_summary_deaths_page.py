"""The post-game window's deaths in Chromium: how long you were down, and who was alive.

Run with `uv run pytest -m browser`. Set OVERLAY_SCREENSHOT_DIRECTORY to keep a screenshot.
"""

import asyncio
import contextlib
import datetime
import itertools
import json
import os
import re
import time
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any, Final

import aiohttp
import pytest
from playwright.async_api import Page, expect

from browser_pages import open_page, shown_texts, too_faint
from games_with_deaths import TWICE_OUTNUMBERED
from leagueasymode import game_trends as game_trends_module
from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import GameApiClient
from leagueasymode.game_summary import GameSummary, SummaryDeath, SummaryMoment, SummaryPoint
from leagueasymode.game_trends import (
    KEPT_FACTS_VERSION,
    KeptGame,
    PlayedGame,
    TrendsKeeper,
    read_kept_game,
    save_kept_games,
)
from leagueasymode.overlay_server import create_overlay_application
from local_servers import serve, unused_local_url
from trend_games import FIRST_GAME_AT, write_finished_game

pytestmark = pytest.mark.browser

LAST_GAME: Final = "game-2026-11-06T04-32-59Z.jsonl.xz"
MAYHEM: Final = "ARAM: Mayhem"
# The owner's game of 2026-11-06, as the approved picture shows it: when you died, when you were
# back, who was alive, and for how long your side had been the smaller one.
DEATHS: Final = (
    (74.8, 85.8, 5, 4, None, False),
    (145.4, 160.4, 5, 5, None, False),
    (235.9, 254.9, 3, 3, None, False),
    (308.2, 329.2, 5, 5, None, False),
    (497.7, 523.7, 3, 4, 6.92, False),
    (654.2, 686.2, 2, 4, 3.5, False),
    (741.0, 777.0, 2, 1, None, False),
    (797.6, 835.6, 2, 4, 20.6, True),
    (852.7, 892.7, 3, 4, 7.92, False),
    (979.0, 1019.0, 1, 3, 4.17, False),
    (1162.6, 1202.6, 4, 3, None, False),
)
STRUCTURES: Final[tuple[SummaryMoment, ...]] = (
    SummaryMoment(
        game_time_seconds=685.3,
        kind="turret",
        side="enemy",
        text="their team took your mid outer turret",
    ),
    SummaryMoment(
        game_time_seconds=700.0,
        kind="turret",
        side="ally",
        text="your team took their mid outer turret",
    ),
    SummaryMoment(
        game_time_seconds=825.9,
        kind="inhibitor",
        side="enemy",
        text="their team took your mid inhibitor",
    ),
    SummaryMoment(
        game_time_seconds=830.0,
        kind="turret",
        side="enemy",
        text="their team took your nexus turret",
    ),
    SummaryMoment(
        game_time_seconds=835.0,
        kind="turret",
        side="enemy",
        text="their team took your nexus turret",
    ),
)
# The games before it, oldest first: deaths while outnumbered, and whether it was won.
EARLIER_GAMES: Final = (
    (8, False),
    (2, True),
    (3, True),
    (5, False),
    (5, False),
    (4, True),
    (2, True),
    (3, False),
    (1, True),
    (2, True),
    (3, True),
)


def summary_with(
    deaths: Sequence[tuple[float, float, int, int, float | None, bool]] | None,
    moments: Sequence[SummaryMoment] = STRUCTURES,
) -> GameSummary:
    return GameSummary(
        recording_name=LAST_GAME,
        result="loss",
        champion_name="Rengar",
        duration_seconds=1218.0,
        win_chance=[],
        gold_lead_estimated=[],
        gold_lead_true=[SummaryPoint(minute=minute, value=-200 * minute) for minute in range(21)],
        moments=list(moments),
        swings=[],
        deaths=(
            None
            if deaths is None
            else [
                SummaryDeath(
                    died_at_seconds=died_at,
                    back_at_seconds=back_at,
                    ally_count=ally_count,
                    enemy_count=enemy_count,
                    outnumbered_seconds=outnumbered_seconds,
                    has_come_back_to_it=has_come_back_to_it,
                )
                for (
                    died_at,
                    back_at,
                    ally_count,
                    enemy_count,
                    outnumbered_seconds,
                    has_come_back_to_it,
                ) in deaths
            ]
        ),
        scores=[],
    )


def kept_game(
    recording_name: str,
    number: int,
    outnumbered_deaths: int | None,
    *,
    has_won: bool,
    mode: str = MAYHEM,
) -> KeptGame:
    return KeptGame(
        recording_name=recording_name,
        left_out=None,
        played=PlayedGame(
            game_id=None,
            started_at=datetime.datetime(2026, 11, 1, tzinfo=datetime.UTC)
            + datetime.timedelta(hours=number),
            champion="Sion",
            mode=mode,
            has_won=has_won,
            duration_seconds=1200,
            deaths=12,
            outnumbered_deaths=outnumbered_deaths,
            damage_share=0.2,
            kill_participation=0.5,
        ),
        facts_version=KEPT_FACTS_VERSION,
    )


def kept_games(earlier_games: Sequence[tuple[int, bool]] = EARLIER_GAMES) -> list[KeptGame]:
    """The games before the last one, with one of the Rift between them, and the last one."""
    return [
        *(
            kept_game(f"earlier-{number}", number, count, has_won=has_won)
            for number, (count, has_won) in enumerate(earlier_games)
        ),
        kept_game("on-the-rift", 30, None, has_won=True, mode="Draft Pick"),
        kept_game(LAST_GAME, 40, 5, has_won=False),
        # Opened again after a later game, the window still tells the games before this one.
        kept_game("later", 50, 9, has_won=False),
    ]


@contextlib.asynccontextmanager
async def open_summary(
    tmp_path: Path, summary: GameSummary | dict[str, Any], games: Sequence[KeptGame] = ()
) -> AsyncIterator[Page]:
    summary_path = tmp_path / "last-game.json"
    summary_path.write_text(
        summary.model_dump_json() if isinstance(summary, GameSummary) else json.dumps(summary)
    )
    trends_path = tmp_path / "game-trends.jsonl"
    save_kept_games(trends_path, games)
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        application = create_overlay_application(
            engine,
            summary_path=summary_path,
            trends_keeper=TrendsKeeper(trends_path, tmp_path / "recordings"),
        )
        async with serve(application) as overlay_url, open_page(width=900, height=1400) as page:
            await page.goto(overlay_url + "/summary.html")
            await expect(page.locator(".summary-result")).to_be_visible(timeout=5000)
            yield page


async def keep_screenshot(page: Page, name: str) -> None:
    screenshot_directory = os.environ.get("OVERLAY_SCREENSHOT_DIRECTORY")
    if screenshot_directory:
        await page.screenshot(path=str(Path(screenshot_directory) / f"{name}.png"), full_page=True)


async def test_the_window_opens_with_how_long_you_were_dead_and_how_often_outnumbered(
    tmp_path: Path,
) -> None:
    async with open_summary(tmp_path, summary_with(DEATHS), kept_games()) as page:
        sections = page.locator(".summary-section")
        deaths = sections.first
        # 318 seconds of the 1218.
        await expect(deaths.locator("h2")).to_have_text("Dead for 5:18 of 20:18")
        await expect(deaths.locator(".deaths-told")).to_have_text(
            "11 deaths. 5 came while you were outnumbered. "
            "Your 11 games before: about 2 in a win, 5 in a loss."
        )
        await expect(sections.nth(1).locator("h2")).to_have_text(
            "Deaths while outnumbered: this game and the 11 before it"
        )
        # Then the roast, the gold lead, and the list, as the approved picture has them.
        await expect(sections.nth(2)).to_have_class(re.compile("case-file"))
        await expect(sections.nth(3).locator("h2")).to_have_text("Gold lead")
        await expect(sections.nth(4).locator("h2")).to_have_text("Every kill and turret")
        await keep_screenshot(page, "post-game-deaths")


async def test_the_timeline_marks_the_deaths_and_what_your_team_lost(tmp_path: Path) -> None:
    async with open_summary(tmp_path, summary_with(DEATHS)) as page:
        timeline = page.locator(".deaths-timeline")
        await expect(timeline.locator(".death-span")).to_have_count(11)
        await expect(timeline.locator(".death-span[data-outnumbered=true]")).to_have_count(5)
        await expect(timeline.locator(".death-count")).to_have_text(
            ["3 v 4", "2 v 4", "2 v 4", "3 v 4", "1 v 3"]
        )
        # The turret your team took is none of them.
        await expect(timeline.locator(".death-loss")).to_have_count(4)
        await expect(page.locator(".deaths-legend span")).to_have_text(
            ["died outnumbered", "other deaths", "your team lost a turret or inhibitor"]
        )
        await expect(timeline.locator(".chart-tick")).to_have_text(
            ["0:00", "5:00", "10:00", "15:00", "20:00"]
        )


async def test_each_death_while_outnumbered_says_for_how_long_and_what_it_cost(
    tmp_path: Path,
) -> None:
    async with open_summary(tmp_path, summary_with(DEATHS)) as page:
        rows = page.locator(".deaths-table tr")
        cells = [await row.locator("td").all_inner_texts() for row in await rows.all()]
        assert cells == [
            ["8:18", "3 v 4", "outnumbered for 7 s before you died", ""],
            ["10:54", "2 v 4", "4 s", "turret lost while you were down"],
            [
                "13:18",
                "2 v 4",
                "21 s: you walked back into it",
                "2 turrets and inhibitor lost while you were down",
            ],
            ["14:13", "3 v 4", "8 s", ""],
            ["16:19", "1 v 3", "4 s", ""],
        ]


async def test_the_bars_tell_each_game_and_whether_it_was_won(tmp_path: Path) -> None:
    async with open_summary(tmp_path, summary_with(DEATHS), kept_games()) as page:
        bars = page.locator(".earlier-games .earlier-game")
        await expect(bars).to_have_count(12)
        counts = [*(count for count, _won in EARLIER_GAMES), 5]
        results = [*("W" if won else "L" for _count, won in EARLIER_GAMES), "L"]
        await expect(bars.locator(".bar-value")).to_have_text([str(count) for count in counts])
        await expect(bars.locator(".chart-tick")).to_have_text(results)
        await expect(page.locator(".earlier-games-legend span")).to_have_text(["won", "lost"])
        # A game's champion and day show under the pointer.
        await bars.nth(0).hover()
        await expect(page.locator(".earlier-games .chart-tooltip")).to_have_text(
            re.compile(r"Sion.*8 deaths while outnumbered", re.DOTALL)
        )


@pytest.mark.parametrize(
    ("earlier_games", "told"),
    [
        # Too few games say nothing of what is usual for you.
        (((3, True), (4, False)), None),
        (((1, True), (2, True), (2, True)), "Your 3 games before: about 2 in a win."),
        (((4, False), (4, False), (5, False)), "Your 3 games before: about 4 in a loss."),
    ],
)
async def test_the_games_before_are_told_as_far_as_there_are_any(
    tmp_path: Path, earlier_games: Sequence[tuple[int, bool]], told: str | None
) -> None:
    async with open_summary(tmp_path, summary_with(DEATHS), kept_games(earlier_games)) as page:
        text = "11 deaths. 5 came while you were outnumbered."
        if told is None:
            # Long enough for the answer to have come.
            await asyncio.sleep(0.5)
        await expect(page.locator(".deaths-told")).to_have_text(
            text if told is None else f"{text} {told}"
        )
        await expect(page.locator(".earlier-games")).to_have_count(0 if told is None else 1)


@pytest.mark.parametrize(
    ("deaths", "told"),
    [
        (DEATHS[:1], "1 death. None came while you were outnumbered."),
        (DEATHS[4:5], "1 death. 1 came while you were outnumbered."),
        (DEATHS[:3], "3 deaths. None came while you were outnumbered."),
        (DEATHS[4:6], "2 deaths. 2 came while you were outnumbered."),
        (DEATHS[3:6], "3 deaths. 2 came while you were outnumbered."),
    ],
)
async def test_the_deaths_are_told_in_a_sentence_whatever_their_number(
    tmp_path: Path,
    deaths: Sequence[tuple[float, float, int, int, float | None, bool]],
    told: str,
) -> None:
    async with open_summary(tmp_path, summary_with(deaths)) as page:
        await expect(page.locator(".deaths-told")).to_have_text(told)


async def test_a_game_without_a_death_says_only_that(tmp_path: Path) -> None:
    async with open_summary(tmp_path, summary_with([])) as page:
        section = page.locator(".summary-section").first
        await expect(section.locator("h2")).to_have_text("You never died")
        await expect(section.locator("svg, table, p")).to_have_count(0)


async def test_a_moment_of_being_fewer_is_not_called_0_seconds(tmp_path: Path) -> None:
    deaths = [(497.7, 523.7, 4, 5, 0.3, False), (654.2, 686.2, 4, 5, 1.2, False)]
    async with open_summary(tmp_path, summary_with(deaths)) as page:
        cells = page.locator(".deaths-table td:nth-child(3)")
        await expect(cells).to_have_text(["outnumbered for under a second before you died", "1 s"])


async def test_counts_of_deaths_close_together_do_not_cover_each_other(tmp_path: Path) -> None:
    deaths = [(300.0 + 30 * number, 320.0 + 30 * number, 3, 5, 4.0, False) for number in range(8)]
    async with open_summary(tmp_path, summary_with(deaths)) as page:
        boxes = [
            box
            for count in await page.locator(".death-count").all()
            if (box := await count.bounding_box()) is not None
        ]
        assert len(boxes) >= 3
        for earlier, later in itertools.pairwise(boxes):
            assert earlier["x"] + earlier["width"] < later["x"]
        # Those left out are in the table.
        await expect(page.locator(".deaths-table tr")).to_have_count(8)


async def test_every_kill_and_turret_is_folded_until_it_is_opened(tmp_path: Path) -> None:
    async with open_summary(tmp_path, summary_with(DEATHS)) as page:
        moments = page.locator(".summary-moments li")
        await expect(moments).to_have_count(5)
        await expect(moments.first).to_be_hidden()
        await page.get_by_text("Every kill and turret").click()
        await expect(moments.first).to_be_visible()


@pytest.mark.parametrize("is_of_an_older_build", [False, True])
async def test_a_game_whose_deaths_are_not_told_shows_as_it_did(
    tmp_path: Path, *, is_of_an_older_build: bool
) -> None:
    # On the Rift, and in a summary that build 280 wrote.
    summary = summary_with(None).model_dump(mode="json")
    if is_of_an_older_build:
        del summary["deaths"]
    async with open_summary(tmp_path, summary, kept_games()) as page:
        await expect(page.locator(".summary-result")).to_have_text("Defeat")
        await expect(page.locator(".summary-section h2")).to_have_text(
            [re.compile("Roast|."), "Gold lead", "Key moments"]
        )
        await expect(page.locator(".summary-moments li").first).to_be_visible()


@pytest.mark.parametrize("color_scheme", ["light", "dark"])
async def test_every_text_about_your_deaths_can_be_read(tmp_path: Path, color_scheme: str) -> None:
    async with open_summary(tmp_path, summary_with(DEATHS), kept_games()) as page:
        await page.emulate_media(color_scheme="dark" if color_scheme == "dark" else "light")
        await expect(page.locator(".earlier-games")).to_be_visible()
        texts = await shown_texts(page)
        assert {text.place for text in texts} >= {"text.death-count", "text.bar-value"}
        assert too_faint(texts) == []
        await keep_screenshot(page, f"post-game-deaths-{color_scheme}")


async def test_the_games_before_are_up_to_eleven_of_the_same_mode(tmp_path: Path) -> None:
    games = [
        *(kept_game(f"earlier-{number:02}", number, 2, has_won=True) for number in range(13)),
        # Another mode's games are played otherwise, and say nothing of this one.
        kept_game("another-mode", 35, 9, has_won=False, mode="ARAM"),
        kept_game(LAST_GAME, 40, 5, has_won=False),
    ]
    async with open_summary(tmp_path, summary_with(DEATHS), games) as page:
        values = page.locator(".earlier-games .bar-value")
        await expect(values).to_have_text([*(["2"] * 11), "5"])
        await expect(page.locator(".deaths-told")).to_have_text(
            re.compile(r"Your 11 games before: about 2 in a win\.$")
        )


@pytest.mark.parametrize("kept_count", [0, 14])
async def test_the_games_before_wait_until_the_newest_are_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kept_count: int
) -> None:
    # Nothing is read until a page asks, so after a real game the last one never is; nor, when the
    # window was not opened for a while, are the few before it. Drawn as soon as any eleven were
    # known, the bars left those few out and called the rest "the 11 before it".
    def read_slowly(recording_path: Path) -> KeptGame:
        # As long as a whole recorded game takes, and a little more than the page waits to ask.
        time.sleep(1.1)
        return read_kept_game(recording_path)

    monkeypatch.setattr(game_trends_module, "read_kept_game", read_slowly)
    recordings_directory = tmp_path / "recordings"
    recordings_directory.mkdir()
    paths = [
        write_finished_game(
            recordings_directory,
            number,
            mode=MAYHEM,
            champion=f"Champion {number}",
            deaths=3,
            downtimes_by_champion=TWICE_OUTNUMBERED,
        )
        for number in range(kept_count, kept_count + 4)
    ]
    games = [
        kept_game(f"game-{number:03}.jsonl.xz", number, 7, has_won=True).model_copy(
            update={
                "played": PlayedGame(
                    game_id=None,
                    started_at=FIRST_GAME_AT + datetime.timedelta(hours=number),
                    champion=f"Champion {number}",
                    mode=MAYHEM,
                    has_won=True,
                    duration_seconds=1200,
                    deaths=9,
                    outnumbered_deaths=7,
                    damage_share=0.2,
                    kill_participation=0.5,
                )
            }
        )
        for number in range(kept_count)
    ]
    summary = summary_with(DEATHS).model_copy(update={"recording_name": paths[-1].name})
    async with open_summary(tmp_path, summary, games) as page:
        values = page.locator(".earlier-games .bar-value")
        expected_values = ["7"] * min(8, kept_count) + ["2"] * 4
        await expect(values).to_have_text(expected_values, timeout=15000)


@pytest.mark.parametrize("window_width", [600, 700, 1400])
async def test_what_a_bar_tells_under_the_pointer_stays_inside_its_card(
    tmp_path: Path, window_width: int
) -> None:
    async with open_summary(tmp_path, summary_with(DEATHS), kept_games()) as page:
        await page.set_viewport_size({"width": window_width, "height": 1000})
        figure = await page.locator(".earlier-games .chart").bounding_box()
        assert figure is not None
        for index in (0, 5, 11):
            await page.locator(".earlier-game").nth(index).hover()
            tooltip = await page.locator(".earlier-games .chart-tooltip").bounding_box()
            assert tooltip is not None
            assert tooltip["x"] >= figure["x"]
            assert tooltip["x"] + tooltip["width"] <= figure["x"] + figure["width"] + 1
            # The game on one line and its count on the next.
            assert tooltip["height"] < 60
