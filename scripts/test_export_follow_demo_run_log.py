#!/usr/bin/env python3
"""The demo's run is the export of its saved simulation trace, and holds what it claims (#898)."""

from __future__ import annotations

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

    def test_the_run_is_the_export_of_the_saved_trace(self):
        header = self.saved[0]
        records = export.build(export.read_trace(FOLDER / "probe.txt.gz"), export.SLOTS, seed=header["seed"],
                               git_commit=header["git_commit"], date_utc=header["date_utc"])
        records = run_log.trim_run_log(records, max_edges_per_window=4096, max_bytes=export.MAX_BYTES)
        self.assertEqual(run_log.format_jsonl(records), (FOLDER / "run.jsonl").read_text(encoding="utf-8"))

    def test_it_is_publishable_and_holds_a_switch_with_all_three_times(self):
        self.assertTrue(check_run_log.check_log((FOLDER / "run.jsonl").read_text(encoding="utf-8"), publish=True,
                                                max_bytes=export.MAX_BYTES).ok)
        windows, _ = check_run_log.recompute_metrics(self.saved)
        full = [w for w in windows if None not in (w.rejection_ns, w.acceptance_ns, w.conversation_ns)]
        self.assertTrue(full)
        self.assertEqual(self.saved[0]["source_kind"], "simulation")


if __name__ == "__main__":
    unittest.main()
