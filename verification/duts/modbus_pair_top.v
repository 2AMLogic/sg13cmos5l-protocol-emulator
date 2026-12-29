/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Two copies of the chip on one simulated RS-485 cable (issue #893, epic
 * #888 phase 2): a bench-only wrapper that instantiates
 * `tt_um_2amlogic_protocol_emulator` twice with nothing shared -- each copy
 * has its own clock, reset, load pins and outputs, so the bench can release
 * them at different times and stop one while the other keeps running, the
 * way two boards will. The cable itself -- chip A's server image on DR
 * 0010's Modbus pins (`uo_out[0]` TX, `uo_out[1]` DE) gated onto chip B's
 * bus-row RX `uio[6]`, and chip B's client TX (`uio[5]`, DE `uio[4]`) back
 * to chip A's `ui_in[1]` -- is modelled in
 * `verification/test_firmware_modbus_client.py`, not here. The independent
 * tests use chip B alone, with chip A held in reset.
 *
 * This is a verification top only. It is not synthesized, not placed and
 * routed, and changes no RTL: the design under test is the unmodified
 * `src/tt_um_2amlogic_protocol_emulator.v`. `ena` is a port of this wrapper
 * (not a constant) so the bench can drive it through the same pin-level load
 * routine every other firmware bench uses.
 */

`default_nettype none

module modbus_pair_top (
    input  wire       clk_a,
    input  wire       rst_n_a,
    input  wire       ena_a,
    input  wire [7:0] ui_in_a,
    input  wire [7:0] uio_in_a,
    output wire [7:0] uo_out_a,
    output wire [7:0] uio_out_a,
    output wire [7:0] uio_oe_a,
    input  wire       clk_b,
    input  wire       rst_n_b,
    input  wire       ena_b,
    input  wire [7:0] ui_in_b,
    input  wire [7:0] uio_in_b,
    output wire [7:0] uo_out_b,
    output wire [7:0] uio_out_b,
    output wire [7:0] uio_oe_b
);

  tt_um_2amlogic_protocol_emulator u_a (
      .ui_in   (ui_in_a),
      .uo_out  (uo_out_a),
      .uio_in  (uio_in_a),
      .uio_out (uio_out_a),
      .uio_oe  (uio_oe_a),
      .ena     (ena_a),
      .clk     (clk_a),
      .rst_n   (rst_n_a)
  );

  tt_um_2amlogic_protocol_emulator u_b (
      .ui_in   (ui_in_b),
      .uo_out  (uo_out_b),
      .uio_in  (uio_in_b),
      .uio_out (uio_out_b),
      .uio_oe  (uio_oe_b),
      .ena     (ena_b),
      .clk     (clk_b),
      .rst_n   (rst_n_b)
  );

endmodule

`default_nettype wire
