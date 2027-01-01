"""Run python3 -m autoscan.test_ring_tx from fpga/icepi_zero/examples."""
import unittest

from . import common, ring_tx
from engine import Case, Trace, simulate


def _wire(access=0, *, initial=0, start=0x2CBF, end=0x249F, scale=1, offset=7):
    # Independent transition masks: each adjacent pair describes whether
    # to reverse polarity at the start and at the midpoint respectively.
    # 0x5555 gives all-one fill. Its first edge is a midpoint, unlike the
    # all-zero fill used by the diagnostic transmitter.
    ac = sum((1 if access >> i & 1 else 3) << (2*i) for i in range(8))
    stream = "".join(f"{x:016b}" for x in (0x5555, start, ac, end, 0xFFFF))
    changes = [(0, initial)]
    for i, reverse in enumerate(stream):
        if reverse == "1":
            initial ^= 1
            changes.append((offset + round(scale*i*6.25), initial))
    return common.Wave(1, tuple(changes))


class TokenTests(unittest.TestCase):
    def test_core(self):
        (key, words, clocks, source), = ring_tx.programs()
        self.assertEqual(key, "token")
        self.assertLessEqual(len(words), 256)
        self.assertEqual(ring_tx.asm.assemble_text(source).words, words)
        trace = simulate(words, Case(clocks, None))
        ring_tx.check(key, trace)
        wire = common.project(ring_tx.PINS[key], trace.events, {})
        self.assertEqual([k for k, _ in ring_tx.scan(wire)], ["token"])
        # Edge presence in each ideal slot is independent of signal polarity.
        mask = sum(1 << (111 - round((t-3) / 6.25)) for t in wire.edges())
        self.assertEqual(mask, 0xFFFFFFFF_2CBF_FFFF_249F_FFFFFFFF)
        self.assertEqual(set(t for t in wire.runs() if t < 10), {6, 7})
        for i in range(1, len(trace.events)):
            with self.assertRaises(AssertionError):
                ring_tx.check(key, Trace(trace.events[:i] + trace.events[i+1:]))
        for col in (1, 2, 3):
            for bit in range(8):
                damaged = trace.events.copy()
                row = list(damaged[len(damaged)//2])
                row[col] ^= 1 << bit
                damaged[len(damaged)//2] = tuple(row)
                with self.assertRaises(AssertionError):
                    ring_tx.check(key, Trace(damaged))

    def test_variable_fields_and_phase(self):
        # A circulating token can accumulate a reservation or a monitor bit.
        for access in (0, 0x23, 0xA7, 0xC9):
            for scale in (0.98, 1, 1.02):
                for polarity in (0, 1):
                    wire = _wire(access, initial=polarity, scale=scale, offset=127_575)
                    (key, proof), = ring_tx.scan(wire)
                    self.assertEqual(key, "token")
                    self.assertIn(f"priority {access >> 5}", proof)
                    self.assertIn(f"M={access >> 3 & 1}", proof)
                    self.assertIn(f"reservation {access & 7}", proof)

    def test_reject_frame_and_bad_delimiters(self):
        for wire in (_wire(0x10), _wire(start=0xACBF), _wire(end=0x049F),
                     _wire(end=0x249D), _wire(scale=1.25)):
            self.assertEqual(list(ring_tx.scan(wire)), [])
        noisy = list(_wire().events)
        noisy.insert(10, (noisy[9][0] + 1, noisy[10][1]))
        noisy.insert(11, (noisy[9][0] + 2, noisy[9][1]))
        self.assertEqual(list(ring_tx.scan(common.Wave(1, tuple(noisy)))), [])


if __name__ == "__main__":
    unittest.main()
