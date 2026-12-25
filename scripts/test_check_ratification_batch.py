#!/usr/bin/env python3
"""Self-test for scripts/check_ratification_batch.py.

Run: python3 scripts/test_check_ratification_batch.py
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_ratification_batch as crb  # noqa: E402

STATES = {
    "0001": "ratified",
    "0005": "proposed",
    "0012": "proposed",
    "0006": "other",
}


class CitationsCheck(unittest.TestCase):
    def test_cited_ratified_passes_with_uncited_proposed_and_other(self):
        errs = crb.check(STATES, {"0001": {"rtl/protocol_core.v", "src/tt_um_top.v"}})
        self.assertEqual(errs, [])

    def test_uncited_proposed_records_need_no_worksheet_entry(self):
        states = {
            "0001": "ratified",
            "0011": "proposed",
            "0029": "proposed",
            "0030": "proposed",
            "0032": "proposed",
            "0099": "proposed",
        }
        self.assertEqual(crb.check(states, {"0001": {"rtl/protocol_core.v"}}), [])
        self.assertEqual(crb.check(states, {}), [])

    def test_cited_proposed_in_rtl_or_src_fails(self):
        errs = crb.check(
            STATES,
            {"0005": {"rtl/protocol_core.v"}, "0012": {"src/tt_um_top.v"}},
        )
        self.assertEqual(len(errs), 2, errs)
        self.assertTrue(
            any(
                "DR 0005 is cited" in e and "Proposed" in e and "not Ratified" in e
                for e in errs
            ),
            errs,
        )
        self.assertTrue(
            any(
                "DR 0012 is cited" in e
                and "src/tt_um_top.v" in e
                and "not Ratified" in e
                for e in errs
            ),
            errs,
        )

    def test_cited_recorded_or_other_non_ratified_fails(self):
        errs = crb.check(STATES, {"0006": {"rtl/protocol_core.v"}})
        self.assertEqual(len(errs), 1, errs)
        self.assertTrue(
            any("DR 0006 is cited" in e and "not Ratified" in e for e in errs),
            errs,
        )

    def test_cited_missing_record_fails(self):
        errs = crb.check(STATES, {"0099": {"src/tt_um_top.v"}})
        self.assertEqual(len(errs), 1, errs)
        self.assertTrue(
            any("DR 0099 is cited" in e and "no such record exists" in e for e in errs),
            errs,
        )

    def test_retired_worksheet_api_and_batch_path_arg_removed(self):
        for retired in ("split_row", "batch_items", "RECOMMENDATIONS", "DEFAULT_BATCH"):
            self.assertFalse(hasattr(crb, retired), f"{retired} should be removed")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                crb.main(["spec/ratification-batch-2.md"])
        self.assertNotEqual(cm.exception.code, 0)

    def test_temp_tree_load_and_check_without_batch_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dr_dir = root / "spec" / "decision-records"
            rtl_dir = root / "rtl"
            src_dir = root / "src"
            dr_dir.mkdir(parents=True)
            rtl_dir.mkdir()
            src_dir.mkdir()

            (dr_dir / "0001-isa.md").write_text(
                "# 0001\nStatus: **Ratified** — PR #242\n", encoding="utf-8"
            )
            (dr_dir / "0029-eth.md").write_text(
                "# 0029\nStatus: **Proposed 2026-12-24.**\n", encoding="utf-8"
            )
            (rtl_dir / "core.v").write_text("// Implements DR 0001\n", encoding="utf-8")
            (src_dir / "top.v").write_text(
                "// Top wrapper for DR-0001\n", encoding="utf-8"
            )
            os.symlink("../rtl/core.v", src_dir / "core_link.v")

            states = crb.load_states(dr_dir)
            cited = crb.load_citations(root)
            self.assertEqual(cited, {"0001": {"rtl/core.v", "src/top.v"}})
            self.assertEqual(crb.check(states, cited), [])

            (src_dir / "top.v").write_text(
                "// Cites Proposed DR 0029\n", encoding="utf-8"
            )
            cited_bad = crb.load_citations(root)
            errs = crb.check(states, cited_bad)
            self.assertEqual(len(errs), 1, errs)
            self.assertIn("DR 0029", errs[0])
            self.assertIn("src/top.v", errs[0])


class Parsing(unittest.TestCase):
    def test_citation_forms(self):
        t = (
            "// DR 0012 and DR-0005, DRs 0001, 0013 and 0015\n"
            " decision record 0020 spec/decision-records/0008-x.md"
        )
        self.assertEqual(
            crb.rtl_citations(t),
            {"0012", "0005", "0001", "0013", "0015", "0020", "0008"},
        )

    def test_no_false_positive(self):
        self.assertEqual(crb.rtl_citations("issue #1234, width 0012, addr 0005"), set())

    def test_status(self):
        s = crb.dr_state
        self.assertEqual(s("# t\nStatus: **Ratified** - by"), "ratified")
        self.assertEqual(s("# t\nStatus: **Proposed 2026-10-09.** x"), "proposed")
        self.assertEqual(s("# t\nStatus: **Recorded 2026-10-11**"), "other")
        self.assertEqual(s("# t\nStatus: not ratified"), "other")
        self.assertEqual(s("# t\nStatus: **In force** — by PR #99"), "ratified")
        self.assertEqual(s("# t\nStatus: > **Ratified** — by PR #99"), "ratified")
        self.assertEqual(
            s("# t\nStatus: Proposed\nStatus: **Ratified** — PR #99"), "ratified"
        )
        self.assertEqual(s("# t\nStatus: Recorded\nStatus: Proposed"), "proposed")
        self.assertEqual(s("# t\nStatus: Ratifiedfoo"), "other")


class Repo(unittest.TestCase):
    def test_committed_rtl_citations_pass(self):
        errs = crb.check(crb.load_states(crb.DR_DIR), crb.load_citations(crb.REPO_ROOT))
        self.assertEqual(errs, [])

    def test_rtl_cites_something(self):
        self.assertTrue(crb.load_citations(crb.REPO_ROOT))

    def test_main_passes_and_reports_proposed_records(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = crb.main([])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("ok:", out)
        self.assertIn("still Proposed (uncited):", out)


if __name__ == "__main__":
    unittest.main()
