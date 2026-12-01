"""Unit tests for `sdf_rx_samples` (issue #655)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sdf_rx_samples import (  # noqa: E402
    assign_rises,
    mark_rises,
    measure_frame,
    received_byte,
    stop_read_high,
)

CLOCK = 20_000
PERIOD = 1_000_000  # 50 cycles/bit at 20 ns
T_START = 1_000_003
POLL_OFFSET = 20_000  # one cycle of start-detect granularity
PIN_DELAY = 950


class Frame:
    def __init__(self, label="nominal", data=0x5A, scale=1.0):
        self.label, self.data, self.scale = label, data, scale


def sample_edges(count=9, first=T_START + 1_500_000 + POLL_OFFSET, period=PERIOD):
    return [first + k * period for k in range(count)]


def rises_from(edges, delays=None, previous=0, edge_offset=CLOCK):
    delays = delays or [PIN_DELAY] * len(edges)
    return [(e + edge_offset + d, e + edge_offset, previous) for e, d in zip(edges, delays)]


def ev(t, value, pin="uio_out", edge=None):
    return {"pin": pin, "t_ps": t, "value": value, "edge_ps": edge}


class MarkRisesTests(unittest.TestCase):
    def test_keeps_bit1_rises_with_their_launching_edge(self):
        events = [ev(100, "00000010", edge=80), ev(300, "00000000", edge=280),
                  ev(500, "00000010", edge=480), ev(700, "00000100", edge=680)]
        self.assertEqual(mark_rises(events, "00000000"),
                         [(100, 80, 0), (500, 480, 0)])

    def test_other_output_and_level_holds_are_not_marks(self):
        events = [ev(10, "00000001", pin="uo_out", edge=0), ev(100, "00000010", edge=80),
                  ev(120, "00000011", edge=100), ev(200, "00000011", edge=180)]
        self.assertEqual(mark_rises(events, "00000000"), [(100, 80, 0)])

    def test_rise_from_unknown_keeps_the_previous_level(self):
        events = [ev(50, "xxxx"), ev(100, "00000010", edge=80)]
        self.assertEqual(mark_rises(events, "00000000"), [(100, 80, "x")])

    def test_initial_high_is_not_risen_from(self):
        self.assertEqual(mark_rises([ev(100, "00000011", edge=80)], "00000010"), [])

    def test_assign_splits_by_window(self):
        rises = rises_from(sample_edges() + sample_edges(first=50_000_003))
        windows = [(0, 20_000_000), (49_000_000, 60_000_000)]
        first, second = assign_rises(rises, windows)
        self.assertEqual(len(first), 9)
        self.assertEqual(len(second), 9)
        self.assertEqual(first[0][1], T_START + 1_540_000)  # the mark's launching edge


class MeasureFrameTests(unittest.TestCase):
    def test_nominal_sender_is_on_the_sender_grid_with_a_constant_poll_offset(self):
        frame = measure_frame(Frame(), T_START, rises_from(sample_edges()), CLOCK, PERIOD)
        self.assertEqual(frame["failures"], [])
        self.assertEqual(frame["sender_bit_period_ps"], PERIOD)
        self.assertEqual(len(frame["samples"]), 9)
        for k, sample in enumerate(frame["samples"]):
            self.assertEqual(sample["sample_ps"], T_START + 1_520_000 + k * PERIOD)
            self.assertEqual(sample["mark_ps"], sample["sample_ps"] + CLOCK + PIN_DELAY)
            self.assertEqual(sample["mark_delay_ps"], PIN_DELAY)
            self.assertAlmostEqual(sample["position_bits"], k + 1.52)
            self.assertAlmostEqual(sample["centre_offset_pct"], 2.0)
            self.assertTrue(sample["inside_bit"])
        self.assertEqual(frame["first_sample_offset_pct"], 2.0)
        self.assertEqual(frame["drift_ps"], 0)
        self.assertEqual(frame["drift_pct"], 0)
        self.assertEqual(frame["schedule_drift_ps"], 0)
        self.assertEqual(frame["mark_spacing_ps"], [PERIOD] * 8)
        self.assertTrue(frame["within_bound"])

    def test_stretched_sender_fails_the_row10_bound_though_every_sample_is_in_its_bit(self):
        frame = measure_frame(Frame("control", scale=1.025), T_START,
                              rises_from(sample_edges()), CLOCK, PERIOD)
        self.assertEqual(frame["failures"], [])
        self.assertTrue(all(s["inside_bit"] for s in frame["samples"]))
        self.assertEqual(frame["drift_ps"], -200_000)
        self.assertAlmostEqual(frame["drift_pct"], 100 * 200_000 / 1_025_000)
        self.assertAlmostEqual(frame["drift_pct"], 19.5122, places=3)
        self.assertAlmostEqual(frame["schedule_drift_pct"], 19.5122, places=3)
        self.assertFalse(frame["within_bound"])

    def test_pin_quantization_is_measured_from_the_pin_timestamps(self):
        delays = [PIN_DELAY] * 8 + [PIN_DELAY + 10]
        frame = measure_frame(Frame(), T_START, rises_from(sample_edges(), delays), CLOCK, PERIOD)
        self.assertEqual(frame["drift_ps"], 10)
        self.assertEqual(frame["drift_pct"], 0.001)
        self.assertEqual(frame["schedule_drift_ps"], 0)
        self.assertTrue(frame["within_bound"])

    def test_a_half_bit_excursion_is_retained_and_over_the_bound(self):
        edges = sample_edges()
        edges[-1] += PERIOD // 2
        frame = measure_frame(Frame(), T_START, rises_from(edges), CLOCK, PERIOD)
        self.assertFalse(frame["samples"][-1]["inside_bit"])
        self.assertEqual(frame["drift_ps"], PERIOD // 2)
        self.assertEqual(frame["drift_pct"], 50)
        self.assertFalse(frame["within_bound"])

    def test_missing_sample_mark_is_a_failure(self):
        frame = measure_frame(Frame(), T_START, rises_from(sample_edges()[:8]), CLOCK, PERIOD)
        self.assertEqual(frame["failures"], ["8 sample marks, expected 9"])
        self.assertIsNone(frame["drift_pct"])

    def test_mark_risen_from_unknown_or_without_a_clock_edge_fails(self):
        rises = rises_from(sample_edges())
        rises[2] = (rises[2][0], None, 0)
        rises[4] = (rises[4][0], rises[4][1], "x")
        frame = measure_frame(Frame(), T_START, rises, CLOCK, PERIOD)
        self.assertIn("sample 2: no clk edge observed before its mark", " ".join(frame["failures"]))
        self.assertIn("sample 4: the mark rose from 'x', not 0", " ".join(frame["failures"]))
        self.assertEqual(len(frame["samples"]), 8)

    def test_slow_rate_scales_the_figures(self):
        period = 5_208 * CLOCK
        frame = measure_frame(Frame(), T_START, rises_from(sample_edges(period=period)),
                              CLOCK, period)
        self.assertEqual(frame["drift_pct"], 0)
        self.assertEqual(frame["mark_spacing_ps"], [period] * 8)


class PinReadbackTests(unittest.TestCase):
    def test_received_byte_is_the_settled_uo_out_between_the_last_two_marks(self):
        events = [ev(1_000, "01011010", pin="uo_out"), ev(9_000, "10100101", pin="uo_out")]
        self.assertEqual(received_byte(events, 0, 5_000), 0x5A)
        self.assertEqual(received_byte(events, 5_000, 10_000), 0xA5)
        self.assertIsNone(received_byte(events, 0, 500))
        self.assertIsNone(received_byte([ev(1_000, "xxxxxxxx", pin="uo_out")], 0, 5_000))

    def test_received_byte_reads_the_settled_value_when_bits_arrive_in_two_steps(self):
        # 0x5A = 0101 1010: the faster bits land first, the slower 10 ps later.
        events = [ev(61_000, "00010000", pin="uo_out"), ev(61_010, "01011010", pin="uo_out")]
        self.assertEqual(received_byte(events, 0, 120_000), 0x5A)

    def test_stop_read_high_reads_the_framing_flag_off_the_settled_mark_clear(self):
        clean = [ev(1_000, "00000010"), ev(61_000, "00000000")]
        bad = [ev(1_000, "00000010"), ev(61_000, "00000000"), ev(61_010, "00000100")]
        self.assertIs(stop_read_high(clean, 1_000, CLOCK), True)
        self.assertIs(stop_read_high(bad, 1_000, CLOCK), False)
        self.assertIsNone(stop_read_high([ev(1_000, "00000010")], 1_000, CLOCK))


if __name__ == "__main__":
    unittest.main()
