"""The pictures of the marked spells on the overlay page, in Chromium (the `browser` extra)."""

import re
from collections.abc import Mapping
from itertools import pairwise
from pathlib import Path
from typing import Final

import pytest
from playwright.async_api import Page, Route, expect

from data_dragon_fixtures import SPELL_PICTURE
from leagueasymode.overlay_state import CooldownTimer, OverlayPreferences, OverlayState
from pushed_states import (
    EVERY_OPTION,
    aram_state_with_dead,
    hold_details,
    open_pushed_page,
    push_state,
    widget_boxes,
    worst_case_state,
)

pytestmark = pytest.mark.browser

# What `stand_in_for_the_pictures` answers with: first none at all, so that letters stand, then all.
NO_PICTURES_THEN_ALL: Final[tuple[dict[str, bytes] | None, ...]] = ({}, None)
# Each marked spell in the strip: what its picture says it is, or null without one, and the words.
BADGES: Final = """() => [...document.querySelectorAll('#enemy-strip .cooldown-badge')].map(
    (badge) => [badge.querySelector('img')?.alt ?? null, badge.textContent.trim()])"""
# Every picture that shows has come and been read.
ARE_PICTURES_DRAWN: Final = """() => [...document.querySelectorAll('.spell-picture')]
    .every((picture) => picture.complete && picture.naturalWidth === 64)"""
ONE_MORE_QUESTION: Final = """() => new Promise((resolve) => {
    const picture = new Image();
    picture.onerror = () => resolve(null);
    picture.src = '/spell-pictures/OneMore.png';
})"""


# Every picture is a request of its own, as in a browser that does not reuse the one it has.
NO_PICTURE_IS_REUSED: Final = """() => {
    const source = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
    let count = 0;
    Object.defineProperty(HTMLImageElement.prototype, 'src', {
        ...source, set(address) { source.set.call(this, `${address}?${++count}`); }});
}"""


async def stand_in_for_the_pictures(page: Page, pictures: Mapping[str, bytes] | None) -> list[str]:
    """Have the page's questions for pictures answered with these, every one when none are named.

    Returns the names asked for, which grow as the page asks.
    """
    asked_names: list[str] = []

    async def answer(route: Route) -> None:
        name = route.request.url.rsplit("/", 1)[1].partition("?")[0]
        asked_names.append(name)
        picture = SPELL_PICTURE if pictures is None else pictures.get(name)
        if picture is None:
            await route.fulfill(status=404)
        else:
            await route.fulfill(body=picture, content_type="image/png")

    await page.route("**/spell-pictures/*", answer)
    return asked_names


def mark_of(
    champion_name: str, spell_name: str, label: str, picture_id: str | None, *, ready_at: float
) -> CooldownTimer:
    return CooldownTimer(
        cooldown_id=f"{champion_name}:{spell_name}",
        champion_name=champion_name,
        spell=(
            "ultimate"
            if spell_name == "ultimate"
            else "flash"
            if spell_name == "Flash"
            else "summoner"
        ),
        spell_name=spell_name,
        label=label,
        picture_id=picture_id,
        marked_at_game_time_seconds=345.0,
        ready_at_game_time_seconds=ready_at,
    )


def aram_with_marks() -> OverlayState:
    """An ARAM at 6:00 with Twisted Fate's Flash, snowball and ultimate marked."""
    timers = [
        mark_of("Twisted Fate", "Flash", "F", "SummonerFlash", ready_at=521.0),
        mark_of("Twisted Fate", "Mark", "MAR", "SummonerSnowball", ready_at=392.0),
        mark_of("Twisted Fate", "ultimate", "R", None, ready_at=425.0),
    ]
    return aram_state_with_dead().model_copy(update={"cooldowns": timers})


async def badges(page: Page) -> list[list[str | None]]:
    texts: list[list[str | None]] = await page.evaluate(BADGES)
    return texts


async def test_a_marked_spell_shows_its_picture_and_the_time_left(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await stand_in_for_the_pictures(page, None)
        await push_state(page, aram_with_marks())
        await expect(page.locator("#enemy-strip .spell-picture")).to_have_count(2)
        # League's own pictures in place of letters, which say "F" for Flash whatever key it is on
        # and "MAR" for a snowball. An ultimate is the champion's own and stays an R.
        assert await badges(page) == [["Flash", "2:41"], ["Mark", "0:32"], [None, "R 1:05"]]
        assert await page.evaluate(ARE_PICTURES_DRAWN)


async def test_without_the_pictures_the_letters_stand(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        async with page.expect_response("**/spell-pictures/SummonerFlash.png") as answered:
            await push_state(page, aram_with_marks())
        # The engine has none yet: the first game of a patch, before they are fetched.
        assert (await answered.value).status == 404
        assert await badges(page) == [[None, "F 2:41"], [None, "MAR 0:32"], [None, "R 1:05"]]
        # Once it has them the page draws them, without being loaded again.
        await stand_in_for_the_pictures(page, None)
        await expect(page.locator("#enemy-strip .spell-picture")).to_have_count(2, timeout=10_000)
        assert await badges(page) == [["Flash", "2:41"], ["Mark", "0:32"], [None, "R 1:05"]]


async def test_a_picture_that_never_comes_is_asked_for_less_and_less(tmp_path: Path) -> None:
    # Without a connection the engine never has them, and each request is a line in its log.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        asked_names = await stand_in_for_the_pictures(page, {})
        await page.clock.install(time=0)
        asked_at_seconds: list[int] = []
        for second in range(240):
            asked_before = asked_names.count("SummonerSnowball.png")
            await page.clock.run_for(1000)
            await push_state(page, aram_with_marks())
            # The page's clock is this test's, but answers take their own time: one more question,
            # answered, means that those before it are too.
            await page.evaluate(ONE_MORE_QUESTION)
            if asked_names.count("SummonerSnowball.png") > asked_before:
                asked_at_seconds.append(second)
        gaps = [later - earlier for earlier, later in pairwise(asked_at_seconds)]
        assert gaps == pytest.approx([3, 6, 12, 24, 48, 60, 60], abs=2)


async def test_a_game_without_pictures_does_not_slow_the_next_one(tmp_path: Path) -> None:
    # The page stays open from game to game. The second game's pictures come a few seconds into it.
    pictures: dict[str, bytes] = {}
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await stand_in_for_the_pictures(page, pictures)
        await page.clock.install(time=0)
        for _ in range(120):
            await page.clock.run_for(1000)
            await push_state(page, aram_with_marks())
            await page.evaluate(ONE_MORE_QUESTION)
        await push_state(page, OverlayState(is_game_running=False))
        await push_state(page, aram_with_marks())
        await page.evaluate(ONE_MORE_QUESTION)
        pictures["SummonerFlash.png"] = SPELL_PICTURE
        for _ in range(5):
            await page.clock.run_for(1000)
            await push_state(page, aram_with_marks())
            await page.evaluate(ONE_MORE_QUESTION)
        assert (await badges(page))[0] == ["Flash", "2:41"]


async def test_a_picture_stays_the_same_one_while_its_row_is_drawn_again(tmp_path: Path) -> None:
    # The rows are drawn anew four times a second. A new picture each time could blink, for a
    # browser may take a moment to draw one even when it has it.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        asked_names = await stand_in_for_the_pictures(page, None)
        await push_state(page, aram_with_marks())
        await expect(page.locator("#enemy-strip .spell-picture")).to_have_count(2)
        await page.evaluate(
            "document.querySelector('#enemy-strip .spell-picture').isTheFirstOne = true;"
            "document.querySelector('#enemy-strip .enemy-row').isTheFirstOne = true;"
        )
        asked_count = len(asked_names)
        await page.wait_for_function(
            "document.querySelector('#enemy-strip .enemy-row')?.isTheFirstOne !== true"
        )
        assert await page.evaluate(
            "document.querySelector('#enemy-strip .spell-picture').isTheFirstOne === true"
        )
        assert len(asked_names) == asked_count


async def test_the_pictures_are_there_before_a_spell_is_marked(tmp_path: Path) -> None:
    # Fetched when the game starts, so that a mark never shows letters first.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        asked_names = await stand_in_for_the_pictures(page, None)
        async with page.expect_response("**/spell-pictures/SummonerDot.png"):
            await push_state(page, aram_state_with_dead())
        assert {"SummonerFlash.png", "SummonerDot.png"} <= set(asked_names)
        await page.wait_for_load_state("networkidle")
        flash = mark_of("Twisted Fate", "Flash", "F", "SummonerFlash", ready_at=521.0)
        first_badges = await page.evaluate(
            f"text => {{ window.pushEvent('message', text); return ({BADGES})(); }}",
            aram_state_with_dead().model_copy(update={"cooldowns": [flash]}).model_dump_json(),
        )
        assert first_badges == [["Flash", "2:41"]]


async def test_the_buttons_that_mark_a_spell_show_its_picture(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await stand_in_for_the_pictures(page, None)
        state = aram_state_with_dead().model_copy(
            update={"preferences": OverlayPreferences(click_to_mark=True)}
        )
        await push_state(page, state)
        await hold_details(page, is_held=True)
        buttons = page.locator("#enemy-strip .enemy-row").nth(2).locator(".mark-button")
        await expect(buttons.locator(".spell-picture")).to_have_count(2)
        assert [await buttons.nth(index).get_attribute("title") for index in range(3)] == [
            "Twisted Fate used Flash",
            "Twisted Fate used Ignite",
            "Twisted Fate used Ultimate",
        ]
        await expect(buttons.nth(2)).to_have_text("R")
        # The whole button takes the press, the picture on it too.
        async with page.expect_request("**/marks") as marked:
            await buttons.nth(1).locator(".spell-picture").dispatch_event("pointerdown")
        assert (await marked.value).post_data_json == {"enemy_slot": 3, "spell": "summoner"}


async def test_the_buttons_never_show_words_first_and_then_move(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await stand_in_for_the_pictures(page, None)
        await page.evaluate(NO_PICTURE_IS_REUSED)
        state = aram_state_with_dead().model_copy(
            update={"preferences": OverlayPreferences(click_to_mark=True)}
        )
        await push_state(page, state)
        await page.wait_for_load_state("networkidle")
        texts_at_once = await page.evaluate("""() => {
            window.leagueasymodeSetDetailsHeld(true);
            const buttons = document.querySelectorAll('.mark-button');
            return [...buttons].map((button) => button.textContent);
        }""")
        assert set(texts_at_once) == {"", "R"}


async def test_on_the_rift_a_marked_spell_shows_its_picture_too(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 800) as (page, _engine):
        await stand_in_for_the_pictures(page, None)
        await push_state(page, worst_case_state())
        await expect(page.locator("#enemy-strip .cooldown-badge .spell-picture")).to_have_count(10)
        assert all(
            re.fullmatch(r"R 3:\d\d" if name is None else r"3:\d\d", text or "")
            for name, text in await badges(page)
        )


async def test_a_picture_moves_neither_the_time_nor_the_row_it_is_in(tmp_path: Path) -> None:
    # Where the words of Twisted Fate's row stand, from its top, and how high the row is.
    places_script = """() => {
        const row = document.querySelector('#enemy-strip .enemy-row');
        const top = row.getBoundingClientRect().top;
        const middle = (element) => {
            const words = document.createRange();
            words.selectNodeContents(element);
            const box = words.getBoundingClientRect();
            return (box.top + box.bottom) / 2 - top;
        };
        const badge = row.querySelector('.cooldown-badge');
        return {height: row.getBoundingClientRect().height,
            name: middle(row.querySelector('.enemy-name')),
            time: middle(badge.lastChild), badge: badge.getBoundingClientRect().height};
    }"""
    places: list[dict[str, float]] = []
    for pictures in NO_PICTURES_THEN_ALL:
        async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
            await stand_in_for_the_pictures(page, pictures)
            await push_state(page, aram_with_marks())
            await expect(page.locator("#enemy-strip .spell-picture")).to_have_count(
                0 if pictures is not None else 2
            )
            places.append(await page.evaluate(places_script))
    letters, drawn = places
    assert drawn == pytest.approx(letters, abs=0.6)
    assert abs(drawn["time"] - drawn["name"]) <= 2.0


@pytest.mark.parametrize(("width", "height"), [(1280, 692), (1440, 900)])
@pytest.mark.parametrize("is_held", [False, True])
async def test_the_pictures_make_the_enemy_strip_no_larger_than_the_letters_did(
    tmp_path: Path, width: int, height: int, is_held: bool
) -> None:
    # The strip's room is measured against League's minimap and the other widgets with letters
    # (`test_enemy_strip_room_page.py`), and the pictures take no more of it.
    state = worst_case_state().model_copy(update={"preferences": EVERY_OPTION})
    boxes: list[list[float]] = []
    for pictures in NO_PICTURES_THEN_ALL:
        async with open_pushed_page(tmp_path, width, height) as (page, _engine):
            await stand_in_for_the_pictures(page, pictures)
            await push_state(page, state)
            await hold_details(page, is_held=is_held)
            if pictures is None:
                await expect(
                    page.locator("#enemy-strip .cooldown-badge .spell-picture")
                ).to_have_count(10)
            boxes.append((await widget_boxes(page))["enemy-strip"])
    letters_box, pictures_box = boxes
    assert pictures_box[2] - pictures_box[0] <= letters_box[2] - letters_box[0]
    assert pictures_box[3] - pictures_box[1] <= letters_box[3] - letters_box[1]
