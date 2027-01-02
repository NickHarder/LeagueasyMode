---
type: Reference
title: The engine and the overlay page
description: How the engine turns the game's answers into the overlay's state, how that state reaches the widgets, how the page is built and tested, and how to run it all against a replay.
tags: [engine, overlay, architecture]
status: draft
generated: { by: claude-code/cloud, at: 2027-01-02T20:39:24Z }
sources:
  - id: engine
    resource: ../../src/leagueasymode/engine.py
  - id: game-state
    resource: ../../src/leagueasymode/game_state.py
  - id: objectives
    resource: ../../src/leagueasymode/inference/objectives.py
  - id: players
    resource: ../../src/leagueasymode/inference/players.py
  - id: patch-data
    resource: ../../src/leagueasymode/patch_data.py
  - id: roles
    resource: ../../src/leagueasymode/inference/roles.py
  - id: data-dragon
    resource: ../../src/leagueasymode/data_dragon.py
  - id: spell-pictures
    resource: ../../src/leagueasymode/spell_pictures.py
  - id: spell-pictures-page
    resource: ../../overlay/web/src/spell_pictures.ts
  - id: combat-stats
    resource: ../../src/leagueasymode/inference/combat_stats.py
  - id: player-intel
    resource: ../../src/leagueasymode/player_intel.py
  - id: intel
    resource: ../../src/leagueasymode/inference/intel.py
  - id: cooldowns
    resource: ../../src/leagueasymode/inference/cooldowns.py
  - id: snowballs
    resource: ../../src/leagueasymode/inference/snowballs.py
  - id: gold
    resource: ../../src/leagueasymode/inference/gold.py
  - id: experience
    resource: ../../src/leagueasymode/inference/experience.py
  - id: backs
    resource: ../../src/leagueasymode/inference/backs.py
  - id: build-path
    resource: ../../src/leagueasymode/inference/build_path.py
  - id: rift-map
    resource: ../../src/leagueasymode/inference/rift_map.py
  - id: clues
    resource: ../../src/leagueasymode/inference/clues.py
  - id: positions
    resource: ../../src/leagueasymode/inference/positions.py
  - id: jungle-path
    resource: ../../src/leagueasymode/inference/jungle_path.py
  - id: wards
    resource: ../../src/leagueasymode/inference/wards.py
  - id: league-settings
    resource: ../../src/leagueasymode/league_settings.py
  - id: win-chance
    resource: ../../src/leagueasymode/inference/win_chance.py
  - id: fights
    resource: ../../src/leagueasymode/inference/fights.py
  - id: contests
    resource: ../../src/leagueasymode/inference/contests.py
  - id: you
    resource: ../../src/leagueasymode/inference/you.py
  - id: their-damage
    resource: ../../src/leagueasymode/inference/their_damage.py
  - id: open-nexus
    resource: ../../src/leagueasymode/inference/open_nexus.py
  - id: rift
    resource: ../../overlay/web/src/rift.ts
  - id: sightings
    resource: ../../src/leagueasymode/inference/sightings.py
  - id: crash-reports
    resource: ../../src/leagueasymode/crash_reports.py
  - id: problem-report
    resource: ../../src/leagueasymode/problem_report.py
  - id: game-summary
    resource: ../../src/leagueasymode/game_summary.py
  - id: preferences
    resource: ../../src/leagueasymode/preferences.py
  - id: choices-file
    resource: ../../src/leagueasymode/choices_file.py
  - id: overlay-state
    resource: ../../src/leagueasymode/overlay_state.py
  - id: overlay-server
    resource: ../../src/leagueasymode/overlay_server.py
  - id: replay
    resource: ../../src/leagueasymode/replay.py
  - id: cli
    resource: ../../src/leagueasymode/cli.py
  - id: widgets
    resource: ../../overlay/web/src/overlay.ts
  - id: off-rift
    resource: ../../overlay/web/src/off_rift.ts
  - id: big-lead
    resource: ../../overlay/web/src/big_lead.ts
  - id: layout
    resource: ../../overlay/web/src/layout.ts
  - id: engine-status
    resource: ../../src/leagueasymode/engine_status.py
  - id: tuning
    resource: ../../src/leagueasymode/tuning.py
  - id: player-forms
    resource: ../../src/leagueasymode/player_forms.py
  - id: kept-feed
    resource: ../../src/leagueasymode/kept_feed.py
  - id: game-trends
    resource: ../../src/leagueasymode/game_trends.py
  - id: deaths
    resource: ../../src/leagueasymode/inference/deaths.py
  - id: deaths-page
    resource: ../../overlay/web/src/deaths_section.ts
  - id: big-leads
    resource: ../../src/leagueasymode/inference/big_leads.py
  - id: leads-page
    resource: ../../overlay/web/src/leads_section.ts
  - id: jungle-starts
    resource: ../../src/leagueasymode/jungle_starts.py
  - id: structures
    resource: ../../src/leagueasymode/inference/structures.py
  - id: howling-abyss
    resource: ../../src/leagueasymode/inference/howling_abyss.py
---

# The path of one answer

```
game API ─▶ GameApiClient ─▶ GameSnapshot ─▶ estimators ─▶ OverlayState ─▶ /events (SSE) ─▶ widgets
 (2999)      game_api.py     game_state.py    inference/    overlay_state.py  overlay_server.py  overlay.ts
```

- **`leagueasymode run`** starts the engine and the overlay's local server, records every game
  as `record` does (`LEAGUEASYMODE_RECORD_WHILE_RUNNING`), and prints one line,
  `LEAGUEASYMODE_OVERLAY_URL=http://127.0.0.1:<port>/`, which the macOS app reads to load the
  page. An app that quits before the engine has printed it is an ordinary stop, not a crash.[^cli]
- **The engine** asks the game twice a second, reads the answer into typed models, runs the
  estimators and, when the result differs from the last, hands it to every subscriber. A reader
  that falls behind gets the latest state only. The callouts are the one part that remembers:
  the engine compares each state with the one before.[^engine]
- **One missed answer is not the end of a game.** The game is over for the overlay after six polls
  in a row without one (`polling.unanswered_polls_before_no_game` in `tuning.json`, 3 seconds). A
  game that comes back after a silence keeps its marks, moments and team calls. It is another game
  when its clock has started over, or when fewer than half of its players were in the last one;
  every tracker then starts over with it. While the game keeps answering, a list that still holds
  everyone known before is the same game, however many bots the Practice Tool adds at once.[^engine]
- **Every player stays on the champion they play** (`PlayerFormTracker`). The game gives a form as
  the player's champion (Viego's possessed champion, "GnarBig", what Neeko looks like), and the
  estimators follow players by champion; so each is given back their own, by team and name, before
  anything reads the answer. Two players on one champion in a team stay two.[^player-forms] Neither
  is given a rank or a record: the client knows players by team and champion, and does not say
  which of the two is which.[^player-intel] The player on this machine is the one whose line bears
  `activePlayer.riotId`. The summoner name, which the game gives as the champion's for everyone but
  a Practice Tool's bots, decides only in an answer where no line bears it, so an enemy on your
  champion is not taken for you. A Riot ID with neither a game name nor a tag, as the "#" the game
  gives for a player it hides, is on every hidden line and tells nobody apart: the summoner name
  decides then.
  The kill feed names such a pair alike, so a kill there goes to whoever the scoreboard lists
  first.[^game-state]
- **The feed stays whole through a reconnect** (`FeedTracker`). After the player's own client comes
  back to a game, the game's list of events starts over with what happened since; the events it
  held before are put back in front of them before anything reads the answer, so an inhibitor that
  fell before the break still counts down, and the scoring, the post-game window and `doctor` read
  the whole game. One of the 47 recorded games had such a break.[^kept-feed]
- **The models of Riot's answer ignore fields they do not know**, unlike the project's own
  contracts, which refuse them: Riot adds fields between patches, and refusing one would stop the
  overlay mid-game on a patch day. The recorder keeps every answer whole, so nothing is lost.[^game-state]
- **The overlay's state** (`OverlayState`) is the contract with the widgets. Its JSON Schema is kept
  in `overlay/web/overlay_state.schema.json` beside `overlay/web/src/state.ts`, which mirrors it; one
  test fails when the schema file is out of date, another when the TypeScript of any page says
  something else than its schema (`tests/test_widget_contracts.py`).[^overlay-state]

# Estimators so far

| Estimator | Kind | Rules |
|---|---|---|
| Dragon and Elder Dragon timer, each side's dragons, the soul | exact: restates the kill feed and the map | first dragon at 5:00, a dragon respawns 5:00 after it dies, the Elder 6:00 after the soul dragon or the last Elder; the soul at 4 dragons, its element from the dragons killed when the map does not name it. Swiftplay has objective rules of its own that no source here gives, so it shows no dragon, objective or buff timer[^objectives] |
| Baron, Rift Herald and Voidgrubs timers | exact | first spawns this season (Voidgrubs 8:00, Herald 15:00, Baron 20:00) confirmed by the owner on 2026-10-08; Baron respawns 6:00 after he dies; the Voidgrubs leave at 14:45 and an untaken Herald at 19:45, 15 seconds before the next monster takes the pit, and the Herald does not return once taken; the Voidgrubs are gone once the feed says the third died (`HordeKill`). A rule a new season changes goes back to unverified and its times show with "~" until confirmed[^objectives] |
| Baron and Elder buffs | exact | to the team of the player who took the monster: Baron 3:00, Elder 2:30 |
| Players and death timers | exact | each player's side, role as the game names it, level, and, while dead, when they respawn (`respawnTimer` added to the clock) |
| Numbers window | exact | open while more enemies than allies are dead; it closes at the first respawn after which no more enemies than allies are dead; a death to come cannot be known, so it is never counted. Since 2027-01-02 the page shows it on no map: the next two rows stand in its place |
| Who is alive, off the Rift | exact now; at your return, as the respawns known then have it | one box at the top of the page, from the cards' death timers, which run from the kill on: Karthus, Sion and Kog'Maw count as down while they still act. "Alive 3 v 1, even in 0:07" while your team is at least two players ahead: 0:07 until it is no longer ahead at all, by the respawns known now, yours and theirs (until 2027-01-02 it was the time until the first of them is back). Where that never comes, as in a custom game against a smaller team, it says "next back 0:08" instead. It opens only for a lead the respawns leave standing 3 seconds, and then stays until the lead is gone. Over the 38 recorded games of ARAM: Mayhem that is 12.2 boxes a game, 1.0 of them gone within two seconds, where every lead of two would be 15.4 and 2.7. "Back in 0:06, 2 v 5", in red, in the last 10 seconds before you are back, when at least two more of them than of you will be alive a second after it: who is still down then counts as down, who dies meanwhile cannot be known. In the same games it showed 1.7 times a game and was right 52 times of 64, a second after the return; you were dead again within 30 seconds 38 times in 100 after it, and 19 in 100 after the 330 returns it said nothing about. With an inhibitor's timer, nothing at all shows at a glance for 63% of those games, marked spells left aside. Nothing shows while you are alive and behind. In Arena, whose sides are not two teams, neither shows. The page works it out, not the engine[^off-rift] |
| Who is alive, on the Rift | as the row above | the same box, "Alive 5 v 3, even in 0:35", with the same rule for opening and closing, from 14:00 on; before it, and off the Rift's late game, a lead opens little. When one or more of their inhibitors stand open, or their nexus, the box names it ("bot inhib open", "mid, bot inhibs open", "nexus open") and shows before 14:00 too. Nothing shows while you are dead, and no "Back in". Tried on other players' recorded games: when a kill puts a team two or more ahead from 14:00 with an enemy inhibitor open, that inhibitor falls within 45 seconds about 40 times in 100, and 21 in 100 at even numbers (the owner, 2027-01-02)[^rift] |
| Their jungler dead at Dragon | exact: both times are the game's | beside "Dragon up", or its time from 30 seconds before the spawn: "Zyra back 0:23". Only for a plain dragon, while their jungler is dead for 15 seconds or more after it is up, your own jungler and you are alive, and more of your team is alive than of theirs; once said it stays until the jungler is back, your team is no longer ahead, or you or your own jungler die. Both junglers' roles must be given or likely. Tried on games the rule was not made from, a bit less than once a game: the player's team took that dragon 58 times in 100 and theirs 5; with another of them dead instead, 36 and 16[^rift] |
| An open nexus on the Rift | exact: restates the kill feed by League's rules | "Enemy nexus open 2:41", "Your nexus open 2:41": both of its turrets and at least one of its side's inhibitors are down. The time runs to the first of the two turrets standing again (3:00 after its fall, at part of its health), or the last open inhibitor's return when that is sooner. In the finished games the recordings know of, all 924 nexus turrets fell with an inhibitor of their side down; of 379 nexuses 377 fell with an inhibitor down and 374 with no turret standing by this rule. A fall the feed lacks can hide one, never make one up. Not in Swiftplay, whose buildings also fall by themselves. Beside a lead the count names their nexus, and the pill is left out. In ARAM the turrets never come back: "The two bases of the Howling Abyss"[^open-nexus] |
| Callouts | exact: each states a fact at the moment it becomes true | "Zed is level 6" when an enemy crosses 6, 11 or 16 between two answers (not for levels already reached when the overlay starts); "2 enemies down for 0:24" once a fight, for the most enemies who all stay down 5 seconds or more (`callouts.numbers_window_min_seconds`), with the time until the first of those is back; "Baron in 1:00" (with "~" when the spawn time is provisional) when an objective comes within a minute; an objective's callout states the time really left; none names an action, which was the work of the "suggestions" until 2027-01-02 ("Baron up, 2 enemies down for 0:40: take it"): Riot refuses apps that "dictate player decisions"; each once per game, shown for six game seconds; what changed while the game was silent for more than 20 seconds, as in a reconnect, is old news and not called out. The page never shows a level ("Zed is level 6") or an item likely bought as a callout, nor a moment or a team call (the owner, 2026-10-29: "I don't want the extra clutter"): the enemy's row shows the rank of their ultimate, and the item is a guess, not a build seen. On the Rift it shows four kinds only, at a glance and held: a marked spell back, where the jungler usually starts, which side they are often on at 3:00, and a laner missing (an experimental estimate); with "Speak callouts" on, a numbers window, an objective soon and an inhibitor open are spoken there too; the strip at the top says the first from 14:00 or beside something that stands open, and an open inhibitor only beside a lead of two players. The other kinds (a level close, an item finished, a one-trick, a trip to base) reach nobody on the Rift; off it they show with the key held, where the engine makes them |
| Callouts in a fight | a rule over the callouts | a fight is on until 8 seconds after the last death on either side (`callouts.fight_quiet_seconds`). Meanwhile, news about an enemy's level, items, trip to base or absence waits, and is shown when the fight ends if it waited no more than 15 seconds (`held_callout_seconds`); an objective, an inhibitor open and a marked spell back come at once. A numbers window is called out once, when the fight ends, and only with at least 2 enemies down (`numbers_window_min_enemies`). The owner, after a game: each death made a callout, "its like i know". It is not on screen, where the count of who is alive says it with one time; a player who has callouts spoken still hears it |
| Focused enemy rows | a rule over the strip | on both maps, at a glance only an enemy with a marked spell running has a row, so most of the time the strip is not there (on the Rift since 2027-01-02: names, levels and deaths are on League's own screen). With the key held every enemy has one: role, name, the rank of their ultimate, the marked spells, level and respawn. A second line shows only what may change a decision now: rank and record before 3:00 and never a bare "Unranked", the next item when it is likely and they can likely afford it, the likely place of the jungler or a roaming laner, a power level soon, a jungle path, where their jungler was last seen taking a monster or a turret, for 20 seconds. "Detailed enemy rows" in Settings shows every line there is room for ("The widgets", below), their health, armor, magic resist and unspent gold on one line. Off the Rift a row is the number ⌃⌥1 to 5 picks the enemy by, their name, the spells marked on them and, held, when they are back. No second line shows there without "Detailed enemy rows", and no rank or record with it |
| Item gold, finished items, each team's item gold | exact for your team, at the patch's prices; an enemy's is as your team last saw it | each player's inventory priced at the catalog's total price (the scoreboard's price, which is what combining its parts costs, for an item the catalog lacks: none in 48 recorded games); a finished item is built from parts and into nothing, is not boots or a consumable, and costs at least 2000 gold, a floor to check on real data; a team's item gold is gold earned and spent, not gold in hand. The scoreboard shows an enemy's inventory as your team last saw it, so the enemies' half runs behind what they hold: against the timeline's spent gold the lead leaned to your team by 921 gold on average over 714 minutes of ARAM: Mayhem, where players buy while dead, by 1,263 on the three standard Rift games and by 1,158 on the two of Swiftplay. The page shows item gold nowhere: off the Rift not since 2027-01-01 (in ARAM: Mayhem the lead named the side with more spent gold in 371 of 714 minutes, a coin flip), on it not since 2027-01-02, where it named the team ahead in 73 of 100 minutes and the estimate of hidden gold, which stands in its place, in 94 |
| Item callouts | exact | "Caitlyn finished Infinity Edge" when a finished item appears in an enemy's inventory between two answers whose items were both known. Not on the Rift's screen since 2027-01-02 ("Callouts") |
| Roles (estimator 1) | given where the game assigns them; otherwise likely or a guess | each player gets a cost for each role from Smite, a support item, the other summoner spells and, after 3:00, the least CS on the team; each team's open roles go to its open players in the assignment of least total cost, found by trying all of them (120 for five); a player's role is "likely" when every assignment that changes it costs at least 2 more, otherwise a "guess". A team with more players without a position than roles left to give, as Arena may list, gives them no role. The costs are a hand-set prior. In all 7 Rift games recorded (Draft Pick, Ranked, Swiftplay) the scoreboard gives all ten positions, so the overlay's roles there are the game's own. With the positions hidden, the estimator finds 38 of 50 players in the 5 full games, from 0:00 to the end: every jungler and support, and top, mid and bottom taken for one another where the summoner spells do not tell them apart. All 591 player-minutes it called "likely" were right, and 454 of the 809 it called a "guess" |
| Combat stats (estimator 2) | exact for the player on this machine; an estimate for the others | the game gives the player on this machine's stats in full (`activePlayer.championStats`). For the others: the champion's base stats from the patch's Data Dragon files, each grown to the level by the game's formula, base + per-level × (level − 1) × (0.7025 + 0.0175 × (level − 1)), plus each item's stats; bonus attack speed adds up before it multiplies the base, up to 2.5; move speed slows above 415 and 490. Runes, passives, stacks and buffs are not counted, so an estimate runs low for a champion that has them; the recordings, which hold the exact stats of the player on this machine all game, are to measure by how much[^combat-stats] |
| Loading-screen intel (phase 3.1) | exact: restates the League client's answers | each player's solo rank (flex when solo has none); wins and losses over their last 20 games on Summoner's Rift, remakes (under 5:00) left out; the streak from the latest game; games and wins on this game's champion; the position at least 60% of at least five recent games were in, and "off-role" when this game's position, given or likely, differs. A past game's position is the player's place in their team, in the queues that give positions (Draft Pick, Ranked, Swiftplay): the client lists each team top, jungle, mid, bottom, support. The lane and role the match history guesses, used in the other queues alone, gave 60% of 2,178 past games right, 29% not at all and 11% wrong (half of the top laners called junglers); there, a jungler without Smite is no jungler. On the Rift the Tab overview gives each player's rank, last 20 games and "11 games on champ" ("new on champ" without one), with a tag only for who is off-role: the win rate over so few games, and the main, one-trick and streak tags, went on 2027-01-02. Off the Rift the Tab overview shows none of this but how many of their recent games in this game's own mode each player won ("12 of 21", blank without one): in an ARAM: Mayhem, those in ARAM: Mayhem, whichever of its seven queues each was in, and in no other mode; its "Classic-ish" variant's two queues are a mode of their own (`QueueRecord`, `queues_of_the_same_mode`)[^intel] |
| Where the enemy jungler starts (phase 9.1) | exact count of past games: restates where their recent jungle games' timelines placed them | for a likely jungler (at least half of their newest five games, and at least two, in the jungle), the side of their own jungle each of those games found them on at 1:00 (the timeline's frame nearest it, within 0:30), when they are at their first camp: blue buff's half or red buff's; anywhere else counts for neither. (Until 2026-12-22 it read 2:00, two or three camps later: of 1,235 starts the frame at 1:00 gives, 2:00 gave 813 the same, 111 the other side and 311 none.) The row says "starts red (top) 3/4": the side more games started on, the half of the map that side is for their team this game (the blue team's blue buff is in its top jungle, the red team's in its bottom), and the count. A callout before 1:30, "Vi usually starts red, top side (3 of 4)", when at least 70% of at least two games started there; the camps first spawn at 0:55 (the jungle path's row), and in two of the five full Rift games recorded the last of the past timelines came at 1:09 and 1:10, when a start is under way. Judged on 178 past jungle games of 71 players, each game left out in turn, a player's other games say their start 93 times of 123 (76%; always saying blue, 51%), and 65 of 79 (82%) where the callout's rule holds[^jungle-starts] |
| Champion pools (phase 9.3) | exact: counts the League client's match history | how many champions a player's recent games were on; "main" when this game's champion was played more than any other, in at least three of them; "one-trick" when at least 70% of at least eight were on it. The row says "3 on champ (main)" or "14 on champ (one-trick)"; the engine also makes a callout of an enemy one-trick before 1:30, "Zed is a one-trick (14 of 20 games)", which the Rift does not show since 2027-01-02[^intel] |
| Which side the enemy jungler is on at 3:00 | exact count of past games, and a habit of first clears | the same starts as above: a first clear ends on the other side from where it began. Once, from 2:30 to 3:00, "Viego usually starts bot (4 of 5): often top side 3:00 to 3:45", on the same 70% of at least two games, and not for a jungler who is dead or was in a kill already, whose clear is not their usual one. In 32 recorded games with such a habit 26 of the junglers were on that side at 3:00: few games. It stands since 2027-01-02 in the place of where they usually were at 4:00 (phase 9.2), which did not foretell the next game: 40 of 106 (38%; always saying the blue buff's half, 44%), and 11 of 33 where the callout's rule held. That count is read still, for the likely places alone[^jungle-starts] |
| Early leads in lane (phase 9.4) | exact average of past games: restates their recent games' timelines | each player's creep score (minions and monsters) and total gold at 10:00 in the timelines of their newest five games (the frame nearest 10:00, within 0:30), averaged over those in this game's position, or over all of them while the position is a guess. The row adds "10:00 76 CS 3.4k". Until 10:00 the You panel names the enemy in your role with their numbers, beside your creep score a minute times ten: "Zed at 10:00 ~76 CS 3.4k · you ~72"; not when your role or theirs is a guess[^player-intel] |
| Marked cooldowns (phase 3.2) | estimate | the player marks an enemy's spell from the macOS app (an enemy by their place in the strip, which is in role order on the Rift and in the game's own order elsewhere, then Flash, their other summoner spell, or their ultimate); the timer starts at the game time of the mark and lasts the patch's cooldown, the ultimate's at the rank the enemy's level gives (6, 11, 16), times 100 / (100 + haste), with the ability and summoner spell haste their items' descriptions state, and on ARAM's map the 70 summoner spell haste it gives everyone (the League wiki, as a web search quoted it on 2026-12-22; in 37 recorded games of ARAM: Mayhem, for players without haste boots, Cosmic Insight or an augment in the spell's place, 104 of the 354 spells other than the snowball that were cast at least twice were cast more often than the patch's cooldown allows, and 1 more often than this; of 187 snowballs 98 and 22 were, and 3 more often than this and a dash each time allow). In ARAM a snowball ("Mark") can be marked in the 3 seconds after it hits, when the scoreboard gives it no name, and once its owner dashed with it, which shows by the name coming back sooner, a quarter is taken off what is left; in the 38 recorded games of ARAM: Mayhem enemies hit again 621 times, 80 of them more than a second before a mark at the hit before would have run out without this, and 12 with it[^snowballs]. Flash is the enemy's Flash under either id the game gives it (`SummonerFlash`, or `Augment_ARAM_FlashySpell` once one of Mayhem's augments has renamed it: on some player in 3 of the 38 recorded games of Mayhem, on an enemy in 1), and their other spell is the one that is not; an enemy without Flash has their first spell marked as Flash. A spell an augment gives, the renamed Flash included, has its cooldown in no file, so a mark of it is refused and starts no timer; whether to time the renamed Flash by Flash's own cooldown is the owner's to say. Runes, augments and other haste are not known, so a spell may be back sooner. A callout says when it is back; a new game clears them[^cooldowns] |
| Ultimate rank | exact from the level, for an ultimate ranked the usual way | each enemy's row shows their ultimate's rank beside their name: "R1" to "R3" from level 6, 11 and 16, "no R" before 6; an ultimate with four ranks (Karma, Jayce, Elise, Nidalee) is learned at 1 and ranks up at 6, 11 and 16. How many ranks it has is the patch's files'; one ranked another way, like a basic ability, shows none. A marked ultimate's timer takes the same rank (`inference/cooldowns.py`). "Count the ultimates learned" in Settings, off unless turned on, adds to each team's heading in the Tab overview how many have theirs ("Your team · 4 ults learned"): learned, not ready, which is not known |
| Hidden gold (estimator 3, phase 3.5) | exact for the player on this machine (`activePlayer.currentGold`); an estimate with a band for the others | an income model, read off the owner's sound recordings of patches 16.20 to 16.22: your own gold, exact twice a second, and the match timelines of 529 past games. From what the game shows: 500 to start (yours too on the loading screen, where the game gives 0); passive gold of 2.04 a second from 1:05, the same all game; each creep at the rate of when it died, 20 gold a lane creep before 15:00, 21.5 to 25:00 and 25 after, 22.7 to 26 a point of a jungler's (one with Smite) creep score; a kill 300 gold up to level 6 and 10 more a level to 420, 100 more for the game's first, less the deaths in a row of a victim who had no kill or assist between them (30, 85, 125, 150, 180), plus a bounty of a third of the victim's kill and assist gold since their last death less 100 (up to 700), in proportion to how far the victim's team leads, in full from 2,000 gold, and half of what the kill is worth without that bounty shared by the assisters; turrets 50/25/25 to each of the destroying team and 600/500/400 shared by the champions the feed credits (outer with its plates until 14:00, then 250; inner; inhibitor), an inhibitor 35 shared, Baron and the Elder Dragon 150 each. From what it does not show: the 4.5 creeps a creep score given in tens leaves out on average; an enemy jungler's farm, which their score counts only as far as your team saw it, by their level (83 creeps at 9, 222 at 18); and what each role earns besides, by the clock (0 to 0.35 a second for the top, middle and jungle, up to 1.9 for the bottom lane at 11:00 to 15:00, 0.7 to 1.2 for the support, whose item's gold is in it). Not confirmed are the 500, 400 and 250 shared for an inner turret, an inhibitor's and an outer one without plates: in the minute one falls the past games show about 330, 315 and 160, but paid so the players' gold was no better and the teams' lead worse. Swiftplay has numbers of its own (`swiftplay_gold`): 1,400 to start, prices 5% higher at 1:05 and 61% at 28:00, a kill 300 before that raise whatever the victim's level and whether or not it is the game's first (read from your own exact gold, six assists on victims of level 18 that paid half of a flat 300 to within 1%, and from the minutes of 117 past games, where a level adds 0.4 gold give or take 0.6), 0.87 of standard Rift's price for a jungle camp, Baron and the Elder Dragon the same 150 raised with the clock (241 and 236 on your own gold), 0.0033 gold a second for each gold behind the ten players' average, and up to 4.4 a second a role that no event explains. Its bounties are taken to be standard Rift's, which is not confirmed: the killer gets about half of one in the past games. A filter corrects the model: total gold is a normal estimate carried forward by that income, off by 0.3 gold for each second since 2:30 (one standard deviation; 0.7 since 1:15 in Swiftplay; more for an enemy jungler), as the model is over the past games; it is never below what the inventory cost plus what was drunk, placed, grown up or lost on a sale (30%, 60% of a starter item, a Refillable Potion among them, nothing when undone within 30 seconds, boots and a jungle pet included; your own by the gold that came back, a potion, a ward or an elixir too), less what was given and never bought; the bottom laner's boots, which their quest moves out of the inventory from 11:30 on, still count; a shopping trip of at least 300 gold, over once nothing is bought for 5 seconds, is a measurement of the inventory's cost plus what is left in hand, weighed against the model as a Kalman filter weighs one: 190 ± 200 for a teammate and 550 ± 470 for an enemy, whose trip is seen only when they next are and who has earned more since (360 ± 410 and 700 ± 450 in Swiftplay). An enemy does not hold all of those 550 any more: 309 on average in the 20 recorded minutes that began just after such a trip was seen, so 300 is taken to be in hand and the rest spent on items not seen yet (in Swiftplay they held about all of the 700). Your own gold corrects nobody else's: over the past games of standard Rift one player's error says nothing of another's. In Swiftplay the ten players' errors go together, the later the more (a correlation of 0.42 with a teammate at 20:00 and of 0.41 with an opponent). As both teams share it, it cancels in the teams' lead, whose band held the truth 77 to 98% of the time in 117 past Swiftplay games and is not widened for it; a band for one team's total, which is shown nowhere, would hold only 66 to 73%. The band is meant to hold the truth 4 times in 5: 1.28 standard deviations, widened 1.06 times (`band_width_scale`); on the owner's five full Rift recordings, each left out in turn, the width the other four ask for held the gold earned 73, 72, 81, 86 and 85% of the time. That is five games and 45 players, however many minutes they make: a player's error is much the same a minute later (a correlation of 0.79). Only that width and the quarter below were judged by leaving games out. What is left in hand after a trip, Swiftplay's raise of the prices and how sure the quarter is were read off the same five games, so how often the band holds in the next one is not known yet. What a player holds is what they earned less what they own; an enemy's items are shown as last seen, so of what an enemy seems to hold beyond 500 gold a quarter is taken to be spent already, give or take 0.55 of it, and what they hold has a band of its own (`unspent_band_gold`), which held the truth in 85, 71, 82, 87 and 81% of the enemies' minutes of those games. What an enemy holds is 281, 315, 294, 424 and 504 gold off there on average, and leans toward more than they do by 62 to 119; "can likely afford" (75% and more) came true 30 times of 42. Each team's total is the sum, the lead's band the ten bands in quadrature. `leagueasymode score` reports the lead's error with its sign, how often its band holds it and how often it names the team ahead: on the five recorded games it leans +423, -91, -397, -217 and +415 gold toward your own team (+663, -142, -419, -177 and +181 when what is left after a trip is set on the mode's other games), its band holds 79, 91, 62, 90 and 83% of the minutes, and it names the right team in 91, 96, 100, 95 and 86%. A large lead is told smaller than it is: over the past games a team 3,000 or more behind seemed 380 to 520 gold better off than it was, and in Swiftplay up to 2,000 at 23:00 to 26:00. A clock that runs back starts a new game. Without the patch's item catalog no estimate of gold is shown once any player holds an item (the You panel's gold in hand is the game's own figure and stays): the scoreboard's price of an item is what combining its parts costs (29% of what the inventories of 48 recorded games were worth), so your own gold read thousands short and was called exact; the tracker follows every answer all the same, so that what is earned and spent meanwhile is not lost; with the experimental estimates on, the win chance then takes no gold lead and the "behind but winnable" call is not said; `leagueasymode score` and the training keep no gold of such a minute either, and take an item list in which no item can be read for none[^gold] |
| Hidden experience (estimator 4, phase 3.6) | an estimate for every player, yours included: the game gives levels, not experience | a level takes 280 experience at 2 and 100 more at each level after (18,360 by 18). A level-up seen pins a player's experience at what the level takes; between level-ups it grows, while they are alive and from 1:05, at the rate players of their role gain it at that level (standard Rift: a top laner 9.3 a second and 12.6 from level 9, a middle laner 9.7 falling to 8.8 and rising to 11.6, a bottom laner 6.4 to 12.8, a support 6.0, 5.2 from level 3 and up to 12.8, a jungler 9.5 for the first camps, 6.0 from level 3 and up to 13.8), read off 529 past games of patches 16.20 to 16.22 in the recordings. Swiftplay starts everyone at level 3 with its 660 experience and has faster rates of its own, from 117 past games. The pace a player kept over their last two levels counts for three tenths. The estimate never leaves the level the scoreboard gives, and is the mean of what the rate says among the amounts that leave them at that level; from level 18, where the client counts on without a level to hold it, it is not held back. A player first seen above the starting level is where their role usually is by then when that falls inside their level, else halfway through it. The error grows with the root of what was gained since the level-up, in lumps of 11 experience a level of the player's (a kill, a wave, a camp), and the band is widened 1.3 times (`band_width_scale`): on the owner's five full Rift recordings, each left out in turn, it held the truth 79, 83, 86, 70 and 80% of the time, which is five games and 50 players, not the 1,220 player-minutes they make; the rates come from the past games, none of them one of the five. A power level's time (6, 11, 16) adds the usual time of the levels between, and starts when a dead player respawns. A callout "Zed hits 6 in ~0:15" comes when an enemy is estimated within 0:20 of 6, 11 or 16 and their experience now is sure to within 0:20 of it[^experience] |
| Build path (estimator 5, phase 3.8) | estimate | every finished Summoner's Rift item in the store a player does not own is a candidate, unless it is boots, for another champion, or made by an ally. Each scores 3 × the share of its price the components held already pay (walking its recipe down: a component held counts at its price, one not held is looked into), plus 2 × the share of the player's recent games on this champion that ended with it (half the share over their other games when they have none on it), plus 1 × how many of its stat categories suit the champion's main class (0.7) and second (0.3), from Data Dragon's tags; the weights and the class's categories are a first guess. The best is the next item, its likelihood its share of exp(3 × score) over all. What is left to pay is its price less the components held toward it; the gold estimate gives the chance they hold that much now and, at their income so far, when they will. A callout says when an enemy becomes likely (75%) to afford it ("Caitlyn can likely buy Infinity Edge"): their next trip to base brings it[^build-path] |
| Backs (estimator 6, phase 3.7) | inferred; the way back an estimate | buying needs the fountain, so a purchase made alive is a trip to base: not one before 1:30, nor one while dead or within 0:30 of respawning, and purchases within 0:30 of a trip's first belong to it, and nothing is read before the item catalog has come, and what a rune gives (biscuits, elixirs, Slightly Magical Footwear: not in the patch's store) is no purchase, nor is the support item's last upgrade, which is free. An enemy's purchase comes up only once they are back in sight, on the map already in 26 of 28 cases recorded, so that for enemies the time is late and the way back over: on no row since 2027-01-02, unless "Show experimental estimates" is on. Of 148 enemy trips read in the five Rift games, 15 were no trip at all: shopping while dead, first seen more than 0:30 after the respawn. The way back is 5 seconds of shopping, then the walk along the map from the fountain to where they play (their lane's outer turret, or their red buff for a jungler) at the player's move speed: the game's own for you, the combat stats estimate for the others, 380 without the patch's stats. A callout says when the enemy jungler, whom the map rarely shows, has gone back ("Vi went back: in the jungle again in ~0:20"), not for a trip made before the overlay starts; it too shows nowhere on the Rift since 2027-01-02[^backs] |
| The map (phase 4.1) | a hand-built model of the Rift | 81 walkable points in the game's coordinates (fountains, bases, every lane's turrets, every camp, the river, the scuttle crabs, both pits) in regions (each lane, each team's jungle above and below mid, each side of the river, each base), joined by paths a champion can walk; the blue half is written down and the red half is its turn about the center. Walks are shortest paths along straight segments (Dijkstra), so a little short of a real path around the walls. The coordinates are from memory, to within a few hundred units; the harness measures how far the timeline's positions lie from the paths[^rift-map] |
| Clues to positions (phase 4.2) | inferred | the moments a player's place is pinned: the killer and assisters of a turret or inhibitor at it, of Dragon at its pit, of Baron, the Herald or the Voidgrubs (`HordeKill`: all 9 recorded kills lay within 660 units of it) at Baron's; a champion a turret kills at that turret; a respawn, or the shopping of a trip to base of your own team, in base (an enemy's new item shows once they are back in sight: within 0:12 of it 26 of 28 stood too far from base to have walked, and 0 of 32 allies, so it places no enemy); creep score rising, a laner in their lane until 14:00 (at its outer turret, for the map; 78 of 86 rises were there) or a jungler in a jungle (theirs or, invading, the other's: the score cannot tell). From 14:00 a laner's rise names no lane (25 of 88 were in their own). Measured on the five full Rift games recorded, against the timeline's positions. A kill between champions names no place and is no clue here. On the Rift only the enemy jungler's row shows one, a monster or a turret taken, for 20 seconds and unless they are dead ("at Dragon 0:12 ago"): they were still on that side 95 times in 100 ten seconds after, 80 after twenty and 61 after forty. A laner's says what their lane does, and "in base" nothing of where they are now. Off the Rift none is worked out[^clues] |
| Positions (estimator 7, phase 4.3) | estimate | a chance for each of the map's points (a histogram filter, the exact form of the particle filter the plan names). From a player's latest clue (a point, or a lane's or a jungle's points), they can be at any point they could have walked to since at their move speed, and 3,000 units farther out of their fountain, which they leave at a run; each is weighed by the share of the time a player of their role spends in its region until 14:00, until 21:00 and after (a top laner in the top lane 76%, 51% and 21%), spread over the region's points. The shares are counted over 171,692 positions in the timelines of 693 past Rift games the recordings hold (`ROLE_REGION_SHARES`). In Swiftplay the stages end at 11:00 and 15:00: its lanes open sooner. Ends chosen on one half of the 123 past Swiftplay games score, on the other half, a Brier of 0.187 and 0.192 for a laner being away from their lane, where the standard game's score 0.207 and 0.206. On the five full Rift games recorded (three standard, two Swiftplay), none of them among the 693, the likeliest region is right in 51% of 1,133 player-minutes, and in each game more often than the region past players of the role were most often in at that minute (45%, or 46% counted in the same mode alone; the role's own lane 41%; the last clue's place 24%). The chance away from their lane scores a Brier of 0.169 (the base rate by role and minute 0.186, or 0.180 in the same mode alone, worse in each game; a coin 0.250). Before 2026-12-22 these were 44% and 0.269, worse than a coin. The shares and Swiftplay's stages come from other games, but the rules of which clue places whom, and how far a champion may have gone, were set while looking at these five: for those it is not a result on games left out. Junglers are the weak part: 28% right. The overlay draws the likely places of enemies alone, and there the clues add little to the role's habits: over 592 player-minutes of enemies the likeliest region is right in 48% and their role's usual one, by the table alone, in 46%; once they are unseen 0:10, when the row shows a place, in 41% and 42% of 382, and the chance away from their lane scores 0.186 and 0.186 over the 299 of laners. So the likely places do not yet beat their baseline where they are shown. `leagueasymode score` prints both for each game. Without a clue they start in their fountain at 0:00. Out of it: the three likeliest regions in words from your side ("their top jungle"), the chance they are away from where they play, the time unseen (since their latest clue, or your team's latest sighting of them when that is later), and the soonest they could be in the middle of each lane (the walk at full speed less the time since, and less the fountain's 3,000 units). An enemy unseen 0:10 shows "likely bot lane 60% · unseen 0:25". The callout "Zed missing 0:25: can reach mid in ~0:12" names the enemy unseen 0:20 or more, likely (50%) away, who could reach your lane soonest within 0:20; one at a time, at most once every 0:30. Each card now says whether it is you (`is_you`). From 3:00 to 5:00, a jungler whose past games say where they usually are at 4:00 (phase 9.2) has each half of the map weighed by three times their share of games there, a game added to each half (3 of 4 on one half gives it 12/7, an even record 1 each), so the "missing" callouts and the minimap lean the way they usually go (phase 9.7)[^positions] |
| Jungle path (estimator 8, phase 4.4) | estimate | each jungler's (the player in the jungle role) creep score rises in bursts, rises within 6 seconds being one camp finished at the last. Which camp each burst was is decoded from what fits: a camp is up at its first spawn (0:55, measured: at 1:00, 1,268 of 1,372 junglers of the recordings' past games stand at a camp, and the first is done by 1:16; the scuttle crabs 3:30) and its respawn after its last clear (buffs 5:00, other camps 2:15, the scuttles 2:30), unconfirmed this season but for the first spawn; between two camps the jungler walks the map at their move speed and takes the camp's clear time (8 to 12 seconds, a first guess). The likeliest path wastes the least time between camps (a unit of log chance for each 20 seconds) and stays in their own jungle (a camp of the other's is 0.3 as likely); a burst nothing could have finished costs 5 units more. The respawn rule needs the whole path, so the decoding keeps the 40 best paths with their history (a beam search, Viterbi with memory); a burst under way waits until it is over. Out of it: the last three camps, the next camp (the one of their own they could start soonest) and when, and each camp cleared that is not back yet. The enemy jungler's row shows "path their red → their krugs · next their raptors ~0:15", and the strip "Camps: their krugs 1:10 · their red 3:40" (the four soonest back). One burst alone cannot tell a camp from another that fits as well, such as the two buffs at 1:07; the next bursts settle it. When their past games say where they usually start (phase 9.1), the first camp, when finished by 2:00 (so not the first one an overlay started later sees), also weighs the log of twice their share of starts on its side of their jungle, with a game added on each side (3 red of 4 gives red 4/6), so an even record weighs nothing; since a red-side clear and its blue-side mirror fit the bursts about as well, a habit can turn the whole early path. Post-game scoring decodes the same way, and scores each habit against the game's own start and 4:00 (phase 9.6). What it has to go on is thin: creep scores come only in tens, two or three camps a rise, and most of the enemy jungler's camps are never counted (50 to 80 at the end of games in which they took 110 to 206). Whether the enemy jungler's path, the only one written out, is worth anything is not known yet: the five full Rift games recorded judge it at 9 positions, where the camp decoded last is 3,967 units from the jungler on average and the middle of their own jungle 5,055, the camp nearer at 7. `leagueasymode score` prints both for each game. Over all 44 positions, 35 of them yours or your own jungler's, the camp is 4,448 units off: nearer than a camp of their own jungle picked at random (4,860), farther than the middle of that jungle (4,179). The camps being timed, in the strip and on the minimap, come from both junglers' paths; on recorded games they were no better than chance, so since 2027-01-02 they show with "Show experimental estimates" alone, as the path does. The first spawn's repair changed none of the 220 camps decoded at a minute's start, and decoding two or three camps a rise is farther than the middle too[^jungle-path] |
| Control wards (estimator 9, phase 4.5) | estimate | a player's count of control wards dropping while alive is a placement, at that moment; where is the position estimate's likeliest region then, with its chance. One control ward per player is down at a time, so a new one replaces their last; a ward's destruction is never seen, so each shows until its owner places another, or for five minutes. The strip shows the enemies' latest three: "Wards: Vi likely top river 60% · 2:10 ago"[^wards] |
| The minimap layer (phase 4.6) | draws the estimates above | `leagueasymode run` reads League's own settings file once (`game.cfg`, in League's `Config` folder; `LEAGUEASYMODE_LEAGUE_GAME_CONFIG` for another place): the minimap's scale and whether it is flipped to the left. The layer sits in that corner, sized 22% of the window's height times the scale (a first guess, to check against League's minimap on the Mac), and draws each living enemy's likeliest region (a circle, larger and darker with its chance, and the champion's first three letters), but not for an enemy in sight, whom League's own minimap shows (see Sightings), each camp down with the time until it is back, and each enemy control ward. A settings file that is missing or cannot be read leaves a scale of 1 on the right[^league-settings] |
| Off the Rift (phase 10.5) | exact: the game names its map | on a map other than Summoner's Rift (`gameData.mapNumber` other than 11: ARAM and its Mayhem on 12, Arena on 30), the Rift's dragon, objective and buff timers, turrets per lane, jungle paths, camps, control wards, positions and contests are not worked out, and the page hides the minimap layer (`is_summoners_rift`). The players, their items, levels, respawns, combat stats, marked cooldowns and the kind of their damage are still worked out, and the fight; of these the page shows what "Who is alive", "Focused enemy rows" and "Item gold" above say. Hidden gold, hidden experience, backs and the win chance are left out too: their models were set for the Rift's starting gold, income, levels and fountain, so they wait to be tuned on other maps' recorded games (the owner, 2026-10-28: "yes hide them in aram until tuned"). Inhibitor timers stay, the only timers off the Rift (the owner, 2026-10-29: "no ARAM timers except inhib"): on the Howling Abyss an inhibitor comes back 4:10 after it falls, as each of the 32 that came back did in the owner's 38 recorded games of ARAM: Mayhem, to the second; on another map the Rift's 5:00 stands in with `is_rule_verified` false and the page marks it "~". The game's "inhibitor respawned" event ends a timer on time either way. The page gives no one a role off the Rift, and no one is off their role there (the owner: "when in aram there is no bot jg top etc positions"). Nor does a card there say where a player starts in the jungle, which side they are often on at 3:00 or their creep score at 10:00, which are their Rift games': none is called out, and the You panel names no lane opponent. An answer that names no map counts as the Rift. The scoring harness follows the same line: off the Rift it scores only the combat stats, the enemy's damage mix, the next items and the fights, and an ARAM's own game gives the Rift's win chance no samples to refit on, though the past Rift games its recording holds do (the owner's ARAMs had scored roles 0/10 and a win chance worse than a coin flip, from models the overlay never used there) |
| Sightings | inferred from what the game gives only in sight | the game's API gives no positions and no vision, so an enemy counts as seen when their creep score, items or level change while they are alive (League's scoreboard shows these as they were when your team last saw them: in the five full Rift games recorded, an enemy's new item came up when they were out on the map in 26 of 28 cases, an ally's in base in all 32; at the minutes of the recorded games on the Rift's map the enemies' creep score was 16.7 behind the timeline's on average and your own team's 4.1 (creep scores, everyone's, come only in tens), and their level was behind 22 times in 681, your own team's never), or when a champion kill puts them in your team's sight: they killed one of your team or helped to, or your team killed them. A sighting names no place; for 3 seconds after one (`positions.seen_for_seconds`) the enemy's card says they are in sight and the minimap draws no likely place for them. An enemy in plain sight who changes nothing is not seen this way. The owner's idea, 2026-10-28, in place of reading the screen[^sightings] |
| Roaming (the minimap's "jungler and roamers only") | from the positions estimate | a laner (top, mid, bot or support) whose position estimate puts them at least 50% likely away from their lane (`positions.roaming_chance` in `tuning.json`) is roaming (`is_roaming` on their card). With "Minimap: jungler and roamers only" on in Settings, off unless turned on, the minimap layer marks only the enemy jungler and roaming laners, so a laner holding their wave, as a top laner freezing it, stays off it. Late in the game this leaves nobody off: with no clue, each laner is likelier away than in the lane they began in after 21:00 (72% to 91%), as past games' timelines have it, and so is each but the top laner from 14:00 (in Swiftplay from 15:00 and 11:00). The owner, 2026-10-29: "yes add the minimap setting for jungler and roaming laners" |
| Fights (estimator 10, phase 5.2) | estimate | an even fight now: every living player of both teams at full health, all at once. Each player's damage a second, from their combat stats: auto attacks, attack damage times attack speed, physical; abilities, 4 a level plus 0.4 of ability power and 0.2 of attack damage, magic in the share Riot rates the champion (Data Dragon's `info`, magic over attack and magic; half when unrated). Each player's effective health is their health over the share of the other team's damage mix that gets through their armor and magic resist (100 / (100 + resistance)). By Lanchester's square law the side whose damage times health is greater wins; the chance is a logistic of 1.3 × the logarithm of the ratio, so 5 against 4 alike is about 64%. Runes, penetration, shields, heals, crowd control, range and cooldowns are left out, and the damage's shares are first guesses. The 1.3 is trained, on 2026-12-27, on 707 fights of 42 recorded games, 37 of them ARAMs: on the games left out of each fit it scores a mean Brier of 0.220, where the first guess, 2, scored 0.225 and a coin scores 0.250. The guess was too sure, above all in ARAM: the fights it gave 85% were won 72% of the time, those it gave 64% half of the time. Post-game scoring weighs a fight by the players its kills credit, which are known only after it: in 2,180 fights of past games the side with more of them won 75% of the time and the side with the gold lead 62%, so that a score has these to beat, not a coin. That 0.220 was for the players who turned out to be in the fight. What the strip said was the chance with everyone alive, and that scored 0.293 on 656 fights of ARAM: Mayhem, where a coin scores 0.250, and 0.257 on the Rift: in Mayhem a team it gave 65% or more won 48 in 100 of those fights. So since 2027-01-02 "Fight now ~64% 5v4" shows with "Show experimental estimates" alone, with at least two alive on each side. It is still scored after every game[^fights] |
| Objective contests (estimator 11, phase 5.3) | estimate | for Dragon, the Elder Dragon and Baron, once up or within 0:30 of spawning: how long your living team takes to kill it, and the chance the enemy reaches its pit first. The monster's health (2026, from patch 26.1's notes, unconfirmed): Baron 16,300 + 190 a minute from the start, armor 34, magic resist 32; the Elder 11,500 + 290 a minute after 25:00, 34 and 32; a drake 3,625 + 375 a level of the champions' average level (6 to 18), 21 and 30; less a Smite when an ally has one (600; 1,000 from 12:00, taken as upgraded). Over the team's damage a second (estimator 10) through its armor and magic resist. A living enemy's chance to arrive is the share of the position filter's chance (estimator 7) on points within that time of the pit at their full speed, counting the wait for the spawn; a dead one arrives once respawned and walked from their fountain. The enemy contests when any one arrives: 1 less the product of each one's chance of not. The objective strip shows "Baron ~0:38 with 4 · contest ~60% (Vi)", naming the likeliest from 20%. The time to kill is far too short (0:12 for a first dragon, where the fastest recorded took 20 seconds), and it counts on everyone alive helping, as they did 15 times in 100, so since 2027-01-02 it shows with "Show experimental estimates" alone. Never scored on a real game before: until 2026-12-22 the harness asked the timeline for the taking team, which the League client leaves out, and so found none of your takes; it reads who took the monster now (10 of the 25 takes in the five full Rift games recorded were yours, 6 of them contested), on a machine that has the patch's stats[^contests] |
| Their damage | an estimate | with the key held, how much of what the enemy team deals to champions is physical and how much magic, to choose armor or magic resist by: "92% of their damage is magic"; from 41 to 59% of either, "Their damage: half physical, half magic". Each champion counts with its average physical and magic damage to champions a minute over some thousands of finished games, by Riot's own count at their end, the Howling Abyss and the Rift apart (`champion_damage.json`, written by `scripts/make_champion_damage.py`), and each enemy by what their items are worth on top of a start's gold; a champion with fewer than three games on one of the two maps by its games on both, those of the other at this map's size (a minute on the Rift holds about a third of the damage of one in ARAM: Mayhem), and a champion too new for the averages by Riot's rating of it. Tried on recorded games that are in none of the averages: in 36 of ARAM: Mayhem it is 4.5 points off on average and names the larger kind in 30, where the old line, worked out from attack damage and ability power, was 30 points off and named it in 15; on five of the Rift, 7.1 points off and 5 of 5. When it named a kind, that was the larger one in 449 of 452 minutes. True damage is in neither share[^their-damage] |
| You (estimator 13, phase 5.4) | exact numbers through formulas | from your own gold, which the game gives in full. Holding gold: how long your unspent gold has stayed at 1,300 or more while alive (a first guess), shown from 0:30: "1.7k held 0:48". A panel on the left shows it under their damage with the key held, and until 10:00 the lane opponent's usual creep score and gold then (phase 9.4). What to build and your creep pace, once under it, went on 2027-01-02[^you] |
| Not yet shown (2026-11-04) | estimate | the win chance, the likely places (each enemy's "likely …", whether they roam, the minimap's circles and the "missing" callouts built on them), the control wards (each put where its owner likely was), the jungle path and, since 2027-01-02, the chance of a fight now, the objective contests, the camps' respawns and the enemies' trips to base are left out of what the overlay shows, unless "Show experimental estimates" is on (`without_unproven_estimates`, `engine.py`). The post-game window follows the same setting: `/summary` empties the win chance and its swings without it (`last-game.json` keeps them), and the window drops "Your win chance" and "What swung it". An independent review scored the owner's recorded Rift games: a win chance no better than a coin flip (Brier 0.404 and 0.249; a coin flip 0.250), the likeliest region right 25% to 38% of the time, the jungle path some 4,500 units off. Measured again on 2026-12-22 on five sound recordings, after repairs, the likely places and the chance away beat their baselines over all ten players, but not for the enemies unseen 0:10, whose places alone the overlay draws (the row on positions says by how much); the win chance beats a coin in four of the five, all lost, too few to show it by, and 9 positions are too few to judge the enemy jungler's path by (the row on it). Each comes back once it beats its baseline (the coin flip; a player at their role's usual place) on 20 or more Rift games, as `leagueasymode thresholds` measures; the likely places and the jungle path by the enemies' lines of `leagueasymode score`; the chance of a fight by a score of everyone alive, which is not made yet ([DR-03](/metrics/DR-03.md)). They are still worked out and scored after every game |
| Win chance (estimator 12, phase 5.1) | estimate | a logistic model from your side: the log-odds of a win add 8.6 per unit of the gold lead over what a team has earned on average (at least 12,500, so that an early kill is not a won game), 0.52 per level of lead per player, 0.11 per turret (theirs down less yours, from the feed), 0.27 per inhibitor down, 0.36 per dragon, 0.35 for the soul, 0.49 for a Baron buff running and 0.17 for an Elder's (minus the same for theirs), 0.24 per player alive of lead at 30:00 (less before, up to 0.36 after 45:00), and 0.14 less for the blue side. A gold lead of 2 to 3k at 15:00, with the levels that go with it, is given 75 in 100, and 77 in 100 such games were won; one of 4 to 6k 90, against 87. Seasons 7 to 10 had much the same. The gold lead is the team gold estimate, with its band; the item gold lead stands in while it is unknown. The chance is averaged over the gold lead's band (the probit approximation), so an unsure lead counts for less. The weights are trained since 2026-12-27 on 19,239 minutes of 693 Rift games: five as the engine read them live, the others read from their timelines, nearly all of them past games of the players met (`past_games.py`); each game counted once however long it ran. On the games left out of each fit they score a mean Brier of 0.180, where the first guesses scored 0.186 and a coin scores 0.250. The fit is pulled toward the first guesses, lightly enough that the gold's weight comes out the same from a guess of 5 as from one of 20. The Elder's and the soul's are the least sure, on few games: a team that takes one leads in gold and levels already, and on top of those the Elder shows little. The blue side's is weak too: blue won 46 in 100 of these games, which could still be chance. On the five full Rift games recorded, all lost, they score a little worse, 0.222 against 0.211 minute by minute, which five lost games cannot decide. On 2026-12-22 a first fit had been left out for that reason alone (0.213 against 0.206, game by game); the owner chose the trained ones on 2026-12-27. They beat the coin in four of the five; the fifth was a lead of 6,700 at 12:00, lost. The kill lead alone scores 0.225. What it reads of turrets, inhibitors, dragons and Barons is exact in all 131 minutes past 0:00, and the gold lead is no longer what holds it back: with the timeline's own the hand-set weights scored 0.206 (0.441 on the fifth). A fit on the five themselves learns only that they were lost (0.72 on the one played on the red side, left out). The strip's header shows "Win ~64% · gold +2.1k, Baron": the two things moving it most, from your side[^win-chance] |
| Inhibitors down | exact | back 5:00 after they fall (4:10 in ARAM), or when the feed says they respawned, or are about to (`InhibRespawningSoon`), which corrects the timer; `Inhib_TOrder_L2_P1_…` is Order's top inhibitor (`structure_names.py`) |
| Structures (phase 8.5) | exact | each side's outer, inner and inhibitor turrets down per lane, from the feed's turret names (`Turret_TChaos_L0_P1_…`: Chaos's bottom inhibitor turret; lane 0 bot, 1 mid, 2 top; place 3 outer, 2 inner, 1 inhibitor, 4 and 5 nexus, read against the match timelines of the owner's games, `structure_names.py`). Until 2026-10-30 the code read only the names open-source readers give (`Turret_T2_R_01_A`, `Barracks_T2_R1`), which never came in a real game, so no turret or inhibitor was ever read: no turrets per lane, no inhibitor timer, no turret gold, no turret clue, no turret lead in the win chance, and whether each inhibitor is open: its turret down and it standing. The page shows none of them by lane since 2027-01-02, for League's minimap has them: an open inhibitor is named beside a lead ("Who is alive, on the Rift"), and its opening is called out once a game, spoken only ("Enemy bot inhibitor is open")[^structures] |
| The two bases of the Howling Abyss | exact | what stands of each side's base in ARAM and its Mayhem, and what the other team can hit next (`howling_abyss_bases`), from the feed's turret and inhibitor names: the outer turret (place 3), the inhibitor's (place 2), the inhibitor, and while that is down the two nexus turrets (places 4 and 5) and then the nexus. A building that fell says the turrets before it are down; the inhibitor, which comes back, is down only by its own fall. In the owner's 38 recorded games of ARAM: Mayhem each of the 251 buildings that fell was the one named just before, and no turret fell twice. The list is empty once the feed may have missed a fall: after a reconnect, which starts the feed over (the last minute of one of those games), judged by the feed as the game sent it and not by the one kept through the reconnect; and on any other map. The page shows it in two boxes. An inhibitor's has that side's two nexus turrets beside the time ("Enemy inhib 3:15 ♜♜"), dark once down; with both gone it reads "Nexus open 1:21", or "Your nexus open". The count of who is alive names the enemy's next building ("Alive 5 v 2, even in 0:30, inhib turret") while your team is at least three ahead, you are alive, and the next of them is back in ten seconds or more; it then stays until you are no longer three ahead, for gone at the last ten seconds it would have shown for under two seconds 28 times of 119 in those games. So it shows 3.0 times a game, 17 seconds at the median, and under two seconds 11 times of 113. A death of yours hides it and it comes back with you, if the lead held. Either names a fact and gives no order, since Riot refuses apps that "dictate player decisions"[^howling-abyss] |
| How long a big lead lasts, in ARAM | the times exact, the seconds a building takes measured | two badges in the count's box, with words the owner chose for stating a fact and giving no order (2027-01-02). "Time for" and the building's name, green, in place of the name alone: you are alive with at least one more, the lead lasts more than five seconds, either all of them are down or you are three ahead and the next building is the inhibitor, and the third of them is back no sooner than the building takes (20 seconds for an outer or an inhibitor's turret, 5 for the inhibitor or the nexus, 15 for a nexus turret), nor, for the nexus and its turrets, the inhibitor, for they can be hit only while that is down. Each building is asked for anew, the second nexus turret too. "Time's up", red, once for each lead that could have been named, from five seconds before it is even until six after, whoever dies or comes back then; it goes when you die or a kill makes the lead last more than eight seconds again, and it stays away while only the nexus or its last turret is left to hit. Neither shows while what stands is not known. In the owner's 76 games of ARAM: Mayhem with a timeline, "Time for" would have shown 1.9 times a game, 25 seconds in all, and a building fell or the game ended within 30 seconds 108 times of 144. "Time's up" would have shown 1.7 times a game, 15 seconds in all; in the 25 seconds after it the team lost more players than it killed 83 times of 131, where at other moments with as many alive it did 35 in 100. The rule was picked among several with all these games seen, so a little less is to be expected of new ones; and the games give no positions, so that leaving would have been better is not shown[^big-lead] |

The win chance's weights and the fights' steepness are trained again on recorded games: after each
game by `leagueasymode run` itself, or by hand with `leagueasymode fit`
([recordings](recordings.md)). The engine reads what was kept from `model-weights.json` at its
start, is given what each later training brings, and uses the built-in numbers without either. A
game is scored, and its summary drawn, with the numbers it was played with.

Every rule is checked again against the first recordings.

**What the widgets show on the Rift.** At a glance, as little as in ARAM: Mayhem (the owner,
2027-01-02: "Do 1-5 remove noise add signal"): a dragon from a minute before it spawns until it is
taken; any other monster from a minute before until a minute after its spawn; who is alive while
your team is two or more ahead; an open nexus; each running Baron or Elder buff, each inhibitor
down; each enemy with a marked spell running; and the callouts of the four kinds above.[^rift]

With the key held, beside these: when the next dragon spawns, each side's dragons and the rift's
element; the other monsters from 90 seconds before their spawn until they are taken; on the right
your team's estimated gold lead ("Gold −5.6k ±1.0k") and a row for each enemy in role order (the
role in italics when worked out, with "?" when only a guess); on the left the Tab overview, with
each player's estimated gold and each lane's lead in it beside your laner, and the You panel. With
"Enemy estimates" off in Settings each player's and each lane's gold goes; your team's lead stays.[^widgets]

"Show experimental estimates" adds the win chance ("Win ~64% · gold +2.1k, Baron"), an even fight's
("Fight now ~64% 5v4"), the camps down, the contests, the trips to base ("went back 7:42 · returns
~0:24"), the likely places and the control wards; "Detailed enemy rows" adds each enemy's record,
health, armor, magic resist and unspent gold ("1.4k ±0.3k unspent") and their likely next item
("next Infinity Edge · 2.1k left · 40% now", in the enemy color from 75%). Without it a row says
when they reach their next power level, from a minute and a half before ("6 in ~0:35").[^widgets]

**Off the Rift** the top holds the count of who is alive, with the enemy's next building
beside a big lead and when its time is up, and the inhibitors down, with the nexus turrets that stand; and the
right an enemy's number, name, marked spells and, while the key is held, their respawn, in the game's
own order and without a role.

# Patch data

The patch's item catalog comes from the League client (`/lol-game-data/assets/v1/items.json`),
which the engine asks for when a game starts and keeps; until it has it, the item facts are
absent rather than guessed.[^patch-data] Against a replay, the replay serves the client's recorded
resources too, under their own paths, from the moment of the recording they were received at, so
`LEAGUEASYMODE_LEAGUE_CLIENT_BASE_URL` points the engine at the replay as its client.

The champions' base stats and the items' stats are in no resource of the League client, so they
come from Riot's Data Dragon: each patch's `championFull.json` (base stats and spells), `item.json`
and `summoner.json`, public files that need
no key and no account. When a game starts, the engine asks the client for the game's version
(`/lol-patch/v1/game-version`) and reads that patch's files from disk
(`~/Library/Application Support/LeagueasyMode/patch-data/<version>/`); only a patch not yet there
is fetched, so the overlay reaches the internet once a patch, and only for those three files,
Data Dragon's list of versions and the pictures below. A version that is not a patch number never names a file. Without
the client, Data Dragon's newest patch is used; without Data Dragon, the newest patch on disk
stands in; `LEAGUEASYMODE_DOWNLOAD_PATCH_STATS=False` keeps the engine to what is on disk. HTTPS to
Data Dragon trusts the Mac's own certificate store. The engine loads the patch's data again at
every game's start, so a patch that lands between two games is picked up without a
restart. Since 16.5.1, Data Dragon gives every champion an attack damage growth of 0, while the
game's own data still has it (Ahri's 3 a level, checked on 16.20.1): a patch without any growth
takes each champion's from the newest older patch that has it (16.4.1), found by halving the
older patches' `champion.json` (eight requests once a patch) and kept beside the patch as
`attack-damage-growth-<version>.json`. A champion newer than that patch keeps 0. The status page
says when the growth is borrowed.[^data-dragon]

A marked summoner spell shows League's own picture of it, not a letter: an F would name a key, and
Flash is on whichever key its owner likes (the owner, 2027-01-02). `summoner.json` names a picture
for each spell (`/cdn/<version>/img/spell/SummonerFlash.png`, 64 by 64 pixels, 7 kB at most on
16.24.1, 34 in all). Once the patch's stats are loaded the engine fetches those it does not have
yet, of every spell there is, so that the requests name the patch and not the spells this game's
players have, keeps them in `patch-data/<version>/spell-pictures/`, and serves them from memory at
`/spell-pictures/<id>.png`.[^spell-pictures] Only a plain file name ending in `.png` is asked for or
written, and only a PNG of up to 100 kB is kept. Those on disk show at once and each other as it
comes. One Data Dragon does not have is passed over; after three requests without any answer the
rest wait for the next game. A spell the game renamed has the picture of the spell it was, and the Flash an augment
renames has Flash's. While a picture is not there (a patch's first seconds, no connection, an
augment's own spell) the letters stand in its place, "F 4:12", and the page asks again after
three seconds, then twice as long each time, up to a minute, and as at first
once a new game begins.[^spell-pictures-page] An ultimate stays "R".

# Players' records

When a game starts, the engine reads the League client's gameflow session for each player's PUUID
and champion, and asks the client for each player's ranked stats
(`/lol-ranked/v1/ranked-stats/<puuid>`) and last 20 games
(`/lol-match-history/v1/products/lol/<puuid>/matches`), then the timelines
(`/lol-match-history/v1/game-timelines/<gameId>`) of each player's newest five games and, for a
likely jungler, of up to five of their recent jungle games, the same games for the most part. That
is about 70 requests a game from a client that answers. The client asks Riot with its own session,
so no developer key is involved; at the usual pause of a quarter of a second, those 70 would fit even
a developer key's limits (20 a second, 100 in two minutes). Each player is asked about once a game,
one request at a time; one met again in a later game is asked about again, since their rank, record
and streak have moved since. While a game is recorded too, that costs the client no request: the
recorder asks about every player of every game, and the two share the answers for three minutes. A
player the client does not answer for goes without; when it answers for nobody, each is asked about
once more after 20 seconds, and then not again in that game. So a client that refuses every question
is asked 40 about the players, and one that answers the second time about 90; the recorder adds 20,
since an answer that did not come is not shared. The answers are matched to the scoreboard by
team and champion, through the champion summary's aliases. The last game's players are forgotten as
soon as a new game starts, and lookups still running for them are stopped, so that the new game's
start at once. While the client is not found or lists no game yet, it is asked again which game it
is in every 20 seconds, for as long as the game answers, and so it is for the patch's items while
it has not given them, so that one that comes late gives both; the records a game has already stay
on screen meanwhile, as after a reconnect. The shapes read are the client's as other tools describe
them, and the recorded games hold real answers in them, for the other players
too.[^player-intel]

# The local server

It listens on 127.0.0.1 only, on a free port, and refuses any request whose `Host` is not
`127.0.0.1` or `localhost`, so that a web page elsewhere cannot reach it by pointing a domain at
127.0.0.1. It serves the page (`/`), its script and style, the state as JSON (`/state`) and as
server-sent events (`/events`): the current state at once, then each new one, and after every two
seconds without one a sign of life, an event of its own named `alive`
(`KEEPALIVE_INTERVAL_SECONDS`). It is an event and not a comment because a page hears events only,
and it comes that often because the page takes five seconds without a word for a stopped engine:
with a comment, or a longer wait, every game whose clock stands still would dim ("The widgets",
below). It takes marks at `POST /marks`, `{"enemy_slot": 1-5, "spell":
"flash" | "summoner" | "ultimate"}`, only with the header `X-LeagueasyMode-Request: mark`, which a
web page elsewhere cannot send without a preflight the server never answers. When the server shuts
down, open streams end at once, so quitting does not wait on a page that is still
listening.[^overlay-server] It also serves the last game's summary (`/summary`, 404 until a game
is recorded) and the accuracy history (`/history`, `{"games": [...]}`), for the post-game window (a damaged file of either is as none), and the trends over every recorded
game (`/trends`).

# After a game

Once `leagueasymode run` has recorded a game and its timeline has come, the game is scored, its
scores are added to the accuracy history, and its summary is written to `last-game.json` in the
application's directory (`LEAGUEASYMODE_LAST_GAME_SUMMARY` moves it), all off the engine's loop.
The summary is the game reconstructed: the result, your champion and the game's length; your
team's win chance at the start of each minute; the gold lead each minute as the overlay estimated
it and as the timeline has it; the feed's kills, monsters, turrets and inhibitors in words from
your side ("Zed killed Ahri", "your team took their top outer turret"); the three minutes that
moved the win chance most, with what happened in each; off the Rift, each of your deaths; and every
estimator's score. Its contract is `overlay/web/game_summary.schema.json`, kept current by a test.[^game-summary]

# Settings

`/settings.html` (`overlay/web/src/settings.ts`), opened by the macOS app's "Settings…", has a
switch for each part of the overlay: the You panel, the enemy estimates (gold, next item, clues) and
callouts; one to speak each new callout, in macOS's voice; and one to show the experimental
estimates, under which, once it is on, each of them has its own (the win chance, the fight chance,
the objective contests, the minimap layer): hidden, each keeps what it was set to. Everything shows
by default but what a row above says is off unless turned on, and nothing is spoken until that
switch is turned on. A change is sent
with `PUT /preferences`, only with the header `X-LeagueasyMode-Request: preferences`, which a page
elsewhere cannot send; the engine sends it with its next state, so the overlay changes at once,
and keeps it in `preferences.json` in the application's directory (`LEAGUEASYMODE_PREFERENCES`
moves it). A file that cannot be read leaves everything showing; a name this build does not know, as
after going back to an older one, or a value it refuses costs that preference alone, with a line in
the log.[^preferences] What was left out so stays in the file when a change is saved, so that a newer
build finds it again; the same holds for the layout, the friends list and Claude's take below.[^choices-file]

Where the player moved the widgets (the macOS app's "Edit layout") travels the same way: each
movable widget's offset from its usual place, as shares of the overlay's width and height, sent
with `PUT /layout` only with the header `X-LeagueasyMode-Request: layout`, sent back with every
state, and kept in `layout.json` (`LEAGUEASYMODE_LAYOUT` moves it). A file that cannot be read
puts every widget in its usual place, and one widget or value this build does not take costs that
one alone. The server pulls back an offset past
every place a drag can reach, which only the sliders can send (`WIDGET_OFFSET_LIMITS`), and answers
with the layout it kept, which the sliders then show.

The owner's friends list (phase 11.5) is kept apart from both: their Riot IDs, written on the
settings page one a line and saved with `PUT /friends` (header `X-LeagueasyMode-Request:
friends`), are kept in `friends.json` (`LEAGUEASYMODE_FRIENDS` moves it), at most 50, each checked
as name#tag. One in the file that is refused, or a field this build does not know, costs no other
friend.[^choices-file] They never travel with the state: each player card carries only `is_friend`, matched
against the scoreboard's Riot ID in any case, and an enemy who is a friend has a ★ on the enemy
strip. After the game the case's players are marked the same way, from the Riot IDs in the game's
details, and the post-game window's chips show the ★.

Moments about friends (phase 11.6, `roast/moments.py`) read each answer of the game with the cards'
`is_friend` and roles: a friend's second and third deaths to their lane opponent with no help, a
death shortly before the enemy takes a dragon, the Elder or Baron, first blood given up, a creep
score deficit at 10:00 or 14:00 ("at least", since the scoreboard can lag on an enemy out of
sight), and the lane opponent's kills on a friend who has none. A lane opponent is used only when
both roles are given or likely. Each moment is made once per game, is in the state's callouts as
kind `moment` for `roast.moments.shown_seconds` in `tuning.json` when noticed within 30 seconds of
happening, and is never on screen or spoken: the owner asks for it with ⌃⌥C. Its switch on the
settings page says whether ⌃⌥C copies it. `/closing-line` gives the
newest during a game, for ⌃⌥C. The lines, in `roast/moments.toml`, are the ones the owner approved, held to a fingerprint.

Team calls (phase 11.9, `roast/team_calls.py`) are for the whole team, friends or not, to paste in
team chat: an epic monster spawning in 60 to 90 seconds, two or more enemies dead for 20 seconds or
more while three of us are up, a fight lost (three of us dead at once and fewer of them), a
teammate's third death in four minutes, and being about 2k gold down while the win chance is still
35% or more. A call blames no one and names no player (its id carries a scoreboard place, never a
name); the gold lead is an estimate and is said as "about". At most one call a minute, shown as kind
`team_call` for `roast.team_calls.shown_seconds`, never on screen or spoken (the owner, 2026-10-29:
"I don't need team calls on my screen"); ⌃⌥C copies the newest call or moment, and the call's
switch says whether it does. No call is made while a fight is on (a death in the last
`fight_quiet_seconds`, 8 as for the callouts), so a fight brings one call when it ends; while the
numbers window callout shows, the "enemies down" call stays off the overlay (⌃⌥C still copies it).
Off the Rift only "enemies down" is called: ARAM and the other maps have no recall and no epic
monsters, so "reset and buy" and "next up is…" do not hold (the owner, 2026-10-29: "i am getting
stuff like reset for obj even in aram"). The thresholds are in `tuning.json` under `roast.team_calls`, and the lines,
in `roast/team_calls.toml`, are the ones the owner approved, held to a fingerprint.

Claude's take (phase 11.8, `roast/claude_take.py`) rewords the lines ⌃⌥C copies (the post-game
closing line, each moment and each team call) with the `claude` command on the Mac, in print mode,
with the owner's own login and the style set on the settings page (`claude-take.json`,
`LEAGUEASYMODE_CLAUDE_TAKE`; the command is looked for on PATH and where it is usually installed,
or named by `LEAGUEASYMODE_CLAUDE_COMMAND`). It is off until turned on, and while its file holds a
value this build refuses; a field it does not know costs that field alone. Every number and champion's
name in the line becomes a slot before it is sent, so only the wording and the style leave the Mac;
the answer must keep each slot once, add no digit and no capitalised name mid-sentence, be one line
within the chat limit, and pass the safety floor and the moderation list (LDNOOBW's English list,
kept as SHA-256 hashes in `roast/moderation_terms.sha256`); otherwise, or with no answer in 30
seconds, the approved line stands. Takes are written in the background, at most three at a time
(`MOST_CLAUDES_AT_ONCE`), the other lines waiting their turn, and kept for the run: the
post-game window shows Claude's take under the closing line, marked as not approved, and `/case`
says while one is being written; ⌃⌥C copies Claude's take once it is ready. Asking `/case` or
`/closing-line` starts a take, so both refuse a request that a browser says comes from another
site's page (its `Origin`, or `Sec-Fetch-Site`). Two parts of the plan
are not built yet: the per-friend running jokes, and naming a model, which is left to the `claude`
command's default unless the owner types one in.

A quick case (phase 11.7, `roast/end_of_game.py`) comes before the timeline: as soon as the
recorder has the client's end-of-game stats (`/lol-end-of-game/v1/eog-stats-block`), it hands them
on, and the engine keeps a case built from them beside the summary, marked quick: the same players
and scoreboard exhibits as the details give (kills, deaths, assists, vision score, damage, the
shares and the game's length) and the time each spent dead, which the details do not hold, each
citing its path in the stats, and no lane verdict.
The post-game window says it is quick and asks again every 15 seconds; the full case replaces it
when the details and the timeline come, and when they never do, the quick case of that game stays.
The full case takes from the same recording's end-of-game stats the scoreboard exhibits the details
do not hold: the time each spent dead, the enemy-missing and all-in pings and, on Summoner's Rift
alone (`mapId` 11), the control wards placed. The details come first and the stats give only what
is missing; they are used only when their `gameId` is the details', and a participant is the
stats' player of the same team and champion: one found twice or not at all gets nothing from them,
and neither do two participants of one team and champion.
Each such exhibit cites its path in the stats (`teams[i].players[j].stats.<field>`). A game fetched
later has no end-of-game stats and none of these exhibits (`roast/client_game.py`).
A teammate is named in at most three lines of a team's case and the templates are tried in their
order, so a line these exhibits add can take the place of a later one about the same teammate,
which then goes to the next teammate it fits, or is gone when none does (`roast/compose.py`).
In the 44 recorded matches that hold the stats, the quick case's kills, deaths, assists, vision score
and damage are those of the game's details for all 440 players. A field the stats lack gives no
exhibit, and a game whose champions cannot be named gives no quick case.

The engine's own settings come from the repository's `.env` in a clone. An installed app, which
has no clone, reads `settings.env` in the application's directory instead; where both exist, the
repository's wins, and a real environment variable wins over either. Each value is checked when it
is read. `leagueasymode run`, which the app starts with nobody there to read an error, goes on with
the default in the place of a value it refuses, and warns; every other command stops with one line.
A setting that says where games go is the exception: refused, no game is sent. A name with the
prefix that is no setting's, in a file or in the environment, and a setting's name without the
prefix in a file, count as misspelled: each is named the same way, and no game is sent when the
name may be meant for a setting that says where games go. Two settings nothing read,
`LEAGUEASYMODE_ENVIRONMENT` and `LEAGUEASYMODE_MODEL_API_KEY`, are gone, and passed over in an
older file.

## Tuning

Every threshold the overlay was given by hand, not by a game's rules or a fit, can be changed in
one file: `tuning.json` in the application's directory (`LEAGUEASYMODE_TUNING` moves it). It has
sixteen parts, each the rules of the code it tunes, with the hand-set value as the default:

- `callouts`: how long a callout shows, and when each comes (a level within 0:20, an item at 75%
  likely, a missing enemy unseen 0:20 who could reach your lane within 0:20, at most one every
  0:30, an objective a minute away, scouting before 1:30, a jungler's habit at 70% of at least two
  games, the side they are often on at 3:00 from 2:30);
- `intel`: what makes a usual position (60% of five games), a main (three games) and a one-trick
  (70% of eight);
- `lookups`: how many of each player's newest games have their timelines read for 10:00 (five),
  and whom the jungle's timelines are read for (half of the newest five games, and at least two,
  in the jungle);
- `jungle_path`: the camps' spawn, respawn and clear times, and how a path is weighed;
- `positions`: how much of the time a champion moves, when a jungler's 4:00 habit weighs, and
  how long a sighting keeps an enemy's likely place off the minimap (3 seconds);
- `experience`, `swiftplay_experience`, `gold`, `swiftplay_gold`, `backs`: the estimators' priors
  and the season's numbers, several marked unconfirmed until a recording checks them (each role's
  experience rate by level, passive and minion gold, bounties, turret gold, what counts as a trip
  to base);
- `dragon`: when dragons and the Elder spawn, and how many make a soul;
- `contests`: the monsters' health and resistances, Smite's damage, and when a monster is weighed;
- `build_path`: how much each signal weighs in the next item;
- `you`: when gold counts as held, when your creep pace counts, and until when the lane opponent's 10:00 numbers show;
- `roast`: when a moment or a team call is made, and how long each is shown;
- `polling`: how many polls in a row go unanswered before the game counts as over (six).

The win chance's and the fights' weights are not here: they are trained on recorded games, into
`model-weights.json`.

The file names only what it changes; anything it leaves out keeps its default, so
`{"intel": {"one_trick_min_share": 0.8}}` is a whole file. `uv run leagueasymode tuning` prints
every value the engine would use, and `uv run leagueasymode tuning --write` writes them all to the
file, to edit, when there is none yet; it never writes over one. The engine reads the file when
it starts: after an edit, quit the app and open it again. A file that cannot be read (a name
misspelled, a value of the wrong kind, not JSON) changes nothing, and the status page's "Tuning"
says where it went wrong; otherwise it names each value the file changed. A file an earlier version
wrote whole keeps its edits: the names that are gone since, and the defaults repaired since that
nobody edited there, are passed over, and "Tuning" names them (19 names and 13 defaults, when gold
and experience came to be estimated in another way on 2026-12-22). The scoring after a
game uses the same values as the engine, so the accuracy history says how a change did.[^tuning]

# Status, and the report after a test

`/status.html` (`overlay/web/src/status.ts`), opened by the macOS app's "Status…", shows what the
engine sees, part by part, each with its state written out (OK, Waiting, Problem, Off) and a
sentence saying why:[^engine-status]

- **The game:** answering (its mode, map, clock and player count), loading, nothing listening, or
  a problem: an HTTP error, an answer that is not JSON, or a certificate Riot's root does not
  verify, with the reason the check gave. An answer whose fields cannot be read is a problem too,
  and each field is listed by its place in the answer (`allPlayers.3.scores.kills: int_parsing`),
  never by its value.
- **The League client, patch stats, player lookups:** found or not when the game started, the
  game's version and the number of items, the patch loaded, how many players were looked up.
- **Recording, match timeline, after the game:** the file being written, the timeline saved or
  not come in time, the game scored.
- **Missed games:** how far the fetching of the games played without the app is (`recordings.md`,
  "Games played without the app").
- **League's settings and the models:** `game.cfg` read or not, built-in or refit weights.
- **Sending games:** what was sent to the games' repository, or why not (`recordings.md`).
- **Errors:** how many errors the engine met, and the last one's kind and place in the code. An
  error in using one answer of the game costs that answer; one in recording, or in loading the
  game's data, starts that job again after 5 seconds, then twice as long each time, up to 5
  minutes; none stops the engine any more, a full or read-only disk included. Each kind
  is written once as a crash report, whole or not at all, beside the recordings, and sent with the
  games: its kind, the
  job, and the lines of code it passed through without their folders, never its message, which can
  hold a player's name.[^crash-reports]
- **Problem reports:** `POST /report`, with the app's header and its JSON (a note and the app's
  menu lines), makes a report beside the recordings and starts a round of sending; a page cannot
  ask for one, as it cannot send the header.[^problem-report]

It also lists each kind of event in the game's feed, marking those no estimator reads, which is
how an event new this patch shows. "Copy report" copies all of it as text, to paste into a message
after a test. Neither the page nor the report names a player, and a path starts at `~`. The page
asks `/status` every two seconds while it is open; its contract is
`overlay/web/engine_status.schema.json`, kept current by a test.

# The post-game window

`/summary.html`, a page of its own (`overlay/web/src/summary.ts`), opened by the macOS app's
"Last game…" in a normal window. It reads `/summary` once and shows only what League's own end
screen does not, in the roast's voice, with no courtroom words and nothing about how the overlay's
estimates scored (the owner, 2026-11-03: "just fun stuff i can analyze the end game screen doesnt
already give ... no nerd stuff. more roast and higher level roasts"): the result ("Victory", your
champion and the game's length); the roast (verdict stamps such as "EVERY LANE LOST", "JG DIFF",
"MY BAD"; the lane board at 14:00; the lines; the closing line with a Copy button; the receipts),
on spice 3 with a "ban speedrun" toggle for 4; your win chance each minute as a line, the three biggest swings marked on it;
the gold lead each minute, the timeline's when Riot sent it, else the overlay's read; the three
swings with what happened in each; and the key moments, a dot for whose good each was. The
accuracy history is still kept (`/history`), shown nowhere. Each chart has a crosshair whose
readout lists every line at the minute under the pointer, the same with the arrow keys once
focused, and a table of its values beneath. Light or dark with the system; in the light every text
on it and on the trends page has a contrast of at least 4.5:1, measured by a test. Before any game it says
so.

**Your deaths, off the Rift.** In ARAM, its Mayhem and the other modes of two teams the window opens
with "Dead for 7:24 of 20:18"; the owner chose it from a mock-up of one of their own games
(2027-01-01). Under it: how many deaths, and how many came while you were outnumbered; the game
from start to end with the time you were down, those deaths standing out with who was alive
("3 v 4"), and a mark where your team lost a turret or an inhibitor; and a row for each of those
deaths: since when your side had been the smaller one, "you walked back into it" when it was so at
your return, and what fell while you were down. Then the same count in this game and up to 11 of
its mode before it, and what is usual for you in a win and in a loss, from three games on. The
list of kills and turrets is folded away there. On the Rift, where "3 v 4" says little of a death
in a side lane, the window is as it was, and so it is for a summary an older build wrote.[^deaths-page]

The deaths are read from the game's own answers: down from the kill in the feed until the respawn
timer is out. The timer decides and not `isDead`, since Karthus, Sion and Kog'Maw act on after they
die and League calls them alive meanwhile (one of the three played in 15 of the 48 recorded games).
Held against the match timelines of 36 recorded games of ARAM: Mayhem, 382 of 390 deaths get the
same verdict, outnumbered or not. A game whose scoreboard counts another number of your deaths than
were followed, as when the app was started late, tells none (1 of 38).[^deaths]

**Your team's big leads, in ARAM and its Mayhem.** Under the deaths, by the same moments as the
overlay's box, so that the two can be held against each other: each time the box had a building to
name, or would have had while you were dead (three or more ahead with ten seconds or more until one
of them was back, or "Time for" it); who was alive, and the buildings taken until fifteen seconds
past the time. Under a lead comes a row for staying too long after it: the box said "Time's up" to
you because they were coming back (not because your own team died), you died within twenty seconds,
your team lost more players in those than it killed, and no building of theirs fell in the first
fifteen; with who died, how fast, and what your team lost until you were back. "Stayed" is read from
that, since the game gives no positions. Then how often it happened in the games the deaths are
compared with. The owner asked for the card on 2027-01-02, to see whether "Time's up" helps. Over
the 76 games with a timeline there were 3.6 such leads a game, 162 of 275 took a building, and the
player stayed too long 32 times, in 27 games.[^big-leads] [^leads-page]

The games before come from `/trends`, which reads the newest recordings first, about a second a game
and never during one. Until no recording is left that began after the oldest game it would show
(`newest_unread_recording_name`), the window shows this game alone and asks again each second. A
build that counts a number the kept lines lack reads those games' recordings once more.

`/trends.html` (`overlay/web/src/trends.ts`), linked from that window, holds the numbers over every
recorded game: the record, and the last games against all of them. Its numbers come from the
end-of-game stats in the recordings, read once each and never during a game; what is left out is
counted on the page ([recordings](recordings.md)).[^game-trends]

The case file's closing line has a Copy button. After a game the overlay itself offers the roast:
once the page has seen the game end, it asks `/roast-suggestions?spice=N` every 5 seconds for a
minute, then every 30, until a case kept after that end comes, then shows a card of up to three players to roast
(`overlay/web/src/roast_card.ts`, `roast/suggestions.py`): each player's lines come from a case
about that player alone, ranked by how far their numbers are past the template's thresholds (10
deaths against 6 is 1.67), and the players by their hardest line; each leads with a line whose
template leads no player before it, so the card opens on different jokes. The defendant comes
first only to own something (`self-*`, `defendant-behind`); lines clearing a teammate are left out.
A copied line is replaced, once the copy has shown, by that player's next line; the others stay
(the owner, 2026-10-29: "make it roast different players ... the hardest hitting and only if its
notable ... if i copy a jax one generate a new jax one"). The card, like the post-game window, opens on spice 3 with a "ban speedrun" toggle for 4 (the owner, 2026-11-03: "have it be on default (3) and a toggle for ban speedrun"), and a
close button; a click on a line hands it to the app (`leagueasymodeCopy`), which copies it and
shows its toast; nothing is sent to chat. The card's buttons are click regions like the spell
buttons, so the overlay still lets every other click through. It goes when closed or when the next
game starts, and a quick case's lines are asked for again every 15 seconds until the full case
replaces them. "NO LANE VERDICT" is left out of chat lines, being no ruling (the owner, 2026-10-29:
the post-game window's options were "overwhelming"; "can it be done through the overlay").

# The widgets

TypeScript in `overlay/web/src/`, under `strict` and every stricter check TypeScript has,
compiled by `npm run build` (in `overlay/web/`) into `src/leagueasymode/overlay_web/`, so running
the overlay never needs Node; the compiled files are committed and CI checks they are current.
Between two states the countdown moves on from the time the last one arrived, so it ticks smoothly:
only while the game's clock runs, by no more than the last two states were apart and by at most two
seconds, so it does not run ahead during a pause.[^widgets]

**A stopped engine.** Five seconds without a state or a sign of life during a game, and the page
dims every widget and takes its colors away (`data-engine="away"` on the body, `overlay.css`), for
their timers stand still then and must not pass for running ones. The next word from the engine
brings them back. A state the page cannot read, from an engine of another build, is left out, with
the reason once in the console.[^widgets]

**Pills left out of the objective strip.** A strip wider than the window would lose its first and
last pills, so whole pills are left out until it fits, the least urgent first: inhibitors, then
buffs, a monster's contest, a monster up or close, an open nexus, and who is alive last
(`PILL_DROP_RANKS`). The dragon always stays.[^widgets]

**Inside the window.** A widget's place is kept as shares of the window and its size is in points,
so what it holds now, or a smaller window, can put part of it outside. It is then shown just
inside, and its kept place stays as it is. On the Rift the enemy strip also stays above League's
minimap, whether the layer over it has something to draw or not; off the Rift, or with "Minimap
layer" off in Settings, it may reach down to the window's bottom edge. Held, its details make it taller, so it moves up to make room for them, as
far as the end of League's kill feed, and back down at a glance. Its lists of camps and wards,
which show with the experimental estimates, wrap at a third of the window's width, so that in a
small window it stays clear of the callouts in the middle.[^layout]

**Lines left out of the enemy strip.** Only when it is still taller than that room are lines left
out, one line of one row at a time until it fits: where an enemy was last seen first, then the
jungle path, the next item, rank and record, the trip to base, the likely place, the stats and
unspent gold, and a power level soon (`ENEMY_LINE_DROP_ORDER`). Of each kind a dead enemy's line
goes first and the jungler's last. The strip's header lines go after those, the fight and win
chances last. Each enemy's own line, their marked spells and the buttons to mark them always stay.
With "Detailed enemy rows" on, a window 692 points high has room for every enemy's stats and unspent
gold and a few lines more.[^widgets] While the strip is dragged it has the lines that fit in its
usual place, so it is dropped at a height with a place clear of League's HUD.[^layout]

# Working without a game

```bash
uv run leagueasymode replay <recording> --speed 10          # a stand-in game API and client on 127.0.0.1:2998
LEAGUEASYMODE_GAME_API_BASE_URL=http://127.0.0.1:2998 \
LEAGUEASYMODE_LEAGUE_CLIENT_BASE_URL=http://127.0.0.1:2998 \
LEAGUEASYMODE_RECORD_WHILE_RUNNING=False uv run leagueasymode run
```

Without the last setting the replay is recorded as a game of its own, to the app's folder: scored,
shown as the last game and, with a token, sent.

Then open the printed address in a browser.[^replay] `uv run pytest -m browser` renders the page in
Chromium against a replay (Chromium from `uv run playwright install chromium`, or
`PLAYWRIGHT_CHROMIUM_EXECUTABLE`); `OVERLAY_SCREENSHOT_DIRECTORY` keeps a screenshot.

[^cli]: `src/leagueasymode/cli.py`
[^engine]: `src/leagueasymode/engine.py`
[^game-state]: `src/leagueasymode/game_state.py`
[^overlay-state]: `src/leagueasymode/overlay_state.py`
[^objectives]: `src/leagueasymode/inference/objectives.py`
[^overlay-server]: `src/leagueasymode/overlay_server.py`
[^off-rift]: `overlay/web/src/off_rift.ts`
[^big-lead]: `overlay/web/src/big_lead.ts`
[^widgets]: `overlay/web/src/overlay.ts`
[^layout]: `overlay/web/src/layout.ts`
[^replay]: `src/leagueasymode/replay.py`
[^patch-data]: `src/leagueasymode/patch_data.py`
[^data-dragon]: `src/leagueasymode/data_dragon.py`
[^spell-pictures]: `src/leagueasymode/spell_pictures.py`
[^spell-pictures-page]: `overlay/web/src/spell_pictures.ts`
[^combat-stats]: `src/leagueasymode/inference/combat_stats.py`
[^player-intel]: `src/leagueasymode/player_intel.py`
[^intel]: `src/leagueasymode/inference/intel.py`
[^cooldowns]: `src/leagueasymode/inference/cooldowns.py`
[^snowballs]: `src/leagueasymode/inference/snowballs.py`
[^gold]: `src/leagueasymode/inference/gold.py`
[^experience]: `src/leagueasymode/inference/experience.py`
[^backs]: `src/leagueasymode/inference/backs.py`
[^build-path]: `src/leagueasymode/inference/build_path.py`
[^rift-map]: `src/leagueasymode/inference/rift_map.py`
[^clues]: `src/leagueasymode/inference/clues.py`
[^positions]: `src/leagueasymode/inference/positions.py`
[^jungle-path]: `src/leagueasymode/inference/jungle_path.py`
[^wards]: `src/leagueasymode/inference/wards.py`
[^league-settings]: `src/leagueasymode/league_settings.py`
[^win-chance]: `src/leagueasymode/inference/win_chance.py`
[^fights]: `src/leagueasymode/inference/fights.py`
[^contests]: `src/leagueasymode/inference/contests.py`
[^you]: `src/leagueasymode/inference/you.py`
[^their-damage]: `src/leagueasymode/inference/their_damage.py`
[^open-nexus]: `src/leagueasymode/inference/open_nexus.py`
[^rift]: `overlay/web/src/rift.ts`
[^sightings]: `src/leagueasymode/inference/sightings.py`
[^crash-reports]: `src/leagueasymode/crash_reports.py`
[^problem-report]: `src/leagueasymode/problem_report.py`
[^game-summary]: `src/leagueasymode/game_summary.py`
[^preferences]: `src/leagueasymode/preferences.py`
[^choices-file]: `src/leagueasymode/choices_file.py`
[^engine-status]: `src/leagueasymode/engine_status.py`
[^tuning]: `src/leagueasymode/tuning.py`
[^deaths]: `src/leagueasymode/inference/deaths.py`
[^deaths-page]: `overlay/web/src/deaths_section.ts`
[^big-leads]: `src/leagueasymode/inference/big_leads.py`
[^leads-page]: `overlay/web/src/leads_section.ts`
[^jungle-starts]: `src/leagueasymode/jungle_starts.py`
[^structures]: `src/leagueasymode/inference/structures.py`
[^howling-abyss]: `src/leagueasymode/inference/howling_abyss.py`, and `off_rift.ts` in the page
[^player-forms]: `src/leagueasymode/player_forms.py`
[^kept-feed]: `src/leagueasymode/kept_feed.py`
[^game-trends]: `src/leagueasymode/game_trends.py`
