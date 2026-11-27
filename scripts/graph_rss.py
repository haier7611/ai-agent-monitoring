"""Measure the agent graph's RAM and build time.

Usage:
    python3 scripts/graph_rss.py OUTFILE PID
        Against a running agentmon (OUTFILE holds its one stdout line; the token
        is read from it, never put on a command line). Finds the 300-agent
        session via /api/sessions, then times the first GET /api/graph while
        polling the server's RSS every 5 ms, then makes 5 more requests (each an
        incremental refresh) and samples the steady RSS.
        Prints: "<first_ms> <peak_kb> <steady_kb> <agents> <second_ms>".

    python3 scripts/graph_rss.py --inproc CLAUDE_DIR
        Builds the 300-agent session's graph in this process and prints the true
        peak (ru_maxrss) before and after: "<ms> <base_peak_kb> <peak_kb> <rss_kb>".

Used by scripts/measure.sh.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import resource
import subprocess
import sys
import threading
import time


def rss_kb(pid: int) -> int:
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], stdout=subprocess.PIPE).stdout
    return int(out.strip() or 0)


def get(port, token, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    try:
        conn.request("GET", path, headers={"X-Token": token})
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def served(argv) -> int:
    with open(argv[0]) as fh:
        m = re.search(r"http://127\.0\.0\.1:(\d+)/\?t=([A-Za-z0-9_-]+)", fh.read())
    if not m:
        sys.stderr.write("no URL in agentmon output\n")
        return 2
    port, token, pid = int(m.group(1)), m.group(2), int(argv[1])
    status, body = get(port, token, "/api/sessions")
    if status != 200:
        sys.stderr.write("sessions status %d\n" % status)
        return 2
    big = [s for s in json.loads(body.decode("utf-8"))["sessions"] if s["agentCount"] == 300]
    if not big:
        sys.stderr.write("no 300-agent session\n")
        return 2
    sid = big[0]["id"]
    peak = [rss_kb(pid)]
    done = threading.Event()

    def poll():
        while not done.is_set():
            peak[0] = max(peak[0], rss_kb(pid))
            time.sleep(0.005)
    t = threading.Thread(target=poll)
    t.start()
    start = time.monotonic()
    try:
        status, body = get(port, token, "/api/graph?session=" + sid)
    finally:
        first_ms = (time.monotonic() - start) * 1000
        done.set()
        t.join()
    if status != 200:
        sys.stderr.write("graph status %d\n" % status)
        return 2
    agents = len(json.loads(body.decode("utf-8"))["agents"])
    start = time.monotonic()
    get(port, token, "/api/graph?session=" + sid)
    second_ms = (time.monotonic() - start) * 1000
    for _ in range(4):
        get(port, token, "/api/graph?session=" + sid)
    time.sleep(1)
    steady = rss_kb(pid)
    peak[0] = max(peak[0], steady)
    sys.stdout.write("%.0f %d %d %d %.0f\n" % (first_ms, peak[0], steady, agents, second_ms))
    return 0


def inproc(claude_dir: str) -> int:
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, repo)
    from ai_agent_monitoring import graph, sessions

    sid = None
    for rec in sessions._read_session_files(graph.FsGuard(claude_dir)):
        if rec["pid"] == 41002:
            sid = rec["sessionId"]
    if sid is None:
        sys.stderr.write("no 300-agent session\n")
        return 2
    scale = 1 if sys.platform == "darwin" else 1024   # ru_maxrss: bytes on macOS, KB on Linux
    base = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale // 1024
    start = time.monotonic()
    g = graph.SessionGraph(claude_dir, sid)
    g.refresh()
    json.dumps(g.to_dict(time.time(), True), separators=(",", ":"))
    ms = (time.monotonic() - start) * 1000
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale // 1024
    sys.stdout.write("%.0f %d %d %d\n" % (ms, base, peak, rss_kb(os.getpid())))
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "--inproc":
        sys.exit(inproc(args[1]))
    sys.exit(served(args))
