"""Independent roster labels, encoder cross-checks and scoring guards (#891)."""

import ast
import inspect
import sys
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from unittest.mock import patch

from classifier import independent_roster as ir
from classifier import independent_traffic, roster, roster_members, traces
from reference_models import (
    can_2a, dali, dmx512, ethernet_10bt, i2c, i2s, jtag, midi, modbus_rtu,
    onewire, ps2, swd, uart, usb_ls,
)


class IndependentRoster(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = ir.pinned_set()

    def kind(self, name):
        return (r for r in self.rows if r.param("kind") == name)

    def test_manifest_and_labels(self):
        self.assertEqual(len(self.rows), 1000)
        self.assertEqual(Counter(t.param("kind") for t in self.rows), roster.COMPOSITION)
        self.assertEqual(len({t.waveform() for t in self.rows}), len(self.rows))
        for t in self.rows:
            kind = t.param("kind")
            self.assertEqual(t.source, "independent")
            self.assertEqual(t.label, traces.UNKNOWN if kind in roster.UNKNOWN_KINDS else kind)
            self.assertEqual(t.waveform().first_edge_ns() is None, kind == "idle")
            self.assertTrue(t.trace_id.startswith(f"{ir.SPLIT}-{kind}-"))
        self.assertTrue(all(t.wires[0].edges[-1][1] == 0 for t in self.kind("stuck")))

    def test_changed_trace_refused_before_either_score(self):
        rows = self.rows.copy()
        rows[0] = replace(rows[0], duration_ns=rows[0].duration_ns + 1)
        for args in (["--check"], ["--check", "--results", "not-read.jsonl"]):
            with patch.object(ir, "generate", return_value=rows), patch.object(ir, "replay") as replay:
                with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
                    self.assertEqual(ir.main(args), 1)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("independent roster set moved", err.getvalue())
                replay.assert_not_called()

    def test_decisions_include_family_only_errors_and_silence(self):
        def grade(answers):
            rows = [roster_members.MemberResult(t.trace_id, a, None if a is None else t.duration_ns - 1)
                    for t, a in zip(self.rows, answers)]
            return ir.decisions(roster_members.score_members(self.rows, rows))

        exact = [t.label for t in self.rows]
        self.assertTrue(grade(["midi"] * 10 + exact[10:])["wrong_names_pass"])
        self.assertFalse(grade(["midi"] * 11 + exact[11:])["wrong_names_pass"])
        self.assertFalse(grade([None] * 25 + exact[25:])["below_half_exact"])
        miss = grade(["midi"] * 50 + exact[50:])
        self.assertEqual(miss["below_half_exact"], ["uart"])
        self.assertFalse(miss["never_recognized"])
        abstain = grade([traces.UNKNOWN] * len(exact))
        self.assertTrue(abstain["wrong_names_pass"])
        self.assertEqual(abstain["below_half_family"], list(roster.FAMILIES))
        self.assertEqual(abstain["never_recognized"], list(roster.MEMBERS))

    def test_no_training_encoder(self):
        tree = ast.parse(inspect.getsource(independent_traffic))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertTrue(all(a.name in sys.stdlib_module_names for a in node.names))
            elif isinstance(node, ast.ImportFrom):
                if node.module == "classifier":
                    self.assertEqual({a.name for a in node.names}, {"independent_source"})
                else:
                    self.assertIn(node.module, sys.stdlib_module_names)
        with patch.object(roster, "generate_roster", side_effect=AssertionError):
            self.assertEqual(ir.generate(), self.rows)

    def test_out_of_roster_protocols_and_usb_ls(self):
        for t in self.kind("eth_10bt"):
            a, b = t.waveform().signals()
            times = sorted({k for s in (a, b) for k, _ in s.transitions})
            frame, error = ethernet_10bt.decode([(k * 1000, a.value_at(k), b.value_at(k)) for k in times])
            self.assertEqual((len(frame), error), (64, 0))
        for kind, hz in (("usb_ls", 1_500_000), ("usb_fs", 12_000_000)):
            for t in self.kind(kind):
                p, m = t.waveform().signals()
                if kind == "usb_fs":
                    p, m = m, p
                self.assertEqual((p.initial, m.initial), (0, 1))
                times = sorted({0, *(k for s in (p, m) for k, _ in s.transitions)})
                rx = usb_ls.UsbLsReceiver(nominal_bit_period=1e9 / hz, rate_tolerance_pct=2.0)
                res = rx.decode([(k, p.value_at(k), m.value_at(k)) for k in times], t_end=t.duration_ns)
                self.assertFalse(res.violations, t.trace_id)
                self.assertEqual([pkt.pid_name for pkt in res.packets], ["IN", "NAK"])

    def test_serial_and_pulse_frames(self):
        for kind in ("midi", "modbus_rtu"):
            for t in self.kind(kind):
                frames = uart.UartDecoder(1e9 / t.bit_time_ns).decode(t.wires[0].signal())
                data = bytes(f.data for f in frames)
                self.assertTrue(all(f.stop_ok for f in frames))
                self.assertEqual(tuple(data), t.param("octets"))
                if kind == "midi":
                    self.assertEqual(len(list(midi.decode(data))) * 3, len(data))
                else:
                    self.assertEqual(modbus_rtu.crc16_modbus(data), 0)
        for t in self.kind("dmx512"):
            result = dmx512.Dmx512Receiver().decode(t.wires[0].signal())
            self.assertFalse(result.violations)
            self.assertEqual(len(result.packets), 1)
            self.assertTrue(result.ends_clean)
        for t in self.kind("can_2a"):
            result = can_2a.CanReceiver(t.bit_time_ns).decode(t.wires[0].signal(), 0, t.duration_ns)
            self.assertFalse(result.violations)
            frame, = result.frames
            self.assertTrue(frame.crc_ok)
            self.assertEqual((frame.can_id, tuple(frame.data)), (t.param("identifier"), t.param("data")))
        for t in self.kind("onewire"):
            self.assertEqual(onewire.crc8(t.param("rom")), 0)
        for t in self.kind("dali"):
            te = t.bit_time_ns / 2
            cells = [t.wires[0].level_at((i + 8.5) * te) for i in range(34)]
            self.assertEqual(dali.decode_forward(cells), t.param("word"))

    def test_clocked_frames(self):
        for t in self.kind("i2c"):
            result = i2c.check_transfer(*t.waveform().signals(), 0, t.duration_ns, fast_mode=t.bit_time_ns < 10_000)
            self.assertTrue(result.ok, result)
            self.assertEqual((result.address << 1 | result.read_bit, *result.data_bytes), t.param("octets"))
            self.assertTrue(all(result.acks))
        for t in self.kind("ps2"):
            clk, data = t.waveform().signals()
            times = sorted({0, *(k for s in (clk, data) for k, _ in s.transitions)})
            snaps = [ps2.Snap(k, clk.value_at(k), data.value_at(k)) for k in times]
            result = ps2.check(snaps, t.duration_ns)
            self.assertFalse(result.violations)
            self.assertEqual(tuple(f.byte for f in result.complete("dev->host")), t.param("octets"))
        for t in self.kind("i2s"):
            res = i2s.I2sReceiver().decode(*t.waveform().signals(), 0, t.duration_ns)
            self.assertFalse(res.violations)
            self.assertEqual(tuple(w.value(16) for w in res.words), t.param("samples")[1:-1])
        for t in self.kind("jtag"):
            clk, ms, di, do = t.waveform().signals()
            tap = jtag.JtagTap(ir_length=4, idcode=t.param("idcode"))
            tap.on_pad(0, 0, 1, 0)
            for k, level in clk.transitions:
                if level and tap.state == jtag.SHIFT_DR:
                    self.assertEqual(do.value_at(k), tap.drive)
                tap.on_pad(k, level, ms.value_at(k), di.value_at(k))
            tap.finish(t.duration_ns)
            self.assertFalse(tap.violations)
            self.assertEqual([s.instruction for s in tap.scans], ["IDCODE"])
        for t in self.kind("swd"):
            clk, dio = t.waveform().signals()
            target = swd.SwdTarget(ap=swd.MemAp(idcode=t.param("idcode")))
            target.on_pad(0, 0, 1, True)
            turn = 56 + 16 + 56 + 8 + 8
            i = 0
            for k, level in clk.transitions:
                i += 1 - level
                host = not turn <= i < turn + 38
                if level and not host:
                    self.assertEqual(dio.value_at(k), 1 if target.drive is None else target.drive)
                target.on_pad(k, level, dio.value_at(k), host)
            target.finish(t.duration_ns)
            self.assertTrue(target.connected)
            self.assertFalse(target.violations)


if __name__ == "__main__":
    unittest.main()
