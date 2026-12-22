"""The trends page in Chromium: the record and averages over every recorded game.

Run with `uv run pytest -m browser`. Set OVERLAY_SCREENSHOT_DIRECTORY to keep the screenshots.
"""

import asyncio
import contextlib
import os
import re
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from aiohttp import web
from playwright.async_api import Locator, Page, async_playwright, expect

from browser_pages import shown_texts, too_faint
from game_payloads import all_game_data, game_start_event
from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import GameApiClient
from leagueasymode.game_trends import KeptGame, TrendsKeeper, read_kept_game, save_kept_games
from leagueasymode.overlay_server import create_overlay_application
from local_servers import serve, unused_local_url
from trend_games import write_finished_game

pytestmark = pytest.mark.browser

CHAMPIONS: Final = ("Sion", "Ahri", "Zed", "Miss Fortune", "Dr. Mundo", "Sion", "Ahri")
MODES: Final = ("ARAM: Mayhem", "ARAM: Mayhem", "Ranked Solo/Duo", "Draft Pick", "Swiftplay")
MANY_GAMES: Final = 40


def game_that_is_on() -> web.Application:
    application = web.Application()

    async def all_game_data_route(_request: web.Request) -> web.Response:
        return web.json_response(all_game_data(400.0, [game_start_event()]))

    application.router.add_get("/liveclientdata/allgamedata", all_game_data_route)
    return application


@contextlib.asynccontextmanager
async def running(engine: OverlayEngine) -> AsyncIterator[None]:
    """Run the engine until it has seen that a game is on, and on inside the block."""
    updates = engine.subscribe()
    stop_requested = asyncio.Event()
    engine_task = asyncio.create_task(engine.run(stop_requested))
    try:
        first_state = await asyncio.wait_for(updates.get(), timeout=10)
        assert first_state.is_game_running
        yield
    finally:
        stop_requested.set()
        await engine_task


@contextlib.asynccontextmanager
async def open_trends(keeper: TrendsKeeper, *, is_game_on: bool = False) -> AsyncIterator[Page]:
    async with serve(game_that_is_on()) as game_url, aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(
                session, game_url if is_game_on else unused_local_url(), tls_context=None
            ),
            poll_interval_seconds=0.05,
        )
        application = create_overlay_application(engine, trends_keeper=keeper)
        async with (
            running(engine) if is_game_on else contextlib.nullcontext(),
            serve(application) as overlay_url,
            async_playwright() as playwright,
        ):
            browser = await playwright.chromium.launch(
                executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
            )
            page = await browser.new_page(
                viewport={"width": 900, "height": 900},
                device_scale_factor=2,
                timezone_id="America/Los_Angeles",
            )
            await page.goto(overlay_url + "/trends.html")
            try:
                yield page
            finally:
                await browser.close()


async def keep_screenshot(page: Page, name: str) -> None:
    screenshot_directory = os.environ.get("OVERLAY_SCREENSHOT_DIRECTORY")
    if screenshot_directory:
        await page.screenshot(path=str(Path(screenshot_directory) / f"{name}.png"), full_page=True)


def keep_many_games(directory: Path) -> TrendsKeeper:
    """Keep about forty varied games, with every reason to leave one out among them."""
    paths = [
        write_finished_game(
            directory,
            number,
            champion=CHAMPIONS[number % len(CHAMPIONS)],
            mode=MODES[number * 3 % len(MODES)],
            has_won=number % 11 in (0, 2, 3, 5, 6, 9),
            duration_seconds=900 + 37 * (number * 7 % 31),
            kills=2 + number * 5 % 11,
            deaths=2 + number * 7 % 13,
            assists=3 + number * 3 % 17,
            damage=6_000 + 1_100 * (number * 11 % 17),
        )
        for number in range(MANY_GAMES)
    ]
    left_out_paths = [
        write_finished_game(directory, MANY_GAMES, duration_seconds=75),
        write_finished_game(directory, MANY_GAMES + 1, is_damaged=True),
        write_finished_game(directory, MANY_GAMES + 2, is_damaged=True),
        write_finished_game(directory, MANY_GAMES + 3, has_final_numbers=False),
    ]
    games: list[KeptGame] = [read_kept_game(path) for path in [*paths, *left_out_paths]]
    trends_path = directory / "game-trends.jsonl"
    save_kept_games(trends_path, games)
    return TrendsKeeper(trends_path, directory)


def section(page: Page, title: str) -> Locator:
    return page.locator(".summary-section").filter(
        has=page.get_by_role("heading", name=title, exact=True)
    )


async def expect_rows(table: Locator, rows: Sequence[str]) -> None:
    """Expect a table's rows, each as the text of its cells with a space between them."""
    await expect(table.locator("tbody tr")).to_have_count(len(rows))
    for index, row in enumerate(rows):
        cells = await table.locator("tbody tr").nth(index).locator("th, td").all_inner_texts()
        assert " | ".join(cell.strip() for cell in cells) == row


async def test_before_any_game_the_page_says_so(tmp_path: Path) -> None:
    async with open_trends(TrendsKeeper(tmp_path / "game-trends.jsonl", tmp_path)) as page:
        await expect(page.locator(".summary-result")).to_have_text("No games yet", timeout=5000)
        await expect(page.locator(".summary-section")).to_have_count(0)
        await keep_screenshot(page, "feature-trends-0-games")


async def test_one_game_shows_its_record_and_numbers(tmp_path: Path) -> None:
    write_finished_game(tmp_path, 0, champion="Sion", mode="ARAM: Mayhem", deaths=9)
    keeper = TrendsKeeper(tmp_path / "game-trends.jsonl", tmp_path)
    async with open_trends(keeper) as page:
        # Read from its recording while the page is open.
        await expect(page.locator(".summary-detail")).to_have_text(
            "1 game · 1 won, 0 lost", timeout=10_000
        )
        await expect_rows(
            section(page, "Averages"),
            [
                "Deaths a minute | 0.45",
                "Damage share | 20%",
                "Kill participation | 50%",
            ],
        )
        await expect_rows(section(page, "By champion"), ["Sion | 1 | 1 | 0 | 0.45 | 20% | 50%"])
        await expect_rows(section(page, "By mode"), ["ARAM: Mayhem | 1 | 1 | 0 | 0.45 | 20% | 50%"])
        # Noon UTC is still the same day in California.
        await expect_rows(
            section(page, "Every game"),
            ["Dec 1, 2026 | Sion | ARAM: Mayhem | Won | 20:00 | 0.45 | 20% | 50%"],
        )
        # A lone game's bars would compare with nothing.
        await expect(page.locator(".trends-bar")).to_have_count(0)
        await expect(page.locator(".trends-progress")).to_have_text("")
        await keep_screenshot(page, "feature-trends-1-game")


async def test_forty_games_compare_the_last_ten_with_all(tmp_path: Path) -> None:
    async with open_trends(keep_many_games(tmp_path)) as page:
        await expect(page.locator(".summary-detail")).to_have_text(
            "40 games · 23 won, 17 lost", timeout=10_000
        )
        await expect(section(page, "Averages").locator("thead th")).to_have_text(
            ["", "Last 10 games", "All 40 games"]
        )
        await expect(section(page, "Every game").locator("tbody tr")).to_have_count(MANY_GAMES)
        await expect(section(page, "By mode").locator("tbody tr")).to_have_count(4)
        await expect(page.locator(".trends-left-out")).to_have_text(
            "Left out: 1 remake or Practice Tool game, 1 game League sent no final numbers for, "
            "2 damaged copies."
        )
        # The bar of the game with the most deaths a minute fills its track; the others compare.
        widths = await (
            section(page, "Every game")
            .locator("tbody tr td:nth-child(6) .trends-bar")
            .evaluate_all("bars => bars.map((bar) => bar.style.width)")
        )
        assert "100%" in widths
        assert len(set(widths)) > 10
        # Nothing is cut off or scrolls sideways at the width the page is read in.
        overflow = await page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        assert overflow == 0
        await keep_screenshot(page, "feature-trends-40-games")
        await page.emulate_media(color_scheme="dark")
        await keep_screenshot(page, "feature-trends-40-games-dark")


async def test_every_text_is_dark_enough_to_read_in_the_light(tmp_path: Path) -> None:
    async with open_trends(keep_many_games(tmp_path)) as page:
        await expect(page.locator(".trends-left-out")).not_to_be_empty(timeout=10_000)
        light_texts = await shown_texts(page)
        places = {text.place for text in light_texts}
        assert places >= {"a.page-link", "th", "p.trends-note", "p.trends-left-out"}
        assert too_faint(light_texts) == []
        # In the dark they were bright enough, and stay as they were.
        await page.emulate_media(color_scheme="dark")
        dark_color_by_place = {text.place: text.color for text in await shown_texts(page)}
        assert dark_color_by_place["a.page-link"] == "rgb(57, 135, 229)"
        assert dark_color_by_place["p.trends-note"] == "rgb(137, 135, 129)"
        assert dark_color_by_place["p.trends-left-out"] == "rgb(137, 135, 129)"


async def test_a_narrow_window_scrolls_the_tables_and_not_the_page(tmp_path: Path) -> None:
    async with open_trends(keep_many_games(tmp_path)) as page:
        await expect(section(page, "Every game")).to_be_visible(timeout=10_000)
        await page.set_viewport_size({"width": 420, "height": 800})
        overflow = await page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        assert overflow == 0
        await keep_screenshot(page, "feature-trends-40-games-narrow")


async def test_text_from_a_recording_is_never_read_as_html(tmp_path: Path) -> None:
    marked_up = "<img src=x onerror=\"document.title='hacked'\">"
    write_finished_game(tmp_path, 0, champion=marked_up, mode="<b>Mode</b>")
    keeper = TrendsKeeper(tmp_path / "game-trends.jsonl", tmp_path)
    async with open_trends(keeper) as page:
        champion_name = section(page, "By champion").locator("tbody th")
        await expect(champion_name).to_have_text(marked_up, timeout=10_000)
        await expect(section(page, "By mode").locator("tbody th")).to_have_text("<b>Mode</b>")
        await expect(page.locator("main img, main b")).to_have_count(0)
        await expect(page).to_have_title(re.compile("^Trends"))


async def test_during_a_game_the_page_shows_what_is_kept_and_says_the_rest_waits(
    tmp_path: Path,
) -> None:
    kept_path = write_finished_game(tmp_path, 0, champion="Sion")
    trends_path = tmp_path / "game-trends.jsonl"
    save_kept_games(trends_path, [read_kept_game(kept_path)])
    write_finished_game(tmp_path, 1)
    keeper = TrendsKeeper(trends_path, tmp_path)
    async with open_trends(keeper, is_game_on=True) as page:
        await expect(page.locator(".trends-progress")).to_have_text(
            "1 more game is read once the game you are in is over.", timeout=5000
        )
        await expect(page.locator(".summary-detail")).to_have_text("1 game · 1 won, 0 lost")


async def test_games_still_being_read_are_counted_down(tmp_path: Path) -> None:
    for number in range(3):
        write_finished_game(tmp_path, number)
    keeper = TrendsKeeper(tmp_path / "game-trends.jsonl", tmp_path)
    async with open_trends(keeper) as page:
        await expect(page.locator(".trends-progress")).to_have_text(
            re.compile(r"^Reading your recorded games: \d more to go\.$"), timeout=5000
        )
        await expect(page.locator(".summary-detail")).to_have_text(
            "3 games · 3 won, 0 lost", timeout=10_000
        )
        await expect(page.locator(".trends-progress")).to_have_text("")


async def test_the_last_game_and_the_trends_lead_to_each_other(tmp_path: Path) -> None:
    async with open_trends(TrendsKeeper(tmp_path / "game-trends.jsonl", tmp_path)) as page:
        await page.get_by_role("link", name="Last game").click()
        await expect(page).to_have_url(re.compile(r"/summary\.html$"))
        await page.get_by_role("link", name="All your games").click()
        await expect(page).to_have_url(re.compile(r"/trends\.html$"))
