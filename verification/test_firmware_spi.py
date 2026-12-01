"""DUT-facing SPI firmware bench (issue #72, part of #23; target-spec
rows 1 and 11).

The claim this bench substantiates is the one `CLAUDE.md` demands for a
protocol ("firmware is evidence"): **committed** programs
(`firmware/asm/spi_mode{0..3}.asm`, images `firmware/build/spi_mode*.hex`)
loaded over the real serial load-phase pins onto the real top
(`tt_um_2amlogic_protocol_emulator`), executed by the ISA core, with the
SCLK/MOSI/CS lines they drive -- and the MISO line an independent
peripheral-emulator coroutine drives back -- captured off the simulation
and judged by the **independent** SPI reference model
(`verification/reference_models/spi.py`): `check_burst` re-derives both
data streams by sampling on the mode-correct edges, checks each mode's
idle levels and chip-select envelope, and enforces row 11's
SCLK <= f_clk/4 ceiling at the named core clock. Nothing here asserts the
waveform against the bench's own idea of what the program meant to send:
the expected payload bytes are the only bench-side inputs, and the
framing, sampling and timing verdicts all come from the model. On top of
the model, every burst's MOSI setup and hold at every sampling edge are
graded from the captured waveform in core cycles
(`verification/spi_mosi_timing.py`, issues #675 and #679) -- a timing
property the model's equal-timestamp read cannot see.

One program per mode (all four Motorola combinations), each with two
full-duplex bursts (an `IN` samples MISO every bit in both). In both
bursts MOSI changes on the DATA edge -- the trailing edge for CPHA=0, the
leading edge for CPHA=1 -- and is held through the sampling edge, the
data-to-clock timing the model's own transmitter emits:

1. a **ceiling burst** at exactly 4 core cycles per SCLK period
   (SCLK = f_clk/4, DR 0001's ceiling), MOSI byte `0xA5`;
2. a **functional burst** at 10 cycles/bit (under the ceiling), MOSI
   byte `0x3C`, whose loop also extracts and assembles the received MISO
   bits and echoes the assembled byte on `uo_out[7:0]` after CS releases
   -- DUT-side receive evidence the bench checks against the byte its
   peripheral coroutine drove (`0x5A`). It was 8 cycles/bit while MISO
   was `uio[0]`; on `uio[2]` the sampled bit needs two right shifts per
   bit, which do not fit in 8 cycles (issue #155).

Pins and pads (issue #155)
--------------------------
The programs use DR 0010's target pin plan, the standard Tiny Tapeout
SPI Pmod (upper row): CS `uio[0]`, MOSI `uio[1]`, MISO `uio[2]`, SCLK
(the Pmod's SCK) `uio[3]`. Each program makes CS, MOSI and SCLK
push-pull outputs with DR 0012's `WCTL UIO_DIR` (after writing their idle
image), and leaves MISO an input. The bench runs every program on the
silicon-true pad model (`verification/uio_pads.py`, issue #136) wired as
an SPI board (`spi_board`): what the model grades is each **line** as the
pads resolve it from `uio_oe` / `uio_out`, the board's pulls and the
peripheral, read back on `uio_in` -- so a line only moves where the
program's pad is enabled. The peripheral drives MISO through the same
model. Each run must end with the design having driven exactly CS, MOSI
and SCLK, without contention (`assert_spi_push_pull`).

What is measured, and in what units
-----------------------------------
**Cycles.** The SCLK period is measured at the pin as the spacing between
captured SCLK transitions, in rising edges of the core clock. The ceiling
burst measures exactly **4 cycles** (2-cycle half-periods); the
functional burst exactly 10. Those numbers are independent of any clock
frequency.

**Any MHz figure is arithmetic at an unconfirmed clock.** The bench runs
its simulation clock at `CLK_PERIOD_NS = 20` purely to *name* target-spec
row 4's nominal 50 MHz, and passes that same nominal to `check_burst` as
`f_clk_hz` so the model's f_clk/4 ceiling is the 80 ns that 4 cycles x
20 ns works out to. Row 4 is *unconfirmed* on this program's own klt flow
(STA against this core is blocked -- `verification/records/
sta-corner-sweep/`), exactly as the sibling UART record already states. A
different clock rate would change the Hz number and change nothing this
bench measures: the measured ceiling is the 4-cycle period itself.

Negative controls (a suite that cannot fail cannot cite its passes)
-------------------------------------------------------------------
Three graded by the model's own `check_burst`:

1. `stimulus.spi_negative_ceiling_case` (the reference model's own
   deterministic over-ceiling control, f_clk/3) must FAIL with the
   ceiling named in the violation.
2. `stimulus.spi_negative_wrong_mode_case` (mode-0 traffic judged as
   mode 1) must NOT round-trip -- the checker is mode-sensitive.
3. The **DUT's own captured ceiling burst**, re-graded under each of the
   three wrong modes, must not round-trip: the model conformant with both
   streams decoded as sent AND MOSI stable at the wrong mode's sampling
   edges. This is the strongest of the three: it proves this bench's
   capture-and-check path can fail, not merely that a synthetic waveform
   can. A wrong CPOL fails the model's idle check; a wrong CPHA needs the
   MOSI grade next to the model (see `mosi_conforms_under`), because the
   model's equal-timestamp read decodes a correctly timed CPHA=1 burst's
   MOSI byte under CPHA=0 rules.

MOSI setup and hold at the sampling edge (issues #675 and #679)
-------------------------------------------------------------
`check_burst` samples with `Signal.value_at`, which reads the POST-transition
value at an equal timestamp. A MOSI line that moves in the same cycle as the
sampling edge therefore decodes correctly, and the model alone cannot tell a
transmitter that sets MOSI up before the edge from one that moves it ON the
edge (zero setup: decodable only by a receiver sampling exactly at the
edge). The earlier forms of these programs did exactly that in every burst:
the CPHA=0 ceiling bursts wrote the data image in the OUT that raised SCLK
(`LDI image / OUT leading / IN / OUT static`, issue #675), the CPHA=1 ones
wrote it in the OUT that dropped SCLK (`OUT leading static / IN / OUT
trailing data`, issue #679), and every 10-cycle functional burst wrote the
data bit on its sampling edge and MOSI low on the other edge (issue #679).
The model decoded every byte; sampled immediately before each edge the line
read `0x00`. `grade_mosi_timing` (`verification/spi_mosi_timing.py`, shared
with the multi-byte burst bench) closes that gap from the captured waveform
alone: for every sampling edge it measures, in core cycles, how long MOSI
has been stable before the edge (setup) and how long it stays stable after
it (hold), and decodes the MOSI level stable at each edge -- what a receiver
with a finite setup requirement reads. The minimum is HALF the SCLK period
of the burst graded (`MOSI_MIN_SETUP_HOLD_CYCLES` = 2 at the 4-cycle
ceiling, `FUNC_MOSI_MIN_SETUP_HOLD_CYCLES` = 5 at 10 cycles; 40 and 100 ns
at the nominal, unconfirmed 20 ns clock -- the cycle count is the
measurement): the data-to-clock timing the independent model's own
TRANSMITTER (`encode_burst`) emits in every mode. The re-timed programs put
MOSI on the data edge -- the trailing edge for CPHA=0, the leading edge for
CPHA=1 -- in both bursts, and meet the minimum at every edge, so the
f_clk/4 cadence claim stands with positive MOSI setup; nothing in the spec
or the model is relaxed.

Negative controls for that grade:

4. the pre-#675 CPHA=0 programs and the pre-#679 CPHA=1 programs, kept byte
   for byte as `verification/fixtures/spi_mode{0,1,2,3}_zero_setup.asm`
   (each assembles to the very image -- sha256 pinned below -- the
   superseded record hashed), are loaded and executed like the committed
   ones: the model decodes both of their bursts and their cadence is the
   identical 4 and 10 cycles/bit, and the grade REJECTS both bursts of
   every program -- no setup and no hold at every sampling edge where MOSI
   moves, and the stable-at-edge decode reads `0x00`;
5. synthetic waveforms built with the model's own `encode_burst` pass the
   grade in all four modes, and copies with MOSI moved onto the sampling
   edge, one cycle short of the minimum, or held one cycle after it fail
   (`test_spi_mosi_timing.py` runs the same cases without a simulator).

Driven by `klt functional-verification` (see
`verification/request-firmware-spi.json`) against
`src/tt_um_2amlogic_protocol_emulator.v` plus the two `rtl/` modules it
instantiates and the vendored PDK macro model (`rtl/vendor/`). Like its
siblings, this file is *input* to `klt functional-verification`, not a
pytest module.

Everything is deterministic: four committed programs, fixed payload
bytes, a cycle-counted reactive peripheral, no randomization anywhere, so
every run is byte-reproducible.
"""

import hashlib
import re
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

from reference_models.spi import MODES, check_burst
from reference_models.stimulus import (
    spi_negative_ceiling_case,
    spi_negative_wrong_mode_case,
)

# --- the unconfirmed-clock mapping, stated once -------------------------
#: Simulation clock period. 20 ns names target-spec row 4's **target**
#: 50 MHz; row 4 is unconfirmed (see the module docstring), so this value
#: is a nominal for the ns<->cycle mapping, never a measurement.
CLK_PERIOD_NS = 20

#: The nominal core clock handed to `check_burst` so row 11's
#: SCLK <= f_clk/4 ceiling is graded in ns (f_clk/4 = 80 ns = 4 cycles at
#: the nominal). Arithmetic at the unconfirmed clock above, not a
#: measurement.
F_CLK_HZ = 1e9 / CLK_PERIOD_NS

# --- the pin map (DR 0010's target plan, the SPI Pmod; issue #155) -------
CS_BIT, SCLK_BIT, MOSI_BIT = 0, 3, 1  # uio bits the program drives (UIO_DIR)
MISO_PIN, MISO_BIT = "uio_in", 2      # peripheral-driven input pin
#: Where the graded lines are read: the pad-resolved uio lines.
LINE_PIN = "uio_in"

#: What every SPI run captures, per clock edge: the four lines as the pads
#: resolve them, and uo_out (the functional burst's echoed RX byte).
CAPTURE_SPECS = {
    "cs": (LINE_PIN, CS_BIT),
    "sclk": (LINE_PIN, SCLK_BIT),
    "mosi": (LINE_PIN, MOSI_BIT),
    "miso": (MISO_PIN, MISO_BIT),
}
for _i in range(8):
    CAPTURE_SPECS[f"uo{_i}"] = ("uo_out", _i)

#: What each committed program transmits, what the bench's peripheral
#: coroutine drives back on MISO, and the `.cyclesec` names guarding the
#: two bursts. The echo byte is the functional burst's MISO byte -- the
#: program echoes what it assembled.
CEIL_TX, FUNC_TX = 0xA5, 0x3C
CEIL_MISO, FUNC_MISO = 0xC3, 0x5A
CEIL_CYCLES_PER_BIT, FUNC_CYCLES_PER_BIT = 4, 10

#: Trailing capture margin, in cycles, past the program's HALT -- enough
#: for the echo to be observed held on uo_out.
CAPTURE_MARGIN_CYCLES = 8


try:
    from repo_root import find_repo_root
except ImportError:  # module run without verification/ on sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))

try:
    from firmware_artifacts import parse_cycle_sections as _parse_sections, parse_hex_image, total_cycles
except ImportError:  # module run without verification/ on sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from firmware_artifacts import parse_cycle_sections as _parse_sections, parse_hex_image, total_cycles
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402  (path-shimmed import of the committed assembler)

# The serial load-phase driver is NOT re-derived here, and neither is the
# per-cycle pin capture: both are imported (functions, not modules' tests)
# from the benches that already proved them -- `load_program` from
# `test_protocol_emulator.py` (core-datapath record), and the
# protocol-agnostic capture scaffolding from `test_firmware_uart.py`
# (issue #71's UART bench), as this issue's body instructs ("reuse
# whatever helper ... the UART sub-issue factors out"). Importing a
# function registers no sibling tests: cocotb discovers tests by scanning
# the *named* module's own namespace only.
from test_protocol_emulator import load_program  # noqa: E402
from test_firmware_uart import CapturedPin, capture_pin_bits  # noqa: E402
from uio_pads import assert_spi_push_pull, spi_board  # noqa: E402

# The MOSI setup/hold grade is shared with the multi-byte burst bench
# (issue #675 lifts it out of issue #674's inline copy): one grade, one
# stated minimum, two consumers.
from spi_mosi_timing import (  # noqa: E402
    grade_model_burst,
    grade_mosi_timing,
    min_setup_hold_cycles,
    mosi_conforms_under,
)

ASM_DIR = REPO_ROOT / "firmware" / "asm"
BUILD_DIR = REPO_ROOT / "firmware" / "build"
FIXTURE_DIR = REPO_ROOT / "verification" / "fixtures"

# --- MOSI setup and hold at the sampling edge (issues #675, #679) -------
#: The minimum time MOSI must be stable before, AND after, every sampling
#: edge of a burst, in core cycles: HALF that burst's SCLK period -- 2
#: cycles at the 4-cycle ceiling, 5 at the functional burst's 10 cycles
#: (40 and 100 ns at the nominal 20 ns clock; arithmetic at an unconfirmed
#: clock, the cycle count is the measurement). Source: the data-to-clock
#: timing the independent model's own TRANSMITTER emits
#: (`spi_mosi_timing.min_setup_hold_cycles`).
MOSI_MIN_SETUP_HOLD_CYCLES = min_setup_hold_cycles(CEIL_CYCLES_PER_BIT)
FUNC_MOSI_MIN_SETUP_HOLD_CYCLES = min_setup_hold_cycles(FUNC_CYCLES_PER_BIT)

#: The pre-#675 CPHA=0 and pre-#679 CPHA=1 programs (MOSI moved on the
#: sampling edge in both bursts), kept byte for byte as the grade's negative
#: control, and the sha256 of the image each assembles to -- the very
#: `firmware/build/spi_modeN.hex` the superseded firmware-spi records
#: hashed, so the control provably is the old program and not a
#: reconstruction of it.
ZERO_SETUP_FIXTURES = {
    0: (FIXTURE_DIR / "spi_mode0_zero_setup.asm",
        "b6e7a96a07d9960901322a59e614f077b25b8c75676f8d9fa89b60eef708478f"),
    1: (FIXTURE_DIR / "spi_mode1_zero_setup.asm",
        "666331c004f0bb6564fe79d933bc9b38982401544027696b74f1c3cf77128b3a"),
    2: (FIXTURE_DIR / "spi_mode2_zero_setup.asm",
        "87bf1497adbbd6b1cb9816f473700a6cd4c561f17165112e4af27a6de52c80e6"),
    3: (FIXTURE_DIR / "spi_mode3_zero_setup.asm",
        "b1854bf306f8d72e7a589f7fc58dd285c143f714c1a64e92742d83a23cc68026"),
}

#: Every mode's every burst carries the MOSI grade (until issue #679 only
#: the CPHA=0 ceiling bursts did; the rest were measured and logged).
MOSI_GRADED_MODES = (0, 1, 2, 3)


def program_paths(mode_number: int):
    stem = f"spi_mode{mode_number}"
    return (
        ASM_DIR / f"{stem}.asm",
        BUILD_DIR / f"{stem}.hex",
        BUILD_DIR / f"{stem}.cycles.txt",
    )


def committed_report(mode_number: int) -> str:
    return program_paths(mode_number)[2].read_text(encoding="utf-8")


def committed_total_cycles(mode_number: int) -> int:
    return total_cycles(committed_report(mode_number))


def parse_cycle_sections(mode_number: int) -> dict:
    return _parse_sections(committed_report(mode_number))


# =======================================================================
# The independent peripheral: drives MISO from the pins it observes
# =======================================================================


def _bit(byte: int, k: int) -> int:
    """Bit k of `byte`, MSB first (SPI data order, per the model)."""
    return (byte >> (7 - k)) & 1


def spi_pads(dut):
    """The pad model wired as this pin plan's SPI board. The one place
    the SPI benches tell the pad model which pins the bus is on."""
    return spi_board(dut, cs=CS_BIT, sclk=SCLK_BIT, mosi=MOSI_BIT, miso=MISO_BIT)


async def drive_miso(dut, pads, mode, miso_bytes, cycles: int):
    """Reactive peripheral-side MISO driver, one pass per core clock.

    Presents each burst's MISO byte the way the reference model's own
    `encode_burst` would (the model is the convention's authority): CPHA=0
    peripherals present bit 0 at CS fall and bit k at the previous
    trailing edge; CPHA=1 peripherals present bit k at each leading edge.
    The coroutine reads the CS/SCLK lines (as the pad model resolves
    them) in the read-only region after each edge (post-settle, same
    discipline as the capture) and drives MISO through the pad model 1 ns
    later, so its changes land strictly after the capture's sample for
    that edge and strictly before the next one -- deterministic against
    the capture, and never at a sampling instant.
    """
    idle = mode.cpol
    burst = -1
    bit_k = 0
    # prev_cs starts as None (not 1): only a 1 -> 0 edge seen by this
    # coroutine is a CS fall, never whatever level the line has on the
    # first read.
    prev_sclk, prev_cs = idle, None
    for _ in range(cycles):
        await RisingEdge(dut.clk)
        await ReadOnly()
        cs = pads.level(CS_BIT)
        sclk = pads.level(SCLK_BIT)
        await Timer(1, unit="ns")
        write = None
        if prev_cs == 1 and cs == 0 and burst < len(miso_bytes) - 1:
            # CS fall: a new burst begins. Once the planned bursts are all
            # presented the driver goes inert (the capture-side
            # burst-count assert is the authority on how many bursts
            # really happened).
            burst += 1
            bit_k = 0
            if mode.cpha == 0:
                write = _bit(miso_bytes[burst], 0)
                bit_k = 1
        elif burst >= 0 and prev_cs == 0 and cs == 0 and sclk != prev_sclk:
            if mode.cpha == 0 and sclk == idle and bit_k < 8:
                write = _bit(miso_bytes[burst], bit_k)  # after a trailing edge
                bit_k += 1
            elif mode.cpha == 1 and sclk != idle and bit_k < 8:
                write = _bit(miso_bytes[burst], bit_k)  # after a leading edge
                bit_k += 1
        if write is not None:
            pads.drive(MISO_BIT, write)
        prev_sclk, prev_cs = sclk, cs


# =======================================================================
# Capture post-processing helpers
# =======================================================================


def burst_windows(cs: CapturedPin) -> list:
    """[(fall_time, rise_time, fall_cycle, rise_cycle)] per CS-low burst."""
    windows = []
    fall = None
    for (t, v), c in zip(cs.signal.transitions, cs.transition_cycles):
        if v == 0:
            assert fall is None, "nested CS assertion"
            fall = (t, c)
        elif v == 1 and fall is not None:
            windows.append((fall[0], t, fall[1], c))
            fall = None
    return windows


def cycles_between(captured: CapturedPin, t0: float, t1: float) -> list:
    """The captured transition cycle indices with times in [t0, t1]."""
    return [
        c
        for (t, _v), c in zip(captured.signal.transitions, captured.transition_cycles)
        if t0 <= t <= t1
    ]


def uo_byte_at(caps: dict, cycle: int) -> int:
    """The captured uo_out byte during cycle `cycle` (bits uo0..uo7)."""
    byte = 0
    for i in range(8):
        pin = caps[f"uo{i}"]
        value = pin.signal.initial
        for (_t, v), c in zip(pin.signal.transitions, pin.transition_cycles):
            if c <= cycle:
                value = v
            else:
                break
        byte |= value << i
    return byte


def load_hex(mode_number: int) -> list:
    return parse_hex_image(program_paths(mode_number)[1])


async def run_on_pads(dut, tag: str, words: list, mode, miso_bytes,
                      run_cycles: int, expect_push_pull: bool = True):
    """Load `words` and run them on the SPI board (`spi_pads`), with the
    reactive peripheral driving `miso_bytes` on MISO, capturing
    `CAPTURE_SPECS` on every clock edge. Returns `(captures, pads)`.

    The pad model runs from before reset: no `uio` pad may be enabled
    from reset release to the end of the load phase (DR 0012). With
    `expect_push_pull` the run must end having driven exactly CS, SCLK and
    MOSI, without contention."""
    assert len(words) <= 256, "program exceeds DR 0001's 256-word memory"
    pads = spi_pads(dut).start()
    await load_program(dut, words)
    assert pads.resets == 1 and pads.oe_seen == 0, (
        f"{tag}: uio pads 0x{pads.oe_seen:02x} were enabled between reset "
        "release and the end of the load phase (DR 0012: every uio pin is "
        "an input at reset)"
    )
    driver = cocotb.start_soon(drive_miso(dut, pads, mode, miso_bytes, run_cycles))
    caps = await capture_pin_bits(dut, CAPTURE_SPECS, run_cycles)
    await driver
    pads.stop()
    if expect_push_pull:
        assert_spi_push_pull(pads, tag)
    return caps, pads


# =======================================================================
# Tests
# =======================================================================


@cocotb.test()
async def test_committed_images_are_fresh(dut):
    """The committed build artifacts match the committed `.asm` sources,
    the programs are lint-clean, and the per-bit budgets the bench grades
    against are the ones the committed cycle reports state (DR 0003:
    committed artifacts are the evidence, not regenerated ad hoc)."""
    for mode_number in range(4):
        src, _hex, _cyc = program_paths(mode_number)
        program = asm.assemble_file(src)
        drift = asm.check_against(program, _hex.parent)
        assert not drift, f"committed firmware/build/ artifacts drifted: {drift}"
        assert program.warnings == [], (
            f"mode {mode_number} program must be lint-clean (no branch may "
            "depend on IN-sampled data; these programs branch not at all)"
        )
        assert len(program.instructions) <= 256, "exceeds DR 0001's 256 words"

        sections = parse_cycle_sections(mode_number)
        for section, per_bit in (
            (f"spi_mode{mode_number}_ceil", CEIL_CYCLES_PER_BIT),
            (f"spi_mode{mode_number}_func", FUNC_CYCLES_PER_BIT),
        ):
            assert section in sections, f"committed report is missing {section!r}"
            _start, _end, cycles, branches = sections[section]
            assert cycles == 8 * per_bit, (
                f"section {section} claims {cycles} cycles, this bench grades "
                f"8 bits x {per_bit} cycles"
            )
            assert branches == "false", (
                f"section {section} should be straight-line (no branches)"
            )
        dut._log.info(
            f"mode {mode_number}: {len(program.instructions)} words, "
            f"{committed_total_cycles(mode_number)} cycles to execute"
        )


@cocotb.test()
async def test_all_four_modes_pass_independent_reference_model(dut):
    """The claim, per mode: the committed program, loaded over the real
    load-phase pins and executed by the core, drives bursts that the
    independent `check_burst` grades conformant (idle levels, CS envelope,
    SCLK <= f_clk/4) with both data streams decoded byte-exact -- MOSI
    matching the program's committed payload, MISO matching the byte this
    bench's peripheral coroutine drove -- the ceiling burst's SCLK period
    measuring exactly 4 core cycles at the pin, the functional burst's
    exactly 10, and the echoed assembled RX byte matching the functional
    MISO byte.

    Issue #675 / issue #679: on BOTH bursts of every mode MOSI is
    additionally MEASURED, in core cycles, to be stable for at least half
    the burst's SCLK period before and after every one of its 8 sampling
    edges (`grade_mosi_timing`: `MOSI_MIN_SETUP_HOLD_CYCLES` on the ceiling
    burst, `FUNC_MOSI_MIN_SETUP_HOLD_CYCLES` on the functional one), and
    the MOSI level stable at the edges decodes the committed payload --
    what a receiver with a finite setup requirement reads, which the
    model's equal-timestamp read cannot tell from a zero-setup transmitter.

    The wrong-mode negative control runs on the same captured ceiling
    burst at the end of each mode's pass, so a capture path that could
    only ever pass fails here.
    """
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    for mode_number in range(4):
        mode = MODES[mode_number]
        words = load_hex(mode_number)
        run_cycles = committed_total_cycles(mode_number) + CAPTURE_MARGIN_CYCLES
        caps, _pads = await run_on_pads(
            dut, f"mode {mode_number}", words, mode, [CEIL_MISO, FUNC_MISO],
            run_cycles,
        )
        cs, sclk, mosi, miso = caps["cs"], caps["sclk"], caps["mosi"], caps["miso"]

        windows = burst_windows(cs)
        assert len(windows) == 2, (
            f"expected exactly 2 CS bursts, captured {len(windows)}"
        )
        for index, (expected_tx, expected_miso, per_bit, label) in enumerate(
            (
                (CEIL_TX, CEIL_MISO, CEIL_CYCLES_PER_BIT, "ceiling"),
                (FUNC_TX, FUNC_MISO, FUNC_CYCLES_PER_BIT, "functional"),
            )
        ):
            tf, tr, cf, cr = windows[index]
            report = check_burst(
                sclk.signal,
                mosi.signal,
                miso.signal,
                cs.signal,
                mode,
                F_CLK_HZ,
                t0=tf,
                t1=tr,
            )
            dut._log.info(f"mode {mode_number} {label} burst: {report}")
            assert report.ok, (
                f"mode {mode_number} {label} burst violated the model: "
                f"{report.violations}"
            )
            assert report.mosi_bytes == [expected_tx], (
                f"mode {mode_number} {label}: model decoded MOSI "
                f"{report.mosi_bytes!r}, the committed program transmits "
                f"0x{expected_tx:02x}"
            )
            assert report.miso_bytes == [expected_miso], (
                f"mode {mode_number} {label}: model decoded MISO "
                f"{report.miso_bytes!r}, the bench peripheral drove "
                f"0x{expected_miso:02x}"
            )
            assert report.sclk_period_ns == per_bit * CLK_PERIOD_NS, (
                f"mode {mode_number} {label}: SCLK period measures "
                f"{report.sclk_period_ns:.3f} ns, expected exactly "
                f"{per_bit} x {CLK_PERIOD_NS} ns"
            )

            # The same measurement in the cycle domain (clock-rate
            # independent): every SCLK half-period in the burst window.
            edge_cycles = cycles_between(sclk, tf, tr)
            gaps = [b - a for a, b in zip(edge_cycles, edge_cycles[1:])]
            assert len(gaps) == 15, (
                f"mode {mode_number} {label}: {len(gaps) + 1} SCLK edges in "
                f"the window (gaps {gaps}), expected 16"
            )
            half = per_bit // 2
            assert all(gap == half for gap in gaps), (
                f"mode {mode_number} {label}: SCLK half-periods {gaps} "
                f"cycles, expected uniform {half}"
            )

            # ---- MOSI setup and hold at every sampling edge (issues #675,
            # #679) ---- Graded from the captured transitions alone: in
            # core cycles, how long MOSI has been stable before each
            # sampling edge and how long it stays stable after it, and the
            # MOSI a receiver with that setup requirement reads. The
            # minimum is half this burst's SCLK period.
            minimum = min_setup_hold_cycles(per_bit)
            timing = grade_mosi_timing(sclk, mosi, mode, windows[index], minimum)
            dut._log.info(
                f"mode {mode_number} {label} burst MOSI timing: setup "
                f"{[e.setup for e in timing.edges]} / hold {[e.hold for e in timing.edges]} "
                f"core cycles at the {len(timing.edges)} sampling edges (minimum "
                f"asserted: {minimum} cycles = half the SCLK period "
                f"= {minimum * CLK_PERIOD_NS:.0f} ns at the nominal "
                f"clock); MOSI stable at each edge decodes "
                f"{[f'0x{b:02x}' for b in timing.mosi_bytes]}; ok={timing.ok}"
            )
            assert len(timing.edges) == 8, (
                f"mode {mode_number} {label}: {len(timing.edges)} sampling edges "
                "graded, expected 8"
            )
            assert timing.ok, (
                f"FINDING: mode {mode_number} {label} burst MOSI lacks setup "
                f"or hold at a sampling edge: {timing.violations}"
            )
            assert timing.mosi_bytes == [expected_tx], (
                f"mode {mode_number} {label}: MOSI stable at the sampling edges "
                f"decodes {[hex(b) for b in timing.mosi_bytes]}, the committed "
                f"program transmits 0x{expected_tx:02x}"
            )

        # ---- DUT-side receive evidence: the echoed assembled byte ------
        _tf, _tr, _cf, rise_cycle = windows[1]
        echo_at = None
        for cycle in range(rise_cycle + 1, rise_cycle + 5):
            if uo_byte_at(caps, cycle) == FUNC_MISO:
                echo_at = cycle
                break
        assert echo_at is not None, (
            f"mode {mode_number}: the assembled RX byte 0x{FUNC_MISO:02x} "
            f"never appeared on uo_out after CS released (last captured "
            f"byte 0x{uo_byte_at(caps, run_cycles):02x})"
        )
        assert uo_byte_at(caps, run_cycles) == FUNC_MISO, (
            f"mode {mode_number}: uo_out did not hold the echo through the "
            "end of the capture"
        )
        dut._log.info(
            f"mode {mode_number}: echoed RX byte 0x{FUNC_MISO:02x} on uo_out "
            f"at cycle {echo_at}, held to the end"
        )

        # ---- negative control: the DUT's own burst under wrong modes ----
        # A round-trip under a wrong mode needs the model conformant with
        # BOTH streams decoded as sent AND MOSI stable at the wrong mode's
        # sampling edges (`mosi_conforms_under`). A wrong CPOL fails the
        # model's idle check. A wrong CPHA is where the model's
        # equal-timestamp read needs the grade: a correctly timed CPHA=1
        # burst judged as CPHA=0 decodes its MOSI byte (the data goes on at
        # the leading edge, which is CPHA=0's sampling edge, and the read
        # is post-transition); what rejects it is the MISO stream (presented
        # on the true mode's timing, so sampled half a period off) and the
        # grade (MOSI moves on that edge: zero setup). Before issue #679
        # the CPHA=1 programs' static leading phase made the wrong read
        # decode `0x00`, so the MOSI bytes alone sufficed.
        tf, tr, _cf, _cr = windows[0]
        for wrong in MODES:
            if wrong.number == mode.number:
                continue
            wrong_report = check_burst(
                sclk.signal,
                mosi.signal,
                miso.signal,
                cs.signal,
                wrong,
                F_CLK_HZ,
                t0=tf,
                t1=tr,
            )
            round_tripped = (
                wrong_report.ok
                and wrong_report.mosi_bytes == [CEIL_TX]
                and wrong_report.miso_bytes == [CEIL_MISO]
                and mosi_conforms_under(
                    sclk, mosi, wrong, windows[0], MOSI_MIN_SETUP_HOLD_CYCLES, [CEIL_TX]
                )
            )
            assert not round_tripped, (
                f"NEGATIVE CONTROL FAILED TO FAIL: mode {mode_number}'s "
                f"captured ceiling burst round-tripped under wrong mode "
                f"{wrong.number}: {wrong_report}"
            )
        dut._log.info(
            f"mode {mode_number}: captured ceiling burst fails all 3 wrong "
            "modes, as required"
        )


@cocotb.test()
async def test_reference_model_negative_controls_still_fail(dut):
    """The reference model's own deterministic negative controls, re-run
    here so this bench's pass is citable (issue #72 acceptance criterion
    3): an f_clk/3 burst must be flagged with the ceiling named, and
    mode-0 traffic judged as mode 1 must not round-trip.

    No DUT run: this grades the model, which is what makes it a control
    on the grader rather than on the design.
    """
    sclk, mosi, miso, cs, mosi_bytes, miso_bytes = spi_negative_ceiling_case(F_CLK_HZ)
    report = check_burst(sclk, mosi, miso, cs, MODES[0], F_CLK_HZ)
    assert not report.ok, "over-ceiling burst passed"
    assert any("f_clk/4 ceiling" in violation for violation in report.violations), (
        f"ceiling violation not named: {report.violations}"
    )
    dut._log.info(f"negative control (over-ceiling): {report}")

    sclk, mosi, miso, cs, mosi_bytes, miso_bytes = spi_negative_wrong_mode_case()
    report = check_burst(sclk, mosi, miso, cs, MODES[1], F_CLK_HZ)
    assert (
        report.mosi_bytes != mosi_bytes or report.miso_bytes != miso_bytes
    ), "mode-0 traffic round-tripped under mode-1 sampling rules"
    dut._log.info(f"negative control (wrong mode): {report}")


# =======================================================================
# MOSI setup and hold at the sampling edge (issue #675)
# =======================================================================


def zero_setup_program(mode_number: int):
    """The pre-#675 (CPHA=0) or pre-#679 (CPHA=1) program of `mode_number`,
    assembled from the byte-for-byte fixture and pinned to the image the
    superseded record hashed (`ZERO_SETUP_FIXTURES`): the negative control
    is the old program, not a reconstruction of it."""
    fixture, image_sha256 = ZERO_SETUP_FIXTURES[mode_number]
    program = asm.assemble_file(fixture)
    assert program.warnings == [], "the zero-setup fixture must be lint-clean"
    digest = hashlib.sha256(asm.render_hex(program).encode("utf-8")).hexdigest()
    assert digest == image_sha256, (
        f"{fixture.name} assembles to an image of sha256 {digest}, not the "
        f"pre-re-timing {program_paths(mode_number)[1].name} ({image_sha256}) the "
        "superseded record hashed: this is no longer the old program"
    )
    return program


@cocotb.test()
async def test_zero_setup_programs_are_rejected_negative_control(dut):
    """NEGATIVE CONTROL (issues #675 and #679): the earlier programs, in
    which MOSI moved ON the sampling edge in both bursts, are kept byte for
    byte as `verification/fixtures/spi_mode{0,1,2,3}_zero_setup.asm` and
    here loaded and executed exactly like the committed ones, in all four
    modes. The CPHA=0 fixtures are the pre-#675 programs, the CPHA=1 ones
    the pre-#679 programs (each the image the superseded record hashed).

    They show what the model cannot see, and that the grade can fail. The
    model decodes both bursts of every program (its sample reads the
    post-transition value at the edge's own timestamp) and the SCLK
    cadence is the identical 4 and 10 cycles/bit with uniform
    half-periods throughout. The grade REJECTS both bursts of every
    program: MOSI moves on every sampling edge of a 1 bit -- 0xA5 at the
    ceiling burst's edges 0, 2, 5 and 7, 0x3C at the functional burst's
    edges 2, 3, 4 and 5; the other phase's write holds it low otherwise --
    with no setup and no hold there, and the MOSI stable at the edges
    decodes `0x00`, not the payload.
    """
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    one_bit_edges = [k for k in range(8) if (CEIL_TX >> (7 - k)) & 1]
    func_one_bit_edges = [k for k in range(8) if (FUNC_TX >> (7 - k)) & 1]
    assert one_bit_edges == [0, 2, 5, 7], "0xA5's 1 bits: where the old ceiling burst moves MOSI"
    assert func_one_bit_edges == [2, 3, 4, 5], "0x3C's 1 bits: where the old functional burst moves MOSI"
    for mode_number in MOSI_GRADED_MODES:
        mode = MODES[mode_number]
        program = zero_setup_program(mode_number)
        run_cycles = program.total_cycles + CAPTURE_MARGIN_CYCLES
        caps, _pads = await run_on_pads(
            dut, f"mode {mode_number} zero-setup fixture", program.words, mode,
            [CEIL_MISO, FUNC_MISO], run_cycles,
        )
        cs, sclk, mosi, miso = caps["cs"], caps["sclk"], caps["mosi"], caps["miso"]

        windows = burst_windows(cs)
        assert len(windows) == 2, (
            f"mode {mode_number} zero-setup fixture: {len(windows)} CS windows, expected 2"
        )
        for index, (expected_tx, expected_miso, per_bit, label, moving) in enumerate(
            (
                (CEIL_TX, CEIL_MISO, CEIL_CYCLES_PER_BIT, "ceiling", one_bit_edges),
                (FUNC_TX, FUNC_MISO, FUNC_CYCLES_PER_BIT, "functional", func_one_bit_edges),
            )
        ):
            tf, tr, _cf, _cr = windows[index]
            report = check_burst(
                sclk.signal, mosi.signal, miso.signal, cs.signal, mode, F_CLK_HZ,
                t0=tf, t1=tr,
            )
            dut._log.info(f"mode {mode_number} zero-setup fixture, {label} burst, model: {report}")
            assert report.ok and report.mosi_bytes == [expected_tx], (
                "the zero-setup fixture is not the pre-re-timing program: the "
                f"model did not decode the {label} payload from it: {report}"
            )
            assert report.miso_bytes == [expected_miso], (
                f"mode {mode_number} zero-setup fixture, {label} burst: MISO decoded "
                f"{report.miso_bytes!r}, the bench peripheral drove 0x{expected_miso:02x}"
            )
            edge_cycles = cycles_between(sclk, tf, tr)
            gaps = [b - a for a, b in zip(edge_cycles, edge_cycles[1:])]
            assert len(edge_cycles) == 16 and all(
                gap == per_bit // 2 for gap in gaps
            ), (
                "the zero-setup fixture's SCLK cadence differs from the committed "
                f"program's: {label} burst has {len(edge_cycles)} edges, gaps {gaps}"
            )

            minimum = min_setup_hold_cycles(per_bit)
            timing = grade_mosi_timing(sclk, mosi, mode, windows[index], minimum)
            dut._log.info(
                f"mode {mode_number} zero-setup fixture, {label} burst, MOSI timing: {timing}"
            )
            moved_on = [e.index for e in timing.edges if e.setup == 0 and e.hold == 0]
            assert moved_on == moving, (
                f"{label} burst: MOSI moved at sampling edges {moved_on}; the old "
                f"program moves it at the edge of every 1 bit, {moving}"
            )
            assert timing.mosi_bytes == [0x00], (
                f"{label} burst: MOSI stable before each sampling edge decodes "
                f"{[hex(b) for b in timing.mosi_bytes]}, expected 0x00 from the "
                "zero-setup program (MOSI low for the whole other phase)"
            )
            assert not timing.ok, (
                "NEGATIVE CONTROL FAILED TO FAIL: the zero-setup program passed the "
                f"{label} burst's MOSI setup/hold grade: {timing}"
            )
            assert all("no setup, no hold" in v for v in timing.violations), (
                f"expected only at-the-edge MOSI changes to be flagged: {timing.violations}"
            )


@cocotb.test()
async def test_mosi_timing_grade_on_model_waveforms(dut):
    """The grade itself, on synthetic waveforms built from the independent
    model's own transmitter (`encode_burst`; the DUT is not driven). The
    same cases run without a simulator in `test_spi_mosi_timing.py`; they
    are repeated here so the pass this bench cites comes from the grade as
    this bench loads it, in this run.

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
    bits = [(CEIL_TX >> (7 - k)) & 1 for k in range(8)]
    moving = [k for k, b in enumerate(bits) if b != (bits[k - 1] if k else 0)]
    assert moving == [0, 1, 2, 3, 5, 6, 7], moving  # bit 4 repeats bit 3
    period, clk = CEIL_CYCLES_PER_BIT, CLK_PERIOD_NS
    for mode in MODES:
        good = grade_model_burst([CEIL_TX], mode, period, clk, minimum)
        assert good.ok and good.mosi_bytes == [CEIL_TX], (
            f"mode {mode.number}: the model's own waveform failed the grade: {good}"
        )
        # The encoder moves MOSI before every bit that differs from the one
        # before it (the first bit differs from the released line's 0).
        assert [e.index for e in good.edges if e.setup == half] == moving, (
            f"mode {mode.number}: MOSI moves before edges "
            f"{[e.index for e in good.edges if e.setup == half]}, the payload says {moving}"
        )
        assert good.min_setup == half and good.min_hold == half, good

        on_edge = grade_model_burst([CEIL_TX], mode, period, clk, minimum, 0)
        flagged = [e.index for e in on_edge.edges if e.setup == 0 and e.hold == 0]
        assert not on_edge.ok and flagged == moving, (
            f"mode {mode.number}: MOSI moved onto the sampling edge was not "
            f"rejected at exactly the moving edges: {on_edge}"
        )
        assert len(on_edge.violations) == len(moving), on_edge
        assert all("no setup, no hold" in v for v in on_edge.violations), on_edge.violations
        assert on_edge.mosi_bytes != [CEIL_TX], (
            f"mode {mode.number}: MOSI moving on the sampling edge still decodes "
            f"the payload when read at the edge: {on_edge}"
        )
        dut._log.info(
            f"model waveform mode {mode.number}: half-period placement ok, "
            f"min setup/hold {good.min_setup}/{good.min_hold} cycles; on-edge "
            f"placement rejected at edges {flagged}, decodes "
            f"{[f'0x{b:02x}' for b in on_edge.mosi_bytes]}"
        )

    mode = MODES[0]
    short = grade_model_burst([CEIL_TX], mode, period, clk, minimum, -1)
    assert short.mosi_bytes == [CEIL_TX], short
    assert not short.ok and [e.index for e in short.edges if e.setup == 1] == moving, short
    assert all("setup 1 cycle" in v for v in short.violations), short.violations
    brief = grade_model_burst([CEIL_TX], mode, period, clk, minimum, -(half + 1))
    assert brief.mosi_bytes == [CEIL_TX], brief
    assert not brief.ok and all("hold 1 cycle" in v for v in brief.violations), brief.violations
    # Every late change sits one cycle after the previous edge: it cuts that
    # edge's hold to 1 and buys the next edge one cycle more setup.
    assert [e.index for e in brief.edges if e.hold == 1] == [i - 1 for i in moving[1:]], brief
    assert [e.index for e in brief.edges if e.setup == half + 1] == moving[1:], brief
    strict = grade_model_burst([CEIL_TX], mode, period, clk, minimum + 1)
    assert not strict.ok, strict
    assert [e.index for e in strict.edges if e.setup == half] == moving, strict
    assert sum("setup 2 cycle" in v for v in strict.violations) == len(moving), strict
    assert sum("hold 2 cycle" in v for v in strict.violations) == sum(
        e.hold == half for e in strict.edges
    ), strict
    dut._log.info(
        "model waveform mode 0: setup-1 and hold-1 placements rejected on "
        "that side only; half-period placement rejected at a 3-cycle minimum"
    )
