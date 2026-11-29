"""One `ps` snapshot -> a process table and tree (spec 4.3, 5.1).

`ps` runs once per scan, as an argv list (no shell), with a timeout. Any failure
(missing binary, non-zero exit, timeout, unreadable output) gives `None`, and the
caller shows RAM as unknown instead of crashing.
"""

from __future__ import annotations

import os
from typing import Dict, List, Optional

PS_BIN = next((p for p in ("/bin/ps", "/usr/bin/ps") if os.path.exists(p)), "/bin/ps")
PS_ARGV = (PS_BIN, "-axo", "pid=,ppid=,rss=,%cpu=,etime=,comm=")
PS_TIMEOUT = 5.0


class Proc:
    __slots__ = ("pid", "ppid", "rss_kb", "cpu", "age", "comm", "name")

    def __init__(self, pid: int, ppid: int, rss_kb: int, cpu: float, age: int, comm: str):
        self.pid = pid
        self.ppid = ppid
        self.rss_kb = rss_kb
        self.cpu = cpu
        self.age = age          # seconds since the process started (from etime)
        self.comm = comm        # as ps prints it: often a full path, may hold spaces
        self.name = proc_name(comm)


def proc_name(comm: str) -> str:
    """Lower-case basename, without the leading '-' of a login shell."""
    base = os.path.basename(comm.rstrip("/")) or comm
    return base.lstrip("-").lower()


def parse_etime(text: str) -> Optional[int]:
    """`[[dd-]hh:]mm:ss` -> seconds, or None if it does not look like an etime."""
    text = text.strip()
    days = 0
    if "-" in text:
        d, _, text = text.partition("-")
        if not d.isdigit():
            return None
        days = int(d)
    parts = text.split(":")
    if not 2 <= len(parts) <= 3 or not all(p.isdigit() for p in parts):
        return None
    nums = [int(p) for p in parts]
    if len(nums) == 2:
        nums.insert(0, 0)
    h, m, s = nums
    if m >= 60 or s >= 60:
        return None
    return days * 86400 + h * 3600 + m * 60 + s


def parse_ps(text: str) -> Dict[int, Proc]:
    """Parse `ps -axo pid=,ppid=,rss=,%cpu=,etime=,comm=` output.

    Columns are whitespace-separated with variable widths; `comm` is last and may
    contain spaces, so a line is split into at most six fields. Lines that do not
    parse are skipped.
    """
    procs = {}
    for line in text.splitlines():
        fields = line.split(None, 5)
        if len(fields) != 6:
            continue
        pid, ppid, rss, cpu, etime, comm = fields
        try:
            p = Proc(int(pid), int(ppid), int(rss), float(cpu.replace(",", ".")), 0, comm.strip())
        except ValueError:
            continue
        age = parse_etime(etime)
        if age is None or p.pid <= 0 or p.rss_kb < 0:
            continue
        p.age = age
        procs[p.pid] = p
    return procs


def run_ps(argv=PS_ARGV, timeout: float = PS_TIMEOUT) -> Optional[Dict[int, Proc]]:
    """Run ps once; None on any failure (the caller treats RAM as unknown)."""
    import subprocess

    try:
        res = subprocess.run(list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if res.returncode != 0:
        return None
    procs = parse_ps(res.stdout.decode("utf-8", "replace"))
    return procs or None


def own_rss_kb(pid=None, timeout: float = 2.0) -> Optional[int]:
    """RSS of one process in KB via `ps -o rss= -p <pid>` (one pid, not a scan); None on failure."""
    import subprocess

    pid = os.getpid() if pid is None else pid
    try:
        res = subprocess.run([PS_BIN, "-o", "rss=", "-p", str(int(pid))], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    text = res.stdout.decode("ascii", "replace").strip()
    if res.returncode != 0 or not text.isdigit():
        return None
    return int(text)


class ProcTable:
    """A snapshot with a parent -> children index."""

    def __init__(self, procs: Dict[int, Proc]):
        self.procs = procs
        self.children: Dict[int, List[int]] = {}
        for p in procs.values():
            if p.ppid != p.pid:
                self.children.setdefault(p.ppid, []).append(p.pid)
        for kids in self.children.values():
            kids.sort()

    def get(self, pid: int) -> Optional[Proc]:
        return self.procs.get(pid)

    def descendants(self, pid: int) -> List[Proc]:
        """All descendants (not the process itself), cycle-safe."""
        out, seen, stack = [], {pid}, list(self.children.get(pid, ()))
        while stack:
            c = stack.pop()
            if c in seen:
                continue
            seen.add(c)
            proc = self.procs.get(c)
            if proc is None:
                continue
            out.append(proc)
            stack.extend(self.children.get(c, ()))
        return out

    def tree_rss(self, pid: int) -> Optional[int]:
        """RSS of the process plus all descendants, in KB; None if the pid is gone."""
        root = self.procs.get(pid)
        if root is None:
            return None
        return root.rss_kb + sum(p.rss_kb for p in self.descendants(pid))

    def tree_cpu(self, pid: int) -> float:
        root = self.procs.get(pid)
        if root is None:
            return 0.0
        return round(root.cpu + sum(p.cpu for p in self.descendants(pid)), 1)
