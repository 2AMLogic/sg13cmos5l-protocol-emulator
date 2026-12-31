"""Low-Speed USB receive-only on the four-engine top (issue #913, DR 0031 Step 2a).

The claim under test: the committed programs `usb_ls_rx_e{0..3}_*.asm` beside this bench
(banks 0..3, loaded over the real banked `MODE=1` serial load pins, DR 0027
path A), running on the real top `tt_um_2amlogic_protocol_emulator` with no
RTL or ISA change, **decode and CRC-check 1.5 Mbit/s low-speed packets that an
independent host model puts on `uio_in[1:0]`**, with host/device clock offset,
edge jitter and broken packets. The report comes out on `uo_out[7:0]`
(RX_DATA) with `uio_out[4]` (RX_STROBE, one toggle per report) and `uio_out[3]`
(RX_STATUS, high for a packet's verdict).

Engines: 1 line engine (NRZI, seven-poll window, SE0 glitch filter), 2
protocol engine (de-stuff with its own P2, bytes, EOP codes), 3 reporter (P1
stepped a whole byte at a time after the PID, CRC-5 / CRC-16 residual, PID
complement, verdict). Engine 0 hands the report pins to Engine 3 and halts.

What is measured, and in what units
-----------------------------------
**Cycles.** The host model renders in nanoseconds at the nominal 50 MHz
target clock (`20 ns`); every clock offset is the host's bit period against
that clock. Nothing here is a timing sign-off (target-spec row 4 is unmet).

Input envelope (stated, not implied): a directly connected host within USB 2.0
Table 7-5's 71 ns of edge displacement (two consecutive edges up to 142 ns
apart from their nominal spacing), a bit rate within +-1.5 % (s.7.1.11), an
EOP SE0 of at least 670 ns (s.7.1.13.2.1) and idle J of at least one bit time
before each SYNC. The paired-edge case of s.7.1.15.1 (two successive edges
each a quarter bit cell from nominal in opposite directions, 333 ns apart) is
**not** decoded and is not tested here as a pass; a negative control shows an
edge displaced past the window is rejected by the CRC.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
for p in (REPO_ROOT / "verification", REPO_ROOT / "firmware" / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import asm  # noqa: E402
import loadseq  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402
from reference_models import usb_ls as U  # noqa: E402

CLK_NS = 20.0
#: `IN` samples the pin a quarter of a cycle before the edge (DR 0031 s.3).
SAMPLE_LEAD_NS = 5.0

#: The four engine programs, beside this bench as the DR 0027 multi-engine
#: images are (`multi_engine_bridge/`): each bank's source and its committed
#: hex and cycle listing, from the frozen assembler.
IMAGES = [
    "usb_ls_rx_e0_supervisor",
    "usb_ls_rx_e1_line",
    "usb_ls_rx_e2_protocol",
    "usb_ls_rx_e3_report",
]
ASM = {k: HERE / (n + ".asm") for k, n in enumerate(IMAGES)}
HEX = {k: HERE / (n + ".hex") for k, n in enumerate(IMAGES)}

# Verdict codes on RX_DATA with RX_STATUS high (usb_ls_rx_e3_report.asm).
V_OK = 0xA0
V_CRC_BAD = 0xA1
V_STUFF = 0xA2
V_TRUNC = 0xA3
V_NO_CRC = 0xA4
V_INCOMPLETE = 0xA5
V_BAD_PID = 0xA6
V_FRAME = 0xA7
V_SE1 = 0xA8
V_NAMES = {V_OK: "CRC_OK", V_CRC_BAD: "CRC_BAD", V_STUFF: "STUFF_ERR", V_TRUNC: "TRUNCATED",
           V_NO_CRC: "NO_CRC_FIELD", V_INCOMPLETE: "INCOMPLETE", V_BAD_PID: "BAD_PID",
           V_FRAME: "BAD_FRAME", V_SE1: "SE1"}

#: `uio` bit numbers: the host drives the pair, Engine 3 drives the report pins
#: (DR 0010 `usb_ls_rx`, held by scripts/check_protocol_pin_roles.py).
RX_DP_BIT = 0
RX_DM_BIT = 1
RX_STATUS_BIT = 3
RX_STROBE_BIT = 4
REPORT_STROBE = 1 << RX_STROBE_BIT
REPORT_STATUS = 1 << RX_STATUS_BIT
#: `uio_oe` for the whole of reception: the two report pins and nothing else.
REPORT_OE = REPORT_STROBE | REPORT_STATUS

# Netlist knobs, set only by `verification/usb_ls_rx_pins.py` (the gate-level
# and SDF entry point). The RTL request leaves every one at its default.
#: True: a flattened netlist has no internal signals, so the RTL-only
#: diagnostics (pin masks, run mask, E1/E2 inbox) are not read. Every test
#: still runs and grades the pins.
PINS_ONLY = False
#: Stimulus and pin-read points after a `clk` pin edge (SDF alignment).
DRIVE_OFFSET_NS = 0.0
OBSERVE_OFFSET_NS = 0.0
#: Time to wait for each byte of PM_CRC on uo_out after selecting it.
CRC_LOW_SETTLE_NS = 1
CRC_HIGH_SETTLE_NS = 1


async def drive_edge(clk) -> None:
    await RisingEdge(clk)
    if DRIVE_OFFSET_NS:
        await Timer(DRIVE_OFFSET_NS, unit="ns")


async def observe_edge(clk) -> None:
    await RisingEdge(clk)
    if OBSERVE_OFFSET_NS:
        await Timer(OBSERVE_OFFSET_NS, unit="ns")


def _pid(t: int) -> int:
    return U.make_pid(t)


def token(kind: int, addr: int, endp: int) -> U.LsHostPacket:
    return U.LsHostPacket(U.encode_token_bits(_pid(kind), addr, endp))


def data(kind: int, payload: bytes, **kw) -> U.LsHostPacket:
    return U.LsHostPacket(U.encode_data_bits(_pid(kind), payload), **kw)


def handshake(kind: int) -> U.LsHostPacket:
    bits = [(U.SYNC_BYTE >> i) & 1 for i in range(8)] + [(_pid(kind) >> i) & 1 for i in range(8)]
    return U.LsHostPacket(bits)


def good_token() -> U.LsHostPacket:
    return token(0xD, 0x05, 0x0)


def expected_bytes(pkt: U.LsHostPacket) -> list[int]:
    return list(U.expected_ls_bytes(pkt))


# ---------------------------------------------------------------------------
# Loading and driving
# ---------------------------------------------------------------------------
def bank_words(bank: int) -> list[int]:
    return parse_hex_image(HEX[bank])


async def load_banks(dut) -> None:
    """Drive `loadseq.generate_multibank_steps` for the four banks and read
    each bank's PM_CRC back on `uo_out` as it commits."""
    banks = {b: bank_words(b) for b in range(4)}
    steps = loadseq.generate_multibank_steps(banks)
    crc_of = {}
    cursor = loadseq.RESET_CLOCKS + 1
    for bank in sorted(banks):
        cursor += 16 * len(banks[bank])
        crc_of[cursor - 1] = (bank, loadseq.crc16_xmodem(
            b"".join(bytes(((w >> 8) & 0xFF, w & 0xFF)) for w in banks[bank])))
    for idx, (ui_in, uio_in, rst_n, ena) in enumerate(steps):
        dut.ui_in.value = ui_in
        dut.uio_in.value = uio_in
        dut.rst_n.value = rst_n
        dut.ena.value = ena
        await drive_edge(dut.clk)
        if idx in crc_of:
            bank, exp = crc_of[idx]
            sel = 0x80 | (bank & 3) << 2
            await Timer(1, unit="ns")
            dut.ui_in.value = sel
            await Timer(CRC_LOW_SETTLE_NS, unit="ns")
            lo = int(dut.uo_out.value)
            dut.ui_in.value = sel | 0x02
            await Timer(CRC_HIGH_SETTLE_NS, unit="ns")
            hi = int(dut.uo_out.value)
            assert (hi << 8) | lo == exp, (
                f"bank {bank} PM_CRC 0x{(hi << 8) | lo:04X} != 0x{exp:04X}")
    dut.ui_in.value = 0
    j_dp, j_dm = U.state_to_pins("J")
    dut.uio_in.value = j_dm << RX_DM_BIT | j_dp << RX_DP_BIT


class Report:
    """Every report Engine 3 writes: (cycle, RX_DATA, RX_STATUS)."""

    def __init__(self):
        self.records: list[tuple[int, int, int]] = []
        self.oe_violations = 0
        self.cycles = 0
        self.eop_pop_delays: list[int] = []

    def packets(self) -> list[tuple[list[int], int | None]]:
        out, cur = [], []
        for _cyc, val, status in self.records:
            if status:
                out.append((cur, val))
                cur = []
            else:
                cur.append(val)
        if cur:
            out.append((cur, None))
        return out


async def monitor(dut, rep: Report, stop: dict, check_inbox: bool) -> None:
    await observe_edge(dut.clk)
    await ReadOnly()
    prev_strobe = (int(dut.uio_out.value) >> 4) & 1  # the strobe as it is now
    eop_write = None
    while not stop.get("done"):
        await observe_edge(dut.clk)
        rep.cycles += 1
        if check_inbox:
            # Sample the retiring read/write strobes and pre-edge valid flag.
            # Looking only at stored data misses an overwrite by the same value.
            valid = int(dut.mbox_valid.value) & 0x04
            if int(dut.mbox_w1.value):
                msg = int(dut.eng1_wdata.value)
                assert not valid, f"E1 overwrote E2's inbox with {msg:#04x} at clock {rep.cycles}"
                if msg == 0x81:
                    eop_write = rep.cycles
            if int(dut.mbox_clr_2.value):
                assert valid, f"E2 popped an empty inbox at clock {rep.cycles}"
                if eop_write is not None:
                    rep.eop_pop_delays.append(rep.cycles - eop_write)
                    eop_write = None
        await ReadOnly()
        oe = int(dut.uio_oe.value)
        if oe != REPORT_OE:  # the pair is never driven; the report pins always are
            rep.oe_violations += 1
        uio = int(dut.uio_out.value)
        strobe = (uio >> 4) & 1
        if strobe != prev_strobe:
            rep.records.append((rep.cycles, int(dut.uo_out.value), (uio >> 3) & 1))
            prev_strobe = strobe


async def run_waveform(
    dut, wave: U.LsHostWaveform, lead_cycles: int = 60, *, check_inbox: bool = False,
) -> Report:
    """Drive `wave` on `uio_in[1:0]` from `lead_cycles` after the call, until
    its end plus a margin, and collect the report."""
    rep = Report()
    check_inbox = check_inbox and not PINS_ONLY
    stop = {"done": False}
    mon = cocotb.start_soon(monitor(dut, rep, stop, check_inbox))
    t0 = get_sim_time("ns") + lead_cycles * CLK_NS
    end = t0 + wave.end_ns + 4000.0
    while True:
        await drive_edge(dut.clk)
        t = get_sim_time("ns") - DRIVE_OFFSET_NS  # the edge's own time
        if t >= end:
            break
        dut.uio_in.value = wave.pin_byte_at(t + CLK_NS - SAMPLE_LEAD_NS - t0)
    stop["done"] = True
    await RisingEdge(dut.clk)
    mon.cancel()
    return rep


def grade(name: str, rep: Report, expected: list[tuple[list[int] | None, int | None]]) -> None:
    got = rep.packets()
    assert rep.oe_violations == 0, f"{name}: uio_oe was not 0x{REPORT_OE:02X} ({rep.oe_violations} cycles)"
    assert len(got) == len(expected), (
        f"{name}: {len(got)} packets reported, expected {len(expected)}: "
        f"{[([hex(b) for b in g[0]], V_NAMES.get(g[1], g[1])) for g in got]}")
    for i, ((gb, gv), (eb, ev)) in enumerate(zip(got, expected)):
        assert eb is None or gb == eb, (
            f"{name}: packet {i} bytes {[hex(b) for b in gb]} != expected {[hex(b) for b in eb]}")
        assert ev is None or gv == ev, (
            f"{name}: packet {i} verdict {V_NAMES.get(gv, gv)} != expected {V_NAMES.get(ev, ev)}")


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.ena.value = 1
    dut.rst_n.value = 0
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    await load_banks(dut)
    for _ in range(40):
        await RisingEdge(dut.clk)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_committed_images_are_fresh(dut):
    """Reassemble the four programs and check their images and cycle listings."""
    for src in ASM.values():
        prog = asm.assemble_file(src)
        drift = asm.check_against(prog, HERE)
        assert not drift, "\n".join(drift)
        assert len(prog.words) <= 256


@cocotb.test()
async def test_report_pins_and_no_drive_on_the_pair(dut):
    """After Engine 0's hand-off: Engine 3 owns uo_out and uio[4:3], nothing
    else owns a pin, and the D+/D- pair is never driven."""
    await start(dut)
    await ReadOnly()
    if not PINS_ONLY:
        assert int(dut.uo_mask_0.value) == 0x00 and int(dut.uo_mask_3.value) == 0xFF
        assert int(dut.uio_mask_0.value) == 0xE7 and int(dut.uio_mask_3.value) == 0x18
        assert int(dut.uio_mask_1.value) == 0x00 and int(dut.uio_mask_2.value) == 0x00
        assert int(dut.eng_run_mask.value) == 0x0F
    rep = await run_waveform(dut, U.render_ls_host_waveform([good_token()]))
    grade("pin check", rep, [(expected_bytes(good_token()), V_OK)])
    await ReadOnly()
    oe = int(dut.uio_oe.value)
    assert oe == REPORT_OE, f"uio_oe = 0x{oe:02X}"


#: USB 2.0 s.7.1.11's endpoints, as offsets of the host's bit *rate*.
RATE_OFFSETS = (-0.015, 0.0, 0.015)


def _period(off: float) -> float:
    return U.LS_BIT_PERIOD_NS / (1.0 + off)


def _sweep_cases():
    base = [
        token(0xD, 0x3F, 0x0),                               # SETUP, the TX image's token
        data(0x3, bytes([0x80, 0x06, 0xFF, 0x01, 0x00, 0x00, 0x12, 0x00])),  # GET_DESCRIPTOR
        token(0x1, 0x05, 0x2),                               # OUT
        data(0xB, bytes([0xFF] * 8)),                        # a stuff bit every seventh bit
        data(0x3, bytes([0x00] * 8)),                        # a change every bit
        handshake(0x2),                                      # ACK: PID only
        token(0x9, 0x01, 0x1),                               # IN
    ]
    exp = [(expected_bytes(p), V_NO_CRC if p is base[5] else V_OK) for p in base]
    for off in RATE_OFFSETS:
        for jit in (0.0, 71.0):
            yield (f"rate {off:+.3%}, jitter +-{jit} ns", base, exp, off, jit)


@cocotb.test()
async def test_tokens_data_and_handshake_decode(dut):
    """Seven packets -- token, data with and without stuff bits, a handshake
    -- at both ends of the clock offset and the jitter envelope."""
    await start(dut)
    for name, pkts, exp, off, jit in _sweep_cases():
        for seed in (1,):
            for lead in (0, 11):
                wave = U.render_ls_host_waveform(
                    pkts, bit_period_ns=_period(off),
                    edge_jitter_ns=jit, jitter_seed=seed, t0_ns=lead * CLK_NS)
                rep = await run_waveform(dut, wave)
                grade(f"{name} seed {seed} lead {lead}", rep, exp)


def _five_ones_packets():
    """Packets whose wire bits end in exactly five 1s: one held bit makes a
    sixth with no stuffed 0 behind it."""
    pkts = [token(0x1, 31, 0x0), data(0x3, bytes([0xF0]))]
    for p in pkts:
        assert p.wire_bits()[-6:] == [0, 1, 1, 1, 1, 1], p.wire_bits()[-8:]
    return pkts


def _dribble_cases():
    tails = [data(0x3, bytes([0xFF] * 8)), data(0x3, bytes([0x7F] + [0xFF] * 7)),
             data(0x3, bytes([0x00] * 8))] + _five_ones_packets()
    for off in RATE_OFFSETS:
        for n, tail in enumerate(tails):
            for dribble in (0, 1):
                pkts = [replace(tail, dribble_bits=dribble),
                        replace(good_token(), dribble_bits=dribble)]
                yield (f"dribble {dribble} tail {n} rate {off:+.3%}", pkts,
                       U.render_ls_host_waveform(
                           pkts, bit_period_ns=_period(off),
                           edge_jitter_ns=71.0, jitter_seed=7))


@cocotb.test()
async def test_one_dribble_bit_is_accepted(dut):
    """A packet with one dribble bit time added before the EOP, including
    those it takes to six 1s, is accepted (USB 2.0 s.7.1.9.1), and the
    packet behind it still decodes."""
    await start(dut)
    for name, pkts, wave in _dribble_cases():
        rep = await run_waveform(dut, wave)
        grade(name, rep, [(expected_bytes(p), V_OK) for p in pkts])


def _shortest_eop_cases():
    base = [token(0x1, 0x05, 0x2), data(0x3, bytes([0xFF] * 8)), handshake(0x2),
            token(0x9, 0x01, 0x1), data(0xB, b"")]
    pkts = [replace(p, eop_se0_ns=U.LS_EOP_SE0_MIN_NS) for p in base]
    exp = [(expected_bytes(p), V_NO_CRC if p.bits == handshake(0x2).bits else V_OK) for p in pkts]
    for off in RATE_OFFSETS:
        for seed in (0, 1):
            yield (f"shortest EOP, rate {off:+.3%} seed {seed}", pkts, exp,
                   U.render_ls_host_waveform(
                       pkts, bit_period_ns=_period(off), idle_bits=1, t0_ns=100.0,
                       edge_jitter_ns=71.0, jitter_seed=seed))
    # At the fast limit seed 0 samples the one-bit J interval as only 656 ns.
    # Keep the seed-7 train that formerly queued EOP behind the final byte.
    out = replace(token(1, 5, 2), eop_se0_ns=U.LS_EOP_SE0_MIN_NS)
    for count, offset, seed in ((2, 0.2, 0), (8, 70.0, 7)):
        pkts = [out] * count
        yield (f"shortest OUT train, seed {seed}", pkts, [(expected_bytes(out), V_OK)] * count,
               U.render_ls_host_waveform(
                   pkts, bit_period_ns=_period(0.015), idle_bits=1, t0_ns=offset,
                   edge_jitter_ns=71.0, jitter_seed=seed))


@cocotb.test()
async def test_shortest_eop_and_idle(dut):
    """Back-to-back packets at the stated limits -- 670 ns of EOP SE0 and one
    bit time of idle J -- lose nothing on either event path of Engine 2."""
    await start(dut)
    for name, pkts, exp, wave in _shortest_eop_cases():
        rep = await run_waveform(dut, wave, check_inbox=True)
        grade(name, rep, exp)
        if PINS_ONLY:
            continue
        assert len(rep.eop_pop_delays) == len(pkts), (name, rep.eop_pop_delays)
        assert max(rep.eop_pop_delays) <= 6, (name, rep.eop_pop_delays)
        dut._log.info("%s EOP write-to-pop clocks %s", name, rep.eop_pop_delays)


def _trailing_cases():
    for pkt, extra in [(good_token(), 0), (data(0x3, bytes([0xFF] * 8)), 0),
                       *((pkt, 1) for pkt in _five_ones_packets())]:
        held = replace(pkt, dribble_bits=1)
        # With five trailing 1s, another data 1 forces a stuffed zero.
        # After de-stuffing, the malformed tail looks like the legal held bit.
        moved = U.LsHostPacket([*pkt.bits, extra])
        yield pkt, U.render_ls_host_waveform([held, moved, good_token()], t0_ns=200.0)


def _missing_trailing_stuff_case():
    pkt = data(0x3, bytes([0xF9]))
    wire = pkt.wire_bits()
    assert wire[-7:] == [1, 1, 1, 1, 1, 1, 0], wire[-7:]
    cut = replace(pkt, cut_wire_bits=len(wire) - 1)
    return pkt, U.render_ls_host_waveform([pkt, cut, good_token()], t0_ns=200.0)


@cocotb.test()
async def test_trailing_transition_is_not_dribble(dut):
    """One held bit after the CRC is dribble; one transition is a truncation."""
    await start(dut)
    for pkt, wave in _trailing_cases():
        rep = await run_waveform(dut, wave)
        grade("trailing bit", rep, [(expected_bytes(pkt), V_OK), (expected_bytes(pkt), V_TRUNC),
                                    (expected_bytes(good_token()), V_OK)])
    pkt, wave = _missing_trailing_stuff_case()
    rep = await run_waveform(dut, wave)
    grade("missing final stuffed zero", rep,
          [(expected_bytes(pkt), V_OK), (expected_bytes(pkt), V_STUFF),
           (expected_bytes(good_token()), V_OK)])


@cocotb.test()
async def test_supported_and_reserved_pids(dut):
    """The reserved type 0 is rejected although its complement checks; the ACK
    behind it, NAK, STALL and SOF get their normal verdicts."""
    await start(dut)
    pkts = [handshake(0x0), handshake(0x2), good_token(), handshake(0xA), handshake(0xE),
            token(0x5, 0x2A, 0x3)]
    verdicts = [V_BAD_PID, V_NO_CRC, V_OK, V_NO_CRC, V_NO_CRC, V_OK]
    rep = await run_waveform(dut, U.render_ls_host_waveform(pkts, t0_ns=150.0))
    got = rep.packets()
    assert [g[1] for g in got] == verdicts, [V_NAMES.get(g[1], g[1]) for g in got]
    assert all(g[0] == expected_bytes(p) for g, p in list(zip(got, pkts))[1:]), got


def _short_se0_cases():
    g_mid = data(0x3, bytes(range(8)), glitch_after_wire_bit=(20, 80.0))
    g_sop = U.LsHostPacket(U.encode_token_bits(_pid(0xD), 5, 0), glitch_after_wire_bit=(0, 80.0))
    pkts = [g_mid, g_sop]
    yield "glitch mid-packet and at SOP", pkts, U.render_ls_host_waveform(pkts, t0_ns=200.0)

    wave = U.render_ls_host_waveform([good_token()], t0_ns=400.0)
    wave.levels[1:1] = [(100.0, 0, 0), (100.0 + 100.0, 0, 1)]  # 100 ns of SE0 on idle J
    yield "glitch on an idle line", [good_token()], wave


@cocotb.test()
async def test_se0_glitch_filter(dut):
    """Short SE0 excursions at a crossover or on idle J preserve reception.
    A longer SE0 inside the packet is taken for an EOP and truncates it."""
    await start(dut)
    for name, pkts, wave in _short_se0_cases():
        rep = await run_waveform(dut, wave)
        grade(name, rep, [(expected_bytes(p), V_OK) for p in pkts])
    cut_at = 20
    long_se0 = data(0x3, bytes(range(8)), glitch_after_wire_bit=(cut_at, 500.0))
    prefix = expected_bytes(replace(long_se0, cut_wire_bits=cut_at))
    wave = U.render_ls_host_waveform([long_se0, good_token()], t0_ns=300.0)
    rep = await run_waveform(dut, wave, check_inbox=True)
    grade("500 ns SE0 inside DATA", rep,
          [(prefix, V_TRUNC), (expected_bytes(good_token()), V_OK)])


@cocotb.test()
async def test_eop_must_return_to_idle_j(dut):
    """A K after SE0 invalidates EOP. Only the next real SOP starts reception."""
    await start(dut)
    pkt = good_token()
    for illegal in ("K", "SE1"):
        wave = U.render_ls_host_waveform([pkt, pkt], t0_ns=300.0)
        eop_end = 1 + next(i for i, level in enumerate(wave.levels) if level[1:] == (0, 0))
        t, dp, dm = wave.levels[eop_end]
        assert (dp, dm) == U.state_to_pins("J")
        wave.levels[eop_end:eop_end + 1] = [
            (t, *U.state_to_pins(illegal)), (t + 330.0, dp, dm)]
        rep = await run_waveform(dut, wave, check_inbox=True)
        grade(f"EOP returns to {illegal}", rep,
              [(expected_bytes(pkt), V_TRUNC), (expected_bytes(pkt), V_OK)])


@cocotb.test()
async def test_se1_aborts_packet_and_recovers(dut):
    """A sustained SE1 in the body emits one error and drains through EOP."""
    await start(dut)
    pkt = good_token()
    for crossover in (False, True):
        wave = U.render_ls_host_waveform([pkt, pkt], idle_bits=1, t0_ns=200.0)
        edge, dp, dm = wave.levels[11]
        assert (dp, dm) == U.state_to_pins("K")
        wave.levels[11:12] = ([(edge, 0, 0), (edge + 80.0, 1, 1)]
                              if crossover else [(edge, 1, 1)])
        ref = _device_receiver(0.0).decode(wave.samples_every_ns(1.0))
        assert any(v.kind == "se1" for v in ref.violations), ref.violations
        assert ref.packets[-1].crc_ok is True
        rep = await run_waveform(dut, wave, check_inbox=True)
        grade("SE1 after crossover" if crossover else "SE1",
              rep, [(None, V_SE1), (expected_bytes(pkt), V_OK)])
    # A crossover's SE0 inside the damaged body is not its EOP: the rest of
    # that body must not be received as another packet.
    for eop_ns in (None, U.LS_EOP_SE0_MIN_NS):
        sent = pkt if eop_ns is None else replace(pkt, eop_se0_ns=eop_ns)
        wave = U.render_ls_host_waveform([sent, sent], idle_bits=1, t0_ns=200.0)
        wave.levels[11] = (wave.levels[11][0], 1, 1)
        edge, dp, dm = wave.levels[13]
        wave.levels[13:14] = [(edge, 0, 0), (edge + 100.0, dp, dm)]
        rep = await run_waveform(dut, wave, check_inbox=True)
        grade(f"SE0 crossover after SE1, EOP {eop_ns}", rep,
              [(None, V_SE1), (expected_bytes(pkt), V_OK)])


def _slipped(pkt: U.LsHostPacket, delay_ns: float = 600.0) -> U.LsHostPacket:
    """Move the first transition after the SYNC and PID 600 ns (30 cycles, a
    whole bit time less three) late: past the seven-poll window, so the line
    engine reads a 1 where the host sent a 0."""
    wire = pkt.wire_bits()
    i = next(k for k in range(24, len(wire)) if wire[k] == 0)
    return U.LsHostPacket(pkt.bits, slip_after_wire_bit=(i, delay_ns))


def _controls():
    bad16 = U.encode_data_bits(_pid(0x3), bytes(range(1, 9)))
    bad16[-1] ^= 1
    bad5 = U.encode_token_bits(_pid(0xD), 5, 0)
    bad5[-1] ^= 1
    return [
        ("CRC-16 error", U.LsHostPacket(bad16), V_CRC_BAD),
        ("CRC-5 error", U.LsHostPacket(bad5), V_CRC_BAD),
        ("a seventh 1 (bit-stuffing error)",
         data(0xB, bytes([0xFF] * 8), stuff=False), V_STUFF),
        ("truncated mid-byte", data(0x3, bytes(range(8, 16)), cut_wire_bits=75), V_TRUNC),
        ("an edge slipped past the window", _slipped(data(0x3, bytes(range(16, 24)))), None),
        ("token cut after one field byte (residual still 0x0C)",
         U.LsHostPacket(U.encode_token_bits(_pid(0x1), 17, 0), cut_wire_bits=24), V_FRAME),
        ("SYNC bit flipped",
         U.LsHostPacket([b ^ (i == 2) for i, b in enumerate(good_token().bits)]), V_FRAME),
        ("a byte after a handshake PID",
         U.LsHostPacket(handshake(0x2).bits + [0] * 8), V_FRAME),
        ("a byte after a token's CRC", U.LsHostPacket(good_token().bits + [0] * 8), V_FRAME),
        ("DATA with no CRC field",
         U.LsHostPacket(handshake(0x3).bits), V_FRAME),
        ("DATA with 9 payload bytes", data(0x3, bytes(range(9))), V_FRAME),
        *[(f"unsupported PID type 0x{t:X}", handshake(t), V_BAD_PID)
          for t in (0x0, 0x4, 0x6, 0x7, 0x8, 0xC, 0xF)],
        ("PID complement corrupted",
         U.LsHostPacket([(U.SYNC_BYTE >> i) & 1 for i in range(8)]
                        + [(0xC2 >> i) & 1 for i in range(8)]
                        + [(0x55 >> i) & 1 for i in range(8)]), V_BAD_PID),
    ]


@cocotb.test()
async def test_negative_controls(dut):
    """Each broken packet is rejected for its own reason, and the good token
    sent after it still decodes."""
    await start(dut)
    pkts, exp = [], []
    for name, pkt, verdict in _controls():
        pkts += [pkt, good_token()]
        exp += [(None, verdict), (expected_bytes(good_token()), V_OK)]
    wave = U.render_ls_host_waveform(pkts, t0_ns=150.0)
    rep = await run_waveform(dut, wave)
    got = rep.packets()
    assert rep.oe_violations == 0
    assert len(got) == len(exp), f"{len(got)} packets reported, expected {len(exp)}"
    for (name, _pkt, verdict), (gb, gv), (eb, ev) in zip(
            [c for c in _controls() for _ in (0, 1)], got, exp):
        if gv is not None and gv != V_OK and verdict is None:
            # a slipped edge: rejected by the CRC or by the stuffer, never accepted
            assert gv in (V_CRC_BAD, V_STUFF, V_TRUNC), f"{name}: accepted ({V_NAMES.get(gv, gv)})"
        else:
            assert gv == ev, f"{name}: verdict {V_NAMES.get(gv, gv)} != {V_NAMES.get(ev, ev)}"
        if ev == V_OK:
            assert gb == eb, f"{name}: the good token behind it decoded as {[hex(b) for b in gb]}"


def _device_receiver(jitter_ns: float) -> U.UsbLsReceiver:
    """`UsbLsReceiver` with a receiving device's rules: the edge jitter, the
    670 ns EOP floor, one dribble bit and short SE0 crossover filtering."""
    return U.UsbLsReceiver(
        nominal_bit_period=U.LS_BIT_PERIOD_NS, edge_tolerance=jitter_ns,
        eop_se0_min=U.LS_EOP_SE0_MIN_NS, accept_dribble=True,
        se0_crossover_limit=U.LS_SE0_CROSSOVER_MAX_NS, sample_resolution=1.0)


def _accepts(name: str, wave: U.LsHostWaveform, n: int, jitter_ns: float) -> None:
    res = _device_receiver(jitter_ns).decode(wave.samples_every_ns(1.0))
    assert not res.violations, f"UsbLsReceiver rejects {name}: {res.violations[:3]}"
    assert len(res.packets) == n, f"{name}: {len(res.packets)} packets"
    assert all(p.crc_ok in (True, None) for p in res.packets), name


@cocotb.test()
async def test_independent_receiver_grades_the_same_lines(dut):
    """`UsbLsReceiver`, with a receiving device's rules, accepts every good
    waveform the DUT is given (sweep, shortest EOP and idle, dribble, short
    SE0) and flags illegal trailing bits and the broken controls."""
    for name, pkts, _exp, off, jit in _sweep_cases():
        for lead in (0, 11):
            wave = U.render_ls_host_waveform(
                pkts, bit_period_ns=_period(off), edge_jitter_ns=jit, jitter_seed=1,
                t0_ns=lead * CLK_NS)
            _accepts(name, wave, len(pkts), jit)
    for name, pkts, _exp, wave in _shortest_eop_cases():
        _accepts(name, wave, len(pkts), 71.0)
    for name, pkts, wave in _dribble_cases():
        _accepts(name, wave, len(pkts), 71.0)
    for name, pkts, wave in _short_se0_cases():
        _accepts(name, wave, len(pkts), 0.0)
    for _pkt, wave in _trailing_cases():
        res = _device_receiver(0.0).decode(wave.samples_every_ns(1.0))
        assert [v.kind for v in res.violations] == ["framing"], res.violations
    _pkt, wave = _missing_trailing_stuff_case()
    res = _device_receiver(0.0).decode(wave.samples_every_ns(1.0))
    assert [v.kind for v in res.violations] == ["stuff"], res.violations
    for name, pkt, verdict in _controls():
        if verdict is None:
            continue
        wave = U.render_ls_host_waveform([pkt], t0_ns=300.0)
        res = _device_receiver(71.0).decode(wave.samples_every_ns(1.0))
        assert res.violations, f"UsbLsReceiver accepts the {name} control"
