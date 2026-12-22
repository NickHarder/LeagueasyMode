import Foundation

/// Reads the line `leagueasymode run` prints once its local server is up:
/// `LEAGUEASYMODE_OVERLAY_URL=http://127.0.0.1:<port>/`.
public enum EngineAnnouncement {
    /// What the line starts with; the overlay page's address follows it.
    public static let linePrefix = "LEAGUEASYMODE_OVERLAY_URL="

    /// The only host the overlay page may be loaded from.
    public static let localHost = "127.0.0.1"

    /// Returns the overlay page's address from one line of the engine's output.
    ///
    /// - Parameter outputLine: One line the engine printed, with or without its newline.
    /// - Returns: The address, or nil for any other line and for an address that is not plain
    ///   HTTP on 127.0.0.1, which the engine never announces.
    public static func overlayURL(fromLine outputLine: String) -> URL? {
        let trimmedLine = outputLine.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmedLine.hasPrefix(linePrefix) else {
            return nil
        }
        let addressText = String(trimmedLine.dropFirst(linePrefix.count))
        guard
            let components = URLComponents(string: addressText),
            components.scheme == "http",
            components.host == localHost,
            components.port != nil
        else {
            return nil
        }
        return components.url
    }
}

/// Where the overlay's web view may go: only to the engine's announced address on this Mac. The
/// view hands the page the app's voice, the clipboard and the spell buttons' clicks, so a page
/// from anywhere else must never be shown in it. The engine's page has no link that leaves it;
/// this holds even if one were put into it.
public enum OverlayNavigation {
    /// Returns whether the web view may load an address.
    ///
    /// - Parameters:
    ///   - requestURL: The address the view is asked to load; nil when the request has none.
    ///   - announcedURL: The overlay page's address, as the engine announced it; nil before that.
    /// - Returns: Whether the address is plain HTTP on 127.0.0.1 at the announced port.
    public static func isAllowed(to requestURL: URL?, announcedURL: URL?) -> Bool {
        guard
            let requestURL,
            let announcedURL,
            let announcedPort = announcedURL.port,
            requestURL.scheme?.lowercased() == "http",
            requestURL.host == EngineAnnouncement.localHost,
            requestURL.port == announcedPort
        else {
            return false
        }
        return true
    }
}
