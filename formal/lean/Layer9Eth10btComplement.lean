-- SPDX-License-Identifier: Apache-2.0
/-
  formal/lean/Layer9Eth10btComplement.lean

  Layer 9 (Epic #880, Phase 1, Item 2): Complementary `TD+` / `TD-` Differential
  10BASE-T Outputs Across Both Engines (`eth_10bt_p.hex` on Engine 0 `uo_out[0]`
  and `eth_10bt_n.hex` on Engine 1 `uio[0]`).

  Proves:
    1. Complete single-engine waveform theorem for `eth_10bt_n` (`n_prologue_setup24`,
       `n_tail7`, `n_head7`, `n_fcs_head`, `n_fcs_loop`, `n_fcs_end`, `n_fcs_all32`,
       `n_payload_loop`): across all `48 * (table.length + 5)` frame-body cycles
       (preamble, SFD, payload, and live 32-bit IEEE 802.3 FCS with `CRC_CFG = 0x7F`
       hardware readout inversion), `port_uio_out[0]` equals the exact bitwise Boolean
       complement `(manchesterBits (eth10btFrameBits table)).map Bool.not` of `TD+`.
    2. Cycle-accurate coupled 2-engine top-level execution (`TwoEngineTopState`:
       `SupervisorState` + Engine 0 synchronous SRAM/shim/core + Engine 1 synchronous
       SRAM/shim/core + DR 0027 disjoint pin crossbar + DR 0020 pad equations),
       proving the 16-cycle post-load startup and phase-alignment sequence
       (`twoEngine_startup16_phase_lock`: Engine 0 `+1` priming cycle, `PIN_UIO_MASK`
       / `PIN_UO_MASK` assignment, `WCTL ENG_CTRL, 0x03` Engine 1 release, and
       `WAIT 4` alignment against Engine 1's `+1` priming cycle + 4-cycle `UIO_OUT` /
       `UIO_DIR` prologue so both engines enter `send_frame` on cycle 16).
    3. Closed-PC-region synchronous-SRAM + `protocol_engine_shim` lockstep bridge
       from cycle 16 onward (`twoEngineRun_body_lockstep`), handling `RCTL PM_DATA_HI`
       table reads without restricting table data words.
    4. All-payload, all-length differential opposition theorem
       (`eth10bt_two_engine_complementary_all_payloads`) and concrete instantiation
       on the committed `(eth_10bt_p.hex, eth_10bt_n.hex)` pair
       (`eth10bt_committed_images_complementary_frame`): at every cycle of the frame
       body, `topTdMinus = !topTdPlus` and `topTdMinusOe = true`.

  Zero `sorry`, zero custom axioms, zero external dependencies.
-/

import lean.Layer1Isa
import lean.Layer2LatencyLoad
import lean.Layer3FetchAhead
import lean.Layer4Primitives
import lean.Layer7OpenDrain
import lean.Layer8MultiEngine
import lean.Layer9Eth10btImage
import lean.Layer9FirmwareTiming
import lean.Layer9PassiveListen

namespace Layer9Eth10btComplement

open Layer1Isa
open Layer2LatencyLoad
open Layer3FetchAhead
open Layer4Primitives
open Layer7OpenDrain
open Layer8MultiEngine
open Layer9Eth10btImage
open Layer9FirmwareTiming
open Layer9PassiveListen

/-! ## Part A: `eth_10bt_n` (`TD-`) Waveform Model & Inverted Manchester Algebra -/

/-- `TD-` internal port register trace (`port_uio_out` bit 0) after cycles `1 .. t`. -/
def fwUioLine (mem : Mem256) (t : Nat) (s : CoreState) : List Bool :=
  (List.range t).map (fun k => (fwRun mem (k + 1) s).port_uio_out.getLsbD 0)

/-- `fwUioLine` concatenates across consecutive cycle horizons `t1 + t2`. -/
theorem fwUioLine_add (mem : Mem256) (t1 t2 : Nat) (s : CoreState) :
    fwUioLine mem (t1 + t2) s = fwUioLine mem t1 s ++ fwUioLine mem t2 (fwRun mem t1 s) := by
  simp only [fwUioLine, List.range_add, List.map_append, List.map_map]
  congr 1
  apply List.map_congr_left
  intro k _
  show (fwRun mem ((t1 + k) + 1) s).port_uio_out.getLsbD 0 =
       (fwRun mem (k + 1) (fwRun mem t1 s)).port_uio_out.getLsbD 0
  rw [Nat.add_assoc, fwRun_add]

/-- Complementary 6-cycle 10BASE-T Manchester bit on `TD-` (`3` cycles `b`, `3` cycles `!b`). -/
def manchesterBitBar (b : Bool) : List Bool :=
  [b, b, b, !b, !b, !b]

/-- Complementary Manchester bit sequence across `bs`. -/
def manchesterBitsBar : List Bool → List Bool
  | [] => []
  | b :: bs => manchesterBitBar b ++ manchesterBitsBar bs

theorem manchesterBitBar_eq_map_not (b : Bool) :
    manchesterBitBar b = (manchesterBit b).map Bool.not := by
  cases b <;> rfl

theorem manchesterBitsBar_append (bs1 bs2 : List Bool) :
    manchesterBitsBar (bs1 ++ bs2) = manchesterBitsBar bs1 ++ manchesterBitsBar bs2 := by
  induction bs1 with
  | nil => rfl
  | cons b rest ih => simp [manchesterBitsBar, ih, List.append_assoc]

/-- Every cycle of `manchesterBitsBar bs` is the exact Boolean negation of `manchesterBits bs`. -/
theorem manchesterBitsBar_eq_map_not (bs : List Bool) :
    manchesterBitsBar bs = (manchesterBits bs).map Bool.not := by
  induction bs with
  | nil => rfl
  | cons b rest ih =>
    simp [manchesterBitsBar, manchesterBits, manchesterBitBar_eq_map_not, ih]

private theorem setByte32_four_n (w : BitVec 32) (b0 b1 b2 b3 : BitVec 8) :
    setByte32 (setByte32 (setByte32 (setByte32 w 0#2 b0) 1#2 b1) 2#2 b2) 3#2 b3 =
      b3 ++ (b2 ++ (b1 ++ b0)) := by
  let w0 := w.extractLsb' 8 24 ++ b0
  let w1 := w0.extractLsb' 16 16 ++ b1 ++ w0.extractLsb' 0 8
  let w2 := w1.extractLsb' 24 8 ++ b2 ++ w1.extractLsb' 0 16
  have hred : setByte32 (setByte32 (setByte32 (setByte32 w 0#2 b0) 1#2 b1) 2#2 b2) 3#2 b3 =
      b3 ++ w2.extractLsb' 0 24 := rfl
  rw [hred]
  dsimp only [w2, w1, w0]
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  have hcases :
      i = 0 ∨ i = 1 ∨ i = 2 ∨ i = 3 ∨ i = 4 ∨ i = 5 ∨ i = 6 ∨ i = 7 ∨
      i = 8 ∨ i = 9 ∨ i = 10 ∨ i = 11 ∨ i = 12 ∨ i = 13 ∨ i = 14 ∨ i = 15 ∨
      i = 16 ∨ i = 17 ∨ i = 18 ∨ i = 19 ∨ i = 20 ∨ i = 21 ∨ i = 22 ∨ i = 23 ∨
      i = 24 ∨ i = 25 ∨ i = 26 ∨ i = 27 ∨ i = 28 ∨ i = 29 ∨ i = 30 ∨ i = 31 := by omega
  rcases hcases with
    rfl | rfl | rfl | rfl | rfl | rfl | rfl | rfl |
    rfl | rfl | rfl | rfl | rfl | rfl | rfl | rfl |
    rfl | rfl | rfl | rfl | rfl | rfl | rfl | rfl |
    rfl | rfl | rfl | rfl | rfl | rfl | rfl | rfl <;>
    simp only [BitVec.getLsbD_append, BitVec.getLsbD_extractLsb'] <;> rfl

/-! ## Part B: Straight-Line Chunks & Inductive Frame Proof for `eth_10bt_n` -/

section

set_option linter.unusedSimpArgs false
set_option maxHeartbeats 4000000

local macro "simp_fwn" loc:Lean.Parser.Tactic.location : tactic =>
  `(tactic| simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal,
      RegFile.read, RegFile.write, decodeWord, coreResetState,
      OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR,
      OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT,
      PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT,
      CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO,
      CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID,
      CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE,
      CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF,
      getByte32, p1Mask, ff8_eq_allOnes,
      BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right] $loc)

/-- `send_frame` of `eth_10bt_n` (`0x04..0x1B`, 24 cycles): configures P1 reflected CRC-32 with
    `CRC_CFG = 0x7F` (`crc_inv = true`), `CRC_POLY = 0xEDB88320`, `CRC_STATE = 0x26B6A4C8`,
    `PM_ADDR = 141` (`0x8D`), `R1 = 0x55` (data), `R0 = 0xAA` (complement), `R3 = 0xFF`,
    and jumps to `octet_bit0` (`0x22`). -/
theorem n_prologue_setup24 (mem : Mem256) (r0 r1 r2 r3 dir od wc : BitVec 8)
    (hcode : ∀ a : BitVec 8, a.toNat < 141 → memRead8 mem a = eth10btNWord a)
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x04#8, regs := ⟨r0, r1, r2, r3⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc }) :
    fwRun mem 24 s =
      { coreResetState with
        fetch_valid := true
        pc := 0x22#8
        regs := ⟨0xAA#8, 0x55#8, r2, 0xFF#8⟩
        uio_dir := dir
        uio_od := od
        wait_cnt := wc
        pm_addr_r := 0x8D#8
        crc_wm1 := 0x1F#5
        crc_refl := true
        crc_inv := true
        crc_ptr := 0#2
        crc_poly := 0xEDB88320#32
        crc_state := 0x26B6A4C8#32 } ∧
    fwUioLine mem 24 s = List.replicate 24 false := by
  have w04 : memRead8 mem 0x04#8 = 0x1CFF#16 := hcode _ (by decide)
  have w05 : memRead8 mem 0x05#8 = 0x107F#16 := hcode _ (by decide)
  have w06 : memRead8 mem 0x06#8 = 0xA010#16 := hcode _ (by decide)
  have w07 : memRead8 mem 0x07#8 = 0x1020#16 := hcode _ (by decide)
  have w08 : memRead8 mem 0x08#8 = 0xA011#16 := hcode _ (by decide)
  have w09 : memRead8 mem 0x09#8 = 0x1083#16 := hcode _ (by decide)
  have w0A : memRead8 mem 0x0A#8 = 0xA011#16 := hcode _ (by decide)
  have w0B : memRead8 mem 0x0B#8 = 0x10B8#16 := hcode _ (by decide)
  have w0C : memRead8 mem 0x0C#8 = 0xA011#16 := hcode _ (by decide)
  have w0D : memRead8 mem 0x0D#8 = 0x10ED#16 := hcode _ (by decide)
  have w0E : memRead8 mem 0x0E#8 = 0xA011#16 := hcode _ (by decide)
  have w0F : memRead8 mem 0x0F#8 = 0x10C8#16 := hcode _ (by decide)
  have w10 : memRead8 mem 0x10#8 = 0xA012#16 := hcode _ (by decide)
  have w11 : memRead8 mem 0x11#8 = 0x10A4#16 := hcode _ (by decide)
  have w12 : memRead8 mem 0x12#8 = 0xA012#16 := hcode _ (by decide)
  have w13 : memRead8 mem 0x13#8 = 0x10B6#16 := hcode _ (by decide)
  have w14 : memRead8 mem 0x14#8 = 0xA012#16 := hcode _ (by decide)
  have w15 : memRead8 mem 0x15#8 = 0x1026#16 := hcode _ (by decide)
  have w16 : memRead8 mem 0x16#8 = 0xA012#16 := hcode _ (by decide)
  have w17 : memRead8 mem 0x17#8 = 0x108D#16 := hcode _ (by decide)
  have w18 : memRead8 mem 0x18#8 = 0xA002#16 := hcode _ (by decide)
  have w19 : memRead8 mem 0x19#8 = 0x1455#16 := hcode _ (by decide)
  have w1A : memRead8 mem 0x1A#8 = 0x10AA#16 := hcode _ (by decide)
  have w1B : memRead8 mem 0x1B#8 = 0xC022#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1; have c1 := h1; simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1; rw [w04] at c1; simp_fwn at c1
  generalize h2 : fwStep mem s1 = s2; have c2 := h2; simp only [fwStep, asyncIdealStep] at c2; rw [← c1, w05] at c2; simp_fwn at c2
  generalize h3 : fwStep mem s2 = s3; have c3 := h3; simp only [fwStep, asyncIdealStep] at c3; rw [← c2, w06] at c3; simp_fwn at c3
  generalize h4 : fwStep mem s3 = s4; have c4 := h4; simp only [fwStep, asyncIdealStep] at c4; rw [← c3, w07] at c4; simp_fwn at c4
  generalize h5 : fwStep mem s4 = s5; have c5 := h5; simp only [fwStep, asyncIdealStep] at c5; rw [← c4, w08] at c5; simp_fwn at c5
  generalize h6 : fwStep mem s5 = s6; have c6 := h6; simp only [fwStep, asyncIdealStep] at c6; rw [← c5, w09] at c6; simp_fwn at c6
  generalize h7 : fwStep mem s6 = s7; have c7 := h7; simp only [fwStep, asyncIdealStep] at c7; rw [← c6, w0A] at c7; simp_fwn at c7
  generalize h8 : fwStep mem s7 = s8; have c8 := h8; simp only [fwStep, asyncIdealStep] at c8; rw [← c7, w0B] at c8; simp_fwn at c8
  generalize h9 : fwStep mem s8 = s9; have c9 := h9; simp only [fwStep, asyncIdealStep] at c9; rw [← c8, w0C] at c9; simp_fwn at c9
  generalize h10 : fwStep mem s9 = s10; have c10 := h10; simp only [fwStep, asyncIdealStep] at c10; rw [← c9, w0D] at c10; simp_fwn at c10
  generalize h11 : fwStep mem s10 = s11; have c11 := h11; simp only [fwStep, asyncIdealStep] at c11; rw [← c10, w0E] at c11; simp_fwn at c11
  generalize h12 : fwStep mem s11 = s12; have c12 := h12; simp only [fwStep, asyncIdealStep] at c12; rw [← c11, w0F] at c12; simp_fwn at c12
  generalize h13 : fwStep mem s12 = s13; have c13 := h13; simp only [fwStep, asyncIdealStep] at c13; rw [← c12, w10] at c13; simp_fwn at c13
  generalize h14 : fwStep mem s13 = s14; have c14 := h14; simp only [fwStep, asyncIdealStep] at c14; rw [← c13, w11] at c14; simp_fwn at c14
  generalize h15 : fwStep mem s14 = s15; have c15 := h15; simp only [fwStep, asyncIdealStep] at c15; rw [← c14, w12] at c15; simp_fwn at c15
  generalize h16 : fwStep mem s15 = s16; have c16 := h16; simp only [fwStep, asyncIdealStep] at c16; rw [← c15, w13] at c16; simp_fwn at c16
  generalize h17 : fwStep mem s16 = s17; have c17 := h17; simp only [fwStep, asyncIdealStep] at c17; rw [← c16, w14] at c17; simp_fwn at c17
  generalize h18 : fwStep mem s17 = s18; have c18 := h18; simp only [fwStep, asyncIdealStep] at c18; rw [← c17, w15] at c18; simp_fwn at c18
  generalize h19 : fwStep mem s18 = s19; have c19 := h19; simp only [fwStep, asyncIdealStep] at c19; rw [← c18, w16] at c19; simp_fwn at c19
  generalize h20 : fwStep mem s19 = s20; have c20 := h20; simp only [fwStep, asyncIdealStep] at c20; rw [← c19, w17] at c20; simp_fwn at c20
  generalize h21 : fwStep mem s20 = s21; have c21 := h21; simp only [fwStep, asyncIdealStep] at c21; rw [← c20, w18] at c21; simp_fwn at c21
  generalize h22 : fwStep mem s21 = s22; have c22 := h22; simp only [fwStep, asyncIdealStep] at c22; rw [← c21, w19] at c22; simp_fwn at c22
  generalize h23 : fwStep mem s22 = s23; have c23 := h23; simp only [fwStep, asyncIdealStep] at c23; rw [← c22, w1A] at c23; simp_fwn at c23
  generalize h24 : fwStep mem s23 = s24; have c24 := h24; simp only [fwStep, asyncIdealStep] at c24; rw [← c23, w1B] at c24; simp_fwn at c24
  have hpoly : setByte32 (setByte32 (setByte32 (setByte32 0#32 0#2 0x20#8) 1#2 0x83#8) 2#2 0xB8#8) 3#2 0xED#8 =
      0xEDB88320#32 := by
    rw [setByte32_four_n]; rfl
  have hstate : setByte32 (setByte32 (setByte32 (setByte32 0#32 0#2 0xC8#8) 1#2 0xA4#8) 2#2 0xB6#8) 3#2 0x26#8 =
      0x26B6A4C8#32 := by
    rw [setByte32_four_n]; rfl
  refine ⟨?_, ?_⟩
  · rw [← c24, hpoly, hstate]; rfl
  · simp only [fwUioLine, fwRun, h1, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11, h12, h13, h14,
      h15, h16, h17, h18, h19, h20, h21, h22, h23, h24,
      List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd,
      List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3, ← c4, ← c5, ← c6, ← c7, ← c8, ← c9, ← c10, ← c11, ← c12,
        ← c13, ← c14, ← c15, ← c16, ← c17, ← c18, ← c19, ← c20, ← c21, ← c22, ← c23, ← c24]
    simp [List.replicate]

/-- `octet_loop` of `eth_10bt_n` (`0x1C..0x21`, 6 cycles): bit 7 of octet `x` (`R1 = x`, `R0 = q`). -/
theorem n_tail7 (mem : Mem256)
    (x q y : BitVec 8) (c : BitVec 32) (a p dir od pmh pml wc : BitVec 8)
    (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 141 → memRead8 mem a = eth10btNWord a)
    (hq : q.getLsbD 0 = !(x.getLsbD 0))
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x1C#8, regs := ⟨q, x, y, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2,
        port_uio_out := p, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    fwRun mem 6 s =
      { s with
        pc := 0x22#8
        regs := ⟨y ^^^ 0xFF#8, y, y, 0xFF#8⟩
        port_uio_out := q
        flag_z := ((y ^^^ 0xFF#8) == 0#8)
        crc_state := p1Step c 0xEDB88320#32 0x1F#5 true (x.getLsbD 0) } ∧
    fwUioLine mem 6 s = manchesterBitBar (x.getLsbD 0) := by
  have w1C := hcode 0x1C#8 (by decide)
  simp [eth10btNWord, -memRead8] at w1C
  have w1D : memRead8 mem 0x1D#8 = 0xA413#16 := hcode _ (by decide)
  have w1E : memRead8 mem 0x1E#8 = 0x2600#16 := hcode _ (by decide)
  have w1F : memRead8 mem 0x1F#8 = 0xA300#16 := hcode _ (by decide)
  have w20 : memRead8 mem 0x20#8 = 0x2200#16 := hcode _ (by decide)
  have w21 : memRead8 mem 0x21#8 = 0x7300#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1; have c1 := h1; simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1; rw [w1C] at c1; simp_fwn at c1
  have firstLevel : s1.port_uio_out.getLsbD 0 = x.getLsbD 0 := by
    exact congrArg (fun st : CoreState => st.port_uio_out.getLsbD 0) c1.symm -- proof-obligation: td-minus-polarity
  generalize h2 : fwStep mem s1 = s2; have c2 := h2; simp only [fwStep, asyncIdealStep] at c2; rw [← c1, w1D] at c2; simp_fwn at c2
  generalize h3 : fwStep mem s2 = s3; have c3 := h3; simp only [fwStep, asyncIdealStep] at c3; rw [← c2, w1E] at c3; simp_fwn at c3
  generalize h4 : fwStep mem s3 = s4; have c4 := h4; simp only [fwStep, asyncIdealStep] at c4; rw [← c3, w1F] at c4; simp_fwn at c4
  generalize h5 : fwStep mem s4 = s5; have c5 := h5; simp only [fwStep, asyncIdealStep] at c5; rw [← c4, w20] at c5; simp_fwn at c5
  generalize h6 : fwStep mem s5 = s6; have c6 := h6; simp only [fwStep, asyncIdealStep] at c6; rw [← c5, w21] at c6; simp_fwn at c6
  refine ⟨?_, ?_⟩
  · rw [← c6]; subst hs; rfl
  · simp only [fwUioLine, fwRun, h1, h2, h3, h4, h5, h6,
      List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd,
      List.map_cons, List.map_nil]
    rw [firstLevel, ← c2, ← c3, ← c4, ← c5, ← c6, hq]
    rfl

/-- `octet_bit0` of `eth_10bt_n` (`0x22..0x4A`, 42 cycles): bits `0..6` of octet `u`. -/
theorem n_head7 (mem : Mem256)
    (u r2 : BitVec 8) (w : BitVec 16) (c : BitVec 32) (a p dir od pmh pml wc : BitVec 8)
    (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 141 → memRead8 mem a = eth10btNWord a)
    (hm : memRead8 mem a = w)
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x22#8, regs := ⟨u ^^^ 0xFF#8, u, r2, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2,
        port_uio_out := p, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    fwRun mem 42 s =
      { s with
        pc := if w.extractLsb' 8 8 = 0#8 then 0x4B#8 else 0x1C#8
        regs := ⟨(u ^^^ 0xFF#8) >>> 7, u >>> 7, w.extractLsb' 0 8, 0xFF#8⟩
        pm_addr_r := a + 1#8
        pm_lo := w.extractLsb' 0 8
        stall_rd := 0b10#2
        flag_z := (w.extractLsb' 8 8 == 0#8)
        flag_c := !(u.getLsbD 6)
        port_uio_out := (u ^^^ 0xFF#8) >>> 6
        crc_state := p1Steps c 0xEDB88320#32 0x1F#5 true
          [u.getLsbD 0, u.getLsbD 1, u.getLsbD 2, u.getLsbD 3,
           u.getLsbD 4, u.getLsbD 5, u.getLsbD 6] } ∧
    fwUioLine mem 42 s =
      manchesterBitBar (u.getLsbD 0) ++ manchesterBitBar (u.getLsbD 1) ++
      manchesterBitBar (u.getLsbD 2) ++ manchesterBitBar (u.getLsbD 3) ++
      manchesterBitBar (u.getLsbD 4) ++ manchesterBitBar (u.getLsbD 5) ++
      manchesterBitBar (u.getLsbD 6) := by
  have w22 : memRead8 mem 0x22#8 = 0xA700#16 := hcode _ (by decide)
  have w23 : memRead8 mem 0x23#8 = 0xA413#16 := hcode _ (by decide)
  have w24 : memRead8 mem 0x24#8 = 0x8400#16 := hcode _ (by decide)
  have w25 : memRead8 mem 0x25#8 = 0xA300#16 := hcode _ (by decide)
  have w26 : memRead8 mem 0x26#8 = 0x9A03#16 := hcode _ (by decide)
  have w27 : memRead8 mem 0x27#8 = 0xA700#16 := hcode _ (by decide)
  have w28 : memRead8 mem 0x28#8 = 0x8000#16 := hcode _ (by decide)
  have w29 : memRead8 mem 0x29#8 = 0xA413#16 := hcode _ (by decide)
  have w2A : memRead8 mem 0x2A#8 = 0xA300#16 := hcode _ (by decide)
  have w2B : memRead8 mem 0x2B#8 = 0x8400#16 := hcode _ (by decide)
  have w2C : memRead8 mem 0x2C#8 = 0x8000#16 := hcode _ (by decide)
  have w2D : memRead8 mem 0x2D#8 = 0xA700#16 := hcode _ (by decide)
  have w2E : memRead8 mem 0x2E#8 = 0xA413#16 := hcode _ (by decide)
  have w2F : memRead8 mem 0x2F#8 = 0x8400#16 := hcode _ (by decide)
  have w30 : memRead8 mem 0x30#8 = 0xA300#16 := hcode _ (by decide)
  have w31 : memRead8 mem 0x31#8 = 0x8000#16 := hcode _ (by decide)
  have w32 : memRead8 mem 0x32#8 = 0x5A00#16 := hcode _ (by decide)
  have w33 : memRead8 mem 0x33#8 = 0xA700#16 := hcode _ (by decide)
  have w34 : memRead8 mem 0x34#8 = 0xA413#16 := hcode _ (by decide)
  have w35 : memRead8 mem 0x35#8 = 0x8400#16 := hcode _ (by decide)
  have w36 : memRead8 mem 0x36#8 = 0xA300#16 := hcode _ (by decide)
  have w37 : memRead8 mem 0x37#8 = 0x8000#16 := hcode _ (by decide)
  have w38 : memRead8 mem 0x38#8 = 0x9A04#16 := hcode _ (by decide)
  have w39 : memRead8 mem 0x39#8 = 0xA700#16 := hcode _ (by decide)
  have w3A : memRead8 mem 0x3A#8 = 0xA413#16 := hcode _ (by decide)
  have w3B : memRead8 mem 0x3B#8 = 0x8400#16 := hcode _ (by decide)
  have w3C : memRead8 mem 0x3C#8 = 0xA300#16 := hcode _ (by decide)
  have w3D : memRead8 mem 0x3D#8 = 0x8000#16 := hcode _ (by decide)
  have w3E : memRead8 mem 0x3E#8 = 0x0000#16 := hcode _ (by decide)
  have w3F : memRead8 mem 0x3F#8 = 0xA700#16 := hcode _ (by decide)
  have w40 : memRead8 mem 0x40#8 = 0xA413#16 := hcode _ (by decide)
  have w41 : memRead8 mem 0x41#8 = 0x8400#16 := hcode _ (by decide)
  have w42 : memRead8 mem 0x42#8 = 0xA300#16 := hcode _ (by decide)
  have w43 : memRead8 mem 0x43#8 = 0x8000#16 := hcode _ (by decide)
  have w44 : memRead8 mem 0x44#8 = 0x0000#16 := hcode _ (by decide)
  have w45 : memRead8 mem 0x45#8 = 0xA700#16 := hcode _ (by decide)
  have w46 : memRead8 mem 0x46#8 = 0xA413#16 := hcode _ (by decide)
  have w47 : memRead8 mem 0x47#8 = 0x8400#16 := hcode _ (by decide)
  have w48 : memRead8 mem 0x48#8 = 0xA300#16 := hcode _ (by decide)
  have w49 : memRead8 mem 0x49#8 = 0x8000#16 := hcode _ (by decide)
  have w4A : memRead8 mem 0x4A#8 = 0xE01C#16 := hcode _ (by decide)
  have hmw : memRead8 mem a = w := hm
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1; have c1 := h1; simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1; rw [w22] at c1; simp_fwn at c1
  generalize h2 : fwStep mem s1 = s2; have c2 := h2; simp only [fwStep, asyncIdealStep] at c2; rw [← c1, w23] at c2; simp_fwn at c2
  generalize h3 : fwStep mem s2 = s3; have c3 := h3; simp only [fwStep, asyncIdealStep] at c3; rw [← c2, w24] at c3; simp_fwn at c3
  generalize h4 : fwStep mem s3 = s4; have c4 := h4; simp only [fwStep, asyncIdealStep] at c4; rw [← c3, w25] at c4; simp_fwn at c4
  generalize h5 : fwStep mem s4 = s5; have c5 := h5; simp only [fwStep, asyncIdealStep] at c5; rw [← c4, w26] at c5; simp_fwn at c5
  generalize h6 : fwStep mem s5 = s6; have c6 := h6; simp only [fwStep, asyncIdealStep] at c6; rw [← c5, hmw] at c6; simp_fwn at c6
  generalize h7 : fwStep mem s6 = s7; have c7 := h7; simp only [fwStep, asyncIdealStep] at c7; rw [← c6, w27] at c7; simp_fwn at c7
  generalize h8 : fwStep mem s7 = s8; have c8 := h8; simp only [fwStep, asyncIdealStep] at c8; rw [← c7, w28] at c8; simp_fwn at c8
  generalize h9 : fwStep mem s8 = s9; have c9 := h9; simp only [fwStep, asyncIdealStep] at c9; rw [← c8, w29] at c9; simp_fwn at c9
  generalize h10 : fwStep mem s9 = s10; have c10 := h10; simp only [fwStep, asyncIdealStep] at c10; rw [← c9, w2A] at c10; simp_fwn at c10
  generalize h11 : fwStep mem s10 = s11; have c11 := h11; simp only [fwStep, asyncIdealStep] at c11; rw [← c10, w2B] at c11; simp_fwn at c11
  generalize h12 : fwStep mem s11 = s12; have c12 := h12; simp only [fwStep, asyncIdealStep] at c12; rw [← c11, w2C] at c12; simp_fwn at c12
  generalize h13 : fwStep mem s12 = s13; have c13 := h13; simp only [fwStep, asyncIdealStep] at c13; rw [← c12, w2D] at c13; simp_fwn at c13
  generalize h14 : fwStep mem s13 = s14; have c14 := h14; simp only [fwStep, asyncIdealStep] at c14; rw [← c13, w2E] at c14; simp_fwn at c14
  generalize h15 : fwStep mem s14 = s15; have c15 := h15; simp only [fwStep, asyncIdealStep] at c15; rw [← c14, w2F] at c15; simp_fwn at c15
  generalize h16 : fwStep mem s15 = s16; have c16 := h16; simp only [fwStep, asyncIdealStep] at c16; rw [← c15, w30] at c16; simp_fwn at c16
  generalize h17 : fwStep mem s16 = s17; have c17 := h17; simp only [fwStep, asyncIdealStep] at c17; rw [← c16, w31] at c17; simp_fwn at c17
  generalize h18 : fwStep mem s17 = s18; have c18 := h18; simp only [fwStep, asyncIdealStep] at c18; rw [← c17, w32] at c18; simp_fwn at c18
  generalize h19 : fwStep mem s18 = s19; have c19 := h19; simp only [fwStep, asyncIdealStep] at c19; rw [← c18, w33] at c19; simp_fwn at c19
  generalize h20 : fwStep mem s19 = s20; have c20 := h20; simp only [fwStep, asyncIdealStep] at c20; rw [← c19, w34] at c20; simp_fwn at c20
  generalize h21 : fwStep mem s20 = s21; have c21 := h21; simp only [fwStep, asyncIdealStep] at c21; rw [← c20, w35] at c21; simp_fwn at c21
  generalize h22 : fwStep mem s21 = s22; have c22 := h22; simp only [fwStep, asyncIdealStep] at c22; rw [← c21, w36] at c22; simp_fwn at c22
  generalize h23 : fwStep mem s22 = s23; have c23 := h23; simp only [fwStep, asyncIdealStep] at c23; rw [← c22, w37] at c23; simp_fwn at c23
  generalize h24 : fwStep mem s23 = s24; have c24 := h24; simp only [fwStep, asyncIdealStep] at c24; rw [← c23, w38] at c24; simp_fwn at c24
  generalize h25 : fwStep mem s24 = s25; have c25 := h25; simp only [fwStep, asyncIdealStep] at c25; rw [← c24, w39] at c25; simp_fwn at c25
  generalize h26 : fwStep mem s25 = s26; have c26 := h26; simp only [fwStep, asyncIdealStep] at c26; rw [← c25, w3A] at c26; simp_fwn at c26
  generalize h27 : fwStep mem s26 = s27; have c27 := h27; simp only [fwStep, asyncIdealStep] at c27; rw [← c26, w3B] at c27; simp_fwn at c27
  generalize h28 : fwStep mem s27 = s28; have c28 := h28; simp only [fwStep, asyncIdealStep] at c28; rw [← c27, w3C] at c28; simp_fwn at c28
  generalize h29 : fwStep mem s28 = s29; have c29 := h29; simp only [fwStep, asyncIdealStep] at c29; rw [← c28, w3D] at c29; simp_fwn at c29
  generalize h30 : fwStep mem s29 = s30; have c30 := h30; simp only [fwStep, asyncIdealStep] at c30; rw [← c29, w3E] at c30; simp_fwn at c30
  generalize h31 : fwStep mem s30 = s31; have c31 := h31; simp only [fwStep, asyncIdealStep] at c31; rw [← c30, w3F] at c31; simp_fwn at c31
  generalize h32 : fwStep mem s31 = s32; have c32 := h32; simp only [fwStep, asyncIdealStep] at c32; rw [← c31, w40] at c32; simp_fwn at c32
  generalize h33 : fwStep mem s32 = s33; have c33 := h33; simp only [fwStep, asyncIdealStep] at c33; rw [← c32, w41] at c33; simp_fwn at c33
  generalize h34 : fwStep mem s33 = s34; have c34 := h34; simp only [fwStep, asyncIdealStep] at c34; rw [← c33, w42] at c34; simp_fwn at c34
  generalize h35 : fwStep mem s34 = s35; have c35 := h35; simp only [fwStep, asyncIdealStep] at c35; rw [← c34, w43] at c35; simp_fwn at c35
  generalize h36 : fwStep mem s35 = s36; have c36 := h36; simp only [fwStep, asyncIdealStep] at c36; rw [← c35, w44] at c36; simp_fwn at c36
  generalize h37 : fwStep mem s36 = s37; have c37 := h37; simp only [fwStep, asyncIdealStep] at c37; rw [← c36, w45] at c37; simp_fwn at c37
  generalize h38 : fwStep mem s37 = s38; have c38 := h38; simp only [fwStep, asyncIdealStep] at c38; rw [← c37, w46] at c38; simp_fwn at c38
  generalize h39 : fwStep mem s38 = s39; have c39 := h39; simp only [fwStep, asyncIdealStep] at c39; rw [← c38, w47] at c39; simp_fwn at c39
  generalize h40 : fwStep mem s39 = s40; have c40 := h40; simp only [fwStep, asyncIdealStep] at c40; rw [← c39, w48] at c40; simp_fwn at c40
  generalize h41 : fwStep mem s40 = s41; have c41 := h41; simp only [fwStep, asyncIdealStep] at c41; rw [← c40, w49] at c41; simp_fwn at c41
  generalize h42 : fwStep mem s41 = s42; have c42 := h42; simp only [fwStep, asyncIdealStep] at c42; rw [← c41, w4A] at c42; simp_fwn at c42
  refine ⟨?_, ?_⟩
  · rw [← c42]; subst hs
    by_cases hz : w.extractLsb' 8 8 = 0#8 <;> simp [hz, p1Steps, ff8_eq_allOnes, coreResetState]
  · simp only [fwUioLine, fwRun, h1, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11, h12, h13, h14,
      h15, h16, h17, h18, h19, h20, h21, h22, h23, h24, h25, h26, h27, h28, h29, h30, h31, h32,
      h33, h34, h35, h36, h37, h38, h39, h40, h41, h42,
      List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd,
      List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3, ← c4, ← c5, ← c6, ← c7, ← c8, ← c9, ← c10, ← c11, ← c12,
        ← c13, ← c14, ← c15, ← c16, ← c17, ← c18, ← c19, ← c20, ← c21, ← c22, ← c23, ← c24,
        ← c25, ← c26, ← c27, ← c28, ← c29, ← c30, ← c31, ← c32, ← c33, ← c34, ← c35, ← c36,
        ← c37, ← c38, ← c39, ← c40, ← c41, ← c42]
    simp [manchesterBitBar, ff8_eq_allOnes]

/-- `0x4B..0x4D` of `eth_10bt_n`, 3 cycles: first half-bit of bit 7 of the last payload octet
    and hardware-inverted `CRC_NEXT` readout (`crc_inv = true`) of FCS byte 0 into `R1`. -/
theorem n_fcs_head (mem : Mem256)
    (x q r2 : BitVec 8) (c : BitVec 32) (a p dir od pmh pml wc : BitVec 8)
    (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 141 → memRead8 mem a = eth10btNWord a)
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x4B#8, regs := ⟨q, x, r2, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2,
        port_uio_out := p, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    let c' := p1Step c 0xEDB88320#32 0x1F#5 true (x.getLsbD 0)
    fwRun mem 3 s =
      { s with
        pc := 0x4E#8
        regs := ⟨q, (getByte32 c' 0#2 &&& 0xFF#8) ^^^ 0xFF#8, r2, 0xFF#8⟩
        port_uio_out := x
        crc_state := c'
        crc_ptr := 1#2 } ∧
    fwUioLine mem 3 s = [x.getLsbD 0, x.getLsbD 0, x.getLsbD 0] := by
  have w4B : memRead8 mem 0x4B#8 = 0xA700#16 := hcode _ (by decide)
  have w4C : memRead8 mem 0x4C#8 = 0xA413#16 := hcode _ (by decide)
  have w4D : memRead8 mem 0x4D#8 = 0x9615#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1; have c1 := h1; simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1; rw [w4B] at c1; simp_fwn at c1
  generalize h2 : fwStep mem s1 = s2; have c2 := h2; simp only [fwStep, asyncIdealStep] at c2; rw [← c1, w4C] at c2; simp_fwn at c2
  generalize h3 : fwStep mem s2 = s3; have c3 := h3; simp only [fwStep, asyncIdealStep] at c3; rw [← c2, w4D] at c3; simp_fwn at c3
  have hxor_and : ∀ b : BitVec 8, (b ^^^ 0xFF#8) &&& 0xFF#8 = (b &&& 0xFF#8) ^^^ 0xFF#8 := by
    intro b; apply BitVec.eq_of_getLsbD_eq; intro i hi
    simp only [BitVec.getLsbD_and, BitVec.getLsbD_xor]
    cases b.getLsbD i <;> cases (0xFF#8 : BitVec 8).getLsbD i <;> rfl
  refine ⟨?_, ?_⟩
  · rw [← c3]; subst hs; simp [getByte32, hxor_and, coreResetState]
  · simp only [fwUioLine, fwRun, h1, h2, h3,
      List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd,
      List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3]

/-- First half of `eth_10bt_n`'s `fcs_loop` (`0x4E..0x65`, 24 cycles). -/
theorem n_fcs_loop_lo (mem : Mem256)
    (q f r2 wc a p dir od pmh pml : BitVec 8) (c : BitVec 32) (pt srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 141 → memRead8 mem a = eth10btNWord a)
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x4E#8, regs := ⟨q, f, r2, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := pt,
        port_uio_out := p, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    let r2' := add8Res r2 0xFF#8
    fwRun mem 24 s =
      { s with
        pc := 0x66#8
        regs := ⟨(f ^^^ 0xFF#8) >>> 3, f >>> 4, r2', 0xFF#8⟩
        port_uio_out := f >>> 3
        flag_z := (add8Res 4#8 r2' == 0#8)
        flag_c := f.getLsbD 3 } ∧
    fwUioLine mem 24 s =
      [q.getLsbD 0, q.getLsbD 0, q.getLsbD 0,
       f.getLsbD 0, f.getLsbD 0, f.getLsbD 0, !(f.getLsbD 0), !(f.getLsbD 0), !(f.getLsbD 0),
       f.getLsbD 1, f.getLsbD 1, f.getLsbD 1, !(f.getLsbD 1), !(f.getLsbD 1), !(f.getLsbD 1),
       f.getLsbD 2, f.getLsbD 2, f.getLsbD 2, !(f.getLsbD 2), !(f.getLsbD 2), !(f.getLsbD 2),
       f.getLsbD 3, f.getLsbD 3, f.getLsbD 3] := by
  have w4E : memRead8 mem 0x4E#8 = 0xA300#16 := hcode _ (by decide)
  have w4F : memRead8 mem 0x4F#8 = 0x2100#16 := hcode _ (by decide)
  have w50 : memRead8 mem 0x50#8 = 0x7300#16 := hcode _ (by decide)
  have w51 : memRead8 mem 0x51#8 = 0xA700#16 := hcode _ (by decide)
  have w52 : memRead8 mem 0x52#8 = 0x8400#16 := hcode _ (by decide)
  have w53 : memRead8 mem 0x53#8 = 0x3B00#16 := hcode _ (by decide)
  have w54 : memRead8 mem 0x54#8 = 0xA300#16 := hcode _ (by decide)
  have w55 : memRead8 mem 0x55#8 = 0x8000#16 := hcode _ (by decide)
  have w56 : memRead8 mem 0x56#8 = 0x1C04#16 := hcode _ (by decide)
  have w57 : memRead8 mem 0x57#8 = 0xA700#16 := hcode _ (by decide)
  have w58 : memRead8 mem 0x58#8 = 0x8400#16 := hcode _ (by decide)
  have w59 : memRead8 mem 0x59#8 = 0x3E00#16 := hcode _ (by decide)
  have w5A : memRead8 mem 0x5A#8 = 0xA300#16 := hcode _ (by decide)
  have w5B : memRead8 mem 0x5B#8 = 0x8000#16 := hcode _ (by decide)
  have w5C : memRead8 mem 0x5C#8 = 0x1CFF#16 := hcode _ (by decide)
  have w5D : memRead8 mem 0x5D#8 = 0xA700#16 := hcode _ (by decide)
  have w5E : memRead8 mem 0x5E#8 = 0x8400#16 := hcode _ (by decide)
  have w5F : memRead8 mem 0x5F#8 = 0x0000#16 := hcode _ (by decide)
  have w60 : memRead8 mem 0x60#8 = 0xA300#16 := hcode _ (by decide)
  have w61 : memRead8 mem 0x61#8 = 0x8000#16 := hcode _ (by decide)
  have w62 : memRead8 mem 0x62#8 = 0x0000#16 := hcode _ (by decide)
  have w63 : memRead8 mem 0x63#8 = 0xA700#16 := hcode _ (by decide)
  have w64 : memRead8 mem 0x64#8 = 0x8400#16 := hcode _ (by decide)
  have w65 : memRead8 mem 0x65#8 = 0x0000#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1; have c1 := h1; simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1; rw [w4E] at c1; simp_fwn at c1
  generalize h2 : fwStep mem s1 = s2; have c2 := h2; simp only [fwStep, asyncIdealStep] at c2; rw [← c1, w4F] at c2; simp_fwn at c2
  generalize h3 : fwStep mem s2 = s3; have c3 := h3; simp only [fwStep, asyncIdealStep] at c3; rw [← c2, w50] at c3; simp_fwn at c3
  generalize h4 : fwStep mem s3 = s4; have c4 := h4; simp only [fwStep, asyncIdealStep] at c4; rw [← c3, w51] at c4; simp_fwn at c4
  generalize h5 : fwStep mem s4 = s5; have c5 := h5; simp only [fwStep, asyncIdealStep] at c5; rw [← c4, w52] at c5; simp_fwn at c5
  generalize h6 : fwStep mem s5 = s6; have c6 := h6; simp only [fwStep, asyncIdealStep] at c6; rw [← c5, w53] at c6; simp_fwn at c6
  generalize h7 : fwStep mem s6 = s7; have c7 := h7; simp only [fwStep, asyncIdealStep] at c7; rw [← c6, w54] at c7; simp_fwn at c7
  generalize h8 : fwStep mem s7 = s8; have c8 := h8; simp only [fwStep, asyncIdealStep] at c8; rw [← c7, w55] at c8; simp_fwn at c8
  generalize h9 : fwStep mem s8 = s9; have c9 := h9; simp only [fwStep, asyncIdealStep] at c9; rw [← c8, w56] at c9; simp_fwn at c9
  generalize h10 : fwStep mem s9 = s10; have c10 := h10; simp only [fwStep, asyncIdealStep] at c10; rw [← c9, w57] at c10; simp_fwn at c10
  generalize h11 : fwStep mem s10 = s11; have c11 := h11; simp only [fwStep, asyncIdealStep] at c11; rw [← c10, w58] at c11; simp_fwn at c11
  generalize h12 : fwStep mem s11 = s12; have c12 := h12; simp only [fwStep, asyncIdealStep] at c12; rw [← c11, w59] at c12; simp_fwn at c12
  generalize h13 : fwStep mem s12 = s13; have c13 := h13; simp only [fwStep, asyncIdealStep] at c13; rw [← c12, w5A] at c13; simp_fwn at c13
  generalize h14 : fwStep mem s13 = s14; have c14 := h14; simp only [fwStep, asyncIdealStep] at c14; rw [← c13, w5B] at c14; simp_fwn at c14
  generalize h15 : fwStep mem s14 = s15; have c15 := h15; simp only [fwStep, asyncIdealStep] at c15; rw [← c14, w5C] at c15; simp_fwn at c15
  generalize h16 : fwStep mem s15 = s16; have c16 := h16; simp only [fwStep, asyncIdealStep] at c16; rw [← c15, w5D] at c16; simp_fwn at c16
  generalize h17 : fwStep mem s16 = s17; have c17 := h17; simp only [fwStep, asyncIdealStep] at c17; rw [← c16, w5E] at c17; simp_fwn at c17
  generalize h18 : fwStep mem s17 = s18; have c18 := h18; simp only [fwStep, asyncIdealStep] at c18; rw [← c17, w5F] at c18; simp_fwn at c18
  generalize h19 : fwStep mem s18 = s19; have c19 := h19; simp only [fwStep, asyncIdealStep] at c19; rw [← c18, w60] at c19; simp_fwn at c19
  generalize h20 : fwStep mem s19 = s20; have c20 := h20; simp only [fwStep, asyncIdealStep] at c20; rw [← c19, w61] at c20; simp_fwn at c20
  generalize h21 : fwStep mem s20 = s21; have c21 := h21; simp only [fwStep, asyncIdealStep] at c21; rw [← c20, w62] at c21; simp_fwn at c21
  generalize h22 : fwStep mem s21 = s22; have c22 := h22; simp only [fwStep, asyncIdealStep] at c22; rw [← c21, w63] at c22; simp_fwn at c22
  generalize h23 : fwStep mem s22 = s23; have c23 := h23; simp only [fwStep, asyncIdealStep] at c23; rw [← c22, w64] at c23; simp_fwn at c23
  generalize h24 : fwStep mem s23 = s24; have c24 := h24; simp only [fwStep, asyncIdealStep] at c24; rw [← c23, w65] at c24; simp_fwn at c24
  refine ⟨?_, ?_⟩
  · rw [← c24]; subst hs; simp [add8Res, coreResetState]
  · simp only [fwUioLine, fwRun, h1, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11, h12, h13, h14,
      h15, h16, h17, h18, h19, h20, h21, h22, h23, h24,
      List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd,
      List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3, ← c4, ← c5, ← c6, ← c7, ← c8, ← c9, ← c10, ← c11, ← c12,
        ← c13, ← c14, ← c15, ← c16, ← c17, ← c18, ← c19, ← c20, ← c21, ← c22, ← c23, ← c24]
    simp [ff8_eq_allOnes]

/-- Second half of `eth_10bt_n`'s `fcs_loop` (`0x66..0x7D`, 24 cycles). -/
theorem n_fcs_loop_hi (mem : Mem256)
    (f r2' wc a p dir od pmh pml : BitVec 8) (c : BitVec 32) (pt srd : BitVec 2) (fz' fc' : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 141 → memRead8 mem a = eth10btNWord a)
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x66#8,
        regs := ⟨(f ^^^ 0xFF#8) >>> 3, f >>> 4, r2', 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := pt,
        port_uio_out := p, flag_z := fz', flag_c := fc',
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    fwRun mem 24 s =
      { s with
        pc := if !fz' then 0x4E#8 else 0x7E#8
        regs := ⟨(f ^^^ 0xFF#8) >>> 7, (getByte32 c pt &&& 0xFF#8) ^^^ 0xFF#8, r2', 0xFF#8⟩
        port_uio_out := f >>> 7
        flag_c := !(f.getLsbD 6)
        crc_ptr := pt + 1#2 } ∧
    fwUioLine mem 24 s =
      [!(f.getLsbD 3), !(f.getLsbD 3), !(f.getLsbD 3),
       f.getLsbD 4, f.getLsbD 4, f.getLsbD 4, !(f.getLsbD 4), !(f.getLsbD 4), !(f.getLsbD 4),
       f.getLsbD 5, f.getLsbD 5, f.getLsbD 5, !(f.getLsbD 5), !(f.getLsbD 5), !(f.getLsbD 5),
       f.getLsbD 6, f.getLsbD 6, f.getLsbD 6, !(f.getLsbD 6), !(f.getLsbD 6), !(f.getLsbD 6),
       f.getLsbD 7, f.getLsbD 7, f.getLsbD 7] := by
  have w66 : memRead8 mem 0x66#8 = 0xA300#16 := hcode _ (by decide)
  have w67 : memRead8 mem 0x67#8 = 0x8000#16 := hcode _ (by decide)
  have w68 : memRead8 mem 0x68#8 = 0x0000#16 := hcode _ (by decide)
  have w69 : memRead8 mem 0x69#8 = 0xA700#16 := hcode _ (by decide)
  have w6A : memRead8 mem 0x6A#8 = 0x8400#16 := hcode _ (by decide)
  have w6B : memRead8 mem 0x6B#8 = 0x0000#16 := hcode _ (by decide)
  have w6C : memRead8 mem 0x6C#8 = 0xA300#16 := hcode _ (by decide)
  have w6D : memRead8 mem 0x6D#8 = 0x8000#16 := hcode _ (by decide)
  have w6E : memRead8 mem 0x6E#8 = 0x0000#16 := hcode _ (by decide)
  have w6F : memRead8 mem 0x6F#8 = 0xA700#16 := hcode _ (by decide)
  have w70 : memRead8 mem 0x70#8 = 0x8400#16 := hcode _ (by decide)
  have w71 : memRead8 mem 0x71#8 = 0x0000#16 := hcode _ (by decide)
  have w72 : memRead8 mem 0x72#8 = 0xA300#16 := hcode _ (by decide)
  have w73 : memRead8 mem 0x73#8 = 0x8000#16 := hcode _ (by decide)
  have w74 : memRead8 mem 0x74#8 = 0x0000#16 := hcode _ (by decide)
  have w75 : memRead8 mem 0x75#8 = 0xA700#16 := hcode _ (by decide)
  have w76 : memRead8 mem 0x76#8 = 0x8400#16 := hcode _ (by decide)
  have w77 : memRead8 mem 0x77#8 = 0x0000#16 := hcode _ (by decide)
  have w78 : memRead8 mem 0x78#8 = 0xA300#16 := hcode _ (by decide)
  have w79 : memRead8 mem 0x79#8 = 0x8000#16 := hcode _ (by decide)
  have w7A : memRead8 mem 0x7A#8 = 0x0000#16 := hcode _ (by decide)
  have w7B : memRead8 mem 0x7B#8 = 0xA700#16 := hcode _ (by decide)
  have w7C : memRead8 mem 0x7C#8 = 0x9615#16 := hcode _ (by decide)
  have w7D : memRead8 mem 0x7D#8 = 0xE04E#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1; have c1 := h1; simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1; rw [w66] at c1; simp_fwn at c1
  generalize h2 : fwStep mem s1 = s2; have c2 := h2; simp only [fwStep, asyncIdealStep] at c2; rw [← c1, w67] at c2; simp_fwn at c2
  generalize h3 : fwStep mem s2 = s3; have c3 := h3; simp only [fwStep, asyncIdealStep] at c3; rw [← c2, w68] at c3; simp_fwn at c3
  generalize h4 : fwStep mem s3 = s4; have c4 := h4; simp only [fwStep, asyncIdealStep] at c4; rw [← c3, w69] at c4; simp_fwn at c4
  generalize h5 : fwStep mem s4 = s5; have c5 := h5; simp only [fwStep, asyncIdealStep] at c5; rw [← c4, w6A] at c5; simp_fwn at c5
  generalize h6 : fwStep mem s5 = s6; have c6 := h6; simp only [fwStep, asyncIdealStep] at c6; rw [← c5, w6B] at c6; simp_fwn at c6
  generalize h7 : fwStep mem s6 = s7; have c7 := h7; simp only [fwStep, asyncIdealStep] at c7; rw [← c6, w6C] at c7; simp_fwn at c7
  generalize h8 : fwStep mem s7 = s8; have c8 := h8; simp only [fwStep, asyncIdealStep] at c8; rw [← c7, w6D] at c8; simp_fwn at c8
  generalize h9 : fwStep mem s8 = s9; have c9 := h9; simp only [fwStep, asyncIdealStep] at c9; rw [← c8, w6E] at c9; simp_fwn at c9
  generalize h10 : fwStep mem s9 = s10; have c10 := h10; simp only [fwStep, asyncIdealStep] at c10; rw [← c9, w6F] at c10; simp_fwn at c10
  generalize h11 : fwStep mem s10 = s11; have c11 := h11; simp only [fwStep, asyncIdealStep] at c11; rw [← c10, w70] at c11; simp_fwn at c11
  generalize h12 : fwStep mem s11 = s12; have c12 := h12; simp only [fwStep, asyncIdealStep] at c12; rw [← c11, w71] at c12; simp_fwn at c12
  generalize h13 : fwStep mem s12 = s13; have c13 := h13; simp only [fwStep, asyncIdealStep] at c13; rw [← c12, w72] at c13; simp_fwn at c13
  generalize h14 : fwStep mem s13 = s14; have c14 := h14; simp only [fwStep, asyncIdealStep] at c14; rw [← c13, w73] at c14; simp_fwn at c14
  generalize h15 : fwStep mem s14 = s15; have c15 := h15; simp only [fwStep, asyncIdealStep] at c15; rw [← c14, w74] at c15; simp_fwn at c15
  generalize h16 : fwStep mem s15 = s16; have c16 := h16; simp only [fwStep, asyncIdealStep] at c16; rw [← c15, w75] at c16; simp_fwn at c16
  generalize h17 : fwStep mem s16 = s17; have c17 := h17; simp only [fwStep, asyncIdealStep] at c17; rw [← c16, w76] at c17; simp_fwn at c17
  generalize h18 : fwStep mem s17 = s18; have c18 := h18; simp only [fwStep, asyncIdealStep] at c18; rw [← c17, w77] at c18; simp_fwn at c18
  generalize h19 : fwStep mem s18 = s19; have c19 := h19; simp only [fwStep, asyncIdealStep] at c19; rw [← c18, w78] at c19; simp_fwn at c19
  generalize h20 : fwStep mem s19 = s20; have c20 := h20; simp only [fwStep, asyncIdealStep] at c20; rw [← c19, w79] at c20; simp_fwn at c20
  generalize h21 : fwStep mem s20 = s21; have c21 := h21; simp only [fwStep, asyncIdealStep] at c21; rw [← c20, w7A] at c21; simp_fwn at c21
  generalize h22 : fwStep mem s21 = s22; have c22 := h22; simp only [fwStep, asyncIdealStep] at c22; rw [← c21, w7B] at c22; simp_fwn at c22
  generalize h23 : fwStep mem s22 = s23; have c23 := h23; simp only [fwStep, asyncIdealStep] at c23; rw [← c22, w7C] at c23; simp_fwn at c23
  generalize h24 : fwStep mem s23 = s24; have c24 := h24; simp only [fwStep, asyncIdealStep] at c24; rw [← c23, w7D] at c24; simp_fwn at c24
  have hxor_and : ∀ b : BitVec 8, (b ^^^ 0xFF#8) &&& 0xFF#8 = (b &&& 0xFF#8) ^^^ 0xFF#8 := by
    intro b; apply BitVec.eq_of_getLsbD_eq; intro i hi
    simp only [BitVec.getLsbD_and, BitVec.getLsbD_xor]
    cases b.getLsbD i <;> cases (0xFF#8 : BitVec 8).getLsbD i <;> rfl
  refine ⟨?_, ?_⟩
  · rw [← c24]; subst hs; cases fz' <;> simp [getByte32, hxor_and, coreResetState]
  · simp only [fwUioLine, fwRun, h1, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11, h12, h13, h14,
      h15, h16, h17, h18, h19, h20, h21, h22, h23, h24,
      List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd,
      List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3, ← c4, ← c5, ← c6, ← c7, ← c8, ← c9, ← c10, ← c11, ← c12,
        ← c13, ← c14, ← c15, ← c16, ← c17, ← c18, ← c19, ← c20, ← c21, ← c22, ← c23, ← c24]
    simp [ff8_eq_allOnes]

/-- Complete 48-cycle `fcs_loop` iteration of `eth_10bt_n` (`0x4E..0x7D`). -/
theorem n_fcs_loop (mem : Mem256)
    (q f r2 wc a p dir od pmh pml : BitVec 8) (c : BitVec 32) (pt srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 141 → memRead8 mem a = eth10btNWord a)
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x4E#8, regs := ⟨q, f, r2, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := pt,
        port_uio_out := p, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    let r2' := add8Res r2 0xFF#8
    let fz' := (add8Res 4#8 r2' == 0#8)
    fwRun mem 48 s =
      { s with
        pc := if !fz' then 0x4E#8 else 0x7E#8
        regs := ⟨(f ^^^ 0xFF#8) >>> 7, (getByte32 c pt &&& 0xFF#8) ^^^ 0xFF#8, r2', 0xFF#8⟩
        port_uio_out := f >>> 7
        flag_z := fz'
        flag_c := !(f.getLsbD 6)
        crc_ptr := pt + 1#2 } ∧
    fwUioLine mem 48 s =
      [q.getLsbD 0, q.getLsbD 0, q.getLsbD 0] ++
      manchesterBitBar (f.getLsbD 0) ++ manchesterBitBar (f.getLsbD 1) ++
      manchesterBitBar (f.getLsbD 2) ++ manchesterBitBar (f.getLsbD 3) ++
      manchesterBitBar (f.getLsbD 4) ++ manchesterBitBar (f.getLsbD 5) ++
      manchesterBitBar (f.getLsbD 6) ++
      [f.getLsbD 7, f.getLsbD 7, f.getLsbD 7] := by
  have hlo := n_fcs_loop_lo mem q f r2 wc a p dir od pmh pml c pt srd fz fc hcode s hs
  have hhi := n_fcs_loop_hi mem f (add8Res r2 0xFF#8) wc a (f >>> 3) dir od pmh pml c pt srd
    (add8Res 4#8 (add8Res r2 0xFF#8) == 0#8) (f.getLsbD 3) hcode (fwRun mem 24 s)
    (by rw [hlo.1, hs])
  have hsplit : (48 : Nat) = 24 + 24 := rfl
  refine ⟨?_, ?_⟩
  · rw [hsplit, fwRun_add, hhi.1, hlo.1]
  · rw [hsplit, fwUioLine_add, hlo.2, hhi.2]
    simp [manchesterBitBar]

/-- `0x7E..0x80` of `eth_10bt_n`, 3 cycles: second half-bit of bit 7 of the 4th FCS byte. -/
theorem n_fcs_end (mem : Mem256)
    (q b r : BitVec 8) (c : BitVec 32) (pt : BitVec 2) (a p dir od pmh pml wc : BitVec 8)
    (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 141 → memRead8 mem a = eth10btNWord a)
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x7E#8, regs := ⟨q, b, r, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := pt,
        port_uio_out := p, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    fwRun mem 3 s =
      { s with pc := 0x81#8, regs := ⟨0#8, b, r, 0xFF#8⟩, port_uio_out := q } ∧
    fwUioLine mem 3 s = [q.getLsbD 0, q.getLsbD 0, q.getLsbD 0] := by
  have w7E : memRead8 mem 0x7E#8 = 0xA300#16 := hcode _ (by decide)
  have w7F : memRead8 mem 0x7F#8 = 0x1000#16 := hcode _ (by decide)
  have w80 : memRead8 mem 0x80#8 = 0x0000#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1; have c1 := h1; simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1; rw [w7E] at c1; simp_fwn at c1
  generalize h2 : fwStep mem s1 = s2; have c2 := h2; simp only [fwStep, asyncIdealStep] at c2; rw [← c1, w7F] at c2; simp_fwn at c2
  generalize h3 : fwStep mem s2 = s3; have c3 := h3; simp only [fwStep, asyncIdealStep] at c3; rw [← c2, w80] at c3; simp_fwn at c3
  refine ⟨?_, ?_⟩
  · rw [← c3]; subst hs; rfl
  · simp only [fwUioLine, fwRun, h1, h2, h3,
      List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd,
      List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3]

end

private theorem p1Steps_append_n (state poly : BitVec 32) (wm1 : BitVec 5) (refl : Bool) :
    ∀ (bs1 bs2 : List Bool),
      p1Steps state poly wm1 refl (bs1 ++ bs2) =
      p1Steps (p1Steps state poly wm1 refl bs1) poly wm1 refl bs2
  | [], _ => rfl
  | _ :: rest, bs2 => p1Steps_append_n _ poly wm1 refl rest bs2

private theorem bv8_shr7_lsb0_n (u : BitVec 8) : (u >>> 7).getLsbD 0 = u.getLsbD 7 := by
  simp

private theorem bv8_inv_shr7_lsb0_n (u : BitVec 8) :
    ((u ^^^ 0xFF#8) >>> 7).getLsbD 0 = !(u.getLsbD 7) := by
  simp [ff8_eq_allOnes]

private theorem p1_octet_head7_tail1_n (c : BitVec 32) (u : BitVec 8) :
    p1Step
      (p1Steps c 0xEDB88320#32 0x1F#5 true
        [u.getLsbD 0, u.getLsbD 1, u.getLsbD 2, u.getLsbD 3,
         u.getLsbD 4, u.getLsbD 5, u.getLsbD 6])
      0xEDB88320#32 0x1F#5 true ((u >>> 7).getLsbD 0) =
    p1Steps c 0xEDB88320#32 0x1F#5 true (byteBits true u) := by
  rw [bv8_shr7_lsb0_n]
  have hb : byteBits true u =
      [u.getLsbD 0, u.getLsbD 1, u.getLsbD 2, u.getLsbD 3,
       u.getLsbD 4, u.getLsbD 5, u.getLsbD 6] ++ [u.getLsbD 7] := rfl
  rw [hb, p1Steps_append_n]
  rfl

private theorem n_octet_step_bar (u : BitVec 8) :
    manchesterBitBar (u.getLsbD 0) ++ manchesterBitBar (u.getLsbD 1) ++
      manchesterBitBar (u.getLsbD 2) ++ manchesterBitBar (u.getLsbD 3) ++
      manchesterBitBar (u.getLsbD 4) ++ manchesterBitBar (u.getLsbD 5) ++
      manchesterBitBar (u.getLsbD 6) ++
      [u.getLsbD 7, u.getLsbD 7, u.getLsbD 7,
       !(u.getLsbD 7), !(u.getLsbD 7), !(u.getLsbD 7)] =
    manchesterBitsBar (byteBits true u) :=
  rfl

private theorem n_fcs_line_telescope (x0 : Bool) (u0 u1 u2 u3 : BitVec 8) :
    [x0, x0, x0] ++
      (([!x0, !x0, !x0] ++
        manchesterBitBar (u0.getLsbD 0) ++ manchesterBitBar (u0.getLsbD 1) ++
        manchesterBitBar (u0.getLsbD 2) ++ manchesterBitBar (u0.getLsbD 3) ++
        manchesterBitBar (u0.getLsbD 4) ++ manchesterBitBar (u0.getLsbD 5) ++
        manchesterBitBar (u0.getLsbD 6) ++
        [u0.getLsbD 7, u0.getLsbD 7, u0.getLsbD 7]) ++
      (([!(u0.getLsbD 7), !(u0.getLsbD 7), !(u0.getLsbD 7)] ++
        manchesterBitBar (u1.getLsbD 0) ++ manchesterBitBar (u1.getLsbD 1) ++
        manchesterBitBar (u1.getLsbD 2) ++ manchesterBitBar (u1.getLsbD 3) ++
        manchesterBitBar (u1.getLsbD 4) ++ manchesterBitBar (u1.getLsbD 5) ++
        manchesterBitBar (u1.getLsbD 6) ++
        [u1.getLsbD 7, u1.getLsbD 7, u1.getLsbD 7]) ++
      (([!(u1.getLsbD 7), !(u1.getLsbD 7), !(u1.getLsbD 7)] ++
        manchesterBitBar (u2.getLsbD 0) ++ manchesterBitBar (u2.getLsbD 1) ++
        manchesterBitBar (u2.getLsbD 2) ++ manchesterBitBar (u2.getLsbD 3) ++
        manchesterBitBar (u2.getLsbD 4) ++ manchesterBitBar (u2.getLsbD 5) ++
        manchesterBitBar (u2.getLsbD 6) ++
        [u2.getLsbD 7, u2.getLsbD 7, u2.getLsbD 7]) ++
      (([!(u2.getLsbD 7), !(u2.getLsbD 7), !(u2.getLsbD 7)] ++
        manchesterBitBar (u3.getLsbD 0) ++ manchesterBitBar (u3.getLsbD 1) ++
        manchesterBitBar (u3.getLsbD 2) ++ manchesterBitBar (u3.getLsbD 3) ++
        manchesterBitBar (u3.getLsbD 4) ++ manchesterBitBar (u3.getLsbD 5) ++
        manchesterBitBar (u3.getLsbD 6) ++
        [u3.getLsbD 7, u3.getLsbD 7, u3.getLsbD 7]) ++
       [!(u3.getLsbD 7), !(u3.getLsbD 7), !(u3.getLsbD 7)])))) =
    manchesterBitBar x0 ++ manchesterBitsBar (bytesBitsLsb [u0, u1, u2, u3]) := by
  have hx : [x0, x0, x0] ++ [!x0, !x0, !x0] = manchesterBitBar x0 := rfl
  have h0 := n_octet_step_bar u0
  have h1 := n_octet_step_bar u1
  have h2 := n_octet_step_bar u2
  have h3 := n_octet_step_bar u3
  simp only [bytesBitsLsb, manchesterBitsBar_append, List.append_nil]
  rw [← h0, ← h1, ← h2, ← h3, ← hx]
  simp only [List.append_assoc, List.cons_append, List.nil_append]

/-- `0x4B..0x80` of `eth_10bt_n`, 198 cycles: bit 7 of the last payload octet followed by all
    32 inverted-Manchester IEEE 802.3 FCS bits (`manchesterBitsBar (bytesBitsLsb (eth10btFcsBytes c'))`). -/
theorem n_fcs_all32 (mem : Mem256)
    (x q : BitVec 8) (c : BitVec 32) (a p dir od pmh pml wc : BitVec 8)
    (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 141 → memRead8 mem a = eth10btNWord a)
    (hq : q.getLsbD 0 = !(x.getLsbD 0))
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x4B#8, regs := ⟨q, x, 0#8, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2,
        port_uio_out := p, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    let c' := p1Step c 0xEDB88320#32 0x1F#5 true (x.getLsbD 0)
    (fwRun mem 198 s).pc = 0x81#8 ∧
    fwUioLine mem 198 s =
      manchesterBitBar (x.getLsbD 0) ++
      manchesterBitsBar (bytesBitsLsb (eth10btFcsBytes c')) := by
  let c' := p1Step c 0xEDB88320#32 0x1F#5 true (x.getLsbD 0)
  let f0 := (getByte32 c' 0#2 &&& 0xFF#8) ^^^ 0xFF#8
  let f1 := (getByte32 c' 1#2 &&& 0xFF#8) ^^^ 0xFF#8
  let f2 := (getByte32 c' 2#2 &&& 0xFF#8) ^^^ 0xFF#8
  let f3 := (getByte32 c' 3#2 &&& 0xFF#8) ^^^ 0xFF#8
  have hh := n_fcs_head mem x q 0#8 c a p dir od pmh pml wc srd fz fc hcode s hs
  let s3 := fwRun mem 3 s
  have hs3 : s3 =
      { coreResetState with
        fetch_valid := true, pc := 0x4E#8, regs := ⟨q, f0, 0#8, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c', crc_ptr := 1#2,
        port_uio_out := x, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd } := by
    show fwRun mem 3 s = _; rw [hh.1, hs]
  have hl1 := n_fcs_loop mem q f0 0#8 wc a x dir od pmh pml c' 1#2 srd fz fc hcode s3 hs3
  let s51 := fwRun mem 48 s3
  have hs51 : s51 =
      { coreResetState with
        fetch_valid := true, pc := 0x4E#8, regs := ⟨(f0 ^^^ 0xFF#8) >>> 7, f1, 0xFF#8, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c', crc_ptr := 2#2,
        port_uio_out := f0 >>> 7, flag_z := false, flag_c := !(f0.getLsbD 6),
        pm_hi := pmh, pm_lo := pml, stall_rd := srd } := by
    show fwRun mem 48 s3 = _; rw [hl1.1, hs3]; rfl
  have hl2 := n_fcs_loop mem ((f0 ^^^ 0xFF#8) >>> 7) f1 0xFF#8 wc a (f0 >>> 7) dir od pmh pml
    c' 2#2 srd false (!(f0.getLsbD 6)) hcode s51 hs51
  let s99 := fwRun mem 48 s51
  have hs99 : s99 =
      { coreResetState with
        fetch_valid := true, pc := 0x4E#8, regs := ⟨(f1 ^^^ 0xFF#8) >>> 7, f2, 0xFE#8, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c', crc_ptr := 3#2,
        port_uio_out := f1 >>> 7, flag_z := false, flag_c := !(f1.getLsbD 6),
        pm_hi := pmh, pm_lo := pml, stall_rd := srd } := by
    show fwRun mem 48 s51 = _; rw [hl2.1, hs51]; rfl
  have hl3 := n_fcs_loop mem ((f1 ^^^ 0xFF#8) >>> 7) f2 0xFE#8 wc a (f1 >>> 7) dir od pmh pml
    c' 3#2 srd false (!(f1.getLsbD 6)) hcode s99 hs99
  let s147 := fwRun mem 48 s99
  have hs147 : s147 =
      { coreResetState with
        fetch_valid := true, pc := 0x4E#8, regs := ⟨(f2 ^^^ 0xFF#8) >>> 7, f3, 0xFD#8, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c', crc_ptr := 0#2,
        port_uio_out := f2 >>> 7, flag_z := false, flag_c := !(f2.getLsbD 6),
        pm_hi := pmh, pm_lo := pml, stall_rd := srd } := by
    show fwRun mem 48 s99 = _; rw [hl3.1, hs99]; rfl
  have hl4 := n_fcs_loop mem ((f2 ^^^ 0xFF#8) >>> 7) f3 0xFD#8 wc a (f2 >>> 7) dir od pmh pml
    c' 0#2 srd false (!(f2.getLsbD 6)) hcode s147 hs147
  let s195 := fwRun mem 48 s147
  have hs195 : s195 =
      { coreResetState with
        fetch_valid := true, pc := 0x7E#8, regs := ⟨(f3 ^^^ 0xFF#8) >>> 7, f0, 0xFC#8, 0xFF#8⟩,
        uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
        crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
        crc_poly := 0xEDB88320#32, crc_state := c', crc_ptr := 1#2,
        port_uio_out := f3 >>> 7, flag_z := true, flag_c := !(f3.getLsbD 6),
        pm_hi := pmh, pm_lo := pml, stall_rd := srd } := by
    show fwRun mem 48 s147 = _; rw [hl4.1, hs147]; rfl
  have hend := n_fcs_end mem ((f3 ^^^ 0xFF#8) >>> 7) f0 0xFC#8 c' 1#2 a (f3 >>> 7) dir od
    pmh pml wc srd true (!(f3.getLsbD 6)) hcode s195 hs195
  have h198 : (198 : Nat) = 3 + (48 + (48 + (48 + (48 + 3)))) := rfl
  refine ⟨?_, ?_⟩
  · rw [h198, fwRun_add, fwRun_add, fwRun_add, fwRun_add, fwRun_add]
    exact congrArg CoreState.pc hend.1
  · rw [h198, fwUioLine_add, fwUioLine_add, fwUioLine_add, fwUioLine_add, fwUioLine_add]
    change fwUioLine mem 3 s ++ (fwUioLine mem 48 s3 ++ (fwUioLine mem 48 s51 ++
      (fwUioLine mem 48 s99 ++ (fwUioLine mem 48 s147 ++ fwUioLine mem 3 s195)))) = _
    rw [hh.2, hl1.2, hl2.2, hl3.2, hl4.2, hend.2]
    rw [hq, bv8_inv_shr7_lsb0_n f0, bv8_inv_shr7_lsb0_n f1, bv8_inv_shr7_lsb0_n f2, bv8_inv_shr7_lsb0_n f3]
    exact n_fcs_line_telescope (x.getLsbD 0) f0 f1 f2 f3

/-- Inductive payload-table walk for `eth_10bt_n` from `octet_bit0` (`0x22`) through `0x81`:
    for ANY payload table `table` (`a.toNat + table.length < 256`) of non-zero-high-byte words
    terminated by `0x0000` (`NOP`), `eth_10bt_n` emits `manchesterBitsBar` of the exact same
    payload + IEEE 802.3 CRC-32 FCS bit stream as `eth_10bt_p`! -/
theorem n_payload_loop (mem : Mem256)
    (hcode : ∀ a : BitVec 8, a.toNat < 141 → memRead8 mem a = eth10btNWord a) :
    ∀ (table : List (BitVec 16)) (u r2 a p dir od pmh pml wc : BitVec 8) (c : BitVec 32)
      (srd : BitVec 2) (fz fc : Bool) (s : CoreState),
      a.toNat + table.length < 256 →
      (∀ (i : Nat) (hi : i < table.length), memRead8 mem (a + BitVec.ofNat 8 i) = table[i]) →
      (∀ w ∈ table, w.extractLsb' 8 8 ≠ 0#8) →
      memRead8 mem (a + BitVec.ofNat 8 table.length) = 0x0000#16 →
      s =
        { coreResetState with
          fetch_valid := true, pc := 0x22#8, regs := ⟨u ^^^ 0xFF#8, u, r2, 0xFF#8⟩,
          uio_dir := dir, uio_od := od, wait_cnt := wc, pm_addr_r := a,
          crc_wm1 := 0x1F#5, crc_refl := true, crc_inv := true,
          crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2,
          port_uio_out := p, flag_z := fz, flag_c := fc,
          pm_hi := pmh, pm_lo := pml, stall_rd := srd } →
      let octets := u :: table.map (fun w => w.extractLsb' 0 8)
      let finalCrc := p1Steps c 0xEDB88320#32 0x1F#5 true (bytesBitsLsb octets)
      (fwRun mem (48 * (table.length + 5)) s).pc = 0x81#8 ∧
      fwUioLine mem (48 * (table.length + 5)) s =
        manchesterBitsBar (bytesBitsLsb (octets ++ eth10btFcsBytes finalCrc)) := by
  intro table
  induction table with
  | nil =>
    intro u r2 a p dir od pmh pml wc c srd fz fc s _ _ _ hterm hs
    have ha0 : a + BitVec.ofNat 8 0 = a := by simp
    simp only [List.length_nil] at hterm
    rw [ha0] at hterm
    have hh7 := n_head7 mem u r2 0x0000#16 c a p dir od pmh pml wc srd fz fc hcode hterm s hs
    have hhi0 : (0x0000#16 : BitVec 16).extractLsb' 8 8 = 0#8 := rfl
    have hlo0 : (0x0000#16 : BitVec 16).extractLsb' 0 8 = 0#8 := rfl
    have hq_u : ((u ^^^ 0xFF#8) >>> 7).getLsbD 0 = !((u >>> 7).getLsbD 0) := by
      rw [bv8_inv_shr7_lsb0_n, bv8_shr7_lsb0_n]
    have hfcs := n_fcs_all32 mem (u >>> 7) ((u ^^^ 0xFF#8) >>> 7)
      (p1Steps c 0xEDB88320#32 0x1F#5 true
        [u.getLsbD 0, u.getLsbD 1, u.getLsbD 2, u.getLsbD 3,
         u.getLsbD 4, u.getLsbD 5, u.getLsbD 6])
      (a + 1#8) ((u ^^^ 0xFF#8) >>> 6) dir od pmh 0#8 wc 0b10#2 true (!(u.getLsbD 6)) hcode
      hq_u (fwRun mem 42 s)
      (by rw [hh7.1, hs, hhi0, hlo0]; rfl)
    have h240 : 48 * (([] : List (BitVec 16)).length + 5) = 42 + 198 := rfl
    refine ⟨?_, ?_⟩
    · rw [h240, fwRun_add]; exact hfcs.1
    · rw [h240, fwUioLine_add, hh7.2, hfcs.2, p1_octet_head7_tail1_n, bv8_shr7_lsb0_n]
      simp [bytesBitsLsb, byteBits, manchesterBitsBar, List.append_assoc]
  | cons w rest ih =>
    intro u r2 a p dir od pmh pml wc c srd fz fc s hbound hmem hnz hterm hs
    have hw_mem : memRead8 mem a = w := by
      have h0 := hmem 0 (by simp)
      have ha0 : a + BitVec.ofNat 8 0 = a := by simp
      rw [ha0] at h0; exact h0
    have hw_nz : w.extractLsb' 8 8 ≠ 0#8 := hnz w (by simp)
    have hh7 := n_head7 mem u r2 w c a p dir od pmh pml wc srd fz fc hcode hw_mem s hs
    let y := w.extractLsb' 0 8
    let c7 := p1Steps c 0xEDB88320#32 0x1F#5 true
      [u.getLsbD 0, u.getLsbD 1, u.getLsbD 2, u.getLsbD 3,
       u.getLsbD 4, u.getLsbD 5, u.getLsbD 6]
    have hite : (if w.extractLsb' 8 8 = 0#8 then (0x4B#8 : BitVec 8) else 0x1C#8) = 0x1C#8 := by
      simp [hw_nz]
    have hq_u : ((u ^^^ 0xFF#8) >>> 7).getLsbD 0 = !((u >>> 7).getLsbD 0) := by
      rw [bv8_inv_shr7_lsb0_n, bv8_shr7_lsb0_n]
    have ht7 := n_tail7 mem (u >>> 7) ((u ^^^ 0xFF#8) >>> 7) y c7
      (a + 1#8) ((u ^^^ 0xFF#8) >>> 6) dir od pmh y wc 0b10#2 (w.extractLsb' 8 8 == 0#8)
      (!(u.getLsbD 6)) hcode hq_u (fwRun mem 42 s)
      (by rw [hh7.1, hs, hite])
    have ha1_bound : (a + 1#8).toNat + rest.length < 256 := by
      simp only [List.length_cons] at hbound
      have hlt : a.toNat + 1 < 256 := by omega
      have hto : (a + 1#8).toNat = a.toNat + 1 := by
        simp [BitVec.toNat_add, Nat.mod_eq_of_lt hlt]
      omega
    have hadd_shift : ∀ k : Nat, (a + 1#8) + BitVec.ofNat 8 k = a + BitVec.ofNat 8 (k + 1) := by
      intro k
      apply BitVec.eq_of_toNat_eq
      simp [BitVec.toNat_add, BitVec.toNat_ofNat]
      omega
    have hrest_mem : ∀ (i : Nat) (hi : i < rest.length),
        memRead8 mem ((a + 1#8) + BitVec.ofNat 8 i) = rest[i] := by
      intro i hi; rw [hadd_shift i]; exact hmem (i + 1) (by simp; omega)
    have hrest_nz : ∀ w' ∈ rest, w'.extractLsb' 8 8 ≠ 0#8 :=
      fun w' hw' => hnz w' (List.mem_cons_of_mem w hw')
    have hrest_term : memRead8 mem ((a + 1#8) + BitVec.ofNat 8 rest.length) = 0x0000#16 := by
      rw [hadd_shift rest.length]; exact hterm
    let cu := p1Steps c 0xEDB88320#32 0x1F#5 true (byteBits true u)
    have hrec := ih y y (a + 1#8) ((u ^^^ 0xFF#8) >>> 7) dir od pmh y wc cu 0b10#2
      ((y ^^^ 0xFF#8) == 0#8) (!(u.getLsbD 6)) (fwRun mem 6 (fwRun mem 42 s))
      ha1_bound hrest_mem hrest_nz hrest_term
      (by rw [ht7.1, hh7.1, hs, hite, p1_octet_head7_tail1_n])
    have hcyc : 48 * ((w :: rest).length + 5) = 42 + (6 + 48 * (rest.length + 5)) := by
      simp only [List.length_cons]; omega
    refine ⟨?_, ?_⟩
    · rw [hcyc, fwRun_add, fwRun_add]; exact hrec.1
    · rw [hcyc, fwUioLine_add, fwUioLine_add, hh7.2, ht7.2, hrec.2, bv8_shr7_lsb0_n]
      have hcrc_eq :
          p1Steps cu 0xEDB88320#32 0x1F#5 true (bytesBitsLsb (y :: rest.map (fun w => w.extractLsb' 0 8))) =
          p1Steps c 0xEDB88320#32 0x1F#5 true (bytesBitsLsb (u :: (w :: rest).map (fun w => w.extractLsb' 0 8))) := by
        dsimp only [cu, y]
        simp only [List.map_cons, bytesBitsLsb, p1Steps_append_n]
      rw [hcrc_eq]
      simp [y, List.map_cons, bytesBitsLsb, byteBits, manchesterBitsBar, List.append_assoc]

/-! ## Part C: Coupled Two-Engine Top-Level Execution, 16-Cycle Phase Alignment & Lockstep Bridge -/

/-- Exact cycle-accurate step of `protocol_program_memory` (`run_phase = true`,
    `serial_loaded = true`, read-only SRAM) + `protocol_engine_shim` + `protocol_core`
    (`src/tt_um_2amlogic_protocol_emulator.v` lines 178-303), including the DR 0012
    `pm_re ? pm_addr : fetch_addr` single-port SRAM read mux for `RCTL Rd, PM_DATA_HI`. -/
def sramShimEngineStep (e : EngineExecState)
    (eng_rst_n eng_active : Bool) (ext_rdata : BitVec 8) : EngineExecState :=
  let inp := shimWrappedCoreInputs e.shim e.core eng_rst_n eng_active e.latch 0#16
               ext_rdata 0#8 0#8 0#16 true
  let c'  := coreStep e.core inp
  let sh' := shimStep e.shim eng_rst_n eng_active false e.latch 0#16
  let sram_addr := if corePmRe e.core inp then e.core.pm_addr_r else coreNextAddr e.core inp
  let next_latch :=
    if eng_active then memRead8 e.sram sram_addr else e.latch
  { core := c', shim := sh', sram := e.sram, latch := next_latch }

/-- Coupled top-level state of Supervisor + Engine 0 (`TD+`) + Engine 1 (`TD-`) in `run_phase = true`
    after banked `MODE=1` serial load of both 256x16 SRAMs (Engines 2..3 held in reset). -/
structure TwoEngineTopState where
  sup  : SupervisorState
  eng0 : EngineExecState
  eng1 : EngineExecState

/-- Post-load `run_phase = true` initial state (`t = 0`, arbitrary power-up SRAM output latches). -/
def twoEngineReset (memP memN : Mem256) (latch0 latch1 : BitVec 16) : TwoEngineTopState :=
  { sup  := supervisorResetState
    eng0 := { core := coreResetState, shim := shimResetState, sram := memP, latch := latch0 }
    eng1 := { core := coreResetState, shim := shimResetState, sram := memN, latch := latch1 } }

/-- Single synchronous clock edge of the coupled Supervisor + Engine 0 + Engine 1 top-level. -/
def twoEngineStep (st : TwoEngineTopState) : TwoEngineTopState :=
  let d0 := decodeWord st.eng0.latch
  let eng0_wctl := shimExtWctlValid st.eng0.shim true false st.eng0.latch 0#16
  let eng0_addr := d0.imm8
  let eng0_wdata := st.eng0.core.regs.read d0.rd
  let e1_en := st.sup.eng_run_mask.getLsbD 1
  let sup' := supervisorStep st.sup true eng0_wctl eng0_addr eng0_wdata []
  let eng0' := sramShimEngineStep st.eng0 true true 0#8
  let eng1' := sramShimEngineStep st.eng1 e1_en e1_en 0#8
  { sup := sup', eng0 := eng0', eng1 := eng1' }

/-- `n`-cycle run of the coupled two-engine top-level. -/
def twoEngineRun : Nat → TwoEngineTopState → TwoEngineTopState
  | 0, st => st
  | n + 1, st => twoEngineRun n (twoEngineStep st)

theorem twoEngineRun_add : ∀ (t1 t2 : Nat) (st : TwoEngineTopState),
    twoEngineRun (t1 + t2) st = twoEngineRun t2 (twoEngineRun t1 st)
  | 0, _, _ => by simp [twoEngineRun]
  | t1 + 1, t2, st => by
    rw [Nat.succ_add]
    exact twoEngineRun_add t1 t2 (twoEngineStep st)

/-- Physical top-level `TD+` output (`uo_out[0]`, `src/tt_um_2amlogic_protocol_emulator.v` line 655). -/
def topTdPlus (st : TwoEngineTopState) : Bool :=
  (crossbarMux st.sup.uo_masks st.eng0.core.port_uo_out st.eng1.core.port_uo_out 0#8 0#8).getLsbD 0

/-- Physical top-level `TD-` output (`uio_out[0]`, `src/tt_um_2amlogic_protocol_emulator.v` line 675). -/
def topTdMinus (st : TwoEngineTopState) : Bool :=
  (multiUioOut st.sup.uio_masks
    st.eng0.core.port_uio_out st.eng1.core.port_uio_out 0#8 0#8
    st.eng0.core.uio_od       st.eng1.core.uio_od       0#8 0#8).getLsbD 0

/-- Physical top-level `TD-` output enable (`uio_oe[0]`, `src/tt_um_2amlogic_protocol_emulator.v` line 676). -/
def topTdMinusOe (st : TwoEngineTopState) : Bool :=
  (multiUioOe st.sup.uio_masks
    st.eng0.core.port_uio_out st.eng1.core.port_uio_out 0#8 0#8
    st.eng0.core.uio_dir      st.eng1.core.uio_dir      0#8 0#8
    st.eng0.core.uio_od       st.eng1.core.uio_od       0#8 0#8).getLsbD 0

/-- Configured supervisor state established after Engine 0's startup prologue (`t = 11` onward). -/
def eth10btConfiguredSup : SupervisorState :=
  { eng_run_mask    := 0x3#4
    cfg_target_eng  := 0#2
    uo_masks        := { m0 := 0x01#8, m1 := 0x00#8, m2 := 0x00#8, m3 := 0x00#8 }
    uio_masks       := { m0 := 0xFE#8, m1 := 0x01#8, m2 := 0x00#8, m3 := 0x00#8 }
    sec_sw_loaded_1 := false
    sec_sw_loaded_2 := false
    sec_sw_loaded_3 := false }

section

set_option linter.unusedSimpArgs false
set_option maxHeartbeats 4000000

local macro "simp_2eng" loc:Lean.Parser.Tactic.location : tactic =>
  `(tactic| simp [twoEngineStep, sramShimEngineStep, supervisorStep, pinMaskStealWrite,
      resetPinMasks, supervisorResetState,
      shimWrappedCoreInputs, shimCoreWords, shimExtWctlValid, shimExtRctlValid,
      shimExecuting, shimRawExecWord, shimLdiSubWord, shimStep, shimResetState,
      coreNextTimingProj, timingProj, isDr0027ExtIdx, corePmRe,
      CTL_ENG_CTRL, CTL_PIN_UO_MASK, CTL_PIN_UIO_MASK,
      CTL_MBOX_DATA, CTL_MBOX_STATUS, CTL_SEC_PM_LO,
      coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal,
      RegFile.read, RegFile.write, decodeWord, encodeWord, coreResetState,
      OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR,
      OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT,
      PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT,
      CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO,
      CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID,
      CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE,
      CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF,
      getByte32, p1Mask, ff8_eq_allOnes,
      BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right] $loc)

/-- L9.C1: Exact 16-Cycle Coupled Two-Engine Startup & `ENG_CTRL` + `WAIT 4` Phase-Lock Theorem —
    Starting from `twoEngineReset memP memN latch0 latch1` (for ANY power-up SRAM latches
    `latch0, latch1`), after 16 clock cycles:
    1. Supervisor owns `uo_masks = ⟨0x01, 0, 0, 0⟩` (`Engine 0 -> uo_out[0]`),
       `uio_masks = ⟨0xFE, 0x01, 0, 0⟩` (`Engine 1 -> uio[0]`), and `eng_run_mask = 0x3`;
    2. Engine 0 completes its `+1` priming cycle, `0x00..0x09` crossbar/start writes, and
       `0x0A: WAIT 4` (5 cycles), arriving at `send_frame` (`pc = 0x0B`) with `fetchAheadInv`; and
    3. Engine 1 is held in reset during cycles `1..11`, primes on cycle `12`, and executes
       `0x00..0x03` (`LDI 0; OUT UIO_OUT; LDI 1; WCTL UIO_DIR`) on cycles `13..16`, arriving
       at `send_frame` (`pc = 0x04`) on the EXACT same cycle `16` with `uio_dir = 0x01`,
       `uio_od = 0x00`, and `fetchAheadInv`! -/
theorem twoEngine_startup16_phase_lock
    (memP memN : Mem256) (latch0 latch1 : BitVec 16)
    (hcodeP : ∀ a : BitVec 8, a.toNat < 148 → memRead8 memP a = eth10btPWord a)
    (hcodeN : ∀ a : BitVec 8, a.toNat < 141 → memRead8 memN a = eth10btNWord a) :
    let st16 := twoEngineRun 16 (twoEngineReset memP memN latch0 latch1)
    st16.sup = eth10btConfiguredSup ∧
    st16.eng0.core =
      { coreResetState with
        fetch_valid := true, pc := 0x0B#8, regs := ⟨0x03#8, 0#8, 0#8, 0#8⟩, wait_cnt := 1#8 } ∧
    st16.eng0.shim = timingProj st16.eng0.core ∧
    st16.eng0.sram = memP ∧
    st16.eng0.latch = memRead8 memP 0x0B#8 ∧
    st16.eng1.core =
      { coreResetState with
        fetch_valid := true, pc := 0x04#8, regs := ⟨0x01#8, 0#8, 0#8, 0#8⟩, uio_dir := 0x01#8 } ∧
    st16.eng1.shim = timingProj st16.eng1.core ∧
    st16.eng1.sram = memN ∧
    st16.eng1.latch = memRead8 memN 0x04#8 := by
  have wP00 : memRead8 memP 0x00#8 = 0x1090#16 := hcodeP _ (by decide)
  have wP01 : memRead8 memP 0x01#8 = 0xA01A#16 := hcodeP _ (by decide)
  have wP02 : memRead8 memP 0x02#8 = 0x1001#16 := hcodeP _ (by decide)
  have wP03 : memRead8 memP 0x03#8 = 0xA01C#16 := hcodeP _ (by decide)
  have wP04 : memRead8 memP 0x04#8 = 0x1080#16 := hcodeP _ (by decide)
  have wP05 : memRead8 memP 0x05#8 = 0xA01A#16 := hcodeP _ (by decide)
  have wP06 : memRead8 memP 0x06#8 = 0x1001#16 := hcodeP _ (by decide)
  have wP07 : memRead8 memP 0x07#8 = 0xA01B#16 := hcodeP _ (by decide)
  have wP08 : memRead8 memP 0x08#8 = 0x1003#16 := hcodeP _ (by decide)
  have wP09 : memRead8 memP 0x09#8 = 0xA01A#16 := hcodeP _ (by decide)
  have wP0A := hcodeP 0x0A#8 (by decide)
  simp [eth10btPWord] at wP0A
  have wN00 : memRead8 memN 0x00#8 = 0x1000#16 := hcodeN _ (by decide)
  have wN01 : memRead8 memN 0x01#8 = 0xA300#16 := hcodeN _ (by decide)
  have wN02 : memRead8 memN 0x02#8 = 0x1001#16 := hcodeN _ (by decide)
  have wN03 : memRead8 memN 0x03#8 = 0xA000#16 := hcodeN _ (by decide)
  simp at wP00 wP01 wP02 wP03 wP04 wP05 wP06 wP07 wP08 wP09 wN00 wN01 wN02 wN03
  let st0 := twoEngineReset memP memN latch0 latch1
  change (let st16 := twoEngineRun 16 st0; _)
  simp only [twoEngineRun]
  generalize h1 : twoEngineStep st0 = st1; have c1 := h1; simp only [st0, twoEngineReset] at c1; simp_2eng at c1; rw [wP00] at c1
  generalize h2 : twoEngineStep st1 = st2; have c2 := h2; rw [← c1] at c2; simp_2eng at c2; rw [wP01] at c2
  generalize h3 : twoEngineStep st2 = st3; have c3 := h3; rw [← c2] at c3; simp_2eng at c3; rw [wP02] at c3
  generalize h4 : twoEngineStep st3 = st4; have c4 := h4; rw [← c3] at c4; simp_2eng at c4; rw [wP03] at c4
  generalize h5 : twoEngineStep st4 = st5; have c5 := h5; rw [← c4] at c5; simp_2eng at c5; rw [wP04] at c5
  generalize h6 : twoEngineStep st5 = st6; have c6 := h6; rw [← c5] at c6; simp_2eng at c6; rw [wP05] at c6
  generalize h7 : twoEngineStep st6 = st7; have c7 := h7; rw [← c6] at c7; simp_2eng at c7; rw [wP06] at c7
  generalize h8 : twoEngineStep st7 = st8; have c8 := h8; rw [← c7] at c8; simp_2eng at c8; rw [wP07] at c8
  generalize h9 : twoEngineStep st8 = st9; have c9 := h9; rw [← c8] at c9; simp_2eng at c9; rw [wP08] at c9
  generalize h10 : twoEngineStep st9 = st10; have c10 := h10; rw [← c9] at c10; simp_2eng at c10; rw [wP09] at c10
  generalize h11 : twoEngineStep st10 = st11; have c11 := h11; rw [← c10] at c11; simp_2eng at c11; rw [wP0A] at c11
  generalize h12 : twoEngineStep st11 = st12; have c12 := h12; rw [← c11] at c12; simp_2eng at c12; rw [wP0A, wN00] at c12
  generalize h13 : twoEngineStep st12 = st13; have c13 := h13; rw [← c12] at c13; simp_2eng at c13; rw [wP0A, wN01] at c13
  generalize h14 : twoEngineStep st13 = st14; have c14 := h14; rw [← c13] at c14; simp_2eng at c14; rw [wP0A, wN02] at c14
  generalize h15 : twoEngineStep st14 = st15; have c15 := h15; rw [← c14] at c15; simp_2eng at c15; rw [wP0A, wN03] at c15
  generalize h16 : twoEngineStep st15 = st16; have c16 := h16; rw [← c15] at c16; simp_2eng at c16
  rw [← c16]
  exact ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩

end

/-! ## Closed-PC-Region Synchronous-SRAM + Shim Lockstep Invariant -/

/-- Decidable predicate for a pure transmit-body instruction word:
    - read-only SRAM (`isReadOnlySramWord`, no `WCTL PM_DATA_LO` or `WCTL RUN`),
    - passive on `UIO_DIR`/`UIO_OD` (`isPassiveUioWord`), and
    - no DR 0027 `0x1A..0x1F` supervisor/mailbox `WCTL` or `RCTL`. -/
def isPureBodyCodeWord (w : BitVec 16) : Bool :=
  isReadOnlySramWord w &&
  isPassiveUioWord w &&
  !(let d := decodeWord w
    (((d.opcode == OP_OUT) && (d.rs == PORT_UI_IN)) ||
     ((d.opcode == OP_IN)  && (d.rs == PORT_UO_OUT))) &&
    isDr0027ExtIdx d.imm8)

/-- Pure combinational next-PC target when actively executing word `w` at `a` with `flag_z = fz`. -/
def execNextPc (a : BitVec 8) (w : BitVec 16) (fz : Bool) : BitVec 8 :=
  let d := decodeWord w
  let pc_next := a + 1#8
  let is_wctl := (d.opcode == OP_OUT) && (d.rs == PORT_UI_IN)
  let is_rctl := (d.opcode == OP_IN) && (d.rs == PORT_UO_OUT)
  let ctl_two :=
    (is_wctl && ((d.imm8 == CTL_PM_DATA_LO) || (d.imm8 == CTL_RUN))) ||
    (is_rctl && (d.imm8 == CTL_PM_DATA_HI))
  let wctl_crcbyte := is_wctl && (d.imm8 == CTL_CRC_BYTE)
  if d.opcode == OP_WAIT then (if d.imm8 == 0#8 then pc_next else a)
  else if d.opcode == OP_JMP then d.imm8
  else if d.opcode == OP_BZ then (if fz then d.imm8 else pc_next)
  else if d.opcode == OP_BNZ then (if !fz then d.imm8 else pc_next)
  else if d.opcode == OP_HALT then a
  else if (d.opcode == OP_OUT) || (d.opcode == OP_IN) then
    (if ctl_two || wctl_crcbyte then a else pc_next)
  else pc_next

/-- Decidable check (2-level `16 x 16` tree of depth 16) that code region `[lo .. hi]` of
    `code : BitVec 8 → BitVec 16` is closed under `protocol_core` execution and consists
    exclusively of `isPureBodyCodeWord` words. -/
def codeRegionClosed (lo hi : Nat) (code : BitVec 8 → BitVec 16) : Bool :=
  (List.range 16).all fun q =>
    (List.range 16).all fun r =>
      let addrNat := 16 * q + r
      if decide (lo ≤ addrNat ∧ addrNat ≤ hi) then
        let a := BitVec.ofNat 8 addrNat
        let w := code a
        let d := decodeWord w
        let is_wait := (d.opcode == OP_WAIT) && (d.imm8 != 0#8)
        let is_pmre := (d.opcode == OP_IN) && (d.rs == PORT_UO_OUT) && (d.imm8 == CTL_PM_DATA_HI)
        let is_crcb := (d.opcode == OP_OUT) && (d.rs == PORT_UI_IN) && (d.imm8 == CTL_CRC_BYTE)
        let n0 := execNextPc a w false
        let n1 := execNextPc a w true
        isPureBodyCodeWord w &&
        (!is_wait || decide (addrNat < hi)) &&
        (!is_pmre || decide (addrNat < hi)) &&
        (!is_crcb || decide (addrNat < hi)) &&
        decide (lo ≤ n0.toNat ∧ n0.toNat ≤ hi) &&
        decide (lo ≤ n1.toNat ∧ n1.toNat ≤ hi)
      else true

private theorem eth10btP_body_closed : codeRegionClosed 11 147 eth10btPWord = true := rfl
private theorem eth10btN_body_closed : codeRegionClosed 4 140 eth10btNWord = true := rfl

/-- Per-engine post-startup invariant inside a closed pure code region `[lo .. hi]`. -/
def engineInBodyInv (lo hi : Nat) (e : EngineExecState) (dir0 od0 : BitVec 8) : Prop :=
  fetchAheadInv e.sram e.core e.latch ∧
  e.shim = timingProj e.core ∧
  e.core.uio_dir = dir0 ∧
  e.core.uio_od = od0 ∧
  lo ≤ e.core.pc.toNat ∧ e.core.pc.toNat ≤ hi ∧
  (e.core.ctl_stall = true → e.core.pc.toNat < hi ∧ e.core.waiting = false) ∧
  (e.core.waiting = true → e.core.pc.toNat < hi)

private theorem not_or_decide_imp {b : Bool} {P : Prop} [Decidable P]
    (h : (!b || decide P) = true) (hb : b = true) : P := by
  rw [hb] at h; simpa using h

private theorem codeRegionClosed_at_pc (lo hi : Nat) (code : BitVec 8 → BitVec 16)
    (hcl : codeRegionClosed lo hi code = true)
    (pc : BitVec 8) (hlo : lo ≤ pc.toNat) (hhi : pc.toNat ≤ hi) :
    let w := code pc
    let d := decodeWord w
    isPureBodyCodeWord w = true ∧
    (((d.opcode == OP_WAIT) && (d.imm8 != 0#8)) = true → pc.toNat < hi) ∧
    (((d.opcode == OP_IN) && (d.rs == PORT_UO_OUT) && (d.imm8 == CTL_PM_DATA_HI)) = true → pc.toNat < hi) ∧
    (((d.opcode == OP_OUT) && (d.rs == PORT_UI_IN) && (d.imm8 == CTL_CRC_BYTE)) = true → pc.toNat < hi) ∧
    (∀ fz : Bool, lo ≤ (execNextPc pc w fz).toNat ∧ (execNextPc pc w fz).toNat ≤ hi) := by
  have hlt256 : pc.toNat < 256 := pc.isLt
  let q := pc.toNat / 16
  let r := pc.toNat % 16
  have hq : q ∈ List.range 16 := List.mem_range.mpr (by omega)
  have hr : r ∈ List.range 16 := List.mem_range.mpr (by omega)
  have hrow1 := List.all_eq_true.mp hcl q hq
  have hrow := List.all_eq_true.mp hrow1 r hr
  have hsum : 16 * q + r = pc.toNat := by omega
  have ha_eq : BitVec.ofNat 8 pc.toNat = pc := by
    apply BitVec.eq_of_toNat_eq
    rw [BitVec.toNat_ofNat, Nat.mod_eq_of_lt hlt256]
  have hcond : decide (lo ≤ pc.toNat ∧ pc.toNat ≤ hi) = true := decide_eq_true ⟨hlo, hhi⟩
  dsimp only at hrow
  rw [hsum, hcond, ha_eq] at hrow
  simp only [↓reduceIte] at hrow
  rcases Bool.and_eq_true_iff.mp hrow with ⟨hrow4, hn1b⟩
  rcases Bool.and_eq_true_iff.mp hrow4 with ⟨hrow3, hn0b⟩
  rcases Bool.and_eq_true_iff.mp hrow3 with ⟨hrow2, hcrcb⟩
  rcases Bool.and_eq_true_iff.mp hrow2 with ⟨hrow1', hpmre⟩
  rcases Bool.and_eq_true_iff.mp hrow1' with ⟨hpure, hwait⟩
  have hn0 := of_decide_eq_true hn0b
  have hn1 := of_decide_eq_true hn1b
  refine ⟨hpure, not_or_decide_imp hwait, not_or_decide_imp hpmre, not_or_decide_imp hcrcb, ?_⟩
  intro fz
  cases fz with
  | false => exact hn0
  | true => exact hn1

private theorem active_coreStep_post (s : CoreState) (inp : CoreInputs)
    (hrst : inp.rst_n = true) (hrp : inp.run_phase = true)
    (hfv : s.fetch_valid = true) (hha : s.halted = false)
    (hcs : s.ctl_stall = false) (hwa : s.waiting = false) (hsr : s.stall_run = false)
    (hro : isReadOnlySramWord (coreExecWord s inp) = true)
    (hnore : corePmRe s inp = false) :
    let s' := coreStep s inp
    let d  := decodeWord (coreExecWord s inp)
    s'.fetch_valid = true ∧ s'.stall_run = false ∧ s'.ctl_stall = false ∧
    s'.pc = coreNextAddr s inp ∧
    (s'.waiting = true →
      ((d.opcode == OP_WAIT) && (d.imm8 != 0#8)) = true ∨
      ((d.opcode == OP_OUT) && (d.rs == PORT_UI_IN) && (d.imm8 == CTL_CRC_BYTE)) = true) := by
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
      by_cases c0 : imm = CTL_UIO_DIR;    · subst c0; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
      by_cases c1 : imm = CTL_UIO_OD;     · subst c1; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
      by_cases c2 : imm = CTL_PM_ADDR;    · subst c2; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
      by_cases c3 : imm = CTL_PM_DATA_HI; · subst c3; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
      by_cases c6 : imm = CTL_CRC_CFG;    · subst c6; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
      by_cases c7 : imm = CTL_CRC_POLY;   · subst c7; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
      by_cases c8 : imm = CTL_CRC_STATE;  · subst c8; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
      by_cases c9 : imm = CTL_CRC_BIT;    · subst c9; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
      by_cases c10 : imm = CTL_CRC_BYTE;  · subst c10; exact ⟨rfl, rfl, rfl, rfl, fun _ => Or.inr rfl⟩
      by_cases c11 : imm = CTL_LINE_CFG;  · subst c11; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
      by_cases c12 : imm = CTL_LINE_PUT;  · subst c12; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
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
    · subst h0_imm; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
    · simp [OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT,
        h0_imm]
  by_cases hC : op = OP_JMP; · subst hC; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
  by_cases hD : op = OP_BZ;  · subst hD; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
  by_cases hE : op = OP_BNZ; · subst hE; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
  by_cases hF : op = OP_HALT
  · subst hF; exact ⟨rfl, rfl, rfl, rfl, fun h => by cases h⟩
  · exact (op4_exhaust op h0 h1 h2 h3 h4 h5 h6 h7 h8 h9 hA hB hC hD hE hF).elim

/-- Single-step lockstep preservation for `sramShimEngineStep` inside a closed pure code region
    `[lo .. hi]` (`hi < 255`), WITHOUT any restriction on SRAM data words outside `[lo .. hi]`. -/
theorem sramShimEngineStep_body_step
    (lo hi : Nat) (hhi_lt : hi < 255)
    (code : BitVec 8 → BitVec 16)
    (hcl : codeRegionClosed lo hi code = true)
    (e : EngineExecState) (dir0 od0 : BitVec 8)
    (hcode : ∀ a : BitVec 8, a.toNat ≤ hi → memRead8 e.sram a = code a)
    (hinv : engineInBodyInv lo hi e dir0 od0) :
    let e' := sramShimEngineStep e true true 0#8
    shimExtWctlValid e.shim true false e.latch 0#16 = false ∧
    shimExtRctlValid e.shim true false e.latch 0#16 = false ∧
    e'.core = fwStep e.sram e.core ∧
    e'.sram = e.sram ∧
    engineInBodyInv lo hi e' dir0 od0 := by
  rcases hinv with ⟨⟨hfv, hsr, hhcs, hlatch⟩, hsh, hdir, hod, hlo, hhi, hcs_lt, hwa_lt⟩
  have hpc_code : memRead8 e.sram e.core.pc = code e.core.pc := hcode e.core.pc hhi
  have hrow := codeRegionClosed_at_pc lo hi code hcl e.core.pc hlo hhi
  dsimp only at hrow
  rcases hrow with ⟨hpure, hwait_lt, hpmre_lt, hcrcb_lt, hnext_in⟩
  have hpure_parts : isReadOnlySramWord (code e.core.pc) = true ∧
      isPassiveUioWord (code e.core.pc) = true ∧
      (let d := decodeWord (code e.core.pc)
       ((((d.opcode == OP_OUT) && (d.rs == PORT_UI_IN)) ||
         ((d.opcode == OP_IN)  && (d.rs == PORT_UO_OUT))) &&
        isDr0027ExtIdx d.imm8)) = false := by
    unfold isPureBodyCodeWord at hpure
    simp only [Bool.and_eq_true, Bool.not_eq_true'] at hpure
    exact ⟨hpure.1.1, hpure.1.2, hpure.2⟩
  rcases hpure_parts with ⟨hro_pc, hpass_pc, hnoext_pc⟩
  have hwctl_f : shimExtWctlValid e.shim true false e.latch 0#16 = false := by
    by_cases hcs : e.core.ctl_stall = true
    · unfold shimExtWctlValid shimExecuting; simp [hsh, timingProj, hcs]
    · have hcsf : e.core.ctl_stall = false := Bool.eq_false_iff.mpr hcs
      have hl : e.latch = code e.core.pc := by
        rw [hlatch]; simp only [hcsf, Bool.false_and, Bool.false_eq_true, ↓reduceIte]; exact hpc_code
      unfold shimExtWctlValid shimRawExecWord
      rw [hl]
      simp only [Bool.false_eq_true, ↓reduceIte]
      dsimp only at hnoext_pc ⊢
      cases hex : shimExecuting e.shim true
      · rfl
      · simp only [Bool.true_and]
        cases hw : ((decodeWord (code e.core.pc)).opcode == OP_OUT &&
                    (decodeWord (code e.core.pc)).rs == PORT_UI_IN)
        · rfl
        · simp [hw] at hnoext_pc; simp [hnoext_pc]
  have hrctl_f : shimExtRctlValid e.shim true false e.latch 0#16 = false := by
    by_cases hcs : e.core.ctl_stall = true
    · unfold shimExtRctlValid shimExecuting; simp [hsh, timingProj, hcs]
    · have hcsf : e.core.ctl_stall = false := Bool.eq_false_iff.mpr hcs
      have hl : e.latch = code e.core.pc := by
        rw [hlatch]; simp only [hcsf, Bool.false_and, Bool.false_eq_true, ↓reduceIte]; exact hpc_code
      unfold shimExtRctlValid shimRawExecWord
      rw [hl]
      simp only [Bool.false_eq_true, ↓reduceIte]
      dsimp only at hnoext_pc ⊢
      cases hex : shimExecuting e.shim true
      · rfl
      · simp only [Bool.true_and]
        cases hr : ((decodeWord (code e.core.pc)).opcode == OP_IN &&
                    (decodeWord (code e.core.pc)).rs == PORT_UO_OUT)
        · rfl
        · simp [hr] at hnoext_pc; simp [hnoext_pc]
  let inp := shimWrappedCoreInputs e.shim e.core true true e.latch 0#16 0#8 0#8 0#8 0#16 true
  have hfr : coreFetchRom e.core true = false := by simp [coreFetchRom]
  have hinp_eq : inp =
      { rst_n := true, run_phase := true, instr_word := e.latch, rom_word := 0#16,
        port_ui_in := 0#8, port_uio_in := 0#8, pm_crc := 0#16, serial_loaded := true } := by
    unfold inp shimWrappedCoreInputs shimCoreWords
    dsimp only
    rw [hfr, hrctl_f]
    rfl
  have hcore_eq : coreStep e.core inp = fwStep e.sram e.core := by
    rw [hinp_eq]; simp [fwStep, asyncIdealStep, hlatch]
  have hlock := shim_lockstep_inductive_invariant e.shim e.core true true e.latch 0#16
    0#8 0#8 0#8 0#16 true hsh
  have hsh_next : shimStep e.shim true true false e.latch 0#16 = timingProj (coreStep e.core inp) := by
    have hlock2 := hlock.2
    rw [hfr] at hlock2
    exact hlock2
  have hdir_od : (coreStep e.core inp).uio_dir = dir0 ∧ (coreStep e.core inp).uio_od = od0 := by
    by_cases hex : coreExecuting e.core true = true
    · have hcsf : e.core.ctl_stall = false := by
        simp only [coreExecuting, Bool.and_eq_true, Bool.not_eq_true'] at hex; exact hex.2
      have hl : e.latch = code e.core.pc := by
        rw [hlatch]; simp only [hcsf, Bool.false_and, Bool.false_eq_true, ↓reduceIte]; exact hpc_code
      have hexw : coreExecWord e.core inp = code e.core.pc := by
        rw [hinp_eq]; simp [coreExecWord, coreFetchRom, hl]
      -- Neither UIO_DIR nor UIO_OD is written when `isPassiveUioWord = true`.
      simp only [coreExecuting, Bool.and_eq_true, Bool.not_eq_true'] at hex
      rcases hex with ⟨⟨⟨⟨_, _⟩, hhaf⟩, hwaf⟩, _⟩
      unfold isPassiveUioWord at hpass_pc
      rw [hinp_eq] at hexw ⊢
      unfold coreStep
      simp only [hfv, hhaf, hcsf, hwaf, Bool.not_true, Bool.not_false, Bool.false_or,
        Bool.false_eq_true, ↓reduceIte]
      rw [hexw]
      generalize decodeWord (code e.core.pc) = d at hpass_pc ⊢
      rcases d with ⟨op, rd, rs, imm⟩
      dsimp only at hpass_pc ⊢
      by_cases hop : (op == OP_OUT) = true
      · by_cases hrs : (rs == PORT_UI_IN) = true
        · simp only [hop, hrs, Bool.true_and, Bool.not_eq_true'] at hpass_pc
          have hop_eq : op = OP_OUT := beq_iff_eq.mp hop
          have hrs_eq : rs = PORT_UI_IN := beq_iff_eq.mp hrs
          have hno_dir : (imm == CTL_UIO_DIR) = false := by
            cases h : (imm == CTL_UIO_DIR) <;> simp [h] at hpass_pc ⊢
          have hno_od : (imm == CTL_UIO_OD) = false := by
            cases h : (imm == CTL_UIO_OD) <;> simp [h] at hpass_pc ⊢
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
    · -- Not actively executing (`halted`, `ctl_stall`, or `waiting`): `uio_dir` and `uio_od` unchanged.
      have hexf : coreExecuting e.core true = false := Bool.eq_false_iff.mpr hex
      rw [hinp_eq]
      by_cases hha : e.core.halted = true
      · simp [coreStep, hfv, hha, hdir, hod]
      · have hhaf : e.core.halted = false := Bool.eq_false_iff.mpr hha
        by_cases hcs : e.core.ctl_stall = true
        · simp [coreStep, hfv, hhaf, hcs, hdir, hod]
        · have hcsf : e.core.ctl_stall = false := Bool.eq_false_iff.mpr hcs
          have hwa : e.core.waiting = true := by
            cases hw : e.core.waiting
            · simp [coreExecuting, hfv, hhaf, hcsf, hw] at hexf
            · rfl
          unfold coreStep
          cases (e.core.wait_cnt == 1#8) <;> simp [hfv, hhaf, hcsf, hwa, hdir, hod]
  refine ⟨hwctl_f, hrctl_f, hcore_eq, rfl, ?_⟩
  dsimp only [sramShimEngineStep]
  simp only [↓reduceIte]
  change fetchAheadInv e.sram (coreStep e.core inp)
           (memRead8 e.sram (if corePmRe e.core inp then e.core.pm_addr_r else coreNextAddr e.core inp)) ∧
         shimStep e.shim true true false e.latch 0#16 = timingProj (coreStep e.core inp) ∧
         (coreStep e.core inp).uio_dir = dir0 ∧
         (coreStep e.core inp).uio_od = od0 ∧
         lo ≤ (coreStep e.core inp).pc.toNat ∧ (coreStep e.core inp).pc.toNat ≤ hi ∧
         ((coreStep e.core inp).ctl_stall = true →
           (coreStep e.core inp).pc.toNat < hi ∧ (coreStep e.core inp).waiting = false) ∧
         ((coreStep e.core inp).waiting = true → (coreStep e.core inp).pc.toNat < hi)
  refine ⟨?_, hsh_next, hdir_od.1, hdir_od.2, ?_⟩
  · -- `fetchAheadInv` preservation (localized to `e.core.pc` via `hro_pc`)
    by_cases hha : e.core.halted = true
    · have hcs : e.core.ctl_stall = false := hhcs hha
      have hno_re : corePmRe e.core inp = false := by simp [corePmRe, coreExecuting, hha]
      have hna : coreNextAddr e.core inp = e.core.pc := by rw [hinp_eq]; simp [coreNextAddr, hfv, hha]
      have hst : (coreStep e.core inp).fetch_valid = true ∧
                 (coreStep e.core inp).stall_run = false ∧
                 (coreStep e.core inp).ctl_stall = false ∧
                 (coreStep e.core inp).pc = e.core.pc := by
        rw [hinp_eq] at hna ⊢; unfold coreStep; simp [hfv, hha, hcs, hsr, hna]
      rcases hst with ⟨hfv', hsr', hcs', hpc'⟩
      refine ⟨hfv', hsr', fun _ => hcs', ?_⟩
      simp [hno_re, hna, hcs', hpc']
    · have hhaf : e.core.halted = false := Bool.eq_false_iff.mpr hha
      by_cases hcs : e.core.ctl_stall = true
      · have hno_re : corePmRe e.core inp = false := by simp [corePmRe, coreExecuting, hcs]
        have hna : coreNextAddr e.core inp = e.core.pc + 1#8 := by
          rw [hinp_eq]; unfold coreNextAddr; simp [hfv, hhaf, hcs, hsr]
        have hst : (coreStep e.core inp).fetch_valid = true ∧
                   (coreStep e.core inp).stall_run = false ∧
                   (coreStep e.core inp).ctl_stall = false ∧
                   (coreStep e.core inp).pc = e.core.pc + 1#8 := by
          rw [hinp_eq] at hna ⊢; unfold coreStep; simp [hfv, hhaf, hcs, hsr, hna]
        rcases hst with ⟨hfv', hsr', hcs', hpc'⟩
        refine ⟨hfv', hsr', fun _ => hcs', ?_⟩
        simp [hno_re, hna, hcs', hpc']
      · have hcsf : e.core.ctl_stall = false := Bool.eq_false_iff.mpr hcs
        by_cases hwa : e.core.waiting = true
        · have hno_re : corePmRe e.core inp = false := by simp [corePmRe, coreExecuting, hwa]
          have hst : (coreStep e.core inp).fetch_valid = true ∧
                     (coreStep e.core inp).stall_run = false ∧
                     (coreStep e.core inp).ctl_stall = false ∧
                     (coreStep e.core inp).pc = coreNextAddr e.core inp := by
            rw [hinp_eq]; unfold coreStep
            cases (e.core.wait_cnt == 1#8) <;> simp [hfv, hhaf, hcsf, hwa, hsr]
          rcases hst with ⟨hfv', hsr', hcs', hpc'⟩
          refine ⟨hfv', hsr', fun _ => hcs', ?_⟩
          simp [hno_re, hcs', hpc']
        · have hwaf : e.core.waiting = false := Bool.eq_false_iff.mpr hwa
          by_cases hre : corePmRe e.core inp = true
          · have hd_re : (decodeWord (coreExecWord e.core inp)).opcode = OP_IN ∧
                         (decodeWord (coreExecWord e.core inp)).rs = PORT_UO_OUT ∧
                         (decodeWord (coreExecWord e.core inp)).imm8 = CTL_PM_DATA_HI := by
              unfold corePmRe at hre
              simp only [Bool.and_eq_true, beq_iff_eq] at hre
              exact ⟨hre.1.1.2, hre.1.2, hre.2⟩
            rcases hd_re with ⟨hop, hrs, himm⟩
            have hst : (coreStep e.core inp).fetch_valid = true ∧
                       (coreStep e.core inp).stall_run = false ∧
                       (coreStep e.core inp).halted = false ∧
                       (coreStep e.core inp).ctl_stall = true ∧
                       (coreStep e.core inp).stall_pmrd = true ∧
                       (coreStep e.core inp).pm_addr_r = e.core.pm_addr_r := by
              rw [hinp_eq] at hop hrs himm ⊢
              simp only [coreExecWord, coreFetchRom, Bool.not_true, Bool.false_and,
                Bool.false_eq_true, ↓reduceIte] at hop hrs himm
              unfold coreStep
              simp [hfv, hhaf, hcsf, hwaf, hsr, hop, hrs, himm,
                OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN,
                PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, CTL_PM_DATA_HI]
            rcases hst with ⟨hfv', hsr', hha', hcs', hspm', hpma'⟩
            refine ⟨hfv', hsr', (fun h => by rw [hha'] at h; cases h), ?_⟩
            simp [hre, hcs', hspm', hpma']
          · have hno_re : corePmRe e.core inp = false := Bool.eq_false_iff.mpr hre
            have hl : e.latch = code e.core.pc := by
              rw [hlatch]; simp only [hcsf, Bool.false_and, Bool.false_eq_true, ↓reduceIte]; exact hpc_code
            have hexw : coreExecWord e.core inp = code e.core.pc := by
              rw [hinp_eq]; simp [coreExecWord, coreFetchRom, hl]
            have hro_w : isReadOnlySramWord (coreExecWord e.core inp) = true := by
              rw [hexw]; exact hro_pc
            have hpost := active_coreStep_post e.core inp (by rw [hinp_eq]) (by rw [hinp_eq])
              hfv hhaf hcsf hwaf hsr hro_w hno_re
            dsimp only at hpost
            rcases hpost with ⟨hfv', hsr', hcs', hpc', _⟩
            refine ⟨hfv', hsr', fun _ => hcs', ?_⟩
            simp [hno_re, hcs', hpc']
  · -- Next-PC range `[lo .. hi]` & `ctl_stall`/`waiting` `< hi` bounds
    have hpc1_in : e.core.pc.toNat < hi →
        lo ≤ (e.core.pc + 1#8).toNat ∧ (e.core.pc + 1#8).toNat ≤ hi := by
      intro hlt
      have h256 : e.core.pc.toNat + 1 < 256 := by omega
      have hto : (e.core.pc + 1#8).toNat = e.core.pc.toNat + 1 := by
        simp [BitVec.toNat_add, Nat.mod_eq_of_lt h256]
      omega
    by_cases hha : e.core.halted = true
    · have hcs : e.core.ctl_stall = false := hhcs hha
      have hna : coreNextAddr e.core inp = e.core.pc := by rw [hinp_eq]; simp [coreNextAddr, hfv, hha]
      have hst : (coreStep e.core inp).pc = e.core.pc ∧
                 (coreStep e.core inp).ctl_stall = false ∧
                 (coreStep e.core inp).waiting = e.core.waiting := by
        rw [hinp_eq] at hna ⊢; unfold coreStep; simp [hfv, hha, hcs, hna]
      rw [hst.1, hst.2.1, hst.2.2]
      exact ⟨hlo, hhi, (fun h => by cases h), hwa_lt⟩
    · have hhaf : e.core.halted = false := Bool.eq_false_iff.mpr hha
      by_cases hcs : e.core.ctl_stall = true
      · rcases hcs_lt hcs with ⟨hlt, hwaf⟩
        have h1in := hpc1_in hlt
        have hna : coreNextAddr e.core inp = e.core.pc + 1#8 := by
          rw [hinp_eq]; unfold coreNextAddr; simp [hfv, hhaf, hcs, hsr]
        have hst : (coreStep e.core inp).pc = e.core.pc + 1#8 ∧
                   (coreStep e.core inp).ctl_stall = false ∧
                   (coreStep e.core inp).waiting = false := by
          rw [hinp_eq] at hna ⊢; unfold coreStep; simp [hfv, hhaf, hcs, hsr, hwaf, hna]
        rw [hst.1, hst.2.1, hst.2.2]
        exact ⟨h1in.1, h1in.2, (fun h => by cases h), (fun h => by cases h)⟩
      · have hcsf : e.core.ctl_stall = false := Bool.eq_false_iff.mpr hcs
        by_cases hwa : e.core.waiting = true
        · have hlt := hwa_lt hwa
          by_cases hwc1 : (e.core.wait_cnt == 1#8) = true
          · have h1in := hpc1_in hlt
            have hna : coreNextAddr e.core inp = e.core.pc + 1#8 := by
              rw [hinp_eq]; unfold coreNextAddr; simp [hfv, hhaf, hcsf, hwa, hwc1]
            have hst : (coreStep e.core inp).pc = e.core.pc + 1#8 ∧
                       (coreStep e.core inp).ctl_stall = false ∧
                       (coreStep e.core inp).waiting = false := by
              rw [hinp_eq] at hna ⊢; unfold coreStep; simp [hfv, hhaf, hcsf, hwa, hwc1, hna]
            rw [hst.1, hst.2.1, hst.2.2]
            exact ⟨h1in.1, h1in.2, (fun h => by cases h), (fun h => by cases h)⟩
          · have hwc1f : (e.core.wait_cnt == 1#8) = false := Bool.eq_false_iff.mpr hwc1
            have hna : coreNextAddr e.core inp = e.core.pc := by
              rw [hinp_eq]; unfold coreNextAddr; simp [hfv, hhaf, hcsf, hwa, hwc1f]
            have hst : (coreStep e.core inp).pc = e.core.pc ∧
                       (coreStep e.core inp).ctl_stall = false ∧
                       (coreStep e.core inp).waiting = true := by
              rw [hinp_eq] at hna ⊢; unfold coreStep; simp [hfv, hhaf, hcsf, hwa, hwc1f, hna]
            rw [hst.1, hst.2.1, hst.2.2]
            exact ⟨hlo, hhi, (fun h => by cases h), fun _ => hlt⟩
        · have hwaf : e.core.waiting = false := Bool.eq_false_iff.mpr hwa
          have hl : e.latch = code e.core.pc := by
            rw [hlatch]; simp only [hcsf, Bool.false_and, Bool.false_eq_true, ↓reduceIte]; exact hpc_code
          have hexw : coreExecWord e.core inp = code e.core.pc := by
            rw [hinp_eq]; simp [coreExecWord, coreFetchRom, hl]
          have hna_exec : coreNextAddr e.core inp = execNextPc e.core.pc (code e.core.pc) e.core.flag_z := by
            unfold coreNextAddr execNextPc
            rw [hexw, show inp.run_phase = true by rw [hinp_eq]]
            simp [hfv, hhaf, hcsf, hwaf]
          by_cases hre : corePmRe e.core inp = true
          · have hd_re : ((decodeWord (code e.core.pc)).opcode == OP_IN &&
                          (decodeWord (code e.core.pc)).rs == PORT_UO_OUT &&
                          (decodeWord (code e.core.pc)).imm8 == CTL_PM_DATA_HI) = true := by
              unfold corePmRe at hre
              rw [hexw] at hre
              simp only [Bool.and_eq_true] at hre ⊢
              exact ⟨⟨hre.1.1.2, hre.1.2⟩, hre.2⟩
            have hlt : e.core.pc.toNat < hi := hpmre_lt hd_re
            have hd_parts : (decodeWord (code e.core.pc)).opcode = OP_IN ∧
                            (decodeWord (code e.core.pc)).rs = PORT_UO_OUT ∧
                            (decodeWord (code e.core.pc)).imm8 = CTL_PM_DATA_HI := by
              simp only [Bool.and_eq_true, beq_iff_eq] at hd_re
              exact ⟨hd_re.1.1, hd_re.1.2, hd_re.2⟩
            rcases hd_parts with ⟨hop, hrs, himm⟩
            have hna_self : coreNextAddr e.core inp = e.core.pc := by
              rw [hna_exec]; unfold execNextPc; simp [hop, hrs, himm, OP_IN, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT]
            have hst : (coreStep e.core inp).pc = e.core.pc ∧
                       (coreStep e.core inp).ctl_stall = true ∧
                       (coreStep e.core inp).waiting = false := by
              rw [hinp_eq] at hexw hna_self ⊢
              unfold coreStep
              rw [hexw, hna_self]
              simp [hfv, hhaf, hcsf, hwaf, hop, hrs, himm,
                OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN,
                PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, CTL_PM_DATA_HI]
            rw [hst.1, hst.2.1, hst.2.2]
            exact ⟨hlo, hhi, fun _ => ⟨hlt, rfl⟩, fun h => by cases h⟩
          · have hno_re : corePmRe e.core inp = false := Bool.eq_false_iff.mpr hre
            have hro_w : isReadOnlySramWord (coreExecWord e.core inp) = true := by
              rw [hexw]; exact hro_pc
            have hpost := active_coreStep_post e.core inp (by rw [hinp_eq]) (by rw [hinp_eq])
              hfv hhaf hcsf hwaf hsr hro_w hno_re
            dsimp only at hpost
            rcases hpost with ⟨_, _, hcs', hpc', hwa_cause⟩
            rw [hexw] at hwa_cause
            rw [hpc', hna_exec, hcs']
            have hnin := hnext_in e.core.flag_z
            refine ⟨hnin.1, hnin.2, (fun h => by cases h), ?_⟩
            intro hwa'
            rcases hwa_cause hwa' with h_is_wait | h_is_crcb
            · have hlt := hwait_lt h_is_wait
              simp only [Bool.and_eq_true, beq_iff_eq, bne_iff_ne] at h_is_wait
              have hself : execNextPc e.core.pc (code e.core.pc) e.core.flag_z = e.core.pc := by
                unfold execNextPc; simp [h_is_wait.1, beq_false_of_ne h_is_wait.2]
              rw [hself]; exact hlt
            · have hlt := hcrcb_lt h_is_crcb
              simp only [Bool.and_eq_true, beq_iff_eq] at h_is_crcb
              have hself : execNextPc e.core.pc (code e.core.pc) e.core.flag_z = e.core.pc := by
                unfold execNextPc
                simp [h_is_crcb.1.1, h_is_crcb.1.2, h_is_crcb.2,
                  OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT]
              rw [hself]; exact hlt

/-- L9.C2: Multi-Cycle Two-Engine Synchronous-SRAM + Crossbar Lockstep Bridge —
    From any post-startup state `st` where `st.sup = eth10btConfiguredSup`, Engine 0 is in
    `[11 .. 147]` of `eth_10bt_p`, and Engine 1 is in `[4 .. 140]` of `eth_10bt_n`, `n` cycles
    of the coupled two-engine hardware (`twoEngineRun n st`) preserve `eth10btConfiguredSup`,
    keep `eng0` in exact lockstep with `fwRun memP n st.eng0.core`, keep `eng1` in exact
    lockstep with `fwRun memN n st.eng1.core`, and preserve `eng0.uio_dir = 0`, `eng0.uio_od = 0`,
    `eng1.uio_dir = 0x01`, `eng1.uio_od = 0` — for EVERY `n : Nat`! -/
theorem twoEngineRun_body_lockstep
    (memP memN : Mem256)
    (hcodeP : ∀ a : BitVec 8, a.toNat < 148 → memRead8 memP a = eth10btPWord a)
    (hcodeN : ∀ a : BitVec 8, a.toNat < 141 → memRead8 memN a = eth10btNWord a) :
    ∀ (n : Nat) (st : TwoEngineTopState),
      st.sup = eth10btConfiguredSup →
      st.eng0.sram = memP →
      st.eng1.sram = memN →
      engineInBodyInv 11 147 st.eng0 0x00#8 0x00#8 →
      engineInBodyInv 4 140 st.eng1 0x01#8 0x00#8 →
      let st' := twoEngineRun n st
      st'.sup = eth10btConfiguredSup ∧
      st'.eng0.core = fwRun memP n st.eng0.core ∧
      st'.eng1.core = fwRun memN n st.eng1.core ∧
      st'.eng0.core.uio_dir = 0x00#8 ∧
      st'.eng0.core.uio_od  = 0x00#8 ∧
      st'.eng1.core.uio_dir = 0x01#8 ∧
      st'.eng1.core.uio_od  = 0x00#8
  | 0, st, hsup, _, _, hinv0, hinv1 => by
    exact ⟨hsup, rfl, rfl, hinv0.2.2.1, hinv0.2.2.2.1, hinv1.2.2.1, hinv1.2.2.2.1⟩
  | n + 1, st, hsup, hsram0, hsram1, hinv0, hinv1 => by
    have hcP : ∀ a : BitVec 8, a.toNat ≤ 147 → memRead8 st.eng0.sram a = eth10btPWord a := by
      intro a ha; rw [hsram0]; exact hcodeP a (by omega)
    have hcN : ∀ a : BitVec 8, a.toNat ≤ 140 → memRead8 st.eng1.sram a = eth10btNWord a := by
      intro a ha; rw [hsram1]; exact hcodeN a (by omega)
    have hstep0 := sramShimEngineStep_body_step 11 147 (by decide) eth10btPWord
      eth10btP_body_closed st.eng0 0x00#8 0x00#8 hcP hinv0
    have hstep1 := sramShimEngineStep_body_step 4 140 (by decide) eth10btNWord
      eth10btN_body_closed st.eng1 0x01#8 0x00#8 hcN hinv1
    dsimp only at hstep0 hstep1
    rcases hstep0 with ⟨hwctl0, _, hcore0, hsram0', hinv0'⟩
    rcases hstep1 with ⟨_, _, hcore1, hsram1', hinv1'⟩
    have he1_en : st.sup.eng_run_mask.getLsbD 1 = true := by
      rw [hsup]; decide
    have hsup_next : (twoEngineStep st).sup = eth10btConfiguredSup := by
      dsimp only [twoEngineStep]
      rw [hwctl0, hsup]
      rfl
    have he0_next : (twoEngineStep st).eng0 = sramShimEngineStep st.eng0 true true 0#8 := rfl
    have he1_next : (twoEngineStep st).eng1 = sramShimEngineStep st.eng1 true true 0#8 := by
      dsimp only [twoEngineStep]; rw [he1_en]
    simp only [twoEngineRun, fwRun]
    have hrec := twoEngineRun_body_lockstep memP memN hcodeP hcodeN n (twoEngineStep st)
      hsup_next
      (by rw [he0_next, hsram0', hsram0])
      (by rw [he1_next, hsram1', hsram1])
      (by rw [he0_next]; exact hinv0')
      (by rw [he1_next]; exact hinv1')
    dsimp only at hrec
    rw [he0_next, hcore0, hsram0] at hrec
    rw [he1_next, hcore1, hsram1] at hrec
    exact hrec

/-! ## Part D: Top-Level Crossbar Projection & End-to-End Differential `TD+`/`TD-` Theorems -/

private theorem top_pins_under_configured_sup (st : TwoEngineTopState)
    (hsup : st.sup = eth10btConfiguredSup)
    (hod0 : st.eng0.core.uio_od = 0x00#8)
    (hdir1 : st.eng1.core.uio_dir = 0x01#8)
    (hod1 : st.eng1.core.uio_od = 0x00#8) :
    topTdPlus st = st.eng0.core.port_uo_out.getLsbD 0 ∧
    topTdMinus st = st.eng1.core.port_uio_out.getLsbD 0 ∧
    topTdMinusOe st = true := by
  unfold topTdPlus topTdMinus topTdMinusOe
  rw [hsup, hod0, hdir1, hod1]
  dsimp only [eth10btConfiguredSup, multiUioOut, multiUioOe, padUioOut, padUioOe, crossbarMux]
  simp only [BitVec.getLsbD_or, BitVec.getLsbD_and, BitVec.getLsbD_not,
    show (0 : Nat) < 8 by decide, decide_true, Bool.true_and]
  simp

/-- L9.C3: All-Payload, All-Length Coupled Two-Engine Complementary `TD+`/`TD-` Theorem —
    For ANY pair of 256-word banked SRAM images `(memP, memN)` whose code regions equal
    committed `eth_10bt_p.hex` (`0..147`) and `eth_10bt_n.hex` (`0..140`), ANY shared payload
    table `table : List (BitVec 16)` (`148 + table.length < 256`, `w[15:8] ≠ 0`, `0x0000`
    terminator) placed at `0x94..` in `memP` and `0x8D..` in `memN`, and ANY power-up SRAM
    output latches `(latch0, latch1)`:
    Starting from post-load reset `st0 = twoEngineReset memP memN latch0 latch1` (modeling the
    full 16-cycle `ENG_CTRL` start + Engine 1 `+1` priming + `WAIT 4` phase alignment + 24-cycle
    CRC/table setup), at **EVERY cycle `k < 48 * (table.length + 5)` of the transmitted frame
    body** (cycles `41 .. 40 + 48 * (table.length + 5)` from reset, preamble through 32-bit FCS):
    1. `topTdPlus` (`uo_out[0]`) carries `(manchesterBits (eth10btFrameBits table))[k]`;
    2. `topTdMinus` (`uio_out[0]`) carries the strict opposite `!(topTdPlus)` (`td_n = !td_p`); and
    3. `topTdMinusOe` (`uio_oe[0]`) is `true` (push-pull differential drive enabled on every cycle)! -/
theorem eth10bt_two_engine_complementary_all_payloads
    (memP memN : Mem256) (table : List (BitVec 16))
    (latch0 latch1 : BitVec 16)
    (hcodeP : ∀ a : BitVec 8, a.toNat < 148 → memRead8 memP a = eth10btPWord a)
    (hcodeN : ∀ a : BitVec 8, a.toNat < 141 → memRead8 memN a = eth10btNWord a)
    (hlen : 148 + table.length < 256)
    (htableP : ∀ (i : Nat) (hi : i < table.length),
      memRead8 memP (0x94#8 + BitVec.ofNat 8 i) = table[i])
    (htableN : ∀ (i : Nat) (hi : i < table.length),
      memRead8 memN (0x8D#8 + BitVec.ofNat 8 i) = table[i])
    (htable_nz : ∀ w ∈ table, w.extractLsb' 8 8 ≠ 0#8)
    (htermP : memRead8 memP (0x94#8 + BitVec.ofNat 8 table.length) = 0x0000#16)
    (htermN : memRead8 memN (0x8D#8 + BitVec.ofNat 8 table.length) = 0x0000#16) :
    let st0 := twoEngineReset memP memN latch0 latch1
    let bodyCycles := 48 * (table.length + 5)
    let waveP := manchesterBits (eth10btFrameBits table)
    ∀ (k : Nat) (_ : k < bodyCycles),
      let st_k := twoEngineRun (40 + (k + 1)) st0
      some (topTdPlus st_k) = waveP[k]? ∧
      topTdMinus st_k = !(topTdPlus st_k) ∧
      topTdMinusOe st_k = true := by
  let st0 := twoEngineReset memP memN latch0 latch1
  let st16 := twoEngineRun 16 st0
  have h16 := twoEngine_startup16_phase_lock memP memN latch0 latch1 hcodeP hcodeN
  dsimp only at h16
  rcases h16 with ⟨hsup16, hc0_16, hsh0_16, hsram0_16, hl0_16, hc1_16, hsh1_16, hsram1_16, hl1_16⟩
  have hinv0_16 : engineInBodyInv 11 147 st16.eng0 0x00#8 0x00#8 := by
    dsimp only [st16, st0]
    refine ⟨⟨?_, ?_, ?_, ?_⟩, hsh0_16, ?_, ?_, ?_, ?_, ?_, ?_⟩
    · simp [hc0_16]
    · simp [hc0_16]
    · intro h; rw [hc0_16] at h; cases h
    · rw [hsram0_16, hl0_16, hc0_16]; rfl
    · simp [hc0_16]
    · simp [hc0_16]
    · rw [hc0_16]; decide
    · rw [hc0_16]; decide
    · intro h; rw [hc0_16] at h; cases h
    · intro h; rw [hc0_16] at h; cases h
  have hinv1_16 : engineInBodyInv 4 140 st16.eng1 0x01#8 0x00#8 := by
    dsimp only [st16, st0]
    refine ⟨⟨?_, ?_, ?_, ?_⟩, hsh1_16, ?_, ?_, ?_, ?_, ?_, ?_⟩
    · simp [hc1_16]
    · simp [hc1_16]
    · intro h; rw [hc1_16] at h; cases h
    · rw [hsram1_16, hl1_16, hc1_16]; rfl
    · simp [hc1_16]
    · simp [hc1_16]
    · rw [hc1_16]; decide
    · rw [hc1_16]; decide
    · intro h; rw [hc1_16] at h; cases h
    · intro h; rw [hc1_16] at h; cases h
  -- Engine 0 waveform from `st16.eng0.core` (`24` setup + `bodyCycles` frame body)
  have hsetupP := prologue_setup24 memP
    0x03#8 0#8 0#8 0#8 1#8 0#8 0#8 0#8 0#8 0#2 false false 0#5 false false 0#2 0#32 0#32
    hcodeP st16.eng0.core hc0_16
  have hbodyP := payload_loop memP hcodeP table 0x55#8 0#8 0x94#8 0#8 0#8 0#8 1#8
    0x26B6A4C8#32 0#2 false false (fwRun memP 24 st16.eng0.core)
    hlen htableP htable_nz htermP (by rw [hsetupP.1, hc0_16]; rfl)
  -- Engine 1 waveform from `st16.eng1.core` (`24` setup + `bodyCycles` frame body)
  have hsetupN := n_prologue_setup24 memN 0x01#8 0#8 0#8 0#8 0x01#8 0x00#8 0#8 hcodeN
    st16.eng1.core hc1_16
  have hlenN : (0x8D#8 : BitVec 8).toNat + table.length < 256 := by
    change 141 + table.length < 256; omega
  have hbodyN := n_payload_loop memN hcodeN table 0x55#8 0#8 0x8D#8 0#8 0x01#8 0x00#8 0#8 0#8 0#8
    0x26B6A4C8#32 0#2 false false (fwRun memN 24 st16.eng1.core)
    hlenN htableN htable_nz htermN hsetupN.1
  dsimp only at hbodyP hbodyN ⊢
  intro k hk
  have hsplit : 40 + (k + 1) = 16 + (24 + (k + 1)) := by omega
  have hlock := twoEngineRun_body_lockstep memP memN hcodeP hcodeN (24 + (k + 1)) st16
    hsup16 hsram0_16 hsram1_16 hinv0_16 hinv1_16
  dsimp only at hlock
  rcases hlock with ⟨hsup_k, hc0_k, hc1_k, _, hod0_k, hdir1_k, hod1_k⟩
  have hst_eq : twoEngineRun (40 + (k + 1)) st0 = twoEngineRun (24 + (k + 1)) st16 := by
    rw [hsplit, twoEngineRun_add]
  have hpins := top_pins_under_configured_sup (twoEngineRun (24 + (k + 1)) st16)
    hsup_k hod0_k hdir1_k hod1_k
  rw [hst_eq]
  -- Extract cycle `k` from `fwLine` (Engine 0) and `fwUioLine` (Engine 1)
  have hlineP_elem :
      (fwLine memP (48 * (table.length + 5)) (fwRun memP 24 st16.eng0.core))[k]? =
      some ((fwRun memP (24 + (k + 1)) st16.eng0.core).port_uo_out.getLsbD 0) := by
    unfold fwLine
    rw [List.getElem?_map, List.getElem?_range hk, Option.map_some, ← fwRun_add]
  have hlineN_elem :
      (fwUioLine memN (48 * (table.length + 5)) (fwRun memN 24 st16.eng1.core))[k]? =
      some ((fwRun memN (24 + (k + 1)) st16.eng1.core).port_uio_out.getLsbD 0) := by
    unfold fwUioLine
    rw [List.getElem?_map, List.getElem?_range hk, Option.map_some, ← fwRun_add]
  have hwaveP_eq : fwLine memP (48 * (table.length + 5)) (fwRun memP 24 st16.eng0.core) =
      manchesterBits (eth10btFrameBits table) := hbodyP.2
  have hwaveN_eq : fwUioLine memN (48 * (table.length + 5)) (fwRun memN 24 st16.eng1.core) =
      (manchesterBits (eth10btFrameBits table)).map Bool.not := by
    rw [hbodyN.2, manchesterBitsBar_eq_map_not]; rfl
  rw [hwaveP_eq] at hlineP_elem
  rw [hwaveN_eq, List.getElem?_map, hlineP_elem, Option.map_some] at hlineN_elem
  have htdP : topTdPlus (twoEngineRun (24 + (k + 1)) st16) =
      (fwRun memP (24 + (k + 1)) st16.eng0.core).port_uo_out.getLsbD 0 := by
    rw [hpins.1, hc0_k]
  have htdN : topTdMinus (twoEngineRun (24 + (k + 1)) st16) =
      (fwRun memN (24 + (k + 1)) st16.eng1.core).port_uio_out.getLsbD 0 := by
    rw [hpins.2.1, hc1_k]
  have hcomp : (fwRun memN (24 + (k + 1)) st16.eng1.core).port_uio_out.getLsbD 0 =
      !((fwRun memP (24 + (k + 1)) st16.eng0.core).port_uo_out.getLsbD 0) := by
    exact (Option.some.inj hlineN_elem).symm
  refine ⟨?_, ?_, hpins.2.2⟩
  · rw [htdP, ← hlineP_elem]
  · rw [htdN, htdP, hcomp]

/-- The committed `eth_10bt_n.hex` image as a 256-word `Mem256`. -/
def eth10btNMem (a : Fin 256) : BitVec 16 :=
  eth10btNWord (BitVec.ofNat 8 a.val)

private theorem memRead8_eth10btPMem_c (a : BitVec 8) :
    memRead8 eth10btPMem a = eth10btPWord a := by
  simp only [memRead8, eth10btPMem]
  congr 1; apply BitVec.eq_of_toNat_eq; simp

private theorem memRead8_eth10btNMem_c (a : BitVec 8) :
    memRead8 eth10btNMem a = eth10btNWord a := by
  simp only [memRead8, eth10btNMem]
  congr 1; apply BitVec.eq_of_toNat_eq; simp

/-- L9.C4: Concrete Instantiation on Committed `(eth_10bt_p.hex, eth_10bt_n.hex)` Pair —
    Starting from post-load reset on the two committed 10BASE-T images (`67` payload table words,
    `3,456` frame-body cycles = `576` bits, for ANY power-up SRAM latches `latch0, latch1`),
    `TD-` (`uio_out[0]`, `uio_oe[0] = true`) is strictly opposite to `TD+` (`uo_out[0]`) on
    every single cycle `k < 3456` of the transmitted frame! -/
theorem eth10bt_committed_images_complementary_frame (latch0 latch1 : BitVec 16) :
    let st0 := twoEngineReset eth10btPMem eth10btNMem latch0 latch1
    let waveP := manchesterBits (eth10btFrameBits committedEth10btPTable)
    ∀ (k : Nat) (_ : k < 3456),
      let st_k := twoEngineRun (40 + (k + 1)) st0
      some (topTdPlus st_k) = waveP[k]? ∧
      topTdMinus st_k = !(topTdPlus st_k) ∧
      topTdMinusOe st_k = true := by
  have hlen67 : committedEth10btPTable.length = 67 := by simp [committedEth10btPTable]
  have hcodeP : ∀ a : BitVec 8, a.toNat < 148 → memRead8 eth10btPMem a = eth10btPWord a :=
    fun a _ => memRead8_eth10btPMem_c a
  have hcodeN : ∀ a : BitVec 8, a.toNat < 141 → memRead8 eth10btNMem a = eth10btNWord a :=
    fun a _ => memRead8_eth10btNMem_c a
  have hbound : 148 + committedEth10btPTable.length < 256 := by rw [hlen67]; decide
  have htable_eq_all :
      (List.range 67).all (fun i =>
        eth10btNWord (BitVec.ofNat 8 (141 + i)) == eth10btPWord (BitVec.ofNat 8 (148 + i))) = true :=
    rfl
  have hmemP : ∀ (i : Nat) (hi : i < committedEth10btPTable.length),
      memRead8 eth10btPMem (0x94#8 + BitVec.ofNat 8 i) = committedEth10btPTable[i] := by
    intro i hi
    rw [memRead8_eth10btPMem_c]
    simp only [committedEth10btPTable, List.getElem_map, List.getElem_range]
    congr 1; rw [hlen67] at hi
    apply BitVec.eq_of_toNat_eq
    have hlt : 148 + i < 256 := by omega
    simp [BitVec.toNat_add, BitVec.toNat_ofNat, Nat.mod_eq_of_lt hlt]
  have hmemN : ∀ (i : Nat) (hi : i < committedEth10btPTable.length),
      memRead8 eth10btNMem (0x8D#8 + BitVec.ofNat 8 i) = committedEth10btPTable[i] := by
    intro i hi
    rw [memRead8_eth10btNMem_c]
    simp only [committedEth10btPTable, List.getElem_map, List.getElem_range]
    rw [hlen67] at hi
    have hlt : 141 + i < 256 := by omega
    have haddr : 0x8D#8 + BitVec.ofNat 8 i = BitVec.ofNat 8 (141 + i) := by
      apply BitVec.eq_of_toNat_eq
      simp [BitVec.toNat_add, BitVec.toNat_ofNat, Nat.mod_eq_of_lt hlt]
    rw [haddr]
    have hrow := List.all_eq_true.mp htable_eq_all i (List.mem_range.mpr hi)
    exact beq_iff_eq.mp hrow
  have hnz_all : committedEth10btPTable.all (fun w => w.extractLsb' 8 8 != 0#8) = true := rfl
  have hnz : ∀ w ∈ committedEth10btPTable, w.extractLsb' 8 8 ≠ 0#8 :=
    fun w hw => bne_iff_ne.mp (List.all_eq_true.mp hnz_all w hw)
  have htermP : memRead8 eth10btPMem (0x94#8 + BitVec.ofNat 8 committedEth10btPTable.length) = 0x0000#16 := by
    rw [hlen67, memRead8_eth10btPMem_c]; rfl
  have htermN : memRead8 eth10btNMem (0x8D#8 + BitVec.ofNat 8 committedEth10btPTable.length) = 0x0000#16 := by
    rw [hlen67, memRead8_eth10btNMem_c]; rfl
  have hmain := eth10bt_two_engine_complementary_all_payloads eth10btPMem eth10btNMem
    committedEth10btPTable latch0 latch1
    hcodeP hcodeN hbound hmemP hmemN hnz htermP htermN
  dsimp only at hmain ⊢
  rw [hlen67] at hmain
  exact hmain

end Layer9Eth10btComplement
