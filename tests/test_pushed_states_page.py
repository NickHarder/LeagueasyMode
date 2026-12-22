"""The overlay page in Chromium, handed states by hand: what no replayed game shows on cue.

Run with `uv run pytest -m browser`. Chromium comes from Playwright's own install
(`uv run playwright install chromium`), or from PLAYWRIGHT_CHROMIUM_EXECUTABLE.
"""

from pathlib import Path

import pytest
from playwright.async_api import expect

from pushed_states import open_pushed_page, push_sign_of_life, push_state, quiet_state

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
