"""Pin-level smoke gate for the example library. Full run: firmware/examples/protocols/rtl.py."""
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

from repo_root import find_repo_root
from test_protocol_emulator import load_program

sys.path.insert(0, str(find_repo_root(__file__) / "firmware/examples/protocols"))
from engine import Trace
from lab import GROUPS, inventory, verify
from rtl import compare


@cocotb.test()
async def examples_on_the_pins(dut):
    """Run the short cases in Icarus, including caller-controlled input stalls."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    ran = []
    for group in GROUPS:
        entries, cases = inventory(group)
        for name, case in cases.items():
            if case.cycles > 12_000:
                continue
            words = entries[name.split(".")[0]].words()
            expected, _ = verify(words, case)
            await load_program(dut, words)
            await Timer(1, unit="ns")
            events = []
            for edge in range(case.cycles + 1):
                pins = tuple(int(x.value) for x in (dut.uo_out, dut.uio_out, dut.uio_oe))
                if not events or events[-1][1:] != pins:
                    events.append((edge, *pins))
                if edge == case.cycles:
                    break
                if edge == 0 and 0 in case.inputs:
                    dut.ui_in.value, dut.uio_in.value = case.inputs[0]
                if edge + 1 in case.inputs:
                    dut.ui_in.value, dut.uio_in.value = case.inputs[edge + 1]
                await RisingEdge(dut.clk)
                await Timer(1, unit="ns")
            actual = Trace(events)
            compare(expected, actual)
            case.check(actual)
            ran.append(name)
            dut._log.info("pin check passed: %s", name)
    assert {"gpib.stall", "hpil", "spacewire", "dshot600", "spdif"} <= set(ran)
