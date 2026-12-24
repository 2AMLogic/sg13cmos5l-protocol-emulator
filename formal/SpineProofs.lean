-- SPDX-License-Identifier: Apache-2.0
/-
  formal/SpineProofs.lean

  Top-Level 7-Layer Silicon-to-Host Formal Spine (`sg13cmos5l-protocol-emulator`):
  Imports all 7 machine-checked layers, proves end-to-end cross-layer composition
  theorems linking host serial/UART/SPI program loading, CRC-16/XMODEM & P1/P2
  protocol algebra, fetch-ahead SRAM bisimulation, data-independent cycle timing,
  and open-drain physical pad glitch freedom, and provides the `exportSpineData`
  entrypoint used by `formal/verify_spine.py` to cross-check:
    - all 232 Boot-ROM words (`0x00..0xE7`) + out-of-range defaults (`0xE8..0xFF`)
      against `firmware/build/boot/boot_rom.hex` and `rtl/protocol_boot_rom.v`, and
    - all 65,536 16-bit instruction cycle costs (`0x0000..0xFFFF`) against
      `firmware/tools/asm.py`, `verification/reference_models/isa.py`, and
      `rtl/protocol_core.v` (via Yosys + Z3 SMT).

  Zero `sorry`, zero custom axioms, zero external dependencies.
-/

import lean.Layer1Isa
import lean.Layer2LatencyLoad
import lean.Layer3FetchAhead
import lean.Layer4Primitives
import lean.Layer5BootRom
import lean.Layer6CycleTable
import lean.Layer7OpenDrain
import lean.Layer8MultiEngine
import lean.Layer9Eth10btImage
import lean.Layer9FirmwareTiming
import lean.Layer9PassiveListen
import lean.Layer9Eth10btComplement

namespace SpineProofs

open Layer1Isa
open Layer2LatencyLoad
open Layer3FetchAhead
open Layer4Primitives
open Layer5BootRom
open Layer6CycleTable
open Layer7OpenDrain
open Layer8MultiEngine
open Layer9Eth10btImage
open Layer9FirmwareTiming
open Layer9PassiveListen
open Layer9Eth10btComplement

/-- S.1 (Layers 1 + 2 + 3): End-to-End Host Serial-Load to Synchronous-SRAM Execution Spine —
    For ANY uninitialized power-up SRAM state `initMem : Mem256`, ANY read-only 256-word
    program image `img : Mem256`, ANY power-up SRAM output latch `latch0`, ANY external pin
    trace `pins`, and EVERY cycle horizon `n : Nat`:
    1. Executing the `4,097`-edge (`1 + 256 * 16`) serial-load schedule followed by `MODE = 0`
       on edge `4,098` transitions `protocol_program_memory` to `run_phase = true,
       serial_loaded = true` with `sRun.mem = img` word-for-word (`∀ a : Fin 256`), and
    2. Running the physical 1-cycle synchronous SRAM (`sRun.mem`) + fetch-ahead `protocol_core`
       for `n + 1` run-phase cycles reaches the **exact same 265-bit `CoreState`** as `n` cycles
       of the ideal 0-wait DR 0001 async-read reference machine executing `img`! -/
theorem spine_serial_load_to_sram_execution_exact
    (initMem img : Mem256)
    (hro : ∀ a : Fin 256, isReadOnlySramWord (img a) = true)
    (pins : Nat → BitVec 8 × BitVec 8 × BitVec 16)
    (latch0 : BitVec 16) (n : Nat) :
    let s4097 := loaderSteps (loaderReset initMem) (fullLoad4097Edges img)
    let sRun  := loaderStep s4097 true false false
    (fullLoad4097Edges img).length = 4097 ∧
    sRun.run_phase = true ∧
    sRun.serial_loaded = true ∧
    (∀ a : Fin 256, sRun.mem a = img a) ∧
    (syncSramRun sRun.mem pins 0 (n + 1) (coreResetState, latch0)).1 =
      asyncIdealRun img pins 1 n { coreResetState with fetch_valid := true } := by
  have hload := loader_4097_edge_full_mem256_exact initMem img
  rcases hload with ⟨hlen, _, _, _, _, hrp, _, hsl, hmem⟩
  have hmem_eq : (loaderStep (loaderSteps (loaderReset initMem) (fullLoad4097Edges img)) true false false).mem = img :=
    funext hmem
  refine ⟨hlen, hrp, hsl, hmem, ?_⟩
  dsimp only
  rw [hmem_eq]
  exact fetchAhead_bisimulates_asyncMachine_shifted_by_1 img hro pins latch0 n

/-- S.2 (Layers 3 + 4 + 5): End-to-End Signed Boot-ROM CRC-16/XMODEM Verification & Handover Spine —
    For ANY 255-word payload `payload : List (BitVec 16)` whose `CRC-16/XMODEM` signature
    `sig := crc16Words payload` is non-zero (`sig != 0x0000`):
    1. The 256-word signed image `payload ++ [sig]` has `PM_CRC = crc16Words (payload ++ [sig]) = 0x0000`,
    2. Both `warm_start` (`PC = 0x9E..0xA3`) and `spi_boot` (`PC = 0xDA..0xE6`) accept `(sig, 0x0000)`
       and jump to `run_image` (`PC = 0xA4`), and
    3. `run_image` (`PC = 0xA4..0xA7` + stall) clears `regs = RegFile.zero, Z = 0, C = 0` and
       executes the unique Boot-ROM `WCTL RUN` (`0xA7`) handover to SRAM `PC = 0x00`! -/
theorem spine_signed_image_verified_boot_handover
    (payload : List (BitVec 16))
    (hsig_nz : (crc16Words payload == 0x0000#16) = false) :
    let sig := crc16Words payload
    let pm_crc := crc16Words (payload ++ [sig])
    pm_crc = 0x0000#16 ∧
    isWctlRunWord (bootRomWord 0xA7#8) = true ∧
    (let s0_warm : CoreState := { coreResetState with fetch_valid := true, pc := 0x9E#8, regs := ⟨sig.extractLsb' 8 8, sig.extractLsb' 0 8, 0#8, 1#8⟩ }
     let s6_warm := bootRomStep (bootRomStep (bootRomStep (bootRomStep
       (bootRomStep (bootRomStep s0_warm 0#16 pm_crc) 0#16 pm_crc)
       0#16 pm_crc) 0#16 pm_crc) 0#16 pm_crc) 0#16 pm_crc
     s6_warm.pc = 0xA4#8 ∧ s6_warm.regs = ⟨0#8, 0#8, 0#8, 1#8⟩) ∧
    (let s_handover : CoreState := { coreResetState with fetch_valid := true, pc := 0xA4#8, regs := ⟨0#8, 0#8, 0#8, 1#8⟩ }
     let s_sram := bootRomStep (bootRomStep (bootRomStep
       (bootRomStep (bootRomStep s_handover 0#16 0#16) 0#16 0#16)
       0#16 0#16) 0#16 0#16) 0#16 0#16
     s_sram.rom_exit = true ∧ coreFetchRom s_sram false = false ∧
     s_sram.pc = 0x00#8 ∧ s_sram.regs = RegFile.zero ∧
     s_sram.flag_z = false ∧ s_sram.flag_c = false) := by
  have hcrc : crc16Words (payload ++ [crc16Words payload]) = 0x0000#16 :=
    (crc16Words_append_trailer_zero_iff payload (crc16Words payload)).mpr rfl
  have huniq : isWctlRunWord (bootRomWord 0xA7#8) = true :=
    (bootRom_unique_wctl_run_at_0xA7 0xA7#8).mpr rfl
  have hwarm := bootRom_warm_start_verdict_guards_run (crc16Words payload) 0x0000#16
  dsimp only at hwarm ⊢
  rw [hsig_nz] at hwarm
  simp only [Bool.false_eq_true, ↓reduceIte, beq_self_eq_true, Bool.not_true] at hwarm
  have hrun := bootRom_run_image_handover_clears_state_and_exits_rom 1#8 rfl false false
  dsimp only at hrun
  rcases hrun with ⟨_, _, _, hre, hfr, _, hpc, hregs, hfz, hfc, _⟩
  rw [hcrc]
  exact ⟨rfl, huniq, ⟨hwarm.1, hwarm.2.1⟩, ⟨hre, hfr, hpc, hregs, hfz, hfc⟩⟩

/-- S.3 (Layers 5 + 7): Boot-ROM Open-Drain Scratch & Skew Glitch-Freedom Spine —
    While the Boot ROM holds `UIO_OD = 0xFF` and `port_uio_out = 0xFF`, writing ANY 8-bit
    scratch value `scratch` (e.g., UART frame `count` in `h_count`, trailer diff, or `0x06`/`0x15`
    verdict) into `UIO_DIR` leaves all 8 bidirectional pads floating high-Z (`uio_out = 0x00`,
    `uio_oe = 0x00`), AND under arbitrary physical transport skew `(d_out, d_oe)` on any pin
    `i < 8` with `UIO_OD[i] = 1`, active-high bus contention is impossible! -/
theorem spine_boot_open_drain_scratch_and_skew_safe
    (scratch : BitVec 8)
    (outTr dirTr odTr : Nat → BitVec 8)
    (t d_out d_oe i : Nat) (hi : i < 8)
    (hod : (odTr (t - d_out)).getLsbD i = true) :
    padUioOut 0xFF#8 0xFF#8 = 0x00#8 ∧
    padUioOe 0xFF#8 scratch 0xFF#8 = 0x00#8 ∧
    !(((padUioOut (outTr (t - d_out)) (odTr (t - d_out))).getLsbD i) &&
      ((padUioOe (outTr (t - d_oe)) (dirTr (t - d_oe)) (odTr (t - d_oe))).getLsbD i)) = true := by
  rcases uio_od_dominates_dir_boot_rom_scratch_safe scratch with ⟨hout, hoe⟩
  exact ⟨hout, hoe, uio_od_arbitrary_skew_glitch_free outTr dirTr odTr t d_out d_oe i hi hod⟩

/-- S.4 (Layers 1 + 2 + 4 + 6): Protocol Primitives P1 + P2 Round-Trip & 9-Cycle CRC-Byte Spine —
    1. `WCTL CRC_BYTE` retires in exactly `isaWordCycles = 9` data-independent clock cycles
       and computes the exact same masked `W`-bit Galois CRC state as 8 `CRC_BIT` steps in
       both normal MSB-first and reflected LSB-first modes, and
    2. Every `P2`-encoded bitstream `p2EncodeStream mode rule n lvl0 bits` (`mode in {00, 01, 10}`,
       `rule in {00, 01, 10}`, `1 <= n <= 7`) is losslessly inverted by `nrziDecodeStream` followed
       by `p2UnstuffStream`. -/
theorem spine_p1_p2_algebra_and_stream_invertibility
    (state poly : BitVec 32) (wm1 : BitVec 5) (refl : Bool) (rd : BitVec 2) (byte : BitVec 8)
    (mode rule : BitVec 2) (n : BitVec 3) (lvl0 : Bool) (bits : List Bool)
    (hmode : mode = 0#2 ∨ mode = 1#2 ∨ mode = 2#2)
    (hvalid : ValidP2StuffCfg rule n) :
    isaWordCycles (encodeWord { opcode := OP_OUT, rd := rd, rs := PORT_UI_IN, imm8 := CTL_CRC_BYTE }) = 9 ∧
    (rtlCrcByteStalls state poly wm1 refl byte &&& p1Mask wm1) =
      (p1Steps state poly wm1 refl (byteBits refl byte) &&& p1Mask wm1) ∧
    p2UnstuffStream rule n (nrziDecodeStream mode lvl0 (p2EncodeStream mode rule n lvl0 bits)) = bits := by
  have h9 : isaWordCycles (encodeWord { opcode := OP_OUT, rd := rd, rs := PORT_UI_IN, imm8 := CTL_CRC_BYTE }) = 9 := by
    apply (isaWordCycles_eq_9_iff _).mpr
    rw [decode_encode_roundtrip]
    right; exact ⟨rfl, rfl, rfl⟩
  have hp1 : rtlCrcByteStalls state poly wm1 refl byte =
             p1Steps state poly wm1 refl (byteBits refl byte) := by
    cases refl
    · exact p1_crcByte_eq_eight_crcBit_normal state poly wm1 byte
    · exact p1_crcByte_eq_eight_crcBit_reflected state poly wm1 byte
  exact ⟨h9, by rw [hp1], p2_unstuff_nrziDecode_encode_stream_id mode rule n lvl0 bits hmode hvalid⟩

/-- S.5 (Layers 2 + 6): Universal Timing Determinism & Cycle-Table Bounds Spine —
    For every 16-bit instruction word `w` (`0x0000..0xFFFF`), `1 <= isaWordCycles w <= 256`,
    destination register `rd` leaves latency invariant, and any two `CoreState` executions
    at matching `timingProj` and `rom_exit` over any `mem1, mem2 : Mem256` agreeing at the
    fetched address produce bit-identical next-cycle `timingProj` regardless of register,
    flag, non-fetched SRAM, or external pin differences! -/
theorem spine_universal_timing_determinism_and_bounds
    (w : BitVec 16) (d : DecodedWord) (r1 r2 : BitVec 2)
    (mem1 mem2 rom : Mem256) (addr : BitVec 8) (s1 s2 : CoreState)
    (ui1 uio1 ui2 uio2 : BitVec 8) (crc1 crc2 : BitVec 16) (sl : Bool)
    (ht : timingProj s1 = timingProj s2)
    (hrom : s1.rom_exit = s2.rom_exit)
    (hmem : mem1 ⟨addr.toNat, addr.isLt⟩ = mem2 ⟨addr.toNat, addr.isLt⟩) :
    (1 ≤ isaWordCycles w ∧ isaWordCycles w ≤ 256) ∧
    isaWordCycles (encodeWord { d with rd := r1 }) = isaWordCycles (encodeWord { d with rd := r2 }) ∧
    timingProj (coreStep s1 (mkMemInputs mem1 rom addr ui1 uio1 crc1 sl)) =
      timingProj (coreStep s2 (mkMemInputs mem2 rom addr ui2 uio2 crc2 sl)) :=
  ⟨isaWordCycles_bounds w,
   isaWordCycles_rd_invariant d r1 r2,
   no_data_dependent_latency_over_mem256 mem1 mem2 rom addr s1 s2 ui1 uio1 ui2 uio2 crc1 crc2 sl ht hrom hmem⟩

/-- S.6 (Layers 1 + 2 + 7 + 8, DR 0027): 4-Engine Concurrency, Non-Interference & Crossbar Safety Spine —
    1. Every reachable sequence of supervisor `PIN_UO_MASK`/`PIN_UIO_MASK` writes from reset
       maintains pairwise disjoint pin ownership across all 4 engines, making the 4-engine
       crossbar bit-for-bit identical to per-engine pad muxing while preserving DR 0020
       open-drain transport-skew glitch freedom;
    2. `protocol_engine_shim` stays in exact cycle-for-cycle lockstep with unmodified
       `protocol_core`, and non-supervisor engines `1..3` cannot mutate `SupervisorState`; and
    3. Across ALL `n : Nat` clock cycles, each engine's PC, `timingProj`, `shim`, and SRAM fetch
       trajectory is 100% invariant under arbitrary peer engine mailbox, crossbar, and pin traffic! -/
theorem spine_dr0027_four_engine_concurrency_and_isolation
    (writes : List (BitVec 2 × BitVec 8))
    (sup : SupervisorState) (eng0_addr eng0_wdata : BitVec 8)
    (peers : List (Bool × BitVec 8 × BitVec 8))
    (heng0 : sup.eng_run_mask.getLsbD 0 = true)
    (prog rom : Mem256)
    (hprog : ∀ a : Fin 256, isDataIndependentPcWord (prog a) = true)
    (env1 env2 : Nat → Bool × Bool × BitVec 8 × BitVec 8 × BitVec 8 × BitVec 16)
    (hsched : ∀ t, (env1 t).1 = (env2 t).1 ∧ (env1 t).2.1 = (env2 t).2.1)
    (t0 n : Nat) (e1 e2 : EngineExecState)
    (hsram1 : e1.sram = prog) (hsram2 : e2.sram = prog)
    (hpc : e1.core.pc = e2.core.pc)
    (ht : timingProj e1.core = timingProj e2.core)
    (hsh1 : e1.shim = timingProj e1.core)
    (hsh2 : e2.shim = timingProj e2.core)
    (hsrun1 : e1.core.stall_run = false) (hsrun2 : e2.core.stall_run = false)
    (hlatch : e1.latch = e2.latch)
    (hlatch_wf : isDataIndependentPcWord e1.latch = true) :
    masksDisjoint (pinMaskTrace resetPinMasks writes) ∧
    supervisorStep sup true false eng0_addr eng0_wdata peers = sup ∧
    (let r1 := engineRunWithPeerTrace rom true env1 t0 n e1
     let r2 := engineRunWithPeerTrace rom true env2 t0 n e2
     r1.core.pc = r2.core.pc ∧ timingProj r1.core = timingProj r2.core ∧
     r1.shim = r2.shim ∧ r1.latch = r2.latch) :=
  ⟨pinMaskTrace_reachable_always_disjoint writes,
   (non_supervisor_isolation_and_eng0_always_enabled sup true false eng0_addr eng0_wdata peers peers heng0).1,
   inter_engine_unbounded_trace_non_interference prog rom hprog env1 env2 hsched t0 n e1 e2
     hsram1 hsram2 hpc ht hsh1 hsh2 hsrun1 hsrun2 hlatch hlatch_wf⟩

/-- Format a natural number `< 65536` as 4 uppercase hex digits. -/
private def hexDigit (n : Nat) : Char :=
  let v := n % 16
  if v < 10 then Char.ofNat ('0'.toNat + v) else Char.ofNat ('A'.toNat + (v - 10))

private def hex16 (n : Nat) : String :=
  String.ofList [hexDigit (n / 4096), hexDigit (n / 256), hexDigit (n / 16), hexDigit n]

private def hex8 (n : Nat) : String :=
  String.ofList [hexDigit (n / 16), hexDigit n]

/-- Executable data exporter invoked by `formal/verify_spine.py` (`lean --run`) so Python
    cross-checks Lean's exact `bootRomWord` (`0..255`) and `isaWordCycles` (`0..65535`)
    against `boot_rom.hex`, `protocol_boot_rom.v`, `asm.py`, and `isa.py`. -/
def exportSpineData : IO Unit := do
  -- 1. Emit all 256 Boot-ROM words as `ROM:<hex_words_csv>`
  let mut romParts : Array String := Array.mkEmpty 256
  for a in [0:256] do
    let w := bootRomWord (BitVec.ofNat 8 a)
    romParts := romParts.push (hex16 w.toNat)
  IO.println ("ROM256:" ++ String.intercalate "," romParts.toList)
  let ethP := ((List.range 256).map (fun n => (eth10btPWord (BitVec.ofNat 8 n)).toNat)).map hex16
  let ethN := ((List.range 256).map (fun n => (eth10btNWord (BitVec.ofNat 8 n)).toNat)).map hex16
  IO.println ("ETH10BT_P:" ++ String.intercalate "," ethP)
  IO.println ("ETH10BT_N:" ++ String.intercalate "," ethN)
  -- 2. Emit all 65,536 instruction cycle counts as 256 lines `CYC_ROW:<hi_byte_hex>:<256_dec_csv>`
  for hi in [0:256] do
    let mut row : Array String := Array.mkEmpty 256
    for lo in [0:256] do
      let w := BitVec.ofNat 16 (hi * 256 + lo)
      row := row.push (toString (isaWordCycles w))
    IO.println ("CYC_ROW:" ++ hex8 hi ++ ":" ++ String.intercalate "," row.toList)

end SpineProofs
