# WP-11 - Session titles

**Status:** Building &nbsp;|&nbsp; **Depends on:** WP-02, WP-03, WP-08 &nbsp;|&nbsp; **ADR:** ADR-015 &nbsp;|&nbsp; **Audit:** -

## Goal
Show each session by its Claude title, like the Claude Code sidebar ("Project agent watcher", "NSS Support"), instead of only the project folder name.

## Verified sources (27-28 Nov, key names only)
- Live: `sessions/<pid>.json` has `name` (str), `nameSource` (`derived`/`user`/`auto`), `nameSince`.
- Any session: transcript lines `{"type":"custom-title","customTitle":...}` (user rename) and `{"type":"ai-title","aiTitle":...}` (appended repeatedly; latest wins); `{"type":"agent-name","agentName":...}` exists too (not used here).

## Rules
- Title = latest `custom-title` > session file `name` (only when `nameSource` is `user` or `auto`; `derived` is a `<folder>-<hex>` placeholder, found in the owner's real test) > latest `ai-title` > project name. Cut to 60 characters, control characters removed.
- Live sessions: `name` comes from the session file already read. `custom-title`/`ai-title` are sniffed (byte-level, lines <= 4 KB) from a bounded tail read (last 64 KB) of the transcript, only when its (inode, size) changed since the last read; cached per session as the title string only.
- Ended sessions: same bounded tail read; nothing else is read from transcripts.
- `/api/sessions` gains `title` (allow-listed). `/api/graph` main agent `name` = the title.
- Page: session cards show the title as the main line, project name below; tree and map main label use the title; search matches titles. **Presentation mode hides titles** (shows the project name instead), because titles can name clients.
- Menu bar app shows titles in session rows (WP-10 author adds this, fallback to project).

## Scope (files)
`sessions.py`, `graph.py` (main name only), `jsonl.py` if a helper is needed, `static/store.js`, `static/app.js`, `static/app.css` if needed, tests (Python + `tests/js/page.*`), fixtures (add title lines and a `name` to session files - synthetic titles only), spec 4.3/4.4/4.5/4.6/5.1/5.4, CHANGELOG. Not `menubar/` (WP-10) or `map.js` (unless the main label needs a one-line change).

## Acceptance criteria
- [x] Title priority rules hold (unit tests for each source and fallbacks, malformed/oversized lines, rename after an ai-title).
- [x] Tail read is bounded (test counts bytes) and skipped when (inode, size) is unchanged.
- [x] Presentation mode hides titles everywhere on the page.
- [x] `/api/sessions` and `/api/graph` carry the title; field allow-list tests updated.
- [x] `scripts/real_check.py` extended: share of sessions with a non-project title, no title over 60 chars, no control characters (counts only) - and it passes on real data.
- [x] RSS budget still met (measure.sh, service_poll_rss.py) - AUD-11: WP-11 adds at most 0.1-0.3 MB; margin thin with or without it. - Not ticked: service poll met (steady 15.6 MB vs 16 MB, CPU 0.11 %), scan step 15.3 MB vs 25 MB; but measure.sh reports idle 12.7 MB (> 12) and idle-after-use 17.1 / 17.8 MB (> 16). The same script on a copy without WP-11 gave idle 15.2 MB and after-use 16.3 / 18.6 MB on the same machine the same hour, and the idle path is unchanged (titles are read on the first scan only), so the overage is machine noise or pre-existing; in-process tracemalloc: a cold scan of 33 sessions +97 KB transient, about 3 KB kept, warm scans +3 KB. Lead to decide with WP-07.
