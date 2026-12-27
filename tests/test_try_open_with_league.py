"""CI's try of "Open with League" (`try_open_with_league.sh`), run against stand-ins.

Only a Mac can say whether the real switch works. What the script accepts and refuses, and that it
leaves nothing behind either way, can be checked on Linux: here the look is the real one, and the
app, `launchctl` and `open` are small programs that do as much as the script sees of them.
"""

import asyncio
import contextlib
import os
import shutil
import signal
import sys
from pathlib import Path
from typing import Final

import pytest

from leagueasymode.config import REPOSITORY_ROOT

TRY_SCRIPT: Final = REPOSITORY_ROOT / "overlay/macos/scripts/try_open_with_league.sh"
LOOK_SCRIPT: Final = REPOSITORY_ROOT / "overlay/macos/Resources/open_with_league.sh"

# A Mac's pgrep and pkill have no `-s`, by which these tests keep to what they started, and know a
# program by its first argument, which is "sh" for a stand-in that is a shell script. There, CI's
# `macos-app` job runs the script itself, with real programs.
pytestmark = pytest.mark.skipif(
    sys.platform == "darwin",
    reason="a Mac's pgrep cannot find the stand-ins; CI's Mac runs the script itself",
)

# The app: turns its switch on and off as asked, or starts, and when it is asked to quit leaves its
# note. Its agent's file holds the program and its arguments, one a line.
APP_STAND_IN: Final = """#!/bin/sh
app=$(cd "$(dirname "$0")/../.." && pwd)
data="$HOME/Library/Application Support/LeagueasyMode"
agent="$HOME/Library/LaunchAgents/io.github.nickharder.leagueasymode.open-with-league.plist"
look="$data/Open LeagueasyMode with League"
note="$data/open-with-league.note"
if [ "${1:-}" = --open-with-league ] && [ "$2" = on ]; then
  mkdir -p "$data" "${agent%/*}"
  cp "$STAND_INS/look" "$look"
  printf '%s\\n' "$look" "$app" "$note" "$agent" > "$agent"
  launchctl bootstrap "gui/$(id -u)" "$agent"
  echo "$STATE_WHEN_ON"
  exit
elif [ "${1:-}" = --open-with-league ]; then
  launchctl bootout "gui/$(id -u)/${agent##*/}"
  rm -f "$agent" "$look" "$note"
  echo off
  exit
fi
trap '[ ! -f "$agent" ] || echo "$NOTE_WHEN_QUIT $(date +%s)" > "$note"; exit 0' TERM
mkdir -p "$HOME/Library/Logs/LeagueasyMode"
echo started > "$HOME/Library/Logs/LeagueasyMode/engine.log"
while :; do sleep 0.1; done
"""
# launchd: has at most one agent, and runs it every second rather than every minute, but by itself
# only until the app has started: on a Mac the next look is most of a minute off, and here one that
# fell between the app's quitting and the script's seeing it closed would open it again unseen.
LAUNCHCTL_STAND_IN: Final = """#!/bin/sh
loaded="$STAND_INS/loaded"
look() {
  echo look >> "$STAND_INS/looks"
  { read -r program; read -r app; read -r note; read -r agent; } < "$loaded" || return 0
  "$program" "$app" "$note" "$agent"
}
case $1 in
  bootstrap)
    cp "$3" "$loaded"
    : > "$STAND_INS/looks"
    [ "$LAUNCHD_LOOKS" = yes ] || exit 0
    started="$HOME/Library/Logs/LeagueasyMode/engine.log"
    ( while sleep 1 && [ -f "$loaded" ] && [ ! -f "$started" ]; do look; done ) > /dev/null 2>&1 &
    ;;
  print) [ -f "$loaded" ] && printf '\\truns = %s\\n' "$(cat "$STAND_INS/looks" | wc -l)" ;;
  kickstart) look ;;
  bootout) rm -f "$loaded" ;;
esac
"""
OPEN_STAND_IN: Final = """#!/bin/sh
"$2/Contents/MacOS/LeagueasyOverlay" > /dev/null 2>&1 &
"""
CC_STAND_IN: Final = """#!/bin/sh
printf '#!/bin/sh\\nwhile :; do sleep 0.1; done\\n' > "$2"
chmod 755 "$2"
"""
LSAPPINFO_STAND_IN: Final = """#!/bin/sh
echo "\\"LSDisplayName\\"=\\"$APP_IN_FRONT\\""
"""
DEFAULTS_STAND_IN: Final = """#!/bin/sh
case $1 in
  write) touch "$STAND_INS/setting-$3" ;;
  delete) rm "$STAND_INS/setting-$3" ;;
esac
"""
# The machine's own, kept to what this test started: other tests run programs of these names too.
OWN_SESSION_STAND_IN: Final = """#!/bin/sh
exec "/usr/bin/${0##*/}" -s 0 "$@"
"""
OWN_SESSION_PKILL_STAND_IN: Final = """#!/bin/sh
signal=$1
shift
exec /usr/bin/pkill "$signal" -s 0 "$@"
"""


def write_program(program_path: Path, text: str) -> None:
    program_path.parent.mkdir(parents=True, exist_ok=True)
    program_path.write_text(text)
    program_path.chmod(0o755)


async def programs_left_running(session_id: int) -> str:
    """What still runs of everything a run of the script started, one a line."""
    search = await asyncio.create_subprocess_exec(
        *("pgrep", "-l", "-s", str(session_id), "League"), stdout=asyncio.subprocess.PIPE
    )
    programs, _ = await search.communicate()
    return programs.decode()


async def try_it(tmp_path: Path, **stand_in_settings: str) -> tuple[int, str]:
    """Run the script, check that it left nothing behind, and return its exit status and output."""
    app = tmp_path / "The app" / "LeagueasyMode.app"
    write_program(app / "Contents" / "MacOS" / "LeagueasyOverlay", APP_STAND_IN)
    stand_ins = tmp_path / "stand-ins"
    for name, text in {
        "launchctl": LAUNCHCTL_STAND_IN,
        "open": OPEN_STAND_IN,
        "cc": CC_STAND_IN,
        "lsappinfo": LSAPPINFO_STAND_IN,
        "defaults": DEFAULTS_STAND_IN,
        "pgrep": OWN_SESSION_STAND_IN,
        "pkill": OWN_SESSION_PKILL_STAND_IN,
    }.items():
        write_program(stand_ins / name, text)
    shutil.copy(LOOK_SCRIPT, stand_ins / "look")
    home = tmp_path / "home"
    home.mkdir()
    script = await asyncio.create_subprocess_exec(
        *(str(TRY_SCRIPT), str(app)),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env={
            "PATH": f"{stand_ins}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(home),
            "TMPDIR": str(tmp_path),
            "STAND_INS": str(stand_ins),
            "CI": "true",
            "TRY_OPEN_WITH_LEAGUE_LOOK_SECONDS": "3",
            "TRY_OPEN_WITH_LEAGUE_APP_SECONDS": "5",
            "TRY_OPEN_WITH_LEAGUE_CLOSED_SECONDS": "1",
            "STATE_WHEN_ON": "on",
            "NOTE_WHEN_QUIT": "quit",
            "LAUNCHD_LOOKS": "yes",
            "APP_IN_FRONT": "Finder",
            **stand_in_settings,
        },
        # A session of its own holds all it starts, whoever has let go of it.
        start_new_session=True,
    )
    try:
        output, _ = await asyncio.wait_for(script.communicate(), timeout=60)
        assert await programs_left_running(script.pid) == ""
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(script.pid, signal.SIGKILL)
    assert [
        path for path in stand_ins.iterdir() if path.name.startswith(("setting", "loaded"))
    ] == []
    assert [path.name for path in home.rglob("*") if "with" in path.name.lower()] == []
    assert script.returncode is not None
    return script.returncode, output.decode()


async def test_a_switch_that_works_passes(tmp_path: Path) -> None:
    exit_status, output = await try_it(tmp_path)
    assert exit_status == 0, output
    assert "the app was opened with the client\n" in output
    assert "stayed closed once it was quit" in output
    assert "the app was opened with a client started anew" in output
    assert "nothing was left behind" in output


@pytest.mark.parametrize(
    ("setting", "value", "failure"),
    [
        ("STATE_WHEN_ON", "not taken by macOS (launchctl 5)", "says: not taken by macOS"),
        ("LAUNCHD_LOOKS", "no", "the app was not opened within 3s of the client"),
        ("APP_IN_FRONT", "LeagueasyMode", "the app came to the front"),
        # An app that leaves no word that it was quit is taken for one that crashed long ago.
        ("NOTE_WHEN_QUIT", "crashed", "the app was opened again after it was quit"),
    ],
)
async def test_a_switch_that_does_not_work_fails_and_leaves_nothing_behind(
    tmp_path: Path, setting: str, value: str, failure: str
) -> None:
    exit_status, output = await try_it(tmp_path, **{setting: value})
    assert exit_status == 1, output
    assert "FAILED: " in output
    assert failure in output


async def test_it_leaves_a_players_own_mac_alone(tmp_path: Path) -> None:
    exit_status, output = await try_it(tmp_path, CI="")
    assert exit_status == 69, output
    assert not (tmp_path / "home" / "Library").exists()
