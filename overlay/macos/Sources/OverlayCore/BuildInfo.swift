import Foundation

/// Which published builds an app follows by itself: the builds of `main`, which CI publishes as
/// prereleases tagged `build-<number>`, or the owner's tagged releases (`v<version>`).
///
/// The two are numbered by different counters: a build of main carries CI's run number, a tagged
/// release the release workflow's own, which starts at 1. So to a tagged release every build of
/// main of its version looked newer, and with automatic install on it moved itself onto main's
/// newest build at its first start, which made a release mean nothing.
public enum UpdateChannel: String, Equatable, Sendable {
    /// A build of `main`.
    case mainBuilds = "build"
    /// A tagged release.
    case taggedRelease = "release"

    /// Reads the channel `scripts/build_app.sh` wrote into the Info.plist.
    ///
    /// - Parameter infoValue: The value of `BuildInfo.channelKey`; nil when the bundle has none.
    /// - Returns: The channel; the builds of main for no value or an unknown one, as every app
    ///   built before the key was, each of them a build of main.
    public init(infoValue: String?) {
        self = infoValue.flatMap { UpdateChannel(rawValue: $0) } ?? .mainBuilds
    }

    /// Returns whether an app of this channel installs a build of another by itself.
    ///
    /// - Parameter buildChannel: The channel the build was published on.
    /// - Returns: Whether the two are the same. The menu still offers the build to an app of
    ///   another channel, which the player then confirms.
    public func installsAutomatically(buildOf buildChannel: UpdateChannel) -> Bool {
        self == buildChannel
    }
}

/// Which build of the app is running: its version, CI's run number and the commit it was built
/// from, which `scripts/build_app.sh` writes into the bundle's Info.plist. Every build was "0.1.0"
/// before, so no one could tell which was running; the menu, the engine's status page and its
/// crash reports now name the build.
public struct BuildInfo: Equatable, Sendable {
    /// The key of the commit in the Info.plist.
    public static let commitKey = "LeagueasyModeCommit"
    /// The key of the update channel in the Info.plist.
    public static let channelKey = "LeagueasyModeUpdateChannel"

    public let version: String?
    public let buildNumber: String?
    public let commit: String?
    /// Which published builds the app follows by itself.
    public let updateChannel: UpdateChannel

    /// Reads the build from a bundle's Info.plist.
    ///
    /// - Parameter infoDictionary: The bundle's Info.plist; nil for an app run from its source.
    public init(infoDictionary: [String: Any]?) {
        version = infoDictionary?["CFBundleShortVersionString"] as? String
        buildNumber = infoDictionary?["CFBundleVersion"] as? String
        commit = infoDictionary?[Self.commitKey] as? String
        updateChannel = UpdateChannel(infoValue: infoDictionary?[Self.channelKey] as? String)
    }

    /// CI's run number, which orders builds; nil for a build CI did not number.
    public var ciBuildNumber: Int? {
        buildNumber.flatMap { Int($0) }
    }

    /// The build in words: "0.1.0 (build 62, b0d63a8)", or "from source" without a version.
    public var label: String {
        guard let version else {
            return "from source"
        }
        // A bundle's build number is its version until CI gives it one of its own.
        let ownBuildNumber = buildNumber.flatMap { $0 == version ? nil : "build \($0)" }
        let details = [ownBuildNumber, commit].compactMap { $0 }
        return details.isEmpty ? version : "\(version) (\(details.joined(separator: ", ")))"
    }
}
