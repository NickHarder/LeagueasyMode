import Foundation
import ServiceManagement
import XCTest

@testable import OverlayCore

/// launchd as far as the switch asks it: whether it has the agent, and whether it takes it.
private final class LaunchdStandIn: @unchecked Sendable {
    var isLoaded = false
    var bootstrapStatus: Int32 = 0
    var approval = SMAppService.Status.notRegistered
    /// Every command but the questions whether the agent is loaded.
    private(set) var commands: [[String]] = []

    func run(_ arguments: [String]) -> Int32 {
        if arguments.first == "print" {
            return isLoaded ? 0 : 113
        }
        commands.append(arguments)
        if arguments.first == "bootout" {
            isLoaded = false
            return 0
        }
        isLoaded = bootstrapStatus == 0
        return bootstrapStatus
    }
}

final class OpenWithLeagueSwitchTests: XCTestCase {
    private var folder: URL!
    private var launchd: LaunchdStandIn!

    override func setUpWithError() throws {
        folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        launchd = LaunchdStandIn()
        try makeApp("Applications/LeagueasyMode.app")
    }

    override func tearDownWithError() throws {
        try FileManager.default.removeItem(at: folder)
    }

    /// An app with the script it carries, which is the repository's.
    private func makeApp(_ path: String) throws {
        let resources = folder.appendingPathComponent(path + "/Contents/Resources", isDirectory: true)
        try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
        let macosDirectory = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        try FileManager.default.copyItem(
            at: macosDirectory.appendingPathComponent("Resources/open_with_league.sh"),
            to: resources.appendingPathComponent("open_with_league.sh")
        )
    }

    private func makeSwitch(app: String = "Applications/LeagueasyMode.app") -> OpenWithLeagueSwitch {
        let standIn: LaunchdStandIn = launchd
        return OpenWithLeagueSwitch(
            appURL: folder.appendingPathComponent(app, isDirectory: true),
            files: files,
            userID: 501,
            launchctl: { arguments in standIn.run(arguments) },
            approval: { _ in standIn.approval }
        )
    }

    private var files: OpenWithLeagueFiles {
        OpenWithLeagueFiles(homeDirectory: folder.appendingPathComponent("home", isDirectory: true))
    }

    private var filesThere: [Bool] {
        [files.agentURL, files.programURL, files.noteURL].map { FileManager.default.fileExists(atPath: $0.path) }
    }

    func testTurningItOnWritesTheAgentAndHasLaunchdTakeIt() throws {
        XCTAssertEqual(makeSwitch().state(after: .look), .off)
        XCTAssertEqual(makeSwitch().state(after: .turnOn), .on)

        XCTAssertEqual(launchd.commands, [["bootstrap", "gui/501", files.agentURL.path]])
        let agent = try XCTUnwrap(
            PropertyListSerialization.propertyList(from: Data(contentsOf: files.agentURL), format: nil)
                as? [String: Any]
        )
        XCTAssertEqual(agent["Label"] as? String, "io.github.nickharder.leagueasymode.open-with-league")
        XCTAssertEqual(agent["StartInterval"] as? Int, 60)
        XCTAssertEqual(
            agent["ProgramArguments"] as? [String],
            [
                files.programURL.path, folder.appendingPathComponent("Applications/LeagueasyMode.app").path,
                files.noteURL.path, files.agentURL.path,
            ]
        )
        XCTAssertEqual(agent.keys.sorted(), ["EnvironmentVariables", "Label", "ProgramArguments", "StartInterval"])
        // launchd takes no property list others can write, and runs only a program that may run.
        let permissions = try [files.agentURL, files.programURL].map { url in
            try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int
        }
        XCTAssertEqual(permissions, [0o644, 0o755])
    }

    func testTurningItOffLeavesNothingBehind() {
        _ = makeSwitch().state(after: .turnOn)
        XCTAssertEqual(makeSwitch().state(after: .turnOff), .off)
        XCTAssertEqual(
            launchd.commands.last, ["bootout", "gui/501/io.github.nickharder.leagueasymode.open-with-league"]
        )
        XCTAssertEqual(filesThere, [false, false, false])
    }

    func testAnAgentMacOSDoesNotTakeIsTakenAwayAndSaidSo() {
        launchd.bootstrapStatus = 5
        XCTAssertEqual(makeSwitch().state(after: .turnOn), .notTaken(reason: "launchctl 5"))
        XCTAssertEqual(filesThere, [false, false, false])
    }

    func testAnAgentThatWaitsToBeAllowedIsKept() {
        launchd.bootstrapStatus = 5
        launchd.approval = .requiresApproval
        XCTAssertEqual(makeSwitch().state(after: .turnOn), .needsApproval)
        XCTAssertEqual(filesThere, [true, true, false])
        // The next start of the app does not ask macOS again and again.
        XCTAssertEqual(makeSwitch().state(after: .repair), .needsApproval)
        XCTAssertEqual(launchd.commands.count, 1)
    }

    func testFilesThatCannotBeWrittenAreSaidSo() throws {
        // A file where the folder of the agents should be.
        let library = files.agentURL.deletingLastPathComponent().deletingLastPathComponent()
        try FileManager.default.createDirectory(at: library, withIntermediateDirectories: true)
        try Data().write(to: library.appendingPathComponent("LaunchAgents"))
        guard case .notTaken(let reason) = makeSwitch().state(after: .turnOn) else {
            return XCTFail("the agent cannot have been taken")
        }
        XCTAssertTrue(reason.hasPrefix("its files could not be written"))
        XCTAssertEqual(launchd.commands, [])
    }

    func testAnUpdateOfTheAppLeavesTheAgentAsItIs() {
        _ = makeSwitch().state(after: .turnOn)
        XCTAssertEqual(makeSwitch().state(after: .repair), .on)
        XCTAssertEqual(launchd.commands.count, 1)
    }

    func testAnUpdateWithAnotherScriptPutsItInPlace() throws {
        _ = makeSwitch().state(after: .turnOn)
        try Data("#!/bin/sh\n# an older script\n".utf8).write(to: files.programURL)
        XCTAssertEqual(makeSwitch().state(after: .repair), .on)
        XCTAssertEqual(launchd.commands.map(\.first), ["bootstrap", "bootout", "bootstrap"])
        let script = try String(contentsOf: files.programURL, encoding: .utf8)
        XCTAssertFalse(script.contains("an older script"))
    }

    func testAMovedAppTakesTheAgentWithItWhenItIsOpened() throws {
        _ = makeSwitch().state(after: .turnOn)
        try makeApp("Games/LeagueasyMode.app")
        XCTAssertEqual(makeSwitch(app: "Games/LeagueasyMode.app").state(after: .repair), .on)
        let installed = try XCTUnwrap(OpenWithLeagueInstallation(files: files))
        XCTAssertEqual(
            installed.agent.programArguments[1], folder.appendingPathComponent("Games/LeagueasyMode.app").path
        )
    }

    func testAnAgentTurnedOffInSystemSettingsStaysOffWhenTheAppStarts() {
        // All there is to go by is that launchd does not have the agent: asked whether the player
        // turned it off, macOS may answer that it knows of none. One that launchd lost for another
        // reason looks the same, and is back at the next login, when launchd reads the file again.
        _ = makeSwitch().state(after: .turnOn)
        launchd.isLoaded = false
        for approval in [SMAppService.Status.notFound, .notRegistered, .enabled] {
            launchd.approval = approval
            XCTAssertEqual(makeSwitch().state(after: .look), .notLoaded(reason: nil))
            XCTAssertEqual(makeSwitch().state(after: .repair), .notLoaded(reason: nil))
        }
        XCTAssertEqual(launchd.commands.map(\.first), ["bootstrap"])
        XCTAssertEqual(filesThere, [true, true, false])
    }

    func testAnUpdateOrAMovePutsTheFilesOfAnAgentThatIsOffInOrderAndLeavesItOff() throws {
        _ = makeSwitch().state(after: .turnOn)
        launchd.isLoaded = false
        launchd.approval = .notFound
        try Data("#!/bin/sh\n# an older script\n".utf8).write(to: files.programURL)
        try makeApp("Games/LeagueasyMode.app")
        XCTAssertEqual(
            makeSwitch(app: "Games/LeagueasyMode.app").state(after: .repair), .notLoaded(reason: nil)
        )
        XCTAssertEqual(launchd.commands.map(\.first), ["bootstrap"])
        let installed = try XCTUnwrap(OpenWithLeagueInstallation(files: files))
        XCTAssertFalse(installed.script.contains("an older script"))
        XCTAssertEqual(
            installed.agent.programArguments[1], folder.appendingPathComponent("Games/LeagueasyMode.app").path
        )
    }

    func testAnAgentThatIsOffIsTurnedOnFromTheMenu() {
        _ = makeSwitch().state(after: .turnOn)
        launchd.isLoaded = false
        XCTAssertEqual(makeSwitch().state(after: .turnOn), .on)
    }

    func testAnAgentKeptOutBySystemSettingsStaysListedThere() {
        // launchd took it before, so what keeps it out is most likely the player's switch in System
        // Settings. Without its file it would be gone from there, and could not be turned on again.
        _ = makeSwitch().state(after: .turnOn)
        launchd.isLoaded = false
        launchd.approval = .notFound
        launchd.bootstrapStatus = 5
        XCTAssertEqual(makeSwitch().state(after: .turnOn), .notLoaded(reason: "launchctl 5"))
        XCTAssertEqual(filesThere, [true, true, false])
    }

    func testAnAgentTheRepairCannotLoadAgainIsKeptForTheNextLogin() throws {
        _ = makeSwitch().state(after: .turnOn)
        try Data("#!/bin/sh\n# an older script\n".utf8).write(to: files.programURL)
        launchd.bootstrapStatus = 5
        XCTAssertEqual(makeSwitch().state(after: .repair), .notLoaded(reason: "launchctl 5"))
        XCTAssertEqual(filesThere, [true, true, false])
    }

    func testStartingTheAppTurnsNothingOnByItself() {
        XCTAssertEqual(makeSwitch().state(after: .repair), .off)
        XCTAssertEqual(launchd.commands, [])
        XCTAssertEqual(filesThere, [false, false, false])
    }

    func testAnAppInMacOSsReadOnlyCopyIsToBeMovedFirst() throws {
        // Its path is gone once it has quit, so it is never what the agent opens.
        let copy = "AppTranslocation/1234-ABCD/d/LeagueasyMode.app"
        try makeApp(copy)
        XCTAssertEqual(makeSwitch(app: copy).state(after: .turnOn), .needsApplications)
        XCTAssertEqual(launchd.commands, [])
        _ = makeSwitch().state(after: .turnOn)
        XCTAssertEqual(makeSwitch(app: copy).state(after: .repair), .on)
        XCTAssertEqual(launchd.commands.count, 1)
    }

    func testAnAppRunFromTheTerminalHasNoSwitch() {
        for change in [OpenWithLeagueChange.look, .repair, .turnOn, .turnOff] {
            XCTAssertEqual(makeSwitch(app: ".build/debug").state(after: change), .unavailable)
        }
        XCTAssertEqual(launchd.commands, [])
    }

    func testTheNoteSaysWhetherTheAppWasQuitOrOpened() throws {
        let now = Date(timeIntervalSince1970: 1_766_433_600.7)
        // With the switch off there is no one to read a note.
        makeSwitch().write(.quit, at: now)
        XCTAssertEqual(filesThere, [false, false, false])

        _ = makeSwitch().state(after: .turnOn)
        makeSwitch().write(.ofEnding(isRestartedByUpdate: false), at: now)
        XCTAssertEqual(try String(contentsOf: files.noteURL, encoding: .utf8), "quit 1766433600\n")
        makeSwitch().write(.ofEnding(isRestartedByUpdate: true), at: now)
        XCTAssertEqual(try String(contentsOf: files.noteURL, encoding: .utf8), "opened 1766433600\n")
    }

    func testAStartingAppLeavesTheScriptsCountOfItsOpeningsAlone() throws {
        let now = Date(timeIntervalSince1970: 1_766_433_600)
        makeSwitch().noteStart(at: now)
        XCTAssertEqual(filesThere, [false, false, false])

        _ = makeSwitch().state(after: .turnOn)
        makeSwitch().noteStart(at: now)
        XCTAssertEqual(try String(contentsOf: files.noteURL, encoding: .utf8), "opened 1766433600\n")
        let noteAfterStart = [
            // Without the count, an app that crashes whenever it starts would be opened for ever.
            "opened 1766433590 2\n": "opened 1766433590 2\n",
            "quit 1766433000\n": "opened 1766433600\n",
            "missing 1766433000\n": "opened 1766433600\n",
        ]
        for (earlierNote, note) in noteAfterStart {
            try Data(earlierNote.utf8).write(to: files.noteURL)
            makeSwitch().noteStart(at: now)
            XCTAssertEqual(try String(contentsOf: files.noteURL, encoding: .utf8), note)
        }
    }

    func testItsFilesAreInThePlayersLibrary() {
        let files = OpenWithLeagueFiles(homeDirectory: URL(fileURLWithPath: "/Users/player", isDirectory: true))
        XCTAssertEqual(
            files.agentURL.path,
            "/Users/player/Library/LaunchAgents/io.github.nickharder.leagueasymode.open-with-league.plist"
        )
        let dataFolder = "/Users/player/Library/Application Support/LeagueasyMode"
        XCTAssertEqual(files.programURL.path, "\(dataFolder)/Open LeagueasyMode with League")
        XCTAssertEqual(files.noteURL.path, "\(dataFolder)/open-with-league.note")
    }
}

final class OpenWithLeagueStateTests: XCTestCase {
    func testEachStateHasItsMenuItem() {
        XCTAssertEqual(OpenWithLeagueState.off.menuTitle, "Open with League")
        XCTAssertFalse(OpenWithLeagueState.off.isChecked)
        XCTAssertEqual(OpenWithLeagueState.off.changeWhenChosen, .turnOn)

        XCTAssertEqual(OpenWithLeagueState.on.menuTitle, "Open with League")
        XCTAssertTrue(OpenWithLeagueState.on.isChecked)
        XCTAssertEqual(OpenWithLeagueState.on.changeWhenChosen, .turnOff)

        XCTAssertEqual(
            OpenWithLeagueState.needsApproval.menuTitle, "Open with League (allow in System Settings\u{2026})"
        )
        XCTAssertTrue(OpenWithLeagueState.needsApproval.isChecked)
        XCTAssertEqual(OpenWithLeagueState.needsApproval.changeWhenChosen, .turnOff)

        let refused = OpenWithLeagueState.notTaken(reason: "launchctl 5")
        XCTAssertEqual(refused.menuTitle, "Open with League (macOS did not take it: launchctl 5)")
        XCTAssertFalse(refused.isChecked)
        XCTAssertEqual(refused.changeWhenChosen, .turnOn)

        for reason in [nil, "launchctl 5"] {
            let notLoaded = OpenWithLeagueState.notLoaded(reason: reason)
            XCTAssertEqual(notLoaded.menuTitle, "Open with League (off: see System Settings, Login Items)")
            XCTAssertFalse(notLoaded.isChecked)
            XCTAssertEqual(notLoaded.changeWhenChosen, .turnOn)
        }

        XCTAssertEqual(
            OpenWithLeagueState.needsApplications.menuTitle, "Open with League (move the app to Applications first)"
        )
        XCTAssertNil(OpenWithLeagueState.needsApplications.changeWhenChosen)
        XCTAssertNil(OpenWithLeagueState.unavailable.changeWhenChosen)
    }

    func testARefusalStaysInTheMenuUntilTheSwitchIsTriedAgain() {
        // What macOS refused was taken away, so a look at what is there finds the switch off.
        let refused = OpenWithLeagueState.notTaken(reason: "launchctl 5")
        XCTAssertEqual(OpenWithLeagueState.off.shown(after: refused), refused)
        XCTAssertEqual(OpenWithLeagueState.on.shown(after: refused), .on)
        XCTAssertEqual(OpenWithLeagueState.off.shown(after: .on), .off)
        // One that was kept is found again, without the reason, which a problem report is to tell.
        let keptOut = OpenWithLeagueState.notLoaded(reason: "launchctl 5")
        XCTAssertEqual(OpenWithLeagueState.notLoaded(reason: nil).shown(after: keptOut), keptOut)
        XCTAssertEqual(keptOut.statusText, "not loaded by launchd (launchctl 5)")
        XCTAssertEqual(OpenWithLeagueState.notLoaded(reason: nil).shown(after: .on), .notLoaded(reason: nil))
        XCTAssertEqual(OpenWithLeagueState.on.shown(after: keptOut), .on)
    }

    func testThePlayerIsTakenToSystemSettingsWhereTheSwitchThereDecides() {
        for state in [OpenWithLeagueState.needsApproval, .notLoaded(reason: "launchctl 5")] {
            XCTAssertTrue(state.isDecidedInSystemSettings)
        }
        for state in [OpenWithLeagueState.on, .off, .notTaken(reason: "launchctl 5"), .needsApplications] {
            XCTAssertFalse(state.isDecidedInSystemSettings)
        }
    }

    func testTheCommandLineAsksForTheSwitchByName() {
        XCTAssertNil(OpenWithLeagueChange(arguments: ["LeagueasyOverlay", "-checksForUpdates", "NO"]))
        XCTAssertEqual(OpenWithLeagueChange(arguments: ["LeagueasyOverlay", "--open-with-league", "on"]), .turnOn)
        XCTAssertEqual(OpenWithLeagueChange(arguments: ["LeagueasyOverlay", "--open-with-league", "off"]), .turnOff)
        XCTAssertEqual(OpenWithLeagueChange(arguments: ["LeagueasyOverlay", "--open-with-league", "state"]), .look)
        XCTAssertEqual(OpenWithLeagueChange(arguments: ["LeagueasyOverlay", "--open-with-league"]), .look)
        XCTAssertEqual(OpenWithLeagueState.on.statusText, "on")
        XCTAssertEqual(OpenWithLeagueState.off.statusText, "off")
    }
}
