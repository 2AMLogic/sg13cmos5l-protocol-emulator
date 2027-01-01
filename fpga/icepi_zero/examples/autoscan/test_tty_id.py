"""Run python3 -m autoscan.test_tty_id to test the same image on all inputs."""
import unittest

from . import common, tty, tty_id
from engine import Case, simulate


def _frame(kind, character, *, flip_parity=False, short_stop=False, scale=1):
    """Independent start, payload and stop synthesis on the sole input line."""
    ascii_frame = kind == "ascii110"
    bit = scale * {"ascii110": 50e6 / 110, "ita2": 1.1e6, "rtty": 0.5e6}[kind]
    count = 7 if ascii_frame else 5
    data = [(character >> i) & 1 for i in range(count)]
    cells = [0] + data
    if ascii_frame:
        cells += [sum(data) % 2 ^ flip_parity, 1, int(not short_stop)]
    else:
        cells.append(1)
    marks = list(enumerate(cells))
    if not ascii_frame:
        start = 7 if short_stop else 7.5
        marks.extend([(start, 0), (start+1, 1)])
    # Exercise unconnected channels so only UIO0 can affect the result.
    inputs = {1: (255, 255)}
    for j, (t, level) in enumerate(marks):
        inputs[123_767 + round(bit * t)] = (j, ((j * 14) & 254) | level)
    return Case(123_767 + round(bit * (11 if ascii_frame else 9)), None, inputs)


class TeleprinterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image, _ = tty_id.program()

    def expect(self, case, key=None, code=None):
        trace = simulate(self.image, case)
        self.assertEqual(tty_id.verdict(trace), (key, code))
        self.assertTrue(all(io == oe == 0 for _, _, io, oe in trace.events))
        if key is None:
            self.assertEqual(trace.events, [(0, 0, 0, 0)])

    def test_original_transmissions(self):
        key, words, cycles, _ = next(tty.programs())
        trace = simulate(words, Case(cycles, None))
        ascii_wave = common.project("o0", trace.events, {})
        source = dict(common.examples({"ita2": "o0", "rtty": "o0"}))
        source[key] = ascii_wave
        for name, expected in (("ita2", 3), ("rtty", 19), ("ascii110", ord("2"))):
            wire = source[name]
            inputs = {1: (0, 1)}
            inputs.update({t + 500: (0, v) for t, v in wire.events})
            self.expect(Case(wire.events[-1][0] + 2_000_000, None, inputs), name, expected)

    def test_variable_leading_zeros_and_data(self):
        # Every possible first-high position of a valid frame, including
        # all-zero codes that first go high at the stop interval.
        for key in ("ita2", "rtty", "ascii110"):
            bits = 7 if key == "ascii110" else 5
            for value in [0, (1 << bits) - 1, *[1 << j for j in range(bits)]]:
                with self.subTest(key=key, code=value):
                    self.expect(_frame(key, value), key, value)

    def test_rate_and_phase(self):
        for key in ("ascii110", "rtty", "ita2"):
            for scale in (0.992, 1.008):
                self.expect(_frame(key, 0x1A, scale=scale), key, 0x1A)

    def test_bad_frames_stay_quiet(self):
        self.expect(Case(600_000, None, {1: (0, 1)}))
        self.expect(Case(600_000, None, {1: (0, 0)}))
        for value in (0, 0x29, 0x7F):
            self.expect(_frame("ascii110", value, flip_parity=True))
        for key in ("ascii110", "rtty", "ita2"):
            self.expect(_frame(key, 0x13, short_stop=True))


if __name__ == "__main__":
    unittest.main()
