"""Measure service mode under the menu app's load (spec 7, WP-09).

Usage:
    /usr/bin/python3 scripts/service_poll_rss.py [--seconds 600] [--every 15] [--python PATH]

Builds a fresh synthetic fixture (the 300-agent session plus 30 extra sessions,
recent mtimes) in a temp folder, starts `python -m ai_agent_monitoring --service`
on a free test port (never 7311) with a temporary token file, and polls
`GET /api/sessions` every --every seconds (default 15, like the menu app) with
`X-Token` and `If-None-Match`, for --seconds (default 600 = 10 minutes; use e.g.
--seconds 90 as a shortened mode while iterating). RSS is sampled every second
with `ps`; CPU is the process CPU time used over the polling window divided by
its length.

Prints one summary line: polls (200/304), RSS after the first poll, steady RSS
(median and max of the samples from the second poll on), overall max, average
CPU, beside the old 16 MB steady / 0.5 % CPU targets for information only
(ADR-018: reported, never enforced; exit 0 unless the measurement fails). Always stops the server and deletes the temp
folder. The token is read from the token file, never printed or put on a
command line.
"""

from __future__ import annotations

import argparse
import http.client
import os
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STEADY_LIMIT_KB = 16 * 1024
CPU_TARGET = 0.5


def ps_field(pid: int, field: str) -> str:
    return subprocess.run(["ps", "-o", field + "=", "-p", str(pid)],
                          stdout=subprocess.PIPE).stdout.decode().strip()


def rss_kb(pid: int) -> int:
    return int(ps_field(pid, "rss") or 0)


def cpu_seconds(pid: int) -> float:
    text = ps_field(pid, "time")          # [[dd-]hh:]mm:ss.cc
    days = 0
    if "-" in text:
        d, text = text.split("-", 1)
        days = int(d)
    total = 0.0
    for part in text.split(":"):
        total = total * 60 + float(part)
    return days * 86400 + total


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def poll(port: int, token: str, etag):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    try:
        headers = {"X-Token": token}
        if etag:
            headers["If-None-Match"] = etag
        conn.request("GET", "/api/sessions", headers=headers)
        resp = conn.getresponse()
        resp.read()
        return resp.status, resp.getheader("ETag") or etag
    finally:
        conn.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=600.0)
    ap.add_argument("--every", type=float, default=15.0)
    ap.add_argument("--python", default="/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable)
    args = ap.parse_args(argv)

    tmp = tempfile.mkdtemp(prefix="agentmon-svcpoll-")
    proc = None
    try:
        claude = os.path.join(tmp, "claude")
        token_file = os.path.join(tmp, "store", "token")
        subprocess.run([args.python, "tests/fixtures/make_fixtures.py", claude, "--now", str(int(time.time())),
                        "--sessions", "30"], cwd=REPO, stdout=subprocess.DEVNULL, check=True)
        port = free_port()
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        proc = subprocess.Popen([args.python, "-m", "ai_agent_monitoring", "--service", "--port", str(port),
                                 "--token-file", token_file, "--claude-dir", claude],
                                cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        line = proc.stdout.readline().decode()
        if "service on" not in line:
            sys.stderr.write("service did not start: %s\n" % proc.stderr.read().decode()[:500])
            return 2
        with open(token_file) as fh:
            token = fh.read().strip()
        version = subprocess.run([args.python, "-c", "import sys; print(sys.version.split()[0])"],
                                 stdout=subprocess.PIPE).stdout.decode().strip()
        time.sleep(2)
        idle_kb = rss_kb(proc.pid)

        samples = []          # (t, rss) relative to start
        statuses = {}
        etag = None
        start = time.monotonic()
        cpu0 = cpu_seconds(proc.pid)
        next_poll = start
        first_poll_rss = None
        second_poll_at = None
        polls = 0
        while True:
            now = time.monotonic()
            if now - start >= args.seconds:
                break
            if now >= next_poll:
                status, etag = poll(port, token, etag)
                statuses[status] = statuses.get(status, 0) + 1
                polls += 1
                if polls == 1:
                    time.sleep(0.3)
                    first_poll_rss = rss_kb(proc.pid)
                elif polls == 2:
                    second_poll_at = time.monotonic() - start
                next_poll += args.every
            samples.append((time.monotonic() - start, rss_kb(proc.pid)))
            if proc.poll() is not None:
                sys.stderr.write("service died\n")
                return 2
            time.sleep(max(0.0, min(1.0, next_poll - time.monotonic())))
        wall = time.monotonic() - start
        cpu = (cpu_seconds(proc.pid) - cpu0) / wall * 100

        steady = [r for t, r in samples if second_poll_at is not None and t >= second_poll_at] or \
                 [r for _, r in samples]
        med, smax = statistics.median(steady), max(steady)
        overall_max = max(r for _, r in samples)
        mb = lambda k: "%.1f" % (k / 1024)   # noqa: E731
        print("Python %s - service, /api/sessions every %ds for %ds (300-agent fixture + 30 sessions): "
              "%d polls (%s); idle %s MB, after first poll %s MB; steady median %s MB, max %s MB "
              "(old target 16); overall max %s MB; CPU avg %.2f %% (old target < %.1f)"
              % (version, args.every, wall, polls,
                 ", ".join("%d x%d" % kv for kv in sorted(statuses.items())),
                 mb(idle_kb), mb(first_poll_rss or 0), mb(med), mb(smax), mb(overall_max), cpu, CPU_TARGET))
        # ADR-018: information only - never changes the exit code.
        if smax > STEADY_LIMIT_KB:
            print("above old target (information only, ADR-018): service steady RSS")
        if cpu >= CPU_TARGET:
            print("above old target (information only, ADR-018): service CPU")
        return 0
    finally:
        if proc is not None and proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
