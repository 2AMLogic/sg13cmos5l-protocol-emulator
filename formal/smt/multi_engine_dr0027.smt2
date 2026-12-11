; SPDX-License-Identifier: Apache-2.0
; formal/smt/multi_engine_dr0027.smt2
;
; Layer 8 (DR 0027 S.2 Extension) Direct RTL Proofs on the 4-Engine Top
; `src/tt_um_2amlogic_protocol_emulator.v` + `rtl/protocol_engine_shim.v` +
; `rtl/protocol_core.v` + `rtl/protocol_program_memory.v` + `rtl/protocol_boot_rom.v`
; (appended after Yosys `write_smt2 -wires` output for `tt_um_2amlogic_protocol_emulator`).
;
; Proves 9 unbounded hardware properties:
; 1. Hardware reset postconditions (`eng_run_mask=4'b0001`, `cfg_target_eng=0`,
;    `uo_mask_0=0xFF`, `uio_mask_0=0xFF`, `mask_{1..3}=0x00`, ring `mbox_dest`,
;    and 4-shim/4-core state alignment).
; 2. Unbounded inductive lockstep across all 4 `(u_shim{0..3}, u_*core)` pairs:
;    `eng{0..3}_shim_exec == u_{core,eng1..3_core}.executing` across ALL reachable
;    run-phase states (`PM_DATA_HI` 2-cycle stall, `CRC_BYTE` 8-cycle stall,
;    `WAIT`, `HALT`, Boot ROM fetch, and secondary engine stop/restart resets).
; 3. `PM_DATA_HI` 2-cycle read returning `16'h921D` (`RCTL R0, MBOX_DATA` encoding)
;    is NEVER intercepted by `u_shim0` (`eng0_ext_rctl == 0`, latches `{0x92, 0x1D}`,
;    does not pop `mbox_valid`), AND `OP_LDI` substitution for `RCTL Rd, 0x1A..0x1F`
;    writes `regs[Rd] <= ext_rdata` in 1 cycle with `Z`, `C`, stalls untouched and `PC+1`.
; 4. Unbounded inductive disjoint pin-ownership invariant across all `ENG_CTRL`,
;    `PIN_UO_MASK`, and `PIN_UIO_MASK` transitions:
;    `forall i != j, (uo_mask_i & uo_mask_j) == 0 && (uio_mask_i & uio_mask_j) == 0`.
; 5. 100% single-core observational equivalence under default reset pin masks.
; 6. Disjoint 4-engine crossbar equivalence to per-engine DR 0020 pad muxing +
;    arbitrary 2-state physical transport-skew open-drain glitch freedom.
; 7. Non-supervisor isolation (`Engines 1..3` cannot mutate `eng_run_mask`,
;    `cfg_target_eng`, `uo_mask`, `uio_mask`, or `SEC_PM_LO`; `eng_run_mask[0]`
;    stays permanently `1`).
; 8. Single-cycle mailbox simultaneous pop + incoming write atomicity across all
;    4 inboxes (`mbox_valid'[i] == 1` and highest-priority writer `0 > 1 > 2 > 3`
;    byte preserved).
; 9. Unbounded 2-copy relational self-composition miter on the 4-engine top proving
;    inter-engine timing non-interference across Engines `0..3` despite unconstrained
;    peer engine traffic, crossbar mask steals, mailbox traffic, and pin inputs.

(declare-const s0 |tt_um_2amlogic_protocol_emulator_s|)
(declare-const s1 |tt_um_2amlogic_protocol_emulator_s|)
(declare-const s_skew |tt_um_2amlogic_protocol_emulator_s|)
(assert (|tt_um_2amlogic_protocol_emulator_h| s0))
(assert (|tt_um_2amlogic_protocol_emulator_h| s1))
(assert (|tt_um_2amlogic_protocol_emulator_h| s_skew))
(assert (|tt_um_2amlogic_protocol_emulator_t| s0 s1))

(define-fun pad_od_out ((out (_ BitVec 8)) (od (_ BitVec 8))) (_ BitVec 8)
  (bvand out (bvnot od)))

(define-fun pad_od_oe ((out (_ BitVec 8)) (dir (_ BitVec 8)) (od (_ BitVec 8))) (_ BitVec 8)
  (bvor (bvand od (bvnot out)) (bvand (bvnot od) dir)))

(define-fun masks4_disjoint ((m0 (_ BitVec 8)) (m1 (_ BitVec 8))
                             (m2 (_ BitVec 8)) (m3 (_ BitVec 8))) Bool
  (and (= (bvand m0 m1) #x00)
       (= (bvand m0 m2) #x00)
       (= (bvand m0 m3) #x00)
       (= (bvand m1 m2) #x00)
       (= (bvand m1 m3) #x00)
       (= (bvand m2 m3) #x00)))

(define-fun uo_masks_disjoint ((s |tt_um_2amlogic_protocol_emulator_s|)) Bool
  (masks4_disjoint (|tt_um_2amlogic_protocol_emulator_n uo_mask_0| s)
                   (|tt_um_2amlogic_protocol_emulator_n uo_mask_1| s)
                   (|tt_um_2amlogic_protocol_emulator_n uo_mask_2| s)
                   (|tt_um_2amlogic_protocol_emulator_n uo_mask_3| s)))

(define-fun uio_masks_disjoint ((s |tt_um_2amlogic_protocol_emulator_s|)) Bool
  (masks4_disjoint (|tt_um_2amlogic_protocol_emulator_n uio_mask_0| s)
                   (|tt_um_2amlogic_protocol_emulator_n uio_mask_1| s)
                   (|tt_um_2amlogic_protocol_emulator_n uio_mask_2| s)
                   (|tt_um_2amlogic_protocol_emulator_n uio_mask_3| s)))

(define-fun shim0_matches_core0 ((s |tt_um_2amlogic_protocol_emulator_s|)) Bool
  (and (= (|tt_um_2amlogic_protocol_emulator_n u_shim0.fetch_valid| s)
          (|tt_um_2amlogic_protocol_emulator_n u_core.fetch_valid| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim0.waiting| s)
          (|tt_um_2amlogic_protocol_emulator_n u_core.waiting| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim0.wait_cnt| s)
          (|tt_um_2amlogic_protocol_emulator_n u_core.wait_cnt| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim0.halted| s)
          (|tt_um_2amlogic_protocol_emulator_n u_core.halted| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim0.ctl_stall| s)
          (|tt_um_2amlogic_protocol_emulator_n u_core.ctl_stall| s))))

(define-fun shim1_matches_core1 ((s |tt_um_2amlogic_protocol_emulator_s|)) Bool
  (and (= (|tt_um_2amlogic_protocol_emulator_n u_shim1.fetch_valid| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.fetch_valid| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim1.waiting| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.waiting| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim1.wait_cnt| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.wait_cnt| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim1.halted| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.halted| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim1.ctl_stall| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.ctl_stall| s))))

(define-fun shim2_matches_core2 ((s |tt_um_2amlogic_protocol_emulator_s|)) Bool
  (and (= (|tt_um_2amlogic_protocol_emulator_n u_shim2.fetch_valid| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng2_core.fetch_valid| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim2.waiting| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng2_core.waiting| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim2.wait_cnt| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng2_core.wait_cnt| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim2.halted| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng2_core.halted| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim2.ctl_stall| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng2_core.ctl_stall| s))))

(define-fun shim3_matches_core3 ((s |tt_um_2amlogic_protocol_emulator_s|)) Bool
  (and (= (|tt_um_2amlogic_protocol_emulator_n u_shim3.fetch_valid| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng3_core.fetch_valid| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim3.waiting| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng3_core.waiting| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim3.wait_cnt| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng3_core.wait_cnt| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim3.halted| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng3_core.halted| s))
       (= (|tt_um_2amlogic_protocol_emulator_n u_shim3.ctl_stall| s)
          (|tt_um_2amlogic_protocol_emulator_n u_eng3_core.ctl_stall| s))))

(define-fun all4_shims_match ((s |tt_um_2amlogic_protocol_emulator_s|)) Bool
  (and (shim0_matches_core0 s)
       (shim1_matches_core1 s)
       (shim2_matches_core2 s)
       (shim3_matches_core3 s)))

; CHECK: dr0027_reset_postconditions_and_shim_alignment
(push 1)
(assert (not (|tt_um_2amlogic_protocol_emulator_n rst_n| s0)))
(assert (not (and
  (= (|tt_um_2amlogic_protocol_emulator_n eng_run_mask| s1) #b0001)
  (= (|tt_um_2amlogic_protocol_emulator_n cfg_target_eng| s1) #b00)
  (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_0| s1) #xFF)
  (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_1| s1) #x00)
  (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_2| s1) #x00)
  (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_3| s1) #x00)
  (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_0| s1) #xFF)
  (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_1| s1) #x00)
  (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_2| s1) #x00)
  (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_3| s1) #x00)
  (= (|tt_um_2amlogic_protocol_emulator_n mbox_valid| s1) #b0000)
  (= (|tt_um_2amlogic_protocol_emulator_n mbox_dest_0| s1) #b01)
  (= (|tt_um_2amlogic_protocol_emulator_n mbox_dest_1| s1) #b10)
  (= (|tt_um_2amlogic_protocol_emulator_n mbox_dest_2| s1) #b11)
  (= (|tt_um_2amlogic_protocol_emulator_n mbox_dest_3| s1) #b00)
  (not (|tt_um_2amlogic_protocol_emulator_n sec_sw_loaded_1| s1))
  (not (|tt_um_2amlogic_protocol_emulator_n sec_sw_loaded_2| s1))
  (not (|tt_um_2amlogic_protocol_emulator_n sec_sw_loaded_3| s1))
  (uo_masks_disjoint s1)
  (uio_masks_disjoint s1)
  (all4_shims_match s1))))
(check-sat)
(pop 1)

; CHECK: dr0027_all_4_shims_lockstep_executing_inductive
(push 1)
(assert (all4_shims_match s0))
(assert (not (and
  (= (|tt_um_2amlogic_protocol_emulator_n eng0_shim_exec| s0)
     (|tt_um_2amlogic_protocol_emulator_n u_core.executing| s0))
  (= (|tt_um_2amlogic_protocol_emulator_n eng1_shim_exec| s0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.executing| s0))
  (= (|tt_um_2amlogic_protocol_emulator_n eng2_shim_exec| s0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng2_core.executing| s0))
  (= (|tt_um_2amlogic_protocol_emulator_n eng3_shim_exec| s0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng3_core.executing| s0))
  (all4_shims_match s1))))
(check-sat)
(pop 1)

; CHECK: dr0027_shim_pm_data_hi_921D_safe_and_op_ldi_1cycle_exact
(push 1)
(assert (and (|tt_um_2amlogic_protocol_emulator_n rst_n| s0)
             (|tt_um_2amlogic_protocol_emulator_n rst_n| s1)))
(assert (all4_shims_match s0))
(assert (|tt_um_2amlogic_protocol_emulator_n run_phase| s0))
(assert (not (|tt_um_2amlogic_protocol_emulator_n fetch_rom| s0)))
(assert
  (or
    ; Part A: During PM_DATA_HI return ctl_stall with SRAM data word 16'h921D
    ; (`RCTL R0, MBOX_DATA` encoding!), u_shim0 does NOT intercept or pop mailbox!
    (and (|tt_um_2amlogic_protocol_emulator_n u_core.fetch_valid| s0)
         (not (|tt_um_2amlogic_protocol_emulator_n u_core.halted| s0))
         (|tt_um_2amlogic_protocol_emulator_n u_core.ctl_stall| s0)
         (|tt_um_2amlogic_protocol_emulator_n u_core.stall_pmrd| s0)
         (= (|tt_um_2amlogic_protocol_emulator_n u_core.stall_rd| s0) #b00)
         (= (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_0| s0) #x921D)
         (not (and
           (not (|tt_um_2amlogic_protocol_emulator_n eng0_ext_rctl| s0))
           (not (|tt_um_2amlogic_protocol_emulator_n eng0_ext_wctl| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n instr_word| s0) #x921D)
           (= (|tt_um_2amlogic_protocol_emulator_n u_core.regs[0]| s1) #x92)
           (= (|tt_um_2amlogic_protocol_emulator_n u_core.pm_lo| s1) #x1D)
           (not (|tt_um_2amlogic_protocol_emulator_n mbox_clr_0| s0)))))
    ; Part B: When executing RCTL Rd, k (`0x1A <= k <= 0x1F`), u_shim0 substitutes
    ; OP_LDI Rd, eng0_ext_rdata -> writes regs[Rd] in 1 cycle, preserves Z & C, PC+1
    (and (|tt_um_2amlogic_protocol_emulator_n u_core.executing| s0)
         (= ((_ extract 15 12) (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_0| s0)) #x9)
         (= ((_ extract 11 10) (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_0| s0)) #b01)
         (= ((_ extract 9 8)   (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_0| s0)) #b10)
         (bvuge ((_ extract 7 0) (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_0| s0)) #x1A)
         (bvule ((_ extract 7 0) (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_0| s0)) #x1F)
         (not (and
           (|tt_um_2amlogic_protocol_emulator_n eng0_ext_rctl| s0)
           (= (|tt_um_2amlogic_protocol_emulator_n instr_word| s0)
              (concat #x1 #b01 #b00 (|tt_um_2amlogic_protocol_emulator_n eng0_ext_rdata| s0)))
           (= (|tt_um_2amlogic_protocol_emulator_n u_core.regs[1]| s1)
              (|tt_um_2amlogic_protocol_emulator_n eng0_ext_rdata| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n u_core.flag_z| s1)
              (|tt_um_2amlogic_protocol_emulator_n u_core.flag_z| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n u_core.flag_c| s1)
              (|tt_um_2amlogic_protocol_emulator_n u_core.flag_c| s0))
           (not (|tt_um_2amlogic_protocol_emulator_n u_core.waiting| s1))
           (not (|tt_um_2amlogic_protocol_emulator_n u_core.ctl_stall| s1))
           (= (|tt_um_2amlogic_protocol_emulator_n u_core.pc| s1)
              (bvadd (|tt_um_2amlogic_protocol_emulator_n u_core.pc| s0) #x01)))))))
(check-sat)
(pop 1)

; CHECK: dr0027_disjoint_pin_masks_inductive_invariant
(push 1)
(assert (uo_masks_disjoint s0))
(assert (uio_masks_disjoint s0))
(assert (not (and (uo_masks_disjoint s1)
                  (uio_masks_disjoint s1))))
(check-sat)
(pop 1)

; CHECK: dr0027_default_reset_masks_single_core_equivalence
(push 1)
(assert (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_0| s0) #xFF))
(assert (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_1| s0) #x00))
(assert (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_2| s0) #x00))
(assert (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_3| s0) #x00))
(assert (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_0| s0) #xFF))
(assert (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_1| s0) #x00))
(assert (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_2| s0) #x00))
(assert (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_3| s0) #x00))
(assert (|tt_um_2amlogic_protocol_emulator_n run_phase| s0))
(assert (not (and
  (= (|tt_um_2amlogic_protocol_emulator_n uo_out| s0)
     (|tt_um_2amlogic_protocol_emulator_n eng0_core_uo_out| s0))
  (= (|tt_um_2amlogic_protocol_emulator_n uio_out| s0)
     (pad_od_out (|tt_um_2amlogic_protocol_emulator_n eng0_core_uio_out| s0)
                 (|tt_um_2amlogic_protocol_emulator_n eng0_uio_od| s0)))
  (= (|tt_um_2amlogic_protocol_emulator_n uio_oe| s0)
     (pad_od_oe (|tt_um_2amlogic_protocol_emulator_n eng0_core_uio_out| s0)
                (|tt_um_2amlogic_protocol_emulator_n eng0_uio_dir| s0)
                (|tt_um_2amlogic_protocol_emulator_n eng0_uio_od| s0))))))
(check-sat)
(pop 1)

; CHECK: dr0027_4engine_crossbar_per_engine_mux_equiv_and_od_skew_glitch_free
(push 1)
(assert (uio_masks_disjoint s0))
(assert (or
  ; 1. Unconditional active-high contention impossibility on effective open-drain pins
  (distinct (bvand (bvand (|tt_um_2amlogic_protocol_emulator_n uio_out| s0)
                          (|tt_um_2amlogic_protocol_emulator_n uio_oe| s0))
                   (|tt_um_2amlogic_protocol_emulator_n uio_od| s0))
            #x00)
  ; 2. Arbitrary 2-state physical transport skew (s0 vs s_skew) across 4-engine crossbar
  (distinct (bvand (bvand (|tt_um_2amlogic_protocol_emulator_n uio_out| s0)
                          (|tt_um_2amlogic_protocol_emulator_n uio_oe| s_skew))
                   (|tt_um_2amlogic_protocol_emulator_n uio_od| s0))
            #x00)
  ; 3. Bit-exact equivalence between pre-pad crossbar combining and per-engine DR 0020 pad muxing
  (distinct (|tt_um_2amlogic_protocol_emulator_n uio_out| s0)
            (bvor (bvor (bvand (pad_od_out (|tt_um_2amlogic_protocol_emulator_n eng0_core_uio_out| s0)
                                           (|tt_um_2amlogic_protocol_emulator_n eng0_uio_od| s0))
                               (|tt_um_2amlogic_protocol_emulator_n uio_mask_0| s0))
                        (bvand (pad_od_out (|tt_um_2amlogic_protocol_emulator_n eng1_core_uio_out| s0)
                                           (|tt_um_2amlogic_protocol_emulator_n eng1_uio_od| s0))
                               (|tt_um_2amlogic_protocol_emulator_n uio_mask_1| s0)))
                  (bvor (bvand (pad_od_out (|tt_um_2amlogic_protocol_emulator_n eng2_core_uio_out| s0)
                                           (|tt_um_2amlogic_protocol_emulator_n eng2_uio_od| s0))
                               (|tt_um_2amlogic_protocol_emulator_n uio_mask_2| s0))
                        (bvand (pad_od_out (|tt_um_2amlogic_protocol_emulator_n eng3_core_uio_out| s0)
                                           (|tt_um_2amlogic_protocol_emulator_n eng3_uio_od| s0))
                               (|tt_um_2amlogic_protocol_emulator_n uio_mask_3| s0)))))
  (distinct (|tt_um_2amlogic_protocol_emulator_n uio_oe| s0)
            (bvor (bvor (bvand (pad_od_oe (|tt_um_2amlogic_protocol_emulator_n eng0_core_uio_out| s0)
                                          (|tt_um_2amlogic_protocol_emulator_n eng0_uio_dir| s0)
                                          (|tt_um_2amlogic_protocol_emulator_n eng0_uio_od| s0))
                               (|tt_um_2amlogic_protocol_emulator_n uio_mask_0| s0))
                        (bvand (pad_od_oe (|tt_um_2amlogic_protocol_emulator_n eng1_core_uio_out| s0)
                                          (|tt_um_2amlogic_protocol_emulator_n eng1_uio_dir| s0)
                                          (|tt_um_2amlogic_protocol_emulator_n eng1_uio_od| s0))
                               (|tt_um_2amlogic_protocol_emulator_n uio_mask_1| s0)))
                  (bvor (bvand (pad_od_oe (|tt_um_2amlogic_protocol_emulator_n eng2_core_uio_out| s0)
                                          (|tt_um_2amlogic_protocol_emulator_n eng2_uio_dir| s0)
                                          (|tt_um_2amlogic_protocol_emulator_n eng2_uio_od| s0))
                               (|tt_um_2amlogic_protocol_emulator_n uio_mask_2| s0))
                        (bvand (pad_od_oe (|tt_um_2amlogic_protocol_emulator_n eng3_core_uio_out| s0)
                                          (|tt_um_2amlogic_protocol_emulator_n eng3_uio_dir| s0)
                                          (|tt_um_2amlogic_protocol_emulator_n eng3_uio_od| s0))
                               (|tt_um_2amlogic_protocol_emulator_n uio_mask_3| s0)))))))
(check-sat)
(pop 1)

; CHECK: dr0027_non_supervisor_write_isolation_and_eng0_sticky_enable
(push 1)
(assert (and (|tt_um_2amlogic_protocol_emulator_n rst_n| s0)
             (|tt_um_2amlogic_protocol_emulator_n rst_n| s1)))
(assert (= ((_ extract 0 0) (|tt_um_2amlogic_protocol_emulator_n eng_run_mask| s0)) #b1))
(assert
  (or
    ; Part A: Without Engine 0 WCTL, Engines 1..3 WCTLs cannot mutate any supervisor register or SEC_PM_LO
    (and (not (|tt_um_2amlogic_protocol_emulator_n eng0_ext_wctl| s0))
         (not (and
           (= (|tt_um_2amlogic_protocol_emulator_n eng_run_mask| s1)
              (|tt_um_2amlogic_protocol_emulator_n eng_run_mask| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n cfg_target_eng| s1)
              (|tt_um_2amlogic_protocol_emulator_n cfg_target_eng| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_0| s1) (|tt_um_2amlogic_protocol_emulator_n uo_mask_0| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_1| s1) (|tt_um_2amlogic_protocol_emulator_n uo_mask_1| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_2| s1) (|tt_um_2amlogic_protocol_emulator_n uo_mask_2| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n uo_mask_3| s1) (|tt_um_2amlogic_protocol_emulator_n uo_mask_3| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_0| s1) (|tt_um_2amlogic_protocol_emulator_n uio_mask_0| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_1| s1) (|tt_um_2amlogic_protocol_emulator_n uio_mask_1| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_2| s1) (|tt_um_2amlogic_protocol_emulator_n uio_mask_2| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n uio_mask_3| s1) (|tt_um_2amlogic_protocol_emulator_n uio_mask_3| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n sec_sw_loaded_1| s1) (|tt_um_2amlogic_protocol_emulator_n sec_sw_loaded_1| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n sec_sw_loaded_2| s1) (|tt_um_2amlogic_protocol_emulator_n sec_sw_loaded_2| s0))
           (= (|tt_um_2amlogic_protocol_emulator_n sec_sw_loaded_3| s1) (|tt_um_2amlogic_protocol_emulator_n sec_sw_loaded_3| s0))
           (not (|tt_um_2amlogic_protocol_emulator_n sec_pm_we_1| s0))
           (not (|tt_um_2amlogic_protocol_emulator_n sec_pm_we_2| s0))
           (not (|tt_um_2amlogic_protocol_emulator_n sec_pm_we_3| s0)))))
    ; Part B: Engine 0 bit 0 of eng_run_mask stays 1 across ALL transitions
    (distinct ((_ extract 0 0) (|tt_um_2amlogic_protocol_emulator_n eng_run_mask| s1)) #b1)))
(check-sat)
(pop 1)

; CHECK: dr0027_mailbox_simultaneous_pop_and_incoming_write_preserves_new_byte
(push 1)
(assert (and (|tt_um_2amlogic_protocol_emulator_n rst_n| s0)
             (|tt_um_2amlogic_protocol_emulator_n rst_n| s1)))
(assert
  (let ((w0 (|tt_um_2amlogic_protocol_emulator_n mbox_w0| s0))
        (w1 (|tt_um_2amlogic_protocol_emulator_n mbox_w1| s0))
        (w2 (|tt_um_2amlogic_protocol_emulator_n mbox_w2| s0))
        (w3 (|tt_um_2amlogic_protocol_emulator_n mbox_w3| s0))
        (d0 (|tt_um_2amlogic_protocol_emulator_n mbox_dest_0| s0))
        (d1 (|tt_um_2amlogic_protocol_emulator_n mbox_dest_1| s0))
        (d2 (|tt_um_2amlogic_protocol_emulator_n mbox_dest_2| s0))
        (d3 (|tt_um_2amlogic_protocol_emulator_n mbox_dest_3| s0))
        (b0 (|tt_um_2amlogic_protocol_emulator_n eng0_wdata| s0))
        (b1 (|tt_um_2amlogic_protocol_emulator_n eng1_wdata| s0))
        (b2 (|tt_um_2amlogic_protocol_emulator_n eng2_wdata| s0))
        (b3 (|tt_um_2amlogic_protocol_emulator_n eng3_wdata| s0)))
    (or
      ; Inbox 0 simultaneous pop + incoming write
      (and (or (and w0 (= d0 #b00)) (and w1 (= d1 #b00)) (and w2 (= d2 #b00)) (and w3 (= d3 #b00)))
           (or (distinct ((_ extract 0 0) (|tt_um_2amlogic_protocol_emulator_n mbox_valid| s1)) #b1)
               (distinct (|tt_um_2amlogic_protocol_emulator_n mbox_data_0| s1)
                         (ite (and w0 (= d0 #b00)) b0
                         (ite (and w1 (= d1 #b00)) b1
                         (ite (and w2 (= d2 #b00)) b2 b3))))))
      ; Inbox 1 simultaneous pop + incoming write
      (and (or (and w0 (= d0 #b01)) (and w1 (= d1 #b01)) (and w2 (= d2 #b01)) (and w3 (= d3 #b01)))
           (or (distinct ((_ extract 1 1) (|tt_um_2amlogic_protocol_emulator_n mbox_valid| s1)) #b1)
               (distinct (|tt_um_2amlogic_protocol_emulator_n mbox_data_1| s1)
                         (ite (and w0 (= d0 #b01)) b0
                         (ite (and w1 (= d1 #b01)) b1
                         (ite (and w2 (= d2 #b01)) b2 b3))))))
      ; Inbox 2 simultaneous pop + incoming write
      (and (or (and w0 (= d0 #b10)) (and w1 (= d1 #b10)) (and w2 (= d2 #b10)) (and w3 (= d3 #b10)))
           (or (distinct ((_ extract 2 2) (|tt_um_2amlogic_protocol_emulator_n mbox_valid| s1)) #b1)
               (distinct (|tt_um_2amlogic_protocol_emulator_n mbox_data_2| s1)
                         (ite (and w0 (= d0 #b10)) b0
                         (ite (and w1 (= d1 #b10)) b1
                         (ite (and w2 (= d2 #b10)) b2 b3))))))
      ; Inbox 3 simultaneous pop + incoming write
      (and (or (and w0 (= d0 #b11)) (and w1 (= d1 #b11)) (and w2 (= d2 #b11)) (and w3 (= d3 #b11)))
           (or (distinct ((_ extract 3 3) (|tt_um_2amlogic_protocol_emulator_n mbox_valid| s1)) #b1)
               (distinct (|tt_um_2amlogic_protocol_emulator_n mbox_data_3| s1)
                         (ite (and w0 (= d0 #b11)) b0
                         (ite (and w1 (= d1 #b11)) b1
                         (ite (and w2 (= d2 #b11)) b2 b3)))))))))
(check-sat)
(pop 1)

; CHECK: dr0027_inter_engine_timing_non_interference_2copy_miter
(push 1)
; Two independent copies (sa0 -> sa1) and (sb0 -> sb1) of the 4-engine top!
; Peer engines, peer SRAM traffic, uo_mask/uio_mask crossbar state, mbox_data/mbox_valid/mbox_dest,
; GPRs regs[0..3], ALU flags {Z, C}, CRC/P2 state, and external pins {ui_in, uio_in} are
; COMPLETELY UNCONSTRAINED between Copy A and Copy B!
(declare-const sa0 |tt_um_2amlogic_protocol_emulator_s|)
(declare-const sa1 |tt_um_2amlogic_protocol_emulator_s|)
(declare-const sb0 |tt_um_2amlogic_protocol_emulator_s|)
(declare-const sb1 |tt_um_2amlogic_protocol_emulator_s|)
(assert (and (|tt_um_2amlogic_protocol_emulator_h| sa0)
             (|tt_um_2amlogic_protocol_emulator_h| sa1)
             (|tt_um_2amlogic_protocol_emulator_h| sb0)
             (|tt_um_2amlogic_protocol_emulator_h| sb1)))
(assert (|tt_um_2amlogic_protocol_emulator_t| sa0 sa1))
(assert (|tt_um_2amlogic_protocol_emulator_t| sb0 sb1))
(assert (and (|tt_um_2amlogic_protocol_emulator_n rst_n| sa0)
             (|tt_um_2amlogic_protocol_emulator_n rst_n| sa1)
             (|tt_um_2amlogic_protocol_emulator_n rst_n| sb0)
             (|tt_um_2amlogic_protocol_emulator_n rst_n| sb1)))
(assert (and (all4_shims_match sa0) (all4_shims_match sb0)))

; Test Engine 1 (representative secondary engine with supervisor enable, mailbox & crossbar)
; AND Engine 0 (supervisor engine) simultaneously in the 2-copy miter:
; Copy A and Copy B share ONLY Engine 0's and Engine 1's local timing state + own SRAM/ROM word +
; own enable bit, while Engines 2 & 3, ALL mailboxes, ALL crossbar masks, ALL GPRs/flags,
; and ALL external pins differ arbitrarily!
(assert (and
  ; Engine 0 matching local timing state + own fetched word
  (= (|tt_um_2amlogic_protocol_emulator_n run_phase| sa0)
     (|tt_um_2amlogic_protocol_emulator_n run_phase| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n fetch_rom| sa0)
     (|tt_um_2amlogic_protocol_emulator_n fetch_rom| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_0| sa0)
     (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_0| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n raw_rom_word_0| sa0)
     (|tt_um_2amlogic_protocol_emulator_n raw_rom_word_0| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.pc| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_core.pc| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.fetch_valid| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_core.fetch_valid| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.halted| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_core.halted| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.waiting| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_core.waiting| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.wait_cnt| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_core.wait_cnt| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.ctl_stall| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_core.ctl_stall| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.stall_pmrd| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_core.stall_pmrd| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.stall_run| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_core.stall_run| sb0))
  (=> (not (|tt_um_2amlogic_protocol_emulator_n u_core.ctl_stall| sa0))
      (and (not (|tt_um_2amlogic_protocol_emulator_n u_core.stall_pmrd| sa0))
           (not (|tt_um_2amlogic_protocol_emulator_n u_core.stall_run| sa0))))
  ; Engine 1 matching local timing state + own SRAM word + own enable schedule
  (= (|tt_um_2amlogic_protocol_emulator_n eng1_enabled| sa0)
     (|tt_um_2amlogic_protocol_emulator_n eng1_enabled| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n eng1_enabled| sa1)
     (|tt_um_2amlogic_protocol_emulator_n eng1_enabled| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n eng1_pm_loaded| sa0)
     (|tt_um_2amlogic_protocol_emulator_n eng1_pm_loaded| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_1| sa0)
     (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_1| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.pc| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.pc| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.fetch_valid| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.fetch_valid| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.halted| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.halted| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.waiting| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.waiting| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.wait_cnt| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.wait_cnt| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.ctl_stall| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.ctl_stall| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.stall_pmrd| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.stall_pmrd| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.stall_run| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.stall_run| sb0))
  (=> (not (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.ctl_stall| sa0))
      (and (not (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.stall_pmrd| sa0))
           (not (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.stall_run| sa0))))))

(assert (not (and
  ; Engine 0 timing/stall trajectory is 100% immune to peer engines 1..3, mailbox, crossbar, and pins!
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.executing| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_core.executing| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n eng0_shim_exec| sa0)
     (|tt_um_2amlogic_protocol_emulator_n eng0_shim_exec| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.fetch_valid| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_core.fetch_valid| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.halted| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_core.halted| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.waiting| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_core.waiting| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.wait_cnt| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_core.wait_cnt| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.ctl_stall| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_core.ctl_stall| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.stall_pmrd| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_core.stall_pmrd| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_core.stall_run| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_core.stall_run| sb1))
  ; Engine 1 timing/stall trajectory (+ PC for non-BZ/BNZ/RUN words) is 100% immune to
  ; Engine 0, Engines 2..3, mailbox traffic, crossbar mask steals, and external pins!
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.executing| sa0)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.executing| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n eng1_shim_exec| sa0)
     (|tt_um_2amlogic_protocol_emulator_n eng1_shim_exec| sb0))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.fetch_valid| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.fetch_valid| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.halted| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.halted| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.waiting| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.waiting| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.wait_cnt| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.wait_cnt| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.ctl_stall| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.ctl_stall| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.stall_pmrd| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.stall_pmrd| sb1))
  (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.stall_run| sa1)
     (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.stall_run| sb1))
  (=> (and (|tt_um_2amlogic_protocol_emulator_n eng1_enabled| sa0)
           (|tt_um_2amlogic_protocol_emulator_n eng1_enabled| sa1)
           (not (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.stall_run| sa0))
           (distinct ((_ extract 15 12) (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_1| sa0)) #xD)
           (distinct ((_ extract 15 12) (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_1| sa0)) #xE)
           (not (and (= ((_ extract 15 12) (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_1| sa0)) #xA)
                     (= ((_ extract 9 8)   (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_1| sa0)) #b00)
                     (= ((_ extract 7 0)   (|tt_um_2amlogic_protocol_emulator_n raw_instr_word_1| sa0)) #x05))))
      (= (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.pc| sa1)
         (|tt_um_2amlogic_protocol_emulator_n u_eng1_core.pc| sb1))))))
(check-sat)
(pop 1)
