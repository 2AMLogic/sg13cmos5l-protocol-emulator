"""Post-layout entry point for the UART RX firmware bench (issue #217),
plus the time-unit sample-timing measurement (issue #655, characterization
row 10).

Runs `test_firmware_uart_rx.py`'s tests, byte-unchanged, with the routed-delay
alignment of `sdf_protocol_alignment` (see that module for what is patched
and why). Named only by `flow/run-post-layout-sdf.sh --suite protocols`; no
RTL request names it.

Patched when `PE_ALIGN_*` is set: `test_firmware_uart_rx.RisingEdge` (the
port capture's edges, to the observe point),
`test_firmware_uart_rx.capture_ports` (monitored for pin delay -- the RX
bench samples `uo_out` and `uio_out` whole through its own per-cycle
capture, not `capture_pin_bits`) and `test_firmware_uart_rx.
first_sample_latency_range` (its upper bound one cycle later: under the
observe-point stamps and the routed input path a start edge can be seen one
clock later than the zero-delay arithmetic assumes; see the note at the
patch). The bench's own timing negative controls run on the routed capture
unchanged.

This wrapper's own test (issue #655) measures what row 10 asks of the
*receive* side in the row's own units. Each committed RX image
(`firmware/asm/uart_rx*.asm`, 50 / 434 / 5,208 cycles per bit) is loaded
over the real load-phase pins and executed against the routed netlist while
the bench's own driver (`bench.drive_line`) plays the independent model's
stimulus (`bench.build_stimulus`) on `ui_in[1]`: two nominal frames in the
transmitter's payloads (0x5A, 0xA5), then the control, the same byte from
the model's 1.025x re-timed sender. Every `uio_out` change is timestamped
in ps at the pin (`PinDelayMonitor(retain=True)`) together with the clk pin
edge that launched it, so each frame's nine sample instants -- eight data
bits and the stop bit -- are recovered in ps at the clock edges that took
them, one period before each sample mark. Each frame is graded against its
sender's grid (the start edge as driven, the sender's bit period): every
sample inside the sender's bit it was meant to read, the constant offset
of the first sample (the start-detect poll's granularity, reported), and
the cumulative per-frame drift from the first sample to the stop-bit
sample, the row-10 quantity, bounded by `MAX_FRAME_DRIFT_PCT`. The control
must still receive its byte while the drift bound fails. Everything (units,
timestamps, stimulus edges, sample marks, per-frame figures) is filed under
`measurements` in the protocol report so every figure can be recomputed
from the saved events.

Stated limit: the input path's own delay (`ui_in[1]` to the sampling flop)
is annotated but not separately observable here -- a sample instant is
reported as the clk pin edge its `IN` retired on, which is the flop's
sampling edge within (clock tree - input path) delay.
"""

import math
import random

import cocotb
from cocotb.clock import Clock
from cocotb.simtime import get_sim_time
from cocotb.triggers import ReadOnly, RisingEdge, Timer

import sdf_protocol_alignment as _align
import test_firmware_uart_rx as bench
from reference_models.uart import MAX_FRAME_DRIFT_PCT
from sdf_rx_samples import (
    assign_rises,
    mark_rises,
    measure_frame,
    received_byte,
    stop_read_high,
)
from test_protocol_emulator import load_program

PROTOCOL = "uart_rx"

#: The committed RX images measured in time units: stem -> cycles per bit,
#: the bench's own inventory (each `.asm`'s `; BIT-PERIOD-CYCLES n` header
#: is asserted against it below, and the bench's freshness test in this same
#: module re-assembles every image). The nominal baud is arithmetic at the
#: run's own clock -- 1e12/(cycles * clock_period_ps).
RX_IMAGES = tuple(bench.RX_PROGRAMS.items())

#: Two nominal frames in the transmitter's payloads, then the control: the
#: first byte again from the reference model's deterministic 1.025x sender.
RX_PAYLOADS = (0x5A, 0xA5)
NEGATIVE_CONTROL_SCALE = 1.025

#: The bench's stimulus builder draws the start edge's sub-cycle phase;
#: fixed so a record can name it.
STIMULUS_SEED = 655

#: Idle bits between frames, as the bench's standard mix uses.
GAP_BITS = 2.0

REPORT = _align.install(
    PROTOCOL,
    bench,
    edge_modules=(bench,),
    period_modules=(bench,),
    ports_modules=(bench,),
)
TESTS = _align.register(bench, globals())

if _align.ALIGNMENT is not None:
    # Under routed delay a frame's first sample can land one cycle later
    # than the bench's zero-delay static window allows. The aligned capture
    # stamps name the observe point (drive offset - 1 ns after the clock
    # edge), so a start edge falling in that offset just after a clock edge
    # makes the bench's `e_obs` -- the first stamp after the edge -- name
    # the clock edge before it; and the routed input path (`ui_in[1]` to the
    # sampling flop) keeps an edge that lands just before a clock edge from
    # that edge's sample. Each is at most one clock period and both push the
    # same way, so the window's upper bound moves out by exactly one cycle.
    # The row-10 drift bound the measurement below grades against is not
    # touched; the first sample's offset is reported, not asserted, there.
    _zero_delay_range = bench.first_sample_latency_range

    def _routed_range(period_cycles):
        lo, hi = _zero_delay_range(period_cycles)
        return lo, hi + 1

    bench.first_sample_latency_range = _routed_range


def _measure_image(stem, cycles_per_bit, clock_period_ps, frames, base_ns,
                   stimulus_ps, stimulus_levels, uio_initial, transitions,
                   capture_end_ps, log) -> dict:
    """Grade one image's received frames against their senders' grids and
    build the measurement doc.

    `transitions` is the monitor's retained `uo_out` / `uio_out` / `uio_oe`
    event list; `stimulus_ps` the driven `ui_in[1]` edges (the same
    rounding `bench.drive_line` applies), so the start edge of each frame is
    the exact ps instant the pin was driven."""
    nominal_bit_period_ps = cycles_per_bit * clock_period_ps
    rises = mark_rises(transitions, uio_initial)
    starts_ps = [round((base_ns + frame.t_start) * 1000) for frame in frames]
    # The bench's own frame windows (`analyze`): from 0.7 bit after a start
    # edge to 0.7 bit after the next one.
    windows = [
        (start + 0.7 * nominal_bit_period_ps,
         starts_ps[i + 1] + 0.7 * nominal_bit_period_ps if i + 1 < len(frames) else math.inf)
        for i, start in enumerate(starts_ps)
    ]
    results = []
    failures = []
    for frame, start_ps, marks in zip(frames, starts_ps, assign_rises(rises, windows)):
        result = measure_frame(frame, start_ps, marks, clock_period_ps, nominal_bit_period_ps)
        failures += [f"{frame.label} 0x{frame.data:02x}: {msg}" for msg in result["failures"]]
        result["received_hex"] = None
        result["stop_read_high"] = None
        if len(result["samples"]) == 9:
            seventh, eighth = result["samples"][7]["mark_ps"], result["samples"][8]["mark_ps"]
            received = received_byte(transitions, seventh, eighth)
            if received is not None:
                result["received_hex"] = f"0x{received:02x}"
            result["stop_read_high"] = stop_read_high(transitions, eighth, clock_period_ps)
        results.append(result)
        log(
            f"{stem} {frame.label} 0x{frame.data:02x} (sender x{frame.scale:g}): received "
            f"{result['received_hex']}, first sample {result['first_sample_offset_pct']:+.4f}% "
            f"of a bit off centre, drift {result['drift_pct']:.4f}% at the pin marks / "
            f"{result['schedule_drift_pct']:.4f}% on the clock edges, stop read high "
            f"{result['stop_read_high']}"
        )
    return {
        "image": stem,
        "cycles_per_bit": cycles_per_bit,
        "nominal_bit_period_ps": nominal_bit_period_ps,
        "nominal_baud": 1e12 / nominal_bit_period_ps,
        "rx_pin": "ui_in[1]",
        "sample_mark_pin": "uio_out[1]",
        "uio_initial": uio_initial,
        "capture_end_ps": capture_end_ps,
        "stimulus_edges_ps": stimulus_ps,
        "stimulus_levels": stimulus_levels,
        "sample_marks_ps": [t for t, _edge, _previous in rises],
        "frames": results,
        "failures": failures,
    }


@cocotb.test()
async def test_uart_rx_sample_timing_in_time_units(dut):
    """Issue #655 (characterization row 10): every committed RX image's
    sample instants measured in **time units** from the SDF-annotated routed
    simulation -- the true pin-transition timestamps of the sample marks
    with the clk pin edges that launched them, graded against the independent
    model's stimulus at each image's nominal baud, with the 1.025x re-timed
    sender proving the measurement can fail. Drift is normalized to the
    sender's bit period, so it carries no clock-rate assumption; absolute
    instants are in ps at the run's own (SDC) clock."""
    cocotb.start_soon(Clock(dut.clk, bench.CLK_PERIOD_NS, unit="ns").start())
    if _align.ALIGNMENT is not None:
        clock_period_ps = _align.ALIGNMENT[0]  # install() asserted == bench CLK_PERIOD_NS
        observe = _align.observe_offset_ps(_align.ALIGNMENT)
        sample = _align.ALIGNMENT[2]
    else:
        clock_period_ps = round(bench.CLK_PERIOD_NS * 1000)
        observe = sample = None  # retention only: no observe point exists unaligned

    images = []
    measurement = {
        "units": {
            "time": "ps (simulation time at the run's SDC clock)",
            "position": "sender bit periods after the start edge as driven",
            "drift": "percent of the sender's bit period, first sample to stop-bit sample",
        },
        "clock_period_ps": clock_period_ps,
        "aligned": _align.ALIGNMENT is not None,
        "rx_pin": "ui_in[1]",
        "sample_mark_pin": "uio_out[1]",
        "stimulus_seed": STIMULUS_SEED,
        "gap_bits": GAP_BITS,
        "negative_control_scale": NEGATIVE_CONTROL_SCALE,
        "images": images,
    }
    for stem, cycles_per_bit in RX_IMAGES:
        assert bench.header_bit_period(stem) == cycles_per_bit, (
            f"{stem}: .asm header says a different bit period than this measurement names"
        )
        words = bench.load_image(stem)
        assert len(words) <= 256, f"{stem}: exceeds the 256-word store"
        await load_program(dut, words)
        bench.UI0["v"] = 0  # PROG_SER idles low after the MODE drop
        bench.set_rx(dut, 1)  # RX idles high from the MODE drop onward
        # Settle-read the mark level before watching (the TX wrapper's
        # discipline): a raw read right after `load_program` returns can
        # catch the MODE-drop timestep before its nonblocking assignments
        # settle and misname the reference the first mark rises from.
        await ReadOnly()
        uio_initial = str(dut.uio_out.value)
        await Timer(1, unit="ns")  # leave the read-only region
        base_ns = float(get_sim_time("ns"))
        frames = [
            bench.FrameSpec(RX_PAYLOADS[0], gap_bits=GAP_BITS, label="nominal"),
            bench.FrameSpec(RX_PAYLOADS[1], gap_bits=GAP_BITS, label="nominal"),
            bench.FrameSpec(RX_PAYLOADS[0], scale=NEGATIVE_CONTROL_SCALE, gap_bits=GAP_BITS,
                            label="control"),
        ]
        line = bench.build_stimulus(cycles_per_bit, frames, random.Random(STIMULUS_SEED))
        cycles = math.ceil(frames[-1].t_end / bench.CLK_PERIOD_NS) + 3 * cycles_per_bit
        # The instants `drive_line` will drive, by its own rounding.
        stimulus_ps = [round((base_ns + t) * 1000) for t, _level in line.transitions]
        stimulus_levels = [level for _t, level in line.transitions]
        cocotb.start_soon(bench.drive_line(dut, line, base_ns))
        monitor = _align.PinDelayMonitor(dut, observe, sample, retain=True).start()
        try:
            for _ in range(cycles):
                await RisingEdge(dut.clk)
        finally:
            monitor.stop()
            capture_end_ps = round(get_sim_time("ps"))
        # The capture (violations included) is filed before anything can fail;
        # the pin-contract violation is asserted after the report is written.
        REPORT.add_capture(cycles, monitor)
        image = _measure_image(
            stem, cycles_per_bit, clock_period_ps, frames, base_ns, stimulus_ps,
            stimulus_levels, uio_initial, monitor.transitions, capture_end_ps, dut._log.info,
        )
        image["pin_contract_violations"] = {
            "count": len(monitor.violations),
            "listed": [str(v) for v in monitor.violations[:3]],
        }
        images.append(image)
        REPORT.add_measurement("uart_rx_sample_timing", measurement)

    for image in images:
        stem = image["image"]
        assert not image["pin_contract_violations"]["count"], (
            f"{stem}: {image['pin_contract_violations']['count']} output transition(s) violated "
            f"the pin contract: {image['pin_contract_violations']['listed']}; the capture and "
            "measurement are recorded in the protocol report"
        )
        assert not image["failures"], (
            f"{stem}: {image['failures']}; the measurement is recorded in the protocol report"
        )
        for frame in image["frames"]:
            assert frame["received_hex"] == frame["payload_hex"], (
                f"{stem} {frame['label']}: received {frame['received_hex']}, the sender "
                f"transmitted {frame['payload_hex']}; the measurement is recorded in the protocol report"
            )
            assert frame["stop_read_high"], (
                f"{stem} {frame['label']}: stop bit sampled 0; the measurement is recorded "
                "in the protocol report"
            )
            if frame["scale"] == 1.0:
                assert frame["within_bound"], (
                    f"{stem} {frame['label']} {frame['payload_hex']}: row-10 drift bound failed: "
                    f"{frame['drift_pct']:.4f}% at the pin marks, {frame['schedule_drift_pct']:.4f}% "
                    f"on the clock edges (bound {MAX_FRAME_DRIFT_PCT:g}% of the sender's bit); "
                    "the measurement is recorded in the protocol report"
                )
            else:
                assert not frame["within_bound"] and frame["drift_pct"] > MAX_FRAME_DRIFT_PCT, (
                    f"{stem} {frame['label']}: expected the {frame['scale']}x control to fail the "
                    f"drift bound, measured {frame['drift_pct']:.4f}% of one bit"
                )
