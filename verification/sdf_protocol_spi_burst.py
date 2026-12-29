"""Gate-level / post-layout entry point for the three-byte SPI mode-0 burst
bench (issue #1098; target-spec row 11), plus a time-resolved grade.

Runs `test_firmware_spi_burst.py`'s tests, byte-unchanged (one CS window,
MOSI setup/hold, byte-boundary SCLK gap bound, zero-setup negative control).
Named only by `flow/run-gate-sdf-burst-random.sh`; no RTL request names it.
With `PE_ALIGN_*` unset (zero-delay gate level) nothing is patched; with it
set the routed-delay alignment of `sdf_protocol_alignment` is applied.

The bench grades a waveform stamped on the clock-cycle grid. The wrapper's
own test re-runs the committed program and the zero-setup fixture and grades
the true `uio_out` pin-transition timestamps: every SCLK rising (mode 0
sampling) edge inside the one CS window, MOSI setup and hold in ps, the
byte-boundary SCLK gaps in ps. The bound is the bench's own, in core cycles
between the clk pin edges that launched the two transitions (MOSI stable
`MOSI_MIN_SETUP_HOLD_CYCLES` before and after; boundary gap at most
`BURST3_MAX_BOUNDARY_GAP_CYCLES`). The ps figures also carry the routed
pin-to-pin skew; they are reported, and required to be positive.
"""

import cocotb
from cocotb.clock import Clock

import sdf_protocol_alignment as _align
import test_firmware_spi as _spi
import test_firmware_spi_burst as bench
import test_firmware_uart as _uart
from firmware_artifacts import parse_hex_image, total_cycles

PROTOCOL = "spi_burst"

REPORT = _align.install(
    PROTOCOL,
    bench,
    edge_modules=(bench, _uart),
    capture_modules=(bench,),
    capture_source=_uart,
    period_modules=(bench, _uart, _spi),
    spi_check_burst=True,
)
TESTS = _align.register(bench, globals())


async def _pin_run(dut, words, run_cycles):
    """Run `words` as the bench does and return its retained uio_out events."""
    monitor = _align.PinDelayMonitor(dut, None, None, retain=True).start()
    try:
        await bench.run_burst3(dut, words, bench.MODES[0], run_cycles)
    finally:
        monitor.stop()
    return [e for e in monitor.transitions if e["pin"] == "uio_out"]


def _edges(events, bit):
    """`[(t_ps, launch_edge_ps, level)]` of one `uio_out` bit."""
    out, previous = [], None
    for event in events:
        value = event["value"]
        level = value[len(value) - 1 - bit]
        if level != previous:
            if previous is not None and level in "01" and previous in "01":
                out.append((event["t_ps"], event["edge_ps"], int(level)))
            previous = level
    return out


def _grade_pins(events, period_ps):
    cs = _edges(events, _spi.CS_BIT)
    sclk = _edges(events, _spi.SCLK_BIT)
    mosi = _edges(events, _spi.MOSI_BIT)
    rises = [e for e in sclk if e[2] == 1]
    assert rises, "no SCLK rising edge at the pin"
    cs_fall = max((e for e in cs if e[2] == 0 and e[0] <= rises[0][0]), default=None)
    cs_rise = min((e for e in cs if e[2] == 1 and e[0] >= rises[-1][0]), default=None)
    assert cs_fall and cs_rise, "no CS fall before / CS rise after the SCLK burst"
    windows = sum(
        1 for i, e in enumerate(cs)
        if e[2] == 0 and any(
            e[0] <= r[0] < min([x[0] for x in cs[i + 1:] if x[2] == 1], default=float("inf"))
            for r in rises
        )
    )
    edges = []
    for index, (t, launch, _level) in enumerate(rises):
        before = max((m for m in mosi if m[0] <= t), default=cs_fall)
        after = min((m for m in mosi if m[0] > t), default=cs_rise)
        if before[0] < cs_fall[0]:
            before = cs_fall
        edges.append({
            "index": index,
            "sclk_rise_ps": t,
            "setup_ps": t - before[0],
            "hold_ps": after[0] - t,
            "setup_cycles": (launch - before[1]) / period_ps,
            "hold_cycles": (after[1] - launch) / period_ps,
        })
    gaps = []
    for boundary in (8, 16):
        if len(rises) > boundary:
            fall = max(e for e in sclk if e[2] == 0 and e[0] < rises[boundary][0])
            gaps.append({
                "after_byte": boundary // 8,
                "gap_ps": rises[boundary][0] - fall[0],
                "gap_cycles": (rises[boundary][1] - fall[1]) / period_ps,
            })
    return {
        "cs_windows": windows,
        "sampling_edges": len(edges),
        "min_setup_ps": min(e["setup_ps"] for e in edges),
        "min_hold_ps": min(e["hold_ps"] for e in edges),
        "min_setup_cycles": min(e["setup_cycles"] for e in edges),
        "min_hold_cycles": min(e["hold_cycles"] for e in edges),
        "boundary_gaps": gaps,
        "edges": edges,
    }


def _within_bounds(grade):
    need = bench.MOSI_MIN_SETUP_HOLD_CYCLES
    return (
        grade["cs_windows"] == 1
        and grade["sampling_edges"] == 8 * bench.BURST3_N
        and grade["min_setup_cycles"] >= need
        and grade["min_hold_cycles"] >= need
        and grade["min_setup_ps"] > 0
        and grade["min_hold_ps"] > 0
        and len(grade["boundary_gaps"]) == bench.BURST3_N - 1
        and all(g["gap_cycles"] <= bench.BURST3_MAX_BOUNDARY_GAP_CYCLES
                for g in grade["boundary_gaps"])
    )


@cocotb.test()
async def test_burst3_time_resolved_pin_grade(dut):
    """Issue #1098: MOSI setup/hold and boundary gaps from pin transitions."""
    cocotb.start_soon(Clock(dut.clk, bench.CLK_PERIOD_NS, unit="ns").start())
    period_ps = round(bench.CLK_PERIOD_NS * 1000)
    committed_cycles = total_cycles(bench.CYCLES.read_text(encoding="utf-8"))
    zero = bench.zero_setup_program()
    grades = {}
    for name, words, cycles in (
        ("committed", parse_hex_image(bench.HEX), committed_cycles),
        ("zero_setup", zero.words, zero.total_cycles),
    ):
        events = await _pin_run(dut, words, cycles + bench.CAPTURE_MARGIN_CYCLES)
        grades[name] = _grade_pins(events, period_ps)
        REPORT.add_measurement("burst3_pin_grade", grades)
        summary = {k: v for k, v in grades[name].items() if k != "edges"}
        dut._log.info(f"pin grade {name}: {summary}")
    assert _within_bounds(grades["committed"]), grades["committed"]
    assert not _within_bounds(grades["zero_setup"]), (
        f"NEGATIVE CONTROL FAILED TO FAIL: {grades['zero_setup']}"
    )
