Audit - WP-10 (Menu bar app)
Base: ed809f1 + working tree (menubar/**, scripts/build_menubar.sh, CHANGELOG WP-10 lines, spec 4.7)
Verdict: REQUEST CHANGES

High:   none

Medium:
1. Supervisor.swift (whole file) / AppDelegate.swift - the monitor child is orphaned when the app dies without a clean quit. Tested on the release build: kill -9 of the app left the python child running (ppid 1, still listening on 127.0.0.1:7311). Brief and spec 4.7 require stopping it on Quit, SIGTERM and crash. SIGTERM and Quit work (child gone within 2 s). Consequences: after an app crash or force-quit the monitor keeps running with no menu; the relaunched app gets exit 0 from a new child, treats the orphan as "external" and never owns it, so a later Quit leaves it running; an orphan from an old bundle path keeps serving old code. Fix: make the child exit when its parent dies (e.g. the child polls getppid() == 1, or the app passes a pipe on stdin and the monitor exits on EOF; the app currently gives it /dev/null), or the app records the child pid and kills a stale one at launch.
2. Model.swift:46-50 / :111 (Parse.double, Format.duration) - a finite but huge idleSince (e.g. -1e300) is accepted, then Int(s / 86400) traps when the menu is opened ("Double value cannot be converted to Int", exit 133 reproduced with Model.swift compiled alone). The app crashes (and per #1 orphans its child). Only a misbehaving or rogue listener on 7311 can send it (the real monitor sends sane values), but the brief asks for malformed-input robustness. Fix: clamp or reject idleSince outside 0..~4e9 in Parse.double/Format.duration, and add a test (the 108 tests do not cover it).

Low:
- Token is sent in X-Token to whatever answers on 127.0.0.1:7311 before the app knows it is the real monitor (AppDelegate.poll). On a multi-user Mac another user who binds 7311 first receives the token (a 403 only makes the app show "port in use"). Same-user processes can read the file anyway, so impact is small; an unauthenticated identity probe first would close it. Spec 4.7 should state the accepted risk.
- Supervisor.swift: no test asserts the child environment (mutating PYTHONPATH to a wrong value left 108/108 green) or the exact argv. Add a test on the env/arguments built in start().
- /usr/bin/python3 on a Mac without Xcode/Command Line Tools is a stub that opens an install prompt; README should say Command Line Tools are required.
- MonitorClient has no response size cap (3 s / 5 s timeouts only). A rogue listener can send a large body into memory; cap it (e.g. 1 MB).
- Parse.cleanName strips Cc and Cf (bidi overrides and zero-width characters removed, verified) but leaves other look-alike characters; acceptable. The tooltip and accessibility label use the cleaned name (fine).
- README "Measured" section still defers figures; the WP file's RSS criterion is unticked (see below). The 25 MB RSS target in spec 4.7 / ADR-013 is unreachable with AppKit; the lead should re-base on phys_footprint (decision, not a defect).
- MenuRenderer.dots cache and the one-shot asyncAfter(1.5 s) in childChanged are fine; just noting nothing busy-waits (Supervisor.stop() spins with usleep(50 ms) for at most 2 s on Quit only).

Checked (ran):
- scripts/build_menubar.sh: release build OK (universal, ad-hoc signature, codesign --verify strict passes); `--test` 108/108. Script has set -euo pipefail, no network use, only swiftc/lipo/plutil/rsync/codesign. Bundle holds only the 13 package .py files + 5 static files + LICENSE; no tests, fixtures or __pycache__/.pyc. build/ is git-ignored.
- Release binary: `strings` finds only the "AAM_PORT" literal (set in a child-script branch that cannot run in release); every AAM_* read, DebugCapture and the fake login item are under #if DEBUG, so no env var can point a release build at another host or port (port fixed 7311, host literal 127.0.0.1). No print/NSLog/os_log anywhere in menubar/Sources; app stdout/stderr were empty.
- Token: read with O_NOFOLLOW, regular file, own uid, mode & 0o077 == 0, size <= 256, charset check (mutating each of these made a test fail). Child argv on the release build is exactly `python -m ai_agent_monitoring --service`; token absent from argv and environment of both processes (ps -wwE). Child env is built from scratch (PATH, HOME, PYTHONPATH = bundled Resources, PYTHONDONTWRITEBYTECODE, LANG, USER/LOGNAME/TMPDIR); the ps shim adds Xcode vars outside the app's control. Token goes only in the X-Token header to 127.0.0.1; the dashboard URL carries ?t= (accepted) and is opened with NSWorkspace; no shell, no Process other than the python child. Session id in the URL is whitelisted (letters, digits, - _, 64).
- Supervision, release build against the real --service child: kill -9 child -> restarted after 11 s; repeated kills -> 22 s, 42 s, 63 s (backoff doubles, never below 10 s, no storm); SIGTERM to the app stops the child. Mutating the 10 s minimum, exit 1 and exit 3 handling made tests fail. Exit 0 path exercised with a mock holding 7311 (app polls it, no restart loop). Not run: exit 3 / exit 1 live (covered by unit tests and the author's runs).
- JSON: against a mock on 7311, modes evil names (RLO, 500-char name, bad id), garbage types, non-JSON, 1e300 rssKB/1e308 idleSince, and idleSince -1e300 did not crash the app while the menu was closed; the menu-open path crashes for the last case (Medium 2). Names are plain NSAttributedString/NSMenuItem text with explicit attributes, no markdown or link parsing, so no injection.
- SMAppService: only mainApp register/unregister/status/openSystemSettingsLoginItems, behind a protocol; first-launch default applied once via a UserDefaults flag; debug builds use an in-memory fake. I did not register a login item (I pre-set the flag loginItemDefaultApplied in the app's own defaults domain to stop the release build registering one, then deleted the domain). The toggle path itself is untested on a real system.
- Timers: single 15 s repeating timer (tolerance 3 s); health every 4th poll; no faster timer outside DEBUG; ~0.01 s CPU per 30 s (0:00.22 total after 5 min).
- RSS (release build, run from a copy in the scratchpad with HOME and CFFIXED_USER_HOME pointing at a scratch home, mock monitor with 12 sessions on 7311 on top of the real child exiting 0): idle 47.8 MB RSS / 12 MB phys_footprint; after 5 min 48.0 MB / 12 MB (flat, +0.2 MB, no leak; 27 polls). Peak 12 MB. Target 25 MB RSS is missed (about 48 MB, mostly shared AppKit frameworks); phys_footprint 12 MB is under it. The monitor child is extra (about 17-23 MB RSS) and not counted. Menu-open memory was not measured (cannot open the menu in release without a UI test).
- Not checked: dark-mode look, real login item, Gatekeeper path, menu-open behaviour on release.

Deviation to disclose: my first launch of the release app ran without redirecting the home folder, so the app's child created ~/Library/Application Support/AI Agent Monitoring/token (23 bytes, 0600) and ran as a service against the real home for a few seconds (about 11:34). I did not read the token or any session data and stopped it with SIGTERM (child exited). The folder is new from that run; the owner can delete it or leave it (the first real launch would create the same file). Everything after used CFFIXED_USER_HOME in the scratchpad. All processes stopped, port 7311 free, defaults domain removed.

---
Confirmation audit - WP-10
Base: ed809f1 + working tree (author's AUD-10 fixes and slimming)
Verdict: APPROVE

High:   none
Medium: none (both earlier Mediums closed, see below)
Low:
- RSS target: release build is still ~47 MB at idle and 54-59 MB after 5-7 min (25 MB RSS target unmet; phys_footprint 11-16 MB is under it). The decision to re-base on phys_footprint is the lead's.
- RSS drifted +7 MB (47 -> 54 -> 58 MB) between idle and 5-7 min on the real service (earlier mock run was flat at 48 MB), then stayed ~58 MB across menu opens and mode changes. Not a monotonic leak in the window seen, but a 10+ minute soak would settle it. Footprint moved only 11 -> 15-16 MB.
- Earlier Lows (token sent to whatever answers on 7311 before identity is known; spec note) not re-opened; the argv/env test, README Command Line Tools note and 1 MB body cap are in.

Earlier findings, by name:
- Medium 1 (orphaned child): FIXED. `--exit-with-parent` plus a stdin pipe held by the app. kill -9 of the app: child gone in 0.02 s (limit 2 s), port 7311 free. Relaunch after that crash: one new child, no orphan; SIGTERM (same path as Quit) leaves no app or monitor process.
- Medium 2 (huge idleSince traps): FIXED. Harness over -1e300, 1e308, -1e18, 9e18, 1e15, -0.0, 1e-320 in idleSince and rssKB, 900-char titles with bidi marks, 100000 nested brackets: no crash (Model.swift compiled alone). Release app with a mock serving huge_idle, bigint and garbage, menu clicked open each time via System Events: app alive, no crash report.
- Low (child env/argv untested): fixed (Swift tests now 120/120). Low (response size): capped at 1 MB (MonitorClient.maxBody).

Python regression review (cli.py): flag is rejected without --service; the stdin-EOF thread is daemonised and only started with the flag, EOF or read error sends SIGTERM (clean stop); developer mode and the service without the flag are unchanged. `/usr/bin/python3 -m unittest discover -s tests`: 318 tests OK (including test_service and test_titles, which passed in this tree). `node --test tests/js/*.test.mjs`: 82/82. Swift `--test`: 120/120.

Release build RSS / phys_footprint (scratch HOME and CFFIXED_USER_HOME; real child, empty claude dir):
- idle (7 s): 47.1-47.3 MB / 11 MB
- untouched 5 min: 54.5 MB / 15 MB (58 MB / 15 MB at 6.7 min)
- after opening the menu once (System Events click; menu rendering assumed, not seen): 58.9 MB / 16 MB
Slimming (-Osize, dead strip, strip) cut the binary to 394 KB; RSS is unchanged because it is AppKit's own.

Not checked: dark mode, real login item, menu look.
Note: all processes I started are stopped, defaults domain removed. Two python processes visible at the end (monitor measure.sh with stream_rss.py) belong to another agent, not this audit. The real token folder created in my first audit run still exists; this run used a scratch HOME only.
