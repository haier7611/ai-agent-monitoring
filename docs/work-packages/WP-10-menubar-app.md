# WP-10 - Menu bar app

**Status:** Building &nbsp;|&nbsp; **Depends on:** WP-09 contract &nbsp;|&nbsp; **ADR:** ADR-013 &nbsp;|&nbsp; **Audit:** -

## Goal
A Stats-like native menu bar app (spec 4.7) that starts with the Mac, runs the monitor and shows a battery-menu-style summary.

## Scope
- **In (files owned):** `menubar/` (Swift sources, `Info.plist`, icon asset), `scripts/build_menubar.sh` (swiftc, no Xcode project, builds `build/AI Agent Monitoring.app` with the Python package copied into `Contents/Resources`, ad-hoc codesign `codesign -s -`), `menubar/README.md` (build, install to /Applications, Gatekeeper note), Swift unit tests for pure logic (JSON parsing, row formatting, ordering) runnable with `swiftc` + a tiny test main or `swift test` if a Package.swift is simpler, CHANGELOG lines, spec 4.7 only if the build differs.
- **Out:** Python changes (WP-09 owns the contract; code against it), page/map.

## Approach
- `LSUIElement` agent app (no Dock icon). `NSStatusItem` with SF Symbol template image + working count. Native `NSMenu` rebuilt on `menuWillOpen` from the latest data; custom row views only where the system menu cannot show right-aligned values (use `NSMenuItem` with attributed title + tab stop if possible - simplest native look wins).
- Child process via `Process`: `/usr/bin/python3 -m ai_agent_monitoring --service`, `PYTHONPATH` = bundled Resources; restart with backoff (>= 10 s); terminate on Quit; if exit code 0 immediately (already running), just use the running one.
- Token read from the WP-09 file each time it is missing in memory; `URLSession` GET `/api/sessions` and `/api/health` with `X-Token`, 15 s timer + on menu open; ETag; timeouts 3 s; never log the token.
- `SMAppService.mainApp` for Start at Login (on by default at first launch, toggle in menu).
- Open Dashboard / session row: `NSWorkspace.shared.open(URL("http://127.0.0.1:7311/?t=<token>&session=<id>"))`.
- Lightness: no SwiftUI if AppKit is lighter; no timers faster than 15 s; measure RSS.

## Acceptance criteria
- [x] `scripts/build_menubar.sh` builds the app from a clean checkout with the installed Xcode toolchain; no third-party packages. (Swift 6.4.2 / Xcode 27.2, ~9 s universal; `codesign --verify --strict` passes.)
- [ ] Menu matches spec 4.7 (header with monitor RAM, summary, sessions, idle line, Open Dashboard, Start at Login, Quit) and looks native in light and dark menu bars (lead checks screenshots). - Layout done and checked in light (in-process capture of the open menu); dark could not be captured (screencapture has no screen-recording rights; in-process capture draws the backdrop white). Header alignment measured on macOS 26 only.
- [x] Starts the monitor, restarts it after it is killed (within ~10 s), stops it on Quit; works when a developer-mode monitor already runs. (Real WP-09 `--service` on a test port with fixtures: kill -9 -> restarted in 12 s; mock: 10 s; SIGTERM/Quit stops both. Exit 0 -> uses the running service; exit 3 -> port line, 60 s retry; exit 1 -> unsafe-permissions line, no loop - checked with the real service and a 0644 token file. Developer mode now on 7312 per the lead's update, so no clash.)
- [x] Unit tests for parsing/formatting/ordering pass. (`scripts/build_menubar.sh --test`: 108/108, incl. login-item wrapper, token file checks, backoff and supervisor exit codes.)
- [ ] Measured: app RSS idle and after 10 min (target <= 25 MB), CPU between polls ~0. - Target missed for RSS (AppKit floor: a bare menu bar icon is 39 MB RSS / 9.8 MB footprint). Before slimming (AUD-10, release): 47.8 MB / 12 MB idle, 48.0 / 12 after 5 min. After slimming (-Osize, dead-strip, health on open only): 44.0 MB / 12 MB idle, 44.0 / 11 MB untouched, 58 MB / 15 MB once the menu has been opened. CPU 0.0% between polls. Lead to re-base the target on phys_footprint.
