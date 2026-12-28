/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Optional BRAM-Backed SPI Mode 0 `0x03`-READ Flash Responder (`fpga/icepi_zero/`).
 *
 * Lives strictly OUTSIDE `tt_um_2amlogic_protocol_emulator` inside the Icepi Zero
 * FPGA bench wrapper (`icepi_zero_top.v`) as an optional bench stand-in when a
 * physical 3.3 V Winbond `W25Q128JV` flash module is not fitted to the 40-pin
 * header. Disabled by default (`enable == 1'b0`), in which case `spi_miso_oe` is
 * permanently `0` and `u_dut` reads the physical `uio_io[2]` header pin directly.
 *
 * When `enable == 1'b1`:
 *   - Answers standard SPI Mode 0 `0x03` (`READ`) + 24-bit MSB-first byte address
 *     transactions driven by the DUT's unmodified Boot ROM (`strap = 01`) or
 *     multi-image supervisor firmware on `uio[0]` (`/CS`), `uio[1]` (`MOSI`),
 *     `uio[2]` (`MISO`), and `uio[3]` (`SCK`).
 *   - Stores up to `FLASH_BYTES` (default `16,384` bytes = `32 x 512`-byte images,
 *     covering the full `12,288`-byte 12-slot `DR 0030` `firmware/flash_layout.json`
 *     layout and mapped onto `8` ECP5 `DP16KD` EBR block RAMs with zero inferred
 *     latches), staged at runtime over USB-UART via `host_bridge` (`CMD_STAGE_FLASH`).
 *   - Muxes `spi_miso` onto `dut_uio_in[2]` inside the FPGA wrapper only while
 *     selected in the `0x03` data phase, never driving the external `uio_io[2]`
 *     header pad.
 */

`default_nettype none

module spi_flash_bram #(
    parameter integer FLASH_BYTES = 16384,
    parameter integer ADDR_BITS   = 14
) (
    input  wire                 clk,
    input  wire                 rst_n,
    input  wire                 enable,

    // Host-bridge staging write port
    input  wire                 wr_en,
    input  wire [ADDR_BITS-1:0] wr_addr,
    input  wire [7:0]           wr_data,

    // DUT `uio` SPI Mode 0 observation & internal MISO response
    input  wire                 spi_cs_n,
    input  wire                 spi_mosi,
    input  wire                 spi_sck,
    output reg                  spi_miso,
    output reg                  spi_miso_oe
);

  reg [7:0] flash_ram [0:FLASH_BYTES-1];
  reg [7:0] flash_rd_data;

  reg                  prev_sck;
  reg [5:0]            hdr_cnt;
  reg [7:0]            cmd_shift;
  reg [22:0]           addr_shift;
  reg                  cmd_ok;
  reg                  data_active;
  reg [2:0]            bit_idx;
  reg [7:0]            shift_out;
  reg [ADDR_BITS-1:0]  rd_ptr;

  wire active_txn = enable && !spi_cs_n;
  wire sck_rise   = active_txn &&  spi_sck && !prev_sck;
  wire sck_fall   = active_txn && !spi_sck &&  prev_sck;

  wire [23:0]          full_addr24 = {addr_shift, spi_mosi};
  wire [ADDR_BITS-1:0] start_addr  = full_addr24[ADDR_BITS-1:0];
  wire [ADDR_BITS-1:0] next_ptr    = rd_ptr + {{(ADDR_BITS-1){1'b0}}, 1'b1};

  wire latch_first_byte = sck_fall && cmd_ok && !data_active && (hdr_cnt == 6'd32);
  wire latch_next_byte  = sck_fall && cmd_ok &&  data_active && (bit_idx == 3'd7);

  wire [ADDR_BITS-1:0] rd_addr = (sck_rise && (hdr_cnt == 6'd31))        ? start_addr :
                                 (latch_first_byte || latch_next_byte)   ? next_ptr   :
                                                                           rd_ptr;

  // Synchronous ECP5 `DP16KD` EBR inference (no async reset on RAM output)
  always @(posedge clk) begin
    if (wr_en) begin
      flash_ram[wr_addr] <= wr_data;
    end
    flash_rd_data <= flash_ram[rd_addr];
  end

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      prev_sck    <= 1'b0;
      hdr_cnt     <= 6'd0;
      cmd_shift   <= 8'h00;
      addr_shift  <= 23'd0;
      cmd_ok      <= 1'b0;
      data_active <= 1'b0;
      bit_idx     <= 3'd0;
      shift_out   <= 8'h00;
      rd_ptr      <= {ADDR_BITS{1'b0}};
      spi_miso    <= 1'b1;
      spi_miso_oe <= 1'b0;
    end else if (!active_txn) begin
      prev_sck    <= spi_sck;
      hdr_cnt     <= 6'd0;
      cmd_shift   <= 8'h00;
      addr_shift  <= 23'd0;
      cmd_ok      <= 1'b0;
      data_active <= 1'b0;
      bit_idx     <= 3'd0;
      shift_out   <= 8'h00;
      spi_miso    <= 1'b1;
      spi_miso_oe <= 1'b0;
    end else begin
      prev_sck <= spi_sck;

      if (sck_rise) begin
        if (hdr_cnt < 6'd8) begin
          cmd_shift <= {cmd_shift[6:0], spi_mosi};
          if (hdr_cnt == 6'd7) begin
            cmd_ok <= ({cmd_shift[6:0], spi_mosi} == 8'h03);
          end
          hdr_cnt <= hdr_cnt + 6'd1;
        end else if (hdr_cnt < 6'd32) begin
          if (hdr_cnt < 6'd31) begin
            addr_shift <= {addr_shift[21:0], spi_mosi};
          end else begin
            rd_ptr <= start_addr;
          end
          hdr_cnt <= hdr_cnt + 6'd1;
        end
      end else if (sck_fall && cmd_ok) begin
        if (!data_active && (hdr_cnt == 6'd32)) begin
          data_active <= 1'b1;
          spi_miso_oe <= 1'b1;
          spi_miso    <= flash_rd_data[7];
          shift_out   <= {flash_rd_data[6:0], 1'b0};
          bit_idx     <= 3'd0;
          rd_ptr      <= next_ptr;
        end else if (data_active) begin
          if (bit_idx < 3'd7) begin
            spi_miso  <= shift_out[7];
            shift_out <= {shift_out[6:0], 1'b0};
            bit_idx   <= bit_idx + 3'd1;
          end else begin
            spi_miso  <= flash_rd_data[7];
            shift_out <= {flash_rd_data[6:0], 1'b0};
            bit_idx   <= 3'd0;
            rd_ptr    <= next_ptr;
          end
        end
      end
    end
  end

endmodule

`default_nettype wire
