"""fsguard: the only gate for opening files under the Claude folder."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

import support
from ai_agent_monitoring.fsguard import FsGuard, FsGuardError


class FsGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = support.FixtureDir(huge_line_bytes=2048)
        cls.root = cls.fx.root
        cls.guard = FsGuard(cls.root)
        small = cls.fx.info["sessions"]["small"]
        cls.transcript = os.path.join("projects", small["project"], small["sessionId"] + ".jsonl")
        cls.outside = tempfile.mkdtemp(prefix="agentmon-outside-")
        cls.outside_file = os.path.join(cls.outside, "secret.txt")
        with open(cls.outside_file, "w") as fh:
            fh.write("outside")

    @classmethod
    def tearDownClass(cls):
        cls.fx.remove()
        import shutil
        shutil.rmtree(cls.outside, ignore_errors=True)

    def p(self, rel):
        return os.path.join(self.root, rel)

    def assertRefused(self, path):
        self.assertFalse(self.guard.allowed(path), path)
        with self.assertRaises(FsGuardError):
            self.guard.check(path)
        with self.assertRaises(FsGuardError):
            self.guard.open_read(path)

    # --- allowed -------------------------------------------------------------

    def test_allows_session_json_relative_and_absolute(self):
        for path in ("sessions/41001.json", self.p("sessions/41001.json")):
            self.assertTrue(self.guard.allowed(path), path)
            with self.guard.open_read(path) as fh:
                self.assertIn(b'"sessionId"', fh.read())

    def test_allows_transcripts(self):
        with self.guard.open_read(self.transcript) as fh:
            self.assertTrue(fh.readline().startswith(b"{"))

    def test_allows_listing_sessions_folder_but_not_opening_it(self):
        self.assertTrue(self.guard.allowed("sessions"))
        with self.assertRaises(FsGuardError):
            self.guard.open_read("sessions")  # a directory, not a regular file

    def test_root_given_through_symlinked_path(self):
        # macOS temp dirs live under /var -> /private/var; both spellings must work.
        real_root = os.path.realpath(self.root)
        self.assertTrue(FsGuard(self.root).allowed(os.path.join(real_root, "sessions/41001.json")))
        self.assertTrue(FsGuard(self.root).allowed(self.p("sessions/41001.json")))
        self.assertEqual(FsGuard(self.root).root, real_root)

    # --- sessions folder -----------------------------------------------------

    def test_refuses_key_files_and_messaging_socket(self):
        for rel in ("sessions/41001.key", "sessions/messagingSock", "sessions/41002.key"):
            self.assertRefused(rel)
            self.assertRefused(self.p(rel))

    def test_refuses_case_variants(self):
        for rel in ("Sessions/41001.key", "SESSIONS/messagingsock", "sessions/41001.KEY",
                    "sessions/MessagingSock", "Sessions/notes.txt"):
            self.assertRefused(rel)

    def test_refuses_other_names_in_sessions(self):
        for rel in ("sessions/abc.json", "sessions/41001.json.bak", "sessions/.json",
                    "sessions/41001.jsonl", "sessions/sub/41001.json", "sessions/-1.json",
                    "sessions/4100 1.json", "sessions/١٢.json"):
            self.assertRefused(rel)

    def test_refuses_key_and_socket_names_anywhere(self):
        for rel in ("projects/x.key", "projects/messagingSock", "other/deep/a.KEY"):
            self.assertRefused(rel)

    # --- escapes -------------------------------------------------------------

    def test_refuses_dotdot_and_outside_paths(self):
        for path in ("../secret.txt", "projects/../../secret.txt", "sessions/../../x",
                     "/etc/passwd", self.outside_file, os.path.dirname(self.root),
                     "projects/../sessions/41001.key", "./sessions/./41001.key"):
            self.assertRefused(path)

    def test_refuses_bad_values(self):
        for bad in ("", "sessions/41001.json\x00", None, 5, b"sessions/41001.json"):
            self.assertFalse(self.guard.allowed(bad), repr(bad))

    # --- symlinks ------------------------------------------------------------

    def _link(self, target, rel):
        path = self.p(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.lexists(path):
            os.remove(path)
        os.symlink(target, path)
        self.addCleanup(os.remove, path)
        return path

    def test_refuses_symlink_to_outside_file(self):
        self._link(self.outside_file, "projects/link-out.jsonl")
        self.assertRefused("projects/link-out.jsonl")

    def test_refuses_symlinked_dir_to_outside(self):
        self._link(self.outside, "projects/dir-out")
        self.assertRefused("projects/dir-out/secret.txt")

    def test_refuses_symlink_to_key_file(self):
        self._link(self.p("sessions/41001.key"), "projects/innocent.jsonl")
        self.assertRefused("projects/innocent.jsonl")
        self._link(self.p("sessions/messagingSock"), "projects/innocent2.jsonl")
        self.assertRefused("projects/innocent2.jsonl")

    def test_refuses_session_json_name_pointing_at_key(self):
        self._link("41001.key", "sessions/49999.json")
        self.assertRefused("sessions/49999.json")

    def test_allows_symlink_inside_to_allowed_file(self):
        self._link(self.p(self.transcript), "projects/alias.jsonl")
        self.assertTrue(self.guard.allowed("projects/alias.jsonl"))
        with self.guard.open_read("projects/alias.jsonl") as fh:
            self.assertTrue(fh.read(1))

    def test_final_symlink_swapped_in_after_check_is_refused(self):
        link = self._link(self.outside_file, "projects/swapped.jsonl")
        with mock.patch.object(FsGuard, "check", return_value=link):
            with self.assertRaises(FsGuardError):
                self.guard.open_read("projects/swapped.jsonl")

    def test_file_replaced_after_check_is_refused(self):
        real_stat = os.stat
        path = self.p(self.transcript)

        def other_inode(p, *a, **k):
            st = real_stat(p, *a, **k)
            if p == os.path.realpath(path):
                return os.stat_result((st.st_mode, st.st_ino + 1) + tuple(st)[2:])
            return st

        with mock.patch("ai_agent_monitoring.fsguard.os.stat", side_effect=other_inode):
            with self.assertRaises(FsGuardError):
                self.guard.open_read(self.transcript)

    # --- special files -------------------------------------------------------

    def test_refuses_fifo_without_blocking(self):
        fifo = self.p("projects/pipe.jsonl")
        os.mkfifo(fifo)
        self.addCleanup(os.remove, fifo)
        with self.assertRaises(FsGuardError):
            self.guard.open_read("projects/pipe.jsonl")

    # --- canaries ------------------------------------------------------------

    def test_walking_everything_never_opens_canaries(self):
        opened = []
        real_open = os.open

        def spy(path, *a, **k):
            opened.append(str(path))
            return real_open(path, *a, **k)

        read_any = 0
        with mock.patch("ai_agent_monitoring.fsguard.os.open", side_effect=spy), \
                mock.patch("builtins.open", side_effect=AssertionError("builtins.open used")):
            for dirpath, _dirs, files in os.walk(self.root):
                for name in files:
                    path = os.path.join(dirpath, name)
                    if not self.guard.allowed(path):
                        continue
                    with self.guard.open_read(path) as fh:
                        data = fh.read()
                    read_any += 1
                    self.assertNotIn(self.fx.info["keyCanary"], data)
                    self.assertNotIn(self.fx.info["sockCanary"], data)
        self.assertGreater(read_any, 600)
        self.assertFalse([p for p in opened if p.endswith(".key") or p.endswith("messagingSock")])
        self.assertIn(os.path.realpath(self.p("sessions/41001.json")), opened)


if __name__ == "__main__":
    unittest.main()
