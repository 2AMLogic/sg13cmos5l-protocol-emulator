/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Simulation-only two-chip testbench wrapper for
 * `verification/test_firmware_ps2_host.py` (issue #903, epic #888).
 *
 * Instantiates two unmodified `tt_um_2amlogic_protocol_emulator` chips sharing
 * one 50 MHz simulation clock:
 *   - `u_host`: top-level port names match `tt_um_2amlogic_protocol_emulator`
 *     one-for-one so `UioPads(dut, ...)` and `load_program(dut, ...)` operate
 *     against the host chip unchanged when `dev_rst_n == 1'b0`.
 *   - `u_dev`: independent control and pad signals (`dev_*`) so the cocotb
 *     bench can load unmodified `firmware/build/ps2_device.hex` onto `u_dev`,
 *     load `firmware/build/ps2_host.hex` onto `u_host`, and connect both chips
 *     to one shared pulled-up open-drain PS/2 bus (`CLK = uio[2]`,
 *     `DATA = uio[3]`).
 */

`default_nettype none

module tb_ps2_two_chip (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n,

    input  wire [7:0] dev_ui_in,
    output wire [7:0] dev_uo_out,
    input  wire [7:0] dev_uio_in,
    output wire [7:0] dev_uio_out,
    output wire [7:0] dev_uio_oe,
    input  wire       dev_ena,
    input  wire       dev_rst_n
);

  tt_um_2amlogic_protocol_emulator u_host (
      .ui_in  (ui_in),
      .uo_out (uo_out),
      .uio_in (uio_in),
      .uio_out(uio_out),
      .uio_oe (uio_oe),
      .ena    (ena),
      .clk    (clk),
      .rst_n  (rst_n)
  );

  tt_um_2amlogic_protocol_emulator u_dev (
      .ui_in  (dev_ui_in),
      .uo_out (dev_uo_out),
      .uio_in (dev_uio_in),
      .uio_out(dev_uio_out),
      .uio_oe (dev_uio_oe),
      .ena    (dev_ena),
      .clk    (clk),
      .rst_n  (dev_rst_n)
  );

endmodule
