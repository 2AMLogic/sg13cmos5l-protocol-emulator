#!/usr/bin/env python3
"""Simulator-free unit, reference-oracle, seed-determinism, and #864-trace tests
for the Phase 1 I2C, SPI, and WS2812 reactive bus devices (issue #884).

Exercises:
1. Non-circular independence & centralized `PinMap`:
   - `i2c_devices.py`, `spi_devices.py`, and `ws2812_strip.py` do not import
     `reference_models.i2c`, `reference_models.spi`, or `reference_models.ws2812`
     and never call `encode_transfer`, `encode_burst`, or `encode_frame`.
2. `I2cController` and `I2cTarget`:
   - UM10204 Standard-mode (100 kHz class) and Fast-mode (400 kHz class) live
     open-drain transfers (writes, direct reads, and write + repeated-START +
     read) with independent seeded `DeviceTimebase` (`clock_offset_ppm` +
     `jitter_ns`) on both controller and target, including live target SCL
     clock stretching;
   - `reference_models.i2c.check_transfer` accepts all healthy traffic and
     rejects deliberately broken variants of both `I2cController`
     (`short_stop_setup`, `overspeed_clock`, `short_start_hold`) and
     `I2cTarget` (`sda_change_while_scl_high`, `stuck_sda_low`);
   - strict peer reply checking without helping (`unexpected-nack`,
     `sda-unstable-high`, `bus-stuck`, `stretch-timeout`, `timing`,
     `partial-byte`).
3. `SpiController` and `SpiDevice`:
   - All four Motorola modes (0..3), single- and multi-byte full-duplex bursts
     with independent seeded `DeviceTimebase` on both controller and device;
   - `reference_models.spi.check_burst` accepts all healthy bursts, rejects
     broken `SpiController` variants via model violations (`wrong_cpol_idle`,
     `partial_byte_7bits`, `over_ceiling_sclk`), and rejects broken `SpiDevice`
     variants via decoded-MISO byte comparison (`bit_reversed_lsb_first`,
     `wrong_cpha_shift`);
   - strict peer checking without helping (`cpol-idle`, `partial-byte`,
     `mosi-setup`, `sclk-overspeed`, `miso-setup`).
4. `Ws2812Strip`:
   - Receiver-equivalence oracle: `Ws2812Strip` (running on its own seeded
     oscillator time-base) and `reference_models.ws2812.Ws2812Decoder` agree on
     all healthy GRB pixel frames and both reject malformed waveforms
     (`short_t1h`, `short_reset_gap`, `partial_pixel`, `missing_leading_reset`),
     while broken `Ws2812Strip` variants (`rgb_order`,
     `miscalibrated_clock_40pct`) fail equivalence against `Ws2812Decoder`.
5. Seed determinism and `#864` (`verification.classifier.traces`) recording:
   - Same seed -> identical edges/measurements; different seed -> distinct
     edges/measurements across all five devices;
   - `SessionRecorder.export_classifier_trace()` produces canonical `#864`
     `traces.Trace` objects that round-trip through `traces.set_bytes` /
     `traces.read_traces`, expose label-free `trace.waveform()`, and pass
     reference decoders via `trace.waveform().signals()`.

Run by `npm run lint`. Standard library only.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

VERIFICATION_DIR = Path(__file__).resolve().parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

from classifier import traces as clf_traces  # noqa: E402
from reference_models.i2c import check_transfer  # noqa: E402
from reference_models.spi import MODES as REF_SPI_MODES, check_burst  # noqa: E402
from reference_models.ws2812 import Ws2812Decoder  # noqa: E402

import bus_devices.i2c_devices as i2c_dev_mod  # noqa: E402
import bus_devices.spi_devices as spi_dev_mod  # noqa: E402
import bus_devices.ws2812_strip as ws2812_dev_mod  # noqa: E402
from bus_devices import (  # noqa: E402
    BUS_ROW_PINS,
    DEFAULT_PINS,
    DeviceTimebase,
    I2cController,
    I2cTarget,
    RecordedTrace,
    SessionRecorder,
    SpiController,
    SpiDevice,
    VirtualI2cBus,
    VirtualSpiBus,
    VirtualWs2812Wire,
    Ws2812Strip,
)


def _drive_raw_ws2812_pulses(
    wire: VirtualWs2812Wire,
    pixels: list[tuple[int, int, int]],
    *,
    leading_low_ns: float = 80_000.0,
    t0h_ns: float = 400.0,
    t1h_ns: float = 800.0,
    t0l_ns: float = 850.0,
    t1l_ns: float = 450.0,
    reset_ns: float = 65_000.0,
    drop_last_bit: bool = False,
) -> None:
    """Build raw DIN transitions in picoseconds directly on `VirtualWs2812Wire`
    without calling `reference_models.ws2812.encode_frame`."""
    bits: list[int] = []
    for g, r, b in pixels:
        word = ((g & 0xFF) << 16) | ((r & 0xFF) << 8) | (b & 0xFF)
        for shift in range(23, -1, -1):
            bits.append((word >> shift) & 1)
    if drop_last_bit and bits:
        bits.pop()

    t_ps = round(leading_low_ns * 1000.0)
    for bit in bits:
        high_ps = round((t1h_ns if bit else t0h_ns) * 1000.0)
        low_ps = round((t1l_ns if bit else t0l_ns) * 1000.0)
        wire.schedule_level_ps(t_ps, 1)
        wire.schedule_level_ps(t_ps + high_ps, 0)
        t_ps += high_ps + low_ps
    wire.run_until_ps(t_ps + round(reset_ns * 1000.0))


class TestIndependenceAndPinMapPhase1b(unittest.TestCase):
    def test_new_devices_do_not_import_reference_models(self):
        """Guard against circular validation: none of the new device modules may
        import its protocol reference model or call its waveform encoder."""
        i2c_src = Path(i2c_dev_mod.__file__).read_text(encoding="utf-8")
        spi_src = Path(spi_dev_mod.__file__).read_text(encoding="utf-8")
        ws_src = Path(ws2812_dev_mod.__file__).read_text(encoding="utf-8")

        self.assertNotIn("reference_models.i2c", i2c_src)
        self.assertNotIn("encode_transfer", i2c_src)
        self.assertNotIn("check_transfer", i2c_src)

        self.assertNotIn("reference_models.spi", spi_src)
        self.assertNotIn("encode_burst", spi_src)
        self.assertNotIn("check_burst", spi_src)

        self.assertNotIn("reference_models.ws2812", ws_src)
        self.assertNotIn("encode_frame", ws_src)
        self.assertNotIn("Ws2812Decoder", ws_src)

    def test_pin_map_covers_i2c_spi_ws2812(self):
        self.assertEqual((DEFAULT_PINS.i2c_scl_port, DEFAULT_PINS.i2c_scl_bit), ("uio", 2))
        self.assertEqual((DEFAULT_PINS.i2c_sda_port, DEFAULT_PINS.i2c_sda_bit), ("uio", 3))
        self.assertEqual((DEFAULT_PINS.spi_cs_port, DEFAULT_PINS.spi_cs_bit), ("uio", 0))
        self.assertEqual((DEFAULT_PINS.spi_mosi_port, DEFAULT_PINS.spi_mosi_bit), ("uio", 1))
        self.assertEqual((DEFAULT_PINS.spi_miso_port, DEFAULT_PINS.spi_miso_bit), ("uio", 2))
        self.assertEqual((DEFAULT_PINS.spi_sclk_port, DEFAULT_PINS.spi_sclk_bit), ("uio", 3))
        self.assertEqual((DEFAULT_PINS.ws2812_din_port, DEFAULT_PINS.ws2812_din_bit), ("uo_out", 7))
        self.assertEqual(
            (
                DEFAULT_PINS.spi_sclk_logical_wire,
                DEFAULT_PINS.spi_mosi_logical_wire,
                DEFAULT_PINS.spi_miso_logical_wire,
                DEFAULT_PINS.spi_cs_logical_wire,
            ),
            (0, 1, 2, 3),
        )
        # DR 0030 lower-row bus pins (`uio[4..7]`) for target/device firmware images.
        self.assertEqual((BUS_ROW_PINS.i2c_scl_port, BUS_ROW_PINS.i2c_scl_bit), ("uio", 6))
        self.assertEqual((BUS_ROW_PINS.i2c_sda_port, BUS_ROW_PINS.i2c_sda_bit), ("uio", 7))
        self.assertEqual((BUS_ROW_PINS.spi_cs_port, BUS_ROW_PINS.spi_cs_bit), ("uio", 4))
        self.assertEqual((BUS_ROW_PINS.spi_mosi_port, BUS_ROW_PINS.spi_mosi_bit), ("uio", 5))
        self.assertEqual((BUS_ROW_PINS.spi_miso_port, BUS_ROW_PINS.spi_miso_bit), ("uio", 6))
        self.assertEqual((BUS_ROW_PINS.spi_sclk_port, BUS_ROW_PINS.spi_sclk_bit), ("uio", 7))


class TestI2cControllerAndTarget(unittest.TestCase):
    def test_reference_model_accepts_healthy_i2c_conversations_both_speed_grades(self):
        """Standard-mode (100 kHz class) and Fast-mode (400 kHz class): write,
        direct read, and write + repeated-START + read with target clock
        stretching, all on seeded independent controller and target clocks."""
        grade_configs = [
            # (fast_mode, nominal_period_ns, ctrl_ppm, ctrl_jit, tgt_ppm, tgt_jit, stretch_ns, seed)
            (False, 11_500.0, 4500.0, 40.0, -3500.0, 25.0, 12_000.0, 88401),
            (True, 2_900.0, -3000.0, 15.0, 4000.0, 12.0, 3_200.0, 88402),
        ]
        for fast_mode, period_ns, c_ppm, c_jit, t_ppm, t_jit, stretch_ns, seed in grade_configs:
            # 1. Write + repeated START + multi-byte read with live clock stretch
            rec = SessionRecorder(
                num_wires=2,
                initial_levels=(1, 1),
                trace_id=f"i2c-sr-{'fast' if fast_mode else 'std'}-{seed}",
                source="test_i2c_healthy",
                protocol_label="i2c",
                metadata={"nominal_bit_period_ns": period_ns, "fast_mode": fast_mode, "seed": seed},
            )
            bus = VirtualI2cBus(recorder=rec)
            ctrl = I2cController(
                DeviceTimebase(period_ns, seed=seed, clock_offset_ppm=c_ppm, jitter_ns=c_jit),
                fast_mode=fast_mode,
                name="i2c_ctrl",
            )
            target = I2cTarget(
                DeviceTimebase(1000.0, seed=seed + 50, clock_offset_ppm=t_ppm, jitter_ns=t_jit),
                address=0x50,
                fast_mode=fast_mode,
                register_map={0x5A: 0xB4, 0x5B: 0x2D},
                stretch_after_ack_ns=stretch_ns,
                name="i2c_tgt",
            )
            bus.attach(ctrl)
            bus.attach(target)
            ctrl.queue_write_read(0x50, bytes([0x5A]), read_len=2)
            bus.run_until_idle(max_time_ns=2_500_000.0)

            self.assertEqual(ctrl.protocol_errors, [])
            self.assertEqual(target.protocol_errors, [])
            self.assertEqual(len(ctrl.completed_transfers), 1)
            xfer = ctrl.completed_transfers[0]
            self.assertTrue(xfer.ok)
            self.assertEqual(xfer.read_data, bytes([0xB4, 0x2D]))
            self.assertGreaterEqual(xfer.stretched_clocks, 1)
            self.assertEqual(target.received_writes, [(0x50, bytes([0x5A]))])

            report = check_transfer(
                rec.signal(0),
                rec.signal(1),
                fast_mode=fast_mode,
            )
            self.assertTrue(report.ok, f"fast_mode={fast_mode}: {report}")
            self.assertEqual(report.address, 0x50)
            self.assertEqual(report.read_bit, 0)
            # Write byte 0x5A, Sr + 0xA1 (0x50 R), read 0xB4 (ACK), read 0x2D (controller NACK)
            self.assertEqual(report.data_bytes, [0x5A, 0xA1, 0xB4, 0x2D])
            self.assertEqual(report.acks, [True, True, True, True, False])
            self.assertGreaterEqual(report.stretched_clocks, 1)

    def test_reference_model_rejects_broken_i2c_controller_and_target_variants(self):
        # Broken I2cController variants rejected by check_transfer and flagged by I2cTarget
        ctrl_faults = [
            ("short_stop_setup", "t_SU;STO"),
            ("overspeed_clock", "t_SCL period"),
            ("short_start_hold", "t_HD;STA"),
        ]
        for fault, expected_sub in ctrl_faults:
            rec = SessionRecorder(num_wires=2, initial_levels=(1, 1), protocol_label="i2c")
            bus = VirtualI2cBus(recorder=rec)
            bad_ctrl = I2cController(
                DeviceTimebase(3000.0, seed=88410),
                fast_mode=True,
                fault_mode=fault,
                name=f"bad_ctrl_{fault}",
            )
            tgt = I2cTarget(
                DeviceTimebase(1000.0, seed=88411),
                address=0x50,
                fast_mode=True,
                name="strict_tgt",
            )
            bus.attach(bad_ctrl)
            bus.attach(tgt)
            bad_ctrl.queue_write(0x50, bytes([0x5A]))
            bus.run_until_idle(max_time_ns=500_000.0)

            rep = check_transfer(rec.signal(0), rec.signal(1), fast_mode=True)
            self.assertFalse(rep.ok, f"{fault} unexpectedly passed check_transfer: {rep}")
            self.assertTrue(
                any(expected_sub in v for v in rep.violations),
                f"{fault}: expected {expected_sub!r} in {rep.violations}",
            )
            self.assertTrue(
                any(e.kind == "timing" for e in tgt.protocol_errors),
                f"target failed to report timing error for {fault}: {tgt.protocol_errors}",
            )

        # Broken I2cTarget variants rejected by check_transfer and flagged by I2cController
        for tgt_fault, expected_err_kind in (
            ("sda_change_while_scl_high", "sda-unstable-high"),
            ("stuck_sda_low", "bus-stuck"),
        ):
            rec = SessionRecorder(num_wires=2, initial_levels=(1, 1), protocol_label="i2c")
            bus = VirtualI2cBus(recorder=rec)
            ctrl = I2cController(
                DeviceTimebase(3000.0, seed=88412),
                fast_mode=True,
                name="strict_ctrl",
            )
            bad_tgt = I2cTarget(
                DeviceTimebase(1000.0, seed=88413),
                address=0x50,
                fast_mode=True,
                tx_bytes=bytes([0x00]),
                fault_mode=tgt_fault,
                name=f"bad_tgt_{tgt_fault}",
            )
            bus.attach(ctrl)
            bus.attach(bad_tgt)
            ctrl.queue_read(0x50, read_len=1)
            bus.run_until_idle(max_time_ns=500_000.0)

            rejected = False
            try:
                rep = check_transfer(rec.signal(0), rec.signal(1), fast_mode=True)
                rejected = not rep.ok
            except ValueError:
                rejected = True
            self.assertTrue(rejected, f"broken I2cTarget ({tgt_fault}) was not rejected by check_transfer")
            self.assertIn(
                expected_err_kind,
                {e.kind for e in ctrl.protocol_errors},
                f"controller did not report {expected_err_kind!r}: {ctrl.protocol_errors}",
            )

    def test_i2c_controller_reports_unexpected_nack_and_stretch_timeout_without_helping(self):
        # 1. Wrong target address -> NACK -> controller reports unexpected-nack and aborts data
        rec = SessionRecorder(num_wires=2, initial_levels=(1, 1), protocol_label="i2c")
        bus = VirtualI2cBus(recorder=rec)
        ctrl = I2cController(DeviceTimebase(3000.0, seed=88414), fast_mode=True)
        tgt = I2cTarget(DeviceTimebase(1000.0, seed=88415), address=0x51, fast_mode=True)
        bus.attach(ctrl)
        bus.attach(tgt)
        ctrl.queue_write(0x50, bytes([0x5A, 0xA5]))
        bus.run_until_idle(max_time_ns=400_000.0)

        self.assertIn("unexpected-nack", {e.kind for e in ctrl.protocol_errors})
        self.assertFalse(ctrl.completed_transfers[0].ok)
        # Controller must NOT send the payload bytes when address was NACKed ("never helps")
        rep = check_transfer(rec.signal(0), rec.signal(1), fast_mode=True)
        self.assertEqual(rep.data_bytes, [])
        self.assertEqual(rep.acks, [False])

        # 2. Target stretches beyond max_stretch_ns -> controller reports stretch-timeout
        bus2 = VirtualI2cBus()
        ctrl2 = I2cController(
            DeviceTimebase(3000.0, seed=88416),
            fast_mode=True,
            max_stretch_ns=15_000.0,
        )
        tgt2 = I2cTarget(
            DeviceTimebase(1000.0, seed=88417),
            address=0x50,
            fast_mode=True,
            stretch_after_ack_ns=40_000.0,
        )
        bus2.attach(ctrl2)
        bus2.attach(tgt2)
        ctrl2.queue_write(0x50, bytes([0x5A]))
        bus2.run_until_idle(max_time_ns=400_000.0)
        self.assertIn("stretch-timeout", {e.kind for e in ctrl2.protocol_errors})

    def test_i2c_controller_records_per_transfer_windows_for_multi_transfer_grading(self):
        rec = SessionRecorder(num_wires=2, initial_levels=(1, 1), protocol_label="i2c")
        bus = VirtualI2cBus(recorder=rec)
        ctrl = I2cController(
            DeviceTimebase(2900.0, seed=88418, clock_offset_ppm=2200.0, jitter_ns=12.0),
            fast_mode=True,
        )
        tgt = I2cTarget(
            DeviceTimebase(1000.0, seed=88419, clock_offset_ppm=-1800.0, jitter_ns=10.0),
            address=0x50,
            fast_mode=True,
            register_map={0x10: 0xA5, 0x20: 0x3C},
        )
        bus.attach(ctrl)
        bus.attach(tgt)
        ctrl.queue_write_read(0x50, bytes([0x10]), read_len=1)
        ctrl.queue_write_read(0x50, bytes([0x20]), read_len=1)
        bus.run_until_idle(max_time_ns=1_000_000.0)

        self.assertEqual(len(ctrl.completed_transfers), 2)
        t0, t1 = ctrl.completed_transfers
        self.assertGreater(t0.t_stop_ns, t0.t_start_ns)
        self.assertGreater(t1.t_start_ns, t0.t_stop_ns)
        rep0 = check_transfer(
            rec.signal(0), rec.signal(1), t0=t0.t_start_ns, t1=t0.t_stop_ns, fast_mode=True
        )
        rep1 = check_transfer(
            rec.signal(0), rec.signal(1), t0=t1.t_start_ns, t1=t1.t_stop_ns, fast_mode=True
        )
        self.assertTrue(rep0.ok)
        self.assertTrue(rep1.ok)
        self.assertEqual(rep0.data_bytes, [0x10, 0xA1, 0xA5])
        self.assertEqual(rep1.data_bytes, [0x20, 0xA1, 0x3C])


class TestSpiControllerAndDevice(unittest.TestCase):
    F_CLK_HZ = 50_000_000.0  # 80 ns f_clk/4 ceiling

    def test_reference_model_accepts_all_four_spi_modes_with_offset_and_jitter(self):
        mosi_payload = bytes([0xA5, 0x3C, 0xD2])
        miso_payload = bytes([0xC3, 0x5A, 0x96])
        for mode_num in range(4):
            cpol = (mode_num >> 1) & 1
            rec = SessionRecorder(
                num_wires=4,
                initial_levels=(cpol, 0, 0, 1),
                trace_id=f"spi-mode{mode_num}",
                protocol_label="spi",
                metadata={"nominal_bit_period_ns": 200.0, "mode": mode_num},
            )
            bus = VirtualSpiBus(recorder=rec, sclk_idle=cpol)
            ctrl = SpiController(
                DeviceTimebase(200.0, seed=88420 + mode_num, clock_offset_ppm=6000.0, jitter_ns=8.0),
                mode=mode_num,
                name=f"spi_ctrl_m{mode_num}",
            )
            dev = SpiDevice(
                DeviceTimebase(200.0, seed=88430 + mode_num, clock_offset_ppm=-5000.0, jitter_ns=3.0),
                mode=mode_num,
                miso_delay_ns=15.0,
                tx_bytes=miso_payload,
                name=f"spi_dev_m{mode_num}",
            )
            bus.connect(controller=ctrl, device=dev)
            ctrl.queue_burst(mosi_payload)
            bus.run_until_idle(max_time_ns=200_000.0)

            self.assertEqual(ctrl.protocol_errors, [], f"mode {mode_num}: {ctrl.protocol_errors}")
            self.assertEqual(dev.protocol_errors, [], f"mode {mode_num}: {dev.protocol_errors}")
            self.assertEqual(ctrl.completed_bursts[0].rx_bytes, miso_payload)
            self.assertEqual(dev.received_bursts[0], mosi_payload)

            rep = check_burst(
                rec.signal(0),
                rec.signal(1),
                rec.signal(2),
                rec.signal(3),
                REF_SPI_MODES[mode_num],
                self.F_CLK_HZ,
            )
            self.assertTrue(rep.ok, f"mode {mode_num}: {rep}")
            self.assertEqual(rep.mosi_bytes, list(mosi_payload))
            self.assertEqual(rep.miso_bytes, list(miso_payload))

            # Also verify back-to-back separate CS bursts consume one TX byte per burst
            bus_two = VirtualSpiBus(sclk_idle=cpol)
            ctrl_two = SpiController(DeviceTimebase(160.0, seed=88460 + mode_num), mode=mode_num)
            dev_two = SpiDevice(
                DeviceTimebase(160.0, seed=88470 + mode_num),
                mode=mode_num,
                tx_bytes=bytes([0xC3, 0x5A]),
            )
            bus_two.connect(controller=ctrl_two, device=dev_two)
            ctrl_two.queue_burst(bytes([0xA5]))
            ctrl_two.queue_burst(bytes([0x3C]))
            bus_two.run_until_idle(max_time_ns=200_000.0)
            self.assertEqual([b.rx_bytes for b in ctrl_two.completed_bursts], [b"\xC3", b"\x5A"])
            self.assertEqual(dev_two.received_bursts, [b"\xA5", b"\x3C"])

    def test_reference_model_rejects_broken_spi_controller_and_device_variants(self):
        """Broken SpiController variants fail `check_burst` model violations;
        broken SpiDevice variants (which drive only MISO) fail `check_burst`
        decoded-MISO byte comparison and/or controller MISO setup checks."""
        # 1. Broken SpiController variants -> check_burst model violations
        ctrl_cases = [
            ("wrong_cpol_idle", 120.0, "CPOL", "cpol-idle"),
            ("partial_byte_7bits", 120.0, "whole number of bytes", "partial-byte"),
            ("over_ceiling_sclk", 60.0, "f_clk/4 ceiling", "sclk-overspeed"),
        ]
        for fault, period_ns, expected_violation, expected_dev_err in ctrl_cases:
            init_sclk = 1 if fault == "wrong_cpol_idle" else 0
            rec = SessionRecorder(num_wires=4, initial_levels=(init_sclk, 0, 0, 1), protocol_label="spi")
            bus = VirtualSpiBus(recorder=rec, sclk_idle=init_sclk)
            bad_ctrl = SpiController(
                DeviceTimebase(period_ns, seed=88440),
                mode=0,
                fault_mode=fault if fault != "over_ceiling_sclk" else None,
            )
            dev = SpiDevice(
                DeviceTimebase(120.0, seed=88441),
                mode=0,
                tx_bytes=bytes([0xC3]),
                min_sclk_period_ns=80.0,
            )
            bus.connect(controller=bad_ctrl, device=dev)
            bad_ctrl.queue_burst(bytes([0xA5]))
            bus.run_until_idle(max_time_ns=100_000.0)

            rep = check_burst(
                rec.signal(0),
                rec.signal(1),
                rec.signal(2),
                rec.signal(3),
                REF_SPI_MODES[0],
                self.F_CLK_HZ,
            )
            self.assertFalse(rep.ok, f"{fault} unexpectedly had 0 model violations: {rep}")
            self.assertTrue(
                any(expected_violation in v for v in rep.violations),
                f"{fault}: expected {expected_violation!r} in {rep.violations}",
            )
            self.assertIn(
                expected_dev_err,
                {e.kind for e in dev.protocol_errors},
                f"SpiDevice did not report {expected_dev_err!r} for {fault}: {dev.protocol_errors}",
            )

        # 2. Zero MOSI setup controller variant -> flagged live by SpiDevice ("mosi-setup")
        bus_zs = VirtualSpiBus(sclk_idle=0)
        zs_ctrl = SpiController(
            DeviceTimebase(120.0, seed=88442),
            mode=0,
            fault_mode="zero_mosi_setup",
        )
        zs_dev = SpiDevice(
            DeviceTimebase(120.0, seed=88443),
            mode=0,
            tx_bytes=bytes([0x5A]),
            min_mosi_setup_ns=15.0,
        )
        bus_zs.connect(controller=zs_ctrl, device=zs_dev)
        zs_ctrl.queue_burst(bytes([0xA5]))
        bus_zs.run_until_idle(max_time_ns=100_000.0)
        self.assertIn("mosi-setup", {e.kind for e in zs_dev.protocol_errors})

        # 3. Broken SpiDevice variants -> rejected by check_burst decoded-MISO byte comparison
        expected_miso = [0xB4, 0xC3]  # asymmetric bytes (LSB-first 0xB4 -> 0x2D)
        for dev_fault in ("bit_reversed_lsb_first", "wrong_cpha_shift"):
            rec = SessionRecorder(num_wires=4, initial_levels=(0, 0, 0, 1), protocol_label="spi")
            bus = VirtualSpiBus(recorder=rec, sclk_idle=0)
            ctrl = SpiController(
                DeviceTimebase(160.0, seed=88444),
                mode=0,
                min_miso_setup_ns=15.0,
            )
            bad_dev = SpiDevice(
                DeviceTimebase(160.0, seed=88445),
                mode=0,
                miso_delay_ns=12.0,
                tx_bytes=bytes(expected_miso),
                fault_mode=dev_fault,
            )
            bus.connect(controller=ctrl, device=bad_dev)
            ctrl.queue_burst(bytes([0xA5, 0x3C]))
            bus.run_until_idle(max_time_ns=100_000.0)

            rep = check_burst(
                rec.signal(0),
                rec.signal(1),
                rec.signal(2),
                rec.signal(3),
                REF_SPI_MODES[0],
                self.F_CLK_HZ,
            )
            self.assertNotEqual(
                rep.miso_bytes,
                expected_miso,
                f"broken SpiDevice ({dev_fault}) unexpectedly matched expected MISO bytes",
            )
            if dev_fault == "wrong_cpha_shift":
                self.assertIn("miso-setup", {e.kind for e in ctrl.protocol_errors})

        # 4. SpiController expected_rx check flags rx-mismatch without altering rx_bytes
        bus_rx = VirtualSpiBus(sclk_idle=0)
        ctrl_rx = SpiController(DeviceTimebase(160.0, seed=88446), mode=0)
        dev_rx = SpiDevice(
            DeviceTimebase(160.0, seed=88447),
            mode=0,
            tx_bytes=bytes([0xA5]),
        )
        bus_rx.connect(controller=ctrl_rx, device=dev_rx)
        ctrl_rx.queue_burst(bytes([0x3C]), expected_rx=bytes([0xFF]))
        bus_rx.run_until_idle(max_time_ns=100_000.0)
        self.assertEqual(ctrl_rx.completed_bursts[0].rx_bytes, b"\xA5")
        self.assertFalse(ctrl_rx.completed_bursts[0].ok)
        self.assertIn("rx-mismatch", {e.kind for e in ctrl_rx.protocol_errors})

        # 5. SpiController flags peripheral keeping MISO driven after CS release
        bus_md = VirtualSpiBus(sclk_idle=0, miso_driven=True)
        ctrl_md = SpiController(DeviceTimebase(160.0, seed=88448), mode=0)
        dev_md = SpiDevice(DeviceTimebase(160.0, seed=88449), mode=0, tx_bytes=bytes([0x5A]))
        bus_md.connect(controller=ctrl_md, device=dev_md)
        ctrl_md.queue_burst(bytes([0xA5]), expected_rx=bytes([0x5A]))
        bus_md.run_until_idle(max_time_ns=100_000.0)
        self.assertFalse(ctrl_md.completed_bursts[0].ok)
        self.assertIn("miso-not-released", {e.kind for e in ctrl_md.protocol_errors})


class TestWs2812Strip(unittest.TestCase):
    def test_strip_and_reference_decoder_agree_on_good_and_broken_waveforms(self):
        pixels_1 = [(0x12, 0x34, 0x56), (0xA5, 0x5A, 0xC3), (0x00, 0xFF, 0x80)]

        # 1. Healthy stream with seeded strip oscillator offset (+12,000 ppm) & jitter (+-10 ns)
        rec = SessionRecorder(num_wires=1, initial_levels=(0,), protocol_label="ws2812")
        wire = VirtualWs2812Wire(recorder=rec)
        strip = Ws2812Strip(
            DeviceTimebase(1250.0, seed=88450, clock_offset_ppm=12_000.0, jitter_ns=10.0),
            num_pixels=3,
            name="ws_strip",
        )
        wire.attach(strip)
        _drive_raw_ws2812_pulses(wire, pixels_1)

        dec = Ws2812Decoder().decode(rec.signal(0), 0.0, wire.now_ns)
        self.assertEqual(dec.violations, [])
        self.assertEqual(strip.protocol_errors, [])
        self.assertEqual(len(dec.latched_frames), 1)
        self.assertEqual(len(strip.latched_frames), 1)
        self.assertEqual(dec.latched_frames[0].pixels(), pixels_1)
        self.assertEqual(strip.latched_frames[0], pixels_1)
        self.assertEqual(strip.current_pixels, pixels_1)

        # 2. Broken waveforms: BOTH Ws2812Decoder and Ws2812Strip reject, strip refuses to latch
        broken_waveforms = [
            ("short_t1h", dict(t1h_ns=610.0, t1l_ns=640.0), "high", "high-width"),
            ("short_reset_gap", dict(t0l_ns=6000.0), "low", "low-width"),
            ("partial_pixel", dict(drop_last_bit=True), "partial-pixel", "partial-pixel"),
            ("missing_leading_reset", dict(leading_low_ns=5000.0), "leading-reset", "leading-reset"),
        ]
        for label, kw, dec_kind, strip_kind in broken_waveforms:
            rec_b = SessionRecorder(num_wires=1, initial_levels=(0,), protocol_label="ws2812")
            wire_b = VirtualWs2812Wire(recorder=rec_b)
            strip_b = Ws2812Strip(DeviceTimebase(1250.0, seed=88451), num_pixels=3)
            wire_b.attach(strip_b)
            _drive_raw_ws2812_pulses(wire_b, pixels_1, **kw)

            dec_b = Ws2812Decoder().decode(rec_b.signal(0), 0.0, wire_b.now_ns)
            self.assertIn(
                dec_kind,
                {v.kind for v in dec_b.violations},
                f"{label}: Ws2812Decoder missed {dec_kind!r}: {dec_b.violations}",
            )
            self.assertIn(
                strip_kind,
                {e.kind for e in strip_b.protocol_errors},
                f"{label}: Ws2812Strip missed {strip_kind!r}: {strip_b.protocol_errors}",
            )
            if strip_kind != "leading-reset":
                # Strip never helps / never latches corrupted frames onto LEDs
                self.assertEqual(strip_b.latched_frames, [], f"{label}: strip latched bad frame")

        # 3. Deliberately broken Ws2812Strip variants fail equivalence against Ws2812Decoder
        for strip_fault in ("rgb_order", "miscalibrated_clock_40pct"):
            rec_f = SessionRecorder(num_wires=1, initial_levels=(0,), protocol_label="ws2812")
            wire_f = VirtualWs2812Wire(recorder=rec_f)
            bad_strip = Ws2812Strip(
                DeviceTimebase(1250.0, seed=88452),
                num_pixels=3,
                fault_mode=strip_fault,
            )
            wire_f.attach(bad_strip)
            _drive_raw_ws2812_pulses(wire_f, pixels_1)

            dec_f = Ws2812Decoder().decode(rec_f.signal(0), 0.0, wire_f.now_ns)
            self.assertEqual(dec_f.violations, [])
            ref_pixels = dec_f.latched_frames[0].pixels()
            strip_ok_and_equal = (
                not bad_strip.protocol_errors
                and len(bad_strip.latched_frames) == 1
                and bad_strip.latched_frames[0] == ref_pixels
            )
            self.assertFalse(
                strip_ok_and_equal,
                f"broken Ws2812Strip ({strip_fault}) unexpectedly agreed with Ws2812Decoder",
            )


class TestSeedDeterminismAnd864Traces(unittest.TestCase):
    def _run_i2c_pair(self, seed: int) -> tuple[RecordedTrace, clf_traces.Trace]:
        rec = SessionRecorder(
            num_wires=2,
            initial_levels=(1, 1),
            trace_id=f"i2c-seed-{seed}",
            source="bus_devices.i2c",
            protocol_label="i2c",
            metadata={"nominal_bit_period_ns": 3000.0, "seed": seed},
        )
        bus = VirtualI2cBus(recorder=rec)
        ctrl = I2cController(
            DeviceTimebase(3000.0, seed=seed, clock_offset_ppm=2500.0, jitter_ns=15.0),
            fast_mode=True,
        )
        tgt = I2cTarget(
            DeviceTimebase(1000.0, seed=seed + 100, clock_offset_ppm=-2500.0, jitter_ns=15.0),
            address=0x50,
            fast_mode=True,
            register_map={0x10: 0xA5},
            stretch_after_ack_ns=2800.0,
        )
        bus.attach(ctrl)
        bus.attach(tgt)
        ctrl.queue_write_read(0x50, bytes([0x10]), read_len=1)
        bus.run_until_idle(max_time_ns=500_000.0)
        return rec.export_trace(), rec.export_classifier_trace(bit_time_ns=3000.0)

    def _run_spi_pair(self, seed: int) -> tuple[RecordedTrace, clf_traces.Trace]:
        rec = SessionRecorder(
            num_wires=4,
            initial_levels=(0, 0, 0, 1),
            trace_id=f"spi-seed-{seed}",
            source="bus_devices.spi",
            protocol_label="spi",
            metadata={"nominal_bit_period_ns": 200.0, "seed": seed},
        )
        bus = VirtualSpiBus(recorder=rec, sclk_idle=0)
        ctrl = SpiController(
            DeviceTimebase(200.0, seed=seed, clock_offset_ppm=4000.0, jitter_ns=9.0),
            mode=0,
        )
        dev = SpiDevice(
            DeviceTimebase(200.0, seed=seed + 100, clock_offset_ppm=-4000.0, jitter_ns=4.0),
            mode=0,
            miso_delay_ns=16.0,
            tx_bytes=bytes([0x5A, 0xC3]),
        )
        bus.connect(controller=ctrl, device=dev)
        ctrl.queue_burst(bytes([0xA5, 0x3C]))
        bus.run_until_idle(max_time_ns=100_000.0)
        return rec.export_trace(), rec.export_classifier_trace(bit_time_ns=200.0)

    def _run_ws2812(self, seed: int) -> tuple[list[int], int, clf_traces.Trace]:
        rec = SessionRecorder(
            num_wires=1,
            initial_levels=(0,),
            trace_id=f"ws2812-seed-{seed}",
            source="bus_devices.ws2812",
            protocol_label="ws2812",
            metadata={"nominal_bit_period_ns": 1250.0, "seed": seed},
        )
        wire = VirtualWs2812Wire(recorder=rec)
        strip = Ws2812Strip(
            DeviceTimebase(1250.0, seed=seed, clock_offset_ppm=8000.0, jitter_ns=12.0),
            num_pixels=2,
        )
        wire.attach(strip)
        _drive_raw_ws2812_pulses(wire, [(0x11, 0x22, 0x33), (0x44, 0x55, 0x66)])
        return (
            list(strip.measured_high_widths_ps),
            strip.latch_timestamps_ps[0],
            rec.export_classifier_trace(bit_time_ns=1250.0),
        )

    def test_same_seed_identical_different_seed_distinct_and_864_format_valid(self):
        # I2C controller + target seed determinism & #864 Trace
        i2c_r1, i2c_t1 = self._run_i2c_pair(7101)
        i2c_r2, _ = self._run_i2c_pair(7101)
        i2c_r3, _ = self._run_i2c_pair(7102)
        self.assertEqual(i2c_r1.wires[0].transitions, i2c_r2.wires[0].transitions)
        self.assertEqual(i2c_r1.wires[1].transitions, i2c_r2.wires[1].transitions)
        self.assertNotEqual(i2c_r1.wires[0].transitions, i2c_r3.wires[0].transitions)
        self.assertNotEqual(i2c_r1.wires[1].transitions, i2c_r3.wires[1].transitions)
        # Non-20ns-quantized picosecond edges on both controller SCL and target SDA
        self.assertTrue(any(round(t * 1000) % 20_000 != 0 for t, _ in i2c_r1.wires[0].transitions))
        self.assertTrue(any(round(t * 1000) % 20_000 != 0 for t, _ in i2c_r1.wires[1].transitions))

        # SPI controller + device seed determinism & #864 Trace
        spi_r1, spi_t1 = self._run_spi_pair(7201)
        spi_r2, _ = self._run_spi_pair(7201)
        spi_r3, _ = self._run_spi_pair(7202)
        for w in range(4):
            self.assertEqual(spi_r1.wires[w].transitions, spi_r2.wires[w].transitions)
        self.assertNotEqual(spi_r1.wires[0].transitions, spi_r3.wires[0].transitions)  # controller SCLK
        self.assertNotEqual(spi_r1.wires[2].transitions, spi_r3.wires[2].transitions)  # device MISO
        self.assertTrue(any(round(t * 1000) % 20_000 != 0 for t, _ in spi_r1.wires[2].transitions))

        # WS2812 strip seed determinism & #864 Trace
        ws_w1, ws_l1, ws_t1 = self._run_ws2812(7301)
        ws_w2, ws_l2, _ = self._run_ws2812(7301)
        ws_w3, ws_l3, _ = self._run_ws2812(7302)
        self.assertEqual((ws_w1, ws_l1), (ws_w2, ws_l2))
        self.assertNotEqual((ws_w1, ws_l1), (ws_w3, ws_l3))

        # Validate #864 Trace format contract (`verification/classifier/traces.py`)
        blob = clf_traces.set_bytes([i2c_t1, spi_t1, ws_t1])
        parsed = {t.label: t for t in clf_traces.read_traces(blob)}
        self.assertEqual(set(parsed.keys()), {"i2c", "spi", "ws2812"})

        for lbl, tr in parsed.items():
            wf = tr.waveform()
            self.assertIsInstance(wf, clf_traces.Waveform)
            self.assertFalse(hasattr(wf, "label"))
            self.assertFalse(hasattr(wf, "bit_time_ns"))
            self.assertFalse(hasattr(wf, "params"))

        # Feed #864 Waveform.signals() back into all 3 reference models
        i2c_sigs = parsed["i2c"].waveform().signals()
        self.assertTrue(check_transfer(i2c_sigs[0], i2c_sigs[1], fast_mode=True).ok)

        spi_sigs = parsed["spi"].waveform().signals()
        spi_rep = check_burst(
            spi_sigs[0], spi_sigs[1], spi_sigs[2], spi_sigs[3], REF_SPI_MODES[0], 50_000_000.0
        )
        self.assertTrue(spi_rep.ok)
        self.assertEqual(spi_rep.mosi_bytes, [0xA5, 0x3C])
        self.assertEqual(spi_rep.miso_bytes, [0x5A, 0xC3])

        ws_sigs = parsed["ws2812"].waveform().signals()
        ws_dec = Ws2812Decoder().decode(ws_sigs[0], 0.0, float(parsed["ws2812"].duration_ns))
        self.assertEqual(ws_dec.violations, [])
        self.assertEqual(ws_dec.latched_frames[0].pixels(), [(0x11, 0x22, 0x33), (0x44, 0x55, 0x66)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
