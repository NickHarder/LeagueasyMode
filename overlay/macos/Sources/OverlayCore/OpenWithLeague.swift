import Foundation
import ServiceManagement

// The menu's "Open with League": the app opened by itself when League's client starts, so that no
// game goes unrecorded. The client lists only its latest games, so those played without the app are
// lost once enough others have followed them.
//
// Nothing of the app runs while it is closed, so macOS's launchd has to look: an agent of the
// player's own, a property list in `~/Library/LaunchAgents`, has it run a short script once a
// minute. The script (`Resources/open_with_league.sh`) says when it opens the app and when not.

/// Where the files of "Open with League" are kept, in the player's Library.
public struct OpenWithLeagueFiles: Equatable, Sendable {
    /// The agent's property list, which launchd also reads at each login.
    public let agentURL: URL
    /// The copy of the script launchd runs. Not the one inside the app, which goes when the app is
    /// moved or deleted. Its name is what System Settings lists among the background items.
    public let programURL: URL
    /// The note the app and the script leave each other (`OpenWithLeagueNote`).
    public let noteURL: URL

    /// - Parameter homeDirectory: The home folder.
    public init(homeDirectory: URL) {
        let library = homeDirectory.appendingPathComponent("Library", isDirectory: true)
        let dataDirectory = library
            .appendingPathComponent("Application Support", isDirectory: true)
            .appendingPathComponent("LeagueasyMode", isDirectory: true)
        agentURL = library
            .appendingPathComponent("LaunchAgents", isDirectory: true)
            .appendingPathComponent("\(OpenWithLeagueAgent.label).plist", isDirectory: false)
        programURL = dataDirectory
            .appendingPathComponent("Open LeagueasyMode with League", isDirectory: false)
        noteURL = dataDirectory.appendingPathComponent("open-with-league.note", isDirectory: false)
    }
}

/// The launchd agent, as its property list says it.
public struct OpenWithLeagueAgent: Codable, Equatable, Sendable {
    /// The agent's name in launchd.
    public static let label = "io.github.nickharder.leagueasymode.open-with-league"
    /// How often launchd runs the script. League's lockfile could be watched instead, but it is
    /// where League is installed, and whether launchd hears of changes there is doubted.
    public static let lookEverySeconds = 60
    /// Where the script finds macOS's own tools, whatever the player's session was given.
    static let toolSearchPath = "/usr/bin:/bin:/usr/sbin:/sbin"

    let agentLabel: String
    let programArguments: [String]
    let startInterval: Int
    let environmentVariables: [String: String]

    enum CodingKeys: String, CodingKey {
        case agentLabel = "Label"
        case programArguments = "ProgramArguments"
        case startInterval = "StartInterval"
        case environmentVariables = "EnvironmentVariables"
    }

    /// Returns the agent that opens an app.
    ///
    /// - Parameters:
    ///   - appURL: The app.
    ///   - files: Where the agent, its script and the note are.
    public init(appURL: URL, files: OpenWithLeagueFiles) {
        agentLabel = Self.label
        programArguments = [files.programURL.path, appURL.path, files.noteURL.path, files.agentURL.path]
        startInterval = Self.lookEverySeconds
        environmentVariables = ["PATH": Self.toolSearchPath]
    }
}

/// The agent and its script: what is in the player's Library, or what this build would put there.
struct OpenWithLeagueInstallation: Equatable, Sendable {
    let agent: OpenWithLeagueAgent
    let script: String

    init(agent: OpenWithLeagueAgent, script: String) {
        self.agent = agent
        self.script = script
    }

    /// Reads what is there.
    ///
    /// - Parameter files: Where it is kept.
    /// - Returns: The installation, or nil when a file is missing or is not what the app writes.
    init?(files: OpenWithLeagueFiles) {
        guard
            let propertyList = try? Data(contentsOf: files.agentURL),
            let installedAgent = try? PropertyListDecoder().decode(OpenWithLeagueAgent.self, from: propertyList),
            let installedScript = try? String(contentsOf: files.programURL, encoding: .utf8)
        else {
            return nil
        }
        self.init(agent: installedAgent, script: installedScript)
    }

    /// Writes the script, then the agent that runs it.
    ///
    /// - Parameter files: Where they go; the folders are made when missing.
    /// - Throws: An error of the file system.
    func write(to files: OpenWithLeagueFiles) throws {
        let encoder = PropertyListEncoder()
        encoder.outputFormat = .xml
        let propertyList = try encoder.encode(agent)
        let contents: [(url: URL, data: Data, permissions: Int)] = [
            (files.programURL, Data(script.utf8), 0o755),
            // launchd refuses a property list that others can write.
            (files.agentURL, propertyList, 0o644),
        ]
        let fileManager = FileManager.default
        for file in contents {
            try fileManager.createDirectory(
                at: file.url.deletingLastPathComponent(), withIntermediateDirectories: true
            )
            try file.data.write(to: file.url, options: .atomic)
            try fileManager.setAttributes([.posixPermissions: file.permissions], ofItemAtPath: file.url.path)
        }
    }
}

/// What the app tells the script, in a file of its own: a word and the time.
public enum OpenWithLeagueNote: String, Equatable, Sendable {
    /// The app was quit. A player who quits it while League's client runs means it, so it stays
    /// closed until the client is started after that; quit at any other time, by a shutdown too,
    /// it is opened with the next client as ever.
    case quit
    /// The app was opened, or an update restarts it: the script leaves the opening alone for a
    /// while, so that there are never two. A crash leaves this note, and the app is opened again;
    /// the script adds how often it has done that, and stops at the third time.
    case opened

    /// Returns the note of an app that ends in the ordinary way.
    ///
    /// - Parameter isRestartedByUpdate: Whether an update has put a new build in place and starts it.
    /// - Returns: The note.
    public static func ofEnding(isRestartedByUpdate: Bool) -> OpenWithLeagueNote {
        isRestartedByUpdate ? .opened : .quit
    }

    /// Returns the file's line.
    ///
    /// - Parameter now: The time.
    /// - Returns: The word and the time in whole seconds since 1970, as `date +%s` gives it.
    func line(at now: Date) -> String {
        "\(rawValue) \(Int(now.timeIntervalSince1970))\n"
    }
}

/// Something to do with the switch.
public enum OpenWithLeagueChange: Equatable, Sendable {
    case turnOn
    case turnOff
    /// At the app's start: put an agent that is there in order, after an update or a move.
    case repair
    /// Only see what is there.
    case look

    /// The argument that asks for the switch instead of the app, as the test on CI's Mac does
    /// (`scripts/try_open_with_league.sh`): `--open-with-league on`, `off` or `state`.
    static let argumentName = "--open-with-league"

    /// Reads the app's arguments.
    ///
    /// - Parameter arguments: The arguments, the program first.
    /// - Returns: The change, `.look` for any other word than on and off; nil when the switch is
    ///   not asked for.
    public init?(arguments: [String]) {
        guard let nameIndex = arguments.firstIndex(of: Self.argumentName) else {
            return nil
        }
        switch arguments.dropFirst(nameIndex + 1).first ?? "" {
        case "on": self = .turnOn
        case "off": self = .turnOff
        default: self = .look
        }
    }
}

/// What the menu's "Open with League" shows: what is there, the agent's file and whether launchd
/// has it, not what the player once chose.
public enum OpenWithLeagueState: Equatable, Sendable {
    /// launchd looks for the client once a minute.
    case on
    /// There is no agent.
    case off
    /// The agent is there, and the player is to allow it in System Settings, Login Items.
    case needsApproval
    /// The agent's file is there and launchd does not have it: as far as can be told, the player
    /// turned it off in System Settings, Login Items. With why launchd refused it, if it was tried.
    case notLoaded(reason: String?)
    /// macOS did not take the agent, whose files are gone again, and why.
    case notTaken(reason: String)
    /// The app runs from the read-only copy macOS made of it, whose place is gone once it quits.
    case needsApplications
    /// The app is not a bundle, as when run from a clone, so there is nothing to open: the menu
    /// leaves the item out.
    case unavailable

    /// Reads what is there.
    ///
    /// - Parameters:
    ///   - isBundledApp: Whether the app runs from `LeagueasyMode.app`.
    ///   - isTranslocated: Whether it runs from macOS's read-only copy (`UpdateTarget`).
    ///   - hasAgentFile: Whether the agent's property list is there.
    ///   - isLoaded: Whether launchd has the agent.
    ///   - approval: What macOS says of the property list. Only that the player is to allow it is
    ///     believed: for an agent written by hand the other answers have changed between versions.
    ///   - refusal: Why the agent could not be put in place just now; nil when it was, or was not
    ///     tried.
    init(
        isBundledApp: Bool, isTranslocated: Bool, hasAgentFile: Bool, isLoaded: Bool,
        approval: SMAppService.Status, refusal: String?
    ) {
        if !isBundledApp {
            self = .unavailable
        } else if hasAgentFile && approval == .requiresApproval {
            self = .needsApproval
        } else if hasAgentFile && isLoaded {
            self = .on
        } else if isTranslocated {
            self = .needsApplications
        } else if hasAgentFile {
            self = .notLoaded(reason: refusal)
        } else if let refusal {
            self = .notTaken(reason: refusal)
        } else {
            self = .off
        }
    }

    /// Returns what the menu shows once a look has found this state.
    ///
    /// - Parameter previousState: What it showed before.
    /// - Returns: This state; but why macOS did not take the agent is known only when it is tried,
    ///   and an agent it did not take is removed again, so where a look finds no more than that the
    ///   switch is off, what was known before stays until the switch is tried again.
    public func shown(after previousState: OpenWithLeagueState) -> OpenWithLeagueState {
        switch (previousState, self) {
        case (.notTaken, .off), (.notLoaded, .notLoaded(reason: .none)): previousState
        default: self
        }
    }

    /// The menu item's title.
    public var menuTitle: String {
        switch self {
        case .on, .off, .unavailable: "Open with League"
        case .needsApproval: "Open with League (allow in System Settings\u{2026})"
        case .notLoaded: "Open with League (off: see System Settings, Login Items)"
        case .notTaken(let reason): "Open with League (macOS did not take it: \(reason))"
        case .needsApplications: "Open with League (move the app to Applications first)"
        }
    }

    /// Whether the menu item shows a check mark: the switch is on, or is once the player allows it.
    public var isChecked: Bool {
        self == .on || self == .needsApproval
    }

    /// What choosing the menu item does; nil when it cannot be chosen.
    public var changeWhenChosen: OpenWithLeagueChange? {
        switch self {
        case .on, .needsApproval: .turnOff
        case .off, .notLoaded, .notTaken: .turnOn
        case .needsApplications, .unavailable: nil
        }
    }

    /// Whether it is the switch in System Settings, Login Items, that keeps the agent from running,
    /// as far as can be told: there the app takes a player who has just asked for it.
    public var isDecidedInSystemSettings: Bool {
        switch self {
        case .needsApproval, .notLoaded: true
        case .on, .off, .notTaken, .needsApplications, .unavailable: false
        }
    }

    /// The state in a few words, for a problem report and the command line.
    public var statusText: String {
        switch self {
        case .on: "on"
        case .off: "off"
        case .needsApproval: "to be allowed in System Settings"
        case .notLoaded(.none): "not loaded by launchd"
        case .notLoaded(.some(let reason)): "not loaded by launchd (\(reason))"
        case .notTaken(let reason): "not taken by macOS (\(reason))"
        case .needsApplications: "the app is to be moved to Applications first"
        case .unavailable: "only in the packaged app"
        }
    }
}

/// Turns "Open with League" on and off: writes and removes the agent's files, and has launchd load
/// and unload the agent. It waits for launchd, so the app asks for a change off the main thread.
public struct OpenWithLeagueSwitch: Sendable {
    /// The running app.
    let appURL: URL
    let files: OpenWithLeagueFiles
    /// The player's number, which names their login session to launchd.
    let userID: uid_t
    /// Runs `launchctl` with these arguments and returns its exit status.
    let launchctl: @Sendable (_ arguments: [String]) -> Int32
    /// What macOS says of an agent's property list.
    let approval: @Sendable (_ agentURL: URL) -> SMAppService.Status

    /// How often launchd is asked, a fifth of a second apart, whether it has let the agent go.
    private static let mostUnloadChecks = 10
    private static let microsecondsBetweenUnloadChecks: useconds_t = 200_000

    /// The switch of the app that is running, in the player's own session.
    public static func ofRunningApp() -> OpenWithLeagueSwitch {
        OpenWithLeagueSwitch(
            appURL: Bundle.main.bundleURL,
            files: OpenWithLeagueFiles(homeDirectory: FileManager.default.homeDirectoryForCurrentUser),
            userID: getuid(),
            launchctl: { arguments in Self.runLaunchctl(arguments) },
            approval: { agentURL in SMAppService.statusForLegacyPlist(at: agentURL) }
        )
    }

    /// Makes a change and returns what is there after it. It waits for launchd.
    ///
    /// - Parameter change: The change.
    /// - Returns: The state.
    public func state(after change: OpenWithLeagueChange) -> OpenWithLeagueState {
        switch change {
        case .turnOn: turnOn()
        case .turnOff: turnOff()
        case .repair: repair()
        case .look: currentState(refusal: nil)
        }
    }

    /// Makes a change as `state(after:)` does, without holding the caller's thread.
    ///
    /// - Parameter change: The change.
    /// - Returns: The state after it.
    public func stateInBackground(after change: OpenWithLeagueChange) async -> OpenWithLeagueState {
        state(after: change)
    }

    /// Leaves the script a note, when there is an agent to read it.
    ///
    /// - Parameters:
    ///   - note: The note.
    ///   - now: The time.
    public func write(_ note: OpenWithLeagueNote, at now: Date) {
        guard hasAgentFile else {
            return
        }
        try? Data(note.line(at: now).utf8).write(to: files.noteURL, options: .atomic)
    }

    /// Notes that the app has started, so that the script opens it again should it crash. A note that
    /// says it was opened stays as it is: the script counts its openings there, and leaves an app that
    /// crashes whenever it starts closed after a few.
    ///
    /// - Parameter now: The time.
    public func noteStart(at now: Date) {
        let earlierNote = (try? String(contentsOf: files.noteURL, encoding: .utf8)) ?? ""
        if !earlierNote.hasPrefix("\(OpenWithLeagueNote.opened.rawValue) ") {
            write(.opened, at: now)
        }
    }

    private var canBeOpened: Bool {
        appURL.pathExtension == "app" && !UpdateTarget.isTranslocated(appURL)
    }

    private var hasAgentFile: Bool {
        FileManager.default.fileExists(atPath: files.agentURL.path)
    }

    private var sessionTarget: String {
        "gui/\(userID)"
    }

    private var agentTarget: String {
        "\(sessionTarget)/\(OpenWithLeagueAgent.label)"
    }

    private var isLoaded: Bool {
        launchctl(["print", agentTarget]) == 0
    }

    private func currentState(refusal: String?) -> OpenWithLeagueState {
        let isBundledApp = appURL.pathExtension == "app"
        // Without a file there is nothing to ask macOS about; an agent whose file was deleted by
        // hand ends itself at its next look.
        let hasFile = isBundledApp && hasAgentFile
        return OpenWithLeagueState(
            isBundledApp: isBundledApp,
            isTranslocated: UpdateTarget.isTranslocated(appURL),
            hasAgentFile: hasFile,
            isLoaded: hasFile && isLoaded,
            approval: hasFile ? approval(files.agentURL) : .notRegistered,
            refusal: refusal
        )
    }

    private func turnOn() -> OpenWithLeagueState {
        guard canBeOpened else {
            return currentState(refusal: nil)
        }
        let hadAgentFile = hasAgentFile
        let newState = currentState(refusal: install())
        switch newState {
        case .notLoaded(let reason) where !hadAgentFile:
            // Left there, launchd would load it at the next login, against what the menu says.
            removeFiles()
            return .notTaken(reason: reason ?? "launchd does not have it")
        case .notTaken:
            // The script may have been written before the agent could not be.
            removeFiles()
            return newState
        default:
            // One that was there before stays, even if launchd refuses it now: the player may have
            // turned it off in System Settings, and could not turn it on there without its file.
            return newState
        }
    }

    private func turnOff() -> OpenWithLeagueState {
        guard appURL.pathExtension == "app" else {
            return currentState(refusal: nil)
        }
        unload()
        removeFiles()
        return currentState(refusal: nil)
    }

    /// Puts the files of an agent that is there in order: this build's script and this app's place.
    /// The copy of the app that was opened last is the one the agent opens.
    ///
    /// launchd is to read them anew only if it has the agent. One it does not have was turned off in
    /// System Settings, or is still to be allowed there, and macOS does not reliably say so of an
    /// agent written by hand; were it loaded here, the app would undo that at each start. If launchd
    /// lost it for another reason, it reads the file itself at the next login.
    private func repair() -> OpenWithLeagueState {
        let foundState = currentState(refusal: nil)
        guard
            canBeOpened, hasAgentFile, let installation = try? installationOfThisApp(),
            installation != OpenWithLeagueInstallation(files: files)
        else {
            return foundState
        }
        return currentState(refusal: foundState == .on ? install() : writeFiles())
    }

    private func installationOfThisApp() throws -> OpenWithLeagueInstallation {
        let scriptURL = appURL.appendingPathComponent("Contents/Resources/open_with_league.sh", isDirectory: false)
        return OpenWithLeagueInstallation(
            agent: OpenWithLeagueAgent(appURL: appURL, files: files),
            script: try String(contentsOf: scriptURL, encoding: .utf8)
        )
    }

    /// Writes the files and has launchd load the agent.
    ///
    /// - Returns: Why it could not be done; nil when launchd says it was.
    private func install() -> String? {
        // First, for launchd keeps what it has read, and a script that runs while the agent's file is
        // missing takes the other files away.
        unload()
        if let writeFailure = writeFiles() {
            return writeFailure
        }
        let exitStatus = launchctl(["bootstrap", sessionTarget, files.agentURL.path])
        return exitStatus == 0 ? nil : "launchctl \(exitStatus)"
    }

    /// Writes this build's script and the agent that opens this app.
    ///
    /// - Returns: Why it could not be done; nil when it was.
    private func writeFiles() -> String? {
        do {
            try installationOfThisApp().write(to: files)
            return nil
        } catch {
            return "its files could not be written: \(error.localizedDescription)"
        }
    }

    /// Has launchd let the agent go, and waits until it has: it takes none of the same name before.
    private func unload() {
        guard isLoaded else {
            return
        }
        _ = launchctl(["bootout", agentTarget])
        var checkCount = 0
        while checkCount < Self.mostUnloadChecks && isLoaded {
            usleep(Self.microsecondsBetweenUnloadChecks)
            checkCount += 1
        }
    }

    private func removeFiles() {
        for fileURL in [files.agentURL, files.programURL, files.noteURL] {
            try? FileManager.default.removeItem(at: fileURL)
        }
    }

    private static func runLaunchctl(_ arguments: [String]) -> Int32 {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        process.arguments = arguments
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
        } catch {
            return -1
        }
        process.waitUntilExit()
        return process.terminationStatus
    }
}
