"""Time one `GET /api/sessions` scan on a running agentmon and report its RSS.

Usage: python3 scripts/scan_rss.py OUTFILE PID

OUTFILE is the file agentmon's one stdout line was written to; the URL and token
are read from it here so the token never appears on a command line or in output.
Prints: "<milliseconds> <rss_kb_after> <sessions_listed>".
Used by scripts/measure.sh.
"""

from __future__ import annotations

import http.client
import json
import re
import subprocess
import sys
import time


def rss_kb(pid: int) -> int:
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], stdout=subprocess.PIPE).stdout
    return int(out.strip() or 0)


def main(argv) -> int:
    with open(argv[0]) as fh:
        m = re.search(r"http://127\.0\.0\.1:(\d+)/\?t=([A-Za-z0-9_-]+)", fh.read())
    if not m:
        sys.stderr.write("no URL in agentmon output\n")
        return 2
    port, token, pid = int(m.group(1)), m.group(2), int(argv[1])
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    start = time.monotonic()
    try:
        conn.request("GET", "/api/sessions", headers={"X-Token": token})
        resp = conn.getresponse()
        body = resp.read()
    finally:
        conn.close()
    ms = (time.monotonic() - start) * 1000
    if resp.status != 200:
        sys.stderr.write("status %d\n" % resp.status)
        return 2
    count = len(json.loads(body.decode("utf-8"))["sessions"])
    time.sleep(0.3)
    sys.stdout.write("%.0f %d %d\n" % (ms, rss_kb(pid), count))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
