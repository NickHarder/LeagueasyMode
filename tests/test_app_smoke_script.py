"""The macOS app's smoke test (`smoke_test_app.sh`), run against a stand-in for the app.

The script needs a Mac to say anything about the real app. What it accepts and what it refuses can
be checked anywhere: here the engine is the real one, and the app a small program that starts it
the way the app does, with or without a window that loads the overlay page.
"""

import asyncio
import contextlib
import os
import signal
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Final

from leagueasymode.config import REPOSITORY_ROOT
from local_servers import unused_local_url

SMOKE_TEST: Final = REPOSITORY_ROOT / "overlay/macos/scripts/smoke_test_app.sh"
# `uv`, as far as the script uses it: runs the engine, whatever wheel it is told to.
UV_STAND_IN: Final = """#!/bin/sh
exec "$STAND_IN_PYTHON" -c "from leagueasymode.cli import main; raise SystemExit(main(['run']))"
"""
# The app: starts its engine with the log where the app keeps it, waits for the address, loads the
# page as its web view would unless told not to, and stops its engine when asked to quit. It says
# which process its engine is: the engine's command line names nothing of this test's.
APP_STAND_IN: Final = """#!/bin/sh
exec "$STAND_IN_PYTHON" "$0.py"
"""
APP_STAND_IN_PROGRAM: Final = """
import os, pathlib, signal, subprocess, sys, time, urllib.request

log_path = pathlib.Path(os.environ["CFFIXED_USER_HOME"], "Library/Logs/LeagueasyMode/engine.log")
log_path.parent.mkdir(parents=True)
uv = pathlib.Path(sys.argv[0]).parent.parent / "Helpers" / "uv"
engine = subprocess.Popen([uv, "tool", "run"], stdout=log_path.open("ab"), stderr=subprocess.STDOUT)
pathlib.Path(os.environ["STAND_IN_ENGINE_PROCESS_ID_FILE"]).write_text(str(engine.pid))

def quit_app(*_signal):
    engine.terminate()
    engine.wait()
    sys.exit(0)

signal.signal(signal.SIGTERM, quit_app)
announcement = b"LEAGUEASYMODE_OVERLAY_URL="
while announcement not in log_path.read_bytes():
    time.sleep(0.05)
if os.environ["STAND_IN_LOADS_THE_PAGE"] == "yes":
    overlay_url = log_path.read_bytes().split(announcement)[1].split()[0].decode()
    web_view = {"User-Agent": "Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 (KHTML, like Gecko)"}
    for path in ("", "overlay.js"):
        urllib.request.urlopen(urllib.request.Request(overlay_url + path, headers=web_view)).read()
time.sleep(600)
"""


def write_program(program_path: Path, text: str) -> None:
    program_path.parent.mkdir(parents=True, exist_ok=True)
    program_path.write_text(text)
    program_path.chmod(0o755)


def make_stand_in_app(app_path: Path) -> None:
    contents = app_path / "Contents"
    write_program(contents / "Helpers" / "uv", UV_STAND_IN)
    write_program(contents / "MacOS" / "LeagueasyOverlay", APP_STAND_IN)
    write_program(contents / "MacOS" / "LeagueasyOverlay.py", APP_STAND_IN_PROGRAM)
    for resource in ("AppIcon.icns", "engine/leagueasymode.whl", "engine/python-version"):
        resource_path = contents / "Resources" / resource
        resource_path.parent.mkdir(parents=True, exist_ok=True)
        resource_path.write_text("a stand-in\n")


def end_an_engine_left_running(process_id_path: Path) -> bool:
    """End the engine the app under test started, and return whether it still ran."""
    try:
        os.kill(int(process_id_path.read_text()), signal.SIGKILL)
    except (FileNotFoundError, ProcessLookupError):
        return False
    return True


async def run_smoke_test(tmp_path: Path, *, loads_the_page: bool) -> tuple[int, str]:
    make_stand_in_app(tmp_path / "LeagueasyMode.app")
    engine_process_id_path = tmp_path / "engine-process-id"
    # The Mac's own tools, which have nothing to check in a stand-in.
    for tool in ("plutil", "codesign"):
        write_program(tmp_path / "tools" / tool, "#!/bin/sh\nexit 0\n")
    smoke_test = await asyncio.create_subprocess_exec(
        str(SMOKE_TEST),
        str(tmp_path / "LeagueasyMode.app"),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env={
            **os.environ,
            "PATH": f"{tmp_path / 'tools'}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(tmp_path / "player"),
            "TMPDIR": str(tmp_path),
            "STAND_IN_PYTHON": sys.executable,
            "STAND_IN_LOADS_THE_PAGE": "yes" if loads_the_page else "no",
            "STAND_IN_ENGINE_PROCESS_ID_FILE": str(engine_process_id_path),
            "SMOKE_TEST_PAGE_SECONDS": "3",
            "SMOKE_TEST_SETTLE_SECONDS": "0",
            "LEAGUEASYMODE_GAME_API_BASE_URL": unused_local_url(),
            "LEAGUEASYMODE_LEAGUE_CLIENT_BASE_URL": unused_local_url(),
            "LEAGUEASYMODE_GITHUB_API_BASE_URL": unused_local_url(),
            "LEAGUEASYMODE_DOWNLOAD_PATCH_STATS": "False",
            "LEAGUEASYMODE_PATCH_DATA_DIRECTORY": str(tmp_path / "patch-data"),
            "LEAGUEASYMODE_RECORDINGS_DIRECTORY": str(tmp_path / "recordings"),
        },
    )
    try:
        output, _ = await asyncio.wait_for(smoke_test.communicate(), timeout=60)
    finally:
        was_an_engine_left = end_an_engine_left_running(engine_process_id_path)
    assert smoke_test.returncode is not None
    # Whatever the script finds, it leaves no engine behind: one stayed for good after each run
    # that failed, some 60 MB each.
    assert engine_process_id_path.exists()
    assert not was_an_engine_left, output.decode()
    return smoke_test.returncode, output.decode()


@contextlib.asynccontextmanager
async def players_own_app_running(tmp_path: Path) -> AsyncIterator[str]:
    """The player's own app beside the one under test: its engine goes on writing its log."""
    log_path = tmp_path / "player" / "Library" / "Logs" / "LeagueasyMode" / "engine.log"
    log_path.parent.mkdir(parents=True)
    overlay_url = unused_local_url()
    log_path.write_text(f"LEAGUEASYMODE_OVERLAY_URL={overlay_url}/\n")

    async def write_log() -> None:
        while True:
            with log_path.open("a") as log_file:
                log_file.write("INFO a line of a game being played\n")
            await asyncio.sleep(0.1)

    writing = asyncio.create_task(write_log())
    try:
        yield overlay_url
    finally:
        writing.cancel()


async def test_an_app_that_loads_its_page_and_quits_cleanly_passes(tmp_path: Path) -> None:
    exit_status, output = await run_smoke_test(tmp_path, loads_the_page=True)
    assert exit_status == 0, output
    assert "the app's window loaded the overlay page" in output
    assert "no engine was left running" in output


async def test_an_app_whose_window_never_loads_the_page_fails(tmp_path: Path) -> None:
    # It passed: the script fetched the page itself, and asked of the app only that it lived.
    exit_status, output = await run_smoke_test(tmp_path, loads_the_page=False)
    assert exit_status == 1, output
    assert "FAILED: the app's window did not load the overlay page" in output


async def test_the_players_own_running_app_is_not_taken_for_the_one_under_test(
    tmp_path: Path,
) -> None:
    # Its log is written to all the time, and its engine's address was taken for the test's: the
    # test then waited for the player's engine to stop, and failed.
    async with players_own_app_running(tmp_path) as players_overlay_url:
        exit_status, output = await run_smoke_test(tmp_path, loads_the_page=True)
    assert exit_status == 0, output
    assert players_overlay_url not in output
