#!/usr/bin/env python3
"""Stdlib tests for loadseq.py / loadseq_playback.py (issue #118).

    python3 firmware/tools/test_loadseq.py
"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parents[1]
sys.path.insert(0, str(TOOLS))
import loadseq  # noqa: E402
import loadseq_playback as pb  # noqa: E402


class Parse(unittest.TestCase):
    def test_valid_and_blank_lines(self):
        self.assertEqual(loadseq.parse_words("12ab\n\n  FFFF  \r\n0000\n\n"),
                         [0x12AB, 0xFFFF, 0])

    def test_rejects(self):
        for bad in ("", "\n \n", "123\n", "12345\n", "0x12\n", "zzzz\n",
                    "1234 5678\n", "1234 ; c\n", "-001\n", "+123\n"):
            with self.assertRaises(loadseq.LoadSeqError, msg=repr(bad)):
                loadseq.parse_words(bad)

    def test_all_zero_image_refused(self):
        for text in ("0000\n", "0000\n" * 256, "0000\n\n0000\r\n"):
            with self.assertRaises(loadseq.LoadSeqError, msg=repr(text)) as cm:
                loadseq.parse_words(text, "z.hex")
            self.assertIn("all zero", str(cm.exception))
            self.assertIn("z.hex", str(cm.exception))
        # one nonzero word anywhere is enough
        self.assertEqual(loadseq.parse_words("0000\n0000\n0001\n"), [0, 0, 1])
        self.assertEqual(loadseq.parse_words("8000\n0000\n"), [0x8000, 0])

    def test_1025_words_rejected_1024_accepted(self):
        self.assertEqual(len(loadseq.parse_words("0001\n" * 1024)), 1024)
        with self.assertRaises(loadseq.LoadSeqError):
            loadseq.parse_words("0001\n" * 1025)


class Generate(unittest.TestCase):
    def test_exact_shape_one_word(self):
        s = loadseq.generate_steps([0x8001])
        self.assertEqual(len(s), 12 + 16)
        self.assertEqual(s[:10], [(0x80, 0, 0, 1)] * 10)
        self.assertEqual(s[10], (0x80, 0, 1, 1))           # latch, no bit
        bits = [t[0] for t in s[11:27]]
        self.assertEqual(bits, [0x81] + [0x80] * 14 + [0x81])  # MSB first
        self.assertEqual(s[27], (0x00, 0, 1, 1))           # separate drop

    def test_msb_first_asymmetric(self):
        s = loadseq.generate_steps([0x0001, 0x8000, 0x1234])
        data = [t[0] & 1 for t in s[11:-1]]
        self.assertEqual(data[:16], [0] * 15 + [1])
        self.assertEqual(data[16:32], [1] + [0] * 15)
        self.assertEqual(int("".join(map(str, data[32:])), 2), 0x1234)

    def test_no_padding_and_deterministic(self):
        for n in (1, 2, 256, 1024):
            w = [(i * 0x9E37 + 1) & 0xFFFF for i in range(n)]
            self.assertEqual(len(loadseq.generate_steps(w)), 12 + 16 * n)
            self.assertEqual(loadseq.generate_steps(w), loadseq.generate_steps(w))
            self.assertEqual(loadseq.simulate_load(loadseq.generate_steps(w)), w)

    def test_generate_rejects(self):
        for bad in ([], [0] * 1025, [0x10000], [-1]):
            with self.assertRaises(loadseq.LoadSeqError):
                loadseq.generate_steps(bad)

    def test_model_rejects_mutants(self):
        good = loadseq.generate_steps([0xA5C3])
        for mutant in (good[:10] + good[11:],            # no latch edge
                       good[:-1],                        # no MODE drop
                       good + [(0, 0, 1, 1)],            # extra edge after drop
                       [(0x80, 0, 0, 1)] * 9 + good[10:],  # nine reset clocks
                       good[:11] + [(0x80, 0, 1, 1)] + good[11:]):  # extra bit
            with self.assertRaises(loadseq.LoadSeqError):
                loadseq.simulate_load(mutant)


class Playback(unittest.TestCase):
    def test_call_order(self):
        m = pb.MockAdapter()
        steps = loadseq.generate_steps([0x0001])
        pb.play(m, steps, setup_us=3, high_us=5, low_us=7)
        self.assertEqual(m.calls[0], ("set_clk", 0))
        self.assertEqual(len(m.calls), 1 + 9 * len(steps))
        names = [c[0] for c in m.calls[1:10]]
        self.assertEqual(names, ["set_ena", "set_uio_in", "set_ui_in", "set_rst_n",
                                 "wait_us", "set_clk", "wait_us", "set_clk", "wait_us"])
        self.assertEqual([c[1] for c in m.calls[5:10]], [3, 1, 5, 0, 7])
        # inputs only change while clk is low; last call leaves clk low
        clk = 0
        for name, arg in m.calls:
            if name == "set_clk":
                clk = arg
            elif name.startswith("set_"):
                self.assertEqual(clk, 0)
        self.assertEqual(clk, 0)
        self.assertEqual(sum(1 for c in m.calls if c == ("set_clk", 1)), len(steps))

    def test_reload_replays_same_initial_sequence(self):
        steps = loadseq.generate_steps([0x1234])
        a, b = pb.MockAdapter(), pb.MockAdapter()
        pb.play(a, steps)
        pb.play(b, steps)
        self.assertEqual(a.calls, b.calls)
        self.assertEqual(a.calls[1:5], [("set_ena", 1), ("set_uio_in", 0),
                                        ("set_ui_in", 0x80), ("set_rst_n", 0)])

    def test_invalid_makes_zero_calls(self):
        steps = loadseq.generate_steps([1])
        for kw in ({"setup_us": 0}, {"high_us": -1}, {"low_us": 0}):
            m = pb.MockAdapter()
            with self.assertRaises(ValueError):
                pb.play(m, steps, **kw)
            self.assertEqual(m.calls, [])
        for bad in ([], [(0x80, 0, 2, 1)], [(256, 0, 0, 1)], [(0x80, 0, 0)]):
            m = pb.MockAdapter()
            with self.assertRaises(ValueError):
                pb.play(m, bad)
            self.assertEqual(m.calls, [])

    def test_encode_decode(self):
        steps = loadseq.generate_steps([0xBEEF])
        self.assertEqual(pb.decode_steps(pb.encode_steps(steps)), steps)


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(TOOLS / "loadseq.py"), *args],
                              capture_output=True, text=True)

    def test_json_and_python_formats(self):
        with tempfile.TemporaryDirectory() as d:
            hexf = Path(d) / "a.hex"
            hexf.write_text("a5c3\n0001\n")
            r = self.run_cli(str(hexf))
            self.assertEqual(r.returncode, 0, r.stderr)
            j = json.loads(r.stdout)
            self.assertEqual(j["version"], 1)
            self.assertEqual(len(j["steps"]), 12 + 32)
            self.assertEqual([tuple(s) for s in j["steps"]],
                             loadseq.generate_steps([0xA5C3, 1]))
            r2 = self.run_cli(str(hexf), "--format", "python")
            ns = {}
            exec(r2.stdout, ns)
            self.assertEqual(pb.decode_steps(ns["STEPS"]), loadseq.generate_steps([0xA5C3, 1]))

    def test_rejected_inputs_exit_nonzero_no_output(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("empty", ""), ("bad", "12g4\n"),
                               ("big", "0001\n" * 1025),
                               ("zero", "0000\n0000\n")):
                f = Path(d) / (name + ".hex")
                f.write_text(text)
                out = Path(d) / (name + ".out")
                r = self.run_cli(str(f), "-o", str(out))
                self.assertEqual(r.returncode, 2)
                self.assertIn("loadseq: error", r.stderr)
                self.assertFalse(out.exists())
                self.assertEqual(r.stdout, "")

    def test_check_passes_on_committed_images(self):
        hexes = sorted((ROOT / "firmware" / "build").glob("*.hex"))
        self.assertTrue(hexes)
        r = self.run_cli("--check", *map(str, hexes))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_check_and_emission_respect_transport_limits(self):
        with tempfile.TemporaryDirectory() as d:
            for count, uart_status in ((256, 0), (257, 2), (1024, 2)):
                with self.subTest(words=count):
                    image = Path(d) / f"{count}.hex"
                    image.write_text("0001\n" * count)
                    frame = image.with_suffix(".bin")
                    checked = self.run_cli("--check", "--uart", str(image))
                    emitted = self.run_cli("--uart", str(image), "-o", str(frame))
                    self.assertEqual(checked.returncode, uart_status, checked.stderr)
                    self.assertEqual(emitted.returncode, uart_status, emitted.stderr)
                    self.assertEqual(frame.exists(), uart_status == 0)

                    checked = self.run_cli("--check", str(image))
                    self.assertEqual(checked.returncode, 0, checked.stderr)
                    emitted = self.run_cli(str(image))
                    self.assertEqual(emitted.returncode, 0, emitted.stderr)
                    self.assertEqual(len(json.loads(emitted.stdout)["steps"]), 12 + 16 * count)

    def test_check_fails_on_generator_regression_and_writes_nothing(self):
        hexes = sorted((ROOT / "firmware" / "build").glob("*.hex"))
        before = {h: h.read_bytes() for h in hexes}
        orig = loadseq.generate_steps

        def broken(words):  # off-by-one: drop the MODE-latching edge
            s = orig(words)
            return s[:10] + s[11:]
        loadseq.generate_steps = broken
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = loadseq.main(["--check", str(hexes[0])])
        finally:
            loadseq.generate_steps = orig
        self.assertEqual(rc, 1)
        self.assertIn("FAIL", buf.getvalue())
        self.assertEqual(before, {h: h.read_bytes() for h in hexes})


class UartFrame(unittest.TestCase):
    """Issues #139 and #211: the DR 0013 UART boot frame, `0xA5`, `N-1`,
    `~(N-1)`, payload, CRC-16. Checked against
    binascii.crc_hqx (the standard library's CRC-16/XMODEM), not against
    loadseq's own arithmetic."""

    def test_crc_matches_the_standard_library(self):
        import binascii
        self.assertEqual(loadseq.crc16_xmodem(b"123456789"), 0x31C3)  # the XMODEM check value
        for data in (b"", b"\x00", b"\xff" * 5, bytes(range(256)), b"\xa5\x00\x12\x34"):
            self.assertEqual(loadseq.crc16_xmodem(data), binascii.crc_hqx(data, 0), data)

    def test_frame_shape(self):
        import binascii
        frame = loadseq.uart_frame([0x1234, 0xABCD, 0x0001])
        self.assertEqual(frame[:3], bytes((0xA5, 2, 0xFD)))
        self.assertEqual(frame[3:9], bytes((0x12, 0x34, 0xAB, 0xCD, 0x00, 0x01)))
        crc = binascii.crc_hqx(frame[3:9], 0)
        self.assertEqual(frame[9:], bytes((crc >> 8, crc & 0xFF)))
        self.assertEqual(len(frame), 11)

    def test_one_word_and_256_words(self):
        one = loadseq.uart_frame([0x0001])
        self.assertEqual((len(one), one[1], one[2]), (7, 0x00, 0xFF))
        full = loadseq.uart_frame([0xF000] * 256)
        self.assertEqual((full[1], full[2], len(full)), (0xFF, 0x00, 3 + 512 + 2))

    def test_count_complement_for_every_count(self):
        """Issue #211: the third byte is the count's ones' complement, for
        every N in 1..256, and the CRC trailer does not cover it."""
        import binascii
        for n in range(1, 257):
            frame = loadseq.uart_frame([0x1200 + i for i in range(n)])
            self.assertEqual(frame[1], n - 1, n)
            self.assertEqual(frame[2], 0xFF - (n - 1), n)
            self.assertEqual(frame[1] ^ frame[2], 0xFF, n)
            body = frame[3:-2]
            self.assertEqual(len(body), 2 * n)
            self.assertEqual(binascii.crc_hqx(body, 0), (frame[-2] << 8) | frame[-1], n)

    def test_issue_211_counterexample_frame(self):
        """DR 0013 F8's image, in the frame that replaced the two-byte header."""
        self.assertEqual(loadseq.uart_frame([0xF000, 0x13C1]).hex(), "a501fef00013c10000")

    def test_message_plus_its_crc_has_zero_residue(self):
        import binascii
        frame = loadseq.uart_frame([0x9000, 0x1460, 0xD00B])
        self.assertEqual(binascii.crc_hqx(frame[3:], 0), 0)

    def test_bad_sizes(self):
        for words in ([], [0] * 257, [0x10000], [-1]):
            with self.assertRaises(loadseq.LoadSeqError, msg=repr(words)[:20]):
                loadseq.uart_frame(words)

    def test_formats_and_cli(self):
        frame = loadseq.uart_frame([0x1234])
        self.assertEqual(loadseq.render_uart(frame, "bin"), frame)
        self.assertEqual(loadseq.render_uart(frame, "hex").decode().split(),
                         ["%02x" % b for b in frame])
        text = loadseq.render_uart(frame, "python").decode()
        self.assertEqual(bytes.fromhex(text.split('"')[1]), frame)
        with self.assertRaises(loadseq.LoadSeqError):
            loadseq.render_uart(frame, "json")
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp, "p.hex"), Path(tmp, "p.bin")
            src.write_text("1234\n", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(loadseq.main([str(src), "--uart", "-o", str(out)]), 0)
            self.assertEqual(out.read_bytes(), frame)
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(loadseq.main([str(src), "--format", "bin"]), 2)
            self.assertIn("add --uart", err.getvalue())
            self.assertEqual(loadseq.main(["--check", str(src)]), 0)

    def test_check_and_emission_agree_on_the_page_limit(self):
        def run(*args):
            return subprocess.run(
                [sys.executable, str(TOOLS / "loadseq.py"), *args],
                capture_output=True,
                text=True,
            )

        with tempfile.TemporaryDirectory() as d:
            for n, uart_rc in ((256, 0), (257, 2), (1024, 2)):
                hexf = Path(d) / ("%d.hex" % n)
                hexf.write_text("0001\n" * n, encoding="utf-8")
                out = Path(d) / ("%d.bin" % n)
                checked = run("--check", "--uart", str(hexf))
                emitted = run(str(hexf), "--uart", "-o", str(out))
                self.assertEqual(
                    (checked.returncode, emitted.returncode),
                    (uart_rc, uart_rc),
                    checked.stderr + emitted.stderr,
                )
                self.assertEqual(out.exists(), uart_rc == 0)
                self.assertEqual(run("--check", str(hexf)).returncode, 0)
                self.assertEqual(run(str(hexf)).returncode, 0)


class MultiBank(unittest.TestCase):
    """DR 0027 multi-engine banked MODE=1 serial load (`ui_in[3:2]`)."""

    def test_single_bank_zero_is_byte_identical_to_generate_steps(self):
        words = [0x105A, 0xA200, 0xF000]
        self.assertEqual(loadseq.generate_multibank_steps({0: words}),
                         loadseq.generate_steps(words))
        self.assertEqual(loadseq.generate_multibank_steps([words]),
                         loadseq.generate_steps(words))

    def test_four_bank_roundtrip_and_skipped_banks(self):
        b0 = [0x1001, 0xF000]
        b1 = [0x14AA, 0xA600, 0xF000]
        b3 = [0x1855, 0xF000]
        steps = loadseq.generate_multibank_steps({0: b0, 1: b1, 3: b3})
        self.assertEqual(len(steps), 12 + 16 * (len(b0) + len(b1) + len(b3)))
        got = loadseq.simulate_multibank_load(steps)
        self.assertEqual(got, {0: b0, 1: b1, 2: [], 3: b3})

    def test_multibank_rejects_bad_banks_or_partial_words(self):
        for bad in ({}, {4: [0x1234]}, {-1: [0x1234]}, {0: [0x10000]}, {1: [1] * 1025}):
            with self.assertRaises(loadseq.LoadSeqError):
                loadseq.generate_multibank_steps(bad)
        steps = loadseq.generate_multibank_steps({0: [0x1234], 1: [0x5678]})
        with self.assertRaises(loadseq.LoadSeqError):
            loadseq.simulate_multibank_load(steps[:-2] + [steps[-1]])  # partial word


if __name__ == "__main__":
    unittest.main()
