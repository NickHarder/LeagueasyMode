import Foundation

/// What an install does at the moment it would put the new build in place of the running app.
public enum UpdateReplaceDecision: Equatable, Sendable {
    /// Put the build in place, start it and quit.
    case replaceNow
    /// Leave the app as it is for now; the install is tried again later.
    case waitUntilLater
    /// Give this install up: another one already has the app.
    case refuse
}

/// Whether an install may replace the running app, asked again at the last moment. The check
/// that starts an automatic install (`AutomaticUpdate`) is made before the download, which takes
/// a while: a game that started meanwhile had the app restarted under it and its recording cut
/// in two. And the menu's install asked only before its question whether another install was
/// running, not after the answer.
public enum UpdateReplacement {
    /// Returns what an install does now.
    ///
    /// - Parameters:
    ///   - isGameRunning: Whether League's game app runs or its window is on screen.
    ///   - isAnotherInstallInProgress: Whether another install already has the app: one that was
    ///     started before this one, or one that was already allowed to replace the app.
    ///   - isDownloadFinished: Whether this install's build is downloaded, checked and unpacked.
    ///   - wasConfirmedByPlayer: Whether the player chose "Install" in the menu's question, which
    ///     says that a game keeps running; an install the app started by itself never restarts
    ///     the app under a game.
    /// - Returns: `.refuse` when another install has the app; else `.waitUntilLater` while a game
    ///   runs that the player did not agree to interrupt, or while the build is not ready; else
    ///   `.replaceNow`.
    public static func decision(
        isGameRunning: Bool, isAnotherInstallInProgress: Bool, isDownloadFinished: Bool, wasConfirmedByPlayer: Bool
    ) -> UpdateReplaceDecision {
        if isAnotherInstallInProgress {
            return .refuse
        }
        if isGameRunning && !wasConfirmedByPlayer {
            return .waitUntilLater
        }
        return isDownloadFinished ? .replaceNow : .waitUntilLater
    }

    /// The menu's line for an install that waits because a game started during its download.
    ///
    /// - Parameter buildNumber: The build.
    /// - Returns: The line.
    public static func waitingText(buildNumber: Int) -> String {
        "Update: build \(buildNumber) waits until the game is over"
    }
}

/// How the app starts the new build once it has quit: a shell waits a moment, then opens the app
/// in the background (`open -g`), so that a start after an update never takes the keyboard from a
/// game that runs.
public enum UpdateRelaunch {
    /// The shell that runs the command.
    public static let shellURL = URL(fileURLWithPath: "/bin/sh")

    /// Returns the shell's arguments.
    ///
    /// - Parameter appPath: The app's path, handed over as the script's `$0`, never as its text.
    /// - Returns: The arguments.
    public static func shellArguments(appPath: String) -> [String] {
        ["-c", "sleep 2; /usr/bin/open -g \"$0\"", appPath]
    }
}
