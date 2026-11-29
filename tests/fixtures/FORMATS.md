# Fixture formats

`make_fixtures.py` writes a synthetic `~/.claude`-shaped tree. All content is invented; only key names, nesting and file naming mirror the real files.

- **Mirrored from:** Claude Code **2.1.312** (`claude --version`, 27 Nov 2026).
- **How:** throwaway scripts printed key names, value types, line `type` values and character classes of file names only - never values or text. `sessions/*.key` and `messagingSock` were never opened.
- **Verified 27 Nov 2026 (WP-02)**, 14 real `sessions/*.json` files, distinct values only: `entrypoint` = `claude-vscode` (14; the same single value in transcript lines); `kind` = `interactive`; `status` = `busy` / `idle`; `nameSource` = `derived` / `user` / `auto`; `pidDomain` = `darwin`; `peerProtocol` = 1. All 19 keys present in every file with the types listed below; `pid` always equals the file name; `startedAt` is within 60 s of the process start time from `ps`; `updatedAt` is close to the file mtime. The live process `comm` is an absolute path with basename `claude` (parent: VS Code's `Code Helper (Plugin)`); tool calls run as a direct child shell (`zsh`) of it.
- **Folder rule:** `projects/<folder>` = cwd with every non-alphanumeric character as `-` matched the folder and the transcript for 14 of 14 sessions (so did the plain `/` -> `-` rule; the real cwds hold only letters, digits, `/` and `-`, so the two rules cannot be told apart on this machine - the code uses the non-alphanumeric rule and falls back to searching `projects/*/<sessionId>.jsonl`).
- **Verified 27 Nov 2026 (WP-03)**, all real `projects/` folders (58 main transcripts, 1068 direct/nested agents, 2 workflow runs with 15 agents), key names, nesting, value types, counts and distinct enum values only - see "Agent graph shapes" below.
- **Not verified (invented values):** `cli` and `claude-desktop` entrypoint values (fixtures use `cli` for two sessions to test the mapping); how a failed workflow agent shows (no real one seen; journals hold only `launched`/`started`/`result`).

## Agent graph shapes (verified WP-03)

- **Where workflow agents live:** `<sid>/subagents/workflows/<runId>/agent-<id>.jsonl` + `.meta.json`, beside `journal.jsonl` (15 of 15). They link to the run by folder and to the journal by `agentId`. Their metas have `workflowPhase` and no `toolUseId` / `finished`; `spawnDepth` 1.
- **How a run links to its launcher:** the launcher's log has a `Workflow` tool_use (input keys: `script`) and a tool_result (`is_error: false`) whose line has `toolUseResult` = `{runId, scriptPath, status: "async_launched", summary, taskId, taskType, transcriptDir, workflowName}`. The run id appears nowhere else useful.
- **Session-level `workflows/<runId>.json`** (2 files, written when the run ends): `runId, timestamp, taskId, script, scriptPath, result{...}, agentCount, logs[], durationMs, summary, workflowName, status ("completed"), startTime, phases[{title, detail}], defaultModel, workflowProgress[{type: workflow_agent | workflow_phase, index, title}], totalTokens, totalToolCalls`. Holds result text and the whole script, so the monitor does not open it.
- **Journal:** keys in this order: `{"type":"launched"}` (one per run, not per agent), `{"type","key","agentId","label","phase"}`, `{"type","key","agentId","result"{...},"remoteControlDeviceReport","toolsUsed"}` - `agentId` always comes before `result`. Real journals: 13 and 19 lines, longest 48 KB.
- **Script `meta`:** `meta = { name: '...', description: '...', phases: [ { title: '...', detail: '...' (, model: '...') }, ... ] }` at offset 13 (right after `const `); strings single-quoted; template literals with `${...}` follow the meta object. Scripts are 10-12 KB.
- **Nested agents (spawned by a subagent):** 10 metas with `spawnDepth` 2, all in the same flat `subagents/` folder; all 10 have `parentAgentId` (`a` + 16 hex, a sibling agent file exists); their `toolUseId` is in the parent agent's log (10/10), never in the main transcript (0/10). 2 of them also have `isFork: true`.
- **Direct agent metas:** keys vary (8+ key sets); extra keys seen: `worktreePath`, `spawnedWithWorktree`, `worktreeBranch`, `worktreeCleanlyRemoved`, `inheritedWorktreePath`, `launchedWithDefaults`, `cwd`, `parentAgentId`, `isFork`, `pickedEffortModel`. `finished` is `true` (956) or missing (112), never `false`. `model` is an alias: `opus` / `sonnet` / `fable` / `haiku` / `inherit`, missing on 224 of 1083.
- **Agent tool_use input keys:** `description`, `prompt`, and optional `model` (`opus`/`sonnet`/`fable`/`haiku`), `run_in_background` (bool `true` or string `"true"`), `subagent_type`, `isolation` (`worktree`). Tool name is `Agent` (older: `Task`).
- **Agent tool_result:** item keys `{content, tool_use_id, type}`, plus `is_error: true` only on failed calls (27 of 1217; then `toolUseResult` is a string). Line has `toolUseResult`: background call `{agentId, isAsync: true, status: "async_launched", description, prompt, resolvedModel, outputFile, canReadOutputFile, canContinueAgent}` (1055); foreground call that ran to the end `{status: "completed", agentId, agentType, content, prompt, resolvedModel, totalDurationMs, totalTokens, totalToolUseCount, toolStats, toolsUsed, usage{...}, ...}` (3). `api-request-blob` lines (`{hash, message, sessionId, type}`) repeat tool_results without `toolUseResult` - not real results.
- **Agent end (background agents):** a `<task-notification>` in the launcher's log, as a `queue-operation` line (`{"type":"queue-operation","operation":"enqueue","timestamp","sessionId","content"}`, content = the notification text), a `user` line with `origin: {kind: "task-notification", producer, (runId)}`, and an `attachment` line (`queued_command`). Tags in order: `<task-id>` (the agentId, or a 9-char id for shell tasks) `<tool-use-id>` `<output-file>` `<status>` `<summary>` (`<note>` `<result>` `<usage>` `<worktree>`). Distinct `<status>`: `completed` 17514, `failed` 778, `killed` 104, `stopped` 19. `<status>` is within the first 4 KB of the line in 17770 of 17792 cases. `<` is not escaped in the JSON.
- **SendMessage tool_use input keys:** `{to, summary, message}` or `{to, summary, message, type: "message", recipient, recipient_kind, content}`; `recipient_kind` = `agent` / `name` / `session` (main) or `main` (from agents). `to` is an agentId (2035 of 2071 in main transcripts) or a name; from agents `to` is `main` (63 of 63). `summary` is short (under 80 chars). Its tool_result `toolUseResult` = `{success, message, pin, (resumedAgentId), (revivedAgentId)}` - `resumedAgentId` means a finished agent was woken again.
- **Assistant lines:** `"message":{"model":"...","id":"msg_...",` near the start (all but `<synthetic>` lines), `usage` once per line and within the last 8 KB of the line in 97 % of cases (up to 64 KB, 26 lines more), `"type":"assistant"` and `timestamp` within the last 512 bytes. One API message is written as 1.2-2.7 lines on average with the same `message.id` and usage (1080 of 1083 logs). Model values: `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-opus-4-8`, `claude-fable-5-1`, `claude-haiku-5-5`, `claude-fable-5`, `claude-sonnet-5`, `claude-opus-5`, and `<synthetic>`.
- **Usage keys:** `input_tokens, cache_creation_input_tokens, cache_read_input_tokens, output_tokens, output_tokens_details, server_tool_use, service_tier, cache_creation, inference_geo, iterations, speed, fallback_credit` - always starting with `input_tokens`.
- **Line sizes:** main transcripts 120 lines over 1 MB and 11 over 4 MB; agent logs 108 over 1 MB.

## File names

| Path | Shape |
|---|---|
| `sessions/<pid>.json` | pid digits |
| `sessions/<pid>.key`, `sessions/messagingSock` | real ones are secrets / a socket; fixtures hold canary text, never to be read |
| `projects/<project>/<sessionId>.jsonl` | project = cwd with `/` as `-` (starts with `-`); sessionId = UUID |
| `<sessionId>/subagents/agent-<id>.jsonl` + `.meta.json` | id = `a` + 16 hex |
| `<sessionId>/subagents/workflows/<runId>/journal.jsonl` | runId = `wf_` + 8 hex + `-` + 3 hex |
| `<sessionId>/subagents/workflows/<runId>/agent-<id>.jsonl` + `.meta.json` | workflow agents live beside their journal |
| `<sessionId>/workflows/scripts/<name>-<runId>.js` | name is dash-separated words |

## sessions/<pid>.json (object)

`pid` int, `sessionId` str, `cwd` str, `startedAt` int (ms), `procStart` str, `version` str, `peerProtocol` int, `peerFeatures` [str], `kind` str, `entrypoint` str, `pidDomain` str, `asksForConvertedSkills` bool, `messagingSocketPath` str, `name` str, `nameSource` str, `nameSince` int, `updatedAt` int, `status` str, `statusUpdatedAt` int.

## Main transcript lines (JSONL, `type` field)

Real line types seen: `user`, `assistant`, `attachment`, `queue-operation`, `file-history-snapshot`, `file-history-delta`, `atis-latch`, `api-request-shape`, `api-request-blob`, `api-request`, `last-prompt`, `ai-title`, `tools-used`, `cost-state`, `session-owner`, `mode`, `system`. Some real lines are over 2 MB. Fixtures use `user`, `assistant`, `queue-operation`, `mode`, `ai-title`, `last-prompt`, `file-history-snapshot`, `tools-used`, `custom-title`.

Title lines (verified 27-28 Nov 2026, key names only, WP-11): `{"type":"custom-title","customTitle":...}` (user rename), `{"type":"ai-title","aiTitle":...}` (appended repeatedly; latest wins), `{"type":"agent-name","agentName":...}` (not used). Session-file `nameSource` (owner test 28 Nov 2026): `derived` = `name` is a placeholder `<cwd basename>-<2-8 hex>` (9 of 10 live sessions), not a title; `auto` = a generated title; `user` = a user rename. The monitor uses `name` only for `user` / `auto`. Fixtures: derived placeholders `<slug>-<hex>` everywhere except the large session (`auto`, `demo demo-large`); the small session ends with ai-title, custom-title, ai-title (custom wins), the large one with an ai-title (its session file `name` wins); titles are synthetic.

- `assistant`: `parentUuid`, `isSidechain`, `message{model, id, type, role, content[], container, stop_reason, stop_sequence, stop_details, usage{input_tokens, cache_creation_input_tokens, cache_read_input_tokens, output_tokens, output_tokens_details{thinking_tokens}, server_tool_use{...}, service_tier, cache_creation{ephemeral_1h_input_tokens, ephemeral_5m_input_tokens}, inference_geo, iterations[], speed, fallback_credit}, ...}`, `requestId`, `requestedModel`, `type`, `uuid`, `timestamp` (ISO, ms, Z), `userType`, `entrypoint`, `cwd`, `sessionId`, `version`, `gitBranch`.
- `tool_use` content item: `type`, `id` (`toolu_01...`), `name`, `input`, `caller`. `Agent` input keys: `description`, `model`, `prompt`. `SendMessage` input keys seen: `to`, `summary`, `message` (also `type`, `recipient`, `recipient_kind`, `content` - not in fixtures).
- `user` with tool result: `message.content[]` item `{tool_use_id, type: "tool_result", content (str or list of text items)}` plus `is_error: true` only on errors; top-level `toolUseResult` (see "Agent graph shapes").

## Agent files

- `agent-<id>.meta.json` (direct/nested): `toolUseId`, `description`, `agentType`, `pickedEffortModel`, `model`, `requestShape`, `requestNonInteractive`, `finished`, `isBuiltIn`, `spawnDepth`, and `parentAgentId` on nested agents. Fixtures drop `model` or `finished` on some agents to test fallbacks (fixture metas use full model ids for most agents and the alias `haiku` for the nested one).
- Workflow agent meta: same minus `toolUseId` and `finished`, plus `workflowPhase`; `model` is missing on some real files (fixtures: every third).
- `agent-<id>.jsonl`: same line types as the main transcript; every line has `agentId`; `assistant` lines carry `message.usage` and `message.model`; first `user` line has `message.content` as a string.

## Workflow journal (JSONL)

- `{"type":"launched"}` - no other keys; one per run.
- `{"type":"started","key","agentId","label","phase"}`.
- `{"type":"result","key","agentId","result":{...object...},"remoteControlDeviceReport":bool,"toolsUsed":[str]}`. Result can be very large; the fixture has two ~3 MB result lines in the first workflow of the large session.

## Workflow script

JavaScript with `const meta = { name: '...', description: '...', phases: [ { title: '...', detail: '...' }, ... ] };` near the top.

## What the generator writes

| Session | pid | Agents | Notes |
|---|---|---|---|
| small (`demo-small`) | 41001 | 3 direct | entrypoint `claude-vscode`, status `busy`; done (foreground call, `toolUseResult.status` `completed`) / working with no meta `model` (sends a SendMessage to `main`) / quiet with no `finished`; one SendMessage from main |
| large (`demo-large`) | 41002 | 300 | entrypoint `cli` (unverified value), status `busy`; 20 direct background agents (8 done and 3 failed by task notification, 1 failed launch with `is_error`, 4 working, 4 quiet), 1 nested (spawnDepth 2, `parentAgentId`), 3 workflows launched by `Workflow` tool calls with 200, 69 and 10 agents; 3 waiting (journal `started`, meta, no log yet); 2 multi-MB result lines |
| dead (`demo-ended`) | 41003 | 1 | transcript 3 h old, last line truncated mid-JSON |
| extra (`demo-extra-NN`, optional) | 42000+ | 3 each | `build(extra_sessions=N, extra_transcript_bytes=B)` / `--sessions N`: light sessions, entrypoint `claude-vscode`, status `idle`; transcript can be a sparse file of B bytes (scale tests; never read) |

Deterministic: same `now` (default 2026-11-01T00:00:00Z) gives the same bytes and mtimes; tests may pass `now=time.time()` to get "recent" activity. Liveness of the pids is for each test to decide, not the real process table.
