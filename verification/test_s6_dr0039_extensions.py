# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""DR 0039 (S.6) verification suite:
1. Second 1,024-word shared buffer (`u_ext.u_sram_b`, `BUF2_*`, `MSG_COUNT`) and
   24-bit `CYC_TOP` latch, cross-checked cycle-for-cycle against `MultiEngineEmulator`.
2. Dual hardware pin-change timestamp capture (`CAP_*`, `CAP2_*`):
   - Mode `10` (1-word fast `40 ns` / 2-cycle sustained capture).
   - Mode `01` (2-word `edge_capture.asm`-compatible format with atomic even `wptr`
     updates and zero Engine 1 CPU overhead).
3. Watch timer deadlines, masked replies, freeze and per-pin contention.
4. Committed firmware capability demos:
   - `s6_message_archive.asm`: 2-KB past-message history archive in `BUF2` with
     hardware CRC-8, timestamps, `MSG_COUNT`, and random-access query playback.
   - `s6_auto_adapt_tx.asm`: closed-loop automatic protocol adaptation probing
     SPI -> I2C -> UART (SPI contention -> I2C ACK, clean MISO reply, valid
     or malformed UART reply, and all-timeout fallback).
   - `s6_dual_channel_{a,b}.asm`: two simultaneous independent channels (`UIO[4]`
     -> `CAP1`/`BUF1` -> Engine 0 `UO[3:0]` and `UIO[6]` -> `CAP2`/`BUF2` ->
     Engine 2 `UO[7:4]`) with zero crosstalk and Engines 1 & 3 completely free.
"""

from pathlib import Path
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
sys.path.insert(0, str(REPO_ROOT / "verification"))

import asm  # noqa: E402
from reference_models.isa import MultiEngineEmulator  # noqa: E402
from s6_firmware_replay import replay_firmware  # noqa: E402

UIO_DIR, UIO_OD = 0x00, 0x01
ENG_CTRL = 0x1A
BUF_CFG, BUF_WLO, BUF_WHI, BUF_RLO, BUF_RHI, BUF_HI, BUF_LO, CYC_LO, CYC_HI = range(0x21, 0x2A)
CAP_CFG, CAP_MASK, WATCH_CFG, WATCH_MASK, WATCH_LO, WATCH_HI = range(0x2A, 0x30)
BUF2_CFG, BUF2_WLO, BUF2_WHI, BUF2_RLO, BUF2_RHI, BUF2_HI, BUF2_LO = range(0x31, 0x38)
CYC_TOP, MSG_COUNT, CAP2_CFG, CAP2_MASK = 0x38, 0x39, 0x3A, 0x3B
NOP, HALT = 0x0000, 0xF000


def ldi(rd, v): return 0x1000 | (rd << 10) | (v & 0xFF)
def wctl(k, rs): return 0xA000 | (rs << 10) | (k & 0xFF)
def rctl(rd, k): return 0x9200 | (rd << 10) | (k & 0xFF)
def out_uo(rs): return 0xA200 | (rs << 10)
def wait(n): return 0xB000 | (n & 0xFF)


def crc8_atm(byte_val: int) -> int:
    crc = 0
    for bit in range(7, -1, -1):
        fb = ((byte_val >> bit) ^ (crc >> 7)) & 1
        crc = ((crc << 1) & 0xFF) ^ (0x07 if fb else 0)
    return crc


def _load_s6_prog(stem: str):
    asm_path = REPO_ROOT / "firmware" / "examples" / "s6" / f"{stem}.asm"
    hex_path = REPO_ROOT / "firmware" / "examples" / "s6" / f"{stem}.hex"
    cyc_path = REPO_ROOT / "firmware" / "examples" / "s6" / f"{stem}.cycles.txt"
    prog = asm.assemble_text(
        asm_path.read_text(encoding="utf-8"),
        source_name=str(asm_path.relative_to(REPO_ROOT)),
    )
    assert hex_path.read_text(encoding="utf-8") == asm.render_hex(prog), f"stale {hex_path}"
    assert cyc_path.read_text(encoding="utf-8") == asm.render_cycles_report(prog), f"stale {cyc_path}"
    return prog


async def load_banks(dut, images, start_clock=True):
    """Serial load one or more engine banks and enter run phase. Returns cycle count at run entry."""
    if start_clock:
        cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    else:
        await FallingEdge(dut.clk)
    dut.ena.value = 1
    dut.uio_in.value = 0
    dut.ui_in.value = 0x80
    dut.rst_n.value = 0
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    cyc_since_rst = 0
    await FallingEdge(dut.clk)
    cyc_since_rst += 1
    for eng, words in sorted(images.items()):
        for w in words:
            for b in range(15, -1, -1):
                dut.ui_in.value = 0x80 | (eng << 2) | ((w >> b) & 1)
                await FallingEdge(dut.clk)
                cyc_since_rst += 1
    dut.ui_in.value = 0
    # Advance across the mode_pin 1->0 edge where run_phase latches 1
    await FallingEdge(dut.clk)
    cyc_since_rst += 1
    return cyc_since_rst


async def collect_rctl(dut, index, count, engine=0, limit=80000):
    got = []
    rctl_sig = getattr(dut, f"eng{engine}_ext_rctl")
    addr_sig = getattr(dut, f"eng{engine}_ext_addr")
    data_sig = getattr(dut, f"eng{engine}_ext_rdata")
    for cycle in range(limit):
        await RisingEdge(dut.clk)
        await ReadOnly()
        if int(rctl_sig.value) == 1 and int(addr_sig.value) == index:
            got.append((cycle, int(data_sig.value)))
            if len(got) == count:
                return got
    raise AssertionError(f"Collected only {len(got)}/{count} RCTLs of {index:#04x}")


@cocotb.test()
async def test_01_buf2_msg_count_and_24bit_cyc_lockstep(dut):
    """BUF2 (`u_ext.u_sram_b`), MSG_COUNT, and 24-bit CYC_TOP match MultiEngineEmulator cycle-for-cycle."""
    # Pad Engine 0 load to > 4,100 words across banks so cyc crosses 65,536 (CYC_TOP >= 1)!
    e0 = [
        ldi(0, 0x01), wctl(BUF2_CFG, 0),          # Engine 1 writes BUF2, Engine 0 reads BUF2
        ldi(0, 0x03), wctl(ENG_CTRL, 0),          # Start Engine 1
        wait(40),
        rctl(3, MSG_COUNT), out_uo(3),
        ldi(0, 0), wctl(BUF2_RLO, 0), NOP, NOP, NOP,
        rctl(1, BUF2_HI), rctl(2, BUF2_LO), out_uo(1), out_uo(2),
        NOP, NOP,
        rctl(1, BUF2_HI), rctl(2, BUF2_LO), out_uo(1), out_uo(2),
        rctl(0, CYC_LO), rctl(1, CYC_HI), rctl(2, CYC_TOP), out_uo(2),
        HALT,
    ]
    e1 = [
        ldi(0, 0xCA), wctl(BUF2_HI, 0), ldi(1, 0xFE), wctl(BUF2_LO, 1), wctl(MSG_COUNT, 1),
        ldi(0, 0xBE), wctl(BUF2_HI, 0), ldi(1, 0xEF), wctl(BUF2_LO, 1), wctl(MSG_COUNT, 1),
        HALT,
    ]
    pad_bank = [NOP] * 1023 + [HALT]
    images = {0: e0, 1: e1, 2: pad_bank, 3: pad_bank}
    init_cyc = await load_banks(dut, images, start_clock=True)
    assert init_cyc > 30000

    # Wait another > 36,000 cycles only if needed? Even faster: run lockstep for 120 edges at init_cyc,
    # and verify CYC_TOP == (t >> 16) by also padding bank 0 & 1 to cross 65,536 total load clocks!
    ref = MultiEngineEmulator({0: e0, 1: e1, 2: pad_bank, 3: pad_bank}, cyc=init_cyc)
    uo_seen = []
    for step_idx in range(95):
        await RisingEdge(dut.clk)
        ref_row = ref.step(0, 0)
        await ReadOnly()
        rtl_uo = int(dut.uo_out.value)
        assert rtl_uo == ref_row.uo_out, f"edge {step_idx}: RTL uo={rtl_uo:#04x} != ref {ref_row.uo_out:#04x}"
        if rtl_uo and (not uo_seen or uo_seen[-1] != rtl_uo):
            uo_seen.append(rtl_uo)

    # Expected sequence on UO_OUT: MSG_COUNT=2, 0xCA, 0xFE, 0xBE, 0xEF
    assert uo_seen[:5] == [0x02, 0xCA, 0xFE, 0xBE, 0xEF], f"unexpected uo_seen={uo_seen}"

    # Verify 24-bit CYC_TOP >= 1 across 65,536-cycle rollover by loading 4 full 1,024-word banks (65,537 clocks!)
    e0_top = [wait(20), rctl(0, CYC_LO), rctl(1, CYC_HI), rctl(2, CYC_TOP), out_uo(2), HALT]
    full_images = {
        0: e0_top + [HALT] * (1024 - len(e0_top)),
        1: pad_bank,
        2: pad_bank,
        3: pad_bank,
    }
    cyc2 = await load_banks(dut, full_images, start_clock=False)
    assert cyc2 >= 65536
    ref2 = MultiEngineEmulator(full_images, cyc=cyc2)
    for _ in range(30):
        await RisingEdge(dut.clk)
        r2 = ref2.step(0, 0)
        await ReadOnly()
        assert int(dut.uo_out.value) == r2.uo_out
    assert int(dut.uo_out.value) == ((cyc2 + 23) >> 16) & 0xFF >= 1


@cocotb.test()
async def test_02_hw_capture_40ns_1word_and_atomic_2word(dut):
    """CAP_CFG captures back-to-back 2-cycle (40 ns) edges in 1W mode and atomic 2W records without Engine 1."""
    # Part A: 1-word 40 ns capture (CAP_CFG = 0x02, CAP_MASK = 0xFF)
    prog_1w = [
        ldi(0, 0xFF), wctl(CAP_MASK, 0),
        ldi(0, 0x02), wctl(CAP_CFG, 0),
        wait(30),
        ldi(0, 0x00), wctl(CAP_CFG, 0),   # stop capture
        rctl(3, BUF_WLO), out_uo(3),
    ]
    for idx in range(6):
        prog_1w += [ldi(0, idx), wctl(BUF_RLO, 0), NOP, NOP, NOP, rctl(1, BUF_HI), rctl(2, BUF_LO)]
    prog_1w.append(HALT)

    await load_banks(dut, {0: prog_1w}, start_clock=True)
    # Wait until CAP_CFG activates, then drive 6 transitions spaced EVERY 2 CLOCKS (40 ns!)
    patterns = [0x11, 0x22, 0x44, 0x88, 0x55, 0xAA]
    for _ in range(8):
        await FallingEdge(dut.clk)
    for pat in patterns:
        dut.uio_in.value = pat
        await FallingEdge(dut.clk)
        await FallingEdge(dut.clk)

    hi_task = cocotb.start_soon(collect_rctl(dut, BUF_HI, 6))
    lo_task = cocotb.start_soon(collect_rctl(dut, BUF_LO, 6))
    wlo_vals = await collect_rctl(dut, BUF_WLO, 1)
    assert wlo_vals[0][1] == 6, f"Expected 6 captured 40ns edges, got wptr={wlo_vals[0][1]}"
    got_pins = [v for _, v in await hi_task]
    got_ts = [v for _, v in await lo_task]
    assert got_pins == patterns, f"40ns pin snapshots mismatch: {got_pins} != {patterns}"
    diffs = [(got_ts[i + 1] - got_ts[i]) & 0xFF for i in range(5)]
    assert all(d == 2 for d in diffs), f"Expected exact 2-cycle (40 ns) deltas, got {diffs}"

    # Part B: 2-word edge_capture.asm-compatible mode (CAP_CFG = 0x01) — verify wptr is NEVER odd!
    prog_2w = [
        ldi(0, 0x30), wctl(CAP_MASK, 0),
        ldi(0, 0x01), wctl(CAP_CFG, 0),
    ] + [rctl(0, BUF_WLO)] * 28 + [
        ldi(0, 0x00), wctl(CAP_CFG, 0),
        ldi(0, 0), wctl(BUF_RLO, 0), NOP, NOP, NOP,
        rctl(1, BUF_HI), rctl(2, BUF_LO),
        NOP, NOP, NOP,
        rctl(1, BUF_HI), rctl(2, BUF_LO),
        NOP, NOP, NOP,
        rctl(1, BUF_HI), rctl(2, BUF_LO),
        NOP, NOP, NOP,
        rctl(1, BUF_HI), rctl(2, BUF_LO),
        HALT,
    ]
    await load_banks(dut, {0: prog_2w}, start_clock=False)
    wlo_poll_task = cocotb.start_soon(collect_rctl(dut, BUF_WLO, 28))
    hi2_task = cocotb.start_soon(collect_rctl(dut, BUF_HI, 4))
    lo2_task = cocotb.start_soon(collect_rctl(dut, BUF_LO, 4))

    for _ in range(7):
        await FallingEdge(dut.clk)
    dut.uio_in.value = 0x10   # masked change #1 (0x00 -> 0x10)
    for _ in range(5):
        await FallingEdge(dut.clk)
    dut.uio_in.value = 0x13   # unmasked change on [1:0] ONLY — must NOT trigger!
    for _ in range(5):
        await FallingEdge(dut.clk)
    dut.uio_in.value = 0x33   # masked change #2 (0x10 -> 0x30 on [5:4])

    polled_wptrs = [v for _, v in await wlo_poll_task]
    assert all(w % 2 == 0 for w in polled_wptrs), f"Saw odd (torn) 2W wptr: {polled_wptrs}"
    assert polled_wptrs[-1] == 4, f"Expected 2 records (4 words), got {polled_wptrs[-1]}"
    h2 = [v for _, v in await hi2_task]
    l2 = [v for _, v in await lo2_task]
    # Word 1 of record 0: {pins=0x10, diff=0x10}; Word 1 of record 1: {pins=0x33, diff=0x20}
    assert (h2[1], l2[1]) == (0x10, 0x10)
    assert (h2[3], l2[3]) == (0x33, 0x20)
    t0 = (l2[0] << 8) | h2[0]
    t1 = (l2[2] << 8) | h2[2]
    assert ((t1 - t0) & 0xFFFF) == 10, f"Expected 10-cycle spacing between masked edges, got {(t1 - t0) & 0xFFFF}"


@cocotb.test()
async def test_03_message_history_archive_firmware(dut):
    """Committed `s6_message_archive.asm` archives multiple timestamped + CRC-8 messages in BUF2 and plays back any index."""
    prog = _load_s6_prog("s6_message_archive")
    messages = [(1, 0x4A), (2, 0xA5), (5, 0xC3)]  # (3-bit protocol tag, 8-bit payload)

    for query_idx, (want_tag, want_byte) in enumerate(messages):
        await load_banks(dut, {0: prog.words}, start_clock=(query_idx == 0))
        for _ in range(12):
            await FallingEdge(dut.clk)

        # Stream all 3 incoming messages into the archive
        for msg_num, (tag, payload) in enumerate(messages, 1):
            dut.ui_in.value = 0x80 | (tag << 4) | ((payload >> 4) & 0x0F)
            for _ in range(14):
                await FallingEdge(dut.clk)
            dut.ui_in.value = 0x00
            for _ in range(10):
                await FallingEdge(dut.clk)
            dut.ui_in.value = 0x80 | (payload & 0x0F)
            for _ in range(48):
                await FallingEdge(dut.clk)
            assert int(dut.uo_out.value) == msg_num, f"Expected live MSG_COUNT={msg_num}, got {int(dut.uo_out.value)}"
            dut.ui_in.value = 0x00
            for _ in range(10):
                await FallingEdge(dut.clk)

        # Issue random-access query (tag 7 = 0x70 | query_idx) and capture streamed 4-byte record!
        streamed = []
        prev_uo = int(dut.uo_out.value)
        dut.ui_in.value = 0x80 | 0x70 | query_idx
        for _ in range(40):
            await RisingEdge(dut.clk)
            await ReadOnly()
            cur = int(dut.uo_out.value)
            if cur != prev_uo or (len(streamed) == 0 and cur == ((want_tag << 4) | ((want_byte >> 4) & 0xF))):
                if not streamed or cur != streamed[-1]:
                    streamed.append(cur)
                prev_uo = cur
            if int(dut.u_core.halted.value) == 1:
                break
        want_hdr = (want_tag << 4) | ((want_byte >> 4) & 0x0F)
        want_crc = crc8_atm(want_byte)
        assert streamed[:3] == [want_hdr, want_byte, want_crc], (
            f"Query idx {query_idx}: got {[hex(x) for x in streamed]}, expected {[hex(want_hdr), hex(want_byte), hex(want_crc)]}"
        )


@cocotb.test()
async def test_04_closed_loop_auto_adaptation_firmware(dut):
    """Committed `s6_auto_adapt_tx.asm` tries SPI -> I2C -> UART and locks onto whichever peer answers cleanly."""
    prog = _load_s6_prog("s6_auto_adapt_tx")

    def check_result(expected):
        assert int(dut.u_core.halted.value) == 1, f"no HALT for expected result {expected:#04x}"
        assert int(dut.uo_out.value) == expected, f"expected {expected:#04x}, got {int(dut.uo_out.value):#04x}"
        assert int(dut.u_ext.msg_count.value) == 1, "expected exactly one archived result"

    # Scenario A: Peer responds to SPI (toggles MISO = UIO[2] when CS_N = UIO[0] drops low)
    await load_banks(dut, {0: prog.words}, start_clock=True)
    dut.uio_in.value = 0x0C
    for _ in range(250):
        await RisingEdge(dut.clk)
        await ReadOnly()
        oe = int(dut.uio_oe.value)
        out_v = int(dut.uio_out.value)
        if int(dut.u_core.halted.value) == 1:
            break
        await FallingEdge(dut.clk)
        # Follow chip's driven pins (no contention) while peer toggles MISO (UIO[2]) once CS_N=0
        cs_low = (oe & 0x01) and not (out_v & 0x01)
        peer_idle = 0x08 if cs_low else 0x0C  # UIO[2] drops 1 -> 0 when CS_N=0
        dut.uio_in.value = (peer_idle & ~oe) | (out_v & oe)
    check_result(0x12)

    # Scenario B: External peer holds UIO[1] low (causing push-pull CONTEND on SPI even if UIO[2] moves!),
    # then ACKs the I2C address and data bytes by pulling SDA low on clocks 9 and 18.
    await load_banks(dut, {0: prog.words}, start_clock=False)
    dut.uio_in.value = 0x1C
    scl_high, ack = True, False
    rises = 0
    ack_clocks = []
    for _ in range(3500):
        await RisingEdge(dut.clk)
        await ReadOnly()
        if int(dut.u_core.halted.value) == 1:
            break
        od = int(dut.uio_od.value)
        oe = int(dut.uio_oe.value)
        out_v = int(dut.uio_out.value)
        await FallingEdge(dut.clk)
        peer = 0x1C
        if od == 0 and (oe & 0x02):
            # Toggle MISO exactly as in scenario A. Only MOSI disagrees with the chip.
            if (oe & 0x01) and not (out_v & 0x01):
                peer &= ~0x04
            out_v &= ~0x02
        elif od == 0x0C:
            # Set the ACK during SCL low and hold it through the entire high phase.
            if scl_high and (oe & 0x04):
                ack = rises in (8, 17)
            elif not scl_high and not (oe & 0x04):
                rises += 1
                if ack:
                    assert not (oe & 0x08), f"SDA still driven at ACK clock {rises}"
                    ack_clocks.append(rises)
            scl_high = not (oe & 0x04)
            if ack:
                peer &= ~0x08
        dut.uio_in.value = (peer & ~oe) | (out_v & oe)
    assert ack_clocks == [9, 18], f"Unexpected I2C ACK slots {ack_clocks}"
    check_result(0x22)

    # SPI silence and an I2C NACK lead to UART. Start + 0x55 + stop gives
    # ten edges at two clocks per bit. Stretch one bit to keep the count
    # identical while testing that the firmware actually checks timestamps.
    reply = [0, 0, 1, 1] * 5
    stretched = reply[:10] + [reply[9]] + reply[10:]
    for samples, expected in ((reply, 0x32), (stretched, 0xF2), ([], 0xF4)):
        await load_banks(dut, {0: prog.words}, start_clock=False)
        dut.uio_in.value = 0x1C
        reply_countdown = None
        index = 0
        for _ in range(3500):
            await RisingEdge(dut.clk)
            await ReadOnly()
            if int(dut.u_core.halted.value) == 1:
                break
            oe = int(dut.uio_oe.value)
            out_v = int(dut.uio_out.value)
            tx_low = (int(dut.uo_out.value) & 1) == 0
            if reply_countdown is None and int(dut.u_ext.cap_mode.value) == 2 and tx_low:
                reply_countdown = 112
            await FallingEdge(dut.clk)
            base_uio = (0x1C & ~oe) | (out_v & oe)
            if reply_countdown is not None:
                if reply_countdown > 0:
                    reply_countdown -= 1
                elif index < len(samples):
                    base_uio = (base_uio & ~0x10) | (samples[index] << 4)
                    index += 1
            dut.uio_in.value = base_uio
        assert reply_countdown == 0 and index == len(samples), "UART exchange ended early"
        assert int(dut.u_ext.wnext.value) == (10 if samples else 0)
        check_result(expected)


@cocotb.test()
async def test_05_two_simultaneous_independent_channels(dut):
    """Engines 0 & 2 + CAP1/BUF1 & CAP2/BUF2 decode two asynchronous channels concurrently with zero crosstalk."""
    prog_a = _load_s6_prog("s6_dual_channel_a")
    prog_b = _load_s6_prog("s6_dual_channel_b")

    await load_banks(dut, {0: prog_a.words, 2: prog_b.words}, start_clock=True)
    for _ in range(20):
        await FallingEdge(dut.clk)

    # Toggle Channel A (UIO[4]) every 7 cycles (6 times), Channel B (UIO[6]) every 5 cycles (6 times),
    # PLUS noise on unmasked pins UIO[0,1,2,3,5,7] every cycle!
    ch_a = 0
    ch_b = 0
    cnt_a = 0
    cnt_b = 0
    for step in range(1, 140):
        noise = (step * 0x2B) & 0xAF  # bits 7,5,3,2,1,0 noisy every single clock!
        if step % 7 == 0 and cnt_a < 6:
            ch_a ^= 1
            cnt_a += 1
        if step % 5 == 0 and cnt_b < 6:
            ch_b ^= 1
            cnt_b += 1
        dut.uio_in.value = noise | (ch_a << 4) | (ch_b << 6)
        await FallingEdge(dut.clk)

    for _ in range(120):
        await RisingEdge(dut.clk)
        await ReadOnly()
        if int(dut.u_core.halted.value) == 1 and int(dut.u_eng2_core.halted.value) == 1:
            break

    assert int(dut.u_core.halted.value) == 1, "Channel A (Engine 0) did not complete 6 edges"
    assert int(dut.u_eng2_core.halted.value) == 1, "Channel B (Engine 2) did not complete 6 edges"
    assert int(dut.uo_out.value) == 0x66, f"Expected UO_OUT = 0x66 (6 edges on ChB | 6 edges on ChA), got {int(dut.uo_out.value):#04x}"
    # Verify Engines 1 and 3 were NEVER even started (completely free for TX or classification!)
    assert (int(dut.eng_run_mask.value) & 0x0A) == 0


@cocotb.test()
async def test_06_firmware_replay(dut):
    """Match every run cycle of the wire-level firmware fixtures against RTL."""
    await replay_firmware(dut, load_banks)


async def _control_trace(dut, program, pins, *, start_clock=True):
    """Run a straight-line program. All RCTLs target R1. Edge 0 primes the fetch.

    pins maps monitor cycles to (UI, UIO). Drive the inputs two cycles
    earlier, before the two-flop synchronizer. Independent expectations
    below check that the sampled levels and timestamps line up with RCTL.
    """
    assert all(cycle >= 2 for cycle in pins)
    images = {0: program + [HALT]}
    origin = await load_banks(dut, images, start_clock=start_clock)
    model = MultiEngineEmulator(images, cyc=origin)
    ui = uio = 0
    reads = []
    for edge in range(1024):
        ui, uio = pins.get(edge + 2, (ui, uio))
        dut.ui_in.value = ui
        dut.uio_in.value = uio
        reading = edge and int(dut.eng0_ext_rctl.value)
        if reading:
            addr = int(dut.eng0_ext_addr.value)
            data = int(dut.eng0_ext_rdata.value)
        await RisingEdge(dut.clk)
        model.step(ui, uio)
        await ReadOnly()
        if reading:
            want = model.engines[0].regs[1]
            assert data == want, f"edge {edge} RCTL {addr:#x}: RTL {data:#x}, model {want:#x}"
            reads.append(data)
        if model.engines[0].halted:
            assert int(dut.u_core.halted.value) == 1
            return origin, reads
        await FallingEdge(dut.clk)
    raise AssertionError("control trace did not halt")


@cocotb.test()
async def test_07_capture_and_read_across_wrap(dut):
    """Both SRAMs sustain capture while read, on either phase, across address 1023."""
    for phase in (0, 1):
        program = [
            ldi(0, 0xFF), wctl(BUF_WLO, 0), wctl(BUF_RLO, 0), wctl(BUF2_WLO, 0), wctl(BUF2_RLO, 0),
            ldi(0, 3), wctl(BUF_WHI, 0), wctl(BUF_RHI, 0), wctl(BUF2_WHI, 0), wctl(BUF2_RHI, 0),
            wctl(CAP_MASK, 0), wctl(CAP2_MASK, 0),
            ldi(0, 2), wctl(CAP_CFG, 0),     # fast UIO
            ldi(0, 5), wctl(CAP2_CFG, 0),    # two-word UI
        ]
        first = len(program) + 1 + phase
        # Change unmasked bits every clock to distinguish sample time from SRAM write time.
        pins = {first + i: (((i + 1) << 2) | ((1 + i // 4) & 1),
                            (i << 2) | ((1 + i // 2) & 1)) for i in range(16)}
        commit = first + 3 + phase  # word 1 uses the second even slot after the event
        program += [NOP] * (commit - 1 - len(program))
        program += [rctl(1, BUF2_WLO), rctl(1, BUF2_WLO), rctl(1, BUF2_WHI)]
        # First read two cycles after observing the move. Subsequent reads are
        # exactly four cycles after auto-increment, as specified by DR 0037.
        program += [rctl(1, BUF2_HI), rctl(1, BUF2_LO), rctl(1, BUF_HI), rctl(1, BUF_LO), NOP] * 8
        program += [rctl(1, k) for k in (CAP_CFG, CAP2_CFG, BUF_WLO, BUF2_WLO, BUF_RLO, BUF2_RLO)]
        origin, got = await _control_trace(dut, program, pins, start_clock=phase == 0)
        assert got[:3] == [0xFF, 1, 0], f"phase {phase}: non-atomic two-word wrap {got[:3]}"
        expected = []
        for i in range(8):
            edge = first + 2 * i
            stamp = (origin + edge) & 0xFFFF
            expected += [pins[edge - 2][0], 1] if i & 1 else [stamp & 0xFF, stamp >> 8]
            expected += [pins[edge][1], stamp & 0xFF]
        assert got[3:-6] == expected, f"phase {phase}: wrong pin sample, mask, or timestamp"
        assert got[-6:] == [2, 5, 7, 7, 7, 7], f"phase {phase}: unexpected status/pointers {got[-6:]}"


@cocotb.test()
async def test_08_capture_overflow_and_disarm(dut):
    """A blocked event sets sticky overflow. Disarm and rearm drain accepted records."""
    for cfg, mask, wlo, hi, lo in (
        (CAP_CFG, CAP_MASK, BUF_WLO, BUF_HI, BUF_LO),
        (CAP2_CFG, CAP2_MASK, BUF2_WLO, BUF2_HI, BUF2_LO),
    ):
        for mode in (1, 2):
            program = [
                ldi(0, 3), wctl(mask, 0), ldi(0, mode), wctl(cfg, 0),
                ldi(2, 2), wctl(mask, 2),  # edge 6 still uses the old mask
                NOP, NOP, NOP, NOP, rctl(1, cfg),
                NOP, wctl(cfg, 3), rctl(1, cfg),  # stop one clock after event 2
                wctl(cfg, 2), rctl(1, wlo), rctl(1, wlo), rctl(1, cfg),
            ]
            words = 4 if mode == 1 else 3
            program += [rctl(1, hi), rctl(1, lo), NOP, NOP, NOP] * words
            pins = {6: (0, 1), 13: (0, 0), 15: (0, 3)}
            if mode == 1:
                # A one-clock pulse exactly on the word-0 SRAM write.
                pins.update({8: (0, 3), 9: (0, 1), 12: (0, 3)})
            else:
                # This change persists beyond the blocked slot. It must set
                # overflow, then record the resting state at the next slot.
                pins.update({7: (0, 3), 12: (0, 1)})
            origin, got = await _control_trace(dut, program, pins, start_clock=cfg == CAP_CFG and mode == 1)
            before_publish = 2 if mode == 1 else 3
            assert got[:5] == [0x40 | mode, 0xC0, before_publish, words, 2], (cfg, mode, got[:5])
            expected = []
            if mode == 1:
                for edge, changed in ((6, 1), (12, 2)):
                    stamp = (origin + edge) & 0xFFFF
                    expected += [stamp & 0xFF, stamp >> 8, pins[edge][1], changed]
            else:
                # The change first seen at clock 7 is recorded at clock 8.
                for edge, value in ((6, 1), (8, 3), (12, 1)):
                    expected += [value, (origin + edge) & 0xFF]
            assert got[5:] == expected, (cfg, mode, got[5:], expected)


@cocotb.test()
async def test_09_watch_reply_at_deadline(dut):
    """The final sample wins over expiry. A reply one clock later is ignored."""
    for prescale, divisor in enumerate((1, 16, 256)):
        for on_time in (False, True):
            program = [
                ldi(0, 1), wctl(WATCH_MASK, 0), wctl(WATCH_LO, 0),
                ldi(0, 4 | prescale), wctl(WATCH_CFG, 0),  # use UI, keep counting after reply
            ]
            deadline = len(program) + divisor
            if divisor > 1:
                program += [wait(divisor - 2)]
            program += [rctl(1, WATCH_CFG), rctl(1, WATCH_CFG), rctl(1, WATCH_LO)]
            # The arm edge defines the baseline. UIO noise must never count as a UI reply.
            pins = {5: (1, 0), deadline: (0 if on_time else 1, 1), deadline + 1: (0, 0)}
            _, got = await _control_trace(dut, program, pins, start_clock=prescale == 0 and not on_time)
            assert got == [0x11, 0x12 if on_time else 0x14, 0], (divisor, on_time, got)


@cocotb.test()
async def test_10_watch_snapshot_zero_and_level_ack(dut):
    """High-byte snapshot across borrow, zero reload, and a low ACK held since arm."""
    program = [
        ldi(2, 1), wctl(WATCH_HI, 2), wctl(WATCH_MASK, 2), wctl(WATCH_CFG, 3),
        rctl(1, WATCH_LO), rctl(1, WATCH_HI),  # 0x0100 -> 0x00ff between reads
        ldi(0, 3), wctl(WATCH_CFG, 0), wctl(WATCH_HI, 3),
        ldi(0, 0x30), wctl(WATCH_CFG, 0), rctl(1, WATCH_CFG),  # zero reload
        wctl(WATCH_LO, 2), wctl(WATCH_CFG, 0), rctl(1, WATCH_CFG),
        rctl(1, WATCH_CFG), rctl(1, WATCH_LO),  # freeze wins on the last tick
        wctl(WATCH_CFG, 0), wctl(WATCH_MASK, 3), rctl(1, WATCH_CFG),
        wctl(WATCH_CFG, 0), rctl(1, WATCH_CFG), rctl(1, WATCH_CFG),
    ]
    # The mask write on edge 19 still observes the previous mask. The next
    # window has a zero mask, so an equally low line times out.
    _, got = await _control_trace(dut, program, {})
    assert got == [0, 1, 0x64, 0x61, 0x62, 1, 0x62, 0x61, 0x64], got


@cocotb.test()
async def test_11_watch_contention_per_pin(dut):
    """A second pin switching every clock must not hide a stable pin mismatch."""
    # UIO[0] toggles while UIO[1] drives zero. Pin 2 is open drain and
    # pin 3 is an input. Both disagree with their output latches throughout.
    def out_uio(rs):
        return 0xA300 | (rs << 10)

    program = [
        ldi(0, 3), wctl(UIO_DIR, 0), ldi(0, 4), wctl(UIO_OD, 0),
        ldi(0, 0x80), wctl(WATCH_MASK, 0),
        ldi(0, 16), wctl(WATCH_LO, 0), wctl(WATCH_CFG, 3), ldi(2, 1),
    ] + [out_uio(2), out_uio(3)] * 5 + [
        rctl(1, WATCH_CFG), rctl(1, WATCH_CFG), wait(3),
        rctl(1, WATCH_CFG), wctl(WATCH_CFG, 3), rctl(1, WATCH_CFG),
    ]
    # A one-cycle round trip plus two sampler stages on UIO[0].
    pins = {3: (0, 0x0C)}
    for edge in range(11, 21):
        pins[edge + 4] = (0, 0x0C | (edge & 1))
    for contend in (False, True):
        if contend:
            for sample in range(21, 25):
                pins[sample] = (0, pins[sample][1] | 2)
        _, got = await _control_trace(dut, program, pins, start_clock=not contend)
        assert got == ([1, 9, 0x0C, 1] if contend else [1, 1, 4, 1]), (contend, got)


@cocotb.test()
async def test_12_capture_ignores_changes_while_masked(dut):
    """Enabling a held level is neither a transition nor writer overflow."""
    for cfg, mask, wlo in (
        (CAP_CFG, CAP_MASK, BUF_WLO), (CAP2_CFG, CAP2_MASK, BUF2_WLO),
    ):
        for mode in (1, 2):
            program = [
                ldi(0, mode), wctl(cfg, 0),  # initially no pins selected
                ldi(0, 1), NOP, NOP, wctl(mask, 0),
                wait(5), rctl(1, cfg), rctl(1, wlo),
                wait(5), rctl(1, cfg), rctl(1, wlo),
            ]
            # A rise before unmask, followed by a single selected falling edge.
            _, got = await _control_trace(dut, program, {4: (0, 1), 15: (0, 0)},
                                          start_clock=cfg == CAP_CFG and mode == 1)
            assert got == [mode, 0, mode, 2 if mode == 1 else 1], (cfg, mode, got)
