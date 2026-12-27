/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * 10BASE-T cross-check top (issue #928): a bench-only wrapper holding the
 * unmodified `tt_um_2amlogic_protocol_emulator`, the 10BASE-T receiver of
 * 2AMLogic/gf180-eth-10-100 (`verification/vendor/gf180-eth-10-100/eth_10baset.v`,
 * a pinned, unmodified copy) and the adapter between them.
 *
 * The two sides share no timing. The emulator runs on `clk` (60 MHz nominal)
 * and is loaded through its real serial load pins, as every firmware bench
 * does. The receiver runs on its own clock, `phy_clk` (10 ns nominal, its
 * `CLK_PERIOD_NS` default, since a half bit of 50 ns is five of its cycles),
 * with its own reset, both driven by the bench at an offset and a starting
 * phase of its choice. Only one direction is checked: the emulator
 * transmits, the receiver receives. The receiver's transmit side is idle
 * (`tx_valid` low), so its link-pulse schedule runs unobserved.
 *
 * The adapter. The emulator's TD+ is `uo_out[0]` and its TD- is `uio[0]`
 * while `uio_oe[0]` is high; DR 0029 pins them. The receiver wants one
 * two-level line, `rx_in`: the squelched output of a differential comparator.
 * The adapter is that comparator reduced to logic: `rx_in` is 1 only when
 * TD+ is high and TD- low, and 0 for TD- high or for no differential voltage.
 * Idle (both low) is 0, which is the level the receiver's idle line has.
 *
 * The adapter does not repair the pair, and it cannot hide a fault in it. A
 * real differential receiver would accept a frame with a dead TD- (TD+ alone
 * still swings), so the adapter also watches the pair on every `clk` and
 * sticks `pair_fault` when the two lines are not complementary while a frame
 * is under way: a sample with both lines high is never legitimate, and a
 * sample with no differential voltage is a fault until the receiver has
 * passed judgement (`rx_eop` or `rx_error`, brought across to `clk` as a
 * toggle) on the frame that began at the pair's first non-idle sample. A
 * frame that ends cleanly keeps its differential voltage through TP_IDL, so
 * the receiver's `rx_eop` arrives well before the pair returns to idle; what
 * the pair does after the verdict opens nothing, and its next idle sample
 * closes the frame. `pair_idle` is the live idle state, for the bench. The
 * checker is armed in the emulator's run phase only: while a program loads,
 * `uo_out` carries the load CRC (DR 0013) and is not TD+.
 *
 * Verification wrapper only: not synthesized, not placed and routed, and
 * changes no RTL. The design under test is the unmodified
 * `src/tt_um_2amlogic_protocol_emulator.v`; nothing here reaches `src/`,
 * `rtl/` or the submitted layout.
 */

`default_nettype none

module eth_10bt_crosscheck_top (
    // The emulator: clock, reset, enable and load pins.
    input  wire       clk,
    input  wire       rst_n,
    input  wire       ena,
    input  wire [7:0] ui_in,
    input  wire [7:0] uio_in,
    output wire [7:0] uo_out,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,

    // The receiver: its own clock and reset.
    input  wire       phy_clk,
    input  wire       phy_rst_n,

    // What the bench observes. td_p / td_n are the pair after the output
    // enables, rx_in the line the receiver sees.
    output wire       td_p,
    output wire       td_n,
    output wire       rx_in,
    output wire       pair_idle,
    output reg        pair_fault,
    output wire       rx_bit,
    output wire       rx_valid,
    output wire       rx_eop,
    output wire       rx_error,
    output wire       rx_carrier,
    output wire       link_up
);

  tt_um_2amlogic_protocol_emulator u_emulator (
      .ui_in   (ui_in),
      .uo_out  (uo_out),
      .uio_in  (uio_in),
      .uio_out (uio_out),
      .uio_oe  (uio_oe),
      .ena     (ena),
      .clk     (clk),
      .rst_n   (rst_n)
  );

  // ---------------------------------------------------------------- pair
  // TD- counts only while its driver is enabled; otherwise the pin is not
  // the emulator's.
  assign td_p = uo_out[0];
  assign td_n = uio_out[0] & uio_oe[0];
  assign pair_idle = ~td_p & ~td_n;

  // The adapter: a differential comparator with squelch, reduced to logic.
  assign rx_in = td_p & ~td_n;

  // ------------------------------------------------------------- receiver
  eth_10baset u_phy (
      .clk        (phy_clk),
      .rst_n      (phy_rst_n),
      .tx_bit     (1'b0),
      .tx_valid   (1'b0),
      .tx_level   (),
      .tx_en      (),
      .rx_in      (rx_in),
      .rx_bit     (rx_bit),
      .rx_valid   (rx_valid),
      .rx_eop     (rx_eop),
      .rx_error   (rx_error),
      .rx_carrier (rx_carrier),
      .link_up    (link_up),
      .jabber     ()
  );

  // The receiver's two verdicts are one-cycle pulses on phy_clk. Each
  // becomes a toggle, crosses through a shift register on clk, and is a
  // one-cycle pulse there again where its last two stages differ.
  reg        eop_toggle;
  reg        error_toggle;
  always @(posedge phy_clk) begin
    if (!phy_rst_n) begin
      eop_toggle   <= 1'b0;
      error_toggle <= 1'b0;
    end else begin
      if (rx_eop) begin
        eop_toggle <= ~eop_toggle;
      end
      if (rx_error) begin
        error_toggle <= ~error_toggle;
      end
    end
  end

  reg [2:0] eop_sync, error_sync;
  always @(posedge clk) begin
    if (!rst_n) begin
      eop_sync   <= 3'b000;
      error_sync <= 3'b000;
    end else begin
      eop_sync   <= {eop_sync[1:0], eop_toggle};
      error_sync <= {error_sync[1:0], error_toggle};
    end
  end
  wire frame_judged = (eop_sync[2] ^ eop_sync[1]) | (error_sync[2] ^ error_sync[1]);

  // ---------------------------------------------------------- pair check
  // The checker watches the run phase only: while a program loads, uo_out
  // carries the load CRC (DR 0013) and is not TD+.
  wire run_phase = u_emulator.run_phase;

  reg frame_open;   // the pair left idle and the receiver has not judged the frame
  reg closing;      // the receiver has judged, and the pair has not been idle since
  always @(posedge clk) begin
    if (!rst_n || !run_phase) begin
      frame_open <= 1'b0;
      closing    <= 1'b0;
      pair_fault <= 1'b0;
    end else if (frame_judged) begin
      frame_open <= 1'b0;
      closing    <= (td_p != td_n);       // TP_IDL still on the line
    end else if (td_p != td_n) begin
      if (!closing) begin
        frame_open <= 1'b1;               // a frame opens only from idle
      end
    end else if (td_p) begin
      pair_fault <= 1'b1;                 // both lines high
    end else begin
      closing <= 1'b0;                    // idle
      if (frame_open) begin
        pair_fault <= 1'b1;               // no differential voltage before the verdict
      end
    end
  end

endmodule

`default_nettype wire
