"""The How to use page: every shortcut the app registers, in Mac and Windows-keyboard names."""

import re
from typing import Final

import aiohttp

from leagueasymode.config import REPOSITORY_ROOT
from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import GameApiClient
from leagueasymode.overlay_server import create_overlay_application
from local_servers import serve, unused_local_url

APP_DELEGATE: Final = REPOSITORY_ROOT / "overlay/macos/Sources/LeagueasyOverlay/AppDelegate.swift"
REPORT_KEY: Final = REPOSITORY_ROOT / "overlay/macos/Sources/OverlayCore/ProblemReport.swift"
OPEN_WITH_LEAGUE: Final = REPOSITORY_ROOT / "overlay/macos/Sources/OverlayCore/OpenWithLeague.swift"


async def page_text() -> str:
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None), poll_interval_seconds=1
        )
        async with (
            serve(create_overlay_application(engine)) as url,
            session.get(url + "/how-to-use.html") as response,
        ):
            assert response.status == 200
            assert response.content_type == "text/html"
            return await response.text()


async def test_the_page_names_each_shortcut_for_a_windows_keyboard() -> None:
    text = await page_text()
    for windows_keys in (
        "Ctrl + Alt + Windows + L",
        "Ctrl + Alt + Windows + R",
        "Ctrl + Alt + 1",
        "Ctrl + Alt + 5",
        "Ctrl + Alt + F",
        "Ctrl + Alt + D",
        "Ctrl + Alt + R",
        "Ctrl + Alt + C",
    ):
        assert f"<kbd>{windows_keys}</kbd>" in text


async def test_every_key_the_app_registers_is_on_the_page() -> None:
    # A shortcut added to the app without a line here fails this test.
    text = await page_text()
    registered_keys = set(re.findall(r"kVK_ANSI_(\w)\b", APP_DELEGATE.read_text()))
    # C is the copy shortcut of phase 11.4.
    assert registered_keys == {"L", "R", "1", "2", "3", "4", "5", "F", "D", "C"}
    shown_keys = set(re.findall(r"<kbd>Ctrl \+ Alt \+ (?:Windows \+ )?(\w)</kbd>", text))
    assert registered_keys - {"2", "3", "4"} <= shown_keys


async def test_the_page_says_that_the_report_key_is_pressed_twice() -> None:
    # The first press only asks; the page went on saying that one press sent a report, so a player
    # who pressed it once and kept playing had sent nothing.
    text = " ".join((await page_text()).split())
    within = re.search(r"confirmWithinSeconds: Double = (\d+)", REPORT_KEY.read_text())
    assert within is not None
    assert f"Pressed twice within {within.group(1)} seconds, sends a problem report" in text
    assert "<kbd>\u2303\u2325\u2318R</kbd> twice in a game" in text
    assert "at once, without a note" not in text


async def test_the_page_says_how_an_enemy_is_picked_where_nobody_has_a_role() -> None:
    # In ARAM the strip lists the enemies as the game does, and a pick counts its rows. At a glance
    # only an enemy with a marked spell running has a row there, so the number stands before the
    # name: "the top row" would be another enemy than the first.
    text = " ".join((await page_text()).split())
    assert "on the Rift 1 top, 2 jungle, 3 mid, 4 bot, 5 support" in text
    assert "in ARAM, where nobody has a role, the number before their name" in text
    assert "1 is the top row" not in text


async def test_the_page_explains_what_the_boxes_off_the_rift_name() -> None:
    # In the overlay's own words, so that a player who looks one up finds it.
    text = re.sub(r"<[^>]+>", "", " ".join((await page_text()).split()))
    # The clock and the two badges since the owner chose them (2027-01-02); the name stands alone.
    assert "Alive 4 v 1 even in 0:17, at the top:" in text
    assert "inhib turret beside it, in ARAM and its Mayhem: the next building you can hit" in text
    assert "Time for inhib turret, in green:" in text
    assert "Time\u2019s up, in red:" in text
    assert "the box reads Nexus open, or Your nexus open" in text


async def test_the_page_offers_open_with_league_and_promises_no_more_than_is_known() -> None:
    # Whether macOS takes it is macOS's to say, and so is its notice: neither has been seen yet.
    text = " ".join((await page_text()).split())
    assert "If you like, turn on <strong>Open with League</strong> in its menu" in text
    assert "macOS may tell you that a background item was added" in text
    assert "macOS tells you" not in text
    assert "If macOS does not let it run, the menu says so" in text


async def test_the_page_says_how_to_take_open_with_league_away_by_hand() -> None:
    # Someone who deleted the app has only this page's words, and the file's name must be the one.
    text = " ".join((await page_text()).split())
    label = re.search(r'static let label = "(.+)"', OPEN_WITH_LEAGUE.read_text())
    assert label is not None
    assert "<strong>Open with League</strong>" in text
    file_name = f"<code>{label.group(1)}.plist</code>"
    assert f"delete {file_name} in <code>~/Library/LaunchAgents</code>" in text
