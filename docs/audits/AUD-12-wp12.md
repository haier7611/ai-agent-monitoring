Audit - WP-12 Logo (Pipeline, ADR-016 change 2026-11-28)
Base: ed809f1 + working tree
Verdict: APPROVE

High:   none
Medium: none
Low:
- README.md Trademarks: "The licence covers the code only" narrows what the MIT LICENSE says (the MIT grant covers the whole repository, including assets/*.svg and static/favicon.svg). The wording is clear about the name and logo not being licensed for other products or endorsement, but a strict reader could call it a conflict. Suggest one sentence: "The logo files in this repository are provided to build and run this project and are excluded from the MIT grant for any other use", or leave as is and accept the ambiguity (owner's call, ADR-016 option A). Not a legal clearance, as ADR-016 already says.
- Favicon is sent with Cache-Control: no-store like every other asset, so browsers refetch 702 bytes on each load. Harmless; consistent with the rest.
- Acceptance criterion 4 (no console error in a browser) was not re-run by me: no browser used. I checked it at HTTP level only (see below).

Checked:
- Geometry: assets/logo.svg and static/favicon.svg have the same 7 circles and 2 dotted lines (favicon adds a dark rounded square and a -1.25 optical shift); Logo.colour and Logo.template numbers equal the SVGs; the inline header mark in index.html equals the master (tests/test_static_page.py compares tag by tag). Rendered the 1024 px icon and read it: dark rounded square, mark centred, all colours right.
- No SF Symbol: `grep -rn systemSymbolName menubar/` empty; status item uses Logo.statusImage; the built binary has no "point.3" string.
- Template: offscreen draw of the 18 pt status image: isTemplate true, only black alpha pixels (0 non-black, 902 opaque, matches the 4-dot area), transparent elsewhere, so macOS tints it for light and dark. A full NSButton render under aqua/darkAqua crashed in my harness (not the app), so I did not repeat the author's per-appearance screenshots.
- Icon build: build_menubar.sh uses swiftc, CoreGraphics/ImageIO, iconutil only; no network, no third-party. make_icon is compiled into the scratch $TMP and deleted; the .app contains no make_icon or .swift file. AppIcon.icns unpacks to all 10 iconset entries (16, 32, 32, 64, 128, 256, 256, 512, 512, 1024 px). CFBundleIconFile = AppIcon. Release (universal) and debug builds both succeed.
- Favicon routes (live server, scratch HOME, fixture dir, process stopped): /favicon.svg and /favicon.ico 200, image/svg+xml, security headers, no token; foreign Host 403; /favicon.svg/, /static/favicon.svg, //favicon.svg, /../server.py, %2f-encoded traversal 403 (token check); /favicon.ico?x=../../etc/passwd serves the same SVG only; HEAD and POST 403. Allow-list is a fixed dict, the file name comes from the dict never the request, read capped at 4 MB.
- favicon.svg: no script, href, on* handler, style, image or foreignObject; only the xmlns attribute. Test asserts no <script and no href.
- Mutations in a scratch copy (all caught): extra /favicon.png route (test_server fails), moved favicon circle (test_static_page fails), <script> in favicon (test_server fails), template dot r 9->8 in Logo.swift (Swift checks fail, 152/154).
- Suites: python3 (3.14) 325 OK; /usr/bin/python3 325 OK (1 skipped); node 88 pass 0 fail; build_menubar.sh --test 154/154.
- RSS: debug builds (to avoid registering a login item), scratch HOME, 25 s, two rounds alternated. WP-10 (SF Symbol) app 53.0 and 47.1 MB; WP-12 39.0 and 39.6 MB; child monitor 16-18 MB in both. Not worse than WP-10 (the 25 MB target stays missed, as at WP-10). The /Applications install running on the machine is the owner's, not mine, and was left alone.
- Docs: spec 4.2/4.6/4.7 lines, CHANGELOG and README consistent with the code; no em dashes seen in README.
- Not checked: real menu bar on screen, real browser console, trademark clearance.
