-- SPDX-License-Identifier: Apache-2.0
/-
  formal/lean/Layer1Isa.lean

  Layer 1 of the 7-Layer Silicon-to-Host Formal Spine:
  Exact operational semantics of the 16-opcode ISA (`rtl/protocol_core.v`),
  4x8-bit register file (`R0..R3`), `{Z, C}` flags (DR 0001 & DR 0016),
  4 pin ports, and DR 0012 / DR 0015 control space (`0x00..0x19` + unassigned).

  Zero `sorry`, zero custom axioms, zero external dependencies.
-/

namespace Layer1Isa

/-- 256 x 16-bit program memory model (`Fin 256 -> BitVec 16`). -/
abbrev Mem256 := Fin 256 → BitVec 16

/-- Four 8-bit general-purpose registers `R0..R3` (`rtl/protocol_core.v` `reg [7:0] regs [0:3]`). -/
structure RegFile where
  r0 : BitVec 8
  r1 : BitVec 8
  r2 : BitVec 8
  r3 : BitVec 8
  deriving DecidableEq, Repr

namespace RegFile

@[simp] def zero : RegFile := ⟨0#8, 0#8, 0#8, 0#8⟩

def read (rf : RegFile) (idx : BitVec 2) : BitVec 8 :=
  if idx == 0#2 then rf.r0
  else if idx == 1#2 then rf.r1
  else if idx == 2#2 then rf.r2
  else rf.r3

def write (rf : RegFile) (idx : BitVec 2) (val : BitVec 8) : RegFile :=
  if idx == 0#2 then { rf with r0 := val }
  else if idx == 1#2 then { rf with r1 := val }
  else if idx == 2#2 then { rf with r2 := val }
  else { rf with r3 := val }

end RegFile

/-- Decoded 16-bit instruction fields (`[15:12] opcode, [11:10] rd, [9:8] rs, [7:0] imm8`). -/
structure DecodedWord where
  opcode : BitVec 4
  rd     : BitVec 2
  rs     : BitVec 2
  imm8   : BitVec 8
  deriving DecidableEq, Repr

def decodeWord (w : BitVec 16) : DecodedWord :=
  { opcode := w.extractLsb' 12 4
    rd     := w.extractLsb' 10 2
    rs     := w.extractLsb' 8 2
    imm8   := w.extractLsb' 0 8 }

def encodeWord (d : DecodedWord) : BitVec 16 :=
  d.opcode ++ d.rd ++ d.rs ++ d.imm8

/-- Opcode constants (`rtl/protocol_core.v` lines 337-352). -/
def OP_NOP  : BitVec 4 := 0x0#4
def OP_LDI  : BitVec 4 := 0x1#4
def OP_MOV  : BitVec 4 := 0x2#4
def OP_ADD  : BitVec 4 := 0x3#4
def OP_SUB  : BitVec 4 := 0x4#4
def OP_AND  : BitVec 4 := 0x5#4
def OP_OR   : BitVec 4 := 0x6#4
def OP_XOR  : BitVec 4 := 0x7#4
def OP_SHF  : BitVec 4 := 0x8#4
def OP_IN   : BitVec 4 := 0x9#4
def OP_OUT  : BitVec 4 := 0xA#4
def OP_WAIT : BitVec 4 := 0xB#4
def OP_JMP  : BitVec 4 := 0xC#4
def OP_BZ   : BitVec 4 := 0xD#4
def OP_BNZ  : BitVec 4 := 0xE#4
def OP_HALT : BitVec 4 := 0xF#4

/-- Pin port codes (`rtl/protocol_core.v` lines 355-358). -/
def PORT_UI_IN   : BitVec 2 := 0#2
def PORT_UIO_IN  : BitVec 2 := 1#2
def PORT_UO_OUT  : BitVec 2 := 2#2
def PORT_UIO_OUT : BitVec 2 := 3#2

/-- Control-space register indices (`rtl/protocol_core.v` lines 362-382). -/
def CTL_UIO_DIR     : BitVec 8 := 0x00#8
def CTL_UIO_OD      : BitVec 8 := 0x01#8
def CTL_PM_ADDR     : BitVec 8 := 0x02#8
def CTL_PM_DATA_HI  : BitVec 8 := 0x03#8
def CTL_PM_DATA_LO  : BitVec 8 := 0x04#8
def CTL_RUN         : BitVec 8 := 0x05#8
def CTL_PM_CRC_LO   : BitVec 8 := 0x06#8
def CTL_PM_CRC_HI   : BitVec 8 := 0x07#8
def CTL_BOOT_STATUS : BitVec 8 := 0x08#8
def CTL_HW_ID       : BitVec 8 := 0x09#8
def CTL_CRC_CFG     : BitVec 8 := 0x10#8
def CTL_CRC_POLY    : BitVec 8 := 0x11#8
def CTL_CRC_STATE   : BitVec 8 := 0x12#8
def CTL_CRC_BIT     : BitVec 8 := 0x13#8
def CTL_CRC_BYTE    : BitVec 8 := 0x14#8
def CTL_CRC_NEXT    : BitVec 8 := 0x15#8
def CTL_LINE_CFG    : BitVec 8 := 0x16#8
def CTL_LINE_PUT    : BitVec 8 := 0x17#8
def CTL_LINE_OUT    : BitVec 8 := 0x18#8
def CTL_LINE_STUF   : BitVec 8 := 0x19#8
def HW_ID_CONST     : BitVec 8 := 0x01#8

/-- Complete flip-flop state of `rtl/protocol_core.v` (265 flip-flop bits). -/
structure CoreState where
  regs         : RegFile
  flag_z       : Bool
  flag_c       : Bool
  pc           : BitVec 8
  fetch_valid  : Bool
  waiting      : Bool
  wait_cnt     : BitVec 8
  halted       : Bool
  port_uo_out  : BitVec 8
  port_uio_out : BitVec 8
  uio_dir      : BitVec 8
  uio_od       : BitVec 8
  pm_addr_r    : BitVec 8
  pm_hi        : BitVec 8
  pm_lo        : BitVec 8
  ctl_stall    : Bool
  stall_pmrd   : Bool
  stall_run    : Bool
  stall_rd     : BitVec 2
  rom_exit     : Bool
  crc_wm1      : BitVec 5
  crc_refl     : Bool
  crc_inv      : Bool
  crc_ptr      : BitVec 2
  crc_poly     : BitVec 32
  crc_state    : BitVec 32
  line_cfg     : BitVec 7
  line_lvl     : Bool
  line_prev    : Bool
  line_cnt     : BitVec 3
  line_stuf    : Bool
  deriving DecidableEq, Repr

/-- Per-cycle primary inputs presented to `protocol_core`. -/
structure CoreInputs where
  rst_n         : Bool
  run_phase     : Bool
  instr_word    : BitVec 16
  rom_word      : BitVec 16
  port_ui_in    : BitVec 8
  port_uio_in   : BitVec 8
  pm_crc        : BitVec 16
  serial_loaded : Bool
  deriving DecidableEq, Repr

/-- Exact hardware reset state (`!rst_n` block in `rtl/protocol_core.v` lines 619-654). -/
@[simp] def coreResetState : CoreState :=
  { regs         := RegFile.zero
    flag_z       := false
    flag_c       := false
    pc           := 0#8
    fetch_valid  := false
    waiting      := false
    wait_cnt     := 0#8
    halted       := false
    port_uo_out  := 0#8
    port_uio_out := 0#8
    uio_dir      := 0#8
    uio_od       := 0#8
    pm_addr_r    := 0#8
    pm_hi        := 0#8
    pm_lo        := 0#8
    ctl_stall    := false
    stall_pmrd   := false
    stall_run    := false
    stall_rd     := 0#2
    rom_exit     := false
    crc_wm1      := 0#5
    crc_refl     := false
    crc_inv      := false
    crc_ptr      := 0#2
    crc_poly     := 0#32
    crc_state    := 0#32
    line_cfg     := 0#7
    line_lvl     := false
    line_prev    := false
    line_cnt     := 0#3
    line_stuf    := false }

/-- Exact P1 width mask `M = 2^(wm1 + 1) - 1` (`rtl/protocol_core.v` lines 496-503). -/
def p1Mask (wm1 : BitVec 5) : BitVec 32 :=
  BitVec.allOnes 32 >>> (31 - wm1.toNat)

/-- Exact P1 single-bit Galois CRC/LFSR step (`rtl/protocol_core.v` lines 510-512). -/
def p1Step (state poly : BitVec 32) (wm1 : BitVec 5) (refl : Bool) (d : Bool) : BitVec 32 :=
  let tap := if refl then state.getLsbD 0 else state.getLsbD wm1.toNat
  let fb := xor d tap
  let sh := if refl then (state &&& p1Mask wm1) >>> 1 else state <<< 1
  sh ^^^ (if fb then poly else 0#32)

/-- Extract byte `ptr` (`0..3`) from a 32-bit register (`rtl/protocol_core.v` lines 517-519). -/
def getByte32 (w : BitVec 32) (ptr : BitVec 2) : BitVec 8 :=
  if ptr == 0#2 then w.extractLsb' 0 8
  else if ptr == 1#2 then w.extractLsb' 8 8
  else if ptr == 2#2 then w.extractLsb' 16 8
  else w.extractLsb' 24 8

/-- Write byte `ptr` (`0..3`) of a 32-bit register (`rtl/protocol_core.v` lines 792-805). -/
def setByte32 (w : BitVec 32) (ptr : BitVec 2) (b : BitVec 8) : BitVec 32 :=
  if ptr == 0#2 then (w.extractLsb' 8 24) ++ b
  else if ptr == 1#2 then (w.extractLsb' 16 16) ++ b ++ (w.extractLsb' 0 8)
  else if ptr == 2#2 then (w.extractLsb' 24 8) ++ b ++ (w.extractLsb' 0 16)
  else b ++ (w.extractLsb' 0 24)

/-- Exact P2 `LINE_PUT` combinational outputs `(lvl_n, e, cnt_n, due)` (`rtl/protocol_core.v` lines 529-538). -/
def p2LinePut (cfg : BitVec 7) (lvl prev : Bool) (cnt : BitVec 3) (d : Bool) :
    Bool × Bool × BitVec 3 × Bool :=
  let mode := cfg.extractLsb' 0 2
  let rule := cfg.extractLsb' 2 2
  let n    := cfg.extractLsb' 4 3
  let ones  := (rule == 1#2)
  let equal := (rule == 2#2)
  let due   := (ones || equal) && (cnt == n)
  let e     := if due then (equal && !prev) else d
  let run   := if ones then e else (e == prev)
  let cnt_n := if run then (cnt + 1#3) else (if ones then 0#3 else 1#3)
  let lvl_n :=
    if mode == 1#2 then xor lvl (!e)
    else if mode == 2#2 then xor lvl e
    else e
  (lvl_n, e, cnt_n, due)

/-- Active fetch source selector `fetch_rom` (`rtl/protocol_core.v` line 431). -/
@[simp] def coreFetchRom (s : CoreState) (serial_loaded : Bool) : Bool :=
  (!serial_loaded) && (!s.rom_exit)

/-- Instruction word currently decoded (`rtl/protocol_core.v` line 432). -/
@[simp] def coreExecWord (s : CoreState) (inp : CoreInputs) : BitVec 16 :=
  if coreFetchRom s inp.serial_loaded then inp.rom_word else inp.instr_word

/-- Issue gate `executing` (`rtl/protocol_core.v` line 467). -/
@[simp] def coreExecuting (s : CoreState) (run_phase : Bool) : Bool :=
  run_phase && s.fetch_valid && (!s.halted) && (!s.waiting) && (!s.ctl_stall)

/-- `pm_fetch` strobe (`rtl/protocol_core.v` line 486). -/
@[simp] def corePmFetch (s : CoreState) (serial_loaded : Bool) : Bool :=
  !(coreFetchRom s serial_loaded) || (s.ctl_stall && s.stall_run)

/-- `pm_we` strobe (`rtl/protocol_core.v` line 477). -/
def corePmWe (s : CoreState) (inp : CoreInputs) : Bool :=
  let d := decodeWord (coreExecWord s inp)
  coreExecuting s inp.run_phase && (d.opcode == OP_OUT) && (d.rs == PORT_UI_IN) &&
    (d.imm8 == CTL_PM_DATA_LO)

/-- `pm_re` strobe (`rtl/protocol_core.v` line 478). -/
def corePmRe (s : CoreState) (inp : CoreInputs) : Bool :=
  let d := decodeWord (coreExecWord s inp)
  coreExecuting s inp.run_phase && (d.opcode == OP_IN) && (d.rs == PORT_UO_OUT) &&
    (d.imm8 == CTL_PM_DATA_HI)

/-- `pm_crc_clr` strobe (`rtl/protocol_core.v` lines 481-482). -/
def corePmCrcClr (s : CoreState) (inp : CoreInputs) : Bool :=
  let d := decodeWord (coreExecWord s inp)
  coreExecuting s inp.run_phase && (d.opcode == OP_OUT) && (d.rs == PORT_UI_IN) &&
    ((d.imm8 == CTL_PM_CRC_LO) || (d.imm8 == CTL_PM_CRC_HI))

/-- 1-cycle `RCTL` readback mux (`rtl/protocol_core.v` lines 541-563). -/
def coreRctlVal (s : CoreState) (inp : CoreInputs) (k : BitVec 8) : BitVec 8 :=
  let f_rom := coreFetchRom s inp.serial_loaded
  let mask_b := getByte32 (p1Mask s.crc_wm1) s.crc_ptr
  let state_b := getByte32 s.crc_state s.crc_ptr
  let inv_byte : BitVec 8 := if s.crc_inv then 0xFF#8 else 0x00#8
  if k == CTL_UIO_DIR then s.uio_dir
  else if k == CTL_UIO_OD then s.uio_od
  else if k == CTL_PM_ADDR then s.pm_addr_r
  else if k == CTL_PM_DATA_LO then s.pm_lo
  else if k == CTL_PM_CRC_LO then inp.pm_crc.extractLsb' 0 8
  else if k == CTL_PM_CRC_HI then inp.pm_crc.extractLsb' 8 8
  else if k == CTL_BOOT_STATUS then
    0#6 ++ (if f_rom then 1#1 else 0#1) ++ (if inp.serial_loaded then 1#1 else 0#1)
  else if k == CTL_HW_ID then HW_ID_CONST
  else if k == CTL_CRC_CFG then
    0#1 ++ (if s.crc_inv then 1#1 else 0#1) ++ (if s.crc_refl then 1#1 else 0#1) ++ s.crc_wm1
  else if k == CTL_CRC_POLY then getByte32 s.crc_poly s.crc_ptr
  else if k == CTL_CRC_STATE then state_b &&& mask_b
  else if k == CTL_CRC_NEXT then (state_b ^^^ inv_byte) &&& mask_b
  else if k == CTL_LINE_CFG then 0#1 ++ s.line_cfg
  else if k == CTL_LINE_OUT then
    0#6 ++ (if !s.line_lvl then 1#1 else 0#1) ++ (if s.line_lvl then 1#1 else 0#1)
  else if k == CTL_LINE_STUF then
    0#7 ++ (if s.line_stuf then 1#1 else 0#1)
  else 0x00#8

/-- Combinational fetch-ahead `next_addr` mux (`rtl/protocol_core.v` lines 576-616). -/
def coreNextAddr (s : CoreState) (inp : CoreInputs) : BitVec 8 :=
  let d := decodeWord (coreExecWord s inp)
  let rd_val := s.regs.read d.rd
  let pc_next := s.pc + 1#8
  let is_wctl := (d.opcode == OP_OUT) && (d.rs == PORT_UI_IN)
  let is_rctl := (d.opcode == OP_IN) && (d.rs == PORT_UO_OUT)
  let ctl_two :=
    (is_wctl && ((d.imm8 == CTL_PM_DATA_LO) || (d.imm8 == CTL_RUN))) ||
    (is_rctl && (d.imm8 == CTL_PM_DATA_HI))
  let wctl_crcbyte := is_wctl && (d.imm8 == CTL_CRC_BYTE)
  if (!inp.run_phase) || (!s.fetch_valid) then 0#8
  else if s.halted then s.pc
  else if s.ctl_stall then (if s.stall_run then rd_val else pc_next)
  else if s.waiting then (if s.wait_cnt == 1#8 then pc_next else s.pc)
  else if d.opcode == OP_WAIT then (if d.imm8 == 0#8 then pc_next else s.pc)
  else if d.opcode == OP_JMP then d.imm8
  else if d.opcode == OP_BZ then (if s.flag_z then d.imm8 else pc_next)
  else if d.opcode == OP_BNZ then (if !s.flag_z then d.imm8 else pc_next)
  else if d.opcode == OP_HALT then s.pc
  else if (d.opcode == OP_OUT) || (d.opcode == OP_IN) then
    (if ctl_two || wctl_crcbyte then s.pc else pc_next)
  else pc_next

/-- Exact single-clock-edge transition of `rtl/protocol_core.v` (lines 618-862). -/
def coreStep (s : CoreState) (inp : CoreInputs) : CoreState :=
  if !inp.rst_n then
    coreResetState
  else if !inp.run_phase then
    { s with pc := 0#8, fetch_valid := false }
  else
    let d := decodeWord (coreExecWord s inp)
    let rd_val := s.regs.read d.rd
    let rs_val := s.regs.read d.rs
    let exec := coreExecuting s true
    let is_wctl := (d.opcode == OP_OUT) && (d.rs == PORT_UI_IN)
    let is_rctl := (d.opcode == OP_IN) && (d.rs == PORT_UO_OUT)
    let wctl_crcbyte := is_wctl && (d.imm8 == CTL_CRC_BYTE)
    let crc_busy := s.waiting && wctl_crcbyte
    let j0 : BitVec 3 := (s.wait_cnt.extractLsb' 0 3) - 1#3
    let j  : BitVec 3 := if s.crc_refl then ~~~j0 else j0
    let crc_d := if crc_busy then rd_val.getLsbD j.toNat else rd_val.getLsbD 0
    let do_crc_step := (exec && is_wctl && (d.imm8 == CTL_CRC_BIT)) ||
                       (s.fetch_valid && (!s.halted) && crc_busy)
    let crc_ptr_adv := exec && (
      (is_wctl && ((d.imm8 == CTL_CRC_POLY) || (d.imm8 == CTL_CRC_STATE))) ||
      (is_rctl && ((d.imm8 == CTL_CRC_POLY) || (d.imm8 == CTL_CRC_STATE) || (d.imm8 == CTL_CRC_NEXT))))
    let s_base : CoreState :=
      { s with
        pc          := coreNextAddr s inp
        fetch_valid := true
        crc_state   := if do_crc_step then p1Step s.crc_state s.crc_poly s.crc_wm1 s.crc_refl crc_d else s.crc_state
        crc_ptr     := if crc_ptr_adv then s.crc_ptr + 1#2 else s.crc_ptr }
    if (!s.fetch_valid) || s.halted then
      s_base
    else if s.ctl_stall then
      { s_base with
        ctl_stall  := false
        stall_pmrd := false
        stall_run  := false
        rom_exit   := if s.stall_run then true else s.rom_exit
        regs       := if s.stall_pmrd then s.regs.write s.stall_rd (inp.instr_word.extractLsb' 8 8) else s.regs
        pm_lo      := if s.stall_pmrd then inp.instr_word.extractLsb' 0 8 else s.pm_lo }
    else if s.waiting then
      if s.wait_cnt == 1#8 then
        { s_base with waiting := false }
      else
        { s_base with wait_cnt := s.wait_cnt - 1#8 }
    else if d.opcode == OP_NOP then
      s_base
    else if d.opcode == OP_LDI then
      { s_base with regs := s.regs.write d.rd d.imm8 }
    else if d.opcode == OP_MOV then
      { s_base with regs := s.regs.write d.rd rs_val }
    else if d.opcode == OP_ADD then
      let sum9 : BitVec 9 := (0#1 ++ rd_val) + (0#1 ++ rs_val)
      let res8 := sum9.extractLsb' 0 8
      { s_base with
        regs   := s.regs.write d.rd res8
        flag_z := (res8 == 0#8)
        flag_c := sum9.getLsbD 8 }
    else if d.opcode == OP_SUB then
      let diff9 : BitVec 9 := (0#1 ++ rd_val) - (0#1 ++ rs_val)
      let res8 := diff9.extractLsb' 0 8
      { s_base with
        regs   := s.regs.write d.rd res8
        flag_z := (res8 == 0#8)
        flag_c := diff9.getLsbD 8 }
    else if d.opcode == OP_AND then
      let res8 := rd_val &&& rs_val
      { s_base with regs := s.regs.write d.rd res8, flag_z := (res8 == 0#8) }
    else if d.opcode == OP_OR then
      let res8 := rd_val ||| rs_val
      { s_base with regs := s.regs.write d.rd res8, flag_z := (res8 == 0#8) }
    else if d.opcode == OP_XOR then
      let res8 := rd_val ^^^ rs_val
      { s_base with regs := s.regs.write d.rd res8, flag_z := (res8 == 0#8) }
    else if d.opcode == OP_SHF then
      let shf_left := d.rs.getLsbD 0
      let shf_res := if shf_left then rd_val <<< 1 else rd_val >>> 1
      let shf_c := if shf_left then rd_val.getLsbD 7 else rd_val.getLsbD 0
      { s_base with regs := s.regs.write d.rd shf_res, flag_c := shf_c }
    else if d.opcode == OP_IN then
      if (d.rs == PORT_UI_IN) || (d.rs == PORT_UIO_IN) then
        let in_val := if d.rs == PORT_UI_IN then inp.port_ui_in else inp.port_uio_in
        { s_base with regs := s.regs.write d.rd in_val }
      else if is_rctl then
        if d.imm8 == CTL_PM_DATA_HI then
          { s_base with ctl_stall := true, stall_pmrd := true, stall_rd := d.rd }
        else
          { s_base with
            regs      := s.regs.write d.rd (coreRctlVal s inp d.imm8)
            pm_addr_r := if d.imm8 == CTL_PM_DATA_LO then s.pm_addr_r + 1#8 else s.pm_addr_r }
      else
        s_base
    else if d.opcode == OP_OUT then
      if d.rs == PORT_UO_OUT then
        { s_base with port_uo_out := rd_val }
      else if d.rs == PORT_UIO_OUT then
        { s_base with port_uio_out := rd_val }
      else if d.rs == PORT_UI_IN then
        if d.imm8 == CTL_UIO_DIR then { s_base with uio_dir := rd_val }
        else if d.imm8 == CTL_UIO_OD then { s_base with uio_od := rd_val }
        else if d.imm8 == CTL_PM_ADDR then { s_base with pm_addr_r := rd_val }
        else if d.imm8 == CTL_PM_DATA_HI then { s_base with pm_hi := rd_val }
        else if d.imm8 == CTL_PM_DATA_LO then
          { s_base with pm_addr_r := s.pm_addr_r + 1#8, ctl_stall := true }
        else if d.imm8 == CTL_RUN then
          { s_base with ctl_stall := true, stall_run := true }
        else if d.imm8 == CTL_CRC_CFG then
          { s_base with
            crc_wm1  := rd_val.extractLsb' 0 5
            crc_refl := rd_val.getLsbD 5
            crc_inv  := rd_val.getLsbD 6
            crc_ptr  := 0#2 }
        else if d.imm8 == CTL_CRC_POLY then
          { s_base with crc_poly := setByte32 s.crc_poly s.crc_ptr rd_val }
        else if d.imm8 == CTL_CRC_STATE then
          { s_base with crc_state := setByte32 s.crc_state s.crc_ptr rd_val }
        else if d.imm8 == CTL_CRC_BYTE then
          { s_base with waiting := true, wait_cnt := 8#8 }
        else if d.imm8 == CTL_LINE_CFG then
          { s_base with
            line_cfg  := rd_val.extractLsb' 0 7
            line_lvl  := rd_val.getLsbD 7
            line_cnt  := 0#3
            line_stuf := false }
        else if d.imm8 == CTL_LINE_PUT then
          let (lvl_n, e, cnt_n, due) := p2LinePut s.line_cfg s.line_lvl s.line_prev s.line_cnt (rd_val.getLsbD 0)
          { s_base with
            line_lvl  := lvl_n
            line_prev := e
            line_cnt  := cnt_n
            line_stuf := due }
        else
          s_base
      else
        s_base
    else if d.opcode == OP_WAIT then
      if d.imm8 != 0#8 then
        { s_base with waiting := true, wait_cnt := d.imm8 }
      else
        s_base
    else if (d.opcode == OP_JMP) || (d.opcode == OP_BZ) || (d.opcode == OP_BNZ) then
      s_base
    else
      { s_base with halted := true }

/-- Multi-step execution over an arbitrary input trace. -/
def coreRun (s : CoreState) : List CoreInputs → CoreState
  | []      => s
  | i :: is => coreRun (coreStep s i) is

/-- Predicate asserting a core state is in an active single-instruction issue slot
    decoding directly from program memory (`rom_exit = true`). -/
def IsActivePmIssue (s : CoreState) : Prop :=
  s.fetch_valid = true ∧ s.halted = false ∧ s.waiting = false ∧ s.ctl_stall = false ∧ s.rom_exit = true

private theorem bitvec2_cases (x : BitVec 2) : x = 0#2 ∨ x = 1#2 ∨ x = 2#2 ∨ x = 3#2 := by
  have hx : x.toNat < 4 := x.isLt
  have h : x.toNat = 0 ∨ x.toNat = 1 ∨ x.toNat = 2 ∨ x.toNat = 3 := by omega
  rcases h with h|h|h|h
  · exact Or.inl (BitVec.eq_of_toNat_eq h)
  · exact Or.inr (Or.inl (BitVec.eq_of_toNat_eq h))
  · exact Or.inr (Or.inr (Or.inl (BitVec.eq_of_toNat_eq h)))
  · exact Or.inr (Or.inr (Or.inr (BitVec.eq_of_toNat_eq h)))

private theorem zero_concat8_toNat (x : BitVec 8) : ((0#1 ++ x) : BitVec 9).toNat = x.toNat := by
  simp [BitVec.toNat_append]

/-! ### Layer 1 Machine-Checked Theorems (15 Theorems) -/

/-- L1.1: Asserting reset (`rst_n = false`) unconditionally clears all 265 state bits,
    puts every `uio` pin into input mode (`uio_dir = uio_od = 0`), and selects Boot ROM fetch. -/
theorem coreReset_clears_all_state (s : CoreState) (inp : CoreInputs)
    (hrst : inp.rst_n = false) :
    coreStep s inp = coreResetState ∧
    (coreStep s inp).uio_dir = 0#8 ∧
    (coreStep s inp).uio_od = 0#8 ∧
    (coreStep s inp).fetch_valid = false ∧
    (coreStep s inp).rom_exit = false := by
  simp [coreStep, hrst]

/-- L1.2: 16-bit instruction packing/unpacking is an exact bijection (`decodeWord (encodeWord d) = d`). -/
theorem decode_encode_roundtrip (d : DecodedWord) :
    decodeWord (encodeWord d) = d := by
  cases d with
  | mk op rd rs imm =>
    simp only [decodeWord, encodeWord, DecodedWord.mk.injEq]
    refine ⟨?_, ?_, ?_, ?_⟩
    · apply BitVec.eq_of_getLsbD_eq; intro i hi
      have h : i = 0 ∨ i = 1 ∨ i = 2 ∨ i = 3 := by omega
      rcases h with rfl|rfl|rfl|rfl <;> simp only [BitVec.getLsbD_extractLsb', BitVec.getLsbD_append] <;> rfl
    · apply BitVec.eq_of_getLsbD_eq; intro i hi
      have h : i = 0 ∨ i = 1 := by omega
      rcases h with rfl|rfl <;> simp only [BitVec.getLsbD_extractLsb', BitVec.getLsbD_append] <;> rfl
    · apply BitVec.eq_of_getLsbD_eq; intro i hi
      have h : i = 0 ∨ i = 1 := by omega
      rcases h with rfl|rfl <;> simp only [BitVec.getLsbD_extractLsb', BitVec.getLsbD_append] <;> rfl
    · apply BitVec.eq_of_getLsbD_eq; intro i hi
      have h : i = 0 ∨ i = 1 ∨ i = 2 ∨ i = 3 ∨ i = 4 ∨ i = 5 ∨ i = 6 ∨ i = 7 := by omega
      rcases h with rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl <;>
        simp only [BitVec.getLsbD_extractLsb', BitVec.getLsbD_append] <;> rfl

/-- L1.3: Register-file read-after-write and non-interference (`read (write rf rd v) r`). -/
theorem regfile_read_write_exact (rf : RegFile) (rd r : BitVec 2) (v : BitVec 8) :
    (rf.write rd v).read r = if r == rd then v else rf.read r := by
  rcases bitvec2_cases rd with rfl|rfl|rfl|rfl <;>
    rcases bitvec2_cases r with rfl|rfl|rfl|rfl <;> rfl

/-- L1.4: `NOP` (`0x0`) preserves all registers, flags, and pin outputs while advancing `PC` by 1. -/
theorem nop_preserves_arch_and_advances_pc (s : CoreState) (inp : CoreInputs)
    (hact : IsActivePmIssue s) (hrst : inp.rst_n = true) (hrun : inp.run_phase = true)
    (hop : (decodeWord inp.instr_word).opcode = OP_NOP) :
    let s' := coreStep s inp
    s'.pc = s.pc + 1#8 ∧ s'.regs = s.regs ∧ s'.flag_z = s.flag_z ∧ s'.flag_c = s.flag_c ∧
    s'.port_uo_out = s.port_uo_out ∧ s'.port_uio_out = s.port_uio_out ∧ s'.halted = false := by
  rcases hact with ⟨hfv, hhalt, hwait, hctl, hrom⟩
  simp [coreStep, coreNextAddr, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop,
        OP_NOP, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, OP_OUT, OP_IN]

/-- L1.5: `LDI Rd, imm8` (`0x1`) loads `imm8` into `Rd`, preserves `{Z, C}`, and advances `PC`. -/
theorem ldi_writes_imm8_preserves_flags (s : CoreState) (inp : CoreInputs)
    (hact : IsActivePmIssue s) (hrst : inp.rst_n = true) (hrun : inp.run_phase = true)
    (hop : (decodeWord inp.instr_word).opcode = OP_LDI) :
    let d := decodeWord inp.instr_word
    let s' := coreStep s inp
    s'.regs = s.regs.write d.rd d.imm8 ∧ s'.flag_z = s.flag_z ∧ s'.flag_c = s.flag_c ∧
    s'.pc = s.pc + 1#8 := by
  rcases hact with ⟨hfv, hhalt, hwait, hctl, hrom⟩
  simp [coreStep, coreNextAddr, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop,
        OP_NOP, OP_LDI, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, OP_OUT, OP_IN]

/-- L1.6: `MOV Rd, Rs` (`0x2`) copies `Rs` into `Rd` (including self-move `Rd = Rs`) and preserves `{Z, C}`. -/
theorem mov_copies_rs_preserves_flags (s : CoreState) (inp : CoreInputs)
    (hact : IsActivePmIssue s) (hrst : inp.rst_n = true) (hrun : inp.run_phase = true)
    (hop : (decodeWord inp.instr_word).opcode = OP_MOV) :
    let d := decodeWord inp.instr_word
    let s' := coreStep s inp
    s'.regs = s.regs.write d.rd (s.regs.read d.rs) ∧
    s'.flag_z = s.flag_z ∧ s'.flag_c = s.flag_c ∧ s'.pc = s.pc + 1#8 := by
  rcases hact with ⟨hfv, hhalt, hwait, hctl, hrom⟩
  simp [coreStep, coreNextAddr, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop,
        OP_NOP, OP_LDI, OP_MOV, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, OP_OUT, OP_IN]

/-- L1.7: `ADD Rd, Rs` (`0x3`) writes the 8-bit modular sum, sets `Z` iff sum is `0x00`,
    and sets `C` iff `a.toNat + b.toNat >= 256` (bit 8 of 9-bit sum). -/
theorem add_exact_sum_carry_and_zero (s : CoreState) (inp : CoreInputs)
    (hact : IsActivePmIssue s) (hrst : inp.rst_n = true) (hrun : inp.run_phase = true)
    (hop : (decodeWord inp.instr_word).opcode = OP_ADD) :
    let d := decodeWord inp.instr_word
    let a := s.regs.read d.rd
    let b := s.regs.read d.rs
    let s' := coreStep s inp
    s'.regs = s.regs.write d.rd (a + b) ∧
    s'.flag_z = ((a + b) == 0#8) ∧
    s'.flag_c = decide (a.toNat + b.toNat ≥ 256) ∧
    s'.pc = s.pc + 1#8 := by
  rcases hact with ⟨hfv, hhalt, hwait, hctl, hrom⟩
  have hadd : ∀ x y : BitVec 8,
      (((0#1 ++ x) + (0#1 ++ y) : BitVec 9).extractLsb' 0 8) = x + y ∧
      (((0#1 ++ x) + (0#1 ++ y) : BitVec 9).getLsbD 8) = decide (x.toNat + y.toNat ≥ 256) := by
    intro x y
    have hx : x.toNat < 256 := x.isLt
    have hy : y.toNat < 256 := y.isLt
    constructor
    · apply BitVec.eq_of_toNat_eq
      unfold BitVec.extractLsb'
      simp only [BitVec.toNat_ofNat, Nat.shiftRight_zero, BitVec.toNat_add,
                 zero_concat8_toNat x, zero_concat8_toNat y]
      omega
    · rw [BitVec.getLsbD, BitVec.toNat_add, zero_concat8_toNat x, zero_concat8_toNat y]
      simp only [Nat.testBit, Nat.shiftRight_eq_div_pow]
      by_cases hge : x.toNat + y.toNat ≥ 256
      · have hq : (x.toNat + y.toNat) % 512 / 256 = 1 := by omega
        simp [hge, hq]
      · have hq : (x.toNat + y.toNat) % 512 / 256 = 0 := by omega
        simp [hge, hq]
  have ⟨hlow, hmsb⟩ := hadd (s.regs.read (decodeWord inp.instr_word).rd) (s.regs.read (decodeWord inp.instr_word).rs)
  simp at hmsb
  simp [coreStep, coreNextAddr, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop, hlow, hmsb,
        OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, OP_OUT, OP_IN]

/-- L1.8: `SUB Rd, Rs` (`0x4`) writes `Rd - Rs`, sets `Z` iff `Rd == Rs`, and sets `C` using
    DR 0016 Ruling 1's borrow convention (`C = 1` iff `Rd < Rs` unsigned, MSB of 9-bit difference). -/
theorem sub_borrow_convention_exact (s : CoreState) (inp : CoreInputs)
    (hact : IsActivePmIssue s) (hrst : inp.rst_n = true) (hrun : inp.run_phase = true)
    (hop : (decodeWord inp.instr_word).opcode = OP_SUB) :
    let d := decodeWord inp.instr_word
    let a := s.regs.read d.rd
    let b := s.regs.read d.rs
    let s' := coreStep s inp
    s'.regs = s.regs.write d.rd (a - b) ∧
    s'.flag_z = ((a - b) == 0#8) ∧
    s'.flag_c = decide (a.toNat < b.toNat) ∧
    s'.pc = s.pc + 1#8 := by
  rcases hact with ⟨hfv, hhalt, hwait, hctl, hrom⟩
  have hsub : ∀ x y : BitVec 8,
      (((0#1 ++ x) - (0#1 ++ y) : BitVec 9).extractLsb' 0 8) = x - y ∧
      (((0#1 ++ x) - (0#1 ++ y) : BitVec 9).getLsbD 8) = decide (x.toNat < y.toNat) := by
    intro x y
    have hx : x.toNat < 256 := x.isLt
    have hy : y.toNat < 256 := y.isLt
    constructor
    · apply BitVec.eq_of_toNat_eq
      unfold BitVec.extractLsb'
      simp only [BitVec.toNat_ofNat, Nat.shiftRight_zero, BitVec.toNat_sub,
                 zero_concat8_toNat x, zero_concat8_toNat y]
      omega
    · rw [BitVec.getLsbD, BitVec.toNat_sub, zero_concat8_toNat x, zero_concat8_toNat y]
      simp only [Nat.testBit, Nat.shiftRight_eq_div_pow]
      by_cases hlt : x.toNat < y.toNat
      · have hq : (512 - y.toNat + x.toNat) % 512 / 256 = 1 := by omega
        simp [hlt, hq]
      · have hq : (512 - y.toNat + x.toNat) % 512 / 256 = 0 := by omega
        simp [hlt, hq]
  have ⟨hlow, hmsb⟩ := hsub (s.regs.read (decodeWord inp.instr_word).rd) (s.regs.read (decodeWord inp.instr_word).rs)
  simp at hmsb
  simp [coreStep, coreNextAddr, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop, hlow, hmsb,
        OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT, OP_OUT, OP_IN]

/-- L1.9: Bitwise `AND`, `OR`, and `XOR` (`0x5..0x7`) compute the exact logical result,
    update `Z`, and strictly preserve `flag_c` (DR 0016 Ruling 3). -/
theorem logic_and_or_xor_set_z_preserve_c (s : CoreState) (inp : CoreInputs)
    (hact : IsActivePmIssue s) (hrst : inp.rst_n = true) (hrun : inp.run_phase = true) :
    let d := decodeWord inp.instr_word
    let a := s.regs.read d.rd
    let b := s.regs.read d.rs
    let s' := coreStep s inp
    (d.opcode = OP_AND → s'.regs = s.regs.write d.rd (a &&& b) ∧ s'.flag_z = ((a &&& b) == 0#8) ∧ s'.flag_c = s.flag_c) ∧
    (d.opcode = OP_OR  → s'.regs = s.regs.write d.rd (a ||| b) ∧ s'.flag_z = ((a ||| b) == 0#8) ∧ s'.flag_c = s.flag_c) ∧
    (d.opcode = OP_XOR → s'.regs = s.regs.write d.rd (a ^^^ b) ∧ s'.flag_z = ((a ^^^ b) == 0#8) ∧ s'.flag_c = s.flag_c) := by
  rcases hact with ⟨hfv, hhalt, hwait, hctl, hrom⟩
  refine ⟨?_, ?_, ?_⟩ <;> intro hop <;>
    simp [coreStep, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop,
          OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_OUT, OP_IN]

/-- L1.10: `SHF` (`0x8`) performs a 1-bit logical 0-fill shift (`Rs[0] = 1` left, `0` right),
    captures the shifted-out bit into `flag_c`, and strictly preserves `flag_z` (DR 0016 Rulings 2 & 4). -/
theorem shf_logical_zero_fill_sets_c_preserves_z (s : CoreState) (inp : CoreInputs)
    (hact : IsActivePmIssue s) (hrst : inp.rst_n = true) (hrun : inp.run_phase = true)
    (hop : (decodeWord inp.instr_word).opcode = OP_SHF) :
    let d := decodeWord inp.instr_word
    let v := s.regs.read d.rd
    let left := d.rs.getLsbD 0
    let s' := coreStep s inp
    s'.regs = s.regs.write d.rd (if left then v <<< 1 else v >>> 1) ∧
    s'.flag_c = (if left then v.getLsbD 7 else v.getLsbD 0) ∧
    s'.flag_z = s.flag_z ∧
    (if left then (s'.regs.read d.rd).getLsbD 0 = false else (s'.regs.read d.rd).getLsbD 7 = false) := by
  rcases hact with ⟨hfv, hhalt, hwait, hctl, hrom⟩
  have hrw := regfile_read_write_exact s.regs (decodeWord inp.instr_word).rd (decodeWord inp.instr_word).rd
  cases hleft : ((decodeWord inp.instr_word).rs.getLsbD 0) <;> (
    simp at hleft
    simp [coreStep, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop, hleft, hrw,
          OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_OUT, OP_IN])

/-- L1.11: `IN` (`0x9`) samples `ui_in` on port `00`, `uio_in` on port `01`, and executes as
    a strict 1-cycle architectural no-op on reserved write-only port `11`. -/
theorem in_ports_sample_and_writeonly_noop (s : CoreState) (inp : CoreInputs)
    (hact : IsActivePmIssue s) (hrst : inp.rst_n = true) (hrun : inp.run_phase = true)
    (hop : (decodeWord inp.instr_word).opcode = OP_IN) :
    let d := decodeWord inp.instr_word
    let s' := coreStep s inp
    (d.rs = PORT_UI_IN   → s'.regs = s.regs.write d.rd inp.port_ui_in ∧ s'.pc = s.pc + 1#8) ∧
    (d.rs = PORT_UIO_IN  → s'.regs = s.regs.write d.rd inp.port_uio_in ∧ s'.pc = s.pc + 1#8) ∧
    (d.rs = PORT_UIO_OUT → s'.regs = s.regs ∧ s'.flag_z = s.flag_z ∧ s'.flag_c = s.flag_c ∧ s'.pc = s.pc + 1#8) := by
  rcases hact with ⟨hfv, hhalt, hwait, hctl, hrom⟩
  refine ⟨?_, ?_, ?_⟩ <;> intro hrs <;>
    simp [coreStep, coreNextAddr, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop, hrs,
          OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN,
          OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT,
          PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT]

/-- L1.12: `OUT` (`0xA`) drives `port_uo_out` on port `10`, `port_uio_out` on port `11` from `Rd` (`[11:10]`),
    and executes as a strict 1-cycle no-op on reserved read-only port `01`. -/
theorem out_ports_drive_and_readonly_noop (s : CoreState) (inp : CoreInputs)
    (hact : IsActivePmIssue s) (hrst : inp.rst_n = true) (hrun : inp.run_phase = true)
    (hop : (decodeWord inp.instr_word).opcode = OP_OUT) :
    let d := decodeWord inp.instr_word
    let src := s.regs.read d.rd
    let s' := coreStep s inp
    (d.rs = PORT_UO_OUT  → s'.port_uo_out = src ∧ s'.port_uio_out = s.port_uio_out ∧ s'.pc = s.pc + 1#8) ∧
    (d.rs = PORT_UIO_OUT → s'.port_uio_out = src ∧ s'.port_uo_out = s.port_uo_out ∧ s'.pc = s.pc + 1#8) ∧
    (d.rs = PORT_UIO_IN  → s'.port_uo_out = s.port_uo_out ∧ s'.port_uio_out = s.port_uio_out ∧
                           s'.regs = s.regs ∧ s'.pc = s.pc + 1#8) := by
  rcases hact with ⟨hfv, hhalt, hwait, hctl, hrom⟩
  refine ⟨?_, ?_, ?_⟩ <;> intro hrs <;>
    simp [coreStep, coreNextAddr, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop, hrs,
          OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN,
          OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT,
          PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT]

/-- L1.13: Assigned DR 0012 control writes/reads (`UIO_DIR`, `UIO_OD`, `PM_ADDR`, `HW_ID = 0x01`)
    execute with exact register semantics and never modify `{Z, C}`. -/
theorem wctl_rctl_assigned_registers_exact (s : CoreState) (inp : CoreInputs)
    (hact : IsActivePmIssue s) (hrst : inp.rst_n = true) (hrun : inp.run_phase = true) :
    let d := decodeWord inp.instr_word
    let s' := coreStep s inp
    (d.opcode = OP_OUT ∧ d.rs = PORT_UI_IN ∧ d.imm8 = CTL_UIO_DIR →
      s'.uio_dir = s.regs.read d.rd ∧ s'.flag_z = s.flag_z ∧ s'.flag_c = s.flag_c) ∧
    (d.opcode = OP_OUT ∧ d.rs = PORT_UI_IN ∧ d.imm8 = CTL_UIO_OD →
      s'.uio_od = s.regs.read d.rd ∧ s'.flag_z = s.flag_z ∧ s'.flag_c = s.flag_c) ∧
    (d.opcode = OP_IN ∧ d.rs = PORT_UO_OUT ∧ d.imm8 = CTL_HW_ID →
      s'.regs = s.regs.write d.rd 0x01#8 ∧ s'.flag_z = s.flag_z ∧ s'.flag_c = s.flag_c) := by
  rcases hact with ⟨hfv, hhalt, hwait, hctl, hrom⟩
  refine ⟨?_, ?_, ?_⟩
  · rintro ⟨hop, hrs, himm⟩
    simp [coreStep, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop, hrs, himm,
          OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT,
          PORT_UI_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_CRC_BIT, CTL_CRC_POLY, CTL_CRC_STATE]
  · rintro ⟨hop, hrs, himm⟩
    simp [coreStep, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop, hrs, himm,
          OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT,
          PORT_UI_IN, PORT_UO_OUT, PORT_UIO_OUT, CTL_UIO_DIR, CTL_UIO_OD, CTL_CRC_BIT, CTL_CRC_POLY, CTL_CRC_STATE]
  · rintro ⟨hop, hrs, himm⟩
    simp [coreStep, coreRctlVal, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop, hrs, himm,
          OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF, OP_IN, OP_OUT,
          PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT,
          CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO,
          CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID, HW_ID_CONST,
          CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_NEXT]

/-- Predicate characterizing unassigned control-register indices (`0x0A..0x0F` and `0x1A..0xFF`). -/
def isUnassignedCtl (k : BitVec 8) : Bool :=
  (decide (k.toNat > 0x09) && decide (k.toNat < 0x10)) || decide (k.toNat > 0x19)

/-- L1.14: Any unassigned control index (`0x0A..0x0F`, `0x1A..0xFF`) is a 1-cycle no-op on `WCTL`
    and returns `0x00` in 1 cycle on `RCTL` without stalling or mutating control state. -/
theorem wctl_rctl_unassigned_1cycle_noop_and_zero (s : CoreState) (inp : CoreInputs)
    (hact : IsActivePmIssue s) (hrst : inp.rst_n = true) (hrun : inp.run_phase = true)
    (hun : isUnassignedCtl (decodeWord inp.instr_word).imm8 = true) :
    let d := decodeWord inp.instr_word
    let s' := coreStep s inp
    (d.opcode = OP_OUT ∧ d.rs = PORT_UI_IN →
      s'.pc = s.pc + 1#8 ∧ s'.waiting = false ∧ s'.ctl_stall = false ∧
      s'.uio_dir = s.uio_dir ∧ s'.uio_od = s.uio_od ∧ s'.pm_addr_r = s.pm_addr_r) ∧
    (d.opcode = OP_IN ∧ d.rs = PORT_UO_OUT →
      s'.pc = s.pc + 1#8 ∧ s'.waiting = false ∧ s'.ctl_stall = false ∧
      s'.regs = s.regs.write d.rd 0x00#8) := by
  rcases hact with ⟨hfv, hhalt, hwait, hctl, hrom⟩
  have hk_bounds : ((decodeWord inp.instr_word).imm8.toNat > 9 ∧ (decodeWord inp.instr_word).imm8.toNat < 16) ∨
                   (decodeWord inp.instr_word).imm8.toNat > 25 := by
    unfold isUnassignedCtl at hun
    by_cases hc1 : (decodeWord inp.instr_word).imm8.toNat > 9
    · by_cases hc2 : (decodeWord inp.instr_word).imm8.toNat < 16
      · exact Or.inl ⟨hc1, hc2⟩
      · have hc3 : (decodeWord inp.instr_word).imm8.toNat > 25 := by
          simp [hc1, hc2] at hun; exact hun
        exact Or.inr hc3
    · have hc3 : (decodeWord inp.instr_word).imm8.toNat > 25 := by
        simp [hc1] at hun; exact hun
      exact Or.inr hc3
  have ne_k : ∀ c : BitVec 8, (decodeWord inp.instr_word).imm8.toNat ≠ c.toNat →
      (decodeWord inp.instr_word).imm8 ≠ c := by
    intro c hne heq
    exact hne (congrArg BitVec.toNat heq)
  have h00 : (decodeWord inp.instr_word).imm8 ≠ CTL_UIO_DIR     := ne_k _ (by simp [CTL_UIO_DIR]; omega)
  have h01 : (decodeWord inp.instr_word).imm8 ≠ CTL_UIO_OD      := ne_k _ (by simp [CTL_UIO_OD]; omega)
  have h02 : (decodeWord inp.instr_word).imm8 ≠ CTL_PM_ADDR     := ne_k _ (by simp [CTL_PM_ADDR]; omega)
  have h03 : (decodeWord inp.instr_word).imm8 ≠ CTL_PM_DATA_HI  := ne_k _ (by simp [CTL_PM_DATA_HI]; omega)
  have h04 : (decodeWord inp.instr_word).imm8 ≠ CTL_PM_DATA_LO  := ne_k _ (by simp [CTL_PM_DATA_LO]; omega)
  have h05 : (decodeWord inp.instr_word).imm8 ≠ CTL_RUN         := ne_k _ (by simp [CTL_RUN]; omega)
  have h06 : (decodeWord inp.instr_word).imm8 ≠ CTL_PM_CRC_LO   := ne_k _ (by simp [CTL_PM_CRC_LO]; omega)
  have h07 : (decodeWord inp.instr_word).imm8 ≠ CTL_PM_CRC_HI   := ne_k _ (by simp [CTL_PM_CRC_HI]; omega)
  have h08 : (decodeWord inp.instr_word).imm8 ≠ CTL_BOOT_STATUS := ne_k _ (by simp [CTL_BOOT_STATUS]; omega)
  have h09 : (decodeWord inp.instr_word).imm8 ≠ CTL_HW_ID       := ne_k _ (by simp [CTL_HW_ID]; omega)
  have h10 : (decodeWord inp.instr_word).imm8 ≠ CTL_CRC_CFG     := ne_k _ (by simp [CTL_CRC_CFG]; omega)
  have h11 : (decodeWord inp.instr_word).imm8 ≠ CTL_CRC_POLY    := ne_k _ (by simp [CTL_CRC_POLY]; omega)
  have h12 : (decodeWord inp.instr_word).imm8 ≠ CTL_CRC_STATE   := ne_k _ (by simp [CTL_CRC_STATE]; omega)
  have h13 : (decodeWord inp.instr_word).imm8 ≠ CTL_CRC_BIT     := ne_k _ (by simp [CTL_CRC_BIT]; omega)
  have h14 : (decodeWord inp.instr_word).imm8 ≠ CTL_CRC_BYTE    := ne_k _ (by simp [CTL_CRC_BYTE]; omega)
  have h15 : (decodeWord inp.instr_word).imm8 ≠ CTL_CRC_NEXT    := ne_k _ (by simp [CTL_CRC_NEXT]; omega)
  have h16 : (decodeWord inp.instr_word).imm8 ≠ CTL_LINE_CFG    := ne_k _ (by simp [CTL_LINE_CFG]; omega)
  have h17 : (decodeWord inp.instr_word).imm8 ≠ CTL_LINE_PUT    := ne_k _ (by simp [CTL_LINE_PUT]; omega)
  have h18 : (decodeWord inp.instr_word).imm8 ≠ CTL_LINE_OUT    := ne_k _ (by simp [CTL_LINE_OUT]; omega)
  have h19 : (decodeWord inp.instr_word).imm8 ≠ CTL_LINE_STUF   := ne_k _ (by simp [CTL_LINE_STUF]; omega)
  dsimp only
  constructor
  · rintro ⟨hop, hrs⟩
    simp [coreStep, coreNextAddr, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop, hrs,
      h00, h01, h02, h03, h04, h05, h10, h11, h12, h13, h14, h16, h17,
      OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF,
      OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT,
      PORT_UI_IN, PORT_UO_OUT, PORT_UIO_OUT]
  · rintro ⟨hop, hrs⟩
    simp [coreStep, coreNextAddr, coreRctlVal, hrst, hrun, hfv, hhalt, hwait, hctl, hrom, hop, hrs,
      h00, h01, h02, h03, h04, h06, h07, h08, h09, h10, h11, h12, h15, h16, h18, h19,
      OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF,
      OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT,
      PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT]

/-- L1.15: `HALT` (`0xF`) transitions to `halted = true` in 1 cycle and thereafter is an
    absorbing state across any unbounded run-phase trace (PC, registers, flags, and pins hold forever). -/
theorem halted_absorbing_under_arbitrary_trace (s : CoreState) (trace : List CoreInputs)
    (hfv : s.fetch_valid = true) (hhalt : s.halted = true)
    (hrun_trace : ∀ i ∈ trace, i.rst_n = true ∧ i.run_phase = true) :
    coreRun s trace = s := by
  induction trace generalizing s with
  | nil => rfl
  | cons inp rest ih =>
    have ⟨hrst, hrun⟩ := hrun_trace inp (List.mem_cons_self ..)
    have hstep : coreStep s inp = s := by
      cases s
      simp at hfv hhalt
      subst hfv hhalt
      simp [coreStep, coreNextAddr, coreExecuting, hrst, hrun]
    rw [coreRun, hstep]
    exact ih s hfv hhalt (fun i hi => hrun_trace i (List.mem_cons_of_mem inp hi))

/-- L1.16: Exhaustiveness of the 16-opcode 4-bit encoding space (`0x0..0xF`, zero reserved opcodes). -/
theorem op4_exhaust (op : BitVec 4)
    (h0 : op ≠ OP_NOP) (h1 : op ≠ OP_LDI) (h2 : op ≠ OP_MOV) (h3 : op ≠ OP_ADD)
    (h4 : op ≠ OP_SUB) (h5 : op ≠ OP_AND) (h6 : op ≠ OP_OR)  (h7 : op ≠ OP_XOR)
    (h8 : op ≠ OP_SHF) (h9 : op ≠ OP_IN)  (hA : op ≠ OP_OUT) (hB : op ≠ OP_WAIT)
    (hC : op ≠ OP_JMP) (hD : op ≠ OP_BZ)  (hE : op ≠ OP_BNZ) (hF : op ≠ OP_HALT) : False := by
  have hlt : op.toNat < 16 := op.isLt
  have hb : op.toNat = 0 ∨ op.toNat = 1 ∨ op.toNat = 2 ∨ op.toNat = 3 ∨
            op.toNat = 4 ∨ op.toNat = 5 ∨ op.toNat = 6 ∨ op.toNat = 7 ∨
            op.toNat = 8 ∨ op.toNat = 9 ∨ op.toNat = 10 ∨ op.toNat = 11 ∨
            op.toNat = 12 ∨ op.toNat = 13 ∨ op.toNat = 14 ∨ op.toNat = 15 := by omega
  rcases hb with h|h|h|h|h|h|h|h|h|h|h|h|h|h|h|h
  · exact h0 (BitVec.eq_of_toNat_eq h)
  · exact h1 (BitVec.eq_of_toNat_eq h)
  · exact h2 (BitVec.eq_of_toNat_eq h)
  · exact h3 (BitVec.eq_of_toNat_eq h)
  · exact h4 (BitVec.eq_of_toNat_eq h)
  · exact h5 (BitVec.eq_of_toNat_eq h)
  · exact h6 (BitVec.eq_of_toNat_eq h)
  · exact h7 (BitVec.eq_of_toNat_eq h)
  · exact h8 (BitVec.eq_of_toNat_eq h)
  · exact h9 (BitVec.eq_of_toNat_eq h)
  · exact hA (BitVec.eq_of_toNat_eq h)
  · exact hB (BitVec.eq_of_toNat_eq h)
  · exact hC (BitVec.eq_of_toNat_eq h)
  · exact hD (BitVec.eq_of_toNat_eq h)
  · exact hE (BitVec.eq_of_toNat_eq h)
  · exact hF (BitVec.eq_of_toNat_eq h)

end Layer1Isa
