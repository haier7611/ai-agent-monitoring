"""Agent detail for `/api/agent` (spec 4.5, 4.6; WP-04).

The only place where step and result text is read. Rules:

- Read on demand, per request, from the end of the files only: at most
  TAIL_WINDOW bytes from each of the agent's own log, the log that launched it
  (for the result) and, for a workflow agent, the run's journal. A whole log is
  never loaded; lines that start before the window are skipped.
- Every open goes through the session graph's FsGuard.
- Nothing is cached, logged or written: the text lives only in the response
  being built, capped (steps 200 characters, result 600, summaries 120).

`context()` takes the small facts it needs from a SessionGraph (the caller holds
the graph's lock); `build()` then reads files without any lock held.
"""

from __future__ import annotations

import json
import os
import re

TAIL_WINDOW = 256 * 1024
MAX_STEPS = 5
STEP_TEXT_MAX = 200
RESULT_MAX = 600
# Tool input keys tried in order for a step's short text.
_STEP_KEYS = ("description", "summary", "command", "file_path", "path", "pattern", "url", "query",
              "skill", "prompt")
_RESULT_TAG = re.compile(r"<result>(.*?)(?:</result>|$)", re.S)
_DONE = ("done", "failed", "abandoned")


class UnknownAgent(Exception):
    pass


def _clean(text, limit: int) -> str:
    if not isinstance(text, str):
        return ""
    return " ".join(text.split())[:limit]


def context(g, agent_id: str, now: float, live: bool, busy) -> dict:
    """Small facts about one agent of graph `g` (no text). Raises UnknownAgent."""
    from ai_agent_monitoring.graph import MAIN_ID

    data = g.to_dict(now, live, busy)
    agent = None
    for a in data["agents"]:
        if a["id"] == agent_id:
            agent = a
            break
    if agent is None:
        raise UnknownAgent()
    sent, received = [], []
    for e in data["edges"]:
        if e["kind"] != "message":
            continue
        if e["from"] == agent_id:
            sent.append({"to": e["to"], "count": e["count"], "summary": e["summary"]})
        elif e["to"] == agent_id:
            received.append({"from": e["from"], "count": e["count"], "summary": e["summary"]})
    ctx = {"session": data["session"], "agent": agent, "sent": sent, "received": received,
           "now": now, "log": None, "parent_log": None, "tool_use_id": None, "journal": None}
    if agent_id == MAIN_ID:
        ctx["log"] = g.transcript
        return ctx
    facts = g.agents[agent_id]
    ctx["log"] = facts.reader.path
    ctx["tool_use_id"] = facts.tool_use_id
    wf = g.workflows.get(facts.workflow_id) if facts.workflow_id else None
    if wf is not None:
        ctx["journal"] = wf.reader.path
    parent = agent["parentId"]
    if parent == MAIN_ID:
        ctx["parent_log"] = g.transcript
    elif parent in g.agents:
        ctx["parent_log"] = g.agents[parent].reader.path
    return ctx


def tail_lines(guard, path, limit: int = TAIL_WINDOW):
    """Whole lines from the last `limit` bytes of `path` (newest last); [] if unreadable."""
    if not path:
        return []
    try:
        with guard.open_read(path) as fh:
            size = os.fstat(fh.fileno()).st_size
            start = max(0, size - limit)
            fh.seek(start)
            data = fh.read(min(limit, size - start))
    except (OSError, ValueError):
        return []
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]         # began before the window: never parsed
    return [ln for ln in lines if ln.strip()]


def _loads(line: bytes):
    try:
        obj = json.loads(line.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return obj if isinstance(obj, dict) else None


def _step_text(inp) -> str:
    if not isinstance(inp, dict):
        return ""
    for key in _STEP_KEYS:
        if isinstance(inp.get(key), str) and inp[key].strip():
            return _clean(inp[key], STEP_TEXT_MAX)
    for value in inp.values():
        if isinstance(value, str) and value.strip():
            return _clean(value, STEP_TEXT_MAX)
    return ""


def steps(lines) -> list:
    """Last MAX_STEPS tool calls (oldest first): tool name, short text, time."""
    from ai_agent_monitoring.jsonl import sniff_timestamp

    out = []
    for line in reversed(lines):
        if b'"type":"tool_use"' not in line or b'"type":"assistant"' not in line:
            continue
        obj = _loads(line)
        msg = obj.get("message") if obj else None
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            continue
        at = sniff_timestamp(line[-2048:]) or sniff_timestamp(line[:4096])
        for item in reversed(content):
            if isinstance(item, dict) and item.get("type") == "tool_use":
                out.append({"tool": _clean(item.get("name"), 64), "text": _step_text(item.get("input")),
                            "at": at})
                if len(out) >= MAX_STEPS:
                    return out[::-1]
    return out[::-1]


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(c.get("text", "") for c in content
                        if isinstance(c, dict) and isinstance(c.get("text"), str))
    return ""


def _result_from_parent(lines, agent_id: str, tool_use_id) -> str:
    tag = ("<task-id>%s</task-id>" % agent_id).encode()
    tid = ('"tool_use_id":"%s"' % tool_use_id).encode() if tool_use_id else None
    for line in reversed(lines):
        if tag in line:
            obj = _loads(line)
            if obj is None:
                continue
            text = obj.get("content") if obj.get("type") == "queue-operation" else None
            if not isinstance(text, str):
                msg = obj.get("message")
                text = _text_of(msg.get("content")) if isinstance(msg, dict) else ""
            for part in text.split("<task-notification>")[1:]:
                if tag.decode() in part:
                    m = _RESULT_TAG.search(part)
                    if m:
                        return _clean(m.group(1), RESULT_MAX)
        elif tid is not None and tid in line and b'"tool_result"' in line:
            obj = _loads(line)
            if obj is None:
                continue
            tur = obj.get("toolUseResult")
            if isinstance(tur, dict):
                if tur.get("status") == "async_launched":
                    continue      # a background launch: the result comes later
                return _clean(_text_of(tur.get("content")), RESULT_MAX)
            msg = obj.get("message")
            for item in (msg.get("content") if isinstance(msg, dict) else None) or ():
                if isinstance(item, dict) and item.get("tool_use_id") == tool_use_id:
                    return _clean(_text_of(item.get("content")), RESULT_MAX)
    return ""


def _result_from_journal(lines, agent_id: str) -> str:
    want = ('"agentId":"%s"' % agent_id).encode()
    for line in reversed(lines):
        if line.startswith(b'{"type":"result"') and want in line[:4096]:
            i = line.find(b'"result":')
            if i >= 0:
                raw = line[i + 9:i + 9 + RESULT_MAX * 4]
                return _clean(raw.decode("utf-8", "replace"), RESULT_MAX)
    return ""


def _last_text(lines) -> str:
    for line in reversed(lines):
        if b'"type":"assistant"' not in line or b'"type":"text"' not in line:
            continue
        obj = _loads(line)
        msg = obj.get("message") if obj else None
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, list):
            texts = [c.get("text") for c in content if isinstance(c, dict) and c.get("type") == "text"
                     and isinstance(c.get("text"), str) and c.get("text").strip()]
            if texts:
                return _clean(texts[-1], RESULT_MAX)
    return ""


def build(guard, ctx: dict) -> dict:
    """The `/api/agent` body (spec 4.5). Reads at most TAIL_WINDOW bytes per file."""
    agent = ctx["agent"]
    own = tail_lines(guard, ctx["log"])
    result = ""
    if agent["kind"] != "main":
        if ctx["journal"]:
            result = _result_from_journal(tail_lines(guard, ctx["journal"]), agent["id"])
        elif ctx["parent_log"]:
            result = _result_from_parent(tail_lines(guard, ctx["parent_log"]), agent["id"],
                                         ctx["tool_use_id"])
        if not result and agent["status"] in _DONE:
            result = _last_text(own)
    started, ended = agent["startedAt"], agent["endedAt"]
    duration = None
    if started is not None:
        duration = max(0.0, (ended if ended is not None else ctx["now"]) - started)
    return {
        "session": ctx["session"],
        "agent": agent,
        "task": agent["name"],
        "durationSeconds": duration,
        "steps": steps(own),
        "result": result or None,
        "messages": {"sent": ctx["sent"], "received": ctx["received"]},
    }
