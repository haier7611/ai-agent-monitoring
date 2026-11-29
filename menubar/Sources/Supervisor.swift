// Runs the bundled monitor as a child: /usr/bin/python3 -m ai_agent_monitoring --service
// with Contents/Resources on PYTHONPATH (spec 3.2, 4.7). Restarts it with a
// backoff (>= 10 s), stops it on Quit. Exit codes (WP-09 contract):
// 0 = our service already runs on 7311 (use it); 3 = port 7311 held by
// something else (retry every 60 s); 1 = token file refused (no retry loop -
// only when the user opens the menu).
// Crash safety: the child gets `--exit-with-parent` and a pipe on stdin whose
// write end only this app holds. If the app dies (even kill -9) the kernel
// closes it, the child sees EOF and stops cleanly.

import Foundation

final class Supervisor {
    struct Launch {
        var python = "/usr/bin/python3"
        var arguments: [String] = ["-m", "ai_agent_monitoring", "--service", "--exit-with-parent"]
        var resources: String
        var extraEnv: [String: String] = [:]
    }

    enum Outcome { case running, external, portInUse, tokenUnsafe, crashed }
    static let portRetrySeconds: Double = 60

    private let launch: Launch
    private var process: Process?
    private var stdinPipe: Pipe?      // write end kept open while the child runs
    private var startedAt = Date.distantPast
    private var backoff = Backoff()
    private var pendingStart: DispatchWorkItem?
    private var stopping = false
    private(set) var lastOutcome: Outcome = .running
    /// Called on main after the child started or exited.
    var onChange: (() -> Void)?

    init(launch: Launch) { self.launch = launch }

    var isRunning: Bool { return process?.isRunning ?? false }
    var hasPendingStart: Bool { return pendingStart != nil }

    /// Start now unless running or a restart is already scheduled. After a
    /// refused token file (exit 1) only a user action (menu open) tries again.
    func ensureRunning(userAction: Bool = false) {
        if stopping || isRunning { return }
        if lastOutcome == .tokenUnsafe {
            if !userAction { return }
            pendingStart?.cancel()
            pendingStart = nil
        }
        if pendingStart != nil { return }
        start()
    }

    private func schedule(after seconds: Double) {
        pendingStart?.cancel()
        let item = DispatchWorkItem { [weak self] in
            self?.pendingStart = nil
            self?.start()
        }
        pendingStart = item
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds, execute: item)
    }

    /// The child's whole environment, built from scratch (tested).
    static func environment(launch: Launch, parent: [String: String], home: String) -> [String: String] {
        var env: [String: String] = [
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": home,
            "PYTHONPATH": launch.resources,
            "PYTHONDONTWRITEBYTECODE": "1",   // never write __pycache__ into the signed bundle
            "LANG": "en_GB.UTF-8",
        ]
        for key in ["USER", "LOGNAME", "TMPDIR"] { if let v = parent[key] { env[key] = v } }
        for (k, v) in launch.extraEnv { env[k] = v }
        return env
    }

    private func start() {
        if stopping || isRunning { return }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: launch.python)
        p.arguments = launch.arguments
        p.currentDirectoryURL = URL(fileURLWithPath: launch.resources)
        p.environment = Supervisor.environment(launch: launch, parent: ProcessInfo.processInfo.environment,
                                               home: NSHomeDirectory())
        let pipe = Pipe()
        p.standardInput = pipe
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        p.terminationHandler = { [weak self] proc in
            let code = proc.terminationStatus
            let reason = proc.terminationReason
            DispatchQueue.main.async { self?.exited(proc, code: code, reason: reason) }
        }
        do {
            try p.run()
            try? pipe.fileHandleForReading.close()   // only the child reads
            stdinPipe = pipe
            process = p
            startedAt = Date()
            // Keep showing "unsafe permissions" during a menu-open retry; the
            // exit (or a good poll) decides what is shown next.
            if lastOutcome != .tokenUnsafe { lastOutcome = .running }
        } catch {
            process = nil
            startedAt = Date()
            lastOutcome = .crashed
            schedule(after: backoff.afterExit(lived: 0))
        }
        onChange?()
    }

    private func exited(_ p: Process, code: Int32, reason: Process.TerminationReason) {
        guard p === process else { return }
        process = nil
        try? stdinPipe?.fileHandleForWriting.close()
        stdinPipe = nil
        if stopping { return }
        let lived = Date().timeIntervalSince(startedAt)
        if reason == .exit && code == 0 {
            // Port 7311 already has a working monitor (e.g. developer mode or
            // an orphan from an earlier run). The app polls it; if it goes away
            // the next failed poll calls ensureRunning() after a 10 s gap.
            lastOutcome = .external
            schedulePolledRestartGuard()
        } else if reason == .exit && code == 3 {
            lastOutcome = .portInUse
            schedule(after: Supervisor.portRetrySeconds)
        } else if reason == .exit && code == 1 {
            lastOutcome = .tokenUnsafe
        } else {
            lastOutcome = .crashed
            schedule(after: backoff.afterExit(lived: lived))
        }
        onChange?()
    }

    /// After an exit-0 hand-off, refuse a new start for 10 s (spec: at most once per 10 s).
    private func schedulePolledRestartGuard() {
        let item = DispatchWorkItem { [weak self] in self?.pendingStart = nil }
        pendingStart?.cancel()
        pendingStart = item
        DispatchQueue.main.asyncAfter(deadline: .now() + Backoff.minimum, execute: item)
    }

    /// SIGTERM, wait up to 2 s, then SIGKILL. Blocks the caller for at most ~2 s.
    func stop() {
        stopping = true
        pendingStart?.cancel()
        pendingStart = nil
        guard let p = process, p.isRunning else { return }
        p.terminate()
        let deadline = Date().addingTimeInterval(2)
        while p.isRunning && Date() < deadline { usleep(50_000) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
        try? stdinPipe?.fileHandleForWriting.close()
        stdinPipe = nil
    }
}
