#!/usr/bin/env python3
"""Simulator-free unit tests for the two-chip I2C ISA co-simulation harness
(`verification/i2c_target_cosim.py`, issue #986, follow-up to #876).

Runs in `npm run lint` (`scripts/lint-manifest.txt`) with zero simulator or PDK
dependencies: exercises committed `i2c_{fast,std}_sr_poll.hex`,
`i2c_{fast,std}_sr.hex`, and `i2c_{fast,std}.hex` on one `isa.Machine` against
committed `i2c_target.hex` on a second `isa.Machine` over a shared open-drain
I2C bus, plus the bit-7 stretching convert variant, jittered legal timing from
`reference_models/i2c_controller.py`, negative controls, and deterministic
tests of candidate causes of the first-attempt data-phase failure.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

VERIFICATION_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIFICATION_DIR.parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

import i2c_target_cosim as cosim  # noqa: E402


class I2cTargetCosimTests(unittest.TestCase):
    def test_controller_variant_differs_in_exact_literal_words(self) -> None:
        for mode in ("fast", "std"):
            for poll in (True, False):
                base = cosim.controller_words(mode, poll=poll, payload=0x5A)
                stretch = cosim.controller_words(mode, poll=poll, payload=0xDA)
                self.assertEqual(len(base), len(stretch))
                diffs = [i for i, (a, b) in enumerate(zip(base, stretch)) if a != b]
                self.assertEqual(len(diffs), 1, f"{mode} poll={poll}: diffs={diffs}")
                idx = diffs[0]
                self.assertEqual(base[idx], 0x10A5)     # LDI R0, ~0x5A
                self.assertEqual(stretch[idx], 0x1025)  # LDI R0, ~0xDA

                foreign = cosim.controller_words(
                    mode, poll=poll, payload=0x5A, address=0x23
                )
                addr_diffs = [i for i, (a, b) in enumerate(zip(base, foreign)) if a != b]
                self.assertEqual(len(addr_diffs), 2)

    def test_two_chip_unstretched_both_grades_all_update_orders(self) -> None:
        for mode in ("fast", "std"):
            for order in ("simultaneous", "ctl_first", "tgt_first"):
                for headstart in (0, 2, 5, 11):
                    res = cosim.cosim_two_chip(
                        mode,
                        poll=True,
                        payload=0x5A,
                        update_order=order,
                        target_headstart_cycles=headstart,
                    )
                    self.assertTrue(res.halted, f"{mode} {order} hs={headstart}")
                    self.assertIsNotNone(res.report)
                    self.assertTrue(res.report.ok, f"{res.report}")
                    self.assertEqual(res.report.address, 0x50)
                    self.assertEqual(res.report.read_bit, 0)
                    self.assertEqual(res.report.data_bytes, [0x5A, 0xA1, 0xA5])
                    self.assertEqual(res.report.acks, [True, True, True, False])
                    self.assertEqual(res.report.stretched_clocks, 0)
                    self.assertEqual(res.uo_out, 0xA5)
                    self.assertEqual(res.target_register, 0x5A)
                    self.assertEqual(res.target_scl_low_edges, 0)
                    self.assertEqual(res.stretch_wait_ns, 0.0)

    def test_two_chip_write_only_controllers_ack_branch_taken_into_data(self) -> None:
        for mode in ("fast", "std"):
            res = cosim.cosim_write_only_controller(mode)
            self.assertTrue(res.halted)
            self.assertIsNotNone(res.report)
            self.assertTrue(res.report.ok, f"{res.report}")
            self.assertEqual(res.report.address, 0x50)
            self.assertEqual(res.report.read_bit, 0)
            self.assertEqual(res.report.data_bytes, [0x5A])
            self.assertEqual(res.report.acks, [True, True])
            self.assertEqual(res.target_register, 0x5A)

    def test_two_chip_stretched_read_both_grades_orders_and_async_clocks(self) -> None:
        for mode in ("fast", "std"):
            for order in ("simultaneous", "ctl_first", "tgt_first"):
                res = cosim.cosim_two_chip(
                    mode,
                    poll=True,
                    payload=0xDA,
                    update_order=order,
                )
                self.assertTrue(res.halted)
                self.assertIsNotNone(res.report)
                self.assertTrue(res.report.ok, f"{mode} {order}: {res.report}")
                self.assertEqual(res.report.address, 0x50)
                self.assertEqual(res.report.read_bit, 0)
                self.assertEqual(res.report.data_bytes, [0xDA, 0xA1, 0x25])
                self.assertEqual(res.report.acks, [True, True, True, False])
                self.assertEqual(res.report.stretched_clocks, 1)
                self.assertEqual(res.uo_out, 0x25)
                self.assertEqual(res.target_register, 0xDA)
                # 513-cycle .cyclesec target_stretch + 8 setup instructions
                # while bit 6 stays 0 before tx_loop's OUT releases SCL = 521 edges.
                self.assertGreaterEqual(res.target_scl_low_edges, 513)
                min_wait = 8_000.0 if mode == "fast" else 4_500.0
                self.assertGreaterEqual(res.stretch_wait_ns, min_wait)

            for ppm in (-20_000, 0, 20_000):
                async_res = cosim.cosim_two_chip_async(
                    mode,
                    poll=True,
                    payload=0xDA,
                    phase_ns=5.0,
                    target_ppm=ppm,
                )
                self.assertTrue(async_res.halted)
                self.assertIsNotNone(async_res.report)
                self.assertTrue(async_res.report.ok, f"{mode} ppm={ppm}: {async_res.report}")
                self.assertEqual(async_res.report.data_bytes, [0xDA, 0xA1, 0x25])
                self.assertEqual(async_res.report.acks, [True, True, True, False])
                self.assertEqual(async_res.report.stretched_clocks, 1)
                self.assertEqual(async_res.uo_out, 0x25)
                self.assertGreaterEqual(async_res.stretch_wait_ns, min_wait)

    def test_negative_controls_non_polling_stretch_and_foreign_address(self) -> None:
        for mode in ("fast", "std"):
            # Unstretched control: non-polling _sr image succeeds when bit 7 is 0.
            ok_res = cosim.cosim_two_chip(mode, poll=False, payload=0x5A)
            self.assertTrue(ok_res.halted)
            self.assertIsNotNone(ok_res.report)
            self.assertTrue(ok_res.report.ok)
            self.assertEqual(ok_res.uo_out, 0xA5)

            # Stretched negative control: non-polling _sr image loses clocks on
            # the 513-cycle stretch and fails both uo_out and check_transfer.
            bad_res = cosim.cosim_two_chip(mode, poll=False, payload=0xDA)
            self.assertTrue(bad_res.halted)
            self.assertGreaterEqual(bad_res.target_scl_low_edges, 513)
            self.assertNotEqual(bad_res.uo_out, 0x25)
            failed_bus = (
                bad_res.report is None
                or not bad_res.report.ok
                or bad_res.report.data_bytes != [0xDA, 0xA1, 0x25]
            )
            self.assertTrue(failed_bus, f"expected bus failure for {mode}_sr under stretch")

            # Foreign-address negative control: 0x23 is NACKed, target register stays 0.
            nack_res = cosim.cosim_two_chip(
                mode, poll=True, payload=0x5A, address=0x23
            )
            self.assertTrue(nack_res.halted)
            self.assertIsNotNone(nack_res.report)
            self.assertTrue(nack_res.report.ok)
            self.assertEqual(nack_res.report.address, 0x23)
            self.assertEqual(nack_res.report.acks, [False, False, False, False])
            self.assertEqual(nack_res.uo_out, 0xFF)
            self.assertEqual(nack_res.target_register, 0x00)

    def test_missing_non_polling_transactions_fail_suite(self) -> None:
        controller_words = cosim.controller_words

        def with_missing_transfer(mode, *, poll=True, payload=0x5A, address=0x50):
            # Fast loses its unstretched positive control, Standard its stretch.
            if not poll and (mode, payload) in (("fast", 0x5A), ("std", 0xDA)):
                return [0xF000]  # HALT without driving a pin
            return controller_words(mode, poll=poll, payload=payload, address=address)

        with patch.object(cosim, "controller_words", with_missing_transfer):
            result = cosim.run_suite()

        negatives = {row["mode"]: row["failed_as_expected"] for row in result["two_chip"]
                     if row["order"] == "negative_non_polling_sr"}
        self.assertEqual(negatives, {"fast": False, "std": False})
        self.assertFalse(result["all_passed"])

    def test_reactive_controller_jittered_both_grades_and_orders(self) -> None:
        for fast_mode in (True, False):
            for order in ("controller_first", "target_first"):
                summary = cosim.cosim_reactive_jittered(
                    fast_mode=fast_mode,
                    update_order=order,
                    seed=986,
                )
                self.assertTrue(summary["ok"], f"fast={fast_mode} {order}: {summary}")
                self.assertEqual(summary["transfers_checked"], 4)
                self.assertEqual(summary["stretched_transfers"], 1)

    def test_first_attempt_candidate_causes(self) -> None:
        diag = cosim.diagnose_first_attempt()
        # 1. Pre-fix target (without the 3rd IN post-fall SCL check) ACKs 0xA0,
        #    aborts 0x5A as a false STOP on the controller's simultaneous
        #    (SCL fall, SDA change) OUT edge, and returns 0xFF.
        pre = diag["prefix_no_post_scl_recheck"]
        self.assertEqual(pre["acks"], [True, False, True, False])
        self.assertEqual(pre["uo_out"], 0xFF)
        self.assertEqual(pre["target_register"], 0x00)

        # 2. Sticky/latched pad-bridge external SDA pull lets address ACK reach
        #    the controller (i2c_fast takes the data-phase fall-through rather
        #    than the short NACK exit), then holds SDA low so STOP/data fail.
        sticky = diag["sticky_pad_bridge_sda"]
        self.assertTrue(sticky["ack_reached_controller"])
        self.assertIsNotNone(sticky["decode_error"])
        self.assertEqual(sticky["target_register"], 0x00)

        # 3. Sequential load_program(controller) before load_program(target)
        #    overlaps the target's 2,940-cycle serial load with Standard-mode's
        #    write phase, so only the repeated-START read address 0xA1 is ACKed
        #    and the read returns ~0x00 = 0xFF.
        seq = diag["sequential_load_ctl_before_tgt_std"]
        self.assertEqual(seq["acks"], [False, False, True, False])
        self.assertEqual(seq["uo_out"], 0xFF)
        self.assertEqual(seq["target_register"], 0x00)

    def test_cli_json_runs_from_repo(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(VERIFICATION_DIR / "i2c_target_cosim.py"), "--json"],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["all_passed"])


if __name__ == "__main__":
    unittest.main()
