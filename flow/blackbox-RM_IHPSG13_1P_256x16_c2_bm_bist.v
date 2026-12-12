/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Blackbox declaration for the program-memory SRAM macro
 * (`RM_IHPSG13_1P_256x16_c2_bm_bist`, adopted by
 * `spec/decision-records/0005-program-memory-implementation.md`).
 *
 * WHY THIS FILE EXISTS -- and why it is under `flow/`, not `rtl/`:
 *
 * LibreLane's Verilator lint step (`Verilator.Lint`) runs before synthesis
 * and reads neither LEF nor Liberty. Without a Verilog declaration for the
 * macro, lint fails with `%Error-MODMISSING` (observed on run `36772645448`,
 * 2026-09-30). `src/config.json` wires this file in as the macro's `vh`
 * (Verilog header) view so Verilator checks all 17 macro ports instead of
 * waiving MODMISSING. See `src/config.json`'s `vh` comment block for the
 * synthesis cell-area effect (`vh` outranks `lib` in LibreLane's Yosys step,
 * so the macro's 28,127.104 um^2 LEF area leaves LibreLane's synthesis
 * cell-area total while STA still reads the Liberty views).
 *
 * The formal spine (`formal/verify_spine.py`) also loads this blackbox when
 * elaborating RTL in Yosys without Liberty before inserting SRAM cutpoints.
 *
 * `flow/synthesize-*.json` no longer list this file in `sources` (issue #509):
 * `klt synthesize` declares the SRAM through `request.macros` using the PDK
 * LEF and nominal Liberty view directly.
 *
 * Do NOT add this file to `info.yaml`'s `source_files`: that list becomes
 * LibreLane's `VERILOG_FILES`, where this would be a competing *design*
 * module rather than a macro view. `MACROS[...].vh` is the correct hook
 * and is what `src/config.json` uses.
 *
 * Port list and widths are transcribed from the PDK's own behavioural
 * model (`rtl/vendor/RM_IHPSG13_1P_256x16_c2_bm_bist.v`, whose provenance
 * is in `rtl/vendor/README.md`); the `(* blackbox *)` attribute tells
 * Yosys to keep the instance and never look inside it. There is
 * deliberately no body: synthesizing the behavioural model is the
 * 4,096-flip-flop implementation DR 0005 measured as unplaceable and
 * replaced.
 */

`default_nettype none

(* blackbox *)
module RM_IHPSG13_1P_256x16_c2_bm_bist (
    input  wire        A_CLK,
    input  wire        A_MEN,
    input  wire        A_WEN,
    input  wire        A_REN,
    input  wire [7:0]  A_ADDR,
    input  wire [15:0] A_DIN,
    input  wire        A_DLY,
    output wire [15:0] A_DOUT,
    input  wire [15:0] A_BM,
    input  wire        A_BIST_CLK,
    input  wire        A_BIST_EN,
    input  wire        A_BIST_MEN,
    input  wire        A_BIST_WEN,
    input  wire        A_BIST_REN,
    input  wire [7:0]  A_BIST_ADDR,
    input  wire [15:0] A_BIST_DIN,
    input  wire [15:0] A_BIST_BM
);
endmodule

`default_nettype wire
