"""MOSI setup and hold at the SPI sampling edge: the grade the SPI benches
share (issue #675; first written for the multi-byte burst in issue #674).

Why the independent model is not enough
---------------------------------------
`check_burst` (`reference_models/spi.py`) samples with `Signal.value_at`,
which reads the POST-transition value at an equal timestamp. A MOSI line
that moves in the same cycle as the sampling edge therefore decodes
correctly, and the model alone cannot tell a transmitter that sets MOSI up
before the edge from one that moves it ON the edge -- zero setup: decodable
only by a receiver sampling exactly at the edge. The bit-banged programs
did exactly that (`LDI image / OUT leading / IN / OUT trailing` in CPHA=0
raised SCLK and moved MOSI in the same OUT) while the model decoded the
payload; sampled immediately before each edge, the line read zeros.

`grade_mosi_timing` closes that gap from the captured waveform alone,
assuming no program structure: for every sampling edge in the CS window it
measures, in core cycles, how long MOSI has been stable before the edge
(setup) and how long it stays stable after it (hold), and decodes the MOSI
level that is stable at each edge -- what a receiver with a finite setup
requirement reads.

The minimum, and its source
---------------------------
`min_setup_hold_cycles` is HALF the SCLK period: the CPHA=0 data-to-clock
timing the independent model's own TRANSMITTER (`encode_burst`) emits -- bit
i goes on MOSI at the previous trailing edge, half a period of setup and
half a period of hold to its sampling edge (the Motorola convention that a
CPHA=0 controller changes data on the trailing edge and the peripheral
samples on the leading edge); CPHA=1 data goes on at the leading edge, the
same half period before its trailing-edge sample. The grade asks of the DUT
what the model's transmitter emits. At the 4-cycle ceiling that is 2 cycles
(40 ns at the nominal, unconfirmed 20 ns clock -- the cycle count is the
measurement, the ns figure is arithmetic), and it is the most the 4-cycle
budget can give: a MOSI change one cycle earlier lengthens the next bit's
setup by shortening the current bit's hold by exactly as much.

Consumers: `test_firmware_spi.py` (the four single-byte programs) and, via
the same function, the multi-byte burst bench. Nothing here needs a
simulator: the grade reads any object with a `signal` (a reference-model
`Signal`) and a per-transition `transition_cycles` list -- the benches'
`CapturedPin` -- and `captured_from_signal` builds such a stand-in from a
`Signal`, so the grade is exercised on synthetic waveforms without one
(`test_spi_mosi_timing.py`, run by `npm run lint`).
"""

from reference_models.spi import encode_burst
from reference_models.waveform import Signal


def min_setup_hold_cycles(cycles_per_bit: int) -> int:
    """The MOSI setup AND hold minimum, in core cycles, at an SCLK period
    of `cycles_per_bit`: half the period (see the module docstring for the
    source). An odd period is not a ceiling this core claims; it rounds
    down, which only loosens the grade by a fraction of a cycle."""
    return cycles_per_bit // 2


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


def grade_mosi_timing(sclk, mosi, mode, window, min_cycles: int) -> MosiTimingReport:
    """Grade MOSI setup and hold at every sampling edge of `window`, from the
    captured transitions alone.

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


# =======================================================================
# Synthetic waveforms for the grade: the model's own transmitter
# =======================================================================


class CycleGridPin:
    """The two attributes `grade_mosi_timing` reads of a captured line: a
    reference-model `Signal` and, per transition, the core-clock cycle it
    landed on. This is the bench's `CapturedPin` shape; a stand-in defined
    here so the grade runs on synthetic waveforms without a simulator."""

    def __init__(self, signal: Signal, transition_cycles: list):
        self.signal = signal
        self.transition_cycles = transition_cycles


def captured_from_signal(signal: Signal, name: str, clk_period_ns: float) -> CycleGridPin:
    """A `CycleGridPin` from a reference-model `Signal` whose transitions
    sit on the core-clock grid (cycle = time / `clk_period_ns`)."""
    cycles = []
    for t, _v in signal.transitions:
        cycle = t / clk_period_ns
        assert cycle == int(cycle), f"{name}: transition at {t} ns is off the cycle grid"
        cycles.append(int(cycle))
    return CycleGridPin(signal, cycles)


def model_burst(mosi_bytes, miso_bytes, mode, period_cycles: int, clk_period_ns: float,
                mosi_offset_cycles: float = None):
    """`(sclk, mosi, cs, window)` for one synthetic burst of `mosi_bytes` at
    an SCLK period of `period_cycles`, on the cycle grid of `clk_period_ns`.

    SCLK, MISO and CS come from the model's own `encode_burst` (t0 = 0, its
    default CS setup and hold of half a period). The MOSI line carries the
    payload with bit i placed `mosi_offset_cycles` core cycles from its
    sampling edge: the default `None` is `-period_cycles // 2`, the
    half-period placement `encode_burst` itself emits in every mode (the
    grade's minimum, made concrete); `0` moves every MOSI change onto the
    sampling edge -- the zero-setup transmitter the model cannot see; `-1`
    is one cycle of setup; `-(half + 1)` leaves one cycle of hold.
    """
    half = period_cycles // 2
    if mosi_offset_cycles is None:
        mosi_offset_cycles = -half
    sclk, encoder_mosi, miso, cs = (
        Signal(mode.idle, "sclk"), Signal(0, "mosi"), Signal(0, "miso"), Signal(1, "cs")
    )
    period_ns = period_cycles * clk_period_ns
    cs_rise = encode_burst(
        mosi_bytes, miso_bytes, mode, period_ns, sclk, encoder_mosi, miso, cs
    )
    sample = [
        (half + i * period_cycles + (0 if mode.cpha == 0 else half)) * clk_period_ns
        for i in range(8 * len(mosi_bytes))
    ]
    mosi = Signal(0, "mosi")
    for i, t in enumerate(sample):
        mosi.add(t + mosi_offset_cycles * clk_period_ns,
                 (mosi_bytes[i // 8] >> (7 - i % 8)) & 1)
    window = (0.0, cs_rise, 0, int(round(cs_rise / clk_period_ns)))
    return (
        captured_from_signal(sclk, "sclk", clk_period_ns),
        captured_from_signal(mosi, "mosi", clk_period_ns),
        captured_from_signal(cs, "cs", clk_period_ns),
        window,
    )


def grade_model_burst(mosi_bytes, mode, period_cycles: int, clk_period_ns: float,
                      min_cycles: int, mosi_offset_cycles: float = None) -> MosiTimingReport:
    """`grade_mosi_timing` on `model_burst`."""
    sclk, mosi, _cs, window = model_burst(
        mosi_bytes, mosi_bytes, mode, period_cycles, clk_period_ns, mosi_offset_cycles
    )
    return grade_mosi_timing(sclk, mosi, mode, window, min_cycles)


def mosi_conforms_under(sclk, mosi, mode, window, min_cycles: int, mosi_bytes) -> bool:
    """True when the MOSI line of a captured burst would be accepted as a
    conformant `mode` burst carrying `mosi_bytes`: the grade passes and the
    level stable at `mode`'s sampling edges decodes the payload. False when
    it is rejected, and when `mode` finds no sampling edge in `window`.

    The wrong-mode negative controls use this next to the model's own
    `check_burst`, because the model alone cannot tell the two CPHA forms
    of a correctly timed transmitter apart: `value_at` reads the
    POST-transition value at every edge, so a data edge reads as if it
    were a sampling edge. A CPHA=1 burst judged as CPHA=0 of the same CPOL
    therefore decodes its MOSI byte (the data goes on at the leading edge,
    which is CPHA=0's sampling edge) and passes the idle check; what
    rejects it is the MOSI grade -- MOSI moves on that edge, zero setup --
    and, unless the peripheral's byte is constant, its MISO stream sampled
    half a period off. (A wrong CPOL fails the model's idle check; the
    pair that flips CPOL and CPHA together shares the sampling edges, so
    this returns True for it and the idle check is what rejects it.) A
    burst "round-trips" under a wrong mode only when the model is
    conformant with both streams decoded as sent AND this returns True.
    """
    try:
        timing = grade_mosi_timing(sclk, mosi, mode, window, min_cycles)
    except ValueError:
        return False
    return timing.ok and timing.mosi_bytes == list(mosi_bytes)
