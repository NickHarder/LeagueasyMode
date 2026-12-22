#!/bin/sh
# Starts the engine a built LeagueasyMode.app carries, the way the app does, and fetches its pages:
#
#     overlay/macos/scripts/smoke_test_app.sh <LeagueasyMode.app>
#
# The engine runs as a new player's would: from an empty home folder, so from an empty uv cache too,
# with no settings and no application files. It runs the bundled uv with the arguments OverlayCore's
# EngineCommand gives (its unit tests hold them), waits for the line with the overlay's address,
# then fetches the overlay, the last game and the settings, which must all come from the wheel.
#
# Then it starts the app itself, Contents/MacOS/LeagueasyOverlay, which the steps above never run:
# a build that crashed while starting passed them, was published and installed itself. The app runs
# from the same empty home folder, with its update check off so that it cannot replace itself, waits
# for its engine to announce its address in the engine's log, must load the overlay page in its own
# window, is asked to quit (SIGTERM, which the app answers by quitting as from its menu), and must
# leave no engine behind. This part needs a login session with a window server, as CI's macOS
# runners have, and puts a second LeagueasyMode in the menu bar for a few seconds:
# SMOKE_TEST_ENGINE_ONLY=1 leaves it out.
#
# Exit 0: the engine started and served every page, and the app started, ran its engine and quit
# cleanly. Exit 1: one of them did not; for the app, a line with FAILED says which step, and the
# app's output and its engine's log follow it. Exit 64: bad arguments.
#
# POSIX sh.
set -eu

STARTUP_SECONDS=180
# How long the app has to load the overlay page once its engine announced, and how long it then
# stays up, to catch a crash on showing it. The script's own tests give it less of each
# (tests/test_app_smoke_script.py).
PAGE_SECONDS=${SMOKE_TEST_PAGE_SECONDS:-60}
SETTLE_SECONDS=${SMOKE_TEST_SETTLE_SECONDS:-5}
# How long the app has to quit once asked, and its engine to stop after it.
QUIT_SECONDS=30
# The same after a failure, when all that is left to do is to stop what this script started.
CLEANUP_SECONDS=10
PAGES="/ summary.html trends.html settings.html how-to-use.html state history preferences"

[ $# -eq 1 ] || { echo "smoke_test_app: usage: overlay/macos/scripts/smoke_test_app.sh <LeagueasyMode.app>" >&2; exit 64; }
app=$(cd "$1" && pwd)
contents="$app/Contents"
engine_directory="$contents/Resources/engine"
wheel=$(find "$engine_directory" -name '*.whl' | sort | tail -n 1)
[ -n "$wheel" ] || { echo "smoke_test_app: no wheel in $engine_directory" >&2; exit 1; }
python_version=$(cat "$engine_directory/python-version")

plutil -lint "$contents/Info.plist"
codesign --verify --strict --deep "$app"
[ -s "$contents/Resources/AppIcon.icns" ] || { echo "smoke_test_app: no AppIcon.icns in the app" >&2; exit 1; }

# The player's real logs' folder, where the app's engine log goes if the app does not follow the
# home folder it is given below. The player's own app may be running and writing a log there; the
# app under test would start a new one, another file with another number.
real_log="${HOME:-/nonexistent}/Library/Logs/LeagueasyMode/engine.log"
# A file's number on its disk (its inode), or nothing when there is no such file.
file_number() {
  ls -i "$1" 2>/dev/null | awk '{ print $1 }'
}
work_directory=$(mktemp -d)
mkdir "$work_directory/home"
cd "$work_directory"
# Where uv keeps things follows the home folder, unless one of these says otherwise.
unset UV_CACHE_DIR UV_TOOL_DIR UV_PYTHON_INSTALL_DIR
HOME="$work_directory/home" "$contents/Helpers/uv" tool run --from "$wheel" \
  --constraints "$engine_directory/constraints.txt" --python "$python_version" \
  leagueasymode run > "$work_directory/engine.out" 2> "$work_directory/engine.err" &
engine_pid=$!
app_pid=""
app_home="$work_directory/home"
# Whatever happens, nothing this script started is left running. The app is asked to quit first,
# for it then stops its engine; killed at once, it left its engine running for good. An app that
# does not quit is killed, and its engine, whose Python is in the test's home folder, found by that.
stop_everything() {
  kill "$engine_pid" 2>/dev/null || true
  if [ -n "$app_pid" ]; then
    kill -TERM "$app_pid" 2>/dev/null || true
    waited_seconds=0
    while kill -0 "$app_pid" 2>/dev/null && [ "$waited_seconds" -lt "$CLEANUP_SECONDS" ]; do
      sleep 1
      waited_seconds=$((waited_seconds + 1))
    done
    kill -9 "$app_pid" 2>/dev/null || true
  fi
  pkill -f "$app_home" 2>/dev/null || true
}
trap stop_everything EXIT

overlay_url=""
waited_seconds=0
while [ -z "$overlay_url" ]; do
  if ! kill -0 "$engine_pid" 2>/dev/null; then
    echo "smoke_test_app: the engine stopped before it announced its address" >&2
    cat "$work_directory/engine.err" >&2
    exit 1
  fi
  if [ "$waited_seconds" -ge "$STARTUP_SECONDS" ]; then
    echo "smoke_test_app: no address after ${STARTUP_SECONDS}s" >&2
    cat "$work_directory/engine.err" >&2
    exit 1
  fi
  sleep 1
  waited_seconds=$((waited_seconds + 1))
  overlay_url=$(sed -n 's/^LEAGUEASYMODE_OVERLAY_URL=//p' "$work_directory/engine.out")
done
echo "smoke_test_app: the engine announced $overlay_url after ${waited_seconds}s"

for page in $PAGES; do
  [ "$page" = / ] && page=""
  curl --fail --silent --show-error --output /dev/null "$overlay_url$page"
  echo "smoke_test_app: served /$page"
done

kill "$engine_pid" 2>/dev/null || true
wait "$engine_pid" 2>/dev/null || true

if [ "${SMOKE_TEST_ENGINE_ONLY:-}" = 1 ]; then
  echo "smoke_test_app: SMOKE_TEST_ENGINE_ONLY=1, so the app itself was not started"
  exit 0
fi

# The app itself. Its home folder is the empty one above, for the app (CFFIXED_USER_HOME) and for
# its engine and uv (HOME), which find the cache the engine above filled. The three settings are
# given as arguments, which the app's defaults read first: no update check, so that the app under
# test cannot install another build over itself, and no How to use page opened in a browser.
app_log="$app_home/Library/Logs/LeagueasyMode/engine.log"
players_log_number=$(file_number "$real_log")
HOME="$app_home" CFFIXED_USER_HOME="$app_home" "$contents/MacOS/LeagueasyOverlay" \
  -checksForUpdates NO -installsUpdatesAutomatically NO -hasShownHowToUse YES \
  > "$work_directory/app.out" 2> "$work_directory/app.err" &
app_pid=$!

# The log of the app's engine: in the home folder the app was given, or a new one in the real one if
# the app did not follow it; nothing until there is one.
app_engine_log() {
  if [ -f "$app_log" ]; then
    echo "$app_log"
  elif [ "$(file_number "$real_log")" != "$players_log_number" ]; then
    echo "$real_log"
  fi
}

# The address the app's engine announced in its log.
announced_by_app() {
  log=$(app_engine_log)
  if [ -n "$log" ]; then
    sed -n 's/^LEAGUEASYMODE_OVERLAY_URL=//p' "$log" | tail -n 1
  fi
}

# Whether the overlay page loaded in the app's window. The engine's log says who asked for what: the
# page asks for its script, and of all that asks here only the app's web view is an AppleWebKit.
page_was_loaded() {
  grep -q '"GET /overlay\.js HTTP/[0-9.]*" [23][0-9][0-9] .*AppleWebKit' "$(app_engine_log)"
}

# What the app and its engine said, for a failure's report.
show_app_output() {
  echo "smoke_test_app: the app's own output:" >&2
  cat "$work_directory/app.out" "$work_directory/app.err" >&2 || true
  log=$(app_engine_log)
  if [ -n "$log" ]; then
    echo "smoke_test_app: $log:" >&2
    cat "$log" >&2 || true
  fi
}

app_overlay_url=""
waited_seconds=0
while [ -z "$app_overlay_url" ]; do
  if ! kill -0 "$app_pid" 2>/dev/null; then
    echo "smoke_test_app: FAILED: the app stopped before its engine announced its address" >&2
    show_app_output
    exit 1
  fi
  if [ "$waited_seconds" -ge "$STARTUP_SECONDS" ]; then
    echo "smoke_test_app: FAILED: the app's engine announced no address in ${STARTUP_SECONDS}s" >&2
    show_app_output
    exit 1
  fi
  sleep 1
  waited_seconds=$((waited_seconds + 1))
  app_overlay_url=$(announced_by_app)
done
echo "smoke_test_app: the app's engine announced $app_overlay_url after ${waited_seconds}s"
if ! curl --fail --silent --show-error --output /dev/null "$app_overlay_url"; then
  echo "smoke_test_app: FAILED: the app's engine did not serve the overlay page at $app_overlay_url" >&2
  show_app_output
  exit 1
fi

waited_seconds=0
while ! page_was_loaded; do
  if ! kill -0 "$app_pid" 2>/dev/null; then
    echo "smoke_test_app: FAILED: the app stopped before its window loaded the overlay page" >&2
    show_app_output
    exit 1
  fi
  if [ "$waited_seconds" -ge "$PAGE_SECONDS" ]; then
    echo "smoke_test_app: FAILED: the app's window did not load the overlay page in ${PAGE_SECONDS}s" >&2
    show_app_output
    exit 1
  fi
  sleep 1
  waited_seconds=$((waited_seconds + 1))
done
echo "smoke_test_app: the app's window loaded the overlay page after ${waited_seconds}s"

sleep "$SETTLE_SECONDS"
if ! kill -0 "$app_pid" 2>/dev/null; then
  echo "smoke_test_app: FAILED: the app stopped within ${SETTLE_SECONDS}s of loading the overlay page" >&2
  show_app_output
  exit 1
fi

# Ask the app to quit, and end it for good if it has not after QUIT_SECONDS, so that the wait below
# always returns; its exit status then says which of the two ended it (137 is the kill).
kill -TERM "$app_pid"
( sleep "$QUIT_SECONDS"; kill -9 "$app_pid" ) > /dev/null 2>&1 &
watchdog_pid=$!
app_status=0
wait "$app_pid" || app_status=$?
kill "$watchdog_pid" 2>/dev/null || true
wait "$watchdog_pid" 2>/dev/null || true
if [ "$app_status" -ne 0 ]; then
  echo "smoke_test_app: FAILED: the app did not quit cleanly when asked (exit $app_status; 137 means it had to be killed after ${QUIT_SECONDS}s)" >&2
  show_app_output
  exit 1
fi
echo "smoke_test_app: the app quit when asked"

# The app's engine must stop with it: no process of the test's home folder, where uv keeps the
# engine's Python and program, and nothing answering at the engine's address.
waited_seconds=0
while pgrep -f "$app_home" >/dev/null 2>&1 \
  || curl --silent --max-time 2 --output /dev/null "$app_overlay_url" 2>/dev/null; do
  if [ "$waited_seconds" -ge "$QUIT_SECONDS" ]; then
    echo "smoke_test_app: FAILED: an engine was left running ${QUIT_SECONDS}s after the app quit:" >&2
    pgrep -fl "$app_home" >&2 || echo "smoke_test_app: (no process found; $app_overlay_url still answers)" >&2
    show_app_output
    exit 1
  fi
  sleep 1
  waited_seconds=$((waited_seconds + 1))
done
echo "smoke_test_app: no engine was left running"
