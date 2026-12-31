"""Run python3 -m autoscan.test_legacy from fpga/icepi_zero/examples."""
from binascii import crc_hqx
from random import Random
import unittest

from . import common, legacy


def _toggle(ticks):
    """A reversal at each tick, with a pretrigger of arbitrary length."""
    return common.Wave(1, ((0, 0), *((373_123 + round(t), 1 - i % 2)
                                    for i, t in enumerate(ticks))))


def _durations(widths):
    t = 0
    turns = [0]
    for width in widths:
        t += width
        turns.append(t)
    return _toggle(turns)


def _fsk(bits, baud, tones):
    phase = 0
    changes = [0]
    for j, symbol in enumerate(bits):
        step = 2 * tones[symbol]
        end = phase + step
        for k in range(phase // baud + 1, end // baud + 1):
            changes.append((j + (k*baud - phase) / step) * 50e6 / baud)
        phase = end
    return _toggle(changes)


def _hdlc(corrupt=False):
    frame = bytes(n << 1 for n in b"APRS  ") + b"\x60"
    frame += bytes(n << 1 for n in b"TEST  ") + b"\x61\x03\xf0\x01\xff\x03\xe3"
    raw = "".join(f"{n:08b}"[::-1] for n in frame)
    data = bytes(int(raw[i:i+8], 2) for i in range(0, len(raw), 8))
    fcs = 0xFFFF ^ crc_hqx(data, 0xFFFF) ^ int(corrupt)
    stuffed = (raw + f"{fcs:016b}").replace("11111", "111110")
    bits = "01111110" + stuffed + "01111110"
    return _toggle(i * 50e6 / 1200 for i, bit in enumerate(bits) if bit == "0")


def _sector(mfm, corrupt=False):
    pre = b"\xa1" * 3 if mfm else b""
    data = pre + b"\xfe\x11\x00\x03\x01"
    crc = (crc_hqx(data, 0xFFFF) ^ int(corrupt)).to_bytes(2, "big")
    bits = "10" * 48
    bits += f"{0x4489:016b}" * 3 if mfm else f"{0xF57E:016b}"
    octets = data[3:] if mfm else data[1:]
    for value in octets + crc:
        for b in f"{value:08b}":
            clock = not mfm or bits[-1] == b == "0"
            bits += str(int(clock)) + b
    return _toggle(t for i, b in enumerate(bits) if b == "1"
                   for t in ((50*i, 50*i+12) if mfm else (200*i,)))


def _ir(code, corrupt=False):
    check = [bin(code & m).count("1") & 1 for m in (0x78, 0xE6, 0xD5, 0x8B)]
    check[1] ^= int(corrupt)
    bits = check + [int(b) for b in f"{code:08b}"]
    slots = [0, 1, 2] + [4 + j * 2 - b for j, b in enumerate(bits)]
    return _toggle((slot * 14 + i / 2) * 50e6 / 32768
                   for slot in slots for i in range(2 * (6 + slot % 3)))


def _scan(w):
    return [name for name, text in legacy.scan(w) if text]


class LegacyTests(unittest.TestCase):
    def expect(self, w, *matches):
        for factor in (1, 0.98, 1.02):
            with self.subTest(scale=factor, matches=matches):
                shifted = tuple((round(t * factor) + 847_301 if t else 0, level)
                                for t, level in w.events)
                self.assertEqual(_scan(common.Wave(w.n, shifted)), list(matches))

    def test_archive(self):
        found = set()
        for name, w in common.examples(legacy.PINS):
            key = name.split(".")[0]
            found.add(key)
            with self.subTest(case=name):
                if key == "ibutton":
                    # Shared 1-Wire detection is outside this group.
                    self.expect(w)
                else:
                    self.expect(w, legacy.ALIASES.get(key, key))
        self.assertEqual(found, legacy.PINS.keys())

    def test_changed_symbols(self):
        for key, baud, tones in (("bell103", 300, (1070, 1270)), ("bell202", 1200, (2200, 1200)),
                                 ("kansas", 300, (1200, 2400)), ("bbc_tape", 1200, (1200, 2400))):
            self.expect(_fsk([1, 1, 0, 1, 1, 0, 0, 1, 0], baud, tones), key)
            self.expect(_fsk([0] * 6, baud, tones))
        self.expect(_hdlc(), "ax25")
        self.expect(_hdlc(True))
        # Shift all possible 5-bit codes through the same mark/start framing.
        for code in range(32):
            levels = [0] + [code >> i & 1 for i in range(5)] + [1]
            changes = [(0, 1)]
            for i, level in enumerate(levels):
                if changes[-1][1] != level:
                    changes.append((99_000 + i*500_000, level))
            changes += [(3_849_000, 0), (4_349_000, 1)]
            self.expect(common.Wave(1, tuple(changes)), "ita2")

    def test_pulse_cassettes(self):
        value = 0x3B
        pulses = [2168] * 12 + [667, 735]
        for c in f"{value:08b}":
            pulses += [1710 if c == "1" else 855] * 2
        self.expect(_durations(t * 50 / 3.5 for t in pulses), "spectrum")
        pulses = [86, 66]
        parity = 1 ^ (bin(value).count("1") & 1)
        for bit in [int(c) for c in f"{value:08b}"[::-1]] + [parity]:
            pulses.extend([66, 48] if bit else [48, 66])
        for bad in (False, True):
            if bad:
                pulses[-2:] = pulses[-2:][::-1]
            w = _durations(t * 200e6 / 985_248 for t in pulses for _ in range(2))
            self.expect(w, *(() if bad else ("datasette",)))

    def test_pager_sync(self):
        for rate in (512, 1200, 2400):
            for bad in (False, True):
                bits = "10" * 309 + f"{0x7CD215D8 ^ int(bad):032b}" + "10"
                edges = [i * 50e6 / rate for i, b in enumerate(bits) if not i or b != bits[i-1]]
                self.expect(_toggle(edges), *(() if bad else ("pocsag",)))

    def test_disk_and_printer_integrity(self):
        for mfm in (False, True):
            self.expect(_sector(mfm), "mfm" if mfm else "fm")
            self.expect(_sector(mfm, True))
        for code in (0, 0x58, 0x9D, 0xFF):
            self.expect(_ir(code), "hp_ir")
            self.expect(_ir(code, True))
        # The all-zero Apple II sector maps to 343 copies of 0x96.
        for bad in (False, True):
            data = b"\xd5\xaa\xad" + b"\x96" * 342 + bytes([0x96 + bad]) + b"\xde\xaa\xeb"
            bits = "1111111100" * 7 + "".join(f"{v:08b}" for v in data)
            w = _toggle(i * 200 for i, b in enumerate(bits) if b == "1")
            self.expect(w, *(() if bad else ("disk_ii",)))

    def test_reader_and_noise(self):
        for width in (8, 12):
            strobe = 1 << width
            events = [(0, 0)]
            for j, value in enumerate((0x37, 0x28, 0x14)):
                events.extend([(800*j + 100, strobe | value), (800*j + 270, 0)])
            self.expect(common.Wave(width+1, tuple(events)), "card" if width == 12 else "paper")
            events.insert(2, (175, strobe | 0x1A))
            self.expect(common.Wave(width+1, tuple(events)))
        rng = Random(57123)
        for _ in range(200):
            base = rng.choice([50, 200, 763, 10417, 20833, 500_000, 2_000_000])
            durations = [base * rng.uniform(0.5, 2.5) for _ in range(rng.randint(5, 125))]
            self.assertEqual(_scan(_durations(durations)), [])


if __name__ == "__main__":
    unittest.main()
