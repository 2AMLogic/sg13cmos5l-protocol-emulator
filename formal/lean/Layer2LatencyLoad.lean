-- SPDX-License-Identifier: Apache-2.0
/-
  formal/lean/Layer2LatencyLoad.lean

  Layer 2 of the 7-Layer Silicon-to-Host Formal Spine:
  1. Unbounded `no_data_dependent_latency` over full 256-word memory (`Mem256`)
     and arbitrary unbounded pin/register/flag traces: instruction retirement
     and stall countdown trajectories depend ONLY on the instruction word's
     control/immediate fields, never on register values, `{Z, C}` flags,
     CRC/P2 state, SRAM data contents, or external pin inputs.
  2. Exact `4,097`-edge (`1 + 256 * 16`) full-memory serial-load shift-in
     determinism over `Mem256`, mid-word discard on `MODE` drop, 256-word
     saturation (`!wrap`), load/run mutual exclusion, and `run_phase`
     monotonicity (`rtl/protocol_program_memory.v`).

  Zero `sorry`, zero custom axioms, zero external dependencies.
-/

import lean.Layer1Isa
import lean.Layer4Primitives

namespace Layer2LatencyLoad

open Layer1Isa
open Layer4Primitives

/-! ## Part A: Instruction Cycle Cost & Unbounded Data-Independent Latency -/

/-- Exact total execution/retirement cycle count of any 16-bit instruction word
    (`rtl/protocol_core.v` + `firmware/tools/asm.py` + `verification/reference_models/isa.py`):
    - `WAIT imm8` (`0xB`): `imm8 + 1` cycles (`1..256`)
    - `WCTL PM_DATA_LO` (`0x04`), `WCTL RUN` (`0x05`), `RCTL PM_DATA_HI` (`0x03`): `2` cycles
    - `WCTL CRC_BYTE` (`0x14`): `9` cycles (`1` issue + `8` bit-shift stall cycles)
    - All other instructions (including unassigned `WCTL`/`RCTL`): `1` cycle -/
def isaWordCycles (w : BitVec 16) : Nat :=
  let d := decodeWord w
  let is_wctl := (d.opcode == OP_OUT) && (d.rs == PORT_UI_IN)
  let is_rctl := (d.opcode == OP_IN) && (d.rs == PORT_UO_OUT)
  if d.opcode == OP_WAIT then
    d.imm8.toNat + 1
  else if (is_wctl && ((d.imm8 == CTL_PM_DATA_LO) || (d.imm8 == CTL_RUN))) ||
          (is_rctl && (d.imm8 == CTL_PM_DATA_HI)) then
    2
  else if is_wctl && (d.imm8 == CTL_CRC_BYTE) then
    9
  else
    1

/-- Timing/stall projection of `CoreState` governing instruction issue and retirement. -/
structure TimingProj where
  fetch_valid : Bool
  halted      : Bool
  waiting     : Bool
  wait_cnt    : BitVec 8
  ctl_stall   : Bool
  deriving DecidableEq, Repr

@[simp] def timingProj (s : CoreState) : TimingProj :=
  { fetch_valid := s.fetch_valid
    halted      := s.halted
    waiting     := s.waiting
    wait_cnt    := s.wait_cnt
    ctl_stall   := s.ctl_stall }

/-- Pure data-independent next-state function on `TimingProj` alone.
    Notice it takes ZERO register values, ZERO flags, ZERO pin inputs, and ZERO CRC/P2 state! -/
def coreNextTimingProj (t : TimingProj) (rst_n run_phase : Bool) (d : DecodedWord) : TimingProj :=
  if !rst_n then
    { fetch_valid := false, halted := false, waiting := false, wait_cnt := 0#8, ctl_stall := false }
  else if !run_phase then
    { t with fetch_valid := false }
  else if (!t.fetch_valid) || t.halted then
    { t with fetch_valid := true }
  else if t.ctl_stall then
    { t with fetch_valid := true, ctl_stall := false }
  else if t.waiting then
    if t.wait_cnt == 1#8 then
      { t with fetch_valid := true, waiting := false }
    else
      { t with fetch_valid := true, wait_cnt := t.wait_cnt - 1#8 }
  else
    let is_wctl := (d.opcode == OP_OUT) && (d.rs == PORT_UI_IN)
    let is_rctl := (d.opcode == OP_IN) && (d.rs == PORT_UO_OUT)
    if (is_wctl && ((d.imm8 == CTL_PM_DATA_LO) || (d.imm8 == CTL_RUN))) ||
       (is_rctl && (d.imm8 == CTL_PM_DATA_HI)) then
      { t with fetch_valid := true, ctl_stall := true }
    else if is_wctl && (d.imm8 == CTL_CRC_BYTE) then
      { t with fetch_valid := true, waiting := true, wait_cnt := 8#8 }
    else if d.opcode == OP_WAIT then
      if d.imm8 == 0#8 then { t with fetch_valid := true }
      else { t with fetch_valid := true, waiting := true, wait_cnt := d.imm8 }
    else if d.opcode == OP_HALT then
      { t with fetch_valid := true, halted := true }
    else
      { t with fetch_valid := true }

/-- L2.1: Exact projection commutation theorem — `timingProj (coreStep s inp)` equals
    `coreNextTimingProj (timingProj s) inp.rst_n inp.run_phase (decodeWord (coreExecWord s inp))`
    for ALL 265-bit core states `s` and ALL input vectors `inp`. -/
theorem timingProj_coreStep_eq (s : CoreState) (inp : CoreInputs) :
    timingProj (coreStep s inp) =
    coreNextTimingProj (timingProj s) inp.rst_n inp.run_phase (decodeWord (coreExecWord s inp)) := by
  rcases s with ⟨regs, fz, fc, pc, fv, wa, wc, ha, uo, uio, dir, od, pma, pmh, pml,
    cs, spm, srun, srd, rexit, cwm1, crefl, cinv, cptr, cpoly, cst, lcfg, llvl, lprev, lcnt, lstuf⟩
  rcases inp with ⟨rst_n, run_phase, iw, rw_in, ui, uio_in, pmcrc, sl⟩
  unfold coreStep coreNextTimingProj
  cases rst_n
  · rfl
  · cases run_phase
    · rfl
    · cases fv
      · rfl
      · cases ha
        · cases cs
          · cases wa
            · dsimp only [timingProj]
              simp only [Bool.not_true, Bool.not_false, Bool.false_or, Bool.false_eq_true, ↓reduceIte]
              generalize (decodeWord (coreExecWord _ _)) = d
              rcases d with ⟨op, rd, rs, imm⟩
              by_cases h0 : op = OP_NOP; · subst h0; rfl
              by_cases h1 : op = OP_LDI; · subst h1; rfl
              by_cases h2 : op = OP_MOV; · subst h2; rfl
              by_cases h3 : op = OP_ADD; · subst h3; rfl
              by_cases h4 : op = OP_SUB; · subst h4; rfl
              by_cases h5 : op = OP_AND; · subst h5; rfl
              by_cases h6 : op = OP_OR;  · subst h6; rfl
              by_cases h7 : op = OP_XOR; · subst h7; rfl
              by_cases h8 : op = OP_SHF; · subst h8; rfl
              by_cases h9 : op = OP_IN
              · subst h9
                by_cases hr0 : rs = PORT_UI_IN;  · subst hr0; rfl
                by_cases hr1 : rs = PORT_UIO_IN; · subst hr1; rfl
                by_cases hr2 : rs = PORT_UO_OUT
                · subst hr2
                  by_cases hi : imm = CTL_PM_DATA_HI
                  · subst hi; rfl
                  · have hne : (imm == CTL_PM_DATA_HI) = false := beq_false_of_ne hi
                    simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR,
                      OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, hne]
                · have hne0 : (rs == PORT_UI_IN) = false := beq_false_of_ne hr0
                  have hne1 : (rs == PORT_UIO_IN) = false := beq_false_of_ne hr1
                  have hne2 : (rs == PORT_UO_OUT) = false := beq_false_of_ne hr2
                  simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR,
                    OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_HALT, hne0, hne1, hne2]
              by_cases hA : op = OP_OUT
              · subst hA
                by_cases hr2 : rs = PORT_UO_OUT;  · subst hr2; rfl
                by_cases hr3 : rs = PORT_UIO_OUT; · subst hr3; rfl
                by_cases hr0 : rs = PORT_UI_IN
                · subst hr0
                  by_cases c0 : imm = CTL_UIO_DIR;    · subst c0; rfl
                  by_cases c1 : imm = CTL_UIO_OD;     · subst c1; rfl
                  by_cases c2 : imm = CTL_PM_ADDR;    · subst c2; rfl
                  by_cases c3 : imm = CTL_PM_DATA_HI; · subst c3; rfl
                  by_cases c4 : imm = CTL_PM_DATA_LO; · subst c4; rfl
                  by_cases c5 : imm = CTL_RUN;        · subst c5; rfl
                  by_cases c6 : imm = CTL_CRC_CFG;    · subst c6; rfl
                  by_cases c7 : imm = CTL_CRC_POLY;   · subst c7; rfl
                  by_cases c8 : imm = CTL_CRC_STATE;  · subst c8; rfl
                  by_cases c9 : imm = CTL_CRC_BIT;    · subst c9; rfl
                  by_cases c10 : imm = CTL_CRC_BYTE;  · subst c10; rfl
                  by_cases c11 : imm = CTL_LINE_CFG;  · subst c11; rfl
                  by_cases c12 : imm = CTL_LINE_PUT;  · subst c12; rfl
                  have b0 := beq_false_of_ne c0; have b1 := beq_false_of_ne c1
                  have b2 := beq_false_of_ne c2; have b3 := beq_false_of_ne c3
                  have b4 := beq_false_of_ne c4; have b5 := beq_false_of_ne c5
                  have b6 := beq_false_of_ne c6; have b7 := beq_false_of_ne c7
                  have b8 := beq_false_of_ne c8; have b9 := beq_false_of_ne c9
                  have b10 := beq_false_of_ne c10; have b11 := beq_false_of_ne c11
                  have b12 := beq_false_of_ne c12
                  simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR,
                    OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_HALT, PORT_UI_IN, PORT_UO_OUT, PORT_UIO_OUT,
                    b0, b1, b2, b3, b4, b5, b6, b7, b8, b9, b10, b11, b12]
                · have hne2 := beq_false_of_ne hr2
                  have hne3 := beq_false_of_ne hr3
                  have hne0 := beq_false_of_ne hr0
                  simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR,
                    OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_HALT, hne2, hne3, hne0]
              by_cases hB : op = OP_WAIT
              · subst hB
                by_cases h0 : imm = 0#8
                · subst h0; rfl
                · have hne : (imm == 0#8) = false := beq_false_of_ne h0
                  simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR,
                    OP_SHF, OP_IN, OP_OUT, OP_WAIT, h0, hne]
              by_cases hC : op = OP_JMP; · subst hC; rfl
              by_cases hD : op = OP_BZ;  · subst hD; rfl
              by_cases hE : op = OP_BNZ; · subst hE; rfl
              by_cases hF : op = OP_HALT
              · subst hF; rfl
              · exact (op4_exhaust op h0 h1 h2 h3 h4 h5 h6 h7 h8 h9 hA hB hC hD hE hF).elim
            · dsimp only [timingProj]
              simp only [Bool.not_true, Bool.not_false, Bool.false_or, Bool.false_eq_true, ↓reduceIte]
              by_cases hwc1 : wc = 1#8
              · subst hwc1; rfl
              · simp [beq_false_of_ne hwc1]
          · rfl
        · rfl

/-- L2.2: The issue gate `coreExecuting` depends solely on `timingProj s` and `run_phase` —
    never on `regs`, `flag_z`, `flag_c`, `pc`, `crc_*`, `line_*`, or external pins. -/
theorem coreExecuting_depends_only_on_timingProj (s1 s2 : CoreState) (rp : Bool)
    (ht : timingProj s1 = timingProj s2) :
    coreExecuting s1 rp = coreExecuting s2 rp := by
  have ⟨hfv, hha, hwa, _, hcs⟩ :
      s1.fetch_valid = s2.fetch_valid ∧ s1.halted = s2.halted ∧
      s1.waiting = s2.waiting ∧ s1.wait_cnt = s2.wait_cnt ∧
      s1.ctl_stall = s2.ctl_stall := by
    cases s1; cases s2
    simpa [timingProj] using ht
  simp [coreExecuting, hfv, hha, hwa, hcs]

/-- L2.3: Unbounded relational `no_data_dependent_latency` theorem (2-copy miter in Lean):
    For any two states `s1, s2` with identical `timingProj` and any inputs `inp1, inp2`
    with matching `(rst_n, run_phase)` that decode the same instruction word whenever
    issuing (`coreExecuting = true`), the next-cycle `timingProj` is 100% identical —
    even if `coreExecWord` differs completely during `WAIT` or `ctl_stall` cycles, and
    regardless of arbitrary differences in `regs[0..3]`, `{Z, C}`, `crc_state`, `line_*`,
    `pm_crc`, `port_ui_in`, `port_uio_in`, or non-fetched SRAM words! -/
theorem no_data_dependent_latency_relational (s1 s2 : CoreState) (inp1 inp2 : CoreInputs)
    (hrst : inp1.rst_n = inp2.rst_n)
    (hrp  : inp1.run_phase = inp2.run_phase)
    (ht   : timingProj s1 = timingProj s2)
    (hw   : coreExecuting s1 inp1.run_phase = true →
            coreExecWord s1 inp1 = coreExecWord s2 inp2) :
    timingProj (coreStep s1 inp1) = timingProj (coreStep s2 inp2) := by
  rw [timingProj_coreStep_eq s1 inp1, timingProj_coreStep_eq s2 inp2, ← hrst, ← hrp, ← ht]
  unfold coreNextTimingProj
  cases h1 : inp1.rst_n; · rfl
  cases h2 : inp1.run_phase; · rfl
  cases h3 : (timingProj s1).fetch_valid; · rfl
  cases h4 : (timingProj s1).halted
  · cases h5 : (timingProj s1).ctl_stall
    · cases h6 : (timingProj s1).waiting
      · have hexec : coreExecuting s1 inp1.run_phase = true := by
          simp [coreExecuting, h2]
          simp [timingProj] at h3 h4 h5 h6
          exact ⟨⟨⟨h3, h4⟩, h6⟩, h5⟩
        rw [hw hexec]
      · rfl
    · rfl
  · rfl

/-- Bind a full 256-word SRAM (`Mem256`) and 256-word Boot ROM (`Mem256`) to `CoreInputs`
    at fetch address `addr`, with arbitrary pin inputs `(ui, uio, crc, sl)`. -/
def mkMemInputs (mem rom : Mem256) (fetchedAddr : BitVec 8)
    (ui uio : BitVec 8) (crc : BitVec 16) (sl : Bool) : CoreInputs :=
  { rst_n         := true
    run_phase     := true
    instr_word    := mem ⟨fetchedAddr.toNat, fetchedAddr.isLt⟩
    rom_word      := rom ⟨fetchedAddr.toNat, fetchedAddr.isLt⟩
    port_ui_in    := ui
    port_uio_in   := uio
    pm_crc        := crc
    serial_loaded := sl }

/-- L2.4: Specialization of `no_data_dependent_latency` over arbitrary 256-word SRAM
    images `mem1, mem2 : Mem256`: when two executions fetch the same address `addr`
    and `mem1[addr] = mem2[addr]` (in particular for any shared `mem : Mem256`),
    their stall/retirement transitions are invariant under arbitrary changes to all
    other 255 SRAM words, all registers `R0..R3`, `{Z, C}`, `pm_crc`, and external pins. -/
theorem no_data_dependent_latency_over_mem256
    (mem1 mem2 rom : Mem256) (addr : BitVec 8)
    (s1 s2 : CoreState)
    (ui1 uio1 ui2 uio2 : BitVec 8) (crc1 crc2 : BitVec 16) (sl : Bool)
    (ht   : timingProj s1 = timingProj s2)
    (hrom : s1.rom_exit = s2.rom_exit)
    (hmem : mem1 ⟨addr.toNat, addr.isLt⟩ = mem2 ⟨addr.toNat, addr.isLt⟩) :
    timingProj (coreStep s1 (mkMemInputs mem1 rom addr ui1 uio1 crc1 sl)) =
    timingProj (coreStep s2 (mkMemInputs mem2 rom addr ui2 uio2 crc2 sl)) := by
  apply no_data_dependent_latency_relational s1 s2
    (mkMemInputs mem1 rom addr ui1 uio1 crc1 sl)
    (mkMemInputs mem2 rom addr ui2 uio2 crc2 sl) rfl rfl ht
  intro _
  change mem1 addr.toFin = mem2 addr.toFin at hmem
  simp [coreExecWord, coreFetchRom, mkMemInputs, hrom, hmem]

/-- L2.5: `WAIT 0` retires in 1 cycle (`isaWordCycles w = 1`, `waiting' = false`, `pc' = pc + 1`). -/
theorem wait_zero_retires_in_1_cycle (s : CoreState) (inp : CoreInputs)
    (hrst : inp.rst_n = true) (hrp : inp.run_phase = true)
    (hexec : coreExecuting s true = true)
    (hop : (decodeWord (coreExecWord s inp)).opcode = OP_WAIT)
    (himm : (decodeWord (coreExecWord s inp)).imm8 = 0#8) :
    let s' := coreStep s inp
    isaWordCycles (coreExecWord s inp) = 1 ∧
    s'.waiting = false ∧ s'.ctl_stall = false ∧ s'.pc = s.pc + 1#8 := by
  simp only [coreExecuting, Bool.and_eq_true, Bool.not_eq_true'] at hexec
  rcases hexec with ⟨⟨⟨⟨_, hfv⟩, hha⟩, hwa⟩, hcs⟩
  have h1 : isaWordCycles (coreExecWord s inp) = 1 := by
    unfold isaWordCycles
    dsimp only
    rw [hop, himm]
    rfl
  have hproj := timingProj_coreStep_eq s inp
  rw [hrst, hrp] at hproj
  have htp : timingProj (coreStep s inp) =
             { (timingProj s) with fetch_valid := true } := by
    rw [hproj]
    unfold coreNextTimingProj
    simp only [timingProj, hfv, hha, hcs, hwa, hop, himm]
    rfl
  have hw' : (coreStep s inp).waiting = false := by
    have := congrArg TimingProj.waiting htp
    simpa [hwa] using this
  have hcs' : (coreStep s inp).ctl_stall = false := by
    have := congrArg TimingProj.ctl_stall htp
    simpa [hcs] using this
  have hpc' : (coreStep s inp).pc = s.pc + 1#8 := by
    have hna : coreNextAddr s inp = s.pc + 1#8 := by
      unfold coreNextAddr
      simp only [hrp, hfv, hha, hcs, hwa, hop, himm]
      rfl
    unfold coreStep
    simp only [hrst, hrp, hfv, hha, hcs, hwa, hop, himm, hna]
    rfl
  exact ⟨h1, hw', hcs', hpc'⟩

/-- Multi-cycle core trace execution under an arbitrary per-cycle input stream `Nat -> CoreInputs`. -/
def coreRunTrace (t0 : Nat) : Nat → CoreState → (Nat → CoreInputs) → CoreState
  | 0, s, _ => s
  | n + 1, s, tr => coreRunTrace (t0 + 1) n (coreStep s (tr t0)) tr

theorem coreRunTrace_add (a b t0 : Nat) (s : CoreState) (tr : Nat → CoreInputs) :
    coreRunTrace t0 (a + b) s tr = coreRunTrace (t0 + a) b (coreRunTrace t0 a s tr) tr := by
  induction a generalizing t0 s with
  | zero => simp [coreRunTrace]
  | succ a' ih =>
    simp only [Nat.succ_add, coreRunTrace]
    rw [ih (t0 + 1)]
    have : t0 + 1 + a' = t0 + (a' + 1) := by omega
    rw [this]

/-- L2.6: Unbounded `WAIT` countdown trajectory theorem — while `s.waiting = true` with
    `wait_cnt.toNat = k + 1` (`k < 255`), for `k` consecutive clock edges under ANY
    external pin/memory trace `tr` (with `rst_n = true, run_phase = true`), `waiting` stays
    `true` and `wait_cnt` reaches `1#8`, then clears `waiting = false` on the `(k + 1)`-th
    stall edge (no early wake-up on `ui_in` or `uio_in` transitions is possible!). -/
theorem wait_stall_countdown_exact :
    ∀ (k : Nat) (t0 : Nat) (s : CoreState) (tr : Nat → CoreInputs),
      (∀ t, (tr t).rst_n = true ∧ (tr t).run_phase = true) →
      s.fetch_valid = true →
      s.halted = false →
      s.ctl_stall = false →
      s.waiting = true →
      s.wait_cnt.toNat = k + 1 →
      k < 255 →
      let sk := coreRunTrace t0 k s tr
      let sEnd := coreRunTrace t0 (k + 1) s tr
      sk.waiting = true ∧ sk.wait_cnt = 1#8 ∧
      sEnd.waiting = false ∧ sEnd.ctl_stall = false ∧ sEnd.halted = false ∧ sEnd.fetch_valid = true
  | 0, t0, s, tr, htr, hfv, hha, hcs, hwa, hwc, _ => by
    have h1 : s.wait_cnt = 1#8 := BitVec.eq_of_toNat_eq (by simpa using hwc)
    rcases htr t0 with ⟨hrst, hrp⟩
    have htp := timingProj_coreStep_eq s (tr t0)
    rw [hrst, hrp] at htp
    have hnext : timingProj (coreStep s (tr t0)) =
        { fetch_valid := true, halted := false, waiting := false, wait_cnt := 1#8, ctl_stall := false } := by
      rw [htp]
      simp [coreNextTimingProj, timingProj, hfv, hha, hcs, hwa, h1]
    refine ⟨hwa, h1, ?_, ?_, ?_, ?_⟩
    · exact congrArg TimingProj.waiting hnext
    · exact congrArg TimingProj.ctl_stall hnext
    · exact congrArg TimingProj.halted hnext
    · exact congrArg TimingProj.fetch_valid hnext
  | k + 1, t0, s, tr, htr, hfv, hha, hcs, hwa, hwc, hk => by
    rcases htr t0 with ⟨hrst, hrp⟩
    have hne1 : (s.wait_cnt == 1#8) = false := by
      apply Bool.eq_false_iff.mpr
      intro heq
      have h' : s.wait_cnt = 1#8 := eq_of_beq heq
      have : s.wait_cnt.toNat = 1 := by rw [h']; rfl
      omega
    let s1 := coreStep s (tr t0)
    have htp := timingProj_coreStep_eq s (tr t0)
    rw [hrst, hrp] at htp
    have hnext : timingProj s1 =
        { fetch_valid := true, halted := false, waiting := true, wait_cnt := s.wait_cnt - 1#8, ctl_stall := false } := by
      change timingProj (coreStep s (tr t0)) = _
      rw [htp]
      simp [coreNextTimingProj, timingProj, hfv, hha, hcs, hwa, hne1]
    have hs1_fv : s1.fetch_valid = true := congrArg TimingProj.fetch_valid hnext
    have hs1_ha : s1.halted = false := congrArg TimingProj.halted hnext
    have hs1_cs : s1.ctl_stall = false := congrArg TimingProj.ctl_stall hnext
    have hs1_wa : s1.waiting = true := congrArg TimingProj.waiting hnext
    have hs1_wc : s1.wait_cnt.toNat = k + 1 := by
      have hw : s1.wait_cnt = s.wait_cnt - 1#8 := congrArg TimingProj.wait_cnt hnext
      rw [hw, BitVec.toNat_sub]
      change (256 - (1#8).toNat + s.wait_cnt.toNat) % 256 = k + 1
      have : (1#8).toNat = 1 := rfl
      omega
    simpa [coreRunTrace, s1] using
      wait_stall_countdown_exact k (t0 + 1) s1 tr htr hs1_fv hs1_ha hs1_cs hs1_wa hs1_wc (by omega)

/-- L2.7: Exact 2-cycle retirement of `WCTL PM_DATA_LO`, `WCTL RUN`, and `RCTL PM_DATA_HI`:
    cycle 1 asserts `ctl_stall = true` (blocking execution on cycle 2), and cycle 2 clears
    `ctl_stall = false` regardless of memory readback data or pin inputs. -/
theorem ctl_two_retires_in_2_cycles (s : CoreState) (inp1 inp2 : CoreInputs)
    (hrst1 : inp1.rst_n = true) (hrp1 : inp1.run_phase = true)
    (hrst2 : inp2.rst_n = true) (hrp2 : inp2.run_phase = true)
    (hexec : coreExecuting s true = true)
    (hctl2 : let d := decodeWord (coreExecWord s inp1)
             (((d.opcode == OP_OUT) && (d.rs == PORT_UI_IN) &&
                ((d.imm8 == CTL_PM_DATA_LO) || (d.imm8 == CTL_RUN))) ||
              ((d.opcode == OP_IN) && (d.rs == PORT_UO_OUT) &&
                (d.imm8 == CTL_PM_DATA_HI))) = true) :
    let s1 := coreStep s inp1
    let s2 := coreStep s1 inp2
    isaWordCycles (coreExecWord s inp1) = 2 ∧
    s1.ctl_stall = true ∧ coreExecuting s1 true = false ∧
    s2.ctl_stall = false ∧ coreExecuting s2 true = true := by
  simp only [coreExecuting, Bool.and_eq_true, Bool.not_eq_true'] at hexec
  rcases hexec with ⟨⟨⟨⟨_, hfv⟩, hha⟩, hwa⟩, hcs⟩
  have hnowait : ((decodeWord (coreExecWord s inp1)).opcode == OP_WAIT) = false := by
    dsimp only at hctl2
    rcases (Bool.or_eq_true _ _).mp hctl2 with h1 | h2
    · have hop : (decodeWord (coreExecWord s inp1)).opcode = OP_OUT :=
        eq_of_beq ((Bool.and_eq_true _ _).mp ((Bool.and_eq_true _ _).mp h1).1).1
      rw [hop]; rfl
    · have hop : (decodeWord (coreExecWord s inp1)).opcode = OP_IN :=
        eq_of_beq ((Bool.and_eq_true _ _).mp ((Bool.and_eq_true _ _).mp h2).1).1
      rw [hop]; rfl
  have hcyc : isaWordCycles (coreExecWord s inp1) = 2 := by
    unfold isaWordCycles
    dsimp only at hctl2 ⊢
    rw [hnowait, hctl2]
    rfl
  let s1 := coreStep s inp1
  have htp1 : timingProj s1 =
      { fetch_valid := true, halted := false, waiting := false, wait_cnt := s.wait_cnt, ctl_stall := true } := by
    change timingProj (coreStep s inp1) = _
    rw [timingProj_coreStep_eq, hrst1, hrp1]
    unfold coreNextTimingProj
    dsimp only at hctl2
    simp only [timingProj, hfv, hha, hcs, hwa, Bool.not_true, Bool.or_self, Bool.false_eq_true, ↓reduceIte]
    rw [hctl2]
    rfl
  have hs1_fv : s1.fetch_valid = true := congrArg TimingProj.fetch_valid htp1
  have hs1_ha : s1.halted = false := congrArg TimingProj.halted htp1
  have hs1_wa : s1.waiting = false := congrArg TimingProj.waiting htp1
  have hs1_cs : s1.ctl_stall = true := congrArg TimingProj.ctl_stall htp1
  have hex1 : coreExecuting s1 true = false := by simp [coreExecuting, hs1_cs]
  let s2 := coreStep s1 inp2
  have htp2 : timingProj s2 =
      { fetch_valid := true, halted := false, waiting := false, wait_cnt := s1.wait_cnt, ctl_stall := false } := by
    change timingProj (coreStep s1 inp2) = _
    rw [timingProj_coreStep_eq, hrst2, hrp2]
    simp [coreNextTimingProj, timingProj, hs1_fv, hs1_ha, hs1_cs, hs1_wa]
  have hs2_fv : s2.fetch_valid = true := congrArg TimingProj.fetch_valid htp2
  have hs2_ha : s2.halted = false := congrArg TimingProj.halted htp2
  have hs2_wa : s2.waiting = false := congrArg TimingProj.waiting htp2
  have hs2_cs : s2.ctl_stall = false := congrArg TimingProj.ctl_stall htp2
  have hex2 : coreExecuting s2 true = true := by
    simp [coreExecuting, hs2_fv, hs2_ha, hs2_wa, hs2_cs]
  exact ⟨hcyc, hs1_cs, hex1, hs2_cs, hex2⟩

/-- L2.8: Exact 9-cycle retirement of `WCTL CRC_BYTE`:
    cycle 1 issues and enters `waiting = true, wait_cnt = 8#8`, cycles 2..8 shift bits while
    stalled, and cycle 9 finishes with `waiting = false` (`isaWordCycles w = 9`), independent
    of `R[rd]`, `CRC_CFG`, `CRC_POLY`, `CRC_STATE`, or external pin transitions. -/
theorem wctl_crc_byte_retires_in_9_cycles (s : CoreState) (tr : Nat → CoreInputs)
    (htr : ∀ t, (tr t).rst_n = true ∧ (tr t).run_phase = true)
    (hexec : coreExecuting s true = true)
    (hwctl : let d := decodeWord (coreExecWord s (tr 0))
             d.opcode = OP_OUT ∧ d.rs = PORT_UI_IN ∧ d.imm8 = CTL_CRC_BYTE) :
    let s1 := coreStep s (tr 0)
    let s8 := coreRunTrace 1 7 s1 tr
    let s9 := coreRunTrace 1 8 s1 tr
    isaWordCycles (coreExecWord s (tr 0)) = 9 ∧
    s1.waiting = true ∧ s1.wait_cnt = 8#8 ∧
    s8.waiting = true ∧ s8.wait_cnt = 1#8 ∧
    s9.waiting = false ∧ coreExecuting s9 true = true := by
  rcases hwctl with ⟨hop, hrs, himm⟩
  simp only [coreExecuting, Bool.and_eq_true, Bool.not_eq_true'] at hexec
  rcases hexec with ⟨⟨⟨⟨_, hfv⟩, hha⟩, hwa⟩, hcs⟩
  rcases htr 0 with ⟨hrst0, hrp0⟩
  have hcyc : isaWordCycles (coreExecWord s (tr 0)) = 9 := by
    unfold isaWordCycles
    dsimp only
    rw [hop, hrs, himm]
    rfl
  let s1 := coreStep s (tr 0)
  have htp1 : timingProj s1 =
      { fetch_valid := true, halted := false, waiting := true, wait_cnt := 8#8, ctl_stall := false } := by
    change timingProj (coreStep s (tr 0)) = _
    rw [timingProj_coreStep_eq, hrst0, hrp0]
    unfold coreNextTimingProj
    simp only [timingProj, hfv, hha, hcs, hwa, hop, hrs, himm]
    rfl
  have hs1_fv : s1.fetch_valid = true := congrArg TimingProj.fetch_valid htp1
  have hs1_ha : s1.halted = false := congrArg TimingProj.halted htp1
  have hs1_cs : s1.ctl_stall = false := congrArg TimingProj.ctl_stall htp1
  have hs1_wa : s1.waiting = true := congrArg TimingProj.waiting htp1
  have hs1_wc : s1.wait_cnt = 8#8 := congrArg TimingProj.wait_cnt htp1
  have hcd := wait_stall_countdown_exact 7 1 s1 tr htr hs1_fv hs1_ha hs1_cs hs1_wa
    (by rw [hs1_wc]; rfl) (by omega)
  dsimp only at hcd
  rcases hcd with ⟨h8w, h8c, h9w, h9cs, h9ha, h9fv⟩
  have hex9 : coreExecuting (coreRunTrace 1 8 s1 tr) true = true := by
    simp [coreExecuting, h9fv, h9ha, h9w, h9cs]
  exact ⟨hcyc, hs1_wa, hs1_wc, h8w, h8c, h9w, hex9⟩

/-! ## Part B: Serial-Load Shift-In Full 256-Word Memory Model (`rtl/protocol_program_memory.v`) -/

/-- Functional update of a 256-word SRAM array at 8-bit address `addr`. -/
def memWrite (m : Mem256) (addr : BitVec 8) (val : BitVec 16) : Mem256 :=
  fun i => if i.val = addr.toNat then val else m i

/-- Exact MSB-first 16-bit shift-in expression `{shift_reg[14:0], serial_in}`
    (`rtl/protocol_program_memory.v` line 214). -/
def loadWordShift (sr : BitVec 16) (serial_in : Bool) : BitVec 16 :=
  (sr.extractLsb' 0 15) ++ (if serial_in then 1#1 else 0#1)

/-- Complete state of `rtl/protocol_program_memory.v` + `RM_IHPSG13_1P_256x16` array. -/
structure LoaderState where
  started       : Bool
  load_active   : Bool
  run_phase     : Bool
  shift_reg     : BitVec 16
  bit_cnt       : BitVec 4
  wr_addr       : BitVec 8
  full          : Bool
  pm_crc        : BitVec 16
  serial_loaded : Bool
  mem           : Mem256

/-- Hardware reset state of `protocol_program_memory.v` (preserving uninitialized SRAM `initMem`). -/
@[simp] def loaderReset (initMem : Mem256) : LoaderState :=
  { started       := false
    load_active   := false
    run_phase     := false
    shift_reg     := 0#16
    bit_cnt       := 0#4
    wr_addr       := 0#8
    full          := false
    pm_crc        := 0#16
    serial_loaded := false
    mem           := initMem }

/-- Exact single-clock-edge transition of `protocol_program_memory.v`
    (with `pm_we = false, pm_crc_clr = false` outside core control writes). -/
def loaderStep (s : LoaderState) (rst_n mode_pin serial_in : Bool) : LoaderState :=
  if !rst_n then
    loaderReset s.mem
  else
    let lw := loadWordShift s.shift_reg serial_in
    let load_wen := s.load_active && mode_pin && (s.bit_cnt == 15#4) && (!s.full)
    let mem' := if load_wen then memWrite s.mem s.wr_addr lw else s.mem
    let crc' := if load_wen then crc16Word s.pm_crc lw else s.pm_crc
    let sl'  := if s.load_active && (!mode_pin) then true else s.serial_loaded
    if !s.started then
      { s with
        started       := true
        load_active   := if mode_pin then true else s.load_active
        run_phase     := if mode_pin then s.run_phase else true
        pm_crc        := crc'
        serial_loaded := sl'
        mem           := mem' }
    else if s.load_active then
      if !mode_pin then
        { s with
          load_active   := false
          run_phase     := true
          pm_crc        := crc'
          serial_loaded := sl'
          mem           := mem' }
      else if s.bit_cnt == 15#4 then
        { s with
          shift_reg     := lw
          bit_cnt       := 0#4
          wr_addr       := if (!s.full) && !(s.wr_addr == 255#8) then s.wr_addr + 1#8 else s.wr_addr
          full          := if (!s.full) && (s.wr_addr == 255#8) then true else s.full
          pm_crc        := crc'
          serial_loaded := sl'
          mem           := mem' }
      else
        { s with
          shift_reg     := lw
          bit_cnt       := s.bit_cnt + 1#4
          pm_crc        := crc'
          serial_loaded := sl'
          mem           := mem' }
    else
      { s with
        pm_crc        := crc'
        serial_loaded := sl'
        mem           := mem' }

/-- Run `loaderStep` under `rst_n = true` over a list of `(mode_pin, serial_in)` edges. -/
def loaderSteps (s : LoaderState) : List (Bool × Bool) → LoaderState
  | [] => s
  | (m, d) :: rest => loaderSteps (loaderStep s true m d) rest

theorem loaderSteps_append (s : LoaderState) (xs ys : List (Bool × Bool)) :
    loaderSteps s (xs ++ ys) = loaderSteps (loaderSteps s xs) ys := by
  induction xs generalizing s with
  | nil => rfl
  | cons hd tl ih => exact ih (loaderStep s true hd.1 hd.2)

/-- L2.9: Mutual exclusion between `load_active` and `run_phase` (plus pre-start quiescence)
    is an inductive invariant across all `loaderStep` transitions from reset
    (justifying the single-port SRAM macro per DR 0005). -/
theorem loader_load_run_mutex_invariant (s : LoaderState) (rst_n mode_pin serial_in : Bool)
    (hpre : s.started = false → s.load_active = false ∧ s.run_phase = false)
    (hmut : !(s.load_active && s.run_phase) = true) :
    let s' := loaderStep s rst_n mode_pin serial_in
    (s'.started = false → s'.load_active = false ∧ s'.run_phase = false) ∧
    !(s'.load_active && s'.run_phase) = true := by
  unfold loaderStep
  cases rst_n
  · simp
  · simp only [Bool.not_true, Bool.false_eq_true, ↓reduceIte]
    cases hs : s.started
    · rcases hpre hs with ⟨hla, hrp⟩
      cases mode_pin <;> simp [hla, hrp]
    · simp only [Bool.not_true, Bool.false_eq_true, ↓reduceIte]
      cases hla : s.load_active
      · simp
      · cases mode_pin
        · simp
        · simp only [Bool.not_true, Bool.false_eq_true, ↓reduceIte]
          cases (s.bit_cnt == 15#4) <;> simpa [hla] using hmut

/-- L2.10: `run_phase` monotonicity (DR 0001 no-reprogram-race rule) — once `started = true`
    and `run_phase = true` (so `load_active = false`), raising `MODE` mid-run with `rst_n = true`
    NEVER re-enters `load_active` and NEVER alters `mem` or `pm_crc`. -/
theorem loader_run_phase_monotonic_no_race (s : LoaderState) (mode_pin serial_in : Bool)
    (hstart : s.started = true) (hrun : s.run_phase = true) (hnoload : s.load_active = false) :
    let s' := loaderStep s true mode_pin serial_in
    s'.started = true ∧ s'.run_phase = true ∧ s'.load_active = false ∧
    s'.mem = s.mem ∧ s'.pm_crc = s.pm_crc := by
  simp [loaderStep, hstart, hrun, hnoload]

/-- L2.11: Mid-word discard on `MODE` drop — dropping `mode_pin = false` during `load_active`
    at ANY `bit_cnt` (`0..15`, including `bit_cnt = 15`!) exits cleanly to `run_phase = true,
    serial_loaded = true` while discarding the partial word (`mem' = mem`, `pm_crc' = pm_crc`). -/
theorem loader_mid_word_discard_on_mode_drop (s : LoaderState) (serial_in : Bool)
    (hstart : s.started = true) (hload : s.load_active = true) :
    let s' := loaderStep s true false serial_in
    s'.load_active = false ∧ s'.run_phase = true ∧ s'.serial_loaded = true ∧
    s'.mem = s.mem ∧ s'.pm_crc = s.pm_crc := by
  simp [loaderStep, hstart, hload]

/-- L2.12: 256-word saturation (`!wrap`) — once `full = true`, shifting any number of extra
    bits while `mode_pin = true` NEVER wraps `wr_addr`, NEVER overwrites `mem`, and NEVER
    perturbs `pm_crc`. -/
theorem loader_256_saturation_no_wrap (s : LoaderState) (serial_in : Bool)
    (hstart : s.started = true) (hload : s.load_active = true) (hfull : s.full = true) :
    let s' := loaderStep s true true serial_in
    s'.full = true ∧ s'.wr_addr = s.wr_addr ∧ s'.mem = s.mem ∧ s'.pm_crc = s.pm_crc := by
  unfold loaderStep
  simp only [Bool.not_true, Bool.false_eq_true, ↓reduceIte, hstart, hload, hfull, Bool.and_false]
  cases (s.bit_cnt == 15#4) <;> simp

/-- 16 MSB-first `(MODE=1, serial_in)` clock edges for one 16-bit program word `w`. -/
def wordLoadEdges (w : BitVec 16) : List (Bool × Bool) :=
  [ (true, w.getLsbD 15), (true, w.getLsbD 14), (true, w.getLsbD 13), (true, w.getLsbD 12),
    (true, w.getLsbD 11), (true, w.getLsbD 10), (true, w.getLsbD 9),  (true, w.getLsbD 8),
    (true, w.getLsbD 7),  (true, w.getLsbD 6),  (true, w.getLsbD 5),  (true, w.getLsbD 4),
    (true, w.getLsbD 3),  (true, w.getLsbD 2),  (true, w.getLsbD 1),  (true, w.getLsbD 0) ]

private theorem loadWordShift_getLsbD (sr : BitVec 16) (b : Bool) (i : Nat) (hi : i < 16) :
    (loadWordShift sr b).getLsbD i = (if i = 0 then b else sr.getLsbD (i - 1)) := by
  unfold loadWordShift
  rw [BitVec.getLsbD_append]
  by_cases h0 : i = 0
  · subst h0; cases b <;> rfl
  · have hlt1 : ¬(i < 1) := by omega
    have hi1 : i - 1 < 15 := by omega
    simp [h0, hlt1, hi1]

private theorem loadWordShift_16_reconstructs (sr : BitVec 16) (w : BitVec 16) :
    loadWordShift (loadWordShift (loadWordShift (loadWordShift
      (loadWordShift (loadWordShift (loadWordShift (loadWordShift
        (loadWordShift (loadWordShift (loadWordShift (loadWordShift
          (loadWordShift (loadWordShift (loadWordShift
            (loadWordShift sr (w.getLsbD 15)) (w.getLsbD 14)) (w.getLsbD 13)) (w.getLsbD 12))
          (w.getLsbD 11)) (w.getLsbD 10)) (w.getLsbD 9)) (w.getLsbD 8))
        (w.getLsbD 7)) (w.getLsbD 6)) (w.getLsbD 5)) (w.getLsbD 4))
      (w.getLsbD 3)) (w.getLsbD 2)) (w.getLsbD 1)) (w.getLsbD 0) = w := by
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  have hb : i = 0 ∨ i = 1 ∨ i = 2 ∨ i = 3 ∨ i = 4 ∨ i = 5 ∨ i = 6 ∨ i = 7 ∨
            i = 8 ∨ i = 9 ∨ i = 10 ∨ i = 11 ∨ i = 12 ∨ i = 13 ∨ i = 14 ∨ i = 15 := by omega
  rcases hb with rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl <;>
    (repeat rw [loadWordShift_getLsbD _ _ _ (by omega)]) <;> rfl

private theorem loaderStep_shift_non15 (s : LoaderState) (b : Bool)
    (hst : s.started = true) (hla : s.load_active = true) (hfu : s.full = false)
    (hne : (s.bit_cnt == 15#4) = false) :
    loaderStep s true true b =
    { s with shift_reg := loadWordShift s.shift_reg b, bit_cnt := s.bit_cnt + 1#4 } := by
  simp [loaderStep, hst, hla, hfu, hne]

private theorem loaderStep_shift_15 (s : LoaderState) (b : Bool)
    (hst : s.started = true) (hla : s.load_active = true) (hfu : s.full = false)
    (h15 : s.bit_cnt = 15#4) :
    loaderStep s true true b =
    { s with
      shift_reg := loadWordShift s.shift_reg b
      bit_cnt   := 0#4
      wr_addr   := if !(s.wr_addr == 255#8) then s.wr_addr + 1#8 else s.wr_addr
      full      := if s.wr_addr == 255#8 then true else s.full
      pm_crc    := crc16Word s.pm_crc (loadWordShift s.shift_reg b)
      mem       := memWrite s.mem s.wr_addr (loadWordShift s.shift_reg b) } := by
  simp [loaderStep, hst, hla, hfu, h15]

/-- L2.13: Exact 16-bit word commit theorem — shifting 16 MSB-first bits of `w` from a
    word-aligned (`bit_cnt = 0`), non-full load-phase state writes `mem'[wr_addr] = w`,
    preserves every other SRAM location, updates `pm_crc' = crc16Word pm_crc w`, resets
    `bit_cnt' = 0`, and advances `(wr_addr, full)` identically to `rtl/protocol_program_memory.v`. -/
theorem loader_16bit_word_commit_exact (s : LoaderState) (w : BitVec 16)
    (hstart : s.started = true) (hload : s.load_active = true)
    (hrun : s.run_phase = false) (hbc : s.bit_cnt = 0#4) (hfull : s.full = false) :
    let s' := loaderSteps s (wordLoadEdges w)
    s'.started = true ∧ s'.load_active = true ∧ s'.run_phase = false ∧
    s'.bit_cnt = 0#4 ∧
    s'.wr_addr = (if !(s.wr_addr == 255#8) then s.wr_addr + 1#8 else s.wr_addr) ∧
    s'.full = (if s.wr_addr == 255#8 then true else s.full) ∧
    s'.pm_crc = crc16Word s.pm_crc w ∧
    s'.mem = memWrite s.mem s.wr_addr w := by
  dsimp only [wordLoadEdges, loaderSteps]
  let st1  := { s    with shift_reg := loadWordShift s.shift_reg    (w.getLsbD 15), bit_cnt := 1#4 }
  let st2  := { st1  with shift_reg := loadWordShift st1.shift_reg  (w.getLsbD 14), bit_cnt := 2#4 }
  let st3  := { st2  with shift_reg := loadWordShift st2.shift_reg  (w.getLsbD 13), bit_cnt := 3#4 }
  let st4  := { st3  with shift_reg := loadWordShift st3.shift_reg  (w.getLsbD 12), bit_cnt := 4#4 }
  let st5  := { st4  with shift_reg := loadWordShift st4.shift_reg  (w.getLsbD 11), bit_cnt := 5#4 }
  let st6  := { st5  with shift_reg := loadWordShift st5.shift_reg  (w.getLsbD 10), bit_cnt := 6#4 }
  let st7  := { st6  with shift_reg := loadWordShift st6.shift_reg  (w.getLsbD 9),  bit_cnt := 7#4 }
  let st8  := { st7  with shift_reg := loadWordShift st7.shift_reg  (w.getLsbD 8),  bit_cnt := 8#4 }
  let st9  := { st8  with shift_reg := loadWordShift st8.shift_reg  (w.getLsbD 7),  bit_cnt := 9#4 }
  let st10 := { st9  with shift_reg := loadWordShift st9.shift_reg  (w.getLsbD 6),  bit_cnt := 10#4 }
  let st11 := { st10 with shift_reg := loadWordShift st10.shift_reg (w.getLsbD 5),  bit_cnt := 11#4 }
  let st12 := { st11 with shift_reg := loadWordShift st11.shift_reg (w.getLsbD 4),  bit_cnt := 12#4 }
  let st13 := { st12 with shift_reg := loadWordShift st12.shift_reg (w.getLsbD 3),  bit_cnt := 13#4 }
  let st14 := { st13 with shift_reg := loadWordShift st13.shift_reg (w.getLsbD 2),  bit_cnt := 14#4 }
  let st15 := { st14 with shift_reg := loadWordShift st14.shift_reg (w.getLsbD 1),  bit_cnt := 15#4 }
  have e1  : loaderStep s    true true (w.getLsbD 15) = st1  := by rw [loaderStep_shift_non15 s _ hstart hload hfull (by rw [hbc]; rfl)]; simp [st1, hbc]
  have e2  : loaderStep st1  true true (w.getLsbD 14) = st2  := loaderStep_shift_non15 st1  _ hstart hload hfull rfl
  have e3  : loaderStep st2  true true (w.getLsbD 13) = st3  := loaderStep_shift_non15 st2  _ hstart hload hfull rfl
  have e4  : loaderStep st3  true true (w.getLsbD 12) = st4  := loaderStep_shift_non15 st3  _ hstart hload hfull rfl
  have e5  : loaderStep st4  true true (w.getLsbD 11) = st5  := loaderStep_shift_non15 st4  _ hstart hload hfull rfl
  have e6  : loaderStep st5  true true (w.getLsbD 10) = st6  := loaderStep_shift_non15 st5  _ hstart hload hfull rfl
  have e7  : loaderStep st6  true true (w.getLsbD 9)  = st7  := loaderStep_shift_non15 st6  _ hstart hload hfull rfl
  have e8  : loaderStep st7  true true (w.getLsbD 8)  = st8  := loaderStep_shift_non15 st7  _ hstart hload hfull rfl
  have e9  : loaderStep st8  true true (w.getLsbD 7)  = st9  := loaderStep_shift_non15 st8  _ hstart hload hfull rfl
  have e10 : loaderStep st9  true true (w.getLsbD 6)  = st10 := loaderStep_shift_non15 st9  _ hstart hload hfull rfl
  have e11 : loaderStep st10 true true (w.getLsbD 5)  = st11 := loaderStep_shift_non15 st10 _ hstart hload hfull rfl
  have e12 : loaderStep st11 true true (w.getLsbD 4)  = st12 := loaderStep_shift_non15 st11 _ hstart hload hfull rfl
  have e13 : loaderStep st12 true true (w.getLsbD 3)  = st13 := loaderStep_shift_non15 st12 _ hstart hload hfull rfl
  have e14 : loaderStep st13 true true (w.getLsbD 2)  = st14 := loaderStep_shift_non15 st13 _ hstart hload hfull rfl
  have e15 : loaderStep st14 true true (w.getLsbD 1)  = st15 := loaderStep_shift_non15 st14 _ hstart hload hfull rfl
  have e16 := loaderStep_shift_15 st15 (w.getLsbD 0) hstart hload hfull rfl
  rw [e1, e2, e3, e4, e5, e6, e7, e8, e9, e10, e11, e12, e13, e14, e15, e16]
  have hrec : loadWordShift st15.shift_reg (w.getLsbD 0) = w :=
    loadWordShift_16_reconstructs s.shift_reg w
  rw [hrec]
  exact ⟨hstart, hload, hrun, rfl, rfl, rfl, rfl, rfl⟩

/-- Prefix of `1 + 16 * k` clock edges loading words `0 .. k-1` of target 256-word image `img`. -/
def fullLoadPrefixEdges (img : Mem256) : Nat → List (Bool × Bool)
  | 0 => [(true, false)]
  | k + 1 =>
    if h : k < 256 then
      fullLoadPrefixEdges img k ++ wordLoadEdges (img ⟨k, h⟩)
    else
      fullLoadPrefixEdges img k

/-- Exact `4,097`-edge (`1` mode-latch + `256 * 16` bit-shift) full-SRAM load schedule. -/
@[irreducible] def fullLoad4097Edges (img : Mem256) : List (Bool × Bool) :=
  fullLoadPrefixEdges img (255 + 1)

theorem fullLoadPrefixEdges_length (img : Mem256) :
    ∀ k : Nat, k ≤ 256 → (fullLoadPrefixEdges img k).length = 1 + 16 * k
  | 0, _ => rfl
  | k + 1, hk => by
    have hlt : k < 256 := by omega
    simp only [fullLoadPrefixEdges, hlt, ↓reduceDIte, List.length_append]
    rw [fullLoadPrefixEdges_length img k (by omega)]
    have hw : (wordLoadEdges (img ⟨k, hlt⟩)).length = 16 := rfl
    rw [hw]; omega

private theorem loader_prefix_induction (initMem img : Mem256) :
    ∀ k : Nat, k ≤ 255 →
      let sk := loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img k)
      sk.started = true ∧ sk.load_active = true ∧ sk.run_phase = false ∧
      sk.bit_cnt = 0#4 ∧ sk.full = false ∧ sk.wr_addr = BitVec.ofNat 8 k ∧
      (∀ a : Fin 256, a.val < k → sk.mem a = img a)
  | 0, _ => by
    refine ⟨rfl, rfl, rfl, rfl, rfl, rfl, ?_⟩
    intro a ha; omega
  | k + 1, hk => by
    have hlt : k < 256 := by omega
    have ih := loader_prefix_induction initMem img k (by omega)
    dsimp only at ih
    rcases ih with ⟨hst, hla, hrp, hbc, hfu, hwa, hmem⟩
    let sk := loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img k)
    have hstep : loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img (k + 1)) =
                 loaderSteps sk (wordLoadEdges (img ⟨k, hlt⟩)) := by
      simp [fullLoadPrefixEdges, hlt, loaderSteps_append, sk]
    rw [hstep]
    have h16 := loader_16bit_word_commit_exact sk (img ⟨k, hlt⟩) hst hla hrp hbc hfu
    dsimp only at h16
    rcases h16 with ⟨hst', hla', hrp', hbc', hwa', hfu', _, hmem'⟩
    have hne255 : (sk.wr_addr == 255#8) = false := by
      rw [hwa]
      apply Bool.eq_false_iff.mpr
      intro heq
      have h1 : (BitVec.ofNat 8 k).toNat = (255#8).toNat := by rw [eq_of_beq heq]
      simp [BitVec.toNat_ofNat, Nat.mod_eq_of_lt hlt] at h1
      omega
    have hwa_next : (BitVec.ofNat 8 k) + 1#8 = BitVec.ofNat 8 (k + 1) := by
      apply BitVec.eq_of_toNat_eq
      have hk1 : k + 1 < 256 := by omega
      simp [BitVec.toNat_add, BitVec.toNat_ofNat, Nat.mod_eq_of_lt hlt, Nat.mod_eq_of_lt hk1]
    rw [hne255] at hwa' hfu'
    rw [hfu] at hfu'
    simp only [Bool.not_false, ↓reduceIte, Bool.false_eq_true] at hwa' hfu'
    rw [hwa, hwa_next] at hwa'
    refine ⟨hst', hla', hrp', hbc', hfu', hwa', ?_⟩
    intro a ha
    rw [hmem']
    unfold memWrite
    have hwr_nat : sk.wr_addr.toNat = k := by
      rw [hwa]; simp [BitVec.toNat_ofNat, Nat.mod_eq_of_lt hlt]
    rw [hwr_nat]
    by_cases hak : a.val = k
    · simp only [hak, ↓reduceIte]
      congr 1
      exact Fin.ext hak.symm
    · simp only [hak, ↓reduceIte]
      exact hmem a (by omega)

private theorem loader_full_n_exact (n len : Nat) (hn : n = 255) (hlen_eq : 1 + 16 * (n + 1) = len)
    (initMem img : Mem256) :
    (fullLoadPrefixEdges img (n + 1)).length = len ∧
    (loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img (n + 1))).full = true ∧
    (loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img (n + 1))).load_active = true ∧
    (loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img (n + 1))).bit_cnt = 0#4 ∧
    (∀ a : Fin 256, (loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img (n + 1))).mem a = img a) ∧
    (loaderStep (loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img (n + 1))) true false false).run_phase = true ∧
    (loaderStep (loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img (n + 1))) true false false).load_active = false ∧
    (loaderStep (loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img (n + 1))) true false false).serial_loaded = true ∧
    (∀ a : Fin 256,
      (loaderStep (loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img (n + 1))) true false false).mem a = img a) := by
  have hlt : n < 256 := by omega
  have hlen : (fullLoadPrefixEdges img (n + 1)).length = len := by
    rw [fullLoadPrefixEdges_length img (n + 1) (by omega), hlen_eq]
  have hpref := loader_prefix_induction initMem img n (by omega)
  dsimp only at hpref
  rcases hpref with ⟨hst, hla, hrp, hbc, hfu, hwa, hmem⟩
  let sn := loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img n)
  have hstep : loaderSteps (loaderReset initMem) (fullLoadPrefixEdges img (n + 1)) =
               loaderSteps sn (wordLoadEdges (img ⟨n, hlt⟩)) := by
    simp [fullLoadPrefixEdges, hlt, loaderSteps_append, sn]
  have h16 := loader_16bit_word_commit_exact sn (img ⟨n, hlt⟩) hst hla hrp hbc hfu
  dsimp only at h16
  rcases h16 with ⟨hst', hla', _, hbc', _, hfu', _, hmem'⟩
  have heq255 : (sn.wr_addr == 255#8) = true := by
    rw [hwa, hn]; rfl
  rw [heq255] at hfu'
  simp only [↓reduceIte] at hfu'
  have hall : ∀ a : Fin 256, (loaderSteps sn (wordLoadEdges (img ⟨n, hlt⟩))).mem a = img a := by
    intro a
    rw [hmem']
    unfold memWrite
    have hwr_nat : sn.wr_addr.toNat = n := by
      rw [hwa]; simp [BitVec.toNat_ofNat, Nat.mod_eq_of_lt hlt]
    rw [hwr_nat]
    by_cases han : a.val = n
    · simp only [han, ↓reduceIte]
      congr 1
      exact Fin.ext han.symm
    · simp only [han, ↓reduceIte]
      have ha_lt : a.val < n := by have := a.isLt; omega
      exact hmem a ha_lt
  have hdrop := loader_mid_word_discard_on_mode_drop
    (loaderSteps sn (wordLoadEdges (img ⟨n, hlt⟩))) false hst' hla'
  dsimp only at hdrop
  rcases hdrop with ⟨hd_la, hd_rp, hd_sl, hd_mem, _⟩
  rw [hstep]
  refine ⟨hlen, hfu', hla', hbc', hall, hd_rp, hd_la, hd_sl, ?_⟩
  intro a
  rw [hd_mem]
  exact hall a

/-- L2.14: Unbounded `4,097`-edge (`1 + 256 * 16`) full-SRAM serial load determinism theorem —
    for ANY arbitrary power-up SRAM state `initMem : Mem256` and ANY arbitrary 256-word program
    image `img : Mem256`, executing the exact `4,097`-edge schedule writes every single word
    `0..255` (`∀ a : Fin 256, s4097.mem a = img a`), saturates `full = true`, and dropping
    `MODE = 0` on edge `4,098` enters `run_phase = true, serial_loaded = true` with the full
    256-word image intact! -/
theorem loader_4097_edge_full_mem256_exact (initMem img : Mem256) :
    (fullLoad4097Edges img).length = 4097 ∧
    (loaderSteps (loaderReset initMem) (fullLoad4097Edges img)).full = true ∧
    (loaderSteps (loaderReset initMem) (fullLoad4097Edges img)).load_active = true ∧
    (loaderSteps (loaderReset initMem) (fullLoad4097Edges img)).bit_cnt = 0#4 ∧
    (∀ a : Fin 256, (loaderSteps (loaderReset initMem) (fullLoad4097Edges img)).mem a = img a) ∧
    (loaderStep (loaderSteps (loaderReset initMem) (fullLoad4097Edges img)) true false false).run_phase = true ∧
    (loaderStep (loaderSteps (loaderReset initMem) (fullLoad4097Edges img)) true false false).load_active = false ∧
    (loaderStep (loaderSteps (loaderReset initMem) (fullLoad4097Edges img)) true false false).serial_loaded = true ∧
    (∀ a : Fin 256,
      (loaderStep (loaderSteps (loaderReset initMem) (fullLoad4097Edges img)) true false false).mem a = img a) := by
  have hdef : ∃ n : Nat, n = 255 ∧ fullLoad4097Edges img = fullLoadPrefixEdges img (n + 1) :=
    ⟨255, rfl, by unfold fullLoad4097Edges; rfl⟩
  rcases hdef with ⟨n, hn, heq⟩
  rw [heq]
  exact loader_full_n_exact n 4097 hn (by subst hn; rfl) initMem img

end Layer2LatencyLoad
