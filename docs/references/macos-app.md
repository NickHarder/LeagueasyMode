---
type: Reference
title: The macOS overlay app
description: What the menu bar app does, how to run it from a clone, how to build, release and open the app that carries its own engine, its update check, how it opens at login or with League's client, and the steps for the tracer bullet's test on a Mac over League in each display mode.
tags: [macos, overlay, tracer-bullet]
status: draft
generated: { by: claude-code/cloud, at: 2027-01-02T18:48:56Z }
sources:
  - id: build-update
    resource: ../../overlay/macos/Sources/OverlayCore/BuildUpdate.swift
  - id: panel
    resource: ../../overlay/macos/Sources/LeagueasyOverlay/OverlayPanel.swift
  - id: delegate
    resource: ../../overlay/macos/Sources/LeagueasyOverlay/AppDelegate.swift
  - id: hotkey
    resource: ../../overlay/macos/Sources/LeagueasyOverlay/GlobalHotKey.swift
  - id: roast-copy
    resource: ../../overlay/macos/Sources/OverlayCore/RoastCopy.swift
  - id: toast
    resource: ../../overlay/macos/Sources/LeagueasyOverlay/ToastPanel.swift
  - id: levels
    resource: ../../overlay/macos/Sources/LeagueasyOverlay/WindowLevelChoice.swift
  - id: engine-command
    resource: ../../overlay/macos/Sources/OverlayCore/EngineCommand.swift
  - id: process-ending
    resource: ../../overlay/macos/Sources/OverlayCore/ProcessEnding.swift
  - id: cooldown-marking
    resource: ../../overlay/macos/Sources/OverlayCore/CooldownMarking.swift
  - id: bundled-engine
    resource: ../../overlay/macos/Sources/OverlayCore/BundledEngine.swift
  - id: build-app
    resource: ../../overlay/macos/scripts/build_app.sh
  - id: smoke-test
    resource: ../../overlay/macos/scripts/smoke_test_app.sh
  - id: update-check
    resource: ../../overlay/macos/Sources/OverlayCore/UpdateCheck.swift
  - id: login-item
    resource: ../../overlay/macos/Sources/OverlayCore/LoginItemState.swift
  - id: open-with-league
    resource: ../../overlay/macos/Sources/OverlayCore/OpenWithLeague.swift
  - id: open-with-league-look
    resource: ../../overlay/macos/Resources/open_with_league.sh
  - id: open-with-league-try
    resource: ../../overlay/macos/scripts/try_open_with_league.sh
  - id: apple-background-items
    title: Apple, Updating helper executables from earlier versions of macOS
    resource: https://developer.apple.com/documentation/servicemanagement/updating-helper-executables-from-earlier-versions-of-macos
  - id: apple-forums-status
    title: Apple Developer Forums, SMAppService.statusForLegacyPlist() stops working in macOS Sonoma 14.5 beta
    resource: https://developer.apple.com/forums/thread/750685
  - id: game-window
    resource: ../../overlay/macos/Sources/OverlayCore/GameWindow.swift
  - id: layout-editing
    resource: ../../overlay/web/src/layout.ts
  - id: details-key
    resource: ../../overlay/macos/Sources/OverlayCore/DetailsKey.swift
  - id: speech
    resource: ../../overlay/macos/Sources/LeagueasyOverlay/SpeechBridge.swift
  - id: release-workflow
    resource: ../../.github/workflows/release.yml
---

# What it is

A menu bar app (no Dock icon) in Swift, in `overlay/macos/`. It starts the engine, the one the app
bundle carries or else the one in the clone it was built from (`uv run --project <clone>
leagueasymode run`), reads the overlay's address from the line the engine prints, and shows that
page in a window over League:[^panel]

- transparent, borderless, without a shadow, and with every click passing through to the game
  outside edit mode, with no setting to change that;
- never key or main, and its panel does not activate the app, so League keeps the keyboard;
  should it find itself key outside edit mode anyway, as on the first try on a Mac, it hides and
  shows itself at once (at most once a second), which leaves the keyboard to League, and the menu
  counts it ("Keyboard: handed back to the game once");
- on every Space, full-screen ones included, at the "Screen saver" window level by default;
- over the screen League is on, or over League's window below its title bar when it is windowed,
  so the minimap layer lines up there too; over the main screen when no game window is on
  screen.[^game-window] Every two seconds the app looks for League's game window in the window
  server's list, by its owner's name ("League of Legends") and bounds, which need no permission,
  and follows it when it moves, resizes or changes screens. The menu says what it found: "League:
  full screen, 1920 × 1080", "League: windowed, 1280 × 720", or "League: no game window seen".

It needs no macOS permission: no Screen Recording, no Accessibility, no Input Monitoring. The
shortcut ⌃⌥⌘L shows and hides the overlay through Carbon's hot keys, which need none.[^hotkey]
Each hot key checks that a press is its own, since every one hears all of the app's.

**Marking an enemy's spell:** hold ⌃⌥, press 1 to 5 for an enemy by their place in the enemy strip
(on the Rift in role order: 1 top, 2 jungle, 3 mid, 4 bottom, 5 support; in ARAM, where nobody has
a role, the number before their name), then F for their Flash, D for their other summoner spell or R for their
ultimate, within three seconds. Every key carries ⌃⌥, so marking never takes a key League uses, and
the app holds the marking keys only while a game runs, so that outside one they are another app's
again (`MarkHotKeys`). The app posts the mark to the engine's `/marks`, which starts the timer shown
on that enemy's row.[^cooldown-marking]

**Or with a click.** With "Click to mark spells" on in Settings (off unless turned on), each
living enemy's row has three buttons, their Flash and their other summoner spell by their pictures
(their names while a picture is not there) and R, and a press
on one posts the same mark, naming the enemy by the same place in the strip, which the engine
puts on each card (`enemy_slot`). The page tells the app where the buttons are
(`ClickRegions`); the panel looks where the pointer is 30 times a second, takes the mouse only
while it is over a button, and lets every other click through to the game. The panel still never
becomes key, so League keeps the keyboard, and the page's view takes the first click on a panel
that is not key. In edit mode the strip has no buttons, as a press there drags it.
Quitting the app asks the engine to stop; the engine closes the game it is recording first.

**Details on a key:** at a glance the overlay shows what is about to matter: a monster around its
spawn, who is alive beside a lead, what of a base stands open, a buff or an inhibitor's time, the
newest two callouts worth a look (on the Rift a marked spell back and where their jungler goes in
the first minutes), and an enemy only while a spell marked on them runs (the owner: "if it is goign to
take my eyes off fights, it needs to be wort while info", and "remove noise add signal"). With
"Speak callouts" on it also speaks an objective soon, a numbers window and an inhibitor open, which
the strip at the top says on screen. While Tab or Option is held, and only then, it shows the rest, the other callouts included,
the spell buttons of "Click to mark spells" included, so at a glance the overlay takes no click at
all (the owner, 2026-10-29: "thers still too much visual clutter and it messes with my mouse. maybe
extra details onyl show if i hit tab"). The panel looks 20 times a second whether either key is down
(`NSEvent.modifierFlags` for Option, `CGEventSource.keyState` for Tab) and tells the page when that
changes (`DetailsKey`); it only reads the keys' state, and the keys still reach League, so Tab shows
League's scoreboard as well. Whether macOS lets an app read Tab's state without the Input Monitoring
permission is to be seen on the Mac; Option needs none. "Details only while Tab or ⌥ is held" in
Settings, on by default, turns this off.[^details-key] Holding the key also shows the Tab overview
at the left edge of the window, clear of League's own scoreboard, augments and shop in the middle:
your team above the enemy's: on the Rift each player's rank, recent record, games on their champion,
whether they are off-role and their estimated gold, and each lane's lead in it beside your laner; elsewhere how
many of their last games in this mode each player won (the owner,
with Mobalytics' "Player Overview" in mind: "When tabbed we can show the detailed stats"); it is a
fifth movable widget. Callouts that reach into its rows wrap where the room beside it is too narrow
for them, unless that would make them higher than the window; callouts wholly above or below it stay
as wide as their text.

**Moving the widgets:** "Edit layout (Esc to finish)" in the menu makes the overlay take clicks,
tints the whole overlay so that the layer catching them shows even when the page shows nothing,
and outlines each movable widget with its name, an empty one too: the objective strip, the
callouts, the enemy strip and the You panel (the minimap layer stays over League's minimap). Drag
one and drop it; it stays there, kept by the engine in `layout.json` in the application's
directory as shares of the overlay's width and height, so it keeps its place when League's window
changes size. To resize one, drag its bottom right corner, the handle drawn in edit mode (50
pixels out, right and down together, is a fifth bigger), or scroll over it (5 points a step); it
grows and shrinks from the side it is held to, from 60% to 160% of its usual size, its name says
its size ("You panel · 120%"), and the size is kept in `layout.json` beside its place (layout
slice L.1). The same places and sizes can be set exactly, without edit mode, in the Settings
page's Layout section: for each widget an X and a Y slider (a share of League's window from its
usual place) and a size slider, moving the overlay as they slide, and a Reset; under them the
minimap layer's fit, a size beside League's own (50% to 150%) and a nudge of up to a tenth of the
window, for where the layer and League's minimap do not line up. "Reset layout" leaves that fit
as it is (layout slice L.2). Above them, "See-through": an opacity from 40% to 100% for the widgets'
backgrounds and borders, so the game shows through; the text keeps its own (layout slice L.4). A
widget can be turned off: in edit mode the notice at the bottom has a "Hide …" button for each
(it says "Show …" once off, and the widget stays in sight there, faded), and each widget's group in
Settings a "Shown" switch; off, it never shows over the game (layout slice L.5). The plan put the ×
on the widget's own label; the widgets draw their contents anew four times a second, which would
take a button inside them away, so it sits in the notice instead. In edit mode League's own HUD is shaded and
named (score, kill feed, champion bar, chat, ally portraits, and the minimap where the minimap
layer sits); a widget dropped on one, or grown over it, is moved the shortest way off it, and no
widget is left outside the window (the owner: "move them off automatically"; layout slice L.3).
A widget that later grows, or a smaller window, does not put part of one outside either: it is
shown just inside, and the enemy strip above the minimap layer, while the kept place stays as it is
([the engine and the overlay page](engine-and-overlay.md), "The widgets").
The regions are shares of the window, a first guess at League's HUD at its default size, to be
checked on the Mac. The enemy strip's usual place moved below the kill feed, which it covered. Escape, ⌃⌥⌘L, the menu item again, hiding the overlay, or two minutes end it, and
every click goes to the game again; "Reset layout", in the menu or on the notice at the bottom of
the overlay while editing, puts every widget back in its usual place and size.[^layout-editing]

**Spoken callouts:** with "Speak callouts" turned on in the settings (it is off until then),
the overlay page hands each new callout to the app as it shows, and the app speaks it once in
macOS's own voice (`AVSpeechSynthesizer`, the system's default voice).[^speech] In a browser, as
against a replay, the browser's own speech speaks it instead.

**Which build, and the engine's log.** The menu's first line names the build: "LeagueasyMode
0.1.0 (build 62, b0d63a8)", its version, CI's run number and the commit (`BuildInfo`; "from source"
under `swift run`). The app hands the same words to the engine in `LEAGUEASYMODE_BUILD`, so the
status page, its report and each crash report name the build too. The engine's output, which an app
opened from Finder has nowhere to show, goes to `~/Library/Logs/LeagueasyMode/engine.log`, a new
one each start with the last three runs' kept (`EngineLog`); "Open engine log" in the menu opens
it.

**Report a problem, and an engine that stops.** "Report a problem…" in the menu asks for an
optional note and has the engine make a report: the app's own menu lines (the build, the engine,
the overlay page, League's window, the keyboard, the window level, macOS's version), the status
page's report, the end of this run's and the last run's engine log, the crash reports' names and
the game so far, anonymized, with every player's name and the home folder taken out. The engine
writes it to `reports/` beside the recordings and sends it to the games' repository at once
(`recordings.md`). ⌃⌥⌘R pressed twice within five seconds sends one without a note, from inside a
game: the first press only asks, in a toast, so that a slip of the hand sends nothing
(`ReportKeyPresses`). The menu and a toast then say "Report: made at 21:40, being sent", or why it
could not be made (`ProblemReportRequest`; `problem_report.py`).

An engine that stops is started again, with a new log: after 3, 6, 12, 24 and 48 seconds, at most
five times in ten minutes, and after those every five minutes, when the menu says "Engine: stopped
(exit 1) after repeated restarts; trying again in 5 minutes". While no engine runs the menu also has
"Start engine", which does not wait. An engine that has not announced its address after ten minutes
is asked to stop, ended if it still runs 15 seconds later, and started again the same way; its
first start downloads its dependencies, so it is given that long (`EngineRestartPolicy`). What the
app starts is uv, and the engine is uv's child, so the two are ended together
(`ProcessEnding`).[^process-ending] Quitting the app, from its menu or with SIGTERM as a shutdown
does, asks the engine to stop.

**Copying the roast.** After a game, ⌃⌥C puts the closing line the post-game window shows on the
clipboard, for the player to paste in chat themselves; the app never sends anything to chat.
Pressed again within five seconds of the press before, it copies the next take, then the one
after (`CopyPresses`). The engine gives the line (`/closing-line`, from the last case the window
showed, the whole team at Salty before it shows one). During a game it copies the newest moment
about a friend (phase 11.6) or team call (11.9) instead, and pressed again the one before; with
none yet, it says there is nothing to copy. A toast near the top of League's window says what was copied
("Copied: …", the line cut at 60 characters) or why nothing was. The toast is a borderless panel
that does not activate the app and lets every click through, so it never takes the mouse or the
keyboard from League, and it is shown no lower than the overlay, above League's window in borderless
too (`ToastPanel`).

The menu shows whether the engine runs and whether the overlay page loaded in the overlay's window
("Overlay: page loaded", or "Overlay: the page did not load (…)" with the web view's reason; a page
whose process stops is loaded again), and the window loads nothing but the engine's announced
address on this Mac (`OverlayNavigation`). The menu also toggles the overlay, and picks the window
level, since which level stays above League depends on how League draws:[^levels] Floating, Status
bar, Screen saver, and Above a captured display (one above the level a game that captures the
display draws at). Whatever the choice, when League raises its game window above ordinary windows,
as borderless can, the overlay goes one level above it, and the status page says so ("raised above
League's window"); a large League window above layer 0 counts as the game, a small one does not (the
owner, 2026-10-29, in borderless: the overlay was "behind the game almost"). "How to use…" opens the
shortcuts, in Mac and Windows-keyboard names (⌃⌥⌘L is Ctrl + Alt + Windows + L), what each widget
and minimap mark means, the menu, and what to do when the mouse or keyboard acts up; the app opens
it by itself once, the first time the engine is up. "Last game…" opens the post-game window,
"Settings…" the settings page and "Status…" what the engine sees, in the default browser, normal
windows rather than the click-through overlay: the engine's pages `how-to-use.html`, `summary.html`,
`settings.html` and `status.html` beside the overlay's (`EnginePage` in `OverlayCore` builds their
addresses); each waits until the engine has announced its address. After a game the overlay's roast
card hands the app a line the player clicked (`PickedRoastLine`), which the app copies with the same
toast as ⌃⌥C. A test checks that each key the app registers is on the How to use page
(`tests/test_how_to_use_page.py`).

`OverlayCore` holds what the app decides without AppKit (which engine to run, its command and
search path,[^engine-command] reading its output, finding the bundled engine or the clone) and has
unit tests; CI builds the app and runs them on a
macOS runner. The app is in Swift 6's language mode, which checks concurrency in full: AppKit's
side of the app runs on the main actor, the engine's output is read off it behind a lock, and a
call that could race does not compile.

# Run it from a clone

Needs the Xcode 16 command line tools or later (`xcode-select --install`), for Swift 6, and uv.

```bash
git clone https://github.com/NickHarder/LeagueasyMode.git && cd LeagueasyMode
cd overlay/macos && swift run LeagueasyOverlay
```

The engine's log appears in the same terminal. If the app cannot find the clone, set
`LEAGUEASYMODE_REPOSITORY` to its path.

# The app without a clone

`overlay/macos/scripts/build_app.sh` builds `LeagueasyMode.app` on a Mac with the Xcode command
line tools and uv, and zips it as `LeagueasyMode-<version>.zip`, into `dist/` unless given another
directory.[^build-app] CI builds it for every pull request (job `macos-app`) and tries it from an
empty home folder:[^smoke-test] it starts the engine as the app would and fetches each of its pages,
then starts the app itself, which must start its engine, load the overlay page in its own window, quit
when asked and leave no engine running. The engine's log says whether the window loaded the page: who
asked for the page's script is in it. The script can be run on a Mac beside the player's own running
app, whose engine and log it leaves alone. CI then keeps the zip with the run for 14 days: the run's
summary page links to it. Last, the job tries "Open with League" with its Mac's own launchd ("Releases,
updates and opening at login", below).

Inside are the app, a copy of uv in `Contents/Helpers`, and in `Contents/Resources/engine` the
engine as a wheel (its overlay pages with it), the versions `uv.lock` pins and the project's Python
version. The app runs `uv tool run --from <wheel> --constraints <pins> --python 3.12 leagueasymode
run`:[^bundled-engine] the first start downloads the engine's dependencies into uv's cache
(`~/.cache/uv`), and Python 3.12 if none is installed, which takes a minute or so; later starts
reuse them. The app prefers the engine it carries; setting `LEAGUEASYMODE_REPOSITORY` makes it run
a clone's instead, to try a change to the engine.

With no clone there is no `.env`: the engine's settings are read from
`~/Library/Application Support/LeagueasyMode/settings.env`, in the form of `.env.example`, and its
files (recordings, the accuracy history, the last game, the preferences) are kept beside it. A
mistake in it does not keep the overlay from starting: the value refused is left at its default, and
the engine's log names it.

**The icon.** A gold scope over a faint minimap, on a dark blue body: an original drawing, with
no game's artwork in it. `overlay/macos/Resources/AppIcon.svg` is the drawing and `AppIcon.png`
its 1024-pixel rendering (`overlay/macos/scripts/render_icon.py`, in Chromium, after a change to
the drawing); `build_app.sh` makes `AppIcon.icns` from the PNG with macOS's `sips` and
`iconutil`, and the smoke test checks it is in the app. The menu bar keeps macOS's "scope"
symbol, which follows the menu bar's light and dark look.

**Opening it the first time.** The app is signed ad hoc, not with a Developer ID, so macOS stops
it the first time it opens, once:

- macOS 15 and later: open it, then in System Settings → Privacy & Security, choose "Open
  Anyway" beside LeagueasyMode, and confirm.
- macOS 13 and 14: Control-click the app, choose Open, then Open again.
- Or, in Terminal: `xattr -dr com.apple.quarantine /Applications/LeagueasyMode.app`.

It is built for the architecture of the Mac that builds it. CI's runner is Apple silicon, so the
zip from CI runs on Apple silicon only.

# Releases, updates and opening at login

**Releasing.** A tag `v<version>` publishes a release on GitHub with the zipped app and its
SHA-256 (`.github/workflows/release.yml`).[^release-workflow] The tag must be the version in
`pyproject.toml`, which the app takes as its own: bump it in a pull request
(`uv version --bump minor`), merge, then `git tag v0.2.0 origin/main && git push origin v0.2.0`.
The workflow first runs every check of CI on that commit, then builds and checks the app as CI's
`macos-app` job does before it publishes.

**Builds of main.** Each push to `main` whose checks all pass, the scan for secrets and the packaged
app's test included, is published as a prerelease, tagged
`build-<run number>`, with `LeagueasyMode-<version>-build-<run number>.zip` and its SHA-256 (CI's
`prerelease` job). The run number is CI's, the one every build carries in its Info.plist, so a pull
request's test build and the builds of main are ordered alike. The owner allowed this on
2026-10-28 ("Auto-published builds"); full releases stay the owner's tags.[^build-update]

**The update check.** Once a day at most, the bundled app asks GitHub's API for the repository's
latest release, without a token; a draft, a prerelease, a release without the zipped app (as the
repository's old v1.0.0, which led to an empty page), or a version not newer than the app's is
ignored.[^update-check] A newer one adds "LeagueasyMode 0.2.0 is out…" to the menu, which opens the
release's page; the page's address is always built from the tag on this repository, whatever
GitHub's answer says. The same check, one at every start and one every hour ask for the newest
builds of main: one with a higher build number and a version no lower than the app's adds "Install
update: build 75 (0.1.0)…". With "Install updates automatically (not during a game)" on, as it is
unless turned off, the app installs it by itself as soon as League's game app is not running and no
game window of League's is on screen, the widgets are not being moved and no install runs
(`AutomaticUpdate`). The game's process is asked too since build 222 installed itself in the middle
of the owner's game of 2026-10-29 22:02 and cut its recording in two: a game in another Space or
behind another app has no window on screen. Both are asked again once the build is downloaded, for a
game may have started meanwhile: the menu then says "Update: build 75 waits until the game is over",
and the install starts again after it (`UpdateReplacement`). After the restart, which leaves the
front to the app that had it, the menu says "Update: build 75 installed". A build whose automatic
install failed because of the network or an error of GitHub's is tried again after 15 minutes; one
that failed for a reason of its own (its checksum, its signature, a folder that cannot be written)
is not tried again by itself (`FailedInstalls`). Only a build of main installs builds of main by
itself: a tagged release, which `build_app.sh` marks as one, stays what it is until the player
chooses "Install update" (`UpdateChannel`). Otherwise the menu item, once confirmed, downloads the
zip and its checksum from this repository's release, checks one against the other, unpacks the app
with `ditto`, checks it is LeagueasyMode and that its signature holds, puts it in place of the
running app, starts it and quits (`UpdateInstaller`). A file the app downloads itself is not marked
as from the internet, so the new build opens without "Open Anyway": seen on the owner's Mac on
2026-10-29, when build 107 installed build 119 by itself, "flawlessly". An app the browser
downloaded and that was opened where it was unzipped runs from a read-only copy macOS makes for it
(App Translocation), which nothing can replace: the first try on the Mac said "the app's folder
cannot be written". Such an app now puts the build in Applications instead (`UpdateTarget`), from
where it runs without the mark; by hand, moving the app to Applications with Finder and `xattr -dr
com.apple.quarantine /Applications/LeagueasyMode.app` does the same. A folder the app cannot write
to, or any failed step, leaves the app as it was and says why in the menu ("Update: not installed
(…)"). "Check for updates now" asks at once. "Check for updates" in the menu turns the checks off;
they are the app's only requests beyond this Mac, League's servers, Data Dragon and the games'
repository. An app run from a clone has no version and does not check.

**Open at login.** The menu's "Open at login" asks macOS to open the app when the player logs in
(`SMAppService`, macOS 13 and later).[^login-item] macOS may ask the player to allow it in System
Settings → General → Login Items, which the app then opens; until then the item reads "allow in
System Settings…". Only the bundled app offers it. Whether macOS accepts an app signed ad hoc as
a login item is yet to be seen on a Mac.

**Open with League.** Open at login does not help once the app was quit, and a game played without
the app is lost for good once the client no longer lists it: it gave 21 games on the owner's Mac on
2026-12-22 ([recordings](recordings.md), "Games played without the app"). So the menu's "Open with
League", off until the player turns it on, opens the app when League's client starts (the owner,
2026-12-22: "can we have it open when league opens? or at least the game recording part?"). The
whole app opens, not a recorder of its own: the overlay shows only in a game, and the app records
with the overlay hidden too. Only the bundled app offers it.

On, the app writes three files and has launchd, macOS's own keeper of background jobs, load the
first:[^open-with-league]

| File in the player's `~/Library` | What it is |
|---|---|
| `LaunchAgents/io.github.nickharder.leagueasymode.open-with-league.plist` | The agent: has launchd run the script once a minute, and at no other time |
| `Application Support/LeagueasyMode/Open LeagueasyMode with League` | A copy of the script the app carries, `open_with_league.sh` |
| `Application Support/LeagueasyMode/open-with-league.note` | When the app was last opened or quit, how often the script has opened it, and in a second line since when it is missing |

Off, the agent is unloaded and all three are removed. The script is a few of macOS's own tools: it
looks at the list of processes, writes no log, asks nothing of the network and leaves nothing
running. It opens the app with `open -g`, in the background, so League keeps the keyboard, when all
of this holds:[^open-with-league-look]

- **League's client runs:** one of the player's own processes is named exactly `LeagueClientUx`, the
  client's window, which the engine looks for by that name too (`league_client.py`), or
  `LeagueClient`, the name in the client's lockfile. That the second is the name of a process, which
  goes on while the window is closed during a game, is assumed: without it, an app that was quit
  would be opened again after a game, when the window opens anew. The Riot launcher
  alone (`RiotClientServices`) is not the client.
- **No LeagueasyMode runs**, from wherever it was opened.
- **The player did not quit it since the client was started.** An app that ends in the ordinary way
  notes the time, and is opened again only with a client started after that, even if it was out of
  its place for a while. An app that crashed noted nothing, so it is opened again; so is one that was
  forced to quit.
- **It was not opened in the last five minutes.** An app that an update is about to start again
  notes that it is being opened, so that the two never open it both; and an app that crashes while
  it starts does so at most every five minutes, not every minute over a game.
- **It was not opened three times already since the client was started.** An app that crashes
  whenever it starts is left closed after that, until the client is started anew: the script counts
  its openings in the note, and the app leaves such a note as it is when it starts.

The menu shows what is there, looked at each time the menu opens, not what was once chosen:

| The menu's item | What is there |
|---|---|
| "Open with League", with a check mark | The agent's file is there and launchd has it |
| "Open with League", without one | There is no agent |
| "allow in System Settings…" | macOS says that the player is to allow the agent |
| "off: see System Settings, Login Items" | The file is there and launchd does not have it, as when the player turned it off there |
| "macOS did not take it", with launchd's reason | launchd refused it when it was turned on; its files are removed again |
| "move the app to Applications first" | The app runs from macOS's read-only copy (above), whose place is gone once it quits |

A problem report says how the switch stands, with launchd's reason where there is one.

macOS shows a notice that a background item was added, and lists it in System Settings → General →
Login Items, where it can be turned off too. It should be named there after the script, "Open
LeagueasyMode with League", as Apple says an unsigned program is; it cannot be named after the app
while that is signed ad hoc.[^apple-background-items]

- **Turned off in System Settings**, it stays off until the player turns it on again, there or in the
  menu: the app never has launchd load an agent by itself that launchd does not have. Nor can it tell
  for certain why launchd does not have it. macOS can be asked, but developers report that it answers
  "not found" for an agent that was turned off, and for one that runs.[^apple-forums-status] If
  launchd lost it for another reason, it reads the file again at the next login. Choosing the menu's
  item tries it at once; if launchd refuses, the app opens System Settings and leaves the agent's file,
  without which it would not be listed there.
- **An update** leaves the switch as it is; each start of the app puts its own script and place in
  the agent's files, if they differ, and has launchd read them anew if it has the agent.
- **A moved app** is not found, and the script ends quietly each time. Opened once from its new
  place, the app is in the agent again. Of two copies, the one opened last is the one it opens.
- **A deleted app** is waited for a week, since it may only have been moved or be on a disk that is
  not there; then the script removes the three files and ends the agent.
- **By hand**, deleting the agent's file is enough: the script finds it gone at its next look, within a
  minute, and removes the rest.

Why it is built so: launchd could watch League's lockfile instead, and open the app at once. That
file is wherever League is installed, and whether launchd hears of changes under `/Applications` is
doubted; one look a minute costs next to nothing and depends on neither. `SMAppService` can register
an agent the app carries, which macOS then names after the app; but whether it takes one from an app
signed ad hoc is as unknown as for the login item, and nothing of it is left to end quietly once the
app has gone. To go back, turn the switch off, and take out `OpenWithLeague.swift`, its script and its
menu item.

`LeagueasyOverlay --open-with-league on`, `off` or `state` in the app's `Contents/MacOS` works the
switch without the menu. With it, CI's `macos-app` job tries it for real: launchd must open the app
when a program named as the client is started, in the background, leave it closed once it was quit,
open it again with a client started anew, and have nothing left once it is off.[^open-with-league-try]
It should take about a minute and a half, by which each push's build is published later; its waits
have limits that add up to a little over three minutes, and CI gives it five, so that it can always
say which step failed. As it hangs on launchd's timing, on a push it only reports a failure, so that
it never keeps a build from being published; for a pull request or a manual run it fails the job.

**Seen:** that job passed on CI's Mac on 2026-12-22, and on 2026-12-27 the switch opened the app by
itself on the owner's Mac when the real client started, so at least one of the client's processes is
named as above.

**Not yet seen on a Mac:** whether `LeagueClient` goes on during a game; what the notice and System
Settings call the item, and what the menu says once it is turned off there, for which launchd has to
let the agent go; that League keeps the keyboard when the app opens in a game; and whether the script
finds an app kept in Downloads, Documents or on the Desktop, which macOS guards.

# The tracer bullet's test on a Mac

The question it answers: does macOS let the overlay draw over League cleanly?

1. Start the app as above, then League, then a Practice Tool game.
2. Before 5:00 the overlay shows "Dragon" and a countdown at the top of the screen; kill the
   dragon and it counts down to the next one.
3. For each League display mode (Settings → Video → Window Mode: Full Screen, Borderless,
   Windowed), and for each window level in the menu where the default does not show, note:
   - whether the overlay is visible over the game;
   - whether League keeps the keyboard and mouse (type in chat, cast, click to move through
     the overlay);
   - the frame rate with and without the overlay (Ctrl+F in game);
   - what the menu's "League:" line says, and in windowed mode whether the overlay fits the
     game's picture, its top edge level with the picture's;
   - whether ⌃⌥⌘L hides and shows it;
   - whether a mark (⌃⌥3 then ⌃⌥F) puts Flash's picture and "5:00" on the mid laner's row, and whether League
     ignores the keys.
4. After the game, and a few minutes on the client's end-of-game screen while the timeline
   comes, open "Status…" from the menu, choose "Copy report" and paste the report into a
   message: it says which parts worked, and names no player. Do the same mid-game if something
   looks wrong.
5. Quit the app from the menu. The game's recording is in
   `~/Library/Application Support/LeagueasyMode/recordings/`; run
   `uv run leagueasymode anonymize <recording>` on it.

The recorded games settled what this project had assumed: the lockfile's place, that Riot's root
certificate verifies both the game and the client, the event names, that the client serves
`/lol-match-history/v1/game-timelines/<game id>`, and that `KillerName` holds the scoreboard's
`summonerName`, which is their champion's name.

[^panel]: `overlay/macos/Sources/LeagueasyOverlay/OverlayPanel.swift`
[^hotkey]: `overlay/macos/Sources/LeagueasyOverlay/GlobalHotKey.swift`
[^process-ending]: `overlay/macos/Sources/OverlayCore/ProcessEnding.swift`
[^cooldown-marking]: `overlay/macos/Sources/OverlayCore/CooldownMarking.swift`
[^levels]: `overlay/macos/Sources/LeagueasyOverlay/WindowLevelChoice.swift`
[^engine-command]: `overlay/macos/Sources/OverlayCore/EngineCommand.swift`
[^game-window]: `overlay/macos/Sources/OverlayCore/GameWindow.swift`
[^layout-editing]: `overlay/web/src/layout.ts`
[^details-key]: `overlay/macos/Sources/OverlayCore/DetailsKey.swift`; the page's side is `areDetailsShown` in `overlay/web/src/overlay.ts`
[^speech]: `overlay/macos/Sources/LeagueasyOverlay/SpeechBridge.swift`
[^bundled-engine]: `overlay/macos/Sources/OverlayCore/BundledEngine.swift`
[^build-app]: `overlay/macos/scripts/build_app.sh`
[^smoke-test]: `overlay/macos/scripts/smoke_test_app.sh`
[^release-workflow]: `.github/workflows/release.yml`
[^update-check]: `overlay/macos/Sources/OverlayCore/UpdateCheck.swift`
[^build-update]: `overlay/macos/Sources/OverlayCore/BuildUpdate.swift`
[^login-item]: `overlay/macos/Sources/OverlayCore/LoginItemState.swift`
[^open-with-league]: `overlay/macos/Sources/OverlayCore/OpenWithLeague.swift`
[^open-with-league-look]: `overlay/macos/Resources/open_with_league.sh`
[^open-with-league-try]: `overlay/macos/scripts/try_open_with_league.sh`
[^apple-background-items]: Apple, "Updating helper executables from earlier versions of macOS", "Connect services to app names in System Settings"
[^apple-forums-status]: Apple Developer Forums, thread 750685, and other posts on the same call, read only as search results; not tried on a Mac
