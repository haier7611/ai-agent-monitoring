"""jsonl.py: tail reader (offsets, partial lines, long lines, resets) and sniffers."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest

import support  # noqa: F401  (sets sys.path)
from ai_agent_monitoring import jsonl
from ai_agent_monitoring.fsguard import FsGuard


class Sink:
    def __init__(self):
        self.lines, self.longs, self.resets = [], [], 0

    def reset(self):
        self.resets += 1
        self.lines, self.longs = [], []

    def line(self, data):
        self.lines.append(data)

    def long_line(self, head, tail):
        self.longs.append((head, tail))


class TailReaderTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="agentmon-jsonl-")
        self.guard = FsGuard(self.dir)
        self.path = os.path.join(self.dir, "log.jsonl")
        self.reader = jsonl.TailReader(self.path)
        self.sink = Sink()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, data, mode="ab"):
        with open(self.path, mode) as fh:
            fh.write(data)

    def read(self):
        return self.reader.read(self.guard, self.sink)

    def test_missing_file(self):
        self.assertFalse(self.read())
        self.assertEqual(self.reader.bytes_read, 0)

    def test_appends_and_partial_last_line(self):
        self.write(b'{"a":1}\n{"b":')
        self.assertTrue(self.read())
        self.assertEqual(self.sink.lines, [b'{"a":1}'])
        self.assertEqual(self.reader.offset, 8)
        before = self.reader.bytes_read
        self.assertFalse(self.read())                       # nothing new: no bytes read
        self.assertEqual(self.reader.bytes_read, before)
        self.write(b'2}\n\n{"c":3}\n')
        self.assertTrue(self.read())
        self.assertEqual(self.sink.lines, [b'{"a":1}', b'{"b":2}', b'{"c":3}'])
        self.assertEqual(self.reader.offset, os.path.getsize(self.path))
        before = self.reader.bytes_read
        self.assertFalse(self.read())
        self.assertEqual(self.reader.bytes_read, before)

    def test_truncated_tail_never_finished_is_not_reread(self):
        self.write(b'{"a":1}\n{"trunc')
        self.read()
        before = self.reader.bytes_read
        for _ in range(3):
            self.assertFalse(self.read())
        self.assertEqual(self.reader.bytes_read, before)
        self.assertEqual(self.sink.lines, [b'{"a":1}'])

    def test_long_line_gives_head_and_tail_only(self):
        big = b'{"type":"result","agentId":"a1",' + b'"x":"' + b"y" * (3 * 1024 * 1024) + b'","end":"Z"}'
        self.write(b'{"s":1}\n' + big + b'\n{"s":2}\n')
        self.read()
        self.assertEqual(self.sink.lines, [b'{"s":1}', b'{"s":2}'])
        self.assertEqual(len(self.sink.longs), 1)
        head, tail = self.sink.longs[0]
        self.assertEqual(head, big[:jsonl.HEAD])
        self.assertEqual(tail, big[-jsonl.TAIL:])

    def test_line_at_limit_is_whole(self):
        line = b"x" * jsonl.MAX_LINE
        self.write(line + b"\n" + b"y" * (jsonl.MAX_LINE + 1) + b"\n")
        self.read()
        self.assertEqual(self.sink.lines, [line])
        self.assertEqual(len(self.sink.longs), 1)

    def test_long_partial_line_completed_later(self):
        part = b'{"type":"result","agentId":"a2","r":"' + b"z" * (400 * 1024)
        self.write(part)
        self.read()
        self.assertEqual((self.sink.lines, self.sink.longs), ([], []))
        self.assertEqual(self.reader.bytes_read, len(part))
        # still growing: only the new bytes are read, never the line again
        self.write(b"w" * (300 * 1024))
        self.read()
        self.assertEqual(self.sink.longs, [])
        self.assertEqual(self.reader.bytes_read, len(part) + 300 * 1024)
        self.write(b'"}\n{"s":3}\n')
        self.read()
        self.assertEqual(self.reader.bytes_read, os.path.getsize(self.path))
        self.assertEqual(len(self.sink.longs), 1)
        head, tail = self.sink.longs[0]
        self.assertEqual(head, part[:jsonl.HEAD])
        self.assertEqual(len(tail), jsonl.TAIL)
        self.assertTrue(tail.endswith(b'w"}'))
        self.assertEqual(self.sink.lines, [b'{"s":3}'])

    def test_long_partial_line_then_file_replaced(self):
        self.write(b"q" * (300 * 1024))
        self.read()
        tmp = self.path + ".new"
        with open(tmp, "wb") as fh:
            fh.write(b'{"n":1}\n')
        os.replace(tmp, self.path)
        self.read()
        self.assertEqual((self.sink.lines, self.sink.longs, self.sink.resets), ([b'{"n":1}'], [], 1))

    def test_long_line_ending_inside_one_chunk(self):
        """The newline arrives in the chunk that pushes the buffered line over
        MAX_LINE: still head + tail only, never the whole line."""
        line = b"L" + b"m" * (jsonl.MAX_LINE + 98) + b"E"
        self.assertEqual(len(line) % jsonl.CHUNK, 100)  # buffer is exactly MAX_LINE before the last chunk
        self.write(line + b"\n")
        self.read()
        self.assertEqual(self.sink.lines, [])
        self.assertEqual(len(self.sink.longs), 1)
        head, tail = self.sink.longs[0]
        self.assertEqual(head, line[:jsonl.HEAD])
        self.assertEqual(tail, line[-jsonl.TAIL:])

    def test_shrink_resets(self):
        self.write(b'{"a":1}\n{"b":2}\n')
        self.read()
        self.write(b'{"n":1}\n', mode="wb")
        self.assertTrue(self.read())
        self.assertEqual(self.sink.resets, 1)
        self.assertEqual(self.sink.lines, [b'{"n":1}'])

    def test_replaced_file_resets(self):
        self.write(b'{"a":1}\n')
        self.read()
        tmp = self.path + ".new"
        with open(tmp, "wb") as fh:
            fh.write(b'{"b":1}\n{"b":2}\n')
        os.replace(tmp, self.path)
        self.assertTrue(self.read())
        self.assertEqual(self.sink.resets, 1)
        self.assertEqual(self.sink.lines, [b'{"b":1}', b'{"b":2}'])

    def test_deleted_file_resets(self):
        self.write(b'{"a":1}\n')
        self.read()
        os.remove(self.path)
        self.assertTrue(self.read())
        self.assertEqual(self.sink.resets, 1)
        self.assertFalse(self.reader.exists)

    def test_symlink_is_not_followed(self):
        outside = tempfile.mkdtemp(prefix="agentmon-out-")
        try:
            target = os.path.join(outside, "secret.jsonl")
            with open(target, "wb") as fh:
                fh.write(b'{"secret":1}\n')
            os.symlink(target, self.path)
            self.assertFalse(self.read())
            self.assertEqual(self.reader.bytes_read, 0)
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_opens_go_through_the_guard(self):
        calls = []
        real = self.guard.open_read

        def spy(path):
            calls.append(path)
            return real(path)
        self.guard.open_read = spy
        self.write(b'{"a":1}\n')
        self.read()
        self.read()
        self.assertEqual(calls, [self.path])


class SnifferTests(unittest.TestCase):
    def test_usage_from_real_key_only(self):
        usage = {"input_tokens": 3, "cache_creation_input_tokens": 40, "cache_read_input_tokens": 500,
                 "output_tokens": 7, "server_tool_use": {"web_search_requests": 0}, "iterations": [{"a": "}"}]}
        line = json.dumps({"message": {"model": "m", "id": "msg_1", "content": [
            {"type": "text", "text": '"usage":{"input_tokens":999}'}], "usage": usage},
            "type": "assistant"}, separators=(",", ":")).encode()
        self.assertEqual(jsonl.sniff_usage(line), (3, 7, 500, 40))
        self.assertIsNone(jsonl.sniff_usage(b'{"text":"no usage here"}'))
        self.assertIsNone(jsonl.sniff_usage(b'"usage":{"input_tokens":1,'))   # cut off
        self.assertEqual(jsonl.sniff_usage(b'"usage":{"input_tokens":"x","output_tokens":true}'), (0, 0, 0, 0))

    def test_object_slice_handles_strings(self):
        data = b'xx{"a":"}{\\"","b":{"c":1}}tail'
        self.assertEqual(jsonl.object_slice(data, 2), b'{"a":"}{\\"","b":{"c":1}}')
        self.assertEqual(jsonl.object_slice(b'{"a":1', 0), b"")

    def test_model_and_id(self):
        head = b'{"parentUuid":null,"message":{"model":"claude-opus-5-5","id":"msg_01ab","type":"message"'
        self.assertEqual(jsonl.sniff_model_id(head), ("claude-opus-5-5", b"msg_01ab"))
        self.assertEqual(jsonl.sniff_model_id(b'{"message":{"role":"user"}}'), (None, None))

    def test_timestamp(self):
        self.assertEqual(jsonl.sniff_timestamp(b'"timestamp":"2026-11-01T00:00:00.000Z"'), 1793491200.0)
        self.assertEqual(jsonl.sniff_timestamp(b'"timestamp":"1970-01-01T00:00:01Z"'), 1.0)
        self.assertEqual(jsonl.sniff_timestamp(b'"timestamp":"2024-02-29T12:30:15.5Z"'), 1709209815.5)
        self.assertIsNone(jsonl.sniff_timestamp(b'"timestamp":"2026-13-01T00:00:00Z"'))
        self.assertIsNone(jsonl.sniff_timestamp(b'no time'))


if __name__ == "__main__":
    unittest.main()
