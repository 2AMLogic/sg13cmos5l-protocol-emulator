/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Passive probe on `tb_icepi_zero_twoboard` for the demo's run log
 * (scripts/export_follow_demo_run_log.py, issue #898). A second top module:
 * it only reads, and writes one line to `+PROBE=<path>` whenever a probed value
 * changes. Columns:
 *   t_ns  lanes A->B (as they arrive at B)  lanes B->A (as they arrive at A)
 *   A's switch marker  A running  A's result pins uo[1:0]  B's status pins uo[3:0]
 *   B's write strobe into Engine 2's program memory
 */

`timescale 1ns / 1ps
`default_nettype none

module tb_follow_probe;

  reg [2047:0] path;
  integer fd = 0;

  wire [13:0] probed = {
      tb_icepi_zero_twoboard.u_board_b.peer_lane_in,
      tb_icepi_zero_twoboard.u_board_a.peer_lane_in,
      tb_icepi_zero_twoboard.u_board_a.switch_marker_out === 1'b1,
      tb_icepi_zero_twoboard.u_board_a.dut_in_run === 1'b1,
      tb_icepi_zero_twoboard.u_board_a.dut_uo_out[1:0],
      tb_icepi_zero_twoboard.u_board_b.u_dut.sec_pm_we_2 === 1'b1,
      1'b0
  };
  wire [3:0] b_status = tb_icepi_zero_twoboard.u_board_b.dut_active
      ? tb_icepi_zero_twoboard.u_board_b.dut_uo_out[3:0] : 4'h0;

  initial begin
    if ($value$plusargs("PROBE=%s", path)) fd = $fopen(path, "w");
  end

  always @(probed or b_status) begin
    if (fd != 0 && ^{probed, b_status} !== 1'bx) begin
      $fdisplay(fd, "%0d %h %h %b %b %h %h %b", $time, probed[13:10], probed[9:6], probed[5],
                probed[4], probed[3:2], b_status, probed[1]);
    end
  end

endmodule

`default_nettype wire
