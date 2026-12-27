#!/usr/bin/env python3
"""Simulator-free self-test of `reference_models/can_node.py` (issue #870).

Expected results come from the ISO 11898-1 / Bosch CAN 2.0B fault-confinement
rules, not from the model: a node nobody acknowledges counts an ACK error and
adds 8 to its transmit error counter; an error-active node's flag is six
dominant bits and its next SOF comes eleven bit times after the flag (error
delimiter 8 + intermission 3); at 128 the node is error passive, its flag is
six recessive bits, suspend transmission follows, and the counter stops
moving while its passive flag is not overruled; one acknowledged frame takes
the counter down by one. Two nodes on one wired-AND bus exchange a frame: the
listener samples the ACK slot itself and drives it dominant, the transmitter
sees it, and a dominant level where a transmitter sends recessive is a bit
error. Run by `npm run lint`. Stdlib only.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from reference_models.can_2a import CanReceiver, destuff_bits, encode_frame  # noqa: E402
from reference_models.can_node import ERROR_PASSIVE_AT, CanNode, run_alone  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

PER_NS = 8016.0  # the node's own bit period: +0.2 % from a nominal 8000 ns


def bits_of(node: CanNode, n_bits: int) -> str:
    """The levels the node drives for its next `n_bits` bits, alone on the bus."""
    out = []
    while len(out) < n_bits:
        ev = node.pop_event()
        assert ev is not None
        kind, _t, _value = ev
        node.fire(kind, node.txd if kind == "sample" else None)
        if kind == "start":
            out.append(str(node.value))
    return "".join(out)


def runs(bits: str) -> list[tuple[str, int]]:
    out = []
    for b in bits:
        if out and out[-1][0] == b:
            out[-1] = (b, out[-1][1] + 1)
        else:
            out.append((b, 1))
    return out


def talk(nodes: list[CanNode], t_end_ns: float) -> None:
    """Step nodes sharing a wired-AND bus until `t_end_ns`."""
    bus = 1
    while True:
        pending = [(n.pop_event(), n) for n in nodes]
        assert any(ev is not None for ev, _n in pending), "a node stopped scheduling bits"
        pending = [(ev, n) for ev, n in pending if ev is not None and ev[1] <= t_end_ns]
        if not pending:
            return
        (kind, t_ns, _value), node = min(pending, key=lambda p: p[0][1])
        if kind == "start":
            node.fire("start", None)
            new = 1
            for n in nodes:
                new &= n.txd
            if new != bus:
                bus = new
                for n in nodes:
                    n.on_edge(t_ns, new)
        else:
            node.fire("sample", bus)


def lone(tec: int) -> CanNode:
    node = CanNode(PER_NS, tec=tec)
    node.queue.append((0x321, b"\xfe"))
    node.start(0.0)
    return node


class LoneNode(unittest.TestCase):
    def test_error_active_flag_and_eleven_bit_gap(self):
        node = lone(0)
        seq = bits_of(node, 70)
        # SOF..CRC (44 stuffed bits), CRC delimiter, ACK slot, then the flag
        self.assertTrue(seq[46:52] == "000000", seq[40:60])
        gap = runs(seq[52:])
        self.assertEqual(gap[0], ("1", 11), gap)
        self.assertEqual(seq[63], "0", "the next SOF follows the intermission")
        self.assertEqual([d.kind for d in node.log if d.kind != "started"],
                         ["attempt", "ack_error", "error_flag", "attempt"])
        self.assertEqual(node.tec, 8)

    def test_counts_to_error_passive_and_stays(self):
        node = lone(0)
        flags = ERROR_PASSIVE_AT // 8 + 3
        while len([d for d in node.log if d.kind == "error_flag"]) < flags:
            bits_of(node, 64)
        kinds = [d.detail["passive"] for d in node.log if d.kind == "error_flag"]
        self.assertEqual(kinds, [False] * 16 + [True] * 3, kinds)
        self.assertEqual(node.tec, 128, "the counter stops at 128 while nobody overrules the passive flag")

    def test_error_passive_flag_and_suspend_transmission(self):
        node = lone(128)
        seq = bits_of(node, 80)
        # after the ACK slot: passive flag 6 + delimiter 8 + intermission 3 + suspend 8
        self.assertEqual(seq[44:46], "11")
        self.assertEqual(runs(seq[45:])[0], ("1", 26))
        self.assertEqual(seq[71], "0")
        self.assertEqual(node.tec, 128)
        self.assertTrue(all(d.detail["passive"] for d in node.log if d.kind == "error_flag"))

    def test_passive_ack_error_counts_only_if_flag_is_overridden(self):
        # recessive bits after the sixth sample until the next SOF: the flag
        # ends only after six equal levels, so a late dominant stretches it
        for dominant_at, quiet in ((None, 19), (0, 20), (5, 25)):
            with self.subTest(dominant_at=dominant_at):
                node = lone(128)
                self.assertEqual(bits_of(node, 46)[-2:], "11")  # CRC delimiter, ACK
                node.fire("sample", 1)
                for bit in range(6):
                    node.fire("start", None)
                    self.assertEqual(node.txd, 1)
                    node.fire("sample", int(bit != dominant_at))
                self.assertEqual(bits_of(node, quiet + 1), "1" * quiet + "0")
                self.assertEqual(node.attempts, 2)
                self.assertEqual(node.tec, 128 if dominant_at is None else 136)

    def test_suspend_is_judged_at_the_end_of_intermission(self):
        # the sixteenth unanswered frame takes TEC 120 to 128: its own retry
        # is already suspended (44 + CRC del + ACK + flag 6 + 8 + 3 + 8 = 71)
        node = lone(120)
        self.assertEqual(bits_of(node, 72)[71], "0")
        self.assertEqual(node.attempts, 2)

    def test_passive_sender_suspends_after_a_successful_frame(self):
        for tec, gap in ((100, 0), (130, 8)):
            with self.subTest(tec=tec):
                a = lone(tec)
                a.queue.append((0x321, b"\xfe"))
                b = CanNode(PER_NS)
                b.start(0.0)
                talk([a, b], 200 * PER_NS)
                first, second = [d.t_ns for d in a.log if d.kind == "attempt"]
                # 44 stuffed + 10 tail + 3 intermission = 57 bits
                self.assertAlmostEqual((second - first) / PER_NS, 57 + gap, delta=0.5)

    def test_run_alone_matches_the_bit_view(self):
        node = lone(128)
        edges = run_alone(node, 71 * PER_NS * 2.5)
        first = [(t, lvl) for t, lvl in edges if t < 71 * PER_NS]
        second = [(t - 71 * PER_NS, lvl) for t, lvl in edges if 71 * PER_NS <= t < 2 * 71 * PER_NS]
        self.assertEqual(first[0][1], 0)
        self.assertEqual(second, first, "every attempt is the same 71 bits")
        period = 71 * PER_NS
        sof = [t for t, lvl in edges if lvl == 0 and abs(t / period - round(t / period)) < 1e-6]
        self.assertEqual(sof[:3], [0.0, period, 2 * period])
        self.assertEqual([d.t_ns for d in node.log if d.kind == "attempt"][:3],
                         [0.0, period - 0.25 * PER_NS, 2 * period - 0.25 * PER_NS],
                         "a decision is logged at the sample of the bit before it")


class TwoNodes(unittest.TestCase):
    def test_idle_listener_syncs_on_both_sides_of_its_sample(self):
        # The listener's eleventh sample is at 86,172 ns, next bit at 88,176 ns.
        for start in (84_000, 86_400):
            with self.subTest(start=start):
                listener = CanNode(PER_NS)
                listener.start(0)
                sender = CanNode(8000)
                sender.queue.append((0x322, b"\xff"))
                sender.start(start)
                talk([listener, sender], start + 60 * PER_NS)
                self.assertEqual(listener.received, [(0x322, [0xFF])], listener.log)
                self.assertEqual(sender.sent, [(0x322, [0xFF])], sender.log)
                self.assertEqual(sender.unacknowledged, 0)

    def test_stuff_bit_after_final_crc_bit(self):
        # Hand-stuffed 0x322 [0x26], CRC-15 0x0BDF. The last five ones
        # require a dominant bit before the recessive CRC delimiter.
        body = "0011001000100000100100100110000101111011111"
        wire, tail = encode_frame(0x322, b"\x26")
        self.assertEqual(wire, [int(b) for b in body + "0"])
        self.assertEqual(tail, [1] * 10)
        for stuff in ("0", ""):
            with self.subTest(stuff=stuff):
                bits = body + stuff + "1" * 13
                # A passive listener will release the bus on a stuff error,
                # so its error flag cannot look like an ACK.
                listener = CanNode(PER_NS, rec=128)
                listener.start(0)
                signal = Signal(1, name="can")
                for i, bit in enumerate(bits):
                    signal.add(i * PER_NS, int(bit))
                    listener.fire("start", None)
                    if i == len(body) + len(stuff) + 1:
                        self.assertEqual(listener.txd, int(not stuff))
                    listener.fire("sample", int(bit) & listener.txd)
                result = CanReceiver(PER_NS).decode(signal, 0, len(bits) * PER_NS)
                if stuff:
                    self.assertEqual(listener.received, [(0x322, [0x26])])
                    self.assertEqual(result.violations, [])
                    self.assertEqual(result.frames[0].ack_slot_level, 1)
                    self.assertTrue(result.frames[0].crc_ok)
                else:
                    self.assertEqual(listener.received, [])
                    self.assertIn("stuff_error", [d.kind for d in listener.log])
                    self.assertEqual(result.frames[0].stuff_error_at, len(body))

    def test_dominant_in_first_two_intermission_bits_is_not_a_sof(self):
        # 0x321 [0xFE] is 44 stuffed bits + 10 tail: intermission is bits 54..56
        for bit, overload in ((54, True), (55, True), (56, False), (57, False)):
            with self.subTest(bit=bit):
                a = CanNode(PER_NS)
                a.queue.append((0x321, b"\xfe"))
                b = CanNode(PER_NS)
                a.start(0.0)
                b.start(0.0)
                talk([a, b], bit * PER_NS - 1)
                early = CanNode(PER_NS)
                early.queue.append((0x322, b"\xff"))
                early.start(bit * PER_NS)
                talk([a, b, early], (bit + 60) * PER_NS)
                for listener in (a, b):
                    kinds = [d.kind for d in listener.log]
                    self.assertEqual("overload_flag" in kinds, overload, listener.log)
                    if overload:
                        self.assertNotIn((0x322, [0xFF]), listener.received)
                    else:
                        self.assertIn((0x322, [0xFF]), listener.received)
                if overload:
                    self.assertEqual(early.log[2].kind, "bit_error", early.log)

    @staticmethod
    def _hear(wire: list[int]) -> tuple[CanNode, str]:
        """Feed a lone listener `wire` then idle; return it and what it drove."""
        listener = CanNode(PER_NS)
        listener.start(0.0)
        driven = []
        for bit in wire + [1] * 40:
            listener.fire("start", None)
            driven.append(str(listener.txd))
            listener.fire("sample", bit & listener.txd)
        return listener, "".join(driven)

    def test_remote_header_with_a_payload_is_not_acknowledged(self):
        for rtr in (0, 1):
            with self.subTest(rtr=rtr):
                wire, tail = encode_frame(0x322, b"\xff", rtr=rtr)
                node, driven = self._hear(wire + tail)
                if rtr:
                    self.assertEqual(node.received, [], node.log)
                    self.assertNotIn("ack", [d.kind for d in node.log])
                    self.assertEqual(driven[len(wire) + 1], "1")
                else:
                    self.assertEqual(node.received, [(0x322, [0xFF])])
                    self.assertEqual(driven[len(wire) + 1], "0")

    def test_crc_error_is_not_acknowledged_and_flags_after_the_ack_delimiter(self):
        wire, tail = encode_frame(0x322, b"\xff")
        bad = wire[:-2] + [1 - wire[-2]] + wire[-1:]
        self.assertEqual(destuff_bits(bad)[1], None, "the corrupted vector is still well stuffed")
        node, driven = self._hear(bad + tail)
        self.assertIn("crc_error", [d.kind for d in node.log], node.log)
        self.assertEqual(node.received, [])
        flag_at = len(bad) + 3          # CRC delimiter, ACK slot, ACK delimiter
        self.assertEqual(driven[:flag_at], "1" * flag_at)
        self.assertEqual(driven[flag_at:flag_at + 7], "0000001")
        self.assertEqual(node.rec, 1)

    def test_listener_acknowledges_and_transmitter_sees_it(self):
        a = CanNode(PER_NS, tec=127)
        a.queue.append((0x321, b"\xfe"))
        b = CanNode(PER_NS * 0.998)        # a different clock
        a.start(0.0)
        b.start(0.0)
        talk([a, b], 60 * PER_NS)
        self.assertEqual([d.kind for d in a.log], ["started", "attempt", "ack_ok"])
        self.assertEqual(a.tec, 126)
        self.assertEqual(b.received, [(0x321, [0xFE])])
        self.assertEqual(b.rec, 0)
        self.assertEqual(a.sent, [(0x321, [254])])

    def test_reply_is_acknowledged_by_the_first_transmitter(self):
        a = CanNode(PER_NS, tec=127)
        a.queue.append((0x321, b"\xfe"))
        b = CanNode(PER_NS * 0.998)
        a.start(0.0)
        b.start(0.0)
        talk([a, b], 60 * PER_NS)
        b.queue.append((0x322, b"\xff"))   # now the listener has a reply to send
        talk([a, b], 160 * PER_NS)
        self.assertEqual(a.sent, [(0x321, [254])])
        self.assertEqual(b.sent, [(0x322, [255])])
        self.assertEqual(a.received, [(0x322, [255])])
        self.assertEqual(b.received, [(0x321, [254])])

    def test_a_dominant_level_under_a_recessive_bit_is_a_bit_error(self):
        a = CanNode(PER_NS, tec=0)
        a.queue.append((0x321, b"\xfe"))
        a.start(0.0)
        bits_of(a, 8)
        jam = CanNode(PER_NS, tec=0)
        jam.queue.append((0x7FF, b"\x00"))
        jam.start(a.now_ns + 0.3 * PER_NS)  # starts talking in the middle of a's frame
        talk([a, jam], 30 * PER_NS)
        self.assertIn("bit_error", [d.kind for d in a.log])
        self.assertEqual(a.tec, 8)
        self.assertEqual(a.sent, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
