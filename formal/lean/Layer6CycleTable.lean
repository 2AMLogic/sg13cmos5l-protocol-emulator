-- SPDX-License-Identifier: Apache-2.0
/-
  formal/lean/Layer6CycleTable.lean

  Layer 6 of the 7-Layer Silicon-to-Host Formal Spine:
  Total instruction cycle-table algebra (`isaWordCycles : BitVec 16 -> Nat`),
  sharp range bounds (`1 <= isaWordCycles w <= 256`), exact inverse classifications
  of 2-cycle / 9-cycle / 256-cycle encodings, destination-register (`rd`) cycle
  invariance, and straight-line section cycle additivity matching `firmware/tools/asm.py`
  and `verification/reference_models/isa.py`.

  (`formal/verify_spine.py` additionally checks all 65,536 words `0x0000..0xFFFF`
  exhaustively across Lean 4 `#eval`/executable output, `asm.py`, `isa.py`, Yosys+Z3 RTL,
  and every `.cycles.txt` artifact in `firmware/build/`.)

  Zero `sorry`, zero custom axioms, zero external dependencies.
-/

import lean.Layer1Isa
import lean.Layer2LatencyLoad

namespace Layer6CycleTable

open Layer1Isa
open Layer2LatencyLoad

/-- L6.1: Sharp universal cycle bounds — every 16-bit instruction word `w` retires in
    at least `1` clock cycle and at most `256` clock cycles (`WAIT 0xFF`). -/
theorem isaWordCycles_bounds (w : BitVec 16) :
    1 ≤ isaWordCycles w ∧ isaWordCycles w ≤ 256 := by
  unfold isaWordCycles
  dsimp only
  have hlt : (decodeWord w).imm8.toNat < 256 := (decodeWord w).imm8.isLt
  split
  · omega
  · split
    · omega
    · split <;> omega

/-- L6.2: Unique maximal-latency class — `isaWordCycles w = 256` if and only if `w`
    encodes `WAIT 255` (`opcode = 0xB, imm8 = 0xFF`). -/
theorem isaWordCycles_eq_256_iff (w : BitVec 16) :
    isaWordCycles w = 256 ↔
    (decodeWord w).opcode = OP_WAIT ∧ (decodeWord w).imm8 = 0xFF#8 := by
  unfold isaWordCycles
  generalize decodeWord w = d
  rcases d with ⟨op, rd, rs, imm⟩
  dsimp only
  constructor
  · intro h
    by_cases hw : op == OP_WAIT
    · simp only [hw, ↓reduceIte] at h
      have hop : op = OP_WAIT := eq_of_beq hw
      have himm : imm = 0xFF#8 := BitVec.eq_of_toNat_eq (by change imm.toNat = 255; omega)
      exact ⟨hop, himm⟩
    · simp only [hw, Bool.false_eq_true, ↓reduceIte] at h
      split at h
      · omega
      · split at h <;> omega
  · rintro ⟨rfl, rfl⟩
    rfl

/-- L6.3: Exact characterization of all 9-cycle instruction encodings (`WAIT 8` or `WCTL CRC_BYTE`). -/
theorem isaWordCycles_eq_9_iff (w : BitVec 16) :
    isaWordCycles w = 9 ↔
    ((decodeWord w).opcode = OP_WAIT ∧ (decodeWord w).imm8 = 8#8) ∨
    ((decodeWord w).opcode = OP_OUT ∧ (decodeWord w).rs = PORT_UI_IN ∧
      (decodeWord w).imm8 = CTL_CRC_BYTE) := by
  unfold isaWordCycles
  generalize decodeWord w = d
  rcases d with ⟨op, rd, rs, imm⟩
  dsimp only
  constructor
  · intro h
    by_cases hw : op == OP_WAIT
    · simp only [hw, ↓reduceIte] at h
      left
      exact ⟨eq_of_beq hw, BitVec.eq_of_toNat_eq (by change imm.toNat = 8; omega)⟩
    · simp only [hw, Bool.false_eq_true, ↓reduceIte] at h
      split at h
      · omega
      · split at h
        · rename_i hc
          simp only [Bool.and_eq_true, beq_iff_eq] at hc
          right
          exact ⟨hc.1.1, hc.1.2, hc.2⟩
        · omega
  · intro h
    rcases h with ⟨rfl, rfl⟩ | ⟨rfl, rfl, rfl⟩ <;> rfl

/-- L6.4: Exact characterization of all 2-cycle instruction encodings (`WAIT 1`,
    `WCTL PM_DATA_LO`, `WCTL RUN`, or `RCTL PM_DATA_HI`). -/
theorem isaWordCycles_eq_2_iff (w : BitVec 16) :
    isaWordCycles w = 2 ↔
    ((decodeWord w).opcode = OP_WAIT ∧ (decodeWord w).imm8 = 1#8) ∨
    ((decodeWord w).opcode = OP_OUT ∧ (decodeWord w).rs = PORT_UI_IN ∧
      ((decodeWord w).imm8 = CTL_PM_DATA_LO ∨ (decodeWord w).imm8 = CTL_RUN)) ∨
    ((decodeWord w).opcode = OP_IN ∧ (decodeWord w).rs = PORT_UO_OUT ∧
      (decodeWord w).imm8 = CTL_PM_DATA_HI) := by
  unfold isaWordCycles
  generalize decodeWord w = d
  rcases d with ⟨op, rd, rs, imm⟩
  dsimp only
  constructor
  · intro h
    by_cases hw : op == OP_WAIT
    · simp only [hw, ↓reduceIte] at h
      left
      exact ⟨eq_of_beq hw, BitVec.eq_of_toNat_eq (by change imm.toNat = 1; omega)⟩
    · simp only [hw, Bool.false_eq_true, ↓reduceIte] at h
      split at h
      · rename_i h2
        simp only [Bool.or_eq_true, Bool.and_eq_true, beq_iff_eq] at h2
        rcases h2 with ⟨⟨hop, hrs⟩, himm⟩ | ⟨⟨hop, hrs⟩, himm⟩
        · right; left; exact ⟨hop, hrs, himm⟩
        · right; right; exact ⟨hop, hrs, himm⟩
      · split at h <;> omega
  · intro h
    rcases h with ⟨rfl, rfl⟩ | ⟨rfl, rfl, rfl | rfl⟩ | ⟨rfl, rfl, rfl⟩ <;> rfl

/-- L6.5: Destination-register (`rd`, bits `[11:10]`) invariance — changing the `rd` field
    of any instruction word NEVER changes its execution latency `isaWordCycles`. -/
theorem isaWordCycles_rd_invariant (d : DecodedWord) (r1 r2 : BitVec 2) :
    isaWordCycles (encodeWord { d with rd := r1 }) =
    isaWordCycles (encodeWord { d with rd := r2 }) := by
  unfold isaWordCycles
  dsimp only
  rw [decode_encode_roundtrip, decode_encode_roundtrip]

/-- Cumulative straight-line section cycle cost (`firmware/tools/asm.py` `.cycles.txt` sum). -/
def sectionCycles : List (BitVec 16) → Nat
  | [] => 0
  | w :: ws => isaWordCycles w + sectionCycles ws

/-- L6.6: Straight-line section cycle additivity and universal lower bound (`>= ws.length`). -/
theorem sectionCycles_append_and_lower_bound (xs ys : List (BitVec 16)) :
    sectionCycles (xs ++ ys) = sectionCycles xs + sectionCycles ys ∧
    xs.length ≤ sectionCycles xs := by
  induction xs with
  | nil => simp [sectionCycles]
  | cons w ws ih =>
    rcases ih with ⟨happ, hlb⟩
    have hb := (isaWordCycles_bounds w).1
    simp only [List.cons_append, sectionCycles, List.length_cons, happ]
    omega

end Layer6CycleTable
