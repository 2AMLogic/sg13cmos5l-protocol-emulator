"""Pin-only entry point for the low-speed USB receive bench on a netlist
(issue #913): `verification/cocotb/usb_ls_rx/test_usb_ls_rx.py`, all of its
tests, against a flattened gate-level netlist at zero delay or with SDF.

The bench's RTL-only diagnostics (the engine pin masks, the run mask and the
E1/E2 inbox strobes) have no signal to read on a flattened netlist, so this
module sets `PINS_ONLY`; the RTL request `request-usb-ls-rx.json` does not name
this module and keeps every one of them. No test is skipped: each grades the
report pins (`uo_out`, `uio_out[4:3]`), the report enables and the absence of
drive on D+/D- against the host model, as on RTL.

With the three `PE_ALIGN_*` variables set (from the gds run's own SDC, see
`sdf_alignment.py`) the load and line stimulus is applied the SDC input delay
after each `clk` pin edge, the report pins are read at the observe point
(`sdf_protocol_alignment.observe_offset_ps`, earlier than the SDC sample
point), and every output transition is timestamped: one that is not strictly
before the observe point fails the capture. `PE_SDF_PROTOCOL_REPORT` names the
JSON report of those measurements.
"""

from __future__ import annotations


import sdf_protocol_alignment as align
import test_usb_ls_rx as entry

bench = entry._MOD
bench.PINS_ONLY = True

for _name, _obj in vars(entry).items():
    if _name.startswith("test_"):
        globals()[_name] = _obj
del _name, _obj

if align.ALIGNMENT is not None:
    align._quiet_kill_warning()
    PERIOD_PS, DRIVE_PS, SAMPLE_PS = align.ALIGNMENT
    OBSERVE_PS = align.observe_offset_ps(align.ALIGNMENT)
    if round(bench.CLK_NS * 1000) != PERIOD_PS:
        raise RuntimeError(f"bench clock {bench.CLK_NS} ns != SDC period {PERIOD_PS} ps")
    bench.DRIVE_OFFSET_NS = DRIVE_PS / 1000
    bench.OBSERVE_OFFSET_NS = OBSERVE_PS / 1000
    # ui_in -> uo_out is a combinational path through the pads; 4 ns per step
    # leaves the next load step 13 ns after the edge, and every bank's CRC is
    # itself the check that the load was captured correctly.
    bench.CRC_SETTLE_NS = 4

    REPORT = align.ProtocolReport("usb_ls_rx", bench.__name__, align.ALIGNMENT, OBSERVE_PS)
    _run_waveform = bench.run_waveform

    async def monitored_run_waveform(dut, wave, *args, **kwargs):
        monitor = align.PinDelayMonitor(dut, OBSERVE_PS, SAMPLE_PS).start()
        try:
            rep = await _run_waveform(dut, wave, *args, **kwargs)
        finally:
            monitor.stop()
        REPORT.add_capture(rep.cycles, monitor)
        enable_changes = monitor.stats["uio_oe"][0]
        assert enable_changes == 0, f"uio_oe changed {enable_changes} time(s) during receive capture"
        assert not monitor.violations, (
            f"{len(monitor.violations)} output transition(s) not before the observe point: "
            f"{monitor.violations[:5]}")
        return rep

    bench.run_waveform = monitored_run_waveform
