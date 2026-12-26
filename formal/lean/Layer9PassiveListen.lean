-- SPDX-License-Identifier: Apache-2.0
/-
  formal/lean/Layer9PassiveListen.lean

  Layer 9 (Epic #880, Phase 1, Item 3): Passive-Listen Harmlessness Theorems.
  The DR 0027/0030 crossbar protects the unknown-bus nibble (uio[7:4])
  when the supervisor leaves the classifier's output mask clear. The Slot-1
  instantiation follows the committed supervisor through the Slot-1 load
  and applies the pad guarantee to the committed classify_rules image.
  Its proof allows arbitrary classifier transitions, including SRAM writes.

  The separate instruction invariant applies to the immutable-memory models
  syncSramRun and engineRunWithPeerTrace. An initial word scan alone places
  no constraint on instructions fetched from writable hardware SRAM.

  Zero `sorry`, zero custom axioms, zero external dependencies.
-/

import lean.Layer1Isa
import lean.Layer3FetchAhead
import lean.Layer7OpenDrain
import lean.Layer8MultiEngine
import lean.Layer9Eth10btImage

namespace Layer9PassiveListen

open Layer1Isa
open Layer3FetchAhead
open Layer7OpenDrain
open Layer8MultiEngine
open Layer9Eth10btImage

/-! ## Part A: DR 0027 / DR 0030 Crossbar Pin-Mask Harmlessness -/

/-- Unknown-bus lower-Pmod nibble `uio[7:4]` (`W0..W3`, DR 0030 §2–§4, `supervisor.asm` line 15). -/
def BUS_UIO_MASK : BitVec 8 := 0xF0#8

/-- Zero classifier output mask in the DR 0030 listening configuration. -/
def CLASSIFIER_UIO_MASK : BitVec 8 := 0x00#8

private theorem crossbarMux_bit_indep_of_m1_false
    (p : PinMasks4) (v0 v1 v1' v2 v3 : BitVec 8) (i : Nat)
    (hm1 : p.m1.getLsbD i = false) :
    (crossbarMux p v0 v1 v2 v3).getLsbD i = (crossbarMux p v0 v1' v2 v3).getLsbD i := by
  simp [crossbarMux, hm1]

/-- L9.P1: Whenever Engine 1's `PIN_UIO_MASK` has `p.m1 &&& 0xF0 = 0x00` (true at hardware
    reset and under `CLASSIFIER_UIO_MASK = 0x00`), Engine 1's `(out1, dir1, od1)` outputs have
    **zero effect** on `uio_oe[7:4]` and `uio_out[7:4]` for EVERY peer state and pin input. -/
theorem classifier_zero_bus_mask_zero_contribution
    (p : PinMasks4)
    (out0 out1 out1' out2 out3 dir0 dir1 dir1' dir2 dir3 od0 od1 od1' od2 od3 : BitVec 8)
    (hm1 : (p.m1 &&& BUS_UIO_MASK) = 0x00#8) :
    (multiUioOe p out0 out1 out2 out3 dir0 dir1 dir2 dir3 od0 od1 od2 od3) &&& BUS_UIO_MASK =
      (multiUioOe p out0 out1' out2 out3 dir0 dir1' dir2 dir3 od0 od1' od2 od3) &&& BUS_UIO_MASK ∧
    (multiUioOut p out0 out1 out2 out3 od0 od1 od2 od3) &&& BUS_UIO_MASK =
      (multiUioOut p out0 out1' out2 out3 od0 od1' od2 od3) &&& BUS_UIO_MASK := by
  constructor <;>
  (apply BitVec.eq_of_getLsbD_eq; intro i hi)
  · by_cases hbus : BUS_UIO_MASK.getLsbD i = true
    · have h0 : (p.m1 &&& BUS_UIO_MASK).getLsbD i = false := by rw [hm1]; simp
      simp only [BitVec.getLsbD_and, hbus, Bool.and_true] at h0
      simp only [multiUioOe, padUioOe, BitVec.getLsbD_and, BitVec.getLsbD_or,
        BitVec.getLsbD_not, hi, decide_true, Bool.true_and, hbus, Bool.and_true]
      rw [crossbarMux_bit_indep_of_m1_false p od0 od1 od1' od2 od3 i h0,
          crossbarMux_bit_indep_of_m1_false p out0 out1 out1' out2 out3 i h0,
          crossbarMux_bit_indep_of_m1_false p dir0 dir1 dir1' dir2 dir3 i h0]
    · have hbusf : BUS_UIO_MASK.getLsbD i = false := Bool.eq_false_iff.mpr hbus
      simp [BitVec.getLsbD_and, hbusf]
  · by_cases hbus : BUS_UIO_MASK.getLsbD i = true
    · have h0 : (p.m1 &&& BUS_UIO_MASK).getLsbD i = false := by rw [hm1]; simp
      simp only [BitVec.getLsbD_and, hbus, Bool.and_true] at h0
      simp only [multiUioOut, padUioOut, BitVec.getLsbD_and, BitVec.getLsbD_not,
        hi, decide_true, Bool.true_and, hbus, Bool.and_true]
      rw [crossbarMux_bit_indep_of_m1_false p out0 out1 out1' out2 out3 i h0,
          crossbarMux_bit_indep_of_m1_false p od0 od1 od1' od2 od3 i h0]
    · have hbusf : BUS_UIO_MASK.getLsbD i = false := Bool.eq_false_iff.mpr hbus
      simp [BitVec.getLsbD_and, hbusf]

/-- L9.P2: Under `p.m1 = CLASSIFIER_UIO_MASK` (`0x00`), Engine 1's `(out1, dir1, od1)`
    registers cannot influence ANY of the 8 `uio[7:0]` pads (`uio_oe` or `uio_out`). -/
theorem classifier_zero_mask_all_uio_independent
    (p : PinMasks4)
    (out0 out1 out2 out3 dir0 dir1 dir2 dir3 od0 od1 od2 od3 : BitVec 8)
    (hm1 : p.m1 = CLASSIFIER_UIO_MASK) :
    multiUioOe p out0 out1 out2 out3 dir0 dir1 dir2 dir3 od0 od1 od2 od3 =
      multiUioOe p out0 0#8 out2 out3 dir0 0#8 dir2 dir3 od0 0#8 od2 od3 ∧
    multiUioOut p out0 out1 out2 out3 od0 od1 od2 od3 =
      multiUioOut p out0 0#8 out2 out3 od0 0#8 od2 od3 := by
  have hmux : ∀ a b c d : BitVec 8, crossbarMux p a b c d = crossbarMux p a 0#8 c d := by
    intro a b c d
    simp [crossbarMux, hm1, CLASSIFIER_UIO_MASK]
  exact ⟨by unfold multiUioOe; rw [hmux out0 out1 out2 out3, hmux dir0 dir1 dir2 dir3, hmux od0 od1 od2 od3],
         by unfold multiUioOut; rw [hmux out0 out1 out2 out3, hmux od0 od1 od2 od3]⟩

/-- L9.P3: DR 0030 §4 Listening-Phase Bus Non-Drive Theorem —
    From reset through SPI-flash boot (`UIO_DIR = 0x0B` on `uio[3:0]`, arbitrary `out0`
    including `0xFF`) and throughout the entire classifier listening phase (`p.m1, p.m2, p.m3`
    clear on `0xF0`, and Engine 0 `dir0, od0` clear on `0xF0`), **all 4 unknown-bus wires
    `uio[7:4]` stay strictly high-Z (`uio_oe[7:4] = 0`)** regardless of what program or
    register state executes on Classifier Engine 1 (or Engines 2–3)! -/
theorem dr0030_listening_phase_bus_pins_undriven
    (p : PinMasks4)
    (out0 out1 out2 out3 dir0 dir1 dir2 dir3 od0 od1 od2 od3 : BitVec 8)
    (hm1 : (p.m1 &&& BUS_UIO_MASK) = 0x00#8)
    (hm2 : (p.m2 &&& BUS_UIO_MASK) = 0x00#8)
    (hm3 : (p.m3 &&& BUS_UIO_MASK) = 0x00#8)
    (hdir0 : (dir0 &&& BUS_UIO_MASK) = 0x00#8)
    (hod0  : (od0  &&& BUS_UIO_MASK) = 0x00#8) :
    (multiUioOe p out0 out1 out2 out3 dir0 dir1 dir2 dir3 od0 od1 od2 od3) &&& BUS_UIO_MASK = 0x00#8 ∧
    (multiUioOe resetPinMasks out0 out1 out2 out3 0x0B#8 dir1 dir2 dir3 0x00#8 od1 od2 od3) &&& BUS_UIO_MASK = 0x00#8 := by
  have hbit_zero : ∀ (x : BitVec 8) (i : Nat), (x &&& BUS_UIO_MASK) = 0x00#8 →
      BUS_UIO_MASK.getLsbD i = true → x.getLsbD i = false := by
    intro x i hx hb
    have h0 : (x &&& BUS_UIO_MASK).getLsbD i = false := by rw [hx]; simp
    simp only [BitVec.getLsbD_and, hb, Bool.and_true] at h0
    exact h0
  have hmain : ∀ (q : PinMasks4) (d0 o0 : BitVec 8),
      (q.m1 &&& BUS_UIO_MASK) = 0x00#8 →
      (q.m2 &&& BUS_UIO_MASK) = 0x00#8 →
      (q.m3 &&& BUS_UIO_MASK) = 0x00#8 →
      (d0 &&& BUS_UIO_MASK) = 0x00#8 →
      (o0 &&& BUS_UIO_MASK) = 0x00#8 →
      (multiUioOe q out0 out1 out2 out3 d0 dir1 dir2 dir3 o0 od1 od2 od3) &&& BUS_UIO_MASK = 0x00#8 := by
    intro q d0 o0 q1 q2 q3 qd0 qo0
    apply BitVec.eq_of_getLsbD_eq; intro i hi
    by_cases hb : BUS_UIO_MASK.getLsbD i = true
    · have z1 := hbit_zero q.m1 i q1 hb
      have z2 := hbit_zero q.m2 i q2 hb
      have z3 := hbit_zero q.m3 i q3 hb
      have zd0 := hbit_zero d0 i qd0 hb
      have zo0 := hbit_zero o0 i qo0 hb
      simp only [multiUioOe, padUioOe, crossbarMux, BitVec.getLsbD_and, BitVec.getLsbD_or,
        BitVec.getLsbD_not, hi, decide_true, Bool.true_and, BitVec.getLsbD_zero]
      simp [z1, z2, z3, zd0, zo0]
    · simp [BitVec.getLsbD_and, Bool.eq_false_iff.mpr hb]
  exact ⟨hmain p dir0 od0 hm1 hm2 hm3 hdir0 hod0,
         hmain resetPinMasks 0x0B#8 0x00#8 rfl rfl rfl rfl rfl⟩

/-- L9.P4: Constructive negative witness — if `PIN_UIO_MASK` hands unknown-bus wire `W0`
    (`uio[4]`, `0x10`) to Engine 1 and Engine 1 writes `UIO_DIR = 0x10`, `uio_oe[4]` asserts! -/
theorem nonzero_bus_mask_can_drive_bus_counterexample :
    let p := pinMaskStealWrite resetPinMasks 1#2 0x10#8
    (multiUioOe p 0#8 0#8 0#8 0#8 0#8 0x10#8 0#8 0#8 0#8 0#8 0#8 0#8).getLsbD 4 = true :=
  rfl

/-! ## Part B: Instruction-Level Passive-Program Harmlessness (`isPassiveUioWord`) -/

/-- Decidable predicate: 16-bit instruction word `w` is neither `WCTL UIO_DIR` (`0x00`)
    nor `WCTL UIO_OD` (`0x01`). Applied to each fetched instruction, this predicate
    rules out writes to either output-enable register. -/
def isPassiveUioWord (w : BitVec 16) : Bool :=
  let d := decodeWord w
  !((d.opcode == OP_OUT) && (d.rs == PORT_UI_IN) &&
    ((d.imm8 == CTL_UIO_DIR) || (d.imm8 == CTL_UIO_OD)))

private theorem shimLdiSubWord_isPassiveUioWord (rd : BitVec 2) (v : BitVec 8) :
    isPassiveUioWord (shimLdiSubWord rd v) = true := by
  unfold isPassiveUioWord shimLdiSubWord
  rw [decode_encode_roundtrip]
  rfl

private theorem padUioOe_zero_dir_zero_od (out : BitVec 8) :
    padUioOe out 0#8 0#8 = 0#8 := by
  apply BitVec.eq_of_getLsbD_eq; intro i hi
  simp [padUioOe, hi]

/-- L9.P5: Single-step instruction-level invariant — if `s.uio_dir = 0x00` and `s.uio_od = 0x00`
    and any actively issued instruction word satisfies `isPassiveUioWord`, then `coreStep s inp`
    preserves `uio_dir = 0x00 ∧ uio_od = 0x00` for ALL external pin inputs `inp`! -/
theorem passiveUioWord_coreStep_preserves_zero
    (s : CoreState) (inp : CoreInputs)
    (hdir : s.uio_dir = 0#8) (hod : s.uio_od = 0#8)
    (hpass : coreExecuting s inp.run_phase = true → isPassiveUioWord (coreExecWord s inp) = true) :
    (coreStep s inp).uio_dir = 0#8 ∧ (coreStep s inp).uio_od = 0#8 := by
  cases hrst : inp.rst_n
  · simp [coreStep, hrst]
  · cases hrp : inp.run_phase
    · simp [coreStep, hrst, hrp, hdir, hod]
    · by_cases hfv : s.fetch_valid = true
      · by_cases hha : s.halted = true
        · simp [coreStep, hrst, hrp, hfv, hha, hdir, hod]
        · have hhaf : s.halted = false := Bool.eq_false_iff.mpr hha
          by_cases hcs : s.ctl_stall = true
          · simp [coreStep, hrst, hrp, hfv, hhaf, hcs, hdir, hod]
          · have hcsf : s.ctl_stall = false := Bool.eq_false_iff.mpr hcs
            by_cases hwa : s.waiting = true
            · unfold coreStep
              cases (s.wait_cnt == 1#8) <;> simp [hrst, hrp, hfv, hhaf, hcsf, hwa, hdir, hod]
            · have hwaf : s.waiting = false := Bool.eq_false_iff.mpr hwa
              have hexec : coreExecuting s inp.run_phase = true := by
                simp [coreExecuting, hrp, hfv, hhaf, hwaf, hcsf]
              have hpw := hpass hexec
              unfold isPassiveUioWord at hpw
              unfold coreStep
              simp only [hrst, hrp, hfv, hhaf, hcsf, hwaf, Bool.not_true, Bool.not_false,
                Bool.false_or, Bool.false_eq_true, ↓reduceIte]
              generalize decodeWord (coreExecWord s inp) = d at hpw ⊢
              rcases d with ⟨op, rd, rs, imm⟩
              dsimp only at hpw ⊢
              by_cases hop : (op == OP_OUT) = true
              · by_cases hrs : (rs == PORT_UI_IN) = true
                · simp only [hop, hrs, Bool.true_and, Bool.not_eq_true'] at hpw
                  have hop_eq : op = OP_OUT := beq_iff_eq.mp hop
                  have hrs_eq : rs = PORT_UI_IN := beq_iff_eq.mp hrs
                  have hno_dir : (imm == CTL_UIO_DIR) = false := by
                    cases h : (imm == CTL_UIO_DIR) <;> simp [h] at hpw ⊢
                  have hno_od : (imm == CTL_UIO_OD) = false := by
                    cases h : (imm == CTL_UIO_OD) <;> simp [h] at hpw ⊢
                  have hnot_uo : (rs == PORT_UO_OUT) = false := by rw [hrs_eq]; decide
                  have hnot_uio : (rs == PORT_UIO_OUT) = false := by rw [hrs_eq]; decide
                  have hn0 : (op == OP_NOP) = false := by rw [hop_eq]; decide
                  have hn1 : (op == OP_LDI) = false := by rw [hop_eq]; decide
                  have hn2 : (op == OP_MOV) = false := by rw [hop_eq]; decide
                  have hn3 : (op == OP_ADD) = false := by rw [hop_eq]; decide
                  have hn4 : (op == OP_SUB) = false := by rw [hop_eq]; decide
                  have hn5 : (op == OP_AND) = false := by rw [hop_eq]; decide
                  have hn6 : (op == OP_OR)  = false := by rw [hop_eq]; decide
                  have hn7 : (op == OP_XOR) = false := by rw [hop_eq]; decide
                  have hn8 : (op == OP_SHF) = false := by rw [hop_eq]; decide
                  have hn9 : (op == OP_IN)  = false := by rw [hop_eq]; decide
                  simp only [hn0, hn1, hn2, hn3, hn4, hn5, hn6, hn7, hn8, hn9, hop,
                    hnot_uo, hnot_uio, hrs, hno_dir, hno_od, Bool.false_eq_true, ↓reduceIte]
                  exact ⟨by simp only [apply_ite CoreState.uio_dir, hdir, ite_self],
                         by simp only [apply_ite CoreState.uio_od, hod, ite_self]⟩
                · have hrsf : (rs == PORT_UI_IN) = false := Bool.eq_false_iff.mpr hrs
                  exact ⟨by simp only [apply_ite CoreState.uio_dir, hrsf, Bool.false_eq_true, ↓reduceIte, hdir, ite_self],
                         by simp only [apply_ite CoreState.uio_od, hrsf, Bool.false_eq_true, ↓reduceIte, hod, ite_self]⟩
              · have hopf : (op == OP_OUT) = false := Bool.eq_false_iff.mpr hop
                exact ⟨by simp only [apply_ite CoreState.uio_dir, hopf, Bool.false_eq_true, ↓reduceIte, hdir, ite_self],
                       by simp only [apply_ite CoreState.uio_od, hopf, Bool.false_eq_true, ↓reduceIte, hod, ite_self]⟩
      · have hfvf : s.fetch_valid = false := Bool.eq_false_iff.mpr hfv
        simp [coreStep, hrst, hrp, hfvf, hdir, hod]

/-- L9.P6: Unbounded Single-Core Synchronous-SRAM Passive-Program Harmlessness —
    For any immutable 256-word SRAM image `mem : Mem256` containing no `WCTL UIO_DIR` or `WCTL UIO_OD`
    (`∀ a, isPassiveUioWord (mem a) = true`), ANY uninitialized power-up SRAM latch `latch0`,
    ANY arbitrary `ui_in`/`uio_in`/`pm_crc` trace `pins`, and EVERY clock cycle `n : Nat`,
    `uio_dir = 0x00`, `uio_od = 0x00`, and `padUioOe = 0x00` (all 8 `uio` output enables low)! -/
theorem passive_program_syncSramRun_never_drives_uio
    (mem : Mem256)
    (hmem : ∀ a : Fin 256, isPassiveUioWord (mem a) = true)
    (pins : Nat → BitVec 8 × BitVec 8 × BitVec 16)
    (latch0 : BitVec 16) (n : Nat) :
    let s := (syncSramRun mem pins 0 n (coreResetState, latch0)).1
    s.uio_dir = 0#8 ∧
    s.uio_od = 0#8 ∧
    padUioOe s.port_uio_out s.uio_dir s.uio_od = 0#8 := by
  have hgen : ∀ (k t0 : Nat) (s : CoreState) (latch : BitVec 16),
      s.uio_dir = 0#8 → s.uio_od = 0#8 →
      (s.fetch_valid = true → isPassiveUioWord latch = true) →
      (syncSramRun mem pins t0 k (s, latch)).1.uio_dir = 0#8 ∧
      (syncSramRun mem pins t0 k (s, latch)).1.uio_od = 0#8 := by
    intro k
    induction k with
    | zero => intro t0 s latch hd ho _; exact ⟨hd, ho⟩
    | succ m ih =>
      intro t0 s latch hd ho hl
      simp only [syncSramRun]
      rcases hp : pins t0 with ⟨ui, uio, crc⟩
      dsimp only [syncSramCoreStep]
      have hstep := passiveUioWord_coreStep_preserves_zero s
        { rst_n := true, run_phase := true, instr_word := latch, rom_word := 0#16,
          port_ui_in := ui, port_uio_in := uio, pm_crc := crc, serial_loaded := true }
        hd ho (fun hex => by
          have hfv : s.fetch_valid = true := by
            simp only [coreExecuting, Bool.and_eq_true] at hex
            exact hex.1.1.1.2
          simpa [coreExecWord, coreFetchRom] using hl hfv)
      exact ih (t0 + 1) _ _ hstep.1 hstep.2 (fun _ => hmem _)
  rcases hgen n 0 coreResetState latch0 rfl rfl (fun h => by cases h) with ⟨hd, ho⟩
  dsimp only
  exact ⟨hd, ho, by rw [hd, ho]; exact padUioOe_zero_dir_zero_od _⟩

/-- L9.P7: Unbounded DR 0027 Secondary-Engine (`protocol_engine_shim` + SRAM) Passive-Program
    Harmlessness — For any immutable secondary engine SRAM image `prog : Mem256` with
    `∀ a, isPassiveUioWord (prog a) = true`, ANY `rom`, ANY uninitialized SRAM latch `latch0`,
    ANY time-varying reset/enable/mailbox/pin trace `env` (`ui_in`, `uio_in`, `MBOX_DATA`,
    `MBOX_STATUS`), and EVERY clock cycle `n : Nat`, `uio_dir = 0x00`, `uio_od = 0x00`, and
    `padUioOe = 0x00`. The runner holds `e.sram = prog` at every step. -/
theorem passive_program_secondary_engine_never_drives_uio
    (prog rom : Mem256)
    (hprog : ∀ a : Fin 256, isPassiveUioWord (prog a) = true)
    (env : Nat → Bool × Bool × BitVec 8 × BitVec 8 × BitVec 8 × BitVec 16)
    (latch0 : BitVec 16) (n : Nat) :
    let e0 : EngineExecState :=
      { core := coreResetState, shim := shimResetState, sram := prog, latch := latch0 }
    let r := engineRunWithPeerTrace rom true env 0 n e0
    r.core.uio_dir = 0#8 ∧
    r.core.uio_od = 0#8 ∧
    padUioOe r.core.port_uio_out r.core.uio_dir r.core.uio_od = 0#8 := by
  have hgen : ∀ (k t0 : Nat) (e : EngineExecState),
      e.sram = prog →
      e.core.uio_dir = 0#8 →
      e.core.uio_od = 0#8 →
      (e.core.fetch_valid = true → isPassiveUioWord e.latch = true) →
      (engineRunWithPeerTrace rom true env t0 k e).core.uio_dir = 0#8 ∧
      (engineRunWithPeerTrace rom true env t0 k e).core.uio_od = 0#8 := by
    intro k
    induction k with
    | zero => intro t0 e _ hd ho _; exact ⟨hd, ho⟩
    | succ m ih =>
      intro t0 e hsram hd ho hl
      dsimp only [engineRunWithPeerTrace]
      rcases he : env t0 with ⟨rn, act, ext, ui, uio, crc⟩
      let e' := engineStepWithPeerEnv e rom rn act true ext ui uio crc
      have hsram' : e'.sram = prog := hsram
      cases rn
      · have hdir' : e'.core.uio_dir = 0#8 := rfl
        have hod'  : e'.core.uio_od = 0#8 := rfl
        have hl'   : e'.core.fetch_valid = true → isPassiveUioWord e'.latch = true := by
          intro hfv; cases hfv
        exact ih (t0 + 1) e' hsram' hdir' hod' hl'
      · cases act
        · have hdir' : e'.core.uio_dir = 0#8 := by
            show (coreStep e.core _).uio_dir = 0#8
            simp [coreStep, shimWrappedCoreInputs, hd]
          have hod' : e'.core.uio_od = 0#8 := by
            show (coreStep e.core _).uio_od = 0#8
            simp [coreStep, shimWrappedCoreInputs, ho]
          have hl' : e'.core.fetch_valid = true → isPassiveUioWord e'.latch = true := by
            intro hfv
            have hfv_f : e'.core.fetch_valid = false := by
              show (coreStep e.core _).fetch_valid = false
              simp [coreStep, shimWrappedCoreInputs]
            rw [hfv_f] at hfv; cases hfv
          exact ih (t0 + 1) e' hsram' hdir' hod' hl'
        · let raw_rom := rom ⟨e.core.pc.toNat, e.core.pc.isLt⟩
          let inp := shimWrappedCoreInputs e.shim e.core true true e.latch raw_rom ext ui uio crc true
          have hstep := passiveUioWord_coreStep_preserves_zero e.core inp hd ho (fun hex => by
            have hfv : e.core.fetch_valid = true := by
              simp only [coreExecuting, Bool.and_eq_true] at hex
              exact hex.1.1.1.2
            have hlatch_ok : isPassiveUioWord e.latch = true := hl hfv
            have hfr : coreFetchRom e.core true = false := by simp [coreFetchRom]
            dsimp only [inp, coreExecWord, shimWrappedCoreInputs, shimCoreWords]
            rw [hfr]
            simp only [Bool.false_eq_true, ↓reduceIte, Bool.not_false, Bool.and_true]
            cases shimExtRctlValid e.shim true false e.latch raw_rom
            · exact hlatch_ok
            · exact shimLdiSubWord_isPassiveUioWord _ _)
          have hl' : e'.core.fetch_valid = true → isPassiveUioWord e'.latch = true := by
            intro _
            dsimp only [e', engineStepWithPeerEnv]
            have hpmf : corePmFetch e.core true = true := by simp [corePmFetch, coreFetchRom]
            rw [hpmf, hsram]
            exact hprog _
          exact ih (t0 + 1) e' hsram' hstep.1 hstep.2 hl'
  rcases hgen n 0 { core := coreResetState, shim := shimResetState, sram := prog, latch := latch0 }
    rfl rfl rfl (fun h => by cases h) with ⟨hd, ho⟩
  dsimp only
  exact ⟨hd, ho, by rw [hd, ho]; exact padUioOe_zero_dir_zero_od _⟩

/-! ## Part C: Committed Slot-1 Classifier and Supervisor Handoff -/

/-- One supervisor core cycle, fetching the committed word at the current PC.
    The Engine 0 mux in `tt_um_2amlogic_protocol_emulator.v` selects extended
    readback by address. Mailbox data/status and target CRC are observations
    supplied by the environment. Layer 8 handles extended writes. -/
private def supervisorFirmwareStep (st : CoreState × SupervisorState)
    (pins : BitVec 8 × BitVec 8) (readPeripheral : BitVec 8 → BitVec 8) : CoreState × SupervisorState :=
  let (c, sup) := st
  let word := supervisorWord c.pc
  let d := decodeWord word
  let readback :=
    if d.imm8 == CTL_ENG_CTRL then sup.cfg_target_eng ++ 0#2 ++ sup.eng_run_mask
    else if d.imm8 == CTL_PIN_UO_MASK then sup.uo_masks.m0
    else if d.imm8 == CTL_PIN_UIO_MASK then sup.uio_masks.m0
    else if isDr0027ExtIdx d.imm8 then readPeripheral d.imm8
    else 0#8
  let sh := Layer2LatencyLoad.timingProj c
  let inp := shimWrappedCoreInputs sh c true true word 0#16 readback pins.1 pins.2 0#16 true
  let wctl := shimExtWctlValid sh true false word 0#16
  (coreStep c inp, supervisorStep sup true wctl d.imm8 (c.regs.read d.rd) [])

private def supervisorFirmwareRun (pins : Nat → BitVec 8 × BitVec 8)
    (readPeripheral : Nat → BitVec 8 → BitVec 8) (t : Nat) :
      Nat → CoreState × SupervisorState → CoreState × SupervisorState
  | 0, st => st
  | n + 1, st =>
    let cycle := t + n
    supervisorFirmwareStep (supervisorFirmwareRun pins readPeripheral t n st)
      (pins cycle) (readPeripheral cycle)

-- Run from the first supervisor instruction through the release of Slot 1.
private def slot1ReleaseCycles : Nat := 26

private def classifierBeforeLoad (pins : Nat → BitVec 8 × BitVec 8)
    (readPeripheral : Nat → BitVec 8 → BitVec 8) : CoreState × SupervisorState :=
  supervisorFirmwareRun pins readPeripheral 0 slot1ReleaseCycles
    ({ coreResetState with fetch_valid := true }, supervisorResetState)

/-- Depth-16 `16 x 16` exhaustive check over all 256 `BitVec 8` addresses. -/
private theorem all_bv8_check (p : BitVec 8 → Bool)
    (hall : (List.range 16).all (fun hi =>
      (List.range 16).all (fun lo => p (BitVec.ofNat 8 (16 * hi + lo)))) = true) :
    ∀ addr : BitVec 8, p addr = true := by
  intro addr
  have hlt : addr.toNat < 256 := addr.isLt
  let hi := addr.toNat / 16
  let lo := addr.toNat % 16
  have hhi : hi ∈ List.range 16 := List.mem_range.mpr (by omega)
  have hlo : lo ∈ List.range 16 := List.mem_range.mpr (by omega)
  have h1 := List.all_eq_true.mp hall hi hhi
  have h2 := List.all_eq_true.mp h1 lo hlo
  have hdecomp : 16 * hi + lo = addr.toNat := by omega
  have heq : BitVec.ofNat 8 (16 * hi + lo) = addr := by
    apply BitVec.eq_of_toNat_eq
    rw [hdecomp, BitVec.toNat_ofNat, Nat.mod_eq_of_lt hlt]
  simpa [heq] using h2

-- Stop on either exit from the SPI/CRC loader: refusal at poll_mbox (0x08)
-- or successful fallthrough to the ENG_CTRL read at 0xA6.
private def inSlotLoader (pc : BitVec 8) : Bool :=
  0x27#8 ≤ pc && pc < 0xA6#8

/-- Supervisor state after at most the given number of loader cycles, stopping at the first exit.
    Both traces are indexed from the first supervisor instruction. Pins are `(UI_IN, UIO_IN)`. -/
def classifierLoad (pins : Nat → BitVec 8 × BitVec 8)
    (readPeripheral : Nat → BitVec 8 → BitVec 8) : Nat → CoreState × SupervisorState
  | 0 => classifierBeforeLoad pins readPeripheral
  | n + 1 =>
    let st := classifierLoad pins readPeripheral n
    if inSlotLoader st.1.pc then
      let cycle := slot1ReleaseCycles + n
      supervisorFirmwareStep st (pins cycle) (readPeripheral cycle)
    else st

private def ownershipAddress (addr : BitVec 8) : Bool :=
  addr == CTL_ENG_CTRL || addr == CTL_PIN_UO_MASK || addr == CTL_PIN_UIO_MASK

private def ownershipWrite (word : BitVec 16) : Bool :=
  let d := decodeWord word
  d.opcode == OP_OUT && d.rs == PORT_UI_IN && ownershipAddress d.imm8

/-- Engine 1 is selected and stopped, and all secondary output masks are clear. -/
def slot1Released (sup : SupervisorState) : Prop :=
  sup.cfg_target_eng = 1#2 ∧ sup.eng_run_mask = 1#4 ∧
  sup.uo_masks = resetPinMasks ∧ sup.uio_masks = resetPinMasks

set_option maxHeartbeats 4000000 in
set_option maxRecDepth 4096 in
private theorem classifier_before_load_configuration (pins : Nat → BitVec 8 × BitVec 8)
    (readPeripheral : Nat → BitVec 8 → BitVec 8) :
    let st := classifierBeforeLoad pins readPeripheral
    st.1.pc = 0x27#8 ∧ st.1.regs.read 0#2 = 1#8 ∧ slot1Released st.2 := by
  cbv <;> rfl -- proof-obligation: classifier-listen-mask

-- SEC_PM_LO writes during the load may set sec_sw_loaded_1. Only the
-- ownership registers are invariant, independently of pin and register data.
private theorem loader_step_preserves_release (c : CoreState) (sup : SupervisorState)
    (pins : BitVec 8 × BitVec 8) (readPeripheral : BitVec 8 → BitVec 8)
    (inside : inSlotLoader c.pc = true) (h : slot1Released sup) :
    slot1Released (supervisorFirmwareStep (c, sup) pins readPeripheral).2 := by
  have audit : ∀ a, (!inSlotLoader a || !ownershipWrite (supervisorWord a)) = true := by
    apply all_bv8_check
    rfl -- proof-obligation: classifier-loader-ownership
  have safe := audit c.pc
  simp only [inside, Bool.not_true, Bool.false_or, Bool.not_eq_true'] at safe
  let w := supervisorWord c.pc
  let sh := Layer2LatencyLoad.timingProj c
  let addr := (decodeWord w).imm8
  let valid := shimExtWctlValid sh true false w 0#16
  change slot1Released (supervisorStep sup true valid addr _ [])
  cases hv : valid with
  | false => simpa [supervisorStep, slot1Released] using h
  | true =>
    have decoded : (decodeWord w).opcode = OP_OUT ∧ (decodeWord w).rs = PORT_UI_IN := by
      simp [valid, shimExtWctlValid, shimRawExecWord] at hv
      exact ⟨hv.1.1.2, hv.1.2⟩
    change ownershipWrite w = false at safe
    simp [ownershipWrite, decoded.1, decoded.2, ownershipAddress] at safe
    simpa [supervisorStep, slot1Released, addr, safe] using h

set_option maxRecDepth 4096 in
private theorem classifier_load_released (pins : Nat → BitVec 8 × BitVec 8)
    (readPeripheral : Nat → BitVec 8 → BitVec 8) (n : Nat) :
    slot1Released (classifierLoad pins readPeripheral n).2 := by
  induction n with
  | zero => exact (classifier_before_load_configuration pins readPeripheral).2.2
  | succ n ih =>
    simp only [classifierLoad]
    split
    · exact loader_step_preserves_release _ _ _ _ (by assumption) ih
    · exact ih

-- Continue from the full machine state produced by the loader.
private def classifierListeningSupervisor (pins : Nat → BitVec 8 × BitVec 8)
    (readPeripheral : Nat → BitVec 8 → BitVec 8) (cycles : Nat) : SupervisorState :=
  (supervisorFirmwareRun pins readPeripheral (slot1ReleaseCycles + cycles) 13
    (classifierLoad pins readPeripheral cycles)).2

/-- The first post-CRC instruction is ready to execute. -/
def atClassifierStart (c : CoreState) : Prop :=
  c.pc = 0xA6#8 ∧ coreExecuting c true = true

set_option maxHeartbeats 4000000 in
set_option maxRecDepth 4096 in
private theorem classifier_start_configuration (c : CoreState) (sup : SupervisorState)
    (pins : Nat → BitVec 8 × BitVec 8) (readPeripheral : Nat → BitVec 8 → BitVec 8) (t : Nat)
    (success : atClassifierStart c) (released : slot1Released sup) :
    let final := (supervisorFirmwareRun pins readPeripheral t 13 (c, sup)).2
    final.eng_run_mask = 3#4 ∧ final.uio_masks = resetPinMasks := by
  obtain ⟨pc, active⟩ := success
  simp [coreExecuting] at active
  obtain ⟨⟨⟨fv, halt⟩, wait⟩, stall⟩ := active
  cases sup with
  | mk run target uo uio loaded1 loaded2 loaded3 =>
    obtain ⟨rfl, rfl, rfl, rfl⟩ := released
    simp (config := { ground := true }) [supervisorFirmwareRun, supervisorFirmwareStep,
      shimWrappedCoreInputs, shimCoreWords, shimExtRctlValid, shimExtWctlValid, supervisorStep,
      coreStep, coreNextAddr, RegFile.read, RegFile.write, pc, fv, halt, wait, stall] <;>
      rfl -- proof-obligation: classifier-start-ownership

set_option maxRecDepth 4096 in
/-- L9.P8: For arbitrary `UI_IN` and `UIO_IN` traces from release through start,
    any successful committed Slot-1 load selects Engine 1, stops it during
    the stream and starts it with the secondary UIO masks clear. -/
theorem classifyRules_slot1_supervisor_configuration (pins : Nat → BitVec 8 × BitVec 8)
    (readPeripheral : Nat → BitVec 8 → BitVec 8) (cycles : Nat)
    (success : atClassifierStart (classifierLoad pins readPeripheral cycles).1) :
    (classifierBeforeLoad pins readPeripheral).1.pc = 0x27#8 ∧
    (classifierBeforeLoad pins readPeripheral).1.regs.read 0#2 = 1#8 ∧
    slot1Released (classifierLoad pins readPeripheral cycles).2 ∧
    (classifierListeningSupervisor pins readPeripheral cycles).eng_run_mask = 3#4 ∧
    (classifierListeningSupervisor pins readPeripheral cycles).uio_masks = resetPinMasks := by
  obtain ⟨pc, slot, _⟩ := classifier_before_load_configuration pins readPeripheral
  have released := classifier_load_released pins readPeripheral cycles
  exact ⟨pc, slot, released, classifier_start_configuration _ _ pins readPeripheral _ success released⟩

/-- Run an arbitrary classifier transition from the committed, zero-padded
    Slot-1 image. The transition can change memory, latch, and all registers. -/
private def classifyRulesRun (step : Nat → EngineExecState → EngineExecState)
    (latch0 : BitVec 16) : Nat → EngineExecState
  | 0 => { core := coreResetState, shim := shimResetState,
           sram := fun a => classifyRulesWord (BitVec.ofNat 8 a.val), latch := latch0 }
  | n + 1 => step n (classifyRulesRun step latch0 n)

private def listeningSupervisorRun (start : SupervisorState)
    (peerWrites : Nat → List (Bool × BitVec 8 × BitVec 8)) : Nat → SupervisorState
  | 0 => start
  | n + 1 => supervisorStep (listeningSupervisorRun start peerWrites n) true false 0#8 0#8
      (peerWrites n)

/-- L9.P9: While the supervisor is listening (no Engine 0 writes to the
    supervisor controls and Engine 0's own direction/open-drain bits clear
    on the bus), the Slot-1 classifier cannot drive uio[7:4]. Its transition
    and peer WCTL traces are unrestricted, including any SRAM writes. -/
theorem classifyRules_slot1_listening_bus_undriven
    (pins : Nat → BitVec 8 × BitVec 8) (readPeripheral : Nat → BitVec 8 → BitVec 8) (cycles : Nat)
    (success : atClassifierStart (classifierLoad pins readPeripheral cycles).1)
    (step : Nat → EngineExecState → EngineExecState)
    (peerWrites : Nat → List (Bool × BitVec 8 × BitVec 8))
    (latch0 : BitVec 16) (n : Nat) (e0 : CoreState)
    (hdir0 : e0.uio_dir &&& BUS_UIO_MASK = 0#8)
    (hod0 : e0.uio_od &&& BUS_UIO_MASK = 0#8) :
    let sup := listeningSupervisorRun (classifierListeningSupervisor pins readPeripheral cycles) peerWrites n
    let e1 := (classifyRulesRun step latch0 n).core
    (multiUioOe sup.uio_masks e0.port_uio_out e1.port_uio_out 0#8 0#8
      e0.uio_dir e1.uio_dir 0#8 0#8 e0.uio_od e1.uio_od 0#8 0#8) &&& BUS_UIO_MASK = 0#8 := by
  let start := classifierListeningSupervisor pins readPeripheral cycles
  obtain ⟨_, _, _, hrunMask, hmask⟩ :=
    classifyRules_slot1_supervisor_configuration pins readPeripheral cycles success
  have hsup : ∀ k, listeningSupervisorRun start peerWrites k = start := by
    intro k
    induction k with
    | zero => rfl
    | succ k ih =>
      simp only [listeningSupervisorRun, ih]
      have hrun : start.eng_run_mask.getLsbD 0 = true := by
        change (classifierListeningSupervisor pins readPeripheral cycles).eng_run_mask.getLsbD 0 = true
        rw [hrunMask]
        rfl
      exact (non_supervisor_isolation_and_eng0_always_enabled start
        true false 0#8 0#8 (peerWrites k) [] hrun).1
  dsimp only
  rw [hsup, hmask]
  exact (dr0030_listening_phase_bus_pins_undriven resetPinMasks _ _ _ _ _ _ _ _ _ _ _ _
    rfl rfl rfl hdir0 hod0).1

private def classifierScratchWrite (addr : BitVec 8) : Bool :=
  corePmWe { coreResetState with fetch_valid := true }
    { rst_n := true, run_phase := true, instr_word := classifyRulesWord addr,
      rom_word := 0#16, port_ui_in := 0#8, port_uio_in := 0#8, pm_crc := 0#16,
      serial_loaded := true }

/-- L9.P10: The initial Slot-1 words contain no direction or open-drain
    writes, and the three scratch writes really are PM_DATA_LO instructions.
    The crossbar result above is independent of this initial-image audit. -/
theorem classifyRules_initial_image_audit :
    (∀ a : BitVec 8, isPassiveUioWord (classifyRulesWord a) = true) ∧
    classifierScratchWrite 0x2F#8 = true ∧
    classifierScratchWrite 0x48#8 = true ∧
    classifierScratchWrite 0x6F#8 = true := by
  exact ⟨all_bv8_check _ rfl, rfl, rfl, rfl⟩

end Layer9PassiveListen
