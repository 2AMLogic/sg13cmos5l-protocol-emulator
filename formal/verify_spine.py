#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Silicon-to-Host Formal Verification Spine End-to-End Verifier (S.1 + S.2 DR 0027 4-Engine).

Orchestrates the full machine-checked 8-layer formal verification spine across:
  1. Lean 4 Formal Spine (`formal/lean/Layer1..9*.lean` + `formal/SpineProofs.lean`):
     - Zero `sorry` (`sorryAx` forbidden), zero custom `axiom`/`constant` declarations,
       zero external dependencies (standard Lean 4 kernel axioms only).
     - Programmatic `#print axioms` audit across every public theorem (>= 100 theorems).
     - Runtime export (`SpineProofs.exportSpineData`) of the verified 256-word Boot ROM
       table and all 65,536 16-bit instruction word latencies (`isaWordCycles`).
  2. Layer 5 Boot-ROM Bit-Exact 3-Way Cross-Check:
     - Lean `bootRomWord` vs `firmware/build/boot/boot_rom.hex` vs `rtl/protocol_boot_rom.v`
       vs fresh re-assembly of `firmware/asm/boot/boot_rom.asm`.
  3. Layer 6 Exhaustive 65,536-Word Cycle-Table & `.cycles.txt` 4-Way Cross-Check:
     - Lean `isaWordCycles` vs `firmware/tools/asm.py` vs `verification/reference_models/isa.py`
       vs RTL `rtl/protocol_core.v` + `rtl/protocol_engine_shim.v` across `0x0000..0xFFFF`,
       plus all committed `.cycles.txt` reports under `firmware/build/`.
  4. Direct RTL Unbounded Yosys + Z3 SMT Suites (`formal/smt/*.smt2`):
     - `core_isa_semantics`, `core_latency_miter`, `program_memory_load`, `p1_p2_primitives`,
       `boot_rom_safety`, `top_uio_open_drain`, and `multi_engine_dr0027`.
  5. 4-SRAM Gate-Level Silicon Equivalence (`gate_level_equiv`):
     - Unbounded sequential equivalence (`yosys` + `yosys-abc`) comparing 4-engine top-level
       RTL against `--gl-netlist` (or `-D__librelane__` IHP `sg13cmos5l_stdcell` synthesis
       when pre-PnR baseline has fewer SRAM macros) across all pad & SRAM macro assertions.
  6. Independent Second-Engine Unbounded Model Checking (`#529` / PR `#579`):
     - `rIC3` IC3 + `ABC pdr` full-top `no_data_dependent_latency` and 16,385-edge
       (`1 + 1024*16`) `serial_load_latency` shift-in proofs.
  7. Negative-Control Synthetic Mutant-Kill Matrix (`--inject-fault` + 28/28 built-in sweep):
     - Verifies 100% kill rate across 28 synthetic hardware, firmware-table, Lean-proof, multi-engine, and gate-level faults.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import urllib.error
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
FORMAL_DIR = REPO_ROOT / "formal"
LEAN_DIR = FORMAL_DIR / "lean"
SMT_DIR = FORMAL_DIR / "smt"

PINNED_IHP_PDK_REV = "e73adb4045731ddec21634146d536380057f6a26"
PINNED_STDCELL_REL = (
    "ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v"
)
PINNED_STDCELL_URL = (
    f"https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/{PINNED_IHP_PDK_REV}/{PINNED_STDCELL_REL}"
)
PINNED_STDCELL_SHA256 = (
    "485945f1b167daa68354548f46c95bdbff7d931516fc5b4edd47f2e2cd555735"
)

ALLOWED_KERNEL_AXIOMS = frozenset({"propext", "Quot.sound", "Classical.choice"})

LEAN_MODULES: Tuple[Tuple[str, Path], ...] = (
    ("lean.Layer1Isa", LEAN_DIR / "Layer1Isa.lean"),
    ("lean.Layer2LatencyLoad", LEAN_DIR / "Layer2LatencyLoad.lean"),
    ("lean.Layer3FetchAhead", LEAN_DIR / "Layer3FetchAhead.lean"),
    ("lean.Layer4Primitives", LEAN_DIR / "Layer4Primitives.lean"),
    ("lean.Layer5BootRom", LEAN_DIR / "Layer5BootRom.lean"),
    ("lean.Layer6CycleTable", LEAN_DIR / "Layer6CycleTable.lean"),
    ("lean.Layer7OpenDrain", LEAN_DIR / "Layer7OpenDrain.lean"),
    ("lean.Layer8MultiEngine", LEAN_DIR / "Layer8MultiEngine.lean"),
    ("lean.Layer9Eth10btImage", LEAN_DIR / "Layer9Eth10btImage.lean"),
    ("lean.Layer9FirmwareTiming", LEAN_DIR / "Layer9FirmwareTiming.lean"),
    ("lean.Layer9PassiveListen", LEAN_DIR / "Layer9PassiveListen.lean"),
    ("lean.Layer9Eth10btComplement", LEAN_DIR / "Layer9Eth10btComplement.lean"),
    ("SpineProofs", FORMAL_DIR / "SpineProofs.lean"),
)

LAYER9_HEX: Tuple[Tuple[str, Path], ...] = (
    ("ETH10BT_P", REPO_ROOT / "firmware/build/eth_10bt_p.hex"),
    ("ETH10BT_N", REPO_ROOT / "firmware/build/eth_10bt_n.hex"),
    ("CLASSIFY_RULES", REPO_ROOT / "firmware/build/classify_rules.hex"),
    ("SUPERVISOR", REPO_ROOT / "firmware/build/supervisor.hex"),
)

# `firmware_hex` mutants: image tag -> (word address, committed word, mutated word).
ETH10BT_HEX_MUTATIONS: Dict[str, Tuple[int, int, int]] = {
    "ETH10BT_P": (0x94, 0x1055, 0x1005),
    "ETH10BT_N": (0x00, 0x1000, 0x1001),
}

# Mutant kinds requiring Stage 1 Lean compilation / table export (unavailable under `--quick`).
LEAN_EXPORT_FAULT_KINDS = ("asm_cycle", "firmware_hex", "lean_proof")

SMT_SUITES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("core_isa_semantics", ("protocol_core",)),
    ("core_latency_miter", ("protocol_core",)),
    ("program_memory_load", ("protocol_program_memory",)),
    ("p1_p2_primitives", ("protocol_core",)),
    ("boot_rom_safety", ("protocol_boot_rom", "protocol_core")),
    ("top_uio_open_drain", ("tt_um_2amlogic_protocol_emulator",)),
    ("multi_engine_dr0027", ("tt_um_2amlogic_protocol_emulator",)),
)

IHP_UDP_SYNTH_VERILOG = """
module ihp_mux2 (output wire z, input wire a, b, s); assign z = s ? b : a; endmodule
module ihp_mux4 (output wire z, input wire a, b, c, d, s0, s1);
  assign z = s1 ? (s0 ? d : c) : (s0 ? b : a);
endmodule
module ihp_mux8 (output wire z, input wire a, b, c, d, e, f, g, h, s0, s1, s2);
  assign z = s2 ? (s1 ? (s0 ? h : g) : (s0 ? f : e))
                : (s1 ? (s0 ? d : c) : (s0 ? b : a));
endmodule
module ihp_dff (output reg q, input wire v, clk, d, xcr);
  always @(posedge clk) q <= d;
endmodule
module ihp_dff_r (output reg q, input wire v, clk, d, r, xcr);
  always @(posedge clk or posedge r) if (r) q <= 1'b0; else q <= d;
endmodule
module ihp_dff_s (output reg q, input wire v, clk, d, s, xcr);
  always @(posedge clk or posedge s) if (s) q <= 1'b1; else q <= d;
endmodule
module ihp_dff_sr_0 (output reg q, input wire v, clk, d, s, r, xcr);
  always @(posedge clk or posedge r or posedge s)
    if (r) q <= 1'b0; else if (s) q <= 1'b1; else q <= d;
endmodule
module ihp_dff_sr_1 (output reg q, input wire v, clk, d, s, r, xcr);
  always @(posedge clk or posedge s or posedge r)
    if (s) q <= 1'b1; else if (r) q <= 1'b0; else q <= d;
endmodule
module ihp_latch (output reg q, input wire v, clk, d);
  always @(*) if (clk) q = d;
endmodule
module ihp_latch_r (output reg q, input wire v, clk, d, r);
  always @(*) if (r) q = 1'b0; else if (clk) q = d;
endmodule
module ihp_latch_s (output reg q, input wire v, clk, d, s);
  always @(*) if (s) q = 1'b1; else if (clk) q = d;
endmodule
module ihp_latch_sr_0 (output reg q, input wire v, clk, d, s, r);
  always @(*) if (r) q = 1'b0; else if (s) q = 1'b1; else if (clk) q = d;
endmodule
module ihp_latch_sr_1 (output reg q, input wire v, clk, d, s, r);
  always @(*) if (s) q = 1'b1; else if (r) q = 1'b0; else if (clk) q = d;
endmodule
"""

def build_gl_dsec_wrapper_verilog(num_srams: int) -> str:
    """Generate a dual-network sequential equivalence wrapper (`3 + 11*K` port bundles, `24 + 93*K` bits)."""
    in_d = ",\n".join(
        f"    input wire [15:0] in_sram{k}_A_DOUT" for k in range(num_srams)
    )
    outs: List[str] = [
        "    output wire [7:0] out_uo_out,",
        "    output wire [7:0] out_uio_out,",
        "    output wire [7:0] out_uio_oe" + ("," if num_srams > 0 else ""),
    ]
    conns: List[str] = [
        "    .uo_out(out_uo_out), .uio_out(out_uio_out), .uio_oe(out_uio_oe)",
    ]
    for k in range(num_srams):
        p = f"sram{k}"
        sep = "," if k + 1 < num_srams else ""
        outs.append(
            f"    output wire [9:0] o_{p}_AA, o_{p}_BA,\n"
            f"    output wire [15:0] o_{p}_AD, o_{p}_ABM, o_{p}_BD, o_{p}_BBM,\n"
            f"    output wire o_{p}_AM, o_{p}_AW, o_{p}_AR, o_{p}_ADL, "
            f"o_{p}_BC, o_{p}_BE, o_{p}_BM, o_{p}_BW, o_{p}_BR{sep}"
        )
        conns.append(
            f"    .{p}_A_DOUT(in_{p}_A_DOUT), .{p}_A_ADDR(o_{p}_AA), "
            f".{p}_A_DIN(o_{p}_AD), .{p}_A_BM(o_{p}_ABM),\n"
            f"    .{p}_A_MEN(o_{p}_AM), .{p}_A_WEN(o_{p}_AW), "
            f".{p}_A_REN(o_{p}_AR), .{p}_A_DLY(o_{p}_ADL),\n"
            f"    .{p}_A_BIST_CLK(o_{p}_BC), .{p}_A_BIST_EN(o_{p}_BE), "
            f".{p}_A_BIST_MEN(o_{p}_BM), .{p}_A_BIST_WEN(o_{p}_BW), .{p}_A_BIST_REN(o_{p}_BR),\n"
            f"    .{p}_A_BIST_ADDR(o_{p}_BA), .{p}_A_BIST_DIN(o_{p}_BD), .{p}_A_BIST_BM(o_{p}_BBM)"
        )
    return f"""
module gl_dsec_wrap (
    input wire clk,
    input wire in_rst_n,
    input wire in_ena,
    input wire [7:0] in_ui_in,
    input wire [7:0] in_uio_in,
{in_d},
{chr(10).join(outs)}
);
  reg rst_done = 1'b0;
  always @(posedge clk) rst_done <= 1'b1;
  wire rst_n = rst_done && in_rst_n;

  tt_um_2amlogic_protocol_emulator u_dut (
    .clk(clk), .rst_n(rst_n), .ena(in_ena), .ui_in(in_ui_in), .uio_in(in_uio_in),
{("," + chr(10)).join(conns)}
  );
endmodule
"""


def aiger_output_count(aig: bytes) -> int:
    """Number of outputs in a binary AIGER file (header `aig M I L O A`)."""
    fields = aig.split(b"\n", 1)[0].split()
    if len(fields) < 6 or fields[0] != b"aig":
        raise SpineVerificationError(f"Unexpected AIGER header: {fields[:6]!r}")
    return int(fields[4])


def tie_sram_address_bit_low(cut_json: Path, out_json: Path, port: str, bit: int) -> None:
    """Copy a boundary-cut netlist with one SRAM address bit held at 0 (negative control)."""
    data = json.loads(cut_json.read_text(encoding="utf-8"))
    bits = data["modules"]["tt_um_2amlogic_protocol_emulator"]["ports"][port]["bits"]
    if len(bits) != 10 or bits[bit] == "0":
        raise SpineVerificationError(f"Address control cannot be planted on {port}[{bit}]")
    bits[bit] = "0"
    out_json.write_text(json.dumps(data), encoding="utf-8")


class SpineVerificationError(RuntimeError):
    """Raised when any formal spine proof, cross-check, or axiom audit fails."""


@dataclass(frozen=True)
class ToolPaths:
    lean: Optional[Path]
    yosys: Path
    yosys_abc: Path
    z3: Path
    ric3: Optional[Path]
    stdcell_v: Optional[Path]
    stdcell_source: str = "local"


@dataclass(frozen=True)
class FaultSpec:
    name: str
    layer: str
    target: str
    description: str
    kind: str  # "rtl", "asm_cycle", "firmware_hex", "lean_proof", "gl_netlist"
    rel_path: Optional[str] = None
    old_text: Optional[str] = None
    new_text: Optional[str] = None
    smt_suite: Optional[str] = None
    smt_top: Optional[str] = None
    lean_proof_modules: Tuple[str, ...] = ()
    lean_proof_obligation: Optional[str] = None


FAULT_CATALOG: Tuple[FaultSpec, ...] = (
    FaultSpec(
        name="alu_sub_carry_flip",
        layer="Layer 1",
        target="rtl/protocol_core.v",
        description="Flips SUB borrow flag polarity (sub_diff[8] -> ~sub_diff[8]).",
        kind="rtl",
        rel_path="rtl/protocol_core.v",
        old_text="flag_c   <= sub_diff[8];  // borrow: minuend < subtrahend (see header)",
        new_text="flag_c   <= ~sub_diff[8]; // FAULT: inverted borrow convention",
        smt_suite="core_isa_semantics",
        smt_top="protocol_core",
    ),
    FaultSpec(
        name="shf_clobbers_flag_z",
        layer="Layer 1",
        target="rtl/protocol_core.v",
        description="Makes SHF overwrite flag_z instead of preserving Z and writing C only.",
        kind="rtl",
        rel_path="rtl/protocol_core.v",
        old_text=(
            "            OP_SHF: begin\n"
            "              regs[rd] <= shf_res;\n"
            "              flag_c   <= shf_c;\n"
            "            end"
        ),
        new_text=(
            "            OP_SHF: begin\n"
            "              regs[rd] <= shf_res;\n"
            "              flag_z   <= (shf_res == 8'h00); // FAULT\n"
            "              flag_c   <= shf_c;\n"
            "            end"
        ),
        smt_suite="core_isa_semantics",
        smt_top="protocol_core",
    ),
    FaultSpec(
        name="wait_early_out_on_ui_in",
        layer="Layer 2",
        target="rtl/protocol_core.v",
        description="Terminates WAIT stall early when port_ui_in[0] is high (pin-dependent latency).",
        kind="rtl",
        rel_path="rtl/protocol_core.v",
        old_text="          if (wait_cnt == 8'd1) begin",
        new_text="          if ((wait_cnt == 8'd1) || port_ui_in[0]) begin // FAULT",
        smt_suite="core_latency_miter",
        smt_top="protocol_core",
    ),
    FaultSpec(
        name="ctl_stall_data_stretch",
        layer="Layer 2",
        target="rtl/protocol_core.v",
        description="Stretches WCTL PM_ADDR by 1 stall cycle when Rs == 0xFF (register-dependent latency).",
        kind="rtl",
        rel_path="rtl/protocol_core.v",
        old_text="                    CTL_PM_ADDR:    pm_addr_r <= rd_val;",
        new_text=(
            "                    CTL_PM_ADDR: begin\n"
            "                      pm_addr_r <= rd_val;\n"
            "                      if (rd_val == 8'hFF) ctl_stall <= 1'b1; // FAULT\n"
            "                    end"
        ),
        smt_suite="core_latency_miter",
        smt_top="protocol_core",
    ),
    FaultSpec(
        name="crc_byte_stall_7",
        layer="Layer 2 / Layer 6",
        target="rtl/protocol_core.v",
        description="Loads wait_cnt <= 7 instead of 8 on WCTL CRC_BYTE (8 cycles instead of 9).",
        kind="rtl",
        rel_path="rtl/protocol_core.v",
        old_text="                      waiting  <= 1'b1;\n                      wait_cnt <= 8'd8;",
        new_text="                      waiting  <= 1'b1;\n                      wait_cnt <= 8'd7; // FAULT",
        smt_suite="core_isa_semantics",
        smt_top="protocol_core",
    ),
    FaultSpec(
        name="load_wrap_on_1024",
        layer="Layer 2",
        target="rtl/protocol_program_memory.v",
        description="Wraps wr_addr modulo 1,024 instead of saturating full=1 at 1,024 words.",
        kind="rtl",
        rel_path="rtl/protocol_program_memory.v",
        old_text=(
            "              if (wr_addr == 10'd1023) begin\n"
            "                full <= 1'b1;\n"
            "              end else begin\n"
            "                wr_addr <= wr_addr + 10'd1;\n"
            "              end"
        ),
        new_text="              wr_addr <= wr_addr + 10'd1; // FAULT: wraps on 1,024th word",
        smt_suite="program_memory_load",
        smt_top="protocol_program_memory",
    ),
    FaultSpec(
        name="load_mid_run_reentry",
        layer="Layer 2",
        target="rtl/protocol_program_memory.v",
        description="Allows mode_pin=1 to drop run_phase and re-enter load_active mid-run.",
        kind="rtl",
        rel_path="rtl/protocol_program_memory.v",
        old_text="      end else if (load_active) begin",
        new_text=(
            "      end else if (run_phase_r && mode_pin) begin\n"
            "        run_phase_r <= 1'b0; // FAULT: mid-run reprogram race\n"
            "        load_active <= 1'b1;\n"
            "      end else if (load_active) begin"
        ),
        smt_suite="program_memory_load",
        smt_top="protocol_program_memory",
    ),
    FaultSpec(
        name="fetch_ahead_missing_prime",
        layer="Layer 3",
        target="rtl/protocol_core.v",
        description="Skips DR 0005 +1 priming cycle at run_phase entry (fetch_valid initialized high).",
        kind="rtl",
        rel_path="rtl/protocol_core.v",
        old_text=(
            "    end else if (!run_phase) begin\n"
            "      // Load phase (or the pre-sampling cycle): hold the PC at 0 and keep\n"
            "      // the fetched word marked invalid. No architectural state changes --\n"
            "      // nothing executes until run_phase rises.\n"
            "      pc          <= 8'd0;\n"
            "      fetch_valid <= 1'b0;"
        ),
        new_text=(
            "    end else if (!run_phase) begin\n"
            "      pc          <= 8'd0;\n"
            "      fetch_valid <= 1'b1; // FAULT: missing +1 priming cycle"
        ),
        smt_suite="core_isa_semantics",
        smt_top="protocol_core",
    ),
    FaultSpec(
        name="rom_fetch_leaks_pm_fetch",
        layer="Layer 3 / Layer 5",
        target="rtl/protocol_core.v",
        description="Asserts pm_fetch=1 while fetch_rom is active prior to WCTL RUN.",
        kind="rtl",
        rel_path="rtl/protocol_core.v",
        old_text="  assign pm_fetch   = !fetch_rom || (ctl_stall && stall_run);",
        new_text="  assign pm_fetch   = 1'b1; // FAULT: leaks unverified SRAM fetch during boot ROM",
        smt_suite="boot_rom_safety",
        smt_top="protocol_core",
    ),
    FaultSpec(
        name="p1_crc_mask_off_by_one",
        layer="Layer 4",
        target="rtl/protocol_core.v",
        description="Off-by-one P1 CRC width mask (crc_wm1 > gi instead of crc_wm1 >= gi).",
        kind="rtl",
        rel_path="rtl/protocol_core.v",
        old_text="      assign crc_mask[gi] = (crc_wm1 >= gi);",
        new_text="      assign crc_mask[gi] = (crc_wm1 > gi); // FAULT: off-by-one mask width",
        smt_suite="p1_p2_primitives",
        smt_top="protocol_core",
    ),
    FaultSpec(
        name="p2_stuff_threshold_off_by_one",
        layer="Layer 4",
        target="rtl/protocol_core.v",
        description="Triggers P2 bit-stuffing at line_cnt > N instead of line_cnt == N.",
        kind="rtl",
        rel_path="rtl/protocol_core.v",
        old_text="  wire       line_due   = (line_ones || line_equal) && (line_cnt == line_cfg[6:4]);",
        new_text="  wire       line_due   = (line_ones || line_equal) && (line_cnt > line_cfg[6:4]); // FAULT",
        smt_suite="p1_p2_primitives",
        smt_top="protocol_core",
    ),
    FaultSpec(
        name="p2_nrzi_toggle_on_one_in_usb",
        layer="Layer 4",
        target="rtl/protocol_core.v",
        description="Toggles USB NRZI mode (2'b01) on 1-bits instead of 0-bits.",
        kind="rtl",
        rel_path="rtl/protocol_core.v",
        old_text="  wire       line_lvl_n = (line_cfg[1:0] == 2'b01) ? (line_lvl ^ ~line_e) :  // toggle on 0",
        new_text="  wire       line_lvl_n = (line_cfg[1:0] == 2'b01) ? (line_lvl ^ line_e) :   // FAULT",
        smt_suite="p1_p2_primitives",
        smt_top="protocol_core",
    ),
    FaultSpec(
        name="boot_rom_skip_comp_check",
        layer="Layer 5",
        target="rtl/protocol_boot_rom.v",
        description="Replaces Boot ROM F8 count-complement BNZ h_nak guard at 0x83 with NOP.",
        kind="rtl",
        rel_path="rtl/protocol_boot_rom.v",
        old_text="      8'h83: word = 16'hE040;",
        new_text="      8'h83: word = 16'h0000; // FAULT: skips F8 complement check",
        smt_suite="boot_rom_safety",
        smt_top="protocol_boot_rom",
    ),
    FaultSpec(
        name="boot_rom_allow_zero_sig",
        layer="Layer 5",
        target="rtl/protocol_boot_rom.v",
        description="Replaces Boot ROM F1 zero-signature BZ uart_entry guard at 0x9F with NOP.",
        kind="rtl",
        rel_path="rtl/protocol_boot_rom.v",
        old_text="      8'h9F: word = 16'hD009;",
        new_text="      8'h9F: word = 16'h0000; // FAULT: permits all-zero SRAM image",
        smt_suite="boot_rom_safety",
        smt_top="protocol_boot_rom",
    ),
    FaultSpec(
        name="asm_cycle_table_drift",
        layer="Layer 6",
        target="firmware/tools/asm.py (cycle table)",
        description="Drifts assembler cycle model for WCTL PM_DATA_LO (0x04) from 2 cycles to 1.",
        kind="asm_cycle",
    ),
    FaultSpec(
        name="uio_od_drive_high_glitch",
        layer="Layer 7",
        target="src/tt_um_2amlogic_protocol_emulator.v",
        description="Removes DR 0020 ~uio_od mask on uio_out, causing active-high open-drain contention under skew.",
        kind="rtl",
        rel_path="src/tt_um_2amlogic_protocol_emulator.v",
        old_text="  assign uio_out = core_uio_out & ~uio_od;",
        new_text="  assign uio_out = core_uio_out; // FAULT: pre-DR-0020 open-drain high glitch",
        smt_suite="top_uio_open_drain",
        smt_top="tt_um_2amlogic_protocol_emulator",
    ),
    FaultSpec(
        name="crossbar_skip_steal_clear",
        layer="Layer 8 (DR 0027)",
        target="src/tt_um_2amlogic_protocol_emulator.v",
        description="Omits atomic `& ~eng0_wdata` steal-clear on uo_mask_0, allowing 2-engine pin contention.",
        kind="rtl",
        rel_path="src/tt_um_2amlogic_protocol_emulator.v",
        old_text="            uo_mask_0 <= (cfg_target_eng == 2'd0) ? eng0_wdata : (uo_mask_0 & ~eng0_wdata);",
        new_text="            uo_mask_0 <= (cfg_target_eng == 2'd0) ? eng0_wdata : uo_mask_0; // FAULT",
        smt_suite="multi_engine_dr0027",
        smt_top="tt_um_2amlogic_protocol_emulator",
    ),
    FaultSpec(
        name="shim_intercept_during_pm_stall",
        layer="Layer 8 (DR 0027)",
        target="rtl/protocol_engine_shim.v",
        description="Omits `!ctl_stall` from shim_executing, corrupting PM_DATA_HI data words like 0x921D.",
        kind="rtl",
        rel_path="rtl/protocol_engine_shim.v",
        old_text="  assign shim_executing = run_phase && fetch_valid && !halted && !waiting && !ctl_stall;",
        new_text="  assign shim_executing = run_phase && fetch_valid && !halted && !waiting; // FAULT",
        smt_suite="multi_engine_dr0027",
        smt_top="tt_um_2amlogic_protocol_emulator",
    ),
    FaultSpec(
        name="non_supervisor_eng_ctrl_write",
        layer="Layer 8 (DR 0027)",
        target="src/tt_um_2amlogic_protocol_emulator.v",
        description="Allows secondary Engine 1 (`eng1_ext_wctl`) to mutate supervisor ENG_CTRL and pin masks.",
        kind="rtl",
        rel_path="src/tt_um_2amlogic_protocol_emulator.v",
        old_text="      if (eng0_ext_wctl) begin",
        new_text="      if (eng0_ext_wctl || eng1_ext_wctl) begin // FAULT: privilege escalation",
        smt_suite="multi_engine_dr0027",
        smt_top="tt_um_2amlogic_protocol_emulator",
    ),
    FaultSpec(
        name="mailbox_pop_clobbers_simultaneous_write",
        layer="Layer 8 (DR 0027)",
        target="src/tt_um_2amlogic_protocol_emulator.v",
        description="Prioritizes mbox_clr_0 over incoming mbox_w1, dropping simultaneous incoming mailbox writes.",
        kind="rtl",
        rel_path="src/tt_um_2amlogic_protocol_emulator.v",
        old_text=(
            "      if (mbox_w0 && (mbox_dest_0 == 2'd0)) begin\n"
            "        mbox_data_0   <= eng0_wdata;\n"
            "        mbox_valid[0] <= 1'b1;"
        ),
        new_text=(
            "      if (mbox_clr_0) begin\n"
            "        mbox_valid[0] <= 1'b0; // FAULT: pop drops simultaneous incoming write\n"
            "      end else if (mbox_w0 && (mbox_dest_0 == 2'd0)) begin\n"
            "        mbox_data_0   <= eng0_wdata;\n"
            "        mbox_valid[0] <= 1'b1;"
        ),
        smt_suite="multi_engine_dr0027",
        smt_top="tt_um_2amlogic_protocol_emulator",
    ),
    FaultSpec(
        name="eth_10bt_p_hex_word_drift",
        layer="Layer 9 (Firmware)",
        target="firmware/build/eth_10bt_p.hex",
        description="Changes one payload table word of eth_10bt_p.hex (0x94: 0x1055 -> 0x1005) without updating the Lean image.",
        kind="firmware_hex",
    ),
    FaultSpec(
        name="eth_10bt_n_hex_word_drift",
        layer="Layer 9 (Firmware)",
        target="firmware/build/eth_10bt_n.hex",
        description="Changes one code word of eth_10bt_n.hex (0x00: 0x1000 -> 0x1001) without updating the Lean image.",
        kind="firmware_hex",
    ),
    FaultSpec(
        name="eth_10bt_p_halfbit_off_by_one",
        layer="Layer 9 (Firmware Timing)",
        target="formal/lean/Layer9Eth10btImage.lean -> Layer9FirmwareTiming.lean -> Layer9Eth10btComplement.lean",
        description="Mutates eth_10bt_p bit-4 NOP at 0x45 (0x0000 -> 0xB001 WAIT 1), stretching one half-bit off the 3-cycle grid.",
        kind="lean_proof",
        rel_path="formal/lean/Layer9Eth10btImage.lean",
        old_text="0x0000#16 -- 0x45",
        new_text="0xB001#16 -- 0x45",
        lean_proof_modules=("lean.Layer9Eth10btComplement",),
        lean_proof_obligation="td-plus-halfbit",
    ),
    FaultSpec(
        name="eth_10bt_p_missing_midbit_transition",
        layer="Layer 9 (Firmware Timing)",
        target="formal/lean/Layer9Eth10btImage.lean -> Layer9FirmwareTiming.lean",
        description="Mutates eth_10bt_p bit-0 mid-bit drive at 0x2C (OUT UO_OUT, R0 0xA200 -> OUT UO_OUT, R1 0xA600), omitting the mid-bit Manchester transition.",
        kind="lean_proof",
        rel_path="formal/lean/Layer9Eth10btImage.lean",
        old_text="0xA200#16 -- 0x2C",
        new_text="0xA600#16 -- 0x2C",
        lean_proof_modules=("lean.Layer9FirmwareTiming",),
        lean_proof_obligation="td-plus-midbit",
    ),
    FaultSpec(
        name="eth_10bt_n_polarity_flip",
        layer="Layer 9 (TD+/TD- Opposition)",
        target="formal/lean/Layer9Eth10btImage.lean -> Layer9Eth10btComplement.lean",
        description="Mutates eth_10bt_n octet_loop drive at 0x1C (OUT UIO_OUT, R1 0xA700 -> OUT UIO_OUT, R0 0xA300), breaking TD+/TD- differential opposition.",
        kind="lean_proof",
        rel_path="formal/lean/Layer9Eth10btImage.lean",
        old_text="0xA700#16 -- 0x1C",
        new_text="0xA300#16 -- 0x1C",
        lean_proof_modules=("lean.Layer9Eth10btComplement",),
        lean_proof_obligation="td-minus-polarity",
    ),
    FaultSpec(
        name="eth_10bt_align_wait_off_by_one",
        layer="Layer 9 (TD+/TD- Phase Lock)",
        target="formal/lean/Layer9Eth10btImage.lean -> Layer9Eth10btComplement.lean",
        description="Mutates eth_10bt_p post-ENG_CTRL phase-alignment delay at 0x0A (WAIT 4 0xB004 -> WAIT 3 0xB003), desynchronizing TD+ and TD- by 1 cycle.",
        kind="lean_proof",
        rel_path="formal/lean/Layer9Eth10btImage.lean",
        old_text="0xB004#16 -- 0x0A",
        new_text="0xB003#16 -- 0x0A",
        lean_proof_modules=("lean.Layer9Eth10btComplement",),
        lean_proof_obligation="engine-phase-lock",
    ),
    FaultSpec(
        name="classifier_supervisor_grants_bus_pin",
        layer="Layer 9 (Passive Listen Safety)",
        target="formal/lean/Layer9Eth10btImage.lean -> Layer9PassiveListen.lean",
        description="Changes the Slot-1 supervisor release mask to 0x40, giving the classifier W2 output ownership while listening.",
        kind="lean_proof",
        rel_path="formal/lean/Layer9Eth10btImage.lean",
        old_text="0x1C00#16 -- supervisor 0x24",
        new_text="0x1C40#16 -- supervisor 0x24",
        lean_proof_modules=("lean.Layer9PassiveListen",),
        lean_proof_obligation="classifier-listen-mask",
    ),
    FaultSpec(
        name="gl_netlist_bit_flip",
        layer="Gate-Level Silicon",
        target="reference-asrouted.v (post-route netlist)",
        description="Inserts an sg13cmos5l_inv_1 gate inversion on uo_out[0] in the post-route gate-level netlist.",
        kind="gl_netlist",
    ),
)

FAULT_BY_NAME: Dict[str, FaultSpec] = {f.name: f for f in FAULT_CATALOG}


def _find_binary(name: str, extra_candidates: Sequence[Path]) -> Optional[Path]:
    env_override = os.environ.get(f"{name.upper().replace('-', '_')}_BIN")
    if env_override and Path(env_override).is_file():
        return Path(env_override)
    for cand in extra_candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    found = shutil.which(name)
    return Path(found) if found else None


def fetch_pinned_stdcell(
    cache_dir: Optional[Path] = None,
    url: str = PINNED_STDCELL_URL,
    expected_sha256: Optional[str] = None,
) -> Path:
    """Fetch and SHA-256-verify Apache-2.0 `sg13cmos5l_stdcell.v` at pinned IHP-Open-PDK commit."""
    want_sha = expected_sha256 if expected_sha256 is not None else PINNED_STDCELL_SHA256
    cdir = (
        cache_dir
        if cache_dir is not None
        else Path(tempfile.gettempdir()) / f"ihp-sg13cmos5l-{PINNED_IHP_PDK_REV[:12]}"
    )
    target = cdir / "sg13cmos5l_stdcell.v"
    if target.is_file():
        if hashlib.sha256(target.read_bytes()).hexdigest() == want_sha:
            return target
        target.unlink(missing_ok=True)

    cdir.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            data = resp.read()
    except (OSError, urllib.error.URLError) as exc:
        raise SpineVerificationError(
            f"Failed to fetch pinned `sg13cmos5l_stdcell.v` from {url}: {exc}"
        ) from exc

    got_sha = hashlib.sha256(data).hexdigest()
    if got_sha != want_sha:
        raise SpineVerificationError(
            f"SHA-256 mismatch for fetched `sg13cmos5l_stdcell.v`: "
            f"expected {want_sha}, got {got_sha}"
        )

    fd, tmp_name = tempfile.mkstemp(prefix="sg13cmos5l_stdcell_", suffix=".v", dir=str(cdir))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, target)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return target


def discover_tools(
    pdk_stdcell_override: Optional[Path] = None,
    *,
    require_lean: bool = True,
    require_stdcell: bool = True,
    allow_fetch_stdcell: bool = False,
    force_fetch_stdcell: bool = False,
    stdcell_cache_dir: Optional[Path] = None,
) -> ToolPaths:
    home = Path.home()
    oss_bin = home / "pdks/tools/oss-cad-suite/bin"
    hb_bin = Path("/opt/homebrew/bin")

    lean = _find_binary("lean", [hb_bin / "lean", home / ".elan/bin/lean"])
    if lean is None and require_lean:
        raise SpineVerificationError("Could not find `lean` binary (Lean 4).")

    # Prefer OSS CAD Suite Yosys because yosys-abc is paired with it for AIGER PDR.
    yosys = _find_binary("yosys", [oss_bin / "yosys", hb_bin / "yosys"])
    if yosys is None:
        raise SpineVerificationError("Could not find `yosys` binary.")

    yosys_abc = _find_binary("yosys-abc", [oss_bin / "yosys-abc", hb_bin / "yosys-abc"])
    if yosys_abc is None:
        raise SpineVerificationError("Could not find `yosys-abc` binary.")

    z3 = _find_binary("z3", [hb_bin / "z3", oss_bin / "z3"])
    if z3 is None:
        raise SpineVerificationError("Could not find `z3` binary.")

    ric3 = _find_binary("ric3", [home / ".cargo/bin/ric3", hb_bin / "ric3"])

    stdcell_v: Optional[Path] = None
    stdcell_source = "local"
    if pdk_stdcell_override is not None:
        if not pdk_stdcell_override.is_file():
            raise SpineVerificationError(
                f"`--pdk-stdcell` file does not exist: {pdk_stdcell_override}"
            )
        stdcell_v = pdk_stdcell_override
        stdcell_source = "override"
    elif force_fetch_stdcell and require_stdcell:
        stdcell_v = fetch_pinned_stdcell(cache_dir=stdcell_cache_dir)
        stdcell_source = f"fetched:IHP-Open-PDK@{PINNED_IHP_PDK_REV[:12]}"
    else:
        stdcell_candidates: List[Path] = []
        for env_var in ("PDK_ROOT", "IHP_PDK_ROOT"):
            val = os.environ.get(env_var)
            if val:
                p = Path(val)
                stdcell_candidates.append(
                    p / "ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v"
                )
                stdcell_candidates.append(
                    p / "libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v"
                )
        stdcell_candidates.append(
            home / "pdks/pdk-root/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v"
        )
        stdcell_candidates.append(
            home / "pdks/ihp-sg13cmos5l/IHP-Open-PDK/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v"
        )
        stdcell_candidates.append(
            home / "pdks/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v"
        )
        klt = shutil.which("klt")
        if klt:
            res = subprocess.run(
                [klt, "pdk", "find", "ihp-sg13cmos5l"],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                kp = Path(res.stdout.strip().splitlines()[0])
                stdcell_candidates.append(
                    kp / "libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v"
                )

        stdcell_v = next((p for p in stdcell_candidates if p.is_file()), None)
        if stdcell_v is None and require_stdcell and allow_fetch_stdcell:
            stdcell_v = fetch_pinned_stdcell(cache_dir=stdcell_cache_dir)
            stdcell_source = f"fetched:IHP-Open-PDK@{PINNED_IHP_PDK_REV[:12]}"
        elif stdcell_v is None and require_stdcell:
            raise SpineVerificationError(
                "Could not locate IHP `sg13cmos5l_stdcell.v` "
                "(pass --pdk-stdcell, set PDK_ROOT, or allow --fetch-stdcell)."
            )
        elif stdcell_v is None:
            stdcell_source = "not_needed"

    return ToolPaths(
        lean=lean,
        yosys=yosys,
        yosys_abc=yosys_abc,
        z3=z3,
        ric3=ric3,
        stdcell_v=stdcell_v,
        stdcell_source=stdcell_source,
    )


def discover_default_gl_netlist(repo_root: Path = REPO_ROOT) -> Path:
    base = repo_root / "verification/records/librelane-gds-signoff-check"
    art_dir = base / "artifacts"
    rec_dir = base / "records"
    candidates = sorted(art_dir.glob("*/reference-asrouted.v"))
    if not candidates:
        raise SpineVerificationError(f"No `reference-asrouted.v` found under {art_dir}")
    live: List[Path] = []
    for cand in candidates:
        rec_id = cand.parent.name
        rec_md = rec_dir / f"{rec_id}.md"
        if rec_md.is_file():
            head = rec_md.read_text(encoding="utf-8", errors="replace")[:1200].lower()
            if "superseded" in head:
                continue
        live.append(cand)
    return (live[-1] if live else candidates[-1]).resolve()


def strip_lean_comments(source: str) -> str:
    """Remove Lean nested `/- ... -/` block comments and `-- ...` line comments."""
    out: List[str] = []
    i = 0
    n = len(source)
    depth = 0
    in_str = False
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if depth == 0 and not in_str and ch == "/" and nxt == "-":
            depth = 1
            i += 2
            continue
        if depth > 0:
            if ch == "/" and nxt == "-":
                depth += 1
                i += 2
                continue
            if ch == "-" and nxt == "/":
                depth -= 1
                i += 2
                continue
            if ch == "\n":
                out.append("\n")
            i += 1
            continue
        if ch == '"' and (i == 0 or source[i - 1] != "\\"):
            in_str = not in_str
            out.append(ch)
            i += 1
            continue
        if not in_str and ch == "-" and nxt == "-":
            while i < n and source[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def audit_lean_sources_and_extract_theorems(
    modules: Sequence[Tuple[str, Path]] = LEAN_MODULES,
) -> Dict[str, List[str]]:
    """Audit Lean files for forbidden `sorry`/`admit`/`axiom`/`constant` tokens and list public theorems."""
    theorems_by_mod: Dict[str, List[str]] = {}
    forbidden_patterns = (
        (re.compile(r"\bsorry\b"), "forbidden `sorry` token"),
        (re.compile(r"\bsorryAx\b"), "forbidden `sorryAx` reference"),
        (re.compile(r"\badmit\b"), "forbidden `admit` tactic"),
        (re.compile(r"^\s*(?:private\s+|protected\s+)?axiom\s+\S+", re.M), "custom `axiom` declaration"),
        (re.compile(r"^\s*(?:private\s+|protected\s+)?constant\s+\S+", re.M), "custom `constant` declaration"),
        (re.compile(r"^\s*import\s+Mathlib\b", re.M), "external `Mathlib` import"),
    )
    decl_re = re.compile(r"^\s*(?:@\[[^\]]+\]\s*)*(private\s+)?theorem\s+([A-Za-z0-9_']+)\b", re.M)
    ns_open_re = re.compile(r"^\s*namespace\s+([A-Za-z0-9_.]+)\s*$", re.M)

    for mod_name, path in modules:
        if not path.is_file():
            raise SpineVerificationError(f"Missing Lean module file: {path}")
        raw = path.read_text(encoding="utf-8")
        cleaned = strip_lean_comments(raw)
        for rx, reason in forbidden_patterns:
            m = rx.search(cleaned)
            if m:
                raise SpineVerificationError(f"{path.name}: {reason} near `{m.group(0).strip()}`")

        ns_matches = ns_open_re.findall(cleaned)
        ns_prefix = f"{ns_matches[0]}." if ns_matches else ""
        pub_theorems: List[str] = []
        for m in decl_re.finditer(cleaned):
            is_priv, thm_name = m.group(1), m.group(2)
            if not is_priv:
                pub_theorems.append(f"{ns_prefix}{thm_name}")
        if not pub_theorems:
            raise SpineVerificationError(f"{path.name}: no public `theorem` declarations found")
        theorems_by_mod[mod_name] = pub_theorems
    return theorems_by_mod


def verify_lean_spine(
    lean_bin: Path,
    modules: Sequence[Tuple[str, Path]] = LEAN_MODULES,
    run_exporter: bool = True,
) -> Dict[str, Any]:
    """Compile all Lean modules cold, run `#print axioms` audit, and export ROM + cycle tables."""
    t0 = time.perf_counter()
    theorems_by_mod = audit_lean_sources_and_extract_theorems(modules)
    all_theorems = [t for mod, _ in modules for t in theorems_by_mod[mod]]

    with tempfile.TemporaryDirectory(prefix="spine_lean_") as td:
        td_p = Path(td)
        lean_env = {**os.environ, "LEAN_PATH": str(td_p)}
        lean_root = Path(
            os.path.commonpath([str(p.resolve().parent) for _, p in modules])
        )

        def compile_one(mod_name: str, src_path: Path) -> float:
            mt0 = time.perf_counter()
            olean_out = (td_p / mod_name.replace(".", "/")).with_suffix(".olean")
            olean_out.parent.mkdir(parents=True, exist_ok=True)
            res = subprocess.run(
                [str(lean_bin), "-R", str(lean_root), "-o", str(olean_out), str(src_path.resolve())],
                cwd=str(lean_root),
                env=lean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                raise SpineVerificationError(
                    f"Lean compilation failed for {src_path.name}:\n{res.stdout}\n{res.stderr}"
                )
            if res.stdout.strip() or res.stderr.strip():
                out_msg = (res.stdout + "\n" + res.stderr).strip()
                if "warning:" in out_msg or "error:" in out_msg:
                    raise SpineVerificationError(
                        f"Lean warning/error in {src_path.name}:\n{out_msg}"
                    )
            return time.perf_counter() - mt0

        mod_map = dict(modules)
        deps = lean_module_dependencies(mod_map)

        module_times: Dict[str, float] = {}
        remaining = set(mod_map.keys())
        while remaining:
            ready = sorted(m for m in remaining if not (deps[m] & remaining))
            if not ready:
                raise SpineVerificationError(f"Cyclic Lean module imports among {sorted(remaining)}")
            with ThreadPoolExecutor(max_workers=min(8, len(ready))) as pool:
                futs = {pool.submit(compile_one, m, mod_map[m]): m for m in ready}
                for fut in as_completed(futs):
                    m = futs[fut]
                    module_times[m] = round(fut.result(), 3)
            remaining -= set(ready)

        olean_cache: Dict[str, bytes] = {
            m: (td_p / m.replace(".", "/")).with_suffix(".olean").read_bytes()
            for m, _ in modules
        }

        # Generate and compile `#print axioms` audit over every public theorem.
        imports = "\n".join(f"import {m}" for m, _ in modules)
        prints = "\n".join(f"#print axioms {thm}" for thm in all_theorems)
        audit_lean = td_p / "AxiomAudit.lean"
        audit_lean.write_text(f"{imports}\n\n{prints}\n", encoding="utf-8")

        ares = subprocess.run(
            [str(lean_bin), str(audit_lean)],
            env=lean_env,
            capture_output=True,
            text=True,
            check=False,
        )
        if ares.returncode != 0:
            raise SpineVerificationError(
                f"Lean `#print axioms` audit failed:\n{ares.stdout}\n{ares.stderr}"
            )

        axiom_usage: Dict[str, List[str]] = {}
        ax_re = re.compile(
            r"'([^']+)'\s+(?:(does not depend on any axioms)|depends on axioms:\s*\[([^\]]*)\])",
            flags=re.S,
        )
        for m in ax_re.finditer(ares.stdout):
            thm = m.group(1).strip()
            if m.group(2):
                axiom_usage[thm] = []
            else:
                axs = [a.strip() for a in (m.group(3) or "").split(",") if a.strip()]
                disallowed = [a for a in axs if a not in ALLOWED_KERNEL_AXIOMS]
                if disallowed:
                    raise SpineVerificationError(
                        f"Theorem `{thm}` depends on disallowed/custom axioms: {disallowed}"
                    )
                axiom_usage[thm] = axs

        missing_audits = sorted(set(all_theorems) - set(axiom_usage.keys()))
        if missing_audits:
            raise SpineVerificationError(
                f"Missing `#print axioms` results for theorems: {missing_audits[:5]}\nRaw output:\n{ares.stdout[:500]}"
            )

        rom256: List[int] = []
        lean_cycles: List[int] = []
        eth_tables: Dict[str, List[int]] = {}
        if run_exporter:
            runner = td_p / "ExportRunner.lean"
            runner.write_text(
                "import SpineProofs\ndef main : IO Unit := SpineProofs.exportSpineData\n",
                encoding="utf-8",
            )
            eres = subprocess.run(
                [str(lean_bin), "--run", str(runner)],
                env=lean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if eres.returncode != 0:
                raise SpineVerificationError(
                    f"Lean `exportSpineData` execution failed:\n{eres.stdout}\n{eres.stderr}"
                )
            cyc_rows: Dict[int, List[int]] = {}
            image_tags = {tag for tag, _ in LAYER9_HEX}
            for ln in eres.stdout.splitlines():
                ln = ln.strip()
                if ln.startswith("ROM256:"):
                    rom256 = [int(x, 16) for x in ln.split(":", 1)[1].split(",")]
                elif ln.partition(":")[0] in image_tags:
                    tag, vals = ln.split(":", 1)
                    eth_tables[tag] = [int(x, 16) for x in vals.split(",")]
                elif ln.startswith("CYC_ROW:"):
                    parts = ln.split(":")
                    hi = int(parts[1], 16)
                    cyc_rows[hi] = [int(x) for x in parts[2].split(",")]
            if len(rom256) != 256:
                raise SpineVerificationError(f"Expected 256 ROM words from Lean, got {len(rom256)}")
            if len(cyc_rows) != 256:
                raise SpineVerificationError(f"Expected 256 CYC_ROW lines from Lean, got {len(cyc_rows)}")
            for hi in range(256):
                row = cyc_rows.get(hi, [])
                if len(row) != 256:
                    raise SpineVerificationError(f"Row {hi:#04x} has {len(row)} entries (expected 256)")
                lean_cycles.extend(row)
            if len(lean_cycles) != 65536:
                raise SpineVerificationError(f"Expected 65,536 cycle entries, got {len(lean_cycles)}")
            if set(eth_tables) != image_tags:
                raise SpineVerificationError(f"Expected Layer 9 exports {sorted(image_tags)}, got {sorted(eth_tables)}")
            for tag in eth_tables:
                if len(eth_tables[tag]) != 256:
                    raise SpineVerificationError(f"Expected 256 {tag} words from Lean, got {len(eth_tables[tag])}")

    return {
        "theorem_count": len(all_theorems),
        "theorems_by_module": {k: len(v) for k, v in theorems_by_mod.items()},
        "module_compile_sec": module_times,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "rom256": rom256,
        "lean_cycles": lean_cycles,
        "eth10bt": eth_tables,
        "olean_cache": olean_cache,
    }


def _load_python_module(mod_name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise SpineVerificationError(f"Cannot import {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def parse_rtl_boot_rom_256(rtl_rom_path: Path) -> List[int]:
    txt = rtl_rom_path.read_text(encoding="utf-8")
    m_def = re.search(r"default:\s*word\s*=\s*16'h([0-9A-Fa-f]{4})\s*;", txt)
    if not m_def:
        raise SpineVerificationError(f"Missing default word in {rtl_rom_path}")
    default_word = int(m_def.group(1), 16)
    table = [default_word] * 256
    entries = re.findall(r"8'h([0-9A-Fa-f]{2}):\s*word\s*=\s*16'h([0-9A-Fa-f]{4})\s*;", txt)
    if not entries:
        raise SpineVerificationError(f"No ROM entries parsed in {rtl_rom_path}")
    for addr_hex, word_hex in entries:
        table[int(addr_hex, 16)] = int(word_hex, 16)
    return table


def verify_boot_rom_consistency(
    lean_rom256: Sequence[int],
    repo_root: Path = REPO_ROOT,
    rtl_rom_override: Optional[Path] = None,
) -> Dict[str, Any]:
    """Cross-check Lean 4 Boot ROM table against boot_rom.hex, protocol_boot_rom.v, and boot_rom.asm."""
    t0 = time.perf_counter()
    hex_path = repo_root / "firmware/build/boot/boot_rom.hex"
    asm_src_path = repo_root / "firmware/asm/boot/boot_rom.asm"
    rtl_rom_path = rtl_rom_override or (repo_root / "rtl/protocol_boot_rom.v")

    hex_words = [
        int(ln.strip(), 16)
        for ln in hex_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    padded_hex = hex_words + [0xF000] * (256 - len(hex_words))
    rtl_words = parse_rtl_boot_rom_256(rtl_rom_path)

    asm_mod = _load_python_module("_spine_asm_mod", repo_root / "firmware/tools/asm.py")
    prog = asm_mod.assemble_file(asm_src_path)
    if prog.words != hex_words:
        raise SpineVerificationError(
            "Re-assembling `firmware/asm/boot/boot_rom.asm` drifted from `boot_rom.hex`."
        )

    for addr in range(256):
        lw = lean_rom256[addr]
        hw = padded_hex[addr]
        rw = rtl_words[addr]
        if lw != hw or lw != rw:
            raise SpineVerificationError(
                f"Boot ROM mismatch at PC={addr:#04x}: Lean={lw:#06x}, hex={hw:#06x}, RTL={rw:#06x}"
            )

    return {
        "shipped_words": len(hex_words),
        "padded_words": 256,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }


def verify_eth10bt_hex_consistency(
    lean_eth: Dict[str, Sequence[int]],
    repo_root: Path = REPO_ROOT,
    hex_overrides: Optional[Dict[str, Path]] = None,
) -> Dict[str, Any]:
    """Cross-check Layer 9 Lean image tables against committed hex files and the generator."""
    t0 = time.perf_counter()
    overrides = hex_overrides or {}
    if not overrides:
        gen_script = repo_root / "formal/tools/gen_lean_eth10bt.py"
        img_lean = repo_root / "formal/lean/Layer9Eth10btImage.lean"
        if gen_script.is_file() and img_lean.is_file() and repo_root.resolve() == REPO_ROOT.resolve():
            gen_mod = _load_python_module("_spine_gen_lean_eth10bt", gen_script)
            if img_lean.read_text(encoding="utf-8") != gen_mod.module():
                raise SpineVerificationError(
                    "formal/lean/Layer9Eth10btImage.lean is stale relative to formal/tools/gen_lean_eth10bt.py"
                )
    result: Dict[str, Any] = {}
    for tag, hex_path in LAYER9_HEX:
        path = overrides.get(tag, repo_root / hex_path.relative_to(REPO_ROOT))
        hex_words = [int(ln.strip(), 16) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if len(hex_words) > 256:
            raise SpineVerificationError(f"{path.name} has {len(hex_words)} words; the image is 256 words")
        padded = hex_words + [0x0000] * (256 - len(hex_words))
        lean_words = lean_eth.get(tag, [])
        if len(lean_words) != 256:
            raise SpineVerificationError(f"Expected 256 Lean words for {tag}, got {len(lean_words)}")
        for addr in range(256):
            if lean_words[addr] != padded[addr]:
                raise SpineVerificationError(
                    f"{tag} mismatch at PC={addr:#04x}: Lean={lean_words[addr]:#06x}, hex={padded[addr]:#06x}"
                )
        result[tag] = {"shipped_words": len(hex_words), "padded_words": 256}
    result["elapsed_sec"] = round(time.perf_counter() - t0, 3)
    return result


def verify_cycle_table_and_reports(
    lean_cycles: Sequence[int],
    repo_root: Path = REPO_ROOT,
    inject_asm_drift: bool = False,
) -> Dict[str, Any]:
    """Exhaustively cross-check all 65,536 words across Lean 4, asm.py, isa.py, and all .cycles.txt."""
    t0 = time.perf_counter()
    if len(lean_cycles) != 65536:
        raise SpineVerificationError(f"Expected 65,536 Lean cycle entries, got {len(lean_cycles)}")

    asm_mod = _load_python_module("_spine_asm_cyc", repo_root / "firmware/tools/asm.py")
    isa_mod = _load_python_module("_spine_isa_cyc", repo_root / "verification/reference_models/isa.py")

    # Build asm.py's per-word cycle lookup directly from asm.CTL_BY_INDEX & asm.py rules,
    # and verify asm.assemble_text(..., allow_reserved=True) produces identical cycle counts
    # across all canonical instruction/control/wait encodings!
    ctl_by_index = dict(asm_mod.CTL_BY_INDEX)
    if inject_asm_drift:
        # Fault `asm_cycle_table_drift`: drift WCTL PM_DATA_LO (0x04) write cycles 2 -> 1.
        name, writable, readable, _wcyc, rcyc = ctl_by_index[0x04]
        ctl_by_index[0x04] = (name, writable, readable, 1, rcyc)

    def asm_word_cycles(w: int) -> int:
        op = (w >> 12) & 0xF
        rs = (w >> 8) & 0x3
        imm = w & 0xFF
        if op == 0xB:  # WAIT imm8
            return imm + 1
        if op == 0xA and rs == asm_mod.CTL_PORT_WRITE:  # WCTL
            entry = ctl_by_index.get(imm)
            if entry is None or not entry[1]:
                return 1
            return entry[3]
        if op == 0x9 and rs == asm_mod.CTL_PORT_READ:  # RCTL
            entry = ctl_by_index.get(imm)
            if entry is None or not entry[2]:
                return 1
            return entry[4]
        return 1

    # Also invoke asm_mod.assemble_text directly on canonical instructions for every
    # non-control opcode, all 256 WAIT immediates, all 256 WCTL indices, and all 256 RCTL indices.
    probe_chunks = [
        [
            "NOP",
            "LDI R0, 0x42",
            "MOV R1, R2",
            "ADD R0, R1",
            "SUB R2, R3",
            "AND R0, R3",
            "OR R1, R2",
            "XOR R3, R0",
            "SHF R0, LEFT",
            "SHF R1, RIGHT",
            "IN R0, UI_IN",
            "IN R1, UIO_IN",
            "OUT UO_OUT, R2",
            "OUT UIO_OUT, R3",
            "JMP 0x00",
            "BZ 0x00",
            "BNZ 0x00",
            "HALT",
        ],
        [f"WAIT {imm}" for imm in range(128)],
        [f"WAIT {imm}" for imm in range(128, 256)],
        [f"WCTL {k:#04x}, R0" for k in range(128)],
        [f"WCTL {k:#04x}, R0" for k in range(128, 256)],
        [f"RCTL R0, {k:#04x}" for k in range(128)],
        [f"RCTL R0, {k:#04x}" for k in range(128, 256)],
    ]
    for chunk in probe_chunks:
        p = asm_mod.assemble_text("\n".join(chunk) + "\n", allow_reserved=True)
        for ins in p.instructions:
            if not inject_asm_drift and ins.cycles != asm_word_cycles(ins.word):
                raise SpineVerificationError(
                    f"asm.assemble_text disagreed with asm_word_cycles on {ins.word:#06x}"
                )

    # Check all 65,536 16-bit instruction words across Lean 4, asm.py, and isa.py.
    ref_machine = isa_mod.Machine([0] * 256)
    by_code = isa_mod.BY_CODE
    decode_fn = isa_mod.decode

    for w in range(65536):
        lc = lean_cycles[w]
        ac = asm_word_cycles(w)
        ins = decode_fn(w)
        ic, _, _ = by_code[ins.op].effect(ref_machine, ins, 0, 0)
        if lc != ac or lc != ic:
            raise SpineVerificationError(
                f"Cycle-table mismatch at word {w:#06x}: Lean={lc}, asm.py={ac}, isa.py={ic}"
            )

    # Audit every committed `.cycles.txt` file under `firmware/build/`.
    build_dir = repo_root / "firmware/build"
    cycle_files = sorted(build_dir.rglob("*.cycles.txt"))
    if not cycle_files:
        raise SpineVerificationError(f"No `.cycles.txt` reports found under {build_dir}")

    addr_re = re.compile(r"^ADDR\s+0x([0-9A-Fa-f]{2})\s+WORD\s+0x([0-9A-Fa-f]{4})\s+.*\bcycles=(\d+)\s*$")
    sec_re = re.compile(
        r"^CYCLES\s+name=(\S+)\s+start=(\d+)\s+end=(\d+)\s+cycles=(\d+)\s+branches=(true|false)\s*$"
    )

    total_report_words = 0
    total_data_rows = 0
    total_report_sections = 0
    for cpath in cycle_files:
        lines = cpath.read_text(encoding="utf-8").splitlines()
        src_line = next((ln for ln in lines if ln.startswith("source: ")), None)
        words_line = next((ln for ln in lines if ln.startswith("WORDS ")), None)
        tot_line = next((ln for ln in lines if ln.startswith("TOTAL-CYCLES ")), None)
        if not (src_line and words_line and tot_line):
            raise SpineVerificationError(f"Malformed header in {cpath}")

        src_rel = src_line.split("source: ", 1)[1].strip()
        src_file = repo_root / src_rel
        assembled = asm_mod.assemble_file(src_file)
        drift = asm_mod.check_against(assembled, cpath.parent)
        if drift:
            raise SpineVerificationError(f"Committed cycle/hex drift for {cpath}: {drift}")

        declared_words = int(words_line.split()[1])
        declared_total = int(tot_line.split()[1])
        word_cycles: Dict[int, int] = {}
        sections: List[Tuple[str, int, int, int]] = []

        for ln in lines:
            ma = addr_re.match(ln)
            if ma:
                addr = int(ma.group(1), 16)
                word = int(ma.group(2), 16)
                cyc = int(ma.group(3))
                # check_against above ties every row to its source mnemonic.
                # The assembler lists literal .word data with one accounting
                # cycle regardless of the opcode that its bits resemble.
                if assembled.instructions[addr].mnemonic == ".word":
                    if cyc != 1:
                        raise SpineVerificationError(f"{cpath.name} addr {addr:#04x}: .word requires cycles=1")
                    total_data_rows += 1
                elif cyc != lean_cycles[word]:
                    raise SpineVerificationError(
                        f"{cpath.name} addr {addr:#04x} word {word:#06x}: report cycles={cyc} != Lean={lean_cycles[word]}"
                    )
                word_cycles[addr] = cyc
                continue
            ms = sec_re.match(ln)
            if ms:
                sections.append(
                    (ms.group(1), int(ms.group(2)), int(ms.group(3)), int(ms.group(4)))
                )

        if len(word_cycles) != declared_words:
            raise SpineVerificationError(
                f"{cpath.name}: WORDS={declared_words} != {len(word_cycles)} ADDR rows"
            )
        if sum(word_cycles.values()) != declared_total:
            raise SpineVerificationError(
                f"{cpath.name}: TOTAL-CYCLES={declared_total} != sum={sum(word_cycles.values())}"
            )
        for sname, s_start, s_end, s_cyc in sections:
            expected_sec = sum(word_cycles[a] for a in range(s_start, s_end + 1))
            if expected_sec != s_cyc:
                raise SpineVerificationError(
                    f"{cpath.name} section `{sname}` [{s_start}..{s_end}]: cycles={s_cyc} != Lean sum={expected_sec}"
                )
        total_report_words += len(word_cycles)
        total_report_sections += len(sections)

    return {
        "words_verified": 65536,
        "reports_verified": len(cycle_files),
        "report_instruction_rows": total_report_words - total_data_rows,
        "report_data_rows": total_data_rows,
        "report_cycle_sections": total_report_sections,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }


def _rtl_sources_for_top(
    top: str,
    repo_root: Path = REPO_ROOT,
    file_overrides: Optional[Dict[str, Path]] = None,
) -> List[Path]:
    overrides = file_overrides or {}

    def resolve_rel(rel: str) -> Path:
        return overrides.get(rel, repo_root / rel)

    if top == "protocol_core":
        return [resolve_rel("rtl/protocol_core.v")]
    if top == "protocol_program_memory":
        return [
            resolve_rel("rtl/protocol_program_memory.v"),
            resolve_rel("flow/blackbox-RM_IHPSG13_1P_1024x16_c2_bm_bist.v"),
        ]
    if top == "protocol_boot_rom":
        return [resolve_rel("rtl/protocol_boot_rom.v")]
    if top == "tt_um_2amlogic_protocol_emulator":
        srcs = [
            resolve_rel("src/tt_um_2amlogic_protocol_emulator.v"),
            resolve_rel("rtl/protocol_core.v"),
            resolve_rel("rtl/protocol_program_memory.v"),
            resolve_rel("rtl/protocol_boot_rom.v"),
            resolve_rel("flow/blackbox-RM_IHPSG13_1P_1024x16_c2_bm_bist.v"),
        ]
        if (repo_root / "rtl/protocol_engine_shim.v").is_file() or "rtl/protocol_engine_shim.v" in overrides:
            srcs.insert(2, resolve_rel("rtl/protocol_engine_shim.v"))
        if (repo_root / "rtl/protocol_extension.v").is_file() or "rtl/protocol_extension.v" in overrides:
            srcs.insert(3, resolve_rel("rtl/protocol_extension.v"))
        if (repo_root / "art/tt_2am_owl_emblem.v").is_file() or "art/tt_2am_owl_emblem.v" in overrides:
            srcs.append(resolve_rel("art/tt_2am_owl_emblem.v"))
        return srcs
    raise ValueError(f"Unknown RTL top: {top}")


def build_yosys_smt2_model(
    yosys_bin: Path,
    top: str,
    sources: Sequence[Path],
    work_dir: Path,
) -> str:
    out_smt = work_dir / f"model_{top}.smt2"
    read_cmd = " ".join(str(p) for p in sources)
    # Note: Do NOT run `opt_clean` before `write_smt2 -wires` so architectural write-only
    # registers such as `flag_c` preserve their named SMT wire accessors.
    ys_script = (
        f"read_verilog {read_cmd}; "
        f"hierarchy -check -top {top}; "
        f"delete t:tt_2am_owl_emblem; "
        f"proc; flatten; "
        f"cutpoint t:RM_IHPSG13_1P_1024x16_c2_bm_bist; "
        f"memory_map; async2sync; dffunmap; "
        f"write_smt2 -wires {out_smt}"
    )
    res = subprocess.run(
        [str(yosys_bin), "-q", "-p", ys_script],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0 or not out_smt.is_file():
        raise SpineVerificationError(
            f"Yosys `write_smt2` failed for `{top}`:\n{res.stdout}\n{res.stderr}"
        )
    return out_smt.read_text(encoding="utf-8")


def run_z3_smt_suite(
    z3_bin: Path,
    suite_name: str,
    model_texts: Sequence[str],
    smt_dir: Path = SMT_DIR,
) -> Tuple[List[str], float]:
    t0 = time.perf_counter()
    suite_path = smt_dir / f"{suite_name}.smt2"
    query_txt = suite_path.read_text(encoding="utf-8")
    check_names = re.findall(r"^;\s*CHECK:\s*(\S+)", query_txt, flags=re.M)
    if not check_names:
        raise SpineVerificationError(f"No `; CHECK:` annotations found in {suite_path}")

    combined = "(set-logic ALL)\n" + "\n".join(model_texts) + "\n" + query_txt
    res = subprocess.run(
        [str(z3_bin), "-in", "-smt2"],
        input=combined,
        capture_output=True,
        text=True,
        check=False,
    )
    results = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    if res.returncode != 0 or len(results) != len(check_names):
        raise SpineVerificationError(
            f"Z3 failed on `{suite_name}` (rc={res.returncode}, expected {len(check_names)} results, "
            f"got {results}):\n{res.stderr}"
        )
    failed = [name for name, verdict in zip(check_names, results) if verdict != "unsat"]
    if failed:
        raise SpineVerificationError(
            f"SMT suite `{suite_name}` counterexample (`sat`) on checks: {failed}"
        )
    return check_names, time.perf_counter() - t0


def verify_all_rtl_smt_suites(
    tools: ToolPaths,
    repo_root: Path = REPO_ROOT,
    file_overrides: Optional[Dict[str, Path]] = None,
    only_suites: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    selected = [s for s in SMT_SUITES if only_suites is None or s[0] in only_suites]
    needed_tops = sorted({top for _, tops in selected for top in tops})

    with tempfile.TemporaryDirectory(prefix="spine_smt_") as td:
        td_p = Path(td)
        models: Dict[str, str] = {}
        for top in needed_tops:
            srcs = _rtl_sources_for_top(top, repo_root=repo_root, file_overrides=file_overrides)
            models[top] = build_yosys_smt2_model(tools.yosys, top, srcs, td_p)

        suite_details: Dict[str, Any] = {}
        total_checks = 0
        for sname, tops in selected:
            checks, dt = run_z3_smt_suite(
                tools.z3,
                sname,
                [models[t] for t in tops],
                smt_dir=repo_root / "formal/smt",
            )
            suite_details[sname] = {
                "checks": len(checks),
                "check_names": checks,
                "elapsed_sec": round(dt, 3),
            }
            total_checks += len(checks)

    return {
        "suites_verified": len(selected),
        "total_checks": total_checks,
        "suites": suite_details,
        "models_cache": models,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }


def preprocess_ihp_stdcell_verilog(stdcell_path: Path) -> str:
    raw = stdcell_path.read_text(encoding="utf-8", errors="replace")

    def fix_module(m: re.Match[str]) -> str:
        body = m.group(0)
        delayed = sorted(set(re.findall(r"\bdelayed_([A-Za-z0-9_]+)\b", body)))
        assigns = "\n".join(f"    assign delayed_{p} = {p};" for p in delayed)
        body = re.sub(r"\bspecify\b.*?\bendspecify\b", assigns, body, flags=re.S)
        idx = 0

        def name_udp(um: re.Match[str]) -> str:
            nonlocal idx
            idx += 1
            return f"{um.group(1)} u_udp_{idx} ("

        return re.sub(r"\b(ihp_[A-Za-z0-9_]+)\s*\(", name_udp, body)

    fixed = re.sub(r"\bmodule\b.*?\bendmodule\b", fix_module, raw, flags=re.S)
    cleaned = re.sub(
        r"\bbuf\s*\(\s*([A-Za-z0-9_]+)\s*,\s*([^)]+)\s*\)\s*;",
        r"assign \1 = \2;",
        fixed,
    )
    return IHP_UDP_SYNTH_VERILOG + "\n" + cleaned


def _sram_bank_index(cell_name: str, total_srams: int) -> int:
    if "u_eng1_pm" in cell_name:
        return 1
    if "u_eng2_pm" in cell_name:
        return 2
    if "u_eng3_pm" in cell_name:
        return 3
    if "u_ext.u_sram_b" in cell_name:
        return 5
    if "u_ext." in cell_name:
        return 4
    if "u_prog_mem" in cell_name or total_srams == 1:
        return 0
    raise SpineVerificationError(f"Unrecognized SRAM macro instance name `{cell_name}`")


def _promote_sram_boundary_and_check_clocks(
    json_in: Path, json_out: Path, expected_srams: int
) -> int:
    data = json.loads(json_in.read_text(encoding="utf-8"))
    mod = data["modules"]["tt_um_2amlogic_protocol_emulator"]
    clk_bits = mod["ports"]["clk"]["bits"]

    # Strip passive portless silicon artwork blackboxes if present.
    owl_cells = [k for k, v in mod["cells"].items() if v["type"] == "tt_2am_owl_emblem"]
    for oc in owl_cells:
        mod["cells"].pop(oc, None)
    data["modules"].pop("tt_2am_owl_emblem", None)

    bad_clks = [
        (cname, c["type"])
        for cname, c in mod["cells"].items()
        if "CLK" in c.get("connections", {}) and c["connections"]["CLK"] != clk_bits
    ]
    if bad_clks:
        raise SpineVerificationError(f"Uncollapsed CTS clock nets in {json_in.name}: {bad_clks[:5]}")

    sram_cells = [
        k for k, v in mod["cells"].items() if v["type"] == "RM_IHPSG13_1P_1024x16_c2_bm_bist"
    ]
    if len(sram_cells) != expected_srams:
        raise SpineVerificationError(
            f"Expected {expected_srams} SRAM macro cell(s) in {json_in.name}, found {len(sram_cells)}"
        )

    seen_banks: set[int] = set()
    for sname in sorted(sram_cells):
        bank = _sram_bank_index(sname, expected_srams)
        if bank in seen_banks:
            raise SpineVerificationError(f"Duplicate SRAM bank {bank} in {json_in.name} (`{sname}`)")
        seen_banks.add(bank)
        cell = mod["cells"].pop(sname)
        for port_name, bits in sorted(cell["connections"].items()):
            if port_name == "A_CLK":
                if bits != clk_bits:
                    raise SpineVerificationError(
                        f"SRAM bank {bank} A_CLK did not collapse to top-level `clk`"
                    )
                continue
            pdir = cell["port_directions"][port_name]
            wname = f"sram{bank}_{port_name}"
            mod["ports"][wname] = {
                "direction": "input" if pdir == "output" else "output",
                "bits": bits,
            }
            mod["netnames"][wname] = {"hide_name": 0, "bits": bits, "attributes": {}}

    if seen_banks != set(range(expected_srams)):
        raise SpineVerificationError(
            f"SRAM banks {sorted(seen_banks)} do not cover 0..{expected_srams - 1}"
        )
    data["modules"].pop("RM_IHPSG13_1P_1024x16_c2_bm_bist", None)
    json_out.write_text(json.dumps(data), encoding="utf-8")
    return len(mod["cells"])


def _count_expected_rtl_srams(repo_root: Path) -> int:
    top_txt = (repo_root / "src/tt_um_2amlogic_protocol_emulator.v").read_text(encoding="utf-8")
    pm_cnt = len(re.findall(r"\bprotocol_program_memory\s+\w+\s*\(", top_txt))
    ext_cnt = 0
    if re.search(r"\bprotocol_extension\s+\w+\s*\(", top_txt):
        ext_txt = (repo_root / "rtl/protocol_extension.v").read_text(encoding="utf-8")
        ext_cnt = len(re.findall(r"\bRM_IHPSG13_1P_1024x16_c2_bm_bist\s+\w+\s*\(", ext_txt))
    return max(1, pm_cnt + ext_cnt)


def _discover_ihp_typ_liberty(stdcell_v: Path) -> Path:
    lib_dir = stdcell_v.parent.parent / "lib"
    cands = sorted(lib_dir.glob("*typ_1p20V_25C.lib")) or sorted(lib_dir.glob("*typ*.lib"))
    if not cands:
        raise SpineVerificationError(f"Could not locate IHP typical Liberty (.lib) under {lib_dir}")
    return cands[0]


def inject_gl_netlist_bit_flip(gl_text: str) -> str:
    """Insert an `sg13cmos5l_inv_1` standard-cell inversion on `uo_out[0]` in a gate-level netlist."""
    port_pat = re.compile(r"(\.(?:Y|X)\s*\(\s*)(uo_out\s*\[\s*0\s*\])(\s*\))")
    m = port_pat.search(gl_text)
    if not m:
        raise SpineVerificationError("Could not locate `uo_out[0]` cell output port in GL netlist")
    mutated = gl_text[: m.start()] + f"{m.group(1)}__gl_mut_uo0{m.group(3)}" + gl_text[m.end() :]
    end_idx = mutated.rfind("endmodule")
    if end_idx < 0:
        raise SpineVerificationError("Malformed GL netlist: missing `endmodule`")
    patch = (
        "  wire __gl_mut_uo0;\n"
        "  sg13cmos5l_inv_1 __u_gl_mut_inv (.A(__gl_mut_uo0), .Y(uo_out[0]));\n"
    )
    return mutated[:end_idx] + patch + mutated[end_idx:]


def verify_gate_level_equiv(
    tools: ToolPaths,
    gl_netlist: Path,
    repo_root: Path = REPO_ROOT,
    inject_gl_flip: bool = False,
    cached_artifacts: Optional[Dict[str, Any]] = None,
    allow_auto_synth: bool = True,
) -> Dict[str, Any]:
    """Prove unbounded sequential RTL-vs-gate-level equivalence via Yosys + ABC `dsec`."""
    t0 = time.perf_counter()
    if not gl_netlist.is_file():
        raise SpineVerificationError(f"Gate-level netlist does not exist: {gl_netlist}")

    expected_srams = _count_expected_rtl_srams(repo_root)
    want_assertions = 3 + 11 * expected_srams
    want_output_bits = 24 + 93 * expected_srams

    rtl_rel_list = [
        "src/tt_um_2amlogic_protocol_emulator.v",
        "rtl/protocol_core.v",
        "rtl/protocol_program_memory.v",
        "rtl/protocol_boot_rom.v",
    ]
    if (repo_root / "rtl/protocol_engine_shim.v").is_file():
        rtl_rel_list.insert(2, "rtl/protocol_engine_shim.v")
    if (repo_root / "rtl/protocol_extension.v").is_file():
        rtl_rel_list.insert(3, "rtl/protocol_extension.v")
    rtl_files = " ".join(str(repo_root / r) for r in rtl_rel_list)

    bb_list = [repo_root / "flow/blackbox-RM_IHPSG13_1P_1024x16_c2_bm_bist.v"]
    if (repo_root / "art/tt_2am_owl_emblem.v").is_file():
        bb_list.append(repo_root / "art/tt_2am_owl_emblem.v")
    bb_files = " ".join(str(p) for p in bb_list)

    with tempfile.TemporaryDirectory(prefix="spine_gl_") as td:
        td_p = Path(td)
        lib_v = td_p / "stdcell_synth.v"
        if cached_artifacts and "stdcell_synth" in cached_artifacts:
            stdcell_synth = cached_artifacts["stdcell_synth"]
        else:
            if tools.stdcell_v is None:
                raise SpineVerificationError(
                    "Gate-level equivalence requires `sg13cmos5l_stdcell.v`."
                )
            stdcell_synth = preprocess_ihp_stdcell_verilog(tools.stdcell_v)
        lib_v.write_text(stdcell_synth, encoding="utf-8")

        wrap_v = td_p / "gl_dsec_wrap.v"
        wrap_v.write_text(build_gl_dsec_wrapper_verilog(expected_srams), encoding="utf-8")
        gold_aig = td_p / "gold.aig"
        gate_aig = td_p / "gate.aig"
        gate_cut = td_p / "gate_cut.json"

        def build_gold_aig() -> bytes:
            if cached_artifacts and "gold_aig_bytes" in cached_artifacts:
                raw_b: bytes = cached_artifacts["gold_aig_bytes"]
                gold_aig.write_bytes(raw_b)
                return raw_b
            gold_j = td_p / "gold.json"
            gold_cut = td_p / "gold_cut.json"
            g_prep = (
                f"read_verilog {lib_v}; "
                f"read_verilog {bb_files}; "
                f"read_verilog {rtl_files}; "
                f"hierarchy -top tt_um_2amlogic_protocol_emulator; "
                f"proc; flatten; memory_map; techmap; opt -full; "
                f"async2sync; zinit -all; dffunmap; opt_clean; "
                f"write_json {gold_j}"
            )
            gres = subprocess.run(
                [str(tools.yosys), "-q", "-p", g_prep],
                capture_output=True,
                text=True,
                check=False,
            )
            if gres.returncode != 0 or not gold_j.is_file():
                raise SpineVerificationError(f"Yosys RTL gold elaboration failed:\n{gres.stderr}")
            _promote_sram_boundary_and_check_clocks(gold_j, gold_cut, expected_srams)
            g_aig_cmd = (
                f"read_json {gold_cut}; read_verilog {wrap_v}; "
                f"hierarchy -top gl_dsec_wrap; "
                f"proc; flatten; opt_expr; opt_merge; opt_dff; "
                f"async2sync; zinit -all; dffunmap; opt_clean; "
                f"setundef -zero -undriven; techmap; opt_clean; aigmap; opt_clean; "
                f"write_aiger -zinit {gold_aig}"
            )
            ga_res = subprocess.run(
                [str(tools.yosys), "-q", "-p", g_aig_cmd],
                capture_output=True,
                text=True,
                check=False,
            )
            if ga_res.returncode != 0 or not gold_aig.is_file():
                raise SpineVerificationError(f"Yosys gold AIGER export failed:\n{ga_res.stderr}")
            return gold_aig.read_bytes()

        def build_gate_aig() -> Tuple[str, str]:
            if cached_artifacts and "gl_source_text" in cached_artifacts:
                src_txt: str = cached_artifacts["gl_source_text"]
                lbl: str = cached_artifacts["gl_label"]
            else:
                raw_cand = gl_netlist.read_text(encoding="utf-8")
                cand_srams = len(re.findall(r"\bRM_IHPSG13_1P_1024x16_c2_bm_bist\b", raw_cand))
                if cand_srams == expected_srams:
                    src_txt = raw_cand
                    lbl = str(
                        gl_netlist.relative_to(repo_root)
                        if gl_netlist.is_relative_to(repo_root)
                        else gl_netlist
                    )
                elif allow_auto_synth and cand_srams < expected_srams:
                    # Pre-PnR multi-engine fallback: synthesize a fresh technology-mapped
                    # IHP sg13cmos5l_stdcell gate-level netlist with `-D__librelane__`.
                    typ_lib = _discover_ihp_typ_liberty(tools.stdcell_v)
                    synth_gl = td_p / "auto_synth_ihp_gl.v"
                    synth_script = (
                        f"read_liberty -lib {typ_lib}; "
                        f"read_verilog {bb_files}; "
                        f"read_verilog -D__librelane__ {rtl_files}; "
                        f"synth -top tt_um_2amlogic_protocol_emulator -flatten; "
                        f"dfflibmap -liberty {typ_lib}; "
                        f"abc -liberty {typ_lib}; "
                        f"opt_clean -purge; "
                        f"write_verilog -noattr {synth_gl}"
                    )
                    sres = subprocess.run(
                        [str(tools.yosys), "-q", "-p", synth_script],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if sres.returncode != 0 or not synth_gl.is_file():
                        raise SpineVerificationError(
                            f"Yosys IHP sg13cmos5l gate-level synthesis failed:\n{sres.stderr}"
                        )
                    src_txt = synth_gl.read_text(encoding="utf-8")
                    lbl = f"yosys-ihp-sg13cmos5l-synth (-D__librelane__, {expected_srams}x SRAM)"
                else:
                    raise SpineVerificationError(
                        f"GL netlist {gl_netlist} has {cand_srams} SRAM macro(s), expected {expected_srams}"
                    )

            gl_to_read = td_p / "active_gl.v"
            if inject_gl_flip:
                gl_to_read.write_text(inject_gl_netlist_bit_flip(src_txt), encoding="utf-8")
            else:
                gl_to_read.write_text(src_txt, encoding="utf-8")

            gate_j = td_p / "gate.json"
            gt_prep = (
                f"read_verilog {lib_v}; "
                f"read_verilog {bb_files}; "
                f"read_verilog {gl_to_read}; "
                f"hierarchy -top tt_um_2amlogic_protocol_emulator; "
                f"proc; flatten; techmap; opt -full; "
                f"async2sync; zinit -all; dffunmap; opt_clean; "
                f"write_json {gate_j}"
            )
            pres = subprocess.run(
                [str(tools.yosys), "-q", "-p", gt_prep],
                capture_output=True,
                text=True,
                check=False,
            )
            if pres.returncode != 0 or not gate_j.is_file():
                raise SpineVerificationError(f"Yosys GL elaboration failed:\n{pres.stderr}")
            _promote_sram_boundary_and_check_clocks(gate_j, gate_cut, expected_srams)
            export_gate_aig(gate_cut, gate_aig)
            return src_txt, lbl

        def export_gate_aig(cut: Path, aig: Path) -> None:
            gt_aig_cmd = (
                f"read_json {cut}; read_verilog {wrap_v}; "
                f"hierarchy -top gl_dsec_wrap; "
                f"proc; flatten; opt_expr; opt_merge; opt_dff; "
                f"async2sync; zinit -all; dffunmap; opt_clean; "
                f"setundef -zero -undriven; techmap; opt_clean; aigmap; opt_clean; "
                f"write_aiger -zinit {aig}"
            )
            gta_res = subprocess.run(
                [str(tools.yosys), "-q", "-p", gt_aig_cmd],
                capture_output=True,
                text=True,
                check=False,
            )
            if gta_res.returncode != 0 or not aig.is_file():
                raise SpineVerificationError(f"Yosys GL AIGER export failed:\n{gta_res.stderr}")

        with ThreadPoolExecutor(max_workers=2) as sub_pool:
            fut_gold = sub_pool.submit(build_gold_aig)
            fut_gate = sub_pool.submit(build_gate_aig)
            gold_aig_bytes = fut_gold.result()
            gl_source_text, gl_label = fut_gate.result()

        # Count the outputs ABC will compare instead of trusting the formula: a
        # port that is too narrow in the wrapper drops bits from both models.
        for label, aig_bytes in (("RTL", gold_aig_bytes), ("netlist", gate_aig.read_bytes())):
            found = aiger_output_count(aig_bytes)
            if found != want_output_bits:
                raise SpineVerificationError(
                    f"{label} model has {found} output bits, expected {want_output_bits}"
                )

        abc_res = subprocess.run(
            [str(tools.yosys_abc), "-c", f"dsec -F 1 -r -m {gold_aig} {gate_aig}"],
            capture_output=True,
            text=True,
            check=False,
        )
        out = abc_res.stdout + "\n" + abc_res.stderr
        if "NOT EQUIVALENT" in out:
            raise SpineVerificationError(
                f"Gate-level sequential equivalence failed (`dsec` counterexample found vs {gl_label})"
            )
        if abc_res.returncode != 0 or "Networks are equivalent." not in out:
            raise SpineVerificationError(
                f"Unexpected `yosys-abc dsec` result for {gl_label}:\n{out.strip()}"
            )

        # Page-select controls: aliasing pages must be caught, in a program memory
        # and in the shared buffer (about a minute each). The count above covers the rest.
        def address_control(port_bit: Tuple[str, int]) -> str:
            port, bit = port_bit
            bad_cut = td_p / f"bad_{port}_{bit}.json"
            bad_aig = td_p / f"bad_{port}_{bit}.aig"
            tie_sram_address_bit_low(gate_cut, bad_cut, port, bit)
            export_gate_aig(bad_cut, bad_aig)
            res = subprocess.run(
                [str(tools.yosys_abc), "-c", f"dsec -F 1 -r -m {gold_aig} {bad_aig}"],
                capture_output=True,
                text=True,
                check=False,
            )
            if "NOT EQUIVALENT" not in res.stdout + res.stderr:
                raise SpineVerificationError(f"Address control survived: {port}[{bit}] tied low")
            return f"{port}[{bit}]"

        with ThreadPoolExecutor(max_workers=2) as ctl_pool:
            address_controls = list(
                ctl_pool.map(
                    address_control,
                    [(f"sram{k}_A_ADDR", 9) for k in sorted({0, expected_srams - 1})],
                )
            )

    return {
        "gl_netlist": gl_label,
        "sram_macros_verified": expected_srams,
        "output_bits_verified": want_output_bits,
        "address_controls_caught": address_controls,
        "assertions_proved": want_assertions,
        "assertions_total": want_assertions,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "_cache": {
            "stdcell_synth": stdcell_synth,
            "gold_aig_bytes": gold_aig_bytes,
            "gl_source_text": gl_source_text,
            "gl_label": gl_label,
        },
    }


def verify_second_engine_and_serial_load(
    tools: ToolPaths,
    repo_root: Path = REPO_ROOT,
) -> Dict[str, Any]:
    """Run #529 / PR #579 independent second-engine (rIC3 + ABC PDR) and 16,385-edge serial-load proofs."""
    t0 = time.perf_counter()
    pdr_re = re.compile(
        r"Properties:\s*All\s*=\s*(\d+)\.\s*Proved\s*=\s*(\d+)\.\s*Disproved\s*=\s*(\d+)\.\s*Undecided\s*=\s*(\d+)\."
    )

    def check_abc_pdr(aig: Path, want: int, label: str) -> None:
        res = subprocess.run(
            [str(tools.yosys_abc), "-c", f"read_aiger {aig}; scorr; pdr -a"],
            capture_output=True,
            text=True,
            check=False,
        )
        out = res.stdout + "\n" + res.stderr
        m = pdr_re.search(out)
        if not m or tuple(int(m.group(i)) for i in range(1, 5)) != (want, want, 0, 0):
            raise SpineVerificationError(f"ABC PDR failed on {label}:\n{out[-600:]}")

    with tempfile.TemporaryDirectory(prefix="spine_529_") as td:
        td_p = Path(td)

        def leg_core_second_engine() -> float:
            lt0 = time.perf_counter()
            core_aig = td_p / "core529.aig"
            core_btor = td_p / "core529.btor2"
            ys = (
                f"read_verilog -formal -sv {repo_root / 'rtl/protocol_core.v'}; "
                f"read_verilog -formal -sv -nomem2reg -D REAL_CORE "
                f"{repo_root / 'verification/formal/no_data_dependent_latency.sv'} "
                f"{repo_root / 'verification/formal/formal_top.v'}; "
                f"hierarchy -top formal_top; proc; flatten; "
                f"opt_expr; opt_merge; opt_muxtree; opt_reduce; opt_merge; opt_dff; opt_clean; "
                f"async2sync; dffunmap; chformal -remove -cover; setundef -anyseq; opt_clean; "
                f"write_btor {core_btor}; "
                f"techmap; opt_clean; aigmap; opt_clean; write_aiger -zinit {core_aig}"
            )
            r = subprocess.run([str(tools.yosys), "-q", "-p", ys], capture_output=True, text=True)
            if r.returncode != 0:
                raise SpineVerificationError(f"Yosys core529 export failed:\n{r.stderr}")
            check_abc_pdr(core_aig, 8, "formal_top no_data_dependent_latency (8 assertions)")
            if tools.ric3 is not None:
                rr = subprocess.run(
                    [str(tools.ric3), "check", "--ui", "false", str(core_btor), "ic3"],
                    capture_output=True,
                    text=True,
                )
                rout = rr.stdout + "\n" + rr.stderr
                if rr.returncode != 0 or not re.search(r"^UNSAT(\(p\d+\))?$", rout, flags=re.M):
                    raise SpineVerificationError(f"rIC3 BTOR2 IC3 failed on formal_top:\n{rout[-600:]}")
            return round(time.perf_counter() - lt0, 3)

        def leg_serial_load_seq_and_int() -> float:
            lt0 = time.perf_counter()
            seq_aig = td_p / "load_seq.aig"
            int_aig = td_p / "load_int.aig"
            ys_seq = (
                f"read_verilog -formal -sv {repo_root / 'rtl/protocol_program_memory.v'} "
                f"{repo_root / 'verification/formal/serial_load_latency.sv'} "
                f"{repo_root / 'verification/formal/formal_top_load.v'}; "
                f"hierarchy -top formal_top_load_seq; proc; flatten; "
                f"opt_expr; opt_merge; opt_muxtree; opt_reduce; opt_merge; opt_dff; opt_clean; "
                f"async2sync; dffunmap; setundef -anyseq; chformal -remove -cover; "
                f"techmap; opt_clean; aigmap; opt_clean; write_aiger -zinit {seq_aig}"
            )
            ys_int = (
                f"read_verilog -formal -sv {repo_root / 'rtl/protocol_core.v'} "
                f"{repo_root / 'rtl/protocol_program_memory.v'}; "
                f"select -assert-count 1 protocol_core/w:executing; expose protocol_core/w:executing; "
                f"read_verilog -formal -sv -nomem2reg -D INTEGRATED_LOAD "
                f"{repo_root / 'verification/formal/no_data_dependent_latency.sv'} "
                f"{repo_root / 'verification/formal/serial_load_latency.sv'} "
                f"{repo_root / 'verification/formal/formal_top_load.v'}; "
                f"hierarchy -top formal_top_load; proc; flatten; "
                f"opt_expr; opt_merge; opt_muxtree; opt_reduce; opt_merge; opt_dff; opt_clean; "
                f"async2sync; dffunmap; setundef -anyseq; chformal -remove -cover; "
                f"techmap; opt_clean; aigmap; opt_clean; write_aiger -zinit {int_aig}"
            )
            for ys_cmd, lbl in ((ys_seq, "formal_top_load_seq"), (ys_int, "formal_top_load")):
                r = subprocess.run([str(tools.yosys), "-q", "-p", ys_cmd], capture_output=True, text=True)
                if r.returncode != 0:
                    raise SpineVerificationError(f"Yosys {lbl} export failed:\n{r.stderr}")
            check_abc_pdr(seq_aig, 5, "formal_top_load_seq (5 assertions)")
            check_abc_pdr(int_aig, 14, "formal_top_load integrated (14 assertions)")
            if tools.ric3 is not None:
                rr = subprocess.run(
                    [str(tools.ric3), "check", "--ui", "false", str(seq_aig), "multi-prop", "--no-parallel"],
                    capture_output=True,
                    text=True,
                )
                rout = rr.stdout + "\n" + rr.stderr
                unsats = re.findall(r"^UNSAT(\(p\d+\))?$", rout, flags=re.M)
                if rr.returncode != 0 or len(unsats) != 5:
                    raise SpineVerificationError(
                        f"rIC3 multi-prop failed on formal_top_load_seq (expected 5 UNSAT, got {len(unsats)})"
                    )
            return round(time.perf_counter() - lt0, 3)

        def leg_full_16385_edge_replay() -> float:
            lt0 = time.perf_counter()
            ys_sim = (
                f"read_verilog -formal -sv {repo_root / 'rtl/protocol_program_memory.v'} "
                f"{repo_root / 'verification/formal/serial_load_latency.sv'} "
                f"{repo_root / 'verification/formal/formal_top_load.v'}; "
                f"prep -top formal_top_load_seq -flatten; "
                f"cd formal_top_load_seq; "
                f"delete -input w:mode_pin w:serial_in; "
                f"connect -set mode_pin 1; connect -set serial_in 1; "
                f"chformal -cover -remove; async2sync; chformal -lower; "
                f"sim -q -clock clk -n 16404 -assert"
            )
            r = subprocess.run([str(tools.yosys), "-Q", "-T", "-q", "-p", ys_sim], capture_output=True, text=True)
            if r.returncode != 0:
                raise SpineVerificationError(
                    f"16,385-edge full 1,024-word SRAM shift-in replay failed:\n{r.stdout}\n{r.stderr}"
                )
            return round(time.perf_counter() - lt0, 3)

        with ThreadPoolExecutor(max_workers=3) as pool:
            f1 = pool.submit(leg_core_second_engine)
            f2 = pool.submit(leg_serial_load_seq_and_int)
            f3 = pool.submit(leg_full_16385_edge_replay)
            dt_se = f1.result()
            dt_sl = f2.result()
            dt_rep = f3.result()

    return {
        "second_engine_ic3_pdr_sec": dt_se,
        "serial_load_unbounded_pdr_ric3_sec": dt_sl,
        "serial_load_16385_edge_replay_sec": dt_rep,
        "assertions_proved": 8 + 5 + 14,
        "ric3_used": tools.ric3 is not None,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }


def lean_module_dependencies(modules: Dict[str, Path]) -> Dict[str, set[str]]:
    import_re = re.compile(r"^\s*import\s+([A-Za-z0-9_.]+)\b", re.M)
    return {
        name: set(import_re.findall(strip_lean_comments(path.read_text(encoding="utf-8"))))
        & modules.keys()
        for name, path in modules.items()
    }


def check_lean_proof_mutant(
    fault: FaultSpec, lean_bin: Path, repo_root: Path, clean_cache: Optional[Dict[str, bytes]]
) -> None:
    assert fault.rel_path and fault.old_text and fault.new_text
    assert fault.lean_proof_modules and fault.lean_proof_obligation
    modules = {m: repo_root / p.relative_to(REPO_ROOT) for m, p in LEAN_MODULES}
    image = repo_root / fault.rel_path
    mutated_module = next((m for m, p in modules.items() if p == image), None)
    if mutated_module is None:
        raise RuntimeError(f"Unknown Lean image module {fault.rel_path} for `{fault.name}`")
    source = image.read_text(encoding="utf-8")
    if source.count(fault.old_text) != 1:
        raise RuntimeError(f"Expected one fault anchor in {fault.rel_path} for `{fault.name}`")
    mutated_source = source.replace(fault.old_text, fault.new_text, 1)
    deps = lean_module_dependencies(modules)
    ordered: Dict[str, bool] = {}
    visiting: set[str] = set()

    def visit(module: str) -> bool:
        if module in ordered:
            return ordered[module]
        if module not in modules or module in visiting:
            raise RuntimeError(f"Unknown or cyclic Lean dependency `{module}` for `{fault.name}`")
        visiting.add(module)
        imports_affected = [visit(dep) for dep in sorted(deps[module])]
        visiting.remove(module)
        ordered[module] = module == mutated_module or any(imports_affected)
        return ordered[module]

    for target in fault.lean_proof_modules:
        if target == mutated_module or not visit(target):
            raise RuntimeError(f"Lean proof target `{target}` must depend on the mutated image")

    if clean_cache is None:
        try:
            clean_cache = verify_lean_spine(
                lean_bin, modules=[(m, modules[m]) for m in ordered], run_exporter=False
            )["olean_cache"]
        except SpineVerificationError as exc:
            raise RuntimeError(f"Clean Lean baseline failed before mutant injection: {exc}") from exc
    missing = set(ordered) - clean_cache.keys()
    if missing:
        raise RuntimeError(f"Incomplete clean Lean cache for `{fault.name}`: {', '.join(sorted(missing))}")

    marker = f"-- proof-obligation: {fault.lean_proof_obligation}"
    affected_sources = {
        m: modules[m].read_text(encoding="utf-8") for m, affected in ordered.items()
        if affected and m != mutated_module
    }
    obligations = [
        (module, line)
        for module, body in affected_sources.items()
        for line, text in enumerate(body.splitlines(), 1)
        if text.rstrip().endswith(marker)
    ]
    if len(obligations) != 1:
        raise RuntimeError(f"Expected one Lean proof obligation for `{fault.name}`: {marker}")
    expected_module, expected_line = obligations[0]

    with tempfile.TemporaryDirectory(prefix=f"fault_lean_{fault.name}_") as td:
        root = Path(td).resolve()
        olean_dir = root / "oleans"
        src_root = root / "src"
        env = {**os.environ, "LEAN_PATH": str(olean_dir)}
        for module, affected in ordered.items():
            mod_path = Path(*module.split("."))
            olean = olean_dir / mod_path.with_suffix(".olean")
            olean.parent.mkdir(parents=True, exist_ok=True)
            if not affected:
                olean.write_bytes(clean_cache[module])
                continue
            # The affected dependency closure is compiled in import order against only
            # the artifacts in this run. The clean cache cannot shadow a changed dependency.
            src = src_root / mod_path.with_suffix(".lean")
            src.parent.mkdir(parents=True, exist_ok=True)
            body = mutated_source if module == mutated_module else affected_sources[module]
            src.write_text(body, encoding="utf-8")
            result = subprocess.run(
                [str(lean_bin), "--json", "-R", str(src_root), "-o", str(olean), str(src)],
                cwd=src_root, env=env, capture_output=True, text=True, check=False,
            )
            detail = f"{result.stdout}\n{result.stderr}".strip()
            if result.returncode == 0 and olean.is_file() and not detail:
                continue
            if module == mutated_module:
                raise RuntimeError(f"Mutated {image.name} failed to compile cleanly for `{fault.name}`:\n{detail}")

            try:
                errors = [
                    msg for msg in map(json.loads, result.stdout.splitlines())
                    if msg["severity"] == "error"
                ]
                first = errors[0]
                explanation = first["data"].splitlines()[0]
                expected = (
                    result.returncode == 1
                    and not result.stderr.strip()
                    and Path(first["fileName"]).resolve() == src
                    and (module, first["pos"]["line"]) == (expected_module, expected_line)
                    and explanation.startswith(("Tactic `rfl` failed", "Type mismatch"))
                )
            except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                expected = False
            if expected:
                raise SpineVerificationError(f"Lean rejected {src.name} ({fault.lean_proof_obligation}): {explanation}")
            raise RuntimeError(f"Unexpected Lean failure for `{fault.name}` in {src.name} (exit {result.returncode}):\n{detail}")


def evaluate_single_fault(
    fault: FaultSpec,
    tools: ToolPaths,
    gl_netlist: Path,
    lean_rom256: Sequence[int],
    lean_cycles: Sequence[int],
    clean_smt_models: Optional[Dict[str, str]] = None,
    gl_cache: Optional[Dict[str, Any]] = None,
    repo_root: Path = REPO_ROOT,
    allow_auto_synth: bool = True,
    lean_eth: Optional[Dict[str, List[int]]] = None,
    lean_olean_cache: Optional[Dict[str, bytes]] = None,
) -> Dict[str, Any]:
    """Inject `fault` into a temporary copy and verify that the formal spine kills it."""
    t0 = time.perf_counter()
    killed = False
    kill_reason = ""

    try:
        if fault.kind == "lean_proof":
            assert tools.lean is not None
            check_lean_proof_mutant(fault, tools.lean, repo_root, lean_olean_cache)
        elif fault.kind == "firmware_hex":
            assert fault.target
            tag, hex_path = next((t, p) for t, p in LAYER9_HEX if str(fault.target).endswith(p.name))
            mut_words = [int(ln.strip(), 16) for ln in hex_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            idx, old_word, new_word = ETH10BT_HEX_MUTATIONS[tag]
            if idx >= len(mut_words) or mut_words[idx] != old_word:
                raise RuntimeError(f"Internal fault anchor missing in {hex_path.name} for `{fault.name}`")
            # A kill only counts if the unmutated image matches the Lean export.
            try:
                verify_eth10bt_hex_consistency(lean_eth or {}, repo_root=repo_root)
            except SpineVerificationError as exc:
                raise RuntimeError(f"Clean eth_10bt cross-check failed before `{fault.name}`: {exc}") from exc
            mut_words[idx] = new_word
            with tempfile.TemporaryDirectory(prefix="fault_eth_hex_") as td:
                mut_hex = Path(td) / hex_path.name
                mut_hex.write_text("".join(f"{w:04X}\n" for w in mut_words), encoding="utf-8")
                verify_eth10bt_hex_consistency(
                    lean_eth or {},
                    repo_root=repo_root,
                    hex_overrides={tag: mut_hex},
                )
        elif fault.kind == "asm_cycle":
            verify_cycle_table_and_reports(
                lean_cycles, repo_root=repo_root, inject_asm_drift=True
            )
        elif fault.kind == "gl_netlist":
            verify_gate_level_equiv(
                tools,
                gl_netlist,
                repo_root=repo_root,
                inject_gl_flip=True,
                cached_artifacts=gl_cache,
                allow_auto_synth=allow_auto_synth,
            )
        elif fault.kind == "rtl":
            assert fault.rel_path and fault.old_text and fault.new_text
            assert fault.smt_suite and fault.smt_top
            orig_path = repo_root / fault.rel_path
            orig_txt = orig_path.read_text(encoding="utf-8")
            if fault.old_text not in orig_txt:
                raise RuntimeError(
                    f"Internal fault anchor missing in {fault.rel_path} for `{fault.name}`"
                )
            mut_txt = orig_txt.replace(fault.old_text, fault.new_text, 1)
            with tempfile.TemporaryDirectory(prefix=f"fault_{fault.name}_") as td:
                td_p = Path(td)
                mut_file = td_p / Path(fault.rel_path).name
                mut_file.write_text(mut_txt, encoding="utf-8")
                overrides = {fault.rel_path: mut_file}

                # For Boot ROM mutations, verify BOTH Stage 2 ROM cross-check and Stage 4 SMT kill it!
                rom_stage_killed = False
                if fault.rel_path == "rtl/protocol_boot_rom.v" and lean_rom256:
                    try:
                        verify_boot_rom_consistency(
                            lean_rom256, repo_root=repo_root, rtl_rom_override=mut_file
                        )
                    except SpineVerificationError:
                        rom_stage_killed = True

                suite_tops = dict(SMT_SUITES)[fault.smt_suite]
                model_texts: List[str] = []
                for top in suite_tops:
                    if (
                        top != fault.smt_top
                        and clean_smt_models is not None
                        and top in clean_smt_models
                    ):
                        model_texts.append(clean_smt_models[top])
                    else:
                        srcs = _rtl_sources_for_top(top, repo_root=repo_root, file_overrides=overrides)
                        model_texts.append(build_yosys_smt2_model(tools.yosys, top, srcs, td_p))

                run_z3_smt_suite(
                    tools.z3,
                    fault.smt_suite,
                    model_texts,
                    smt_dir=repo_root / "formal/smt",
                )
                if rom_stage_killed:
                    raise SpineVerificationError(
                        "Boot ROM 3-way table cross-check rejected mutated ROM word"
                    )
        else:
            raise RuntimeError(f"Unknown fault kind: {fault.kind}")
    except SpineVerificationError as exc:
        killed = True
        kill_reason = str(exc).splitlines()[0]

    return {
        "name": fault.name,
        "layer": fault.layer,
        "target": fault.target,
        "killed": killed,
        "kill_reason": kill_reason,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Verify the 8-Layer (S.1 + S.2 DR 0027 4-Engine) Silicon-to-Host Formal Spine."
    )
    p.add_argument(
        "--gl-netlist",
        type=Path,
        default=None,
        help="Post-route gate-level Verilog netlist for sequential LEC (default: latest live reference-asrouted.v).",
    )
    p.add_argument(
        "--pdk-stdcell",
        type=Path,
        default=None,
        help="Path to IHP sg13cmos5l_stdcell.v (default: local PDK or pinned auto-fetch into $TMPDIR).",
    )
    fetch_grp = p.add_mutually_exclusive_group()
    fetch_grp.add_argument(
        "--fetch-stdcell",
        action="store_true",
        help=(
            f"Fetch (or reuse from $TMPDIR cache) Apache-2.0 sg13cmos5l_stdcell.v at pinned "
            f"IHP-Open-PDK {PINNED_IHP_PDK_REV[:12]} with SHA-256 verification, ignoring local PDK paths."
        ),
    )
    fetch_grp.add_argument(
        "--no-fetch-stdcell",
        action="store_true",
        help="Disable automatic network fetch of pinned sg13cmos5l_stdcell.v when no local PDK is present.",
    )
    p.add_argument(
        "--quick",
        "--skip-lean",
        dest="quick",
        action="store_true",
        help=(
            "Fast (<60s) partial mode: skip the cold Lean 4 kernel rebuild (Stages 1-3 incl. 2b, and "
            "Lean-table mutants asm_cycle_table_drift and eth_10bt_{p,n}_hex_word_drift), run all RTL/gate-level/PDR/hardware-mutant "
            "checks, and report PARTIAL."
        ),
    )
    p.add_argument(
        "--inject-fault",
        type=str,
        default=None,
        help="Inject a named synthetic fault and exit non-zero (rc=2) when the formal spine kills it.",
    )
    p.add_argument(
        "--list-faults",
        action="store_true",
        help="Print all registered synthetic faults and exit.",
    )
    p.add_argument(
        "--skip-mutants",
        action="store_true",
        help="Skip the built-in 28-mutant negative-control sweep.",
    )
    p.add_argument(
        "--skip-second-engine",
        action="store_true",
        help="Skip the #529 rIC3/ABC second-engine and 16,385-edge serial-load scripts.",
    )
    p.add_argument(
        "--skip-gate-level",
        action="store_true",
        help="Skip the post-route gate-level sequential equivalence stage.",
    )
    p.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write machine-readable JSON verification summary.",
    )
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)

    if args.list_faults:
        for idx, f in enumerate(FAULT_CATALOG, 1):
            print(f"{idx:2d}. {f.name:30s} [{f.layer}] ({f.target}) - {f.description}")
        return 0

    t_start = time.perf_counter()
    explicit_gl = args.gl_netlist is not None
    gl_netlist = (
        args.gl_netlist.resolve()
        if explicit_gl
        else discover_default_gl_netlist(REPO_ROOT)
    )

    if args.inject_fault is not None:
        fault = FAULT_BY_NAME.get(args.inject_fault)
        if fault is None:
            print(
                f"ERROR: Unknown fault `{args.inject_fault}`. Valid faults: {', '.join(FAULT_BY_NAME)}",
                file=sys.stderr,
            )
            return 1
        if args.quick and fault.kind in LEAN_EXPORT_FAULT_KINDS:
            print(
                f"ERROR: Fault `{fault.name}` requires Stage 1 Lean table export and cannot run under `--quick`.",
                file=sys.stderr,
            )
            return 1
        need_lean_export = (not args.quick) and (
            fault.kind in ("asm_cycle", "firmware_hex")
            or fault.rel_path == "rtl/protocol_boot_rom.v"
        )
        need_lean_fault = need_lean_export or ((not args.quick) and fault.kind == "lean_proof")
        need_stdcell_fault = fault.kind == "gl_netlist"
        tools = discover_tools(
            pdk_stdcell_override=args.pdk_stdcell,
            require_lean=need_lean_fault,
            require_stdcell=need_stdcell_fault,
            allow_fetch_stdcell=not args.no_fetch_stdcell,
            force_fetch_stdcell=args.fetch_stdcell,
        )
        lean_rom: List[int] = []
        lean_cyc: List[int] = []
        lean_eth: Dict[str, List[int]] = {}
        if need_lean_export:
            assert tools.lean is not None
            lean_data = verify_lean_spine(tools.lean)
            lean_rom = lean_data["rom256"]
            lean_cyc = lean_data["lean_cycles"]
            lean_eth = lean_data["eth10bt"]
        res = evaluate_single_fault(
            fault,
            tools=tools,
            gl_netlist=gl_netlist,
            lean_rom256=lean_rom,
            lean_cycles=lean_cyc,
            allow_auto_synth=not explicit_gl,
            lean_eth=lean_eth,
        )
        if res["killed"]:
            print(
                f"[FAULT KILLED] `{fault.name}` ({fault.layer} / {fault.target}) "
                f"in {res['elapsed_sec']:.2f}s -> {res['kill_reason']}",
                file=sys.stderr,
            )
            return 2
        print(
            f"[FAULT SURVIVED] `{fault.name}` was NOT caught by formal spine!",
            file=sys.stderr,
        )
        return 3

    need_lean = not args.quick
    need_stdcell = not args.skip_gate_level
    tools = discover_tools(
        pdk_stdcell_override=args.pdk_stdcell,
        require_lean=need_lean,
        require_stdcell=need_stdcell,
        allow_fetch_stdcell=not args.no_fetch_stdcell,
        force_fetch_stdcell=args.fetch_stdcell,
    )

    is_partial = bool(
        args.quick or args.skip_gate_level or args.skip_second_engine or args.skip_mutants
    )
    print("========================================================================")
    if args.quick:
        print("  Formal Spine Verification — QUICK / PARTIAL MODE (Lean rebuild skipped)")
    elif is_partial:
        print("  Formal Spine Verification — PARTIAL MODE (selected stages skipped)")
    else:
        print("  8-Layer Silicon-to-Host Formal Spine Verification (S.1 + S.2 DR 0027)")
    print("========================================================================")
    if tools.stdcell_v is not None and tools.stdcell_source.startswith("fetched:"):
        print(
            f"[INFO] Standard-cell Verilog: pinned {tools.stdcell_source} "
            f"(sha256:{PINNED_STDCELL_SHA256[:12]}... verified in $TMPDIR)"
        )

    skipped_items: List[str] = []
    static_lean_audit: Optional[Dict[str, Any]] = None

    # Run independent tool-heavy stages concurrently:
    # - Stage 1: Lean 4 cold compile + `#print axioms` + `exportSpineData` (unless `--quick`)
    # - Stage 4: Yosys `write_smt2` + Z3 across all 7 RTL SMT suites (50 checks)
    # - Stage 5: Post-route Gate-Level sequential LEC (`reference-asrouted.v`, 47 assertions)
    # - Stage 6: Second-engine rIC3/ABC PDR + 16,385-edge serial-load shift-in
    with ThreadPoolExecutor(max_workers=4) as pool:
        if args.quick:
            fut_lean = None
        else:
            assert tools.lean is not None
            fut_lean = pool.submit(verify_lean_spine, tools.lean)
        fut_smt = pool.submit(verify_all_rtl_smt_suites, tools, REPO_ROOT)
        fut_gl = (
            None
            if args.skip_gate_level
            else pool.submit(
                verify_gate_level_equiv,
                tools,
                gl_netlist,
                REPO_ROOT,
                False,
                None,
                not explicit_gl,
            )
        )
        fut_529 = (
            None
            if args.skip_second_engine
            else pool.submit(verify_second_engine_and_serial_load, tools, REPO_ROOT)
        )

        if fut_lean is not None:
            lean_res: Optional[Dict[str, Any]] = fut_lean.result()
            assert lean_res is not None
            # Run fast Stage 2 & Stage 3 Python cross-checks as soon as Lean exports tables
            rom_res: Optional[Dict[str, Any]] = verify_boot_rom_consistency(
                lean_res["rom256"], REPO_ROOT
            )
            eth_res: Optional[Dict[str, Any]] = verify_eth10bt_hex_consistency(
                lean_res["eth10bt"], REPO_ROOT
            )
            cyc_res: Optional[Dict[str, Any]] = verify_cycle_table_and_reports(
                lean_res["lean_cycles"], REPO_ROOT
            )
        else:
            lean_res = None
            rom_res = None
            eth_res = None
            cyc_res = None
            theorems_by_mod = audit_lean_sources_and_extract_theorems()
            static_lean_audit = {
                "theorem_count": sum(len(v) for v in theorems_by_mod.values()),
                "theorems_by_module": {k: len(v) for k, v in theorems_by_mod.items()},
                "zero_sorry_source_scan": True,
            }
            skipped_items.extend(
                [
                    "Stage 1 (Lean 4 kernel rebuild & #print axioms)",
                    "Stage 2 (Lean Boot-ROM export cross-check)",
                    "Stage 2b (Lean Layer 9 image export cross-check)",
                    "Stage 3 (Lean 65,536-word cycle-table export cross-check)",
                ]
            )

        smt_res = fut_smt.result()
        gl_res = fut_gl.result() if fut_gl is not None else None
        se_res = fut_529.result() if fut_529 is not None else None

    clean_smt_models = smt_res.pop("models_cache")
    gl_cache = gl_res.pop("_cache") if gl_res is not None else None

    if lean_res is not None and rom_res is not None and eth_res is not None and cyc_res is not None:
        print(
            f"[PASS] Stage 1 - Lean 4 Formal Spine: {lean_res['theorem_count']} theorems, "
            f"0 sorry, 0 custom axioms ({lean_res['elapsed_sec']:.2f}s)"
        )
        print(
            f"[PASS] Stage 2 - Layer 5 Boot-ROM 3-Way Match: {rom_res['shipped_words']} shipped words / "
            f"256-word table exact ({rom_res['elapsed_sec']:.2f}s)"
        )
        print(
            "[PASS] Stage 2b - Layer 9 Firmware Images: "
            + ", ".join(
                f"{tag} {v['shipped_words']} shipped words / 256-word table exact"
                for tag, v in eth_res.items()
                if tag != "elapsed_sec"
            )
            + f" ({eth_res['elapsed_sec']:.2f}s)"
        )
        print(
            f"[PASS] Stage 3 - Layer 6 Cycle-Table & Reports: {cyc_res['words_verified']}/65536 words "
            f"+ {cyc_res['reports_verified']} .cycles.txt reports ({cyc_res['elapsed_sec']:.2f}s)"
        )
    else:
        assert static_lean_audit is not None
        print(
            f"[SKIPPED in --quick] Stage 1 - Lean 4 Formal Spine: cold kernel rebuild & #print axioms "
            f"skipped (static source scan: {static_lean_audit['theorem_count']} theorems, 0 sorry tokens)"
        )
        print(
            "[SKIPPED in --quick] Stage 2 - Layer 5 Boot-ROM 3-Way Match: "
            "requires Stage 1 Lean exportSpineData"
        )
        print(
            "[SKIPPED in --quick] Stage 2b - Layer 9 Firmware Images: "
            "requires Stage 1 Lean exportSpineData"
        )
        print(
            "[SKIPPED in --quick] Stage 3 - Layer 6 Cycle-Table & Reports: "
            "requires Stage 1 Lean exportSpineData"
        )

    print(
        f"[PASS] Stage 4 - Direct RTL Yosys+Z3 SMT Suites: {smt_res['total_checks']} unbounded checks "
        f"across {smt_res['suites_verified']} suites ({smt_res['elapsed_sec']:.2f}s)"
    )
    if gl_res is not None:
        print(
            f"[PASS] Stage 5 - Post-Route Gate-Level Equivalence: {gl_res['assertions_proved']}/"
            f"{gl_res['assertions_total']} unbounded sequential assertions, "
            f"{gl_res['output_bits_verified']} output bits, "
            f"{len(gl_res['address_controls_caught'])} page-select faults caught, vs {gl_res['gl_netlist']} "
            f"({gl_res['elapsed_sec']:.2f}s)"
        )
    else:
        skipped_items.append("Stage 5 (post-route gate-level sequential equivalence)")
        print("[SKIPPED] Stage 5 - Post-Route Gate-Level Equivalence (--skip-gate-level)")

    if se_res is not None:
        ric3_label = (
            "ABC PDR + rIC3 IC3"
            if se_res["ric3_used"]
            else "ABC PDR; optional rIC3 not installed, skipped"
        )
        print(
            f"[PASS] Stage 6 - Second-Engine ({ric3_label}) & 16,385-Edge Serial Load: "
            f"{se_res['assertions_proved']} assertions proved ({se_res['elapsed_sec']:.2f}s)"
        )
    else:
        skipped_items.append("Stage 6 (second-engine PDR/IC3 & 16,385-edge serial load)")
        print("[SKIPPED] Stage 6 - Second-Engine & 16,385-Edge Serial Load (--skip-second-engine)")

    mutant_summary: Optional[Dict[str, Any]] = None
    if not args.skip_mutants:
        t_mut = time.perf_counter()
        active_faults: List[FaultSpec] = []
        skipped_fault_names: List[str] = []
        for f in FAULT_CATALOG:
            if args.skip_gate_level and f.kind == "gl_netlist":
                skipped_fault_names.append(f.name)
                skipped_items.append(f"Stage 7 mutant: {f.name} (--skip-gate-level)")
            elif args.quick and f.kind in LEAN_EXPORT_FAULT_KINDS:
                skipped_fault_names.append(f.name)
                skipped_items.append(f"Stage 7 mutant: {f.name} (requires Stage 1 Lean table export)")
            else:
                active_faults.append(f)

        lean_rom_for_muts = lean_res["rom256"] if lean_res is not None else []
        lean_cyc_for_muts = lean_res["lean_cycles"] if lean_res is not None else []
        lean_eth_for_muts = lean_res["eth10bt"] if lean_res is not None else {}
        lean_oleans_for_muts = lean_res.get("olean_cache") if lean_res is not None else None
        mutant_results: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=min(8, max(1, len(active_faults)))) as pool:
            futs = {
                pool.submit(
                    evaluate_single_fault,
                    fault,
                    tools,
                    gl_netlist,
                    lean_rom_for_muts,
                    lean_cyc_for_muts,
                    clean_smt_models,
                    gl_cache,
                    REPO_ROOT,
                    not explicit_gl,
                    lean_eth_for_muts,
                    lean_oleans_for_muts,
                ): fault.name
                for fault in active_faults
            }
            by_name: Dict[str, Dict[str, Any]] = {}
            for fut in as_completed(futs):
                r = fut.result()
                by_name[r["name"]] = r
            for f in active_faults:
                mutant_results.append(by_name[f.name])

        survivors = [r["name"] for r in mutant_results if not r["killed"]]
        if survivors:
            raise SpineVerificationError(f"Synthetic mutants SURVIVED: {survivors}")

        mutant_summary = {
            "killed": len(mutant_results),
            "total": len(mutant_results),
            "skipped": skipped_fault_names,
            "elapsed_sec": round(time.perf_counter() - t_mut, 3),
            "mutants": mutant_results,
        }
        if skipped_fault_names:
            skip_note = (
                f"; {len(skipped_fault_names)} skipped"
                + (" in --quick" if args.quick else "")
                + f" ({', '.join(skipped_fault_names)})"
            )
            print(
                f"[PASS] Stage 7 - Negative-Control Mutant Sweep: {mutant_summary['killed']}/"
                f"{mutant_summary['total']} active mutants killed{skip_note} "
                f"({mutant_summary['elapsed_sec']:.2f}s)"
            )
        else:
            print(
                f"[PASS] Stage 7 - Negative-Control Mutant Sweep: {mutant_summary['killed']}/"
                f"{mutant_summary['total']} (100%) synthetic mutants killed "
                f"({mutant_summary['elapsed_sec']:.2f}s)"
            )
    else:
        skipped_items.append("Stage 7 (28-mutant negative-control sweep)")
        print("[SKIPPED] Stage 7 - Negative-Control Mutant Sweep (--skip-mutants)")

    total_elapsed = round(time.perf_counter() - t_start, 3)
    print("------------------------------------------------------------------------")
    if skipped_items:
        status_str = "PARTIAL"
        if args.quick:
            print(
                f"RESULT: PARTIAL (Lean rebuild skipped) — active hardware & gate-level stages passed in {total_elapsed:.2f}s"
            )
        else:
            print(f"RESULT: PARTIAL — active stages passed in {total_elapsed:.2f}s")
        print(f"  Skipped: {'; '.join(skipped_items)}")
    else:
        status_str = "PASS"
        print(
            f"RESULT: PASS — 8-Layer Silicon-to-Host Formal Spine verified in {total_elapsed:.2f}s"
        )
    print("========================================================================")

    summary = {
        "status": status_str,
        "partial": bool(skipped_items),
        "quick_mode": bool(args.quick),
        "skipped": skipped_items,
        "total_elapsed_sec": total_elapsed,
        "tools": {
            "stdcell_source": tools.stdcell_source,
            "ric3_used": bool(se_res and se_res["ric3_used"]),
        },
        "lean": (
            {
                k: v
                for k, v in lean_res.items()
                if k not in ("rom256", "lean_cycles", "eth10bt", "olean_cache")
            }
            if lean_res is not None
            else None
        ),
        "static_lean_audit": static_lean_audit,
        "boot_rom": rom_res,
        "eth10bt_images": eth_res,
        "cycle_table": cyc_res,
        "rtl_smt": smt_res,
        "gate_level_equiv": gl_res,
        "second_engine_529": se_res,
        "mutants": mutant_summary,
    }
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SpineVerificationError as err:
        print(f"VERIFICATION FAILED: {err}", file=sys.stderr)
        sys.exit(1)
