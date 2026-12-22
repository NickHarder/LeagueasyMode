import Darwin

/// Ends a program together with the programs it started, with the signal none can ignore.
///
/// The process the app starts is `uv`, and the engine is uv's child. That signal reaches one
/// process and nothing it started: sent to uv alone, it left the engine running with no parent, and
/// the app started a second one beside it.
public enum ProcessEnding {
    /// How many children are looked for: uv has one, the engine, or the few of a first start.
    private static let mostChildren = 64

    /// Ends a process and its children at once.
    ///
    /// - Parameter processID: The process.
    public static func endForGood(_ processID: pid_t) {
        // Asked for first: once their parent has ended, nothing says whose children they were.
        let childIDs = children(of: processID)
        for endingID in [processID] + childIDs {
            kill(endingID, SIGKILL)
        }
    }

    /// The running processes a process started itself.
    ///
    /// - Parameter parentID: The process.
    /// - Returns: Its children; none when it has none or is gone.
    static func children(of parentID: pid_t) -> [pid_t] {
        var childIDs = [pid_t](repeating: 0, count: mostChildren)
        let bufferSize = Int32(mostChildren * MemoryLayout<pid_t>.stride)
        // The places it does not fill stay 0, which is no child's number, so its answer, how many
        // it filled, is not needed.
        _ = proc_listchildpids(parentID, &childIDs, bufferSize)
        return childIDs.filter { $0 > 0 }
    }
}
