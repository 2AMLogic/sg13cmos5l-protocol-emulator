"""Keep each plotted 10BASE-T bit tied to the two archived outputs."""

from bisect import bisect_right
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "home"))
import ethernet


class EthernetPacket(unittest.TestCase):
    def setUp(self):
        self.corner = next(iter(ethernet.CORNERS))
        path = ethernet.SUITE / "artifacts" / ethernet.RECORD / (self.corner + "-protocol-report.json")
        self.report = json.loads(path.read_bytes())
        self.trace = self.report["measurements"]["eth_10bt_td_skew"]

    def test_all_characters_recover_from_both_outputs(self):
        runs = ethernet.load()
        self.assertEqual([r["skew"] for r in runs], [1271, 789, 550])
        for run in runs:
            self.assertEqual(run["message"], "HELLO JANE STREET!")
            self.assertEqual(run["bytePs"], 799968)
            for line in (0, 1):
                times = [pair[line] for pair in run["edges"]]
                self.assertEqual(times, sorted(set(times)))
                self.assertGreater(min(times), 0)
                self.assertLess(max(times), len(run["message"]) * run["bytePs"])
                for i, byte in enumerate(run["message"].encode("ascii")):
                    for j in range(8):
                        bit = (byte >> j) & 1
                        start = (8*i + j) * 99996
                        # Sample the middle of each half-bit, after the simulated delay.
                        levels = [run["initial"] ^ line ^ (bisect_right(times, start + t) % 2)
                                  for t in (24999, 74997)]
                        self.assertEqual(levels, [1 ^ bit ^ line, bit ^ line])

    def test_wrong_message(self):
        self.trace["decoded"]["payload_hex"] = "00"
        with self.assertRaisesRegex(ValueError, "receiver"):
            ethernet.payload_trace(self.report, self.corner)

    def test_stale_skew(self):
        self.trace["max_skew_ps"] -= 1
        with self.assertRaisesRegex(ValueError, "separation"):
            ethernet.payload_trace(self.report, self.corner)

    def test_missing_edge(self):
        self.trace["pairs"].pop(20)
        with self.assertRaises(ValueError):
            ethernet.payload_trace(self.report, self.corner)

    def test_no_mixing_corners(self):
        with self.assertRaisesRegex(ValueError, "timing"):
            ethernet.payload_trace(self.report, "nom_typ_1p20V_25C")

    def test_archive_digest(self):
        with patch.object(Path, "read_bytes", return_value=b"{}"):
            with self.assertRaisesRegex(ValueError, "evidence changed"):
                ethernet.load()


if __name__ == "__main__":
    unittest.main()
