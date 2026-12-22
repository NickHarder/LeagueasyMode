// The app's entry point: a menu bar app with no Dock icon, whose delegate does the rest.

import AppKit
import OverlayCore

// `LeagueasyOverlay --open-with-league on` (or off, or state) works the menu's "Open with League"
// from the command line and says how it stands, without starting the app: for the test on CI's Mac
// (scripts/try_open_with_league.sh).
if let change = OpenWithLeagueChange(arguments: ProcessInfo.processInfo.arguments) {
    print(OpenWithLeagueSwitch.ofRunningApp().state(after: change).statusText)
    exit(0)
}

let application = NSApplication.shared
let applicationDelegate = AppDelegate()
application.delegate = applicationDelegate
application.setActivationPolicy(.accessory)
application.run()
