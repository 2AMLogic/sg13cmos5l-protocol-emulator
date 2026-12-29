"""Compact receive envelope for the SDF leg (issue #913).

The full receive bench is about 560,000 core clocks, most of it repeated
sweeps and one program load per test; with routed delays annotated that is
hours per corner. This module runs one case of each behaviour the claim names,
loading the four banks **once**, through the same host model, grading and
pin-only entry point (`usb_ls_rx_pins`) as the full bench:

- both clock-rate limits (+-1.5 %) with +-71 ns edge jitter, two start phases,
  token, data (with and without stuffed bits) and handshake frames;
- CRC-16 error, CRC-5 error, a seventh `1` (bit-stuffing error), truncation
  and a slipped edge, each rejected, each followed by a good token;
- one dribble bit after five `1`s, accepted, and the packet behind it;
- the shortest EOP (670 ns) with one bit of idle, at both rate limits and the
  back-to-back OUT train.

All of it is **one** cocotb test with one clock. Split into several tests,
the routed (SDF) simulation ran out of events at the first test boundary and
`vvp` ended early.
"""

from __future__ import annotations

from dataclasses import replace

import cocotb

import usb_ls_rx_pins as pins

bench = pins.bench
U = bench.U


async def _run(dut, name, pkts, exp, **wave_kw):
    rep = await bench.run_waveform(dut, U.render_ls_host_waveform(pkts, **wave_kw))
    bench.grade(name, rep, exp)


async def rate_limits_with_jitter(dut):
    pkts = [bench.good_token(), bench.data(0x3, bytes([0x80, 0x06, 0xFF, 0x01, 0, 0, 0x12, 0])),
            bench.data(0xB, bytes([0xFF] * 8)), bench.handshake(0x2)]
    exp = [(bench.expected_bytes(p), bench.V_NO_CRC if i == 3 else bench.V_OK)
           for i, p in enumerate(pkts)]
    for off, lead in ((-0.015, 0), (0.015, 11)):
        await _run(dut, f"rate {off:+.3%}", pkts, exp, bit_period_ns=bench._period(off),
                   edge_jitter_ns=71.0, jitter_seed=1, t0_ns=lead * bench.CLK_NS)


async def broken_packets_and_recovery(dut):
    wanted = ("CRC-16 error", "CRC-5 error", "a seventh 1 (bit-stuffing error)",
              "truncated mid-byte", "an edge slipped past the window")
    controls = [c for c in bench._controls() if c[0] in wanted]
    assert [c[0] for c in controls] == list(wanted)
    good = bench.good_token()
    pkts = [p for _name, pkt, _v in controls for p in (pkt, good)]
    rep = await bench.run_waveform(dut, U.render_ls_host_waveform(pkts, t0_ns=150.0))
    got = rep.packets()
    assert rep.oe_violations == 0
    assert len(got) == len(pkts), f"{len(got)} packets reported, expected {len(pkts)}"
    for k, (name, _pkt, verdict) in enumerate(controls):
        gv = got[2 * k][1]
        allowed = (bench.V_CRC_BAD, bench.V_STUFF, bench.V_TRUNC) if verdict is None else (verdict,)
        assert gv in allowed, f"{name}: verdict {bench.V_NAMES.get(gv, gv)}"
        assert got[2 * k + 1] == (bench.expected_bytes(good), bench.V_OK), f"{name}: no recovery"


async def dribble_after_five_ones(dut):
    pkts = [replace(p, dribble_bits=1) for p in bench._five_ones_packets()] + [bench.good_token()]
    exp = [(bench.expected_bytes(p), bench.V_OK) for p in pkts]
    for off in (-0.015, 0.015):
        await _run(dut, f"dribble rate {off:+.3%}", pkts, exp, bit_period_ns=bench._period(off),
                   edge_jitter_ns=71.0, jitter_seed=7)


async def shortest_eop_and_idle(dut):
    wanted = ("shortest EOP, rate -1.500% seed 1", "shortest EOP, rate +1.500% seed 0",
              "shortest OUT train, seed 7")
    cases = [c for c in bench._shortest_eop_cases() if c[0] in wanted]
    assert sorted(c[0] for c in cases) == sorted(wanted)
    for name, _pkts, exp, wave in cases:
        rep = await bench.run_waveform(dut, wave)
        bench.grade(name, rep, exp)


@cocotb.test()
async def test_receive_envelope(dut):
    await bench.start(dut)
    for case in (rate_limits_with_jitter, broken_packets_and_recovery,
                 dribble_after_five_ones, shortest_eop_and_idle):
        await case(dut)
        dut._log.info("envelope case passed: %s", case.__name__)
