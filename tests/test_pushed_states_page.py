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


@pytest.mark.parametrize(("width", "height"), [(1280, 720), (1920, 1080)])
async def test_the_enemy_strip_with_every_option_on_stays_above_the_minimap_and_in_the_window(
    tmp_path: Path, width: int, height: int
) -> None:
    # The review of 2026-12-22, W4: held, with detailed rows, experimental estimates and click to
    # mark on, the strip ran from 224 to 924 in a 720-point window, under the minimap layer and
    # past the bottom edge, the last two enemies out of sight.
    async with open_pushed_page(tmp_path, width, height) as (page, _engine):
        await hold_details(page, is_held=True)
        await push_state(page, worst_case_state())
        rows = page.locator("#enemy-strip .enemy-row")
        await expect(rows).to_have_count(5)
        boxes = await widget_boxes(page)
        _left, _top, _right, strip_bottom = boxes["enemy-strip"]
        _minimap_left, minimap_top, _minimap_right, _minimap_bottom = boxes["minimap"]
        assert strip_bottom <= minimap_top
        # Every enemy is still there, with their marked spells and the buttons to mark them; the
        # lines left out are the ones that change no decision now.
        for row_index in range(5):
            row_box = await rows.nth(row_index).bounding_box()
            assert row_box is not None
            assert row_box["y"] + row_box["height"] <= strip_bottom
        await expect(page.locator("#enemy-strip .enemy-cooldowns")).to_have_count(5)
        await expect(page.locator("#enemy-strip .mark-buttons")).to_have_count(3)


async def test_with_room_for_it_the_enemy_strip_leaves_no_line_out(tmp_path: Path) -> None:
    # Every line of every row is 1100 points high: more than any screen has between League's kill
    # feed and its minimap, so the window here is taller than a screen.
    async with open_pushed_page(tmp_path, 2560, 2400) as (page, _engine):
        await hold_details(page, is_held=True)
        await push_state(page, worst_case_state())
        strip = page.locator("#enemy-strip")
        await expect(strip.locator(".enemy-row")).to_have_count(5)
        for line_class, count in (
            ("item-lead", 4),
            ("camp-timers", 2),
            ("enemy-intel", 5),
            ("enemy-stats", 5),
            ("enemy-power-level", 5),
            ("enemy-jungle-path", 1),
            ("enemy-location", 5),
            ("enemy-seen", 3),
            ("enemy-back", 5),
            ("enemy-next-item", 5),
            ("enemy-unspent", 5),
        ):
            await expect(strip.locator(f".{line_class}")).to_have_count(count)


# How a camp's timer on the minimap layer is drawn: its letters' height in the page's points (the
# drawing's units scaled to the layer's size), and the outline around them.
CAMP_TIMER_LOOK = """() => {
    const timer = document.querySelector('#minimap .minimap-camp');
    const drawing = document.querySelector('#minimap svg');
    const style = getComputedStyle(timer);
    const pointsPerUnit = drawing.getBoundingClientRect().width / drawing.viewBox.baseVal.width;
    return {
        fontPoints: parseFloat(style.fontSize) * pointsPerUnit,
        outline: style.stroke,
        outlinePoints: parseFloat(style.strokeWidth) * pointsPerUnit,
        paintOrder: style.paintOrder,
    };
}"""


@pytest.mark.parametrize(
    ("width", "height", "font_points"), [(1280, 720, 10.0), (1920, 1080, 10.0), (2560, 1440, 12.8)]
)
async def test_a_camps_timer_on_the_minimap_is_large_enough_to_read_and_outlined(
    tmp_path: Path, width: int, height: int, font_points: float
) -> None:
    # The review of 2026-12-22, W5: 6.4 points high in a 720-point window and 9.6 in a 1080-point
    # one, yellow on whatever the map shows under it.
    async with open_pushed_page(tmp_path, width, height) as (page, _engine):
        await push_state(page, worst_case_state())
        await expect(page.locator("#minimap .minimap-camp")).to_have_count(6)
        look = await page.evaluate(CAMP_TIMER_LOOK)
        assert look["fontPoints"] == pytest.approx(font_points, abs=0.05)
        assert look["outline"] == "rgb(0, 0, 0)"
        assert look["outlinePoints"] >= 1.5
        # The outline is drawn under the letters, so it does not thin them.
        assert look["paintOrder"].startswith("stroke")
