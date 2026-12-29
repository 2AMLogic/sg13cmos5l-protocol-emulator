"""Post-layout entry point for the 10BASE-T transmit bench (issue #877),
plus the TD+/TD- skew and edge-error measurement.

Runs `test_multi_engine_eth_10bt.py`'s tests, byte-unchanged, against the
routed netlist with SDF back-annotated delays: both images
(`eth_10bt_{p,n}.asm`) in lockstep on Engines 0 and 1, the frame decoded by
the independent receiver, the five mutants rejected. Named only by
`flow/run-post-layout-sdf.sh --suite protocols`; no RTL request names it.

Clock. This protocol does not run at the SDC's period. The gds run's SDC
says 20 ns; the shipped layout was closed at 16.667 ns (60 MHz) in post-route
STA without re-routing (`verification/records/librelane-corner-timing/records/20261224-075836-a6c2ee3.md`),
which makes a half-bit exactly 3 cycles. `flow/run-post-layout-sdf-eth-10bt.sh`
therefore hands this protocol the period `flow/post_layout_eth_10bt.py`
declares for it (the bench's own even-picosecond 16,666 ps) with the SDC's
4 ns input and output delays unchanged, and this wrapper fails if the period
is anything else. Drive/sample alignment is otherwise the shared one
(`sdf_protocol_alignment`).

Patched when `PE_ALIGN_*` is set:

- the bench's `RisingEdge`, to the drive point (SDC input delay): its own
  `load` drives the two-bank serial load sequence right after each edge, so
  that is where the edge now returns;
- the bench's `next_burst`, to `aligned_next_burst` below: the same loop,
  read at the SDC *sample point* (`period - output delay`) instead of in the
  clk edge's own step, where a routed output still carries the previous
  cycle. The bench has no reactive peripheral, so unlike the other protocol
  benches it owes the earlier observe point (input delay - 1 ns) nothing:
  STA lets `uo_out[0]` take 6.86 ns at the slow corner. The contract it does
  owe is that every transition has reached the pin by the sample point it is
  read at, and a `PinDelayMonitor` fails the capture on any that has not.

Skew. The monitor retains the raw transition time and launching clk pin edge
of every `uo_out`, `uio_out` and `uio_oe` change. The raw times are never
fed to `decode()`: any skew is an intermediate pair state the receiver
rejects. The decode grades the per-cycle sample grid, which is how the RTL
bench grades it; the raw times go to `verification/sdf_td_skew.py`, which
pairs the TD+ (`uo_out[0]`) and TD- (`uio_out[0]`) changes one clk edge
launched and measures their skew, holds every transition inside the burst
to that pairing (one line alone may move only where the pair leaves or
returns to idle), and measures each line's error from the 50 ns grid. The
wrapper's own test files all of it under `measurements` in the protocol
report, next to the STA bound of the corner (`PE_SDF_CORNER`, exported by the
runner), and asserts the frame decoded and the skew is within that bound: a
measurement above it is a finding (STA and the back-annotated simulation
disagree), recorded in the report before the assertion fails.

Stated limits: inside the `tt_um_*` boundary only -- no Tiny Tapeout mux,
pads, package, board, transformer or link partner; no edge rate, jitter or
analog level. The SRAM macro is the zero-delay FUNCTIONAL model and the uio
pad model is zero-delay, as for every protocol in this suite.
"""

import os

import cocotb
from cocotb.clock import Clock
from cocotb.simtime import get_sim_time
from cocotb.triggers import ReadOnly, RisingEdge, Timer

import sdf_alignment
import sdf_protocol_alignment as _align
import test_multi_engine_eth_10bt as bench
from reference_models.ethernet_10bt import HALF_BIT_PS, decode, udp_payload
from sdf_td_skew import td_measurement

PROTOCOL = "eth_10bt"

#: The largest possible TD+/TD- skew inside the tile, in ps, per PVT corner:
#: the "Largest possible skew" column of the post-route STA record (the
#: slowest path to one pin against the fastest to the other, every path,
#: both edges) at the 16.667 ns period this bench runs. An upper bound, not
#: a prediction. It stops at the tile boundary.
STA_SKEW_BOUND_PS = {
    "nom_slow_1p08V_125C": 4_540,
    "nom_typ_1p20V_25C": 4_310,
    "nom_fast_1p32V_m40C": 4_160,
}
STA_RECORD = "verification/records/librelane-corner-timing/records/20261224-075836-a6c2ee3.md"

#: The SDF corner the runner exported for this run (`PE_SDF_CORNER`); it
#: selects the STA bound. Unset, no bound is named and none is claimed.
ENV_CORNER = "PE_SDF_CORNER"
CORNER = os.environ.get(ENV_CORNER) or None

MEASUREMENT = "eth_10bt_td_skew"

if _align.ALIGNMENT is not None and _align.ALIGNMENT[0] != bench.CLK_PS:
    raise RuntimeError(
        f"sdf_protocol_eth_10bt: the alignment period is {_align.ALIGNMENT[0]} ps but the bench's "
        f"clock is {bench.CLK_PS} ps: this protocol runs at 60 MHz (the period flow/"
        "post_layout_eth_10bt.py declares for it), not at the SDC's 20 ns default"
    )

REPORT = _align.install(PROTOCOL, bench, ())
if _align.ALIGNMENT is not None:
    # The report's observe point is where this bench reads, the SDC sample
    # point; `install` names the other benches' drive-minus-1 ns by default.
    REPORT.doc["alignment_ps"]["observe_offset"] = _align.ALIGNMENT[2]
TESTS = _align.register(bench, globals())

#: The most recent burst's retained monitor; the wrapper's own test grades it.
_LAST_CAPTURE = None


async def _settled_at_sample():
    """Advance to the SDC sample point of the last clk pin edge the bench's
    aligned `RisingEdge` saw: the load's MODE-drop edge, whose `pm_crc ->
    core_uo_out` switchover must settle before the burst is watched, or the
    edge the bench waited for after the previous burst."""
    last_edge = getattr(sdf_alignment, "_last_edge_ps", None)
    if last_edge is not None:
        remaining = round(last_edge) + _align.ALIGNMENT[2] - round(get_sim_time("ps"))
        if remaining > 0:
            await Timer(remaining, unit="ps")


async def aligned_next_burst(dut, limit=6000):
    """The bench's `next_burst` on the routed netlist (see the module
    docstring): the same loop and the same `(cycle * 50 ns // 3, TD+, TD-)`
    entries, read at the SDC sample point, with every output change of the
    burst timestamped against its launching clk edge. The capture is filed
    before anything can fail."""
    global _LAST_CAPTURE
    aligned = _align.ALIGNMENT is not None
    if aligned:
        await _settled_at_sample()
        sample = _align.ALIGNMENT[2]
        observe = sample
    else:
        sample = observe = None  # retention only: no sample point unaligned
    monitor = _align.PinDelayMonitor(dut, observe, sample, retain=True).start()
    changes, previous = [], (0, 0)
    cycles = 0
    try:
        for cycle in range(limit):
            await RisingEdge(dut.clk)
            if aligned:
                await Timer(sample, unit="ps")
            await ReadOnly()
            cycles = cycle + 1
            if cycle < 4:
                continue
            pair = (int(dut.uo_out.value) >> bench.P_BIT & 1,
                    (int(dut.uio_out.value) & int(dut.uio_oe.value)) >> bench.N_BIT & 1)
            if pair != previous:
                changes.append((cycle * HALF_BIT_PS // bench.CYCLES_PER_HALF_BIT, *pair))
                previous = pair
                if pair == (0, 0):
                    break
    finally:
        monitor.stop()
        _LAST_CAPTURE = monitor
        REPORT.add_capture(cycles, monitor)
    assert not monitor.violations, (
        f"{len(monitor.violations)} output transition(s) did not settle before the SDC sample "
        f"point ({sample} ps after the clk edge): {monitor.violations[:5]}"
    )
    await bench.RisingEdge(dut.clk)
    return changes


# In both modes the capture is this wrapper's (unaligned, it retains only:
# no sample point, no contract); the load's drive point moves only aligned.
bench.next_burst = aligned_next_burst
if _align.ALIGNMENT is not None:
    # The load phase drives right after each `RisingEdge`: at the SDC input delay.
    bench.RisingEdge = sdf_alignment.aligned_rising_edge


@cocotb.test()
async def test_td_skew_and_edge_error_in_time_units(dut):
    """Issue #877: the golden burst on the routed netlist, decoded by the
    independent receiver from the per-cycle sample grid, with the TD+/TD-
    skew of every clk-edge-launched pair measured in picoseconds from the raw
    pin transitions and held to the STA bound of the corner, every transition
    inside the burst held to that pairing, and each line's error from the
    50 ns grid held to the receiver's own tolerance."""
    cocotb.start_soon(Clock(dut.clk, bench.CLK_PS, unit="ps").start())
    changes = await bench.run_burst(dut, bench.SOURCES)
    octets, worst = decode(changes)
    port, payload = udp_payload(octets)
    aligned = _align.ALIGNMENT is not None
    clock_period_ps = _align.ALIGNMENT[0] if aligned else bench.CLK_PS
    if aligned:
        assert CORNER in STA_SKEW_BOUND_PS, (
            f"sdf_protocol_eth_10bt: corner {CORNER!r} ({ENV_CORNER}) has no STA skew bound here; "
            f"known: {sorted(STA_SKEW_BOUND_PS)}"
        )
    measurement = td_measurement(
        _LAST_CAPTURE.transitions,
        clock_period_ps=clock_period_ps,
        cycles_per_half_bit=bench.CYCLES_PER_HALF_BIT,
        corner=CORNER,
        sta_bound_ps=None if CORNER is None else STA_SKEW_BOUND_PS.get(CORNER),
        sta_record=STA_RECORD,
    )
    measurement["aligned"] = aligned
    measurement["decoded"] = {
        "octets": len(octets), "udp_port": port, "payload_hex": payload.hex(),
        "worst_cycle_grid_edge_error_ps": worst,
    }
    REPORT.add_measurement(MEASUREMENT, measurement)
    dut._log.info(
        "TD+/TD- skew: max %s ps over %d pair(s) at %s (STA bound %s ps, record %s); edge error "
        "50 ns grid %s ps, clock grid %s ps; frame %s, UDP port %s, payload %r",
        measurement.get("max_skew_ps"), len(measurement["pairs"]),
        measurement.get("max_skew_at"), measurement["sta_bound_ps"], CORNER,
        measurement["edge_error_50ns_ps"], measurement["edge_error_clock_ps"],
        octets.hex(), port, payload,
    )
    assert len(octets) == 64 and payload == b"HELLO JANE STREET!", (
        f"the routed burst decoded {len(octets)} octets, payload {payload!r}"
    )
    assert not measurement["failures"], (
        f"TD+/TD- pairing or edge timing: {measurement['failures']}; the measurement is "
        "recorded in the protocol report"
    )
    if aligned:
        assert measurement["within_sta_bound"], (
            f"FINDING: TD+/TD- skew {measurement['max_skew_ps']} ps at corner {CORNER} is above "
            f"the STA bound {measurement['sta_bound_ps']} ps ({STA_RECORD}): STA and the "
            "back-annotated simulation disagree; the measurement is recorded in the protocol report"
        )
