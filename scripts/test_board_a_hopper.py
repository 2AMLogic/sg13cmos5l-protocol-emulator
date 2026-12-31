#!/usr/bin/env python3
"""Unit and two-board async-clock simulation test suite for Issue #887:
Board A seeded random protocol hopper, zero-contention one-way FPGA lane
wrapper, switch-marker pin, and reference-model-verified truth logger.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
FPGA_DIR = REPO_ROOT / "fpga" / "icepi_zero"

sys.path.insert(0, str(FPGA_DIR))
sys.path.insert(0, str(REPO_ROOT / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "verification"))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
import board_a_hopper as hopper  # noqa: E402
import check_run_log
import export_board_a_run_log as exporter
import run_icepi_zero as runner  # noqa: E402
import run_log
from classifier import rules as rules_classifier, traces as cls_traces  # noqa: E402
from reference_models import isa  # noqa: E402
from reference_models.can_2a import CanReceiver, crc_sequence, encode_frame, frame_bits, stuff_bits
from reference_models.uart import UartDecoder, UartFrameError, encode_frame as encode_uart  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

ALLOW_NO_IVERILOG = False

# Hand-built captures with a few frames in a long window: they test how one
# exchange is graded, so the sender-continuity check is switched off for them.
sparse_sender = mock.patch.multiple(hopper, UART_SENDER_QUIET_NS=float("inf"),
                                    CAN_SENDER_QUIET_NS=float("inf"))


def _has_iverilog() -> bool:
    return bool(
        shutil.which("iverilog")
        or Path("/opt/homebrew/bin/iverilog").exists()
        or (Path.home() / "pdks" / "tools" / "oss-cad-suite" / "bin" / "iverilog").exists()
    )


def write_capture(directory: Path, cfg: hopper.HopScheduleConfig, sender: Signal, peer: Signal,
                  *, reload_mode: str = "supervisor", name: str = "capture", end_ns: int = 0) -> Path:
    """Write two directional wire signals and the scheduled marker pulses."""
    slots = hopper.generate_hop_schedule(cfg)
    origin = 1_000
    closing = origin + slots[-1].start_t_ns + slots[-1].duration_ns
    marker = Signal(0)
    for t in [origin + slot.start_t_ns for slot in slots] + [closing]:
        marker.add(t, 1)
        marker.add(t + 1280, 0)
    times = {0} | {int(t) for sig in (sender, peer, marker) for t, _ in sig.transitions}
    rows = [f"{t} {0xb | sender.value_at(t) << 2:x} {0xd | peer.value_at(t) << 1:x} "
            f"{marker.value_at(t)}" for t in sorted(times)]
    path = directory / f"{name}.txt"
    path.write_text("\n".join(rows + [f"# SUMMARY end_ns={max(end_ns, max(times))}"]) + "\n")
    schedule = directory / "hop.schedule.json"
    if not schedule.exists():
        header = hopper._truth_header(cfg, reload_mode, "fpga")
        schedule.write_text(json.dumps({**header, "control_status": "completed"}))
    return path


class BoardAHopperTests(unittest.TestCase):
    def test_export_board_a_run_log(self) -> None:
        cfg = hopper.HopScheduleConfig(seed=896, num_slots=3, protocols=("uart",),
                                      mean_interval_s=0.00015, jitter_pct=0, ensure_all_kinds=True)
        uart = next(s for s in hopper.generate_hop_schedule(cfg) if s.protocol == "uart")
        start = 1000 + uart.start_t_ns  # write_capture's first marker is at 1000 ns
        sender, peer = Signal(1), Signal(1)
        for offset in (0, 40_000, 80_000, 134_000):
            encode_uart(0x62, hopper.UART_BAUD, sender, start + offset)
        for offset, value in ((11_000, 0x38), (51_000, 0xee), (145_000, 0x38)):
            encode_uart(value, hopper.UART_BAUD, peer, start + offset)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            capture = write_capture(root, cfg, sender, peer, end_ns=start + 155_000)
            truth, output = root / "hop.truth.jsonl", root / "run.jsonl"
            for platform, source in (("fpga", "fpga_hardware"), ("fpga_rtl_sim_rehearsal", "simulation")):
                with self.subTest(platform=platform):
                    header = hopper._truth_header(cfg, "supervisor", platform)
                    header["attempt_id"] = "test-grade"
                    hopper._write_trace_truth(header, capture, truth)
                    argv = [str(truth), str(capture), "--git-commit", "abc1234", "-o", str(output)]
                    self.assertEqual(exporter.main(argv), 0)
                    records = run_log.read_run_log(output)
                    check = check_run_log.check_log(records, publish=True)
                    self.assertTrue(check.ok, check.errors)
                    self.assertEqual((records[0]["source_kind"], records[0]["git_commit"],
                                      records[0]["seed"], records[0]["date_utc"]),
                                     (source, "abc1234", cfg.seed, header["date_utc"]))
                    raw = run_log.read_run_log(truth)
                    self.assertEqual(records[0]["board_a_truth"], raw[0])
                    switches = [r for r in records if r["type"] == "protocol_switch"]
                    self.assertEqual([(r["slot"], r["slot_kind"], r["protocol"], r["t_ns"]) for r in switches],
                                     [(r["slot"], r["slot_kind"], r["protocol"], r["switch_t_ns"])
                                      for r in raw if r["type"] == "slot_switch"])
                    self.assertEqual([r["t_ns"] for r in records if r["type"] == "marker_pulse"],
                                     [r["t_ns"] for r in switches])
                    marker_starts = [r["t_ns"] for r in switches] + [1000 + 3 * 150_000]
                    self.assertEqual([(r["t_ns"], r["level"]) for r in records
                                      if r["type"] == "wire_edge" and r["lane"] == "sw_marker"],
                                     [edge for t in marker_starts for edge in ((t, 1), (t + 1280, 0))])
                    self.assertFalse(any(r["type"] in {"status_accepted", "status_rejected", "engine_load"}
                                         for r in records))
                    for lane, signal in (("a_to_b_2", sender), ("b_to_a_1", peer)):
                        self.assertEqual([(r["t_ns"], r["level"]) for r in records
                                          if r["type"] == "wire_edge" and r["lane"] == lane],
                                         signal.transitions)
                    self.assertEqual(check.windows[uart.slot].first_edge_t_ns, start)
                    self.assertEqual(check.windows[uart.slot].conversation_ns, 21_000)
                    self.assertEqual([(r["t_ns"] - start, r["verdict"], r["sent_bytes"], r["reply_bytes"])
                                      for r in records if r["type"] == "round_trip"],
                                     [(21_000, "ok", [0x62], [0x38]), (61_000, "wrong_reply", [0x62], [0xee]),
                                      (80_000, "timeout", [0x62], None)])
                    self.assertEqual([(r["t_ns"] - start, r["direction"], r["bytes"])
                                      for r in records if r["type"] == "byte_transfer"],
                                     [(0, "tx", [0x62]), (21_000, "rx", [0x38]), (40_000, "tx", [0x62]),
                                      (61_000, "rx", [0xee]), (80_000, "tx", [0x62]), (134_000, "tx", [0x62])])
                    interrupted = next(r for r in raw if r.get("verdict") == "interrupted")
                    self.assertIn(interrupted, switches[uart.slot]["unmapped_exchanges"])
                    for sw in switches:
                        if sw["slot_kind"] != "protocol":
                            self.assertEqual(sw["unmapped_exchanges"],
                                             [r for r in raw if r["type"] == "exchange" and r["slot"] == sw["slot"]])

            # A digest-bound early v1 log can recover missing reply times from its wire trace.
            del raw[0]["reply_timing"]
            for record in raw[1:]:
                record.pop("reply_start_ns", None)
                record.pop("reply_end_ns", None)
            run_log.write_run_log(truth, raw)
            recovered = list(exporter.export_run(truth, capture, git_commit="abc1234"))
            self.assertEqual(recovered[1:], records[1:])

    def test_export_board_a_run_log_rejects_mismatched_inputs(self) -> None:
        cfg = hopper.HopScheduleConfig(seed=0, num_slots=1, mean_interval_s=0.008)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            capture = write_capture(root, cfg, Signal(1), Signal(1))
            truth = root / "truth.jsonl"
            hopper._write_trace_truth(hopper._truth_header(cfg, "supervisor", "fpga"), capture, truth)
            raw = run_log.read_run_log(truth)
            for index, field, value in ((0, "schema", "board-a-truth-log/v2"), (0, "platform", "unknown"),
                                        (0, "trace_sha256", "0" * 64), (1, "switch_t_ns", 0),
                                        (2, "verdict", "ok")):
                with self.subTest(field=field):
                    edited = [dict(r) for r in raw]
                    edited[index][field] = value
                    run_log.write_run_log(truth, edited)
                    with self.assertRaisesRegex(ValueError, field):
                        list(exporter.export_run(truth, capture, git_commit="abc1234"))

            # A late failure while streaming must leave the previous export intact.
            run_log.write_run_log(truth, raw[:-1])
            output = root / "run.jsonl"
            output.write_text("previous export\n")
            with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as status:
                exporter.main([str(truth), str(capture), "-o", str(output), "--git-commit", "abc1234"])
            self.assertEqual(status.exception.code, 1)
            self.assertIn("ended before", err.getvalue())
            self.assertEqual(output.read_text(), "previous export\n")

    def test_seeded_prng_reproducibility_and_seed_divergence(self) -> None:
        cfg_a1 = hopper.HopScheduleConfig(
            seed=887001,
            num_slots=24,
            protocols=("uart", "can"),
            include_silence=True,
            include_noise=True,
            mean_interval_s=60.0,
            jitter_pct=0.25,
        )
        sched_a1 = hopper.generate_hop_schedule(cfg_a1)
        sched_a2 = hopper.generate_hop_schedule(cfg_a1)
        self.assertEqual(sched_a1, sched_a2, "same seed must yield identical schedule")

        cfg_b = hopper.HopScheduleConfig(
            seed=887002,
            num_slots=24,
            protocols=("uart", "can"),
            include_silence=True,
            include_noise=True,
            mean_interval_s=60.0,
            jitter_pct=0.25,
        )
        sched_b = hopper.generate_hop_schedule(cfg_b)
        self.assertNotEqual(
            [(s.slot_kind, s.protocol, s.duration_ns) for s in sched_a1],
            [(s.slot_kind, s.protocol, s.duration_ns) for s in sched_b],
            "distinct seeds must produce distinct schedules",
        )

        kinds = {s.slot_kind for s in sched_a1}
        protos = {s.protocol for s in sched_a1 if s.slot_kind == "protocol"}
        self.assertIn("silence", kinds)
        self.assertIn("noise", kinds)
        self.assertEqual(protos, {"uart", "can"})

    def test_switch_interval_bounds_default_1min_fast_10s_and_sim_short(self) -> None:
        # 1. Live demo default: 60 s average, 45..75 s uniform jitter
        live_cfg = hopper.HopScheduleConfig(seed=101, num_slots=200, mean_interval_s=60.0, jitter_pct=0.25)
        live_sched = hopper.generate_hop_schedule(live_cfg)
        live_durs_s = [s.duration_ns / 1e9 for s in live_sched]
        self.assertTrue(all(45.0 <= d <= 75.0 for d in live_durs_s))
        self.assertGreater(len(set(live_durs_s)), 100, "switch intervals must be randomized")
        live_mean = sum(live_durs_s) / len(live_durs_s)
        self.assertTrue(57.0 <= live_mean <= 63.0, f"expected ~60 s mean, got {live_mean:.2f} s")

        # 2. Long / video preset: ~10 s average, 7.5..12.5 s jitter
        fast_cfg = hopper.HopScheduleConfig(seed=202, num_slots=200, mean_interval_s=10.0, jitter_pct=0.25)
        fast_sched = hopper.generate_hop_schedule(fast_cfg)
        fast_durs_s = [s.duration_ns / 1e9 for s in fast_sched]
        self.assertTrue(all(7.5 <= d <= 12.5 for d in fast_durs_s))
        fast_mean = sum(fast_durs_s) / len(fast_durs_s)
        self.assertTrue(9.4 <= fast_mean <= 10.6, f"expected ~10 s mean, got {fast_mean:.2f} s")

        # 3. Simulation short intervals: 2.0 ms average (1.6..2.4 ms)
        sim_cfg = hopper.HopScheduleConfig(seed=303, num_slots=32, mean_interval_s=0.002, jitter_pct=0.20)
        sim_sched = hopper.generate_hop_schedule(sim_cfg)
        sim_durs_ms = [s.duration_ns / 1e6 for s in sim_sched]
        self.assertTrue(all(1.6 <= d <= 2.4 for d in sim_durs_ms))

    def test_helper_firmware_freshness_and_noise_rejection(self) -> None:
        fw_dir = FPGA_DIR / "firmware"
        for stem in ("board_a_director", "board_a_noise"):
            asm_path = fw_dir / f"{stem}.asm"
            hex_path = fw_dir / f"{stem}.hex"
            self.assertTrue(asm_path.exists(), f"missing {asm_path}")
            self.assertTrue(hex_path.exists(), f"missing {hex_path}")
            assembled = asm.assemble_text(asm_path.read_text(encoding="utf-8"), stem).words
            committed = runner.parse_hex_words(hex_path)
            self.assertEqual(assembled, committed, f"{hex_path} is stale relative to {asm_path}")
            self.assertLessEqual(len(committed), 256)

        # Simulate board_a_noise on the ISA reference model and verify it produces
        # active wire transitions yet is rejected by UART, CAN, and rules classifier.
        noise_words = runner.parse_hex_words(fw_dir / "board_a_noise.hex")
        machine = isa.Machine(noise_words)
        edges: list[tuple[int, int]] = []
        cur_lvl = 1
        total_cycles = 25_000
        for cyc in range(1, total_cycles + 1):
            row = machine.step()
            oe5 = (row.uio_oe >> 5) & 1
            lvl = ((row.uio_out >> 5) & 1) if oe5 else 1
            if lvl != cur_lvl:
                edges.append((cyc * 20, lvl))
                cur_lvl = lvl

        self.assertGreaterEqual(len(edges), 24, "noise program must produce active wire edges")
        packed = Signal(1)
        packed.transitions = hopper.AnalyzerTransitions()
        for t_ns, level in edges:
            packed.add(t_ns, level)
        self.assertEqual(hopper._check_noise(packed, 0, total_cycles * 20), (True, len(edges)))
        w2 = cls_traces.Wire(1, tuple(edges))
        sig = w2.signal()

        # UART decoder must reject noise (framing error or zero valid frames)
        uart_dec = UartDecoder(1_000_000)
        try:
            u_frames = uart_dec.decode(sig, 0.0)
            valid_u = [f for f in u_frames if uart_dec.check_frame(f)]
        except UartFrameError:
            valid_u = []
        self.assertEqual(valid_u, [], f"noise must not decode as valid UART: {valid_u}")

        # CAN 2.0A decoder must reject noise (zero valid CRC-ok frames)
        can_res = CanReceiver(8000.0).decode(sig, 0.0, total_cycles * 20.0)
        valid_can = [f for f in can_res.frames if f.crc_ok]
        self.assertEqual(valid_can, [], f"noise must not decode as valid CAN: {valid_can}")

        # Passive rules classifier must classify noise as unknown (Board B names nothing)
        wf = cls_traces.Waveform(
            wires=(cls_traces.Wire(1), cls_traces.Wire(1), w2, cls_traces.Wire(1)),
            duration_ns=total_cycles * 20,
        )
        cls_ans, _commit_ns = rules_classifier.classify(wf)
        self.assertEqual(cls_ans, "unknown", f"classifier named {cls_ans!r}")

    def test_lpf_pullups(self) -> None:
        lpf_text = (FPGA_DIR / "icepi_zero.lpf").read_text(encoding="utf-8")
        iobuf_re = re.compile(r'^\s*IOBUF\s+PORT\s+"([^"]+)"\s+([^;]+);', re.M)
        iobufs = dict(iobuf_re.findall(lpf_text))
        # All 4 incoming one-way lane ports (`ui_ext_in[1..4]`) must have PULLMODE=UP
        for bit in (1, 2, 3, 4):
            self.assertIn("PULLMODE=UP", iobufs[f"ui_ext_in[{bit}]"])
        # Flash pins (`uio_io[0..3]`) and bus-row pads (`uio_io[4..7]`) retain PULLMODE=UP
        for bit in range(8):
            self.assertIn("PULLMODE=UP", iobufs[f"uio_io[{bit}]"])
        # Boot straps and PROG_SER retain PULLMODE=DOWN
        for bit in (0, 5, 6, 7):
            self.assertIn("PULLMODE=DOWN", iobufs[f"ui_ext_in[{bit}]"])

    def test_twoboard_unplugged_idle_mismatched_protocols_and_marker_isolation(self) -> None:
        if not _has_iverilog() and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")

        report = hopper.run_twoboard_contention_and_idle_audit()
        self.assertTrue(report["pass"], report)
        self.assertEqual(report["unplugged_lanes_b"], "0xf")
        self.assertEqual(report["unplugged_lanes_a"], "0xf")
        self.assertEqual(report["contention_errors"], 0)
        self.assertEqual(report["marker_reach_b_errors"], 0)
        self.assertEqual(report["marker_pulses"], report["expected_marker_pulses"])
        self.assertGreaterEqual(report["marker_pulses"], 3)

    def test_twoboard_supervisor_self_reload_hopping_truth_log_and_wrong_reply(self) -> None:
        if not _has_iverilog() and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")

        with tempfile.TemporaryDirectory(prefix="board_a_hop_sim_") as tmp:
            out_dir = Path(tmp)
            res = hopper.run_twoboard_seeded_hop_simulation(
                seed=887,
                num_slots=1,
                reload_mode="supervisor",
                inject_wrong_uart_reply=True,
                out_dir=out_dir,
            )
            self.assertTrue(res["pass"], res)
            self.assertEqual(res["reload_mode"], "supervisor")
            self.assertEqual(res["contention_errors"], 0)
            self.assertEqual(res["marker_reach_b_errors"], 0)
            self.assertEqual(res["marker_pulses"], len(res["slots"]) + 1)
            for slot in res["slots"]:
                self.assertLessEqual(
                    abs(slot["observed_window_ns"] - slot["planned_duration_ns"]),
                    hopper.TRACE_TIME_TOLERANCE_NS,
                )
            uart_switch = next(s for s in res["slots"] if s["protocol"] == "uart")
            uart_replies = [e for e in res["exchanges"] if e["slot"] == uart_switch["slot"]]
            self.assertTrue(any(e["verdict"] == "ok" for e in uart_replies))
            self.assertTrue(any(
                e["verdict"] == "wrong" and e["t_ns"] > uart_switch["switch_t_ns"] + 3_000_000
                for e in uart_replies
            ))

            verdicts = [e["verdict"] for e in res["exchanges"]]
            self.assertIn("ok", verdicts)
            self.assertIn("wrong", verdicts, "injected bad reply must be logged as wrong")

            # Verify independent reference-model grade against raw LA wire trace
            truth_path = Path(res["truth_log_path"])
            la_path = Path(res["la_trace_path"])
            audit = hopper.verify_truth_log_against_la_trace(truth_path, la_path)
            self.assertTrue(audit["pass"], audit)

            # Negative control: tampering a 'wrong' verdict to 'ok' in the truth log
            # must be caught by the independent wire-trace verifier!
            records = [
                json.loads(ln)
                for ln in truth_path.read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            mutated = False
            for rec in records:
                if rec.get("type") == "exchange" and rec.get("verdict") == "wrong":
                    rec["verdict"] = "ok"
                    mutated = True
                    break
            self.assertTrue(mutated)
            tampered_path = out_dir / "tampered_truth.jsonl"
            tampered_path.write_text(
                "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8"
            )
            bad_audit = hopper.verify_truth_log_against_la_trace(tampered_path, la_path)
            self.assertFalse(bad_audit["pass"], "verifier must reject tampered wrong->ok verdict")

            for fields in (("switch_t_ns", "switch_cycle"), ("t_ns", "cycle")):
                tampered = [json.loads(line) for line in truth_path.read_text().splitlines()]
                for record in tampered:
                    for field in fields:
                        if field in record:
                            record[field] = 0
                tampered_path.write_text("\n".join(map(json.dumps, tampered)) + "\n")
                audit = hopper.verify_truth_log_against_la_trace(tampered_path, la_path)
                self.assertFalse(audit["pass"], audit)
                self.assertIn("timestamps", audit["reason"])

    @sparse_sender
    def test_can_grades_form_violation_and_duplicate_replies(self) -> None:
        for bad_form, duplicate, peer_drives, expected in (
            (False, False, True, "ok"),
            (True, False, True, "wrong"),
            (False, True, True, "wrong"),
            (False, False, False, "wrong"),
        ):
            with self.subTest(bad_form=bad_form, duplicate=duplicate, peer_drives=peer_drives):
                bus, peer = Signal(1), Signal(1)

                def frame(start: int, can_id: int, byte: int, bad_tail: bool = False) -> None:
                    body, tail = encode_frame(can_id, bytes([byte]))
                    tail[1] = 0  # ACK
                    if bad_tail:
                        tail[2] = 0  # illegal dominant ACK delimiter
                    for i, bit in enumerate(body + tail):
                        t_ns = start + i * hopper.CAN_BIT_NS
                        bus.add(t_ns, bit)
                        if peer_drives:
                            level = body[i] if can_id == hopper.CAN_REP_ID and i < len(body) else 1
                            if can_id == hopper.CAN_REQ_ID and i == len(body) + 1:
                                level = 0
                            peer.add(t_ns, level)

                frame(40_000, hopper.CAN_REQ_ID, 0x32)
                frame(540_000, hopper.CAN_REP_ID, 0x33, bad_form)
                if duplicate:
                    frame(1_040_000, hopper.CAN_REP_ID, 0x33)
                result = hopper.decode_slot_exchanges_from_signals(
                    seed=1, slot_idx=0, slot_kind="protocol", protocol="can",
                    a2b={2: bus}, b2a={1: peer}, w_start_ns=0, w_end_ns=2_000_000,
                )
                self.assertEqual(len(result), 1, result)
                self.assertEqual(result[0]["verdict"], expected, result)
                self.assertEqual(result[0]["reply_values"], ["0x33"] * (2 if duplicate else 1))
                self.assertEqual("form" in result[0]["violations"], bad_form)
                self.assertEqual("missing_peer_reply_body" in result[0]["violations"], not peer_drives)

    def test_can_intermission_requires_continuously_recessive_bus(self) -> None:
        bus, peer = Signal(1), Signal(1)
        body, tail = encode_frame(hopper.CAN_REQ_ID, b"\x32")
        tail[1] = 0  # Board B ACKs the request
        period = hopper.CAN_BIT_NS
        start = 40_000
        for i, bit in enumerate(body + tail):
            bus.add(start + i * period, bit)
            peer.add(start + i * period, int(i != len(body) + 1))
        eof = start + (len(body) + len(tail)) * period
        # A single analyzer tick in the second intermission bit never forms
        # a reply. It still invalidates this exchange.
        bus.add(eof + period, 0)
        bus.add(eof + period + 20, 1)
        exchange, = hopper.decode_slot_exchanges_from_signals(
            seed=1, slot_idx=0, slot_kind="protocol", protocol="can",
            a2b={2: bus}, b2a={1: peer}, w_start_ns=0, w_end_ns=eof + 4 * period,
        )
        self.assertEqual(exchange["violations"], ["can_intermission"])
        self.assertEqual(exchange["reply_values"], [])
        self.assertEqual(exchange["verdict"], "wrong")

    @sparse_sender
    def test_uart_start_bit_must_be_low_at_its_center(self) -> None:
        # A full START followed by idle encodes 0xff. A one-sample pulse
        # has identical DATA and STOP samples but cannot start a frame.
        for direction in ("request", "reply"):
            for width in (20, 1000):
                with self.subTest(direction=direction, width=width):
                    sender, peer = Signal(1), Signal(1)
                    if direction == "reply":
                        encode_uart(0xa5, hopper.UART_BAUD, sender, 40_000)
                        pulse, start = peer, 51_000
                    else:
                        pulse, start = sender, 40_000
                        encode_uart(0xa5, hopper.UART_BAUD, peer, 51_000)
                    pulse.add(start, 0)
                    pulse.add(start + width, 1)
                    rows = hopper.decode_slot_exchanges_from_signals(
                        seed=1, slot_idx=0, slot_kind="protocol", protocol="uart",
                        a2b={2: sender}, b2a={1: peer}, w_start_ns=0, w_end_ns=100_000,
                    )
                    if width == 1000:
                        self.assertEqual([row["verdict"] for row in rows], ["ok"])
                    else:
                        self.assertFalse(any(row["verdict"] == "ok" for row in rows))
                        violation = "sender_framing_error" if direction == "request" else "framing_error"
                        error, = [row for row in rows if violation in row["violations"]]
                        if direction == "reply":
                            self.assertEqual(error["reply_values"], [])
                            self.assertEqual(error["reply_end_ns"], [start + width])

    @sparse_sender
    def test_unsolicited_uart_before_first_request_is_recorded(self) -> None:
        a, b = Signal(1), Signal(1)
        encode_uart(0xee, hopper.UART_BAUD, b, 100_000)
        encode_uart(0x62, hopper.UART_BAUD, a, 300_000)
        encode_uart(0x38, hopper.UART_BAUD, b, 311_000)
        observations = hopper.decode_slot_exchanges_from_signals(
            seed=1, slot_idx=0, slot_kind="protocol", protocol="uart",
            a2b={2: a}, b2a={1: b}, w_start_ns=0, w_end_ns=1_000_000,
        )
        self.assertEqual([(e["verdict"], e["reply_value"]) for e in observations],
                         [("wrong", "0xee"), ("ok", "0x38")])
        self.assertEqual(observations[0]["violations"], ["unsolicited_peer_frame"])

    @sparse_sender
    def test_physical_trace_grades_late_reply_and_fails_incomplete_or_idle_capture(self) -> None:
        cfg = hopper.HopScheduleConfig(
            seed=1, num_slots=1, protocols=("uart",), include_silence=False,
            include_noise=False, mean_interval_s=0.020, jitter_pct=0.0,
        )
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            stem = directory / "hop"
            schedule = directory / "hop.schedule.json"
            header = hopper._truth_header(cfg, "host-bridge", "fpga")
            schedule.write_text(json.dumps({**header, "control_status": "completed"}))
            trace = directory / "analyzer.txt"
            events = {0: {}, 1000: {"marker": 1}, 2280: {"marker": 0},
                      20_001_000: {"marker": 1}, 20_002_280: {"marker": 0}}

            def uart(start: int, lane: str, data: int) -> None:
                bits = [0] + [(data >> bit) & 1 for bit in range(8)] + [1]
                for index, level in enumerate(bits):
                    events.setdefault(start + index * 1000, {})[lane] = level

            uart(300_000, "a", 0x62)
            uart(311_000, "b", 0x38)
            uart(10_300_000, "a", 0x63)
            uart(10_311_000, "b", 0x63)

            def export(sample_times: list[int], end_time: int) -> None:
                levels = {"a": 1, "b": 1, "marker": 0}
                rows = []
                for tick in sorted(sample_times):
                    levels.update(events[tick])
                    rows.append(f"{tick} {0xb | levels['a'] << 2:x} "
                                f"{0xd | levels['b'] << 1:x} {levels['marker']}")
                trace.write_text("\n".join(rows + [f"# SUMMARY end_ns={end_time}"]) + "\n")

            args = ["--bench", "hop", "--hop-trace", str(trace), "--evidence-out", str(stem)]
            # Publish a clean acquisition, then fail a retry at the same stem.
            export([t for t in events if t < 10_300_000 or t >= 20_001_000], 20_003_000)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(runner.main(args), 0)
            truth_path = directory / "hop.truth.jsonl"
            completed = json.loads(stem.with_suffix(".json").read_text())
            truth_header = json.loads(truth_path.read_text().splitlines()[0])
            for key in ("acquisition_id", "trace_sha256", "attempt_id"):
                self.assertEqual(completed[key], truth_header[key])

            export([t for t in events if t < 10_300_000], 500_000)
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(runner.main(args), 1)
            self.assertIn("end marker", output.getvalue())
            failed = json.loads(stem.with_suffix(".json").read_text())
            self.assertEqual(failed["status"], "failed")
            self.assertFalse(failed["pass"])
            self.assertNotEqual(failed["attempt_id"], completed["attempt_id"])
            self.assertIn("**FAIL**", stem.with_suffix(".md").read_text())
            self.assertEqual(json.loads(truth_path.read_text())["attempt_id"], failed["attempt_id"])

            export(list(events), 20_003_000)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(runner.main(args), 1)
            evidence = json.loads(stem.with_suffix(".json").read_text())
            self.assertTrue(evidence["verifier_audit"]["pass"], evidence)
            self.assertFalse(evidence["replies_correct"])
            records = [json.loads(line) for line in (directory / "hop.truth.jsonl").read_text().splitlines()]
            self.assertEqual(
                [(e["t_ns"], e["verdict"], e["reply_value"]) for e in records if e["type"] == "exchange"],
                [(300_000, "ok", "0x38"), (10_300_000, "wrong", "0x63")],
            )

            export([0, 1000, 2280, 20_001_000, 20_002_280], 20_003_000)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(runner.main(args), 1)
            evidence = json.loads(stem.with_suffix(".json").read_text())
            self.assertIn("no gradeable request", evidence["verifier_audit"]["reason"])

    def test_quiet_slots_distinguish_carryover_and_require_noise_stimulus(self) -> None:
        a2b = {k: Signal(1) for k in range(4)}
        b2a = {k: Signal(1) for k in range(4)}

        def grade(start: int = 0, kind: str = "silence", previous: str | None = None) -> dict:
            return hopper.decode_slot_exchanges_from_signals(
                seed=1, slot_idx=0, slot_kind=kind, protocol=None, a2b=a2b, b2a=b2a,
                w_start_ns=start, w_end_ns=500_000, previous_protocol=previous,
            )[0]

        encode_uart(0xee, hopper.UART_BAUD, b2a[1], 100_000)
        self.assertEqual(grade()["violations"], ["unexpected_peer_activity"])
        self.assertEqual(grade(105_000, previous="uart")["verdict"], "none_expected")
        encode_uart(0xab, hopper.UART_BAUD, b2a[1], 120_000)
        self.assertEqual(grade(105_000, previous="uart")["verdict"], "wrong")

        b2a[1] = Signal(1)
        self.assertEqual(grade(kind="noise")["violations"], ["invalid_noise_stimulus"])
        for start in (100_000, 120_000, 140_000):
            encode_uart(0x55, hopper.UART_BAUD, a2b[2], start)
        noise = grade(kind="noise")
        self.assertEqual(noise["sent_value"], "noise_edges:30")
        self.assertEqual(noise["violations"], ["invalid_noise_stimulus"])

    def test_rehearsal_rejects_absent_noise_stimulus(self) -> None:
        cfg = hopper.HopScheduleConfig(seed=0, num_slots=1, mean_interval_s=0.008, ensure_all_kinds=True)
        slot, = hopper.generate_hop_schedule(cfg)
        self.assertEqual(slot.slot_kind, "noise")
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "idle.txt"
            end = 1000 + slot.duration_ns
            trace.write_text(f"0 f f 0\n1000 f f 1\n2280 f f 0\n{end} f f 1\n"
                             f"{end + 1280} f f 0\n# SUMMARY end_ns={end + 1280}\n")
            header = hopper._truth_header(cfg, "host-bridge", "fpga_rtl_sim_rehearsal")
            header["board_b_image"] = "classify_rules"
            result = hopper._write_trace_truth(header, trace, Path(tmp) / "truth.jsonl")
            self.assertFalse(result["pass"])
            self.assertEqual(result["exchanges"][0]["violations"], ["invalid_noise_stimulus"])

    @sparse_sender
    def test_uart_reply_deadline_and_marker_crossing(self) -> None:
        cfg = hopper.HopScheduleConfig(seed=3, num_slots=2, mean_interval_s=0.002, jitter_pct=0)
        self.assertEqual([s.slot_label for s in hopper.generate_hop_schedule(cfg)], ["uart", "silence"])
        marker = 2_001_000
        sender, peer = Signal(1), Signal(1)
        for start, delay, byte, reply in (
            (40_000, 11_000, 0x5a, 0x00),
            (70_000, 29_800, 0x5a, 0x00),  # inside the last poll
            (120_000, 30_218, 0x5a, 0x00),  # before the retry but outside A's poll
            (marker - 16_000, 11_000, 0x5b, 0xee),
        ):
            encode_uart(byte, hopper.UART_BAUD, sender, start)
            encode_uart(reply, hopper.UART_BAUD, peer, start + delay)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = write_capture(root, cfg, sender, peer)
            self.assertEqual(runner.main(["--bench", "hop", "--hop-trace", str(trace),
                                          "--evidence-out", str(root / "hop")]), 1)
            rows = [json.loads(line) for line in (root / "hop.truth.jsonl").read_text().splitlines()]
            exchanges = [row for row in rows if row["type"] == "exchange"]
            self.assertEqual([(r["verdict"], r["reply_value"]) for r in exchanges],
                             [("ok", "0x00"), ("ok", "0x00"), ("wrong", "0x00"), ("wrong", "0xee"),
                              ("none_expected", None)])
            self.assertIn("late_reply", exchanges[2]["violations"])
            self.assertEqual(exchanges[3]["reply_start_ns"], [marker - 5000])
            audit_path = root / "audit.jsonl"
            exchanges[3]["reply_end_ns"][0] += 1000
            audit_path.write_text("\n".join(map(json.dumps, rows)) + "\n")
            audit = hopper.verify_truth_log_against_la_trace(audit_path, trace)
            self.assertFalse(audit["pass"])
            self.assertIn("reply timestamps", audit["reason"])

            # v1 logs without wire timestamps can still be audited. Their
            # saved verdicts must meet the same sender deadlines.
            rows[0].pop("reply_timing")
            for ex in exchanges:
                ex.pop("reply_start_ns", None)
                ex.pop("reply_end_ns", None)
            audit_path.write_text("\n".join(map(json.dumps, rows)) + "\n")
            self.assertTrue(hopper.verify_truth_log_against_la_trace(audit_path, trace)["pass"])

    @sparse_sender
    def test_can_reply_deadline_shape_and_marker_crossing(self) -> None:
        # Build DLC 9 on the wire. The conforming transmitter encoder refuses it.
        bad_header = frame_bits(hopper.CAN_REP_ID, b"")[:15] + [1, 0, 0, 1]
        data = bytes([0x33] * 9)
        bits = bad_header + [(b >> k) & 1 for b in data for k in reversed(range(8))]
        malformed = stuff_bits(bits + crc_sequence(bits))
        request, tail = encode_frame(hopper.CAN_REQ_ID, b"\x32")
        reply, _ = encode_frame(hopper.CAN_REP_ID, b"\x33")
        period = int(hopper.CAN_BIT_NS)
        req_start = 40_000
        eof = req_start + (len(request) + len(tail)) * period
        for body, offset, crosses, violation in (
            (reply, 0, False, "can_intermission"),
            (reply, period, False, "can_intermission"),
            (reply, 3 * period - 20, False, "can_intermission"),
            (reply, 3 * period, False, None),
            (reply, 115_800, False, None),  # last CAN poll is EOF + 115.86 us
            (reply, 115_920, False, "late_reply"),
            (reply, 1_000_000, False, "late_reply"),
            (malformed, 3 * period, False, "invalid_can_dlc_9"),
            (malformed, 3 * period, True, "invalid_can_dlc_9"),
        ):
            with self.subTest(violation=violation, offset=offset, crosses=crosses), tempfile.TemporaryDirectory() as tmp:
                sender, peer = Signal(1), Signal(1)
                reply_start = eof + offset
                closing = reply_start + (20 if crosses else len(body) + 20) * period
                for start, wire, from_b in ((req_start, request, False), (reply_start, body, True)):
                    for i, bit in enumerate(wire + [1, 0, 1] + [1] * 7):
                        t = start + i * period
                        sender.add(t, bit if t < closing else 1)  # A mutes at closing
                        peer.add(t, bit if from_b and i < len(wire) else int(from_b or i != len(wire) + 1))
                cfg = hopper.HopScheduleConfig(
                    seed=1, num_slots=1, protocols=("can",), include_silence=False,
                    include_noise=False, mean_interval_s=(closing - 1000) / 1e9, jitter_pct=0,
                )
                root = Path(tmp)
                trace = write_capture(root, cfg, sender, peer, end_ns=reply_start + (len(body) + 10) * period)
                rc = runner.main(["--bench", "hop", "--hop-trace", str(trace),
                                  "--evidence-out", str(root / "hop")])
                self.assertEqual(rc, int(violation is not None))
                ev = json.loads((root / "hop.json").read_text())
                self.assertEqual(ev["status"], "completed")
                records = [json.loads(line) for line in (root / "hop.truth.jsonl").read_text().splitlines()]
                ex, = [r for r in records if r["type"] == "exchange"]
                self.assertEqual(ex["reply_start_ns"], [reply_start])
                if body is reply:
                    self.assertEqual(ex["reply_values"], ["0x33"])
                if violation:
                    self.assertIn(violation, ev["failure_reason"])
                    self.assertIn(violation, ex["violations"])
                    self.assertEqual(ex["verdict"], "wrong")
                if body is malformed:
                    self.assertEqual(ex["reply_values"], ["0x" + data.hex()])

    def test_sender_that_stops_mid_slot_is_incomplete_observation(self) -> None:
        cfg = hopper.HopScheduleConfig(
            seed=1, num_slots=1, protocols=("uart",), include_silence=False,
            include_noise=False, mean_interval_s=0.002, jitter_pct=0,
        )
        for stop_ns, resume_ns, expected_rc in (
            (2_001_000, 2_001_000, 0),  # sender alive to the closing marker
            (200_000, 2_001_000, 1),    # request lane lost for the rest of the slot
            (200_000, 1_500_000, 1),    # lost, then reconnected
        ):
            with self.subTest(stop=stop_ns, resume=resume_ns), tempfile.TemporaryDirectory() as tmp:
                sender, peer = Signal(1), Signal(1)
                for start in range(40_000, 1_980_000, 31_000):
                    if start < stop_ns or start >= resume_ns:
                        encode_uart(0x32, hopper.UART_BAUD, sender, start)
                        encode_uart(0x32 ^ hopper.UART_XOR_MASK, hopper.UART_BAUD, peer, start + 11_000)
                root = Path(tmp)
                trace = write_capture(root, cfg, sender, peer)
                with redirect_stdout(io.StringIO()):
                    rc = runner.main(["--bench", "hop", "--hop-trace", str(trace),
                                      "--evidence-out", str(root / "hop")])
                self.assertEqual(rc, expected_rc)
                ev = json.loads((root / "hop.json").read_text())
                self.assertEqual(ev["replies_correct"], not expected_rc)
                rows = [json.loads(line) for line in (root / "hop.truth.jsonl").read_text().splitlines()]
                gaps = [r for r in rows if r.get("verdict") == "incomplete_observation"]
                self.assertEqual(len(gaps), expected_rc)
                if gaps:
                    self.assertIn("sender_gap", gaps[0]["violations"])

    @sparse_sender
    def test_can_ack_is_observable_only_at_the_receiver_sample_point(self) -> None:
        period = int(hopper.CAN_BIT_NS)
        request, tail = encode_frame(hopper.CAN_REQ_ID, b"\x32")
        reply, _ = encode_frame(hopper.CAN_REP_ID, b"\x33")
        req_start = 40_000
        reply_start = req_start + (len(request) + len(tail) + 3) * period
        # The marker falls after the ACK midpoint and before the 75% sample.
        closing = reply_start + (len(reply) + 1) * period + int(0.6 * period)
        sender, peer = Signal(1), Signal(1)
        for start, wire, from_b in ((req_start, request, False), (reply_start, reply, True)):
            for i, bit in enumerate(wire + [1, 0, 1] + [1] * 7):
                t = start + i * period
                sender.add(t, bit if t < closing else 1)
                if t < closing < t + period:
                    sender.add(closing, 1)  # A mutes part way through ACK
                peer.add(t, bit if from_b and i < len(wire) else int(from_b or i != len(wire) + 1))
        cfg = hopper.HopScheduleConfig(
            seed=1, num_slots=1, protocols=("can",), include_silence=False,
            include_noise=False, mean_interval_s=(closing - 1000) / 1e9, jitter_pct=0,
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = write_capture(root, cfg, sender, peer, end_ns=reply_start + (len(reply) + 20) * period)
            with redirect_stdout(io.StringIO()):
                runner.main(["--bench", "hop", "--hop-trace", str(trace), "--evidence-out", str(root / "hop")])
            rows = [json.loads(line) for line in (root / "hop.truth.jsonl").read_text().splitlines()]
            ex, = [r for r in rows if r.get("sent_value") is not None]
            self.assertEqual((ex["verdict"], ex["reply_values"]), ("interrupted", ["0x33"]), ex)

    @sparse_sender
    def test_physical_capture_requires_tail_of_started_reply(self) -> None:
        closing = 5_001_000
        for protocol, propagation_ns in (("uart", 0), ("can", 0), ("can", 40)):
            for bad_reply in (False, True):
                with (
                    self.subTest(protocol=protocol, bad_reply=bad_reply, propagation_ns=propagation_ns),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    root = Path(tmp)
                    cfg = hopper.HopScheduleConfig(
                        seed=1, num_slots=1, protocols=(protocol,), include_silence=False,
                        include_noise=False, mean_interval_s=0.005, jitter_pct=0,
                    )
                    sender, peer = Signal(1), Signal(1)
                    if protocol == "uart":
                        expected = 0x32 ^ hopper.UART_XOR_MASK
                        reply_start = closing - 3_000
                        for start, value in ((51_000, expected),
                                             (reply_start, 0xee if bad_reply else expected)):
                            encode_uart(0x32, hopper.UART_BAUD, sender, start - 11_000)
                            reply_end = encode_uart(value, hopper.UART_BAUD, peer, start)
                    else:
                        expected = 0x33
                        period = int(hopper.CAN_BIT_NS)
                        reply_start = closing - (20 if propagation_ns else period)
                        request_body, tail = encode_frame(hopper.CAN_REQ_ID, b"\x32")
                        request_length = (len(request_body) + len(tail)) * period
                        for start, value in ((600_000, expected),
                                             (reply_start, 0xee if bad_reply else expected)):
                            request_start = start - 3 * period - request_length
                            reply_body, _ = encode_frame(hopper.CAN_REP_ID, bytes([value]))
                            for t0, body, from_b in (
                                (request_start, request_body, False), (start, reply_body, True),
                            ):
                                for i, bit in enumerate(body + [1, 0, 1] + [1] * 7):
                                    t = t0 + i * period
                                    bus_time = t + (propagation_ns if from_b else 0)
                                    sender.add(bus_time, bit if bus_time < closing else 1)
                                    peer.add(t, bit if from_b and i < len(body)
                                             else int(from_b or i != len(body) + 1))
                            reply_end = start + (len(reply_body) + 10) * period
                    trace = write_capture(root, cfg, sender, peer, end_ns=int(reply_end))
                    complete = trace.read_text().splitlines()
                    args = ["--bench", "hop", "--hop-trace", str(trace),
                            "--evidence-out", str(root / "hop")]

                    def grade(expected_rc: int) -> list[dict]:
                        with redirect_stdout(io.StringIO()):
                            rc = runner.main(args)
                        rows = [json.loads(line) for line in (root / "hop.truth.jsonl").read_text().splitlines()]
                        exchanges = [row for row in rows if row["type"] == "exchange"]
                        self.assertEqual(rc, expected_rc, exchanges)
                        self.assertEqual(len(exchanges), 2, exchanges)
                        self.assertEqual(exchanges[0]["verdict"], "ok", exchanges)
                        return exchanges

                    complete_exchange = grade(int(bad_reply))[1]
                    self.assertEqual(complete_exchange["verdict"], "wrong" if bad_reply else "interrupted")
                    self.assertEqual(complete_exchange["reply_start_ns"], [reply_start])
                    self.assertEqual(complete_exchange["reply_values"], [f"0x{0xee if bad_reply else expected:02x}"])
                    self.assertEqual(complete_exchange["reply_end_ns"], [reply_end])

                    # First stop at the closing marker's falling edge. Then
                    # stop one bit before the nominal end, with the data
                    # visible but the complete frame unavailable.
                    bit_ns = hopper.UART_BIT_NS if protocol == "uart" else hopper.CAN_BIT_NS
                    for end in (closing + 1280, int(reply_end - bit_ns)):
                        trace.write_text("\n".join([row for row in complete
                                                   if not row.startswith("#") and int(row.split()[0]) <= end]
                                                   + [f"# SUMMARY end_ns={end}"]) + "\n")
                        partial = grade(1)[1]
                        self.assertEqual(partial["verdict"], "wrong")
                        self.assertIn("incomplete_reply", partial["violations"])
                        self.assertEqual(partial["reply_start_ns"], [reply_start])
                        self.assertEqual(partial["reply_end_ns"], [])
                        self.assertEqual(partial["reply_values"], [])

    def test_noise_handoff_excludes_only_the_marker_release(self) -> None:
        marker = 1_000
        end = 1_000_000
        for release, onset, spacing_error, early_stop, expected in (
            (marker, marker + 139_680, 0, 0, True),
            (marker + 20, marker + 139_680, 0, 0, False),
            (marker, marker + 151_000, 0, 0, False),
            (marker, marker + 139_680, 100, 0, False),
            (marker, marker + 139_680, 0, 10_000, False),
        ):
            with self.subTest(release=release, onset=onset, spacing_error=spacing_error, early_stop=early_stop):
                noise = Signal(0)
                noise.add(release, 1)
                noise.add(onset, 0)
                t, index = onset, 0
                while t < end - early_stop:
                    t += hopper.NOISE_EDGE_CYCLES[index % len(hopper.NOISE_EDGE_CYCLES)] * 20
                    if index == 0:
                        t += spacing_error
                    if t < end - early_stop:
                        noise.add(t, 1 - noise.current())
                    index += 1
                accepted, count = hopper._check_noise(noise, marker, end, hopper.HOST_NOISE_ONSET_NS)
                self.assertEqual(accepted, expected)
                self.assertEqual(count, len(noise.transitions) - int(release == marker))

    def test_can_partial_peer_sof_on_directional_lane(self) -> None:
        # B can start just before the switch, before A's synchronizer and
        # outgoing mux have had time to reflect its SOF on the combined bus.
        bus, peer = Signal(1), Signal(1)
        body, tail = encode_frame(hopper.CAN_REQ_ID, b"\x32")
        period = hopper.CAN_BIT_NS
        start = 40_000
        tail[1] = 0
        for i, bit in enumerate(body + tail):
            bus.add(start + i * period, bit)
            peer.add(start + i * period, int(i != len(body) + 1))
        reply_start = start + (len(body) + len(tail) + 3) * period
        peer.add(reply_start, 0)
        for lead_ns in (20, 40, 60):
            with self.subTest(lead_ns=lead_ns):
                marker = reply_start + lead_ns
                exchanges = hopper.decode_slot_exchanges_from_signals(
                    seed=1, slot_idx=0, slot_kind="protocol", protocol="can",
                    a2b={2: bus}, b2a={1: peer}, w_start_ns=0, w_end_ns=marker,
                    capture_end_ns=marker + 1280,
                )
                failure, = [e for e in exchanges if e["verdict"] == "wrong"]
                self.assertIn("incomplete_reply", failure["violations"])
                self.assertEqual(failure["reply_start_ns"], [reply_start])
                self.assertEqual(failure["reply_end_ns"], [])
                self.assertEqual("peer_frame_missing_from_bus" in failure["violations"], lead_ns > 40)
                self.assertEqual(failure["sent_value"], None if lead_ns > 40 else "0x32")

    def test_noise_burst_only_at_end_of_long_slot_fails(self) -> None:
        cfg = hopper.HopScheduleConfig(seed=0, num_slots=1)
        slot, = hopper.generate_hop_schedule(cfg)
        self.assertEqual(slot.slot_label, "noise")
        edges = tuple(hopper.NOISE_EDGE_CYCLES) * 2
        end = 1000 + slot.duration_ns
        start = end - (sum(edges) + 5) * 20
        noise = Signal(1)
        noise.add(start, 0)
        for cycles in edges:
            start += cycles * 20
            noise.add(start, 1 - noise.current())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for mode in ("supervisor", "host-bridge"):
                with self.subTest(mode=mode):
                    schedule = root / "hop.schedule.json"
                    schedule.unlink(missing_ok=True)
                    trace = write_capture(root, cfg, noise, Signal(1), reload_mode=mode)
                    result = hopper.decode_hardware_hop_capture(schedule, trace, root / "truth.jsonl")
                    self.assertFalse(result["pass"])
                    self.assertEqual(result["slots"][0]["verdicts"], {"wrong": 1})

    def test_host_noise_onset_uses_recorded_reload_latency(self) -> None:
        cfg = hopper.HopScheduleConfig(seed=0, num_slots=1, mean_interval_s=0.010, jitter_pct=0)
        onset = 6_001_000
        end = 10_001_000
        noise = Signal(1)
        noise.add(onset, 0)
        t, index = onset, 0
        while t < end:
            t += hopper.NOISE_EDGE_CYCLES[index % len(hopper.NOISE_EDGE_CYCLES)] * 20
            if t < end:
                noise.add(t, 1 - noise.current())
            index += 1
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = write_capture(root, cfg, noise, Signal(1), reload_mode="host-bridge")
            schedule = root / "hop.schedule.json"
            header = json.loads(schedule.read_text())
            for elapsed_ns, expected in [(6_050_000, True), (2_000_000, False)]:
                header["host_reload_elapsed_ns"] = {"0": elapsed_ns}
                schedule.write_text(json.dumps(header))
                result = hopper.decode_hardware_hop_capture(schedule, trace, root / "truth.jsonl")
                self.assertEqual(result["pass"], expected)

    @sparse_sender
    def test_concurrent_grades_publish_one_attempt_at_a_time(self) -> None:
        cfg = hopper.HopScheduleConfig(
            seed=1, num_slots=1, protocols=("uart",), include_noise=False,
            include_silence=False, mean_interval_s=0.002, jitter_pct=0,
        )
        sender = Signal(1)
        encode_uart(0x5a, hopper.UART_BAUD, sender, 50_000)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            captures = []
            for byte in (0x00, 0xee):
                peer = Signal(1)
                encode_uart(byte, hopper.UART_BAUD, peer, 61_000)
                captures.append(write_capture(root, cfg, sender, peer, name=f"reply-{byte}"))

            paused, resume, second_started = threading.Event(), threading.Event(), threading.Event()
            original = runner._write_bench_evidence

            def publish(bench, evidence, path):
                if evidence.get("pass") is True:
                    paused.set()
                    if not resume.wait(10):
                        raise RuntimeError("first grade timed out")
                return original(bench, evidence, path)

            def grade(index):
                if index:
                    second_started.set()
                return runner.main(["--bench", "hop", "--hop-trace", str(captures[index]),
                                    "--evidence-out", str(root / "hop")])

            with mock.patch.object(runner, "_write_bench_evidence", side_effect=publish), ThreadPoolExecutor(2) as pool:
                first = pool.submit(grade, 0)
                self.assertTrue(paused.wait(10))
                second = pool.submit(grade, 1)
                try:
                    self.assertTrue(second_started.wait(10))
                    with self.assertRaises(TimeoutError):
                        second.result(timeout=0.25)
                finally:
                    resume.set()
                self.assertEqual((first.result(timeout=10), second.result(timeout=10)), (0, 1))
            ev = json.loads((root / "hop.json").read_text())
            rows = [json.loads(line) for line in (root / "hop.truth.jsonl").read_text().splitlines()]
            self.assertFalse(ev["pass"])
            self.assertEqual(ev["attempt_id"], rows[0]["attempt_id"])
            self.assertIn(ev["attempt_id"], (root / "hop.md").read_text())
            self.assertEqual(rows[-1]["reply_value"], "0xee")

    def test_standard_spi_capture_after_hop_on_same_bridge(self) -> None:
        if not _has_iverilog() and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")

        image = REPO_ROOT / "firmware" / "build" / "spi_mode0.hex"
        words = runner.parse_hex_words(image)
        crc = runner.compute_pm_crc(words)
        codec = runner.HostBridgeCodec
        # Record the ordinary serial runner's packets, then replay them
        # against Board A's real UART bridge after a hopper closing marker.
        reply = io.BytesIO(
            b"\x5a\x81ICP2\x03\x20\x5a\x82\x00\x00\xff\x5a\x83\x00"
            + bytes([0x5a, 0x91, 0x00, 0x00, len(words), crc >> 8, crc & 0xff])
            + bytes([0x5a, 0xa0, 0x03, crc >> 8, crc & 0xff, 0x00, 41])
            # As many records as EXEC announced; the runner rejects a short trace.
            + b"\x5a\xb0\x00\x29" + bytes(5 * 41) + b"\x29"
        )
        serial = mock.MagicMock()
        serial.__enter__.return_value = serial
        # Key replies by command so missing SET_BENCH still reaches the RTL replay.
        rsp_len = {runner.CMD_PING: 8, runner.CMD_SET_CFG: 5, runner.CMD_SET_BENCH: 3,
                   runner.CMD_STAGE_BANK: 7, runner.CMD_EXEC: 7}
        responses = {cmd: reply.read(n) for cmd, n in rsp_len.items()}
        responses[runner.CMD_READ_TRACE] = reply.read()
        pending = io.BytesIO()

        def write(packet: bytes) -> None:
            nonlocal pending
            pending = io.BytesIO(responses[packet[1]])

        serial.write.side_effect = write
        serial.read.side_effect = lambda size: pending.read(size)
        with mock.patch.object(runner, "open_serial_port", return_value=serial):
            runner.run_on_serial_hardware("sim", 1_000_000, {0: image}, runner.DEFAULT_CAPTURE_CYCLES["spi_mode0"])
        packets = [call.args[0] for call in serial.write.call_args_list]

        # Original v2: same capture, and never the unknown SET_BENCH command.
        responses[runner.CMD_PING] = b"\x5a\x81ICP2\x02\x00"
        del responses[runner.CMD_SET_BENCH]
        serial.write.reset_mock()
        with mock.patch.object(runner, "open_serial_port", return_value=serial):
            runner.run_on_serial_hardware("sim", 1_000_000, {0: image}, runner.DEFAULT_CAPTURE_CYCLES["spi_mode0"])
        self.assertEqual([call.args[0] for call in serial.write.call_args_list],
                         [p for p in packets if p[1] != runner.CMD_SET_BENCH])

        flags = hopper.BENCH_ONEWAY_LANES | hopper.BENCH_LANE_MUX_MUTE | hopper.MARKER_HOLD_RESET
        lines = [f"M {flags:02x} 0", "a 4"]
        for packet in packets:
            lines.extend(f"A {byte:02x}" for byte in packet)
            lines.append("X" if packet[1] == runner.CMD_READ_TRACE else f"a {rsp_len[packet[1]]}")
        # Return Pin 23 to marker mode so the analyzer ends low even if
        # the standard image uses that pin for ordinary DUT status.
        lines.extend(f"A {byte:02x}" for byte in codec.encode_set_bench(hopper.BENCH_ONEWAY_LANES))
        lines.extend(["a 3", "D 200"])
        cur, _, _, _ = hopper._run_twoboard_sim_with_la(lines)
        self.assertEqual(hopper.decode_pulse_marker(cur.take(4)), (flags, 1))
        for packet in packets[:-2]:
            cur.take(rsp_len[packet[1]])
        status, hw_crc, count = codec.decode_exec(cur.take(7))
        records = codec.decode_read_trace(cur.take(5 + 5 * count))
        codec.decode_set_bench(cur.take(3))
        cur.assert_done()
        capture = runner.ExecResult(image.name, len(words), crc, crc, hw_crc, status, records)
        self.assertTrue(runner.grade_trace("spi_mode0", capture)["pass"])

    def test_turnkey_cli_bench_hop_rehearsal(self) -> None:
        if not _has_iverilog() and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")

        with tempfile.TemporaryDirectory(prefix="icepi_bench_hop_") as tmp:
            ev_stem = Path(tmp) / "hop_rehearsal"
            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                mock.patch.object(hopper, "parse_la_trace", wraps=hopper.parse_la_trace) as parse,
            ):
                rc = runner.main([
                    "--bench",
                    "hop",
                    "--sim-loopback",
                    "--seed",
                    "29",
                    "--slots",
                    "4",
                    "--reload-mode",
                    "supervisor",
                    "--evidence-out",
                    str(ev_stem),
                ])
            out_text = buf.getvalue()
            self.assertEqual(rc, 0, f"--bench hop failed:\n{out_text}")
            self.assertEqual(parse.call_count, 2)
            self.assertIn("PASS [hop]", out_text)
            ev_json = Path(f"{ev_stem}.json")
            ev_md = Path(f"{ev_stem}.md")
            truth_jsonl = Path(f"{ev_stem}.truth.jsonl")
            self.assertTrue(ev_json.exists())
            self.assertTrue(ev_md.exists())
            self.assertTrue(truth_jsonl.exists())
            payload = json.loads(ev_json.read_text(encoding="utf-8"))
            self.assertTrue(payload["pass"])
            self.assertFalse(payload["is_silicon"])
            self.assertEqual(payload["seed"], 29)
            self.assertEqual(payload["prng"], "splitmix64-v1")
            self.assertEqual(payload["board_b_image"], "classify_rules")
            self.assertFalse(payload["replies_correct"])  # the classifier is passive
            self.assertEqual(payload["verifier_audit"]["marker_pulses"], 5)
            self.assertTrue(Path(f"{ev_stem}.la.txt").exists())
            switches = [json.loads(line) for line in truth_jsonl.read_text().splitlines()]
            uart = next(row for row in switches if row.get("protocol") == "uart")
            first_request = next(row for row in switches if row.get("type") == "exchange"
                                 and row.get("slot") == uart["slot"])
            self.assertEqual(first_request["sent_value"], "0x5a")
            self.assertGreater(first_request["t_ns"] - uart["switch_t_ns"], 900_000)
            live = hopper.generate_hop_schedule(hopper.HopScheduleConfig(seed=29, num_slots=4))
            self.assertEqual([s["slot_label"] for s in payload["slots"]], [s.slot_label for s in live])
            self.assertEqual([s.slot_label for s in live], ["silence", "can", "noise", "uart"])
            for slot in payload["slots"]:
                self.assertEqual(slot["observed_window_ns"], slot["planned_duration_ns"])

    def test_live_hop_checks_both_lane_capabilities_before_setup(self) -> None:
        codec = runner.HostBridgeCodec
        for legacy in ("A", "B"):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as tmp:
                ports = {board: mock.MagicMock() for board in ("A", "B")}
                for board, ser in ports.items():
                    ser.__enter__.return_value = ser
                    # Both identify as ICP2 v3. The old wrapper's five
                    # runtime status bits can all be set independently.
                    ser.read.return_value = b"\x5a\x81ICP2\x03" + bytes([0x1f if board == legacy else 0x20])
                schedule = Path(tmp) / "hop.schedule.json"
                with mock.patch.object(runner, "open_serial_port", side_effect=lambda port, **kw: ports[port]):
                    with self.assertRaisesRegex(RuntimeError, f"Board {legacy}.*one-way"):
                        hopper.run_hardware_board_a_hopper(
                            port_a="A", port_b="B", baud=1_000_000, seed=3, num_slots=1,
                            mean_interval_s=0.005, jitter_pct=0, reload_mode="host-bridge", schedule_path=schedule,
                        )
                for ser in ports.values():
                    self.assertTrue(all(call.args == (codec.encode_ping(),) for call in ser.write.call_args_list))
                self.assertEqual(json.loads(schedule.read_text())["control_status"], "pending")

    def test_live_deadline_stops_and_mutes_before_disconnect(self) -> None:
        if not _has_iverilog() and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")

        codec = runner.HostBridgeCodec
        words = runner.parse_hex_words(REPO_ROOT / "firmware/build/uart_sender.hex")
        crc = runner.compute_pm_crc(words)
        start = hopper.BENCH_ONEWAY_LANES | hopper.BENCH_LANE_MUX_UART_CROSS | hopper.MARKER_HOLD_RESET
        stop = hopper.BENCH_ONEWAY_LANES | hopper.BENCH_LANE_MUX_MUTE | hopper.MARKER_HOLD_RESET
        packets = {
            "B": [(codec.encode_ping(), 8), (codec.encode_set_bench(hopper.BOARD_B_FIXED_BENCH_CFG), 3)],
            "A": [(codec.encode_ping(), 8), (codec.encode_stage_prog(words), 6),
                  (hopper.encode_pulse_marker(start), 4), (codec.encode_exec(crc, 64), 7),
                  (hopper.encode_pulse_marker(stop), 4)],
        }
        # Run the wire commands through the real bridges. Leave time to see
        # UART traffic before the abort, and to observe the idle lanes after.
        script = ["W 3c"]
        for board, commands in packets.items():
            for command, count in commands:
                script.extend(f"{board} {byte:02x}" for byte in command)
                script.append(f"{board.lower()} {count}")
                if command[1] == runner.CMD_EXEC:
                    script.append("D 10000")
        script.extend(["D 10000", "A a5", "A 04", "a 8"])
        cur_a, cur_b, la, _ = hopper._run_twoboard_sim_with_la(script)
        assert la is not None
        started, stopped = la.marker_rising_ns
        self.assertGreater(len(hopper._slice_signal(la.a2b[2], started, stopped).transitions), 10)
        for lane in la.a2b.values():
            self.assertEqual(hopper._wire_activity(lane, stopped, la.end_ns), (True, 0))
        replies = {b: [cur.take(count) for _, count in packets[b]] for b, cur in (("A", cur_a), ("B", cur_b))}
        pins = codec.decode_read_pins(cur_a.take(8))
        self.assertEqual(pins["bench_flags"], stop & 0x3f)
        self.assertEqual(pins["uio_oe"] & 0xf0, 0)
        cur_a.assert_done()
        cur_b.assert_done()

        for lose_stop_ack in (False, True):
            with self.subTest(lose_stop_ack=lose_stop_ack), tempfile.TemporaryDirectory() as tmp:
                schedule = Path(tmp) / "hop.schedule.json"
                ports = {b: mock.MagicMock() for b in packets}
                for b, ser in ports.items():
                    ser.__enter__.return_value = ser
                    ser.read.side_effect = list(replies[b])
                if lose_stop_ack:
                    ports["A"].read.side_effect = [*replies["A"][:-1], OSError("USB disconnected")]
                with (mock.patch.object(runner, "open_serial_port", side_effect=lambda port, **kw: ports[port]),
                      mock.patch.object(hopper.time, "monotonic_ns", side_effect=[0, 1000, 1000, 1000, 11_001_000]),
                      mock.patch.object(hopper.time, "sleep")):
                    with self.assertRaisesRegex(RuntimeError, "missed the scheduled marker deadline"):
                        hopper.run_hardware_board_a_hopper(
                            port_a="A", port_b="B", baud=1_000_000, seed=3, num_slots=1,
                            mean_interval_s=0.005, jitter_pct=0, reload_mode="host-bridge", schedule_path=schedule,
                        )
                for board, commands in packets.items():
                    self.assertEqual(ports[board].write.call_args_list, [mock.call(cmd) for cmd, _ in commands])
                with self.assertRaisesRegex(ValueError, "completed physical hop"):
                    hopper.decode_hardware_hop_capture(schedule, Path(tmp) / "trace", Path(tmp) / "truth")

    def test_hopper_checks_each_program_start_acknowledgement(self) -> None:
        codec = runner.HostBridgeCodec
        words = [0x1234]
        crc = runner.compute_pm_crc(words)
        for count, readback in ((0, crc), (len(words), crc ^ 1)):
            response = b"\x5a\x90" + count.to_bytes(2, "big") + readback.to_bytes(2, "big")
            with self.subTest(count=count, crc=readback), self.assertRaisesRegex(RuntimeError, "Board A STAGE_PROG"):
                codec.check_stage_prog(response, board="A", words=words)
        for status, readback, expected in (
            (0x02, crc, crc),      # RUN without CRC match
            (0x03, crc ^ 1, crc),  # hardware readback disagrees with the staged image
            (0x00, 0, None),       # supervisor boot never entered RUN
        ):
            response = bytes([0x5a, 0xa0, status]) + readback.to_bytes(2, "big") + b"\x00\x01"
            with self.subTest(status=status), self.assertRaisesRegex(RuntimeError, "Board A EXEC"):
                codec.check_exec_started(response, board="A", expected_crc=expected)

    def test_cli_rejects_unsupported_hop_endpoints(self) -> None:
        cases = (
            (["--bench", "hop", "--pair", "a,b", "--sim-loopback"], "--pair does not support --bench hop"),
            (["--bench", "hop", "--port", "a"], "requires --port <boardA> and --port-b <boardB>"),
        )
        for argv, message in cases:
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()) as err:
                with self.assertRaises(SystemExit):
                    runner.main(argv)
                self.assertIn(message, err.getvalue())

    def test_can_reply_ack_driven_by_peer_at_receiver_sample_fails(self) -> None:
        period = int(hopper.CAN_BIT_NS)
        request, tail = encode_frame(hopper.CAN_REQ_ID, b"\x32")
        reply, _ = encode_frame(hopper.CAN_REP_ID, b"\x33")
        req_start = 40_000
        reply_start = req_start + (len(request) + len(tail) + 3) * period
        closing = reply_start + (len(reply) + 20) * period
        sender, peer = Signal(1), Signal(1)
        for start, wire, from_b in ((req_start, request, False), (reply_start, reply, True)):
            for i, bit in enumerate(wire + [1, 0, 1] + [1] * 7):
                t = start + i * period
                sender.add(t, bit)  # the combined ACK stays dominant throughout
                peer.add(t, bit if from_b and i < len(wire) else int(from_b or i != len(wire) + 1))
        # B stays recessive at the reply ACK midpoint, then drives across the 75% sample.
        ack = reply_start + (len(reply) + 1) * period
        peer.add(ack + 5000, 0)
        peer.add(ack + 7000, 1)
        peer.transitions = sorted(peer.transitions)
        cfg = hopper.HopScheduleConfig(
            seed=1, num_slots=1, protocols=("can",), include_silence=False,
            include_noise=False, mean_interval_s=(closing - 1000) / 1e9, jitter_pct=0,
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = write_capture(root, cfg, sender, peer, end_ns=closing + 10 * period)
            with redirect_stdout(io.StringIO()):
                rc = runner.main(["--bench", "hop", "--hop-trace", str(trace),
                                  "--evidence-out", str(root / "hop")])
            self.assertEqual(rc, 1)
            rows = [json.loads(line) for line in (root / "hop.truth.jsonl").read_text().splitlines()]
            ex, = [r for r in rows if r.get("sent_value") is not None]
            self.assertEqual(ex["verdict"], "wrong", ex)
            self.assertIn("peer_drove_reply_ack", ex["violations"])

    def _grade_one_can_exchange(self, peer_edits=(), stuck_from=None) -> tuple:
        """Grade one 0x321 [fe] / 0x322 [ff] slot with B's reply lane disturbed."""
        period = int(hopper.CAN_BIT_NS)
        request, tail = encode_frame(hopper.CAN_REQ_ID, b"\xfe")
        reply, _ = encode_frame(hopper.CAN_REP_ID, b"\xff")
        req_start = 40_000
        reply_start = req_start + (len(request) + len(tail) + 3) * period
        closing = reply_start + (len(reply) + 20) * period
        sender, peer = Signal(1), Signal(1)
        for start, wire, from_b in ((req_start, request, False), (reply_start, reply, True)):
            for i, bit in enumerate(wire + [1, 0, 1] + [1] * 7):
                t = start + i * period
                if from_b and stuck_from is not None:
                    bit = int(not stuck_from <= i < stuck_from + 6)
                    sender.add(t, bit)
                    peer.add(t, bit)
                else:
                    sender.add(t, bit)
                    peer.add(t, bit if from_b and i < len(wire) else int(from_b or i != len(wire) + 1))
        for bit, offset, level in peer_edits:
            # Signal.add ignores a level the lane already ends on.
            peer.transitions.append((float(reply_start + bit * period + offset), level))
        peer.transitions.sort(key=lambda edge: edge[0])
        cfg = hopper.HopScheduleConfig(
            seed=1, num_slots=1, protocols=("can",), include_silence=False,
            include_noise=False, mean_interval_s=(closing - 1000) / 1e9, jitter_pct=0,
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = write_capture(root, cfg, sender, peer, end_ns=closing + 10 * period)
            with redirect_stdout(io.StringIO()):
                rc = runner.main(["--bench", "hop", "--hop-trace", str(trace),
                                  "--evidence-out", str(root / "hop")])
            rows = [json.loads(line) for line in (root / "hop.truth.jsonl").read_text().splitlines()]
        ex, = [r for r in rows if r.get("sent_value") is not None]
        return rc, ex, reply_start

    def test_can_reply_body_released_before_receiver_sample_fails(self) -> None:
        rc, ex, _ = self._grade_one_can_exchange()
        self.assertEqual((rc, ex["verdict"], ex["violations"]), (0, "ok", []), ex)
        reply, _ = encode_frame(hopper.CAN_REP_ID, b"\xff")
        self.assertEqual(reply[24], 0)
        # Dominant at B's bit midpoint, released before the 75% receiver sample.
        rc, ex, _ = self._grade_one_can_exchange(peer_edits=((24, 5000, 1), (25, 0, reply[25])))
        self.assertEqual((rc, ex["verdict"]), (1, "wrong"), ex)
        self.assertIn("missing_peer_reply_body", ex["violations"])

    def test_can_early_stuff_error_keeps_the_exchange(self) -> None:
        rc, ex, reply_start = self._grade_one_can_exchange(stuck_from=0)
        self.assertEqual((rc, ex["verdict"], ex["sent_value"]), (1, "wrong", "0xfe"), ex)
        self.assertEqual(ex["violations"], ["stuff"])
        self.assertEqual((ex["reply_values"], ex["reply_start_ns"]), ([], [reply_start]))

    def test_cli_rejects_flashing_during_a_live_hop_before_hardware(self) -> None:
        # Configuration leaves B in reset, and the hop controller never loads it.
        argv = ["--bench", "hop", "--port", "a", "--port-b", "b", "--flash"]
        with redirect_stderr(io.StringIO()) as err, \
                mock.patch.object(runner, "program_endpoint") as program, \
                mock.patch.object(runner, "open_serial_port") as open_port:
            with self.assertRaises(SystemExit):
                runner.main(argv)
        self.assertIn("--bench hop cannot be combined with --flash", err.getvalue())
        program.assert_not_called()
        open_port.assert_not_called()

    def test_cli_rejects_offline_grading_options_before_hardware(self) -> None:
        trace = ["--bench", "hop", "--hop-trace", "capture.txt"]
        cases = [trace + extra for extra in (
            ["--port", "a", "--flash", "--write-flash"],
            ["--flash"],
            ["--port", "a"],
            ["--port", "a", "--read-pins"],
            ["--sim-loopback"],
        )]
        cases.append(["--bench", "hop", "--sim-loopback", "--port", "a", "--read-pins"])
        for argv in cases:
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), \
                    mock.patch.object(runner, "program_endpoint") as program, \
                    mock.patch.object(runner, "read_pins_on_serial_hardware") as read_pins:
                with self.assertRaises(SystemExit):
                    runner.main(argv)
                program.assert_not_called()
                read_pins.assert_not_called()

    def test_rehearsal_can_to_noise_handoff(self) -> None:
        if not _has_iverilog() and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")

        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "hop"
            with (
                redirect_stdout(io.StringIO()) as output,
                mock.patch.object(hopper, "parse_la_trace", wraps=hopper.parse_la_trace) as parse,
            ):
                rc = runner.main(["--bench", "hop", "--sim-loopback", "--reload-mode", "host-bridge",
                                  "--seed", "2", "--slots", "2", "--evidence-out", str(stem)])
            evidence = json.loads(stem.with_suffix(".json").read_text())
            self.assertEqual(rc, 0, output.getvalue())
            self.assertEqual(parse.call_count, 2)
            self.assertEqual([slot["slot_label"] for slot in evidence["slots"]], ["can", "noise"])
            self.assertEqual(evidence["slots"][1]["verdicts"], {"none_expected": 1})
            # The CAN mux releases its dominant low lane on the noise marker.
            la = hopper.parse_la_trace(stem.with_suffix(".la.txt"))
            marker = la.marker_rising_ns[1]
            edges = la.a2b[2].transitions
            self.assertIn((marker, 1), edges)

    def test_rehearsal_rejects_board_b_crc_abort(self) -> None:
        if not _has_iverilog() and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")

        words = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "classify_rules.hex")
        b_crc = runner.compute_pm_crc(words)
        encode = runner.HostBridgeCodec.encode_exec

        def corrupt_b_crc(expected_crc, *args, **kwargs):
            if expected_crc == b_crc:
                expected_crc ^= 1
            return encode(expected_crc, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            runner.HostBridgeCodec, "encode_exec", side_effect=corrupt_b_crc,
        ):
            stem = Path(tmp) / "hop"
            rc = runner.main(["--bench", "hop", "--sim-loopback", "--seed", "3", "--slots", "1",
                              "--reload-mode", "host-bridge", "--evidence-out", str(stem)])
            self.assertEqual(rc, 1)
            evidence = json.loads(stem.with_suffix(".json").read_text())
            self.assertFalse(evidence["pass"])
            self.assertEqual(evidence["status"], "failed")
            self.assertIn("Board B EXEC", evidence["error"])
            self.assertIn("status 0x08", evidence["error"])


def main(argv: list[str] | None = None) -> int:
    global ALLOW_NO_IVERILOG
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--allow-no-iverilog",
        action="store_true",
        help="skip only the iverilog subprocess legs when iverilog is absent",
    )
    args, _ = ap.parse_known_args(argv)
    ALLOW_NO_IVERILOG = args.allow_no_iverilog
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BoardAHopperTests)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if res.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
