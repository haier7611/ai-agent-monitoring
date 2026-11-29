// Unit tests for the pure logic (Model.swift, LoginItem.swift, TokenStore.swift, Supervisor.swift, Logo.swift).
// Run: scripts/build_menubar.sh --test   (no XCTest needed; exits 1 on failure)

import Foundation
import AppKit

var failures = 0
var checks = 0

func check(_ cond: @autoclosure () -> Bool, _ what: String, line: Int = #line) {
    checks += 1
    if !cond() {
        failures += 1
        print("FAIL line \(line): \(what)")
    }
}

func eq<T: Equatable>(_ a: T, _ b: T, _ what: String, line: Int = #line) {
    checks += 1
    if a != b {
        failures += 1
        print("FAIL line \(line): \(what): got \(a), expected \(b)")
    }
}

let now: Double = 1_800_000_000

func session(_ id: String, _ state: String = "idle", live: Bool = true, idle: Double? = nil, kb: Int? = 102_400,
             project: String? = nil) -> SessionInfo {
    return SessionInfo(id: id, project: project ?? "p-" + id, state: state, live: live,
                       idleSince: idle.map { now - $0 }, rssKB: kb)
}

// MARK: parsing

do {
    let body = """
    {"sessions":[
      {"id":"aaa-1","pid":10,"project":"alpha","entrypoint":"vscode","state":"working","live":true,
       "startedAt":1.0,"idleSince":1799999990.5,"rssKB":204800,"agentCount":3,"backgroundTasks":[]},
      {"id":"bbb_2","pid":null,"project":"beta","state":"ended","live":false,"idleSince":null,"rssKB":null},
      {"id":"bad id!","project":"x","state":"idle","live":true},
      {"id":"ccc","project":"gam\\u0007ma\\n","state":"idle","live":true,"rssKB":true,"idleSince":"soon"},
      "junk", 5, null
    ],"otherTools":[],"ramKnown":true}
    """
    let snap = Parse.sessions(body.data(using: .utf8)!)
    check(snap != nil, "parses a real-shaped body")
    eq(snap?.sessions.count ?? -1, 3, "skips bad ids and non-objects")
    eq(snap?.sessions.first?.project ?? "", "alpha", "project name")
    eq(snap?.sessions.first?.rssKB ?? -1, 204800, "rssKB")
    eq(snap?.sessions.first?.idleSince ?? 0, 1799999990.5, "idleSince")
    eq(snap?.sessions[1].live ?? true, false, "ended is not live")
    eq(snap?.sessions[1].rssKB, nil, "null rssKB")
    eq(snap?.sessions[2].project ?? "", "gamma", "control characters dropped")
    eq(snap?.sessions[2].rssKB, nil, "boolean rssKB rejected")
    eq(snap?.sessions[2].idleSince, nil, "string idleSince rejected")
    eq(snap?.ramKnown ?? false, true, "ramKnown")

    check(Parse.sessions(Data("[]".utf8)) == nil, "array body is rejected")
    check(Parse.sessions(Data("not json".utf8)) == nil, "garbage is rejected")
    check(Parse.sessions(Data("{\"sessions\":5}".utf8)) == nil, "sessions not an array is rejected")
    eq(Parse.sessions(Data("{\"sessions\":[]}".utf8))?.sessions.count ?? -1, 0, "empty list")
    eq(Parse.sessions(Data("{\"sessions\":[],\"ramKnown\":false}".utf8))?.ramKnown ?? true, false, "ram unknown")
    let long = String(repeating: "x", count: 500)
    let longBody = "{\"sessions\":[{\"id\":\"a\",\"project\":\"\(long)\",\"live\":true}]}"
    eq(Parse.sessions(Data(longBody.utf8))?.sessions.first?.project.count ?? 0, 80, "project capped at 80")
    eq(Parse.sessions(Data("{\"sessions\":[{\"id\":\"a\",\"project\":\"  \"}]}".utf8))?.sessions.first?.project ?? "",
       "unknown", "blank project")
    check(!Parse.isSafeId(String(repeating: "a", count: 65)), "id over 64 rejected")
    check(Parse.isSafeId(String(repeating: "a", count: 64)), "id of 64 accepted")
    check(!Parse.isSafeId("a/b"), "slash rejected")
    check(!Parse.isSafeId(""), "empty rejected")
}

do {
    let ok = Parse.health(Data("{\"ok\":true,\"app\":\"ai-agent-monitoring\",\"version\":\"0.1.0\",\"rssKB\":7340}".utf8))
    eq(ok, Health(rssKB: 7340, version: "0.1.0"), "health parsed")
    check(Parse.health(Data("{\"ok\":true,\"app\":\"something-else\"}".utf8)) == nil, "other app rejected")
    check(Parse.health(Data("{\"ok\":false,\"app\":\"ai-agent-monitoring\"}".utf8)) == nil, "ok false rejected")
    eq(Parse.health(Data("{\"ok\":true,\"app\":\"ai-agent-monitoring\"}".utf8))?.rssKB, nil, "rssKB optional")
}

// MARK: formatting

eq(Format.ram(kb: nil), "-", "unknown RAM")
eq(Format.ram(kb: 0), "0 MB", "zero")
eq(Format.ram(kb: 300), "<1 MB", "under 1 MB")
eq(Format.ram(kb: 7 * 1024 + 200), "7 MB", "rounds MB")
eq(Format.ram(kb: 1023 * 1024), "1023 MB", "just under 1 GB")
eq(Format.ram(kb: 1024 * 1024), "1.0 GB", "1 GB")
eq(Format.ram(kb: Int(1.25 * 1024 * 1024)), "1.2 GB", "1.2 GB")   // %.1f rounds half to even on .25
eq(Format.duration(seconds: -5), "<1m", "negative clamps")
eq(Format.duration(seconds: 59), "<1m", "under a minute")
eq(Format.duration(seconds: 60), "1m", "minute")
eq(Format.duration(seconds: 3599), "59m", "59m")
eq(Format.duration(seconds: 3 * 3600 + 100), "3h", "hours")
eq(Format.duration(seconds: 2 * 86400 + 5), "2d", "days")
eq(Format.status(session("a", "working", idle: 9999), now: now), "working", "working row")
eq(Format.status(session("a", idle: 3 * 3600), now: now), "idle 3h", "idle row")
eq(Format.status(session("a"), now: now), "idle", "idle with no time")
eq(Format.plural(1, "session"), "1 session", "singular")
eq(Format.plural(14, "session"), "14 sessions", "plural")
eq(Format.truncate("short", maxChars: 10), "short", "no truncate")
eq(Format.truncate("abcdefghij", maxChars: 5), "abcd\u{2026}", "truncate")

// MARK: ordering and summary

do {
    let snap = Snapshot(sessions: [
        session("old", idle: 7200, kb: 300 * 1024),
        session("ended", "ended", live: false, idle: 10, kb: nil),
        session("w2", "working", idle: 50),
        session("recent", idle: 30),
        session("w1", "working", idle: 5),
        session("tie-b", idle: 600), session("tie-a", idle: 600),
    ], ramKnown: true)
    eq(Summary.ordered(snap).map { $0.id }, ["w1", "w2", "recent", "tie-a", "tie-b", "old"],
       "working first, then most recent, then id; ended left out")
    eq(Summary.workingCount(snap), 2, "working count")
    eq(Summary.line(snap), "6 sessions - 2 working - 800 MB", "summary line")
    eq(Summary.idleOver(snap, now: now), "Idle over 1 h: 1 holding 300 MB", "idle over 1 h")

    let many = Snapshot(sessions: (0..<12).map { session("s\($0)", idle: Double($0) * 10) }, ramKnown: true)
    eq(Summary.ordered(many).count, 8, "at most 8 rows")
    eq(Summary.ordered(many).first?.id ?? "", "s0", "most recent first")

    let unknown = Snapshot(sessions: [session("a", idle: 7200, kb: nil)], ramKnown: false)
    eq(Summary.line(unknown), "1 session - 0 working", "RAM left out when unknown")
    eq(Summary.idleOver(unknown, now: now), "Idle over 1 h: 1", "idle over without RAM")

    let none = Snapshot(sessions: [], ramKnown: true)
    eq(Summary.line(none), "0 sessions - 0 working - 0 MB", "empty summary")
    eq(Summary.idleOver(none, now: now), nil, "no idle line")
    let zeroRam = Snapshot(sessions: [session("z", idle: 7200, kb: 0)], ramKnown: true)
    eq(Summary.idleOver(zeroRam, now: now), nil, "idle but holding nothing is not flagged")
}

// MARK: menu model

do {
    let snap = Snapshot(sessions: [session("w", "working", idle: 5, kb: 2048, project: "alpha"),
                                   session("i", idle: 7200, kb: 1024, project: "beta")], ramKnown: true)
    let rows = MenuModel.rows(status: .ok(snap), monitorKB: 7 * 1024, loginOn: true, now: now)
    eq(rows, [
        .header(title: "AI Agent Monitoring", value: "7 MB"),
        .line("2 sessions - 1 working - 3 MB"),
        .separator,
        .section("Sessions"),
        .session(id: "w", name: "alpha", status: "working", ram: "2 MB", working: true),
        .session(id: "i", name: "beta", status: "idle 2h", ram: "1 MB", working: false),
        .separator,
        .line("Idle over 1 h: 1 holding 1 MB"),
        .separator, .openDashboard, .separator, .startAtLogin(on: true), .quit,
    ], "spec 4.7 layout")
    eq(MenuModel.badge(.ok(snap)), "1", "badge shows working count")
    eq(MenuModel.badge(.ok(Snapshot(sessions: [], ramKnown: true))), "", "badge hidden at 0")
    eq(MenuModel.badge(.unreachable), "", "badge hidden when down")

    let down = MenuModel.rows(status: .unreachable, monitorKB: nil, loginOn: false, now: now)
    check(down.contains(.line("Monitor not running - restarting...")), "unreachable line")
    check(down.contains(.startAtLogin(on: false)) && down.last == .quit, "actions always present")
    check(MenuModel.rows(status: .portInUse, monitorKB: nil, loginOn: false, now: now)
            .contains(.line("Port 7311 is in use by another program")), "port in use line (exit 3)")
    check(MenuModel.rows(status: .tokenUnsafe, monitorKB: nil, loginOn: false, now: now)
            .contains(.line("Access code file has unsafe permissions - see README")), "unsafe token line (exit 1)")
    let noSessions = MenuModel.rows(status: .ok(Snapshot(sessions: [], ramKnown: true)), monitorKB: nil,
                                    loginOn: false, now: now)
    check(!noSessions.contains(.section("Sessions")), "no section without sessions")
    eq(noSessions.first, .header(title: "AI Agent Monitoring", value: "-"), "unknown monitor RAM")
    let hidden = MenuModel.rows(status: .ok(Snapshot(sessions: [session("a", kb: 5000)], ramKnown: false)),
                                monitorKB: nil, loginOn: false, now: now)
    check(hidden.contains(.session(id: "a", name: "p-a", status: "idle", ram: "-", working: false)),
          "RAM hidden when ps failed")
}

// MARK: links

eq(Links.dashboard(port: 7311, token: "tok_EN-123", session: "abc-1")?.absoluteString ?? "",
   "http://127.0.0.1:7311/?t=tok_EN-123&session=abc-1", "session link")
eq(Links.dashboard(port: 7311, token: "tok", session: nil)?.absoluteString ?? "",
   "http://127.0.0.1:7311/?t=tok", "dashboard link")
eq(Links.dashboard(port: 7311, token: nil, session: "../x")?.absoluteString ?? "",
   "http://127.0.0.1:7311/", "unsafe session id dropped, no token")

// MARK: token rules and file checks

let goodToken = "AbCdEfGhIjKlMnOpQrStUv-_"
eq(TokenRules.clean(goodToken + "\n"), goodToken, "trims newline")
eq(TokenRules.clean("short"), nil, "too short")
eq(TokenRules.clean("AbCdEfGhIjKlMnOpQrStUv+/"), nil, "non url-safe")

do {
    let dir = NSTemporaryDirectory() + "aam-test-\(getpid())"
    try? FileManager.default.removeItem(atPath: dir)
    try! FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(atPath: dir) }
    let path = dir + "/token"
    FileManager.default.createFile(atPath: path, contents: Data((goodToken + "\n").utf8),
                                   attributes: [.posixPermissions: 0o600])
    eq(TokenStore.read(path: path), goodToken, "reads a 0600 token file")
    chmod(path, 0o644)
    eq(TokenStore.read(path: path), nil, "refuses a world-readable token file")
    chmod(path, 0o600)
    let link = dir + "/link"
    symlink(path, link)
    eq(TokenStore.read(path: link), nil, "refuses a symlink")
    eq(TokenStore.read(path: dir + "/missing"), nil, "missing file")
    eq(TokenStore.read(path: dir), nil, "a directory is not a token")
}

// MARK: backoff

do {
    var b = Backoff()
    eq(b.afterExit(lived: 1), 10, "first quick crash waits 10 s")
    eq(b.afterExit(lived: 1), 20, "then 20 s")
    eq(b.afterExit(lived: 1), 40, "then 40 s")
    eq(b.afterExit(lived: 1), 60, "capped at 60 s")
    eq(b.afterExit(lived: 1), 60, "stays at 60 s")
    eq(b.afterExit(lived: 600), 10, "a long run resets to 10 s")
    eq(b.afterExit(lived: 600), 10, "killed after a long run: 10 s again")
}

// MARK: login item

do {
    let svc = MemoryLoginService()
    let store = MemoryFlagStore()
    let c = LoginItemController(service: svc, store: store)
    c.applyFirstLaunchDefault()
    eq(svc.registerCalls, 1, "first launch registers")
    check(c.isOn, "on after first launch")
    c.toggle()
    check(!c.isOn, "toggle off")
    let c2 = LoginItemController(service: svc, store: store)
    c2.applyFirstLaunchDefault()
    eq(svc.registerCalls, 1, "second launch keeps the user's choice")
    check(!c2.isOn, "still off")
    c2.toggle()
    check(c2.isOn, "toggle back on")

    let svc3 = MemoryLoginService()
    svc3.approvalNeeded = true
    let c3 = LoginItemController(service: svc3, store: MemoryFlagStore())
    c3.applyFirstLaunchDefault()
    eq(svc3.state, .needsApproval, "needs approval")
    check(!c3.isOn, "not shown as on while waiting for approval")
    c3.toggle()
    eq(svc3.settingsOpened, 1, "toggle while waiting opens System Settings")

    let svc4 = MemoryLoginService()
    svc4.state = .on
    let c4 = LoginItemController(service: svc4, store: MemoryFlagStore())
    c4.applyFirstLaunchDefault()
    eq(svc4.registerCalls, 0, "already on: no second register")
}

// MARK: session title (WP-11)

do {
    let long = String(repeating: "t", count: 200)
    let body = """
    {"sessions":[
      {"id":"a","project":"proj-a","title":"Fix the login page","state":"working","live":true,"idleSince":1799999999},
      {"id":"b","project":"proj-b","state":"idle","live":true},
      {"id":"c","project":"proj-c","title":"   ","state":"idle","live":true},
      {"id":"d","project":"proj-d","title":42,"state":"idle","live":true},
      {"id":"e","project":"proj-e","title":"\\u202eevil\\u0000\\nname","state":"idle","live":true},
      {"id":"f","project":"proj-f","title":"\(long)","state":"idle","live":true}
    ]}
    """
    let snap = Parse.sessions(Data(body.utf8))!
    eq(snap.sessions.map { $0.displayName },
       ["Fix the login page", "proj-b", "proj-c", "proj-d", "evilname", String(repeating: "t", count: 60)],
       "title when present, else project; sanitised and capped at 60")
    let rows = MenuModel.rows(status: .ok(snap), monitorKB: nil, loginOn: false, now: now)
    check(rows.contains(.session(id: "a", name: "Fix the login page", status: "working", ram: "-", working: true)),
          "menu row shows the title")
}

// MARK: hostile numbers (AUD-10 Medium 2)

do {
    let body = """
    {"sessions":[
      {"id":"a","project":"x","state":"idle","live":true,"idleSince":-1e300,"rssKB":1e300},
      {"id":"b","project":"y","state":"idle","live":true,"idleSince":1e300,"rssKB":-5},
      {"id":"c","project":"z","state":"idle","live":true,"idleSince":4000000001},
      {"id":"d","project":"w","state":"idle","live":true,"idleSince":1800000000.5}
    ]}
    """
    let snap = Parse.sessions(Data(body.utf8))!
    eq(snap.sessions.map { $0.idleSince }, [nil, nil, nil, 1800000000.5], "idleSince outside 0...4e9 is unknown")
    eq(snap.sessions.map { $0.rssKB }, [nil, nil, nil, nil], "rssKB out of range is unknown")
    // Every row renders without trapping.
    _ = MenuModel.rows(status: .ok(snap), monitorKB: nil, loginOn: false, now: now)
    for v in [Double.nan, .infinity, -.infinity, 1e300, -1e300, Double.greatestFiniteMagnitude] {
        _ = Format.duration(seconds: v)
    }
    eq(Format.duration(seconds: .nan), "<1m", "NaN")
    eq(Format.duration(seconds: 1e300), "11574074d", "huge value clamped")
    eq(Format.status(SessionInfo(id: "x", project: "x", state: "idle", live: true, idleSince: 0, rssKB: nil),
                     now: .greatestFiniteMagnitude), "idle 11574074d", "huge difference is clamped")
    eq(Format.ram(kb: -1), "-", "negative RAM")
    eq(Format.ram(kb: Int.max), String(format: "%.1f GB", Double(Int.max) / 1048576.0), "huge RAM formats")
}

// MARK: child command (AUD-10 Low)

do {
    let launch = Supervisor.Launch(resources: "/Apps/X.app/Contents/Resources")
    eq(launch.python, "/usr/bin/python3", "interpreter")
    eq(launch.arguments, ["-m", "ai_agent_monitoring", "--service", "--exit-with-parent"], "argv")
    let env = Supervisor.environment(launch: launch,
                                     parent: ["USER": "u", "LOGNAME": "u", "TMPDIR": "/t/", "SECRET": "s",
                                              "PYTHONPATH": "/evil", "PYTHONSTARTUP": "/evil.py"],
                                     home: "/Users/u")
    eq(env, ["PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": "/Users/u",
             "PYTHONPATH": "/Apps/X.app/Contents/Resources", "PYTHONDONTWRITEBYTECODE": "1",
             "LANG": "en_GB.UTF-8", "USER": "u", "LOGNAME": "u", "TMPDIR": "/t/"],
       "environment built from scratch; parent PYTHON* and other variables dropped")
}

// MARK: supervisor exit codes (real child processes: /bin/sh -c "exit N")

func spin(_ seconds: Double) { RunLoop.main.run(until: Date().addingTimeInterval(seconds)) }

func supervisor(exitCode: Int) -> (Supervisor, () -> Int) {
    var launch = Supervisor.Launch(resources: NSTemporaryDirectory())
    launch.python = "/bin/sh"
    launch.arguments = ["-c", "exit \(exitCode)"]
    let sup = Supervisor(launch: launch)
    var starts = 0
    sup.onChange = { if sup.isRunning { starts += 1 } }
    return (sup, { starts })
}

do {
    let (s0, _) = supervisor(exitCode: 0)
    s0.ensureRunning(); spin(0.5)
    check(s0.lastOutcome == .external, "exit 0: use the running service")
    s0.ensureRunning(); spin(0.3)
    check(!s0.isRunning && s0.hasPendingStart, "exit 0: no new start within 10 s")
    s0.stop()

    let (s3, _) = supervisor(exitCode: 3)
    s3.ensureRunning(); spin(0.5)
    check(s3.lastOutcome == .portInUse, "exit 3: port in use")
    check(s3.hasPendingStart, "exit 3: retry scheduled (60 s)")
    s3.ensureRunning(); spin(0.3)
    check(!s3.isRunning, "exit 3: a poll does not start it early")
    eq(Supervisor.portRetrySeconds, 60, "exit 3 retry interval")
    s3.stop()

    let (s1, starts1) = supervisor(exitCode: 1)
    s1.ensureRunning(); spin(0.5)
    check(s1.lastOutcome == .tokenUnsafe, "exit 1: token file refused")
    check(!s1.hasPendingStart, "exit 1: no retry loop")
    s1.ensureRunning(); spin(0.5)
    eq(starts1(), 1, "exit 1: polls do not restart it")
    s1.ensureRunning(userAction: true); spin(0.5)
    eq(starts1(), 2, "exit 1: opening the menu tries once more")
    s1.stop()

    let (s2, _) = supervisor(exitCode: 2)
    s2.ensureRunning(); spin(0.5)
    check(s2.lastOutcome == .crashed && s2.hasPendingStart, "other exit: restart scheduled with backoff")
    s2.stop()
    check(!s2.hasPendingStart, "stop cancels the restart")
}

// MARK: logo (ADR-016, WP-12) - the code copy must match the SVG masters exactly

do {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent()
    func svg(_ file: String) -> String {
        return (try? String(contentsOf: root.appendingPathComponent("assets/" + file), encoding: .utf8)) ?? ""
    }
    func attr(_ tag: Substring, _ name: String) -> String? {
        guard let r = tag.range(of: " " + name + "=\"") else { return nil }
        return String(tag[r.upperBound...].prefix(while: { $0 != "\"" }))
    }
    func num(_ s: String?) -> CGFloat { return CGFloat(Double(s ?? "") ?? -1) }
    func rgb(_ s: String?) -> UInt32 { return UInt32((s ?? "").dropFirst(), radix: 16) ?? 0xDEAD }
    func elements(_ text: String, _ name: String) -> [Substring] {
        return text.components(separatedBy: "<" + name + " ").dropFirst().map { Substring(" " + $0.prefix(while: { $0 != ">" })) }
    }

    for (file, mark) in [("logo-template.svg", Logo.template), ("logo.svg", Logo.colour)] {
        let text = svg(file)
        check(text.contains("viewBox=\"0 0 64 64\""), "\(file): 64 viewBox")
        let circles = elements(text, "circle")
        eq(circles.count, mark.dots.count, "\(file): dot count")
        for (c, d) in zip(circles, mark.dots) {
            eq([num(attr(c, "cx")), num(attr(c, "cy")), num(attr(c, "r"))], [d.x, d.y, d.r], "\(file): dot geometry")
            if file == "logo.svg" { eq(rgb(attr(c, "fill")), d.rgb, "\(file): dot colour") }
        }
        let paths = elements(text, "path")
        eq(paths.count, mark.lines.count, "\(file): line count")
        for (p, l) in zip(paths, mark.lines) {
            eq(attr(p, "d") ?? "", "M\(Int(l.x1)) \(Int(l.y)) H\(Int(l.x2))", "\(file): line geometry")
        }
        if let g = elements(text, "g").first {
            eq(num(attr(g, "stroke-width")), mark.lineWidth, "\(file): line width")
            eq(rgb(attr(g, "stroke")), mark.lineRGB, "\(file): line colour")
            eq(num(attr(g, "opacity")), mark.lineOpacity, "\(file): line opacity")
            eq(attr(g, "stroke-dasharray") ?? "", mark.dash.map { String(Int($0)) }.joined(separator: " "),
               "\(file): dash")
        } else {
            check(mark.lines.isEmpty, "\(file): no line group, no lines")
        }
    }
    let img = Logo.statusImage(description: "x")
    check(img.isTemplate, "status image is a template image")
    eq(img.size, NSSize(width: 18, height: 18), "status image is 18 pt")
    eq(Logo.bounds(Logo.template), CGRect(x: 5, y: 9, width: 57, height: 46), "template bounds")
}

print("\(checks - failures)/\(checks) checks passed")
exit(failures == 0 ? 0 : 1)
