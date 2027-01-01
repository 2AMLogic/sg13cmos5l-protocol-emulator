"""Fast controller write timing on the resolved pads, UM10204 Rev. 7 Table 11 / Fig. 38."""

import json
import math
from itertools import product
from typing import NamedTuple

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, ReadOnly, Timer
from cocotb.utils import get_sim_time
from firmware_artifacts import parse_hex_image
from reference_models.i2c import minimum_ns, minimum_period_ns
from test_firmware_i2c import (
    ADDRESS,
    CAPTURE_MARGIN_CYCLES,
    CLK_PERIOD_NS,
    DATA_BYTE,
    FAST,
    REPO_ROOT,
    SCL_BIT,
    SDA_BIT,
    committed_total_cycles,
    drive_peripheral,
    load_committed_image,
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


# The pad model takes a rise as the delay from release to 0.7 VDD. An RC pull-up
# first needs 0.36 RC to reach 0.3 VDD, so that delay is 1.42 times the 30-70 %
# rise time t_r that Table 11 limits to 300 ns.
RELEASE_PER_RISE = math.log(1 / 0.3) / math.log(0.7 / 0.3)
PAD_AUDIT = REPO_ROOT / "docs/data/spice_pad_audit.json"
WAIT_OPCODE = 0xB000


def audited_loads():
    """(corner, ohm, pF) -> (release to 0.7 VDD, drive to 0.3 VDD) in ns, from the
    transistor-level pad step responses whose rise time Fast-mode allows."""
    points = json.loads(PAD_AUDIT.read_text())["suites"]["open_drain_i2c_1wire"]["measurements"]
    return {
        (p["corner"], p["r_pu_ohm"], p["c_bus_pf"]):
            (round(p["t_release_to_vih_ns"], 3), round(p["t_pd_fall_ns"], 3))
        for p in points if p["t_r_ns"] <= 300
    }


class Edge(NamedTuple):
    begin: int
    settled: int
    level: int


def crossings(pads, pin, start):
    """(first threshold, second threshold, new level), in integer ps.

    UioPads timestamps the completed edge (rise at 0.7 VDD, fall at 0.3 VDD).
    The first threshold is taken at the drive change, which is the earliest it
    can be. Each low therefore excludes the release delay below 0.3 VDD, and
    each high pays for all of it.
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
        tag = f"release to 0.7 VDD={rise} fall={fall} ns ACKs={acks}"
        assert_i2c_open_drain(pads, tag)
        assert_controller_read(dut, FAST, tag, acks[-1])
        result = measure_write(crossings(pads, SCL_BIT, start), crossings(pads, SDA_BIT, start), acks)
        dut._log.info("%s minima (ns) %s, margins t_LOW %+g t_HIGH %+g ns", tag, result,
                      result["t_LOW"] - LIMITS["t_LOW"], result["t_HIGH"] - LIMITS["t_HIGH"])
        return result
    finally:
        responder.cancel()
        pads.stop()
        await Timer(1, unit="ns")


def short_high_image(words):
    """The rejected 80/45 split: the shipped image with every high phase ten cycles shorter."""
    waits = {WAIT_OPCODE | long: WAIT_OPCODE | (long - 10) for long in (46, 52, 14, 21)}
    short = [waits.get(word, word) for word in words]
    assert sum(a != b for a, b in zip(words, short, strict=True)) == 18  # one per SCL high
    return short


def failures(result):
    return [key for key in LIMITS if result[key] < LIMITS[key]]


@cocotb.test()
async def test_baseline_120ns_control(dut):
    """70/55 misses the low minimum when the bus falls slowly."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    result = await run_write(dut, parse_hex_image(BASELINE), 120, 120, (True, False))
    assert result["t_LOW"] == 1280
    assert failures(result) == ["t_LOW"]


@cocotb.test()
async def test_short_high_control(dut):
    """80/45 misses the high minimum at 1.5 kOhm / 200 pF, a load Fast-mode allows."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    words = short_high_image(load_committed_image(FAST))
    for (corner, r_pu, c_bus), (rise, fall) in audited_loads().items():
        if (r_pu, c_bus) == (1500, 200):
            result = await run_write(dut, words, rise, fall, (True, True))
            assert failures(result) == ["t_HIGH"], f"{corner}: {result}"


@cocotb.test()
async def test_shipped_fast_write(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    words = load_committed_image(FAST)
    for t_r, fall in [*product((20, 120, 300), repeat=2), (119.5, 121.25)]:
        rise = round(t_r * RELEASE_PER_RISE, 3)
        for acks in ((True, True), (False,), (True, False)):
            result = await run_write(dut, words, rise, fall, acks)
            assert not failures(result), f"t_r={t_r} t_f={fall} {acks}: {result}"


@cocotb.test()
async def test_shipped_fast_write_audited_pads(dut):
    """Replay the pad audit's step responses: nine loads at three corners."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    words = load_committed_image(FAST)
    loads = audited_loads()
    assert len(loads) == 27
    for point, (rise, fall) in loads.items():
        result = await run_write(dut, words, rise, fall, (True, True))
        assert not failures(result), f"{point}: {result}"
