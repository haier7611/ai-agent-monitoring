"""Server: token and Host checks, methods, paths, headers, port fallback, parsing limits."""

from __future__ import annotations

import http.client
import json
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import support
from ai_agent_monitoring import server as srv
from fixtures import make_fixtures as mf

SEC_HEADERS = {
    "content-security-policy": "default-src 'self'",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cache-control": "no-store",
}


class TokenAndHostUnitTests(unittest.TestCase):
    def test_new_token_is_128_bit_urlsafe_and_unique(self):
        tokens = {srv.new_token() for _ in range(50)}
        self.assertEqual(len(tokens), 50)
        for t in tokens:
            self.assertEqual(len(t), 22)  # 16 bytes, base64 without padding
            self.assertTrue(all(c.isalnum() or c in "-_" for c in t))

    def test_token_matches(self):
        self.assertTrue(srv.token_matches("abc123", "abc123"))
        for bad in ("abc124", "abc12", "abc1234", "", None, 123, b"abc123", "ABC123", "abc123é"):
            self.assertFalse(srv.token_matches("abc123", bad), repr(bad))
        self.assertFalse(srv.token_matches("", ""))

    def test_host_allowed(self):
        self.assertTrue(srv.host_allowed(["127.0.0.1:7311"], 7311))
        self.assertTrue(srv.host_allowed(["localhost:7311"], 7311))
        self.assertTrue(srv.host_allowed(["LocalHost:7311"], 7311))
        for bad in (["evil.com:7311"], ["127.0.0.1"], ["localhost"], ["127.0.0.1:7312"],
                    ["127.0.0.1:7311.evil.com"], ["[::1]:7311"], ["0.0.0.0:7311"], [""],
                    ["127.0.0.1:7311", "127.0.0.1:7311"], [], None):
            self.assertFalse(srv.host_allowed(bad, 7311), repr(bad))


class LiveServerTests(unittest.TestCase):
    """A real server on an ephemeral port, hit with http.client and raw sockets."""

    @classmethod
    def setUpClass(cls):
        cls.server = srv.create_server(port=0, claude_dir="/nonexistent-test-dir")
        cls.port = cls.server.port
        cls.token = cls.server.token
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05})
        cls.thread.daemon = True
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(5)

    def request(self, method="GET", path=None, host=None, headers=None):
        if path is None:
            path = "/?t=" + self.token
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            if host is not False:
                conn.putheader("Host", host or "127.0.0.1:%d" % self.port)
            for k, v in (headers or {}).items():
                conn.putheader(k, v)
            conn.endheaders()
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
        finally:
            conn.close()

    def raw(self, data: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
            s.sendall(data)
            s.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        return b"".join(chunks)

    def assertSecurityHeaders(self, headers):
        for name, value in SEC_HEADERS.items():
            self.assertEqual(headers.get(name), value, name)
        self.assertFalse([h for h in headers if h.startswith("access-control-")], "no CORS headers")

    def assertJsonError(self, body, code):
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], code)
        self.assertIsInstance(data["message"], str)

    # --- binding -------------------------------------------------------------

    def test_binds_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    # --- valid requests ----------------------------------------------------

    def test_valid_token_in_query(self):
        status, headers, body = self.request()
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertEqual(headers["content-type"], "text/html; charset=utf-8")
        self.assertEqual(headers["connection"], "close")
        self.assertIn(b"<title>AI Agent Monitoring</title>", body)
        # Nothing that needs a CSP exception: no inline script or style, scripts by src only.
        low = body.lower()
        self.assertEqual(low.count(b"<script"), low.count(b"<script src=\"/") + low.count(b"<script type=\"module\" src=\"/"))
        self.assertNotIn(b"<style", low)
        self.assertNotIn(b" style=", low)
        self.assertNotIn(b"javascript:", low)

    def test_valid_token_in_header(self):
        status, headers, _ = self.request(path="/", headers={"X-Token": self.token})
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)

    def test_localhost_host_accepted(self):
        status, _, _ = self.request(host="localhost:%d" % self.port)
        self.assertEqual(status, 200)

    def test_page_holds_no_external_resources(self):
        _, _, body = self.request()
        self.assertNotIn(b"http://", body)
        self.assertNotIn(b"https://", body)

    # --- favicon (WP-12, ADR-016) --------------------------------------------

    def test_favicon_served_without_token(self):
        for path in ("/favicon.svg", "/favicon.ico"):
            status, headers, body = self.request(path=path)
            self.assertEqual(status, 200, path)
            self.assertSecurityHeaders(headers)
            self.assertEqual(headers["content-type"], "image/svg+xml", path)
            self.assertTrue(body.startswith(b"<svg "), path)
            self.assertNotIn(b"<script", body.lower())
            self.assertNotIn(b"href", body.lower())

    def test_favicon_foreign_host_403(self):
        for path in ("/favicon.svg", "/favicon.ico"):
            status, _, body = self.request(path=path, host="evil.com:%d" % self.port)
            self.assertEqual(status, 403, path)
            self.assertJsonError(body, "forbidden")

    def test_favicon_other_paths_and_methods_not_served(self):
        for path in ("/favicon.png", "/favicon.svg/", "/static/favicon.svg", "/FAVICON.ICO"):
            status, _, _ = self.request(path=path)
            self.assertEqual(status, 403, path)
        status, _, _ = self.request(method="POST", path="/favicon.ico")
        self.assertEqual(status, 403)

    # --- token failures ------------------------------------------------------

    def test_missing_token_403(self):
        status, headers, body = self.request(path="/api/sessions")
        self.assertEqual(status, 403)
        self.assertSecurityHeaders(headers)
        self.assertJsonError(body, "forbidden")

    def test_wrong_token_403(self):
        api = "/api/sessions"
        for path, hdrs in ((api + "?t=wrong", {}), (api + "?t=", {}), (api + "?t=" + self.token[:-1], {}),
                           (api + "?t=" + self.token + "x", {}), (api, {"X-Token": "wrong"}),
                           (api + "?T=" + self.token, {}), (api + "?t=wrong", {"X-Token": self.token})):
            status, _, body = self.request(path=path, headers=hdrs)
            self.assertEqual(status, 403, (path, hdrs))
            self.assertJsonError(body, "forbidden")

    def test_duplicate_x_token_header_403(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("GET", "/api/sessions", skip_host=True)
            conn.putheader("Host", "127.0.0.1:%d" % self.port)
            conn.putheader("X-Token", self.token)
            conn.putheader("X-Token", self.token)
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 403)
        finally:
            conn.close()

    # --- Host failures -------------------------------------------------------

    def test_foreign_host_403_even_with_token(self):
        for host in ("evil.com:%d" % self.port, "evil.com", "127.0.0.1", "127.0.0.1:1",
                     "localhost.evil.com:%d" % self.port):
            status, headers, body = self.request(host=host)
            self.assertEqual(status, 403, host)
            self.assertSecurityHeaders(headers)
            self.assertJsonError(body, "forbidden")

    def test_missing_host_403(self):
        reply = self.raw(b"GET /?t=" + self.token.encode() + b" HTTP/1.0\r\n\r\n")
        self.assertTrue(reply.startswith(b"HTTP/1.1 403 "), reply[:40])

    def test_duplicate_host_403(self):
        h = ("Host: 127.0.0.1:%d\r\n" % self.port).encode()
        reply = self.raw(b"GET /?t=" + self.token.encode() + b" HTTP/1.1\r\n" + h + h + b"\r\n")
        self.assertTrue(reply.startswith(b"HTTP/1.1 403 "), reply[:40])

    # --- methods and paths ------------------------------------------------

    def test_post_with_token_405(self):
        status, headers, body = self.request(method="POST")
        self.assertEqual(status, 405)
        self.assertEqual(headers.get("allow"), "GET")
        self.assertSecurityHeaders(headers)
        self.assertJsonError(body, "method_not_allowed")

    def test_other_methods_405(self):
        for method in ("PUT", "DELETE", "PATCH", "OPTIONS", "TRACE", "FOO"):
            status, _, _ = self.request(method=method)
            self.assertEqual(status, 405, method)

    def test_head_405_without_body(self):
        status, _, body = self.request(method="HEAD")
        self.assertEqual(status, 405)
        self.assertEqual(body, b"")

    def test_post_without_token_403(self):
        status, _, _ = self.request(method="POST", path="/")
        self.assertEqual(status, 403)

    def test_unknown_path_404(self):
        for path in ("/nope", "/api/sessions/x", "/api/session", "/static/index.html", "/../etc/passwd", "//evil.com/"):
            status, headers, body = self.request(path=path + "?t=" + self.token)
            self.assertEqual(status, 404, path)
            self.assertSecurityHeaders(headers)
            self.assertJsonError(body, "not_found")

    def test_unknown_path_without_token_403(self):
        status, _, _ = self.request(path="/nope")
        self.assertEqual(status, 403)

    # --- malformed requests ------------------------------------------------

    def test_malformed_request_line_400(self):
        for data in (b"GARBAGE\r\n\r\n", b"GET /\r\n\r\n", b"GET / HTTP/2.0\r\n\r\n",
                     b"get / HTTP/1.1\r\n\r\n", b"GET http://evil.com/ HTTP/1.1\r\n\r\n",
                     b"GET  / HTTP/1.1\r\n\r\n"):
            reply = self.raw(data)
            self.assertTrue(reply.startswith(b"HTTP/1.1 400 "), (data, reply[:40]))
            self.assertIn(b"Content-Security-Policy: default-src 'self'", reply)

    def test_bad_header_lines_400(self):
        host = ("Host: 127.0.0.1:%d\r\n" % self.port).encode()
        for extra in (b"NoColonHere\r\n", b"Bad Name: x\r\n", b" folded: x\r\n", b": empty\r\n"):
            reply = self.raw(b"GET / HTTP/1.1\r\n" + host + extra + b"\r\n")
            self.assertTrue(reply.startswith(b"HTTP/1.1 400 "), (extra, reply[:40]))

    def test_request_line_too_long_414(self):
        reply = self.raw(b"GET /" + b"a" * 9000 + b" HTTP/1.1\r\n\r\n")
        self.assertTrue(reply.startswith(b"HTTP/1.1 414 "), reply[:40])

    def test_too_many_or_too_large_headers_431(self):
        host = ("Host: 127.0.0.1:%d\r\n" % self.port).encode()
        many = b"".join(b"X-H%d: v\r\n" % i for i in range(100))
        reply = self.raw(b"GET / HTTP/1.1\r\n" + host + many + b"\r\n")
        self.assertTrue(reply.startswith(b"HTTP/1.1 431 "), reply[:40])
        reply = self.raw(b"GET / HTTP/1.1\r\n" + host + b"X-Big: " + b"v" * 9000 + b"\r\n\r\n")
        self.assertTrue(reply.startswith(b"HTTP/1.1 431 "), reply[:40])

    def test_connection_closed_before_headers_end(self):
        reply = self.raw(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n")  # no blank line, then EOF
        self.assertTrue(reply.startswith(b"HTTP/1.1 400 "), reply[:40])

    def test_server_survives_bad_requests(self):
        self.raw(b"\xff\xfe\r\n\r\n")
        self.raw(b"")
        status, _, _ = self.request()
        self.assertEqual(status, 200)


def _running(**kwargs):
    server = srv.create_server(port=0, **kwargs)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    t.daemon = True
    t.start()
    return server, t


def _stop(server, t):
    server.shutdown()
    server.server_close()
    t.join(5)


def _wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def _closed_by_peer(sock) -> bool:
    try:
        return sock.recv(100) == b""
    except (ConnectionResetError, BrokenPipeError):
        return True


class DeadlineTests(unittest.TestCase):
    def test_production_defaults(self):
        # Fails if the deadline, write timeout or cap is removed or weakened.
        self.assertEqual(srv.REQUEST_DEADLINE, 10.0)
        self.assertGreater(srv.WRITE_TIMEOUT, 0)
        self.assertEqual(srv.MAX_CONNECTIONS, 32)
        server = srv.create_server(port=0)
        try:
            self.assertEqual(server.request_deadline, 10.0)
            self.assertEqual(server.max_connections, 32)
        finally:
            server.server_close()

    def test_handler_uses_server_deadline(self):
        # Without an injected value the handler must still apply the 10 s deadline:
        # a silent client is still connected after 0.5 s (not dropped early) and
        # its recv call has a finite timeout no larger than the deadline.
        seen = []
        real = srv.RequestHandler._read_head

        def spy(handler):
            try:
                return real(handler)
            finally:
                seen.append(handler.request.gettimeout())

        server, t = _running()
        try:
            with mock.patch.object(srv.RequestHandler, "_read_head", spy):
                with socket.create_connection(("127.0.0.1", server.port), timeout=5) as s:
                    s.sendall(b"GET / HTTP/1.1\r\n")
                    s.shutdown(socket.SHUT_WR)
                    s.recv(100)
            self.assertTrue(_wait_for(lambda: seen))
            self.assertIsNotNone(seen[0])
            self.assertTrue(0 < seen[0] <= 10.0, seen[0])
        finally:
            _stop(server, t)

    def test_idle_connection_closed_at_deadline(self):
        server, t = _running(request_deadline=0.3)
        try:
            with socket.create_connection(("127.0.0.1", server.port), timeout=5) as s:
                began = time.monotonic()
                s.sendall(b"GET / HTTP/1.1\r\n")  # never finishes
                self.assertTrue(_closed_by_peer(s))
                self.assertLess(time.monotonic() - began, 2.0)
        finally:
            _stop(server, t)

    def test_trickle_client_cut_off_at_deadline(self):
        # One byte every 50 ms never trips a per-recv timeout, but the absolute
        # deadline (0.5 s here, 10 s in production) still closes the connection.
        server, t = _running(request_deadline=0.5)
        try:
            data = b"GET /?t=x HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Pad: " + b"a" * 400
            with socket.create_connection(("127.0.0.1", server.port), timeout=5) as s:
                began = time.monotonic()
                closed = False
                for i in range(len(data)):
                    try:
                        s.sendall(data[i:i + 1])
                    except (BrokenPipeError, ConnectionResetError):
                        closed = True
                        break
                    if time.monotonic() - began > 3.0:
                        break
                    time.sleep(0.05)
                elapsed = time.monotonic() - began
                if not closed:
                    s.settimeout(3)
                    closed = _closed_by_peer(s)
                self.assertTrue(closed)
                self.assertLess(elapsed, 2.5)
            self.assertTrue(_wait_for(lambda: server.active == 0))
        finally:
            _stop(server, t)


class ConnectionCapTests(unittest.TestCase):
    def test_flood_is_capped_and_server_recovers(self):
        server, t = _running(max_connections=8)
        threads_before = threading.active_count()
        flood = []
        try:
            for _ in range(30):
                flood.append(socket.create_connection(("127.0.0.1", server.port), timeout=5))
            self.assertTrue(_wait_for(lambda: server.active + server.refused >= 30))
            self.assertEqual(server.active, 8)
            self.assertLessEqual(server.peak_active, 8)
            self.assertEqual(server.refused, 22)
            self.assertLessEqual(threading.active_count() - threads_before, 8)
            # While full, a new connection (even a valid one) is closed at once.
            with socket.create_connection(("127.0.0.1", server.port), timeout=5) as extra:
                self.assertTrue(_closed_by_peer(extra))
        finally:
            for s in flood:
                s.close()
        try:
            self.assertTrue(_wait_for(lambda: server.active == 0))
            conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
            conn.request("GET", "/?t=" + server.token)
            self.assertEqual(conn.getresponse().status, 200)
            conn.close()
        finally:
            _stop(server, t)

    def test_default_cap_is_32(self):
        server, t = _running()
        flood = []
        try:
            for _ in range(40):
                flood.append(socket.create_connection(("127.0.0.1", server.port), timeout=5))
            self.assertTrue(_wait_for(lambda: server.active + server.refused >= 40))
            self.assertEqual(server.peak_active, 32)
            self.assertEqual(server.refused, 8)
        finally:
            for s in flood:
                s.close()
            _wait_for(lambda: server.active == 0)
            _stop(server, t)


class CompareDigestTests(unittest.TestCase):
    def test_operator_compare_digest_is_used(self):
        import _operator
        self.assertIs(srv.compare_digest, _operator._compare_digest)

    def test_falls_back_to_hmac_when_missing(self):
        code = ("import sys, types\n"
                "sys.modules['_operator'] = types.ModuleType('_operator')\n"
                "import hmac\n"
                "from ai_agent_monitoring import server\n"
                "assert server.compare_digest is hmac.compare_digest\n"
                "assert server.token_matches('abc', 'abc') and not server.token_matches('abc', 'abd')\n"
                "print('fallback ok')\n")
        r = subprocess.run([sys.executable, "-c", code], cwd=support.REPO_ROOT, env=support.child_env(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        self.assertEqual(r.stdout.decode().strip(), "fallback ok", r.stderr.decode())


class PortFallbackTests(unittest.TestCase):
    def test_port_in_use_moves_to_next_free(self):
        base, held = support.free_port_block(1)
        try:
            server = srv.create_server(port=base)
            try:
                self.assertNotEqual(server.port, base)
                self.assertTrue(base < server.port < base + srv.PORT_TRIES, server.port)
            finally:
                server.server_close()
        finally:
            for s in held:
                s.close()

    def test_no_free_port_raises(self):
        base, held = support.free_port_block(3)
        try:
            with self.assertRaises(srv.NoFreePortError):
                srv.create_server(port=base, tries=3)
        finally:
            for s in held:
                s.close()

    def test_wildcard_listener_blocks_loopback_bind(self):
        # Another process listening on all interfaces must not share our port.
        wild = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            wild.bind(("0.0.0.0", 0))
            wild.listen(1)
            port = wild.getsockname()[1]
            server = srv.create_server(port=port)
            try:
                self.assertNotEqual(server.port, port)
            finally:
                server.server_close()
        finally:
            wild.close()


class SessionsEndpointTests(unittest.TestCase):
    """GET /api/sessions on a fixture with a stubbed `ps` (WP-02)."""

    @classmethod
    def setUpClass(cls):
        from ai_agent_monitoring import procs
        cls.fx = support.FixtureDir(now=time.time(), huge_line_bytes=1024)
        text = "  1  0 9000 0.0 01:00:00 /sbin/launchd\n%6d  1 300000 1.0 03:00:00 claude\n" % 41001
        cls.ps_calls = 0

        def fake_ps():
            cls.ps_calls += 1
            if cls.fail:
                raise RuntimeError("boom /secret/path")
            return procs.parse_ps(text)
        cls.fail = False
        cls.server = srv.create_server(port=0, claude_dir=cls.fx.root, ps_runner=fake_ps,
                                       other_tools=("zzz-none",))
        cls.port, cls.token = cls.server.port, cls.server.token
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05})
        cls.thread.daemon = True
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(5)
        cls.fx.remove()

    def get(self, path="/api/sessions", token=True, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest("GET", path + ("?t=" + self.token if token else ""), skip_host=True,
                            skip_accept_encoding=True)
            conn.putheader("Host", "127.0.0.1:%d" % self.port)
            for k, v in (headers or {}).items():
                conn.putheader(k, v)
            conn.endheaders()
            resp = conn.getresponse()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
        finally:
            conn.close()

    def test_allow_listed_json(self):
        status, headers, body = self.get()
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(headers["cache-control"], "no-store")
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(list(data), ["sessions", "otherTools", "ramKnown"])
        self.assertEqual(len(data["sessions"]), 3)
        self.assertEqual(data["otherTools"], [])
        live = [x for x in data["sessions"] if x["live"]]
        self.assertEqual([(x["pid"], x["rssKB"], x["entrypoint"]) for x in live], [(41001, 300000, "vscode")])
        for item in data["sessions"]:
            self.assertEqual(sorted(item), sorted(["id", "pid", "title", "project", "entrypoint", "state", "live",
                                                   "startedAt", "idleSince", "rssKB", "agentCount",
                                                   "backgroundTasks"]))
        self.assertNotIn(b"/Users/dev", body)
        titles = sorted(x["title"] for x in data["sessions"])
        self.assertEqual(titles, ["Synthetic renamed session", "Synthetic title", "demo demo-large"])   # WP-11

    def test_etag_and_304(self):
        status, headers, body = self.get()
        tag = headers["etag"]
        self.assertEqual(tag, srv.etag(body))
        self.assertTrue(tag.startswith('"') and tag.endswith('"'))
        for value in (tag, "W/" + tag, '"other", ' + tag, "*"):
            status, h2, b2 = self.get(headers={"If-None-Match": value})
            self.assertEqual(status, 304, value)
            self.assertEqual(b2, b"")
            self.assertEqual(h2["etag"], tag)
            self.assertNotIn("content-type", h2)
            self.assertEqual(h2["content-security-policy"], "default-src 'self'")
        status, _, b3 = self.get(headers={"If-None-Match": '"stale-0"'})
        self.assertEqual(status, 200)
        self.assertEqual(b3, body)

    def test_each_request_scans_again(self):
        before = self.ps_calls
        self.get()
        self.get(headers={"If-None-Match": "*"})
        self.assertEqual(self.ps_calls, before + 2)

    def test_403_without_token(self):
        status, _, body = self.get(token=False)
        self.assertEqual(status, 403)
        self.assertNotIn(b"sessions", body)

    def test_scan_error_is_500_without_details(self):
        type(self).fail = True
        try:
            status, _, body = self.get()
        finally:
            type(self).fail = False
        self.assertEqual(status, 500)
        self.assertEqual(json.loads(body.decode())["error"], "scan_failed")
        self.assertNotIn(b"secret", body)

    def test_etag_helpers(self):
        self.assertEqual(srv.etag(b""), '"00000000-0"')
        self.assertNotEqual(srv.etag(b"a"), srv.etag(b"b"))
        self.assertFalse(srv.etag_matches(None, '"x"'))
        self.assertFalse(srv.etag_matches(['"y"'], '"x"'))
        self.assertTrue(srv.etag_matches(['"y"', 'W/"x"'], '"x"'))



class ScanLockTests(unittest.TestCase):
    """Parallel /api/sessions requests never run `ps` at the same time (AUD-02)."""

    def test_parallel_requests_run_one_ps_at_a_time(self):
        from ai_agent_monitoring import procs
        fx = support.FixtureDir(huge_line_bytes=1024)
        state = {"now": 0, "max": 0, "calls": 0}
        guard = threading.Lock()

        def slow_ps():
            with guard:
                state["now"] += 1
                state["calls"] += 1
                state["max"] = max(state["max"], state["now"])
            time.sleep(0.15)
            with guard:
                state["now"] -= 1
            return procs.parse_ps("  1  0 9000 0.0 01:00:00 /sbin/launchd\n")

        server = srv.create_server(port=0, claude_dir=fx.root, ps_runner=slow_ps, other_tools=())
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.daemon = True
        thread.start()
        try:
            results = []

            def hit():
                conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
                try:
                    conn.request("GET", "/api/sessions?t=" + server.token,
                                 headers={"Host": "127.0.0.1:%d" % server.port})
                    results.append(conn.getresponse().status)
                finally:
                    conn.close()
            workers = [threading.Thread(target=hit) for _ in range(4)]
            for w in workers:
                w.start()
            for w in workers:
                w.join(10)
            self.assertEqual(results, [200] * 4)
            self.assertEqual(state["calls"], 4)
            self.assertEqual(state["max"], 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)
            fx.remove()


class GraphEndpointTests(unittest.TestCase):
    """GET /api/graph on a fixture (WP-03)."""

    @classmethod
    def setUpClass(cls):
        cls.fx = support.FixtureDir(huge_line_bytes=4 * 1024 * 1024)
        cls.sid = cls.fx.info["sessions"]["large"]["sessionId"]
        cls.server = srv.create_server(port=0, claude_dir=cls.fx.root)
        cls.port, cls.token = cls.server.port, cls.server.token
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05})
        cls.thread.daemon = True
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(5)
        cls.fx.remove()

    def get(self, query, token=True, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            path = "/api/graph?" + query + ("&t=" + self.token if token else "")
            conn.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", "127.0.0.1:%d" % self.port)
            for k, v in (headers or {}).items():
                conn.putheader(k, v)
            conn.endheaders()
            resp = conn.getresponse()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
        finally:
            conn.close()

    def test_graph_json_allow_listed(self):
        status, headers, body = self.get("session=" + self.sid)
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "application/json")
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(list(data), ["session", "live", "agents", "workflows", "edges"])
        self.assertEqual(data["session"], self.sid)
        self.assertFalse(data["live"])          # fixture pid 41002 is not running
        self.assertEqual(len(data["agents"]), 301)
        for a in data["agents"]:
            self.assertEqual(sorted(a), sorted(["id", "parentId", "kind", "name", "type", "model", "family", "status",
                                                "phase", "workflowId", "startedAt", "lastActivity",
                                                "endedAt", "tokens"]))
        for marker in (b"Synthetic message body", b"Synthetic prompt", b"Synthetic result", b"/Users/dev",
                       b"xxxxxxxxxxxx", b"step 0 ok"):
            self.assertNotIn(marker, body)

    def test_main_name_is_session_title(self):
        """WP-11: after a discovery scan the main agent is named by the session title."""
        from ai_agent_monitoring import sessions

        sessions.scan(self.fx.root, now=mf.DEFAULT_NOW, ps=lambda: None)   # fixture time: listed as ended
        status, _h, body = self.get("session=" + self.sid)
        self.assertEqual(status, 200)
        main = json.loads(body.decode("utf-8"))["agents"][0]
        self.assertEqual((main["kind"], main["name"]), ("main", "demo demo-large"))

    def test_etag_304_and_incremental(self):
        status, headers, body = self.get("session=" + self.sid)
        tag = headers["etag"]
        self.assertEqual(tag, srv.etag(body))
        read_before = self.server._graph.bytes_read
        status, h2, b2 = self.get("session=" + self.sid, headers={"If-None-Match": tag})
        self.assertEqual(status, 304)
        self.assertEqual(b2, b"")
        self.assertEqual(self.server._graph.bytes_read, read_before)   # nothing re-read

    def test_403_without_token(self):
        status, _, body = self.get("session=" + self.sid, token=False)
        self.assertEqual(status, 403)
        self.assertNotIn(b"agents", body)

    def test_404_unknown_or_bad_session(self):
        for query in ("session=no-such-session", "session=../../etc", "session=", "",
                      "session=%s&session=%s" % (self.sid, self.sid), "session=" + "a" * 80):
            status, _, body = self.get(query)
            self.assertEqual(status, 404, query)
            self.assertEqual(json.loads(body.decode())["error"], "unknown_session")

    def test_failure_is_500_without_details(self):
        with mock.patch.object(self.server, "graph_body", side_effect=RuntimeError("boom /secret")):
            status, _, body = self.get("session=" + self.sid)
        self.assertEqual(status, 500)
        self.assertEqual(json.loads(body.decode())["error"], "graph_failed")
        self.assertNotIn(b"secret", body)

    def ps_row(self, age, comm="claude"):
        from ai_agent_monitoring import procs
        h, rest = divmod(int(age), 3600)
        text = "%6d 1 300000 1.0 %02d:%02d:%02d %s\n" % (41002, h, rest // 60, rest % 60, comm)
        return procs.parse_ps(text)

    def test_live_session_uses_one_pid_ps(self):
        started = mf.DEFAULT_NOW - 3 * 3600          # fixture startedAt
        seen = []

        def fake_run_ps(argv=None, timeout=None):
            seen.append(tuple(argv))
            return self.ps_row(time.time() - started)
        with mock.patch("ai_agent_monitoring.sessions.run_ps", fake_run_ps):
            status, _, body = self.get("session=" + self.sid)
        self.assertEqual(status, 200)
        data = json.loads(body.decode())
        self.assertTrue(data["live"])
        self.assertEqual(data["agents"][0]["status"], "working")   # session file says busy
        self.assertEqual(seen, [("/bin/ps", "-o", "pid=,ppid=,rss=,%cpu=,etime=,comm=", "-p", "41002")])

    def test_reused_pid_is_not_live(self):
        """The pid exists but started long after the session: reused (spec 4.3)."""
        with mock.patch("ai_agent_monitoring.sessions.run_ps", lambda argv=None, timeout=None: self.ps_row(60)):
            status, _, body = self.get("session=" + self.sid)
        data = json.loads(body.decode())
        self.assertFalse(data["live"])
        self.assertEqual(data["agents"][0]["status"], "done")
        with mock.patch("ai_agent_monitoring.sessions.run_ps",
                        lambda argv=None, timeout=None: self.ps_row(time.time() - mf.DEFAULT_NOW + 3 * 3600,
                                                                    comm="python3")):
            _, _, body = self.get("session=" + self.sid)
        self.assertFalse(json.loads(body.decode())["live"])        # other program on the pid

    def test_ps_failure_falls_back_to_pid_exists(self):
        with mock.patch("ai_agent_monitoring.sessions.run_ps", lambda argv=None, timeout=None: None), \
                mock.patch("ai_agent_monitoring.sessions.pid_exists", return_value=True):
            _, _, body = self.get("session=" + self.sid)
        self.assertTrue(json.loads(body.decode())["live"])

if __name__ == "__main__":
    unittest.main()
