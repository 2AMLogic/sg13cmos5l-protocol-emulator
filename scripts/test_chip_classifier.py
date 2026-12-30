#!/usr/bin/env python3
"""The two board tools beside `follow_demo.py`: timing sweep and on-chip classifier."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "fpga/icepi_zero"), str(ROOT / "scripts")]
import chip_classifier as K  # noqa: E402
import gapless_uart as G  # noqa: E402
import timing_sweep as T  # noqa: E402
from test_follow_demo import record, reply  # noqa: E402

F = K.F


class SweepTest(unittest.TestCase):
    def test_nominal_scale_changes_nothing(self):
        for kind in T.NOMINAL:
            self.assertEqual(T.bit_cycles(kind, T.assemble(T.source(kind, 1.0))), T.NOMINAL[kind], kind)

    def test_scaled_senders_have_the_bit_time_they_claim(self):
        for kind, scale, cycles in (("uart", 0.95, 1237), ("can", 1.0025, 401), ("spi", 0.5, 158), ("ws2812", 1.25, 73)):
            self.assertEqual(T.bit_cycles(kind, T.assemble(T.source(kind, scale))), cycles, kind)

    def test_order_has_every_cell_and_no_protocol_twice_in_a_row(self):
        cells = ["uart:1", "uart:2", "can:1", "spi:1"]
        got = T.order(cells, 9, 5)
        self.assertEqual({c: got.count(c) for c in cells}, dict.fromkeys(cells, 9))
        self.assertFalse([1 for a, b in zip(got, got[1:]) if a.split(":")[0] == b.split(":")[0]])
        self.assertEqual(got, T.order(cells, 9, 5))


class GaplessTest(unittest.TestCase):
    def test_every_start_bit_follows_a_stop_bit_directly(self):
        for bit in (108, 434, 1302):
            words = G.program(bit, G.TEXT)
            for first in (0, 63):              # 63: the table's end comes at once
                G.check(words, bit, first)

    def test_the_check_notices_a_pause(self):
        words = G.program(434, G.TEXT)
        with self.assertRaises(AssertionError):
            G.check(words, 433)


class SimExecTest(unittest.TestCase):
    def test_a_sender_that_never_entered_run_is_not_scored(self):
        exec_a = bytes([0, K.R.CMD_EXEC, 0, 0x72, 0x61])
        cur = K.R._ByteCursor(bytes(4) + bytes.fromhex("5aa00872610001"), "Board A")  # CRC mismatch
        board_b = K.R._ByteCursor(bytes(8), "Board B")
        var = Mock(start=Mock(return_value=([], [(exec_a, 7)])))
        with patch.object(K.R, "_run_twoboard_iverilog_script", return_value=(cur, board_b)), \
                patch.object(K, "a_setup", return_value=[]), patch.object(K, "b_setup", return_value=[]), \
                patch.object(K.C, "decode_ping", return_value=(0, 0, 0)), patch.object(K.F, "values"), \
                patch.object(K.F, "check_reply"), self.assertRaisesRegex(RuntimeError, "Board A EXEC"):
            list(K.run_sim(var, ["spi:1.0"], 1))


class AnswerTest(unittest.TestCase):
    def test_time_runs_from_the_first_edge(self):
        got = K.answer(reply([record(1000, 8, 0), record(5000, 4, 0), record(80000, 0, 6)]))
        self.assertEqual(got, ("spi", 75000 - F.LINK_NS, 0, []))

    def test_unknown_no_answer_and_later_answers(self):
        self.assertEqual(K.answer(reply([record(0, 8, 0), record(20, 4, 0), record(90000, 0, 7)]))[0], "unknown")
        self.assertIsNone(K.answer(reply([record(0, 8, 0), record(20, 4, 0)]))[0])
        got = K.answer(reply([record(0, 8, 0), record(20, 4, 0), record(90000, 0, 2), record(990000, 0, 4)]))
        self.assertEqual((got[0], got[3]), ("uart", [4]))

    def test_log_without_the_marker_is_refused(self):
        with self.assertRaises(RuntimeError):
            K.answer(reply([record(0, 4, 0)]))
        with self.assertRaises(RuntimeError):
            K.answer(reply([]))

    def test_held_and_in_transit_names_are_not_fresh_answers(self):
        # The second status arrived after the edge, but the peer set it before
        # the edge. Neither that status nor the held SPI name can win.
        events = [record(0, 8, 0), record(10000, 0, 6), record(50000, 4, 6),
                  record(50200, 0, 2), record(90000, 0, 4)]
        self.assertEqual(K.answer(reply(events[:-1])), (None, None, 0, []))
        self.assertEqual(K.answer(reply(events)), ("can", 40000 - F.LINK_NS, 0, []))

    def test_report_counts_every_signal(self):
        logs = [[record(0, 8, 0), record(20, 4, 0), record(90000, 0, s)] for s in (6, 6, 4, 7)]
        logs += [[record(0, 8, 0), record(10000, 0, 6), record(50000, 4, 6)],
                 [record(0, 8, 0), record(10000, 0, 6)]]
        rows = [{"type": "header"}] + [{"type": "signal", "n": i, "cell": "spi:1.0", "link_errors": 1, "log_reply": reply(x).hex()}
                                       for i, x in enumerate(logs)]
        with tempfile.TemporaryDirectory() as tmp:
            run, var = Path(tmp) / "run.jsonl", Path(tmp) / "variants.json"
            run.write_text("\n".join(map(json.dumps, rows)))
            var.write_text(json.dumps({"spi:1.0": dict(kind="spi", scale=1.0, real_scale=1.0, bit_cycles=318, words=[0])}))
            text = K.report([run], T.Variants(var))
        self.assertIn("Signals 6, named 2, wrong name 1, unknown 1, no answer 1, no edge 1;", text)
        self.assertIn("link errors 6", text)
        self.assertIn("| spi | 100.00 | 157.2 | 6 | 2 | 1 | 1 | 1 | 1 | 89 / 89 |", text)

    def test_capture_validates_the_last_retry_before_archiving(self):
        good = reply([record(0, 8, 0), record(20, 4, 0), record(90000, 0, 2)])
        damaged = bytearray(good)
        damaged[-2] ^= 4                         # changes the reported UART name to SPI
        for last in (bytes(damaged), good):
            with self.subTest(valid_last=last == good), tempfile.TemporaryDirectory() as tmp:
                run = Path(tmp) / "run.jsonl"
                var = Mock()
                var.v = {"uart:1.0": dict(kind="uart", scale=1.0, real_scale=1.0, bit_cycles=1302)}
                exec_cmd = F.C.encode_exec(0x1234, 0)
                switch = [(exec_cmd, 7)]
                var.start.return_value = ([], switch)
                link = F.Link.__new__(F.Link)
                link.read_log = Mock(side_effect=[bytes(damaged), bytes(damaged), last])
                link.resync = Mock()
                link.all = Mock(side_effect=lambda cmds: [
                    b"\x5a\xa0\x03\x12\x34\x00\x00" if cmd == exec_cmd else
                    b"\x5a\x87" + bytes(6) for cmd, _ in cmds
                ])
                with patch.object(F, "Link", return_value=link), patch.object(K.time, "sleep"):
                    if last == good:
                        K.run_a("mock", var, ["uart:1.0"], 1, 0, run, {})
                        self.assertIn("Signals 1, named 1, wrong name 0", K.report([run], var))
                        saved = json.loads(run.read_text().splitlines()[1])
                        self.assertEqual(saved["log_reply"], good.hex())
                        saved["log_reply"] = bytes(damaged).hex()
                        run.write_text(json.dumps(saved) + "\n")
                        with self.assertRaisesRegex(RuntimeError, "log reply damaged"):
                            K.report([run], var)
                    else:
                        with self.assertRaisesRegex(RuntimeError, "log reply damaged"):
                            K.run_a("mock", var, ["uart:1.0"], 1, 0, run, {})
                        self.assertEqual(list(K.rows([run])), [])
                self.assertEqual(link.read_log.call_count, 3)
                self.assertEqual(link.resync.call_count, 2)

    def test_legacy_archive_requires_explicit_opt_in(self):
        raw = reply([record(0, 8, 0), record(20, 4, 0), record(90000, 0, 2)])
        row = dict(type="signal", n=0, cell="uart:1.0", link_errors=0, log=raw[4:-1].hex())
        var = Mock()
        var.v = {"uart:1.0": dict(kind="uart", scale=1.0, real_scale=1.0, bit_cycles=1302)}
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run.jsonl"
            run.write_text(json.dumps(row) + "\n")
            with self.assertRaisesRegex(RuntimeError, "lacks its original READ_TRACE reply"):
                K.report([run], var)
            text = K.report([run], var, allow_legacy_payload=True)
            self.assertIn("Signals 1, named 1, wrong name 0", text)
            self.assertIn("1 signals lack the original wire checksum", text)

    def test_raw_setup_requires_mode_confirmation_on_each_board(self):
        for board, raw_flags in (("A", 0x07), ("B", 0x0b)):
            with self.subTest(board=board), tempfile.TemporaryDirectory() as tmp, patch.object(K.R, "open_serial_port") as port:
                ser = port.return_value.__enter__.return_value

                def legacy_read(size):
                    cmd = ser.write.call_args.args[0]
                    if cmd[1] == K.R.CMD_PING:
                        return b"\x5a\x81ICP2\x03\x60"
                    if cmd[1] == F.CMD_SET_LINK:
                        return b"\x5a\x86\x03"
                    return bytes([0x5a, cmd[1] | 0x80]) + bytes(size - 2)

                ser.read.side_effect = legacy_read
                capture = Path(tmp) / "capture.jsonl"
                with self.assertRaisesRegex(RuntimeError, f"requested 0x{raw_flags:02x}, bridge applied 0x03"):
                    if board == "A":
                        K.run_a("mock", None, [], 1, 0, capture, {}, raw=True)
                    else:
                        K.setup_b("mock", raw=True)
                self.assertFalse(capture.exists())
                self.assertEqual(ser.write.call_args.args[0], bytes([0xa5, F.CMD_SET_LINK, raw_flags]))

    def test_board_b_gets_all_four_programs(self):
        cmds = K.b_setup()
        self.assertEqual(len(cmds), 5 + 4 + 1)
        self.assertNotEqual(K.b_setup(raw=True)[2], cmds[2])

    def test_board_b_checks_capacity_before_reset_and_run_before_ready(self):
        for features, status in ((0x20, 3), (0x60, 1), (0x60, 2), (0x60, 3)):
            with self.subTest(features=features, status=status), patch.object(K.R, "open_serial_port") as port:
                ser = port.return_value.__enter__.return_value

                def read(size):
                    cmd = ser.write.call_args.args[0]
                    if cmd[1] == K.R.CMD_PING:
                        return b"\x5a\x81ICP2" + bytes([3, features])
                    if cmd[1] == F.CMD_SET_LINK:
                        return bytes([0x5a, 0x86, cmd[2]])
                    if cmd[1] == K.R.CMD_EXEC:
                        return bytes([0x5a, 0xa0, status]) + cmd[3:5] + bytes(2)
                    return bytes([0x5a, cmd[1] | 0x80]) + bytes(size - 2)

                ser.read.side_effect = read
                with redirect_stdout(io.StringIO()) as output:
                    if features == 0x20:
                        with self.assertRaisesRegex(ValueError, "256-word bank"):
                            K.setup_b("mock")
                        ser.write.assert_called_once_with(K.C.encode_ping())
                    elif status != 3:
                        message = "did not enter RUN" if status == 1 else "CRC check failed"
                        with self.assertRaisesRegex(RuntimeError, message):
                            K.setup_b("mock")
                    else:
                        K.setup_b("mock")
                        self.assertEqual(json.loads(output.getvalue())["board_b"], "running")
                        continue
                    self.assertEqual(output.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
