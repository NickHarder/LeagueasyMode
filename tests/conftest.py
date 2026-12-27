"""What every test shares: no test reads or writes the player's own files in their home folder.

And what the browser tests share: one Chromium (`browser_pages.py`).
"""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Final

import pytest
import pytest_asyncio

from browser_pages import one_chromium

# The settings that name a file in the application's directory, which a test that runs the engine,
# records a game or scores one would otherwise read or write.
APPLICATION_FILE_SETTINGS: Final = {
    "LEAGUEASYMODE_ACCURACY_HISTORY": "accuracy-history.jsonl",
    "LEAGUEASYMODE_LAST_GAME_SUMMARY": "last-game.json",
    "LEAGUEASYMODE_GAME_TRENDS": "game-trends.jsonl",
    "LEAGUEASYMODE_LESSONS": "lessons.jsonl",
    "LEAGUEASYMODE_MODEL_WEIGHTS": "model-weights.json",
    "LEAGUEASYMODE_PREFERENCES": "preferences.json",
    "LEAGUEASYMODE_LAYOUT": "layout.json",
}


@pytest.fixture(autouse=True)
def application_files_in_the_tests_own_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point each of the application's files at the test's temporary folder.

    A test that names a file itself, through its settings or its environment, still wins.
    """
    application_directory = tmp_path / "application"
    for variable_name, file_name in APPLICATION_FILE_SETTINGS.items():
        monkeypatch.setenv(variable_name, str(application_directory / file_name))


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def shared_chromium() -> AsyncIterator[None]:
    """Keep one Chromium open from the first browser test to the last."""
    async with one_chromium():
        yield


@pytest.fixture(autouse=True)
def chromium_for_a_browser_test(request: pytest.FixtureRequest) -> None:
    """Start the shared Chromium for the first test marked `browser`; no other test needs it."""
    if request.node.get_closest_marker("browser") is not None:
        request.getfixturevalue("shared_chromium")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Run the tests marked `browser` in the event loop the shared Chromium was started in.

    Playwright's objects work in that loop alone, and a test has one of its own unless told so.
    """
    for item in items:
        if item.get_closest_marker("browser") is not None:
            item.add_marker(pytest.mark.asyncio(loop_scope="session"), append=False)
