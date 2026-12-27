"""10BASE-T transmit checked by a second, separately designed receiver (RTL).

The emulator loads firmware/asm/eth_10bt_{p,n}.asm into Engines 0 and 1 over
the real serial load path and transmits a frame on TD+ (uo_out[0]) and TD-
(uio[0]). verification/duts/eth_10bt_crosscheck_top.v connects the pair,
through a documented adapter, to `eth_10baset`, the 10BASE-T receiver of
2AMLogic/gf180-eth-10-100: a pinned, unmodified copy under
verification/vendor/gf180-eth-10-100/ (commit, sha256 and licence in its
README). That receiver was designed against its own model, and this bench
shares nothing with it.

The two sides share no timing. The receiver runs on its own clock (10 ns
nominal, its default `CLK_PERIOD_NS`), at offsets of -100, 0 and +100 ppm
and at four starting phases against the emulator's clock, with its own
reset. Its default timers are used. It recovers the frame bit by bit on
`rx_valid`, and the bench compares the octets with the frame the programs
were built to send (the receiver does not check the FCS).

The adapter cannot hide a fault in the pair: it reports every non-
complementary sample of a frame (`pair_fault`), which the receiver alone
would accept. The negative controls name the check that must catch each
one.

Clock: emulator 16,666 ps (as test_multi_engine_eth_10bt.py), receiver
10,000 ps x (1 + ppm). This bench says nothing about analog levels, edge
rates, pad skew, cables, or any equipment: the receiver has not been
fabricated or proven against commercial equipment, and no link pulses are
sent (DR 0029).
"""
import json
import struct
import sys
import zlib
from pathlib import Path

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge, Timer

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "firmware" / "tools")]

import asm  # noqa: E402
import gen_eth_10bt  # noqa: E402
import loadseq  # noqa: E402

CLK_PS = 16_666
SLOW_CLK_PS = 20_000            # 3 cycles make a 60 ns half bit: 8.33 Mbit/s
PHY_PS = 10_000                 # the receiver's CLK_PERIOD_NS default
CELL_CYCLES = 100_000 // PHY_PS  # one bit time, 100 ns, in receiver cycles
OFFSETS_PPM = (-100, 0, 100)
PHASES_PS = (0, 2500, 5000, 7500)
SETTLE_NS = 300                 # past the burst: the checker's synchronizers lag the pair
ASM_DIR = HERE.parent / "firmware" / "asm"
SOURCES = {side: (ASM_DIR / f"eth_10bt_{side}.asm").read_text() for side in "pn"}

FRAME = gen_eth_10bt.frame()
EXPECTED = FRAME + struct.pack("<I", zlib.crc32(FRAME))   # 64 octets, FCS last


def assemble(text):
    return list(asm.assemble_text(text, "eth_10bt").words)


async def load(dut, sources):
    words = {0: assemble(sources["p"]), 1: assemble(sources["n"])}
    dut.phy_rst_n.value = 0
    for ui_in, uio_in, rst_n, ena in loadseq.generate_multibank_steps(words):
        dut.ui_in.value, dut.uio_in.value = ui_in, uio_in
        dut.rst_n.value, dut.ena.value = rst_n, ena
        await RisingEdge(dut.clk)
    dut.ui_in.value = 0
    dut.phy_rst_n.value = 1


class Clocks:
    """The emulator's clock and the receiver's, restarted per configuration.

    The receiver's clock is anchored to the next rising edge of the
    emulator's, so `phase_ps` is where its rising edges fall in the
    emulator's period. `ppm` scales its period; the emulator's clock is the
    reference.
    """

    def __init__(self, dut):
        self.dut, self.tasks = dut, []

    async def start(self, clk_ps, ppm=0, phase_ps=0):
        await Timer(1, unit="ps")      # leave the read-only phase before driving
        for task in self.tasks:
            task.kill()
        period = PHY_PS + PHY_PS * ppm // 1_000_000
        self.tasks = [cocotb.start_soon(square(self.dut.clk, clk_ps, clk_ps // 2)),
                      cocotb.start_soon(square(self.dut.phy_clk, period, phase_ps, self.dut.clk))]


async def square(signal, period_ps, phase_ps=0, anchor=None):
    """A 50 % clock: low for phase_ps (from the anchor's next rising edge, if
    given), then high for half a period and low for the rest, forever."""
    signal.value = 0
    if anchor is not None:
        await RisingEdge(anchor)
    if phase_ps:
        await Timer(phase_ps, unit="ps")
    while True:
        signal.value = 1
        await Timer(period_ps // 2, unit="ps")
        signal.value = 0
        await Timer(period_ps - period_ps // 2, unit="ps")


class Reception:
    """What the receiver did, by its own clock cycle."""

    def __init__(self):
        self.bits, self.valid_at, self.eop_at, self.error_at = [], [], [], []
        self.link_up_at = self.carrier_at = None

    async def watch(self, dut):
        cycle = 0
        while True:
            await RisingEdge(dut.phy_clk)
            await ReadOnly()
            if dut.link_up.value == 1 and self.link_up_at is None:
                self.link_up_at = cycle
            if dut.rx_carrier.value == 1 and self.carrier_at is None:
                self.carrier_at = cycle
            if dut.rx_valid.value == 1:
                self.bits.append(int(dut.rx_bit.value))
                self.valid_at.append(cycle)
            if dut.rx_eop.value == 1:
                self.eop_at.append(cycle)
            if dut.rx_error.value == 1:
                self.error_at.append(cycle)
            cycle += 1


async def until(dut, done, limit=6000):
    """Clk cycles until done() holds, or None at the limit."""
    for cycle in range(limit):
        await RisingEdge(dut.clk)
        await ReadOnly()
        if done():
            return cycle
    return None


async def run_frame(dut, clocks, sources, clk_ps=CLK_PS, ppm=0, phase_ps=0):
    """Load `sources`, transmit one frame and collect both sides' verdicts.

    Returns the clk cycle at which the pair leaves idle, that at which the
    receiver passes judgement (rx_eop or rx_error), that at which the pair is
    next idle, then pair_fault, pair_idle and the Reception."""
    await clocks.start(clk_ps, ppm, phase_ps)
    await load(dut, sources)
    reception = Reception()
    watcher = cocotb.start_soon(reception.watch(dut))
    active = await until(dut, lambda: dut.pair_idle.value == 0)
    judged = await until(dut, lambda: bool(reception.eop_at or reception.error_at))
    idle = await until(dut, lambda: dut.pair_idle.value == 1)
    for _ in range(SETTLE_NS * 1000 // clk_ps + 2):
        await RisingEdge(dut.clk)
    await ReadOnly()
    pair_fault, pair_idle = dut.pair_fault.value == 1, dut.pair_idle.value == 1
    watcher.kill()
    return active, judged, idle, pair_fault, pair_idle, reception


def failures(rx, active, judged, idle, pair_fault, pair_idle):
    """Every check this bench makes of one frame, as a list of what failed."""
    bad = []
    if active is None:
        return ["pair: the pair never left idle"]
    if judged is None:
        bad.append("receiver: neither rx_eop nor rx_error")
    if idle is None:
        bad.append("pair: the pair did not return to idle")
    if pair_fault:
        bad.append("pair: TD+ and TD- were not complementary (pair_fault)")
    if not pair_idle:
        bad.append("pair: not idle after the burst")
    if rx.error_at:
        bad.append(f"receiver: rx_error at {rx.error_at}")
    if len(rx.eop_at) != 1:
        bad.append(f"receiver: {len(rx.eop_at)} rx_eop, expected 1")
    octets = bytes(sum(rx.bits[i + j] << j for j in range(8))
                   for i in range(0, len(rx.bits) - len(rx.bits) % 8, 8))
    if octets != EXPECTED:
        wrong = [i for i in range(max(len(octets), len(EXPECTED)))
                 if (octets + b"\0" * 64)[i] != (EXPECTED + b"\0" * 64)[i]]
        bad.append(f"bytes: {len(rx.bits)} bits, octets differ at {wrong[:8]}: {octets.hex()}")
    if rx.link_up_at is None:
        bad.append("link_up: never rose")
    elif not rx.valid_at or not (rx.carrier_at is not None
                                 and rx.link_up_at < rx.valid_at[0]
                                 and rx.valid_at[0] - rx.link_up_at <= CELL_CYCLES):
        # From the SFD: after the carrier, within one bit time of the first frame bit.
        bad.append(f"link_up: rose at {rx.link_up_at}, carrier {rx.carrier_at}, "
                   f"first frame bit {rx.valid_at[:1]}; not from the SFD")
    if len(rx.valid_at) > 1:
        # The receiver re-aligns to every mid-bit transition, so its frame
        # is BITS cells of CELL_CYCLES whatever the clock offset; a slip of
        # one cycle over the whole frame is the offset showing.
        span, want = rx.valid_at[-1] - rx.valid_at[0], (len(rx.valid_at) - 1) * CELL_CYCLES
        if abs(span - want) > 4:
            bad.append(f"rate: {len(rx.valid_at)} bits span {span} receiver cycles, "
                       f"expected {want} at 10 Mbit/s")
    return bad


def row(ppm, phase_ps, rx, active, judged, idle, pair_fault):
    return json.dumps({
        "ppm": ppm, "phase_ps": phase_ps, "bits": len(rx.bits), "rx_eop": len(rx.eop_at),
        "rx_error": len(rx.error_at), "pair_fault": int(pair_fault),
        "link_up_at": rx.link_up_at, "carrier_at": rx.carrier_at,
        "first_valid_at": rx.valid_at[:1], "eop_at": rx.eop_at,
        "clk_cycles": {"active": active, "judged": judged, "idle": idle}})


@cocotb.test()
async def test_receiver_accepts_the_frame_at_every_clock_offset_and_phase(dut):
    clocks = Clocks(dut)
    for ppm in OFFSETS_PPM:
        for phase_ps in PHASES_PS:
            active, judged, idle, pair_fault, pair_idle, rx = await run_frame(
                dut, clocks, SOURCES, CLK_PS, ppm, phase_ps)
            dut._log.info("ETH_CROSSCHECK %s", row(ppm, phase_ps, rx, active, judged, idle, pair_fault))
            bad = failures(rx, active, judged, idle, pair_fault, pair_idle)
            assert not bad, f"receiver at {ppm:+d} ppm, phase {phase_ps} ps: {bad}"
            # Both lines stay 0 after TP_IDL until the next frame (14 ms).
            for _ in range(200_000 // CLK_PS + 2):      # 200 ns
                await RisingEdge(dut.clk)
                await ReadOnly()
            assert dut.pair_idle.value == 1 and dut.pair_fault.value == 0, "pair after the frame"


def replace_once(text, old, new):
    assert text.count(old) == 1, old
    return text.replace(old, new, 1)


TP_IDL = "LDI   R0, 1\n        NOP\n        OUT   UO_OUT, R0\n        WAIT  27"

#: name -> (sources, or None for the slow emulator clock; the checks that must catch it)
CONTROLS = {
    "a payload bit corrupted in both images": (
        {side: replace_once(text, "LDI   R0, 0x48", "LDI   R0, 0x49") for side, text in SOURCES.items()},
        ["bytes"]),
    "a payload bit corrupted in TD+ only": (
        {**SOURCES, "p": replace_once(SOURCES["p"], "LDI   R0, 0x48", "LDI   R0, 0x49")},
        ["pair", "receiver"]),
    "no end of frame (TP_IDL high removed)": (
        {**SOURCES, "p": replace_once(SOURCES["p"], TP_IDL, TP_IDL.replace("R0, 1", "R0, 0"))},
        ["receiver", "pair"]),
    "wrong bit rate (emulator clocked at 20 ns)": (None, ["rate"]),
    "TD- never driven (the receiver alone would accept the frame)": (
        {**SOURCES, "n": replace_once(SOURCES["n"], "WCTL  UIO_DIR, R0", "NOP")},
        ["pair"]),
}


@cocotb.test()
async def test_negative_controls_are_caught(dut):
    clocks = Clocks(dut)
    for name, (sources, expected) in CONTROLS.items():
        if sources is None:
            active, judged, idle, pair_fault, pair_idle, rx = await run_frame(
                dut, clocks, SOURCES, SLOW_CLK_PS)
        else:
            active, judged, idle, pair_fault, pair_idle, rx = await run_frame(dut, clocks, sources)
        bad = failures(rx, active, judged, idle, pair_fault, pair_idle)
        dut._log.info("ETH_CROSSCHECK_NEG %s", json.dumps({
            "control": name, "bits": len(rx.bits), "rx_eop": len(rx.eop_at),
            "rx_error": len(rx.error_at), "pair_fault": int(pair_fault), "caught_by": bad}))
        assert bad, f"control accepted: {name}"
        assert all(any(entry.startswith(check + ":") for entry in bad) for check in expected), \
            f"control {name}: expected {expected} to catch it, got {bad}"
