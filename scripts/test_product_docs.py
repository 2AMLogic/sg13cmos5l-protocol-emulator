#!/usr/bin/env python3
"""The programming guide's example programs do what the guide says, and the
generated tables in docs/product/gen/ match their sources."""
import binascii
import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verification"))
from reference_models import isa  # noqa: E402

EXAMPLES = ROOT / "docs/product/examples"


def run(name, edges, uio_in=lambda oe, out: 0xFF):
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, ROOT / "firmware/tools/asm.py", EXAMPLES / f"{name}.asm", "--out-dir", tmp],
                       check=True, capture_output=True)
        words = [int(w, 16) for w in (Path(tmp) / f"{name}.hex").read_text().split()]
    m = isa.MultiEngineEmulator([words])
    rows, pins = [], 0xFF
    for _ in range(edges):
        r = m.step(0, pins)
        rows.append(r)
        pins = uio_in(r.uio_oe, r.uio_out)
    return m, rows


class Examples(unittest.TestCase):
    def test_square_wave_changes_every_25_cycles(self):
        _, rows = run("square", 400)
        edges = [i for i in range(1, len(rows)) if (rows[i].uo_out ^ rows[i - 1].uo_out) & 1]
        self.assertGreater(len(edges), 10)
        self.assertEqual({b - a for a, b in zip(edges, edges[1:])}, {25})

    def test_open_drain_pulls_low_for_100_cycles_and_never_drives_high(self):
        _, rows = run("open_drain", 200, lambda oe, out: 0xFF & ~(oe & ~out))
        low = [r.uio_oe >> 3 & 1 for r in rows]
        self.assertEqual(sum(low), 100)
        self.assertFalse(any(r.uio_oe & r.uio_out for r in rows))
        self.assertEqual("".join(map(str, low)).strip("0").count("0"), 0)

    def test_crc16_matches_python(self):
        _, rows = run("crc16", 60)
        seen = []
        for r in rows:
            if not seen or r.uo_out != seen[-1]:
                seen.append(r.uo_out)
        crc = binascii.crc_hqx(b"\x31\x32", 0)
        self.assertEqual(seen[-2:], [crc & 0xFF, crc >> 8])

    def test_engine_0_starts_engine_1(self):
        _, rows = run("start_engine", 60)
        self.assertEqual(rows[-1].uo_out, 1)
        self.assertEqual(rows[15].uo_out, 0)


class Tables(unittest.TestCase):
    def test_module_contacts_carry_every_signal_and_is_safe_when_reversed(self):
        with (ROOT / "docs/product/module_contacts.csv").open() as handle:
            pins = {int(row["contact"]): row["signal"] for row in csv.DictReader(handle)}
        self.assertEqual(sorted(pins), list(range(1, 41)))
        signals = [f"{p}{i}" for p in ("UI", "UO", "UIO") for i in range(8)] + ["CLK", "RST_N", "ENA"]
        self.assertEqual({s: list(pins.values()).count(s) for s in signals}, dict.fromkeys(signals, 1))
        for n in range(1, 21):
            for power in ("3V3", "GND"):
                self.assertEqual(pins[n] == power, pins[n + 20] == power, f"contacts {n} and {n + 20}")

    def test_generated_tables_are_current(self):
        r = subprocess.run([sys.executable, ROOT / "docs/product/build.py", "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
