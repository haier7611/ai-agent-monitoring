"""In-memory data model (spec 5.2). Nothing here is ever written to disk.

Field names are snake_case in Python; `to_dict()` gives the camelCase names the
spec uses, which is what the HTTP API serves. Text-bearing fields hold short
summaries only (spec 5.3 "Never stored").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

# Allowed values (spec 4.3, 4.4, 5.2, 5.3).
ENTRYPOINTS = ("vscode", "cli", "desktop", "unknown")
SESSION_STATES = ("working", "idle", "ended")
AGENT_KINDS = ("main", "direct", "workflow", "nested")
AGENT_STATUSES = ("working", "quiet", "waiting", "done", "failed", "abandoned", "idle")  # idle: main only
MODEL_FAMILIES = ("opus", "sonnet", "haiku", "fable", "other", "unknown")
EDGE_KINDS = ("started", "message", "handover")
EDGE_SUMMARY_MAX = 120


def model_family(model) -> str:
    """Family of a model id or alias: "claude-opus-4-8" and "opus" both give "opus".

    Empty / "unknown" gives "unknown"; any other name (a future family) "other".
    """
    if not isinstance(model, str) or not model or model == "unknown":
        return "unknown"
    low = model.lower()
    for fam in ("opus", "sonnet", "haiku", "fable"):
        if fam in low:
            return fam
    return "other"


@dataclass
class BackgroundTask:
    name: str
    pid: int
    age_seconds: int = 0

    def to_dict(self) -> dict:
        return {"name": self.name, "pid": self.pid, "ageSeconds": self.age_seconds}


@dataclass
class Session:
    id: str
    pid: int
    cwd: str = ""
    project: str = ""
    entrypoint: str = "unknown"
    state: str = "ended"
    started_at: Optional[float] = None
    live: bool = False
    idle_since: Optional[float] = None
    rss_kb: Optional[int] = None  # None = unknown (ps failed)
    cpu: float = 0.0
    background_tasks: List[BackgroundTask] = field(default_factory=list)
    agent_count: int = 0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "pid": self.pid,
            "cwd": self.cwd,
            "project": self.project,
            "entrypoint": self.entrypoint,
            "state": self.state,
            "startedAt": self.started_at,
            "live": self.live,
            "idleSince": self.idle_since,
            "rssKB": self.rss_kb,
            "cpu": self.cpu,
            "backgroundTasks": [t.to_dict() for t in self.background_tasks],
            "agentCount": self.agent_count,
        }


@dataclass
class Tokens:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    def to_dict(self) -> dict:
        return {"in": self.input, "out": self.output,
                "cacheRead": self.cache_read, "cacheWrite": self.cache_write}


@dataclass
class Agent:
    id: str
    parent_id: Optional[str] = None
    kind: str = "direct"
    name: str = ""
    type: str = ""
    model: str = "unknown"
    family: str = "unknown"
    status: str = "working"
    phase: Optional[str] = None
    workflow_id: Optional[str] = None
    started_at: Optional[float] = None
    last_activity: Optional[float] = None
    ended_at: Optional[float] = None
    tokens: Tokens = field(default_factory=Tokens)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "parentId": self.parent_id,
            "kind": self.kind,
            "name": self.name,
            "type": self.type,
            "model": self.model,
            "family": self.family,
            "status": self.status,
            "phase": self.phase,
            "workflowId": self.workflow_id,
            "startedAt": self.started_at,
            "lastActivity": self.last_activity,
            "endedAt": self.ended_at,
            "tokens": self.tokens.to_dict(),
        }


@dataclass
class Workflow:
    id: str
    name: str = ""
    phases: List[str] = field(default_factory=list)
    agent_ids: List[str] = field(default_factory=list)
    done: int = 0
    total: int = 0

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "phases": list(self.phases),
                "agentIds": list(self.agent_ids), "done": self.done, "total": self.total}


@dataclass
class Edge:
    from_id: str
    to_id: str
    kind: str = "started"
    count: int = 1
    summary: str = ""

    def __post_init__(self):
        if len(self.summary) > EDGE_SUMMARY_MAX:
            self.summary = self.summary[:EDGE_SUMMARY_MAX]

    def to_dict(self) -> dict:
        return {"from": self.from_id, "to": self.to_id, "kind": self.kind,
                "count": self.count, "summary": self.summary}
