# 7-Layer Silicon-to-Host Formal Verification Spine

`sg13cmos5l-protocol-emulator` (`tt_um_2amlogic_protocol_emulator`) ships a machine-checked **7-Layer Silicon-to-Host Formal Verification Spine** bridging high-level protocol algebra, firmware cycle tables, Boot-ROM verification, RTL execution semantics, and the physical post-route IHP SG13CMOS5L gate-level netlist.

Every theorem and hardware proof runs cold with **zero external Lean dependencies (no Mathlib)**, **zero `sorry` (`sorryAx` forbidden)**, **zero custom `axiom`/`constant` declarations**, and **100% synthetic mutant kill verification (`17/17` faults killed)**.

---

## 1. Architecture Overview

```mermaid
flowchart TD
  Host["Host & Toolchain Layer (Layer 6)<br/>firmware/tools/asm.py + .cycles.txt + isa.py"]
  Boot["Boot-ROM Verification Layer (Layer 5)<br/>232-word UART F8 Complement + Warm/SPI F1 & CRC-16 Guards"]
  Prim["Hardware Protocol Primitives (Layer 4)<br/>P1 Galois CRC/LFSR Algebra + P2 NRZI & Bit-Stuffing Left-Inverse"]
  Fetch["Fetch-Ahead Bisimulation & ROM->SRAM Handover (Layer 3)<br/>DR 0005 +1 Priming Cycle + Zero Branch Bubble + fetch_rom Monotonicity"]
  Timing["Unbounded Timing Determinism & Serial Loader (Layer 2)<br/>Relational 2-Copy Miter over 256-Word Memory + 4,097-Edge Shift-In"]
  ISA["16-Opcode ISA Operational Semantics (Layer 1)<br/>NOP..HALT, R0..R3, {Z, C} Borrow/Shift Polarity, Control Space 0x00..0x19"]
  Pads["Physical Pad & Post-Route Gate-Level Silicon (Layer 7 + GL LEC)<br/>DR 0020 UIO_OD Skew Glitch Freedom + Post-Route Standard-Cell Sequential Equivalence"]

  Host --> Boot --> Prim --> Fetch --> Timing --> ISA --> Pads
```

| Verification Tier | Engine(s) | Scope | Obligation Count |
|---|---|---|---|
| **Machine-Checked Proof Spine** | Lean 4 (`4.36.0`, standard kernel only) | `formal/SpineProofs.lean` + `formal/lean/Layer1..7.lean` | **92 public theorems** (`0` `sorry`, `0` custom axioms) |
| **Boot-ROM Table Equivalence** | Lean 4 + Python + `asm.py` | Lean `bootRomWord` vs `boot_rom.hex` vs `rtl/protocol_boot_rom.v` vs `boot_rom.asm` | **256 / 256 words** (`232` shipped + `24` `HALT` fill) |
| **Exhaustive Cycle-Table Equivalence** | Lean 4 + `asm.py` + `isa.py` + Yosys/Z3 | Every 16-bit word `0x0000..0xFFFF` + all `33` `.cycles.txt` reports | **65,536 / 65,536 words** + **33 firmware reports** |
| **Direct RTL Unbounded Proofs** | Yosys `write_smt2 -wires` + Z3 | `formal/smt/*.smt2` across `protocol_core`, `protocol_program_memory`, `protocol_boot_rom`, top | **40 unbounded SMT checks** (`6` suites) |
| **Post-Route Gate-Level LEC** | Yosys + `yosys-abc` (`scorr; pdr -a`) | RTL vs post-route `tt_um_2amlogic_protocol_emulator.v` (`20261211-204000-8902fe6`) + `sg13cmos5l_stdcell.v` | **14 unbounded sequential assertions** (`24` pad bits + `107` SRAM pins + CTS clock tree) |
| **Second-Engine Model Checking** | `rIC3` (IC3) + `ABC pdr` + Z3 | `verification/formal/run-no-data-dependent-latency-second-engine.sh` & `run-serial-load-shift-in.sh` | **Unbounded multi-engine IC3/PDR + 4,097-edge SRAM shift-in** |
| **Negative-Control Fault Injection** | `formal/verify_spine.py --inject-fault` | Synthetic bugs across all 7 layers + post-route gate-level netlist | **17 / 17 mutants killed (100%)** |

---

## 2. Reproduction Commands

From the repository root:

```bash
# Run the complete 7-Layer Silicon-to-Host Formal Spine (all 7 stages + 17/17 mutant sweep)
python3 formal/verify_spine.py

# Write a machine-readable JSON verification report
python3 formal/verify_spine.py --json-out /tmp/spine_report.json

# Verify post-route sequential equivalence against an explicit gate-level netlist
python3 formal/verify_spine.py --gl-netlist verification/records/post-layout-sdf-regression/artifacts/20261211-204000-8902fe6/tt_um_2amlogic_protocol_emulator.v

# List all 17 registered synthetic faults
python3 formal/verify_spine.py --list-faults

# Verify that injecting any individual fault causes a deterministic kill (exits rc=2)
python3 formal/verify_spine.py --inject-fault ctl_stall_data_stretch

# Run unit and integration self-tests
python3 scripts/test_verify_spine.py -v
python3 verification/test_formal_529_gates.py -v
```

---

## 3. Layer-by-Layer Proof Inventory

### Layer 1 — 16-Opcode ISA Operational Semantics (`formal/lean/Layer1Isa.lean` + `formal/smt/core_isa_semantics.smt2`)

Models the complete 265-bit architectural and control-space state of `rtl/protocol_core.v` (`4 x 8`-bit GPRs `R0..R3`, `flag_z`, `flag_c`, `pc`, `fetch_valid`, `waiting`, `wait_cnt`, `halted`, `ctl_stall`, `stall_pmrd`, `stall_run`, `stall_rd`, `rom_exit`, DR 0012 control registers, and DR 0015 `P1`/`P2` engines).

- **Lean 4 Theorems (`16` public theorems)**:
  - `decode_encode_roundtrip`, `encode_decode_roundtrip`, `opcode_exhaustive_16`: bijective 16-bit instruction word codecs and 16-opcode partitioning (`0x0..0xF`).
  - `regfile_read_write_same`, `regfile_read_write_other`: 4-register read-after-write non-interference.
  - `step_add_semantics`, `step_sub_borrow_semantics`: exact 8-bit `ADD` carry (`a + b >= 256`) and DR 0001 `SUB` **borrow polarity** (`C = (a < b)`), with `Z = (result == 0)`.
  - `step_logic_preserves_flag_c`: `AND`, `OR`, and `XOR` update `Rd` and `Z` while strictly preserving `C`.
  - `step_shf_preserves_flag_z`: `SHF` shifts 1 bit with zero-fill (`rs[0]=1` left, `rs[0]=0` right), captures the shifted-out bit in `C`, and strictly preserves `Z`.
  - `step_in_reserved_port11_noop`, `step_out_reserved_port01_noop`: reserved port directions execute as 1-cycle architectural no-ops.
  - `rctl_unassigned_or_writeonly_reads_zero`, `wctl_unassigned_or_readonly_is_1cycle_noop`: all unassigned control indices (`0x0A..0x0F`, `0x1A..0xFF`), read-only indices on write (`BOOT_STATUS`, `HW_ID`, `CRC_NEXT`, `LINE_OUT`, `LINE_STUF`), and write-only indices on read (`RUN`, `CRC_BIT`, `CRC_BYTE`, `LINE_PUT`) retire in 1 cycle with zero side effects (`0x00` readback).
  - `step_halt_enters_halted`, `halted_is_absorbing`, `halted_Run_absorbing`: `HALT` (`0xF`) transitions `halted -> true` in 1 cycle and holds all architectural registers, flags, `pc`, outputs, and strobes invariant for all `n` subsequent cycles until reset.
- **Direct RTL Z3 Checks (`13` unbounded checks in `formal/smt/core_isa_semantics.smt2`)**:
  - `core_reset_clears_all_state`, `core_run_entry_priming_and_halt_absorbing`, `core_rom_exit_monotonic_and_only_via_stall_run`, `core_alu_and_shift_and_ldi_mov_exact`, `core_branch_and_nop_next_pc_exact`, `core_io_ports_and_reserved_port_noops_exact`, `core_rctl_mux_all_256_indices_exact`, `core_pm_strobes_and_2cycle_stall_entry_exact`, `core_stall_completion_pmrd_and_run_exact`, `core_wait_and_crc_byte_stall_countdown_exact`, `core_wctl_dir_od_pm_p1_p2_writes_exact`, `core_unassigned_wctl_preserves_all_state`, `core_all_65536_words_rtl_stall_matches_lean_isaWordCycles`.

### Layer 2 — Unbounded `no_data_dependent_latency` & Serial Load Shift-In (`formal/lean/Layer2LatencyLoad.lean` + `formal/smt/core_latency_miter.smt2` + `formal/smt/program_memory_load.smt2`)

Proves that instruction retirement latency and stall trajectories are 100% independent of register operands, ALU flags, non-fetched SRAM data words, and external pin traces across arbitrary 256-word programs, and proves exact 4,097-edge serial-load shift-in determinism.

- **Lean 4 Theorems (`17` public theorems)**:
  - `no_data_dependent_latency_relational`, `no_data_dependent_latency_trace`: relational 2-copy theorem over arbitrary `CoreState` pairs at matching `timingProj = (pc, fetch_valid, halted, waiting, wait_cnt, ctl_stall)`.
  - `no_data_dependent_latency_over_mem256`: lifts timing determinism across full `Mem256 := Fin 256 -> BitVec 16` and independent pin/CRC environments.
  - `isaWordCycles_pos`, `isaWordCycles_le_256`, `wait_stall_countdown_trajectory`, `crc_byte_retires_in_9_cycles`, `ctl_two_retires_in_2_cycles`, `single_cycle_retires_immediately`: exact multi-cycle trajectory proofs (`1`, `2`, `9`, and `imm8 + 1` cycles).
  - `loader_load_run_mutex`, `loader_run_phase_monotonic`, `loader_post_reset_mode_low_enters_run`, `loader_post_reset_mode_high_enters_load`, `loader_mid_word_discard_on_mode_drop`, `loader_saturation_blocks_writes_and_wrap`, `loader_single_word_16_edges`, `loader_4097_edge_full_mem256_exact`: proves that shifting `4,097` clock edges (`1` post-reset `MODE=1` latch edge + `256 x 16` MSB-first bit edges) followed by `MODE=0` commits all `256` words bit-for-bit into `Mem256` regardless of uninitialized power-on SRAM contents, saturates `full = true` without wrapping `wr_addr`, discards incomplete `< 16`-bit groups on early `MODE` drop, and locks `run_phase = true` monotonically until reset.
- **Direct RTL Z3 Checks (`11` unbounded checks + Second-Engine IC3/PDR)**:
  - `formal/smt/core_latency_miter.smt2` (`4` relational 2-copy miter checks on `rtl/protocol_core.v` with unconstrained independent `regs[0..3]`, `flag_z`, `flag_c`, `crc_state`, `line_*`, `port_ui_in`, `port_uio_in`, `pm_crc`): proves unbounded `no_data_dependent_latency` over all 256-word programs in `< 0.4s`.
  - `formal/smt/program_memory_load.smt2` (`7` unbounded inductive checks on `rtl/protocol_program_memory.v`): load/run mutex, sticky `run_phase`, post-reset mode split, commit-on-16th-bit, mid-word discard, 256-word saturation, and `CRC-16/XMODEM` accumulator step equivalence.
  - `verification/formal/run-no-data-dependent-latency-second-engine.sh` & `run-serial-load-shift-in.sh`: independent `rIC3` (IC3) and `ABC pdr` proofs over `formal_top.v` and `formal_top_load.v` (`serial_load_latency.sv`).

### Layer 3 — Fetch-Ahead `+1` Priming Bisimulation & ROM->SRAM Handover (`formal/lean/Layer3FetchAhead.lean`)

Connects the physical 1-cycle synchronous-read `RM_IHPSG13_1P_256x16_c2_bm_bist` SRAM macro (`DR 0005` fetch-ahead pipeline) to the ideal 0-wait `DR 0001` reference machine.

- **Lean 4 Theorems (`12` public theorems)**:
  - `run_entry_priming_plus_one_cycle`: first `run_phase` edge transitions `fetch_valid: false -> true` with `pc = 0` and zero architectural side effects.
  - `jmp_zero_branch_bubble`, `bz_taken_untaken_zero_bubble`, `bnz_taken_untaken_zero_bubble`: taken and untaken branches cost identically 1 cycle with zero branch penalty.
  - `syncSram_lockstep_asyncIdeal`, `fetchAhead_bisimulates_asyncMachine_shifted_by_1`: **unbounded step-for-step bisimulation** proving that for every read-only `mem : Mem256`, every pin trace `pins`, every initial SRAM output latch `latch0`, and every horizon `n : Nat`, `n + 1` cycles of the physical synchronous-SRAM + fetch-ahead machine equal `n` cycles of the ideal 0-wait async-read machine (`(syncSramRun mem pins 0 (n + 1) (coreResetState, latch0)).1 = asyncIdealRun mem pins 1 n { coreResetState with fetch_valid := true }`).
  - `rom_exit_sticky_true`, `rom_exit_rises_iff_stall_run`, `serial_loaded_bypasses_boot_rom`, `fetch_rom_monotonic_at_most_once`, `wctl_run_two_cycle_handover_to_sram`: proves `fetch_rom` transitions `true -> false` at most once per reset, exclusively on the stall completion edge of `WCTL RUN`.

### Layer 4 — `P1` Galois CRC Algebra & `P2` NRZI/Bit-Stuffing Stream Invertibility (`formal/lean/Layer4Primitives.lean` + `formal/smt/p1_p2_primitives.smt2`)

Proves algebraic correctness of the DR 0015 hardware protocol accelerators.

- **Lean 4 Theorems (`17` public theorems)**:
  - **P1 CRC/LFSR Engine**:
    - `p1_mask_width_values`, `p1Step_mask_invariant`, `p1Steps_mask_invariant`: `W`-bit mask invariance `(p1Steps (state &&& mask) (poly &&& mask) ... &&& mask) = (p1Steps state poly ... &&& mask)` for all `W in 1..32`.
    - `p1_crcByte_eq_eight_crcBit_normal`, `p1_crcByte_eq_eight_crcBit_reflected`: `WCTL CRC_BYTE`'s 8-stall hardware countdown (`wait_cnt = 8..1`) equals 8 sequential `WCTL CRC_BIT` steps in both MSB-first and reflected LSB-first modes.
    - `p1Step_gf2_xor_linear`, `p1Steps_gf2_xor_linear_homogeneous`: $\text{GF}(2)$ XOR linearity over arbitrary bitstreams.
    - `p1_all_six_crc_standards_check_values`: machine-checked `"123456789"` / standard check values for all 6 shipped CRC standards: `CRC-5/USB` (`0x19` -> residual `0x06`), `CRC-16/USB` (`0xB4C8`), `CRC-16/XMODEM` (`0x31C3`), `CRC-15/CAN` (`0x059E`), `CRC-8/MAXIM` (`0xA1`), and `CRC-32` (`0xCBF43926`).
    - `crc16Word_eq_p1_16steps`, `crc16Words_append_trailer_zero_iff`: proves `protocol_program_memory.v`'s `crc16_word` equals 16 `P1` steps (`poly = 0x1021`) and satisfies the zero-residue equivalence `crc16Words (msg ++ [sig]) = 0x0000 <-> sig = crc16Words msg` for all message lengths!
  - **P2 NRZI & Bit-Stuffing Engine**:
    - `nrzi_step_bijection`, `nrzi_stream_left_inverse`: per-bit and arbitrary-length stream bijection for USB zero-toggle (`01`), one-toggle (`10`), and NRZ (`00`) from any initial line level `lvl0`.
    - `p2_rule01_run_length_bound`, `p2_rule10_run_length_bound`: proves rule `01` (USB $N=6$ / HDLC $N=5$) never reaches `cnt > N` consecutive ones and rule `10` (CAN $N=5$, $N \ge 2$) never reaches `cnt > N` consecutive equal bits, with `line_stuf = (cnt == N)`.
    - `p2_unstuff_encode_raw_stream_id`, `p2_unstuff_nrziDecode_encode_stream_id`: **unbounded bitstream left-inverse theorem** over all `bits : List Bool`:
      $$\forall \text{bits} : \text{List Bool},\quad \text{p2UnstuffStream}(\text{nrziDecodeStream}(\text{p2EncodeStream}(\text{bits}))) = \text{bits}.$$
- **Direct RTL Z3 Checks (`6` unbounded checks in `formal/smt/p1_p2_primitives.smt2`)**:
  - `p1_crc_mask_matches_lean_for_all_widths_1_to_32`, `p1_rctl_state_and_next_clear_upper_bits`, `p1_crc_bit_single_step_matches_lean_p1Step`, `p1_crc_byte_launch_and_8stall_step_matches_lean_p1Step`, `p2_stuff_run_length_bound_and_stuf_flag_exact`, `p2_nrzi_encode_and_differential_line_out_exact`.

### Layer 5 — Boot-ROM Count-Complement & CRC Safety (`formal/lean/Layer5BootRom.lean` + `formal/smt/boot_rom_safety.smt2`)

Embeds all 232 shipped words of `rtl/protocol_boot_rom.v` (`0x00..0xE7`, plus `0xF000` `HALT` for `0xE8..0xFF`), cross-checked word-for-word against `firmware/build/boot/boot_rom.hex` and `firmware/asm/boot/boot_rom.asm`.

- **Lean 4 Theorems (`10` public theorems)**:
  - `bootRom_outside_232_halts`, `bootRom_spi_fail_is_halt`: every address `>= 0xE7` (including `spi_fail` at `0xE7`) decodes to `HALT` (`0xF000`).
  - `bootRom_unique_wctl_run_at_0xA7`: exhaustive decision proof over all `256` ROM addresses establishing `isWctlRunWord (bootRomWord a) = true <-> a = 0xA7` (unique `WCTL RUN, R2` tail of `run_image`).
  - `bootRom_unverified_sram_never_fetched`, `bootRom_before_0xA7_never_sets_stall_run`: while `fetch_rom = true`, `pm_fetch` is strictly `false` unless `ctl_stall && stall_run`, and no ROM instruction outside `0xA7` can ever arm `stall_run` — unverified SRAM contents are never fetched!
  - `bootRom_f8_complement_check_iff`, `bootRom_h_comp_executes_f8_guard`: **DR 0013 F8 closure** proving `(comp ^^^ count) + 1 = 0 (mod 256) <-> comp = ~~~count` across all `65,536` `(count, comp)` byte pairs and proving that executing `h_comp` (`PC = 0x7F..0x85`) accepts and sets `R3 = 0x02` (`S_HI`) if and only if `comp == ~count`, branching to `h_nak` (`PC = 0x40`, `NAK = 0x15`) on any corruption.
  - `bootRom_warm_start_verdict_guards_run`, `bootRom_spi_boot_verdict_guards_run_and_halts_on_fail`: symbolic execution of `warm_start` (`PC = 0x9E..0xA3`) and `spi_boot` (`PC = 0xDA..0xE6`) proving that handover to `run_image` (`0xA4`) occurs **if and only if** `word255 != 0x0000` (F1 zero-signature rejection) AND `PM_CRC == 0x0000` (falling back to `uart_entry` `0x09` on warm-start failure and halting at `spi_fail` `0xE7` on SPI failure).
  - `bootRom_run_image_handover_clears_state_and_exits_rom`: proves `run_image` (`PC = 0xA4..0xA7` + stall) clears `R0..R3 = 0`, `Z = 0`, `C = 0` and exits ROM into SRAM at `PC = 0x00`.
- **Direct RTL Z3 Checks (`5` unbounded checks in `formal/smt/boot_rom_safety.smt2`)**:
  - `boot_rom_unique_wctl_run_at_0xA7`, `boot_rom_outside_image_and_spi_fail_halt`, `boot_rom_f8_complement_algebra_and_h_comp_words_exact`, `boot_rom_warm_and_spi_zero_sig_and_crc_guard_words_exact`, `core_fetch_rom_isolates_unverified_sram_pm_fetch`.

### Layer 6 — Assembler-to-Cycle-Table 65,536-Word Equivalence (`formal/lean/Layer6CycleTable.lean` + Stage 3 Verifier)

- **Lean 4 Theorems (`6` public theorems)**:
  - `isaWordCycles_bounds` (`1 <= isaWordCycles w <= 256`), `isaWordCycles_rd_invariant`, `isaWordCycles_eq_2_iff`, `isaWordCycles_eq_9_iff`, `isaWordCycles_gt_9_iff_wait`, `sectionCycles_append`.
- **4-Way Exhaustive 65,536-Word Cross-Check (`formal/verify_spine.py`)**:
  - Evaluates all `65,536` 16-bit instruction words (`0x0000..0xFFFF`) across Lean 4 (`SpineProofs.exportSpineData`), `firmware/tools/asm.py`, `verification/reference_models/isa.py`, and `rtl/protocol_core.v` (Z3 check `core_all_65536_words_rtl_stall_matches_lean_isaWordCycles`), plus re-assembles and audits every word and `.cyclesec` sum across all `33` committed `.cycles.txt` reports under `firmware/build/`.

### Layer 7 — `UIO_OD` Open-Drain Skew Glitch Freedom & Post-Route Gate-Level Equivalence (`formal/lean/Layer7OpenDrain.lean` + `formal/smt/top_uio_open_drain.smt2` + Stage 5 GL LEC)

- **Lean 4 Theorems (`9` public theorems)**:
  - `uio_od_forces_uio_out_zero`, `uio_open_drain_never_drives_high`, `uio_open_drain_low_and_release_exact`, `uio_push_pull_and_input_exact`, `uio_reset_all_high_z`, `uio_od_dominates_dir_boot_rom_scratch_safe`, `uio_od_arbitrary_skew_glitch_free` (under arbitrary independent physical routing delays `(d_out, d_oe)` on `uio_out` and `uio_oe`, an open-drain pin NEVER drives active-high!), `pre_dr0020_unmasked_uio_out_skews_high_glitch` (constructive counterexample proving pre-DR-0020 `uio_out = core_uio_out` glitches high when `d_out > d_oe`), and `top_uo_out_load_crc_mux_isolation`.
- **Direct RTL Z3 Checks (`5` unbounded checks in `formal/smt/top_uio_open_drain.smt2`)**:
  - `top_uio_od_forces_uio_out_low`, `top_uio_open_drain_never_drives_high`, `top_uio_arbitrary_2state_skew_glitch_free`, `top_reset_all_uio_high_z_and_uo_zero`, `top_uo_out_run_phase_isolation_and_load_crc_mux`.
- **Post-Route Gate-Level Sequential Equivalence (`gate_level_equiv`)**:
  - Compares the complete RTL hierarchy (`src/tt_um_2amlogic_protocol_emulator.v` + `rtl/protocol_{core,program_memory,boot_rom}.v`) against the committed LibreLane `8x4` buffered-`A_DOUT` post-route gate-level netlist (`verification/records/post-layout-sdf-regression/artifacts/20261211-204000-8902fe6/tt_um_2amlogic_protocol_emulator.v`, overridable via `--gl-netlist`) synthesized against the IHP PDK functional cell library (`sg13cmos5l_stdcell.v`).
  - Verifies that all CTS clock-tree leaf nets collapse cleanly to `clk` and proves **14 / 14 unbounded sequential equivalence assertions** via `yosys-abc` (`scorr; pdr -a`) covering `uo_out[7:0]`, `uio_out[7:0]`, `uio_oe[7:0]`, and every `RM_IHPSG13_1P_256x16_c2_bm_bist` SRAM macro boundary pin (`A_ADDR`, `A_DIN`, `A_BM`, `A_MEN`, `A_WEN`, `A_REN`, `A_DLY`, `A_BIST_*`).

### Top-Level Cross-Layer Spine Theorems (`formal/SpineProofs.lean`)

- `spine_serial_load_to_sram_execution_exact` (**S.1**): composes Layer 2's `4,097`-edge serial-load shift-in proof with Layer 3's synchronous-SRAM fetch-ahead bisimulation.
- `spine_signed_image_verified_boot_handover` (**S.2**): composes Layer 4's `CRC-16/XMODEM` zero-residue theorem with Layer 5's Boot-ROM `warm_start` / `run_image` handover to SRAM `PC = 0x00`.
- `spine_boot_open_drain_scratch_and_skew_safe` (**S.3**): composes Layer 5's `UIO_DIR` scratch idiom under `UIO_OD = 0xFF` with Layer 7's arbitrary-skew glitch-freedom theorem.
- `spine_p1_p2_algebra_and_stream_invertibility` (**S.4**): composes Layer 6's 9-cycle `WCTL CRC_BYTE` cost with Layer 4's `P1` 8-step fold equivalence and `P2` unbounded stream left-inverse.
- `spine_universal_timing_determinism_and_bounds` (**S.5**): composes Layer 6's `[1, 256]` cycle bounds and `rd`-invariance with Layer 2's relational `no_data_dependent_latency` theorem over `Mem256`.

---

## 4. Negative-Control Mutant-Kill Matrix (`17 / 17` Killed)

`formal/verify_spine.py` includes 17 built-in synthetic hardware, firmware, and gate-level faults spanning every layer of the formal spine. Running `python3 formal/verify_spine.py` sweeps all 17 mutants in isolated temporary directories and requires a **100% kill rate**; passing `--inject-fault <name>` injects a single mutant and exits non-zero (`rc=2`).

| # | Fault Name | Layer | Target | Injected Defect | Killing Proof / Check |
|---|---|---|---|---|---|
| 1 | `alu_sub_carry_flip` | Layer 1 | `rtl/protocol_core.v` | Inverts `SUB` borrow flag (`~sub_diff[8]`) | `core_isa_semantics` (`core_alu_and_shift_and_ldi_mov_exact`) |
| 2 | `shf_clobbers_flag_z` | Layer 1 | `rtl/protocol_core.v` | `SHF` overwrites `flag_z` instead of preserving `Z` | `core_isa_semantics` (`core_alu_and_shift_and_ldi_mov_exact`) |
| 3 | `wait_early_out_on_ui_in` | Layer 2 | `rtl/protocol_core.v` | `WAIT` exits early when `port_ui_in[0] == 1` | `core_latency_miter` (`core_latency_2copy_unbounded_inductive_step`) |
| 4 | `ctl_stall_data_stretch` | Layer 2 | `rtl/protocol_core.v` | `WCTL PM_ADDR` stalls extra cycle when `Rs == 0xFF` | `core_latency_miter` (`core_latency_2copy_unbounded_inductive_step`) |
| 5 | `crc_byte_stall_7` | Layer 2 / 6 | `rtl/protocol_core.v` | `WCTL CRC_BYTE` stalls 7 cycles instead of 8 (`8` total vs `9`) | `core_isa_semantics` (`core_all_65536_words_rtl_stall_matches_lean_isaWordCycles`) |
| 6 | `load_wrap_on_256` | Layer 2 | `rtl/protocol_program_memory.v` | `wr_addr` wraps `255 -> 0` instead of saturating `full` | `program_memory_load` (`pm_256_word_saturation_no_wrap`) |
| 7 | `load_mid_run_reentry` | Layer 2 | `rtl/protocol_program_memory.v` | `mode_pin=1` drops `run_phase` mid-execution | `program_memory_load` (`pm_run_phase_sticky_monotonic`) |
| 8 | `fetch_ahead_missing_prime` | Layer 3 | `rtl/protocol_core.v` | Skips DR 0005 `+1` priming cycle (`fetch_valid <= 1'b1` pre-run) | `core_isa_semantics` (`core_run_entry_priming_and_halt_absorbing`) |
| 9 | `rom_fetch_leaks_pm_fetch` | Layer 3 / 5 | `rtl/protocol_core.v` | Asserts `pm_fetch = 1` while `fetch_rom` is active | `boot_rom_safety` (`core_fetch_rom_isolates_unverified_sram_pm_fetch`) |
| 10 | `p1_crc_mask_off_by_one` | Layer 4 | `rtl/protocol_core.v` | `crc_mask[gi] = (crc_wm1 > gi)` off-by-one width mask | `p1_p2_primitives` (`p1_crc_mask_matches_lean_for_all_widths_1_to_32`) |
| 11 | `p2_stuff_threshold_off_by_one` | Layer 4 | `rtl/protocol_core.v` | Bit-stuffing fires at `line_cnt > N` instead of `== N` | `p1_p2_primitives` (`p2_stuff_run_length_bound_and_stuf_flag_exact`) |
| 12 | `p2_nrzi_toggle_on_one_in_usb` | Layer 4 | `rtl/protocol_core.v` | USB NRZI mode (`01`) toggles on `1` instead of `0` | `p1_p2_primitives` (`p2_nrzi_encode_and_differential_line_out_exact`) |
| 13 | `boot_rom_skip_comp_check` | Layer 5 | `rtl/protocol_boot_rom.v` | Replaces F8 `BNZ h_nak` at `0x83` with `NOP` | Stage 2 ROM 3-way check + `boot_rom_safety` (`boot_rom_f8_complement_algebra_and_h_comp_words_exact`) |
| 14 | `boot_rom_allow_zero_sig` | Layer 5 | `rtl/protocol_boot_rom.v` | Replaces F1 `BZ uart_entry` at `0x9F` with `NOP` | Stage 2 ROM 3-way check + `boot_rom_safety` (`boot_rom_warm_and_spi_zero_sig_and_crc_guard_words_exact`) |
| 15 | `asm_cycle_table_drift` | Layer 6 | `firmware/tools/asm.py` | Drifts `WCTL PM_DATA_LO` cost from `2` cycles to `1` | Stage 3 65,536-word 4-way cycle-table equivalence check (`0xA004`) |
| 16 | `uio_od_drive_high_glitch` | Layer 7 | `src/tt_um_2amlogic_protocol_emulator.v` | Removes `~uio_od` mask on `uio_out` (pre-DR-0020 skew glitch) | `top_uio_open_drain` (`top_uio_od_forces_uio_out_low` & skew check) |
| 17 | `gl_netlist_bit_flip` | Gate-Level | `tt_um_2amlogic_protocol_emulator.v` | Inserts `sg13cmos5l_inv_1` inversion on `uo_out[0]` in routed netlist | Stage 5 `gate_level_equiv` (`yosys-abc scorr; pdr -a` counterexample) |
