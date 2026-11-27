"""procs.py: ps parsing, etime formats, process tree, ps failures."""

from __future__ import annotations

import os
import sys
import unittest

import support  # noqa: F401
from ai_agent_monitoring import procs as p


class EtimeTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(p.parse_etime("00:00"), 0)
        self.assertEqual(p.parse_etime("05:07"), 307)
        self.assertEqual(p.parse_etime("01:02:03"), 3723)
        self.assertEqual(p.parse_etime("2-03:04:05"), 2 * 86400 + 3 * 3600 + 4 * 60 + 5)
        self.assertEqual(p.parse_etime("  12:00 "), 720)
        self.assertEqual(p.parse_etime("123-00:00:01"), 123 * 86400 + 1)

    def test_bad_values(self):
        for bad in ("", "5", "1:2:3:4", "x-01:00", "-01:00", "61:00", "00:75", "aa:bb", "1-2", "01:00:"):
            self.assertIsNone(p.parse_etime(bad), bad)


PS_TEXT = """\
    1     0   9000   0.0 30-01:02:03 /sbin/launchd
  501     1 123456  12,5    01:00:00 /Applications/Visual Studio Code.app/Contents/Frameworks/Code Helper (Plugin).app/Contents/MacOS/Code Helper (Plugin)
 7001   501 400000   3.0       10:00 /Users/dev/.vscode/extensions/x/claude
 7002  7001   2000   0.0       09:59 -zsh
 7003  7002    800   0.1       00:05 /bin/sleep
garbage line
 7004  7001   abc   0.0       00:01 /bin/zsh
 7005  7001   100   0.0    bad-time /bin/zsh
 7006  7001   -10   0.0       00:01 /bin/zsh
"""


class ParseTests(unittest.TestCase):
    def test_parse_odd_widths_and_spaces(self):
        procs = p.parse_ps(PS_TEXT)
        self.assertEqual(sorted(procs), [1, 501, 7001, 7002, 7003])
        helper = procs[501]
        self.assertEqual(helper.name, "code helper (plugin)")
        self.assertEqual(helper.cpu, 12.5)  # decimal comma tolerated
        self.assertEqual(procs[1].age, 30 * 86400 + 3723)
        self.assertEqual(procs[7001].name, "claude")
        self.assertEqual(procs[7002].name, "zsh")  # login-shell dash dropped
        self.assertEqual(procs[7003].age, 5)

    def test_proc_name(self):
        self.assertEqual(p.proc_name("/usr/local/bin/Codex"), "codex")
        self.assertEqual(p.proc_name("-bash"), "bash")
        self.assertEqual(p.proc_name("node"), "node")

    def test_tree(self):
        t = p.ProcTable(p.parse_ps(PS_TEXT))
        self.assertEqual(sorted(x.pid for x in t.descendants(7001)), [7002, 7003])
        self.assertEqual(t.tree_rss(7001), 400000 + 2000 + 800)
        self.assertEqual(t.tree_cpu(7001), 3.1)
        self.assertIsNone(t.tree_rss(99999))
        self.assertEqual(t.tree_cpu(99999), 0.0)

    def test_tree_cycle_safe(self):
        procs = p.parse_ps("  5  6  10 0.0 00:01 a\n  6  5  20 0.0 00:01 b\n  7  7  1 0.0 00:01 c\n")
        t = p.ProcTable(procs)
        self.assertEqual([x.pid for x in t.descendants(5)], [6])
        self.assertEqual(t.tree_rss(5), 30)
        self.assertEqual(t.descendants(7), [])


class RunPsTests(unittest.TestCase):
    def test_real_ps_sees_this_process(self):
        procs = p.run_ps()
        self.assertIsNotNone(procs)
        me = procs[os.getpid()]
        self.assertGreater(me.rss_kb, 0)
        self.assertEqual(me.ppid, os.getppid())

    def test_argv_is_a_list_with_full_path(self):
        self.assertTrue(os.path.isabs(p.PS_ARGV[0]))
        self.assertEqual(p.PS_ARGV[1:], ("-axo", "pid=,ppid=,rss=,%cpu=,etime=,comm="))

    def test_missing_binary(self):
        self.assertIsNone(p.run_ps(["/nonexistent/ps-binary"]))

    def test_non_zero_exit(self):
        self.assertIsNone(p.run_ps(["/bin/sh", "-c", "exit 3"]))

    def test_empty_output(self):
        self.assertIsNone(p.run_ps(["/usr/bin/true"]))

    def test_timeout_kills_child(self):
        self.assertIsNone(p.run_ps([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.3))


if __name__ == "__main__":
    unittest.main()
