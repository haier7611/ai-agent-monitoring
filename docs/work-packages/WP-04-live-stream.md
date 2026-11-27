# WP-04 - Live stream and agent detail

**Status:** Building &nbsp;|&nbsp; **Depends on:** WP-02, WP-03 &nbsp;|&nbsp; **ADR:** ADR-003, 010, 011 &nbsp;|&nbsp; **Audit:** -

## Goal

Push live changes to the page and do no work at all when nobody is watching (spec 3, 4.6, 5.4): an SSE stream with snapshot + deltas, client-gated scanning, idle shutdown of per-session state, and the on-demand `/api/agent` detail endpoint.

## Scope

- **In:** `GET /api/stream?session=<id>` (SSE), a scheduler that runs session discovery every 5 s and the watched session's graph refresh every 1 s only while at least one stream is open, idle shutdown 30 s after the last stream closes (drop SessionGraph state, stop timers), `GET /api/agent?session=&agent=` detail, header figure "monitor RSS" (own RSS every 30 s while a client is connected, spec 4.2) included in the stream, tests, spec updates.
- **Out:** any UI (WP-05/06; a minimal test page is not needed - test with a raw HTTP client).

## Approach

- SSE on the existing minimal server (ADR-011): `Content-Type: text/event-stream`, `Cache-Control: no-store`, events `snapshot` (sessions + graph of `session` if given), `delta` (only changed sessions / agents / edges, plus removed ids), `: hb` every 25 s, `id:` per event; `Last-Event-ID` -> resend a snapshot. Switching session = client opens a new stream.
- Stream connections count against the 32-connection cap; at most 4 concurrent streams (5th -> 503 JSON error). The 10 s request deadline applies to reading the request only, not to the open stream. A dead client is detected on write failure and its slot released.
- One scheduler thread (or timer on the server loop) shared by all streams; per watched session one SessionGraph; a session not watched by any stream is dropped after 30 s. No thread per stream beyond the connection's own handler.
- Deltas: diff by stable id against the last sent state, kept as small per-id hashes (not full copies).
- `/api/agent`: reads on demand from that agent's log (and the parent's tool_result for the result): description/label, last 5 steps (tool name + up to 200 chars), result summary (first 600 chars), messages sent/received (summary line only), tokens, timings. Streams from the end of the file with a bounded read (e.g. last 256 KB) - never loads whole logs; never caches, never logs; response `Cache-Control: no-store`. Unknown session/agent -> 404.

- Known cost (AUD-04, accepted): a stream connect runs one full scan and graph build under the hub lock before the headers are sent; rapid reconnects pay it each time.
- AUD-04 fixes: the `/api/graph` graph is dropped 30 s after its last use; a failing scan is retried at the 5 s discovery interval.

## Acceptance criteria

- [x] With no stream open, no `stat`, no file read and no `ps` happen (spy test over 35 s with an injectable clock - do not sleep 35 s in tests). - `GatingTests.test_no_work_before_any_stream`, `test_no_work_after_last_stream_and_state_dropped_at_30s`
- [x] With a stream open: discovery every 5 s, watched graph every 1 s; a file append shows up as a `delta` within 2 s. - `test_discovery_every_5s_graph_every_1s`, `test_snapshot_headers_and_delta_within_2s` (production timers)
- [x] Snapshot then deltas; heartbeat every 25 s; `Last-Event-ID` gets a fresh snapshot; deltas only contain changed items. - heartbeat is sent after 25 s with nothing else sent (spec 4.6); `DeltaTests`, `test_heartbeat_and_deadline_does_not_cut_stream`, `test_last_event_id_gets_fresh_snapshot`
- [x] 30 s after the last stream closes, per-session state is dropped (test) and RSS returns to the "idle after use" limit (<= 16 MB, measured). - measured 8.7 MB 35 s after close on /usr/bin/python3 3.9.6 (`scripts/measure.sh`, 27 Nov)
- [x] 5th concurrent stream refused; killed clients release their slot; token/Host checks apply to the stream. - `test_fifth_stream_503_and_killed_client_releases_slot`, `test_close_releases_slot_with_default_poll`, `test_token_host_and_session_checks`
- [x] `/api/agent` returns the spec 4.5 fields with the length caps, bounded read on a multi-MB log, 404 for unknown ids, `no-store`; text never appears in logs or on disk (test). - `AgentDetailTests` (5 MB log: at most 3 x 256 KB read)
- [x] RSS with one stream watching the 300-agent fixture for 60 s stays <= 25 MB; CPU average reported. - /usr/bin/python3 3.9.6, five logs appended every second: peak 16.1 MB, steady avg 12.5 / max 13.9 MB, CPU 1.37 % average, 60 delta events

## Test plan

Unit: delta diffing, scheduler gating with fake clock, detail extraction caps. Integration: real server, raw socket SSE client, append to fixture files and observe deltas; slot release on abrupt close. Lead's real check: stream a live real session for a minute (counts only).

## Docs to update

Spec 4.2 (RSS figure), 4.5, 4.6 (event shapes), 5.4 if timings change, CHANGELOG, this file's ticks.
