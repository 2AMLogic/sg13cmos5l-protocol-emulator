"""Simulator-free checks against hand-written MSB-first bus symbols and
controller / backward-frame timing grading."""
from math import ceil, floor
import unittest

from reference_models.dali import (
    BACKWARD_DELAY_MAX_CYCLES,
    BACKWARD_DELAY_MIN_CYCLES,
    QUERY_ACTUAL_LEVEL_OPCODE,
    TE,
    TE_MAX,
    TE_MIN,
    cells,
    decode_backward,
    decode_forward,
    encode_command,
    encode_direct_arc,
    forward_run,
    forward_waveform,
    grade_backward_edges,
)


def _edges_from_cells(cell_levels, half, start_cycle):
    edges = []
    cur_lvl = 1
    t = start_cycle
    for lvl in cell_levels:
        if lvl != cur_lvl:
            edges.append((t, lvl))
            cur_lvl = lvl
        t += half
    return edges, t


class DaliModelTest(unittest.TestCase):
    def test_backward_81(self):
        self.assertEqual(cells(0x81, 8), [0, 1, 0, 1] + [1, 0] * 6 + [0, 1] + [1] * 4)

    def test_forward_query(self):
        self.assertEqual(decode_forward([0, 1] + [1, 0] * 7 + [0, 1] * 2
                                        + [1, 0, 0, 1] + [1, 0] * 5), 0x01A0)

    def test_timing_and_biphase_errors(self):
        self.assertEqual(forward_run(20_833), 1)
        self.assertEqual(forward_run(41_667), 2)
        for bad in (18_939, 23_149, 30_000, 46_297):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                forward_run(bad)
        with self.assertRaises(ValueError):
            decode_forward([0, 1] + [1, 0] * 15 + [1, 1])

    def test_controller_encoders_and_forward_waveform_tolerance_edges(self):
        self.assertEqual(encode_direct_arc(0, 0x54), 0x0054)
        self.assertEqual(encode_direct_arc(5, 0xA7), (5 << 9) | 0xA7)
        self.assertEqual(encode_command(0, QUERY_ACTUAL_LEVEL_OPCODE), 0x01A0)
        with self.assertRaises(ValueError):
            encode_direct_arc(64, 0x10)
        with self.assertRaises(ValueError):
            encode_command(0, 0x100)
        with self.assertRaises(ValueError):
            forward_waveform(0x0054, ceil(TE_MIN) - 1)
        with self.assertRaises(ValueError):
            forward_waveform(0x0054, floor(TE_MAX) + 1)

        for te_cyc in (ceil(TE_MIN), round(TE), floor(TE_MAX)):
            for word in (0x0000, 0x0054, 0x00A7, 0x01A0):
                runs = forward_waveform(word, te_cyc)
                self.assertEqual(sum(d for _, d in runs), 38 * te_cyc)
                self.assertEqual(runs[0][0], 0)
                self.assertEqual(runs[-1][0], 1)
                # Stop condition at end: >= 4 * te_cyc if LSB=0, >= 5 * te_cyc if LSB=1
                min_tail = (5 if (word & 1) else 4) * te_cyc
                self.assertEqual(runs[-1][1], min_tail)

    def test_backward_decoder_and_edge_grader(self):
        eof = 100_000
        for val in (0x00, 0x1B, 0x54, 0xA7, 0xFE, 0xFF):
            self.assertEqual(decode_backward(cells(val, 8)[:18]), val)
            for delay in (BACKWARD_DELAY_MIN_CYCLES, round(11 * TE), BACKWARD_DELAY_MAX_CYCLES):
                for half in (ceil(TE_MIN), round(TE), floor(TE_MAX)):
                    edges, t_end = _edges_from_cells(cells(val, 8), half, eof + delay)
                    self.assertEqual(grade_backward_edges(edges, eof, t_end), val)

    def test_backward_edge_grader_rejects_violations(self):
        eof = 100_000
        # 1. Missing reply
        with self.assertRaisesRegex(ValueError, "missing backward frame"):
            grade_backward_edges([], eof, eof + 500_000)

        # 2. Early reply (< 7 Te) and late reply (> 22 Te)
        for bad_delay in (BACKWARD_DELAY_MIN_CYCLES - 1, BACKWARD_DELAY_MAX_CYCLES + 1):
            edges, t_end = _edges_from_cells(cells(0x54, 8), round(TE), eof + bad_delay)
            with self.assertRaisesRegex(ValueError, "7..22 Te"):
                grade_backward_edges(edges, eof, t_end)

        # 3. Short half-bit inside backward frame
        edges, t_end = _edges_from_cells(cells(0x54, 8), round(TE), eof + round(11 * TE))
        bad_edges = [(edges[0][0], 0), (edges[0][0] + 10_000, 1)] + edges[2:]
        with self.assertRaisesRegex(ValueError, "outside timing tolerance"):
            grade_backward_edges(bad_edges, eof, t_end)

        # 4. Stop-bit glitch before 4 * TE_MIN completes
        glitched = list(edges) + [(edges[-1][0] + 2 * round(TE), 0)]
        with self.assertRaisesRegex(ValueError, "spurious bus transition"):
            grade_backward_edges(glitched, eof, t_end)

        # 5. Truncated stop-bit high hold (both LSB=0 and LSB=1 cases)
        for val in (0x54, 0xA7):
            e2, _ = _edges_from_cells(cells(val, 8), ceil(TE_MIN), eof + round(11 * TE))
            short_end = e2[-1][0] + ceil((5 if (val & 1) else 4) * TE_MIN) - 1
            with self.assertRaisesRegex(ValueError, "stop high duration"):
                grade_backward_edges(e2, eof, short_end)


if __name__ == "__main__":
    unittest.main()
