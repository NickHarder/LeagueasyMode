"""The settings page in Chromium (phase 7.1, L.2): what the overlay shows, and where.

Run with `uv run pytest -m browser`. Set OVERLAY_SCREENSHOT_DIRECTORY to keep a screenshot.
"""

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator
from pathlib import Path

import aiohttp
import pytest
from playwright.async_api import Page, expect

from browser_pages import open_page
from leagueasymode.engine import OverlayEngine
from leagueasymode.friends import FriendsList, load_friends, save_friends
from leagueasymode.game_api import GameApiClient
from leagueasymode.overlay_server import create_overlay_application
from leagueasymode.overlay_state import MinimapFit, OverlayLayout, OverlayPreferences, WidgetOffset
from leagueasymode.preferences import load_preferences, save_preferences
from leagueasymode.roast.claude_take import ClaudeTakeSettings, load_claude_take_settings
from local_servers import serve, unused_local_url

pytestmark = pytest.mark.browser


@contextlib.asynccontextmanager
async def open_settings(
    preferences_path: Path,
    friends_path: Path | None = None,
    claude_take_path: Path | None = None,
    layout: OverlayLayout | None = None,
) -> AsyncIterator[tuple[Page, OverlayEngine]]:
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None),
            poll_interval_seconds=1,
            preferences=load_preferences(preferences_path),
            friends=load_friends(friends_path) if friends_path is not None else None,
            layout=layout,
        )
        application = create_overlay_application(
            engine,
            preferences_path=preferences_path,
            friends_path=friends_path,
            claude_take_path=claude_take_path,
        )
        async with serve(application) as overlay_url, open_page(width=800, height=900) as page:
            await page.goto(overlay_url + "/settings.html")
            yield page, engine


async def test_each_switch_starts_as_its_default_and_a_change_is_kept(tmp_path: Path) -> None:
    preferences_path = tmp_path / "preferences.json"
    async with open_settings(preferences_path) as (page, engine):
        # 11 switches since 2027-01-02, and five more once "Show experimental estimates" is on, for
        # until then each of those changes nothing. Before it 17 showed: "Suggestions" went with
        # the callouts that named an action.
        switches = page.locator(".settings-row:visible input")
        await expect(switches).to_have_count(11, timeout=5000)
        for label in (
            "You panel",
            "Enemy estimates",
            "Callouts",
            "Moments about friends",
            "Team calls",
            "Details only while Tab or \u2325 is held",
        ):
            await expect(page.get_by_label(label, exact=True)).to_be_checked()
        # Speaking the callouts, clicking to mark and what the owner has yet to ask for wait to be
        # turned on.
        for label in (
            "Speak callouts",
            "Click to mark spells",
            "Detailed enemy rows",
            "Count the ultimates learned",
            "Show experimental estimates",
        ):
            await expect(page.get_by_label(label, exact=True)).not_to_be_checked()
        await page.get_by_label("Callouts", exact=True).uncheck()
        await expect(page.locator(".settings-status")).to_have_text("Saved")
        assert not engine.preferences.show_callouts
        await page.get_by_label("Speak callouts").check()
        await expect(page.locator(".settings-status")).to_have_text("Saved")
        assert engine.preferences.speak_callouts
        await page.get_by_label("Click to mark spells").check()
        await expect(page.locator(".settings-status")).to_have_text("Saved")
        assert engine.preferences.click_to_mark
        screenshot_directory = os.environ.get("OVERLAY_SCREENSHOT_DIRECTORY")
        if screenshot_directory:
            await page.screenshot(path=str(Path(screenshot_directory) / "settings.png"))
    assert load_preferences(preferences_path) == OverlayPreferences(
        show_callouts=False, speak_callouts=True, click_to_mark=True
    )


async def test_each_experimental_estimate_has_a_switch_once_they_are_on(tmp_path: Path) -> None:
    preferences_path = tmp_path / "preferences.json"
    save_preferences(preferences_path, OverlayPreferences(show_contests=False))
    async with open_settings(preferences_path) as (page, engine):
        experimental = page.get_by_label("Show experimental estimates")
        contests = page.get_by_label("Objective contests")
        await expect(experimental).not_to_be_checked(timeout=5000)
        await expect(contests).to_be_hidden()
        await experimental.check()
        for label in ("Win chance", "Fight chance", "Minimap layer"):
            await expect(page.get_by_label(label, exact=True)).to_be_checked()
        await expect(contests).to_be_visible()
        await expect(contests).not_to_be_checked()
        await expect(page.get_by_label("Minimap: jungler and roamers only")).not_to_be_checked()
        await page.get_by_label("Win chance").uncheck()
        await expect(page.locator(".settings-status")).to_have_text("Saved")
        # Hidden again, each keeps what it was set to.
        await experimental.uncheck()
        await expect(contests).to_be_hidden()
        await expect(page.locator(".settings-status")).to_have_text("Saved")
        assert engine.preferences == OverlayPreferences(show_contests=False, show_win_chance=False)


async def test_the_page_shows_what_was_kept(tmp_path: Path) -> None:
    preferences_path = tmp_path / "preferences.json"
    preferences_path.write_text(OverlayPreferences(show_you_panel=False).model_dump_json())
    async with open_settings(preferences_path) as (page, _engine):
        await expect(page.get_by_label("You panel", exact=True)).not_to_be_checked(timeout=5000)
        await expect(page.get_by_label("Callouts", exact=True)).to_be_checked()


async def test_the_friends_list_is_saved_and_a_wrong_line_is_explained(tmp_path: Path) -> None:
    friends_path = tmp_path / "friends.json"
    save_friends(friends_path, FriendsList(riot_ids=("Zed Main#NA1",)))
    async with open_settings(tmp_path / "preferences.json", friends_path) as (page, engine):
        box = page.get_by_role("textbox", name="Friends")
        await expect(box).to_have_value("Zed Main#NA1", timeout=5000)
        await box.fill("Zed Main#NA1\n\n  Lux Enjoyer#EUW  \nnot a riot id")
        await page.get_by_role("button", name="Save friends").click()
        status = page.locator(".settings-friends-status")
        await expect(status).to_contain_text("Not saved: not a Riot ID")
        await expect(status).to_contain_text("'not a riot id'")
        assert engine.friends == FriendsList(riot_ids=("Zed Main#NA1",))
        await box.fill("Zed Main#NA1\n\n  Lux Enjoyer#EUW  ")
        await page.get_by_role("button", name="Save friends").click()
        await expect(status).to_have_text("Saved: 2 friends")
        await expect(box).to_have_value("Zed Main#NA1\nLux Enjoyer#EUW")
    assert load_friends(friends_path) == FriendsList(riot_ids=("Zed Main#NA1", "Lux Enjoyer#EUW"))


async def test_claudes_take_is_turned_on_with_a_style(tmp_path: Path) -> None:
    claude_take_path = tmp_path / "claude-take.json"
    async with open_settings(tmp_path / "preferences.json", claude_take_path=claude_take_path) as (
        page,
        engine,
    ):
        section = page.locator(".settings-claude")
        status = section.locator(".settings-claude-status")
        # The engine here has no claude command, and says so.
        await expect(status).to_contain_text("was not found", timeout=5000)
        await section.get_by_label("Reword with Claude").check()
        await section.get_by_label("Style").fill("pirate")
        await section.get_by_role("button", name="Save Claude's take").click()
        await expect(status).to_contain_text("Saved.")
        assert engine.claude_take.settings == ClaudeTakeSettings(enabled=True, style="pirate")
    assert load_claude_take_settings(claude_take_path) == ClaudeTakeSettings(
        enabled=True, style="pirate"
    )


async def layout_when(engine: OverlayEngine, expected: OverlayLayout) -> OverlayLayout:
    for _ in range(100):
        if engine.layout == expected:
            break
        await asyncio.sleep(0.02)
    return engine.layout


async def test_the_layout_sliders_place_and_size_each_widget_as_they_move(tmp_path: Path) -> None:
    moved_you_panel = WidgetOffset(x_share=0.25, y_share=0.1)
    async with open_settings(
        tmp_path / "preferences.json",
        layout=OverlayLayout(offsets={"you_panel": moved_you_panel}, scales={"you_panel": 1.2}),
    ) as (page, engine):
        section = page.locator(".settings-layout")
        # The sliders start where the widget is, as percents of League's window and of its size.
        await expect(section.get_by_label("You panel X")).to_have_value("25", timeout=5000)
        await expect(section.get_by_label("You panel Y")).to_have_value("10")
        await expect(section.get_by_label("You panel size")).to_have_value("120")
        await section.get_by_label("Enemy strip X").fill("-20")
        await section.get_by_label("Enemy strip size").fill("130")
        await expect(section.locator("output[for='enemy_strip-x']")).to_have_text("-20%")
        both = OverlayLayout(
            offsets={
                "you_panel": moved_you_panel,
                "enemy_strip": WidgetOffset(x_share=-0.2, y_share=0.0),
            },
            scales={"you_panel": 1.2, "enemy_strip": 1.3},
        )
        assert await layout_when(engine, both) == both
        await section.get_by_role("button", name="Reset You panel").click()
        enemy_strip_only = OverlayLayout(
            offsets={"enemy_strip": WidgetOffset(x_share=-0.2, y_share=0.0)},
            scales={"enemy_strip": 1.3},
        )
        assert await layout_when(engine, enemy_strip_only) == enemy_strip_only
        await expect(section.get_by_label("You panel X")).to_have_value("0")
        await expect(section.get_by_label("You panel size")).to_have_value("100")
        screenshot_directory = os.environ.get("OVERLAY_SCREENSHOT_DIRECTORY")
        if screenshot_directory:
            await section.screenshot(path=str(Path(screenshot_directory) / "settings-layout.png"))


async def test_a_layout_slider_shows_the_place_the_engine_kept(tmp_path: Path) -> None:
    # The sliders run a whole screen each way, and the engine keeps a widget in the window or close
    # to it: the page said "Saved" beside a place that was not kept.
    async with open_settings(tmp_path / "preferences.json") as (page, engine):
        section = page.locator(".settings-layout")
        for name, output_id, asked, kept in (
            ("Callouts X", "callouts-x", "80", "50"),
            ("Enemy strip X", "enemy_strip-x", "60", "2"),
            ("Enemy strip Y", "enemy_strip-y", "90", "68"),
        ):
            await section.get_by_label(name).fill(asked, timeout=5000)
            await expect(section.get_by_label(name)).to_have_value(kept)
            await expect(section.locator(f"output[for='{output_id}']")).to_have_text(f"{kept}%")
            await expect(section.locator(".settings-layout-status")).to_have_text("Saved")
        # A place the engine keeps as asked stays as it was typed, the pulled back ones with it.
        await section.get_by_label("You panel X").fill("25")
        moved = OverlayLayout(
            offsets={
                "callouts": WidgetOffset(x_share=0.5, y_share=0.0),
                "enemy_strip": WidgetOffset(x_share=0.02, y_share=0.68),
                "you_panel": WidgetOffset(x_share=0.25, y_share=0.0),
            }
        )
        assert await layout_when(engine, moved) == moved
        await expect(section.get_by_label("You panel X")).to_have_value("25")


async def test_the_minimap_layer_is_fitted_from_the_settings(tmp_path: Path) -> None:
    async with open_settings(tmp_path / "preferences.json") as (page, engine):
        section = page.locator(".settings-layout")
        await expect(section.get_by_label("Minimap size")).to_have_value("100", timeout=5000)
        await section.get_by_label("Minimap size").fill("110")
        await section.get_by_label("Minimap X").fill("-2")
        await section.get_by_label("Minimap Y").fill("1.5")
        fitted = OverlayLayout(minimap_fit=MinimapFit(scale=1.1, x_share=-0.02, y_share=0.015))
        assert await layout_when(engine, fitted) == fitted


async def test_the_opacity_slider_fades_the_widgets_backgrounds(tmp_path: Path) -> None:
    async with open_settings(tmp_path / "preferences.json") as (page, engine):
        section = page.locator(".settings-layout")
        await expect(section.get_by_label("Background opacity")).to_have_value("100", timeout=5000)
        await section.get_by_label("Background opacity").fill("60")
        faded = OverlayLayout(opacity=0.6)
        assert await layout_when(engine, faded) == faded


async def test_a_widget_is_turned_off_and_on_from_the_layout(tmp_path: Path) -> None:
    async with open_settings(tmp_path / "preferences.json") as (page, engine):
        section = page.locator(".settings-layout")
        shown = section.get_by_label("Enemy strip shown")
        await expect(shown).to_be_checked(timeout=5000)
        await shown.uncheck()
        hidden = OverlayLayout(hidden=["enemy_strip"])
        assert await layout_when(engine, hidden) == hidden
        await shown.check()
        assert await layout_when(engine, OverlayLayout()) == OverlayLayout()
