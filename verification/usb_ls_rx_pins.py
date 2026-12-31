"""Pin-only entry point for the low-speed USB receive bench on a netlist
(issue #913): `verification/cocotb/usb_ls_rx/test_usb_ls_rx.py`, all of its
tests, against a flattened gate-level netlist at zero delay or with SDF.

The bench's RTL-only diagnostics (the engine pin masks, the run mask and the
E1/E2 inbox strobes) have no signal to read on a flattened netlist, so this
module sets `PINS_ONLY`; the RTL request `request-usb-ls-rx.json` does not name
this module and keeps every one of them. No test is skipped: each grades the
report pins (`uo_out`, `uio_out[4:3]`), the report enables and the absence of
drive on D+/D- against the host model, as on RTL.

The three `PE_ALIGN_*` offsets come from the routed SDC scaled to 50 MHz.
A prerecorded host drives at +4 ns. A separate coroutine reads the report
pins at the +16 ns output deadline. Every transition must strictly precede
that deadline. Any change in the enable mask during reception also fails the
capture. `PE_SDF_PROTOCOL_REPORT` names the JSON report of those measurements.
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
    # No output feeds the host waveform. Unlike a responding peer, it needs
    # no read-to-drive interval. Check the reports at the SDC sample point.
    if not 0 <= DRIVE_PS < SAMPLE_PS < PERIOD_PS:
        raise RuntimeError(f"invalid USB timing alignment {align.ALIGNMENT}")
    OBSERVE_PS = SAMPLE_PS
    if round(bench.CLK_NS * 1000) != PERIOD_PS:
        raise RuntimeError(f"bench clock {bench.CLK_NS} ns != SDC period {PERIOD_PS} ps")
    bench.DRIVE_OFFSET_NS = DRIVE_PS / 1000
    bench.OBSERVE_OFFSET_NS = OBSERVE_PS / 1000
    # ui_in[1] already selects the low byte during the serial shift.
    # load_banks waits 1 ns from the +4 ns drive point. Read at +7.5 ns,
    # then give the high-byte mux 5.5 ns (4 ns missed slow-corner bits).
    # Keep the next load drive at +13 ns. At 50 MHz the extracted slow
    # paths need 7.222 ns for CRC, 5.330 ns for the mux, and 6.843 ns of
    # setup before the next clock, including derating and clock uncertainty.
    bench.CRC_LOW_SETTLE_NS = 2.5
    bench.CRC_HIGH_SETTLE_NS = 5.5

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
