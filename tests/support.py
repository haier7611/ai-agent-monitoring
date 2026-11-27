"""Shared test helpers. Tests never touch the real ~/.claude."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(TESTS_DIR)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from fixtures.make_fixtures import build  # noqa: E402


class FixtureDir:
    """A synthetic ~/.claude in a fresh temp dir; remove() deletes it."""

    def __init__(self, **kwargs):
        self.path = tempfile.mkdtemp(prefix="agentmon-test-")
        self.root = os.path.join(self.path, "claude")
        self.info = build(self.root, **kwargs)

    def remove(self):
        shutil.rmtree(self.path, ignore_errors=True)


def child_env() -> dict:
    """Environment for a child `python -m ai_agent_monitoring` run with cwd=REPO_ROOT.

    No PYTHONPATH: the package must run straight from the checkout, no pip install.
    """
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONSTARTUP", None)
    return env


def free_port_block(count: int):
    """Return (base, sockets): `count` consecutive 127.0.0.1 ports, each held by a
    listening socket so nothing else can take them. Caller closes the sockets."""
    import random
    import socket

    rng = random.Random()
    for _ in range(200):
        base = rng.randrange(20000, 60000)
        held = []
        try:
            for port in range(base, base + count):
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                held.append(s)
                s.bind(("127.0.0.1", port))
                s.listen(1)
            return base, held
        except OSError:
            for s in held:
                s.close()
    raise RuntimeError("could not find a block of free ports")
