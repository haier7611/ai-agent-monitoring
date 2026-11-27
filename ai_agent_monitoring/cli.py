"""Command line entry point: `agentmon` / `python3 -m ai_agent_monitoring`."""

from __future__ import annotations

import os
import sys


def _parse_args(argv):
    import argparse

    parser = argparse.ArgumentParser(
        prog="agentmon",
        description="AI Agent Monitoring - a local, read-only monitor for Claude Code sessions.",
    )
    parser.add_argument("--port", type=int, default=7311,
                        help="first port to try (default 7311; the next free one is used if taken, 20 tries)")
    parser.add_argument("--claude-dir", default="~/.claude",
                        help="Claude Code data folder to read (default ~/.claude)")
    parser.add_argument("--verbose", action="store_true",
                        help="log requests to stderr (method, path and status only - never the token)")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    return args


def main(argv=None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    claude_dir = os.path.abspath(os.path.expanduser(args.claude_dir))

    from ai_agent_monitoring.server import NoFreePortError, create_server

    try:
        server = create_server(port=args.port, claude_dir=claude_dir, verbose=args.verbose)
    except NoFreePortError as exc:
        sys.stderr.write("agentmon: %s\n" % exc.strerror)
        return 2
    import signal

    def _stop(signum, frame):
        raise KeyboardInterrupt

    # Ctrl+C and `kill` both stop cleanly, leaving nothing behind.
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        sys.stdout.write("AI Agent Monitoring: http://127.0.0.1:%d/?t=%s\n" % (server.port, server.token))
        sys.stdout.flush()
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
