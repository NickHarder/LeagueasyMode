"""The overlay page in Chromium, handed states by hand: what no replayed game shows on cue.

Run with `uv run pytest -m browser`. Chromium comes from Playwright's own install
(`uv run playwright install chromium`), or from PLAYWRIGHT_CHROMIUM_EXECUTABLE.
"""

import asyncio
import json
from pathlib import Path
from typing import Final

import pytest
from playwright.async_api import Page, Route, expect

from leagueasymode.overlay_state import (
    GoldEstimate,
    MovableWidget,
    OverlayLayout,
    OverlayPreferences,
    PlayerCard,
    TeamGold,
    WidgetOffset,
)
from pushed_states import (
    LONGEST_CALLOUT_TEXT,
    aram_state,
    draw_in_a_wide_font,
    everyday_state,
    hold_details,
    open_pushed_page,
    push_sign_of_life,
    push_state,
    quiet_state,
    widget_boxes,
    worst_case_state,
)

pytestmark = pytest.mark.browser

# Where each element of a selector is drawn, as [left, top, right, bottom], all read at once. The
# page draws its rows, buttons and pills anew every quarter second, so an element looked up in one
# step and measured in the next, as Playwright's `bounding_box` does, may be gone by then.
DRAWN_BOXES: Final = """(selector) => [...document.querySelectorAll(selector)].map((element) => {
    const box = element.getBoundingClientRect();
    return [box.left, box.top, box.right, box.bottom];
})"""


async def drawn_boxes(page: Page, selector: str) -> list[list[float]]:
    boxes: list[list[float]] = await page.evaluate(DRAWN_BOXES, selector)
    return boxes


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
    # The review of 2026-12-22, W1: Baron up and contested while two of them were down, with two
    # inhibitors down and turrets lost on both sides, ran the strip 150 points past each edge.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await hold_details(page, is_held=is_held)
        await push_state(page, worst_case_state())
        pills = page.locator("#objective-pills .pill")
        await expect(pills.first).to_be_visible()
        left, _top, right, _bottom = (await widget_boxes(page))["objective-strip"]
        assert left >= 0
        assert right <= 1280
        # What matters now stays: who is alive, your nexus that stands open, Baron up and, for who
        # turned it on, its contest.
        kinds = await pills.evaluate_all("pills => pills.map((pill) => pill.dataset.kind)")
        assert kinds[:3] == ["alive", "nexus", "objective"]
        assert "contest" in kinds
        # The Elder Dragon is three minutes away: for the key.
        await expect(page.locator("#dragon-widget")).to_be_visible(visible=is_held)


# How high each enemy's row is and where it ends, read in one go: the strip is drawn again four
# times a second, and a row found before a redraw is gone when it is measured after it.
ROW_HEIGHTS_AND_BOTTOMS: Final = """() => {
    const rows = [...document.querySelectorAll('#enemy-strip .enemy-row')];
    return rows.map((row) => {
        const box = row.getBoundingClientRect();
        return [box.height, box.bottom];
    });
}"""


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
        row_heights_and_bottoms = await page.evaluate(ROW_HEIGHTS_AND_BOTTOMS)
        assert len(row_heights_and_bottoms) == 5
        for row_height, row_bottom in row_heights_and_bottoms:
            assert row_height > 0
            assert row_bottom <= strip_bottom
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
            ("item-lead", 3),
            ("camp-timers", 2),
            ("enemy-intel", 5),
            ("enemy-stats", 5),
            ("enemy-power-level", 5),
            ("enemy-jungle-path", 1),
            ("enemy-location", 5),
            ("enemy-seen", 1),
            ("enemy-back", 5),
            ("enemy-next-item", 5),
            ("enemy-unspent", 5),
        ):
            await expect(strip.locator(f".{line_class}")).to_have_count(count)


# How a camp's timer on the minimap layer is drawn: its letters' height in the page's points (the
# drawing's units scaled to the layer's size), and the outline around them.
CAMP_TIMER_LOOK: Final = """() => {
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


CLICK_TO_MARK: Final = OverlayPreferences(click_to_mark=True)
# Notes whether any mark button ever shows as pressed, however briefly, from now on.
WATCH_FOR_A_PRESSED_BUTTON: Final = """() => {
    window.sawPressedButton = false;
    new MutationObserver(() => {
        if (document.querySelector('.mark-button[data-pressed="true"]') !== null) {
            window.sawPressedButton = true;
        }
    }).observe(document.getElementById('enemy-strip'), {
        subtree: true, childList: true, attributes: true,
    });
}"""


async def press_the_first_enemys_flash_button(page: Page) -> None:
    await hold_details(page, is_held=True)
    await push_state(page, quiet_state(600.0, CLICK_TO_MARK))
    mark_buttons = "#enemy-strip .enemy-row .mark-button"
    await expect(page.locator(mark_buttons).first).to_have_text("Flash")
    await page.evaluate(WATCH_FOR_A_PRESSED_BUTTON)
    left, top, right, bottom = (await drawn_boxes(page, mark_buttons))[0]
    await page.mouse.click((left + right) / 2, (top + bottom) / 2)


async def test_a_mark_the_engine_refuses_shows_as_refused_and_never_as_pressed(
    tmp_path: Path,
) -> None:
    # The review of 2026-12-22, W7: the engine answered 409 and the button showed the pressed
    # look all the same. Here the engine has no game, so it refuses every mark.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        async with page.expect_response("**/marks") as refusal:
            await press_the_first_enemys_flash_button(page)
        assert (await refusal.value).status == 409
        refused = page.locator('.mark-button[data-refused="true"]')
        await expect(refused).to_have_count(1)
        await expect(refused).to_have_text("Flash")
        await expect(refused).to_have_css("border-top-style", "dashed")
        # Gone again after a moment, as the pressed look is.
        await expect(refused).to_have_count(0, timeout=2000)
        assert await page.evaluate("window.sawPressedButton") is False


async def test_a_mark_the_engine_takes_shows_as_pressed_for_as_long_as_intended(
    tmp_path: Path,
) -> None:
    # Found while verifying W7: the strip is drawn again every quarter second, and the new
    # button did not carry the pressed look, so it lasted about 200 ms of the 600 intended.
    async def take_the_mark(route: Route) -> None:
        await route.fulfill(status=200, content_type="application/json", body="{}")

    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await page.route("**/marks", take_the_mark)
        await press_the_first_enemys_flash_button(page)
        pressed = page.locator('.mark-button[data-pressed="true"]')
        await expect(pressed).to_have_count(1)
        # States keep coming, and the strip is drawn again with each.
        for step in range(4):
            await asyncio.sleep(0.1)
            await push_state(page, quiet_state(600.5 + step / 2, CLICK_TO_MARK))
            assert await pressed.count() == 1
        await expect(pressed).to_have_count(0, timeout=2000)
        assert await page.locator('.mark-button[data-refused="true"]').count() == 0


async def test_a_state_the_page_cannot_read_is_logged_with_the_reason(tmp_path: Path) -> None:
    # The review of 2026-12-22, W13: an engine a build ahead of the page (a new kind of callout,
    # say) had every state dropped without a word, and the overlay stayed blank.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        errors: list[str] = []
        page.on(
            "console",
            lambda message: errors.append(message.text) if message.type == "error" else None,
        )
        page.on("pageerror", lambda error: errors.append(f"uncaught: {error}"))
        readable = quiet_state(600.0)
        unreadable = readable.model_dump(mode="json")
        unreadable["callouts"] = [
            {
                "callout_id": "new",
                "kind": "a_kind_from_a_newer_engine",
                "text": "x",
                "shown_until_game_time_seconds": 660.0,
            }
        ]
        for _ in range(3):
            await page.evaluate("text => window.pushEvent('message', text)", json.dumps(unreadable))
        await page.evaluate("window.pushEvent('message', '{not json')")
        await page.wait_for_timeout(100)
        # Said once for each reason, however many states come with it; twice a second otherwise.
        assert len(errors) == 2
        assert "callouts" in errors[0] and "item 0" in errors[0]
        assert "not JSON" in errors[1]
        assert not any(error.startswith("uncaught") for error in errors)
        # The next state it can read shows as ever.
        await push_state(page, readable)
        await expect(page.locator("#dragon-widget")).to_be_visible()


async def test_a_lead_that_reads_even_is_colored_even(tmp_path: Path) -> None:
    # The review of 2026-12-22, W10: a lead is shown to the nearest 100 gold, but was colored by
    # its sign, so +40 read "even" in your team's color and -40 "even" in the enemy's.
    quiet = quiet_state(600.0)
    total_gold_by_role = {
        "TOP": 6230,
        "JUNGLE": 6160,
        "MIDDLE": 6300,
        "BOTTOM": 6100,
        "UTILITY": 6200,
    }

    def gold_of(card: PlayerCard) -> GoldEstimate:
        return GoldEstimate(
            source="estimate",
            total_gold=total_gold_by_role[card.role] if card.side == "ally" else 6200,
            unspent_gold=300,
            band_gold=400,
            unspent_band_gold=300,
        )

    state = quiet.model_copy(
        update={
            "players": [card.model_copy(update={"gold": gold_of(card)}) for card in quiet.players],
            "team_gold": TeamGold(ally_total_gold=40000, enemy_total_gold=40030, lead_band_gold=0),
        }
    )
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await hold_details(page, is_held=True)
        await push_state(page, state)
        gold_lead = page.locator("#enemy-strip .gold-lead")
        await expect(gold_lead.locator(".item-lead-value")).to_have_text("even")
        await expect(gold_lead).to_have_attribute("data-lead", "even")
        # Each lane in the overview: against 6.2k of gold, +30 and -40 are even, +100 and
        # -100 are leads.
        lanes = page.locator("#overview .overview-lane")
        await expect(lanes).to_have_text(["even", "even", "+0.1k", "\u22120.1k", "even"])
        assert await lanes.evaluate_all("lanes => lanes.map((lane) => lane.dataset.lead)") == [
            "even",
            "even",
            "ally",
            "enemy",
            "even",
        ]


async def test_a_countdown_does_not_run_ahead_while_the_games_clock_stands_still(
    tmp_path: Path,
) -> None:
    # The review of 2026-12-22, W11: the engine sends a state only when it changed, so a game
    # whose clock stands still sends none, and every countdown ran two seconds ahead and then
    # stepped back with the next state.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        dragon_time = page.locator("#dragon-time")
        # The dragon is 40.4 seconds away: "0:41".
        await push_state(page, quiet_state(600.0))
        await expect(dragon_time).to_have_text("0:41")
        await page.wait_for_timeout(2500)
        await expect(dragon_time).to_have_text("0:41")
        # The same clock again, as when a setting changes during a pause: still held.
        await push_state(page, quiet_state(600.0, CLICK_TO_MARK))
        await page.wait_for_timeout(1500)
        await expect(dragon_time).to_have_text("0:41")


async def test_a_countdown_ticks_between_two_states_of_a_running_game(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        dragon_time = page.locator("#dragon-time")
        # The dragon spawns at 10:39.7, 39.7 seconds after the first state.
        dragon = quiet_state(599.3).dragon
        await push_state(page, quiet_state(600.0).model_copy(update={"dragon": dragon}))
        await expect(dragon_time).to_have_text("0:40")
        await page.wait_for_timeout(500)
        # Half a second on, as the engine sends them: 39.2 seconds away.
        await push_state(page, quiet_state(600.5).model_copy(update={"dragon": dragon}))
        # No state for a while, a slow answer from the game: the countdown goes on for as long
        # as the last two states were apart, past 39.0, and no further.
        await expect(dragon_time).to_have_text("0:39", timeout=2000)
        await page.wait_for_timeout(1500)
        await expect(dragon_time).to_have_text("0:39")


async def test_after_a_game_with_no_case_the_card_asks_ever_less_often(tmp_path: Path) -> None:
    # The review of 2026-12-22, W12: with no case for the game, the page asked every 5 seconds
    # for 10 minutes, 120 requests each answered 404. A case can still come minutes after the
    # game, once the player leaves the victory screen, so the page keeps asking, but slowly.
    asked: list[str] = []
    suggestions: list[str] = []

    async def answer(route: Route) -> None:
        asked.append(route.request.url)
        if suggestions:
            await route.fulfill(status=200, content_type="application/json", body=suggestions[0])
        else:
            await route.fulfill(status=404, content_type="application/json", body="{}")

    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await page.route("**/roast-suggestions*", answer)
        await page.clock.install()
        await push_state(page, quiet_state(600.0))
        await push_state(page, quiet_state(600.5).model_copy(update={"is_game_running": False}))
        # Nine minutes, five seconds at a time, each request answered before the next step.
        for _ in range(108):
            await page.clock.run_for(5000)
            await asyncio.sleep(0.01)
        assert 20 <= len(asked) <= 32
        # The case comes at last: the card still shows it, within half a minute.
        suggestions.append(
            json.dumps(
                {
                    "kept_at_seconds": 4_000_000_000,
                    "spice": 3,
                    "is_quick": False,
                    "lines": ["gg Jax", "gg Lee Sin", "gg Jinx"],
                    "groups": [["gg Jax"], ["gg Lee Sin"], ["gg Jinx"]],
                }
            )
        )
        for _ in range(7):
            await page.clock.run_for(5000)
            await asyncio.sleep(0.01)
        await expect(page.locator("#roast-card .roast-card-line")).to_have_count(3)


# For each row of the overview: how far its rank's letters run past the start of the record
# beside it, in points; negative when they end before it.
RANK_OVERRUNS: Final = """() => {
    const rows = [...document.querySelectorAll('#overview .overview-row')];
    return rows.map((row) => {
        const letters = document.createRange();
        letters.selectNodeContents(row.querySelector('.overview-rank'));
        const record = row.querySelector('.overview-record').getBoundingClientRect();
        return letters.getBoundingClientRect().right - record.left;
    });
}"""


@pytest.mark.parametrize(("width", "height"), [(1280, 720), (1920, 1080)])
async def test_a_grandmasters_four_digit_rank_fits_its_column_in_the_overview(
    tmp_path: Path, width: int, height: int
) -> None:
    # The review of 2026-12-22, W6: "GM 1012" ran 9 points into the record beside it.
    async with open_pushed_page(tmp_path, width, height) as (page, _engine):
        await hold_details(page, is_held=True)
        await push_state(page, worst_case_state())
        await expect(page.locator("#overview .overview-rank").first).to_have_text("GM 1012")
        overruns = await page.evaluate(RANK_OVERRUNS)
        assert len(overruns) == 10
        assert max(overruns) <= 0


@pytest.mark.parametrize(("width", "height"), [(1280, 720), (1920, 1080)])
@pytest.mark.parametrize("is_held", [False, True])
@pytest.mark.parametrize("font", ["the page's own", "wide"])
async def test_in_the_busiest_state_no_widget_leaves_the_window_and_no_two_overlap(
    tmp_path: Path, width: int, height: int, is_held: bool, font: str
) -> None:
    # The review of 2026-12-22: the layout was only ever tested with quiet states. On main this
    # state ran the objective strip from -500 to 1780 in a 1280-point window, and the enemy strip
    # under the minimap layer and to 1318 in a 720-point one. How much room the widgets take
    # depends on the font: the callouts ran 13 points over the overview on CI and not on a
    # computer with Inter, so both are tried wherever the wide font is.
    async with open_pushed_page(tmp_path, width, height) as (page, _engine):
        if font == "wide":
            await draw_in_a_wide_font(page)
        await hold_details(page, is_held=is_held)
        await push_state(page, worst_case_state())
        await expect(page.locator("#enemy-strip .enemy-row")).to_have_count(5)
        # Drawn twice more, so that every widget has settled where it stays.
        await page.wait_for_timeout(600)
        boxes = await widget_boxes(page)
        shown = {"objective-strip", "callouts", "enemy-strip", "minimap"}
        assert set(boxes) == (shown | {"you-panel", "overview"} if is_held else shown)
        outside = [
            name
            for name, (left, top, right, bottom) in boxes.items()
            if left < 0 or top < 0 or right > width or bottom > height
        ]
        assert outside == []
        names = sorted(boxes)
        overlapping = [
            f"{first} and {second}"
            for index, first in enumerate(names)
            for second in names[index + 1 :]
            if boxes[first][0] < boxes[second][2]
            and boxes[second][0] < boxes[first][2]
            and boxes[first][1] < boxes[second][3]
            and boxes[second][1] < boxes[first][3]
        ]
        assert overlapping == []


@pytest.mark.parametrize(
    ("widget", "drawn_part"),
    [
        ("objective_strip", "#dragon-widget"),
        ("callouts", "#callouts .callout"),
        ("enemy_strip", "#enemy-strip"),
        ("you_panel", "#you-panel"),
        ("overview", "#overview"),
    ],
)
async def test_a_widget_dropped_at_the_bottom_edge_of_a_large_window_stays_there(
    tmp_path: Path, widget: MovableWidget, drawn_part: str
) -> None:
    # The server pulled the place of a drag back: a two-line You panel dropped at the bottom of a
    # 1440-point window jumped 92 points up with the next state. The smallest size reaches lowest.
    busiest = worst_case_state(900.0)
    assert busiest.you is not None
    their_damage_only = busiest.you.model_copy(
        update={"holding_gold_seconds": None, "lane_opponent": None}
    )
    state = everyday_state().model_copy(
        update={
            "you": their_damage_only,
            "callouts": busiest.callouts[:1],
            "layout": OverlayLayout(scales={widget: 0.6}),
        }
    )
    async with open_pushed_page(tmp_path, 2560, 1440) as (page, engine):
        await page.evaluate("window.leagueasymodeSetEditing(true)")
        await push_state(page, state)
        start_box = (await drawn_boxes(page, drawn_part))[0]
        await page.mouse.move(start_box[0] + 12, start_box[1] + 8)
        await page.mouse.down()
        # Left of the champion bar and under the chat: the bottom edge there is clear of the HUD.
        await page.mouse.move(120, 1500, steps=3)
        async with page.expect_response("**/layout") as answer:
            await page.mouse.up()
        dropped = OverlayLayout.model_validate_json((await answer.value).request.post_data or "")
        assert engine.layout == dropped
        dropped_box = (await drawn_boxes(page, drawn_part))[0]
        assert dropped_box[3] == pytest.approx(1440, abs=1)
        await push_state(page, state.model_copy(update={"layout": engine.layout}))
        kept_box = (await drawn_boxes(page, drawn_part))[0]
        assert kept_box == pytest.approx(dropped_box, abs=1)


@pytest.mark.parametrize("is_wide_font", [False, True])
@pytest.mark.parametrize(
    ("width", "height", "callouts_scale"),
    [(1024, 768, 1.0), (1280, 720, 1.0), (1280, 720, 1.6), (1512, 982, 1.0)],
)
async def test_the_longest_callouts_stay_clear_of_the_overview_and_are_shown_whole(
    tmp_path: Path, width: int, height: int, callouts_scale: float, *, is_wide_font: bool
) -> None:
    # In any font: in Inter the longest callout ran over the overview in a 1024-point window, and
    # in a 1280-point one for a player who made the callouts bigger. On 2027-01-02 the computer that
    # checks each change, with a wider font than most, showed two more: the list of camps made the
    # enemy strip so wide in a 1024-point window that the callouts ran under it.
    busiest = worst_case_state()
    state = busiest.model_copy(
        update={
            "callouts": [
                callout.model_copy(update={"text": LONGEST_CALLOUT_TEXT})
                for callout in busiest.callouts
            ],
            "layout": OverlayLayout(scales={"callouts": callouts_scale}),
        }
    )
    async with open_pushed_page(tmp_path, width, height) as (page, _engine):
        if is_wide_font:
            await draw_in_a_wide_font(page)
        # Without the callouts' entrance, which moves them down by 4 points as they come.
        await page.emulate_media(reduced_motion="reduce")
        await hold_details(page, is_held=True)
        await push_state(page, state)
        callouts = page.locator("#callouts .callout")
        await expect(callouts).to_have_text([LONGEST_CALLOUT_TEXT] * 4)
        boxes = await widget_boxes(page)
        callouts_left, _top, callouts_right, callouts_bottom = boxes["callouts"]
        _left, overview_top, overview_right, _bottom = boxes["overview"]
        # Wholly above it, as in the 1512-point window, they may be as wide as their text
        # (`test_the_callouts_keep_their_width_while_the_overview_is_wholly_below_them`).
        assert callouts_left > overview_right or callouts_bottom <= overview_top
        # Centered as ever, and clear of the enemy strip on the other side.
        assert callouts_left + callouts_right == pytest.approx(width, abs=1)
        enemy_strip_left, enemy_strip_top, *_right_and_bottom = boxes["enemy-strip"]
        assert callouts_right < enemy_strip_left or callouts_bottom < enemy_strip_top
        # No letter of a callout is cut off or runs out of it.
        overflows = await callouts.evaluate_all(
            "callouts => callouts.map((callout) => callout.scrollWidth - callout.clientWidth)"
        )
        assert overflows == [0, 0, 0, 0]


async def test_the_callouts_take_the_windows_width_again_once_the_overview_is_gone(
    tmp_path: Path,
) -> None:
    busiest = worst_case_state()
    first_callout, *_other_callouts = busiest.callouts
    long_callout = first_callout.model_copy(update={"text": LONGEST_CALLOUT_TEXT})
    # Moved down beside the overview: in its usual place one callout is above it, and stays as wide.
    lower = OverlayLayout(offsets={"callouts": WidgetOffset(x_share=0, y_share=0.2)})
    async with open_pushed_page(tmp_path, 1024, 768) as (page, _engine):
        # Without the callout's entrance, which moves it down by 4 points as it comes.
        await page.emulate_media(reduced_motion="reduce")
        await push_state(
            page, busiest.model_copy(update={"callouts": [long_callout], "layout": lower})
        )
        callout = page.locator("#callouts .callout")
        one_line = await callout.bounding_box()
        await hold_details(page, is_held=True)
        beside_the_overview = await callout.bounding_box()
        await hold_details(page, is_held=False)
        assert one_line is not None and beside_the_overview is not None
        assert beside_the_overview["height"] > one_line["height"]
        assert await callout.bounding_box() == one_line


@pytest.mark.parametrize(
    ("width", "height", "overview_scale", "callout_count"),
    [(1280, 692, 1.4, 1), (1024, 768, 1.0, 2), (1512, 982, 1.6, 4)],
)
async def test_the_callouts_keep_their_width_while_the_overview_is_wholly_below_them(
    tmp_path: Path, width: int, height: int, overview_scale: float, callout_count: int
) -> None:
    # They were as narrow as the room beside it whatever its height: at 1280 x 692 with the
    # overview at 140%, one callout took four lines, with nothing beside it.
    busiest = worst_case_state()
    state = busiest.model_copy(
        update={
            "callouts": busiest.callouts[:callout_count],
            "layout": OverlayLayout(scales={"overview": overview_scale}),
        }
    )
    async with open_pushed_page(tmp_path, width, height) as (page, _engine):
        await page.emulate_media(reduced_motion="reduce")
        # With the key held and the overview turned off, the same callouts and nothing beside them.
        await hold_details(page, is_held=True)
        without_overview = OverlayLayout(hidden=["overview"])
        await push_state(page, state.model_copy(update={"layout": without_overview}))
        alone = (await widget_boxes(page))["callouts"]
        await push_state(page, state)
        boxes = await widget_boxes(page)
        assert boxes["callouts"] == alone
        # Beside it, they would run into it.
        assert boxes["callouts"][0] < boxes["overview"][2]
        assert boxes["callouts"][3] <= boxes["overview"][1]


@pytest.mark.parametrize("height", [692, 720])
@pytest.mark.parametrize("y_share", [0, 0.2, 0.4])
async def test_large_callouts_beside_the_overview_do_not_wrap_off_the_screen(
    tmp_path: Path, height: int, y_share: float
) -> None:
    # At 160% and a little left of their usual place, the callouts had 184 points beside the
    # overview: one column higher than the window, whose top ran off the screen.
    busiest = worst_case_state()
    state = busiest.model_copy(
        update={
            "callouts": [
                callout.model_copy(update={"text": LONGEST_CALLOUT_TEXT})
                for callout in busiest.callouts
            ],
            "layout": OverlayLayout(
                offsets={"callouts": WidgetOffset(x_share=-0.1, y_share=y_share)},
                scales={"callouts": 1.6},
            ),
        }
    )
    async with open_pushed_page(tmp_path, 1280, height) as (page, _engine):
        await page.emulate_media(reduced_motion="reduce")
        await hold_details(page, is_held=True)
        drawn = []
        for _ in range(3):
            await push_state(page, state)
            drawn.append((await widget_boxes(page))["callouts"])
        left, top, right, bottom = drawn[0]
        # They are moved into the window by whole points.
        assert left > -1 and top > -1
        assert right < 1281 and bottom < height + 1
        assert drawn == [drawn[0]] * 3


async def test_the_callouts_keep_their_width_at_the_right_edge_beside_the_overview(
    tmp_path: Path,
) -> None:
    # The width was worked out from where the callouts were shown, which itself depends on their
    # width at the window's edge: each drawing undid the last, one line and three in turn, four
    # times a second. Without a callout's entrance, which moves it by 4 points as it comes.
    busiest = worst_case_state()
    places: dict[MovableWidget, WidgetOffset] = {
        "callouts": WidgetOffset(x_share=0.44, y_share=0),
        "overview": WidgetOffset(x_share=0.42, y_share=-0.1),
    }
    state = busiest.model_copy(
        update={"callouts": busiest.callouts[:1], "layout": OverlayLayout(offsets=places)}
    )
    async with open_pushed_page(tmp_path, 1280, 692) as (page, _engine):
        await page.emulate_media(reduced_motion="reduce")
        await hold_details(page, is_held=True)
        drawn = []
        for _ in range(6):
            await push_state(page, state)
            drawn.append((await widget_boxes(page))["callouts"])
        assert drawn == [drawn[0]] * 6
        assert drawn[0][0] > (await widget_boxes(page))["overview"][2]
        # The callouts are moved into the window by whole points.
        assert drawn[0][2] <= 1280.5


async def test_the_overview_counts_the_ultimates_each_team_has_learned_once_turned_on(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        # The name alone: since 2027-01-01 the first heading off the Rift also says, at its other
        # end, what the numbers under it are.
        headings = page.locator("#overview .overview-team .overview-team-name")
        await hold_details(page, is_held=True)
        await push_state(page, aram_state())
        await expect(headings).to_have_text(["Your team", "Enemy team"])
        state = aram_state(OverlayPreferences(show_ultimate_count=True))
        await push_state(page, state)
        await expect(headings).to_have_text(
            ["Your team \u00b7 4 ults learned", "Enemy team \u00b7 2 ults learned"]
        )
        # At level 5 but for one of your team's.
        early_cards = [
            card.model_copy(update={"has_learned_ultimate": card.is_you}) for card in state.players
        ]
        await push_state(page, state.model_copy(update={"players": early_cards}))
        await expect(headings).to_have_text(
            ["Your team \u00b7 1 ult learned", "Enemy team \u00b7 0 ults learned"]
        )
        # Only while the key is held, as all of the overview.
        await hold_details(page, is_held=False)
        await expect(page.locator("#overview")).to_be_hidden()


async def test_on_the_rift_the_count_of_ultimates_takes_no_more_room(tmp_path: Path) -> None:
    # Asserted of ARAM's overview until 2027-01-01, whose headings now share their line.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await hold_details(page, is_held=True)
        boxes = []
        for is_turned_on in (False, True):
            preferences = OverlayPreferences(show_ultimate_count=is_turned_on)
            await push_state(page, everyday_state(preferences=preferences))
            await expect(page.locator("#overview .overview-heading").first).to_have_text(
                "Your team \u00b7 5 ults learned" if is_turned_on else "Your team"
            )
            boxes.append((await widget_boxes(page))["overview"])
        assert boxes[0] == boxes[1]
