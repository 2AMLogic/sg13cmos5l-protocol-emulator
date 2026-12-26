#!/usr/bin/env python3
"""Simulator-free unit tests for `reference_models/jtag.py` (issue #859).

Waveforms and expected register/pin values are derived directly from the IEEE
Std 1149.1 TAP state diagram and register rules, with zero imports from
`firmware/` or `rtl/`:
  - all 16 TAP states and all 32 `(state, TMS)` rising-edge transitions;
  - 5 `TCK` rising edges with `TMS=1` reaching `Test-Logic-Reset` from every
    one of the 16 states and selecting `IDCODE` (or `BYPASS` when `idcode=None`);
  - `TDO` tri-stated (`None`) in all 14 non-shift states, active only after a
    `TCK` falling edge in `Shift-IR` or `Shift-DR`, and updating strictly on
    `TCK` falling edges (never on `TCK` rising edges);
  - configurable `ir_length` (2, 4, 5, 8, 16) with mandatory IR capture
    ending in binary `01` and all-ones `BYPASS` selecting the 1-bit `BYPASS`
    data register (capture `0`, 1-TCK shift delay);
  - `Pause-DR` / `Exit2-DR` mid-scan pause and resume without recapture;
  - protocol-hygiene checks (`tms-reset-short`, `tms-change-while-high`,
    `tdi-change-while-high`, `tdo-driven-by-controller`, `not-in-run-test-idle`,
    `tck-stopped-high`).

Run by `npm run lint`. Stdlib only.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from reference_models.jtag import (  # noqa: E402
    ALL_STATES,
    CAPTURE_DR,
    CAPTURE_IR,
    EXIT1_DR,
    EXIT1_IR,
    EXIT2_DR,
    EXIT2_IR,
    NEXT_STATE,
    PAUSE_DR,
    PAUSE_IR,
    RUN_TEST_IDLE,
    SELECT_DR_SCAN,
    SELECT_IR_SCAN,
    SHIFT_DR,
    SHIFT_IR,
    TEST_LOGIC_RESET,
    TMS_RESET_MIN_CLOCKS,
    UPDATE_DR,
    UPDATE_IR,
    JtagTap,
)

NS = 20.0  # one core cycle at the unconfirmed 50 MHz target clock


def bits_lsb(value: int, width: int):
    return [(value >> i) & 1 for i in range(width)]


def int_from_lsb(bits):
    return sum((b & 1) << i for i, b in enumerate(bits))


class TapDriver:
    """Minimal JTAG controller waveform driver built solely from IEEE 1149.1
    half-cycle bit periods (never from any firmware program)."""

    def __init__(self, tap: JtagTap):
        self.tap = tap
        self.t = 0.0
        self.tck = 0
        self.tms = 1
        self.tdi = 0
        self.tdo_oe = False
        self._apply()

    def _apply(self):
        self.tap.on_pad(
            self.t,
            self.tck,
            self.tms,
            self.tdi,
            tdo_host_oe=self.tdo_oe,
        )

    def set_inputs(self, *, tms=None, tdi=None):
        """Update TMS/TDI legally while TCK is low."""
        assert self.tck == 0, "legal controller updates happen while TCK is low"
        if tms is not None:
            self.tms = int(tms)
        if tdi is not None:
            self.tdi = int(tdi)
        self._apply()

    def rise(self):
        self.t += NS
        self.tck = 1
        self._apply()

    def fall(self):
        self.t += NS
        self.tck = 0
        self._apply()

    def clock(self, tms: int, tdi: int = 0) -> Optional[int]:
        """Set TMS/TDI while TCK is low, sample TDO before the rise, then
        pulse TCK high and low. Returns the pre-rise TDO drive (0, 1, or None)."""
        self.set_inputs(tms=tms, tdi=tdi)
        sampled_tdo = self.tap.tdo
        self.rise()
        self.fall()
        return sampled_tdo

    def reset_tms(self, clocks: int = TMS_RESET_MIN_CLOCKS):
        for _ in range(clocks):
            self.clock(tms=1, tdi=0)

    def shift_stream(self, tdi_bits):
        """Clock len(tdi_bits) bits in the current Shift-* state, asserting
        TMS=1 on the final bit so the TAP exits to Exit1-* on the last bit."""
        sampled = []
        last = len(tdi_bits) - 1
        for idx, bit in enumerate(tdi_bits):
            tms = 1 if idx == last else 0
            sampled.append(self.clock(tms=tms, tdi=bit))
        return sampled


from typing import Optional  # noqa: E402


class TestStateDiagram(unittest.TestCase):
    def test_all_sixteen_states_and_thirty_two_transitions(self):
        expected = {
            TEST_LOGIC_RESET: (RUN_TEST_IDLE, TEST_LOGIC_RESET),
            RUN_TEST_IDLE: (RUN_TEST_IDLE, SELECT_DR_SCAN),
            SELECT_DR_SCAN: (CAPTURE_DR, SELECT_IR_SCAN),
            CAPTURE_DR: (SHIFT_DR, EXIT1_DR),
            SHIFT_DR: (SHIFT_DR, EXIT1_DR),
            EXIT1_DR: (PAUSE_DR, UPDATE_DR),
            PAUSE_DR: (PAUSE_DR, EXIT2_DR),
            EXIT2_DR: (SHIFT_DR, UPDATE_DR),
            UPDATE_DR: (RUN_TEST_IDLE, SELECT_DR_SCAN),
            SELECT_IR_SCAN: (CAPTURE_IR, TEST_LOGIC_RESET),
            CAPTURE_IR: (SHIFT_IR, EXIT1_IR),
            SHIFT_IR: (SHIFT_IR, EXIT1_IR),
            EXIT1_IR: (PAUSE_IR, UPDATE_IR),
            PAUSE_IR: (PAUSE_IR, EXIT2_IR),
            EXIT2_IR: (SHIFT_IR, UPDATE_IR),
            UPDATE_IR: (RUN_TEST_IDLE, SELECT_DR_SCAN),
        }
        self.assertEqual(len(ALL_STATES), 16)
        self.assertEqual(set(ALL_STATES), set(expected.keys()))
        self.assertEqual(NEXT_STATE, expected)

        for start_state, (exp0, exp1) in expected.items():
            for tms_val, exp_next in ((0, exp0), (1, exp1)):
                tap = JtagTap(initial_state=start_state, require_tms_reset=False)
                drv = TapDriver(tap)
                drv.clock(tms=tms_val, tdi=0)
                self.assertEqual(tap.state, exp_next, (start_state, tms_val))

    def test_five_tms_ones_reach_reset_from_every_state(self):
        for start_state in ALL_STATES:
            tap = JtagTap(
                ir_length=5,
                idcode=0x4BA00477,
                initial_state=start_state,
            )
            # Force BYPASS before reset so we also verify reset restores IDCODE.
            tap.ir_latched = tap.bypass_ir
            drv = TapDriver(tap)
            drv.reset_tms(5)
            self.assertEqual(tap.state, TEST_LOGIC_RESET, start_state)
            self.assertTrue(tap.reset_completed)
            self.assertEqual(tap.active_instruction, "IDCODE")
            self.assertEqual(tap.ir_latched, tap.idcode_ir)
            self.assertIsNone(tap.tdo)


class TestConstructorValidation(unittest.TestCase):
    def test_invalid_parameters_raise_value_error(self):
        with self.assertRaises(ValueError):
            JtagTap(ir_length=1)
        with self.assertRaises(ValueError):
            JtagTap(ir_length=4, ir_capture=0b0000)  # must end in 01
        with self.assertRaises(ValueError):
            JtagTap(ir_length=4, ir_capture=0b0011)  # must end in 01
        with self.assertRaises(ValueError):
            JtagTap(idcode=0x4BA00476)  # IEEE 1149.1 IDCODE bit 0 must be 1
        with self.assertRaises(ValueError):
            JtagTap(ir_length=4, idcode_ir=0xF)  # cannot collide with BYPASS
        with self.assertRaises(ValueError):
            JtagTap(initial_state="Not-A-State")


class TestTdoFallingEdgeAndTriState(unittest.TestCase):
    def test_tdo_updates_strictly_on_falling_edge_and_tristates_outside_shift(self):
        idcode = 0x87654321  # LSB = 1, bit 1 = 0, bit 2 = 0, ...
        tap = JtagTap(ir_length=4, idcode=idcode)
        drv = TapDriver(tap)
        drv.reset_tms(5)
        self.assertIsNone(tap.tdo)

        # Navigate Test-Logic-Reset -> Run-Test/Idle -> Select-DR-Scan -> Capture-DR
        for tms_val, exp_state in (
            (0, RUN_TEST_IDLE),
            (1, SELECT_DR_SCAN),
            (0, CAPTURE_DR),
        ):
            drv.clock(tms=tms_val)
            self.assertEqual(tap.state, exp_state)
            self.assertIsNone(tap.tdo)

        # Rising edge in Capture-DR with TMS=0 enters Shift-DR and captures IDCODE,
        # but TDO MUST remain tri-stated (None) until the falling edge of TCK!
        drv.set_inputs(tms=0, tdi=0)
        drv.rise()
        self.assertEqual(tap.state, SHIFT_DR)
        self.assertIsNone(tap.tdo, "TDO must not enable before TCK falling edge in Shift-DR")

        # Falling edge in Shift-DR enables TDO and presents IDCODE bit 0 (= 1).
        drv.fall()
        self.assertEqual(tap.tdo, 1)

        # First rising edge in Shift-DR shifts DR (bit 1 = 0 moves to stage 0),
        # but TDO MUST still hold bit 0 (= 1) while TCK is high!
        drv.set_inputs(tms=0, tdi=0)
        drv.rise()
        self.assertEqual(tap.state, SHIFT_DR)
        self.assertEqual(tap.tdo, 1, "TDO must hold previous bit until TCK falls")

        # Falling edge updates TDO to bit 1 (= 0).
        drv.fall()
        self.assertEqual(tap.tdo, 0)

        # Shift remaining 30 bits: bits 1..30 with TMS=0 (29 clocks), bit 31 with TMS=1.
        collected = [1]  # bit 0 already shifted
        for idx in range(1, 32):
            tms = 1 if idx == 31 else 0
            drv.set_inputs(tms=tms, tdi=0)
            collected.append(tap.tdo)
            drv.rise()
            if idx == 31:
                self.assertEqual(tap.state, EXIT1_DR)
                # Still holds bit 31 while TCK is high in Exit1-DR until falling edge!
                self.assertEqual(tap.tdo, (idcode >> 31) & 1)
            drv.fall()

        # After falling edge in Exit1-DR, TDO is tri-stated again!
        self.assertIsNone(tap.tdo)
        self.assertEqual(int_from_lsb(collected), idcode)


class TestIdcodeIrAndBypassAcrossConfigs(unittest.TestCase):
    def test_full_controller_sequence_across_ir_lengths_and_idcodes(self):
        configs = [
            (2, 0x4BA00477, 0b01),
            (4, 0x4BA00477, 0b0101),
            (5, 0x109511C3, 0b10101),
            (8, 0x87654321, 0b11000101),
            (16, 0x1B2C3D4F, 0xA501),
        ]
        pattern = 0x4B  # non-palindromic: LSB-first != MSB-first
        pattern_bits = bits_lsb(pattern, 8)

        for ir_len, idcode, ir_cap in configs:
            with self.subTest(ir_length=ir_len, idcode=hex(idcode)):
                tap = JtagTap(ir_length=ir_len, idcode=idcode, ir_capture=ir_cap)
                drv = TapDriver(tap)

                # 1. 5 TCK rises with TMS=1 -> Test-Logic-Reset
                drv.reset_tms(5)

                # 2. Navigate to Shift-DR and shift out 32-bit IDCODE
                drv.clock(tms=0)  # Run-Test/Idle
                drv.clock(tms=1)  # Select-DR-Scan
                drv.clock(tms=0)  # Capture-DR
                drv.clock(tms=0)  # Shift-DR
                id_samples = drv.shift_stream([0] * 32)
                self.assertNotIn(None, id_samples)
                self.assertEqual(int_from_lsb(id_samples), idcode)
                drv.clock(tms=1)  # Exit1-DR -> Update-DR

                # 3. Navigate to Shift-IR and shift 16 ones (BYPASS ceiling = 16)
                drv.clock(tms=1)  # Select-DR-Scan
                drv.clock(tms=1)  # Select-IR-Scan
                drv.clock(tms=0)  # Capture-IR
                drv.clock(tms=0)  # Shift-IR
                ir_samples = drv.shift_stream([1] * 16)
                self.assertNotIn(None, ir_samples)
                # First ir_len bits shifted out are ir_capture (ending in 01);
                # remaining (16 - ir_len) bits are the shifted-in 1s!
                expected_ir_out = bits_lsb(ir_cap, ir_len) + [1] * (16 - ir_len)
                self.assertEqual(ir_samples, expected_ir_out)
                self.assertEqual(ir_samples[:2], [1, 0])  # binary ...01 LSB-first
                drv.clock(tms=1)  # Exit1-IR -> Update-IR (latches all-1s BYPASS)
                self.assertEqual(tap.active_instruction, "BYPASS")
                self.assertEqual(tap.active_dr_length, 1)

                # 4. Navigate to Shift-DR and shift 8-bit pattern + 1 flush bit through BYPASS
                drv.clock(tms=1)  # Select-DR-Scan
                drv.clock(tms=0)  # Capture-DR (captures 0 into 1-bit BYPASS)
                drv.clock(tms=0)  # Shift-DR
                bypass_samples = drv.shift_stream(pattern_bits + [0])
                self.assertEqual(bypass_samples, [0] + pattern_bits)

                # 5. Return to Run-Test/Idle and finish
                drv.clock(tms=1)  # Exit1-DR -> Update-DR
                drv.clock(tms=0)  # Update-DR -> Run-Test/Idle
                tap.finish(drv.t)

                self.assertEqual(tap.state, RUN_TEST_IDLE)
                self.assertEqual(tap.violations, [])
                self.assertEqual(len(tap.scans), 3)
                self.assertEqual(tap.scans[0].kind, "DR")
                self.assertEqual(tap.scans[0].instruction, "IDCODE")
                self.assertEqual(tap.scans[0].shifted_out, idcode)
                self.assertEqual(tap.scans[1].kind, "IR")
                self.assertEqual(tap.scans[1].shifted_in, (1 << ir_len) - 1)
                self.assertEqual(tap.scans[2].kind, "DR")
                self.assertEqual(tap.scans[2].instruction, "BYPASS")
                self.assertEqual(tap.scans[2].captured, 0)
                self.assertEqual(tap.scans[2].tdo_bits, [0] + pattern_bits)

    def test_tap_without_idcode_selects_bypass_on_reset(self):
        tap = JtagTap(ir_length=4, idcode=None)
        drv = TapDriver(tap)
        drv.reset_tms(5)
        self.assertEqual(tap.active_instruction, "BYPASS")
        drv.clock(tms=0)  # Run-Test/Idle
        drv.clock(tms=1)  # Select-DR-Scan
        drv.clock(tms=0)  # Capture-DR
        drv.clock(tms=0)  # Shift-DR
        out = drv.shift_stream([1, 0, 1, 0])
        self.assertEqual(out, [0, 1, 0, 1])

    def test_pause_dr_and_exit2_dr_resume_shift_without_recapture(self):
        idcode = 0x4BA00477
        tap = JtagTap(ir_length=5, idcode=idcode)
        drv = TapDriver(tap)
        drv.reset_tms(5)
        drv.clock(tms=0)  # Run-Test/Idle
        drv.clock(tms=1)  # Select-DR-Scan
        drv.clock(tms=0)  # Capture-DR
        drv.clock(tms=0)  # Shift-DR

        first_half = drv.shift_stream([0] * 16)  # 16th bit exits to Exit1-DR
        self.assertEqual(tap.state, EXIT1_DR)
        self.assertIsNone(tap.tdo)

        drv.clock(tms=0)  # Pause-DR
        drv.clock(tms=0)  # stay in Pause-DR
        self.assertEqual(tap.state, PAUSE_DR)
        self.assertIsNone(tap.tdo)

        drv.clock(tms=1)  # Exit2-DR
        drv.clock(tms=0)  # resume Shift-DR (must NOT recapture IDCODE!)
        self.assertEqual(tap.state, SHIFT_DR)
        second_half = drv.shift_stream([0] * 16)
        self.assertEqual(int_from_lsb(first_half + second_half), idcode)

        drv.clock(tms=1)  # Update-DR
        drv.clock(tms=0)  # Run-Test/Idle
        tap.finish(drv.t)
        self.assertEqual(tap.violations, [])


class TestProtocolHygieneViolations(unittest.TestCase):
    def test_short_tms_reset_is_flagged(self):
        tap = JtagTap(ir_length=5, idcode=0x4BA00477)
        drv = TapDriver(tap)
        drv.reset_tms(4)  # 1 clock short of mandatory 5
        drv.clock(tms=0)  # Run-Test/Idle
        drv.clock(tms=1)  # Select-DR-Scan
        drv.clock(tms=0)  # Capture-DR
        kinds = {v.kind for v in tap.violations}
        self.assertIn("tms-reset-short", kinds)

    def test_tms_or_tdi_changed_while_tck_high_is_flagged(self):
        tap = JtagTap(ir_length=5, idcode=0x4BA00477)
        drv = TapDriver(tap)
        drv.reset_tms(5)
        drv.rise()
        drv.t += NS / 2
        drv.tms = 0
        drv._apply()
        drv.tdi = 1
        drv._apply()
        drv.fall()
        kinds = {v.kind for v in tap.violations}
        self.assertIn("tms-change-while-high", kinds)
        self.assertIn("tdi-change-while-high", kinds)

    def test_zero_setup_at_a_rise_is_independent_of_event_order(self):
        for pin, tms, tdi in (("tms", 1, 0), ("tdi", 0, 1)):
            for order in ("together", "data-first", "clock-first"):
                with self.subTest(pin=pin, order=order):
                    tap = JtagTap()
                    tap.on_pad(0, 0, 0, 0)
                    if order == "data-first":
                        tap.on_pad(10, 0, tms, tdi)
                    elif order == "clock-first":
                        tap.on_pad(10, 1, 0, 0)
                    tap.on_pad(10, 1, tms, tdi)
                    tap.on_pad(10, 1, tms, tdi)  # duplicate observation
                    self.assertEqual([(v.t, v.kind) for v in tap.violations],
                                     [(10, f"{pin}-zero-setup")])

    def test_input_change_before_the_rise_has_positive_setup(self):
        tap = JtagTap()
        tap.on_pad(0, 0, 0, 0)
        tap.on_pad(9.999, 0, 1, 1)
        tap.on_pad(10, 0, 1, 1)  # observing stable pins does not restart setup
        tap.on_pad(10, 1, 1, 1)
        self.assertEqual(tap.violations, [])

    def test_controller_driving_tdo_is_flagged(self):
        tap = JtagTap(ir_length=5, idcode=0x4BA00477)
        drv = TapDriver(tap)
        drv.tdo_oe = True
        drv.reset_tms(1)
        kinds = {v.kind for v in tap.violations}
        self.assertIn("tdo-driven-by-controller", kinds)

    def test_finish_flags_non_idle_state_and_tck_stopped_high(self):
        tap = JtagTap(ir_length=5, idcode=0x4BA00477)
        drv = TapDriver(tap)
        drv.reset_tms(5)  # still in Test-Logic-Reset
        drv.rise()        # leave TCK high
        tap.finish(drv.t)
        kinds = {v.kind for v in tap.violations}
        self.assertIn("not-in-run-test-idle", kinds)
        self.assertIn("tck-stopped-high", kinds)


if __name__ == "__main__":
    unittest.main()
