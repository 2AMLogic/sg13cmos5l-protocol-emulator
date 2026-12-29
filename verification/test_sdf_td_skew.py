"""Unit tests for `sdf_td_skew` (issue #877): bit-0 changes out of the
monitor's whole-port events, TD+/TD- pairing per launching clk edge, grid
error, and the measurement doc's findings."""

import unittest

from sdf_td_skew import EDGE_TOLERANCE_PS, bit_changes, grid_error, pair_td, td_measurement

PERIOD = 16_666
CORNER = "nom_typ_1p20V_25C"
BOUND = 4_310


def ev(t, pin, value, edge):
    return {"pin": pin, "t_ps": t, "value": value, "edge_ps": edge}


START = 1_000_000


def burst(skew=300, step=PERIOD * 3, late_from=None):
    """A burst on the clock grid: uio_oe[0] enabled, then TD- alone at START
    (the burst opens on one line), seven paired transitions one clk edge
    launched (TD+ at START + h*step + 1_500, TD- `skew` ps later, TD+
    alternating from 1), then TD+ alone at the close -- the shape of the real frame, which opens on one
    line and closes on the other. `late_from`: a half-bit index from which
    TD- moves one clk edge later than TD+."""
    # the opening TD- carries the same 1_800 ps pin delay as its later edges
    events = [ev(START - 10_000, "uio_oe", "00000001", 0),
              ev(START + 1_800, "uio_out", "00000001", 1)]
    for h in range(1, 8):
        level = "1" if h % 2 else "0"
        t_p = START + h * step + 1_500
        t_n, n_edge = t_p + skew, 10 + h
        if late_from is not None and h >= late_from:
            t_n, n_edge = t_n + PERIOD, n_edge + 100
        events += [ev(t_p, "uo_out", "0000000" + level, 10 + h),
                   ev(t_n, "uio_out", "0000000" + str(1 - int(level)), n_edge)]
    events.append(ev(START + 8 * step + 1_500, "uo_out", "00000000", 20))
    return events


def measure(events, **overrides):
    kwargs = dict(clock_period_ps=PERIOD, cycles_per_half_bit=3, corner=CORNER,
                  sta_bound_ps=BOUND, sta_record="rec.md")
    kwargs.update(overrides)
    return td_measurement(events, **kwargs)


class BitChangesTests(unittest.TestCase):
    def test_bit0_changes_only(self):
        events = [ev(100, "uo_out", "00000000", 1), ev(200, "uo_out", "00000001", 2),
                  ev(300, "uo_out", "00001001", 3), ev(400, "uo_out", "00000000", 4)]
        self.assertEqual(bit_changes(events, "uo_out"),
                         [(100, 0, 1), (200, 1, 2), (400, 0, 4)])

    def test_other_pins_ignored_and_unknown_level_named(self):
        self.assertEqual(bit_changes([ev(5, "uio_out", "1", 1)], "uo_out"), [])
        with self.assertRaisesRegex(ValueError, "uo_out\\[0\\] is 'x' at 7 ps"):
            bit_changes([ev(7, "uo_out", "0000000x", 1)], "uo_out")


class PairTests(unittest.TestCase):
    def test_pairs_by_launching_edge_and_measures_skew(self):
        pairs, unpaired, p, n = pair_td(burst(skew=300))
        self.assertEqual([pair["skew_ps"] for pair in pairs], [300] * 7)
        self.assertEqual(pairs[0], {"edge_ps": 11, "t_p_ps": START + PERIOD * 3 + 1_500,
                                    "t_n_ps": START + PERIOD * 3 + 1_800, "skew_ps": 300})
        # one line alone only where the burst opens (TD-) and closes (TD+)
        self.assertEqual([(u["pin"], u["edge_ps"]) for u in unpaired],
                         [("uio_out", 1), ("uo_out", 20)])
        self.assertEqual((len(p), len(n)), (8, 8))

    def test_a_td_moved_one_edge_later_is_unpaired(self):
        pairs, unpaired, _p, _n = pair_td(burst(late_from=5))
        self.assertEqual(len(pairs), 4)
        self.assertEqual(len(unpaired), 2 * 3 + 2)


class GridErrorTests(unittest.TestCase):
    def test_anchor_is_zero_and_each_time_rounds_to_its_nearest_grid_point(self):
        self.assertEqual(grid_error([1_000, 51_000, 102_300, 98_900], 1_000, 50_000),
                         [0, 0, 1_300, 2_100])


class MeasurementTests(unittest.TestCase):
    def test_a_conforming_burst(self):
        doc = measure(burst(skew=300))
        self.assertEqual(doc["failures"], [])
        self.assertEqual(doc["max_skew_ps"], 300)
        self.assertTrue(doc["within_sta_bound"])
        self.assertEqual(doc["corner"], CORNER)
        self.assertEqual(doc["sta_bound_ps"], BOUND)
        self.assertEqual(len(doc["pairs"]), 7)
        # on the bench-clock grid nothing remains; against the 50 ns grid the
        # 3 x 16,666 ps half-bit is 2 ps short, so 2 ps per half-bit accumulates
        self.assertEqual(doc["edge_error_clock_ps"], {"td_p": 0, "td_n": 0})
        self.assertEqual(doc["edge_error_50ns_ps"], {"td_p": 14, "td_n": 14})

    def test_skew_above_the_sta_bound_is_recorded_not_passed(self):
        doc = measure(burst(skew=5_000))
        self.assertFalse(doc["within_sta_bound"])
        self.assertEqual(doc["max_skew_ps"], 5_000)
        self.assertEqual(doc["failures"], [])  # a finding for the caller to name

    def test_edge_error_beyond_the_receivers_tolerance_is_a_failure(self):
        # a half-bit step 1 ns short of the clock's: 7 ns off a line's own grid by the close
        events = burst(skew=0, step=49_000)
        doc = measure(events)
        self.assertTrue(any("exceeds the receiver's" in f for f in doc["failures"]))
        self.assertGreater(max(doc["edge_error_50ns_ps"].values()), EDGE_TOLERANCE_PS)

    def test_one_line_alone_inside_the_burst_is_a_failure(self):
        doc = measure(burst(late_from=5))
        self.assertTrue(any("inside the burst moved one line alone" in f for f in doc["failures"]))

    def test_oe_must_be_driven_across_the_burst(self):
        events = [e for e in burst() if e["pin"] != "uio_oe"]
        doc = measure(events)
        self.assertTrue(any("uio_oe[0] is not driven" in f for f in doc["failures"]))
        doc = measure(burst() + [ev(START + 3 * PERIOD * 3, "uio_oe", "00000000", 30)])
        self.assertTrue(any("uio_oe[0] changed" in f for f in doc["failures"]))

    def test_no_bound_named_claims_nothing(self):
        doc = measure(burst(), corner="nom_other_1p00V_0C", sta_bound_ps=None)
        self.assertIsNone(doc["within_sta_bound"])
        self.assertEqual(doc["failures"], [])

    def test_no_pair_at_all(self):
        doc = measure([ev(1_000, "uio_oe", "00000001", 0)])
        self.assertEqual(doc["max_skew_ps"], None)
        self.assertIsNone(doc["within_sta_bound"])
        self.assertTrue(any("no clk edge launched" in f for f in doc["failures"]))


if __name__ == "__main__":
    unittest.main()
