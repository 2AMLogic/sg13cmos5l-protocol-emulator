-- SPDX-License-Identifier: Apache-2.0
/-
  formal/lean/Layer9FirmwareTiming.lean

  Layer 9 (Epic #880, Phase 1): program-level timing theorems for shipped
  firmware. The committed 10BASE-T transmit program `eth_10bt_p.hex` keeps
  TD+ on a 3-cycle half-bit grid with a transition in the middle of every bit,
  for every payload byte.
-/

import lean.Layer1Isa
import lean.Layer2LatencyLoad
import lean.Layer3FetchAhead
import lean.Layer4Primitives
import lean.Layer9Eth10btImage

namespace Layer9FirmwareTiming

open Layer1Isa Layer2LatencyLoad Layer3FetchAhead Layer4Primitives Layer9Eth10btImage

/-! ## Execution model -/

/-- One ideal-machine cycle of a program in `mem` with quiescent pin inputs (`ui = uio = 0`, `pm_crc = 0`). -/
def fwStep (mem : Mem256) (s : CoreState) : CoreState :=
  asyncIdealStep mem s 0#8 0#8 0#16

/-- `t` consecutive cycles. -/
def fwRun (mem : Mem256) : Nat → CoreState → CoreState
  | 0, s => s
  | t + 1, s => fwRun mem t (fwStep mem s)

/-- TD+ line level (`port_uo_out` bit 0) after cycles `1 .. t`. -/
def fwLine (mem : Mem256) (t : Nat) (s : CoreState) : List Bool :=
  (List.range t).map (fun k => (fwRun mem (k + 1) s).port_uo_out.getLsbD 0)

/-- `0xFF` as the all-ones vector. -/
theorem ff8_eq_allOnes : (0xFF#8 : BitVec 8) = BitVec.allOnes 8 := by
  apply BitVec.eq_of_toNat_eq
  simp

/-! ## The five straight-line chunks of the transmit loop -/

section

set_option linter.unusedSimpArgs false
set_option maxHeartbeats 4000000
/-- `octet_loop` (`0x23..0x28`), 6 cycles: bit 7 of the octet whose top bit is `x`. The line
carries `q` for 3 cycles and `x` for 3 cycles, then `R0`/`R1` become the next octet `y` and
its complement, `R2 = y`, the PC returns to `octet_bit0` and P1 absorbs bit `x`. -/
theorem tail7 (mem : Mem256) (x q y : BitVec 8) (c : BitVec 32) (a p pmh pml wc : BitVec 8) (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (hq : q.getLsbD 0 = !(x.getLsbD 0))
    (s : CoreState) (hs : s = { coreResetState with fetch_valid := true, pc := 0x23#8, regs := ⟨x, q, y, 0xFF#8⟩, wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true, crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2, port_uo_out := p, flag_z := fz, flag_c := fc, pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    fwRun mem 6 s = { s with pc := 0x29#8, regs := ⟨y, y ^^^ 0xFF#8, y, 0xFF#8⟩, port_uo_out := x, flag_z := ((y ^^^ 0xFF#8) == 0#8), crc_state := p1Step c 0xEDB88320#32 0x1F#5 true (x.getLsbD 0) } ∧
    fwLine mem 6 s = [!(x.getLsbD 0), !(x.getLsbD 0), !(x.getLsbD 0), x.getLsbD 0, x.getLsbD 0, x.getLsbD 0] := by
  have w23 : memRead8 mem 0x23#8 = 0xA600#16 := hcode _ (by decide)
  have w24 : memRead8 mem 0x24#8 = 0xA013#16 := hcode _ (by decide)
  have w25 : memRead8 mem 0x25#8 = 0x2600#16 := hcode _ (by decide)
  have w26 : memRead8 mem 0x26#8 = 0xA200#16 := hcode _ (by decide)
  have w27 : memRead8 mem 0x27#8 = 0x2200#16 := hcode _ (by decide)
  have w28 : memRead8 mem 0x28#8 = 0x7700#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1
  have c1 := h1
  simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1
  rw [w23] at c1
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c1
  generalize h2 : fwStep mem s1 = s2
  have c2 := h2
  simp only [fwStep, asyncIdealStep] at c2
  rw [← c1, w24] at c2
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c2
  generalize h3 : fwStep mem s2 = s3
  have c3 := h3
  simp only [fwStep, asyncIdealStep] at c3
  rw [← c2, w25] at c3
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c3
  generalize h4 : fwStep mem s3 = s4
  have c4 := h4
  simp only [fwStep, asyncIdealStep] at c4
  rw [← c3, w26] at c4
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c4
  generalize h5 : fwStep mem s4 = s5
  have c5 := h5
  simp only [fwStep, asyncIdealStep] at c5
  rw [← c4, w27] at c5
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c5
  generalize h6 : fwStep mem s5 = s6
  have c6 := h6
  simp only [fwStep, asyncIdealStep] at c6
  rw [← c5, w28] at c6
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c6
  refine ⟨?_, ?_⟩
  · rw [← c6]; subst hs; try rfl
  · simp only [fwLine, fwRun, h1, h2, h3, h4, h5, h6, List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd, List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3, ← c4, ← c5, ← c6, hq]
    try simp
/-- `octet_bit0` (`0x29..0x51`), 42 cycles: bits 0..6 of octet `u`, for EVERY `u`. The line
carries `!u_j` then `u_j` for 3 cycles each (`j = 0..6`), the 2-cycle `PM_DATA_HI` read latches
the table word `w` at `pm_addr_r`, the PC leaves for `0x52` iff `w`'s high byte is zero, and P1
absorbs `u`'s low 7 bits. -/
theorem head7 (mem : Mem256) (u r2 : BitVec 8) (w : BitVec 16) (c : BitVec 32) (a p pmh pml wc : BitVec 8) (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (hm : memRead8 mem a = w)
    (s : CoreState) (hs : s = { coreResetState with fetch_valid := true, pc := 0x29#8, regs := ⟨u, u ^^^ 0xFF#8, r2, 0xFF#8⟩, wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true, crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2, port_uo_out := p, flag_z := fz, flag_c := fc, pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    fwRun mem 42 s = { s with pc := if w.extractLsb' 8 8 = 0#8 then 0x52#8 else 0x23#8, regs := ⟨u >>> 7, (u ^^^ 0xFF#8) >>> 7, w.extractLsb' 0 8, 0xFF#8⟩, pm_addr_r := a + 1#8, pm_lo := w.extractLsb' 0 8, stall_rd := 0b10#2, flag_z := (w.extractLsb' 8 8 == 0#8), flag_c := u.getLsbD 6, port_uo_out := u >>> 6, crc_state := p1Steps c 0xEDB88320#32 0x1F#5 true [u.getLsbD 0, u.getLsbD 1, u.getLsbD 2, u.getLsbD 3, u.getLsbD 4, u.getLsbD 5, u.getLsbD 6] } ∧
    fwLine mem 42 s = [!(u.getLsbD 0), !(u.getLsbD 0), !(u.getLsbD 0), u.getLsbD 0, u.getLsbD 0, u.getLsbD 0, !(u.getLsbD 1), !(u.getLsbD 1), !(u.getLsbD 1), u.getLsbD 1, u.getLsbD 1, u.getLsbD 1, !(u.getLsbD 2), !(u.getLsbD 2), !(u.getLsbD 2), u.getLsbD 2, u.getLsbD 2, u.getLsbD 2, !(u.getLsbD 3), !(u.getLsbD 3), !(u.getLsbD 3), u.getLsbD 3, u.getLsbD 3, u.getLsbD 3, !(u.getLsbD 4), !(u.getLsbD 4), !(u.getLsbD 4), u.getLsbD 4, u.getLsbD 4, u.getLsbD 4, !(u.getLsbD 5), !(u.getLsbD 5), !(u.getLsbD 5), u.getLsbD 5, u.getLsbD 5, u.getLsbD 5, !(u.getLsbD 6), !(u.getLsbD 6), !(u.getLsbD 6), u.getLsbD 6, u.getLsbD 6, u.getLsbD 6] := by
  have w29 : memRead8 mem 0x29#8 = 0xA600#16 := hcode _ (by decide)
  have w2A : memRead8 mem 0x2A#8 = 0xA013#16 := hcode _ (by decide)
  have w2B : memRead8 mem 0x2B#8 = 0x8400#16 := hcode _ (by decide)
  have w2C := hcode 0x2C#8 (by decide)
  simp [eth10btPWord, -memRead8] at w2C
  have w2D : memRead8 mem 0x2D#8 = 0x9A03#16 := hcode _ (by decide)
  have w2E : memRead8 mem 0x2E#8 = 0xA600#16 := hcode _ (by decide)
  have w2F : memRead8 mem 0x2F#8 = 0x8000#16 := hcode _ (by decide)
  have w30 : memRead8 mem 0x30#8 = 0xA013#16 := hcode _ (by decide)
  have w31 : memRead8 mem 0x31#8 = 0xA200#16 := hcode _ (by decide)
  have w32 : memRead8 mem 0x32#8 = 0x8400#16 := hcode _ (by decide)
  have w33 : memRead8 mem 0x33#8 = 0x8000#16 := hcode _ (by decide)
  have w34 : memRead8 mem 0x34#8 = 0xA600#16 := hcode _ (by decide)
  have w35 : memRead8 mem 0x35#8 = 0xA013#16 := hcode _ (by decide)
  have w36 : memRead8 mem 0x36#8 = 0x8400#16 := hcode _ (by decide)
  have w37 : memRead8 mem 0x37#8 = 0xA200#16 := hcode _ (by decide)
  have w38 : memRead8 mem 0x38#8 = 0x8000#16 := hcode _ (by decide)
  have w39 : memRead8 mem 0x39#8 = 0x5A00#16 := hcode _ (by decide)
  have w3A : memRead8 mem 0x3A#8 = 0xA600#16 := hcode _ (by decide)
  have w3B : memRead8 mem 0x3B#8 = 0xA013#16 := hcode _ (by decide)
  have w3C : memRead8 mem 0x3C#8 = 0x8400#16 := hcode _ (by decide)
  have w3D : memRead8 mem 0x3D#8 = 0xA200#16 := hcode _ (by decide)
  have w3E : memRead8 mem 0x3E#8 = 0x8000#16 := hcode _ (by decide)
  have w3F : memRead8 mem 0x3F#8 = 0x9A04#16 := hcode _ (by decide)
  have w40 : memRead8 mem 0x40#8 = 0xA600#16 := hcode _ (by decide)
  have w41 : memRead8 mem 0x41#8 = 0xA013#16 := hcode _ (by decide)
  have w42 : memRead8 mem 0x42#8 = 0x8400#16 := hcode _ (by decide)
  have w43 : memRead8 mem 0x43#8 = 0xA200#16 := hcode _ (by decide)
  have w44 : memRead8 mem 0x44#8 = 0x8000#16 := hcode _ (by decide)
  have w45 := hcode 0x45#8 (by decide)
  simp [eth10btPWord, -memRead8] at w45
  have w46 : memRead8 mem 0x46#8 = 0xA600#16 := hcode _ (by decide)
  have w47 : memRead8 mem 0x47#8 = 0xA013#16 := hcode _ (by decide)
  have w48 : memRead8 mem 0x48#8 = 0x8400#16 := hcode _ (by decide)
  have w49 : memRead8 mem 0x49#8 = 0xA200#16 := hcode _ (by decide)
  have w4A : memRead8 mem 0x4A#8 = 0x8000#16 := hcode _ (by decide)
  have w4B : memRead8 mem 0x4B#8 = 0x0000#16 := hcode _ (by decide)
  have w4C : memRead8 mem 0x4C#8 = 0xA600#16 := hcode _ (by decide)
  have w4D : memRead8 mem 0x4D#8 = 0xA013#16 := hcode _ (by decide)
  have w4E : memRead8 mem 0x4E#8 = 0x8400#16 := hcode _ (by decide)
  have w4F : memRead8 mem 0x4F#8 = 0xA200#16 := hcode _ (by decide)
  have w50 : memRead8 mem 0x50#8 = 0x8000#16 := hcode _ (by decide)
  have w51 : memRead8 mem 0x51#8 = 0xE023#16 := hcode _ (by decide)
  have hmw : memRead8 mem a = w := hm
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1
  have c1 := h1
  simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1
  rw [w29] at c1
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c1
  generalize h2 : fwStep mem s1 = s2
  have c2 := h2
  simp only [fwStep, asyncIdealStep] at c2
  rw [← c1, w2A] at c2
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c2
  generalize h3 : fwStep mem s2 = s3
  have c3 := h3
  simp only [fwStep, asyncIdealStep] at c3
  rw [← c2, w2B] at c3
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c3
  generalize h4 : fwStep mem s3 = s4
  have c4 := h4
  simp only [fwStep, asyncIdealStep] at c4
  rw [← c3, w2C] at c4
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c4
  have midbit : s4.port_uo_out.getLsbD 0 = u.getLsbD 0 := by
    exact congrArg (fun st : CoreState => st.port_uo_out.getLsbD 0) c4.symm -- proof-obligation: td-plus-midbit
  generalize h5 : fwStep mem s4 = s5
  have c5 := h5
  simp only [fwStep, asyncIdealStep] at c5
  rw [← c4, w2D] at c5
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c5
  generalize h6 : fwStep mem s5 = s6
  have c6 := h6
  simp only [fwStep, asyncIdealStep] at c6
  rw [← c5, hmw] at c6
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c6
  generalize h7 : fwStep mem s6 = s7
  have c7 := h7
  simp only [fwStep, asyncIdealStep] at c7
  rw [← c6, w2E] at c7
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c7
  generalize h8 : fwStep mem s7 = s8
  have c8 := h8
  simp only [fwStep, asyncIdealStep] at c8
  rw [← c7, w2F] at c8
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c8
  generalize h9 : fwStep mem s8 = s9
  have c9 := h9
  simp only [fwStep, asyncIdealStep] at c9
  rw [← c8, w30] at c9
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c9
  generalize h10 : fwStep mem s9 = s10
  have c10 := h10
  simp only [fwStep, asyncIdealStep] at c10
  rw [← c9, w31] at c10
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c10
  generalize h11 : fwStep mem s10 = s11
  have c11 := h11
  simp only [fwStep, asyncIdealStep] at c11
  rw [← c10, w32] at c11
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c11
  generalize h12 : fwStep mem s11 = s12
  have c12 := h12
  simp only [fwStep, asyncIdealStep] at c12
  rw [← c11, w33] at c12
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c12
  generalize h13 : fwStep mem s12 = s13
  have c13 := h13
  simp only [fwStep, asyncIdealStep] at c13
  rw [← c12, w34] at c13
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c13
  generalize h14 : fwStep mem s13 = s14
  have c14 := h14
  simp only [fwStep, asyncIdealStep] at c14
  rw [← c13, w35] at c14
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c14
  generalize h15 : fwStep mem s14 = s15
  have c15 := h15
  simp only [fwStep, asyncIdealStep] at c15
  rw [← c14, w36] at c15
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c15
  generalize h16 : fwStep mem s15 = s16
  have c16 := h16
  simp only [fwStep, asyncIdealStep] at c16
  rw [← c15, w37] at c16
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c16
  generalize h17 : fwStep mem s16 = s17
  have c17 := h17
  simp only [fwStep, asyncIdealStep] at c17
  rw [← c16, w38] at c17
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c17
  generalize h18 : fwStep mem s17 = s18
  have c18 := h18
  simp only [fwStep, asyncIdealStep] at c18
  rw [← c17, w39] at c18
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c18
  generalize h19 : fwStep mem s18 = s19
  have c19 := h19
  simp only [fwStep, asyncIdealStep] at c19
  rw [← c18, w3A] at c19
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c19
  generalize h20 : fwStep mem s19 = s20
  have c20 := h20
  simp only [fwStep, asyncIdealStep] at c20
  rw [← c19, w3B] at c20
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c20
  generalize h21 : fwStep mem s20 = s21
  have c21 := h21
  simp only [fwStep, asyncIdealStep] at c21
  rw [← c20, w3C] at c21
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c21
  generalize h22 : fwStep mem s21 = s22
  have c22 := h22
  simp only [fwStep, asyncIdealStep] at c22
  rw [← c21, w3D] at c22
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c22
  generalize h23 : fwStep mem s22 = s23
  have c23 := h23
  simp only [fwStep, asyncIdealStep] at c23
  rw [← c22, w3E] at c23
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c23
  generalize h24 : fwStep mem s23 = s24
  have c24 := h24
  simp only [fwStep, asyncIdealStep] at c24
  rw [← c23, w3F] at c24
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c24
  generalize h25 : fwStep mem s24 = s25
  have c25 := h25
  simp only [fwStep, asyncIdealStep] at c25
  rw [← c24, w40] at c25
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c25
  generalize h26 : fwStep mem s25 = s26
  have c26 := h26
  simp only [fwStep, asyncIdealStep] at c26
  rw [← c25, w41] at c26
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c26
  generalize h27 : fwStep mem s26 = s27
  have c27 := h27
  simp only [fwStep, asyncIdealStep] at c27
  rw [← c26, w42] at c27
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c27
  generalize h28 : fwStep mem s27 = s28
  have c28 := h28
  simp only [fwStep, asyncIdealStep] at c28
  rw [← c27, w43] at c28
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c28
  generalize h29 : fwStep mem s28 = s29
  have c29 := h29
  simp only [fwStep, asyncIdealStep] at c29
  rw [← c28, w44] at c29
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c29
  generalize h30 : fwStep mem s29 = s30
  have c30 := h30
  simp [← c29, fwStep, asyncIdealStep, -memRead8, w45, coreStep, coreNextAddr, coreExecWord,
    coreFetchRom, coreExecuting, decodeWord, OP_NOP, OP_WAIT, OP_LDI, OP_MOV, OP_ADD, OP_SUB,
    OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT] at c30
  -- The next bit's first instruction is ready after one clock.
  have nextPC : s30.pc = 0x46#8 := by
    rewrite [← c30]
    rfl -- proof-obligation: td-plus-halfbit
  generalize h31 : fwStep mem s30 = s31
  have c31 := h31
  simp only [fwStep, asyncIdealStep, nextPC] at c31
  rw [← c30, w46] at c31
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c31
  generalize h32 : fwStep mem s31 = s32
  have c32 := h32
  simp only [fwStep, asyncIdealStep] at c32
  rw [← c31, w47] at c32
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c32
  generalize h33 : fwStep mem s32 = s33
  have c33 := h33
  simp only [fwStep, asyncIdealStep] at c33
  rw [← c32, w48] at c33
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c33
  generalize h34 : fwStep mem s33 = s34
  have c34 := h34
  simp only [fwStep, asyncIdealStep] at c34
  rw [← c33, w49] at c34
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c34
  generalize h35 : fwStep mem s34 = s35
  have c35 := h35
  simp only [fwStep, asyncIdealStep] at c35
  rw [← c34, w4A] at c35
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c35
  generalize h36 : fwStep mem s35 = s36
  have c36 := h36
  simp only [fwStep, asyncIdealStep] at c36
  rw [← c35, w4B] at c36
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c36
  generalize h37 : fwStep mem s36 = s37
  have c37 := h37
  simp only [fwStep, asyncIdealStep] at c37
  rw [← c36, w4C] at c37
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c37
  generalize h38 : fwStep mem s37 = s38
  have c38 := h38
  simp only [fwStep, asyncIdealStep] at c38
  rw [← c37, w4D] at c38
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c38
  generalize h39 : fwStep mem s38 = s39
  have c39 := h39
  simp only [fwStep, asyncIdealStep] at c39
  rw [← c38, w4E] at c39
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c39
  generalize h40 : fwStep mem s39 = s40
  have c40 := h40
  simp only [fwStep, asyncIdealStep] at c40
  rw [← c39, w4F] at c40
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c40
  generalize h41 : fwStep mem s40 = s41
  have c41 := h41
  simp only [fwStep, asyncIdealStep] at c41
  rw [← c40, w50] at c41
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c41
  generalize h42 : fwStep mem s41 = s42
  have c42 := h42
  simp only [fwStep, asyncIdealStep] at c42
  rw [← c41, w51] at c42
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c42
  refine ⟨?_, ?_⟩
  · rw [← c42]; subst hs; try rfl
  · simp only [fwLine, fwRun, h1, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11, h12, h13, h14, h15, h16, h17, h18, h19, h20, h21, h22, h23, h24, h25, h26, h27, h28, h29, h30, h31, h32, h33, h34, h35, h36, h37, h38, h39, h40, h41, h42, List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd, List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3, midbit, ← c5, ← c6, ← c7, ← c8, ← c9, ← c10, ← c11, ← c12, ← c13, ← c14, ← c15, ← c16, ← c17, ← c18, ← c19, ← c20, ← c21, ← c22, ← c23, ← c24, ← c25, ← c26, ← c27, ← c28, ← c29, ← c30, ← c31, ← c32, ← c33, ← c34, ← c35, ← c36, ← c37, ← c38, ← c39, ← c40, ← c41, ← c42]
    try simp
/-- `0x52..0x54`, 3 cycles: first half-bit of the frame's last bit and the first `CRC_NEXT`
byte (`crc_ptr = 0`). -/
theorem fcs_head (mem : Mem256) (x q r2 : BitVec 8) (c : BitVec 32) (a p pmh pml wc : BitVec 8) (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (hq : q.getLsbD 0 = !(x.getLsbD 0))
    (s : CoreState) (hs : s = { coreResetState with fetch_valid := true, pc := 0x52#8, regs := ⟨x, q, r2, 0xFF#8⟩, wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true, crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2, port_uo_out := p, flag_z := fz, flag_c := fc, pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    fwRun mem 3 s = { s with pc := 0x55#8, regs := ⟨x, getByte32 (p1Step c 0xEDB88320#32 0x1F#5 true (x.getLsbD 0)) 0#2 &&& 0xFF#8, r2, 0xFF#8⟩, port_uo_out := q, crc_state := p1Step c 0xEDB88320#32 0x1F#5 true (x.getLsbD 0), crc_ptr := 1#2 } ∧
    fwLine mem 3 s = [!(x.getLsbD 0), !(x.getLsbD 0), !(x.getLsbD 0)] := by
  have w52 : memRead8 mem 0x52#8 = 0xA600#16 := hcode _ (by decide)
  have w53 : memRead8 mem 0x53#8 = 0xA013#16 := hcode _ (by decide)
  have w54 : memRead8 mem 0x54#8 = 0x9615#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1
  have c1 := h1
  simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1
  rw [w52] at c1
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c1
  generalize h2 : fwStep mem s1 = s2
  have c2 := h2
  simp only [fwStep, asyncIdealStep] at c2
  rw [← c1, w53] at c2
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c2
  generalize h3 : fwStep mem s2 = s3
  have c3 := h3
  simp only [fwStep, asyncIdealStep] at c3
  rw [← c2, w54] at c3
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c3
  refine ⟨?_, ?_⟩
  · rw [← c3]; subst hs; try rfl
  · simp only [fwLine, fwRun, h1, h2, h3, List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd, List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3, hq]
    try simp
/-- `0x85..0x87`, 3 cycles: the second half-bit of the frame's last bit (`TP_IDL` begins). -/
theorem fcs_end (mem : Mem256) (x b r : BitVec 8) (c : BitVec 32) (pt : BitVec 2) (a p pmh pml wc : BitVec 8) (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (s : CoreState) (hs : s = { coreResetState with fetch_valid := true, pc := 0x85#8, regs := ⟨x, b, r, 0xFF#8⟩, wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true, crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := pt, port_uo_out := p, flag_z := fz, flag_c := fc, pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    fwRun mem 3 s = { s with pc := 0x88#8, regs := ⟨1#8, b, r, 0xFF#8⟩, port_uo_out := x } ∧
    fwLine mem 3 s = [x.getLsbD 0, x.getLsbD 0, x.getLsbD 0] := by
  have w85 : memRead8 mem 0x85#8 = 0xA200#16 := hcode _ (by decide)
  have w86 : memRead8 mem 0x86#8 = 0x1001#16 := hcode _ (by decide)
  have w87 : memRead8 mem 0x87#8 = 0x0000#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1
  have c1 := h1
  simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1
  rw [w85] at c1
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c1
  generalize h2 : fwStep mem s1 = s2
  have c2 := h2
  simp only [fwStep, asyncIdealStep] at c2
  rw [← c1, w86] at c2
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c2
  generalize h3 : fwStep mem s2 = s3
  have c3 := h3
  simp only [fwStep, asyncIdealStep] at c3
  rw [← c2, w87] at c3
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c3
  refine ⟨?_, ?_⟩
  · rw [← c3]; subst hs; try rfl
  · simp only [fwLine, fwRun, h1, h2, h3, List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd, List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3]
    try simp
end

/-! ## Trajectory Composition & 60 MHz Manchester Grid Algebra -/

/-- `fwRun` composes additively across consecutive cycle horizons `t1 + t2`. -/
theorem fwRun_add (mem : Mem256) : ∀ (t1 t2 : Nat) (s : CoreState),
    fwRun mem (t1 + t2) s = fwRun mem t2 (fwRun mem t1 s)
  | 0, t2, s => by simp [fwRun]
  | t1 + 1, t2, s => by
    rw [Nat.succ_add]
    exact fwRun_add mem t1 t2 (fwStep mem s)

/-- `fwLine` concatenates across consecutive cycle horizons `t1 + t2`. -/
theorem fwLine_add (mem : Mem256) (t1 t2 : Nat) (s : CoreState) :
    fwLine mem (t1 + t2) s = fwLine mem t1 s ++ fwLine mem t2 (fwRun mem t1 s) := by
  simp only [fwLine, List.range_add, List.map_append, List.map_map]
  congr 1
  apply List.map_congr_left
  intro k _
  show (fwRun mem ((t1 + k) + 1) s).port_uo_out.getLsbD 0 =
       (fwRun mem (k + 1) (fwRun mem t1 s)).port_uo_out.getLsbD 0
  rw [Nat.add_assoc, fwRun_add]

/-- 6-cycle 10BASE-T Manchester encoding of one bit `b` at 60 MHz (`3` cycles `!b`, `3` cycles `b`). -/
def manchesterBit (b : Bool) : List Bool :=
  [!b, !b, !b, b, b, b]

/-- 48-cycle LSB-first Manchester encoding of one 8-bit octet `u`. -/
def manchesterByte (u : BitVec 8) : List Bool :=
  manchesterBit (u.getLsbD 0) ++ manchesterBit (u.getLsbD 1) ++
  manchesterBit (u.getLsbD 2) ++ manchesterBit (u.getLsbD 3) ++
  manchesterBit (u.getLsbD 4) ++ manchesterBit (u.getLsbD 5) ++
  manchesterBit (u.getLsbD 6) ++ manchesterBit (u.getLsbD 7)

/-- Complete 60 MHz Manchester waveform for an arbitrary sequence of bits `bs`. -/
def manchesterBits : List Bool → List Bool
  | [] => []
  | b :: bs => manchesterBit b ++ manchesterBits bs

/-- LSB-first bit list for a sequence of octets. -/
def bytesBitsLsb : List (BitVec 8) → List Bool
  | [] => []
  | u :: us => byteBits true u ++ bytesBitsLsb us

theorem manchesterBits_length (bs : List Bool) :
    (manchesterBits bs).length = 6 * bs.length := by
  induction bs with
  | nil => rfl
  | cons b rest ih =>
    simp only [manchesterBits, manchesterBit, List.length_append, List.length_cons, List.length_nil, ih]
    omega

theorem manchesterBits_append (bs1 bs2 : List Bool) :
    manchesterBits (bs1 ++ bs2) = manchesterBits bs1 ++ manchesterBits bs2 := by
  induction bs1 with
  | nil => rfl
  | cons b rest ih => simp [manchesterBits, ih, List.append_assoc]

theorem manchesterBits_byteBits (u : BitVec 8) :
    manchesterBits (byteBits true u) = manchesterByte u := by
  simp [byteBits, manchesterBits, manchesterByte, List.append_assoc]

theorem bytesBitsLsb_append (xs ys : List (BitVec 8)) :
    bytesBitsLsb (xs ++ ys) = bytesBitsLsb xs ++ bytesBitsLsb ys := by
  induction xs with
  | nil => rfl
  | cons u rest ih => simp [bytesBitsLsb, ih, List.append_assoc]

/-- L9.M1: Half-Bit 3-Cycle Grid Invariant — for EVERY bit sequence `bs`, `manchesterBits bs`
    never changes value inside a 3-cycle half-bit (`(t + 1) % 3 ≠ 0 → line[t] = line[t + 1]`);
    equivalently, every transition occurs strictly on the 3-cycle half-bit grid (`3 ∣ (t + 1)`). -/
theorem manchesterBits_halfbit_grid (bs : List Bool) :
    ∀ (t : Nat), t + 1 < (manchesterBits bs).length →
      (t + 1) % 3 ≠ 0 →
      (manchesterBits bs)[t]? = (manchesterBits bs)[t + 1]? := by
  induction bs with
  | nil =>
    intro t ht
    simp [manchesterBits] at ht
  | cons b rest ih =>
    intro t ht hmod
    match t with
    | 0 => rfl
    | 1 => rfl
    | 2 => exfalso; exact hmod rfl
    | 3 => rfl
    | 4 => rfl
    | 5 => exfalso; exact hmod rfl
    | k + 6 =>
      simp only [manchesterBits, manchesterBit, List.length_append, List.length_cons, List.length_nil] at ht
      have hk : k + 1 < (manchesterBits rest).length := by omega
      have hmod' : (k + 1) % 3 ≠ 0 := by omega
      simpa [manchesterBits, manchesterBit] using ih k hk hmod'

/-- Contrapositive 3-cycle grid theorem: every line transition sits on a multiple of 3 cycles. -/
theorem manchesterBits_transition_on_3cycle_grid (bs : List Bool) (t : Nat)
    (ht : t + 1 < (manchesterBits bs).length)
    (hchg : (manchesterBits bs)[t]? ≠ (manchesterBits bs)[t + 1]?) :
    (t + 1) % 3 = 0 := by
  by_cases hmod : (t + 1) % 3 = 0
  · exact hmod
  · exact False.elim (hchg (manchesterBits_halfbit_grid bs t ht hmod))

/-- L9.M2: Mandatory Mid-Bit Transition Invariant — for EVERY bit sequence `bs` and EVERY
    bit index `i < bs.length`, `manchesterBits bs` carries `!bs[i]` at cycle `6*i + 2` and
    `bs[i]` at cycle `6*i + 3`, guaranteeing a transition in the middle of every bit! -/
theorem manchesterBits_midbit_transition (bs : List Bool) :
    ∀ (i : Nat) (hi : i < bs.length),
      (manchesterBits bs)[6 * i + 2]? = some (!(bs[i])) ∧
      (manchesterBits bs)[6 * i + 3]? = some (bs[i]) ∧
      (manchesterBits bs)[6 * i + 2]? ≠ (manchesterBits bs)[6 * i + 3]? := by
  induction bs with
  | nil =>
    intro i hi
    simp at hi
  | cons b rest ih =>
    intro i hi
    match i with
    | 0 =>
      refine ⟨rfl, rfl, ?_⟩
      show some (!b) ≠ some b
      cases b <;> decide
    | j + 1 =>
      have hj : j < rest.length := by simp at hi; omega
      have hrec := ih j hj
      have idx2 : 6 * (j + 1) + 2 = (6 * j + 2) + 6 := by omega
      have idx3 : 6 * (j + 1) + 3 = (6 * j + 3) + 6 := by omega
      rw [idx2, idx3]
      simpa [manchesterBits, manchesterBit] using hrec

/-! ## Remaining `eth_10bt_p` Chunks: 39-Cycle Prologue & 48-Cycle `fcs_loop` -/

/-- 8-bit `ADD` result and carry helpers matching `Layer1Isa.coreStep` (`OP_ADD`). -/
def add8Res (a b : BitVec 8) : BitVec 8 :=
  (((0#1 ++ a) + (0#1 ++ b)) : BitVec 9).extractLsb' 0 8

def add8Carry (a b : BitVec 8) : Bool :=
  (((0#1 ++ a) + (0#1 ++ b)) : BitVec 9).getLsbD 8

private theorem setByte32_four (w : BitVec 32) (b0 b1 b2 b3 : BitVec 8) :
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

section

set_option linter.unusedSimpArgs false
set_option maxHeartbeats 4000000

local macro "simp_fw" loc:Lean.Parser.Tactic.location : tactic =>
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

/-- `0x00..0x0A`, 15 cycles: supervisor crossbar setup, `ENG_CTRL` Engine 1 start, and `WAIT 4`. -/
theorem prologue_sync15 (mem : Mem256)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (s : CoreState) (hs : s = { coreResetState with fetch_valid := true }) :
    fwRun mem 15 s =
      { coreResetState with
        fetch_valid := true
        pc := 0x0B#8
        regs := ⟨0x03#8, 0#8, 0#8, 0#8⟩
        wait_cnt := 1#8 } ∧
    fwLine mem 15 s = List.replicate 15 false := by
  have w00 : memRead8 mem 0x00#8 = 0x1090#16 := hcode _ (by decide)
  have w01 : memRead8 mem 0x01#8 = 0xA01A#16 := hcode _ (by decide)
  have w02 : memRead8 mem 0x02#8 = 0x1001#16 := hcode _ (by decide)
  have w03 : memRead8 mem 0x03#8 = 0xA01C#16 := hcode _ (by decide)
  have w04 : memRead8 mem 0x04#8 = 0x1080#16 := hcode _ (by decide)
  have w05 : memRead8 mem 0x05#8 = 0xA01A#16 := hcode _ (by decide)
  have w06 : memRead8 mem 0x06#8 = 0x1001#16 := hcode _ (by decide)
  have w07 : memRead8 mem 0x07#8 = 0xA01B#16 := hcode _ (by decide)
  have w08 : memRead8 mem 0x08#8 = 0x1003#16 := hcode _ (by decide)
  have w09 : memRead8 mem 0x09#8 = 0xA01A#16 := hcode _ (by decide)
  have w0A := hcode 0x0A#8 (by decide)
  simp [eth10btPWord, -memRead8] at w0A
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1; have c1 := h1; simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1; rw [w00] at c1; simp_fw at c1
  generalize h2 : fwStep mem s1 = s2; have c2 := h2; simp only [fwStep, asyncIdealStep] at c2; rw [← c1, w01] at c2; simp_fw at c2
  generalize h3 : fwStep mem s2 = s3; have c3 := h3; simp only [fwStep, asyncIdealStep] at c3; rw [← c2, w02] at c3; simp_fw at c3
  generalize h4 : fwStep mem s3 = s4; have c4 := h4; simp only [fwStep, asyncIdealStep] at c4; rw [← c3, w03] at c4; simp_fw at c4
  generalize h5 : fwStep mem s4 = s5; have c5 := h5; simp only [fwStep, asyncIdealStep] at c5; rw [← c4, w04] at c5; simp_fw at c5
  generalize h6 : fwStep mem s5 = s6; have c6 := h6; simp only [fwStep, asyncIdealStep] at c6; rw [← c5, w05] at c6; simp_fw at c6
  generalize h7 : fwStep mem s6 = s7; have c7 := h7; simp only [fwStep, asyncIdealStep] at c7; rw [← c6, w06] at c7; simp_fw at c7
  generalize h8 : fwStep mem s7 = s8; have c8 := h8; simp only [fwStep, asyncIdealStep] at c8; rw [← c7, w07] at c8; simp_fw at c8
  generalize h9 : fwStep mem s8 = s9; have c9 := h9; simp only [fwStep, asyncIdealStep] at c9; rw [← c8, w08] at c9; simp_fw at c9
  generalize h10 : fwStep mem s9 = s10; have c10 := h10; simp only [fwStep, asyncIdealStep] at c10; rw [← c9, w09] at c10; simp_fw at c10
  generalize h11 : fwStep mem s10 = s11; have c11 := h11; simp only [fwStep, asyncIdealStep] at c11; rw [← c10, w0A] at c11; simp_fw at c11
  have enterWait : s11 = { s10 with waiting := true, wait_cnt := 4#8 } := by
    rw [← c10]
    exact c11.symm -- proof-obligation: engine-phase-lock
  generalize h12 : fwStep mem s11 = s12; have c12 := h12; simp only [fwStep, asyncIdealStep] at c12; rw [enterWait, ← c10, w0A] at c12; simp_fw at c12
  generalize h13 : fwStep mem s12 = s13; have c13 := h13; simp only [fwStep, asyncIdealStep] at c13; rw [← c12, w0A] at c13; simp_fw at c13
  generalize h14 : fwStep mem s13 = s14; have c14 := h14; simp only [fwStep, asyncIdealStep] at c14; rw [← c13, w0A] at c14; simp_fw at c14
  generalize h15 : fwStep mem s14 = s15; have c15 := h15; simp only [fwStep, asyncIdealStep] at c15; rw [← c14, w0A] at c15; simp_fw at c15
  refine ⟨?_, ?_⟩
  · rw [← c15]; rfl
  · simp only [fwLine, fwRun, h1, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11, h12, h13, h14, h15,
      List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd,
      List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3, ← c4, ← c5, ← c6, ← c7, ← c8, ← c9, ← c10, ← c11, ← c12, ← c13, ← c14, ← c15]
    rfl

/-- `send_frame` (`0x0B..0x22`), 24 cycles: configures P1 reflected CRC-32 (`0xEDB88320`,
    pre-preamble seed `0x26B6A4C8`), sets `PM_ADDR = 148`, loads `0x55`/`0xAA`, and jumps to `0x29`. -/
theorem prologue_setup24 (mem : Mem256)
    (r0 r1 r2 r3 wc p pma pmh pml : BitVec 8) (srd : BitVec 2) (fz fc : Bool)
    (cwm1 : BitVec 5) (crefl cinv : Bool) (cptr : BitVec 2) (cpoly cst : BitVec 32)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x0B#8, regs := ⟨r0, r1, r2, r3⟩,
        wait_cnt := wc, port_uo_out := p, pm_addr_r := pma, pm_hi := pmh, pm_lo := pml,
        stall_rd := srd, flag_z := fz, flag_c := fc, crc_wm1 := cwm1, crc_refl := crefl,
        crc_inv := cinv, crc_ptr := cptr, crc_poly := cpoly, crc_state := cst }) :
    fwRun mem 24 s =
      { s with
        pc := 0x29#8, regs := ⟨0x55#8, 0xAA#8, r2, 0xFF#8⟩,
        pm_addr_r := 0x94#8, crc_wm1 := 0x1F#5, crc_refl := true,
        crc_inv := false, crc_ptr := 0#2,
        crc_poly := 0xEDB88320#32, crc_state := 0x26B6A4C8#32 } ∧
    fwLine mem 24 s = List.replicate 24 (p.getLsbD 0) := by
  have w0B : memRead8 mem 0x0B#8 = 0x1CFF#16 := hcode _ (by decide)
  have w0C : memRead8 mem 0x0C#8 = 0x103F#16 := hcode _ (by decide)
  have w0D : memRead8 mem 0x0D#8 = 0xA010#16 := hcode _ (by decide)
  have w0E : memRead8 mem 0x0E#8 = 0x1020#16 := hcode _ (by decide)
  have w0F : memRead8 mem 0x0F#8 = 0xA011#16 := hcode _ (by decide)
  have w10 : memRead8 mem 0x10#8 = 0x1083#16 := hcode _ (by decide)
  have w11 : memRead8 mem 0x11#8 = 0xA011#16 := hcode _ (by decide)
  have w12 : memRead8 mem 0x12#8 = 0x10B8#16 := hcode _ (by decide)
  have w13 : memRead8 mem 0x13#8 = 0xA011#16 := hcode _ (by decide)
  have w14 : memRead8 mem 0x14#8 = 0x10ED#16 := hcode _ (by decide)
  have w15 : memRead8 mem 0x15#8 = 0xA011#16 := hcode _ (by decide)
  have w16 : memRead8 mem 0x16#8 = 0x10C8#16 := hcode _ (by decide)
  have w17 : memRead8 mem 0x17#8 = 0xA012#16 := hcode _ (by decide)
  have w18 : memRead8 mem 0x18#8 = 0x10A4#16 := hcode _ (by decide)
  have w19 : memRead8 mem 0x19#8 = 0xA012#16 := hcode _ (by decide)
  have w1A : memRead8 mem 0x1A#8 = 0x10B6#16 := hcode _ (by decide)
  have w1B : memRead8 mem 0x1B#8 = 0xA012#16 := hcode _ (by decide)
  have w1C : memRead8 mem 0x1C#8 = 0x1026#16 := hcode _ (by decide)
  have w1D : memRead8 mem 0x1D#8 = 0xA012#16 := hcode _ (by decide)
  have w1E : memRead8 mem 0x1E#8 = 0x1094#16 := hcode _ (by decide)
  have w1F : memRead8 mem 0x1F#8 = 0xA002#16 := hcode _ (by decide)
  have w20 : memRead8 mem 0x20#8 = 0x1055#16 := hcode _ (by decide)
  have w21 : memRead8 mem 0x21#8 = 0x14AA#16 := hcode _ (by decide)
  have w22 : memRead8 mem 0x22#8 = 0xC029#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1; have c1 := h1; simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1; rw [w0B] at c1; simp_fw at c1
  generalize h2 : fwStep mem s1 = s2; have c2 := h2; simp only [fwStep, asyncIdealStep] at c2; rw [← c1, w0C] at c2; simp_fw at c2
  generalize h3 : fwStep mem s2 = s3; have c3 := h3; simp only [fwStep, asyncIdealStep] at c3; rw [← c2, w0D] at c3; simp_fw at c3
  generalize h4 : fwStep mem s3 = s4; have c4 := h4; simp only [fwStep, asyncIdealStep] at c4; rw [← c3, w0E] at c4; simp_fw at c4
  generalize h5 : fwStep mem s4 = s5; have c5 := h5; simp only [fwStep, asyncIdealStep] at c5; rw [← c4, w0F] at c5; simp_fw at c5
  generalize h6 : fwStep mem s5 = s6; have c6 := h6; simp only [fwStep, asyncIdealStep] at c6; rw [← c5, w10] at c6; simp_fw at c6
  generalize h7 : fwStep mem s6 = s7; have c7 := h7; simp only [fwStep, asyncIdealStep] at c7; rw [← c6, w11] at c7; simp_fw at c7
  generalize h8 : fwStep mem s7 = s8; have c8 := h8; simp only [fwStep, asyncIdealStep] at c8; rw [← c7, w12] at c8; simp_fw at c8
  generalize h9 : fwStep mem s8 = s9; have c9 := h9; simp only [fwStep, asyncIdealStep] at c9; rw [← c8, w13] at c9; simp_fw at c9
  generalize h10 : fwStep mem s9 = s10; have c10 := h10; simp only [fwStep, asyncIdealStep] at c10; rw [← c9, w14] at c10; simp_fw at c10
  generalize h11 : fwStep mem s10 = s11; have c11 := h11; simp only [fwStep, asyncIdealStep] at c11; rw [← c10, w15] at c11; simp_fw at c11
  generalize h12 : fwStep mem s11 = s12; have c12 := h12; simp only [fwStep, asyncIdealStep] at c12; rw [← c11, w16] at c12; simp_fw at c12
  generalize h13 : fwStep mem s12 = s13; have c13 := h13; simp only [fwStep, asyncIdealStep] at c13; rw [← c12, w17] at c13; simp_fw at c13
  generalize h14 : fwStep mem s13 = s14; have c14 := h14; simp only [fwStep, asyncIdealStep] at c14; rw [← c13, w18] at c14; simp_fw at c14
  generalize h15 : fwStep mem s14 = s15; have c15 := h15; simp only [fwStep, asyncIdealStep] at c15; rw [← c14, w19] at c15; simp_fw at c15
  generalize h16 : fwStep mem s15 = s16; have c16 := h16; simp only [fwStep, asyncIdealStep] at c16; rw [← c15, w1A] at c16; simp_fw at c16
  generalize h17 : fwStep mem s16 = s17; have c17 := h17; simp only [fwStep, asyncIdealStep] at c17; rw [← c16, w1B] at c17; simp_fw at c17
  generalize h18 : fwStep mem s17 = s18; have c18 := h18; simp only [fwStep, asyncIdealStep] at c18; rw [← c17, w1C] at c18; simp_fw at c18
  generalize h19 : fwStep mem s18 = s19; have c19 := h19; simp only [fwStep, asyncIdealStep] at c19; rw [← c18, w1D] at c19; simp_fw at c19
  generalize h20 : fwStep mem s19 = s20; have c20 := h20; simp only [fwStep, asyncIdealStep] at c20; rw [← c19, w1E] at c20; simp_fw at c20
  generalize h21 : fwStep mem s20 = s21; have c21 := h21; simp only [fwStep, asyncIdealStep] at c21; rw [← c20, w1F] at c21; simp_fw at c21
  generalize h22 : fwStep mem s21 = s22; have c22 := h22; simp only [fwStep, asyncIdealStep] at c22; rw [← c21, w20] at c22; simp_fw at c22
  generalize h23 : fwStep mem s22 = s23; have c23 := h23; simp only [fwStep, asyncIdealStep] at c23; rw [← c22, w21] at c23; simp_fw at c23
  generalize h24 : fwStep mem s23 = s24; have c24 := h24; simp only [fwStep, asyncIdealStep] at c24; rw [← c23, w22] at c24; simp_fw at c24
  refine ⟨?_, ?_⟩
  · rw [← c24, setByte32_four, setByte32_four]; subst hs; simp [coreResetState]
  · simp only [fwLine, fwRun, h1, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11, h12, h13, h14,
      h15, h16, h17, h18, h19, h20, h21, h22, h23, h24,
      List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd,
      List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3, ← c4, ← c5, ← c6, ← c7, ← c8, ← c9, ← c10, ← c11, ← c12,
        ← c13, ← c14, ← c15, ← c16, ← c17, ← c18, ← c19, ← c20, ← c21, ← c22, ← c23, ← c24]
    rfl

/-- Complete 39-cycle `eth_10bt_p` prologue (`0x00..0x22`) entering `octet_bit0` (`0x29`). -/
theorem prologue39 (mem : Mem256)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a) :
    let s0 := { coreResetState with fetch_valid := true }
    fwRun mem 39 s0 =
      { coreResetState with
        fetch_valid := true, pc := 0x29#8,
        regs := ⟨0x55#8, 0xAA#8, 0#8, 0xFF#8⟩, wait_cnt := 1#8,
        pm_addr_r := 0x94#8, crc_wm1 := 0x1F#5, crc_refl := true,
        crc_inv := false, crc_ptr := 0#2,
        crc_poly := 0xEDB88320#32, crc_state := 0x26B6A4C8#32 } ∧
    fwLine mem 39 s0 = List.replicate 39 false := by
  have h15 := prologue_sync15 mem hcode { coreResetState with fetch_valid := true } rfl
  have h24 := prologue_setup24 mem 0x03#8 0#8 0#8 0#8 1#8 0#8 0#8 0#8 0#8 0#2 false false
    0#5 false false 0#2 0#32 0#32 hcode
    (fwRun mem 15 { coreResetState with fetch_valid := true }) h15.1
  have hsplit : (39 : Nat) = 15 + 24 := rfl
  refine ⟨?_, ?_⟩
  · dsimp only; rw [hsplit, fwRun_add, h24.1, h15.1]
  · dsimp only; rw [hsplit, fwLine_add, h15.2, h24.2]; rfl

/-- First half of `fcs_loop` (`0x55..0x6C`, 24 cycles). -/
theorem fcs_loop_lo (mem : Mem256)
    (x b r2 wc a p pmh pml : BitVec 8) (c : BitVec 32) (pt srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x55#8, regs := ⟨x, b, r2, 0xFF#8⟩,
        wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := pt,
        port_uo_out := p, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    let r2' := add8Res r2 0xFF#8
    let fz' := (add8Res 4#8 r2' == 0#8)
    fwRun mem 24 s =
      { s with
        pc := 0x6D#8,
        regs := ⟨(b ^^^ 0xFF#8) >>> 3, b >>> 4, r2', 0xFF#8⟩,
        port_uo_out := b >>> 3,
        flag_z := fz',
        flag_c := b.getLsbD 3 } ∧
    fwLine mem 24 s =
      [x.getLsbD 0, x.getLsbD 0, x.getLsbD 0,
       b.getLsbD 0, b.getLsbD 0, b.getLsbD 0, !(b.getLsbD 0), !(b.getLsbD 0), !(b.getLsbD 0),
       b.getLsbD 1, b.getLsbD 1, b.getLsbD 1, !(b.getLsbD 1), !(b.getLsbD 1), !(b.getLsbD 1),
       b.getLsbD 2, b.getLsbD 2, b.getLsbD 2, !(b.getLsbD 2), !(b.getLsbD 2), !(b.getLsbD 2),
       b.getLsbD 3, b.getLsbD 3, b.getLsbD 3] := by
  have w55 : memRead8 mem 0x55#8 = 0xA200#16 := hcode _ (by decide)
  have w56 : memRead8 mem 0x56#8 = 0x2100#16 := hcode _ (by decide)
  have w57 : memRead8 mem 0x57#8 = 0x7300#16 := hcode _ (by decide)
  have w58 : memRead8 mem 0x58#8 = 0xA600#16 := hcode _ (by decide)
  have w59 : memRead8 mem 0x59#8 = 0x8400#16 := hcode _ (by decide)
  have w5A : memRead8 mem 0x5A#8 = 0x3B00#16 := hcode _ (by decide)
  have w5B : memRead8 mem 0x5B#8 = 0xA200#16 := hcode _ (by decide)
  have w5C : memRead8 mem 0x5C#8 = 0x8000#16 := hcode _ (by decide)
  have w5D : memRead8 mem 0x5D#8 = 0x1C04#16 := hcode _ (by decide)
  have w5E : memRead8 mem 0x5E#8 = 0xA600#16 := hcode _ (by decide)
  have w5F : memRead8 mem 0x5F#8 = 0x8400#16 := hcode _ (by decide)
  have w60 : memRead8 mem 0x60#8 = 0x3E00#16 := hcode _ (by decide)
  have w61 : memRead8 mem 0x61#8 = 0xA200#16 := hcode _ (by decide)
  have w62 : memRead8 mem 0x62#8 = 0x8000#16 := hcode _ (by decide)
  have w63 : memRead8 mem 0x63#8 = 0x1CFF#16 := hcode _ (by decide)
  have w64 : memRead8 mem 0x64#8 = 0xA600#16 := hcode _ (by decide)
  have w65 : memRead8 mem 0x65#8 = 0x8400#16 := hcode _ (by decide)
  have w66 : memRead8 mem 0x66#8 = 0x0000#16 := hcode _ (by decide)
  have w67 : memRead8 mem 0x67#8 = 0xA200#16 := hcode _ (by decide)
  have w68 : memRead8 mem 0x68#8 = 0x8000#16 := hcode _ (by decide)
  have w69 : memRead8 mem 0x69#8 = 0x0000#16 := hcode _ (by decide)
  have w6A : memRead8 mem 0x6A#8 = 0xA600#16 := hcode _ (by decide)
  have w6B : memRead8 mem 0x6B#8 = 0x8400#16 := hcode _ (by decide)
  have w6C : memRead8 mem 0x6C#8 = 0x0000#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1; have c1 := h1; simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1; rw [w55] at c1; simp_fw at c1
  generalize h2 : fwStep mem s1 = s2; have c2 := h2; simp only [fwStep, asyncIdealStep] at c2; rw [← c1, w56] at c2; simp_fw at c2
  generalize h3 : fwStep mem s2 = s3; have c3 := h3; simp only [fwStep, asyncIdealStep] at c3; rw [← c2, w57] at c3; simp_fw at c3
  generalize h4 : fwStep mem s3 = s4; have c4 := h4; simp only [fwStep, asyncIdealStep] at c4; rw [← c3, w58] at c4; simp_fw at c4
  generalize h5 : fwStep mem s4 = s5; have c5 := h5; simp only [fwStep, asyncIdealStep] at c5; rw [← c4, w59] at c5; simp_fw at c5
  generalize h6 : fwStep mem s5 = s6; have c6 := h6; simp only [fwStep, asyncIdealStep] at c6; rw [← c5, w5A] at c6; simp_fw at c6
  generalize h7 : fwStep mem s6 = s7; have c7 := h7; simp only [fwStep, asyncIdealStep] at c7; rw [← c6, w5B] at c7; simp_fw at c7
  generalize h8 : fwStep mem s7 = s8; have c8 := h8; simp only [fwStep, asyncIdealStep] at c8; rw [← c7, w5C] at c8; simp_fw at c8
  generalize h9 : fwStep mem s8 = s9; have c9 := h9; simp only [fwStep, asyncIdealStep] at c9; rw [← c8, w5D] at c9; simp_fw at c9
  generalize h10 : fwStep mem s9 = s10; have c10 := h10; simp only [fwStep, asyncIdealStep] at c10; rw [← c9, w5E] at c10; simp_fw at c10
  generalize h11 : fwStep mem s10 = s11; have c11 := h11; simp only [fwStep, asyncIdealStep] at c11; rw [← c10, w5F] at c11; simp_fw at c11
  generalize h12 : fwStep mem s11 = s12; have c12 := h12; simp only [fwStep, asyncIdealStep] at c12; rw [← c11, w60] at c12; simp_fw at c12
  generalize h13 : fwStep mem s12 = s13; have c13 := h13; simp only [fwStep, asyncIdealStep] at c13; rw [← c12, w61] at c13; simp_fw at c13
  generalize h14 : fwStep mem s13 = s14; have c14 := h14; simp only [fwStep, asyncIdealStep] at c14; rw [← c13, w62] at c14; simp_fw at c14
  generalize h15 : fwStep mem s14 = s15; have c15 := h15; simp only [fwStep, asyncIdealStep] at c15; rw [← c14, w63] at c15; simp_fw at c15
  generalize h16 : fwStep mem s15 = s16; have c16 := h16; simp only [fwStep, asyncIdealStep] at c16; rw [← c15, w64] at c16; simp_fw at c16
  generalize h17 : fwStep mem s16 = s17; have c17 := h17; simp only [fwStep, asyncIdealStep] at c17; rw [← c16, w65] at c17; simp_fw at c17
  generalize h18 : fwStep mem s17 = s18; have c18 := h18; simp only [fwStep, asyncIdealStep] at c18; rw [← c17, w66] at c18; simp_fw at c18
  generalize h19 : fwStep mem s18 = s19; have c19 := h19; simp only [fwStep, asyncIdealStep] at c19; rw [← c18, w67] at c19; simp_fw at c19
  generalize h20 : fwStep mem s19 = s20; have c20 := h20; simp only [fwStep, asyncIdealStep] at c20; rw [← c19, w68] at c20; simp_fw at c20
  generalize h21 : fwStep mem s20 = s21; have c21 := h21; simp only [fwStep, asyncIdealStep] at c21; rw [← c20, w69] at c21; simp_fw at c21
  generalize h22 : fwStep mem s21 = s22; have c22 := h22; simp only [fwStep, asyncIdealStep] at c22; rw [← c21, w6A] at c22; simp_fw at c22
  generalize h23 : fwStep mem s22 = s23; have c23 := h23; simp only [fwStep, asyncIdealStep] at c23; rw [← c22, w6B] at c23; simp_fw at c23
  generalize h24 : fwStep mem s23 = s24; have c24 := h24; simp only [fwStep, asyncIdealStep] at c24; rw [← c23, w6C] at c24; simp_fw at c24
  refine ⟨?_, ?_⟩
  · rw [← c24]; subst hs; simp [add8Res, coreResetState]
  · simp only [fwLine, fwRun, h1, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11, h12, h13, h14,
      h15, h16, h17, h18, h19, h20, h21, h22, h23, h24,
      List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd,
      List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3, ← c4, ← c5, ← c6, ← c7, ← c8, ← c9, ← c10, ← c11, ← c12,
        ← c13, ← c14, ← c15, ← c16, ← c17, ← c18, ← c19, ← c20, ← c21, ← c22, ← c23, ← c24]
    simp

/-- Second half of `fcs_loop` (`0x6D..0x84`, 24 cycles). -/
theorem fcs_loop_hi (mem : Mem256)
    (b r2' wc a p pmh pml : BitVec 8) (c : BitVec 32) (pt srd : BitVec 2) (fz' fc' : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x6D#8,
        regs := ⟨(b ^^^ 0xFF#8) >>> 3, b >>> 4, r2', 0xFF#8⟩,
        wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := pt,
        port_uo_out := p, flag_z := fz', flag_c := fc',
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    fwRun mem 24 s =
      { s with
        pc := if !fz' then 0x55#8 else 0x85#8,
        regs := ⟨(b ^^^ 0xFF#8) >>> 7, getByte32 c pt &&& 0xFF#8, r2', 0xFF#8⟩,
        port_uo_out := b >>> 7,
        flag_c := !(b.getLsbD 6),
        crc_ptr := pt + 1#2 } ∧
    fwLine mem 24 s =
      [!(b.getLsbD 3), !(b.getLsbD 3), !(b.getLsbD 3),
       b.getLsbD 4, b.getLsbD 4, b.getLsbD 4, !(b.getLsbD 4), !(b.getLsbD 4), !(b.getLsbD 4),
       b.getLsbD 5, b.getLsbD 5, b.getLsbD 5, !(b.getLsbD 5), !(b.getLsbD 5), !(b.getLsbD 5),
       b.getLsbD 6, b.getLsbD 6, b.getLsbD 6, !(b.getLsbD 6), !(b.getLsbD 6), !(b.getLsbD 6),
       b.getLsbD 7, b.getLsbD 7, b.getLsbD 7] := by
  have w6D : memRead8 mem 0x6D#8 = 0xA200#16 := hcode _ (by decide)
  have w6E : memRead8 mem 0x6E#8 = 0x8000#16 := hcode _ (by decide)
  have w6F : memRead8 mem 0x6F#8 = 0x0000#16 := hcode _ (by decide)
  have w70 : memRead8 mem 0x70#8 = 0xA600#16 := hcode _ (by decide)
  have w71 : memRead8 mem 0x71#8 = 0x8400#16 := hcode _ (by decide)
  have w72 : memRead8 mem 0x72#8 = 0x0000#16 := hcode _ (by decide)
  have w73 : memRead8 mem 0x73#8 = 0xA200#16 := hcode _ (by decide)
  have w74 : memRead8 mem 0x74#8 = 0x8000#16 := hcode _ (by decide)
  have w75 : memRead8 mem 0x75#8 = 0x0000#16 := hcode _ (by decide)
  have w76 : memRead8 mem 0x76#8 = 0xA600#16 := hcode _ (by decide)
  have w77 : memRead8 mem 0x77#8 = 0x8400#16 := hcode _ (by decide)
  have w78 : memRead8 mem 0x78#8 = 0x0000#16 := hcode _ (by decide)
  have w79 : memRead8 mem 0x79#8 = 0xA200#16 := hcode _ (by decide)
  have w7A : memRead8 mem 0x7A#8 = 0x8000#16 := hcode _ (by decide)
  have w7B : memRead8 mem 0x7B#8 = 0x0000#16 := hcode _ (by decide)
  have w7C : memRead8 mem 0x7C#8 = 0xA600#16 := hcode _ (by decide)
  have w7D : memRead8 mem 0x7D#8 = 0x8400#16 := hcode _ (by decide)
  have w7E : memRead8 mem 0x7E#8 = 0x0000#16 := hcode _ (by decide)
  have w7F : memRead8 mem 0x7F#8 = 0xA200#16 := hcode _ (by decide)
  have w80 : memRead8 mem 0x80#8 = 0x8000#16 := hcode _ (by decide)
  have w81 : memRead8 mem 0x81#8 = 0x0000#16 := hcode _ (by decide)
  have w82 : memRead8 mem 0x82#8 = 0xA600#16 := hcode _ (by decide)
  have w83 : memRead8 mem 0x83#8 = 0x9615#16 := hcode _ (by decide)
  have w84 : memRead8 mem 0x84#8 = 0xE055#16 := hcode _ (by decide)
  simp only [fwRun]
  generalize h1 : fwStep mem s = s1; have c1 := h1; simp only [fwStep, asyncIdealStep, hs, coreResetState] at c1; rw [w6D] at c1; simp_fw at c1
  generalize h2 : fwStep mem s1 = s2; have c2 := h2; simp only [fwStep, asyncIdealStep] at c2; rw [← c1, w6E] at c2; simp_fw at c2
  generalize h3 : fwStep mem s2 = s3; have c3 := h3; simp only [fwStep, asyncIdealStep] at c3; rw [← c2, w6F] at c3; simp_fw at c3
  generalize h4 : fwStep mem s3 = s4; have c4 := h4; simp only [fwStep, asyncIdealStep] at c4; rw [← c3, w70] at c4; simp_fw at c4
  generalize h5 : fwStep mem s4 = s5; have c5 := h5; simp only [fwStep, asyncIdealStep] at c5; rw [← c4, w71] at c5; simp_fw at c5
  generalize h6 : fwStep mem s5 = s6; have c6 := h6; simp only [fwStep, asyncIdealStep] at c6; rw [← c5, w72] at c6; simp_fw at c6
  generalize h7 : fwStep mem s6 = s7; have c7 := h7; simp only [fwStep, asyncIdealStep] at c7; rw [← c6, w73] at c7; simp_fw at c7
  generalize h8 : fwStep mem s7 = s8; have c8 := h8; simp only [fwStep, asyncIdealStep] at c8; rw [← c7, w74] at c8; simp_fw at c8
  generalize h9 : fwStep mem s8 = s9; have c9 := h9; simp only [fwStep, asyncIdealStep] at c9; rw [← c8, w75] at c9; simp_fw at c9
  generalize h10 : fwStep mem s9 = s10; have c10 := h10; simp only [fwStep, asyncIdealStep] at c10; rw [← c9, w76] at c10; simp_fw at c10
  generalize h11 : fwStep mem s10 = s11; have c11 := h11; simp only [fwStep, asyncIdealStep] at c11; rw [← c10, w77] at c11; simp_fw at c11
  generalize h12 : fwStep mem s11 = s12; have c12 := h12; simp only [fwStep, asyncIdealStep] at c12; rw [← c11, w78] at c12; simp_fw at c12
  generalize h13 : fwStep mem s12 = s13; have c13 := h13; simp only [fwStep, asyncIdealStep] at c13; rw [← c12, w79] at c13; simp_fw at c13
  generalize h14 : fwStep mem s13 = s14; have c14 := h14; simp only [fwStep, asyncIdealStep] at c14; rw [← c13, w7A] at c14; simp_fw at c14
  generalize h15 : fwStep mem s14 = s15; have c15 := h15; simp only [fwStep, asyncIdealStep] at c15; rw [← c14, w7B] at c15; simp_fw at c15
  generalize h16 : fwStep mem s15 = s16; have c16 := h16; simp only [fwStep, asyncIdealStep] at c16; rw [← c15, w7C] at c16; simp_fw at c16
  generalize h17 : fwStep mem s16 = s17; have c17 := h17; simp only [fwStep, asyncIdealStep] at c17; rw [← c16, w7D] at c17; simp_fw at c17
  generalize h18 : fwStep mem s17 = s18; have c18 := h18; simp only [fwStep, asyncIdealStep] at c18; rw [← c17, w7E] at c18; simp_fw at c18
  generalize h19 : fwStep mem s18 = s19; have c19 := h19; simp only [fwStep, asyncIdealStep] at c19; rw [← c18, w7F] at c19; simp_fw at c19
  generalize h20 : fwStep mem s19 = s20; have c20 := h20; simp only [fwStep, asyncIdealStep] at c20; rw [← c19, w80] at c20; simp_fw at c20
  generalize h21 : fwStep mem s20 = s21; have c21 := h21; simp only [fwStep, asyncIdealStep] at c21; rw [← c20, w81] at c21; simp_fw at c21
  generalize h22 : fwStep mem s21 = s22; have c22 := h22; simp only [fwStep, asyncIdealStep] at c22; rw [← c21, w82] at c22; simp_fw at c22
  generalize h23 : fwStep mem s22 = s23; have c23 := h23; simp only [fwStep, asyncIdealStep] at c23; rw [← c22, w83] at c23; simp_fw at c23
  generalize h24 : fwStep mem s23 = s24; have c24 := h24; simp only [fwStep, asyncIdealStep] at c24; rw [← c23, w84] at c24; simp_fw at c24
  refine ⟨?_, ?_⟩
  · rw [← c24]; subst hs; cases fz' <;> simp [getByte32, coreResetState]
  · simp only [fwLine, fwRun, h1, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11, h12, h13, h14,
      h15, h16, h17, h18, h19, h20, h21, h22, h23, h24,
      List.range_eq_range', List.range'_succ, List.range'_zero, Nat.zero_add, Nat.reduceAdd,
      List.map_cons, List.map_nil]
    rw [← c1, ← c2, ← c3, ← c4, ← c5, ← c6, ← c7, ← c8, ← c9, ← c10, ← c11, ← c12,
        ← c13, ← c14, ← c15, ← c16, ← c17, ← c18, ← c19, ← c20, ← c21, ← c22, ← c23, ← c24]
    simp

/-- Complete 48-cycle `fcs_loop` iteration (`0x55..0x84`). -/
theorem fcs_loop (mem : Mem256)
    (x b r2 wc a p pmh pml : BitVec 8) (c : BitVec 32) (pt srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x55#8, regs := ⟨x, b, r2, 0xFF#8⟩,
        wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := pt,
        port_uo_out := p, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    let r2' := add8Res r2 0xFF#8
    let fz' := (add8Res 4#8 r2' == 0#8)
    let f   := b ^^^ 0xFF#8
    fwRun mem 48 s =
      { s with
        pc := if !fz' then 0x55#8 else 0x85#8,
        regs := ⟨f >>> 7, getByte32 c pt &&& 0xFF#8, r2', 0xFF#8⟩,
        port_uo_out := b >>> 7,
        flag_z := fz',
        flag_c := !(b.getLsbD 6),
        crc_ptr := pt + 1#2 } ∧
    fwLine mem 48 s =
      [x.getLsbD 0, x.getLsbD 0, x.getLsbD 0] ++
      manchesterBit (f.getLsbD 0) ++ manchesterBit (f.getLsbD 1) ++
      manchesterBit (f.getLsbD 2) ++ manchesterBit (f.getLsbD 3) ++
      manchesterBit (f.getLsbD 4) ++ manchesterBit (f.getLsbD 5) ++
      manchesterBit (f.getLsbD 6) ++
      [!(f.getLsbD 7), !(f.getLsbD 7), !(f.getLsbD 7)] := by
  have hlo := fcs_loop_lo mem x b r2 wc a p pmh pml c pt srd fz fc hcode s hs
  have hhi := fcs_loop_hi mem b (add8Res r2 0xFF#8) wc a (b >>> 3) pmh pml c pt srd
    (add8Res 4#8 (add8Res r2 0xFF#8) == 0#8) (b.getLsbD 3) hcode (fwRun mem 24 s)
    (by rw [hlo.1, hs])
  have hsplit : (48 : Nat) = 24 + 24 := rfl
  refine ⟨?_, ?_⟩
  · rw [hsplit, fwRun_add, hhi.1, hlo.1]
  · rw [hsplit, fwLine_add, hlo.2, hhi.2]
    simp [manchesterBit, ff8_eq_allOnes]

end

/-! ## Inductive Chaining Over Arbitrary Payload Table & End-to-End Frame Theorems -/

/-- The four IEEE 802.3 complemented CRC-32 FCS bytes read out from P1 state `c'`. -/
def eth10btFcsBytes (c' : BitVec 32) : List (BitVec 8) :=
  [(getByte32 c' 0#2 &&& 0xFF#8) ^^^ 0xFF#8,
   (getByte32 c' 1#2 &&& 0xFF#8) ^^^ 0xFF#8,
   (getByte32 c' 2#2 &&& 0xFF#8) ^^^ 0xFF#8,
   (getByte32 c' 3#2 &&& 0xFF#8) ^^^ 0xFF#8]

/-- Complete octet sequence transmitted for a payload table `table` (initial preamble
    octet `0x55`, followed by the low byte of each `table` word, followed by the 4 live
    IEEE 802.3 CRC-32 FCS bytes). -/
def eth10btFrameBytes (table : List (BitVec 16)) : List (BitVec 8) :=
  let payload := 0x55#8 :: table.map (fun w => w.extractLsb' 0 8)
  let finalCrc := p1Steps 0x26B6A4C8#32 0xEDB88320#32 0x1F#5 true (bytesBitsLsb payload)
  payload ++ eth10btFcsBytes finalCrc

/-- Complete LSB-first bit sequence transmitted across the frame body (`8 * (table.length + 5)` bits). -/
def eth10btFrameBits (table : List (BitVec 16)) : List Bool :=
  bytesBitsLsb (eth10btFrameBytes table)

theorem eth10btFrameBits_length (table : List (BitVec 16)) :
    (eth10btFrameBits table).length = 8 * (table.length + 5) := by
  unfold eth10btFrameBits eth10btFrameBytes
  dsimp only
  have hlen : ∀ xs : List (BitVec 8), (bytesBitsLsb xs).length = 8 * xs.length := by
    intro xs
    induction xs with
    | nil => rfl
    | cons u rest ih =>
      simp only [bytesBitsLsb, byteBits, ↓reduceIte, List.length_append, List.length_cons,
        List.length_nil, ih]
      omega
  rw [hlen]
  simp [eth10btFcsBytes]

private theorem p1Steps_append (state poly : BitVec 32) (wm1 : BitVec 5) (refl : Bool) :
    ∀ (bs1 bs2 : List Bool),
      p1Steps state poly wm1 refl (bs1 ++ bs2) =
      p1Steps (p1Steps state poly wm1 refl bs1) poly wm1 refl bs2
  | [], _ => rfl
  | _ :: rest, bs2 => p1Steps_append _ poly wm1 refl rest bs2

private theorem bv8_shr7_lsb0 (u : BitVec 8) : (u >>> 7).getLsbD 0 = u.getLsbD 7 := by
  simp

private theorem bv8_inv_shr7_lsb0 (u : BitVec 8) :
    ((u ^^^ 0xFF#8) >>> 7).getLsbD 0 = !((u >>> 7).getLsbD 0) := by
  simp [ff8_eq_allOnes]

private theorem p1_octet_head7_tail1 (c : BitVec 32) (u : BitVec 8) :
    p1Step
      (p1Steps c 0xEDB88320#32 0x1F#5 true
        [u.getLsbD 0, u.getLsbD 1, u.getLsbD 2, u.getLsbD 3,
         u.getLsbD 4, u.getLsbD 5, u.getLsbD 6])
      0xEDB88320#32 0x1F#5 true ((u >>> 7).getLsbD 0) =
    p1Steps c 0xEDB88320#32 0x1F#5 true (byteBits true u) := by
  rw [bv8_shr7_lsb0]
  have hb : byteBits true u =
      [u.getLsbD 0, u.getLsbD 1, u.getLsbD 2, u.getLsbD 3,
       u.getLsbD 4, u.getLsbD 5, u.getLsbD 6] ++ [u.getLsbD 7] := rfl
  rw [hb, p1Steps_append]
  rfl

private theorem fcs_octet_step (u : BitVec 8) :
    manchesterBit (u.getLsbD 0) ++ manchesterBit (u.getLsbD 1) ++
      manchesterBit (u.getLsbD 2) ++ manchesterBit (u.getLsbD 3) ++
      manchesterBit (u.getLsbD 4) ++ manchesterBit (u.getLsbD 5) ++
      manchesterBit (u.getLsbD 6) ++
      [!(u.getLsbD 7), !(u.getLsbD 7), !(u.getLsbD 7),
       u.getLsbD 7, u.getLsbD 7, u.getLsbD 7] =
    manchesterBits (byteBits true u) :=
  rfl

private theorem fcs_line_telescope (x0 : Bool) (u0 u1 u2 u3 : BitVec 8) :
    [!x0, !x0, !x0] ++
      (([x0, x0, x0] ++
        manchesterBit (u0.getLsbD 0) ++ manchesterBit (u0.getLsbD 1) ++
        manchesterBit (u0.getLsbD 2) ++ manchesterBit (u0.getLsbD 3) ++
        manchesterBit (u0.getLsbD 4) ++ manchesterBit (u0.getLsbD 5) ++
        manchesterBit (u0.getLsbD 6) ++
        [!(u0.getLsbD 7), !(u0.getLsbD 7), !(u0.getLsbD 7)]) ++
      (([u0.getLsbD 7, u0.getLsbD 7, u0.getLsbD 7] ++
        manchesterBit (u1.getLsbD 0) ++ manchesterBit (u1.getLsbD 1) ++
        manchesterBit (u1.getLsbD 2) ++ manchesterBit (u1.getLsbD 3) ++
        manchesterBit (u1.getLsbD 4) ++ manchesterBit (u1.getLsbD 5) ++
        manchesterBit (u1.getLsbD 6) ++
        [!(u1.getLsbD 7), !(u1.getLsbD 7), !(u1.getLsbD 7)]) ++
      (([u1.getLsbD 7, u1.getLsbD 7, u1.getLsbD 7] ++
        manchesterBit (u2.getLsbD 0) ++ manchesterBit (u2.getLsbD 1) ++
        manchesterBit (u2.getLsbD 2) ++ manchesterBit (u2.getLsbD 3) ++
        manchesterBit (u2.getLsbD 4) ++ manchesterBit (u2.getLsbD 5) ++
        manchesterBit (u2.getLsbD 6) ++
        [!(u2.getLsbD 7), !(u2.getLsbD 7), !(u2.getLsbD 7)]) ++
      (([u2.getLsbD 7, u2.getLsbD 7, u2.getLsbD 7] ++
        manchesterBit (u3.getLsbD 0) ++ manchesterBit (u3.getLsbD 1) ++
        manchesterBit (u3.getLsbD 2) ++ manchesterBit (u3.getLsbD 3) ++
        manchesterBit (u3.getLsbD 4) ++ manchesterBit (u3.getLsbD 5) ++
        manchesterBit (u3.getLsbD 6) ++
        [!(u3.getLsbD 7), !(u3.getLsbD 7), !(u3.getLsbD 7)]) ++
       [u3.getLsbD 7, u3.getLsbD 7, u3.getLsbD 7])))) =
    manchesterBit x0 ++ manchesterBits (bytesBitsLsb [u0, u1, u2, u3]) := by
  have hx : [!x0, !x0, !x0] ++ [x0, x0, x0] = manchesterBit x0 := rfl
  have h0 := fcs_octet_step u0
  have h1 := fcs_octet_step u1
  have h2 := fcs_octet_step u2
  have h3 := fcs_octet_step u3
  simp only [bytesBitsLsb, manchesterBits_append, List.append_nil]
  rw [← h0, ← h1, ← h2, ← h3, ← hx]
  simp only [List.append_assoc, List.cons_append, List.nil_append]

/-- `0x52..0x87`, 198 cycles (`3 + 4 * 48 + 3`): bit 7 of the last payload octet followed by
    all 32 Manchester-encoded IEEE 802.3 FCS bits (`eth10btFcsBytes`), exiting to `0x88` (`TP_IDL`). -/
theorem fcs_all32 (mem : Mem256)
    (x q : BitVec 8) (c : BitVec 32) (a p pmh pml wc : BitVec 8) (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (hq : q.getLsbD 0 = !(x.getLsbD 0))
    (s : CoreState)
    (hs : s =
      { coreResetState with
        fetch_valid := true, pc := 0x52#8, regs := ⟨x, q, 0#8, 0xFF#8⟩,
        wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true,
        crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2,
        port_uo_out := p, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    let c' := p1Step c 0xEDB88320#32 0x1F#5 true (x.getLsbD 0)
    (fwRun mem 198 s).pc = 0x88#8 ∧
    fwLine mem 198 s =
      manchesterBit (x.getLsbD 0) ++ manchesterBits (bytesBitsLsb (eth10btFcsBytes c')) := by
  let c' := p1Step c 0xEDB88320#32 0x1F#5 true (x.getLsbD 0)
  let b0 := getByte32 c' 0#2 &&& 0xFF#8
  let b1 := getByte32 c' 1#2 &&& 0xFF#8
  let b2 := getByte32 c' 2#2 &&& 0xFF#8
  let b3 := getByte32 c' 3#2 &&& 0xFF#8
  let f0 := b0 ^^^ 0xFF#8
  let f1 := b1 ^^^ 0xFF#8
  let f2 := b2 ^^^ 0xFF#8
  let f3 := b3 ^^^ 0xFF#8
  have hh := fcs_head mem x q 0#8 c a p pmh pml wc srd fz fc hcode hq s hs
  let s3 := fwRun mem 3 s
  have hs3 : s3 =
      { coreResetState with
        fetch_valid := true, pc := 0x55#8, regs := ⟨x, b0, 0#8, 0xFF#8⟩,
        wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true,
        crc_poly := 0xEDB88320#32, crc_state := c', crc_ptr := 1#2,
        port_uo_out := q, flag_z := fz, flag_c := fc,
        pm_hi := pmh, pm_lo := pml, stall_rd := srd } := by
    show fwRun mem 3 s = _; rw [hh.1, hs]
  have hl1 := fcs_loop mem x b0 0#8 wc a q pmh pml c' 1#2 srd fz fc hcode s3 hs3
  let s51 := fwRun mem 48 s3
  have hs51 : s51 =
      { coreResetState with
        fetch_valid := true, pc := 0x55#8, regs := ⟨f0 >>> 7, b1, 0xFF#8, 0xFF#8⟩,
        wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true,
        crc_poly := 0xEDB88320#32, crc_state := c', crc_ptr := 2#2,
        port_uo_out := b0 >>> 7, flag_z := false, flag_c := !(b0.getLsbD 6),
        pm_hi := pmh, pm_lo := pml, stall_rd := srd } := by
    show fwRun mem 48 s3 = _; rw [hl1.1, hs3]; rfl
  have hl2 := fcs_loop mem (f0 >>> 7) b1 0xFF#8 wc a (b0 >>> 7) pmh pml c' 2#2 srd
    false (!(b0.getLsbD 6)) hcode s51 hs51
  let s99 := fwRun mem 48 s51
  have hs99 : s99 =
      { coreResetState with
        fetch_valid := true, pc := 0x55#8, regs := ⟨f1 >>> 7, b2, 0xFE#8, 0xFF#8⟩,
        wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true,
        crc_poly := 0xEDB88320#32, crc_state := c', crc_ptr := 3#2,
        port_uo_out := b1 >>> 7, flag_z := false, flag_c := !(b1.getLsbD 6),
        pm_hi := pmh, pm_lo := pml, stall_rd := srd } := by
    show fwRun mem 48 s51 = _; rw [hl2.1, hs51]; rfl
  have hl3 := fcs_loop mem (f1 >>> 7) b2 0xFE#8 wc a (b1 >>> 7) pmh pml c' 3#2 srd
    false (!(b1.getLsbD 6)) hcode s99 hs99
  let s147 := fwRun mem 48 s99
  have hs147 : s147 =
      { coreResetState with
        fetch_valid := true, pc := 0x55#8, regs := ⟨f2 >>> 7, b3, 0xFD#8, 0xFF#8⟩,
        wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true,
        crc_poly := 0xEDB88320#32, crc_state := c', crc_ptr := 0#2,
        port_uo_out := b2 >>> 7, flag_z := false, flag_c := !(b2.getLsbD 6),
        pm_hi := pmh, pm_lo := pml, stall_rd := srd } := by
    show fwRun mem 48 s99 = _; rw [hl3.1, hs99]; rfl
  have hl4 := fcs_loop mem (f2 >>> 7) b3 0xFD#8 wc a (b2 >>> 7) pmh pml c' 0#2 srd
    false (!(b2.getLsbD 6)) hcode s147 hs147
  let s195 := fwRun mem 48 s147
  have hs195 : s195 =
      { coreResetState with
        fetch_valid := true, pc := 0x85#8, regs := ⟨f3 >>> 7, b0, 0xFC#8, 0xFF#8⟩,
        wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true,
        crc_poly := 0xEDB88320#32, crc_state := c', crc_ptr := 1#2,
        port_uo_out := b3 >>> 7, flag_z := true, flag_c := !(b3.getLsbD 6),
        pm_hi := pmh, pm_lo := pml, stall_rd := srd } := by
    show fwRun mem 48 s147 = _; rw [hl4.1, hs147]; rfl
  have hend := fcs_end mem (f3 >>> 7) b0 0xFC#8 c' 1#2 a (b3 >>> 7) pmh pml wc srd
    true (!(b3.getLsbD 6)) hcode s195 hs195
  have h198 : (198 : Nat) = 3 + (48 + (48 + (48 + (48 + 3)))) := rfl
  refine ⟨?_, ?_⟩
  · rw [h198, fwRun_add, fwRun_add, fwRun_add, fwRun_add, fwRun_add]
    exact congrArg CoreState.pc hend.1
  · rw [h198, fwLine_add, fwLine_add, fwLine_add, fwLine_add, fwLine_add]
    change fwLine mem 3 s ++ (fwLine mem 48 s3 ++ (fwLine mem 48 s51 ++
      (fwLine mem 48 s99 ++ (fwLine mem 48 s147 ++ fwLine mem 3 s195)))) = _
    rw [hh.2, hl1.2, hl2.2, hl3.2, hl4.2, hend.2]
    rw [bv8_shr7_lsb0 f0, bv8_shr7_lsb0 f1, bv8_shr7_lsb0 f2, bv8_shr7_lsb0 f3]
    exact fcs_line_telescope (x.getLsbD 0) f0 f1 f2 f3

/-- Inductive payload-table walk from `octet_bit0` (`0x29`) through `fcs_end` (`0x88`):
    for ANY table length `table.length` (`a.toNat + table.length < 256`) and ANY 16-bit table
    words `w ∈ table` whose high bytes are non-zero (`w.extractLsb' 8 8 ≠ 0`) followed by a
    `0x0000` (`NOP`) terminator, `eth_10bt_p` emits the exact Manchester-encoded waveform of
    `u :: table_low_bytes ++ live_crc32_fcs_bytes`. -/
theorem payload_loop (mem : Mem256)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a) :
    ∀ (table : List (BitVec 16)) (u r2 a p pmh pml wc : BitVec 8) (c : BitVec 32)
      (srd : BitVec 2) (fz fc : Bool) (s : CoreState),
      a.toNat + table.length < 256 →
      (∀ (i : Nat) (hi : i < table.length), memRead8 mem (a + BitVec.ofNat 8 i) = table[i]) →
      (∀ w ∈ table, w.extractLsb' 8 8 ≠ 0#8) →
      memRead8 mem (a + BitVec.ofNat 8 table.length) = 0x0000#16 →
      s =
        { coreResetState with
          fetch_valid := true, pc := 0x29#8, regs := ⟨u, u ^^^ 0xFF#8, r2, 0xFF#8⟩,
          wait_cnt := wc, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true,
          crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2,
          port_uo_out := p, flag_z := fz, flag_c := fc,
          pm_hi := pmh, pm_lo := pml, stall_rd := srd } →
      let octets := u :: table.map (fun w => w.extractLsb' 0 8)
      let finalCrc := p1Steps c 0xEDB88320#32 0x1F#5 true (bytesBitsLsb octets)
      (fwRun mem (48 * (table.length + 5)) s).pc = 0x88#8 ∧
      fwLine mem (48 * (table.length + 5)) s =
        manchesterBits (bytesBitsLsb (octets ++ eth10btFcsBytes finalCrc)) := by
  intro table
  induction table with
  | nil =>
    intro u r2 a p pmh pml wc c srd fz fc s _ _ _ hterm hs
    have ha0 : a + BitVec.ofNat 8 0 = a := by simp
    simp only [List.length_nil] at hterm
    rw [ha0] at hterm
    have hh7 := head7 mem u r2 0x0000#16 c a p pmh pml wc srd fz fc hcode hterm s hs
    have hhi0 : (0x0000#16 : BitVec 16).extractLsb' 8 8 = 0#8 := rfl
    have hlo0 : (0x0000#16 : BitVec 16).extractLsb' 0 8 = 0#8 := rfl
    have hfcs := fcs_all32 mem (u >>> 7) ((u ^^^ 0xFF#8) >>> 7)
      (p1Steps c 0xEDB88320#32 0x1F#5 true
        [u.getLsbD 0, u.getLsbD 1, u.getLsbD 2, u.getLsbD 3,
         u.getLsbD 4, u.getLsbD 5, u.getLsbD 6])
      (a + 1#8) (u >>> 6) pmh 0#8 wc 0b10#2 true (u.getLsbD 6) hcode
      (bv8_inv_shr7_lsb0 u) (fwRun mem 42 s)
      (by rw [hh7.1, hs, hhi0, hlo0]; rfl)
    have h240 : 48 * (([] : List (BitVec 16)).length + 5) = 42 + 198 := rfl
    refine ⟨?_, ?_⟩
    · rw [h240, fwRun_add]; exact hfcs.1
    · rw [h240, fwLine_add, hh7.2, hfcs.2, p1_octet_head7_tail1, bv8_shr7_lsb0]
      simp [bytesBitsLsb, manchesterBits_append, manchesterBits_byteBits,
        manchesterByte, manchesterBit]
  | cons w rest ih =>
    intro u r2 a p pmh pml wc c srd fz fc s hbound hmem hnz hterm hs
    have hw_mem : memRead8 mem a = w := by
      have h0 := hmem 0 (by simp)
      have ha0 : a + BitVec.ofNat 8 0 = a := by simp
      rw [ha0] at h0
      exact h0
    have hw_nz : w.extractLsb' 8 8 ≠ 0#8 := hnz w (by simp)
    have hh7 := head7 mem u r2 w c a p pmh pml wc srd fz fc hcode hw_mem s hs
    let y := w.extractLsb' 0 8
    let c7 := p1Steps c 0xEDB88320#32 0x1F#5 true
      [u.getLsbD 0, u.getLsbD 1, u.getLsbD 2, u.getLsbD 3,
       u.getLsbD 4, u.getLsbD 5, u.getLsbD 6]
    have hite : (if w.extractLsb' 8 8 = 0#8 then (0x52#8 : BitVec 8) else 0x23#8) = 0x23#8 := by
      simp [hw_nz]
    have ht7 := tail7 mem (u >>> 7) ((u ^^^ 0xFF#8) >>> 7) y c7
      (a + 1#8) (u >>> 6) pmh y wc 0b10#2 (w.extractLsb' 8 8 == 0#8) (u.getLsbD 6)
      hcode (bv8_inv_shr7_lsb0 u) (fwRun mem 42 s)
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
      intro i hi
      rw [hadd_shift i]
      exact hmem (i + 1) (by simp; omega)
    have hrest_nz : ∀ w' ∈ rest, w'.extractLsb' 8 8 ≠ 0#8 :=
      fun w' hw' => hnz w' (List.mem_cons_of_mem w hw')
    have hrest_term : memRead8 mem ((a + 1#8) + BitVec.ofNat 8 rest.length) = 0x0000#16 := by
      rw [hadd_shift rest.length]
      exact hterm
    let cu := p1Steps c 0xEDB88320#32 0x1F#5 true (byteBits true u)
    have hrec := ih y y (a + 1#8) (u >>> 7) pmh y wc cu 0b10#2
      ((y ^^^ 0xFF#8) == 0#8) (u.getLsbD 6) (fwRun mem 6 (fwRun mem 42 s))
      ha1_bound hrest_mem hrest_nz hrest_term
      (by rw [ht7.1, hh7.1, hs, hite, p1_octet_head7_tail1])
    have hcyc : 48 * ((w :: rest).length + 5) = 42 + (6 + 48 * (rest.length + 5)) := by
      simp only [List.length_cons]; omega
    refine ⟨?_, ?_⟩
    · rw [hcyc, fwRun_add, fwRun_add]; exact hrec.1
    · rw [hcyc, fwLine_add, fwLine_add, hh7.2, ht7.2, hrec.2, bv8_shr7_lsb0]
      have hcrc_eq :
          p1Steps cu 0xEDB88320#32 0x1F#5 true (bytesBitsLsb (y :: rest.map (fun w => w.extractLsb' 0 8))) =
          p1Steps c 0xEDB88320#32 0x1F#5 true (bytesBitsLsb (u :: (w :: rest).map (fun w => w.extractLsb' 0 8))) := by
        dsimp only [cu, y]
        simp only [List.map_cons, bytesBitsLsb, p1Steps_append]
      dsimp only at hcrc_eq ⊢
      rw [hcrc_eq]
      dsimp only [y]
      simp [bytesBitsLsb, manchesterBits_append, manchesterBits_byteBits,
        manchesterByte, manchesterBit]

/-- L9.F1: Quantified End-to-End `eth_10bt_p` Frame Timing Theorem (All Payloads & Table Lengths) —
    For ANY 256-word memory `mem : Mem256` whose code region (`0..147`) equals the committed
    `eth_10bt_p.hex`, and ANY payload table `table : List (BitVec 16)` (`148 + table.length < 256`)
    of non-zero-high-byte words at `0x94 ..` terminated by `0x0000` (`NOP`):
    1. Across the 39-cycle prologue, `TD+` (`port_uo_out[0]`) stays quiescent low (`false`);
    2. Across the `48 * (table.length + 5)`-cycle frame body (preamble, SFD, Ethernet/IP/UDP
       payload, and live 32-bit IEEE 802.3 FCS), `TD+` equals `manchesterBits (eth10btFrameBits table)`;
    3. Every transition in the frame body occurs strictly on the **3-cycle half-bit grid**
       (`(t + 1) % 3 = 0`); and
    4. Every one of the `8 * (table.length + 5)` frame bits has a **mandatory mid-bit transition**
       between cycle `6*i + 2` and cycle `6*i + 3`! -/
theorem eth10btP_frame_manchester_grid_and_midbit
    (mem : Mem256) (table : List (BitVec 16))
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (hlen : 148 + table.length < 256)
    (htable_mem : ∀ (i : Nat) (hi : i < table.length),
      memRead8 mem (0x94#8 + BitVec.ofNat 8 i) = table[i])
    (htable_nz : ∀ w ∈ table, w.extractLsb' 8 8 ≠ 0#8)
    (hterm : memRead8 mem (0x94#8 + BitVec.ofNat 8 table.length) = 0x0000#16) :
    let s0 := { coreResetState with fetch_valid := true }
    let sBody := fwRun mem 39 s0
    let bodyCycles := 48 * (table.length + 5)
    let bodyLine := fwLine mem bodyCycles sBody
    fwLine mem (39 + bodyCycles) s0 = List.replicate 39 false ++ bodyLine ∧
    bodyLine = manchesterBits (eth10btFrameBits table) ∧
    (∀ t, t + 1 < bodyLine.length → bodyLine[t]? ≠ bodyLine[t + 1]? → (t + 1) % 3 = 0) ∧
    (∀ (i : Nat) (_ : i < 8 * (table.length + 5)),
      bodyLine[6 * i + 2]? ≠ bodyLine[6 * i + 3]?) := by
  have hpro := prologue39 mem hcode
  have h94 : (0x94#8 : BitVec 8).toNat + table.length < 256 := hlen
  have hbody := payload_loop mem hcode table 0x55#8 0#8 0x94#8 0#8 0#8 0#8 1#8
    0x26B6A4C8#32 0#2 false false (fwRun mem 39 { coreResetState with fetch_valid := true })
    h94 htable_mem htable_nz hterm hpro.1
  dsimp only at hbody ⊢
  have hline_eq : fwLine mem (48 * (table.length + 5))
      (fwRun mem 39 { coreResetState with fetch_valid := true }) =
      manchesterBits (eth10btFrameBits table) := hbody.2
  refine ⟨?_, hline_eq, ?_, ?_⟩
  · rw [fwLine_add, hpro.2]
  · intro t ht hchg
    rw [hline_eq] at ht hchg
    exact manchesterBits_transition_on_3cycle_grid (eth10btFrameBits table) t ht hchg
  · intro i hi
    rw [hline_eq]
    have hi' : i < (eth10btFrameBits table).length := by
      rw [eth10btFrameBits_length]; exact hi
    exact (manchesterBits_midbit_transition (eth10btFrameBits table) i hi').2.2

/-! ## Instantiation on the Committed `eth_10bt_p.hex` Image & Layer 3 SRAM Bisimulation -/

/-- The committed `eth_10bt_p.hex` image as a 256-word `Mem256`. -/
def eth10btPMem (a : Fin 256) : BitVec 16 :=
  eth10btPWord (BitVec.ofNat 8 a.val)

/-- The 67 committed preamble/SFD/Ethernet/IPv4/UDP table words (`0x94..0xD6`) of `eth_10bt_p.hex`. -/
def committedEth10btPTable : List (BitVec 16) :=
  (List.range 67).map (fun i => eth10btPWord (BitVec.ofNat 8 (148 + i)))

private theorem memRead8_eth10btPMem (a : BitVec 8) :
    memRead8 eth10btPMem a = eth10btPWord a := by
  simp only [memRead8, eth10btPMem]
  congr 1
  apply BitVec.eq_of_toNat_eq
  simp

private theorem all_bv8_check_timing (p : BitVec 8 → Bool)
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

/-- L9.F2: Concrete Instantiation on Committed `eth_10bt_p.hex` (`67` table words, `72` octets =
    `576` Manchester bits = `3,456` frame-body cycles after the `39`-cycle prologue):
    every transition sits on the 3-cycle half-bit grid and every one of the 576 bits has a
    mandatory mid-bit transition. -/
theorem eth10btP_committed_image_frame_theorem :
    let s0 := { coreResetState with fetch_valid := true }
    let sBody := fwRun eth10btPMem 39 s0
    let bodyLine := fwLine eth10btPMem 3456 sBody
    committedEth10btPTable.length = 67 ∧
    fwLine eth10btPMem (39 + 3456) s0 = List.replicate 39 false ++ bodyLine ∧
    bodyLine = manchesterBits (eth10btFrameBits committedEth10btPTable) ∧
    (∀ t, t + 1 < bodyLine.length → bodyLine[t]? ≠ bodyLine[t + 1]? → (t + 1) % 3 = 0) ∧
    (∀ (i : Nat) (_ : i < 576), bodyLine[6 * i + 2]? ≠ bodyLine[6 * i + 3]?) := by
  have hlen67 : committedEth10btPTable.length = 67 := by simp [committedEth10btPTable]
  have hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 eth10btPMem a = eth10btPWord a :=
    fun a _ => memRead8_eth10btPMem a
  have hbound : 148 + committedEth10btPTable.length < 256 := by rw [hlen67]; decide
  have hmem : ∀ (i : Nat) (hi : i < committedEth10btPTable.length),
      memRead8 eth10btPMem (0x94#8 + BitVec.ofNat 8 i) = committedEth10btPTable[i] := by
    intro i hi
    rw [memRead8_eth10btPMem]
    simp only [committedEth10btPTable, List.getElem_map, List.getElem_range]
    congr 1
    rw [hlen67] at hi
    apply BitVec.eq_of_toNat_eq
    have hlt : 148 + i < 256 := by omega
    simp [BitVec.toNat_add, BitVec.toNat_ofNat, Nat.mod_eq_of_lt hlt]
  have hnz_all : committedEth10btPTable.all (fun w => w.extractLsb' 8 8 != 0#8) = true := rfl
  have hnz : ∀ w ∈ committedEth10btPTable, w.extractLsb' 8 8 ≠ 0#8 := by
    intro w hw
    have hb := List.all_eq_true.mp hnz_all w hw
    exact bne_iff_ne.mp hb
  have hterm : memRead8 eth10btPMem (0x94#8 + BitVec.ofNat 8 committedEth10btPTable.length) = 0x0000#16 := by
    rw [hlen67, memRead8_eth10btPMem]
    rfl
  have hmain := eth10btP_frame_manchester_grid_and_midbit eth10btPMem committedEth10btPTable
    hcode hbound hmem hnz hterm
  dsimp only at hmain ⊢
  rw [hlen67] at hmain
  refine ⟨hlen67, ?_⟩
  simpa using hmain

/-- Quiescent external pin stream `(0, 0, 0)` connecting `asyncIdealRun` and `fwRun`. -/
def quiescentPins : Nat → BitVec 8 × BitVec 8 × BitVec 16 :=
  fun _ => (0#8, 0#8, 0#16)

private theorem asyncIdealRun_quiescent_eq_fwRun (mem : Mem256) :
    ∀ (n t0 : Nat) (s : CoreState),
      asyncIdealRun mem quiescentPins t0 n s = fwRun mem n s
  | 0, _, _ => rfl
  | n + 1, t0, s => asyncIdealRun_quiescent_eq_fwRun mem n (t0 + 1) (fwStep mem s)

/-- L9.F3: Layer 3 Physical 1-Cycle Synchronous-SRAM + Fetch-Ahead Bridge —
    For ANY read-only 256-word SRAM image `mem` (`∀ a, isReadOnlySramWord (mem a) = true`,
    which holds for `eth10btPMem` and every `LDI` payload table) and ANY power-up SRAM output
    latch `latch0`, `n + 1` cycles of the physical synchronous-SRAM + fetch-ahead `protocol_core`
    from `coreResetState` reach the exact same `CoreState` (and `port_uo_out` `TD+` register)
    as `fwRun mem n { coreResetState with fetch_valid := true }` — carrying `L9.F1` and `L9.F2`
    directly onto the synchronous-SRAM core shifted by DR 0005's `+1` priming cycle! -/
theorem eth10btP_syncSram_frame_bridge
    (mem : Mem256)
    (hro : ∀ a : Fin 256, isReadOnlySramWord (mem a) = true)
    (latch0 : BitVec 16) (n : Nat) :
    (syncSramRun mem quiescentPins 0 (n + 1) (coreResetState, latch0)).1 =
      fwRun mem n { coreResetState with fetch_valid := true } ∧
    (∀ a : Fin 256, isReadOnlySramWord (eth10btPMem a) = true) := by
  have hbi := fetchAhead_bisimulates_asyncMachine_shifted_by_1 mem hro quiescentPins latch0 n
  rw [asyncIdealRun_quiescent_eq_fwRun] at hbi
  have hro_p : ∀ addr : BitVec 8, isReadOnlySramWord (eth10btPWord addr) = true :=
    all_bv8_check_timing _ rfl
  exact ⟨hbi, fun a => hro_p (BitVec.ofNat 8 a.val)⟩

end Layer9FirmwareTiming
