-- SPDX-License-Identifier: Apache-2.0
/-
  formal/lean/Layer8MultiEngine.lean

  Layer 8 (DR 0027 S.2 Extension) of the Silicon-to-Host Formal Spine:
  Four-Engine Concurrent Protocol Architecture (`src/tt_um_2amlogic_protocol_emulator.v`,
  `rtl/protocol_engine_shim.v`, `rtl/protocol_program_memory.v`):
    1. Zero-touch `protocol_engine_shim.v` lockstep invariant (`shim_executing == core.executing`
       across all reachable states, including `PM_DATA_HI` 2-cycle read returning `0x921D`,
       `CRC_BYTE` 8-cycle stall, `WAIT`, `HALT`, and Boot ROM fetch) and 1-cycle `OP_LDI`
       substitution equivalence for `RCTL Rd, 0x1A..0x1F`.
    2. Unbounded Inter-Engine Timing Non-Interference across Engines `0..3` over independent
       `256 x 16` SRAM programs (`Mem256`), peer SRAM traffic, crossbar mask steals, and
       `MBOX_DATA` / `MBOX_STATUS` reads and writes.
    3. Inductive Contention-Free Disjoint Pin Ownership (`PIN_UO_MASK`, `PIN_UIO_MASK`),
       100% single-core observational equivalence at reset, equivalence between the 4-engine
       crossbar and per-engine pad muxing, and preservation of DR 0020 open-drain physical
       transport-skew glitch freedom across all 4 engines.
    4. Supervisor & Mailbox Isolation: non-supervisor engines `1..3` cannot mutate
       `eng_run_mask`, `cfg_target_eng`, `uo_mask`, `uio_mask`, or `SEC_PM_LO`; Engine 0
       bit 0 of `eng_run_mask` is permanently enabled; simultaneous `RCTL MBOX_DATA` pop +
       incoming `WCTL MBOX_DATA` preserves the new byte with `mbox_valid = 1`; and banked
       `MODE=1` serial load (`load_en`) isolates unselected SRAM banks.

  Zero `sorry`, zero custom axioms, zero external dependencies.
-/

import lean.Layer1Isa
import lean.Layer2LatencyLoad
import lean.Layer7OpenDrain

namespace Layer8MultiEngine

open Layer1Isa
open Layer2LatencyLoad
open Layer7OpenDrain

/-! ## Part A: DR 0027 Extended Control-Space Indices (`0x1A..0x1F`) & Shim Model -/

def CTL_ENG_CTRL     : BitVec 8 := 0x1A#8
def CTL_PIN_UO_MASK  : BitVec 8 := 0x1B#8
def CTL_PIN_UIO_MASK : BitVec 8 := 0x1C#8
def CTL_MBOX_DATA    : BitVec 8 := 0x1D#8
def CTL_MBOX_STATUS  : BitVec 8 := 0x1E#8
def CTL_SEC_PM_LO    : BitVec 8 := 0x1F#8

/-- Predicate matching `rtl/protocol_engine_shim.v` line 88: `(imm8 >= 8'h1A) && (imm8 <= 8'h1F)`. -/
def isDr0027ExtIdx (k : BitVec 8) : Bool :=
  (0x1A#8 ≤ k) && (k ≤ 0x1F#8)

/-- State of `rtl/protocol_engine_shim.v` (`fetch_valid, halted, waiting, wait_cnt, ctl_stall`),
    isomorphic to `Layer2LatencyLoad.TimingProj`. -/
abbrev ShimState := TimingProj

@[simp] def shimResetState : ShimState :=
  { fetch_valid := false, halted := false, waiting := false, wait_cnt := 0#8, ctl_stall := false }

/-- `shim_executing` wire (`rtl/protocol_engine_shim.v` line 92). -/
@[simp] def shimExecuting (sh : ShimState) (run_phase : Bool) : Bool :=
  run_phase && sh.fetch_valid && (!sh.halted) && (!sh.waiting) && (!sh.ctl_stall)

/-- Active raw instruction word seen by `protocol_engine_shim.v` (line 74). -/
@[simp] def shimRawExecWord (core_fetch_rom : Bool) (raw_instr_word raw_rom_word : BitVec 16) : BitVec 16 :=
  if core_fetch_rom then raw_rom_word else raw_instr_word

/-- `ext_wctl_valid` strobe (`rtl/protocol_engine_shim.v` line 93). -/
def shimExtWctlValid (sh : ShimState) (run_phase core_fetch_rom : Bool)
    (raw_instr_word raw_rom_word : BitVec 16) : Bool :=
  let d := decodeWord (shimRawExecWord core_fetch_rom raw_instr_word raw_rom_word)
  shimExecuting sh run_phase && (d.opcode == OP_OUT) && (d.rs == PORT_UI_IN) && isDr0027ExtIdx d.imm8

/-- `ext_rctl_valid` strobe (`rtl/protocol_engine_shim.v` line 94). -/
def shimExtRctlValid (sh : ShimState) (run_phase core_fetch_rom : Bool)
    (raw_instr_word raw_rom_word : BitVec 16) : Bool :=
  let d := decodeWord (shimRawExecWord core_fetch_rom raw_instr_word raw_rom_word)
  shimExecuting sh run_phase && (d.opcode == OP_IN) && (d.rs == PORT_UO_OUT) && isDr0027ExtIdx d.imm8

/-- `ldi_sub_word` (`{OP_LDI, rd, 2'b00, ext_ctl_rdata}`, line 97). -/
def shimLdiSubWord (rd : BitVec 2) (ext_rdata : BitVec 8) : BitVec 16 :=
  encodeWord { opcode := OP_LDI, rd := rd, rs := 0#2, imm8 := ext_rdata }

/-- `core_instr_word` and `core_rom_word` outputs of `protocol_engine_shim.v` (lines 99-100). -/
def shimCoreWords (sh : ShimState) (run_phase core_fetch_rom : Bool)
    (raw_instr_word raw_rom_word : BitVec 16) (ext_rdata : BitVec 8) : BitVec 16 × BitVec 16 :=
  let d := decodeWord (shimRawExecWord core_fetch_rom raw_instr_word raw_rom_word)
  let rctl_v := shimExtRctlValid sh run_phase core_fetch_rom raw_instr_word raw_rom_word
  let sub := shimLdiSubWord d.rd ext_rdata
  let c_instr := if rctl_v && (!core_fetch_rom) then sub else raw_instr_word
  let c_rom   := if rctl_v && core_fetch_rom then sub else raw_rom_word
  (c_instr, c_rom)

/-- Sequential clock-edge transition of `rtl/protocol_engine_shim.v` (lines 102-139). -/
def shimStep (sh : ShimState) (rst_n run_phase core_fetch_rom : Bool)
    (raw_instr_word raw_rom_word : BitVec 16) : ShimState :=
  coreNextTimingProj sh rst_n run_phase
    (decodeWord (shimRawExecWord core_fetch_rom raw_instr_word raw_rom_word))

/-- Build the `CoreInputs` seen by `protocol_core` downstream of `protocol_engine_shim`. -/
def shimWrappedCoreInputs (sh : ShimState) (c : CoreState)
    (rst_n run_phase : Bool) (raw_instr_word raw_rom_word : BitVec 16)
    (ext_rdata ui_in uio_in : BitVec 8) (pm_crc : BitVec 16) (serial_loaded : Bool) : CoreInputs :=
  let f_rom := coreFetchRom c serial_loaded
  let (ci, cr) := shimCoreWords sh run_phase f_rom raw_instr_word raw_rom_word ext_rdata
  { rst_n         := rst_n
    run_phase     := run_phase
    instr_word    := ci
    rom_word      := cr
    port_ui_in    := ui_in
    port_uio_in   := uio_in
    pm_crc        := pm_crc
    serial_loaded := serial_loaded }

/-! ## Part B: Shim Lockstep, `PM_DATA_HI` Data-Read Safety & `OP_LDI` Equivalence -/

/-- Helper: active `coreExecWord` downstream of `shimWrappedCoreInputs` when `coreFetchRom = false`. -/
private theorem coreExecWord_shimWrapped_sram
    (sh : ShimState) (c : CoreState) (rst_n run_phase : Bool)
    (raw_iw raw_rw : BitVec 16) (ext_rdata ui_in uio_in : BitVec 8)
    (pm_crc : BitVec 16) (serial_loaded : Bool)
    (hsram : coreFetchRom c serial_loaded = false) :
    coreExecWord c (shimWrappedCoreInputs sh c rst_n run_phase raw_iw raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded) =
      (if shimExtRctlValid sh run_phase false raw_iw raw_rw
       then shimLdiSubWord (decodeWord raw_iw).rd ext_rdata
       else raw_iw) := by
  unfold coreExecWord shimWrappedCoreInputs
  dsimp only
  rw [hsram]
  simp [shimCoreWords, shimRawExecWord]

/-- L8.1: At reset, `shimResetState` matches `timingProj coreResetState` identically. -/
theorem shim_reset_matches_core_reset :
    shimResetState = timingProj coreResetState :=
  rfl

private theorem extIdx_ne_pm_data_hi (k : BitVec 8) (hk : isDr0027ExtIdx k = true) :
    (k == CTL_PM_DATA_HI) = false := by
  simp only [isDr0027ExtIdx, Bool.and_eq_true, decide_eq_true_eq] at hk
  apply beq_false_of_ne
  intro h
  rw [h] at hk
  exact absurd hk.1 (by decide)

private theorem coreNextTimingProj_subst_eq
    (t : ShimState) (rst_n run_phase f_rom : Bool)
    (raw_iw raw_rw : BitVec 16) (ext_rdata : BitVec 8) :
    let (ci, cr) := shimCoreWords t run_phase f_rom raw_iw raw_rw ext_rdata
    let sub_exec := if f_rom then cr else ci
    coreNextTimingProj t rst_n run_phase (decodeWord sub_exec) =
    coreNextTimingProj t rst_n run_phase (decodeWord (shimRawExecWord f_rom raw_iw raw_rw)) := by
  cases rst_n
  · simp [coreNextTimingProj]
  · cases run_phase
    · simp [coreNextTimingProj]
    · rcases t with ⟨fv, ha, wa, wc, cs⟩
      cases fv
      · simp [coreNextTimingProj]
      · cases ha
        · cases cs
          · cases wa
            · have hsub_word :
                  (if f_rom then
                    (shimCoreWords ⟨true, false, false, wc, false⟩ true f_rom raw_iw raw_rw ext_rdata).2
                   else
                    (shimCoreWords ⟨true, false, false, wc, false⟩ true f_rom raw_iw raw_rw ext_rdata).1) =
                  (let w := shimRawExecWord f_rom raw_iw raw_rw
                   let d := decodeWord w
                   if (d.opcode == OP_IN) && (d.rs == PORT_UO_OUT) && isDr0027ExtIdx d.imm8
                   then shimLdiSubWord d.rd ext_rdata else w) := by
                cases f_rom <;> simp [shimCoreWords, shimExtRctlValid, shimExecuting, shimRawExecWord]
              dsimp only
              rw [hsub_word]
              generalize shimRawExecWord f_rom raw_iw raw_rw = w
              by_cases hr : ((decodeWord w).opcode == OP_IN && (decodeWord w).rs == PORT_UO_OUT &&
                             isDr0027ExtIdx (decodeWord w).imm8) = true
              · simp only [hr, ↓reduceIte]
                have hdec : decodeWord (shimLdiSubWord (decodeWord w).rd ext_rdata) =
                    { opcode := OP_LDI, rd := (decodeWord w).rd, rs := 0#2, imm8 := ext_rdata } :=
                  decode_encode_roundtrip _
                rw [hdec]
                simp only [Bool.and_eq_true, beq_iff_eq] at hr
                rcases hr with ⟨⟨hop, hrs⟩, hidx⟩
                have hne03 : ((decodeWord w).imm8 == CTL_PM_DATA_HI) = false :=
                  extIdx_ne_pm_data_hi _ hidx
                unfold coreNextTimingProj
                simp [hop, hrs, hne03, OP_LDI, OP_IN, OP_OUT, OP_WAIT, OP_HALT, PORT_UO_OUT, PORT_UI_IN]
              · have hrf : ((decodeWord w).opcode == OP_IN && (decodeWord w).rs == PORT_UO_OUT &&
                            isDr0027ExtIdx (decodeWord w).imm8) = false :=
                  Bool.eq_false_iff.mpr hr
                simp [hrf]
            · simp [coreNextTimingProj]
          · simp [coreNextTimingProj]
        · simp [coreNextTimingProj]

/-- L8.2: Unbounded Inductive Lockstep Theorem for `rtl/protocol_engine_shim.v` —
    If `sh = timingProj c` on cycle `t`, then for ANY `rst_n`, `run_phase`, `raw_instr_word`,
    `raw_rom_word`, `ext_rdata`, `ui_in`, `uio_in`, `pm_crc`, and `serial_loaded`:
    1. `shimExecuting sh run_phase = coreExecuting c run_phase` (exact cycle-for-cycle gate equality), and
    2. `shimStep sh ... = timingProj (coreStep c (shimWrappedCoreInputs ...))` on cycle `t + 1`! -/
theorem shim_lockstep_inductive_invariant
    (sh : ShimState) (c : CoreState)
    (rst_n run_phase : Bool) (raw_iw raw_rw : BitVec 16)
    (ext_rdata ui_in uio_in : BitVec 8) (pm_crc : BitVec 16) (serial_loaded : Bool)
    (hinv : sh = timingProj c) :
    let f_rom := coreFetchRom c serial_loaded
    let inp := shimWrappedCoreInputs sh c rst_n run_phase raw_iw raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded
    shimExecuting sh run_phase = coreExecuting c run_phase ∧
    shimStep sh rst_n run_phase f_rom raw_iw raw_rw = timingProj (coreStep c inp) := by
  subst hinv
  refine ⟨rfl, ?_⟩
  dsimp only [shimWrappedCoreInputs, shimStep]
  rw [timingProj_coreStep_eq]
  dsimp only [coreExecWord]
  exact (coreNextTimingProj_subst_eq (timingProj c) rst_n run_phase
    (coreFetchRom c serial_loaded) raw_iw raw_rw ext_rdata).symm

/-- L8.3: `PM_DATA_HI` 2-Cycle Stall Data-Word Immunity (including `0x921D` = `RCTL R0, MBOX_DATA`) —
    During ANY `ctl_stall = true` cycle (such as the return cycle of `RCTL Rd, PM_DATA_HI` where
    `raw_instr_word` carries arbitrary 16-bit SRAM data like `0x921D`), `shimExecuting = false`,
    `ext_rctl_valid = false`, `ext_wctl_valid = false`, `core_instr_word = raw_instr_word`, and
    `coreStep` latches the unmodified SRAM data word `{raw_instr_word[15:8], raw_instr_word[7:0]}`! -/
theorem shim_no_intercept_during_pm_data_hi_stall
    (c : CoreState) (raw_data raw_rw : BitVec 16)
    (ext_rdata ui_in uio_in : BitVec 8) (pm_crc : BitVec 16) (serial_loaded : Bool)
    (hfv : c.fetch_valid = true) (hnh : c.halted = false)
    (hcs : c.ctl_stall = true) (hpmrd : c.stall_pmrd = true) :
    let sh := timingProj c
    let f_rom := coreFetchRom c serial_loaded
    let inp := shimWrappedCoreInputs sh c true true raw_data raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded
    let c' := coreStep c inp
    shimExecuting sh true = false ∧
    shimExtRctlValid sh true f_rom raw_data raw_rw = false ∧
    shimExtWctlValid sh true f_rom raw_data raw_rw = false ∧
    inp.instr_word = raw_data ∧
    c'.regs.read c.stall_rd = raw_data.extractLsb' 8 8 ∧
    c'.pm_lo = raw_data.extractLsb' 0 8 ∧
    c'.ctl_stall = false := by
  have hexec : shimExecuting (timingProj c) true = false := by
    simp [shimExecuting, timingProj, hcs]
  have hrctl : shimExtRctlValid (timingProj c) true (coreFetchRom c serial_loaded) raw_data raw_rw = false := by
    unfold shimExtRctlValid
    rw [hexec]
    rfl
  have hwctl : shimExtWctlValid (timingProj c) true (coreFetchRom c serial_loaded) raw_data raw_rw = false := by
    unfold shimExtWctlValid
    rw [hexec]
    rfl
  have hiw : (shimWrappedCoreInputs (timingProj c) c true true raw_data raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded).instr_word = raw_data := by
    unfold shimWrappedCoreInputs shimCoreWords
    dsimp only
    rw [hrctl]
    rfl
  have hrst : (shimWrappedCoreInputs (timingProj c) c true true raw_data raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded).rst_n = true := rfl
  have hrp : (shimWrappedCoreInputs (timingProj c) c true true raw_data raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded).run_phase = true := rfl
  refine ⟨hexec, hrctl, hwctl, hiw, ?_, ?_, ?_⟩
  · unfold coreStep
    rw [hrst, hrp, hfv, hnh, hcs, hpmrd, hiw]
    dsimp only
    cases h0 : (c.stall_rd == 0#2) <;> cases h1 : (c.stall_rd == 1#2) <;>
    cases h2 : (c.stall_rd == 2#2) <;> simp [RegFile.read, RegFile.write, h0, h1, h2]
  · unfold coreStep
    rw [hrst, hrp, hfv, hnh, hcs, hpmrd, hiw]
    rfl
  · unfold coreStep
    rw [hrst, hrp, hfv, hnh, hcs]
    rfl

/-- L8.4: Zero-Core-Change `OP_LDI` Substitution Semantics for `RCTL Rd, 0x1A..0x1F` —
    When an engine executes `RCTL Rd, k` (`0x1A <= k <= 0x1F`) from SRAM (`fetch_rom = false`),
    `protocol_engine_shim` + unmodified `protocol_core` writes `regs[Rd] = ext_rdata` in **1 cycle**,
    preserves `flag_z`, `flag_c`, `waiting = false`, `ctl_stall = false`, `halted = false`,
    asserts `pm_we = false` and `pm_re = false`, and advances `pc` to `pc + 1`! -/
theorem shim_rctl_ext_op_ldi_1cycle_semantics
    (c : CoreState) (rd : BitVec 2) (k ext_rdata ui_in uio_in : BitVec 8)
    (raw_rw pm_crc : BitVec 16) (serial_loaded : Bool)
    (hk : isDr0027ExtIdx k = true)
    (hsram : coreFetchRom c serial_loaded = false)
    (hfv : c.fetch_valid = true) (hnh : c.halted = false)
    (hnw : c.waiting = false) (hncs : c.ctl_stall = false) :
    let raw_iw := encodeWord { opcode := OP_IN, rd := rd, rs := PORT_UO_OUT, imm8 := k }
    let sh := timingProj c
    let inp := shimWrappedCoreInputs sh c true true raw_iw raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded
    let c' := coreStep c inp
    shimExtRctlValid sh true false raw_iw raw_rw = true ∧
    c'.regs = c.regs.write rd ext_rdata ∧
    c'.flag_z = c.flag_z ∧
    c'.flag_c = c.flag_c ∧
    c'.pc = c.pc + 1#8 ∧
    c'.waiting = false ∧
    c'.ctl_stall = false ∧
    c'.halted = false ∧
    corePmWe c inp = false ∧
    corePmRe c inp = false := by
  let raw_iw := encodeWord { opcode := OP_IN, rd := rd, rs := PORT_UO_OUT, imm8 := k }
  have hdec_raw : decodeWord raw_iw = { opcode := OP_IN, rd := rd, rs := PORT_UO_OUT, imm8 := k } :=
    decode_encode_roundtrip _
  have hdec_ldi : decodeWord (shimLdiSubWord rd ext_rdata) =
      { opcode := OP_LDI, rd := rd, rs := 0#2, imm8 := ext_rdata } :=
    decode_encode_roundtrip _
  have hrctl : shimExtRctlValid (timingProj c) true false raw_iw raw_rw = true := by
    unfold shimExtRctlValid shimExecuting shimRawExecWord
    simp [hdec_raw, timingProj, hfv, hnh, hnw, hncs, hk]
  let inp := shimWrappedCoreInputs (timingProj c) c true true raw_iw raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded
  have hexec_w : coreExecWord c inp = shimLdiSubWord rd ext_rdata := by
    show coreExecWord c (shimWrappedCoreInputs (timingProj c) c true true raw_iw raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded) = _
    rw [coreExecWord_shimWrapped_sram _ _ _ _ _ _ _ _ _ _ _ hsram, hrctl, hdec_raw]
    rfl
  have hrst : inp.rst_n = true := rfl
  have hrp : inp.run_phase = true := rfl
  have hna : coreNextAddr c inp = c.pc + 1#8 := by
    unfold coreNextAddr
    rw [hexec_w, hdec_ldi]
    simp [hrp, hfv, hnh, hnw, hncs, OP_LDI, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, OP_OUT, OP_IN]
  have hwe : corePmWe c inp = false := by
    unfold corePmWe; rw [hexec_w, hdec_ldi]; simp [OP_LDI, OP_OUT]
  have hre : corePmRe c inp = false := by
    unfold corePmRe; rw [hexec_w, hdec_ldi]; simp [OP_LDI, OP_IN]
  have hstep : coreStep c inp =
      { c with pc := c.pc + 1#8, fetch_valid := true, regs := c.regs.write rd ext_rdata } := by
    unfold coreStep
    rw [hexec_w, hdec_ldi, hna]
    simp [hrst, hrp, hfv, hnh, hnw, hncs, OP_LDI, OP_NOP, OP_OUT, OP_IN]
  change shimExtRctlValid (timingProj c) true false raw_iw raw_rw = true ∧
    (coreStep c inp).regs = c.regs.write rd ext_rdata ∧
    (coreStep c inp).flag_z = c.flag_z ∧
    (coreStep c inp).flag_c = c.flag_c ∧
    (coreStep c inp).pc = c.pc + 1#8 ∧
    (coreStep c inp).waiting = false ∧
    (coreStep c inp).ctl_stall = false ∧
    (coreStep c inp).halted = false ∧
    corePmWe c inp = false ∧
    corePmRe c inp = false
  rw [hstep]
  exact ⟨hrctl, rfl, rfl, rfl, rfl, hnw, hncs, hnh, hwe, hre⟩

/-- L8.5: `WCTL k, Rs` (`0x1A..0x1F`) 1-Cycle Snoop Semantics —
    When an engine executes `WCTL k, Rs` (`0x1A <= k <= 0x1F`, where `Rs` is encoded in `rd`
    bits `[11:10]`), `shimExtWctlValid = true`, `pm_we = false`, `ctl_stall = false`,
    `waiting = false`, `regs`, `flag_z`, and `flag_c` stay untouched, and `pc` advances to
    `pc + 1` in 1 cycle! -/
theorem shim_wctl_ext_1cycle_snoop_semantics
    (c : CoreState) (rs_field : BitVec 2) (k ext_rdata ui_in uio_in : BitVec 8)
    (raw_rw pm_crc : BitVec 16) (serial_loaded : Bool)
    (hk : isDr0027ExtIdx k = true)
    (hsram : coreFetchRom c serial_loaded = false)
    (hfv : c.fetch_valid = true) (hnh : c.halted = false)
    (hnw : c.waiting = false) (hncs : c.ctl_stall = false) :
    let raw_iw := encodeWord { opcode := OP_OUT, rd := rs_field, rs := PORT_UI_IN, imm8 := k }
    let sh := timingProj c
    let inp := shimWrappedCoreInputs sh c true true raw_iw raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded
    let c' := coreStep c inp
    shimExtWctlValid sh true false raw_iw raw_rw = true ∧
    shimExtRctlValid sh true false raw_iw raw_rw = false ∧
    c'.regs = c.regs ∧
    c'.flag_z = c.flag_z ∧
    c'.flag_c = c.flag_c ∧
    c'.pc = c.pc + 1#8 ∧
    c'.waiting = false ∧
    c'.ctl_stall = false ∧
    corePmWe c inp = false := by
  let raw_iw := encodeWord { opcode := OP_OUT, rd := rs_field, rs := PORT_UI_IN, imm8 := k }
  have hdec_raw : decodeWord raw_iw = { opcode := OP_OUT, rd := rs_field, rs := PORT_UI_IN, imm8 := k } :=
    decode_encode_roundtrip _
  have hwctl : shimExtWctlValid (timingProj c) true false raw_iw raw_rw = true := by
    unfold shimExtWctlValid shimExecuting shimRawExecWord
    simp [hdec_raw, timingProj, hfv, hnh, hnw, hncs, hk]
  have hrctl : shimExtRctlValid (timingProj c) true false raw_iw raw_rw = false := by
    unfold shimExtRctlValid shimRawExecWord
    simp [hdec_raw, OP_OUT, OP_IN]
  let inp := shimWrappedCoreInputs (timingProj c) c true true raw_iw raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded
  have hexec_w : coreExecWord c inp = raw_iw := by
    show coreExecWord c (shimWrappedCoreInputs (timingProj c) c true true raw_iw raw_rw ext_rdata ui_in uio_in pm_crc serial_loaded) = _
    rw [coreExecWord_shimWrapped_sram _ _ _ _ _ _ _ _ _ _ _ hsram, hrctl]
    rfl
  have hrst : inp.rst_n = true := rfl
  have hrp : inp.run_phase = true := rfl
  have hk_not_core :
      (k == CTL_UIO_DIR) = false ∧ (k == CTL_UIO_OD) = false ∧ (k == CTL_PM_ADDR) = false ∧
      (k == CTL_PM_DATA_HI) = false ∧ (k == CTL_PM_DATA_LO) = false ∧ (k == CTL_RUN) = false ∧
      (k == CTL_CRC_CFG) = false ∧ (k == CTL_CRC_POLY) = false ∧ (k == CTL_CRC_STATE) = false ∧
      (k == CTL_CRC_BIT) = false ∧ (k == CTL_CRC_BYTE) = false ∧ (k == CTL_LINE_CFG) = false ∧
      (k == CTL_LINE_PUT) = false := by
    simp only [isDr0027ExtIdx, Bool.and_eq_true, decide_eq_true_eq] at hk
    refine ⟨?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;>
    (apply beq_false_of_ne; intro h; rw [h] at hk; exact absurd hk.1 (by decide))
  rcases hk_not_core with ⟨h0, h1, h2, h3, h4, h5, h10, h11, h12, h13, h14, h16, h17⟩
  have hna : coreNextAddr c inp = c.pc + 1#8 := by
    unfold coreNextAddr
    rw [hexec_w, hdec_raw]
    simp [hrp, hfv, hnh, hnw, hncs, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, OP_IN,
      PORT_UI_IN, PORT_UO_OUT, h4, h5, h14]
  have hwe : corePmWe c inp = false := by
    unfold corePmWe; rw [hexec_w, hdec_raw]; simp [h4]
  have hstep : coreStep c inp = { c with pc := c.pc + 1#8, fetch_valid := true } := by
    unfold coreStep
    rw [hexec_w, hdec_raw, hna]
    simp [hrst, hrp, hfv, hnh, hnw, hncs, OP_OUT, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB,
      OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, PORT_UI_IN, PORT_UO_OUT, PORT_UIO_OUT,
      h0, h1, h2, h3, h4, h5, h10, h11, h12, h13, h14, h16, h17]
  change shimExtWctlValid (timingProj c) true false raw_iw raw_rw = true ∧
    shimExtRctlValid (timingProj c) true false raw_iw raw_rw = false ∧
    (coreStep c inp).regs = c.regs ∧
    (coreStep c inp).flag_z = c.flag_z ∧
    (coreStep c inp).flag_c = c.flag_c ∧
    (coreStep c inp).pc = c.pc + 1#8 ∧
    (coreStep c inp).waiting = false ∧
    (coreStep c inp).ctl_stall = false ∧
    corePmWe c inp = false
  rw [hstep]
  exact ⟨hwctl, hrctl, rfl, rfl, rfl, rfl, hnw, hncs, hwe⟩

/-! ## Part C: Contention-Free Disjoint Pin Crossbar & 4-Engine Open-Drain Glitch Freedom -/

/-- Four 8-bit per-engine pin ownership masks (`uo_mask_0..3` or `uio_mask_0..3`). -/
structure PinMasks4 where
  m0 : BitVec 8
  m1 : BitVec 8
  m2 : BitVec 8
  m3 : BitVec 8
  deriving DecidableEq, Repr

/-- Hardware reset mask configuration (`Engine 0 = 0xFF`, `Engines 1..3 = 0x00`). -/
@[simp] def resetPinMasks : PinMasks4 :=
  { m0 := 0xFF#8, m1 := 0x00#8, m2 := 0x00#8, m3 := 0x00#8 }

/-- Pairwise bitwise disjointness invariant across all 6 engine pairs `(i < j)`. -/
def masksDisjoint (p : PinMasks4) : Prop :=
  (p.m0 &&& p.m1) = 0x00#8 ∧
  (p.m0 &&& p.m2) = 0x00#8 ∧
  (p.m0 &&& p.m3) = 0x00#8 ∧
  (p.m1 &&& p.m2) = 0x00#8 ∧
  (p.m1 &&& p.m3) = 0x00#8 ∧
  (p.m2 &&& p.m3) = 0x00#8

/-- Atomic steal-and-assign update (`WCTL PIN_UO_MASK` / `WCTL PIN_UIO_MASK`, lines 551-562). -/
def pinMaskStealWrite (p : PinMasks4) (target : BitVec 2) (wdata : BitVec 8) : PinMasks4 :=
  { m0 := if target == 0#2 then wdata else p.m0 &&& (~~~wdata)
    m1 := if target == 1#2 then wdata else p.m1 &&& (~~~wdata)
    m2 := if target == 2#2 then wdata else p.m2 &&& (~~~wdata)
    m3 := if target == 3#2 then wdata else p.m3 &&& (~~~wdata) }

/-- Arbitrary sequence of supervisor mask writes `[(target, wdata), ...]`. -/
def pinMaskTrace (p : PinMasks4) : List (BitVec 2 × BitVec 8) → PinMasks4
  | [] => p
  | (t, w) :: rest => pinMaskTrace (pinMaskStealWrite p t w) rest

/-- 4-engine crossbar OR-of-ANDs mux (`src/tt_um_2amlogic_protocol_emulator.v` lines 655-673). -/
def crossbarMux (p : PinMasks4) (v0 v1 v2 v3 : BitVec 8) : BitVec 8 :=
  (v0 &&& p.m0) ||| (v1 &&& p.m1) ||| (v2 &&& p.m2) ||| (v3 &&& p.m3)

def multiUioOut (p : PinMasks4) (out0 out1 out2 out3 od0 od1 od2 od3 : BitVec 8) : BitVec 8 :=
  padUioOut (crossbarMux p out0 out1 out2 out3) (crossbarMux p od0 od1 od2 od3)

def multiUioOe (p : PinMasks4)
    (out0 out1 out2 out3 dir0 dir1 dir2 dir3 od0 od1 od2 od3 : BitVec 8) : BitVec 8 :=
  padUioOe
    (crossbarMux p out0 out1 out2 out3)
    (crossbarMux p dir0 dir1 dir2 dir3)
    (crossbarMux p od0 od1 od2 od3)

/-- L8.6: At reset, `resetPinMasks` satisfies pairwise bitwise disjointness. -/
theorem reset_masks_disjoint : masksDisjoint resetPinMasks :=
  ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩

private theorem bv8_and_not_disjoint_left (a w : BitVec 8) :
    w &&& (a &&& ~~~w) = 0x00#8 := by
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  simp only [BitVec.getLsbD_and, BitVec.getLsbD_not, hi, decide_true, Bool.true_and, BitVec.getLsbD_zero]
  cases (w.getLsbD i) <;> cases (a.getLsbD i) <;> rfl

private theorem bv8_and_not_disjoint_right (a w : BitVec 8) :
    (a &&& ~~~w) &&& w = 0x00#8 := by
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  simp only [BitVec.getLsbD_and, BitVec.getLsbD_not, hi, decide_true, Bool.true_and, BitVec.getLsbD_zero]
  cases (w.getLsbD i) <;> cases (a.getLsbD i) <;> rfl

private theorem bv8_and_not_preserves_disjoint (a b w : BitVec 8) (h : (a &&& b) = 0x00#8) :
    (a &&& ~~~w) &&& (b &&& ~~~w) = 0x00#8 := by
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  have hi0 : (a &&& b).getLsbD i = false := by rw [h]; simp
  simp only [BitVec.getLsbD_and] at hi0
  simp only [BitVec.getLsbD_and, BitVec.getLsbD_not, hi, decide_true, Bool.true_and, BitVec.getLsbD_zero]
  cases ha : a.getLsbD i <;> cases hb : b.getLsbD i <;> simp_all

private theorem bv2_cases (t : BitVec 2) :
    t = 0#2 ∨ t = 1#2 ∨ t = 2#2 ∨ t = 3#2 := by
  rcases t with ⟨⟨v, hv⟩⟩
  have : v = 0 ∨ v = 1 ∨ v = 2 ∨ v = 3 := by omega
  rcases this with rfl | rfl | rfl | rfl
  · left; rfl
  · right; left; rfl
  · right; right; left; rfl
  · right; right; right; rfl

/-- L8.7: Inductive Step for Disjoint Pin Ownership —
    Every `WCTL PIN_UO_MASK` / `WCTL PIN_UIO_MASK` write for ANY target engine `target ∈ 0..3`
    and ANY 8-bit mask `wdata` preserves `masksDisjoint` across all 6 engine pairs! -/
theorem pinMaskStealWrite_preserves_disjoint
    (p : PinMasks4) (target : BitVec 2) (wdata : BitVec 8)
    (hd : masksDisjoint p) :
    masksDisjoint (pinMaskStealWrite p target wdata) := by
  rcases hd with ⟨h01, h02, h03, h12, h13, h23⟩
  rcases bv2_cases target with rfl | rfl | rfl | rfl <;>
  unfold pinMaskStealWrite masksDisjoint <;>
  simp only [beq_self_eq_true, ↓reduceIte]
  · exact ⟨bv8_and_not_disjoint_left p.m1 wdata,
           bv8_and_not_disjoint_left p.m2 wdata,
           bv8_and_not_disjoint_left p.m3 wdata,
           bv8_and_not_preserves_disjoint p.m1 p.m2 wdata h12,
           bv8_and_not_preserves_disjoint p.m1 p.m3 wdata h13,
           bv8_and_not_preserves_disjoint p.m2 p.m3 wdata h23⟩
  · refine ⟨bv8_and_not_disjoint_right p.m0 wdata,
            bv8_and_not_preserves_disjoint p.m0 p.m2 wdata h02,
            bv8_and_not_preserves_disjoint p.m0 p.m3 wdata h03,
            bv8_and_not_disjoint_left p.m2 wdata,
            bv8_and_not_disjoint_left p.m3 wdata,
            bv8_and_not_preserves_disjoint p.m2 p.m3 wdata h23⟩
  · refine ⟨bv8_and_not_preserves_disjoint p.m0 p.m1 wdata h01,
            bv8_and_not_disjoint_right p.m0 wdata,
            bv8_and_not_preserves_disjoint p.m0 p.m3 wdata h03,
            bv8_and_not_disjoint_right p.m1 wdata,
            bv8_and_not_preserves_disjoint p.m1 p.m3 wdata h13,
            bv8_and_not_disjoint_left p.m3 wdata⟩
  · refine ⟨bv8_and_not_preserves_disjoint p.m0 p.m1 wdata h01,
            bv8_and_not_preserves_disjoint p.m0 p.m2 wdata h02,
            bv8_and_not_disjoint_right p.m0 wdata,
            bv8_and_not_preserves_disjoint p.m1 p.m2 wdata h12,
            bv8_and_not_disjoint_right p.m1 wdata,
            bv8_and_not_disjoint_right p.m2 wdata⟩

/-- L8.8: Unbounded Reachability Theorem for Disjoint Pin Ownership —
    From `resetPinMasks`, EVERY finite trace of supervisor mask writes `writes` produces
    pairwise disjoint masks (`masksDisjoint (pinMaskTrace resetPinMasks writes)`). -/
theorem pinMaskTrace_reachable_always_disjoint (writes : List (BitVec 2 × BitVec 8)) :
    masksDisjoint (pinMaskTrace resetPinMasks writes) := by
  have hgen : ∀ p, masksDisjoint p → masksDisjoint (pinMaskTrace p writes) := by
    induction writes with
    | nil => intro p hp; exact hp
    | cons hd tl ih =>
      intro p hp
      exact ih (pinMaskStealWrite p hd.1 hd.2) (pinMaskStealWrite_preserves_disjoint p hd.1 hd.2 hp)
  exact hgen resetPinMasks reset_masks_disjoint

/-- L8.9: 100% Observational Single-Core Equivalence at Reset —
    With `resetPinMasks` (`Engine 0 = 0xFF`, `Engines 1..3 = 0x00`), the 4-engine crossbar
    drives `core_uo_out = out0`, `multiUioOut = padUioOut uio0 od0`, and
    `multiUioOe = padUioOe uio0 dir0 od0` regardless of peer engine outputs `1..3`! -/
theorem reset_single_core_observational_equivalence
    (uo0 uo1 uo2 uo3 uio0 uio1 uio2 uio3 dir0 dir1 dir2 dir3 od0 od1 od2 od3 : BitVec 8) :
    crossbarMux resetPinMasks uo0 uo1 uo2 uo3 = uo0 ∧
    multiUioOut resetPinMasks uio0 uio1 uio2 uio3 od0 od1 od2 od3 = padUioOut uio0 od0 ∧
    multiUioOe resetPinMasks uio0 uio1 uio2 uio3 dir0 dir1 dir2 dir3 od0 od1 od2 od3 =
      padUioOe uio0 dir0 od0 := by
  have hmux : ∀ a b c d : BitVec 8, crossbarMux resetPinMasks a b c d = a := by
    intro a b c d
    apply BitVec.eq_of_getLsbD_eq
    intro i hi
    simp only [crossbarMux, resetPinMasks, BitVec.getLsbD_or, BitVec.getLsbD_and]
    have hff : (0xFF#8).getLsbD i = true := by
      have : i = 0 ∨ i = 1 ∨ i = 2 ∨ i = 3 ∨ i = 4 ∨ i = 5 ∨ i = 6 ∨ i = 7 := by omega
      rcases this with rfl | rfl | rfl | rfl | rfl | rfl | rfl | rfl <;> decide
    have h00 : (0x00#8).getLsbD i = false := by simp
    simp [hff, h00]
  refine ⟨hmux uo0 uo1 uo2 uo3, ?_, ?_⟩
  · unfold multiUioOut
    rw [hmux, hmux]
  · unfold multiUioOe
    rw [hmux, hmux, hmux]

/-- L8.10: Disjoint Crossbar Algebraic Equivalence to Per-Engine Pad Muxing —
    Whenever `masksDisjoint p`, pre-pad crossbar combining followed by DR 0020's single pad
    equation (`multiUioOut` / `multiUioOe`) is bit-for-bit identical to applying `padUioOut`
    and `padUioOe` independently inside each engine `0..3` and muxing the pad outputs by `p`! -/
theorem disjoint_crossbar_equals_per_engine_pad_mux
    (p : PinMasks4)
    (out0 out1 out2 out3 dir0 dir1 dir2 dir3 od0 od1 od2 od3 : BitVec 8)
    (hd : masksDisjoint p) :
    multiUioOut p out0 out1 out2 out3 od0 od1 od2 od3 =
      crossbarMux p
        (padUioOut out0 od0) (padUioOut out1 od1)
        (padUioOut out2 od2) (padUioOut out3 od3) ∧
    multiUioOe p out0 out1 out2 out3 dir0 dir1 dir2 dir3 od0 od1 od2 od3 =
      crossbarMux p
        (padUioOe out0 dir0 od0) (padUioOe out1 dir1 od1)
        (padUioOe out2 dir2 od2) (padUioOe out3 dir3 od3) := by
  rcases hd with ⟨h01, h02, h03, h12, h13, h23⟩
  constructor <;>
  (apply BitVec.eq_of_getLsbD_eq; intro i hi)
  · have d01 : (p.m0 &&& p.m1).getLsbD i = false := by rw [h01]; simp
    have d02 : (p.m0 &&& p.m2).getLsbD i = false := by rw [h02]; simp
    have d03 : (p.m0 &&& p.m3).getLsbD i = false := by rw [h03]; simp
    have d12 : (p.m1 &&& p.m2).getLsbD i = false := by rw [h12]; simp
    have d13 : (p.m1 &&& p.m3).getLsbD i = false := by rw [h13]; simp
    have d23 : (p.m2 &&& p.m3).getLsbD i = false := by rw [h23]; simp
    simp only [BitVec.getLsbD_and] at d01 d02 d03 d12 d13 d23
    simp only [multiUioOut, padUioOut, crossbarMux, BitVec.getLsbD_and, BitVec.getLsbD_or,
      BitVec.getLsbD_not, hi, decide_true, Bool.true_and]
    cases hm0 : p.m0.getLsbD i <;> cases hm1 : p.m1.getLsbD i <;>
    cases hm2 : p.m2.getLsbD i <;> cases hm3 : p.m3.getLsbD i <;>
    simp_all
  · have d01 : (p.m0 &&& p.m1).getLsbD i = false := by rw [h01]; simp
    have d02 : (p.m0 &&& p.m2).getLsbD i = false := by rw [h02]; simp
    have d03 : (p.m0 &&& p.m3).getLsbD i = false := by rw [h03]; simp
    have d12 : (p.m1 &&& p.m2).getLsbD i = false := by rw [h12]; simp
    have d13 : (p.m1 &&& p.m3).getLsbD i = false := by rw [h13]; simp
    have d23 : (p.m2 &&& p.m3).getLsbD i = false := by rw [h23]; simp
    simp only [BitVec.getLsbD_and] at d01 d02 d03 d12 d13 d23
    simp only [multiUioOe, padUioOe, crossbarMux, BitVec.getLsbD_and, BitVec.getLsbD_or,
      BitVec.getLsbD_not, hi, decide_true, Bool.true_and]
    cases hm0 : p.m0.getLsbD i <;> cases hm1 : p.m1.getLsbD i <;>
    cases hm2 : p.m2.getLsbD i <;> cases hm3 : p.m3.getLsbD i <;>
    simp_all

/-- L8.11: 4-Engine Crossbar Transport-Skew Open-Drain Glitch Freedom —
    Across arbitrary time-varying 4-engine mask/output/dir/od traces and arbitrary independent
    physical routing delays `(d_out, d_oe)` on `uio_out` and `uio_oe`, whenever effective
    `uio_od(t - d_out)[i] = 1` on pin `i < 8`, the physical pad NEVER sees `uio_out[i] = 1`
    and `uio_oe[i] = 1` simultaneously! -/
theorem multi_engine_uio_od_arbitrary_skew_glitch_free
    (maskTr : Nat → PinMasks4)
    (out0Tr out1Tr out2Tr out3Tr dir0Tr dir1Tr dir2Tr dir3Tr od0Tr od1Tr od2Tr od3Tr : Nat → BitVec 8)
    (t d_out d_oe i : Nat) (hi : i < 8)
    (hod : (crossbarMux (maskTr (t - d_out))
              (od0Tr (t - d_out)) (od1Tr (t - d_out))
              (od2Tr (t - d_out)) (od3Tr (t - d_out))).getLsbD i = true) :
    let uio_out_t := (multiUioOut (maskTr (t - d_out))
                        (out0Tr (t - d_out)) (out1Tr (t - d_out)) (out2Tr (t - d_out)) (out3Tr (t - d_out))
                        (od0Tr (t - d_out))  (od1Tr (t - d_out))  (od2Tr (t - d_out))  (od3Tr (t - d_out))).getLsbD i
    let uio_oe_t  := (multiUioOe (maskTr (t - d_oe))
                        (out0Tr (t - d_oe)) (out1Tr (t - d_oe)) (out2Tr (t - d_oe)) (out3Tr (t - d_oe))
                        (dir0Tr (t - d_oe)) (dir1Tr (t - d_oe)) (dir2Tr (t - d_oe)) (dir3Tr (t - d_oe))
                        (od0Tr (t - d_oe))  (od1Tr (t - d_oe))  (od2Tr (t - d_oe))  (od3Tr (t - d_oe))).getLsbD i
    !(uio_out_t && uio_oe_t) = true := by
  exact uio_od_arbitrary_skew_glitch_free
    (fun k => crossbarMux (maskTr k) (out0Tr k) (out1Tr k) (out2Tr k) (out3Tr k))
    (fun k => crossbarMux (maskTr k) (dir0Tr k) (dir1Tr k) (dir2Tr k) (dir3Tr k))
    (fun k => crossbarMux (maskTr k) (od0Tr k) (od1Tr k) (od2Tr k) (od3Tr k))
    t d_out d_oe i hi hod

/-! ## Part D: Supervisor Isolation, Single-Cycle Mailbox & Banked Serial Load -/

/-- Supervisor architectural registers (`ENG_CTRL`, `PIN_UO_MASK`, `PIN_UIO_MASK`, `sec_sw_loaded`). -/
structure SupervisorState where
  eng_run_mask    : BitVec 4
  cfg_target_eng  : BitVec 2
  uo_masks        : PinMasks4
  uio_masks       : PinMasks4
  sec_sw_loaded_1 : Bool
  sec_sw_loaded_2 : Bool
  sec_sw_loaded_3 : Bool
  deriving DecidableEq, Repr

@[simp] def supervisorResetState : SupervisorState :=
  { eng_run_mask    := 0x1#4
    cfg_target_eng  := 0#2
    uo_masks        := resetPinMasks
    uio_masks       := resetPinMasks
    sec_sw_loaded_1 := false
    sec_sw_loaded_2 := false
    sec_sw_loaded_3 := false }

/-- Top-level supervisor state transition (`src/tt_um_2amlogic_protocol_emulator.v` lines 161-165 & 543-570). -/
def supervisorStep (sup : SupervisorState) (rst_n : Bool)
    (eng0_wctl : Bool) (eng0_addr eng0_wdata : BitVec 8)
    (_peer_wctls : List (Bool × BitVec 8 × BitVec 8)) : SupervisorState :=
  if !rst_n then
    supervisorResetState
  else
    let sec_cmd := eng0_wctl && (eng0_addr == CTL_SEC_PM_LO)
    let we1 := sec_cmd && (sup.cfg_target_eng == 1#2) && (!sup.eng_run_mask.getLsbD 1)
    let we2 := sec_cmd && (sup.cfg_target_eng == 2#2) && (!sup.eng_run_mask.getLsbD 2)
    let we3 := sec_cmd && (sup.cfg_target_eng == 3#2) && (!sup.eng_run_mask.getLsbD 3)
    let sup1 : SupervisorState :=
      { sup with
        sec_sw_loaded_1 := sup.sec_sw_loaded_1 || we1
        sec_sw_loaded_2 := sup.sec_sw_loaded_2 || we2
        sec_sw_loaded_3 := sup.sec_sw_loaded_3 || we3 }
    if !eng0_wctl then
      sup1
    else if eng0_addr == CTL_ENG_CTRL then
      { sup1 with
        cfg_target_eng := eng0_wdata.extractLsb' 4 2
        eng_run_mask   := if !eng0_wdata.getLsbD 7
                          then (eng0_wdata.extractLsb' 1 3) ++ 1#1
                          else sup.eng_run_mask }
    else if eng0_addr == CTL_PIN_UO_MASK then
      { sup1 with uo_masks := pinMaskStealWrite sup.uo_masks sup.cfg_target_eng eng0_wdata }
    else if eng0_addr == CTL_PIN_UIO_MASK then
      { sup1 with uio_masks := pinMaskStealWrite sup.uio_masks sup.cfg_target_eng eng0_wdata }
    else
      sup1

/-- L8.12: Non-Supervisor Write Isolation & Permanent Supervisor Enable (`eng_run_mask[0] == 1`) —
    1. When `eng0_wctl = false`, arbitrary `WCTL 0x1A..0x1F` attempts by Engines `1..3` leave
       `SupervisorState` 100% invariant!
    2. Across EVERY `supervisorStep` (reset or Engine 0 write), `eng_run_mask[0] = true` is
       inductively preserved (Engine 0 can never disable itself!). -/
theorem non_supervisor_isolation_and_eng0_always_enabled
    (sup : SupervisorState) (rst_n eng0_wctl : Bool) (eng0_addr eng0_wdata : BitVec 8)
    (peers1 peers2 : List (Bool × BitVec 8 × BitVec 8))
    (heng0 : sup.eng_run_mask.getLsbD 0 = true) :
    supervisorStep sup true false eng0_addr eng0_wdata peers1 = sup ∧
    supervisorStep sup rst_n eng0_wctl eng0_addr eng0_wdata peers1 =
      supervisorStep sup rst_n eng0_wctl eng0_addr eng0_wdata peers2 ∧
    (supervisorStep sup rst_n eng0_wctl eng0_addr eng0_wdata peers1).eng_run_mask.getLsbD 0 = true := by
  refine ⟨?_, rfl, ?_⟩
  · unfold supervisorStep
    simp
  · unfold supervisorStep
    cases rst_n
    · simp only [Bool.not_false, ↓reduceIte, supervisorResetState]
      decide
    · cases eng0_wctl
      · simp [heng0]
      · simp only [Bool.not_true, Bool.false_eq_true, ↓reduceIte]
        by_cases hc : (eng0_addr == CTL_ENG_CTRL) = true
        · simp only [hc, ↓reduceIte]
          cases (eng0_wdata.getLsbD 7)
          · simp only [Bool.not_false, ↓reduceIte]
            rw [BitVec.getLsbD_append]
            rfl
          · simp [heng0]
        · have hcf : (eng0_addr == CTL_ENG_CTRL) = false := Bool.eq_false_iff.mpr hc
          simp only [hcf, Bool.false_eq_true, ↓reduceIte]
          by_cases huo : (eng0_addr == CTL_PIN_UO_MASK) = true
          · simp [huo, heng0]
          · have huof : (eng0_addr == CTL_PIN_UO_MASK) = false := Bool.eq_false_iff.mpr huo
            simp only [huof, Bool.false_eq_true, ↓reduceIte]
            cases (eng0_addr == CTL_PIN_UIO_MASK) <;> simp [heng0]

/-- Single inbox `(mbox_data_i, mbox_valid_i)` update (`src/tt_um_2amlogic_protocol_emulator.v` lines 579-644). -/
def inboxStep (target_id : BitVec 2) (cur_data : BitVec 8) (cur_valid : Bool)
    (w0 w1 w2 w3 : Bool)
    (dest0 dest1 dest2 dest3 : BitVec 2)
    (d0 d1 d2 d3 : BitVec 8)
    (clr : Bool) : BitVec 8 × Bool :=
  if w0 && (dest0 == target_id) then (d0, true)
  else if w1 && (dest1 == target_id) then (d1, true)
  else if w2 && (dest2 == target_id) then (d2, true)
  else if w3 && (dest3 == target_id) then (d3, true)
  else if clr then (cur_data, false)
  else (cur_data, cur_valid)

/-- L8.13: Simultaneous Mailbox Pop + Incoming Write Atomicity —
    Even when `clr = true` (the owning engine executes `RCTL MBOX_DATA` or `WCTL MBOX_STATUS`
    with clear bit `Rs[7]=1` on the EXACT same clock edge that one or more writers send to
    `target_id`), the incoming write wins deterministically (`0 > 1 > 2 > 3`), latching the
    new byte and keeping `mbox_valid = true` (zero lost bytes / zero lost wakeups)! -/
theorem mailbox_simultaneous_pop_and_write_preserves_new_byte
    (target_id : BitVec 2) (cur_data : BitVec 8) (cur_valid : Bool)
    (w0 w1 w2 w3 : Bool)
    (dest0 dest1 dest2 dest3 : BitVec 2)
    (d0 d1 d2 d3 : BitVec 8) (clr : Bool)
    (h_incoming : (w0 && (dest0 == target_id)) || (w1 && (dest1 == target_id)) ||
                  (w2 && (dest2 == target_id)) || (w3 && (dest3 == target_id)) = true) :
    let (next_data, next_valid) :=
      inboxStep target_id cur_data cur_valid w0 w1 w2 w3 dest0 dest1 dest2 dest3 d0 d1 d2 d3 clr
    next_valid = true ∧
    next_data = (if w0 && (dest0 == target_id) then d0
                 else if w1 && (dest1 == target_id) then d1
                 else if w2 && (dest2 == target_id) then d2
                 else d3) := by
  unfold inboxStep
  cases h0 : (w0 && (dest0 == target_id))
  · cases h1 : (w1 && (dest1 == target_id))
    · cases h2 : (w2 && (dest2 == target_id))
      · cases h3 : (w3 && (dest3 == target_id))
        · simp [h0, h1, h2, h3] at h_incoming
        · simp
      · simp
    · simp
  · simp

/-- Banked `protocol_program_memory.v` loader step with DR 0027 `load_en` & `any_word_committed`. -/
structure BankedLoaderState where
  started            : Bool
  load_active        : Bool
  run_phase          : Bool
  shift_reg          : BitVec 16
  bit_cnt            : BitVec 4
  wr_addr            : BitVec 8
  full               : Bool
  any_word_committed : Bool
  pm_crc             : BitVec 16
  serial_loaded      : Bool
  mem                : Mem256

def bankedLoaderStep (s : BankedLoaderState) (rst_n mode_pin serial_in load_en : Bool) : BankedLoaderState :=
  if !rst_n then
    { started := false, load_active := false, run_phase := false, shift_reg := 0#16,
      bit_cnt := 0#4, wr_addr := 0#8, full := false, any_word_committed := false,
      pm_crc := 0#16, serial_loaded := false, mem := s.mem }
  else
    let load_word := (s.shift_reg.extractLsb' 0 15) ++ (if serial_in then 1#1 else 0#1)
    let load_wen := s.load_active && mode_pin && load_en && (s.bit_cnt == 15#4) && (!s.full)
    let next_mem : Mem256 :=
      if load_wen then fun a => if a.val == s.wr_addr.toNat then load_word else s.mem a
      else s.mem
    let next_crc := if load_wen then Layer4Primitives.crc16Word s.pm_crc load_word else s.pm_crc
    let next_sl := if s.load_active && (!mode_pin) && s.any_word_committed then true else s.serial_loaded
    if !s.started then
      { s with
        started     := true
        load_active := mode_pin
        run_phase   := !mode_pin
        pm_crc      := next_crc
        mem         := next_mem }
    else if s.load_active then
      if !mode_pin then
        { s with
          load_active   := false
          run_phase     := true
          serial_loaded := next_sl
          pm_crc        := next_crc
          mem           := next_mem }
      else if load_en then
        let is15 := s.bit_cnt == 15#4
        { s with
          shift_reg          := load_word
          bit_cnt            := if is15 then 0#4 else s.bit_cnt + 1#4
          any_word_committed := if is15 && (!s.full) then true else s.any_word_committed
          full               := if is15 && (!s.full) && (s.wr_addr == 255#8) then true else s.full
          wr_addr            := if is15 && (!s.full) && !(s.wr_addr == 255#8) then s.wr_addr + 1#8 else s.wr_addr
          pm_crc             := next_crc
          mem                := next_mem }
      else
        s
    else
      s

/-- L8.14: Banked `MODE=1` Serial Load Non-Interference (`load_en = false`) —
    While `started = true`, `load_active = true`, and `mode_pin = true`, any SRAM bank not
    selected by `ui_in[3:2]` (`load_en = false`) holds its entire loader state, `pm_crc`, and
    256-word `Mem256` array 100% invariant regardless of `serial_in` bit transitions! -/
theorem banked_serial_load_unselected_bank_invariant
    (s : BankedLoaderState) (serial_in : Bool)
    (hst : s.started = true) (hla : s.load_active = true) :
    bankedLoaderStep s true true serial_in false = s := by
  unfold bankedLoaderStep
  simp [hst, hla]

/-! ## Part E: Unbounded 4-Engine Inter-Engine Timing Non-Interference -/

/-- Per-engine synchronous execution unit `(core, shim, sram, sram_dout_latch)`. -/
structure EngineExecState where
  core  : CoreState
  shim  : ShimState
  sram  : Mem256
  latch : BitVec 16

/-- One synchronous clock step of Engine `i` coupled to its dedicated single-port 256x16 SRAM
    and `protocol_engine_shim`, parameterized by arbitrary external/peer observations
    `(ext_rdata, ui_in, uio_in, pm_crc)`. -/
def engineStepWithPeerEnv (e : EngineExecState) (rom : Mem256)
    (eng_rst_n eng_active serial_loaded : Bool)
    (ext_rdata ui_in uio_in : BitVec 8) (pm_crc : BitVec 16) : EngineExecState :=
  let raw_rom := rom ⟨e.core.pc.toNat, e.core.pc.isLt⟩
  let f_rom := coreFetchRom e.core serial_loaded
  let inp := shimWrappedCoreInputs e.shim e.core eng_rst_n eng_active e.latch raw_rom
               ext_rdata ui_in uio_in pm_crc serial_loaded
  let c' := coreStep e.core inp
  let sh' := shimStep e.shim eng_rst_n eng_active f_rom e.latch raw_rom
  let next_a := coreNextAddr e.core inp
  let pm_f := corePmFetch e.core serial_loaded
  let next_latch :=
    if !eng_rst_n then 0#16
    else if eng_active && pm_f then e.sram ⟨next_a.toNat, next_a.isLt⟩
    else e.latch
  { core := c', shim := sh', sram := e.sram, latch := next_latch }

/-- Straight-line / data-independent-control instruction predicate: all instructions whose
    `next_addr` (`PC` target) does not branch on data-dependent `flag_z` or computed `WCTL RUN` `Rs`
    (includes `NOP`, `LDI`, `MOV`, `ADD`, `SUB`, `AND`, `OR`, `XOR`, `SHF`, `IN`, `OUT`,
    `WAIT`, `JMP`, `HALT`, and ALL DR 0027 `WCTL`/`RCTL 0x1A..0x1F` mailbox & crossbar ops!). -/
def isDataIndependentPcWord (w : BitVec 16) : Bool :=
  let d := decodeWord w
  (d.opcode != OP_BZ) && (d.opcode != OP_BNZ) &&
  !((d.opcode == OP_OUT) && (d.rs == PORT_UI_IN) && (d.imm8 == CTL_RUN))

/-- L8.15: Single-Step 4-Engine Timing & Issue Non-Interference (Unconditional on PC/Branches) —
    For ANY two engine states `(e1, e2)` at the same `(timingProj, shim, rom_exit)` receiving
    the same fetched word (`e1.latch = e2.latch`) and `(eng_rst_n, eng_active, serial_loaded)`,
    their next-cycle `timingProj`, `shim` state, and `shimExecuting` issue strobe are **100%
    bit-identical**, regardless of arbitrary differences in `ext_rdata` (`MBOX_DATA` /
    `MBOX_STATUS` / `ENG_CTRL` / `PIN_*_MASK`), `ui_in`, `uio_in`, `pm_crc`, registers, or flags! -/
theorem inter_engine_timing_non_interference_step
    (e1 e2 : EngineExecState) (rom : Mem256)
    (eng_rst_n eng_active serial_loaded : Bool)
    (ext1 ui1 uio1 ext2 ui2 uio2 : BitVec 8) (crc1 crc2 : BitVec 16)
    (ht : timingProj e1.core = timingProj e2.core)
    (hsh1 : e1.shim = timingProj e1.core)
    (hsh2 : e2.shim = timingProj e2.core)
    (hrom : e1.core.rom_exit = e2.core.rom_exit)
    (hpc_rom : coreFetchRom e1.core serial_loaded = true → e1.core.pc = e2.core.pc)
    (hlatch : e1.latch = e2.latch) :
    let n1 := engineStepWithPeerEnv e1 rom eng_rst_n eng_active serial_loaded ext1 ui1 uio1 crc1
    let n2 := engineStepWithPeerEnv e2 rom eng_rst_n eng_active serial_loaded ext2 ui2 uio2 crc2
    shimExecuting e1.shim eng_active = shimExecuting e2.shim eng_active ∧
    timingProj n1.core = timingProj n2.core ∧
    n1.shim = n2.shim ∧
    n1.shim = timingProj n1.core := by
  have hsh_eq : e1.shim = e2.shim := by rw [hsh1, ht, ← hsh2]
  have hfrom : coreFetchRom e1.core serial_loaded = coreFetchRom e2.core serial_loaded := by
    simp [coreFetchRom, hrom]
  have hraw : shimRawExecWord (coreFetchRom e1.core serial_loaded) e1.latch
                (rom ⟨e1.core.pc.toNat, e1.core.pc.isLt⟩) =
              shimRawExecWord (coreFetchRom e2.core serial_loaded) e2.latch
                (rom ⟨e2.core.pc.toNat, e2.core.pc.isLt⟩) := by
    rw [← hfrom]
    cases hf : coreFetchRom e1.core serial_loaded
    · simp [shimRawExecWord, hlatch]
    · simp [shimRawExecWord, hpc_rom hf]
  have hlock1 := shim_lockstep_inductive_invariant e1.shim e1.core eng_rst_n eng_active
    e1.latch (rom ⟨e1.core.pc.toNat, e1.core.pc.isLt⟩) ext1 ui1 uio1 crc1 serial_loaded hsh1
  have hlock2 := shim_lockstep_inductive_invariant e2.shim e2.core eng_rst_n eng_active
    e2.latch (rom ⟨e2.core.pc.toNat, e2.core.pc.isLt⟩) ext2 ui2 uio2 crc2 serial_loaded hsh2
  have hsh_next :
      shimStep e1.shim eng_rst_n eng_active (coreFetchRom e1.core serial_loaded)
        e1.latch (rom ⟨e1.core.pc.toNat, e1.core.pc.isLt⟩) =
      shimStep e2.shim eng_rst_n eng_active (coreFetchRom e2.core serial_loaded)
        e2.latch (rom ⟨e2.core.pc.toNat, e2.core.pc.isLt⟩) := by
    unfold shimStep
    rw [hsh_eq, hraw]
  refine ⟨by rw [hsh_eq], ?_, hsh_next, hlock1.2⟩
  dsimp only [engineStepWithPeerEnv]
  rw [← hlock1.2, ← hlock2.2]
  exact hsh_next

/-- Multi-cycle execution trace of an engine under an arbitrary time-varying peer/mailbox/pin
    environment `env : Nat → (Bool × Bool × BitVec 8 × BitVec 8 × BitVec 8 × BitVec 16)`
    (`(eng_rst_n, eng_active, ext_rdata, ui_in, uio_in, pm_crc)`). -/
def engineRunWithPeerTrace (rom : Mem256) (serial_loaded : Bool)
    (env : Nat → Bool × Bool × BitVec 8 × BitVec 8 × BitVec 8 × BitVec 16) :
    Nat → Nat → EngineExecState → EngineExecState
  | _, 0, e => e
  | t, n + 1, e =>
      let (rn, act, ext, ui, uio, crc) := env t
      engineRunWithPeerTrace rom serial_loaded env (t + 1) n
        (engineStepWithPeerEnv e rom rn act serial_loaded ext ui uio crc)

private theorem coreStep_pc_when_running (c : CoreState) (inp : CoreInputs)
    (hrst : inp.rst_n = true) (hrp : inp.run_phase = true) :
    (coreStep c inp).pc = coreNextAddr c inp := by
  unfold coreStep
  rw [hrst, hrp]
  simp only [Bool.not_true, Bool.false_eq_true, ↓reduceIte, apply_ite CoreState.pc, ite_self]

private theorem sram_nextAddr_independent_of_peer_env
    (c1 c2 : CoreState) (sh : ShimState) (run_phase : Bool) (raw_iw raw_rw : BitVec 16)
    (ext1 ui1 uio1 ext2 ui2 uio2 : BitVec 8) (crc1 crc2 : BitVec 16)
    (ht : timingProj c1 = timingProj c2)
    (hpc : c1.pc = c2.pc)
    (hsrun1 : c1.stall_run = false) (hsrun2 : c2.stall_run = false)
    (hword : isDataIndependentPcWord raw_iw = true) :
    let inp1 := shimWrappedCoreInputs sh c1 true run_phase raw_iw raw_rw ext1 ui1 uio1 crc1 true
    let inp2 := shimWrappedCoreInputs sh c2 true run_phase raw_iw raw_rw ext2 ui2 uio2 crc2 true
    coreNextAddr c1 inp1 = coreNextAddr c2 inp2 := by
  have hfv : c1.fetch_valid = c2.fetch_valid := congrArg TimingProj.fetch_valid ht
  have hha : c1.halted = c2.halted := congrArg TimingProj.halted ht
  have hwa : c1.waiting = c2.waiting := congrArg TimingProj.waiting ht
  have hwc : c1.wait_cnt = c2.wait_cnt := congrArg TimingProj.wait_cnt ht
  have hcs : c1.ctl_stall = c2.ctl_stall := congrArg TimingProj.ctl_stall ht
  have hfr1 : coreFetchRom c1 true = false := by simp [coreFetchRom]
  have hfr2 : coreFetchRom c2 true = false := by simp [coreFetchRom]
  let inp1 := shimWrappedCoreInputs sh c1 true run_phase raw_iw raw_rw ext1 ui1 uio1 crc1 true
  let inp2 := shimWrappedCoreInputs sh c2 true run_phase raw_iw raw_rw ext2 ui2 uio2 crc2 true
  have hrp1 : inp1.run_phase = run_phase := rfl
  have hrp2 : inp2.run_phase = run_phase := rfl
  change coreNextAddr c1 inp1 = coreNextAddr c2 inp2
  unfold coreNextAddr
  rw [hrp1, hrp2, hpc, hfv, hha, hwa, hwc, hcs, hsrun1, hsrun2]
  cases run_phase
  · rfl
  · cases c2.fetch_valid
    · rfl
    · cases c2.halted
      · cases c2.ctl_stall
        · cases c2.waiting
          · simp only [Bool.not_true, Bool.false_or, Bool.false_eq_true, ↓reduceIte]
            by_cases hr : shimExtRctlValid sh true false raw_iw raw_rw = true
            · have hew1 : coreExecWord c1 inp1 = shimLdiSubWord (decodeWord raw_iw).rd ext1 := by
                show coreExecWord c1 (shimWrappedCoreInputs sh c1 true true raw_iw raw_rw ext1 ui1 uio1 crc1 true) = _
                rw [coreExecWord_shimWrapped_sram _ _ _ _ _ _ _ _ _ _ _ hfr1, hr]
                rfl
              have hew2 : coreExecWord c2 inp2 = shimLdiSubWord (decodeWord raw_iw).rd ext2 := by
                show coreExecWord c2 (shimWrappedCoreInputs sh c2 true true raw_iw raw_rw ext2 ui2 uio2 crc2 true) = _
                rw [coreExecWord_shimWrapped_sram _ _ _ _ _ _ _ _ _ _ _ hfr2, hr]
                rfl
              have hd1 : decodeWord (shimLdiSubWord (decodeWord raw_iw).rd ext1) =
                  { opcode := OP_LDI, rd := (decodeWord raw_iw).rd, rs := 0#2, imm8 := ext1 } :=
                decode_encode_roundtrip _
              have hd2 : decodeWord (shimLdiSubWord (decodeWord raw_iw).rd ext2) =
                  { opcode := OP_LDI, rd := (decodeWord raw_iw).rd, rs := 0#2, imm8 := ext2 } :=
                decode_encode_roundtrip _
              rw [hew1, hew2, hd1, hd2]
              simp [OP_LDI, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, OP_OUT, OP_IN]
            · have hrf : shimExtRctlValid sh true false raw_iw raw_rw = false := Bool.eq_false_iff.mpr hr
              have hew1 : coreExecWord c1 inp1 = raw_iw := by
                show coreExecWord c1 (shimWrappedCoreInputs sh c1 true true raw_iw raw_rw ext1 ui1 uio1 crc1 true) = _
                rw [coreExecWord_shimWrapped_sram _ _ _ _ _ _ _ _ _ _ _ hfr1, hrf]
                rfl
              have hew2 : coreExecWord c2 inp2 = raw_iw := by
                show coreExecWord c2 (shimWrappedCoreInputs sh c2 true true raw_iw raw_rw ext2 ui2 uio2 crc2 true) = _
                rw [coreExecWord_shimWrapped_sram _ _ _ _ _ _ _ _ _ _ _ hfr2, hrf]
                rfl
              rw [hew1, hew2]
              simp only [isDataIndependentPcWord, Bool.and_eq_true, bne_iff_ne] at hword
              rcases hword with ⟨⟨hbz, hbnz⟩, _⟩
              have hbzf : ((decodeWord raw_iw).opcode == OP_BZ) = false := beq_false_of_ne hbz
              have hbnzf : ((decodeWord raw_iw).opcode == OP_BNZ) = false := beq_false_of_ne hbnz
              simp [hbzf, hbnzf]
          · rfl
        · rfl
      · rfl

private theorem sram_stall_run_stays_false
    (c : CoreState) (sh : ShimState) (rst_n run_phase : Bool) (raw_iw raw_rw : BitVec 16)
    (ext ui uio : BitVec 8) (crc : BitVec 16)
    (hsrun : c.stall_run = false)
    (hword : isDataIndependentPcWord raw_iw = true) :
    (coreStep c (shimWrappedCoreInputs sh c rst_n run_phase raw_iw raw_rw ext ui uio crc true)).stall_run = false := by
  let inp := shimWrappedCoreInputs sh c rst_n run_phase raw_iw raw_rw ext ui uio crc true
  change (coreStep c inp).stall_run = false
  cases rst_n
  · rfl
  · cases run_phase
    · unfold coreStep
      show (if !true then coreResetState else if !false then _ else _).stall_run = false
      exact hsrun
    · have hfr : coreFetchRom c true = false := by simp [coreFetchRom]
      have hnot_run : ¬((decodeWord (coreExecWord c inp)).opcode = OP_OUT ∧
                        (decodeWord (coreExecWord c inp)).rs = PORT_UI_IN ∧
                        (decodeWord (coreExecWord c inp)).imm8 = CTL_RUN) := by
        by_cases hr : shimExtRctlValid sh true false raw_iw raw_rw = true
        · have hew : coreExecWord c inp = shimLdiSubWord (decodeWord raw_iw).rd ext := by
            show coreExecWord c (shimWrappedCoreInputs sh c true true raw_iw raw_rw ext ui uio crc true) = _
            rw [coreExecWord_shimWrapped_sram _ _ _ _ _ _ _ _ _ _ _ hfr, hr]
            rfl
          have hd : decodeWord (shimLdiSubWord (decodeWord raw_iw).rd ext) =
              { opcode := OP_LDI, rd := (decodeWord raw_iw).rd, rs := 0#2, imm8 := ext } :=
            decode_encode_roundtrip _
          rw [hew, hd]
          intro hbad
          have hop := hbad.1
          dsimp only at hop
          exact absurd hop (by decide)
        · have hrf : shimExtRctlValid sh true false raw_iw raw_rw = false := Bool.eq_false_iff.mpr hr
          have hew : coreExecWord c inp = raw_iw := by
            show coreExecWord c (shimWrappedCoreInputs sh c true true raw_iw raw_rw ext ui uio crc true) = _
            rw [coreExecWord_shimWrapped_sram _ _ _ _ _ _ _ _ _ _ _ hfr, hrf]
            rfl
          rw [hew]
          intro hbad
          rcases hbad with ⟨ho, hrs, himm⟩
          simp [isDataIndependentPcWord, ho, hrs, himm] at hword
      have hrst_t : inp.rst_n = true := rfl
      have hrp_t : inp.run_phase = true := rfl
      unfold coreStep
      rw [hrst_t, hrp_t]
      dsimp only
      generalize decodeWord (coreExecWord c inp) = d at hnot_run ⊢
      by_cases hop : d.opcode = OP_OUT
      · by_cases hrs : d.rs = PORT_UI_IN
        · by_cases himm : d.imm8 = CTL_RUN
          · exact False.elim (hnot_run ⟨hop, hrs, himm⟩)
          · have h3 : (d.imm8 == CTL_RUN) = false := beq_false_of_ne himm
            simp only [Bool.not_true, Bool.false_eq_true, ↓reduceIte, apply_ite CoreState.stall_run, hsrun, h3, ite_self]
        · have h2 : (d.rs == PORT_UI_IN) = false := beq_false_of_ne hrs
          simp only [Bool.not_true, Bool.false_eq_true, ↓reduceIte, apply_ite CoreState.stall_run, hsrun, h2, ite_self]
      · have h1 : (d.opcode == OP_OUT) = false := beq_false_of_ne hop
        simp only [Bool.not_true, Bool.false_eq_true, ↓reduceIte, apply_ite CoreState.stall_run, hsrun, h1, ite_self]

/-- L8.16: Unbounded Multi-Cycle Inter-Engine Timing & PC Non-Interference Theorem —
    For ANY engine `i` executing an SRAM program `prog : Mem256` (`isDataIndependentPcWord`),
    and ANY two time-varying peer/mailbox/crossbar/pin traces `env1` and `env2` that share only
    Engine `i`'s reset/enable schedule `(eng_rst_n(t), eng_active(t))`, Engine `i`'s `PC`,
    `timingProj`, `shim` state, and SRAM fetch latch remain **100% bit-identical across ALL
    `n : Nat` clock cycles** — proving zero timing interference from peer engines `j != i`,
    peer SRAM traffic, crossbar pin-mask changes, or `MBOX_DATA`/`MBOX_STATUS` traffic! -/
theorem inter_engine_unbounded_trace_non_interference
    (prog rom : Mem256)
    (hprog : ∀ a : Fin 256, isDataIndependentPcWord (prog a) = true)
    (env1 env2 : Nat → Bool × Bool × BitVec 8 × BitVec 8 × BitVec 8 × BitVec 16)
    (hsched : ∀ t, (env1 t).1 = (env2 t).1 ∧ (env1 t).2.1 = (env2 t).2.1)
    (t0 n : Nat) (e1 e2 : EngineExecState)
    (hsram1 : e1.sram = prog) (hsram2 : e2.sram = prog)
    (hpc : e1.core.pc = e2.core.pc)
    (ht : timingProj e1.core = timingProj e2.core)
    (hsh1 : e1.shim = timingProj e1.core)
    (hsh2 : e2.shim = timingProj e2.core)
    (hsrun1 : e1.core.stall_run = false) (hsrun2 : e2.core.stall_run = false)
    (hlatch : e1.latch = e2.latch)
    (hlatch_wf : isDataIndependentPcWord e1.latch = true) :
    let r1 := engineRunWithPeerTrace rom true env1 t0 n e1
    let r2 := engineRunWithPeerTrace rom true env2 t0 n e2
    r1.core.pc = r2.core.pc ∧
    timingProj r1.core = timingProj r2.core ∧
    r1.shim = r2.shim ∧
    r1.latch = r2.latch := by
  induction n generalizing t0 e1 e2 with
  | zero =>
    have hsh_eq : e1.shim = e2.shim := by rw [hsh1, ht, ← hsh2]
    exact ⟨hpc, ht, hsh_eq, hlatch⟩
  | succ k ih =>
    dsimp only [engineRunWithPeerTrace]
    rcases he1 : env1 t0 with ⟨rn1, act1, ext1, ui1, uio1, crc1⟩
    rcases he2 : env2 t0 with ⟨rn2, act2, ext2, ui2, uio2, crc2⟩
    have hs := hsched t0
    rw [he1, he2] at hs
    rcases hs with ⟨hrn, hact⟩
    subst hrn; subst hact
    have hsh_eq : e1.shim = e2.shim := by rw [hsh1, ht, ← hsh2]
    have hlock1 := shim_lockstep_inductive_invariant e1.shim e1.core rn1 act1
      e1.latch (rom ⟨e1.core.pc.toNat, e1.core.pc.isLt⟩) ext1 ui1 uio1 crc1 true hsh1
    have hlock2 := shim_lockstep_inductive_invariant e2.shim e2.core rn1 act1
      e2.latch (rom ⟨e2.core.pc.toNat, e2.core.pc.isLt⟩) ext2 ui2 uio2 crc2 true hsh2
    have hfr1 : coreFetchRom e1.core true = false := by simp [coreFetchRom]
    have hfr2 : coreFetchRom e2.core true = false := by simp [coreFetchRom]
    have hsh_next :
        shimStep e1.shim rn1 act1 (coreFetchRom e1.core true) e1.latch (rom ⟨e1.core.pc.toNat, e1.core.pc.isLt⟩) =
        shimStep e2.shim rn1 act1 (coreFetchRom e2.core true) e2.latch (rom ⟨e2.core.pc.toNat, e2.core.pc.isLt⟩) := by
      rw [hfr1, hfr2]
      simp [shimStep, hsh_eq, hlatch]
    have ht_next :
        timingProj (engineStepWithPeerEnv e1 rom rn1 act1 true ext1 ui1 uio1 crc1).core =
        timingProj (engineStepWithPeerEnv e2 rom rn1 act1 true ext2 ui2 uio2 crc2).core := by
      dsimp only [engineStepWithPeerEnv]
      rw [← hlock1.2, ← hlock2.2]
      exact hsh_next
    have hna_true :
        coreNextAddr e1.core (shimWrappedCoreInputs e1.shim e1.core true true e1.latch
          (rom ⟨e1.core.pc.toNat, e1.core.pc.isLt⟩) ext1 ui1 uio1 crc1 true) =
        coreNextAddr e2.core (shimWrappedCoreInputs e2.shim e2.core true true e2.latch
          (rom ⟨e2.core.pc.toNat, e2.core.pc.isLt⟩) ext2 ui2 uio2 crc2 true) := by
      have hsub := sram_nextAddr_independent_of_peer_env e1.core e2.core e1.shim true
        e1.latch (rom ⟨e1.core.pc.toNat, e1.core.pc.isLt⟩) ext1 ui1 uio1 ext2 ui2 uio2 crc1 crc2
        ht hpc hsrun1 hsrun2 hlatch_wf
      dsimp only at hsub
      have hpc_fin : (⟨e1.core.pc.toNat, e1.core.pc.isLt⟩ : Fin 256) =
                     ⟨e2.core.pc.toNat, e2.core.pc.isLt⟩ := by
        ext; dsimp only; rw [hpc]
      have hwrap2 :
          shimWrappedCoreInputs e1.shim e2.core true true e1.latch
            (rom ⟨e1.core.pc.toNat, e1.core.pc.isLt⟩) ext2 ui2 uio2 crc2 true =
          shimWrappedCoreInputs e2.shim e2.core true true e2.latch
            (rom ⟨e2.core.pc.toNat, e2.core.pc.isLt⟩) ext2 ui2 uio2 crc2 true := by
        unfold shimWrappedCoreInputs
        rw [hfr2, hpc_fin]
        simp [shimCoreWords, shimExtRctlValid, shimRawExecWord, hsh_eq, hlatch]
      rw [← hwrap2]
      exact hsub
    have hpc_next :
        (engineStepWithPeerEnv e1 rom rn1 act1 true ext1 ui1 uio1 crc1).core.pc =
        (engineStepWithPeerEnv e2 rom rn1 act1 true ext2 ui2 uio2 crc2).core.pc := by
      dsimp only [engineStepWithPeerEnv]
      cases rn1
      · rfl
      · cases act1
        · rfl
        · rw [coreStep_pc_when_running _ _ rfl rfl, coreStep_pc_when_running _ _ rfl rfl]
          exact hna_true
    have hpmf1 : corePmFetch e1.core true = true := by simp [corePmFetch, coreFetchRom]
    have hpmf2 : corePmFetch e2.core true = true := by simp [corePmFetch, coreFetchRom]
    have hlatch_next :
        (engineStepWithPeerEnv e1 rom rn1 act1 true ext1 ui1 uio1 crc1).latch =
        (engineStepWithPeerEnv e2 rom rn1 act1 true ext2 ui2 uio2 crc2).latch := by
      dsimp only [engineStepWithPeerEnv]
      rw [hpmf1, hpmf2, hsram1, hsram2]
      cases rn1
      · rfl
      · cases act1
        · exact hlatch
        · simp only [Bool.not_true, Bool.false_eq_true, Bool.true_and, ↓reduceIte]
          have hidx : (⟨(coreNextAddr e1.core (shimWrappedCoreInputs e1.shim e1.core true true e1.latch
                          (rom ⟨e1.core.pc.toNat, e1.core.pc.isLt⟩) ext1 ui1 uio1 crc1 true)).toNat,
                        (coreNextAddr e1.core (shimWrappedCoreInputs e1.shim e1.core true true e1.latch
                          (rom ⟨e1.core.pc.toNat, e1.core.pc.isLt⟩) ext1 ui1 uio1 crc1 true)).isLt⟩ : Fin 256) =
                      ⟨(coreNextAddr e2.core (shimWrappedCoreInputs e2.shim e2.core true true e2.latch
                          (rom ⟨e2.core.pc.toNat, e2.core.pc.isLt⟩) ext2 ui2 uio2 crc2 true)).toNat,
                        (coreNextAddr e2.core (shimWrappedCoreInputs e2.shim e2.core true true e2.latch
                          (rom ⟨e2.core.pc.toNat, e2.core.pc.isLt⟩) ext2 ui2 uio2 crc2 true)).isLt⟩ := by
            ext
            dsimp only
            rw [hna_true]
          rw [hidx]
    have hlatch_wf_next :
        isDataIndependentPcWord (engineStepWithPeerEnv e1 rom rn1 act1 true ext1 ui1 uio1 crc1).latch = true := by
      dsimp only [engineStepWithPeerEnv]
      rw [hpmf1, hsram1]
      cases rn1
      · simp only [Bool.not_false, ↓reduceIte]
        decide
      · cases act1
        · exact hlatch_wf
        · simp only [Bool.not_true, Bool.false_eq_true, Bool.true_and, ↓reduceIte]
          exact hprog _
    have hsrun1_next := sram_stall_run_stays_false e1.core e1.shim rn1 act1 e1.latch
      (rom ⟨e1.core.pc.toNat, e1.core.pc.isLt⟩) ext1 ui1 uio1 crc1 hsrun1 hlatch_wf
    have hsrun2_next := sram_stall_run_stays_false e2.core e2.shim rn1 act1 e2.latch
      (rom ⟨e2.core.pc.toNat, e2.core.pc.isLt⟩) ext2 ui2 uio2 crc2 hsrun2 (hlatch ▸ hlatch_wf)
    exact ih (t0 + 1)
      (engineStepWithPeerEnv e1 rom rn1 act1 true ext1 ui1 uio1 crc1)
      (engineStepWithPeerEnv e2 rom rn1 act1 true ext2 ui2 uio2 crc2)
      hsram1 hsram2 hpc_next ht_next hlock1.2 hlock2.2
      hsrun1_next hsrun2_next hlatch_next hlatch_wf_next

end Layer8MultiEngine
