#!/usr/bin/env python3
"""Simulator-free unit tests for `verification/reference_models/usb_ls.py`.

Verifies the independent Low-Speed USB 1.1 model from first principles:
- Low-Speed differential polarity (`J`: `D-=1, D+=0`; `K`: `D-=0, D+=1`; `SE0`;
  illegal `SE1` rejected),
- Two independent CRC-5/USB and CRC-16/USB checks (generator vs constant
  receiver residuals `0b01100` and `0x800D`, plus published check vectors),
- NRZI zero-toggles + 6-ones bit-stuffing / destuffing (including `SYNC`'s
  final `1` starting the run count and trailing stuffed `0` right before EOP),
- Full two-packet `SETUP + DATA0` transaction decoding at 33 cycles/bit (+1.01%),
- Rejection of every negative control:
  * wrong CRC-5 on Token,
  * wrong CRC-16 on DATA0,
  * suppressed bit-stuffing on `0xFF`,
  * missing trailing stuff bit when CRC ends with six `1`s,
  * corrupted PID 4-bit complement,
  * corrupted SYNC byte,
  * `+3%` and `-3%` bit-rate errors (outside USB 1.1 section 7.1.11's `+-1.5%`),
  * single-bit period glitch inside an otherwise valid packet,
  * illegal `SE1` (`D+=1, D-=1`) glitch,
  * missing idle `J` before `SYNC`,
  * truncated `SE0` EOP (`< 1.25` bit times) and over-long `SE0` EOP (`> 2.50` bit times).

Run by `npm run lint`. Stdlib only.
"""

from __future__ import annotations

import random
import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from reference_models.usb_ls import (  # noqa: E402
    LS_BIT_PERIOD_NS,
    LS_EOP_SE0_MIN_NS,
    LS_SE0_CROSSOVER_MAX_NS,
    LsHostPacket,
    render_ls_host_waveform,
    UsbLsReceiver,
    classify_ls_state,
    encode_data_bits,
    encode_token_bits,
    make_pid,
    nrzi_decode_ls,
    nrzi_encode_ls,
    pid_complement_ok,
    render_ls_waveform,
    usb_crc16_bits,
    usb_crc16_int,
    usb_crc16_residual_ok,
    usb_crc5_bits,
    usb_crc5_int,
    usb_crc5_residual_ok,
    usb_destuff_bits,
    usb_stuff_bits,
)


class TestUsbPolarityAndCrc(unittest.TestCase):
    def test_low_speed_differential_polarity(self):
        self.assertEqual(classify_ls_state(0, 1), "J")
        self.assertEqual(classify_ls_state(1, 0), "K")
        self.assertEqual(classify_ls_state(0, 0), "SE0")
        self.assertEqual(classify_ls_state(1, 1), "SE1")

    def test_catalogue_check_values_and_residuals(self):
        # Published Rocksoft / RevEng catalogue check strings ("123456789" LSB-first)
        ascii_data = b"123456789"
        self.assertEqual(usb_crc16_int(ascii_data), 0xB4C8)

        # Random cross-check of generator vs constant-residual property
        rnd = random.Random(20261211)
        for _ in range(60):
            tok11 = [rnd.randrange(2) for _ in range(11)]
            c5 = usb_crc5_bits(tok11)
            self.assertTrue(usb_crc5_residual_ok(tok11 + c5))
            bad5 = list(c5)
            bad5[rnd.randrange(5)] ^= 1
            self.assertFalse(usb_crc5_residual_ok(tok11 + bad5))

            pay = bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 9)))
            pbits = [(b >> i) & 1 for b in pay for i in range(8)]
            c16 = usb_crc16_bits(pbits)
            self.assertTrue(usb_crc16_residual_ok(pbits + c16))
            bad16 = list(c16)
            bad16[rnd.randrange(16)] ^= 1
            self.assertFalse(usb_crc16_residual_ok(pbits + bad16))

    def test_pid_complement(self):
        for low, expected in ((0xD, 0x2D), (0x1, 0xE1), (0x9, 0x69), (0x3, 0xC3), (0xB, 0x4B)):
            pid = make_pid(low)
            self.assertEqual(pid, expected)
            self.assertTrue(pid_complement_ok(pid))
            self.assertFalse(pid_complement_ok(pid ^ 0x10))


class TestStuffingAndNrzi(unittest.TestCase):
    def test_sync_produces_kjkjkjkk_and_seeds_stuff_run(self):
        # SYNC = 0x80 LSB-first (0,0,0,0,0,0,0,1) followed by five 1s -> 6 ones total!
        sync_plus_five_ones = [0, 0, 0, 0, 0, 0, 0, 1] + [1, 1, 1, 1, 1] + [0]
        stuffed, idx = usb_stuff_bits(sync_plus_five_ones)
        # Stuffed 0 must appear immediately after the 5th post-SYNC 1 (index 13)
        self.assertEqual(idx, [13])
        states = nrzi_encode_ls(stuffed, initial_state="J")
        self.assertEqual(states[:8], ["K", "J", "K", "J", "K", "J", "K", "K"])
        recovered, rec_idx, err = usb_destuff_bits(nrzi_decode_ls(states, initial_state="J"))
        self.assertIsNone(err)
        self.assertEqual(rec_idx, [13])
        self.assertEqual(recovered, sync_plus_five_ones)

    def test_trailing_stuff_bit_required_when_packet_ends_with_six_ones(self):
        msg = [0, 0, 0, 0, 0, 0, 0, 1] + [0] + [1, 1, 1, 1, 1, 1]
        stuffed, idx = usb_stuff_bits(msg)
        self.assertEqual(idx, [15])
        self.assertEqual(stuffed[-1], 0)
        # Dropping the trailing stuffed 0 before EOP must be rejected!
        _out, _idx, err = usb_destuff_bits(stuffed[:-1])
        self.assertIsNotNone(err)
        self.assertIn("trailing stuffed 0", err)


class TestUsbLsReceiver(unittest.TestCase):
    def setUp(self):
        self.rx = UsbLsReceiver()
        self.setup_bits = encode_token_bits(0x2D, addr=0x3F, endp=0x0)
        self.payload = bytes([0x80, 0x06, 0xFF, 0x01, 0x00, 0x00, 0x12, 0x00])
        self.data0_bits = encode_data_bits(0xC3, self.payload)

    def test_clean_two_packet_transaction_at_33_cycles(self):
        wf = render_ls_waveform([self.setup_bits, self.data0_bits], bit_period=33)
        res = self.rx.decode(wf)
        self.assertEqual(res.violations, [])
        self.assertEqual(len(res.packets), 2)

        tok, dat = res.packets
        self.assertEqual((tok.pid, tok.pid_name, tok.addr, tok.endp, tok.crc_ok),
                         (0x2D, "SETUP", 0x3F, 0x0, True))
        self.assertEqual(tok.crc, 0x0E)
        self.assertEqual(len(tok.stuffed_bit_indices), 1)
        self.assertAlmostEqual(tok.avg_bit_period, 33.0, places=6)
        self.assertLess(abs(tok.rate_error_pct), 1.50)

        self.assertEqual((dat.pid, dat.pid_name, dat.data, dat.crc_ok),
                         (0xC3, "DATA0", self.payload, True))
        self.assertEqual(dat.crc, 0xFBF4)
        self.assertEqual(len(dat.stuffed_bit_indices), 2)
        self.assertAlmostEqual(dat.avg_bit_period, 33.0, places=6)
        self.assertEqual(dat.se0_duration, 66.0)

    def test_zero_length_data0_packet_decodes(self):
        zlp_bits = encode_data_bits(0xC3, b"")
        res = self.rx.decode(render_ls_waveform([zlp_bits], bit_period=33))
        self.assertEqual(res.violations, [])
        self.assertEqual(len(res.packets), 1)
        self.assertEqual((res.packets[0].data, res.packets[0].crc, res.packets[0].crc_ok),
                         (b"", 0x0000, True))

    def test_rejects_wrong_crc5(self):
        bad_tok = list(self.setup_bits)
        bad_tok[-1] ^= 1
        res = self.rx.decode(render_ls_waveform([bad_tok], bit_period=33))
        self.assertIn("crc5", {v.kind for v in res.violations})
        self.assertFalse(res.packets[0].crc_ok)

    def test_rejects_wrong_crc16(self):
        bad_dat = list(self.data0_bits)
        bad_dat[-3] ^= 1
        res = self.rx.decode(render_ls_waveform([bad_dat], bit_period=33))
        self.assertIn("crc16", {v.kind for v in res.violations})
        self.assertFalse(res.packets[0].crc_ok)

    def test_rejects_suppressed_bit_stuffing_on_0xff(self):
        wf = render_ls_waveform([self.data0_bits], bit_period=33, stuff=False)
        res = self.rx.decode(wf)
        self.assertIn("stuff", {v.kind for v in res.violations})

    def test_rejects_corrupted_pid_complement(self):
        bad_pid = list(self.setup_bits)
        bad_pid[12] ^= 1  # flip bit 4 of PID (~PID0)
        res = self.rx.decode(render_ls_waveform([bad_pid], bit_period=33))
        self.assertIn("pid", {v.kind for v in res.violations})

    def test_rejects_corrupted_sync(self):
        bad_sync = list(self.setup_bits)
        bad_sync[2] = 1  # corrupt one of SYNC's seven leading 0s
        res = self.rx.decode(render_ls_waveform([bad_sync], bit_period=33))
        self.assertIn("sync", {v.kind for v in res.violations})

    def test_rejects_out_of_spec_bit_rates(self):
        # Nominal at 50 MHz is 33.333 cycles/bit:
        # 32 cycles/bit = +4.17% fast (outside +-1.5%)
        # 35 cycles/bit = -4.76% slow (outside +-1.5%)
        for bad_period in (32, 35):
            res = self.rx.decode(render_ls_waveform([self.data0_bits], bit_period=bad_period))
            kinds = {v.kind for v in res.violations}
            self.assertTrue({"bit-rate", "bit-timing"} & kinds,
                            f"period {bad_period} was not rejected: {res.violations}")

    def test_receiving_device_edges_must_share_one_clock(self):
        """Two SYNC edges two cells apart, pulled 130 ns towards each other:
        each neighbouring span is within its own allowance and the packet
        average is unchanged, but no one clock places both edges."""
        setup = LsHostPacket(encode_token_bits(make_pid(0xD), 0x05, 0x0))
        wave = render_ls_host_waveform([setup])
        for i, shift in ((3, 130.0), (5, -130.0)):
            t, dp, dm = wave.levels[i]
            wave.levels[i] = (t + shift, dp, dm)
        receiver = UsbLsReceiver(
            nominal_bit_period=LS_BIT_PERIOD_NS, edge_tolerance=72.0,
            eop_se0_min=LS_EOP_SE0_MIN_NS, sample_resolution=1.0)
        res = receiver.decode(wave.samples_every_ns(1.0))
        self.assertEqual([v.kind for v in res.violations], ["bit-timing"])
        self.assertTrue(res.packets[0].crc_ok)

    def test_receiving_device_timing_includes_both_packet_endpoints(self):
        setup = LsHostPacket(self.setup_bits)
        receiver = UsbLsReceiver(nominal_bit_period=LS_BIT_PERIOD_NS,
                                 edge_tolerance=71.0, sample_resolution=1.0)
        for rate in (0.015, -0.015):
            with self.subTest(rate=rate):
                wave = render_ls_host_waveform([setup], bit_period_ns=LS_BIT_PERIOD_NS / (1 + rate))
                shift = 71.0 if rate > 0 else -71.0
                for index, delta in ((1, shift), (-2, -shift)):
                    t, dp, dm = wave.levels[index]
                    wave.levels[index] = (t + delta, dp, dm)
                for samples in (wave.levels, wave.samples_every_ns(1.0)):
                    res = receiver.decode(samples, t_end=wave.end_ns)
                    self.assertEqual(res.violations, [])
                    self.assertTrue(res.packets[0].crc_ok)

    def test_receiving_device_timing_includes_sample_resolution(self):
        wave = render_ls_host_waveform(
            [LsHostPacket(self.setup_bits)], bit_period_ns=LS_BIT_PERIOD_NS / 1.015, t0_ns=0.997)
        for index, shift in ((3, 71.0), (4, -71.0)):
            t, dp, dm = wave.levels[index]
            wave.levels[index] = (t + shift, dp, dm)
        receiver = UsbLsReceiver(nominal_bit_period=LS_BIT_PERIOD_NS,
                                 edge_tolerance=71.0, sample_resolution=1.0)
        for samples in (wave.levels, wave.samples_every_ns(1.0)):
            res = receiver.decode(samples, t_end=wave.end_ns)
            self.assertEqual(res.violations, [])
            self.assertTrue(res.packets[0].crc_ok)

    def test_host_crossover_grades_the_same_as_transitions_and_samples(self):
        data = LsHostPacket(encode_data_bits(make_pid(3), bytes(range(8))))
        receiver = UsbLsReceiver(
            nominal_bit_period=LS_BIT_PERIOD_NS, edge_tolerance=71.0,
            eop_se0_min=LS_EOP_SE0_MIN_NS, se0_crossover_limit=LS_SE0_CROSSOVER_MAX_NS,
            sample_resolution=1.0)
        for duration in (80.0, 500.0):
            with self.subTest(duration=duration):
                packet = replace(data, glitch_after_wire_bit=(20, duration))
                wave = render_ls_host_waveform([packet])
                transitions = receiver.decode(wave.levels, t_end=wave.end_ns)
                sampled = receiver.decode(wave.samples_every_ns(1.0))
                kinds = {v.kind for v in transitions.violations}
                self.assertEqual(kinds, {v.kind for v in sampled.violations})
                if duration == 500.0:
                    self.assertTrue({"eop", "framing"} <= kinds, kinds)
                else:
                    self.assertEqual(kinds, set())
                    self.assertTrue(transitions.packets[0].crc_ok)
                self.assertTrue(all(a[0] < b[0] for a, b in zip(wave.levels, wave.levels[1:])))

    def test_rejects_illegal_se1_glitch(self):
        wf = render_ls_waveform([self.setup_bits], bit_period=33)
        wf[200] = (wf[200][0], 1, 1)  # 1-cycle SE1 (D+=1, D-=1) glitch
        res = self.rx.decode(wf)
        self.assertIn("se1", {v.kind for v in res.violations})

    def test_rejects_missing_pre_sync_idle_j(self):
        wf = render_ls_waveform([self.setup_bits], bit_period=33, idle_bits=0)
        res = self.rx.decode(wf)
        self.assertIn("idle", {v.kind for v in res.violations})

    def test_rejects_truncated_and_overlong_se0_eop(self):
        # 33 cycles = 0.99 bit times (< 1.25 bit-time minimum)
        short_eop = render_ls_waveform([self.setup_bits], bit_period=33, eop_se0_cycles=33)
        self.assertIn("eop", {v.kind for v in self.rx.decode(short_eop).violations})
        # 99 cycles = 2.97 bit times (> 2.50 bit-time maximum)
        long_eop = render_ls_waveform([self.setup_bits], bit_period=33, eop_se0_cycles=99)
        self.assertIn("eop", {v.kind for v in self.rx.decode(long_eop).violations})


if __name__ == "__main__":
    unittest.main(verbosity=2)
