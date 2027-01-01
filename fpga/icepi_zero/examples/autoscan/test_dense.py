"""Run python3 -m autoscan.test_dense from fpga/icepi_zero/examples."""
from random import Random
import unittest

from . import can_loopback, dense
from .common import Wave
from .detect import identify
from .digital import can_frame
from reference_models import can_2a


class DenseTraffic(unittest.TestCase):
    def test_compact_matrix(self):
        for (label, jitter, rate), counts in dense.score().items():
            with self.subTest(label=label, jitter=jitter, rate=rate):
                if label == "bad_crc":
                    # A generic pulse description is not a named wire protocol.
                    self.assertLessEqual(set(counts), {"unidentified", "pulses"})
                else:
                    self.assertEqual(counts, {label: 32 if label == "uart" else 36})

    def test_all_standard_identifiers_empty_frame(self):
        # Cover short headers, sparse transitions and terminal stuffing.
        rng = Random(8041)
        for identifier in range(2048):
            for ack in (False, True):
                bits = dense.packet(identifier, b"", ack=ack)
                w = dense.wire(bits, 1_000_000, 3900, .004, .04, rng)
                match = can_frame(w, w.runs())
                self.assertTrue(match and match.crc_ok, (identifier, ack))
                self.assertIn(f"0x{identifier:03X}, 0 bytes", match.evidence)

    def test_last_level_does_not_prove_a_duration(self):
        events = dense.wire(dense.packet(1, b"", ack=False), 500_000, 610)
        self.assertIn("if the final high", identify(events)["can_2a"])
        short = Wave(1, events.events[:-1])
        self.assertNotIn("can_2a", identify(short))

    def test_mandatory_stuff_bit_and_delimiter(self):
        bits = dense.packet(9, b"")
        self.assertEqual(bits[-16:-9], [0]*5 + [1, 1])
        for index in (-11, -10):
            corrupt = bits.copy()
            del corrupt[index]
            self.assertNotIn("can_2a", identify(dense.wire(corrupt, 500_000, 4000)))
        self.assertIn("can_2a", identify(dense.wire(bits, 500_000, 4000)))

    def test_ack_and_next_frame(self):
        for ack in (True, False):
            for gap in (3, 41):
                bits = dense.packet(0x318, b"\x00\xff", ack) + [1]*gap + dense.packet(0x213, b"\xe7")
                found = identify(dense.wire(bits, 125_000, 151))
                self.assertIn("0x318, 2 bytes", found["can_2a"])

    def test_sender_peer_loopback(self):
        # FE, FF, 00, 01, 02. The final request needs a recessive stuff bit.
        self.assertEqual(can_loopback.check(5), {1: 1})

    def test_sender_and_peer_terminal_stuffing(self):
        counts = [0, 0]
        for identifier in (0x321, 0x322):
            for value in range(256):
                data = bytes([value])
                body, tail = can_2a.encode_frame(identifier, data)
                short, _ = can_2a.encode_frame(identifier, data, terminal_stuff=False)
                if short == body:
                    continue
                counts[body[-1]] += 1
                for ack in (False, True):
                    with self.subTest(identifier=identifier, value=value, ack=ack):
                        tail[1] = int(not ack)
                        valid = dense.wire(body + tail, 125_000, 800)
                        self.assertIn("can_2a", identify(valid))
                        flipped = dense.wire(short + [1-body[-1]] + tail, 125_000, 800)
                        self.assertFalse(identify(flipped))
                        omitted = dense.wire(short + tail, 125_000, 800)
                        if not ack and body[-1]:
                            # No ACK edge bounds the final high run. The
                            # valid and malformed captures are identical.
                            self.assertEqual(omitted, valid)
                            self.assertIn("if the final high", identify(omitted)["can_2a"])
                        else:
                            self.assertFalse(identify(omitted))
        self.assertEqual(counts, [7, 8])

    def test_bad_crc_does_not_fall_through_to_serial(self):
        # At a shared bit period a damaged frame can accidentally satisfy
        # 8N1 stop tests. Check each bit of a re-stuffed CRC independently.
        for flip in range(15):
            for ack in (True, False):
                bits = dense.packet(0x1E3, b"\x13\xaa\x00\xff", ack, flip)
                labels = set(identify(dense.wire(bits, 1_000_000, 400)))
                self.assertFalse(labels & {"can_2a", "uart"})


if __name__ == "__main__":
    unittest.main()
