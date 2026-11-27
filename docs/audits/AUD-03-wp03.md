Audit - WP-03
Base: 6122bb2 + working tree (git diff HEAD + untracked graph.py, jsonl.py, test_graph.py, test_jsonl.py, scripts/graph_rss.py, WP-03 doc)
Verdict: APPROVE

High:   none.
Medium: none.

Low:
- ai_agent_monitoring/graph.py:748-760 (`session_live`) - `/api/graph` liveness is `kill(pid, 0)` only, no `ps` start-time reuse check. A stale `sessions/<pid>.json` whose pid was reused makes an ended session look live (status working/quiet instead of abandoned). Fallback endpoint only, no data exposure; WP-04 must pass the scan's liveness (as the author notes). Accepted deviation.
- graph.py:513-533 - a symlinked `subagents/` (or `workflows/`) directory is followed by `scandir` (only `<sid>` and `wf_*` are link-checked). Probe: `subagents -> outside dir` lists the outside `agent-*` ids and stat mtimes; contents are NOT read (FsGuard refuses, tokens 0, name ""). Leak is names + mtime only. Add an `islink` check on `subagents` like `<sid>`.
- jsonl.py `_consume` - a very long partial last line (still being written) is re-read from its start on every refresh (offset stays at the last newline), so a growing multi-MB line costs O(n^2) bytes read until finished. Memory stays bounded (head 4 KB + tail 64 KB); only I/O.
- graph.py:119-141 `long_line` - a Workflow tool_result over 256 KB is not parsed, so its `runId` is missed and the run's parent falls back to `main` (wrong parent if a nested agent launched it). Also a user-typed queued prompt containing a literal `<task-notification>` block would be trusted (graph.py:102). Both rare, local, owner's own data.
- tests/test_jsonl.py - mutating the in-chunk long-line branch (`sink.long_line(data, data)`) leaves all tests green: the "head and tail only" guarantee is pinned only for the chunk-spanning path. Mutating the shrink check in `read` also survives, but `fstat` size < offset covers it (equivalent).
- Symlinked `agent-*` files in `subagents/` are not followed (stat nofollow + regular-file check), tested; no finding.
- Spec 7 line 145 still says idle <= 12 MB without noting it is measured before the first request (AUD-02 Low). Measured idle median 9.9 MB, one sample 12.7 MB (noise as in AUD-02); after requests 14-16 MB.

AUD-02 Lows: ended project = last path part of the folder (`folder_tail`; a name with `-` is truncated, documented) - fixed + test; symlinked `<sessionId>` not walked - fixed + test (mutation fails 1); dead pid not served for ended sessions - fixed + test (mutation fails 1); scan lock test - added (`test_parallel_requests_run_one_ps_at_a_time`, author reports removal now fails it; not re-mutated by me).

Author deviations: killed/stopped = abandoned - accepted (spec 5.3 documents it, user stop is not a failure). Workflow agents never failed - accepted (no real shape; Appendix A). Liveness without ps - accepted, see Low 1. Resumed finished agent stays done - accepted.

Correctness: linking (parentAgentId > toolUseId owner > main; workflow parent = launcher from Workflow tool_result runId), status order (failed > done > abandoned > not-live abandoned > waiting > quiet > working), `async_launched` is "launched" not done (mutation fails 5 tests), model fallback meta -> log -> "unknown" (`inherit` ignored), token sum with same-message-id de-dup (mutation fails), edges started/message/handover, summary <= 120 and no body, all match spec 5.3/4.6. Tail reader: offset at last newline, partial lines not delivered, >256 KB lines delivered as 4 KB head + 64 KB tail only (verified: a 300 KB line gives (4096, 65536)), inode change / shrink / delete reset, byte-slice sniffers match only unescaped `"usage":{"input_tokens":` so keys inside strings (escaped quotes) cannot fool them; the last usage object wins. No line is fully materialised beyond MAX_LINE + one 64 KB chunk.

Security / privacy: `/api/graph` returns only the Agent/Workflow/Edge `to_dict` allow-list; retained text is limited to agent description / label / phase titles / workflow name (<= 80) and SendMessage summary (<= 120), as spec 4.6 allows; no prompt, result, message body or step text is stored (tests: allow-list, summary cap, body dropped). Errors: 500 `graph_failed` logs only the exception class. 403 before anything (token/Host), 404 for missing, repeated, malformed or unknown session (safe_id on session and agent ids, locate uses `follow_symlinks=False`). Every file open goes through `FsGuard.open_read` (spy test `test_only_guarded_opens`); meta and script reads are size-capped; ids are charset-limited so paths cannot be built from log content. Caps: 5000 agents, 500 workflows, 2000 message targets, 50 phases.

Mutation tests (scratch copy, /usr/bin/python3): async_launched=done (5 fail), failed rule off (2), not-live abandoned off (1), usage de-dup off (1), quiet rule off (3), toolUseId linking off (1), name limit (1), workflow runId parse (1), symlink walk (1), dead pid (1), folder tail (1) all caught; survivors: in-chunk long-line branch (Low), shrink check (equivalent), server `safe_id` (equivalent, `locate` also checks).

Checked:
- `/usr/bin/python3 -m unittest discover -s tests` (3.9.6) and `python3 -m unittest discover -s tests` (3.14.7): 185 tests each, OK.
- `scripts/measure.sh` on /usr/bin/python3: idle median 9.9 MB (limit 12); sessions scan 14.4 MB; first /api/graph build 301 agents 119 ms, peak 16.0 MB (limit 45), steady 16.0 MB (limit 25), next refresh 6 ms; flood 16.6 MB. All within budget.
- Probes in scratchpad aud03: symlinked `subagents` dir, 300 KB line through TailReader. All processes started were killed (pgrep clean).
- Not checked: real `~/.claude` (forbidden), graph_rss.py standalone modes, 3.14 RSS (reported only per ADR-010), the real-stack check the lead owns.

---

Confirmation audit - WP-03
Base: 6122bb2 + working tree after the author's fixes (a)-(c)
Verdict: APPROVE

High:   none.
Medium: none.

Low:
- Typed prompt quoting a `<task-notification>` (graph.py queue-operation / origin check) can still flag an agent failed. Judged acceptable as left open: the text must be typed by the owner into their own session, the only effect is one agent's status chip in the owner's local view, nothing is exposed or written, and a fix needs the exact (unstable) origin shape. Revisit only if the real format gains a reliable discriminator.

Checked:
- (a) Main status: `main_status` = done when not live; working when busy or activity <= 2 min; else idle (never quiet). Spec 4.4, 5.2, 5.3 and AGENT_STATUSES agree. Mutations (idle -> waiting, busy ignored) fail 3 and 2 tests.
- (b) `model` prefers the log's full id, then the meta alias, then "unknown"; `family` via `model_family` (opus/sonnet/haiku/fable/other/unknown) is on the served allow-list and in spec 5.2. Mutations (preference swapped, other -> unknown) fail 1 and 2 tests. The shared model.py change is small and spec-backed.
- (c) Long Workflow result runId now sniffed from head/tail; `subagents`, `workflows` and `scripts` directory symlinks refused (mutation fails 1 test); liveness uses the WP-02 rule with a one-pid `ps -p`, falling back to kill(pid, 0) if ps fails; spec 7 now states idle is measured before the first request. My earlier Lows are resolved.
- `/usr/bin/python3` and `python3` suites: 200 tests each, OK. `scripts/measure.sh`: idle median 5.8 MB (limit 12), scan 13.9 MB, first graph build 301 agents 83 ms, peak 16.0 MB (limit 45), steady 16.0 MB (limit 25), flood 16.7 MB. pgrep clean afterwards.
- Not re-checked: real `~/.claude`, growing-partial-line re-read fix beyond the passing tests.
