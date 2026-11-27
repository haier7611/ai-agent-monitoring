"""Model dataclasses serialise with the spec 5.2 field names."""

from __future__ import annotations

import unittest

import support  # noqa: F401
from ai_agent_monitoring import model as m


class ModelTests(unittest.TestCase):
    def test_session_fields(self):
        s = m.Session(id="s1", pid=1, background_tasks=[m.BackgroundTask("ping", 9, 60)])
        self.assertEqual(list(s.to_dict()), ["id", "pid", "cwd", "project", "entrypoint", "state", "startedAt",
                                             "live", "idleSince", "rssKB", "cpu", "backgroundTasks",
                                             "agentCount"])
        self.assertEqual(s.to_dict()["backgroundTasks"], [{"name": "ping", "pid": 9, "ageSeconds": 60}])

    def test_agent_fields_and_defaults(self):
        a = m.Agent(id="a1")
        d = a.to_dict()
        self.assertEqual(list(d), ["id", "parentId", "kind", "name", "type", "model", "family", "status", "phase",
                                   "workflowId", "startedAt", "lastActivity", "endedAt", "tokens"])
        self.assertEqual(d["tokens"], {"in": 0, "out": 0, "cacheRead": 0, "cacheWrite": 0})
        self.assertEqual(d["model"], "unknown")

    def test_workflow_and_edge(self):
        w = m.Workflow(id="wf_1", name="x", phases=["A", "B"], agent_ids=["a1"], done=0, total=1)
        self.assertEqual(list(w.to_dict()), ["id", "name", "phases", "agentIds", "done", "total"])
        e = m.Edge("a", "b", "message", summary="z" * 300)
        self.assertEqual(len(e.summary), m.EDGE_SUMMARY_MAX)
        self.assertEqual(list(e.to_dict()), ["from", "to", "kind", "count", "summary"])

    def test_mutable_defaults_are_not_shared(self):
        a, b = m.Session(id="1", pid=1), m.Session(id="2", pid=2)
        a.background_tasks.append(m.BackgroundTask("sleep", 3))
        self.assertEqual(b.background_tasks, [])
        x, y = m.Agent(id="x"), m.Agent(id="y")
        x.tokens.input = 5
        self.assertEqual(y.tokens.input, 0)

    def test_allowed_values(self):
        self.assertEqual(m.SESSION_STATES, ("working", "idle", "ended"))
        self.assertEqual(m.AGENT_STATUSES, ("working", "quiet", "waiting", "done", "failed", "abandoned", "idle"))
        self.assertEqual(m.MODEL_FAMILIES, ("opus", "sonnet", "haiku", "fable", "other", "unknown"))

    def test_model_family(self):
        for name, fam in (("claude-opus-5-5", "opus"), ("opus", "opus"), ("claude-opus-4-8", "opus"),
                          ("Sonnet", "sonnet"), ("claude-sonnet-5", "sonnet"), ("haiku", "haiku"),
                          ("claude-haiku-5-5", "haiku"), ("fable", "fable"), ("claude-fable-5-1", "fable"),
                          ("claude-lyric-7", "other"), ("gpt-x", "other"), ("unknown", "unknown"),
                          ("", "unknown"), (None, "unknown")):
            self.assertEqual(m.model_family(name), fam, name)
        self.assertEqual(m.AGENT_KINDS, ("main", "direct", "workflow", "nested"))
        self.assertEqual(m.EDGE_KINDS, ("started", "message", "handover"))


if __name__ == "__main__":
    unittest.main()
