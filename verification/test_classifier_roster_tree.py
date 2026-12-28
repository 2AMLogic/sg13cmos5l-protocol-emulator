#!/usr/bin/env python3
"""Tests of the roster-capable one-step candidate's host side (issue #891):
the node encoding, the tree image, the scoring in member names and the
committed tree.  The RTL equivalence is
`test_firmware_classify_roster_tree.py`; the refit check is
`classifier/train_roster_tree.py --check`."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "firmware" / "tools"))

import gen_classify_roster  # noqa: E402
from classifier import roster, roster_members, roster_tree, traces, train_roster_tree  # noqa: E402

LEAF_I2C = {"answer": "i2c"}
LEAF_SPI = {"answer": "spi"}


def node(feature, threshold, left, right):
    return {"feature": feature, "threshold": threshold, "left": left, "right": right}


def run_words(words, base, min_fp7, values):
    """Decode the image as the firmware does (independently of `walk`)."""
    at = 0
    while True:
        right, low = words[at]
        if not right:
            return roster_tree.BYTE_TO_ANSWER[low]
        if low & 0x80:
            taken = min_fp7 >= (low & 0x7F)
        else:
            taken = values[low & 0x0F] >= (low >> 4) + 1
        at = right - base if taken else at + 1


class Vocabulary(unittest.TestCase):
    def test_every_member_and_unknown_has_its_own_nonzero_byte(self):
        self.assertEqual(set(roster_tree.ANSWER_BYTES), set(roster.LABELS))
        self.assertEqual(len(roster_tree.BYTE_TO_ANSWER), len(roster.LABELS))
        self.assertNotIn(0, roster_tree.BYTE_TO_ANSWER)

    def test_loadable_bytes_are_their_members_flash_slot(self):
        layout = json.loads((HERE.parent / "firmware" / "flash_layout.json").read_text())
        slots = {slot["name"]: index for index, slot in enumerate(layout["slots"])}
        for member, name in {"uart": "uart_rx", "midi": "midi_rx", "can_2a": "can_2a",
                             "modbus_rtu": "modbus_rtu", "ps2": "ps2_device", "swd": "swd_probe",
                             "onewire": "onewire_master", "dali": "dali_master"}.items():
            self.assertEqual(roster_tree.ANSWER_BYTES[member], slots[name], member)
        for member in ("dmx512", "i2s", "nec_ir", "jtag", "usb_ls"):
            byte = roster_tree.ANSWER_BYTES[member]
            self.assertEqual(byte & 0xC0, 0)                      # Engine 2
            self.assertGreaterEqual(byte, len(layout["slots"]))    # no image there


class Image(unittest.TestCase):
    def test_right_subtrees_are_shared_and_left_children_follow(self):
        tree = node("h0", 3, node("nwires", 2, LEAF_I2C, LEAF_SPI), LEAF_SPI)
        words = roster_tree.layout(tree, 0x40)
        self.assertEqual(len(words), 4)
        self.assertEqual(words[0][0], words[1][0])                # both point at one spi leaf

    def test_the_image_decodes_as_the_walk_for_every_node_kind(self):
        tree = node("min_fp7", 40, node("h7", 1, LEAF_I2C, LEAF_SPI),
                    node("idle_high", 1, {"answer": "unknown"}, LEAF_I2C))
        words = roster_tree.layout(tree, 0x40)
        for min_fp7 in (0, 39, 40, 127):
            for count in (0, 1, 8, 17):
                values = [count] * len(roster_tree.FEATURES)
                self.assertEqual(run_words(words, 0x40, min_fp7, values),
                                 roster_tree.walk(tree, min_fp7, values)[0])

    def test_a_threshold_that_does_not_fit_is_refused(self):
        with self.assertRaises(ValueError):
            roster_tree.layout(node("h0", 9, LEAF_I2C, LEAF_SPI), 0x40)

    def test_the_committed_image_fits_below_the_edge_buffer(self):
        text = gen_classify_roster.render(roster_tree.load_tree())
        self.assertEqual(gen_classify_roster.OUT.read_text(), text)
        self.assertEqual(gen_classify_roster.HEX.read_text(), gen_classify_roster.render_hex(text))
        self.assertLessEqual(len(gen_classify_roster.image(text)), gen_classify_roster.MAX_WORDS)

    def test_every_answer_is_reachable_in_the_committed_hex(self):
        words = [int(line, 16) for line in gen_classify_roster.HEX.read_text().splitlines()]
        base = gen_classify_roster.code_words()
        pending, visited, answers = [base], set(), set()
        while pending:
            address = pending.pop()
            self.assertTrue(base <= address < len(words), hex(address))
            if address in visited:
                continue
            visited.add(address)
            right, low = divmod(words[address], 256)
            if right:
                pending.extend((address + 1, right))
            else:
                answers.add(roster_tree.BYTE_TO_ANSWER[low])
        self.assertEqual(set(range(base, len(words))), visited)
        self.assertEqual(set(roster.LABELS), answers)

    def test_generator_rejects_an_image_without_full_vocabulary(self):
        with self.assertRaisesRegex(ValueError, "missing answers: .*jtag"):
            gen_classify_roster.render(LEAF_SPI)


class Scoring(unittest.TestCase):
    def setUp(self):
        master = roster.random.Random(7)
        self.traces = [roster.one(label, roster.random.Random(master.getrandbits(64)), i)
                       for i, label in enumerate(("midi", "jtag", "usb_ls", "usb_fs"))]

    def test_member_names_score_as_members_and_families(self):
        answers_ = ("uart", "jtag", "unknown", "usb_ls")
        results = [roster_members.MemberResult(t.trace_id, a, t.duration_ns) for t, a in zip(self.traces, answers_)]
        report = roster_members.score_members(self.traces, results)
        self.assertEqual([o.verdict for o in report.outcomes],
                         [roster.FAMILY_OK, roster.MEMBER, roster.UNKNOWN_ANSWER, roster.WRONG])
        self.assertEqual(report.wrong_strict, 2)
        self.assertEqual(report.member_matrix["jtag"]["jtag"], 1)
        self.assertIn("modbus_rtu", roster_members.format_report(report, "t"))
        self.assertEqual(roster.ANSWER_NAMES, tuple(roster.answers.ANSWER_BYTES))   # restored

    def test_an_answer_after_the_trace_ends_is_no_answer(self):
        results = [roster_members.MemberResult(t.trace_id, "midi", t.duration_ns + 20) for t in self.traces]
        report = roster_members.score_members(self.traces, results)
        self.assertTrue(all(o.no_answer for o in report.outcomes))

    def test_a_name_outside_the_roster_is_refused(self):
        with self.assertRaises(ValueError):
            roster_members.MemberResult("x", "can", 20)


class HostModel(unittest.TestCase):
    def test_a_silent_bus_gives_no_answer(self):
        idle = traces.Waveform((traces.Wire(1, ()),), 1_000_000)
        self.assertEqual(roster_tree.classify(idle), (None, None))

    def test_the_eighth_edge_arms_the_silence_limit(self):
        def pulses(n):
            edges = tuple((20_000 + 2_000 * k, k % 2) for k in range(n))
            return traces.Waveform((traces.Wire(1, edges),), 50_000_000)
        self.assertEqual(roster_tree.classify(pulses(7)), (None, None))
        answer, commit_ns = roster_tree.classify(pulses(8))
        self.assertIn(answer, roster.LABELS)
        self.assertGreater(commit_ns, 3_500_000)

    def test_the_record_of_the_fit_keeps_roster_v4_out(self):
        doc = json.loads(roster_tree.TREE_JSON.read_text())
        self.assertNotIn(roster.ROSTER_SEED, doc["fit_seeds"] + doc["validation_seeds"])
        self.assertFalse(set(doc["fit_seeds"]) & set(doc["validation_seeds"]))
        _, chosen = train_roster_tree.select_candidate([(None, row) for row in doc["candidates"]])
        self.assertEqual(chosen["purity"], doc["chosen_purity"])
        self.assertEqual(chosen["coverage_weight"], doc["chosen_coverage_weight"])
        self.assertEqual(chosen["tree_words"], len(roster_tree.layout(doc["tree"], 1)))

    def test_validation_counts_only_committed_answers(self):
        tree = node("h0", 3, LEAF_SPI, LEAF_I2C)
        values = [0] * len(roster_tree.FEATURES)
        _, walk_cycles = roster_tree.walk(tree, 0, values)
        tree_edge = 100
        commit_edge = tree_edge + walk_cycles
        late = roster_tree.PreparedCapture(0, values, tree_edge, commit_edge - 1)
        on_time = late._replace(deadline_edge=commit_edge)

        for label, wrong, exact in (("spi", 0, 1), ("jtag", 1, 0), (traces.UNKNOWN, 1, 0)):
            with self.subTest(label=label):
                report = train_roster_tree.validate(tree, [(label, late), (label, on_time)])
                self.assertEqual(report["wrong"], wrong)
                self.assertEqual(report["member_named_exactly"], exact)

    def test_selection_excludes_an_incomplete_candidate(self):
        incomplete = {"missing_answers": ["jtag"], "wrong": 0, "unmet_floor_conditions": 0,
                      "members_at_least_half": 16, "coverage_weight": 1, "purity": 0.0}
        complete = dict(incomplete, missing_answers=[], wrong=5, coverage_weight=2)
        self.assertEqual(train_roster_tree.select_candidate([(None, incomplete), (None, complete)]),
                         (None, complete))
        with self.assertRaisesRegex(ValueError, "no candidate"):
            train_roster_tree.select_candidate([(None, incomplete)])


if __name__ == "__main__":
    unittest.main()
