# Handoff: LeagueasyMode

If you are picking this work up, human or model: read this file top to bottom first. The `handoff` skill
refreshes it; it describes the current state.

Last updated: 2027-01-02, on `claude/exciting-wozniak-a1u8l8`, on top of `f030003`. The whole-project review
and the work on it were merged into `main` on 2026-12-22 (`eeb66cb`, build 270). The second round
followed that day (`5578086`, pull request 129, build 274, which the owner has installed): "Open with League",
older missed games asked for by number, what ARAM: Mayhem's recordings showed to be wrong, and the
gold, experience and position estimates repaired on the sound games. On 2026-12-27 the owner chose
to have the fights and the win chance trained instead of guessed (`ef42a36`, pull request 130, build
276). The same day the owner asked for the app to train them itself after each game, and approved
it (`acdaa3c`, pull request 131, build 278). On 2027-01-01 six faults in how the game's answers
are read were fixed, reviewed and merged (`c0915e3`, pull request 132, build 280, installed). On
2027-01-02 marked spells got League's own pictures, merged with what shows off the Rift and the
post-game window there, which the owner had chosen from mock-ups (`2d2eb33`, pull request 133, build
282). The same day they chose two more for the boxes off the Rift, "Nexus open" and the next building
to hit: "Build both, then merge when green" (`8a22105`, pull request 134, build 284). Then, also
chosen from drawings: how long a big lead lasts and when its time is up, in the same box, and a card
after the game on what the big leads took: "Build the fact wording with the card, then merge when
green" (`f030003`, pull request 135, build 288). Then five ideas for ranked and Mayhem, drawn on real
moments: "Do 1-5 remove noise add signal". Built, and on this branch only until the owner says to
merge it (`docs/log.md`, 2027-01-01 and 01-02).

## Where things stand

The owner plays with the app on an Apple silicon Mac (League windowed or borderless); each green
push to `main` publishes a prerelease `build-<n>`, which the app installs by itself only while
League's game is not running. Phases 0 to 11 are built. The review of 2026-12-22
([docs/audit/review-2026-12-22.md](docs/audit/review-2026-12-22.md)) has 84 findings; its table
"Where each finding stands" says which are fixed, by which commit, and which wait for the owner.

| Area | State | Proof |
|---|---|---|
| Gate | Green: lint, 2661 tests (388 more in Chromium, run 2027-01-02), secrets; about 3 minutes | `make gate` (run 2027-01-02); `uv run pytest -m browser` |
| CI and builds | 12 jobs in `ci.yml`, the dependency audit counted as one, none may fail; green on the branch, the two macOS jobs included. The dependencies are audited weekly too. Each green `main` publishes `build-<n>`, a tag runs every check first | `.github/workflows/`; run it on a branch with `workflow_dispatch` |
| Real game data | 48 games in the recordings repository, the newest of 2026-12-27 (a Practice Tool game; the newest real one is of 2026-11-15): 38 ARAM: Mayhem, 2 Swiftplay, 2 Draft Pick and 3 Ranked (one of each remade), 3 Practice Tool; and 46 fetched games beside them. All sound since 2026-12-22, when the owner sent them again: 46 had been damaged by an anonymizer fixed that day. Every number measured on them before then rests on a tenth of the samples | `uv run leagueasymode doctor <folder>` |
| Repairing them | `uv run leagueasymode resend` on the owner's Mac lists the games, `--confirm` makes each copy again from its raw recording and replaces it. Run by the owner on 2026-12-22: 47 of 47 replaced | `tests/test_resend.py`; `docs/references/recordings.md` |
| Tests on real games | Two trimmed, anonymized games, every other answer replayed, scores pinned (both made again from sound copies on 2026-12-22, without the server's region); every standard Rift game in the recordings repository, where it is beside the clone or named by `LEAGUEASYMODE_RECORDED_GAMES_DIRECTORY` | `tests/test_real_recordings.py`, `tests/test_fixture_scores.py` |
| Accuracy | On five sound Rift games (3 standard, 2 Swiftplay) gold is 135 to 279 off and experience 141 to 452, both better than their baselines in every game; the gold band holds the truth 77 to 87% (80% is meant), the experience band 72 to 85%. The likely places beat theirs over all ten players but not for enemies out of sight, and the win chance (Brier 0.043 to 0.464) beats a coin in four of the five. The own exact gold, the leftover after a trip and Swiftplay's raise of the prices come from these same five games. CI's thresholds are empty until 20 Rift games. The next item, trips to base and control wards cannot be scored: the client's timeline holds no purchase and no ward | `uv run leagueasymode score <recording>`; `tests/accuracy_thresholds.json` |
| ARAM: Mayhem | What is shown was held against 38 sound games: scoreboard, respawns, inhibitors, records and the last game's window are right. "Fight now" does not beat a coin there, as this file said until 2027-01-02: that was the chance for the players who turned out to be in a fight (0.222), and what showed was the chance with everyone alive, 0.293 on 656 fights against a coin's 0.250. It is hidden since. "92% of their damage is magic" is 4.5 points off on average on 36 games and names the larger kind in 30, where the old line named it in 15. Other players' armor is not checked | `docs/log.md`, 2026-12-22, 12-27 and 2027-01-02; `tests/test_their_damage.py`, `tests/test_snowballs.py`, `tests/test_cooldowns.py` |
| Trained models | How steep "Fight now" is (707 fights of 42 recorded games) and the win chance's weights (693 Rift games, nearly all past games the recordings hold), since 2026-12-27. The recordings and the patch's files are needed to train again: Data Dragon is reachable from the owner's cloud environment since that day. Since the same day the app trains both again after each game, on the Mac, and uses new numbers only when they did better on 20 new games or more | `uv run leagueasymode fit <recordings>`; `src/leagueasymode/self_training.py`, `src/leagueasymode/lessons.py`, `src/leagueasymode/past_games.py` |
| Experimental estimates | Win chance (in game and post-game), likely places, jungle path, estimated control wards and, since 2027-01-02, the chance of a fight now, the objective contests, the camps' times and "went back": hidden unless "Show experimental estimates" is on | `tests/test_unproven_estimates.py` |
| Structures | Turrets and inhibitors read by the names real games send; ARAM's inhibitors respawn 4:10 (32 of 32 seen) | `src/leagueasymode/inference/structure_names.py`; `tests/test_other_maps.py` |
| Overlay | Quiet at a glance; details and the Tab overview only while Tab or Option is held; grey and dim when the engine has gone; no widget over another or outside the window in the busiest state | `tests/test_overlay_page.py`, `tests/test_pushed_states_page.py` |
| On the Rift | As quiet at a glance as Mayhem: a monster around its spawn, "Dragon up, Zyra back 0:23" with their jungler dead, "Alive 5 v 3, even in 0:35" from 14:00 with an open inhibitor or nexus named in it, "Enemy nexus open 2:41", the buffs' and inhibitors' times, a row for an enemy whose spell you marked, and at 2:30 which side their jungler is often on at 3:00. Held: one gold lead, both teams with each one's estimated gold, and the kind of their damage | `tests/test_rift_page.py`, `tests/test_open_nexus.py`, `tests/test_their_damage.py` |
| Off the Rift | Nothing at a glance but the count of who is alive (two or more ahead, with when it is even, and from three the next building to hit, "Time for" it and "Time's up"; or behind at your return), an inhibitor down with its nexus turrets, and the spells you marked; held, the numbers that mark, respawns and each player's wins in the mode | `tests/test_off_rift_page.py`, `tests/test_big_lead_page.py`, `tests/test_howling_abyss.py` |
| Marked spells | A summoner spell's own picture and the time left, on both maps and on the buttons of "Click to mark spells"; the letters while the picture is not there | `tests/test_spell_pictures.py`, `tests/test_spell_pictures_page.py` |
| After a game off the Rift | The window opens with the time dead, the deaths while outnumbered and the 11 games before; the same verdict as League's own timeline for 382 of 390 deaths. Under it what your team's big leads took and when you stayed too long | `tests/test_deaths.py`, `tests/test_summary_deaths_page.py`, `tests/test_big_leads.py`, `tests/test_summary_leads_page.py` |
| New, off by default | "Count the ultimates learned" in Settings; and a trends page over every recorded game, linked from "Last game…" | `tests/test_pushed_states_page.py`, `tests/test_trends_page.py` |
| Recording and sending | Each game recorded and sent to the private repository; a leftover name no longer withholds a game; the server address, the spectator key and any JWT are blanked; two engines never write one recording, and none outlives the app | `tests/test_sender.py`, `tests/test_anonymize.py`, `tests/test_parent_watch.py`, `tests/test_recording_ownership.py` |
| Games played without the app | Fetched from the League client's match history once the client is open and no game runs, and sent to `missed-games/`: result, stats and timeline, nothing live. On the owner's Mac build 270 fetched 21 games on 2026-12-22 and all arrived. The client lists only about the latest 21 games: older ones are asked for by the numbers the recordings on the Mac hold, and on 2026-12-27 build 274 fetched all 25 of them, of 2026-10-28 to 11-14, each with its timeline. Games of 2026-11-15 to 12-14, if any, are named nowhere and stay out of reach | `tests/test_missed_games_run.py`, `tests/test_missed_games_by_id.py`; `docs/references/recordings.md` |
| A round of sending that failed | Tried again after 1, 5 and 15 minutes, then every 30, never in a game | `tests/test_sending_retries.py` |
| Opening by itself | "Open with League" in the menu, off until turned on: launchd looks once a minute for the client. "Open at login" beside it. Opened the app by itself on the owner's Mac with the real client (the owner, 2026-12-27) | `overlay/macos/scripts/try_open_with_league.sh`, in CI's macos-app job; `tests/test_open_with_league_script.py` |
| Updates | Never installed while League's game app runs, asked again just before the app is replaced | `AutomaticUpdate` in `overlay/macos/Sources/OverlayCore/BuildUpdate.swift` |

## How to check your work

```bash
make bootstrap                     # once per clone
make tools                         # on Linux: gitleaks, which the gate needs
make gate                          # everything a push must pass
uv run pytest -m browser           # the overlay page in Chromium (uv run playwright install chromium)
(cd overlay/web && npm ci && npm run build)   # after changing the widgets' TypeScript
(cd overlay/macos && swift build && swift test)   # on a Mac
overlay/macos/scripts/build_app.sh && overlay/macos/scripts/smoke_test_app.sh dist/LeagueasyMode.app   # on a Mac
```

## Rules

In `AGENTS.md`, this project's own included: every session reads that file.

## Open, for the owner

1. **Look at what the six fixes of 2027-01-01 changed for a player; say what should read
   otherwise** (`docs/log.md`). The roast's full case keeps its grey-screen lines and first shows
   the lines on pings and, on the Rift, on no control wards; one can take the place of a later line
   about the same teammate (three each at most). Its evidence names "enemy-missing pings" and
   "all-in pings", new words, and files them under "the game's details", though they are from the
   end-of-game stats. F and D on a Flash an augment renamed; no gold estimate while the items cannot
   be priced. That build's first start reads every saved game again, about 4 minutes, and retrains.
2. **Say how macOS showed "Open with League"**, if it did: its notice, and the name in System
   Settings, Login Items. It works: on 2026-12-27 it opened the app by itself with the real client.
3. **Say whether players may be looked up again each game.** A rank and a record stood still from
   the first game after the app started. Asking again departs from two approved plans (phase 3,
   decision 3; phase 9, decision 2), left as they are; `3be4884` undoes it. About 70 requests a game,
   as settled below; 40 from a client that refuses, about 90 from one that answers the second time.
4. **Play a real game with the app.** The only one recorded since the repairs is a Practice Tool game
   of 3:19 (build 274, 2026-12-27, sound); the newest real one recorded live is of 2026-11-15.
5. **Say whose games are fetched.** Whoever is signed in to the League client counts as the player,
   so a second account's games since the first recording go too, and a guest's, now with those the
   recordings name for them.
6. **Who may build an update** (M1, S7, M2 in the review): sign it with a key held off GitHub, or
   leave it; and whether a build that does not start should be rolled back.
7. **Say which mode is the main one.** ARAM: Mayhem is taken as such (38 of 48 games). The Rift's
   thresholds wait for about 20 recorded Rift games.
8. **Say whether Tab shows the details** or only Option does (reading Tab may need Input
   Monitoring), and whether the shaded HUD regions in Edit layout sit on League's HUD.
9. **Roasts**: go on with them, or freeze them until the core use case is settled?
10. **Documents waiting for approval** (`make docs-status`): the references on the engine,
   recordings and the macOS app, the executors, the review, all drafts. Two approved plans say what
   the sound recordings overtook: phase 9 reads a jungler's start at 2:00 (now 1:00), the overlay
   layout marks ARAM's inhibitors "~" until a game confirms their 4:10 (32 of 32 do).
11. **Branch rules**: "Allow auto-merge" and a rule on `main` requiring CI's checks. A rule that
   names `pip-audit` must now name `dependency-audit / pip-audit`.
12. **Compare Riot's root certificate** once with Riot's own `riotgames.pem` (fingerprint in
   `src/leagueasymode/riot_tls.py`).
13. **Three choices on ARAM: Mayhem.** Show a gold lead worked out from kills and assists (right in
   567 of 714 minutes), now that "Item gold", a coin flip there, is gone? Start an enemy's snowball
   timer by itself when it hits, which the rule under "Settled" on marks asks for. Time a Flash an
   augment renamed by Flash's own cooldown, or leave its mark refused?
14. **Play ranked with the quiet screen** and say what is missing or still too much. Tried on
    recorded games only, mostly other players': five full Rift games of the owner's are recorded. No
    number shows that seeing any of it wins more games.
15. **A win chance for ARAM: Mayhem**, trained on its own games and behind "Show experimental
    estimates" as the Rift's is: offered on 2026-12-27 and not answered.
16. **Play ARAM: Mayhem with the newest additions** and say whether they help: "even in", the next
    building, "Time for" and "Time's up" beside "Alive 5 v 2", and the nexus turrets beside an
    inhibitor's time. Tried on the 38 recorded games only, never in a live one. The card under the
    deaths after each game counts how often you stayed too long, against the 11 games before.

## Where everything is

- `src/leagueasymode/`: the engine. `recording/` and `recorder.py` record; `replay.py` replays;
  `doctor.py` looks recordings over; `player_forms.py` keeps a player on their own champion;
  `game_state.py` reads the game's answer; `patch_data.py` and `data_dragon.py` hold the patch's
  items and stats; `inference/` holds the estimators; `engine.py`,
  `overlay_server.py` and `overlay_state.py` serve the overlay.
- `overlay/web/`: the widgets' TypeScript, compiled into `src/leagueasymode/overlay_web/`.
- `overlay/macos/`: the Swift menu bar app.
- `docs/references/`: how recordings, the engine and the macOS app work.
- `docs/plans/overlay-and-inference.md`: the plan; `docs/log.md`: what changed and why.
- `docs/audit/review-2026-12-22.md`: the review, and where each of its findings stands.

## Do not commit

In `AGENTS.md`. Also: a raw recording (it holds other players' names); only `anonymize` copies.

## Settled; do not reopen without the owner

- The win chance, the likely places and the jungle path are hidden unless "Show experimental
  estimates" is on, until each beats its baseline on 20 or more Rift games (an independent
  review, 2026-11-04, which the owner asked to have acted on: "Make all the rec fixes"). The
  gold and experience bands are widened 1.06 and 1.3 times, measured on five sound Rift
  recordings (2026-12-22), to measure again with more.

- On the Rift what shows at a glance and with Tab is what the owner chose from drawings on
  2027-01-02 ("Do 1-5 remove noise add signal"). Gone with it: the camp timers, the contests, "take
  it" and every other message that names an action, the turret counts, item gold, what to build, "went
  back" and the callout for 4:00; and from the Tab overview win rates and the one-trick, main and
  streak tags, which an enemy's row still has before 3:00 and with "Detailed enemy rows".
- The numbers of "Fight now" and the win chance are the trained ones (the owner, 2026-12-27), though
  the win chance is a little worse on the five Rift games recorded, all lost: `docs/log.md`.
- A marked summoner spell shows League's own picture, not a letter (the owner, 2027-01-02: "Instead
  of F shouldn't it show a symbol"); an ultimate stays an R.
- An overlay on the Mac, not a second screen; League's local APIs, plus each patch's champion and
  item stats and its pictures of the summoner spells from Riot's Data Dragon, fetched once a patch and
  kept on disk (the owner, 2026-10-08:
  "pull the info from an API and then store it and refresh on patches / updates"). The plan, and
  the owner's messages of 2026-10-08.
- This season's spawn times: Voidgrubs 8:00, Herald 15:00, Baron 20:00 (the owner, 2026-10-08).
- Python engine, Swift shell, TypeScript widgets: the plan's recommended stack, approved with it.
- The client's post-game timeline as ground truth for scoring estimators: the plan, approved.
- What may show during a game (the plan's decision 4): everything. The owner, 2026-10-08:
  "everything is allowed. anything we can calculate / estimate / derive / infer / interpolate we
  should if it would be useful". This replaces the plan's policy, which left out enemy ultimate and
  summoner spell timers and instructions to the player. Facts are still tagged exact or estimate,
  so the overlay can say how sure it is. Restated 2026-10-28, when a session suggested dropping
  the ultimate marks over reports of Riot's 2025 rule on ultimate timers: "dont listen to rumors.
  if we can get the info from the local host server we can use it wither its manual or
  automated". So the marks (⌃⌥1 to 5, then F, D or R) stay. Removed on 2026-11-04 after an
  independent review flagged them, then restored the same day: "I can confirm this is allowed. I
  asked riot support" (the owner); do not remove them again. They stay manual only because the
  game's local API gives no enemy's spell casts or cooldowns: each player's two summoner spells
  by name, and cooldowns for the player on this machine alone. If a recorded game ever shows a
  field that changes when an enemy casts, the marks become automatic.
- `truststore` as a dependency, for HTTPS to Data Dragon (the owner, 2026-10-08).
- Pushing and opening pull requests need no asking; deletions on GitHub and force pushes stay off
  limits (the owner, 2026-10-08; `AGENTS.md`, rule 1).
- Keep building through the plan without waiting for merges: open each slice's pull request into
  `main` as it is ready, assuming the earlier ones will be merged (the owner, 2026-10-08: "keep
  building as well and putting in new mrs even if i havent merged"). A slice built on an unmerged
  one says so in its pull request, and targets `main` all the same.
- The hand-set thresholds are tweaked as games show what they should be, in one file anyone can
  edit: `tuning.json` (the owner, 2026-10-09: "we will tweak as needed. make sure there is an
  easy way to update them"; `docs/references/engine-and-overlay.md`, "Tuning").
- Reading each player's newest five timelines for their numbers at 10:00 (9.4): about 70
  requests a game at most, through the client's own session (the owner, 2026-10-09: "I am fine
  with this if the free developer key can handle this"; no developer key is used, and the pace
  would fit one's limits).

- The overlay is quiet at a glance and shows details only while Tab or Option is held, not while
  the player is dead (the owner, 2026-10-29: "maybe extra details onyl show if i hit tab"; "if it
  is goign to take my eyes off fights, it needs to be wort while info"; then, with the overview
  over ARAM's augment cards, "i should only show when i tab"). The Tab overview stands at the left
  edge, clear of League's scoreboard, augments and shop in the middle; `docs/log.md`. One exception
  since 2027-01-01, off the Rift: how many will be alive on each side when you are back, in the last
  ten seconds of a death and only when it is two or more against you.
- Off the Rift, what shows at a glance and with Tab is what the owner chose from mock-ups on
  2027-01-01 ("1,2,4,5,6"); the third, a warning while alive and outnumbered, was left out. The next
  building to hit and "Nexus open" came with a second choice, on 2027-01-02 ("Build both"), and
  "even in", "Time for" and "Time's up" with a third that day, in words that state a fact: Riot
  refuses apps that "dictate player decisions" ("Build the fact wording with the card").
- No kit eval suite for now (the owner, 2026-10-29: "Do we need evals? You can run it if you
  want"; Claude advised against it). The product is deterministic code with no model in the loop
  but the opt-in Claude's take; pytest and the browser tests guard behavior, and the accuracy
  history against each game's timeline, with CI's thresholds, is the eval of the estimators.
  Revisit when the recorded games are many enough to pin as cases (`enable_evals` is false in
  `.copier-answers.yml`).
- The layout plan and its decisions: widgets dropped on League's HUD move off automatically; ARAM
  times the inhibitors only (the owner, 2026-10-29: "approved, move them off automatically, no
  ARAM timers except inhib"); [docs/plans/overlay-layout.md](docs/plans/overlay-layout.md).
- Recorded games go, anonymized, to the owner's private repository
  `NickHarder/LeagueasyMode-recordings`, by themselves once a token is in the Keychain (the
  owner, 2026-10-28: "i want it automated if possible"; a private repository over a branch of the
  public one). Setup: `docs/references/recordings.md`, "Sending games".
- A name the anonymizer could not remove does not hold a game back: names it knows are replaced,
  the rest is sent (the owner, 2026-10-29: "i dont care about player names being anonmized tbh").
  `leagueasymode anonymize`, for copies committed to the public repository, still fails closed.

## Known limitations

- The gold and experience estimates are judged on five Rift games with 45 players, too few for a
  verdict. A large team lead is told smaller than it is; Swiftplay's bounties, its unseen income and
  three turret prices are not confirmed, and `inference/gold.py` says which.
- A new fit of the models is judged only on games made after the built-in numbers were trained
  (2026-12-27 20:00 UTC, `lessons.py`), and needs 20 of them. Whoever changes the built-in numbers
  moves that date and raises `WEIGHTS_FILE_VERSION` (`refit.py`).
- League's HUD regions (layout slice L.3) are a guess at its default HUD, as shares of the
  window; the shading in Edit layout shows them for the owner to check.
- Whether macOS lets the app read Tab's state without Input Monitoring is not yet seen.

- The dragon, Voidgrub, Herald and Baron rules contradict no kill in the three standard Rift games
  recorded (`uv run leagueasymode objectives <folder>`); the two Elder Dragon rules were never
  tested by one. Swiftplay's own rules are not known, so it shows no objective timer.
- On a Mac, not yet seen: that the engine stops when the app is killed, and that two engines never
  write one recording (both tested on Linux only); that League keeps the keyboard after an update or
  an alert; the notes shown above League in borderless; a strict `anonymize` of a raw recording.
- Two enemies on one champion in one team share a callout, and take nothing from the end-of-game
  stats in the roast's full case; with one champion on both teams the kill feed names both alike, so
  a kill there goes to whoever the scoreboard lists first. No recorded game has either.
- A spell one of ARAM: Mayhem's augments gives an enemy cannot be timed (no file has its cooldown):
  its mark is refused, a Flash the augment renamed included.
- Two engines at once (`leagueasymode record` beside the app) each record the game, and it is counted
  twice; the post-game window may then leave out the games before it. A lock against that could cost a game and was taken out (`docs/log.md`, 2026-12-22).
- Going back to build 284 or an older one loses, from "All your games", each game whose recording was deleted by
  hand: that build cannot read the lines kept since, and writes the file anew from the recordings.
- A death that began while the game was silent (a reconnect) is told as shorter in the post-game
  window, and may be told as not outnumbered. None of the owner's deaths in 48 recordings was one.
- "Stayed too long" is read from who died and what fell, never from where you were: the game gives
  no positions. The numbers behind "Time for" and "Time's up" were picked on the same 76 games they
  were counted on.
- A strip in a small window (1280 x 692) leaves out some "last seen" lines to stay off the minimap;
  which line goes first is the owner's to say.
- The first try on a Mac (the owner, 2026-10-28, an Apple silicon MacBook Pro, League
  windowed): the overlay showed nothing, and with "Let clicks through" turned off and "Edit
  layout" on, its invisible layer caught every click until the app was stopped. The menu item is
  gone, edit mode is tinted and ends on Escape, ⌃⌥⌘L or after two minutes, and the menu says
  whether the overlay page loaded. The second try (that build) showed the overlay over the game,
  but League's keys did nothing until ⌃⌥⌘L hid and showed it: the overlay held the keyboard
  without edit mode, by a path not yet known. It now hands the keyboard back by itself and the
  menu counts it; the next try says whether that was the path.
- Sightings (an enemy in sight has no circle on the minimap) rest on League's scoreboard
  showing an enemy's creep score, items and level only while your team sees them; if the game
  gives them through the fog, an enemy farming out of sight loses their circle for 3 seconds at
  a time. Not yet looked for in the recorded games. The owner ruled out reading the screen (2026-10-28).
- Edit mode (8.3) makes the overlay's panel key so its widgets take drags; that a
  non-activating panel takes them without bringing the app forward is seen on a Mac.
- The test item catalog (`tests/fixtures/client/items.json`) is hand-written: its prices are not
  this patch's, and the "finished item" rule (a full recipe of at least 2000 gold) and the support
  item names are to be checked on a real catalog.
- The role costs are a hand-set prior, not yet fitted on recorded games.
- The hand-set thresholds are first guesses but where `docs/log.md` says what they were tried on; all
  are in `tuning.json`.
- Each champion's usual damage (`inference/champion_damage.json`) is that of the games the recordings
  hold until 2026-12. A champion reworked since keeps the old one until
  `scripts/make_champion_damage.py` is run again.
- Loading-screen intel reads the client's ranked stats, match histories and past timelines. The
  recorded games hold real answers for the other players too, in the shape the engine reads (the
  newest twelve, looked at on 2026-12-22); a game in a mode never recorded may differ.
- Combat stats leave out runes, passives, stacks and buffs, so an estimate runs low for a champion
  that has them. Data Dragon's item stats leave out some stats (ability haste, lethality, magic
  penetration), which the overlay does not show anyway. The Data Dragon test files are
  hand-written; the reading is checked against the real 16.20.1 files. Data Dragon has given
  every champion an attack damage growth of 0 since 16.5.1, so the engine borrows 16.4.1's; a
  champion released since (Locke) has none, and a growth changed since is a patch behind.
- The Voidgrubs' 14:45 and the Herald's 19:45 leave times follow past seasons and one community
  guide.
- The Swift app moved to the Swift 6 language mode (8.6), whose concurrency checks it passes in
  CI; its threads are as before (AppKit's side on the main thread), which the test on a Mac
  confirms at run time.

## History

In `docs/log.md`, newest first.
