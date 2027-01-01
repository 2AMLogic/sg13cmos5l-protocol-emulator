#!/usr/bin/env python3
"""The demo's run is the export of its saved simulation trace, and holds what it claims (#898)."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "site" / "home")]

import build  # noqa: E402
import check_run_log  # noqa: E402
import export_follow_demo_run_log as export  # noqa: E402
import run_log  # noqa: E402

FOLDER = ROOT / "verification/records/fpga-follow-demo/artifacts" / build.DEMO


class DemoRunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved = run_log.read_run_log(FOLDER / "run.jsonl")
        cls.rows = export.read_trace(FOLDER / "probe.txt.gz")

    def test_the_run_is_the_export_of_the_saved_trace(self):
        header = self.saved[0]
        records = export.build(self.rows, export.SLOTS, seed=header["seed"],
                               git_commit=header["git_commit"], date_utc=header["date_utc"])
        self.assertEqual(run_log.format_jsonl(records), (FOLDER / "run.jsonl").read_text(encoding="utf-8"))

    def test_it_is_publishable_and_holds_a_switch_with_all_three_times(self):
        self.assertTrue(check_run_log.check_log((FOLDER / "run.jsonl").read_text(encoding="utf-8"), publish=True,
                                                max_bytes=export.MAX_BYTES).ok)
        windows, _ = check_run_log.recompute_metrics(self.saved)
        full = [w for w in windows if None not in (w.rejection_ns, w.acceptance_ns, w.conversation_ns)]
        self.assertTrue(full)
        self.assertEqual(self.saved[0]["source_kind"], "simulation")

    def attempts(self):
        """[[(t ns, right?) per attempt] per slot], read from board A's result pins alone."""
        origin = next(r[0] for r in self.rows if r[3]) - 1000
        slots, marker, result = [], 0, 0
        for t, _, _, now_marker, running, now_result, _, _ in self.rows:
            if now_marker and not marker:
                slots.append([])
            if slots and running and now_result & ~result:
                slots[-1].append((t - origin, bool(now_result & ~result & 2)))
            marker, result = now_marker, now_result
        return slots

    def test_every_attempt_shows_the_byte_sent_in_that_attempt(self):
        """The senders add 0x35 after every attempt, right or wrong. So the byte of attempt k
        follows from the slot's first byte, without using the exporter's decoding."""
        trips = {r["t_ns"]: r for r in self.saved if r["type"] == "round_trip"}
        firsts = export.follow_demo.values(export.SEED, len(export.SLOTS))
        late_successes = missing = 0
        for (kind, _), first, attempts in zip(export.SLOTS, firsts, self.attempts(), strict=True):
            mask, before = (0xFF if kind == "uart" else 0x7F), (1 if kind == "spi" else 0)
            failed = 0
            for k, (t, good) in enumerate(attempts):
                trip = trips.pop(t, None)
                if trip is None:
                    self.assertFalse(good, f"{kind} at {t} ns: a right result is missing from the log")
                    missing += 1
                else:
                    sent = (first + 0x35 * (k - before)) & mask      # an SPI reply answers the byte before
                    self.assertEqual((trip["sent_bytes"], trip["verdict"] == "ok"), ([sent], good), f"{kind} at {t} ns")
                    if good:
                        self.assertEqual(trip["reply_bytes"], [sent ^ (0xFF if kind == "i2c" else 0x5A)])
                        late_successes += failed > 0
                failed += not good
        self.assertFalse(trips, "round trips that board A never reported")
        self.assertTrue(late_successes)
        counts = [int(n) for n in re.findall(r"(\d+) (?:I2C|SPI) \(", self.saved[0]["notes"])]
        self.assertEqual(sum(counts), missing)

    def test_a_right_result_without_bytes_is_refused(self):
        idle = (15, 15)
        for kind in ("uart", "i2c", "spi"):
            rows = [(0, *idle, 0, 0, 0, 0, 0), (2000, *idle, 1, 1, 0, 0, 0), (4000, *idle, 0, 1, 2, 0, 0),
                    (4020, *idle, 0, 1, 0, 0, 0), (9000, *idle, 0, 1, 0, 1, 0)]
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "no decoded bytes"):
                export.build(rows, ((kind, 1.0),), seed=1, git_commit="0" * 40, date_utc="2026-01-01T00:00:00Z")

    def test_the_log_holds_every_captured_edge_and_no_estimate(self):
        origin = next(r[0] for r in self.rows if r[3]) - 1000
        start = next(i for i, r in enumerate(self.rows) if r[3])
        edges = [(now[0] - origin, f"{name}_{n}", now[c] >> n & 1)
                 for old, now in zip(self.rows[start:], self.rows[start + 1:])
                 for c, name in ((1, "a_to_b"), (2, "b_to_a")) for n in range(4) if (old[c] ^ now[c]) >> n & 1]
        logged = [(r["t_ns"], r["lane"], r["level"]) for r in self.saved if r["type"] == "wire_edge"]
        self.assertEqual(sorted(logged), sorted(edges))
        self.assertNotIn("dropped_edge_span", {r["type"] for r in self.saved})


if __name__ == "__main__":
    unittest.main()
