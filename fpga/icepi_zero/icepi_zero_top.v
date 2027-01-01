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
 *     100% UNMODIFIED, backed by `fpga/icepi_zero/sram_1024x16_ecp5.v`.
 *   - Connects `host_bridge` (`fpga/icepi_zero/host_bridge.v`) to the onboard
 *     FT231X USB-UART (`usb_rx` ball K16, `usb_tx` ball K15) for single-cable
 *     program loading, hardware `PM_CRC` readback verification, and 24-bit
 *     cycle-exact RLE waveform capture into ECP5 `DP16KD` EBR BRAM.
 *   - Provides two runtime-selectable bench stand-ins strictly OUTSIDE the ASIC
 *     design (`bench_cfg == 8'h00` at reset preserves 100% default behavior):
 *       1. Direct 3-wire CAN jumper wired-AND (`bench_cfg[0]`): combines this
 *          board's run-phase `CAN_TXD` (`dut_uo_out[0]`, forced to recessive `1`
 *          while in reset, serial load, or pre-release prologue) with the peer
 *          board's `CAN_TXD` arriving on Header Pin 3 (`ui_ext_in[2]`,
 *          `PULLMODE=UP` so an unplugged wire reads idle `1`), standing in for
 *          external CAN transceivers and the shared wired-AND bus without tying
 *          two push-pull `CAN_TXD` pads together.
 *       2. Optional `16,384`-byte `DP16KD` BRAM SPI Mode 0 `0x03`-READ flash
 *          responder (`bench_cfg[1]`, `spi_flash_bram.v`) for standalone Boot-ROM
 *          (`strap = 01`) and full 12-slot `DR 0030` (`12,288`-byte) layout testing
 *          when an external 3.3 V `W25Q128JV` module is not fitted to Header Pins
 *          `36 / 11 / 12 / 35`.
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
  wire        dut_rst_n;
  wire [7:0]  bridge_dut_ui_in;
  wire        bridge_load_active;
  wire [7:0]  ui_ext_sync;
  wire [7:0]  dut_uo_out;
  wire [7:0]  pad_uio_in;
  wire [7:0]  dut_uio_in;
  wire [7:0]  dut_uio_out;
  wire [7:0]  dut_uio_oe;

  wire [7:0]  bench_cfg;
  reg  [3:0]  own_lane_out;
  wire [3:0]  peer_lane_in;
  wire [3:0]  link_cfg;
  wire        link_en = link_cfg[0];
  wire        link_tx_wire;
  wire [3:0]  link_rx_lanes;
  wire [3:0]  link_rx_status;
  wire        link_rx_error;
  wire        switch_marker_out;
  wire        supervisor_lane_hold;
  wire        flash_wr_en;
  wire [13:0] flash_wr_addr;
  wire [7:0]  flash_wr_data;

  wire        bridge_busy;
  wire        capture_active;
  wire        capture_done;
  wire        dut_in_run;

  host_bridge #(
      .CLKS_PER_BIT(CLKS_PER_BIT),
      .FLASH_ADDR_W(14)
  ) u_host_bridge (
      .clk              (clk_50mhz),
      .sys_rst_n        (sys_rst_n),
      .uart_rx          (usb_rx),
      .uart_tx          (usb_tx),
      .ui_ext_in        (ui_ext_in),
      .ui_ext_sync_out  (ui_ext_sync),
      .dut_rst_n        (dut_rst_n),
      .dut_ui_in        (bridge_dut_ui_in),
      .load_active_out  (bridge_load_active),
      .dut_uo_out       (dut_uo_out),
      .dut_uio_out      (dut_uio_out),
      .dut_uio_oe       (dut_uio_oe),
      .bench_cfg        (bench_cfg),
      .lane_a2b_mon     (own_lane_out),
      .lane_b2a_mon     (peer_lane_in),
      .link_cfg         (link_cfg),
      .peer_status      (link_rx_status),
      .link_error       (link_rx_error),
      .switch_marker_out(switch_marker_out),
      .supervisor_lane_hold(supervisor_lane_hold),
      .flash_wr_en      (flash_wr_en),
      .flash_wr_addr    (flash_wr_addr),
      .flash_wr_data    (flash_wr_data),
      .bridge_busy      (bridge_busy),
      .capture_active   (capture_active),
      .capture_done     (capture_done),
      .dut_in_run       (dut_in_run)
  );

  // -------------------------------------------------------------------------
  // Bench Wrapper Option 1: Direct 3-Wire CAN Wired-AND & Load-Phase Idle Gate
  // (Outside `src/` & `rtl/`; stands in for CAN transceivers + wired-AND bus)
  // -------------------------------------------------------------------------
  wire bench_can_wired_and = bench_cfg[0];
  wire bench_flash_emu_en  = bench_cfg[1];
  wire bench_gate_uo0_idle = bench_cfg[0] | bench_cfg[2];
  wire bench_oneway_lanes  = bench_cfg[3];
  wire [1:0] bench_lane_mux = bench_cfg[5:4];
  wire dut_active          = sys_rst_n && dut_rst_n && dut_in_run;

  // While the chip is in reset, shifting firmware (`dut_uo_out` shows `PM_CRC`),
  // booting from SPI flash, or executing its initial setup instruction before
  // releasing `uo_out[0]` high, hold this board's outgoing bus contribution at
  // recessive/idle `1` so loading one board never glitches the peer board.
  reg tx0_armed = 1'b0;
  always @(posedge clk_50mhz) begin
    if (!sys_rst_n || !dut_rst_n || !dut_in_run) begin
      tx0_armed <= 1'b0;
    end else if (dut_uo_out[0]) begin
      tx0_armed <= 1'b1;
    end
  end

  wire own_can_txd      = (dut_in_run && (tx0_armed || dut_uo_out[0])) ? dut_uo_out[0] : 1'b1;
  wire peer_can_rx_sync = ui_ext_sync[2];  // Header Pin 3 (`GPIO2`, `PULLMODE=UP`)
  wire can_wired_and_rx = own_can_txd & peer_can_rx_sync;

  wire [7:0] dut_ui_in = (bench_can_wired_and && !bridge_load_active)
                         ? {bridge_dut_ui_in[7:1], can_wired_and_rx}
                         : bridge_dut_ui_in;

  // -------------------------------------------------------------------------
  // Bench Wrapper Option 2: Optional BRAM-Backed `0x03` SPI Flash Responder
  // (Outside `src/` & `rtl/`; muxes internal `dut_uio_in[2]` only when enabled)
  // -------------------------------------------------------------------------
  wire flash_spi_cs_n = !(dut_uio_oe[0] && !dut_uio_out[0]);
  wire flash_spi_mosi = dut_uio_oe[1] ? dut_uio_out[1] : 1'b1;
  wire flash_spi_sck  = dut_uio_oe[3] ? dut_uio_out[3] : 1'b0;
  wire flash_miso_bit;
  wire flash_miso_oe;

  spi_flash_bram #(
      .FLASH_BYTES(16384),
      .ADDR_BITS  (14)
  ) u_spi_flash_bram (
      .clk        (clk_50mhz),
      .rst_n      (sys_rst_n),
      .enable     (bench_flash_emu_en),
      .wr_en      (flash_wr_en),
      .wr_addr    (flash_wr_addr),
      .wr_data    (flash_wr_data),
      .spi_cs_n   (flash_spi_cs_n),
      .spi_mosi   (flash_spi_mosi),
      .spi_sck    (flash_spi_sck),
      .spi_miso   (flash_miso_bit),
      .spi_miso_oe(flash_miso_oe)
  );

  // -------------------------------------------------------------------------
  // Bench Wrapper Option 3: Zero-Contention 4-Lane One-Way Inter-Board Harness
  // (Issue #887; strictly outside `src/` & `rtl/`, keeps `uio[3:0]` free for flash)
  //
  //   - Incoming one-way lanes `peer_lane_in[3:0]` arrive on `ui_ext_in[4:1]`
  //     (Header Pins 28, 3, 5, 7, all `PULLMODE=UP` so unplugged lanes read `1`,
  //     bypassing `ui_host_mask`).
  //   - Outgoing one-way lanes `own_lane_out[3:0]` exit on `uo_out_pad[7:4]`
  //     (Header Pins 32, 33, 8, 10), gated to idle `1` whenever the chip is in
  //     reset, serial load, or `dut_uio_oe[4+k] == 0`.
  //   - Board B always uses fixed protocol-blind `bench_lane_mux == 2'b00`
  //     (`DIRECT` wired-AND on `W0..W3`); Board A selects `2'b00` (`DIRECT`),
  //     `2'b01` (`UART_CROSS`: `A.W1 -> B.W2`, `B.W1 -> A.W2`), `2'b10`
  //     (`CAN_SHARED`: `can_bus = A.W1 & B.W1 -> B.W2 & A.W2`), or `2'b11`
  //     (`MUTE`: forced idle `1`).
  //   - Dedicated switch-marker output `switch_marker_out` exits on
  //     `uo_out_pad[3]` (Header Pin 23) to the logic analyzer ONLY.
  // -------------------------------------------------------------------------
  assign peer_lane_in = link_en ? link_rx_lanes : ui_ext_sync[4:1];

  // The same four lanes over the CAN jumpers: Header Pin 24 to the other
  // board's Header Pin 3, each way. The chip's `uo_out[3:0]` goes along as a
  // status nibble that only the other board's event log sees.
  lane_link u_lane_link (
      .clk      (clk_50mhz),
      .rst_n    (sys_rst_n),
      .enable   (link_en),
      .raw_tx   (link_cfg[2]),
      .raw_rx   (link_cfg[3]),
      .tx_lanes (own_lane_out),
      .tx_status(dut_active ? dut_uo_out[3:0] : 4'h0),
      .tx_wire  (link_tx_wire),
      .rx_wire  (ui_ext_sync[2]),
      .rx_lanes (link_rx_lanes),
      .rx_status(link_rx_status),
      .rx_up    (),
      .rx_error (link_rx_error)
  );

  wire [3:0] own_bus_drv = {
      (dut_active && dut_uio_oe[7]) ? dut_uio_out[7] : 1'b1,
      (dut_active && dut_uio_oe[6]) ? dut_uio_out[6] : 1'b1,
      (dut_active && dut_uio_oe[5]) ? dut_uio_out[5] : 1'b1,
      (dut_active && dut_uio_oe[4]) ? dut_uio_out[4] : 1'b1
  };
  wire can_shared_bus = own_bus_drv[1] & peer_lane_in[1];

  wire lane_direct = (bench_lane_mux == 2'b00);
  wire lane_can    = (bench_lane_mux == 2'b10);
  wire lane_mute   = (bench_lane_mux == 2'b11);

  // Outgoing lanes.
  always @(*) begin
    if (!dut_active || supervisor_lane_hold) begin
      own_lane_out = 4'hf;
    end else case (bench_lane_mux)
      2'b00:   own_lane_out = own_bus_drv;                                      // DIRECT
      2'b01:   own_lane_out = {1'b1, own_bus_drv[1], 1'b1, own_bus_drv[0]};     // UART_CROSS
      2'b10:   own_lane_out = {1'b1, can_shared_bus, 1'b1, 1'b1};               // CAN_SHARED
      default: own_lane_out = 4'b1111;                                          // MUTE
    endcase
  end

  // DUT lane readback, as `force_idle | (peer_term & own_term)` so that only the
  // DUT's own drive sits in front of the last gate.
  wire [3:0] lane_force_idle = {lane_can | lane_mute, lane_mute, lane_mute,
                                lane_can | lane_mute};
  wire [3:0] lane_peer_term  = {peer_lane_in[3],
                                lane_direct ? peer_lane_in[2] : peer_lane_in[1],
                                lane_direct ? peer_lane_in[1] : 1'b1,
                                peer_lane_in[0]};
  wire [3:0] lane_own_term   = {own_bus_drv[3],
                                own_bus_drv[2] & (own_bus_drv[1] | ~lane_can),
                                own_bus_drv[1],
                                own_bus_drv[0]};
  wire [3:0] lane_bus_in     = lane_force_idle | (lane_peer_term & lane_own_term);

  wire [3:0] dut_uio_in_lo = (bench_flash_emu_en && flash_miso_oe)
                             ? {pad_uio_in[3], flash_miso_bit, pad_uio_in[1:0]}
                             : pad_uio_in[3:0];
  wire [3:0] dut_uio_in_hi = bench_oneway_lanes ? lane_bus_in : pad_uio_in[7:4];
  assign dut_uio_in = {dut_uio_in_hi, dut_uio_in_lo};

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
  wire [7:0] pad_uio_oe = bench_oneway_lanes ? {4'b0000, dut_uio_oe[3:0]} : dut_uio_oe;

  genvar i;
  generate
    for (i = 0; i < 8; i = i + 1) begin : g_uio_pad
`ifdef __ICARUS__
      assign uio_io[i]     = pad_uio_oe[i] ? dut_uio_out[i] : 1'bz;
      assign pad_uio_in[i] = uio_io[i];
`else
      BBPU u_bbpu (
          .I(dut_uio_out[i]),
          .T(~pad_uio_oe[i]),
          .O(pad_uio_in[i]),
          .B(uio_io[i])
      );
`endif
    end
  endgenerate

  // -------------------------------------------------------------------------
  // External 40-Pin Header Outputs, Trigger Probes, and Onboard User LEDs
  // -------------------------------------------------------------------------
  wire [2:0] lane_status_uo = dut_active ? dut_uo_out[2:0] : 3'b000;
  // The upper dedicated outputs are also the physically wired lane pads.
  // Keep them idle until RUN, even before the host selects the lane mode.
  wire [3:0] pad_uo_hi = bench_oneway_lanes ? own_lane_out
      : (dut_active ? dut_uo_out[7:4] : 4'hf);
  wire [3:0] pad_uo_lo = bench_oneway_lanes ? {switch_marker_out, lane_status_uo}
      : {dut_uo_out[3:1], bench_gate_uo0_idle ? own_can_txd : dut_uo_out[0]};
  assign uo_out_pad = {pad_uo_hi, pad_uo_lo[3:1], link_en ? link_tx_wire : pad_uo_lo[0]};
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
