"""Per-session agent graph (spec 5.2-5.4).

One `SessionGraph` per watched session. It keeps, per file, a `TailReader`
(inode, size, offset) and only small derived facts: ids, parent links, kind,
name, model, phase, timestamps, token sums and status inputs. Message text,
prompts, results and step text are never kept - only a SendMessage `summary`
line (at most 120 characters), agent descriptions / workflow labels as names
(at most 80) and workflow phase titles.

Where things are (verified on Claude Code 2.1.312, tests/fixtures/FORMATS.md):

- main transcript `projects/<folder>/<sid>.jsonl`; agents under `<sid>/subagents/`
  (`agent-<id>.meta.json` + `.jsonl`), workflow agents beside their journal in
  `<sid>/subagents/workflows/<runId>/`, scripts in `<sid>/workflows/scripts/`.
- A direct agent's meta `toolUseId` is the Agent tool_use id in the main
  transcript; a nested agent's meta has `parentAgentId` and its `toolUseId` is
  in the parent agent's log. A workflow run is linked to its launcher by the
  Workflow tool_result's `toolUseResult.runId`.
- Background agents return at once (`toolUseResult.status` = `async_launched`);
  the end comes later as a `<task-notification>` with `<status>` completed /
  failed / killed / stopped in the launcher's log. Meta `finished` is true when
  done, else missing (never false in real files).

`refresh()` reads only what changed; `to_dict(now, live)` applies the time and
liveness rules, so tests inject both.
"""

from __future__ import annotations

import os
import re
from typing import Dict, List, Optional

from ai_agent_monitoring.fsguard import FsGuard, FsGuardError
from ai_agent_monitoring.jsonl import (HEAD, TailReader, sniff_model_id, sniff_timestamp,
                                       sniff_usage)
from ai_agent_monitoring.model import (EDGE_SUMMARY_MAX, Agent, Edge, Tokens, Workflow, model_family)

WORKING_WINDOW = 120       # s; spec 5.3 working = activity within 2 min
QUIET_AFTER = 600          # s; spec 5.3 quiet = no activity for over 10 min (live session)
MAX_META = 64 * 1024       # real metas are under 2 KB
MAX_SCRIPT_READ = 64 * 1024
MAX_NAME = 80
MAX_PHASES = 50
MAX_AGENTS = 5000
MAX_WORKFLOWS = 500
MAX_MESSAGE_TARGETS = 2000
MAIN_ID = "main"

_SAFE = frozenset("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-_")
_TOOL_RESULT_ID = re.compile(rb'"tool_use_id":"([A-Za-z0-9_-]{1,100})"')
_HEAD_TOOL_USE = re.compile(rb'"type":"tool_use","id":"([A-Za-z0-9_-]{1,100})","name":"(Agent|Task|Workflow)"')
_RUN_ID = re.compile(rb'"runId":"(wf_[A-Za-z0-9_-]{1,60})"')
_WF_NAME = re.compile(rb'"workflowName":"([^"\\]{1,200})"')
_NOTIF_ID = re.compile(rb'<task-id>([A-Za-z0-9_-]{1,64})</task-id>')
_NOTIF_STATUS = re.compile(rb'<status>([a-z_]{1,20})</status>')
_QUEUE_ENQUEUE = b'{"type":"queue-operation","operation":"enqueue"'
_NOTIF_USER = b'"origin":{"kind":"task-notification"'
_NOTIF_TAG = b"<task-notification>"
# <task-notification> status -> what it means for the agent
_NOTIF_MAP = {"completed": "done", "failed": "failed", "killed": "stopped", "stopped": "stopped"}


def safe_id(value) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 64 and all(ch in _SAFE for ch in value)


def _clean(text, limit: int) -> str:
    if not isinstance(text, str):
        return ""
    text = " ".join(text.split())
    return text[:limit]


# --- per-log facts ----------------------------------------------------------------

class LogFacts:
    """Facts from one transcript / agent log. Rebuilt from 0 on reset."""

    __slots__ = ("model", "started_at", "tokens", "last_mid", "last_usage", "tool_kind",
                 "returned", "notif", "workflows", "messages", "lines")

    def __init__(self):
        self.reset()

    def reset(self):
        self.model = None
        self.started_at = None
        self.tokens = [0, 0, 0, 0]          # input, output, cache read, cache write
        self.last_mid = None
        self.last_usage = None
        self.tool_kind = {}                 # tool_use id -> "A" (Agent/Task) or "W" (Workflow)
        self.returned = {}                  # Agent tool_use id -> launched / done / failed
        self.notif = {}                     # agentId -> done / failed / stopped
        self.workflows = {}                 # runId -> workflow name ("" if unknown)
        self.messages = {}                  # SendMessage `to` -> [count, summary]
        self.lines = 0

    # sink interface (TailReader)
    def line(self, data: bytes):
        self.lines += 1
        if self.started_at is None:
            self.started_at = sniff_timestamp(data[:HEAD]) or sniff_timestamp(data[-2048:])
        if data.startswith(_QUEUE_ENQUEUE) or _NOTIF_USER in data[:HEAD]:
            if _NOTIF_TAG in data:
                self._notifications(data)
            return
        if b'"type":"assistant"' in data[-2048:]:
            self._assistant(data[:HEAD], data)
            if b'"type":"tool_use"' in data and (b'"name":"Agent"' in data or b'"name":"Task"' in data
                                                 or b'"name":"SendMessage"' in data
                                                 or b'"name":"Workflow"' in data):
                self._tool_uses(data)
            return
        if self.tool_kind and b'"tool_result"' in data:
            for tid in _TOOL_RESULT_ID.findall(data):
                if tid.decode() in self.tool_kind:
                    self._tool_results(data)
                    break

    def long_line(self, head: bytes, tail: bytes):
        self.lines += 1
        if self.started_at is None:
            self.started_at = sniff_timestamp(head) or sniff_timestamp(tail[-2048:])
        if head.startswith(_QUEUE_ENQUEUE) or _NOTIF_USER in head:
            if _NOTIF_TAG in head:
                self._notifications(head)   # id and status sit in the first 4 KB
            return
        if b'"type":"assistant"' in tail[-2048:]:
            self._assistant(head, tail)
            for tid, name in _HEAD_TOOL_USE.findall(head):
                self.tool_kind[tid.decode()] = "W" if name == b"Workflow" else "A"
            return
        if self.tool_kind and b'"tool_result"' in head:
            m = _TOOL_RESULT_ID.search(head)
            tid = m.group(1).decode() if m else None
            if tid and self.tool_kind.get(tid) == "W":
                # Over 256 KB: the runId sits in toolUseResult, in the head or the tail.
                run = _RUN_ID.search(head) or _RUN_ID.search(tail)
                if run and len(self.workflows) < MAX_WORKFLOWS:
                    wname = _WF_NAME.search(head) or _WF_NAME.search(tail)
                    self.workflows[run.group(1).decode()] = _clean(
                        wname.group(1).decode("utf-8", "replace") if wname else "", MAX_NAME)
            if tid and self.tool_kind.get(tid) == "A":
                if b'"is_error":true' in head:
                    self._set_returned(tid, "failed")
                elif b'"status":"async_launched"' in head or b'"status":"async_launched"' in tail:
                    self._set_returned(tid, "launched")
                else:
                    self._set_returned(tid, "done")

    # helpers
    def _assistant(self, head: bytes, data: bytes):
        model, mid = sniff_model_id(head)
        if model and not model.startswith("<"):
            self.model = model[:MAX_NAME]
        usage = sniff_usage(data)
        if usage is None:
            return
        t = self.tokens
        if mid is not None and mid == self.last_mid and self.last_usage:
            # One API message is written as several lines (one per content
            # block) carrying the same usage: count it once.
            for i in range(4):
                t[i] -= self.last_usage[i]
        for i in range(4):
            t[i] += usage[i]
        self.last_mid, self.last_usage = mid, usage

    def _notifications(self, data: bytes):
        for part in data.split(_NOTIF_TAG)[1:]:
            part = part[:HEAD]
            m_id, m_st = _NOTIF_ID.search(part), _NOTIF_STATUS.search(part)
            if not m_id or not m_st:
                continue
            meaning = _NOTIF_MAP.get(m_st.group(1).decode())
            aid = m_id.group(1).decode()
            if meaning and len(self.notif) < MAX_AGENTS * 2:
                self.notif[aid] = meaning

    def _tool_uses(self, data: bytes):
        import json

        try:
            obj = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        msg = obj.get("message") if isinstance(obj, dict) else None
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            return
        for item in content:
            if not isinstance(item, dict) or item.get("type") != "tool_use":
                continue
            tid, name, inp = item.get("id"), item.get("name"), item.get("input")
            if not isinstance(tid, str) or len(tid) > 100:
                continue
            if name in ("Agent", "Task"):
                self.tool_kind[tid] = "A"
            elif name == "Workflow":
                self.tool_kind[tid] = "W"
            elif name == "SendMessage" and isinstance(inp, dict):
                to = inp.get("to")
                if not safe_id(to):
                    continue
                entry = self.messages.get(to)
                summary = _clean(inp.get("summary"), EDGE_SUMMARY_MAX)
                if entry is None:
                    if len(self.messages) < MAX_MESSAGE_TARGETS:
                        self.messages[to] = [1, summary]
                else:
                    entry[0] += 1
                    if summary:
                        entry[1] = summary

    def _set_returned(self, tid: str, value: str):
        old = self.returned.get(tid)
        if old in ("done", "failed") and value == "launched":
            return
        self.returned[tid] = value

    def _tool_results(self, data: bytes):
        import json

        try:
            obj = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(obj, dict) or obj.get("type") != "user":
            return
        msg = obj.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            return
        results = [c for c in content if isinstance(c, dict) and c.get("type") == "tool_result"]
        tur = obj.get("toolUseResult") if len(results) == 1 else None
        for item in results:
            tid = item.get("tool_use_id")
            kind = self.tool_kind.get(tid) if isinstance(tid, str) else None
            if kind == "A":
                if item.get("is_error") is True:
                    self._set_returned(tid, "failed")
                elif isinstance(tur, dict) and tur.get("status") == "async_launched":
                    self._set_returned(tid, "launched")
                else:
                    self._set_returned(tid, "done")
            elif kind == "W" and isinstance(tur, dict):
                run_id = tur.get("runId")
                if safe_id(run_id) and len(self.workflows) < MAX_WORKFLOWS:
                    self.workflows[run_id] = _clean(tur.get("workflowName"), MAX_NAME)


# --- workflow journal --------------------------------------------------------------

_JOURNAL_TYPE = re.compile(rb'"type":"(launched|started|result)"')
_JOURNAL_AGENT = re.compile(rb'"agentId":"([A-Za-z0-9_-]{1,64})"')


class JournalFacts:
    __slots__ = ("started", "results", "launched", "phase_order")

    def __init__(self):
        self.reset()

    def reset(self):
        self.started = {}       # agentId -> (label, phase), journal order
        self.results = set()    # agentIds with a `result` event
        self.launched = 0
        self.phase_order = []   # phases in order of first appearance

    def line(self, data: bytes):
        m = _JOURNAL_TYPE.search(data[:200])
        if not m:
            return
        kind = m.group(1)
        if kind == b"launched":
            self.launched += 1
        elif kind == b"result":
            a = _JOURNAL_AGENT.search(data[:HEAD])    # agentId comes before the result
            if a:
                self.results.add(a.group(1).decode())
        else:
            self._started(data)

    def long_line(self, head: bytes, tail: bytes):
        m = _JOURNAL_TYPE.search(head[:200])
        if m and m.group(1) == b"result":
            a = _JOURNAL_AGENT.search(head)
            if a:
                self.results.add(a.group(1).decode())
        elif m and m.group(1) == b"launched":
            self.launched += 1

    def _started(self, data: bytes):
        import json

        try:
            obj = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(obj, dict):
            return
        aid = obj.get("agentId")
        if not safe_id(aid) or (aid not in self.started and len(self.started) >= MAX_AGENTS):
            return
        phase = _clean(obj.get("phase"), MAX_NAME) or None
        self.started[aid] = (_clean(obj.get("label"), MAX_NAME), phase)
        if phase and phase not in self.phase_order and len(self.phase_order) < MAX_PHASES:
            self.phase_order.append(phase)


# --- workflow script (meta.name, meta.phases[].title) --------------------------------

def _js_tokens(text: str, limit: int = 20000):
    """Very small JS tokenizer: yields (kind, value, depth); kind in id / str / p."""
    i, n, depth, count = 0, len(text), 0, 0
    while i < n and count < limit:
        c = text[i]
        if c in " \t\r\n":
            i += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        count += 1
        if c in "'\"`":
            j, out = i + 1, []
            while j < n and text[j] != c:
                if text[j] == "\\" and j + 1 < n:
                    nxt = text[j + 1]
                    out.append({"n": "\n", "t": "\t"}.get(nxt, nxt))
                    j += 2
                    continue
                out.append(text[j])
                j += 1
            yield ("str", "".join(out), depth)
            i = j + 1
            continue
        if c.isalnum() or c in "_$":
            j = i
            while j < n and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            yield ("id", text[i:j], depth)
            i = j
            continue
        if c in "{[(":
            yield ("p", c, depth)
            depth += 1
        elif c in "}])":
            depth -= 1
            yield ("p", c, depth)
            if depth < 0:
                return
        else:
            yield ("p", c, depth)
        i += 1


def parse_script_meta(text: str):
    """(name, [phase titles]) from `const meta = { name: '...', phases: [{ title: '...' }] }`.

    Only the name and the phase titles are kept; anything else is ignored.
    """
    m = re.search(r"\bmeta\s*=\s*\{", text)
    if not m:
        return "", []
    toks = _js_tokens(text[m.end() - 1:])
    name, phases = "", []
    prev = []          # last two tokens
    in_phases = False
    phases_depth = None
    for kind, value, depth in toks:
        if kind == "p" and value == "}" and depth == 0:
            break   # end of the meta object
        if len(prev) == 2 and prev[1] == ("p", ":", None) and kind == "str":
            key, kdepth = prev[0]
            if key == "name" and kdepth == 1 and not name:
                name = _clean(value, MAX_NAME)
            elif key == "title" and in_phases and kdepth == phases_depth + 2 and len(phases) < MAX_PHASES:
                phases.append(_clean(value, MAX_NAME))
        if (kind == "p" and value == "[" and len(prev) == 2 and prev[0] == ("phases", 1)
                and prev[1] == ("p", ":", None)):
            in_phases, phases_depth = True, depth
        elif in_phases and kind == "p" and value == "]" and depth == phases_depth:
            in_phases = False
        if kind == "id":
            prev = (prev[-1:] if prev else []) + [(value, depth)]
        elif kind == "p" and value == ":":
            prev = (prev[-1:] if prev else []) + [("p", ":", None)]
        else:
            prev = (prev[-1:] if prev else []) + [(kind, depth)]
    return name, [p for p in phases if p]


# --- agents and workflows ------------------------------------------------------------

class AgentFacts:
    __slots__ = ("id", "workflow_id", "meta_path", "meta_sig", "tool_use_id", "parent_agent_id",
                 "description", "agent_type", "meta_model", "finished", "meta_mtime",
                 "reader", "log", "order_key")

    def __init__(self, agent_id: str, folder: str, workflow_id: Optional[str]):
        self.id = agent_id
        self.workflow_id = workflow_id
        self.meta_path = os.path.join(folder, "agent-%s.meta.json" % agent_id)
        self.meta_sig = None
        self.tool_use_id = None
        self.parent_agent_id = None
        self.description = ""
        self.agent_type = ""
        self.meta_model = None
        self.finished = False
        self.meta_mtime = None
        self.reader = TailReader(os.path.join(folder, "agent-%s.jsonl" % agent_id))
        self.log = LogFacts()
        self.order_key = None


class WorkflowFacts:
    __slots__ = ("id", "folder", "reader", "journal", "name", "phases", "script_found")

    def __init__(self, run_id: str, folder: str):
        self.id = run_id
        self.folder = folder
        self.reader = TailReader(os.path.join(folder, "journal.jsonl"))
        self.journal = JournalFacts()
        self.name = ""
        self.phases = []
        self.script_found = False


def _scandir(path: str):
    """Entries sorted by name, so discovery order (and the served order) is stable."""
    try:
        with os.scandir(path) as it:
            return sorted(it, key=lambda e: e.name)
    except OSError:
        return []


class SessionGraph:
    """Live agent graph of one session, read incrementally."""

    def __init__(self, claude_dir: str, session_id: str):
        self.guard = FsGuard(claude_dir)
        self.session_id = session_id
        self.transcript = None
        self.session_dir = None
        self.main_reader = None
        self.main = LogFacts()
        self.agents = {}         # type: Dict[str, AgentFacts]
        self.order = []          # type: List[str]   agent ids in stable insertion order
        self.workflows = {}      # type: Dict[str, WorkflowFacts]

    # where the files are
    def locate(self) -> bool:
        """Find `projects/*/<sid>.jsonl` (newest). False if the session is unknown."""
        if not safe_id(self.session_id):
            return False
        projects = os.path.join(self.guard.root, "projects")
        best = None
        for folder in _scandir(projects):
            try:
                if not folder.is_dir(follow_symlinks=False):
                    continue
                st = os.stat(os.path.join(folder.path, self.session_id + ".jsonl"),
                             follow_symlinks=False)
            except OSError:
                continue
            if (st.st_mode & 0o170000) == 0o100000 and (best is None or st.st_mtime > best[1]):
                best = (folder.path, st.st_mtime)
        if best is None:
            return False
        self.transcript = os.path.join(best[0], self.session_id + ".jsonl")
        sdir = os.path.join(best[0], self.session_id)
        self.session_dir = sdir if (os.path.isdir(sdir) and not os.path.islink(sdir)) else None
        self.main_reader = TailReader(self.transcript)
        return True

    @property
    def bytes_read(self) -> int:
        total = self.main_reader.bytes_read if self.main_reader else 0
        total += sum(a.reader.bytes_read for a in self.agents.values())
        total += sum(w.reader.bytes_read for w in self.workflows.values())
        return total

    # reading
    def refresh(self, discover: bool = True) -> bool:
        """Read what changed. Returns True if any fact may have changed."""
        if self.main_reader is None and not self.locate():
            return False
        changed = self.main_reader.read(self.guard, self.main)
        new_ids = []
        if discover and self.session_dir:
            changed = self._discover(new_ids) or changed
        for wf in self.workflows.values():
            if wf.reader.read(self.guard, wf.journal):
                changed = True
                for aid in wf.journal.started:
                    if aid not in self.agents and safe_id(aid) and len(self.agents) < MAX_AGENTS:
                        self.agents[aid] = AgentFacts(aid, wf.folder, wf.id)
                        new_ids.append(aid)
            if not wf.script_found and discover:
                changed = self._load_script(wf) or changed
        for aid, agent in self.agents.items():
            if not agent.finished:
                changed = self._load_meta(agent) or changed
            changed = agent.reader.read(self.guard, agent.log) or changed
        if new_ids:
            self._place(new_ids)
            changed = True
        return changed

    def _discover(self, new_ids: list) -> bool:
        sub = os.path.join(self.session_dir, "subagents")
        changed = False
        if os.path.islink(sub):
            return changed    # never follow a planted link out of the session folder
        for e in _scandir(sub):
            name = e.name
            if name == "workflows":
                try:
                    if not e.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                for w in _scandir(e.path):
                    try:
                        if not (w.name.startswith("wf_") and safe_id(w.name) and w.is_dir(follow_symlinks=False)):
                            continue
                    except OSError:
                        continue
                    if w.name not in self.workflows and len(self.workflows) < MAX_WORKFLOWS:
                        self.workflows[w.name] = WorkflowFacts(w.name, w.path)
                        changed = True
                    for f in _scandir(w.path):
                        self._maybe_agent(f.name, w.path, w.name, new_ids)
                continue
            self._maybe_agent(name, sub, None, new_ids)
        return changed

    def _maybe_agent(self, name: str, folder: str, workflow_id, new_ids: list):
        if not name.startswith("agent-"):
            return
        if name.endswith(".meta.json"):
            aid = name[6:-10]
        elif name.endswith(".jsonl"):
            aid = name[6:-6]
        else:
            return
        if not safe_id(aid) or aid in self.agents or len(self.agents) >= MAX_AGENTS:
            return
        self.agents[aid] = AgentFacts(aid, folder, workflow_id)
        new_ids.append(aid)

    def _load_meta(self, agent: AgentFacts) -> bool:
        import json

        try:
            st = os.stat(agent.meta_path, follow_symlinks=False)
        except OSError:
            return False
        sig = (st.st_ino, st.st_size, st.st_mtime_ns)
        if sig == agent.meta_sig or (st.st_mode & 0o170000) != 0o100000:
            return False
        agent.meta_sig = sig
        try:
            with self.guard.open_read(agent.meta_path) as fh:
                raw = fh.read(MAX_META + 1)
        except (OSError, FsGuardError):
            return False
        if len(raw) > MAX_META:
            return False
        try:
            meta = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return False
        if not isinstance(meta, dict):
            return False
        agent.meta_mtime = st.st_mtime
        tid = meta.get("toolUseId")
        agent.tool_use_id = tid if isinstance(tid, str) and len(tid) <= 100 else None
        pid = meta.get("parentAgentId")
        agent.parent_agent_id = pid if safe_id(pid) else None
        agent.description = _clean(meta.get("description"), MAX_NAME)
        agent.agent_type = _clean(meta.get("agentType"), MAX_NAME)
        model = meta.get("model")
        agent.meta_model = model[:MAX_NAME] if isinstance(model, str) and model and model != "inherit" else None
        agent.finished = meta.get("finished") is True
        return True

    def _load_script(self, wf: WorkflowFacts) -> bool:
        if not self.session_dir:
            return False
        folder = os.path.join(self.session_dir, "workflows", "scripts")
        if os.path.islink(os.path.dirname(folder)) or os.path.islink(folder):
            return False
        suffix = "-%s.js" % wf.id
        for e in _scandir(folder):
            if not e.name.endswith(suffix):
                continue
            try:
                if not e.is_file(follow_symlinks=False):
                    continue
                with self.guard.open_read(e.path) as fh:
                    raw = fh.read(MAX_SCRIPT_READ)
            except (OSError, FsGuardError):
                continue
            wf.script_found = True
            wf.name, wf.phases = parse_script_meta(raw.decode("utf-8", "replace"))
            if not wf.name:
                wf.name = _clean(e.name[:-len(suffix)], MAX_NAME)
            return True
        return False

    def _place(self, new_ids: list):
        """Append new agents in a stable order: by start time, then journal order, then id."""
        journal_index = {}
        for wf in self.workflows.values():
            for i, aid in enumerate(wf.journal.started):
                journal_index[aid] = i
        far = float("inf")

        def key(aid):
            a = self.agents[aid]
            return (a.log.started_at if a.log.started_at is not None else far,
                    journal_index.get(aid, 0), aid)
        self.order.extend(sorted(new_ids, key=key))

    # output
    def to_dict(self, now: float, live: bool, busy: Optional[bool] = None) -> dict:
        """The served graph (spec 4.6). Status rules need `now`, liveness and,
        when known, the session file's busy/idle `status` (busy=True/False)."""
        spawned_by = {}      # Agent tool_use id -> owner id
        returned = {}        # Agent tool_use id -> launched / done / failed
        notif = {}           # agentId -> done / failed / stopped
        wf_parent = {}       # runId -> launcher id
        wf_names = {}
        sources = [(MAIN_ID, self.main)] + [(aid, self.agents[aid].log) for aid in self.order]
        for owner, log in sources:
            for tid, kind in log.tool_kind.items():
                if kind == "A":
                    spawned_by.setdefault(tid, owner)
            returned.update(log.returned)
            for aid, meaning in log.notif.items():
                if notif.get(aid) != "failed":
                    notif[aid] = meaning
            for run_id, wname in log.workflows.items():
                wf_parent.setdefault(run_id, owner)
                if wname:
                    wf_names.setdefault(run_id, wname)

        main_activity = self.main_reader.mtime if self.main_reader else None
        main_status = self.main_status(now, live, busy, main_activity)
        mt = self.main.tokens
        main_model = self.main.model or "unknown"
        agents = [Agent(id=MAIN_ID, parent_id=None, kind="main", name=self.main_name(), type="main",
                        model=main_model, family=model_family(main_model), status=main_status,
                        started_at=self.main.started_at, last_activity=main_activity,
                        ended_at=None if live else main_activity,
                        tokens=Tokens(mt[0], mt[1], mt[2], mt[3])).to_dict()]
        edges = []
        wf_agents = {run_id: [] for run_id in self.workflows}
        for aid in self.order:
            a = self.agents[aid]
            wf = self.workflows.get(a.workflow_id) if a.workflow_id else None
            if wf is not None:
                parent = wf_parent.get(wf.id, MAIN_ID)
                kind = "workflow"
                label, phase = wf.journal.started.get(aid, ("", None))
                name = label or a.description
                wf_agents[wf.id].append(aid)
            else:
                parent = None
                if a.parent_agent_id and a.parent_agent_id in self.agents and a.parent_agent_id != aid:
                    parent = a.parent_agent_id
                elif a.tool_use_id and a.tool_use_id in spawned_by and spawned_by[a.tool_use_id] != aid:
                    parent = spawned_by[a.tool_use_id]
                parent = parent or MAIN_ID
                kind = "direct" if parent == MAIN_ID else "nested"
                phase = None
                name = a.description
            status, ended = self._status(a, wf, notif, returned, now, live)
            activity = a.reader.mtime if a.reader.mtime is not None else a.meta_mtime
            t = a.log.tokens
            model = self.agent_model(a)
            agents.append(Agent(
                id=aid, parent_id=parent, kind=kind, name=name, type=a.agent_type,
                model=model, family=model_family(model), status=status, phase=phase,
                workflow_id=wf.id if wf is not None else None, started_at=a.log.started_at,
                last_activity=activity, ended_at=activity if ended else None,
                tokens=Tokens(t[0], t[1], t[2], t[3])).to_dict())
            edges.append(Edge(parent, aid, "started").to_dict())

        known = set(self.agents)
        known.add(MAIN_ID)
        msg = {}
        for owner, log in sources:
            for to, (count, summary) in log.messages.items():
                if to not in known or to == owner:
                    continue
                key = (owner, to)
                if key in msg:
                    msg[key][0] += count
                    if summary:
                        msg[key][1] = summary
                else:
                    msg[key] = [count, summary]
        for (src, dst), (count, summary) in msg.items():
            edges.append(Edge(src, dst, "message", count, summary).to_dict())

        workflows = []
        for run_id, wf in self.workflows.items():
            phases = list(wf.phases)
            for p in wf.journal.phase_order:
                if p not in phases and len(phases) < MAX_PHASES:
                    phases.append(p)
            ids = wf_agents.get(run_id, [])
            done = sum(1 for aid in ids if aid in wf.journal.results)
            workflows.append(Workflow(id=run_id, name=wf.name or wf_names.get(run_id, "") or run_id,
                                      phases=phases, agent_ids=ids, done=done, total=len(ids)).to_dict())
            for i in range(len(phases) - 1):
                edges.append(Edge("%s:%d" % (run_id, i), "%s:%d" % (run_id, i + 1), "handover").to_dict())
        return {"session": self.session_id, "live": bool(live), "agents": agents,
                "workflows": workflows, "edges": edges}

    def main_name(self) -> str:
        """The session title the last discovery scan served (spec 4.3, WP-11),
        else "Main session" (no scan of this folder yet in this process)."""
        from ai_agent_monitoring.sessions import cached_title

        return cached_title(self.guard.root, self.session_id) or "Main session"

    @staticmethod
    def main_status(now: float, live: bool, busy: Optional[bool], activity: Optional[float]) -> str:
        """Main session (spec 5.3): done when the process is gone; working when the
        session file says busy or the transcript changed within 2 min; else idle
        (waiting for the user - not "quiet", which would flag it as needing attention)."""
        if not live:
            return "done"
        if busy or (activity is not None and now - activity <= WORKING_WINDOW):
            return "working"
        return "idle"

    @staticmethod
    def agent_model(a: AgentFacts) -> str:
        """Most specific model known: the full id from the log (what actually ran),
        else the meta alias, else "unknown"."""
        return a.log.model or a.meta_model or "unknown"

    @staticmethod
    def _status(a: AgentFacts, wf, notif, returned, now: float, live: bool):
        """(status, ended) by spec 5.3 as refined in WP-03."""
        if wf is not None:
            if a.id in wf.journal.results:
                return "done", True
        else:
            ret = returned.get(a.tool_use_id) if a.tool_use_id else None
            note = notif.get(a.id)
            if note == "failed" or ret == "failed":
                return "failed", True
            if a.finished or note == "done" or ret == "done":
                return "done", True
            if note == "stopped":
                return "abandoned", True
        if not live:
            return "abandoned", False
        if not a.reader.exists or a.log.lines == 0:
            return "waiting", False
        activity = a.reader.mtime
        if activity is not None and now - activity > QUIET_AFTER:
            return "quiet", False
        return "working", False


# --- liveness for the fallback endpoint ------------------------------------------------

def session_state(claude_dir: str, session_id: str, ps=None):
    """(live, busy) for `/api/graph`: the spec 4.3 live rule (pid-reuse check
    included) with a one-pid `ps`; busy is True/False from the session file's
    `status`, None if missing. The live stream (WP-04) passes its scan's values."""
    from ai_agent_monitoring import sessions

    live, status = sessions.session_state(claude_dir, session_id, ps=ps)
    busy = {"busy": True, "idle": False}.get(status) if live else None
    return live, busy
