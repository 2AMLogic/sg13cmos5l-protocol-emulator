/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Icepi Zero v1.3 / v1.4 Lattice ECP5 (`LFE5U-25F-6BG256C`) Top-Level Wrapper
 * for the Protocol Emulator ASIC Digital Twin (`fpga/icepi_zero/`).
 *
 * Architecture:
 *   - Feeds the Icepi Zero's native 50.000 MHz crystal oscillator (`clk_50mhz`,
 *     CABGA256 ball M1) 1:1 into `tt_um_2amlogic_protocol_emulator.clk`,
 *     matching the ASIC's 50 MHz (20 ns) target clock with no PLL jitter or
 *     frequency scaling.
 *   - Instantiates `tt_um_2amlogic_protocol_emulator` (`src/`) + `rtl/` modules
 *     100% UNMODIFIED, backed by `fpga/icepi_zero/sram_256x16_ecp5.v`.
 *   - Connects `host_bridge` (`fpga/icepi_zero/host_bridge.v`) to the onboard
 *     FT231X USB-UART (`usb_rx` ball K16, `usb_tx` ball K15) for single-cable
 *     program loading, hardware `PM_CRC` readback verification, and 24-bit
 *     cycle-exact RLE waveform capture into ECP5 `DP16KD` EBR BRAM.
 *   - Simultaneously exposes all Tiny Tapeout signals (`ui_ext_in[7:0]`,
 *     `uo_out_pad[7:0]`, and true bidirectional open-drain/push-pull
 *     `uio_io[7:0]` via ECP5 `BBPU` I/O buffers) plus 4 oscilloscope trigger
 *     probes onto the Icepi Zero's 40-pin Raspberry Pi GPIO header, and live
 *     status onto the 5 onboard user LEDs.
 */

`default_nettype none

module icepi_zero_top #(
    parameter integer CLKS_PER_BIT = 50  // 50 MHz / 1,000,000 baud = 50 exact
) (
    // 50 MHz onboard crystal oscillator (ball M1)
    input  wire       clk_50mhz,

    // Onboard FT231X USB-UART (K16 = FTDI TXD -> FPGA RX; K15 = FPGA TX -> FTDI RXD)
    input  wire       usb_rx,
    output wire       usb_tx,

    // Onboard active-low user buttons (C4 = SW0 manual reset, C5 = SW1 spare)
    input  wire [1:0] btn_n,

    // Onboard active-high user LEDs (E13, D14, E12, C13, D13)
    output wire [4:0] led,

    // 40-pin GPIO header: dedicated inputs (GPIO0..GPIO7)
    input  wire [7:0] ui_ext_in,

    // 40-pin GPIO header: dedicated outputs (GPIO8..GPIO15)
    output wire [7:0] uo_out_pad,

    // 40-pin GPIO header: true bidirectional push-pull / open-drain IOs (GPIO16..GPIO23)
    inout  wire [7:0] uio_io,

    // 40-pin GPIO header: bench oscilloscope / logic-analyzer sync probes (GPIO24..GPIO27)
    output wire       probe_run_phase,
    output wire       probe_rst_n,
    output wire       probe_cap_active,
    output wire       probe_clk_div2
);

  // -------------------------------------------------------------------------
  // Power-on + pushbutton (`btn_n[0]`) synchronized system reset
  // -------------------------------------------------------------------------
  reg [5:0] por_cnt = 6'd0;
  reg [1:0] btn0_sync = 2'b11;

  always @(posedge clk_50mhz) begin
    btn0_sync <= {btn0_sync[0], btn_n[0]};
    if (!btn0_sync[1]) begin
      por_cnt <= 6'd0;
    end else if (!por_cnt[5]) begin
      por_cnt <= por_cnt + 6'd1;
    end
  end

  wire sys_rst_n = por_cnt[5];

  // -------------------------------------------------------------------------
  // Heartbeat & 25 MHz reference divider on `clk_50mhz`
  // -------------------------------------------------------------------------
  reg [24:0] hb_cnt = 25'd0;
  always @(posedge clk_50mhz) begin
    if (!sys_rst_n) begin
      hb_cnt <= 25'd0;
    end else begin
      hb_cnt <= hb_cnt + 25'd1;
    end
  end

  // -------------------------------------------------------------------------
  // Host Control & 24-Channel RLE Logic-Analyzer Bridge
  // -------------------------------------------------------------------------
  wire       dut_rst_n;
  wire [7:0] dut_ui_in;
  wire [7:0] dut_uo_out;
  wire [7:0] dut_uio_in;
  wire [7:0] dut_uio_out;
  wire [7:0] dut_uio_oe;

  wire       bridge_busy;
  wire       capture_active;
  wire       capture_done;
  wire       dut_in_run;

  host_bridge #(
      .CLKS_PER_BIT(CLKS_PER_BIT)
  ) u_host_bridge (
      .clk           (clk_50mhz),
      .sys_rst_n     (sys_rst_n),
      .uart_rx       (usb_rx),
      .uart_tx       (usb_tx),
      .ui_ext_in     (ui_ext_in),
      .dut_rst_n     (dut_rst_n),
      .dut_ui_in     (dut_ui_in),
      .dut_uo_out    (dut_uo_out),
      .dut_uio_out   (dut_uio_out),
      .dut_uio_oe    (dut_uio_oe),
      .bridge_busy   (bridge_busy),
      .capture_active(capture_active),
      .capture_done  (capture_done),
      .dut_in_run    (dut_in_run)
  );

  // -------------------------------------------------------------------------
  // Exact Unmodified Tiny Tapeout ASIC Top (`src/tt_um_2amlogic_protocol_emulator.v`)
  // -------------------------------------------------------------------------
  tt_um_2amlogic_protocol_emulator u_dut (
      .ui_in  (dut_ui_in),
      .uo_out (dut_uo_out),
      .uio_in (dut_uio_in),
      .uio_out(dut_uio_out),
      .uio_oe (dut_uio_oe),
      .ena    (1'b1),
      .clk    (clk_50mhz),
      .rst_n  (dut_rst_n)
  );

  // -------------------------------------------------------------------------
  // Bidirectional `uio_io[7:0]` Pads (ECP5 `BBPU` with internal pull-up)
  // Supports both push-pull (SPI) and true open-drain (I2C, PS/2, 1-Wire).
  // -------------------------------------------------------------------------
  genvar i;
  generate
    for (i = 0; i < 8; i = i + 1) begin : g_uio_pad
`ifdef __ICARUS__
      assign uio_io[i]     = dut_uio_oe[i] ? dut_uio_out[i] : 1'bz;
      assign dut_uio_in[i] = uio_io[i];
`else
      BBPU u_bbpu (
          .I(dut_uio_out[i]),
          .T(~dut_uio_oe[i]),
          .O(dut_uio_in[i]),
          .B(uio_io[i])
      );
`endif
    end
  endgenerate

  // -------------------------------------------------------------------------
  // External 40-Pin Header Outputs, Trigger Probes, and Onboard User LEDs
  // -------------------------------------------------------------------------
  assign uo_out_pad       = dut_uo_out;
  assign probe_run_phase  = dut_in_run;
  assign probe_rst_n      = dut_rst_n;
  assign probe_cap_active = capture_active;
  assign probe_clk_div2   = hb_cnt[0];

  wire protocol_activity = dut_uo_out[0] ^ dut_uo_out[7] ^ dut_uio_oe[2] ^ dut_uio_oe[3];
  assign led[0] = hb_cnt[24];         // ~1.49 Hz 50 MHz heartbeat
  assign led[1] = dut_rst_n;          // DUT out of reset
  assign led[2] = bridge_busy;        // Host bridge loading / capturing
  assign led[3] = capture_done;       // RLE trace ready in BRAM
  assign led[4] = protocol_activity;  // Live protocol pin activity

  wire _unused = &{btn_n[1], 1'b0};

endmodule

`default_nettype wire
