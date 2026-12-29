/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * The normal simulation of the browser build's stimulus (issue #899): Icarus
 * Verilog on `board_pair` with the per-cycle input words of a stimulus file,
 * writing two output words per cycle. `site/wasm/check_cycle.py` compares that
 * file with what the WebAssembly build steps through the same words.
 *
 *   +stimulus=FILE.hex   one 32-bit word per cycle:
 *                        {can_shared, rst_n_b, rst_n_a, ui_in_b[7:0], ui_in_a[7:0]}
 *   +flash_a=FILE.hex    board A's flash image (one byte per line, 8 KiB)
 *   +flash_b=FILE.hex    board B's flash image
 *   +out=FILE.txt        per cycle, one line of two 64-bit hex words:
 *                        {uio_in_b, uio_in_a, uio_out_b, uio_oe_b, uo_out_b,
 *                         uio_out_a, uio_oe_a, uo_out_a}   then ob_b
 *
 * Inputs change on the falling edge and outputs are read 1 ns after the
 * rising edge, when the registers have settled -- the instants the WebAssembly
 * harness uses too.
 */

`timescale 1ns / 1ps

module board_pair_tb;
  reg clk = 1'b0;
  reg rst_n_a = 1'b0, rst_n_b = 1'b0, ena = 1'b1;
  reg can_shared = 1'b0;
  reg [7:0] ui_in_a = 8'h80, ui_in_b = 8'h20;
  reg flash_we = 1'b0, flash_sel = 1'b0;
  reg [12:0] flash_addr = 13'd0;
  reg [7:0] flash_data = 8'h00;
  wire [7:0] uo_out_a, uio_out_a, uio_oe_a, uio_in_a;
  wire [7:0] uo_out_b, uio_out_b, uio_oe_b, uio_in_b;
  wire [63:0] ob_a, ob_b, pins;

  board_pair dut (
      .clk(clk), .rst_n_a(rst_n_a), .rst_n_b(rst_n_b), .ena(ena),
      .can_shared(can_shared), .ui_in_a(ui_in_a), .ui_in_b(ui_in_b),
      .flash_we(flash_we), .flash_sel(flash_sel), .flash_addr(flash_addr), .flash_data(flash_data),
      .uo_out_a(uo_out_a), .uio_out_a(uio_out_a), .uio_oe_a(uio_oe_a), .uio_in_a(uio_in_a),
      .uo_out_b(uo_out_b), .uio_out_b(uio_out_b), .uio_oe_b(uio_oe_b), .uio_in_b(uio_in_b),
      .ob_a(ob_a), .ob_b(ob_b), .pins(pins)
  );

  reg [31:0] stimulus [0:4194303];
  reg [7:0] image_a [0:8191], image_b [0:8191];
  reg [1023:0] stimulus_file, flash_a_file, flash_b_file, out_file;
  integer fd, n, cycles, i;

  initial begin
    if (!$value$plusargs("stimulus=%s", stimulus_file)) begin
      $display("board_pair_tb: +stimulus=FILE.hex is required");
      $finish;
    end
    if (!$value$plusargs("out=%s", out_file)) begin
      $display("board_pair_tb: +out=FILE.txt is required");
      $finish;
    end
    $readmemh(stimulus_file, stimulus);
    cycles = 0;
    while (stimulus[cycles] !== 32'hx && cycles < 4194304) cycles = cycles + 1;
    // The flash images: erased where the file has no byte, then one byte per
    // clock through the write port while both boards are still in reset. The
    // port is set 1 ns after a rising edge, so the flash's falling-edge sample
    // in the same cycle reads settled values.
    for (i = 0; i < 8192; i = i + 1) begin
      image_a[i] = 8'hFF;
      image_b[i] = 8'hFF;
    end
    if ($test$plusargs("flash_a")) begin
      $value$plusargs("flash_a=%s", flash_a_file);
      $readmemh(flash_a_file, image_a);
    end
    if ($test$plusargs("flash_b")) begin
      $value$plusargs("flash_b=%s", flash_b_file);
      $readmemh(flash_b_file, image_b);
    end
    flash_we = 1'b1;
    for (i = 0; i < 8192; i = i + 1) begin
      @(posedge clk); #1; flash_sel = 1'b0; flash_addr = i[12:0]; flash_data = image_a[i];
      @(posedge clk); #1; flash_sel = 1'b1; flash_addr = i[12:0]; flash_data = image_b[i];
    end
    @(posedge clk); #1; flash_we = 1'b0;
    @(negedge clk);
    $display("board_pair_tb: %0d cycles", cycles);
    fd = $fopen(out_file, "w");
    for (i = 0; i < cycles; i = i + 1) begin
      @(negedge clk);
      rst_n_a  = stimulus[i][16];
      rst_n_b  = stimulus[i][17];
      can_shared = stimulus[i][18];
      ui_in_a  = stimulus[i][7:0];
      ui_in_b  = stimulus[i][15:8];
      @(posedge clk);
      #1;
      // Two words per cycle, packed in board_pair.v (`pins`, `ob_b`). They are
      // printed as whole words: Icarus Verilog 13.0 resolves a $display argument
      // whose name ends in another argument's name to the other one (a list such
      // as `uo_out_a, uio_oe_a, uio_out_a` prints uo_out_a twice), so the eight
      // pins are never passed to it by name.
      $fdisplay(fd, "%016x %016x", pins, ob_b);
    end
    $fclose(fd);
    $display("board_pair_tb: done, %0d cycles written", cycles);
    $finish;
  end

  always #10 clk = ~clk;
endmodule
