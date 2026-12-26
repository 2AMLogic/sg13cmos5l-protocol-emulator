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

from reference_models.can_node import ERROR_PASSIVE_AT, CanNode, run_alone  # noqa: E402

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
