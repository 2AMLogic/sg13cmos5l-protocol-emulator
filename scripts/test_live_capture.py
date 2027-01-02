#!/usr/bin/env python3
"""Live bench: sampling limits, the end of B's stream and who may start the boards (#901)."""
import http.client
import io
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fpga" / "icepi_zero"))
import live_capture as live  # noqa: E402
import live_demo  # noqa: E402
import check_run_log  # noqa: E402


def new_log():
    return live.make_log(True, 901, "abc1234", "2027-01-01T00:00:00Z")


def xored(data):
    return data + bytes([live.reduce(live.xor, data)])


def heartbeat(seq):
    return xored(bytes([0xB5, seq, 0, 0, 0, 0, 0x20]))


def row(tick, flags, ab, ba=0xF, status=0):
    return tick.to_bytes(3, "big") + bytes([flags << 4 | status, ab << 4 | ba])


class CaptureTest(unittest.TestCase):
    def capture(self, rows, slot=0, kind="spi"):
        capture = live.Capture(new_log())
        capture.start(slot, kind)
        capture.now, capture.midpoint, capture.bracket = 100_000, 5_000_000, 600_000
        capture.read(rows)
        return capture

    def test_marker_carries_the_levels_at_the_switch(self):
        capture = self.capture([row(16, 8, 0xB, 0x5), row(20, 4, 0xA, 0x5)])
        records = capture.log.build_records()
        self.assertTrue(check_run_log.check_log(records).ok)
        marker, edge = records[2:]
        self.assertEqual(marker["levels"], {"a_to_b_0": 1, "a_to_b_1": 1, "a_to_b_2": 0, "a_to_b_3": 1,
                                            "b_to_a_0": 1, "b_to_a_1": 0, "b_to_a_2": 1, "b_to_a_3": 0})
        self.assertEqual((edge["lane"], edge["level"], edge["t_ns"]), ("a_to_b_0", 0, 80))

    def edges(self, count):
        return [row(16, 8, 0xF)] + [row(16 + 10 * n, 4 if n == 1 else 0, 0xF ^ (n & 1)) for n in range(1, count)]

    def test_sampling_limit_without_a_reply_is_noted(self):
        capture = self.capture(self.edges(live.LANE_RECORDS - 1))
        self.assertIsNone(capture.lanes_end)
        capture = self.capture(self.edges(live.LANE_RECORDS + 3))
        event = {}
        capture.note(event)
        self.assertEqual(event, {"lanes_end": {"slot": 0, "t_ns": 10 * (live.LANE_RECORDS - 1) * 20}})
        again = {}
        capture.note(again)
        self.assertEqual(again, {})

    def test_good_reply_without_decoded_bytes_is_noted(self):
        capture = self.capture([row(16, 8, 0xF), row(20, 4, 0xE), row(30, 2, 0xE), row(40, 0, 0xF)])
        self.assertEqual(capture.lanes_end, {"slot": 0, "t_ns": 14 * 20})
        with mock.patch.object(live, "first_exchange", return_value=(0, 0x5A)):
            capture = self.capture([row(16, 8, 0xF), row(20, 4, 0xE), row(30, 2, 0xE)])
        self.assertIsNone(capture.lanes_end)


class FakeLink:
    """Board A with one marker in its log."""
    def __init__(self, _, serial):
        pass

    def all(self, commands):
        return [b""] * len(commands)

    def once(self, command, _):
        return xored(b"\x5a\x09" + (100).to_bytes(4, "big") + b"\x00") if command == live.LIVE_A[0] else b""

    def read_log(self, cursor):
        return [row(16, 8, 0xF)][cursor:]


class FakePort:
    """Each read returns at most one chunk. With none left it times out."""
    def __init__(self, chunks=()):
        self.chunks = list(chunks)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def write(self, data):
        pass

    def read(self, count):
        if not self.chunks:
            return b""
        chunk = self.chunks.pop(0)
        if len(chunk) > count:
            self.chunks.insert(0, chunk[count:])
        return chunk[:count]


class EndOfStreamTest(unittest.TestCase):
    def run_bench(self, chunks):
        events = []
        ports = {"a": FakePort(), "b": FakePort(chunks)}
        with mock.patch.multiple(live.demo, Link=FakeLink, load_b=mock.DEFAULT, log_records=lambda rows: rows,
                                 decode_status=lambda _: {}), \
                mock.patch.object(live.demo.C, "check_exec_started"), \
                mock.patch.object(live.demo.runner, "open_serial_port", side_effect=lambda port, *_: ports[port]):
            ok = live.run({"a": "a", "b": "b"}, new_log(), ["spi"], 0, lambda batch, _=None: events.extend(batch),
                          simulated=False)
        return ok, events

    def test_split_final_frame_may_finish(self):
        frame = heartbeat(1)
        for chunks in ([frame], [frame[:1], frame[1:]], [frame[:7], frame[7:]], [frame[:3], frame[3:5], frame[5:]]):
            chunks = [heartbeat(0) + chunks[0], *chunks[1:]]
            with self.subTest(chunks=chunks):
                ok, events = self.run_bench(chunks)
                self.assertTrue(ok, events[-1])
                self.assertEqual([e["type"] for e in events], ["header", "protocol_switch", "marker_pulse"])

    def test_truncated_final_frame_is_a_disconnect(self):
        for size in (1, 7):
            for before in (b"", heartbeat(0)):
                with self.subTest(size=size, before=before):
                    ok, events = self.run_bench([before + heartbeat(len(before) // 8)[:size]])
                    self.assertFalse(ok)
                    self.assertEqual((events[-1]["type"], events[-1]["board"], events[-1]["reason"]),
                                     ("board_disconnect", "b", "B report cut short"))

    def test_damaged_completion_is_a_disconnect(self):
        frame = heartbeat(0)
        ok, events = self.run_bench([frame[:7], b"\x00"])
        self.assertFalse(ok)
        self.assertEqual((events[-1]["type"], events[-1]["board"]), ("board_disconnect", "b"))


class QuietHandler(live_demo.Handler):
    def log_message(self, *_):
        pass


class StartTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        self.server.feed = live_demo.Feed(io.StringIO())
        self.server.feed.finish()
        self.server.token = "secret"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        self.addCleanup(connection.close)
        connection.request("GET", path, headers={k.replace("_", "-"): v for k, v in headers.items()})
        response = connection.getresponse()
        response.read()
        return response.status

    def test_only_the_printed_page_starts_the_boards(self):
        good = "/stream?token=secret"
        for path, headers in (("/stream", {}), ("/stream?token=", {}), ("/stream?token=wrong", {}),
                              ("/stream?token=%C3%A9", {}), (good, {"Sec_Fetch_Site": "cross-site"}),
                              (good, {"Sec_Fetch_Site": "same-site"}), (good, {"Origin": "http://example.com"}),
                              (good, {"Host": "example.com"})):
            with self.subTest(path=path, headers=headers):
                self.assertEqual(self.get(path, **headers), 403)
                self.assertFalse(self.server.feed.ready.is_set())
        self.assertEqual(self.get("/run.jsonl", Sec_Fetch_Site="cross-site"), 403)
        self.assertEqual(self.get("/run.jsonl"), 200)
        self.assertFalse(self.server.feed.ready.is_set())
        self.assertEqual(self.get(good, Sec_Fetch_Site="same-origin"), 200)
        self.assertTrue(self.server.feed.ready.is_set())


if __name__ == "__main__":
    unittest.main()
