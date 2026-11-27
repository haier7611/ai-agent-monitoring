"""Local HTTP server: 127.0.0.1 only, per-run token, Host check (spec 4.6 and 7).

A deliberately small HTTP/1.1 server for GET requests only, built on
`socketserver.ThreadingTCPServer`. `http.server` is not used: importing it pulls
in `email`, `http.client`, `shutil` (bz2/lzma) and `mimetypes`, which measured
about 7 MB more idle RSS and broke the 12 MB budget (spec 7, ADR-003).

One request per connection: every response carries `Connection: close`, request
bodies are never read, so there is no keep-alive or pipelining state to get wrong.

Limits (spec 4.6, ADR-011): the request line and all headers must arrive within
an absolute deadline (10 s) however slowly they trickle in, and at most 32
connections are handled at once - a connection over the cap is closed straight
after accept, without starting a thread.

Order of checks for every request, whatever the method:
1. Request line and headers must parse within the size limits -> else 400/414/431.
2. Host header must be exactly `127.0.0.1:<port>` or `localhost:<port>` -> else 403.
3. Token from `?t=` or `X-Token` must match (constant time) -> else 403.
4. Method must be GET -> else 405.
5. Path must be known -> else 404.

`GET /api/sessions` (WP-02) runs one discovery scan per request (scans are
serialised by a lock so parallel requests never start parallel `ps` runs) and
serves an allow-listed JSON body with an `ETag` (CRC-32 + length of the body);
a matching `If-None-Match` gets 304 with no body. The scan modules, `json` and
`zlib` are imported on the first request only, to keep idle RSS low.

`GET /api/graph?session=<id>` (WP-03) keeps one `SessionGraph` (the last
session asked for) and refreshes it per request, so only appended bytes are
read; unknown or malformed ids get 404, failures 500 `graph_failed`.

Fail closed: nothing about the app is revealed before the token check passes.
Request logs (only with --verbose) hold method, path and status - never the
query string, the token or the raw request line.
"""

from __future__ import annotations

import errno
import os
import socketserver
import sys
import threading
import time
from base64 import urlsafe_b64encode
from urllib.parse import parse_qs

try:
    # Same constant-time comparison as hmac.compare_digest. Importing hmac
    # loads _hashlib (OpenSSL), which costs RAM we do not otherwise need.
    # ADR-011: if it ever disappears, fall back to hmac (tests pin which is used).
    from _operator import _compare_digest as compare_digest
except ImportError:
    from hmac import compare_digest

BIND_HOST = "127.0.0.1"
DEFAULT_PORT = 7311
PORT_TRIES = 20

MAX_REQUEST_LINE = 8192
MAX_HEADER_LINE = 8192
MAX_HEADERS = 64
MAX_HEADER_BYTES = 32768
MAX_HEAD_BYTES = MAX_REQUEST_LINE + MAX_HEADER_BYTES + 4
REQUEST_DEADLINE = 10.0   # whole request line + headers, absolute (seconds)
WRITE_TIMEOUT = 10.0      # per send, so a client that never reads cannot hold a thread
MAX_CONNECTIONS = 32
RECV_CHUNK = 4096

SECURITY_HEADERS = (
    ("Content-Security-Policy", "default-src 'self'"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
)

REASONS = {
    200: "OK",
    304: "Not Modified",
    400: "Bad Request",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    408: "Request Timeout",
    414: "URI Too Long",
    431: "Request Header Fields Too Large",
    500: "Internal Server Error",
}

_STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


class NoFreePortError(OSError):
    """Raised when none of the ports tried could be bound."""


class BadRequest(Exception):
    def __init__(self, code: int):
        super().__init__(code)
        self.code = code


def new_token() -> str:
    """Random 128-bit per-run token, URL-safe (same as secrets.token_urlsafe(16))."""
    return urlsafe_b64encode(os.urandom(16)).rstrip(b"=").decode("ascii")


def token_matches(expected: str, given) -> bool:
    """Constant-time comparison; a missing, empty or non-text value fails."""
    if not expected or not isinstance(given, str) or not given:
        return False
    return compare_digest(expected.encode("utf-8"), given.encode("utf-8", "surrogateescape"))


def host_allowed(host_values, port: int) -> bool:
    """Exactly one Host header, equal to 127.0.0.1:<port> or localhost:<port>."""
    if not host_values or len(host_values) != 1:
        return False
    host = host_values[0].strip().lower()
    return host in ("127.0.0.1:%d" % port, "localhost:%d" % port)


def http_date(now=None) -> str:
    # time.strftime uses the C locale here (Python never calls setlocale itself).
    return time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(now))


class MonitorServer(socketserver.ThreadingTCPServer):
    """Threading TCP server bound to 127.0.0.1 holding the per-run settings."""

    daemon_threads = True
    # Never share a port with another listener (SO_REUSEADDR on macOS can let a
    # 127.0.0.1 bind succeed beside a wildcard listener). A port in TIME_WAIT
    # simply falls through to the next port.
    allow_reuse_address = False
    request_queue_size = 16

    def __init__(self, port: int, claude_dir: str, token: str, verbose: bool = False,
                 request_deadline: float = REQUEST_DEADLINE,
                 max_connections: int = MAX_CONNECTIONS, other_tools=None, ps_runner=None):
        self.claude_dir = claude_dir
        self.other_tools = other_tools   # None = spec 4.3 default list
        self.ps_runner = ps_runner       # None = real `ps` (tests inject a stub)
        self._scan_lock = threading.Lock()
        self._graph_lock = threading.Lock()
        self._graph = None               # the one SessionGraph kept for /api/graph
        self.token = token
        self.verbose = verbose
        self.request_deadline = request_deadline
        self.max_connections = max_connections
        self.active = 0          # connections being handled now
        self.peak_active = 0     # highest `active` seen (for tests and diagnostics)
        self.refused = 0         # connections closed because the cap was reached
        self._slots = threading.Lock()
        self._index_bytes = None
        super().__init__((BIND_HOST, port), RequestHandler)

    def process_request(self, request, client_address):
        # Runs on the accept loop. Over the cap: close at once, no thread.
        with self._slots:
            if self.active >= self.max_connections:
                self.refused += 1
                admitted = False
            else:
                self.active += 1
                self.peak_active = max(self.peak_active, self.active)
                admitted = True
        if not admitted:
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._release()
            self.shutdown_request(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._release()

    def _release(self):
        with self._slots:
            self.active -= 1

    @property
    def port(self) -> int:
        return self.server_address[1]

    def index_bytes(self) -> bytes:
        if self._index_bytes is None:
            with open(os.path.join(_STATIC_DIR, "index.html"), "rb") as fh:
                self._index_bytes = fh.read()
        return self._index_bytes

    def sessions_body(self) -> bytes:
        """Run one discovery scan and return the allow-listed JSON body."""
        import json

        from ai_agent_monitoring import sessions

        kwargs = {}
        if self.other_tools is not None:
            kwargs["other_tools"] = self.other_tools
        if self.ps_runner is not None:
            kwargs["ps"] = self.ps_runner
        with self._scan_lock:
            result = sessions.scan(self.claude_dir, **kwargs)
        return json.dumps(sessions.api_payload(result), separators=(",", ":")).encode("utf-8")

    def graph_body(self, session_id, now=None, live=None, busy=None):
        """Refresh the graph of one session and return its JSON body, or None if unknown.

        One graph is kept (the last session asked for), so repeated requests read
        only appended bytes; asking for another session drops it.
        """
        import json

        from ai_agent_monitoring import graph

        if not graph.safe_id(session_id):
            return None
        with self._graph_lock:
            g = self._graph
            if g is None or g.session_id != session_id:
                self._graph = None
                g = graph.SessionGraph(self.claude_dir, session_id)
                if not g.locate():
                    return None
                self._graph = g
            g.refresh()
            if live is None:
                ps = None
                if self.ps_runner is not None:
                    ps = self.ps_runner
                live, busy = graph.session_state(self.claude_dir, session_id, ps=ps)
            data = g.to_dict(time.time() if now is None else now, live, busy)
        return json.dumps(data, separators=(",", ":")).encode("utf-8")

    def log(self, text: str) -> None:
        if self.verbose:
            sys.stderr.write("agentmon: %s\n" % text)
            sys.stderr.flush()

    def handle_error(self, request, client_address):
        # The default prints a traceback that could quote request data.
        exc = sys.exc_info()[0]
        self.log("request error (%s)" % (exc.__name__ if exc else "unknown"))


def create_server(port: int = DEFAULT_PORT, claude_dir: str = "", token: str = "",
                  verbose: bool = False, tries: int = PORT_TRIES,
                  request_deadline: float = REQUEST_DEADLINE,
                  max_connections: int = MAX_CONNECTIONS, other_tools=None,
                  ps_runner=None) -> MonitorServer:
    """Bind 127.0.0.1 on `port`, or the next free one, trying `tries` ports in all.

    Port 0 asks the OS for any free port. `request_deadline` and
    `max_connections` are injectable for tests; production uses the defaults.
    """
    token = token or new_token()
    opts = dict(verbose=verbose, request_deadline=request_deadline, max_connections=max_connections,
                other_tools=other_tools, ps_runner=ps_runner)
    if port == 0:
        return MonitorServer(0, claude_dir, token, **opts)
    last_port = min(port + tries, 65536) - 1
    for candidate in range(port, last_port + 1):
        try:
            return MonitorServer(candidate, claude_dir, token, **opts)
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, errno.EACCES):
                raise
    raise NoFreePortError(errno.EADDRINUSE, "no free port between %d and %d" % (port, last_port))


class RequestHandler(socketserver.BaseRequestHandler):
    """One request per connection, read with an absolute deadline."""

    def handle(self):
        self.method = "-"
        self.path = "-"
        try:
            method, target, headers = self._read_request()
        except BadRequest as exc:
            return self._send_json(exc.code, "bad_request", "Bad request.")
        except (OSError, ValueError):
            return  # deadline passed, timeout or connection reset: just close
        self.method = method
        # The target is origin-form ("/path?query"); never parse it as a URL, so
        # "//host/x" stays a path.
        path, _, query = target.partition("?")
        self.path = path

        if not host_allowed(headers.get("host"), self.server.port):
            return self._send_json(403, "forbidden", "Access denied.")
        params = parse_qs(query, keep_blank_values=True)
        given = params.get("t", [None])[0]
        if given is None:
            values = headers.get("x-token")
            given = values[0] if values and len(values) == 1 else None
        if not token_matches(self.server.token, given):
            return self._send_json(403, "forbidden", "Access denied.")
        if method != "GET":
            return self._send_json(405, "method_not_allowed", "Only GET is supported.",
                                   extra=(("Allow", "GET"),))
        if path == "/":
            return self._send(200, self.server.index_bytes(), "text/html; charset=utf-8")
        if path == "/api/sessions":
            return self._sessions(headers)
        if path == "/api/graph":
            return self._graph(params, headers)
        return self._send_json(404, "not_found", "Not found.")

    def _sessions(self, headers):
        try:
            body = self.server.sessions_body()
        except Exception as exc:  # never leak details; log the class name only
            self.server.log("scan failed (%s)" % type(exc).__name__)
            return self._send_json(500, "scan_failed", "Could not list sessions.")
        tag = etag(body)
        if etag_matches(headers.get("if-none-match"), tag):
            return self._send(304, b"", None, extra=(("ETag", tag),))
        return self._send(200, body, "application/json", extra=(("ETag", tag),))

    def _graph(self, params, headers):
        values = params.get("session", [])
        session_id = values[0] if len(values) == 1 else None
        try:
            body = self.server.graph_body(session_id)
        except Exception as exc:  # never leak details; log the class name only
            self.server.log("graph failed (%s)" % type(exc).__name__)
            return self._send_json(500, "graph_failed", "Could not read the agent graph.")
        if body is None:
            return self._send_json(404, "unknown_session", "Unknown session.")
        tag = etag(body)
        if etag_matches(headers.get("if-none-match"), tag):
            return self._send(304, b"", None, extra=(("ETag", tag),))
        return self._send(200, body, "application/json", extra=(("ETag", tag),))

    # --- parsing -----------------------------------------------------------

    def _read_head(self) -> bytes:
        """Read the request line and headers (up to the blank line).

        Every recv waits at most until the absolute deadline, so a client that
        trickles one byte at a time is cut off when the deadline passes.
        The body, if any, is never read.
        """
        sock = self.request
        deadline = time.monotonic() + self.server.request_deadline
        buf = b""
        while True:
            end = _head_end(buf)
            if end >= 0:
                return buf[:end]
            if b"\n" not in buf[:MAX_REQUEST_LINE + 1] and len(buf) > MAX_REQUEST_LINE:
                raise BadRequest(414)
            if len(buf) > MAX_HEAD_BYTES:
                raise BadRequest(431)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("request deadline passed")
            sock.settimeout(remaining)
            chunk = sock.recv(RECV_CHUNK)
            if not chunk:
                if buf:
                    raise BadRequest(400)  # connection ended before the blank line
                raise ConnectionError("connection closed")
            buf += chunk

    def _read_request(self):
        head = self._read_head()
        raw_lines = head.split(b"\n")
        line = raw_lines[0]
        if len(line) > MAX_REQUEST_LINE:
            raise BadRequest(414)
        words = line.decode("latin-1").rstrip("\r").split(" ")
        if len(words) != 3 or not words[0].isalpha() or not words[0].isupper():
            raise BadRequest(400)
        method, target, version = words
        if version not in ("HTTP/1.0", "HTTP/1.1") or not target.startswith("/"):
            raise BadRequest(400)

        header_lines = raw_lines[1:]
        if len(header_lines) > MAX_HEADERS:
            raise BadRequest(431)
        headers = {}
        total = 0
        for raw in header_lines:
            if len(raw) > MAX_HEADER_LINE:
                raise BadRequest(431)
            total += len(raw) + 1
            if total > MAX_HEADER_BYTES:
                raise BadRequest(431)
            text = raw.decode("latin-1").rstrip("\r")
            name, sep, value = text.partition(":")
            if not sep or not name or any(ch in " \t" for ch in name):
                raise BadRequest(400)  # no colon, whitespace in the name, or obsolete folding
            headers.setdefault(name.lower(), []).append(value.strip())
        return method, target, headers

    # --- responses -----------------------------------------------------------

    def _send(self, code: int, body: bytes, content_type: str, extra=()):
        lines = [
            "HTTP/1.1 %d %s" % (code, REASONS.get(code, "Error")),
            "Date: %s" % http_date(),
            "Server: agentmon",
            "Connection: close",
        ]
        if code != 304:
            lines[3:3] = ["Content-Type: %s" % content_type, "Content-Length: %d" % len(body)]
        lines.extend("%s: %s" % pair for pair in SECURITY_HEADERS)
        lines.extend("%s: %s" % pair for pair in extra)
        head = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
        self.server.log("%s %s %d" % (_short(self.method), _short(self.path, self.server.token), code))
        if self.method == "HEAD":
            body = b""
        try:
            self.request.settimeout(WRITE_TIMEOUT)
            self.request.sendall(head + body)
        except OSError:
            pass

    def _send_json(self, code: int, error: str, message: str, extra=()):
        body = ('{"error": "%s", "message": "%s"}' % (error, message)).encode("utf-8")
        self._send(code, body, "application/json", extra)


def etag(body: bytes) -> str:
    """Strong validator for a response body: CRC-32 and length (no hashlib/OpenSSL)."""
    import zlib

    return '"%08x-%x"' % (zlib.crc32(body) & 0xFFFFFFFF, len(body))


def etag_matches(values, tag: str) -> bool:
    """True if any If-None-Match header lists `tag` (weak or strong form) or `*`."""
    for value in values or ():
        for item in value.split(","):
            item = item.strip()
            if item.startswith("W/"):
                item = item[2:]
            if item == "*" or item == tag:
                return True
    return False


def _head_end(buf: bytes) -> int:
    """Index where the header block ends (before the blank line), or -1."""
    ends = [i for i in (buf.find(b"\r\n\r\n"), buf.find(b"\n\n")) if i >= 0]
    if buf.startswith(b"\r\n") or buf.startswith(b"\n"):
        return 0  # empty request line: parsed (and rejected) as a bad request
    return min(ends) if ends else -1


def _short(text: str, token: str = "") -> str:
    # Used on the method and the path only (the query string, which holds the
    # token, is never logged). The token is masked even if a client put it
    # in the path, and control characters are replaced so a log line cannot be
    # forged.
    if token and token in text:
        text = text.replace(token, "<token>")
    clean = "".join(ch if " " < ch < "\x7f" else "?" for ch in text)
    return clean if len(clean) <= 200 else clean[:200] + "..."
