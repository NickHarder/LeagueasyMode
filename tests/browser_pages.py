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
from dataclasses import dataclass
from typing import Final

from playwright.async_api import Browser, Page, async_playwright

CLIPBOARD_PERMISSIONS: Final = ("clipboard-read", "clipboard-write")
# What the Web Content Accessibility Guidelines ask of text this small (WCAG 2.2, 1.4.3).
LOWEST_TEXT_CONTRAST: Final = 4.5
# Each element with a text of its own that shows, with its text's contrast with what is behind it:
# the colors as the browser computed them, each see-through one laid on the next below.
READ_THE_TEXTS_SCRIPT: Final = """
() => {
  const canvas = document.createElement("canvas").getContext("2d", {willReadFrequently: true});
  const channelsOf = (color) => {
    canvas.clearRect(0, 0, 1, 1);
    canvas.fillStyle = color;
    canvas.fillRect(0, 0, 1, 1);
    const [red, green, blue, alpha] = canvas.getImageData(0, 0, 1, 1).data;
    return {rgb: [red, green, blue], alpha: alpha / 255};
  };
  const laidOn = (top, bottomRgb) =>
    top.rgb.map((channel, index) => channel * top.alpha + bottomRgb[index] * (1 - top.alpha));
  const behind = (element) => {
    const ancestors = [];
    for (let node = element; node !== null; node = node.parentElement) ancestors.unshift(node);
    return ancestors.reduce(
      (below, node) => laidOn(channelsOf(getComputedStyle(node).backgroundColor), below),
      [255, 255, 255],
    );
  };
  const luminance = (rgb) => {
    const [red, green, blue] = rgb
      .map((channel) => channel / 255)
      .map((share) => (share <= 0.04045 ? share / 12.92 : ((share + 0.055) / 1.055) ** 2.4));
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
  };
  return [...document.body.querySelectorAll("*")]
    .filter((element) => element.checkVisibility({visibilityProperty: true}))
    .filter((element) =>
      [...element.childNodes].some(
        (node) => node.nodeType === Node.TEXT_NODE && node.textContent.trim() !== "",
      ),
    )
    .map((element) => {
      const style = getComputedStyle(element);
      const color = element instanceof SVGElement ? style.fill : style.color;
      const background = behind(element);
      const lights = [luminance(laidOn(channelsOf(color), background)), luminance(background)];
      return {
        place: element.tagName.toLowerCase() + [...element.classList].map((c) => "." + c).join(""),
        text: element.textContent.trim().slice(0, 40),
        color,
        contrast: (Math.max(...lights) + 0.05) / (Math.min(...lights) + 0.05),
      };
    });
}
"""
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
    *, width: int, height: int, permissions: Sequence[str] = (), device_scale_factor: float = 1
) -> AsyncIterator[Page]:
    """An empty page in a context of its own, in a window of a size; a Mac's screen has scale 2."""
    assert _open_browsers, "Chromium is only open for tests marked `browser`"
    context = await _open_browsers[0].new_context(
        viewport={"width": width, "height": height},
        permissions=permissions,
        device_scale_factor=device_scale_factor,
    )
    try:
        yield await context.new_page()
    finally:
        await context.close()


# Stands in for the macOS app's voice: what the page hands it is kept to be read back.
APP_VOICE_STAND_IN: Final = """
window.spokenCallouts = [];
window.webkit = {messageHandlers: {leagueasymodeSpeak: {
    postMessage: (text) => window.spokenCallouts.push(text),
}}};
"""


@dataclass(frozen=True)
class ShownText:
    """A text on a page: where it is, its color, and its contrast with what is behind it."""

    place: str
    text: str
    color: str
    contrast: float


async def shown_texts(page: Page) -> list[ShownText]:
    """Every text that shows on the page, everything that folds opened first."""
    await page.evaluate("document.querySelectorAll('details').forEach((it) => { it.open = true; })")
    return [ShownText(**shown) for shown in await page.evaluate(READ_THE_TEXTS_SCRIPT)]


def too_faint(texts: Sequence[ShownText]) -> list[ShownText]:
    """The texts under the lowest contrast a small text may have."""
    return [text for text in texts if text.contrast < LOWEST_TEXT_CONTRAST]
