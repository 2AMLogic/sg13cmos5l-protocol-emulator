# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""DR 0037 on the RTL: program pages, the shared buffer and the cycle counter.

Programs are built from raw words, so this bench does not depend on the
assembler knowing the new indices. The buffer checks read what an engine's
RCTL returns, in the cycle it executes.
"""
import binascii
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

PM_ADDR, PM_HI, PM_LO, RUN = 0x02, 0x03, 0x04, 0x05
ENG_CTRL = 0x1A
PM_PAGE, BUF_CFG, WLO, WHI, RLO, RHI, HI, LO, CYC_LO, CYC_HI = range(0x20, 0x2A)
NOP, HALT = 0x0000, 0xF000


def ldi(rd, v): return 0x1000 | rd << 10 | v & 255
def wctl(k, rs): return 0xA000 | rs << 10 | k
def rctl(rd, k): return 0x9200 | rd << 10 | k
def out(rs): return 0xA200 | rs << 10
def add(rd, rs): return 0x3000 | rd << 10 | rs << 8
def sub(rd, rs): return 0x4000 | rd << 10 | rs << 8
def wait(n): return 0xB000 | n
def jmp(a): return 0xC000 | a
def bz(a): return 0xD000 | a
def bnz(a): return 0xE000 | a


async def load(dut, images, clock=True):
    """Serial load, one image per engine bank, then run."""
    if clock:
        cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    else:
        await FallingEdge(dut.clk)
    dut.ena.value = 1
    dut.uio_in.value = 0
    dut.ui_in.value = 0x80
    dut.rst_n.value = 0
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)
    for eng, words in images.items():
        for w in words:
            for b in range(15, -1, -1):
                dut.ui_in.value = 0x80 | eng << 2 | w >> b & 1
                await FallingEdge(dut.clk)
    dut.ui_in.value = 0


async def reads(dut, index, count, engine=0, limit=60000):
    """(cycle, value) of the next `count` RCTLs of `index` on an engine."""
    got = []
    rctl_, addr, data = (getattr(dut, f"eng{engine}_ext_{n}") for n in ("rctl", "addr", "rdata"))
    for cycle in range(limit):
        await RisingEdge(dut.clk)
        await ReadOnly()
        if rctl_.value == 1 and int(addr.value) == index:
            got.append((cycle, int(data.value)))
            if len(got) == count:
                return got
    raise AssertionError(f"only {len(got)} of {count} reads of {index:#x}")


async def markers(dut, count, limit=4000):
    seen = []
    for _ in range(limit):
        await RisingEdge(dut.clk)
        await ReadOnly()
        if dut.run_phase.value == 1:
            v = int(dut.uo_out.value)
            if v and (not seen or v != seen[-1]):
                seen.append(v)
        if len(seen) == count:
            return seen
    raise AssertionError(f"saw only {seen}")


@cocotb.test()
async def test_four_pages_load_run_and_crc(dut):
    """1,024 words load and check, a longer load saturates, and RUN reaches every page."""
    rng = random.Random(34)
    image = [rng.randrange(65536) for _ in range(1024)]
    for page, target, at in ((0, 2, 0), (2, 1, 7), (1, 3, 200), (3, 0, 90)):
        code = [ldi(0, 0x50 + page), out(0), ldi(1, target << 4),
                ldi(2, {2: 7, 1: 200, 3: 90, 0: 40}[target]), wctl(PM_PAGE, 1), wctl(RUN, 2)]
        image[page * 256 + at:page * 256 + at + len(code)] = code
    image[40:44] = [rctl(0, PM_PAGE), ldi(0, 0x5F), out(0), HALT]
    await load(dut, {0: image + [0xDEAD] * 3})
    await FallingEdge(dut.clk)
    want = binascii.crc_hqx(b"".join(w.to_bytes(2, "big") for w in image), 0)
    assert int(dut.eng0_pm_crc.value) == want, "CRC does not cover exactly the 1,024 words"
    assert await markers(dut, 5) == [0x50, 0x52, 0x51, 0x53, 0x5F]


@cocotb.test()
async def test_data_pages_are_separate(dut):
    """The same PM_ADDR in pages 1 to 3 holds three different words."""
    code = []
    for page in (1, 2, 3):
        code += [ldi(0, page), wctl(PM_PAGE, 0), ldi(0, 0x33), wctl(PM_ADDR, 0),
                 ldi(0, 0xA0 | page), wctl(PM_HI, 0), ldi(0, 0x10 | page), wctl(PM_LO, 0)]
    for page in (3, 1, 2):
        code += [ldi(0, page), wctl(PM_PAGE, 0), ldi(0, 0x33), wctl(PM_ADDR, 0),
                 rctl(1, PM_HI), out(1), rctl(1, PM_LO), out(1)]
    await load(dut, {0: code + [HALT]})
    assert await markers(dut, 6) == [0xA3, 0x13, 0xA1, 0x11, 0xA2, 0x12]


def writer(blocks, gap):
    """Engine 1: 256 * blocks words, high byte the block, low byte counting."""
    return [ldi(0, 0), ldi(1, 1), ldi(2, 1), ldi(3, blocks),
            wctl(HI, 2), wctl(LO, 0), wait(gap), add(0, 1), bnz(4),
            add(2, 1), sub(3, 1), bnz(4), HALT]


READER = [ldi(0, 0x01), wctl(BUF_CFG, 0), ldi(0, 0x23), wctl(ENG_CTRL, 0)]
_P = len(READER)
READER += [rctl(0, WLO), rctl(2, RLO), sub(0, 2), bz(_P),
           rctl(0, HI), rctl(1, LO), jmp(_P)]


@cocotb.test()
async def test_buffer_between_two_engines(dut):
    """Every word arrives once and in order, past the wrap, at every write spacing tried."""
    for gap, blocks in ((8, 5), (9, 1), (10, 1), (11, 1), (30, 1)):
        await load(dut, {0: READER, 1: writer(blocks, gap)}, clock=gap == 8)
        n = 256 * blocks
        his = cocotb.start_soon(reads(dut, HI, n))
        lows = [v for _, v in await reads(dut, LO, n)]
        highs = [v for _, v in await his]
        assert lows == [i % 256 for i in range(n)], f"gap {gap}"
        assert highs == [1 + i // 256 for i in range(n)], f"gap {gap}"


@cocotb.test()
async def test_buffer_at_its_stated_limits(dut):
    """Writes 2 cycles apart, and a read 4 cycles after the pointer moves, on both slot phases."""
    for phase in (0, 1):
        code = [NOP] * phase
        for i in range(8):
            code += [ldi(0, 0x40 + i), wctl(LO, 0)]
        code += [NOP] * 6
        for i in (5, 0, 7, 2):
            code += [ldi(1, i), wctl(RLO, 1), NOP, NOP, NOP, rctl(2, LO)]
            code += [NOP, NOP, NOP, rctl(2, LO)] if i < 7 else []
        await load(dut, {0: code + [HALT]}, clock=phase == 0)
        got = [v for _, v in await reads(dut, LO, 7)]
        assert got == [0x45, 0x46, 0x40, 0x41, 0x47, 0x42, 0x43], (phase, [hex(v) for v in got])


@cocotb.test()
async def test_cycle_counter(dut):
    """Two samples differ by exactly the cycles between them, across a low-byte carry."""
    code = [rctl(0, CYC_LO), wait(255), rctl(1, CYC_HI), wait(99), rctl(0, CYC_LO), rctl(1, CYC_HI), HALT]
    await load(dut, {0: code})
    hi = cocotb.start_soon(reads(dut, CYC_HI, 2))
    lo = await reads(dut, CYC_LO, 2)
    hi = await hi
    first, second = (h[1] << 8 | l[1] for h, l in zip(hi, lo))
    assert (second - first) % 65536 == lo[1][0] - lo[0][0] == 1 + 256 + 1 + 100
