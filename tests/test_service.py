"""Service mode (WP-09): saved token store, `--service` on a fixed port, `/api/health`,
`agentmon url` / `agentmon open`. Every test uses a temporary token file
(`--token-file`) and a test port; only one integration test binds 7311 itself, and
it skips if the port is busy. Never touches the real Application Support folder."""

from __future__ import annotations

import http.client
import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import support
from ai_agent_monitoring import cli, procs, tokenstore
from ai_agent_monitoring import server as srv

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{22,128}$")


def free_port() -> int:
    base, held = support.free_port_block(1)
    for s in held:
        s.close()
    return base


def http_get(port, path, token=None, timeout=5):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        headers = {"X-Token": token} if token else {}
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


class TempDir:
    def __init__(self):
        self.path = tempfile.mkdtemp(prefix="agentmon-svc-")   # 0700
        self.token_file = os.path.join(self.path, "store", "token")

    def remove(self):
        import shutil

        shutil.rmtree(self.path, ignore_errors=True)


# --- token store -----------------------------------------------------------


class TokenStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TempDir()
        self.addCleanup(self.tmp.remove)
        self.path = self.tmp.token_file

    def mode(self, p):
        return stat.S_IMODE(os.lstat(p).st_mode)

    def test_creates_folder_0700_and_file_0600(self):
        token = tokenstore.load_or_create(self.path)
        self.assertRegex(token, TOKEN_RE)
        self.assertGreaterEqual(len(token), 22)
        self.assertEqual(self.mode(os.path.dirname(self.path)), 0o700)
        self.assertEqual(self.mode(self.path), 0o600)
        with open(self.path) as fh:
            self.assertEqual(fh.read().strip(), token)
        # no temp files left behind
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["token"])

    def test_creates_nested_missing_folders(self):
        path = os.path.join(self.tmp.path, "a", "b", "token")
        tokenstore.load_or_create(path)
        self.assertEqual(self.mode(os.path.dirname(path)), 0o700)

    def test_stable_across_calls(self):
        first = tokenstore.load_or_create(self.path)
        self.assertEqual(tokenstore.load_or_create(self.path), first)

    def test_umask_does_not_loosen_modes(self):
        old = os.umask(0)
        try:
            tokenstore.load_or_create(self.path)
        finally:
            os.umask(old)
        self.assertEqual(self.mode(self.path), 0o600)
        self.assertEqual(self.mode(os.path.dirname(self.path)), 0o700)

    def test_default_path(self):
        self.assertTrue(tokenstore.default_path().endswith(
            "/Library/Application Support/AI Agent Monitoring/token"))
        self.assertEqual(cli.service_url("x" * 22), "http://127.0.0.1:7311/?t=" + "x" * 22)

    def _write(self, content, mode=0o600):
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        with open(self.path, "w") as fh:
            fh.write(content)
        os.chmod(self.path, mode)

    def assertRefused(self, fragment, secret=None):
        with self.assertRaises(tokenstore.TokenFileError) as cm:
            tokenstore.load_or_create(self.path)
        self.assertIn(fragment, str(cm.exception))
        if secret:
            self.assertNotIn(secret, str(cm.exception))

    def test_refuses_group_or_world_readable_file_and_keeps_it(self):
        good = "A" * 30
        for mode in (0o640, 0o604, 0o660, 0o606, 0o644):
            self._write(good, mode)
            self.assertRefused("group or others", good)
            with open(self.path) as fh:
                self.assertEqual(fh.read(), good)      # never repaired or overwritten
            self.assertEqual(self.mode(self.path), mode)

    def test_refuses_symlinked_file(self):
        target = os.path.join(self.tmp.path, "real")
        with open(target, "w") as fh:
            fh.write("B" * 30)
        os.chmod(target, 0o600)
        os.makedirs(os.path.dirname(self.path), mode=0o700)
        os.symlink(target, self.path)
        self.assertRefused("symlink", "B" * 30)

    def test_refuses_dangling_symlink_without_creating_target(self):
        target = os.path.join(self.tmp.path, "elsewhere")
        os.makedirs(os.path.dirname(self.path), mode=0o700)
        os.symlink(target, self.path)
        with self.assertRaises(tokenstore.TokenFileError):
            tokenstore.load_or_create(self.path)
        self.assertFalse(os.path.exists(target))

    def test_refuses_symlinked_folder(self):
        real = os.path.join(self.tmp.path, "realdir")
        os.mkdir(real, 0o700)
        os.symlink(real, os.path.dirname(self.path))
        self.assertRefused("symlink")

    def test_refuses_group_writable_folder(self):
        folder = os.path.dirname(self.path)
        os.mkdir(folder)
        os.chmod(folder, 0o770)
        self.assertRefused("writable by group or others")
        self.assertFalse(os.path.exists(self.path))

    def test_refuses_non_regular_file(self):
        os.makedirs(self.path, mode=0o700)    # a folder where the file should be
        self.assertRefused("not a regular file")

    def test_refuses_bad_content_without_quoting_it(self):
        for content in ("short", "has space in it 1234567890", "x" * 200, "\xe9" * 30, ""):
            self._write(content)
            self.assertRefused("not a valid access code", content or None)
            with open(self.path) as fh:
                self.assertEqual(fh.read(), content)

    def test_race_keeps_the_other_writers_token(self):
        other = "C" * 22

        def make():
            # Another start creates the file between our read and our link.
            with open(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as fh:
                fh.write(other)
            return "D" * 22
        self.assertEqual(tokenstore.load_or_create(self.path, make_token=make), other)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["token"])

    def test_valid_token(self):
        self.assertTrue(tokenstore.valid_token(srv.new_token()))
        for bad in (None, 5, "a" * 21, "a" * 129, "a" * 21 + "=", "a" * 21 + "/"):
            self.assertFalse(tokenstore.valid_token(bad), repr(bad))


# --- /api/health -------------------------------------------------------------


class HealthEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ps_calls = []
        cls.server = srv.create_server(port=0, claude_dir="/nonexistent-test-dir",
                                       ps_runner=lambda: cls.ps_calls.append(1))
        cls.port, cls.token = cls.server.port, cls.server.token
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05})
        cls.thread.daemon = True
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(5)

    def setUp(self):
        self.server._health_rss = None

    def test_health_body_and_no_scan(self):
        from ai_agent_monitoring import __version__

        with mock.patch("ai_agent_monitoring.sessions.scan", side_effect=AssertionError("scan")):
            status, body = http_get(self.port, "/api/health", self.token)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(set(data), {"ok", "app", "version", "rssKB"})
        self.assertIs(data["ok"], True)
        self.assertEqual(data["app"], "ai-agent-monitoring")
        self.assertEqual(data["version"], __version__)
        self.assertIsInstance(data["rssKB"], int)
        self.assertGreater(data["rssKB"], 1000)
        self.assertEqual(self.ps_calls, [])        # the full ps scan never ran

    def test_health_needs_token_and_host(self):
        self.assertEqual(http_get(self.port, "/api/health")[0], 403)
        self.assertEqual(http_get(self.port, "/api/health", "wrong" + self.token)[0], 403)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("GET", "/api/health", skip_host=True)
            conn.putheader("Host", "evil.com:%d" % self.port)
            conn.putheader("X-Token", self.token)
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 403)
        finally:
            conn.close()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", "/api/health", headers={"X-Token": self.token})
            self.assertEqual(conn.getresponse().status, 405)
        finally:
            conn.close()

    def test_rss_reading_is_cached(self):
        with mock.patch.object(procs, "own_rss_kb", return_value=4321) as own:
            bodies = [self.server.health_body() for _ in range(5)]
        self.assertEqual(own.call_count, 1)
        self.assertEqual(json.loads(bodies[-1])["rssKB"], 4321)

    def test_rss_falls_back_when_ps_fails(self):
        with mock.patch.object(procs, "own_rss_kb", return_value=None):
            data = json.loads(self.server.health_body())
        self.assertGreater(data["rssKB"], 1000)

    def test_health_failure_is_500_without_details(self):
        with mock.patch.object(self.server, "health_body", side_effect=RuntimeError("secret detail")):
            status, body = http_get(self.port, "/api/health", self.token)
        self.assertEqual(status, 500)
        self.assertEqual(json.loads(body)["error"], "health_failed")
        self.assertNotIn(b"secret", body)

    def test_own_rss_kb(self):
        self.assertGreater(procs.own_rss_kb() or 0, 1000)
        self.assertIsNone(procs.own_rss_kb(pid=2 ** 30))


# --- the service process -----------------------------------------------------

SERVICE_LINE = "AI Agent Monitoring service on http://127.0.0.1:%d (link: agentmon url)\n"


class Service:
    """`python -m ai_agent_monitoring --service` on a test port with a temp token file."""

    def __init__(self, port, token_file, fixture_root, *extra):
        cmd = [sys.executable, "-m", "ai_agent_monitoring", "--service", "--token-file", token_file,
               "--claude-dir", fixture_root]
        if port is not None:
            cmd += ["--port", str(port)]
        cmd += list(extra)
        self.proc = subprocess.Popen(cmd, cwd=support.REPO_ROOT, env=support.child_env(),
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.first_line = self.proc.stdout.readline().decode("utf-8")

    def stop(self, sig=signal.SIGTERM):
        """(exit code, rest of stdout, stderr, seconds to exit after the signal)."""
        start = time.monotonic()
        try:
            if self.proc.poll() is None:
                self.proc.send_signal(sig)
            out, err = self.proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            out, err = self.proc.communicate()
        return (self.proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"),
                time.monotonic() - start)


def run_cli(*args, timeout=20):
    r = subprocess.run([sys.executable, "-m", "ai_agent_monitoring"] + list(args), cwd=support.REPO_ROOT,
                       env=support.child_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=timeout)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


class ServiceProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = support.FixtureDir(huge_line_bytes=1024)

    @classmethod
    def tearDownClass(cls):
        cls.fixture.remove()

    def setUp(self):
        self.tmp = TempDir()
        self.addCleanup(self.tmp.remove)
        self.port = free_port()

    def start(self, *extra, port="default"):
        s = Service(self.port if port == "default" else port, self.tmp.token_file, self.fixture.root, *extra)
        self.addCleanup(lambda: s.proc.poll() is None and s.stop())
        return s

    def token(self):
        with open(self.tmp.token_file) as fh:
            return fh.read().strip()

    def test_line_health_and_clean_sigterm(self):
        s = self.start()
        self.assertEqual(s.first_line, SERVICE_LINE % self.port)
        token = self.token()
        self.assertNotIn(token, s.first_line)
        self.assertEqual(stat.S_IMODE(os.stat(self.tmp.token_file).st_mode), 0o600)
        status, body = http_get(self.port, "/api/health", token)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["app"], "ai-agent-monitoring")
        self.assertEqual(http_get(self.port, "/api/sessions", token)[0], 200)
        self.assertEqual(http_get(self.port, "/api/sessions")[0], 403)
        code, out, err, secs = s.stop()
        self.assertEqual((code, out, err), (0, "", ""))
        self.assertLess(secs, 2.0)

    def test_exit_with_parent_stops_on_stdin_eof(self):
        cmd = [sys.executable, "-m", "ai_agent_monitoring", "--service", "--exit-with-parent",
               "--token-file", self.tmp.token_file, "--claude-dir", self.fixture.root, "--port", str(self.port)]
        proc = subprocess.Popen(cmd, cwd=support.REPO_ROOT, env=support.child_env(), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.assertEqual(proc.stdout.readline().decode("utf-8"), SERVICE_LINE % self.port)
        self.assertEqual(http_get(self.port, "/api/health", self.token())[0], 200)
        start = time.monotonic()
        proc.stdin.close()          # what a crashed parent does
        code = proc.wait(timeout=10)
        secs = time.monotonic() - start
        err = proc.stderr.read()
        proc.stdout.close()
        proc.stderr.close()
        self.assertEqual((code, err), (0, b""))
        self.assertLess(secs, 2.0)

    def test_sigterm_with_open_stream_stops_within_2s(self):
        s = self.start()
        token = self.token()
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            sock.sendall(("GET /api/stream?t=%s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n"
                          % (token, self.port)).encode())
            self.assertIn(b"200 OK", sock.recv(4096))
            code, out, err, secs = s.stop()
        finally:
            sock.close()
        self.assertEqual((code, err), (0, ""))
        self.assertLess(secs, 2.0)

    def test_port_taken_by_working_monitor_exits_0_quietly(self):
        first = self.start()
        self.assertEqual(first.first_line, SERVICE_LINE % self.port)
        code, out, err = run_cli("--service", "--port", str(self.port), "--token-file", self.tmp.token_file,
                                 "--claude-dir", self.fixture.root)
        self.assertEqual((code, out, err), (0, "", ""))
        self.assertEqual(http_get(self.port, "/api/health", self.token())[0], 200)   # first one untouched

    def test_port_taken_by_plain_listener_exits_3(self):
        base, held = support.free_port_block(1)
        try:
            code, out, err = run_cli("--service", "--port", str(base), "--token-file", self.tmp.token_file,
                                     "--claude-dir", self.fixture.root)
        finally:
            for h in held:
                h.close()
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertEqual(err, "agentmon: port %d is in use by another program\n" % base)

    def test_port_taken_by_other_http_server_exits_3(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        port = listener.getsockname()[1]
        seen = []

        def answer():
            for _ in range(4):
                try:
                    c, _ = listener.accept()
                except OSError:
                    return
                try:
                    c.settimeout(2)
                    seen.append(c.recv(4096))
                    c.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n{"ok":true}')
                except OSError:
                    pass
                c.close()
        t = threading.Thread(target=answer, daemon=True)
        t.start()
        try:
            code, out, err = run_cli("--service", "--port", str(port), "--token-file", self.tmp.token_file,
                                     "--claude-dir", self.fixture.root)
        finally:
            listener.close()
        self.assertEqual(code, 3)
        self.assertEqual(err.count("\n"), 1)
        self.assertNotIn(self.token(), err)
        self.assertIn(b"GET /api/health", b"".join(seen))   # own-user listener: probed

    def test_port_taken_by_monitor_with_other_token_exits_3(self):
        # A developer-mode monitor has its own per-run token: the service cannot use it.
        dev = subprocess.Popen([sys.executable, "-m", "ai_agent_monitoring", "--port", str(self.port),
                                "--claude-dir", self.fixture.root], cwd=support.REPO_ROOT,
                               env=support.child_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            line = dev.stdout.readline().decode()
            self.assertIn(":%d/" % self.port, line)
            code, out, err = run_cli("--service", "--port", str(self.port), "--token-file",
                                     self.tmp.token_file, "--claude-dir", self.fixture.root)
        finally:
            dev.terminate()
            dev.communicate(timeout=10)
        self.assertEqual(code, 3)
        self.assertIn("in use by another program", err)

    def test_token_stable_across_restarts_and_time_wait(self):
        s = self.start()
        token = self.token()
        for _ in range(5):     # server-closed connections leave TIME_WAIT on the port
            self.assertEqual(http_get(self.port, "/api/health", token)[0], 200)
        self.assertEqual(s.stop()[0], 0)
        again = self.start()
        self.assertEqual(again.first_line, SERVICE_LINE % self.port)
        self.assertEqual(self.token(), token)
        self.assertEqual(http_get(self.port, "/api/health", token)[0], 200)
        code, out, err, _ = again.stop()
        self.assertEqual((code, err), (0, ""))

    def test_refuses_unsafe_token_file(self):
        os.makedirs(os.path.dirname(self.tmp.token_file), mode=0o700)
        good = "E" * 24
        with open(self.tmp.token_file, "w") as fh:
            fh.write(good)
        os.chmod(self.tmp.token_file, 0o644)
        code, out, err = run_cli("--service", "--port", str(self.port), "--token-file", self.tmp.token_file,
                                 "--claude-dir", self.fixture.root)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("group or others", err)
        self.assertNotIn(good, err)
        self.assertNotIn("Traceback", err)
        os.chmod(self.tmp.token_file, 0o600)
        os.rename(self.tmp.token_file, self.tmp.token_file + ".real")
        os.symlink(self.tmp.token_file + ".real", self.tmp.token_file)
        code, out, err = run_cli("--service", "--port", str(self.port), "--token-file", self.tmp.token_file,
                                 "--claude-dir", self.fixture.root)
        self.assertEqual(code, 1)
        self.assertIn("symlink", err)
        self.assertNotIn(good, err)

    def test_token_never_in_verbose_logs(self):
        s = self.start("--verbose")
        token = self.token()
        http_get(self.port, "/api/health", token)
        http_get(self.port, "/api/health?t=" + token)
        http_get(self.port, "/" + token, token)
        http_get(self.port, "/api/health?t=bad" + token)
        code, out, err, _ = s.stop()
        self.assertEqual(code, 0)
        self.assertIn("agentmon: GET /api/health 200", err)
        self.assertIn("agentmon: GET /api/health 403", err)
        self.assertNotIn(token, err + out + s.first_line)

    def test_option_errors(self):
        code, _, err = run_cli("--token-file", self.tmp.token_file)
        self.assertEqual(code, 2)
        self.assertIn("--service", err)
        code, _, _ = run_cli("--service", "--port", "0", "--token-file", self.tmp.token_file)
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.tmp.token_file))

    def test_service_on_7311(self):
        """The one test that binds the real service port; skips if it is busy."""
        try:
            socket.create_connection(("127.0.0.1", 7311), timeout=0.5).close()
            self.skipTest("port 7311 is busy")
        except OSError:
            pass
        s = self.start(port=None)
        if not s.first_line:
            code = s.stop()[0]
            self.assertIn(code, (0, 3))      # someone else holds 7311 (TIME_WAIT is handled)
            self.skipTest("port 7311 is busy")
        self.assertEqual(s.first_line, SERVICE_LINE % 7311)
        token = self.token()
        status, body = http_get(7311, "/api/health", token)
        self.assertEqual(status, 200)
        code, out, url_err = run_cli("url", "--token-file", self.tmp.token_file)
        self.assertEqual(out, "http://127.0.0.1:7311/?t=%s\n" % token)
        self.assertEqual(http_get(7311, out.strip().split("127.0.0.1:7311", 1)[1])[0], 200)
        code, _, err, secs = s.stop()
        self.assertEqual((code, err), (0, ""))
        self.assertLess(secs, 2.0)


class LinkCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TempDir()
        self.addCleanup(self.tmp.remove)

    def test_url_prints_link_and_creates_token(self):
        code, out, err = run_cli("url", "--token-file", self.tmp.token_file)
        self.assertEqual((code, err), (0, ""))
        with open(self.tmp.token_file) as fh:
            token = fh.read().strip()
        self.assertEqual(out, "http://127.0.0.1:7311/?t=%s\n" % token)
        self.assertEqual(run_cli("url", "--token-file", self.tmp.token_file)[1], out)   # stable

    def test_url_refuses_unsafe_file(self):
        os.makedirs(os.path.dirname(self.tmp.token_file), mode=0o700)
        with open(self.tmp.token_file, "w") as fh:
            fh.write("F" * 24)
        os.chmod(self.tmp.token_file, 0o604)
        code, out, err = run_cli("url", "--token-file", self.tmp.token_file)
        self.assertEqual((code, out), (1, ""))
        self.assertNotIn("F" * 24, err)

    def folder(self):
        return os.path.dirname(self.tmp.token_file)

    def test_open_never_puts_token_on_argv(self):
        calls, seen = [], []

        class Result:
            returncode = 0

        def runner(argv, **kw):
            calls.append((list(argv), kw))
            page = argv[1]
            with open(page) as fh:
                seen.append((stat.S_IMODE(os.lstat(page).st_mode), fh.read()))
            return Result()
        sleeps = []
        with mock.patch("subprocess.run", side_effect=AssertionError("real subprocess")), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("real subprocess")):
            code = cli._link_command("open", ["--token-file", self.tmp.token_file], runner=runner,
                                     sleep=sleeps.append)
        self.assertEqual(code, 0)
        token = tokenstore.load_or_create(self.tmp.token_file)
        self.assertEqual(len(calls), 1)
        argv, kw = calls[0]
        page = os.path.join(self.folder(), "open.html")
        self.assertEqual(argv, ["/usr/bin/open", page])
        self.assertFalse(any(token in a for a in argv))       # never on a command line
        self.assertNotIn("shell", kw)
        mode, html = seen[0]
        self.assertEqual(mode, 0o600)
        self.assertIn('http-equiv="refresh" content="0;url=http://127.0.0.1:7311/?t=%s"' % token, html)
        self.assertEqual(sleeps, [cli.OPEN_FILE_LIFETIME])
        self.assertFalse(os.path.lexists(page))                # removed afterwards
        self.assertEqual(stat.S_IMODE(os.stat(self.folder()).st_mode), 0o700)

    def test_open_replaces_stale_file_and_symlink(self):
        tokenstore.load_or_create(self.tmp.token_file)
        page = os.path.join(self.folder(), "open.html")
        target = os.path.join(self.tmp.path, "victim")
        with open(target, "w") as fh:
            fh.write("keep")
        os.symlink(target, page)       # a leftover pointing elsewhere is never written through

        class Result:
            returncode = 0
        cli._link_command("open", ["--token-file", self.tmp.token_file],
                          runner=lambda argv, **kw: Result(), sleep=lambda s: None)
        with open(target) as fh:
            self.assertEqual(fh.read(), "keep")
        self.assertFalse(os.path.lexists(page))

    def test_open_failure_returns_1_without_token(self):
        class Result:
            returncode = 1
        err = []
        with mock.patch.object(sys, "stderr", mock.Mock(write=err.append)):
            code = cli._link_command("open", ["--token-file", self.tmp.token_file],
                                     runner=lambda argv, **kw: Result(), sleep=lambda s: None)
        self.assertEqual(code, 1)
        token = tokenstore.load_or_create(self.tmp.token_file)
        self.assertTrue(err and token not in "".join(err))
        self.assertFalse(os.path.lexists(os.path.join(self.folder(), "open.html")))

        def boom(argv, **kw):
            raise OSError("no open")
        with mock.patch.object(sys, "stderr", mock.Mock(write=err.append)):
            self.assertEqual(cli._link_command("open", ["--token-file", self.tmp.token_file], runner=boom,
                                               sleep=lambda s: None), 1)
        self.assertFalse(os.path.lexists(os.path.join(self.folder(), "open.html")))


class ProbeTests(unittest.TestCase):
    """The service's port probe sends the token only to a listener owned by this user."""

    def listener(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(4)
        self.addCleanup(sock.close)
        received = []

        def serve():
            while True:
                try:
                    c, _ = sock.accept()
                except OSError:
                    return
                c.settimeout(1)
                try:
                    received.append(c.recv(4096))
                except OSError:
                    received.append(b"")
                c.close()
        threading.Thread(target=serve, daemon=True).start()
        return sock.getsockname()[1], received

    def test_other_owner_gets_no_token(self):
        port, received = self.listener()
        self.assertEqual(cli.probe(port, "T" * 22, owner_check=lambda p: False), "other")
        time.sleep(0.3)
        self.assertNotIn(b"T" * 22, b"".join(received))

    def test_nothing_listening_is_none(self):
        self.assertEqual(cli.probe(free_port(), "T" * 22, owner_check=lambda p: True), "none")

    def test_listener_is_mine_parsing(self):
        me = os.geteuid()

        class R:
            def __init__(self, out):
                self.stdout = out
        self.assertTrue(cli.listener_is_mine(1, runner=lambda a, **k: R(b"p12\nu%d\n" % me)))
        self.assertFalse(cli.listener_is_mine(1, runner=lambda a, **k: R(b"p12\nu%d\n" % (me + 1))))
        self.assertFalse(cli.listener_is_mine(1, runner=lambda a, **k: R(b"")))
        self.assertFalse(cli.listener_is_mine(1, runner=lambda a, **k: R(b"p12\nu%d0\n" % me)))

        def boom(a, **k):
            raise OSError("no lsof")
        self.assertFalse(cli.listener_is_mine(1, runner=boom))
        captured = []
        cli.listener_is_mine(7311, runner=lambda a, **k: captured.append(a) or R(b""))
        self.assertEqual(captured[0], ["/usr/sbin/lsof", "-nP", "-iTCP:7311", "-sTCP:LISTEN", "-Fu"])

    @unittest.skipUnless(os.path.exists("/usr/sbin/lsof"), "no lsof")
    def test_real_lsof_sees_own_listener(self):
        port, _ = self.listener()
        self.assertTrue(cli.listener_is_mine(port))
        self.assertFalse(cli.listener_is_mine(free_port()))


class DeveloperPortTests(unittest.TestCase):
    def test_developer_mode_defaults_to_7312_and_service_to_7311(self):
        seen = []

        def fake(**kw):
            seen.append(kw)
            raise srv.NoFreePortError(48, "no free port")
        tmp = TempDir()
        self.addCleanup(tmp.remove)
        with mock.patch.object(srv, "create_server", side_effect=fake), \
                mock.patch.object(sys, "stderr", mock.Mock()), \
                mock.patch.object(cli, "probe", return_value="other"):
            self.assertEqual(cli.main(["--claude-dir", "/nonexistent-test-dir"]), 2)
            self.assertEqual(cli.main(["--service", "--token-file", tmp.token_file,
                                       "--claude-dir", "/nonexistent-test-dir"]), 3)
        self.assertEqual(seen[0]["port"], 7312)
        self.assertNotIn("tries", seen[0])               # next free port after 7312, as before
        self.assertEqual((seen[1]["port"], seen[1]["tries"]), (7311, 1))


if __name__ == "__main__":
    unittest.main()
