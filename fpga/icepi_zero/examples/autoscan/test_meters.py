"""Offline checks for the instrument and industrial wire recognizers."""
from functools import reduce
from operator import xor
from random import Random
import unittest

from .common import Wave, examples
from .meters import ALIASES, PINS, scan


def _matches(w):
    return [key for key, evidence in scan(w) if evidence]


def _wave(width, runs, initial=0):
    tick = 8123
    events = [(0, initial)]
    for state, duration in runs:
        if state != events[-1][1]:
            events.append((tick, state))
        tick += duration
    return Wave(width, tuple(events))


def _serial(data, baud, parity=None, driver=False, gap=0, invert=False, corrupt=False):
    period = round(50_000_000/baud)
    tx = 2 if driver else 0
    width = 7 if invert else 8
    runs = [(3, 670000), (2, 480000)] if invert else [(tx+1, 42000)]
    for i, byte in enumerate(data):
        bits = [0] + [byte >> j & 1 for j in range(width)]
        if parity is not None:
            bits.append((byte.bit_count() % 2) ^ parity ^ (corrupt and not i))
        runs.extend((tx + (v ^ invert), period) for v in bits)
        runs.append((tx + (1 ^ invert), period+gap))
    return _wave(1+driver, runs + [(1 ^ invert, 1)])


def _vehicle(data, pwm):
    bits = "".join(f"{b:08b}" for b in data)
    runs = [(1, 1595), (0, 790)] if pwm else [(1, 9930)]
    for i, v in enumerate(bits):
        if pwm:
            high = 405 if int(v) else 810
            runs += [(1, high), (0, 1215-high)]
        else:
            runs.append((i % 2, 3220 if i % 2 == int(v) else 6440))
    return _wave(1, runs + [(0, 1)])


def _manchester(bits, half):
    return _wave(1, [(x, half) for b in bits for x in (b, 1-b)] + [(0, 1)])


class TestMeters(unittest.TestCase):
    def test_library_offsets_and_drift(self):
        # Include iButton's actual wire here since all three share one parser.
        pins = {**PINS, "ibutton": "b0"}
        aliases = {**ALIASES, "ibutton": "onewire"}
        seen = set()
        for case, w in examples(pins):
            key = case.split(".")[0]
            target = [] if case.endswith(".absent") else [aliases.get(key, key)]
            seen.add(key)
            for scale in (.98, 1, 1.02):
                with self.subTest(case=case, scale=scale):
                    shifted = tuple((round(t*scale)+1777 if t else 0, v) for t, v in w.events)
                    self.assertEqual(_matches(Wave(w.n, shifted)), target)
            if key == "ibutton" and target:
                self.assertIn("CRC bad" if case.endswith(".crc") else "CRC valid", dict(scan(w))["onewire"])
        self.assertEqual(seen, pins.keys())

    def test_independent_checksummed_messages(self):
        heading = b"HEHDT,181.5,T"
        cases = (
            ("nmea0183", b"$" + heading + b"*%02X\r\n" % reduce(xor, heading), 4800, dict(driver=True)),
            ("hart", b"\xff"*7 + bytes.fromhex("02 81 06 01 12 96"), 1200, dict(parity=1, driver=True)),
            ("mbus", bytes.fromhex("10 40 2a 6a 16"), 2400, dict(parity=0)),
            ("io_link", bytes.fromhex("a5 22"), 230400, dict(parity=0)),
            ("bacnet", bytes.fromhex("55 ff 00 10 05 00 00 8c"), 38400, {}),
            ("kline", bytes.fromhex("68 6a f1 01 0c d0"), 10400, dict(gap=310000)),
        )
        for key, data, rate, options in cases:
            with self.subTest(key=key):
                self.assertEqual(_matches(_serial(data, rate, **options)), [key])
                broken = bytearray(data)
                # Change data under the checksum but regenerate UART parity.
                broken[3 if key in ("bacnet", "nmea0183") else -2] ^= 1
                self.assertEqual(_matches(_serial(broken, rate, **options)), [])
        sdi = dict(parity=0, driver=True, invert=True)
        self.assertEqual(_matches(_serial(b"5D2!", 1200, **sdi)), ["sdi12"])
        self.assertEqual(_matches(_serial(b"5D2!", 1200, corrupt=True, **sdi)), [])

    def test_j1850_crc_and_encoding(self):
        for pwm, key in [(True, "pwm"), (False, "vpw")]:
            # Standard SAE J1850 CRC check vector for the two physical encodings.
            for crc in (0x4b, 0x4a):
                wire = _vehicle(b"123456789" + bytes([crc]), pwm)
                self.assertEqual(_matches(wire), [key] if crc == 0x4b else [])

    def test_manchester_parity(self):
        for number in (0, 1, 0x233, 0x3ff):
            sensor = [0, 0] + [number >> i & 1 for i in range(10)]
            self.assertEqual(_matches(_manchester(sensor + [sum(sensor) % 2], 197)), ["psi5"])
            self.assertEqual(_matches(_manchester(sensor + [1-sum(sensor) % 2], 197)), [])
        message = [int(c) for c in f"{0x102c10af:031b}"]
        frame = [1, sum(message) % 2, *message, 1]
        self.assertEqual(_matches(_manchester(frame, 25400)), ["opentherm"])
        frame[12] ^= 1
        self.assertEqual(_matches(_manchester(frame, 25400)), [])

    def test_buses_under_backpressure(self):
        # Unrelated talker bytes, a prolonged listener wait, and early EOI.
        w = dict(examples({"gpib": PINS["gpib"]}))["gpib"]
        cut = w.edges(10, 0)[1]
        altered = Wave(w.n, tuple((t+4500 if t >= cut else t, v ^ 0x55) for t, v in w.events))
        self.assertEqual(_matches(altered), ["gpib"])
        broken = Wave(w.n, tuple((t, v ^ (1 << 11)) for t, v in w.events))
        self.assertEqual(_matches(broken), [])

    def test_quiet_spikes_and_noise(self):
        rng = Random(4907)
        for width in (1, 2, 3, 12):
            self.assertEqual(_matches(Wave(width, ((0, 0),))), [])
            self.assertEqual(_matches(Wave(width, ((0, 0), (200, 1), (201, 0)))), [])
            for _ in range(60):
                period = round(10**rng.uniform(0, 6))
                runs = [(rng.randrange(1 << width), rng.randint(1, 2*period)) for _ in range(35)]
                self.assertEqual(_matches(_wave(width, runs)), [])


if __name__ == "__main__":
    unittest.main()
