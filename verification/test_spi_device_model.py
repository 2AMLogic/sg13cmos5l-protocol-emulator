#!/usr/bin/env python3
"""Self-test for the SPI device reference model and bus-row generator helpers (issue #893).

Stdlib-only, no RTL simulator: pins down the independent SPI device oracle
(`DeviceConversation`), the MISO tri-state envelope checker
(`check_device_miso_tristate`), and `firmware/tools/gen_spi_modes.py`'s
bus-row helper controller (`build_bus_controller`) + device generator
(`build_device`) before any RTL simulation runs.

Not a cocotb module; run directly or via `npm run lint`:
    python3 verification/test_spi_device_model.py
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

VERIF_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIF_DIR.parent
sys.path.insert(0, str(VERIF_DIR))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
import gen_spi_modes  # noqa: E402
from reference_models import isa, spi, spi_device  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402
from spi_mosi_timing import (  # noqa: E402
    captured_from_signal,
    grade_mosi_timing,
    min_setup_hold_cycles,
)


class SpiDeviceModelTests(unittest.TestCase):
    def test_device_conversation_carries_across_single_and_multibyte_windows(self) -> None:
        conv = spi_device.DeviceConversation()
        self.assertEqual(conv.peek_reply(), 0x5A)

        # Single-byte per CS window: each reply depends on the previous MOSI byte.
        self.assertEqual(conv.exchange_burst([0xA5]), [0x5A])
        self.assertEqual(conv.peek_reply(), 0xA5 ^ 0x5A)
        self.assertEqual(conv.exchange_burst([0x3C]), [0xFF])
        self.assertEqual(conv.exchange_burst([0x00]), [0x66])
        self.assertEqual(conv.exchange_burst([0xFF]), [0x5A])

        # Multi-byte inside one CS window updates state after each completed byte.
        self.assertEqual(
            conv.exchange_burst([0x12, 0x34, 0x56]),
            [0xFF ^ 0x5A, 0x12 ^ 0x5A, 0x34 ^ 0x5A],
        )
        self.assertEqual(conv.peek_reply(), 0x56 ^ 0x5A)

    def test_device_conversation_ignores_aborted_partial_byte(self) -> None:
        conv = spi_device.DeviceConversation()
        self.assertEqual(conv.exchange_burst([0xC3]), [0x5A])
        # A 3-bit truncated CS frame commits zero bytes and leaves prev_mosi = 0xC3.
        self.assertEqual(conv.exchange_burst([0xFF], completed_bits=3), [])
        self.assertEqual(conv.peek_reply(), 0xC3 ^ 0x5A)
        # 11 bits commits byte 0 (0x11) and ignores the trailing 3 partial bits (0xEE).
        self.assertEqual(conv.exchange_burst([0x11, 0xEE], completed_bits=11), [0xC3 ^ 0x5A])
        self.assertEqual(conv.peek_reply(), 0x11 ^ 0x5A)

    def test_tristate_checker_accepts_clean_envelope_and_flags_defects(self) -> None:
        cs = Signal(1, "cs")
        cs.add(100.0, 0)
        cs.add(500.0, 1)

        oe_good = [(0.0, 0x00), (140.0, 0x40), (620.0, 0x00)]
        self.assertEqual(
            spi_device.check_device_miso_tristate(
                cs, oe_good, miso_bit=6, max_release_ns=200.0, t0=0.0, t1=800.0
            ),
            [],
        )

        # Defect 1: non-MISO bit driven on uio_oe.
        oe_bad_bit = [(0.0, 0x00), (140.0, 0x60), (520.0, 0x00)]
        errs = spi_device.check_device_miso_tristate(
            cs, oe_bad_bit, miso_bit=6, max_release_ns=200.0, t0=0.0, t1=800.0
        )
        self.assertTrue(any("non-MISO" in e for e in errs), errs)

        # Defect 2: MISO driven before CS falls.
        oe_early = [(0.0, 0x40), (520.0, 0x00)]
        errs = spi_device.check_device_miso_tristate(
            cs, oe_early, miso_bit=6, max_release_ns=200.0, t0=0.0, t1=800.0
        )
        self.assertTrue(any("CS" in e for e in errs), errs)

        # Defect 3: MISO left driven past max_release_ns after CS rises.
        oe_stuck = [(0.0, 0x00), (140.0, 0x40)]
        errs = spi_device.check_device_miso_tristate(
            cs, oe_stuck, miso_bit=6, max_release_ns=200.0, t0=0.0, t1=800.0
        )
        self.assertTrue(any("release" in e for e in errs), errs)

    def test_bus_controller_and_device_co_simulate_on_iss_all_modes(self) -> None:
        clk_ns = 20.0
        period_cyc = 34
        half = min_setup_hold_cycles(period_cyc)
        for mode in spi.MODES:
            _, ctl_src = gen_spi_modes.build_bus_controller(
                mode.cpol, mode.cpha, cycles_per_bit=period_cyc
            )
            _, dev_src = gen_spi_modes.build_device(mode.cpol, mode.cpha)
            ctl_prog = asm.assemble_text(ctl_src, f"ctl_mode{mode.number}.asm")
            dev_prog = asm.assemble_text(dev_src, f"dev_mode{mode.number}.asm")
            self.assertLessEqual(len(ctl_prog.instructions), 256)
            self.assertEqual(len(dev_prog.instructions), 60)
            self.assertFalse(any(i.mnemonic == "HALT" for i in ctl_prog.instructions))
            self.assertFalse(any(i.mnemonic == "HALT" for i in dev_prog.instructions))

            ma = isa.Machine(ctl_prog.words)
            mb = isa.Machine(dev_prog.words)
            cs_s = Signal(1, "cs")
            mosi_s = Signal(0, "mosi")
            miso_s = Signal(0, "miso")
            sclk_s = Signal(mode.idle, "sclk")
            oe_b_events: list[tuple[float, int]] = [(0.0, 0x00)]
            prev = (1, 0, 0, mode.idle, 0)
            windows: list[tuple[float, float, int, int]] = []
            fall_t: float | None = None
            fall_c: int | None = None
            echoes: list[int] = []
            last_uo_a = 0

            # Run 4 CS windows on two lockstep ISS engines sharing uio[4..7].
            wire_uio = 0x10 | (mode.idle << 7)
            for cyc in range(6000):
                ra = ma.step(0, wire_uio)
                rb = mb.step(0, wire_uio)
                self.assertEqual(ra.uio_oe & rb.uio_oe, 0, f"contention at cycle {cyc}")
                cs_v = ((ra.uio_out >> 4) & 1) if ((ra.uio_oe >> 4) & 1) else 1
                mo_v = ((ra.uio_out >> 5) & 1) if ((ra.uio_oe >> 5) & 1) else 0
                mi_v = ((rb.uio_out >> 6) & 1) if ((rb.uio_oe >> 6) & 1) else 0
                sc_v = ((ra.uio_out >> 7) & 1) if ((ra.uio_oe >> 7) & 1) else mode.idle
                wire_uio = (cs_v << 4) | (mo_v << 5) | (mi_v << 6) | (sc_v << 7)
                t_ns = (cyc + 1) * clk_ns
                if cs_v != prev[0]:
                    cs_s.add(t_ns, cs_v)
                    if cs_v == 0:
                        fall_t, fall_c = t_ns, cyc + 1
                    elif fall_t is not None and fall_c is not None:
                        windows.append((fall_t, t_ns, fall_c, cyc + 1))
                        fall_t = None
                if mo_v != prev[1]:
                    mosi_s.add(t_ns, mo_v)
                if mi_v != prev[2]:
                    miso_s.add(t_ns, mi_v)
                if sc_v != prev[3]:
                    sclk_s.add(t_ns, sc_v)
                if rb.uio_oe != prev[4]:
                    oe_b_events.append((t_ns, rb.uio_oe))
                prev = (cs_v, mo_v, mi_v, sc_v, rb.uio_oe)
                if ra.uo_out != last_uo_a:
                    last_uo_a = ra.uo_out
                    echoes.append(ra.uo_out)
                if len(windows) >= 4 and cs_v == 1 and len(echoes) >= 4 and rb.uio_oe == 0:
                    break

            self.assertGreaterEqual(len(windows), 4, f"mode {mode.number}: {len(windows)} windows")
            conv = spi_device.DeviceConversation()
            cap_sclk = captured_from_signal(sclk_s, "sclk", clk_ns)
            cap_mosi = captured_from_signal(mosi_s, "mosi", clk_ns)
            want_tx = 0xA5
            want_echoes: list[int] = []
            for w0, w1, c0, c1 in windows[:4]:
                rep = spi.check_burst(sclk_s, mosi_s, miso_s, cs_s, mode, 50_000_000.0, t0=w0, t1=w1)
                self.assertTrue(rep.ok, (mode, rep.violations))
                self.assertEqual(rep.mosi_bytes, [want_tx])
                exp_miso = conv.exchange_burst(rep.mosi_bytes)
                self.assertEqual(rep.miso_bytes, exp_miso)
                want_echoes.append(exp_miso[0])
                timing = grade_mosi_timing(cap_sclk, cap_mosi, mode, (w0, w1, c0, c1), half)
                self.assertTrue(timing.ok, (mode, timing.violations))
                want_tx = (want_tx + 0x37) & 0xFF
            self.assertEqual(echoes[:4], want_echoes)
            self.assertEqual(
                spi_device.check_device_miso_tristate(
                    cs_s, oe_b_events, miso_bit=6, max_release_ns=26 * clk_ns
                ),
                [],
            )


if __name__ == "__main__":
    unittest.main()
