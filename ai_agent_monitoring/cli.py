"""Command line entry point: `agentmon` / `python3 -m ai_agent_monitoring`.

Developer mode (no `--service`): next free port from 7312 (7311 is kept for the
service, so the two never collide), a new token per run, one printed line
holding the link.

Service mode (`--service`, WP-09, ADR-013): binds 127.0.0.1:7311 exactly with
the saved token (tokenstore.py). If the port is taken by a working AI Agent
Monitoring (GET /api/health with the saved token answers 200 with our app id)
it exits 0 quietly; if taken by anything else it exits 3 with one stderr line.
The token is only sent to a listener that `lsof` shows is owned by the current
user (another user's program on the port never sees it). The printed line
never holds the token.

`agentmon url` prints the service link (with the token); `agentmon open` opens
it in the default browser: it writes a 0600 `open.html` (a meta refresh to the
link) in the 0700 token folder and runs `/usr/bin/open <that file>`, so the
token never appears on a command line; the file is removed a few seconds later
(or by the next `open`).

`--exit-with-parent` (service only, used by the menu bar app): the service
stops cleanly when its standard input reaches EOF. The app holds the write end
of a pipe, so a crash or kill -9 of the app closes it and the service follows.
An orphan from an earlier crash has therefore already exited when the app is
relaunched; if one is still shutting down, the new child exits 0 and the app
starts its own at the next failed poll.

Exit codes: 0 ok (or a working monitor already runs), 1 token file refused or
`open` failed, 2 bad options or no free port (developer mode), 3 service port
taken by another program.
"""

from __future__ import annotations

import os
import sys

SERVICE_PORT = 7311
DEV_PORT = 7312
OPEN_BIN = "/usr/bin/open"
LSOF_BIN = "/usr/sbin/lsof"
OPEN_FILE = "open.html"
OPEN_FILE_LIFETIME = 5.0   # s before open.html is removed
PROBE_TIMEOUT = 3.0


def _parse_args(argv):
    import argparse

    parser = argparse.ArgumentParser(
        prog="agentmon",
        description="AI Agent Monitoring - a local, read-only monitor for Claude Code sessions.",
        epilog="Commands: 'agentmon url' prints the service link, 'agentmon open' opens it.",
    )
    parser.add_argument("--port", type=int, default=None,
                        help="first port to try (default 7312; the next free one is used if taken, 20 tries). "
                             "With --service the port is used exactly (default 7311)")
    parser.add_argument("--claude-dir", default="~/.claude",
                        help="Claude Code data folder to read (default ~/.claude)")
    parser.add_argument("--verbose", action="store_true",
                        help="log requests to stderr (method, path and status only - never the token)")
    parser.add_argument("--other-tools", default=None, metavar="NAMES",
                        help="comma-separated process names shown as other AI tools "
                             "(default codex,copilot,gemini,aider,cursor-agent; empty for none)")
    parser.add_argument("--service", action="store_true",
                        help="run as a background service: fixed port 7311, saved access code")
    parser.add_argument("--token-file", default=None, metavar="PATH",
                        help="saved access code file for --service (default "
                             "~/Library/Application Support/AI Agent Monitoring/token)")
    parser.add_argument("--exit-with-parent", action="store_true",
                        help="with --service: stop when standard input closes (used by the menu bar app, "
                             "which holds the pipe open, so the service ends even if the app crashes)")
    args = parser.parse_args(argv)
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    if args.service and args.port == 0:
        parser.error("--service needs a fixed port")
    if args.token_file is not None and not args.service:
        parser.error("--token-file is used with --service only")
    if args.exit_with_parent and not args.service:
        parser.error("--exit-with-parent is used with --service only")
    return args


def _watch_stdin_eof() -> None:
    """--exit-with-parent: a daemon thread blocks on stdin; EOF (the parent
    closed the pipe or died) sends this process SIGTERM, the normal clean stop."""
    import signal
    import threading

    def run():
        try:
            while os.read(0, 4096):
                pass
        except OSError:
            pass
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=run, name="exit-with-parent", daemon=True).start()


def _parse_link_args(command, argv):
    import argparse

    parser = argparse.ArgumentParser(
        prog="agentmon " + command,
        description=("Print the service link (holds the access code)." if command == "url"
                     else "Open the service link in the default browser."))
    parser.add_argument("--token-file", default=None, metavar="PATH",
                        help="saved access code file (default "
                             "~/Library/Application Support/AI Agent Monitoring/token)")
    return parser.parse_args(argv)


def service_url(token: str, port: int = SERVICE_PORT) -> str:
    return "http://127.0.0.1:%d/?t=%s" % (port, token)


def _load_token(path):
    from ai_agent_monitoring.tokenstore import TokenFileError, load_or_create

    try:
        return load_or_create(path)
    except TokenFileError as exc:
        sys.stderr.write("agentmon: %s\n" % exc)
        return None


def _remove(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def write_open_file(folder: str, url: str) -> str:
    """Write a 0600 `open.html` redirecting to `url` in the (already checked 0700)
    token folder; an old one (from a run that did not clean up) is replaced."""
    path = os.path.join(folder, OPEN_FILE)
    _remove(path)
    page = ('<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
            '<meta http-equiv="refresh" content="0;url=%s"><title>AI Agent Monitoring</title>'
            '<a href="%s">Open AI Agent Monitoring</a>\n' % (url, url))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, page.encode("ascii"))
    finally:
        os.close(fd)
    return path


def _link_command(command, argv, runner=None, sleep=None) -> int:
    args = _parse_link_args(command, argv)
    token = _load_token(args.token_file)
    if token is None:
        return 1
    url = service_url(token)
    if command == "url":
        sys.stdout.write(url + "\n")
        sys.stdout.flush()
        return 0
    import subprocess
    import time

    from ai_agent_monitoring.tokenstore import default_path

    folder = os.path.dirname(os.path.abspath(os.path.expanduser(args.token_file or default_path())))
    try:
        page = write_open_file(folder, url)
    except OSError:
        sys.stderr.write("agentmon: could not open the link (try 'agentmon url')\n")
        return 1
    run = runner or subprocess.run
    try:
        try:
            # The file path goes on the command line, never the link with its token.
            res = run([OPEN_BIN, page], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, check=False)
            code = res.returncode
        except (OSError, subprocess.SubprocessError):
            code = -1
        if code == 0:
            (sleep or time.sleep)(OPEN_FILE_LIFETIME)   # let the browser read it
    finally:
        _remove(page)
    if code != 0:
        sys.stderr.write("agentmon: could not open the link (try 'agentmon url')\n")
        return 1
    return 0


def listener_is_mine(port: int, runner=None) -> bool:
    """True only if `lsof` lists a TCP listener on `port` owned by the current user.

    Without root, lsof does not show other users' sockets, so another user's
    listener (or any lsof failure) gives False: fail closed, no token is sent.
    """
    import subprocess

    run = runner or subprocess.run
    try:
        res = run([LSOF_BIN, "-nP", "-iTCP:%d" % port, "-sTCP:LISTEN", "-Fu"], stdin=subprocess.DEVNULL,
                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    me = str(os.geteuid())
    for line in (res.stdout or b"").decode("ascii", "replace").splitlines():
        if line.startswith("u") and line[1:] == me:
            return True
    return False


def probe(port: int, token: str, timeout: float = PROBE_TIMEOUT, owner_check=None) -> str:
    """Who holds 127.0.0.1:<port>?  "self" (a working AI Agent Monitoring that
    accepts this token), "none" (nothing listening) or "other".

    The token is sent only after `owner_check(port)` (default: lsof) shows the
    listener belongs to the current user.
    """
    import socket

    try:
        socket.create_connection(("127.0.0.1", port), timeout=timeout).close()
    except ConnectionRefusedError:
        return "none"
    except OSError:
        return "other"
    if not (owner_check or listener_is_mine)(port):
        return "other"
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    except OSError:
        return "other"
    try:
        sock.settimeout(timeout)
        sock.sendall(("GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-Token: %s\r\n"
                      "Connection: close\r\n\r\n" % (port, token)).encode("ascii"))
        data = b""
        while len(data) < 8192:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
    except OSError:
        return "other"
    finally:
        sock.close()
    head, sep, body = data.partition(b"\r\n\r\n")
    if not sep or not head.startswith((b"HTTP/1.1 200 ", b"HTTP/1.0 200 ")):
        return "other"
    import json

    try:
        info = json.loads(body.decode("utf-8"))
    except ValueError:
        return "other"
    from ai_agent_monitoring.server import APP_ID

    if isinstance(info, dict) and info.get("ok") is True and info.get("app") == APP_ID:
        return "self"
    return "other"


def _other_tools(value):
    if value is None:
        return None
    names = []
    for part in value.split(","):
        name = part.strip().lower()
        if name and name not in names:
            names.append(name[:64])
    return tuple(names[:32])


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in ("url", "open"):
        return _link_command(argv[0], argv[1:])
    args = _parse_args(argv)
    claude_dir = os.path.abspath(os.path.expanduser(args.claude_dir))
    port = args.port if args.port is not None else (SERVICE_PORT if args.service else DEV_PORT)

    from ai_agent_monitoring.server import NoFreePortError, create_server

    opts = dict(claude_dir=claude_dir, verbose=args.verbose, other_tools=_other_tools(args.other_tools))
    if args.service:
        token = _load_token(args.token_file)
        if token is None:
            return 1
        server = None
        try:
            server = create_server(port=port, token=token, tries=1, **opts)
        except NoFreePortError:
            who = probe(port, token)
            if who == "self":
                return 0        # a working monitor already serves this link
            if who == "none":   # nothing listening: old connections in TIME_WAIT
                try:
                    server = create_server(port=port, token=token, tries=1, reuse_address=True, **opts)
                except OSError:
                    server = None
        except OSError:
            server = None
        if server is None:
            sys.stderr.write("agentmon: port %d is in use by another program\n" % port)
            return 3
        line = "AI Agent Monitoring service on http://127.0.0.1:%d (link: agentmon url)\n" % server.port
    else:
        try:
            server = create_server(port=port, **opts)
        except NoFreePortError as exc:
            sys.stderr.write("agentmon: %s\n" % exc.strerror)
            return 2
        line = "AI Agent Monitoring: http://127.0.0.1:%d/?t=%s\n" % (server.port, server.token)
    import signal

    def _stop(signum, frame):
        raise KeyboardInterrupt

    # Ctrl+C and `kill` both stop cleanly, leaving nothing behind.
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    if args.service and args.exit_with_parent:
        _watch_stdin_eof()
    try:
        try:
            sys.stdout.write(line)
            sys.stdout.flush()
        except (OSError, ValueError):
            if not args.service:
                raise
            # The menu app may not read our stdout; a closed pipe must not stop the service.
            try:
                os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
            except OSError:
                pass
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
