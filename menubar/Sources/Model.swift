// Pure logic for the menu bar app (spec 4.7): parsing the monitor's JSON,
// ordering sessions, formatting rows. Foundation only, no AppKit, so the
// unit tests in menubar/Tests can compile it on its own.

import Foundation

struct SessionInfo: Equatable {
    let id: String
    let project: String
    let state: String       // "working" | "idle" | "ended" (anything else shown as idle)
    let live: Bool
    let idleSince: Double?  // Unix seconds
    let rssKB: Int?
    var title: String? = nil  // Claude session title (WP-11), shown instead of the project when set

    var displayName: String { return title ?? project }
}

struct Snapshot: Equatable {
    let sessions: [SessionInfo]
    let ramKnown: Bool
}

struct Health: Equatable {
    let rssKB: Int?
    let version: String?
}

enum Parse {
    static let maxIdLength = 64
    static let maxProjectLength = 80
    static let maxTitleLength = 60

    /// A session id served by the monitor: letters, digits, "-" and "_", at most 64.
    static func isSafeId(_ s: String) -> Bool {
        if s.isEmpty || s.utf8.count > maxIdLength { return false }
        for b in s.utf8 {
            let ok = (b >= 48 && b <= 57) || (b >= 65 && b <= 90) || (b >= 97 && b <= 122) || b == 45 || b == 95
            if !ok { return false }
        }
        return true
    }

    /// Project names are shown as text only; drop control characters and cap the length.
    static func cleanName(_ s: String) -> String {
        let t = clean(s, max: maxProjectLength)
        return t.isEmpty ? "unknown" : t
    }

    /// Control and format characters (incl. bidi overrides) dropped, newlines
    /// and tabs too, capped at `max` scalars, trimmed.
    static func clean(_ s: String, max: Int) -> String {
        var out = String.UnicodeScalarView()
        for u in s.unicodeScalars where !CharacterSet.controlCharacters.contains(u) {
            out.append(u)
            if out.count >= max { break }
        }
        return String(out).trimmingCharacters(in: .whitespaces)
    }

    /// Optional session title: nil when missing, not a string or blank.
    static func title(_ v: Any?) -> String? {
        guard let s = v as? String else { return nil }
        let t = clean(s, max: maxTitleLength)
        return t.isEmpty ? nil : t
    }

    static func int(_ v: Any?) -> Int? {
        guard let n = v as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return nil }
        let d = n.doubleValue
        guard d.isFinite, d >= 0, d < 1e15 else { return nil }
        return Int(d)
    }

    /// Unix time in seconds, accepted only between 1970 and about 2096
    /// (anything else, including non-finite numbers, is treated as unknown).
    static let maxTimestamp: Double = 4e9

    static func timestamp(_ v: Any?) -> Double? {
        guard let n = v as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return nil }
        let d = n.doubleValue
        return d.isFinite && d >= 0 && d <= maxTimestamp ? d : nil
    }

    /// `/api/sessions` body -> Snapshot. Bad entries are skipped; a body that is
    /// not an object with a `sessions` array is nil.
    static func sessions(_ data: Data) -> Snapshot? {
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let list = obj["sessions"] as? [Any] else { return nil }
        var out: [SessionInfo] = []
        for item in list {
            guard let d = item as? [String: Any],
                  let id = d["id"] as? String, isSafeId(id) else { continue }
            let project = cleanName((d["project"] as? String) ?? "")
            let state = (d["state"] as? String) ?? "idle"
            let live = (d["live"] as? Bool) ?? false
            out.append(SessionInfo(id: id, project: project, state: state, live: live,
                                   idleSince: timestamp(d["idleSince"]), rssKB: int(d["rssKB"]),
                                   title: title(d["title"])))
        }
        let ramKnown = (obj["ramKnown"] as? Bool) ?? true
        return Snapshot(sessions: out, ramKnown: ramKnown)
    }

    /// `/api/health` body -> Health, only when it is really this monitor.
    static func health(_ data: Data) -> Health? {
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              (obj["ok"] as? Bool) == true,
              (obj["app"] as? String) == "ai-agent-monitoring" else { return nil }
        return Health(rssKB: int(obj["rssKB"]), version: obj["version"] as? String)
    }
}

enum Format {
    /// 412 MB, 1.2 GB, "-" when unknown.
    static func ram(kb: Int?) -> String {
        guard let kb = kb, kb >= 0 else { return "-" }
        let mb = Double(kb) / 1024.0
        if mb >= 1024 {
            return String(format: "%.1f GB", mb / 1024.0)
        }
        if mb > 0 && mb < 1 { return "<1 MB" }
        return "\(Int(mb.rounded())) MB"
    }

    /// Short idle duration: <1m, 12m, 3h, 2d.
    /// Safe for any Double (NaN, infinities and huge values are clamped).
    static func duration(seconds: Double) -> String {
        let s = seconds.isFinite ? min(max(0, seconds), 1e12) : 0
        if s < 60 { return "<1m" }
        if s < 3600 { return "\(Int(s / 60))m" }
        if s < 86400 { return "\(Int(s / 3600))h" }
        return "\(Int(s / 86400))d"
    }

    static func status(_ s: SessionInfo, now: Double) -> String {
        if s.state == "working" { return "working" }
        guard let since = s.idleSince else { return "idle" }
        return "idle " + duration(seconds: now - since)
    }

    static func plural(_ n: Int, _ word: String) -> String {
        return "\(n) \(word)\(n == 1 ? "" : "s")"
    }

    /// Fits `name` into `maxChars` characters with a trailing ellipsis.
    static func truncate(_ name: String, maxChars: Int) -> String {
        if name.count <= maxChars { return name }
        return String(name.prefix(max(1, maxChars - 1))) + "\u{2026}"
    }
}

enum Summary {
    static let idleFlagSeconds: Double = 3600
    static let maxRows = 8

    static func live(_ snap: Snapshot) -> [SessionInfo] {
        return snap.sessions.filter { $0.live }
    }

    static func workingCount(_ snap: Snapshot) -> Int {
        return live(snap).filter { $0.state == "working" }.count
    }

    static func totalKB(_ snap: Snapshot) -> Int? {
        guard snap.ramKnown else { return nil }
        let l = live(snap)
        if l.isEmpty { return 0 }
        let known = l.compactMap { $0.rssKB }
        return known.isEmpty ? nil : known.reduce(0, +)
    }

    /// Live sessions only, working first, then most recently active, then id.
    static func ordered(_ snap: Snapshot, limit: Int = maxRows) -> [SessionInfo] {
        let sorted = live(snap).sorted { a, b in
            let aw = a.state == "working", bw = b.state == "working"
            if aw != bw { return aw }
            let ai = a.idleSince ?? 0, bi = b.idleSince ?? 0
            if ai != bi { return ai > bi }
            return a.id < b.id
        }
        return Array(sorted.prefix(limit))
    }

    /// "14 sessions - 1 working - 1.2 GB" (RAM left out when unknown).
    static func line(_ snap: Snapshot) -> String {
        var parts = [Format.plural(live(snap).count, "session"), "\(workingCount(snap)) working"]
        if let kb = totalKB(snap) { parts.append(Format.ram(kb: kb)) }
        return parts.joined(separator: " - ")
    }

    /// "Idle over 1 h: 6 holding 800 MB", or nil when none.
    static func idleOver(_ snap: Snapshot, now: Double) -> String? {
        let idle = live(snap).filter { s in
            guard s.state != "working", let since = s.idleSince else { return false }
            return now - since > idleFlagSeconds && (s.rssKB ?? 1) > 0
        }
        if idle.isEmpty { return nil }
        let kb = idle.compactMap { $0.rssKB }
        var text = "Idle over 1 h: \(idle.count)"
        if snap.ramKnown && !kb.isEmpty { text += " holding " + Format.ram(kb: kb.reduce(0, +)) }
        return text
    }
}

/// What the menu shows, independent of AppKit (tested in menubar/Tests).
enum MonitorStatus: Equatable {
    case starting
    case ok(Snapshot)
    case unreachable      // not answering - the app (re)starts it
    case portInUse        // 7311 held by something that is not our service (exit 3, or 403)
    case tokenUnsafe      // the monitor refused the token file (exit 1)
}

enum Row: Equatable {
    case header(title: String, value: String)
    case line(String)
    case section(String)
    case session(id: String, name: String, status: String, ram: String, working: Bool)
    case separator
    case openDashboard
    case startAtLogin(on: Bool)
    case quit
}

enum MenuModel {
    static let appName = "AI Agent Monitoring"

    static func rows(status: MonitorStatus, monitorKB: Int?, loginOn: Bool, now: Double) -> [Row] {
        var rows: [Row] = []
        switch status {
        case .ok(let snap):
            rows.append(.header(title: appName, value: Format.ram(kb: monitorKB)))
            rows.append(.line(Summary.line(snap)))
            let list = Summary.ordered(snap)
            if !list.isEmpty {
                rows.append(.separator)
                rows.append(.section("Sessions"))
                for s in list {
                    rows.append(.session(id: s.id, name: s.displayName, status: Format.status(s, now: now),
                                         ram: snap.ramKnown ? Format.ram(kb: s.rssKB) : "-",
                                         working: s.state == "working"))
                }
            }
            if let idle = Summary.idleOver(snap, now: now) {
                rows.append(.separator)
                rows.append(.line(idle))
            }
        case .starting:
            rows.append(.header(title: appName, value: ""))
            rows.append(.line("Starting the monitor..."))
        case .unreachable:
            rows.append(.header(title: appName, value: ""))
            rows.append(.line("Monitor not running - restarting..."))
        case .portInUse:
            rows.append(.header(title: appName, value: ""))
            rows.append(.line("Port 7311 is in use by another program"))
        case .tokenUnsafe:
            rows.append(.header(title: appName, value: ""))
            rows.append(.line("Access code file has unsafe permissions - see README"))
        }
        rows.append(.separator)
        rows.append(.openDashboard)
        rows.append(.separator)
        rows.append(.startAtLogin(on: loginOn))
        rows.append(.quit)
        return rows
    }

    /// Status item title: the working count, empty when 0 or unknown.
    static func badge(_ status: MonitorStatus) -> String {
        if case .ok(let snap) = status {
            let n = Summary.workingCount(snap)
            return n > 0 ? "\(n)" : ""
        }
        return ""
    }
}

enum Links {
    /// http://127.0.0.1:<port>/?t=<token>[&session=<id>]
    static func dashboard(port: Int, token: String?, session: String?) -> URL? {
        var c = URLComponents()
        c.scheme = "http"
        c.host = "127.0.0.1"
        c.port = port
        c.path = "/"
        var items: [URLQueryItem] = []
        if let t = token, !t.isEmpty { items.append(URLQueryItem(name: "t", value: t)) }
        if let s = session, Parse.isSafeId(s) { items.append(URLQueryItem(name: "session", value: s)) }
        if !items.isEmpty { c.queryItems = items }
        return c.url
    }
}

/// Validates the saved access code (WP-09: 22+ url-safe characters).
enum TokenRules {
    static func clean(_ raw: String) -> String? {
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.count < 22 || t.count > 256 { return nil }
        for b in t.utf8 {
            let ok = (b >= 48 && b <= 57) || (b >= 65 && b <= 90) || (b >= 97 && b <= 122) || b == 45 || b == 95
            if !ok { return nil }
        }
        return t
    }
}

/// Restart backoff for the monitor child (spec 3.2: at most once per 10 s).
/// 10 s after an exit; doubles up to 60 s while it keeps dying within 30 s;
/// back to 10 s once it ran for 30 s or more.
struct Backoff {
    static let minimum: Double = 10
    static let maximum: Double = 60
    private(set) var next: Double = Backoff.minimum

    /// Seconds to wait before the next start, given how long the child ran.
    mutating func afterExit(lived: Double) -> Double {
        if lived >= 30 { next = Backoff.minimum }
        let wait = next
        next = lived < 30 ? min(Backoff.maximum, next * 2) : Backoff.minimum
        return wait
    }
}
