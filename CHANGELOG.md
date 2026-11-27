# Changelog

All notable changes to this project. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versioning: [SemVer](https://semver.org) - MAJOR breaking, MINOR features, PATCH fixes; tag every production deploy.

## [Unreleased]

### Added
- Page shell (`static/index.html`, `app.css`, `app.js`, `store.js`): dark three-column layout from mockup v2 (stacks below 1100 px), header with live count, attention chip, presentation mode and monitor RSS; session list with sort (recent / RAM), idle-over-1-h filter and header line, background-task lists, other-tool cards and empty state; virtualised agent tree (pinned Needs attention, nested agents, workflows open to phases); detail panel from the graph plus `/api/agent` text on demand, dropped on deselect, never fetched in presentation mode; filters and search dim (map and tree), "/" search, Enter first match, Esc clear; map buttons (Orbit, zoom, Fit, Collapse all, Reduced motion); stub map until `map.js` loads (WP-05).
- Data store: SSE `/api/stream` with one adapter function, ETag polling fallback (5 s / 1 s), no timers while the tab is hidden, "Monitor stopped" banner after 10 s; token kept in `sessionStorage` and removed from the address bar (WP-05).
- Dev-only JS tests `tests/js/page.*.test.mjs` (`node --test`) and `tests/test_static_page.py` (same-origin assets, no inline script/style, no `innerHTML`) (WP-05).
- Live stream `GET /api/stream?session=<id>` (`live.py`): server-sent `snapshot` then `delta` events (only changed sessions / agents / workflows / edges plus removed ids, found by per-item JSON hashes), `: hb` heartbeat after 25 s of silence, `id:` per event, a fresh snapshot on every connection (so `Last-Event-ID` reconnects resync); one scheduler thread for all streams - discovery every 5 s, watched graph every 1 s, nothing at all with no stream open, state dropped and thread ended 30 s after the last stream closes; at most 4 streams (5th 503), closed clients noticed within 1 s, slow readers disconnected (WP-04).
- Monitor's own RSS (`monitor.rssKB`) in the stream every 30 s, taken from the discovery `ps` snapshot (WP-04).
- Agent detail `GET /api/agent?session=&agent=` (`detail.py`): task, last 5 steps (200 chars), result (600 chars, from the task notification / foreground tool_result / journal / own last text), messages (summary lines), tokens and timings; reads at most the last 256 KB of each file, never cached, logged or written; `no-store` (WP-04).
- Static assets `/app.css`, `/app.js`, `/store.js`, `/map.js` served from a fixed allow-list (WP-04, lead request).
- The one `/api/graph` graph is dropped 30 s after the last request that used it (short-lived timer thread); `scripts/measure.sh` checks RSS 35 s after the last `/api/graph` request against 16 MB (WP-04, AUD-04).
- `scripts/stream_rss.py` and a stream step in `scripts/measure.sh` (fresh server: idle, one stream on the 300-agent session for 60 s with growing logs - RSS and CPU, RSS 35 s after close) (WP-04).
- Star map `static/map.js` (classic script, `globalThis.AgentMap`): Canvas2D with a static layer and an animation overlay, pre-rendered star sprites per model family, append-only phase-column layout, near-flat 3D camera (drag, Shift+drag, wheel/pinch, keyboard, fly-to, opt-in orbit), workflow clusters with phase rings, 12-label budget, selective edges, dim predicate, presentation mode, reduced motion, render loop gated on working + visible + on screen; `destroy()` removes every listener, observer and timer (WP-06).
- Dev-only star map demo `tests/js/map-demo.html` with a synthetic 501-agent graph and a perf counter, and `node --test` suites for layout, clusters, labels, edges and loop gating (WP-06).
- Agent graph (`graph.py`, `jsonl.py`): per-session `SessionGraph` with per-file incremental reading (inode, size, offset), long lines kept as 4 KB head + 64 KB tail only, usage/model sniffed from byte slices; direct, nested and workflow agents keyed by agentId and linked by `parentAgentId` / Agent tool_use id / Workflow `runId`; statuses from task notifications, `is_error`, meta `finished` and journal results; tokens de-duplicated per API message; started / message / handover edges; workflow name and phases from the script `meta` (WP-03).
- `GET /api/graph?session=<id>`: allow-listed graph JSON with `ETag`/304, 404 for unknown sessions; one graph kept and refreshed incrementally (WP-03).
- `scripts/graph_rss.py` and a graph step in `scripts/measure.sh` (first-build peak <= 45 MB, steady <= 25 MB on /usr/bin/python3) (WP-03).
- Graph agents carry `family` (opus / sonnet / haiku / fable / other / unknown) beside `model`; the main session gets status `idle` (WP-03, lead check).
- Fixtures mirror the real agent shapes: background Agent calls with `async_launched` results and `<task-notification>` ends, a failed launch, a foreground call, `Workflow` tool calls, one `launched` per journal, `parentAgentId` on nested metas, waiting workflow agents without logs, a SendMessage to `main` (WP-03).
- Session discovery (`sessions.py`, `procs.py`): live/ended sessions from `sessions/<pid>.json` + one `ps` snapshot, pid-reuse check, idle time and agent count by `stat` only, RAM of the process tree, background-task rule, other-AI-tool cards, `--other-tools` option (WP-02).
- `GET /api/sessions`: allow-listed session list with `ETag`/304; scan modules imported on first request only (WP-02).
- Fixtures: real `entrypoint`/`status`/`nameSource`/`pidDomain` values, optional extra sessions with sparse transcripts (`--sessions N`); `scripts/scan_rss.py` and a scan step in `scripts/measure.sh` (WP-02).
- `agentmon` / `python3 -m ai_agent_monitoring`: local server bound to 127.0.0.1, per-run token (`?t=` or `X-Token`), Host check, security headers, 403/405/404 JSON errors, next free port when 7311 is taken (WP-01).
- `fsguard`: the single gate for opening files under `--claude-dir`; refuses `sessions/*.key`, `messagingSock`, `../` escapes and symlinks pointing outside (WP-01).
- `model.py` dataclasses for sessions, agents, workflows and edges (spec 5.2) (WP-01).
- Server limits (AUD-01, ADR-011): absolute 10 s deadline for the request line and headers, at most 32 concurrent connections (over the cap closed at once, no thread); `hmac.compare_digest` fallback if `_operator._compare_digest` is missing (WP-01).
- `scripts/flood_rss.py`; `scripts/measure.sh` also measures RSS under a 2000-connection flood and enforces limits only on /usr/bin/python3 (ADR-010) (WP-01).
- Synthetic, deterministic fixture generator `tests/fixtures/make_fixtures.py` with `FORMATS.md`, unittest suite, and `scripts/measure.sh` for idle RSS (WP-01).
### Changed
- Known cost (accepted, AUD-04): every accepted stream runs one full discovery scan and graph build under the hub lock before its headers are sent, so rapid reconnects cost a `ps` + build each and briefly hold up the scheduler and `/api/agent` (WP-04).
- A failing discovery scan in the stream is retried every 5 s, not on every 1 s graph tick (WP-04, AUD-04).
- `/` and the four static assets no longer need the token (Host check still applies); every `/api/*` still does (WP-04, lead decision).
- `sessions.ScanResult` carries each live session's session-file `status` for the stream (WP-04).
- `Session` model: new `state` field; `rssKB` is null when unknown (WP-02).
### Deprecated
### Removed
### Fixed
- Star map: labels no longer stack in dense groups (overlap skip for every label, "6 quiet" summary); first view fitted after an empty graph or a late canvas resize; family lookup ignores prototype keys and one bad frame cannot stop the loop; only the primary button selects (WP-06, lead check + AUD-06 Lows).
- Main session no longer always shows "waiting": working from the session file's busy status or transcript activity within 2 min, idle otherwise, done when the process is gone (WP-03, lead check).
- Model names: the full id from the agent log wins over the meta alias, so one session no longer mixes "opus" and "claude-opus-5-5" (WP-03, lead check).
- `/api/graph` liveness uses the WP-02 live rule with a one-pid `ps` (pid reuse detected); a Workflow tool_result over 256 KB keeps its runId; symlinked `subagents/`, `wf_*` and `workflows/scripts` folders are not followed; a long line still being written is no longer re-read on every refresh (AUD-03 Lows).
- Ended sessions no longer serve their (possibly reused) pid; without a known cwd they show the last part of the project folder name instead of the whole path-like folder name; a symlinked `<sessionId>` folder is not walked (AUD-02 Lows, WP-03).
### Security

## [0.1.0] - unreleased

- First version.
