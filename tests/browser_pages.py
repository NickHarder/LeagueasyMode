"""One Chromium for all of a run's browser tests, and a page of its own for each of them.

Starting Chromium, and the driver Playwright runs beside it, costs a test more than most of them
spend on the page. `conftest.py` starts it for the first test marked `browser` and closes it after
the last. What a test sees is new each time: a page opens in a context of its own, with its own
storage, cache, permissions and scripts, which is closed with it.

It is found here rather than handed from test to test, since the pages are opened deep in each
file's own helper.
"""

import contextlib
import os
from collections.abc import AsyncIterator, Sequence
from typing import Final

from playwright.async_api import Browser, Page, async_playwright

CLIPBOARD_PERMISSIONS: Final = ("clipboard-read", "clipboard-write")
# The run's Chromium while it is open; empty before and after.
_open_browsers: Final[list[Browser]] = []


@contextlib.asynccontextmanager
async def one_chromium() -> AsyncIterator[None]:
    """Chromium, open for `open_page`; from PLAYWRIGHT_CHROMIUM_EXECUTABLE when that is set."""
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        )
        _open_browsers.append(browser)
        try:
            yield
        finally:
            _open_browsers.clear()
            await browser.close()


@contextlib.asynccontextmanager
async def open_page(
    *, width: int, height: int, permissions: Sequence[str] = ()
) -> AsyncIterator[Page]:
    """An empty page in a context of its own, in a window of a size."""
    assert _open_browsers, "Chromium is only open for tests marked `browser`"
    context = await _open_browsers[0].new_context(
        viewport={"width": width, "height": height}, permissions=permissions
    )
    try:
        yield await context.new_page()
    finally:
        await context.close()
