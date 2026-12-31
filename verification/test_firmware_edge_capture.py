# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""firmware/asm/edge_capture.asm on the RTL (DR 0037 buffer and counter).

The bench keeps its own per-cycle history of the pins and works out, from the
sampling rule the program states (3 cycles idle, 11 after a record), exactly
which records must be in the buffer. Content, time and order must all match.
"""
import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

HEX = Path(__file__).resolve().parents[1] / "firmware/build/edge_capture.hex"
CAPTURE = [int(x, 16) for x in HEX.read_text().split()]
# Engine 0: BUF_CFG = writer 1, reader 2; run Engine 1; stop.
SETUP = [0x1021, 0xA021, 0x1003, 0xA01A, 0xF000]
POLL, AFTER_RECORD, STAMP = 3, 11, 4


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.ena.value, dut.uio_in.value, dut.ui_in.value, dut.rst_n.value = 1, 0xF0, 0x80, 0
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)
    for eng, words in ((0, SETUP), (1, CAPTURE)):
        for w in words:
            for b in range(15, -1, -1):
                dut.ui_in.value = 0x80 | eng << 2 | w >> b & 1
                await FallingEdge(dut.clk)
    dut.ui_in.value = 0


def expected(pins, first):
    """Records from the pin history alone; `first` is the cycle of the first poll."""
    state, now, out = pins[first - 1], first, []
    while now < len(pins):
        if pins[now] != state:
            t = now + STAMP
            out.append(((t & 0xFF) << 8 | t >> 8 & 0xFF, pins[now] << 8 | pins[now] ^ state))
            state = pins[now]
            now += AFTER_RECORD
        else:
            now += POLL
    return out


async def run(dut, gaps, rng, lines=0xF0):
    """Drive one change per gap (in cycles); return pin history and stored words."""
    await start(dut)
    history, stored, first = {}, [], None
    changes, level, left = iter(gaps), 0xF0, 40
    done = 0
    while done < 40:
        # pins for the next rising edge
        left -= 1
        if left <= 0:
            try:
                left = next(changes)
                level ^= rng.choice([1 << b for b in range(8) if lines >> b & 1] + [lines & rng.randrange(1, 256) or lines])
            except StopIteration:
                left = 10**9
        if left > 10**8:
            done += 1
        dut.uio_in.value = level
        await RisingEdge(dut.clk)
        await ReadOnly()
        await FallingEdge(dut.clk)
        # after the edge the counter is one more than the cycle that edge ended
        cyc = int(dut.u_ext.cyc.value) - 1 & 0xFFFF
        turn = max(history) >> 16 if history else 0
        if history and cyc < max(history) & 0xFFFF:
            turn += 1
        history[turn << 16 | cyc] = level
        if first is None and dut.eng_run_mask.value.to_unsigned() & 2 and int(dut.u_eng1_core.pc.value) == 2:
            first = turn << 16 | cyc   # the edge that ended the first IN R1
        if dut.u_ext.mem_wen.value == 1:
            stored.append((int(dut.u_ext.wr_addr.value), int(dut.u_ext.wr_word.value)))
    base = min(history)
    pins = [history.get(c, history[base]) for c in range(max(history) + 1)]
    assert first is not None, "the capture engine never polled"
    return pins, stored, first


def compare(pins, stored, first):
    want = expected(pins, first)
    flat = [w for r in want for w in r]
    assert [a for a, _ in stored] == [i & 0x3FF for i in range(len(stored))], "addresses are not consecutive"
    got = [w for _, w in stored]
    assert got == flat, next((i, hex(g), hex(w)) for i, (g, w) in enumerate(zip(got + [0] * 9, flat + [0] * 9)) if g != w)
    return want


@cocotb.test()
async def test_records_match_the_pins_exactly(dut):
    rng = random.Random(41)
    gaps = [rng.choice([rng.randrange(1, 14), rng.randrange(14, 60), rng.randrange(60, 900)]) for _ in range(260)]
    want = compare(*await run(dut, gaps, rng, lines=0xFF))
    dut._log.info(f"{len(want)} records from {len(gaps)} changes")
    assert 120 < len(want) < 260   # some changes fall between samples, and that is part of the check


@cocotb.test()
async def test_no_edge_is_lost_at_the_stated_rate(dut):
    """Changes at least 14 cycles (280 ns) apart are all recorded, past a full ring."""
    rng = random.Random(42)
    gaps = [rng.randrange(14, 40) for _ in range(700)]
    want = compare(*await run(dut, gaps, rng))
    assert len(want) == 700


@cocotb.test()
async def test_gap_longer_than_the_counter(dut):
    """A gap past 65,536 cycles wraps the time stamp and nothing else."""
    rng = random.Random(43)
    want = compare(*await run(dut, [20, 66000, 20], rng))
    assert len(want) == 3
