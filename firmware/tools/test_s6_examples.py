#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""Run the DR 0039 examples on the ISA model with independent wire checks.

    python3 firmware/tools/test_s6_examples.py

Stdlib only. The companion RTL bench is verification/test_s6_dr0039_extensions.py.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "firmware" / "examples" / "s6"
sys.path.insert(0, str(ROOT / "firmware" / "tools"))
sys.path.insert(0, str(ROOT / "verification"))

import asm  # noqa: E402
from reference_models import i2c, spi, uart  # noqa: E402
from reference_models.isa import MultiEngineEmulator  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

CLOCK_NS = 20


def image(name):
    return asm.assemble_file(EXAMPLES / f"s6_{name}.asm").words


def crc8(byte):
    """CRC-8/ATM of one byte, MSB first, initial state zero."""
    for _ in range(8):
        byte = ((byte << 1) ^ (0x07 if byte & 0x80 else 0)) & 0xFF
    return byte


class S6Examples(unittest.TestCase):
    def make_model(self, images, *, cyc=0):
        """The RTL replay overrides this factory to record the same fixtures."""
        return MultiEngineEmulator(images, cyc=cyc)

    def test_committed_images(self):
        for path in sorted(EXAMPLES.glob("*.asm")):
            with self.subTest(source=path.name):
                self.assertEqual(asm.check_against(asm.assemble_file(path), EXAMPLES), [])

    def check_probe(self, result, *, miso_reply=False, contend=False, acks=(),
                    busy=False, reply=None, rx_baud=25_000_000):
        """Resolve the fixture pins before each edge and decode the actual signals."""
        model = self.make_model({0: image("auto_adapt_tx")})
        cs, mosi, miso, sclk = Signal(1), Signal(0), Signal(1), Signal(0)
        scl, sda, tx, rx = Signal(1), Signal(1), Signal(0), Signal(1)
        ack_slots = {9 * i for i, ack in enumerate(acks, 1) if ack}
        falls = 0
        row = model.row
        for cycle in range(3500):
            t = cycle * CLOCK_NS
            oe = row.uio_oe
            pins = (0x1C & ~oe) | (row.uio_out & oe)
            if oe & 1:
                self.assertEqual(oe, 0x0B)
                if miso_reply and not pins & 1:
                    pins &= ~4
                if contend:
                    pins &= ~2
                cs.add(t, pins & 1)
                mosi.add(t, pins & 2)
                miso.add(t, pins & 4)
                sclk.add(t, pins & 8)
            elif model.engines[0].uio_od:
                self.assertEqual(model.engines[0].uio_od, 0x0C)
                self.assertEqual(row.uio_out & oe, 0, "open-drain pin driven high")
                if scl.current() and not pins & 4:
                    falls += 1
                # Pull down SDA only in the requested ninth-clock slots.
                if busy or falls in ack_slots:
                    pins &= ~8
                scl.add(t, pins & 4)
                sda.add(t, pins & 8)
            if row.uo_out in (0, 1):  # UO becomes a status byte after TX
                if tx.current() and not row.uo_out and reply is not None:
                    uart.encode_frame(reply, rx_baud, rx, t0=t + 112 * CLOCK_NS)
                    reply = None
                tx.add(t, row.uo_out)
            if not rx.value_at(t):
                pins &= ~0x10
            row = model.step(uio_in=pins)
            if model.engines[0].halted:
                break
        else:
            self.fail("adaptation did not halt")

        burst = spi.check_burst(sclk, mosi, miso, cs, spi.MODES[0], 50_000_000)
        self.assertTrue(burst.ok, burst)
        self.assertEqual(burst.mosi_bytes, [0 if contend else 0xA5])
        self.assertEqual(burst.miso_bytes, [0 if miso_reply else 0xFF])
        self.assertEqual(cs.current(), 1)
        if acks:
            transfer = i2c.check_transfer(scl, sda, fast_mode=True)
            self.assertTrue(transfer.ok, transfer)
            self.assertEqual((transfer.address, transfer.read_bit), (0x52, 0))
            self.assertEqual(transfer.data_bytes, [0xA5] if acks[0] else [])
            self.assertEqual(transfer.acks, list(acks))
        else:
            self.assertEqual(scl.transitions, [])
        if result in (0x12, 0x22):
            self.assertEqual(tx.transitions, [])
        else:
            decoder = uart.UartDecoder(5_000_000)
            frame, = decoder.decode(tx)
            self.assertTrue(decoder.check_frame(frame), frame)
            self.assertEqual(frame.data, 0xA5)
        self.assertEqual(row.uio_oe, 0)
        self.assertEqual(row.uo_out, result)
        archive = model.ext.buf2
        self.assertEqual((archive.msg_count, archive.wptr), (1, 1))
        self.assertEqual(archive.mem[0][0], (result << 8) | (model.ext.watch_cnt & 0xFF))

    def test_spi_reply_and_contended_fallback(self):
        self.check_probe(0x12, miso_reply=True)
        self.check_probe(0x22, miso_reply=True, contend=True, acks=(True, True))

    def test_i2c_busy_nack_and_timeout(self):
        self.check_probe(0xF4, busy=True)
        self.check_probe(0xF4, acks=(False,))
        self.check_probe(0xF4, acks=(True, False))

    def test_uart_reply_requires_valid_byte_and_timing(self):
        self.check_probe(0x32, acks=(False,), reply=0x55)
        self.check_probe(0xF2, acks=(False,), reply=0x54)
        self.check_probe(0xF2, acks=(False,), reply=0x55, rx_baud=50_000_000 / 3)

    def check_archive(self, count, slot):
        model = self.make_model({0: image("message_archive")})
        archive = model.ext.buf2
        for _ in range(12):
            model.step()
        expected = {}
        for i in range(count):
            payload = (i * 137) & 0xFF
            header = ((i % 7) << 4) | (payload >> 4)
            ack = (i + 1) & 0xFF
            ack_edge = None
            for pins, cycles in ((0x80 | header, 14), (0, 10),
                                 (0x80 | (payload & 15), 48), (0, 10)):
                for _ in range(cycles):
                    row = model.step(ui_in=pins)
                    if row.uo_out == ack and ack_edge is None:
                        ack_edge = model.ext.t - 1
            self.assertEqual((row.uo_out, archive.msg_count), (ack, ack))
            self.assertEqual(archive.wptr, (2 * (i + 1)) % 1024)
            # RCTL CYC_LO retires four clocks before OUT UO_OUT.
            stamp = (ack_edge - 4) & 0xFF
            expected[i % 512] = (header, payload, crc8(payload), stamp)
        self.assertEqual(len(archive.mem), 2 * len(expected))
        for index, (header, payload, crc, stamp) in expected.items():
            self.assertEqual(archive.mem[2 * index][0], (header << 8) | payload)
            self.assertEqual(archive.mem[2 * index + 1][0], (crc << 8) | stamp)
        self.assertEqual(model.ext.buf1.mem, {})

        playback = []
        for _ in range(40):
            playback.append(model.step(ui_in=0xF0 | slot).uo_out)
            if model.engines[0].halted:
                break
        self.assertTrue(model.engines[0].halted)
        if slot not in expected:
            self.assertEqual(playback[-1], 0xFF)
            return
        # Sample cycles, including repeated bytes and the final timestamp.
        header, payload, crc, stamp = expected[slot]
        self.assertEqual(playback[-8:], [header] + [payload] * 4 + [crc, stamp, stamp])

    def test_archive_queries_and_rollover(self):
        self.check_archive(0, 0)
        self.check_archive(3, 3)
        for slot in range(16):
            with self.subTest(slot=slot):
                self.check_archive(16, slot)
        self.check_archive(256, 15)  # MSG_COUNT wraps, all query slots stay valid
        self.check_archive(513, 0)   # the 1024-word ring wraps

    def test_concurrent_channels(self):
        model = self.make_model({0: image("dual_channel_a"), 2: image("dual_channel_b")}, cyc=229)
        patterns = ((24, 26, 28, 30, 32, 34), (26, 33, 40, 47, 120, 133))
        snapshots = [[], []]
        counts = [[], []]
        pins = 0
        for cycle in range(300):
            pins = (pins & 0x50) | ((cycle * 0x2B) & 0xAF)
            if cycle in patterns[0]:
                pins ^= 0x10
            if cycle in patterns[1]:
                pins ^= 0x40
            for i, edges in enumerate(patterns):
                if cycle in edges:
                    snapshots[i].append(pins)
            row = model.step(uio_in=pins)
            self.assertEqual(row.eng_run_mask & 0x0A, 0)
            for i, value in enumerate((row.uo_out & 15, row.uo_out >> 4)):
                self.assertLessEqual(value, len(snapshots[i]))
                if not counts[i] or value != counts[i][-1]:
                    counts[i].append(value)
            if model.engines[0].halted and model.engines[2].halted:
                break
        else:
            self.fail("channel consumers did not halt")
        # Compare both channels against the same first edge. This checks
        # inter-channel skew and two-clock intervals across timestamp wrap.
        first = model.ext.buf1.mem[0][0] & 0xFF
        for i, buf in enumerate((model.ext.buf1, model.ext.buf2)):
            self.assertEqual(counts[i], list(range(7)))
            self.assertEqual((buf.wptr, buf.rptr), (6, 6))
            words = [buf.mem[j][0] for j in range(6)]
            self.assertEqual([word >> 8 for word in words], snapshots[i])
            self.assertEqual([(word - first) & 0xFF for word in words],
                             [edge - patterns[0][0] for edge in patterns[i]])


if __name__ == "__main__":
    unittest.main()
