`timescale 1ns/1ps
module gate_shadow;
  wire [7:0] g_uo_out, g_uio_out, g_uio_oe;
  gate_netlist g(.clk(tt_um_2amlogic_protocol_emulator.clk), .rst_n(tt_um_2amlogic_protocol_emulator.rst_n), .ena(tt_um_2amlogic_protocol_emulator.ena), .ui_in(tt_um_2amlogic_protocol_emulator.ui_in),
    .uio_in(tt_um_2amlogic_protocol_emulator.uio_in), .uo_out(g_uo_out), .uio_out(g_uio_out), .uio_oe(g_uio_oe));
  integer cycles = 0, writes = 0;
  reg live = 1'b0;
  integer b;
  task check(input [255:0] what, input [15:0] rtl, input [15:0] gate);
    if (rtl !== gate) for (b = 0; b < 16; b = b + 1) if (rtl[b] !== 1'bx && rtl[b] !== gate[b]) begin
      $display("LOCKSTEP DIFFERENCE %0s bit %0d rtl %b gate %b at %0t after %0d cycles", what, b, rtl, gate, $time, cycles);
      $finish;
    end
  endtask
  always @(negedge tt_um_2amlogic_protocol_emulator.rst_n) live = 1'b1;
  always @(negedge tt_um_2amlogic_protocol_emulator.clk) if (live && tt_um_2amlogic_protocol_emulator.rst_n === 1'b1) begin
    cycles = cycles + 1;
    if ((g.\u_prog_mem.u_sram .A_WEN === 1'b1 && g.\u_prog_mem.u_sram .A_MEN === 1'b1) || (g.\u_eng1_pm.u_sram .A_WEN === 1'b1 && g.\u_eng1_pm.u_sram .A_MEN === 1'b1) || (g.\u_eng2_pm.u_sram .A_WEN === 1'b1 && g.\u_eng2_pm.u_sram .A_MEN === 1'b1) || (g.\u_eng3_pm.u_sram .A_WEN === 1'b1 && g.\u_eng3_pm.u_sram .A_MEN === 1'b1) || (g.\u_ext.u_sram .A_WEN === 1'b1 && g.\u_ext.u_sram .A_MEN === 1'b1) || (g.\u_ext.u_sram_b .A_WEN === 1'b1 && g.\u_ext.u_sram_b .A_MEN === 1'b1)) writes = writes + 1;
    check("uo_out", tt_um_2amlogic_protocol_emulator.uo_out, g_uo_out);
    check("uio_out", tt_um_2amlogic_protocol_emulator.uio_out, g_uio_out);
    check("uio_oe", tt_um_2amlogic_protocol_emulator.uio_oe, g_uio_oe);
    if (tt_um_2amlogic_protocol_emulator.u_prog_mem.u_sram.A_MEN !== 1'b0) check("u_prog_mem.A_ADDR", tt_um_2amlogic_protocol_emulator.u_prog_mem.u_sram.A_ADDR, g.\u_prog_mem.u_sram .A_ADDR);
    if (tt_um_2amlogic_protocol_emulator.u_prog_mem.u_sram.A_MEN !== 1'b0 && tt_um_2amlogic_protocol_emulator.u_prog_mem.u_sram.A_WEN !== 1'b0) check("u_prog_mem.A_DIN", tt_um_2amlogic_protocol_emulator.u_prog_mem.u_sram.A_DIN, g.\u_prog_mem.u_sram .A_DIN);
    check("u_prog_mem.A_DOUT", tt_um_2amlogic_protocol_emulator.u_prog_mem.u_sram.A_DOUT, g.\u_prog_mem.u_sram .A_DOUT);
    check("u_prog_mem.A_WEN", tt_um_2amlogic_protocol_emulator.u_prog_mem.u_sram.A_WEN, g.\u_prog_mem.u_sram .A_WEN);
    check("u_prog_mem.A_MEN", tt_um_2amlogic_protocol_emulator.u_prog_mem.u_sram.A_MEN, g.\u_prog_mem.u_sram .A_MEN);
    check("u_prog_mem.A_REN", tt_um_2amlogic_protocol_emulator.u_prog_mem.u_sram.A_REN, g.\u_prog_mem.u_sram .A_REN);
    if (tt_um_2amlogic_protocol_emulator.u_eng1_pm.u_sram.A_MEN !== 1'b0) check("u_eng1_pm.A_ADDR", tt_um_2amlogic_protocol_emulator.u_eng1_pm.u_sram.A_ADDR, g.\u_eng1_pm.u_sram .A_ADDR);
    if (tt_um_2amlogic_protocol_emulator.u_eng1_pm.u_sram.A_MEN !== 1'b0 && tt_um_2amlogic_protocol_emulator.u_eng1_pm.u_sram.A_WEN !== 1'b0) check("u_eng1_pm.A_DIN", tt_um_2amlogic_protocol_emulator.u_eng1_pm.u_sram.A_DIN, g.\u_eng1_pm.u_sram .A_DIN);
    check("u_eng1_pm.A_DOUT", tt_um_2amlogic_protocol_emulator.u_eng1_pm.u_sram.A_DOUT, g.\u_eng1_pm.u_sram .A_DOUT);
    check("u_eng1_pm.A_WEN", tt_um_2amlogic_protocol_emulator.u_eng1_pm.u_sram.A_WEN, g.\u_eng1_pm.u_sram .A_WEN);
    check("u_eng1_pm.A_MEN", tt_um_2amlogic_protocol_emulator.u_eng1_pm.u_sram.A_MEN, g.\u_eng1_pm.u_sram .A_MEN);
    check("u_eng1_pm.A_REN", tt_um_2amlogic_protocol_emulator.u_eng1_pm.u_sram.A_REN, g.\u_eng1_pm.u_sram .A_REN);
    if (tt_um_2amlogic_protocol_emulator.u_eng2_pm.u_sram.A_MEN !== 1'b0) check("u_eng2_pm.A_ADDR", tt_um_2amlogic_protocol_emulator.u_eng2_pm.u_sram.A_ADDR, g.\u_eng2_pm.u_sram .A_ADDR);
    if (tt_um_2amlogic_protocol_emulator.u_eng2_pm.u_sram.A_MEN !== 1'b0 && tt_um_2amlogic_protocol_emulator.u_eng2_pm.u_sram.A_WEN !== 1'b0) check("u_eng2_pm.A_DIN", tt_um_2amlogic_protocol_emulator.u_eng2_pm.u_sram.A_DIN, g.\u_eng2_pm.u_sram .A_DIN);
    check("u_eng2_pm.A_DOUT", tt_um_2amlogic_protocol_emulator.u_eng2_pm.u_sram.A_DOUT, g.\u_eng2_pm.u_sram .A_DOUT);
    check("u_eng2_pm.A_WEN", tt_um_2amlogic_protocol_emulator.u_eng2_pm.u_sram.A_WEN, g.\u_eng2_pm.u_sram .A_WEN);
    check("u_eng2_pm.A_MEN", tt_um_2amlogic_protocol_emulator.u_eng2_pm.u_sram.A_MEN, g.\u_eng2_pm.u_sram .A_MEN);
    check("u_eng2_pm.A_REN", tt_um_2amlogic_protocol_emulator.u_eng2_pm.u_sram.A_REN, g.\u_eng2_pm.u_sram .A_REN);
    if (tt_um_2amlogic_protocol_emulator.u_eng3_pm.u_sram.A_MEN !== 1'b0) check("u_eng3_pm.A_ADDR", tt_um_2amlogic_protocol_emulator.u_eng3_pm.u_sram.A_ADDR, g.\u_eng3_pm.u_sram .A_ADDR);
    if (tt_um_2amlogic_protocol_emulator.u_eng3_pm.u_sram.A_MEN !== 1'b0 && tt_um_2amlogic_protocol_emulator.u_eng3_pm.u_sram.A_WEN !== 1'b0) check("u_eng3_pm.A_DIN", tt_um_2amlogic_protocol_emulator.u_eng3_pm.u_sram.A_DIN, g.\u_eng3_pm.u_sram .A_DIN);
    check("u_eng3_pm.A_DOUT", tt_um_2amlogic_protocol_emulator.u_eng3_pm.u_sram.A_DOUT, g.\u_eng3_pm.u_sram .A_DOUT);
    check("u_eng3_pm.A_WEN", tt_um_2amlogic_protocol_emulator.u_eng3_pm.u_sram.A_WEN, g.\u_eng3_pm.u_sram .A_WEN);
    check("u_eng3_pm.A_MEN", tt_um_2amlogic_protocol_emulator.u_eng3_pm.u_sram.A_MEN, g.\u_eng3_pm.u_sram .A_MEN);
    check("u_eng3_pm.A_REN", tt_um_2amlogic_protocol_emulator.u_eng3_pm.u_sram.A_REN, g.\u_eng3_pm.u_sram .A_REN);
    if (tt_um_2amlogic_protocol_emulator.u_ext.u_sram.A_MEN !== 1'b0) check("u_ext.A_ADDR", tt_um_2amlogic_protocol_emulator.u_ext.u_sram.A_ADDR, g.\u_ext.u_sram .A_ADDR);
    if (tt_um_2amlogic_protocol_emulator.u_ext.u_sram.A_MEN !== 1'b0 && tt_um_2amlogic_protocol_emulator.u_ext.u_sram.A_WEN !== 1'b0) check("u_ext.A_DIN", tt_um_2amlogic_protocol_emulator.u_ext.u_sram.A_DIN, g.\u_ext.u_sram .A_DIN);
    check("u_ext.A_DOUT", tt_um_2amlogic_protocol_emulator.u_ext.u_sram.A_DOUT, g.\u_ext.u_sram .A_DOUT);
    check("u_ext.A_WEN", tt_um_2amlogic_protocol_emulator.u_ext.u_sram.A_WEN, g.\u_ext.u_sram .A_WEN);
    check("u_ext.A_MEN", tt_um_2amlogic_protocol_emulator.u_ext.u_sram.A_MEN, g.\u_ext.u_sram .A_MEN);
    check("u_ext.A_REN", tt_um_2amlogic_protocol_emulator.u_ext.u_sram.A_REN, g.\u_ext.u_sram .A_REN);
    if (tt_um_2amlogic_protocol_emulator.u_ext.u_sram_b.A_MEN !== 1'b0) check("u_ext_b.A_ADDR", tt_um_2amlogic_protocol_emulator.u_ext.u_sram_b.A_ADDR, g.\u_ext.u_sram_b .A_ADDR);
    if (tt_um_2amlogic_protocol_emulator.u_ext.u_sram_b.A_MEN !== 1'b0 && tt_um_2amlogic_protocol_emulator.u_ext.u_sram_b.A_WEN !== 1'b0) check("u_ext_b.A_DIN", tt_um_2amlogic_protocol_emulator.u_ext.u_sram_b.A_DIN, g.\u_ext.u_sram_b .A_DIN);
    check("u_ext_b.A_DOUT", tt_um_2amlogic_protocol_emulator.u_ext.u_sram_b.A_DOUT, g.\u_ext.u_sram_b .A_DOUT);
    check("u_ext_b.A_WEN", tt_um_2amlogic_protocol_emulator.u_ext.u_sram_b.A_WEN, g.\u_ext.u_sram_b .A_WEN);
    check("u_ext_b.A_MEN", tt_um_2amlogic_protocol_emulator.u_ext.u_sram_b.A_MEN, g.\u_ext.u_sram_b .A_MEN);
    check("u_ext_b.A_REN", tt_um_2amlogic_protocol_emulator.u_ext.u_sram_b.A_REN, g.\u_ext.u_sram_b .A_REN);
    if (cycles % 100000 == 0) $display("LOCKSTEP cycles %0d writes %0d", cycles, writes);
  end
  final $display("LOCKSTEP END cycles %0d writes %0d", cycles, writes);
endmodule
