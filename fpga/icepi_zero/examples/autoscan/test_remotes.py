"""Independent digital-only vectors for the two receive profiles."""
from random import Random
import unittest

from .common import Wave, examples
from .detect import PINS
from .observe import pages
from .remotes import fixtures, scan
from .sources import generated


def _tv(word, size, repeat=1, *, change=False, period=45000):
    # Active-high envelope, opposite to the recorded bench's demodulator.
    events = [(0, 0)]
    for i in range(repeat):
        t = 781 + i*period
        events.extend(((50*t, 1), (50*(t+2400), 0)))
        t += 3000
        bits = word ^ int(change and i == repeat-1)
        for _ in range(size):
            events.append((50*t, 1))
            t += 1200 if bits & 1 else 600
            events.append((50*t, 0))
            t += 600
            bits >>= 1
    return Wave(1, tuple(events))


def _pair(widths, half, mismatch=False, gap=24):
    # Pulse widths in half cycles. The second block follows the pilot.
    events = [(0, 1)]
    for j in range(2):
        t = 23571 + j*(72+gap)*half*2
        for i, width in enumerate(widths):
            if mismatch and j and i == 1:
                width = 8-width
            events.extend(((t, 0), (t+half*width, 1)))
            t += 8*half
    return Wave(1, tuple(events))


def _jitter(w, rng, drift, error):
    return Wave(w.n, tuple((round(t*drift)+rng.randint(-error, error)+1013 if t else 0, level)
                           for t, level in w.events))


class RemoteTests(unittest.TestCase):
    def test_bench_inputs(self):
        observed = dict(fixtures())
        self.assertEqual(set(observed), {"sirc", "trinary"})
        for key, w in observed.items():
            self.assertEqual(w.n, 1)
            self.assertLessEqual(len(w.events)-1, 900)
            self.assertEqual(len(list(pages(w))), 1)
            self.assertEqual(list(dict(scan(w))), [key])
        self.assertIn("Command 19, device 1", dict(scan(observed["sirc"]))["sirc"])

    def test_tv_fields(self):
        rng = Random(4213)
        for size in (12, 15, 20):
            for repeat in (1, 3):
                for word in (0, (1 << size)-1, *(rng.getrandbits(size) for _ in range(8))):
                    w = _tv(word, size, repeat)
                    w = _jitter(w, rng, rng.uniform(.97, 1.03), 1100)
                    answer = dict(scan(w))
                    self.assertEqual(list(answer), ["sirc"])
                    self.assertIn(f"SIRC-{size}", answer["sirc"])
                    mask = 255 if size == 15 else 31
                    self.assertIn(f"Command {word % 128}, device {(word // 128) & mask}", answer["sirc"])
                    if size == 20:
                        self.assertIn(f"extension {word // 4096}", answer["sirc"])

    def test_tv_rejects_bad_repetitions_and_timing(self):
        self.assertEqual(list(scan(_tv(217, 15, 3, change=True))), [])
        self.assertEqual(list(scan(_tv(217, 12, 3, period=54000))), [])
        self.assertEqual(list(scan(_tv(217, 16))), [])
        w = _tv(3, 20)
        self.assertEqual(list(scan(Wave(1, w.events[:-1]))), [])
        # Damage one mark on an otherwise legal frame.
        events = list(w.events)
        events[6] = (events[6][0]+16000, 0)
        self.assertEqual(list(scan(Wave(1, tuple(events)))), [])

    def test_variable_trits_and_rates(self):
        rng = Random(6026)
        for half in (500, 1120, 1540, 3500):
            for _ in range(12):
                widths = [v for _ in range(9) for v in rng.choice(((7, 7), (7, 1), (1, 1)))]
                wire = _jitter(_pair(widths, half), rng, rng.uniform(.97, 1.03), half//15)
                self.assertEqual(list(dict(scan(wire))), ["trinary"])

    def test_bad_pairs(self):
        pulses = [7, 7, 1, 1, 7, 1]*3
        for wire in (_pair(pulses, 800, mismatch=True), _pair(pulses, 800, gap=15),
                     _pair([1, 7]*9, 800), _pair([1, 1]*8, 800)):
            self.assertEqual(list(scan(wire)), [])

    def test_other_protocols(self):
        for name, w in examples(PINS):
            self.assertEqual(list(scan(w)), [], name)
        for name, w in generated():
            self.assertEqual(list(scan(w)), [], name)
        self.assertEqual(list(scan(Wave(1, ((0, 1),)))), [])
        self.assertEqual(list(scan(Wave(1, ((0, 0), (3, 1), (4, 0))))), [])


if __name__ == "__main__":
    unittest.main()
