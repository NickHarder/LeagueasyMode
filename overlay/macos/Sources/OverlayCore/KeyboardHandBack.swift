import Foundation

/// The overlay gives the keyboard back to the game whenever it finds itself holding it outside
/// edit mode; the menu says how often, so that a test on a Mac shows whether it happens.
public enum KeyboardHandBack {
    /// The menu's line for how often the keyboard was handed back.
    ///
    /// - Parameter handBackCount: How many times, since the app started.
    /// - Returns: The line; nil when it never happened.
    public static func menuText(handBackCount: Int) -> String? {
        switch handBackCount {
        case ..<1: nil
        case 1: "Keyboard: handed back to the game once"
        default: "Keyboard: handed back to the game \(handBackCount) times"
        }
    }
}

/// What the panel does when it finds itself holding the keyboard outside edit mode.
public enum KeyboardHandBackStep: Equatable, Sendable {
    /// Give the keyboard back now.
    case handBackNow
    /// Too soon after the last hand-back: look again after this many seconds.
    case retry(afterSeconds: TimeInterval)
    /// Too soon, and a look is already due: do nothing.
    case drop
}

/// How often the panel gives the keyboard back: at most once a second, so that a panel AppKit
/// made key again on showing could never hide and show itself without end. A second hand-back
/// within that second is not dropped, as it was, which left the panel holding the keyboard: it is
/// looked at once more when the second is over.
public struct KeyboardHandBackThrottle: Sendable {
    /// The least time between two hand-backs.
    public static let leastSecondsBetween: TimeInterval = 1
    /// How long after that second the retry looks, so that a timer a moment early is still late enough.
    public static let retryMarginSeconds: TimeInterval = 0.05

    private var lastHandBackAt: Date?
    private var retryDueAt: Date?

    public init() {}

    /// Returns what to do now, and remembers a hand-back or a retry.
    ///
    /// - Parameter now: The time.
    /// - Returns: `.handBackNow` for the first time, or a second or more after the last hand-back;
    ///   within that second `.retry` once, with the wait until the second is over, and `.drop`
    ///   while that retry is still due.
    public mutating func step(at now: Date) -> KeyboardHandBackStep {
        guard
            let previousHandBackAt = lastHandBackAt,
            (0..<Self.leastSecondsBetween).contains(now.timeIntervalSince(previousHandBackAt))
        else {
            lastHandBackAt = now
            retryDueAt = nil
            return .handBackNow
        }
        if let pendingRetryDueAt = retryDueAt, now < pendingRetryDueAt {
            return .drop
        }
        let newRetryDueAt = previousHandBackAt.addingTimeInterval(Self.leastSecondsBetween + Self.retryMarginSeconds)
        retryDueAt = newRetryDueAt
        return .retry(afterSeconds: newRetryDueAt.timeIntervalSince(now))
    }
}

/// How often the app itself became the active app, which takes the keyboard from the game: an
/// alert of the app's does it, and so may a start from Finder. The panel never activates the app,
/// so this count, not the panel's, is the one to read when League's keys do nothing.
public enum AppActivation {
    /// The menu's line for how often the app became active.
    ///
    /// - Parameter activationCount: How many times, since the app started.
    /// - Returns: The line; nil when it never happened.
    public static func menuText(activationCount: Int) -> String? {
        switch activationCount {
        case ..<1: nil
        case 1: "App: became the active app once"
        default: "App: became the active app \(activationCount) times"
        }
    }
}
