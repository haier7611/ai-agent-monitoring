# WP-02 - Session discovery

**Status:** Building &nbsp;|&nbsp; **Depends on:** WP-01 &nbsp;|&nbsp; **ADR:** ADR-003, 010 &nbsp;|&nbsp; **Audit:** -

## Goal

The data behind the left column (spec 4.3): every Claude Code session on this Mac with state, idle time, RAM, background tasks and agent count, plus simple cards for other AI tools - cheaply, from one `ps` snapshot and `stat` calls.

## Scope

- **In:** `ai_agent_monitoring/sessions.py` (discovery), `ai_agent_monitoring/procs.py` (one `ps` snapshot -> process tree), a scan entry point that returns `Session` objects (spec 5.2) plus other-tool cards; `GET /api/sessions` JSON with `ETag`/304 (spec 4.6); fixture updates; tests.
- **Out:** agent graph (WP-03; agent count may use a cheap file count of `subagents/agent-*.meta.json` + workflow `started` lines sniffed - no full parsing), SSE and client gating (WP-04; this WP only provides a function the stream will call), UI.

## Approach

- Live = `sessions/<pid>.json` (via fsguard) whose pid exists in the `ps` snapshot and whose command looks like Claude Code. Ended = transcript mtime within 24 h and no live process; found by scanning `projects/*/` top-level `*.jsonl` mtimes (`os.scandir`, no reading).
- Map session -> transcript: `projects/<cwd with / replaced as Claude Code does>/<sessionId>.jsonl` - verify the real folder-name rule against key names only; fall back to searching `projects/*/<sessionId>.jsonl`.
- Idle = now - newest mtime of the transcript and its `<sessionId>/` subtree (stat only, bounded walk).
- RAM = RSS of pid + descendants from `ps -axo pid=,ppid=,rss=,%cpu=,etime=,comm=` run once per scan via `subprocess` with a timeout; argv list, no shell.
- Background tasks = descendants older than 60 s whose name is in a small list (`sleep`, `ping`, `node`/`python` dev servers listening... keep it simple: names `sleep`, `ping`, `tail`, `watch`, `caffeinate`, plus any process whose name is not an MCP server/shell and is older than 10 min) - document the exact rule in the spec.
- Entrypoint: map the real values seen in `sessions/*.json` (verify; WP-01 fixtures invented them - AUD-01) to VS Code / CLI / desktop / unknown.
- Other tools: processes whose basename matches the configurable list (`--other-tools` CLI option, default from spec 4.3), not descendants of a Claude session.
- `/api/sessions`: ETag = hash of the serialised body; 304 on match. No caching between calls beyond what's needed for the ETag.

## Acceptance criteria

- [x] Live/ended/idle/RAM/background-task rules from spec 4.3 hold on fixtures (live pid = the test process or a child it spawns; dead pid = one known not to exist). Rule tests use an injected `ps` table (fixture pids 41001/41002); `RealProcessTests` uses real `ps` with a spawned process named `claude` and a `sleep` grandchild; the ps-failure path uses the test process's own pid.
- [x] Only `sessions/<digits>.json` is opened (canary test from WP-01 still passes for the scan path). `StatOnlyScaleTests` spies on `os.open`, `builtins.open` and `io.open`: exactly 33 opens, all `sessions/<digits>.json`.
- [x] `ps` failure or timeout -> sessions still listed with RAM "unknown", no crash.
- [x] Malformed / half-written `sessions/*.json` (truncated JSON, wrong types, missing keys) is skipped with no crash.
- [x] 30 sessions + 4 GB-style tree: a scan does stat calls only (no transcript reads) - test counts opens. 30 sparse 256 MB transcripts (7.5 GB apparent) + the 300-agent session.
- [x] `/api/sessions` returns the spec 4.3 fields only (allow-list), 304 on matching ETag, 403 without token.
- [x] Scan time and RSS reported: one scan of the 300-agent fixture + 30 sessions, on /usr/bin/python3; idle budget still met. 27 Nov: scan 43-50 ms, RSS after 13.8-14.3 MB (limit 25 MB); idle median 7.4-12.6 MB over 4 runs - noisy on this Mac (phys_footprint steady at 8.4 MB); the committed WP-01 tree measured 9.9-12.0 MB in the same runs, so the noise is not from WP-02 (discovery modules load on first request only).

## Notes (author, WP-02)

- `model.py` changed (shared path): `Session.state` added and `rss_kb` is `None` when unknown - both needed by spec 4.3 (state on the card, RAM "unknown"); spec 5.2 updated.
- `cwd` and CPU are not served by `/api/sessions` (4.3 cards show the project name only).
- Liveness also accepts the process name `node` (npm installs); unverified on this Mac, where only `claude` is seen.

## Test plan

Unit: ps parsing (odd widths, etime formats `mm:ss`, `hh:mm:ss`, `d-hh:mm:ss`), tree building, background-task rule, entrypoint mapping, malformed json. Integration: real `ps` with a spawned `sleep` child; server endpoint with ETag. Real check by lead against the real `~/.claude` (read-only).

## Docs to update

Spec 4.3 (exact background-task and entrypoint rules), 5.1 if a source differs, FORMATS.md, CHANGELOG, this file's ticks.
