# Changelog

All notable changes to this project. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versioning: [SemVer](https://semver.org) - MAJOR breaking, MINOR features, PATCH fixes; tag every production deploy.

## [Unreleased]

### Added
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
- `Session` model: new `state` field; `rssKB` is null when unknown (WP-02).
### Deprecated
### Removed
### Fixed
- Main session no longer always shows "waiting": working from the session file's busy status or transcript activity within 2 min, idle otherwise, done when the process is gone (WP-03, lead check).
- Model names: the full id from the agent log wins over the meta alias, so one session no longer mixes "opus" and "claude-opus-5-5" (WP-03, lead check).
- `/api/graph` liveness uses the WP-02 live rule with a one-pid `ps` (pid reuse detected); a Workflow tool_result over 256 KB keeps its runId; symlinked `subagents/`, `wf_*` and `workflows/scripts` folders are not followed; a long line still being written is no longer re-read on every refresh (AUD-03 Lows).
- Ended sessions no longer serve their (possibly reused) pid; without a known cwd they show the last part of the project folder name instead of the whole path-like folder name; a symlinked `<sessionId>` folder is not walked (AUD-02 Lows, WP-03).
### Security

## [0.1.0] - unreleased

- First version.
