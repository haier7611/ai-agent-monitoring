# WP-09 - Service mode

**Status:** Building &nbsp;|&nbsp; **Depends on:** WP-04 &nbsp;|&nbsp; **ADR:** ADR-013 &nbsp;|&nbsp; **Audit:** -

## Goal
Let the monitor run permanently in the background with a stable link, ready for the menu bar app (WP-10).

## Scope
- **In:** `cli.py` (`--service`, subcommands `url` and `open`), token store module, `server.py` changes for service mode, page support for `/?session=<id>` deep links is OUT (WP-10 note; the page already reopens the last session - add only a tiny store.js hook if trivial, else leave a follow-up), tests, spec 4.6/7 and Appendix updates, CHANGELOG.
- **Out:** the Swift app, static map/page work.

## Contract with WP-10 (fixed - do not change without the lead)
- `python3 -m ai_agent_monitoring --service`: binds 127.0.0.1:7311 exactly (no next-free-port); if the port is taken by a responding AI Agent Monitoring (GET `/api/health` with the token returns 200 `{"ok":true,"app":"ai-agent-monitoring"}`), exit 0 quietly; if taken by something else, exit 3 with one stderr line. Prints one line without the token: `AI Agent Monitoring service on http://127.0.0.1:7311 (link: agentmon url)`.
- Token file: `~/Library/Application Support/AI Agent Monitoring/token` (folder 0700, file 0600, 22+ url-safe chars, created atomically if missing, never logged). `--token-file PATH` override for tests. Refuse to start if the file is group/world readable or a symlink (fail closed, clear message).
- `agentmon url` prints `http://127.0.0.1:7311/?t=<token>`; `agentmon open` opens it with `open` (argv list).
- New `GET /api/health` (token required): `{"ok":true,"app":"ai-agent-monitoring","version":"<pkg version>","rssKB":<int>}` - cheap, no scan.
- `/api/sessions` unchanged (the menu app polls it every 15 s with ETag).
- SIGTERM -> clean shutdown within 2 s.

## Acceptance criteria
- [x] Contract above implemented and tested (port taken by self -> exit 0; by other -> exit 3; perms/symlink refusal; token stable across restarts; never in logs).
- [x] Developer mode (no `--service`) unchanged.
- [x] 15 s polling of `/api/sessions` for 10 min: RSS steady <= 16 MB, average CPU reported (target < 0.5%) on /usr/bin/python3. Measured 28 Nov 2026 (`scripts/service_poll_rss.py`, 3.9.6): 40 polls (1x200, 39x304), steady median 13.2 MB, max 15.5 MB, CPU avg 0.11 %.
- [x] Spec 4.6 (health endpoint, service flags), 7 (idle with menu app polling), Appendix updated.

## Follow-ups
- WP-07: service RSS under menu-app polling peaked at 15.5 MB against the 16 MB limit (steady median 13.2 MB); little headroom - look for savings before release.
- `/?session=<id>` deep link for the page (static, WP-08 area).
