-- SPDX-License-Identifier: Apache-2.0
/-
  formal/lean/Layer3FetchAhead.lean

  Layer 3 of the 7-Layer Silicon-to-Host Formal Spine:
  1. DR 0005 fetch-ahead `+1` cycle `run_phase` entry priming (`fetch_valid: false -> true`,
     `pc = 0`, zero architectural side effects) and `PC = 0` issue on cycle 2.
  2. Zero branch bubble on `JMP` and taken/untaken `BZ` and `BNZ`.
  3. Unbounded step-for-step bisimulation between the 1-cycle synchronous-read
     `RM_IHPSG13_1P_256x16_c2_bm_bist` SRAM + fetch-ahead `protocol_core` and the
     ideal 0-wait asynchronous-read DR 0001 reference machine shifted by 1 priming cycle.
  4. `rom_exit` and `fetch_rom` monotonicity (`true -> false` at most once per reset,
     exclusively via `WCTL RUN`).

  Zero `sorry`, zero custom axioms, zero external dependencies.
-/

import lean.Layer1Isa

namespace Layer3FetchAhead

open Layer1Isa

/-- L3.1: Exact DR 0005 `+1` priming cycle at `run_phase` entry — when `fetch_valid = false`
    and `waiting = false` (guaranteed at reset and throughout `run_phase = false`), the first
    clock edge with `rst_n = true, run_phase = true` presents `coreNextAddr = 0x00`, sets
    `fetch_valid := true, pc := 0x00`, and leaves every architectural register, flag, pin,
    and peripheral bit untouched. -/
theorem run_entry_priming_cycle_exact (s : CoreState) (inp : CoreInputs)
    (hrst : inp.rst_n = true) (hrp : inp.run_phase = true)
    (hfv : s.fetch_valid = false) (hwa : s.waiting = false) :
    coreNextAddr s inp = 0#8 ∧
    coreExecuting s true = false ∧
    coreStep s inp = { s with pc := 0#8, fetch_valid := true } := by
  have hna : coreNextAddr s inp = 0#8 := by
    unfold coreNextAddr
    simp [hrp, hfv]
  have hex : coreExecuting s true = false := by
    simp [coreExecuting, hfv]
  have hst : coreStep s inp = { s with pc := 0#8, fetch_valid := true } := by
    unfold coreStep
    simp [hrst, hrp, hfv, hwa, hna]
  exact ⟨hna, hex, hst⟩

/-- L3.2: From `coreResetState`, cycle 1 of `run_phase = true` primes the fetch pipeline
    at `pc = 0x00` and cycle 2 enters with `coreExecuting = true` at `pc = 0x00`. -/
theorem second_run_cycle_executes_addr0 (inp1 : CoreInputs)
    (hrst1 : inp1.rst_n = true) (hrp1 : inp1.run_phase = true) :
    let s1 := coreStep coreResetState inp1
    s1 = { coreResetState with fetch_valid := true, pc := 0#8 } ∧
    coreExecuting s1 true = true ∧
    s1.pc = 0#8 := by
  have h := run_entry_priming_cycle_exact coreResetState inp1 hrst1 hrp1 rfl rfl
  rcases h with ⟨_, _, hst⟩
  dsimp only
  rw [hst]
  exact ⟨rfl, rfl, rfl⟩

/-- L3.3: Zero branch bubble on `JMP target` — `coreNextAddr` drives `target` combinationally
    in the same cycle `JMP` executes, `(coreStep s inp).pc = target`, and `coreExecuting`
    remains `true` on the very next cycle (0 stall/bubble cycles!). -/
theorem jmp_zero_branch_bubble (s : CoreState) (inp : CoreInputs)
    (hrst : inp.rst_n = true) (hrp : inp.run_phase = true)
    (hexec : coreExecuting s true = true)
    (hop : (decodeWord (coreExecWord s inp)).opcode = OP_JMP) :
    let target := (decodeWord (coreExecWord s inp)).imm8
    let s' := coreStep s inp
    coreNextAddr s inp = target ∧
    s'.pc = target ∧
    coreExecuting s' true = true := by
  simp only [coreExecuting, Bool.and_eq_true, Bool.not_eq_true'] at hexec
  rcases hexec with ⟨⟨⟨⟨_, hfv⟩, hha⟩, hwa⟩, hcs⟩
  have hna : coreNextAddr s inp = (decodeWord (coreExecWord s inp)).imm8 := by
    unfold coreNextAddr
    simp only [hrp, hfv, hha, hcs, hwa, hop]
    rfl
  have hst : (coreStep s inp).pc = (decodeWord (coreExecWord s inp)).imm8 ∧
             coreExecuting (coreStep s inp) true = true := by
    unfold coreStep
    simp only [hrst, hrp, hfv, hha, hcs, hwa, hop, hna]
    simp [coreExecuting, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR,
      OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP]
  exact ⟨hna, hst.1, hst.2⟩

/-- L3.4: Zero branch bubble on `BZ target` — both taken (`flag_z = true -> target`) and
    untaken (`flag_z = false -> pc + 1`) branches present the exact next PC combinationally
    to SRAM and keep `coreExecuting = true` on the immediately following cycle. -/
theorem bz_zero_branch_bubble (s : CoreState) (inp : CoreInputs)
    (hrst : inp.rst_n = true) (hrp : inp.run_phase = true)
    (hexec : coreExecuting s true = true)
    (hop : (decodeWord (coreExecWord s inp)).opcode = OP_BZ) :
    let nextPc := if s.flag_z then (decodeWord (coreExecWord s inp)).imm8 else s.pc + 1#8
    let s' := coreStep s inp
    coreNextAddr s inp = nextPc ∧
    s'.pc = nextPc ∧
    coreExecuting s' true = true := by
  simp only [coreExecuting, Bool.and_eq_true, Bool.not_eq_true'] at hexec
  rcases hexec with ⟨⟨⟨⟨_, hfv⟩, hha⟩, hwa⟩, hcs⟩
  have hna : coreNextAddr s inp =
      (if s.flag_z then (decodeWord (coreExecWord s inp)).imm8 else s.pc + 1#8) := by
    unfold coreNextAddr
    simp only [hrp, hfv, hha, hcs, hwa, hop]
    cases s.flag_z <;> rfl
  have hst : (coreStep s inp).pc =
               (if s.flag_z then (decodeWord (coreExecWord s inp)).imm8 else s.pc + 1#8) ∧
             coreExecuting (coreStep s inp) true = true := by
    unfold coreStep
    simp only [hrst, hrp, hfv, hha, hcs, hwa, hop, hna]
    simp [coreExecuting, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR,
      OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_BZ]
  exact ⟨hna, hst.1, hst.2⟩

/-- L3.5: Zero branch bubble on `BNZ target` — both taken (`flag_z = false -> target`) and
    untaken (`flag_z = true -> pc + 1`) branches execute with 0 bubble cycles. -/
theorem bnz_zero_branch_bubble (s : CoreState) (inp : CoreInputs)
    (hrst : inp.rst_n = true) (hrp : inp.run_phase = true)
    (hexec : coreExecuting s true = true)
    (hop : (decodeWord (coreExecWord s inp)).opcode = OP_BNZ) :
    let nextPc := if !s.flag_z then (decodeWord (coreExecWord s inp)).imm8 else s.pc + 1#8
    let s' := coreStep s inp
    coreNextAddr s inp = nextPc ∧
    s'.pc = nextPc ∧
    coreExecuting s' true = true := by
  simp only [coreExecuting, Bool.and_eq_true, Bool.not_eq_true'] at hexec
  rcases hexec with ⟨⟨⟨⟨_, hfv⟩, hha⟩, hwa⟩, hcs⟩
  have hna : coreNextAddr s inp =
      (if !s.flag_z then (decodeWord (coreExecWord s inp)).imm8 else s.pc + 1#8) := by
    unfold coreNextAddr
    simp only [hrp, hfv, hha, hcs, hwa, hop]
    cases s.flag_z <;> rfl
  have hst : (coreStep s inp).pc =
               (if !s.flag_z then (decodeWord (coreExecWord s inp)).imm8 else s.pc + 1#8) ∧
             coreExecuting (coreStep s inp) true = true := by
    unfold coreStep
    simp only [hrst, hrp, hfv, hha, hcs, hwa, hop, hna]
    simp [coreExecuting, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR,
      OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_BNZ]
  exact ⟨hna, hst.1, hst.2⟩

/-! ## Fetch-Ahead vs Ideal Async-Read SRAM Bisimulation (DR 0005) -/

/-- Helper reading a 256-word memory at an 8-bit `BitVec 8` address. -/
@[simp] def memRead8 (mem : Mem256) (a : BitVec 8) : BitVec 16 :=
  mem ⟨a.toNat, a.isLt⟩

/-- Predicate identifying a pure SRAM program word (excludes self-modifying `WCTL PM_DATA_LO`
    and boot-only `WCTL RUN`; includes all 16 opcodes, `WAIT`, `JMP`/`BZ`/`BNZ`, `HALT`,
    `RCTL PM_DATA_HI`, P1 CRC, and P2 line engine!). -/
def isReadOnlySramWord (w : BitVec 16) : Bool :=
  let d := decodeWord w
  !((d.opcode == OP_OUT) && (d.rs == PORT_UI_IN) &&
    ((d.imm8 == CTL_PM_DATA_LO) || (d.imm8 == CTL_RUN)))

/-- Coupled 1-cycle synchronous-read SRAM macro + `protocol_core` transition in run phase
    (`serial_loaded = true`, matching `protocol_program_memory.v` + `protocol_core.v`). -/
def syncSramCoreStep (mem : Mem256) (s : CoreState) (instr_latch : BitVec 16)
    (ui uio : BitVec 8) (crc : BitVec 16) : CoreState × BitVec 16 :=
  let inp : CoreInputs :=
    { rst_n := true, run_phase := true, instr_word := instr_latch, rom_word := 0#16,
      port_ui_in := ui, port_uio_in := uio, pm_crc := crc, serial_loaded := true }
  let sram_addr := if corePmRe s inp then s.pm_addr_r else coreNextAddr s inp
  (coreStep s inp, memRead8 mem sram_addr)

/-- Ideal DR 0001 0-wait asynchronous-read reference machine (`instr_word` valid in the same
    cycle `pc` / `pm_addr_r` is presented, starting directly with `fetch_valid = true`). -/
def asyncIdealStep (mem : Mem256) (s : CoreState)
    (ui uio : BitVec 8) (crc : BitVec 16) : CoreState :=
  let cur_word := if s.ctl_stall && s.stall_pmrd then memRead8 mem s.pm_addr_r else memRead8 mem s.pc
  let inp : CoreInputs :=
    { rst_n := true, run_phase := true, instr_word := cur_word, rom_word := 0#16,
      port_ui_in := ui, port_uio_in := uio, pm_crc := crc, serial_loaded := true }
  coreStep s inp

/-- Inductive fetch-ahead latch invariant relating the synchronous SRAM output register
    `instr_latch` to `CoreState`. -/
def fetchAheadInv (mem : Mem256) (s : CoreState) (instr_latch : BitVec 16) : Prop :=
  s.fetch_valid = true ∧
  s.stall_run = false ∧
  (s.halted = true → s.ctl_stall = false) ∧
  instr_latch = (if s.ctl_stall && s.stall_pmrd then memRead8 mem s.pm_addr_r else memRead8 mem s.pc)

private theorem readOnly_coreStep_post (s : CoreState) (inp : CoreInputs)
    (hrst : inp.rst_n = true) (hrp : inp.run_phase = true)
    (hfv : s.fetch_valid = true) (hha : s.halted = false)
    (hcs : s.ctl_stall = false) (hwa : s.waiting = false) (hsr : s.stall_run = false)
    (hro : isReadOnlySramWord (coreExecWord s inp) = true)
    (hnore : corePmRe s inp = false) :
    let s' := coreStep s inp
    s'.fetch_valid = true ∧ s'.stall_run = false ∧ s'.ctl_stall = false ∧
    s'.pc = coreNextAddr s inp := by
  have hexec : coreExecuting s inp.run_phase = true := by
    simp [coreExecuting, hrp, hfv, hha, hwa, hcs]
  unfold corePmRe at hnore
  rw [hexec] at hnore
  unfold isReadOnlySramWord at hro
  rcases s with ⟨regs, fz, fc, pc, fv, wa, wc, ha, uo, uio, dir, od, pma, pmh, pml,
    cs, spm, srun, srd, rexit, cwm1, crefl, cinv, cptr, cpoly, cst, lcfg, llvl, lprev, lcnt, lstuf⟩
  rcases inp with ⟨rst_n, run_phase, iw, rw_in, ui, uio_in, pmcrc, sl⟩
  dsimp only at hrst hrp hfv hha hcs hwa hsr hro hnore ⊢
  subst hrst; subst hrp; subst hfv; subst hha; subst hcs; subst hwa; subst hsr
  generalize hna_eq : coreNextAddr _ _ = na
  unfold coreStep
  rw [hna_eq]
  simp only [Bool.not_true, Bool.not_false, Bool.false_or, Bool.false_eq_true,
    Bool.true_and, ↓reduceIte] at hro hnore ⊢
  generalize decodeWord (coreExecWord _ _) = d at hro hnore ⊢
  rcases d with ⟨op, rd, rs, imm⟩
  by_cases h0 : op = OP_NOP; · subst h0; simp
  by_cases h1 : op = OP_LDI; · subst h1; simp [OP_NOP, OP_LDI]
  by_cases h2 : op = OP_MOV; · subst h2; simp [OP_NOP, OP_LDI, OP_MOV]
  by_cases h3 : op = OP_ADD; · subst h3; simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD]
  by_cases h4 : op = OP_SUB; · subst h4; simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB]
  by_cases h5 : op = OP_AND; · subst h5; simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND]
  by_cases h6 : op = OP_OR;  · subst h6; simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR]
  by_cases h7 : op = OP_XOR; · subst h7; simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR]
  by_cases h8 : op = OP_SHF; · subst h8; simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF]
  by_cases h9 : op = OP_IN
  · subst h9
    by_cases hr0 : rs = PORT_UI_IN;  · subst hr0; simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, PORT_UI_IN]
    by_cases hr1 : rs = PORT_UIO_IN; · subst hr1; simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, PORT_UI_IN, PORT_UIO_IN]
    by_cases hr2 : rs = PORT_UO_OUT
    · subst hr2
      have hne_pm : (imm == CTL_PM_DATA_HI) = false := by simpa [OP_IN, PORT_UO_OUT] using hnore
      simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN,
        PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, hne_pm]
    · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN,
        beq_false_of_ne hr0, beq_false_of_ne hr1, beq_false_of_ne hr2]
  by_cases hA : op = OP_OUT
  · subst hA
    by_cases hr2 : rs = PORT_UO_OUT;  · subst hr2; simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, PORT_UO_OUT]
    by_cases hr3 : rs = PORT_UIO_OUT; · subst hr3; simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, PORT_UO_OUT, PORT_UIO_OUT]
    by_cases hr0 : rs = PORT_UI_IN
    · subst hr0
      have hnot2 : ((imm == CTL_PM_DATA_LO) || (imm == CTL_RUN)) = false := by
        simpa [OP_OUT, PORT_UI_IN] using hro
      have hno_pmlo : (imm == CTL_PM_DATA_LO) = false := by
        cases h : (imm == CTL_PM_DATA_LO) <;> simp [h] at hnot2 ⊢
      have hno_run : (imm == CTL_RUN) = false := by
        cases h : (imm == CTL_RUN) <;> simp [h] at hnot2 ⊢
      by_cases c0 : imm = CTL_UIO_DIR;    · subst c0; exact ⟨rfl, rfl, rfl, rfl⟩
      by_cases c1 : imm = CTL_UIO_OD;     · subst c1; exact ⟨rfl, rfl, rfl, rfl⟩
      by_cases c2 : imm = CTL_PM_ADDR;    · subst c2; exact ⟨rfl, rfl, rfl, rfl⟩
      by_cases c3 : imm = CTL_PM_DATA_HI; · subst c3; exact ⟨rfl, rfl, rfl, rfl⟩
      by_cases c6 : imm = CTL_CRC_CFG;    · subst c6; exact ⟨rfl, rfl, rfl, rfl⟩
      by_cases c7 : imm = CTL_CRC_POLY;   · subst c7; exact ⟨rfl, rfl, rfl, rfl⟩
      by_cases c8 : imm = CTL_CRC_STATE;  · subst c8; exact ⟨rfl, rfl, rfl, rfl⟩
      by_cases c9 : imm = CTL_CRC_BIT;    · subst c9; exact ⟨rfl, rfl, rfl, rfl⟩
      by_cases c10 : imm = CTL_CRC_BYTE;  · subst c10; exact ⟨rfl, rfl, rfl, rfl⟩
      by_cases c11 : imm = CTL_LINE_CFG;  · subst c11; exact ⟨rfl, rfl, rfl, rfl⟩
      by_cases c12 : imm = CTL_LINE_PUT;  · subst c12; exact ⟨rfl, rfl, rfl, rfl⟩
      simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT,
        PORT_UI_IN, PORT_UO_OUT, PORT_UIO_OUT, hno_pmlo, hno_run,
        beq_false_of_ne c0, beq_false_of_ne c1, beq_false_of_ne c2, beq_false_of_ne c3,
        beq_false_of_ne c6, beq_false_of_ne c7, beq_false_of_ne c8, beq_false_of_ne c9,
        beq_false_of_ne c10, beq_false_of_ne c11, beq_false_of_ne c12]
    · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT,
        beq_false_of_ne hr2, beq_false_of_ne hr3, beq_false_of_ne hr0]
  by_cases hB : op = OP_WAIT
  · subst hB
    by_cases h0_imm : imm = 0#8
    · subst h0_imm; exact ⟨rfl, rfl, rfl, rfl⟩
    · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT,
        h0_imm]
  by_cases hC : op = OP_JMP; · subst hC; exact ⟨rfl, rfl, rfl, rfl⟩
  by_cases hD : op = OP_BZ;  · subst hD; exact ⟨rfl, rfl, rfl, rfl⟩
  by_cases hE : op = OP_BNZ; · subst hE; exact ⟨rfl, rfl, rfl, rfl⟩
  by_cases hF : op = OP_HALT
  · subst hF; exact ⟨rfl, rfl, rfl, rfl⟩
  · exact (op4_exhaust op h0 h1 h2 h3 h4 h5 h6 h7 h8 h9 hA hB hC hD hE hF).elim

/-- L3.6: Single-step fetch-ahead bisimulation lemma — for any read-only 256-word SRAM image
    (`∀ a, isReadOnlySramWord (mem a) = true`), whenever `fetchAheadInv mem s latch` holds,
    `syncSramCoreStep` produces the EXACT same next `CoreState` as `asyncIdealStep` AND
    preserves `fetchAheadInv`! -/
theorem fetchAhead_sync_step_eq_asyncIdeal (mem : Mem256)
    (hro : ∀ a : Fin 256, isReadOnlySramWord (mem a) = true)
    (s : CoreState) (latch : BitVec 16) (ui uio : BitVec 8) (crc : BitVec 16)
    (hinv : fetchAheadInv mem s latch) :
    let res := syncSramCoreStep mem s latch ui uio crc
    res.1 = asyncIdealStep mem s ui uio crc ∧
    fetchAheadInv mem res.1 res.2 := by
  rcases hinv with ⟨hfv, hsr, hhcs, hlatch⟩
  let inp : CoreInputs :=
    { rst_n := true, run_phase := true, instr_word := latch, rom_word := 0#16,
      port_ui_in := ui, port_uio_in := uio, pm_crc := crc, serial_loaded := true }
  have hstep_eq : (syncSramCoreStep mem s latch ui uio crc).1 = asyncIdealStep mem s ui uio crc := by
    simp [syncSramCoreStep, asyncIdealStep, hlatch]
  refine ⟨hstep_eq, ?_⟩
  change fetchAheadInv mem (coreStep s inp)
    (memRead8 mem (if corePmRe s inp then s.pm_addr_r else coreNextAddr s inp))
  by_cases hha : s.halted = true
  · have hcs : s.ctl_stall = false := hhcs hha
    have hno_re : corePmRe s inp = false := by simp [corePmRe, coreExecuting, hha]
    have hna : coreNextAddr s inp = s.pc := by simp [coreNextAddr, inp, hfv, hha]
    have hst : (coreStep s inp).fetch_valid = true ∧
               (coreStep s inp).stall_run = false ∧
               (coreStep s inp).ctl_stall = false ∧
               (coreStep s inp).pc = s.pc := by
      unfold coreStep
      simp [inp, hfv, hha, hcs, hsr, hna]
    rcases hst with ⟨hfv', hsr', hcs', hpc'⟩
    refine ⟨hfv', hsr', fun _ => hcs', ?_⟩
    simp [hno_re, hna, hcs', hpc']
  · have hha_f : s.halted = false := Bool.eq_false_iff.mpr hha
    by_cases hcs : s.ctl_stall = true
    · have hno_re : corePmRe s inp = false := by simp [corePmRe, coreExecuting, hcs]
      have hna : coreNextAddr s inp = s.pc + 1#8 := by
        unfold coreNextAddr
        simp [inp, hfv, hha_f, hcs, hsr]
      have hst : (coreStep s inp).fetch_valid = true ∧
                 (coreStep s inp).stall_run = false ∧
                 (coreStep s inp).ctl_stall = false ∧
                 (coreStep s inp).pc = s.pc + 1#8 := by
        unfold coreStep
        simp [inp, hfv, hha_f, hcs, hsr, hna]
      rcases hst with ⟨hfv', hsr', hcs', hpc'⟩
      refine ⟨hfv', hsr', fun _ => hcs', ?_⟩
      simp [hno_re, hna, hcs', hpc']
    · have hcs_f : s.ctl_stall = false := Bool.eq_false_iff.mpr hcs
      by_cases hwa : s.waiting = true
      · have hno_re : corePmRe s inp = false := by simp [corePmRe, coreExecuting, hwa]
        have hna : coreNextAddr s inp = (if s.wait_cnt == 1#8 then s.pc + 1#8 else s.pc) := by
          unfold coreNextAddr
          simp [inp, hfv, hha_f, hcs_f, hwa]
        have hst : (coreStep s inp).fetch_valid = true ∧
                   (coreStep s inp).stall_run = false ∧
                   (coreStep s inp).ctl_stall = false ∧
                   (coreStep s inp).pc = coreNextAddr s inp := by
          unfold coreStep
          cases (s.wait_cnt == 1#8) <;> simp [inp, hfv, hha_f, hcs_f, hwa, hsr]
        rcases hst with ⟨hfv', hsr', hcs', hpc'⟩
        refine ⟨hfv', hsr', fun _ => hcs', ?_⟩
        simp [hno_re, hcs', hpc']
      · have hwa_f : s.waiting = false := Bool.eq_false_iff.mpr hwa
        by_cases hre : corePmRe s inp = true
        · have hd_re : (decodeWord (coreExecWord s inp)).opcode = OP_IN ∧
                       (decodeWord (coreExecWord s inp)).rs = PORT_UO_OUT ∧
                       (decodeWord (coreExecWord s inp)).imm8 = CTL_PM_DATA_HI := by
            unfold corePmRe at hre
            simp only [Bool.and_eq_true, beq_iff_eq] at hre
            exact ⟨hre.1.1.2, hre.1.2, hre.2⟩
          rcases hd_re with ⟨hop, hrs, himm⟩
          simp only [coreExecWord, coreFetchRom, inp, Bool.not_true, Bool.false_and,
            Bool.false_eq_true, ↓reduceIte] at hop hrs himm
          have hst : (coreStep s inp).fetch_valid = true ∧
                     (coreStep s inp).stall_run = false ∧
                     (coreStep s inp).halted = false ∧
                     (coreStep s inp).ctl_stall = true ∧
                     (coreStep s inp).stall_pmrd = true ∧
                     (coreStep s inp).pm_addr_r = s.pm_addr_r := by
            unfold coreStep
            simp [inp, hfv, hha_f, hcs_f, hwa_f, hsr, hop, hrs, himm,
              OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN,
              PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, CTL_PM_DATA_HI]
          rcases hst with ⟨hfv', hsr', hha', hcs', hspm', hpma'⟩
          refine ⟨hfv', hsr', (fun h => by rw [hha'] at h; cases h), ?_⟩
          simp [hre, hcs', hspm', hpma']
        · have hno_re : corePmRe s inp = false := Bool.eq_false_iff.mpr hre
          have hexw : coreExecWord s inp = memRead8 mem s.pc := by
            simp [coreExecWord, coreFetchRom, inp, hlatch, hcs_f]
          have hro_w : isReadOnlySramWord (coreExecWord s inp) = true := by
            rw [hexw]; exact hro ⟨s.pc.toNat, s.pc.isLt⟩
          have hpost := readOnly_coreStep_post s inp rfl rfl hfv hha_f hcs_f hwa_f hsr hro_w hno_re
          dsimp only at hpost
          rcases hpost with ⟨hfv', hsr', hcs', hpc'⟩
          refine ⟨hfv', hsr', fun _ => hcs', ?_⟩
          simp [hno_re, hcs', hpc']

/-- Multi-cycle trajectory of the coupled synchronous SRAM + fetch-ahead core from `t0`. -/
def syncSramRun (mem : Mem256) (pins : Nat → BitVec 8 × BitVec 8 × BitVec 16) :
    Nat → Nat → CoreState × BitVec 16 → CoreState × BitVec 16
  | _, 0, st => st
  | t0, n + 1, (s, latch) =>
    let (ui, uio, crc) := pins t0
    syncSramRun mem pins (t0 + 1) n (syncSramCoreStep mem s latch ui uio crc)

/-- Multi-cycle trajectory of the ideal 0-wait async-read DR 0001 machine from `t0`. -/
def asyncIdealRun (mem : Mem256) (pins : Nat → BitVec 8 × BitVec 8 × BitVec 16) :
    Nat → Nat → CoreState → CoreState
  | _, 0, s => s
  | t0, n + 1, s =>
    let (ui, uio, crc) := pins t0
    asyncIdealRun mem pins (t0 + 1) n (asyncIdealStep mem s ui uio crc)

private theorem syncSramRun_eq_asyncIdealRun (mem : Mem256)
    (hro : ∀ a : Fin 256, isReadOnlySramWord (mem a) = true)
    (pins : Nat → BitVec 8 × BitVec 8 × BitVec 16) :
    ∀ (n t0 : Nat) (s : CoreState) (latch : BitVec 16),
      fetchAheadInv mem s latch →
      (syncSramRun mem pins t0 n (s, latch)).1 = asyncIdealRun mem pins t0 n s
  | 0, _, _, _, _ => rfl
  | n + 1, t0, s, latch, hinv => by
    rcases hp : pins t0 with ⟨ui, uio, crc⟩
    have h1 := fetchAhead_sync_step_eq_asyncIdeal mem hro s latch ui uio crc hinv
    dsimp only at h1
    rcases h1 with ⟨heq, hinv'⟩
    simp only [syncSramRun, asyncIdealRun, hp]
    rw [← heq]
    exact syncSramRun_eq_asyncIdealRun mem hro pins n (t0 + 1) _ _ hinv'

/-- L3.7: Unbounded DR 0005 `+1`-Cycle Fetch-Ahead Bisimulation Theorem —
    starting from `coreResetState` (with ANY uninitialized power-up SRAM output latch `latch0`),
    for EVERY cycle count `n : Nat`, EVERY read-only 256-word SRAM program `mem : Mem256`,
    and EVERY unbounded external pin stream `pins`, `n + 1` cycles of the physical 1-cycle
    synchronous SRAM + fetch-ahead `protocol_core` reach the **exact same 265-bit `CoreState`**
    as `n` cycles of the ideal 0-wait async-read DR 0001 machine starting from
    `{ coreResetState with fetch_valid := true }` on shifted inputs `pins (k + 1)`! -/
theorem fetchAhead_bisimulates_asyncMachine_shifted_by_1
    (mem : Mem256) (hro : ∀ a : Fin 256, isReadOnlySramWord (mem a) = true)
    (pins : Nat → BitVec 8 × BitVec 8 × BitVec 16)
    (latch0 : BitVec 16) (n : Nat) :
    (syncSramRun mem pins 0 (n + 1) (coreResetState, latch0)).1 =
    asyncIdealRun mem pins 1 n { coreResetState with fetch_valid := true } := by
  simp only [syncSramRun]
  rcases hp0 : pins 0 with ⟨ui0, uio0, crc0⟩
  dsimp only
  have hprime : syncSramCoreStep mem coreResetState latch0 ui0 uio0 crc0 =
                ({ coreResetState with fetch_valid := true }, memRead8 mem 0#8) := rfl
  rw [hprime]
  exact syncSramRun_eq_asyncIdealRun mem hro pins n 1
    { coreResetState with fetch_valid := true } (memRead8 mem 0#8)
    ⟨rfl, rfl, (fun h => by cases h), rfl⟩

/-! ## Boot-ROM Exit & `fetch_rom` Monotonicity (DR 0013) -/

/-- L3.8: `rom_exit` is strictly sticky/monotonic until hardware reset (`rst_n = false`). -/
theorem rom_exit_monotonic (s : CoreState) (inp : CoreInputs)
    (hrst : inp.rst_n = true) (hexit : s.rom_exit = true) :
    (coreStep s inp).rom_exit = true := by
  rcases s with ⟨regs, fz, fc, pc, fv, wa, wc, ha, uo, uio, dir, od, pma, pmh, pml,
    cs, spm, srun, srd, rexit, cwm1, crefl, cinv, cptr, cpoly, cst, lcfg, llvl, lprev, lcnt, lstuf⟩
  rcases inp with ⟨rst_n, run_phase, iw, rw_in, ui, uio_in, pmcrc, sl⟩
  dsimp only at hrst hexit
  subst hrst; subst hexit
  unfold coreStep
  cases run_phase
  · rfl
  · cases fv
    · rfl
    · cases ha
      · cases cs
        · cases wa
          · dsimp only
            simp only [Bool.not_true, Bool.not_false, Bool.false_or, Bool.false_eq_true, ↓reduceIte]
            generalize decodeWord (coreExecWord _ _) = d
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
              · subst hr2; cases (imm == CTL_PM_DATA_HI) <;> rfl
              · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN,
                  beq_false_of_ne hr0, beq_false_of_ne hr1, beq_false_of_ne hr2]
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
                simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT,
                  PORT_UI_IN, PORT_UO_OUT, PORT_UIO_OUT,
                  beq_false_of_ne c0, beq_false_of_ne c1, beq_false_of_ne c2, beq_false_of_ne c3,
                  beq_false_of_ne c4, beq_false_of_ne c5, beq_false_of_ne c6, beq_false_of_ne c7,
                  beq_false_of_ne c8, beq_false_of_ne c9, beq_false_of_ne c10, beq_false_of_ne c11,
                  beq_false_of_ne c12]
              · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT,
                  beq_false_of_ne hr2, beq_false_of_ne hr3, beq_false_of_ne hr0]
            by_cases hB : op = OP_WAIT
            · subst hB
              by_cases h0_imm : imm = 0#8
              · subst h0_imm; rfl
              · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT,
                  h0_imm]
            by_cases hC : op = OP_JMP; · subst hC; rfl
            by_cases hD : op = OP_BZ;  · subst hD; rfl
            by_cases hE : op = OP_BNZ; · subst hE; rfl
            by_cases hF : op = OP_HALT
            · subst hF; rfl
            · exact (op4_exhaust op h0 h1 h2 h3 h4 h5 h6 h7 h8 h9 hA hB hC hD hE hF).elim
          · dsimp only
            simp only [Bool.not_true, Bool.not_false, Bool.false_or, Bool.false_eq_true, ↓reduceIte]
            cases (wc == 1#8) <;> rfl
        · dsimp only
          simp only [Bool.not_true, Bool.not_false, Bool.false_or, Bool.false_eq_true, ↓reduceIte]
          cases srun <;> rfl
      · rfl

/-- L3.9: `rom_exit` can ONLY transition `false -> true` during a `WCTL RUN` stall cycle
    (`run_phase = true ∧ fetch_valid = true ∧ halted = false ∧ ctl_stall = true ∧ stall_run = true`). -/
theorem rom_exit_only_via_wctl_run_stall (s : CoreState) (inp : CoreInputs)
    (hpre : s.rom_exit = false) (hpost : (coreStep s inp).rom_exit = true) :
    inp.rst_n = true ∧ inp.run_phase = true ∧ s.fetch_valid = true ∧
    s.halted = false ∧ s.ctl_stall = true ∧ s.stall_run = true := by
  rcases s with ⟨regs, fz, fc, pc, fv, wa, wc, ha, uo, uio, dir, od, pma, pmh, pml,
    cs, spm, srun, srd, rexit, cwm1, crefl, cinv, cptr, cpoly, cst, lcfg, llvl, lprev, lcnt, lstuf⟩
  rcases inp with ⟨rst_n, run_phase, iw, rw_in, ui, uio_in, pmcrc, sl⟩
  dsimp only at hpre hpost ⊢
  subst hpre
  cases rst_n
  · simp [coreStep] at hpost
  · cases run_phase
    · simp [coreStep] at hpost
    · cases fv
      · simp [coreStep] at hpost
      · cases ha
        · cases cs
          · -- When ctl_stall = false, no instruction ever sets rom_exit directly!
            exfalso
            have hfalse : (coreStep
                { regs := regs, flag_z := fz, flag_c := fc, pc := pc, fetch_valid := true, waiting := wa,
                  wait_cnt := wc, halted := false, port_uo_out := uo, port_uio_out := uio, uio_dir := dir,
                  uio_od := od, pm_addr_r := pma, pm_hi := pmh, pm_lo := pml, ctl_stall := false,
                  stall_pmrd := spm, stall_run := srun, stall_rd := srd, rom_exit := false, crc_wm1 := cwm1,
                  crc_refl := crefl, crc_inv := cinv, crc_ptr := cptr, crc_poly := cpoly, crc_state := cst,
                  line_cfg := lcfg, line_lvl := llvl, line_prev := lprev, line_cnt := lcnt, line_stuf := lstuf }
                { rst_n := true, run_phase := true, instr_word := iw, rom_word := rw_in, port_ui_in := ui,
                  port_uio_in := uio_in, pm_crc := pmcrc, serial_loaded := sl }).rom_exit = false := by
              unfold coreStep
              cases wa
              · dsimp only
                simp only [Bool.not_true, Bool.not_false, Bool.false_or, Bool.false_eq_true, ↓reduceIte]
                generalize decodeWord (coreExecWord _ _) = d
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
                  · subst hr2; cases (imm == CTL_PM_DATA_HI) <;> rfl
                  · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN,
                      beq_false_of_ne hr0, beq_false_of_ne hr1, beq_false_of_ne hr2]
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
                    simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT,
                      PORT_UI_IN, PORT_UO_OUT, PORT_UIO_OUT,
                      beq_false_of_ne c0, beq_false_of_ne c1, beq_false_of_ne c2, beq_false_of_ne c3,
                      beq_false_of_ne c4, beq_false_of_ne c5, beq_false_of_ne c6, beq_false_of_ne c7,
                      beq_false_of_ne c8, beq_false_of_ne c9, beq_false_of_ne c10, beq_false_of_ne c11,
                      beq_false_of_ne c12]
                  · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT,
                      beq_false_of_ne hr2, beq_false_of_ne hr3, beq_false_of_ne hr0]
                by_cases hB : op = OP_WAIT
                · subst hB
                  by_cases h0_imm : imm = 0#8
                  · subst h0_imm; rfl
                  · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT,
                      h0_imm]
                by_cases hC : op = OP_JMP; · subst hC; rfl
                by_cases hD : op = OP_BZ;  · subst hD; rfl
                by_cases hE : op = OP_BNZ; · subst hE; rfl
                by_cases hF : op = OP_HALT
                · subst hF; rfl
                · exact (op4_exhaust op h0 h1 h2 h3 h4 h5 h6 h7 h8 h9 hA hB hC hD hE hF).elim
              · dsimp only
                simp only [Bool.not_true, Bool.not_false, Bool.false_or, Bool.false_eq_true, ↓reduceIte]
                cases (wc == 1#8) <;> rfl
            rw [hfalse] at hpost
            cases hpost
          · cases srun
            · simp [coreStep] at hpost
            · exact ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩
        · simp [coreStep] at hpost

/-- L3.10: `stall_run` can ONLY transition `false -> true` when executing `WCTL RUN`
    (`opcode = OP_OUT ∧ rs = PORT_UI_IN ∧ imm8 = CTL_RUN`). -/
theorem stall_run_only_via_wctl_run (s : CoreState) (inp : CoreInputs)
    (hpre : s.stall_run = false) (hpost : (coreStep s inp).stall_run = true) :
    coreExecuting s inp.run_phase = true ∧
    let d := decodeWord (coreExecWord s inp)
    d.opcode = OP_OUT ∧ d.rs = PORT_UI_IN ∧ d.imm8 = CTL_RUN := by
  rcases s with ⟨regs, fz, fc, pc, fv, wa, wc, ha, uo, uio, dir, od, pma, pmh, pml,
    cs, spm, srun, srd, rexit, cwm1, crefl, cinv, cptr, cpoly, cst, lcfg, llvl, lprev, lcnt, lstuf⟩
  rcases inp with ⟨rst_n, run_phase, iw, rw_in, ui, uio_in, pmcrc, sl⟩
  dsimp only at hpre hpost ⊢
  subst hpre
  cases rst_n; · simp [coreStep] at hpost
  cases run_phase; · simp [coreStep] at hpost
  cases fv; · simp [coreStep] at hpost
  cases ha
  · cases cs
    · cases wa
      · refine ⟨rfl, ?_⟩
        by_cases hok : (let d := decodeWord (coreExecWord
            { regs := regs, flag_z := fz, flag_c := fc, pc := pc, fetch_valid := true, waiting := false,
              wait_cnt := wc, halted := false, port_uo_out := uo, port_uio_out := uio, uio_dir := dir,
              uio_od := od, pm_addr_r := pma, pm_hi := pmh, pm_lo := pml, ctl_stall := false,
              stall_pmrd := spm, stall_run := false, stall_rd := srd, rom_exit := rexit, crc_wm1 := cwm1,
              crc_refl := crefl, crc_inv := cinv, crc_ptr := cptr, crc_poly := cpoly, crc_state := cst,
              line_cfg := lcfg, line_lvl := llvl, line_prev := lprev, line_cnt := lcnt, line_stuf := lstuf }
            { rst_n := true, run_phase := true, instr_word := iw, rom_word := rw_in, port_ui_in := ui,
              port_uio_in := uio_in, pm_crc := pmcrc, serial_loaded := sl })
            d.opcode = OP_OUT ∧ d.rs = PORT_UI_IN ∧ d.imm8 = CTL_RUN)
        · exact hok
        · exfalso
          have hfalse : (coreStep
              { regs := regs, flag_z := fz, flag_c := fc, pc := pc, fetch_valid := true, waiting := false,
                wait_cnt := wc, halted := false, port_uo_out := uo, port_uio_out := uio, uio_dir := dir,
                uio_od := od, pm_addr_r := pma, pm_hi := pmh, pm_lo := pml, ctl_stall := false,
                stall_pmrd := spm, stall_run := false, stall_rd := srd, rom_exit := rexit, crc_wm1 := cwm1,
                crc_refl := crefl, crc_inv := cinv, crc_ptr := cptr, crc_poly := cpoly, crc_state := cst,
                line_cfg := lcfg, line_lvl := llvl, line_prev := lprev, line_cnt := lcnt, line_stuf := lstuf }
              { rst_n := true, run_phase := true, instr_word := iw, rom_word := rw_in, port_ui_in := ui,
                port_uio_in := uio_in, pm_crc := pmcrc, serial_loaded := sl }).stall_run = false := by
            unfold coreStep
            dsimp only at hok ⊢
            simp only [Bool.not_true, Bool.not_false, Bool.false_or, Bool.false_eq_true, ↓reduceIte]
            generalize decodeWord (coreExecWord _ _) = d at hok ⊢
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
              · subst hr2; cases (imm == CTL_PM_DATA_HI) <;> rfl
              · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN,
                  beq_false_of_ne hr0, beq_false_of_ne hr1, beq_false_of_ne hr2]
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
                by_cases c5 : imm = CTL_RUN
                · exfalso; exact hok ⟨rfl, rfl, c5⟩
                by_cases c6 : imm = CTL_CRC_CFG;    · subst c6; rfl
                by_cases c7 : imm = CTL_CRC_POLY;   · subst c7; rfl
                by_cases c8 : imm = CTL_CRC_STATE;  · subst c8; rfl
                by_cases c9 : imm = CTL_CRC_BIT;    · subst c9; rfl
                by_cases c10 : imm = CTL_CRC_BYTE;  · subst c10; rfl
                by_cases c11 : imm = CTL_LINE_CFG;  · subst c11; rfl
                by_cases c12 : imm = CTL_LINE_PUT;  · subst c12; rfl
                simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT,
                  PORT_UI_IN, PORT_UO_OUT, PORT_UIO_OUT,
                  beq_false_of_ne c0, beq_false_of_ne c1, beq_false_of_ne c2, beq_false_of_ne c3,
                  beq_false_of_ne c4, beq_false_of_ne c5, beq_false_of_ne c6, beq_false_of_ne c7,
                  beq_false_of_ne c8, beq_false_of_ne c9, beq_false_of_ne c10, beq_false_of_ne c11,
                  beq_false_of_ne c12]
              · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT,
                  beq_false_of_ne hr2, beq_false_of_ne hr3, beq_false_of_ne hr0]
            by_cases hB : op = OP_WAIT
            · subst hB
              by_cases h0_imm : imm = 0#8
              · subst h0_imm; rfl
              · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT,
                  h0_imm]
            by_cases hC : op = OP_JMP; · subst hC; rfl
            by_cases hD : op = OP_BZ;  · subst hD; rfl
            by_cases hE : op = OP_BNZ; · subst hE; rfl
            by_cases hF : op = OP_HALT
            · subst hF; rfl
            · exact (op4_exhaust op h0 h1 h2 h3 h4 h5 h6 h7 h8 h9 hA hB hC hD hE hF).elim
          rw [hfalse] at hpost
          cases hpost
      · unfold coreStep at hpost
        dsimp only at hpost
        simp only [Bool.not_true, Bool.not_false, Bool.false_or, Bool.false_eq_true, ↓reduceIte] at hpost
        by_cases hwc1 : wc = 1#8
        · subst hwc1; simp at hpost
        · simp [beq_false_of_ne hwc1] at hpost
    · simp [coreStep] at hpost
  · simp [coreStep] at hpost

/-- L3.11: `fetch_rom` (`BOOT_STATUS[1]`) monotonicity — once `coreFetchRom` becomes `false`
    (either via serial load or `WCTL RUN`), it NEVER returns to `true` while `rst_n = true`
    (assuming sticky `serial_loaded`: `sl1 = true -> sl2 = true`). -/
theorem fetch_rom_monotonic_at_most_once (s : CoreState) (inp : CoreInputs) (sl1 sl2 : Bool)
    (hsl : sl1 = true → sl2 = true) (hrst : inp.rst_n = true)
    (hoff : coreFetchRom s sl1 = false) :
    coreFetchRom (coreStep s inp) sl2 = false := by
  cases sl1
  · have hexit : s.rom_exit = true := by
      cases hr : s.rom_exit
      · simp [coreFetchRom, hr] at hoff
      · rfl
    have hexit' := rom_exit_monotonic s inp hrst hexit
    simp [coreFetchRom, hexit']
  · rw [hsl rfl]
    simp [coreFetchRom]

/-- L3.12: Completing a serial load (`serial_loaded = true`) immediately bypasses the Boot ROM
    (`coreFetchRom = false`) and enables SRAM fetch (`corePmFetch = true`). -/
theorem serial_load_bypasses_boot_rom (s : CoreState) :
    coreFetchRom s true = false ∧ corePmFetch s true = true := by
  simp [coreFetchRom, corePmFetch]

end Layer3FetchAhead
