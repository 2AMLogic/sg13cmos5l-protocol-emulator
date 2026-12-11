/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Tiny Tapeout Demo-Board Full-Board Digital Twin for Hardware-in-the-Loop
 * Co-Simulation (S.2):
 *
 *   1. Real ASIC top (`tt_um_2amlogic_protocol_emulator`, RTL + vendored IHP
 *      `RM_IHPSG13_1P_256x16_c2_bm_bist` 256x16 SRAM macro, or post-PnR
 *      gate-level netlist under `-DGL_TEST`).
 *   2. True 4-state tri-state + open-drain + pull-up/pull-down board bus
 *      interconnect (`tt_board_bus_interconnect`) resolving `uio_wire[7:0]`
 *      from `uio_oe`, `uio_out`, external peripheral drivers, and Pmod pulls
 *      with live multi-driver contention detection.
 *   3. Multi-bank QSPI Pmod NOR flash (`qspi_pmod_flash`, `mole99/qspi-pmod`
 *      single-bit SPI Mode-0 `0x03 READ` on `CS0=uio[0]`, `MOSI=uio[1]`,
 *      `MISO=uio[2]`, `SCK=uio[3]`) backed by 4 x 512-byte banks loaded from
 *      `firmware/tools/mkflash.py` images.
 *   4. External reactive SPI Mode-0 peripheral responder (`ext_spi_peripheral`)
 *      shifting full-duplex MISO bytes on `SCLK`/`CS_N` and capturing MOSI.
 *   5. External reactive open-drain I2C target responder (`ext_i2c_target_0x50`)
 *      answering 7-bit address `0x50` with open-drain ACKs, register write +
 *      Repeated-START register readback, and optional `SCL` clock stretching.
 *   6. RP2040/RP2350 demo-board Host MCU BFM driving `clk` (50 MHz / 20 ns),
 *      `rst_n`, `ena`, `ui_in[7:0]` (MODE, boot straps, serial load, UART boot
 *      RX) and sampling `uo_out` (`PM_CRC`, UART boot ACK/NAK, protocol pins)
 *      across hot-swapped `rst_n` cycles in ONE continuous `vvp` simulation.
 */

`timescale 1ns / 1ps
`default_nettype none

// ---------------------------------------------------------------------------
// 1. True 4-State Open-Drain + Push-Pull Tri-State Board Bus Interconnect
// ---------------------------------------------------------------------------
module tt_board_bus_interconnect (
    input  wire [7:0] dut_uio_out,
    input  wire [7:0] dut_uio_oe,
    input  wire [7:0] ext_drv_en,
    input  wire [7:0] ext_drv_val,
    input  wire [7:0] pull_up_mask,
    input  wire [7:0] pull_down_mask,
    output wire [7:0] uio_wire,
    output wire [7:0] dut_uio_in,
    output wire [7:0] contention_mask
);
  tri [7:0] bus_net;

  genvar i;
  generate
    for (i = 0; i < 8; i = i + 1) begin : gen_pad
      // Strong pad drivers: ASIC bidirectional pad and active external device
      bufif1 (strong0, strong1) u_dut_drv (bus_net[i], dut_uio_out[i], dut_uio_oe[i]);
      bufif1 (strong0, strong1) u_ext_drv (bus_net[i], ext_drv_val[i], ext_drv_en[i]);
      // Weak PCB / Pmod pull-up and pull-down resistors
      bufif1 (weak0, weak1) u_pull_up (bus_net[i], 1'b1, pull_up_mask[i]);
      bufif1 (weak0, weak1) u_pull_dn (bus_net[i], 1'b0, pull_down_mask[i] & ~pull_up_mask[i]);

      // Digital CMOS input receiver: preserves '0', '1', and 'x' (contention),
      // while tying completely unpulled floating 'z' unused pins to '0' so
      // gate-level standard cells do not receive floating 'z' inputs.
      assign dut_uio_in[i] = (bus_net[i] === 1'bz) ? 1'b0 : bus_net[i];

      // Definite opposite strong drives constitute electrical pad contention.
      assign contention_mask[i] = (dut_uio_oe[i] === 1'b1) &&
                                  (ext_drv_en[i] === 1'b1) &&
                                  (dut_uio_out[i] !== ext_drv_val[i]);
    end
  endgenerate

  assign uio_wire = bus_net;
endmodule


// ---------------------------------------------------------------------------
// 2. Multi-Image QSPI Pmod NOR Flash (`mole99/qspi-pmod` single-bit 0x03 READ)
//    Pin map: CS0 = uio[0], MOSI = uio[1], MISO = uio[2], SCK = uio[3]
// ---------------------------------------------------------------------------
module qspi_pmod_flash (
    input  wire        enable,
    input  wire [1:0]  bank_sel,
    input  wire        cs0_n,
    input  wire        sck,
    input  wire        mosi,
    output wire        miso_oe,
    output wire        miso_out,
    output reg  [15:0] tx_count,
    output reg  [7:0]  last_opcode,
    output reg  [23:0] last_addr,
    output reg  [15:0] last_rx_bits
);
  // 4 banks x 512 bytes = 2048 bytes, loaded via $readmemh("flash_banks.hex")
  reg [7:0] flash_mem [0:2047];

  reg [15:0] rx_bits;
  reg [7:0]  cmd_reg;
  reg [23:0] addr_reg;

  reg        driving_miso;
  reg [8:0]  cur_addr;
  reg [2:0]  cur_bit;
  reg        miso_q;

  wire cs_inactive = (!enable) || (cs0_n !== 1'b0);

  initial begin
    rx_bits      = 16'd0;
    cmd_reg      = 8'h00;
    addr_reg     = 24'h000000;
    driving_miso = 1'b0;
    cur_addr     = 9'd0;
    cur_bit      = 3'd7;
    miso_q       = 1'b0;
    tx_count     = 16'd0;
    last_opcode  = 8'h00;
    last_addr    = 24'h000000;
    last_rx_bits = 16'd0;
  end

  // Sample command (8 bits) and 24-bit address MSB-first on SCK rising edges
  always @(posedge sck or posedge cs_inactive) begin
    if (cs_inactive) begin
      rx_bits  <= 16'd0;
      cmd_reg  <= 8'h00;
      addr_reg <= 24'h000000;
    end else begin
      rx_bits <= rx_bits + 16'd1;
      if (rx_bits < 16'd8) begin
        cmd_reg <= {cmd_reg[6:0], (mosi === 1'b1)};
        if (rx_bits == 16'd7) begin
          last_opcode <= {cmd_reg[6:0], (mosi === 1'b1)};
        end
      end else if (rx_bits < 16'd32) begin
        addr_reg <= {addr_reg[22:0], (mosi === 1'b1)};
        if (rx_bits == 16'd31) begin
          last_addr <= {addr_reg[22:0], (mosi === 1'b1)};
        end
      end
      last_rx_bits <= rx_bits + 16'd1;
    end
  end

  // Count completed CS0 transactions on CS rising edge
  always @(posedge cs_inactive) begin
    if (enable && rx_bits > 16'd0) begin
      tx_count <= tx_count + 16'd1;
    end
  end

  // Shift data bytes out MSB-first on SCK falling edges starting at edge 32
  wire [8:0] next_addr = cur_addr + 9'd1;
  always @(negedge sck or posedge cs_inactive) begin
    if (cs_inactive) begin
      driving_miso <= 1'b0;
      cur_addr     <= 9'd0;
      cur_bit      <= 3'd7;
      miso_q       <= 1'b0;
    end else if (rx_bits == 16'd32 && cmd_reg == 8'h03) begin
      driving_miso <= 1'b1;
      cur_addr     <= addr_reg[8:0];
      cur_bit      <= 3'd7;
      miso_q       <= flash_mem[{bank_sel, addr_reg[8:0]}][7];
    end else if (driving_miso) begin
      if (cur_bit == 3'd0) begin
        cur_addr <= next_addr;
        cur_bit  <= 3'd7;
        miso_q   <= flash_mem[{bank_sel, next_addr}][7];
      end else begin
        cur_bit  <= cur_bit - 3'd1;
        miso_q   <= flash_mem[{bank_sel, cur_addr}][cur_bit - 3'd1];
      end
    end
  end

  assign miso_oe  = (!cs_inactive) && driving_miso;
  assign miso_out = miso_q;
endmodule


// ---------------------------------------------------------------------------
// 3. External Reactive SPI Mode-0 Full-Duplex Peripheral Responder
//    Pin map (DR 0010 SPI Pmod): CS_N = uio[0], MOSI = uio[1], MISO = uio[2],
//    SCLK = uio[3]. Shifts programmable bytes (default 0xC3, 0x5A) onto MISO.
// ---------------------------------------------------------------------------
module ext_spi_peripheral (
    input  wire        clk,
    input  wire        reset_stats,
    input  wire        enable,
    input  wire [7:0]  resp_byte0,
    input  wire [7:0]  resp_byte1,
    input  wire        cs_n,
    input  wire        sclk,
    input  wire        mosi,
    output wire        miso_oe,
    output reg         miso_out,
    output reg  [15:0] burst_count,
    output reg  [7:0]  rx_byte0,
    output reg  [7:0]  rx_byte1,
    output reg  [7:0]  rx_byte2,
    output reg  [7:0]  rx_byte3,
    output reg  [7:0]  rx_byte4,
    output reg  [7:0]  rx_byte5
);
  reg        prev_cs;
  reg        prev_sclk;
  reg        active;
  reg [3:0]  tx_bit_idx;
  reg [3:0]  rx_bit_idx;
  reg [7:0]  cur_tx_byte;
  reg [7:0]  cur_rx_shift;

  wire cs_lvl   = (cs_n === 1'b0) ? 1'b0 : 1'b1;
  wire sclk_lvl = (sclk === 1'b1) ? 1'b1 : 1'b0;
  wire mosi_lvl = (mosi === 1'b1) ? 1'b1 : 1'b0;

  initial begin
    prev_cs      = 1'b1;
    prev_sclk    = 1'b0;
    active       = 1'b0;
    tx_bit_idx   = 4'd0;
    rx_bit_idx   = 4'd0;
    cur_tx_byte  = 8'h00;
    cur_rx_shift = 8'h00;
    miso_out     = 1'b0;
    burst_count  = 16'd0;
    rx_byte0     = 8'h00;
    rx_byte1     = 8'h00;
    rx_byte2     = 8'h00;
    rx_byte3     = 8'h00;
    rx_byte4     = 8'h00;
    rx_byte5     = 8'h00;
  end

  // Synchronous board-side peripheral sampling on negedge clk (10 ns after
  // DUT posedge updates, placing MISO responses cleanly on the 20 ns grid).
  always @(negedge clk) begin
    if (reset_stats || !enable) begin
      prev_cs      <= 1'b1;
      prev_sclk    <= 1'b0;
      active       <= 1'b0;
      tx_bit_idx   <= 4'd0;
      rx_bit_idx   <= 4'd0;
      cur_tx_byte  <= 8'h00;
      cur_rx_shift <= 8'h00;
      miso_out     <= 1'b0;
      if (reset_stats) begin
        burst_count <= 16'd0;
        rx_byte0    <= 8'h00;
        rx_byte1    <= 8'h00;
        rx_byte2    <= 8'h00;
        rx_byte3    <= 8'h00;
        rx_byte4    <= 8'h00;
        rx_byte5    <= 8'h00;
      end
    end else begin
      if (prev_cs == 1'b1 && cs_lvl == 1'b0) begin
        // CS falling edge starts a new Mode-0 burst: present MSB (bit 7)
        active       <= 1'b1;
        cur_tx_byte  <= (burst_count[0] == 1'b0) ? resp_byte0 : resp_byte1;
        miso_out     <= (burst_count[0] == 1'b0) ? resp_byte0[7] : resp_byte1[7];
        tx_bit_idx   <= 4'd1;
        rx_bit_idx   <= 4'd0;
        cur_rx_shift <= 8'h00;
      end else if (prev_cs == 1'b0 && cs_lvl == 1'b1) begin
        // CS rising edge finishes burst
        if (active) begin
          case (burst_count)
            16'd0: rx_byte0 <= cur_rx_shift;
            16'd1: rx_byte1 <= cur_rx_shift;
            16'd2: rx_byte2 <= cur_rx_shift;
            16'd3: rx_byte3 <= cur_rx_shift;
            16'd4: rx_byte4 <= cur_rx_shift;
            16'd5: rx_byte5 <= cur_rx_shift;
            default: ;
          endcase
          burst_count <= burst_count + 16'd1;
        end
        active   <= 1'b0;
        miso_out <= 1'b0;
      end else if (active && cs_lvl == 1'b0) begin
        // Mode 0: sample MOSI on rising SCLK edge; shift MISO on falling edge
        if (prev_sclk == 1'b0 && sclk_lvl == 1'b1) begin
          if (rx_bit_idx < 4'd8) begin
            cur_rx_shift <= {cur_rx_shift[6:0], mosi_lvl};
            rx_bit_idx   <= rx_bit_idx + 4'd1;
          end
        end else if (prev_sclk == 1'b1 && sclk_lvl == 1'b0) begin
          if (tx_bit_idx < 4'd8) begin
            miso_out   <= cur_tx_byte[7 - tx_bit_idx];
            tx_bit_idx <= tx_bit_idx + 4'd1;
          end
        end
      end
      prev_cs   <= cs_lvl;
      prev_sclk <= sclk_lvl;
    end
  end

  // SPI peripheral owns the MISO line while its Pmod is connected
  assign miso_oe = enable;
endmodule


// ---------------------------------------------------------------------------
// 4. External Reactive Open-Drain I2C Target Responder (7-bit Address 0x50)
//    Strictly open-drain (only ever pulls SCL/SDA to 0, never drives 1!).
//    Supports register write (e.g. ptr 0x5A), Repeated-START register readback
//    (reg[0x5A] = 0xB4), and optional SCL clock stretching.
// ---------------------------------------------------------------------------
module ext_i2c_target_0x50 #(
    parameter [6:0] TARGET_ADDR = 7'h50
) (
    input  wire        clk,
    input  wire        reset_stats,
    input  wire        enable,
    input  wire        stretch_en,
    input  wire        scl_in_raw,
    input  wire        sda_in_raw,
    output reg         scl_pull_low,
    output reg         sda_pull_low,
    output reg  [15:0] start_count,
    output reg  [15:0] stop_count,
    output reg  [15:0] ack_count,
    output reg  [15:0] rx_byte_count,
    output reg  [15:0] tx_byte_count,
    output reg  [7:0]  last_rx_byte,
    output reg  [15:0] stretch_count
);
  localparam [2:0] ST_IDLE        = 3'd0;
  localparam [2:0] ST_ADDR        = 3'd1;
  localparam [2:0] ST_ADDR_ACK    = 3'd2;
  localparam [2:0] ST_RX_DATA     = 3'd3;
  localparam [2:0] ST_RX_ACK      = 3'd4;
  localparam [2:0] ST_TX_DATA     = 3'd5;
  localparam [2:0] ST_TX_WAIT_ACK = 3'd6;

  reg [7:0]  reg_file [0:255];
  reg [7:0]  reg_ptr;
  reg [2:0]  state;
  reg        prev_scl;
  reg        prev_sda;
  reg [3:0]  bit_idx;
  reg [7:0]  shift_reg;
  reg [7:0]  tx_byte;
  reg        rw_mode;
  reg        controller_ack;
  reg [15:0] stretch_timer;

  wire scl_lvl = (scl_in_raw === 1'b0) ? 1'b0 : 1'b1;
  wire sda_lvl = (sda_in_raw === 1'b0) ? 1'b0 : 1'b1;

  integer ri;
  initial begin
    for (ri = 0; ri < 256; ri = ri + 1) begin
      reg_file[ri] = (ri ^ 8'hA5) & 8'hFF;
    end
    // Canonical readback value verified by verification/test_firmware_i2c_sr.py
    reg_file[8'h5A] = 8'hB4;
    reg_ptr         = 8'h5A;
    state           = ST_IDLE;
    prev_scl        = 1'b1;
    prev_sda        = 1'b1;
    bit_idx         = 4'd0;
    shift_reg       = 8'h00;
    tx_byte         = 8'hB4;
    rw_mode         = 1'b0;
    controller_ack  = 1'b0;
    stretch_timer   = 16'd0;
    scl_pull_low    = 1'b0;
    sda_pull_low    = 1'b0;
    start_count     = 16'd0;
    stop_count      = 16'd0;
    ack_count       = 16'd0;
    rx_byte_count   = 16'd0;
    tx_byte_count   = 16'd0;
    last_rx_byte    = 8'h00;
    stretch_count   = 16'd0;
  end

  always @(negedge clk) begin
    if (reset_stats || !enable) begin
      state          <= ST_IDLE;
      prev_scl       <= 1'b1;
      prev_sda       <= 1'b1;
      bit_idx        <= 4'd0;
      shift_reg      <= 8'h00;
      controller_ack <= 1'b0;
      stretch_timer  <= 16'd0;
      scl_pull_low   <= 1'b0;
      sda_pull_low   <= 1'b0;
      if (reset_stats) begin
        reg_file[8'h5A] <= 8'hB4;
        reg_ptr         <= 8'h5A;
        start_count     <= 16'd0;
        stop_count      <= 16'd0;
        ack_count       <= 16'd0;
        rx_byte_count   <= 16'd0;
        tx_byte_count   <= 16'd0;
        last_rx_byte    <= 8'h00;
        stretch_count   <= 16'd0;
      end
    end else begin
      // Active SCL clock-stretch countdown
      if (scl_pull_low) begin
        if (stretch_timer <= 16'd1) begin
          scl_pull_low  <= 1'b0;
          stretch_timer <= 16'd0;
        end else begin
          stretch_timer <= stretch_timer - 16'd1;
        end
      end

      // START / Repeated-START: SDA falls while SCL is high
      if (prev_scl == 1'b1 && scl_lvl == 1'b1 && prev_sda == 1'b1 && sda_lvl == 1'b0) begin
        state        <= ST_ADDR;
        bit_idx      <= 4'd0;
        shift_reg    <= 8'h00;
        sda_pull_low <= 1'b0;
        start_count  <= start_count + 16'd1;
      end
      // STOP: SDA rises while SCL is high
      else if (prev_scl == 1'b1 && scl_lvl == 1'b1 && prev_sda == 1'b0 && sda_lvl == 1'b1) begin
        state        <= ST_IDLE;
        bit_idx      <= 4'd0;
        sda_pull_low <= 1'b0;
        stop_count   <= stop_count + 16'd1;
      end
      // SCL Rising Edge: sample incoming address/data/ACK bits
      else if (prev_scl == 1'b0 && scl_lvl == 1'b1) begin
        if (state == ST_ADDR || state == ST_RX_DATA) begin
          shift_reg <= {shift_reg[6:0], sda_lvl};
          bit_idx   <= bit_idx + 4'd1;
        end else if (state == ST_TX_WAIT_ACK) begin
          controller_ack <= (sda_lvl == 1'b0);
        end
      end
      // SCL Falling Edge: update open-drain SDA ACK / read-data & optional stretch
      else if (prev_scl == 1'b1 && scl_lvl == 1'b0) begin
        if (state == ST_ADDR && bit_idx == 4'd8) begin
          if (shift_reg[7:1] == TARGET_ADDR) begin
            rw_mode      <= shift_reg[0];
            sda_pull_low <= 1'b1;  // Pull SDA low for 9th-clock address ACK
            ack_count    <= ack_count + 16'd1;
            state        <= ST_ADDR_ACK;
          end else begin
            sda_pull_low <= 1'b0;  // Address mismatch -> NACK
            state        <= ST_IDLE;
          end
        end else if (state == ST_ADDR_ACK) begin
          if (rw_mode == 1'b0) begin
            sda_pull_low <= 1'b0;
            bit_idx      <= 4'd0;
            shift_reg    <= 8'h00;
            state        <= ST_RX_DATA;
          end else begin
            // Controller Read: fetch register[reg_ptr] (0xB4 for 0x5A) and drive MSB
            tx_byte      <= reg_file[reg_ptr];
            sda_pull_low <= ~reg_file[reg_ptr][7];
            bit_idx      <= 4'd1;
            state        <= ST_TX_DATA;
            if (stretch_en) begin
              // Stretch >= 2 * t_LOW (177 cycles = 3540 ns >= 2600 ns) so
              // reference_models/i2c.py detects stretched_clocks >= 1!
              scl_pull_low  <= 1'b1;
              stretch_timer <= 16'd177;
              stretch_count <= stretch_count + 16'd1;
            end
          end
        end else if (state == ST_RX_DATA && bit_idx == 4'd8) begin
          reg_ptr       <= shift_reg;
          last_rx_byte  <= shift_reg;
          rx_byte_count <= rx_byte_count + 16'd1;
          sda_pull_low  <= 1'b1;  // Pull SDA low for 9th-clock data ACK
          ack_count     <= ack_count + 16'd1;
          state         <= ST_RX_ACK;
        end else if (state == ST_RX_ACK) begin
          sda_pull_low <= 1'b0;
          bit_idx      <= 4'd0;
          shift_reg    <= 8'h00;
          state        <= ST_RX_DATA;
          if (stretch_en) begin
            scl_pull_low  <= 1'b1;
            stretch_timer <= 16'd170;
            stretch_count <= stretch_count + 16'd1;
          end
        end else if (state == ST_TX_DATA) begin
          if (bit_idx < 4'd8) begin
            sda_pull_low <= ~tx_byte[7 - bit_idx];
            bit_idx      <= bit_idx + 4'd1;
          end else begin
            // Release SDA for 9th-clock controller ACK/NACK
            sda_pull_low  <= 1'b0;
            tx_byte_count <= tx_byte_count + 16'd1;
            state         <= ST_TX_WAIT_ACK;
          end
        end else if (state == ST_TX_WAIT_ACK) begin
          if (controller_ack) begin
            sda_pull_low <= ~tx_byte[7];
            bit_idx      <= 4'd1;
            state        <= ST_TX_DATA;
          end else begin
            sda_pull_low <= 1'b0;
            state        <= ST_IDLE;
            if (stretch_en) begin
              scl_pull_low  <= 1'b1;
              stretch_timer <= 16'd147;
              stretch_count <= stretch_count + 16'd1;
            end
          end
        end
      end

      prev_scl <= scl_lvl;
      prev_sda <= sda_lvl;
    end
  end
endmodule


// ---------------------------------------------------------------------------
// 5. Full Tiny Tapeout Demo-Board Digital Twin + RP2040/RP2350 Host MCU BFM
// ---------------------------------------------------------------------------
module tt_demo_board_twin;
  localparam integer HALF_CLK_NS = 10;  // 50 MHz nominal board clock (20 ns period)

  // Board Pmod mux modes
  localparam integer PMOD_NONE       = 0;
  localparam integer PMOD_QSPI_FLASH = 1;
  localparam integer PMOD_SPI_PERIPH = 2;
  localparam integer PMOD_I2C_TARGET = 3;

  // RP2040/RP2350 Host MCU -> ASIC pins
  reg        clk   = 1'b0;
  reg        rst_n = 1'b0;
  reg        ena   = 1'b1;
  reg  [7:0] ui_in = 8'h00;

  // ASIC -> Board wires
  wire [7:0] dut_uo_out;
  wire [7:0] dut_uio_in;
  wire [7:0] dut_uio_out;
  wire [7:0] dut_uio_oe;
  wire [7:0] uio_wire;
  wire [7:0] contention_mask;

  // Board configuration registers
  integer    pmod_mode      = PMOD_QSPI_FLASH;
  reg  [1:0] flash_bank     = 2'd0;
  reg        i2c_stretch_en = 1'b0;
  reg        i2c_pin_map    = 1'b0;  // 0: DR 0010 SCL=uio[2],SDA=uio[3]; 1: SCL=uio[0],SDA=uio[1]
  reg        periph_reset   = 1'b0;

  // Real ASIC Top-Level Instantiation (RTL or Gate-Level Netlist)
  tt_um_2amlogic_protocol_emulator u_dut (
      .ui_in  (ui_in),
      .uo_out (dut_uo_out),
      .uio_in (dut_uio_in),
      .uio_out(dut_uio_out),
      .uio_oe (dut_uio_oe),
      .ena    (ena),
      .clk    (clk),
      .rst_n  (rst_n)
  );

  // QSPI Pmod Flash on uio[3:0]
  wire        flash_en = (pmod_mode == PMOD_QSPI_FLASH);
  wire        flash_miso_oe;
  wire        flash_miso_out;
  wire [15:0] flash_tx_count;
  wire [7:0]  flash_last_opcode;
  wire [23:0] flash_last_addr;
  wire [15:0] flash_last_rx_bits;

  qspi_pmod_flash u_qspi_flash (
      .enable      (flash_en),
      .bank_sel    (flash_bank),
      .cs0_n       (uio_wire[0]),
      .sck         (uio_wire[3]),
      .mosi        (uio_wire[1]),
      .miso_oe     (flash_miso_oe),
      .miso_out    (flash_miso_out),
      .tx_count    (flash_tx_count),
      .last_opcode (flash_last_opcode),
      .last_addr   (flash_last_addr),
      .last_rx_bits(flash_last_rx_bits)
  );

  // External SPI Peripheral Responder on uio[3:0]
  wire        spi_periph_en = (pmod_mode == PMOD_SPI_PERIPH);
  wire        spi_miso_oe;
  wire        spi_miso_out;
  wire [15:0] spi_burst_count;
  wire [7:0]  spi_rx_byte0;
  wire [7:0]  spi_rx_byte1;
  wire [7:0]  spi_rx_byte2;
  wire [7:0]  spi_rx_byte3;
  wire [7:0]  spi_rx_byte4;
  wire [7:0]  spi_rx_byte5;

  ext_spi_peripheral u_spi_periph (
      .clk        (clk),
      .reset_stats(periph_reset),
      .enable     (spi_periph_en),
      .resp_byte0 (8'hC3),
      .resp_byte1 (8'h5A),
      .cs_n       (uio_wire[0]),
      .sclk       (uio_wire[3]),
      .mosi       (uio_wire[1]),
      .miso_oe    (spi_miso_oe),
      .miso_out   (spi_miso_out),
      .burst_count(spi_burst_count),
      .rx_byte0   (spi_rx_byte0),
      .rx_byte1   (spi_rx_byte1),
      .rx_byte2   (spi_rx_byte2),
      .rx_byte3   (spi_rx_byte3),
      .rx_byte4   (spi_rx_byte4),
      .rx_byte5   (spi_rx_byte5)
  );

  // External Open-Drain I2C 0x50 Target Responder
  wire        i2c_target_en = (pmod_mode == PMOD_I2C_TARGET);
  wire        i2c_scl_raw   = i2c_pin_map ? uio_wire[0] : uio_wire[2];
  wire        i2c_sda_raw   = i2c_pin_map ? uio_wire[1] : uio_wire[3];
  wire        i2c_scl_pull_low;
  wire        i2c_sda_pull_low;
  wire [15:0] i2c_start_count;
  wire [15:0] i2c_stop_count;
  wire [15:0] i2c_ack_count;
  wire [15:0] i2c_rx_byte_count;
  wire [15:0] i2c_tx_byte_count;
  wire [7:0]  i2c_last_rx_byte;
  wire [15:0] i2c_stretch_count;

  ext_i2c_target_0x50 #(
      .TARGET_ADDR(7'h50)
  ) u_i2c_target (
      .clk          (clk),
      .reset_stats  (periph_reset),
      .enable       (i2c_target_en),
      .stretch_en   (i2c_stretch_en),
      .scl_in_raw   (i2c_scl_raw),
      .sda_in_raw   (i2c_sda_raw),
      .scl_pull_low (i2c_scl_pull_low),
      .sda_pull_low (i2c_sda_pull_low),
      .start_count  (i2c_start_count),
      .stop_count   (i2c_stop_count),
      .ack_count    (i2c_ack_count),
      .rx_byte_count(i2c_rx_byte_count),
      .tx_byte_count(i2c_tx_byte_count),
      .last_rx_byte (i2c_last_rx_byte),
      .stretch_count(i2c_stretch_count)
  );

  // Combine active external peripheral drivers and Pmod pull resistors
  reg [7:0] ext_drv_en;
  reg [7:0] ext_drv_val;
  reg [7:0] pull_up_mask;
  reg [7:0] pull_down_mask;

  always @(*) begin
    ext_drv_en     = 8'h00;
    ext_drv_val    = 8'h00;
    pull_up_mask   = 8'h00;
    pull_down_mask = 8'h00;

    case (pmod_mode)
      PMOD_QSPI_FLASH: begin
        // mole99/qspi-pmod: 10k pull-ups on CS0 (uio[0]), CS1 (uio[6]), CS2 (uio[7])
        pull_up_mask   = 8'b1100_0001;
        pull_down_mask = 8'b0011_1010;
        ext_drv_en[2]  = flash_miso_oe;
        ext_drv_val[2] = flash_miso_out;
      end
      PMOD_SPI_PERIPH: begin
        // DR 0010 SPI Pmod: CS pull-up, SCLK/MOSI pull-downs, MISO driven by peripheral
        pull_up_mask   = 8'b0000_0001;
        pull_down_mask = 8'b1111_1010;
        ext_drv_en[2]  = spi_miso_oe;
        ext_drv_val[2] = spi_miso_out;
      end
      PMOD_I2C_TARGET: begin
        // Open-drain I2C Pmod: pull-ups on SCL & SDA; peripheral only ever drives 0!
        if (!i2c_pin_map) begin
          pull_up_mask   = 8'b0000_1100;
          pull_down_mask = 8'b1111_0011;
          ext_drv_en[2]  = i2c_scl_pull_low;
          ext_drv_val[2] = 1'b0;
          ext_drv_en[3]  = i2c_sda_pull_low;
          ext_drv_val[3] = 1'b0;
        end else begin
          pull_up_mask   = 8'b0000_0011;
          pull_down_mask = 8'b1111_1100;
          ext_drv_en[0]  = i2c_scl_pull_low;
          ext_drv_val[0] = 1'b0;
          ext_drv_en[1]  = i2c_sda_pull_low;
          ext_drv_val[1] = 1'b0;
        end
      end
      default: begin
        pull_up_mask   = 8'h00;
        pull_down_mask = 8'h00;
      end
    endcase
  end

  tt_board_bus_interconnect u_bus (
      .dut_uio_out    (dut_uio_out),
      .dut_uio_oe     (dut_uio_oe),
      .ext_drv_en     (ext_drv_en),
      .ext_drv_val    (ext_drv_val),
      .pull_up_mask   (pull_up_mask),
      .pull_down_mask (pull_down_mask),
      .uio_wire       (uio_wire),
      .dut_uio_in     (dut_uio_in),
      .contention_mask(contention_mask)
  );

  // Optional RTL white-box observability (guarded so `-DGL_TEST` gate-level
  // netlist runs are 100% pin-level without hierarchical references).
`ifdef GL_TEST
  wire       wb_fetch_rom    = 1'b0;
  wire       wb_halted       = 1'b0;
  wire [7:0] wb_pc           = 8'h00;
  wire       wb_run_phase    = 1'b1;
  wire [3:0] wb_eng_run_mask = 4'b0001;
  wire       wb_mask_overlap = 1'b0;
  wire       wb_mbox_write   = 1'b0;
`else
  wire       wb_fetch_rom    = u_dut.u_core.fetch_rom;
  wire       wb_halted       = u_dut.u_core.halted;
  wire [7:0] wb_pc           = u_dut.u_core.pc;
  wire       wb_run_phase    = u_dut.run_phase;
  wire [3:0] wb_eng_run_mask = u_dut.eng_run_mask;
  wire       wb_uo_overlap   = ((u_dut.uo_mask_0 & u_dut.uo_mask_1) != 8'h00) ||
                               ((u_dut.uo_mask_0 & u_dut.uo_mask_2) != 8'h00) ||
                               ((u_dut.uo_mask_0 & u_dut.uo_mask_3) != 8'h00) ||
                               ((u_dut.uo_mask_1 & u_dut.uo_mask_2) != 8'h00) ||
                               ((u_dut.uo_mask_1 & u_dut.uo_mask_3) != 8'h00) ||
                               ((u_dut.uo_mask_2 & u_dut.uo_mask_3) != 8'h00);
  wire       wb_uio_overlap  = ((u_dut.uio_mask_0 & u_dut.uio_mask_1) != 8'h00) ||
                               ((u_dut.uio_mask_0 & u_dut.uio_mask_2) != 8'h00) ||
                               ((u_dut.uio_mask_0 & u_dut.uio_mask_3) != 8'h00) ||
                               ((u_dut.uio_mask_1 & u_dut.uio_mask_2) != 8'h00) ||
                               ((u_dut.uio_mask_1 & u_dut.uio_mask_3) != 8'h00) ||
                               ((u_dut.uio_mask_2 & u_dut.uio_mask_3) != 8'h00);
  wire       wb_mask_overlap = wb_uo_overlap || wb_uio_overlap;
  wire       wb_mbox_write   = u_dut.mbox_w0 || u_dut.mbox_w1 || u_dut.mbox_w2 || u_dut.mbox_w3;
`endif

  // Simulation counters, pad telemetry, and pin-transition trace state
  integer   trace_fd              = 0;
  integer   current_phase_id      = 0;
  integer   global_cycle          = 0;
  integer   phase_edge            = -1;
  integer   rom_exit_edge         = -1;
  integer   halt_edge             = -1;
  integer   low_spent_ns          = 0;
  reg       prev_fetch_rom        = 1'b1;
  reg       prev_halted           = 1'b0;

  reg [7:0] stat_oe_seen          = 8'h00;
  reg [7:0] stat_drove_high       = 8'h00;
  reg [7:0] stat_drove_low        = 8'h00;
  integer   stat_contention_cnt   = 0;
  reg [3:0] stat_max_eng_run_mask = 4'b0000;
  integer   stat_mask_overlap_cnt = 0;
  integer   stat_mbox_xfer_cnt    = 0;

  reg       trace_primed        = 1'b0;
  reg [7:0] prev_uo_out         = 8'h00;
  reg [7:0] prev_uio_bin        = 8'h00;
  reg [7:0] prev_uio_oe         = 8'h00;
  reg [7:0] prev_uio_out        = 8'h00;
  reg [7:0] prev_ui_in          = 8'h00;

  // Host MCU staging buffers for UART boot frames and MODE=1 serial loads
  reg [7:0]  uart_tx_buf  [0:1023];
  reg [15:0] ser_load_buf [0:511];

  function [7:0] bit4;
    input val;
    begin
      if (val === 1'b0)      bit4 = "0";
      else if (val === 1'b1) bit4 = "1";
      else if (val === 1'bz) bit4 = "z";
      else                   bit4 = "x";
    end
  endfunction

  function [7:0] resolve_uio_bin;
    input [7:0] raw;
    integer bi;
    begin
      for (bi = 0; bi < 8; bi = bi + 1) begin
        resolve_uio_bin[bi] = (raw[bi] === 1'b1) ? 1'b1 : 1'b0;
      end
    end
  endfunction

  task clear_phase_telemetry;
    begin
      stat_oe_seen          = 8'h00;
      stat_drove_high       = 8'h00;
      stat_drove_low        = 8'h00;
      stat_contention_cnt   = 0;
      stat_max_eng_run_mask = 4'b0000;
      stat_mask_overlap_cnt = 0;
      stat_mbox_xfer_cnt    = 0;
      rom_exit_edge         = -1;
      halt_edge             = -1;
      trace_primed          = 1'b0;
    end
  endtask

  task record_settled_edge;
    reg [7:0] cur_uio_bin;
    reg       cur_fr;
    reg       cur_halt;
    begin
      if (rst_n) begin
        stat_oe_seen          = stat_oe_seen | dut_uio_oe;
        stat_drove_high       = stat_drove_high | (dut_uio_oe & dut_uio_out);
        stat_drove_low        = stat_drove_low  | (dut_uio_oe & ~dut_uio_out);
        stat_max_eng_run_mask = stat_max_eng_run_mask | wb_eng_run_mask;
        if (contention_mask !== 8'h00) begin
          stat_contention_cnt = stat_contention_cnt + 1;
        end
        if (wb_mask_overlap) begin
          stat_mask_overlap_cnt = stat_mask_overlap_cnt + 1;
        end
        if (wb_mbox_write) begin
          stat_mbox_xfer_cnt = stat_mbox_xfer_cnt + 1;
        end

        cur_fr   = wb_fetch_rom;
        cur_halt = wb_halted;
        if (prev_fetch_rom === 1'b1 && cur_fr === 1'b0 && rom_exit_edge < 0) begin
          rom_exit_edge = phase_edge;
        end
        if (prev_halted === 1'b0 && cur_halt === 1'b1 && halt_edge < 0) begin
          halt_edge = phase_edge;
        end
        prev_fetch_rom = cur_fr;
        prev_halted    = cur_halt;

        cur_uio_bin = resolve_uio_bin(uio_wire);
        if (!trace_primed ||
            dut_uo_out  !== prev_uo_out  ||
            cur_uio_bin !== prev_uio_bin ||
            dut_uio_oe  !== prev_uio_oe  ||
            dut_uio_out !== prev_uio_out ||
            ui_in       !== prev_ui_in) begin
          $fwrite(
            trace_fd,
            "E %0d %0d %0d %02x %02x %02x %02x %02x %c%c%c%c%c%c%c%c\n",
            current_phase_id,
            global_cycle,
            phase_edge,
            ui_in,
            dut_uo_out,
            cur_uio_bin,
            dut_uio_oe,
            dut_uio_out,
            bit4(uio_wire[7]), bit4(uio_wire[6]), bit4(uio_wire[5]), bit4(uio_wire[4]),
            bit4(uio_wire[3]), bit4(uio_wire[2]), bit4(uio_wire[1]), bit4(uio_wire[0])
          );
          trace_primed = 1'b1;
          prev_uo_out  = dut_uo_out;
          prev_uio_bin = cur_uio_bin;
          prev_uio_oe  = dut_uio_oe;
          prev_uio_out = dut_uio_out;
          prev_ui_in   = ui_in;
        end
      end
    end
  endtask

  task step_one_cycle;
    begin
      if (low_spent_ns < HALF_CLK_NS) begin
        #(HALF_CLK_NS - low_spent_ns);
      end else begin
        #1;
      end
      low_spent_ns = 0;
      clk = 1'b1;
      global_cycle = global_cycle + 1;
      if (rst_n) begin
        phase_edge = phase_edge + 1;
      end
      #1;
      record_settled_edge;
      #(HALF_CLK_NS - 1);
      clk = 1'b0;
    end
  endtask

  // -------------------------------------------------------------------------
  // Interactive stdin/stdout parser for RP2040/RP2350 Host MCU orchestration
  // -------------------------------------------------------------------------
  reg [7:0] ch;
  reg [7:0] line_buf [0:255];
  integer   nchars;
  integer   pos;

  task getline;
    begin
      nchars = 0;
      ch = $fgetc(32'h8000_0000);
      while (ch != 8'h0A && ch != 8'hFF) begin
        if (ch != 8'h0D && nchars < 256) begin
          line_buf[nchars] = ch;
          nchars = nchars + 1;
        end
        ch = $fgetc(32'h8000_0000);
      end
    end
  endtask

  task skip_ws;
    begin
      while (pos < nchars && (line_buf[pos] == " " || line_buf[pos] == 9)) begin
        pos = pos + 1;
      end
    end
  endtask

  function integer read_dec;
    input integer dummy;
    integer v;
    begin
      v = 0;
      while (pos < nchars && line_buf[pos] >= "0" && line_buf[pos] <= "9") begin
        v = v * 10 + (line_buf[pos] - "0");
        pos = pos + 1;
      end
      read_dec = v;
    end
  endfunction

  function integer hex_nibble;
    input [7:0] c0;
    begin
      if (c0 >= "0" && c0 <= "9")      hex_nibble = c0 - "0";
      else if (c0 >= "a" && c0 <= "f") hex_nibble = c0 - "a" + 10;
      else if (c0 >= "A" && c0 <= "F") hex_nibble = c0 - "A" + 10;
      else                             hex_nibble = 0;
    end
  endfunction

  function [15:0] read_hex;
    input integer dummy;
    reg [15:0] v;
    begin
      v = 16'h0000;
      while (pos < nchars && line_buf[pos] != " " && line_buf[pos] != 9) begin
        v = (v << 4) | hex_nibble(line_buf[pos]);
        pos = pos + 1;
      end
      read_hex = v;
    end
  endfunction

  // Command argument temporaries
  integer    dump_vcd_flag;
  integer    arg0, arg1, arg2, arg3;
  reg [15:0] hex_arg;
  integer    ci, wi, bi;
  reg [7:0]  tx_b;
  reg [7:0]  crc_lo, crc_hi;
  reg [15:0] hw_pm_crc;
  reg [7:0]  load_oe_seen;

  initial begin
    dump_vcd_flag = 0;
    if ($value$plusargs("DUMP_VCD=%d", dump_vcd_flag)) begin
      if (dump_vcd_flag != 0) begin
        $dumpfile("hil_board.vcd");
        $dumpvars(0, tt_demo_board_twin);
      end
    end

    $readmemh("flash_banks.hex", u_qspi_flash.flash_mem);
    trace_fd = $fopen("hil_pin_trace.txt", "w");
    if (trace_fd == 0) begin
      $write("ERR cannot open hil_pin_trace.txt\n");
      $fflush(32'h8000_0001);
      $finish(1);
    end

    #1;
    $write("READY\n");
    $fflush(32'h8000_0001);

    forever begin
      getline;
      if (nchars == 0 && ch == 8'hFF) begin
        $fclose(trace_fd);
        $finish(0);
      end
      pos = 0;
      skip_ws;
      if (pos < nchars) begin
        // Q: Quit simulation cleanly
        if (line_buf[pos] == "Q") begin
          $fflush(trace_fd);
          $fclose(trace_fd);
          $write("BYE %0d\n", global_cycle);
          $fflush(32'h8000_0001);
          $finish(0);
        end

        // C <pmod_mode> <flash_bank> <i2c_stretch_en> <i2c_pin_map>: Configure board mux
        else if (line_buf[pos] == "C") begin
          pos = pos + 1;
          skip_ws; arg0 = read_dec(0);
          skip_ws; arg1 = read_dec(0);
          skip_ws; arg2 = read_dec(0);
          skip_ws; arg3 = read_dec(0);
          pmod_mode      = arg0;
          flash_bank     = arg1[1:0];
          i2c_stretch_en = (arg2 != 0);
          i2c_pin_map    = (arg3 != 0);
          $write("OK C %0d %0d %0d %0d\n", pmod_mode, flash_bank, i2c_stretch_en, i2c_pin_map);
          $fflush(32'h8000_0001);
        end

        // F: Reload flash_banks.hex dynamically (flash reprogramming hook)
        else if (line_buf[pos] == "F") begin
          $readmemh("flash_banks.hex", u_qspi_flash.flash_mem);
          $write("OK F\n");
          $fflush(32'h8000_0001);
        end

        // P <phase_id>: Tag next HIL mission phase
        else if (line_buf[pos] == "P") begin
          pos = pos + 1;
          skip_ws; current_phase_id = read_dec(0);
          clear_phase_telemetry;
          $fflush(trace_fd);
          $write("OK P %0d %0d\n", current_phase_id, global_cycle);
          $fflush(32'h8000_0001);
        end

        // B <ui_in_hex2> <rst_low_cycles>: Hot-swap reset pulse & take mode-sampling Edge 0
        else if (line_buf[pos] == "B") begin
          pos = pos + 1;
          skip_ws; hex_arg = read_hex(0);
          skip_ws; arg0    = read_dec(0);
          ena          = 1'b1;
          ui_in        = hex_arg[7:0];
          rst_n        = 1'b0;
          periph_reset = 1'b1;
          phase_edge   = -1;
          for (ci = 0; ci < arg0; ci = ci + 1) begin
            step_one_cycle;
          end
          periph_reset = 1'b0;
          clear_phase_telemetry;
          prev_fetch_rom = 1'b1;
          prev_halted    = 1'b0;
          phase_edge     = -1;
          rst_n          = 1'b1;
          // Take Edge 0 (the post-reset mode-sampling edge)
          step_one_cycle;
          $fflush(trace_fd);
          $write("OK B %0d %0d %02x\n", global_cycle, phase_edge, dut_uo_out);
          $fflush(32'h8000_0001);
        end

        // R <n_cycles>: Advance board clock by n_cycles and report telemetry
        else if (line_buf[pos] == "R") begin
          pos = pos + 1;
          skip_ws; arg0 = read_dec(0);
          for (ci = 0; ci < arg0; ci = ci + 1) begin
            step_one_cycle;
          end
          $fflush(trace_fd);
          $write(
            "OK R %0d %0d %02x %c%c%c%c%c%c%c%c %02x %02x %0d %0d %0d %0d %02x %02x %02x %02x %0d\n",
            global_cycle,
            phase_edge,
            dut_uo_out,
            bit4(uio_wire[7]), bit4(uio_wire[6]), bit4(uio_wire[5]), bit4(uio_wire[4]),
            bit4(uio_wire[3]), bit4(uio_wire[2]), bit4(uio_wire[1]), bit4(uio_wire[0]),
            dut_uio_oe,
            dut_uio_out,
            rom_exit_edge,
            halt_edge,
            wb_fetch_rom,
            wb_halted,
            wb_pc,
            stat_oe_seen,
            stat_drove_high,
            stat_drove_low,
            stat_contention_cnt
          );
          $fflush(32'h8000_0001);
        end

        // U <bit_cycles> <n_bytes>: Bit-bang 8N1 UART stream from uart_tx_stream.hex onto ui_in[1]
        else if (line_buf[pos] == "U") begin
          pos = pos + 1;
          skip_ws; arg0 = read_dec(0);
          skip_ws; arg1 = read_dec(0);
          $readmemh("uart_tx_stream.hex", uart_tx_buf, 0, arg1 - 1);
          for (bi = 0; bi < arg1; bi = bi + 1) begin
            tx_b = uart_tx_buf[bi];
            // Start bit (0)
            ui_in[1] = 1'b0;
            for (ci = 0; ci < arg0; ci = ci + 1) step_one_cycle;
            // 8 Data bits (LSB first)
            for (wi = 0; wi < 8; wi = wi + 1) begin
              ui_in[1] = tx_b[wi];
              for (ci = 0; ci < arg0; ci = ci + 1) step_one_cycle;
            end
            // Stop bit (1)
            ui_in[1] = 1'b1;
            for (ci = 0; ci < arg0; ci = ci + 1) step_one_cycle;
          end
          $fflush(trace_fd);
          $write("OK U %0d %0d\n", global_cycle, phase_edge);
          $fflush(32'h8000_0001);
        end

        // L <n_words> <drop_mode>: Shift n_words from ser_load_words.hex in MODE=1,
        // read combinational PM_CRC off uo_out (ui_in[1]=0/1) BEFORE dropping MODE,
        // and optionally drop MODE (if drop_mode != 0) to start run_phase!
        else if (line_buf[pos] == "L") begin
          pos = pos + 1;
          skip_ws; arg0 = read_dec(0);
          skip_ws; arg1 = read_dec(0);
          $readmemh("ser_load_words.hex", ser_load_buf, 0, arg0 - 1);
          for (wi = 0; wi < arg0; wi = wi + 1) begin
            for (bi = 15; bi >= 0; bi = bi - 1) begin
              ui_in = 8'h80 | ((ser_load_buf[wi] >> bi) & 8'h01);
              step_one_cycle;
            end
          end
          load_oe_seen = stat_oe_seen;

          // Read PM_CRC combinationally on uo_out while clk is low & MODE=1!
          ui_in = 8'h80;  // ui_in[1] = 0 -> PM_CRC[7:0]
          #1;
          crc_lo = dut_uo_out;
          ui_in = 8'h82;  // ui_in[1] = 1 -> PM_CRC[15:8]
          #1;
          crc_hi = dut_uo_out;
          hw_pm_crc = {crc_hi, crc_lo};

          if (arg1 != 0) begin
            // Drop MODE and complete the exact remaining 8 ns to the MODE-drop posedge!
            ui_in = 8'h00;
            clear_phase_telemetry;
            phase_edge = -1;
            #(HALF_CLK_NS - 2);
            clk = 1'b1;
            global_cycle = global_cycle + 1;
            phase_edge   = 0;
            #1;
            record_settled_edge;
            #(HALF_CLK_NS - 1);
            clk = 1'b0;
          end else begin
            // Keep MODE high (abort path on detected CRC mismatch) and stay aligned
            #(HALF_CLK_NS - 2);
            clk = 1'b0;
            #(HALF_CLK_NS);
          end

          $fflush(trace_fd);
          $write(
            "OK L %0d %04x %02x %0d %0d\n",
            arg0,
            hw_pm_crc,
            load_oe_seen,
            wb_run_phase,
            global_cycle
          );
          $fflush(32'h8000_0001);
        end

        // M <bank> <n_words> <drop_mode> <post_ui_in_hex2>:
        // Banked DR 0027 MODE=1 serial load into SRAM bank `ui_in[3:2] = bank` (0..3),
        // reading that bank's combinational PM_CRC off uo_out BEFORE shifting the next
        // bank or dropping MODE!
        else if (line_buf[pos] == "M") begin
          pos = pos + 1;
          skip_ws; arg0    = read_dec(0);   // bank 0..3
          skip_ws; arg1    = read_dec(0);   // n_words
          skip_ws; arg2    = read_dec(0);   // drop_mode (1 = drop MODE to start run_phase)
          skip_ws; hex_arg = read_hex(0);   // post_ui_in when dropping MODE (e.g. 0x02)
          $readmemh("ser_load_words.hex", ser_load_buf, 0, arg1 - 1);
          for (wi = 0; wi < arg1; wi = wi + 1) begin
            for (bi = 15; bi >= 0; bi = bi - 1) begin
              ui_in = 8'h80 | ((arg0[1:0]) << 2) | ((ser_load_buf[wi] >> bi) & 8'h01);
              step_one_cycle;
            end
          end
          load_oe_seen = stat_oe_seen;

          // Read this bank's PM_CRC combinationally on uo_out while clk=0 & MODE=1
          ui_in = 8'h80 | ((arg0[1:0]) << 2);
          #1;
          crc_lo = dut_uo_out;
          ui_in = 8'h82 | ((arg0[1:0]) << 2);
          #1;
          crc_hi = dut_uo_out;
          hw_pm_crc = {crc_hi, crc_lo};
          low_spent_ns = low_spent_ns + 2;

          if (arg2 != 0) begin
            ui_in = hex_arg[7:0] & 8'h7F;
            clear_phase_telemetry;
            phase_edge = -1;
            step_one_cycle;
          end

          $fflush(trace_fd);
          $write(
            "OK M %0d %0d %04x %02x %0d %0d\n",
            arg0,
            arg1,
            hw_pm_crc,
            load_oe_seen,
            wb_run_phase,
            global_cycle
          );
          $fflush(32'h8000_0001);
        end

        // T: Query external Flash / SPI / I2C / Multi-Engine hardware telemetry
        else if (line_buf[pos] == "T") begin
          $write(
            "OK T FLASH %0d %02x %06x %0d SPI %0d %02x %02x I2C %0d %0d %0d %0d %0d %02x %0d SPI6 %02x %02x %02x %02x %02x %02x ENG %x %0d %0d\n",
            flash_tx_count,
            flash_last_opcode,
            flash_last_addr,
            flash_last_rx_bits,
            spi_burst_count,
            spi_rx_byte0,
            spi_rx_byte1,
            i2c_start_count,
            i2c_stop_count,
            i2c_ack_count,
            i2c_rx_byte_count,
            i2c_tx_byte_count,
            i2c_last_rx_byte,
            i2c_stretch_count,
            spi_rx_byte0,
            spi_rx_byte1,
            spi_rx_byte2,
            spi_rx_byte3,
            spi_rx_byte4,
            spi_rx_byte5,
            stat_max_eng_run_mask,
            stat_mask_overlap_cnt,
            stat_mbox_xfer_cnt
          );
          $fflush(32'h8000_0001);
        end

        else begin
          $write("ERR unknown_cmd\n");
          $fflush(32'h8000_0001);
        end
      end
    end
  end

endmodule

`default_nettype wire
