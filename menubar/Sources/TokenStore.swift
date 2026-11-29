// Reads the saved access code written by the monitor (WP-09 contract):
// ~/Library/Application Support/AI Agent Monitoring/token, 0600, never a symlink.
// The token is kept in memory only and never logged.

import Foundation

enum TokenStore {
    static func defaultPath() -> String {
        return NSHomeDirectory() + "/Library/Application Support/AI Agent Monitoring/token"
    }

    /// nil when missing, a symlink, not a regular file, not ours, group/world
    /// readable or malformed (fail closed, like the monitor).
    static func read(path: String) -> String? {
        let fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
        if fd < 0 { return nil }
        defer { close(fd) }
        var st = stat()
        guard fstat(fd, &st) == 0,
              (st.st_mode & S_IFMT) == S_IFREG,
              st.st_uid == getuid(),
              (st.st_mode & 0o077) == 0,
              st.st_size > 0, st.st_size <= 256 else { return nil }
        var buf = [UInt8](repeating: 0, count: Int(st.st_size))
        let n = buf.withUnsafeMutableBytes { Darwin.read(fd, $0.baseAddress, Int(st.st_size)) }
        guard n > 0 else { return nil }
        return TokenRules.clean(String(decoding: buf[0..<n], as: UTF8.self))
    }
}
