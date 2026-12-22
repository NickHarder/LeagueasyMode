"""The post-game window in Chromium, fed by a built game's summary and history (phase 6.4).

Run with `uv run pytest -m browser`. Set OVERLAY_SCREENSHOT_DIRECTORY to keep a screenshot.
"""

import contextlib
import os
import re
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from aiohttp import web
from playwright.async_api import Page, expect

from browser_pages import CLIPBOARD_PERMISSIONS, open_page, shown_texts, too_faint
from client_game_payloads import (
    details_payload,
    end_of_game_payload,
    summary_payload,
    timeline_payload,
)
from data_dragon_fixtures import fixture_patch_stats
from game_payloads import DEFAULT_PLAYERS, champion_kill_event, turret_killed_event
from leagueasymode.accuracy_history import (
    append_game_accuracy,
    game_accuracy_of,
)
from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import GameApiClient
from leagueasymode.game_summary import game_summary
from leagueasymode.overlay_server import create_overlay_application
from leagueasymode.overlay_state import OverlayPreferences
from leagueasymode.patch_data import CHAMPION_SUMMARY_PATH
from leagueasymode.roast.claude_take import ClaudeTake, ClaudeTakeSettings
from leagueasymode.roast.end_of_game import quick_game_roast
from leagueasymode.roast.last_game import last_game_roast, roast_path_beside
from leagueasymode.roast.rules import LaneRules
from leagueasymode.scoring import read_recorded_game, score_game
from local_servers import serve, unused_local_url
from recorded_games import game_timeline, players_at, write_scored_recording

pytestmark = pytest.mark.browser

SCORED_AT: Final = "2026-10-09T00:00:00+00:00"
FEED: Final = [
    champion_kill_event(1, 400.0, "Shadow Step", "Ahri", []),
    turret_killed_event(2, 610.0, "Turret_TChaos_L2_P3_1_0", "Garen Main"),
]


def write_summary_and_history(tmp_path: Path) -> tuple[Path, Path]:
    summary_path = tmp_path / "last-game.json"
    history_path = tmp_path / "accuracy-history.jsonl"
    for index in range(3):
        directory = tmp_path / f"game-{index}"
        directory.mkdir()
        recording = write_scored_recording(
            directory,
            DEFAULT_PLAYERS,
            timeline=game_timeline(gold_off_by=100 * index),
            winning_team_id=100,
            feed_events=FEED,
        )
        game = read_recorded_game(recording)
        scores = score_game(game, fixture_patch_stats())
        append_game_accuracy(
            history_path,
            game_accuracy_of(directory / f"game-{index}.jsonl.xz", game, scores, SCORED_AT),
        )
        summary_path.write_text(game_summary(recording.name, game, scores).model_dump_json())
    return summary_path, history_path


@contextlib.asynccontextmanager
async def open_summary(
    summary_path: Path,
    history_path: Path,
    claude_take: ClaudeTake | None = None,
    *,
    shows_experimental_estimates: bool = True,
) -> AsyncIterator[Page]:
    # The window's win chance shows only with "Show experimental estimates" on; these tests turn
    # it on, as they were written before it was hidden, but for the one that checks it is not.
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None),
            poll_interval_seconds=1,
            claude_take=claude_take,
            preferences=OverlayPreferences(
                show_experimental_estimates=shows_experimental_estimates
            ),
        )
        application = create_overlay_application(
            engine, summary_path=summary_path, history_path=history_path
        )
        async with serve(application) as overlay_url, open_page(width=900, height=1400) as page:
            await page.goto(overlay_url + "/summary.html")
            yield page


async def keep_screenshot(page: Page, name: str) -> None:
    screenshot_directory = os.environ.get("OVERLAY_SCREENSHOT_DIRECTORY")
    if screenshot_directory:
        await page.screenshot(path=str(Path(screenshot_directory) / f"{name}.png"), full_page=True)


async def test_the_window_shows_the_last_game_reconstructed(tmp_path: Path) -> None:
    summary_path, history_path = write_summary_and_history(tmp_path)
    async with open_summary(summary_path, history_path) as page:
        await expect(page.locator(".summary-result")).to_have_text("Victory", timeout=5000)
        await expect(page.locator(".summary-detail")).to_have_text("Ahri · 15:00")
        # The win chance and the gold lead, each a line; the gold lead has two, with a legend.
        await expect(page.locator(".chart").first.locator(".chart-line")).to_have_count(1)
        # The gold lead as it was, one line; no estimate against the timeline (the owner,
        # 2026-11-03: "no nerd stuff"), and no accuracy table.
        await expect(page.locator(".chart").nth(1).locator(".chart-line")).to_have_count(1)
        await expect(page.locator(".chart-legend-item")).to_have_text(
            ["your team's", "their team's"]
        )
        await expect(page.locator(".summary-accuracy")).to_have_count(0)
        await expect(page.locator(".summary-swings li")).to_have_count(3)
        await expect(page.locator(".summary-moments li")).to_have_text(
            [
                re.compile(r"^6:40\s*Zed killed Ahri$"),
                re.compile(r"^10:10\s*your team took their top outer turret$"),
            ]
        )
        await keep_screenshot(page, "post-game-window")


async def test_by_default_the_window_leaves_out_the_win_chance(tmp_path: Path) -> None:
    # The win chance has not beaten a coin flip on the owner's real games (an independent review,
    # 2026-11-04): without "Show experimental estimates" neither its chart nor what swung it shows.
    summary_path, history_path = write_summary_and_history(tmp_path)
    async with open_summary(summary_path, history_path, shows_experimental_estimates=False) as page:
        await expect(page.locator(".summary-result")).to_have_text("Victory", timeout=5000)
        await expect(page.locator(".chart")).to_have_count(1)
        await expect(page.locator(".chart-plot").first).to_have_attribute(
            "aria-label", re.compile("gold lead")
        )
        await expect(page.locator(".summary-swings")).to_have_count(0)
        await expect(page.locator(".summary-moments li")).to_have_count(2)


async def test_the_crosshair_reads_out_a_minute(tmp_path: Path) -> None:
    summary_path, history_path = write_summary_and_history(tmp_path)
    async with open_summary(summary_path, history_path) as page:
        plot = page.locator(".chart-plot").first
        await expect(plot).to_be_visible(timeout=5000)
        bounds = await plot.bounding_box()
        assert bounds is not None
        await page.mouse.move(bounds["x"] + bounds["width"] * 0.5, bounds["y"] + 40)
        tooltip = page.locator(".chart-tooltip").first
        await expect(tooltip).to_be_visible()
        await expect(tooltip).to_contain_text(re.compile(r"\d+:00\s*\d+%\s*Win chance"))


async def test_before_any_game_the_window_says_so(tmp_path: Path) -> None:
    async with open_summary(tmp_path / "none.json", tmp_path / "none.jsonl") as page:
        await expect(page.locator(".summary-result")).to_have_text("No game yet", timeout=5000)


def write_last_game_roast(tmp_path: Path, summary_path: Path) -> None:
    """Keep a case beside the summary, from a game whose details have the whole scoreboard."""
    directory = tmp_path / "roasted"
    directory.mkdir()
    recording = write_scored_recording(
        directory,
        players_at(are_positions_given=True),
        timeline=timeline_payload(),
        details=details_payload(),
        client_answers={CHAMPION_SUMMARY_PATH: summary_payload()},
    )
    game = read_recorded_game(recording)
    roast = last_game_roast(
        game.client_resources, game.minute_snapshots[-1], lane_rules=LaneRules()
    )
    assert roast is not None
    roast_path_beside(summary_path).write_text(roast.model_dump_json())


async def test_the_case_file_shows_under_the_result(tmp_path: Path) -> None:
    summary_path, history_path = write_summary_and_history(tmp_path)
    write_last_game_roast(tmp_path, summary_path)
    async with open_summary(summary_path, history_path) as page:
        case_file = page.locator(".case-file")
        await expect(case_file.locator(".case-stamp")).not_to_be_empty(timeout=5000)
        await expect(case_file.locator(".case-board tr[data-outcome]")).to_have_count(5)
        await expect(case_file.locator(".case-board tr", has_text="Mid")).to_contain_text(
            re.compile(r"Ahri\s*LeBlanc\s*-1,400[A-Z]+\s*-14\s*lost")
        )
        assert await case_file.locator(".case-lines li").count() > 0
        await expect(case_file.locator(".case-closing-line")).not_to_be_empty()
        await expect(case_file.locator(".case-closing-caption")).to_contain_text("/140")
        await expect(case_file.locator(".case-chip[aria-pressed=true]")).to_have_text(["Our team"])
        await expect(case_file.locator(".case-chip-row[aria-label=Ours] .case-chip")).to_have_text(
            ["Jax", "Lee Sin", "Ahri (you)", "Jinx", "Lulu"]
        )
        # Spice 3 by default, with a "ban speedrun" toggle for 4 (the owner, 2026-11-03); the
        # risk of pasting shows at both.
        await expect(case_file.locator(".case-chip-row[aria-label=Spice]")).to_have_count(0)
        # A slide switch on a row of its own (the owner, 2026-11-03).
        await expect(page.get_by_role("switch", name="ban speedrun")).not_to_be_checked()
        await expect(case_file.locator(".case-risk")).to_contain_text("chat restricted")
        await keep_screenshot(page, "post-game-case-file")


async def test_every_text_is_dark_enough_to_read_in_the_light(tmp_path: Path) -> None:
    summary_path, history_path = write_summary_and_history(tmp_path)
    write_last_game_roast(tmp_path, summary_path)
    async with open_summary(summary_path, history_path) as page:
        await expect(page.locator(".case-closing-line")).not_to_be_empty(timeout=5000)
        # The chart's readout shows under the pointer alone.
        await page.locator(".chart-plot").first.hover()
        await expect(page.locator(".chart-tooltip-time").first).to_be_visible()
        light_texts = await shown_texts(page)
        places = {text.place for text in light_texts}
        assert places >= {
            "a.page-link",
            "th",
            "div.chart-tooltip-time",
            "span.summary-moment-time",
            "text.chart-tick.chart-tick-y",
        }
        assert too_faint(light_texts) == []


async def test_any_of_the_ten_can_be_put_on_trial(tmp_path: Path) -> None:
    summary_path, history_path = write_summary_and_history(tmp_path)
    write_last_game_roast(tmp_path, summary_path)
    async with open_summary(summary_path, history_path) as page:
        case_file = page.locator(".case-file")
        leblanc = case_file.locator(".case-chip", has_text="LeBlanc")
        await leblanc.click(timeout=5000)
        await expect(leblanc).to_have_attribute("aria-pressed", "true")
        await expect(case_file.locator(".case-lines")).to_contain_text("LeBlanc")
        before = await case_file.locator(".case-lines").text_content()
        await page.get_by_role("switch", name="ban speedrun").check()
        await expect(case_file.locator(".case-lines")).not_to_have_text(before or "")
        await expect(case_file.locator(".case-risk")).to_contain_text("chat restricted")
        await expect(case_file.locator(".case-chip[aria-pressed=true]")).to_have_text(["LeBlanc"])
        # A letter opens the exhibits at the one it cites.
        letter = case_file.locator(".case-letter").first
        letter_text = await letter.text_content()
        await letter.click()
        await expect(page.locator(f"#case-exhibit-{letter_text}")).to_be_visible()


async def test_a_game_without_a_case_says_so(tmp_path: Path) -> None:
    summary_path, history_path = write_summary_and_history(tmp_path)
    async with open_summary(summary_path, history_path) as page:
        await expect(page.locator(".case-file .case-empty")).to_contain_text(
            "nothing to roast yet", timeout=5000
        )


async def test_claudes_take_shows_under_the_closing_line(tmp_path: Path) -> None:
    summary_path, history_path = write_summary_and_history(tmp_path)
    write_last_game_roast(tmp_path, summary_path)
    # A stand-in `claude` that answers with the line it was sent, slots and all, after "Yarr! ".
    command = tmp_path / "claude"
    command.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "line = sys.stdin.read().split('Line:', 1)[1].strip()\n"
        "sys.stdout.write('Yarr! ' + line)\n"
    )
    command.chmod(0o755)
    take = ClaudeTake(ClaudeTakeSettings(enabled=True, style="pirate"), command)
    async with open_summary(summary_path, history_path, take) as page:
        claude_take = page.locator(".case-claude-take")
        await expect(claude_take.locator(".case-closing-line")).to_have_text(
            re.compile(r"^Yarr! gg[ ,]"), timeout=8000
        )
        await expect(claude_take).to_contain_text("not one of your approved lines")
        closing = await page.locator(".case-closing > .case-closing-line").text_content()
        await expect(claude_take.locator(".case-closing-line")).to_have_text(f"Yarr! {closing}")
        await keep_screenshot(page, "post-game-claudes-take")


@pytest.mark.parametrize("other_host", ["localhost", "127.0.0.1"])
async def test_a_page_of_another_site_cannot_ask_for_the_case(
    tmp_path: Path, other_host: str
) -> None:
    # What Chromium itself sends: a script's fetch names its page's Origin, an image and a fetch
    # without CORS do not. "localhost" is another site than 127.0.0.1, another port another origin.
    summary_path, history_path = write_summary_and_history(tmp_path)
    write_last_game_roast(tmp_path, summary_path)
    answered_statuses: list[tuple[str, int]] = []

    @web.middleware
    async def note_status(
        request: web.Request, handler: Callable[[web.Request], Awaitable[web.StreamResponse]]
    ) -> web.StreamResponse:
        response = await handler(request)
        answered_statuses.append((request.path_qs, response.status))
        return response

    async def blank_page(_request: web.Request) -> web.Response:
        return web.Response(text="<!doctype html>", content_type="text/html")

    other_site = web.Application()
    other_site.router.add_get("/", blank_page)
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        application = create_overlay_application(
            engine, summary_path=summary_path, history_path=history_path
        )
        application.middlewares.append(note_status)
        async with (
            serve(application) as overlay_url,
            serve(other_site) as other_url,
            open_page(width=900, height=700) as page,
        ):
            await page.goto(other_url.replace("127.0.0.1", other_host))
            await page.evaluate(
                """async (overlayUrl) => {
                    await fetch(`${overlayUrl}/case?take=1`).catch(() => undefined);
                    await fetch(`${overlayUrl}/case?take=2`, { mode: "no-cors" });
                    await new Promise((resolve) => {
                        const image = new Image();
                        image.onload = image.onerror = resolve;
                        image.src = `${overlayUrl}/closing-line?next=3`;
                    });
                }""",
                overlay_url,
            )
    assert answered_statuses == [
        ("/case?take=1", 403),
        ("/case?take=2", 403),
        ("/closing-line?next=3", 403),
    ]


async def test_a_quick_case_says_so_until_the_full_one_comes(tmp_path: Path) -> None:
    summary_path, history_path = write_summary_and_history(tmp_path)
    quick = quick_game_roast(end_of_game_payload())
    assert quick is not None
    roast_path_beside(summary_path).write_text(quick.model_dump_json())
    async with open_summary(summary_path, history_path) as page:
        case_file = page.locator(".case-file")
        await expect(case_file.locator(".case-quick")).to_contain_text(
            "quick read off the scoreboard", timeout=5000
        )
        await expect(case_file.locator(".case-stamp")).to_have_text("SCOREBOARD ONLY")
        await expect(case_file.locator(".case-board")).to_have_count(0)
        assert await case_file.locator(".case-lines li").count() > 0


async def test_the_closing_line_has_a_copy_button(tmp_path: Path) -> None:
    summary_path, history_path = write_summary_and_history(tmp_path)
    write_last_game_roast(tmp_path, summary_path)
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        application = create_overlay_application(
            engine, summary_path=summary_path, history_path=history_path
        )
        async with (
            serve(application) as overlay_url,
            open_page(width=1280, height=720, permissions=CLIPBOARD_PERMISSIONS) as page,
        ):
            await page.goto(overlay_url + "/summary.html")
            closing = page.locator(".case-closing > .case-closing-line")
            await expect(closing).not_to_be_empty(timeout=5000)
            copy = page.locator(".case-closing .case-copy")
            await copy.click()
            await expect(copy).to_have_text("Copied")
            copied = await page.evaluate("navigator.clipboard.readText()")
            assert copied == await closing.text_content()
