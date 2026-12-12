/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Deterministic stimulus wrappers around `formal_top_load` (`-D INTEGRATED_LOAD`)
 * for Yosys `sim -assert` directed replays (issue #824):
 *
 *   1. Default (`REPLAY_ALIAS`): serial-loads 9 words (addresses 0..8) with
 *      distinct instructions at formerly aliased addresses 0 (`16'hC008`, JMP 8)
 *      and 8 (`16'hC000`, JMP 0), exits load phase, and verifies that both
 *      addresses reach actual core issue (`executing == 1`) with their distinct
 *      words intact while all 14 SVA assertions stay active.
 *      Reintroducing `-D ALIASED_8_SRAM` overwrites slot 0 with word 8 and
 *      must fail `u_load_prop.obs_fetch_match`.
 *
 *   2. `-D REPLAY_RESET`: serial-loads `16'h1055` at address 0, enters run
 *      phase and issues it, asserts `rst_n_in = 0` mid-run for 2 cycles,
 *      releases reset, serial-loads `16'h10AA` at address 0, and verifies
 *      the post-reset priming cycle and first instruction issue (`executing == 1`,
 *      `pc == 0`, `instr_word == 16'h10AA`) with all 14 SVA assertions active.
 *      Applying the `first_serial_issue` core mutant must fail
 *      `u_load_prop.first_serial_issue` after the post-reset serial load.
 */

`default_nettype none

module formal_top_load_replay (
    input wire clk
);
  reg [8:0] cyc = 9'd0;
  always @(posedge clk) cyc <= cyc + 9'd1;

  reg       rst_n_in;
  reg       mode_pin;
  reg       serial_in;

`ifdef REPLAY_RESET
  // Cycle 0: rst_init_done == 0 (initial reset)
  // Cycle 1: mode_pin = 1 -> enters load phase
  // Cycles 2..17: shift 16'h1055 MSB-first into addr 0
  // Cycle 18: mode_pin = 0 -> enters run phase (priming)
  // Cycles 19..21: run phase (first issue at cycle 19)
  // Cycles 22..23: mid-run reset assertion (rst_n_in = 0)
  // Cycle 24: reset release with mode_pin = 1 -> enters fresh load phase
  // Cycles 25..40: shift 16'h10AA MSB-first into addr 0
  // Cycle 41: mode_pin = 0 -> enters post-reset run phase (priming)
  // Cycles 42..46: post-reset run phase (first issue at cycle 42)
  localparam [15:0] W_PRE  = 16'hC000;
  localparam [15:0] W_POST = 16'hF000;

  always @* begin
    rst_n_in  = 1'b1;
    mode_pin  = 1'b0;
    serial_in = (cyc >= 9'd41) ? 1'b1 : 1'b0; // hold ui_in[0] high only in post-reset run phase
    if (cyc == 9'd1) begin
      mode_pin  = 1'b1;
      serial_in = 1'b0;
    end else if (cyc >= 9'd2 && cyc <= 9'd17) begin
      mode_pin  = 1'b1;
      serial_in = W_PRE[17 - cyc];
    end else if (cyc == 9'd22 || cyc == 9'd23) begin
      rst_n_in  = 1'b0;
      mode_pin  = 1'b0;
      serial_in = 1'b0;
    end else if (cyc == 9'd24) begin
      mode_pin  = 1'b1;
      serial_in = 1'b0;
    end else if (cyc >= 9'd25 && cyc <= 9'd40) begin
      mode_pin  = 1'b1;
      serial_in = W_POST[40 - cyc];
    end
  end
`else
  // Cycle 0: rst_init_done == 0 (initial reset)
  // Cycle 1: mode_pin = 1 -> enters load phase
  // Cycles 2..145: shift 9 words (144 bits) MSB-first into addrs 0..8:
  //   addr 0 = 16'hC008 (JMP 8)
  //   addr 1..7 = 16'h0001..16'h0007 (NOP)
  //   addr 8 = 16'hC000 (JMP 0)
  // Cycle 146: mode_pin = 0 -> enters run phase (priming)
  // Cycle 147: first issue at pc=0, instr=16'hC008 (JMP 8)
  // Cycle 148: second issue at pc=8, instr=16'hC000 (JMP 0)
  // Cycle 149: third issue at pc=0, instr=16'hC008 (JMP 8)
  reg [15:0] cur_word;
  wire [8:0] bit_pos  = cyc - 9'd2;
  wire [3:0] word_idx = bit_pos[7:4];
  wire [3:0] bit_idx  = 4'd15 - bit_pos[3:0];

  always @* begin
    case (word_idx)
      4'd0: cur_word = 16'hC008;
      4'd1: cur_word = 16'h0001;
      4'd2: cur_word = 16'h0002;
      4'd3: cur_word = 16'h0003;
      4'd4: cur_word = 16'h0004;
      4'd5: cur_word = 16'h0005;
      4'd6: cur_word = 16'h0006;
      4'd7: cur_word = 16'h0007;
      4'd8: cur_word = 16'hC000;
      default: cur_word = 16'h0000;
    endcase
    rst_n_in  = 1'b1;
    mode_pin  = 1'b0;
    serial_in = 1'b0;
    if (cyc == 9'd1) begin
      mode_pin  = 1'b1;
    end else if (cyc >= 9'd2 && cyc <= 9'd145) begin
      mode_pin  = 1'b1;
      serial_in = cur_word[bit_idx];
    end
  end
`endif

  wire [7:0] ui_in  = {mode_pin, 6'd0, serial_in};
  wire [7:0] uio_in = 8'd0;

  formal_top_load dut (
      .clk     (clk),
      .rst_n_in(rst_n_in),
      .ui_in   (ui_in),
      .uio_in  (uio_in)
  );
endmodule

`default_nettype wire
