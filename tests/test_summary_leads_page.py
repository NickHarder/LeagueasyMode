"""The post-game window's big leads in Chromium: what each took, and when you stayed too long.

Run with `uv run pytest -m browser`. Set OVERLAY_SCREENSHOT_DIRECTORY to keep a screenshot.
"""

import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import pytest
from playwright.async_api import Page, expect

from browser_pages import shown_texts, too_faint
from games_with_deaths import FIVE_FALL, THREE_DOWN
from leagueasymode import game_trends as game_trends_module
from leagueasymode.game_summary import GameSummary, SummaryLead, SummaryOverstay
from leagueasymode.game_trends import KEPT_FACTS_VERSION, KeptGame, read_kept_game
from leagueasymode.inference.howling_abyss import NextBuilding
from test_summary_deaths_page import (
    DEATHS,
    EARLIER_GAMES,
    MAYHEM,
    keep_screenshot,
    kept_game,
    kept_games,
    open_summary,
    summary_with,
)
from trend_games import write_finished_game

pytestmark = pytest.mark.browser


def overstay(
    began_at_seconds: float = 786.8,
    dead_count: int = 5,
    last_death_at_seconds: float = 799.3,
    buildings_lost: Sequence[NextBuilding] = ("outer_turret",),
) -> SummaryOverstay:
    return SummaryOverstay(
        began_at_seconds=began_at_seconds,
        ally_count=5,
        enemy_count=2,
        dead_count=dead_count,
        last_death_at_seconds=last_death_at_seconds,
        buildings_lost=list(buildings_lost),
    )


def lead(
    opened_at_seconds: float = 755.6,
    buildings: Sequence[NextBuilding] = (),
    last_fell_at_seconds: float | None = None,
    *,
    enemy_count: int = 1,
    is_game_won: bool = False,
    stayed: SummaryOverstay | None = None,
) -> SummaryLead:
    return SummaryLead(
        opened_at_seconds=opened_at_seconds,
        ally_count=5,
        enemy_count=enemy_count,
        buildings=list(buildings),
        last_fell_at_seconds=last_fell_at_seconds,
        is_game_won=is_game_won,
        overstay=stayed,
    )


# The owner's game of 2026-11-06, as the approved picture shows it.
DRAWN_LEADS: Final = (
    lead(755.6, ("inhibitor_turret", "inhibitor"), 776.2, stayed=overstay()),
    lead(
        845.5,
        ("nexus_turret", "nexus_turret", "nexus"),
        887.9,
        enemy_count=2,
        is_game_won=True,
    ),
)
# From the first invented kept game to the first invented recording (`trend_games.FIRST_GAME_AT`).
HOURS_TO_THE_FIRST_RECORDING: Final = 30 * 24 + 12
NOTHING: Final = lead()
TOOK_ONE: Final = lead(100.0, ("outer_turret",), 114.2)
STAYED: Final = lead(200.0, stayed=overstay(dead_count=3))


def summary_of(leads: Sequence[SummaryLead] | None) -> GameSummary:
    return summary_with(DEATHS).model_copy(
        update={"big_leads": None if leads is None else list(leads)}
    )


async def rows_of(page: Page) -> list[list[str]]:
    rows = await page.locator(".leads-table tr").all()
    return [await row.locator("td").all_inner_texts() for row in rows]


async def test_the_card_tells_each_lead_and_when_you_stayed_too_long(tmp_path: Path) -> None:
    async with open_summary(tmp_path, summary_of(DRAWN_LEADS)) as page:
        card = page.locator(".leads")
        await expect(card.locator("h2")).to_have_text("You stayed too long once")
        await expect(card.locator(".leads-told")).to_have_text(
            "Your team had two big leads and took buildings with both. "
            "After the first you stayed until they were back, and all five of you died."
        )
        await expect(card.locator(".leads-told strong")).to_have_text(
            "After the first you stayed until they were back, and all five of you died."
        )
        assert await rows_of(page) == [
            ["12:36", "5 v 1", "inhib turret and inhib in 21 s", ""],
            [
                "13:07",
                "5 v 2",
                "stayed as they came back: 5 dead in 13 s",
                "nothing fell, outer turret lost",
            ],
            ["14:06", "5 v 2", "both nexus turrets and the nexus", "game won"],
        ]


async def test_the_card_comes_under_the_deaths_and_before_the_games_before(
    tmp_path: Path,
) -> None:
    async with open_summary(tmp_path, summary_of(DRAWN_LEADS), kept_games()) as page:
        await expect(page.locator(".earlier-games")).to_be_visible()
        headings = await page.locator(".summary-section h2").all_inner_texts()
        assert headings[:3] == [
            "Dead for 5:18 of 20:18",
            "You stayed too long once",
            "Deaths while outnumbered: this game and the 11 before it",
        ]
        await keep_screenshot(page, "post-game-leads")


@pytest.mark.parametrize(
    ("leads", "heading", "told"),
    [
        (
            (TOOK_ONE,),
            "You never stayed too long",
            "Your team had one big lead and took a building with it.",
        ),
        (
            (NOTHING,),
            "You never stayed too long",
            "Your team had one big lead and took nothing with it.",
        ),
        (
            DRAWN_LEADS[1:],
            "You never stayed too long",
            "Your team had one big lead and took buildings with it.",
        ),
        (
            (NOTHING, NOTHING),
            "You never stayed too long",
            "Your team had two big leads and took nothing with them.",
        ),
        (
            (TOOK_ONE, NOTHING, TOOK_ONE),
            "You never stayed too long",
            "Your team had three big leads and took buildings with two of them.",
        ),
        (
            (TOOK_ONE, TOOK_ONE, TOOK_ONE),
            "You never stayed too long",
            "Your team had three big leads and took buildings with all three.",
        ),
        (
            (STAYED,),
            "You stayed too long once",
            "Your team had one big lead and took nothing with it. "
            "You stayed until they were back, and three of you died.",
        ),
        (
            (TOOK_ONE, lead(stayed=overstay(dead_count=1))),
            "You stayed too long once",
            "Your team had two big leads and took a building with one of them. "
            "After the second you stayed until they were back, and you died.",
        ),
        (
            (STAYED, TOOK_ONE, STAYED),
            "You stayed too long twice",
            "Your team had three big leads and took a building with one of them. "
            "After the first and the third you stayed until they were back, "
            "and you died both times.",
        ),
        (
            (STAYED, STAYED, TOOK_ONE, STAYED),
            "You stayed too long three times",
            "Your team had four big leads and took a building with one of them. "
            "After the first, the second and the fourth you stayed until they were back, "
            "and you died each time.",
        ),
    ],
)
async def test_the_leads_are_told_in_sentences_whatever_their_number(
    tmp_path: Path, leads: Sequence[SummaryLead], heading: str, told: str
) -> None:
    async with open_summary(tmp_path, summary_of(leads)) as page:
        await expect(page.locator(".leads h2")).to_have_text(heading)
        await expect(page.locator(".leads-told")).to_have_text(told)


@pytest.mark.parametrize(
    ("told_lead", "what", "note"),
    [
        (NOTHING, "nothing fell", ""),
        # Won by their surrender, which takes no building.
        (lead(is_game_won=True), "nothing fell", "game won"),
        (TOOK_ONE, "outer turret in 14 s", ""),
        (lead(100.0, ("nexus_turret",), 100.2), "nexus turret in 1 s", ""),
        (
            lead(100.0, ("inhibitor", "nexus_turret", "nexus_turret"), 131.0),
            "inhib and both nexus turrets in 31 s",
            "",
        ),
        (
            lead(100.0, ("outer_turret", "inhibitor_turret", "inhibitor"), 140.0),
            "outer turret, inhib turret and inhib in 40 s",
            "",
        ),
        (lead(100.0, ("nexus",), 104.0, is_game_won=True), "the nexus", "game won"),
    ],
)
async def test_a_leads_row_says_what_it_took_and_how_fast(
    tmp_path: Path, told_lead: SummaryLead, what: str, note: str
) -> None:
    async with open_summary(tmp_path, summary_of([told_lead])) as page:
        ((_time, _count, told_what, told_note),) = await rows_of(page)
        assert (told_what, told_note) == (what, note)


@pytest.mark.parametrize(
    ("buildings_lost", "note"),
    [
        ((), "nothing fell"),
        (("inhibitor_turret", "inhibitor"), "nothing fell, inhib turret and inhib lost"),
        (
            ("nexus_turret", "nexus_turret", "nexus"),
            "nothing fell, both nexus turrets and nexus lost",
        ),
    ],
)
async def test_an_overstays_row_says_what_it_cost(
    tmp_path: Path, buildings_lost: Sequence[NextBuilding], note: str
) -> None:
    stayed = lead(stayed=overstay(buildings_lost=buildings_lost))
    async with open_summary(tmp_path, summary_of([stayed])) as page:
        assert [row[3] for row in await rows_of(page)] == ["", note]


def with_overstays(games: Sequence[KeptGame], counts: Sequence[int | None]) -> list[KeptGame]:
    """The games, the first of them with these counts of staying too long and the rest without."""
    return [
        game.model_copy(
            update={
                "played": game.played.model_copy(
                    update={"overstays": counts[place] if place < len(counts) else 0}
                )
            }
        )
        if game.played is not None
        else game
        for place, game in enumerate(games)
    ]


@pytest.mark.parametrize(
    ("counts", "told"),
    [
        ([0] * 11, "In your 11 games before you never stayed too long."),
        ([0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0], "In your 11 games before you stayed too long once."),
        (
            [1, 0, 2, 0, 1, 0, 0, 1, 0, 0, 0],
            "In your 11 games before you stayed too long five times.",
        ),
        # Kept by an older build, and their recordings gone: nobody counted these.
        ([None] * 7 + [1, 1, 0, 0], "In your 4 games before you stayed too long twice."),
        ([None] * 9 + [1, 1], None),
    ],
)
async def test_the_card_says_how_often_you_stayed_too_long_in_the_games_before(
    tmp_path: Path, counts: Sequence[int | None], told: str | None
) -> None:
    assert len(counts) == len(EARLIER_GAMES)
    games = with_overstays(kept_games(), counts)
    async with open_summary(tmp_path, summary_of(DRAWN_LEADS), games) as page:
        await expect(page.locator(".earlier-games")).to_be_visible()
        text = await page.locator(".leads-told").inner_text()
        assert text.endswith("all five of you died." if told is None else f"died. {told}")


async def test_the_card_waits_for_the_oldest_of_the_games_before_to_be_read_once_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The build before kept each game without the count, and the newest are read again first. Told
    # when only the oldest was still missing, the card left it out.
    def read_slowly(recording_path: Path) -> KeptGame:
        # A little longer than the page waits to ask again.
        time.sleep(1.1)
        return read_kept_game(recording_path)

    monkeypatch.setattr(game_trends_module, "read_kept_game", read_slowly)
    recordings_directory = tmp_path / "recordings"
    recordings_directory.mkdir()
    oldest = write_finished_game(
        recordings_directory, 0, mode=MAYHEM, downtimes_by_champion={**THREE_DOWN, **FIVE_FALL}
    )
    games = [
        kept_game(
            f"game-{number:03}.jsonl.xz", number + HOURS_TO_THE_FIRST_RECORDING, 2, has_won=True
        ).model_copy(update={"facts_version": KEPT_FACTS_VERSION - (1 if number == 0 else 0)})
        for number in range(12)
    ]
    assert games[0].recording_name == oldest.name
    summary = summary_of(DRAWN_LEADS).model_copy(
        update={"recording_name": games[-1].recording_name}
    )
    async with open_summary(tmp_path, summary, with_overstays(games, [None])) as page:
        await expect(page.locator(".earlier-games")).to_be_visible(timeout=15000)
        text = await page.locator(".leads-told").inner_text()
        assert text.endswith("In your 11 games before you stayed too long once.")


@pytest.mark.parametrize("leads", [None, ()])
async def test_without_a_lead_to_tell_there_is_no_card(
    tmp_path: Path, leads: Sequence[SummaryLead] | None
) -> None:
    async with open_summary(tmp_path, summary_of(leads), kept_games()) as page:
        await expect(page.locator(".earlier-games")).to_be_visible()
        await expect(page.locator(".leads")).to_have_count(0)


async def test_a_summary_an_older_build_wrote_has_no_card(tmp_path: Path) -> None:
    summary = summary_of(DRAWN_LEADS).model_dump(mode="json")
    del summary["big_leads"]
    async with open_summary(tmp_path, summary) as page:
        await expect(page.locator(".deaths")).to_be_visible()
        await expect(page.locator(".leads")).to_have_count(0)


@pytest.mark.parametrize("color_scheme", ["light", "dark"])
async def test_every_text_about_your_leads_can_be_read(tmp_path: Path, color_scheme: str) -> None:
    async with open_summary(tmp_path, summary_of(DRAWN_LEADS)) as page:
        await page.emulate_media(color_scheme="dark" if color_scheme == "dark" else "light")
        await expect(page.locator(".leads")).to_be_visible()
        assert too_faint(await shown_texts(page)) == []
        await keep_screenshot(page, f"post-game-leads-{color_scheme}")


@pytest.mark.parametrize("window_width", [600, 900])
async def test_the_longest_rows_fit_the_window(tmp_path: Path, window_width: int) -> None:
    longest = lead(
        buildings=("outer_turret", "inhibitor_turret", "inhibitor", "nexus_turret"),
        last_fell_at_seconds=800.0,
        stayed=overstay(buildings_lost=("outer_turret", "inhibitor_turret", "inhibitor")),
    )
    async with open_summary(tmp_path, summary_of([longest])) as page:
        await page.set_viewport_size({"width": window_width, "height": 1000})
        card = await page.locator(".leads").bounding_box()
        table = await page.locator(".leads-table").bounding_box()
        assert card is not None
        assert table is not None
        assert table["x"] + table["width"] <= card["x"] + card["width"]
