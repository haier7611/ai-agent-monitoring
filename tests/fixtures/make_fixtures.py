"""Deterministic generator of a synthetic `~/.claude`-shaped folder.

All content is invented. Only key names and nesting mirror the real Claude Code
files (see FORMATS.md for the shapes and the Claude Code version mirrored).
The same `now` gives the same bytes and the same mtimes every time.

Usage:
    python3 tests/fixtures/make_fixtures.py OUTDIR [--now EPOCH_SECONDS] [--sessions N]

or from tests:
    from fixtures.make_fixtures import build
    info = build(tmpdir)          # returns a dict describing what was written
"""

from __future__ import annotations

import json
import os
import random
import sys
import time

CLAUDE_CODE_VERSION = "2.1.312"
DEFAULT_NOW = 1793491200  # 2026-11-01T00:00:00Z
SEED = 20261127

KEY_CANARY = b"CANARY-KEY-DO-NOT-READ-7f3a"
SOCK_CANARY = b"CANARY-SOCK-DO-NOT-READ-91c2"

MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-1")
SMALL_PID, LARGE_PID, DEAD_PID = 41001, 41002, 41003
EXTRA_PID_BASE = 42000


class _Ids:
    """Deterministic ids from a seeded generator (getrandbits only, stable across versions)."""

    def __init__(self, seed: int):
        self._rng = random.Random(seed)

    def hex(self, n: int) -> str:
        return "%0*x" % (n, self._rng.getrandbits(4 * n))

    def uuid(self) -> str:
        h = self.hex(32)
        return "%s-%s-4%s-a%s-%s" % (h[:8], h[8:12], h[13:16], h[17:20], h[20:])

    def agent(self) -> str:
        return "a" + self.hex(16)

    def tool_use(self) -> str:
        return "toolu_01" + self.hex(22)

    def run(self) -> str:
        return "wf_%s-%s" % (self.hex(8), self.hex(3))

    def below(self, n: int) -> int:
        return self._rng.getrandbits(32) % n


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".%03dZ" % int(round((t % 1) * 1000))


def _line(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n"


class _Writer:
    def __init__(self, root: str):
        self.root = root
        self.mtimes = []  # (path, mtime), applied last so directory writes do not disturb them

    def write(self, rel: str, data, mtime: float) -> str:
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(data, str):
            data = data.encode("utf-8")
        with open(path, "wb") as fh:
            fh.write(data)
        self.mtimes.append((path, mtime))
        return path

    def finish(self):
        for path, mtime in self.mtimes:
            os.utime(path, (mtime, mtime))


def _usage(ids: _Ids) -> dict:
    return {
        "input_tokens": 3 + ids.below(40),
        "cache_creation_input_tokens": 200 + ids.below(4000),
        "cache_read_input_tokens": 1000 + ids.below(90000),
        "output_tokens": 20 + ids.below(2000),
        "output_tokens_details": {"thinking_tokens": ids.below(500)},
        "server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0},
        "service_tier": "standard",
        "cache_creation": {"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 0},
        "inference_geo": "",
        "iterations": [],
        "speed": "standard",
        "fallback_credit": None,
    }


def _common(session_id: str, cwd: str) -> dict:
    out = {}
    out.update({"userType": "external", "entrypoint": "cli", "cwd": cwd,
                "sessionId": session_id, "version": CLAUDE_CODE_VERSION, "gitBranch": "main"})
    return out


def _assistant(ids, session_id, cwd, model, t, content, agent_id=None, parent=None) -> dict:
    obj = {"parentUuid": parent, "isSidechain": bool(agent_id)}
    if agent_id:
        obj["agentId"] = agent_id
    obj["message"] = {
        "model": model, "id": "msg_01" + ids.hex(22), "type": "message", "role": "assistant",
        "content": content, "container": None, "stop_reason": "tool_use", "stop_sequence": None,
        "stop_details": None, "usage": _usage(ids), "input_transformations": [],
        "diagnostics": None, "context_management": None,
    }
    obj.update({"requestId": "req_" + ids.hex(24), "requestedModel": model, "type": "assistant",
                "uuid": ids.uuid(), "timestamp": _iso(t)})
    obj.update(_common(session_id, cwd))
    return obj


def _user_text(ids, session_id, cwd, t, text, agent_id=None) -> dict:
    obj = {"parentUuid": None, "isSidechain": bool(agent_id)}
    if agent_id:
        obj["agentId"] = agent_id
        obj["type"] = "user"
        obj["message"] = {"role": "user", "content": text}
    else:
        obj["promptId"] = ids.uuid()
        obj["type"] = "user"
        obj["message"] = {"role": "user", "content": [{"type": "text", "text": text}]}
    obj.update({"uuid": ids.uuid(), "timestamp": _iso(t)})
    obj.update(_common(session_id, cwd))
    return obj


def _tool_result(ids, session_id, cwd, t, tool_use_id, text, is_error=False, agent_id=None,
                 tur=None) -> dict:
    """A tool_result user line. Real lines carry `is_error` only when true and a
    top-level `toolUseResult` (object, or a string for errors)."""
    obj = {"parentUuid": ids.uuid(), "isSidechain": bool(agent_id)}
    if agent_id:
        obj["agentId"] = agent_id
    item = {"tool_use_id": tool_use_id, "type": "tool_result", "content": text}
    if is_error:
        item["is_error"] = True
    obj.update({
        "type": "user",
        "message": {"role": "user", "content": [item]},
        "uuid": ids.uuid(), "timestamp": _iso(t),
    })
    if tur is not None:
        obj["toolUseResult"] = tur
    obj.update(_common(session_id, cwd))
    return obj


def _async_launched(agent_id, description, model) -> dict:
    """toolUseResult of a background Agent call: returns at once (real shape)."""
    return {"isAsync": True, "status": "async_launched", "agentId": agent_id,
            "description": description, "prompt": "Synthetic prompt.", "resolvedModel": model,
            "outputFile": "/synthetic/tasks/%s.output" % agent_id, "canReadOutputFile": True,
            "canContinueAgent": True}


def _sync_completed(agent_id, model, usage) -> dict:
    """toolUseResult of a foreground Agent call that ran to the end (real shape)."""
    return {"status": "completed", "prompt": "Synthetic prompt.", "agentId": agent_id,
            "agentType": "general-purpose", "resolvedModel": model,
            "content": [{"type": "text", "text": "Synthetic result."}], "totalDurationMs": 4000,
            "totalTokens": 1234, "totalToolUseCount": 2, "usage": usage}


def _notification(agent_id, tool_use_id, status) -> str:
    """Body of a <task-notification> (real tag order; text invented)."""
    return ("<task-notification>\n<task-id>%s</task-id>\n<tool-use-id>%s</tool-use-id>\n"
            "<output-file>/synthetic/tasks/%s.output</output-file>\n<status>%s</status>\n"
            "<summary>Agent \"Synthetic\" %s</summary>\n<result>Synthetic result.</result>\n"
            "</task-notification>" % (agent_id, tool_use_id, agent_id, status, status))


def _notify_lines(ids, session_id, cwd, t, agent_id, tool_use_id, status) -> list:
    """How a background agent's end reaches the launcher's log: a queue-operation
    enqueue and a user line with origin kind task-notification."""
    body = _notification(agent_id, tool_use_id, status)
    user = {"parentUuid": None, "isSidechain": False, "promptId": ids.uuid(), "type": "user",
            "message": {"role": "user", "content": body}, "uuid": ids.uuid(), "timestamp": _iso(t + 1),
            "origin": {"kind": "task-notification", "producer": "agent"}}
    user.update(_common(session_id, cwd))
    return [{"type": "queue-operation", "operation": "enqueue", "timestamp": _iso(t),
             "sessionId": session_id, "content": body}, user]


def _tool_use(tool_id, name, inp) -> dict:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": inp, "caller": {"type": "direct"}}


def _agent_log(ids, session_id, cwd, agent_id, model, start, last, steps, spawn=None,
               send_main=False) -> str:
    """Agent transcript: task, then `steps` tool calls with usage, optional nested Agent call."""
    lines = [_user_text(ids, session_id, cwd, start, "Synthetic task for %s." % agent_id, agent_id=agent_id)]
    span = max(last - start, 1)
    for i in range(steps):
        t = start + span * (i + 1) / (steps + 1)
        tid = ids.tool_use()
        lines.append(_assistant(ids, session_id, cwd, model, t,
                                [_tool_use(tid, "Bash", {"command": "echo step %d" % i, "description": "Step %d" % i})],
                                agent_id=agent_id, parent=ids.uuid()))
        lines.append(_tool_result(ids, session_id, cwd, t + 0.5, tid, "step %d ok" % i, agent_id=agent_id))
    if spawn:
        lines.append(_assistant(ids, session_id, cwd, model, last - 1,
                                [_tool_use(spawn, "Agent", {"description": "Nested helper", "model": "haiku",
                                                            "prompt": "Synthetic nested prompt.",
                                                            "run_in_background": True})],
                                agent_id=agent_id, parent=ids.uuid()))
        lines.append(_tool_result(ids, session_id, cwd, last - 0.5, spawn, "Async agent launched.",
                                  agent_id=agent_id,
                                  tur={"isAsync": True, "status": "async_launched"}))
    if send_main:
        lines.append(_assistant(ids, session_id, cwd, model, last - 0.8,
                                [_tool_use(ids.tool_use(), "SendMessage",
                                           {"to": "main", "summary": "Synthetic progress for the lead",
                                            "message": "Synthetic message body.", "type": "message",
                                            "recipient": "main", "recipient_kind": "main",
                                            "content": "Synthetic message body."})],
                                agent_id=agent_id, parent=ids.uuid()))
    lines.append(_assistant(ids, session_id, cwd, model, last,
                            [{"type": "text", "text": "Synthetic progress note."}],
                            agent_id=agent_id, parent=ids.uuid()))
    return "".join(_line(x) for x in lines)


def _meta(tool_use_id=None, description="", agent_type="general-purpose", model=None,
          finished=None, spawn_depth=1, phase=None, parent_agent_id=None) -> dict:
    """Agent meta, keys in real order. None means the key is left out (real files vary)."""
    m = {}
    if tool_use_id is not None:
        m["toolUseId"] = tool_use_id
    m["description"] = description
    m["agentType"] = agent_type
    m["pickedEffortModel"] = model or "claude-sonnet-5-5"
    if model is not None:
        m["model"] = model
    m["requestShape"] = "sh_" + description.replace(" ", "")[:8].lower()
    m["requestNonInteractive"] = phase is not None
    if finished is not None:
        m["finished"] = finished
    m["isBuiltIn"] = agent_type != "general-purpose"
    m["spawnDepth"] = spawn_depth
    if parent_agent_id is not None:
        m["parentAgentId"] = parent_agent_id
    if phase is not None:
        m["workflowPhase"] = phase
    return m


def _session_json(pid, session_id, cwd, started_ms, entrypoint, name, status, name_source="derived") -> dict:
    return {
        "pid": pid, "sessionId": session_id, "cwd": cwd, "startedAt": started_ms,
        "procStart": "Sun Nov  1 00:00:00 2026", "version": CLAUDE_CODE_VERSION,
        "peerProtocol": 1, "peerFeatures": ["messaging"], "kind": "interactive",
        "entrypoint": entrypoint, "pidDomain": "darwin", "asksForConvertedSkills": False,
        "messagingSocketPath": "/synthetic/run/claude/messagingSock", "name": name,
        "nameSource": name_source, "nameSince": started_ms, "updatedAt": started_ms + 60000,
        "status": status, "statusUpdatedAt": started_ms + 60000,
    }


def _noise(ids, session_id, cwd, t) -> list:
    """Line types the monitor must skip without trouble."""
    return [
        {"type": "queue-operation", "operation": "enqueue", "timestamp": _iso(t), "sessionId": session_id},
        {"type": "mode", "mode": "default", "sessionId": session_id},
        {"type": "ai-title", "aiTitle": "Synthetic title", "sessionId": session_id},
        {"type": "last-prompt", "lastPrompt": "Synthetic prompt", "leafUuid": ids.uuid(), "sessionId": session_id},
        {"type": "file-history-snapshot", "messageId": ids.uuid(),
         "snapshot": {"messageId": ids.uuid(), "trackedFileBackups": {}, "timestamp": _iso(t)},
         "isSnapshotUpdate": False},
    ]


def _write_session(w, ids, now, pid, slug, entrypoint, status, direct, workflows, mtime_main,
                   truncated_tail=False, nested_parent_index=None, huge_line_bytes=0, titles=(),
                   name=None, name_source="derived"):
    """Write one session. `direct` = list of dicts (state, model, meta_model, finished).
    `workflows` = list of (name, phases, agents_per_phase, done_phases, running_in_last).
    Returns a summary dict."""
    session_id = ids.uuid()
    cwd = "/Users/dev/projects/" + slug
    project = "-Users-dev-projects-" + slug
    started = now - 3 * 3600
    base = "projects/%s/%s" % (project, session_id)
    # "derived" names are placeholders "<folder>-<hex>" in real files (WP-11)
    w.write("sessions/%d.json" % pid,
            json.dumps(_session_json(pid, session_id, cwd, int(started * 1000), entrypoint,
                                     name or (slug + "-" + session_id[:4]), status, name_source),
                       indent=2), now - 60)
    w.write("sessions/%d.key" % pid, KEY_CANARY, now - 60)

    main = _noise(ids, session_id, cwd, started)
    main.append(_user_text(ids, session_id, cwd, started + 1, "Synthetic opening prompt."))
    summary = {"pid": pid, "sessionId": session_id, "project": project, "cwd": cwd,
               "agents": {}, "workflows": {}}

    t = started + 10
    huge_left = 2 if huge_line_bytes else 0  # two multi-MB result lines in the first workflow
    direct_ids = []
    for i, spec in enumerate(direct):
        agent_id, tool_id = ids.agent(), ids.tool_use()
        direct_ids.append(agent_id)
        model = spec["model"]
        sync = spec.get("sync", False)
        inp = {"description": "Direct task %d" % i, "model": model.split("-")[1],
               "prompt": "Synthetic prompt %d." % i}
        if not sync:
            inp["run_in_background"] = True
        main.append(_assistant(ids, session_id, cwd, "claude-opus-5-5", t, [_tool_use(tool_id, "Agent", inp)]))
        state = spec["state"]
        if spec.get("launch_error"):
            # The call itself failed: is_error true, toolUseResult is a string.
            main.append(_tool_result(ids, session_id, cwd, t + 0.5, tool_id, "Synthetic launch error.",
                                     is_error=True, tur="Error: synthetic launch error"))
        elif not sync:
            main.append(_tool_result(ids, session_id, cwd, t + 0.5, tool_id, "Async agent launched.",
                                     tur=_async_launched(agent_id, "Direct task %d" % i, model)))
        if state == "working":
            last = now - 30
        elif state == "quiet":
            last = now - 20 * 60
        else:
            last = t + 300
        nested_tool = ids.tool_use() if nested_parent_index == i else None
        w.write("%s/subagents/agent-%s.jsonl" % (base, agent_id),
                _agent_log(ids, session_id, cwd, agent_id, model, t, last, 2, spawn=nested_tool,
                           send_main=spec.get("send_main", False)), last)
        w.write("%s/subagents/agent-%s.meta.json" % (base, agent_id),
                json.dumps(_meta(tool_id, "Direct task %d" % i, model=spec.get("meta_model", model),
                                 finished=spec.get("finished"))), last)
        if sync and state == "done":
            main.append(_tool_result(ids, session_id, cwd, last + 1, tool_id, "Synthetic result %d." % i,
                                     tur=_sync_completed(agent_id, model, _usage(ids))))
        elif state in ("done", "failed") and not spec.get("launch_error"):
            main.extend(_notify_lines(ids, session_id, cwd, last + 1, agent_id, tool_id,
                                      "completed" if state == "done" else "failed"))
        summary["agents"][agent_id] = {"kind": "direct", "state": state, "toolUseId": tool_id}
        if nested_tool:
            nested_id = ids.agent()
            n_start = last - 1
            w.write("%s/subagents/agent-%s.jsonl" % (base, nested_id),
                    _agent_log(ids, session_id, cwd, nested_id, "claude-haiku-5-5", n_start, now - 45, 1),
                    now - 45)
            w.write("%s/subagents/agent-%s.meta.json" % (base, nested_id),
                    json.dumps(_meta(nested_tool, "Nested helper", agent_type="Explore",
                                     model="haiku", spawn_depth=2, parent_agent_id=agent_id)), now - 45)
            summary["agents"][nested_id] = {"kind": "nested", "state": "working",
                                            "toolUseId": nested_tool, "parent": agent_id}
        t += 20

    if direct_ids:
        main.append(_assistant(ids, session_id, cwd, "claude-opus-5-5", t,
                               [_tool_use(ids.tool_use(), "SendMessage",
                                          {"to": direct_ids[0], "summary": "Synthetic follow-up",
                                           "message": "Synthetic message body."})]))

    for wf_index, (name, phases, per_phase, done_phases, running_last) in enumerate(workflows):
        run_id = ids.run()
        wf_dir = "%s/subagents/workflows/%s" % (base, run_id)
        script = ["// Synthetic workflow script.", "const meta = {", "  name: '%s'," % name,
                  "  description: 'Synthetic workflow %d'," % wf_index, "  phases: ["]
        script += ["    { title: '%s', detail: 'Synthetic phase detail' }," % p for p in phases]
        script += ["  ],", "};", "", "export default async function run(ctx) {",
                   "  return ctx.done();", "}", ""]
        w.write("%s/workflows/scripts/%s-%s.js" % (base, name, run_id), "\n".join(script), t)
        wf_tool = ids.tool_use()
        main.append(_assistant(ids, session_id, cwd, "claude-opus-5-5", t,
                               [_tool_use(wf_tool, "Workflow", {"script": "// synthetic script"})]))
        main.append(_tool_result(ids, session_id, cwd, t + 1, wf_tool, "Workflow launched.", tur={
            "status": "async_launched", "taskId": "w" + run_id[3:11], "taskType": "local_workflow",
            "runId": run_id, "workflowName": name, "summary": "Synthetic workflow summary",
            "scriptPath": "/synthetic/scripts/%s-%s.js" % (name, run_id),
            "transcriptDir": "/synthetic/transcripts"}))
        journal = [_line({"type": "launched"})]   # real journals: one per run
        wf_agents = []
        wf_t = t + 5
        for p_index, (phase, count) in enumerate(zip(phases, per_phase)):
            for k in range(count):
                agent_id = ids.agent()
                model = MODELS[(p_index + k) % len(MODELS)]
                done = p_index < done_phases or (p_index == done_phases and k >= running_last)
                waiting = p_index > done_phases   # started in the journal, no log yet
                key = "%s:%d" % (phase.lower(), k)
                journal.append(_line({"type": "started", "key": key, "agentId": agent_id,
                                      "label": "%s %d" % (phase, k % 7), "phase": phase}))
                last = wf_t + 120 if done else now - 40
                if not waiting:
                    w.write("%s/agent-%s.jsonl" % (wf_dir, agent_id),
                            _agent_log(ids, session_id, cwd, agent_id, model, wf_t, last, 1), last)
                # Real workflow metas sometimes leave out "model" and never carry
                # toolUseId or finished.
                w.write("%s/agent-%s.meta.json" % (wf_dir, agent_id),
                        json.dumps(_meta(None, "%s %d" % (phase, k % 7),
                                         model=None if k % 3 == 2 else model, phase=phase)), last)
                if done:
                    facts = "Synthetic finding."
                    if huge_left:
                        facts = "x" * huge_line_bytes
                        huge_left -= 1
                    journal.append(_line({"type": "result", "key": key, "agentId": agent_id,
                                          "result": {"facts": facts, "issues": [], "topology_errors": []},
                                          "remoteControlDeviceReport": False, "toolsUsed": ["Read"]}))
                wf_agents.append(agent_id)
                summary["agents"][agent_id] = {
                    "kind": "workflow", "state": "done" if done else ("waiting" if waiting else "working"),
                    "workflowId": run_id, "phase": phase}
                wf_t += 2
        w.write("%s/journal.jsonl" % wf_dir, "".join(journal), now - 40)
        summary["workflows"][run_id] = {"name": name, "phases": list(phases), "agents": wf_agents}
        t = wf_t + 10

    main.append({"type": "tools-used", "tools": ["Agent", "Bash"], "sessionId": session_id})
    for kind, value in titles:   # title lines near the end (WP-11), latest wins
        key = "customTitle" if kind == "custom-title" else "aiTitle"
        main.append({"type": kind, key: value, "sessionId": session_id})
    text = "".join(_line(x) for x in main)
    if truncated_tail:
        text += _line(_assistant(ids, session_id, cwd, "claude-opus-5-5", t, []))[:57]
    w.write("projects/%s/%s.jsonl" % (project, session_id), text, mtime_main)
    return summary


def _write_extra(w, ids, now, index, transcript_bytes):
    """A light extra session: sessions json, transcript (optionally a large sparse
    file - only its size matters, it is never read by discovery), 3 agent metas."""
    pid = EXTRA_PID_BASE + index
    slug = "demo-extra-%02d" % index
    session_id = ids.uuid()
    cwd = "/Users/dev/projects/" + slug
    project = "-Users-dev-projects-" + slug
    started = now - 2 * 3600
    w.write("sessions/%d.json" % pid,
            json.dumps(_session_json(pid, session_id, cwd, int(started * 1000), "claude-vscode",
                                     slug + "-" + session_id[:4], "idle"), indent=2), now - 60)
    w.write("sessions/%d.key" % pid, KEY_CANARY, now - 60)
    base = "projects/%s/%s" % (project, session_id)
    for _ in range(3):
        agent_id = ids.agent()
        w.write("%s/subagents/agent-%s.meta.json" % (base, agent_id),
                json.dumps(_meta(ids.tool_use(), "Extra task", model="claude-haiku-5-5", finished=True)),
                now - 600 - index)
    path = w.write("projects/%s/%s.jsonl" % (project, session_id),
                   _line(_user_text(ids, session_id, cwd, started, "Synthetic opening prompt.")),
                   now - 300 - index)
    if transcript_bytes:
        os.truncate(path, transcript_bytes)  # sparse: no disk blocks, no read needed
    return {"pid": pid, "sessionId": session_id, "project": project, "cwd": cwd,
            "agents": {}, "workflows": {}}


def build(root: str, now: float = DEFAULT_NOW, huge_line_bytes: int = 3 * 1024 * 1024,
          extra_sessions: int = 0, extra_transcript_bytes: int = 0) -> dict:
    """Write the fixture tree into `root` (created if needed). Returns a description.

    `extra_sessions` adds that many light sessions (pids 42000+) after the three
    standard ones, so the standard ones keep the same bytes; each extra transcript
    can be a sparse file of `extra_transcript_bytes` (scale tests).
    """
    os.makedirs(root, exist_ok=True)
    ids = _Ids(SEED)
    w = _Writer(root)
    info = {"root": root, "now": now, "version": CLAUDE_CODE_VERSION,
            "keyCanary": KEY_CANARY, "sockCanary": SOCK_CANARY, "sessions": {}}

    info["sessions"]["small"] = _write_session(
        w, ids, now, SMALL_PID, "demo-small", "claude-vscode", "busy",
        direct=[
            {"state": "done", "model": "claude-sonnet-5-5", "finished": True, "sync": True},
            {"state": "working", "model": "claude-haiku-5-5", "meta_model": None,  # model fallback
             "send_main": True},
            {"state": "quiet", "model": "claude-opus-5-5", "finished": None},       # no "finished"
        ],
        workflows=[], mtime_main=now - 30,
        titles=[("ai-title", "Synthetic small title"), ("custom-title", "Synthetic renamed session"),
                ("ai-title", "Synthetic later title")])

    direct = []
    for i in range(20):
        state = ("done", "done", "working", "quiet", "failed")[i % 5]
        direct.append({"state": state, "model": MODELS[i % len(MODELS)],
                       "finished": True if state in ("done", "failed") else None,
                       "launch_error": i == 4})
    info["sessions"]["large"] = _write_session(
        w, ids, now, LARGE_PID, "demo-large", "cli", "busy",
        direct=direct,
        workflows=[
            ("audit-sweep", ("Scan", "Review", "Verify", "Report"), (80, 60, 40, 20), 3, 12),
            ("docs-refresh", ("Draft", "Check", "Publish"), (30, 30, 9), 3, 0),
            ("quick-check", ("Probe", "Confirm", "Wrap"), (6, 1, 3), 1, 2),
        ],
        mtime_main=now - 20, nested_parent_index=0, huge_line_bytes=huge_line_bytes,
        titles=[("ai-title", "Synthetic large title")], name="demo demo-large", name_source="auto")

    info["sessions"]["dead"] = _write_session(
        w, ids, now, DEAD_PID, "demo-ended", "cli", "idle",
        direct=[{"state": "working", "model": "claude-sonnet-5-5", "finished": None}],
        workflows=[], mtime_main=now - 3 * 3600, truncated_tail=True)

    for i in range(extra_sessions):
        info["sessions"]["extra%02d" % i] = _write_extra(w, ids, now, i, extra_transcript_bytes)

    w.write("sessions/messagingSock", SOCK_CANARY, now - 60)
    w.finish()
    return info


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        sys.stdout.write(__doc__)
        return 0 if argv else 2
    now = DEFAULT_NOW
    extra = 0
    rest = argv[1:]
    while len(rest) >= 2:
        if rest[0] == "--now":
            now = float(rest[1])
        elif rest[0] == "--sessions":
            extra = int(rest[1])
        else:
            break
        rest = rest[2:]
    info = build(argv[0], now=now, extra_sessions=extra)
    counts = {k: len(v["agents"]) for k, v in info["sessions"].items()}
    sys.stdout.write("Fixtures written to %s (agents per session: %s)\n" % (argv[0], counts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
