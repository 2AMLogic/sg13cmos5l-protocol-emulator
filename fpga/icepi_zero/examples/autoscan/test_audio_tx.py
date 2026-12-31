"""Run python3 -m autoscan.test_audio_tx from fpga/icepi_zero/examples."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from . import audio_tx

sys.path.insert(0, str(audio_tx.ROOT / "firmware/examples/protocols"))
import asm  # noqa: E402
from engine import Case, Trace, simulate  # noqa: E402
from reference_models import i2s  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402


def _signals(trace):
    wires = []
    for bit in (6, 5, 7):
        line = Signal(0)
        for tick, value in trace.edges(bit):
            line.add(20 * tick, value)
        wires.append(line)
    return wires


class DiagnosticTransmitter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.images = list(audio_tx.programs())

    def test_assembly_and_iss(self):
        self.assertEqual([key for key, *_ in self.images], ["i2s24", "left16"])
        for key, words, cycles, code in self.images:
            with self.subTest(key=key):
                self.assertEqual(asm.assemble_text(code).words, words)
                self.assertLessEqual(len(words), 256)
                pins = simulate(words, Case(cycles, None))
                self.assertLess(len(pins.events), 900)
                self.assertEqual(len(pins.edges(6)), 6 * 64 * 2)
                audio_tx.check(key, pins)

    def test_independent_receivers(self):
        for key, words, cycles, _ in self.images:
            pins = simulate(words, Case(cycles, None))
            bclk, ws, sd = _signals(pins)
            if key == "i2s24":
                result = i2s.I2sReceiver(data_bits=24).decode(bclk, ws, sd, 0, 20 * cycles)
                # The repo's Philips receiver keeps only slots bounded
                # by two observed WS changes. It sees R0 through L5.
                self.assertFalse(result.violations)
                self.assertEqual(result.period_ns, 320)
                actual = [(word.channel, word.value(24)) for word in result.words]
                expected = [(side, value) for pair in audio_tx.SAMPLES[key] for side, value in zip("LR", pair)]
                self.assertEqual(actual, expected[1:-1])
            else:
                # The model's no-delay encoder is a separate oracle for
                # left-justified MSBs. Compare all three sampled lines.
                ideal = [Signal(0) for _ in range(3)]
                i2s.encode_ideal(*ideal, 200, 320, audio_tx.SAMPLES[key], data_bits=16, ws_delay=False)
                for tick, rising in pins.edges(6):
                    if rising:
                        self.assertEqual([w.value_at(20 * tick) for w in (bclk, ws, sd)],
                                         [w.value_at(20 * tick) for w in ideal])
                wrong_phase = i2s.I2sReceiver().decode(bclk, ws, sd, 0, 20 * cycles)
                self.assertTrue(any(v.kind == "pad" for v in wrong_phase.violations))

    def test_serializer_timing_independent_of_table_data(self):
        for key, image, cycles, _ in self.images:
            original = simulate(image, Case(cycles, None))
            base = image[0] & 255
            self.assertEqual(len(image) - base, 6 * 8 + 1)
            # The assembler conservatively flags a branch testing program
            # memory. Only the high-byte tag terminates the stream. Any
            # low byte, including zero, must still use a full eight clocks.
            for byte in (0, 255):
                changed = image[:base] + [0x1000 | byte] * 48 + [0]
                pins = simulate(changed, Case(cycles, None))
                self.assertEqual(pins.edges(6), original.edges(6))
                self.assertEqual(pins.edges(5), original.edges(5))
                self.assertTrue(all(bool(pins.at(t)[0] & 128) == bool(byte)
                                    for t, high in pins.edges(6) if high))
                with self.assertRaises(AssertionError):
                    audio_tx.check(key, pins)

    def test_corruptions(self):
        for key, words, cycles, _ in self.images:
            pins = simulate(words, Case(cycles, None))
            opposite = "left16" if key == "i2s24" else "i2s24"
            with self.assertRaises(AssertionError):
                audio_tx.check(opposite, pins)
            # Change both halves of one data bit, one pad bit or WS.
            for shift, mask in ((12, 128), (31, 128), (2, 32)):
                start = 10 + shift * 16
                bad = Trace([(t, o ^ mask if start <= t < start + 16 else o, io, e)
                             for t, o, io, e in pins.events])
                with self.assertRaises(AssertionError):
                    audio_tx.check(key, bad)
            edge, value, _, _ = pins.events[61]
            for row in ((edge + 1, value, 0, 0), (edge, value, 0, 1)):
                damaged = Trace(pins.events[:61] + [row] + pins.events[62:])
                with self.assertRaises(AssertionError):
                    audio_tx.check(key, damaged)

    @unittest.skipUnless(shutil.which("verilator"), "requires Verilator")
    def test_serial_load_rtl(self):
        import rtl
        with tempfile.TemporaryDirectory() as tmp:
            binary = rtl.build(Path(tmp))
            for key, words, cycles, _ in self.images:
                case = Case(cycles, None)
                pins = rtl.run(binary, words, case, icp2=True)
                rtl.compare(simulate(words, case), pins)
                audio_tx.check(key, pins)


if __name__ == "__main__":
    unittest.main()
