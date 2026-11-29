"""Session discovery (spec 4.3, 5.1): who is running, how busy, how heavy.

One scan = one `ps` snapshot + reading the small `sessions/<pid>.json` files
(through fsguard) + `os.scandir`/`stat` of `projects/`. Agent logs are never
opened here - only their names and mtimes are looked at. The one exception
(ADR-015, WP-11): the session title is sniffed from at most the last 64 KB of a
transcript, and only when its (device, inode, size) changed since the last scan.

Rules (the spec 4.3 text is the source of truth; constants below match it):

- Live: `sessions/<pid>.json` is valid, its pid is in the `ps` snapshot, the
  process name looks like Claude Code (`claude*` or `node`), and the process did
  not start more than PID_REUSE_SLACK seconds after the file's `startedAt`
  (otherwise the pid was reused). If `ps` fails, liveness falls back to
  `os.kill(pid, 0)` and RAM is unknown (None).
- Ended: not live, and the transcript `projects/*/<sessionId>.jsonl` changed in
  the last 24 h.
- Background tasks: see `background_tasks`.
"""

from __future__ import annotations

import os
import time
from typing import Dict, Iterable, List, Optional

from ai_agent_monitoring.fsguard import FsGuard, FsGuardError
from ai_agent_monitoring.model import BackgroundTask, Session
from ai_agent_monitoring.procs import ProcTable, run_ps

ENDED_WINDOW = 24 * 3600          # ended sessions shown if the transcript changed within this
PID_REUSE_SLACK = 120             # s; a process starting later than startedAt + this is not the session
LOOP_NAMES = frozenset(("sleep", "ping", "tail", "watch", "caffeinate"))
LOOP_MIN_AGE = 60                 # s; a loop-type process at least this old is a background task
TOOL_MAX_SECONDS = 600            # s; longest a foreground Bash tool call can run (Claude Code cap)
SHELL_NAMES = frozenset(("sh", "bash", "zsh", "dash", "fish", "ksh", "tcsh", "csh"))
DEFAULT_OTHER_TOOLS = ("codex", "copilot", "gemini", "aider", "cursor-agent")
MAX_SESSION_FILE = 64 * 1024      # real files are under 1 KB
MAX_SESSION_FILES = 500
WALK_MAX_DEPTH = 4                # <sessionId>/subagents/workflows/<runId>/<file>
WALK_MAX_ENTRIES = 20000
MAX_TASKS = 50
MAX_NAME = 64
BUSY_WINDOW = 120                 # s; with no `status`, recent activity counts as working
TITLE_MAX = 60                    # characters served for a title (spec 4.3)
TITLE_TAIL = 64 * 1024            # bytes of a transcript read for its title, at most
NAME_SOURCES = ("user", "auto")   # session-file nameSource values whose `name` is a title
TITLE_LINE_MAX = 4096             # title lines longer than this are skipped
_CUSTOM_TITLE = b'"type":"custom-title"'
_AI_TITLE = b'"type":"ai-title"'
_SAFE_ID = frozenset("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-_")

# Real `entrypoint` values seen in sessions/*.json (Claude Code 2.1.312): only
# "claude-vscode". The others are best guesses until seen (FORMATS.md).
_ENTRYPOINTS = {"claude-vscode": "vscode", "cli": "cli", "claude-desktop": "desktop"}


def map_entrypoint(value) -> str:
    if not isinstance(value, str) or not value:
        return "unknown"
    low = value.lower()
    if low in _ENTRYPOINTS:
        return _ENTRYPOINTS[low]
    if "vscode" in low:
        return "vscode"
    if "desktop" in low:
        return "desktop"
    return "unknown"


def project_folder(cwd: str) -> str:
    """The `projects/` folder name Claude Code uses for a cwd: every character
    that is not an ASCII letter or digit becomes '-'."""
    return "".join(ch if ("a" <= ch <= "z" or "A" <= ch <= "Z" or "0" <= ch <= "9") else "-"
                   for ch in cwd)


def project_name(cwd: str) -> str:
    return os.path.basename(cwd.rstrip("/")) if cwd else ""


def folder_tail(folder: str) -> str:
    """Last `-`-separated part of a `projects/` folder name, used when no cwd is
    known. The full folder name spells the whole cwd path, which is not served
    (AUD-02); a real name that holds `-` cannot be recovered from it."""
    parts = [p for p in folder.split("-") if p]
    return parts[-1] if parts else ""


def _drop_char(o: int) -> bool:
    """Control characters (C0, DEL, C1) and invisible format/bidi controls."""
    return (o < 32 or 127 <= o < 160 or 0x200B <= o <= 0x200F or 0x202A <= o <= 0x202E
            or 0x2060 <= o <= 0x206F or o == 0xFEFF or o == 0x2028 or o == 0x2029)


def clean_title(value) -> str:
    """A title fit to serve: control characters removed, white space squeezed,
    at most TITLE_MAX characters; "" for anything that is not a usable string."""
    if not isinstance(value, str) or not value:
        return ""
    value = value[:TITLE_MAX * 8]
    text = "".join(" " if ch in "\t\n\r" else ch for ch in value if ch in "\t\n\r" or not _drop_char(ord(ch)))
    return " ".join(text.split())[:TITLE_MAX].rstrip()


def sniff_titles(data: bytes, start_partial: bool):
    """(custom, ai) - the latest `custom-title` and `ai-title` in `data`, "" if none.

    Byte search first; only lines up to TITLE_LINE_MAX bytes that hold the key
    are parsed, and only a top-level `type` counts (a quoted key inside a JSON
    string would have its quotes escaped, so it does not match). The first
    line is skipped when `start_partial` (the read began mid-line); the part
    after the last newline is not a whole line and is ignored by the caller.
    """
    import json

    custom = ai = ""
    if _CUSTOM_TITLE not in data and _AI_TITLE not in data:
        return custom, ai
    lines = data.split(b"\n")
    if start_partial:
        lines = lines[1:]
    for line in lines:
        if len(line) > TITLE_LINE_MAX:
            continue
        is_custom = _CUSTOM_TITLE in line
        if not is_custom and _AI_TITLE not in line:
            continue
        try:
            obj = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(obj, dict):
            continue
        kind = obj.get("type")
        if kind == "custom-title":
            got = clean_title(obj.get("customTitle"))
            if got:
                custom = got
        elif kind == "ai-title":
            got = clean_title(obj.get("aiTitle"))
            if got:
                ai = got
    return custom, ai


class TitleCache:
    """Title facts per transcript, kept between scans (ADR-015).

    Per transcript path: (device, inode, size seen, offset after the last whole
    line or -1 if none is known, custom title, ai title) - two short strings,
    no other text. A
    transcript is opened only when its (device, inode, size) changed; then at
    most the last TITLE_TAIL bytes are read. When the same file only grew,
    reading starts at the end of the last whole line already seen (or the
    window start, whichever is later), and the titles found before stay unless
    newer lines replace them. `titles` maps (root, sessionId) to the served
    title of the last scan; the graph reads it for the main agent's name.
    """

    def __init__(self):
        self.entries = {}       # path -> [dev, ino, size, done, custom, ai]
        self.titles = {}        # (root, sid) -> title (replaced whole after each scan)
        self.bytes_read = 0     # tests count it
        self.opens = 0

    def sniff(self, guard: FsGuard, path: str):
        """(custom, ai) for one transcript; ("", "") if it cannot be read."""
        try:
            st = os.stat(path, follow_symlinks=False)
        except OSError:
            self.entries.pop(path, None)
            return "", ""
        if (st.st_mode & 0o170000) != 0o100000:
            self.entries.pop(path, None)
            return "", ""
        old = self.entries.get(path)
        if old is not None and (old[0], old[1], old[2]) == (st.st_dev, st.st_ino, st.st_size):
            return old[4], old[5]
        try:
            fh = guard.open_read(path)
        except (OSError, FsGuardError):
            return (old[4], old[5]) if old is not None else ("", "")
        with fh:
            fst = os.fstat(fh.fileno())
            size = fst.st_size
            same = old is not None and (old[0], old[1]) == (fst.st_dev, fst.st_ino) and old[3] <= size
            start = max(0, size - TITLE_TAIL)
            custom = ai = ""
            if same:
                custom, ai = old[4], old[5]
                if old[3] >= start:
                    start = old[3]
            continuing = same and start == old[3]
            data = b""
            if size > start:
                fh.seek(start)
                data = fh.read(size - start)
                self.opens += 1
                self.bytes_read += len(data)
        nl = data.rfind(b"\n")
        whole = data[:nl + 1] if nl >= 0 else b""
        partial = start > 0 and not continuing
        if whole:
            new_custom, new_ai = sniff_titles(whole, partial)
            custom = new_custom or custom
            ai = new_ai or ai
            done = start + nl + 1
        elif continuing or start == 0:
            done = start    # no whole line yet: read again from this line start next time
        else:
            done = -1       # began mid-line and found no line end: no known line start
        self.entries[path] = [fst.st_dev, fst.st_ino, size, done, custom, ai]
        return custom, ai

    def prune(self, keep_paths):
        for path in [p for p in self.entries if p not in keep_paths]:
            del self.entries[path]


_TITLES = TitleCache()


def cached_title(root: str, session_id: str) -> Optional[str]:
    """The title the last scan of `root` (an FsGuard root, already resolved)
    served for a session, or None."""
    return _TITLES.titles.get((root, session_id))


def pick_title(custom: str, name: str, ai: str, project: str) -> str:
    """Spec 4.3: latest custom-title > session file `name` (nameSource user/auto
    only) > latest ai-title > project."""
    return custom or name or ai or project


def safe_id(value) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 64 and all(ch in _SAFE_ID for ch in value)


def looks_like_claude(name: str) -> bool:
    return name.startswith("claude") or name == "node"


def background_tasks(table: ProcTable, pid: int, loop_min_age: int = LOOP_MIN_AGE,
                     tool_max: int = TOOL_MAX_SECONDS) -> List[BackgroundTask]:
    """Long-running descendants of a session process (spec 4.3).

    - Direct children that are not shells are MCP servers or helpers: never
      tasks, nor anything below them.
    - A direct child shell older than `tool_max` (10 min, the longest a
      foreground Bash call may run) is a task. It is named after its oldest
      non-shell descendant (e.g. `sleep`, `node`), else the shell itself.
    - Inside a younger shell, any process named sleep/ping/tail/watch/caffeinate
      that is at least `loop_min_age` (60 s) old is a task.
    """
    tasks = []
    for child_pid in table.children.get(pid, ()):
        child = table.get(child_pid)
        if child is None or child.name not in SHELL_NAMES:
            continue
        below = table.descendants(child_pid)
        if child.age >= tool_max:
            workers = [p for p in below if p.name not in SHELL_NAMES]
            name = max(workers, key=lambda p: (p.age, -p.pid)).name if workers else child.name
            tasks.append(BackgroundTask(name[:MAX_NAME], child.pid, child.age))
            continue
        for p in below:
            if p.name in LOOP_NAMES and p.age >= loop_min_age:
                tasks.append(BackgroundTask(p.name[:MAX_NAME], p.pid, p.age))
    tasks.sort(key=lambda t: (-t.age_seconds, t.pid))
    return tasks[:MAX_TASKS]


def pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, OverflowError, ValueError):
        return False
    return True


def record_live(rec: dict, proc, now: float) -> bool:
    """Live rule of spec 4.3 for one valid session record and its `ps` row (or None)."""
    if proc is None or not looks_like_claude(proc.name):
        return False
    if rec["startedAt"] is not None:
        return (now - proc.age) - rec["startedAt"] <= PID_REUSE_SLACK
    return True


def session_state(claude_dir: str, session_id: str, now: Optional[float] = None, ps=None):
    """(live, status) of one session, for the graph fallback endpoint.

    Same rule as `scan` (spec 4.3) but `ps` asks about the session's pid only
    (`ps -o ... -p <pid>`), so it stays cheap. `status` is the session file's
    `busy` / `idle` (None if missing). If `ps` fails, liveness falls back to
    `kill(pid, 0)`.
    """
    now = time.time() if now is None else now
    guard = FsGuard(claude_dir)
    for rec in _read_session_files(guard):
        if rec["sessionId"] != session_id:
            continue
        if ps is None:
            snap = run_ps(argv=("/bin/ps", "-o", "pid=,ppid=,rss=,%cpu=,etime=,comm=", "-p", str(rec["pid"])))
        else:
            snap = ps()
        if snap is None:
            live = pid_exists(rec["pid"])
        else:
            live = record_live(rec, snap.get(rec["pid"]), now)
        if live:
            return True, rec["status"]
    return False, None


class OtherTool:
    __slots__ = ("name", "pid", "rss_kb", "cpu", "age_seconds")

    def __init__(self, name, pid, rss_kb, cpu, age_seconds):
        self.name, self.pid, self.rss_kb, self.cpu, self.age_seconds = name, pid, rss_kb, cpu, age_seconds

    def to_dict(self) -> dict:
        return {"name": self.name, "pid": self.pid, "rssKB": self.rss_kb, "cpu": self.cpu,
                "ageSeconds": self.age_seconds}


class ScanResult:
    """One scan. `statuses` maps each live session id to its session file's
    `status` (`busy` / `idle` / None), which the live stream passes to the graph."""

    __slots__ = ("sessions", "other_tools", "ps_ok", "statuses", "titles")

    def __init__(self, sessions, other_tools, ps_ok, statuses=None, titles=None):
        self.sessions, self.other_tools, self.ps_ok = sessions, other_tools, ps_ok
        self.statuses = statuses if statuses is not None else {}
        self.titles = titles if titles is not None else {}    # sid -> served title (WP-11)


def _read_session_files(guard: FsGuard) -> List[dict]:
    """Valid `sessions/<digits>.json` records; anything malformed is skipped."""
    import json

    folder = os.path.join(guard.root, "sessions")
    out = []
    try:
        entries = sorted(e.name for e in os.scandir(folder))
    except OSError:
        return out
    for name in entries[:MAX_SESSION_FILES * 4]:
        if len(out) >= MAX_SESSION_FILES:
            break
        stem = name[:-5] if name.endswith(".json") else ""
        if not stem.isdigit() or not stem.isascii():
            continue  # never opens *.key, messagingSock or anything else
        try:
            with guard.open_read(os.path.join(folder, name)) as fh:
                raw = fh.read(MAX_SESSION_FILE + 1)
        except (OSError, FsGuardError):
            continue
        if len(raw) > MAX_SESSION_FILE:
            continue
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        rec = _validate(data, int(stem))
        if rec is not None:
            out.append(rec)
    return out


def _num(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    return float(value)


def _validate(data, file_pid: int) -> Optional[dict]:
    if not isinstance(data, dict):
        return None
    pid = data.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid != file_pid or pid <= 0:
        return None
    sid = data.get("sessionId")
    if not safe_id(sid):
        return None
    cwd = data.get("cwd")
    cwd = cwd if isinstance(cwd, str) and "\x00" not in cwd and len(cwd) <= 4096 else ""
    started = _num(data.get("startedAt"))
    updated = _num(data.get("updatedAt"))
    status = data.get("status")
    return {
        "pid": pid, "sessionId": sid, "cwd": cwd,
        "startedAt": started / 1000.0 if started else None,
        "updatedAt": updated / 1000.0 if updated else None,
        "entrypoint": map_entrypoint(data.get("entrypoint")),
        "status": status if isinstance(status, str) else None,
        # Only a user or auto name is a real title; "derived" is a placeholder
        # "<folder>-<hex>" (WP-11 owner test), and a missing source is not trusted.
        "name": clean_title(data.get("name")) if data.get("nameSource") in NAME_SOURCES else "",
    }


def _transcript_index(projects: str) -> Dict[str, list]:
    """sessionId -> [(folder, mtime), ...] from `projects/*/*.jsonl` (scandir + stat only)."""
    index = {}
    try:
        folders = list(os.scandir(projects))
    except OSError:
        return index
    for folder in folders:
        try:
            if not folder.is_dir(follow_symlinks=False):
                continue
            entries = os.scandir(folder.path)
        except OSError:
            continue
        with entries:
            for e in entries:
                name = e.name
                if not name.endswith(".jsonl") or not safe_id(name[:-6]):
                    continue
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if (st.st_mode & 0o170000) != 0o100000:
                    continue
                index.setdefault(name[:-6], []).append((folder.name, st.st_mtime))
    return index


def _walk_session_dir(path: str):
    """(newest mtime, agent count) of a `<sessionId>/` folder, bounded, stat only.

    Agents = `subagents/agent-*.meta.json` and `subagents/workflows/<run>/agent-*.meta.json`.
    """
    newest, agents, seen = None, 0, 0
    if os.path.islink(path):
        return newest, agents   # never follow a planted link out of projects/ (AUD-02)
    stack = [(path, 0, ())]
    while stack and seen < WALK_MAX_ENTRIES:
        current, depth, parts = stack.pop()
        try:
            it = os.scandir(current)
        except OSError:
            continue
        with it:
            for e in it:
                seen += 1
                if seen > WALK_MAX_ENTRIES:
                    break
                try:
                    if e.is_dir(follow_symlinks=False):
                        if depth + 1 < WALK_MAX_DEPTH:
                            stack.append((e.path, depth + 1, parts + (e.name,)))
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if newest is None or st.st_mtime > newest:
                    newest = st.st_mtime
                name = e.name
                if name.startswith("agent-") and name.endswith(".meta.json") and parts[:1] == ("subagents",):
                    if len(parts) == 1 or (len(parts) == 3 and parts[1] == "workflows"):
                        agents += 1
    return newest, agents


def _pick_transcript(entries, cwd: str):
    if not entries:
        return None
    if cwd:
        want = project_folder(cwd)
        for folder, mtime in entries:
            if folder == want:
                return folder, mtime
    return max(entries, key=lambda x: x[1])


def scan(claude_dir: str, now: Optional[float] = None, ps=run_ps,
         other_tools: Iterable[str] = DEFAULT_OTHER_TOOLS,
         loop_min_age: int = LOOP_MIN_AGE, tool_max: int = TOOL_MAX_SECONDS,
         titles: Optional[TitleCache] = None) -> ScanResult:
    """One discovery pass. Never raises for bad input on disk or a failed `ps`.

    `titles` keeps title facts between scans (default: the module's cache, one
    per process; callers that scan under a lock share it safely)."""
    now = time.time() if now is None else now
    cache = _TITLES if titles is None else titles
    found = {}       # sid -> title
    seen_paths = set()
    guard = FsGuard(claude_dir)
    snap = ps()
    table = ProcTable(snap) if snap is not None else None
    records = _read_session_files(guard)
    projects = os.path.join(guard.root, "projects")
    index = _transcript_index(projects)

    folder_cwd = {}
    for rec in records:
        if rec["cwd"]:
            folder_cwd.setdefault(project_folder(rec["cwd"]), rec["cwd"])

    live_by_sid, dead_by_sid = {}, {}
    for rec in records:
        pid = rec["pid"]
        live = record_live(rec, table.get(pid), now) if table is not None else pid_exists(pid)
        target = live_by_sid if live else dead_by_sid
        target.setdefault(rec["sessionId"], rec)

    sessions = []
    claude_pids = set()
    for sid, rec in live_by_sid.items():
        s = _session_from(rec, sid, index.get(sid), projects, now, live=True)
        found[sid] = _title_of(cache, guard, rec, sid, index.get(sid), projects, s.project, seen_paths)
        if table is not None:
            s.rss_kb = table.tree_rss(rec["pid"])
            s.cpu = table.tree_cpu(rec["pid"])
            s.background_tasks = background_tasks(table, rec["pid"], loop_min_age, tool_max)
            claude_pids.add(rec["pid"])
            claude_pids.update(p.pid for p in table.descendants(rec["pid"]))
        sessions.append(s)

    cutoff = now - ENDED_WINDOW
    for sid, entries in index.items():
        if sid in live_by_sid:
            continue
        if max(m for _f, m in entries) < cutoff:
            continue
        rec = dead_by_sid.get(sid)
        if rec is None:
            folder = max(entries, key=lambda x: x[1])[0]
            rec = {"pid": 0, "sessionId": sid, "cwd": folder_cwd.get(folder, ""),
                   "startedAt": None, "updatedAt": None, "entrypoint": "unknown", "status": None,
                   "name": "", "_folder": folder}
        s = _session_from(rec, sid, entries, projects, now, live=False)
        found[sid] = _title_of(cache, guard, rec, sid, entries, projects, s.project, seen_paths)
        sessions.append(s)

    sessions.sort(key=lambda s: (not s.live, -(s.idle_since or 0), s.id))

    tools = []
    if table is not None:
        wanted = frozenset(n.strip().lower() for n in other_tools if n and n.strip())
        for p in sorted(table.procs.values(), key=lambda p: p.pid):
            if p.name not in wanted or p.pid in claude_pids:
                continue
            parent = table.get(p.ppid)
            if parent is not None and parent.name == p.name:
                continue  # show the top process of a tool once
            tools.append(OtherTool(p.name[:MAX_NAME], p.pid, table.tree_rss(p.pid),
                                   table.tree_cpu(p.pid), p.age))
    statuses = {sid: rec["status"] for sid, rec in live_by_sid.items()}
    cache.prune(seen_paths)
    root = guard.root
    cache.titles = {(root, sid): title for sid, title in found.items()}   # swapped whole
    return ScanResult(sessions, tools, table is not None, statuses, found)


def _title_of(cache: TitleCache, guard: FsGuard, rec: dict, sid: str, entries, projects: str,
              project: str, seen_paths: set) -> str:
    """Served title of one session (spec 4.3, ADR-015)."""
    custom = ai = ""
    picked = _pick_transcript(entries, rec["cwd"])
    if picked is not None:
        path = os.path.join(projects, picked[0], sid + ".jsonl")
        seen_paths.add(path)
        custom, ai = cache.sniff(guard, path)
    return pick_title(custom, rec.get("name", ""), ai, project)


def _session_from(rec: dict, sid: str, entries, projects: str, now: float, live: bool) -> Session:
    picked = _pick_transcript(entries, rec["cwd"])
    idle_since = rec["updatedAt"] if live else None
    agents = 0
    if picked is not None:
        folder, mtime = picked
        idle_since = mtime
        newest, agents = _walk_session_dir(os.path.join(projects, folder, sid))
        if newest is not None and newest > idle_since:
            idle_since = newest
    project = project_name(rec["cwd"]) or folder_tail(rec.get("_folder", ""))
    if not live:
        state = "ended"
    elif rec["status"] == "busy":
        state = "working"
    elif rec["status"] == "idle":
        state = "idle"
    else:
        state = "working" if idle_since is not None and now - idle_since < BUSY_WINDOW else "idle"
    return Session(id=sid, pid=rec["pid"], cwd=rec["cwd"], project=project,
                   entrypoint=rec["entrypoint"], state=state, started_at=rec["startedAt"],
                   live=live, idle_since=idle_since, rss_kb=None, cpu=0.0, agent_count=agents)


# --- served JSON (allow-list, spec 4.3 / 4.6) ----------------------------------

def session_api(s: Session, title: Optional[str] = None) -> dict:
    """Only the spec 4.3 card fields. `cwd` and CPU are not served. `title`
    falls back to the project name."""
    return {
        "id": s.id,
        "pid": (s.pid or None) if s.live else None,   # an ended session's pid may be reused
        "title": title or s.project,
        "project": s.project,
        "entrypoint": s.entrypoint,
        "state": s.state,
        "live": s.live,
        "startedAt": s.started_at,
        "idleSince": s.idle_since,
        "rssKB": s.rss_kb,
        "agentCount": s.agent_count,
        "backgroundTasks": [t.to_dict() for t in s.background_tasks],
    }


def api_payload(result: ScanResult) -> dict:
    return {
        "sessions": [session_api(s, result.titles.get(s.id)) for s in result.sessions],
        "otherTools": [t.to_dict() for t in result.other_tools],
        "ramKnown": result.ps_ok,
    }

