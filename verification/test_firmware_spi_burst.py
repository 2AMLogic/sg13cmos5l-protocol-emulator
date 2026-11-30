"""DUT-facing multi-byte SPI burst bench (issue #286; target-spec row 11's
"multi-byte bursts under one CS are untested" caveat), with the MOSI
setup/hold grade at the sampling edge (issue #674).

Every program `test_firmware_spi.py` grades clocks one byte per CS-low
window. This bench grades the committed `firmware/asm/spi_mode0_burst3.asm`
(image `firmware/build/spi_mode0_burst3.hex`): THREE bytes clocked at the
4-cycles/bit ceiling (SCLK = f_clk/4) under a SINGLE chip-select
assertion, mode 0, loaded over the real serial load-phase pins onto the
real top and executed by the ISA core. The SCLK/MOSI/CS lines the program
drives and the MISO line an independent peripheral coroutine drives back
are captured and judged by the independent reference model
(`verification/reference_models/spi.py`, `check_burst`), which re-derives
every byte of both streams from the waveform.

It is its own module (not another test in `test_firmware_spi.py`) so that
`test_firmware_spi.py`, which four other experiments' records hash as an
input, stays byte-unchanged; the capture, pad and loader helpers are
imported from it, not re-derived. The only thing re-written here is the
peripheral's MISO driver, which `test_firmware_spi.drive_miso` limits to
one byte per CS fall.

What is measured, not assumed: the SCLK gap at each byte boundary (last
trailing edge of one byte to first leading edge of the next), in core
cycles, logged and bounded by `BURST3_MAX_BOUNDARY_GAP_CYCLES`. If a
program ever exceeds the bound, the right response is a recorded finding,
not a raised bound: row 11 is not relaxed.

MOSI setup and hold at the sampling edge (issue #674)
-----------------------------------------------------
`check_burst` samples with `Signal.value_at`, which reads the POST-transition
value at an equal timestamp. A MOSI line that moves in the same cycle as
the sampling edge therefore decodes correctly, and the model alone cannot
tell a transmitter that sets MOSI up before the edge from one that moves
it ON the edge (zero setup: decodable only by a receiver sampling exactly
at the edge). The first form of `spi_mode0_burst3.asm` did exactly that --
12 of its 24 rising sampling edges carried the MOSI change -- while the
model decoded `A5 3C D2`; sampled immediately before each edge it reads
`00 00 00`. `grade_mosi_timing` (below) closes that gap from the captured
waveform alone, assuming no program structure: for every sampling edge in
the CS window it measures, in core cycles, how long MOSI has been stable
before the edge (setup) and how long it stays stable after it (hold), and
decodes the MOSI level that is stable at each edge -- what a receiver with
a finite setup requirement reads. The minimum is `MOSI_MIN_SETUP_HOLD_CYCLES`
= half an SCLK period, the CPHA=0 data-to-clock timing the independent
model's own TRANSMITTER (`encode_burst`) emits; at the ceiling that is
2 cycles (40 ns at the nominal, unconfirmed 20 ns clock -- the cycle count
is the measurement, the ns figure is arithmetic). The re-timed program
meets it at every edge, so the f_clk/4 cadence claim stands with positive
MOSI setup; nothing in the spec or the model is relaxed.

Negative controls for the grade (a grade that cannot fail cannot cite its
pass):

1. the pre-#674 zero-setup program, kept byte for byte as
   `verification/fixtures/spi_mode0_burst3_zero_setup.asm` (it assembles to
   the very image the superseded record hashed), is loaded and executed
   like the committed one: the model decodes it and its cadence is
   identical, and the grade REJECTS it -- no setup at every edge where MOSI
   moves, and the stable-at-edge decode reads `00 00 00`;
2. a source mutant that moves one bit's MOSI change back onto the sampling
   edge (`verification/spi_burst_mutants.py`) is caught by the burst test;
3. synthetic waveforms built with the model's own `encode_burst` pass the
   grade in all four modes, and copies with MOSI moved onto the sampling
   edge, one cycle short of the minimum, or held one cycle after it fail.

Flow: cocotb + Icarus RTL simulation driven by `klt functional-verification`
(`verification/request-firmware-spi-burst.json`). No synthesis, timing or
gate-level number is claimed here; the cycle counts are cycles of the
core clock, whose Hz mapping (row 4) is unconfirmed.
"""

import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

from reference_models.spi import MODES, check_burst, encode_burst
from reference_models.waveform import Signal
from firmware_artifacts import parse_cycle_sections, parse_hex_image, total_cycles
from repo_root import find_repo_root
from test_firmware_spi import (
    CAPTURE_MARGIN_CYCLES,
    CAPTURE_SPECS,
    CEIL_CYCLES_PER_BIT,
    CLK_PERIOD_NS,
    CS_BIT,
    F_CLK_HZ,
    MISO_BIT,
    SCLK_BIT,
    _bit,
    burst_windows,
    cycles_between,
    spi_pads,
)
from test_firmware_uart import CapturedPin, capture_pin_bits
from test_protocol_emulator import load_program
from uio_pads import assert_spi_push_pull

REPO_ROOT = find_repo_root(globals().get("__file__"))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402  (path-shimmed import of the committed assembler)

#: `spi_mode0_burst3.asm`: N bytes under ONE CS assertion at the ceiling
#: rate (mode 0 only). Distinct MOSI bytes (the program's committed
#: payload) and distinct MISO bytes (what the bench peripheral drives).
BURST3_NAME = "spi_mode0_burst3"
BURST3_TX = [0xA5, 0x3C, 0xD2]
BURST3_MISO = [0xC3, 0x5A, 0x96]
BURST3_N = len(BURST3_TX)
#: The asserted bound on the SCLK gap at a byte boundary: last trailing
#: edge of one byte to the first leading edge of the next, in core cycles.
#: Within a byte that gap is the half-period (2 cycles at 4 cycles/bit).
#: The bound is "no cycle beyond the half period": the f_clk/4 cadence is
#: unbroken across the boundary. Measured and logged either way.
BURST3_MAX_BOUNDARY_GAP_CYCLES = CEIL_CYCLES_PER_BIT // 2

SRC = REPO_ROOT / "firmware" / "asm" / f"{BURST3_NAME}.asm"
HEX = REPO_ROOT / "firmware" / "build" / f"{BURST3_NAME}.hex"
CYCLES = REPO_ROOT / "firmware" / "build" / f"{BURST3_NAME}.cycles.txt"
#: The pre-#674 program of issue #674's finding (MOSI moved on the sampling
#: edge), kept byte for byte as the grade's negative control.
ZERO_SETUP_FIXTURE = REPO_ROOT / "verification" / "fixtures" / f"{BURST3_NAME}_zero_setup.asm"

# --- MOSI setup and hold at the sampling edge (issue #674) ---------------
#: The minimum time MOSI must be stable before, AND after, every sampling
#: edge, in core cycles: HALF the SCLK period -- 2 cycles at the 4-cycle
#: ceiling, 40 ns at the nominal 20 ns clock (arithmetic at an unconfirmed
#: clock; the cycle count is the measurement).
#: Source: the CPHA=0 data-to-clock timing the independent model's own
#: TRANSMITTER emits. `reference_models.spi.encode_burst` puts bit i on MOSI
#: at the previous trailing edge (`leading - half`): half a period of setup
#: and half a period of hold to its sampling edge, the Motorola convention
#: that a CPHA=0 controller changes data on the trailing edge and the
#: peripheral samples on the leading edge. The grade requires the same of
#: the DUT. It is also the most the 4-cycle budget can give: a MOSI change
#: one cycle earlier lengthens the next bit's setup by shortening the
#: current bit's hold by exactly as much.
MOSI_MIN_SETUP_HOLD_CYCLES = CEIL_CYCLES_PER_BIT // 2


class MosiEdgeTiming:
    """MOSI stability measured at one sampling edge, in core cycles."""

    def __init__(self, index: int, cycle: int, level: int, setup: int, hold: int):
        self.index = index
        self.cycle = cycle
        self.level = level
        self.setup = setup
        self.hold = hold

    def __repr__(self):
        return (
            f"MosiEdgeTiming(edge={self.index}, cycle={self.cycle}, mosi={self.level}, "
            f"setup={self.setup}, hold={self.hold})"
        )


class MosiTimingReport:
    """What `grade_mosi_timing` measured on the MOSI line."""

    def __init__(self, edges: list, mosi_bytes: list, min_cycles: int, violations: list):
        self.edges = edges
        self.mosi_bytes = mosi_bytes
        self.min_cycles = min_cycles
        self.violations = violations

    @property
    def ok(self):
        return not self.violations

    @property
    def min_setup(self):
        return min(e.setup for e in self.edges) if self.edges else None

    @property
    def min_hold(self):
        return min(e.hold for e in self.edges) if self.edges else None

    def __repr__(self):
        return (
            f"MosiTimingReport(edges={len(self.edges)}, "
            f"mosi={[f'0x{b:02x}' for b in self.mosi_bytes]}, "
            f"min_setup={self.min_setup}, min_hold={self.min_hold}, "
            f"minimum={self.min_cycles} cycles, violations={self.violations!r})"
        )


def grade_mosi_timing(sclk: CapturedPin, mosi: CapturedPin, mode, window, min_cycles: int):
    """Grade MOSI setup and hold at every sampling edge of `window`, from the
    captured transitions alone (issue #674).

    `window` is one `burst_windows` row of the CS line, `(fall_time,
    rise_time, fall_cycle, rise_cycle)`. The sampling edges are the SCLK
    transitions inside the window to the mode's sampling level: the leading
    edge for CPHA=0, the trailing edge for CPHA=1 (`SpiMode`). Per edge, in
    core cycles, `setup` is the time since the last MOSI change and `hold`
    the time to the next one, each clamped to the CS window: a line that
    has not moved since CS fell has had since CS fell, and one that never
    moves again is held until CS rises. A MOSI change captured in the SAME
    cycle as the edge has no setup and no hold -- the capture cannot say
    which value a receiver at that edge reads. `level` is the MOSI value
    stable at the edge (the one a receiver with the stated setup requirement
    reads) and `mosi_bytes` is those bits, MSB first, 8 to a byte.
    `violations` names every edge below `min_cycles` on either side; an
    empty list is conforming.
    """
    fall_t, rise_t, fall_cycle, rise_cycle = window
    edge_level = mode.active if mode.cpha == 0 else mode.idle
    edges = [
        (t, c)
        for (t, v), c in zip(sclk.signal.transitions, sclk.transition_cycles)
        if fall_t <= t <= rise_t and v == edge_level
    ]
    if not edges:
        raise ValueError(f"no {mode} sampling edges in the CS window")
    changes = [
        (c, v)
        for (t, v), c in zip(mosi.signal.transitions, mosi.transition_cycles)
        if fall_t <= t <= rise_t
    ]

    measured, violations = [], []
    for i, (_t, cycle) in enumerate(edges):
        before = [cv for cv in changes if cv[0] < cycle]
        after = [cv for cv in changes if cv[0] > cycle]
        if before:
            prev_cycle, level = before[-1]
        else:
            # Stable since the window opened: its level just before CS fell.
            prev_cycle, level = fall_cycle, mosi.signal.value_at(fall_t - 1e-9)
        if any(cv[0] == cycle for cv in changes):
            setup = hold = 0
            violations.append(
                f"MOSI changes at sampling edge {i} (cycle {cycle}): no setup, no hold"
            )
        else:
            setup, hold = cycle - prev_cycle, (after[0][0] if after else rise_cycle) - cycle
            if setup < min_cycles:
                violations.append(
                    f"MOSI setup {setup} cycle(s) before sampling edge {i} "
                    f"(cycle {cycle}), below the {min_cycles}-cycle minimum"
                )
            if hold < min_cycles:
                violations.append(
                    f"MOSI hold {hold} cycle(s) after sampling edge {i} "
                    f"(cycle {cycle}), below the {min_cycles}-cycle minimum"
                )
        measured.append(MosiEdgeTiming(i, cycle, level, setup, hold))

    mosi_bytes = []
    for byte_i in range(len(measured) // 8):
        value = 0
        for bit_i in range(8):
            value = (value << 1) | measured[byte_i * 8 + bit_i].level
        mosi_bytes.append(value)
    return MosiTimingReport(measured, mosi_bytes, min_cycles, violations)


def zero_setup_program():
    """The pre-#674 program, assembled from the byte-for-byte fixture."""
    program = asm.assemble_file(ZERO_SETUP_FIXTURE)
    assert program.warnings == [], "the zero-setup fixture must be lint-clean"
    return program


async def drive_miso_stream(dut, pads, mode, miso_bytes, cycles: int):
    """Reactive peripheral-side MISO driver for ONE CS assertion carrying
    `len(miso_bytes)` bytes back to back (mode 0 / CPHA=0 and CPHA=1 as in
    `test_firmware_spi.drive_miso`, which this generalises from one byte to
    many): CPHA=0 presents bit 0 at CS fall and bit k after each trailing
    edge; CPHA=1 presents bit k after each leading edge. Reads the pad
    lines in the read-only region after each clock edge and drives MISO
    1 ns later, never at a sampling instant."""
    idle = mode.cpol
    nbits = 8 * len(miso_bytes)

    def stream_bit(k):
        return _bit(miso_bytes[k // 8], k % 8)

    started = False
    bit_k = 0
    prev_sclk, prev_cs = idle, None
    for _ in range(cycles):
        await RisingEdge(dut.clk)
        await ReadOnly()
        cs = pads.level(CS_BIT)
        sclk = pads.level(SCLK_BIT)
        await Timer(1, unit="ns")
        write = None
        if prev_cs == 1 and cs == 0 and not started:
            started = True
            bit_k = 0
            if mode.cpha == 0:
                write = stream_bit(0)
                bit_k = 1
        elif started and prev_cs == 0 and cs == 0 and sclk != prev_sclk:
            if mode.cpha == 0 and sclk == idle and bit_k < nbits:
                write = stream_bit(bit_k)
                bit_k += 1
            elif mode.cpha == 1 and sclk != idle and bit_k < nbits:
                write = stream_bit(bit_k)
                bit_k += 1
        if write is not None:
            pads.drive(MISO_BIT, write)
        prev_sclk, prev_cs = sclk, cs


async def run_burst3(dut, words, mode, run_cycles: int):
    """Load `words`, run them on the SPI board with the multi-byte
    peripheral, capturing `CAPTURE_SPECS` every clock edge."""
    assert len(words) <= 256, "program exceeds DR 0001's 256-word memory"
    pads = spi_pads(dut).start()
    await load_program(dut, words)
    assert pads.resets == 1 and pads.oe_seen == 0, (
        f"{BURST3_NAME}: uio pads 0x{pads.oe_seen:02x} were enabled between "
        "reset release and the end of the load phase (DR 0012)"
    )
    driver = cocotb.start_soon(drive_miso_stream(dut, pads, mode, BURST3_MISO, run_cycles))
    caps = await capture_pin_bits(dut, CAPTURE_SPECS, run_cycles)
    await driver
    pads.stop()
    assert_spi_push_pull(pads, BURST3_NAME)
    return caps


@cocotb.test()
async def test_burst3_image_is_fresh(dut):
    """The committed hex and cycle report match the committed source, the
    program is lint-clean and fits program memory, and its single cycle
    section is the 3 x 8 bits x 4 cycles this bench grades, straight-line
    (DR 0003: committed artifacts are the evidence)."""
    program = asm.assemble_file(SRC)
    drift = asm.check_against(program, HEX.parent)
    assert not drift, f"committed firmware/build/ artifacts drifted: {drift}"
    assert program.warnings == [], f"{BURST3_NAME} must be lint-clean"
    assert len(program.instructions) <= 256, "exceeds DR 0001's 256 words"
    report = CYCLES.read_text(encoding="utf-8")
    sections = parse_cycle_sections(report)
    assert BURST3_NAME in sections, f"committed report is missing {BURST3_NAME!r}"
    _start, _end, cycles, branches = sections[BURST3_NAME]
    assert cycles == 8 * BURST3_N * CEIL_CYCLES_PER_BIT, (
        f"section {BURST3_NAME} claims {cycles} cycles, this bench grades "
        f"{BURST3_N} bytes x 8 bits x {CEIL_CYCLES_PER_BIT} cycles"
    )
    assert branches == "false", f"section {BURST3_NAME} should be straight-line"
    dut._log.info(
        f"{BURST3_NAME}: {len(program.instructions)} words, "
        f"{total_cycles(report)} cycles to execute"
    )


@cocotb.test()
async def test_mode0_three_byte_burst_under_one_cs(dut):
    """Issue #286 (target-spec row 11's multi-byte caveat): the committed
    `spi_mode0_burst3` program clocks N=3 bytes in ONE CS-low window; the
    independent `check_burst` grades the whole window.

    Asserted: exactly one CS window; the model decodes every bit of every
    byte (MOSI = the committed payload, MISO = what the bench peripheral
    drove) across the byte boundaries, with the byte count equal to N; the
    SCLK period is exactly 4 cycles (f_clk/4) with no ceiling violation;
    within a byte every SCLK half-period is 2 cycles; and the SCLK gap at
    each byte boundary is MEASURED from the captured edges, logged, and
    bounded by `BURST3_MAX_BOUNDARY_GAP_CYCLES` (a finding is recorded,
    never a loosened bound, if it ever exceeds that).

    Issue #674: at every one of the 24 sampling edges MOSI is MEASURED, in
    core cycles, to be stable for at least `MOSI_MIN_SETUP_HOLD_CYCLES`
    (half the SCLK period) before and after the edge (`grade_mosi_timing`),
    and the MOSI level stable at the edges decodes the committed payload --
    what a receiver with a finite setup requirement reads, which the
    model's equal-timestamp read cannot tell from a zero-setup transmitter.
    """
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    mode = MODES[0]
    words = parse_hex_image(HEX)
    run_cycles = total_cycles(CYCLES.read_text(encoding="utf-8")) + CAPTURE_MARGIN_CYCLES
    caps = await run_burst3(dut, words, mode, run_cycles)
    cs, sclk, mosi, miso = caps["cs"], caps["sclk"], caps["mosi"], caps["miso"]

    windows = burst_windows(cs)
    assert len(windows) == 1, (
        f"expected exactly 1 CS-low window (all {BURST3_N} bytes under one "
        f"assertion), captured {len(windows)}"
    )
    tf, tr, cf, cr = windows[0]
    report = check_burst(
        sclk.signal, mosi.signal, miso.signal, cs.signal, mode, F_CLK_HZ,
        t0=tf, t1=tr,
    )
    dut._log.info(f"{BURST3_NAME} burst: {report}")
    assert report.ok, f"{BURST3_NAME} violated the model: {report.violations}"
    assert len(report.mosi_bytes) == BURST3_N and len(report.miso_bytes) == BURST3_N, (
        f"model decoded {len(report.mosi_bytes)} MOSI / {len(report.miso_bytes)} "
        f"MISO bytes, expected N={BURST3_N}"
    )
    assert report.mosi_bytes == BURST3_TX, (
        f"model decoded MOSI {[hex(b) for b in report.mosi_bytes]}, the committed "
        f"program transmits {[hex(b) for b in BURST3_TX]}"
    )
    assert report.miso_bytes == BURST3_MISO, (
        f"model decoded MISO {[hex(b) for b in report.miso_bytes]}, the bench "
        f"peripheral drove {[hex(b) for b in BURST3_MISO]}"
    )
    assert report.sclk_period_ns == CEIL_CYCLES_PER_BIT * CLK_PERIOD_NS, (
        f"SCLK period measures {report.sclk_period_ns:.3f} ns, expected exactly "
        f"{CEIL_CYCLES_PER_BIT} x {CLK_PERIOD_NS} ns"
    )

    # Cycle-domain measurement of every SCLK edge in the window.
    edge_cycles = cycles_between(sclk, tf, tr)
    n_edges = 2 * 8 * BURST3_N
    assert len(edge_cycles) == n_edges, (
        f"{len(edge_cycles)} SCLK edges in the window, expected {n_edges}"
    )
    gaps = [b - a for a, b in zip(edge_cycles, edge_cycles[1:])]
    half = CEIL_CYCLES_PER_BIT // 2
    # gap i joins edge i to edge i+1; edges 2k / 2k+1 are bit k's leading /
    # trailing edges, so gaps at odd i are trailing -> next leading. A byte
    # boundary is after bit 8*j - 1, i.e. gap index 16*j - 1.
    boundary_idx = [16 * j - 1 for j in range(1, BURST3_N)]
    boundary_gaps = [gaps[i] for i in boundary_idx]
    within = [g for i, g in enumerate(gaps) if i not in boundary_idx]
    assert all(g == half for g in within), (
        f"within-byte SCLK half-periods {within} cycles, expected uniform {half}"
    )
    # Leading-to-leading period across each boundary.
    boundary_periods = [edge_cycles[i + 1] - edge_cycles[i - 1] for i in boundary_idx]
    dut._log.info(
        f"{BURST3_NAME}: inter-byte SCLK gap (last trailing edge -> next "
        f"leading edge) = {boundary_gaps} cycles at the {len(boundary_gaps)} "
        f"byte boundaries; within-byte half-period = {half}; "
        f"across-boundary leading-to-leading periods = {boundary_periods}; "
        f"asserted bound <= {BURST3_MAX_BOUNDARY_GAP_CYCLES} cycles"
    )
    assert all(g <= BURST3_MAX_BOUNDARY_GAP_CYCLES for g in boundary_gaps), (
        f"FINDING: inter-byte SCLK gap {boundary_gaps} cycles exceeds the "
        f"{BURST3_MAX_BOUNDARY_GAP_CYCLES}-cycle bound (the f_clk/4 cadence "
        f"is broken at the byte boundary); record it, do not relax the bound"
    )
    assert all(p == CEIL_CYCLES_PER_BIT for p in boundary_periods), (
        f"leading-to-leading SCLK period across a byte boundary "
        f"{boundary_periods} cycles, expected {CEIL_CYCLES_PER_BIT}"
    )
    assert all(g >= half for g in boundary_gaps), (
        f"inter-byte gap {boundary_gaps} below the {half}-cycle half-period "
        "(the 4-cycle ceiling is broken at the byte boundary)"
    )

    # MOSI setup and hold at every sampling edge (issue #674), graded from
    # the captured transitions alone, and the MOSI a receiver with that
    # setup requirement reads.
    timing = grade_mosi_timing(sclk, mosi, mode, windows[0], MOSI_MIN_SETUP_HOLD_CYCLES)
    dut._log.info(
        f"{BURST3_NAME} MOSI timing: setup {[e.setup for e in timing.edges]} / "
        f"hold {[e.hold for e in timing.edges]} core cycles at the "
        f"{len(timing.edges)} sampling edges (minimum asserted: "
        f"{MOSI_MIN_SETUP_HOLD_CYCLES} cycles = half the SCLK period = "
        f"{MOSI_MIN_SETUP_HOLD_CYCLES * CLK_PERIOD_NS:.0f} ns at the nominal "
        f"clock); MOSI stable at each edge decodes "
        f"{[f'0x{b:02x}' for b in timing.mosi_bytes]}"
    )
    assert len(timing.edges) == 8 * BURST3_N, (
        f"{len(timing.edges)} sampling edges graded, expected {8 * BURST3_N}"
    )
    assert timing.ok, (
        f"FINDING: {BURST3_NAME} MOSI lacks setup or hold at a sampling "
        f"edge: {timing.violations}"
    )
    assert timing.mosi_bytes == BURST3_TX, (
        f"MOSI stable at the sampling edges decodes "
        f"{[hex(b) for b in timing.mosi_bytes]}, the committed program "
        f"transmits {[hex(b) for b in BURST3_TX]}"
    )

    # Negative control on the DUT's own capture: the burst is mode 0 only.
    for wrong in MODES[1:]:
        wrong_report = check_burst(
            sclk.signal, mosi.signal, miso.signal, cs.signal, wrong, F_CLK_HZ,
            t0=tf, t1=tr,
        )
        assert (not wrong_report.ok) or wrong_report.mosi_bytes != BURST3_TX, (
            f"NEGATIVE CONTROL FAILED TO FAIL: captured burst round-tripped "
            f"under wrong mode {wrong.number}: {wrong_report}"
        )


@cocotb.test()
async def test_zero_setup_program_is_rejected_negative_control(dut):
    """NEGATIVE CONTROL (issue #674): the pre-#674 program -- MOSI moved in
    the same OUT that raises SCLK -- is kept byte for byte as
    `verification/fixtures/spi_mode0_burst3_zero_setup.asm` and here loaded
    and executed exactly like the committed one.

    It shows what the model cannot see, and that the grade can fail. The
    model decodes the payload (its sample reads the post-transition value
    at the edge's own timestamp) and the SCLK cadence is the identical
    4 cycles/bit with 2-cycle half-periods throughout. The grade REJECTS
    it: MOSI moves on every sampling edge of a 1 bit (12 of 24), with no
    setup and no hold there, and the MOSI stable at the edges decodes
    `00 00 00`, not the payload.
    """
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    mode = MODES[0]
    program = zero_setup_program()
    run_cycles = program.total_cycles + CAPTURE_MARGIN_CYCLES
    caps = await run_burst3(dut, program.words, mode, run_cycles)
    cs, sclk, mosi, miso = caps["cs"], caps["sclk"], caps["mosi"], caps["miso"]

    windows = burst_windows(cs)
    assert len(windows) == 1, (
        f"zero-setup fixture: {len(windows)} CS windows, expected 1"
    )
    tf, tr, _cf, _cr = windows[0]
    report = check_burst(
        sclk.signal, mosi.signal, miso.signal, cs.signal, mode, F_CLK_HZ,
        t0=tf, t1=tr,
    )
    dut._log.info(f"zero-setup fixture, model: {report}")
    assert report.ok and report.mosi_bytes == BURST3_TX, (
        "the zero-setup fixture is not the pre-#674 program: the model did "
        f"not decode the payload from it: {report}"
    )
    edge_cycles = cycles_between(sclk, tf, tr)
    gaps = [b - a for a, b in zip(edge_cycles, edge_cycles[1:])]
    assert len(edge_cycles) == 2 * 8 * BURST3_N and all(
        g == CEIL_CYCLES_PER_BIT // 2 for g in gaps
    ), (
        "the zero-setup fixture's SCLK cadence differs from the committed "
        f"program's: {len(edge_cycles)} edges, gaps {gaps}"
    )

    timing = grade_mosi_timing(sclk, mosi, mode, windows[0], MOSI_MIN_SETUP_HOLD_CYCLES)
    dut._log.info(f"zero-setup fixture, MOSI timing: {timing}")
    one_bits = [
        k for k in range(8 * BURST3_N) if (BURST3_TX[k // 8] >> (7 - k % 8)) & 1
    ]
    moved_on = [e.index for e in timing.edges if e.setup == 0 and e.hold == 0]
    assert moved_on == one_bits, (
        f"MOSI moved at sampling edges {moved_on}; the pre-#674 program moves "
        f"it at the edge of every 1 bit, {one_bits}"
    )
    assert timing.mosi_bytes == [0x00, 0x00, 0x00], (
        f"MOSI stable before each sampling edge decodes "
        f"{[hex(b) for b in timing.mosi_bytes]}, expected 00 00 00 from the "
        "zero-setup program (MOSI low for the whole trailing phase)"
    )
    assert not timing.ok, (
        "NEGATIVE CONTROL FAILED TO FAIL: the zero-setup program passed the "
        f"MOSI setup/hold grade: {timing}"
    )
    assert all("no setup, no hold" in v for v in timing.violations), (
        f"expected only at-the-edge MOSI changes to be flagged: {timing.violations}"
    )



def _captured(signal: Signal, name: str) -> CapturedPin:
    """A `CapturedPin` from a reference-model `Signal` whose transitions sit
    on the core-clock grid (cycle = time / `CLK_PERIOD_NS`)."""
    pin = CapturedPin(name, signal.initial)
    for t, v in signal.transitions:
        cycle = t / CLK_PERIOD_NS
        assert cycle == int(cycle), f"{name}: transition at {t} ns is off the cycle grid"
        pin.observe(int(cycle), t, v)
    return pin


def _model_burst(mode, mosi_offset_cycles: float):
    """`(sclk, mosi, cs, window, encoder_mosi)` for one burst of `BURST3_TX`
    at the ceiling period: SCLK, MISO and CS captured from the model's own
    `encode_burst` (t0 = 0, its default CS setup and hold of half a
    period), and a MOSI line that carries the payload with bit i placed
    `mosi_offset_cycles` core cycles from its sampling edge (0 = on the
    edge; -2 = the half-period before it). `encoder_mosi` is the MOSI
    `Signal` `encode_burst` itself produced."""
    sclk = Signal(mode.idle, "sclk")
    encoder_mosi, miso, cs = Signal(0, "mosi"), Signal(0, "miso"), Signal(1, "cs")
    period = CEIL_CYCLES_PER_BIT * CLK_PERIOD_NS
    cs_rise = encode_burst(
        BURST3_TX, BURST3_MISO, mode, period, sclk, encoder_mosi, miso, cs
    )
    half = CEIL_CYCLES_PER_BIT // 2
    sample = [
        (half + i * CEIL_CYCLES_PER_BIT + (0 if mode.cpha == 0 else half)) * CLK_PERIOD_NS
        for i in range(8 * BURST3_N)
    ]
    mosi = Signal(0, "mosi")
    for i, t in enumerate(sample):
        mosi.add(t + mosi_offset_cycles * CLK_PERIOD_NS,
                 (BURST3_TX[i // 8] >> (7 - i % 8)) & 1)
    window = (0.0, cs_rise, 0, int(round(cs_rise / CLK_PERIOD_NS)))
    return (_captured(sclk, "sclk"), _captured(mosi, "mosi"), _captured(cs, "cs"),
            window, encoder_mosi)


def _grade_model_burst(mode, mosi_offset_cycles: float, min_cycles: int):
    sclk, mosi, cs, window, _encoder = _model_burst(mode, mosi_offset_cycles)
    return grade_mosi_timing(sclk, mosi, mode, window, min_cycles)


@cocotb.test()
async def test_mosi_timing_grade_on_model_waveforms(dut):
    """The grade itself, on synthetic waveforms built from the independent
    model's own transmitter (`encode_burst`; the DUT is not driven).

    1. In all four modes the model's waveform -- CPHA=0 data placed at the
       previous trailing edge, CPHA=1 at the leading edge, both half a
       period before the sampling edge -- passes with the half-period
       minimum and decodes the payload, measuring exactly
       `MOSI_MIN_SETUP_HOLD_CYCLES` of setup and of hold wherever MOSI
       moves. This is the minimum's source: the grade asks of the DUT what
       the model's transmitter emits.
    2. The same waveforms with every MOSI change moved onto its sampling
       edge are rejected, in every mode, at exactly the edges where MOSI
       moves, and no longer decode the payload when read at the edge.
    3. Mode 0 with MOSI one cycle before the sampling edge (decodable, but
       setup 1) is rejected on setup only; with MOSI one cycle after the
       previous sampling edge (decodable, but hold 1) it is rejected on
       hold only.
    4. The minimum bites: the model's own mode-0 waveform is rejected at a
       minimum of 3 cycles, on exactly the edges that measure 2.
    """
    half = CEIL_CYCLES_PER_BIT // 2
    minimum = MOSI_MIN_SETUP_HOLD_CYCLES
    assert minimum == half, "the grade's minimum is half the SCLK period"
    bits = [(BURST3_TX[k // 8] >> (7 - k % 8)) & 1 for k in range(8 * BURST3_N)]
    _moving_edges = [k for k, b in enumerate(bits) if b != (bits[k - 1] if k else 0)]
    assert len(_moving_edges) == 16, _moving_edges
    for mode in MODES:
        sclk, mosi, cs, window, encoder_mosi = _model_burst(mode, -half)
        assert mosi.signal.transitions == encoder_mosi.transitions, (
            f"mode {mode.number}: the restated encoder placement differs from "
            f"`encode_burst`: {mosi.signal.transitions} vs {encoder_mosi.transitions}"
        )
        good = grade_mosi_timing(sclk, mosi, mode, window, minimum)
        assert good.ok and good.mosi_bytes == BURST3_TX, (
            f"mode {mode.number}: the model's own waveform failed the grade: {good}"
        )
        # The encoder moves MOSI before every bit that differs from the one
        # before it (the first bit differs from the released line's 0).
        moving = [e.index for e in good.edges if e.setup == half]
        assert moving == _moving_edges, (
            f"mode {mode.number}: MOSI moves before edges {moving}, the "
            f"payload says {_moving_edges}"
        )
        assert good.min_setup == half and good.min_hold == half, good

        on_edge = _grade_model_burst(mode, 0, minimum)
        flagged = [e.index for e in on_edge.edges if e.setup == 0 and e.hold == 0]
        assert not on_edge.ok and flagged == moving and len(on_edge.violations) == len(moving), (
            f"mode {mode.number}: MOSI moved onto the sampling edge was not "
            f"rejected at exactly the moving edges: {on_edge}"
        )
        assert all("no setup, no hold" in v for v in on_edge.violations), on_edge.violations
        assert on_edge.mosi_bytes != BURST3_TX, (
            f"mode {mode.number}: MOSI moving on the sampling edge still decodes "
            f"the payload when read at the edge: {on_edge}"
        )

    mode = MODES[0]
    short = _grade_model_burst(mode, -1, minimum)
    assert short.mosi_bytes == BURST3_TX, short
    assert not short.ok and [e.index for e in short.edges if e.setup == 1] == _moving_edges, short
    assert all("setup 1 cycle" in v for v in short.violations), short.violations
    brief = _grade_model_burst(mode, -(half + 1), minimum)
    assert brief.mosi_bytes == BURST3_TX, brief
    assert not brief.ok and all("hold 1 cycle" in v for v in brief.violations), brief
    # Every late change sits one cycle after the previous edge: it cuts that
    # edge's hold to 1 and buys the next edge one cycle more setup.
    assert [e.index for e in brief.edges if e.hold == 1] == [i - 1 for i in _moving_edges[1:]], brief
    assert [e.index for e in brief.edges if e.setup == half + 1] == _moving_edges[1:], brief
    strict = _grade_model_burst(mode, -half, minimum + 1)
    assert not strict.ok, strict
    assert [e.index for e in strict.edges if e.setup == half] == _moving_edges, strict
    assert sum("setup 2 cycle" in v for v in strict.violations) == len(_moving_edges), strict
    assert sum("hold 2 cycle" in v for v in strict.violations) == sum(
        e.hold == half for e in strict.edges
    ), strict
