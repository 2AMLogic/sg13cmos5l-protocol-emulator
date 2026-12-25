/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Bench-only verification wrapper for `verification/test_classifier_contest_rtl.py`
 * (issue #869, epic #862 phase 2).
 *
 * Generates the 20 ns (50 MHz) reference clock natively inside Icarus Verilog,
 * instantiates `tt_um_2amlogic_protocol_emulator` completely unmodified, captures
 * cycle-exact `WCTL MBOX_DATA` timestamps and answer bytes independently for
 * Engine 1 and Engine 2 so both `classify_rules.hex` and `classify_learned.hex`
 * execute simultaneously on the same single pass over all 1,400 frozen `--split
 * test` waveforms, and monitors `uio_oe[7:4]` plus Engine 1/2 `uio_dir` and
 * `uio_od` continuously at 1-ps simulator resolution.
 */

`timescale 1ns/1ps
`default_nettype none

module classifier_contest_top (
    output reg         clk,
    input  wire        rst_n,
    input  wire        ena,
    input  wire [7:0]  ui_in,
    input  wire [7:0]  uio_in,
    output wire [7:0]  uo_out,
    output wire [7:0]  uio_out,
    output wire [7:0]  uio_oe,
    input  wire        bus_monitor_en,
    input  wire        bus_monitor_clear,
    output reg         bus_violation,
    output wire        pair_active,
    output reg         eng1_committed,
    output reg  [7:0]  eng1_ans_byte,
    output reg  [63:0] eng1_commit_ns,
    output reg         eng2_committed,
    output reg  [7:0]  eng2_ans_byte,
    output reg  [63:0] eng2_commit_ns,
    output wire        both_committed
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

  wire [7:0] eng1_dir_w = u_dut.u_eng1_core.uio_dir;
  wire [7:0] eng1_od_w  = u_dut.u_eng1_core.uio_od;
  wire [7:0] eng2_dir_w = u_dut.u_eng2_core.uio_dir;
  wire [7:0] eng2_od_w  = u_dut.u_eng2_core.uio_od;

  wire bus_bad_now = ((uio_oe & 8'hF0) !== 8'h00) ||
                     (eng1_dir_w !== 8'h00) ||
                     (eng1_od_w  !== 8'h00) ||
                     (eng2_dir_w !== 8'h00) ||
                     (eng2_od_w  !== 8'h00);

  initial bus_violation = 1'b0;
  always @(bus_monitor_en or bus_monitor_clear or bus_bad_now or
           uio_oe or eng1_dir_w or eng1_od_w or eng2_dir_w or eng2_od_w) begin
    if (bus_monitor_clear) begin
      bus_violation = 1'b0;
    end else if (bus_monitor_en && bus_bad_now) begin
      bus_violation = 1'b1;
    end
  end

  assign pair_active = (rst_n === 1'b1) &&
                       (u_dut.run_phase === 1'b1) &&
                       (u_dut.eng_run_mask[2:1] === 2'b11);
  assign both_committed = eng1_committed && eng2_committed;

  reg [31:0] edge_counter;

  initial begin
    edge_counter   = 32'd1;
    eng1_committed = 1'b0;
    eng1_ans_byte  = 8'h00;
    eng1_commit_ns = 64'd0;
    eng2_committed = 1'b0;
    eng2_ans_byte  = 8'h00;
    eng2_commit_ns = 64'd0;
  end

  always @(posedge clk) begin
    if (!pair_active) begin
      edge_counter   <= 32'd1;
      eng1_committed <= 1'b0;
      eng1_ans_byte  <= 8'h00;
      eng1_commit_ns <= 64'd0;
      eng2_committed <= 1'b0;
      eng2_ans_byte  <= 8'h00;
      eng2_commit_ns <= 64'd0;
    end else begin
      edge_counter <= edge_counter + 32'd1;
      if (!eng1_committed && u_dut.mbox_w1 && (u_dut.mbox_dest_1 == 2'd0)) begin
        eng1_committed <= 1'b1;
        eng1_ans_byte  <= u_dut.eng1_wdata;
        eng1_commit_ns <= {32'd0, edge_counter} * 64'd20;
      end
      if (!eng2_committed && u_dut.mbox_w2 && (u_dut.mbox_dest_2 == 2'd0)) begin
        eng2_committed <= 1'b1;
        eng2_ans_byte  <= u_dut.eng2_wdata;
        eng2_commit_ns <= {32'd0, edge_counter} * 64'd20;
      end
    end
  end

endmodule

`default_nettype wire
