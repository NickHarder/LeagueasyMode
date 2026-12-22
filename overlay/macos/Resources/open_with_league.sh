#!/bin/sh
# Opens LeagueasyMode when League's client runs and LeagueasyMode does not: what the menu's "Open
# with League" has launchd run once a minute (OverlayCore's OpenWithLeagueAgent, whose tests hold
# the arguments). The app keeps a copy of this file beside its data, under a name that says what it
# is, since macOS lists a background item by its program's name:
#
#     "Open LeagueasyMode with League" <LeagueasyMode.app> <note> <the agent's property list>
#
# The note says, by a word and a time in seconds since 1970, what the app or this script did last:
#
#     quit <time>      The app was quit. It stays closed until League's client is started after that.
#     opened <time>    The app was opened, by this script or not, or an update restarts it. It is not
#                      opened again for five minutes: the update opens it itself, and an app that
#                      crashes while it starts does not do so over a game every minute. This script
#                      adds how often it has opened the app since the client was started: after the
#                      third time it leaves an app that keeps crashing closed until the client is
#                      started anew. An app that starts leaves such a note as it is.
#
# and in a line below that, which goes once the app is back:
#
#     missing <time>   The app was first found gone. A week later the agent takes itself away.
#
# An app that crashed leaves "opened", so it is opened again. To take the agent away by hand, delete
# its property list: the next look finds it gone and ends the agent.
#
# It writes nothing but the note, asks nothing of the network, and leaves nothing running.
#
# POSIX sh, with macOS's own tools.
set -u

SECONDS_BEFORE_OPENING_AGAIN=300
MOST_OPENINGS=3
SECONDS_BEFORE_GIVING_UP=604800

app=$1
note=$2
agent=$3
agent_file=${agent##*/}
label=${agent_file%.plist}
user=$(id -u)
now=$(date +%s)

# Removes the agent's three files, this copy of the script named by its place beside the note so that
# no other copy is, and ends the agent last: launchd stops this script with it.
take_away() {
  rm -f "$agent" "$note" "${note%/*}/${0##*/}"
  exec launchctl bootout "gui/$user/$label"
}

# Reads the note: its word, time and count, with no word for no note or for one that is not whole;
# and since when the app is missing, empty for one that is not.
read_note() {
  word=""
  missing_since=""
  [ -f "$note" ] || return 0
  while read -r line_word line_time line_count; do
    case $line_time in
      '' | *[!0-9]*) continue ;;
    esac
    if [ "$line_word" = missing ]; then
      missing_since=$line_time
    else
      word=$line_word
      noted_at=$line_time
      noted_openings=$line_count
    fi
  done < "$note"
  case ${noted_openings:-} in
    '' | *[!0-9]*) noted_openings=0 ;;
  esac
}

[ -f "$agent" ] || take_away

read_note
if [ ! -d "$app" ]; then
  if [ -z "$missing_since" ]; then
    echo "missing $now" >> "$note"
  elif [ $((now - missing_since)) -ge "$SECONDS_BEFORE_GIVING_UP" ]; then
    take_away
  fi
  exit 0
fi
if [ -n "$missing_since" ]; then
  # Back in its place. That it was quit before still holds.
  last_word=$(grep -v '^missing ' "$note")
  rm -f "$note"
  [ -z "$last_word" ] || echo "$last_word" > "$note"
fi

# The client's window is LeagueClientUx. LeagueClient, the name in its lockfile, is taken to be the
# process behind it, which goes on when the window is closed during a game and opened again after it:
# so the oldest of the two says since when the client runs. The Riot launcher (RiotClientServices) and
# the game (LeagueofLegends) are neither.
client=$(pgrep -o -x -U "$user" 'LeagueClient(Ux)?') || exit 0

# The app's program is LeagueasyOverlay, 16 characters, as many as the process list keeps of a name.
# Exit 1 says that none runs; any other answer that nothing was found out.
pgrep -x -U "$user" 'LeagueasyOverla.*' > /dev/null
[ $? -eq 1 ] || exit 0

# How long the client has run, as "[[days-]hours:]minutes:seconds", gives when it was started.
client_started_at=$(ps -o etime= -p "$client" | awk -v now="$now" '{
  count = split($1, part, /[-:]/)
  print now - part[count] - 60 * part[count - 1] - 3600 * part[count - 2] - 86400 * part[count - 3]
}')

# Read again now that no app runs: one that quits writes its note before it ends.
read_note
openings=0
case $word in
  quit)
    [ "${client_started_at:-0}" -gt "$noted_at" ] || exit 0
    ;;
  opened)
    [ $((now - noted_at)) -ge "$SECONDS_BEFORE_OPENING_AGAIN" ] || exit 0
    if [ "${client_started_at:-0}" -le "$noted_at" ]; then
      openings=$noted_openings
    fi
    [ "$openings" -lt "$MOST_OPENINGS" ] || exit 0
    ;;
esac

echo "opened $now $((openings + 1))" > "$note"
exec open -g "$app"
