/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Per-engine zero-touch control-space shim per
 * `spec/decision-records/0027-multi-engine-8x4-architecture.md`.
 *
 * Extends the control space across `k in 0x1A..0x1F` (`ENG_CTRL`,
 * `PIN_UO_MASK`, `PIN_UIO_MASK`, `MBOX_DATA`, `MBOX_STATUS`, `SEC_PM_LO`)
 * with fixed 1-cycle WCTL and fixed 1-cycle RCTL latency while keeping
 * `rtl/protocol_core.v` 100% byte-identical:
 *
 *   1. `WCTL k, Rs` (`{4'hA, Rs[1:0], 2'b00, k}`): passes untouched into
 *      `protocol_core`, where `k in 0x1A..0x1F` retires in 1 cycle with
 *      `ctl_stall = 0`, flags untouched, `PC <- PC + 1`, and `regs[Rs]`
 *      already driven combinationally on `pm_wdata[7:0]`. This shim asserts
 *      `ext_wctl_valid` in the exact executing cycle.
 *
 *   2. `RCTL Rd, k` (`{4'h9, Rd[1:0], 2'b10, k}`): when `shim_executing` is
 *      high (never during a `PM_DATA_HI` data-read return `ctl_stall`,
 *      `WAIT`, `CRC_BYTE`, or `HALT` cycle) and `k in 0x1A..0x1F`, this
 *      shim combinationally substitutes `OP_LDI Rd, ext_ctl_rdata`
 *      (`{4'h1, Rd[1:0], 2'b00, ext_ctl_rdata}`) onto the active fetch word
 *      feeding `protocol_core`. Inside `protocol_core`, `OP_LDI` writes
 *      `regs[Rd] <= ext_ctl_rdata` in 1 cycle, modifies neither `Z` nor `C`,
 *      asserts zero stalls, and advances `PC <- PC + 1`.
 *
 *   3. `shim_executing` mirrors `protocol_core.v`'s own `executing` wire
 *      (`run_phase && fetch_valid && !halted && !waiting && !ctl_stall`)
 *      cycle for cycle across every opcode, stall, reset, and phase edge.
 *
 * DR 0037 widens the served range to `0x1A..0x2F` with the same latencies and
 * adds `run_strobe`, which moves the fetch page on a `WCTL RUN`. DR 0039
 * widens the 1-cycle range to `0x1A..0x3F` for the second shared buffer,
 * pin-change capture, and response-window timer.
 */

`default_nettype none

module protocol_engine_shim (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        run_phase,
    input  wire [15:0] raw_instr_word,
    input  wire [15:0] raw_rom_word,
    input  wire        core_fetch_rom,
    output wire [15:0] core_instr_word,
    output wire [15:0] core_rom_word,
    input  wire [7:0]  ext_ctl_rdata,
    output wire        ext_wctl_valid,
    output wire        ext_rctl_valid,
    output wire [7:0]  ext_ctl_addr,
    output wire        run_strobe,      // DR 0037: a WCTL RUN executes this cycle
    output wire        shim_executing
);

  localparam [3:0] OP_LDI  = 4'h1;
  localparam [3:0] OP_IN   = 4'h9;
  localparam [3:0] OP_OUT  = 4'hA;
  localparam [3:0] OP_WAIT = 4'hB;
  localparam [3:0] OP_HALT = 4'hF;

  localparam [1:0] PORT_UI_IN  = 2'd0;
  localparam [1:0] PORT_UO_OUT = 2'd2;

  localparam [7:0] CTL_PM_DATA_HI = 8'h03;
  localparam [7:0] CTL_PM_DATA_LO = 8'h04;
  localparam [7:0] CTL_RUN        = 8'h05;
  localparam [7:0] CTL_CRC_BYTE   = 8'h14;

  localparam [7:0] CTL_EXT_MIN    = 8'h1A;
  localparam [7:0] CTL_EXT_MAX    = 8'h3F;

  reg       fetch_valid;
  reg       waiting;
  reg [7:0] wait_cnt;
  reg       halted;
  reg       ctl_stall;

  wire [15:0] raw_exec_word = core_fetch_rom ? raw_rom_word : raw_instr_word;
  wire [3:0]  opcode        = raw_exec_word[15:12];
  wire [1:0]  rd            = raw_exec_word[11:10];
  wire [1:0]  rs            = raw_exec_word[9:8];
  wire [7:0]  imm8          = raw_exec_word[7:0];

  wire is_wctl      = (opcode == OP_OUT) && (rs == PORT_UI_IN);
  wire is_rctl      = (opcode == OP_IN)  && (rs == PORT_UO_OUT);
  wire wctl_lo      = is_wctl && (imm8 == CTL_PM_DATA_LO);
  wire wctl_run     = is_wctl && (imm8 == CTL_RUN);
  wire rctl_hi      = is_rctl && (imm8 == CTL_PM_DATA_HI);
  wire ctl_two      = wctl_lo || wctl_run || rctl_hi;
  wire wctl_crcbyte = is_wctl && (imm8 == CTL_CRC_BYTE);

  wire is_ext_idx   = (imm8 >= CTL_EXT_MIN) && (imm8 <= CTL_EXT_MAX);
  wire is_ext_wctl  = is_wctl && is_ext_idx;
  wire is_ext_rctl  = is_rctl && is_ext_idx;

  assign shim_executing = run_phase && fetch_valid && !halted && !waiting && !ctl_stall;
  assign ext_wctl_valid = shim_executing && is_ext_wctl;
  assign ext_rctl_valid = shim_executing && is_ext_rctl;
  assign ext_ctl_addr   = imm8;
  assign run_strobe     = shim_executing && wctl_run;

  wire [15:0] ldi_sub_word = {OP_LDI, rd, 2'b00, ext_ctl_rdata};

  assign core_instr_word = (ext_rctl_valid && !core_fetch_rom) ? ldi_sub_word : raw_instr_word;
  assign core_rom_word   = (ext_rctl_valid &&  core_fetch_rom) ? ldi_sub_word : raw_rom_word;

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      fetch_valid <= 1'b0;
      waiting     <= 1'b0;
      wait_cnt    <= 8'd0;
      halted      <= 1'b0;
      ctl_stall   <= 1'b0;
    end else if (!run_phase) begin
      fetch_valid <= 1'b0;
    end else begin
      fetch_valid <= 1'b1;
      if (fetch_valid && !halted) begin
        if (ctl_stall) begin
          ctl_stall <= 1'b0;
        end else if (waiting) begin
          if (wait_cnt == 8'd1) begin
            waiting <= 1'b0;
          end else begin
            wait_cnt <= wait_cnt - 8'd1;
          end
        end else begin
          if (opcode == OP_HALT) begin
            halted <= 1'b1;
          end else if (opcode == OP_WAIT) begin
            if (imm8 != 8'd0) begin
              waiting  <= 1'b1;
              wait_cnt <= imm8;
            end
          end else if (ctl_two) begin
            ctl_stall <= 1'b1;
          end else if (wctl_crcbyte) begin
            waiting  <= 1'b1;
            wait_cnt <= 8'd8;
          end
        end
      end
    end
  end

endmodule

`default_nettype wire
