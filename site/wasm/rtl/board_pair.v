/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Two protocol emulator boards on one wire, for the browser build of
 * issue #899 (epic #889 phase 2). A bench-only wrapper, in the spirit of
 * `verification/duts/can_pair_top.v`: it instantiates the unmodified
 * `tt_um_2amlogic_protocol_emulator` twice and adds only what a board has
 * around the chip -- the DR 0030 pin map's pull-ups, one serial NOR flash per
 * board on `uio[0..3]`, and the two wires of the bus row. The design under
 * test is `src/` and `rtl/` unchanged.
 *
 * The same file is simulated by Icarus Verilog (the normal simulation, the
 * reference of the cycle check) and compiled by Verilator to WebAssembly (what
 * the page runs), so both sides resolve the pads, the flash and the wires
 * with one source. Everything here is cycle based: the flash samples the
 * lines the chip drove at a rising clock edge on the following falling edge,
 * and presents its next MISO bit from then on, so the chip reads it at the
 * next rising edge -- the arrangement of the cocotb board in
 * `verification/test_firmware_end_to_end.py` (MISO driven 1 ns after the
 * lines change) seen from the chip's own sampling edges.
 *
 * The flash images are not read from files here: `flash_we` writes one byte
 * per clock into either board's flash while that board is in reset, which is
 * how the testbench and the WebAssembly harness both load them.
 *
 * Pins (`spec/decision-records/0030-emulator-pin-map-and-flash-layout.md`):
 *   uio[0] CS0   flash, pull-up          uio[4] W0  pull-up
 *   uio[1] MOSI  flash, no pull (0)      uio[5] W1  TXD, pull-up
 *   uio[2] MISO  flash drives or 0       uio[6] W2  RXD
 *   uio[3] SCK   flash, no pull (0)      uio[7] W3  pull-up
 * Each board's W1 line is its own driver when `uio_oe[5]` is set and the
 * pull-up otherwise. UART crosses the two TX lines. CAN feeds the AND of
 * both TX lines back to both receivers, like the FPGA bench's CAN_SHARED.
 */

`default_nettype none

module spi_flash_model #(
    parameter ADDR_BITS = 13
) (
    input  wire               clk,
    input  wire               rst_n,      // low: state cleared, and `wr` may load the image
    input  wire               wr,
    input  wire [ADDR_BITS-1:0] wr_addr,
    input  wire [7:0]         wr_data,
    input  wire               cs_n,
    input  wire               sck,
    input  wire               mosi,
    output wire               miso,
    output wire               driving
);
  reg [7:0] mem [0:(1 << ADDR_BITS) - 1];

  reg [7:0]  opcode;
  reg [23:0] addr;
  reg [15:0] nbits;        // rising edges since CS fell
  reg        cs_prev, sck_prev;
  reg [ADDR_BITS-1:0] cur_addr;
  reg [2:0]  cur_bit;
  reg        miso_q;
  reg        driving_r;

  always @(negedge clk) begin
    if (wr) begin
      mem[wr_addr] <= wr_data;            // the image, one byte per clock, in reset
    end else if (!rst_n) begin
      cs_prev   <= 1'b1;
      sck_prev  <= 1'b0;
      nbits     <= 16'd0;
      driving_r <= 1'b0;
      opcode    <= 8'h00;
      addr      <= 24'd0;
      cur_bit   <= 3'd7;
      miso_q    <= 1'b0;
    end else begin
      cs_prev <= cs_n;
      sck_prev <= sck;
      if (cs_n) begin
        driving_r <= 1'b0;
      end else if (cs_prev) begin
        nbits    <= 16'd0;
        driving_r <= 1'b0;
      end else begin
        if (sck && !sck_prev) begin
          nbits <= nbits + 16'd1;
          if (nbits < 16'd8)
            opcode <= {opcode[6:0], mosi};
          else if (nbits < 16'd32)
            addr <= {addr[22:0], mosi};
        end else if (!sck && sck_prev) begin
          if (nbits >= 16'd32 && opcode == 8'h03) begin
            if (nbits == 16'd32) begin
              driving_r <= 1'b1;
              cur_addr  <= addr[ADDR_BITS-1:0];
              cur_bit   <= 3'd7;
              miso_q    <= mem[addr[ADDR_BITS-1:0]][7];
            end else if (cur_bit == 3'd0) begin
              cur_addr  <= cur_addr + {{(ADDR_BITS-1){1'b0}}, 1'b1};
              cur_bit   <= 3'd7;
              miso_q    <= mem[cur_addr + {{(ADDR_BITS-1){1'b0}}, 1'b1}][7];
            end else begin
              cur_bit   <= cur_bit - 3'd1;
              miso_q    <= mem[cur_addr][cur_bit - 3'd1];
            end
          end
        end
      end
    end
  end

  assign miso    = miso_q;
  assign driving = driving_r;
endmodule

module board_pair (
    input  wire       clk,
    input  wire       rst_n_a,
    input  wire       rst_n_b,
    input  wire       ena,
    input  wire       can_shared,     // bench wiring selection, outside both chips
    input  wire [7:0] ui_in_a,
    input  wire [7:0] ui_in_b,
    // The flash images go in through these while both boards are in reset:
    // one byte per clock on `flash_we` (the harness and the testbench alike).
    input  wire        flash_we,
    input  wire        flash_sel,      // 0: board A, 1: board B
    input  wire [12:0] flash_addr,
    input  wire [7:0]  flash_data,
    output wire [7:0] uo_out_a,
    output wire [7:0] uio_out_a,
    output wire [7:0] uio_oe_a,
    output wire [7:0] uio_in_a,
    output wire [7:0] uo_out_b,
    output wire [7:0] uio_out_b,
    output wire [7:0] uio_oe_b,
    output wire [7:0] uio_in_b,
    // What the scene needs from inside each chip, in one word each (the
    // cycle check compares these too): the supervisor's mailbox and engine
    // state, the Engine 2 pin masks, the secondary-SRAM loaded flags, and
    // Engine 0's and Engine 2's fetch state. B also reports its secondary writes.
    output wire [63:0] ob_a,
    output wire [63:0] ob_b,
    // Every top-level pin of both boards, one word:
    // {uio_in_b[63:56], uio_in_a[55:48], uio_out_b[47:40], uio_oe_b[39:32],
    //  uo_out_b[31:24], uio_out_a[23:16], uio_oe_a[15:8], uo_out_a[7:0]}
    output wire [63:0] pins
);
  assign pins = {uio_in_b, uio_in_a, uio_out_b, uio_oe_b, uo_out_b, uio_out_a, uio_oe_a, uo_out_a};
  wire a_miso, a_miso_driving, b_miso, b_miso_driving;

  wire a_w1 = uio_oe_a[5] ? uio_out_a[5] : 1'b1;
  wire b_w1 = uio_oe_b[5] ? uio_out_b[5] : 1'b1;
  wire can_bus = a_w1 & b_w1;

  // Latch the secondary SRAM write that actually committed on this edge.
  // Engine zero encodes no write; only engines 1..3 have this write port.
  reg [9:0] b_sec_write;
  always @(posedge clk) begin
    if (rst_n_b && (u_b.sec_pm_we_1 || u_b.sec_pm_we_2 || u_b.sec_pm_we_3))
      b_sec_write <= {u_b.cfg_target_eng, u_b.pm_addr};
    else
      b_sec_write <= 10'd0;
  end

  assign ob_a = {u_a.mbox_valid, u_a.mbox_data_0, u_a.eng_run_mask, u_a.uo_mask_2, u_a.uio_mask_2,
                 u_a.sec_sw_loaded_1, u_a.sec_sw_loaded_2, u_a.sec_sw_loaded_3,
                 u_a.u_eng2_pm.serial_loaded, u_a.u_core.fetch_rom, u_a.u_core.pc,
                 u_a.u_eng2_core.fetch_valid, u_a.u_eng2_core.pc, 10'b0};
  assign ob_b = {u_b.mbox_valid, u_b.mbox_data_0, u_b.eng_run_mask, u_b.uo_mask_2, u_b.uio_mask_2,
                 u_b.sec_sw_loaded_1, u_b.sec_sw_loaded_2, u_b.sec_sw_loaded_3,
                 u_b.u_eng2_pm.serial_loaded, u_b.u_core.fetch_rom, u_b.u_core.pc,
                 u_b.u_eng2_core.fetch_valid, u_b.u_eng2_core.pc, b_sec_write};

  assign uio_in_a = {uio_oe_a[7] ? uio_out_a[7] : 1'b1,   // W3 pull-up
                     can_shared ? can_bus : b_w1,          // W2 RX
                     a_w1,                                 // W1 TX
                     uio_oe_a[4] ? uio_out_a[4] : 1'b1,   // W0 pull-up
                     uio_oe_a[3] ? uio_out_a[3] : 1'b0,   // SCK
                     a_miso_driving ? a_miso : 1'b0,      // MISO
                     uio_oe_a[1] ? uio_out_a[1] : 1'b0,   // MOSI
                     uio_oe_a[0] ? uio_out_a[0] : 1'b1};  // CS0 pull-up

  assign uio_in_b = {uio_oe_b[7] ? uio_out_b[7] : 1'b1,
                     can_shared ? can_bus : a_w1,
                     b_w1,
                     uio_oe_b[4] ? uio_out_b[4] : 1'b1,
                     uio_oe_b[3] ? uio_out_b[3] : 1'b0,
                     b_miso_driving ? b_miso : 1'b0,
                     uio_oe_b[1] ? uio_out_b[1] : 1'b0,
                     uio_oe_b[0] ? uio_out_b[0] : 1'b1};

  spi_flash_model u_flash_a (
      .clk(clk), .rst_n(rst_n_a), .wr(flash_we && !flash_sel), .wr_addr(flash_addr), .wr_data(flash_data),
      .cs_n(uio_in_a[0]), .sck(uio_in_a[3]), .mosi(uio_in_a[1]), .miso(a_miso), .driving(a_miso_driving));
  spi_flash_model u_flash_b (
      .clk(clk), .rst_n(rst_n_b), .wr(flash_we && flash_sel), .wr_addr(flash_addr), .wr_data(flash_data),
      .cs_n(uio_in_b[0]), .sck(uio_in_b[3]), .mosi(uio_in_b[1]), .miso(b_miso), .driving(b_miso_driving));

  tt_um_2amlogic_protocol_emulator u_a (
      .ui_in  (ui_in_a),
      .uo_out (uo_out_a),
      .uio_in (uio_in_a),
      .uio_out(uio_out_a),
      .uio_oe (uio_oe_a),
      .ena    (ena),
      .clk    (clk),
      .rst_n  (rst_n_a)
  );

  tt_um_2amlogic_protocol_emulator u_b (
      .ui_in  (ui_in_b),
      .uo_out (uo_out_b),
      .uio_in (uio_in_b),
      .uio_out(uio_out_b),
      .uio_oe (uio_oe_b),
      .ena    (ena),
      .clk    (clk),
      .rst_n  (rst_n_b)
  );
endmodule

`default_nettype wire
