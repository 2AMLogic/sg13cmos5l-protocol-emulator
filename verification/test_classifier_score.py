"""Hand-computed checks on the classifier scorer (issue #864).

Run: python3 verification/test_classifier_score.py
"""

import contextlib
import dataclasses
import io
import tempfile
import unittest
from pathlib import Path

from classifier import baselines, score, traces

Z2 = score.Z95 * score.Z95


def trace(trace_id, label, edges, duration_ns, bit_time_ns, initial=1, **extra):
    return traces.make_trace(trace_id, label, [(initial, edges)], duration_ns, bit_time_ns, **extra)


def result(trace_id, answer, commit_ns, events=()):
    return score.Result(trace_id, answer, commit_ns, tuple(events))


A = trace("A", "uart", [(1000, 0), (2000, 1)], 10000, 100.0)
B = trace("B", "can", [(500, 0), (1500, 1)], 8000, 50.0)
C = trace("C", "i2c", [(200, 0)], 4000, 10.0)
D = trace("D", "spi", [(100, 0), (200, 1)], 4000, 20.0)
E = trace("E", "ws2812", [(100, 1)], 8000, 1250.0, initial=0)
F = trace("F", "unknown", [(10, 0), (30, 1)], 5000, None)
G = trace("G", "unknown", [(10, 0), (30, 1)], 5000, None)
H = trace("H", "unknown", [], 5000, None)
I = trace("I", "uart", [], 5000, 100.0)
J = trace("J", "unknown", [], 5000, None)
HAND = [A, B, C, D, E, F, G, H, I, J]

HAND_RESULTS = [
    result("A", "uart", 2500),
    result("B", "uart", 900),
    result("C", "unknown", 900),
    result("E", "ws2812", 9000),
    result("F", "can", 20),
    result("G", "unknown", 900),
    result("J", "uart", 100),
    result("I", "unknown", 100),
]


class ResultFormatTest(unittest.TestCase):
    def test_result_invariants(self):
        result("t", "uart", 10)
        result("t", None, None)
        result("t", "unknown", 10, ((20, "uart"), (30, "unknown")))
        for bad in (lambda: result("t", "uart", None), lambda: result("t", None, 5),
                    lambda: result("", "uart", 1), lambda: result("t", "modbus", 1),
                    lambda: result("t", "uart", -1), lambda: result("t", "uart", 1.5),
                    lambda: result("t", "uart", True),
                    lambda: result("t", "uart", 10, ((5, "can"),)),
                    lambda: result("t", "uart", 10, ((20, "can"), (20, "spi"))),
                    lambda: result("t", "uart", 10, ((20, "nope"),))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                bad()

    def test_results_file_round_trip(self):
        rows = [result("a", "uart", 10), result("b", None, None),
                result("c", "can", 5, ((9, "unknown"), (12, "can")))]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.jsonl"
            score.write_results(rows, path)
            self.assertEqual(score.read_results_from(path), rows)
        self.assertEqual(score.read_results('{"trace_id": "a", "answer": null, "commit_ns": null}\n\n'),
                         [result("a", None, None)])
        for text in ('{"trace_id": "a"}\n', '{"trace_id": "a", "answer": "uart"}\n',
                     '["a", "uart", 5]\n', 'not json\n'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                score.read_results(text)


class StatisticsTest(unittest.TestCase):
    def test_wilson_hand_cases(self):
        lo, hi = score.wilson(0, 400)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, Z2 / (400 + Z2), places=12)
        self.assertLess(hi, 0.01)
        lo, hi = score.wilson(10, 10)
        self.assertEqual((lo, hi), (10.0 / (10.0 + Z2), 1.0))
        self.assertEqual(score.wilson(0, 0), (None, None))
        k, n = 2, 10
        lo, hi = score.wilson(k, n)
        p = k / n
        centre = (p + Z2 / (2 * n)) / (1 + Z2 / n)
        half = score.Z95 * ((p * (1 - p) / n) + Z2 / (4 * n * n)) ** 0.5 / (1 + Z2 / n)
        self.assertAlmostEqual(lo, centre - half, places=12)
        self.assertAlmostEqual(hi, centre + half, places=12)
        self.assertAlmostEqual(centre, 0.28326, places=5)

    def test_nearest_rank_percentile(self):
        self.assertEqual(score.percentile(list(range(1, 11)), 95), 10)
        self.assertEqual(score.percentile(list(range(1, 21)), 95), 19)
        self.assertEqual(score.percentile(list(range(1, 101)), 95), 95)
        self.assertEqual(score.percentile(list(range(1, 41)), 95), 38)
        self.assertEqual(score.percentile([7], 95), 7)
        self.assertEqual(score.percentile([], 95), None)

    def test_median(self):
        self.assertEqual(score._med([1, 2, 3, 4]), 2.5)
        self.assertEqual(score._med([4, 1, 3]), 3)
        self.assertIsNone(score._med([]))


class JudgeTest(unittest.TestCase):
    def test_correct_wrong_unknown_no_answer_and_no_edge(self):
        cases = {
            "A": ("correct", "uart", 1500, 15.0),
            "B": ("wrong", "uart", None, None),
            "C": ("unknown", "unknown", None, None),
            "D": ("unknown", None, None, None),
            "E": ("unknown", None, None, None),
            "F": ("wrong", "can", None, None),
            "G": ("correct", "unknown", None, None),
            "H": ("correct", None, None, None),
            "I": ("unknown", "unknown", None, None),
            "J": ("wrong", "uart", None, None),
        }
        by_id = {r.trace_id: r for r in HAND_RESULTS}
        for t in HAND:
            with self.subTest(trace=t.trace_id):
                o = score.judge(t, by_id.get(t.trace_id))
                self.assertEqual((o.verdict, o.answer, o.t_rec_ns, o.bit_times), cases[t.trace_id])
                self.assertEqual(o.no_answer, o.answer is None)

    def test_no_answer_by_the_end_counts_as_unknown(self):
        late = score.judge(A, result("A", "uart", 10000))
        self.assertEqual(late.verdict, "correct")
        self.assertEqual(score.judge(A, result("A", "uart", 10001)).verdict, "unknown")
        self.assertEqual(score.judge(A, None).verdict, "unknown")
        self.assertTrue(score.judge(A, None).no_answer)

    def test_a_name_before_the_first_edge_is_refused(self):
        with self.assertRaises(ValueError):
            score.judge(A, result("A", "uart", 999))
        self.assertEqual(score.judge(A, result("A", "unknown", 0)).verdict, "unknown")
        self.assertEqual(score.judge(J, result("J", "uart", 0)).verdict, "wrong")


class ScoreTest(unittest.TestCase):
    def setUp(self):
        self.report = score.score(HAND, HAND_RESULTS)

    def test_matrix(self):
        self.assertEqual(self.report.matrix, {
            "uart": {"uart": 1, "can": 0, "i2c": 0, "spi": 0, "ws2812": 0, "unknown": 1},
            "can": {"uart": 1, "can": 0, "i2c": 0, "spi": 0, "ws2812": 0, "unknown": 0},
            "i2c": {"uart": 0, "can": 0, "i2c": 0, "spi": 0, "ws2812": 0, "unknown": 1},
            "spi": {"uart": 0, "can": 0, "i2c": 0, "spi": 0, "ws2812": 0, "unknown": 1},
            "ws2812": {"uart": 0, "can": 0, "i2c": 0, "spi": 0, "ws2812": 0, "unknown": 1},
            "unknown": {"uart": 1, "can": 1, "i2c": 0, "spi": 0, "ws2812": 0, "unknown": 2},
        })
        self.assertEqual(self.report.no_answer, {"uart": 0, "can": 0, "i2c": 0, "spi": 1,
                                                 "ws2812": 1, "unknown": 1})

    def test_rates_with_counts(self):
        rates = {r.name: r for r in self.report.rates}
        self.assertEqual((rates["wrong name, all traces"].k, rates["wrong name, all traces"].n), (3, 10))
        self.assertAlmostEqual(rates["wrong name, all traces"].value, 0.3)
        known = rates["known traffic named correctly"]
        self.assertEqual((known.k, known.n), (1, 6))
        self.assertEqual((rates["known traffic answered unknown"].k,
                          rates["known traffic answered unknown"].n), (4, 6))
        self.assertEqual((rates["known traffic named wrong"].k, rates["known traffic named wrong"].n), (1, 6))
        self.assertEqual((rates["unknown traffic named (wrong)"].k,
                          rates["unknown traffic named (wrong)"].n), (2, 4))
        self.assertEqual((rates["unknown traffic answered unknown"].k,
                          rates["unknown traffic answered unknown"].n), (2, 4))
        self.assertEqual((rates["uart named correctly"].k, rates["uart named correctly"].n), (1, 2))
        self.assertEqual((rates["can named correctly"].n, rates["ws2812 named correctly"].k), (1, 0))
        for rate in self.report.rates:
            self.assertLessEqual(rate.lo, rate.value)
            self.assertGreaterEqual(rate.hi, rate.value)

    def test_time_to_recognition_for_correct_names_only(self):
        times = {t.name: t for t in self.report.times}
        self.assertEqual(times["uart"].n, 1)
        self.assertEqual((times["uart"].median_ns, times["uart"].p95_ns), (1500, 1500))
        self.assertEqual((times["uart"].median_bt, times["uart"].p95_bt), (15.0, 15.0))
        for name in ("can", "i2c", "spi", "ws2812"):
            self.assertEqual((times[name].n, times[name].median_ns, times[name].p95_ns), (0, None, None))
        self.assertEqual((times["all known"].n, times["all known"].median_ns), (1, 1500))

    def test_report_text(self):
        text = score.format_report(self.report)
        self.assertIn("| label \\ answer | uart | can | i2c | spi | ws2812 | unknown | no answer (of the unknown) |", text)
        self.assertIn("| unknown | 1 | 1 | 0 | 0 | 0 | 2 | 1 |", text)
        self.assertIn("| wrong name, all traces | 30.00 % [", text)
        self.assertIn("| uart | 1 | 1.5 | 1.5 | 15.00 | 15.00 |", text)

    def test_switched_traces_are_refused(self):
        switched = trace("S", "uart", [(10, 0), (20, 1)], 5000, 100.0, switches=((20, "can"),))
        with self.assertRaises(ValueError):
            score.score([A, switched], [result("A", "uart", 2500), result("S", "uart", 15)])

    def test_result_bookkeeping_errors(self):
        with self.assertRaises(ValueError):
            score.score(HAND, HAND_RESULTS + [result("A", "uart", 2500)])
        with self.assertRaises(ValueError):
            score.score(HAND, HAND_RESULTS + [result("zzz", "uart", 2500)])


class SwitchTest(unittest.TestCase):
    S = trace("S", "uart", [(100, 0), (200, 1), (1000, 0), (1100, 1)], 2000, 100.0,
              switches=((1000, "can"),))

    def test_reject_and_accept_times(self):
        results = [
            result("S", "uart", 300, ((1200, "unknown"), (1500, "can"))),
            result("S2", "can", 200, ((1600, "can"),)),
            result("S3", "uart", 300),
        ]
        traces_set = [self.S, dataclasses.replace(self.S, trace_id="S2"),
                      dataclasses.replace(self.S, trace_id="S3")]
        report = score.score_switches(traces_set, results)
        self.assertEqual((report.wrong, report.committed, report.n), (1, 5, 3))
        self.assertEqual([(p.name, p.n, p.defined, p.median_ns, p.p95_ns) for p in report.pairs], [
            ("uart to can: reject", 3, 1, 200, 200),
            ("uart to can: accept", 3, 2, 550.0, 600),
        ])

    def test_wrong_names_count_against_the_segment(self):
        steady = trace("T", "can", [(100, 0), (200, 1)], 1000, 100.0)
        with self.assertRaises(ValueError):
            score.score_switches([self.S, steady], [result("S", "uart", 300), result("T", "can", 150)])

    def test_false_rejections_on_steady_traffic(self):
        steady = trace("T", "can", [(100, 0), (200, 1)], 1_000_000, 100.0)
        quiet = trace("U", "uart", [(100, 0), (200, 1)], 2_000_000, 100.0)
        results = [result("T", "can", 250, ((500, "unknown"), (700, "can"))),
                   result("U", "uart", 250, ((900, "spi"),))]
        count, hours = score.false_rejections([steady, quiet, self.S], results)
        self.assertEqual(count, 2)
        self.assertAlmostEqual(hours, 3_000_000 / 3.6e12)
        count, hours = score.false_rejections([steady], [result("T", "unknown", 250)])
        self.assertEqual((count, hours), (0, 1e6 / 3.6e12))
        text = score.format_switch_report(score.score_switches([self.S], [result("S", "uart", 300)]),
                                          (0, 2.0))
        self.assertIn("0.000 per hour", text)
        self.assertIn("about 1.500 per hour", text)


class BaselinesTest(unittest.TestCase):
    def test_shortest_pulse(self):
        flat = traces.make_trace("f", "unknown", [(1, [])], 10, None)
        self.assertEqual(baselines.shortest_pulse_ns(flat.waveform()), (None, None))
        one = traces.make_trace("o", "unknown", [(1, [(5, 0)])], 10, None)
        self.assertEqual(baselines.shortest_pulse_ns(one.waveform()), (None, None))
        two = traces.make_trace("t", "unknown", [(0, [(10, 1), (40, 0), (100, 1), (140, 0)])], 200, None)
        self.assertEqual(baselines.shortest_pulse_ns(two.waveform()), (30, 40))
        wide = traces.make_trace("w", "unknown", [(0, [(10, 1), (1010, 0), (2010, 1), (3010, 0)])], 4000, None)
        both = traces.make_trace("b", "unknown", [(0, [(10, 1), (1010, 0)]), (0, [(5, 1), (35, 0)])], 4000, None)
        self.assertEqual(baselines.shortest_pulse_ns(wide.waveform()), (1000, 1010))
        self.assertEqual(baselines.shortest_pulse_ns(both.waveform()), (30, 35))

    def test_always_unknown(self):
        model = baselines.AlwaysUnknown()
        self.assertEqual(model.classify(A.waveform()), ("unknown", 1000))
        self.assertEqual(model.classify(H.waveform()), (None, None))
        report = score.score(HAND, score.results_of(model, HAND))
        self.assertEqual((report.wrong, report.matrix["unknown"]["unknown"]), (0, 4))
        self.assertEqual(report.matrix["uart"]["unknown"], 2)

    def test_bit_width_guess(self):
        model = baselines.BitWidthGuess()
        pulses = traces.make_trace("p", "unknown", [(0, [(1000, 1), (1400, 0), (2000, 1), (2400, 0)])],
                                   3000, None)
        self.assertEqual(model.classify(pulses.waveform()), ("ws2812", 1400))
        slow = trace("s", "unknown", [(1000, 1), (9680, 0)], 20000, None, initial=0)
        self.assertEqual(model.classify(slow.waveform()), ("uart", 9680))
        self.assertEqual(model.classify(H.waveform()), (None, None))
        self.assertEqual(model.classify(A.waveform()), ("i2c", 2000))
        report = score.score(HAND, score.results_of(model, HAND))
        self.assertEqual(report.matrix["unknown"]["unknown"], 2)
        self.assertEqual(report.no_answer["unknown"], 2)
        self.assertEqual(report.matrix["uart"], {"uart": 0, "can": 0, "i2c": 1, "spi": 0,
                                                 "ws2812": 0, "unknown": 1})

    def test_a_model_is_shown_the_waveform_and_nothing_else(self):
        seen = []

        class Spy:
            def classify(self, waveform):
                seen.append(waveform)
                first = waveform.first_edge_ns()
                return ("unknown", first) if first is not None else (None, None)
        results = score.results_of(Spy(), HAND)
        self.assertTrue(all(type(w) is traces.Waveform for w in seen))
        self.assertFalse(any(hasattr(w, name) for w in seen for name in ("label", "bit_time_ns", "params")))
        self.assertEqual([r.trace_id for r in results], [t.trace_id for t in HAND])


class CliTest(unittest.TestCase):
    def test_baselines_on_the_test_set(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = score._main(["--split", "test", "--baseline", "always-unknown"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("## always-unknown on the test set (1400 traces)", text)
        self.assertIn("| wrong name, all traces | 0.00 % [0.00, ", text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = score._main(["--split", "switch", "--baseline", "bit-width"])
        self.assertEqual(code, 0)
        self.assertIn("uart to can: reject", out.getvalue())
        self.assertIn("Wrong names on switched traces", out.getvalue())


if __name__ == "__main__":
    unittest.main()
