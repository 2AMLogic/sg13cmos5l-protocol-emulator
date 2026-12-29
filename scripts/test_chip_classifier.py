#!/usr/bin/env python3
"""The two board tools beside `follow_demo.py`: timing sweep and on-chip classifier."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "fpga/icepi_zero"), str(ROOT / "scripts")]
import chip_classifier as K  # noqa: E402
import gapless_uart as G  # noqa: E402
import timing_sweep as T  # noqa: E402
from test_follow_demo import record, reply  # noqa: E402

F = K.F


class SweepTest(unittest.TestCase):
    def test_nominal_scale_changes_nothing(self):
        for kind in T.NOMINAL:
            self.assertEqual(T.bit_cycles(kind, T.assemble(T.source(kind, 1.0))), T.NOMINAL[kind], kind)

    def test_scaled_senders_have_the_bit_time_they_claim(self):
        for kind, scale, cycles in (("uart", 0.95, 1237), ("can", 1.0025, 401), ("spi", 0.5, 158), ("ws2812", 1.25, 73)):
            self.assertEqual(T.bit_cycles(kind, T.assemble(T.source(kind, scale))), cycles, kind)

    def test_order_has_every_cell_and_no_protocol_twice_in_a_row(self):
        cells = ["uart:1", "uart:2", "can:1", "spi:1"]
        got = T.order(cells, 9, 5)
        self.assertEqual({c: got.count(c) for c in cells}, dict.fromkeys(cells, 9))
        self.assertFalse([1 for a, b in zip(got, got[1:]) if a.split(":")[0] == b.split(":")[0]])
        self.assertEqual(got, T.order(cells, 9, 5))


class GaplessTest(unittest.TestCase):
    def test_every_start_bit_follows_a_stop_bit_directly(self):
        for bit in (108, 434, 1302):
            words = G.program(bit, G.TEXT)
            for first in (0, 63):              # 63: the table's end comes at once
                G.check(words, bit, first)

    def test_the_check_notices_a_pause(self):
        words = G.program(434, G.TEXT)
        with self.assertRaises(AssertionError):
            G.check(words, 433)


class AnswerTest(unittest.TestCase):
    def test_time_runs_from_the_first_edge(self):
        got = K.answer(reply([record(1000, 8, 0), record(5000, 4, 0), record(80000, 0, 6)]))
        self.assertEqual(got, ("spi", 75000 - F.LINK_NS, 0, []))

    def test_unknown_no_answer_and_later_answers(self):
        self.assertEqual(K.answer(reply([record(0, 8, 0), record(20, 4, 0), record(90000, 0, 7)]))[0], "unknown")
        self.assertIsNone(K.answer(reply([record(0, 8, 0), record(20, 4, 0)]))[0])
        got = K.answer(reply([record(0, 8, 0), record(20, 4, 0), record(90000, 0, 2), record(990000, 0, 4)]))
        self.assertEqual((got[0], got[3]), ("uart", [4]))

    def test_log_without_the_marker_is_refused(self):
        with self.assertRaises(RuntimeError):
            K.answer(reply([record(0, 4, 0)]))

    def test_report_counts_every_signal(self):
        logs = [[record(0, 8, 0), record(20, 4, 0), record(90000, 0, s)] for s in (6, 6, 4, 7)] + [[record(0, 8, 0)]]
        rows = [{"type": "header"}] + [{"type": "signal", "n": i, "cell": "spi:1.0", "link_errors": 1, "log": reply(x)[4:-1].hex()}
                                       for i, x in enumerate(logs)]
        with tempfile.TemporaryDirectory() as tmp:
            run, var = Path(tmp) / "run.jsonl", Path(tmp) / "variants.json"
            run.write_text("\n".join(map(json.dumps, rows)))
            var.write_text(json.dumps({"spi:1.0": dict(kind="spi", scale=1.0, real_scale=1.0, bit_cycles=318, words=[0])}))
            text = K.report([run], T.Variants(var))
        self.assertIn("Signals 5, named 2, wrong name 1, unknown 1, no answer 1;", text)
        self.assertIn("link errors 5", text)
        self.assertIn("| spi | 100.00 | 157.2 | 5 | 2 | 1 | 1 | 1 | 89 / 89 |", text)

    def test_board_b_gets_all_four_programs(self):
        cmds = K.b_setup()
        self.assertEqual(len(cmds), 5 + 4 + 1)
        self.assertNotEqual(K.b_setup(raw=True)[2], cmds[2])


if __name__ == "__main__":
    unittest.main()
