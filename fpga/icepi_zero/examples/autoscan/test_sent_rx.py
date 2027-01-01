"""Run from the examples directory with python3 -m autoscan.test_sent_rx."""
from dataclasses import replace
from pathlib import Path
from random import Random
import shutil
from tempfile import TemporaryDirectory
import unittest

from .common import examples
from .sent_rx import check, decode, program
from .sources import inventory  # install the same import paths as the board runner
from engine import Case, Trace, simulate  # noqa: E402


def _frame(data, tick=150, status=0, *, corrupt=0, sync=56, lead=600, noise=0):
    """Independent falling-edge stimulus with variable pulse widths and phase."""
    rng = Random(1501)
    checkword = 5
    for nibble in (*data, 0):
        for _ in range(4):
            checkword = (checkword << 1) ^ (0x1d if checkword & 8 else 0)
        checkword ^= nibble
    checkword ^= corrupt
    state = {0: (0, 255)}
    cursor = lead
    for interval in (sync, 12+status, *(12+x for x in data), 12+checkword, 56):
        # Unrelated high bits on UIO stress the receiver's input mask.
        state[round(cursor) + rng.randint(-noise, noise)] = (0, rng.randrange(128)*2)
        state[round(cursor+tick*5) + rng.randint(-noise, noise)] = (0, rng.randrange(128)*2+1)
        cursor += tick * interval
    case = Case(max(state)+2000, None, state)
    return case, dict(status=status, data=list(data), crc=checkword, crc_ok=not corrupt)


def _original():
    _, wire = next(examples({"sent": "o0"}))
    inputs = {t+500: (0, level) for t, level in wire.events}
    inputs[0] = (0, 1)
    return Case(max(inputs)+2000, check, inputs)


class TestSentReceiver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.words, _ = program()

    def test_archived_transmitter(self):
        result = check(simulate(self.words, _original()))
        self.assertEqual(result["data"], [7, 4, 8, 7, 4, 8])

    def test_reprogrammed_transmitter(self):
        # Exercise the existing sender with a different message end to end.
        import interfaces
        example = inventory()[0]["sent"]
        data = [15, 0, 0, 8, 12, 1]
        example = replace(example, program=interfaces.sent(data))
        tx = simulate(example.words(), Case(60000, None))
        rx = simulate(self.words, Case(60000, None, {t: (0, v) for t, v, _, _ in tx.events}))
        result = decode(rx)
        self.assertTrue(result["crc_ok"])
        self.assertEqual(result["data"], data)

    def test_calibration_and_clock_wrap(self):
        for tick, status, payload in ((135, 3, [15]*6), (147, 0, [0]*6), (150.4, 15, [1, 7, 2, 8, 3, 9]),
                                      (153, 9, [9, 13, 0, 14, 15, 11]), (165, 1, [0, 4, 5, 6, 10, 12])):
            with self.subTest(tick=tick):
                case, expected = _frame(payload, tick, status, lead=52000 if tick == 153 else 479, noise=4)
                self.assertEqual(decode(simulate(self.words, case)), expected)

    def test_wire_crc_and_host_crosscheck(self):
        case, expected = _frame([15, 1, 9, 2, 0, 5], status=11, corrupt=4)
        trace = simulate(self.words, case)
        self.assertEqual(trace.events[-1][1], 2)
        self.assertEqual(decode(trace), expected)
        end = trace.events[-1][0]
        with self.assertRaises(ValueError):
            decode(Trace(trace.events[:-1] + [(end, 1, 0, 0)]))
        with self.assertRaises(ValueError):
            decode(Trace(trace.events[:-1] + [(end, 2, 0, 1)]))

    def test_bad_sync_range_and_timeout(self):
        for options in ({"sync": 40}, {"sync": 64}, {"status": 16}, {"status": -1}):
            with self.subTest(options=options):
                case, _ = _frame([1]*6, **options)
                self.assertEqual(simulate(self.words, case).events[-1][1:], (3, 0, 0))
        case = Case(16000, None, {0: (0, 1), 500: (0, 0), 1250: (0, 1)})
        self.assertEqual(simulate(self.words, case).events[-1][1:], (3, 0, 0))

    @unittest.skipUnless(shutil.which("verilator"), "optional full RTL check")
    def test_bridge_load_on_rtl(self):
        import rtl
        with TemporaryDirectory() as tmp:
            chip = rtl.build(Path(tmp))
            check(rtl.run(chip, self.words, _original(), icp2=True))
            for bad in (0, 1):
                case, expected = _frame([0, 1, 8, 11, 12, 15], 147, 7, corrupt=bad, noise=5)
                self.assertEqual(decode(rtl.run(chip, self.words, case, icp2=True)), expected)


if __name__ == "__main__":
    unittest.main()
