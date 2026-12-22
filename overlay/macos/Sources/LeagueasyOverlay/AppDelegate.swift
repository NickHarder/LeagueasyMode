import AppKit
import Carbon.HIToolbox
import OverlayCore
import ServiceManagement

/// Does nothing with a signal: what `quitOnTerminateSignal` has SIGTERM call. A function of its
/// own, for it runs on whichever thread the signal reaches, not on the app delegate's main actor.
private func takeNoAction(onSignal signalNumber: Int32) {}

/// The app: a menu bar item, the overlay panel, the engine it starts and the show/hide shortcut.
/// It runs on the main thread, as AppKit does.
@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private static let toggleShortcutDescription = "⌃⌥⌘L"
    private static let toggleHotKeyIdentifier: UInt32 = 1
    private static let reportShortcutDescription = "⌃⌥⌘R"
    private static let reportHotKeyIdentifier: UInt32 = 2
    // ⌃⌥C copies the last game's closing line for the player to paste; nothing is sent to chat.
    private static let copyShortcutDescription = "⌃⌥C"
    private static let copyHotKeyIdentifier: UInt32 = 3
    // ⌃⌥1 to ⌃⌥5 pick an enemy in role order; ⌃⌥F, ⌃⌥D and ⌃⌥R name the spell they used.
    private static let firstPickHotKeyIdentifier: UInt32 = 10
    private static let firstSpellHotKeyIdentifier: UInt32 = 20
    private static let markModifiers = UInt32(controlKey | optionKey)
    private static let pickKeys: [(keyCode: UInt32, enemySlot: Int)] = [
        (UInt32(kVK_ANSI_1), 1),
        (UInt32(kVK_ANSI_2), 2),
        (UInt32(kVK_ANSI_3), 3),
        (UInt32(kVK_ANSI_4), 4),
        (UInt32(kVK_ANSI_5), 5),
    ]
    private static let spellKeys: [(keyCode: UInt32, spell: MarkedSpell)] = [
        (UInt32(kVK_ANSI_F), .flash),
        (UInt32(kVK_ANSI_D), .summoner),
        (UInt32(kVK_ANSI_R), .ultimate),
    ]
    // The update check: whether the player wants it (on unless turned off), and when it last asked.
    private static let checksForUpdatesKey = "checksForUpdates"
    // Whether a newer build is installed without asking, once no game is on screen (on unless
    // turned off), and the build an install started, to say so after the restart.
    private static let installsUpdatesKey = "installsUpdatesAutomatically"
    private static let installingBuildKey = "installingBuild"
    private static let lastUpdateCheckKey = "lastUpdateCheck"
    // Whether the How to use page was opened by itself once, on the first start.
    private static let hasShownHowToUseKey = "hasShownHowToUse"
    // How often the app sees whether a check is due; the check itself is at most once a day.
    private static let updateTimerSeconds: TimeInterval = 60 * 60
    // How often the app looks for League's window, which can move, resize or change screens.
    private static let gameWindowTimerSeconds: TimeInterval = 2

    private var statusItem: NSStatusItem?
    private var overlayPanel: OverlayPanel?
    private var engineProcess: EngineProcess?
    private var toggleHotKey: GlobalHotKey?
    private var reportHotKey: GlobalHotKey?
    private var copyHotKey: GlobalHotKey?
    private var copyPresses = CopyPresses()
    private lazy var toastPanel = ToastPanel()
    private var markHotKeys: [GlobalHotKey] = []
    // Whether the marking keys were asked for, as they are only while a game runs; apart from
    // `markHotKeys`, which is empty too when another app has every one of them.
    private var areMarkHotKeysRegistered = false
    private var reportKeyPresses = ReportKeyPresses()
    private var markSequence = MarkSequence()
    private var overlayURL: URL?
    private var levelChoice = WindowLevelChoice.initialChoice
    private var isOverlayShown = true
    private var isEditingLayout = false
    // When edit mode was turned on; it ends by itself after `LayoutEditing.timeLimit`.
    private var editingStartedAt: Date?
    private var engineStatusText = "Engine: starting…"
    // Which build this is (`BuildInfo`), shown in the menu and handed to the engine.
    private let buildInfo = BuildInfo(infoDictionary: Bundle.main.infoDictionary)
    // This run's engine log; nil when it could not be made.
    private var engineLogURL: URL?
    private var pageState = OverlayPageState.waiting
    // How many times the overlay found itself holding the keyboard and gave it back to the game.
    private var keyboardHandBackCount = 0
    // How many times the app itself became the active app, which takes the keyboard from the game.
    private var appActivationCount = 0
    private var availableRelease: AvailableRelease?
    // A newer build CI published from main, which "Install update" puts in place.
    private var availableBuild: AvailableBuild?
    // What became of the last install, for the menu; nil before the first.
    private var updateStatusText: String?
    private var isInstallingUpdate = false
    // Whether an install was allowed to put its build in place of the app; a second one is refused.
    private var isReplacingApp = false
    // A build whose automatic install failed is not tried again by itself, or only after a while
    // when the failure was the network's (`FailedInstalls`); the menu still offers it.
    private var failedInstalls = FailedInstalls()
    private var updateTimer: Timer?
    private var gamePlacement: GamePlacement?
    // The level that clears League's window when League raised it (borderless can); else nil.
    private var gameWindowLevel: Int?
    private var gameWindowTimer: Timer?
    // How often a stopped engine is started again; none once the app is quitting.
    private var restartPolicy = EngineRestartPolicy()
    // When the running engine was started, until it announces its address; nil otherwise.
    private var engineStartedAt: Date?
    // When an engine that did not announce its address was asked to stop, until it has; nil otherwise.
    private var engineAskedToStopAt: Date?
    private var isTerminating = false
    // Whether an update has put a new build in place and starts it once this one has quit.
    private var isRestartedByUpdate = false
    // "Open with League", what was last seen of it, and its item in the menu made last.
    private let openWithLeague = OpenWithLeagueSwitch.ofRunningApp()
    private var openWithLeagueState = OpenWithLeagueState.unavailable
    private weak var openWithLeagueItem: NSMenuItem?
    // The change or the look under way, which the next one waits for.
    private var openWithLeagueTask: Task<Void, Never>?
    // Hears SIGTERM, to quit as from the menu; kept so that it goes on hearing.
    private var terminateSignalSource: (any DispatchSourceSignal)?
    // What became of the last problem report, for the menu; nil before the first.
    private var reportStatusText: String?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let (placement, levelAboveGame) = Self.currentGameWindow()
        let panel = OverlayPanel(screenFrame: placement.frame)
        panel.place(at: levelChoice, atLeast: levelAboveGame)
        panel.onEscape = { [weak self] in
            self?.endEditingLayout()
        }
        panel.onPageStateChange = { [weak self] pageState in
            self?.pageStateDidChange(pageState)
        }
        panel.onKeyboardHandedBack = { [weak self] in
            self?.keyboardWasHandedBack()
        }
        panel.onRoastLinePicked = { [weak self] text in
            self?.copyPickedLine(text)
        }
        overlayPanel = panel
        gamePlacement = placement
        gameWindowLevel = levelAboveGame
        statusItem = makeStatusItem()
        toggleHotKey = GlobalHotKey(
            identifier: Self.toggleHotKeyIdentifier,
            keyCode: UInt32(kVK_ANSI_L),
            modifiers: UInt32(cmdKey | optionKey | controlKey)
        ) { [weak self] in
            self?.shortcutPressed()
        }
        if toggleHotKey == nil {
            NSLog("LeagueasyMode: the shortcut %@ is taken; use the menu", Self.toggleShortcutDescription)
        }
        reportHotKey = GlobalHotKey(
            identifier: Self.reportHotKeyIdentifier,
            keyCode: UInt32(kVK_ANSI_R),
            modifiers: UInt32(cmdKey | optionKey | controlKey)
        ) { [weak self] in
            self?.reportKeyPressed()
        }
        if reportHotKey == nil {
            NSLog("LeagueasyMode: the shortcut %@ is taken; use the menu", Self.reportShortcutDescription)
        }
        copyHotKey = GlobalHotKey(
            identifier: Self.copyHotKeyIdentifier,
            keyCode: UInt32(kVK_ANSI_C),
            modifiers: Self.markModifiers
        ) { [weak self] in
            self?.copyClosingLine()
        }
        if copyHotKey == nil {
            NSLog("LeagueasyMode: the shortcut %@ is taken by another app", Self.copyShortcutDescription)
        }
        updateMarkHotKeys()
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(screensDidChange(_:)),
            name: NSApplication.didChangeScreenParametersNotification,
            object: nil
        )
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(menuDidOpen(_:)),
            name: NSMenu.didBeginTrackingNotification,
            object: nil
        )
        quitOnTerminateSignal()
        openWithLeague.noteStart(at: Date())
        changeOpenWithLeague(.repair)
        startEngine()
        UserDefaults.standard.register(defaults: [Self.checksForUpdatesKey: true, Self.installsUpdatesKey: true])
        sayWhetherAnUpdateWasInstalled()
        // At each start, whatever the last check: a fix is usually waiting when the app is opened.
        checkForUpdates(isForced: true)
        updateTimer = Timer.scheduledTimer(
            timeInterval: Self.updateTimerSeconds,
            target: self,
            selector: #selector(updateTimerFired(_:)),
            userInfo: nil,
            repeats: true
        )
        gameWindowTimer = Timer.scheduledTimer(
            timeInterval: Self.gameWindowTimerSeconds,
            target: self,
            selector: #selector(gameWindowTimerFired(_:)),
            userInfo: nil,
            repeats: true
        )
    }

    /// Counts each time the app became the active app, for the menu and a problem report: an
    /// active app has the keyboard, which the game then lacks (`AppActivation`).
    func applicationDidBecomeActive(_ notification: Notification) {
        appActivationCount += 1
        NSLog("LeagueasyMode: the app became the active app (%ld so far)", appActivationCount)
        statusItem?.menu = makeMenu()
    }

    /// Shows an alert in front of every app, then gives the front back to the app that had it,
    /// which during a game is League: without this the app stayed active after its alert closed,
    /// and the game's keys went nowhere.
    private func runModalInFront(_ alert: NSAlert) -> NSApplication.ModalResponse {
        let previousFrontApp = NSWorkspace.shared.frontmostApplication
        NSApp.activate(ignoringOtherApps: true)
        let response = alert.runModal()
        if let previousFrontApp, previousFrontApp != NSRunningApplication.current {
            _ = previousFrontApp.activate(options: [])
        }
        return response
    }

    func applicationWillTerminate(_ notification: Notification) {
        isTerminating = true
        openWithLeague.write(.ofEnding(isRestartedByUpdate: isRestartedByUpdate), at: Date())
        engineProcess?.stop()
    }

    /// Quits as from the menu when the app is sent SIGTERM (`kill`, a shutdown, the smoke test),
    /// so that its engine is asked to stop too. The signal alone ends the app at once, without
    /// `applicationWillTerminate`, and left the engine running with no app.
    private func quitOnTerminateSignal() {
        // The source below hears the signal; the handler only keeps it from ending the app. Not
        // SIG_IGN: the programs the app starts would inherit that, and `uv` then went on with its
        // download when asked to stop. A handler is not inherited.
        _ = signal(SIGTERM, takeNoAction)
        let signalSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        signalSource.setEventHandler {
            // The main queue runs on the main thread, where AppKit's calls belong.
            MainActor.assumeIsolated {
                NSApp.terminate(nil)
            }
        }
        signalSource.resume()
        terminateSignalSource = signalSource
    }

    // MARK: - The engine

    private func startEngine() {
        guard
            let command = EngineCommand.choose(
                environment: ProcessInfo.processInfo.environment,
                contentsURL: Bundle.main.bundleURL.appendingPathComponent("Contents"),
                sourceFileURL: URL(fileURLWithPath: #filePath),
                homeDirectory: FileManager.default.homeDirectoryForCurrentUser
            )
        else {
            updateEngineStatus(
                "Engine: not found (no bundled engine; set \(RepositoryLocator.overrideVariable))"
            )
            return
        }
        let logDirectory = EngineLog.directory(homeDirectory: FileManager.default.homeDirectoryForCurrentUser)
        engineLogURL = try? EngineLog.startNewLog(in: logDirectory)
        let process = EngineProcess(
            command: command,
            logURL: engineLogURL,
            extraEnvironment: [
                "LEAGUEASYMODE_BUILD": buildInfo.label,
                "LEAGUEASYMODE_ENGINE_LOG": engineLogURL?.path ?? "",
            ],
            onOverlayURL: { [weak self] overlayURL in
                self?.engineDidAnnounce(overlayURL)
            },
            onExit: { [weak self] exitStatus in
                self?.engineDidStop(exitStatus: exitStatus)
            }
        )
        do {
            try process.start()
            engineProcess = process
            engineStartedAt = Date()
            updateEngineStatus("Engine: starting…")
        } catch {
            updateEngineStatus("Engine: could not start uv (\(error.localizedDescription))")
        }
    }

    private func engineDidAnnounce(_ overlayURL: URL) {
        self.overlayURL = overlayURL
        engineStartedAt = nil
        engineAskedToStopAt = nil
        // A page loaded afresh is out of edit mode; so is the app.
        isEditingLayout = false
        editingStartedAt = nil
        overlayPanel?.setEditingLayout(false)
        overlayPanel?.loadOverlay(from: overlayURL)
        if isOverlayShown {
            overlayPanel?.showOverlay()
        }
        updateEngineStatus("Engine: running")
        showHowToUseOnce(overlayURL: overlayURL)
    }

    /// Opens the How to use page the first time the engine is up, and never again by itself.
    private func showHowToUseOnce(overlayURL: URL) {
        guard
            !UserDefaults.standard.bool(forKey: Self.hasShownHowToUseKey),
            let pageURL = EnginePage.howToUse.url(overlayURL: overlayURL)
        else {
            return
        }
        UserDefaults.standard.set(true, forKey: Self.hasShownHowToUseKey)
        NSWorkspace.shared.open(pageURL)
    }

    /// Starts a stopped engine again, unless the app is quitting: after a wait that grows with
    /// each restart, and every few minutes once it has stopped too often (`EngineRestartPolicy`);
    /// its log holds why it stopped, in the previous run's file.
    private func engineDidStop(exitStatus: Int32) {
        engineProcess = nil
        overlayURL = nil
        engineStartedAt = nil
        engineAskedToStopAt = nil
        guard !isTerminating else {
            return
        }
        let nextStart = restartPolicy.nextStart(afterStopAt: Date())
        updateEngineStatus(EngineRestartPolicy.stoppedText(exitStatus: exitStatus, nextStart: nextStart))
        Timer.scheduledTimer(
            timeInterval: nextStart.delaySeconds,
            target: self,
            selector: #selector(engineRestartTimerFired(_:)),
            userInfo: nil,
            repeats: false
        )
    }

    @objc private func engineRestartTimerFired(_ timer: Timer) {
        if !isTerminating && engineProcess == nil {
            startEngine()
        }
    }

    /// The menu's "Start engine", shown while no engine runs: starts one without the wait.
    @objc private func startEngineFromMenu(_ sender: NSMenuItem) {
        if !isTerminating && engineProcess == nil {
            startEngine()
        }
    }

    /// Stops an engine that has not announced its address in time (`EngineRestartPolicy`), for good
    /// when it still runs a while after it was asked; its stopping starts it again as any other
    /// stop does.
    private func stopAnEngineThatDoesNotAnnounce() {
        if let engineAskedToStopAt, EngineRestartPolicy.hasStopTimedOut(askedAt: engineAskedToStopAt, now: Date()) {
            self.engineAskedToStopAt = nil
            engineProcess?.endForGood()
            return
        }
        guard
            let engineStartedAt,
            overlayURL == nil,
            EngineRestartPolicy.hasAnnounceTimedOut(startedAt: engineStartedAt, now: Date())
        else {
            return
        }
        self.engineStartedAt = nil
        engineAskedToStopAt = Date()
        updateEngineStatus(EngineRestartPolicy.announceTimeoutText)
        engineProcess?.stop()
    }

    private func updateEngineStatus(_ statusText: String) {
        engineStatusText = statusText
        statusItem?.menu = makeMenu()
    }

    private func pageStateDidChange(_ newPageState: OverlayPageState) {
        pageState = newPageState
        statusItem?.menu = makeMenu()
    }

    private func keyboardWasHandedBack() {
        keyboardHandBackCount += 1
        NSLog("LeagueasyMode: the overlay held the keyboard outside edit mode; handed it back")
        statusItem?.menu = makeMenu()
    }

    // MARK: - Updates and login

    /// The app's version, from its bundle; nil when it is not a bundle, as from `swift run`, which a
    /// clone updates instead.
    private static var appVersion: ReleaseVersion? {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String).flatMap { ReleaseVersion($0) }
    }

    private static var isBundledApp: Bool {
        Bundle.main.bundleURL.pathExtension == "app"
    }

    private var checksForUpdates: Bool {
        UserDefaults.standard.bool(forKey: Self.checksForUpdatesKey)
    }

    private func checkForUpdatesIfDue() {
        checkForUpdates(isForced: false)
    }

    /// Asks GitHub for the latest release and the newest build, when the player allows it and a
    /// day has passed since the last time, or at once when forced; the player asking from the menu
    /// is allowed even with the daily check off. A failed request waits for the next check.
    private func checkForUpdates(isForced: Bool, isAskedFor: Bool = false) {
        let lastCheckedAt = UserDefaults.standard.object(forKey: Self.lastUpdateCheckKey) as? Date
        guard
            checksForUpdates || isAskedFor,
            let appVersion = Self.appVersion,
            isForced || UpdateCheck.isDue(lastCheckedAt: lastCheckedAt, now: Date())
        else {
            return
        }
        checkForBuilds(appVersion: appVersion)
        UserDefaults.standard.set(Date(), forKey: Self.lastUpdateCheckKey)
        let request = UpdateCheck.request(appVersion: appVersion)
        // On the main actor, as this method is; the request itself waits without holding it.
        Task { [weak self] in
            do {
                let (data, response) = try await URLSession.shared.data(for: request)
                guard let httpResponse = response as? HTTPURLResponse, httpResponse.statusCode == 200 else {
                    return
                }
                self?.didFindRelease(UpdateCheck.newerRelease(answer: data, appVersion: appVersion))
            } catch {
                NSLog("LeagueasyMode: the update check did not reach GitHub: %@", error.localizedDescription)
            }
        }
    }

    /// Asks GitHub for the builds CI published from main, for "Install update".
    private func checkForBuilds(appVersion: ReleaseVersion) {
        let request = BuildUpdateCheck.request(appVersion: appVersion)
        let appBuildNumber = buildInfo.ciBuildNumber
        Task { [weak self] in
            do {
                let (data, response) = try await URLSession.shared.data(for: request)
                guard let httpResponse = response as? HTTPURLResponse, httpResponse.statusCode == 200 else {
                    self?.buildCheckDidFail()
                    return
                }
                self?.didFindBuild(
                    BuildUpdateCheck.newerBuild(answer: data, appVersion: appVersion, appBuildNumber: appBuildNumber)
                )
            } catch {
                NSLog("LeagueasyMode: the build check did not reach GitHub: %@", error.localizedDescription)
                self?.buildCheckDidFail()
            }
        }
    }

    private func didFindBuild(_ build: AvailableBuild?) {
        availableBuild = build
        // A line saying a build was just installed stays until the player checks again.
        let saysInstalled = updateStatusText?.hasSuffix(" installed") == true
        if !isInstallingUpdate && !(saysInstalled && build == nil) {
            let checkedAt = Date().formatted(date: .omitted, time: .shortened)
            updateStatusText = build == nil ? "Update: this is the newest build (checked \(checkedAt))" : nil
        }
        statusItem?.menu = makeMenu()
        installAutomaticallyIfPossible()
    }

    private var installsUpdatesAutomatically: Bool {
        UserDefaults.standard.bool(forKey: Self.installsUpdatesKey)
    }

    /// Installs the newer build without asking, when the player allows it and no game is on screen
    /// (`AutomaticUpdate`); otherwise it waits, and the game window's timer asks again. A tagged
    /// release never moves itself onto a build of main (`UpdateChannel`); its menu still offers it.
    private func installAutomaticallyIfPossible() {
        guard
            let build = availableBuild,
            buildInfo.updateChannel.installsAutomatically(buildOf: AvailableBuild.channel),
            failedInstalls.mayInstallByItself(buildNumber: build.buildNumber, at: Date()),
            AutomaticUpdate.canInstallNow(
                isOn: installsUpdatesAutomatically,
                placement: gamePlacement,
                isGameRunning: Self.isLeaguesGameRunning,
                isEditingLayout: isEditingLayout,
                isInstalling: isInstallingUpdate
            )
        else {
            return
        }
        startInstalling(build, wasConfirmedByPlayer: false)
    }

    /// Whether a game is on: League's game window is on screen, looked for anew, or its app runs.
    private var isGameRunningOrOnScreen: Bool {
        if case .mainScreen = Self.currentGameWindow().placement {
            return Self.isLeaguesGameRunning
        }
        return true
    }

    /// What an install does now that its build is ready (`UpdateReplacement`): asked immediately
    /// before the app is replaced, since a game may have started during the download.
    private func replaceDecision(wasConfirmedByPlayer: Bool) -> UpdateReplaceDecision {
        let decision = UpdateReplacement.decision(
            isGameRunning: isGameRunningOrOnScreen,
            isAnotherInstallInProgress: isReplacingApp || isTerminating,
            isDownloadFinished: true,
            wasConfirmedByPlayer: wasConfirmedByPlayer
        )
        if decision == .replaceNow {
            isReplacingApp = true
        }
        return decision
    }

    /// Whether League's game app runs, its window on screen or not: in another Space or behind
    /// another app, the window list does not show it.
    private static var isLeaguesGameRunning: Bool {
        NSWorkspace.shared.runningApplications.contains { app in
            [app.localizedName, app.executableURL?.lastPathComponent]
                .compactMap { $0 }
                .contains { GameWindowLocator.isGameApp(named: $0) }
        }
    }

    /// After a restart, says which build an install put in place, or that it did not take.
    private func sayWhetherAnUpdateWasInstalled() {
        let installingBuild = UserDefaults.standard.object(forKey: Self.installingBuildKey) as? Int
        guard let installingBuild else {
            return
        }
        UserDefaults.standard.removeObject(forKey: Self.installingBuildKey)
        updateStatusText =
            installingBuild == buildInfo.ciBuildNumber
            ? "Update: build \(installingBuild) installed"
            : "Update: build \(installingBuild) did not start; this is build \(buildInfo.ciBuildNumber.map(String.init) ?? "?")"
    }

    @objc private func toggleAutomaticInstall(_ sender: NSMenuItem) {
        UserDefaults.standard.set(!installsUpdatesAutomatically, forKey: Self.installsUpdatesKey)
        statusItem?.menu = makeMenu()
        installAutomaticallyIfPossible()
    }

    private func buildCheckDidFail() {
        if !isInstallingUpdate {
            updateStatusText = "Update: GitHub could not be asked; the next check tries again"
        }
        statusItem?.menu = makeMenu()
    }

    @objc private func checkForUpdatesNow(_ sender: NSMenuItem) {
        updateStatusText = "Update: checking…"
        checkForUpdates(isForced: true, isAskedFor: true)
        statusItem?.menu = makeMenu()
    }

    /// Asks, then downloads the newer build, puts it in place of this app, starts it and quits.
    @objc private func installUpdate(_ sender: NSMenuItem) {
        guard let build = availableBuild, !isInstallingUpdate else {
            return
        }
        let alert = NSAlert()
        alert.messageText = "Install build \(build.buildNumber)?"
        alert.informativeText =
            "LeagueasyMode downloads it, replaces itself and starts again. A game keeps running; "
            + "the overlay is back a few seconds later."
        alert.addButton(withTitle: "Install")
        alert.addButton(withTitle: "Cancel")
        guard runModalInFront(alert) == .alertFirstButtonReturn else {
            return
        }
        // Asked again after the answer: an install may have started while the question was open.
        let decisionBeforeDownload = UpdateReplacement.decision(
            isGameRunning: isGameRunningOrOnScreen,
            isAnotherInstallInProgress: isInstallingUpdate,
            isDownloadFinished: false,
            wasConfirmedByPlayer: true
        )
        guard decisionBeforeDownload != .refuse else {
            return
        }
        startInstalling(build, wasConfirmedByPlayer: true)
    }

    /// Downloads a build, puts it in place of this app, starts it and quits; unless, with the
    /// build ready, a game has started that the player did not agree to interrupt.
    private func startInstalling(_ build: AvailableBuild, wasConfirmedByPlayer: Bool) {
        isInstallingUpdate = true
        updateStatusText = "Update: downloading build \(build.buildNumber)…"
        statusItem?.menu = makeMenu()
        // The running app, or Applications for one macOS runs from a read-only copy.
        let appURL = UpdateTarget.installURL(runningAppURL: Bundle.main.bundleURL)
        Task { [weak self] in
            do {
                try await UpdateInstaller.install(
                    build,
                    over: appURL,
                    replaceDecision: { [weak self] in
                        self?.replaceDecision(wasConfirmedByPlayer: wasConfirmedByPlayer) ?? .refuse
                    }
                )
                UserDefaults.standard.set(build.buildNumber, forKey: Self.installingBuildKey)
                try UpdateInstaller.startAgain(appURL)
                self?.isRestartedByUpdate = true
                NSApp.terminate(nil)
            } catch UpdateInstaller.InstallError.waitsForTheGame {
                self?.updateDidWait(buildNumber: build.buildNumber)
            } catch UpdateInstaller.InstallError.anotherInstall {
                // The other install has the app and says what becomes of it; this one says nothing.
                NSLog("LeagueasyMode: a second install of build %ld was refused", build.buildNumber)
            } catch {
                self?.updateDidFail(error, buildNumber: build.buildNumber)
            }
        }
    }

    /// A game started during the download: nothing was replaced, and the game window's timer
    /// starts the install again once no game runs.
    private func updateDidWait(buildNumber: Int) {
        isInstallingUpdate = false
        updateStatusText = UpdateReplacement.waitingText(buildNumber: buildNumber)
        statusItem?.menu = makeMenu()
    }

    private func updateDidFail(_ error: any Error, buildNumber: Int) {
        isInstallingUpdate = false
        isReplacingApp = false
        let isPassingFailure = FailedInstalls.isPassing(
            isNetworkError: error is URLError,
            downloadStatusCode: (error as? UpdateInstaller.InstallError)?.downloadStatusCode
        )
        failedInstalls.installDidFail(buildNumber: buildNumber, isPassing: isPassingFailure, at: Date())
        updateStatusText = "Update: not installed (\(error.localizedDescription))"
        NSLog("LeagueasyMode: the update was not installed: %@", error.localizedDescription)
        statusItem?.menu = makeMenu()
    }

    private func didFindRelease(_ release: AvailableRelease?) {
        availableRelease = release
        statusItem?.menu = makeMenu()
    }

    /// Every hour: the release check when a day has passed, and the builds of main, which come
    /// with every merge.
    @objc private func updateTimerFired(_ timer: Timer) {
        if checksForUpdates, UpdateCheck.isDue(
            lastCheckedAt: UserDefaults.standard.object(forKey: Self.lastUpdateCheckKey) as? Date, now: Date()
        ) {
            checkForUpdatesIfDue()
        } else if checksForUpdates, let appVersion = Self.appVersion {
            checkForBuilds(appVersion: appVersion)
        }
    }

    @objc private func toggleUpdateCheck(_ sender: NSMenuItem) {
        UserDefaults.standard.set(!checksForUpdates, forKey: Self.checksForUpdatesKey)
        if !checksForUpdates {
            availableRelease = nil
        }
        checkForUpdatesIfDue()
        statusItem?.menu = makeMenu()
    }

    @objc private func openReleasePage(_ sender: NSMenuItem) {
        if let availableRelease {
            NSWorkspace.shared.open(availableRelease.pageURL)
        }
    }

    private var loginItemState: LoginItemState {
        LoginItemState(status: SMAppService.mainApp.status, isBundledApp: Self.isBundledApp)
    }

    /// Asks macOS to open the app at login, or to stop. The first time, macOS may want the player
    /// to allow it in System Settings, which this then opens.
    @objc private func toggleOpenAtLogin(_ sender: NSMenuItem) {
        do {
            switch loginItemState {
            case .on, .needsApproval:
                try SMAppService.mainApp.unregister()
            case .off:
                try SMAppService.mainApp.register()
            case .unavailable:
                return
            }
        } catch {
            NSLog("LeagueasyMode: open at login did not change: %@", error.localizedDescription)
        }
        if loginItemState == .needsApproval {
            SMAppService.openSystemSettingsLoginItems()
        }
        statusItem?.menu = makeMenu()
    }

    /// Turns "Open with League" on or off, whichever its item offers.
    @objc private func toggleOpenWithLeague(_ sender: NSMenuItem) {
        if let change = openWithLeagueState.changeWhenChosen {
            changeOpenWithLeague(change)
        }
    }

    /// Looks each time the menu opens whether the agent is there: the player may have deleted its
    /// file, or turned it off in System Settings.
    @objc private func menuDidOpen(_ notification: Notification) {
        changeOpenWithLeague(.look)
    }

    /// Makes a change to "Open with League", or looks at it, off the main thread, for it waits for
    /// launchd; one after the other, so that none undoes another.
    private func changeOpenWithLeague(_ change: OpenWithLeagueChange) {
        let earlierTask = openWithLeagueTask
        let openWithLeagueSwitch = openWithLeague
        openWithLeagueTask = Task { [weak self] in
            await earlierTask?.value
            let newState = await openWithLeagueSwitch.stateInBackground(after: change)
            self?.openWithLeagueDidChange(to: newState, after: change)
        }
    }

    private func openWithLeagueDidChange(to newState: OpenWithLeagueState, after change: OpenWithLeagueChange) {
        openWithLeagueState = newState.shown(after: openWithLeagueState)
        if change == .look {
            // The menu is open: its item is brought up to date where it is.
            if let openWithLeagueItem {
                showOpenWithLeague(on: openWithLeagueItem)
            }
            return
        }
        NSLog("LeagueasyMode: Open with League: %@", newState.statusText)
        if change == .turnOn && newState.isDecidedInSystemSettings {
            SMAppService.openSystemSettingsLoginItems()
        }
        statusItem?.menu = makeMenu()
    }

    private func showOpenWithLeague(on item: NSMenuItem) {
        item.title = openWithLeagueState.menuTitle
        item.state = openWithLeagueState.isChecked ? .on : .off
        // An item without an action is grey.
        item.action = openWithLeagueState.changeWhenChosen == nil ? nil : #selector(toggleOpenWithLeague(_:))
    }

    // MARK: - Marking cooldowns

    /// Whether a game is on, from where the overlay was last put and whether League's game app
    /// runs; the game window's timer keeps the placement current.
    private var isGameRunningOrLastSeenOnScreen: Bool {
        if case .some(.mainScreen) = gamePlacement {
            return Self.isLeaguesGameRunning
        }
        return gamePlacement != nil
    }

    /// Takes the marking keys when a game starts and lets them go when it is over, so that they
    /// are every other app's again outside a game (`MarkHotKeys`).
    private func updateMarkHotKeys() {
        let change = MarkHotKeys.change(
            isGameRunning: isGameRunningOrLastSeenOnScreen, areRegistered: areMarkHotKeysRegistered
        )
        switch change {
        case .register:
            registerMarkHotKeys()
            areMarkHotKeysRegistered = true
        case .unregister:
            // Letting a hot key go unregisters it.
            markHotKeys = []
            areMarkHotKeysRegistered = false
        case .keep:
            break
        }
    }

    private func registerMarkHotKeys() {
        let pickHotKeys = Self.pickKeys.enumerated().compactMap { offset, pickKey in
            GlobalHotKey(
                identifier: Self.firstPickHotKeyIdentifier + UInt32(offset),
                keyCode: pickKey.keyCode,
                modifiers: Self.markModifiers
            ) { [weak self] in
                self?.pickEnemy(slot: pickKey.enemySlot)
            }
        }
        let spellHotKeys = Self.spellKeys.enumerated().compactMap { offset, spellKey in
            GlobalHotKey(
                identifier: Self.firstSpellHotKeyIdentifier + UInt32(offset),
                keyCode: spellKey.keyCode,
                modifiers: Self.markModifiers
            ) { [weak self] in
                self?.markSpell(spellKey.spell)
            }
        }
        markHotKeys = pickHotKeys + spellHotKeys
        if markHotKeys.count < Self.pickKeys.count + Self.spellKeys.count {
            NSLog("LeagueasyMode: some ⌃⌥ marking shortcuts are taken by another app")
        }
    }

    private func pickEnemy(slot: Int) {
        markSequence.pickEnemy(slot: slot, atSeconds: ProcessInfo.processInfo.systemUptime)
    }

    private func markSpell(_ spell: MarkedSpell) {
        guard
            let mark = markSequence.markSpell(spell, atSeconds: ProcessInfo.processInfo.systemUptime),
            let overlayURL
        else {
            return
        }
        let request = MarkRequest.make(overlayURL: overlayURL, mark: mark)
        URLSession.shared.dataTask(with: request) { _, response, error in
            if let error {
                NSLog("LeagueasyMode: the mark did not reach the engine: %@", error.localizedDescription)
            } else if let httpResponse = response as? HTTPURLResponse, httpResponse.statusCode != 200 {
                NSLog("LeagueasyMode: the engine did not take the mark (HTTP %ld)", httpResponse.statusCode)
            }
        }.resume()
    }

    // MARK: - Copying the roast

    /// Copies the closing line the post-game window shows, or, pressed again within five seconds,
    /// the next take; a toast says what was copied. The player pastes it: nothing is sent to chat.
    private func copyClosingLine() {
        let laterTakes = copyPresses.press(atSeconds: ProcessInfo.processInfo.systemUptime)
        guard let overlayURL else {
            showToast(CopyOutcome.engineNotRunningText)
            return
        }
        let request = ClosingLineRequest.make(overlayURL: overlayURL, laterTakes: laterTakes)
        // On the main actor, as this method is; the request itself waits without holding it.
        Task { [weak self] in
            do {
                let (body, response) = try await URLSession.shared.data(for: request)
                let statusCode = (response as? HTTPURLResponse)?.statusCode ?? 0
                self?.closingLineDidArrive(statusCode: statusCode, body: body)
            } catch {
                self?.showToast(CopyOutcome.engineNotRunningText)
            }
        }
    }

    private func closingLineDidArrive(statusCode: Int, body: Data) {
        guard let line = CopyOutcome.line(statusCode: statusCode, body: body) else {
            showToast(CopyOutcome.toastText(failedWith: statusCode))
            return
        }
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        pasteboard.setString(line.text, forType: .string)
        showToast(CopyOutcome.toastText(copied: line))
    }

    /// Copies a line the player clicked on the overlay's roast card after a game; a toast says so.
    private func copyPickedLine(_ text: String) {
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        pasteboard.setString(text, forType: .string)
        showToast(CopyOutcome.toastText(copied: CopiedLine(text: text, take: 0)))
    }

    /// Shows a toast over League's window, or the screen, no lower than the overlay is.
    private func showToast(_ text: String) {
        let screenFrame = gamePlacement?.frame ?? NSScreen.main?.frame ?? .zero
        toastPanel.show(text, over: screenFrame, atLeast: overlayPanel?.level ?? .statusBar)
    }

    // MARK: - Problem reports

    /// Asks the player for an optional note, then for a report.
    @objc private func reportProblemFromMenu(_ sender: NSMenuItem) {
        let alert = NSAlert()
        alert.messageText = "Report a problem"
        alert.informativeText =
            "What went wrong? The report takes the engine's log, the status page and the game so far, "
            + "without anyone's name, and is sent with the games."
        let noteField = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 64))
        noteField.placeholderString = "Optional: what you saw"
        alert.accessoryView = noteField
        alert.addButton(withTitle: "Send report")
        alert.addButton(withTitle: "Cancel")
        alert.window.initialFirstResponder = noteField
        guard runModalInFront(alert) == .alertFirstButtonReturn else {
            return
        }
        sendProblemReport(note: noteField.stringValue)
    }

    /// The report key: the first press asks, in a toast that leaves the keyboard with the game,
    /// and a second press within a few seconds sends a report without a note (`ReportKeyPresses`).
    private func reportKeyPressed() {
        switch reportKeyPresses.press(atSeconds: ProcessInfo.processInfo.systemUptime) {
        case .askToConfirm:
            showToast(ReportKeyPresses.confirmText)
        case .send:
            sendProblemReport(note: "")
        }
    }

    /// Asks the engine for a problem report with the app's own lines, which it then sends.
    private func sendProblemReport(note: String) {
        guard let overlayURL else {
            reportDidFinish("Report: could not be made (the engine is not running)")
            return
        }
        let request: URLRequest
        do {
            request = try ProblemReportRequest.make(overlayURL: overlayURL, note: note, appFacts: appFacts)
        } catch {
            reportDidFinish("Report: could not be made (\(error.localizedDescription))")
            return
        }
        reportDidFinish("Report: being made…")
        // On the main actor, as this method is; the request itself waits without holding it.
        Task { [weak self] in
            do {
                let (_, response) = try await URLSession.shared.data(for: request)
                let statusCode = (response as? HTTPURLResponse)?.statusCode ?? 0
                if statusCode == 201 {
                    let sentAt = Date().formatted(date: .omitted, time: .shortened)
                    self?.reportDidFinish("Report: made at \(sentAt), being sent")
                } else {
                    self?.reportDidFinish("Report: could not be made (HTTP \(statusCode))")
                }
            } catch {
                self?.reportDidFinish("Report: could not be made (\(error.localizedDescription))")
            }
        }
    }

    /// Says how the report goes, in the menu and in a toast: the menu is out of sight in a game.
    private func reportDidFinish(_ statusText: String) {
        reportStatusText = statusText
        showToast(statusText)
        statusItem?.menu = makeMenu()
    }

    /// The app's own lines, which the engine cannot see, for a problem report.
    private var appFacts: [String: String] {
        var facts = [
            "build": buildInfo.label,
            "engine": engineStatusText,
            "page": pageState.menuText,
            "overlay": isOverlayShown ? "shown" : "hidden",
            "editing layout": isEditingLayout ? "yes" : "no",
            "window level": levelChoice.menuTitle,
            "open with League": openWithLeagueState.statusText,
            "macOS": ProcessInfo.processInfo.operatingSystemVersionString,
        ]
        if let gamePlacement {
            facts["game window"] = gamePlacement.menuText
        }
        if let gameWindowLevel {
            facts["raised above League's window"] = "level \(gameWindowLevel)"
        }
        if let keyboardText = KeyboardHandBack.menuText(handBackCount: keyboardHandBackCount) {
            facts["keyboard"] = keyboardText
        }
        if let activationText = AppActivation.menuText(activationCount: appActivationCount) {
            facts["app activations"] = activationText
        }
        return facts
    }

    // MARK: - The menu

    private func makeStatusItem() -> NSStatusItem {
        let newStatusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        newStatusItem.button?.image = NSImage(
            systemSymbolName: "scope", accessibilityDescription: "LeagueasyMode"
        )
        newStatusItem.menu = makeMenu()
        return newStatusItem
    }

    private func makeMenu() -> NSMenu {
        let menu = NSMenu()
        menu.addItem(Self.disabledItem("LeagueasyMode \(buildInfo.label)"))
        menu.addItem(Self.disabledItem(engineStatusText))
        if engineProcess == nil && !isTerminating {
            let startEngineItem = NSMenuItem(
                title: "Start engine", action: #selector(startEngineFromMenu(_:)), keyEquivalent: ""
            )
            startEngineItem.target = self
            menu.addItem(startEngineItem)
        }
        menu.addItem(Self.disabledItem(pageState.menuText))
        if let keyboardText = KeyboardHandBack.menuText(handBackCount: keyboardHandBackCount) {
            menu.addItem(Self.disabledItem(keyboardText))
        }
        if let activationText = AppActivation.menuText(activationCount: appActivationCount) {
            menu.addItem(Self.disabledItem(activationText))
        }
        if let gamePlacement {
            menu.addItem(Self.disabledItem(gamePlacement.menuText))
        }
        if let reportStatusText {
            menu.addItem(Self.disabledItem(reportStatusText))
        }
        menu.addItem(.separator())
        let showItem = NSMenuItem(
            title: "Show overlay (\(Self.toggleShortcutDescription))",
            action: #selector(toggleOverlayFromMenu(_:)),
            keyEquivalent: ""
        )
        showItem.target = self
        showItem.state = isOverlayShown ? .on : .off
        menu.addItem(showItem)
        if overlayURL != nil {
            let editItem = NSMenuItem(
                title: "Edit layout (Esc to finish)", action: #selector(toggleEditLayout(_:)), keyEquivalent: ""
            )
            editItem.target = self
            editItem.state = isEditingLayout ? .on : .off
            menu.addItem(editItem)
            let resetItem = NSMenuItem(
                title: "Reset layout", action: #selector(resetLayout(_:)), keyEquivalent: ""
            )
            resetItem.target = self
            menu.addItem(resetItem)
        } else {
            menu.addItem(Self.disabledItem("Edit layout"))
        }
        let levelItem = NSMenuItem(title: "Window level", action: nil, keyEquivalent: "")
        levelItem.submenu = makeLevelMenu()
        menu.addItem(levelItem)
        menu.addItem(.separator())
        let reportTitle = "Report a problem… (\(Self.reportShortcutDescription) twice sends one without a note)"
        if overlayURL != nil {
            let reportItem = NSMenuItem(
                title: reportTitle, action: #selector(reportProblemFromMenu(_:)), keyEquivalent: ""
            )
            reportItem.target = self
            menu.addItem(reportItem)
        } else {
            menu.addItem(Self.disabledItem(reportTitle))
        }
        if engineLogURL != nil {
            let logItem = NSMenuItem(title: "Open engine log", action: #selector(openEngineLog(_:)), keyEquivalent: "")
            logItem.target = self
            menu.addItem(logItem)
        } else {
            menu.addItem(Self.disabledItem("Open engine log"))
        }
        for page in EnginePage.allCases {
            if overlayURL != nil {
                let pageItem = NSMenuItem(
                    title: page.menuTitle, action: #selector(openEnginePage(_:)), keyEquivalent: ""
                )
                pageItem.target = self
                pageItem.representedObject = page.rawValue
                menu.addItem(pageItem)
            } else {
                menu.addItem(Self.disabledItem(page.menuTitle))
            }
        }
        menu.addItem(.separator())
        addUpdateAndLoginItems(to: menu)
        let quitItem = NSMenuItem(
            title: "Quit LeagueasyMode", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"
        )
        menu.addItem(quitItem)
        return menu
    }

    /// The items of a bundled app: a newer release, the update check's switch, open at login and
    /// open with League.
    private func addUpdateAndLoginItems(to menu: NSMenu) {
        guard Self.isBundledApp else {
            return
        }
        if let updateStatusText {
            menu.addItem(Self.disabledItem(updateStatusText))
        }
        if let availableBuild, !isInstallingUpdate {
            let buildItem = NSMenuItem(
                title: availableBuild.menuTitle, action: #selector(installUpdate(_:)), keyEquivalent: ""
            )
            buildItem.target = self
            menu.addItem(buildItem)
        }
        if let availableRelease {
            let releaseItem = NSMenuItem(
                title: availableRelease.menuTitle, action: #selector(openReleasePage(_:)), keyEquivalent: ""
            )
            releaseItem.target = self
            menu.addItem(releaseItem)
        }
        let checkNowItem = NSMenuItem(
            title: "Check for updates now", action: #selector(checkForUpdatesNow(_:)), keyEquivalent: ""
        )
        checkNowItem.target = self
        menu.addItem(checkNowItem)
        let updateItem = NSMenuItem(
            title: "Check for updates", action: #selector(toggleUpdateCheck(_:)), keyEquivalent: ""
        )
        updateItem.target = self
        updateItem.state = checksForUpdates ? .on : .off
        menu.addItem(updateItem)
        let automaticItem = NSMenuItem(
            title: "Install updates automatically (not during a game)",
            action: #selector(toggleAutomaticInstall(_:)),
            keyEquivalent: ""
        )
        automaticItem.target = self
        automaticItem.state = installsUpdatesAutomatically ? .on : .off
        menu.addItem(automaticItem)
        let loginState = loginItemState
        if loginState != .unavailable {
            let loginItem = NSMenuItem(
                title: loginState.menuTitle, action: #selector(toggleOpenAtLogin(_:)), keyEquivalent: ""
            )
            loginItem.target = self
            loginItem.state = loginState.isChecked ? .on : .off
            menu.addItem(loginItem)
        }
        if openWithLeagueState != .unavailable {
            let withLeagueItem = NSMenuItem(title: "", action: nil, keyEquivalent: "")
            withLeagueItem.target = self
            showOpenWithLeague(on: withLeagueItem)
            menu.addItem(withLeagueItem)
            openWithLeagueItem = withLeagueItem
        }
        menu.addItem(.separator())
    }

    private func makeLevelMenu() -> NSMenu {
        let levelMenu = NSMenu()
        for choice in WindowLevelChoice.allCases {
            let choiceItem = NSMenuItem(
                title: choice.menuTitle, action: #selector(chooseLevel(_:)), keyEquivalent: ""
            )
            choiceItem.target = self
            choiceItem.representedObject = choice.rawValue
            choiceItem.state = choice == levelChoice ? .on : .off
            levelMenu.addItem(choiceItem)
        }
        return levelMenu
    }

    private static func disabledItem(_ title: String) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        item.isEnabled = false
        return item
    }

    // MARK: - Actions

    /// The shortcut: ends edit mode when it is on, so that it always gives the mouse back to the
    /// game; otherwise shows or hides the overlay.
    private func shortcutPressed() {
        if isEditingLayout {
            endEditingLayout()
        } else {
            toggleOverlay()
        }
    }

    private func toggleOverlay() {
        isOverlayShown.toggle()
        if isOverlayShown {
            overlayPanel?.showOverlay()
        } else {
            // A hidden overlay takes no clicks, and edit mode ends with it.
            if isEditingLayout {
                endEditingLayout()
            }
            overlayPanel?.hideOverlay()
        }
        statusItem?.menu = makeMenu()
    }

    @objc private func toggleOverlayFromMenu(_ sender: NSMenuItem) {
        toggleOverlay()
    }

    /// Turns edit mode on or off: on, the overlay is tinted, takes clicks and its widgets can be
    /// dragged, until Escape, the shortcut, the menu or the time limit ends it.
    @objc private func toggleEditLayout(_ sender: NSMenuItem) {
        if isEditingLayout {
            endEditingLayout()
            return
        }
        if !isOverlayShown {
            toggleOverlay()
        }
        isEditingLayout = true
        editingStartedAt = Date()
        overlayPanel?.setEditingLayout(true)
        statusItem?.menu = makeMenu()
    }

    /// Ends edit mode: the overlay lets every click through to the game again.
    private func endEditingLayout() {
        isEditingLayout = false
        editingStartedAt = nil
        overlayPanel?.setEditingLayout(false)
        statusItem?.menu = makeMenu()
    }

    @objc private func resetLayout(_ sender: NSMenuItem) {
        overlayPanel?.resetLayout()
    }

    @objc private func chooseLevel(_ sender: NSMenuItem) {
        guard
            let rawValue = sender.representedObject as? String,
            let choice = WindowLevelChoice(rawValue: rawValue)
        else {
            return
        }
        levelChoice = choice
        overlayPanel?.place(at: choice, atLeast: gameWindowLevel)
        statusItem?.menu = makeMenu()
    }

    /// Opens this run's engine log in the app macOS opens logs with (Console).
    @objc private func openEngineLog(_ sender: NSMenuItem) {
        guard let engineLogURL else {
            return
        }
        NSWorkspace.shared.open(engineLogURL)
    }

    /// Opens one of the engine's pages in the default browser: a normal window, unlike the overlay.
    @objc private func openEnginePage(_ sender: NSMenuItem) {
        guard
            let rawValue = sender.representedObject as? String,
            let page = EnginePage(rawValue: rawValue),
            let overlayURL,
            let pageURL = page.url(overlayURL: overlayURL)
        else {
            return
        }
        NSWorkspace.shared.open(pageURL)
    }

    @objc private func screensDidChange(_ notification: Notification) {
        followGameWindow()
    }

    @objc private func gameWindowTimerFired(_ timer: Timer) {
        followGameWindow()
        updateMarkHotKeys()
        installAutomaticallyIfPossible()
        stopAnEngineThatDoesNotAnnounce()
        if let editingStartedAt, LayoutEditing.hasRunOut(startedAt: editingStartedAt, now: Date()) {
            endEditingLayout()
        }
    }

    /// Moves the overlay over League's window when it has moved, resized or changed screens.
    private func followGameWindow() {
        let (placement, levelAboveGame) = Self.currentGameWindow()
        if levelAboveGame != gameWindowLevel {
            gameWindowLevel = levelAboveGame
            overlayPanel?.place(at: levelChoice, atLeast: levelAboveGame)
        }
        guard placement != gamePlacement else {
            return
        }
        gamePlacement = placement
        overlayPanel?.cover(screenFrame: placement.frame)
        statusItem?.menu = makeMenu()
    }

    /// Where the overlay goes now: over League's game window when one is on screen, found by its
    /// owner's name and bounds, which need no permission; otherwise over the main screen. Also
    /// the level that clears the game's window, when League raised it.
    private static func currentGameWindow() -> (placement: GamePlacement, levelAbove: Int?) {
        let windowInfos =
            CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
            as? [[String: Any]] ?? []
        let windows = windowInfos.compactMap { ListedWindow(windowInfo: $0) }
        let gameWindow = GameWindowLocator.gameWindow(in: windows)
        let placement = GameWindowLocator.placement(
            gameWindow: gameWindow,
            screenFrames: NSScreen.screens.map(\.frame),
            titleBarHeight: titleBarHeight
        )
        return (placement, GameWindowLocator.levelAbove(gameWindow: gameWindow))
    }

    /// The height of an ordinary window's title bar, which League's window has when windowed.
    private static var titleBarHeight: CGFloat {
        let contentRect = NSRect(x: 0, y: 0, width: 100, height: 100)
        return NSWindow.frameRect(forContentRect: contentRect, styleMask: [.titled]).height - contentRect.height
    }
}
