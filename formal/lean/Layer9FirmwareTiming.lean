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
theorem tail7 (mem : Mem256) (x q y : BitVec 8) (c : BitVec 32) (a p pmh pml : BitVec 8) (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (hq : q.getLsbD 0 = !(x.getLsbD 0))
    (s : CoreState) (hs : s = { coreResetState with fetch_valid := true, pc := 0x23#8, regs := ⟨x, q, y, 0xFF#8⟩, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true, crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2, port_uo_out := p, flag_z := fz, flag_c := fc, pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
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
theorem head7 (mem : Mem256) (u r2 : BitVec 8) (w : BitVec 16) (c : BitVec 32) (a p pmh pml : BitVec 8) (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (hm : memRead8 mem a = w)
    (s : CoreState) (hs : s = { coreResetState with fetch_valid := true, pc := 0x29#8, regs := ⟨u, u ^^^ 0xFF#8, r2, 0xFF#8⟩, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true, crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2, port_uo_out := p, flag_z := fz, flag_c := fc, pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
    fwRun mem 42 s = { s with pc := if w.extractLsb' 8 8 = 0#8 then 0x52#8 else 0x23#8, regs := ⟨u >>> 7, (u ^^^ 0xFF#8) >>> 7, w.extractLsb' 0 8, 0xFF#8⟩, pm_addr_r := a + 1#8, pm_lo := w.extractLsb' 0 8, stall_rd := 0b10#2, flag_z := (w.extractLsb' 8 8 == 0#8), flag_c := u.getLsbD 6, port_uo_out := u >>> 6, crc_state := p1Steps c 0xEDB88320#32 0x1F#5 true [u.getLsbD 0, u.getLsbD 1, u.getLsbD 2, u.getLsbD 3, u.getLsbD 4, u.getLsbD 5, u.getLsbD 6] } ∧
    fwLine mem 42 s = [!(u.getLsbD 0), !(u.getLsbD 0), !(u.getLsbD 0), u.getLsbD 0, u.getLsbD 0, u.getLsbD 0, !(u.getLsbD 1), !(u.getLsbD 1), !(u.getLsbD 1), u.getLsbD 1, u.getLsbD 1, u.getLsbD 1, !(u.getLsbD 2), !(u.getLsbD 2), !(u.getLsbD 2), u.getLsbD 2, u.getLsbD 2, u.getLsbD 2, !(u.getLsbD 3), !(u.getLsbD 3), !(u.getLsbD 3), u.getLsbD 3, u.getLsbD 3, u.getLsbD 3, !(u.getLsbD 4), !(u.getLsbD 4), !(u.getLsbD 4), u.getLsbD 4, u.getLsbD 4, u.getLsbD 4, !(u.getLsbD 5), !(u.getLsbD 5), !(u.getLsbD 5), u.getLsbD 5, u.getLsbD 5, u.getLsbD 5, !(u.getLsbD 6), !(u.getLsbD 6), !(u.getLsbD 6), u.getLsbD 6, u.getLsbD 6, u.getLsbD 6] := by
  have w29 : memRead8 mem 0x29#8 = 0xA600#16 := hcode _ (by decide)
  have w2A : memRead8 mem 0x2A#8 = 0xA013#16 := hcode _ (by decide)
  have w2B : memRead8 mem 0x2B#8 = 0x8400#16 := hcode _ (by decide)
  have w2C : memRead8 mem 0x2C#8 = 0xA200#16 := hcode _ (by decide)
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
  have w45 : memRead8 mem 0x45#8 = 0x0000#16 := hcode _ (by decide)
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
  simp only [fwStep, asyncIdealStep] at c30
  rw [← c29, w45] at c30
  simp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreExecuting, coreRctlVal, RegFile.read, RegFile.write, decodeWord, coreResetState, OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO, CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT, CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF, BitVec.extractLsb'_append_eq_left, BitVec.extractLsb'_append_eq_right, p1Mask, getByte32, ff8_eq_allOnes] at c30
  generalize h31 : fwStep mem s30 = s31
  have c31 := h31
  simp only [fwStep, asyncIdealStep] at c31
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
    rw [← c1, ← c2, ← c3, ← c4, ← c5, ← c6, ← c7, ← c8, ← c9, ← c10, ← c11, ← c12, ← c13, ← c14, ← c15, ← c16, ← c17, ← c18, ← c19, ← c20, ← c21, ← c22, ← c23, ← c24, ← c25, ← c26, ← c27, ← c28, ← c29, ← c30, ← c31, ← c32, ← c33, ← c34, ← c35, ← c36, ← c37, ← c38, ← c39, ← c40, ← c41, ← c42]
    try simp
/-- `0x52..0x54`, 3 cycles: first half-bit of the frame's last bit and the first `CRC_NEXT`
byte (`crc_ptr = 0`). -/
theorem fcs_head (mem : Mem256) (x q r2 : BitVec 8) (c : BitVec 32) (a p pmh pml : BitVec 8) (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (hq : q.getLsbD 0 = !(x.getLsbD 0))
    (s : CoreState) (hs : s = { coreResetState with fetch_valid := true, pc := 0x52#8, regs := ⟨x, q, r2, 0xFF#8⟩, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true, crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := 0#2, port_uo_out := p, flag_z := fz, flag_c := fc, pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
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
theorem fcs_end (mem : Mem256) (x b r : BitVec 8) (c : BitVec 32) (pt : BitVec 2) (a p pmh pml : BitVec 8) (srd : BitVec 2) (fz fc : Bool)
    (hcode : ∀ a : BitVec 8, a.toNat < 148 → memRead8 mem a = eth10btPWord a)
    (s : CoreState) (hs : s = { coreResetState with fetch_valid := true, pc := 0x85#8, regs := ⟨x, b, r, 0xFF#8⟩, pm_addr_r := a, crc_wm1 := 0x1F#5, crc_refl := true, crc_poly := 0xEDB88320#32, crc_state := c, crc_ptr := pt, port_uo_out := p, flag_z := fz, flag_c := fc, pm_hi := pmh, pm_lo := pml, stall_rd := srd }) :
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

end Layer9FirmwareTiming
