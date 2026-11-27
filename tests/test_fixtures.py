"""Fixture generator: deterministic, and produces the shapes WP-01 lists."""

from __future__ import annotations

import glob
import json
import os
import unittest

import support
from fixtures import make_fixtures as mf

SESSION_KEYS = ["pid", "sessionId", "cwd", "startedAt", "procStart", "version", "peerProtocol",
                "peerFeatures", "kind", "entrypoint", "pidDomain", "asksForConvertedSkills",
                "messagingSocketPath", "name", "nameSource", "nameSince", "updatedAt", "status",
                "statusUpdatedAt"]


def snapshot(root):
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            path = os.path.join(dirpath, name)
            with open(path, "rb") as fh:
                out[os.path.relpath(path, root)] = (fh.read(), int(os.stat(path).st_mtime))
    return out


def lines(path):
    with open(path, "rb") as fh:
        return fh.read().splitlines()


class DeterminismTests(unittest.TestCase):
    def test_same_bytes_and_mtimes_twice(self):
        a, b = support.FixtureDir(), support.FixtureDir()
        try:
            sa, sb = snapshot(a.root), snapshot(b.root)
            self.assertEqual(sorted(sa), sorted(sb))
            for rel in sa:
                self.assertEqual(sa[rel], sb[rel], rel)
        finally:
            a.remove()
            b.remove()

    def test_now_moves_timestamps(self):
        a, b = support.FixtureDir(), support.FixtureDir(now=mf.DEFAULT_NOW + 3600)
        try:
            pa = os.path.join(a.root, "sessions/41001.json")
            pb = os.path.join(b.root, "sessions/41001.json")
            self.assertEqual(os.stat(pb).st_mtime - os.stat(pa).st_mtime, 3600)
        finally:
            a.remove()
            b.remove()


class ShapeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = support.FixtureDir()
        cls.root = cls.fx.root
        cls.info = cls.fx.info

    @classmethod
    def tearDownClass(cls):
        cls.fx.remove()

    def session_dir(self, which):
        s = self.info["sessions"][which]
        return os.path.join(self.root, "projects", s["project"], s["sessionId"])

    def test_sessions_folder(self):
        names = sorted(os.listdir(os.path.join(self.root, "sessions")))
        self.assertEqual(names, ["41001.json", "41001.key", "41002.json", "41002.key",
                                 "41003.json", "41003.key", "messagingSock"])
        for pid in (41001, 41002, 41003):
            with open(os.path.join(self.root, "sessions", "%d.json" % pid)) as fh:
                data = json.load(fh)
            self.assertEqual(list(data), SESSION_KEYS)
            self.assertEqual(data["pid"], pid)
            self.assertEqual(data["version"], mf.CLAUDE_CODE_VERSION)

    def test_canaries(self):
        for name in ("41001.key", "41002.key", "41003.key"):
            with open(os.path.join(self.root, "sessions", name), "rb") as fh:
                self.assertEqual(fh.read(), mf.KEY_CANARY)
        with open(os.path.join(self.root, "sessions", "messagingSock"), "rb") as fh:
            self.assertEqual(fh.read(), mf.SOCK_CANARY)

    def test_session_sizes(self):
        counts = {k: len(v["agents"]) for k, v in self.info["sessions"].items()}
        self.assertEqual(counts, {"small": 3, "large": 300, "dead": 1})
        large = self.session_dir("large")
        on_disk = glob.glob(os.path.join(large, "subagents", "agent-*.meta.json")) + \
            glob.glob(os.path.join(large, "subagents", "workflows", "wf_*", "agent-*.meta.json"))
        self.assertEqual(len(on_disk), 300)

    def test_main_transcripts_parse_except_truncated_tail(self):
        for which in ("small", "large", "dead"):
            s = self.info["sessions"][which]
            path = os.path.join(self.root, "projects", s["project"], s["sessionId"] + ".jsonl")
            raw = lines(path)
            body = raw[:-1] if which == "dead" else raw
            types = {json.loads(x)["type"] for x in body}
            self.assertTrue({"user", "assistant", "queue-operation", "ai-title"} <= types, which)
            if which == "dead":
                with self.assertRaises(ValueError):
                    json.loads(raw[-1])

    def test_direct_agents_link_by_tool_use_id(self):
        s = self.info["sessions"]["small"]
        path = os.path.join(self.root, "projects", s["project"], s["sessionId"] + ".jsonl")
        tool_uses, results, notes = {}, {}, []
        for x in lines(path):
            obj = json.loads(x)
            if obj["type"] == "queue-operation" and "<task-notification>" in obj.get("content", ""):
                notes.append(obj["content"])
            content = (obj.get("message") or {}).get("content")
            for c in content if isinstance(content, list) else []:
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    tool_uses[c["id"]] = c
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    results[c["tool_use_id"]] = obj.get("toolUseResult")
        agents = [c for c in tool_uses.values() if c["name"] == "Agent"]
        self.assertEqual(len(agents), 3)
        for c in agents:
            self.assertTrue({"description", "model", "prompt"} <= set(c["input"]))
        sends = [c for c in tool_uses.values() if c["name"] == "SendMessage"]
        self.assertEqual(len(sends), 1)
        self.assertTrue({"to", "summary"} <= set(sends[0]["input"]))
        for agent_id, a in s["agents"].items():
            with open(os.path.join(self.session_dir("small"), "subagents",
                                   "agent-%s.meta.json" % agent_id)) as fh:
                meta = json.load(fh)
            self.assertIn(meta["toolUseId"], tool_uses)
            tur = results[meta["toolUseId"]]   # every call returns at once (async) or at the end (sync)
            self.assertIn(tur["status"], ("async_launched", "completed"))
            self.assertEqual(tur["agentId"], agent_id)
            done = tur["status"] == "completed" or any(
                "<task-id>%s</task-id>" % agent_id in n and "<status>completed</status>" in n for n in notes)
            self.assertEqual(done, a["state"] == "done")

    def test_meta_variants(self):
        metas = []
        for path in glob.glob(os.path.join(self.root, "projects", "*", "*", "subagents", "**",
                                           "agent-*.meta.json"), recursive=True):
            with open(path) as fh:
                metas.append((path, json.load(fh)))
        direct = [m for p, m in metas if "/workflows/" not in p]
        wf = [m for p, m in metas if "/workflows/" in p]
        self.assertTrue(all("toolUseId" in m and "workflowPhase" not in m for m in direct))
        self.assertTrue(all("workflowPhase" in m and "toolUseId" not in m and "finished" not in m for m in wf))
        self.assertTrue(any("model" not in m for m in direct))
        self.assertTrue(any("finished" not in m for m in direct))
        self.assertTrue(any("model" not in m for m in wf))
        self.assertTrue(any(m.get("spawnDepth") == 2 for m in direct))

    def test_nested_agent_parent_log_holds_its_tool_use(self):
        large = self.info["sessions"]["large"]
        nested = [(k, v) for k, v in large["agents"].items() if v["kind"] == "nested"]
        self.assertEqual(len(nested), 1)
        _nid, info = nested[0]
        parent_log = os.path.join(self.session_dir("large"), "subagents", "agent-%s.jsonl" % info["parent"])
        with open(parent_log, "rb") as fh:
            self.assertIn(info["toolUseId"].encode(), fh.read())

    def test_agent_logs_carry_usage_and_model(self):
        logs = glob.glob(os.path.join(self.session_dir("large"), "subagents", "**", "agent-*.jsonl"),
                         recursive=True)
        self.assertEqual(len(logs), 297)   # 3 waiting workflow agents have no log yet
        found = 0
        for x in lines(logs[0]):
            obj = json.loads(x)
            if obj["type"] == "assistant":
                self.assertIn("usage", obj["message"])
                self.assertIn("model", obj["message"])
                self.assertIn("agentId", obj)
                found += 1
        self.assertGreater(found, 0)

    def test_failed_direct_agents(self):
        """One failed launch (is_error, string toolUseResult) and three failed
        task notifications (real shapes, Claude Code 2.1.312)."""
        s = self.info["sessions"]["large"]
        path = os.path.join(self.root, "projects", s["project"], s["sessionId"] + ".jsonl")
        errors, failed_notes, notif_users = 0, 0, 0
        for x in lines(path):
            obj = json.loads(x)
            if obj["type"] == "queue-operation":
                failed_notes += "<status>failed</status>" in obj.get("content", "")
            if (obj.get("origin") or {}).get("kind") == "task-notification":
                notif_users += 1
            content = (obj.get("message") or {}).get("content")
            for c in content if isinstance(content, list) else []:
                if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("is_error"):
                    errors += 1
                    self.assertIsInstance(obj["toolUseResult"], str)
        self.assertEqual(errors, 1)
        self.assertEqual(failed_notes, 3)
        self.assertEqual(notif_users, 11)   # 8 completed + 3 failed

    def test_workflows_journals_and_scripts(self):
        large = self.session_dir("large")
        wf_dirs = sorted(glob.glob(os.path.join(large, "subagents", "workflows", "wf_*")))
        self.assertEqual(len(wf_dirs), 3)
        huge = 0
        for d in wf_dirs:
            run_id = os.path.basename(d)
            types = set()
            for x in lines(os.path.join(d, "journal.jsonl")):
                if len(x) > 1024 * 1024:
                    huge += 1
                    self.assertTrue(x.startswith(b'{"type":"result","key":'))
                    continue
                obj = json.loads(x)
                types.add(obj["type"])
                if obj["type"] == "started":
                    self.assertEqual(sorted(obj), ["agentId", "key", "label", "phase", "type"])
            self.assertTrue({"launched", "started", "result"} <= types)
            scripts = glob.glob(os.path.join(large, "workflows", "scripts", "*-%s.js" % run_id))
            self.assertEqual(len(scripts), 1)
            with open(scripts[0]) as fh:
                text = fh.read()
            self.assertIn("const meta = {", text)
            self.assertIn("phases: [", text)
        self.assertEqual(huge, 2)

    def test_dead_session_is_old(self):
        s = self.info["sessions"]["dead"]
        path = os.path.join(self.root, "projects", s["project"], s["sessionId"] + ".jsonl")
        self.assertEqual(os.stat(path).st_mtime, mf.DEFAULT_NOW - 3 * 3600)

    def test_content_is_synthetic(self):
        for dirpath, _dirs, files in os.walk(self.root):
            for name in files:
                with open(os.path.join(dirpath, name), "rb") as fh:
                    data = fh.read()
                self.assertNotIn(b"@", data, name)
        for s in self.info["sessions"].values():
            self.assertTrue(s["cwd"].startswith("/Users/dev/projects/demo-"))


if __name__ == "__main__":
    unittest.main()
