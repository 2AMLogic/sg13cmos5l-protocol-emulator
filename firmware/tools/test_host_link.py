#!/usr/bin/env python3
"""Unit tests for firmware/tools/host_link.py (issue #944).

Verifies:
  1. Native framed protocol construction (`0xA5` sync + `CMD` + `~CMD` +
     payload + `CRC-16/XMODEM` big-endian trailer) against Python's stdlib
     `binascii.crc_hqx` across all supervisor opcodes (`PING`, `STOP`,
     `START`, `SET_MASKS`, `MBOX_SEND`, `MBOX_RECV`, `LOAD_WORDS` for 1..256
     words).
  2. 3-byte `ACK`/`NAK` + status + data reply decoding (`0x06` / `0x15`).
  3. Host-side pin-ownership & engine-state safety guards (DR 0027 / #944
     Curator notes):
       - Secondary-engine commands reject target 0 and out-of-range targets.
       - `SET_MASKS` and `HostSupervisorClient` refuse `uo_mask` bit 0
         (`HOST_TX_UO_MASK = 0x01`, Engine 0's UART TX reply pin) and refuse
         masks that collide with any running sibling engine's `uo_mask` or
         `uio_mask` (unless `check_safety=False` is passed explicitly to
         build raw negative-control frames).
       - `HostSupervisorClient` refuses hot-loading an engine tracked as
         currently running until `stop(target)` is recorded.

Standard library only; registered in `scripts/lint-manifest.txt`.
"""

from __future__ import annotations

import binascii
import sys
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import host_link  # noqa: E402


class HostLinkTests(unittest.TestCase):
    def assert_valid_short_frame(
        self,
        frame: bytes,
        expected_cmd: int,
        expected_arg0: int,
        expected_arg1: int,
    ) -> None:
        self.assertEqual(len(frame), 7)
        self.assertEqual(frame[0], host_link.SYNC_BYTE)
        self.assertEqual(frame[1], expected_cmd)
        self.assertEqual(frame[2], expected_cmd ^ 0xFF)
        self.assertEqual(frame[3], expected_arg0)
        self.assertEqual(frame[4], expected_arg1)
        want_crc = binascii.crc_hqx(frame[1:5], 0x0000)
        got_crc = (frame[5] << 8) | frame[6]
        self.assertEqual(got_crc, want_crc)
        # Residue property relied upon by Engine 0's P1 WCTL CRC_BYTE check:
        self.assertEqual(binascii.crc_hqx(frame[1:], 0x0000), 0x0000)

    def test_short_command_frames_and_crc_residue(self) -> None:
        f_ping = host_link.build_ping_frame(target=2)
        self.assert_valid_short_frame(f_ping, (2 << 4) | host_link.OP_PING, 0x00, 0x00)

        f_stop = host_link.build_stop_frame(target=2)
        self.assert_valid_short_frame(f_stop, (2 << 4) | host_link.OP_STOP, 0x00, 0x00)

        f_start = host_link.build_start_frame(target=3)
        self.assert_valid_short_frame(f_start, (3 << 4) | host_link.OP_START, 0x00, 0x00)

        f_masks = host_link.build_set_masks_frame(target=1, uo_mask=0x80, uio_mask=0x0B)
        self.assert_valid_short_frame(f_masks, (1 << 4) | host_link.OP_SET_MASKS, 0x80, 0x0B)

        f_msend = host_link.build_mbox_send_frame(target=2, data=0xA5)
        self.assert_valid_short_frame(f_msend, (2 << 4) | host_link.OP_MBOX_SEND, 0xA5, 0x00)

        f_mrecv = host_link.build_mbox_recv_frame()
        self.assert_valid_short_frame(f_mrecv, host_link.OP_MBOX_RECV, 0x00, 0x00)

    def test_load_words_frame_1_to_256_words(self) -> None:
        for word_count in (1, 4, 128, 255, 256):
            words = [((0x1000 + i * 0x0103) & 0xFFFF) for i in range(word_count)]
            frame = host_link.build_load_words_frame(target=2, words=words)
            self.assertEqual(len(frame), 7 + 2 * word_count)
            self.assertEqual(frame[0], 0xA5)
            cmd = (2 << 4) | host_link.OP_LOAD_WORDS
            self.assertEqual(frame[1], cmd)
            self.assertEqual(frame[2], cmd ^ 0xFF)
            count_m1 = word_count - 1
            self.assertEqual(frame[3], count_m1)
            self.assertEqual(frame[4], count_m1 ^ 0xFF)
            payload = frame[5:-2]
            decoded_words = [
                (payload[2 * k] << 8) | payload[2 * k + 1] for k in range(word_count)
            ]
            self.assertEqual(decoded_words, words)
            want_crc = binascii.crc_hqx(frame[1:-2], 0x0000)
            got_crc = (frame[-2] << 8) | frame[-1]
            self.assertEqual(got_crc, want_crc)
            self.assertEqual(binascii.crc_hqx(frame[1:], 0x0000), 0x0000)

    def test_load_words_rejects_empty_or_oversized_images(self) -> None:
        with self.assertRaises(ValueError):
            host_link.build_load_words_frame(target=1, words=[])
        with self.assertRaises(ValueError):
            host_link.build_load_words_frame(target=1, words=[0x0000] * 257)
        with self.assertRaises(ValueError):
            host_link.build_load_words_frame(target=1, words=[0x10000])

    def test_target_bounds_and_tx_pin_guard(self) -> None:
        for bad_target in (0, -1, 4):
            with self.assertRaises(ValueError):
                host_link.build_stop_frame(target=bad_target)
            with self.assertRaises(ValueError):
                host_link.build_start_frame(target=bad_target)
            with self.assertRaises(ValueError):
                host_link.build_load_words_frame(target=bad_target, words=[0x0000])
            with self.assertRaises(ValueError):
                host_link.build_set_masks_frame(target=bad_target, uo_mask=0x02, uio_mask=0x00)
            with self.assertRaises(ValueError):
                host_link.build_mbox_send_frame(target=bad_target, data=0x11)

        # Bit 0 of uo_out is Engine 0's UART TX reply pin and must be refused by default
        with self.assertRaises(ValueError):
            host_link.build_set_masks_frame(target=2, uo_mask=0x01, uio_mask=0x00)
        with self.assertRaises(ValueError):
            host_link.build_set_masks_frame(target=2, uo_mask=0x81, uio_mask=0x00)

        # Raw override permits constructing negative-control frames to test on-chip NAK
        raw_steal = host_link.build_set_masks_frame(
            target=2, uo_mask=0x01, uio_mask=0x00, check_safety=False
        )
        self.assert_valid_short_frame(raw_steal, (2 << 4) | host_link.OP_SET_MASKS, 0x01, 0x00)

    def test_client_tracks_running_siblings_and_prevents_pin_steal(self) -> None:
        client = host_link.HostSupervisorClient()
        # Allocate uo_out[7] to Engine 1 and start it
        f_m1 = client.set_masks(1, uo_mask=0x80, uio_mask=0x04)
        self.assertEqual(len(f_m1), 7)
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x01, 0))
        client.start(1)
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x03, 0))

        # Attempting to assign Engine 1's uo_out[7] or uio[2] to Engine 2 while Engine 1 runs MUST fail
        with self.assertRaises(ValueError):
            client.set_masks(2, uo_mask=0x80, uio_mask=0x00)
        with self.assertRaises(ValueError):
            client.set_masks(2, uo_mask=0x10, uio_mask=0x0C)

        # Disjoint pins for Engine 2 succeed
        f_m2 = client.set_masks(2, uo_mask=0x10, uio_mask=0x08)
        self.assertEqual(len(f_m2), 7)
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x03, 0))
        client.start(2)
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x07, 0))

        # Hot-loading Engine 2 while running is refused until Engine 2 is stopped
        with self.assertRaises(ValueError):
            client.load_words(2, [0x10A5, 0xA200])

        client.stop(2)
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x03, 0))
        f_load = client.load_words(2, [0x10A5, 0xA200])
        self.assertEqual(len(f_load), 7 + 4)
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x03, 0))

        # Stopping Engine 1 and releasing its masks allows Engine 3 to take uo_out[7]
        client.stop(1)
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x01, 0))
        client.set_masks(1, uo_mask=0x00, uio_mask=0x00)
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x01, 0))
        f_m3 = client.set_masks(3, uo_mask=0x80, uio_mask=0x00)
        self.assertEqual(len(f_m3), 7)

    def test_rejected_changes_preserve_running_sibling_pins(self) -> None:
        client = host_link.HostSupervisorClient()
        client.set_masks(1, 0x80, 0x04)
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x01, 0))
        client.start(1)
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x03, 0))

        client.stop(1)
        with self.assertRaises(RuntimeError):
            client.ping()
        client.observe(host_link.HostReply(host_link.NAK_BYTE, 0x03, host_link.ERR_BAD_CRC))
        client.set_masks(1, 0, 0)
        client.observe(host_link.HostReply(host_link.NAK_BYTE, 0x03, host_link.ERR_BAD_CRC))

        client.mbox_recv()
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x00, 0))
        with self.assertRaises(ValueError):
            client.load_words(1, [0])
        for uo, uio in [(0x80, 0), (0, 0x04)]:
            with self.assertRaises(ValueError):
                client.set_masks(2, uo, uio)

        # A rejected START reports the live mask. Engine 2 can still be loaded.
        client.start(2)
        client.observe(host_link.HostReply(host_link.NAK_BYTE, 0x03, host_link.ERR_BAD_CRC))
        client.load_words(2, [0])
        client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x03, 0))
        with self.assertRaises(RuntimeError):
            client.observe(host_link.HostReply(host_link.ACK_BYTE, 0x03, 0))

    def test_reply_parsing_and_mbox_helpers(self) -> None:
        ack_rep = host_link.parse_reply(bytes([0x06, 0x83, 0x05]))
        self.assertTrue(ack_rep.ok)
        self.assertEqual(ack_rep.verdict, host_link.ACK_BYTE)
        self.assertEqual(ack_rep.eng_run_mask, 0x03)
        self.assertEqual(ack_rep.cfg_target_eng, 2)
        self.assertEqual(ack_rep.data_byte, 0x05)

        nak_rep = host_link.parse_reply(bytes([0x15, 0x13, host_link.ERR_BAD_CRC]))
        self.assertFalse(nak_rep.ok)
        self.assertEqual(nak_rep.verdict, host_link.NAK_BYTE)
        self.assertEqual(nak_rep.data_byte, host_link.ERR_BAD_CRC)

        mbox_pop = host_link.parse_reply(bytes([0x06, 0x81, 0x00]))
        self.assertTrue(mbox_pop.mbox_inbox0_valid)
        self.assertEqual(mbox_pop.data_byte, 0x00)

        mbox_empty = host_link.parse_reply(bytes([0x06, 0x00, 0x00]))
        self.assertFalse(mbox_empty.mbox_inbox0_valid)

        with self.assertRaises(ValueError):
            host_link.parse_reply(bytes([0x06, 0x01]))
        with self.assertRaises(ValueError):
            host_link.parse_reply(bytes([0x99, 0x01, 0x00]))


if __name__ == "__main__":
    unittest.main()
