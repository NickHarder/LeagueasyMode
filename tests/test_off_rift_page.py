"""The overlay off the Rift, in ARAM and its Mayhem: the owner's approved mock-ups, in Chromium.

The owner chose five of six mock-ups on 2027-01-01 ("1,2,4,5,6"). Here are those of the overlay:
nothing at a glance but what was marked (1), one count of who is alive (2), a shorter view while
Tab is held (4), and the count you come back to (5). The third, a warning while you are alive and
outnumbered, was not chosen, so nothing shows then.

On 2027-01-02 they chose two more ("Build both"): the enemy's next building beside a count three or
more ahead, and the nexus turrets beside an inhibitor's time, "Nexus open" once both are gone.
"""

import re
from pathlib import Path
from typing import Final, Literal

import pytest
from playwright.async_api import Page, expect

from browser_pages import APP_VOICE_STAND_IN
from leagueasymode.overlay_state import (
    Callout,
    CooldownTimer,
    DefenseValue,
    FightEstimate,
    HowlingAbyssBase,
    InhibitorTimer,
    NumbersWindow,
    OverlayPreferences,
    OverlayState,
    YouPanel,
)
from pushed_states import (
    aram_state,
    aram_state_with_dead,
    hold_details,
    open_pushed_page,
    push_state,
    worst_case_state,
)

pytestmark = pytest.mark.browser

type NextBuilding = Literal[
    "outer_turret", "inhibitor_turret", "inhibitor", "nexus_turret", "nexus"
]

# What each pill of the strip says, as [kind, words]. Read at once, for the page draws them anew
# every quarter second. The nexus turrets are drawn and have no words: `NEXUS_TURRETS` reads them.
PILL_TEXTS: Final = """() => [...document.querySelectorAll('#objective-pills .pill')].map((pill) =>
    [pill.dataset.kind, [...pill.children].map((part) => part.textContent)
        .filter((text) => text !== '').join(' ')])"""
# The nexus turrets drawn in each inhibitor's pill, left to right: whether each stands.
NEXUS_TURRETS: Final = """() => [...document.querySelectorAll('.pill[data-kind="inhibitor"]')].map(
    (pill) => [...pill.querySelectorAll('.nexus-turrets .building-mark')].map(
        (mark) => mark.dataset.standing === 'true'))"""
# The same of each enemy's row in the strip at the right, a word or a number a part.
ENEMY_ROW_TEXTS: Final = """() => [...document.querySelectorAll('#enemy-strip .enemy-row')].map(
    (row) => [...row.querySelectorAll('span')].filter((part) => part.childElementCount === 0)
        .map((part) => part.textContent).filter((text) => text !== ''))"""


async def pill_texts(page: Page) -> list[list[str]]:
    texts: list[list[str]] = await page.evaluate(PILL_TEXTS)
    return texts


async def enemy_row_texts(page: Page) -> list[list[str]]:
    texts: list[list[str]] = await page.evaluate(ENEMY_ROW_TEXTS)
    return texts


def with_mid_inhibitor_down(state: OverlayState) -> OverlayState:
    """The state with your one inhibitor down for 2:32 more."""
    inhibitor = InhibitorTimer(
        side="ally",
        lane="mid",
        respawns_at_game_time_seconds=(state.game_time_seconds or 0.0) + 152.0,
        is_rule_verified=True,
    )
    return state.model_copy(update={"inhibitors": [inhibitor]})


def with_bases(
    state: OverlayState,
    enemy_next: NextBuilding = "outer_turret",
    enemy_nexus_turrets: int = 2,
    ally_nexus_turrets: int = 2,
) -> OverlayState:
    """The state with what stands of both bases."""
    return state.model_copy(
        update={
            "howling_abyss_bases": [
                HowlingAbyssBase(
                    side="ally",
                    next_building="nexus_turret" if ally_nexus_turrets > 0 else "nexus",
                    nexus_turrets_standing=ally_nexus_turrets,
                ),
                HowlingAbyssBase(
                    side="enemy",
                    next_building=enemy_next,
                    nexus_turrets_standing=enemy_nexus_turrets,
                ),
            ]
        }
    )


def with_both_inhibitors_down(state: OverlayState) -> OverlayState:
    """The state with the enemy's inhibitor down for 3:15 more and yours for 2:32."""
    sides: tuple[tuple[Literal["ally", "enemy"], float], ...] = (("enemy", 195.0), ("ally", 152.0))
    inhibitors = [
        InhibitorTimer(
            side=side,
            lane="mid",
            respawns_at_game_time_seconds=(state.game_time_seconds or 0.0) + remaining_seconds,
            is_rule_verified=True,
        )
        for side, remaining_seconds in sides
    ]
    return state.model_copy(update={"inhibitors": inhibitors})


def with_marked_spells(state: OverlayState, *timers: CooldownTimer) -> OverlayState:
    """The state with these spells marked."""
    return state.model_copy(update={"cooldowns": list(timers)})


def flash_of(champion_name: str, *, ready_at: float) -> CooldownTimer:
    return CooldownTimer(
        cooldown_id=f"{champion_name}:flash",
        champion_name=champion_name,
        spell="flash",
        spell_name="Flash",
        label="F",
        marked_at_game_time_seconds=345.0,
        ready_at_game_time_seconds=ready_at,
    )


async def test_two_or_more_ahead_one_box_counts_who_is_alive(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state_with_dead(
            allies_back_at={0: 371.0, 4: 383.0},
            enemies_back_at={1: 367.0, 2: 377.0, 3: 386.0, 4: 371.0},
        )
        # The engine's own count of the dead and its callout are in the state: both said the same
        # thing as the box, with two different times, and neither shows.
        doubled = state.model_copy(
            update={
                "numbers_window": NumbersWindow(
                    ally_dead_count=2,
                    enemy_dead_count=4,
                    ends_at_game_time_seconds=377.0,
                    enemies_back_at_game_time_seconds=[367.0, 371.0, 377.0, 386.0],
                ),
                "callouts": [
                    Callout(
                        callout_id="numbers_window:360",
                        kind="numbers_window",
                        text="4 enemies down for 0:12",
                        shown_until_game_time_seconds=372.0,
                    )
                ],
            }
        )
        await push_state(page, with_mid_inhibitor_down(doubled))
        for is_held in (False, True):
            await hold_details(page, is_held=is_held)
            # The mid inhibitor is the only one on this map, so it goes without its lane.
            assert await pill_texts(page) == [
                ["alive", "Alive 3 v 1 next back 0:07"],
                ["inhibitor", "Your inhib 2:32"],
            ]
            await expect(page.locator("#callouts .callout")).to_have_count(0)


@pytest.mark.parametrize(
    ("allies_back_at", "enemies_back_at"),
    [
        pytest.param({}, {}, id="everyone alive"),
        pytest.param({}, {0: 380.0}, id="one ahead"),
        pytest.param({0: 380.0}, {1: 380.0, 2: 380.0}, id="one ahead with one of yours down"),
        pytest.param({0: 380.0, 1: 380.0, 3: 380.0}, {}, id="alive and three behind"),
    ],
)
async def test_no_count_shows_when_less_than_two_ahead_or_alive_and_behind(
    tmp_path: Path, allies_back_at: dict[int, float], enemies_back_at: dict[int, float]
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state_with_dead(allies_back_at=allies_back_at, enemies_back_at=enemies_back_at)
        await push_state(page, state)
        for is_held in (False, True):
            await hold_details(page, is_held=is_held)
            assert await pill_texts(page) == []


async def test_a_lead_gone_within_three_seconds_never_opens_the_box(tmp_path: Path) -> None:
    # In the 38 recorded games of Mayhem a box at every lead of two flashed up for under two seconds
    # 2.7 times a game; opened only for a lead the respawns leave standing three seconds, once.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        enemies_back_at = {1: 362.5, 2: 380.0}
        await push_state(page, aram_state_with_dead(enemies_back_at=enemies_back_at))
        assert await pill_texts(page) == []
        # With your own dead back first the lead holds, so the box opens.
        await push_state(
            page,
            aram_state_with_dead(
                allies_back_at={0: 361.5},
                enemies_back_at={1: 362.5, 2: 380.0, 3: 381.0},
            ),
        )
        assert await pill_texts(page) == [["alive", "Alive 4 v 2 next back 0:03"]]


@pytest.mark.parametrize(
    ("enemy_back_at", "texts"),
    [(362.9, []), (363.2, [["alive", "Alive 5 v 3 next back 0:04"]])],
)
async def test_a_lead_opens_the_box_only_when_it_lasts_three_seconds(
    tmp_path: Path, enemy_back_at: float, texts: list[list[str]]
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, aram_state_with_dead(enemies_back_at={1: enemy_back_at, 2: 380.0}))
        assert await pill_texts(page) == texts


@pytest.mark.parametrize(
    ("your_return_at", "texts"),
    [(370.9, []), (369.8, [["return", "Back in 0:10 3 v 5"]])],
)
async def test_what_you_come_back_to_shows_in_the_last_ten_seconds(
    tmp_path: Path, your_return_at: float, texts: list[list[str]]
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        allies_back_at = {0: 390.0, 1: 390.0, 2: your_return_at}
        await push_state(page, aram_state_with_dead(allies_back_at=allies_back_at))
        assert await pill_texts(page) == texts


async def test_a_killed_player_who_still_acts_counts_as_down(tmp_path: Path) -> None:
    # Karthus, Sion and Kog'Maw act on for seconds after they are killed, and League calls them
    # alive meanwhile: the box opened with "5 v 3" and was gone when they fell down.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        own_side = aram_state_with_dead(
            allies_back_at={0: 390.0},
            enemies_back_at={1: 380.0, 2: 385.0},
            acting_on=frozenset({("ally", 0)}),
        )
        await push_state(page, own_side)
        assert await pill_texts(page) == []
        # One of theirs who acts on is down too, and is back when their timer says.
        their_side = aram_state_with_dead(
            enemies_back_at={1: 380.0, 2: 385.0}, acting_on=frozenset({("enemy", 1)})
        )
        await push_state(page, their_side)
        assert await pill_texts(page) == [["alive", "Alive 5 v 3 next back 0:20"]]
        await hold_details(page, is_held=True)
        assert (await enemy_row_texts(page))[1] == ["2", "Nunu & Willump", "0:20"]
        second_row = page.locator("#enemy-strip .enemy-row").nth(1)
        await expect(second_row).to_have_attribute("data-dead", "true")


async def test_what_you_come_back_to_counts_a_killed_player_who_still_acts_as_down(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        own_side = aram_state_with_dead(
            allies_back_at={0: 390.0, 1: 390.0, 2: 368.0}, acting_on=frozenset({("ally", 1)})
        )
        await push_state(page, own_side)
        assert await pill_texts(page) == [["return", "Back in 0:08 3 v 5"]]
        # 3 v 4 with theirs down: one behind, which is not worth a box.
        their_side = aram_state_with_dead(
            allies_back_at={0: 390.0, 1: 390.0, 2: 368.0},
            enemies_back_at={3: 395.0},
            acting_on=frozenset({("enemy", 3)}),
        )
        await push_state(page, their_side)
        assert await pill_texts(page) == []


async def test_a_marked_spell_that_is_ready_is_still_called_out_off_the_rift(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        ready = Callout(
            callout_id="cooldown_ready:Zed:flash",
            kind="cooldown_ready",
            text="Twisted Fate's Flash is up",
            shown_until_game_time_seconds=372.0,
        )
        await push_state(page, aram_state().model_copy(update={"callouts": [ready]}))
        await expect(page.locator("#callouts .callout")).to_have_text([ready.text])


async def test_the_count_of_enemies_down_is_spoken_though_it_does_not_show(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await page.evaluate(APP_VOICE_STAND_IN)
        enemies_down = Callout(
            callout_id="numbers_window:360",
            kind="numbers_window",
            text="2 enemies down for 0:12",
            shown_until_game_time_seconds=372.0,
        )
        state = aram_state(OverlayPreferences(speak_callouts=True))
        await push_state(page, state)
        await push_state(page, state.model_copy(update={"callouts": [enemies_down]}))
        await page.wait_for_function("window.spokenCallouts.length > 0")
        assert await page.evaluate("window.spokenCallouts") == [enemies_down.text]
        await expect(page.locator("#callouts .callout")).to_have_count(0)


async def test_an_open_box_stays_until_the_lead_is_gone(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        enemies_back_at = {1: 370.0, 2: 380.0}
        await push_state(page, aram_state_with_dead(enemies_back_at=enemies_back_at))
        assert await pill_texts(page) == [["alive", "Alive 5 v 3 next back 0:10"]]
        late = aram_state_with_dead(enemies_back_at=enemies_back_at, game_time_seconds=368.5)
        await push_state(page, late)
        assert await pill_texts(page) == [["alive", "Alive 5 v 3 next back 0:02"]]
        one_back = aram_state_with_dead(enemies_back_at={2: 380.0}, game_time_seconds=370.5)
        await push_state(page, one_back)
        assert await pill_texts(page) == []


@pytest.mark.parametrize(
    ("next_building", "nexus_turrets", "name", "mark"),
    [
        ("outer_turret", 2, "outer turret", "turret"),
        ("inhibitor_turret", 2, "inhib turret", "turret"),
        ("inhibitor", 2, "inhib", "crystal"),
        ("nexus_turret", 2, "nexus turrets", "turret"),
        ("nexus_turret", 1, "nexus turret", "turret"),
        ("nexus", 0, "nexus", "crystal"),
    ],
)
async def test_three_or_more_ahead_the_box_names_their_next_building(
    tmp_path: Path, next_building: NextBuilding, nexus_turrets: int, name: str, mark: str
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state_with_dead(
            allies_back_at={0: 390.0}, enemies_back_at={0: 372.0, 1: 380.0, 2: 381.0, 3: 382.0}
        )
        await push_state(page, with_bases(state, next_building, nexus_turrets))
        assert await pill_texts(page) == [["alive", f"Alive 4 v 1 next back 0:12 {name}"]]
        marks = page.locator("#objective-pills .pill-next .building-mark")
        await expect(marks).to_have_count(1)
        await expect(marks).to_have_attribute("data-building", mark)
        await expect(marks).to_be_visible()
        # As the owner chose it: set off by a line, in the color of what is up, its mark drawn.
        part = page.locator("#objective-pills .pill-next")
        await expect(part).to_have_css("color", "rgb(240, 199, 94)")
        await expect(part).to_have_css("border-left-width", "1px")
        await expect(marks).to_have_css("clip-path", re.compile("^polygon"))


@pytest.mark.parametrize(
    ("first_back_at", "is_named"), [(369.9, False), (370.0, True), (370.1, True)]
)
async def test_their_next_building_is_named_from_ten_seconds_on(
    tmp_path: Path,
    first_back_at: float,
    is_named: bool,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        # Asked of the rule itself, for the page's clock runs on before it draws.
        state = aram_state_with_dead(enemies_back_at={0: first_back_at, 1: 380.0, 2: 381.0})
        answer = await page.evaluate(
            """async (cards) =>
                (await import('/off_rift.js')).isNextBuildingNamed(cards, 360, false)""",
            state.model_dump(mode="json")["players"],
        )
        assert answer == is_named


@pytest.mark.parametrize(
    ("allies_back_at", "enemies_back_at", "has_bases", "text"),
    [
        pytest.param({}, {0: 380.0, 1: 381.0}, True, "Alive 5 v 3 next back 0:20", id="two ahead"),
        pytest.param(
            {},
            {0: 369.0, 1: 380.0, 2: 381.0},
            True,
            "Alive 5 v 2 next back 0:09",
            id="one of them back in under ten seconds",
        ),
        pytest.param(
            {2: 390.0},
            {0: 380.0, 1: 381.0, 2: 382.0, 3: 383.0},
            True,
            "Alive 4 v 1 next back 0:20",
            id="you are dead and can hit nothing",
        ),
        pytest.param(
            {},
            {0: 380.0, 1: 381.0, 2: 382.0},
            False,
            "Alive 5 v 2 next back 0:20",
            id="what stands is not known",
        ),
    ],
)
async def test_their_next_building_is_not_named(
    tmp_path: Path,
    allies_back_at: dict[int, float],
    enemies_back_at: dict[int, float],
    has_bases: bool,
    text: str,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state_with_dead(allies_back_at=allies_back_at, enemies_back_at=enemies_back_at)
        await push_state(page, with_bases(state) if has_bases else state)
        assert await pill_texts(page) == [["alive", text]]


async def test_in_a_game_of_five_against_two_nothing_is_named_before_one_of_them_is_down(
    tmp_path: Path,
) -> None:
    # A custom game: three ahead with everyone alive, which opens no box and must name nothing, or
    # the first death would open the box with a name under ten seconds from their return.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        for enemies_back_at, texts in (
            ({}, []),
            ({0: 368.0}, [["alive", "Alive 5 v 1 next back 0:08"]]),
        ):
            state = aram_state_with_dead(enemies_back_at=enemies_back_at)
            two_enemies = [
                *(card for card in state.players if card.side == "ally"),
                *[card for card in state.players if card.side == "enemy"][:2],
            ]
            uneven = state.model_copy(update={"players": two_enemies})
            await push_state(page, with_bases(uneven))
            assert await pill_texts(page) == texts


async def test_their_next_building_stays_until_you_are_no_longer_three_ahead(
    tmp_path: Path,
) -> None:
    # Gone with the last ten seconds, it would have shown for under two seconds 28 times in the 38
    # recorded games; staying, 11 times, and for 17 seconds at the median.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        enemies_back_at = {0: 372.0, 1: 374.0, 2: 375.0, 3: 390.0}
        opened = aram_state_with_dead(enemies_back_at=enemies_back_at)
        await push_state(page, with_bases(opened))
        assert await pill_texts(page) == [["alive", "Alive 5 v 1 next back 0:12 outer turret"]]
        late = aram_state_with_dead(enemies_back_at=enemies_back_at, game_time_seconds=369.5)
        await push_state(page, with_bases(late, "inhibitor_turret"))
        assert await pill_texts(page) == [["alive", "Alive 5 v 1 next back 0:03 inhib turret"]]
        one_back = aram_state_with_dead(
            enemies_back_at={1: 374.0, 2: 375.0, 3: 390.0}, game_time_seconds=372.5
        )
        await push_state(page, with_bases(one_back, "inhibitor_turret"))
        assert await pill_texts(page) == [["alive", "Alive 5 v 2 next back 0:02 inhib turret"]]
        two_ahead = aram_state_with_dead(
            enemies_back_at={2: 384.0, 3: 390.0}, game_time_seconds=373.0
        )
        await push_state(page, with_bases(two_ahead, "inhibitor_turret"))
        assert await pill_texts(page) == [["alive", "Alive 5 v 3 next back 0:11"]]
        # It is a new moment, and needs its ten seconds again.
        three_ahead_again = aram_state_with_dead(
            enemies_back_at={1: 382.0, 2: 384.0, 3: 390.0}, game_time_seconds=375.0
        )
        await push_state(page, with_bases(three_ahead_again, "inhibitor_turret"))
        assert await pill_texts(page) == [["alive", "Alive 5 v 2 next back 0:07"]]


@pytest.mark.parametrize(
    ("allies_dead_with_you", "text"),
    [
        pytest.param({}, "Alive 5 v 1 next back 0:07 outer turret", id="still three ahead"),
        pytest.param({0: 372.0, 1: 372.0}, "Alive 5 v 1 next back 0:07", id="lead lost meanwhile"),
    ],
)
async def test_a_building_named_before_your_death_is_named_after_it_if_the_lead_held(
    tmp_path: Path, allies_dead_with_you: dict[int, float], text: str
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        enemies_back_at = {0: 380.0, 1: 381.0, 2: 382.0, 3: 383.0}
        opened = aram_state_with_dead(enemies_back_at=enemies_back_at)
        await push_state(page, with_bases(opened))
        assert await pill_texts(page) == [["alive", "Alive 5 v 1 next back 0:20 outer turret"]]
        you_dead = aram_state_with_dead(
            allies_back_at={2: 373.0, **allies_dead_with_you},
            enemies_back_at=enemies_back_at,
            game_time_seconds=361.0,
        )
        await push_state(page, with_bases(you_dead))
        await expect(page.locator(".pill-next")).to_have_count(0)
        you_back = aram_state_with_dead(enemies_back_at=enemies_back_at, game_time_seconds=373.5)
        await push_state(page, with_bases(you_back))
        assert await pill_texts(page) == [["alive", text]]


@pytest.mark.parametrize(
    ("enemy_standing", "ally_standing", "texts", "marks"),
    [
        (2, 1, ["Enemy inhib 3:15", "Your inhib 2:32"], [[True, True], [True, False]]),
        (1, 2, ["Enemy inhib 3:15", "Your inhib 2:32"], [[True, False], [True, True]]),
        (0, 1, ["Nexus open 3:15", "Your inhib 2:32"], [[], [True, False]]),
        (2, 0, ["Enemy inhib 3:15", "Your nexus open 2:32"], [[True, True], []]),
    ],
)
async def test_an_inhibitors_pill_says_what_guards_the_nexus(
    tmp_path: Path,
    enemy_standing: int,
    ally_standing: int,
    texts: list[str],
    marks: list[list[bool]],
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = with_bases(
            with_both_inhibitors_down(aram_state()),
            enemy_nexus_turrets=enemy_standing,
            ally_nexus_turrets=ally_standing,
        )
        await push_state(page, state)
        assert await pill_texts(page) == [["inhibitor", text] for text in texts]
        assert await page.evaluate(NEXUS_TURRETS) == marks
        # One that fell is dark: drawn like the other, it would say that it stands.
        for is_standing, opacity in ((True, "1"), (False, "0.25")):
            drawn = page.locator(f'.building-mark[data-standing="{str(is_standing).lower()}"]')
            for place in range(sum(pill.count(is_standing) for pill in marks)):
                await expect(drawn.nth(place)).to_have_css("opacity", opacity)
        # A screen reader is told what the drawing says.
        for standing in {enemy_standing, ally_standing} - {0}:
            drawing = page.get_by_role("img", name=f"{standing} of 2 nexus turrets standing")
            await expect(drawing).to_have_count(1)


async def test_with_the_bases_unknown_an_inhibitors_pill_is_as_it_was(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, with_both_inhibitors_down(aram_state()))
        assert await pill_texts(page) == [
            ["inhibitor", "Enemy inhib 3:15"],
            ["inhibitor", "Your inhib 2:32"],
        ]
        assert await page.evaluate(NEXUS_TURRETS) == [[], []]


async def test_with_both_inhibitors_up_an_open_nexus_says_nothing(tmp_path: Path) -> None:
    # The nexus turrets stay down, but the nexus is out of reach while its inhibitor stands.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, with_bases(aram_state(), "inhibitor", 0, 0))
        assert await pill_texts(page) == []


@pytest.mark.parametrize("device_scale_factor", [1, 2])
async def test_the_fullest_strip_off_the_rift_fits_and_its_marks_make_no_pill_taller(
    tmp_path: Path, device_scale_factor: int
) -> None:
    # At a Mac's scale of 2 the text's baseline lies lower, and marks on it made the pill taller.
    async with open_pushed_page(tmp_path, 1280, 720, device_scale_factor=device_scale_factor) as (
        page,
        _engine,
    ):
        dead = aram_state_with_dead(
            allies_back_at={0: 390.0}, enemies_back_at={0: 372.0, 1: 380.0, 2: 381.0, 3: 382.0}
        )
        without_bases = with_both_inhibitors_down(dead)
        pill_heights = """() => [...document.querySelectorAll('#objective-pills .pill')].map(
            (pill) => pill.getBoundingClientRect().height)"""
        await push_state(page, without_bases)
        heights_before = await page.evaluate(pill_heights)
        await push_state(page, with_bases(without_bases, "nexus_turret"))
        assert len(await pill_texts(page)) == 3
        assert await page.evaluate(pill_heights) == heights_before
        box = await page.locator("#objective-pills").bounding_box()
        assert box is not None
        assert box["x"] >= 8
        assert box["x"] + box["width"] <= 1280 - 8


async def test_while_dead_the_box_says_what_you_come_back_to(tmp_path: Path) -> None:
    # You are back in 6 seconds with one of your team alive by then, against all five.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state_with_dead(
            allies_back_at={0: 370.0, 1: 372.0, 2: 366.0, 3: 374.0}, enemies_back_at={4: 365.0}
        )
        await push_state(page, state)
        assert await pill_texts(page) == [["return", "Back in 0:06 2 v 5"]]
        # An ally back half a second after you comes back with you: counted at your own instant, the
        # box said "1 v 5" where the next second was a 2 v 5 (a recorded game, at 5:23).
        together = aram_state_with_dead(
            allies_back_at={0: 366.5, 1: 372.0, 2: 366.0, 3: 374.0}, enemies_back_at={4: 365.0}
        )
        await push_state(page, together)
        assert await pill_texts(page) == [["return", "Back in 0:06 3 v 5"]]
        # Red, as danger is on the overlay.
        count = page.locator("#objective-pills .pill-count")
        await expect(count).to_have_css("color", "rgb(255, 122, 107)")


@pytest.mark.parametrize(
    ("allies_back_at", "enemies_back_at"),
    [
        # Who is still down then counts as down: 2 v 5 now, 5 v 5 at your return.
        pytest.param({0: 365.0, 1: 363.0, 2: 366.0}, {}, id="your team is back before you"),
        pytest.param({0: 380.0, 2: 366.0}, {}, id="one behind at your return"),
        pytest.param({0: 390.0, 1: 390.0, 2: 375.0}, {}, id="more than ten seconds to go"),
    ],
)
async def test_while_dead_nothing_shows_for_an_even_or_far_return(
    tmp_path: Path, allies_back_at: dict[int, float], enemies_back_at: dict[int, float]
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state_with_dead(allies_back_at=allies_back_at, enemies_back_at=enemies_back_at)
        await push_state(page, state)
        assert await pill_texts(page) == []


async def test_in_a_game_of_more_than_two_teams_no_count_shows(tmp_path: Path) -> None:
    # Arena lists eight teams of two: "yours against the rest" says nothing there.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state_with_dead(
            allies_back_at={2: 365.0, 3: 380.0, 4: 380.0}, enemies_back_at={1: 380.0, 2: 380.0}
        )
        extra_enemies = [
            card.model_copy(update={"champion_name": f"{card.champion_name} again"})
            for card in state.players
            if card.side == "enemy"
        ]
        crowd = state.model_copy(update={"players": [*state.players, *extra_enemies]})
        await push_state(page, crowd)
        assert await pill_texts(page) == []


async def test_at_a_glance_the_enemy_strip_is_empty_until_a_spell_is_marked(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state_with_dead(enemies_back_at={0: 375.0})
        await push_state(page, state)
        strip = page.locator("#enemy-strip")
        await expect(strip).to_be_hidden()
        # Marked with ⌃⌥3 and ⌃⌥F: their number, their name and the time left, and no one else.
        twisted_fate_flash = flash_of("Twisted Fate", ready_at=521.0)
        await push_state(page, with_marked_spells(state, twisted_fate_flash))
        await expect(strip).to_be_visible()
        assert await enemy_row_texts(page) == [["3", "Twisted Fate", "F 2:41"]]
        # Ready again, it is gone.
        await push_state(page, with_marked_spells(state, flash_of("Twisted Fate", ready_at=359.0)))
        await expect(strip).to_be_hidden()


async def test_while_tab_is_held_the_strip_numbers_the_enemies_and_says_who_is_back_when(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = with_marked_spells(
            aram_state_with_dead(enemies_back_at={1: 366.0, 2: 376.0}),
            flash_of("Nunu & Willump", ready_at=400.0),
        )
        await push_state(page, state)
        await hold_details(page, is_held=True)
        # No item gold, no lead in it, no level, no R: on this map they misled or said nothing.
        assert await enemy_row_texts(page) == [
            ["1", "Aurelion Sol"],
            ["2", "Nunu & Willump", "F 0:40", "0:06"],
            ["3", "Twisted Fate", "0:16"],
            ["4", "Miss Fortune"],
            ["5", "Renata Glasc"],
        ]
        await expect(page.locator("#enemy-strip .items")).to_have_count(0)
        # Dead: muted, not struck through, and the time in plain white.
        dead_name = page.locator("#enemy-strip .enemy-row").nth(1).locator(".enemy-name")
        await expect(dead_name).to_have_css("text-decoration-line", "none")
        await expect(dead_name).to_have_css("color", "rgb(185, 179, 163)")
        respawn = page.locator("#enemy-strip .enemy-row").nth(1).locator(".enemy-respawn")
        await expect(respawn).to_have_css("color", "rgb(243, 239, 228)")


async def test_detailed_enemy_rows_still_shows_what_it_adds_off_the_rift(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state(OverlayPreferences(detailed_enemy_rows=True))
        cards = [
            card.model_copy(update={"combat_stats": worst_case_state().players[5].combat_stats})
            for card in state.players
        ]
        assert cards[5].combat_stats is not None
        await push_state(page, state.model_copy(update={"players": cards}))
        await hold_details(page, is_held=True)
        await expect(page.locator("#enemy-strip .enemy-stats")).to_have_count(5)
        # But no rank: it is of the Rift.
        await expect(page.locator("#enemy-strip .enemy-intel")).to_have_count(0)


async def test_the_spell_buttons_stand_under_each_living_enemy_off_the_rift_too(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state_with_dead(enemies_back_at={1: 366.0})
        clickable = state.model_copy(update={"preferences": OverlayPreferences(click_to_mark=True)})
        await push_state(page, clickable)
        await expect(page.locator(".mark-button")).to_have_count(0)
        await hold_details(page, is_held=True)
        rows = page.locator("#enemy-strip .enemy-row")
        await expect(rows.nth(0).locator(".mark-button")).to_have_count(3)
        await expect(rows.nth(1).locator(".mark-button")).to_have_count(0)


async def test_the_fight_chance_off_the_rift_leaves_their_damage_to_the_you_panel(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        fight = FightEstimate(
            ally_chance=0.71,
            ally_fighters=5,
            enemy_fighters=4,
            ally_physical_share=0.5,
            enemy_physical_share=0.7,
        )
        await push_state(page, aram_state().model_copy(update={"fight": fight}))
        await hold_details(page, is_held=True)
        await expect(page.locator("#enemy-strip .fight-chance")).to_have_text(
            re.compile(r"^Fight now\s*~71% 5v4$")
        )


@pytest.mark.parametrize(
    ("enemy_physical_share", "line"),
    [
        (0.71, "71% of their damage is physical"),
        (0.28, "72% of their damage is magic"),
        (None, None),
    ],
)
async def test_off_the_rift_the_you_panel_says_what_their_damage_is(
    tmp_path: Path, enemy_physical_share: float | None, line: str | None
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        you = YouPanel(
            defenses=[
                DefenseValue(stat="armor", effective_health_per_hundred_gold=120.0),
                DefenseValue(stat="health", effective_health_per_hundred_gold=100.0),
            ],
            enemy_physical_share=enemy_physical_share,
            unspent_gold=900,
            holding_gold_seconds=None,
            creep_score_per_minute=4.0,
            usual_creep_score_per_minute=None,
        )
        await push_state(page, aram_state().model_copy(update={"you": you}))
        panel = page.locator("#you-panel")
        await expect(panel).to_be_hidden()
        await hold_details(page, is_held=True)
        if line is None:
            await expect(panel).to_be_hidden()
        else:
            await expect(panel).to_have_text(line)


# Each line of the overview, a heading or a player, a word or a number a part.
OVERVIEW_LINES: Final = """() => [...document.querySelectorAll(
    '#overview .overview-heading, #overview .overview-row')].map((line) =>
    [...line.children].map((part) => part.textContent))"""


async def test_while_tab_is_held_the_overview_shows_each_players_wins_in_this_mode(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state()
        cards = [
            card.model_copy(update={"is_friend": card.champion_name == "Nunu & Willump"})
            for card in state.players
        ]
        await push_state(page, state.model_copy(update={"players": cards}))
        await expect(page.locator("#overview")).to_be_hidden()
        await hold_details(page, is_held=True)
        await expect(page.locator("#overview .overview-row")).to_have_count(10)
        # Blank for who has no games in this mode that the app knows of. No Rift rank or record,
        # no level and no item gold.
        assert await page.evaluate(OVERVIEW_LINES) == [
            ["Your team", "Won in this mode"],
            ["Garen", "12 of 21"],
            ["Lee Sin", "9 of 19"],
            ["Ahri (you)", "11 of 20"],
            ["Jinx", "1 of 3"],
            ["Thresh", ""],
            ["Enemy team"],
            ["Aurelion Sol", "6 of 20"],
            ["Nunu & Willump \u2605", "10 of 17"],
            ["Twisted Fate", "14 of 21"],
            ["Miss Fortune", "8 of 16"],
            ["Renata Glasc", "7 of 12"],
        ]


async def test_off_the_rift_with_nobodys_record_known_the_overview_stays_away(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = aram_state()
        cards = [card.model_copy(update={"queue_record": None}) for card in state.players]
        await push_state(page, state.model_copy(update={"players": cards}))
        await hold_details(page, is_held=True)
        await expect(page.locator("#enemy-strip .enemy-row")).to_have_count(5)
        await expect(page.locator("#overview")).to_be_hidden()
