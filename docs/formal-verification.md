# Silicon-to-Host Formal Verification Spine (S.1 7-Layer Core + S.2 DR 0027 4-Engine Concurrency)

`sg13cmos5l-protocol-emulator` (`tt_um_2amlogic_protocol_emulator`) ships a machine-checked **8-Layer Silicon-to-Host Formal Verification Spine** bridging high-level protocol algebra, firmware cycle tables, Boot-ROM verification, single-core and 4-engine concurrent RTL execution semantics (`DR 0027`), and IHP SG13CMOS5L gate-level silicon netlists.

"8-Layer" names the silicon-to-host hardware and toolchain chain (Layers 1 to 8, `109` theorems). [Layer 9](#layer-9-epic-880-phase-1--protocol-firmware-timing-tdtd--opposition--passive-listen-harmlessness-formalleanlayer9lean) (`58` theorems across 4 Lean modules) builds on Layers 1–8 to prove protocol-level properties of shipped firmware (10BASE-T frame-body Manchester timing, coupled 2-engine `TD+`/`TD-` differential opposition, and passive-listen unknown-bus harmlessness); no cross-layer hardware theorem (`S.1..S.6`) depends on Layer 9.

Every theorem and hardware proof runs cold with **zero external Lean dependencies (no Mathlib)**, **zero `sorry` (`sorryAx` forbidden)**, **zero custom `axiom`/`constant` declarations**, and **100% synthetic mutant kill verification (`28/28` faults killed)**. A cold `python3 formal/verify_spine.py` run on the merged firmware tree (`e65377b6e`, `2026-12-26`) passed in
**`200.59 s`** on a 16-thread Intel Xeon Platinum 8488C worker with Ubuntu 24.04.5,
Python 3.12.3, Lean 4.37.1, Yosys 0.67+post, ABC 1.01 and Z3 4.16.0.
On 30 December the [routed S.6 formal spine run](../verification/records/formal-spine/records/20261230-194445-ab05c50.md)
proved 69 of 69 equivalence checks (`582` physical output bits) across all six
`RM_IHPSG13_1P_1024x16_c2_bm_bist` SRAM interfaces and external outputs on the
official S.6 post-route netlist (`reference-asrouted.v`, `sha256:7603db69…`),
plus both page-select address-bit negative controls and the `.word`
embedded-data cycle-report audit. It also passed all 50 RTL and 27 PDR
assertions, checked 167 Lean theorems and caught all 28 planted faults
(superseding [S.5](../verification/records/formal-spine/records/20261229-000100-222e0d4.md)). <!-- superseded-ok: the five-memory routed proof, retained for comparison with S.6 -->
The Lean loader and concurrency models cover one 256-word page. RTL benches and
the 16,385-edge replay check page selection, dual-buffer capture and the
response timer.
For a concise one-page judge summary (quoted theorem, proof-chain diagram, and scope boundaries), see [`docs/formal-proofs.md`](formal-proofs.md).

---

## 1. Architecture Overview

```mermaid
flowchart TD
  Fw["Protocol-Firmware Proof Layer (Layer 9 / Epic #880 Phase 1)<br/>10BASE-T All-Payload Manchester Grid + 2-Engine TD+/TD- Opposition + Passive-Listen Harmlessness"]
  Host["Host & Toolchain Layer (Layer 6)<br/>firmware/tools/asm.py + .cycles.txt + isa.py (65,536 words)"]
  Boot["Boot-ROM Verification Layer (Layer 5)<br/>232-word UART F8 Complement + Warm/SPI F1 & CRC-16 Guards"]
  Prim["Hardware Protocol Primitives (Layer 4)<br/>P1 Galois CRC/LFSR Algebra + P2 NRZI & Bit-Stuffing Left-Inverse"]
  Multi["4-Engine Concurrency, Shim & Crossbar Isolation (Layer 8 / DR 0027)<br/>4x Zero-Touch Shims + Disjoint Pin Ownership + Single-Cycle Mailbox + Non-Interference"]
  Fetch["Fetch-Ahead Bisimulation & ROM->SRAM Handover (Layer 3)<br/>DR 0005 +1 Priming Cycle + Zero Branch Bubble + fetch_rom Monotonicity"]
  Timing["Unbounded Timing Determinism & Banked Serial Loader (Layer 2)<br/>Relational 2-Copy Miters over 256-Word SRAMs + 16,385-Edge Shift-In"]
  ISA["16-Opcode ISA Operational Semantics (Layer 1)<br/>NOP..HALT, R0..R3, {Z, C} Borrow/Shift Polarity, Control Space 0x00..0x1F"]
  Pads["Physical Pad & 6-SRAM Gate-Level Silicon (Layer 7 + GL LEC)<br/>DR 0020 UIO_OD Skew Glitch Freedom + 69-Assertion Standard-Cell Sequential Equivalence"]

  Fw --> Multi
  Host --> Boot --> Prim --> Multi --> Fetch --> Timing --> ISA --> Pads
```

| Verification Tier | Engine(s) | Scope | Obligation Count |
|---|---|---|---|
| **Machine-Checked Proof Spine** | Lean 4 (`4.37.1`, standard kernel only) | `formal/SpineProofs.lean` + `formal/lean/Layer1..9*.lean` (`13` files) | **167 public theorems** (`0` `sorry`, `0` custom axioms) |
| **Boot-ROM & Firmware Image Equivalence** | Lean 4 + Python + `asm.py` + `gen_lean_eth10bt.py --check` | Lean `bootRomWord` vs `boot_rom.hex`/RTL/`boot_rom.asm`, and Lean tables vs the two Ethernet images, classifier and supervisor hex files | **256 / 256 Boot-ROM words** + **4 × 256 Layer 9 image words** |
| **Exhaustive Cycle-Table Equivalence** | Lean 4 + `asm.py` + `isa.py` + Yosys/Z3 | Every 16-bit word `0x0000..0xFFFF` (including `0x1A..0x1F`) + all `57` `.cycles.txt` reports | **65,536 / 65,536 words** + **57 firmware reports** |
| **Direct RTL Unbounded Proofs** | Yosys `write_smt2 -wires` + Z3 | `formal/smt/*.smt2` across `protocol_core`, `protocol_engine_shim`, `protocol_program_memory`, `protocol_boot_rom`, 4-engine top | **50 unbounded SMT checks** (`7` suites) |
| **6-SRAM Gate-Level Sequential LEC** | Yosys (`zinit -all`) + `yosys-abc` (`dsec`) | 4-engine RTL vs committed 8×4 post-route `reference-asrouted.v` (`7603db69…`, all 6 SRAMs; `--gl-netlist` overrides) | **69 unbounded sequential port-bundle assertions / 582 output bits** (`24` pad bits + `6 x 93` SRAM pins + CTS clock collapse) |
| **Second-Engine Model Checking** | `rIC3` (IC3) + `ABC pdr` + Yosys `sim` | `verification/formal/no_data_dependent_latency.sv` & `serial_load_latency.sv` | **27 unbounded IC3/PDR assertions + 16,385-edge SRAM shift-in** |
| **Negative-Control Fault Injection** | `formal/verify_spine.py --inject-fault` | Synthetic bugs across Layers 1–8 RTL/tables, Layer 9 Lean firmware proofs & `.hex` images, and gate-level netlist | **28 / 28 mutants killed (100%)** |

---

## 2. Reproduction Commands

Required tools on `$PATH`: `python3` (`>= 3.9`), `lean` (Lean 4), `yosys`, `yosys-abc`, and `z3`. `ric3` is optional (Stage 6 prints explicitly whether `rIC3` ran alongside `ABC pdr`). No local IHP PDK checkout is required: when `PDK_ROOT` is unset and no local `sg13cmos5l_stdcell.v` is present, `formal/verify_spine.py` automatically fetches the single Apache-2.0 cell library file `sg13cmos5l_stdcell.v` at pinned `IHP-Open-PDK e73adb4045731ddec21634146d536380057f6a26` into `$TMPDIR` and verifies its SHA-256 (`485945f1b167…`).

From the repository root:

```bash
# Run the complete Formal Spine (all 167 Lean theorems + RTL/GL/PDR + 28/28 mutant sweep)
python3 formal/verify_spine.py

# Partial check: skip the Lean 4 kernel rebuild, run all RTL/gate-level/PDR & 20 non-Lean mutant checks
python3 formal/verify_spine.py --quick

# Check that the Layer 9 Lean tables match the four committed firmware images
python3 formal/tools/gen_lean_eth10bt.py --check

# Force clean-machine pinned stdcell fetch (ignores any ambient local PDK install)
python3 formal/verify_spine.py --fetch-stdcell

# Write a machine-readable JSON verification report
python3 formal/verify_spine.py --json-out /tmp/spine_report.json

# Verify sequential equivalence against an explicit post-route 4-engine gate-level netlist
python3 formal/verify_spine.py --gl-netlist path/to/reference-asrouted.v

# List all 28 registered synthetic faults
python3 formal/verify_spine.py --list-faults

# Verify that injecting any individual fault causes a deterministic kill (exits rc=2)
python3 formal/verify_spine.py --inject-fault crossbar_skip_steal_clear
python3 formal/verify_spine.py --inject-fault eth_10bt_p_halfbit_off_by_one
python3 formal/verify_spine.py --inject-fault eth_10bt_align_wait_off_by_one
python3 formal/verify_spine.py --inject-fault classifier_supervisor_grants_bus_pin

# Run unit and integration self-tests
python3 scripts/test_verify_spine.py -v
python3 verification/test_formal_529_gates.py -v
```

---

## 3. Layer-by-Layer Proof Inventory

### Layer 1 — 16-Opcode ISA Operational Semantics (`formal/lean/Layer1Isa.lean` + `formal/smt/core_isa_semantics.smt2`)

Models the complete 265-bit architectural and control-space state of unmodified `rtl/protocol_core.v` (`4 x 8`-bit GPRs `R0..R3`, `flag_z`, `flag_c`, `pc`, `fetch_valid`, `waiting`, `wait_cnt`, `halted`, `ctl_stall`, `stall_pmrd`, `stall_run`, `stall_rd`, `rom_exit`, DR 0012 control registers, and DR 0015 `P1`/`P2` engines).

- **Lean 4 Theorems (`16` public theorems)**:
  - `decode_encode_roundtrip`, `encode_decode_roundtrip`, `opcode_exhaustive_16`
  - `regfile_read_write_same`, `regfile_read_write_other`
  - `step_add_semantics`, `step_sub_borrow_semantics` (DR 0001 borrow polarity `C = (a < b)`)
  - `step_logic_preserves_flag_c` (`AND`, `OR`, `XOR` update `Z`, preserve `C`)
  - `step_shf_preserves_flag_z` (`SHF` writes `C`, preserves `Z`)
  - `step_in_reserved_port11_noop`, `step_out_reserved_port01_noop`
  - `rctl_unassigned_or_writeonly_reads_zero`, `wctl_unassigned_or_readonly_is_1cycle_noop`
  - `step_halt_enters_halted`, `halted_is_absorbing`, `halted_Run_absorbing`
- **Direct RTL Z3 Checks (`13` unbounded checks in `formal/smt/core_isa_semantics.smt2`)**:
  - `core_reset_clears_all_265_bits`, `core_run_entry_priming_plus1_cycle_exact`, `core_op_nop_ldi_mov_semantics`, `core_op_add_sub_borrow_semantics`, `core_op_logic_preserves_c_and_shf_preserves_z`, `core_op_in_out_and_reserved_port_noops`, `core_op_branches_and_halt_absorbing`, `core_rctl_mux_all_256_indices_exact`, `core_pm_strobes_and_2cycle_stall_entry_exact`, `core_stall_completion_pmrd_and_run_exact`, `core_wait_and_crc_byte_stall_countdown_exact`, `core_unassigned_wctl_preserves_all_state`, `core_all_65536_words_rtl_stall_matches_lean_isaWordCycles`.

### Layer 2 — Unbounded `no_data_dependent_latency` & Banked Serial Load Shift-In (`formal/lean/Layer2LatencyLoad.lean` + `formal/smt/core_latency_miter.smt2` + `formal/smt/program_memory_load.smt2`)

- **Lean 4 Theorems (`17` public theorems)**:
  - `timingProj_coreStep_eq`, `no_data_dependent_latency_relational`, `no_data_dependent_latency_trace`, `no_data_dependent_latency_over_mem256`
  - `isaWordCycles_pos`, `isaWordCycles_le_256`, `wait_stall_countdown_trajectory`, `crc_byte_retires_in_9_cycles`, `ctl_two_retires_in_2_cycles`, `single_cycle_retires_immediately`
  - `loader_load_run_mutex`, `loader_run_phase_monotonic`, `loader_post_reset_mode_low_enters_run`, `loader_post_reset_mode_high_enters_load`, `loader_mid_word_discard_on_mode_drop`, `loader_saturation_blocks_writes_and_wrap`, `loader_4097_edge_full_mem256_exact`
- **Direct RTL Z3 Checks (`12` unbounded checks + Second-Engine IC3/PDR)**:
  - `formal/smt/core_latency_miter.smt2` (`4` relational 2-copy self-composition miter checks on `rtl/protocol_core.v`).
  - `formal/smt/program_memory_load.smt2` (`8` unbounded inductive checks on `rtl/protocol_program_memory.v`, including `pm_banked_unselected_holds_state_steady` for DR 0027 `load_en` bank isolation).

### Layer 3 — Fetch-Ahead `+1` Priming Bisimulation & ROM->SRAM Handover (`formal/lean/Layer3FetchAhead.lean`)

- **Lean 4 Theorems (`12` public theorems)**:
  - `run_entry_priming_cycle_exact`, `second_run_cycle_executes_addr0`, `jmp_zero_branch_bubble`, `bz_zero_branch_bubble`, `bnz_zero_branch_bubble`
  - `syncSram_lockstep_asyncIdeal`, `fetchAhead_bisimulates_asyncMachine_shifted_by_1` (unbounded bisimulation between synchronous-read SRAM + fetch-ahead core and ideal 0-wait async-read DR 0001 machine shifted by 1 cycle)
  - `rom_exit_sticky_true`, `rom_exit_rises_iff_stall_run`, `serial_loaded_bypasses_boot_rom`, `fetch_rom_monotonic_at_most_once`, `wctl_run_two_cycle_handover_to_sram`

### Layer 4 — `P1` Galois CRC Algebra & `P2` NRZI/Bit-Stuffing Stream Invertibility (`formal/lean/Layer4Primitives.lean` + `formal/smt/p1_p2_primitives.smt2`)

- **Lean 4 Theorems (`17` public theorems)** & **Direct RTL Z3 Checks (`6` unbounded checks)**:
  - `P1`: `W`-bit mask invariance, `CRC_BYTE` == 8 `CRC_BIT` steps (normal MSB-first & reflected LSB-first), $\text{GF}(2)$ XOR linearity, check values for all 6 shipped CRC standards (`CRC-5/USB`, `CRC-16/USB`, `CRC-16/XMODEM`, `CRC-15/CAN`, `CRC-8/MAXIM`, `CRC-32`), and `crc16Words_append_trailer_zero_iff`.
  - `P2`: NRZI bijection (`01`, `10`, `00`), bit-stuffing run-length bounds, and unbounded stream left-inverse `p2_unstuff_nrziDecode_encode_stream_id`:
    $$\forall \text{bits} : \text{List Bool},\quad \text{p2UnstuffStream}(\text{nrziDecodeStream}(\text{p2EncodeStream}(\text{bits}))) = \text{bits}.$$

### Layer 5 — Boot-ROM Count-Complement & CRC Safety (`formal/lean/Layer5BootRom.lean` + `formal/smt/boot_rom_safety.smt2`)

- **Lean 4 Theorems (`10` public theorems)** & **Direct RTL Z3 Checks (`5` unbounded checks)**:
  - Embeds all `232` words of `rtl/protocol_boot_rom.v` (`0x00..0xE7`), proving unique `WCTL RUN` at `0xA7`, `pm_fetch == false` prior to `WCTL RUN` stall, DR 0013 F8 complement guard `(comp ^^^ count) + 1 = 0 (mod 256) <-> comp = ~~~count` (`h_comp` `0x7F..0x85`), and `word255 != 0x0000` (F1) + `PM_CRC == 0x0000` guards across `warm_start`, `spi_boot` (`spi_fail -> HALT`), and `run_image`.

### Layer 6 — Assembler-to-Cycle-Table 65,536-Word Equivalence (`formal/lean/Layer6CycleTable.lean` + Stage 3 Verifier)

- **Lean 4 Theorems (`6` public theorems)** + **Exhaustive 65,536-Word 4-Way Cross-Check**:
  - Verifies 100% agreement across all `65,536` 16-bit instruction words (`0x0000..0xFFFF`, including DR 0027 1-cycle `WCTL`/`RCTL 0x1A..0x1F`) across Lean 4, `firmware/tools/asm.py`, `verification/reference_models/isa.py`, and `rtl/protocol_core.v` + `rtl/protocol_engine_shim.v`, plus all `57` committed `.cycles.txt` reports under `firmware/build/`.

### Layer 7 — `UIO_OD` Open-Drain Skew Glitch Freedom (`formal/lean/Layer7OpenDrain.lean` + `formal/smt/top_uio_open_drain.smt2`)

- **Lean 4 Theorems (`9` public theorems)** & **Direct RTL Z3 Checks (`5` unbounded checks)**:
  - `uio_od_forces_uio_out_low`, `uio_open_drain_never_drives_high_bitwise`, `uio_od_arbitrary_skew_glitch_free`, `pre_dr0020_unmasked_uio_out_skews_high_glitch`, `uio_reset_all_pins_high_z`, `uio_od_dominates_dir_boot_rom_scratch_safe`, `top_uo_out_run_isolation_and_load_crc_readout`.

### Layer 8 (DR 0027 S.2) — 4-Engine Concurrency, Zero-Touch Shim, Disjoint Crossbar & Non-Interference (`formal/lean/Layer8MultiEngine.lean` + `formal/smt/multi_engine_dr0027.smt2`)

Proves safety, lockstep equivalence, privilege isolation, and timing non-interference across the 4 concurrent ISA engines (`Engines 0..3`, `4 x RM_IHPSG13_1P_1024x16_c2_bm_bist` = `1,024 x 16` bits SRAM) on the `8x4` die while keeping `rtl/protocol_core.v` **100% byte-identical**.

- **Lean 4 Theorems (`16` public theorems + `S.6` cross-layer composition theorem)**:
  - **Zero-Touch `protocol_engine_shim.v` Lockstep & `OP_LDI` Equivalence**:
    - `shim_reset_matches_core_reset`, `shim_lockstep_inductive_invariant`: proves `shimExecuting == coreExecuting` and `shimStep == timingProj (coreStep ...)` across all reachable states, opcodes, stalls, and phase transitions.
    - `shim_no_intercept_during_pm_data_hi_stall`: proves that during a `PM_DATA_HI` 2-cycle data-return stall — even when SRAM data equals `16'h921D` (`RCTL R0, MBOX_DATA` encoding!) — `ext_rctl_valid = false`, `core_instr_word = raw_instr_word`, and `{0x92, 0x1D}` is latched cleanly without popping the mailbox.
    - `shim_rctl_ext_op_ldi_1cycle_semantics`, `shim_wctl_ext_1cycle_snoop_semantics`: proves 1-cycle `OP_LDI` substitution and 1-cycle `WCTL` snooping for `0x1A..0x1F` with `Z`, `C`, and stalls untouched.
  - **Contention-Free Disjoint Pin Crossbar & 4-Engine Open-Drain Skew Safety**:
    - `reset_masks_disjoint`, `pinMaskStealWrite_preserves_disjoint`, `pinMaskTrace_reachable_always_disjoint`: inductive reachability proof that $\forall i \neq j,\ (\text{uo\_mask}_i \ \& \ \text{uo\_mask}_j) = 0 \land (\text{uio\_mask}_i \ \& \ \text{uio\_mask}_j) = 0$ holds at reset and across every arbitrary sequence of `PIN_UO_MASK`/`PIN_UIO_MASK` writes.
    - `reset_single_core_observational_equivalence`: proves 100% single-core observational pad equivalence under reset masks (`0xFF, 0, 0, 0`).
    - `disjoint_crossbar_equals_per_engine_pad_mux`, `multi_engine_uio_od_arbitrary_skew_glitch_free`: proves pre-pad crossbar combining equals per-engine DR 0020 pad muxing and preserves arbitrary-skew open-drain glitch freedom across all 4 engines.
  - **Supervisor, Mailbox & Banked Loader Isolation**:
    - `non_supervisor_isolation_and_eng0_always_enabled`: secondary engines `1..3` cannot mutate `eng_run_mask`, `cfg_target_eng`, `uo_masks`, `uio_masks`, or `sec_sw_loaded`, and `eng_run_mask[0]` stays `1` permanently.
    - `mailbox_simultaneous_pop_and_write_preserves_new_byte`: simultaneous `RCTL MBOX_DATA` pop and incoming `WCTL MBOX_DATA` latches the highest-priority writer's byte (`0 > 1 > 2 > 3`) with `mbox_valid = true`.
    - `banked_serial_load_unselected_bank_invariant`: unselected SRAM banks (`load_en = false`) hold shift register, bit counter, write pointer, `pm_crc`, and `Mem256` completely invariant.
  - **Unbounded Inter-Engine Timing Non-Interference**:
    - `inter_engine_timing_non_interference_step`, `inter_engine_unbounded_trace_non_interference`: proves across all `n : Nat` clock cycles that Engine `i`'s `PC`, `timingProj`, `shim` state, and SRAM fetch trajectory depend **only** on its own `256 x 16` SRAM program and enable schedule, with **zero timing perturbation** from peer engines `j != i`, peer SRAM traffic, crossbar mask steals, or `MBOX_DATA`/`MBOX_STATUS` traffic.
- **Direct RTL Z3 Checks (`9` unbounded checks in `formal/smt/multi_engine_dr0027.smt2`)**:
  - `dr0027_reset_postconditions_and_shim_alignment`
  - `dr0027_all_4_shims_lockstep_executing_inductive`
  - `dr0027_shim_pm_data_hi_921D_safe_and_op_ldi_1cycle_exact`
  - `dr0027_disjoint_pin_masks_inductive_invariant`
  - `dr0027_default_reset_masks_single_core_equivalence`
  - `dr0027_4engine_crossbar_per_engine_mux_equiv_and_od_skew_glitch_free`
  - `dr0027_non_supervisor_write_isolation_and_eng0_sticky_enable`
  - `dr0027_mailbox_simultaneous_pop_and_incoming_write_preserves_new_byte`
  - `dr0027_inter_engine_timing_non_interference_2copy_miter` (2-copy relational self-composition miter over the full 4-engine RTL top!)
- **5-SRAM Gate-Level Sequential Equivalence (`Stage 5`)**:
  - Proves **`58 / 58` unbounded sequential equivalence port-bundle assertions (`489` physical output bits)** (`3` top-level `uo_out`/`uio_out`/`uio_oe` pad buses + `5 x 11 = 55` SRAM macro boundary port bundles across `u_prog_mem.u_sram`, `u_eng{1..3}_pm.u_sram` and `u_ext.u_sram`, plus CTS clock-tree collapse verification) via `yosys` (`zinit -all`) + `yosys-abc` (`dsec -F 1 -r -m`) using `sg13cmos5l_stdcell.v`. By default, Stage 5 checks directly against the committed 8×4 post-route netlist `verification/records/librelane-gds-signoff-check/artifacts/20261230-182120-be9d350/reference-asrouted.v` (`sha256:9f4a8933…`), which contains all `5` `RM_IHPSG13_1P_1024x16_c2_bm_bist` SRAM macros (`--gl-netlist` overrides the target netlist; the `-D__librelane__` Yosys synthesis path remains only as a fallback if pointed at an older netlist with fewer SRAM macros than the RTL).

### Layer 9 (Epic #880, Phase 1) — Protocol-Firmware Timing, `TD+`/`TD-` Opposition & Passive-Listen Harmlessness (`formal/lean/Layer9*.lean`)

Proves machine-checked theorems directly about shipped firmware images executing on the Lean 4 operational model of Layers 1, 2, 3, 4, 7, and 8 (`58` public theorems across `4` files). While cocotb and 3-corner SDF simulation check real post-route delays on a **small finite set of concrete frames**, Layer 9 universally quantifies over **all $2^{8k}$ possible payload byte sequences** for every valid payload-table length $0 \le k \le 107$ (`148 + k < 256`). For passive listening, the crossbar theorem allows arbitrary classifier
pin, mailbox and SRAM behavior under the listening-window supervisor conditions.

- **Committed Firmware Image Tables (`formal/lean/Layer9Eth10btImage.lean`, `2` public theorems)**:
  - Generated from `eth_10bt_{p,n}.hex`, `classify_rules.hex` and `supervisor.hex` in `firmware/build/`. Lint and Stage 2b check generator freshness, and `exportSpineData` compares all four padded 256-word tables word for word.
  - Theorems: `eth10btP_table_starts_with_0x55`, `eth10btN_starts_with_idle_level`.
- **End-to-End `eth_10bt_p` Manchester Frame Timing (`formal/lean/Layer9FirmwareTiming.lean`, `26` public theorems)**:
  - **Chunk & Algebra Theorems**: `ff8_eq_allOnes`, `fwRun_add`, `fwLine_add`, `manchesterBits_length`, `manchesterBits_append`, `manchesterBits_byteBits`, `bytesBitsLsb_append`, `manchesterBits_halfbit_grid`, `manchesterBits_transition_on_3cycle_grid`, `manchesterBits_midbit_transition`, `prologue_sync15` (`0x00..0x0A`, 15 cycles), `prologue_setup24` (`0x0B..0x22`, 24 cycles), `prologue39` (39-cycle prologue holding `TD+ = 0` and seeding P1 IEEE 802.3 CRC-32), `tail7` (`0x23..0x28`, 6 cycles), `head7` (`0x29..0x51`, 42 cycles including the 2-cycle `RCTL PM_DATA_HI` table read), `fcs_head` (`0x52..0x54`, 3 cycles), `fcs_loop_lo` (`0x55..0x6C`, 24 cycles), `fcs_loop_hi` (`0x6D..0x84`, 24 cycles), `fcs_loop` (`0x55..0x84`, 48 cycles), `fcs_end` (`0x85..0x87`, 3 cycles), `eth10btFrameBits_length`, `fcs_all32` (`0x52..0x87`, 198 cycles emitting bit 7 of the final payload octet plus all 32 complemented IEEE 802.3 CRC-32 FCS bits), and `payload_loop` (structural induction over arbitrary payload tables).
  - **Whole-Frame, Instantiation & Physical-SRAM Bridge Theorems**:
    - `eth10btP_frame_manchester_grid_and_midbit`: for any 256-word memory whose code words `0..147` equal `eth_10bt_p.hex` and any payload table `table : List (BitVec 16)` (`148 + table.length < 256`) of non-zero-high-byte words (`w[15:8] ≠ 0`, e.g. `LDI R0, byte`) terminated by `0x0000`, `fwLine` across the `48 * (table.length + 5)`-cycle frame body equals `manchesterBits (eth10btFrameBits table)`, every transition satisfies `(t + 1) % 3 = 0` (3-cycle half-bit grid = 50 ns at 60 MHz; 100 ns bit, 10 Mbit/s), and every bit `i < 8 * (table.length + 5)` has a mandatory mid-bit transition `bodyLine[6*i + 2]? ≠ bodyLine[6*i + 3]?`.
    - `eth10btP_committed_image_frame_theorem`: instantiates the quantified theorem on the committed 67-word `eth_10bt_p.hex` UDP frame table (`72` total octets = `576` bits = `3,456` frame-body cycles after the `39`-cycle prologue).
    - `eth10btP_syncSram_frame_bridge`: bridges `fwRun` (the 0-wait `port_uo_out` model with quiescent pins) directly to the physical synchronous-SRAM + fetch-ahead `syncSramRun` model shifted by DR 0005's `+1` priming cycle, for arbitrary power-up SRAM output latch `latch0`.
- **Coupled Two-Engine Complementary `TD+` / `TD-` Differential Outputs (`formal/lean/Layer9Eth10btComplement.lean`, `20` public theorems)**:
  - **Engine 1 (`eth_10bt_n`) Waveform Theorems**: `fwUioLine_add`, `manchesterBitBar_eq_map_not`, `manchesterBitsBar_append`, `manchesterBitsBar_eq_map_not`, `n_prologue_setup24`, `n_tail7`, `n_head7`, `n_fcs_head`, `n_fcs_loop_lo`, `n_fcs_loop_hi`, `n_fcs_loop`, `n_fcs_end`, `n_fcs_all32`, `n_payload_loop` (including P1 `CRC_CFG = 0x7F` hardware readout inversion).
  - **Coupled Two-Engine Phase Alignment & Top-Level Differential Opposition**:
    - `twoEngineRun_add`, `twoEngine_startup16_phase_lock`: models `TwoEngineTopState` (`SupervisorState` + Engine 0 & Engine 1 `sramShimEngineStep` with exact single-port `pm_re ? pm_addr : fetch_addr` SRAM mux + DR 0027 crossbar + DR 0020 pad logic) from post-load `run_phase = true` reset (`t = 0`), proving that Engine 0's `+1` priming cycle + crossbar setup + `WCTL ENG_CTRL, 0x03` (cycle 11) + `WAIT 4` (cycles 12..16) phase-locks Engine 0 (`pc = 0x0B`) and Engine 1 (`+1` priming on cycle 12 + `0x00..0x03` on cycles 13..16 -> `pc = 0x04`, `uio_dir = 0x01`) onto `send_frame` at cycle `t = 16`.
    - `sramShimEngineStep_body_step`, `twoEngineRun_body_lockstep`: closed-PC-region (`[11..147]` on Engine 0, `[4..140]` on Engine 1) synchronous-SRAM + `protocol_engine_shim` lockstep invariant requiring no opcode restriction on payload table words.
    - `eth10bt_two_engine_complementary_all_payloads`, `eth10bt_committed_images_complementary_frame`: proves across all `k < 48 * (table.length + 5)` frame-body cycles (`t = 41 .. 40 + 48 * (table.length + 5)` from reset; `3,456` cycles on the committed image pair) and all payload tables that `topTdPlus` (`uo_out[0]`) emits `manchesterBits (eth10btFrameBits table)`, `topTdMinus` (`uio_out[0]`) satisfies `topTdMinus = !topTdPlus`, and `topTdMinusOe` (`uio_oe[0]`) is `true`.
- **Passive-Listen Unknown-Bus Harmlessness (`formal/lean/Layer9PassiveListen.lean`, `10` public theorems)**:
  - **DR 0027 / DR 0030 Crossbar Pin-Mask Guarantee**: `classifier_zero_bus_mask_zero_contribution`, `classifier_zero_mask_all_uio_independent`, `dr0030_listening_phase_bus_pins_undriven`, `nonzero_bus_mask_can_drive_bus_counterexample` — proves that while Engine 1's `PIN_UIO_MASK` clears `0xF0` (`CLASSIFIER_UIO_MASK = 0x00`), Engine 1's `(port_uio_out, uio_dir, uio_od)` state contributes identically `0` to `uio_oe[7:4]` and `uio_out[7:4]` for every program and pin input, keeping `uio[7:4]` undriven (`uio_oe[7:4] = 0`) across SPI boot (`UIO_DIR = 0x0B` on `uio[3:0]`) and the listening phase.
  - **Slot-1 configuration**: `classifyRules_slot1_supervisor_configuration` proves the committed `supervisor.hex` preserves the target, run mask and pin masks throughout the Slot-1 load. Both physical pin traces (`UI_IN` and `UIO_IN`) are arbitrary from pin release through the post-CRC start. On reaching the CRC-success PC (`0xA6`), the proof executes the Engine 1 start from the resulting core and supervisor state. `classifyRules_slot1_listening_bus_undriven` proves high-Z on `uio[7:4]` for the committed `classify_rules.hex` image selected for Slot 1 in proposed DR 0033. During listening, Engine 0 issues no supervisor control writes and keeps its own bus-nibble direction and open-drain bits clear. Every classifier transition is allowed, including arbitrary SRAM writes. The cold SPI boot and a concrete WS2812 exchange are tested on RTL by `test_cold_spi_flash_boot_with_supervisor_and_classify_rules`.
  - **Instruction-level guarantee**: `passive_program_syncSramRun_never_drives_uio` and `passive_program_secondary_engine_never_drives_uio` use immutable code. They prove all-cycle register and pad invariants for images whose words satisfy `isPassiveUioWord`. `classifyRules_initial_image_audit` checks that the shipped Slot-1 words satisfy that predicate and contain `PM_DATA_LO` writes at `0x2F`, `0x48` and `0x6F`. Mutable SRAM can change future fetched instructions, so the deployed listening result uses the crossbar guarantee.
- **Explicit Scope Boundaries of Layer 9**:
  - Frame-body timing and `TD+`/`TD-` opposition cover preamble, SFD, payload, and 32-bit FCS (`0x00..0x87` in `eth_10bt_p`, `0x00..0x80` in `eth_10bt_n`); post-FCS `TP_IDL` and the ~14 ms inter-frame gap remain outside the frame-body theorems.
  - Proofs hold on the digital operational model (`60 MHz` = `6` cycles/bit arithmetic timebase, 10 Mbit/s); physical standard-cell/interconnect delays and external 10BASE-T RC filter analog levels remain covered by 3-corner SDF and SPICE verification.

---

## 4. Negative-Control Mutant-Kill Matrix (`28 / 28` Killed)

For the 5 `lean_proof` mutants (`#23–#27`), `formal/verify_spine.py` requires the changed image table to compile, then rebuilds every module on an import path from the requested target to the image. A Lean error at the expected obligation counts as a kill. Missing imports, signals and unrelated diagnostics fail verification. The half-bit regression targets the complement module through the timing import. At the mutated address, the timing proof confirms that `WAIT 0` advances to the next instruction in one cycle without changing the pad level. `WAIT 1` fails that check.

| # | Fault Name | Layer | Target | Injected Defect | Killing Proof / Check |
|---|---|---|---|---|---|
| 1 | `alu_sub_carry_flip` | Layer 1 | `rtl/protocol_core.v` | Inverts `SUB` borrow flag (`~sub_diff[8]`) | `core_isa_semantics` |
| 2 | `shf_clobbers_flag_z` | Layer 1 | `rtl/protocol_core.v` | `SHF` overwrites `flag_z` instead of preserving `Z` | `core_isa_semantics` |
| 3 | `wait_early_out_on_ui_in` | Layer 2 | `rtl/protocol_core.v` | `WAIT` exits early when `port_ui_in[0] == 1` | `core_latency_miter` |
| 4 | `ctl_stall_data_stretch` | Layer 2 | `rtl/protocol_core.v` | `WCTL PM_ADDR` stalls extra cycle when `Rs == 0xFF` | `core_latency_miter` |
| 5 | `crc_byte_stall_7` | Layer 2 / 6 | `rtl/protocol_core.v` | `WCTL CRC_BYTE` stalls 7 cycles instead of 8 | `core_isa_semantics` |
| 6 | `load_wrap_on_1024` | Layer 2 | `rtl/protocol_program_memory.v` | `wr_addr` wraps `1023 -> 0` instead of saturating `full` | `program_memory_load` |
| 7 | `load_mid_run_reentry` | Layer 2 | `rtl/protocol_program_memory.v` | `mode_pin=1` drops `run_phase` mid-execution | `program_memory_load` |
| 8 | `fetch_ahead_missing_prime` | Layer 3 | `rtl/protocol_core.v` | Skips DR 0005 `+1` priming cycle (`fetch_valid <= 1'b1`) | `core_isa_semantics` |
| 9 | `rom_fetch_leaks_pm_fetch` | Layer 3 / 5 | `rtl/protocol_core.v` | Asserts `pm_fetch = 1` while `fetch_rom` is active | `boot_rom_safety` |
| 10 | `p1_crc_mask_off_by_one` | Layer 4 | `rtl/protocol_core.v` | `crc_mask[gi] = (crc_wm1 > gi)` off-by-one width mask | `p1_p2_primitives` |
| 11 | `p2_stuff_threshold_off_by_one` | Layer 4 | `rtl/protocol_core.v` | Bit-stuffing fires at `line_cnt > N` instead of `== N` | `p1_p2_primitives` |
| 12 | `p2_nrzi_toggle_on_one_in_usb` | Layer 4 | `rtl/protocol_core.v` | USB NRZI mode (`01`) toggles on `1` instead of `0` | `p1_p2_primitives` |
| 13 | `boot_rom_skip_comp_check` | Layer 5 | `rtl/protocol_boot_rom.v` | Replaces F8 `BNZ h_nak` at `0x83` with `NOP` | Stage 2 ROM check + `boot_rom_safety` |
| 14 | `boot_rom_allow_zero_sig` | Layer 5 | `rtl/protocol_boot_rom.v` | Replaces F1 `BZ uart_entry` at `0x9F` with `NOP` | Stage 2 ROM check + `boot_rom_safety` |
| 15 | `asm_cycle_table_drift` | Layer 6 | `firmware/tools/asm.py` | Drifts `WCTL PM_DATA_LO` cost from `2` cycles to `1` | Stage 3 65,536-word cycle-table check |
| 16 | `uio_od_drive_high_glitch` | Layer 7 | `src/tt_um_2amlogic_protocol_emulator.v` | Removes `~uio_od` mask on `uio_out` (pre-DR-0020 skew glitch) | `top_uio_open_drain` |
| 17 | `crossbar_skip_steal_clear` | Layer 8 | `src/tt_um_2amlogic_protocol_emulator.v` | Skips atomic `& ~eng0_wdata` steal-clear on `uo_mask_0` | `multi_engine_dr0027` (`dr0027_disjoint_pin_masks_inductive_invariant`) |
| 18 | `shim_intercept_during_pm_stall` | Layer 8 | `rtl/protocol_engine_shim.v` | Omits `!ctl_stall` from `shim_executing` (`0x921D` read bug) | `multi_engine_dr0027` (`dr0027_all_4_shims_lockstep_executing_inductive`) |
| 19 | `non_supervisor_eng_ctrl_write` | Layer 8 | `src/tt_um_2amlogic_protocol_emulator.v` | Allows secondary Engine 1 to write supervisor `ENG_CTRL`/masks | `multi_engine_dr0027` (`dr0027_non_supervisor_write_isolation_and_eng0_sticky_enable`) |
| 20 | `mailbox_pop_clobbers_simultaneous_write` | Layer 8 | `src/tt_um_2amlogic_protocol_emulator.v` | `mbox_clr_0` overrides simultaneous incoming `mbox_w*` byte | `multi_engine_dr0027` (`dr0027_mailbox_simultaneous_pop_and_incoming_write_preserves_new_byte`) |
| 21 | `eth_10bt_p_hex_word_drift` | Layer 9 | `firmware/build/eth_10bt_p.hex` | Changes payload table word `0x94` (`0x1055 -> 0x1005`) | Stage 2b `eth_10bt` image & generator cross-check |
| 22 | `eth_10bt_n_hex_word_drift` | Layer 9 | `firmware/build/eth_10bt_n.hex` | Changes code word `0x00` (`0x1000 -> 0x1001`) | Stage 2b `eth_10bt` image & generator cross-check |
| 23 | `eth_10bt_p_halfbit_off_by_one` | Layer 9 | Timing import of `Layer9Eth10btComplement.lean` | Replaces bit-4 `NOP` at `0x45` (`0x0000`) with `WAIT 1` (`0xB001`), slipping off the 3-cycle half-bit grid | Lean 4 kernel rejects `Layer9FirmwareTiming.lean` (`head7` / `eth10btP_frame_manchester_grid_and_midbit`) |
| 24 | `eth_10bt_p_missing_midbit_transition` | Layer 9 | `Layer9Eth10btImage.lean -> Layer9FirmwareTiming.lean` | Replaces bit-0 mid-bit `OUT UO_OUT, R0` at `0x2C` (`0xA200`) with `OUT UO_OUT, R1` (`0xA600`), omitting mid-bit transition | Lean 4 kernel rejects `Layer9FirmwareTiming.lean` (`head7` / `eth10btP_frame_manchester_grid_and_midbit`) |
| 25 | `eth_10bt_n_polarity_flip` | Layer 9 | `Layer9Eth10btImage.lean -> Layer9Eth10btComplement.lean` | Replaces `eth_10bt_n` `OUT UIO_OUT, R1` at `0x1C` (`0xA700`) with `OUT UIO_OUT, R0` (`0xA300`), breaking `TD+`/`TD-` opposition | Lean 4 kernel rejects `Layer9Eth10btComplement.lean` (`n_tail7` / `eth10bt_two_engine_complementary_all_payloads`) |
| 26 | `eth_10bt_align_wait_off_by_one` | Layer 9 | `Layer9Eth10btImage.lean -> Layer9Eth10btComplement.lean` | Replaces post-`ENG_CTRL` `WAIT 4` at `0x0A` (`0xB004`) with `WAIT 3` (`0xB003`), desynchronizing `TD+` and `TD-` by 1 cycle | Lean rejects `prologue_sync15` in the timing import of the complement proof |
| 27 | `classifier_supervisor_grants_bus_pin` | Layer 9 | `supervisor.hex` table → `Layer9PassiveListen.lean` | Changes the actual Slot-1 release command (`0x24: LDI R3, 0x00 → LDI R3, 0x40`) to give Engine 1 W2 | Lean rejects the initial UIO mask in the loader invariant |
| 28 | `gl_netlist_bit_flip` | Gate-Level | `5-SRAM gate-level netlist` | Inserts `sg13cmos5l_inv_1` inversion on `uo_out[0]` | Stage 5 `gate_level_equiv` (`58`-bundle / `489`-bit ABC `dsec`) |
