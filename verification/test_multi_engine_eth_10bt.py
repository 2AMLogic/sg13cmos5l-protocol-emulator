"""10BASE-T transmit firmware on the four-engine top (RTL).

Loads cocotb/multi_engine_eth_10bt/eth_10bt_{p,n}.asm into Engines 0 and 1 over the real
serial load path, records TD+ (uo_out[0]) and TD- (uio[0]) and grades them
with the independent receiver in reference_models/ethernet_10bt.py. The
mutants show that the receiver rejects broken firmware.

Clock: 60 MHz. This bench says nothing about analog levels, edge rates or pad
skew.
"""
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "firmware" / "tools")]

import asm  # noqa: E402
import loadseq  # noqa: E402
from reference_models.ethernet_10bt import DecodeError, decode, udp_payload  # noqa: E402

CLK_PS = 16_666
P_PIN, P_BIT = "uo_out", 0
N_PIN, N_BIT = "uio", 0
CYCLES_PER_HALF_BIT = 3
ASM_DIR = HERE / "cocotb" / "multi_engine_eth_10bt"
SOURCES = {side: (ASM_DIR / f"eth_10bt_{side}.asm").read_text() for side in "pn"}


def assemble(text):
    return list(asm.assemble_text(text, "eth_10bt").words)


async def load(dut, sources):
    words = {0: assemble(sources["p"]), 1: assemble(sources["n"])}
    for ui_in, uio_in, rst_n, ena in loadseq.generate_multibank_steps(words):
        dut.ui_in.value, dut.uio_in.value = ui_in, uio_in
        dut.rst_n.value, dut.ena.value = rst_n, ena
        await RisingEdge(dut.clk)
    dut.ui_in.value = 0


async def next_burst(dut, limit=6000):
    """Return the next burst on the pair, one entry per change.

    Times are cycles x the ideal 60 MHz period, so rounding of the simulator's
    clock period does not accumulate into the edge error."""
    changes, previous = [], (0, 0)
    for cycle in range(limit):
        await RisingEdge(dut.clk)
        await ReadOnly()
        if cycle < 4:
            continue
        pair = (int(dut.uo_out.value) >> P_BIT & 1,
                (int(dut.uio_out.value) & int(dut.uio_oe.value)) >> N_BIT & 1)
        if pair != previous:
            changes.append((cycle * 50_000 // CYCLES_PER_HALF_BIT, *pair))
            previous = pair
            if pair == (0, 0):
                break
    await RisingEdge(dut.clk)
    return changes


async def run_burst(dut, sources):
    await load(dut, sources)
    return await next_burst(dut)


@cocotb.test()
async def test_frame(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_PS, unit="ps").start())
    octets, worst = decode(await run_burst(dut, SOURCES))
    port, payload = udp_payload(octets)
    dut._log.info("frame %s", octets.hex())
    dut._log.info("worst edge error %d ps, UDP port %d, payload %r", worst, port, payload)
    assert len(octets) == 64
    assert worst <= 1, "every edge is on the 3-cycle grid"
    assert payload == b"HELLO JANE STREET!"


def replace_once(text, old, new):
    assert text.count(old) >= 1, old
    return text.replace(old, new, 1)


@cocotb.test()
async def test_repeated_frames_stay_in_lockstep(dut):
    """Three frames with the 14 ms gap cut to one short pass (test-only edit)."""
    cocotb.start_soon(Clock(dut.clk, CLK_PS, unit="ps").start())
    short = {side: replace_once(replace_once(text, "LDI   R1, 13", "LDI   R1, 1"),
                                "LDI   R2, 0\n", "LDI   R2, 1\n")
             for side, text in SOURCES.items()}
    await load(dut, short)
    frames = [decode(await next_burst(dut)) for _ in range(3)]
    assert frames[0] == frames[1] == frames[2]


MUTANTS = {
    "payload bit flipped in TD+ only": ("p", "LDI   R0, 0x48", "LDI   R0, 0x49"),
    "TD- one cycle late": ("n", "WCTL  UIO_DIR, R0", "WCTL  UIO_DIR, R0\n        NOP"),
    "short TP_IDL": ("p", "WAIT  27", "WAIT  5"),
}


@cocotb.test()
async def test_mutants_are_rejected(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_PS, unit="ps").start())
    cases = {name: {**SOURCES, side: replace_once(SOURCES[side], old, new)}
             for name, (side, old, new) in MUTANTS.items()}
    # Consistent on both lines, so only the FCS can catch these two.
    cases["wrong CRC seed"] = {
        side: text.replace("WCTL  CRC_STATE, R0", "WCTL  CRC_POLY, R0", 1)
        for side, text in SOURCES.items()}
    cases["wrong CRC polynomial"] = {
        side: replace_once(text, "LDI   R0, 0x20", "LDI   R0, 0x21")
        for side, text in SOURCES.items()}
    for name, sources in cases.items():
        try:
            decode(await run_burst(dut, sources))
        except DecodeError as error:
            dut._log.info("rejected %s: %s", name, error)
        else:
            raise AssertionError(f"mutant accepted: {name}")
