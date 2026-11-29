"""Session titles (WP-11, ADR-015): priority rules, cleaning, bounded and
cached transcript tail reads, served in /api/sessions and as the graph's main
agent name. Synthetic titles only."""

from __future__ import annotations

import json
import os
import tempfile
import shutil
import unittest

import support
from ai_agent_monitoring import sessions as s
from ai_agent_monitoring.fsguard import FsGuard
from ai_agent_monitoring.graph import SessionGraph
from fixtures import make_fixtures as mf


def line(obj) -> bytes:
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")


def ai(text):
    return line({"type": "ai-title", "aiTitle": text, "sessionId": "x"})


def custom(text):
    return line({"type": "custom-title", "customTitle": text, "sessionId": "x"})


def filler(n: int) -> bytes:
    """n bytes of ordinary transcript-like lines."""
    one = line({"type": "user", "message": {"content": "Synthetic filler text " + "x" * 200}})
    out = one * (n // len(one) + 1)
    return out[:n - 1] + b"\n" if n else b""


def no_ps():
    return None


class CleanTitleTests(unittest.TestCase):
    def test_control_and_format_characters_removed(self):
        self.assertEqual(s.clean_title("Synthetic\x00\x07 one\x1b[31m"), "Synthetic one[31m")
        self.assertEqual(s.clean_title("Synthetic‮two​⁦"), "Synthetictwo")
        self.assertEqual(s.clean_title("Synthetic\x85\x9f three "), "Synthetic three")
        self.assertEqual(s.clean_title("  tabs\tand\nlines\r  "), "tabs and lines")

    def test_cut_to_60(self):
        got = s.clean_title("Synthetic " * 20)
        self.assertLessEqual(len(got), 60)
        self.assertEqual(len(s.clean_title("a" * 500)), 60)
        self.assertEqual(s.clean_title("é" * 61), "é" * 60)

    def test_not_a_string(self):
        for v in (None, 3, ["a"], {"a": 1}, True, "", "\x00\x01", "   "):
            self.assertEqual(s.clean_title(v), "")

    def test_priority(self):
        self.assertEqual(s.pick_title("C", "N", "A", "P"), "C")
        self.assertEqual(s.pick_title("", "N", "A", "P"), "N")
        self.assertEqual(s.pick_title("", "", "A", "P"), "A")
        self.assertEqual(s.pick_title("", "", "", "P"), "P")


class SniffTests(unittest.TestCase):
    def test_latest_of_each_wins(self):
        data = ai("Synthetic one") + custom("Synthetic renamed") + ai("Synthetic two")
        self.assertEqual(s.sniff_titles(data, False), ("Synthetic renamed", "Synthetic two"))
        data = custom("Synthetic first") + custom("Synthetic second")
        self.assertEqual(s.sniff_titles(data, False), ("Synthetic second", ""))

    def test_malformed_oversized_and_quoted_lines_skipped(self):
        big = line({"type": "ai-title", "aiTitle": "Synthetic " + "z" * 5000})
        quoted = line({"type": "user", "message": {"content": '{"type":"custom-title","customTitle":"No"}'}})
        nested = line({"type": "user", "x": {"type": "custom-title", "customTitle": "Nested"}})
        data = (ai("Synthetic kept") + big + b'{"type":"custom-title","customTitle":"broken\n'
                + quoted + nested + b'["type","ai-title"]\n' + line({"type": "ai-title", "aiTitle": 7})
                + line({"type": "custom-title", "customTitle": "\x00\x01"}))
        self.assertEqual(s.sniff_titles(data, False), ("", "Synthetic kept"))

    def test_partial_first_line_skipped(self):
        data = b'"aiTitle":"half"}\n' + ai("Synthetic whole")
        self.assertEqual(s.sniff_titles(data, True), ("", "Synthetic whole"))
        data = ai("Synthetic cut")[5:] + ai("Synthetic whole")
        self.assertEqual(s.sniff_titles(data, True), ("", "Synthetic whole"))


class TitleCacheTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="agentmon-titles-")
        self.guard = FsGuard(self.dir)
        self.path = os.path.join(self.guard.root, "t.jsonl")
        self.cache = s.TitleCache()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, data: bytes, mode="wb"):
        with open(self.path, mode) as fh:
            fh.write(data)

    def test_tail_read_is_bounded(self):
        self.write(ai("Synthetic too early") + filler(3 * 1024 * 1024) + ai("Synthetic at the end"))
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("", "Synthetic at the end"))
        self.assertEqual(self.cache.bytes_read, s.TITLE_TAIL)
        self.assertEqual(self.cache.opens, 1)

    def test_title_before_the_window_is_not_seen(self):
        self.write(custom("Synthetic early rename") + filler(200 * 1024))
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("", ""))

    def test_unchanged_file_not_opened(self):
        self.write(ai("Synthetic one"))
        self.cache.sniff(self.guard, self.path)
        before = (self.cache.opens, self.cache.bytes_read)
        for _ in range(3):
            self.assertEqual(self.cache.sniff(self.guard, self.path), ("", "Synthetic one"))
        self.assertEqual((self.cache.opens, self.cache.bytes_read), before)

    def test_growth_reads_only_new_bytes_and_keeps_old_titles(self):
        first = custom("Synthetic renamed") + filler(10 * 1024)
        self.write(first)
        self.cache.sniff(self.guard, self.path)
        read = self.cache.bytes_read
        extra = ai("Synthetic new ai title")
        self.write(extra, "ab")
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("Synthetic renamed", "Synthetic new ai title"))
        self.assertEqual(self.cache.bytes_read - read, len(extra))
        self.write(custom("Synthetic renamed again"), "ab")   # rename after an ai-title
        self.assertEqual(self.cache.sniff(self.guard, self.path),
                         ("Synthetic renamed again", "Synthetic new ai title"))

    def test_long_growth_rereads_only_the_window(self):
        self.write(custom("Synthetic renamed"))
        self.cache.sniff(self.guard, self.path)
        read = self.cache.bytes_read
        self.write(filler(1024 * 1024), "ab")
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("Synthetic renamed", ""))
        self.assertEqual(self.cache.bytes_read - read, s.TITLE_TAIL)

    def test_partial_last_line_read_again_once_finished(self):
        whole = ai("Synthetic finished later")
        self.write(filler(1000) + whole[:20])
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("", ""))
        self.write(whole[20:], "ab")
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("", "Synthetic finished later"))

    def test_window_inside_one_long_line_is_never_taken_for_a_line_start(self):
        """A read that began mid-line and saw no newline must not treat the next
        read's first bytes as a whole line (the fragment could look like a title)."""
        self.write(b"x" * (s.TITLE_TAIL + 10))
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("", ""))
        self.write(b'{"type":"ai-title","aiTitle":"Synthetic fragment"}\n' + ai("Synthetic real"), "ab")
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("", "Synthetic real"))

    def test_replaced_or_shrunk_file_starts_again(self):
        self.write(custom("Synthetic old rename") + filler(4000))
        self.cache.sniff(self.guard, self.path)
        os.remove(self.path)
        self.write(ai("Synthetic fresh file"))
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("", "Synthetic fresh file"))
        with open(self.path, "r+b") as fh:
            fh.truncate(0)
        self.write(b"")
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("", ""))

    def test_missing_symlink_and_folder(self):
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("", ""))
        other = os.path.join(self.guard.root, "real.jsonl")
        with open(other, "wb") as fh:
            fh.write(ai("Synthetic behind a link"))
        os.symlink(other, self.path)
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("", ""))
        os.remove(self.path)
        os.mkdir(self.path)
        self.assertEqual(self.cache.sniff(self.guard, self.path), ("", ""))
        self.assertEqual(self.cache.entries, {})

    def test_prune(self):
        self.write(ai("Synthetic one"))
        self.cache.sniff(self.guard, self.path)
        self.cache.prune(set())
        self.assertEqual(self.cache.entries, {})


class ScanTitleTests(unittest.TestCase):
    def setUp(self):
        self.fx = support.FixtureDir(huge_line_bytes=1024)
        self.root = self.fx.root
        self.cache = s.TitleCache()

    def tearDown(self):
        self.fx.remove()

    def sid(self, which):
        return self.fx.info["sessions"][which]["sessionId"]

    def scan(self):
        return s.scan(self.root, now=mf.DEFAULT_NOW, ps=no_ps, titles=self.cache)

    def titles(self):
        payload = s.api_payload(self.scan())
        return {x["id"]: x["title"] for x in payload["sessions"]}

    def session_file(self, pid):
        return os.path.join(self.root, "sessions", "%d.json" % pid)

    def edit_session_file(self, pid, **changes):
        path = self.session_file(pid)
        with open(path) as fh:
            data = json.load(fh)
        for k, v in changes.items():
            if v is None:
                data.pop(k, None)
            else:
                data[k] = v
        with open(path, "w") as fh:
            json.dump(data, fh)

    def test_priority_on_fixtures(self):
        got = self.titles()
        self.assertEqual(got[self.sid("small")], "Synthetic renamed session")   # custom beats a later ai-title
        self.assertEqual(got[self.sid("large")], "demo demo-large")             # auto name beats ai-title
        self.assertEqual(got[self.sid("dead")], "Synthetic title")              # derived placeholder skipped

    def test_name_source_rules(self):
        """Only nameSource user/auto names count; derived or missing fall through (owner test)."""
        sid = self.sid("large")
        for source, want in (("user", "Synthetic user name"), ("auto", "Synthetic user name"),
                             ("derived", "Synthetic large title"), (None, "Synthetic large title"),
                             ("other", "Synthetic large title"), (7, "Synthetic large title")):
            self.edit_session_file(mf.LARGE_PID, name="Synthetic user name", nameSource=source)
            self.assertEqual(self.titles()[sid], want, source)
        self.edit_session_file(mf.LARGE_PID, name="Synthetic user name", nameSource="user")
        self.assertEqual(self.titles()[self.sid("small")], "Synthetic renamed session")   # custom still wins
        # a derived placeholder never reaches the page
        self.assertNotIn("demo-ended-", " ".join(self.titles().values()))

    def test_fallbacks(self):
        self.edit_session_file(mf.LARGE_PID, name=None)
        self.edit_session_file(mf.DEAD_PID, name="\x00\x1b", nameSource="user")
        got = self.titles()
        self.assertEqual(got[self.sid("large")], "Synthetic large title")
        # dead: control-only name, the transcript's only ai-title is in its first lines
        self.assertEqual(got[self.sid("dead")], "Synthetic title")
        os.remove(self.session_file(mf.DEAD_PID))
        info = self.fx.info["sessions"]["dead"]
        path = os.path.join(self.root, "projects", info["project"], info["sessionId"] + ".jsonl")
        with open(path, "rb") as fh:
            data = fh.read()
        with open(path + ".new", "wb") as fh:     # replaced (new inode): read from the start
            fh.write(data.replace(b'"type":"ai-title"', b'"type":"no-title"'))
        os.replace(path + ".new", path)
        self.assertEqual(self.titles()[self.sid("dead")], "ended")   # project fallback (folder tail)

    def test_name_is_cleaned(self):
        self.edit_session_file(mf.LARGE_PID, name="Synthetic‮ " + "n" * 100, nameSource="user")
        got = self.titles()[self.sid("large")]
        self.assertEqual(len(got), 60)
        self.assertTrue(got.startswith("Synthetic n"))

    def test_second_scan_reads_nothing_new(self):
        self.scan()
        before = (self.cache.opens, self.cache.bytes_read)
        self.scan()
        self.assertEqual((self.cache.opens, self.cache.bytes_read), before)

    def test_graph_main_name_is_the_title(self):
        sid = self.sid("small")
        sg = SessionGraph(self.root, sid)
        sg.refresh()
        s._TITLES.titles = {}
        self.assertEqual(sg.to_dict(mf.DEFAULT_NOW, True)["agents"][0]["name"], "Main session")
        s.scan(self.root, now=mf.DEFAULT_NOW, ps=no_ps)      # the module cache, as the server uses
        self.assertEqual(sg.to_dict(mf.DEFAULT_NOW, True)["agents"][0]["name"], "Synthetic renamed session")
        other = SessionGraph(self.root, self.sid("large"))
        other.refresh()
        self.assertEqual(other.to_dict(mf.DEFAULT_NOW, True)["agents"][0]["name"], "demo demo-large")

    def test_titles_only_for_listed_sessions(self):
        res = self.scan()
        self.assertEqual(set(res.titles), {x.id for x in res.sessions})
        self.assertEqual(len(self.cache.entries), 3)


if __name__ == "__main__":
    unittest.main()
