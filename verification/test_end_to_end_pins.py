"""Run with cocotb 2.1 and Icarus: python3 verification/test_end_to_end_pins.py."""

from pathlib import Path
from tempfile import TemporaryDirectory

import cocotb
from cocotb.triggers import Timer


@cocotb.test()
async def close_transitions(dut):
    import sdf_protocol_end_to_end as wrapper

    board = wrapper.PinBoard(dut, b"0")
    watcher = cocotb.start_soon(board._watch_enables())
    monitor = wrapper.start_pin_monitor(dut)
    await Timer(20, unit="ns")
    try:
        wrapper.finish_pin_monitor(board, monitor)
    except AssertionError as error:
        assert "16300 ps" in str(error), error
    else:
        raise AssertionError("the late enable passed the sample deadline")
    assert wrapper.REPORT.doc["captures"] == 1
    assert wrapper.REPORT.doc["contract_violation_count"] == 1
    assert monitor.stats["uio_out"][3] == 15600
    assert monitor.stats["uio_oe"] == (4, 0, 2300, 16300)
    assert board.bus_drives() == [(3.3, "00100000")], board.enables
    try:
        board.assert_bus_undriven(until_ns=4)
    except AssertionError as error:
        assert "3.3" in str(error), error
    else:
        raise AssertionError("the sub-nanosecond bus drive went unseen")
    assert board.row_unknown() == [(4.5, "X0000000")]

    # After the load: W1 enabled, then a 0.4 ns W2 pulse the settled board
    # reads never see. The allowed-mask check reads the enable history.
    board.enables[:] = [(20.0, "00000000")]
    await Timer(12, unit="ns")
    board.events = [{"t_ns": 25.0, "edge": 1, "uio_oe": 0x20, "uio_out": 0x20}]
    board.marks["first_tx_drive"] = 1
    assert [v for _, v in board.enables[1:]] == ["00100000", "01100000", "00100000"], board.enables
    try:
        wrapper.check_pin_contract(board, None, load_end_ns=22, idle_high=True)
    except AssertionError as error:
        assert "01100000" in str(error), error
    else:
        raise AssertionError("the post-load W2 pulse passed the pin contract")
    watcher.cancel()


@cocotb.test()
async def first_mode_edge(dut):
    """Output changes on both sides of the end of power_up share edge 0."""
    import sdf_protocol_end_to_end as wrapper

    async def outputs():
        from cocotb.triggers import RisingEdge

        await RisingEdge(dut.rst_n)
        await RisingEdge(dut.clk)
        await Timer(3, unit="ns")
        dut.uo_out.value = 1
        await Timer(4488, unit="ps")
        dut.uo_out.value = 3

    wrapper.start_clock(dut)
    board = wrapper.PinBoard(dut, b"0")
    changes = cocotb.start_soon(outputs())
    async with wrapper.bench.Running(board):
        await changes
        await Timer(1, unit="ps")
        monitor = board.pin_monitor
        assert monitor.last_edge_ps == round(board.t_edge0_ns * 1000)
        assert monitor.stats["uo_out"] == (2, 0, 3000, 7488)
        wrapper.finish_pin_monitor(board, monitor)


if __name__ == "__main__":
    from cocotb_tools.check_results import get_results
    from cocotb_tools.runner import get_runner

    with TemporaryDirectory() as tmp:
        source = Path(tmp) / "pins.v"
        source.write_text("""`timescale 1ns/1ps
module pins;
    reg clk = 0, rst_n = 0, ena = 0;
    reg [7:0] ui_in = 0;
    reg [7:0] uio_out = 0, uio_oe = 0, uo_out = 0, uio_in = 0;
    initial begin
        #1 clk = 1;
        #2.3 uio_oe = 32;
        #0.4 uio_oe = 0;
        #0.8 uio_oe = 8'bx0000000;
        #12.1 uio_out = 1;
        #0.7 uio_oe = 1;
        #7.9 uio_oe = 32;   // t = 25 ns: W1 enabled after the load
        #5 uio_oe = 96;     // W2 as well, for 0.4 ns
        #0.4 uio_oe = 32;
    end
endmodule
""")
        runner = get_runner("icarus")
        runner.build(sources=[source], hdl_toplevel="pins", build_dir=tmp)
        result = runner.test(hdl_toplevel="pins", test_module=Path(__file__).stem,
                             build_dir=tmp, extra_env={"PE_ALIGN_CLK_PERIOD_NS": "20",
                                                       "PE_ALIGN_DRIVE_OFFSET_NS": "4",
                                                       "PE_ALIGN_SAMPLE_OFFSET_NS": "16"})
        assert get_results(result) == (2, 0)
