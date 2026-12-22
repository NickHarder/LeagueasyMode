import Foundation

/// The request for a problem report, which the engine makes and sends with the games
/// (`problem_report.py`): the player's note, if they wrote one, and the app's own lines from its
/// menu, which the engine cannot see.
public enum ProblemReportRequest {
    public static let headerValue = "report"

    /// Returns the request that posts a report's note and the app's lines to `/report`.
    ///
    /// - Parameters:
    ///   - overlayURL: The overlay page's address, as the engine announced it.
    ///   - note: What the player wrote; empty when nothing.
    ///   - appFacts: The app's lines, by name.
    /// - Returns: The request.
    /// - Throws: An error of the JSON encoder, which strings never cause.
    public static func make(overlayURL: URL, note: String, appFacts: [String: String]) throws -> URLRequest {
        var request = URLRequest(url: overlayURL.appendingPathComponent("report"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(headerValue, forHTTPHeaderField: MarkRequest.headerName)
        request.httpBody = try JSONSerialization.data(withJSONObject: ["note": note, "app": appFacts])
        return request
    }
}

/// When a stopped engine is started again, and whether that is one of the quick restarts or the
/// slow retry after them (`EngineRestartPolicy`).
public struct EngineStart: Equatable, Sendable {
    /// How long the app waits before it starts the engine.
    public let delaySeconds: TimeInterval
    /// Whether the quick restarts are used up, so that this start is the slow retry.
    public let isSlowRetry: Bool

    public init(delaySeconds: TimeInterval, isSlowRetry: Bool) {
        self.delaySeconds = delaySeconds
        self.isSlowRetry = isSlowRetry
    }
}

/// When the app starts a stopped engine again: after a wait that doubles with each restart, at
/// most five times in ten minutes, so that an engine that cannot start does not start over and
/// over; after those, every five minutes, so that an engine whose trouble passes (no network for
/// its first start, a full disk) comes back by itself. Before, an engine that stopped ("Engine:
/// stopped (exit 1)") left the overlay empty until the app was quit and opened again, and so did
/// one that had used up its restarts. An engine that never announces its address is stopped after
/// ten minutes, and ended if it still runs 15 seconds later, which starts it again the same way.
public struct EngineRestartPolicy: Sendable {
    public static let mostRestarts = 5
    public static let window: TimeInterval = 10 * 60
    /// The wait before the first restart; each restart within the window waits twice as long.
    public static let firstRestartDelaySeconds: TimeInterval = 3
    /// The wait before each start once the quick restarts are used up.
    public static let slowRetrySeconds: TimeInterval = 5 * 60
    /// How long an engine may take to announce its address. Its first start downloads its
    /// dependencies and Python, a minute or so on a good line; ten minutes allows a slow one.
    public static let announceTimeoutSeconds: TimeInterval = 10 * 60
    /// How long an engine that was asked to stop for that may still run before it is ended.
    public static let stopTimeoutSeconds: TimeInterval = 15

    private var restartTimes: [Date] = []

    public init() {}

    /// Returns whether to start the engine again now, and counts it if so.
    ///
    /// - Parameter now: The time.
    /// - Returns: Whether to start it.
    public mutating func shouldRestart(at now: Date) -> Bool {
        restartTimes = restartTimes.filter { now.timeIntervalSince($0) < Self.window }
        guard restartTimes.count < Self.mostRestarts else {
            return false
        }
        restartTimes.append(now)
        return true
    }

    /// Returns when to start a stopped engine again, and counts a quick restart.
    ///
    /// - Parameter now: When the engine stopped.
    /// - Returns: A quick restart after 3, 6, 12, 24 and 48 seconds while fewer than five were
    ///   made in the last ten minutes; else the slow retry, five minutes from now.
    public mutating func nextStart(afterStopAt now: Date) -> EngineStart {
        let recentRestartCount = restartTimes.filter { now.timeIntervalSince($0) < Self.window }.count
        guard shouldRestart(at: now) else {
            return EngineStart(delaySeconds: Self.slowRetrySeconds, isSlowRetry: true)
        }
        let doublings = pow(2, Double(recentRestartCount))
        return EngineStart(delaySeconds: Self.firstRestartDelaySeconds * doublings, isSlowRetry: false)
    }

    /// Returns whether an engine that has not announced its address has had its time.
    ///
    /// - Parameters:
    ///   - startedAt: When the engine was started.
    ///   - now: The time.
    /// - Returns: Whether `announceTimeoutSeconds` have passed.
    public static func hasAnnounceTimedOut(startedAt: Date, now: Date) -> Bool {
        now.timeIntervalSince(startedAt) >= announceTimeoutSeconds
    }

    /// Returns whether an engine that was asked to stop has had its time.
    ///
    /// - Parameters:
    ///   - askedAt: When the engine was asked to stop.
    ///   - now: The time.
    /// - Returns: Whether `stopTimeoutSeconds` have passed.
    public static func hasStopTimedOut(askedAt: Date, now: Date) -> Bool {
        now.timeIntervalSince(askedAt) >= stopTimeoutSeconds
    }

    /// The menu's line for an engine that stopped.
    ///
    /// - Parameters:
    ///   - exitStatus: The engine's exit status.
    ///   - nextStart: When it is started again.
    /// - Returns: The line.
    public static func stoppedText(exitStatus: Int32, nextStart: EngineStart) -> String {
        guard nextStart.isSlowRetry else {
            return "Engine: stopped (exit \(exitStatus)); starting again\u{2026}"
        }
        let waitMinutes = Int((nextStart.delaySeconds / 60).rounded())
        return "Engine: stopped (exit \(exitStatus)) after repeated restarts; trying again in \(waitMinutes) minutes"
    }

    /// The menu's line for an engine that was stopped because it never announced its address.
    public static var announceTimeoutText: String {
        let timeoutMinutes = Int((announceTimeoutSeconds / 60).rounded())
        return "Engine: no address after \(timeoutMinutes) minutes; starting it again\u{2026}"
    }
}

/// What a press of the report key does.
public enum ReportKeyStep: Equatable, Sendable {
    /// Say that a second press sends a report.
    case askToConfirm
    /// Send the report.
    case send
}

/// The report key, ⌃⌥⌘R, sends a problem report only when pressed twice within a few seconds:
/// one press, which a slip of the hand can make, sent the game so far to the games' repository
/// with no question. The question is a toast, not an alert, which would take the keyboard from
/// the game.
public struct ReportKeyPresses: Sendable {
    /// How soon after the first press the second one sends the report.
    public static let confirmWithinSeconds: Double = 5
    /// What the toast says after the first press.
    public static let confirmText = "Press ⌃⌥⌘R again to send a problem report"

    private var askedAtSeconds: Double?

    public init() {}

    /// Counts a press.
    ///
    /// - Parameter atSeconds: When the key was pressed, on any steady clock.
    /// - Returns: `.send` for a press within `confirmWithinSeconds` of one that asked; else
    ///   `.askToConfirm`. A press after a report was sent asks again.
    public mutating func press(atSeconds: Double) -> ReportKeyStep {
        let secondsSinceAsked = askedAtSeconds.map { atSeconds - $0 }
        if let secondsSinceAsked, (0...Self.confirmWithinSeconds).contains(secondsSinceAsked) {
            askedAtSeconds = nil
            return .send
        }
        askedAtSeconds = atSeconds
        return .askToConfirm
    }
}
