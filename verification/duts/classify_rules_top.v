/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Bench-only verification wrapper for `verification/test_firmware_classify_rules.py`
 * (issue #867, epic #862 phase 2). Generates the 20 ns (50 MHz) reference clock
 * natively inside Icarus Verilog so replaying all 1,400 `--split test` bus
 * traces (~78.8M clock cycles) in one compiled cocotb run avoids 157M per-edge
 * Python VPI clock callbacks while keeping `src/tt_um_2amlogic_protocol_emulator.v`
 * completely unmodified.
 */

`timescale 1ns/1ps
`default_nettype none

module classify_rules_top (
    output reg        clk,
    input  wire       rst_n,
    input  wire       ena,
    input  wire [7:0] ui_in,
    input  wire [7:0] uio_in,
    output wire [7:0] uo_out,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe
);

  initial clk = 1'b0;
  always #10.0 clk = ~clk;

  tt_um_2amlogic_protocol_emulator u_dut (
      .ui_in   (ui_in),
      .uo_out  (uo_out),
      .uio_in  (uio_in),
      .uio_out (uio_out),
      .uio_oe  (uio_oe),
      .ena     (ena),
      .clk     (clk),
      .rst_n   (rst_n)
  );

endmodule

`default_nettype wire
