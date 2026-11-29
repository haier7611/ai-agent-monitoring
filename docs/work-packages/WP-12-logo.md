# WP-12 - Logo

**Status:** Building &nbsp;|&nbsp; **Depends on:** WP-10, WP-11 &nbsp;|&nbsp; **ADR:** ADR-016 &nbsp;|&nbsp; **Audit:** -

## Goal
Put the chosen Pipeline logo (option 3, ADR-016 change) everywhere the product shows itself, and stop using an Apple SF Symbol as our mark.

## Scope
- **Masters (lead-drawn, do not change shape):** `assets/logo.svg` (colour, for app icon/favicon/README), `assets/logo-template.svg` (one colour, for the menu bar).
- Menu bar: replace `NSImage(systemSymbolName: "point.3.connected.trianglepath.dotted")` with the template mark drawn in code (`NSBezierPath` ovals, same geometry, `isTemplate = true`, 18 pt). No asset files needed at runtime.
- App icon: `scripts/build_menubar.sh` builds `AppIcon.icns` (16-1024 px, macOS rounded-square: dark #070B16 ground, colour mark centred at ~68%) from the colour master at build time with system tools only (e.g. a tiny Swift script using CoreGraphics drawing the same paths, then `iconutil`); `CFBundleIconFile` in Info.plist. No third-party tools, no network.
- Dashboard: favicon `static/favicon.svg` (colour master on a dark rounded square) linked from index.html; server serves `/favicon.svg` and `/favicon.ico` (fixed allow-list, no token, same as other static assets; .ico may redirect or serve the SVG with the right type or 204) - this also fixes the board item "favicon 403 console error". Header shows the small mark before "AI Agent Monitoring".
- README: logo at the top; a "Trademarks" section: code is MIT; the name "AI Agent Monitoring" and the logo are not licensed for use in other products or to imply endorsement.
- CHANGELOG, spec 4.2/4.6/4.7 lines for favicon and icons.

## Acceptance criteria
- [x] No SF Symbol used anywhere as our mark (`grep systemSymbolName` shows none for the status item). - `grep -r systemSymbolName menubar/` finds nothing; the status item uses `Logo.statusImage` (menubar/Sources/Logo.swift).
- [x] Menu bar icon renders as a template image in light and dark menu bars (offscreen render screenshot of both). - Offscreen NSButton render under aqua and darkAqua (scratchpad wp12/menubar-light-zoom.png, menubar-dark-zoom.png): dark dots on light, light dots on dark. Not a screenshot of the real menu bar (no screen-recording rights).
- [x] App icon present in the built bundle at all sizes; the build stays offline and stdlib/system-only. - `Contents/Resources/AppIcon.icns` holds 16, 32, 64, 128, 256, 512 and 1024 px (checked with `iconutil -c iconset`); swiftc + CoreGraphics + iconutil only.
- [x] `/favicon.svg` and `/favicon.ico` served without the token, foreign Host still 403, no console error on page load. - tests/test_server.py favicon tests; headless Chrome via DevTools on a fixture monitor: every request 200, no console or log entry (a control page did log its 403, so the check works).
- [x] README logo + Trademarks note. - README.md created (logo, one paragraph, Trademarks); it shows the favicon (colour mark on its dark square) because the master's white node vanishes on a light README background.
- [x] Python, node and Swift suites green; menu app RSS not worse than WP-10 (measure). - Python 325 OK on 3.9 and 3.14, node 88 pass, Swift 154/154. Release app, scratch HOME, real child, sampled at 20 s and 60 s, two runs each, alternated with a WP-10 build (SF Symbol): WP-10 43-57 MB RSS / 11-15 MB footprint, WP-12 39-56 MB RSS / 10-15 MB footprint - same band, no measurable change (the 25 MB RSS target stays missed, as at WP-10).
