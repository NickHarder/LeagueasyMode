"""Moving and sizing the widgets in Chromium (phase 8.3, L.1): drag in edit mode, kept, and reset.

Run with `uv run pytest -m browser`. Set OVERLAY_SCREENSHOT_DIRECTORY to keep a screenshot.
"""

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from playwright.async_api import Page, async_playwright, expect

from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import GameApiClient
from leagueasymode.overlay_server import create_overlay_application
from leagueasymode.overlay_state import MinimapFit, OverlayLayout, WidgetOffset
from leagueasymode.preferences import load_layout
from local_servers import serve, unused_local_url

pytestmark = pytest.mark.browser

VIEWPORT_WIDTH: Final = 1000
VIEWPORT_HEIGHT: Final = 800


@contextlib.asynccontextmanager
async def open_overlay(layout_path: Path) -> AsyncIterator[tuple[Page, OverlayEngine]]:
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None),
            poll_interval_seconds=1,
            layout=load_layout(layout_path),
        )
        application = create_overlay_application(engine, layout_path=layout_path)
        async with serve(application) as overlay_url, async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
            )
            page = await browser.new_page(
                viewport={"width": VIEWPORT_WIDTH, "height": VIEWPORT_HEIGHT}
            )
            await page.goto(overlay_url + "/")
            try:
                yield page, engine
            finally:
                await browser.close()


async def keep_screenshot(page: Page, name: str) -> None:
    screenshot_directory = os.environ.get("OVERLAY_SCREENSHOT_DIRECTORY")
    if screenshot_directory:
        await page.screenshot(path=str(Path(screenshot_directory) / f"{name}.png"))


async def drag(page: Page, selector: str, right: float, down: float) -> None:
    bounds = await page.locator(selector).bounding_box()
    assert bounds is not None
    start_x = bounds["x"] + bounds["width"] / 2
    start_y = bounds["y"] + bounds["height"] / 2
    await page.mouse.move(start_x, start_y)
    await page.mouse.down()
    await page.mouse.move(start_x + right, start_y + down, steps=5)
    await page.mouse.up()


async def layout_when(engine: OverlayEngine, expected: OverlayLayout) -> OverlayLayout:
    for _ in range(100):
        if engine.layout == expected:
            break
        await asyncio.sleep(0.02)
    return engine.layout


async def test_in_edit_mode_a_widget_is_dragged_and_kept(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    moved = OverlayLayout(offsets={"you_panel": WidgetOffset(x_share=0.25, y_share=0.1)})
    async with open_overlay(layout_path) as (page, engine):
        notice = page.locator(".layout-editor")
        await expect(notice).to_be_hidden()
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await expect(notice).to_be_visible()
        # Every movable widget is outlined and can be grabbed, the empty You panel too; five since
        # the Tab overview (it was four).
        await expect(page.locator("[data-movable]")).to_have_count(5)
        await expect(page.locator("#you-panel")).to_be_visible()
        await drag(page, "#you-panel", VIEWPORT_WIDTH * 0.25, VIEWPORT_HEIGHT * 0.1)
        assert await layout_when(engine, moved) == moved
        await expect(page.locator("#you-panel")).to_have_css("translate", "250px 80px")
        await keep_screenshot(page, "layout-editing")
    assert load_layout(layout_path) == moved
    async with open_overlay(layout_path) as (reopened_page, _reopened_engine):
        # A new page, as after a restart, puts it back where it was dropped.
        await expect(reopened_page.locator("#you-panel")).to_have_css("translate", "250px 80px")


async def test_out_of_edit_mode_nothing_moves(tmp_path: Path) -> None:
    async with open_overlay(tmp_path / "layout.json") as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await page.evaluate("window.leagueasymodeSetEditing(false)")
        await expect(page.locator(".layout-editor")).to_be_hidden()
        await page.evaluate("document.getElementById('callouts').style.minHeight = '40px'")
        await drag(page, "#callouts", 120, 60)
        await asyncio.sleep(0.2)
        assert engine.layout == OverlayLayout()


async def test_reset_puts_every_widget_back(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    layout_path.write_text(
        OverlayLayout(
            offsets={"enemy_strip": WidgetOffset(x_share=-0.3, y_share=0.2)}
        ).model_dump_json()
    )
    async with open_overlay(layout_path) as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await expect(page.locator("#enemy-strip")).to_have_css("translate", "-300px 160px")
        await page.get_by_role("button", name="Reset layout").click()
        assert await layout_when(engine, OverlayLayout()) == OverlayLayout()
        await expect(page.locator("#enemy-strip")).to_have_css("translate", "none")


async def drag_corner(page: Page, widget_selector: str, right: float, down: float) -> None:
    # The handle is the widget's bottom right corner, drawn in edit mode.
    bounds = await page.locator(widget_selector).bounding_box()
    assert bounds is not None
    start_x = bounds["x"] + bounds["width"] - 4
    start_y = bounds["y"] + bounds["height"] - 4
    await page.mouse.move(start_x, start_y)
    await page.mouse.down()
    await page.mouse.move(start_x + right, start_y + down, steps=5)
    await page.mouse.up()


async def test_in_edit_mode_a_widgets_handle_resizes_it_and_the_size_is_kept(
    tmp_path: Path,
) -> None:
    layout_path = tmp_path / "layout.json"
    resized = OverlayLayout(scales={"you_panel": 1.2})
    async with open_overlay(layout_path) as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        # 50 pixels out from the corner, right and down together, is a fifth bigger; the widget
        # stays where it was, and its name says its size.
        await drag_corner(page, "#you-panel", 25, 25)
        assert await layout_when(engine, resized) == resized
        await expect(page.locator("#you-panel")).to_have_css("scale", "1.2")
        await expect(page.locator("#you-panel")).to_have_css("translate", "none")
        await expect(page.locator("#you-panel")).to_have_attribute(
            "data-movable", "You panel · 120%"
        )
        await keep_screenshot(page, "layout-resized")
    assert load_layout(layout_path) == resized
    async with open_overlay(layout_path) as (reopened_page, _reopened_engine):
        await expect(reopened_page.locator("#you-panel")).to_have_css("scale", "1.2")


async def test_a_widget_is_never_sized_past_its_limits(tmp_path: Path) -> None:
    async with open_overlay(tmp_path / "layout.json") as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await drag_corner(page, "#you-panel", 300, 300)
        largest = OverlayLayout(scales={"you_panel": 1.6})
        assert await layout_when(engine, largest) == largest
        await drag_corner(page, "#you-panel", -250, 0)
        smallest = OverlayLayout(scales={"you_panel": 0.6})
        assert await layout_when(engine, smallest) == smallest


async def test_in_edit_mode_scrolling_over_a_widget_resizes_it(tmp_path: Path) -> None:
    async with open_overlay(tmp_path / "layout.json") as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        bounds = await page.locator("#enemy-strip").bounding_box()
        assert bounds is not None
        await page.mouse.move(bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2)
        # Each step of the wheel down is 5 points smaller.
        await page.mouse.wheel(0, 100)
        await page.mouse.wheel(0, 100)
        smaller = OverlayLayout(scales={"enemy_strip": 0.9})
        assert await layout_when(engine, smaller) == smaller
        await expect(page.locator("#enemy-strip")).to_have_css("scale", "0.9")


async def test_a_wheel_resize_made_while_states_stream_is_kept(tmp_path: Path) -> None:
    # During a game a state arrives twice a second, each with the layout the engine has; one that
    # comes before the wheel's size is saved must not put the old size back (the review of
    # 2026-12-22, W2: one wheel step was lost in 7 tries of 10).
    async with open_overlay(tmp_path / "layout.json") as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        bounds = await page.locator("#enemy-strip").bounding_box()
        assert bounds is not None
        await page.mouse.move(bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2)
        await page.mouse.wheel(0, 100)
        for _ in range(8):
            engine.set_layout(engine.layout)
            await asyncio.sleep(0.05)
        smaller = OverlayLayout(scales={"enemy_strip": 0.95})
        assert await layout_when(engine, smaller) == smaller
        await expect(page.locator("#enemy-strip")).to_have_css("scale", "0.95")


async def test_out_of_edit_mode_scrolling_sizes_nothing(tmp_path: Path) -> None:
    async with open_overlay(tmp_path / "layout.json") as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await page.evaluate("window.leagueasymodeSetEditing(false)")
        await page.evaluate("document.getElementById('enemy-strip').hidden = false")
        bounds = await page.locator("#enemy-strip").bounding_box()
        assert bounds is not None
        await page.mouse.move(bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2)
        await page.mouse.wheel(0, -100)
        await asyncio.sleep(0.6)
        assert engine.layout == OverlayLayout()


async def test_reset_puts_every_widget_back_to_its_usual_size(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    layout_path.write_text(OverlayLayout(scales={"callouts": 1.4}).model_dump_json())
    async with open_overlay(layout_path) as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await expect(page.locator("#callouts")).to_have_css("scale", "1.4")
        await page.get_by_role("button", name="Reset layout").click()
        assert await layout_when(engine, OverlayLayout()) == OverlayLayout()
        await expect(page.locator("#callouts")).to_have_css("scale", "none")


async def test_the_minimap_layers_fit_sizes_and_nudges_it(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    layout_path.write_text(
        OverlayLayout(
            minimap_fit=MinimapFit(scale=1.1, x_share=-0.02, y_share=0.015)
        ).model_dump_json()
    )
    async with open_overlay(layout_path) as (page, _engine):
        minimap = page.locator("#minimap")
        # Two hundredths of 1000 pixels left, fifteen thousandths of 800 down.
        await expect(minimap).to_have_css("translate", "-20px 12px")
        assert (
            await minimap.evaluate(
                "element => getComputedStyle(element).getPropertyValue('--minimap-fit').trim()"
            )
            == "1.1"
        )


async def test_reset_layout_keeps_the_minimap_layers_fit(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    fitted = OverlayLayout(minimap_fit=MinimapFit(scale=1.1, x_share=0.0, y_share=0.0))
    layout_path.write_text(
        OverlayLayout(scales={"callouts": 1.4}, minimap_fit=fitted.minimap_fit).model_dump_json()
    )
    async with open_overlay(layout_path) as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await expect(page.locator("#callouts")).to_have_css("scale", "1.4")
        await page.get_by_role("button", name="Reset layout").click()
        # The fit lines the layer up with League's minimap; it is not a widget's place.
        assert await layout_when(engine, fitted) == fitted


async def test_the_widgets_backgrounds_fade_with_the_opacity(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    layout_path.write_text(OverlayLayout(opacity=0.5).model_dump_json())
    async with open_overlay(layout_path) as (page, _engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        # Edit mode draws the empty enemy strip on its background: 0.72 at full, half of it now.
        await expect(page.locator("#enemy-strip")).to_have_css(
            "background-color", "rgba(10, 12, 18, 0.36)"
        )


async def test_in_edit_mode_a_widget_is_hidden_and_shown_again(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    async with open_overlay(layout_path) as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await page.get_by_role("button", name="Hide You panel").click()
        hidden = OverlayLayout(hidden=["you_panel"])
        assert await layout_when(engine, hidden) == hidden
        # While editing it stays in sight, faded, so that it can be shown again.
        await expect(page.locator("#you-panel")).to_be_visible()
        await page.evaluate("window.leagueasymodeSetEditing(false)")
        await page.evaluate("document.getElementById('you-panel').hidden = false")
        await expect(page.locator("#you-panel")).to_be_hidden()
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await page.get_by_role("button", name="Show You panel").click()
        assert await layout_when(engine, OverlayLayout()) == OverlayLayout()
    assert load_layout(layout_path) == OverlayLayout()


async def test_in_edit_mode_leagues_hud_is_shaded_and_named(tmp_path: Path) -> None:
    # Layout slice L.3: what a widget dropped there would cover.
    async with open_overlay(tmp_path / "layout.json") as (page, _engine):
        regions = page.locator(".hud-region")
        await expect(regions).to_have_count(0)
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await expect(regions).to_have_text(
            ["Score", "Kill feed", "Champion bar", "Chat", "Ally portraits", "Minimap"]
        )
        await expect(regions.first).to_be_visible()
        await keep_screenshot(page, "layout-hud-regions")
        await page.evaluate("window.leagueasymodeSetEditing(false)")
        await expect(regions.first).to_be_hidden()


async def test_a_widget_dropped_on_leagues_hud_is_moved_off_it(tmp_path: Path) -> None:
    # The owner, 2026-10-29: "move them off automatically". The You panel dropped on the champion
    # bar (bottom middle, from 83% of the height down) goes just above it.
    async with open_overlay(tmp_path / "layout.json") as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await drag(page, "#you-panel", 400, 640)
        for _ in range(100):
            if "you_panel" in engine.layout.offsets:
                break
            await asyncio.sleep(0.02)
        box = await page.locator("#you-panel").bounding_box()
        assert box is not None
        champion_bar_top = 0.83 * VIEWPORT_HEIGHT
        assert box["y"] + box["height"] <= champion_bar_top
        assert box["y"] + box["height"] >= champion_bar_top - 10
        # Kept where it was moved to, not where it was dropped.
        moved = engine.layout.offsets["you_panel"]
        assert 64 + moved.y_share * VIEWPORT_HEIGHT + box["height"] <= champion_bar_top + 1


async def test_a_widget_dragged_past_the_window_stays_inside_it(tmp_path: Path) -> None:
    async with open_overlay(tmp_path / "layout.json") as (page, _engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await drag(page, "#you-panel", -300, 0)
        await asyncio.sleep(0.2)
        box = await page.locator("#you-panel").bounding_box()
        assert box is not None
        assert box["x"] >= 0


async def box_in_window(page: Page, selector: str) -> dict[str, float]:
    """A widget's box once it is wholly inside the window, or as it last was if it never is."""
    box: dict[str, float] = {}
    viewport = page.viewport_size
    assert viewport is not None
    for _ in range(40):
        found = await page.locator(selector).bounding_box()
        assert found is not None
        box = {
            "x": found["x"],
            "y": found["y"],
            "width": found["width"],
            "height": found["height"],
        }
        if (
            box["x"] >= 0
            and box["y"] >= 0
            and box["x"] + box["width"] <= viewport["width"]
            and box["y"] + box["height"] <= viewport["height"]
        ):
            break
        await asyncio.sleep(0.05)
    return box


async def test_a_kept_place_past_the_windows_edge_is_shown_inside_it(tmp_path: Path) -> None:
    # The review of 2026-12-22, W8: a place is kept as shares of the window, a widget's size in
    # points, so a place kept on a large window can be past the edge of a small one.
    layout_path = tmp_path / "layout.json"
    past_the_edge = OverlayLayout(
        offsets={
            "you_panel": WidgetOffset(x_share=0.5, y_share=0.95),
            "enemy_strip": WidgetOffset(x_share=-0.99, y_share=-0.4),
        }
    )
    layout_path.write_text(past_the_edge.model_dump_json())
    async with open_overlay(layout_path) as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        you_panel = await box_in_window(page, "#you-panel")
        assert you_panel["y"] + you_panel["height"] <= VIEWPORT_HEIGHT
        assert you_panel["y"] + you_panel["height"] >= VIEWPORT_HEIGHT - 1
        enemy_strip = await box_in_window(page, "#enemy-strip")
        assert enemy_strip["x"] >= 0 and enemy_strip["y"] >= 0
        assert enemy_strip["x"] <= 1 and enemy_strip["y"] <= 1
        # Shown inside; what is kept is what the player chose, for a larger window.
        assert engine.layout == past_the_edge


async def test_a_widget_stays_in_the_window_when_the_window_shrinks(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    layout_path.write_text(
        OverlayLayout(
            offsets={"you_panel": WidgetOffset(x_share=0.0, y_share=0.85)}
        ).model_dump_json()
    )
    async with open_overlay(layout_path) as (page, _engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await expect(page.locator("#you-panel")).to_have_css("translate", "0px 680px")
        await page.set_viewport_size({"width": VIEWPORT_WIDTH, "height": 500})
        shrunk = await box_in_window(page, "#you-panel")
        assert shrunk["y"] + shrunk["height"] <= 500
        # Back at its kept place when the window is large again.
        await page.set_viewport_size({"width": VIEWPORT_WIDTH, "height": VIEWPORT_HEIGHT})
        await expect(page.locator("#you-panel")).to_have_css("translate", "0px 680px")


async def test_a_widget_shown_inside_the_window_is_dragged_from_where_it_shows(
    tmp_path: Path,
) -> None:
    layout_path = tmp_path / "layout.json"
    layout_path.write_text(
        OverlayLayout(
            offsets={"you_panel": WidgetOffset(x_share=0.0, y_share=0.95)}
        ).model_dump_json()
    )
    async with open_overlay(layout_path) as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        before = await box_in_window(page, "#you-panel")
        await drag(page, "#you-panel", 300, -200)
        for _ in range(100):
            if engine.layout.offsets["you_panel"].x_share > 0:
                break
            await asyncio.sleep(0.02)
        after = await page.locator("#you-panel").bounding_box()
        assert after is not None
        assert abs(after["x"] - (before["x"] + 300)) <= 1
        assert abs(after["y"] - (before["y"] - 200)) <= 1


async def test_the_usual_places_cover_none_of_leagues_hud(tmp_path: Path) -> None:
    # The plan: "The usual places stay clear of League's HUD". The enemy strip sat on the kill
    # feed until it was moved below it.
    async with open_overlay(tmp_path / "layout.json") as (page, _engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await expect(page.locator(".hud-region").first).to_be_visible()
        overlaps = await page.evaluate(
            """() => {
                const regions = [...document.querySelectorAll('.hud-region')]
                    .map((region) => [region.textContent, region.getBoundingClientRect()]);
                const found = [];
                for (const id of ['you-panel', 'enemy-strip']) {
                    const box = document.getElementById(id).getBoundingClientRect();
                    for (const [name, region] of regions) {
                        if (box.left < region.right && box.right > region.left
                            && box.top < region.bottom && box.bottom > region.top) {
                            found.push(`${id} on ${name}`);
                        }
                    }
                }
                return found;
            }"""
        )
        assert overlaps == []
