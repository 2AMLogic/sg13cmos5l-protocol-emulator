#!/usr/bin/env python3
"""Tests of the two-step classifier's host side (issue #891): the repeating
bus, step one's load commands, the images and the hand-over.  The RTL bench is
`test_firmware_classify_two_step.py`; the refit check is
`classifier/train_two_step.py --check`."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "firmware" / "tools"))

import gen_classify_two_step  # noqa: E402
from classifier import answers, roster, roster_tree, traces, two_step  # noqa: E402


def wave(edges, duration=1_000, initial=1):
    return traces.Waveform((traces.Wire(initial, tuple(edges)),), duration)


class RepeatingBus(unittest.TestCase):
    def test_a_copy_returns_to_idle_and_repeats_after_the_gap(self):
        period = 1_000 + two_step.GAP_NS
        got = two_step.view(wave([(100, 0)]), 0, 2 * period)
        self.assertEqual(got.wires[0].initial, 1)
        self.assertEqual(got.wires[0].edges,
                         ((100, 0), (1_000, 1), (period + 100, 0), (period + 1_000, 1)))

    def test_every_trace_idles_for_the_full_gap(self):
        """`two_step_protocol.json`: 5,000,000 ns at the initial levels between
        copies.  319 of the 1,000 traces end with a wire away from its initial
        level, which is where a late restore would shorten the gap."""
        gap = 5_000_000
        restored = 0
        for trace in roster.generate_roster():
            wf = trace.waveform()
            end, period = wf.duration_ns, wf.duration_ns + gap
            stream = two_step.view(wf, 0, period + end)
            restored += any(t == end for w in stream.wires for t, _ in w.edges)
            for source, wire in zip(wf.wires, stream.wires):
                level, last = wire.initial, 0
                for t, v in wire.edges:
                    if t > end:
                        break
                    level, last = v, t
                self.assertEqual(level, source.initial, trace.trace_id)
                self.assertLessEqual(last, end, trace.trace_id)
                self.assertFalse([t for t, _ in wire.edges if end < t < period], trace.trace_id)
        self.assertEqual(restored, 319)

    def test_a_late_listener_starts_at_the_level_of_that_instant(self):
        got = two_step.view(wave([(100, 0), (300, 1)]), 200, 500)
        self.assertEqual(got.wires[0].initial, 0)
        self.assertEqual(got.wires[0].edges, ((100, 1),))
        self.assertEqual(got.duration_ns, 500)

    def test_an_edge_at_the_start_is_the_level_not_an_edge(self):
        got = two_step.view(wave([(100, 0)]), 100, 300)
        self.assertEqual((got.wires[0].initial, got.wires[0].edges), (0, ()))


class HandOver(unittest.TestCase):
    def test_step_one_bytes_are_engine1_loads_of_distinct_free_slots(self):
        layout = json.loads((HERE.parent / "firmware" / "flash_layout.json").read_text())
        for index, family in enumerate(two_step.FAMILIES):
            byte = two_step.step_one_byte(family)
            self.assertEqual(byte & 0xC0, 0x40, "cmd[7:6] = 01 selects Engine 1")
            self.assertEqual(byte & 0x3F, two_step.FIRST_SLOT + index)
            self.assertGreaterEqual(byte & 0x3F, len(layout["slots"]))
            self.assertGreater(byte & 0x3F, max(b for b in roster_tree.BYTE_TO_ANSWER if b < 0x40))
        self.assertEqual(two_step.step_one_byte(None), answers.UNKNOWN_BYTE)
        self.assertEqual(set(two_step.FAMILIES), set(roster.FAMILIES))

    def test_images_answer_their_own_vocabulary_only(self):
        trees = two_step.load_trees()
        leaves = lambda text: {int(line.split()[1], 16) & 0xFF for line in text.splitlines()
                               if line.strip().startswith(".word") and int(line.split()[1], 16) >> 8 == 0}
        self.assertEqual(leaves(gen_classify_two_step.render(trees)),
                         {two_step.step_one_byte(f) for f in two_step.FAMILIES + (None,)})
        for family in two_step.FAMILIES:
            want = {roster_tree.ANSWER_BYTES[m] for m in roster.MEMBERS if roster.FAMILY[m] == family}
            want.add(answers.UNKNOWN_BYTE)
            self.assertEqual(leaves(gen_classify_two_step.render(trees, family)), want, family)

    def test_step_two_starts_one_load_after_step_one(self):
        trees = two_step.load_trees()
        trace = next(t for t in roster.generate_roster(7) if t.label == "i2c")
        got = two_step.classify(trace.waveform(), trees)
        self.assertEqual(got.family, "clocked")
        self.assertEqual(got.start_ns - got.one_ns, two_step.load_cycles("clocked", got.one_ns // two_step.CLK_NS) * two_step.CLK_NS)
        self.assertGreater(got.commit_ns, got.start_ns)

    def test_a_silent_bus_gets_no_load_and_no_answer(self):
        got = two_step.classify(wave([], duration=10_000), two_step.load_trees())
        self.assertEqual(got, two_step.TwoStep(None, None, None, None, None))


    def test_load_follows_the_polling_phase(self):
        """Loads and answers observed from flash on the RTL."""
        trees = two_step.load_trees()
        by_id = {t.trace_id: t for t in roster.generate_roster()}
        for name, load, answer in (("swd-gen-00009", 52_488, "swd"),
                                   ("swd-gen-00022", 52_490, "usb_ls"),
                                   ("ws2812-gen-00045", 52_489, "unknown")):
            got = two_step.classify(by_id["roster-v4-" + name].waveform(), trees)
            self.assertEqual((got.start_ns - got.one_ns) // two_step.CLK_NS, load, name)
            self.assertEqual(got.answer, answer, name)


class Scoring(unittest.TestCase):
    def test_times_count_exact_known_members_of_the_given_rows(self):
        trace_set = roster.generate_roster(7)
        silent = two_step.TwoStep(None, None, None, None, None)
        self.assertEqual(two_step.timing([(t, silent) for t in trace_set]), {})
        unknown = next(t for t in trace_set if t.label == traces.UNKNOWN
                       and t.waveform().first_edge_ns() is not None)
        rows = [(unknown, two_step.TwoStep(None, 10**6, None, traces.UNKNOWN, 10**6))]
        self.assertEqual(two_step.timing(rows), {})
        self.assertEqual(list(two_step.unknown_timing(rows)), ["step one, correct"])

    def test_an_even_sample_has_the_mean_of_its_middle_values_as_median(self):
        self.assertEqual(two_step.summary([4, 1, 2, 10]), (3, 10, 4))


class Results(unittest.TestCase):
    """What `--results` refuses, and what it counts as no answer."""

    @classmethod
    def setUpClass(cls):
        by_id = {t.trace_id: t for t in roster.generate_roster()}
        cls.trace = by_id["roster-v4-spi-gen-00002"]
        cls.other = by_id["roster-v4-swd-gen-00009"]
        trees = two_step.load_trees()
        cls.got = two_step.classify(cls.trace.waveform(), trees)
        cls.stages = {cls.trace.trace_id: cls.got,
                      cls.other.trace_id: two_step.classify(cls.other.waveform(), trees)}
        cls.horizon = 4 * (cls.trace.duration_ns + 5_000_000)

    def rows(self, got):
        return two_step.scored_rows([self.trace], {self.trace.trace_id: got})

    def read(self, *parts):
        """`read_stages` on the concatenation of files written from `parts`."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rows.jsonl"
            text = ""
            for part in parts:
                two_step.write_stages(part, path)
                text += path.read_text(encoding="utf-8")
            path.write_text(text, encoding="utf-8")
            return two_step.read_stages(path)

    def test_disjoint_shards_read_back(self):
        one, two = ({k: v} for k, v in self.stages.items())
        self.assertEqual(self.read(one, two), self.stages)

    def test_a_second_row_for_a_trace_is_refused(self):
        self.assertEqual(self.got.answer, "spi")
        for answer in ("jtag", "spi"):
            again = {self.trace.trace_id: self.got._replace(answer=answer)}
            for parts in ((self.stages, again), (again, self.stages)):
                with self.assertRaisesRegex(ValueError, "two results for trace " + self.trace.trace_id):
                    self.read(*parts)

    def test_the_rows_must_be_exactly_the_set(self):
        both = [self.trace, self.other]
        self.assertEqual([g for _, g in two_step.scored_rows(both, self.stages)], list(self.stages.values()))
        with self.assertRaisesRegex(ValueError, "not in the set .*stray"):
            two_step.scored_rows(both, {**self.stages, "stray": self.got})
        with self.assertRaisesRegex(ValueError, "missing .*" + self.other.trace_id):
            two_step.scored_rows(both, {self.trace.trace_id: self.got})

    def test_step_two_may_commit_on_its_deadline_and_not_a_clock_later(self):
        self.assertEqual(self.got.start_ns, 1_104_320)
        deadline = self.got.start_ns + self.horizon
        self.assertEqual(deadline, 26_341_240)
        rows = self.rows(self.got._replace(commit_ns=deadline))
        self.assertEqual(two_step.timing(rows)["total"][2], 1)
        self.assertEqual(two_step.score_rows(rows).outcomes[0].answer, "spi")
        rows = self.rows(self.got._replace(commit_ns=deadline + two_step.CLK_NS))
        self.assertEqual(rows[0][1], self.got._replace(answer=None, commit_ns=None))
        self.assertEqual(two_step.timing(rows), {})
        self.assertTrue(two_step.score_rows(rows).outcomes[0].no_answer)

    def test_step_one_may_commit_on_its_deadline_and_not_a_clock_later(self):
        for late in (0, two_step.CLK_NS):
            one = self.horizon + late
            named = self.got._replace(one_ns=one, start_ns=one + 1_000, commit_ns=one + 2_000)
            unknown = two_step.TwoStep(None, one, None, traces.UNKNOWN, one)
            for got in (named, unknown):
                self.assertEqual(self.rows(got)[0][1], two_step.NO_ANSWER if late else got)

    def test_stages_out_of_order_are_refused(self):
        got = self.got
        for bad in (got._replace(one_ns=None),
                    got._replace(one_ns=-20),
                    got._replace(start_ns=None),
                    got._replace(start_ns=got.one_ns),
                    got._replace(commit_ns=got.start_ns - 20),
                    got._replace(commit_ns=None),
                    got._replace(family="spi"),
                    got._replace(family=None),
                    two_step.NO_ANSWER._replace(answer=traces.UNKNOWN, commit_ns=100)):
            with self.assertRaisesRegex(ValueError, self.trace.trace_id, msg=bad):
                self.rows(bad)


class Committed(unittest.TestCase):
    def test_images_are_up_to_date(self):
        self.assertEqual(gen_classify_two_step.main(["--check"]), 0)


if __name__ == "__main__":
    unittest.main()
