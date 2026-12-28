"""Run with python3 fpga/icepi_zero/examples/test_flow_cases.py. No board needed."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flow_cases as flow
import asm
import capture_examples
from engine import Case, Trace, simulate


class FlowCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = list(flow.fixtures())
        cls.image = cls.fixtures[0][1]

    def test_single_image_and_stimulus_budget(self):
        program = asm.assemble_text((flow.ROOT / "firmware/asm/classify_rules.asm").read_text())
        self.assertEqual(self.image, [i.word for i in program.instructions])
        self.assertEqual({name for name, _, _ in self.fixtures}, set(flow.EXPECTED))
        for name, words, case in self.fixtures:
            with self.subTest(name=name):
                self.assertEqual(words, self.image)
                self.assertTrue(all(ui == 0 and not (io & 15) for ui, io in case.inputs.values()))
                self.assertLessEqual(len(capture_examples.stimulus(case, 0)), 16384)

    def test_firmware_selects_decoder_and_preserves_start(self):
        # Values are observed UO transitions, one cycle after mailbox commit.
        verdicts = {"uart": (36145, 2), "can": (5520, 4), "i2c": (5774, 5),
                    "spi": (2915, 6), "ws2812": (4447, 128)}
        for name, words, case in self.fixtures:
            with self.subTest(name=name):
                pins = simulate(words, case)
                case.check(pins)
                tick, answer, _, _ = pins.events[-1]
                self.assertEqual((tick, answer), verdicts[name])
                result = flow.replay(case, tick, answer)
                self.assertEqual(result["protocol"], name)
                self.assertEqual(result["payload"], flow.EXPECTED[name])
                records = [(t, io) for t, (_, io) in case.inputs.items()]
                prefix = sum(t <= tick for t, _ in records)
                self.assertEqual(result["buffered"], prefix)
                self.assertEqual(result["live"], len(records) - prefix)
                self.assertGreater(result["live"], 0)
                self.assertGreater(tick, result["first_edge"])
                self.assertEqual(list(flow.handoff(iter(records), tick, prefix)),
                                 [(i, t, v) for i, (t, v) in enumerate(records)])
                self.assertEqual(flow.replay(case, tick, answer, prefix)["payload"], flow.EXPECTED[name])
                with self.assertRaises(OverflowError):
                    flow.replay(case, tick, answer, prefix - 1)
                for bad in [(tick, answer, 0, 1), (tick, answer ^ 1, 0, 0), (tick + 1, answer, 0, 0)]:
                    with self.assertRaises(AssertionError):
                        case.check(Trace([(0, 0, 0, 0), bad]))

    def test_unknown_and_invalid_answers(self):
        idle = Case(185000, None, {1: (0, 0xF0)})
        self.assertEqual(simulate(self.image, idle).events, [(0, 0, 0, 0), (179484, 0xC0, 0, 0)])
        # The dispatcher must refuse even a known stimulus if no decoder was selected.
        case = self.fixtures[0][2]
        for answer in (0xC0, 0, 0x7E):
            with self.assertRaises(ValueError):
                flow.replay(case, 100, answer)

    def test_wrap_and_overflow_leave_unread_events_intact(self):
        ring = flow.EdgeBuffer(3)
        for index in range(3):
            ring.push(index + 1, index)
        with self.assertRaises(OverflowError):
            ring.push(4, 3)
        self.assertEqual(next(ring.drain()), (0, 1, 0))
        ring.push(4, 3)
        self.assertEqual(list(ring.drain()), [(1, 2, 1), (2, 3, 2), (3, 4, 3)])
        self.assertEqual(list(ring.drain()), [])
        for index in range(4, 40):
            ring.push(index + 1, index)
            self.assertEqual(list(ring.drain()), [(index, index + 1, index)])
        self.assertEqual(len(ring.slots), 3)
        with self.assertRaises(ValueError):
            ring.push(40, 0)
        with self.assertRaises(ValueError):
            flow.EdgeBuffer(0)

    def test_handoff_before_on_between_and_after_edges(self):
        data = [(1, 0xF0), (3, 0xE0), (5, 0xA0), (6, 0x80)]
        for tick in range(8):
            self.assertEqual(list(flow.handoff(iter(data), tick, 4)),
                             [(0, 1, 0xF0), (1, 3, 0xE0), (2, 5, 0xA0), (3, 6, 0x80)])
        with self.assertRaises(OverflowError):
            list(flow.handoff(iter(data), 5, 2))
        self.assertEqual(len(list(flow.handoff(iter(data), 4, 2))), 4)

    @unittest.skipUnless(shutil.which("verilator"), "requires Verilator")
    def test_serial_loaded_rtl(self):
        import rtl
        with tempfile.TemporaryDirectory() as tmp:
            binary = rtl.build(Path(tmp))
            for name, words, case in self.fixtures:
                with self.subTest(name=name):
                    case.check(rtl.run(binary, words, case, icp2=True))


if __name__ == "__main__":
    unittest.main()
