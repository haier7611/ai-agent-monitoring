# WP-03 - Agent graph

**Status:** Building &nbsp;|&nbsp; **Depends on:** WP-01, WP-02 &nbsp;|&nbsp; **ADR:** ADR-003, 009, 010 &nbsp;|&nbsp; **Audit:** -

## Goal

For one chosen session, build the full live agent graph (spec 5.2-5.4): main session, direct agents, workflows with phases, workflow agents, nested agents, their statuses, models, tokens and the started / message / handover edges - read incrementally and cheaply enough for sessions with 300-500 agents and multi-GB logs.

## Scope

- **In:** `ai_agent_monitoring/graph.py` (per-session graph builder with per-file incremental state), `ai_agent_monitoring/jsonl.py` (or similar: byte-offset tail reader, long-line skipping, byte-slice sniffing), `GET /api/graph?session=<id>` with ETag/304 (spec 4.6), fixtures + tests. Also the AUD-02 Lows (board "Later"): ended sessions show the project's last path part, not the raw folder name; do not follow a symlinked `<sessionId>` folder in the idle walk; do not serve a dead pid for ended sessions; test the scan lock.
- **Out:** SSE/client gating and the `/api/agent` detail endpoint (WP-04), any UI.

## Approach

- One `SessionGraph` object per watched session holding: per file `(inode, size, offset)` and the small derived facts only (ids, parent, kind, name, model, phase, timestamps, token sums, status inputs). Never message text, prompts or results.
- `refresh()` stats known files and new ones (new `agent-*.meta.json`, new `wf_*` folders), reads only appended bytes, updates facts, returns whether anything changed (for ETag/deltas later).
- Reading rules from spec 5.4: skip lines over 256 KB for graph building but still sniff event type + agentId from their first 4 KB; sniff `"usage"`/`"model"` slices before `json.loads`; reset on inode change or shrink; tolerate partial last lines (keep offset at the last newline).
- Linking, status and model-fallback rules exactly as spec 5.3. Verify against the real files (key names, shapes, distinct enum values only): where workflow agents' own logs live, how nested agents link to a subagent parent, the tool_result shape that marks an error (failed), the SendMessage tool_use shape, the workflow script `meta.phases` shape.
- Workflow name and phase order from the script file; if missing, phases in order of first appearance.
- Layout is NOT computed here (front end, WP-06); the graph carries a stable insertion order per parent.

## Acceptance criteria

- [x] Direct, workflow and nested agents appear keyed by agentId, linked to the right parent (fixture with all three kinds, nested depth 2).
- [x] Status rules: working, quiet, waiting, done, failed, abandoned each covered by a fixture case; times injectable for tests.
- [x] Model fallback (meta -> log -> "unknown") and missing `finished` handled.
- [x] Tokens summed per agent (input, output, cache read, cache write) from usage, without parsing whole huge lines.
- [x] Edges: started (parent -> child), message (SendMessage, summary max 120 chars), handover (one per phase pair) - and no message body stored.
- [x] Incremental: appending lines updates the graph; a second refresh with no change reads 0 bytes (test counts bytes read); truncated / replaced file resets cleanly; partial last line handled.
- [x] A journal with multi-MB result lines and a 300-agent session: first build peak RSS <= 45 MB and steady <= 25 MB on /usr/bin/python3; report build time.
- [x] `/api/graph` allow-listed fields only, ETag/304, 403 without token, 404 unknown session.
- [x] AUD-02 Lows fixed with tests.

## Results (author, 27 Nov 2026)

- RAM, `scripts/measure.sh` on /usr/bin/python3 3.9.6, 3 runs (idle 5.5-8.1 MB, after the sessions scan 13.6-14.2 MB): first `/api/graph` build of the 300-agent fixture (two ~3 MB journal result lines) **peak 16.0-16.5 MB** (polled every 5 ms; limit 45), **steady 12.8-16.3 MB** after five more requests (limit 25), **build 98-158 ms**, next refresh 6 ms. In-process true peak (`graph_rss.py --inproc`, ru_maxrss): the build adds 2.8-3.3 MB, 77-123 ms. Python 3.14.7 (reported only, ADR-010): peak/steady 24.1 MB, 84 ms.
- Tests: `tests/test_jsonl.py` (15), `tests/test_graph.py` (34), graph endpoint and scan-lock tests in `tests/test_server.py`, AUD-02 tests in `tests/test_sessions.py`; 185 tests green on 3.9.6 and 3.14.7. Removing the scan lock now fails `ScanLockTests`.
- Real-format findings in `tests/fixtures/FORMATS.md` ("Agent graph shapes"); rules in spec 5.3/5.4 and the graph JSON in spec 4.6.
- Deviations: waiting = "known but no log lines yet" (real journals have one `launched` per run, not per agent); task notifications `killed`/`stopped` show as abandoned, not failed; workflow agents are never failed (no real shape yet, spec Appendix A); `/api/graph` liveness uses `kill(pid, 0)` without the `ps` reuse check (WP-04 passes the scan's liveness); a finished agent woken again by SendMessage (`resumedAgentId`) stays done.

## Fixes after AUD-03 and the lead's real-stack check (27 Nov 2026)

- Main status: `done` when the process is gone, `working` when the session file says `busy` or the transcript changed within 2 min, else `idle` (new status, main only; chosen over `quiet` so an idle lead is not "needs attention"). `model.py` changed: `AGENT_STATUSES` + `idle`, `Agent.family`, `model_family()`, `MODEL_FAMILIES`.
- Model: log full id first, then meta alias, then "unknown"; `family` served.
- AUD-03 Lows: long Workflow tool_result runId sniffed from head/tail; symlinked `subagents/`, `wf_*`, `workflows/scripts` not followed; in-chunk long-line test; a growing long partial line keeps its head/tail and is not re-read; `/api/graph` liveness = WP-02 rule with `ps -p <pid>`. Not fixed: a user-typed queued prompt holding a literal `<task-notification>` is still trusted (rare, owner's own data).
- 200 tests green on 3.9.6 and 3.14.7. RSS (/usr/bin/python3, 3 runs): first build peak 16.0-16.9 MB, steady 15.9-16.9 MB, build 85-130 ms, next refresh 9-10 ms (the one-pid `ps` adds about 3 ms).

## Test plan

Unit: tail reader (offsets, partial lines, long lines, resets), sniffers, linking, status rules with injected clock, workflow script parsing. Integration: fixture tree + server endpoint; append-while-reading. Lead's real check against the real `~/.claude` (read-only, counts only) on a large session.

## Docs to update

Spec 4.6 (graph JSON shape), 5.1-5.4 where the real formats differ, FORMATS.md, CHANGELOG, this file's ticks; resolve spec Appendix A "Failed status" if a real failed run can be identified by shape.
