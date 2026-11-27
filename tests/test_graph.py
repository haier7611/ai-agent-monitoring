"""graph.py: linking, status rules (injected clock), model fallback, tokens,
edges, incremental reading, workflow scripts, and what is never kept."""

from __future__ import annotations

import builtins
import json
import os
import unittest
from unittest import mock

import support
from ai_agent_monitoring import graph as g
from ai_agent_monitoring import jsonl
from fixtures import make_fixtures as mf

NOW = mf.DEFAULT_NOW
TEXT_MARKERS = ("Synthetic message body", "Synthetic prompt", "Synthetic result", "Synthetic task",
                "step 0 ok", "Synthetic finding", "Synthetic progress note", "echo step", "xxxxxxxx",
                "/synthetic/", "/Users/dev")


def build(fx, which, live=True, now=NOW):
    sg = g.SessionGraph(fx.root, fx.info["sessions"][which]["sessionId"])
    sg.refresh()
    return sg, sg.to_dict(now, live)


def by_id(data):
    return {a["id"]: a for a in data["agents"]}


def session_dir(fx, which):
    s = fx.info["sessions"][which]
    return os.path.join(fx.root, "projects", s["project"], s["sessionId"])


def assistant_line(agent_id, mid, usage, model="claude-sonnet-5-5", content=None, ts="2026-11-01T00:00:00.000Z"):
    obj = {"parentUuid": None, "isSidechain": True, "agentId": agent_id,
           "message": {"model": model, "id": mid, "type": "message", "role": "assistant",
                       "content": content or [{"type": "text", "text": "t"}], "usage": usage},
           "type": "assistant", "uuid": "u", "timestamp": ts}
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode()


def usage(i, o, cr, cw):
    return {"input_tokens": i, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr,
            "output_tokens": o, "service_tier": "standard"}


class FixtureGraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = support.FixtureDir()
        cls.large_graph, cls.large = build(cls.fx, "large")
        cls.small_graph, cls.small = build(cls.fx, "small")

    @classmethod
    def tearDownClass(cls):
        cls.fx.remove()

    def expected(self, which):
        return self.fx.info["sessions"][which]["agents"]

    def test_all_agents_keyed_by_agent_id(self):
        got = by_id(self.large)
        self.assertEqual(set(got) - {"main"}, set(self.expected("large")))
        self.assertEqual(len(self.large["agents"]), 301)
        self.assertEqual(self.large["agents"][0]["kind"], "main")

    def test_linking_direct_workflow_nested(self):
        got = by_id(self.large)
        kinds = {}
        for aid, exp in self.expected("large").items():
            a = got[aid]
            kinds[a["kind"]] = kinds.get(a["kind"], 0) + 1
            self.assertEqual(a["kind"], exp["kind"], aid)
            if exp["kind"] == "direct":
                self.assertEqual(a["parentId"], "main")
            elif exp["kind"] == "nested":
                self.assertEqual(a["parentId"], exp["parent"])
                self.assertEqual(got[exp["parent"]]["kind"], "direct")
            else:
                self.assertEqual(a["parentId"], "main")          # launcher of the workflow
                self.assertEqual(a["workflowId"], exp["workflowId"])
                self.assertEqual(a["phase"], exp["phase"])
        self.assertEqual(kinds, {"direct": 20, "nested": 1, "workflow": 279})

    def test_nested_linked_by_tool_use_id_without_parent_agent_id(self):
        fx = support.FixtureDir(huge_line_bytes=1024)
        try:
            nid, info = [(k, v) for k, v in fx.info["sessions"]["large"]["agents"].items()
                         if v["kind"] == "nested"][0]
            meta_path = os.path.join(session_dir(fx, "large"), "subagents", "agent-%s.meta.json" % nid)
            with open(meta_path) as fh:
                meta = json.load(fh)
            del meta["parentAgentId"]
            with open(meta_path, "w") as fh:
                json.dump(meta, fh)
            _sg, data = build(fx, "large")
            self.assertEqual(by_id(data)[nid]["parentId"], info["parent"])
            self.assertEqual(by_id(data)[nid]["kind"], "nested")
            # and by parentAgentId alone (tool use id unknown)
            meta["parentAgentId"] = info["parent"]
            meta["toolUseId"] = "toolu_01unknown"
            with open(meta_path, "w") as fh:
                json.dump(meta, fh)
            _sg, data = build(fx, "large")
            self.assertEqual(by_id(data)[nid]["parentId"], info["parent"])
        finally:
            fx.remove()

    def test_statuses_follow_the_fixture(self):
        for which, data in (("large", self.large), ("small", self.small)):
            got = by_id(data)
            for aid, exp in self.expected(which).items():
                self.assertEqual(got[aid]["status"], exp["state"], (which, aid, exp))
        statuses = {a["status"] for a in self.large["agents"]}
        self.assertEqual(statuses, {"working", "quiet", "waiting", "done", "failed"})

    def test_abandoned_when_session_gone(self):
        _sg, dead = build(self.fx, "dead", live=False)
        got = [a for a in dead["agents"] if a["kind"] != "main"]
        self.assertEqual([a["status"] for a in got], ["abandoned"])
        self.assertEqual(dead["agents"][0]["status"], "done")
        data = self.large_graph.to_dict(NOW, False)
        for a in data["agents"][1:]:
            exp = self.expected("large")[a["id"]]["state"]
            self.assertEqual(a["status"], exp if exp in ("done", "failed") else "abandoned")

    def test_clock_moves_working_to_quiet(self):
        later = self.small_graph.to_dict(NOW + 3600, True)
        st = sorted(a["status"] for a in later["agents"][1:])
        self.assertEqual(st, ["done", "quiet", "quiet"])
        self.assertEqual(later["agents"][0]["status"], "idle")        # main idle, session live
        self.assertEqual(self.small["agents"][0]["status"], "working")

    def test_model_fallback(self):
        got = by_id(self.small)
        exp = self.expected("small")
        working = [aid for aid, e in exp.items() if e["state"] == "working"][0]
        self.assertEqual(got[working]["model"], "claude-haiku-5-5")      # no meta model: from the log
        done = [aid for aid, e in exp.items() if e["state"] == "done"][0]
        self.assertEqual(got[done]["model"], "claude-sonnet-5-5")        # meta model
        large = by_id(self.large)
        unknown = [a for a in large.values() if a["status"] == "waiting" and a["model"] == "unknown"]
        self.assertEqual(len(unknown), 1)   # no meta model, no log yet
        quiet = [aid for aid, e in exp.items() if e["state"] == "quiet"][0]
        self.assertEqual(got[quiet]["status"], "quiet")                  # meta without `finished`

    def test_inherit_model_falls_back(self):
        fx = support.FixtureDir(huge_line_bytes=1024)
        try:
            aid = [k for k, v in fx.info["sessions"]["small"]["agents"].items() if v["state"] == "done"][0]
            path = os.path.join(session_dir(fx, "small"), "subagents", "agent-%s.meta.json" % aid)
            with open(path) as fh:
                meta = json.load(fh)
            meta["model"] = "inherit"
            with open(path, "w") as fh:
                json.dump(meta, fh)
            _sg, data = build(fx, "small")
            self.assertEqual(by_id(data)[aid]["model"], "claude-sonnet-5-5")
        finally:
            fx.remove()

    def test_tokens_summed_from_usage(self):
        exp = self.expected("small")
        for aid in exp:
            path = os.path.join(session_dir(self.fx, "small"), "subagents", "agent-%s.jsonl" % aid)
            want = [0, 0, 0, 0]
            with open(path) as fh:
                for line in fh:
                    obj = json.loads(line)
                    if obj["type"] == "assistant":
                        u = obj["message"]["usage"]
                        for i, k in enumerate(("input_tokens", "output_tokens", "cache_read_input_tokens",
                                               "cache_creation_input_tokens")):
                            want[i] += u[k]
            t = by_id(self.small)[aid]["tokens"]
            self.assertEqual([t["in"], t["out"], t["cacheRead"], t["cacheWrite"]], want)
            self.assertGreater(want[2], 0)

    def test_edges(self):
        edges = self.large["edges"]
        started = [e for e in edges if e["kind"] == "started"]
        self.assertEqual(len(started), 300)
        self.assertEqual({(e["from"], e["to"]) for e in started},
                         {(a["parentId"], a["id"]) for a in self.large["agents"][1:]})
        handover = [e for e in edges if e["kind"] == "handover"]
        self.assertEqual(len(handover), sum(len(w["phases"]) - 1 for w in self.large["workflows"]))
        self.assertEqual(len(handover), 7)
        msgs = [e for e in self.small["edges"] if e["kind"] == "message"]
        self.assertEqual(sorted((e["from"] == "main", e["to"] == "main") for e in msgs),
                         [(False, True), (True, False)])
        for e in msgs:
            self.assertTrue(0 < len(e["summary"]) <= 120)
            self.assertEqual(e["count"], 1)

    def test_workflows(self):
        wfs = {w["name"]: w for w in self.large["workflows"]}
        self.assertEqual(sorted(wfs), ["audit-sweep", "docs-refresh", "quick-check"])
        self.assertEqual(wfs["audit-sweep"]["phases"], ["Scan", "Review", "Verify", "Report"])
        self.assertEqual((wfs["audit-sweep"]["done"], wfs["audit-sweep"]["total"]), (188, 200))
        self.assertEqual((wfs["quick-check"]["done"], wfs["quick-check"]["total"]), (6, 10))
        info = self.fx.info["sessions"]["large"]["workflows"]
        for w in self.large["workflows"]:
            self.assertEqual(w["agentIds"], info[w["id"]]["agents"])    # journal order

    def test_multi_mb_result_lines_mark_done(self):
        # The two ~3 MB result lines are in audit-sweep; those agents are done.
        self.assertEqual(sum(1 for a in self.large["agents"] if a["status"] == "done"
                             and a["kind"] == "workflow"), 263)

    def test_allow_listed_fields_and_no_text(self):
        data = self.large
        self.assertEqual(list(data), ["session", "live", "agents", "workflows", "edges"])
        for a in data["agents"]:
            self.assertEqual(list(a), ["id", "parentId", "kind", "name", "type", "model", "family", "status", "phase",
                                       "workflowId", "startedAt", "lastActivity", "endedAt", "tokens"])
        for w in data["workflows"]:
            self.assertEqual(list(w), ["id", "name", "phases", "agentIds", "done", "total"])
        for e in data["edges"]:
            self.assertEqual(list(e), ["from", "to", "kind", "count", "summary"])
        for which in ("large", "small"):
            text = json.dumps(self.large if which == "large" else self.small)
            for marker in TEXT_MARKERS:
                self.assertNotIn(marker, text, marker)

    def test_stable_order(self):
        ids = [a["id"] for a in self.large["agents"]]
        _sg, again = build(self.fx, "large")
        self.assertEqual([a["id"] for a in again["agents"]], ids)

    def test_unknown_or_bad_session(self):
        self.assertFalse(g.SessionGraph(self.fx.root, "no-such-session").locate())
        self.assertFalse(g.SessionGraph(self.fx.root, "../../etc").locate())
        self.assertFalse(g.SessionGraph(self.fx.root, "a" * 65).locate())


class IncrementalTests(unittest.TestCase):
    def setUp(self):
        self.fx = support.FixtureDir(huge_line_bytes=1024)
        self.sg, _ = build(self.fx, "small")
        self.agents = self.fx.info["sessions"]["small"]["agents"]
        self.aid = [k for k, v in self.agents.items() if v["state"] == "working"][0]
        self.log = os.path.join(session_dir(self.fx, "small"), "subagents", "agent-%s.jsonl" % self.aid)

    def tearDown(self):
        self.fx.remove()

    def tokens(self):
        return by_id(self.sg.to_dict(NOW, True))[self.aid]["tokens"]

    def test_second_refresh_reads_nothing(self):
        before = self.sg.bytes_read
        self.assertGreater(before, 0)
        self.assertFalse(self.sg.refresh())
        self.assertEqual(self.sg.bytes_read, before)

    def test_append_updates_and_reads_only_new_bytes(self):
        t0 = self.tokens()
        before = self.sg.bytes_read
        line = assistant_line(self.aid, "msg_new1", usage(1, 2, 3, 4), model="claude-fable-5-1")
        with open(self.log, "ab") as fh:
            fh.write(line)
        self.assertTrue(self.sg.refresh())
        self.assertEqual(self.sg.bytes_read - before, len(line))
        t1 = self.tokens()
        self.assertEqual((t1["in"], t1["out"], t1["cacheRead"], t1["cacheWrite"]),
                         (t0["in"] + 1, t0["out"] + 2, t0["cacheRead"] + 3, t0["cacheWrite"] + 4))
        self.assertEqual(by_id(self.sg.to_dict(NOW, True))[self.aid]["model"], "claude-fable-5-1")

    def test_same_message_id_counted_once(self):
        t0 = self.tokens()
        with open(self.log, "ab") as fh:
            fh.write(assistant_line(self.aid, "msg_dup", usage(10, 20, 30, 40)))
            fh.write(assistant_line(self.aid, "msg_dup", usage(10, 25, 30, 40)))   # second content block
        self.sg.refresh()
        t1 = self.tokens()
        self.assertEqual((t1["in"] - t0["in"], t1["out"] - t0["out"]), (10, 25))

    def test_huge_assistant_line_tokens_from_tail(self):
        t0 = self.tokens()
        big = [{"type": "tool_use", "id": "toolu_01big", "name": "Write",
                "input": {"content": "q" * (2 * 1024 * 1024)}}]
        with open(self.log, "ab") as fh:
            fh.write(assistant_line(self.aid, "msg_big", usage(5, 6, 7, 8), content=big))
        self.sg.refresh()
        t1 = self.tokens()
        self.assertEqual(t1["out"] - t0["out"], 6)
        self.assertEqual(t1["cacheWrite"] - t0["cacheWrite"], 8)

    def test_partial_last_line(self):
        t0 = self.tokens()
        line = assistant_line(self.aid, "msg_part", usage(100, 0, 0, 0))
        with open(self.log, "ab") as fh:
            fh.write(line[:40])
        self.sg.refresh()
        self.assertEqual(self.tokens()["in"], t0["in"])
        with open(self.log, "ab") as fh:
            fh.write(line[40:])
        self.sg.refresh()
        self.assertEqual(self.tokens()["in"], t0["in"] + 100)

    def test_truncated_and_replaced_files_reset(self):
        with open(self.log, "wb") as fh:
            fh.write(assistant_line(self.aid, "msg_only", usage(1, 1, 1, 1)))
        self.sg.refresh()
        self.assertEqual(self.tokens(), {"in": 1, "out": 1, "cacheRead": 1, "cacheWrite": 1})
        tmp = self.log + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(assistant_line(self.aid, "msg_a", usage(2, 2, 2, 2)))
            fh.write(assistant_line(self.aid, "msg_b", usage(2, 2, 2, 2)))
        os.replace(tmp, self.log)
        self.sg.refresh()
        self.assertEqual(self.tokens(), {"in": 4, "out": 4, "cacheRead": 4, "cacheWrite": 4})

    def test_new_agent_and_finish_appear(self):
        sub = os.path.join(session_dir(self.fx, "small"), "subagents")
        new_id = "a" + "f" * 16
        with open(os.path.join(sub, "agent-%s.meta.json" % new_id), "w") as fh:
            json.dump({"agentType": "Explore", "description": "Late helper", "toolUseId": "toolu_01late",
                       "spawnDepth": 1, "model": "haiku"}, fh)
        self.assertTrue(self.sg.refresh())
        data = self.sg.to_dict(NOW, True)
        self.assertEqual(data["agents"][-1]["id"], new_id)
        self.assertEqual(data["agents"][-1]["status"], "waiting")        # no log yet
        meta_path = os.path.join(sub, "agent-%s.meta.json" % self.aid)
        with open(meta_path) as fh:
            meta = json.load(fh)
        meta["finished"] = True
        with open(meta_path, "w") as fh:
            json.dump(meta, fh)
        os.utime(meta_path, (NOW + 5, NOW + 5))
        self.sg.refresh()
        self.assertEqual(by_id(self.sg.to_dict(NOW, True))[self.aid]["status"], "done")

    def test_only_guarded_opens(self):
        """Every file read under the Claude folder goes through fsguard."""
        fresh = g.SessionGraph(self.fx.root, self.fx.info["sessions"]["large"]["sessionId"])
        real_open = builtins.open
        root = os.path.realpath(self.fx.root)

        def no_direct_open(path, *a, **k):
            if isinstance(path, str) and os.path.realpath(path).startswith(root):
                raise AssertionError("direct open of " + path)
            return real_open(path, *a, **k)
        calls = []
        real_guarded = fresh.guard.open_read

        def spy(path):
            calls.append(os.path.basename(path))
            return real_guarded(path)
        fresh.guard.open_read = spy
        with mock.patch("builtins.open", no_direct_open):
            fresh.refresh()
        self.assertTrue(calls)
        self.assertFalse([c for c in calls if c.endswith(".key") or c == "messagingSock"])
        self.assertTrue(all(c.endswith((".jsonl", ".meta.json", ".js")) for c in calls))


class LogFactsUnitTests(unittest.TestCase):
    def test_notification_statuses(self):
        lf = g.LogFacts()
        for aid, st in (("a1", "completed"), ("a2", "failed"), ("a3", "killed"), ("a4", "stopped"),
                        ("a5", "running")):
            body = mf._notification(aid, "toolu_01x", st)
            lf.line(json.dumps({"type": "queue-operation", "operation": "enqueue",
                                "timestamp": "2026-11-01T00:00:00.000Z", "sessionId": "s",
                                "content": body}, separators=(",", ":")).encode())
        self.assertEqual(lf.notif, {"a1": "done", "a2": "failed", "a3": "stopped", "a4": "stopped"})

    def test_quoted_notification_in_other_text_is_ignored(self):
        lf = g.LogFacts()
        body = mf._notification("a9", "toolu_01x", "failed")
        lf.line(json.dumps({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_01y", "content": body}]}},
            separators=(",", ":")).encode())
        self.assertEqual(lf.notif, {})

    def test_long_notification_line_uses_head(self):
        lf = g.LogFacts()
        body = mf._notification("a7", "toolu_01x", "failed") + "r" * (400 * 1024)
        raw = json.dumps({"type": "queue-operation", "operation": "enqueue", "timestamp": "t",
                          "sessionId": "s", "content": body}, separators=(",", ":")).encode()
        lf.long_line(raw[:jsonl.HEAD], raw[-jsonl.TAIL:])
        self.assertEqual(lf.notif, {"a7": "failed"})

    def test_stopped_agent_is_abandoned_not_failed(self):
        fx = support.FixtureDir(huge_line_bytes=1024)
        try:
            info = fx.info["sessions"]["small"]
            aid, a = [(k, v) for k, v in info["agents"].items() if v["state"] == "quiet"][0]
            path = os.path.join(fx.root, "projects", info["project"], info["sessionId"] + ".jsonl")
            with open(path, "a") as fh:
                fh.write(json.dumps({"type": "queue-operation", "operation": "enqueue", "timestamp": "t",
                                     "sessionId": "s",
                                     "content": mf._notification(aid, a["toolUseId"], "killed")},
                                    separators=(",", ":")) + "\n")   # real lines are compact
            _sg, data = build(fx, "small")
            self.assertEqual(by_id(data)[aid]["status"], "abandoned")
            self.assertIsNotNone(by_id(data)[aid]["endedAt"])
        finally:
            fx.remove()

    def test_message_summary_capped_and_body_dropped(self):
        lf = g.LogFacts()
        content = [{"type": "tool_use", "id": "toolu_01m", "name": "SendMessage",
                    "input": {"to": "a" + "1" * 16, "summary": "s" * 500, "message": "SECRET BODY"}}]
        lf.line(assistant_line("x", "msg_m", usage(0, 0, 0, 0), content=content))
        self.assertEqual(lf.messages, {"a" + "1" * 16: [1, "s" * 120]})
        self.assertNotIn("SECRET", repr(lf.messages))
        for slot in g.LogFacts.__slots__:
            self.assertNotIn("SECRET", repr(getattr(lf, slot)))

    def test_bad_lines_are_ignored(self):
        lf = g.LogFacts()
        for raw in (b"not json", b'{"type":"assistant"', b'{"type":"tool_use","name":"Agent"} "type":"assistant"',
                    b"\xff\xfe", b"[]", b'{"message":{"content":"x"},"type":"assistant"}'):
            lf.line(raw)
            lf.long_line(raw, raw)
        self.assertEqual(lf.tokens, [0, 0, 0, 0])


class ScriptParseTests(unittest.TestCase):
    def test_real_shape(self):
        text = ("// header\nconst meta = {\n  name: 'audit-sweep',\n  description: 'Do: things, {braces}',\n"
                "  phases: [\n    { title: 'Scan', detail: 'name: \\'x\\'' },\n"
                "    { title: \"Review\", detail: `multi\nline ${x}` , model: 'opus'},\n"
                "    /* { title: 'Hidden' }, */\n    { title: 'Report', detail: '' },\n  ],\n};\n"
                "const other = { name: 'nope', phases: [{ title: 'Nope' }] };\n")
        self.assertEqual(g.parse_script_meta(text), ("audit-sweep", ["Scan", "Review", "Report"]))

    def test_missing_or_broken(self):
        self.assertEqual(g.parse_script_meta(""), ("", []))
        self.assertEqual(g.parse_script_meta("const x = 1;"), ("", []))
        self.assertEqual(g.parse_script_meta("const meta = { name: 'a', phases: [ { title: 'P1' "), ("a", ["P1"]))
        self.assertEqual(g.parse_script_meta("const meta = { phases: 'none', name: 'b' }"), ("b", []))

    def test_nested_title_keys_ignored(self):
        text = "const meta = { name: 'n', phases: [ { title: 'A', sub: { title: 'deep' } } ], title: 'top' };"
        self.assertEqual(g.parse_script_meta(text), ("n", ["A"]))

    def test_without_script_phases_follow_journal(self):
        fx = support.FixtureDir(huge_line_bytes=1024)
        try:
            scripts = os.path.join(session_dir(fx, "large"), "workflows", "scripts")
            for name in os.listdir(scripts):
                os.remove(os.path.join(scripts, name))
            _sg, data = build(fx, "large")
            wfs = {w["name"]: w for w in data["workflows"]}
            # name from the Workflow tool result, phases in order of first appearance
            self.assertEqual(wfs["audit-sweep"]["phases"], ["Scan", "Review", "Verify", "Report"])
            self.assertEqual(wfs["quick-check"]["phases"], ["Probe", "Confirm", "Wrap"])
        finally:
            fx.remove()


class SymlinkTests(unittest.TestCase):
    def test_symlinked_agent_log_and_session_dir_not_read(self):
        import shutil
        import tempfile

        fx = support.FixtureDir(huge_line_bytes=1024)
        outside = tempfile.mkdtemp(prefix="agentmon-outside-")
        try:
            secret = os.path.join(outside, "x.jsonl")
            with open(secret, "wb") as fh:
                fh.write(assistant_line("a" + "e" * 16, "msg_s", usage(9999, 0, 0, 0)))
            sub = os.path.join(session_dir(fx, "small"), "subagents")
            os.symlink(secret, os.path.join(sub, "agent-%s.jsonl" % ("a" + "e" * 16)))
            sg, data = build(fx, "small")
            got = by_id(data)["a" + "e" * 16]
            self.assertEqual(got["tokens"]["in"], 0)
            # a symlinked <sessionId> folder is not walked at all
            sdir = session_dir(fx, "small")
            moved = os.path.join(outside, "moved")
            shutil.move(sdir, moved)
            os.symlink(moved, sdir)
            sg2, data2 = build(fx, "small")
            self.assertEqual([a["kind"] for a in data2["agents"]], ["main"])
        finally:
            fx.remove()
            shutil.rmtree(outside, ignore_errors=True)


class MainStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = support.FixtureDir(huge_line_bytes=1024)
        cls.sg, _ = build(cls.fx, "small")
        cls.activity = cls.sg.main_reader.mtime       # transcript mtime = NOW - 30

    @classmethod
    def tearDownClass(cls):
        cls.fx.remove()

    def main(self, now, live, busy=None):
        return self.sg.to_dict(now, live, busy)["agents"][0]

    def test_live_working_from_transcript_activity(self):
        self.assertEqual(self.activity, NOW - 30)
        m = self.main(NOW, True)
        self.assertEqual((m["status"], m["lastActivity"], m["endedAt"]), ("working", NOW - 30, None))
        self.assertEqual(self.main(NOW + 89, True)["status"], "working")

    def test_live_idle(self):
        self.assertEqual(self.main(NOW + 600, True)["status"], "idle")
        self.assertEqual(self.main(NOW + 600, True, busy=False)["status"], "idle")
        self.assertEqual(self.main(NOW + 99999, True)["status"], "idle")   # never "quiet"

    def test_live_busy_flag_wins_over_old_transcript(self):
        self.assertEqual(self.main(NOW + 3600, True, busy=True)["status"], "working")

    def test_ended(self):
        m = self.main(NOW, False)
        self.assertEqual((m["status"], m["endedAt"]), ("done", NOW - 30))
        self.assertEqual(self.main(NOW, False, busy=True)["status"], "done")

    def test_main_activity_follows_appends(self):
        fx = support.FixtureDir(huge_line_bytes=1024)
        try:
            sg, data = build(fx, "small", now=NOW + 3600)
            self.assertEqual(data["agents"][0]["status"], "idle")
            info = fx.info["sessions"]["small"]
            path = os.path.join(fx.root, "projects", info["project"], info["sessionId"] + ".jsonl")
            with open(path, "ab") as fh:
                fh.write(b'{"type":"mode","mode":"default","sessionId":"s"}\n')
            os.utime(path, (NOW + 3590, NOW + 3590))
            sg.refresh()
            self.assertEqual(sg.to_dict(NOW + 3600, True)["agents"][0]["status"], "working")
        finally:
            fx.remove()


class ModelFamilyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = support.FixtureDir(huge_line_bytes=1024)
        _sg, cls.large = build(cls.fx, "large")

    @classmethod
    def tearDownClass(cls):
        cls.fx.remove()

    def test_every_agent_has_a_family(self):
        for a in self.large["agents"]:
            self.assertEqual(a["family"], g.model_family(a["model"]))
            self.assertIn(a["family"], ("opus", "sonnet", "haiku", "fable", "unknown"))
        self.assertEqual(self.large["agents"][0]["family"], "opus")

    def test_log_full_id_preferred_over_meta_alias(self):
        nested = [a for a in self.large["agents"] if a["kind"] == "nested"][0]
        self.assertEqual((nested["model"], nested["family"]), ("claude-haiku-5-5", "haiku"))   # meta says "haiku"

    def test_alias_only_and_unknown(self):
        fx = support.FixtureDir(huge_line_bytes=1024)
        try:
            sub = os.path.join(session_dir(fx, "small"), "subagents")
            for aid, model in (("a" + "1" * 16, "opus"), ("a" + "2" * 16, "claude-lyric-9"), ("a" + "3" * 16, None)):
                meta = {"agentType": "x", "description": "d", "toolUseId": "toolu_01" + aid, "spawnDepth": 1}
                if model:
                    meta["model"] = model
                with open(os.path.join(sub, "agent-%s.meta.json" % aid), "w") as fh:
                    json.dump(meta, fh)
            _sg, data = build(fx, "small")
            got = by_id(data)
            self.assertEqual((got["a" + "1" * 16]["model"], got["a" + "1" * 16]["family"]), ("opus", "opus"))
            self.assertEqual((got["a" + "2" * 16]["model"], got["a" + "2" * 16]["family"]),
                             ("claude-lyric-9", "other"))
            self.assertEqual((got["a" + "3" * 16]["model"], got["a" + "3" * 16]["family"]), ("unknown", "unknown"))
        finally:
            fx.remove()


class LongWorkflowResultTests(unittest.TestCase):
    def test_run_id_from_long_tool_result(self):
        """A Workflow tool_result over 256 KB still links the run to its launcher."""
        lf = g.LogFacts()
        lf.line(assistant_line("aP", "msg_w", usage(0, 0, 0, 0), content=[
            {"type": "tool_use", "id": "toolu_01wf", "name": "Workflow", "input": {"script": "x"}}]))
        line = json.dumps({"parentUuid": "p", "isSidechain": True, "type": "user", "message": {
            "role": "user", "content": [{"tool_use_id": "toolu_01wf", "type": "tool_result",
                                         "content": "r" * (400 * 1024)}]},
            "toolUseResult": {"status": "async_launched", "runId": "wf_0123abcd-123", "workflowName": "big-run"},
            "timestamp": "2026-11-01T00:00:00.000Z"}, separators=(",", ":")).encode()
        self.assertGreater(len(line), jsonl.MAX_LINE)
        lf.long_line(line[:jsonl.HEAD], line[-jsonl.TAIL:])
        self.assertEqual(lf.workflows, {"wf_0123abcd-123": "big-run"})


class SymlinkDirTests(unittest.TestCase):
    def test_symlinked_subagents_and_wf_dirs_not_followed(self):
        import shutil
        import tempfile

        fx = support.FixtureDir(huge_line_bytes=1024)
        outside = tempfile.mkdtemp(prefix="agentmon-outside-")
        try:
            sdir = session_dir(fx, "large")
            wfroot = os.path.join(sdir, "subagents", "workflows")
            run = sorted(os.listdir(wfroot))[0]
            n_run = len([f for f in os.listdir(os.path.join(wfroot, run)) if f.endswith(".meta.json")])
            shutil.move(os.path.join(wfroot, run), os.path.join(outside, run))
            os.symlink(os.path.join(outside, run), os.path.join(wfroot, run))
            _sg, data = build(fx, "large")
            self.assertNotIn(run, [w["id"] for w in data["workflows"]])
            self.assertEqual(len(data["agents"]), 301 - n_run)
            # the whole subagents folder as a link: nothing below it is listed
            shutil.move(os.path.join(sdir, "subagents"), os.path.join(outside, "subagents"))
            os.symlink(os.path.join(outside, "subagents"), os.path.join(sdir, "subagents"))
            _sg, data = build(fx, "large")
            self.assertEqual([a["kind"] for a in data["agents"]], ["main"])
            self.assertEqual(data["workflows"], [])
        finally:
            fx.remove()
            shutil.rmtree(outside, ignore_errors=True)

if __name__ == "__main__":
    unittest.main()
