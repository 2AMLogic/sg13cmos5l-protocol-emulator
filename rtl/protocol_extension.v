/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Control indices 0x20..0x29 (DR 0037): program pages, a 1,024-word buffer
 * shared by the engines, and a free-running cycle counter. Nothing here knows
 * about any protocol.
 *
 *   0x20 PM_PAGE   [1:0] page used by PM_DATA_*; [5:4] page the next RUN enters
 *                  (reads back the page now executing in [5:4])
 *   0x21 BUF_CFG   Engine 0 writes: [1:0] writing engine, [5:4] reading engine
 *   0x22 BUF_WLO   write pointer, low byte. Reading it also holds the high bits
 *   0x23 BUF_WHI   write pointer, bits 9:8 (read: as held by BUF_WLO)
 *   0x24 BUF_RLO   read pointer, low byte. Reading it also holds the high bits
 *   0x25 BUF_RHI   read pointer, bits 9:8 (read: as held by BUF_RLO)
 *   0x26 BUF_HI    W: high byte of the next word. R: high byte at the read pointer
 *   0x27 BUF_LO    W: store the word, pointer + 1. R: low byte, pointer + 1
 *   0x28 CYC_LO    cycle counter, low byte. Reading it also holds the high byte
 *   0x29 CYC_HI    cycle counter, high byte as held by CYC_LO
 *
 * Every access takes one cycle. The macro has one port, so the writer has it on
 * even cycles and the reader on odd ones: neither can delay the other. That
 * gives two rules a program must keep, both visible in its cycle listing:
 *   - two BUF_LO writes are at least 2 cycles apart;
 *   - BUF_HI/BUF_LO are read at least 4 cycles after the read pointer moves.
 * The write pointer reads as moved only when the word is in the macro. A reader
 * whose pointer has been at that word for 4 cycles may read it 2 cycles after
 * seeing the write pointer move.
 *
 * A stored word keeps the address it was stored at, so the write pointer may be
 * moved in the very next cycle, and a store that has executed completes even if
 * its engine is stopped. BUF_HI is cleared when the writing engine is reset and
 * by BUF_CFG. The macro is not read until a word has been stored, so BUF_HI and
 * BUF_LO read 0 until then instead of the macro's power-up contents.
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
    output wire [31:0] rdata,
    output wire [7:0]  fetch_page,  // 2 bits per engine
    output wire [7:0]  data_page
);

  localparam [7:0] PM_PAGE = 8'h20, BUF_CFG = 8'h21, BUF_WLO = 8'h22, BUF_WHI = 8'h23,
                   BUF_RLO = 8'h24, BUF_RHI = 8'h25, BUF_HI  = 8'h26, BUF_LO  = 8'h27,
                   CYC_LO  = 8'h28, CYC_HI  = 8'h29;

  reg [15:0] cyc;
  reg [1:0]  wr_eng, rd_eng;
  reg [9:0]  wnext, wr_addr, rptr;
  reg [7:0]  wr_hi;
  reg [15:0] wr_word, rd_word;
  reg        wr_pending, wr_moved, rd_done, stored;
  wire [15:0] mem_dout;

  wire       w_ctl = wctl[wr_eng], r_wctl = wctl[rd_eng], r_rctl = rctl[rd_eng];
  wire [7:0] w_addr = addr[8*wr_eng +: 8], r_addr = addr[8*rd_eng +: 8];
  wire [7:0] w_data = wdata[8*wr_eng +: 8], r_data = wdata[8*rd_eng +: 8];

  wire       mem_wen = !cyc[0] && wr_pending;
  wire       mem_ren = cyc[0] && stored;
  wire       mem_men = mem_wen || mem_ren;
  wire [9:0] mem_addr = cyc[0] ? rptr : wr_addr;
  // What a program reads: a pending word does not count yet, but a pointer the
  // program has just set reads back at once.
  wire [9:0] wptr = (wr_pending && !wr_moved) ? wr_addr : wnext;

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      cyc <= 16'd0;
      wr_eng <= 2'd0;
      rd_eng <= 2'd0;
      wnext <= 10'd0;
      wr_addr <= 10'd0;
      stored <= 1'b0;
      rptr <= 10'd0;
      wr_hi <= 8'd0;
      wr_word <= 16'd0;
      rd_word <= 16'd0;
      wr_pending <= 1'b0;
      wr_moved <= 1'b0;
      rd_done <= 1'b0;
    end else begin
      cyc <= cyc + 16'd1;
      if (wctl[0] && addr[7:0] == BUF_CFG) begin
        wr_eng <= wdata[1:0];
        rd_eng <= wdata[5:4];
      end
      if (mem_wen) begin
        wr_pending <= 1'b0;
        stored <= 1'b1;
      end
      if (w_ctl) begin
        case (w_addr)
          BUF_WLO: begin
            wnext[7:0] <= w_data;
            wr_moved <= 1'b1;
          end
          BUF_WHI: begin
            wnext[9:8] <= w_data[1:0];
            wr_moved <= 1'b1;
          end
          BUF_HI:  wr_hi <= w_data;
          BUF_LO: begin
            wr_word <= {wr_hi, w_data};
            wr_addr <= wnext;
            wnext <= wnext + 10'd1;
            wr_pending <= 1'b1;
            wr_moved <= 1'b0;
          end
          default: ;
        endcase
      end
      if (!eng_rst_n[wr_eng] || (wctl[0] && addr[7:0] == BUF_CFG)) wr_hi <= 8'd0;
      if (r_wctl && r_addr == BUF_RLO) rptr[7:0] <= r_data;
      if (r_wctl && r_addr == BUF_RHI) rptr[9:8] <= r_data[1:0];
      if (r_rctl && r_addr == BUF_LO)  rptr <= rptr + 10'd1;
      rd_done <= mem_ren;
      if (rd_done) rd_word <= mem_dout;
    end
  end

  // Per-engine state, two bits per engine (hold_cyc: eight). Reset by rst_n alone
  // and cleared while the engine is stopped, so no flop depends on a gated reset.
  reg [7:0]  pg_data, pg_run, pg_fetch, hold_whi, hold_rhi;
  reg [31:0] hold_cyc;
  integer i;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      pg_data  <= 8'd0;
      pg_run   <= 8'd0;
      pg_fetch <= 8'd0;
      hold_whi <= 8'd0;
      hold_rhi <= 8'd0;
      hold_cyc <= 32'd0;
    end else begin
      for (i = 0; i < 4; i = i + 1) begin
        if (!eng_rst_n[i]) begin
          pg_data[2*i +: 2]  <= 2'd0;
          pg_run[2*i +: 2]   <= 2'd0;
          pg_fetch[2*i +: 2] <= 2'd0;
          hold_whi[2*i +: 2] <= 2'd0;
          hold_rhi[2*i +: 2] <= 2'd0;
          hold_cyc[8*i +: 8] <= 8'd0;
        end else begin
          if (wctl[i] && addr[8*i +: 8] == PM_PAGE) begin
            pg_data[2*i +: 2] <= wdata[8*i +: 2];
            pg_run[2*i +: 2]  <= wdata[8*i+4 +: 2];
          end
          if (run_strobe[i]) pg_fetch[2*i +: 2] <= pg_run[2*i +: 2];
          if (rctl[i] && addr[8*i +: 8] == BUF_WLO) hold_whi[2*i +: 2] <= wptr[9:8];
          if (rctl[i] && addr[8*i +: 8] == BUF_RLO) hold_rhi[2*i +: 2] <= rptr[9:8];
          if (rctl[i] && addr[8*i +: 8] == CYC_LO)  hold_cyc[8*i +: 8] <= cyc[15:8];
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
      case (addr[8*e +: 4])  // used only for 0x20..0x2F
        PM_PAGE[3:0]: q[8*e +: 8] = {2'b00, pg_fetch[2*e +: 2], 2'b00, pg_data[2*e +: 2]};
        BUF_CFG[3:0]: q[8*e +: 8] = {2'b00, rd_eng, 2'b00, wr_eng};
        BUF_WLO[3:0]: q[8*e +: 8] = wptr[7:0];
        BUF_WHI[3:0]: q[8*e +: 8] = {6'd0, hold_whi[2*e +: 2]};
        BUF_RLO[3:0]: q[8*e +: 8] = rptr[7:0];
        BUF_RHI[3:0]: q[8*e +: 8] = {6'd0, hold_rhi[2*e +: 2]};
        BUF_HI[3:0]:  q[8*e +: 8] = rd_word[15:8];
        BUF_LO[3:0]:  q[8*e +: 8] = rd_word[7:0];
        CYC_LO[3:0]:  q[8*e +: 8] = cyc[7:0];
        CYC_HI[3:0]:  q[8*e +: 8] = hold_cyc[8*e +: 8];
        default:      q[8*e +: 8] = 8'h00;
      endcase
    end
  end
  assign rdata = q;

  // Drive cells on the macro's pins, for the reasons in protocol_program_memory.v
  // (#173, #208, #261). One named cell per bit so the SDF annotates.
  wire        mem_men_pin, mem_wen_pin, mem_ren_pin;
  wire [9:0]  mem_addr_pin;
  wire [15:0] mem_din_pin, mem_dout_pin;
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
`else
  assign mem_men_pin  = mem_men;
  assign mem_wen_pin  = mem_wen;
  assign mem_ren_pin  = mem_ren;
  assign mem_addr_pin = mem_addr;
  assign mem_din_pin  = wr_word;
  assign mem_dout     = mem_dout_pin;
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

endmodule

`default_nettype wire
