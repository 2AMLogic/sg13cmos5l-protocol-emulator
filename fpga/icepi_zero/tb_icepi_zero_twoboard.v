/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Two-Board Asynchronous-Clock Bench Rehearsal Testbench for `icepi_zero_top`.
 *
 * Instantiates TWO complete synthesizable `icepi_zero_top` FPGA wrappers
 * (`u_board_a` @ 50.000 MHz / 20.000 ns and `u_board_b` @ 50.050 MHz /
 * 19.980 ns = +1000 ppm crystal offset), wired strictly through the physical
 * 40-pin header jumpers documented in `fpga/icepi_zero/BENCH.md`:
 *
 *   - 3-wire direct CAN jumper (`jumper_mask[0]`):
 *       Board A Pin 24 (`uo_out_pad_a[0]`, `CAN_TXD`) -> Board B Pin 3 (`ui_ext_in_b[2]`)
 *       Board B Pin 24 (`uo_out_pad_b[0]`, `CAN_TXD`) -> Board A Pin 3 (`ui_ext_in_a[2]`)
 *       When `jumper_mask[0] == 0` (jumper wire pulled), ECP5 `PULLMODE=UP`
 *       `pullup` resistors hold `ui_ext_in_{a,b}[2] == 1` (recessive idle bus).
 *
 *   - Crossed 3-wire UART jumper (`jumper_mask[1]`):
 *       Board A Pin 24 (`uo_out_pad_a[0]`, `UART_TX`) -> Board B Pin 28 (`ui_ext_in_b[1]`)
 *       Board B Pin 24 (`uo_out_pad_b[0]`, `UART_TX`) -> Board A Pin 28 (`ui_ext_in_a[1]`)
 *       When `jumper_mask[1] == 0`, ECP5 `PULLMODE=UP` `pullup` resistors hold
 *       `ui_ext_in_{a,b}[1] == 1` (idle-high 8N1 UART line).
 *
 * Script commands (`+SCRIPT=<path>`, responses logged to `+RESP_A=<path>` and `+RESP_B=<path>`):
 *   `W <hex_mask>`     : set physical jumper connection mask (`0` = pulled, `1` = CAN, `2` = UART, `3` = both)
 *   `D <decimal_clks>` : wait `<decimal_clks>` 50 MHz cycles on Board A's clock
 *   `A <hex_byte>`     : send one 1 Mbaud 8N1 byte to Board A `usb_rx`
 *   `B <hex_byte>`     : send one 1 Mbaud 8N1 byte to Board B `usb_rx`
 *   `a <decimal_cnt>`  : receive `<cnt>` 8N1 bytes from Board A `usb_tx`
 *   `b <decimal_cnt>`  : receive `<cnt>` 8N1 bytes from Board B `usb_tx`
 *   `X`                : receive variable-length `CMD_READ_TRACE` packet from Board A `usb_tx`
 *   `Y`                : receive variable-length `CMD_READ_TRACE` packet from Board B `usb_tx`
 */

`timescale 1ns / 1ps
`default_nettype none

module tb_icepi_zero_twoboard;

  localparam integer CLKS_PER_BIT = 50;

  // Independent board crystal oscillators:
  //   Board A: 50.000 MHz (half-period 10.000 ns)
  //   Board B: 50.050 MHz (half-period  9.990 ns, +1000 ppm offset)
  reg clk_a = 1'b0;
  reg clk_b = 1'b0;
  always #10.000 clk_a = ~clk_a;
  always  #9.990 clk_b = ~clk_b;

  reg        usb_rx_a = 1'b1;
  wire       usb_tx_a;
  reg        usb_rx_b = 1'b1;
  wire       usb_tx_b;

  reg  [1:0] btn_n_a  = 2'b11;
  reg  [1:0] btn_n_b  = 2'b11;
  wire [4:0] led_a, led_b;

  wire [7:0] ui_ext_in_a;
  wire [7:0] ui_ext_in_b;
  wire [7:0] uo_out_pad_a;
  wire [7:0] uo_out_pad_b;
  wire [7:0] uio_io_a;
  wire [7:0] uio_io_b;

  wire probe_run_a, probe_rst_a, probe_cap_a, probe_clk_a;
  wire probe_run_b, probe_rst_b, probe_cap_b, probe_clk_b;

  // Scriptable physical jumper mask (`bit 0` = 3-wire CAN jumper, `bit 1` = crossed UART jumper)
  reg [7:0] jumper_mask = 8'h00;

  // Unused `ui_ext_in` pins (`[7:3]` and `[0]`) have `PULLMODE=DOWN` in `icepi_zero.lpf`.
  assign ui_ext_in_a[0]   = 1'b0;
  assign ui_ext_in_a[7:3] = 5'b00000;
  assign ui_ext_in_b[0]   = 1'b0;
  assign ui_ext_in_b[7:3] = 5'b00000;

  // Header Pin 3 (`ui_ext_in[2]`, `PEER_CAN_RX`) & Pin 28 (`ui_ext_in[1]`, `UART_RX`)
  // have `PULLMODE=UP` in `icepi_zero.lpf`, so unplugging a jumper wire leaves the input
  // pulled cleanly to recessive/idle `1`.
  pullup u_pu_a_ui1 (ui_ext_in_a[1]);
  pullup u_pu_a_ui2 (ui_ext_in_a[2]);
  pullup u_pu_b_ui1 (ui_ext_in_b[1]);
  pullup u_pu_b_ui2 (ui_ext_in_b[2]);

  assign ui_ext_in_a[2] = jumper_mask[0] ? uo_out_pad_b[0] : 1'bz;
  assign ui_ext_in_b[2] = jumper_mask[0] ? uo_out_pad_a[0] : 1'bz;

  assign ui_ext_in_a[1] = jumper_mask[1] ? uo_out_pad_b[0] : 1'bz;
  assign ui_ext_in_b[1] = jumper_mask[1] ? uo_out_pad_a[0] : 1'bz;

  // Match ECP5 `PULLMODE=UP` on both boards' bidirectional `uio_io[7:0]` headers
  genvar gi;
  generate
    for (gi = 0; gi < 8; gi = gi + 1) begin : g_pu_uio
      pullup u_pu_uio_a (uio_io_a[gi]);
      pullup u_pu_uio_b (uio_io_b[gi]);
    end
  endgenerate

  icepi_zero_top #(
      .CLKS_PER_BIT(CLKS_PER_BIT)
  ) u_board_a (
      .clk_50mhz       (clk_a),
      .usb_rx          (usb_rx_a),
      .usb_tx          (usb_tx_a),
      .btn_n           (btn_n_a),
      .led             (led_a),
      .ui_ext_in       (ui_ext_in_a),
      .uo_out_pad      (uo_out_pad_a),
      .uio_io          (uio_io_a),
      .probe_run_phase (probe_run_a),
      .probe_rst_n     (probe_rst_a),
      .probe_cap_active(probe_cap_a),
      .probe_clk_div2  (probe_clk_a)
  );

  icepi_zero_top #(
      .CLKS_PER_BIT(CLKS_PER_BIT)
  ) u_board_b (
      .clk_50mhz       (clk_b),
      .usb_rx          (usb_rx_b),
      .usb_tx          (usb_tx_b),
      .btn_n           (btn_n_b),
      .led             (led_b),
      .ui_ext_in       (ui_ext_in_b),
      .uo_out_pad      (uo_out_pad_b),
      .uio_io          (uio_io_b),
      .probe_run_phase (probe_run_b),
      .probe_rst_n     (probe_rst_b),
      .probe_cap_active(probe_cap_b),
      .probe_clk_div2  (probe_clk_b)
  );

  task send_uart_a(input [7:0] b);
    integer k;
    begin
      @(posedge clk_a);
      usb_rx_a <= 1'b0;
      repeat (CLKS_PER_BIT - 1) @(posedge clk_a);
      for (k = 0; k < 8; k = k + 1) begin
        @(posedge clk_a);
        usb_rx_a <= b[k];
        repeat (CLKS_PER_BIT - 1) @(posedge clk_a);
      end
      @(posedge clk_a);
      usb_rx_a <= 1'b1;
      repeat (CLKS_PER_BIT) @(posedge clk_a);
    end
  endtask

  task send_uart_b(input [7:0] b);
    integer k;
    begin
      @(posedge clk_b);
      usb_rx_b <= 1'b0;
      repeat (CLKS_PER_BIT - 1) @(posedge clk_b);
      for (k = 0; k < 8; k = k + 1) begin
        @(posedge clk_b);
        usb_rx_b <= b[k];
        repeat (CLKS_PER_BIT - 1) @(posedge clk_b);
      end
      @(posedge clk_b);
      usb_rx_b <= 1'b1;
      repeat (CLKS_PER_BIT) @(posedge clk_b);
    end
  endtask

  task recv_uart_a(output [7:0] b);
    integer k, guard;
    reg [7:0] acc;
    begin
      guard = 0;
      while (usb_tx_a !== 1'b0) begin
        @(posedge clk_a);
        guard = guard + 1;
        if (guard > 10000000) begin
          $display("ERROR: timeout waiting for Board A usb_tx start bit");
          $finish(2);
        end
      end
      repeat (CLKS_PER_BIT / 2) @(posedge clk_a);
      acc = 8'h00;
      for (k = 0; k < 8; k = k + 1) begin
        repeat (CLKS_PER_BIT) @(posedge clk_a);
        acc[k] = usb_tx_a;
      end
      repeat (CLKS_PER_BIT) @(posedge clk_a);
      b = acc;
    end
  endtask

  task recv_uart_b(output [7:0] b);
    integer k, guard;
    reg [7:0] acc;
    begin
      guard = 0;
      while (usb_tx_b !== 1'b0) begin
        @(posedge clk_b);
        guard = guard + 1;
        if (guard > 10000000) begin
          $display("ERROR: timeout waiting for Board B usb_tx start bit");
          $finish(2);
        end
      end
      repeat (CLKS_PER_BIT / 2) @(posedge clk_b);
      acc = 8'h00;
      for (k = 0; k < 8; k = k + 1) begin
        repeat (CLKS_PER_BIT) @(posedge clk_b);
        acc[k] = usb_tx_b;
      end
      repeat (CLKS_PER_BIT) @(posedge clk_b);
      b = acc;
    end
  endtask

  reg [2047:0] script_path;
  reg [2047:0] resp_a_path;
  reg [2047:0] resp_b_path;
  integer fd_in, fd_a, fd_b, code, arg_val, idx, dyn_total;
  reg [7:0] op_char, rx_b, cnt_hi_b;

  initial begin
    if (!$value$plusargs("SCRIPT=%s", script_path) ||
        !$value$plusargs("RESP_A=%s", resp_a_path) ||
        !$value$plusargs("RESP_B=%s", resp_b_path)) begin
      $display("ERROR: expected +SCRIPT=<path> +RESP_A=<path> +RESP_B=<path>");
      $finish(2);
    end
    fd_in = $fopen(script_path, "r");
    fd_a  = $fopen(resp_a_path, "w");
    fd_b  = $fopen(resp_b_path, "w");
    if (fd_in == 0 || fd_a == 0 || fd_b == 0) begin
      $display("ERROR: failed to open two-board script/response files");
      $finish(2);
    end

    repeat (100) @(posedge clk_a);

    while (!$feof(fd_in)) begin
      code = $fscanf(fd_in, "%s", op_char);
      if (code == 1) begin
        if (op_char == "W") begin
          code = $fscanf(fd_in, "%h", arg_val);
          jumper_mask = arg_val[7:0];
          repeat (8) @(posedge clk_a);
        end else if (op_char == "D") begin
          code = $fscanf(fd_in, "%d", arg_val);
          repeat (arg_val) @(posedge clk_a);
        end else if (op_char == "A") begin
          code = $fscanf(fd_in, "%h", arg_val);
          send_uart_a(arg_val[7:0]);
        end else if (op_char == "B") begin
          code = $fscanf(fd_in, "%h", arg_val);
          send_uart_b(arg_val[7:0]);
        end else if (op_char == "a") begin
          code = $fscanf(fd_in, "%d", arg_val);
          for (idx = 0; idx < arg_val; idx = idx + 1) begin
            recv_uart_a(rx_b);
            $fdisplay(fd_a, "%02x", rx_b);
          end
        end else if (op_char == "b") begin
          code = $fscanf(fd_in, "%d", arg_val);
          for (idx = 0; idx < arg_val; idx = idx + 1) begin
            recv_uart_b(rx_b);
            $fdisplay(fd_b, "%02x", rx_b);
          end
        end else if (op_char == "X") begin
          recv_uart_a(rx_b);     $fdisplay(fd_a, "%02x", rx_b);
          recv_uart_a(rx_b);     $fdisplay(fd_a, "%02x", rx_b);
          recv_uart_a(cnt_hi_b); $fdisplay(fd_a, "%02x", cnt_hi_b);
          recv_uart_a(rx_b);     $fdisplay(fd_a, "%02x", rx_b);
          dyn_total = (({24'd0, cnt_hi_b} << 8) | {24'd0, rx_b}) * 5 + 1;
          for (idx = 0; idx < dyn_total; idx = idx + 1) begin
            recv_uart_a(rx_b);
            $fdisplay(fd_a, "%02x", rx_b);
          end
        end else if (op_char == "Y") begin
          recv_uart_b(rx_b);     $fdisplay(fd_b, "%02x", rx_b);
          recv_uart_b(rx_b);     $fdisplay(fd_b, "%02x", rx_b);
          recv_uart_b(cnt_hi_b); $fdisplay(fd_b, "%02x", cnt_hi_b);
          recv_uart_b(rx_b);     $fdisplay(fd_b, "%02x", rx_b);
          dyn_total = (({24'd0, cnt_hi_b} << 8) | {24'd0, rx_b}) * 5 + 1;
          for (idx = 0; idx < dyn_total; idx = idx + 1) begin
            recv_uart_b(rx_b);
            $fdisplay(fd_b, "%02x", rx_b);
          end
        end
      end
    end

    $fclose(fd_in);
    $fclose(fd_a);
    $fclose(fd_b);
    $finish(0);
  end

endmodule

`default_nettype wire
