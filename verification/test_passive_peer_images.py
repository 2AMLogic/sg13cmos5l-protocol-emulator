"""Byte-level timing checks to complement the flash boots in test_firmware_passive_peers."""

import unittest
from pathlib import Path

from firmware_artifacts import parse_hex_image
from reference_models.isa import Machine

IMAGES = Path(__file__).resolve().parents[1] / "firmware" / "passive"


def uart_bits(value):
    return [0] + [(value >> i) & 1 for i in range(8)] + [1]


class PassivePeers(unittest.TestCase):
    def test_uart_every_byte(self):
        program = parse_hex_image(IMAGES / "uart_peer.hex")
        for value in range(256):
            with self.subTest(value=value):
                machine = Machine(program)
                rx = [1] * 12 + uart_bits(value) + [1] * 15
                rows = (machine.step(0, bit << 6) for bit in rx for _ in range(50))
                driven = [(i, row.uio_oe, row.uio_out) for i, row in enumerate(rows) if row.uio_oe]
                self.assertEqual(len(driven), 500)
                start = driven[0][0]
                self.assertGreaterEqual(start, (12 + 10) * 50)
                tx = uart_bits(value ^ 0x5A)
                self.assertEqual(driven, [(start + i, 0x20, tx[i // 50] << 5) for i in range(500)])

    def test_spi_every_command(self):
        program = parse_hex_image(IMAGES / "spi_device_mode0.hex")
        for value in range(256):
            with self.subTest(value=value):
                machine = Machine(program)

                def hold(pins, passive=False):
                    for _ in range(50):
                        row = machine.step(0, pins)
                        if passive:
                            self.assertEqual(row.uio_oe, 0)
                    return row

                hold(0x10, passive=True)  # idle /CS high
                for i in reversed(range(8)):
                    mosi = ((value >> i) & 1) << 5
                    hold(mosi, passive=True)
                    hold(mosi | 0x80, passive=True)
                for i in reversed(range(8)):
                    row = hold(0)          # trailing edge and next setup
                    self.assertEqual(row.uio_oe, 0x40)
                    self.assertEqual(row.uio_out >> 6, ((value ^ 0x5A) >> i) & 1)
                    hold(0x80)
                self.assertEqual(hold(0).uio_oe, 0)


if __name__ == "__main__":
    unittest.main()
