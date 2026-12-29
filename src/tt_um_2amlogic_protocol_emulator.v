/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Tiny Tapeout top for the 4-engine concurrent protocol-emulator ASIC on the
 * ratified 8x4 die (`spec/decision-records/0026-adopt-8x4-allocation.md` and
 * `spec/decision-records/0027-multi-engine-8x4-architecture.md`):
 *
 *   - Four independent ISA engines (`Engines 0..3`), each pairing one
 *     byte-identical `protocol_core` (`rtl/protocol_core.v`, DR 0001 /
 *     DR 0005 / DR 0012 / DR 0013 / DR 0015), one `1024 x 16` SRAM-backed
 *     `protocol_program_memory` (`rtl/protocol_program_memory.v`,
 *     `RM_IHPSG13_1P_1024x16_c2_bm_bist`, four 256-word pages, DR 0037), and one `protocol_engine_shim`
 *     (`rtl/protocol_engine_shim.v`) implementing the 1-cycle DR 0027
 *     control space `0x1A..0x1F` with zero modifications to `protocol_core.v`.
 *
 *   - Plain named instances only (no Verilog `generate` loops): Engine 0
 *     keeps `u_prog_mem` (`u_prog_mem.u_sram`) and `u_core` directly at the
 *     top level so every hierarchical path in existing testbenches, formal
 *     harnesses, gate-level SDF scripts, and LibreLane configuration resolves
 *     unchanged, and Icarus Verilog's SDF INTERCONNECT splitter encounters no
 *     escaped `generate` bracket names.
 *
 *   - Hardware-enforced disjoint pin-ownership crossbar (`0x1B` `PIN_UO_MASK`,
 *     `0x1C` `PIN_UIO_MASK`), single-cycle inter-engine byte mailbox (`0x1D`
 *     `MBOX_DATA`, `0x1E` `MBOX_STATUS`), supervisor engine-enable & target
 *     control (`0x1A` `ENG_CTRL`), banked `MODE=1` serial load (`ui_in[3:2]`),
 *     and runtime supervisor secondary-SRAM writes (`0x1F` `SEC_PM_LO`).
 *
 *   - Program pages, a 1,024-word buffer one engine writes and another reads,
 *     and a free-running cycle counter (`u_ext`, `rtl/protocol_extension.v`,
 *     DR 0037), at control indices `0x20..0x29`.
 *
 *   - At reset, `eng_run_mask = 4'b0001`, `cfg_target_eng = 2'd0`,
 *     `uo_mask[0] = 8'hFF`, `uio_mask[0] = 8'hFF`, and `uo_mask[1..3] =
 *     uio_mask[1..3] = 8'h00`: every single-engine firmware image and
 *     `ui_in[3:2] == 2'b00` serial load runs bit- and cycle-identically to the
 *     pre-DR-0027 single-engine top.
 */

`default_nettype none

module tt_um_2amlogic_protocol_emulator (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  // DR 0027 control register indices (all 1-cycle WCTL and 1-cycle RCTL).
  localparam [7:0] CTL_ENG_CTRL     = 8'h1A;
  localparam [7:0] CTL_PIN_UO_MASK  = 8'h1B;
  localparam [7:0] CTL_PIN_UIO_MASK = 8'h1C;
  localparam [7:0] CTL_MBOX_DATA    = 8'h1D;
  localparam [7:0] CTL_MBOX_STATUS  = 8'h1E;
  localparam [7:0] CTL_SEC_PM_LO    = 8'h1F;

  // ------------------------------------------------------------------
  // Multi-engine architectural registers (DR 0027).
  // ------------------------------------------------------------------
  reg [3:0] eng_run_mask;
  reg [1:0] cfg_target_eng;

  reg [7:0] uo_mask_0,  uo_mask_1,  uo_mask_2,  uo_mask_3;
  reg [7:0] uio_mask_0, uio_mask_1, uio_mask_2, uio_mask_3;

  reg [7:0] mbox_data_0, mbox_data_1, mbox_data_2, mbox_data_3;
  reg [3:0] mbox_valid;
  reg [1:0] mbox_dest_0, mbox_dest_1, mbox_dest_2, mbox_dest_3;

  reg       sec_sw_loaded_1, sec_sw_loaded_2, sec_sw_loaded_3;
  reg [1:0] load_crc_bank;

  // ------------------------------------------------------------------
  // Engine 0 nets (preserves top-level `u_prog_mem` and `u_core`).
  // ------------------------------------------------------------------
  wire [15:0] raw_instr_word_0;
  wire [15:0] raw_rom_word_0;
  wire [15:0] instr_word;
  wire [15:0] rom_word;
  wire [7:0]  fetch_addr;
  wire        run_phase;
  wire        fetch_rom;
  wire        pm_fetch;

  wire [7:0]  eng0_uio_dir;
  wire [7:0]  eng0_uio_od;
  wire        pm_we;
  wire        pm_re;
  wire [7:0]  pm_addr;
  wire [15:0] pm_wdata;
  wire        pm_crc_clr;
  wire [15:0] eng0_pm_crc;
  wire        serial_loaded;
  wire        eng0_load_commit;
  wire [7:0]  eng0_core_uo_out;
  wire [7:0]  eng0_core_uio_out;

  reg  [7:0]  eng0_ext_rdata;
  wire        eng0_ext_wctl;
  wire        eng0_ext_rctl;
  wire [7:0]  eng0_ext_addr;
  wire        eng0_shim_exec;

  // ------------------------------------------------------------------
  // Secondary Engines 1..3 nets.
  // ------------------------------------------------------------------
  wire [15:0] raw_instr_word_1, instr_word_1, rom_word_1;
  wire [7:0]  eng1_fetch_addr;
  wire        eng1_pm_run_phase, eng1_fetch_rom, eng1_pm_fetch;
  wire [7:0]  eng1_uio_dir, eng1_uio_od, eng1_core_uo_out, eng1_core_uio_out;
  wire        eng1_pm_we, eng1_pm_re, eng1_pm_crc_clr, eng1_serial_loaded, eng1_load_commit;
  wire [7:0]  eng1_pm_addr;
  wire [15:0] eng1_pm_wdata, eng1_pm_crc;
  reg  [7:0]  eng1_ext_rdata;
  wire        eng1_ext_wctl, eng1_ext_rctl, eng1_shim_exec;
  wire [7:0]  eng1_ext_addr;

  wire [15:0] raw_instr_word_2, instr_word_2, rom_word_2;
  wire [7:0]  eng2_fetch_addr;
  wire        eng2_pm_run_phase, eng2_fetch_rom, eng2_pm_fetch;
  wire [7:0]  eng2_uio_dir, eng2_uio_od, eng2_core_uo_out, eng2_core_uio_out;
  wire        eng2_pm_we, eng2_pm_re, eng2_pm_crc_clr, eng2_serial_loaded, eng2_load_commit;
  wire [7:0]  eng2_pm_addr;
  wire [15:0] eng2_pm_wdata, eng2_pm_crc;
  reg  [7:0]  eng2_ext_rdata;
  wire        eng2_ext_wctl, eng2_ext_rctl, eng2_shim_exec;
  wire [7:0]  eng2_ext_addr;

  wire [15:0] raw_instr_word_3, instr_word_3, rom_word_3;
  wire [7:0]  eng3_fetch_addr;
  wire        eng3_pm_run_phase, eng3_fetch_rom, eng3_pm_fetch;
  wire [7:0]  eng3_uio_dir, eng3_uio_od, eng3_core_uo_out, eng3_core_uio_out;
  wire        eng3_pm_we, eng3_pm_re, eng3_pm_crc_clr, eng3_serial_loaded, eng3_load_commit;
  wire [7:0]  eng3_pm_addr;
  wire [15:0] eng3_pm_wdata, eng3_pm_crc;
  reg  [7:0]  eng3_ext_rdata;
  wire        eng3_ext_wctl, eng3_ext_rctl, eng3_shim_exec;
  wire [7:0]  eng3_ext_addr;

  // Secondary engine activation & reset discipline: an engine j in 1..3 runs
  // only when run_phase is active, eng_run_mask[j] is set, and its SRAM has
  // been loaded (either by banked MODE=1 serial load or SEC_PM_LO write).
  wire eng1_pm_loaded = eng1_serial_loaded || sec_sw_loaded_1;
  wire eng2_pm_loaded = eng2_serial_loaded || sec_sw_loaded_2;
  wire eng3_pm_loaded = eng3_serial_loaded || sec_sw_loaded_3;

  wire eng1_enabled   = eng_run_mask[1] && eng1_pm_loaded;
  wire eng2_enabled   = eng_run_mask[2] && eng2_pm_loaded;
  wire eng3_enabled   = eng_run_mask[3] && eng3_pm_loaded;

  wire eng1_rst_n     = rst_n && eng1_enabled;
  wire eng2_rst_n     = rst_n && eng2_enabled;
  wire eng3_rst_n     = rst_n && eng3_enabled;

  wire eng1_active    = run_phase && eng1_enabled;
  wire eng2_active    = run_phase && eng2_enabled;
  wire eng3_active    = run_phase && eng3_enabled;

  // Supervisor runtime secondary-SRAM commit strobes (0x1F SEC_PM_LO).
  wire sec_pm_write_cmd = eng0_ext_wctl && (eng0_ext_addr == CTL_SEC_PM_LO);
  wire sec_pm_we_1 = sec_pm_write_cmd && (cfg_target_eng == 2'd1) && !eng_run_mask[1];
  wire sec_pm_we_2 = sec_pm_write_cmd && (cfg_target_eng == 2'd2) && !eng_run_mask[2];
  wire sec_pm_we_3 = sec_pm_write_cmd && (cfg_target_eng == 2'd3) && !eng_run_mask[3];

  // ------------------------------------------------------------------
  // DR 0037 + DR 0039: program pages, dual shared buffers, 24-bit cycle
  // counter, pin-change capture, and response-window timer (0x20..0x3B).
  // ------------------------------------------------------------------
  wire [3:0]  ext_run_strobe;
  wire [31:0] ext_rdata;
  wire [7:0]  ext_fetch_page, ext_data_page;
  wire [7:0]  uio_od;

  protocol_extension u_ext (
      .clk        (clk),
      .rst_n      (rst_n),
      .eng_rst_n  ({eng3_rst_n, eng2_rst_n, eng1_rst_n, rst_n}),
      .run_strobe (ext_run_strobe),
      .wctl       ({eng3_ext_wctl, eng2_ext_wctl, eng1_ext_wctl, eng0_ext_wctl}),
      .rctl       ({eng3_ext_rctl, eng2_ext_rctl, eng1_ext_rctl, eng0_ext_rctl}),
      .addr       ({eng3_ext_addr, eng2_ext_addr, eng1_ext_addr, eng0_ext_addr}),
      .wdata      ({eng3_pm_wdata[7:0], eng2_pm_wdata[7:0], eng1_pm_wdata[7:0], pm_wdata[7:0]}),
      .pin_ui_in  (ui_in),
      .pin_uio_in (uio_in),
      .pin_uio_out(uio_out),
      .pin_uio_oe (uio_oe),
      .pin_uio_od (uio_od),
      .rdata      (ext_rdata),
      .fetch_page (ext_fetch_page),
      .data_page  (ext_data_page)
  );

  // ------------------------------------------------------------------
  // Boot ROM (Engine 0 only; DR 0013 layer 2).
  // ------------------------------------------------------------------
  protocol_boot_rom u_boot_rom (
      .clk  (clk),
      .rst_n(rst_n),
      .addr (fetch_addr),
      .data (raw_rom_word_0)
  );

  // ------------------------------------------------------------------
  // Engine 0: Supervisor + Protocol Engine (`u_prog_mem`, `u_shim0`, `u_core`).
  // ------------------------------------------------------------------
  protocol_program_memory u_prog_mem (
      .clk          (clk),
      .rst_n        (rst_n),
      .mode_pin     (ui_in[7]),
      .serial_in    (ui_in[0]),
      .load_en      (ui_in[3:2] == 2'd0),
      .fetch_page   (ext_fetch_page[1:0]),
      .data_page    (ext_data_page[1:0]),
      .fetch_addr   (fetch_addr),
      .fetch_en     (pm_fetch),
      .instr_word   (raw_instr_word_0),
      .run_phase    (run_phase),
      .pm_we        (pm_we),
      .pm_re        (pm_re),
      .pm_addr      (pm_addr),
      .pm_wdata     (pm_wdata),
      .pm_crc_clr   (pm_crc_clr),
      .pm_crc       (eng0_pm_crc),
      .serial_loaded(serial_loaded),
      .load_commit  (eng0_load_commit)
  );

  protocol_engine_shim u_shim0 (
      .clk            (clk),
      .rst_n          (rst_n),
      .run_phase      (run_phase),
      .raw_instr_word (raw_instr_word_0),
      .raw_rom_word   (raw_rom_word_0),
      .core_fetch_rom (fetch_rom),
      .core_instr_word(instr_word),
      .core_rom_word  (rom_word),
      .ext_ctl_rdata  (eng0_ext_rdata),
      .ext_wctl_valid (eng0_ext_wctl),
      .ext_rctl_valid (eng0_ext_rctl),
      .ext_ctl_addr   (eng0_ext_addr),
      .run_strobe     (ext_run_strobe[0]),
      .shim_executing (eng0_shim_exec)
  );

  protocol_core u_core (
      .clk          (clk),
      .rst_n        (rst_n),
      .run_phase    (run_phase),
      .instr_word   (instr_word),
      .fetch_addr   (fetch_addr),
      .rom_word     (rom_word),
      .fetch_rom    (fetch_rom),
      .pm_fetch     (pm_fetch),
      .port_ui_in   (ui_in),
      .port_uio_in  (uio_in),
      .port_uo_out  (eng0_core_uo_out),
      .port_uio_out (eng0_core_uio_out),
      .uio_dir      (eng0_uio_dir),
      .uio_od       (eng0_uio_od),
      .pm_we        (pm_we),
      .pm_re        (pm_re),
      .pm_addr      (pm_addr),
      .pm_wdata     (pm_wdata),
      .pm_crc_clr   (pm_crc_clr),
      .pm_crc       (eng0_pm_crc),
      .serial_loaded(serial_loaded)
  );

  // ------------------------------------------------------------------
  // Engine 1 (`u_eng1_pm`, `u_shim1`, `u_eng1_core`).
  // ------------------------------------------------------------------
  protocol_program_memory u_eng1_pm (
      .clk          (clk),
      .rst_n        (rst_n),
      .mode_pin     (ui_in[7]),
      .serial_in    (ui_in[0]),
      .load_en      (ui_in[3:2] == 2'd1),
      .fetch_page   (ext_fetch_page[3:2]),
      .data_page    (eng_run_mask[1] ? ext_data_page[3:2] : ext_data_page[1:0]),
      .fetch_addr   (eng1_fetch_addr),
      .fetch_en     (eng1_active && eng1_pm_fetch),
      .instr_word   (raw_instr_word_1),
      .run_phase    (eng1_pm_run_phase),
      .pm_we        (eng_run_mask[1] ? eng1_pm_we      : sec_pm_we_1),
      .pm_re        (eng_run_mask[1] ? eng1_pm_re      : 1'b0),
      .pm_addr      (eng_run_mask[1] ? eng1_pm_addr    : pm_addr),
      .pm_wdata     (eng_run_mask[1] ? eng1_pm_wdata   : pm_wdata),
      .pm_crc_clr   (eng_run_mask[1] ? eng1_pm_crc_clr : 1'b0),
      .pm_crc       (eng1_pm_crc),
      .serial_loaded(eng1_serial_loaded),
      .load_commit  (eng1_load_commit)
  );

  protocol_engine_shim u_shim1 (
      .clk            (clk),
      .rst_n          (eng1_rst_n),
      .run_phase      (eng1_active),
      .raw_instr_word (raw_instr_word_1),
      .raw_rom_word   (16'hF000),
      .core_fetch_rom (eng1_fetch_rom),
      .core_instr_word(instr_word_1),
      .core_rom_word  (rom_word_1),
      .ext_ctl_rdata  (eng1_ext_rdata),
      .ext_wctl_valid (eng1_ext_wctl),
      .ext_rctl_valid (eng1_ext_rctl),
      .ext_ctl_addr   (eng1_ext_addr),
      .run_strobe     (ext_run_strobe[1]),
      .shim_executing (eng1_shim_exec)
  );

  protocol_core u_eng1_core (
      .clk          (clk),
      .rst_n        (eng1_rst_n),
      .run_phase    (eng1_active),
      .instr_word   (instr_word_1),
      .fetch_addr   (eng1_fetch_addr),
      .rom_word     (rom_word_1),
      .fetch_rom    (eng1_fetch_rom),
      .pm_fetch     (eng1_pm_fetch),
      .port_ui_in   (ui_in),
      .port_uio_in  (uio_in),
      .port_uo_out  (eng1_core_uo_out),
      .port_uio_out (eng1_core_uio_out),
      .uio_dir      (eng1_uio_dir),
      .uio_od       (eng1_uio_od),
      .pm_we        (eng1_pm_we),
      .pm_re        (eng1_pm_re),
      .pm_addr      (eng1_pm_addr),
      .pm_wdata     (eng1_pm_wdata),
      .pm_crc_clr   (eng1_pm_crc_clr),
      .pm_crc       (eng1_pm_crc),
      .serial_loaded(eng1_pm_loaded)
  );

  // ------------------------------------------------------------------
  // Engine 2 (`u_eng2_pm`, `u_shim2`, `u_eng2_core`).
  // ------------------------------------------------------------------
  protocol_program_memory u_eng2_pm (
      .clk          (clk),
      .rst_n        (rst_n),
      .mode_pin     (ui_in[7]),
      .serial_in    (ui_in[0]),
      .load_en      (ui_in[3:2] == 2'd2),
      .fetch_page   (ext_fetch_page[5:4]),
      .data_page    (eng_run_mask[2] ? ext_data_page[5:4] : ext_data_page[1:0]),
      .fetch_addr   (eng2_fetch_addr),
      .fetch_en     (eng2_active && eng2_pm_fetch),
      .instr_word   (raw_instr_word_2),
      .run_phase    (eng2_pm_run_phase),
      .pm_we        (eng_run_mask[2] ? eng2_pm_we      : sec_pm_we_2),
      .pm_re        (eng_run_mask[2] ? eng2_pm_re      : 1'b0),
      .pm_addr      (eng_run_mask[2] ? eng2_pm_addr    : pm_addr),
      .pm_wdata     (eng_run_mask[2] ? eng2_pm_wdata   : pm_wdata),
      .pm_crc_clr   (eng_run_mask[2] ? eng2_pm_crc_clr : 1'b0),
      .pm_crc       (eng2_pm_crc),
      .serial_loaded(eng2_serial_loaded),
      .load_commit  (eng2_load_commit)
  );

  protocol_engine_shim u_shim2 (
      .clk            (clk),
      .rst_n          (eng2_rst_n),
      .run_phase      (eng2_active),
      .raw_instr_word (raw_instr_word_2),
      .raw_rom_word   (16'hF000),
      .core_fetch_rom (eng2_fetch_rom),
      .core_instr_word(instr_word_2),
      .core_rom_word  (rom_word_2),
      .ext_ctl_rdata  (eng2_ext_rdata),
      .ext_wctl_valid (eng2_ext_wctl),
      .ext_rctl_valid (eng2_ext_rctl),
      .ext_ctl_addr   (eng2_ext_addr),
      .run_strobe     (ext_run_strobe[2]),
      .shim_executing (eng2_shim_exec)
  );

  protocol_core u_eng2_core (
      .clk          (clk),
      .rst_n        (eng2_rst_n),
      .run_phase    (eng2_active),
      .instr_word   (instr_word_2),
      .fetch_addr   (eng2_fetch_addr),
      .rom_word     (rom_word_2),
      .fetch_rom    (eng2_fetch_rom),
      .pm_fetch     (eng2_pm_fetch),
      .port_ui_in   (ui_in),
      .port_uio_in  (uio_in),
      .port_uo_out  (eng2_core_uo_out),
      .port_uio_out (eng2_core_uio_out),
      .uio_dir      (eng2_uio_dir),
      .uio_od       (eng2_uio_od),
      .pm_we        (eng2_pm_we),
      .pm_re        (eng2_pm_re),
      .pm_addr      (eng2_pm_addr),
      .pm_wdata     (eng2_pm_wdata),
      .pm_crc_clr   (eng2_pm_crc_clr),
      .pm_crc       (eng2_pm_crc),
      .serial_loaded(eng2_pm_loaded)
  );

  // ------------------------------------------------------------------
  // Engine 3 (`u_eng3_pm`, `u_shim3`, `u_eng3_core`).
  // ------------------------------------------------------------------
  protocol_program_memory u_eng3_pm (
      .clk          (clk),
      .rst_n        (rst_n),
      .mode_pin     (ui_in[7]),
      .serial_in    (ui_in[0]),
      .load_en      (ui_in[3:2] == 2'd3),
      .fetch_page   (ext_fetch_page[7:6]),
      .data_page    (eng_run_mask[3] ? ext_data_page[7:6] : ext_data_page[1:0]),
      .fetch_addr   (eng3_fetch_addr),
      .fetch_en     (eng3_active && eng3_pm_fetch),
      .instr_word   (raw_instr_word_3),
      .run_phase    (eng3_pm_run_phase),
      .pm_we        (eng_run_mask[3] ? eng3_pm_we      : sec_pm_we_3),
      .pm_re        (eng_run_mask[3] ? eng3_pm_re      : 1'b0),
      .pm_addr      (eng_run_mask[3] ? eng3_pm_addr    : pm_addr),
      .pm_wdata     (eng_run_mask[3] ? eng3_pm_wdata   : pm_wdata),
      .pm_crc_clr   (eng_run_mask[3] ? eng3_pm_crc_clr : 1'b0),
      .pm_crc       (eng3_pm_crc),
      .serial_loaded(eng3_serial_loaded),
      .load_commit  (eng3_load_commit)
  );

  protocol_engine_shim u_shim3 (
      .clk            (clk),
      .rst_n          (eng3_rst_n),
      .run_phase      (eng3_active),
      .raw_instr_word (raw_instr_word_3),
      .raw_rom_word   (16'hF000),
      .core_fetch_rom (eng3_fetch_rom),
      .core_instr_word(instr_word_3),
      .core_rom_word  (rom_word_3),
      .ext_ctl_rdata  (eng3_ext_rdata),
      .ext_wctl_valid (eng3_ext_wctl),
      .ext_rctl_valid (eng3_ext_rctl),
      .ext_ctl_addr   (eng3_ext_addr),
      .run_strobe     (ext_run_strobe[3]),
      .shim_executing (eng3_shim_exec)
  );

  protocol_core u_eng3_core (
      .clk          (clk),
      .rst_n        (eng3_rst_n),
      .run_phase    (eng3_active),
      .instr_word   (instr_word_3),
      .fetch_addr   (eng3_fetch_addr),
      .rom_word     (rom_word_3),
      .fetch_rom    (eng3_fetch_rom),
      .pm_fetch     (eng3_pm_fetch),
      .port_ui_in   (ui_in),
      .port_uio_in  (uio_in),
      .port_uo_out  (eng3_core_uo_out),
      .port_uio_out (eng3_core_uio_out),
      .uio_dir      (eng3_uio_dir),
      .uio_od       (eng3_uio_od),
      .pm_we        (eng3_pm_we),
      .pm_re        (eng3_pm_re),
      .pm_addr      (eng3_pm_addr),
      .pm_wdata     (eng3_pm_wdata),
      .pm_crc_clr   (eng3_pm_crc_clr),
      .pm_crc       (eng3_pm_crc),
      .serial_loaded(eng3_pm_loaded)
  );

  // Passive Metal2/Metal3 silicon artwork macro (portless blackbox; omitted
  // in `-DFUNCTIONAL` RTL benches that do not pass the artwork stub).
`ifndef FUNCTIONAL
  (* keep *) tt_2am_owl_emblem u_owl_art ();
`endif

  // ------------------------------------------------------------------
  // DR 0027 combinational RCTL read muxes (`0x1A..0x1F`).
  // ------------------------------------------------------------------
  wire [7:0] target_pm_crc_lo = (cfg_target_eng == 2'd0) ? eng0_pm_crc[7:0] :
                                (cfg_target_eng == 2'd1) ? eng1_pm_crc[7:0] :
                                (cfg_target_eng == 2'd2) ? eng2_pm_crc[7:0] :
                                                           eng3_pm_crc[7:0];

  // The shim uses these only for 0x1A..0x3F, so bit 5 and the low bits select the
  // register (`0x1A..0x1F` have bit 5 = 0; `0x20..0x3F` have bit 5 = 1).
  always @(*) begin
    case (eng0_ext_addr[2:0])
      CTL_ENG_CTRL[2:0]:      eng0_ext_rdata = {cfg_target_eng, 2'd0, eng_run_mask};
      CTL_PIN_UO_MASK[2:0]:   eng0_ext_rdata = uo_mask_0;
      CTL_PIN_UIO_MASK[2:0]:  eng0_ext_rdata = uio_mask_0;
      CTL_MBOX_DATA[2:0]:     eng0_ext_rdata = mbox_data_0;
      CTL_MBOX_STATUS[2:0]:   eng0_ext_rdata = {mbox_valid[0], 1'b0, mbox_dest_0, mbox_valid};
      CTL_SEC_PM_LO[2:0]:     eng0_ext_rdata = target_pm_crc_lo;
      default:                eng0_ext_rdata = 8'h00;
    endcase
    if (eng0_ext_addr[5]) eng0_ext_rdata = ext_rdata[7:0];
  end

  always @(*) begin
    case (eng1_ext_addr[2:0])
      CTL_ENG_CTRL[2:0]:      eng1_ext_rdata = {cfg_target_eng, 2'd1, eng_run_mask};
      CTL_PIN_UO_MASK[2:0]:   eng1_ext_rdata = uo_mask_1;
      CTL_PIN_UIO_MASK[2:0]:  eng1_ext_rdata = uio_mask_1;
      CTL_MBOX_DATA[2:0]:     eng1_ext_rdata = mbox_data_1;
      CTL_MBOX_STATUS[2:0]:   eng1_ext_rdata = {mbox_valid[1], 1'b0, mbox_dest_1, mbox_valid};
      CTL_SEC_PM_LO[2:0]:     eng1_ext_rdata = target_pm_crc_lo;
      default:                eng1_ext_rdata = 8'h00;
    endcase
    if (eng1_ext_addr[5]) eng1_ext_rdata = ext_rdata[15:8];
  end

  always @(*) begin
    case (eng2_ext_addr[2:0])
      CTL_ENG_CTRL[2:0]:      eng2_ext_rdata = {cfg_target_eng, 2'd2, eng_run_mask};
      CTL_PIN_UO_MASK[2:0]:   eng2_ext_rdata = uo_mask_2;
      CTL_PIN_UIO_MASK[2:0]:  eng2_ext_rdata = uio_mask_2;
      CTL_MBOX_DATA[2:0]:     eng2_ext_rdata = mbox_data_2;
      CTL_MBOX_STATUS[2:0]:   eng2_ext_rdata = {mbox_valid[2], 1'b0, mbox_dest_2, mbox_valid};
      CTL_SEC_PM_LO[2:0]:     eng2_ext_rdata = target_pm_crc_lo;
      default:                eng2_ext_rdata = 8'h00;
    endcase
    if (eng2_ext_addr[5]) eng2_ext_rdata = ext_rdata[23:16];
  end

  always @(*) begin
    case (eng3_ext_addr[2:0])
      CTL_ENG_CTRL[2:0]:      eng3_ext_rdata = {cfg_target_eng, 2'd3, eng_run_mask};
      CTL_PIN_UO_MASK[2:0]:   eng3_ext_rdata = uo_mask_3;
      CTL_PIN_UIO_MASK[2:0]:  eng3_ext_rdata = uio_mask_3;
      CTL_MBOX_DATA[2:0]:     eng3_ext_rdata = mbox_data_3;
      CTL_MBOX_STATUS[2:0]:   eng3_ext_rdata = {mbox_valid[3], 1'b0, mbox_dest_3, mbox_valid};
      CTL_SEC_PM_LO[2:0]:     eng3_ext_rdata = target_pm_crc_lo;
      default:                eng3_ext_rdata = 8'h00;
    endcase
    if (eng3_ext_addr[5]) eng3_ext_rdata = ext_rdata[31:24];
  end

  // ------------------------------------------------------------------
  // DR 0027 sequential control registers & single-cycle mailbox.
  // ------------------------------------------------------------------
  wire [7:0] eng0_wdata = pm_wdata[7:0];
  wire [7:0] eng1_wdata = eng1_pm_wdata[7:0];
  wire [7:0] eng2_wdata = eng2_pm_wdata[7:0];
  wire [7:0] eng3_wdata = eng3_pm_wdata[7:0];

  wire mbox_w0 = eng0_ext_wctl && (eng0_ext_addr == CTL_MBOX_DATA);
  wire mbox_w1 = eng1_ext_wctl && (eng1_ext_addr == CTL_MBOX_DATA);
  wire mbox_w2 = eng2_ext_wctl && (eng2_ext_addr == CTL_MBOX_DATA);
  wire mbox_w3 = eng3_ext_wctl && (eng3_ext_addr == CTL_MBOX_DATA);

  wire mbox_clr_0 = (eng0_ext_rctl && (eng0_ext_addr == CTL_MBOX_DATA)) ||
                    (eng0_ext_wctl && (eng0_ext_addr == CTL_MBOX_STATUS) && eng0_wdata[7]);
  wire mbox_clr_1 = (eng1_ext_rctl && (eng1_ext_addr == CTL_MBOX_DATA)) ||
                    (eng1_ext_wctl && (eng1_ext_addr == CTL_MBOX_STATUS) && eng1_wdata[7]);
  wire mbox_clr_2 = (eng2_ext_rctl && (eng2_ext_addr == CTL_MBOX_DATA)) ||
                    (eng2_ext_wctl && (eng2_ext_addr == CTL_MBOX_STATUS) && eng2_wdata[7]);
  wire mbox_clr_3 = (eng3_ext_rctl && (eng3_ext_addr == CTL_MBOX_DATA)) ||
                    (eng3_ext_wctl && (eng3_ext_addr == CTL_MBOX_STATUS) && eng3_wdata[7]);

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      eng_run_mask    <= 4'b0001;
      cfg_target_eng  <= 2'd0;
      uo_mask_0       <= 8'hFF;
      uo_mask_1       <= 8'h00;
      uo_mask_2       <= 8'h00;
      uo_mask_3       <= 8'h00;
      uio_mask_0      <= 8'hFF;
      uio_mask_1      <= 8'h00;
      uio_mask_2      <= 8'h00;
      uio_mask_3      <= 8'h00;
      mbox_data_0     <= 8'h00;
      mbox_data_1     <= 8'h00;
      mbox_data_2     <= 8'h00;
      mbox_data_3     <= 8'h00;
      mbox_valid      <= 4'b0000;
      mbox_dest_0     <= 2'd1;
      mbox_dest_1     <= 2'd2;
      mbox_dest_2     <= 2'd3;
      mbox_dest_3     <= 2'd0;
      sec_sw_loaded_1 <= 1'b0;
      sec_sw_loaded_2 <= 1'b0;
      sec_sw_loaded_3 <= 1'b0;
      load_crc_bank   <= 2'd0;
    end else begin
      if (eng0_load_commit)      load_crc_bank <= 2'd0;
      else if (eng1_load_commit) load_crc_bank <= 2'd1;
      else if (eng2_load_commit) load_crc_bank <= 2'd2;
      else if (eng3_load_commit) load_crc_bank <= 2'd3;
      // Supervisor writes (Engine 0 only).
      if (eng0_ext_wctl) begin
        case (eng0_ext_addr)
          CTL_ENG_CTRL: begin
            cfg_target_eng <= eng0_wdata[5:4];
            if (!eng0_wdata[7]) begin
              eng_run_mask <= {eng0_wdata[3:1], 1'b1};
            end
          end
          CTL_PIN_UO_MASK: begin
            uo_mask_0 <= (cfg_target_eng == 2'd0) ? eng0_wdata : (uo_mask_0 & ~eng0_wdata);
            uo_mask_1 <= (cfg_target_eng == 2'd1) ? eng0_wdata : (uo_mask_1 & ~eng0_wdata);
            uo_mask_2 <= (cfg_target_eng == 2'd2) ? eng0_wdata : (uo_mask_2 & ~eng0_wdata);
            uo_mask_3 <= (cfg_target_eng == 2'd3) ? eng0_wdata : (uo_mask_3 & ~eng0_wdata);
          end
          CTL_PIN_UIO_MASK: begin
            uio_mask_0 <= (cfg_target_eng == 2'd0) ? eng0_wdata : (uio_mask_0 & ~eng0_wdata);
            uio_mask_1 <= (cfg_target_eng == 2'd1) ? eng0_wdata : (uio_mask_1 & ~eng0_wdata);
            uio_mask_2 <= (cfg_target_eng == 2'd2) ? eng0_wdata : (uio_mask_2 & ~eng0_wdata);
            uio_mask_3 <= (cfg_target_eng == 2'd3) ? eng0_wdata : (uio_mask_3 & ~eng0_wdata);
          end
          default: ;
        endcase
      end

      if (sec_pm_we_1) sec_sw_loaded_1 <= 1'b1;
      if (sec_pm_we_2) sec_sw_loaded_2 <= 1'b1;
      if (sec_pm_we_3) sec_sw_loaded_3 <= 1'b1;

      // Per-engine mailbox destination writes.
      if (eng0_ext_wctl && (eng0_ext_addr == CTL_MBOX_STATUS)) mbox_dest_0 <= eng0_wdata[1:0];
      if (eng1_ext_wctl && (eng1_ext_addr == CTL_MBOX_STATUS)) mbox_dest_1 <= eng1_wdata[1:0];
      if (eng2_ext_wctl && (eng2_ext_addr == CTL_MBOX_STATUS)) mbox_dest_2 <= eng2_wdata[1:0];
      if (eng3_ext_wctl && (eng3_ext_addr == CTL_MBOX_STATUS)) mbox_dest_3 <= eng3_wdata[1:0];

      // Inbox 0 update (incoming write wins over simultaneous pop/clear;
      // deterministic writer priority 0 > 1 > 2 > 3).
      if (mbox_w0 && (mbox_dest_0 == 2'd0)) begin
        mbox_data_0   <= eng0_wdata;
        mbox_valid[0] <= 1'b1;
      end else if (mbox_w1 && (mbox_dest_1 == 2'd0)) begin
        mbox_data_0   <= eng1_wdata;
        mbox_valid[0] <= 1'b1;
      end else if (mbox_w2 && (mbox_dest_2 == 2'd0)) begin
        mbox_data_0   <= eng2_wdata;
        mbox_valid[0] <= 1'b1;
      end else if (mbox_w3 && (mbox_dest_3 == 2'd0)) begin
        mbox_data_0   <= eng3_wdata;
        mbox_valid[0] <= 1'b1;
      end else if (mbox_clr_0) begin
        mbox_valid[0] <= 1'b0;
      end

      // Inbox 1 update.
      if (mbox_w0 && (mbox_dest_0 == 2'd1)) begin
        mbox_data_1   <= eng0_wdata;
        mbox_valid[1] <= 1'b1;
      end else if (mbox_w1 && (mbox_dest_1 == 2'd1)) begin
        mbox_data_1   <= eng1_wdata;
        mbox_valid[1] <= 1'b1;
      end else if (mbox_w2 && (mbox_dest_2 == 2'd1)) begin
        mbox_data_1   <= eng2_wdata;
        mbox_valid[1] <= 1'b1;
      end else if (mbox_w3 && (mbox_dest_3 == 2'd1)) begin
        mbox_data_1   <= eng3_wdata;
        mbox_valid[1] <= 1'b1;
      end else if (mbox_clr_1) begin
        mbox_valid[1] <= 1'b0;
      end

      // Inbox 2 update.
      if (mbox_w0 && (mbox_dest_0 == 2'd2)) begin
        mbox_data_2   <= eng0_wdata;
        mbox_valid[2] <= 1'b1;
      end else if (mbox_w1 && (mbox_dest_1 == 2'd2)) begin
        mbox_data_2   <= eng1_wdata;
        mbox_valid[2] <= 1'b1;
      end else if (mbox_w2 && (mbox_dest_2 == 2'd2)) begin
        mbox_data_2   <= eng2_wdata;
        mbox_valid[2] <= 1'b1;
      end else if (mbox_w3 && (mbox_dest_3 == 2'd2)) begin
        mbox_data_2   <= eng3_wdata;
        mbox_valid[2] <= 1'b1;
      end else if (mbox_clr_2) begin
        mbox_valid[2] <= 1'b0;
      end

      // Inbox 3 update.
      if (mbox_w0 && (mbox_dest_0 == 2'd3)) begin
        mbox_data_3   <= eng0_wdata;
        mbox_valid[3] <= 1'b1;
      end else if (mbox_w1 && (mbox_dest_1 == 2'd3)) begin
        mbox_data_3   <= eng1_wdata;
        mbox_valid[3] <= 1'b1;
      end else if (mbox_w2 && (mbox_dest_2 == 2'd3)) begin
        mbox_data_3   <= eng2_wdata;
        mbox_valid[3] <= 1'b1;
      end else if (mbox_w3 && (mbox_dest_3 == 2'd3)) begin
        mbox_data_3   <= eng3_wdata;
        mbox_valid[3] <= 1'b1;
      end else if (mbox_clr_3) begin
        mbox_valid[3] <= 1'b0;
      end
    end
  end

  // ------------------------------------------------------------------
  // Disjoint pin-ownership crossbar & DR 0020 glitch-free open-drain mux.
  // Because (uo_mask_i & uo_mask_j) == 0 and (uio_mask_i & uio_mask_j) == 0
  // for all i != j on every cycle, combining per-engine registers before the
  // DR 0020 pad-boundary logic is bit-for-bit identical to per-engine pad
  // muxing while keeping open-drain pad data tied to 0 at the pad boundary.
  // ------------------------------------------------------------------
  wire [7:0] core_uo_out  = (eng0_core_uo_out  & uo_mask_0)  |
                            (eng1_core_uo_out  & uo_mask_1)  |
                            (eng2_core_uo_out  & uo_mask_2)  |
                            (eng3_core_uo_out  & uo_mask_3);

  wire [7:0] core_uio_out = (eng0_core_uio_out & uio_mask_0) |
                            (eng1_core_uio_out & uio_mask_1) |
                            (eng2_core_uio_out & uio_mask_2) |
                            (eng3_core_uio_out & uio_mask_3);

  wire [7:0] uio_dir      = (eng0_uio_dir      & uio_mask_0) |
                            (eng1_uio_dir      & uio_mask_1) |
                            (eng2_uio_dir      & uio_mask_2) |
                            (eng3_uio_dir      & uio_mask_3);

  assign uio_od       = (eng0_uio_od       & uio_mask_0) |
                            (eng1_uio_od       & uio_mask_1) |
                            (eng2_uio_od       & uio_mask_2) |
                            (eng3_uio_od       & uio_mask_3);

  assign uio_out = core_uio_out & ~uio_od;
  assign uio_oe  = (uio_od & ~core_uio_out) | (~uio_od & uio_dir);

  // Banked load-phase CRC readout (DR 0013 layer 1 + DR 0027 `ui_in[3:2]`
  // bank select). `load_crc_bank` latches `ui_in[3:2]` on load-phase clock
  // edges, so after shifting a bank's words the combinational byte select
  // between clock edges depends on `ui_in[1]` alone.
  wire [15:0] pm_crc = (load_crc_bank == 2'd0) ? eng0_pm_crc :
                       (load_crc_bank == 2'd1) ? eng1_pm_crc :
                       (load_crc_bank == 2'd2) ? eng2_pm_crc :
                                                 eng3_pm_crc;

  assign uo_out = run_phase ? core_uo_out :
                  ui_in[1]  ? pm_crc[15:8] :
                              pm_crc[7:0];

  // List unused signals to prevent warnings.
  wire _unused = &{
      ena,
      eng1_pm_run_phase, eng2_pm_run_phase, eng3_pm_run_phase,
      eng0_shim_exec, eng1_shim_exec, eng2_shim_exec, eng3_shim_exec,
      1'b0
  };

endmodule

`default_nettype wire
