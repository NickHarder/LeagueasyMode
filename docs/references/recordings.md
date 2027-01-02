---
type: Reference
title: Recordings
description: What a recording of a game holds, how it is written and read, what is asked of the League client and when, how games played without the app are fetched, how a copy is anonymized, sent and sent again, and how to tell a damaged one.
tags: [recording, data, privacy]
status: draft
generated: { by: claude-code/cloud, at: 2027-01-02T15:19:59Z }
sources:
  - id: file-format
    resource: ../../src/leagueasymode/recording/file_format.py
  - id: delta
    resource: ../../src/leagueasymode/recording/delta.py
  - id: recorder
    resource: ../../src/leagueasymode/recorder.py
  - id: anonymize
    resource: ../../src/leagueasymode/recording/anonymize.py
  - id: sender
    resource: ../../src/leagueasymode/recording/sender.py
  - id: sending-retries
    resource: ../../src/leagueasymode/recording/sending_retries.py
  - id: resend
    resource: ../../src/leagueasymode/recording/resend.py
  - id: missed-games
    resource: ../../src/leagueasymode/missed_games.py
  - id: match-history
    resource: ../../src/leagueasymode/match_history.py
  - id: writer
    resource: ../../src/leagueasymode/recording/writer.py
  - id: doctor
    resource: ../../src/leagueasymode/doctor.py
  - id: objective-rules-check
    resource: ../../src/leagueasymode/objective_rules_check.py
  - id: game-trends
    resource: ../../src/leagueasymode/game_trends.py
  - id: riot-tls
    resource: ../../src/leagueasymode/riot_tls.py
  - id: league-client
    resource: ../../src/leagueasymode/league_client.py
  - id: scoring
    resource: ../../src/leagueasymode/scoring.py
  - id: refit
    resource: ../../src/leagueasymode/refit.py
  - id: lessons
    resource: ../../src/leagueasymode/lessons.py
  - id: self-training
    resource: ../../src/leagueasymode/self_training.py
  - id: past-games
    resource: ../../src/leagueasymode/past_games.py
  - id: accuracy-history
    resource: ../../src/leagueasymode/accuracy_history.py
  - id: accuracy-thresholds
    resource: ../../src/leagueasymode/accuracy_thresholds.py
---

# What a recording is for

Every estimator in [the plan](../plans/overlay-and-inference.md) is built and scored against
recorded games. A recording keeps everything the game's API answered during one game and what the
League client served around it, so a game can be replayed as if it were running and compared with
the match timeline, which is the ground truth.

`uv run leagueasymode score <recording>` prints how far each estimator is from the truth on one
recorded game: the role estimator against the positions the game gave or its details recorded
(with the positions hidden from it), the combat stats estimate against the exact stats the game
gives for the player on this machine, once a minute, the enemy's damage mix shown each minute
against the physical share of the damage they dealt to champions over the whole game, in percentage
points and as one sample a game, and the gold estimates of every other player
against the match timeline's earned and unspent gold at the start of each minute, and every
player's experience against the timeline's, each with how often its band holds the truth (it
should, about 4 times in 5), your team's gold lead against the timeline's at the same minutes (how
far it leans toward your team on average, how often its band holds the true one, and how often the
team it puts ahead is), each player's predicted next item at the end of each minute against
the next finished item the timeline shows them buy, and the trips to base seen against the
timeline's purchases made alive, both ways; each player's likely regions at the start of each
minute against the region nearest their timeline position (how often the likeliest was right, and
the chance on the true one; the enemies' apart too, the only ones the overlay draws, beside what
their roles' habits alone would say); each jungler's decoded camp, by how far the timeline puts them from
it at a minute that came within 30 seconds of it, decoded with each jungler's usual start as the
engine has it (the enemy jungler's apart too, the only path written out, beside the middle of
their jungle); each jungler's habits from their past games (the side they usually start on, and
the half of the map they are usually on at 4:00) against where this game's timeline puts them,
the players' records rebuilt from the client's recorded answers as the engine had them; the
control wards seen placed against the
timeline's, both ways (it records when, not where); the map, by how far the timeline's position
of each player each minute lies from its paths; each fight of the timeline (two kills or more,
each within 15 seconds of the last and 3000 units of the first), the chance its players had from
the last answer before it against the team that lost fewer, by its Brier score; each of your
team's takes of Dragon, the Elder or Baron, the chance of a contest given 20 seconds before
against whether the other team fought there (a kill with one of theirs in it within 3000 units,
from 30 seconds before to 10 after), by its Brier score; and the win chance at the start of each
minute (its first answer that names the players: the loading screen's names nobody, and so not
which side is yours)
against the result the game's details record, by its Brier score (0.25 for a coin flip every
minute, lower is better). It reads each player on the champion they play, whatever form the
scoreboard shows them in, as the engine does.[^scoring]

Three estimators have a scorer that finds nothing to score: the next item, trips to base and control
wards need the timeline's purchases and ward placements, and the timeline the client gives holds only
champion kills, structures and epic monsters (1,020 timelines of the owner's recordings, checked
2026-12-22). They cannot be scored from this source; they keep running, and no accuracy is claimed
for them, and `leagueasymode score` says so for each.

`uv run leagueasymode fit <recording>... [--write]` trains the models again on recorded games:
the win chance's weights on every minute of every Rift game with its result, and the fights'
steepness on every fight of the recorded games' timelines. The win chance learns from more than the
games recorded: a recording, an ARAM's too, also holds the timelines of the players' newest Rift
games, some fifteen of them, and a fetched game holds its own. Each such game against people, on
Draft, Ranked or Swiftplay, counts, once however many recordings hold it.[^past-games] How long the
dead stay away is worked out there, since a timeline does not say. Remakes and Practice Tool games
are left out, and the command says how many; so are games against bots and, for the win chance, modes
with rules of their own.[^lessons] Each game counts once for the win chance however long it ran.

Each fit is judged against the built-in weights by the Brier score, minute by minute or fight by
fight, on games neither has seen: those made after the built-in weights were trained
(`BUILT_IN_TRAINED_AT`), split into ten folds, each scored by a fit made without it. It needs 20
such games or more for each model. Older games are learned from too, but judge nothing: the built-in
weights know their results. A fit is kept only when it scores better. The fit is a logistic
regression pulled toward the built-in weights, so that a few games move them little. With `--write`,
what the engine is to use goes to `model-weights.json` in the application's directory
(`LEAGUEASYMODE_MODEL_WEIGHTS` moves it), which `leagueasymode run` reads at its start: for each
model the new fit where it was kept, the built-in weights where it was not, and what an earlier fit
left where there were too few games to tell. The file names only what differs from the built-in
weights, and the command says which each model uses. Without the file, or with one that cannot be
read or that a build with older built-in weights wrote, the built-in weights stand.[^refit]

`leagueasymode run` does the same by itself, while it records games. Once a minute it looks for
finished recordings it has not learned from, those fetched afterwards included. It reads each once,
one at a time, and keeps what it teaches as a line of `lessons.jsonl` in the application's directory
(`LEAGUEASYMODE_LESSONS` moves it): the recording's file name and numbers of games, never a player.
Then it trains on every line, and the engine uses the numbers from the next game on. Numbers that
changed are kept in `model-weights.json`, as `fit --write` keeps them. Nothing is read or trained
while a game is on: a game that starts, or a stop, ends the work at once, and it is done again
later. Reading a recording takes some seconds, so the first round, over all of them, takes some
minutes. A recording that cannot be read is tried again at the next start. A line kept by a build
that read recordings otherwise is passed over and its recording read again (`LESSONS_VERSION`; 2
since 2027-01-01, when a game first recorded on its loading screen began to teach its first minute
from its first answer that names the players), so the first start of such a build reads every
saved game once more. The status page's
"Models" says which numbers are in use and why. Nothing of this leaves the Mac.[^self-training]

A new number is used only when it did better than the built-in one on 20 new games or more. For the
fights those are the player's own recorded games. For the win chance the players' past Rift games
count as well, so it gets there after some ten recordings. When later games show the built-in number
to be better, it comes back.

Every game `uv run leagueasymode run` records is scored the same way once its timeline has come, and
its scores are kept, one line a game, in `accuracy-history.jsonl` in the application's directory
(`LEAGUEASYMODE_ACCURACY_HISTORY` moves it); `leagueasymode score <recording> --keep` adds a game by
hand, scored with the numbers in use now, which may have learned from that very game, and scoring a
game again replaces its line. A line names the recording's file, the game's id and version, and the
scores; never a player. `uv run leagueasymode history` prints each estimator's last game, its
average over the last ten games weighed by their samples, and, from six games, whether the newer
half beats the older half: "better", "worse" or "steady" (within 2%).[^accuracy-history]

CI holds the anonymized recordings in `tests/fixtures/recorded-games/` to each estimator's
threshold in `tests/accuracy_thresholds.json`: a share must reach it, an error stay at or under
it, and a test fails on the first recording that misses. The thresholds come from the first batch
of recordings: `uv run leagueasymode thresholds <recordings> --write` proposes, for each estimator
scored on 20 games or more, its average less one standard deviation toward the worse side, and
writes it only where it is stricter than the threshold held, so a threshold is never loosened.
Remakes and Practice Tool games are left out.
The patch's Data Dragon files for those recordings go in
`tests/fixtures/recorded-games/patch-data/<version>/`, as `leagueasymode` keeps them, so that the
combat stats, fights and contests are scored too. Only anonymized copies may be committed there
(`.gitignore` keeps every folder named `recordings/` out), and a test checks every file's
name.[^accuracy-thresholds]

`uv run leagueasymode objectives <recording or folder>...` holds the overlay's dragon, Baron,
Herald and Voidgrub rules against every recorded kill of a standard Rift game: each kill with
whether the overlay's own timer would have shown the monster up, then each rule as consistent,
contradicted or never tested, with how close to the rule's time the nearest kill came. It changes
no rule. On 2026-12-22 the three standard Rift games contradicted none, and never tested the two
rules of the Elder Dragon.[^objective-rules-check]

`uv run leagueasymode doctor` says which recordings are damaged: "Looking recordings over", below.

The trends page (`/trends.html`) and, off the Rift, the post-game window (`/summary.html`) have each
finished recording read once, for its end-of-game stats, your deaths while outnumbered and how often
you stayed too long after a big lead, and keep a line a game in `game-trends.jsonl` in the
application's directory (`LEAGUEASYMODE_GAME_TRENDS` moves it); a damaged copy, a remake and a
Practice Tool game are left out, and counted on the page.[^game-trends]

# How to make one

`uv run leagueasymode record` waits for a game, records it, and goes back to waiting; Ctrl-C stops
it, closing a game in progress with what it has. Recordings go to
`~/Library/Application Support/LeagueasyMode/recordings/` on a Mac
(`LEAGUEASYMODE_RECORDINGS_DIRECTORY` moves them).

Two engines at once, such as `record` left running beside the app or a second copy of the app, each
record the game, and the history and the statistics count both. A lock that let only one record was
built and taken out again on 2026-12-22: it could keep the app from recording a real game, and a
game recorded twice costs less than one not recorded.

# The file

One JSON object a line, each a record with a `kind`:[^file-format]

| Kind | What it holds |
|---|---|
| `recording_started` | The format version (1), the recorder's version, the start time, the poll interval. |
| `snapshot_keyframe` | One answer of `/liveclientdata/allgamedata`, whole. |
| `snapshot_delta` | One answer as JSON Patch operations (`add`, `remove`, `replace`) from the answer before.[^delta] |
| `client_resource` | One answer of the League client, with the path it was asked for. |
| `recording_ended` | Why the recording stopped: `game ended`, `the game stopped answering`, `recording stopped`, `recording cancelled`, `recording failed` (an error in the engine) or `closed later: …` (a leftover, below). |

Every record carries `received_at_seconds`, the seconds since the recording started. The first
snapshot is a keyframe, and so is the first one at least 60 seconds after the last keyframe, so a
damaged line costs at most a minute.

While a game is being recorded the file is `game-<UTC start>.jsonl`, written and flushed a line at a
time, so a crash loses at most the line being written; a reader skips a last line cut off part way.
When the recording is closed it is compressed to `.jsonl.xz` (xz keeps an 8 MiB dictionary, so
each answer is compressed against the ones before it), under a `.partial` name until it is whole,
and the plain file is removed only once the compressed one is complete.

The process writing a recording holds the system's lock (`flock`) on the plain file until it is
compressed. Whatever finishes a leftover, one an engine that crashed or was killed left plain, must
get that lock first, so no engine closes the recording another is still writing; the system lets the
lock go when its holder dies. In a folder whose file system has no such locks a leftover is finished
once untouched for 20 minutes. Finishing never writes to the leftover itself: the closed copy is
written beside it, so being killed meanwhile costs nothing. An empty leftover is removed. A file
that cannot be read is named and passed over, and stops neither the engine's start nor the other
recordings.[^writer]

# What is asked, and when

- **The game**, at `https://127.0.0.1:2999`, twice a second (`LEAGUEASYMODE_POLL_INTERVAL_SECONDS`),
  and every 2 seconds while no game runs. A game that stops answering for 120 seconds is over; one
  that has sent the `GameEnd` event is over as soon as it stops answering, or 30 seconds later.[^recorder]
- **The League client**, found through its lockfile (`/Applications/League of Legends.app/Contents/LoL/lockfile`,
  or `LEAGUEASYMODE_LEAGUE_CLIENT_LOCKFILE`) or, failing that, the arguments of its `LeagueClientUx`
  process.[^league-client] At the start of a game: the gameflow session (which holds the game's id),
  the game version, and the patch's items, champion summary, summoner spells, runes and rune styles,
  then each champion in the game (the scoreboard's, and those the session's two teams and its
  picks name: the loading screen's answer has no players, and the session's teams left players out
  in 10 of 45 recorded games), then each player's ranked stats and last 20 games, and the
  timelines of each player's newest five games and, for a likely jungler, of up to five of their
  recent jungle games, one request at a time (`LEAGUEASYMODE_PLAYER_LOOKUP_PAUSE_SECONDS` apart);
  while `leagueasymode run` also shows the overlay, the engine and the recorder share those
  answers, so each player is asked about once (an answer is forgotten once both have had it, and
  at most the latest 80 are kept, so that past timelines do not pile up over a long session). After the game: the end-of-game stats, then the match timeline
  every 15 seconds for up to 10 minutes, and the game's details once the timeline has come. The
  scoring finds this game's timeline and details by the session's game id, never a past game's. A path
  the client does not have is skipped; where the engine's log names a path, a player's PUUID in it is
  `<player>`. Without the client, the game is recorded alone.

Both are HTTPS. The connection trusts Riot's "LoL Game Engineering Certificate Authority" root and
nothing else, and does not check the host name, since both listen only on 127.0.0.1.[^riot-tls]
The root was copied from two open-source clients of the game's API that carry the same bytes; its
SHA-256 fingerprint is in `riot_tls.py`, to be compared once with Riot's own `riotgames.pem`.

# Games played without the app

The game's API answers only while a game runs, so a game played while the app was not running is
never recorded. The League client keeps the player's match history, and `leagueasymode run`, which
the app starts, fetches the missing games from there by itself (the owner, 2026-12-22: "It still
should upload games even if it wasn't active as soon as I come back / start it back up"). It does so
whenever it records (`LEAGUEASYMODE_RECORD_WHILE_RUNNING`); `leagueasymode record` does not.[^missed-games]

**Seen working once, on the owner's Mac** (2026-12-22, build 270): the status page said "Fetched 21
games played without the app since 27 October; the League client lists no game before 14 December",
and all 21 reached the recordings repository, each with its ten players and its timeline. What is
known since then of the client's match history, and what is not:

| What | How it is known |
|---|---|
| The player's list, a listed game's own answer and its timeline come | Seen that day |
| A list comes by a player's PUUID | Seen in the recorded games, which ask for it while a game runs |
| The client says who is signed in, with a PUUID (`/lol-summoner/v1/current-summoner`) | Follows from 2026-12-27: older games are asked for only once it has, and they came |
| The list held the latest 21 games, and the page after the first brought no other | Seen that day, once |
| The client ignores the indices a page is asked for by, and lists a window of about 20 games | Reported by other developers; what was seen fits it |
| It still answers for a game that has left the list, and gives its timeline, by the game's id | Seen on the owner's Mac on 2026-12-27: all 25 asked for came, two months old at most |
| The list comes with `current-summoner` in the PUUID's place, as it is asked for when the client gives no PUUID | Not known: the owner's client gives a PUUID |

**So a game played without the app is lost once some 20 newer ones were played**, unless its id is
known, and the client says who is signed in: without a PUUID no game is asked for by its id alone,
and the status page says so ("On the status page", below). An answer in another shape fetches
nothing, says so on the status page, and is asked for again later.

**When.** Once a minute it looks whether the client runs, and catches up once with each start of the
client, never while anything listens on the game's port. A game that starts in the middle stops it
before its next question; it goes on within a minute of that game's end. A game that ends just before
the client is found may not be in the list yet: it is fetched at the next start of the app or the
client.

**Which games.** A game is missed when no recording is of it. A recording says which game it is of
by the id in the client's gameflow session, which the recorder asks for first: all 47 recordings hold
it, and it is the id of the game's own answer in the 45 that hold one. Where the client gave no id, or
the file is gone and only `sent-games.json` names it, its start tells: it is of the last game created
before it started, if it started before that game was over, that is between a minute before the
game's `gameCreation` and five minutes after its end by the client's clock. No game older than the
first recording is fetched; for a player without a recording, none older than the first time the app
looked. The list is read 20 games at a time until a page brings nothing new or is older than that,
and at most 200 games are fetched at once.

**Games the client lists no more** are asked for by their ids, where those are known, and all that is
said here holds for them as for the others. The ids come from two places:[^match-history]

- **The client's own list, seen before.** Each game it lists is written down before anything else is
  asked: its id, its creation and its length, in `known-games.json`. So a game is not lost that was
  not fetched while it was listed: the app was closed or a game began in the middle, more were missed
  than are fetched at once, or the client refused it.
- **The raw recordings.** At the start of each recorded game the last 20 games of all ten players are
  asked for ("What is asked, and when", above), the player's own among them. A game played without
  the app is named there if one of the next 20 or so was recorded, and the client gave the list
  then: 45 of the 47 recordings hold the owner's (one of the others holds no list, one only
  other players').

Only lists asked for by the PUUID that the client gives for the player signed in count, never
another player's. When it gives none, no game is asked for by its id alone. If its list ends after
the first recording, so that there may be older ones, the same client is then asked again after 1,
2, 4 and 8 minutes, for it may be still starting; after the fifth time it is let be until the next
start of the client or the app. The status page says so, and the engine's log with which HTTP
status. A game named by neither is out of reach.

The recordings are looked through after the client gave its list, one at a time, each no further than
the player's list, and not during a game. Each is read once, and again only if its size or time has
changed; `known-games.json` says which were. Measured on 2026-12-22 in the cloud, not on the Mac, over
the 47 recordings (20 MB, 275 MB unpacked): 1.0 second in all the first time, 22 ms for the usual
recording and 71 for the slowest, then 3 ms at the next start. The event loop, which serves the
overlay, was never late by more than 3 ms for it. The owner's lists in those recordings name 66 games
since the first recording, 25 of them never recorded, from 2026-10-28 to 2026-11-14.

Beyond two months, how far back the client answers by id is not known, so such a game is given up
once it has not come five times, whatever the reason. If the client says each time that it has no such game (a 404), that
takes some two hours of the same client running, however many the games. With any other answer, or
none, a catch-up stops after five of them, so it takes about one catch-up for each game, an hour
apart at most: some 18 hours for 21 games. Which of the two the client gives is not known: it has refused none yet. Each
start of the client or of the app is a catch-up too, so five starts can use the five tries up. The
tries are counted in `catch-up.json` and so over any number of starts, apart from those made while
the game was listed, so that one refused often then has all five to come. Fewer could lose a game to
one bad evening of Riot's servers; asking without end would leave the status page waiting for good.
`MOST_TRIES_BY_ID` in the code changes it. The status page says how many games were given up, and
the engine's log which, and with what HTTP status the client refused each the last time, or that no
answer came, so that a real refusal can be told from a failure.

Held on 2026-12-22 against the 47 recordings, the 45 with their own game's answer were all taken for
recorded, and with its own recording left out exactly that game was missed in 44 of the 45 (the other
was recorded in two parts). The id matters when the list does not hold the next game, not yet or
never: by the start alone the next game's recording would then have hidden 16 of the 45.

Three limits follow. A game recorded on another Mac counts as missed on this one, so it is fetched
too. The history lists every mode, so Practice Tool games, custom games and remakes are fetched as
well: their `gameType`, `gameMode` and length say so. And the player is whoever is signed in to the
client: with another account signed in, a second one of the owner's or a guest's, that account's
games since the first recording here are fetched and sent too, wherever they were played, and
nothing in a copy sent or on the status page says that they are of another account. Of a guest who
was in games recorded here, those are not only the 21 or so that the client lists: the recordings
hold that player's lists as well, each naming up to 21 games more.

**How gently.** One question at a time, at least a second apart: one for each 20 games of the list,
two for each missed game, those the client lists before the older ones, and of each the latest
first. What the client does not give is left for a later try, after 10 minutes (a minute when it
gave no list at all, or did not say who is signed in), then twice as long each time, up to an hour;
a game that did not come is asked for after those that did not less often. After five listed games
in a row whose answer does not come it asks for no more of these that time, and likewise for the
older ones, so that neither kind holds up the other; a 404 for a game asked for by its id alone does
not count there, for the client answers, and only the game is gone. A game is kept without its
timeline once the client has said twice that it has none, or has not given it five times in all: an
answer too late, an error of the client's own and a connection broken off do not say that there is
none.

**What is kept.** A file a game in `missed-games/`, a folder of its own in the recordings' folder:
`missed-<gameCreation in UTC>.jsonl.xz`, in the format above, written whole or not at all. It has
four lines: the start, which is the game's `gameCreation`; the game's answer
(`/lol-match-history/v1/games/<id>`); its timeline (`/lol-match-history/v1/game-timelines/<id>`);
and the end, which says it was fetched. Three small files lie beside them: `sent-games.json`, what
was sent of these; `catch-up.json`, since when a player without recordings is looked after and what
the client did not give of which game; and `known-games.json`, the games seen in a list of the
player's, who is named there by a digest of the PUUID alone. The last is a file of its own because a
build that does not know a field of `catch-up.json` takes the whole of it for empty. An older build
leaves `known-games.json` alone, and this one keeps in it what a newer build adds: a field of the
file, of a player, of a game or of a recording read (until that recording changes and is read
again), and a game in another wording. A player's part that cannot be read hides no other player's,
and is written anew once games of that player are known. None of the three leaves the Mac.

| A fetched game has | It does not have |
|---|---|
| The result, queue, mode, map, patch and length | A single answer of the game's API |
| Each player's champion, summoner spells, runes, final items, kills, gold, damage, creep and vision score; the bans | The feed's events: Smites, item purchases, respawns as they came |
| Each player's position, gold, experience and creep score at each minute, and the kills, structures and epic monsters | What the client gave about the players before the game: ranks and recent games |

So it can feed statistics over many games (win rates, gold and creep score by minute, matchups), and
it cannot test a live estimate: there is nothing to replay to the engine and hold against the
truth. The win chance does learn from its timeline, when it was on the Rift and `fit` is given it.
Nothing here takes one for a recorded game: the scoring, the trends, the replay, `resend` and the
finishing of leftovers read the recordings' folder without the folders in it, and the names differ. `leagueasymode doctor <folder>/missed-games` reads them and finds no damage, but
prints `?` for the mode, the map and the patch, which it looks for in the live answers.

**On the status page** "Missed games" says what it waits for, how many games were fetched and since
when, or what the client did not give. If the client's list ends after the first recording, it says
so: "the League client lists no game before 4 November". Of the games before that only those whose
ids are known can be fetched; "older games are not asked for, as the client does not say who is
signed in" means that none can, and "3 older games asked for by their ids did not come, and are
asked for no more", that these were given up. "No game was played without the app" means that none
is known; "Fetched no game played without the app", that there was one the client did not give by
its id, or may have been one that could not be read. A listed game whose id, creation or length is
not worded as in the recordings cannot be fetched: the part is a problem then, "1 game in the League
client's list could not be read", until it can be.

# Anonymized copies

A recording holds other players' names, so only an anonymized copy is committed:
`uv run leagueasymode anonymize <recording>` writes `<name>-anonymized.jsonl.xz` beside it.[^anonymize]

- Every Riot ID, summoner name, PUUID, account and summoner number and game id becomes a pseudonym,
  the same one everywhere: the scoreboard's first player is `Player 1` in the scoreboard, the kill
  feed and the client's answers alike, and a tag line becomes `ANON`.
- A number is an identity only under the fields that hold one (`NUMBER_ID_FIELDS`), and zero and
  below never are. Until 2026-12-22 the account number 0, which match history gives every other
  player, had a pseudonym, and every 0 of a copy became 13 or 14: the copies sent before then are
  damaged for good, and only a new copy of the raw recording repairs one ("Sending the games again", below).
- Game content (champion, item, rune and spell names and their texts, turret names) is left alone.
  The game writes a champion's name where another player's name would be, so in the game's own
  answers a champion's name is not a player's; in the client's answers the same letters are a name,
  and are replaced. A name is replaced whole only where names are written. A PUUID, a token or a
  long number known to be someone's is searched for in game content all the same: a field not known
  yet may be called `id`, as an item's is.
- The gameflow session's server address and spectator key are blanked, and so is every JWT, whose
  text names the game and the account.
- The copy is searched again for every identity. `leagueasymode anonymize` fails closed: one found
  anywhere stops it with the kind and the JSON Pointer of where, and nothing is written. Sending
  games and the problem report do not (`is_strict=False`): the copy keeps it, and the log gives only
  the pointer, once for each place, never the name (the owner, 2026-10-29: "i dont care about player
  names being anonmized tbh"). A new field holding a name still belongs in `anonymize.py`. Riot's own
  files (`GAME_CONTENT_FIELDS`) are not searched, nor is anything searched for a player called like
  a champion: nothing in a text tells the two apart.
- A game still being recorded, as in a problem report, is copied as it stands when the copy starts:
  a line the recorder adds meanwhile is not in it.
- A copy is never anonymized again, never written over its own recording, and replaces a leftover of
  the same name whole. A game takes seconds.

`recordings/` and `*.lgrec` are in `.gitignore`.

# Sending games

The owner (2026-10-28) wanted the games played with the overlay to reach the scoring without a step
of theirs, in a private repository of their own: `NickHarder/LeagueasyMode-recordings`
(`LEAGUEASYMODE_SEND_GAMES_TO`; empty sends nothing, wherever it is left empty).[^sender] A sending
setting that is refused, a misspelled name close to one (in a settings file or in the environment,
or one without its `LEAGUEASYMODE_` in a settings file), or a settings file that cannot be read,
which may have turned sending off, sends nothing either, and "Sending games" says why. `leagueasymode run` sends every
finished recording not yet sent when it starts and after each game, and "Send games now" on the
status page sends a round at once. Only an anonymized copy is sent, as above, to
`games/<name>-anonymized.jsonl.xz` through GitHub's contents API. The games fetched from the match
history go after the recordings in the same round, by the same anonymizer, to
`missed-games/<name>-anonymized.jsonl.xz`, and a round starts as soon as some were fetched. What was
sent of them is in a `sent-games.json` of their own, in `missed-games/`: an older build refuses a
log with a field it does not know, and would send every game again. After weeks without the app a
round can hold many small files, so GitHub is given 60 a minute at most: it refuses more than 80 (its
[limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api), as a web
search quoted them on 2026-12-22; not tried). A name the anonymizer could not
remove no longer withholds a game (until 2026-10-29 it did, and the owner's game of 18:07 that day
was held back that way); only a game that cannot be read, or an anonymized copy lying among the
recordings, is withheld, and tried again only by the next build. A disk with no room for the copy
withholds nothing: the round stops, the status page says "Could not write a copy of a game (the disk
is full)", and the next round tries again. An engine asked to stop gives up the copy it is making at
the next line, and sends that game when it starts again. Only GitHub's 422 for a file already there
counts as sent; every other refusal is said as it is, and tried again. `sent-games.json` beside the
recordings lists what was sent, what was withheld and by which build.

A round that failed is followed by another by itself while the engine runs, so an app opened before
the network is up sends its games once it is:[^sending-retries]

| How the last round ended | The next one starts |
|---|---|
| The network, GitHub or the disk refused | After 1 minute, then 5, then 15, then every 30, until one goes through |
| No GitHub token, and games wait | After 30 minutes, and every 30 after that |
| A game began, and the round gave way to it | Once that game is over |
| Nothing is left to send, or only withheld games | Not by itself |
| Sending is turned off, or its setting is refused | Not by itself |

A round for any other reason (a new game, the button, a problem report) counts, and the pauses
start anew after it. None is started this way while a game is running, since making a copy takes
seconds of one core: one that is due then starts once the game is over. For the same reason every
round the engine starts by itself, also at its own start and after a game, stops between two copies
once a game is running, and says how many are "still to go"; "Send games now" goes on through a
game. A game runs for this while anything answers on its port: also one that loads, is slow, or
answers what the engine cannot read. Where the status page's line
says that the games are sent again later, it says when: "trying again in 5 minutes", "trying again
once the game is over". A Mac that wakes up starts the pauses anew: the first round comes a minute
later, once its network is likely back, and not at the moment of waking, when it is not. While a
round sends, the line counts: "Sending games to …: 12 of 47 sent".

A recording stays open after its game
until the client gives the match timeline, up to ten minutes; an app quit or updated in that
time left it open, so it never counted as finished, and none of the owner's ARAM and Swiftplay
games was sent (the problem report of 2026-10-29: "Nothing new to send", none withheld). Each
round now first closes a recording that no engine holds and that was left untouched for 20 minutes:
its whole lines kept, a last line saying it was closed later, and compressed
(`close_stale_recordings`). One the disk has no room to close is a refusal of the disk's, tried
again like the others: "1 recording is not closed yet (the disk is full): trying again in 1 minute".
So is one that no engine holds but was touched within those 20 minutes, which is what a recorder
that stopped on an error leaves, on a full disk for one; no round follows such a recording as it
follows a finished one, so the error asks for one itself. A file that is no recording is passed over.
A problem report lists
the recordings' folder, by file name, size and time. The status page's "Sending games" says what happened.

It needs a GitHub token that may write to that repository, once:

1. Create the repository, private, at <https://github.com/new>, named `LeagueasyMode-recordings`.
2. Make a fine-grained token at <https://github.com/settings/personal-access-tokens/new>:
   repository access "Only select repositories", that repository alone; permissions, Contents
   "Read and write"; nothing else. Choose under "Expiration" how long it lasts, up to a year or
   without an end, and note the day.
3. Keep it in the Keychain: in Terminal, `security add-generic-password -s LeagueasyMode-GitHub -a
   recordings -w`, which asks for the token twice and keeps it out of the shell's history.
4. Restart the app, or press "Send games now" on the status page: the games already recorded go
   first. Without either they go within half an hour, once no game is running.

When the token ends, GitHub refuses every game: they stay on the Mac, and only the status page
("Status" in the menu) says so, as "GitHub refused the token (401)". A problem report does not arrive
either, for it goes the same way. Make a new token as in step 2 and put it in the old one's place with
`security add-generic-password -U -s LeagueasyMode-GitHub -a recordings -w`; the next round,
within half an hour unless a game is running, sends every game that waited.

A recording the engine stopped in the middle of, which stays plain without its end, is compressed
when the engine starts again and sent like the others; the reader skips its last line if a crash
cut it off. The engine's crash reports, in `crash-reports/` beside the recordings, go to the same
repository's `crash-reports/` (`crash_reports.py`), and each problem report the app asks for, in
`reports/report-<time>/`, to its `reports/` (`problem_report.py`; `macos-app.md`): `report.json`,
the end of the engine's log and the last run's, and the game so far, anonymized. A name the engine
saw in a game's answer, and the home folder, are taken out of the note and the logs. The names of
the run before are not known any more, so the last run's log goes without what may hold one: its
errors keep their kind and the code they passed through, not their message. The whole of it stays
on the Mac, as `engine.1.log` (`macos-app.md`, "Which build, and the engine's log").

The token is read from the Keychain for each round (`LEAGUEASYMODE_GITHUB_TOKEN` is read instead,
off a Mac), and is never written anywhere, shown or logged. Sending is the app's only request
beyond this Mac, League's servers, Data Dragon and the update check.

# Sending the games again

The copies an earlier anonymizer made are damaged for good: a true 0 cannot be told from the small
number put in its place. The repair is a new copy of each raw recording still on this machine, put
in the place of the damaged one:[^resend]

1. `uv run leagueasymode resend` lists what would be done, and sends nothing. The first line names
   the folder the recordings were looked for in; one that is missing, or holds no finished
   recording, is refused by name (`LEAGUEASYMODE_RECORDINGS_DIRECTORY` moves it).
2. `uv run leagueasymode resend --confirm` makes each copy and sends it, printing a line a game. It
   reads the same token as the app, and fails unless every copy is up to date at the end.

| Line | What it means |
|---|---|
| `copy replaced` | The repository had another copy; this one took its place. |
| `sent` | The repository had none. |
| `its copy was this one already` | Nothing was put: the two are the same. |
| `left out, could not be read` | The recording itself is cut short or damaged; its copy stays as it is. |
| `left out, already an anonymized copy` | A copy lies among the recordings; none is made of it. |
| `stopped here: …` | GitHub refused, or the disk has no room for the copy: the rest waits for the next run. |
| `sent, but its recording is not on this machine any more: …` | Nothing to make a new copy from; the damaged one stays. |

- **Nothing is deleted.** Each copy replaced is one new commit on that game's file, and the copy it
  replaces stays in the repository's history. No other file is asked for or changed, and the raw
  recordings are only read.
- **Ctrl-C is safe, and so is a second run.** `resent-games.json` beside the recordings lists the
  games done, for this version of the anonymizer and this repository; the next run leaves them alone
  and goes on with the rest. A game stopped between GitHub's taking it and the note of it here is
  found to be the same copy, and makes no second commit.
- **A trial on another repository** (`LEAGUEASYMODE_SEND_GAMES_TO=<owner>/<name>` before the
  command) does not count for the real one. `sent-games.json` does not tell the two apart: a game
  only the trial sent is one the app takes for sent, until `resend --confirm` runs on the real one.

The app never replaces a copy by itself: a copy already in the repository counts as sent. `resend`
leaves the fetched games alone: their copies were never made by the older anonymizer.

# Looking recordings over

`uv run leagueasymode doctor <file or folder>` prints a line for each recording, raw or copy: its
mode, queue, map, patch and length, whether the timeline, the end-of-game block and the game's
details are in it, the events the game sent, how it ended, and its damage signs. A last line counts
them, and the command fails when there is any. Run on a clone of the games' repository
(`<clone>/games`), it says which copies still need to be replaced.[^doctor]

| Damage sign | What it means |
|---|---|
| `no integer zero in the live snapshots` | Every 0 was replaced with a pseudonym's number, so kills, deaths, creep score, event ids and prices are wrong. No score from this copy can be trusted. |
| `<n> champion aliases read "Player N"` | Champions' names were taken for players', so players cannot be paired with the game's details. |
| `the server address or spectator key is kept` | In a copy only: the game server's address or the key to watch the game was not blanked. The data is right. |
| `a JWT is kept` | In a copy only: the chat token was not blanked; it names the real game and account. The data is right. |
| `cannot be read` | The file is cut short, damaged or no recording. |

The first four are what an earlier anonymizer left; sending the game again clears them, when its
raw recording is still there. A raw recording holds its server address and token as the game wrote
them, and that is no damage. `ended: no last line (cut off)` is none either: the engine was stopped
in the middle.

[^file-format]: `src/leagueasymode/recording/file_format.py`
[^delta]: `src/leagueasymode/recording/delta.py`
[^recorder]: `src/leagueasymode/recorder.py`
[^league-client]: `src/leagueasymode/league_client.py`
[^riot-tls]: `src/leagueasymode/riot_tls.py`
[^anonymize]: `src/leagueasymode/recording/anonymize.py`
[^sender]: `src/leagueasymode/recording/sender.py`
[^sending-retries]: `src/leagueasymode/recording/sending_retries.py`
[^resend]: `src/leagueasymode/recording/resend.py`
[^missed-games]: `src/leagueasymode/missed_games.py`
[^match-history]: `src/leagueasymode/match_history.py`
[^writer]: `src/leagueasymode/recording/writer.py`
[^doctor]: `src/leagueasymode/doctor.py`
[^objective-rules-check]: `src/leagueasymode/objective_rules_check.py`
[^game-trends]: `src/leagueasymode/game_trends.py`
[^scoring]: `src/leagueasymode/scoring.py`
[^refit]: `src/leagueasymode/refit.py`
[^past-games]: `src/leagueasymode/past_games.py`
[^lessons]: `src/leagueasymode/lessons.py`
[^self-training]: `src/leagueasymode/self_training.py`
[^accuracy-history]: `src/leagueasymode/accuracy_history.py`
[^accuracy-thresholds]: `src/leagueasymode/accuracy_thresholds.py`
