#!/usr/bin/env python3
"""Stdlib unit tests for `fpga/icepi_zero/run_fpga_twoboard_txn.py` (`swd_lanelink_probe`).

Verifies:
  1. `swd_lanelink_probe` is distinctly named (`image_name == "swd_lanelink_probe"`,
     never `"swd_probe"`), states its exact `156,250 Hz` (`156.25 kHz`, `320`
     clocks/bit) `SWCLK` rate, explicitly sets `stands_for_stock_swd_probe_speed
     = False`, discloses `lane_link.v`'s `24`-clock (`480 ns`) frame delay, and
     has a different SHA-256 from stock `host_txn.SwdRequest.build_image()`.
  2. `grade_lanelink_swd_waveform` decodes request, ACK, 32-bit data, and parity
     directly from `SWDIO` at the pins via `verification/reference_models/swd.py`,
     requires the exact `SWCLK` rising-edge count (`402` for 6-transfer `OK`
     read/write, `323` for 5-transfer `WAIT`/`FAULT`), compares the wire-decoded
     word against the probe's strobed word, and rejects electrical/timing mutants.
  3. All 12 committed physical two-board captures (`4` I2C + `8` SWD) regrade
     clean, and **all 12** reject every damage test (`2`-record middle cut,
     `1` flipped wire `SWDIO`/`SDA` bit with strobes untouched, and half-trace
     truncation — `36/36` damage mutants + cross-capture swap rejected).
"""

from __future__ import annotations

import io
import json
import operator
import sys
import tempfile
import unittest
from functools import reduce
from pathlib import Path
from typing import List
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for _p in (SCRIPT_DIR, REPO_ROOT / "fpga" / "icepi_zero", REPO_ROOT / "firmware" / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import host_txn  # noqa: E402
import run_fpga_host_txn as fpga_txn  # noqa: E402
import run_fpga_twoboard_txn as tw_txn  # noqa: E402
import run_icepi_zero as runner  # noqa: E402

COMMITTED_TRACE_DIR = (
    REPO_ROOT
    / "verification"
    / "records"
    / "fpga-twoboard-host-txn"
    / "artifacts"
    / "20261229-003818-10fbb5c"
    / "traces"
)


def _flip_one_swd_wire_bit(label: str, raw_rle: List[List[int]]) -> List[List[int]]:
    """Flip exactly ONE `SWDIO` (`W2`) bit on the wire at a `SWCLK` rising edge,
    leaving all `uo_out` nibble strobes completely untouched.

    - For `OK` reads (`402` rises): flip bit 7 of `RDBUFF` (transfer #6 starts at
      rise `118 + 5*46 + 1 = 349`, 1-indexed; data bits are rises `361..392`,
      so rise `368` is data bit 7) on `b2a` (`uio_oe ^ 0x04`).
    - For `OK` writes (`402` rises): flip bit 7 of `DRW` write data (transfer #5
      starts at rise `118 + 4*46 + 1 = 303`, write data bits are rises
      `316..347`, so rise `323` is write data bit 7) on `out_hi` & `a2b`
      (`uio_out ^ 0x04`, `uio_oe ^ 0x40`).
    - For `WAIT`/`FAULT` (`323` rises): flip `ACK[0]` of transfer #5 (it starts at
      rise `303`, request `303..310`, turn `311`, `ACK` `312..314`) on `b2a` (`uio_oe ^ 0x04`).
    """
    out = [list(r) for r in raw_rle]
    target_rise = 312 if ("wait" in label or "fault" in label) else (368 if "read" in label or "verify" in label else 323)
    rises = 0
    prev_clk = None
    flipped = False
    for row in out:
        oe_hi = (row[2] >> 4) & 0x0F
        out_hi = row[2] & 0x0F
        if not ((oe_hi >> 3) & 1):
            continue
        swclk = (out_hi >> 3) & 1
        if prev_clk == 0 and swclk == 1:
            rises += 1
            if rises == target_rise:
                host_dio_oe = bool((oe_hi >> 2) & 1)
                if host_dio_oe:
                    row[2] ^= 0x04  # flip Board A's driven SWDIO (`dut_uio_out[6]`)
                    row[1] ^= 0x40  # flip `a2b[2]` monitor bit
                else:
                    row[1] ^= 0x04  # flip Board B's target SWDIO (`b2a[2]`)
                flipped = True
                break
        prev_clk = swclk
    assert flipped, f"failed to locate target_rise={target_rise} in {label}"
    return out


def _flip_one_i2c_wire_bit(label: str, raw_rle: List[List[int]]) -> List[List[int]]:
    """Flip `SDA` (`W3`, bit 3 of `a2b`/`b2a`) during one `SCL` (`W2`, bit 2) high pulse,
    leaving all `uo_out` nibble strobes completely untouched.

    - For `i2c_unmapped_addr_nack` (only 9 `SCL` high pulses): flip `SDA` on `SCL`
      high pulse #7 (address bit 1, flipping `0x51` -> `0x53` on the wire while
      strobes still report `0x01` NACK).
    - For `OK` I2C write+read transfers: flip `SDA` on the target-driven read byte's
      bit 2 (`SCL` high pulse #25, inside the first read byte after `9` addr + `9`
      write + `9` repeated-START addr -> pulse #22 is bit 5 of first read byte),
      corrupting the wire read byte while strobes still report the uncorrupted byte.
    """
    out = [list(r) for r in raw_rle]
    target_scl_high = 7 if "nack" in label else 22
    scl_highs = 0
    prev_scl = 1
    flipped = False
    for idx, row in enumerate(out):
        a2b = (row[1] >> 4) & 0x0F
        b2a = row[1] & 0x0F
        bus = a2b & b2a
        scl = (bus >> 2) & 1
        if prev_scl == 0 and scl == 1:
            scl_highs += 1
            if scl_highs == target_scl_high:
                # Flip SDA (`W3`, bit 3) across the entire current SCL-high window
                j = idx
                while j < len(out):
                    a2 = (out[j][1] >> 4) & 0x0F
                    b2 = out[j][1] & 0x0F
                    if (((a2 & b2) >> 2) & 1) == 0:
                        break
                    sda_now = ((a2 & b2) >> 3) & 1
                    if sda_now == 1:
                        # Pull SDA low via b2a bit 3
                        out[j][1] &= ~0x08
                    else:
                        # Release both a2b bit 3 and b2a bit 3 high (and out_hi bit 3 if driven)
                        out[j][1] |= 0x88
                        out[j][2] &= ~0x80
                    j += 1
                flipped = True
                break
        prev_scl = scl
    assert flipped, f"failed to locate target_scl_high={target_scl_high} in {label}"
    return out


class RunFpgaTwoboardTxnUnitTest(unittest.TestCase):
    def test_swd_lanelink_probe_distinct_identity_and_rate_disclosure(self) -> None:
        for req in (
            host_txn.SwdRequest("read", 0x20000004),
            host_txn.SwdRequest("write", 0x20000004, 0xCAFEBABE),
        ):
            stock = req.build_image()
            slow = tw_txn.build_swd_lanelink_probe_image(req)
            self.assertEqual(slow.image_name, "swd_lanelink_probe")
            self.assertNotEqual(slow.image_name, "swd_probe")
            self.assertEqual(slow.swclk_hz, 156_250)
            self.assertEqual(slow.clocks_per_bit, 320)
            self.assertEqual(slow.half_period_clocks, 160)
            self.assertLessEqual(len(slow.words), 256)
            self.assertNotEqual(slow.sha256, stock.sha256)
            self.assertIn("lane_link.v", slow.disclosure)
            self.assertIn("480 ns", slow.disclosure)
            self.assertIn("156.25 kHz", slow.disclosure)

    def test_grade_lanelink_swd_waveform_electrical_and_strobe_mismatch_mutants(self) -> None:
        doc = json.loads((COMMITTED_TRACE_DIR / "swd_read_addr04_cafebabe.json").read_text(encoding="utf-8"))
        recs = [runner.RleRecord(*row) for row in doc["rle"]]
        req = host_txn.SwdRequest("read", 0x20000004)
        reply = fpga_txn.extract_lanelink_strobed_reply(recs)
        decoded = fpga_txn.decode_host_txn_outcome("swd", host_txn.SWD_READ_SLOTS, reply)

        grade = tw_txn.grade_lanelink_swd_waveform(recs, req=req, decoded=decoded)
        self.assertEqual(grade["violations"], 0)
        self.assertEqual(grade["swclk_rises"], 402)
        self.assertEqual(grade["wire_rdbuff_word"], "0xcafebabe")

        # Mutant 1: strobed word disagrees with wire-decoded SWDIO RDBUFF word
        wrong_strobe = dict(decoded, word="0xcafebabf")
        with self.assertRaises(AssertionError):
            tw_txn.grade_lanelink_swd_waveform(recs, req=req, decoded=wrong_strobe)

        # Mutant 2: silent target (`b2a` forced to 0xF)
        silent = [runner.RleRecord(r.run_cycles, (r.uio_oe & 0xF0) | 0x0F, r.uio_out, r.uo_out) for r in recs]
        with self.assertRaises(AssertionError):
            tw_txn.grade_lanelink_swd_waveform(silent, req=req, decoded=decoded)

        # Mutant 3: target pulls SWCLK (`W3`, bit 3 of `b2a`) low
        bad_clk = list(recs)
        bad_clk[10] = runner.RleRecord(bad_clk[10].run_cycles, bad_clk[10].uio_oe & ~0x08, bad_clk[10].uio_out, bad_clk[10].uo_out)
        with self.assertRaises(AssertionError):
            tw_txn.grade_lanelink_swd_waveform(bad_clk, req=req, decoded=decoded)

        # Mutant 4: host/target SWDIO contention (host drives SWDIO high while target pulls `b2a[2]` low)
        contend = list(recs)
        contend[20] = runner.RleRecord(contend[20].run_cycles, 0x7B, 0xD4, 0)
        with self.assertRaises(AssertionError):
            tw_txn.grade_lanelink_swd_waveform(contend, req=req, decoded=decoded)

        # Mutant 5: un-slowed SWCLK half-period (10 clocks < 140-clock lane_link budget)
        fast = list(recs)
        for idx, r in enumerate(fast):
            if ((r.uio_out >> 7) & 1) and ((r.uio_out >> 3) & 1) and r.run_cycles >= 150:
                fast[idx] = runner.RleRecord(10, r.uio_oe, r.uio_out, r.uo_out)
                break
        with self.assertRaises(AssertionError):
            tw_txn.grade_lanelink_swd_waveform(fast, req=req, decoded=decoded)

    def test_regrade_all_12_physical_traces_and_reject_all_36_damage_mutants(self) -> None:
        rows = tw_txn.regrade_twoboard_traces(COMMITTED_TRACE_DIR, protocol="all")
        self.assertEqual(len(rows), 12)
        by_lbl = {r["label"]: r for r in rows}
        self.assertEqual(by_lbl["i2c_write_read_2b"]["decoded"]["data_hex"], ["0xa5", "0xa5"])
        self.assertEqual(by_lbl["i2c_clock_stretch_513cyc"]["waveform_grade"]["stretched_clocks"], 1)
        self.assertEqual(by_lbl["swd_read_addr04_cafebabe"]["waveform_grade"]["wire_rdbuff_word"], "0xcafebabe")
        self.assertEqual(by_lbl["swd_read_addr04_0ddb00da"]["waveform_grade"]["wire_rdbuff_word"], "0x0ddb00da")
        self.assertEqual(by_lbl["swd_verify_addr08_intact"]["waveform_grade"]["wire_rdbuff_word"], "0x12345678")
        self.assertEqual(by_lbl["swd_wait_aperture_addr0400"]["waveform_grade"]["swclk_rises"], 323)
        self.assertEqual(by_lbl["swd_fault_unmapped_30000000"]["waveform_grade"]["swclk_rises"], 323)

        all_trace_files = sorted(COMMITTED_TRACE_DIR.glob("*.json"))
        self.assertEqual(len(all_trace_files), 12)
        base_docs = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in all_trace_files}

        def _assert_mutant_fails(target_file: str, mutated_rle: List[List[int]], kind: str) -> None:
            proto = "i2c" if target_file.startswith("i2c_") else "swd"
            with tempfile.TemporaryDirectory() as tmp:
                tdir = Path(tmp)
                for fname, doc in base_docs.items():
                    copy_doc = dict(doc)
                    if fname == target_file:
                        copy_doc["rle"] = mutated_rle
                    (tdir / fname).write_text(json.dumps(copy_doc), encoding="utf-8")
                with self.assertRaises(
                    (AssertionError, ValueError, host_txn.ResultError),
                    msg=f"{target_file} unexpectedly passed under {kind}",
                ):
                    tw_txn.regrade_twoboard_traces(tdir, protocol=proto)

        for fname, doc in base_docs.items():
            rle = doc["rle"]
            mid = len(rle) // 2
            # 1. Cut two records from the middle (12/12 traces)
            _assert_mutant_fails(fname, rle[:mid] + rle[mid + 2 :], "2-record middle cut")
            # 2. Flip one wire data/ACK bit without touching strobes (12/12 traces)
            flipped = (
                _flip_one_i2c_wire_bit(doc["label"], rle)
                if fname.startswith("i2c_")
                else _flip_one_swd_wire_bit(doc["label"], rle)
            )
            _assert_mutant_fails(fname, flipped, "1-bit wire flip")
            # 3. Truncate trace at half length (12/12 traces)
            _assert_mutant_fails(fname, rle[:mid], "half-trace truncation")

        # 4. Cross-capture swap (swapping two valid SWD read captures must fail)
        _assert_mutant_fails(
            "swd_read_addr04_cafebabe.json",
            base_docs["swd_read_addr04_0ddb00da.json"]["rle"],
            "cross-capture read swap",
        )


class ReleaseLaneLinkTest(unittest.TestCase):
    runners = (tw_txn.run_twoboard_i2c_lanelink_hardware, tw_txn.run_twoboard_swd_lanelink_hardware)
    i2c_clis = ((fpga_txn.main, []), (tw_txn.main, ["--protocol", "i2c"]))
    release = [runner.HostBridgeCodec.encode_soft_reset(True), bytes([0xA5, tw_txn.CMD_SET_LINK, 0]),
               runner.HostBridgeCodec.encode_set_bench(0)]

    class Port:
        def __init__(self):
            self.commands = []
            self.fail_release = False
            self.exec_status = 0x03
            self.stage_count_delta = 0
            self.record_count = 0

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def reset_input_buffer(self):
            pass

        def write(self, cmd):
            self.commands.append(bytes(cmd))

        def reset_output_buffer(self):
            pass

        def read(self, n):
            cmd = self.commands[-1]
            cmd_set_cfg = runner.HostBridgeCodec.encode_set_cfg()[1]
            header = bytes([0x5A, cmd[1] | 0x80])
            if cmd[1] == runner.CMD_PING:
                return header + b"ICP2" + bytes([1, runner.PING_CAP_1024_WORD_BANKS])
            if cmd[1] == runner.CMD_STAGE_PROG:
                count = int.from_bytes(cmd[2:4], "big") + self.stage_count_delta
                return header + count.to_bytes(2, "big") + runner.compute_bytes_crc16(cmd[4:]).to_bytes(2, "big")
            if cmd[1] == runner.CMD_EXEC:
                return header + bytes([self.exec_status]) + cmd[3:5] + self.record_count.to_bytes(2, "big")
            if cmd[1] == cmd_set_cfg:
                return header + cmd[2:5]
            if self.fail_release and cmd == bytes([0xA5, tw_txn.CMD_SET_LINK, 0]):
                raise OSError("link release failed")
            return header + cmd[2:3]

    def test_i2c_clis_release_started_target_when_host_port_cannot_open(self):
        for cli, options in self.i2c_clis:
            target = self.Port()

            def open_port(port, **kwargs):
                if port == "a":
                    raise OSError("board A offline")
                return target

            with self.subTest(cli=cli.__module__), mock.patch.object(runner, "open_serial_port", open_port):
                with self.assertRaisesRegex(OSError, "board A offline"):
                    cli(["--port-a", "a", "--port-b", "b", *options])
                self.assertEqual(target.commands[-4][1], runner.CMD_EXEC)
                self.assertEqual(target.commands[-3:], self.release)

    def test_i2c_clis_reject_bad_stage_and_exec_on_either_board(self):
        failures = (
            ("stage_count_delta", 1, "STAGE_PROG"),
            ("exec_status", 0x01, "did not enter RUN"),
            ("exec_status", 0x02, "CRC check failed"),
            ("exec_status", 0x0B, "did not enter RUN"),
        )
        for cli, options in self.i2c_clis:
            for invalid_port in ("a", "b"):
                for attr, value, error in failures:
                    boards = {port: self.Port() for port in ("a", "b")}
                    setattr(boards[invalid_port], attr, value)
                    with self.subTest(cli=cli.__module__, board=invalid_port, attr=attr, value=value):
                        with mock.patch.object(runner, "open_serial_port", side_effect=lambda port, **_: boards[port]) as opened:
                            with self.assertRaisesRegex(RuntimeError, f"Board {invalid_port.upper()}.*{error}"):
                                cli(["--port-a", "a", "--port-b", "b", *options])
                        self.assertEqual(opened.call_count, 1 if invalid_port == "b" else 2)
                        self.assertEqual(boards[invalid_port].commands[-3:], self.release)

    def test_wrong_i2c_address_rejected_by_both_clis_and_simulator(self):
        suite = fpga_txn.DEFAULT_TWOBOARD_SUITE
        raw = [json.loads((COMMITTED_TRACE_DIR / f"{label}.json").read_text())["rle"]
               for label, *_ in suite]
        wrong_address = _flip_one_i2c_wire_bit(suite[-1][0], raw[-1])
        captures = [[runner.RleRecord(*row) for row in trace] for trace in [*raw[:-1], wrong_address]]

        for cli, options in self.i2c_clis:
            with self.subTest(cli=cli.__module__), mock.patch.object(
                runner, "open_serial_port", side_effect=[self.Port(), self.Port()],
            ), mock.patch.object(fpga_txn, "_read_trace_paged", side_effect=captures):
                with self.assertRaisesRegex(AssertionError, "wire I2C address 0x50 != request 0x51"):
                    cli(["--port-a", "a", "--port-b", "b", *options])

        with mock.patch.object(runner, "_run_twoboard_iverilog_script", side_effect=self._sim_replies(wrong_address)):
            with self.assertRaisesRegex(AssertionError, "wire I2C address 0x50 != request 0x51"):
                fpga_txn.run_twoboard_lanelink_sim(suite[-1:])

    def test_sim_rejects_bad_target_reply_before_grading_the_nack(self):
        suite = fpga_txn.DEFAULT_TWOBOARD_SUITE[-1:]
        label = suite[0][0]
        raw = json.loads((COMMITTED_TRACE_DIR / f"{label}.json").read_text())["rle"]
        for attr, value, error in (
            ("stage_count_delta", 1, "STAGE_PROG"),
            ("exec_status", 0x01, "did not enter RUN"),
            ("exec_status", 0x02, "CRC check failed"),
            ("exec_status", 0x0B, "did not enter RUN"),
        ):
            with self.subTest(attr=attr, value=value), mock.patch.object(
                runner, "_run_twoboard_iverilog_script", side_effect=self._sim_replies(raw, **{attr: value}),
            ):
                with self.assertRaisesRegex(RuntimeError, f"Board B.*{error}"):
                    fpga_txn.run_twoboard_lanelink_sim(suite)

    def _sim_replies(self, trace, **target_fault):
        codec = runner.HostBridgeCodec
        ports = {"A": self.Port(), "B": self.Port()}
        ports["A"].record_count = len(trace)
        for attr, value in target_fault.items():
            setattr(ports["B"], attr, value)
        replies = {board: bytearray() for board in ports}

        def simulate(lines):
            commands = {board: bytearray() for board in ports}
            for line in lines:
                op, _, arg = line.partition(" ")
                if op in commands:
                    commands[op].append(int(arg, 16))
                elif op in ("a", "b"):
                    board = op.upper()
                    ports[board].write(commands[board])
                    commands[board].clear()
                    replies[board].extend(ports[board].read(int(arg)))
                elif op == "X":
                    self.assertEqual(commands["A"], codec.encode_read_trace(0, 2048))
                    payload = len(trace).to_bytes(2, "big") + b"".join(
                        cycles.to_bytes(2, "big") + bytes((oe, out, uo)) for cycles, oe, out, uo in trace
                    )
                    replies["A"].extend(b"\x5a\xb0" + payload + bytes([reduce(operator.xor, payload)]))
                    commands["A"].clear()
            return tuple(runner._ByteCursor(bytes(replies[board]), f"Board {board}") for board in ports)

        return simulate

    def _committed(self, label):
        return json.loads((COMMITTED_TRACE_DIR / f"{label}.json").read_text())["rle"]

    def test_swd_hardware_path_reports_the_staged_target_size(self):
        captures = [[runner.RleRecord(*row) for row in self._committed(label)]
                    for label, *_ in tw_txn.DEFAULT_TWOBOARD_SWD_SUITE]
        words = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "swd_target.hex")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            runner, "open_serial_port", side_effect=[self.Port(), self.Port()],
        ), mock.patch.object(fpga_txn, "_read_trace_paged", side_effect=captures):
            out = Path(tmp) / "report.json"
            tw_txn.main(["--protocol", "swd", "--port-a", "a", "--port-b", "b", "--out", str(out)])
            report = out.read_text()
        self.assertEqual(report.count(f'"board_b_target_words": {len(words)}'), len(captures))

    def _assert_i2c_clis_reject(self, suite_index, trace, error):
        captures = [self._committed(label) for label, *_ in fpga_txn.DEFAULT_TWOBOARD_SUITE]
        captures[suite_index] = trace
        records = [[runner.RleRecord(*row) for row in rows] for rows in captures]
        for cli, options in self.i2c_clis:
            with self.subTest(cli=cli.__module__), mock.patch.object(
                runner, "open_serial_port", side_effect=[self.Port(), self.Port()],
            ), mock.patch.object(fpga_txn, "_read_trace_paged", side_effect=records):
                with self.assertRaisesRegex(AssertionError, error):
                    cli(["--port-a", "a", "--port-b", "b", *options])

    def test_i2c_clis_reject_a_read_address_for_a_write_request(self):
        trace = [list(row) for row in self._committed("i2c_unmapped_addr_nack")]
        falls, prev_scl = 0, 1
        for row in trace:
            scl = ((row[1] >> 4) & row[1] & 0x04) >> 2
            falls += prev_scl and not scl
            prev_scl = scl
            if falls == 8:  # the R/W clock: release SDA on both boards
                row[1] |= 0x88
                row[2] &= ~0x80
        self._assert_i2c_clis_reject(3, trace, "address byte is a read")

    def test_i2c_clis_reject_a_stretch_case_without_a_stretch(self):
        trace = [list(row) for row in self._committed("i2c_clock_stretch_513cyc")]
        low_runs, run = [], []
        for index, row in enumerate(trace):
            if (row[1] >> 4) & row[1] & 0x04:
                low_runs.append(run)
                run = []
            else:
                run.append(index)
        stretched = max(low_runs, key=lambda rows: sum(trace[i][0] for i in rows))
        longest = max(stretched, key=lambda i: trace[i][0])
        excess = sum(trace[i][0] for i in stretched) - 300  # still above t_LOW (4.7 us)
        self.assertLess(excess, trace[longest][0])
        trace[longest][0] -= excess
        self._assert_i2c_clis_reject(2, trace, "no stretched SCL clock")

    def test_single_board_clis_reject_an_overflowed_capture(self):
        port = self.Port()
        port.exec_status = 0x17
        with mock.patch.object(runner, "open_serial_port", return_value=port):
            with self.assertRaisesRegex(RuntimeError, "overflowed"):
                fpga_txn.main(["--port", "a"])

        codec = runner.HostBridgeCodec
        job = fpga_txn.DEFAULT_SINGLEBOARD_SUITE[:1]
        words = job[0][1].build_image().words
        sim_port = self.Port()
        sim_port.exec_status = 0x17
        reply = b""
        for cmd, size in (
            (codec.encode_ping(), 8),
            (codec.encode_set_bench(0), 3),
            (codec.encode_stage_prog(words), 6),
            (codec.encode_exec(runner.compute_pm_crc(words), 4000), 7),
        ):
            sim_port.write(cmd)
            reply += sim_port.read(size)
        with mock.patch.object(runner, "find_sim_tool", return_value="true"), mock.patch(
            "subprocess.run"
        ), mock.patch.object(runner, "_read_single_board_response", return_value=(reply, None)):
            with self.assertRaisesRegex(RuntimeError, "overflowed"):
                fpga_txn.run_stock_jobs_sim(job)

    def test_stock_capture_does_not_report_peer_driven_i2c_fields(self):
        records = []

        def wire(scl, sda, cycles=100):  # open drain: enable a line to pull it low
            oe = (0 if scl else 0x04) | (0 if sda else 0x08)
            records.append(runner.RleRecord(cycles, oe, 0, 0))

        wire(1, 1)
        wire(1, 0)  # START
        for byte in (0xA0, 0x5A):  # each followed by a released ACK slot
            for bit in [(byte >> i) & 1 for i in range(7, -1, -1)] + [1]:
                wire(0, bit)
                wire(1, bit)
        wire(0, 0)
        wire(1, 0)
        wire(1, 1)  # STOP
        grade = fpga_txn.grade_stock_waveform("i2c", records, "i2c address=0x50 write=5A read=0")
        self.assertEqual((grade["address"], grade["data_bytes"]), ("0x50", ["0x5a"]))
        self.assertIsNone(grade["acks"])
        self.assertIsNone(grade["stretched_clocks"])
        self.assertEqual(fpga_txn._i2c_host_byte_count("i2c address=0x50 write=5A read=2"), 2)
        self.assertEqual(fpga_txn._i2c_host_byte_count("i2c address=0x50 write=- read=0"), 0)

    def test_release_started_target_when_host_port_cannot_open(self):
        for run in self.runners:
            for fail_release in (False, True):
                target = self.Port()
                target.fail_release = fail_release
                offline = OSError("board A offline")

                def open_port(port, **kwargs):
                    if port == "a":
                        raise offline
                    return target

                with self.subTest(run=run.__name__, fail_release=fail_release), mock.patch.object(
                    runner, "open_serial_port", open_port
                ), mock.patch.object(sys, "stderr", new_callable=io.StringIO) as stderr:
                    with self.assertRaises(OSError) as caught:
                        run("a", "b", suite=[])
                    self.assertIs(caught.exception, offline)
                    self.assertEqual(target.commands[-4][1], runner.CMD_EXEC)
                    self.assertEqual(target.commands[-3:], self.release)
                    if fail_release:
                        self.assertIn("link release failed", stderr.getvalue())

    def test_both_boards_release_even_when_one_cleanup_fails(self):
        for run in self.runners:
            for failing_port in (None, "a", "b"):
                boards = {port: self.Port() for port in ("a", "b")}
                with self.subTest(run=run.__name__, failing=failing_port), mock.patch.object(
                    runner, "open_serial_port", lambda port, **kwargs: boards[port]
                ):
                    if failing_port:
                        boards[failing_port].fail_release = True
                        with self.assertRaisesRegex(OSError, "link release failed"):
                            run("a", "b", suite=[])
                    else:
                        self.assertEqual(run("a", "b", suite=[]), [])
                    for board in boards.values():
                        self.assertEqual(board.commands[-3:], self.release)


if __name__ == "__main__":
    unittest.main()
