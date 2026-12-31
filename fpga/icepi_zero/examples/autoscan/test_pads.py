"""Anonymous trace tests. Run python3 -m autoscan.test_pads from examples."""
from random import Random
import unittest

from . import common, pads


def matches(w):
    return [key for key, evidence in pads.scan(w) if evidence]


def _stream(width, events):
    changes = []
    for edge, value in events:
        if not changes or value != changes[-1][1]:
            changes.append((edge, value))
    return common.Wave(width, tuple(changes))


def _joybus(request, report):
    rng = Random(406)
    wave = [(0, 1)]
    edge = 323
    for packet in (request, report):
        for bit in "".join(f"{byte:08b}" for byte in packet) + "1":
            low = (50 if bit == "1" else 150) + rng.randint(-5, 5)
            wave.extend([(edge, 0), (edge + low, 1)])
            edge += rng.randint(193, 207)
        edge += 88
    return _stream(1, wave)


def _xt(code):
    states = [(0, 3)]
    for i, bit in enumerate([0, 1] + [(code >> i) & 1 for i in range(8)]):
        rise = 6000 + 4510 * i
        states += [(rise - 2580, 1 + 2 * bit), (rise - 2200, 2 * bit)]
        if i == 0:
            states.append((rise - 2010, 2))
        states.append((rise, 1 + 2 * bit))
    return _stream(2, states)


def _typewriter(tx):
    rng = Random(732)
    states = [(0, 7)]
    time = 1054
    for byte in tx:
        data = 8 * byte
        strobe = time + rng.randint(30, 80)
        states += [(time, data + 5), (strobe, data + 4), (strobe + 5, data + 6),
                   (strobe + 42, data + 7), (strobe + 90, data + 3), (strobe + 157, data + 7)]
        time += rng.randint(500, 2000)
    return _stream(11, states)


def _maple(address, command, payload, error=False):
    message = bytes([len(payload) // 4, 0, address, command]) + payload
    checksum = int(error)
    for byte in message:
        checksum ^= byte
    wave = [(0, 3), (147, 2)]
    for i in range(4):
        wave.extend([(161 + i * 27, 0), (171 + i * 27, 2)])
    wave.append((295, 3))
    bits = "".join(f"{n:08b}" for n in message + bytes([checksum]))
    for i, bit in enumerate(bits):
        t = 325 + i * 26
        clk = 1 << (i % 2)
        data = 3 ^ clk if bit == "1" else 0
        wave.extend([(t, clk), (t + 7, clk | data), (t + 17, data)])
    t = 325 + len(bits) * 26
    for i, value in enumerate([3, 1, 0, 1, 0, 1, 3]):
        wave.append((t + 14 * i, value))
    return _stream(2, wave)


def _terminal(bits, coax, error=False):
    parity = (sum(bits) + int(error)) % 2
    symbols = "10" * 5 + "111000"
    symbols += "".join("10" if b else "01" for b in bits + [parity])
    symbols += "010000" if coax else "010101"
    period = 10.65 if coax else 25.4
    pairs = [(0, 0)] + [(900 + round(period * i), int(b) + 2) for i, b in enumerate(symbols)]
    return _stream(2, pairs + [(900 + round(period * len(symbols)), 0)])


class PassivePads(unittest.TestCase):
    def test_profiles_at_different_phases_and_clock_rates(self):
        tested = set()
        for name, w in common.examples(pads.PINS):
            base = name.split(".")[0]
            tested.add(base)
            if base == "wii_nunchuk":
                # Shared bus recognizer. The failed poll proves no device ID.
                self.assertEqual(pads.ALIASES[base], "i2c")
                self.assertEqual(matches(w), [])
                self.assertEqual(w.n, 2)
                continue
            expected = pads.ALIASES.get(base, base)
            for shift, ratio in ((0, 1), (12345, .98), (575, 1.02)):
                with self.subTest(name=name, shift=shift, ratio=ratio):
                    changed = ((round(t * ratio) + shift, v) for t, v in w.events[1:])
                    candidate = common.Wave(w.n, (w.events[0], *changed))
                    self.assertEqual(matches(candidate), [expected])
        self.assertEqual(tested, set(pads.PINS))

    def test_new_payloads_and_asynchronous_waits(self):
        rng = Random(501)
        for _ in range(15):
            self.assertEqual(matches(_xt(rng.randrange(256))), ["ibm_xt"])
            self.assertEqual(matches(_typewriter(rng.randbytes(6))), ["centronics"])
            self.assertEqual(matches(_joybus([1], rng.randbytes(4))), ["n64_joybus"])
            self.assertEqual(matches(_joybus([64, 5, 1], rng.randbytes(8))), ["gamecube"])
        self.assertEqual(matches(_joybus([2], bytes(4))), [])

    def test_checksums_parity_and_framing(self):
        for broken in (False, True):
            maple = _maple(0x60, 0x09, bytes.fromhex("01000000"), broken)
            self.assertEqual(matches(maple), [] if broken else ["dreamcast_maple"])
            for key, size in [("ibm3270", 10), ("ibm5250", 11)]:
                data = [1] + [i % 2 for i in range(size)]
                w = _terminal(data, key == "ibm3270", broken)
                self.assertEqual(matches(w), [] if broken else [key])

    def test_no_signal_and_noise(self):
        rng = Random(812)
        for n in range(1, 13):
            self.assertEqual(matches(common.Wave(n, ((0, (1 << n) - 1),))), [])
            for _ in range(24):
                states = [(0, rng.randrange(1 << n))]
                for _ in range(60):
                    time, old = states[-1]
                    states.append((time + rng.randrange(5, 5000), old ^ (1 << rng.randrange(n))))
                self.assertEqual(matches(common.Wave(n, tuple(states))), [])


if __name__ == "__main__":
    unittest.main()
