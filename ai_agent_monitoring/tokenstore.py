"""Saved access code for service mode (spec 4.6, ADR-013, WP-09).

The token lives in `~/Library/Application Support/AI Agent Monitoring/token`
(folder 0700, file 0600) so a bookmark keeps working after restarts. It is
created once, atomically, and never logged. `--token-file PATH` points tests at
a temporary file.

Fail closed: the store refuses to use a file that is a symlink, not a regular
file, not owned by the current user, readable or writable by group/others, or
whose content is not a 22-128 character URL-safe token; and a folder that is a
symlink, not owned by the current user, or writable by group/others. It never
repairs or overwrites such a file - the user fixes it (or deletes it) and the
next start makes a new one. Error messages name the path, never the content.
"""

from __future__ import annotations

import errno
import os
import stat

DEFAULT_TOKEN_FILE = "~/Library/Application Support/AI Agent Monitoring/token"
MIN_LEN = 22
MAX_LEN = 128
_ALLOWED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


class TokenFileError(Exception):
    """The token file or its folder is unsafe or unreadable; the message is safe to print."""


def default_path() -> str:
    return os.path.expanduser(DEFAULT_TOKEN_FILE)


def valid_token(text) -> bool:
    return isinstance(text, str) and MIN_LEN <= len(text) <= MAX_LEN and all(c in _ALLOWED for c in text)


def _check_folder(folder: str) -> None:
    try:
        st = os.lstat(folder)
    except OSError as exc:
        raise TokenFileError("cannot read the token folder %s (%s)" % (folder, exc.strerror)) from None
    if stat.S_ISLNK(st.st_mode):
        raise TokenFileError("refusing the token folder %s: it is a symlink" % folder)
    if not stat.S_ISDIR(st.st_mode):
        raise TokenFileError("refusing the token folder %s: not a folder" % folder)
    if st.st_uid != os.geteuid():
        raise TokenFileError("refusing the token folder %s: owned by another user" % folder)
    if st.st_mode & 0o022:
        raise TokenFileError("refusing the token folder %s: writable by group or others (chmod 700 it)"
                             % folder)


def _read(path: str):
    """Token from an existing file; None if the file does not exist."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        if exc.errno == errno.ENOENT:
            return None
        if exc.errno in (errno.ELOOP, errno.EMLINK):
            raise TokenFileError("refusing the token file %s: it is a symlink" % path) from None
        raise TokenFileError("cannot read the token file %s (%s)" % (path, exc.strerror)) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise TokenFileError("refusing the token file %s: not a regular file" % path)
        if st.st_uid != os.geteuid():
            raise TokenFileError("refusing the token file %s: owned by another user" % path)
        if st.st_mode & 0o077:
            raise TokenFileError("refusing the token file %s: readable or writable by group or others "
                                 "(chmod 600 it)" % path)
        data = os.read(fd, MAX_LEN + 2)
    finally:
        os.close(fd)
    try:
        token = data.decode("ascii").strip()
    except UnicodeDecodeError:
        token = ""
    if not valid_token(token):
        raise TokenFileError("refusing the token file %s: content is not a valid access code "
                             "(delete it to make a new one)" % path)
    return token


def _create(path: str, token: str) -> None:
    """Write `token` to `path` atomically, never replacing an existing file.

    The token is written to a fresh 0600 temp file in the same folder, then
    hard-linked to `path` (link fails if `path` exists, so a concurrent start
    never clobbers the other's token), then the temp name is removed.
    """
    folder = os.path.dirname(path)
    tmp = os.path.join(folder, ".token.%d.%s.tmp" % (os.getpid(), os.urandom(4).hex()))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        try:
            os.fchmod(fd, 0o600)      # whatever the umask
            os.write(fd, (token + "\n").encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.link(tmp, path)
        except FileExistsError:
            pass                       # someone else won the race; the caller re-reads
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def load_or_create(path=None, make_token=None) -> str:
    """Return the saved token, creating folder and file if missing.

    Raises TokenFileError (safe message, no token) on anything unsafe.
    """
    path = os.path.abspath(os.path.expanduser(path or default_path()))
    folder = os.path.dirname(path)
    if not os.path.lexists(folder):
        try:
            os.makedirs(folder, mode=0o700, exist_ok=True)
            os.chmod(folder, 0o700)
        except OSError as exc:
            raise TokenFileError("cannot create the token folder %s (%s)" % (folder, exc.strerror)) from None
    _check_folder(folder)
    token = _read(path)
    if token is not None:
        return token
    if make_token is None:
        from ai_agent_monitoring.server import new_token as make_token
    try:
        _create(path, make_token())
    except OSError as exc:
        raise TokenFileError("cannot create the token file %s (%s)" % (path, exc.strerror)) from None
    token = _read(path)
    if token is None:
        raise TokenFileError("cannot create the token file %s" % path)
    return token
