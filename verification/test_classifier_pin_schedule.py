#!/usr/bin/env python3
"""Self-test for the shared waveform-to-pin schedule (issue #1122).

`classifier.pin_schedule.merge_waveform_uio_events` is the one helper that
turns a `traces.Waveform` into the `(t_ns, packed_uio_in)` updates the rules
and contest classifier RTL benches write on `uio[7:4]`. This simulator-free
test checks:

  1. Hand-computed schedules on fixtures covering an idle wire, missing wires
     (1, 2 and 3 of 4), simultaneous edges on several wires, a time-zero
     event, and staggered changes.
  2. Structural invariants on every schedule: the initial packed value is the
     pack of the wires' initial levels, timestamps are strictly ascending
     whole nanoseconds, there is exactly one packed update after all edges at
     each timestamp, the low nibble stays zero, and every wire index the trace
     does not carry reads as a pull-up.
  3. Agreement with an independent level-at-time reference (sorted distinct
     edge times, each packed from `Wire.level_at`) on all 1,400 held-out
     `--split test` waveforms and all 1,000 pinned roster-v4 traces.
  4. Negative controls: a schedule that drops a simultaneous edge, splits one
     timestamp into two updates, or lets a missing wire read low is rejected
     by the same checker.

The schedule checks use only the standard library. With cocotb installed,
also exercise the two-step flash driver's pin writes without a simulator.

    python3 verification/test_classifier_pin_schedule.py
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call, patch

VERIFICATION_DIR = Path(__file__).resolve().parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

from classifier import answers, generate, pin_schedule, roster, traces  # noqa: E402

BUS_BITS = answers.BUS_WIRE_BITS  # (4, 5, 6, 7): wire i -> uio[4 + i]
PULLUP = answers.UNCONNECTED_WIRE_LEVEL


def wire(initial: int, edges=()) -> traces.Wire:
    return traces.Wire(initial, tuple(edges))


def wf_of(*wires: traces.Wire, duration: int = 1000) -> traces.Waveform:
    return traces.Waveform(tuple(wires), duration)


def level_schedule(wf: traces.Waveform) -> tuple[int, list[tuple[int, int]]]:
    """Independent reference: sorted distinct edge times, packed from `level_at`."""
    times = sorted({t for w in wf.wires for t, _ in w.edges})
    init = answers.pack_uio_in([w.initial for w in wf.wires])
    return init, [(t, answers.pack_uio_in([w.level_at(t) for w in wf.wires])) for t in times]


def check_schedule(test: unittest.TestCase, wf: traces.Waveform, schedule: tuple[int, list[tuple[int, int]]], label: str) -> None:
    """Assert every structural invariant of `schedule` against `wf`."""
    init_uio, events = schedule
    wires = wf.wires
    test.assertEqual(init_uio, answers.pack_uio_in([w.initial for w in wires]), f"{label}: initial packed value")
    expected_times = sorted({t for w in wires for t, _ in w.edges})
    test.assertEqual([t for t, _ in events], expected_times, f"{label}: one update per distinct edge time, ascending")
    for idx, (t_ns, packed) in enumerate(events):
        test.assertIsInstance(t_ns, int, f"{label}: t_ns must be an int")
        test.assertNotIsInstance(t_ns, bool, f"{label}: t_ns must not be a bool")
        test.assertIsInstance(packed, int, f"{label}: packed value must be an int")
        if idx:
            test.assertGreater(t_ns, events[idx - 1][0], f"{label}: timestamps must strictly ascend")
        test.assertEqual(packed & 0x0F, 0, f"{label}@{t_ns}: low nibble must stay zero")
        for wi, bit in enumerate(BUS_BITS):
            want = wires[wi].level_at(t_ns) if wi < len(wires) else PULLUP
            test.assertEqual((packed >> bit) & 1, want, f"{label}@{t_ns}: wire {wi} level on uio[{bit}]")


def rejected_by_check(wf: traces.Waveform, schedule) -> bool:
    """True when `check_schedule`'s rules reject `schedule` for `wf`."""
    class _Probe(unittest.TestCase):
        def runTest(self):
            check_schedule(self, wf, schedule, "probe")

    result = unittest.TestResult()
    _Probe("runTest").run(result)
    return len(result.failures) + len(result.errors) > 0


# (name, waveform, expected initial packed value, expected [(t_ns, packed)])
FIXTURES = [
    ("idle_single_wire", wf_of(wire(1)), 0xF0, []),
    ("idle_four_wires", wf_of(wire(0), wire(1), wire(0), wire(1)), 0xA0, []),
    (
        "two_wires_missing_two",
        wf_of(wire(0, ((100, 1),)), wire(1, ((200, 0), (300, 1)))),
        0xE0,
        [(100, 0xF0), (200, 0xD0), (300, 0xF0)],
    ),
    (
        "one_wire_missing_three",
        wf_of(wire(1, ((50, 0), (60, 1)))),
        0xF0,
        [(50, 0xE0), (60, 0xF0)],
    ),
    (
        "three_wires_missing_one",
        wf_of(wire(0), wire(0, ((10, 1),)), wire(1, ((10, 0), (20, 1)))),
        0xC0,
        [(10, 0xA0), (20, 0xE0)],  # both t=10 edges land in ONE update
    ),
    (
        "simultaneous_edges_same_ts",
        wf_of(wire(0, ((100, 1), (300, 0))), wire(1, ((100, 0), (250, 1))), wire(0, ((100, 1),))),
        0xA0,
        [(100, 0xD0), (250, 0xF0), (300, 0xE0)],
    ),
    (
        "time_zero_event",
        wf_of(wire(0, ((0, 1), (400, 0))), wire(1, ((0, 0),))),
        0xE0,
        [(0, 0xD0), (400, 0xC0)],
    ),
    (
        "time_zero_on_subset",
        wf_of(wire(0, ((0, 1),)), wire(1), wire(0, ((0, 1), (10, 0))), wire(1, ((20, 0),))),
        0xA0,
        [(0, 0xF0), (10, 0xB0), (20, 0x30)],
    ),
    (
        "staggered_changes",
        wf_of(
            wire(0, ((33, 1), (66, 0), (99, 1))),
            wire(1, ((11, 0), (44, 1), (77, 0))),
            wire(0, ((22, 1), (55, 0), (88, 1))),
            wire(1, ((7, 0), (70, 1), (140, 0))),
        ),
        0xA0,
        [
            (7, 0x20), (11, 0x00), (22, 0x40), (33, 0x50), (44, 0x70), (55, 0x30),
            (66, 0x20), (70, 0xA0), (77, 0x80), (88, 0xC0), (99, 0xD0), (140, 0x50),
        ],
    ),
    (
        "interleaved_simultaneous_and_staggered",
        wf_of(wire(0, ((10, 1), (20, 0), (30, 1))), wire(1, ((20, 0), (40, 1))), wire(0, ((10, 1), (40, 0)))),
        0xA0,
        [(10, 0xF0), (20, 0xC0), (30, 0xD0), (40, 0xB0)],
    ),
]


class FixtureScheduleTests(unittest.TestCase):
    def test_hand_computed_schedules(self):
        for name, wf, want_init, want_events in FIXTURES:
            with self.subTest(fixture=name):
                self.assertEqual(pin_schedule.merge_waveform_uio_events(wf), (want_init, want_events))

    def test_fixtures_satisfy_invariants_and_match_level_at_time_reference(self):
        for name, wf, _init, _events in FIXTURES:
            with self.subTest(fixture=name):
                schedule = pin_schedule.merge_waveform_uio_events(wf)
                check_schedule(self, wf, schedule, name)
                self.assertEqual(schedule, level_schedule(wf))


class TwoStepStreamTests(unittest.TestCase):
    def test_flash_driver_groups_simultaneous_edges_and_pulls_up_missing_wires(self):
        # The two-step bench is outside the per-PR RTL suite. Exercise its
        # real import and drive_stream, replacing only the clock and pads.
        try:
            import test_firmware_classify_two_step as bench
        except ModuleNotFoundError as exc:
            if exc.name != "cocotb":
                raise
            self.skipTest("RTL bench imports require cocotb")

        wf = wf_of(wire(0, ((0, 1), (10, 0))), wire(1, ((0, 0),)))
        rig = Mock()
        timer = AsyncMock()
        with patch.object(bench, "get_sim_time", return_value=500), patch.object(bench, "Timer", timer):
            asyncio.run(bench.drive_stream(rig, wf, base_ps=0))

        timer.assert_awaited_once_with(9_500, unit="ps")
        self.assertEqual(rig.pads.drive.call_args_list, [
            call(4, 1), call(5, 0), call(6, 1), call(7, 1),
            call(4, 0), call(5, 0), call(6, 1), call(7, 1),
        ])


class GeneratedWaveformTests(unittest.TestCase):
    def test_held_out_test_split_matches_level_at_time_reference(self):
        test_set = generate.set_for(generate.TEST)
        self.assertEqual(len(test_set), 1400)
        for tr in test_set:
            wf = tr.waveform()
            schedule = pin_schedule.merge_waveform_uio_events(wf)
            check_schedule(self, wf, schedule, tr.trace_id)
            self.assertEqual(schedule, level_schedule(wf), tr.trace_id)

    def test_roster_v4_matches_level_at_time_reference(self):
        roster_set = roster.generate_roster()
        self.assertEqual(len(roster_set), 1000)
        for tr in roster_set:
            wf = tr.waveform()
            schedule = pin_schedule.merge_waveform_uio_events(wf)
            check_schedule(self, wf, schedule, tr.trace_id)
            self.assertEqual(schedule, level_schedule(wf), tr.trace_id)


class NegativeControlTests(unittest.TestCase):
    def setUp(self):
        name, self.wf, self.init, self.events = FIXTURES[5]  # simultaneous_edges_same_ts
        self.assertEqual(name, "simultaneous_edges_same_ts")
        self.assertFalse(rejected_by_check(self.wf, (self.init, self.events)))

    def test_dropped_simultaneous_edge_is_rejected(self):
        # 0xF0 at t=100 would forget w1 -> 0 (one of the two simultaneous edges)
        bad = (self.init, [(100, 0xF0)] + self.events[1:])
        self.assertNotEqual(bad, (self.init, self.events))
        self.assertTrue(rejected_by_check(self.wf, bad))

    def test_split_timestamp_is_rejected(self):
        # Two updates for t=100 instead of one after both edges
        bad = (self.init, [(100, 0xB0), (100, 0xD0)] + self.events[1:])
        self.assertTrue(rejected_by_check(self.wf, bad))

    def test_missing_wire_driven_low_is_rejected(self):
        name, wf, init, events = FIXTURES[2]  # two_wires_missing_two: W2, W3 pulled up
        self.assertEqual(name, "two_wires_missing_two")
        bad = (init, [(t, packed & ~0x40) for t, packed in events])  # W2 reads low
        self.assertTrue(rejected_by_check(wf, bad))

    def test_stale_initial_value_is_rejected(self):
        self.assertTrue(rejected_by_check(self.wf, (self.init ^ 0x10, self.events)))

    def test_wrong_order_is_rejected(self):
        bad = (self.init, list(reversed(self.events)))
        self.assertTrue(rejected_by_check(self.wf, bad))


if __name__ == "__main__":
    unittest.main(verbosity=2)
