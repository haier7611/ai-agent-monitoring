"""The `python -m ai_agent_monitoring` process: one printed line, real port, clean stop,
no token in logs, no pip install needed, light imports."""

from __future__ import annotations

import http.client
import re
import signal
import socket
import subprocess
import sys
import unittest

import support

LINE_RE = re.compile(r"^AI Agent Monitoring: http://127\.0\.0\.1:(\d+)/\?t=([A-Za-z0-9_-]{22})\n$")


class AgentmonProcess:
    def __init__(self, *args):
        self.fixture = support.FixtureDir(huge_line_bytes=1024)
        cmd = [sys.executable, "-m", "ai_agent_monitoring", "--claude-dir", self.fixture.root] + list(args)
        self.proc = subprocess.Popen(cmd, cwd=support.REPO_ROOT, env=support.child_env(),
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.first_line = self.proc.stdout.readline().decode("utf-8")
        m = LINE_RE.match(self.first_line)
        self.port = int(m.group(1)) if m else None
        self.token = m.group(2) if m else None

    def stop(self, sig=signal.SIGTERM):
        """Stop the process; return (exit code, remaining stdout, stderr)."""
        try:
            if self.proc.poll() is None:
                self.proc.send_signal(sig)
            out, err = self.proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            out, err = self.proc.communicate()
        finally:
            self.fixture.remove()
        return self.proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def get(port, path, host=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.putrequest("GET", path, skip_host=True)
        conn.putheader("Host", host or "127.0.0.1:%d" % port)
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        conn.endheaders()
        resp = conn.getresponse()
        resp.read()
        return resp.status
    finally:
        conn.close()


def raw(port, data):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(data)
        s.shutdown(socket.SHUT_WR)
        while s.recv(65536):
            pass


class CliTests(unittest.TestCase):
    def test_prints_exactly_one_line_and_serves(self):
        p = AgentmonProcess("--port", "0")
        try:
            self.assertIsNotNone(p.port, p.first_line)
            self.assertEqual(get(p.port, "/?t=" + p.token), 200)
            self.assertEqual(get(p.port, "/"), 200)               # the page needs no token (WP-04)
            self.assertEqual(get(p.port, "/api/sessions"), 403)  # data does
        finally:
            code, out, err = p.stop()
        self.assertEqual(code, 0)
        self.assertEqual(out, "")   # nothing after the one line
        self.assertEqual(err, "")   # quiet by default, no traceback on stop

    def test_ctrl_c_stops_cleanly(self):
        p = AgentmonProcess("--port", "0")
        self.assertIsNotNone(p.port, p.first_line)
        code, out, err = p.stop(signal.SIGINT)
        self.assertEqual(code, 0)
        self.assertEqual(err, "")

    def test_port_in_use_line_shows_real_port(self):
        base, held = support.free_port_block(1)
        try:
            p = AgentmonProcess("--port", str(base))
            try:
                self.assertIsNotNone(p.port, p.first_line)
                self.assertNotEqual(p.port, base)
                self.assertTrue(base < p.port < base + 20)
                self.assertEqual(get(p.port, "/?t=" + p.token), 200)
            finally:
                p.stop()
        finally:
            for s in held:
                s.close()

    def test_all_ports_busy_exits_2(self):
        base, held = support.free_port_block(20)
        try:
            p = AgentmonProcess("--port", str(base))
            code, out, err = p.stop()
            self.assertEqual(p.first_line, "")
            self.assertEqual(code, 2)
            self.assertIn("no free port", err)
        finally:
            for s in held:
                s.close()

    def test_bad_port_option_exits_2(self):
        r = subprocess.run([sys.executable, "-m", "ai_agent_monitoring", "--port", "70000"],
                           cwd=support.REPO_ROOT, env=support.child_env(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, b"")

    def test_token_never_in_verbose_logs(self):
        p = AgentmonProcess("--port", "0", "--verbose")
        try:
            self.assertIsNotNone(p.port, p.first_line)
            t = p.token
            get(p.port, "/?t=" + t)
            get(p.port, "/", headers={"X-Token": t})
            get(p.port, "/nope?t=" + t)
            get(p.port, "/" + t + "?t=" + t)          # token in the path too
            get(p.port, "/?t=" + t, host="evil.com:1")
            get(p.port, "/?t=wrong" + t)
            raw(p.port, ("POST /?t=%s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n" % (t, p.port)).encode())
            raw(p.port, ("GET /?t=%s HTTP/9.9\r\n\r\n" % t).encode())        # malformed line
            raw(p.port, ("GET /?t=%s\r\n\r\n" % t).encode())
            raw(p.port, ("GET /%s HTTP/1.1\r\n\r\n" % ("a" * 9000 + t)).encode())  # 414
            raw(p.port, ("GET /?t=%s HTTP/1.1\r\nHost: x\r\n bad fold %s\r\n\r\n" % (t, t)).encode())
            raw(p.port, ("GET /\x1b[2J%s HTTP/1.1\r\n\r\n" % t).encode("latin-1"))
        finally:
            code, out, err = p.stop()
        self.assertEqual(code, 0)
        self.assertIn("agentmon: GET / 200", err)   # logging did run
        self.assertIn("agentmon: POST / 405", err)
        self.assertIn("agentmon: GET / 403", err)
        self.assertNotIn(t, err)
        self.assertNotIn(t, out)
        self.assertNotIn("t=", err)
        self.assertNotIn("\x1b", err)  # control characters cannot forge log lines

    def test_sessions_endpoint_with_other_tools_option(self):
        p = AgentmonProcess("--port", "0", "--other-tools", " Python3 , ,python3,python")
        try:
            self.assertIsNotNone(p.port, p.first_line)
            conn = http.client.HTTPConnection("127.0.0.1", p.port, timeout=10)
            try:
                conn.putrequest("GET", "/api/sessions?t=" + p.token, skip_host=True)
                conn.putheader("Host", "127.0.0.1:%d" % p.port)
                conn.endheaders()
                resp = conn.getresponse()
                status, body = resp.status, resp.read()
            finally:
                conn.close()
        finally:
            code, _out, err = p.stop()
        self.assertEqual(status, 200)
        import json
        data = json.loads(body.decode("utf-8"))
        self.assertIs(data["ramKnown"], True)   # real ps ran
        names = {t["name"] for t in data["otherTools"]}
        self.assertTrue(names <= {"python3", "python"}, names)
        # agentmon (or, as the top process of that name, this test runner) is a Python process
        import os
        self.assertTrue({os.getpid(), p.proc.pid} & {t["pid"] for t in data["otherTools"]})
        self.assertEqual(code, 0)
        self.assertEqual(err, "")

    def test_runs_without_pip_install(self):
        # cwd = checkout, no PYTHONPATH, no site-packages copy of the package.
        r = subprocess.run([sys.executable, "-c",
                            "import ai_agent_monitoring, os; print(os.path.dirname(ai_agent_monitoring.__file__))"],
                           cwd=support.REPO_ROOT, env=support.child_env(),
                           stdout=subprocess.PIPE, timeout=20)
        self.assertEqual(r.stdout.decode().strip(), support.REPO_ROOT + "/ai_agent_monitoring")

    def test_startup_imports_stay_light(self):
        heavy = ["http.server", "http.client", "email", "ssl", "_ssl", "hashlib", "_hashlib", "hmac",
                 "asyncio", "xml", "json", "dataclasses", "shutil", "mimetypes", "logging"]
        code = ("import sys; sys.argv=['agentmon','--help']\n"
                "import ai_agent_monitoring.cli, ai_agent_monitoring.server, ai_agent_monitoring.fsguard\n"
                "heavy=%r\n"
                "print(','.join(m for m in heavy if m in sys.modules))" % heavy)
        r = subprocess.run([sys.executable, "-c", code], cwd=support.REPO_ROOT, env=support.child_env(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.decode().strip(), "", "heavy modules loaded at startup")


if __name__ == "__main__":
    unittest.main()
