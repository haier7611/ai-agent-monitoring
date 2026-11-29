"""sessions.py: live/ended/idle/RAM/background-task rules, malformed files,
stat-only scanning, other-tool cards, served allow-list."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import support
from ai_agent_monitoring import procs as p
from ai_agent_monitoring import sessions as s
from fixtures import make_fixtures as mf


def etime(age: int) -> str:
    d, rest = divmod(age, 86400)
    h, rest = divmod(rest, 3600)
    m, sec = divmod(rest, 60)
    return ("%d-%02d:%02d:%02d" % (d, h, m, sec)) if d else "%02d:%02d:%02d" % (h, m, sec)


def ps_stub(rows):
    """rows = (pid, ppid, rss_kb, age_s, comm) -> a `ps` replacement for scan()."""
    text = "".join("%6d %6d %8d %5.1f %12s %s\n" % (pid, ppid, rss, 0.5, etime(age), comm)
                   for pid, ppid, rss, age, comm in rows)
    return lambda: p.parse_ps(text)


def table(rows):
    return p.ProcTable(ps_stub(rows)())


THREE_H = 3 * 3600


def standard_rows(small_age=THREE_H):
    return [
        (1, 0, 9000, 90000, "/sbin/launchd"),
        (500, 1, 1000, 90000, "/Applications/Code Helper (Plugin)"),
        (mf.SMALL_PID, 500, 300000, small_age, "/Users/dev/.vscode/extensions/x/claude"),
        (50001, mf.SMALL_PID, 2000, 700, "/bin/zsh"),       # older than 10 min: background
        (50002, 50001, 800, 5, "/bin/sleep"),
        (50003, mf.SMALL_PID, 60000, 10000, "node"),        # MCP server: never a task
        (50004, 50003, 900, 900, "/bin/sleep"),
        (50005, mf.SMALL_PID, 1500, 30, "-zsh"),             # current tool shell
        (50006, 50005, 700, 90, "/sbin/ping"),              # loop older than 60 s: task
        (50007, 50005, 600, 10, "/bin/sleep"),              # too young
        (mf.LARGE_PID, 500, 500000, THREE_H, "claude"),
        (60001, 1, 7000, 4000, "/usr/local/bin/codex"),
        (60002, 60001, 3000, 3990, "/usr/local/bin/codex"),
        (60003, mf.LARGE_PID, 5000, 100, "gemini"),          # inside a Claude session: not a card
        (60004, 1, 4000, 50, "/opt/aider"),
    ]


def newest_mtime(*paths):
    best = 0
    for path in paths:
        if os.path.isfile(path):
            best = max(best, os.stat(path).st_mtime)
        for dirpath, _d, files in os.walk(path):
            for f in files:
                best = max(best, os.stat(os.path.join(dirpath, f)).st_mtime)
    return best


class RuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.now = time.time()
        cls.fx = support.FixtureDir(now=cls.now, huge_line_bytes=1024)
        cls.root = cls.fx.root
        cls.info = cls.fx.info

    @classmethod
    def tearDownClass(cls):
        cls.fx.remove()

    def scan(self, rows=None, **kw):
        return s.scan(self.root, now=self.now, ps=ps_stub(rows or standard_rows()), **kw)

    def by_id(self, result):
        return {x.id: x for x in result.sessions}

    def sid(self, which):
        return self.info["sessions"][which]["sessionId"]

    def test_live_and_ended(self):
        res = self.scan()
        got = self.by_id(res)
        self.assertTrue(res.ps_ok)
        small, large, dead = got[self.sid("small")], got[self.sid("large")], got[self.sid("dead")]
        self.assertTrue(small.live and large.live)
        self.assertFalse(dead.live)
        self.assertEqual((small.state, large.state, dead.state), ("working", "working", "ended"))
        self.assertEqual([x.live for x in res.sessions], [True, True, False])  # live first
        self.assertEqual(small.project, "demo-small")
        self.assertEqual(dead.pid, mf.DEAD_PID)

    def test_ram_is_tree_rss(self):
        got = self.by_id(self.scan())
        small = got[self.sid("small")]
        self.assertEqual(small.rss_kb, 300000 + 2000 + 800 + 60000 + 900 + 1500 + 700 + 600)
        self.assertEqual(got[self.sid("large")].rss_kb, 500000 + 5000)
        self.assertIsNone(got[self.sid("dead")].rss_kb)

    def test_background_tasks(self):
        small = self.by_id(self.scan())[self.sid("small")]
        self.assertEqual([(t.name, t.pid, t.age_seconds) for t in small.background_tasks],
                         [("sleep", 50001, 700), ("ping", 50006, 90)])

    def test_entrypoints(self):
        got = self.by_id(self.scan())
        self.assertEqual(got[self.sid("small")].entrypoint, "vscode")   # real value claude-vscode
        self.assertEqual(got[self.sid("large")].entrypoint, "cli")

    def test_agent_counts_from_meta_file_names(self):
        got = self.by_id(self.scan())
        self.assertEqual(got[self.sid("small")].agent_count, 3)
        self.assertEqual(got[self.sid("large")].agent_count, 300)
        self.assertEqual(got[self.sid("dead")].agent_count, 1)

    def test_idle_is_newest_mtime_of_transcript_and_subtree(self):
        got = self.by_id(self.scan())
        for which in ("small", "large", "dead"):
            info = self.info["sessions"][which]
            base = os.path.join(self.root, "projects", info["project"], info["sessionId"])
            self.assertEqual(got[info["sessionId"]].idle_since, newest_mtime(base + ".jsonl", base), which)

    def test_pid_reused_is_not_live(self):
        got = self.by_id(self.scan(standard_rows(small_age=60)))
        self.assertFalse(got[self.sid("small")].live)
        self.assertEqual(got[self.sid("small")].state, "ended")

    def test_pid_held_by_other_program_is_not_live(self):
        rows = [r if r[0] != mf.SMALL_PID else (r[0], r[1], r[2], r[3], "/usr/bin/vim") for r in standard_rows()]
        self.assertFalse(self.by_id(self.scan(rows))[self.sid("small")].live)

    def test_other_tools(self):
        res = self.scan()
        self.assertEqual([(t.name, t.pid, t.rss_kb) for t in res.other_tools],
                         [("codex", 60001, 10000), ("aider", 60004, 4000)])
        self.assertEqual(self.scan(other_tools=("aider",)).other_tools[0].name, "aider")
        self.assertEqual(len(self.scan(other_tools=("aider",)).other_tools), 1)
        self.assertEqual(self.scan(other_tools=()).other_tools, [])

    def test_ps_failure_lists_sessions_with_unknown_ram(self):
        res = s.scan(self.root, now=self.now, ps=lambda: None)
        self.assertFalse(res.ps_ok)
        self.assertEqual(len(res.sessions), 3)
        self.assertTrue(all(x.rss_kb is None and x.background_tasks == [] for x in res.sessions))
        self.assertEqual(res.other_tools, [])
        self.assertIs(s.api_payload(res)["ramKnown"], False)

    def test_real_ps_failure_and_timeout(self):
        broken = lambda: p.run_ps(["/nonexistent/ps"])  # noqa: E731
        slow = lambda: p.run_ps(["/bin/sleep", "5"], timeout=0.2)  # noqa: E731
        for ps in (broken, slow):
            res = s.scan(self.root, now=self.now, ps=ps)
            self.assertFalse(res.ps_ok)
            self.assertEqual(len(res.sessions), 3)

    def test_api_allow_list(self):
        payload = s.api_payload(self.scan())
        self.assertEqual(list(payload), ["sessions", "otherTools", "ramKnown"])
        for item in payload["sessions"]:
            self.assertEqual(list(item), ["id", "pid", "title", "project", "entrypoint", "state", "live",
                                          "startedAt", "idleSince", "rssKB", "agentCount", "backgroundTasks"])
            for t in item["backgroundTasks"]:
                self.assertEqual(list(t), ["name", "pid", "ageSeconds"])
        self.assertEqual(list(payload["otherTools"][0]), ["name", "pid", "rssKB", "cpu", "ageSeconds"])
        text = json.dumps(payload)
        self.assertNotIn("/Users/dev", text)       # cwd is not served
        # nothing from transcripts but the title (WP-11)
        self.assertEqual(text.count("Synthetic"), 2)
        self.assertIn('"title": "Synthetic renamed session"', text)
        self.assertIn('"title": "Synthetic title"', text)      # ended: derived name skipped


class EndedWindowTests(unittest.TestCase):
    def setUp(self):
        self.fx = support.FixtureDir(huge_line_bytes=1024)  # fixed now = DEFAULT_NOW
        self.root = self.fx.root

    def tearDown(self):
        self.fx.remove()

    def test_only_transcripts_within_24h(self):
        dead = self.fx.info["sessions"]["dead"]["sessionId"]
        res = s.scan(self.root, now=mf.DEFAULT_NOW, ps=ps_stub([]))
        self.assertEqual(len(res.sessions), 3)  # nothing live; all changed within 24 h
        res = s.scan(self.root, now=mf.DEFAULT_NOW + 3600 * 22, ps=ps_stub([]))
        self.assertEqual([x.id for x in res.sessions if x.id == dead], [])  # 3 h + 22 h > 24 h
        res = s.scan(self.root, now=mf.DEFAULT_NOW + 3600 * 25, ps=ps_stub([]))
        self.assertEqual(res.sessions, [])

    def test_ended_without_session_file(self):
        os.remove(os.path.join(self.root, "sessions", "%d.json" % mf.DEAD_PID))
        info = self.fx.info["sessions"]["dead"]
        res = s.scan(self.root, now=mf.DEFAULT_NOW, ps=ps_stub([]))
        got = {x.id: x for x in res.sessions}[info["sessionId"]]
        self.assertEqual(got.pid, 0)
        self.assertEqual(s.session_api(got)["pid"], None)
        self.assertEqual(got.project, "ended")  # cwd unknown: last part of the folder name (AUD-02)
        self.assertNotIn("Users", s.session_api(got)["project"])
        self.assertEqual(got.entrypoint, "unknown")

    def test_ended_session_serves_no_pid(self):
        """An ended session keeps its sessions/<pid>.json, but the pid may be reused (AUD-02)."""
        info = self.fx.info["sessions"]["dead"]
        res = s.scan(self.root, now=mf.DEFAULT_NOW, ps=ps_stub([]))
        got = {x.id: x for x in res.sessions}[info["sessionId"]]
        self.assertEqual((got.state, got.pid), ("ended", mf.DEAD_PID))
        self.assertIsNone(s.session_api(got)["pid"])
        self.assertEqual(s.session_api(got)["project"], "demo-ended")

    def test_symlinked_session_folder_not_walked(self):
        """A planted <sessionId> link is not followed by the idle walk (AUD-02)."""
        info = self.fx.info["sessions"]["small"]
        sdir = os.path.join(self.root, "projects", info["project"], info["sessionId"])
        outside = tempfile.mkdtemp(prefix="agentmon-outside-")
        try:
            moved = os.path.join(outside, "moved")
            shutil.move(sdir, moved)
            os.symlink(moved, sdir)
            future = mf.DEFAULT_NOW + 100
            for dirpath, _d, files in os.walk(moved):
                for f in files:
                    os.utime(os.path.join(dirpath, f), (future, future))
            res = s.scan(self.root, now=mf.DEFAULT_NOW, ps=ps_stub([]))
            got = {x.id: x for x in res.sessions}[info["sessionId"]]
            self.assertEqual(got.agent_count, 0)
            self.assertLess(got.idle_since, future)
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_folder_tail(self):
        self.assertEqual(s.folder_tail("-Users-dev-projects-demo-ended"), "ended")
        self.assertEqual(s.folder_tail(""), "")
        self.assertEqual(s.folder_tail("---"), "")

    def test_transcript_found_when_cwd_does_not_match_folder(self):
        path = os.path.join(self.root, "sessions", "%d.json" % mf.SMALL_PID)
        with open(path) as fh:
            data = json.load(fh)
        data["cwd"] = "/Users/dev/elsewhere"
        with open(path, "w") as fh:
            json.dump(data, fh)
        res = s.scan(self.root, now=mf.DEFAULT_NOW, ps=ps_stub([]))
        got = {x.id: x for x in res.sessions}[data["sessionId"]]
        self.assertEqual(got.agent_count, 3)
        self.assertEqual(got.project, "elsewhere")


class MalformedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="agentmon-test-")
        self.root = os.path.join(self.tmp, "claude")
        os.makedirs(os.path.join(self.root, "sessions"))
        os.makedirs(os.path.join(self.root, "projects"))
        self.now = time.time()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, name, data):
        mode = "wb" if isinstance(data, bytes) else "w"
        with open(os.path.join(self.root, "sessions", name), mode) as fh:
            fh.write(data)

    def good(self, pid, sid):
        return json.dumps({"pid": pid, "sessionId": sid, "cwd": "/Users/dev/projects/x",
                           "startedAt": int(self.now * 1000), "entrypoint": "claude-vscode", "status": "idle"})

    def test_bad_files_skipped(self):
        me = os.getpid()
        self.put("%d.json" % me, self.good(me, "good-session"))
        self.put("10.json", self.good(10, "s10")[:30])                       # truncated
        self.put("11.json", "[1, 2]")                                        # wrong type
        self.put("12.json", json.dumps({"pid": "12", "sessionId": "s12"}))  # pid as text
        self.put("13.json", json.dumps({"pid": True, "sessionId": "s13"}))  # pid as bool
        self.put("14.json", self.good(99, "s14"))                            # pid != file name
        self.put("15.json", json.dumps({"pid": 15, "sessionId": "../../etc"}))
        self.put("16.json", json.dumps({"pid": 16}))                         # missing sessionId
        self.put("17.json", b"\xff\xfe\x00bad")                              # not UTF-8
        self.put("18.json", "{" + " " * (70 * 1024) + "}")                  # too large
        self.put("19.json", json.dumps({"pid": 19, "sessionId": "s19", "cwd": 5, "startedAt": "x",
                                        "entrypoint": ["x"], "status": 3}))  # wrong types, kept
        self.put("abc.json", self.good(1, "sabc"))
        self.put("20.json.tmp", self.good(20, "s20"))
        self.put("21.key", "CANARY")
        os.mkdir(os.path.join(self.root, "sessions", "22.json"))            # a folder
        recs = s._read_session_files(s.FsGuard(self.root))
        self.assertEqual(sorted(r["sessionId"] for r in recs), ["good-session", "s19"])
        s19 = [r for r in recs if r["sessionId"] == "s19"][0]
        self.assertEqual((s19["cwd"], s19["startedAt"], s19["entrypoint"], s19["status"]),
                         ("", None, "unknown", None))
        res = s.scan(self.root, now=self.now, ps=lambda: None)  # liveness by os.kill
        live = {x.id: x for x in res.sessions if x.live}
        self.assertIn("good-session", live)  # s19's pid may happen to exist on this Mac
        self.assertEqual(live["good-session"].state, "idle")

    def test_missing_folders(self):
        shutil.rmtree(os.path.join(self.root, "sessions"))
        shutil.rmtree(os.path.join(self.root, "projects"))
        res = s.scan(self.root, now=self.now, ps=ps_stub([]))
        self.assertEqual(res.sessions, [])
        res = s.scan(os.path.join(self.tmp, "nope"), now=self.now, ps=ps_stub([]))
        self.assertEqual(res.sessions, [])


class UnitRuleTests(unittest.TestCase):
    def test_entrypoint_mapping(self):
        cases = {"claude-vscode": "vscode", "cli": "cli", "claude-desktop": "desktop", "CLI": "cli",
                 "vscode-insiders": "vscode", "sdk-ts": "unknown", "": "unknown", None: "unknown", 5: "unknown"}
        for value, want in cases.items():
            self.assertEqual(s.map_entrypoint(value), want, value)

    def test_project_folder_rule(self):
        self.assertEqual(s.project_folder("/Users/dev/projects/agent-watch"), "-Users-dev-projects-agent-watch")
        self.assertEqual(s.project_folder("/Users/dev/my.app/x_y z"), "-Users-dev-my-app-x-y-z")
        self.assertEqual(s.project_folder("/tmp/café"), "-tmp-caf-")

    def test_background_rule_edges(self):
        rows = [
            (100, 1, 1, 9000, "claude"),
            (101, 100, 1, 600, "bash"),          # exactly 10 min: task, no worker -> shell name
            (102, 100, 1, 599, "bash"),
            (103, 102, 1, 60, "tail"),           # exactly 60 s: task
            (104, 102, 1, 59, "watch"),
            (105, 102, 1, 3000, "python3"),      # not a loop name, shell younger than 10 min
            (106, 100, 1, 5000, "uvx"),          # MCP
            (107, 106, 1, 4000, "zsh"),
            (108, 107, 1, 3000, "sleep"),        # under MCP: ignored
            (109, 100, 1, 2000, "zsh"),
            (110, 109, 1, 1990, "zsh"),
            (111, 110, 1, 1500, "node"),
            (112, 110, 1, 1800, "npm"),          # oldest worker names the task
        ]
        tasks = s.background_tasks(table(rows), 100)
        self.assertEqual([(t.name, t.pid, t.age_seconds) for t in tasks],
                         [("npm", 109, 2000), ("bash", 101, 600), ("tail", 103, 60)])
        self.assertEqual(s.background_tasks(table(rows), 999), [])

    def test_task_list_capped(self):
        rows = [(100, 1, 1, 9000, "claude"), (101, 100, 1, 100, "zsh")]
        rows += [(200 + i, 101, 1, 90, "sleep") for i in range(80)]
        self.assertEqual(len(s.background_tasks(table(rows), 100)), s.MAX_TASKS)


class StatOnlyScaleTests(unittest.TestCase):
    """30 extra sessions with 256 MB sparse transcripts + the 300-agent session:
    the scan opens only sessions/<digits>.json and never a transcript."""

    @classmethod
    def setUpClass(cls):
        cls.now = time.time()
        cls.fx = support.FixtureDir(now=cls.now, huge_line_bytes=1024, extra_sessions=30,
                                    extra_transcript_bytes=256 * 1024 * 1024)

    @classmethod
    def tearDownClass(cls):
        cls.fx.remove()

    def test_only_session_json_and_title_tails_opened(self):
        """First scan: session files plus a bounded tail of each transcript (ADR-015).
        Second scan with nothing changed: session files only."""
        cache = s.TitleCache()
        first = self._opened(cache)
        sessions_dir = os.path.realpath(os.path.join(self.fx.root, "sessions"))
        projects = os.path.realpath(os.path.join(self.fx.root, "projects"))
        bad = [x for x in first
               if not (os.path.dirname(x) == sessions_dir and os.path.basename(x)[:-5].isdigit()
                       and x.endswith(".json"))
               and not (os.path.dirname(os.path.dirname(x)) == projects and x.endswith(".jsonl"))]
        self.assertEqual(bad, [])
        self.assertEqual(len(first), 33 + 33)
        self.assertLessEqual(cache.bytes_read, 33 * s.TITLE_TAIL)   # 30 transcripts are 256 MB each
        again = self._opened(cache)
        self.assertEqual(len(again), 33)
        self.assertTrue(all(x.endswith(".json") for x in again))

    def _opened(self, cache):
        opened = []
        real_os_open = os.open
        import builtins
        import io
        real_open = builtins.open

        def spy_os_open(path, *a, **k):
            opened.append(str(path))
            return real_os_open(path, *a, **k)

        def spy_open(path, *a, **k):
            if not isinstance(path, int):  # os.fdopen(fd) from fsguard passes the fd
                opened.append(str(path))
            return real_open(path, *a, **k)

        with mock.patch("os.open", side_effect=spy_os_open), \
                mock.patch("builtins.open", side_effect=spy_open), \
                mock.patch("io.open", side_effect=spy_open):
            res = s.scan(self.fx.root, now=self.now, ps=ps_stub(standard_rows()), titles=cache)
        self.assertEqual(len(res.sessions), 33)
        del io
        return opened

    def test_extra_sessions_listed_with_counts(self):
        res = s.scan(self.fx.root, now=self.now, ps=ps_stub([]))
        extra = [x for x in res.sessions if x.project.startswith("demo-extra-")]
        self.assertEqual(len(extra), 30)
        self.assertTrue(all(x.agent_count == 3 and x.state == "ended" for x in extra))


class RealProcessTests(unittest.TestCase):
    """Real `ps` with a spawned process named `claude` (a symlink to /bin/sh)
    and a `sleep` child under a shell."""

    def test_live_session_with_real_ps(self):
        tmp = tempfile.mkdtemp(prefix="agentmon-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        link = os.path.join(tmp, "claude")
        os.symlink("/bin/sh", link)
        root = os.path.join(tmp, "dot-claude")
        os.makedirs(os.path.join(root, "sessions"))
        proc = subprocess.Popen([link, "-c", "/bin/sh -c '/bin/sleep 30 & wait' & wait"],
                                start_new_session=True)

        def stop():
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait(5)
        self.addCleanup(stop)
        with open(os.path.join(root, "sessions", "%d.json" % proc.pid), "w") as fh:
            json.dump({"pid": proc.pid, "sessionId": "real-ps-session", "cwd": "/Users/dev/projects/rp",
                       "startedAt": int(time.time() * 1000), "entrypoint": "cli", "status": "busy"}, fh)
        res = None
        for _ in range(50):  # wait until the sleep child exists
            res = s.scan(root, loop_min_age=0)
            if res.sessions and res.sessions[0].background_tasks:
                break
            time.sleep(0.1)
        got = res.sessions[0]
        self.assertTrue(got.live)
        self.assertEqual(got.state, "working")
        self.assertGreater(got.rss_kb, 0)
        self.assertEqual([t.name for t in got.background_tasks], ["sleep"])
        stop()
        res = s.scan(root)
        self.assertEqual(res.sessions, [])  # gone, and no transcript: not listed


if __name__ == "__main__":
    unittest.main()
