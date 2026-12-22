"""The look launchd takes once a minute for "Open with League" (`open_with_league.sh`).

The script runs on a Mac, by launchd. What it decides can be checked anywhere: here it runs under
the shells of this machine, with stand-ins for the process list, the clock, `open` and `launchctl`.
What the names it looks for match is checked against real processes.
"""

import contextlib
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import pytest

from leagueasymode.config import REPOSITORY_ROOT
from leagueasymode.league_client import CLIENT_PROCESS_NAME

LOOK_SCRIPT: Final = REPOSITORY_ROOT / "overlay/macos/Resources/open_with_league.sh"
INFO_PLIST: Final = REPOSITORY_ROOT / "overlay/macos/Info.plist.in"
APP_PROCESS_NAME: Final = "LeagueasyOverlay"
AGENT_LABEL: Final = "io.github.nickharder.leagueasymode.open-with-league"
PLAYER_ID: Final = 501
NOW_SECONDS: Final = 1_766_433_600
# macOS's own sh is bash, asked to keep to POSIX; Linux's is often dash.
SHELLS: Final = (("sh",), ("bash", "--posix"))

# The stand-ins, first on the script's PATH. The Mac's process list keeps the first 16 characters of
# a name, and `pgrep -x` wants the whole of what is kept to match.
PGREP_STAND_IN: Final = """#!/bin/sh
for argument in "$@"; do pattern=$argument; done
[ -z "$PGREP_FAILS" ] || exit 3
found=$(awk '{ print $1, substr($2, 1, 16) }' "$STAND_INS/processes" |
  grep -E "^[0-9]+ ($pattern)\\$") || exit 1
case " $* " in *" -o "*) found=$(echo "$found" | head -n 1) ;; esac
echo "$found" | cut -d ' ' -f 1
"""
PS_STAND_IN: Final = """#!/bin/sh
for argument in "$@"; do process=$argument; done
awk -v process="$process" '$1 == process { printf "%12s\\n", $3 }' "$STAND_INS/processes"
"""
DATE_STAND_IN: Final = """#!/bin/sh
[ "$*" = +%s ] && cat "$STAND_INS/now"
"""
ID_STAND_IN: Final = f"""#!/bin/sh
[ "$*" = -u ] && echo {PLAYER_ID}
"""
CALL_STAND_IN: Final = """#!/bin/sh
echo "${0##*/} $*" >> "$STAND_INS/calls"
"""


def write_program(program_path: Path, text: str) -> None:
    program_path.write_text(text)
    program_path.chmod(0o755)


@dataclass
class PlayersMac:
    """A player's home folder with the switch on, the app, and what runs beside them."""

    folder: Path
    shell: tuple[str, ...]
    processes: list[str] = field(default_factory=list)
    now_seconds: int = NOW_SECONDS

    def __post_init__(self) -> None:
        self.stand_ins.mkdir()
        for name, text in {
            "pgrep": PGREP_STAND_IN,
            "ps": PS_STAND_IN,
            "date": DATE_STAND_IN,
            "id": ID_STAND_IN,
            "open": CALL_STAND_IN,
            "launchctl": CALL_STAND_IN,
        }.items():
            write_program(self.stand_ins / name, text)
        self.app.mkdir(parents=True)
        self.note.parent.mkdir(parents=True)
        self.agent.parent.mkdir(parents=True)
        self.agent.write_text("a property list")
        shutil.copy(LOOK_SCRIPT, self.program)

    @property
    def stand_ins(self) -> Path:
        return self.folder / "stand-ins"

    @property
    def app(self) -> Path:
        return self.folder / "The Applications" / "LeagueasyMode.app"

    @property
    def program(self) -> Path:
        return self.note.parent / "Open LeagueasyMode with League"

    @property
    def note(self) -> Path:
        return self.folder / "Application Support" / "LeagueasyMode" / "open-with-league.note"

    @property
    def agent(self) -> Path:
        return self.folder / "LaunchAgents" / f"{AGENT_LABEL}.plist"

    def client_runs(self, *, for_text: str, process_id: int = 700) -> None:
        """League's client as a Mac lists it: its engine, its window and the window's helpers."""
        self.processes = [
            "612 RiotClientServices 03:10:00",
            f"{process_id} LeagueClient {for_text}",
            f"{process_id + 9} LeagueClientUx 00:03",
            f"{process_id + 12} LeagueClientUxHelper 00:02",
        ]

    def look(self, *, pgrep_fails: bool = False) -> list[str]:
        """Run the script as launchd does, and return what it opened and what it told launchd."""
        (self.stand_ins / "processes").write_text("".join(f"{line}\n" for line in self.processes))
        (self.stand_ins / "now").write_text(f"{self.now_seconds}\n")
        calls = self.stand_ins / "calls"
        calls.write_text("")
        finished = subprocess.run(  # noqa: S603  the project's own script, under a shell of this machine
            [*self.shell, self.program, self.app, self.note, self.agent],
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
            env={
                "PATH": f"{self.stand_ins}:/usr/bin:/bin:/usr/sbin:/sbin",
                "STAND_INS": str(self.stand_ins),
                "PGREP_FAILS": "yes" if pgrep_fails else "",
            },
        )
        assert finished.stdout + finished.stderr == ""
        return calls.read_text().splitlines()

    @property
    def opens_the_app(self) -> list[str]:
        return [f"open -g {self.app}"]


@pytest.fixture(params=SHELLS, ids=lambda shell: shell[0])
def players_mac(request: pytest.FixtureRequest, tmp_path: Path) -> PlayersMac:
    return PlayersMac(tmp_path, request.param)


def test_the_app_is_opened_in_the_background_when_the_client_runs(players_mac: PlayersMac) -> None:
    players_mac.client_runs(for_text="00:20")
    assert players_mac.look() == players_mac.opens_the_app
    # With how often it has been opened since the client was started.
    assert players_mac.note.read_text() == f"opened {NOW_SECONDS} 1\n"


def test_nothing_is_opened_without_the_client(players_mac: PlayersMac) -> None:
    # The Riot launcher, which can run all day, is not League's client, nor is the game.
    players_mac.processes = [
        "612 RiotClientServices 03:10:00",
        "613 RiotClientUx 03:10:00",
        "614 LeagueofLegends 10:00",
        "615 MyLeagueClient 10:00",
    ]
    assert players_mac.look() == []
    assert not players_mac.note.exists()


def test_a_second_copy_is_never_opened(players_mac: PlayersMac) -> None:
    players_mac.client_runs(for_text="00:20")
    players_mac.processes.append(f"900 {APP_PROCESS_NAME} 01:00:00")
    assert players_mac.look() == []


def test_an_app_that_cannot_be_looked_for_is_not_opened(players_mac: PlayersMac) -> None:
    players_mac.client_runs(for_text="00:20")
    assert players_mac.look(pgrep_fails=True) == []


@pytest.mark.parametrize(
    ("client_age_text", "client_age_seconds"),
    [("00:59", 59), ("59:08", 3548), ("08:09:07", 29_347), ("02-01:00:09", 176_409)],
)
def test_an_app_the_player_quit_stays_closed_until_the_client_is_started_anew(
    players_mac: PlayersMac, client_age_text: str, client_age_seconds: int
) -> None:
    client_started_at = NOW_SECONDS - client_age_seconds
    players_mac.client_runs(for_text=client_age_text)
    players_mac.note.write_text(f"quit {client_started_at + 5}\n")
    assert players_mac.look() == []
    players_mac.note.write_text(f"quit {client_started_at - 5}\n")
    assert players_mac.look() == players_mac.opens_the_app


def test_a_client_that_opens_its_window_again_after_a_game_was_not_started_anew(
    players_mac: PlayersMac,
) -> None:
    # The client can close its window during a game and open it again after; its engine goes on.
    players_mac.client_runs(for_text="45:00")
    players_mac.note.write_text(f"quit {NOW_SECONDS - 600}\n")
    assert players_mac.look() == []


def test_an_app_that_crashed_is_opened_again(players_mac: PlayersMac) -> None:
    # A crash writes nothing: the note still says when the app was opened.
    players_mac.client_runs(for_text="45:00")
    players_mac.note.write_text(f"opened {NOW_SECONDS - 1200}\n")
    assert players_mac.look() == players_mac.opens_the_app


def test_an_app_that_an_update_restarts_or_that_crashes_at_once_is_given_five_minutes(
    players_mac: PlayersMac,
) -> None:
    players_mac.client_runs(for_text="45:00")
    players_mac.note.write_text(f"opened {NOW_SECONDS - 299}\n")
    assert players_mac.look() == []
    players_mac.now_seconds += 1
    assert players_mac.look() == players_mac.opens_the_app
    players_mac.now_seconds += 60
    assert players_mac.look() == []


def test_an_app_that_crashes_whenever_it_is_opened_is_opened_three_times_for_one_client(
    players_mac: PlayersMac,
) -> None:
    def minutes_of_openings(client_started_at: int) -> list[int]:
        """Look once a minute for half an hour, and return the minutes the app was opened in."""
        minutes: list[int] = []
        for minute in range(30):
            players_mac.now_seconds = client_started_at + 20 + 60 * minute
            players_mac.client_runs(for_text=f"{minute:02}:20")
            if players_mac.look() == players_mac.opens_the_app:
                minutes.append(minute)
        return minutes

    assert minutes_of_openings(NOW_SECONDS) == [0, 5, 10]
    # The next start of the client may find another build of the app.
    assert minutes_of_openings(NOW_SECONDS + 4 * 3600) == [0, 5, 10]


@pytest.mark.parametrize("count_text", ["", " x", " 1 2"])
def test_an_app_opened_by_hand_that_crashed_is_opened_three_times_more(
    players_mac: PlayersMac, count_text: str
) -> None:
    # The app's own note, of a start by hand or by an update, counts nothing; nor a damaged one.
    players_mac.client_runs(for_text="02:00:00")
    players_mac.note.write_text(f"opened {NOW_SECONDS - 3600}{count_text}\n")
    openings = [players_mac.look()]
    for _ in range(4):
        players_mac.now_seconds += 300
        openings.append(players_mac.look())
    assert openings == [players_mac.opens_the_app] * 3 + [[]] * 2


@pytest.mark.parametrize("damaged_note", ["", "\n", "quit", "quit soon\n", "opened 12x\n"])
def test_a_damaged_note_does_not_keep_the_app_closed(
    players_mac: PlayersMac, damaged_note: str
) -> None:
    players_mac.client_runs(for_text="00:20")
    players_mac.note.write_text(damaged_note)
    assert players_mac.look() == players_mac.opens_the_app


def test_an_app_that_was_moved_away_ends_the_look_quietly(players_mac: PlayersMac) -> None:
    players_mac.client_runs(for_text="00:20")
    players_mac.app.rmdir()
    assert players_mac.look() == []
    assert players_mac.note.read_text() == f"missing {NOW_SECONDS}\n"
    # The day it was first missed is kept, and nothing is taken away within the week.
    players_mac.now_seconds += 7 * 24 * 3600 - 1
    assert players_mac.look() == []
    assert players_mac.note.read_text() == f"missing {NOW_SECONDS}\n"
    assert players_mac.agent.exists()


def test_a_week_after_the_app_was_deleted_the_agent_takes_itself_away(
    players_mac: PlayersMac,
) -> None:
    players_mac.app.rmdir()
    players_mac.note.write_text(f"missing {NOW_SECONDS - 7 * 24 * 3600}\n")
    assert players_mac.look() == [f"launchctl bootout gui/{PLAYER_ID}/{AGENT_LABEL}"]
    left_behind = [players_mac.agent, players_mac.note, players_mac.program]
    assert [path for path in left_behind if path.exists()] == []


def test_an_app_that_is_back_is_opened_and_its_next_absence_counts_anew(
    players_mac: PlayersMac,
) -> None:
    players_mac.note.write_text(f"missing {NOW_SECONDS - 6 * 24 * 3600}\n")
    assert players_mac.look() == []
    assert not players_mac.note.exists()
    players_mac.client_runs(for_text="00:20")
    assert players_mac.look() == players_mac.opens_the_app


def test_an_app_that_was_quit_and_out_of_its_place_for_a_while_stays_closed(
    players_mac: PlayersMac,
) -> None:
    # Moved about in Finder, replaced by a newer copy, or on a disk that was away for a moment.
    players_mac.client_runs(for_text="45:00")
    players_mac.note.write_text(f"quit {NOW_SECONDS - 600}\n")
    players_mac.app.rmdir()
    assert players_mac.look() == []
    players_mac.app.mkdir()
    players_mac.now_seconds += 60
    assert players_mac.look() == []
    assert players_mac.note.read_text() == f"quit {NOW_SECONDS - 600}\n"
    players_mac.client_runs(for_text="00:20")
    assert players_mac.look() == players_mac.opens_the_app


def test_an_app_that_was_quit_and_deleted_is_waited_for_a_week_too(
    players_mac: PlayersMac,
) -> None:
    players_mac.note.write_text(f"quit {NOW_SECONDS - 600}\n")
    players_mac.app.rmdir()
    assert players_mac.look() == []
    players_mac.now_seconds += 7 * 24 * 3600 - 1
    assert players_mac.look() == []
    assert players_mac.agent.exists()
    players_mac.now_seconds += 1
    assert players_mac.look() == [f"launchctl bootout gui/{PLAYER_ID}/{AGENT_LABEL}"]
    assert not players_mac.note.exists()


def test_deleting_the_agents_file_by_hand_is_enough(players_mac: PlayersMac) -> None:
    players_mac.client_runs(for_text="00:20")
    players_mac.agent.unlink()
    assert players_mac.look() == [f"launchctl bootout gui/{PLAYER_ID}/{AGENT_LABEL}"]
    assert not players_mac.program.exists()


def test_an_app_that_quits_during_the_look_stays_closed(players_mac: PlayersMac) -> None:
    # It runs when the look begins and has gone, its note written, when the look asks for it.
    players_mac.client_runs(for_text="45:00")
    players_mac.note.write_text(f"opened {NOW_SECONDS - 1200}\n")
    quitting = f'echo "quit {NOW_SECONDS}" > "{players_mac.note}"\n'
    write_program(
        players_mac.stand_ins / "pgrep", PGREP_STAND_IN.replace("found=", quitting + "found=", 1)
    )
    assert players_mac.look() == []


@contextlib.contextmanager
def running_programs(folder: Path, names: list[str]) -> Iterator[dict[str, int]]:
    """Real processes of these names, by name, for as long as the block runs."""
    programs: dict[str, subprocess.Popen[bytes]] = {}
    try:
        for name in names:
            shutil.copy("/bin/sleep", folder / name)
            programs[name] = subprocess.Popen([folder / name, "60"])  # noqa: S603  a copy of sleep
        yield {name: program.pid for name, program in programs.items()}
    finally:
        for program in programs.values():
            program.kill()
            program.wait()


@pytest.mark.skipif(
    sys.platform == "darwin",
    reason="a copy of a Mac's own program may not run; try_open_with_league.sh looks there",
)
def test_the_names_looked_for_match_the_client_and_the_app_and_nothing_near_them(
    tmp_path: Path,
) -> None:
    client_pattern, app_pattern = re.findall(r"pgrep .*'(.+?)'", LOOK_SCRIPT.read_text())
    client_names = {CLIENT_PROCESS_NAME, "LeagueClient"}
    other_names = {"LeagueClientUx Helper", "RiotClientServices", "RiotClientUx", "LeagueofLegends"}
    with running_programs(
        tmp_path, sorted(client_names | other_names | {APP_PROCESS_NAME})
    ) as process_ids:
        found = {}
        for pattern in (client_pattern, app_pattern):
            search = subprocess.run(  # noqa: S603  the pattern of the project's own script
                ["/usr/bin/pgrep", "-x", pattern], capture_output=True, text=True, check=True
            )
            found_ids = {int(process_id) for process_id in search.stdout.split()}
            found[pattern] = {name for name, number in process_ids.items() if number in found_ids}
    assert found == {client_pattern: client_names, app_pattern: {APP_PROCESS_NAME}}


def test_the_app_is_looked_for_by_the_name_of_its_program() -> None:
    info_text = INFO_PLIST.read_text()
    assert f"<key>CFBundleExecutable</key>\n\t<string>{APP_PROCESS_NAME}</string>" in info_text
