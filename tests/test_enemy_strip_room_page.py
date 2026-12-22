"""Where the enemy strip stands in Chromium, and which lines it leaves out for want of room.

Run with `uv run pytest -m browser`, as the other tests of the overlay page.
"""

import asyncio
from pathlib import Path
from typing import Final

import pytest
from playwright.async_api import Page, expect

from leagueasymode.engine import OverlayEngine
from leagueasymode.overlay_state import OverlayLayout, OverlayState, WidgetOffset
from pushed_states import (
    everyday_state,
    hold_details,
    open_pushed_page,
    push_state,
    widget_boxes,
    worst_case_state,
)

pytestmark = pytest.mark.browser

# The owner's League window, as their problem reports give it.
OWNERS_WIDTH: Final = 1280
OWNERS_HEIGHT: Final = 692
# League's kill feed ends at 30% of the window's height, its minimap starts at 78% (layout slice
# L.3); the strip belongs between the two.
KILL_FEED_BOTTOM_SHARE: Final = 0.3
MINIMAP_TOP_SHARE: Final = 0.78
# How many of each kind of line the enemy strip shows now.
LINE_COUNTS: Final = """() => {
    const counts = {};
    const lines = document.querySelectorAll('#enemy-strip :is(.item-lead, .camp-timers, '
        + '.enemy-row > :not(.enemy-role, .enemy-name, .enemy-level, .enemy-gold))');
    for (const line of lines) {
        const kind = line.className.split(' ').at(-1);
        counts[kind] = (counts[kind] ?? 0) + 1;
    }
    return counts;
}"""
# Every line of an everyday state, held.
EVERYDAY_LINES: Final = {
    "fight-chance": 1,
    "items": 1,
    "gold-lead": 1,
    "camp-timers": 1,
    "enemy-seen": 5,
    "enemy-back": 1,
}


async def strip_box(page: Page) -> list[float]:
    return (await widget_boxes(page))["enemy-strip"]


async def drag_the_strip(
    page: Page, engine: OverlayEngine, down: float, state: OverlayState
) -> WidgetOffset:
    """Drag the enemy strip in edit mode, states coming in as in a game; return its kept place."""
    await page.evaluate("window.leagueasymodeSetEditing(true)")
    await push_state(page, state)
    left, top, right, _bottom = await strip_box(page)
    start_x, start_y = (left + right) / 2, top + 30
    await page.mouse.move(start_x, start_y)
    await page.mouse.down()
    for step in range(1, 11):
        await page.mouse.move(start_x, start_y + down * step / 10)
        await push_state(page, state)
    await page.mouse.up()
    for _ in range(100):
        if "enemy_strip" in engine.layout.offsets:
            break
        await asyncio.sleep(0.02)
    await page.evaluate("window.leagueasymodeSetEditing(false)")
    return engine.layout.offsets["enemy_strip"]


def moved_strip(y_share: float) -> OverlayLayout:
    return OverlayLayout(offsets={"enemy_strip": WidgetOffset(x_share=0.0, y_share=y_share)})


@pytest.mark.parametrize(("width", "height"), [(OWNERS_WIDTH, OWNERS_HEIGHT), (1512, 982)])
async def test_a_strip_dropped_on_the_minimap_still_shows_its_details_when_held(
    tmp_path: Path, width: int, height: int
) -> None:
    # The strip lost its lines as it was dragged down to the minimap, was kept where the shrunken
    # box fitted, and then showed no detail for as long as it stayed there.
    async with open_pushed_page(tmp_path, width, height) as (page, engine):
        await drag_the_strip(page, engine, 0.4 * height, everyday_state())
        await hold_details(page, is_held=True)
        await push_state(page, everyday_state(901.0, layout=engine.layout))
        assert await page.evaluate(LINE_COUNTS) == EVERYDAY_LINES
        # Drawn once more, so that it stands where it stays.
        await page.wait_for_timeout(300)
        _left, top, _right, bottom = await strip_box(page)
        assert top >= KILL_FEED_BOTTOM_SHARE * height
        assert bottom <= MINIMAP_TOP_SHARE * height


async def test_a_strip_kept_low_moves_up_for_its_details_and_back_at_a_glance(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, OWNERS_WIDTH, OWNERS_HEIGHT) as (page, _engine):
        kept_top = (0.3 + KILL_FEED_BOTTOM_SHARE) * OWNERS_HEIGHT + 8
        await push_state(page, everyday_state(layout=moved_strip(0.3)))
        await expect(page.locator("#enemy-strip .enemy-row")).to_have_count(5)
        glance = await strip_box(page)
        assert glance[1] == pytest.approx(kept_top, abs=1)
        await hold_details(page, is_held=True)
        assert await page.evaluate(LINE_COUNTS) == EVERYDAY_LINES
        held = await strip_box(page)
        assert held[1] >= KILL_FEED_BOTTOM_SHARE * OWNERS_HEIGHT
        assert held[3] <= MINIMAP_TOP_SHARE * OWNERS_HEIGHT
        await hold_details(page, is_held=False)
        assert await strip_box(page) == glance


async def test_the_strip_stands_still_when_the_first_camp_timer_comes_or_the_last_goes(
    tmp_path: Path,
) -> None:
    # The minimap layer shows only while it has something to draw. League's minimap is there all
    # game, so the room above it is the same with and without a camp's timer on it.
    async with open_pushed_page(tmp_path, OWNERS_WIDTH, OWNERS_HEIGHT) as (page, _engine):
        await hold_details(page, is_held=True)
        with_camps = everyday_state(layout=moved_strip(0.3))
        await push_state(page, with_camps.model_copy(update={"camp_timers": []}))
        await expect(page.locator("#minimap")).to_be_hidden()
        without_camps_box = await strip_box(page)
        await push_state(page, with_camps)
        await expect(page.locator("#minimap")).to_be_visible()
        with_camps_box = await strip_box(page)
        assert with_camps_box[3] == pytest.approx(without_camps_box[3], abs=1)
        assert await page.evaluate(LINE_COUNTS) == EVERYDAY_LINES


async def test_the_fullest_strip_is_kept_clear_of_the_kill_feed_after_a_drag(
    tmp_path: Path,
) -> None:
    # Every line of every row is taller than the window: dragged at that height, the strip would
    # be kept up on the kill feed, where it would stand at a glance too.
    async with open_pushed_page(tmp_path, OWNERS_WIDTH, OWNERS_HEIGHT) as (page, engine):
        kept = await drag_the_strip(page, engine, 60, worst_case_state())
        assert kept.x_share == 0
        for is_held in (False, True):
            await hold_details(page, is_held=is_held)
            await push_state(page, worst_case_state().model_copy(update={"layout": engine.layout}))
            _left, top, _right, bottom = await strip_box(page)
            assert top >= KILL_FEED_BOTTOM_SHARE * OWNERS_HEIGHT
            assert bottom <= MINIMAP_TOP_SHARE * OWNERS_HEIGHT


@pytest.mark.parametrize("y_share", [-0.2, 0.0, 0.3, 0.6])
@pytest.mark.parametrize("scale", [1.0, 1.6])
async def test_wherever_the_strip_is_kept_it_shows_inside_the_window_with_every_enemy(
    tmp_path: Path, y_share: float, scale: float
) -> None:
    layout = OverlayLayout(
        offsets={"enemy_strip": WidgetOffset(x_share=0.0, y_share=y_share)},
        scales={"enemy_strip": scale},
    )
    async with open_pushed_page(tmp_path, OWNERS_WIDTH, OWNERS_HEIGHT) as (page, _engine):
        await hold_details(page, is_held=True)
        await push_state(page, worst_case_state().model_copy(update={"layout": layout}))
        await expect(page.locator("#enemy-strip .enemy-row")).to_have_count(5)
        left, top, right, bottom = await strip_box(page)
        assert left >= 0 and top >= 0
        # A widget is shifted by whole pixels: up to half a one can be left over.
        assert right <= OWNERS_WIDTH + 0.5 and bottom <= OWNERS_HEIGHT + 0.5


async def test_a_wide_strip_brought_in_from_the_left_edge_stays_above_the_minimap(
    tmp_path: Path,
) -> None:
    # Kept to the left at 130%, the fullest strip is nearly as wide as League's smallest window:
    # brought in from the left edge, it reaches over the minimap, which its kept place does not.
    layout = OverlayLayout(
        offsets={"enemy_strip": WidgetOffset(x_share=-0.3, y_share=0.0)},
        scales={"enemy_strip": 1.3},
    )
    state = worst_case_state().model_copy(update={"layout": layout, "cooldowns": []})
    async with open_pushed_page(tmp_path, 1024, 640) as (page, _engine):
        await hold_details(page, is_held=True)
        await push_state(page, state)
        await expect(page.locator("#enemy-strip .enemy-row")).to_have_count(5)
        boxes = await widget_boxes(page)
        assert boxes["enemy-strip"][0] >= -0.5
        assert (
            boxes["enemy-strip"][2] <= boxes["minimap"][0]
            or boxes["enemy-strip"][3] <= boxes["minimap"][1]
        )


async def test_off_the_rift_a_strip_kept_low_keeps_its_details_too(tmp_path: Path) -> None:
    # Moved in ARAM, where the minimap layer never shows: the window's bottom edge is its limit.
    async with open_pushed_page(tmp_path, OWNERS_WIDTH, OWNERS_HEIGHT) as (page, _engine):
        await hold_details(page, is_held=True)
        in_aram = everyday_state(layout=moved_strip(0.6)).model_copy(
            update={"is_summoners_rift": False, "dragon": None, "camp_timers": []}
        )
        await push_state(page, in_aram)
        lines = {kind: count for kind, count in EVERYDAY_LINES.items() if kind != "camp-timers"}
        assert await page.evaluate(LINE_COUNTS) == lines
        assert (await strip_box(page))[3] <= OWNERS_HEIGHT + 0.5
