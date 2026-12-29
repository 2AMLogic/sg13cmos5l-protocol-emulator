#!/usr/bin/env python3
"""Unit tests for host_txn.py (issue #1045): refusal before anything is
built, table patching, image identity, and reply decoding. Python 3 stdlib
only; run with `python3 firmware/tools/test_host_txn.py`."""

import hashlib
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asm  # noqa: E402
import host_txn as ht  # noqa: E402


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ht.main(argv)
    return code, out.getvalue(), err.getvalue()


def swd_reply_hex(word):
    bits = [(word >> k) & 1 for k in range(32)]
    return " ".join(f"01 {b:02x}" for b in bits + [sum(bits) & 1]) + " 02 00"


class TestI2cRequest(unittest.TestCase):
    def test_default_request_matches_assembled_template(self):
        image = ht.I2C_DEFAULT_REQUEST.build_image()
        self.assertEqual(image.words, asm.assemble_file(ht.I2C_SRC).words)

    def test_table_layout_and_code_unchanged(self):
        req = ht.I2cRequest(0x23, (0x01, 0x02, 0x03), 2)
        words = req.build_image().words
        base = ht.I2C_DEFAULT_REQUEST.build_image().words
        table = len(base) - len(ht.I2C_DEFAULT_TABLE)
        self.assertEqual(words[:table], base[:table], "the code never changes")
        self.assertEqual(words[table:], [
            0x1046,              # address W: 0x23 << 1
            0x1401, 0x1402, 0x1403,
            0x1802,              # end of the write data; M = 2
            0x1047,              # address R
            0x1C01, 0x1C00,      # ACK the first byte, NACK the last
        ])
        self.assertEqual(words[table - 1], 0xF000, "the table follows HALT")

    def test_maximum_lengths_fit_the_store(self):
        req = ht.I2cRequest(0x77, tuple(range(ht.I2C_WRITE_MAX)), ht.I2C_READ_MAX)
        self.assertLessEqual(len(req.build_image().words), asm.WORD_COUNT)

    def test_refusals(self):
        cases = [
            ht.I2cRequest(0x07, (), 0),                 # reserved address
            ht.I2cRequest(0x78, (), 0),                 # above the static range
            ht.I2cRequest(0x50, tuple(range(17)), 0),   # one over the maximum
            ht.I2cRequest(0x50, (), 17),                # one over the maximum
            ht.I2cRequest(0x50, (), -1),
            ht.I2cRequest(0x50, (0x100,), 0),
            ht.I2cRequest(0x50, (), "1"),
            ht.I2cRequest(0x50, (), True),
        ]
        for req in cases:
            with self.subTest(req=req):
                with patch.object(asm, "assemble_file") as assemble, self.assertRaises(ht.RequestError):
                    req.build_image()
                assemble.assert_not_called()

    def test_empty_write_phase_in_any_sequence_type(self):
        want = ht.I2cRequest(0x50, (), 0).build_image()
        for empty in ([], b"", bytearray()):
            with self.subTest(empty=empty):
                self.assertEqual(ht.I2cRequest(0x50, empty, 0).build_image(), want)

    def test_refusal_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "img.hex"
            code, _o, err = run_main([
                "i2c", "--address", "0x50", "--write", "5A", "--read", "17", "--out", str(out)])
            self.assertEqual(code, 2)
            self.assertIn("refused", err)
            self.assertFalse(out.exists(), "a refused request must produce no image")

    def test_build_is_deterministic_and_identified(self):
        a = ht.I2cRequest(0x3A, (0x00, 0xFF), 4).build_image()
        b = ht.I2cRequest(0x3A, (0x00, 0xFF), 4).build_image()
        self.assertEqual(a.words, b.words)
        self.assertEqual(a.sha256, b.sha256)
        self.assertEqual(a.sha256, hashlib.sha256(
            b"".join(w.to_bytes(2, "big") for w in a.words)).hexdigest())
        self.assertNotEqual(a.sha256, ht.I2cRequest(0x3B, (0x00, 0xFF), 4).build_image().sha256)


class TestSwdRequest(unittest.TestCase):
    def test_default_request_matches_assembled_template(self):
        image = ht.SWD_DEFAULT_REQUEST.build_image()
        self.assertEqual(image.words, asm.assemble_file(ht.SWD_SRC).words)

    def test_write_table(self):
        req = ht.SwdRequest("write", 0x20000008, 0xDEADBEEF)
        words = req.build_image().words
        base = ht.SWD_DEFAULT_REQUEST.build_image().words
        table = len(base) - len(ht.SWD_DEFAULT_TABLE)
        self.assertEqual(words[:table], base[:table])
        # the switch, the reset macro, DPIDR, SELECT and CSW are the read
        # request's first 19 words; then TAR, the DRW write and the end
        ldi = ht._ldi
        want = base[table:table + 19] + [
            ldi(0, 0x8B), ldi(1, 0x00),                               # AP TAR write
            ldi(2, 0x08), ldi(2, 0x00), ldi(2, 0x00), ldi(2, 0x20),   # 0x20000008 LSB first
            ldi(3, 0x04),                                             # even parity (2 ones)
            ldi(0, 0xBB), ldi(1, 0x00),                               # AP DRW write, no read phase
            ldi(2, 0xEF), ldi(2, 0xBE), ldi(2, 0xAD), ldi(2, 0xDE),   # 0xDEADBEEF LSB first
            ldi(3, 0x04),                                             # even parity (24 ones)
            ldi(0, 0xBD), ldi(1, 0xA1),                               # RDBUFF: the write completed
            ldi(3, 0x00),                                             # the end
        ]
        self.assertEqual(words[table:], want)
        self.assertEqual(words[table - 1], 0xF000, "the table follows HALT")
        self.assertLessEqual(len(words), asm.WORD_COUNT)

    def test_explicit_zero_write(self):
        req = ht.SwdRequest("write", 0x20000008, 0)
        code, image, err = run_main(["swd", "write", "--address", "0x20000008", "--value", "0"])
        self.assertEqual(code, 0, err)
        self.assertEqual(image, req.build_image().render())

    def test_every_request_reads_dpidr_first(self):
        # the line reset ends at the reset macro (word 2); IHI 0031G B4.3.3
        for req, mode in ((ht.SwdRequest("status"), 0xE1), (ht.SwdRequest("connect"), 0xE1),
                          (ht.SwdRequest("read", 0), 0xA1), (ht.SwdRequest("write", 0, 0), 0xA1)):
            with self.subTest(op=req.op):
                self.assertEqual(req.table_words()[2:5], [ht._ldi(3, 0x80), ht._ldi(0, 0xA5), ht._ldi(1, mode)])

    def test_connect_table(self):
        ldi = ht._ldi
        self.assertEqual(ht.SwdRequest("connect").table_words()[5:], [
            ldi(0, 0x81), ldi(1, 0), ldi(2, 0x1E), ldi(2, 0), ldi(2, 0), ldi(2, 0), ldi(3, 0x04),     # ABORT
            ldi(3, 0x87),                                                                               # skip the minimal-DP path
            ldi(0, 0x81), ldi(1, 0), ldi(2, 0x1C), ldi(2, 0), ldi(2, 0), ldi(2, 0), ldi(3, 0x0C),     # minimal-DP ABORT
            ldi(0, 0xB1), ldi(1, 0), ldi(2, 0), ldi(2, 0), ldi(2, 0), ldi(2, 0), ldi(3, 0x04),        # SELECT
            ldi(0, 0xA9), ldi(1, 0), ldi(2, 0), ldi(2, 0), ldi(2, 0), ldi(2, 0x50), ldi(3, 0x04),     # CTRL/STAT
            ldi(0, 0x8D), ldi(1, 0x21), ldi(3, 0x00),                                                 # read it back
        ])

    def test_status_is_connect_without_the_power_write(self):
        connect = ht.SwdRequest("connect").table_words()
        # Both ABORT paths precede SELECT and the CTRL/STAT write.
        self.assertEqual(ht.SwdRequest("status").table_words(), connect[:27] + connect[34:])
        code, image, err = run_main(["swd", "status"])
        self.assertEqual(code, 0, err)
        self.assertEqual(image, ht.SwdRequest("status").build_image().render())

    def test_status_rejects_only_a_pending_power_down(self):
        for nibble in range(16):
            word = nibble << 28  # bit 3: sys ACK, 2: sys REQ, 1: dbg ACK, 0: dbg REQ
            pending = nibble & 0b1100 == 0b1000 or nibble & 0b0011 == 0b0010
            with self.subTest(word=hex(word)):
                code, _, err = run_main(["decode", "swd", "--op", "status", "--bytes", swd_reply_hex(word)])
                self.assertEqual(code, int(pending), err)

    def test_status_waits_for_a_reset_request_to_be_acknowledged(self):
        args = ["decode", "swd", "--op", "status", "--bytes"]
        for word, pending in ((0xF4000000, True), (0x04000000, True), (0xFC000000, False),
                              (0xF8000000, False), (0xF0000000, False)):
            with self.subTest(word=hex(word)):
                code, _, err = run_main([*args, swd_reply_hex(word)])
                self.assertEqual(code, int(pending), err)

    def test_connect_rejects_a_reset_request(self):
        args = ["decode", "swd", "--op", "connect", "--bytes"]
        # acknowledged or not, and even while power is still pending
        for word in (0xF4000000, 0xFC000000, 0x54000000):
            with self.subTest(ctrl_stat=hex(word)):
                code, out, err = run_main([*args, swd_reply_hex(word)])
                self.assertEqual((code, out), (1, ""))
                self.assertIn("debug reset is requested", err)
                self.assertIn("run status", err)
                self.assertNotIn("connect again", err)

    def test_csw_option(self):
        code, image, err = run_main(["swd", "read", "--address", "0x20000004", "--csw", "0x02000002"])
        self.assertEqual(code, 0, err)
        self.assertEqual(image, ht.SwdRequest("read", 0x20000004, csw=0x02000002).build_image().render())
        self.assertIn("csw=0x02000002", err)

    def test_connect_reports_whether_power_is_on(self):
        args = ["decode", "swd", "--op", "connect", "--bytes"]
        for word in (0xF0000000, 0xF0000040):  # READOK does not affect power
            with self.subTest(word=hex(word)):
                code, out, _ = run_main([*args, swd_reply_hex(word)])
                self.assertEqual(code, 0)
                self.assertIn(f"{word:#010x}", out)
        # Every other combination of the two REQ/ACK pairs is incomplete,
        # including 0xA0000000 while ACKs lag a power-down request.
        for power_bits in range(0xF):
            word = power_bits << 28
            with self.subTest(word=hex(word)):
                code, out, err = run_main([*args, swd_reply_hex(word)])
                self.assertEqual((code, out), (1, ""))
                self.assertIn("power is not on yet", err)
                self.assertIn(f"{word:#010x}", err)

    def test_connect_rejects_sticky_errors_even_if_power_is_already_on(self):
        args = ["decode", "swd", "--op", "connect", "--bytes"]
        for word in (0xF0000080, 0xF0000020, 0xF0000010, 0xF0000002, 0x50000080):
            with self.subTest(ctrl_stat=hex(word)):
                code, out, err = run_main([*args, swd_reply_hex(word)])
                self.assertEqual((code, out), (1, ""))
                self.assertIn("sticky error", err)
                self.assertIn(f"{word:#010x}", err)
                self.assertNotIn("power is not on yet", err)

    def test_connect_rejects_non_normal_transfer_controls(self):
        args = ["decode", "swd", "--op", "connect", "--bytes"]
        # ORUNDETECT, both TRNMODE bits and every bit of TRNCNT[23:12].
        for bit in (0, 2, 3, *range(12, 24)):
            word = 0xF0000040 | (1 << bit)  # READOK is allowed independently
            with self.subTest(ctrl_stat=hex(word)):
                code, out, err = run_main([*args, swd_reply_hex(word)])
                self.assertEqual((code, out), (1, ""))
                self.assertIn("transfer controls", err)
                self.assertIn(f"{word:#010x}", err)
                self.assertIn("run status", err.lower())

    def test_refusals(self):
        cases = [
            ht.SwdRequest("connect", 0x20000000),
            ht.SwdRequest("connect", None, 1),
            ht.SwdRequest("read", None),
            ht.SwdRequest("read", 0x20000004, 1),
            ht.SwdRequest("read", 0x20000004, csw=0x23000012),
            ht.SwdRequest("read", 0x20000004, csw=0x23000000),
            ht.SwdRequest("read", 0x20000006),
            ht.SwdRequest("write", 0x20000002, 1),
            ht.SwdRequest("write", 0x20000008),
            ht.SwdRequest("write", 0x20000004, 1 << 32),
            ht.SwdRequest("write", 0x20000004, -1),
            ht.SwdRequest("erase", 0x20000004),
            ht.SwdRequest("read", -4),
        ]
        for req in cases:
            with self.subTest(req=req):
                with patch.object(asm, "assemble_file") as assemble, self.assertRaises(ht.RequestError):
                    req.build_image()
                assemble.assert_not_called()


class TestDecode(unittest.TestCase):
    def test_i2c_success(self):
        r = ht.decode_result([1, 0xB4, 2, 0], "i2c", 1)
        self.assertEqual((r.status, r.data), (0, b"\xb4"))

    def test_write_only_success_has_no_data(self):
        r = ht.decode_result([2, 0], "i2c", 0)
        self.assertEqual(r.data, b"")

    def test_swd_read_success_assembles_the_slots_lsb_first(self):
        word = 0xCAFEF00D
        bits = [(word >> k) & 1 for k in range(32)]
        bits.append(bin(word).count("1") & 1)
        frame = [x for bit in bits for x in (ht.TAG_DATA, bit)] + [ht.TAG_STATUS, 0]
        r = ht.decode_result(frame, "swd", ht.SWD_READ_SLOTS)
        self.assertEqual(r.word, word)
        frame[-3] ^= 1  # the parity slot
        with self.assertRaises(ht.TransactionError) as ctx:
            ht.decode_result(frame, "swd", ht.SWD_READ_SLOTS)
        self.assertEqual(ctx.exception.status, ht.SWD_PARITY)

    def test_statuses_are_errors_never_data(self):
        for protocol, expect, frame, status in [
            ("i2c", 1, [2, 0x01], ht.I2C_ADDR_NACK),
            ("i2c", 1, [2, 0x02], ht.I2C_DATA_NACK),
            ("swd", 33, [2, 0x10], ht.SWD_WAIT),
            ("swd", 33, [2, 0x11], ht.SWD_FAULT),
            ("swd", 33, [2, 0x12], ht.SWD_NO_ACK),
            # a parity error: the bytes arrive, the status refuses them
            ("swd", 33, [1, 0xCA, 1, 0xFE, 1, 0xF0, 1, 0x0D, 2, 0x13], ht.SWD_PARITY),
            ("swd", 0, [2, 0x99], 0x99),
        ]:
            with self.subTest(protocol=protocol, frame=frame):
                with self.assertRaises(ht.TransactionError) as ctx:
                    ht.decode_result(frame, protocol, expect)
                self.assertEqual(ctx.exception.status, status)
                self.assertEqual(ctx.exception.kind, "status")
                self.assertFalse(hasattr(ctx.exception, "data"))

    def test_swd_slot_count_is_zero_or_33(self):
        frame = [x for _ in range(32) for x in (ht.TAG_DATA, 1)] + [ht.TAG_STATUS, 0]
        for expect in (1, 32, 34):
            with self.subTest(expect=expect), self.assertRaises(ValueError):
                ht.decode_result(frame, "swd", expect)

    def test_truncated_and_malformed(self):
        # (frame, data bytes the request asks for, error kind)
        cases = [
            ([], 1, "truncated"),                      # nothing came back
            ([1, 0xB4], 1, "truncated"),               # data but no status
            ([1], 1, "truncated"),                     # a tag without its byte
            ([2], 1, "truncated"),
            ([1, 0xB4, 2, 0x00], 2, "truncated"),      # OK but a data byte short of 2
            ([2, 0x00, 1, 0xB4, 2, 0x00], 0, "malformed"),  # bytes after the status
            ([3, 0x00, 2, 0x00], 0, "malformed"),      # unknown tag
            ([1, 0xB4, 2, 0x00], 0, "malformed"),      # a write-only request: no data expected
            ([1, 0xB4, 1, 0x00, 2, 0x00], 1, "malformed"),  # a data byte over the request
        ]
        for frame, expect, kind in cases:
            with self.subTest(frame=frame, expect=expect):
                with self.assertRaises(ht.ResultError) as ctx:
                    ht.decode_result(frame, "i2c", expect)
                self.assertEqual(ctx.exception.kind, kind)

    def test_hex_input_requires_complete_bytes(self):
        for text in ("01b4\n02 00", "01:b4:02:00", "01-b4, 02-00"):
            self.assertEqual(ht.parse_bytes(text), bytes.fromhex("01 B4 02 00"))
        for text in ("01 Bx x4 02 00", "01 B 4 02 00", "01b4020", "01 b-4 02 00", "0200??", "0200,"):
            with self.subTest(text=text), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "reply.txt"
                path.write_text(text)
                for source in (["--bytes", text], ["--input", str(path)]):
                    code, out, err = run_main(["decode", "i2c", "--read", "1", *source])
                    self.assertEqual((code, out), (1, ""))
                    self.assertIn("malformed", err)

    def test_cli_decode(self):
        code, out, _e = run_main(["decode", "i2c", "--read", "1", "--bytes", "01 b4 02 00"])
        self.assertEqual((code, out.strip()), (0, "i2c: status 0x00 data=B4"))
        code, out, err = run_main(["decode", "swd", "--op", "read", "--bytes", "02 10"])
        self.assertEqual(code, 1)
        self.assertIn("WAIT", err)


class TestCheck(unittest.TestCase):
    def test_cli_write_without_value_is_refused(self):
        code, _o, err = run_main(["swd", "write", "--address", "0x20000004"])
        self.assertEqual(code, 2)
        self.assertIn("refused", err)

    def test_cli_build_matches_the_api(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "img.hex"
            code, _o, err = run_main([
                "i2c", "--address", "0x50", "--write", "5A", "3C", "--read", "2", "--out", str(out)])
            self.assertEqual(code, 0, err)
            image = ht.I2cRequest(0x50, (0x5A, 0x3C), 2).build_image()
            self.assertEqual(out.read_text(), image.render())
            self.assertIn(image.sha256, err)

    def test_check_passes(self):
        code = ht.main(["--check"])
        self.assertEqual(code, 0)

    def test_shifted_table_is_reported_before_writing_an_image(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "i2c_txn.asm"
            # Shift the table without moving the firmware's PM_ADDR literal.
            original = ht.I2C_SRC.read_text(encoding="utf-8")
            src.write_text(original.replace("        HALT\n", "        NOP\n        HALT\n"),
                           encoding="utf-8")
            out_path = Path(d) / "image.hex"
            with patch.object(ht, "I2C_SRC", src):
                code, out, _ = run_main(["--check"])
                self.assertEqual(code, 3)
                self.assertIn("PM_ADDR setup does not point to the table", out)
                code, _, err = run_main(["i2c", "--address", "0x50", "--out", str(out_path)])
                self.assertEqual(code, 3)
                self.assertIn("PM_ADDR setup does not point to the table", err)
                self.assertFalse(out_path.exists())


if __name__ == "__main__":
    unittest.main()
