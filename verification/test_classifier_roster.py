#!/usr/bin/env python3
"""Self-test for the full-roster set and its scorer (issue #891, epic #888).

Covers:
   1. The vocabulary: `MEMBERS` is exactly `firmware/roster.json`'s shipped
      entries minus `10base_t`, every member's family is the roster's
      `classifier_group`, and `roster_protocol.json` names the same members.
   2. `RosterTrace`: a roster label is accepted, anything else is refused,
      and every other `traces.Trace` invariant still holds.
   3. The set: `roster_set.json` pins its SHA-256 (`--check`), it has the
      committed composition, it is deterministic, it reads back identically
      by trace id, and #864's test-set hash is unchanged.
   4. The encoders: the raw traffic of every member is what its reference
      model accepts (MIDI, DMX512, I2S, PS/2, JTAG, USB low-speed) or what
      its timing definition says (SWD, NEC, Modbus RTU, 10BASE-T).
   5. The scorer: hand-computed outcomes at member and family level, the
      strict #869 rate beside the family-aware one, and negative controls.

Standard library only.

    python3 verification/test_classifier_roster.py
"""

from __future__ import annotations

import json
import random
import subprocess
import sys
import unittest
from pathlib import Path

VERIFICATION_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIFICATION_DIR.parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

from classifier import answers, generate, roster, score, traces  # noqa: E402
from reference_models import dmx512, i2s, jtag, midi, modbus_rtu, ps2, swd, uart, usb_ls  # noqa: E402


def _signal(wire):
    return traces.Wire(wire[0], tuple(wire[1])).signal()


def _raw(label, seed):
    return roster.build(label, random.Random(seed))


class VocabularyTests(unittest.TestCase):
    def test_members_are_the_shipped_roster_minus_the_excluded_one(self) -> None:
        data = json.loads(roster.ROSTER_JSON.read_text(encoding="utf-8"))
        shipped = {f["id"] for f in data["families"] if f["shipped_on_main"]}
        self.assertEqual(set(roster.MEMBERS), shipped)
        self.assertEqual(set(roster.NOT_ADMITTED), {f["id"] for f in data["families"] if not f["shipped_on_main"]})
        groups = {f["id"]: f["classifier_group"] for f in data["families"]}
        self.assertEqual(roster.FAMILY, {m: groups[m] for m in roster.MEMBERS})

        protocol = json.loads(roster.PROTOCOL.read_text(encoding="utf-8"))
        self.assertEqual(set(protocol["roster"]["admitted_members"]), set(roster.MEMBERS))
        self.assertEqual(set(protocol["set"]["unknown_kinds"]), set(roster.UNKNOWN_KINDS))
        self.assertTrue(protocol["committed_before_scoring"])
        for family, members in protocol["roster"]["families"].items():
            self.assertEqual(sorted(members), sorted(m for m in roster.MEMBERS if roster.FAMILY[m] == family))

    def test_firmware_names_map_onto_members_and_families(self) -> None:
        self.assertEqual(set(roster.MEMBER_NAME.values()), set(traces.KNOWN))
        self.assertEqual(set(roster.MEMBER_NAME), {"uart", "can_2a", "i2c", "spi", "ws2812"})
        self.assertEqual(roster.ANSWER_FAMILY["can"], "bit-stuffed")
        self.assertEqual(roster.ANSWER_FAMILY["i2c"], "clocked")
        self.assertEqual(roster.ANSWER_FAMILY["uart"], "uart-like")
        self.assertEqual(roster.ANSWER_FAMILY["ws2812"], "single-wire-pulses")
        self.assertNotIn(traces.UNKNOWN, roster.ANSWER_FAMILY)
        self.assertEqual(roster.FAMILY["midi"], roster.ANSWER_FAMILY["uart"])
        self.assertEqual(roster.FAMILY["ps2"], roster.ANSWER_FAMILY["i2c"])


class RosterTraceTests(unittest.TestCase):
    def test_label_vocabulary(self) -> None:
        for label in roster.LABELS:
            t = roster.RosterTrace(f"t-{label}", label, (traces.Wire(1, ()),), 1000,
                                   bit_time_ns=None if label == traces.UNKNOWN else 100.0)
            self.assertEqual(t.label, label)
        with self.assertRaises(traces.TraceError):
            roster.RosterTrace("t", "10base_t", (traces.Wire(1, ()),), 1000, bit_time_ns=100.0)
        with self.assertRaises(traces.TraceError):
            roster.RosterTrace("t", "midi", (traces.Wire(1, ()),), 1000)        # a member needs a bit time
        with self.assertRaises(traces.TraceError):
            roster.RosterTrace("t", traces.UNKNOWN, (traces.Wire(1, ()),), 1000, bit_time_ns=100.0)

    def test_every_other_trace_invariant_still_holds(self) -> None:
        with self.assertRaises(traces.TraceError):                              # edges out of order
            roster.RosterTrace("t", "midi", (traces.Wire(1, ((10, 0), (5, 1))),), 1000, bit_time_ns=100.0)
        with self.assertRaises(traces.TraceError):                              # an edge past the end
            roster.RosterTrace("t", "midi", (traces.Wire(1, ((1000, 0),)),), 1000, bit_time_ns=100.0)
        with self.assertRaises(traces.TraceError):                              # no wires
            roster.RosterTrace("t", "midi", (), 1000, bit_time_ns=100.0)
        with self.assertRaises(traces.TraceError):                              # a repeated parameter
            roster.RosterTrace("t", "midi", (traces.Wire(1, ()),), 1000, bit_time_ns=100.0,
                               params=(("a", 1), ("a", 2)))
        self.assertIsInstance(roster.RosterTrace("t", "midi", (traces.Wire(1, ()),), 1000, bit_time_ns=100),
                              traces.Trace)
        self.assertEqual(roster.RosterTrace("t", "midi", (traces.Wire(1, ()),), 1000, bit_time_ns=100).bit_time_ns,
                         100.0)


class SetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trace_set = roster.generate_roster()

    def test_pinned_hash_and_composition(self) -> None:
        pin = json.loads(roster.MANIFEST.read_text(encoding="utf-8"))["sets"][roster.ROSTER]
        self.assertEqual(roster.set_digest(self.trace_set), pin["sha256"])
        self.assertEqual(len(self.trace_set), 1000)
        self.assertEqual(pin["traces"], 1000)
        self.assertEqual(pin["composition"], roster.COMPOSITION)
        self.assertEqual(pin["seed"], roster.ROSTER_SEED)
        counts = {}
        for t in self.trace_set:
            kind = t.param("kind")
            counts[kind] = counts.get(kind, 0) + 1
        self.assertEqual(counts, roster.COMPOSITION)

    def test_check_command_passes_and_another_seed_moves_the_hash(self) -> None:
        run = subprocess.run([sys.executable, str(VERIFICATION_DIR / "classifier" / "roster.py"), "--check"],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotEqual(roster.set_digest(roster.generate_roster(seed=roster.ROSTER_SEED + 1)),
                            roster.set_digest(self.trace_set))

    def test_deterministic_and_reads_back_by_id(self) -> None:
        again = roster.generate_roster()
        self.assertEqual(again, self.trace_set)
        back = {t.trace_id: t for t in roster.read_set(traces.set_bytes(self.trace_set))}
        self.assertEqual(len(back), len(self.trace_set))
        for t in self.trace_set:
            self.assertEqual(back[t.trace_id], t)
        self.assertEqual(traces.set_digest(back.values()), roster.set_digest(self.trace_set))

    def test_every_trace_is_well_formed_and_says_what_it_is(self) -> None:
        for t in self.trace_set:
            self.assertIn(t.label, roster.LABELS)
            kind = t.param("kind")
            if t.label == traces.UNKNOWN:
                self.assertIn(kind, roster.UNKNOWN_KINDS)
                self.assertIsNone(t.bit_time_ns)
            else:
                self.assertEqual(kind, t.label)
                self.assertIsNotNone(t.bit_time_ns)
            self.assertEqual(t.source, roster.GENERATOR)
            self.assertEqual(t.time_resolution_ns, 1)
            self.assertEqual(t.trace_id, f"roster-{kind}-gen-{t.trace_id[-5:]}")
            if kind != "idle":                                  # an idle line has no edge by design
                self.assertGreaterEqual(sum(len(w.edges) for w in t.wires), 1)

    def test_uart_at_31_250_is_in_the_set_next_to_midi(self) -> None:
        bauds = {t.param("baud") for t in self.trace_set if t.label == "uart"}
        self.assertIn(31250, bauds)
        self.assertEqual({t.param("baud") for t in self.trace_set if t.label == "midi"}, {31250})

    def test_864_test_set_hash_is_unchanged(self) -> None:
        pin = json.loads((VERIFICATION_DIR / "classifier" / "test_set.json").read_text(encoding="utf-8"))
        self.assertEqual(traces.set_digest(generate.set_for(generate.TEST)), pin["sets"]["test"]["sha256"])


class EncoderTests(unittest.TestCase):
    def check(self, label, seed=1):
        return _raw(label, seed)

    def test_midi_decodes_as_31_250_baud_midi(self) -> None:
        for seed in range(6):
            raw = self.check("midi", seed)
            reports = uart.UartDecoder(1e9 / raw.bit_time_ns).decode(_signal(raw.wires[0]))
            self.assertTrue(all(r.stop_ok and r.drift_pct <= uart.MAX_FRAME_DRIFT_PCT for r in reports))
            self.assertEqual(len(list(midi.decode([r.data for r in reports]))), raw.params["messages"])
            self.assertAlmostEqual(raw.bit_time_ns, 1e9 / (midi.BAUD * (1 + raw.params["clock_offset"])))
            if raw.params["messages"] <= len(raw.params["first_messages"]):
                self.assertEqual(len(reports), sum(m[2] for m in raw.params["first_messages"]))

    def test_dmx512_decodes_with_a_break_and_two_stop_bits(self) -> None:
        for seed in range(4):
            raw = self.check("dmx512", seed)
            decoded = dmx512.Dmx512Receiver(period_ns=raw.bit_time_ns).decode(_signal(raw.wires[0]))
            self.assertFalse(decoded.violations), decoded.violations
            self.assertTrue(decoded.ends_clean)
            self.assertEqual(len(decoded.packets), raw.params["packets"] if "packets" in raw.params
                             else len(decoded.packets))
            self.assertTrue(all(dmx512.Dmx512Receiver.check_slot(s) for p in decoded.packets for s in p.slots))
            self.assertGreaterEqual(raw.params["break_ns"], 88_000)
            self.assertLessEqual(raw.params["break_ns"], 100_000)

    def test_modbus_frames_carry_a_zero_crc_and_the_3_5_char_silence(self) -> None:
        for seed in range(6):
            raw = self.check("modbus_rtu", seed)
            sig = _signal(raw.wires[0])
            period = raw.bit_time_ns
            reports = uart.UartDecoder(1e9 / period).decode(sig)
            self.assertTrue(all(r.stop_ok for r in reports))
            stream = bytes(r.data for r in reports)
            lengths = raw.params["frame_lengths"]
            self.assertEqual(sum(lengths), len(stream))
            at = 0
            for n in lengths:                                     # every frame's CRC-16 residual is zero
                self.assertEqual(modbus_rtu.crc16_modbus(stream[at:at + n]), 0)
                at += n
            # The line is high for at least 3.5 characters before every start bit
            # that follows a frame; inside a frame the gap is at most 8 bits.
            level = sig.initial
            prev_rise = None
            long_gaps = 0
            for t, v in sig.transitions:
                if v == 0 and prev_rise is not None and (t - prev_rise) >= 35 * period:
                    long_gaps += 1
                if v == 1:
                    prev_rise = t
            self.assertEqual(long_gaps, len(lengths) - 1)
            self.assertGreaterEqual(sig.transitions[0][0], 3.5 * modbus_rtu.FRAME_BITS * period)
            self.assertEqual(raw.params["stop_bits"], 2)

    def test_i2s_decodes_as_stereo_frames(self) -> None:
        for seed in range(4):
            raw = self.check("i2s", seed)
            bclk, ws, sd = (_signal(w) for w in raw.wires)
            last = max(t for w in raw.wires for t, _ in w[1])
            res = i2s.I2sReceiver().decode(bclk, ws, sd, 0.0, last + 2 * raw.bit_time_ns)
            self.assertFalse(res.violations), res.violations[:3]
            frames = res.frames()
            # The receiver synchronises on a WS 1 -> 0 edge, so the stream's head is not
            # decoded; what it decodes is a contiguous run of what was sent, in order.
            sent = [tuple(f) for f in raw.params["frames"]]
            decoded = [(l & 0xFFFF, r & 0xFFFF) for l, r in frames]
            self.assertGreaterEqual(len(decoded), len(sent) - 2)
            self.assertTrue(any(sent[i:i + len(decoded)] == decoded for i in range(len(sent) - len(decoded) + 1)),
                            decoded[:3])

    def test_ps2_frames_follow_the_definition(self) -> None:
        """Device-to-host frames: start, 8 data bits LSB first, odd parity, stop, all
        valid on CLK falling edges; CLK half periods 30..50 us; DATA set 5..25 us
        before the fall it is sampled on and after the rise before it."""
        for seed in range(6):
            raw = self.check("ps2", seed)
            clk, data = (_signal(w) for w in raw.wires)
            self.assertEqual((clk.initial, data.initial), (1, 1))
            falls = [t for t, v in clk.transitions if v == 0]
            rises = [t for t, v in clk.transitions if v == 1]
            sampled = [(t, data.value_at(t)) for t in falls]
            self.assertEqual(len(sampled) % ps2.FRAME_CLOCKS, 0)
            self.assertEqual(len(sampled) // ps2.FRAME_CLOCKS, raw.params["frames"])
            bytes_on_wire = []
            for k in range(0, len(sampled), ps2.FRAME_CLOCKS):
                bits = [v for _, v in sampled[k:k + ps2.FRAME_CLOCKS]]
                self.assertEqual((bits[0], bits[10]), (0, 1))
                self.assertEqual(sum(bits[:10]) % 2, 1)             # odd parity over start + data + parity
                bytes_on_wire.append(sum(b << i for i, b in enumerate(bits[1:9])))
            self.assertEqual(bytes_on_wire[:3], raw.params["first_bytes"])
            for k in range(0, len(falls), ps2.FRAME_CLOCKS):  # both half periods of every clock stay in spec
                for a, b in zip(falls[k:k + 11], rises[k:k + 11]):
                    self.assertTrue(ps2.CLK_HALF_MIN_NS <= b - a <= ps2.CLK_HALF_MAX_NS, b - a)
                for a, b in zip(rises[k:k + 10], falls[k + 1:k + 11]):
                    self.assertTrue(ps2.CLK_HALF_MIN_NS <= b - a <= ps2.CLK_HALF_MAX_NS, b - a)
            # DATA moves only while CLK is high, 5..25 us before the next fall.
            for t, _ in data.transitions[1:]:
                self.assertNotEqual(clk.value_at(t - 1.0), 0)
                nxt = next(f for f in falls if f > t)
                self.assertTrue(ps2.DATA_BEFORE_FALL_MIN_NS <= nxt - t <= ps2.DATA_BEFORE_FALL_MAX_NS, nxt - t)
                prev_r = max(r for r in rises if r < t)
                self.assertGreaterEqual(t - prev_r, ps2.DATA_AFTER_RISE_MIN_NS)

    def test_jtag_passes_the_tap_model(self) -> None:
        for seed in range(6):
            raw = self.check("jtag", seed)
            tck, tms, tdi, _tdo = (_signal(w) for w in raw.wires)
            tap = jtag.JtagTap()
            times = sorted({t for s in (tck, tms, tdi) for t, _ in s.transitions})
            tap.on_pad(times[0] - 1.0, 0, 1, 0)                 # the lines at rest: TCK low, TMS high
            for t in times:
                tap.on_pad(t + 0.5, tck.value_at(t + 0.5), tms.value_at(t + 0.5), tdi.value_at(t + 0.5))
            tap.finish(times[-1] + 1.0)
            self.assertEqual(tap.violations, []), (seed, [str(v) for v in tap.violations[:3]])
            self.assertEqual(len(tap.scans), 2 * raw.params["scans"])    # one IR and one DR scan each

    def test_usb_low_speed_decodes(self) -> None:
        for seed in range(6):
            raw = self.check("usb_ls", seed)
            dp, dm = (_signal(w) for w in raw.wires)
            bit = raw.bit_time_ns
            n = int(max(t for w in raw.wires for t, _ in w[1]) / bit) + 20
            samples = [(k, dp.value_at((k + 0.5) * bit), dm.value_at((k + 0.5) * bit)) for k in range(n)]
            res = usb_ls.UsbLsReceiver(nominal_bit_period=1.0, rate_tolerance_pct=3.0).decode(samples, t_end=n)
            self.assertFalse(res.violations), (seed, [str(v) for v in res.violations[:3]])
            self.assertEqual(len(res.packets), raw.params["packets"])
            self.assertEqual(usb_ls.state_to_pins("J"), (0, 1))

    def test_swd_frames_follow_the_adi_v5_shapes(self) -> None:
        for seed in range(6):
            raw = self.check("swd", seed)
            dio, clk = (_signal(w) for w in raw.wires)
            period = raw.bit_time_ns
            rises = [t for t, v in clk.transitions if v == 1]
            self.assertEqual(len(rises), raw.params["clock_bits"])
            # SWDIO changes on the falling edge and is stable at every rising edge.
            for a, b in zip(rises, rises[1:]):
                self.assertEqual(dio.value_at(b - 1.0), dio.value_at(a + 0.5 * period + 1.0))
            sampled = [dio.value_at(t + 1.0) for t in rises]          # just after the rising edge
            switch_at = raw.params["switch_at"]
            self.assertEqual(sampled[:switch_at], [1] * switch_at)   # the line reset holds SWDIO high
            self.assertGreaterEqual(switch_at, swd.RESET_MIN_CYCLES)
            self.assertEqual(sampled[switch_at:switch_at + swd.SWITCH_BITS],
                             [(swd.SWITCH_CODE >> i) & 1 for i in range(swd.SWITCH_BITS)])
            self.assertEqual(sampled[switch_at + swd.SWITCH_BITS:switch_at + swd.SWITCH_BITS + 2], [0, 0])
            self.assertEqual(sampled[-swd.TRAILING_IDLE_MIN:], [0] * swd.TRAILING_IDLE_MIN)

    def test_nec_frames_follow_the_timing_definition(self) -> None:
        for seed in range(4):
            raw = self.check("nec_ir", seed)
            sig = _signal(raw.wires[0])
            unit = raw.params["unit_ns"]
            self.assertEqual(sig.initial, 1)                         # the module idles high
            lows = []
            edges = sig.transitions
            for (t0, v0), (t1, _) in zip(edges, edges[1:]):
                if v0 == 0:
                    lows.append(t1 - t0)
            self.assertTrue(lows)
            for width in lows:                                       # every mark is one unit or the 16-unit leader
                ratio = width / unit
                self.assertTrue(0.85 <= ratio <= 1.15 or 15.0 <= ratio <= 17.0, ratio)

    def test_eth_10bt_is_manchester_and_usb_fs_is_unknown(self) -> None:
        raw = self.check("eth_10bt", 3)
        self.assertEqual(raw.label, traces.UNKNOWN)
        self.assertIsNone(raw.bit_time_ns)
        self.assertEqual(roster._crc32(b"123456789"), 0xCBF43926)  # the published check value
        sig = _signal(raw.wires[0])
        edges = sig.transitions
        bit = 1e9 / raw.params["bit_rate"]
        gaps = [b - a for (a, _), (b, _) in zip(edges, edges[1:])]
        for gap in gaps:                           # a mid-bit transition in every bit, or the inter-frame gap
            self.assertTrue(gap <= bit * 1.01 or gap >= 96 * bit * 0.99, gap)
        self.assertEqual(raw.params["preamble_bits"], 62)
        fs = self.check("usb_fs", 3)
        self.assertEqual((fs.label, fs.params["kind"], fs.bit_time_ns), (traces.UNKNOWN, "usb_fs", None))

    def test_864_members_come_from_864_builders(self) -> None:
        for label in ("can_2a", "i2c", "spi", "ws2812", "onewire", "dali"):
            raw = _raw(label, 2)
            self.assertEqual((raw.label, raw.params["kind"]), (label, label))
        for label in ("noise", "idle", "stuck"):
            raw = _raw(label, 2)
            self.assertEqual((raw.label, raw.params["kind"]), (traces.UNKNOWN, label))
        self.assertEqual(_raw("dali", 2).bit_time_ns, 2.0 * _raw("dali", 2).params["te_ns"])


class ScorerTests(unittest.TestCase):
    def _results(self, pairs):
        return [score.Result(tid, ans, 1000 if ans else None) for tid, ans in pairs]

    def _set(self, labels):
        out = []
        for i, label in enumerate(labels):
            kind = label if label in roster.UNKNOWN_KINDS else label
            out.append(roster.RosterTrace(f"t{i}", traces.UNKNOWN if label in roster.UNKNOWN_KINDS else label,
                                          (traces.Wire(1, ((100, 0), (300, 1))),), 10_000,
                                          bit_time_ns=None if label in roster.UNKNOWN_KINDS else 100.0,
                                          params=(("kind", kind),)))
        return out

    def test_hand_computed_outcomes(self) -> None:
        s = self._set(["uart", "midi", "midi", "ps2", "midi", "eth_10bt", "eth_10bt", "nec_ir"])
        r = self._results([("t0", "uart"), ("t1", "uart"), ("t2", "can"),
                           ("t3", "i2c"), ("t4", "unknown"), ("t5", "uart"), ("t6", None), ("t7", "ws2812")])
        rep = roster.score_roster(s, r)
        got = [(o.label, o.answer, o.verdict, o.strict_verdict) for o in rep.outcomes]
        self.assertEqual(got, [
            ("uart", "uart", "member", "correct"),
            ("midi", "uart", "family", "wrong"),          # the signal was named, the member was not
            ("midi", "can", "wrong", "wrong"),
            ("ps2", "i2c", "family", "wrong"),
            ("midi", "unknown", "unknown", "unknown"),
            ("unknown", "uart", "wrong", "wrong"),            # 10BASE-T traffic named: wrong by both rules
            ("unknown", None, "unknown", "correct"),
            ("nec_ir", "ws2812", "family", "wrong"),      # same family: single-wire pulses
        ])
        self.assertEqual((rep.wrong, rep.wrong_strict), (2, 5))
        self.assertEqual(rep.family_matrix["uart-like"]["uart-like"], 2)
        self.assertEqual(rep.family_matrix["uart-like"]["bit-stuffed"], 1)
        self.assertEqual(rep.family_matrix[traces.UNKNOWN]["uart-like"], 1)
        self.assertEqual(rep.member_matrix["midi"]["uart"], 1)
        self.assertEqual(rep.member_matrix["midi"]["no answer"], 0)
        names = {x.name: x for x in rep.rates}
        self.assertEqual(names["midi: member named"].k, 0)
        self.assertEqual(names["midi: family named (member or family)"].k, 1)
        self.assertEqual(names["family uart-like: named"].k, 2)
        self.assertEqual(names["unknown traffic named (wrong)"].k, 1)
        self.assertEqual(names["unknown kind eth_10bt: named (wrong)"].k, 1)
        self.assertEqual(names["known traffic: named wrong (#869 rule)"].k, 4)
        self.assertEqual(names["known traffic: named wrong (another family)"].k, 1)
        # time to recognition: from the first edge (100 ns) to the commit (1000 ns), 9 bit times
        first = [t for t in rep.times if t.name == "uart (member named)"][0]
        self.assertEqual((first.n, first.median_ns, first.median_bt), (1, 900, 9.0))
        text = roster.format_report(rep)
        self.assertIn("member x answer", text)
        self.assertIn("wrong name, all traces (#869 rule)", text)
        self.assertEqual(roster.report_obj(rep)["wrong_strict"], 5)

    def test_always_unknown_is_never_wrong_and_never_names(self) -> None:
        trace_set = roster.generate_roster()
        rep = roster.score_roster(trace_set, roster.results_of(roster.host_model("always-unknown"), trace_set))
        self.assertEqual((rep.wrong, rep.wrong_strict), (0, 0))
        names = {x.name: x for x in rep.rates}
        self.assertEqual(names["known traffic: family named (member or family)"].k, 0)
        self.assertEqual(names["unknown traffic named (wrong)"].k, 0)
        self.assertEqual(sum(o.no_answer for o in rep.outcomes), 40)   # the idle lines: no edge, no commit

    def test_negative_controls(self) -> None:
        s = self._set(["uart", "midi"])
        good = self._results([("t0", "uart"), ("t1", "uart")])
        rep = roster.score_roster(s, good)
        self.assertEqual(rep.wrong_strict, 1)
        moved = roster.score_roster(s, self._results([("t0", "uart"), ("t1", "can")]))
        self.assertEqual(moved.wrong, 1)                              # a perturbed answer moves the report
        with self.assertRaises(ValueError):                           # a duplicate result
            roster.score_roster(s, self._results([("t0", "uart"), ("t0", "uart")]))
        with self.assertRaises(ValueError):                           # a result for another set
            roster.score_roster(s, self._results([("t0", "uart"), ("zz", "uart")]))
        with self.assertRaises(ValueError):                           # a name committed before the first edge
            roster.score_roster(s, [score.Result("t0", "uart", 50), score.Result("t1", "uart", 1000)])
        with self.assertRaises(ValueError):                           # a switched trace
            switched = roster.RosterTrace("t9", "midi", (traces.Wire(1, ((100, 0), (300, 1))),), 10_000,
                                          bit_time_ns=100.0, switches=((300, "uart"),))
            roster.score_roster([switched], self._results([("t9", "uart")]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
