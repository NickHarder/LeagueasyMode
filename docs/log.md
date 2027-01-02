# History

What changed in this project and why, newest first. A commit shows the difference; an entry here
gives the reason. The `handoff` skill adds to it at every checkpoint, and the `write-okf-concept`
skill has the format.

## 2027-01-02

- Ranked is as quiet as ARAM: Mayhem, and five ideas for it are built. The owner had asked for "any
  other useful info that isn't just noise", "not just for mayhems but also for ranked"; each idea was
  tried on recorded games it was not made from, drawn on real moments, and answered with "Do 1-5
  remove noise add signal".
  1. The right kind of damage, on both maps. "92% of their damage is magic" now comes from what each
     champion deals in finished games, not from its attack damage and ability power. In 36 recorded
     games of ARAM: Mayhem it is 4.5 points off on average and names the larger kind in 30; the old
     line was 30 off and named it in 15. Near even it says "half physical, half magic". The card of
     what to build against it is gone: it stood on the old number.
  2. At a glance on the Rift: a monster around its spawn, a buff's and an inhibitor's time, and a row
     for an enemy whose spell you marked. Gone: camp times (no better than chance), contest chances
     (their time to kill a first dragon was 0:12, and the fastest recorded took 20 seconds), turret
     counts, names and levels, which League's own screen has, and every message that names an action.
     With Tab: one gold number where two disagreed (the estimate named the team ahead in 94% of the
     minutes, item gold in 73%), each player's and each lane's from the same estimate, and no "went
     back", win rates or tags but off-role.
  3. "Dragon up, Zyra back 0:23" while their jungler is dead and more of your team is alive. The
     player's team took that dragon 58 times in 100 and theirs 5; with another of them dead, 36 and 16.
  4. "Alive 5 v 3, even in 0:35" on the Rift from 14:00, with an open inhibitor or nexus named in it,
     and "Enemy nexus open 2:41". When a kill puts a team two or more ahead with an inhibitor open,
     it falls within 45 seconds about 40 times in 100, and 21 at even numbers.
  5. "Viego usually starts bot (4 of 5): often top side 3:00 to 3:45", at 2:30, in the place of the
     callout for 4:00. It was right 26 times of 32, the old one 11 of 33. Few games.
- A correction: the entry of 2026-12-27 and `HANDOFF.md` say that "Fight now" beats a coin, by a
  little. That was measured for the players who turned out to be in the fight, known only after it.
  What the overlay showed was the chance with everyone alive, and that scores 0.293 on 656 fights of
  ARAM: Mayhem and 0.257 on the Rift, where a coin scores 0.250. So it is among the experimental
  estimates since, with the contests, the camps' times and "went back".
- Four readers looked for faults in that, and four more tried to refute what they found. Fixed since:
  42 champions with too few games on the Rift counted there with their ARAM: Mayhem damage, three
  times too much, so that one Ryze could turn "half physical, half magic" into "63% of their damage is
  magic"; the Alive box came up for under a second at your return from the dead, or before 14:00 with
  nothing open; the test that the unproven estimates stay hidden passed with three of them on screen,
  because it waited until the replay was over; a tuning file whose retired "suggestions" part was left
  empty lost every other edit in it. Then the checks on the pull request, in a wider font than the
  one here, showed the list of camps making the enemy rows so wide in a 1024-point window that the
  callouts ran under them: it wraps now, and the test draws both fonts. And the documents, the help page and the settings page
  said some of it wrong: what shows without the key, which callouts still reach anyone, which of the
  estimates have a switch, and that DR-03 scores the chance the overlay showed, which it does not.
- The count off the Rift says how long a lead lasts, and the post-game window says what the big
  leads took. The owner had asked for more than the next building's name: "it should ideally show
  when to push for that tower etc like if we ace and have time or if we should heal up and reset
  etc". Measured first, on their 76 games of ARAM: Mayhem with a timeline, then drawn on real moments
  in two wordings, one that gives orders and one that states facts, because Riot refuses apps that
  "dictate player decisions". They chose: "Build the fact wording with the card, then merge when
  green". So: "even in 0:30", when your team is no longer ahead, in place of "next back 0:18", the
  first of them; "Time for" before the building's name when enough of them stay down for as long as
  that building takes; "Time's up" from five seconds before it is even until six after. In those
  games a building fell or the game ended within 30 seconds of "Time for" 108 times of 144, and in
  the 25 seconds after "Time's up" the team lost more players than it killed 83 times of 131 (35 in
  100 at other moments with as many alive). Both numbers were seen while the rule was chosen, and no
  game gives positions, so it is not shown that leaving would have been better. Looked at and left
  out: a wave timer, "wait for two", "you can end", your own low health, a box for being behind.
- The card under the deaths lists each big lead with what it took, and each time you stayed too long
  after one, by the same moments as "Time's up". It is there to show whether that helps, so it also
  counts the up to 11 games before. In the 76 games you stayed too long 32 times, in 27 of them. The
  kept numbers of each game gain that count, so the first start of this build reads every saved game
  once more.
- Four readers looked for faults in both, and four more tried to refute what they found. Fixed
  since: a lead that the last game ended in made the next one open with "Alive 5 v 5 Time's up", for
  six seconds or for minutes; "Time's up" went on for up to 19 seconds when someone died or came
  back under it; "Time for nexus turrets" went on for the second turret, and came seconds before the
  inhibitor was back, which closes them; the card left out the leads that only "Time for" named, 35
  of 275, and ended a lead at your death where the box kept it; and right after the update it
  counted the games before without the oldest. Two more readers went over the repairs and found that
  the lead which won a game could be told as "nothing fell", because League's clock runs on for up
  to eight seconds over the victory screen: the card now ends the game where the feed does. Left as
  it is: the card can tell a lead that the box had no time to show. That is one shorter than two
  answers of the game (no recorded game has one that was called staying too long, and asking for
  more would lose a true one), or two against none with the first of them back within three seconds,
  seen once in 38 games.

- Two additions to the boxes off the Rift, in ARAM and its Mayhem. The owner was shown both as
  drawings from their own games, with what the entry below says for each, and answered "Build both,
  then merge when green". An inhibitor's box has that side's two nexus turrets beside the time, dark
  once down, and reads "Nexus open" when neither stands. "Alive 5 v 2, next back 0:24" names the
  building that can be hit, "inhib turret", from three ahead with ten seconds to go. One rule came
  from the recorded games and not from the drawing: once named, it stays until the lead is under
  three, because a name that left with the last ten seconds would have shown for under two seconds
  28 times of 119. In the 38 recorded games each of the 251 buildings that fell was the one named
  just before. After a reconnect the game forgets what fell, so neither is shown then.
  Three readers then looked for faults, and three more tried to refute what they found. Fixed since:
  an empty answer right after a reconnect was taken for a whole feed, so a nexus turret that fell in
  the silence still stood; the name was missed at exactly ten seconds; and after a death of yours it
  did not come back though the lead had held.
- A marked summoner spell shows League's own picture and the time left, where it showed a letter.
  The owner asked: "Instead of F shouldn't it show a symbol since flash isn't always f". The
  pictures come from Riot's Data Dragon with the rest of the patch, once a patch, and the letters
  stand until they are there. The buttons of "Click to mark spells" show them too. An ultimate stays
  an R: each champion's picture is their own, and no one would know 170 of them at a glance.
  Two readers then looked for faults. Fixed since: the pictures on disk waited for the missing ones
  to be fetched, up to 45 seconds on a network that does not answer, and now each shows as it comes;
  three spells whose pictures Data Dragon lacks would have kept the others away the whole patch; and
  after a game without pictures the next one showed letters for its first minute.
- The owner asked what else their games say that is worth showing, "for example if I lose most games
  after 40 mins there should be something that says to push to end at 35 mins". Their 92 games of
  ARAM: Mayhem (76 with a timeline) and 5,570 other players' results were searched, about 1,640
  comparisons in all, and each finding was then recomputed by a second reader who tried to refute
  it. There is no minute after which they start to lose, so no such reminder. Nothing held for
  champions, classes, summoner spells, augments, team make-up, time of day or the game after a loss
  either, so nothing is shown on those. Two things held, drawn for the owner and not built. One:
  with three or more players more alive and ten seconds or more until the next enemy is back (2.9
  times a game), a building fell or the game ended within 30 seconds 100 of 153 times in won games
  and 22 of 70 in lost ones, and still at the same place and the same turrets standing (29 points,
  15 to 46). Two: all 151 nexus turrets and 65 of 66 nexuses fell while that side's inhibitor was
  down (the other 1.5 seconds after, which is within the timeline's rounding), and no nexus turret
  came back. Riot refuses apps that "dictate player decisions", so either would name the fact and
  give no order. Augment win rates may not be shown at all.

## 2027-01-01

- Off the Rift the overlay says less, and what it says is one count. The owner asked whether it
  "actually helps us and isn't just noise", was shown six mock-ups drawn from their own recorded
  games with what 76 games (37 recorded, 39 from the match history) say for and against each, and
  answered "1,2,4,5,6". So: an
  enemy's row shows at a glance only while a spell marked on them runs; "Alive 3 v 1, next back
  0:07" stands in place of the pill and the callout that said the same with two times; "Back in
  0:06, 2 v 5" in the last ten seconds of a death; and with Tab held, no ranks and no item gold,
  which named the side with more spent gold in 371 of 714 minutes, but each player's wins in the
  mode. The third, a warning while alive and outnumbered, was not chosen and is not built. The
  count at your return changes the rule that nothing extra shows while you are dead, for that one
  count alone. The Rift is as it was.
- The sixth mock-up is the post-game window off the Rift: it opens with how long the player was dead
  and which deaths came while they were outnumbered, against the games before, and the list of every
  kill is folded away. League's `isDead` is no measure of it: Karthus, Sion and Kog'Maw act on after
  they die and read as alive for seconds, so a death runs on the respawn timer
  (`src/leagueasymode/inference/deaths.py`). The games kept for the trends by an older build lack the
  new number, so each is read from its recording once more. The count of who is alive goes by the
  timer too, since a review found it open for a lead that was gone as soon as such a champion fell.
- "Records in this mode" is no longer a switch: off the Rift those records always show, and no
  rank or Rift record does. A choice kept in an older `preferences.json` stays there, unread.
- Eight ways the game's or the client's answers might be read wrongly were looked into against the
  48 recorded games before anything was changed. Three were no fault: a player keeps one identity
  through another champion's form and a scoreboard in another order (99,313 answers), a feed that
  starts over is put back whole, and levels above 18, which a player passes in 8 recorded games, are
  read and shown. Guard tests pin all three (`tests/test_player_forms.py`,
  `tests/test_kept_feed.py`, `tests/test_levels_above_18.py`); the guard of the widgets' level text
  needs a browser and is not written. The other five were faults, narrower than feared, and looking
  into the first of the three turned up a sixth; each is fixed test first. The owner asked for them
  to be merged once they were reviewed and the checks green; what a player reads differently is in
  the entries below and in `HANDOFF.md`, item 1, for the owner to look at in the build.
- The six fixes were then read by five reviewers, each from one angle, and each of their 19 findings
  by a second reader who tried to refute it. All 19 were confirmed. None was a wrong behaviour on a
  recorded game; one was wrong on an input no recording holds, two participants of one team and
  champion in a game's details. Four changed code, test first: scoring a recording follows the
  engine's rule on gold that cannot be priced, and the post-game chart draws no estimated lead for
  such a minute; a Riot ID that is only the placeholder tells nobody apart; two participants of one
  team and champion take nothing from the end-of-game stats; the evidence list names the two kinds
  of ping apart. The rest were statements that said too little, and comments the fixes had left
  behind: "queue" where a record is of the mode, when a card's gold is absent, and why the gold
  tracker is still fed. Two more readers then went over those changes: nothing was wrong on a
  recorded game or a likely answer. Taken in from them: a Riot ID with a tag and no game name still
  finds you, tests for a minute's start and for the carry line in a full case, and wording that
  said too much. The entries below are written with those corrections; the commit messages of the
  fixes are as they were.
- A game first recorded on its loading screen (4 of 48) was scored from that answer, which names
  nobody: minute 0 read as the blue side with nobody alive, so its post-game win chance started at
  46.5% whatever the side, and a game on the red side would have taught the training one sample with
  the wrong side. A minute now starts with its first answer that names the players. The recorder
  took the champions whose details it records from the session's two teams, which left players out
  in 10 of 45 recorded games; it reads the session's picks too, which named all ten in every one.
- What a recording teaches changed with that for one of the owner's 94 saved games, a Rift game of
  27 minutes, and for no other. So the kept lessons' version is raised (`LESSONS_VERSION` 2): the
  first start of a build with this change passes over the lines an older build kept, reads every
  saved game once more, which took about 4 minutes for 94 games, and trains on what it reads.
- Without the patch's item catalog the gold read thousands short and was still called exact: the
  scoreboard's price of an item is what combining its parts costs, 29% of what the inventories of
  the 48 recorded games were worth. No estimate of gold is shown then once any player holds an
  item: no card's gold or unspent gold and no "Gold" lead (the You panel's gold in hand is the
  game's own figure and stays); with the experimental estimates on, the win chance takes no gold
  lead and the "behind but winnable" call is not said until the catalog comes. The tracker
  is still fed every answer, so that what is earned and spent meanwhile is not lost. Scoring a
  recording follows the same rule: a minute whose items cannot be priced keeps no gold to be scored,
  drawn or taught, and an item list in which no item can be read is no catalog. The post-game page
  then draws its "Gold lead" over the minutes that could be priced, or an empty chart when none
  could and the game has no timeline; whether to hide it then is the owner's to say. A recording's
  list still prices it from its first answer, whenever the client gave it. Every recorded game had
  its catalog, so none showed it, and none of the 94 saved games teaches otherwise for it.
- "Records in this mode" counted a past game only in the very queue of this game. ARAM: Mayhem has
  seven queues (2400, 2401, 2403, 2405, 2410, and 3240 and 3270 for custom games, by the game's own
  list of queues) and its "Classic-ish" variant two (2450 and 3280). A past game now counts when its
  queue is of one mode with this game's; Classic-ish is a mode of its own. All 38 recorded Mayhems
  are of queue 2400. Two comments said a custom game's queue is 0; the client gives it a queue of
  its own, and 0 when it does not say.
- A Flash that one of Mayhem's augments renames in play is still the enemy's Flash for a mark. The
  game keeps showing it as "Flash" under another id (`Augment_ARAM_FlashySpell`: on some player in 3
  of the 38 recorded Mayhems, all on patch 16.21, and on an enemy in 1). The mark code knew one id,
  so with the snowball first and that Flash second the buttons swapped, F started the snowball's
  timer with "has no Mark", and D was refused. F and D now keep naming the same two spells. The
  renamed Flash still starts no timer, like every spell an augment gives: no file has its cooldown,
  and whether to time it by Flash's own is the owner's to say.
- An enemy on the champion you play is no longer taken for you. The game gives every player their
  champion's name as their summoner name, the player on this machine too, and that name was
  accepted, so such an enemy was "you" as well and shown with your exact gold. The active player's
  Riot ID now decides wherever a line of the scoreboard bears it, which is one line in all 99,313
  recorded answers; no recorded game has such a pair. In such a game that enemy's line also showed
  your exact health, armor and the rest and now shows an estimate, so "Fight now", the "Gold" lead
  and the experimental win chance are right where they were wrong; and with that enemy listed above
  you, the You panel read their line of the scoreboard and now reads yours. A Riot ID with neither
  a game name nor a tag, as the "#" the game gives for a player it hides, tells nobody apart, so
  the summoner name decides then; no recorded answer gives one for the player on this machine. The
  kill feed still names both alike, so a kill there goes to whoever is listed first.
- The full post-game case keeps what only the end-of-game stats hold. It asked the game's details
  for the time each player spent dead, their enemy-missing and all-in pings and the control wards
  they placed; no recorded details hold any of the four, and the end-of-game stats of all 44
  recorded games that have them hold all four for all 440 players. So the grey-screen lines showed
  only for the seconds the quick case stood, and the ping and control-ward lines never showed. The
  full case now takes from the same recording's stats what the details lack: only when both name the
  same game, each participant by team and champion (one found twice or not at all gets nothing;
  two participants of one team and champion get nothing either), each exhibit citing its path in
  the stats, and control wards on Summoner's Rift alone. Over those 44 games the team case at the
  default spice reads differently in 39 and the roast card's first lines in 14; lines gained, by
  games: the player's own grey screen 31, a teammate's 8, no control wards 4 (all on the Rift),
  question-mark pings 3, all-in pings 2. No wording changed. A teammate is named in at most three
  lines of a team's case and the templates are tried in their order, so a line gained can take the
  place of a later one about the same teammate, which then goes to the next teammate it fits: in 2
  of the 44 games the short-lives line names another teammate, and in one of them the
  low-kill-participation line too, at every spice. Where no other teammate fits, that line is
  gone; in the recorded games one always did (`tests/test_roast_case.py` and
  `tests/test_roast_last_game.py` pin which gives way). The carry-impossibility line needs
  every teammate's time dead, so a full case can now write it; none of the 44 does. The evidence
  list names the two kinds of ping apart ("enemy-missing pings", "all-in pings"); it still says
  each of these entries is from "the game's details", which is the owner's to reword. A fetched
  game has no such stats and is as it was. Counted over the anonymized copies with the working
  copy's own reader; not attested.
- Known since, and left as they are for the owner: "Item gold" is not a true sum for the enemies,
  whose inventory the scoreboard shows as your team last saw it. Against the timeline's spent gold
  it leans to your team by 921 gold on average over 714 minutes of ARAM: Mayhem, by 1,263 on the
  three standard Rift games and by 1,158 on the two of Swiftplay. And 15 of 148 enemy trips to base
  read in the five Rift games were shopping while dead, seen more than 0:30 after the respawn.

## 2026-12-27

- The models train by themselves, which the owner asked for: `leagueasymode run` learns from each
  recorded or fetched game once it is over, and uses new numbers from the next game on when they did
  better than the built-in ones on 20 new games or more. Had it run from the first recorded game,
  "Fight now" would have gone from 2 to between 1.25 and 1.37 after the twentieth and stayed there,
  and scored 0.2222 instead of 0.2246 over the player's 42 games with fights. The win chance would
  have scored 0.181 instead of 0.186 over 693 Rift games, nearly all past games of the players met,
  and 0.206 instead of 0.211 on the player's own five.
- A game is scored, and its summary drawn, with the numbers it was played with. Both had used the
  built-in ones, whatever `leagueasymode fit --write` had put in use. `leagueasymode score`, by
  hand, uses the ones in use now.
- The status page's "Models" says whose numbers each model uses, where it named the weights' file.
- Settings and the how-to page said the win chance did no better than a coin flip, and Settings that
  the likely place was right a third of the time. The win chance beat a coin flip in four of the
  five Rift games recorded, and the likely place was right in 158 of 382 (41%); they say so now.
  Both stay off until 20 such games bear them out.
- The fights' steepness and the win chance's weights are trained instead of guessed, as the owner
  chose. Fights: 1.3 instead of 2, from 707 fights of 42 recorded games, most of them ARAMs: 0.220
  against 0.225 on games left out of the fit (a coin: 0.250). It was too sure of itself, so "Fight
  now" moves toward 50%: 71% becomes 64%, 80% becomes 71%. Win chance: 0.180 against 0.186, from 693
  Rift games; on the five Rift games recorded, all lost, it is a little worse (0.222 against 0.211),
  for which alone a first fit was left out on 2026-12-22. It stays behind "Show experimental
  estimates".
- `leagueasymode fit` counted remakes and Practice Tool games as games; it leaves them out and says
  so. It learns the win chance from the past Rift games the recordings hold too, which until now
  took a script kept nowhere, and counts each game once however long it ran: by the minute, a long
  game spoke thirty times. It is pulled ten times less toward the weights in use, and the gold's no
  harder than the others: before, the gold, the soul, the Baron and the Elder stayed near what had
  been guessed. From now on it judges a fit only on games newer than the built-in numbers: those
  know the results of the older ones, and would have turned a better fit down.
- Swiftplay's deaths have lengths of their own, shorter than the Rift's from level 7 until about
  27:00: 2 seconds a level and 4 more from level 4, flat until 25:00, then up to half as long again
  by 27:30 (150 deaths of the owner's two games).
- The roast's "behind but winnable" call, made only with "Show experimental estimates" on, reads the
  win chance, so it comes at other moments, about as often: by the 693 games, read once a minute
  from both sides, 43 in 100 of its calls would have come in a game that was won, against 37 before.
- Build 274, published on 2026-12-22, fetched the 25 older missed games on the owner's Mac by the
  numbers its recordings hold: every one that was known, of 2026-10-28 to 11-14, each with result and
  timeline, 24 of them ARAM: Mayhem. All arrived in the recordings repository within half a minute,
  without a player's name. So the League client does answer for games it lists no more, two months
  back at least, and does say who is signed in: both had only been reported by others.
- "Open with League" opened the app by itself on the owner's Mac, with the real client.

## 2026-12-22

- The menu has "Open with League", which the owner asked for: a small agent of launchd's looks once
  a minute whether League's client runs and opens the app in the background. "Open at login", which
  the owner does not want, stays as it was. An app the player quit stays closed until the client is
  started anew, one that keeps crashing is opened three times at most, and one turned off in System
  Settings stays off.
- Games the client lists no more are asked for by their numbers, which the raw recordings on the Mac
  hold: 25 of the owner's since 2026-10-28 were never recorded (of 66; the entry below says 23 of
  64). Each is asked for five times at most, and the status page says how many did not come. Every
  game the client lists is remembered from now on. That the client answers for them, and that it says
  who is signed in, is reported by others and not yet seen on the owner's Mac.
- Build 270, the merged review, was published at 19:40 UTC, and the owner's Mac installed it. On its
  first start with League open it fetched 21 games played without the app, of 2026-12-15 to 12-19,
  and all 21 arrived in the recordings repository. The League client lists only about the latest 21
  games, so the games of 2026-11-15 to 12-14 are gone for the app.
- A correction to the entry below on gold: that no price came from a judged game is true of the 646
  past games only. The player's own exact gold, what is left after a shopping trip and Swiftplay's
  raise of the prices were read off the five judged games, so on other games the gold may be
  further off than the 135 to 279 measured.
- Three reviewers read the joined work and a fourth checked the repairs. Repaired: an older
  `tuning.json` was thrown away whole for one retired name; the loading screen showed a gold deficit
  that did not exist; an undone potion or pair of boots counted as spent; an enemy was shown to hold
  too much gold after a shopping trip; a marked snowball could be counted down twice.
- "4 enemies down for 0:14" was said with one of the four back in half a second: half of these
  callouts overstated the time by 5 seconds or more. They now name as many as stay down, and are
  made once a fight, as the documents promised.
- Gold and experience were measured on sound recordings for the first time, and repaired. Swiftplay
  was priced and levelled as a standard game, several prices were wrong, an enemy jungler's farm out
  of sight was missing, and an enemy's shopping trip is seen late. Prices and rates now come from
  646 past games' timelines and the player's own exact gold, none of them a judged game. On the
  five judged Rift games gold is 135 to 279 off (250 to 678 before) and its band holds the truth 77
  to 87% of the time (26 to 65% before). Large leads are still told smaller than they are.
- A reviewer who had not written them found the team's gold lead leaning to the player's side in all
  five games, unreported. The cause is repaired, and `leagueasymode score` prints the lean, its band
  and how often the right side is named.
- Likely places are weighed by where 693 past games found each role, an enemy counts as unseen since
  they were last seen, a past game's role is read from the seat in the team, a jungler's start at
  1:00, and biscuits, elixirs, rune boots and the support item's free upgrade are no trip to base.
  For enemies unseen 0:10 or more the places do no better than their role's habits (41% against
  42%), so they stay behind "Show experimental estimates", as does the win chance.
- What the overlay says in ARAM: Mayhem was held against the 38 sound recordings of it. In that mode
  a mark named another enemy than the one in the row counted to in 2,877 of 3,500 sampled marks,
  since it counted in role order and the strip lists them as the game does; it now counts the rows.
  Marked summoner spells run by the map's own haste (Flash 2:56, not 5:00), and nothing is said of a
  jungle start, a lane opponent or the usual numbers at 10:00, which are facts of the Rift.
- ARAM's snowball has no name on the scoreboard for the 3 seconds in which its owner can dash. It can
  be marked then too, and a marked one dashed with is back a quarter sooner, as the games show. It
  is the first sign of an enemy's spell seen in the game's API: 1,370 hits in 38 games.
- After a reconnect the game lists its events anew, so the inhibitors and kills from before it were
  forgotten, in 1 of 47 games. The whole feed is kept now. The last game's window tells the turrets
  and inhibitors a minion took. The quick roast case has the time spent dead, which was read under a
  name none of the 44 end-of-game answers uses; no line's wording changed.
- "Item gold" on Tab is a true sum, but names the side that leads in gold in only 371 of 714 minutes
  of ARAM: Mayhem. It is left as it is: what is shown there is the owner's to say. The enemy's
  damage mix is scored after each game from now on.
- The owner merged the pull request of the night's work (`eeb66cb`) and sent the recorded games
  again: all 47 copies in the recordings repository were replaced, `doctor` finds no damage in any,
  and every field that can hold a name holds a pseudonym, a champion or nothing. The damaged copies
  had hidden most of what the estimators miss: a ranked game of 26 minutes had no player-minute of
  gold to score, and has 234 now.
- The two public test games were made again from the sound copies, as the owner agreed, with the
  same answers at the same times. The region of the server, which the new copies in the private
  repository keep, is blanked in the public ones. Their pinned scores are taken anew for that reason
  alone: no estimator changed.
- Games played while the app was not running are fetched and sent, as the owner asked ("It still
  should upload games even if it wasn't active as soon as I come back / start it back up"). The
  game's own API is silent once a game is over, so these come from the League client's match
  history: the end-of-game answer and the timeline, in `missed-games/`, apart from the recordings,
  since nothing can be replayed from them. Held against the 47 recordings, the 45 with their own
  game's answer all count as recorded, and without its own recording exactly that game is missed in
  44. By its start alone a recording would have hidden the game before it in 16 of the 45, so the
  game's id in the recording decides. The histories in the recordings list 64 games since
  2026-10-28; 23 of them never reached the repository. Not tried with a real client.
- A round of sending that failed is tried again by itself: after 1, 5 and 15 minutes, then every 30.
  Before, an app opened before the network was up sent nothing until the next game or start. No
  round makes a copy during a game any more, but for the button and a problem report.
- Reviewers who had not written the two broke both before they were joined, in twelve ways that
  matter, all rare: eleven are repaired. A dropped connection on one game held up all others, a
  timeline late twice was lost for good, a copy was made in a game, a game the full disk left open
  was forgotten. The twelfth is the owner's to decide: whoever is signed in to the client counts as
  the player, so a guest's games are fetched too.
- Why no game came after 2026-11-15 (I13): the owner had played without the app running, so nothing
  was recorded and nothing was lost on the way. The entry below guessed at an expired token; that
  was wrong as the cause, and stays worth a look at the next start.
- The owner approved the night's look and wording as built, and said they had played after 2026-11-15,
  when the last game arrived. So recording or sending stopped, five weeks unseen. Not known yet
  which; the likeliest cause is a GitHub token that ended, for the setup steps never spoke of its
  expiry. Tried with a stand-in for GitHub: with a refused token the build on the Mac and the new
  one both keep the games, say so on the status page alone, and send them all once the token is
  renewed. The steps now name the expiry and how to put a new token in place.
- A second look at the repairs below, by reviewers who had not written them, before the pull request.
  One repair was taken back: a lock by which only one of two engines on a folder recorded. An engine
  run against a replay held it, and the app then did not record the real game. A game recorded twice
  costs less than one not recorded, so each engine records again, and the documented commands for a
  replay turn recording off.
- What the second look had changed. A client that refuses the player questions is asked each twice a
  game at most, 40 in all, where it had been 1,400 in half an hour; the bound of about 70 requests
  named below is that of a client that answers, and one that answers the second time gets about 90.
  A client that comes late gives the items too. A friend or a setting this build refuses is left out
  alone in `friends.json` and `claude-take.json` as well, and in all four files what is left out
  stays in the file. A long disguise is not taken for a player's own champion. A Baron or Elder buff
  with two minutes left is called out after a silence. Large callouts stay in a small window.
- Eight small findings closed. A misspelled setting in the environment is reported, and stops the
  sending when it may be about where games go. Quitting the app as its engine starts leaves no
  false crash report. Bots added in the Practice Tool keep the marks. Two teammates on one champion
  are shown no rank or record, since the client does not say who is who. Small gray text and links
  are darker in the light. The test of a killed app has two minutes for the engine's process to end,
  for a busy machine; that the engine stops within ten seconds is still held, from its own log.
- The overnight work on the review of the same day, asked for by the owner ("Start overnight work"):
  70 of its 84 findings fixed, 7 partly, 1 deferred, 6 left for the owner. Where each stands, with its
  commits, is a table in `docs/audit/review-2026-12-22.md`; what follows is why, area by area.
- The recorded games (A1 to A10): zero is no longer an identity, a champion's name in the game's own
  answers is no longer a player's, and the chat token is blanked. What was sent before stays
  damaged, so `resend` makes each copy again from its raw recording, and `doctor` says which copies
  are damaged. The two public fixtures and the pinned scores still come from damaged copies, until
  the owner has sent the games again. The next item, trips to base and control wards are no longer
  scored: the client's timeline holds no purchase and no ward, and `score` says so.
- The Rift (E1 to E11): the seasonal Smite and Teleport are known by name, so a jungler is one again;
  the Voidgrubs go after three; Swiftplay shows no objective timer, since no source here gives its
  rules; six unanswered polls end a game, not one; objective callouts say the time really left; an
  inhibitor's announced respawn is used; a player keeps their own champion while they look like
  another (Viego, Gnar, Neeko, Sylas). `objectives` holds the rules against recorded kills.
- Recording and sending (I1 to I12, M10): the engine ends when the app does, two engines never write
  one recording, an error or a full disk closes a recording instead of losing it, a leftover is
  finished without writing to it, a refusal by GitHub is said as it is, and a mistake in a setting
  no longer stops the overlay. A setting that may have meant "send nothing" sends nothing.
- The overlay page (W1 to W13): nothing lies over anything else or outside the window in the busiest
  state, at the cost of lines and pills left out by priority; the overlay goes gray when the engine
  has gone; a refused mark looks refused; the camp timers can be read. What a player sees changed,
  so the owner is asked to approve it, with pictures, in the pull request.
- New, each off until turned on in Settings: "Records in this mode", for ARAM: Mayhem above all, and
  "Count the ultimates learned". New outside the game: a trends page over every recorded game.
- The Mac app (M2 to M9): it waits for the game's end before an update, starts the engine again after
  a crash with growing pauses, asks for a second press before it sends a problem report, and no
  longer comes to the front of a game. CI starts the real app, loads its page and quits it. How an
  update is signed and trusted, and a rollback, were left to the owner.
- Tests: every other answer of the two public games is replayed and compared, a pushed state is
  drawn in the browser, the page's types are held against the engine's, and the rules of the Rift
  are held over whole games. The dependencies are audited weekly.
- Seven findings of a second review of the engine fixed. A side of more than five without
  positions, which Arena may send, no longer stops every answer. A player's record is known for one
  game and asked for again at the next, where it had stood still from the first game after the app
  started; the client answers no more questions for it while games are recorded, since the recorder
  asks them all anyway. That departs from two approved plans, whose words are left as they are until
  the owner has been asked: "answers kept for the next game" (phase 3) and "once per player for the
  engine's lifetime" (phase 9). The bound of about 70 requests a game holds either way. A new game
  stops the last one's lookups, and a client that lists no game is asked again. A reconnect is not
  followed by minutes of old callouts, a player first seen in another form gets their champion back,
  and an unknown name in `preferences.json` or `layout.json` costs that name alone.
- At most three `claude` programs run at once for Claude's take, and `/case` and `/closing-line`
  refuse a page of another site (the review's S1): a new style asked for a whole game's lines at
  once, and with the setting on any site that knew the port could start one a line. The refusal
  goes by what the browser says (`Origin`, `Sec-Fetch-Site`), not by a header of the app's own as
  for a change, so that the Mac app's plain request for the line to copy goes on working.
- A model for Claude's take that begins with "-" is refused, by the settings page and in the file:
  it is a word of the `claude` command's line, where that is an option (the review's S2, and the
  risk `docs/audit/security.md` had left).
- A problem report's logs no longer hold the last run's names, nor a two-letter one (the review's
  S6, SEC-02). The last run's errors go without their messages, as crash reports always have:
  keeping that run's names in a file of their own was the alternative, and would have missed the
  names only the League client gives. This run's errors keep their messages, scrubbed.
- `leagueasymode resend` and `leagueasymode doctor` are described in `docs/references/recordings.md`:
  the owner is to replace 46 damaged copies with the first and had only `--help` to read. With them,
  what a review of the two commands changed: resend keeps apart the repositories it sent to and
  names the folder it looked in, a full disk no longer withholds a game, a game still being recorded
  is copied as it stood at the start, and an id under a key like `id` stops a public copy.
- A whole-project review, asked for by the owner: eight critics and six verifiers, 73 claims checked.
  Its findings and their order are in `docs/audit/review-2026-12-22.md`. The gravest: the anonymized
  copies of the recorded games, the two fixtures included, have every 0 replaced by a pseudonym
  number and most champion aliases by "Player N", so no score computed from them can be trusted.
  No code changed.

## 2026-11-04

- HANDOFF.md refreshed after the review's fixes (#120 to #126): the gate's 1435 tests, the 17
  recorded games, the estimates now hidden, and what waits for Rift games. The review had found it
  saying one game and 1079 tests.
- Reading a recorded game is three to four times faster, scoring the same to the last digit: the
  Swiftplay fixture from 7.3 s to 4.3 s, the ARAM from 16.7 s to 4.7 s, and the gate's tests from
  about 80 s to about 45 s. A patch copies only the objects on its path instead of the whole
  answer; each team's roles are worked out once for each set of spells, support items, given
  positions and least-CS player instead of four times an answer; and a feed name's player is
  looked up in a table kept with the answer. `tests/fixtures/recorded-games/expected-scores.json`
  holds what `main` scored on both fixtures before, and `test_fixture_scores.py` holds every
  estimator to it. The scoring after each game (audit PERF-06, some 52 s of CPU) runs the same
  code, and the live engine shares the roles and name lookups.
- The post-game window's win chance and "What swung it", and the control wards (each put where
  its owner likely was), follow "Show experimental estimates" too: they were the two places the
  hidden win chance and likely places still showed.
- Four audit findings fixed, the owner approving the list ("Go with your recs. Approved"):
  champion details are asked for even when the game first answers from the loading screen, from
  the gameflow session's teams (DQ-02; the owner's ARAM of 2026-10-29 18:07 had recorded none);
  the loading screen's `activePlayer` error reads as no player, not a nameless level-1 one (DQ-03,
  ARCH-06); every whole-file save goes through one `write_whole` with a temporary file of its
  own, so two saves at once no longer collide (ARCH-04); and the anonymizer blanks the session's
  game server address and spectator key (DQ-08).
- Enemy ultimates can be marked again (⌃⌥R, the R button, `POST /marks` "ultimate"): the owner,
  2026-11-04, "I can confirm this is allowed. I asked riot support", after the marks were removed
  the same day on secondary reports of Riot's 2025 policy. Pull request #121 is reverted.
- The win chance, the likely places and the jungle path are hidden unless "Show experimental
  estimates" is on (off by default): an independent review scored them on the owner's recorded
  Rift games no better than chance (a win chance Brier of 0.404 and 0.249 against a coin flip's
  0.250, the likeliest region right 25% to 38%, the jungle path some 4,500 units off). They come
  back once each beats its baseline on 20 or more Rift games. The gold and experience bands, which
  held the truth 63% and 43% of the time there instead of 80%, are widened 1.7 and 2.55 times, the
  80th percentile of the error over the band on those three games; 83% and 73% after.
- The first real games in the repository's tests: trimmed, anonymized copies of the owner's
  Swiftplay and an ARAM of 2026-10-29 in `tests/fixtures/recorded-games/` (300 KB each; the other
  players' match histories, ranked stats and past timelines left out, every name checked to be a
  pseudonym). `test_real_recordings.py` replays both through the engine: turrets per lane,
  the Rift's 5:00 and ARAM's 4:10 inhibitor timers, ten players throughout. An independent review
  found every other test built on invented payloads, whose turret and inhibitor names no real
  game sends; those names are now the real format throughout the tests, and the parser no longer
  reads the invented ones. The accuracy thresholds now score both games, and an empty fixtures
  folder fails (audit ARCH-09) instead of passing having scored nothing.
- Enemy ultimates are no longer marked: no ⌃⌥R, no R button, and `POST /marks` refuses
  "ultimate". Riot's third-party policy has barred tracking enemy ultimate cooldowns, automatic or
  by hand, since 2025-03-13; summoner spell timers were left allowed, so Flash and the other
  summoner spell stay. An independent review called the ultimate marks a risk to the owner's
  account, and the owner asked to "make all the rec fixes", reversing their "dont listen to
  rumors" of 2026-10-28. The ultimate's rank from the level stays on each enemy's row: it is no
  cooldown.
- The README says what leaves the Mac: Data Dragon, GitHub releases for updates, the owner's
  private recordings repository once a token is in the Keychain (games, crash and problem
  reports), and the `claude` command when Claude's take is on. It had said Data Dragon was "the
  one request beyond your Mac", which an independent review found untrue. KEY_METRICS says where
  the scoring stands on 17 recorded games.

## 2026-11-03

- The roasts get edge (the owner: "Stop being so tame. Have some edge to your roasts ... Make it
  true make it sting make it funny this is for friends and laughs. I am responsible if I want to
  paste something or not"; the draft "Yeah this is way better"). All 58 lines spice 3 and 4 show
  are rewritten to sting ("that's not a smurf that's a war crime", "turn your monitor on next
  time", "not even inting, inting would've been on purpose"); every number is still the game's,
  the self-aware rule holds, and so does the floor: no slurs, nothing about who a person is.
- The self-aware lines differ at Speedrun too (the owner: "make the self aware lines different at
  speedrun too"; the draft "Ok"): each spicy self-aware line keeps spice 3, and a harsher copy
  takes 4 ("whole team was a feeding frenzy and i was the buffet", "i was spectating my own game
  fr", "report all of us").
- "ban speedrun" is a slide switch on a row of its own (the owner: "make the ban speedrun a
  toggle with a slide that is its own"), in the post-game window with a short note of its risk,
  and on the roast card.
- Spice 3 by default, with a "ban speedrun" toggle for 4 (the owner: "have it be on default (3)
  and a toggle for ban speedrun"), on the roast card and in the post-game window; the spice
  buttons are gone, and the engine's default is 3 again.
- The post-game window restyled (the owner: "yes restyle it, no nerd stuff. just fun stuff i can
  analyze the end game screen doesnt already give ... more roast and higher level roasts"). No
  courtroom words: the verdict stamps read as chat ("EVERY LANE LOST", "JG DIFF", "MY BAD",
  "SMURF DIFF", "CARRIED", "COINFLIP"), the case is "Roast", the exhibits "Receipts", "Prove it"
  "1v1s only", "Another take" "New line", and the risk note is plain. The accuracy table and the
  estimate-against-timeline chart are gone (the history is still kept); the gold lead is one line.
  The window and the roast card open on spice 4.
- Only the two highest spice levels (the owner: "maybe we only have the higher spice levels.
  these low ones suck"). The roast card and the post-game window offer 3 Tilted and 4 Speedrun,
  opening on 3; the lines for 1 and 2 stay in `templates.toml`, offered nowhere, and the engine
  still reads a request for them.
- The roast card roasts different players (the owner: "make it roast different players. also
  make it the hardest hitting and only if its notable. if i copy a jax one generate a new jax one
  ... i want variety on who i can pick"). Up to three players, each with their lines hardest first,
  ranked by how far their numbers are past each line's thresholds; the card opens on different
  jokes; a copied line gives way to that player's next one while the others stay.

## 2026-10-30

- Turrets and inhibitors are read by the names the game really gives them
  (`Turret_TOrder_L0_P3_…`, `Inhib_TChaos_L1_P1_…`), read against the match timelines of the
  owner's games: lane 0 bot, 1 mid, 2 top; place 3 outer, 2 inner, 1 inhibitor, 4 and 5 nexus.
  The code had read only the names open-source readers give (`Turret_T1_L_03_A`,
  `Barracks_T1_L1`), which never came, so in every real game no turret or inhibitor was read:
  no inhibitor timers (ARAM's only timers), no turrets per lane, no turret gold, clues or win
  chance lead. ARAM's inhibitors come back after 4:10, as all 9 did in the owner's ARAMs, now
  confirmed. On the one full Rift game, gold moved from 146 to 153 off and the Swiftplay's win
  chance Brier from 0.391 to 0.404: their turret weights were set without ever seeing a turret,
  and wait for more games to fit.
- Off the Rift the scoring harness scores only what the overlay works out there: the combat
  stats, the next items and the fights. The owner's 15 uploaded games, most of them ARAM, scored
  the Rift's roles (0/10), gold, experience, positions, map and win chance (worse than a coin
  flip in 9 games) on games where the overlay never shows them; those scores would have set the
  accuracy thresholds and the refit. An ARAM no longer gives the win chance samples.

## 2026-10-29

- The case lines in a spunky 17-year-old's voice (the owner: "Imagine you are a spunky 17 yo.
  What would you type post game? Channel that personal"; the draft "aaoorived"): all 81 lines
  redrafted ("bro is an atm", "yall are cooked", "smurfing in my elo is crazy"), slots, spice
  levels and the self-aware rule unchanged.
- An automatic update waits while League's game app runs, not only while its window is on
  screen: build 222 installed itself at 22:02:22 in the middle of the owner's ARAM, and the game's
  recording stopped that second and went up in two halves (6:49 and 2:17). A game in another
  Space or behind another app has no window on screen, which the window check took for no game.
- Self-aware roasts (the owner: "you need to make roasts self aware ... cant do a roast if i am
  also bad"; the draft "approved"). No line flames a teammate for what the defendant did too:
  a line about a teammate is not offered when the defendant meets its conditions as well (six
  deaths, a lane lost, a low kill participation); lines clearing a teammate stay. Six new lines
  own it instead ("died 8 times myself, we all inted"), and the roast card leads with the
  defendant's own line when there is one.
- The case lines in League-chat voice (the owner: "make good roasts dont be lame. like what a
  league player might actually type not nerd stuff"; the draft "approve"). All 75 lines redrafted,
  short and mostly lower case, with the slots and spice levels as before; the chat opener reads as
  chat ("gg jg diff.", "gg team diff.", "gg every lane lost.", "gg,") instead of the verdict's
  stamp, which the post-game window still shows.
- Details and the Tab overview only while Tab or Option is held, no longer while dead: the
  owner's screenshots had the overview over League's own Tab scoreboard and ARAM's augment cards
  on the death screen ("i should only show when i tab … not block out the actualy tab info … not
  block agugments or shop"). The overview moved from the middle to the left edge, your team above
  the enemy's, each lane's lead beside your laner; "Unranked" no longer overflows its column.
- The roast after a game moves into the overlay (the owner: "there are too many options... its
  overwhelming", and "can it be done through the overlay as opposed to opening its own window in
  the browser"; the card's layout approved). After a game the overlay shows a card of three lines,
  each about a different target, with the spice levels and a close button; a click copies a line
  through the app, with its toast. The browser window opening by itself, its roast-only view and
  the post-game window's list of more lines are gone; the closing line keeps its Copy button. "NO
  LANE VERDICT" no longer opens a quick case's chat lines.
- The overlay follows League's window up: in borderless the owner saw it "behind the game
  almost". The game window was looked for on layer 0 only, so a raised borderless window was
  neither found nor cleared. A large League window on any layer now counts as the game, and the
  overlay goes one level above it, whatever level the menu has.
- Games are sent even when the anonymizer leaves a name in the copy; the log says only where. The
  owner: "i dont care about player names being anonmized tbh", after their game of 18:07 was
  recorded and scored but never sent ("Nothing new to send"), most likely withheld for a leftover
  name. Only an unreadable game is withheld now, and the next build retries withheld ones.
  `leagueasymode anonymize`, whose copies may be committed to the public repository, still fails
  closed.
- No kit eval suite for now: asked "Do we need evals?", Claude advised against it, as the product
  has no model in the loop to replay and its tests and the accuracy history already do the work
  evals would; recorded in HANDOFF.md, Settled.
- The owner's volume, the last open field of P-01: "Some days I play zero. Others I will play 1-3
  normals or 2-4 arams." DR-01's target drops from 10 to 5 games a week, every game played; the
  20 Rift games the thresholds need take six to eight weeks.
- The key metrics' computations, as `define-key-metrics` asks: the recordings counts (games, crash
  reports, problem reports in a window, from file names alone) and the accuracy score (an
  estimator's weighed mean over its newest games), each with its executor and a standard-library
  attester. DR-01, GR-01 and GR-02 now carry values `make attest` accepted; DR-02 to DR-04 have
  nothing to score yet; NS-01's computation waits for the first scored games.
- `ARCHITECTURE.md`, by the kit's `plan-architecture`, after the product as the audit was: the
  three programs and their contract, the trust boundaries, one answer end to end, failure per
  dependency, the latency budget against what PERF measured, eight deviations from the plan (the
  owner's own calls among them: enemy marks, scouting, no signing, details on a key, ARAM), each use
  case traced to its capability, data, finding and metric, and the cut order.
- The audit (`AUDIT.md`, `audit/`), at the owner's ask to run the kit's skills: late, three weeks
  after the first product commit. Five areas, every reproduction run. What matters most: the one
  real recording (a Practice Tool game cancelled at 0:00) confirms almost nothing the estimators
  assume, so a full Rift game with its timeline comes before more estimator work; the loading
  screen's first answer hides two bugs (champion details never asked for, the player read as a
  blank); the update channel and Riot's rules gate a public download; the anonymizer does not
  search game-content keys. `src/leagueasymode/py.typed` lets the audit's profile script be typed.
- `USERS.md` brought up to date with the night's feedback, at the owner's ask ("updating user
  personas and key metrics"): long sessions of ARAM and Swiftplay, evenings into the night, the
  mouse never taken, "worth" a look away from a fight, Mobalytics' overview as the model for Tab; a
  moment M-08 (dead, or holding Tab) and a use case UC-09 (only what holds on this map). And the
  first key metrics, `KEY_METRICS.md` and `metrics/`: the north star NS-01, games the overlay got
  right; drivers for games scored, the jungler, fight and contest calls; guardrails for engine
  stops and problem reports. None has a scored value yet: no game of the owner's has been scored.
- Pick a roast after the game (the owner: "When a game ends though and we are looking at post
  game stats, that's when I want a way to see roast options and pick + send one"; asked, copy and
  paste rather than the app typing into League's chat, which Riot's rules for third-party apps
  forbid, and the window opening by itself). The case offers up to five lines that fit chat, each
  with a Copy button. When a game's case is kept the engine says so on its output, and the app
  opens the roast alone, once a game, before that game's summary exists.
- Less on screen (the owner: moments and team calls "should only be when I ask via a hotkey or
  during the end game screen. I don't want the extra clutter. I don't need team calls on my
  screen", and the level 6 and item callouts "can probably be refined so it's not a pop up").
  Moments and team calls are never on screen now, at a glance, with the key or while dead, which
  undoes the at-a-glance change above; ⌃⌥C copies them, and their switches say whether it does.
  A level 6 and an item likely bought are no longer callouts: the enemy's row shows the rank of
  their ultimate and their gold, and the item was a guess from components, recent games and class.
- Handoff refreshed at `ff23895`: the layout plan built (#84, #85, #91, #92, #93), the overlay quiet
  at a glance with details on Tab or Option (#87, #88) and the Tab overview (#94), fewer calls on
  deaths (#86), and the owner's unsent games closed and sent (#89).
- The Tab overview, after the owner's photos of Mobalytics' "Player Overview": "When tabbed we can
  show the detailed stats". While Tab or Option is held, or the player is dead: both teams side by
  side, each player's rank, recent record, champion games and win rate, tags (one-trick, main,
  off-role, a streak of 3) and item gold, and on the Rift each lane's item-gold lead between the
  columns. It is a fifth movable widget. And off the Rift no one has a role: "when in aram there is
  no bot jg top etc positions".
- Layout slice L.3, keep off League's HUD ("move them off automatically"): in edit mode the score,
  kill feed, champion bar, chat, ally portraits and minimap are shaded and named; a widget dropped
  on one, or grown over it, moves the shortest way off it, and never out of the window. The regions
  are a first guess at League's HUD, to check on the Mac. The enemy strip's usual place moved below
  the kill feed, which it covered.
- Layout slice L.5, hide from edit mode: the edit-mode notice has a Hide/Show button for each
  widget, and Settings a "Shown" switch; a widget turned off never shows over the game, and stays
  in sight, faded, while editing. In the notice rather than on the widget's label, as the plan had
  it: the widgets redraw their contents four times a second, which would take a button away.
- Layout slice L.4, see-through: an opacity slider in Settings fades the widgets' backgrounds and
  borders from 100% down to 40%, so the game shows through; the text stays as it is. Kept in
  `layout.json`; Reset layout leaves it.
- Moments and team calls show at a glance again (the owner: "make moments and team calls show at
  a glance"): the newest one shows beside the two newest action callouts without taking their
  place, still never spoken; the rest wait for Tab or Option as before.
- None of the owner's ARAM and Swiftplay games reached the recordings repository, though the token
  works: a crash report from build 170 did. The crash: the game gave the player's move speed as 0,
  and the jungle path divided by it; a speed of 0 now counts as none, and the usual 380 stands in.
  A game withheld because its anonymized copy would hold a name is now tried again by each new
  build, so that the build that fixes the cause sends the games already played. The owner's problem
  report then showed none was withheld: "Nothing new to send". The games were left open, as a
  recording is closed only once the match timeline comes, up to ten minutes after the game, and
  the app quit or updated before that (it updated after nearly every game that day). A recording
  untouched for 20 minutes is now closed and sent; the reports list the recordings' folder.
- Worth a look away, after the owner: "league is already a very bsy game so if it is goign to take
  my eyes off fights, it needs to be wort while info". At a glance only the callouts that ask for
  an action now show and are spoken (objective soon, numbers window, level 6, a laner missing, the
  jungler's start and place at 4:00, inhibitor open, a marked spell back, suggestions); the rest
  wait for Tab or Option. While the player is dead the details show by themselves, as the death
  screen is when their eyes are free, the way established overlays use the loading and death
  screens for their heavier panels.
- Details on a key, at the owner's ask: "thers still too much visual clutter and it messes with my
  mouse. maybe extra details onyl show if i hit tab or somethign". At a glance: the timers, the
  newest two callouts, and one short line an enemy (role, name, R, level, respawn, marked
  cooldowns). Holding Tab or Option shows the rest: win and fight chances, gold, the You panel,
  each enemy's second line, every callout and the spell buttons. The buttons were what took the
  mouse, right clicks to move included; at a glance there are none, so the overlay takes no click.
  "Details only while Tab or ⌥ is held", on by default, turns it off.
- Fewer calls on deaths, after the owner's ARAM game: "thers still a lot of death notificatiosn and
  i am getting stuff like reset for obj even in aram". Team calls now wait for a fight to end, as
  the callouts do; the "enemies down" call stays off the overlay while the numbers window callout
  says the same; and off the Rift only that call is made, since "reset and buy" and "next up is…"
  need a recall and epic monsters ARAM does not have.
- Layout slice L.2, sliders: the Settings page's Layout section places and sizes each widget with
  X, Y and size sliders that move the overlay as they slide, with a Reset each, and fits the
  minimap layer over League's minimap (size 50% to 150%, nudged up to a tenth of the window), kept
  in `layout.json` as `minimap_fit`. Reset layout keeps that fit: it lines the layer up, it is not
  a widget's place.
- Layout slice L.1, resize: in edit mode each widget's bottom right corner is a handle that
  resizes it, and the scroll wheel over it does too, from 60% to 160%; the size is kept in
  `layout.json` beside the place, and a file from before sizes keeps its places.
- Off the Rift, inhibitor timers come back, the only timers there (the owner: "no ARAM timers
  except inhib"). No source gives ARAM's respawn time, so the Rift's 5:00 stands in, marked "~"
  as unconfirmed; the game's "inhibitor respawned" event still ends the timer on time. The first
  recorded ARAM game sets the value.
- The overlay layout plan is approved ("approved, move them off automatically"): resize, sliders,
  keeping widgets off League's HUD (moved off automatically), opacity, and hiding from edit mode,
  built in that order.
- `USERS.md`, the users, moments and use cases (UC-01 to UC-08), at the owner's ask ("define user
  personas and tie your plan to the use cases"), from what the owner has said and shown while
  testing; three fields are open questions for them. With it, `plans/overlay-layout.md`, a plan
  for approval to resize widgets, set them exactly with sliders, keep them off League's HUD and
  see the game through them, tied to UC-06.
- A focused overlay, after the owner's first screenshot of a game: "it covers some stuff and has
  so much info a lot of it is uselss 90% of the time. plus in a tf itll show the person die and
  then the next etc." Enemy rows are one line unless something may change a decision now
  ("Detailed enemy rows" restores every line); a fight's deaths make one callout when it is over,
  with news that can wait held until then; the fight chance hides with fewer than 2 alive a side;
  creep score pace hides off the Rift.
- Speedrun gets lines of its own (the owner: "make them spicier at speedrun"; the draft
  "approved, ship the speedrun lines"). Each line offered at Tilted and Speedrun is split: Tilted
  keeps the approved wording and a harsher copy takes Speedrun, 17 new lines, and the 3 lines
  already Speedrun-only are reworded harder. All pass the floor and the moderation list.
- The case lines get more flair (the owner: "these roasts seems lame. you have to add some
  flair to them"; the draft "approved"). All 58 are reworded so that each ends on a punchline,
  the plain ones at Honor-eligible and Salty included; the slots, spice levels and conditions are
  unchanged, and every line still passes the floor, the moderation list and the no-number rule.
- "Minimap: jungler and roamers only", a setting the owner asked for: the minimap layer marks the
  enemy jungler and only those laners likely away from their lane (at least 50%, a tuning
  value), so a top laner freezing a wave no longer has a circle to watch. Off unless turned on.
- Phase 11.7, a quick case ("approved, keep building 11.7"). Right after a game, the client's
  end-of-game stats are handed on before the timeline is waited for, and the post-game window gets
  a case at once from the scoreboard: kills, deaths, assists, vision, damage and time dead, with
  their shares, and no lane verdict, since lanes need the timeline. It says it is a quick case and
  is replaced by the full case when the details and timeline come; if they never come, it stays.
  The stats' shape is still unseen in a real game, so it is read as the client is documented to
  send it, and anything missing gives no line rather than a guess.
- Updates install themselves on the Mac: build 107 found build 119, installed it with no game on
  screen and started it again, without "Open Anyway" (the owner: "it updated to build 119
  flawlessly"). Each merge to main now reaches the app on its own.

## 2026-10-28

- Phase 11.8, Claude's take ("approved, keep building 11.8"). With its setting on, the lines ⌃⌥C
  copies are reworded by the `claude` command on the Mac, in the owner's style, in the background;
  the approved line stands until the take is ready, and whenever a take fails a check. Only the
  wording and the style are sent: numbers and champions become slots and are filled back on the
  Mac. A take must keep every slot, add no number or name, fit the chat, and pass the safety floor
  and, newly, an established moderation list (LDNOOBW's, kept as hashes so the public repository
  spells nothing out), as the plan required before any model writes text. The post-game window
  shows Claude's take under the closing line, marked as not approved. Left for later: the
  per-friend running jokes, which need the engine to know which friend played which champion; and
  the model, which is the `claude` command's own default unless the owner types one in.
- The owner approved the five lines of the team calls ("approved"); a test holds them to a
  fingerprint, so a reworded line goes back to the owner.
- Phase 11.9, team calls, as the owner approved them ("approved, keep building 11.9"): on for
  everyone, with a switch, for team chat. Calm, constructive calls for the whole team, from what
  the overlay already shows: an objective spawning in a minute or so (stay alive, ward, move), enemies
  down long enough to take something, a lost fight (reset and group for the next objective), a
  teammate's death streak (steady, naming no one), and being behind in gold but still winnable. At
  most one a minute, never spoken; ⌃⌥C copies the newest call or moment. The five lines are drafts
  for the owner's sign-off.
- The owner approved the five lines of the moments about friends ("approved"); a test now holds
  them to a fingerprint, as the case's lines are, so a reworded line goes back to the owner.
- Phase 11.6, moments about friends. During a game the engine notices when a friend's game hands
  over ammo: a second or third death to their lane opponent with no help, a death in the minute
  before the enemy's dragon, Elder or Baron, first blood given up, being at least 20 CS behind at
  10:00 or 30 at 14:00, and the lane opponent's third kill on them while they have none. Each is
  made once per game, from exact facts only, and uses a lane pairing only when both roles are given
  or likely. It shows beside the callouts for a few seconds, is never spoken, and ⌃⌥C copies the
  newest, then the ones before. A "Moments about friends" switch turns them off. The thresholds
  are in `tuning.json` under `roast.moments`; the five lines in `roast/moments.toml` are drafts for
  the owner's sign-off.
- Phase 11.5, the friends list. The settings page has a Friends box: Riot IDs, one a line, checked
  as name#tag and saved with their own button, at most 50, kept in `friends.json` on the Mac
  (`LEAGUEASYMODE_FRIENDS` moves it). They are kept apart from the preferences, which go to the
  overlay with every state: only a flag, `is_friend`, leaves the engine, so friends' names stay
  out of the overlay's state and the problem reports' status. In a game the cards are matched by
  the scoreboard's Riot ID in any case, and a friend on the other team gets a ★ on the enemy
  strip; after the game the case marks them from the game's details, and the post-game window's
  chips show the ★. The moments about friends (11.6) read the same flag.
- Phase 11.4, the copy shortcut. After a game, ⌃⌥C copies the closing line the post-game window
  shows, and pressed again within five seconds the next take; a toast near the top of League's
  window says "Copied: …". The app writes the clipboard itself and never sends anything to chat.
  The engine serves the line at `/closing-line` from the case the window last asked for, and
  refuses during a game until moments about friends come (11.6). The toast is a borderless panel
  that does not activate the app and lets every click through, so it cannot take the keyboard or
  the mouse from League, as the overlay once did. The How to use page lists the shortcut.
- Phase 11.3, the case file in the post-game window. After each game, `leagueasymode run` keeps
  the game's players and exhibits beside the last game's summary (`last-game-roast.json`: no
  names, champions only; removed when a game has no case). The window's new section, under the
  result, asks `/case` for a case and asks again for each pick: the whole team, the enemy team, a
  lane, or any one of the ten players, at any of the four spice levels, with "Prove it" and
  another take. It shows the verdict, the lane board at 14:00, the lines with each number's
  exhibit letter, the closing line with its length, the risk warning at Tilted and above, and the
  exhibits with their paths. The player on this machine is found by Riot ID, or else by team and
  champion. Nothing is sent to chat; copying is 11.4.
- Phase 11.2, a game from the client as a case: `roast/client_game.py` reads the game's details
  (`/lol-match-history/v1/games/<id>`) into its ten players and the scoreboard's exhibits, and
  `roast/client_timeline.py` reads its timeline into the lanes at 10:00 and 14:00, first blood,
  solo deaths, deaths before an enemy objective, unspent gold and the Carry Impossibility Index.
  Each exhibit cites its value's path in the client's own answer, with no converted copy in
  between, and a test follows every path back to the value. Positions come from lane and role
  when there is no team position, since the older shape the client serves has none; friends are
  matched by Riot ID. These shapes have not yet been seen at the end of a real game (the
  recordings hold only a Practice Tool game cancelled at 0:00), so a field the answer lacks gives
  no exhibit rather than a zero, and slice 11.0 checks them against a real one.
- Phase 11.1, the roast engine, ported from nothingsmyfault into `src/leagueasymode/roast/`:
  exhibits, the verdict, the composer, the validator, the safety floor, the closing line and the
  case. The 58 lines the owner approved are in `roast/templates.toml` word for word, as TOML
  (Python reads it with no new dependency), and a test holds them to a fingerprint, so a reworded
  line goes back to the owner. The verdict's counts, the lane thresholds and the chat line's
  length are in `tuning.json` under `roast`. The chat line drops the exhibit letters and the
  site's signature unless asked, and the Mutual Defense Pact is off by default. Nothing shows yet:
  11.2 builds a game's exhibits from the client's answers.
- Phase 11's plan adds slice 11.9, team calls: calm, constructive calls for teammates who are not
  friends, to paste in team chat, such as staying alive and warding before a dragon, from the
  timers and the win chance the engine already has. At the owner's request ("can you make a
  constructive mode for non firnds") and word ("yes add team calls as 11.9"). Who gets them and
  which chat are proposed for the owner to settle; the plan waits for approval again.
- The roast plan is now phase 11, its slices 11.0 to 11.8: phase 10 on main became testing
  on the Mac, with slices of its own, while the roast plan waited. Nothing else in it changed.
- The owner approved phase 11's plan again, with slice 11.8 ("approved, keep building 10.2").
- Phase 11's plan adds slice 11.8, Claude's take: lines reworded by the `claude` command on the
  Mac in a style the owner sets, numbers still filled from exhibits and every line checked again,
  the approved line used whenever one fails. At the owner's word, "yes add it as 10.8"; the plan
  waits for approval again.
- The owner approved phase 11's plan ("approved, start building phase 10").
- Phase 11's plan now ports nothingsmyfault's engine into this project instead of depending on it,
  at the owner's question "why do you want to make it public? can you build off of leagues mode?".
  This repository must stay public for the app's update check, so depending on the private
  project would need a token; most of nothingsmyfault besides its engine duplicates what is here.
- A plan for phase 11, roasts with receipts ([the plan](/plans/phase-11-roasts.md)), at the
  owner's request: "is there any way to put this in leagueasymode overlay so i can have ammo to
  tease my friends". It brings nothingsmyfault's cited case file into the post-game window, for
  anyone in the game. It adds short moments about friends during the game, copied with one
  shortcut and never posted. The first recording in LeagueasyMode-recordings is a Practice Tool
  game cancelled at 0:00, so the client's post-game answers are still unseen; one real game
  recorded to the end comes first. The plan waits for the owner's approval and decisions.
- The first automatic update on the Mac stopped at "the app's folder cannot be written": build 89
  ran from the read-only copy macOS makes of a downloaded app opened where it was unzipped (App
  Translocation). Such an app now installs its update into Applications instead, from where the
  update runs without the "downloaded" mark.
- Each enemy's ultimate rank on their row ("R2", "no R"). The owner asked whether the game gives
  the enemies' ultimates: it does not, neither cast nor cooldown, but their level gives the rank,
  which a marked ultimate's timer already used. The timer and the row now take one rule, which
  also fixes the timer for the four champions whose ultimate is learned at level 1.
- Click to mark spells. The owner: "add the clickable spell icons as an option ... and leave the
  shortcuts as well". With the setting on, each enemy's row has Flash, other-spell and R buttons
  that mark in one click; the app takes the mouse only while the pointer is over one, and never
  the keyboard. Marking by itself, which the owner would prefer, waits on the data: the game's
  local API gives no enemy's spell casts, and the status page's feed lists any event kind no
  estimator reads, which is where one would first show.
- Off the Rift, the estimates set for the Rift are hidden too: unspent gold, level timing, backs
  and the win chance assumed Summoner's Rift's starting gold, income and fountain, and ARAM starts
  richer and higher. The owner: "yes hide them in aram until tuned". They come back for ARAM once
  its recorded games, which are sent by themselves, score them.
- The app has an icon: a gold scope over a faint minimap, on a dark blue body, drawn here with no
  game's artwork. Asked for by the owner; before, Finder and the Dock showed macOS's blank app.
- Updates install themselves. The owner asked whether the app could pull updates down by itself:
  it now checks for a new build of main at every start and every hour, and installs it without
  asking once no game window of League's is on screen ("Install updates automatically", on unless
  turned off). Restarting the app in a game would blank the overlay, so it waits. A release
  without the zipped app, as the repository's old v1.0.0, is no longer offered: it led to an
  empty page.
- Phase 10.6: builds that come to the app. Each round of testing took a merge, a new link, a
  download, an unzip and "Open Anyway". With the owner's approval ("Auto-published builds"), each
  push to main whose checks pass is now published as a prerelease, `build-<run number>`, and the
  app checks for one at every start: "Install update" downloads it, checks its SHA-256 and
  signature, replaces the app and starts it again. Full releases stay the owner's tags.
- Phase 10.5 and 10.4: off the Rift, and How to use. The owner's ARAM Mayhem game showed the
  Rift's timers for a map that has none; on any map but Summoner's Rift, the engine now leaves out
  the dragon, objectives, jungle, turrets per lane, positions and the minimap layer, and keeps the
  enemies, the fight and the win chance. The owner asked how anyone learns the shortcuts: "How to
  use…" in the menu, opened once by itself on the first start, lists each shortcut in Mac and
  Windows-keyboard names, what each widget means and what to do when the mouse or keyboard acts
  up; a test fails when the app registers a key the page does not list.
- Phase 10.3: "Report a problem…". Each problem after the first tests took rounds of describing,
  screenshots and guesses; the owner asked for "a snap shot way to upload issues for you easily".
  The menu item, or ⌃⌥⌘R in a game, has the engine write a report (the app's menu lines, the status
  page's report, the end of the engine's log and the last run's, the game so far, anonymized, with
  names and the home folder scrubbed) and send it to the games' repository at once. An engine that
  stops is started again, at most five times in ten minutes, so "Engine: stopped (exit 1)" no
  longer leaves the overlay empty until the app is opened again.
- Phase 10.1 and 10.2: each build is told apart and the engine's log is kept. Every build was
  "0.1.0", and the engine's output went nowhere when the app was opened from Finder, so neither
  "which build was that" nor "why exit 1" had an answer. The menu now names the build ("0.1.0
  (build 62, b0d63a8)"), the engine, its status page and crash reports carry it, and the engine's
  output goes to `~/Library/Logs/LeagueasyMode/engine.log`, the last three runs kept.
- The overlay can no longer hold the mouse. On the first try on a Mac the overlay showed nothing,
  and the owner, trying to make it work, turned "Let clicks through" off and "Edit layout" on:
  either makes the overlay's invisible full-screen layer catch every click, and with nothing
  drawn there was no sign of it and no way out short of stopping the app, which cost a game.
  "Let clicks through" is removed, since nothing outside edit mode needs the overlay to take
  clicks. Edit mode tints the overlay, ends on Escape, on ⌃⌥⌘L or after two minutes, and ends when
  the overlay is hidden. The menu now says whether the overlay page loaded in the overlay's
  window, and why not when it did not, and the app's Info.plist allows its web view to load the
  page from 127.0.0.1 over plain HTTP, in case App Transport Security stopped it.
- The second try showed the overlay over League (windowed, 1920 × 925; "Overlay: page loaded"),
  but League's keys did nothing until the overlay was hidden and shown again with ⌃⌥⌘L, without
  edit mode having been used. So the overlay held the keyboard by a path not yet known. It now
  hands the keyboard back by itself whenever it finds itself key outside edit mode (hiding and
  showing itself, as the owner's ⌃⌥⌘L did), and on leaving edit mode, and the menu counts it.
- Enemies in sight keep their likely place off the minimap. The owner, on the first try over a
  game: "dont show the potential character circle if they are already on the map (aka we have
  vision of htem)". The game's API gives no vision, and the owner ruled out reading the screen
  ("i just dont thin screen recording and camera vision is allowed"), so, on the owner's idea, an
  enemy counts as seen when their creep score, items or level change while alive, which League's
  scoreboard is taken to show only in sight, or when a champion kill with your team puts them in
  sight. For 3 seconds after (`positions.seen_for_seconds` in `tuning.json`) their card says so
  and the minimap draws no circle for them. Whether the scoreboard hides those numbers in the fog
  is unconfirmed until a recording shows it.
- The engine no longer stops on an error. In an ARAM game the overlay showed nothing, and after
  League's client was closed the menu read "Engine: stopped (exit 1)": the engine had stopped on
  an error, and the app keeps none of the engine's output, so nothing said which. The same game
  and a client that disappears, run here, did not stop it. Now an error in one answer costs that
  answer, an error in recording or loading a game's data starts that job again, and every error is
  counted on the status page and written once as a crash report that names the code but not the
  game, which goes to the games' repository with the games. A recording a stop left open is
  finished when the engine starts again, so it is sent too: the ARAM game was likely one.
- Games are sent by themselves. The owner, asked how recordings would reach the cloud: "can you do
  option two and have it automatically push to github? i want it automated if possible", and,
  asked where, a new private repository. `leagueasymode run` now sends every finished recording,
  anonymized and never otherwise, to `NickHarder/LeagueasyMode-recordings` when it starts and
  after each game, once a GitHub token limited to that repository is in the Keychain; the status
  page shows how it went and has "Send games now". The repository could not be created from here
  (GitHub refused the integration), so the owner creates it. The button is on the status page
  rather than the menu, so as not to collide with the menu's rework in pull request #50.
- Phase 10 planned in [plans/phase-10-field-testing.md](plans/phase-10-field-testing.md): a
  review of the first evening of tests on the owner's Mac, and what takes the owner out of the
  loop. The owner: "can you do a review and try to figure out some next steps and QoL improvements
  rather then having this back and forth constantly".

## 2026-10-09

- Phase 9.4, early leads in lane: the player lookups now also read the timelines of each player's
  newest five games, and each row adds their usual creep score and gold at 10:00 in this game's
  position ("10:00 76 CS 3.4k"). Until 10:00 the You panel names the enemy in your role with the
  same numbers, beside your own creep score a minute times ten. The owner, asked about the extra
  requests: "I am fine with this if the free developer key can handle this". No developer key is
  used, the client asks with its own session, and the most a game asks, about 70 requests one at a
  time a quarter of a second apart, would fit even a developer key's limits. While the app records
  too, a shared answer is now forgotten once the engine and the recorder have both had it, so the
  timelines do not pile up. How many games are read is `lookups.laner_games_read` in
  `tuning.json`; 0 reads none.
- Tuning: every hand-set threshold can be changed in one file, `tuning.json` in the
  application's directory, which names only what it changes. The callouts, the suggestions, the
  intel, the player lookups, the jungle path, the positions, and the estimators' priors and season
  numbers (experience, dragon, backs, gold, contests, build path, the You panel) each read their
  rules from a model whose defaults are the values they had; `leagueasymode tuning` prints them all and `--write`
  writes them to the file to edit. The engine reads it when it starts, the scoring after a game
  uses the same values, and the status page says what the file changed or why it could not be
  read. The owner: "we will tweak as needed. make sure there is an easy way to update them".
- Every plan approved: the owner, asked about the plan documents, answered "approved". The plan
  v2 and the plans of phases 2 and 4 to 9 are recorded as approved (`make docs-approve`), as
  phase 3's was on 2026-10-08.
- Data Dragon, checked against the real files (reachable from this environment since the
  owner's allowance): patch 16.20.1's champions, items and summoner spells all parse as the
  hand-written test files assumed. One gap is Data Dragon's own: since 16.5.1 it gives every
  champion an attack damage growth of 0, while the game's data still has it (Ahri's 3 a level, by
  CommunityDragon's copy of the game's files), so enemies' attack damage ran 50 to 80 low at
  level 18. A patch without any growth now takes it from the newest older patch that has it
  (16.4.1), found by halving the older patches, kept on disk, and named on the status page.
- Phase 9.7, the 4:00 habit in the positions: from 3:00 to 5:00, estimator 7 weighs each half of
  the map by a jungler's share of past games there at 4:00 (9.2's counts, a game added to each
  half), so where the enemy jungler likely is after their first clear, the "missing" callouts and
  the minimap lean the way they usually go. Scoring weighs it the same way, so the positions'
  scores say whether it helps.
- Phase 9.6, scouting scored: the scoring harness rebuilds the players' records from the client's
  recorded answers, with the same code the engine's lookups use, decodes the jungle path with
  the usual starts as the engine does, and scores each jungler's habits against where the game's
  own timeline puts them: "jungle start (habit)" and "jungle at 4:00 (habit)", kept in the
  accuracy history with every other score. Whether a habit predicts a game is the question the
  first recordings answer.
- Phase 9.5, the usual start in the jungle path: estimator 8 weighs a jungler's first camp, when
  finished by 2:00, by their share of past starts on its side of their jungle (9.1's counts, a
  game added on each side), where one burst of creep score at 1:42 could not tell the two buffs
  apart; an overlay started later does not take its first camp seen for a start. An even record
  weighs nothing. A red-side clear and its blue-side mirror fit the bursts about as well, so a
  habit can turn the whole early path, as it should. Post-game scoring runs without it for now.
- Phase 9.3, champion pools: from the match history the engine already reads, how many
  champions a player's recent games were on, and whether this game's is their main (more games
  than any other, at least three) or they are a one-trick on it (at least 70% of at least eight).
  The row says "3 on champ (main)" or "14 on champ (one-trick)", and an enemy one-trick is called
  out before the camps spawn. No new request.
- Phase 9.2, where the enemy jungler is at 4:00: the timelines 9.1 reads also say which half of
  the map a likely jungler was on at 4:00, once a first clear is done, named for the buff of
  theirs in it, or mid. Their row adds "4:00 bot 3/4", turned into top or bot for their team this
  game, and a callout from 2:45 says "Vi is usually bot side at 4:00 (3 of 4)". No new request:
  the same timelines.
- Phase 9.1, where the enemy jungler starts: for a likely jungler, the engine reads the timelines
  of up to five of their recent jungle games through the League client. In each, it finds which
  side of their own jungle they were on at 2:00, blue buff's or red buff's. Their row says
  "starts red (top) 3/4", with the half of the map that side is for their team this game, and a
  callout before the camps spawn says "Vi usually starts red, top side (3 of 4)". The recorder
  keeps each timeline read, so the first recording confirms the shape. Scoring now finds this
  game's own timeline and details by the game's id, which a past game's timeline in the same
  recording would otherwise have stood in for. Phase 9's plan, a draft: scouting from the players'
  past games, which needs neither the Mac nor recordings ("what are we waiting on? we cant
  proceed without manula tests?").
- Phase 8.6, Swift 6: the macOS app moves to Swift 6's language mode (tools version 6.0). CI's
  build showed 16 concurrency warnings in two files; each is fixed at its cause: the app delegate
  runs on the main actor, as AppKit does; the hot keys' actions run there through
  `MainActor.assumeIsolated` (Carbon delivers them on the main thread); the engine's output is cut
  into lines behind a lock and handed to the main actor; the update check awaits `URLSession` in
  a main-actor task. Phase 8 is built.
- Phase 8.5, structures (2.6, left out of phase 2): each side's turrets down per lane and the
  inhibitors they open, from the feed's turret names, which the gold, the clues and the post-game
  window already read; the strip shows "Enemy turrets bot 3, inhib open", and an inhibitor
  opening is called out once. Built without waiting for the first recordings, which confirm the
  names for all four at once; the owner asked why the rest should wait for a test ("we cant
  proceed without manula tests?").
- Phase 8.4, spoken callouts: a ninth switch in the settings, "Speak callouts", off unless turned
  on; with it on, the overlay hands each new callout to the macOS app as it shows, and the app
  speaks it once in macOS's voice (a browser speaks it itself). The plan's "Callouts: short
  facts, with optional voice".
- Phase 8.3, moving the widgets: "Edit layout" in the macOS app's menu makes the overlay take
  clicks and outlines and names each movable widget (the objective strip, the callouts, the enemy
  strip, the You panel; the minimap layer stays over League's); a dragged widget stays where it is
  dropped. The engine keeps the places in `layout.json`, as shares of the overlay's size, and
  sends them with every state; "Reset layout" puts every widget back. The plan's "You move the
  widgets around after switching on edit mode from the menu bar".
- Phase 8.2, League's screen and window: the macOS app finds League's game window in the window
  server's list every two seconds (its owner's name and bounds, no permission) and covers the
  screen it fills, or the window below its title bar when windowed, so the minimap layer lines up
  there too; with no game window, the main screen as before. The menu says what it found. Moved
  up from fourth in phase 8's plan for the owner's test tonight.
- Phase 8.1, status and the report after a test: "Status…" in the macOS app opens `/status.html`,
  what the engine sees part by part (the game's API, the League client, patch stats, player
  lookups, the recording, the match timeline, the scoring, League's settings, the models), each
  OK, Waiting, Problem or Off with why; the feed's event names, marking those no estimator reads;
  and the fields of the game's answer that could not be read. "Copy report" copies it as text
  without any player's name. Phase 8's plan, a draft: after the approved plan's seven phases, the
  status page first, for the owner's test that evening ("keep building, whats next after phase
  7. i might do a test later tonight"), then what v2's picture still promises.
- Phase 7.3, releases and updates: a tag `v<version>` (the version in `pyproject.toml`) builds
  the app, checks it as CI does, and publishes a GitHub release with the zip and its SHA-256
  (`.github/workflows/release.yml`). The bundled app asks GitHub for the latest release at most
  once a day and, when it is newer, offers its page in the menu; "Check for updates daily" turns
  that off, as the plan proposed. "Open at login" uses `SMAppService`. The rules (`ReleaseVersion`,
  `UpdateCheck`, `LoginItemState` in `OverlayCore`) have unit tests. Phase 7 is built, unsigned.
- Phase 7.2, the app bundle: `overlay/macos/scripts/build_app.sh` builds `LeagueasyMode.app`
  with the engine inside (its wheel, the versions `uv.lock` pins, the Python version, and a copy
  of uv in `Contents/Helpers`), signs it ad hoc and zips it. The app runs the engine it carries
  with `uv tool run`, or a clone's when `LEAGUEASYMODE_REPOSITORY` is set (`BundledEngine` and
  `EngineCommand.choose` in `OverlayCore`, with unit tests). CI's new `macos-app` job builds it,
  starts its engine from an empty home folder as the app does, fetches every page, and keeps the
  zip with the run, so a pull request's build can be tried on a Mac without a clone. Unsigned, as
  the owner chose; the reference on the macOS app says how to open it the first time.
- The tests keep the application's files in each test's own folder (`tests/conftest.py`): the
  accuracy history, the last game, the model weights and now the preferences, which some tests
  wrote to the home folder before (#31).
- Phase 7.1, settings: a settings page (`/settings.html`, the macOS app's "Settings…") with a
  switch for each part of the overlay, saved at once through `PUT /preferences` (only with the
  app's header) into `preferences.json`, and sent with the overlay's state so the change shows at
  once. An installed app reads the engine's settings from `settings.env` in the application's
  directory. The Swift `PostGameWindow` became `EnginePage`, for both pages.
- Phase 7's plan, a draft: settings, the app bundle and releases, unsigned as the owner chose on
  2026-10-09 ("keep building phase 7, skip signing for now"). Phase 6's pull requests (#26 to
  #29) are merged.
- Phase 6.4, the post-game window: `/summary.html` shows the last game reconstructed, the win
  chance and the gold lead (estimated against the timeline) as charts with a crosshair, keyboard
  readout and table, the swings and moments, and each estimator's score against its last ten
  games with a sparkline; light or dark, its colors checked for colorblindness and contrast. The
  macOS app's menu gains "Last game…", which opens it in the default browser. Phase 6 is built.
- Phase 6.3, the game reconstructed: after each game `leagueasymode run` records, its summary
  (result, win chance and gold lead each minute, estimated and true, the feed's moments from your
  side, the three biggest swings with what happened, every score) is written to `last-game.json`;
  the overlay's server serves it at `/summary`, and the accuracy history at `/history`. The tests'
  recorded-game builders moved to `tests/recorded_games.py`, and can carry feed events.
- Phase 6.2, thresholds in CI: a test scores every anonymized recording in
  `tests/fixtures/recorded-games/` against `tests/accuracy_thresholds.json` (a share must reach its threshold, an error stay under
  it), another that only anonymized copies are there, and another that every threshold names an
  estimator the harness scores (the harness now lists them, `ESTIMATOR_NAMES`, checked against
  its own source). `leagueasymode thresholds <recordings> --write` proposes each estimator's
  average less a standard deviation from 20 games and only ever tightens the file. Empty until
  the first recordings.
- Phase 6.1, the accuracy history: every game `leagueasymode run` records is scored once its
  timeline has come (the recorder now hands each closed recording on), and `score --keep` scores
  one by hand; each game's scores are a line of `accuracy-history.jsonl`, never naming a player.
  `leagueasymode history` prints each estimator's last game, its average over the last ten
  weighed by samples, and its trend. The CLI's commands are now a table.
- Phase 6's plan, a draft for the owner: the accuracy history, thresholds in CI, the game
  reconstructed and the post-game window, with two proposals where the owner decides. Phase 5's
  pull requests (#21 to #25) are merged.
- Phase 5.5, the refit: `leagueasymode fit <recordings> [--write]` refits the win chance's weights
  on every minute of every recorded game with its result, and the fights' steepness on every
  fight of the timelines, by a logistic regression pulled toward the hand-set weights (Newton's
  method, in plain Python: no new dependency). It needs 20 games for each; each fit is checked
  on games held out in ten folds and kept only when it scores better than the hand-set weights.
  The weights kept go to `model-weights.json`, which `leagueasymode run` reads at its start. The
  harness now hands out each game's samples (`win_samples`, `fight_samples`), and one logistic
  function serves every model.

## 2026-10-08

- Phase 5.4, the You panel (estimator 13): which of armor, magic resist and health buys the most
  effective health per hundred gold against the enemy's damage mix, from your exact stats and the
  patch's basic items' prices; how long you have held 1,300 gold or more alive; and your creep
  score a minute against your recent games, for which the match history's minions and monsters
  and each game's length are now read. A panel on the left shows them.
- Phase 5.3, objective contests (estimator 11): for Dragon, the Elder and Baron up or within 0:30,
  the monster's 2026 health (patch 26.1's notes, unconfirmed) less a Smite over your living
  team's damage through its resistances, against each enemy's chance to reach the pit first,
  from the position filter's chances over the map (now exposed for this) or their respawn. The
  objective strip shows it; the harness scores it on your team's takes against whether the other
  team fought at the pit.
- Phase 5.2, fights (estimator 10): an even fight now, every living player at full health. Each
  player's damage a second, physical and magic, from their combat stats and Riot's rating of
  the champion's damage (Data Dragon's `info`, now read), and their effective health against
  the other team's mix; by Lanchester's square law the side with more damage times health wins,
  the chance a logistic of the ratio's logarithm. The enemy strip's header shows it with the
  enemy's damage mix; the harness scores it on the timeline's fights (kills close in time and
  place), against the team that lost fewer. The per-player combat stats helper moved into
  `combat_stats.py` for the fights and the harness to share.
- Phase 5.1, win chance (estimator 12): a logistic model over the gold lead as a share of the
  gold earned, levels, turrets, inhibitors, dragons, the soul, the Baron and Elder buffs, players
  alive and the side, with hand-set weights (a 2.5k lead at 15:00 wins about 3 in 4, as seasons 7
  to 10 did). The gold lead is an estimate with a band, so the chance is averaged over it. The
  enemy strip's header shows it with its two biggest reasons; the harness scores it against each
  game's result by its Brier score. Refit on recordings comes in 5.5.
- Phase 5's plan, a draft for the owner: win chance, fights, objective contests and the You panel,
  hand-set first and refit on recorded games, with four proposals where the owner decides. Phase
  4's pull requests (#17 to #20) are merged.
- Phase 4.6, the minimap layer: `leagueasymode run` reads League's own settings (`game.cfg`) for
  the minimap's scale and side, and draws there each enemy's likeliest region, the camps down and
  the enemy control wards. Regions, camps and wards now carry their place on the map. Its size
  against League's minimap is a first guess for the owner to check on the Mac. Phase 4 is built.
- Phase 4.5, control wards (estimator 9): a player's control ward count dropping while alive is a
  placement, placed where the position estimate likely has them then; one per player at a time,
  shown up to five minutes. The strip lists the enemies' latest. Scored against the timeline's
  placements, which record when but not where.
- Phase 4.4, the jungle path (estimator 8): each jungler's creep score bursts decoded into the
  camps that fit them (camp spawns and respawns, travel along the map, clear times), the likeliest
  path wasting the least time and staying in their own jungle. The respawn rule needs the whole
  path, so the decoding is a beam search rather than plain Viterbi. The enemy jungler's row shows
  their path and next camp; the strip shows the camps down and when each is back (dead camp
  timers, as the open policy allows). Scored by how far the timeline puts the jungler from each
  decoded camp.
- Phase 4.3, positions (estimator 7): where each player likely is, a chance for each of the
  map's points spread from their latest clue at their move speed and weighed by their role's
  habits. The plan named a particle filter; over 81 points the exact histogram filter does the
  same work without sampling noise, and its tests are exact. Each enemy unseen for 0:10 shows
  their likeliest region; the enemy unseen and away who could reach your lane soonest is called
  out as missing, at most once every 30 seconds. Scored against the timeline's positions.
- Phase 4.2, clues to positions: the moments the feed or the scoreboard pins a player's place
  (an objective's takers at it, a turret's victim at it, a respawn or trip to base in base,
  creep score in a lane or the jungle), each on the map. Each enemy's row shows the latest. The
  lookup of a player by the feed's name moved onto the game's snapshot, shared by gold and clues.
- Phase 4's plan, a draft for the owner: the map, the clues, positions (a particle filter), the
  jungle path, control wards and the minimap layer, with three proposals where the owner decides.
  Built on its best guesses meanwhile, as the owner asked.
- Phase 4.1, the map: a hand-built walkable graph of Summoner's Rift, the blue half written down
  and the red half its turn about the center, with shortest walks between any two points. Backs
  now take their way home from it, instead of a guessed distance per role. The scoring harness
  measures how far the timeline's positions lie from its paths.
- Phase 3.8, the build path (estimator 5): each player's likely next finished item, from the
  components they hold toward it, what they built on the champion in their recent games (the
  match history now keeps each game's items), and their champion's class (Data Dragon's tags);
  what is left to pay, the chance they hold it now, and when they will. An enemy who becomes
  likely to afford it is called out. Scored against the next finished item the timeline shows them
  buy. Phase 3 is built.
- Phase 3.7, backs (estimator 6): a purchase made alive is a trip to base, since buying needs the
  fountain (not the start's, a death's, or one just after respawning). Each enemy's row says when
  they went back and when they return, a walk from the fountain at their move speed; the enemy
  jungler's trips are called out, since the map rarely shows them. Scored against the timeline's
  purchases both ways.
- Phase 3.6, hidden experience (estimator 4): every player's experience, how far they are to
  their next level and when they reach 6, 11 and 16. Each level-up seen pins it; between them it
  grows at the player's own measured rate while they are alive, a prior by role until a level-up
  is seen. An enemy within 1:30 of a power level shows it on their row, and one sure to be within
  0:20 is called out. Scored against the timeline's experience for every player.
- Phase 3.5, hidden gold (estimator 3): each player's earned and unspent gold, exact for you and
  estimated with a band for the others. An income model with this season's numbers (patch 26.16's
  passive and minion gold, 25.9's bounties by level; the unconfirmed ones marked) is corrected by
  what the inventory proves: its cost is a floor, and the end of a shopping trip is weighed
  against the model as a Kalman filter weighs a measurement. Gold per creep is tuned live on your
  own exact gold, since it is the same for every laner and every jungler. The scoring harness
  scores it against the timeline's gold for every player but you, band included. The chance of
  affording the next item is worked out but shown with 3.8, which predicts the item.
- Phase 3.4, the scoring harness: `leagueasymode score <recording>` scores the role estimator (its
  positions hidden, against the game's own or its details') and the combat stats estimate (against
  the exact stats the game gives for the player on this machine) on a recorded game. The thresholds
  CI will hold them to wait for the first batch of recordings.
- The owner asked for the work to go on without waiting for merges: each slice gets its pull
  request into `main` as it is ready. Recorded in the handoff's settled points.
- Phase 3.3, suggestions: callouts that name an action when the facts line up (an objective in a
  numbers window, their jungler dead, a Flash or ultimate just marked, a Baron or Elder buff just
  taken), worded on a best guess for the owner to tune, text only. The callouts' docstring no
  longer says the overlay never instructs, since the owner's policy now allows it.
- Phase 3.2, marked cooldowns: ⌃⌥ and a digit picks an enemy in role order, then ⌃⌥ F, D or R
  marks their Flash, other summoner spell or ultimate; the engine times it from the patch's
  cooldowns, the enemy's level and their items' haste, shows it on their row and calls it out when
  it is back. A patch's Data Dragon files are now `championFull.json`, `item.json` and
  `summoner.json`. The macOS app's hot keys each check that a press is their own; before, with more
  than one, any press ran the first handler's action.
- The owner lifted the ask-before-push rule for this project: pushes and pull requests are free,
  deletions on GitHub and force pushes are not. Recorded in `AGENTS.md`, rule 1.
- Phase 3.1, loading-screen intel: each player's rank, recent record, streak, games on their
  champion and whether they are off-role, from the League client's own lookups, never a developer
  key. Each player is asked about once, one request at a time; the recorder keeps the answers to
  confirm their shapes, and shares them with the engine so the client is not asked twice. The
  replay now serves a recorded path with its query.
- Phase 3's plan approved by the owner, with their answers: the hotkey scheme as proposed,
  suggestions worded by best guess to iterate on, and other players' stats looked up through the
  League client's own session rather than a developer key, to keep clear of rate limits.
- Phase 3 planned in [plans/phase-3-economy-and-open-policy.md](plans/phase-3-economy-and-open-policy.md):
  the hidden economy from the approved plan, plus what the owner's open policy adds (loading-screen
  intel, cooldowns the player marks, suggestions), with the three that help from the first game
  proposed first.
- Pull requests #2, #3 and #4 merged; #3 and #4 went into the branches they were stacked on, so
  pull request #5 brings `feat/exact-facts`, which holds all of them, into `main`.
- The owner's answers: `truststore` stays; Data Dragon may be allowed in this environment's network
  settings; and the plan's decision 4, what may show during a game, is "everything": anything that
  can be calculated, estimated, derived, inferred or interpolated, where it is useful. Enemy
  ultimate and summoner spell timers and instructions to the player are no longer ruled out.
- This season's timers and phase 2.8 pushed and opened as pull request #4, stacked on #3.
- Phase 2.8, estimator 2: each player's combat stats, exact for the player on this machine and
  estimated for the others from their champion, level and items. The owner chose where champion
  base stats come from: Riot's Data Dragon, fetched by the engine once a patch and kept on disk.
  It is the overlay's one request beyond the Mac, said so in the README, and can be turned off.
  The engine now loads the patch's data at every game's start, so a patch day needs no restart.
- This season's spawn times confirmed by the owner: Voidgrubs 8:00, Herald 15:00, Baron 20:00, no
  longer marked "~". The Voidgrubs now leave at 14:45 and an untaken Herald at 19:45, 15 seconds
  before the next monster, as in past seasons; the browser test that showed the Herald up at 23:15
  now shows Baron up instead.
- Phase 2 pushed and opened as pull request #3, stacked on #2 so that its diff shows phase 2 alone.
- Phase 2 stands built but for structures, left out because League's own scoreboard shows tower
  counts and the lane naming is unconfirmed, and combat stats, which wait on the owner's choice of
  a source for champion base stats. The handoff and the phase 2 plan say where each slice is.
- Phase 2.7, estimator 1: each player's role where the queue gives none, by the assignment of
  least cost over Smite, the support item, summoner spells and CS rank, with a per-player
  confidence. A team-wide margin first made the only Smite user a "guess" when top and mid could
  swap; each player now has their own margin.
- Phases 2.4 and 2.5: the patch's item catalog, from the League client or from a replay that now
  serves the recorded client resources too; each player's item gold and finished items, each
  team's item gold, and a callout when an enemy finishes an item. Items already owned when the
  catalog arrives are not called out, which the first browser run showed was happening.
- Phase 2.3, callouts: short notices when an enemy reaches 6, 11 or 16, a numbers window opens,
  or an objective comes within a minute, each once per game and shown for six game seconds. They
  state facts; the policy keeps instructions out.
- Phase 2.2: each player's card (side, role, level, respawn) and the numbers window, shown as a
  pill at the head of the strip and an enemy strip on the right. The strip is now centered across
  the whole width, where before it was held to half the screen and wrapped its pills.
- Phase 2.1, the objective strip: Baron, Herald and Voidgrubs timers, each team's Baron and Elder
  buff, and inhibitors down, beside the dragon. This season's spawn times are provisional and
  marked so. Also fixed: shutting the server down waited up to 15 seconds for each page still
  listening; the streams now end at once.
- Phase 2's slices planned in [plans/phase-2-exact-facts.md](plans/phase-2-exact-facts.md), on
  `feat/exact-facts`, stacked on pull request #2 while it waits for review.
- Pushed and opened as pull request #2. CI's first run is green on all 10 jobs: the Swift app
  compiled on macOS 15 and its 9 unit tests passed, and the overlay page rendered in Chromium. The
  build's strict-concurrency warnings are noted in `HANDOFF.md` for the move to Swift 6.
- The tracer bullet's macOS side: a menu bar app in Swift (`overlay/macos/`) that starts the engine
  and shows the overlay page in a transparent, click-through window that never takes focus, with a
  ⌃⌥⌘L shortcut and a choice of window level for trying each League display mode. It is written but
  not yet compiled anywhere: this environment has no Swift, so CI's new macOS job is its first
  build. [references/macos-app.md](references/macos-app.md) has the steps for the test on a Mac.
- The tracer bullet's engine side: the dragon and Elder timer, from the game's answer through the
  engine and the local server to the overlay page, tested end to end against a replay and in
  Chromium. `leagueasymode run` and `leagueasymode replay` added;
  [references/engine-and-overlay.md](references/engine-and-overlay.md) describes them.
- Added the recorder (`leagueasymode record`) and anonymized copies (`leagueasymode anonymize`),
  described in [references/recordings.md](references/recordings.md). One change from the plan,
  which said "a standard-library-only recorder": the recorder is the engine's own client code,
  run with `uv run`, because uv sets up its dependencies in the same one command and the recorder
  and the engine then share one tested client of the game's API instead of two.
- Rebuilt from ai-kit v0.11.1 with the Python layer (no evals, demo or MCP layers). The first
  version's Flask HUD, rules and champion files are removed: the approved plan
  ([plans/overlay-and-inference.md](plans/overlay-and-inference.md)) starts the engine over and keeps
  nothing from the old rules by default. Its README is kept word for word as
  [history/first-version-retrospective.md](history/first-version-retrospective.md).
