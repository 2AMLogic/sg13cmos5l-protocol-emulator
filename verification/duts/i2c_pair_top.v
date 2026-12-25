/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Two copies of `tt_um_2amlogic_protocol_emulator` on one shared open-drain
 * I2C bus (issue #986, follow-up to #876 / epic #863 phase 2):
 *
 *   - `u_controller`: runs our controller images (`i2c_{fast,std}_sr_poll.hex`,
 *     `i2c_{fast,std}_sr.hex`, `i2c_{fast,std}.hex`, and payload/address
 *     variants) on DR 0010's I2C Pmod pins (`uio[2]` = SCL, `uio[3]` = SDA).
 *   - `u_target`: runs the unmodified target image (`i2c_target.hex`) on
 *     DR 0030's bus-row I2C pins (`uio[6]` = SCL, `uio[7]` = SDA).
 *
 * Each chip has its own independent clock, reset, enable, and `ui_in` load
 * pins so cocotb can run them either synchronously or with independent board
 * clock phases and frequency offsets. The two I2C wires (`scl_line` joining
 * `u_controller.uio[2]` with `u_target.uio[6]`, and `sda_line` joining
 * `u_controller.uio[3]` with `u_target.uio[7]`) are resolved combinationally
 * as pulled-up open-drain nets with 4-state contention/unknown propagation
 * matching `verification/uio_pads.py::resolve_pin`, while unused `uio` inputs
 * are tied low as on `uio_pads.i2c_board`.
 *
 * Verification wrapper only: not synthesized, not placed and routed, and makes
 * zero edits to `src/` or `rtl/`.
 */

`default_nettype none

module i2c_pair_top (
    input  wire       clk_ctl,
    input  wire       rst_n_ctl,
    input  wire       ena_ctl,
    input  wire [7:0] ui_in_ctl,
    output wire [7:0] uo_out_ctl,
    output wire [7:0] uio_out_ctl,
    output wire [7:0] uio_oe_ctl,

    input  wire       clk_tgt,
    input  wire       rst_n_tgt,
    input  wire       ena_tgt,
    input  wire [7:0] ui_in_tgt,
    output wire [7:0] uo_out_tgt,
    output wire [7:0] uio_out_tgt,
    output wire [7:0] uio_oe_tgt,

    output wire       scl_line,
    output wire       sda_line,
    output wire       bus_contention
);

  // Per-pin open-drain classification for controller (uio[2]=SCL, uio[3]=SDA)
  // and target (uio[6]=SCL, uio[7]=SDA).
  wire ctl_scl_low  = (uio_oe_ctl[2] === 1'b1) && (uio_out_ctl[2] === 1'b0);
  wire ctl_scl_high = (uio_oe_ctl[2] === 1'b1) && (uio_out_ctl[2] === 1'b1);
  wire ctl_scl_unk  = (uio_oe_ctl[2] !== 1'b0) && !ctl_scl_low && !ctl_scl_high;

  wire ctl_sda_low  = (uio_oe_ctl[3] === 1'b1) && (uio_out_ctl[3] === 1'b0);
  wire ctl_sda_high = (uio_oe_ctl[3] === 1'b1) && (uio_out_ctl[3] === 1'b1);
  wire ctl_sda_unk  = (uio_oe_ctl[3] !== 1'b0) && !ctl_sda_low && !ctl_sda_high;

  wire tgt_scl_low  = (uio_oe_tgt[6] === 1'b1) && (uio_out_tgt[6] === 1'b0);
  wire tgt_scl_high = (uio_oe_tgt[6] === 1'b1) && (uio_out_tgt[6] === 1'b1);
  wire tgt_scl_unk  = (uio_oe_tgt[6] !== 1'b0) && !tgt_scl_low && !tgt_scl_high;

  wire tgt_sda_low  = (uio_oe_tgt[7] === 1'b1) && (uio_out_tgt[7] === 1'b0);
  wire tgt_sda_high = (uio_oe_tgt[7] === 1'b1) && (uio_out_tgt[7] === 1'b1);
  wire tgt_sda_unk  = (uio_oe_tgt[7] !== 1'b0) && !tgt_sda_low && !tgt_sda_high;

  wire scl_fight = (ctl_scl_high && tgt_scl_low) || (tgt_scl_high && ctl_scl_low);
  wire sda_fight = (ctl_sda_high && tgt_sda_low) || (tgt_sda_high && ctl_sda_low);
  assign bus_contention = scl_fight || sda_fight;

  // An unknown oe/out yields 1'bx unless the peer is definitely pulling 0
  // with zero high-drive fight; otherwise pulled-up open-drain wired-AND.
  assign scl_line = scl_fight ? 1'bx :
                    (ctl_scl_unk && !tgt_scl_low) ? 1'bx :
                    (tgt_scl_unk && !ctl_scl_low) ? 1'bx :
                    (ctl_scl_low || tgt_scl_low) ? 1'b0 : 1'b1;

  assign sda_line = sda_fight ? 1'bx :
                    (ctl_sda_unk && !tgt_sda_low) ? 1'bx :
                    (tgt_sda_unk && !ctl_sda_low) ? 1'bx :
                    (ctl_sda_low || tgt_sda_low) ? 1'b0 : 1'b1;

  wire [7:0] uio_in_ctl = {4'b0000, sda_line, scl_line, 2'b00};
  wire [7:0] uio_in_tgt = {sda_line, scl_line, 6'b000000};

  tt_um_2amlogic_protocol_emulator u_controller (
      .ui_in   (ui_in_ctl),
      .uo_out  (uo_out_ctl),
      .uio_in  (uio_in_ctl),
      .uio_out (uio_out_ctl),
      .uio_oe  (uio_oe_ctl),
      .ena     (ena_ctl),
      .clk     (clk_ctl),
      .rst_n   (rst_n_ctl)
  );

  tt_um_2amlogic_protocol_emulator u_target (
      .ui_in   (ui_in_tgt),
      .uo_out  (uo_out_tgt),
      .uio_in  (uio_in_tgt),
      .uio_out (uio_out_tgt),
      .uio_oe  (uio_oe_tgt),
      .ena     (ena_tgt),
      .clk     (clk_tgt),
      .rst_n   (rst_n_tgt)
  );

endmodule

`default_nettype wire
