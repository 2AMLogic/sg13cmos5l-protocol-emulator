#!/usr/bin/env python3
"""Simulator-free unit and reference-oracle tests for `verification/bus_devices/` (issue #879).

Exercises:
1. Seeded independent `DeviceTimebase` (clock offset in ppm + per-edge jitter in ps):
   same seed -> identical edge timestamps; different seed -> distinct timestamps;
   edges scheduled in real time (ps/ns), independent of any chip clock cycle grid.
2. Independent reactive `CanBusNode` (no encoder/CRC/stuffing shared with
   `reference_models/can_2a.py`):
   - `CanReceiver.decode` accepts every healthy frame the node transmits (including
     with seeded clock offset and jitter);
   - `CanReceiver.decode` rejects deliberately broken `CanBusNode` variants
     (`bad_crc`, `no_stuff`, `dominant_delimiter`, `timing_stretch`);
   - live reactive wired-AND ACK when a peer receives a valid frame;
   - automatic retry when unacknowledged (peer absent, or corrupted CRC on first attempt);
   - live bitwise arbitration loss, switch to receive+ACK, and automatic retransmission;
   - protocol error reporting (`crc`, `stuff`, `form`, `bit-timing`) without helping a
     broken sender.
3. Independent reactive `UartTerminal` (no encoder/decoder shared with
   `reference_models/uart.py`):
   - `UartDecoder.decode` + `check_frame` accepts every healthy frame the terminal
     transmits (including with seeded clock offset and jitter);
   - `UartDecoder` rejects deliberately broken `UartTerminal` variants
     (`missing_stop_bit`, `rate_error_slow`);
   - live reply checking reports `framing`, `timing`, and `false-start` errors without
     helping a broken sender, and supports two-way `auto_reply` conversations.
4. `SessionRecorder` / `RecordedTrace` (#864-aligned `waveform.Signal` trace export):
   - up to 4 logical wires (no chip pin numbers in classifier input);
   - classifier input strips labels, bit rate, and generator parameters;
   - byte-identical JSON output for identical seeds, round-trip reconstruction to `Signal`.
5. Mid-run device swap script (`verification/bus_devices/swap_demo.py`):
   - swaps from CAN 2.0A node (half 1) to UART terminal (half 2) mid-run and reports
     the verified outcome of each half, both programmatically and via CLI `--json`.

Run by `npm run lint`. Standard library only.
"""

from __future__ import annotations

import gc
import json
import subprocess
import sys
import unittest
import weakref
from pathlib import Path

VERIFICATION_DIR = Path(__file__).resolve().parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

from reference_models.can_2a import CanReceiver  # noqa: E402
from reference_models.uart import UartDecoder, UartFrameError, bit_period_ns  # noqa: E402

import bus_devices.can_node as can_node_mod  # noqa: E402
import bus_devices.uart_terminal as uart_term_mod  # noqa: E402
from bus_devices.sim import VirtualCanEndpoint  # noqa: E402
from bus_devices import (  # noqa: E402
    DEFAULT_PINS,
    CanBusNode,
    DeviceTimebase,
    DiscreteEventSim,
    PinMap,
    RecordedTrace,
    SessionRecorder,
    UartTerminal,
    VirtualCanBus,
    VirtualUartLink,
    run_swap_demo,
)


class TestIndependenceAndPinMap(unittest.TestCase):
    def test_devices_do_not_import_reference_model_encoders(self):
        """Prevent circular validation: device implementations must not import
        `reference_models.can_2a` or `reference_models.uart`."""
        can_src = Path(can_node_mod.__file__).read_text(encoding="utf-8")
        uart_src = Path(uart_term_mod.__file__).read_text(encoding="utf-8")
        self.assertNotIn("reference_models.can_2a", can_src)
        self.assertNotIn("encode_frame", can_src)
        self.assertNotIn("reference_models.uart", uart_src)

    def test_pin_map_centralized(self):
        self.assertIsInstance(DEFAULT_PINS, PinMap)
        self.assertEqual((DEFAULT_PINS.can_tx_port, DEFAULT_PINS.can_tx_bit), ("uo_out", 0))
        self.assertEqual((DEFAULT_PINS.can_rx_port, DEFAULT_PINS.can_rx_bit), ("ui_in", 0))
        self.assertEqual((DEFAULT_PINS.uart_tx_port, DEFAULT_PINS.uart_tx_bit), ("uo_out", 0))
        self.assertEqual((DEFAULT_PINS.uart_rx_port, DEFAULT_PINS.uart_rx_bit), ("ui_in", 1))
        self.assertEqual((DEFAULT_PINS.mode_port, DEFAULT_PINS.mode_bit), ("ui_in", 7))
        self.assertEqual(DEFAULT_PINS.max_logical_wires, 4)


class TestDeviceTimebase(unittest.TestCase):
    def test_same_seed_gives_identical_edges_different_seed_differs(self):
        tb_a1 = DeviceTimebase(
            nominal_bit_period_ns=8000.0,
            seed=87901,
            clock_offset_ppm=1800.0,
            jitter_ns=45.0,
        )
        tb_a2 = DeviceTimebase(
            nominal_bit_period_ns=8000.0,
            seed=87901,
            clock_offset_ppm=1800.0,
            jitter_ns=45.0,
        )
        tb_b = DeviceTimebase(
            nominal_bit_period_ns=8000.0,
            seed=87902,
            clock_offset_ppm=1800.0,
            jitter_ns=45.0,
        )
        edges_a1 = tb_a1.schedule_frame_edges_ps(1_000_000, 48)
        edges_a2 = tb_a2.schedule_frame_edges_ps(1_000_000, 48)
        edges_b = tb_b.schedule_frame_edges_ps(1_000_000, 48)
        self.assertEqual(edges_a1, edges_a2)
        self.assertNotEqual(edges_a1, edges_b)
        # Strictly monotonic in picoseconds and not quantized to 20 ns (20,000 ps) chip cycles.
        self.assertTrue(all(b > a for a, b in zip(edges_a1, edges_a1[1:])))
        self.assertTrue(any(e % 20_000 != 0 for e in edges_a1))

    def test_clock_offset_ppm_scales_effective_period(self):
        tb_fast = DeviceTimebase(nominal_bit_period_ns=1000.0, seed=1, clock_offset_ppm=5000.0)
        tb_slow = DeviceTimebase(nominal_bit_period_ns=1000.0, seed=1, clock_offset_ppm=-5000.0)
        self.assertAlmostEqual(tb_fast.effective_bit_period_ns, 1000.0 / 1.005, places=6)
        self.assertAlmostEqual(tb_slow.effective_bit_period_ns, 1000.0 / 0.995, places=6)


class TestCanBusNode(unittest.TestCase):
    NOMINAL_NS = 8000.0

    def test_reference_model_accepts_healthy_can_node_frames(self):
        cases = [
            (0x5A5, bytes([0x11, 0x1F, 0x22]), 2000.0, 35.0, 101),
            (0x123, bytes([0xAB, 0xCD, 0x5A]), -2000.0, 35.0, 102),
            (0x000, b"", 0.0, 20.0, 103),
            (0x300, bytes([0x00, 0xFF, 0x00, 0xFF]), 1200.0, 25.0, 104),
            (0x7FF, bytes(range(8)), -1500.0, 30.0, 105),
        ]
        for can_id, payload, ppm, jit_ns, seed in cases:
            recorder = SessionRecorder(num_wires=1, initial_levels=(1,), source="test_can_healthy")
            bus = VirtualCanBus(recorder=recorder)
            tx = CanBusNode(
                DeviceTimebase(self.NOMINAL_NS, seed=seed, clock_offset_ppm=ppm, jitter_ns=jit_ns),
                name="tx",
            )
            rx = CanBusNode(
                DeviceTimebase(self.NOMINAL_NS, seed=seed + 500, clock_offset_ppm=-ppm / 2, jitter_ns=15.0),
                name="rx",
            )
            bus.attach(tx)
            bus.attach(rx)
            tx.queue_frame(can_id, payload, max_attempts=3)
            bus.run_until_idle(max_time_ns=2_000_000.0)

            self.assertEqual(len(tx.tx_results), 1)
            self.assertTrue(tx.tx_results[0].acked)
            self.assertEqual(tx.tx_results[0].attempts, 1)
            self.assertEqual(tx.protocol_errors, [])
            self.assertEqual(rx.protocol_errors, [])
            self.assertEqual(len(rx.received_frames), 1)
            self.assertEqual(rx.received_frames[0].can_id, can_id)
            self.assertEqual(rx.received_frames[0].data, payload)
            self.assertTrue(rx.received_frames[0].acked_by_self)

            sig = recorder.signal(0)
            decoded = CanReceiver(self.NOMINAL_NS).decode(sig, 0.0, bus.now_ns + self.NOMINAL_NS)
            self.assertEqual(decoded.violations, [], f"case {can_id:#x}: {decoded.violations}")
            self.assertEqual(len(decoded.frames), 1)
            frame = decoded.frames[0]
            self.assertEqual(frame.can_id, can_id)
            self.assertEqual(frame.dlc, len(payload))
            self.assertEqual(frame.data, list(payload))
            self.assertTrue(frame.crc_ok)
            self.assertEqual(frame.ack_slot_level, 0)

    def test_reference_model_rejects_broken_can_variants(self):
        broken_cases = [
            ("bad_crc", 0x5A5, bytes([0x11, 0x1F, 0x22]), "crc"),
            ("no_stuff", 0x000, bytes([0x00, 0x00]), "stuff"),
            ("dominant_delimiter", 0x123, bytes([0xAB, 0xCD, 0x5A]), "form"),
            ("timing_stretch", 0x123, bytes([0x55, 0xAA]), "bit-timing"),
        ]
        for fault, can_id, payload, expected_kind in broken_cases:
            recorder = SessionRecorder(num_wires=1, initial_levels=(1,), source=f"broken_{fault}")
            bus = VirtualCanBus(recorder=recorder)
            bad_tx = CanBusNode(
                DeviceTimebase(self.NOMINAL_NS, seed=404),
                name="bad_tx",
                fault_mode=fault,
            )
            peer = CanBusNode(
                DeviceTimebase(self.NOMINAL_NS, seed=405),
                name="peer",
            )
            bus.attach(bad_tx)
            bus.attach(peer)
            bad_tx.queue_frame(can_id, payload, max_attempts=1)
            bus.run_until_idle(max_time_ns=1_500_000.0)

            sig = recorder.signal(0)
            decoded = CanReceiver(self.NOMINAL_NS).decode(sig, 0.0, bus.now_ns + self.NOMINAL_NS)
            kinds = {v.kind for v in decoded.violations}
            self.assertIn(
                expected_kind,
                kinds,
                f"fault_mode={fault!r} was NOT rejected as {expected_kind!r}: {decoded.violations}",
            )
            # Peer also reports the protocol error and refuses to help (never ACKs crc/stuff/form).
            peer_kinds = {e.kind for e in peer.protocol_errors}
            self.assertIn(expected_kind, peer_kinds)
            if expected_kind in ("crc", "stuff", "form"):
                self.assertFalse(bad_tx.tx_results[0].acked)

    def test_can_retries_when_peer_absent(self):
        recorder = SessionRecorder(num_wires=1, initial_levels=(1,), source="can_no_peer")
        bus = VirtualCanBus(recorder=recorder)
        tx = CanBusNode(
            DeviceTimebase(self.NOMINAL_NS, seed=500, clock_offset_ppm=1000.0, jitter_ns=20.0),
            name="lonely_tx",
        )
        bus.attach(tx)
        tx.queue_frame(0x123, bytes([0xAB, 0xCD, 0x5A]), max_attempts=4)
        bus.run_until_idle(max_time_ns=4_000_000.0)

        self.assertEqual(len(tx.tx_results), 1)
        res = tx.tx_results[0]
        self.assertFalse(res.acked)
        self.assertEqual(res.attempts, 4)
        no_acks = [e for e in tx.protocol_errors if e.kind == "no-ack"]
        self.assertEqual(len(no_acks), 4)

        decoded = CanReceiver(self.NOMINAL_NS).decode(recorder.signal(0), 0.0, bus.now_ns + self.NOMINAL_NS)
        self.assertEqual(decoded.violations, [])
        self.assertEqual(len(decoded.frames), 4)
        self.assertTrue(all(f.ack_slot_level == 1 for f in decoded.frames))

    def test_can_retries_after_corrupted_crc_then_succeeds_on_clean_retry(self):
        recorder = SessionRecorder(num_wires=1, initial_levels=(1,), source="can_crc_retry")
        bus = VirtualCanBus(recorder=recorder)
        tx = CanBusNode(DeviceTimebase(self.NOMINAL_NS, seed=601), name="tx")
        rx = CanBusNode(DeviceTimebase(self.NOMINAL_NS, seed=602), name="rx")
        bus.attach(tx)
        bus.attach(rx)
        tx.queue_frame(0x234, bytes([0xDE, 0xAD, 0xBE]), max_attempts=4, corrupt_crc_attempts={1})
        bus.run_until_idle(max_time_ns=3_000_000.0)

        self.assertEqual(len(tx.tx_results), 1)
        self.assertTrue(tx.tx_results[0].acked)
        self.assertEqual(tx.tx_results[0].attempts, 2)
        self.assertEqual([e.kind for e in rx.protocol_errors], ["crc"])
        self.assertEqual(len(rx.received_frames), 1)
        self.assertEqual(rx.received_frames[0].data, bytes([0xDE, 0xAD, 0xBE]))

    def test_can_arbitration_loss_switches_to_receive_and_retransmits(self):
        recorder = SessionRecorder(num_wires=1, initial_levels=(1,), source="can_arb")
        bus = VirtualCanBus(recorder=recorder)
        high_id = CanBusNode(DeviceTimebase(self.NOMINAL_NS, seed=701), name="loser_0x5A5")
        low_id = CanBusNode(DeviceTimebase(self.NOMINAL_NS, seed=702), name="winner_0x5A1")
        bus.attach(high_id)
        bus.attach(low_id)
        high_id.queue_frame(0x5A5, bytes([0x11, 0x1F, 0x22]), max_attempts=3)
        low_id.queue_frame(0x5A1, bytes([0xC3]), max_attempts=3)
        bus.run_until_idle(max_time_ns=4_000_000.0)

        self.assertTrue(low_id.tx_results[0].acked)
        self.assertEqual(low_id.tx_results[0].arb_losses, 0)
        self.assertTrue(high_id.tx_results[0].acked)
        self.assertEqual(high_id.tx_results[0].arb_losses, 1)
        # Winner was received and ACKed by loser; loser's retransmission was received and ACKed by winner.
        self.assertEqual([f.can_id for f in high_id.received_frames], [0x5A1])
        self.assertEqual([f.can_id for f in low_id.received_frames], [0x5A5])


class TestUartTerminal(unittest.TestCase):
    BAUD = 1_000_000
    BIT_NS = bit_period_ns(BAUD)

    def test_reference_model_accepts_healthy_uart_terminal_frames(self):
        payload = bytes([0x5A, 0xA5, 0x00, 0xFF, 0x80, 0x01])
        recorder = SessionRecorder(num_wires=2, initial_levels=(1, 1), source="uart_healthy")
        link = VirtualUartLink(recorder=recorder)
        term_a = UartTerminal(
            DeviceTimebase(self.BIT_NS, seed=301, clock_offset_ppm=600.0, jitter_ns=2.5),
            name="term_a",
        )
        term_b = UartTerminal(
            DeviceTimebase(self.BIT_NS, seed=302, clock_offset_ppm=-600.0, jitter_ns=2.5),
            name="term_b",
            auto_reply=lambda b: bytes([b ^ 0xFF]),
        )
        link.connect(chip_side=term_b, device_side=term_a)
        term_a.queue_tx(payload, gap_bits=2.0)
        link.run_until_idle(max_time_ns=500_000.0)

        self.assertEqual([r.data for r in term_b.received_frames], list(payload))
        self.assertEqual([r.data for r in term_a.received_frames], [b ^ 0xFF for b in payload])
        self.assertEqual(term_a.protocol_errors, [])
        self.assertEqual(term_b.protocol_errors, [])

        decoder = UartDecoder(self.BAUD)
        # wire 1 = device TX -> chip RX; wire 0 = chip TX -> device RX
        for wire_idx, expected in ((1, list(payload)), (0, [b ^ 0xFF for b in payload])):
            reports = decoder.decode(recorder.signal(wire_idx))
            self.assertEqual([r.data for r in reports], expected)
            for rep in reports:
                self.assertTrue(decoder.check_frame(rep), f"wire {wire_idx} failed drift check: {rep}")

    def test_reference_model_rejects_broken_uart_variants(self):
        # 1. Missing stop bit -> UartFrameError from UartDecoder, and framing error reported by peer
        rec1 = SessionRecorder(num_wires=2, initial_levels=(1, 1), source="uart_bad_stop")
        link1 = VirtualUartLink(recorder=rec1)
        bad_stop = UartTerminal(
            DeviceTimebase(self.BIT_NS, seed=410),
            name="bad_stop",
            fault_mode="missing_stop_bit",
        )
        checker1 = UartTerminal(
            DeviceTimebase(self.BIT_NS, seed=411),
            name="checker1",
            auto_reply=lambda b: bytes([b]),
        )
        link1.connect(chip_side=bad_stop, device_side=checker1)
        bad_stop.queue_tx(bytes([0x5A]))
        link1.run_until_idle(max_time_ns=100_000.0)

        with self.assertRaises(UartFrameError):
            UartDecoder(self.BAUD).decode(rec1.signal(0))
        self.assertEqual([e.kind for e in checker1.protocol_errors], ["framing"])
        # Never helps / never auto-replies to a framing-corrupted byte.
        self.assertEqual(checker1.tx_count, 0)

        # 2. Slow bit rate (+3.5% period) -> UartDecoder.check_frame rejects row-10 drift, and peer reports timing error
        rec2 = SessionRecorder(num_wires=2, initial_levels=(1, 1), source="uart_slow")
        link2 = VirtualUartLink(recorder=rec2)
        slow_tx = UartTerminal(
            DeviceTimebase(self.BIT_NS, seed=412),
            name="slow_tx",
            fault_mode="rate_error_slow",
        )
        checker2 = UartTerminal(DeviceTimebase(self.BIT_NS, seed=413), name="checker2")
        link2.connect(chip_side=slow_tx, device_side=checker2)
        slow_tx.queue_tx(bytes([0x5A]))
        link2.run_until_idle(max_time_ns=100_000.0)

        dec = UartDecoder(self.BAUD)
        reps = dec.decode(rec2.signal(0))
        self.assertEqual(len(reps), 1)
        self.assertFalse(dec.check_frame(reps[0]))
        self.assertIn("timing", {e.kind for e in checker2.protocol_errors})


class TestRecordingAndSeedDeterminism(unittest.TestCase):
    def test_seed_determinism_and_trace_schema(self):
        def run_once(seed: int) -> RecordedTrace:
            rec = SessionRecorder(
                num_wires=1,
                initial_levels=(1,),
                trace_id=f"can-seed-{seed}",
                source="bus_devices.CanBusNode",
                time_resolution_ns=0.001,
                protocol_label="can",
                metadata={"nominal_bit_period_ns": 8000.0, "seed": seed},
            )
            bus = VirtualCanBus(recorder=rec)
            tx = CanBusNode(
                DeviceTimebase(8000.0, seed=seed, clock_offset_ppm=1500.0, jitter_ns=30.0),
                name="tx",
            )
            rx = CanBusNode(
                DeviceTimebase(8000.0, seed=seed + 10, clock_offset_ppm=-1000.0, jitter_ns=20.0),
                name="rx",
            )
            bus.attach(tx)
            bus.attach(rx)
            tx.queue_frame(0x321, bytes([0xCA, 0xFE]), max_attempts=2)
            bus.run_until_idle(max_time_ns=1_500_000.0)
            return rec.export_trace()

        t1 = run_once(9001)
        t2 = run_once(9001)
        t3 = run_once(9002)

        self.assertEqual(t1.wires[0].transitions, t2.wires[0].transitions)
        self.assertNotEqual(t1.wires[0].transitions, t3.wires[0].transitions)

        # Classifier input has logical wires only — no protocol label, bit rate, or seed leak.
        clf_in = t1.to_classifier_input()
        self.assertEqual(set(clf_in.keys()), {"wires", "time_resolution_ns", "source"})
        self.assertLessEqual(len(clf_in["wires"]), 4)
        for forbidden in ("label", "protocol", "metadata", "seed", "nominal_bit_period_ns"):
            self.assertNotIn(forbidden, clf_in)

        # Full labelled trace round-trips through JSON and decodes via CanReceiver.
        blob = t1.to_json()
        restored = RecordedTrace.from_json(blob)
        self.assertEqual(restored.protocol_label, "can")
        decoded = CanReceiver(8000.0).decode(restored.signal(0), 0.0, 1_500_000.0)
        self.assertEqual(decoded.violations, [])
        self.assertEqual(len(decoded.frames), 1)
        self.assertEqual(decoded.frames[0].can_id, 0x321)


class TestSchedulerTaskRetention(unittest.TestCase):
    """The scheduler holds only tasks with pending work (issue #1056)."""

    def test_completed_and_detached_handles_are_released(self):
        sim = DiscreteEventSim()
        bus = VirtualCanBus(sim=sim)

        async def short_job():
            return None

        refs = []
        for seed in range(3):
            refs.append(weakref.ref(sim.spawn(short_job())))
            refs.append(weakref.ref(bus.attach(CanBusNode(DeviceTimebase(8000.0, seed=seed)))))
            sim.run_until(max_time_ps=1)
            bus.detach_all()
        # A signal change purges cancelled watchers; running on drains timers.
        sim.notify_signal_change()
        sim.run_until(max_time_ps=1_000_000_000)
        gc.collect()
        self.assertEqual([ref() for ref in refs], [None] * len(refs))

    def test_live_task_without_caller_held_handle_resumes_on_signal(self):
        sim = DiscreteEventSim()
        endpoint = VirtualCanEndpoint(VirtualCanBus(sim=sim), 0)
        signal: list[bool] = []
        resumed: list[bool] = []

        async def waiter():
            resumed.append(await endpoint.wait_until(lambda: bool(signal)))

        sim.spawn(waiter())  # handle deliberately discarded
        sim.run_until(max_time_ps=10)
        gc.collect()
        self.assertEqual(resumed, [])
        signal.append(True)
        sim.notify_signal_change()
        sim.run_until(max_time_ps=10)
        self.assertEqual(resumed, [True])


class TestSwapDemoScript(unittest.TestCase):
    def test_swap_demo_programmatic_and_cli(self):
        report = run_swap_demo(seed=879)
        self.assertEqual(report.first_half.protocol, "can")
        self.assertTrue(report.first_half.passed)
        self.assertGreaterEqual(report.first_half.frames_exchanged, 2)
        self.assertEqual(report.first_half.protocol_errors, 0)

        self.assertEqual(report.second_half.protocol, "uart")
        self.assertTrue(report.second_half.passed)
        self.assertGreaterEqual(report.second_half.frames_exchanged, 2)
        self.assertEqual(report.second_half.protocol_errors, 0)
        self.assertGreater(report.swap_time_ns, 0.0)

        script = VERIFICATION_DIR / "bus_devices" / "swap_demo.py"
        proc = subprocess.run(
            [sys.executable, str(script), "--seed", "879", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        parsed = json.loads(proc.stdout)
        self.assertTrue(parsed["first_half"]["passed"])
        self.assertTrue(parsed["second_half"]["passed"])
        self.assertEqual(parsed["first_half"]["protocol"], "can")
        self.assertEqual(parsed["second_half"]["protocol"], "uart")


if __name__ == "__main__":
    unittest.main(verbosity=2)
