"""Damage the archived transport and check the independent grader fails closed."""
import copy
import json
import unittest

from bundle import combine
from recognize import ROOT, banks, decode, sources, stimulus, unpack, verify
from engine import Trace


class Recognition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = json.loads((ROOT / "site/sample/recognition.json").read_text())
        cls.board = cls.bundle["boards"][0]

    def test_complete(self):
        self.assertEqual(self.bundle, combine(self.bundle["boards"], self.bundle["pixels"]))
        results = verify(self.board)
        self.assertEqual(results["limit"]["status"], "limit")
        self.assertEqual(results["silence"]["status"], "unknown")
        count = prefix = 0
        for item in results.values():
            if item["status"] == "ok":
                events = item["records"][1:]
                self.assertLess(events[0][0], item["tick"])
                self.assertGreater(events[0][2], item["tick"])
                self.assertGreater(events[-1][0], item["tick"])
                count += len(events)
                prefix += sum(t <= item["tick"] for t, _, _ in events)
        self.assertEqual((count, prefix), (322, 137))

    def test_repaired_checksum_cannot_hide_corrupt_replay(self):
        report = copy.deepcopy(self.board)
        # Flip a pin in one state and repair the page XOR. This must fail
        # when the real output sequence is compared with the expected data.
        raw = report["cases"]["uart"]
        page = bytearray.fromhex(raw["pages"][0])
        page[8 + 7*5] ^= 0x10
        page[-1] ^= 0x10
        raw["pages"][0] = page.hex()
        with self.assertRaises((AssertionError, ValueError)):
            verify(report)

    def test_missing_and_duplicate(self):
        images = banks()
        case = dict(sources())["uart"]
        trace = unpack(self.board["cases"]["uart"], images, stimulus(case, 0))
        # Remove one full report, then replay it twice with a new emission
        # time but the original timestamp. Both violate the recovered log.
        markers = [i for i, e in enumerate(trace.events) if e[1] == 0xA5]
        start, end = markers[0:2]
        for replacement in ([], trace.events[start:end] * 2):
            events = trace.events[:start] + replacement + trace.events[end:]
            if replacement:
                events = [(n + (26 if i >= end else 0), *rest)
                          for i, (n, *rest) in enumerate(events)]
            with self.assertRaises(ValueError):
                decode(Trace(events), images)


if __name__ == "__main__":
    unittest.main()
