"""Fast controller write timing on the resolved pads, UM10204 Rev. 7 Table 11 / Fig. 38."""

from itertools import product
from typing import NamedTuple

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, ReadOnly, Timer
from cocotb.utils import get_sim_time

from firmware_artifacts import parse_hex_image
from reference_models.i2c import minimum_ns, minimum_period_ns
from test_firmware_i2c import (
    ADDRESS, CAPTURE_MARGIN_CYCLES, CLK_PERIOD_NS, DATA_BYTE, FAST, REPO_ROOT,
    SCL_BIT, SDA_BIT, committed_total_cycles, drive_peripheral, load_committed_image,
)
from test_firmware_i2c_ack import T_SU_DAT_NS, assert_controller_read
from test_protocol_emulator import load_program
from uio_pads import assert_i2c_open_drain, i2c_board

# The frozen image is byte-identical to firmware/build/i2c_fast.hex at 19c5f1f87.
BASELINE = (REPO_ROOT / "verification/records/i2c-ack-window/artifacts"
            / "20261228-122000-02a0f10/i2c_fast/images/golden.hex")
LIMITS = {
    "t_LOW": minimum_ns("t_LOW", True),
    "t_HIGH": minimum_ns("t_HIGH", True),
    "t_SCL": minimum_period_ns(True),
    "t_HD;STA": minimum_ns("t_HD;STA", True),
    "t_SU;STO": minimum_ns("t_SU;STO", True),
    "t_SU;DAT": T_SU_DAT_NS[True],
}


class Edge(NamedTuple):
    begin: int
    settled: int
    level: int


def crossings(pads, pin, start):
    """(first threshold, second threshold, new level), in integer ps.

    UioPads timestamps the completed edge (rise at 0.7 VDD, fall at 0.3 VDD).
    Its modeled slew spans the time from the other threshold to that event.
    """
    edges = []
    for time_ns, value in pads.transitions[pin]:
        if time_ns <= start:
            continue
        assert value in ("0", "1")
        slew_ns = pads.rise_time_ns[pin] if value == "1" else pads.fall_time_ns[pin]
        end = round(time_ns * 1000)
        edges.append(Edge(end - round(slew_ns * 1000), end, int(value)))
    return edges


def measure_write(scl, sda, acks):
    """Grade a single START, one or two nine-clock bytes, and the rise into STOP."""
    expected_bytes = [ADDRESS << 1, DATA_BYTE] if acks[0] else [ADDRESS << 1]
    clocks = 9 * len(expected_bytes)
    assert [edge.level for edge in scl] == [0, 1] * (clocks + 1)
    falls, rises = scl[::2], scl[1::2]
    start, stop = sda[0], sda[-1]
    assert start.level == 0 and start.settled < falls[0].begin
    assert stop.level == 1 and stop.begin > rises[-1].settled

    # Every intervening SDA transition, including peripheral handoffs, must
    # fit in a low slot. A second START, early STOP or unstable bit fails here.
    for edge in sda[1:-1]:
        assert any(f.begin <= edge.begin and edge.settled <= r.begin for f, r in zip(falls, rises)), (
            f"SDA transition {edge.begin}..{edge.settled} ps outside an SCL low slot"
        )

    setup = []
    bits = []
    for rise in rises[:-1]:  # final rise prepares STOP, carries no bit
        data = next(edge for edge in reversed(sda) if edge.settled <= rise.begin)
        setup.append(rise.begin - data.settled)
        bits.append(data.level)
    expected_bits = []
    for byte, ack in zip(expected_bytes, acks, strict=True):
        expected_bits.extend((byte >> i) & 1 for i in reversed(range(8)))
        expected_bits.append(int(not ack))
    assert bits == expected_bits, f"sampled {bits}, expected {expected_bits}"

    minima_ps = {
        "t_LOW": min(r.begin - f.settled for f, r in zip(falls, rises)),
        "t_HIGH": min(f.begin - r.settled for r, f in zip(rises, falls[1:])),
        "t_SCL": min(f2.settled - f1.settled for f1, f2 in zip(falls, falls[1:])),
        "t_HD;STA": falls[0].begin - start.settled,
        "t_SU;STO": stop.begin - rises[-1].settled,
        "t_SU;DAT": min(setup),
    }
    return {key: value / 1000 for key, value in minima_ps.items()}


async def run_write(dut, words, rise, fall, acks):
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    pads = i2c_board(dut, SCL_BIT, SDA_BIT, rise_time_ns=rise, fall_time_ns=fall).start()
    await load_program(dut, words)
    assert pads.resets == 1 and pads.oe_seen == 0
    assert pads.level(SCL_BIT) == pads.level(SDA_BIT) == 1
    start = get_sim_time(unit="ns")
    ack_falls = {9 * i for i, ack in enumerate(acks, start=1) if ack}
    responder = cocotb.start_soon(drive_peripheral(dut, pads, ack_falls))
    try:
        await ClockCycles(dut.clk, committed_total_cycles(FAST) + CAPTURE_MARGIN_CYCLES)
        await ReadOnly()
        tag = f"rise={rise} fall={fall} ns ACKs={acks}"
        assert_i2c_open_drain(pads, tag)
        assert_controller_read(dut, FAST, tag, acks[-1])
        result = measure_write(crossings(pads, SCL_BIT, start), crossings(pads, SDA_BIT, start), acks)
        dut._log.info("%s minima (ns) %s, t_LOW margin %+g ns",
                      tag, result, result["t_LOW"] - LIMITS["t_LOW"])
        return result
    finally:
        responder.cancel()
        pads.stop()
        await Timer(1, unit="ns")


@cocotb.test()
async def test_baseline_120ns_control(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    result = await run_write(dut, parse_hex_image(BASELINE), 120, 120, (True, False))
    assert result["t_LOW"] == 1280
    assert [key for key in LIMITS if result[key] < LIMITS[key]] == ["t_LOW"]


@cocotb.test()
async def test_shipped_fast_write(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    words = load_committed_image(FAST)
    for rise, fall in [*product((20, 120, 300), repeat=2), (119.5, 121.25)]:
        for acks in ((True, True), (False,), (True, False)):
            result = await run_write(dut, words, rise, fall, acks)
            for key, limit in LIMITS.items():
                assert result[key] >= limit, f"{key} {result[key]} < {limit} ns"
