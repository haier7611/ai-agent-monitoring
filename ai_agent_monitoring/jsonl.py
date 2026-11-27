"""Incremental JSONL reading and byte-slice sniffing (spec 5.4).

`TailReader` keeps `(device, inode, offset)` for one file and reads only the
bytes appended since the last call. It never holds a whole long line: a line
over MAX_LINE bytes is handed to the sink as its first HEAD bytes and its last
TAIL bytes only (real journal `result` and transcript lines can be megabytes).
A partial last line (no newline yet) is not handed over; the offset stays at
the last newline so it is read again, whole, once it is finished. A partial
line already over MAX_LINE is not re-read: its head and tail so far are kept
(at most HEAD + TAIL bytes) and reading continues after it. A replaced
file (other inode) or a shrunk one resets the offset to 0 and tells the sink.

The sniffers pull small facts (usage, model, message id, timestamps) out of a
line by byte search, so whole lines are never parsed just to find them.
"""

from __future__ import annotations

import os
import re
import stat

MAX_LINE = 256 * 1024     # longer lines are not parsed (spec 5.4)
HEAD = 4096               # bytes kept from the start of a long line
TAIL = 64 * 1024          # bytes kept from the end of a long line (usage sits there)
CHUNK = 64 * 1024


class TailReader:
    """Reads appended lines of one file through an FsGuard.

    The sink gets `reset()`, `line(data)` (a whole line up to MAX_LINE bytes,
    no newline) and `long_line(head, tail)`.
    """

    __slots__ = ("path", "dev", "ino", "offset", "seen_size", "bytes_read", "mtime", "exists",
                 "skip_head", "skip_tail")

    def __init__(self, path: str):
        self.path = path
        self.dev = self.ino = None
        self.offset = 0
        self.seen_size = -1
        self.bytes_read = 0     # total bytes read from disk (tests count it)
        self.mtime = None
        self.exists = False
        self.skip_head = None   # head of a long line still being written (None = none)
        self.skip_tail = b""

    def _forget(self):
        self.dev = self.ino = None
        self.offset = 0
        self.seen_size = -1
        self.skip_head = None
        self.skip_tail = b""

    def read(self, guard, sink) -> bool:
        """Read what was appended. Returns True if the sink got anything (or a reset)."""
        try:
            st = os.stat(self.path, follow_symlinks=False)
            ok = stat.S_ISREG(st.st_mode)
        except OSError:
            ok = False
        if not ok:
            self.exists = False
            self.mtime = None
            if self.ino is not None:
                self._forget()
                sink.reset()
                return True
            return False
        self.exists = True
        self.mtime = st.st_mtime
        changed = False
        if self.ino is not None and ((st.st_dev, st.st_ino) != (self.dev, self.ino)
                                     or st.st_size < self.offset):
            self._forget()
            sink.reset()
            changed = True
        if self.ino is not None and st.st_size == self.seen_size:
            return changed
        try:
            fh = guard.open_read(self.path)
        except (OSError, PermissionError):
            return changed
        with fh:
            fst = os.fstat(fh.fileno())
            if self.ino is not None and (fst.st_dev, fst.st_ino) != (self.dev, self.ino):
                self._forget()   # replaced between stat and open
                sink.reset()
                changed = True
            self.dev, self.ino = fst.st_dev, fst.st_ino
            limit = fst.st_size
            if limit < self.offset:
                self.offset = 0
                self.skip_head, self.skip_tail = None, b""
                sink.reset()
                changed = True
            if limit > self.offset:
                fh.seek(self.offset)
                changed = self._consume(fh, limit, sink) or changed
            self.seen_size = limit
        return changed

    def _consume(self, fh, limit: int, sink) -> bool:
        pos = self.offset
        buf = bytearray()
        skipping = self.skip_head is not None
        head = self.skip_head or b""
        tail = bytearray(self.skip_tail)
        self.skip_head, self.skip_tail = None, b""
        handed = False
        while pos < limit:
            chunk = fh.read(min(CHUNK, limit - pos))
            if not chunk:
                break
            self.bytes_read += len(chunk)
            base = pos
            pos += len(chunk)
            start = 0
            while True:
                nl = chunk.find(b"\n", start)
                if nl < 0:
                    piece = chunk[start:]
                    if skipping:
                        tail += piece
                        if len(tail) > TAIL:
                            del tail[:-TAIL]
                    else:
                        buf += piece
                        if len(buf) > MAX_LINE:
                            skipping = True
                            head = bytes(buf[:HEAD])
                            tail = buf[-TAIL:]
                            buf = bytearray()
                    break
                piece = chunk[start:nl]
                if skipping:
                    tail += piece
                    if len(tail) > TAIL:
                        del tail[:-TAIL]
                    sink.long_line(head, bytes(tail))
                    skipping, head, tail = False, b"", bytearray()
                else:
                    if buf:
                        buf += piece
                        data = bytes(buf)
                        buf = bytearray()
                    else:
                        data = piece
                    if len(data) > MAX_LINE:
                        sink.long_line(data[:HEAD], data[-TAIL:])
                    elif data.strip():
                        sink.line(data)
                handed = True
                start = nl + 1
                self.offset = base + nl + 1
        if skipping:
            # A long line still being written: keep its head and tail, go on after it.
            self.skip_head, self.skip_tail = head, bytes(tail)
            self.offset = pos
        return handed


# --- sniffers ------------------------------------------------------------------

_USAGE_KEY = b'"usage":{"input_tokens":'
_MSG = re.compile(rb'"message":\{"model":"([^"\\]{1,100})","id":"([^"\\]{1,100})"')
_TS = re.compile(rb'"timestamp":"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(\.\d{1,9})?Z"')


def object_slice(data: bytes, start: int) -> bytes:
    """The JSON object starting at data[start] == '{', or b"" if it does not end in `data`."""
    depth = 0
    in_str = False
    esc = False
    i = start
    n = len(data)
    while i < n:
        c = data[i]
        if in_str:
            if esc:
                esc = False
            elif c == 0x5C:      # backslash
                esc = True
            elif c == 0x22:      # quote
                in_str = False
        elif c == 0x22:
            in_str = True
        elif c == 0x7B:          # {
            depth += 1
        elif c == 0x7D:          # }
            depth -= 1
            if depth == 0:
                return data[start:i + 1]
        i += 1
        if i - start > 65536:    # a usage object is a few hundred bytes
            return b""
    return b""


def _int(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def sniff_usage(data: bytes):
    """(input, output, cache_read, cache_write) from the last real `usage` object, or None.

    The pattern `"usage":{"input_tokens":` only matches real keys: inside a JSON
    string the quotes would be escaped.
    """
    import json

    i = data.rfind(_USAGE_KEY)
    if i < 0:
        return None
    raw = object_slice(data, i + 8)
    if not raw:
        return None
    try:
        u = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(u, dict):
        return None
    return (_int(u.get("input_tokens")), _int(u.get("output_tokens")),
            _int(u.get("cache_read_input_tokens")), _int(u.get("cache_creation_input_tokens")))


def sniff_model_id(head: bytes):
    """(model, message id) of an assistant line from its first bytes, or (None, None)."""
    m = _MSG.search(head)
    if not m:
        return None, None
    return m.group(1).decode("utf-8", "replace"), m.group(2)


def _days_from_civil(y: int, m: int, d: int) -> int:
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def sniff_timestamp(data: bytes):
    """Epoch seconds of the first `"timestamp":"...Z"` in `data`, or None."""
    m = _TS.search(data)
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
    if not (1 <= mo <= 12 and 1 <= d <= 31 and h < 24 and mi < 60 and s < 62):
        return None
    frac = float(m.group(7)) if m.group(7) else 0.0
    return _days_from_civil(y, mo, d) * 86400 + h * 3600 + mi * 60 + s + frac
