/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Two-Board Asynchronous-Clock Bench Rehearsal Testbench for `icepi_zero_top`.
 *
 * Instantiates TWO complete synthesizable `icepi_zero_top` FPGA wrappers
 * (`u_board_a` @ 50.000 MHz / 20.000 ns and `u_board_b` @ 50.050 MHz /
 * 19.980 ns = +1000 ppm crystal offset), wired strictly through the physical
 * 40-pin header jumpers documented in `fpga/icepi_zero/BENCH.md` and
 * `fpga/icepi_zero/README.md`:
 *
 *   - Legacy 3-wire direct CAN jumper (`jumper_mask[0]`):
 *       Board A Pin 24 (`uo_out_pad_a[0]`, `CAN_TXD`) -> Board B Pin 3 (`ui_ext_in_b[2]`)
 *       Board B Pin 24 (`uo_out_pad_b[0]`, `CAN_TXD`) -> Board A Pin 3 (`ui_ext_in_a[2]`)
 *
 *   - Legacy crossed 3-wire UART jumper (`jumper_mask[1]`):
 *       Board A Pin 24 (`uo_out_pad_a[0]`, `UART_TX`) -> Board B Pin 28 (`ui_ext_in_b[1]`)
 *       Board B Pin 24 (`uo_out_pad_b[0]`, `UART_TX`) -> Board A Pin 28 (`ui_ext_in_a[1]`)
 *
 *   - Issue #887 Zero-Contention 4+4 One-Way Inter-Board Lanes (`jumper_mask[5:2]`):
 *       `jumper_mask[2]` (Lane 0): `uo_out_pad_a[4]` -> `ui_ext_in_b[1]` & `uo_out_pad_b[4]` -> `ui_ext_in_a[1]`
 *       `jumper_mask[3]` (Lane 1): `uo_out_pad_a[5]` -> `ui_ext_in_b[2]` & `uo_out_pad_b[5]` -> `ui_ext_in_a[2]`
 *       `jumper_mask[4]` (Lane 2): `uo_out_pad_a[6]` -> `ui_ext_in_b[3]` & `uo_out_pad_b[6]` -> `ui_ext_in_a[3]`
 *       `jumper_mask[5]` (Lane 3): `uo_out_pad_a[7]` -> `ui_ext_in_b[4]` & `uo_out_pad_b[7]` -> `ui_ext_in_a[4]`
 *       When any `jumper_mask` bit is `0` (jumper wire unplugged), ECP5 `PULLMODE=UP`
 *       `pullup` resistors hold `ui_ext_in_{a,b}[4:1] == 1` (stated idle high).
 *       Board A's dedicated switch-marker output `uo_out_pad_a[3]` (Header Pin 23)
 *       connects ONLY to the testbench logic-analyzer monitor, NEVER to Board B.
 *
 * Optional plusargs:
 *   `+FLASH_A=<hex_bytes_file>` : attach external 16 KiB `0x03`-READ SPI flash to Board A `uio_io_a[3:0]`
 *   `+FLASH_B=<hex_bytes_file>` : attach external 16 KiB `0x03`-READ SPI flash to Board B `uio_io_b[3:0]`
 *   `+LA_TRACE=<path>`          : write logic-analyzer transition log + contention/marker summary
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

  // Scriptable physical jumper mask:
  //   `bit 0`   = legacy 3-wire CAN jumper (`Pin 24 <-> Pin 3`)
  //   `bit 1`   = legacy crossed UART jumper (`Pin 24 <-> Pin 28`)
  //   `bits 5:2`= Issue #887 one-way Lanes 0..3 (`Pins 32,33,8,10 -> Pins 28,3,5,7`)
  reg [7:0] jumper_mask = 8'h00;
  reg return_lane_1_low = 1'b0;
  assign ui_ext_in_a[2] = return_lane_1_low ? 1'b0 : 1'bz;

  // `ui_ext_in[0]` and `ui_ext_in[7:5]` have `PULLMODE=DOWN` in `icepi_zero.lpf`.
  assign ui_ext_in_a[0]   = 1'b0;
  assign ui_ext_in_a[7:5] = 3'b000;
  assign ui_ext_in_b[0]   = 1'b0;
  assign ui_ext_in_b[7:5] = 3'b000;

  // `ui_ext_in[4:1]` (Header Pins 28, 3, 5, 7) have `PULLMODE=UP` in `icepi_zero.lpf`,
  // so every unplugged incoming lane wire reads cleanly as stated idle `1`.
  pullup u_pu_a_ui1 (ui_ext_in_a[1]);
  pullup u_pu_a_ui2 (ui_ext_in_a[2]);
  pullup u_pu_a_ui3 (ui_ext_in_a[3]);
  pullup u_pu_a_ui4 (ui_ext_in_a[4]);
  pullup u_pu_b_ui1 (ui_ext_in_b[1]);
  pullup u_pu_b_ui2 (ui_ext_in_b[2]);
  pullup u_pu_b_ui3 (ui_ext_in_b[3]);
  pullup u_pu_b_ui4 (ui_ext_in_b[4]);

  // Legacy Stage B / Stage C jumpers (used when `jumper_mask[5:2] == 0`)
  assign ui_ext_in_a[2] = (jumper_mask[5:2] == 4'b0000 && jumper_mask[0]) ? uo_out_pad_b[0] : 1'bz;
  assign ui_ext_in_b[2] = (jumper_mask[5:2] == 4'b0000 && jumper_mask[0]) ? uo_out_pad_a[0] : 1'bz;

  assign ui_ext_in_a[1] = (jumper_mask[5:2] == 4'b0000 && jumper_mask[1]) ? uo_out_pad_b[0] : 1'bz;
  assign ui_ext_in_b[1] = (jumper_mask[5:2] == 4'b0000 && jumper_mask[1]) ? uo_out_pad_a[0] : 1'bz;

  // Issue #887 crossed one-way lanes (4 lanes A -> B, 4 lanes B -> A)
  assign ui_ext_in_b[1] = jumper_mask[2] ? uo_out_pad_a[4] : 1'bz;
  assign ui_ext_in_b[2] = jumper_mask[3] ? uo_out_pad_a[5] : 1'bz;
  assign ui_ext_in_b[3] = jumper_mask[4] ? uo_out_pad_a[6] : 1'bz;
  assign ui_ext_in_b[4] = jumper_mask[5] ? uo_out_pad_a[7] : 1'bz;

  assign ui_ext_in_a[1] = jumper_mask[2] ? uo_out_pad_b[4] : 1'bz;
  assign ui_ext_in_a[2] = jumper_mask[3] ? uo_out_pad_b[5] : 1'bz;
  assign ui_ext_in_a[3] = jumper_mask[4] ? uo_out_pad_b[6] : 1'bz;
  assign ui_ext_in_a[4] = jumper_mask[5] ? uo_out_pad_b[7] : 1'bz;

  // Match ECP5 `PULLMODE=UP` on both boards' bidirectional `uio_io[7:0]` headers
  genvar gi;
  generate
    for (gi = 0; gi < 8; gi = gi + 1) begin : g_pu_uio
      pullup u_pu_uio_a (uio_io_a[gi]);
      pullup u_pu_uio_b (uio_io_b[gi]);
    end
  endgenerate

  // Optional external 16 KiB `W25Q128JV` SPI flash modules on `uio_io_{a,b}[3:0]`
  reg        ext_flash_a_en = 1'b0;
  reg        ext_flash_b_en = 1'b0;
  wire       ext_miso_a, ext_miso_oe_a;
  wire       ext_miso_b, ext_miso_oe_b;

  spi_flash_bram #(
      .FLASH_BYTES(16384),
      .ADDR_BITS  (14)
  ) u_ext_flash_a (
      .clk        (clk_a),
      .rst_n      (1'b1),
      .enable     (ext_flash_a_en),
      .wr_en      (1'b0),
      .wr_addr    (14'd0),
      .wr_data    (8'h00),
      .spi_cs_n   (uio_io_a[0] !== 1'b0),
      .spi_mosi   (uio_io_a[1] === 1'b0 ? 1'b0 : 1'b1),
      .spi_sck    (uio_io_a[3] === 1'b1 ? 1'b1 : 1'b0),
      .spi_miso   (ext_miso_a),
      .spi_miso_oe(ext_miso_oe_a)
  );
  assign uio_io_a[2] = (ext_flash_a_en && ext_miso_oe_a) ? ext_miso_a : 1'bz;

  spi_flash_bram #(
      .FLASH_BYTES(16384),
      .ADDR_BITS  (14)
  ) u_ext_flash_b (
      .clk        (clk_b),
      .rst_n      (1'b1),
      .enable     (ext_flash_b_en),
      .wr_en      (1'b0),
      .wr_addr    (14'd0),
      .wr_data    (8'h00),
      .spi_cs_n   (uio_io_b[0] !== 1'b0),
      .spi_mosi   (uio_io_b[1] === 1'b0 ? 1'b0 : 1'b1),
      .spi_sck    (uio_io_b[3] === 1'b1 ? 1'b1 : 1'b0),
      .spi_miso   (ext_miso_b),
      .spi_miso_oe(ext_miso_oe_b)
  );
  assign uio_io_b[2] = (ext_flash_b_en && ext_miso_oe_b) ? ext_miso_b : 1'bz;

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

  // -------------------------------------------------------------------------
  // Continuous Per-Edge Contention, Marker-Isolation & Logic-Analyzer Monitor
  // -------------------------------------------------------------------------
  wire       sw_marker_a = uo_out_pad_a[3];
  wire [3:0] la_a2b      = ui_ext_in_b[4:1];
  wire [3:0] la_b2a      = ui_ext_in_a[4:1];

  integer contention_errors     = 0;
  integer marker_reach_b_errors = 0;
  integer marker_pulses         = 0;
  reg     prev_marker           = 1'b0;

  integer fd_la = 0;
  reg [11:0] prev_la_vec = 12'hFFF;
  reg        la_started  = 1'b0;

  // Check active driver count on every inter-board lane and bidirectional flash/bus wire
  always @(posedge clk_a or posedge clk_b) begin
    // 1. Legacy & one-way jumpers must never be simultaneously asserted on the same input pin
    if ((jumper_mask[5:2] != 4'b0000) && (jumper_mask[1:0] != 2'b00)) begin
      contention_errors = contention_errors + 1;
    end
    // 2. External SPI flash MISO (`uio_io[2]`) must never fight DUT `pad_uio_oe[2]`
    if (ext_flash_a_en && ext_miso_oe_a && u_board_a.pad_uio_oe[2]) begin
      contention_errors = contention_errors + 1;
    end
    if (ext_flash_b_en && ext_miso_oe_b && u_board_b.pad_uio_oe[2]) begin
      contention_errors = contention_errors + 1;
    end
    // 3. No `uio_io` or lane wire may resolve to `1'bx` (multi-driver contention)
    if (la_started) begin
      if ((^la_a2b === 1'bx) || (^la_b2a === 1'bx)) begin
        contention_errors = contention_errors + 1;
      end
      if ((^uio_io_a[3:0] === 1'bx) || (^uio_io_b[3:0] === 1'bx)) begin
        contention_errors = contention_errors + 1;
      end
    end
  end

  always @(posedge clk_a) begin
    if (la_started) begin
      if (sw_marker_a === 1'b1 && prev_marker === 1'b0) begin
        marker_pulses = marker_pulses + 1;
        // Verify pulsing the marker pin on Board A does NOT perturb any Board B input
        // when lanes are idle (`own_lane_out == 4'hF` -> `ui_ext_in_b[4:1]` stays `4'hF`).
        // With the lane link on, Header Pin 3 carries link frames, so this level check
        // does not apply; the marker still has no wire to Board B.
        if (u_board_a.bench_oneway_lanes && !u_board_a.link_en && (u_board_a.own_lane_out == 4'hF) && (ui_ext_in_b[4:1] !== 4'hF)) begin
          marker_reach_b_errors = marker_reach_b_errors + 1;
        end
      end
      prev_marker <= (sw_marker_a === 1'b1);
    end
  end

  wire [11:0] cur_la_vec = {
      la_a2b,
      la_b2a,
      (sw_marker_a === 1'b1),
      uo_out_pad_a[1:0],
      uo_out_pad_b[0]
  };

  always @(cur_la_vec) begin
    if (la_started && (fd_la != 0) && (cur_la_vec !== prev_la_vec)) begin
      $fdisplay(
          fd_la,
          "%0d %x %x %b %x %b",
          $time,
          la_a2b,
          la_b2a,
          (sw_marker_a === 1'b1),
          uo_out_pad_a[1:0],
          uo_out_pad_b[0]
      );
      prev_la_vec = cur_la_vec;
    end
  end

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
  reg [2047:0] flash_a_path;
  reg [2047:0] flash_b_path;
  reg [2047:0] la_trace_path;
  integer fd_in, fd_a, fd_b, code, arg_val, idx, dyn_total, fi;
  time last_marker_cmd_ns;
  time marker_deadline_ns;
  integer marker_delay_clks;
  integer lane_check_mask;
  reg [7:0] op_char, rx_b, cnt_hi_b;

  // After B's final setup byte, keep receiving its autonomous USB reports
  // concurrently with the scripted transactions on A.
  reg listen_b = 0;
  reg [7:0] report_byte;
  integer report_bytes = 0;
  initial begin
    wait (listen_b);
    forever begin
      recv_uart_b(report_byte);
      $fdisplay(fd_b, "%02x", report_byte);
      report_bytes = report_bytes + 1;
    end
  end

  initial begin
    for (fi = 0; fi < 16384; fi = fi + 1) begin
      u_ext_flash_a.flash_ram[fi] = 8'hFF;
      u_ext_flash_b.flash_ram[fi] = 8'hFF;
    end
    if ($value$plusargs("FLASH_A=%s", flash_a_path)) begin
      $readmemh(flash_a_path, u_ext_flash_a.flash_ram);
      ext_flash_a_en = 1'b1;
    end
    if ($value$plusargs("FLASH_B=%s", flash_b_path)) begin
      $readmemh(flash_b_path, u_ext_flash_b.flash_ram);
      ext_flash_b_en = 1'b1;
    end
    if ($value$plusargs("LA_TRACE=%s", la_trace_path)) begin
      fd_la = $fopen(la_trace_path, "w");
      if (fd_la == 0) begin
        $display("ERROR: failed to open LA_TRACE output");
        $finish(2);
      end
      $fdisplay(fd_la, "# FORMAT: t_ns a2b_hex b2a_hex sw_marker a_uo10_hex b_uo0");
    end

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
    la_started  = 1'b1;
    prev_la_vec = cur_la_vec;
    if (fd_la != 0) begin
      $fdisplay(
          fd_la,
          "%0d %x %x %b %x %b",
          $time,
          la_a2b,
          la_b2a,
          (sw_marker_a === 1'b1),
          uo_out_pad_a[1:0],
          uo_out_pad_b[0]
      );
    end

    while (!$feof(fd_in)) begin
      code = $fscanf(fd_in, "%s", op_char);
      if (code == 1) begin
        if (op_char == "W") begin
          code = $fscanf(fd_in, "%h", arg_val);
          jumper_mask = arg_val[7:0];
          repeat (8) @(posedge clk_a);
        end else if (op_char == "M") begin
          // All marker packets take the same number of Board A clocks.
          // Schedule the first byte relative to the preceding marker packet.
          code = $fscanf(fd_in, "%h %d", arg_val, marker_delay_clks);
          if (marker_delay_clks != 0) begin
            marker_deadline_ns = last_marker_cmd_ns + 64'd20 * marker_delay_clks;
            if ($time > marker_deadline_ns)
              $fatal(1, "missed marker deadline by %0d ns", $time - marker_deadline_ns);
            repeat ((marker_deadline_ns - $time) / 20) @(posedge clk_a);
          end
          last_marker_cmd_ns = $time;
          send_uart_a(8'hA5);
          send_uart_a(8'h05);
          send_uart_a(arg_val[7:0]);
        end else if (op_char == "L") begin
          code = $fscanf(fd_in, "%d", arg_val);
          return_lane_1_low = arg_val[0];
        end else if (op_char == "E") begin
          // Both real DUTs must be driving the designated lane bits.
          code = $fscanf(fd_in, "%h", lane_check_mask);
          if ((u_board_a.dut_uio_oe[7:4] & lane_check_mask[7:4]) !== lane_check_mask[7:4] ||
              (u_board_b.dut_uio_oe[7:4] & lane_check_mask[3:0]) !== lane_check_mask[3:0])
            $fatal(1, "missing active lane drivers (expected %h, got %h/%h)",
                   lane_check_mask[7:0], u_board_a.dut_uio_oe[7:4], u_board_b.dut_uio_oe[7:4]);
        end else if (op_char == "D") begin
          code = $fscanf(fd_in, "%d", arg_val);
          repeat (arg_val) @(posedge clk_a);
        end else if (op_char == "A") begin
          code = $fscanf(fd_in, "%h", arg_val);
          send_uart_a(arg_val[7:0]);
        end else if (op_char == "B") begin
          if (listen_b) $fatal(1, "host transmission to B after setup");
          code = $fscanf(fd_in, "%h", arg_val);
          send_uart_b(arg_val[7:0]);
        end else if (op_char == "P") begin
          listen_b = 1;
        end else if (op_char == "J") begin
          // Position of the last complete B frame at this script boundary.
          $fdisplay(fd_a, "%02x", report_bytes[15:8]);
          $fdisplay(fd_a, "%02x", {report_bytes[7:3], 3'b000});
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

    if (fd_la != 0) begin
      $fdisplay(
          fd_la,
          "# SUMMARY end_ns=%0d marker_pulses=%0d contention_errors=%0d marker_reach_b_errors=%0d",
          $time,
          marker_pulses,
          contention_errors,
          marker_reach_b_errors
      );
      $fclose(fd_la);
    end

    if (contention_errors != 0 || marker_reach_b_errors != 0) begin
      $display(
          "ERROR: two-board monitor detected contention_errors=%0d marker_reach_b_errors=%0d",
          contention_errors,
          marker_reach_b_errors
      );
      $finish(2);
    end

    $fclose(fd_in);
    $fclose(fd_a);
    $fclose(fd_b);
    $finish(0);
  end

endmodule

`default_nettype wire
