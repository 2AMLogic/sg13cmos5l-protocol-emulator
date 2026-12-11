-- SPDX-License-Identifier: Apache-2.0
/-
  formal/lean/Layer7OpenDrain.lean

  Layer 7 of the 7-Layer Silicon-to-Host Formal Spine:
  `UIO_OD` open-drain pad glitch freedom under arbitrary independent net skew
  `(d_out, d_oe)` (DR 0020 / issue #244), constructive counterexample showing
  the pre-DR-0020 unmasked `uio_out` active-high drive glitch, reset high-Z
  pad safety, Boot-ROM open-drain dominance over `UIO_DIR`, and `uo_out`
  load-phase CRC / run-phase isolation (`src/tt_um_2amlogic_protocol_emulator.v`).

  Zero `sorry`, zero custom axioms, zero external dependencies.
-/

import lean.Layer1Isa

namespace Layer7OpenDrain

open Layer1Isa

/-- Top-level `uio_out` equation (`src/tt_um_2amlogic_protocol_emulator.v` line 203):
    `assign uio_out = core_uio_out & ~uio_od;` -/
def padUioOut (core_uio_out uio_od : BitVec 8) : BitVec 8 :=
  core_uio_out &&& (~~~uio_od)

/-- Top-level `uio_oe` equation (`src/tt_um_2amlogic_protocol_emulator.v` line 204):
    `assign uio_oe = (uio_od & ~core_uio_out) | (~uio_od & uio_dir);` -/
def padUioOe (core_uio_out uio_dir uio_od : BitVec 8) : BitVec 8 :=
  (uio_od &&& (~~~core_uio_out)) ||| ((~~~uio_od) &&& uio_dir)

/-- Top-level `uo_out` load-phase CRC / run-phase mux (`src/tt_um_2amlogic_protocol_emulator.v`
    lines 220-222): `assign uo_out = run_phase ? core_uo_out : ui_in[1] ? pm_crc[15:8] : pm_crc[7:0];` -/
def topUoOut (run_phase ui_in_bit1 : Bool) (core_uo_out : BitVec 8) (pm_crc : BitVec 16) : BitVec 8 :=
  if run_phase then core_uo_out
  else if ui_in_bit1 then pm_crc.extractLsb' 8 8
  else pm_crc.extractLsb' 0 8

/-- Pre-DR-0020 unmasked `uio_out` equation (`assign uio_out = core_uio_out;`). -/
def legacyUnmaskedPadUioOut (core_uio_out : BitVec 8) : BitVec 8 :=
  core_uio_out

/-- L7.1: Whenever `uio_od[i] = 1`, `uio_out[i] = 0` unconditionally for every pin `i < 8`. -/
theorem uio_od_forces_uio_out_low (core_uio_out uio_od : BitVec 8) (i : Nat) (hi : i < 8)
    (hod : uio_od.getLsbD i = true) :
    (padUioOut core_uio_out uio_od).getLsbD i = false := by
  simp [padUioOut, hi, hod]

/-- L7.2: Unconditional bitwise open-drain non-contention theorem —
    `(uio_out & uio_oe & uio_od) == 8'h00` for ALL `(core_uio_out, uio_dir, uio_od)`. -/
theorem uio_open_drain_never_drives_high_bitwise (core_uio_out uio_dir uio_od : BitVec 8) :
    (padUioOut core_uio_out uio_od) &&& (padUioOe core_uio_out uio_dir uio_od) &&& uio_od = 0x00#8 := by
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  simp only [padUioOut, padUioOe, BitVec.getLsbD_and, BitVec.getLsbD_or,
    BitVec.getLsbD_not, hi, decide_true, Bool.true_and, BitVec.getLsbD_zero]
  cases (uio_od.getLsbD i) <;> cases (core_uio_out.getLsbD i) <;> cases (uio_dir.getLsbD i) <;> rfl

/-- L7.3: Exact per-pin open-drain drive table — when `uio_od[i] = 1`, `uio_out[i] = 0`
    and `uio_oe[i] = ~core_uio_out[i]` (`0` pulls low; `1` floats high-Z regardless of `uio_dir[i]`). -/
theorem uio_od_open_drain_pin_semantics (core_uio_out uio_dir uio_od : BitVec 8)
    (i : Nat) (hi : i < 8) (hod : uio_od.getLsbD i = true) :
    (padUioOut core_uio_out uio_od).getLsbD i = false ∧
    (padUioOe core_uio_out uio_dir uio_od).getLsbD i = !(core_uio_out.getLsbD i) := by
  simp only [BitVec.getLsbD_eq_getElem, hi] at hod
  simp [padUioOut, padUioOe, hi, hod]

/-- L7.4: Exact per-pin push-pull / input table — when `uio_od[i] = 0`, `uio_out[i] = core_uio_out[i]`
    and `uio_oe[i] = uio_dir[i]`. -/
theorem uio_push_pull_pin_semantics (core_uio_out uio_dir uio_od : BitVec 8)
    (i : Nat) (hi : i < 8) (hod : uio_od.getLsbD i = false) :
    (padUioOut core_uio_out uio_od).getLsbD i = core_uio_out.getLsbD i ∧
    (padUioOe core_uio_out uio_dir uio_od).getLsbD i = uio_dir.getLsbD i := by
  simp only [BitVec.getLsbD_eq_getElem, hi] at hod
  simp [padUioOut, padUioOe, hi, hod]

/-- L7.5: Physical transport-skew glitch-freedom theorem (DR 0020) —
    for ANY time-indexed signal traces `outTr dirTr odTr : Nat -> BitVec 8` and ANY
    arbitrary independent net/pad routing delays `d_out d_oe : Nat`, at any physical
    instant `t >= d_out` where `odTr (t - d_out)` holds pin `i` in open-drain mode,
    the pad NEVER sees active high drive (`pad_out[i] = 1 && pad_oe[i] = 1`), regardless
    of whether `uio_out` arrives nanoseconds before or after `uio_oe`! -/
theorem uio_od_arbitrary_skew_glitch_free
    (outTr dirTr odTr : Nat → BitVec 8)
    (t d_out d_oe i : Nat) (hi : i < 8)
    (hod : (odTr (t - d_out)).getLsbD i = true) :
    let pad_out_at_t := (padUioOut (outTr (t - d_out)) (odTr (t - d_out))).getLsbD i
    let pad_oe_at_t  := (padUioOe  (outTr (t - d_oe))  (dirTr (t - d_oe))  (odTr (t - d_oe))).getLsbD i
    !(pad_out_at_t && pad_oe_at_t) = true := by
  have hlow := uio_od_forces_uio_out_low (outTr (t - d_out)) (odTr (t - d_out)) i hi hod
  simp [hlow]

/-- L7.6: Constructive counterexample demonstrating why DR 0020's `~uio_od` mask on `uio_out`
    is physically necessary — under the pre-DR-0020 unmasked `uio_out = core_uio_out` design,
    a `0 -> 1` open-drain release (`t=0: out=0x00`, `t=1: out=0xFF`, `od=0xFF`) with
    1-unit skew (`d_out = 0, d_oe = 1`) actively drives `pad_out[0] = 1` with `pad_oe[0] = 1`
    at `t = 1` onto the shared open-drain bus! -/
theorem pre_dr0020_unmasked_uio_out_skews_high_glitch :
    let outTr : Nat → BitVec 8 := fun t => if t == 0 then 0x00#8 else 0xFF#8
    let dirTr : Nat → BitVec 8 := fun _ => 0x00#8
    let odTr  : Nat → BitVec 8 := fun _ => 0xFF#8
    let t := 1
    let d_out := 0
    let d_oe  := 1
    let pad_out_legacy := (legacyUnmaskedPadUioOut (outTr (t - d_out))).getLsbD 0
    let pad_oe_legacy  := (padUioOe (outTr (t - d_oe)) (dirTr (t - d_oe)) (odTr (t - d_oe))).getLsbD 0
    (pad_out_legacy && pad_oe_legacy) = true :=
  rfl

/-- L7.7: Hardware reset high-Z safety — at `coreResetState` (`uio_dir = 0x00, uio_od = 0x00`),
    every bidirectional pin powers up in high-Z input mode (`uio_oe == 8'h00`, `uio_out == 8'h00`). -/
theorem uio_reset_all_pins_high_z :
    padUioOut coreResetState.port_uio_out coreResetState.uio_od = 0x00#8 ∧
    padUioOe coreResetState.port_uio_out coreResetState.uio_dir coreResetState.uio_od = 0x00#8 :=
  ⟨rfl, rfl⟩

/-- L7.8: Open-drain dominance over `UIO_DIR` — when `uio_od = 0xFF` and `core_uio_out = 0xFF`
    (the Boot ROM's open-drain idle configuration), `padUioOe = 0x00` and `padUioOut = 0x00`
    for ANY value stored in `uio_dir` (allowing the Boot ROM to safely use `UIO_DIR` as an
    8-bit scratch register while `UIO_OD = 0xFF` per DR 0013!). -/
theorem uio_od_dominates_dir_boot_rom_scratch_safe (any_dir : BitVec 8) :
    padUioOut 0xFF#8 0xFF#8 = 0x00#8 ∧
    padUioOe 0xFF#8 any_dir 0xFF#8 = 0x00#8 := by
  refine ⟨rfl, ?_⟩
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  simp [padUioOe, hi]

/-- L7.9: `uo_out` load-phase CRC readout & run-phase isolation —
    1. Once `run_phase = true`, `topUoOut` equals `core_uo_out` regardless of `ui_in[1]` or `pm_crc`.
    2. While `run_phase = false`, `ui_in[1] = 0` exposes `pm_crc[7:0]` and `ui_in[1] = 1` exposes
       `pm_crc[15:8]`, reconstructing the exact 16-bit `pm_crc` word. -/
theorem top_uo_out_run_isolation_and_load_crc_readout
    (sel : Bool) (core_uo_out : BitVec 8) (pm_crc : BitVec 16) :
    topUoOut true sel core_uo_out pm_crc = core_uo_out ∧
    (topUoOut false true core_uo_out pm_crc) ++ (topUoOut false false core_uo_out pm_crc) = pm_crc := by
  refine ⟨rfl, ?_⟩
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  simp only [topUoOut, ↓reduceIte, Bool.false_eq_true, BitVec.getLsbD_append, BitVec.getLsbD_extractLsb']
  by_cases h8 : i < 8
  · simp [h8]
  · have hi8 : i - 8 < 8 := by omega
    have heq : 8 + (i - 8) = i := by omega
    simp [h8, hi8, heq]

end Layer7OpenDrain
