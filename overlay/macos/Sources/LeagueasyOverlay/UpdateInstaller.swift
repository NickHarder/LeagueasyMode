import Foundation
import OverlayCore

/// Puts a build CI published (`BuildUpdateCheck`) in place of the running app: it downloads the
/// zip and its checksum, checks one against the other, unpacks the app, checks it is LeagueasyMode
/// and that its signature holds, and replaces the running app with it, once the app has said again,
/// with the build ready, that it may (`UpdateReplacement`). The app then starts the new one and
/// quits.
///
/// A file the app downloads itself is not marked as from the internet, so the new build opens
/// without macOS's "Open Anyway".
enum UpdateInstaller {
    /// Why a build was not installed, in the menu's words.
    enum InstallError: LocalizedError {
        case download(statusCode: Int)
        case checksum
        case notTheApp
        case notWritable
        case tool(name: String, exitStatus: Int32)
        /// A game started while the build was downloaded; nothing was replaced.
        case waitsForTheGame
        /// Another install already has the app; nothing was replaced.
        case anotherInstall

        /// The HTTP status of a download that was answered with an error; nil for any other case.
        var downloadStatusCode: Int? {
            if case let .download(statusCode) = self {
                return statusCode
            }
            return nil
        }

        var errorDescription: String? {
            switch self {
            case let .download(statusCode): "the download failed (HTTP \(statusCode))"
            case .checksum: "the download does not match its checksum"
            case .notTheApp: "the download is not LeagueasyMode"
            case .notWritable:
                "the app's folder cannot be written: move LeagueasyMode to Applications with Finder, "
                    + "or download it from the release page"
            case let .tool(name, exitStatus): "\(name) failed (exit \(exitStatus))"
            case .waitsForTheGame: "a game started; it is installed once the game is over"
            case .anotherInstall: "another install is already running"
            }
        }
    }

    /// Downloads, checks and unpacks a build, then puts it where the app goes (`UpdateTarget`).
    ///
    /// - Parameters:
    ///   - build: The build.
    ///   - appURL: Where the build goes: the running app, which it replaces, or Applications'
    ///     LeagueasyMode.app for an app run from macOS's read-only copy, which may not be there yet.
    ///   - replaceDecision: Asked on the main actor once the build is downloaded, checked and
    ///     unpacked, immediately before it is put in place: whether to replace the app now.
    /// - Throws: An `InstallError`, or the error of a download or of a file operation; the running
    ///   app is left as it was unless the last step, the replacement, succeeded.
    static func install(
        _ build: AvailableBuild,
        over appURL: URL,
        replaceDecision: @escaping @MainActor @Sendable () -> UpdateReplaceDecision
    ) async throws {
        let archiveData = try await download(build.archiveURL)
        let checksumData = try await download(build.checksumURL)
        let archiveName = build.archiveURL.lastPathComponent
        guard
            let expectedDigest = ArchiveChecksum.expectedDigest(
                checksumFile: String(decoding: checksumData, as: UTF8.self), archiveName: archiveName
            ),
            ArchiveChecksum.sha256Hex(of: archiveData) == expectedDigest
        else {
            throw InstallError.checksum
        }
        guard FileManager.default.isWritableFile(atPath: appURL.deletingLastPathComponent().path) else {
            throw InstallError.notWritable
        }
        // On the app's own volume, so that the replacement is a move.
        let workDirectory = try FileManager.default.url(
            for: .itemReplacementDirectory,
            in: .userDomainMask,
            appropriateFor: appURL.deletingLastPathComponent(),
            create: true
        )
        defer { try? FileManager.default.removeItem(at: workDirectory) }
        let archiveURL = workDirectory.appendingPathComponent(archiveName)
        try archiveData.write(to: archiveURL)
        let unpackedDirectory = workDirectory.appendingPathComponent("unpacked", isDirectory: true)
        try run("/usr/bin/ditto", ["-x", "-k", archiveURL.path, unpackedDirectory.path])
        let newAppURL = unpackedDirectory.appendingPathComponent("LeagueasyMode.app", isDirectory: true)
        guard
            let newIdentifier = Bundle(url: newAppURL)?.bundleIdentifier,
            newIdentifier == Bundle.main.bundleIdentifier
        else {
            throw InstallError.notTheApp
        }
        try run("/usr/bin/codesign", ["--verify", "--strict", "--deep", newAppURL.path])
        // Asked only now: a game may have started while the build was downloaded and unpacked.
        switch await replaceDecision() {
        case .replaceNow:
            break
        case .waitUntilLater:
            throw InstallError.waitsForTheGame
        case .refuse:
            throw InstallError.anotherInstall
        }
        if FileManager.default.fileExists(atPath: appURL.path) {
            _ = try FileManager.default.replaceItemAt(appURL, withItemAt: newAppURL)
        } else {
            try FileManager.default.moveItem(at: newAppURL, to: appURL)
        }
    }

    /// Starts the app at an address a moment from now, once this one has quit, without bringing
    /// it in front of a game (`UpdateRelaunch`).
    ///
    /// - Parameter appURL: The app.
    /// - Throws: The error `Process.run` gives when the shell cannot be started.
    static func startAgain(_ appURL: URL) throws {
        let process = Process()
        process.executableURL = UpdateRelaunch.shellURL
        process.arguments = UpdateRelaunch.shellArguments(appPath: appURL.path)
        try process.run()
    }

    private static func download(_ url: URL) async throws -> Data {
        let (data, response) = try await URLSession.shared.data(from: url)
        let statusCode = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard statusCode == 200 else {
            throw InstallError.download(statusCode: statusCode)
        }
        return data
    }

    private static func run(_ toolPath: String, _ arguments: [String]) throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: toolPath)
        process.arguments = arguments
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else {
            throw InstallError.tool(name: URL(fileURLWithPath: toolPath).lastPathComponent, exitStatus: process.terminationStatus)
        }
    }
}
