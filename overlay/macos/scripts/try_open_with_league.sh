#!/bin/sh
# Tries the menu's "Open with League" for real, with the Mac's own launchd, on CI's Mac:
#
#     overlay/macos/scripts/try_open_with_league.sh <LeagueasyMode.app>
#
# It turns the switch on through the app itself (`--open-with-league on`), starts a program named
# as League's client is, and waits for launchd to open the app, which must not come to the front.
# Then it quits the app, which must stay closed at the next look, starts the client anew, which must
# open the app again, and turns the switch off, which must leave nothing behind.
#
# It should take about a minute and a half, most of it the wait for launchd's first look. Every wait
# has its limit, 185 seconds in all with the last one while it cleans up, so it ends by itself after a
# little over three minutes at the very most; CI gives it five. Whatever happens, the agent, the app
# and the stand-in client are gone when it ends.
#
# It works on the user's own home folder and settings, as launchd and `open` do, so it runs only
# where CI=true, as on GitHub's machines, and not beside a League client, the app or an agent that
# is there already.
#
# Exit 0: it works. Exit 1: it does not; a line with FAILED says which step. Exit 64: bad arguments.
# Exit 69: not a machine to try it on.
#
# POSIX sh.
set -eu

# How long launchd has for its first look, a minute after it took the agent, and the app to start.
LOOK_SECONDS=${TRY_OPEN_WITH_LEAGUE_LOOK_SECONDS:-90}
# How long the app has to start its engine, to quit and to be opened by a look, and launchd to look
# when it is asked to.
APP_SECONDS=${TRY_OPEN_WITH_LEAGUE_APP_SECONDS:-15}
# How long the app is watched for not being opened.
CLOSED_SECONDS=${TRY_OPEN_WITH_LEAGUE_CLOSED_SECONDS:-5}

[ $# -eq 1 ] || { echo "try_open_with_league: usage: overlay/macos/scripts/try_open_with_league.sh <LeagueasyMode.app>" >&2; exit 64; }
[ "${CI:-}" = true ] || { echo "try_open_with_league: it changes this user's settings, so it runs only where CI=true" >&2; exit 69; }
app=$(cd "$1" && pwd)
program="$app/Contents/MacOS/LeagueasyOverlay"
bundle=io.github.nickharder.leagueasymode
user=$(id -u)
target="gui/$user/$bundle.open-with-league"
agent="$HOME/Library/LaunchAgents/$bundle.open-with-league.plist"
data="$HOME/Library/Application Support/LeagueasyMode"
note="$data/open-with-league.note"
engine_log="$HOME/Library/Logs/LeagueasyMode/engine.log"

app_runs() {
  pgrep -x -U "$user" 'LeagueasyOverla.*' > /dev/null
}
app_is_closed() {
  ! app_runs
}
# Whether the app got as far as starting its engine, by when it answers a request to quit.
app_has_started() {
  [ "$engine_log" -nt "$work_directory/before-the-look" ]
}
# Waits until a command succeeds, for so many seconds at most.
wait_until() {
  seconds_left=$1
  shift
  until "$@"; do
    [ "$seconds_left" -gt 0 ] || return 1
    seconds_left=$((seconds_left - 1))
    sleep 1
  done
}
# How often launchd has run the agent.
look_count() {
  launchctl print "$target" | sed -n 's/^[[:space:]]*runs = \([0-9][0-9]*\).*/\1/p'
}
has_looked_again() {
  [ "$(look_count)" -gt "$looks_before" ]
}
# Has launchd run the agent now, and waits until it has: it starts no job twice within ten seconds.
look_now() {
  looks_before=$(look_count)
  launchctl kickstart "$target" || true
  wait_until "$APP_SECONDS" has_looked_again
}
fail() {
  echo "try_open_with_league: FAILED: $1" >&2
  echo "try_open_with_league: the note: $(cat "$note" 2>/dev/null || echo none)" >&2
  launchctl print "$target" >&2 2>&1 || echo "try_open_with_league: launchd has no agent" >&2
  pgrep -l -U "$user" 'League' >&2 || true
  exit 1
}
start_client() {
  touch "$work_directory/before-the-look"
  "$work_directory/$1" &
  client_pid=$!
}
stop_client() {
  if [ -n "$client_pid" ]; then
    kill "$client_pid" 2>/dev/null || true
    wait "$client_pid" 2>/dev/null || true
    client_pid=""
  fi
}
quit_app() {
  pkill -TERM -x -U "$user" 'LeagueasyOverla.*' || true
  wait_until "$APP_SECONDS" app_is_closed
}

if app_runs || pgrep -x -U "$user" 'LeagueClient(Ux)?' > /dev/null || [ -e "$agent" ]; then
  echo "try_open_with_league: League's client, the app or the agent is there already" >&2
  exit 69
fi

work_directory=$(mktemp -d)
client_pid=""
# The agent first, so that it opens nothing more; then the app, what it started, and the rest. Said
# twice, for the app may be what does not work.
clean_up() {
  "$program" --open-with-league off > /dev/null 2>&1 || true
  launchctl bootout "$target" > /dev/null 2>&1 || true
  rm -f "$agent" "$data/Open LeagueasyMode with League" "$note"
  stop_client
  quit_app || true
  pkill -KILL -f "$app/Contents" || true
  for setting in checksForUpdates hasShownHowToUse; do
    defaults delete "$bundle" "$setting" > /dev/null 2>&1 || true
  done
  rm -rf "$work_directory"
}
trap clean_up EXIT
trap 'exit 1' HUP INT TERM

# The app that is opened is not to install another build, or to open a browser.
defaults write "$bundle" checksForUpdates -bool NO
defaults write "$bundle" hasShownHowToUse -bool YES
# Two programs of our own, since a copy of a Mac's own program may not run under another name.
echo '#include <unistd.h>
int main(void) { sleep(600); return 0; }' > "$work_directory/client.c"
for name in LeagueClientUx LeagueClient; do
  cc -o "$work_directory/$name" "$work_directory/client.c"
done

state=$("$program" --open-with-league on)
[ "$state" = on ] || fail "turned on, the switch says: $state"
launchctl print "$target" > /dev/null 2>&1 || fail "launchd does not have the agent"
echo "try_open_with_league: launchd has the agent"

start_client LeagueClientUx
wait_until "$LOOK_SECONDS" app_runs || fail "the app was not opened within ${LOOK_SECONDS}s of the client"
echo "try_open_with_league: the app was opened with the client"
wait_until "$APP_SECONDS" app_has_started || fail "the app that was opened did not start its engine"
case $(lsappinfo info -only name "$(lsappinfo front)" 2>/dev/null || true) in
  *LeagueasyMode*) fail "the app came to the front" ;;
esac

quit_app || fail "the app did not quit when asked"
look_now || fail "launchd does not run the agent when asked"
sleep "$CLOSED_SECONDS"
app_is_closed || fail "the app was opened again after it was quit"
echo "try_open_with_league: the app stayed closed once it was quit"

stop_client
start_client LeagueClient
look_now || fail "launchd does not run the agent when asked"
wait_until "$APP_SECONDS" app_runs || fail "the app was not opened with a client started anew"
echo "try_open_with_league: the app was opened with a client started anew"

state=$("$program" --open-with-league off)
[ "$state" = off ] || fail "turned off, the switch says: $state"
if launchctl print "$target" > /dev/null 2>&1; then
  fail "launchd still has the agent"
fi
for left_behind in "$agent" "$data/Open LeagueasyMode with League" "$note"; do
  [ ! -e "$left_behind" ] || fail "left behind: $left_behind"
done
echo "try_open_with_league: turned off, nothing was left behind"
