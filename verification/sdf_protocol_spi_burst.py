"""Gate-level / post-layout entry point for the three-byte SPI mode-0 burst
bench (issue #1098; target-spec row 11), plus a time-resolved grade.

Runs `test_firmware_spi_burst.py`'s tests, byte-unchanged (one CS window,
MOSI setup/hold, byte-boundary SCLK gap bound, zero-setup negative control).
Named only by `flow/run-gate-sdf-burst-random.sh`; no RTL request names it.
With `PE_ALIGN_*` unset (zero-delay gate level) nothing is patched; with it
set the routed-delay alignment of `sdf_protocol_alignment` is applied.

The bench grades a waveform stamped on the clock-cycle grid. The wrapper's
own test re-runs the committed program and the zero-setup fixture and grades
the settled board-side `uio_in` transitions with `spi_burst_pin_grade`: the
bench's bounds (MOSI stable `MOSI_MIN_SETUP_HOLD_CYCLES` periods before and
after each sampling edge; boundary gap at most
`BURST3_MAX_BOUNDARY_GAP_CYCLES` periods) apply to the measured ps intervals,
so routed pin skew that shortens or lengthens one fails the test. Launch-edge
cycle counts are reported beside them.
"""

import os

import cocotb
from cocotb.clock import Clock
from cocotb.simtime import get_sim_time
from cocotb.triggers import ReadOnly, RisingEdge, ValueChange

import sdf_protocol_alignment as _align
import spi_burst_pin_grade as pins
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
# The grader refuses a report captured in any other run.
REPORT.doc["run"] = os.environ.get("PE_RUN_ID")


async def _capture_board(dut, period_ps, events):
    """Capture the pad model's resolved bus after reset, including both idles."""
    await RisingEdge(dut.rst_n)
    await RisingEdge(dut.clk)
    # The test drives a fixed-period clock. Anchor its launch grid to an
    # observed rising edge (the two programs start at different sim times).
    origin = round(get_sim_time("ps"))
    while True:
        await ReadOnly()
        t = round(get_sim_time("ps"))
        events.append({"t_ps": t, "edge_ps": t - (t - origin) % period_ps,
                       "value": str(dut.uio_in.value)})
        await ValueChange(dut.uio_in)


async def _pin_run(dut, words, run_cycles, period_ps):
    events = []
    capture = cocotb.start_soon(_capture_board(dut, period_ps, events))
    try:
        await bench.run_burst3(dut, words, bench.MODES[0], run_cycles)
    finally:
        capture.cancel()
    return events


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
        events = await _pin_run(dut, words, cycles + bench.CAPTURE_MARGIN_CYCLES, period_ps)
        grades[name] = pins.grade_pins(
            events, period_ps, _spi.CS_BIT, _spi.SCLK_BIT, _spi.MOSI_BIT
        )
        REPORT.add_measurement("burst3_pin_grade", grades)
        summary = {k: v for k, v in grades[name].items() if k != "edges"}
        dut._log.info(f"pin grade {name}: {summary}")
    assert pins.zero_setup_rejected(grades["zero_setup"], period_ps), (
        f"NEGATIVE CONTROL FAILED TO FAIL: {grades['zero_setup']}"
    )
    broken = pins.bound_violations(
        grades["committed"], period_ps, bench.BURST3_N,
        bench.MOSI_MIN_SETUP_HOLD_CYCLES, bench.BURST3_MAX_BOUNDARY_GAP_CYCLES,
    )
    assert not broken, f"pin-timing bounds broken: {broken}"
