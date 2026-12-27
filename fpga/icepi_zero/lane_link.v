/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * One-wire-each-way carrier for the four one-way lanes (bench wrapper only,
 * outside `src/` and `rtl/`). It knows no protocol: it repeats four levels.
 *
 * Frame, idle high, 3 clocks per bit, 21 clocks (420 ns at 50 MHz):
 *     start 0 | type | d3 d2 d1 d0 | stop 1
 *   type 0 = the four lane levels, type 1 = a 4-bit status nibble.
 * A lane change is sent at once, so edges more than one frame apart keep
 * their spacing to about one clock; closer edges wait for the frame in
 * progress. A status change goes out when no lane change is waiting. With
 * nothing to send, the two values are repeated in turn every 1024 clocks, so
 * a damaged frame is corrected. With no good frame for 4096 clocks (wire off,
 * peer not configured) the received lanes return to idle 1 and status to 0.
 */

`default_nettype none

module lane_link #(
    parameter integer CLKS = 3
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       enable,
    input  wire [3:0] tx_lanes,
    input  wire [3:0] tx_status,
    output reg        tx_wire,
    input  wire       rx_wire,      // already synchronized to clk
    output reg  [3:0] rx_lanes,
    output reg  [3:0] rx_status,
    output reg        rx_up,
    output reg        rx_error      // one-clock pulse: bad start or stop bit
);
  localparam [4:0] LAST = 7 * CLKS - 1;

  // ---- transmit
  reg [3:0] sent_lanes, sent_status;
  reg [6:0] tx_sh;
  reg [4:0] tx_cnt;
  reg [1:0] tx_sub;
  reg       tx_busy, tx_alt;
  reg [9:0] tx_idle;
  wire lanes_due  = (tx_lanes != sent_lanes);
  wire status_due = (tx_status != sent_status);
  wire refresh    = &tx_idle;
  wire tx_last    = tx_busy && (tx_cnt == LAST);

  always @(posedge clk) begin
    if (!rst_n || !enable) begin
      sent_lanes  <= 4'hf;
      sent_status <= 4'h0;
      tx_sh       <= 7'h7f;
      tx_cnt      <= 5'd0;
      tx_sub      <= 2'd0;
      tx_busy     <= 1'b0;
      tx_alt      <= 1'b0;
      tx_idle     <= 10'd0;
      tx_wire     <= 1'b1;
    end else begin
      tx_wire <= tx_busy ? tx_sh[6] : 1'b1;
      if (tx_busy && !tx_last) begin
        tx_cnt <= tx_cnt + 5'd1;
        if (tx_sub == CLKS - 1) begin
          tx_sub <= 2'd0;
          tx_sh  <= {tx_sh[5:0], 1'b1};
        end else begin
          tx_sub <= tx_sub + 2'd1;
        end
      end else begin
        tx_cnt  <= 5'd0;
        tx_sub  <= 2'd0;
        tx_busy <= 1'b0;
        tx_idle <= tx_idle + 10'd1;
        if (lanes_due || (refresh && !status_due && !tx_alt)) begin
          tx_busy    <= 1'b1;
          tx_sh      <= {2'b00, tx_lanes, 1'b1};
          sent_lanes <= tx_lanes;
          tx_idle    <= 10'd0;
          tx_alt     <= 1'b1;
        end else if (status_due || refresh) begin
          tx_busy     <= 1'b1;
          tx_sh       <= {2'b01, tx_status, 1'b1};
          sent_status <= tx_status;
          tx_idle     <= 10'd0;
          tx_alt      <= 1'b0;
        end
      end
    end
  end

  // ---- receive: bit k is sampled CLKS*k + 1 clocks after the first low sample
  reg [4:0]  rx_cnt;
  reg [1:0]  rx_sub;
  reg        rx_busy, rx_resync;
  reg [5:0]  rx_sh;
  reg [11:0] rx_age;

  always @(posedge clk) begin
    rx_error <= 1'b0;
    if (!rst_n || !enable) begin
      rx_cnt    <= 5'd0;
      rx_sub    <= 2'd0;
      rx_busy   <= 1'b0;
      rx_resync <= 1'b1;
      rx_sh     <= 6'd0;
      rx_age    <= 12'd0;
      rx_lanes  <= 4'hf;
      rx_status <= 4'h0;
      rx_up     <= 1'b0;
    end else begin
      if (&rx_age) begin
        rx_lanes  <= 4'hf;
        rx_status <= 4'h0;
        rx_up     <= 1'b0;
      end else begin
        rx_age <= rx_age + 12'd1;
      end
      if (rx_resync) begin
        // Wait for a whole frame time of idle before trusting a start bit.
        rx_busy <= 1'b0;
        rx_cnt  <= rx_wire ? rx_cnt + 5'd1 : 5'd0;
        if (rx_wire && rx_cnt == LAST) begin
          rx_resync <= 1'b0;
          rx_cnt    <= 5'd0;
        end
      end else if (!rx_busy) begin
        rx_cnt <= 5'd0;
        rx_sub <= 2'd1;
        if (!rx_wire) rx_busy <= 1'b1;
      end else begin
        rx_sub <= (rx_sub == CLKS - 1) ? 2'd0 : rx_sub + 2'd1;
        if (rx_sub == 2'd1) begin
          rx_cnt <= rx_cnt + 5'd1;
          rx_sh  <= {rx_sh[4:0], rx_wire};
          if (rx_cnt == 5'd0 && rx_wire) begin
            rx_error  <= 1'b1;
            rx_resync <= 1'b1;
            rx_cnt    <= 5'd0;
          end else if (rx_cnt == 5'd6) begin
            rx_busy <= 1'b0;
            rx_cnt  <= 5'd0;
            if (rx_wire) begin
              rx_age <= 12'd0;
              rx_up  <= 1'b1;
              if (rx_sh[4]) rx_status <= rx_sh[3:0];
              else          rx_lanes  <= rx_sh[3:0];
            end else begin
              rx_error  <= 1'b1;
              rx_resync <= 1'b1;
            end
          end
        end
      end
    end
  end
endmodule

`default_nettype wire
