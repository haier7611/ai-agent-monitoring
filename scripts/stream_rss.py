"""Measure the live stream's RAM and CPU (spec 7, WP-04).

Usage:
    python3 scripts/stream_rss.py OUTFILE PID CLAUDE_DIR [SECONDS]

Against a freshly started agentmon that has had no request yet (OUTFILE holds
its one stdout line; the token is read from it, never put on a command line).
CLAUDE_DIR is the synthetic fixture folder it serves; the 300-agent session id
is read from the fixture's `sessions/41002.json`.

1. Samples idle RSS (no request yet) the way measure.sh does: median of five
   samples 0.5 s apart (measure.sh has already let the server settle 2 s).
2. Opens one SSE stream on the 300-agent session and keeps it open for SECONDS
   (default 60) while appending one assistant line per second to five agent
   logs (a busy session), reading every event. Samples RSS every second and the
   process CPU time at the start and end.
3. Closes the stream, waits 35 s (idle drop after 30 s + 1 s close detection),
   samples RSS again.

Prints: "<idle_kb> <peak_kb> <steady_avg_kb> <steady_max_kb> <cpu_pct> <after_kb> <events>"
where steady = samples from second 10 on (after the first build).
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time


def ps_field(pid: int, field: str) -> str:
    return subprocess.run(["ps", "-o", field + "=", "-p", str(pid)], stdout=subprocess.PIPE).stdout.decode().strip()


def rss_kb(pid: int) -> int:
    return int(ps_field(pid, "rss") or 0)


def cpu_seconds(pid: int) -> float:
    text = ps_field(pid, "time")          # [[dd-]hh:]mm:ss.cc
    days = 0
    if "-" in text:
        d, text = text.split("-", 1)
        days = int(d)
    parts = [float(p) for p in text.split(":")]
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return days * 86400 + total


def line(aid: str, n: int) -> bytes:
    obj = {"parentUuid": None, "isSidechain": True, "agentId": aid,
           "message": {"model": "claude-sonnet-5-5", "id": "msg_m%d" % n, "type": "message", "role": "assistant",
                       "content": [{"type": "tool_use", "id": "toolu_m%d" % n, "name": "Bash",
                                    "input": {"command": "true", "description": "Measure %d" % n}}],
                       "usage": {"input_tokens": 3, "cache_creation_input_tokens": 0,
                                 "cache_read_input_tokens": 0, "output_tokens": 2}},
           "type": "assistant", "uuid": "u", "timestamp": "2026-11-01T00:00:00.000Z"}
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode()


def main(argv) -> int:
    outfile, pid, claude_dir = argv[0], int(argv[1]), argv[2]
    seconds = float(argv[3]) if len(argv) > 3 else 60.0
    with open(outfile) as fh:
        m = re.search(r"http://127\.0\.0\.1:(\d+)/\?t=([A-Za-z0-9_-]+)", fh.read())
    if not m:
        sys.stderr.write("no URL in agentmon output\n")
        return 2
    port, token = int(m.group(1)), m.group(2)
    with open(os.path.join(claude_dir, "sessions", "41002.json")) as fh:
        sid = json.load(fh)["sessionId"]
    sub = None
    for folder in os.listdir(os.path.join(claude_dir, "projects")):
        cand = os.path.join(claude_dir, "projects", folder, sid, "subagents")
        if os.path.isdir(cand):
            sub = cand
    logs = sorted(os.path.join(sub, n) for n in os.listdir(sub) if n.endswith(".jsonl"))[:5]

    idle_samples = []
    for _ in range(5):
        idle_samples.append(rss_kb(pid))
        time.sleep(0.5)
    idle = sorted(idle_samples)[2]
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    sock.sendall(("GET /api/stream?session=%s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-Token: %s\r\n\r\n"
                  % (sid, port, token)).encode())
    events = [0]
    stop = threading.Event()

    def reader():
        sock.settimeout(1)
        while not stop.is_set():
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                return
            if not chunk:
                return
            events[0] += chunk.count(b"\nevent: ")
    t = threading.Thread(target=reader)
    t.start()
    cpu0 = cpu_seconds(pid)
    began = time.monotonic()
    samples = []
    n = 0
    while time.monotonic() - began < seconds:
        for path in logs:
            n += 1
            with open(path, "ab") as fh:
                fh.write(line(os.path.basename(path)[6:-6], n))
        samples.append((time.monotonic() - began, rss_kb(pid)))
        time.sleep(max(0.0, 1.0 - (time.monotonic() - began) % 1.0))
    cpu1 = cpu_seconds(pid)
    elapsed = time.monotonic() - began
    stop.set()
    sock.close()
    t.join()
    time.sleep(35)
    after = rss_kb(pid)
    steady = [kb for at, kb in samples if at >= 10] or [kb for _, kb in samples]
    peak = max(kb for _, kb in samples)
    cpu_pct = (cpu1 - cpu0) / elapsed * 100
    sys.stdout.write("%d %d %d %d %.2f %d %d\n" % (idle, peak, sum(steady) // len(steady), max(steady),
                                                  cpu_pct, after, events[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
