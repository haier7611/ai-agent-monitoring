"""Open many half-finished connections to a running agentmon and report its RSS.

Usage: python3 scripts/flood_rss.py PORT PID [CONNECTIONS]   (default 2000)

Used by scripts/measure.sh. Needs no token: the flood is what an untrusted local
process or web page could do. Prints the highest RSS (KB) seen during the flood.
All sockets are closed before it exits.
"""

from __future__ import annotations

import resource
import socket
import subprocess
import sys
import time


def rss_kb(pid: int) -> int:
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], stdout=subprocess.PIPE).stdout
    return int(out.strip() or 0)


def main(argv) -> int:
    port, pid = int(argv[0]), int(argv[1])
    count = int(argv[2]) if len(argv) > 2 else 2000
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    want = count + 64
    if soft < want:
        limit = want if hard == resource.RLIM_INFINITY else min(want, hard)
        resource.setrlimit(resource.RLIMIT_NOFILE, (limit, hard))
    socks = []
    peak = 0
    try:
        for i in range(count):
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=2)
                s.sendall(b"GET / HTTP/1.1\r\n")  # never finished
                socks.append(s)
            except OSError:
                pass  # refused or reset by the server: that is the cap working
            if i % 200 == 0:
                peak = max(peak, rss_kb(pid))
        for _ in range(6):
            time.sleep(0.5)
            peak = max(peak, rss_kb(pid))
    finally:
        for s in socks:
            s.close()
    print(peak)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
