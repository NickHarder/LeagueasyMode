# LeagueasyMode

A macOS overlay for League of Legends that works out what the scoreboard hides, from League's local
APIs. During a game it reads the game's own API on `127.0.0.1:2999` and the League client's local
API: no screen capture, no game memory, no input automation.

**What leaves your Mac**, and when:

- **Data Dragon** (Riot's public CDN): each patch's champion and item stats and its pictures of the
  summoner spells, once a patch, kept on disk; `LEAGUEASYMODE_DOWNLOAD_PATCH_STATS=False` turns it off.
- **GitHub, this repository's releases:** the app checks for a newer build at every start and every
  hour, and downloads one to install it (by itself between games unless "Install updates
  automatically" is off).
- **GitHub, a private repository of the owner's** (`LEAGUEASYMODE_SEND_GAMES_TO`, empty to send
  nothing), only once a GitHub token is in the Keychain: each finished game's recording, and each
  game you played while the app was not running, fetched from the League client's match history, both
  with every player name the anonymizer knows replaced (a name it misses is sent as is); crash
  reports; and the problem reports "Report a problem" makes. Without a token nothing is sent and
  games stay on the Mac.
- **Claude, through the `claude` command on your Mac**, only with "Claude's take" turned on (off by
  default): the wording of a post-game line, with its numbers and champion names taken out.

**Status:** in use by its owner on an Apple-silicon Mac; builds of `main` are published as
`build-<n>` prereleases. Where the work stands is in [HANDOFF.md](HANDOFF.md). The first, archived
version (a second-screen Flask HUD) is described in
[docs/history/first-version-retrospective.md](docs/history/first-version-retrospective.md).

## Record your games

Every estimator is built and scored against recorded games, so recording comes first. On the Mac you
play on, with [uv](https://docs.astral.sh/uv/) installed:

```bash
git clone https://github.com/NickHarder/LeagueasyMode.git && cd LeagueasyMode
uv run leagueasymode record
```

Leave it running and play. It waits for a game, records it, and after the game saves the match
timeline the League client provides. Recordings go to `~/Library/Application Support/LeagueasyMode/recordings/`
and stay on your Mac; `uv run leagueasymode anonymize <recording>` makes a copy with every player's
name replaced, which is the only kind that goes into this repository.
`uv run leagueasymode doctor <recording or folder>` says what is in a recording and whether it is
damaged; `uv run leagueasymode resend` lists the games whose sent copies would be made again from the
recordings on this Mac, and does it with `--confirm`
([docs/references/recordings.md](docs/references/recordings.md)).

The app, and `uv run leagueasymode run`, record the same way. They also catch up on what you played
while they were not running: once the League client is open and no game runs, each game its match
history lists since your first recording, and no recording holds, is fetched into `missed-games/` in
the recordings' folder. The client lists only some 20 games, so open the app before you have played
more than that without it: an older game is fetched only if the app knows its id, from a list it saw
before or from the recent games looked up when a recorded game started. The history is that of the
account signed in to the client, whoever's it is.
Such a game has its result, its players' end-of-game stats and its timeline, not what the overlay
would have seen during it. "Missed games" in "Status…" says how far it is. `record` alone does not
do this, and `LEAGUEASYMODE_RECORD_WHILE_RUNNING=False` turns it off with the recording.

## Develop

```bash
make tools        # on Linux: gitleaks, which the gate needs; on a Mac, brew install gitleaks
make bootstrap    # once per clone
make gate         # everything a push must pass
uv run leagueasymode replay <recording> --speed 10    # a recorded game, served as a stand-in game API
LEAGUEASYMODE_GAME_API_BASE_URL=http://127.0.0.1:2998 LEAGUEASYMODE_LEAGUE_CLIENT_BASE_URL=http://127.0.0.1:2998 \
  LEAGUEASYMODE_RECORD_WHILE_RUNNING=False uv run leagueasymode run   # the overlay, against it
```

How the engine, the overlay page and its widgets fit together is in
[docs/references/engine-and-overlay.md](docs/references/engine-and-overlay.md).

`AGENTS.md` has the working rules, and `docs/index.md` what the project knows.
