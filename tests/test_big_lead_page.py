"""What the box of who is alive says of a big lead, off the Rift: "Time for" and "Time's up".

The owner chose the words and the look on 2027-01-02 ("Build the fact wording with the card"), and
the moments are those measured over their 76 games of ARAM: Mayhem (docs/log.md, that day).

"Time for" a building shows when none of them can be there in time: until the third enemy is back
there are at least the seconds the building took in those games. "Time's up" shows after a lead of
three or more, from five seconds before both teams are even until six seconds after.

Most tests ask the page's rules for a list of moments: pushed to the page itself, whose clock runs
on, a moment cannot be told to a tenth of a second.
"""

from pathlib import Path
from typing import Final

import pytest
from playwright.async_api import Page, expect

from leagueasymode.overlay_state import InhibitorTimer, OverlayState
from pushed_states import (
    NextBuilding,
    aram_state_with_dead,
    open_pushed_page,
    pill_texts,
    push_state,
    with_bases,
)

pytestmark = pytest.mark.browser

# What the box's right end says at each moment, one after the other; null when it says nothing.
SAID_AT_EACH_MOMENT: Final = """async (moments) => {
    const { NO_LEAD, followLead, leadCall, leadCallElement } = await import('/big_lead.js');
    let lead = NO_LEAD;
    return moments.map((state) => {
        const moment = {
            players: state.players,
            bases: state.howling_abyss_bases,
            inhibitors: state.inhibitors,
            gameTimeSeconds: state.game_time_seconds,
        };
        lead = followLead(lead, moment);
        const call = leadCall(lead, moment);
        return call === null ? null : leadCallElement(call).textContent;
    });
}"""
TIMES_UP: Final = "Time\u2019s up"
# Five of them dead, the third back 21 seconds on: time for the outer turret.
ACE: Final = {0: 375.0, 1: 378.0, 2: 381.0, 3: 390.0, 4: 395.0}
# Three of them dead, all back 20 seconds on.
THREE_DOWN: Final = {0: 380.0, 1: 380.0, 2: 380.0}


async def said_at(page: Page, *moments: OverlayState) -> list[str | None]:
    answers: list[str | None] = await page.evaluate(
        SAID_AT_EACH_MOMENT, [moment.model_dump(mode="json") for moment in moments]
    )
    return answers


def moment(
    game_time_seconds: float,
    enemies_back_at: dict[int, float],
    allies_back_at: dict[int, float] | None = None,
    *,
    enemy_next: NextBuilding = "outer_turret",
    nexus_turrets: int = 2,
    inhibitor_back_at: float | None = None,
) -> OverlayState:
    """One moment of a game: those whose return is over are alive again."""
    still_down_by_side = [
        {slot: back_at for slot, back_at in back_at_by_slot.items() if back_at > game_time_seconds}
        for back_at_by_slot in (allies_back_at or {}, enemies_back_at)
    ]
    state = aram_state_with_dead(
        allies_back_at=still_down_by_side[0],
        enemies_back_at=still_down_by_side[1],
        game_time_seconds=game_time_seconds,
    )
    inhibitors = (
        []
        if inhibitor_back_at is None
        else [
            InhibitorTimer(
                side="enemy",
                lane="mid",
                respawns_at_game_time_seconds=inhibitor_back_at,
                is_rule_verified=True,
            )
        ]
    )
    return with_bases(state, enemy_next, nexus_turrets).model_copy(
        update={"inhibitors": inhibitors}
    )


def without_enemies(state: OverlayState, *slots: int) -> OverlayState:
    """The state of a custom game, in which their team is short of these."""
    enemies = [card for card in state.players if card.side == "enemy"]
    left_out = [enemies[slot] for slot in slots]
    return state.model_copy(
        update={"players": [card for card in state.players if card not in left_out]}
    )


@pytest.mark.parametrize(
    ("enemy_next", "nexus_turrets", "seconds_needed", "name"),
    [
        ("outer_turret", 2, 20.0, "outer turret"),
        ("inhibitor_turret", 2, 20.0, "inhib turret"),
        ("inhibitor", 2, 5.0, "inhib"),
        ("nexus_turret", 2, 15.0, "nexus turrets"),
        ("nexus_turret", 1, 15.0, "nexus turret"),
        ("nexus", 0, 5.0, "nexus"),
    ],
)
async def test_with_all_of_them_dead_it_is_time_for_a_building_that_can_fall_before_three_are_back(
    tmp_path: Path,
    enemy_next: NextBuilding,
    nexus_turrets: int,
    seconds_needed: float,
    name: str,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        for third_back_in, text in (
            (seconds_needed, f"Time for {name}"),
            # Then only the name, or nothing when the first of them is back within ten seconds.
            (seconds_needed - 0.1, name if seconds_needed > 10 else None),
        ):
            first_back_at = 360.0 + min(third_back_in - 0.1, 12.0)
            enemies_back_at = {
                0: first_back_at,
                1: first_back_at,
                2: 360.0 + third_back_in,
                3: 385.0,
                4: 386.0,
            }
            state = moment(
                360.0, enemies_back_at, enemy_next=enemy_next, nexus_turrets=nexus_turrets
            )
            assert await said_at(page, state) == [text]


@pytest.mark.parametrize(
    ("enemy_next", "text"),
    [
        # Nobody clears a wave behind the inhibitor turret; before any other, one who is up does.
        ("inhibitor", "Time for inhib"),
        ("outer_turret", "outer turret"),
        ("inhibitor_turret", "inhib turret"),
        ("nexus_turret", "nexus turrets"),
        ("nexus", "nexus"),
    ],
)
async def test_with_some_of_them_up_it_is_time_for_the_inhibitor_alone(
    tmp_path: Path, enemy_next: NextBuilding, text: str
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        enemies_back_at = {0: 385.0, 1: 386.0, 2: 387.0, 3: 388.0}
        assert await said_at(page, moment(360.0, enemies_back_at, enemy_next=enemy_next)) == [text]


@pytest.mark.parametrize(
    ("allies_back_at", "enemies_back_at", "enemy_next", "text"),
    [
        pytest.param(
            {},
            {0: 366.0, 1: 366.0, 2: 368.0},
            "inhibitor",
            "Time for inhib",
            id="three ahead, the first back too soon for the name alone",
        ),
        pytest.param(
            {}, {0: 385.0, 1: 386.0}, "inhibitor", None, id="two ahead with some of them up"
        ),
        pytest.param(
            {0: 400.0, 1: 400.0, 3: 400.0},
            ACE,
            "outer_turret",
            "Time for outer turret",
            id="two of you and none of them",
        ),
        pytest.param(
            {0: 400.0, 1: 400.0, 3: 400.0, 4: 400.0}, ACE, "outer_turret", None, id="you alone"
        ),
        pytest.param({2: 400.0}, ACE, "outer_turret", None, id="you are dead"),
        pytest.param(
            {},
            {0: 364.0, 1: 364.5, 2: 365.0},
            "inhibitor",
            None,
            id="both teams even in five seconds",
        ),
        pytest.param({}, {}, "inhibitor", None, id="everyone alive"),
    ],
)
async def test_it_is_time_for_a_building_only_with_the_lead_and_the_seconds_for_it(
    tmp_path: Path,
    allies_back_at: dict[int, float],
    enemies_back_at: dict[int, float],
    enemy_next: NextBuilding,
    text: str | None,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = moment(360.0, enemies_back_at, allies_back_at, enemy_next=enemy_next)
        assert await said_at(page, state) == [text]


async def test_time_for_a_building_stays_until_five_seconds_before_both_teams_are_even(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        moments = [moment(seconds, ACE) for seconds in (360.0, 376.0, 382.0, 389.9, 390.0, 395.0)]
        assert await said_at(page, *moments) == [
            "Time for outer turret",
            "Time for outer turret",
            "Time for outer turret",
            "Time for outer turret",
            TIMES_UP,
            TIMES_UP,
        ]


async def test_once_the_building_falls_the_next_one_needs_its_own_seconds(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        assert await said_at(
            page,
            moment(360.0, ACE, enemy_next="inhibitor_turret"),
            # Twelve seconds to the third of them: enough for the inhibitor.
            moment(369.0, ACE, enemy_next="inhibitor"),
            # And then not for the nexus turrets, whose name the box still has.
            moment(371.0, ACE, enemy_next="nexus_turret"),
        ) == ["Time for inhib turret", "Time for inhib", "nexus turrets"]


async def test_each_of_the_two_nexus_turrets_needs_its_own_seconds(tmp_path: Path) -> None:
    # In six of six recorded games "Time for nexus turrets" went on for the second one, with too
    # little time left for it.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        for second_falls_to, text in ((366.0, "Time for nexus turret"), (366.1, "nexus turret")):
            assert await said_at(
                page,
                moment(360.0, ACE, enemy_next="nexus_turret"),
                moment(second_falls_to, ACE, enemy_next="nexus_turret", nexus_turrets=1),
            ) == ["Time for nexus turrets", text]


@pytest.mark.parametrize(
    ("enemy_next", "nexus_turrets", "seconds_needed", "name"),
    [("nexus_turret", 2, 15.0, "nexus turrets"), ("nexus", 0, 5.0, "nexus")],
)
async def test_behind_the_inhibitor_there_is_time_only_while_it_is_down(
    tmp_path: Path, enemy_next: NextBuilding, nexus_turrets: int, seconds_needed: float, name: str
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        for inhibitor_back_in, text in (
            (seconds_needed, f"Time for {name}"),
            (seconds_needed - 0.1, name),
        ):
            state = moment(
                360.0,
                ACE,
                enemy_next=enemy_next,
                nexus_turrets=nexus_turrets,
                inhibitor_back_at=360.0 + inhibitor_back_in,
            )
            assert await said_at(page, state) == [text]


async def test_when_your_own_inhibitor_is_back_says_nothing_of_theirs(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        state = moment(360.0, ACE, enemy_next="nexus_turret", inhibitor_back_at=500.0)
        yours = state.inhibitors[0].model_copy(
            update={"side": "ally", "respawns_at_game_time_seconds": 362.0}
        )
        both_down = state.model_copy(update={"inhibitors": [yours, *state.inhibitors]})
        assert await said_at(page, both_down) == ["Time for nexus turrets"]


async def test_time_is_up_from_five_seconds_before_even_to_six_after(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        moments = [
            moment(seconds, THREE_DOWN) for seconds in (360.0, 374.9, 375.0, 380.0, 386.0, 386.1)
        ]
        assert await said_at(page, *moments) == [
            "outer turret",
            "outer turret",
            TIMES_UP,
            TIMES_UP,
            TIMES_UP,
            None,
        ]


@pytest.mark.parametrize(("ally_back_at", "even_at"), [(390.0, 382.0), (376.0, 383.0)])
async def test_your_own_returns_count_toward_when_both_teams_are_even(
    tmp_path: Path, ally_back_at: float, even_at: float
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        enemies_back_at = {0: 372.0, 1: 373.0, 2: 382.0, 3: 383.0}
        moments = [
            moment(seconds, enemies_back_at, {0: ally_back_at})
            for seconds in (360.0, even_at - 5.1, even_at - 4.9)
        ]
        assert await said_at(page, *moments) == ["outer turret", None, TIMES_UP]


async def test_time_is_up_at_once_when_your_team_loses_the_lead_to_deaths(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        three_fell = {0: 390.0, 1: 391.0, 3: 392.0}
        assert await said_at(
            page,
            moment(360.0, THREE_DOWN),
            moment(364.0, THREE_DOWN, three_fell),
            moment(370.0, THREE_DOWN, three_fell),
            moment(370.1, THREE_DOWN, three_fell),
        ) == ["outer turret", TIMES_UP, TIMES_UP, None]


async def test_once_both_teams_are_even_six_seconds_are_left_whatever_comes_after(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        # Said at 376 for an even at 380, and then three of yours die: even at 377 already.
        three_fell = {0: 410.0, 1: 411.0, 3: 412.0}
        assert await said_at(
            page,
            moment(360.0, THREE_DOWN),
            moment(376.0, THREE_DOWN),
            moment(377.0, THREE_DOWN, three_fell),
            moment(383.0, THREE_DOWN, three_fell),
            moment(383.1, THREE_DOWN, three_fell),
        ) == ["outer turret", TIMES_UP, TIMES_UP, TIMES_UP, None]
        # Even at 380; one of yours is back at 385.5, which is a lead of one until 393.
        enemies_back_at, allies_back_at = {**THREE_DOWN, 3: 393.0}, {0: 385.5}
        assert await said_at(
            page,
            *(
                moment(seconds, enemies_back_at, allies_back_at)
                for seconds in (360.0, 376.0, 385.6, 386.0, 386.1, 392.0)
            ),
        ) == ["outer turret", TIMES_UP, TIMES_UP, TIMES_UP, None, None]


@pytest.mark.parametrize(
    ("last_moment", "last_text"),
    [
        pytest.param(moment(360.0, THREE_DOWN), "outer turret", id="in a big lead"),
        pytest.param(
            moment(377.0, THREE_DOWN, enemy_next="nexus", nexus_turrets=0),
            "nexus",
            id="at the last",
        ),
    ],
)
async def test_a_lead_a_game_ended_in_is_none_of_the_next_games(
    tmp_path: Path, last_moment: OverlayState, last_text: str
) -> None:
    # The app keeps the page from one game to the next, and most games end in such a lead.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, moment(360.0, THREE_DOWN))
        await push_state(page, last_moment)
        await expect(page.locator(".pill-next")).to_have_text(last_text)
        await push_state(page, last_moment.model_copy(update={"is_game_running": False}))
        assert await pill_texts(page) == []
        for seconds in (1.0, 5.0, 60.0):
            await push_state(page, moment(seconds, {}))
            assert await pill_texts(page) == []


async def test_a_new_games_short_lead_is_not_told_for_the_last_games_count(tmp_path: Path) -> None:
    # A count that shows stays for a lead's last three seconds, and a new one has to last longer.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        last_moment = moment(360.0, THREE_DOWN)
        await push_state(page, last_moment)
        await expect(page.locator(".pill")).to_have_count(1)
        await push_state(page, last_moment.model_copy(update={"is_game_running": False}))
        assert await pill_texts(page) == []
        await push_state(page, moment(60.0, {0: 62.5, 1: 62.5}))
        assert await pill_texts(page) == []


async def test_a_lead_lost_while_you_were_dead_is_over(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        # Two against two at 365. At 374 your team is three ahead again, for six seconds.
        you_and_two = {1: 373.0, 2: 373.0, 3: 373.0}
        for allies_back_at, last_text in (({2: 373.0}, TIMES_UP), (you_and_two, None)):
            assert await said_at(
                page,
                *(
                    moment(seconds, THREE_DOWN, {} if seconds < 365.0 else allies_back_at)
                    for seconds in (360.0, 365.0, 374.0, 376.0)
                ),
            ) == ["outer turret", None, None, last_text]


async def test_time_is_up_is_taken_back_when_you_die_or_more_of_them_do(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        opened = moment(360.0, THREE_DOWN)
        warned = moment(376.0, THREE_DOWN)
        assert await said_at(page, opened, warned, moment(377.0, THREE_DOWN, {2: 400.0})) == [
            "outer turret",
            TIMES_UP,
            None,
        ]
        # Even again in eight seconds it stays; in more the lead is a new one.
        for even_again_at, is_still_up in ((385.0, True), (385.1, False)):
            moved = moment(377.0, {0: 385.0, 1: 385.0, 2: 385.0, 3: even_again_at})
            assert ((await said_at(page, opened, warned, moved))[2] == TIMES_UP) is is_still_up
        much_later = {0: 400.0, 1: 400.0, 2: 400.0, 3: 401.0}
        assert await said_at(
            page, opened, warned, moment(377.0, much_later), moment(396.5, much_later)
        ) == ["outer turret", TIMES_UP, "outer turret", TIMES_UP]


@pytest.mark.parametrize(
    ("allies_back_at", "enemies_back_at"),
    [
        pytest.param({}, {0: 380.0, 1: 380.0}, id="a lead of two"),
        pytest.param(
            {2: 372.0}, THREE_DOWN | {3: 380.0}, id="you came back with too little time for it"
        ),
    ],
)
async def test_time_is_never_up_without_a_big_lead_before_it(
    tmp_path: Path, allies_back_at: dict[int, float], enemies_back_at: dict[int, float]
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        moments = [
            moment(seconds, enemies_back_at, allies_back_at)
            for seconds in (360.0, 373.0, 376.0, 380.0, 384.0)
        ]
        assert await said_at(page, *moments) == [None] * 5


async def test_time_is_up_once_for_each_lead(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        # Even at 380 and six seconds on; then one and then another of them falls again.
        one_down = {0: 395.0}
        assert await said_at(
            page,
            moment(360.0, THREE_DOWN),
            moment(376.0, THREE_DOWN),
            moment(387.0, {}),
            moment(388.0, one_down),
            moment(391.0, one_down),
        ) == ["outer turret", TIMES_UP, None, None, None]


@pytest.mark.parametrize(
    ("enemy_next", "nexus_turrets", "has_time_up"),
    [
        ("outer_turret", 2, True),
        ("nexus_turret", 2, True),
        # There 7 of the 19 moments in those games won the game within thirty seconds.
        ("nexus_turret", 1, False),
        ("nexus", 0, False),
    ],
)
async def test_time_is_not_up_at_the_last_of_their_base(
    tmp_path: Path, enemy_next: NextBuilding, nexus_turrets: int, *, has_time_up: bool
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        opened, late, after = [
            moment(seconds, THREE_DOWN, enemy_next=enemy_next, nexus_turrets=nexus_turrets)
            for seconds in (360.0, 376.0, 381.0)
        ]
        said = await said_at(page, opened, late, after)
        assert (said[1] == TIMES_UP, said[2] == TIMES_UP) == (has_time_up, has_time_up)


async def test_with_what_stands_not_known_a_big_lead_is_told_by_its_count_alone(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        moments = [
            moment(seconds, ACE).model_copy(update={"howling_abyss_bases": []})
            for seconds in (360.0, 391.0)
        ]
        assert await said_at(page, *moments) == [None, None]


async def test_a_lead_over_a_smaller_team_never_runs_out(tmp_path: Path) -> None:
    # A custom game of five against four: with all of them back you are still one ahead.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        moments = [without_enemies(moment(seconds, ACE), 4) for seconds in (360.0, 389.0, 391.0)]
        assert await said_at(page, *moments) == [
            "Time for outer turret",
            "Time for outer turret",
            None,
        ]
        await push_state(page, moments[0])
        assert await pill_texts(page) == [
            ["alive", "Alive 5 v 0 next back 0:15 Time for outer turret"]
        ]


@pytest.mark.parametrize(
    ("absent_enemies", "allies_back_at", "text"),
    [
        pytest.param((4,), {}, "outer turret", id="five against four"),
        # And while you are dead, which the box keeps a lead for otherwise.
        pytest.param((3, 4), {2: 400.0}, "Time for outer turret", id="five against three"),
    ],
)
async def test_a_lead_over_a_smaller_team_is_over_once_they_are_all_back(
    tmp_path: Path, absent_enemies: tuple[int, ...], allies_back_at: dict[int, float], text: str
) -> None:
    # Much later both sides lose some, and the box said that the time was up for a lead of minutes
    # ago.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        moments = [
            moment(360.0, THREE_DOWN),
            moment(381.0, THREE_DOWN, allies_back_at),
            moment(500.0, {1: 504.0}, {0: 520.0, 1: 520.0}),
        ]
        assert await said_at(
            page, *(without_enemies(state, *absent_enemies) for state in moments)
        ) == [text, None, None]


async def test_the_box_says_how_long_the_lead_lasts_and_what_there_is_time_for(
    tmp_path: Path,
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        badge = page.locator("#objective-pills .pill-next")
        await push_state(page, moment(360.0, ACE))
        assert await pill_texts(page) == [
            ["alive", "Alive 5 v 0 even in 0:35 Time for outer turret"]
        ]
        # Dark on the green of an advantage, and filled: the one thing here to act on.
        await expect(badge).to_have_css("background-color", "rgb(126, 224, 138)")
        await expect(badge).to_have_css("color", "rgb(13, 26, 16)")
        await expect(badge.locator(".building-mark")).to_have_attribute("data-building", "turret")
        await push_state(page, moment(391.5, ACE))
        # Under two ahead the box would be gone; it stays for what it says now.
        assert await pill_texts(page) == [["alive", f"Alive 5 v 4 even in 0:04 {TIMES_UP}"]]
        await expect(badge).to_have_css("background-color", "rgb(255, 122, 107)")
        await expect(badge).to_have_css("color", "rgb(36, 9, 10)")
        await push_state(page, moment(396.0, ACE))
        # Even, or behind: there is no time left to count.
        assert await pill_texts(page) == [["alive", f"Alive 5 v 5 {TIMES_UP}"]]
        await push_state(page, moment(401.5, ACE))
        assert await pill_texts(page) == []


async def test_dead_you_read_what_you_come_back_to_and_not_that_time_is_up(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, moment(360.0, THREE_DOWN))
        await push_state(page, moment(376.0, THREE_DOWN))
        assert await pill_texts(page) == [["alive", f"Alive 5 v 2 even in 0:04 {TIMES_UP}"]]
        fallen = {0: 399.0, 1: 399.0, 2: 389.0, 3: 399.0}
        await push_state(page, moment(380.0, THREE_DOWN, fallen))
        assert await pill_texts(page) == [["return", "Back in 0:09 2 v 5"]]


@pytest.mark.parametrize("device_scale_factor", [1, 2])
async def test_neither_badge_makes_the_box_taller(tmp_path: Path, device_scale_factor: int) -> None:
    async with open_pushed_page(tmp_path, 1280, 720, device_scale_factor=device_scale_factor) as (
        page,
        _engine,
    ):
        box_height = """() => document.querySelector('.pill[data-kind="alive"]')
            .getBoundingClientRect().height"""
        named = moment(360.0, {0: 375.0, 1: 376.0, 2: 377.0})
        await push_state(page, named.model_copy(update={"howling_abyss_bases": []}))
        bare_height = await page.evaluate(box_height)
        for seconds, enemies_back_at, text in (
            (360.0, ACE, "Time for outer turret"),
            (391.0, ACE, TIMES_UP),
        ):
            await push_state(page, moment(seconds, enemies_back_at))
            await expect(page.locator(".pill-next")).to_have_text(text)
            assert await page.evaluate(box_height) == bare_height
