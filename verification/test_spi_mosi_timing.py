#!/usr/bin/env python3
"""Simulator-free tests for `spi_mosi_timing.py` (issue #675), the MOSI
setup/hold grade the SPI benches share.

A grade that cannot fail cannot cite its passes, so this drives
`grade_mosi_timing` with synthetic waveforms built from the independent
model's own transmitter (`encode_burst`) -- never a simulator -- and checks
(1) that the model's half-period placement passes in all four modes with
exactly the stated minimum, (2) that every defect the grade claims to catch
is flagged, on the right edge and on the right side: MOSI moved onto the
sampling edge, one cycle short of the minimum, one cycle short of hold, (3)
that the minimum itself bites, and (4) the window clamping and the
zero-setup shape of the pre-#675 program. `test_firmware_spi.py` repeats
(1)-(3) on the DUT run; this file is the `npm run lint` floor.

Run as `python3 verification/test_spi_mosi_timing.py` (part of `npm run lint`).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from reference_models.spi import MODES, encode_burst  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402
from spi_mosi_timing import (  # noqa: E402
    captured_from_signal,
    grade_model_burst,
    model_burst,
    grade_mosi_timing,
    min_setup_hold_cycles,
    mosi_conforms_under,
)

PERIOD, CLK = 4, 20.0  # the ceiling burst: 4 core cycles of 20 ns (nominal)
PAYLOAD = [0xA5]
BITS = [(PAYLOAD[0] >> (7 - k)) & 1 for k in range(8)]
# Where the model's encoder moves MOSI: every bit that differs from the one
# before it (bit 0 differs from the released line's 0); bit 4 repeats bit 3.
MOVING = [k for k, b in enumerate(BITS) if b != (BITS[k - 1] if k else 0)]
# Where the pre-#675 program moved MOSI: at the sampling edge of every 1 bit.
ONE_BITS = [k for k, b in enumerate(BITS) if b]
# Edges whose hold is exactly the half-period: MOSI changes at the very next
# trailing edge, i.e. the next bit differs. The last edge holds to the CS
# rise, which is a half period after a CPHA=1 trailing sampling edge but a
# full period after a CPHA=0 leading one.
HOLD_HALF = [k for k in range(7) if BITS[k] != BITS[k + 1]]
HALF = PERIOD // 2


def test_minimum_is_half_the_period():
    assert min_setup_hold_cycles(4) == 2
    assert min_setup_hold_cycles(10) == 5
    assert min_setup_hold_cycles(5) == 2  # an odd period floors, never rounds up


def test_model_placement_passes_in_all_modes():
    assert MOVING == [0, 1, 2, 3, 5, 6, 7] and ONE_BITS == [0, 2, 5, 7], (MOVING, ONE_BITS)
    for mode in MODES:
        good = grade_model_burst(PAYLOAD, mode, PERIOD, CLK, HALF)
        assert good.ok, (mode, good.violations)
        assert good.mosi_bytes == PAYLOAD, (mode, good.mosi_bytes)
        assert [e.index for e in good.edges if e.setup == HALF] == MOVING, (mode, good.edges)
        last_holds_half = [7] if mode.cpha == 1 else []
        assert [e.index for e in good.edges if e.hold == HALF] == HOLD_HALF + last_holds_half, (mode, good.edges)
        assert good.min_setup == HALF and good.min_hold == HALF, (mode, good)
        assert [e.level for e in good.edges] == BITS, (mode, good.edges)


def test_on_edge_placement_is_rejected_in_all_modes():
    for mode in MODES:
        on_edge = grade_model_burst(PAYLOAD, mode, PERIOD, CLK, HALF, 0)
        assert not on_edge.ok, (mode, on_edge)
        flagged = [e.index for e in on_edge.edges if e.setup == 0 and e.hold == 0]
        assert flagged == MOVING, (mode, flagged)
        assert len(on_edge.violations) == len(MOVING), (mode, on_edge.violations)
        assert all("no setup, no hold" in v for v in on_edge.violations), (mode, on_edge.violations)
        # Read at the edge the line is still the PREVIOUS bit: not the payload.
        assert on_edge.mosi_bytes != PAYLOAD, (mode, on_edge.mosi_bytes)


def test_one_cycle_setup_is_rejected_on_setup_only():
    short = grade_model_burst(PAYLOAD, MODES[0], PERIOD, CLK, HALF, -1)
    assert short.mosi_bytes == PAYLOAD, short  # decodable, but late
    assert not short.ok and [e.index for e in short.edges if e.setup == 1] == MOVING, short
    assert all("setup 1 cycle" in v for v in short.violations), short.violations
    assert not any("hold" in v for v in short.violations), short.violations


def test_one_cycle_hold_is_rejected_on_hold_only():
    brief = grade_model_burst(PAYLOAD, MODES[0], PERIOD, CLK, HALF, -(HALF + 1))
    assert brief.mosi_bytes == PAYLOAD, brief
    assert not brief.ok and all("hold 1 cycle" in v for v in brief.violations), brief.violations
    assert not any("setup" in v for v in brief.violations), brief.violations
    # Every late change sits one cycle after the previous edge: it cuts that
    # edge's hold to 1 and buys the next edge one cycle more setup.
    assert [e.index for e in brief.edges if e.hold == 1] == [i - 1 for i in MOVING[1:]], brief
    assert [e.index for e in brief.edges if e.setup == HALF + 1] == MOVING[1:], brief


def test_minimum_bites():
    strict = grade_model_burst(PAYLOAD, MODES[0], PERIOD, CLK, HALF + 1)
    assert not strict.ok, strict
    assert [e.index for e in strict.edges if e.setup == HALF] == MOVING, strict
    assert sum("setup 2 cycle" in v for v in strict.violations) == len(MOVING), strict
    assert sum("hold 2 cycle" in v for v in strict.violations) == sum(
        e.hold == HALF for e in strict.edges
    ), strict
    assert strict.min_cycles == HALF + 1, strict


def test_longer_period_minimum_scales():
    # The functional burst's 10 cycles/bit: the minimum is 5 and the model's
    # placement meets it exactly where MOSI moves.
    good = grade_model_burst(PAYLOAD, MODES[0], 10, CLK, 5)
    assert good.ok and good.min_setup == 5 and good.min_hold == 5, good
    assert [e.index for e in good.edges if e.setup == 5] == MOVING, good
    assert not grade_model_burst(PAYLOAD, MODES[0], 10, CLK, 5, -4).ok  # setup 4 < 5


def _zero_setup_shape(mode):
    """The pre-#675 CPHA=0 program's MOSI line, synthesized: the data bit
    is written in the same cycle as the leading (sampling) edge and the
    static image writes it low at the trailing edge."""
    sclk, _enc, miso, cs = Signal(mode.idle, "sclk"), Signal(0, "mosi"), Signal(0, "miso"), Signal(1, "cs")
    cs_rise = encode_burst(PAYLOAD, PAYLOAD, mode, PERIOD * CLK, sclk, _enc, miso, cs)
    mosi = Signal(0, "mosi")
    leading = [t for t, v in sclk.transitions if v == mode.active]
    trailing = [t for t, v in sclk.transitions if v == mode.idle]
    for (tl, tt), b in zip(zip(leading, trailing), BITS):
        mosi.add(tl, b)   # ON the sampling edge
        mosi.add(tt, 0)   # the static image, half a period later
    window = (0.0, cs_rise, 0, int(round(cs_rise / CLK)))
    return (
        captured_from_signal(sclk, "sclk", CLK),
        captured_from_signal(mosi, "mosi", CLK),
        window,
    )


def test_zero_setup_shape_of_the_old_program_is_rejected():
    for mode in (MODES[0], MODES[2]):
        sclk, mosi, window = _zero_setup_shape(mode)
        report = grade_mosi_timing(sclk, mosi, mode, window, HALF)
        moved_on = [e.index for e in report.edges if e.setup == 0 and e.hold == 0]
        assert moved_on == ONE_BITS, (mode, moved_on)
        assert report.mosi_bytes == [0x00], (mode, report.mosi_bytes)
        assert not report.ok and all("no setup, no hold" in v for v in report.violations), (mode, report)
        # Every other edge has setup and hold to spare -- the model's view of
        # this line was a clean 0xA5 all along.
        assert all(e.setup >= HALF and e.hold >= HALF for e in report.edges if e.index not in ONE_BITS), report


def test_window_clamps_setup_and_hold():
    # MOSI set before CS falls and never moving: setup runs from the CS fall,
    # hold to the CS rise, and the line reads its level just before the fall.
    mode = MODES[0]
    sclk, miso, cs = Signal(mode.idle, "sclk"), Signal(0, "miso"), Signal(1, "cs")
    cs_rise = encode_burst(PAYLOAD, PAYLOAD, mode, PERIOD * CLK, sclk, Signal(0, "unused"), miso, cs)
    mosi = Signal(1, "mosi")
    window = (0.0, cs_rise, 0, int(round(cs_rise / CLK)))
    report = grade_mosi_timing(
        captured_from_signal(sclk, "sclk", CLK), captured_from_signal(mosi, "mosi", CLK),
        mode, window, HALF,
    )
    assert report.ok and report.mosi_bytes == [0xFF], report
    fall_cycle, rise_cycle = window[2], window[3]
    for e in report.edges:
        assert e.setup == e.cycle - fall_cycle, (e, fall_cycle)
        assert e.hold == rise_cycle - e.cycle, (e, rise_cycle)
    # A MOSI change at the CS-fall cycle itself counts as "before the window's
    # first edge", not as a change at any sampling edge.
    mosi_at_fall = Signal(0, "mosi")
    mosi_at_fall.add(0.0, 1)
    report = grade_mosi_timing(
        captured_from_signal(sclk, "sclk", CLK), captured_from_signal(mosi_at_fall, "mosi", CLK),
        mode, window, HALF,
    )
    assert report.ok and report.mosi_bytes == [0xFF] and report.edges[0].setup == HALF, report


def test_no_sampling_edges_raises():
    # A mode-0 SCLK line graded as mode 1 (which samples on the trailing
    # edge) inside a window that holds only its first leading edge: no
    # sampling edge, so the grade raises rather than passing vacuously.
    mode = MODES[1]
    sclk, enc, miso, cs = Signal(0, "sclk"), Signal(0, "mosi"), Signal(0, "miso"), Signal(1, "cs")
    encode_burst(PAYLOAD, PAYLOAD, MODES[0], PERIOD * CLK, sclk, enc, miso, cs)
    first_leading = sclk.transitions[0][0]
    half_window = (0.0, first_leading + 1e-9, 0, 1)
    try:
        grade_mosi_timing(
            captured_from_signal(sclk, "sclk", CLK),
            captured_from_signal(enc, "mosi", CLK),
            mode, half_window, HALF,
        )
    except ValueError as exc:
        assert "sampling edges" in str(exc), exc
    else:
        raise AssertionError("a window with no sampling edge must raise, not pass")


def test_report_and_edge_repr():
    good = grade_model_burst(PAYLOAD, MODES[0], PERIOD, CLK, HALF)
    text = repr(good)
    for needle in ("edges=8", "mosi=['0xa5']", "min_setup=2", "min_hold=2", "minimum=2 cycles", "violations=[]"):
        assert needle in text, (needle, text)
    edge = repr(good.edges[0])
    assert "MosiEdgeTiming(edge=0" in edge and "setup=2" in edge and "hold=2" in edge, edge


def _zero_setup_shape_cpha1(mode):
    """The pre-#679 CPHA=1 program's MOSI line, synthesized: the static
    image (MOSI low) written on the leading edge and the data bit written
    ON the trailing (sampling) edge."""
    sclk, _enc, miso, cs = Signal(mode.idle, "sclk"), Signal(0, "mosi"), Signal(0, "miso"), Signal(1, "cs")
    cs_rise = encode_burst(PAYLOAD, PAYLOAD, mode, PERIOD * CLK, sclk, _enc, miso, cs)
    mosi = Signal(0, "mosi")
    leading = [t for t, v in sclk.transitions if v == mode.active]
    trailing = [t for t, v in sclk.transitions if v == mode.idle]
    for (tl, tt), b in zip(zip(leading, trailing), BITS):
        mosi.add(tl, 0)   # the static image, ON the leading edge
        mosi.add(tt, b)   # the data bit, ON the sampling edge
    window = (0.0, cs_rise, 0, int(round(cs_rise / CLK)))
    return (
        captured_from_signal(sclk, "sclk", CLK),
        captured_from_signal(mosi, "mosi", CLK),
        window,
    )


def test_zero_setup_shape_of_the_old_cpha1_program_is_rejected():
    for mode in (MODES[1], MODES[3]):
        sclk, mosi, window = _zero_setup_shape_cpha1(mode)
        report = grade_mosi_timing(sclk, mosi, mode, window, HALF)
        moved_on = [e.index for e in report.edges if e.setup == 0 and e.hold == 0]
        assert moved_on == ONE_BITS, (mode, moved_on)
        assert report.mosi_bytes == [0x00], (mode, report.mosi_bytes)
        assert not report.ok and all("no setup, no hold" in v for v in report.violations), (mode, report)


def test_functional_period_zero_setup_shapes_are_rejected():
    """The pre-#679 functional bursts (10 cycles/bit, minimum 5) in both
    CPHA forms: the data bit written on the sampling edge and MOSI low on
    the other edge. The same shapes as the ceiling bursts at a longer
    period, rejected at exactly the 1 bits' sampling edges."""
    period, minimum = 10, min_setup_hold_cycles(10)
    assert minimum == 5
    for mode in MODES:
        shape = _zero_setup_shape(mode) if mode.cpha == 0 else _zero_setup_shape_cpha1(mode)
        sclk, _enc, miso, cs = Signal(mode.idle, "sclk"), Signal(0, "mosi"), Signal(0, "miso"), Signal(1, "cs")
        # Re-time the synthesized lines to the functional period: the shapes
        # are built on the encoder's edges, so rebuild them at 10 cycles.
        cs_rise = encode_burst(PAYLOAD, PAYLOAD, mode, period * CLK, sclk, _enc, miso, cs)
        mosi = Signal(0, "mosi")
        leading = [t for t, v in sclk.transitions if v == mode.active]
        trailing = [t for t, v in sclk.transitions if v == mode.idle]
        for (tl, tt), b in zip(zip(leading, trailing), BITS):
            if mode.cpha == 0:
                mosi.add(tl, b)   # data ON the sampling edge, 0 on the trailing one
                mosi.add(tt, 0)
            else:
                mosi.add(tl, 0)   # static on the leading edge, data ON the sampling one
                mosi.add(tt, b)
        window = (0.0, cs_rise, 0, int(round(cs_rise / CLK)))
        report = grade_mosi_timing(
            captured_from_signal(sclk, "sclk", CLK), captured_from_signal(mosi, "mosi", CLK),
            mode, window, minimum,
        )
        one_bits = [k for k, b in enumerate(BITS) if b]  # 0xA5's 1 bits move on the edge
        moved_on = [e.index for e in report.edges if e.setup == 0 and e.hold == 0]
        assert moved_on == one_bits == ONE_BITS, (mode, moved_on)
        assert report.mosi_bytes == [0x00], (mode, report.mosi_bytes)
        assert not report.ok and all("no setup, no hold" in v for v in report.violations), (mode, report)


def test_mosi_conforms_under_separates_the_cpha_forms():
    """The wrong-mode controls' MOSI half: the model's own waveform
    conforms under its own mode; a wrong mode with the other sampling-edge
    polarity (a wrong CPHA of the same CPOL, or a wrong CPOL of the same
    CPHA) is rejected by the grade even though the model's equal-timestamp
    read may decode the byte there (why the model alone cannot tell the
    CPHA forms apart)."""
    for mode in MODES:
        sclk, mosi, _cs, window = model_burst(PAYLOAD, PAYLOAD, mode, PERIOD, CLK)
        assert mosi_conforms_under(sclk, mosi, mode, window, HALF, PAYLOAD), mode
        for wrong in MODES:
            if wrong.number == mode.number:
                continue
            conforms = mosi_conforms_under(sclk, mosi, wrong, window, HALF, PAYLOAD)
            # The grade sees the sampling-edge POLARITY, which CPOL and
            # CPHA set together: the pair that flips both (0 and 3, 1 and
            # 2) shares the true mode's sampling edges and conforms -- the
            # model's idle check is what rejects a wrong CPOL -- while any
            # wrong mode with the other polarity samples on the data edges.
            if wrong.sample_edge_is_rising() == mode.sample_edge_is_rising():
                assert conforms, (mode, wrong)
            else:
                assert not conforms, (mode, wrong)
    # No sampling edge of that mode in the window: not a conformant burst.
    sclk, mosi, _cs, window = model_burst(PAYLOAD, PAYLOAD, MODES[0], PERIOD, CLK)
    assert not mosi_conforms_under(sclk, mosi, MODES[1], (0.0, 1e-9, 0, 1), HALF, PAYLOAD)
    # A constant line conforms under either CPHA: nothing moves, nothing
    # to tell apart -- which is why the benches' wrong-mode controls skip
    # the 0x00 (and, for CPHA=0, the 0xFF) bytes.
    for mode in (MODES[0], MODES[1]):
        sclk, mosi, _cs, window = model_burst([0x00], [0x00], mode, PERIOD, CLK)
        for wrong in MODES:
            if wrong.cpol == mode.cpol:
                assert mosi_conforms_under(sclk, mosi, wrong, window, HALF, [0x00]), (mode, wrong)


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"ok  {name}")
    print(f"{len(tests)} tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
