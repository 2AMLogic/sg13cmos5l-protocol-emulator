/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Two copies of the chip on one 4-wire bus-row SPI link (issue #893, epic
 * #888 phase 2): a bench-only wrapper that instantiates
 * `tt_um_2amlogic_protocol_emulator` twice with nothing shared -- each copy
 * has its own clock, reset, load pins and outputs, so the bench can release
 * them at different times, stop one mid-byte while the other keeps running,
 * and verify zero pad contention across `uio[4..7]` (`W0=CS`, `W1=MOSI`,
 * `W2=MISO`, `W3=SCLK`, DR 0030 section 3). The independent model-first
 * tests drive chip B alone while holding chip A in reset; the two-ended tests
 * run a bus-row SPI controller on chip A against the committed SPI device
 * images (`spi_device_mode{0..3}.hex`) on chip B across all four Motorola
 * `(CPOL, CPHA)` modes.
 *
 * Verification top only: not synthesized, not placed and routed, and makes
 * zero changes to `src/` or `rtl/`.
 */

`default_nettype none

module spi_pair_top (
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
