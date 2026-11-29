// Menu bar item, native NSMenu (spec 4.7) and the 15 s poll loop.

import AppKit

struct Config {
    var port = 7311
    var tokenPath = TokenStore.defaultPath()
    var startChild = true
    var childScript: String?          // debug only: run this script instead of -m ai_agent_monitoring
    var childClaudeDir: String?       // debug only: real package child with --port/--claude-dir (fixtures)
    var fakeLoginItem = false
    var appearance: String?
    var openMenuForCapture = false

    static func load() -> Config {
        var c = Config()
        #if DEBUG
        // Debug builds only (scripts/build_menubar.sh --debug): test hooks.
        let env = ProcessInfo.processInfo.environment
        if let p = env["AAM_PORT"], let n = Int(p), n > 0, n < 65536 { c.port = n }
        if let t = env["AAM_TOKEN_FILE"], !t.isEmpty { c.tokenPath = t }
        if env["AAM_NO_CHILD"] == "1" { c.startChild = false }
        if let s = env["AAM_CHILD_SCRIPT"], !s.isEmpty { c.childScript = s }
        if let s = env["AAM_CLAUDE_DIR"], !s.isEmpty { c.childClaudeDir = s }
        c.appearance = env["AAM_APPEARANCE"]
        c.openMenuForCapture = env["AAM_OPEN_MENU"] == "1"
        c.fakeLoginItem = true   // a debug build never registers a real login item
        #endif
        return c
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    static let pollSeconds: TimeInterval = 15

    private let config = Config.load()
    private var statusItem: NSStatusItem!
    private let menu = NSMenu()
    private var client: MonitorClient!
    private var supervisor: Supervisor?
    private var login: LoginItemController!
    private var timer: Timer?
    private var token: String?
    private var snapshot: Snapshot?
    private var status: MonitorStatus = .starting
    private var monitorKB: Int?
    private var inFlight = false
    private var menuOpen = false
    private var captured = false
    private let launchedAt = Date()
    private var signalSources: [DispatchSourceSignal] = []

    func applicationDidFinishLaunching(_ note: Notification) {
        NSApp.setActivationPolicy(.accessory)
        // SIGTERM/SIGINT (kill, launchctl) quit cleanly so the monitor child stops too.
        for sig in [SIGTERM, SIGINT] {
            signal(sig, SIG_IGN)
            let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            src.setEventHandler { NSApp.terminate(nil) }
            src.resume()
            signalSources.append(src)
        }
        if let a = config.appearance {
            NSApp.appearance = NSAppearance(named: a == "dark" ? .darkAqua : .aqua)
            menu.appearance = NSApp.appearance
        }
        client = MonitorClient(port: config.port)

        if config.fakeLoginItem {
            // Debug: nothing registered, nothing written to the real defaults domain.
            login = LoginItemController(service: MemoryLoginService(), store: MemoryFlagStore())
        } else {
            login = LoginItemController(service: AppServiceLoginService(), store: UserDefaults.standard)
        }
        login.applyFirstLaunchDefault()

        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            button.image = Logo.statusImage(description: MenuModel.appName)   // ADR-016, template mark
            button.imagePosition = .imageLeading
            button.font = NSFont.monospacedDigitSystemFont(ofSize: NSFont.systemFontSize, weight: .regular)
            button.toolTip = MenuModel.appName
        }
        menu.delegate = self
        menu.autoenablesItems = false
        statusItem.menu = menu

        if config.startChild, let res = Bundle.main.resourcePath {
            var launch = Supervisor.Launch(resources: res)
            if let script = config.childScript {
                launch.arguments = [script, "--service", "--token-file", config.tokenPath]
                launch.extraEnv["AAM_PORT"] = String(config.port)
            } else if config.tokenPath != TokenStore.defaultPath() {
                launch.arguments += ["--token-file", config.tokenPath]
            }
            if config.childScript == nil, let dir = config.childClaudeDir {
                launch.arguments += ["--port", String(config.port), "--claude-dir", dir]
            }
            let sup = Supervisor(launch: launch)
            sup.onChange = { [weak self] in self?.childChanged() }
            supervisor = sup
        }

        render()
        poll(withHealth: false, startIfDown: true)
        // /api/health (monitor RAM in the header) is fetched only when the menu opens.
        let t = Timer(timeInterval: AppDelegate.pollSeconds, repeats: true) { [weak self] _ in
            self?.poll(withHealth: false, startIfDown: true)
        }
        t.tolerance = 3   // lets macOS coalesce wake-ups; ~0% CPU between polls
        RunLoop.main.add(t, forMode: .common)
        timer = t
        #if DEBUG
        if config.openMenuForCapture {
            DispatchQueue.main.asyncAfter(deadline: .now() + 4.5) { [weak self] in self?.render() }
        }
        #endif
    }

    func applicationWillTerminate(_ note: Notification) {
        timer?.invalidate()
        supervisor?.stop()
    }

    // MARK: polling

    private func childChanged() {
        guard let sup = supervisor else { return }
        if sup.isRunning {
            // Give the monitor a moment to bind, then refresh.
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in
                self?.poll(withHealth: false, startIfDown: false)
            }
        } else if sup.lastOutcome == .external {
            poll(withHealth: false, startIfDown: false)
        } else {
            updateDownStatus()
            render()
        }
    }

    private func updateDownStatus() {
        if supervisor?.lastOutcome == .tokenUnsafe {
            status = .tokenUnsafe
        } else if supervisor?.lastOutcome == .portInUse {
            status = .portInUse
        } else if supervisor?.isRunning == true {
            status = .starting
        } else {
            status = .unreachable
        }
        monitorKB = nil
    }

    private func poll(withHealth: Bool, startIfDown: Bool, userAction: Bool = false) {
        if inFlight { return }
        if token == nil { token = TokenStore.read(path: config.tokenPath) }
        guard let tok = token else {
            // No saved access code yet: the monitor creates it on first start.
            if startIfDown { supervisor?.ensureRunning(userAction: userAction) }
            updateDownStatus()
            render()
            return
        }
        inFlight = true
        client.sessions(token: tok) { [weak self] result in
            guard let self = self else { return }
            self.inFlight = false
            self.handle(result, startIfDown: startIfDown, userAction: userAction)
            self.render()
        }
    }

    /// Monitor RAM for the header; only asked for when the menu opens.
    private func fetchHealth() {
        guard let t = token else { return }
        client.health(token: t) { [weak self] r in
            guard let self = self else { return }
            if case .ok(let data) = r, let h = Parse.health(data) { self.monitorKB = h.rssKB }
            self.render()
        }
    }

    private func handle(_ result: FetchResult, startIfDown: Bool, userAction: Bool) {
        switch result {
        case .ok(let data):
            if let snap = Parse.sessions(data) {
                snapshot = snap
                status = .ok(snap)
            } else {
                client.resetETag()
                status = .unreachable
            }
        case .notModified:
            if let snap = snapshot { status = .ok(snap) } else { client.resetETag() }
        case .forbidden:
            // Wrong code: re-read the file next time. 7311 answers but not
            // to our saved code, so it is not our service.
            token = nil
            snapshot = nil
            client.resetETag()
            status = .portInUse
            monitorKB = nil
            if startIfDown { supervisor?.ensureRunning(userAction: userAction) }
        case .failed:
            snapshot = nil
            client.resetETag()
            if startIfDown { supervisor?.ensureRunning(userAction: userAction) }
            updateDownStatus()
        }
    }

    // MARK: menu

    func menuNeedsUpdate(_ menu: NSMenu) {
        build(menu)
    }

    func menuWillOpen(_ menu: NSMenu) {
        menuOpen = true
        fetchHealth()
        poll(withHealth: true, startIfDown: true, userAction: true)
    }

    func menuDidClose(_ menu: NSMenu) {
        menuOpen = false
    }

    private func render() {
        statusItem?.button?.title = MenuModel.badge(status).isEmpty ? "" : " " + MenuModel.badge(status)
        if menuOpen { build(menu) }
        #if DEBUG
        if config.openMenuForCapture && !captured, Date().timeIntervalSince(launchedAt) > 4 {
            captured = true
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
                guard let self = self else { return }
                if let out = ProcessInfo.processInfo.environment["AAM_CAPTURE_DIR"] {
                    // Snapshot our own open menu window(s) without screen-recording rights.
                    let t = Timer(timeInterval: 1.5, repeats: false) { [weak self] _ in
                        DebugCapture.windows(to: out)
                        self?.menu.cancelTracking()
                    }
                    RunLoop.main.add(t, forMode: .common)
                }
                self.statusItem.button?.performClick(nil)
            }
        }
        #endif
    }

    private func build(_ menu: NSMenu) {
        let rows = MenuModel.rows(status: status, monitorKB: monitorKB, loginOn: login.isOn,
                                  now: Date().timeIntervalSince1970)
        MenuRenderer.fill(menu, rows: rows, target: self)
    }

    @objc func openDashboard(_ sender: Any?) {
        open(session: nil)
    }

    @objc func openSession(_ sender: NSMenuItem) {
        open(session: sender.representedObject as? String)
    }

    private func open(session: String?) {
        if token == nil { token = TokenStore.read(path: config.tokenPath) }
        if let url = Links.dashboard(port: config.port, token: token, session: session) {
            NSWorkspace.shared.open(url)
        }
    }

    @objc func toggleLogin(_ sender: Any?) {
        login.toggle()
        build(menu)
    }

    @objc func quit(_ sender: Any?) {
        NSApp.terminate(nil)
    }
}
