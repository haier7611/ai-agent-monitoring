"""The single place that decides which files under --claude-dir may be opened.

Every later reader opens files through `FsGuard.open_read` (or checks a path
with `FsGuard.check` first). Rules (spec 5.1, 7; CLAUDE.md rule 7):

- The path, after resolving symlinks, must stay inside the Claude folder.
- Inside `sessions/` only `<digits>.json` may be opened - never `*.key`,
  `messagingSock` or anything else. Checked on the path as given AND on the
  resolved path, case-insensitively (macOS file systems usually ignore case).
- Any file named `*.key` or `messagingSock` is refused wherever it is.
- Only regular files are opened, read-only, without following a final symlink
  swapped in after the check, and without blocking on FIFOs or sockets.
"""

from __future__ import annotations

import os
import stat

_SESSION_FILE_CHARS = frozenset("0123456789")


class FsGuardError(PermissionError):
    """A path the monitor must not open."""


def _is_session_json(name: str) -> bool:
    if not name.endswith(".json"):
        return False
    stem = name[:-5]
    return bool(stem) and all(ch in _SESSION_FILE_CHARS for ch in stem)


def _forbidden_name(name: str) -> bool:
    low = name.lower()
    return low.endswith(".key") or low == "messagingsock"


class FsGuard:
    def __init__(self, root: str):
        given = os.path.normpath(os.path.abspath(os.path.expanduser(root)))
        self.root = os.path.realpath(given)
        # The root as spelt by the caller (e.g. /var/... on macOS, really
        # /private/var/...), so lexical paths built from it are recognised.
        self._lexical_roots = (given, self.root) if given != self.root else (self.root,)

    def _lexical_parts(self, path: str):
        for root in self._lexical_roots:
            parts = self._relative_parts(path, root)
            if parts is not None:
                return parts
        return None

    @staticmethod
    def _relative_parts(path: str, root: str):
        """Parts of `path` relative to `root`, or None if it lies outside."""
        try:
            rel = os.path.relpath(path, root)
        except ValueError:
            return None
        if rel == ".":
            return []
        parts = rel.split(os.sep)
        if parts[0] == os.pardir:
            return None
        return parts

    @staticmethod
    def _parts_allowed(parts) -> bool:
        if any(_forbidden_name(p) for p in parts):
            return False
        if parts and parts[0].lower() == "sessions":
            # The folder itself may be listed; inside it only <digits>.json.
            return len(parts) == 1 or (len(parts) == 2 and _is_session_json(parts[1]))
        return True

    def check(self, path: str) -> str:
        """Return the resolved absolute path if it may be read, else raise FsGuardError.

        `path` may be absolute or relative to the Claude folder.
        """
        if not isinstance(path, str) or not path or "\x00" in path:
            raise FsGuardError("refused path")
        joined = path if os.path.isabs(path) else os.path.join(self.root, path)
        lexical = os.path.normpath(joined)
        parts = self._lexical_parts(lexical)
        if parts is None or not self._parts_allowed(parts):
            raise FsGuardError("refused path")
        real = os.path.realpath(lexical)
        real_parts = self._relative_parts(real, self.root)
        if real_parts is None or not self._parts_allowed(real_parts):
            raise FsGuardError("refused path")
        return real

    def allowed(self, path: str) -> bool:
        try:
            self.check(path)
        except FsGuardError:
            return False
        return True

    def open_read(self, path: str):
        """Open an allowed regular file read-only in binary mode."""
        real = self.check(path)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(real, flags)
        except OSError as exc:
            if os.path.islink(real):
                raise FsGuardError("refused path") from None
            raise exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise FsGuardError("refused path")
            # The file may have been swapped between check and open: the opened
            # inode must be the one at the checked path.
            now = os.stat(real, follow_symlinks=False)
            if (now.st_dev, now.st_ino) != (info.st_dev, info.st_ino):
                raise FsGuardError("refused path")
            return os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
