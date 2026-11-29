# AI Agent Monitoring - menu bar app

A small native macOS menu bar app (ADR-013, spec 4.7). It starts with the Mac, runs the monitor in service mode as its child process, and shows a battery-menu-style summary: monitor RAM, live sessions with state and RAM, sessions idle over 1 h, Open Dashboard, Start at Login and Quit.

Swift + AppKit + ServiceManagement only. No Xcode project, no third-party packages. macOS 13 or later.

## Build

Needs Xcode or the Command Line Tools (`xcode-select --install`), for `swiftc` to build and for `/usr/bin/python3` to run: without them `/usr/bin/python3` is only a stub that asks to install the tools, and the monitor cannot start.

```
scripts/build_menubar.sh           # build/AI Agent Monitoring.app (arm64 + x86_64, ad-hoc signed)
scripts/build_menubar.sh --test    # Swift unit tests (parsing, formatting, ordering, login item, token file)
scripts/build_menubar.sh --debug   # build/debug/... with test hooks (see below)
```

The menu bar icon is the one-colour logo (ADR-016) drawn in code (`Sources/Logo.swift`), so the app ships no image for it. The build also draws the app icon (`AppIcon.icns`, 16-1024 px) from the colour logo with a small CoreGraphics tool (`Tools/make_icon`) and `iconutil`; no network, no third-party tools. The build copies the `ai_agent_monitoring` package into `Contents/Resources`. The app runs it with the system Python: `/usr/bin/python3 -m ai_agent_monitoring --service --exit-with-parent`. The child's stdin is a pipe only the app holds, so if the app crashes the monitor stops by itself.

## Install

1. Quit any running copy (menu > Quit AI Agent Monitoring).
2. Move `build/AI Agent Monitoring.app` to `/Applications` (Finder, or `ditto "build/AI Agent Monitoring.app" "/Applications/AI Agent Monitoring.app"`).
3. Open it once from `/Applications`. The app is signed ad hoc, not notarised. A copy you built yourself has no quarantine flag, so it opens normally. If macOS still blocks it (for example, a copy downloaded from elsewhere), go to System Settings > Privacy & Security, then click "Open Anyway". Or Control-click the app and choose Open.
4. On first launch "Start at Login" is switched on. macOS shows a "Login Item Added" notice. If the menu shows the item unticked, approve it in System Settings > General > Login Items.

Start at Login is registered for the app's current location, so move it to `/Applications` before the first launch. To remove it, untick "Start at Login", quit, and delete the app.

The access code lives in `~/Library/Application Support/AI Agent Monitoring/token` (created by the monitor). `agentmon url` prints the dashboard link.

## Messages in the menu

- **Monitor not running - restarting...**: the monitor stopped; the app starts it again (10 s after an exit, up to 60 s if it keeps failing).
- **Port 7311 is in use by another program**: something that is not the service holds port 7311 (the monitor exited with code 3). The app tries again every 60 s. Developer-mode monitors (`agentmon` without `--service`) use port 7312, so they do not clash.
- **Access code file has unsafe permissions - see README**: the monitor refused the access code file (exit code 1) because other users can read it or it is a symlink. Fix it in Terminal, then open the menu again (the app retries only then):

  ```
  chmod 700 "$HOME/Library/Application Support/AI Agent Monitoring"
  chmod 600 "$HOME/Library/Application Support/AI Agent Monitoring/token"
  ```

  If `token` is a symlink, delete it; the monitor creates a new one (old dashboard bookmarks then need the new link from `agentmon url`).

## Debug hooks (debug builds only)

Release builds ignore all of these. Debug builds never register a real login item and never write to the app's defaults.

| Variable | Effect |
|---|---|
| `AAM_PORT` | port to poll instead of 7311 |
| `AAM_TOKEN_FILE` | token file instead of the default (also passed to the child as `--token-file`) |
| `AAM_NO_CHILD=1` | do not start a monitor |
| `AAM_CHILD_SCRIPT` | run this Python script (`--service --token-file ...`, `AAM_PORT` in its environment) instead of the package, e.g. a mock server |
| `AAM_CLAUDE_DIR` | run the bundled package with `--port AAM_PORT --claude-dir DIR` (e.g. the synthetic fixtures), never the real `~/.claude` in tests |
| `AAM_APPEARANCE` | `light` or `dark` |
| `AAM_OPEN_MENU=1` | open the menu about 5 s after launch |
| `AAM_CAPTURE_DIR` | with `AAM_OPEN_MENU`, write PNGs of the open menu here and close it (light appearance only) |

## Measured

macOS 26, Apple silicon, monitor child not counted. RSS counts shared AppKit pages; phys_footprint is what Activity Monitor shows as Memory.

| Build | Idle RSS / footprint | After 5 min of 15 s polls |
|---|---|---|
| Bare AppKit menu bar icon (reference) | 39 MB / 9.8 MB | - |
| Before slimming (-O, health every 60 s; AUD-10 run) | 47.8 MB / 12 MB | 48.0 MB / 12 MB |
| After slimming (-Osize, dead-strip, health on open only) | 44.0 MB / 12 MB | 44.0 MB / 11 MB untouched; 58 MB / 15 MB after the menu was opened |

Opening the menu adds about 5-8 MB footprint (the menu window), kept by AppKit afterwards. CPU between polls: 0.0%.
