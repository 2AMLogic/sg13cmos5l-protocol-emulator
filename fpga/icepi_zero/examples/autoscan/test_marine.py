"""Digital-only, independently constructed NMEA and AIS test inputs."""
from random import Random
import unittest

from .common import Wave, examples
from .detect import PINS
from .marine import fixtures, scan
from .observe import pages
from .sources import generated


def _line(body, baud, *, corrupt=False, ending="\r\n", skew=1.0):
    check = int(corrupt)
    for c in body[1:]:
        check ^= ord(c)
    raw = f"{body}*{check:02X}{ending}"
    symbols = "".join("0" + f"{ord(c):08b}"[::-1] + "1" for c in raw)
    period = 50_000_000*skew/baud
    events = [(0, 1)]
    for i, s in enumerate(symbols):
        if int(s) != events[-1][1]:
            events.append((1873+round(i*period), int(s)))
    return Wave(1, tuple(events))


def _report(kind, lat, lon, heading=301):
    # Synthetic position with no assigned identity. Pack MSB-first then
    # map six-bit groups through the AIS printable alphabet.
    fields = ((kind, 6), (0, 32), (5, 4), (0, 8), (77, 10), (1, 1),
              (round(lon*600000), 28), (round(lat*600000), 27),
              (2194, 12), (heading, 9), (2, 6), (0, 25))
    bits = "".join(f"{value % (1 << width):0{width}b}" for value, width in fields)
    alphabet = "0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVW`abcdefghijklmnopqrstuvw"
    body = "".join(alphabet[int(bits[i:i+6], 2)] for i in range(0, 168, 6))
    return "!AIVDM,1,1,,B," + body + ",0"


class MarineTests(unittest.TestCase):
    def test_inputs(self):
        waves = dict(fixtures())
        self.assertEqual(set(waves), {"gps", "wind", "ais"})
        for key, w in waves.items():
            self.assertLess(len(w.events), 901)
            self.assertLess(w.events[-1][0], 16_000_000)
            self.assertEqual(len(list(pages(w))), 1)
            self.assertEqual(list(dict(scan(w))), [key])
        for key in ("gps", "ais"):
            self.assertIn("41.25000°, -70.75000°", dict(scan(waves[key]))[key])

    def test_automatic_rate_and_changed_sentences(self):
        rmc = "$GNRMC,234501.52,A,3430.00,S,15115.0000,E,17.5,240.3,290224,3.1,W,A"
        for drift in (.98, 1.0, 1.02):
            for baud in (4800, 9600, 38400):
                answer = dict(scan(_line(rmc, baud, skew=drift)))
                self.assertIn("-34.50000°, 151.25000°, 17.5 kn", answer["gps"])
                answer = dict(scan(_line("$IIMWV,3.0,T,4.4,M,A", baud, skew=drift)))
                self.assertIn("3° true, 4.4 m/s", answer["wind"])

    def test_signed_ais_position(self):
        rng = Random(38400)
        for kind in (1, 2, 3):
            for _ in range(12):
                lat, lon = rng.randrange(-890, 891)/10, rng.randrange(-1790, 1791)/10
                w = _line(_report(kind, lat, lon), 38400, skew=rng.uniform(.97, 1.03))
                self.assertIn(f"type {kind} report, {lat:.5f}°, {lon:.5f}°", dict(scan(w))["ais"])

    def test_checksums_timing_and_framing(self):
        for body in ("$GPRMC,010203,A,4125.0,N,09930.0,W,5,1,201226,,",
                     "$WIMWV,60,T,0,K,A", _report(1, 12.3, -26.7)):
            self.assertTrue(list(scan(_line(body, 4800))))
            self.assertFalse(list(scan(_line(body, 4800, corrupt=True))))
            self.assertFalse(list(scan(_line(body, 4800, ending="\n"))))
            clean = list(_line(body, 4800).events)
            clean[1] = (clean[1][0]+4011, 0)
            self.assertFalse(list(scan(Wave(1, tuple(clean)))))

    def test_valid_checksum_invalid_fields(self):
        position = "$GPRMC,111213,A,0510.0,N,01030.0,E,7,9,131226,,"
        ais = _report(2, 31.2, 19.4)
        for body in (position.replace("0510", "0572"), position.replace("111213", "243222"),
                     position.replace("131226", "310426"), position.replace(",A,", ",V,"),
                     "$WIMWV,360,R,3,N,A", "$WIMWV,9,T,3,Z,A", "$WIMWV,1,R,0,N,V",
                     _report(1, 91, 14), _report(4, 35.0, -25.6), _report(1, 41, 41, 444),
                     ais.replace(",1,1,", ",2,1,"), ais[:-1]+"1", ais[:17]+"Z"+ais[18:]):
            self.assertEqual(list(scan(_line(body, 38400))), [], body)

    def test_no_cross_match(self):
        for name, wire in examples(PINS):
            self.assertEqual(list(scan(wire)), [], name)
        for name, wire in generated():
            self.assertEqual(list(scan(wire)), [], name)


if __name__ == "__main__":
    unittest.main()
