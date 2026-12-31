/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Synthesizable Lattice ECP5 FPGA shim for the IHP SG13CMOS5L foundry single-port
 * 1024x16 SRAM macro (`RM_IHPSG13_1P_1024x16_c2_bm_bist`).
 *
 * Matches the exact 17-port signature and cycle-level contract of
 * `rtl/vendor/RM_IHPSG13_1P_1024x16_c2_bm_bist.v` +
 * `rtl/vendor/RM_IHPSG13_1P_core_behavioral_bm_bist.v`:
 *   - 1,024 words x 16 bits, no array reset (loaded via the serial load phase or
 *     DR 0012 control-space writes, retaining data across `rst_n` pulses for
 *     DR 0013 warm-start verification).
 *   - 1-cycle synchronous read when `MEN && !WEN && REN` (`A_DOUT` registers
 *     `mem[ADDR]` on `posedge A_CLK` and holds its previous registered value
 *     whenever deactivated).
 *   - Bit-masked synchronous write when `MEN && WEN` (`A_BM[b] == 1` writes
 *     `A_DIN[b]`), with synchronous write-through to `A_DOUT` when `REN` is
 *     simultaneously asserted.
 *   - BIST mux (`A_BIST_EN`) preserved for port-level compatibility; when
 *     `A_BIST_EN == 1'b0` and `A_BM == 16'hFFFF` (as wired in
 *     `rtl/protocol_program_memory.v`), `yosys synth_ecp5` constant-folds the
 *     mux/mask and maps each instance directly to one ECP5 `DP16KD` EBR block
 *     RAM with zero latches — scaling automatically from 1 instance in S.0/S.1
 *     to N instances in multi-engine configurations without modifying `rtl/`
 *     or `src/`.
 */

`default_nettype none

module RM_IHPSG13_1P_1024x16_c2_bm_bist (
    input  wire        A_CLK,
    input  wire        A_MEN,
    input  wire        A_WEN,
    input  wire        A_REN,
    input  wire [9:0]  A_ADDR,
    input  wire [15:0] A_DIN,
    input  wire        A_DLY,
    output reg  [15:0] A_DOUT,
    input  wire [15:0] A_BM,
    input  wire        A_BIST_CLK,
    input  wire        A_BIST_EN,
    input  wire        A_BIST_MEN,
    input  wire        A_BIST_WEN,
    input  wire        A_BIST_REN,
    input  wire [9:0]  A_BIST_ADDR,
    input  wire [15:0] A_BIST_DIN,
    input  wire [15:0] A_BIST_BM
);

  wire        men  = A_BIST_EN ? A_BIST_MEN  : A_MEN;
  wire        wen  = A_BIST_EN ? A_BIST_WEN  : A_WEN;
  wire        ren  = A_BIST_EN ? A_BIST_REN  : A_REN;
  wire [9:0]  addr = A_BIST_EN ? A_BIST_ADDR : A_ADDR;
  wire [15:0] din  = A_BIST_EN ? A_BIST_DIN  : A_DIN;
  wire [15:0] bm   = A_BIST_EN ? A_BIST_BM   : A_BM;

  reg [15:0] mem [0:1023];

  integer b;
  always @(posedge A_CLK) begin
    if (men && wen) begin
      for (b = 0; b < 16; b = b + 1) begin
        if (bm[b]) begin
          mem[addr][b] <= din[b];
        end
      end
      if (ren) begin
        for (b = 0; b < 16; b = b + 1) begin
          A_DOUT[b] <= bm[b] ? din[b] : mem[addr][b];
        end
      end
    end else if (men && ren) begin
      A_DOUT <= mem[addr];
    end
  end

  wire _unused = &{A_DLY, A_BIST_CLK, 1'b0};

endmodule

// Passive SG13CMOS5L Metal2/Metal3 silicon artwork macro no-op shim for FPGA
// synthesis and digital-twin simulation (keeps `src/` and `rtl/` unmodified).
module tt_2am_owl_emblem ();
endmodule

`default_nettype wire
