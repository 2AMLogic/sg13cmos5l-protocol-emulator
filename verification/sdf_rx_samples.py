"""Pure helper for `sdf_protocol_uart_rx` (issue #655): the UART receiver's
sample instants out of the monitor's retained `uio_out` transition list, and
the per-frame sample-timing figures in time units.

Kept free of cocotb so a plain unittest can cover them
(`test_sdf_rx_samples.py`), the same split `sdf_tx_edges.py` takes for the
transmitter (issue #531).

What is measured, and against what
----------------------------------
The committed receivers (`firmware/asm/uart_rx*.asm`) sample the line with
`IN R2, UI_IN` and raise the sample mark `uio_out[1]` with the very next
instruction, so each mark's launching clock edge is exactly one clock period
after the clock edge that took the sample. The monitor timestamps every
`uio_out` change at the pin and names the clk pin edge that launched it
(`edge_ps`), so a frame's nine sample instants -- eight data bits and the
stop bit; the start edge is found by polling, not sampled -- are recovered
in ps without the observe point's cycle quantization.

Each frame is graded against its *sender's* grid: the start-bit falling edge
as the bench drove it (`t_start_ps`) and the sender's own bit period (the
programmed period times the stimulus scale). Sample k of a frame sits
ideally at the centre of the sender's bit k+1, `k + 1.5` bit periods after
the start edge. The receiver locates the start edge to within its poll
granularity, so every sample of a frame carries the same constant offset
from that centre (`centre_offset_pct`, reported, bounded by the bench's own
first-sample window, not by the drift bound). Cumulative per-frame drift --
row 10's quantity -- is how far the schedule has moved against the sender's
grid by the stop-bit sample, measured from the first sample so the constant
offset cancels: `(last - first) - 8` bit periods, as a percentage of the
sender's bit period. Against a nominal sender that is zero to the pin
quantization; against the 1.025x re-timed sender the nominal schedule ends
about 19.5 % of a bit early, which is the control.
"""

from fractions import Fraction

from reference_models.uart import MAX_FRAME_DRIFT_PCT, UART_FRAME_BITS

#: The output the sample marks ride on, and the mark's bit in it.
SAMPLE_PIN = "uio_out"
MARK_BIT = 1
#: The framing-error flag the receivers raise on `uio_out[2]` after a stop
#: bit that read 0; 0 after a clean stop.
FERR_BIT = 2

#: The mark rises one instruction after the `IN` that sampled the line.
MARK_AFTER_SAMPLE_CYCLES = 1
#: Eight data bits and the stop bit are sampled; the start edge is polled.
SAMPLES_PER_FRAME = UART_FRAME_BITS - 1
#: Ideal sample position: the centre of the sender's bit k+1.
IDEAL_CENTRE_BITS = Fraction(3, 2)


def bit_level(value, bit):
    """Level of `bit` in a whole-vector pin value (MSB first), unknown kept."""
    char = value[-1 - bit]
    return int(char) if char in "01" else char


def mark_rises(transitions, initial, bit=MARK_BIT):
    """`(t_ps, edge_ps, previous_level)` for each rise of `uio_out[bit]`.

    `transitions` is the monitor's retained event list (dicts with `pin`,
    `t_ps`, `value`, `edge_ps`); `initial` is the settled `uio_out` level
    before the first of them. A rise whose previous level is not 0 is kept
    with that level so the caller can fail it rather than drop it."""
    rises = []
    level = bit_level(initial, bit)
    for event in transitions:
        if event["pin"] != SAMPLE_PIN:
            continue
        new = bit_level(event["value"], bit)
        if new == 1 and level != 1:
            rises.append((event["t_ps"], event.get("edge_ps"), level))
        if new != level:
            level = new
    return rises


def assign_rises(rises, windows):
    """Split `rises` into consecutive frames by `[lo_ps, hi_ps)` windows."""
    out = []
    for lo_ps, hi_ps in windows:
        out.append([rise for rise in rises if lo_ps <= rise[0] < hi_ps])
    return out


def _num(value):
    """A Fraction as an int when whole (the ps grid) else a float."""
    value = Fraction(value)
    return int(value) if value.denominator == 1 else float(value)


def measure_frame(frame, t_start_ps, rises, clock_period_ps, nominal_bit_period_ps):
    """One received frame's sample timing. Never asserts; returns a dict.

    `frame` carries `label`, `data` and `scale`; `t_start_ps` is the start
    edge as driven; `rises` are this frame's `(t_ps, edge_ps, previous)`
    marks in order; `nominal_bit_period_ps` is the programmed period. The
    sender's bit period is the programmed period times the frame's scale,
    exactly (the model lays its edges out from the same decimal scale, so
    the driven grid is whole ps). An over-limit frame is recorded
    (`within_bound` False) and asserted by the caller only after the whole
    measurement is filed, so its timestamps survive the failure."""
    label = frame.label
    scale = Fraction(str(frame.scale))
    bit_ps = nominal_bit_period_ps * scale
    failures = []
    if len(rises) != SAMPLES_PER_FRAME:
        failures.append(f"{len(rises)} sample marks, expected {SAMPLES_PER_FRAME}")
    samples = []
    for k, (mark_ps, edge_ps, previous) in enumerate(rises[:SAMPLES_PER_FRAME]):
        if previous != 0:
            failures.append(f"sample {k}: the mark rose from {previous!r}, not 0")
        if edge_ps is None:
            failures.append(f"sample {k}: no clk edge observed before its mark at {mark_ps} ps")
            continue
        sample_ps = edge_ps - MARK_AFTER_SAMPLE_CYCLES * clock_period_ps
        position = Fraction(sample_ps - t_start_ps) / bit_ps
        samples.append({
            "bit": k,
            "sample_ps": sample_ps,
            "mark_ps": mark_ps,
            "mark_edge_ps": edge_ps,
            "mark_delay_ps": mark_ps - edge_ps,
            "position_bits": float(position),
            "centre_offset_pct": float(100 * (position - (k + IDEAL_CENTRE_BITS))),
            "inside_bit": (k + 1) < position < (k + 2),
        })
    drift = {
        "drift_ps": None, "drift_pct": None, "schedule_drift_ps": None,
        "schedule_drift_pct": None, "first_sample_offset_pct": None,
        "mark_spacing_ps": None, "within_bound": False,
    }
    result = {"label": label, "payload_hex": f"0x{frame.data:02x}", "scale": frame.scale,
              "sender_bit_period_ps": _num(bit_ps), "t_start_ps": t_start_ps,
              "samples": samples, "failures": failures, **drift}
    if len(samples) != SAMPLES_PER_FRAME:
        return result
    first, last = samples[0], samples[-1]
    span = SAMPLES_PER_FRAME - 1
    # From the pin timestamps: the marks as an observer at uio_out sees them.
    drift_ps = (last["mark_ps"] - first["mark_ps"]) - span * bit_ps
    # From the sampling clock edges: the firmware's own schedule.
    schedule_drift_ps = (last["sample_ps"] - first["sample_ps"]) - span * bit_ps
    mark_spacing = [b["mark_ps"] - a["mark_ps"] for a, b in zip(samples, samples[1:])]
    within = (
        all(s["inside_bit"] for s in samples)
        and 100 * abs(drift_ps) <= MAX_FRAME_DRIFT_PCT * bit_ps
        and 100 * abs(schedule_drift_ps) <= MAX_FRAME_DRIFT_PCT * bit_ps
    )
    result.update({
        "drift_ps": _num(drift_ps),
        "drift_pct": float(100 * abs(drift_ps) / bit_ps),
        "schedule_drift_ps": _num(schedule_drift_ps),
        "schedule_drift_pct": float(100 * abs(schedule_drift_ps) / bit_ps),
        "first_sample_offset_pct": first["centre_offset_pct"],
        "mark_spacing_ps": mark_spacing,
        "within_bound": within,
    })
    return result


def received_byte(transitions, after_ps, before_ps):
    """The `uo_out` value the receivers settle on between two sample marks
    (the byte is emitted two instructions after the last data mark), or
    None. The settled -- last -- value: under routed delay the byte's bits
    reach the pin in different timesteps, so an earlier event can carry a
    partial byte."""
    settled = None
    for event in transitions:
        if event["pin"] == "uo_out" and after_ps < event["t_ps"] < before_ps:
            value = event["value"]
            settled = int(value, 2) if all(c in "01" for c in value) else None
    return settled


def stop_read_high(transitions, mark_ps, clock_period_ps):
    """Whether the stop bit sampled high: the settled `uio_out` level the
    firmware writes when it clears the stop mark carries the framing-error
    flag (its bits too can arrive in different timesteps)."""
    settled = None
    for event in transitions:
        if (event["pin"] == SAMPLE_PIN and mark_ps < event["t_ps"]
                <= mark_ps + 6 * clock_period_ps
                and bit_level(event["value"], MARK_BIT) == 0):
            settled = bit_level(event["value"], FERR_BIT) == 0
    return settled
