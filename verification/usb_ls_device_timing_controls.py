"""Two deliberately mistimed ACK packets through the EP0 host's normal pins."""
import json
import os
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

import test_usb_ls_device as device


async def check_mistimed_ack(dut, kind, wait):
    # A test-only E0 grants E2 the pair and starts its real ACK transmitter
    # on the host's EOP J. Only the response delay changes between controls.
    source = f"""
        LDI R0, 0xA0
        WCTL ENG_CTRL, R0
        LDI R0, 3
        WCTL PIN_UIO_MASK, R0
        LDI R0, 2
        WCTL MBOX_STATUS, R0
        LDI R0, 5
        WCTL ENG_CTRL, R0
        LDI R1, 3
idle:
        IN R0, UIO_IN
        AND R0, R1
        BZ idle
se0:
        IN R0, UIO_IN
        AND R0, R1
        BNZ se0
return_j:
        IN R0, UIO_IN
        AND R0, R1
        BZ return_j
        WAIT {wait}
        LDI R0, 0xE0
        WCTL MBOX_DATA, R0
        WAIT 18
        LDI R0, 0
        WCTL MBOX_DATA, R0
done:
        JMP done
    """
    banks = {0: device.asm.assemble_text(source).words,
             2: device.parse_hex_image(device.PROGRAMS[2].with_suffix(".hex"))}
    for ui, uio, rst, ena in device.loadseq.generate_multibank_steps(banks):
        dut.ui_in.value, dut.uio_in.value = ui, uio
        dut.rst_n.value, dut.ena.value = rst, ena
        await RisingEdge(dut.clk)
        await device.delay(4)

    host = device.Host(dut)
    try:
        await device.delay(500)
        try:
            await host.exchange(device.token(9, 0), 2)
        except AssertionError as exc:
            assert str(exc).startswith(kind + " first K"), str(exc)
            message = str(exc).splitlines()[0]
        else:
            raise AssertionError(f"host accepted {kind} ACK")
        assert host.oe_events[-1][1] == 0
        trace = host.resolved_reply(host.oe_events[-1][0])
        first_k = next(t for t, dp, dm in trace if dp and not dm)
        host.pads.assert_no_contention()
        dut._log.info("Injected ACK rejected at the pins: %s", message)
        return dict(delay_operand=wait, host_j_ns=host.host_j, first_k_ns=first_k,
                    turnaround_ns=first_k - host.host_j, assertion=message)
    finally:
        host.watcher.cancel()
        host.pads.stop()


@cocotb.test()
async def test_first_k_controls(dut):
    Clock(dut.clk, 20, unit="ns", impl="gpi").start()
    report = {}
    for kind, wait in (("early", 12), ("late", 185)):
        report[kind] = await check_mistimed_ack(dut, kind, wait)
    if path := os.environ.get("PE_USB_DEVICE_REPORT"):
        Path(path).write_text(json.dumps(report, indent=2) + "\n")
