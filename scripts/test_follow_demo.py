#!/usr/bin/env python3
"""Two-board follow demo over the CAN jumpers: link, firmware, controller (#874, #886)."""
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
FPGA = ROOT / "fpga" / "icepi_zero"
sys.path.insert(0, str(FPGA))
import follow_demo as F  # noqa: E402
import run_icepi_zero as runner  # noqa: E402


def record(t, flags, status):
    return (t // 20).to_bytes(4, "big") + bytes([flags << 4 | status])


def reply(records):
    body = len(records).to_bytes(2, "big") + b"".join(records)
    x = 0
    for b in body:
        x ^= b
    return b"\x5a\xb0" + body + bytes([x])


def fake_bridge(script, cut=0):
    """(Board A cursor, Board B cursor, Board A's read sizes in order): blank replies of the lengths the script's
    receive directives ask for, `cut` bytes left off Board A's; each log holds the marker, then can named over spi."""
    raw, reads = bytearray(), []
    for line in script:
        board, _, arg = line.partition(" ")
        if line == "X":
            chunk = reply([record(0, 8, 6), record(20, 4, 4)])
            reads += [4, len(chunk) - 4]
        elif board == "a":
            chunk = (b"\x5a\x87" + bytes(int(arg)))[:int(arg)]
            reads.append(len(chunk))
        else:
            continue
        raw += chunk
    return runner._ByteCursor(bytes(raw[:len(raw) - cut]), "Board A"), runner._ByteCursor(b"", "Board B"), reads


class LinkTest(unittest.TestCase):
    def test_set_link_returns_applied_flags_over_uart(self):
        # Include reserved high bits: the reply reports only implemented flags.
        lines = []
        requests = (("A", 0x03), ("B", 0x03), ("A", 0xf7), ("B", 0x0b))
        for board, flags in requests:
            lines.extend([f"{board} a5", f"{board} {F.CMD_SET_LINK:02x}", f"{board} {flags:02x}",
                          f"{board.lower()} 3"])
        a, b = runner._run_twoboard_iverilog_script(lines)
        for board, flags in requests:
            cursor = a if board == "A" else b
            self.assertEqual(cursor.take(3), bytes([0x5a, 0x86, flags & 0x0f]))
        a.assert_done()
        b.assert_done()

    def test_link_across_clock_offsets(self):
        iverilog, vvp = runner.find_sim_tool("iverilog"), runner.find_sim_tool("vvp")

        def one(half_period):
            with tempfile.TemporaryDirectory() as tmp:
                out = f"{tmp}/link.vvp"
                subprocess.run([iverilog, "-g2012", f"-Ptb_lane_link.HB={half_period}", "-o", out,
                                str(FPGA / "tb_lane_link.v"), str(FPGA / "lane_link.v")], check=True)
                return subprocess.run([vvp, out], capture_output=True, text=True).stdout

        with ThreadPoolExecutor(4) as ex:
            for text in ex.map(one, (9.995, 9.999, 10.001, 10.005)):
                self.assertIn("PASS", text)


class FirmwareTest(unittest.TestCase):
    def test_generated_files_are_current(self):
        subprocess.run([sys.executable, str(FPGA / "firmware" / "gen_follow.py"), "--check"], check=True)

    def test_flash_image(self):
        img = F.flash_image()
        self.assertEqual(len(img), 8192)
        for slot in F.FLASH_SLOTS:
            self.assertNotEqual(img[1024 * slot:1024 * slot + 4], b"\xff" * 4, slot)


    def test_first_value_is_loaded(self):
        for kind in ("uart", "i2c", "spi", "can"):
            a, b = F.program(kind, 0x00), F.program(kind, 0x55)
            diff = [(x, y) for x, y in zip(a, b) if x != y]
            self.assertEqual(len(diff), 1, kind)
            self.assertIn(diff[0], ((0x1000, 0x1055), (0x0000, 0x5500)))


class AnalysisTest(unittest.TestCase):
    COUNTS = dict(good=1, bad=0, link_errors=0)

    def test_times_start_at_the_first_edge(self):
        ev = F.decode_log(reply([record(1000, 8, 0xD), record(5000, 4, 0xD), record(205000, 0, 0),
                                 record(405000, 0, 6), record(505000, 0, 0xE), record(905000, 2, 0xE)]))
        r = F.analyse("spi", ev, self.COUNTS, 0xD)
        self.assertEqual((r["held"], r["reject_ns"], r["accept_ns"], r["talk_ns"]),
                         ("i2c", 200000 - F.LINK_NS, 400000 - F.LINK_NS, 900000))
        self.assertEqual((r["wrong"], r["dropped"], r["between"]), ([], 0, None))

    def test_wrong_name_missed_switch_and_later_drop_are_counted(self):
        r = F.analyse("can", F.decode_log(reply([record(0, 8, 0), record(20, 4, 0), record(9000, 0, 2)])), self.COUNTS)
        self.assertEqual((r["wrong"], r["accept_ns"]), (["uart"], None))
        r = F.analyse("can", F.decode_log(reply([record(0, 8, 0), record(20, 4, 0), record(9000, 0, 4), record(99000, 0, 0)])), self.COUNTS)
        self.assertEqual(r["dropped"], 1)

    def test_change_outside_the_log_is_reported(self):
        r = F.analyse("spi", F.decode_log(reply([record(0, 8, 0xC)])), self.COUNTS, 0x3)
        self.assertEqual(r["between"], ["ws2812", "can"])

    def test_only_short_status_excursions_count_as_damaged(self):
        ev = F.decode_log(reply([record(0, 8, 0xC), record(20, 4, 0xC), record(9000, 0, 7), record(14000, 0, 0xC), record(900000, 0, 0),
                                 record(1300000, 0, 0xC)]))
        fixed, damaged = F.split_damaged(ev)
        self.assertEqual(damaged, [(9000, 7, 0xC)])
        r = F.analyse("can", fixed, self.COUNTS)
        self.assertEqual((r["wrong"], [n for _, n in r["names"]]), ([], [None, "can"]))

    def test_clock_wrap(self):
        top = (1 << 32) * 20
        ev = F.decode_log(reply([record(top - 40, 8, 0), record(60, 4, 0)]))
        self.assertEqual(ev[1][0] - ev[0][0], 100)

    def test_damaged_log_is_refused(self):
        raw = bytearray(reply([record(0, 8, 0)]))
        raw[6] ^= 1
        with self.assertRaises(RuntimeError):
            F.decode_log(bytes(raw))


class RunSimTest(unittest.TestCase):
    KINDS = ("i2c", "silence", "spi", "ws2812")

    def test_slot_start_runs_once_and_every_reply_byte_is_read(self):
        made = []

        def bridge(script):
            made.append(fake_bridge(script))
            return made[-1][:2]

        with mock.patch.object(runner, "_run_twoboard_iverilog_script", side_effect=bridge), \
                mock.patch.object(F, "slot_start", wraps=F.slot_start) as start:
            rows = F.run_sim(self.KINDS, 8, 1)
            self.assertEqual(F.run_sim((), 8, 1), [])
        self.assertEqual(start.call_count, len(self.KINDS))
        self.assertEqual([r["kind"] for r in rows], list(self.KINDS))
        self.assertEqual([r["between"] for r in rows], [[None, "spi"]] + [["can", "spi"]] * (len(self.KINDS) - 1))
        made[0][0].assert_done()

    def test_truncated_reply_names_the_read_that_ran_short(self):
        cut, made = 0, []

        def bridge(script):
            made.append(fake_bridge(script, cut))
            return made[-1][:2]

        with mock.patch.object(runner, "_run_twoboard_iverilog_script", side_effect=bridge):
            F.run_sim(self.KINDS, 8, 1)
            reads = made[0][2]
            for cut in range(1, sum(reads) + 1):
                with self.subTest(cut=cut), self.assertRaises(RuntimeError) as e:
                    F.run_sim(self.KINDS, 8, 1)
                pos, left = 0, sum(reads) - cut
                for n in reads:
                    if pos + n > left:
                        break
                    pos += n
                self.assertEqual(str(e.exception), f"Board A UART response truncated: needed {n} bytes at {pos}, total {left}")


class TwoBoardTest(unittest.TestCase):
    #: kinds, slot ms, seed. Each sequence once failed: a stale program restarted after ws2812,
    #: SDA left low, SPI taken for I2C, and (seed 3) Board B's own I2C target acknowledging
    #: WS2812 pulses as data, which it then heard and named I2C.
    CASES = ((("can", "ws2812", "can"), 24, 4), (("i2c", "spi", "i2c", "spi"), 6.37, 1), (("i2c", "silence", "spi", "ws2812"), 7, 1),
             (("uart", "i2c", "noise"), 14, 1), (("i2c", "ws2812", "i2c", "ws2812"), 5.1233, 3))

    def test_follow_and_converse(self):
        with ThreadPoolExecutor(5) as ex:
            for (kinds, ms, seed), rows in zip(self.CASES, ex.map(lambda c: F.run_sim(*c), self.CASES)):
                for r in rows:
                    with self.subTest(kinds=kinds, kind=r["kind"], row=r):
                        self.assertEqual((r["wrong"], r["dropped"], r["between"], r["link_errors"]), ([], 0, None, 0))
                        has_reply = F.SENDERS[r["kind"]][2]
                        if has_reply is not None:
                            self.assertTrue(r["held"] == r["kind"] or r["accept_ns"] is not None)
                        if has_reply:
                            self.assertGreater(r["good"], 0)
                        if has_reply is None:
                            self.assertEqual(r["names"], [])


if __name__ == "__main__":
    unittest.main()
