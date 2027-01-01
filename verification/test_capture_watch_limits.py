# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""Measure the limits that DR 0039 publishes for the recorders, CONTEND and MSG_COUNT.

It drives `protocol_extension` through its registers and finds each limit from both
sides: the last value that works and the first that does not. Pins change on falling
clock edges, so the first rising edge after a change is edge 1. Every test runs on both
recorders, or on every pin, unless it says otherwise.
"""

import cocotb

from test_capture_watch_model import (
    BUFS, WATCH_CFG, WATCH_HI, WATCH_LO, WATCH_MASK, Bench, measure_delay, swap)

FULL, FAST = 1, 2
MSG_COUNT, BUF2_CFG = 0x39, 0x31


async def toggles(t, b, mode, spacing, count, src=0):
    """`count` changes of one pin, `spacing` clocks apart. Returns (ovf, write pointer)."""
    t.set(src, 0)
    await t.tick(6)
    await t.begin(b, mode, src, 0xFF)
    await t.tick(8)
    for k in range(count):
        t.set(src, (k + 1) & 1)
        await t.tick(spacing)
    return await t.end(b)


@cocotb.test()
async def sustained_spacing(dut):
    """Full mode keeps up at 4 clocks, not at 3. Fast mode keeps up at 2, not at 1."""
    t = Bench(dut)
    await t.start()
    for b in BUFS:
        for mode, words, limit in ((FULL, 2, 4), (FAST, 1, 2)):
            for phase in (0, 1):
                for spacing in range(1, 7):
                    await t.tick(1 + (t.n + phase) % 2)
                    ovf, end = await toggles(t, b, mode, spacing, 200)
                    kept = end // words
                    dut._log.info(f"LIMIT recorder {b} mode {mode} spacing {spacing}: ovf {ovf} kept {kept}/200")
                    assert (not ovf and kept == 200) == (spacing >= limit), (b, mode, spacing, ovf, kept)
                    assert ovf == (spacing < limit), "a lost or late change without the flag"


@cocotb.test()
async def ring_capacity_and_silent_wrap(dut):
    """512 / 1,024 edges fit. One more overwrites the oldest and sets no flag."""
    t = Bench(dut)
    await t.start()
    for b in BUFS:
        for mode, words, depth, spacing in ((FULL, 2, 512, 4), (FAST, 1, 1024, 2)):
            ovf, end = await toggles(t, b, mode, spacing, depth)
            first = await t.words(b, 0, words)
            assert (ovf, end) == (False, 0), "a full ring returns the pointer to 0"
            ovf, end = await toggles(t, b, mode, spacing, depth + 1)
            again = await t.words(b, 0, words)
            assert (ovf, end) == (False, words), "the wrap sets no overflow flag"
            pins = [(w[-1] >> 8) & 1 for w in (first, again)]
            assert pins == [1, (depth + 1) & 1]
            stamp = [swap(w[0]) if mode == FULL else w[0] & 0xFF for w in (first, again)]
            assert stamp[0] != stamp[1] or mode == FAST
            dut._log.info(f"LIMIT recorder {b} mode {mode}: {depth} edges fill the ring in {depth * spacing} clocks")


@cocotb.test()
async def timestamp_ambiguity(dut):
    """The recorded difference equals the gap up to 2^n - 1 clocks, then wraps."""
    t = Bench(dut)
    await t.start()
    for b in BUFS:
        for mode, bits in ((FAST, 8), (FULL, 16)):
            top = 1 << bits
            for gap in (top - 1, top, top + 7):
                t.set(0, 0)
                await t.tick(6)
                await t.begin(b, mode, 0, 0xFF)
                await t.tick(8)
                t.set(0, 1)
                await t.tick(gap)
                t.set(0, 0)
                ovf, end = await t.end(b)
                got = await t.words(b, 0, end)
                stamps = [swap(w) for w in got[::2]] if mode == FULL else [w & 0xFF for w in got]
                assert not ovf and len(stamps) == 2
                assert (stamps[1] - stamps[0]) % top == gap % top
                dut._log.info(f"LIMIT recorder {b} mode {mode}: gap {gap} reads as {(stamps[1] - stamps[0]) % top}")


@cocotb.test()
async def contend_latency(dut):
    """Edges until CONTEND latches, for each pin, after either way of starting a conflict."""
    t = Bench(dut)
    await t.start()
    d = dut

    async def arm():
        await t.write(WATCH_CFG, 3)
        for index, value in ((WATCH_MASK, 0), (WATCH_LO, 0xFF), (WATCH_HI, 0xFF), (WATCH_CFG, 0)):
            await t.write(index, value)

    async def latency():
        for n in range(1, 20):
            await t.tick()
            if int(d.watch_contend.value):
                return n
        return None

    for pin in range(8):
        bit = 1 << pin
        for level in (0, 1):
            here, there = bit * level, bit * (1 - level)
            d.pin_uio_oe.value, d.pin_uio_od.value = bit, 0
            # The chip has held its level for a while. Somebody else then forces the pad.
            d.pin_uio_out.value = here
            t.set(0, here)
            await t.tick(12)
            await arm()
            t.set(0, there)
            assert await latency() == 3, (pin, level)
            # The pad is stuck. The chip then changes its output against it.
            d.pin_uio_out.value = there
            await t.tick(12)
            await arm()
            d.pin_uio_out.value = here
            assert await latency() == 6, (pin, level)
            # A conflict shorter than that, during toggling, is not reported.
            d.pin_uio_out.value = there
            await t.tick(12)
            await arm()
            d.pin_uio_out.value = here
            await t.tick(5)
            d.pin_uio_out.value = there
            assert await latency() is None, (pin, level)
            # Never for an open-drain pin, nor while the monitor is disarmed.
            d.pin_uio_od.value = bit
            await arm()
            d.pin_uio_out.value = here
            assert await latency() is None
            d.pin_uio_od.value = 0
            d.pin_uio_out.value = there
            await t.tick(12)
            await arm()
            await t.write(WATCH_CFG, 3)
            d.pin_uio_out.value = here
            assert await latency() is None
    d._log.info("LIMIT contend: 3 edges after an outside override, 6 after our own change")


@cocotb.test()
async def message_count_wraps(dut):
    """255 commits read as 255. The next one reads as 0, with no flag."""
    t = Bench(dut)
    await t.start()
    await t.write(BUF2_CFG, 0)
    for n in range(1, 258):
        await t.write(MSG_COUNT, 0)
        assert await t.read(MSG_COUNT) == n % 256


@cocotb.test()
async def both_recorders_at_their_limits_together(dut):
    """Recorder 1 in full mode at 4 clocks and recorder 2 in fast mode at 2, on two sources."""
    t = Bench(dut)
    await t.start()
    await measure_delay(t)
    t.set(0, 0)
    t.set(1, 0)
    await t.tick(6)
    await t.begin(1, FULL, 0, 0xFF)
    await t.begin(2, FAST, 1, 0xFF)
    await t.tick(8)
    for k in range(800):
        if k % 2 == 0:
            t.set(0, (k // 2 + 1) & 1)
        t.set(1, (k + 1) & 1)
        await t.tick(2)
    assert await t.end(1) == (False, 800)
    assert await t.end(2) == (False, 800)
