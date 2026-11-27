"""Live stream hub (spec 3, 4.6, 5.4; WP-04).

One `Hub` per server, created on the first stream (`/api/agent` only uses an
existing hub, never creates one). It owns:

- the subscribers (open `/api/stream` connections, at most MAX_STREAMS);
- one scheduler thread, alive only while a stream is open or during the
  IDLE_DROP_AFTER grace after the last one closed;
- one `Watch` per watched session: its `SessionGraph` plus small per-id hashes
  of what was last sent (never full copies), used to build deltas.

Timing (all injectable for tests):

- with at least one stream open: discovery (`ps` + session files + new agent /
  workflow files) every DISCOVERY_EVERY s, the watched graphs every GRAPH_EVERY s
  (appended bytes, `stat` only when nothing changed);
- with no stream open: no `stat`, no file read, no `ps` at all. IDLE_DROP_AFTER
  s after the last stream closed, every watch, hash and figure is dropped and
  the thread ends. A session no stream watches is dropped after the same time.
- the monitor's own RSS is taken from the discovery `ps` snapshot and published
  every RSS_EVERY s.

Each subscriber has a small bounded queue of encoded SSE events; the scheduler
only appends to it and never blocks on a socket. The connection's own handler
thread writes. A subscriber whose queue overflows (a client that stopped
reading) is closed; it reconnects and gets a fresh snapshot.

Nothing here holds prompt, result, message or step text: graphs keep only the
spec 5.3 short facts.
"""

from __future__ import annotations

import json
import threading
import time

DISCOVERY_EVERY = 5.0
GRAPH_EVERY = 1.0
HEARTBEAT_EVERY = 25.0
IDLE_DROP_AFTER = 30.0
RSS_EVERY = 30.0
POLL_EVERY = 1.0          # how often a stream handler checks for a closed client
MAX_STREAMS = 4
MAX_QUEUE = 64            # events waiting per stream before it is closed as too slow

TIMING_KEYS = ("discovery", "graph", "heartbeat", "idle_drop", "rss_every", "poll", "max_streams")


class TooManyStreams(Exception):
    pass


class UnknownSession(Exception):
    pass


def _dumps(obj) -> str:
    return json.dumps(obj, separators=(",", ":"))


def encode(event_id: int, kind: str, data) -> bytes:
    """One SSE event. Compact JSON with ASCII escapes never holds a newline."""
    return ("id: %d\nevent: %s\ndata: %s\n\n" % (event_id, kind, _dumps(data))).encode("ascii")


def diff(items, key, old: dict):
    """(changed items, removed keys, new hashes) of `items` against `old` hashes.

    A hash of each item's JSON is kept per key (an int, not a copy), so a delta
    holds only the items whose served form changed.
    """
    new = {}
    changed = []
    for item in items:
        k = key(item)
        h = hash(_dumps(item))
        new[k] = h
        if old.get(k) != h:
            changed.append(item)
    removed = [k for k in old if k not in new]
    return changed, removed, new


def _edge_key(e) -> str:
    return "%s\x00%s\x00%s" % (e["kind"], e["from"], e["to"])


def _part(changed, removed):
    out = {}
    if changed:
        out["changed"] = changed
    if removed:
        out["removed"] = removed
    return out


class Subscriber:
    """One open stream: a bounded queue of encoded events, filled by the hub."""

    __slots__ = ("session_id", "cond", "queue", "closed")

    def __init__(self, session_id):
        self.session_id = session_id
        self.cond = threading.Condition(threading.Lock())
        self.queue = []
        self.closed = False

    def push(self, data: bytes):
        with self.cond:
            if self.closed:
                return
            if len(self.queue) >= MAX_QUEUE:
                self.closed = True        # not reading: drop it, it reconnects for a snapshot
                self.queue = []
            else:
                self.queue.append(data)
            self.cond.notify()

    def close(self):
        with self.cond:
            self.closed = True
            self.cond.notify()

    def take(self, timeout: float):
        """(events, closed): waits up to `timeout` s for events."""
        with self.cond:
            if not self.queue and not self.closed:
                self.cond.wait(timeout)
            items, self.queue = self.queue, []
            return items, self.closed


class Watch:
    """A watched session: its graph and the hashes of what was last sent."""

    __slots__ = ("graph", "agents", "workflows", "edges", "live", "subs", "unwatched_since", "primed")

    def __init__(self, graph):
        self.graph = graph
        self.agents = {}
        self.workflows = {}
        self.edges = {}
        self.live = None
        self.subs = 0
        self.unwatched_since = None
        self.primed = False


class Hub:
    def __init__(self, claude_dir: str, scan, log=None, clock=time.monotonic, wall=time.time,
                 start_thread: bool = True, discovery: float = DISCOVERY_EVERY,
                 graph: float = GRAPH_EVERY, heartbeat: float = HEARTBEAT_EVERY,
                 idle_drop: float = IDLE_DROP_AFTER, rss_every: float = RSS_EVERY,
                 poll: float = POLL_EVERY, max_streams: int = MAX_STREAMS):
        """`scan()` returns (sessions payload, {sid: (live, busy)}, own RSS KB or None)."""
        self.claude_dir = claude_dir
        self.scan = scan
        self.log = log or (lambda text: None)
        self.clock = clock
        self.wall = wall
        self.start_thread = start_thread
        self.discovery = discovery
        self.graph_every = graph
        self.heartbeat = heartbeat
        self.idle_drop = idle_drop
        self.rss_every = rss_every
        self.poll = poll
        self.max_streams = max_streams
        self.lock = threading.RLock()
        self._wake = threading.Event()
        self._thread = None
        self._closed = False
        self._event_id = 0
        self.subs = []              # all open subscribers
        self.watches = {}           # session id -> Watch
        self._reset_shared()
        self._idle_since = None

    def _reset_shared(self):
        self.states = {}            # sid -> (live, busy) from the last discovery
        self._sessions = {}         # sid -> hash
        self._order = None
        self._other = None
        self._ram_known = None
        self._own_latest = None
        self.rss_kb = None
        self._next_rss = None
        self._next_discovery = 0.0
        self._next_graph = 0.0

    # --- subscribers ---------------------------------------------------------

    @property
    def stream_count(self) -> int:
        return len(self.subs)

    @property
    def thread_alive(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    def subscribe(self, session_id=None) -> Subscriber:
        """Open a stream; its queue starts with a snapshot. Raises TooManyStreams or UnknownSession."""
        from ai_agent_monitoring import graph as graph_mod

        with self.lock:
            if self._closed:
                raise TooManyStreams()
            if len(self.subs) >= self.max_streams:
                raise TooManyStreams()
            watch = None
            if session_id is not None:
                watch = self.watches.get(session_id)
                if watch is None:
                    if not graph_mod.safe_id(session_id):
                        raise UnknownSession()
                    g = graph_mod.SessionGraph(self.claude_dir, session_id)
                    if not g.locate():
                        raise UnknownSession()
                    watch = Watch(g)
                    self.watches[session_id] = watch
            sub = Subscriber(session_id)
            self.subs.append(sub)
            if watch is not None:
                watch.subs += 1
                watch.unwatched_since = None
            self._idle_since = None
            try:
                self._work(join=sub)
            except BaseException:
                self._remove(sub)
                raise
            if self.start_thread and not self.thread_alive and not self._closed:
                self._thread = threading.Thread(target=self._run, name="agentmon-live")
                self._thread.daemon = True
                self._thread.start()
            self._wake.set()
            return sub

    def unsubscribe(self, sub: Subscriber):
        with self.lock:
            self._remove(sub)
        self._wake.set()

    def _remove(self, sub: Subscriber):
        if sub not in self.subs:
            return
        self.subs.remove(sub)
        sub.close()
        mono = self.clock()
        if sub.session_id is not None:
            w = self.watches.get(sub.session_id)
            if w is not None:
                w.subs -= 1
                if w.subs <= 0:
                    w.subs = 0
                    w.unwatched_since = mono
        if not self.subs:
            self._idle_since = mono

    def stop(self):
        """Close every stream and end the thread (server shutdown)."""
        with self.lock:
            self._closed = True
            for sub in self.subs:
                sub.close()
            self.subs = []
            self.watches = {}
            self._reset_shared()
        self._wake.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(5)

    # --- scheduler -----------------------------------------------------------

    def _run(self):
        while True:
            with self.lock:
                if self._closed:
                    self._thread = None
                    return
                try:
                    delay = self.tick()
                except Exception as exc:   # never leak details; class name only
                    self.log("live tick failed (%s)" % type(exc).__name__)
                    delay = self.graph_every
                if delay is None:
                    self._thread = None
                    return
                self._wake.clear()
            self._wake.wait(max(0.0, delay))

    def tick(self):
        """Do whatever is due now. Returns seconds until the next due item, or
        None when the hub has gone idle (state dropped, thread may end)."""
        with self.lock:
            if self._closed:
                return None
            mono = self.clock()
            if not self.subs:
                # No stream: no scanning at all, only the idle-drop timer.
                if self._idle_since is None:
                    self._idle_since = mono
                left = self._idle_since + self.idle_drop - mono
                if left <= 0:
                    self.watches = {}
                    self._reset_shared()
                    return None
                return left
            return self._work()

    def _drop_unwatched(self, mono: float):
        for sid in [sid for sid, w in self.watches.items()
                    if w.subs == 0 and w.unwatched_since is not None
                    and mono - w.unwatched_since >= self.idle_drop]:
            del self.watches[sid]

    def _next_id(self) -> int:
        self._event_id += 1
        return self._event_id

    def _work(self, join=None):
        mono = self.clock()
        self._drop_unwatched(mono)
        discover = join is not None or mono >= self._next_discovery
        if not discover and mono < self._next_graph:
            return self._delay(mono)
        now = self.wall()
        payload = None
        session_part = {}
        monitor_changed = False
        if discover:
            # Advanced before the scan, so a scan that keeps failing is retried at
            # the discovery interval, not on every graph tick.
            self._next_discovery = mono + self.discovery
            payload, states, own = self.scan()
            self.states = states
            session_part = self._diff_sessions(payload)
            if own is not None:
                self._own_latest = own
            if self._next_rss is None or mono >= self._next_rss:
                monitor_changed = self.rss_kb != self._own_latest
                self.rss_kb = self._own_latest
                self._next_rss = mono + self.rss_every
        self._next_graph = mono + self.graph_every

        graph_parts = {}
        full = None
        for sid, w in self.watches.items():
            if w.subs == 0:
                continue
            changed = w.graph.refresh(discover=discover)
            wanted = join is not None and join.session_id == sid
            if not (changed or discover or wanted or not w.primed):
                continue
            live, busy = self.states.get(sid, (False, None))
            data = w.graph.to_dict(now, live, busy)
            part = self._diff_graph(w, data)
            if part:
                graph_parts[sid] = part
            if wanted:
                full = data

        encoded = {}
        for sub in self.subs:
            if sub is join:
                continue
            key = sub.session_id
            if key not in encoded:
                ev = dict(session_part)
                gp = graph_parts.get(key) if key is not None else None
                if gp:
                    ev["graph"] = gp
                if monitor_changed:
                    ev["monitor"] = {"rssKB": self.rss_kb}
                encoded[key] = encode(self._next_id(), "delta", ev) if ev else None
            if encoded[key] is not None:
                sub.push(encoded[key])
        if join is not None:
            snap = dict(payload)
            snap["graph"] = full
            snap["monitor"] = {"rssKB": self.rss_kb}
            join.push(encode(self._next_id(), "snapshot", snap))
        return self._delay(mono)

    def _delay(self, mono: float) -> float:
        return max(0.0, min(self._next_discovery, self._next_graph) - mono)

    def _diff_sessions(self, payload: dict) -> dict:
        out = {}
        changed, removed, self._sessions = diff(payload["sessions"], lambda s: s["id"], self._sessions)
        part = _part(changed, removed)
        if part:
            out["sessions"] = part
        order = [s["id"] for s in payload["sessions"]]
        if order != self._order:
            if self._order is not None:
                out["sessionOrder"] = order
            self._order = order
        other = hash(_dumps(payload["otherTools"]))
        if other != self._other:
            if self._other is not None:
                out["otherTools"] = payload["otherTools"]
            self._other = other
        if payload["ramKnown"] != self._ram_known:
            if self._ram_known is not None:
                out["ramKnown"] = payload["ramKnown"]
            self._ram_known = payload["ramKnown"]
        return out

    def _diff_graph(self, w: Watch, data: dict) -> dict:
        out = {}
        a_changed, a_removed, w.agents = diff(data["agents"], lambda a: a["id"], w.agents)
        f_changed, f_removed, w.workflows = diff(data["workflows"], lambda f: f["id"], w.workflows)
        e_changed, e_removed, w.edges = diff(data["edges"], _edge_key, w.edges)
        if w.primed and data["live"] != w.live:
            out["live"] = data["live"]
        w.live = data["live"]
        for name, changed, removed in (("agents", a_changed, a_removed),
                                       ("workflows", f_changed, f_removed)):
            part = _part(changed, removed)
            if part:
                out[name] = part
        removed_edges = []
        for k in e_removed:
            kind, src, dst = k.split("\x00")
            removed_edges.append({"from": src, "to": dst, "kind": kind})
        part = _part(e_changed, removed_edges)
        if part:
            out["edges"] = part
        w.primed = True
        if out:
            out["session"] = data["session"]
        return out

    # --- detail support ------------------------------------------------------

    def watched_graph(self, session_id):
        """(graph, live, busy) of a watched session, or None. Caller holds `lock`."""
        w = self.watches.get(session_id)
        if w is None or w.subs == 0:
            return None    # not refreshed while unwatched: the caller refreshes its own
        live, busy = self.states.get(session_id, (False, None))
        return w.graph, live, busy
