# 0027: Four-Engine Concurrent Protocol Architecture on the Ratified 8x4 Die

Status: **Proposed 2026-12-11.** It goes to ratification through the two-key
(`RATIFY-KEY`) mechanism on the pull request that carries it
(`spec/README.md`, `docs/ratification-gate.md`). It relaxes no ratified
target-spec row and changes zero bytes of `rtl/protocol_core.v`.
Date: 2026-12-11
Issues: #464 / DR [`0026`](0026-adopt-8x4-allocation.md) (8x4 allocation);
answers DR [`0014`](0014-area-beyond-2x2.md)'s multi-engine question ("Candidate
A: Additional engine(s) with own program memory", pin arbitration, and
per-engine determinism); amends the submission ISA freeze
([`0017`](0017-submission-isa-freeze.md), `spec/isa-freeze.json`) for control
indices `0x1A`–`0x1F`.

## Context

With DR [`0026`](0026-adopt-8x4-allocation.md) ratified on PR #483, the
submission die is the competition's final **8x4** Tiny Tapeout allocation
(`1724.16 x 710.64 um`, core box `[2.88, 1721.28] x [3.78, 706.86] um` =
`1,208,173.1712 um^2`). On that 8x4 die, a single engine (`protocol_core` +
one `RM_IHPSG13_1P_256x16_c2_bm_bist` 256x16 SRAM macro) occupies ~6.8% of the
core.

The organizers' entrant criteria explicitly highlight two capabilities that a
single 4-register pin-timing engine cannot exercise simultaneously without
interleaving its cycle-exact loops:

1. **Running independent protocols concurrently** (for example, a live
   asynchronous UART receiver feeding a zero-jitter SPI Mode 0 controller and
   an 800 kHz WS2812 pulse stream at the same time, with zero cross-protocol
   cycle perturbation); and
2. **Coexisting controller and target roles on the same die** (an on-die
   controller transmitting push-pull or open-drain frames while a second on-die
   engine samples `uio_in` / `ui_in` and decodes them in real time).

Per `CLAUDE.md`, **the ISA is the product: no fixed-function UART, SPI, I2C,
WS2812, or USB peripheral may be built in RTL.** Scaling the architecture
therefore means instantiating **multiple independent ISA engines**, each
executing firmware from its own single-port `256 x 16` SRAM macro, coordinated
through protocol-neutral control registers in the `0x1A`–`0x1F` range that
DR [`0012`](0012-control-space-and-runtime-pin-direction.md) and
DR [`0015`](0015-stretch-protocols-with-neutral-primitives.md) left unassigned.

Three strict invariants govern this expansion:

1. **`rtl/protocol_core.v` is 100% byte-identical (`0` bytes changed; SHA-256
   `d4bab243a80af56a41b8ef730bc0ecbee889f2c02f4587311d6f9f694636437a`).** Every
   single-core formal proof (`no_data_dependent_latency.sv`,
   `pin_write_latency.sv`, `i2c_ack_bounded_wait.sv`) over `protocol_core`
   continues to hold over the unmodified module byte for byte.
2. **100% bit- and cycle-identical reset compatibility for every existing
   single-engine firmware image and testbench.** At reset, Engine 0 owns all
   pins (`uo_mask[0] = 8'hFF`, `uio_mask[0] = 8'hFF`), Engines 1–3 are held
   inactive (`eng_run_mask = 4'b0001`), and `MODE=1` serial loading with
   `ui_in[3:2] == 2'b00` loads Engine 0 identically to the single-engine top.
3. **Zero data-dependent instruction latency.** Every new control access in
   `0x1A`–`0x1F` retires in a fixed **1 clock cycle** in both directions (`WCTL`
   and `RCTL`), touches neither `Z` nor `C`, and introduces zero stalls across
   engines.

## Decision

### 1. Four Concurrent Engines (`Engines 0..3`) and Top-Level Hierarchy

The top level (`src/tt_um_2amlogic_protocol_emulator.v`) instantiates **four**
independent engines, each pairing one unmodified `protocol_core`
(`rtl/protocol_core.v`), one `protocol_program_memory`
(`rtl/protocol_program_memory.v`, `4 x RM_IHPSG13_1P_256x16_c2_bm_bist` =
`1,024 x 16` bits total on-die SRAM), and one lightweight instruction/control
shim (`rtl/protocol_engine_shim.v`):

| Engine | Role | Program memory instance | Core instance | Shim instance | Boot ROM |
|---|---|---|---|---|---|
| Engine 0 | Supervisor + protocol engine | `u_prog_mem` (`u_prog_mem.u_sram`) | `u_core` | `u_shim0` | `u_boot_rom` (`rtl/protocol_boot_rom.v`) |
| Engine 1 | Secondary protocol engine | `u_eng1_pm` (`u_eng1_pm.u_sram`) | `u_eng1_core` | `u_shim1` | Tied off (`OP_HALT`; runs SRAM only) |
| Engine 2 | Secondary protocol engine | `u_eng2_pm` (`u_eng2_pm.u_sram`) | `u_eng2_core` | `u_shim2` | Tied off (`OP_HALT`; runs SRAM only) |
| Engine 3 | Secondary protocol engine | `u_eng3_pm` (`u_eng3_pm.u_sram`) | `u_eng3_core` | `u_shim3` | Tied off (`OP_HALT`; runs SRAM only) |

**Plain named instances only (no Verilog `generate` loops).** As documented in
`rtl/protocol_program_memory.v`, Icarus Verilog's SDF `INTERCONNECT` splitter
cannot resolve escaped bracket identifiers produced by flattened `generate`
arrays (`\g_eng[1].u_pm...`). All four memories, cores, and shims use explicit
plain identifiers, and Engine 0 keeps `u_prog_mem` and `u_core` directly at the
top level so every white-box hierarchical path (`dut.u_core.*`,
`dut.u_prog_mem.u_sram`) in existing benches, gate-level scripts, and LibreLane
macro configuration continues to resolve unchanged.

All four engines receive the shared `ui_in[7:0]` and `uio_in[7:0]` input buses
directly, enabling multiple engines to observe external inputs or snoop on-die
outputs driven onto `uio` pins by a sibling engine.

### 2. Zero-Touch Core Extension (`rtl/protocol_engine_shim.v`)

`rtl/protocol_core.v` is kept 100% unmodified via two architectural properties
already present in the frozen core:

1. **1-cycle `WCTL k, Rs` snoop (`k in 0x1A..0x1F`):** `WCTL k, Rs` is encoded
   as `{4'hA, Rs[1:0], 2'b00, k[7:0]}`. Inside `protocol_core.v`, `pm_wdata` is
   assigned combinationally as `{pm_hi, rd_val}`, where `rd_val = regs[exec_word[11:10]]`
   is the exact `Rs` source register of `WCTL`. For `k in 0x1A..0x1F`,
   `protocol_core` treats the instruction as an unassigned 1-cycle `WCTL`
   (`pm_we = 0`, `ctl_stall = 0`, `Z` and `C` unchanged, `PC <- PC + 1`).
   `protocol_engine_shim` tracks the core's `executing` gate with exact
   cycle-for-cycle fidelity and pulses `ext_wctl_valid` while the top level
   latches `core_pm_wdata[7:0]`.
2. **1-cycle `RCTL Rd, k` `OP_LDI` substitution (`k in 0x1A..0x1F`):**
   `RCTL Rd, k` is encoded as `{4'h9, Rd[1:0], 2'b10, k[7:0]}`. Inside
   `protocol_core.v`, `OP_LDI Rd, imm8` (`{4'h1, Rd[1:0], 2'b00, imm8}`) writes
   `regs[Rd] <= imm8` in **1 clock cycle**, modifies neither `Z` nor `C`,
   asserts zero stalls, and advances `PC <- PC + 1`. Whenever `shim_executing`
   is high (never during a `PM_DATA_HI` read-return `ctl_stall`, `WAIT`,
   `CRC_BYTE`, or `HALT` cycle) and the active instruction word
   (`core_fetch_rom ? raw_rom_word : raw_instr_word`) matches `RCTL Rd, k` with
   `k in 0x1A..0x1F`, `protocol_engine_shim` combinationally substitutes
   `{4'h1, Rd[1:0], 2'b00, ext_ctl_rdata[7:0]}` on the active fetch bus into
   `protocol_core` and pulses `ext_rctl_valid`.

### 3. Control-Space Register Map (`0x1A`–`0x1F`)

All six registers have fixed **1-cycle** `WCTL` latency and fixed **1-cycle**
`RCTL` latency, and none modifies `Z` or `C`.

| `k` | Name | W | R | W cyc | R cyc | Semantics |
|---|---|---|---|---|---|---|
| `0x1A` | `ENG_CTRL` | yes | yes | 1 | 1 | **Engine run mask & supervisor target selector.** Reset: `eng_run_mask = 4'b0001`, `cfg_target_eng = 2'd0`. `RCTL` on engine `i` returns `{cfg_target_eng[1:0], i[1:0], eng_run_mask[3:0]}` (giving every engine its own hardware `ENGINE_ID` in `[5:4]`). `WCTL` is Engine 0 supervisor-only (1-cycle no-op on Engines 1–3): sets `cfg_target_eng <= Rs[5:4]`, and when `Rs[7]` (`CFG_TARGET_ONLY`) is `0`, sets `eng_run_mask <= {Rs[3:1], 1'b1}` (Engine 0 bit 0 stays `1`). |
| `0x1B` | `PIN_UO_MASK` | yes | yes | 1 | 1 | **Disjoint `uo_out` pin-ownership mask.** Reset: `uo_mask[0] = 8'hFF`, `uo_mask[1..3] = 8'h00`. `RCTL` on engine `i` returns `uo_mask[i]`. `WCTL` is Engine 0 supervisor-only for target `t = cfg_target_eng`: sets `uo_mask[t] <= Rs` and atomically clears `uo_mask[k] <= uo_mask[k] & ~Rs` for every `k != t`. |
| `0x1C` | `PIN_UIO_MASK` | yes | yes | 1 | 1 | **Disjoint `uio` pin-ownership mask.** Reset: `uio_mask[0] = 8'hFF`, `uio_mask[1..3] = 8'h00`. `RCTL` on engine `i` returns `uio_mask[i]`. `WCTL` is Engine 0 supervisor-only for target `t = cfg_target_eng`: sets `uio_mask[t] <= Rs` and atomically clears `uio_mask[k] <= uio_mask[k] & ~Rs` for every `k != t`. |
| `0x1D` | `MBOX_DATA` | yes | yes | 1 | 1 | **Single-cycle inter-engine mailbox data port.** Reset: `mbox_data[0..3] = 8'h00`. `WCTL` on engine `i` writes `mbox_data[mbox_dest[i]] <= Rs` and sets `mbox_valid[mbox_dest[i]] <= 1'b1` (lowest writer ID `0..3` wins if multiple writers target the same inbox on the same clock edge). `RCTL` on engine `i` returns `mbox_data[i]` and clears `mbox_valid[i] <= 1'b0` (if a write targets `i` on the same edge, the incoming write wins so `mbox_data[i]` latches the new byte and `mbox_valid[i]` stays `1'b1`). |
| `0x1E` | `MBOX_STATUS` | yes | yes | 1 | 1 | **Inter-engine mailbox route & ready flags.** Reset: `mbox_valid[0..3] = 4'b0000`, `mbox_dest[k] = (k + 2'd1) & 2'd3` (`0->1, 1->2, 2->3, 3->0` ring). `WCTL` on engine `i` sets `mbox_dest[i] <= Rs[1:0]`, and if `Rs[7] == 1'b1` clears `mbox_valid[i] <= 1'b0` (unless an incoming `MBOX_DATA` write lands on the same edge). `RCTL` on engine `i` returns `{mbox_valid[i], 1'b0, mbox_dest[i][1:0], mbox_valid[3:0]}` (own inbox-ready flag in bit 7 and in bit `i`). |
| `0x1F` | `SEC_PM_LO` | yes | yes | 1 | 1 | **Supervisor runtime secondary-SRAM loader & target CRC readback.** `WCTL` on Engine 0 (supervisor-only; no-op on Engines 1–3 or when `cfg_target_eng == 2'd0` or `eng_run_mask[cfg_target_eng] == 1'b1`): commits `{pm_hi_0, Rs}` (`u_core.pm_wdata`) to `u_eng<t>_pm` at `u_core.pm_addr` in 1 cycle (`t = cfg_target_eng`) and sets `sec_sw_loaded[t] <= 1'b1`. `RCTL` on any engine returns `pm_crc[cfg_target_eng][7:0]`. |

#### Secondary Engine Reset and Fetch Discipline

For each secondary engine `j in 1..3`, let
`eng_pm_loaded[j] = eng_serial_loaded[j] || sec_sw_loaded[j]` and
`eng_active[j] = run_phase && eng_run_mask[j] && eng_pm_loaded[j]`.

- While `!eng_run_mask[j]` or `!eng_pm_loaded[j]`, Engine `j`'s core receives
  `core_rst_n[j] = 1'b0` and `core_run_phase[j] = 1'b0`, holding `PC = 0`,
  `fetch_valid = 0`, `halted = 0`, `uio_dir = 8'h00`, `uio_od = 8'h00`,
  `port_uo_out = 8'h00`, `port_uio_out = 8'h00`, and `u_eng<j>_pm.fetch_en = 0`
  (the SRAM macro does not read uninitialized memory).
- When `run_phase == 1`, `eng_pm_loaded[j] == 1`, and `eng_run_mask[j]` is `1`,
  Engine `j` receives `core_rst_n[j] = rst_n`, `core_run_phase[j] = 1'b1`, and
  `serial_loaded = 1'b1` (`fetch_rom = 0`), priming fetch at `PC = 0x00` on the
  first edge and executing `PM_j[0x00]` on the second edge — identical to
  Engine 0's DR 0005 run-phase entry. Stopping Engine `j` (`eng_run_mask[j] <- 0`)
  cleanly resets its core state so a fresh program loaded via `SEC_PM_LO` can be
  restarted from `PC = 0x00` even after an earlier `HALT`.

#### Hardware-Enforced Disjoint Pin Crossbar and DR 0020 Open-Drain Preservation

By induction on clock edges, `PIN_UO_MASK` and `PIN_UIO_MASK` maintain:

- `forall i != j, (uo_mask[i] & uo_mask[j]) == 8'h00`
- `forall i != j, (uio_mask[i] & uio_mask[j]) == 8'h00`

Two engines can never electrically or logically contend on the same output pad.
Because the four `uio_mask[0..3]` masks are bitwise disjoint, combining the
per-engine `port_uio_out`, `uio_dir`, and `uio_od` registers through
`uio_mask[0..3]` and applying DR [`0020`](0020-open-drain-pad-data-tied-low.md)'s
pad-boundary equations (`uio_out = core_uio_out & ~uio_od`,
`uio_oe = (uio_od & ~core_uio_out) | (~uio_od & uio_dir)`) is algebraically
identical to per-engine pad muxing while preserving glitch-free open-drain
release (`uio_out[n] == 0` whenever the owning engine sets `UIO_OD[n] == 1`).

### 4. Dual Secondary-Engine Program-Loading Paths

1. **Path A — Banked `MODE=1` Serial Load (`ui_in[3:2]`):**
   `rtl/protocol_program_memory.v` gains a 1-bit `load_en` input (wired to
   `ui_in[3:2] == BANK_ID` at the top level and `1'b1` in single-module
   harnesses). All four `protocol_program_memory` instances latch `MODE`
   (`ui_in[7]`) together at the first post-reset clock edge and enter
   `run_phase` together when `MODE` drops low. While `load_active && mode_pin`,
   only the bank selected by `ui_in[3:2]` shifts `ui_in[0]` and commits words;
   the unselected banks hold their shift registers, bit counters, write
   pointers, and `pm_crc` steady. `load_crc_bank` latches the active bank ID on
   each load-phase word-commit edge (`load_commit`), so `uo_out` presents the
   most recently committed bank's `pm_crc` (never moving on the 15 edges between
   commits) while the combinational byte select remains a function of `ui_in[1]`
   alone. A bank asserts `serial_loaded` upon `MODE` drop if and only if `>= 1`
   word was committed to that bank during the load phase. Existing single-engine
   sequences (`ui_in[3:2] == 2'b00`) load Bank 0 bit-for-bit and cycle-for-cycle
   identically to the pre-DR-0027 top.
2. **Path B — Supervisor Runtime Software Load (`0x1F` `SEC_PM_LO`):**
   When booting from SPI flash (`MODE=0, strap=01`) or UART (`MODE=0, strap=00`)
   or swapping protocols at run time, Engine 0 selects target `t in 1..3` with
   `eng_run_mask[t] == 0`, writes `PM_ADDR` (`0x02`) and `PM_DATA_HI` (`0x03`),
   and commits each 16-bit word to Engine `t`'s SRAM in 1 cycle via
   `WCTL SEC_PM_LO, Rs` (`0x1F`), verifying the low byte of Engine `t`'s
   CRC-16/XMODEM via `RCTL Rd, SEC_PM_LO` before setting `eng_run_mask[t] = 1`.

### 5. PDN-Phase-Locked 8x4 Physical Floorplan & Silicon Artwork (`src/config.json`)

On the `1724.16 x 710.64 um` 8x4 die (`CoreSite` `0.48 x 3.78 um`, core
`[2.88, 1721.28] x [3.78, 706.86] um`), `src/pdn_cfg.tcl` places the die-height
`VPWR` and `VGND` block power pins at `x = 366.625 um` and `x = 370.725 um` on
a `FP_PDN_VPITCH = 44.96 um` vertical `Metal4` lattice. Every SRAM macro must
sit on an exact `CoreSite` grid point, stay clear of the `[355, 385] um` power
pin corridor, and shift horizontally from `(91.20, 173.88)` by an integer
multiple of `134.88 um = 281 * 0.48 um = 3 * 44.96 um` so that both the
standard-cell placement grid and the `Metal4` PDN bridge lattice align in exact
phase across all four macros:

| Macro instance | Cell | Location `(x, y)` um | `CoreSite` `(col, row)` | Span `x` um | Span `y` um | PDN phase `(x - 91.20) / 44.96` |
|---|---|---|---|---|---|---|
| `u_prog_mem.u_sram` | `RM_IHPSG13_1P_256x16_c2_bm_bist` | `(91.20, 173.88)` | `(190, 46)` | `[91.20, 328.00]` | `[173.88, 292.66]` | `0` (`0 * 134.88`) |
| `u_eng1_pm.u_sram` | `RM_IHPSG13_1P_256x16_c2_bm_bist` | `(495.84, 173.88)` | `(1033, 46)` | `[495.84, 732.64]` | `[173.88, 292.66]` | `9` (`3 * 134.88`) |
| `u_eng2_pm.u_sram` | `RM_IHPSG13_1P_256x16_c2_bm_bist` | `(765.60, 173.88)` | `(1595, 46)` | `[765.60, 1002.40]` | `[173.88, 292.66]` | `15` (`5 * 134.88`) |
| `u_eng3_pm.u_sram` | `RM_IHPSG13_1P_256x16_c2_bm_bist` | `(1035.36, 173.88)` | `(2157, 46)` | `[1035.36, 1272.16]` | `[173.88, 292.66]` | `21` (`7 * 134.88`) |
| `u_owl_art` | `tt_2am_owl_emblem` | `(1368.00, 223.02)` | `(2850, 59)` | `[1368.00, 1656.00]` | `[223.02, 487.62]` | Passive `Metal2`/`Metal3` (`Metal1` rails & `Metal4` straps unobstructed) |

All four SRAM instances carry both `VDD! VSS!` and `VDDARRAY! VSS!` entries in
`PDN_MACRO_CONNECTIONS`. `tt_2am_owl_emblem` (`art/tt_2am_owl_emblem.gds`,
`art/tt_2am_owl_emblem.lef`, `art/tt_2am_owl_emblem.v`) is a portless passive
`Metal2`/`Metal3` hard macro with zero electrical pins or devices.
`src/config.json` also sets `"RUN_MAGIC_DRC": 0` alongside the existing
`"ERROR_ON_MAGIC_DRC": 0`: Magic has no SG13CMOS5L tech rules (already the
reason `ERROR_ON_MAGIC_DRC` was `0` since issue #60) and single-threaded Magic
flattening of four SRAM arrays takes over two hours, whereas Tiny Tapeout
`precheck` runs the authoritative foundry `KLayout SG13CMOS5L DRC` deck and
LibreLane runs full `Netgen.LVS`, 3-corner OpenSTA, and PDN checks in under
30 minutes.

### 6. Submission ISA Freeze (`spec/isa-freeze.json`, DR 0017)

- **Row-13 evidence preservation (`invalidates_row13_evidence: false`):**
  Row 13's committed WS2812 (`firmware/asm/ws2812.asm`) and PS/2
  (`firmware/asm/ps2_device.asm`) programs use none of `0x1A`–`0x1F` and load
  with `ui_in[3:2] == 2'b00`, executing on Engine 0 with `uo_mask[0] = 8'hFF`,
  `uio_mask[0] = 8'hFF`, and `eng_run_mask = 4'b0001` at identical cycle edges.
- **Amended and newly pinned files in `spec/isa-freeze.json` (`dr: 27`):**
  * `rtl/protocol_core.v` — **not amended** (0 bytes changed; SHA-256 unchanged).
  * `rtl/protocol_engine_shim.v` — newly pinned (`op: "pin"`, `kind: "isa-change"`,
    `dr: 27`), defining the 1-cycle `0x1A`–`0x1F` `RCTL` substitution and
    `executing` tracker (`src/protocol_engine_shim.v` symlinks to it and
    `info.yaml` lists `"protocol_engine_shim.v"`).
  * `rtl/protocol_program_memory.v` — `op: "modify"`, `kind: "isa-change"`,
    `dr: 27` (adds `load_en` bank-enable gating for banked `MODE=1` serial load,
    on top of issue #261's `__librelane__` `A_DOUT` buffers).
  * `src/tt_um_2amlogic_protocol_emulator.v` — `op: "modify"`,
    `kind: "isa-change"`, `dr: 27` (4-engine instantiation, `0x1A`–`0x1F`
    registers, disjoint pin crossbar, banked `pm_crc` load readout).
  * `firmware/tools/asm.py` — `op: "modify"`, `kind: "isa-change"`, `dr: 27`
    (adds symbolic 1-cycle control register names `ENG_CTRL`, `PIN_UO_MASK`,
    `PIN_UIO_MASK`, `MBOX_DATA`, `MBOX_STATUS`, `SEC_PM_LO`).
  * `verification/reference_models/isa.py` — `op: "modify"`,
    `kind: "isa-change"`, `dr: 27` (adds `0x1A`–`0x1F` to `CONTROL` / `Machine`
    and adds `MultiEngineEmulator` modeling all four engines, disjoint pin
    crossbar, and single-cycle mailbox).

## Consequences

- Four protocol programs can execute concurrently on one die with zero
  cross-engine cycle jitter, deterministic 1-cycle byte handoff (`MBOX_DATA` /
  `MBOX_STATUS`), and hardware-guaranteed disjoint pin ownership
  (`PIN_UO_MASK` / `PIN_UIO_MASK`).
- Controller and target protocol firmware can run simultaneously on the same
  die, looped back internally across `uio` pins without external wiring.
- All 15 committed single-engine protocol firmware suites and the boot ROM
  remain bit- and cycle-identical at reset.
