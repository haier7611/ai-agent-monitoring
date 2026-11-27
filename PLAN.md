# agent-watch - plan (updated 26 Nov 2026)

Status: planned, not started. Build with the lead-dev-workflow skill (spec first, one author agent + separate auditor, merge after audit and green CI).

## Problem
The VS Code agent map only shows agents started directly with the Agent tool. Workflow agents (multi-agent reviews, debates, judges) are invisible there, and `/workflows` is not available in the VS Code extension. Hai needs one place to see all sessions and, for a chosen session, a live map of its agents.

## Decisions (26 Nov 2026)
- **Local only for v1.** Runs on this Mac, opened in a browser at localhost. Other devices are backlog (see below).
- **No "Claude account login".** There is no documented API to list sessions across an account, and using claude.ai login or session tokens in your own app breaches Anthropic's terms. Sessions are discovered from the local machine only.
- **Lightweight, like a proper monitoring agent.** Use as little RAM and CPU as needed. The watcher must never be the thing slowing the Mac down (see the 26 Nov slowdown).
- **Open source with a licence.** Public GitHub repo. Licence: see open questions.
- **Hai commits the code.** Agents write to the working tree and open nothing; Hai reviews and commits under his own name. No AI co-author lines in commits.

## Version 1 scope
- Session list: open sessions on this Mac (from `~/.claude/sessions/<pid>.json`, alive = process exists), plus recently ended ones. Show project, entrypoint (CLI / VS Code), started, idle time.
- Select a session: live agent map - main session -> direct Agent-tool agents -> workflows (phases) -> workflow agents -> nested agents.
- Per agent: status (working / done / failed / abandoned), model, duration, tokens, last activity, quiet warning (no activity > 10 min).
- Click an agent: task summary, last few steps, final result summary (read on demand, never cached to disk).
- Read-only. Cannot control or stop agents.

## Look and feel (dark, 3 columns, 3D star map) - revised 26 Nov
Mockup: https://claude.ai/artifact/5tBYoH5GtYtMWRJ8a1Luo6 (synthetic data).
- Dark theme (ground #070B16, panels #0B1122), neutral grey UI chrome. Colour is used for the model only: Opus violet, Fable pink, Sonnet teal, Haiku lime, GPT blue, Gemini orange (always with a text label).
- 3 columns: sessions (left, with RAM/idle/background tasks) | session header + 3D agent map (centre) | detail (right). Stacks on narrow screens.
- Agent map = "starlight" constellation: each agent a light point like a real star - bright white core, soft halo tinted by the model colour, thin horizontal + vertical light rays (longer when working). Main session the largest; faint lines between stars. Selected star gets a thin white ring. Solid = started, dashed + quoted summary = message, dotted = phase handover.
- Status without extra colour: working stars twinkle, quiet stars blink slowly, waiting = hollow dashed star, done = steady glow, failed ✕ in the label.
- Slow auto-rotation, drag to rotate, buttons for pause / rotate left-right / reset (keyboard accessible). Depth shown by size and brightness. Faint background star field with parallax.
- Build: hand-rolled 3D projection on a 2D <canvas> (a few dozen lines, no three.js / WebGL), so the 3D view adds almost no RAM. Rotation pauses when the browser tab is hidden or the map is off screen; a 2D fallback / "reduce motion" setting respects prefers-reduced-motion.

## Design review (26 Nov 2026: UX, performance, user-advocate agents)
Mockup v2 (124 agents): https://claude.ai/artifact/5tBYoH5GtYtMWRJ8a1Luo6#artboard-Dashboard-v2
Real data check: three sessions on this Mac already have 197, 226 and 321 direct agents (largest agent log 37 MB; subagent logs 2.8 GB). Design for 300-500 agents per session.

Decided (team consensus, lead call where they disagreed):
- Map stays 3D starlight (owner's choice) but opens almost flat (pitch about -15 deg), NO auto-rotation; "Orbit" is opt-in. Twinkle/rays carry status, rotation would drown them.
- Workflows laid out as phase columns left to right (agents in a phase spread in y/z), so it reads as a pipeline even flat. Deterministic append-only layout: new agents never move others; no force layout.
- Workflows with more than 8 agents start collapsed as a cluster star: neutral white halo (no model), segmented ring = one segment per phase (done solid, running pulsing, future faint), label "wf N: name done/total" + worst status (✕n beats !n). Click expands; others dim to 30%; max 2 open (failed/quiet ones stay open).
- Label budget: max 12 on screen. Priority failed > quiet > selected > search match > main > working > waiting > cluster > done. Done labels only when zoomed in (>= 1.6x) or selected. Names cut at 22 chars.
- Edges: faint "started" lines; ONE dotted handover line per phase pair (not per agent); message edges + quoted summary only for the selected star's neighbours; to a collapsed cluster they become one dashed edge "×n".
- Status without extra colour: working = long rays + twinkle (max 20 twinkling), quiet = "!" + slow blink, failed = ✕ core and no rays, waiting = hollow dashed, done = small dim point, no rays.
- Right column = synced, virtualised agent tree (top) + detail (bottom). "Needs attention" group pinned at the top; tree click selects and flies to the star; expanding a workflow in the tree expands it on the map.
- Header: "N need attention" chip (flies to the first), 5 h usage % (from the status-line feed), Presentation mode (hides task/result/message text for screen sharing with clients).
- Filters dim (15%) instead of hiding, so the layout never jumps: All / Needs attention / Working; search "/" by name, model or status.
- Navigation: drag rotate, Shift+drag pan, wheel/pinch zoom, Fit, Collapse, double-click/search to fly; full keyboard set (arrows, Enter, Esc, /, F, R, Space = orbit, +/-). Reduced motion: no orbit/twinkle, camera cuts instead of flights.

Engineering (performance review):
- Canvas2D, two layers: static layer (edges batched per style, done stars, background) redrawn only on camera/data change; animation layer redraws working stars only. Pre-rendered star sprite per model colour. Linear-scan hit testing. Cap devicePixelRatio at 1.5.
- Animation loop only while something is working AND tab visible AND map on screen AND reduced motion off: 8-10 fps (~0.5-1% CPU). Orbit/drag at 15 fps, orbit stops after 60 s idle.
- Backend: Python stdlib (3.9-compatible, not pinned to Apple's EOL 3.9). Byte-level sniffing of `"usage"`/`"model"` slices, skip lines > 256 KB, never keep message text. Per-file inode/size/offset incremental reading. No work at all with no browser connected.
- Transport: SSE (snapshot + deltas, Last-Event-ID, 25 s heartbeat); polling with ETag as fallback.
- Change detection: stat polling, 5 s discovery (sessions, ps, new agents/workflows), 1 s for the watched session's unfinished agents. kqueue later. `ps` only while a client is connected (libproc via ctypes as an option).
- meta.json is incomplete (finished missing in 12%, model in 21%): fall back to the transcript model field + activity rules. Project folder names start with "-": use os.scandir, never pass as CLI args. Journals contain full result bodies (some lines MB): never json.loads whole lines blindly.
- Budget = backend RSS only (a browser tab is 50-90 MB on its own): idle 8-10 MB, 300-agent session 14-20 MB steady, first open 25-40 MB for a few seconds.

Owner decisions (27 Nov 2026):
1. Build our own. claude-session-dashboard and similar tools cover session history; agent-watch only monitors live agents. No contribution route.
2. No notifications of any kind (no macOS alerts, no sounds).
3. Lightness is the main goal and beats features. Cut from v1: other-provider adapters (keep only the cheap process-name list), other devices, background star field, anything that adds polling or memory.
4. Licence: MIT. Name: shortlist in "Open questions", owner to pick.

## Sessions, idle and RAM
- One row per AI session/process: tool, how it runs (VS Code / CLI / desktop), state, idle time, RAM, CPU, background tasks, agent count.
- RAM = session process + its child processes (MCP servers, shells, dev servers), from one `ps` snapshot every 5-10 s.
- Idle = time since the transcript last changed (not process uptime).
- Highlight sessions idle over 1 h that still hold memory; header shows "Idle over 1 h: N holding X MB". Filter "Idle over 1 h", sort by RAM or recent.
- Background tasks column: long-running children such as ping/sleep loops or dev servers.
- Read-only: shows pid so Hai can close sessions himself; no kill button in v1.
- Measured 26 Nov: 14 open Claude sessions, several idle 6-16 days, ~800 MB total.

## Other AI providers
- Two levels:
  1. Process view, any tool: detect by process name (configurable list: claude, codex, copilot, gemini, aider, cursor-agent, ...) -> RAM, CPU, idle, pid. No adapter needed.
  2. Agent map, per provider adapter: reads that tool's local logs into the same nodes/edges model. Claude Code first. Then candidates (paths to verify): Codex CLI (~/.codex/sessions), GitHub Copilot CLI (~/.copilot, installed on this Mac), Gemini CLI (~/.gemini).
- Adapter interface: discover sessions -> pid, cwd, model, nodes (agents), edges (started / message / handover), detail on demand. Adapters are read-only and must not call any provider API.
- Coverage on this Mac: VS Code + CLI Claude sessions confirmed in ~/.claude; Claude desktop Code tab likely (unverified); Cowork runs in a VM (probably not visible); desktop chat is server-side (out of scope).

## Resource budget (targets to confirm in the spec)
- Idle (no browser open): < 30 MB RSS, ~0% CPU, wakes only to check file mtimes.
- One session open in the browser: < 50 MB RSS.
- Keep only an index of active sessions in memory, never whole transcripts. Read logs incrementally from a saved byte offset. Stop work for a session when no browser is watching it.
- No database in v1. No framework runtime heavier than the job needs.
- Publish a measured figure in the README (RSS idle / watching), checked in CI or a release checklist.

## Security (public repo, private data)
- Bind 127.0.0.1 only. Check the Host header and require a random per-run token in the URL (stops DNS-rebinding and other web pages reading the API).
- Read an allow-list of fields only. Never read or serve `~/.claude/sessions/*.key` or `messagingSock`.
- Transcripts contain client data. Nothing leaves the Mac, no telemetry, no external calls.
- Test fixtures are synthetic: no client data, no real names, employers or emails.

## Data sources (verify in the spec)
- `~/.claude/sessions/<pid>.json` - live sessions (pid, sessionId, cwd, entrypoint, startedAt).
- `~/.claude/projects/<project>/<session>.jsonl` - main transcript (Agent tool calls and results).
- `~/.claude/projects/<project>/<session>/subagents/agent-<id>.meta.json` - direct agents: description, model, `finished`, `toolUseId`, `requestShape`. `agent-<id>.jsonl` - activity; assistant lines carry `message.usage` and `model`.
- `.../subagents/workflows/wf_*/journal.jsonl` - `launched`, `started` (agentId, label, phase), `result` (agentId, result). No end or failure event: derive abandoned from no activity + session process gone.
- `~/.claude/projects/<project>/<session>/workflows/scripts/<name>-<runId>.js` - workflow name and meta phases.
- These are Claude Code internals and can change between versions: tolerant parser, version noted in fixtures.
- Documented alternatives to keep in view: OpenTelemetry export (`CLAUDE_CODE_ENABLE_TELEMETRY=1`: session.id, agent_id, parent_agent_id, workflow.run_id, tokens) and HTTP hooks (SessionStart/End, SubagentStart/Stop). Unverified whether SubagentStart fires for workflow agents.

## Prototype already working
`~/.local/bin/agentwatch` (Python, terminal, refresh 10 s, `--once`, `--hours N`). Workflows only. Known issues to fix in v1: direct agents missing, stopped workflows stay RUNNING for ever, agents keyed by label not agentId, no tokens/model.

## Backlog
- **Other devices** (other Macs, Linux VMs, ...). Preferred design (option C hybrid): each device pushes OpenTelemetry + hook events over the VPN to a central collector on a home server; prompts/steps/results stay on the device and are fetched on click. Cloud sessions (claude.ai/code) have no status API - out of scope unless that changes.
- Concurrent Opus/Fable agent gauge, warn at 4 (5 h limit). Status line feed gives 5 h / 7 day usage %.
- Open sessions + orphan background loops panel (ping/sleep children of Claude processes).
- Token totals per project per day; history (needs own store - Claude Code deletes old transcripts).
- Notifications when an agent finishes or goes quiet (macOS first; phone only with generic text).

## Open questions
1. Name. Shortlist checked 27 Nov 2026 (PyPI free, no notable GitHub project): faintlight (recommended), pinlight, starwake, agentsky (collides with an existing "agentsky-claude-plugin"). Avoid "claude" in the name (Anthropic trademark); say "for Claude Code" in the description instead.
2. Language: Python stdlib (measured 6-9 MB, no install for most Mac users) vs Go (single binary, similar or lower RAM, needs a build step). Team recommends Python stdlib.
3. GitHub account for the public repo.
4. 5 h usage gauge: keep only if it adds no extra polling (read the status-line feed when it is already being written).

## Location
`~/Documents/Project/agent-watch/` - public GitHub repo, created by Hai when work starts.
