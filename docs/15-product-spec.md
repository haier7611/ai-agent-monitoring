# Product spec - AI Agent Monitoring

Last updated: 27 Nov 2026 (WP-04, WP-05). Status: **draft for owner confirmation**. Nothing is built yet; this is the product as decided. Every behaviour change updates this file in the same change. If code and this spec differ, **this spec wins** and the code is fixed (or the spec is amended first with the owner's OK).

Background, research and the design review live in [../PLAN.md](../PLAN.md). Mockup (synthetic data): https://claude.ai/artifact/5tBYoH5GtYtMWRJ8a1Luo6#artboard-Dashboard-v2

## 1. Purpose and users

- **What it is**: a tiny, local, read-only monitor for Claude Code sessions on one Mac. It lists the sessions running on the machine and, for the chosen session, shows a live map of every agent in it - including workflow agents, which the VS Code agent map does not show.
- **Main goal**: lightness. The monitor must use as little RAM and CPU as possible and must never be the thing slowing the Mac down. When a feature and lightness conflict, lightness wins (ADR-003).
- **User**: one developer on their own Mac (first user: Hai), working in VS Code or the terminal. Open source (MIT) so others can run it on their own machine.
- **Not**: a history viewer, a usage/billing dashboard, a controller (no stop/kill), a multi-device or cloud service, a notifier.

## 2. Roles and permissions

| Role | Can | Cannot |
|---|---|---|
| Local user (holds the per-run token) | View sessions, agents, agent detail on this Mac | Change, stop or message any session; see anything from another machine |
| Any other web page / process without the token | Nothing (HTTP 403) | Read any endpoint |

There are no accounts. Access is: bound to `127.0.0.1` + correct `Host` header + random per-run token (section 7).

## 3. Main flows

1. **Start**: user runs `agentmon` in a terminal. It binds `127.0.0.1:<port>` (default 7311, next free port if taken), prints one line `AI Agent Monitoring: http://127.0.0.1:7311/?t=<token>` and opens nothing else. With no browser connected it does no scanning work at all.
2. **Open**: user opens the printed URL. The page connects to the live stream (SSE) and gets a snapshot of the session list.
3. **Pick a session**: user clicks a session card. The server starts watching that session only and streams its agent graph (snapshot, then deltas).
4. **Watch**: agents appear as stars as they start; statuses change as they work, finish, fail or go quiet. Workflows with more than 8 agents appear as one cluster star until expanded.
5. **Inspect**: user clicks a star or a tree row. The detail panel loads that agent's task summary, last few steps and result summary **on demand** (never cached on disk, dropped from memory when deselected).
6. **Leave**: user closes the tab. Within 30 s of the last client disconnecting, the server stops all scanning, drops per-session state and returns to the idle footprint.
7. **Stop**: Ctrl+C in the terminal. No files are left behind.

## 4. Screens / endpoints

### 4.1 Page layout (one page, dark theme, three columns)
- Left: session list. Centre: session header + agent map. Right: agent tree (top) + detail (bottom).
- Below 1100 px wide the columns stack (sessions, map, tree/detail). No horizontal page scroll.
- Colour means **model only**: Opus violet, Fable pink, Sonnet teal, Haiku lime, other/unknown grey - always with a text label too. UI chrome is neutral grey on a near-black ground.
- At 1100 px and wider the page fits the window (no page scroll): the tree takes the free height of the right column, the detail at most 62% of it, each scrolls on its own.
- **Token** (WP-05): read from `?t=` once, kept in `sessionStorage` (memory only if storage is blocked) so a reload still works, then removed from the address bar with `history.replaceState`. Sent as `X-Token` on `fetch`, as `?t=` on the stream. With no token the page shows only "Open the link printed by agentmon in the terminal".
- **Data** (WP-05): the SSE stream (4.6) while it is open; if it cannot open or closes for good, ETag polling of `/api/sessions` every 5 s and `/api/graph` every 1 s. No timer runs while the tab is hidden; polling resumes when it is visible again. "Monitor stopped - restart agentmon" shows after 10 s without a good response.
- Session column shows at most 200 cards; the pinned "Needs attention" tree group at most 200 rows (the header shows the full count; every agent also stays in its own place in the tree).

### 4.2 Header
- Product name, count of live sessions ("N live sessions"), "⚠ N need attention" chip (failed + quiet agents in the selected session, main session excluded; hidden at 0; click selects and flies to the first), and the monitor's own measured RSS ("monitor 11 MB", never an estimate): its own row in the discovery `ps` snapshot, published in the stream every 30 s while a stream is open (`monitor.rssKB`, null if `ps` failed).
- **Presentation mode** toggle: hides task, result, message and step text everywhere (shows "hidden"), for sharing the screen with clients. Remembered per browser (`localStorage`, ignored if blocked). While it is on, `/api/agent` is not called at all, so no detail text reaches the page; agent names (labels) stay visible. The monitor RSS is hidden until the stream has sent it.
- No usage gauge and no notifications in v1 (ADR-004, ADR-005).

### 4.3 Session list (left)
- One card per Claude Code session on this Mac: project name (last path part of cwd), entrypoint (VS Code / CLI / desktop / unknown), state (working / idle / ended), idle time, RAM, agent count, background tasks.
- **Live** = `~/.claude/sessions/<pid>.json` is valid (object; `pid` an integer equal to the file name; `sessionId` of letters, digits, `-`, `_`, at most 64 characters; file at most 64 KB), its pid is in the `ps` snapshot, the process name (basename of `comm`, lower case) starts with `claude` or is `node`, and the process started no more than 120 s after the file's `startedAt` (otherwise the pid was reused). Malformed files are skipped. If `ps` fails or times out (5 s), liveness falls back to "the pid exists" (`kill(pid, 0)`) and RAM is unknown.
- **Ended** = not live, and the transcript `projects/*/<sessionId>.jsonl` changed in the last 24 h; shown dimmed below live ones. An ended session never serves a pid (it may already belong to another process). With no `sessions/<pid>.json` left it shows entrypoint "unknown" and, when no other session file gives its cwd, the last `-`-separated part of the project folder name (the full folder name spells the whole cwd path, which is not served; a name that itself holds `-` cannot be recovered).
- **Transcript** = `projects/<folder>/<sessionId>.jsonl`, where folder = cwd with every character that is not an ASCII letter or digit replaced by `-`; if not there, any `projects/*/<sessionId>.jsonl` (newest). Found by `os.scandir` + `stat` only; never opened by discovery.
- **State**: ended if not live; else working if the session file's `status` is `busy`, idle if it is `idle`; with no `status`, working if there was activity in the last 2 min, else idle.
- **Entrypoint**: `entrypoint` field of the session file: `claude-vscode` (or any value containing `vscode`) = VS Code; `cli` = CLI; `claude-desktop` (or any value containing `desktop`) = desktop; anything else or missing = unknown. Only `claude-vscode` has been seen in real files so far (tests/fixtures/FORMATS.md).
- **Idle time** = now minus the newest mtime of the session's transcript and its `<sessionId>/` folder (bounded walk: 4 levels, 20 000 entries, `stat` only; a `<sessionId>` that is a symlink is not walked).
- **Agent count** = number of `subagents/agent-*.meta.json` and `subagents/workflows/<runId>/agent-*.meta.json` file names (counted, not read).
- **RAM** = RSS of the session process plus all its descendants, from one `ps` snapshot (`/bin/ps -axo pid=,ppid=,rss=,%cpu=,etime=,comm=`, argv list, no shell, 5 s timeout).
- **Background tasks** = long-running descendants that are not MCP servers or the shell running the current tool (name, pid, age). Exact rule: direct children of the session process that are not shells (`sh`, `bash`, `zsh`, `dash`, `fish`, `ksh`, `tcsh`, `csh`) are MCP servers or helpers and are never tasks, nor anything below them. A direct child shell older than 10 min (longer than a foreground Bash tool call may run) is one task, named after its oldest non-shell descendant (e.g. `sleep`, `npm`), else after the shell. Inside a younger shell, any `sleep`, `ping`, `tail`, `watch` or `caffeinate` at least 60 s old is a task. At most 50 per session, oldest first. Processes that detached from the session (re-parented to launchd) are not seen. Shown as a count; the card expands to list them.
- Sessions idle over 1 h that still hold RAM are flagged; the column header shows "Idle over 1 h: N holding X MB".
- Sort: recent (default) or RAM. Filter: all / idle over 1 h.
- **Other AI tools**: processes whose name (basename of `comm`, lower case, exact match) is in a configurable list (`--other-tools a,b,c`; empty for none; default: `codex`, `copilot`, `gemini`, `aider`, `cursor-agent`) appear as simple cards (name, pid, RAM = process + descendants, CPU, age) with no agent map. Processes inside a live Claude session's tree are not listed, and a match whose parent has the same name is folded into its parent. No log reading for them in v1.
- Read-only: shows the pid of live sessions so the user can close a session themselves. No kill button.
- Empty state: "No Claude Code sessions found in ~/.claude/sessions" ("No sessions idle over 1 h." when the filter leaves none).
- **Opening** (WP-05): on first load the page reopens the session this tab last watched (`sessionStorage`) if it is still listed, else the most recent live session; with no live session it waits for a click ("Pick a session").

### 4.4 Agent map (centre)
- Each agent is a star: white core, soft halo tinted by model colour, thin horizontal and vertical rays. The main session is the largest star.
- **Layout**: deterministic and append-only - a new agent never moves existing stars. Main session at the left; direct agents in a column next to it; each workflow as phase columns left to right (agents of one phase spread vertically and in depth). No force layout.
- **3D, near-flat**: opens at pitch about -15 degrees with no rotation, fitted to all stars on the first graph of a session (and when the canvas is resized before the user has moved the camera); later updates never move the camera. Drag rotates, Shift+drag pans, wheel/pinch zooms. Buttons: zoom -, zoom +, Fit, Collapse all, Orbit (opt-in slow rotation, stops after 60 s without input).
- **Clusters**: a workflow with more than 8 agents starts collapsed as one cluster star: neutral white halo, ring with one segment per phase (done solid, running pulsing, not started faint), label `wf N: name done/total` plus the worst status (`✕n` beats `!n`). Click expands it; other stars dim to 30%. At most 2 workflows open at once; a third closes the oldest unless it has failed/quiet agents.
- **Status, without extra colour**: working = long rays + twinkle (max 20 twinkling at once); quiet = "!" + slow blink; failed = ✕ in the core, no rays; waiting = hollow dashed ring; done = small steady point, no rays; abandoned = done look with "abandoned" in the label/detail; idle (main session only, waiting for the user) = steady point with short rays and "idle" in the label, not counted as needing attention.
- **Labels**: at most 12 on screen, in priority order failed > quiet > selected > search match > main > working > waiting > cluster > done (a collapsed cluster ranks by its worst member: failed, quiet, match, working, else cluster). Done labels only when zoomed in at least 1.6x or selected. Names cut at 22 characters. Cluster labels sit outside the 12 budget (at most 6). Labels never overlap: the selected star's label is placed first, then in priority order, and a label overlapping one already placed is skipped; 3 or more overlapping stars of one status show one summary label at the group ("6 quiet", "Report 0 and 5 more").
- **Lines**: faint solid line from parent to each started agent (workflow agents: one line from the launcher to the workflow - its cluster or its first phase column - not one per agent); one dotted line per workflow phase pair (handover, from phase order); message lines (dashed, with the short summary) only between the selected star and its neighbours; to a collapsed cluster a single dashed line labelled "×n".
- **Filters** (All / Needs attention / Working) and **search** ("/" focuses it; matches name, model or status) dim non-matching stars to 15% instead of hiding them, so the layout never jumps.
- **Keyboard**: arrows rotate, +/- zoom, F fit, R reset, Space orbit on/off, / search, Enter select first match, Esc clear selection. All buttons are real buttons with labels.
- **Reduced motion** (OS setting or toggle): no orbit, no twinkle, camera cuts instead of flights.
- **Animation**: only while at least one star is working AND the tab is visible AND the map is on screen AND reduced motion is off; 10 fps; drag/orbit at 15 fps; a camera flight (0.6 s) at 30 fps. Otherwise the map redraws only on data or camera change (so quiet blink and the running-phase pulse show only while something is working). Nothing is drawn while the tab is hidden or the map is off screen.
- Empty state: "Pick a session" / "No agents in this session yet".

### 4.5 Agent tree and detail (right)
- Tree, synced with the map: pinned **Needs attention** group first (failed, then quiet), then main session, direct agents (nested agents indented under their parent), workflows `wf N: name` with `✕n !n` and done/total (expand to phases, then agents). Each row: status mark, name, model label, duration. Workflows of 8 agents or fewer start open, larger ones closed (like the map); "Collapse all" closes them in both. Virtualised: fixed rows (34 px, 48 px on touch screens), only the visible rows plus 6 above and below are in the DOM. Clicking a row selects the star, expands its workflow if needed and flies to it; a workflow row opens/closes it and shows the workflow summary (agents, done, working, quiet, failed, phases) in the detail. Keyboard: Up/Down/Home/End move, Right/Left open/close a workflow, Enter selects. Filters and search dim tree rows the same way as stars.
- Detail for the selected agent: name, type, model, status, started, duration, last activity, tokens (input, output, cache read, cache write), parent, workflow + phase, task summary (description / label), last 5 steps (tool names and short text, max 200 chars each), result summary (first 600 chars), messages sent and received (summary line only).
- Detail text is fetched on demand from `/api/agent` and not kept after deselection (the page also empties the detail nodes on deselect and on session switch).
- **Where detail comes from** (WP-04): name, type, model, status, times, tokens, parent, workflow and phase from the session graph (4.6). Task summary = the agent's description (direct / nested) or journal label (workflow), max 80 characters. Steps = the last 5 tool calls in the agent's own log: tool name, the first non-empty text of its input (`description`, `summary`, `command`, `file_path`, `path`, `pattern`, `url`, `query`, `skill`, `prompt`, else any string), whitespace collapsed, max 200 characters, and the time. Result (max 600 characters): workflow agents - the start of the journal `result` value (raw JSON text); direct / nested agents - the `<result>` of the agent's `<task-notification>` in the launcher's log, else the launcher's Agent tool_result (foreground call; background launches are skipped), else, once the agent is done / failed / abandoned, its own last assistant text; the main session has none. Messages = the message edges from / to the agent (peer, count, latest summary line max 120).
- **Bounded read**: at most the last 256 KB of each file is read (own log, launcher's log, journal), per request; lines that start before that window are skipped, so a result older than the window shows as none. Nothing is cached, logged or written to disk. The stream's graph is used when the session is being streamed, else the one `/api/graph` graph.

### 4.6 HTTP endpoints (every request needs `Host` = `127.0.0.1:<port>` or `localhost:<port>`; every `/api/*` request also needs `?t=<token>` or header `X-Token` - `EventSource` cannot send headers, so the stream uses `?t=`)
| Endpoint | Returns |
|---|---|
| `GET /`, `/app.css`, `/app.js`, `/store.js`, `/map.js` | The single page and its four files (static, from the package, no CDN, no external fonts). **No token needed** (they hold no data; the browser loads them by `<script src>` / `<link>`, and the page removes the token from the address bar, so a reload of `/` must work); the Host check still applies. A fixed allow-list: the file name never comes from the request, nothing else under `static/` is served, a missing file gives 404. Types: `text/html`, `text/css`, `text/javascript`, all `; charset=utf-8` |
| `GET /api/stream?session=<id>` | Server-sent events (`text/event-stream`, `no-store`). `session` is optional (without it: sessions only); missing / malformed / repeated / empty / unknown id gives 404 `unknown_session` before the stream starts. At most **4 streams** at once (5th: 503 `too_many_streams`); each counts against the 32-connection cap; the 10 s deadline covers reading the request only. Every event has `id: <n>` (increasing). Events: **`snapshot`** first on every connection (so a reconnect with `Last-Event-ID` always gets a fresh snapshot): `{"sessions": [...], "otherTools": [...], "ramKnown", "graph": <the /api/graph object> or null, "monitor": {"rssKB"}}` (sessions fields as `/api/sessions`). **`delta`**: only what changed since the last event, every key optional: `"sessions": {"changed": [cards], "removed": [ids]}`, `"sessionOrder": [ids]` (when the order changed), `"otherTools": [...]` (whole list, when changed), `"ramKnown"`, `"graph": {"session", "live", "agents": {"changed": [...], "removed": [ids]}, "workflows": {"changed", "removed"}, "edges": {"changed": [...], "removed": [{from, to, kind}]}}` (new agents come in served order, appended), `"monitor": {"rssKB"}` (every 30 s, when changed). Edges are keyed by kind + from + to. Changes are found by comparing a hash of each item's JSON with the one last sent. Sessions are re-scanned every 5 s, the watched graph every 1 s (5.4); no event is sent when nothing changed. **`: hb`** comment line after 25 s with nothing else sent. A client that closes is noticed within 1 s (or at the next failed write; writes time out after 10 s) and its slot released; a client too slow to read 64 queued events is disconnected (it reconnects and gets a snapshot). Switching session = open a new stream |
| `GET /api/sessions` | Session list JSON (fallback for clients without SSE): `{"sessions": [{id, pid, project, entrypoint, state, live, startedAt, idleSince, rssKB, agentCount, backgroundTasks: [{name, pid, ageSeconds}]}], "otherTools": [{name, pid, rssKB, cpu, ageSeconds}], "ramKnown": bool}` - allow-list, `cwd` is not served; `pid`/`rssKB` null when unknown; times are epoch seconds. One scan per request. `ETag` = CRC-32 and length of the body; matching `If-None-Match` (strong, `W/` or `*`) gives 304 with no body. A scan failure gives 500 `scan_failed` with no details |
| `GET /api/graph?session=<id>` | Agent graph JSON for one session (fallback for clients without SSE): `{"session", "live", "agents": [{id, parentId, kind, name, type, model, family, status, phase, workflowId, startedAt, lastActivity, endedAt, tokens: {in, out, cacheRead, cacheWrite}}], "workflows": [{id, name, phases, agentIds, done, total}], "edges": [{from, to, kind, count, summary}]}` - allow-list. The main session is the agent with id `main` (kind `main`), always first; the other agents follow in a stable insertion order (new agents are appended, ordered by start time, then journal order, then id). `started` edges go parent -> child; `message` edges sender -> receiver (`main` or a known agentId) with the latest summary line (max 120 chars) and a count; `handover` edges join phase `i` and `i+1` of a workflow as `"<runId>:<i>"` -> `"<runId>:<i+1>"`. Times are epoch seconds, `null` when unknown. The server keeps one graph (the last session asked for; also used by `/api/agent` for a session no stream watches), refreshes it per request and drops it 30 s after the last request that used it, so a repeat reads only appended bytes; liveness here = the spec 4.3 live rule (process name and pid-reuse check) using `ps -o pid=,ppid=,rss=,%cpu=,etime=,comm= -p <pid>` for that one pid (falls back to `kill(pid, 0)` if `ps` fails), and the session file's `status` (`busy`) feeds the main session's status. `model` is the most specific id known, `family` one of `opus` / `sonnet` / `haiku` / `fable` / `other` / `unknown`. `ETag`/304 as for `/api/sessions`. Missing, repeated, malformed or unknown `session` gives 404 `unknown_session`; a failure 500 `graph_failed` with no details |
| `GET /api/agent?session=<id>&agent=<id>` | Detail for one agent (`agent` = an agentId or `main`), read on demand (4.5), `Cache-Control: no-store`, no `ETag`: `{"session", "agent": <the /api/graph agent object>, "task", "durationSeconds" (ended or now minus started, null if unknown), "steps": [{"tool", "text", "at"}] (oldest first, max 5), "result" (string or null), "messages": {"sent": [{"to", "count", "summary"}], "received": [{"from", "count", "summary"}]}}`. Unknown / malformed / repeated `session` 404 `unknown_session`; unknown / malformed / repeated / missing `agent` 404 `unknown_agent`; a failure 500 `agent_failed` with no details |
| anything else | Checks run in this order: Host, then (GET of the five static paths above only) serve without a token, then token, method, path. Wrong Host 403 always; wrong token 403 (also for non-GET, including non-GET of a static path); methods other than GET 405; unknown path 404. At most 32 concurrent connections; a request must arrive in full within 10 s or the connection is closed |

Errors return `{"error": "<code>", "message": "<plain words>"}`. The page shows a banner "Monitor stopped - restart agentmon" if the stream drops for over 10 s.

## 5. Data

### 5.1 Sources (read-only, Claude Code internals - may change between versions)
| Path | Used for |
|---|---|
| `~/.claude/sessions/<pid>.json` | pid, sessionId, cwd, entrypoint, startedAt. **Never read `*.key` files or `messagingSock`** in this folder. |
| `~/.claude/projects/<project>/<sessionId>.jsonl` | Main transcript: Agent tool_use ids, tool_results (agent returned), SendMessage calls, model, last activity |
| `.../<sessionId>/subagents/agent-<id>.meta.json` | agentType, description, toolUseId, parentAgentId (nested agents), model (an alias such as `opus`, or `inherit`), finished (true or missing), spawnDepth (fields may be missing) |
| `.../<sessionId>/subagents/agent-<id>.jsonl` | Agent activity; assistant lines carry `message.usage` and `message.model`; holds the Agent tool_use ids, results and task notifications of the agents it spawned |
| `.../<sessionId>/subagents/workflows/wf_*/journal.jsonl` | Workflow events: `launched` (one per run), `started` (agentId, label, phase, key), `result` (agentId, result) |
| `.../<sessionId>/subagents/workflows/wf_*/agent-<id>.meta.json` + `.jsonl` | Workflow agents (meta has workflowPhase, no toolUseId, no finished) |
| `.../<sessionId>/workflows/scripts/<name>-<runId>.js` | Workflow name and declared phase order (`meta.phases` titles only) |
| `/bin/ps -axo pid=,ppid=,rss=,%cpu=,etime=,comm=` | RAM, CPU, process tree, background tasks, other AI tools |

### 5.2 Model (in memory only)
- **Session**: id, pid, cwd, project, entrypoint, state (working / idle / ended), startedAt, live, idleSince, rssKB (null = unknown), cpu, backgroundTasks[], agentCount.
- **Agent**: id, parentId, kind (main / direct / workflow / nested), name, type, model, family (opus / sonnet / haiku / fable / other / unknown), status (working / quiet / waiting / done / failed / abandoned; idle for the main session only), phase, workflowId, startedAt, lastActivity, endedAt, tokens{in,out,cacheRead,cacheWrite}.
- **Workflow**: id (runId), name, phases[] (ordered), agentIds[], done/total.
- **Edge**: from, to, kind (started / message / handover), count, summary (message summary line, max 120 chars).

### 5.3 Rules
- **Linking**: an agent's parent is meta `parentAgentId` when it names a known agent (nested agents); else the owner of the log holding the Agent tool_use whose id is meta `toolUseId` (main transcript or another agent's log); else the main session. Kind: `workflow` for agents in a `wf_*` folder, `direct` when the parent is the main session, `nested` otherwise. A workflow run's launcher is the log whose Workflow tool_result has `toolUseResult.runId` = the run id (else the main session); its agents get that launcher as parent. Message = SendMessage tool_use `{to, summary}` in the sender log, `to` = an agentId or `main`; other recipients are not drawn. Handover = phase order only (not exact data flow).
- **Status** (main session: `done` when the session process is gone; `working` when the session file's `status` is `busy` or the main transcript changed in the last 2 min; else `idle` - waiting for the user, never `quiet`, so an idle lead is not flagged as needing attention):
  - failed = a `<task-notification>` with `<status>failed</status>` for the agent, or its Agent tool_result has `is_error: true` (the call itself failed);
  - done = meta `finished` true, or a notification with `completed`, or an Agent tool_result that is not `toolUseResult.status = "async_launched"` (a foreground call that ran to the end); workflow agents: a journal `result` event;
  - abandoned = a notification with `killed` or `stopped` (stopped by the user, so not shown as failed), or not done while the session is not live;
  - waiting = known (meta, or journal `started`) but no log lines yet;
  - quiet = not done, session live, no activity (log mtime) for over 10 min;
  - working = otherwise (activity within 10 min; the 2-10 min band stays working).
  - A background agent's Agent tool_result arrives at once with `async_launched`; it is not "returned". `endedAt` = last activity of a done / failed / stopped agent.
- **Model**: the most specific id known - the latest `message.model` in the agent's own log (a full id such as `claude-opus-4-8`, what actually ran; `<synthetic>` ignored); else meta `model` (a short alias such as `opus`; `inherit` counts as missing); else "unknown". **Family** = `opus`, `sonnet`, `haiku` or `fable` when that word is in the model id or alias (case-insensitive), `unknown` for "unknown", `other` for any other name (a future family). The map colours by family (4.1).
- **Tokens**: summed from `message.usage` of assistant lines (input, output, cache read, cache write). One API message is written as several lines with the same `message.id` and usage; it is counted once.
- **Agent key**: agentId, never label (labels repeat).
- **Never stored**: message text, prompts, results and steps are not kept in memory beyond one `/api/agent` response, never written to disk, never logged.
- **Retention**: nothing persisted. Restart = clean state.

### 5.4 Reading rules (lightness)
- Per-file state: inode, size, byte offset. Read only appended bytes; reset if the inode changes or the file shrinks.
- Lines over 256 KB are skipped for graph building (journal `result` lines can be megabytes); only their first 4 KB and last 64 KB are kept while streaming: event type, agentId, notification id/status and Agent tool_use ids are sniffed from the head, usage from the tail. A line is never held whole.
- Usage/model are extracted by byte-slice sniffing (`"usage":{"input_tokens":` and `"message":{"model":"...","id":"..."`, which only match real keys) before any `json.loads`; `json.loads` runs only on lines up to 256 KB that hold an Agent / Workflow / SendMessage tool_use, a tool_result for one of the log's own Agent / Workflow calls, or a journal `started` event. Journal `result` lines are never parsed.
- A partial last line is read again once finished; a file whose size has not changed is not opened.
- Discovery (sessions, `ps`, new agent/workflow files) every 5 s; the watched session's unfinished agents every 1 s by `stat` only. **Nothing runs while no client is connected.**
- Live stream (WP-04): "connected" means at least one `/api/stream` open. With none open, no `stat`, no file read and no `ps` happen. 30 s after the last stream closes every graph, hash and figure is dropped and the scheduler thread ends; a session that no open stream watches is dropped 30 s after its last stream closed (not refreshed meanwhile). One scheduler thread serves all streams; graphs are rebuilt into JSON only when a read changed something or at each 5 s discovery (time-based statuses such as quiet). `/api/sessions` and `/api/graph` stay one-shot per request.
- Project folder names start with "-": use `os.scandir`, never pass them as command-line arguments.

## 6. Integrations

- **None.** No network calls, no telemetry, no provider APIs, no Claude account login (none exists for this; using claude.ai session tokens would breach Anthropic's terms - ADR-002). Static assets ship inside the package.

## 7. Non-functional

- **Runtime**: Python 3.9+ standard library only (no third-party packages), so it runs on the Python macOS already has (ADR-006). macOS first; Linux should work but is not tested in v1.
- **Resource budget** (backend RSS, measured by `scripts/measure.sh`, published in the README):
  - idle, no client connected yet (measured before the first request; single samples up to 12.8 MB are RSS noise, phys_footprint stays about 8.6 MB - AUD-02, AUD-03): <= 12 MB median, ~0% CPU
  - idle again after a client has connected and left: <= 16 MB (scan modules stay loaded; measured about 14 MB in AUD-02)
  - one client, watched session with 300 agents: <= 25 MB steady, < 2% CPU average
  - first open of a 300-agent session: <= 45 MB peak, back under 25 MB within 30 s
  - Limits apply on the macOS system Python (`/usr/bin/python3`, 3.9). Newer Pythons use more memory for the interpreter alone (3.14 measured 10-14 MB idle); their figures are measured and published in the README but do not fail the budget (ADR-010).
  - The browser tab is not counted (a tab alone is 50-90 MB); the page aims for < 1% CPU when nothing is working.
- **Scale**: 30 sessions, 500 agents in one session, 4 GB of transcripts on disk without slowing down (only the watched session is read in depth).
- **Security**: bind `127.0.0.1` only; check `Host`; random 128-bit token per run, compared in constant time; `Content-Security-Policy: default-src 'self'`; no CORS headers; field allow-list on everything served; never read `*.key` / `messagingSock`.
- **Accessibility**: keyboard reachable, real buttons with labels, WCAG AA contrast, model always shown as text too, reduced-motion respected.
- **Copy**: British English, plain words, "-" not em dashes.
- **Licence**: MIT. **Commits**: made by the owner only, no AI co-author lines (ADR-007).

## 8. Acceptance checklist

- [ ] `agentmon` starts on stock macOS Python 3.9 with no `pip install` of any dependency.
- [ ] Server listens on 127.0.0.1 only; requests without the token or with another Host get 403.
- [ ] No file under `~/.claude/sessions/` other than `<pid>.json` is ever opened (test asserts on open calls).
- [ ] With no client connected for 30 s, no files are stat'ed and `ps` is not run (test with a spy).
- [ ] Idle RSS <= 12 MB and 300-agent watch <= 25 MB steady, measured by `scripts/measure.sh` on a synthetic fixture.
- [ ] Live sessions match `~/.claude/sessions` pids that exist; ended ones within 24 h shown dimmed.
- [ ] RAM per session = process + descendants; background `sleep`/`ping` loops listed.
- [ ] Direct agents, workflow agents and nested agents all appear, keyed by agentId, linked to the right parent.
- [ ] Status rules in 5.3 hold for each case: working, quiet, waiting, done, failed, abandoned.
- [ ] A 300 MB journal with multi-MB result lines is read incrementally without loading whole lines.
- [ ] Truncated / rotated files reset their offset without crashing.
- [ ] Missing `model` / `finished` fields fall back as in 5.3.
- [ ] Workflows over 8 agents start collapsed; expanding never moves other stars; at most 12 labels visible.
- [ ] Filters and search dim, never hide.
- [ ] Presentation mode hides all task/result/message/step text.
- [ ] Map animates only while something is working and the tab is visible; reduced motion turns off orbit and twinkle.
- [ ] Detail text is never written to disk or logs.
- [ ] Page loads no external resources (CSP holds, works offline).

## Appendix A - open gaps

- **Desktop app Code tab**: probably writes to `~/.claude` too (unverified). Cowork runs in a VM and is out of scope. Owner to confirm on first run.
- **Failed status**: resolved for direct and nested agents (WP-03, real shapes): `<task-notification>` `<status>failed</status>`, or `is_error` on the Agent tool_result. Still open for **workflow agents**: real journals (2 runs, 15 agents) hold only `launched`/`started`/`result`, and no failed workflow agent has been seen; until one is, a workflow agent is never shown as failed.
- **Waiting status**: real journals write one `launched` per run, not per agent, so "launched but not started" cannot be told per agent; waiting is inferred as "known but no log lines yet" (WP-03).
- **Claude Code version drift**: formats are internal; fixtures note the Claude Code version they mirror. A format change is handled by a tolerant parser plus a visible "unrecognised format" note on the session card.
- **Python 3.9 is end-of-life**: supported because it ships with macOS; tests run on 3.9 and the latest 3.x.
- **Repo**: GitHub account and repo slug to be created by the owner (`ai-agent-monitoring` proposed).
