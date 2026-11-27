# Fixture formats

`make_fixtures.py` writes a synthetic `~/.claude`-shaped tree. All content is invented; only key names, nesting and file naming mirror the real files.

- **Mirrored from:** Claude Code **2.1.312** (`claude --version`, 27 Nov 2026).
- **How:** throwaway scripts printed key names, value types, line `type` values and character classes of file names only - never values or text. `sessions/*.key` and `messagingSock` were never opened.
- **Verified 27 Nov 2026 (WP-02)**, 14 real `sessions/*.json` files, distinct values only: `entrypoint` = `claude-vscode` (14; the same single value in transcript lines); `kind` = `interactive`; `status` = `busy` / `idle`; `nameSource` = `derived` / `user` / `auto`; `pidDomain` = `darwin`; `peerProtocol` = 1. All 19 keys present in every file with the types listed below; `pid` always equals the file name; `startedAt` is within 60 s of the process start time from `ps`; `updatedAt` is close to the file mtime. The live process `comm` is an absolute path with basename `claude` (parent: VS Code's `Code Helper (Plugin)`); tool calls run as a direct child shell (`zsh`) of it.
- **Folder rule:** `projects/<folder>` = cwd with every non-alphanumeric character as `-` matched the folder and the transcript for 14 of 14 sessions (so did the plain `/` -> `-` rule; the real cwds hold only letters, digits, `/` and `-`, so the two rules cannot be told apart on this machine - the code uses the non-alphanumeric rule and falls back to searching `projects/*/<sessionId>.jsonl`).
- **Not verified (invented values):** `cli` and `claude-desktop` entrypoint values (fixtures use `cli` for two sessions to test the mapping); how a failed workflow agent shows in a journal; how the main transcript refers to a workflow run.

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

Real line types seen: `user`, `assistant`, `attachment`, `queue-operation`, `file-history-snapshot`, `file-history-delta`, `atis-latch`, `api-request-shape`, `api-request-blob`, `api-request`, `last-prompt`, `ai-title`, `tools-used`, `cost-state`, `session-owner`, `mode`, `system`. Some real lines are over 2 MB. Fixtures use `user`, `assistant`, `queue-operation`, `mode`, `ai-title`, `last-prompt`, `file-history-snapshot`, `tools-used`.

- `assistant`: `parentUuid`, `isSidechain`, `message{model, id, type, role, content[], container, stop_reason, stop_sequence, stop_details, usage{input_tokens, cache_creation_input_tokens, cache_read_input_tokens, output_tokens, output_tokens_details{thinking_tokens}, server_tool_use{...}, service_tier, cache_creation{ephemeral_1h_input_tokens, ephemeral_5m_input_tokens}, inference_geo, iterations[], speed, fallback_credit}, ...}`, `requestId`, `requestedModel`, `type`, `uuid`, `timestamp` (ISO, ms, Z), `userType`, `entrypoint`, `cwd`, `sessionId`, `version`, `gitBranch`.
- `tool_use` content item: `type`, `id` (`toolu_01...`), `name`, `input`, `caller`. `Agent` input keys: `description`, `model`, `prompt`. `SendMessage` input keys seen: `to`, `summary`, `message` (also `type`, `recipient`, `recipient_kind`, `content` - not in fixtures).
- `user` with tool result: `message.content[]` item `{tool_use_id, type: "tool_result", content (str), is_error (bool)}`.

## Agent files

- `agent-<id>.meta.json` (direct/nested): `toolUseId`, `description`, `agentType`, `pickedEffortModel`, `model`, `requestShape`, `requestNonInteractive`, `finished`, `isBuiltIn`, `spawnDepth`. Fixtures drop `model` or `finished` on some agents to test fallbacks.
- Workflow agent meta: same minus `toolUseId` and `finished`, plus `workflowPhase`; `model` is missing on some real files (fixtures: every third).
- `agent-<id>.jsonl`: same line types as the main transcript; every line has `agentId`; `assistant` lines carry `message.usage` and `message.model`; first `user` line has `message.content` as a string.

## Workflow journal (JSONL)

- `{"type":"launched"}` - no other keys.
- `{"type":"started","key","agentId","label","phase"}`.
- `{"type":"result","key","agentId","result":{...object...},"remoteControlDeviceReport":bool,"toolsUsed":[str]}`. Result can be very large; the fixture has two ~3 MB result lines in the first workflow of the large session.

## Workflow script

JavaScript with `const meta = { name: '...', description: '...', phases: [ { title: '...', detail: '...' }, ... ] };` near the top.

## What the generator writes

| Session | pid | Agents | Notes |
|---|---|---|---|
| small (`demo-small`) | 41001 | 3 direct | entrypoint `claude-vscode`, status `busy`; done / working with no meta `model` / quiet with no `finished`; one SendMessage |
| large (`demo-large`) | 41002 | 300 | entrypoint `cli` (unverified value), status `busy`; 20 direct (4 failed via `is_error`), 1 nested (spawnDepth 2), workflows of 200, 69 and 10 started agents; 3 launched-not-started; 2 multi-MB result lines |
| dead (`demo-ended`) | 41003 | 1 | transcript 3 h old, last line truncated mid-JSON |
| extra (`demo-extra-NN`, optional) | 42000+ | 3 each | `build(extra_sessions=N, extra_transcript_bytes=B)` / `--sessions N`: light sessions, entrypoint `claude-vscode`, status `idle`; transcript can be a sparse file of B bytes (scale tests; never read) |

Deterministic: same `now` (default 2026-11-01T00:00:00Z) gives the same bytes and mtimes; tests may pass `now=time.time()` to get "recent" activity. Liveness of the pids is for each test to decide, not the real process table.
