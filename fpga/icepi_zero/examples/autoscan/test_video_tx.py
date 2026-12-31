"""Run python3 -m autoscan.test_video_tx from fpga/icepi_zero/examples."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from . import video_tx
from .common import Wave, project

sys.path.insert(0, str(video_tx.ROOT / "firmware/examples/protocols"))
import asm  # noqa: E402
from engine import Case, Trace, simulate  # noqa: E402


class VideoSync(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.images = list(video_tx.programs())
        cls.pins = {k: simulate(words, Case(cycles, None)) for k, words, cycles, _ in cls.images}

    def test_assembly_and_iss(self):
        self.assertEqual([key for key, *_ in self.images], ["cga", "ega", "vga"])
        for key, words, cycles, code in self.images:
            with self.subTest(key=key):
                self.assertEqual(asm.assemble_text(code).words, words)
                self.assertLessEqual(len(words), 256)
                trace = self.pins[key]
                self.assertLess(len(trace.events), 1900)
                video_tx.check(key, trace)
                w = project("o0 o1", trace.events, {})
                [(identified, facts)] = list(video_tx.scan(w))
                self.assertEqual(identified, key)
                self.assertIn("sync timing only", facts)

    def test_independent_timing_and_negatives(self):
        # Generate a continuous raster in ideal dot-clock units. Shift the
        # vertical phase and the trigger relative to the transmitter, and
        # quantize only after applying clock drift to the absolute time.
        for key, f, dots, width, lines, vwidth, idle in (
            ("cga", 14.31818, 912, 64, 262, 3, 0),
            ("ega", 16.257, 744, 64, 364, 3, 2),
            ("vga", 25.175, 800, 96, 525, 2, 3),
        ):
            def raster(scale=1, invert=0, dh=0, dv=0, dn=0, frames=2):
                changes = []
                for n in range(frames * (lines + dn)):
                    t = n * dots
                    changes.extend([(t + 202, 1), (t + 202 + width + dh, 1)])
                    if n % (lines + dn) in (37, 37 + vwidth + dv):
                        changes.append((t + 17, 2))
                level = idle ^ invert
                events = [(0, level)]
                for t, mask in sorted(changes):
                    level ^= mask
                    events.append((113 + round(t * 50 / f * scale), level))
                return Wave(2, tuple(events))

            with self.subTest(key=key):
                for scale in (0.98, 1, 1.02):
                    found = [k for k, info in video_tx.scan(raster(scale))]
                    self.assertEqual(found, [key])
                for damage in (dict(invert=1), dict(invert=2), dict(dh=15), dict(dv=-1),
                               dict(dn=1), dict(frames=1), dict(scale=1.10)):
                    self.assertEqual(list(video_tx.scan(raster(**damage))), [], damage)

    def test_corruptions(self):
        for key, trace in self.pins.items():
            with self.subTest(key=key):
                for bit in (0, 1):
                    for high in (0, 1):
                        broken = Trace([(t, (o & ~(1 << bit)) | (high << bit), io, oe)
                                        for t, o, io, oe in trace.events])
                        with self.assertRaises(AssertionError):
                            video_tx.check(key, broken)
                        self.assertEqual(list(video_tx.scan(project("o0 o1", broken.events, {}))), [])
                t, o, _, _ = trace.events[61]
                for row in ((t + 1, o, 0, 0), (t, o | 4, 0, 0), (t, o, 1, 0), (t, o, 0, 1)):
                    with self.assertRaises(AssertionError):
                        video_tx.check(key, Trace(trace.events[:61] + [row] + trace.events[62:]))
                self.assertEqual(list(video_tx.scan(project("o1 o0", trace.events, {}))), [])

    @unittest.skipUnless(shutil.which("verilator"), "requires Verilator")
    def test_serial_load_rtl(self):
        import rtl
        with tempfile.TemporaryDirectory() as tmp:
            binary = rtl.build(Path(tmp))
            for key, words, cycles, _ in self.images:
                pins = rtl.run(binary, words, Case(cycles, None), icp2=True)
                rtl.compare(self.pins[key], pins)
                video_tx.check(key, pins)


if __name__ == "__main__":
    unittest.main()
