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
3. GET of `/` or one of the fixed static assets (STATIC_ASSETS) is served
   without a token: they are package files with no data, and the browser loads
   them by `<script src>` / `<link>` (and reloads `/` after the page removed the
   token from the address bar). The file name never comes from the request.
4. Token from `?t=` or `X-Token` must match (constant time) -> else 403.
5. Method must be GET -> else 405.
6. Path must be known -> else 404.

`GET /api/sessions` (WP-02) runs one discovery scan per request (scans are
serialised by a lock so parallel requests never start parallel `ps` runs) and
serves an allow-listed JSON body with an `ETag` (CRC-32 + length of the body);
a matching `If-None-Match` gets 304 with no body. The scan modules, `json` and
`zlib` are imported on the first request only, to keep idle RSS low.

`GET /api/graph?session=<id>` (WP-03) keeps one `SessionGraph` (the last
session asked for) and refreshes it per request, so only appended bytes are
read; unknown or malformed ids get 404, failures 500 `graph_failed`. That graph
(also used by `/api/agent` for a session no stream watches) is dropped
GRAPH_IDLE_DROP (30 s) after the last request that used it, by a short-lived
timer thread that ends once it has dropped it.

`GET /api/stream` (WP-04) is a server-sent event stream: a `snapshot`, then
`delta` events and `: hb` heartbeats, served by the `live.Hub` (at most 4 at
once, 5th gets 503). The 10 s deadline covers reading the request only; a
closed client is noticed within POLL_EVERY (1 s) or on the first failed write,
and its connection slot is released. `GET /api/agent` (WP-04) is the only
endpoint that reads step and result text, on demand (detail.py).

`GET /api/health` (WP-09) answers `{"ok", "app", "version", "rssKB"}` without a
scan: rssKB comes from a one-pid `ps` (cached HEALTH_RSS_TTL s), so the service
mode start-up probe and the menu app can tell a working monitor from another
program on the port cheaply.

Fail closed: apart from the page, its four static files and the favicon (no data in them),
nothing about the app is revealed before the token check passes.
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
GRAPH_IDLE_DROP = 30.0    # s after the last /api/graph or fallback /api/agent request
RECV_CHUNK = 4096
HEALTH_RSS_TTL = 5.0      # s a /api/health RSS reading is reused
APP_ID = "ai-agent-monitoring"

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
    503: "Service Unavailable",
}

# Fixed allow-list of static files: request path -> (file in static/, type).
# Served without a token (no data in them); nothing else under static/ is served.
STATIC_ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/store.js": ("store.js", "text/javascript; charset=utf-8"),
    "/map.js": ("map.js", "text/javascript; charset=utf-8"),
    # The logo (ADR-016). Browsers that ignore the <link rel="icon"> still ask
    # for /favicon.ico; it gets the same SVG with its real type, not a 403.
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/favicon.ico": ("favicon.svg", "image/svg+xml"),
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
                 max_connections: int = MAX_CONNECTIONS, other_tools=None, ps_runner=None,
                 live_timings=None, reuse_address=False):
        # Service mode only (WP-09): rebinding the fixed port while old
        # connections sit in TIME_WAIT, after a probe found no listener on it.
        self.allow_reuse_address = bool(reuse_address)
        self.claude_dir = claude_dir
        self.live_timings = dict(live_timings or {})   # tests shorten the stream timers
        self._hub = None                 # live.Hub, created on the first stream / detail
        self._hub_lock = threading.Lock()
        self.other_tools = other_tools   # None = spec 4.3 default list
        self.ps_runner = ps_runner       # None = real `ps` (tests inject a stub)
        self._scan_lock = threading.Lock()
        self._graph_lock = threading.Lock()
        self._graph = None               # the one SessionGraph kept for /api/graph
        self._graph_used = None          # clock() of the last request that used it
        self._graph_timer = None         # thread that drops it when idle
        self._graph_stop = threading.Event()
        self.graph_idle_drop = GRAPH_IDLE_DROP
        self.clock = time.monotonic      # tests inject a fake clock
        self.graph_timer_enabled = True  # tests drive drop_idle_graph() by hand
        self.token = token
        self.verbose = verbose
        self.request_deadline = request_deadline
        self.max_connections = max_connections
        self.active = 0          # connections being handled now
        self.peak_active = 0     # highest `active` seen (for tests and diagnostics)
        self.refused = 0         # connections closed because the cap was reached
        self._slots = threading.Lock()
        self._static = {}               # path -> bytes, read once on first request
        self._health_rss = None         # (clock(), rss_kb) of the last /api/health reading
        self._health_lock = threading.Lock()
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

    def static_bytes(self, path: str):
        """Bytes of an allow-listed static file, or None if it is missing."""
        if path not in STATIC_ASSETS:
            return None
        if path not in self._static:
            name = STATIC_ASSETS[path][0]
            try:
                with open(os.path.join(_STATIC_DIR, name), "rb") as fh:
                    data = fh.read(4 * 1024 * 1024)
            except OSError:
                return None
            self._static[path] = data
        return self._static[path]

    # --- live stream and detail (WP-04) --------------------------------------

    def hub(self):
        """The live hub, created on first use (keeps idle RSS low before that)."""
        with self._hub_lock:
            if self._hub is None:
                from ai_agent_monitoring.live import Hub

                self._hub = Hub(self.claude_dir, self.live_scan, log=self.log, **self.live_timings)
            return self._hub

    def live_scan(self):
        """One discovery scan for the stream: (sessions payload, {sid: (live, busy)},
        own RSS in KB from the same `ps` snapshot, or None)."""
        from ai_agent_monitoring import sessions
        from ai_agent_monitoring.procs import run_ps

        base = self.ps_runner if self.ps_runner is not None else run_ps
        own = [None]
        me = os.getpid()

        def ps():
            snap = base()
            if snap:
                row = snap.get(me)
                own[0] = row.rss_kb if row is not None else None
            return snap
        kwargs = {"ps": ps}
        if self.other_tools is not None:
            kwargs["other_tools"] = self.other_tools
        with self._scan_lock:
            result = sessions.scan(self.claude_dir, **kwargs)
        states = {}
        for s in result.sessions:
            if s.live:
                states[s.id] = (True, {"busy": True, "idle": False}.get(result.statuses.get(s.id)))
        return sessions.api_payload(result), states, own[0]

    def agent_body(self, session_id, agent_id, now=None):
        """JSON body of one agent's detail; raises LookupError("session"/"agent") if unknown.

        Uses the stream's graph when the session is watched, else the one
        `/api/graph` graph. Text is read per call and never kept.
        """
        import json

        from ai_agent_monitoring import detail, graph

        if not graph.safe_id(session_id):
            raise LookupError("session")
        if not graph.safe_id(agent_id):
            raise LookupError("agent")
        now = time.time() if now is None else now
        ctx = None
        guard = None
        hub = self._hub
        if hub is not None:
            with hub.lock:
                watched = hub.watched_graph(session_id)
                if watched is not None:
                    g, live, busy = watched
                    guard = g.guard
                    try:
                        ctx = detail.context(g, agent_id, now, live, busy)
                    except detail.UnknownAgent:
                        raise LookupError("agent") from None
        if ctx is None:
            with self._graph_lock:
                g = self._graph
                if g is None or g.session_id != session_id:
                    self._graph = None
                    g = graph.SessionGraph(self.claude_dir, session_id)
                    if not g.locate():
                        raise LookupError("session")
                    self._graph = g
                g.refresh()
                live, busy = graph.session_state(self.claude_dir, session_id, ps=self.ps_runner)
                self._touch_graph()
                guard = g.guard
                try:
                    ctx = detail.context(g, agent_id, now, live, busy)
                except detail.UnknownAgent:
                    raise LookupError("agent") from None
        return json.dumps(detail.build(guard, ctx), separators=(",", ":")).encode("utf-8")

    def health_body(self) -> bytes:
        """`{"ok":true,"app":...,"version":...,"rssKB":int}` - no scan, no file read."""
        from ai_agent_monitoring import __version__

        with self._health_lock:
            now = self.clock()
            cached = self._health_rss
            if cached is not None and now - cached[0] < HEALTH_RSS_TTL:
                rss = cached[1]
            else:
                rss = self.own_rss()
                self._health_rss = (now, rss)
        return ('{"ok":true,"app":"%s","version":"%s","rssKB":%d}'
                % (APP_ID, __version__, rss)).encode("utf-8")

    def own_rss(self) -> int:
        """Current RSS in KB from a one-pid `ps`; if that fails, the peak RSS from getrusage."""
        from ai_agent_monitoring.procs import own_rss_kb

        rss = own_rss_kb()
        if rss is None:
            import resource

            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            rss = peak // 1024 if sys.platform == "darwin" else peak   # bytes on macOS, KB on Linux
        return int(rss)

    def server_close(self):
        hub = self._hub
        if hub is not None:
            hub.stop()
        self._graph_stop.set()
        t = self._graph_timer
        if t is not None and t is not threading.current_thread():
            t.join(5)
        super().server_close()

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
            self._touch_graph()
        return json.dumps(data, separators=(",", ":")).encode("utf-8")

    # --- idle drop of the kept graph -----------------------------------------

    def _touch_graph(self):
        """Note a use of the kept graph and make sure a drop timer runs. Caller holds _graph_lock."""
        self._graph_used = self.clock()
        if not self.graph_timer_enabled or self._graph_stop.is_set():
            return
        t = self._graph_timer
        if t is None or not t.is_alive():
            self._graph_timer = threading.Thread(target=self._graph_timer_run, name="agentmon-graph-drop")
            self._graph_timer.daemon = True
            self._graph_timer.start()

    def drop_idle_graph(self):
        """Drop the kept graph if unused for graph_idle_drop s. Returns seconds
        until it is due, or None once there is nothing left to drop."""
        with self._graph_lock:
            if self._graph is None or self._graph_used is None:
                self._graph = None
                return None
            left = self._graph_used + self.graph_idle_drop - self.clock()
            if left <= 0:
                self._graph = None
                self._graph_used = None
                return None
            return left

    def _graph_timer_run(self):
        while not self._graph_stop.is_set():
            left = self.drop_idle_graph()
            if left is None:
                with self._graph_lock:
                    if self._graph is None:
                        self._graph_timer = None
                        return
                continue    # a request brought a graph back in between
            self._graph_stop.wait(left)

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
                  ps_runner=None, live_timings=None, reuse_address=False) -> MonitorServer:
    """Bind 127.0.0.1 on `port`, or the next free one, trying `tries` ports in all.

    Port 0 asks the OS for any free port; `tries=1` binds `port` exactly (service mode). `request_deadline` and
    `max_connections` are injectable for tests; production uses the defaults.
    """
    token = token or new_token()
    opts = dict(verbose=verbose, request_deadline=request_deadline, max_connections=max_connections,
                other_tools=other_tools, ps_runner=ps_runner, live_timings=live_timings,
                reuse_address=reuse_address)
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
        if method == "GET" and path in STATIC_ASSETS:
            return self._static(path)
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
        if path == "/api/health":
            return self._health()
        if path == "/api/sessions":
            return self._sessions(headers)
        if path == "/api/graph":
            return self._graph(params, headers)
        if path == "/api/stream":
            return self._stream(params)
        if path == "/api/agent":
            return self._agent(params)
        return self._send_json(404, "not_found", "Not found.")

    def _static(self, path):
        body = self.server.static_bytes(path)
        if body is None:
            return self._send_json(404, "not_found", "Not found.")
        return self._send(200, body, STATIC_ASSETS[path][1])

    def _agent(self, params):
        sids, aids = params.get("session", []), params.get("agent", [])
        sid = sids[0] if len(sids) == 1 else None
        aid = aids[0] if len(aids) == 1 else None
        try:
            body = self.server.agent_body(sid, aid)
        except LookupError as exc:
            if exc.args and exc.args[0] == "agent":
                return self._send_json(404, "unknown_agent", "Unknown agent.")
            return self._send_json(404, "unknown_session", "Unknown session.")
        except Exception as exc:  # never leak details; log the class name only
            self.server.log("agent failed (%s)" % type(exc).__name__)
            return self._send_json(500, "agent_failed", "Could not read the agent detail.")
        return self._send(200, body, "application/json")

    def _stream(self, params):
        from ai_agent_monitoring import live

        values = params.get("session")
        if values is None:
            sid = None
        elif len(values) == 1 and values[0]:
            sid = values[0]
        else:
            return self._send_json(404, "unknown_session", "Unknown session.")
        hub = self.server.hub()
        try:
            sub = hub.subscribe(sid)
        except live.TooManyStreams:
            return self._send_json(503, "too_many_streams", "Too many open streams.")
        except live.UnknownSession:
            return self._send_json(404, "unknown_session", "Unknown session.")
        except Exception as exc:  # never leak details; log the class name only
            self.server.log("stream failed (%s)" % type(exc).__name__)
            return self._send_json(500, "stream_failed", "Could not start the stream.")
        try:
            lines = ["HTTP/1.1 200 OK", "Date: %s" % http_date(), "Server: agentmon",
                     "Content-Type: text/event-stream", "Connection: close"]
            lines.extend("%s: %s" % pair for pair in SECURITY_HEADERS)
            self.server.log("%s %s 200" % (_short(self.method), _short(self.path, self.server.token)))
            sock = self.request
            sock.settimeout(WRITE_TIMEOUT)
            sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
            last = time.monotonic()
            while True:
                items, closed = sub.take(hub.poll)
                if items:
                    sock.sendall(b"".join(items))
                    last = time.monotonic()
                if closed:
                    break
                if time.monotonic() - last >= hub.heartbeat:
                    sock.sendall(b": hb\n\n")
                    last = time.monotonic()
                if _peer_closed(sock):
                    break
        except OSError:
            pass   # client gone or not reading (write timeout): release the slot
        finally:
            hub.unsubscribe(sub)

    def _health(self):
        try:
            body = self.server.health_body()
        except Exception as exc:  # never leak details; log the class name only
            self.server.log("health failed (%s)" % type(exc).__name__)
            return self._send_json(500, "health_failed", "Could not read the monitor health.")
        return self._send(200, body, "application/json")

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


def _peer_closed(sock) -> bool:
    """True if the client closed (or sent anything more: one request per connection)."""
    import select

    try:
        if hasattr(select, "poll"):     # no FD_SETSIZE limit, unlike select()
            p = select.poll()
            p.register(sock, select.POLLIN | select.POLLHUP | select.POLLERR)
            return bool(p.poll(0))
        readable, _, _ = select.select([sock], [], [], 0)
        return bool(readable)
    except (OSError, ValueError):
        return True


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
