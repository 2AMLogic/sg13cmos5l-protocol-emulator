#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""Stdlib unit tests for firmware/asm/replay/* linkage and replay_uart_exam helpers."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "firmware/tools")]

import pages  # noqa: E402
from classifier import channel, generate, replay_uart_exam  # noqa: E402


class ReplayFirmwareAndHarnessTest(unittest.TestCase):
    def test_four_page_firmware_matches_committed_hex_and_page_bounds(self) -> None:
        asm_dir = ROOT / "firmware/asm/replay"
        part_names = ("handoff", "uart_scan", "uart_solve", "uart_stream")
        sources = [(name, (asm_dir / f"{name}.asm").read_text(encoding="utf-8")) for name in part_names]
        words, progs = pages.link(sources)

        self.assertLessEqual(len(words), 1024)
        for name in part_names:
            self.assertLessEqual(len(progs[name].words), 256, name)
        # Page 2 (`uart_solve`) shares words 218..255 with Engine 0 data_page=2 scratch RAM.
        self.assertLessEqual(len(progs["uart_solve"].words), 218)

        # Return PCs stashed temporarily in 7-bit CRC_CFG must stay < 128.
        for label in ("pull_edge", "pl_aft", "pe_settle"):
            self.assertLess(progs["uart_scan"].labels[label], 128, label)

        committed = [
            int(tok, 16)
            for tok in (ROOT / "firmware/build/classifier_replay.hex").read_text(encoding="utf-8").split()
        ]
        self.assertEqual(words, committed)

    def test_wilson_ci95_bounds(self) -> None:
        self.assertEqual(replay_uart_exam.wilson_ci95(0, 0), [0.0, 0.0])
        lo_zero, hi_zero = replay_uart_exam.wilson_ci95(0, 400)
        self.assertGreaterEqual(lo_zero, 0.0)
        self.assertLess(hi_zero, 1.0)
        lo_full, hi_full = replay_uart_exam.wilson_ci95(400, 400)
        self.assertGreater(lo_full, 99.0)
        self.assertLessEqual(hi_full, 100.0)

    def test_ground_truth_decoder_and_dmx512_break_filter(self) -> None:
        payload = [0x00, 0x55, 0xA5, 0xFF, 0x3C]
        tr = replay_uart_exam.make_uart_trace(payload, 115200, gap_bits=[1.0, 4.0, 0.0, 2.0, 1.0])
        raw = channel.RawTraffic(
            label="uart",
            wires=[(tr.wires[0].initial, list(tr.wires[0].edges))],
            bit_time_ns=tr.bit_time_ns,
            frame_start_ns=5000,
            frame_end_ns=100_000,
            params={"baud": 115200},
        )
        self.assertEqual(replay_uart_exam.raw_ground_truth_bytes(raw), payload)

        # Bad stop bit (DMX512 break / framing fault) returns None from ground-truth 8N1 extractor.
        tr_bad = replay_uart_exam.make_uart_trace([0x41, 0x42], 250000, stop_bit_override={0: 0})
        raw_bad = channel.RawTraffic(
            label="uart",
            wires=[(tr_bad.wires[0].initial, list(tr_bad.wires[0].edges))],
            bit_time_ns=tr_bad.bit_time_ns,
            frame_start_ns=5000,
            frame_end_ns=100_000,
            params={"baud": 250000},
        )
        self.assertIsNone(replay_uart_exam.raw_ground_truth_bytes(raw_bad))

    def test_sim_event_formatting_and_output_parser(self) -> None:
        tr = replay_uart_exam.make_uart_trace([0x3C, 0x95], 230400, wire_idx=2)
        flv, ev = replay_uart_exam.trace_to_sim_events(tr, start_offset=7)
        self.assertEqual(flv, 0x0F)
        self.assertTrue(all(ev[i][0] < ev[i + 1][0] for i in range(len(ev) - 1)))
        line = replay_uart_exam.format_sim_line("sig0", flv, ev, warmup=212, settle=50_000)
        self.assertTrue(line.startswith("sig0 212 50000 15 "))

        parsed = replay_uart_exam.parse_sim_output("sig0 2 0 1500 1900 4200 0 2 60 18 149 18\n")
        self.assertEqual(parsed["sig0"]["protocol"], "uart")
        self.assertFalse(parsed["sig0"]["uio_bad"])
        self.assertEqual(parsed["sig0"]["bytes"], [0x3C, 0x95])
        self.assertEqual(parsed["sig0"]["status"], [(2, 2), (2, 2)])
        self.assertEqual(replay_uart_exam.grade(parsed["sig0"], [0x3C, 0x95]), ("exact", None))

    def test_grade_needs_exact_bytes_and_one_reason_under_lost(self) -> None:
        def g(code, pairs, half=0, sent=(0x17, 0x3C)):
            line = f"x {code} 0 1 2 3 {half} {len(pairs)} " + " ".join(f"{b} {st}" for b, st in pairs)
            return replay_uart_exam.grade(replay_uart_exam.parse_sim_output(line)["x"], list(sent))

        uart, lost, mixed = 0o22, 0o11, 0o21
        self.assertEqual(g(1, [(0x17, uart), (0x03, lost)]), ("lost", 0x03))
        self.assertEqual(g(1, [(0x02, lost)]), ("lost", 0x02))
        self.assertEqual(g(6, []), ("other", None))
        for code, pairs, half in (
            (1, [(0x02, uart)], 0),                 # wrong byte that looks like a reason
            (1, [(0xFF, uart), (0x02, lost)], 0),   # wrong prefix, valid reason
            (1, [(0x17, uart)], 0),                 # no reason
            (1, [(0x17, uart)], 1),                 # half a reason
            (1, [(0x03, lost), (0x03, lost)], 0),   # two reasons
            (1, [(0x17, uart), (0x03, mixed)], 0),  # reason split over two statuses
            (1, [(0x17, uart), (0x09, lost)], 0),   # unknown reason
            (2, [(0x17, uart)], 0),                 # incomplete message called complete
            (2, [(0x17, uart), (0x3C, uart), (0x03, lost)], 0),
            (6, [(0x17, uart)], 0),                 # byte under another verdict
        ):
            with self.subTest(code=code, pairs=pairs, half=half):
                self.assertEqual(g(code, pairs, half)[0], "wrong")

    def test_settle_cycles_covers_low_baud_flush_window(self) -> None:
        # At 1,200 baud, bit_ns = 833,333.3 ns (~41,667 cycles); flush window needs > 30 bit times.
        settle = replay_uart_exam.settle_cycles_for_baud(1e9 / 1200.0)
        self.assertGreater(settle, 34 * 41_667)


if __name__ == "__main__":
    unittest.main()
