"""Run python3 -m autoscan.test_audio_id from fpga/icepi_zero/examples."""
from pathlib import Path
import shutil
import tempfile
import unittest

from . import audio_id, audio_tx, common, native
from engine import Case, Trace, simulate
from reference_models import i2s
from reference_models.waveform import Signal


def native_inputs():
    for key, words, ticks, _ in [("i2s16", native.stock("i2s_tx"), 8110, None), *audio_tx.programs()]:
        tx = simulate(words, Case(ticks, None))
        wave = common.project("o6 o5 o7", tx.events, {})
        inputs = {t + 500: (0, value) for t, value in wave.events}
        yield key, Case(ticks + 1500, None, inputs)


def stereo(pair, width, *, delay=True, slot=32, period=16, start=311):
    """Unrelated test content from the independent serial audio encoder."""
    pins = [Signal(0) for _ in range(3)]
    end = i2s.encode_ideal(*pins, start * 20, period * 20, [pair] * 6,
                           data_bits=width, slot_bits=slot, ws_delay=delay)
    changes = sorted({int(t) for pin in pins for t, _ in pin.transitions})
    inputs = {}
    for t in changes:
        levels = sum(pin.value_at(t) << k for k, pin in enumerate(pins))
        inputs[(t + 19) // 20] = (0, levels)
    return Case(int(end // 20) + 1000, None, inputs)


class AudioDecision(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image, _ = audio_id.program()

    def result(self, case):
        answer = simulate(self.image, case)
        self.assertTrue(all((io, oe) == (0, 0) for _, _, io, oe in answer.events))
        return audio_id.verdict(answer)

    def test_one_program_native_sources(self):
        self.assertLessEqual(len(self.image), 256)
        for key, case in native_inputs():
            self.assertEqual(self.result(case), key)

    def test_unrelated_words_and_all_poll_phases(self):
        for start in range(311, 314):
            self.assertEqual(self.result(stereo((0x2ADB, 0x8100), 16, start=start)), "i2s16")
            self.assertEqual(self.result(stereo((0x0020A2, 0xE7D135), 24, start=start)), "i2s24")
            self.assertEqual(self.result(stereo((0x1041, 0x9500), 16, delay=False, start=start)), "left16")

    def test_abstain_without_width_or_alignment_evidence(self):
        for case in (
            Case(6000, None),
            Case(6000, None, {1: (0, 0), 300: (0, 7)}),
            stereo((0, 0), 24),
            stereo((0xC000, 0xFE00), 16),              # neither LSB seen
            stereo((0x4BCD, 0x0FF1), 16, delay=False),  # aligned MSB never asserted
            stereo((0x000002, 0x008100), 24),          # 16 exceeded, 24 unconfirmed
            stereo((0x10001, 0x03A11), 17, delay=False),  # aligned MSB plus bit 16
            stereo((0x1000001, 0x1F03), 25),           # asserted inside zero padding
        ):
            self.assertIsNone(self.result(case))

    def test_bad_clock_or_wrong_slot(self):
        for timing in ({"slot": 31}, {"slot": 33}, {"period": 15}, {"period": 17}):
            self.assertIsNone(self.result(stereo((0xAA55, 0x0171), 16, **timing)))
        for key, case in native_inputs():
            with self.subTest(key=key):
                self.assertIsNone(self.result(Case(2500, None, case.inputs)))
                stopped = {t: (ui, io & ~1) for t, (ui, io) in case.inputs.items()}
                self.assertIsNone(self.result(Case(case.cycles, None, stopped)))

    def test_invalid_verdict_pins(self):
        for row in [(10, 4, 0, 0), (10, 1, 0, 1), (10, 3, 1, 0)]:
            with self.assertRaises(ValueError):
                audio_id.verdict(Trace([(0, 0, 0, 0), row]))

    @unittest.skipUnless(shutil.which("verilator"), "requires Verilator")
    def test_serial_load_rtl(self):
        import rtl
        with tempfile.TemporaryDirectory() as tmp:
            binary = rtl.build(Path(tmp))
            cases = [*native_inputs(), (None, stereo((0, 0), 16))]
            for key, case in cases:
                pins = rtl.run(binary, self.image, case, icp2=True)
                rtl.compare(simulate(self.image, case), pins)
                self.assertEqual(audio_id.verdict(pins), key)


if __name__ == "__main__":
    unittest.main()
