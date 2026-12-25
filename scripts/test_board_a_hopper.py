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
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FPGA_DIR = REPO_ROOT / "fpga" / "icepi_zero"

sys.path.insert(0, str(FPGA_DIR))
sys.path.insert(0, str(REPO_ROOT / "verification"))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
import board_a_hopper as hopper  # noqa: E402
import run_icepi_zero as runner  # noqa: E402
from classifier import rules as rules_classifier, traces as cls_traces  # noqa: E402
from reference_models import isa  # noqa: E402
from reference_models.can_2a import CanReceiver  # noqa: E402
from reference_models.uart import UartDecoder, UartFrameError  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

ALLOW_NO_IVERILOG = False


def _has_iverilog() -> bool:
    return bool(
        shutil.which("iverilog")
        or Path("/opt/homebrew/bin/iverilog").exists()
        or (Path.home() / "pdks" / "tools" / "oss-cad-suite" / "bin" / "iverilog").exists()
    )


class BoardAHopperTests(unittest.TestCase):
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

    def test_lpf_pullups_and_frozen_silicon_unchanged(self) -> None:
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

        # Silicon freeze: zero diff in src/ or rtl/
        diff_proc = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "diff", "--name-only", "HEAD", "--", "src/", "rtl/"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(diff_proc.stdout.strip(), "", "src/ and rtl/ must remain untouched")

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
                reload_mode="supervisor",
                inject_wrong_uart_reply=True,
                out_dir=out_dir,
            )
            self.assertTrue(res["pass"], res)
            self.assertEqual(res["reload_mode"], "supervisor")
            self.assertEqual(res["contention_errors"], 0)
            self.assertEqual(res["marker_reach_b_errors"], 0)
            self.assertEqual(res["marker_pulses"], len(res["slots"]))

            protocols_run = [s["slot_label"] for s in res["slots"]]
            for required in ("uart", "can", "silence", "noise"):
                self.assertIn(required, protocols_run)

            verdicts = [e["verdict"] for e in res["exchanges"]]
            self.assertIn("ok", verdicts)
            self.assertIn("wrong", verdicts, "injected bad reply must be logged as wrong")
            self.assertIn("none_expected", verdicts)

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

    def test_turnkey_cli_bench_hop_rehearsal(self) -> None:
        if not _has_iverilog() and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")

        with tempfile.TemporaryDirectory(prefix="icepi_bench_hop_") as tmp:
            ev_stem = Path(tmp) / "hop_rehearsal"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = runner.main([
                    "--bench",
                    "hop",
                    "--sim-loopback",
                    "--seed",
                    "88742",
                    "--slots",
                    "4",
                    "--reload-mode",
                    "host-bridge",
                    "--evidence-out",
                    str(ev_stem),
                ])
            out_text = buf.getvalue()
            self.assertEqual(rc, 0, f"--bench hop failed:\n{out_text}")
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
            self.assertEqual(payload["seed"], 88742)
            self.assertEqual(payload["prng"], "splitmix64-v1")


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
