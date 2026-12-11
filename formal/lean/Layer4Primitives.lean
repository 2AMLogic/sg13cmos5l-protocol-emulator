-- SPDX-License-Identifier: Apache-2.0
/-
  formal/lean/Layer4Primitives.lean

  Layer 4 of the 7-Layer Silicon-to-Host Formal Spine:
  Protocol-neutral hardware primitives P1 (configurable 1..32-bit Galois CRC/LFSR)
  and P2 (NRZI + USB/HDLC/CAN bit stuffing) per DR 0015 (`rtl/protocol_core.v`),
  plus `PM_CRC` (`CRC-16/XMODEM`) polynomial residue algebra (`rtl/protocol_program_memory.v`).

  Zero `sorry`, zero custom axioms, zero external dependencies.
-/

import lean.Layer1Isa

set_option maxRecDepth 20000
set_option linter.unusedSimpArgs false

namespace Layer4Primitives

open Layer1Isa

/-! ### Part A: P1 Configurable 1..32-Bit Galois CRC / LFSR Algebra -/

/-- Multi-bit P1 stepping over an arbitrary bitstream `List Bool`. -/
def p1Steps (state poly : BitVec 32) (wm1 : BitVec 5) (refl : Bool) : List Bool → BitVec 32
  | []      => state
  | d :: ds => p1Steps (p1Step state poly wm1 refl d) poly wm1 refl ds

/-- Pointwise XOR of two bitstreams. -/
def zipXor : List Bool → List Bool → List Bool
  | d1 :: ds1, d2 :: ds2 => (xor d1 d2) :: zipXor ds1 ds2
  | _, _                 => []

/-- Extract the 8 data bits of `byte` in the order `WCTL CRC_BYTE` feeds them:
    LSB-first (`0..7`) if `refl = true`, MSB-first (`7..0`) if `refl = false`. -/
def byteBits (refl : Bool) (b : BitVec 8) : List Bool :=
  if refl then
    [b.getLsbD 0, b.getLsbD 1, b.getLsbD 2, b.getLsbD 3,
     b.getLsbD 4, b.getLsbD 5, b.getLsbD 6, b.getLsbD 7]
  else
    [b.getLsbD 7, b.getLsbD 6, b.getLsbD 5, b.getLsbD 4,
     b.getLsbD 3, b.getLsbD 2, b.getLsbD 1, b.getLsbD 0]

/-- Hardware `WCTL CRC_BYTE` 8-stall step sequence indexed by `wait_cnt = 8, 7, ..., 1`
    using the exact `rtl/protocol_core.v` lines 507-509 bit selector `j0 = wait_cnt[2:0] - 1`,
    `j = crc_refl ? ~j0 : j0`. -/
def rtlCrcByteStalls (state poly : BitVec 32) (wm1 : BitVec 5) (refl : Bool) (rs_val : BitVec 8) :
    BitVec 32 :=
  let stepAt (s : BitVec 32) (wcnt : BitVec 8) : BitVec 32 :=
    let j0 : BitVec 3 := (wcnt.extractLsb' 0 3) - 1#3
    let j  : BitVec 3 := if refl then ~~~j0 else j0
    p1Step s poly wm1 refl (rs_val.getLsbD j.toNat)
  let s1 := stepAt state 8#8
  let s2 := stepAt s1    7#8
  let s3 := stepAt s2    6#8
  let s4 := stepAt s3    5#8
  let s5 := stepAt s4    4#8
  let s6 := stepAt s5    3#8
  let s7 := stepAt s6    2#8
  stepAt s7 1#8

/-- Byte-stream P1 CRC evaluator with `CRC_NEXT` readout inversion and width mask `M = 2^W - 1`. -/
def p1EvalBytes (init poly : BitVec 32) (wm1 : BitVec 5) (refl inv : Bool) (msg : List (BitVec 8)) :
    BitVec 32 :=
  let finalState := msg.foldl (fun st b => p1Steps st poly wm1 refl (byteBits refl b)) init
  let invMask := if inv then BitVec.allOnes 32 else 0#32
  (finalState ^^^ invMask) &&& p1Mask wm1

/-- Standard ASCII `"123456789"` CRC test vector (`0x31..0x39`). -/
def ascii123456789 : List (BitVec 8) :=
  [0x31#8, 0x32#8, 0x33#8, 0x34#8, 0x35#8, 0x36#8, 0x37#8, 0x38#8, 0x39#8]

private theorem allOnes32_getLsbD (k : Nat) :
    (BitVec.allOnes 32).getLsbD k = decide (k < 32) := by
  by_cases hk : k < 32
  · have hk32 : k = 0 ∨ k = 1 ∨ k = 2 ∨ k = 3 ∨ k = 4 ∨ k = 5 ∨ k = 6 ∨ k = 7 ∨
                k = 8 ∨ k = 9 ∨ k = 10 ∨ k = 11 ∨ k = 12 ∨ k = 13 ∨ k = 14 ∨ k = 15 ∨
                k = 16 ∨ k = 17 ∨ k = 18 ∨ k = 19 ∨ k = 20 ∨ k = 21 ∨ k = 22 ∨ k = 23 ∨
                k = 24 ∨ k = 25 ∨ k = 26 ∨ k = 27 ∨ k = 28 ∨ k = 29 ∨ k = 30 ∨ k = 31 := by omega
    rcases hk32 with rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|
                     rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl <;> rfl
  · have hlt : (BitVec.allOnes 32).toNat < 2 ^ k := by
      have h1 : (BitVec.allOnes 32).toNat < 2 ^ 32 := (BitVec.allOnes 32).isLt
      have h2 : 2 ^ 32 ≤ 2 ^ k := Nat.pow_le_pow_right (by omega) (by omega)
      omega
    have hdiv : (BitVec.allOnes 32).toNat / 2 ^ k = 0 := Nat.div_eq_of_lt hlt
    unfold BitVec.getLsbD Nat.testBit
    rw [Nat.shiftRight_eq_div_pow, hdiv]
    simp [hk]

/-- L4.1: Exact bit-level characterization of `p1Mask wm1`: bit `i < 32` is `1` iff `i ≤ wm1.toNat`. -/
theorem p1Mask_bit_exact (wm1 : BitVec 5) (i : Nat) (_hi : i < 32) :
    (p1Mask wm1).getLsbD i = decide (i ≤ wm1.toNat) := by
  have hw : wm1.toNat < 32 := wm1.isLt
  unfold p1Mask
  rw [BitVec.getLsbD_ushiftRight, allOnes32_getLsbD]
  by_cases hle : i ≤ wm1.toNat
  · have hsum : 31 - wm1.toNat + i < 32 := by omega
    simp [hle, hsum]
  · have hsum : ¬(31 - wm1.toNat + i < 32) := by omega
    simp [hle, hsum]

/-- L4.2: Width-mask isolation (`rtl/protocol_core.v` lines 224-227): bits of `crc_state` above `W`
    never influence the low `W` bits in either normal or reflected mode across all 32 widths `W = 1..32`. -/
theorem p1_low_w_bits_upper_garbage_invariant (s1 s2 poly : BitVec 32) (wm1 : BitVec 5)
    (refl d : Bool) (hlow : s1 &&& p1Mask wm1 = s2 &&& p1Mask wm1) :
    (p1Step s1 poly wm1 refl d &&& p1Mask wm1) = (p1Step s2 poly wm1 refl d &&& p1Mask wm1) := by
  have hw : wm1.toNat < 32 := wm1.isLt
  have hbit_eq : ∀ k ≤ wm1.toNat, s1.getLsbD k = s2.getLsbD k := by
    intro k hk
    have hk32 : k < 32 := by omega
    have hcongr := congrArg (fun v => v.getLsbD k) hlow
    rw [BitVec.getLsbD_and, BitVec.getLsbD_and, p1Mask_bit_exact wm1 k hk32] at hcongr
    simpa [hk] using hcongr
  cases refl
  · have htap : s1.getLsbD wm1.toNat = s2.getLsbD wm1.toNat := hbit_eq wm1.toNat (Nat.le_refl _)
    apply BitVec.eq_of_getLsbD_eq
    intro i hi
    rw [BitVec.getLsbD_and, BitVec.getLsbD_and, p1Mask_bit_exact wm1 i hi]
    by_cases hle : i ≤ wm1.toNat
    · cases i with
      | zero =>
        unfold p1Step
        rw [htap]
        simp [hle]
      | succ k =>
        have hk_eq : s1.getLsbD k = s2.getLsbD k := hbit_eq k (by omega)
        unfold p1Step
        simp only [Bool.false_eq_true, ↓reduceIte, htap, BitVec.getLsbD_xor,
                   BitVec.getLsbD_shiftLeft, Nat.add_one_sub_one, hk_eq]
    · simp [hle]
  · have htap : s1.getLsbD 0 = s2.getLsbD 0 := hbit_eq 0 (Nat.zero_le _)
    simp only [p1Step, ↓reduceIte, htap, hlow]

/-- L4.3: In normal MSB-first mode (`refl = false`), `WCTL CRC_BYTE`'s 8 hardware stall cycles
    compute the exact same state as 8 sequential `WCTL CRC_BIT` steps (`byte[7]` down to `byte[0]`). -/
theorem p1_crcByte_eq_eight_crcBit_normal (state poly : BitVec 32) (wm1 : BitVec 5) (b : BitVec 8) :
    rtlCrcByteStalls state poly wm1 false b = p1Steps state poly wm1 false (byteBits false b) := by
  rfl

/-- L4.4: In reflected LSB-first mode (`refl = true`), `WCTL CRC_BYTE`'s 8 hardware stall cycles
    compute the exact same state as 8 sequential `WCTL CRC_BIT` steps (`byte[0]` up to `byte[7]`). -/
theorem p1_crcByte_eq_eight_crcBit_reflected (state poly : BitVec 32) (wm1 : BitVec 5) (b : BitVec 8) :
    rtlCrcByteStalls state poly wm1 true b = p1Steps state poly wm1 true (byteBits true b) := by
  rfl

/-- L4.5: Single-step GF(2) bilinearity of `p1Step` over `(state, data_bit)` in both shift directions. -/
theorem p1_step_gf2_xor_bilinear (s1 s2 poly : BitVec 32) (wm1 : BitVec 5) (refl d1 d2 : Bool) :
    (p1Step s1 poly wm1 refl d1) ^^^ (p1Step s2 poly wm1 refl d2) =
    p1Step (s1 ^^^ s2) poly wm1 refl (xor d1 d2) := by
  have hshl : (s1 ^^^ s2) <<< 1 = (s1 <<< 1) ^^^ (s2 <<< 1) := by
    apply BitVec.eq_of_getLsbD_eq; intro i hi
    simp only [BitVec.getLsbD_shiftLeft, BitVec.getLsbD_xor, hi, decide_true]
    cases decide (i < 1) <;> cases (s1.getLsbD (i - 1)) <;> cases (s2.getLsbD (i - 1)) <;> rfl
  have hshr : ((s1 ^^^ s2) &&& p1Mask wm1) >>> 1 =
              ((s1 &&& p1Mask wm1) >>> 1) ^^^ ((s2 &&& p1Mask wm1) >>> 1) := by
    apply BitVec.eq_of_getLsbD_eq; intro i hi
    simp only [BitVec.getLsbD_ushiftRight, BitVec.getLsbD_xor, BitVec.getLsbD_and, hi, decide_true, Bool.and_true]
    cases ((p1Mask wm1).getLsbD (1 + i)) <;> cases (s1.getLsbD (1 + i)) <;> cases (s2.getLsbD (1 + i)) <;> rfl
  have hpoly : ∀ f1 f2 : Bool,
      (if xor f1 f2 then poly else 0#32) = (if f1 then poly else 0#32) ^^^ (if f2 then poly else 0#32) := by
    intro f1 f2
    cases f1 <;> cases f2 <;> simp [BitVec.xor_self]
  have hrearrange : ∀ a b c d : BitVec 32, (a ^^^ c) ^^^ (b ^^^ d) = (a ^^^ b) ^^^ (c ^^^ d) := by
    intro a b c d
    apply BitVec.eq_of_getLsbD_eq; intro i _hi
    simp only [BitVec.getLsbD_xor]
    cases (a.getLsbD i) <;> cases (b.getLsbD i) <;> cases (c.getLsbD i) <;> cases (d.getLsbD i) <;> rfl
  unfold p1Step
  cases refl
  · simp only [Bool.false_eq_true, ↓reduceIte]
    have htap_xor : (s1 ^^^ s2).getLsbD wm1.toNat = xor (s1.getLsbD wm1.toNat) (s2.getLsbD wm1.toNat) :=
      BitVec.getLsbD_xor ..
    rw [htap_xor, hshl]
    have hfb : xor (xor d1 d2) (xor (s1.getLsbD wm1.toNat) (s2.getLsbD wm1.toNat)) =
               xor (xor d1 (s1.getLsbD wm1.toNat)) (xor d2 (s2.getLsbD wm1.toNat)) := by
      cases d1 <;> cases d2 <;> cases (s1.getLsbD wm1.toNat) <;> cases (s2.getLsbD wm1.toNat) <;> rfl
    rw [hfb, hpoly (xor d1 (s1.getLsbD wm1.toNat)) (xor d2 (s2.getLsbD wm1.toNat))]
    exact hrearrange _ _ _ _
  · simp only [↓reduceIte]
    have htap_xor : (s1 ^^^ s2).getLsbD 0 = xor (s1.getLsbD 0) (s2.getLsbD 0) :=
      BitVec.getLsbD_xor ..
    rw [htap_xor, hshr]
    have hfb : xor (xor d1 d2) (xor (s1.getLsbD 0) (s2.getLsbD 0)) =
               xor (xor d1 (s1.getLsbD 0)) (xor d2 (s2.getLsbD 0)) := by
      cases d1 <;> cases d2 <;> cases (s1.getLsbD 0) <;> cases (s2.getLsbD 0) <;> rfl
    rw [hfb, hpoly (xor d1 (s1.getLsbD 0)) (xor d2 (s2.getLsbD 0))]
    exact hrearrange _ _ _ _

/-- L4.6: Unbounded bitstream GF(2) linearity of P1 (`CRC(s1 ⊕ s2, m1 ⊕ m2) = CRC(s1, m1) ⊕ CRC(s2, m2)`). -/
theorem p1_stream_gf2_xor_linear (poly : BitVec 32) (wm1 : BitVec 5) (refl : Bool) :
    ∀ (bs1 bs2 : List Bool) (s1 s2 : BitVec 32),
      bs1.length = bs2.length →
      p1Steps (s1 ^^^ s2) poly wm1 refl (zipXor bs1 bs2) =
      (p1Steps s1 poly wm1 refl bs1) ^^^ (p1Steps s2 poly wm1 refl bs2)
  | [], [], _, _, _ => rfl
  | _ :: _, [], _, _, hlen => by simp at hlen
  | [], _ :: _, _, _, hlen => by simp at hlen
  | d1 :: ds1, d2 :: ds2, s1, s2, hlen => by
    simp only [List.length_cons, Nat.add_right_cancel_iff] at hlen
    simp only [zipXor, p1Steps, ← p1_step_gf2_xor_bilinear]
    exact p1_stream_gf2_xor_linear poly wm1 refl ds1 ds2 _ _ hlen

/-- L4.7: Shipped standard 1/6 — `CRC-5/USB` (`W=5`, reflected poly `0x14`, init `0x1F`, XorOut `0x1F`)
    check value `"123456789" -> 0x19`. -/
theorem p1_crc5_usb_check_and_residue :
    p1EvalBytes 0x1F#32 0x14#32 4#5 true true ascii123456789 = 0x00000019#32 ∧
    (p1Steps (0x19#32 ^^^ 0x1F#32) 0x14#32 4#5 true
      [true, false, false, true, true] &&& p1Mask 4#5) = 0x00000006#32 :=
  ⟨rfl, rfl⟩

/-- L4.8: Shipped standard 2/6 — `CRC-8/MAXIM` (1-Wire DOW CRC, `W=8`, reflected poly `0x8C`, init `0x00`)
    check value `"123456789" -> 0xA1` and zero-residue self-check `msg ++ [0xA1] -> 0x00`. -/
theorem p1_crc8_maxim_check_and_residue :
    p1EvalBytes 0x00#32 0x8C#32 7#5 true false ascii123456789 = 0x000000A1#32 ∧
    p1EvalBytes 0x00#32 0x8C#32 7#5 true false (ascii123456789 ++ [0xA1#8]) = 0x00000000#32 :=
  ⟨rfl, rfl⟩

/-- L4.9: Shipped standard 3/6 — `CRC-15/CAN` (`W=15`, normal poly `0x4599`, init `0x0000`)
    check value `"123456789" -> 0x059E`. -/
theorem p1_crc15_can_check :
    p1EvalBytes 0x0000#32 0x4599#32 14#5 false false ascii123456789 = 0x0000059E#32 :=
  rfl

/-- L4.10: Shipped standard 4/6 — `CRC-16/USB` (`W=16`, reflected poly `0xA001`, init `0xFFFF`, XorOut `0xFFFF`)
    check value `"123456789" -> 0xB4C8`, pre-XorOut residue `0xB001`, and post-XorOut residue `0x4FFE`. -/
theorem p1_crc16_usb_check_and_residue :
    p1EvalBytes 0xFFFF#32 0xA001#32 15#5 true true ascii123456789 = 0x0000B4C8#32 ∧
    p1EvalBytes 0xFFFF#32 0xA001#32 15#5 true false (ascii123456789 ++ [0xC8#8, 0xB4#8]) = 0x0000B001#32 ∧
    p1EvalBytes 0xFFFF#32 0xA001#32 15#5 true true  (ascii123456789 ++ [0xC8#8, 0xB4#8]) = 0x00004FFE#32 :=
  ⟨rfl, rfl, rfl⟩

/-- L4.11: Shipped standard 5/6 — `CRC-16/XMODEM` (`W=16`, normal poly `0x1021`, init `0x0000`)
    check value `"123456789" -> 0x31C3` and zero residue `msg ++ [0x31, 0xC3] -> 0x0000`. -/
theorem p1_crc16_xmodem_check :
    p1EvalBytes 0x0000#32 0x1021#32 15#5 false false ascii123456789 = 0x000031C3#32 ∧
    p1EvalBytes 0x0000#32 0x1021#32 15#5 false false (ascii123456789 ++ [0x31#8, 0xC3#8]) = 0x00000000#32 :=
  ⟨rfl, rfl⟩

/-- L4.12: Shipped standard 6/6 — `CRC-32` (`ISO-HDLC`, `W=32`, reflected poly `0xEDB88320`,
    init `0xFFFFFFFF`, XorOut `0xFFFFFFFF`) check value `"123456789" -> 0xCBF43926`,
    pre-XorOut residue `0xDEBB20E3`, and post-XorOut magic `0x2144DF1C`. -/
theorem p1_crc32_iso_hdlc_check_and_residue :
    p1EvalBytes 0xFFFFFFFF#32 0xEDB88320#32 31#5 true true ascii123456789 = 0xCBF43926#32 ∧
    p1EvalBytes 0xFFFFFFFF#32 0xEDB88320#32 31#5 true false
      (ascii123456789 ++ [0x26#8, 0x39#8, 0xF4#8, 0xCB#8]) = 0xDEBB20E3#32 ∧
    p1EvalBytes 0xFFFFFFFF#32 0xEDB88320#32 31#5 true true
      (ascii123456789 ++ [0x26#8, 0x39#8, 0xF4#8, 0xCB#8]) = 0x2144DF1C#32 :=
  ⟨rfl, rfl, rfl⟩

/-! ### Part B: `PM_CRC` (`CRC-16/XMODEM`) Unbounded Trailer-Verification Algebra -/

/-- Single-bit `CRC-16/XMODEM` step (`rtl/protocol_program_memory.v` line 187). -/
def crc16Bit (c : BitVec 16) (d : Bool) : BitVec 16 :=
  let fb := xor (c.getLsbD 15) d
  (c <<< 1) ^^^ (if fb then 0x1021#16 else 0x0000#16)

/-- Exact 1-step inverse of `crc16Bit · d` exploiting `0x1021[0] = 1`. -/
def crc16BitInv (next : BitVec 16) (d : Bool) : BitVec 16 :=
  let fb := next.getLsbD 0
  let sh := next ^^^ (if fb then 0x1021#16 else 0x0000#16)
  (sh >>> 1) ||| (if xor fb d then 0x8000#16 else 0x0000#16)

/-- Exact 16-bit word `CRC-16/XMODEM` step (`rtl/protocol_program_memory.v` `crc16_word`, MSB-first). -/
def crc16Word (crc_in data : BitVec 16) : BitVec 16 :=
  let c0  := crc16Bit crc_in (data.getLsbD 15)
  let c1  := crc16Bit c0     (data.getLsbD 14)
  let c2  := crc16Bit c1     (data.getLsbD 13)
  let c3  := crc16Bit c2     (data.getLsbD 12)
  let c4  := crc16Bit c3     (data.getLsbD 11)
  let c5  := crc16Bit c4     (data.getLsbD 10)
  let c6  := crc16Bit c5     (data.getLsbD 9)
  let c7  := crc16Bit c6     (data.getLsbD 8)
  let c8  := crc16Bit c7     (data.getLsbD 7)
  let c9  := crc16Bit c8     (data.getLsbD 6)
  let c10 := crc16Bit c9     (data.getLsbD 5)
  let c11 := crc16Bit c10    (data.getLsbD 4)
  let c12 := crc16Bit c11    (data.getLsbD 3)
  let c13 := crc16Bit c12    (data.getLsbD 2)
  let c14 := crc16Bit c13    (data.getLsbD 1)
  crc16Bit c14 (data.getLsbD 0)

/-- `PM_CRC` accumulator over an arbitrary-length sequence of 16-bit program words. -/
def crc16Words (words : List (BitVec 16)) (init : BitVec 16 := 0#16) : BitVec 16 :=
  words.foldl crc16Word init

private theorem crc16Bit_inv_left (c : BitVec 16) (d : Bool) :
    crc16BitInv (crc16Bit c d) d = c := by
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  unfold crc16Bit crc16BitInv
  have hbits : i = 0 ∨ i = 1 ∨ i = 2 ∨ i = 3 ∨ i = 4 ∨ i = 5 ∨ i = 6 ∨ i = 7 ∨
               i = 8 ∨ i = 9 ∨ i = 10 ∨ i = 11 ∨ i = 12 ∨ i = 13 ∨ i = 14 ∨ i = 15 := by omega
  rcases hbits with rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl <;>
    cases d <;> cases (c.getLsbD 15) <;> simp

private theorem crc16Bit_zero_inj (c : BitVec 16) :
    crc16Bit c false = 0#16 ↔ c = 0#16 := by
  constructor
  · intro h
    have hinv := congrArg (fun v => crc16BitInv v false) h
    rw [crc16Bit_inv_left] at hinv
    have h0 : crc16BitInv 0#16 false = 0#16 := rfl
    rw [h0] at hinv
    exact hinv
  · rintro rfl; rfl

private theorem crc16Bit_bilinear (a b : BitVec 16) (d1 d2 : Bool) :
    crc16Bit (a ^^^ b) (xor d1 d2) = (crc16Bit a d1) ^^^ (crc16Bit b d2) := by
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  unfold crc16Bit
  have hb : i = 0 ∨ i = 1 ∨ i = 2 ∨ i = 3 ∨ i = 4 ∨ i = 5 ∨ i = 6 ∨ i = 7 ∨
            i = 8 ∨ i = 9 ∨ i = 10 ∨ i = 11 ∨ i = 12 ∨ i = 13 ∨ i = 14 ∨ i = 15 := by omega
  rcases hb with rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl <;>
    cases d1 <;> cases d2 <;> cases ha : a[15] <;> cases hb15 : b[15] <;>
    simp [BitVec.getLsbD_eq_getElem, ha, hb15]

private theorem crc16Bit_shift_cancel (w : BitVec 16) (k : Nat) (hk : k < 16) :
    crc16Bit (w <<< k) (w.getLsbD (15 - k)) = w <<< (k + 1) := by
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  unfold crc16Bit
  have h15 : (w <<< k).getLsbD 15 = w.getLsbD (15 - k) := by
    rw [BitVec.getLsbD_shiftLeft]
    have hk15 : ¬(15 < k) := by omega
    simp [hk15]
  rw [h15, Bool.xor_self]
  simp only [↓reduceIte, BitVec.xor_zero, BitVec.getLsbD_shiftLeft, hi, decide_true, Bool.true_and]
  by_cases hi0 : i = 0
  · subst hi0; simp
  · have hlt1 : ¬(i < 1) := by omega
    have hi16 : i - 1 < 16 := by omega
    by_cases hik : i < k + 1
    · have hik' : i - 1 < k := by omega
      simp [hlt1, hi16, hik, hik']
    · have hik' : ¬(i - 1 < k) := by omega
      have heq : i - 1 - k = i - (k + 1) := by omega
      have hik16 : i - (k + 1) < 16 := by omega
      simp [hlt1, hi, hi16, hik, hik', heq, hik16, BitVec.getLsbD_eq_getElem]

private theorem crc16Word_self_zero (w : BitVec 16) : crc16Word w w = 0#16 := by
  have h0 : w = w <<< 0 := by
    apply BitVec.eq_of_getLsbD_eq; intro i hi; simp [BitVec.getLsbD_shiftLeft, hi]
  have h16 : w <<< 16 = 0#16 := by
    apply BitVec.eq_of_getLsbD_eq; intro i hi; rw [BitVec.getLsbD_shiftLeft]; have : i < 16 := hi; simp [this]
  unfold crc16Word
  have s0  := crc16Bit_shift_cancel w 0  (by omega); rw [← h0] at s0
  have s1  := crc16Bit_shift_cancel w 1  (by omega)
  have s2  := crc16Bit_shift_cancel w 2  (by omega)
  have s3  := crc16Bit_shift_cancel w 3  (by omega)
  have s4  := crc16Bit_shift_cancel w 4  (by omega)
  have s5  := crc16Bit_shift_cancel w 5  (by omega)
  have s6  := crc16Bit_shift_cancel w 6  (by omega)
  have s7  := crc16Bit_shift_cancel w 7  (by omega)
  have s8  := crc16Bit_shift_cancel w 8  (by omega)
  have s9  := crc16Bit_shift_cancel w 9  (by omega)
  have s10 := crc16Bit_shift_cancel w 10 (by omega)
  have s11 := crc16Bit_shift_cancel w 11 (by omega)
  have s12 := crc16Bit_shift_cancel w 12 (by omega)
  have s13 := crc16Bit_shift_cancel w 13 (by omega)
  have s14 := crc16Bit_shift_cancel w 14 (by omega)
  have s15 := crc16Bit_shift_cancel w 15 (by omega)
  dsimp only at s0 s1 s2 s3 s4 s5 s6 s7 s8 s9 s10 s11 s12 s13 s14 s15 ⊢
  rw [s0, s1, s2, s3, s4, s5, s6, s7, s8, s9, s10, s11, s12, s13, s14, s15, h16]

private theorem crc16Word_bilinear (a b w1 w2 : BitVec 16) :
    crc16Word (a ^^^ b) (w1 ^^^ w2) = (crc16Word a w1) ^^^ (crc16Word b w2) := by
  unfold crc16Word
  dsimp only
  simp only [BitVec.getLsbD_xor, crc16Bit_bilinear]

/-- L4.13: Unbounded `CRC-16/XMODEM` trailer residue theorem (`boot_rom.asm` lines 29-34):
    for ANY arbitrary-length word message `msg : List (BitVec 16)` and ANY 16-bit trailer `sig`,
    `crc16Words (msg ++ [sig]) = 0x0000#16` if and only if `sig = crc16Words msg`! -/
theorem crc16Words_append_trailer_zero_iff (msg : List (BitVec 16)) (sig : BitVec 16) :
    crc16Words (msg ++ [sig]) = 0#16 ↔ sig = crc16Words msg := by
  have hword_zero : ∀ s w : BitVec 16, crc16Word s w = 0#16 ↔ w = s := by
    intro s w
    have hsplit : crc16Word s w = crc16Word (s ^^^ w) 0#16 := by
      have h1 : s = w ^^^ (s ^^^ w) := by
        apply BitVec.eq_of_getLsbD_eq; intro i _hi
        simp only [BitVec.getLsbD_xor]
        cases (s.getLsbD i) <;> cases (w.getLsbD i) <;> rfl
      have h2 : w = w ^^^ 0#16 := by simp
      calc crc16Word s w
          = crc16Word (w ^^^ (s ^^^ w)) (w ^^^ 0#16) := by rw [← h1, ← h2]
        _ = (crc16Word w w) ^^^ (crc16Word (s ^^^ w) 0#16) := crc16Word_bilinear w (s ^^^ w) w 0#16
        _ = 0#16 ^^^ (crc16Word (s ^^^ w) 0#16) := by rw [crc16Word_self_zero w]
        _ = crc16Word (s ^^^ w) 0#16 := by simp
    rw [hsplit]
    unfold crc16Word
    dsimp only
    simp only [BitVec.getLsbD_zero, crc16Bit_zero_inj]
    constructor
    · intro hxor
      apply BitVec.eq_of_getLsbD_eq; intro i _hi
      have hbit := congrArg (fun v => v.getLsbD i) hxor
      simp only [BitVec.getLsbD_xor, BitVec.getLsbD_zero] at hbit
      cases hs : s.getLsbD i <;> cases hw : w.getLsbD i <;> simp_all
    · rintro rfl; simp
  simp only [crc16Words, List.foldl_append, List.foldl_cons, List.foldl_nil]
  exact hword_zero (msg.foldl crc16Word 0#16) sig

/-! ### Part C: P2 NRZI Bijection, Bit-Stuffing Run-Length Bounds & Unbounded Stream Left-Inverse -/

/-- Single-bit NRZI line encoder matching `rtl/protocol_core.v` lines 535-537. -/
def nrziStep (mode : BitVec 2) (lvl e : Bool) : Bool :=
  if mode == 1#2 then xor lvl (!e)
  else if mode == 2#2 then xor lvl e
  else e

/-- Single-bit NRZI line decoder (exact inverse of `nrziStep` for `mode ∈ {0, 1, 2}`). -/
def nrziUnstep (mode : BitVec 2) (prev_lvl cur_lvl : Bool) : Bool :=
  if mode == 1#2 then !(xor prev_lvl cur_lvl)
  else if mode == 2#2 then xor prev_lvl cur_lvl
  else cur_lvl

/-- Multi-bit NRZI stream encoder starting from line level `lvl`. -/
def nrziEncodeStream (mode : BitVec 2) : Bool → List Bool → List Bool
  | _,   []      => []
  | lvl, e :: es =>
    let lvl' := nrziStep mode lvl e
    lvl' :: nrziEncodeStream mode lvl' es

/-- Multi-bit NRZI stream decoder starting from initial line level `lvl`. -/
def nrziDecodeStream (mode : BitVec 2) : Bool → List Bool → List Bool
  | _,   []          => []
  | lvl, lvl' :: ls  =>
    nrziUnstep mode lvl lvl' :: nrziDecodeStream mode lvl' ls

/-- L4.14: Unbounded NRZI stream invertibility: for NRZ (`00`), USB toggle-on-zero (`01`),
    and toggle-on-one (`10`), and every initial line level `lvl₀`, `nrziDecodeStream`
    recovers the exact input bitstream of arbitrary length. -/
theorem nrzi_encode_decode_stream_bijection (mode : BitVec 2) (lvl₀ : Bool) (bits : List Bool)
    (hmode : mode = 0#2 ∨ mode = 1#2 ∨ mode = 2#2) :
    nrziDecodeStream mode lvl₀ (nrziEncodeStream mode lvl₀ bits) = bits := by
  induction bits generalizing lvl₀ with
  | nil => rfl
  | cons e es ih =>
    have hstep : nrziUnstep mode lvl₀ (nrziStep mode lvl₀ e) = e := by
      rcases hmode with rfl|rfl|rfl <;> cases lvl₀ <;> cases e <;> rfl
    simp only [nrziEncodeStream, nrziDecodeStream, hstep]
    rw [ih (nrziStep mode lvl₀ e)]

/-- L4.15: `RCTL LINE_OUT` always returns a valid differential pair (`0x01` or `0x02`, never SE0/SE1),
    and `p2LinePut` under rule `01` (ones-stuffing, USB $N=6$ / HDLC $N=5$) maintains `cnt ≤ N`
    and strictly forces `e = false` (`0`) whenever `cnt == N` (no $N+1$ consecutive `1`s). -/
theorem p2_ones_stuff_run_bound_and_differential (s : CoreState) (inp : CoreInputs)
    (mode : BitVec 2) (n : BitVec 3) (lvl prev d : Bool) (cnt : BitVec 3)
    (hn_pos : 1 ≤ n.toNat) (hcnt : cnt.toNat ≤ n.toNat) :
    let cfg : BitVec 7 := n ++ 1#2 ++ mode
    let r := p2LinePut cfg lvl prev cnt d
    let line_out := coreRctlVal s inp CTL_LINE_OUT
    (line_out = 0x01#8 ∨ line_out = 0x02#8) ∧
    r.2.2.1.toNat ≤ n.toNat ∧
    (cnt == n → r.2.2.2 = true ∧ r.2.1 = false ∧ r.2.2.1 = 0#3) := by
  have hlo : coreRctlVal s inp CTL_LINE_OUT = 0x01#8 ∨ coreRctlVal s inp CTL_LINE_OUT = 0x02#8 := by
    unfold coreRctlVal
    cases s.line_lvl
    · exact Or.inr rfl
    · exact Or.inl rfl
  have hcfg_rule : ((n ++ 1#2 ++ mode : BitVec 7).extractLsb' 2 2) = 1#2 := by
    apply BitVec.eq_of_getLsbD_eq; intro i hi
    have h : i = 0 ∨ i = 1 := by omega
    rcases h with rfl|rfl <;> simp only [BitVec.getLsbD_extractLsb', BitVec.getLsbD_append] <;> rfl
  have hcfg_n : ((n ++ 1#2 ++ mode : BitVec 7).extractLsb' 4 3) = n := by
    apply BitVec.eq_of_getLsbD_eq; intro i hi
    have h : i = 0 ∨ i = 1 ∨ i = 2 := by omega
    rcases h with rfl|rfl|rfl <;> simp only [BitVec.getLsbD_extractLsb', BitVec.getLsbD_append] <;> rfl
  dsimp only
  refine ⟨hlo, ?_, ?_⟩
  · unfold p2LinePut
    simp only [hcfg_rule, hcfg_n]
    have hn_lt : n.toNat < 8 := n.isLt
    have hcnt_lt : cnt.toNat < 8 := cnt.isLt
    by_cases hdue : (cnt == n) = true
    · simp [hdue]
    · have hne : cnt.toNat ≠ n.toNat := by
        intro heq; exact hdue (beq_iff_eq.mpr (BitVec.eq_of_toNat_eq heq))
      cases d
      · simp [hdue]
      · simp [hdue, BitVec.toNat_add]; omega
  · intro hdue
    unfold p2LinePut
    simp [hcfg_rule, hcfg_n, hdue]

/-- L4.16: `p2LinePut` under rule `10` (equal-bit stuffing, CAN $N=5$) maintains `cnt ≤ N`
    and strictly forces `e = !prev` with `cnt_n = 1` whenever `cnt == N` (no $N+1$ consecutive equal bits). -/
theorem p2_equal_stuff_run_bound (mode : BitVec 2) (n : BitVec 3) (lvl prev d : Bool) (cnt : BitVec 3)
    (hn_pos : 1 ≤ n.toNat) (hcnt : cnt.toNat ≤ n.toNat) :
    let cfg : BitVec 7 := n ++ 2#2 ++ mode
    let r := p2LinePut cfg lvl prev cnt d
    r.2.2.1.toNat ≤ n.toNat ∧
    (cnt == n → r.2.2.2 = true ∧ r.2.1 = (!prev) ∧ r.2.2.1 = 1#3) := by
  have hcfg_rule : ((n ++ 2#2 ++ mode : BitVec 7).extractLsb' 2 2) = 2#2 := by
    apply BitVec.eq_of_getLsbD_eq; intro i hi
    have h : i = 0 ∨ i = 1 := by omega
    rcases h with rfl|rfl <;> simp only [BitVec.getLsbD_extractLsb', BitVec.getLsbD_append] <;> rfl
  have hcfg_n : ((n ++ 2#2 ++ mode : BitVec 7).extractLsb' 4 3) = n := by
    apply BitVec.eq_of_getLsbD_eq; intro i hi
    have h : i = 0 ∨ i = 1 ∨ i = 2 := by omega
    rcases h with rfl|rfl|rfl <;> simp only [BitVec.getLsbD_extractLsb', BitVec.getLsbD_append] <;> rfl
  have hn_lt : n.toNat < 8 := n.isLt
  have hcnt_lt : cnt.toNat < 8 := cnt.isLt
  dsimp only
  constructor
  · unfold p2LinePut
    simp only [hcfg_rule, hcfg_n]
    by_cases hdue : (cnt == n) = true
    · cases prev <;> simp [hdue, hn_pos]
    · have hne : cnt.toNat ≠ n.toNat := by
        intro heq; exact hdue (beq_iff_eq.mpr (BitVec.eq_of_toNat_eq heq))
      cases prev <;> cases d <;> simp [hdue, BitVec.toNat_add] <;> omega
  · intro hdue
    unfold p2LinePut
    cases prev <;> simp [hcfg_rule, hcfg_n, hdue]

/-- Exact P2 transmitter stream driven by `p2LinePut` with firmware retry on `LINE_STUF = 1`. -/
def p2EncodeAux (cfg : BitVec 7) (lvl prev : Bool) (cnt : BitVec 3) : List Bool → List Bool
  | []      => []
  | b :: bs =>
    let (lvl1, e1, cnt1, due1) := p2LinePut cfg lvl prev cnt b
    if due1 then
      let (lvl2, e2, cnt2, _) := p2LinePut cfg lvl1 e1 cnt1 b
      lvl1 :: lvl2 :: p2EncodeAux cfg lvl2 e2 cnt2 bs
    else
      lvl1 :: p2EncodeAux cfg lvl1 e1 cnt1 bs

/-- Top-level P2 transmitter from freshly configured `WCTL LINE_CFG` (`cnt = 0`, `prev = false`). -/
def p2EncodeStream (mode rule : BitVec 2) (n : BitVec 3) (lvl₀ : Bool) (bits : List Bool) : List Bool :=
  p2EncodeAux (n ++ rule ++ mode) lvl₀ false 0#3 bits

/-- Exact receiver bit-unstuffer matching P2's stuffing rules (`00` off, `01` ones, `10` equal). -/
def p2UnstuffAux (rule : BitVec 2) (n : BitVec 3) (prev : Bool) (cnt : BitVec 3) : List Bool → List Bool
  | []      => []
  | e :: es =>
    let ones  := (rule == 1#2)
    let equal := (rule == 2#2)
    let due   := (ones || equal) && (cnt == n)
    let run   := if ones then e else (e == prev)
    let cnt'  := if run then cnt + 1#3 else (if ones then 0#3 else 1#3)
    if due then
      p2UnstuffAux rule n e cnt' es
    else
      e :: p2UnstuffAux rule n e cnt' es

/-- Top-level receiver unstuffer starting from initial state `(prev = false, cnt = 0)`. -/
def p2UnstuffStream (rule : BitVec 2) (n : BitVec 3) (ebits : List Bool) : List Bool :=
  p2UnstuffAux rule n false 0#3 ebits

/-- Helper pre-NRZI stuffed bitstream so NRZI and unstuffing factor cleanly. -/
private def p2StuffAux (cfg : BitVec 7) (prev : Bool) (cnt : BitVec 3) : List Bool → List Bool
  | []      => []
  | b :: bs =>
    let (_, e1, cnt1, due1) := p2LinePut cfg false prev cnt b
    if due1 then
      let (_, e2, cnt2, _) := p2LinePut cfg false e1 cnt1 b
      e1 :: e2 :: p2StuffAux cfg e2 cnt2 bs
    else
      e1 :: p2StuffAux cfg e1 cnt1 bs

private theorem cfg_extract_mode (mode rule : BitVec 2) (n : BitVec 3) :
    ((n ++ rule ++ mode : BitVec 7).extractLsb' 0 2) = mode := by
  apply BitVec.eq_of_getLsbD_eq; intro i hi
  have h : i = 0 ∨ i = 1 := by omega
  rcases h with rfl|rfl <;> simp only [BitVec.getLsbD_extractLsb', BitVec.getLsbD_append] <;> rfl

private theorem cfg_extract_rule (mode rule : BitVec 2) (n : BitVec 3) :
    ((n ++ rule ++ mode : BitVec 7).extractLsb' 2 2) = rule := by
  apply BitVec.eq_of_getLsbD_eq; intro i hi
  have h : i = 0 ∨ i = 1 := by omega
  rcases h with rfl|rfl <;> simp only [BitVec.getLsbD_extractLsb', BitVec.getLsbD_append] <;> rfl

private theorem cfg_extract_n (mode rule : BitVec 2) (n : BitVec 3) :
    ((n ++ rule ++ mode : BitVec 7).extractLsb' 4 3) = n := by
  apply BitVec.eq_of_getLsbD_eq; intro i hi
  have h : i = 0 ∨ i = 1 ∨ i = 2 := by omega
  rcases h with rfl|rfl|rfl <;> simp only [BitVec.getLsbD_extractLsb', BitVec.getLsbD_append] <;> rfl

private theorem p2LinePut_indep_lvl (cfg : BitVec 7) (lv pr : Bool) (ct : BitVec 3) (d : Bool) :
    (p2LinePut cfg lv pr ct d).1 = nrziStep (cfg.extractLsb' 0 2) lv (p2LinePut cfg false pr ct d).2.1 ∧
    (p2LinePut cfg lv pr ct d).2 = (p2LinePut cfg false pr ct d).2 := by
  unfold p2LinePut nrziStep
  exact ⟨rfl, rfl⟩

private theorem p2EncodeAux_eq_nrzi_stuff (mode rule : BitVec 2) (n : BitVec 3) :
    ∀ (bits : List Bool) (lvl prev : Bool) (cnt : BitVec 3),
      p2EncodeAux (n ++ rule ++ mode) lvl prev cnt bits =
      nrziEncodeStream mode lvl (p2StuffAux (n ++ rule ++ mode) prev cnt bits)
  | [], _, _, _ => rfl
  | b :: bs, lvl, prev, cnt => by
    let cfg := n ++ rule ++ mode
    have hm : cfg.extractLsb' 0 2 = mode := cfg_extract_mode mode rule n
    have ⟨hl1, hr1⟩ := p2LinePut_indep_lvl cfg lvl prev cnt b
    rw [hm] at hl1
    have heq1 : p2LinePut cfg lvl prev cnt b =
        (nrziStep mode lvl (p2LinePut cfg false prev cnt b).2.1,
         (p2LinePut cfg false prev cnt b).2.1,
         (p2LinePut cfg false prev cnt b).2.2.1,
         (p2LinePut cfg false prev cnt b).2.2.2) := by
      cases hp1 : p2LinePut cfg lvl prev cnt b with | mk a1 rest1 =>
      cases hp0 : p2LinePut cfg false prev cnt b with | mk a0 rest0 =>
      simp [hp1, hp0] at hl1 hr1
      subst hl1 hr1; rfl
    simp only [p2EncodeAux, p2StuffAux]
    change (let (lvl1, e1, cnt1, due1) := p2LinePut cfg lvl prev cnt b
            if due1 then
              let (lvl2, e2, cnt2, _) := p2LinePut cfg lvl1 e1 cnt1 b
              lvl1 :: lvl2 :: p2EncodeAux cfg lvl2 e2 cnt2 bs
            else lvl1 :: p2EncodeAux cfg lvl1 e1 cnt1 bs) =
           nrziEncodeStream mode lvl
            (let (_, e1, cnt1, due1) := p2LinePut cfg false prev cnt b
             if due1 then
               let (_, e2, cnt2, _) := p2LinePut cfg false e1 cnt1 b
               e1 :: e2 :: p2StuffAux cfg e2 cnt2 bs
             else e1 :: p2StuffAux cfg e1 cnt1 bs)
    rw [heq1]
    dsimp only
    by_cases hdue1 : (p2LinePut cfg false prev cnt b).2.2.2 = true
    · have ⟨hl2, hr2⟩ := p2LinePut_indep_lvl cfg
          (nrziStep mode lvl (p2LinePut cfg false prev cnt b).2.1)
          (p2LinePut cfg false prev cnt b).2.1
          (p2LinePut cfg false prev cnt b).2.2.1 b
      rw [hm] at hl2
      have heq2 : p2LinePut cfg
          (nrziStep mode lvl (p2LinePut cfg false prev cnt b).2.1)
          (p2LinePut cfg false prev cnt b).2.1
          (p2LinePut cfg false prev cnt b).2.2.1 b =
          (nrziStep mode (nrziStep mode lvl (p2LinePut cfg false prev cnt b).2.1)
            (p2LinePut cfg false (p2LinePut cfg false prev cnt b).2.1 (p2LinePut cfg false prev cnt b).2.2.1 b).2.1,
           (p2LinePut cfg false (p2LinePut cfg false prev cnt b).2.1 (p2LinePut cfg false prev cnt b).2.2.1 b).2.1,
           (p2LinePut cfg false (p2LinePut cfg false prev cnt b).2.1 (p2LinePut cfg false prev cnt b).2.2.1 b).2.2.1,
           (p2LinePut cfg false (p2LinePut cfg false prev cnt b).2.1 (p2LinePut cfg false prev cnt b).2.2.1 b).2.2.2) := by
        cases hp1 : p2LinePut cfg (nrziStep mode lvl (p2LinePut cfg false prev cnt b).2.1)
          (p2LinePut cfg false prev cnt b).2.1 (p2LinePut cfg false prev cnt b).2.2.1 b with | mk a1 rest1 =>
        cases hp0 : p2LinePut cfg false
          (p2LinePut cfg false prev cnt b).2.1 (p2LinePut cfg false prev cnt b).2.2.1 b with | mk a0 rest0 =>
        simp [hp1, hp0] at hl2 hr2
        subst hl2 hr2; rfl
      simp only [hdue1, ↓reduceIte, nrziEncodeStream]
      rw [heq2]
      dsimp only
      rw [p2EncodeAux_eq_nrzi_stuff mode rule n bs]
    · simp only [hdue1, Bool.false_eq_true, ↓reduceIte, nrziEncodeStream]
      rw [p2EncodeAux_eq_nrzi_stuff mode rule n bs]

/-- Valid P2 stuffing configurations:
    - `rule = 0` (off),
    - `rule = 1` (ones-stuffing with `1 ≤ N ≤ 7`, e.g. HDLC `N=5`, USB `N=6`),
    - `rule = 2` (equal-bit stuffing with `2 ≤ N ≤ 7`, e.g. CAN `N=5`). -/
def ValidP2StuffCfg (rule : BitVec 2) (n : BitVec 3) : Prop :=
  rule = 0#2 ∨
  (rule = 1#2 ∧ 1 ≤ n.toNat) ∨
  (rule = 2#2 ∧ 2 ≤ n.toNat)

private theorem p2UnstuffAux_p2StuffAux (mode rule : BitVec 2) (n : BitVec 3)
    (hvalid : ValidP2StuffCfg rule n) :
    ∀ (bits : List Bool) (prev : Bool) (cnt : BitVec 3),
      (rule = 0#2 ∨ cnt.toNat ≤ n.toNat) →
      p2UnstuffAux rule n prev cnt (p2StuffAux (n ++ rule ++ mode) prev cnt bits) = bits
  | [], _, _, _ => rfl
  | b :: bs, prev, cnt, hinv => by
    have hrule := cfg_extract_rule mode rule n
    have hn    := cfg_extract_n mode rule n
    have hn_lt : n.toNat < 8 := n.isLt
    have hcnt_lt : cnt.toNat < 8 := cnt.isLt
    rcases hvalid with rfl | ⟨rfl, hn1⟩ | ⟨rfl, hn2⟩
    · simp only [p2StuffAux, p2LinePut, hrule, hn]
      have h0 : ((0#2 == 1#2) || (0#2 == 2#2)) = false := rfl
      simp only [h0, Bool.false_and, Bool.false_eq_true, ↓reduceIte, p2UnstuffAux]
      have h0' : (0#2 == 1#2) = false := rfl
      simp only [h0', Bool.false_eq_true, ↓reduceIte]
      congr 1
      exact p2UnstuffAux_p2StuffAux mode 0#2 n (Or.inl rfl) bs b _ (Or.inl rfl)
    · have hcnt_le : cnt.toNat ≤ n.toNat := by
        cases hinv with
        | inl h0 => cases h0
        | inr hle => exact hle
      have h11 : (1#2 == 1#2) = true := rfl
      have h12 : (1#2 == 2#2) = false := rfl
      cases hdue : (cnt == n)
      · have hne : cnt.toNat ≠ n.toNat := by
          intro heq; have := beq_iff_eq.mpr (BitVec.eq_of_toNat_eq heq); rw [this] at hdue; cases hdue
        cases b
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h11, h12, Bool.true_or, Bool.true_and,
                     Bool.false_eq_true, ↓reduceIte, p2UnstuffAux]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 1#2 n (Or.inr (Or.inl ⟨rfl, hn1⟩)) bs false 0#3
            (Or.inr (Nat.zero_le _))
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h11, h12, Bool.true_or, Bool.true_and,
                     Bool.false_eq_true, ↓reduceIte, p2UnstuffAux]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 1#2 n (Or.inr (Or.inl ⟨rfl, hn1⟩)) bs true (cnt + 1#3)
            (Or.inr (by simp [BitVec.toNat_add]; omega))
      · have hn_ne0 : (0#3 == n) = false := by
          cases h : (0#3 == n)
          · rfl
          · rw [beq_iff_eq] at h; have := congrArg BitVec.toNat h; simp at this; omega
        cases b
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h11, h12, Bool.true_or, Bool.true_and,
                     Bool.false_and, ↓reduceIte, Bool.false_eq_true, hn_ne0, p2UnstuffAux]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 1#2 n (Or.inr (Or.inl ⟨rfl, hn1⟩)) bs false 0#3
            (Or.inr (Nat.zero_le _))
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h11, h12, Bool.true_or, Bool.true_and,
                     Bool.false_and, ↓reduceIte, Bool.false_eq_true, hn_ne0, p2UnstuffAux]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 1#2 n (Or.inr (Or.inl ⟨rfl, hn1⟩)) bs true (0#3 + 1#3)
            (Or.inr (by simp; omega))
    · have hcnt_le : cnt.toNat ≤ n.toNat := by
        cases hinv with
        | inl h0 => cases h0
        | inr hle => exact hle
      have h21 : (2#2 == 1#2) = false := rfl
      have h22 : (2#2 == 2#2) = true := rfl
      cases hdue : (cnt == n)
      · have hne : cnt.toNat ≠ n.toNat := by
          intro heq; have := beq_iff_eq.mpr (BitVec.eq_of_toNat_eq heq); rw [this] at hdue; cases hdue
        cases prev <;> cases b
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h21, h22, Bool.false_or, Bool.true_and,
                     Bool.false_eq_true, ↓reduceIte, p2UnstuffAux]
          have heq_ff : (false == false) = true := rfl
          simp only [heq_ff, ↓reduceIte]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 2#2 n (Or.inr (Or.inr ⟨rfl, hn2⟩)) bs false (cnt + 1#3)
            (Or.inr (by simp [BitVec.toNat_add]; omega))
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h21, h22, Bool.false_or, Bool.true_and,
                     Bool.false_eq_true, ↓reduceIte, p2UnstuffAux]
          have heq_tf : (true == false) = false := rfl
          simp only [heq_tf, Bool.false_eq_true, ↓reduceIte]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 2#2 n (Or.inr (Or.inr ⟨rfl, hn2⟩)) bs true 1#3
            (Or.inr (by simp; omega))
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h21, h22, Bool.false_or, Bool.true_and,
                     Bool.false_eq_true, ↓reduceIte, p2UnstuffAux]
          have heq_ft : (false == true) = false := rfl
          simp only [heq_ft, Bool.false_eq_true, ↓reduceIte]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 2#2 n (Or.inr (Or.inr ⟨rfl, hn2⟩)) bs false 1#3
            (Or.inr (by simp; omega))
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h21, h22, Bool.false_or, Bool.true_and,
                     Bool.false_eq_true, ↓reduceIte, p2UnstuffAux]
          have heq_tt : (true == true) = true := rfl
          simp only [heq_tt, ↓reduceIte]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 2#2 n (Or.inr (Or.inr ⟨rfl, hn2⟩)) bs true (cnt + 1#3)
            (Or.inr (by simp [BitVec.toNat_add]; omega))
      · have hn_ne1 : (1#3 == n) = false := by
          cases h : (1#3 == n)
          · rfl
          · rw [beq_iff_eq] at h; have := congrArg BitVec.toNat h; simp at this; omega
        cases prev <;> cases b
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h21, h22, Bool.false_or, Bool.true_and,
                     Bool.false_eq_true, ↓reduceIte, hn_ne1, p2UnstuffAux]
          have htf : (true == false) = false := rfl
          have hft : (false == true) = false := rfl
          simp only [Bool.not_false, Bool.and_true, htf, hft, Bool.false_eq_true, ↓reduceIte, hn_ne1]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 2#2 n (Or.inr (Or.inr ⟨rfl, hn2⟩)) bs false 1#3
            (Or.inr (by simp; omega))
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h21, h22, Bool.false_or, Bool.true_and,
                     Bool.false_eq_true, ↓reduceIte, hn_ne1, p2UnstuffAux]
          have htf : (true == false) = false := rfl
          have htt : (true == true) = true := rfl
          simp only [Bool.not_false, Bool.and_true, htf, htt, Bool.false_eq_true, ↓reduceIte, hn_ne1]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 2#2 n (Or.inr (Or.inr ⟨rfl, hn2⟩)) bs true (1#3 + 1#3)
            (Or.inr (by simp; omega))
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h21, h22, Bool.false_or, Bool.true_and,
                     Bool.false_eq_true, ↓reduceIte, hn_ne1, p2UnstuffAux]
          have hft : (false == true) = false := rfl
          have hff : (false == false) = true := rfl
          simp only [Bool.not_true, Bool.and_false, hft, hff, Bool.false_eq_true, ↓reduceIte, hn_ne1]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 2#2 n (Or.inr (Or.inr ⟨rfl, hn2⟩)) bs false (1#3 + 1#3)
            (Or.inr (by simp; omega))
        · simp only [p2StuffAux, p2LinePut, hrule, hn, hdue, h21, h22, Bool.false_or, Bool.true_and,
                     Bool.false_eq_true, ↓reduceIte, hn_ne1, p2UnstuffAux]
          have hft : (false == true) = false := rfl
          have htf : (true == false) = false := rfl
          simp only [Bool.not_true, Bool.and_false, hft, htf, Bool.false_eq_true, ↓reduceIte, hn_ne1]
          congr 1
          exact p2UnstuffAux_p2StuffAux mode 2#2 n (Or.inr (Or.inr ⟨rfl, hn2⟩)) bs true 1#3
            (Or.inr (by simp; omega))

/-- L4.17: **Unbounded P2 Bitstream Left-Inverse Theorem**:
    For ALL arbitrary-length input bitstreams `bits : List Bool`, ALL initial line levels `lvl₀ : Bool`,
    ALL invertible NRZI modes (`00` NRZ, `01` USB zero-toggle, `10` one-toggle), and ALL valid
    stuffing rules (`00` unstuffed, `01` USB/HDLC ones-stuffing `N ≥ 1`, `10` CAN equal-stuffing `N ≥ 2`),
    decoding NRZI and unstuffing recovers `bits` with zero loss or ambiguity:
    `p2UnstuffStream rule n (nrziDecodeStream mode lvl₀ (p2EncodeStream mode rule n lvl₀ bits)) = bits`. -/
theorem p2_unstuff_nrziDecode_encode_stream_id (mode rule : BitVec 2) (n : BitVec 3)
    (lvl₀ : Bool) (bits : List Bool)
    (hmode : mode = 0#2 ∨ mode = 1#2 ∨ mode = 2#2)
    (hvalid : ValidP2StuffCfg rule n) :
    p2UnstuffStream rule n (nrziDecodeStream mode lvl₀ (p2EncodeStream mode rule n lvl₀ bits)) = bits := by
  unfold p2EncodeStream p2UnstuffStream
  rw [p2EncodeAux_eq_nrzi_stuff mode rule n bits lvl₀ false 0#3]
  rw [nrzi_encode_decode_stream_bijection mode lvl₀ _ hmode]
  exact p2UnstuffAux_p2StuffAux mode rule n hvalid bits false 0#3 (Or.inr (Nat.zero_le _))

end Layer4Primitives
