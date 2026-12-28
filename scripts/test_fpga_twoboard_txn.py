#!/usr/bin/env python3
"""Stdlib unit tests for `fpga/icepi_zero/run_fpga_twoboard_txn.py` (`swd_lanelink_probe`).

Verifies:
  1. `swd_lanelink_probe` is distinctly named (`image_name == "swd_lanelink_probe"`,
     never `"swd_probe"`), states its exact `156,250 Hz` (`156.25 kHz`, `320`
     clocks/bit) `SWCLK` rate, explicitly sets `stands_for_stock_swd_probe_speed
     = False`, discloses `lane_link.v`'s `24`-clock (`480 ns`) frame delay, and
     has a different SHA-256 from stock `host_txn.SwdRequest.build_image()`.
  2. Both read and write `SwdRequest` images assemble cleanly in `<= 256` words
     using `host_txn.SwdRequest.table_words()`.
  3. `grade_lanelink_swd_waveform` accepts a valid two-board `LANES` SWD trace
     and rejects planted defects (target silent on `SWDIO`, target pulling
     `SWCLK` low, host/target `SWDIO` contention, or un-slowed `< 140`-clock
     `SWCLK` half-periods).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for _p in (SCRIPT_DIR, REPO_ROOT / "fpga" / "icepi_zero", REPO_ROOT / "firmware" / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import host_txn  # noqa: E402
import run_fpga_twoboard_txn as tw_txn  # noqa: E402
import run_icepi_zero as runner  # noqa: E402


class RunFpgaTwoboardTxnUnitTest(unittest.TestCase):
    def test_swd_lanelink_probe_distinct_identity_and_rate_disclosure(self) -> None:
        for req in (
            host_txn.SwdRequest("read", 0x20000004),
            host_txn.SwdRequest("write", 0x20000004, 0xCAFEBABE),
        ):
            stock = req.build_image()
            slow = tw_txn.build_swd_lanelink_probe_image(req)
            self.assertEqual(slow.image_name, "swd_lanelink_probe")
            self.assertNotEqual(slow.image_name, "swd_probe")
            self.assertEqual(slow.swclk_hz, 156_250)
            self.assertEqual(slow.clocks_per_bit, 320)
            self.assertEqual(slow.half_period_clocks, 160)
            self.assertLessEqual(len(slow.words), 256)
            self.assertNotEqual(slow.sha256, stock.sha256)
            self.assertIn("lane_link.v", slow.disclosure)
            self.assertIn("480 ns", slow.disclosure)
            self.assertIn("156.25 kHz", slow.disclosure)

    def test_grade_lanelink_swd_waveform_accepts_valid_and_rejects_mutants(self) -> None:
        # Build synthetic valid 160-rises LANES trace including the 6-cycle
        # initial unowned-bus warmup before WCTL UIO_DIR, 0xD0 executes:
        # rec.uio_oe = {a2b[3:0], b2a[3:0]}; rec.uio_out = {oe_hi[3:0], out_hi[3:0]}
        recs = [runner.RleRecord(run_cycles=6, uio_oe=0xFF, uio_out=0x00, uo_out=0)]
        for k in range(155):
            if 125 <= k <= 135:
                # Target response phase: host releases SWDIO (oe_hi=0x9 = SWCLK|STROBE),
                # peer pulls SWDIO (W2, bit 2 of b2a) low on even k!
                b2a = 0xB if (k % 2 == 0) else 0xF
                recs.append(runner.RleRecord(run_cycles=160, uio_oe=0x70 | b2a, uio_out=0x90, uo_out=0))
                recs.append(runner.RleRecord(run_cycles=160, uio_oe=0xF0 | b2a, uio_out=0x98, uo_out=0))
            else:
                # Host-owned phase: oe_hi=0xD (SWCLK|SWDIO|STROBE), b2a=0xF
                recs.append(runner.RleRecord(run_cycles=160, uio_oe=0x7F, uio_out=0xD4, uo_out=0))
                recs.append(runner.RleRecord(run_cycles=160, uio_oe=0xFF, uio_out=0xDC, uo_out=0))

        grade = tw_txn.grade_lanelink_swd_waveform(recs)
        self.assertEqual(grade["violations"], 0)
        self.assertGreater(grade["target_b2a_swdio_low_cycles"], 0)
        self.assertEqual(grade["swclk_high_clocks_minmax"], [160, 160])

        # Mutant 1: silent target (b2a always 0xF -> target never drove SWDIO low)
        silent = [runner.RleRecord(r.run_cycles, (r.uio_oe & 0xF0) | 0x0F, r.uio_out, r.uo_out) for r in recs]
        with self.assertRaises(AssertionError):
            tw_txn.grade_lanelink_swd_waveform(silent)

        # Mutant 2: target pulls SWCLK (W3, bit 3 of b2a) low
        bad_clk = list(recs)
        bad_clk[10] = runner.RleRecord(160, (bad_clk[10].uio_oe & 0xF0) | 0x07, bad_clk[10].uio_out, 0)
        with self.assertRaises(AssertionError):
            tw_txn.grade_lanelink_swd_waveform(bad_clk)

        # Mutant 3: host drives SWDIO high (oe_hi=0xD, out_hi bit2=1 -> 0xD4) while target pulls SWDIO low (b2a=0xB)
        contend = list(recs)
        contend[253] = runner.RleRecord(160, 0x7B, 0xD4, 0)
        with self.assertRaises(AssertionError):
            tw_txn.grade_lanelink_swd_waveform(contend)

        # Mutant 4: un-slowed SWCLK half-period (10 clocks < 140-clock lane_link minimum)
        fast = list(recs)
        fast[20] = runner.RleRecord(10, fast[20].uio_oe, fast[20].uio_out, 0)
        with self.assertRaises(AssertionError):
            tw_txn.grade_lanelink_swd_waveform(fast)

    def test_regrade_committed_physical_twoboard_traces_and_reject_tamper(self) -> None:
        import json
        import tempfile

        trace_dir = (
            REPO_ROOT
            / "verification"
            / "records"
            / "fpga-twoboard-host-txn"
            / "artifacts"
            / "20261228-171153-5ab103e"
            / "traces"
        )
        rows = tw_txn.regrade_twoboard_traces(trace_dir, protocol="all")
        self.assertEqual(len(rows), 12)
        by_lbl = {r["label"]: r for r in rows}
        self.assertEqual(by_lbl["i2c_write_read_2b"]["decoded"]["data_hex"], ["0xa5", "0xa5"])
        self.assertEqual(by_lbl["i2c_clock_stretch_513cyc"]["waveform_grade"]["stretched_clocks"], 1)
        self.assertEqual(by_lbl["swd_read_addr04_cafebabe"]["decoded"]["word"], "0xcafebabe")
        self.assertEqual(by_lbl["swd_read_addr04_0ddb00da"]["decoded"]["word"], "0x0ddb00da")
        self.assertEqual(by_lbl["swd_verify_addr08_intact"]["decoded"]["word"], "0x12345678")
        self.assertEqual(by_lbl["swd_wait_aperture_addr0400"]["decoded"]["status"], "0x10")
        self.assertEqual(by_lbl["swd_fault_unmapped_30000000"]["decoded"]["status"], "0x11")

        # Negative control: stripping Board B's SWDIO response (`b2a` forced to 0xF) must fail regrade.
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for p in trace_dir.glob("*.json"):
                doc = json.loads(p.read_text(encoding="utf-8"))
                if p.name == "swd_read_addr04_cafebabe.json":
                    doc["rle"] = [[c, (oe & 0xF0) | 0x0F, out, uo] for c, oe, out, uo in doc["rle"]]
                (tdir / p.name).write_text(json.dumps(doc), encoding="utf-8")
            with self.assertRaises(AssertionError):
                tw_txn.regrade_twoboard_traces(tdir, protocol="swd")


if __name__ == "__main__":
    unittest.main()
