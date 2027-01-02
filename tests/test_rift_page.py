"""What the overlay shows on Summoner's Rift: at a glance only what matters now.

The owner, 2027-01-02, choosing five ideas drawn on real moments: "Do 1-5 remove noise add signal".
Run with `uv run pytest -m browser`, as the other tests of the overlay page.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Final

import pytest
from playwright.async_api import Page, expect

from leagueasymode.overlay_state import (
    Callout,
    CooldownTimer,
    DragonTimer,
    LaneStructures,
    ObjectiveTimer,
    OpenNexus,
    OverlayState,
    PlayerCard,
    YouPanel,
)
from pushed_states import (
    ALLY_CHAMPIONS,
    ENEMY_CHAMPIONS,
    everyday_state,
    hold_details,
    open_pushed_page,
    pill_texts,
    push_state,
    quiet_state,
)

pytestmark = pytest.mark.browser

YOU: Final = ALLY_CHAMPIONS[2]
YOUR_JUNGLER: Final = ALLY_CHAMPIONS[1]
THEIR_JUNGLER: Final = ENEMY_CHAMPIONS[1]
# 20:00: late enough for the count of who is alive.
TWENTY_MINUTES: Final = 1200.0
THIRTEEN_MINUTES: Final = 780.0


def with_dead(state: OverlayState, respawn_at: Mapping[str, float]) -> OverlayState:
    """The state with these players dead until these game times."""
    return state.model_copy(
        update={
            "players": [
                card.model_copy(
                    update={
                        "is_dead": True,
                        "respawns_at_game_time_seconds": respawn_at[card.champion_name],
                    }
                )
                if card.champion_name in respawn_at
                else card
                for card in state.players
            ]
        }
    )


def dragon_spawning_in(
    seconds: float, game_time_seconds: float = TWENTY_MINUTES, *, objective: str = "dragon"
) -> DragonTimer:
    return DragonTimer.model_validate(
        {
            "objective": objective,
            "status": "alive" if seconds <= 0 else "respawning",
            "spawns_at_game_time_seconds": game_time_seconds + seconds,
            "ally_dragon_count": 1,
            "enemy_dragon_count": 2,
            "soul_type": "Infernal",
            "soul_holder": None,
        }
    )


def rift_state(
    game_time_seconds: float = TWENTY_MINUTES,
    respawn_at: Mapping[str, float] | None = None,
    **changes: object,
) -> OverlayState:
    """A moment with nobody dead but these and, unless given, no dragon near."""
    state = with_dead(quiet_state(game_time_seconds), respawn_at or {})
    return state.model_copy(
        update={"dragon": dragon_spawning_in(200.0, game_time_seconds), **changes}
    )


def baron_spawning_in(seconds: float) -> ObjectiveTimer:
    return ObjectiveTimer(
        objective="baron",
        status="alive" if seconds <= 0 else "respawning",
        spawns_at_game_time_seconds=TWENTY_MINUTES + seconds,
        is_rule_verified=True,
    )


def open_inhibitors(*lanes: str) -> list[LaneStructures]:
    return [
        LaneStructures.model_validate(
            {"side": "enemy", "lane": lane, "turrets_down": 3, "is_inhibitor_exposed": True}
        )
        for lane in lanes
    ]


async def words_at_a_glance(page: Page) -> str:
    """Every word on the overlay, as a player reads it."""
    return " ".join((await page.locator("body").inner_text()).split())


async def test_at_twenty_ten_the_screen_says_two_things(tmp_path: Path) -> None:
    # The moment of the drawing: both monsters up, and nobody dead. It took some 50 words.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        moment = everyday_state(TWENTY_MINUTES).model_copy(
            update={
                "dragon": dragon_spawning_in(-75.0),
                "objectives": [baron_spawning_in(-10.0)],
                "structures": [
                    LaneStructures(
                        side="enemy", lane="top", turrets_down=2, is_inhibitor_exposed=False
                    )
                ],
                "callouts": [
                    Callout(
                        callout_id=f"callout-{kind}",
                        kind=kind,
                        text="not on the Rift's screen",
                        shown_until_game_time_seconds=TWENTY_MINUTES + 30,
                    )
                    for kind in ("numbers_window", "objective_soon", "inhibitor_open")
                ],
            }
        )
        await push_state(page, moment)
        await expect(page.locator("#dragon-widget")).to_be_visible()
        assert await words_at_a_glance(page) == "Dragon up Baron up"


@pytest.mark.parametrize(
    ("seconds_to_spawn", "glance", "held"),
    [
        (61.0, False, True),
        (59.0, True, True),
        # It stays until it is taken.
        (-300.0, True, True),
    ],
)
async def test_the_dragon_shows_from_a_minute_before_its_spawn(
    tmp_path: Path, seconds_to_spawn: float, glance: bool, held: bool
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, rift_state(dragon=dragon_spawning_in(seconds_to_spawn)))
        widget = page.locator("#dragon-widget")
        detail = page.locator("#dragon-detail")
        await expect(widget).to_be_visible(visible=glance)
        # Who has how many is looked up with the key.
        await expect(detail).to_be_hidden()
        await hold_details(page, is_held=True)
        await expect(widget).to_be_visible(visible=held)
        await expect(detail).to_have_text("1\u20132 \u00b7 Infernal rift")


@pytest.mark.parametrize(
    ("seconds_to_spawn", "glance", "held"),
    [
        (91.0, None, None),
        (80.0, None, "Baron 1:20"),
        (59.0, "Baron 0:59", "Baron 0:59"),
        (-59.0, "Baron up", "Baron up"),
        # A minute after the spawn everyone knows.
        (-61.0, None, "Baron up"),
    ],
)
async def test_baron_shows_around_his_spawn(
    tmp_path: Path, seconds_to_spawn: float, glance: str | None, held: str | None
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, rift_state(objectives=[baron_spawning_in(seconds_to_spawn)]))
        assert await pill_texts(page) == ([] if glance is None else [["objective", glance]])
        await hold_details(page, is_held=True)
        assert await pill_texts(page) == ([] if held is None else [["objective", held]])


async def test_their_dead_jungler_is_named_beside_the_dragon(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        back_at = TWENTY_MINUTES + 23.0
        dragon = dragon_spawning_in(-20.0)
        headline = page.locator("#dragon-widget .widget-headline")
        await push_state(page, rift_state(respawn_at={THEIR_JUNGLER: back_at}, dragon=dragon))
        await expect(headline).to_have_text(f"Dragon up {THEIR_JUNGLER} back 0:23")
        # Said, it stays until they are back, past the 15 seconds that a new one has to have.
        await push_state(
            page,
            rift_state(TWENTY_MINUTES + 15, respawn_at={THEIR_JUNGLER: back_at}, dragon=dragon),
        )
        await expect(headline).to_have_text(f"Dragon up {THEIR_JUNGLER} back 0:08")
        await push_state(page, rift_state(TWENTY_MINUTES + 24, dragon=dragon))
        await expect(page.locator("#dragon-jungler")).to_be_hidden()
        # A dragon taken takes it along.
        await push_state(page, rift_state(TWENTY_MINUTES + 25))
        await expect(page.locator("#dragon-widget")).to_be_hidden()


@pytest.mark.parametrize(
    ("respawn_in", "dragon", "is_said"),
    [
        ({THEIR_JUNGLER: 40.0}, dragon_spawning_in(-1.0), True),
        # Up in under 30 seconds, and still 15 to wait for them then.
        ({THEIR_JUNGLER: 45.0}, dragon_spawning_in(29.0), True),
        ({THEIR_JUNGLER: 40.0}, dragon_spawning_in(29.0), False),
        ({THEIR_JUNGLER: 70.0}, dragon_spawning_in(31.0), False),
        ({THEIR_JUNGLER: 14.0}, dragon_spawning_in(-1.0), False),
        # As many of you are down, or your own jungler is, or you are.
        ({THEIR_JUNGLER: 40.0, ALLY_CHAMPIONS[0]: 40.0}, dragon_spawning_in(-1.0), False),
        (
            {THEIR_JUNGLER: 40.0, ENEMY_CHAMPIONS[3]: 40.0, YOUR_JUNGLER: 40.0},
            dragon_spawning_in(-1.0),
            False,
        ),
        (
            {THEIR_JUNGLER: 40.0, ENEMY_CHAMPIONS[3]: 40.0, YOU: 40.0},
            dragon_spawning_in(-1.0),
            False,
        ),
        # Another of them, or another monster: not what was measured.
        ({ENEMY_CHAMPIONS[3]: 40.0}, dragon_spawning_in(-1.0), False),
        ({THEIR_JUNGLER: 40.0}, dragon_spawning_in(-1.0, objective="elder_dragon"), False),
    ],
)
async def test_their_jungler_is_named_only_when_your_team_usually_gets_the_dragon(
    tmp_path: Path, respawn_in: dict[str, float], dragon: DragonTimer, *, is_said: bool
) -> None:
    respawn_at = {name: TWENTY_MINUTES + seconds for name, seconds in respawn_in.items()}
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, rift_state(respawn_at=respawn_at, dragon=dragon))
        await expect(page.locator("#dragon-widget")).to_be_visible(
            visible=dragon.spawns_at_game_time_seconds <= TWENTY_MINUTES + 60
        )
        await expect(page.locator("#dragon-jungler")).to_be_visible(visible=is_said)


def two_dead(game_time_seconds: float = TWENTY_MINUTES) -> dict[str, float]:
    return {
        ENEMY_CHAMPIONS[0]: game_time_seconds + 35.0,
        ENEMY_CHAMPIONS[3]: game_time_seconds + 41.0,
    }


async def test_a_lead_of_two_players_is_counted_from_fourteen_minutes(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, rift_state(THIRTEEN_MINUTES, two_dead(THIRTEEN_MINUTES)))
        await expect(page.locator("#objective-pills .pill")).to_have_count(0)
        await push_state(page, rift_state(respawn_at=two_dead()))
        assert await pill_texts(page) == [["alive", "Alive 5 v 3 even in 0:41"]]
        # One ahead is no lead to count.
        await push_state(page, rift_state(respawn_at={ENEMY_CHAMPIONS[0]: TWENTY_MINUTES + 35.0}))
        await expect(page.locator("#objective-pills .pill")).to_have_count(0)


@pytest.mark.parametrize("game_time_seconds", [THIRTEEN_MINUTES, TWENTY_MINUTES])
async def test_a_lead_names_the_inhibitor_that_stands_open(
    tmp_path: Path, game_time_seconds: float
) -> None:
    # Before 14:00 too: an inhibitor open that early is rare, and worth the word.
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        dead = two_dead(game_time_seconds)
        await push_state(
            page, rift_state(game_time_seconds, dead, structures=open_inhibitors("bot"))
        )
        pills = page.locator("#objective-pills .pill")
        await expect(pills).to_have_count(1)
        await expect(pills.locator(".pill-next")).to_have_text("bot inhib open")
        await expect(pills.locator('.pill-next [data-building="crystal"]')).to_have_count(1)
        await push_state(
            page, rift_state(game_time_seconds, dead, structures=open_inhibitors("mid", "bot"))
        )
        await expect(pills.locator(".pill-next")).to_have_text("mid, bot inhibs open")
        # Your own that stands open is not for you to hit.
        yours = open_inhibitors("bot")[0].model_copy(update={"side": "ally"})
        await push_state(page, rift_state(TWENTY_MINUTES, two_dead(), structures=[yours]))
        await expect(pills).to_have_count(1)
        await expect(pills.locator(".pill-next")).to_have_count(0)


async def test_an_inhibitor_open_alone_says_nothing(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, rift_state(structures=open_inhibitors("bot")))
        await expect(page.locator("#objective-pills .pill")).to_have_count(0)


async def test_while_you_are_dead_no_lead_is_counted(tmp_path: Path) -> None:
    dead = {**two_dead(), ENEMY_CHAMPIONS[4]: TWENTY_MINUTES + 50, YOU: TWENTY_MINUTES + 20}
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, rift_state(respawn_at=dead))
        await expect(page.locator("#objective-pills .pill")).to_have_count(0)


@pytest.mark.parametrize(
    ("died_at_seconds", "back_after_seconds", "open_lanes"),
    [
        # Two seconds of the lead are left at your return: too few to open the box.
        (TWENTY_MINUTES, 39.0, ()),
        # Before 14:00, and the inhibitor that stood open has fallen since.
        (THIRTEEN_MINUTES, 10.0, ("bot",)),
    ],
)
async def test_a_lead_hidden_while_you_were_dead_is_new_at_your_return(
    tmp_path: Path, died_at_seconds: float, back_after_seconds: float, open_lanes: tuple[str, ...]
) -> None:
    # A review, 2027-01-02: it counted as shown already, and a box that shows closes later than
    # one opens. So it came up for under a second, or early in the game with nothing to name.
    dead = {**two_dead(died_at_seconds), ENEMY_CHAMPIONS[4]: died_at_seconds + 41.0}
    your_return = died_at_seconds + back_after_seconds
    back_by_then = {name: until for name, until in dead.items() if until > your_return}
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        pills = page.locator("#objective-pills .pill")
        await push_state(
            page,
            rift_state(
                died_at_seconds,
                {**dead, YOU: your_return},
                structures=open_inhibitors(*open_lanes),
            ),
        )
        await expect(pills).to_have_count(0)
        await push_state(page, rift_state(your_return, back_by_then))
        assert await pill_texts(page) == []


async def test_an_open_nexus_says_how_long_it_stays_open(tmp_path: Path) -> None:
    nexuses = [
        OpenNexus(side="ally", closes_at_game_time_seconds=TWENTY_MINUTES + 90),
        OpenNexus(side="enemy", closes_at_game_time_seconds=TWENTY_MINUTES + 161),
    ]
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, rift_state(open_nexuses=nexuses))
        assert await pill_texts(page) == [
            ["nexus", "Enemy nexus open 2:41"],
            ["nexus", "Your nexus open 1:30"],
        ]
        # Beside a lead the count names theirs, and nothing says it twice.
        await push_state(
            page,
            rift_state(
                respawn_at=two_dead(), open_nexuses=nexuses, structures=open_inhibitors("bot")
            ),
        )
        pills = page.locator("#objective-pills .pill")
        await expect(pills).to_have_count(2)
        await expect(pills.nth(0).locator(".pill-next")).to_have_text("nexus open")
        await expect(pills.nth(1)).to_have_text("Your nexus open1:30")
        # Its first turret is back.
        await push_state(page, rift_state(TWENTY_MINUTES + 162, open_nexuses=nexuses))
        await expect(pills).to_have_count(0)


async def test_at_a_glance_only_an_enemy_with_a_marked_spell_has_a_row(tmp_path: Path) -> None:
    flash = CooldownTimer(
        cooldown_id="flash",
        champion_name=ENEMY_CHAMPIONS[2],
        spell="flash",
        spell_name="Flash",
        label="F",
        picture_id=None,
        marked_at_game_time_seconds=TWENTY_MINUTES - 5,
        ready_at_game_time_seconds=TWENTY_MINUTES + 200,
    )
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await push_state(page, rift_state(respawn_at={ENEMY_CHAMPIONS[2]: TWENTY_MINUTES + 9}))
        await expect(page.locator("#enemy-strip")).to_be_hidden()
        await push_state(page, rift_state(cooldowns=[flash]))
        rows = page.locator("#enemy-strip .enemy-row")
        await expect(rows).to_have_count(1)
        # Who, and the spell: their level is for the key.
        assert (await rows.inner_text()).split("\n") == ["MID", ENEMY_CHAMPIONS[2], "F 3:20"]
        await hold_details(page, is_held=True)
        await expect(rows).to_have_count(5)
        await expect(rows.nth(2).locator(".enemy-level")).to_have_text("11")


async def test_the_held_view_has_one_gold_number_and_their_damage(tmp_path: Path) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        you = YouPanel(
            enemy_physical_share=0.53,
            unspent_gold=900,
            holding_gold_seconds=None,
            creep_score_per_minute=7.4,
        )
        await hold_details(page, is_held=True)
        await push_state(page, everyday_state(TWENTY_MINUTES).model_copy(update={"you": you}))
        leads = page.locator("#enemy-strip .item-lead")
        await expect(leads).to_have_text(["Gold+12.1k \u00b12.3k"])
        await expect(page.locator("#you-panel")).to_have_text(
            "Their damage: half physical, half magic"
        )
        # Where the jungler was just seen, and not the lane each laner is in.
        await expect(page.locator("#enemy-strip .enemy-seen")).to_have_text(["at Dragon 0:12 ago"])


@pytest.mark.parametrize(
    ("enemy_physical_share", "line"),
    [
        (0.08, "92% of their damage is magic"),
        (0.4, "60% of their damage is magic"),
        (0.41, "Their damage: half physical, half magic"),
        (0.59, "Their damage: half physical, half magic"),
        (0.6, "60% of their damage is physical"),
    ],
)
async def test_their_damage_is_named_only_when_one_kind_clearly_leads(
    tmp_path: Path, enemy_physical_share: float, line: str
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        you = YouPanel(
            enemy_physical_share=enemy_physical_share,
            unspent_gold=900,
            holding_gold_seconds=None,
            creep_score_per_minute=None,
        )
        await hold_details(page, is_held=True)
        await push_state(page, rift_state(you=you))
        await expect(page.locator("#you-panel")).to_have_text(line)


@pytest.mark.parametrize("is_held", [False, True])
async def test_only_what_the_strip_does_not_say_is_a_callout_on_the_rift(
    tmp_path: Path, *, is_held: bool
) -> None:
    shown = {
        "cooldown_ready": f"{ENEMY_CHAMPIONS[2]}'s Flash is up",
        "jungle_second_side": (
            f"{THEIR_JUNGLER} usually starts bot (4 of 5): often top side 3:00 to 3:45"
        ),
    }
    hidden = ("numbers_window", "objective_soon", "inhibitor_open", "level_soon", "one_trick")
    callouts = [
        Callout.model_validate(
            {
                "callout_id": kind,
                "kind": kind,
                "text": text,
                "shown_until_game_time_seconds": TWENTY_MINUTES + 30,
            }
        )
        for kind, text in (*((kind, "hidden") for kind in hidden), *shown.items())
    ]
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await hold_details(page, is_held=is_held)
        await push_state(page, rift_state(callouts=callouts))
        await expect(page.locator("#callouts .callout")).to_have_text(list(shown.values()))


def jungler_last_seen(state: OverlayState, **changes: object) -> OverlayState:
    """The state with the enemy jungler's clue changed."""

    def changed(card: PlayerCard) -> PlayerCard:
        if card.champion_name != THEIR_JUNGLER or card.last_clue is None:
            return card
        return card.model_copy(update={"last_clue": card.last_clue.model_copy(update=changes)})

    return state.model_copy(update={"players": [changed(card) for card in state.players]})


@pytest.mark.parametrize(
    "changes",
    [
        {"game_time_seconds": TWENTY_MINUTES - 21},
        {"kind": "fountain", "place": "in base"},
        {"kind": "jungle", "place": "in the jungle"},
    ],
)
async def test_an_old_or_empty_clue_to_their_jungler_does_not_show(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    async with open_pushed_page(tmp_path, 1280, 720) as (page, _engine):
        await hold_details(page, is_held=True)
        await push_state(page, jungler_last_seen(everyday_state(TWENTY_MINUTES), **changes))
        await expect(page.locator("#enemy-strip .enemy-row")).to_have_count(5)
        await expect(page.locator("#enemy-strip .enemy-seen")).to_have_count(0)
