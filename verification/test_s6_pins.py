# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""DR 0039 through the package pins, for RTL and zero-delay gate simulation.

Run with test/Makefile, COCOTB_TEST_MODULES=test_s6_pins and verification/
on PYTHONPATH. The board firmware is unmodified. The fixture returns driven
levels through a digital delay, without modeling pad voltage or rise time.
No hierarchical signals, internal counters or SRAM contents are inspected.
"""

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "firmware" / "tools"))
import asm  # noqa: E402

LOOPBACK = ROOT / "fpga" / "icepi_zero" / "examples" / "s6_buffer_loopback.asm"


async def load(dut, words):
    """Clock in engine 0 and return the number of active edges through MODE drop."""
    dut.ena.value = 1
    dut.rst_n.value = 0
    dut.ui_in.value = 0x80
    dut.uio_in.value = 0xFF
    await ClockCycles(dut.clk, 10)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)  # sample MODE
    for word in words:
        for bit in range(15, -1, -1):
            dut.ui_in.value = 0x80 | ((word >> bit) & 1)
            await FallingEdge(dut.clk)
    dut.ui_in.value = 0
    await FallingEdge(dut.clk)
    return 2 + 16 * len(words)


async def loopback(dut, delay):
    # Delay is counted from the edge changing OE to the first edge sampling
    # that level on UIO. The synchronizer adds two more clocks to the stamp.
    first_cycle = await load(dut, asm.assemble_file(LOOPBACK).words)
    pads, output = [], []
    # Track unwrapped clock numbers independently of the eight-bit SRAM field.
    records = {0x10: [], 0x40: []}
    previous = 0xFF
    for i in range(4096):
        await FallingEdge(dut.clk)
        oe, value = int(dut.uio_oe.value), int(dut.uio_out.value)
        assert not (oe & ~0x50 or oe & value), f"unexpected drive at cycle {i}"
        output.append(int(dut.uo_out.value))
        pads.append(0xFF ^ oe)
        sample = int(dut.uio_in.value)
        for mask, trace in records.items():
            if previous & ~sample & mask:
                trace.append((sample, first_cycle + i + 2))
        previous = sample
        dut.uio_in.value = pads[i + 1 - delay] if i + 1 >= delay else 0xFF

    a, b = records[0x10], records[0x40]
    assert len(a) == len(b) == 3, records
    assert [tb - ta for (_, ta), (_, tb) in zip(a, b)] == [8, -16, 0]
    # The last edge should cross the boundary of the recorded low byte.
    assert (a[2][1] & 0xFF) < (a[1][1] & 0xFF)
    assert previous == pads[-1] == 0xFF
    start = next((i for i, byte in enumerate(output) if byte), None)
    assert start is not None and start + 45 < len(output), "missing or short readback"
    assert output[start:start + 3] == [0xA6, 3, 3]
    for offset, (pins_a, ta), (pins_b, tb) in zip((12, 24, 36), a, b):
        pos = start + offset
        actual = output[pos:pos + 4]
        expected = [pins_a, ta & 0xFF, pins_b, tb & 0xFF]
        assert actual == expected, f"delay {delay}, offset {offset}: SRAM {actual}, pins {expected}"
    assert all(byte == 0x5A for byte in output[start + 45:])


@cocotb.test()
async def test_dual_capture(dut):
    """Both rings must return all six absolute timestamps, including wrap."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    for delay in (1, 2, 3):
        await loopback(dut, delay)


@cocotb.test()
async def test_last_reply(dut):
    """An edge on the eighth synchronized tick wins. One tick later is too late."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    words = asm.assemble_text("""
        LDI  R0, 1
        WCTL WATCH_MASK, R0
        LDI  R0, 8
        WCTL WATCH_LO, R0
        LDI  R0, 0
        LDI  R1, 0xA6
        WCTL WATCH_CFG, R0
        OUT  UO_OUT, R1
        WAIT 10
        RCTL R0, WATCH_CFG
        OUT  UO_OUT, R0
        HALT
    """, source_name="watch_deadline.asm").words
    for tick, status in ((8, 0x02), (9, 0x04)):
        await load(dut, words)
        for _ in range(20):
            await FallingEdge(dut.clk)
            if int(dut.uo_out.value) == 0xA6:
                break
        else:
            raise AssertionError("missing WATCH marker")
        # OUT retires one tick after arm. Toggle an unselected bit first.
        dut.uio_in.value = 0xFD
        # Drive before the sampling edge, two ticks before the deadline
        # test sees it. The marker and the next sample each cost one tick.
        await ClockCycles(dut.clk, tick - 4, rising=False)
        dut.uio_in.value = 0xFC
        await ClockCycles(dut.clk, 16)
        await FallingEdge(dut.clk)
        assert int(dut.uo_out.value) == status, f"reply at tick {tick}"
