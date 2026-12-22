"""The overlay page in Chromium, handed states by hand: what no replayed game shows on cue.

Run with `uv run pytest -m browser`. Chromium comes from Playwright's own install
(`uv run playwright install chromium`), or from PLAYWRIGHT_CHROMIUM_EXECUTABLE.
"""

from pathlib import Path

import pytest
from playwright.async_api import expect

from pushed_states import (
    hold_details,
    open_pushed_page,
    push_sign_of_life,
    push_state,
    quiet_state,
    widget_boxes,
    worst_case_state,
)

pytestmark = pytest.mark.browser


async def test_with_no_word_from_the_engine_the_page_shows_it_and_recovers(tmp_path: Path) -> None:
    # The review of 2026-12-22, W3: with the engine gone the timers stood still for good, and
    # nothing on the page said so.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, quiet_state(600.0))
        widget = page.locator("#dragon-widget")
        await expect(widget).to_be_visible()
        body = page.locator("body")
        # A game whose clock stands still brings no new state; the engine's signs of life, every
        # two seconds, keep the page as it is.
        for _ in range(3):
            await page.wait_for_timeout(2000)
            await push_sign_of_life(page)
        await expect(body).not_to_have_attribute("data-engine", "away")
        await expect(page.locator("#objective-strip")).to_have_css("opacity", "1")
        # Five seconds with no word at all: the widgets dim.
        await expect(body).to_have_attribute("data-engine", "away", timeout=8000)
        await expect(page.locator("#objective-strip")).to_have_css("opacity", "0.4")
        await expect(page.locator("#enemy-strip")).to_have_css("opacity", "0.4")
        # The engine is back: its next state shows as before.
        await push_state(page, quiet_state(601.0))
        await expect(body).not_to_have_attribute("data-engine", "away")
        await expect(page.locator("#objective-strip")).to_have_css("opacity", "1")


@pytest.mark.parametrize("is_held", [False, True])
async def test_the_objective_strip_stays_in_a_1280_window_in_the_busiest_late_game(
    tmp_path: Path, is_held: bool
) -> None:
    # The review of 2026-12-22, W1: Baron up and contested during a numbers window, with two
    # inhibitors down and turrets lost on both sides, ran the strip 150 points past each edge.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await hold_details(page, is_held=is_held)
        await push_state(page, worst_case_state())
        pills = page.locator("#objective-pills .pill")
        await expect(pills.first).to_be_visible()
        left, _top, right, _bottom = (await widget_boxes(page))["objective-strip"]
        assert left >= 0
        assert right <= 1280
        # What asks for an action now stays: the numbers window, Baron up and its contest.
        kinds = await pills.evaluate_all("pills => pills.map((pill) => pill.dataset.kind)")
        assert kinds[:2] == ["numbers", "objective"]
        assert "contest" in kinds
        await expect(page.locator("#dragon-widget")).to_be_visible()
