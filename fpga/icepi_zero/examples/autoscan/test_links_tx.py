"""From fpga/icepi_zero/examples run python3 -m autoscan.test_links_tx."""
import unittest

from . import common, links_tx
from engine import Case, Trace, simulate


def _labels(w):
    return [k for k, proof in links_tx.scan(w) if proof]


def _dcc(packet):
    # Different preamble length, zero duration, idle polarity and data.
    bits = "1" * 18 + "".join(f"0{v:08b}" for v in packet) + "1"
    t = 52_214
    changes = [(0, 1), (t, 0)]
    for b in bits:
        half = 2920 if b == "1" else 5300
        changes.extend([(t + half, 1), (t + 2 * half, 0)])
        t += 2 * half
    return common.Wave(1, tuple(changes))


def _cec(packet, acks, early_end=False):
    changes = [(0, 1), (290_000, 0), (475_000, 1)]
    edge = 515_000
    for j, (value, ack) in enumerate(zip(packet, acks, strict=True)):
        eom = int(j == len(packet) - 1 or early_end)
        for bit in f"{value:08b}{eom}{ack}":
            changes.extend([(edge, 0), (edge + (30_000 if bit == "1" else 75_000), 1)])
            edge += 120_000
    return common.Wave(1, tuple(changes))


class LinksTests(unittest.TestCase):
    def test_assembled_programs(self):
        programs = list(links_tx.programs())
        self.assertEqual({k for k, *_ in programs}, {"dcc", "cec"})
        for key, words, cycles, source in programs:
            with self.subTest(key=key):
                self.assertLessEqual(len(words), 256)
                self.assertEqual(links_tx.asm.assemble_text(source).words, words)
                trace = simulate(words, Case(cycles, None))
                links_tx.check(key, trace)
                wire = common.project(links_tx.PINS[key], trace.events, {})
                for scale in (0.98, 1, 1.02):
                    events = tuple((round(t * scale) + 18_431 if t else 0, v) for t, v in wire.events)
                    self.assertEqual(_labels(common.Wave(1, events)), [key])
                # Flips on data, direction and unrelated wires must fail the
                # transmitter check independently of the projected decoder.
                for index in (1, len(trace.events)//2, len(trace.events)-1):
                    for column in (1, 2, 3):
                        for bit in range(8):
                            bad = trace.events.copy()
                            entry = list(bad[index])
                            entry[column] ^= 1 << bit
                            bad[index] = tuple(entry)
                            with self.assertRaises(AssertionError):
                                links_tx.check(key, Trace(bad))

    def test_dcc_other_payload(self):
        self.assertEqual(_labels(_dcc([3, 0x60, 0x63])), ["dcc"])
        self.assertEqual(_labels(_dcc([3, 0x60, 0x62])), [])
        self.assertEqual(_labels(_dcc([3, 0x3F, 0x80, 0xBC])), ["dcc"])
        wire = _dcc([3, 0x60, 0x63])
        # Keep the preamble duration but destroy half-cell symmetry.
        bad = list(wire.events)
        bad[2] = (bad[2][0] + 800, bad[2][1])
        self.assertEqual(_labels(common.Wave(1, tuple(bad))), [])

    def test_cec_other_payload(self):
        # Header-only polling, directed command, and longer broadcast.
        self.assertEqual(_labels(_cec([0x44], [1])), ["cec"])
        self.assertEqual(_labels(_cec([0x40, 0x9F], [0, 0])), ["cec"])
        self.assertEqual(_labels(_cec([0x4F, 0x82, 0x10, 0], [1]*4)), ["cec"])
        self.assertEqual(_labels(_cec([0x40, 0x9F], [1, 0])), [])
        self.assertEqual(_labels(_cec([0x4F, 0x85], [0, 1])), [])
        self.assertEqual(_labels(_cec([0x40, 0x9F], [0, 0], early_end=True)), [])
        wire = _cec([0x44], [1])
        bad = list(wire.events)
        bad[2] = (430_000, 1)
        self.assertEqual(_labels(common.Wave(1, tuple(bad))), [])


if __name__ == "__main__":
    unittest.main()
