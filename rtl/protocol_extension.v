/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Control indices 0x20..0x3B (DR 0037 + DR 0039): program pages, two 1,024-word
 * buffers shared by the engines (`u_sram` and `u_sram_b`), a 24-bit free-running
 * cycle counter, dual hardware pin-change timestamp capture writers, and a
 * prescaled response-window / bus-contention monitor. Nothing here knows about
 * any protocol.
 *
 *   0x20 PM_PAGE     [1:0] page used by PM_DATA_*; [5:4] page the next RUN enters
 *   0x21 BUF_CFG     Engine 0: [1:0] writing engine, [5:4] reading engine
 *   0x22 BUF_WLO     Buffer-1 write pointer low byte (R also holds [9:8])
 *   0x23 BUF_WHI     Buffer-1 write pointer bits 9:8 (R: held by BUF_WLO)
 *   0x24 BUF_RLO     Buffer-1 read pointer low byte (R also holds [9:8])
 *   0x25 BUF_RHI     Buffer-1 read pointer bits 9:8 (R: held by BUF_RLO)
 *   0x26 BUF_HI      Buffer-1 high byte (W: next store; R: at read pointer)
 *   0x27 BUF_LO      Buffer-1 low byte (W: store & wptr+1; R: low byte & rptr+1)
 *   0x28 CYC_LO      cycle counter [7:0] (R also holds [15:8] and [23:16])
 *   0x29 CYC_HI      cycle counter [15:8] as held by CYC_LO
 *   0x2A CAP_CFG     Engine 0: Buffer-1 pin-change capture ([1:0] 00=off, 01=2W,
 *                    10=1W 40ns; [2] 1=ui_in/0=uio_in; R: [7]=busy, [6]=ovf)
 *   0x2B CAP_MASK    Engine 0: 8-bit pin mask for Buffer-1 capture
 *   0x2C WATCH_CFG   Response-window & push-pull contention monitor
 *   0x2D WATCH_MASK  8-bit pin mask for WATCH reply & contention sense
 *   0x2E WATCH_LO    16-bit watch counter low byte (R holds WATCH_HI)
 *   0x2F WATCH_HI    16-bit watch counter high byte (R returns held high byte)
 *   0x31 BUF2_CFG    Engine 0: Buffer-2 [1:0] writer, [5:4] reader (clears MSG_COUNT)
 *   0x32 BUF2_WLO    Buffer-2 write pointer low byte (R also holds [9:8])
 *   0x33 BUF2_WHI    Buffer-2 write pointer bits 9:8 (R: held by BUF2_WLO)
 *   0x34 BUF2_RLO    Buffer-2 read pointer low byte (R also holds [9:8])
 *   0x35 BUF2_RHI    Buffer-2 read pointer bits 9:8 (R: held by BUF2_RLO)
 *   0x36 BUF2_HI     Buffer-2 high byte (W: next store; R: at read pointer)
 *   0x37 BUF2_LO     Buffer-2 low byte (W: store & wptr2+1; R: low byte & rptr2+1)
 *   0x38 CYC_TOP     cycle counter [23:16] as held by CYC_LO
 *   0x39 MSG_COUNT   Buffer-2 writer W increments 8-bit message count; R reads count
 *   0x3A CAP2_CFG    Engine 0: Buffer-2 pin-change capture ([1:0] mode, [2] ui_in)
 *   0x3B CAP2_MASK   Engine 0: 8-bit pin mask for Buffer-2 capture
 */

`default_nettype none

module protocol_extension (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [3:0]  eng_rst_n,   // per-engine reset, as given to each core
    input  wire [3:0]  run_strobe,  // engine executes WCTL RUN this cycle
    input  wire [3:0]  wctl,        // engine executes WCTL addr, wdata
    input  wire [3:0]  rctl,        // engine executes RCTL addr
    input  wire [31:0] addr,        // 8 bits per engine
    input  wire [31:0] wdata,
    input  wire [7:0]  pin_ui_in,
    input  wire [7:0]  pin_uio_in,
    input  wire [7:0]  pin_uio_out,
    input  wire [7:0]  pin_uio_oe,
    input  wire [7:0]  pin_uio_od,
    output wire [31:0] rdata,
    output wire [7:0]  fetch_page,  // 2 bits per engine
    output wire [7:0]  data_page
);

  localparam [7:0] PM_PAGE    = 8'h20, BUF_CFG    = 8'h21, BUF_WLO    = 8'h22, BUF_WHI   = 8'h23,
                   BUF_RLO    = 8'h24, BUF_RHI    = 8'h25, BUF_HI     = 8'h26, BUF_LO    = 8'h27,
                   CYC_LO     = 8'h28, CYC_HI     = 8'h29, CAP_CFG    = 8'h2A, CAP_MASK  = 8'h2B,
                   WATCH_CFG  = 8'h2C, WATCH_MASK = 8'h2D, WATCH_LO   = 8'h2E, WATCH_HI  = 8'h2F,
                   BUF2_CFG   = 8'h31, BUF2_WLO   = 8'h32, BUF2_WHI   = 8'h33,
                   BUF2_RLO   = 8'h34, BUF2_RHI   = 8'h35, BUF2_HI    = 8'h36, BUF2_LO   = 8'h37,
                   CYC_TOP    = 8'h38, MSG_COUNT  = 8'h39, CAP2_CFG   = 8'h3A, CAP2_MASK = 8'h3B;

  reg [23:0] cyc;

  // ------------------------------------------------------------------
  // 2-FF input synchronizer (32 flops) for all multi-fanout extension
  // sampling (CAP_*, CAP2_*, WATCH_*, CONTEND). `protocol_core` OP_IN
  // keeps raw pins per DR 0021 (single destination flop); here one pin
  // bit fans out to pointer increments, pending flags, and records, so
  // synchronizing prevents setup-window fanout disagreement.
  // ------------------------------------------------------------------
  reg [7:0] sync_ui_s1, sync_ui;
  reg [7:0] sync_uio_s1, sync_uio;

  // ------------------------------------------------------------------
  // Shared Buffer 1 (`u_sram`, 0x21..0x27) + Capture 1 (0x2A..0x2B)
  // ------------------------------------------------------------------
  reg [1:0]  wr_eng, rd_eng;
  reg [9:0]  wnext, wr_addr, rptr, cap_rec_addr;
  reg [7:0]  wr_hi;
  reg [15:0] wr_word, rd_word;
  reg        wr_pending, wr_moved, rd_done, stored;
  wire [15:0] mem_dout;

  reg [1:0]  cap_mode;
  reg        cap_src, cap_w1_due, cap_ovf, cap_drain;
  reg [7:0]  cap_mask, cap_prev, cap_seen;
  reg [15:0] cap_w1_word;

  wire       w_ctl  = wctl[wr_eng], r_wctl = wctl[rd_eng], r_rctl = rctl[rd_eng];
  wire [7:0] w_addr = addr[8*wr_eng +: 8], r_addr = addr[8*rd_eng +: 8];
  wire [7:0] w_data = wdata[8*wr_eng +: 8], r_data = wdata[8*rd_eng +: 8];

  wire       cap_cfg_wr    = wctl[0] && (addr[7:0] == CAP_CFG);
  wire       mem_wen       = !cyc[0] && wr_pending;
  wire       mem_ren       = cyc[0] && stored;
  wire       mem_men       = mem_wen || mem_ren;
  wire [9:0] mem_addr      = cyc[0] ? rptr : wr_addr;
  wire [9:0] wptr          = (wr_pending && !wr_moved)
                           ? (cap_drain ? cap_rec_addr : wr_addr)
                           : wnext;

  wire [7:0] cap_pins      = cap_src ? sync_ui : sync_uio;
  wire [7:0] cap_rec_diff  = (cap_pins ^ cap_prev) & cap_mask;
  wire [7:0] cap_step_diff = (cap_pins ^ cap_seen) & cap_mask;

  // ------------------------------------------------------------------
  // Shared Buffer 2 (`u_sram_b`, 0x31..0x37), MSG_COUNT (0x39), Capture 2 (0x3A..0x3B)
  // ------------------------------------------------------------------
  reg [1:0]  wr2_eng, rd2_eng;
  reg [9:0]  wnext2, wr2_addr, rptr2, cap2_rec_addr;
  reg [7:0]  wr2_hi, msg_count;
  reg [15:0] wr2_word, rd2_word;
  reg        wr2_pending, wr2_moved, rd2_done, stored2;
  wire [15:0] mem2_dout;

  reg [1:0]  cap2_mode;
  reg        cap2_src, cap2_w1_due, cap2_ovf, cap2_drain;
  reg [7:0]  cap2_mask, cap2_prev, cap2_seen;
  reg [15:0] cap2_w1_word;

  wire       w2_ctl  = wctl[wr2_eng], r2_wctl = wctl[rd2_eng], r2_rctl = rctl[rd2_eng];
  wire [7:0] w2_addr = addr[8*wr2_eng +: 8], r2_addr = addr[8*rd2_eng +: 8];
  wire [7:0] w2_data = wdata[8*wr2_eng +: 8], r2_data = wdata[8*rd2_eng +: 8];

  wire       cap2_cfg_wr    = wctl[0] && (addr[7:0] == CAP2_CFG);
  wire       mem2_wen       = !cyc[0] && wr2_pending;
  wire       mem2_ren       = cyc[0] && stored2;
  wire       mem2_men       = mem2_wen || mem2_ren;
  wire [9:0] mem2_addr      = cyc[0] ? rptr2 : wr2_addr;
  wire [9:0] wptr2          = (wr2_pending && !wr2_moved)
                            ? (cap2_drain ? cap2_rec_addr : wr2_addr)
                            : wnext2;

  wire [7:0] cap2_pins      = cap2_src ? sync_ui : sync_uio;
  wire [7:0] cap2_rec_diff  = (cap2_pins ^ cap2_prev) & cap2_mask;
  wire [7:0] cap2_step_diff = (cap2_pins ^ cap2_seen) & cap2_mask;

  // ------------------------------------------------------------------
  // Response-window & bus-contention monitor (`WATCH_*`, 0x2C..0x2F)
  // ------------------------------------------------------------------
  reg [1:0]  watch_ps;
  reg        watch_src, watch_freeze, watch_lvl_low;
  reg        watch_armed, watch_got_reply, watch_timed_out, watch_contend;
  reg [7:0]  watch_mask, watch_base, watch_reload_lo, watch_reload_hi, watch_div;
  reg [15:0] watch_cnt;

  // Per-pin push-pull drive stability filter for CONTEND: flag contention only
  // when a push-pull uio output (`pin_uio_oe & ~pin_uio_od`) has held the same
  // driven value continuously for >= 5 prior clock edges (absorbing up to 3
  // cycles of pad round-trip delay + 2 cycles of input synchronizer latency and
  // ignoring fast pin toggling) and still disagrees with `sync_uio`.
  reg [7:0]  pp_en_prev, pp_out_prev;
  reg [23:0] pp_stable_cnt;
  wire [7:0] pp_en_now = pin_uio_oe & ~pin_uio_od;
  reg        watch_pp_contend_now;
  integer    pb;
  always @(*) begin
    watch_pp_contend_now = 1'b0;
    for (pb = 0; pb < 8; pb = pb + 1) begin
      if (pp_en_now[pb] && pp_en_prev[pb] && (pin_uio_out[pb] == pp_out_prev[pb]) &&
          (pp_stable_cnt[3*pb +: 3] >= 3'd5) && (sync_uio[pb] != pin_uio_out[pb])) begin
        watch_pp_contend_now = 1'b1;
      end
    end
  end

  // Deterministic writer priority 0 > 1 > 2 > 3 for shared WATCH_* writes.
  reg        watch_wr_cfg, watch_wr_mask, watch_wr_lo, watch_wr_hi;
  reg [7:0]  watch_cfg_d, watch_mask_d, watch_lo_d, watch_hi_d;
  integer    we;
  always @(*) begin
    watch_wr_cfg  = 1'b0; watch_cfg_d  = 8'd0;
    watch_wr_mask = 1'b0; watch_mask_d = 8'd0;
    watch_wr_lo   = 1'b0; watch_lo_d   = 8'd0;
    watch_wr_hi   = 1'b0; watch_hi_d   = 8'd0;
    for (we = 3; we >= 0; we = we - 1) begin
      if (wctl[we]) begin
        case (addr[8*we +: 8])
          WATCH_CFG:  begin watch_wr_cfg  = 1'b1; watch_cfg_d  = wdata[8*we +: 8]; end
          WATCH_MASK: begin watch_wr_mask = 1'b1; watch_mask_d = wdata[8*we +: 8]; end
          WATCH_LO:   begin watch_wr_lo   = 1'b1; watch_lo_d   = wdata[8*we +: 8]; end
          WATCH_HI:   begin watch_wr_hi   = 1'b1; watch_hi_d   = wdata[8*we +: 8]; end
          default: ;
        endcase
      end
    end
  end

  wire [7:0] watch_pins   = watch_src ? sync_ui : sync_uio;
  wire       watch_hit    = (((watch_pins ^ watch_base) & watch_mask) != 8'd0);
  wire       watch_tick   = (watch_ps == 2'b00) ? 1'b1 :
                            (watch_ps == 2'b01) ? (watch_div[3:0] == 4'hF) :
                                                  (watch_div == 8'hFF);

  integer    sb;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      cyc           <= 24'd0;
      sync_ui_s1    <= 8'd0;
      sync_ui       <= 8'd0;
      sync_uio_s1   <= 8'd0;
      sync_uio      <= 8'd0;
      // Buffer 1 + Capture 1
      wr_eng        <= 2'd0;
      rd_eng        <= 2'd0;
      wnext         <= 10'd0;
      wr_addr       <= 10'd0;
      cap_rec_addr  <= 10'd0;
      stored        <= 1'b0;
      rptr          <= 10'd0;
      wr_hi         <= 8'd0;
      wr_word       <= 16'd0;
      rd_word       <= 16'd0;
      wr_pending    <= 1'b0;
      wr_moved      <= 1'b0;
      rd_done       <= 1'b0;
      cap_mode      <= 2'd0;
      cap_src       <= 1'b0;
      cap_w1_due    <= 1'b0;
      cap_ovf       <= 1'b0;
      cap_drain     <= 1'b0;
      cap_mask      <= 8'd0;
      cap_prev      <= 8'd0;
      cap_seen      <= 8'd0;
      cap_w1_word   <= 16'd0;
      // Buffer 2 + MSG_COUNT + Capture 2
      wr2_eng       <= 2'd0;
      rd2_eng       <= 2'd0;
      wnext2        <= 10'd0;
      wr2_addr      <= 10'd0;
      cap2_rec_addr <= 10'd0;
      stored2       <= 1'b0;
      rptr2         <= 10'd0;
      wr2_hi        <= 8'd0;
      msg_count     <= 8'd0;
      wr2_word      <= 16'd0;
      rd2_word      <= 16'd0;
      wr2_pending   <= 1'b0;
      wr2_moved     <= 1'b0;
      rd2_done      <= 1'b0;
      cap2_mode     <= 2'd0;
      cap2_src      <= 1'b0;
      cap2_w1_due   <= 1'b0;
      cap2_ovf      <= 1'b0;
      cap2_drain    <= 1'b0;
      cap2_mask     <= 8'd0;
      cap2_prev     <= 8'd0;
      cap2_seen     <= 8'd0;
      cap2_w1_word  <= 16'd0;
      // Watch monitor
      watch_ps        <= 2'd0;
      watch_src       <= 1'b0;
      watch_freeze    <= 1'b0;
      watch_lvl_low   <= 1'b0;
      watch_armed     <= 1'b0;
      watch_got_reply <= 1'b0;
      watch_timed_out <= 1'b0;
      watch_contend   <= 1'b0;
      pp_en_prev      <= 8'd0;
      pp_out_prev     <= 8'd0;
      pp_stable_cnt   <= 24'd0;
      watch_mask      <= 8'd0;
      watch_base      <= 8'd0;
      watch_reload_lo <= 8'd0;
      watch_reload_hi <= 8'd0;
      watch_div       <= 8'd0;
      watch_cnt       <= 16'd0;
    end else begin
      cyc         <= cyc + 24'd1;
      sync_ui_s1  <= pin_ui_in;
      sync_ui     <= sync_ui_s1;
      sync_uio_s1 <= pin_uio_in;
      sync_uio    <= sync_uio_s1;

      pp_en_prev  <= pp_en_now;
      pp_out_prev <= pin_uio_out;
      for (sb = 0; sb < 8; sb = sb + 1) begin
        if (!pp_en_now[sb]) begin
          pp_stable_cnt[3*sb +: 3] <= 3'd0;
        end else if (!pp_en_prev[sb] || (pin_uio_out[sb] != pp_out_prev[sb])) begin
          pp_stable_cnt[3*sb +: 3] <= 3'd1;
        end else if (pp_stable_cnt[3*sb +: 3] != 3'd6) begin
          pp_stable_cnt[3*sb +: 3] <= pp_stable_cnt[3*sb +: 3] + 3'd1;
        end
      end

      // ---------------- Buffer 1 & Capture 1 ----------------
      if (wctl[0] && addr[7:0] == BUF_CFG) begin
        wr_eng <= wdata[1:0];
        rd_eng <= wdata[5:4];
      end
      if (wctl[0] && addr[7:0] == CAP_MASK) begin
        cap_mask <= wdata[7:0];
      end
      // A started capture record owns its write slots until committed to SRAM,
      // even across a stop (`WCTL CAP_CFG, 0`): no rollback over ring data,
      // `busy` stays 1 until done, and `wptr` publishes `cap_rec_addr` until
      // the full record lands.
      if (mem_wen) begin
        wr_pending <= 1'b0;
        stored     <= 1'b1;
        cap_drain  <= 1'b0;
        if (cap_w1_due) begin
          wr_word    <= cap_w1_word;
          wr_addr    <= wnext;
          wnext      <= wnext + 10'd1;
          wr_pending <= 1'b1;
          cap_drain  <= 1'b1;
          cap_w1_due <= 1'b0;
        end
      end
      if (cap_cfg_wr) begin
        cap_mode <= (wdata[1:0] == 2'b11) ? 2'b00 : wdata[1:0];
        cap_src  <= wdata[2];
        cap_prev <= wdata[2] ? sync_ui : sync_uio;
        cap_seen <= wdata[2] ? sync_ui : sync_uio;
        if (^wdata[1:0]) cap_ovf <= 1'b0;
      end else if (cap_mode != 2'b00) begin
        cap_seen <= cap_pins;
        cap_prev <= (cap_prev & cap_mask) | (cap_pins & ~cap_mask);
        if (cap_w1_due || (wr_pending && !mem_wen)) begin
          if (cap_step_diff != 8'd0) cap_ovf <= 1'b1;
        end else if (cap_rec_diff != 8'd0) begin
          if (cap_step_diff == 8'd0) cap_ovf <= 1'b1;
          cap_rec_addr <= wnext;
          cap_drain    <= 1'b1;
          wr_addr      <= wnext;
          wnext        <= wnext + 10'd1;
          wr_pending   <= 1'b1;
          wr_moved     <= 1'b0;
          cap_prev     <= cap_pins;
          if (cap_mode == 2'b01) begin
            wr_word     <= {cyc[7:0], cyc[15:8]};
            cap_w1_word <= {cap_pins, cap_rec_diff};
            cap_w1_due  <= 1'b1;
          end else begin
            wr_word <= {cap_pins, cyc[7:0]};
          end
        end
      end else if (!cap_drain && w_ctl) begin
        case (w_addr)
          BUF_WLO: begin
            wnext[7:0] <= w_data;
            wr_moved   <= 1'b1;
          end
          BUF_WHI: begin
            wnext[9:8] <= w_data[1:0];
            wr_moved   <= 1'b1;
          end
          BUF_HI: wr_hi <= w_data;
          BUF_LO: begin
            wr_word    <= {wr_hi, w_data};
            wr_addr    <= wnext;
            wnext      <= wnext + 10'd1;
            wr_pending <= 1'b1;
            wr_moved   <= 1'b0;
          end
          default: ;
        endcase
      end
      if (!eng_rst_n[wr_eng] || (wctl[0] && addr[7:0] == BUF_CFG)) wr_hi <= 8'd0;
      if (r_wctl && r_addr == BUF_RLO) rptr[7:0] <= r_data;
      if (r_wctl && r_addr == BUF_RHI) rptr[9:8] <= r_data[1:0];
      if (r_rctl && r_addr == BUF_LO)  rptr      <= rptr + 10'd1;
      rd_done <= mem_ren;
      if (rd_done) rd_word <= mem_dout;

      // ---------------- Buffer 2, MSG_COUNT & Capture 2 ----------------
      if (wctl[0] && addr[7:0] == BUF2_CFG) begin
        wr2_eng   <= wdata[1:0];
        rd2_eng   <= wdata[5:4];
        msg_count <= 8'd0;
      end else if (w2_ctl && w2_addr == MSG_COUNT) begin
        msg_count <= msg_count + 8'd1;
      end
      if (wctl[0] && addr[7:0] == CAP2_MASK) begin
        cap2_mask <= wdata[7:0];
      end
      if (mem2_wen) begin
        wr2_pending <= 1'b0;
        stored2     <= 1'b1;
        cap2_drain  <= 1'b0;
        if (cap2_w1_due) begin
          wr2_word    <= cap2_w1_word;
          wr2_addr    <= wnext2;
          wnext2      <= wnext2 + 10'd1;
          wr2_pending <= 1'b1;
          cap2_drain  <= 1'b1;
          cap2_w1_due <= 1'b0;
        end
      end
      if (cap2_cfg_wr) begin
        cap2_mode <= (wdata[1:0] == 2'b11) ? 2'b00 : wdata[1:0];
        cap2_src  <= wdata[2];
        cap2_prev <= wdata[2] ? sync_ui : sync_uio;
        cap2_seen <= wdata[2] ? sync_ui : sync_uio;
        if (^wdata[1:0]) cap2_ovf <= 1'b0;
      end else if (cap2_mode != 2'b00) begin
        cap2_seen <= cap2_pins;
        cap2_prev <= (cap2_prev & cap2_mask) | (cap2_pins & ~cap2_mask);
        if (cap2_w1_due || (wr2_pending && !mem2_wen)) begin
          if (cap2_step_diff != 8'd0) cap2_ovf <= 1'b1;
        end else if (cap2_rec_diff != 8'd0) begin
          if (cap2_step_diff == 8'd0) cap2_ovf <= 1'b1;
          cap2_rec_addr <= wnext2;
          cap2_drain    <= 1'b1;
          wr2_addr      <= wnext2;
          wnext2        <= wnext2 + 10'd1;
          wr2_pending   <= 1'b1;
          wr2_moved     <= 1'b0;
          cap2_prev     <= cap2_pins;
          if (cap2_mode == 2'b01) begin
            wr2_word     <= {cyc[7:0], cyc[15:8]};
            cap2_w1_word <= {cap2_pins, cap2_rec_diff};
            cap2_w1_due  <= 1'b1;
          end else begin
            wr2_word <= {cap2_pins, cyc[7:0]};
          end
        end
      end else if (!cap2_drain && w2_ctl) begin
        case (w2_addr)
          BUF2_WLO: begin
            wnext2[7:0] <= w2_data;
            wr2_moved   <= 1'b1;
          end
          BUF2_WHI: begin
            wnext2[9:8] <= w2_data[1:0];
            wr2_moved   <= 1'b1;
          end
          BUF2_HI: wr2_hi <= w2_data;
          BUF2_LO: begin
            wr2_word    <= {wr2_hi, w2_data};
            wr2_addr    <= wnext2;
            wnext2      <= wnext2 + 10'd1;
            wr2_pending <= 1'b1;
            wr2_moved   <= 1'b0;
          end
          default: ;
        endcase
      end
      if (!eng_rst_n[wr2_eng] || (wctl[0] && addr[7:0] == BUF2_CFG)) wr2_hi <= 8'd0;
      if (r2_wctl && r2_addr == BUF2_RLO) rptr2[7:0] <= r2_data;
      if (r2_wctl && r2_addr == BUF2_RHI) rptr2[9:8] <= r2_data[1:0];
      if (r2_rctl && r2_addr == BUF2_LO)  rptr2      <= rptr2 + 10'd1;
      rd2_done <= mem2_ren;
      if (rd2_done) rd2_word <= mem2_dout;

      // ---------------- Watch Timer & Contention Sense ----------------
      if (watch_wr_mask) watch_mask <= watch_mask_d;
      if (watch_wr_lo) begin
        watch_reload_lo <= watch_lo_d;
        if (!watch_armed && !watch_wr_cfg) watch_cnt[7:0] <= watch_lo_d;
      end
      if (watch_wr_hi) begin
        watch_reload_hi <= watch_hi_d;
        if (!watch_armed && !watch_wr_cfg) watch_cnt[15:8] <= watch_hi_d;
      end
      if (watch_wr_cfg) begin
        if (watch_cfg_d[1:0] == 2'b11) begin
          watch_armed     <= 1'b0;
          watch_got_reply <= 1'b0;
          watch_timed_out <= 1'b0;
          watch_contend   <= 1'b0;
        end else begin
          watch_ps        <= watch_cfg_d[1:0];
          watch_src       <= watch_cfg_d[2];
          watch_freeze    <= watch_cfg_d[4];
          watch_lvl_low   <= watch_cfg_d[5];
          watch_base      <= watch_cfg_d[5] ? 8'hFF : (watch_cfg_d[2] ? sync_ui : sync_uio);
          watch_cnt       <= {watch_wr_hi ? watch_hi_d : watch_reload_hi,
                              watch_wr_lo ? watch_lo_d : watch_reload_lo};
          watch_div       <= 8'd0;
          watch_armed     <= ({watch_wr_hi ? watch_hi_d : watch_reload_hi,
                               watch_wr_lo ? watch_lo_d : watch_reload_lo} != 16'd0);
          watch_got_reply <= 1'b0;
          watch_timed_out <= ({watch_wr_hi ? watch_hi_d : watch_reload_hi,
                               watch_wr_lo ? watch_lo_d : watch_reload_lo} == 16'd0);
          watch_contend   <= 1'b0;
        end
      end else if (watch_armed) begin
        if (!watch_lvl_low) watch_base <= watch_pins;
        if (watch_pp_contend_now) watch_contend <= 1'b1;
        if (watch_hit) begin
          watch_got_reply <= 1'b1;
          if (watch_freeze) watch_armed <= 1'b0;
        end
        if (!(watch_hit && watch_freeze)) begin
          watch_div <= watch_div + 8'd1;
          if (watch_tick) begin
            if (watch_cnt == 16'd1) begin
              watch_cnt   <= 16'd0;
              watch_armed <= 1'b0;
              if (!(watch_got_reply || watch_hit)) watch_timed_out <= 1'b1;
            end else begin
              watch_cnt <= watch_cnt - 16'd1;
            end
          end
        end
      end
    end
  end

  // Per-engine state. Reset by rst_n alone and cleared while the engine is
  // stopped, so no flop depends on a gated reset.
  reg [7:0]  pg_data, pg_run, pg_fetch, hold_whi, hold_rhi, hold_w2hi, hold_r2hi;
  reg [31:0] hold_cyc, hold_cyct, hold_watch_hi;
  integer i;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      pg_data       <= 8'd0;
      pg_run        <= 8'd0;
      pg_fetch      <= 8'd0;
      hold_whi      <= 8'd0;
      hold_rhi      <= 8'd0;
      hold_w2hi     <= 8'd0;
      hold_r2hi     <= 8'd0;
      hold_cyc      <= 32'd0;
      hold_cyct     <= 32'd0;
      hold_watch_hi <= 32'd0;
    end else begin
      for (i = 0; i < 4; i = i + 1) begin
        if (!eng_rst_n[i]) begin
          pg_data[2*i +: 2]       <= 2'd0;
          pg_run[2*i +: 2]        <= 2'd0;
          pg_fetch[2*i +: 2]      <= 2'd0;
          hold_whi[2*i +: 2]      <= 2'd0;
          hold_rhi[2*i +: 2]      <= 2'd0;
          hold_w2hi[2*i +: 2]     <= 2'd0;
          hold_r2hi[2*i +: 2]     <= 2'd0;
          hold_cyc[8*i +: 8]      <= 8'd0;
          hold_cyct[8*i +: 8]     <= 8'd0;
          hold_watch_hi[8*i +: 8] <= 8'd0;
        end else begin
          if (wctl[i] && addr[8*i +: 8] == PM_PAGE) begin
            pg_data[2*i +: 2] <= wdata[8*i +: 2];
            pg_run[2*i +: 2]  <= wdata[8*i+4 +: 2];
          end
          if (run_strobe[i]) pg_fetch[2*i +: 2] <= pg_run[2*i +: 2];
          if (rctl[i] && addr[8*i +: 8] == BUF_WLO)  hold_whi[2*i +: 2]      <= wptr[9:8];
          if (rctl[i] && addr[8*i +: 8] == BUF_RLO)  hold_rhi[2*i +: 2]      <= rptr[9:8];
          if (rctl[i] && addr[8*i +: 8] == BUF2_WLO) hold_w2hi[2*i +: 2]     <= wptr2[9:8];
          if (rctl[i] && addr[8*i +: 8] == BUF2_RLO) hold_r2hi[2*i +: 2]     <= rptr2[9:8];
          if (rctl[i] && addr[8*i +: 8] == CYC_LO) begin
            hold_cyc[8*i +: 8]  <= cyc[15:8];
            hold_cyct[8*i +: 8] <= cyc[23:16];
          end
          if (rctl[i] && addr[8*i +: 8] == WATCH_LO) hold_watch_hi[8*i +: 8] <= watch_cnt[15:8];
        end
      end
    end
  end
  assign fetch_page = pg_fetch;
  assign data_page  = pg_data;

  reg [31:0] q;
  integer e;
  always @(*) begin
    for (e = 0; e < 4; e = e + 1) begin
      case (addr[8*e +: 5])  // used for 0x20..0x3F (bit 5 is 1)
        PM_PAGE[4:0]:    q[8*e +: 8] = {2'b00, pg_fetch[2*e +: 2], 2'b00, pg_data[2*e +: 2]};
        BUF_CFG[4:0]:    q[8*e +: 8] = {2'b00, rd_eng, 2'b00, wr_eng};
        BUF_WLO[4:0]:    q[8*e +: 8] = wptr[7:0];
        BUF_WHI[4:0]:    q[8*e +: 8] = {6'd0, hold_whi[2*e +: 2]};
        BUF_RLO[4:0]:    q[8*e +: 8] = rptr[7:0];
        BUF_RHI[4:0]:    q[8*e +: 8] = {6'd0, hold_rhi[2*e +: 2]};
        BUF_HI[4:0]:     q[8*e +: 8] = rd_word[15:8];
        BUF_LO[4:0]:     q[8*e +: 8] = rd_word[7:0];
        CYC_LO[4:0]:     q[8*e +: 8] = cyc[7:0];
        CYC_HI[4:0]:     q[8*e +: 8] = hold_cyc[8*e +: 8];
        CAP_CFG[4:0]:    q[8*e +: 8] = {wr_pending || cap_w1_due, cap_ovf, 3'b000, cap_src, cap_mode};
        CAP_MASK[4:0]:   q[8*e +: 8] = cap_mask;
        WATCH_CFG[4:0]:  q[8*e +: 8] = {1'b0, watch_lvl_low, watch_freeze, watch_src,
                                        watch_contend, watch_timed_out, watch_got_reply, watch_armed};
        WATCH_MASK[4:0]: q[8*e +: 8] = watch_mask;
        WATCH_LO[4:0]:   q[8*e +: 8] = watch_cnt[7:0];
        WATCH_HI[4:0]:   q[8*e +: 8] = hold_watch_hi[8*e +: 8];
        BUF2_CFG[4:0]:   q[8*e +: 8] = {2'b00, rd2_eng, 2'b00, wr2_eng};
        BUF2_WLO[4:0]:   q[8*e +: 8] = wptr2[7:0];
        BUF2_WHI[4:0]:   q[8*e +: 8] = {6'd0, hold_w2hi[2*e +: 2]};
        BUF2_RLO[4:0]:   q[8*e +: 8] = rptr2[7:0];
        BUF2_RHI[4:0]:   q[8*e +: 8] = {6'd0, hold_r2hi[2*e +: 2]};
        BUF2_HI[4:0]:    q[8*e +: 8] = rd2_word[15:8];
        BUF2_LO[4:0]:    q[8*e +: 8] = rd2_word[7:0];
        CYC_TOP[4:0]:    q[8*e +: 8] = hold_cyct[8*e +: 8];
        MSG_COUNT[4:0]:  q[8*e +: 8] = msg_count;
        CAP2_CFG[4:0]:   q[8*e +: 8] = {wr2_pending || cap2_w1_due, cap2_ovf, 3'b000, cap2_src, cap2_mode};
        CAP2_MASK[4:0]:  q[8*e +: 8] = cap2_mask;
        default:         q[8*e +: 8] = 8'h00;
      endcase
    end
  end
  assign rdata = q;

  // Drive cells on both SRAM macros' pins (#173, #208, #261).
  wire        mem_men_pin, mem_wen_pin, mem_ren_pin;
  wire [9:0]  mem_addr_pin;
  wire [15:0] mem_din_pin, mem_dout_pin;

  wire        mem2_men_pin, mem2_wen_pin, mem2_ren_pin;
  wire [9:0]  mem2_addr_pin;
  wire [15:0] mem2_din_pin, mem2_dout_pin;

`ifdef __librelane__
  sg13cmos5l_buf_4 u_men_drv (.A(mem_men), .X(mem_men_pin));
  sg13cmos5l_buf_4 u_wen_drv (.A(mem_wen), .X(mem_wen_pin));
  sg13cmos5l_buf_4 u_ren_drv (.A(mem_ren), .X(mem_ren_pin));
  sg13cmos5l_buf_4 u_addr_drv_0 (.A(mem_addr[0]), .X(mem_addr_pin[0]));
  sg13cmos5l_buf_4 u_addr_drv_1 (.A(mem_addr[1]), .X(mem_addr_pin[1]));
  sg13cmos5l_buf_4 u_addr_drv_2 (.A(mem_addr[2]), .X(mem_addr_pin[2]));
  sg13cmos5l_buf_4 u_addr_drv_3 (.A(mem_addr[3]), .X(mem_addr_pin[3]));
  sg13cmos5l_buf_4 u_addr_drv_4 (.A(mem_addr[4]), .X(mem_addr_pin[4]));
  sg13cmos5l_buf_4 u_addr_drv_5 (.A(mem_addr[5]), .X(mem_addr_pin[5]));
  sg13cmos5l_buf_4 u_addr_drv_6 (.A(mem_addr[6]), .X(mem_addr_pin[6]));
  sg13cmos5l_buf_4 u_addr_drv_7 (.A(mem_addr[7]), .X(mem_addr_pin[7]));
  sg13cmos5l_buf_4 u_addr_drv_8 (.A(mem_addr[8]), .X(mem_addr_pin[8]));
  sg13cmos5l_buf_4 u_addr_drv_9 (.A(mem_addr[9]), .X(mem_addr_pin[9]));
  sg13cmos5l_buf_4 u_din_drv_0 (.A(wr_word[0]), .X(mem_din_pin[0]));
  sg13cmos5l_buf_4 u_din_drv_1 (.A(wr_word[1]), .X(mem_din_pin[1]));
  sg13cmos5l_buf_4 u_din_drv_2 (.A(wr_word[2]), .X(mem_din_pin[2]));
  sg13cmos5l_buf_4 u_din_drv_3 (.A(wr_word[3]), .X(mem_din_pin[3]));
  sg13cmos5l_buf_4 u_din_drv_4 (.A(wr_word[4]), .X(mem_din_pin[4]));
  sg13cmos5l_buf_4 u_din_drv_5 (.A(wr_word[5]), .X(mem_din_pin[5]));
  sg13cmos5l_buf_4 u_din_drv_6 (.A(wr_word[6]), .X(mem_din_pin[6]));
  sg13cmos5l_buf_4 u_din_drv_7 (.A(wr_word[7]), .X(mem_din_pin[7]));
  sg13cmos5l_buf_4 u_din_drv_8 (.A(wr_word[8]), .X(mem_din_pin[8]));
  sg13cmos5l_buf_4 u_din_drv_9 (.A(wr_word[9]), .X(mem_din_pin[9]));
  sg13cmos5l_buf_4 u_din_drv_10 (.A(wr_word[10]), .X(mem_din_pin[10]));
  sg13cmos5l_buf_4 u_din_drv_11 (.A(wr_word[11]), .X(mem_din_pin[11]));
  sg13cmos5l_buf_4 u_din_drv_12 (.A(wr_word[12]), .X(mem_din_pin[12]));
  sg13cmos5l_buf_4 u_din_drv_13 (.A(wr_word[13]), .X(mem_din_pin[13]));
  sg13cmos5l_buf_4 u_din_drv_14 (.A(wr_word[14]), .X(mem_din_pin[14]));
  sg13cmos5l_buf_4 u_din_drv_15 (.A(wr_word[15]), .X(mem_din_pin[15]));
  sg13cmos5l_buf_4 u_dout_buf_0 (.A(mem_dout_pin[0]), .X(mem_dout[0]));
  sg13cmos5l_buf_4 u_dout_buf_1 (.A(mem_dout_pin[1]), .X(mem_dout[1]));
  sg13cmos5l_buf_4 u_dout_buf_2 (.A(mem_dout_pin[2]), .X(mem_dout[2]));
  sg13cmos5l_buf_4 u_dout_buf_3 (.A(mem_dout_pin[3]), .X(mem_dout[3]));
  sg13cmos5l_buf_4 u_dout_buf_4 (.A(mem_dout_pin[4]), .X(mem_dout[4]));
  sg13cmos5l_buf_4 u_dout_buf_5 (.A(mem_dout_pin[5]), .X(mem_dout[5]));
  sg13cmos5l_buf_4 u_dout_buf_6 (.A(mem_dout_pin[6]), .X(mem_dout[6]));
  sg13cmos5l_buf_4 u_dout_buf_7 (.A(mem_dout_pin[7]), .X(mem_dout[7]));
  sg13cmos5l_buf_4 u_dout_buf_8 (.A(mem_dout_pin[8]), .X(mem_dout[8]));
  sg13cmos5l_buf_4 u_dout_buf_9 (.A(mem_dout_pin[9]), .X(mem_dout[9]));
  sg13cmos5l_buf_4 u_dout_buf_10 (.A(mem_dout_pin[10]), .X(mem_dout[10]));
  sg13cmos5l_buf_4 u_dout_buf_11 (.A(mem_dout_pin[11]), .X(mem_dout[11]));
  sg13cmos5l_buf_4 u_dout_buf_12 (.A(mem_dout_pin[12]), .X(mem_dout[12]));
  sg13cmos5l_buf_4 u_dout_buf_13 (.A(mem_dout_pin[13]), .X(mem_dout[13]));
  sg13cmos5l_buf_4 u_dout_buf_14 (.A(mem_dout_pin[14]), .X(mem_dout[14]));
  sg13cmos5l_buf_4 u_dout_buf_15 (.A(mem_dout_pin[15]), .X(mem_dout[15]));

  sg13cmos5l_buf_4 u_men2_drv (.A(mem2_men), .X(mem2_men_pin));
  sg13cmos5l_buf_4 u_wen2_drv (.A(mem2_wen), .X(mem2_wen_pin));
  sg13cmos5l_buf_4 u_ren2_drv (.A(mem2_ren), .X(mem2_ren_pin));
  sg13cmos5l_buf_4 u_addr2_drv_0 (.A(mem2_addr[0]), .X(mem2_addr_pin[0]));
  sg13cmos5l_buf_4 u_addr2_drv_1 (.A(mem2_addr[1]), .X(mem2_addr_pin[1]));
  sg13cmos5l_buf_4 u_addr2_drv_2 (.A(mem2_addr[2]), .X(mem2_addr_pin[2]));
  sg13cmos5l_buf_4 u_addr2_drv_3 (.A(mem2_addr[3]), .X(mem2_addr_pin[3]));
  sg13cmos5l_buf_4 u_addr2_drv_4 (.A(mem2_addr[4]), .X(mem2_addr_pin[4]));
  sg13cmos5l_buf_4 u_addr2_drv_5 (.A(mem2_addr[5]), .X(mem2_addr_pin[5]));
  sg13cmos5l_buf_4 u_addr2_drv_6 (.A(mem2_addr[6]), .X(mem2_addr_pin[6]));
  sg13cmos5l_buf_4 u_addr2_drv_7 (.A(mem2_addr[7]), .X(mem2_addr_pin[7]));
  sg13cmos5l_buf_4 u_addr2_drv_8 (.A(mem2_addr[8]), .X(mem2_addr_pin[8]));
  sg13cmos5l_buf_4 u_addr2_drv_9 (.A(mem2_addr[9]), .X(mem2_addr_pin[9]));
  sg13cmos5l_buf_4 u_din2_drv_0 (.A(wr2_word[0]), .X(mem2_din_pin[0]));
  sg13cmos5l_buf_4 u_din2_drv_1 (.A(wr2_word[1]), .X(mem2_din_pin[1]));
  sg13cmos5l_buf_4 u_din2_drv_2 (.A(wr2_word[2]), .X(mem2_din_pin[2]));
  sg13cmos5l_buf_4 u_din2_drv_3 (.A(wr2_word[3]), .X(mem2_din_pin[3]));
  sg13cmos5l_buf_4 u_din2_drv_4 (.A(wr2_word[4]), .X(mem2_din_pin[4]));
  sg13cmos5l_buf_4 u_din2_drv_5 (.A(wr2_word[5]), .X(mem2_din_pin[5]));
  sg13cmos5l_buf_4 u_din2_drv_6 (.A(wr2_word[6]), .X(mem2_din_pin[6]));
  sg13cmos5l_buf_4 u_din2_drv_7 (.A(wr2_word[7]), .X(mem2_din_pin[7]));
  sg13cmos5l_buf_4 u_din2_drv_8 (.A(wr2_word[8]), .X(mem2_din_pin[8]));
  sg13cmos5l_buf_4 u_din2_drv_9 (.A(wr2_word[9]), .X(mem2_din_pin[9]));
  sg13cmos5l_buf_4 u_din2_drv_10 (.A(wr2_word[10]), .X(mem2_din_pin[10]));
  sg13cmos5l_buf_4 u_din2_drv_11 (.A(wr2_word[11]), .X(mem2_din_pin[11]));
  sg13cmos5l_buf_4 u_din2_drv_12 (.A(wr2_word[12]), .X(mem2_din_pin[12]));
  sg13cmos5l_buf_4 u_din2_drv_13 (.A(wr2_word[13]), .X(mem2_din_pin[13]));
  sg13cmos5l_buf_4 u_din2_drv_14 (.A(wr2_word[14]), .X(mem2_din_pin[14]));
  sg13cmos5l_buf_4 u_din2_drv_15 (.A(wr2_word[15]), .X(mem2_din_pin[15]));
  sg13cmos5l_buf_4 u_dout2_buf_0 (.A(mem2_dout_pin[0]), .X(mem2_dout[0]));
  sg13cmos5l_buf_4 u_dout2_buf_1 (.A(mem2_dout_pin[1]), .X(mem2_dout[1]));
  sg13cmos5l_buf_4 u_dout2_buf_2 (.A(mem2_dout_pin[2]), .X(mem2_dout[2]));
  sg13cmos5l_buf_4 u_dout2_buf_3 (.A(mem2_dout_pin[3]), .X(mem2_dout[3]));
  sg13cmos5l_buf_4 u_dout2_buf_4 (.A(mem2_dout_pin[4]), .X(mem2_dout[4]));
  sg13cmos5l_buf_4 u_dout2_buf_5 (.A(mem2_dout_pin[5]), .X(mem2_dout[5]));
  sg13cmos5l_buf_4 u_dout2_buf_6 (.A(mem2_dout_pin[6]), .X(mem2_dout[6]));
  sg13cmos5l_buf_4 u_dout2_buf_7 (.A(mem2_dout_pin[7]), .X(mem2_dout[7]));
  sg13cmos5l_buf_4 u_dout2_buf_8 (.A(mem2_dout_pin[8]), .X(mem2_dout[8]));
  sg13cmos5l_buf_4 u_dout2_buf_9 (.A(mem2_dout_pin[9]), .X(mem2_dout[9]));
  sg13cmos5l_buf_4 u_dout2_buf_10 (.A(mem2_dout_pin[10]), .X(mem2_dout[10]));
  sg13cmos5l_buf_4 u_dout2_buf_11 (.A(mem2_dout_pin[11]), .X(mem2_dout[11]));
  sg13cmos5l_buf_4 u_dout2_buf_12 (.A(mem2_dout_pin[12]), .X(mem2_dout[12]));
  sg13cmos5l_buf_4 u_dout2_buf_13 (.A(mem2_dout_pin[13]), .X(mem2_dout[13]));
  sg13cmos5l_buf_4 u_dout2_buf_14 (.A(mem2_dout_pin[14]), .X(mem2_dout[14]));
  sg13cmos5l_buf_4 u_dout2_buf_15 (.A(mem2_dout_pin[15]), .X(mem2_dout[15]));
`else
  assign mem_men_pin   = mem_men;
  assign mem_wen_pin   = mem_wen;
  assign mem_ren_pin   = mem_ren;
  assign mem_addr_pin  = mem_addr;
  assign mem_din_pin   = wr_word;
  assign mem_dout      = mem_dout_pin;

  assign mem2_men_pin  = mem2_men;
  assign mem2_wen_pin  = mem2_wen;
  assign mem2_ren_pin  = mem2_ren;
  assign mem2_addr_pin = mem2_addr;
  assign mem2_din_pin  = wr2_word;
  assign mem2_dout     = mem2_dout_pin;
`endif

  RM_IHPSG13_1P_1024x16_c2_bm_bist u_sram (
      .A_CLK      (clk),
      .A_MEN      (mem_men_pin),
      .A_WEN      (mem_wen_pin),
      .A_REN      (mem_ren_pin),
      .A_ADDR     (mem_addr_pin),
      .A_DIN      (mem_din_pin),
      .A_DLY      (1'b1),
      .A_DOUT     (mem_dout_pin),
      .A_BM       (16'hFFFF),
      .A_BIST_CLK (1'b0),
      .A_BIST_EN  (1'b0),
      .A_BIST_MEN (1'b0),
      .A_BIST_WEN (1'b0),
      .A_BIST_REN (1'b0),
      .A_BIST_ADDR(10'h000),
      .A_BIST_DIN (16'h0000),
      .A_BIST_BM  (16'h0000)
  );

  RM_IHPSG13_1P_1024x16_c2_bm_bist u_sram_b (
      .A_CLK      (clk),
      .A_MEN      (mem2_men_pin),
      .A_WEN      (mem2_wen_pin),
      .A_REN      (mem2_ren_pin),
      .A_ADDR     (mem2_addr_pin),
      .A_DIN      (mem2_din_pin),
      .A_DLY      (1'b1),
      .A_DOUT     (mem2_dout_pin),
      .A_BM       (16'hFFFF),
      .A_BIST_CLK (1'b0),
      .A_BIST_EN  (1'b0),
      .A_BIST_MEN (1'b0),
      .A_BIST_WEN (1'b0),
      .A_BIST_REN (1'b0),
      .A_BIST_ADDR(10'h000),
      .A_BIST_DIN (16'h0000),
      .A_BIST_BM  (16'h0000)
  );

endmodule

`default_nettype wire
