"""WP-04: live stream (hub gating with a fake clock, deltas, SSE over a real
server), agent detail (/api/agent) and the token-free static assets."""

from __future__ import annotations

import builtins
import http.client
import io
import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import support
from ai_agent_monitoring import detail, fsguard, live
from ai_agent_monitoring import server as srv
from ai_agent_monitoring.procs import Proc
from fixtures import make_fixtures as mf

NOW = mf.DEFAULT_NOW


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class PsStub:
    """Counts `ps` runs; nobody is live (empty table), our own pid optional."""

    def __init__(self, own_rss=None):
        self.calls = 0
        self.own_rss = own_rss

    def __call__(self):
        self.calls += 1
        if self.own_rss is None:
            return {}
        rss = self.own_rss(self.calls)
        return {os.getpid(): Proc(os.getpid(), 1, rss, 0.0, 10, "python3")}


def sid_of(fx, which):
    return fx.info["sessions"][which]["sessionId"]


def agent_of(fx, which, kind=None, state=None, workflow_name=None, skip=0):
    s = fx.info["sessions"][which]
    for aid, a in s["agents"].items():
        if kind and a["kind"] != kind:
            continue
        if state and a["state"] != state:
            continue
        if workflow_name and s["workflows"][a["workflowId"]]["name"] != workflow_name:
            continue
        if skip:
            skip -= 1
            continue
        return aid
    raise KeyError((which, kind, state))


def agent_log(fx, which, aid):
    s = fx.info["sessions"][which]
    a = s["agents"][aid]
    base = os.path.join(fx.root, "projects", s["project"], s["sessionId"], "subagents")
    if a["kind"] == "workflow":
        base = os.path.join(base, "workflows", a["workflowId"])
    return os.path.join(base, "agent-%s.jsonl" % aid)


def assistant_line(aid, text_input, ts="2026-11-01T00:00:00.000Z", name="Bash", mid="msg_x"):
    obj = {"parentUuid": None, "isSidechain": True, "agentId": aid,
           "message": {"model": "claude-sonnet-5-5", "id": mid, "type": "message", "role": "assistant",
                       "content": [{"type": "tool_use", "id": "toolu_x", "name": name,
                                    "input": {"description": text_input}}],
                       "usage": {"input_tokens": 7, "cache_creation_input_tokens": 0,
                                 "cache_read_input_tokens": 0, "output_tokens": 5}},
           "type": "assistant", "uuid": "u", "timestamp": ts}
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode()


def decode_events(raw: bytes):
    out = []
    for block in raw.split(b"\n\n"):
        if not block.strip():
            continue
        if block.startswith(b":"):
            out.append(("hb", None, None))
            continue
        fields = {}
        for line in block.split(b"\n"):
            k, _, v = line.partition(b": ")
            fields[k] = v
        out.append((fields[b"event"].decode(), int(fields[b"id"]), json.loads(fields[b"data"].decode())))
    return out


# --- unit ------------------------------------------------------------------------

class DiffUnitTests(unittest.TestCase):
    def test_diff_changed_removed_unchanged(self):
        old = {}
        items = [{"id": "a", "v": 1}, {"id": "b", "v": 2}]
        changed, removed, old = live.diff(items, lambda x: x["id"], old)
        self.assertEqual(changed, items)
        self.assertEqual(removed, [])
        changed, removed, old2 = live.diff([{"id": "a", "v": 1}, {"id": "c", "v": 3}], lambda x: x["id"], old)
        self.assertEqual(changed, [{"id": "c", "v": 3}])
        self.assertEqual(removed, ["b"])
        self.assertTrue(all(isinstance(h, int) for h in old2.values()))   # hashes, not copies

    def test_encode_is_one_sse_event(self):
        raw = live.encode(7, "delta", {"x": "line\nbreak é"})
        self.assertTrue(raw.endswith(b"\n\n"))
        self.assertEqual(raw.count(b"\n"), 4)          # id, event, data, blank
        self.assertEqual(decode_events(raw), [("delta", 7, {"x": "line\nbreak é"})])

    def test_slow_subscriber_is_closed_not_buffered(self):
        sub = live.Subscriber(None)
        for i in range(live.MAX_QUEUE + 1):
            sub.push(b"x")
        items, closed = sub.take(0)
        self.assertTrue(closed)
        self.assertEqual(items, [])


class HubTestBase(unittest.TestCase):
    """A hub driven by hand with a fake clock (no thread, no sleeping)."""

    own_rss = None

    def setUp(self):
        self.fx = support.FixtureDir()
        self.clock = FakeClock()
        self.ps = PsStub(self.own_rss)
        self.server = srv.create_server(port=0, claude_dir=self.fx.root, ps_runner=self.ps,
                                        live_timings={"clock": self.clock, "wall": lambda: NOW,
                                                      "start_thread": False})
        self.hub = self.server.hub()

    def tearDown(self):
        self.server.server_close()
        self.fx.remove()

    def run_until(self, end, step=0.25):
        while self.clock.t < end - 1e-9:
            self.clock.t = round(self.clock.t + step, 6)
            self.hub.tick()

    def events(self, sub):
        items, _ = sub.take(0)
        return decode_events(b"".join(items))


class FileSpy:
    """Counts stat / scandir / guarded opens / ps while active."""

    def __init__(self, ps):
        self.ps = ps
        self.counts = {"stat": 0, "lstat": 0, "scandir": 0, "open": 0}

    def __enter__(self):
        self.ps_before = self.ps.calls
        real = {"stat": os.stat, "lstat": os.lstat, "scandir": os.scandir}
        real_open = fsguard.FsGuard.open_read
        counts = self.counts

        def wrap(name):
            def f(*a, **k):
                counts[name] += 1
                return real[name](*a, **k)
            return f

        def guarded(guard, path):
            counts["open"] += 1
            return real_open(guard, path)
        self.patches = [mock.patch("os.stat", wrap("stat")), mock.patch("os.lstat", wrap("lstat")),
                        mock.patch("os.scandir", wrap("scandir")),
                        mock.patch.object(fsguard.FsGuard, "open_read", guarded)]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()

    @property
    def ps_calls(self):
        return self.ps.calls - self.ps_before

    def total(self):
        return sum(self.counts.values()) + self.ps_calls


class GatingTests(HubTestBase):
    def test_no_work_before_any_stream(self):
        with FileSpy(self.ps) as spy:
            self.run_until(35)
        self.assertEqual(spy.total(), 0, spy.counts)
        self.assertFalse(self.hub.thread_alive)

    def test_no_work_after_last_stream_and_state_dropped_at_30s(self):
        sub = self.hub.subscribe(sid_of(self.fx, "large"))
        self.run_until(3)
        self.hub.unsubscribe(sub)
        closed_at = self.clock.t
        with FileSpy(self.ps) as spy:
            self.run_until(closed_at + 29.5)
            self.assertIn(sid_of(self.fx, "large"), self.hub.watches)    # kept during the grace
            self.run_until(closed_at + 35)
        self.assertEqual(spy.total(), 0, spy.counts)
        self.assertEqual(self.hub.watches, {})
        self.assertIsNone(self.hub.rss_kb)
        self.assertEqual(self.hub.states, {})
        self.assertIsNone(self.hub.tick())     # idle: the thread would end here

    def test_discovery_every_5s_graph_every_1s(self):
        sub = self.hub.subscribe(sid_of(self.fx, "large"))
        g = self.hub.watches[sid_of(self.fx, "large")].graph
        calls = []
        real = g.refresh

        def spy(discover=True):
            calls.append((self.clock.t, discover))
            return real(discover=discover)
        g.refresh = spy
        self.assertEqual(self.ps.calls, 1)          # the join scan
        self.run_until(10)
        self.assertEqual(self.ps.calls, 3)          # t = 5, 10
        self.assertEqual([t for t, _ in calls], [float(i) for i in range(1, 11)])
        self.assertEqual([t for t, d in calls if d], [5.0, 10.0])
        self.hub.unsubscribe(sub)

    def test_unwatched_session_dropped_after_30s_while_others_stream(self):
        a = self.hub.subscribe(sid_of(self.fx, "large"))
        b = self.hub.subscribe(sid_of(self.fx, "small"))
        small = self.hub.watches[sid_of(self.fx, "small")].graph
        refreshed = []
        small.refresh = lambda discover=True: refreshed.append(1) or False
        self.hub.unsubscribe(b)
        self.run_until(29.75)
        self.assertIn(sid_of(self.fx, "small"), self.hub.watches)
        self.assertEqual(refreshed, [])             # not watched: not refreshed
        self.run_until(30.25)
        self.assertNotIn(sid_of(self.fx, "small"), self.hub.watches)
        self.assertIn(sid_of(self.fx, "large"), self.hub.watches)
        self.hub.unsubscribe(a)

    def test_fifth_stream_refused(self):
        subs = [self.hub.subscribe(None) for _ in range(4)]
        with self.assertRaises(live.TooManyStreams):
            self.hub.subscribe(None)
        self.hub.unsubscribe(subs[0])
        subs[0] = self.hub.subscribe(None)
        for s in subs:
            self.hub.unsubscribe(s)

    def test_unknown_or_bad_session(self):
        for bad in ("no-such-session", "../../etc", "a" * 80):
            with self.assertRaises(live.UnknownSession):
                self.hub.subscribe(bad)
        self.assertEqual(self.hub.stream_count, 0)


class DeltaTests(HubTestBase):
    def test_snapshot_then_only_changed_items(self):
        sid = sid_of(self.fx, "large")
        sub = self.hub.subscribe(sid)
        evs = self.events(sub)
        self.assertEqual([e[0] for e in evs], ["snapshot"])
        snap = evs[0][2]
        self.assertEqual(sorted(snap), ["graph", "monitor", "otherTools", "ramKnown", "sessions"])
        self.assertEqual(len(snap["graph"]["agents"]), 301)
        self.run_until(6)
        self.assertEqual(self.events(sub), [])      # nothing changed: nothing sent

        aid = agent_of(self.fx, "large", kind="direct", state="working")
        with open(agent_log(self.fx, "large", aid), "ab") as fh:
            fh.write(assistant_line(aid, "new step", mid="msg_new"))
        self.run_until(7)
        evs = self.events(sub)
        self.assertEqual([e[0] for e in evs], ["delta"])
        delta = evs[0][2]
        self.assertEqual(list(delta), ["graph"])
        self.assertEqual(sorted(delta["graph"]), ["agents", "session"])
        self.assertEqual([a["id"] for a in delta["graph"]["agents"]["changed"]], [aid])
        self.assertNotIn("removed", delta["graph"]["agents"])
        self.assertGreater(evs[0][1], 1)            # ids increase
        self.hub.unsubscribe(sub)

    def test_new_agent_and_session_changes(self):
        sid = sid_of(self.fx, "small")
        sub = self.hub.subscribe(sid)
        self.events(sub)
        s = self.fx.info["sessions"]["small"]
        sub_dir = os.path.join(self.fx.root, "projects", s["project"], sid, "subagents")
        with open(os.path.join(sub_dir, "agent-a0000000000000001.jsonl"), "wb") as fh:
            fh.write(assistant_line("a0000000000000001", "first"))
        self.run_until(5)                           # new files are found by discovery
        evs = self.events(sub)
        changed = [a["id"] for e in evs for a in e[2].get("graph", {}).get("agents", {}).get("changed", [])]
        self.assertIn("a0000000000000001", changed)
        started = [x for e in evs for x in e[2].get("graph", {}).get("edges", {}).get("changed", [])]
        self.assertIn({"from": "main", "to": "a0000000000000001", "kind": "started", "count": 1,
                       "summary": ""}, started)
        self.hub.unsubscribe(sub)

    def test_removed_edge_delta(self):
        """An agent re-linked to a nested parent: its started edge from main is removed."""
        sid = sid_of(self.fx, "small")
        sub = self.hub.subscribe(sid)
        self.events(sub)
        child = agent_of(self.fx, "small", kind="direct", state="working")
        parent = agent_of(self.fx, "small", kind="direct", state="done")
        meta_path = agent_log(self.fx, "small", child)[:-len(".jsonl")] + ".meta.json"
        with open(meta_path) as fh:
            meta = json.load(fh)
        meta["parentAgentId"] = parent
        with open(meta_path, "w") as fh:
            json.dump(meta, fh)
        os.utime(meta_path, (NOW + 5, NOW + 5))
        self.run_until(1)
        evs = self.events(sub)
        self.assertEqual(len(evs), 1)
        edges = evs[0][2]["graph"]["edges"]
        self.assertEqual(edges["removed"], [{"from": "main", "to": child, "kind": "started"}])
        self.assertIn({"from": parent, "to": child, "kind": "started", "count": 1, "summary": ""},
                      edges["changed"])
        self.hub.unsubscribe(sub)

    def test_failing_scan_retried_at_discovery_interval(self):
        sub = self.hub.subscribe(None)
        calls = []

        def broken():
            calls.append(self.clock.t)
            raise OSError("scan broke")
        self.hub.scan = broken
        while self.clock.t < 12:
            self.clock.t = round(self.clock.t + 0.25, 6)
            try:
                self.hub.tick()
            except OSError:
                pass            # the scheduler thread logs the class name and goes on
        self.assertEqual(calls, [5.0, 10.0])
        self.hub.unsubscribe(sub)

    def test_session_list_deltas(self):
        def card(sid, rss):
            return {"id": sid, "rssKB": rss}
        payloads = [
            {"sessions": [card("s1", 1), card("s2", 2)], "otherTools": [], "ramKnown": True},
            {"sessions": [card("s1", 1), card("s2", 2)], "otherTools": [], "ramKnown": True},
            {"sessions": [card("s2", 5), card("s1", 1)], "otherTools": [], "ramKnown": True},
            {"sessions": [card("s2", 5)], "otherTools": [{"name": "codex"}], "ramKnown": False},
        ]
        it = iter(payloads)
        self.hub.scan = lambda: (next(it), {}, None)
        sub = self.hub.subscribe(None)
        self.assertEqual([x["id"] for x in self.events(sub)[0][2]["sessions"]], ["s1", "s2"])
        self.run_until(5)
        self.assertEqual(self.events(sub), [])                 # same list: nothing sent
        self.run_until(10)
        delta = self.events(sub)[0][2]
        self.assertEqual(delta, {"sessions": {"changed": [card("s2", 5)]}, "sessionOrder": ["s2", "s1"]})
        self.run_until(15)
        delta = self.events(sub)[0][2]
        self.assertEqual(delta, {"sessions": {"removed": ["s1"]}, "sessionOrder": ["s2"],
                                 "otherTools": [{"name": "codex"}], "ramKnown": False})
        self.hub.unsubscribe(sub)

    def test_second_stream_gets_snapshot_first_gets_nothing(self):
        sid = sid_of(self.fx, "large")
        a = self.hub.subscribe(sid)
        self.events(a)
        b = self.hub.subscribe(sid)
        evs = self.events(b)
        self.assertEqual([e[0] for e in evs], ["snapshot"])
        self.assertEqual(len(evs[0][2]["graph"]["agents"]), 301)
        self.assertEqual(self.events(a), [])
        c = self.hub.subscribe(None)
        self.assertIsNone(self.events(c)[0][2]["graph"])
        for s in (a, b, c):
            self.hub.unsubscribe(s)

    def test_no_text_in_events(self):
        sub = self.hub.subscribe(sid_of(self.fx, "large"))
        raw = b"".join(sub.take(0)[0])
        for marker in (b"Synthetic message body", b"Synthetic prompt", b"Synthetic result", b"step 0 ok",
                       b"/Users/dev", b"Synthetic progress note"):
            self.assertNotIn(marker, raw)
        self.hub.unsubscribe(sub)


class MonitorRssTests(HubTestBase):
    own_rss = staticmethod(lambda n: 10000 + n)

    def test_own_rss_published_every_30s(self):
        sub = self.hub.subscribe(None)
        snap = self.events(sub)[0][2]
        self.assertEqual(snap["monitor"], {"rssKB": 10001})
        seen = []
        while self.clock.t < 65:
            self.run_until(self.clock.t + 1)
            for kind, _, data in self.events(sub):
                if "monitor" in data:
                    seen.append((self.clock.t, data["monitor"]["rssKB"]))
        self.assertEqual([t for t, _ in seen], [30.0, 60.0])
        self.assertEqual(seen[0][1], 10007)          # scan 7 is the one at t = 30
        self.hub.unsubscribe(sub)


# --- real server -------------------------------------------------------------------

class SSEClient:
    def __init__(self, port, path, headers=None, host=None):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        lines = ["GET %s HTTP/1.1" % path, "Host: %s" % (host or "127.0.0.1:%d" % port)]
        lines += ["%s: %s" % kv for kv in (headers or {}).items()]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        self.buf = b""
        self.status = None
        self.head = b""

    def _fill(self, deadline):
        self.sock.settimeout(max(0.01, deadline - time.monotonic()))
        try:
            chunk = self.sock.recv(65536)
        except socket.timeout:
            return True
        if not chunk:
            return False
        self.buf += chunk
        return True

    def read_head(self, timeout=5):
        deadline = time.monotonic() + timeout
        while b"\r\n\r\n" not in self.buf and time.monotonic() < deadline:
            if not self._fill(deadline):
                break
        self.head, _, self.buf = self.buf.partition(b"\r\n\r\n")
        self.status = int(self.head.split(b" ")[1]) if self.head else None
        return self.status

    def body_rest(self, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and self._fill(deadline):
            pass
        return self.buf

    def next_event(self, timeout=5):
        deadline = time.monotonic() + timeout
        while b"\n\n" not in self.buf:
            if time.monotonic() >= deadline or not self._fill(deadline):
                return None
        block, _, self.buf = self.buf.partition(b"\n\n")
        return decode_events(block + b"\n\n")[0]

    def eof(self, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.sock.settimeout(max(0.01, deadline - time.monotonic()))
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                return False
            except OSError:
                return True
            if not chunk:
                return True
            self.buf += chunk
        return False

    def kill(self):
        # Abrupt close (RST), like a killed browser.
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        self.sock.close()

    def close(self):
        self.sock.close()


def _wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class StreamServerTests(unittest.TestCase):
    """Real server and thread; timers shortened only where a test needs it."""

    def start(self, now=None, **opts):
        self.fx = support.FixtureDir(now=now if now is not None else time.time())
        timings = opts.pop("timings", {})
        self.server = srv.create_server(port=0, claude_dir=self.fx.root, ps_runner=PsStub(),
                                        live_timings=timings, **opts)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05})
        self.thread.daemon = True
        self.thread.start()
        self.clients = []

    def tearDown(self):
        for c in getattr(self, "clients", []):
            c.close()
        if hasattr(self, "server"):
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(5)
            hub = self.server._hub
            if hub is not None:
                self.assertTrue(_wait_for(lambda: not hub.thread_alive))
            self.assertTrue(_wait_for(lambda: self.server.active == 0))
            self.fx.remove()

    def open(self, session=None, token=True, headers=None, host=None):
        path = "/api/stream?"
        if session is not None:
            path += "session=%s&" % session
        if token:
            path += "t=" + self.server.token
        c = SSEClient(self.server.port, path, headers=headers, host=host)
        self.clients.append(c)
        return c

    def test_snapshot_headers_and_delta_within_2s(self):
        self.start()                                  # production timers (1 s / 5 s)
        sid = sid_of(self.fx, "large")
        c = self.open(sid)
        self.assertEqual(c.read_head(), 200)
        head = c.head.decode().lower()
        self.assertIn("content-type: text/event-stream", head)
        self.assertIn("cache-control: no-store", head)
        self.assertIn("content-security-policy: default-src 'self'", head)
        kind, _, snap = c.next_event()
        self.assertEqual(kind, "snapshot")
        self.assertEqual(snap["graph"]["session"], sid)
        aid = agent_of(self.fx, "large", kind="direct", state="working")
        began = time.monotonic()
        with open(agent_log(self.fx, "large", aid), "ab") as fh:
            fh.write(assistant_line(aid, "appended", mid="msg_append"))
        ev = c.next_event(timeout=3)
        while ev is not None and (ev[0] != "delta" or "graph" not in ev[2]):
            ev = c.next_event(timeout=3)
        self.assertIsNotNone(ev)
        self.assertLess(time.monotonic() - began, 2.0)
        self.assertEqual([a["id"] for a in ev[2]["graph"]["agents"]["changed"]], [aid])

    def test_heartbeat_and_deadline_does_not_cut_stream(self):
        self.start(request_deadline=0.3, timings={"heartbeat": 0.2, "poll": 0.05})
        c = self.open()
        self.assertEqual(c.read_head(), 200)
        self.assertEqual(c.next_event()[0], "snapshot")
        time.sleep(0.6)                               # past the request deadline
        self.assertEqual(c.next_event(timeout=2)[0], "hb")
        self.assertEqual(c.next_event(timeout=2)[0], "hb")

    def test_last_event_id_gets_fresh_snapshot(self):
        self.start()
        c = self.open(headers={"Last-Event-ID": "41"})
        self.assertEqual(c.read_head(), 200)
        kind, eid, data = c.next_event()
        self.assertEqual(kind, "snapshot")
        self.assertIn("sessions", data)

    def test_fifth_stream_503_and_killed_client_releases_slot(self):
        self.start(timings={"poll": 0.05})
        streams = [self.open() for _ in range(4)]
        for c in streams:
            self.assertEqual(c.read_head(), 200)
        self.assertTrue(_wait_for(lambda: self.server._hub.stream_count == 4))
        fifth = self.open()
        self.assertEqual(fifth.read_head(), 503)
        self.assertEqual(json.loads(fifth.body_rest())["error"], "too_many_streams")
        streams[0].kill()
        self.clients.remove(streams[0])
        self.assertTrue(_wait_for(lambda: self.server._hub.stream_count == 3, 3))
        again = self.open()
        self.assertEqual(again.read_head(), 200)

    def test_close_releases_slot_with_default_poll(self):
        self.start()
        c = self.open()
        self.assertEqual(c.read_head(), 200)
        self.assertTrue(_wait_for(lambda: self.server._hub.stream_count == 1))
        c.close()
        self.clients.remove(c)
        self.assertTrue(_wait_for(lambda: self.server._hub.stream_count == 0, 3))
        self.assertTrue(_wait_for(lambda: self.server.active == 0, 3))

    def test_streams_count_against_connection_cap(self):
        self.start(max_connections=2)
        a, b = self.open(), self.open()
        self.assertEqual(a.read_head(), 200)
        self.assertEqual(b.read_head(), 200)
        extra = socket.create_connection(("127.0.0.1", self.server.port), timeout=5)
        try:
            extra.settimeout(3)
            try:
                self.assertEqual(extra.recv(100), b"")
            except (ConnectionResetError, BrokenPipeError):
                pass
        finally:
            extra.close()

    def test_token_host_and_session_checks(self):
        self.start()
        c = self.open(token=False)
        self.assertEqual(c.read_head(), 403)
        c = self.open(host="evil.com:%d" % self.server.port)
        self.assertEqual(c.read_head(), 403)
        for bad in ("no-such", "../x", "", sid_of(self.fx, "large") + "&session=x"):
            c = self.open(session=bad)
            self.assertEqual(c.read_head(), 404, bad)
            self.assertEqual(json.loads(c.body_rest())["error"], "unknown_session")
        self.assertIsNotNone(self.server._hub)
        self.assertEqual(self.server._hub.stream_count, 0)

    def test_server_close_ends_streams_and_thread(self):
        self.start()
        c = self.open(sid_of(self.fx, "small"))
        self.assertEqual(c.read_head(), 200)
        self.assertTrue(_wait_for(lambda: self.server._hub.thread_alive))
        self.server.shutdown()
        self.server.server_close()
        self.assertTrue(c.eof(3))
        self.assertTrue(_wait_for(lambda: not self.server._hub.thread_alive))

    def test_idle_drop_ends_thread(self):
        self.start(timings={"idle_drop": 0.3, "poll": 0.05})
        c = self.open(sid_of(self.fx, "small"))
        self.assertEqual(c.read_head(), 200)
        hub = self.server._hub
        self.assertTrue(_wait_for(lambda: hub.thread_alive))
        c.close()
        self.clients.remove(c)
        self.assertTrue(_wait_for(lambda: not hub.thread_alive and hub.watches == {}, 3))
        c = self.open(sid_of(self.fx, "small"))           # comes back on the next stream
        self.assertEqual(c.read_head(), 200)
        self.assertEqual(c.next_event()[0], "snapshot")
        self.assertTrue(_wait_for(lambda: hub.thread_alive))


class GraphIdleDropTests(unittest.TestCase):
    """The one /api/graph graph is dropped 30 s after the last request using it."""

    def setUp(self):
        self.fx = support.FixtureDir()
        self.sid = sid_of(self.fx, "large")
        self.server = srv.create_server(port=0, claude_dir=self.fx.root, ps_runner=PsStub())

    def tearDown(self):
        self.server.server_close()
        self.fx.remove()

    def test_dropped_after_30s_without_request_fake_clock(self):
        clock = FakeClock()
        self.server.clock = clock
        self.server.graph_timer_enabled = False
        self.assertIsNotNone(self.server.graph_body(self.sid))
        self.assertIsNotNone(self.server._graph)
        clock.t = 20.0
        self.server.agent_body(self.sid, "main")              # fallback detail also counts as use
        clock.t = 49.9
        self.assertAlmostEqual(self.server.drop_idle_graph(), 0.1, places=6)
        self.assertIsNotNone(self.server._graph)
        clock.t = 50.0
        self.assertIsNone(self.server.drop_idle_graph())
        self.assertIsNone(self.server._graph)
        self.assertIsNotNone(self.server.graph_body(self.sid))  # comes back on the next request
        self.assertIsNotNone(self.server._graph)

    def test_timer_thread_drops_and_ends(self):
        self.server.graph_idle_drop = 0.2
        self.server.graph_body(self.sid)
        timer = self.server._graph_timer
        self.assertTrue(timer is not None and timer.is_alive())
        self.assertTrue(_wait_for(lambda: self.server._graph is None and not timer.is_alive(), 3))
        self.assertIsNone(self.server._graph_timer)

    def test_server_close_stops_timer(self):
        self.server.graph_body(self.sid)                       # 30 s timer
        timer = self.server._graph_timer
        self.server.server_close()
        self.assertFalse(timer.is_alive())


# --- agent detail ------------------------------------------------------------------

class AgentDetailTests(unittest.TestCase):
    def setUp(self):
        self.fx = support.FixtureDir()
        self.sid = sid_of(self.fx, "large")
        self.server = srv.create_server(port=0, claude_dir=self.fx.root, ps_runner=PsStub())
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05})
        self.thread.daemon = True
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)
        self.fx.remove()

    def get(self, query, token=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=30)
        try:
            path = "/api/agent?" + query + ("&t=" + self.server.token if token else "")
            conn.request("GET", path)
            resp = conn.getresponse()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
        finally:
            conn.close()

    def detail(self, aid, sid=None):
        status, headers, body = self.get("session=%s&agent=%s" % (sid or self.sid, aid))
        self.assertEqual(status, 200, body)
        return json.loads(body.decode()), headers

    def test_launch_error_result(self):
        aid = agent_of(self.fx, "large", kind="direct", state="failed")    # fixture index 4: is_error
        data, _ = self.detail(aid)
        self.assertEqual(data["agent"]["status"], "failed")
        self.assertEqual(data["result"], "Synthetic launch error.")

    def test_fields_and_no_store(self):
        aid = agent_of(self.fx, "large", kind="direct", state="failed", skip=1)
        data, headers = self.detail(aid)
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertNotIn("etag", headers)
        self.assertEqual(sorted(data), ["agent", "durationSeconds", "messages", "result", "session", "steps", "task"])
        self.assertEqual(data["agent"]["id"], aid)
        self.assertEqual(data["agent"]["status"], "failed")
        self.assertEqual(data["task"], data["agent"]["name"])
        self.assertEqual([s["tool"] for s in data["steps"]], ["Bash", "Bash"])
        self.assertEqual(data["steps"][0]["text"], "Step 0")
        self.assertEqual(data["result"], "Synthetic result.")        # from the task notification
        self.assertGreater(data["durationSeconds"], 0)
        self.assertEqual(sorted(data["messages"]), ["received", "sent"])
        for key in ("in", "out", "cacheRead", "cacheWrite"):
            self.assertIn(key, data["agent"]["tokens"])

    def test_messages_summary_only(self):
        small = sid_of(self.fx, "small")
        sender = agent_of(self.fx, "small", kind="direct", state="working")
        data, _ = self.detail(sender, small)
        self.assertEqual(data["messages"]["sent"], [{"to": "main", "count": 1,
                                                     "summary": "Synthetic progress for the lead"}])
        first = agent_of(self.fx, "small", kind="direct", state="done")
        data, _ = self.detail(first, small)
        self.assertEqual(data["messages"]["received"], [{"from": "main", "count": 1,
                                                         "summary": "Synthetic follow-up"}])
        self.assertEqual(data["result"], "Synthetic result.")        # foreground tool_result
        self.assertNotIn(b"Synthetic message body", json.dumps(data).encode())

    def test_workflow_result_from_journal_and_main(self):
        aid = agent_of(self.fx, "large", kind="workflow", state="done", workflow_name="quick-check")
        data, _ = self.detail(aid)
        self.assertIn("Synthetic finding.", data["result"])
        self.assertEqual(data["agent"]["kind"], "workflow")
        data, _ = self.detail("main")
        self.assertIsNone(data["result"])
        self.assertTrue({"Agent", "Workflow"} <= {s["tool"] for s in data["steps"]})
        self.assertLessEqual(len(data["steps"]), 5)

    def test_length_caps(self):
        aid = agent_of(self.fx, "large", kind="direct", state="working")
        with open(agent_log(self.fx, "large", aid), "ab") as fh:
            for i in range(8):
                fh.write(assistant_line(aid, ("long %d " % i) + "y" * 1000, mid="msg_%d" % i))
        s = self.fx.info["sessions"]["large"]
        transcript = os.path.join(self.fx.root, "projects", s["project"], s["sessionId"] + ".jsonl")
        note = ("<task-notification>\n<task-id>%s</task-id>\n<status>completed</status>\n<result>%s</result>\n"
                "</task-notification>" % (aid, "z" * 3000))
        with open(transcript, "ab") as fh:
            fh.write((json.dumps({"type": "queue-operation", "operation": "enqueue",
                                  "timestamp": "2026-11-01T00:00:00.000Z", "sessionId": s["sessionId"],
                                  "content": note}) + "\n").encode())
        data, _ = self.detail(aid)
        self.assertEqual(len(data["steps"]), 5)
        self.assertTrue(data["steps"][-1]["text"].startswith("long 7"))
        self.assertTrue(all(len(st["text"]) <= 200 for st in data["steps"]))
        self.assertEqual(len(data["steps"][-1]["text"]), 200)
        self.assertEqual(len(data["result"]), 600)

    def test_bounded_read_on_multi_mb_log(self):
        aid = agent_of(self.fx, "large", kind="direct", state="working")
        filler = (json.dumps({"type": "user", "agentId": aid, "message": {"role": "user", "content": "f" * 1000}})
                  + "\n").encode()
        with open(agent_log(self.fx, "large", aid), "ab") as fh:
            for _ in range(5000):                     # about 5 MB
                fh.write(filler)
            fh.write(assistant_line(aid, "the last step", mid="msg_last"))
        self.assertGreater(os.path.getsize(agent_log(self.fx, "large", aid)), 5 * 1024 * 1024)
        self.detail(aid)                              # first call builds the graph (reads everything once)
        read = [0]
        real_open = fsguard.FsGuard.open_read

        class Counting:
            def __init__(self, fh):
                self.fh = fh

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.fh.close()

            def fileno(self):
                return self.fh.fileno()

            def seek(self, *a):
                return self.fh.seek(*a)

            def read(self, n=-1):
                data = self.fh.read(n)
                read[0] += len(data)
                return data

        with mock.patch.object(fsguard.FsGuard, "open_read", lambda g, p: Counting(real_open(g, p))):
            data, _ = self.detail(aid)
        self.assertEqual(data["steps"][-1]["text"], "the last step")
        self.assertLessEqual(read[0], 3 * detail.TAIL_WINDOW)     # own log, parent log, nothing else whole
        self.assertGreater(read[0], 0)

    def test_404_and_403(self):
        aid = agent_of(self.fx, "large", kind="direct")
        cases = (("session=no-such&agent=" + aid, "unknown_session"),
                 ("session=../x&agent=" + aid, "unknown_session"),
                 ("agent=" + aid, "unknown_session"),
                 ("session=%s&agent=a0000000000000099" % self.sid, "unknown_agent"),
                 ("session=%s&agent=../../x" % self.sid, "unknown_agent"),
                 ("session=%s" % self.sid, "unknown_agent"),
                 ("session=%s&agent=%s&agent=%s" % (self.sid, aid, aid), "unknown_agent"))
        for query, code in cases:
            status, headers, body = self.get(query)
            self.assertEqual(status, 404, query)
            self.assertEqual(json.loads(body.decode())["error"], code, query)
        status, _, body = self.get("session=%s&agent=%s" % (self.sid, aid), token=False)
        self.assertEqual(status, 403)
        self.assertNotIn(b"Step", body)

    def test_failure_is_500_without_details(self):
        with mock.patch.object(self.server, "agent_body", side_effect=RuntimeError("boom Step 0")):
            status, _, body = self.get("session=%s&agent=main" % self.sid)
        self.assertEqual(status, 500)
        self.assertEqual(json.loads(body.decode())["error"], "agent_failed")
        self.assertNotIn(b"Step", body)

    def test_text_never_logged_or_written(self):
        self.server.verbose = True
        aid = agent_of(self.fx, "large", kind="direct", state="failed", skip=1)
        writes = []
        real_os_open, real_open = os.open, builtins.open
        write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

        def spy_os_open(path, flags, *a, **k):
            if flags & write_flags:
                writes.append(path)
            return real_os_open(path, flags, *a, **k)

        def spy_open(file, mode="r", *a, **k):
            if any(ch in mode for ch in "wax+"):
                writes.append(file)
            return real_open(file, mode, *a, **k)
        err = io.StringIO()
        with mock.patch("sys.stderr", err), mock.patch("os.open", spy_os_open), \
                mock.patch("builtins.open", spy_open):
            data, _ = self.detail(aid)
            self.detail("main")
        self.assertEqual(data["steps"][0]["text"], "Step 0")
        self.assertEqual(writes, [])
        log = err.getvalue()
        self.assertIn("/api/agent 200", log)
        for marker in ("Step 0", "Synthetic", "session=", self.sid, aid, self.server.token):
            self.assertNotIn(marker, log)

    def test_uses_stream_graph_when_watched(self):
        hub = self.server.hub()
        sub = hub.subscribe(self.sid)
        try:
            self.assertIsNone(self.server._graph)
            aid = agent_of(self.fx, "large", kind="direct", state="done")
            data, _ = self.detail(aid)
            self.assertEqual(data["agent"]["status"], "done")
            self.assertIsNone(self.server._graph)        # no second graph built
        finally:
            hub.unsubscribe(sub)


class DetailUnitTests(unittest.TestCase):
    def test_tail_lines_skips_partial_first_line(self):
        tmp = tempfile.mkdtemp(prefix="agentmon-test-")
        try:
            path = os.path.join(tmp, "x.jsonl")
            with open(path, "wb") as fh:
                fh.write(b"A" * 100 + b"\n" + b"B" * 10 + b"\n" + b"C" * 10 + b"\n")
            guard = fsguard.FsGuard(tmp)
            self.assertEqual(detail.tail_lines(guard, path, limit=30), [b"B" * 10, b"C" * 10])
            self.assertEqual(len(detail.tail_lines(guard, path)), 3)
            self.assertEqual(detail.tail_lines(guard, os.path.join(tmp, "missing")), [])
            os.makedirs(os.path.join(tmp, "sessions"))
            with open(os.path.join(tmp, "sessions", "1.key"), "wb") as fh:
                fh.write(b"secret\n")
            self.assertEqual(detail.tail_lines(guard, os.path.join(tmp, "sessions", "1.key")), [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_step_text_prefers_description_and_caps(self):
        self.assertEqual(detail._step_text({"command": "ls", "description": "List"}), "List")
        self.assertEqual(detail._step_text({"command": "ls  -la\n x"}), "ls -la x")
        self.assertEqual(detail._step_text({"n": 1, "other": "z" * 500}), "z" * 200)
        self.assertEqual(detail._step_text("nope"), "")


# --- static assets (lead decision: no token, fixed allow-list) ------------------------

class StaticAssetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="agentmon-static-")
        for name, body in (("index.html", b"<!doctype html><title>t</title>"), ("app.css", b"body{}"),
                           ("app.js", b"// app"), ("store.js", b"// store"), ("map.js", b"// map"),
                           ("server.py", b"SECRET"), ("other.js", b"SECRET")):
            with open(os.path.join(self.tmp, name), "wb") as fh:
                fh.write(body)
        self.patch = mock.patch.object(srv, "_STATIC_DIR", self.tmp)
        self.patch.start()
        self.server = srv.create_server(port=0, claude_dir="/nonexistent-test-dir")
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05})
        self.thread.daemon = True
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def get(self, path, host=None, method="GET", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", host or "127.0.0.1:%d" % self.server.port)
            for k, v in (headers or {}).items():
                conn.putheader(k, v)
            conn.endheaders()
            resp = conn.getresponse()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
        finally:
            conn.close()

    def test_assets_served_without_token_with_types(self):
        for path, ctype, body in (("/", "text/html; charset=utf-8", b"<!doctype html><title>t</title>"),
                                  ("/app.css", "text/css; charset=utf-8", b"body{}"),
                                  ("/app.js", "text/javascript; charset=utf-8", b"// app"),
                                  ("/store.js", "text/javascript; charset=utf-8", b"// store"),
                                  ("/map.js", "text/javascript; charset=utf-8", b"// map")):
            status, headers, got = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(headers["content-type"], ctype)
            self.assertEqual(got, body)
            self.assertEqual(headers["content-security-policy"], "default-src 'self'")
            self.assertEqual(headers["x-content-type-options"], "nosniff")
            self.assertEqual(headers["cache-control"], "no-store")
            status, _, _ = self.get(path + "?t=" + self.server.token)   # token may still be given
            self.assertEqual(status, 200)

    def test_other_names_not_served(self):
        for path in ("/server.py", "/other.js", "/static/app.js", "/static/../server.py", "/APP.JS",
                     "/app.js/", "/./app.js", "/index.html", "/%61pp.js", "/app.js%00"):
            status, _, body = self.get(path)
            self.assertIn(status, (403, 404), path)
            self.assertNotIn(b"SECRET", body)
            status, _, body = self.get(path + "?t=" + self.server.token)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"SECRET", body)

    def test_missing_asset_404(self):
        os.remove(os.path.join(self.tmp, "map.js"))
        status, _, body = self.get("/map.js")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body.decode())["error"], "not_found")

    def test_host_still_checked_and_api_needs_token(self):
        for path in ("/", "/app.js"):
            status, _, body = self.get(path, host="evil.com:%d" % self.server.port)
            self.assertEqual(status, 403, path)
            self.assertNotIn(b"// app", body)
        for path in ("/api/sessions", "/api/graph?session=x", "/api/stream", "/api/agent?session=x&agent=y"):
            status, _, _ = self.get(path)
            self.assertEqual(status, 403, path)
        status, _, _ = self.get("/app.js", method="POST")
        self.assertEqual(status, 403)                  # only GET is token-free


if __name__ == "__main__":
    unittest.main()
