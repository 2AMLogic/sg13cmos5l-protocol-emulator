; SPDX-License-Identifier: Apache-2.0
; formal/smt/core_isa_semantics.smt2
;
; Layers 1, 3 & 6 Direct RTL Equivalence & Operational Proofs on `rtl/protocol_core.v`
; (appended after Yosys `write_smt2 -wires` output for `protocol_core`).

(declare-const s0 |protocol_core_s|)
(declare-const s1 |protocol_core_s|)
(assert (|protocol_core_h| s0))
(assert (|protocol_core_h| s1))
(assert (|protocol_core_t| s0 s1))

(define-fun core_reg ((s |protocol_core_s|) (idx (_ BitVec 2))) (_ BitVec 8)
  (ite (= idx #b00) (|protocol_core_n regs[0]| s)
  (ite (= idx #b01) (|protocol_core_n regs[1]| s)
  (ite (= idx #b10) (|protocol_core_n regs[2]| s)
                    (|protocol_core_n regs[3]| s)))))

(define-fun regs_updated ((sa |protocol_core_s|) (sb |protocol_core_s|)
                          (rd (_ BitVec 2)) (val (_ BitVec 8))) Bool
  (and (= (|protocol_core_n regs[0]| sb) (ite (= rd #b00) val (|protocol_core_n regs[0]| sa)))
       (= (|protocol_core_n regs[1]| sb) (ite (= rd #b01) val (|protocol_core_n regs[1]| sa)))
       (= (|protocol_core_n regs[2]| sb) (ite (= rd #b10) val (|protocol_core_n regs[2]| sa)))
       (= (|protocol_core_n regs[3]| sb) (ite (= rd #b11) val (|protocol_core_n regs[3]| sa)))))

(define-fun regs_unchanged ((sa |protocol_core_s|) (sb |protocol_core_s|)) Bool
  (and (= (|protocol_core_n regs[0]| sb) (|protocol_core_n regs[0]| sa))
       (= (|protocol_core_n regs[1]| sb) (|protocol_core_n regs[1]| sa))
       (= (|protocol_core_n regs[2]| sb) (|protocol_core_n regs[2]| sa))
       (= (|protocol_core_n regs[3]| sb) (|protocol_core_n regs[3]| sa))))

; CHECK: core_reset_clears_all_265_bits
(push 1)
(assert (not (|protocol_core_n rst_n| s0)))
(assert (not (and
  (= (|protocol_core_n regs[0]| s1) #x00)
  (= (|protocol_core_n regs[1]| s1) #x00)
  (= (|protocol_core_n regs[2]| s1) #x00)
  (= (|protocol_core_n regs[3]| s1) #x00)
  (not (|protocol_core_n flag_z| s1))
  (not (|protocol_core_n flag_c| s1))
  (= (|protocol_core_n pc| s1) #x00)
  (not (|protocol_core_n fetch_valid| s1))
  (not (|protocol_core_n waiting| s1))
  (= (|protocol_core_n wait_cnt| s1) #x00)
  (not (|protocol_core_n halted| s1))
  (= (|protocol_core_n port_uo_out| s1) #x00)
  (= (|protocol_core_n port_uio_out| s1) #x00)
  (= (|protocol_core_n uio_dir| s1) #x00)
  (= (|protocol_core_n uio_od| s1) #x00)
  (not (|protocol_core_n ctl_stall| s1))
  (not (|protocol_core_n stall_pmrd| s1))
  (not (|protocol_core_n stall_run| s1))
  (not (|protocol_core_n rom_exit| s1))
  (= (|protocol_core_n crc_poly| s1) #x00000000)
  (= (|protocol_core_n crc_state| s1) #x00000000)
  (= (|protocol_core_n line_cfg| s1) #b0000000)
  (not (|protocol_core_n line_lvl| s1))
  (= (|protocol_core_n line_cnt| s1) #b000)
  (not (|protocol_core_n line_stuf| s1)))))
(check-sat)
(pop 1)

; CHECK: core_run_entry_priming_plus1_cycle_exact
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert
  (or
    ; Part A: Throughout !run_phase (load phase / post-reset mode sampling), fetch_valid stays 0 and pc stays 0
    (and (not (|protocol_core_n run_phase| s0))
         (not (and
           (not (|protocol_core_n executing| s0))
           (= (|protocol_core_n fetch_addr| s0) #x00)
           (= (|protocol_core_n pc| s1) #x00)
           (not (|protocol_core_n fetch_valid| s1))
           (regs_unchanged s0 s1)
           (= (|protocol_core_n flag_z| s1) (|protocol_core_n flag_z| s0))
           (= (|protocol_core_n flag_c| s1) (|protocol_core_n flag_c| s0))
           (= (|protocol_core_n halted| s1) (|protocol_core_n halted| s0)))))
    ; Part B: First run_phase cycle (!fetch_valid) is the exact DR 0005 +1 priming cycle
    (and (|protocol_core_n run_phase| s0)
         (not (|protocol_core_n fetch_valid| s0))
         (not (|protocol_core_n waiting| s0))
         (not (and
           (not (|protocol_core_n executing| s0))
           (= (|protocol_core_n fetch_addr| s0) #x00)
           (= (|protocol_core_n pc| s1) #x00)
           (|protocol_core_n fetch_valid| s1)
           (regs_unchanged s0 s1)
           (= (|protocol_core_n flag_z| s1) (|protocol_core_n flag_z| s0))
           (= (|protocol_core_n flag_c| s1) (|protocol_core_n flag_c| s0))
           (= (|protocol_core_n halted| s1) (|protocol_core_n halted| s0)))))))
(check-sat)
(pop 1)

; CHECK: core_op_nop_ldi_mov_semantics
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n executing| s0))
(assert
  (let ((op  (|protocol_core_n opcode| s0))
        (rd  (|protocol_core_n rd| s0))
        (rs  (|protocol_core_n rs| s0))
        (imm (|protocol_core_n imm8| s0)))
    (or
      (and (= op #x0)
           (not (and (regs_unchanged s0 s1)
                     (= (|protocol_core_n flag_z| s1) (|protocol_core_n flag_z| s0))
                     (= (|protocol_core_n flag_c| s1) (|protocol_core_n flag_c| s0))
                     (= (|protocol_core_n pc| s1) (bvadd (|protocol_core_n pc| s0) #x01)))))
      (and (= op #x1)
           (not (and (regs_updated s0 s1 rd imm)
                     (= (|protocol_core_n flag_z| s1) (|protocol_core_n flag_z| s0))
                     (= (|protocol_core_n flag_c| s1) (|protocol_core_n flag_c| s0))
                     (= (|protocol_core_n pc| s1) (bvadd (|protocol_core_n pc| s0) #x01)))))
      (and (= op #x2)
           (not (and (regs_updated s0 s1 rd (core_reg s0 rs))
                     (= (|protocol_core_n flag_z| s1) (|protocol_core_n flag_z| s0))
                     (= (|protocol_core_n flag_c| s1) (|protocol_core_n flag_c| s0))
                     (= (|protocol_core_n pc| s1) (bvadd (|protocol_core_n pc| s0) #x01))))))))
(check-sat)
(pop 1)

; CHECK: core_op_add_exact_zc_semantics
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n executing| s0))
(assert (= (|protocol_core_n opcode| s0) #x3))
(assert
  (let ((rd (|protocol_core_n rd| s0))
        (rs (|protocol_core_n rs| s0)))
    (let ((sum9 (bvadd (concat #b0 (core_reg s0 rd)) (concat #b0 (core_reg s0 rs)))))
      (let ((res8 ((_ extract 7 0) sum9)))
        (not (and
          (regs_updated s0 s1 rd res8)
          (= (|protocol_core_n flag_z| s1) (= res8 #x00))
          (= (|protocol_core_n flag_c| s1) (= ((_ extract 8 8) sum9) #b1))
          (= (|protocol_core_n pc| s1) (bvadd (|protocol_core_n pc| s0) #x01))))))))
(check-sat)
(pop 1)

; CHECK: core_op_sub_borrow_exact_zc_semantics
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n executing| s0))
(assert (= (|protocol_core_n opcode| s0) #x4))
(assert
  (let ((rd (|protocol_core_n rd| s0))
        (rs (|protocol_core_n rs| s0)))
    (let ((a (core_reg s0 rd))
          (b (core_reg s0 rs)))
      (let ((res8 (bvsub a b)))
        (not (and
          (regs_updated s0 s1 rd res8)
          (= (|protocol_core_n flag_z| s1) (= res8 #x00))
          (= (|protocol_core_n flag_c| s1) (bvult a b))
          (= (|protocol_core_n pc| s1) (bvadd (|protocol_core_n pc| s0) #x01))))))))
(check-sat)
(pop 1)

; CHECK: core_op_and_or_xor_z_only_c_preserved
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n executing| s0))
(assert
  (let ((op (|protocol_core_n opcode| s0))
        (rd (|protocol_core_n rd| s0))
        (rs (|protocol_core_n rs| s0)))
    (let ((a (core_reg s0 rd))
          (b (core_reg s0 rs)))
      (or
        (and (= op #x5)
             (not (and (regs_updated s0 s1 rd (bvand a b))
                       (= (|protocol_core_n flag_z| s1) (= (bvand a b) #x00))
                       (= (|protocol_core_n flag_c| s1) (|protocol_core_n flag_c| s0)))))
        (and (= op #x6)
             (not (and (regs_updated s0 s1 rd (bvor a b))
                       (= (|protocol_core_n flag_z| s1) (= (bvor a b) #x00))
                       (= (|protocol_core_n flag_c| s1) (|protocol_core_n flag_c| s0)))))
        (and (= op #x7)
             (not (and (regs_updated s0 s1 rd (bvxor a b))
                       (= (|protocol_core_n flag_z| s1) (= (bvxor a b) #x00))
                       (= (|protocol_core_n flag_c| s1) (|protocol_core_n flag_c| s0)))))))))
(check-sat)
(pop 1)

; CHECK: core_op_shf_c_only_z_preserved
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n executing| s0))
(assert (= (|protocol_core_n opcode| s0) #x8))
(assert
  (let ((rd (|protocol_core_n rd| s0))
        (rs (|protocol_core_n rs| s0)))
    (let ((a (core_reg s0 rd))
          (left (= ((_ extract 0 0) rs) #b1)))
      (let ((res (ite left (bvshl a #x01) (bvlshr a #x01)))
            (cout (ite left (= ((_ extract 7 7) a) #b1) (= ((_ extract 0 0) a) #b1))))
        (not (and
          (regs_updated s0 s1 rd res)
          (= (|protocol_core_n flag_c| s1) cout)
          (= (|protocol_core_n flag_z| s1) (|protocol_core_n flag_z| s0))
          (= (|protocol_core_n pc| s1) (bvadd (|protocol_core_n pc| s0) #x01))))))))
(check-sat)
(pop 1)

; CHECK: core_op_in_out_pin_ports_exact
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n executing| s0))
(assert
  (let ((op (|protocol_core_n opcode| s0))
        (rd (|protocol_core_n rd| s0))
        (rs (|protocol_core_n rs| s0)))
    (or
      (and (= op #x9) (= rs #b00)
           (not (regs_updated s0 s1 rd (|protocol_core_n port_ui_in| s0))))
      (and (= op #x9) (= rs #b01)
           (not (regs_updated s0 s1 rd (|protocol_core_n port_uio_in| s0))))
      (and (= op #x9) (= rs #b11)
           (not (and (regs_unchanged s0 s1) (not (|protocol_core_n ctl_stall| s1)))))
      (and (= op #xA) (= rs #b10)
           (not (= (|protocol_core_n port_uo_out| s1) (core_reg s0 rd))))
      (and (= op #xA) (= rs #b11)
           (not (= (|protocol_core_n port_uio_out| s1) (core_reg s0 rd))))
      (and (= op #xA) (= rs #b01)
           (not (and (= (|protocol_core_n port_uo_out| s1) (|protocol_core_n port_uo_out| s0))
                     (= (|protocol_core_n port_uio_out| s1) (|protocol_core_n port_uio_out| s0))
                     (not (|protocol_core_n ctl_stall| s1))
                     (not (|protocol_core_n waiting| s1))))))))
(check-sat)
(pop 1)

; CHECK: core_op_branches_zero_bubble_exact
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n executing| s0))
(assert
  (let ((op  (|protocol_core_n opcode| s0))
        (imm (|protocol_core_n imm8| s0))
        (pcn (bvadd (|protocol_core_n pc| s0) #x01))
        (fz  (|protocol_core_n flag_z| s0)))
    (or
      (and (= op #xC)
           (not (and (= (|protocol_core_n fetch_addr| s0) imm)
                     (= (|protocol_core_n pc| s1) imm)
                     (not (|protocol_core_n waiting| s1))
                     (not (|protocol_core_n ctl_stall| s1)))))
      (and (= op #xD)
           (not (and (= (|protocol_core_n fetch_addr| s0) (ite fz imm pcn))
                     (= (|protocol_core_n pc| s1) (ite fz imm pcn))
                     (not (|protocol_core_n waiting| s1))
                     (not (|protocol_core_n ctl_stall| s1)))))
      (and (= op #xE)
           (not (and (= (|protocol_core_n fetch_addr| s0) (ite (not fz) imm pcn))
                     (= (|protocol_core_n pc| s1) (ite (not fz) imm pcn))
                     (not (|protocol_core_n waiting| s1))
                     (not (|protocol_core_n ctl_stall| s1))))))))
(check-sat)
(pop 1)

; CHECK: core_op_halt_sets_and_absorbs_forever
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n run_phase| s0))
(assert (|protocol_core_n fetch_valid| s0))
(assert (or
  (and (|protocol_core_n executing| s0)
       (= (|protocol_core_n opcode| s0) #xF)
       (not (|protocol_core_n halted| s1)))
  (and (|protocol_core_n halted| s0)
       (not (and (|protocol_core_n halted| s1)
                 (regs_unchanged s0 s1)
                 (= (|protocol_core_n pc| s1) (|protocol_core_n pc| s0))
                 (= (|protocol_core_n flag_z| s1) (|protocol_core_n flag_z| s0))
                 (= (|protocol_core_n flag_c| s1) (|protocol_core_n flag_c| s0))
                 (= (|protocol_core_n port_uo_out| s1) (|protocol_core_n port_uo_out| s0))
                 (= (|protocol_core_n port_uio_out| s1) (|protocol_core_n port_uio_out| s0))
                 (= (|protocol_core_n uio_dir| s1) (|protocol_core_n uio_dir| s0))
                 (= (|protocol_core_n uio_od| s1) (|protocol_core_n uio_od| s0)))))))
(check-sat)
(pop 1)

; CHECK: core_wctl_rctl_and_unassigned_space_exact
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n executing| s0))
(assert
  (let ((op  (|protocol_core_n opcode| s0))
        (rd  (|protocol_core_n rd| s0))
        (rs  (|protocol_core_n rs| s0))
        (imm (|protocol_core_n imm8| s0)))
    (let ((unassigned (or (and (bvuge imm #x0A) (bvult imm #x10))
                          (bvugt imm #x19))))
      (or
        (and (= op #x9) (= rs #b10) (= imm #x09)
             (not (= (core_reg s1 rd) #x01)))
        (and (= op #x9) (= rs #b10) unassigned
             (not (and (= (core_reg s1 rd) #x00)
                       (not (|protocol_core_n ctl_stall| s1))
                       (not (|protocol_core_n waiting| s1)))))
        (and (= op #xA) (= rs #b00) unassigned
             (not (and (regs_unchanged s0 s1)
                       (not (|protocol_core_n ctl_stall| s1))
                       (not (|protocol_core_n waiting| s1))
                       (not (|protocol_core_n pm_we| s0)))))))))
(check-sat)
(pop 1)

; CHECK: core_rom_exit_monotonic_and_run_gated
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (or
  (and (|protocol_core_n rom_exit| s0)
       (not (|protocol_core_n rom_exit| s1)))
  (and (not (|protocol_core_n rom_exit| s0))
       (|protocol_core_n rom_exit| s1)
       (not (and (|protocol_core_n run_phase| s0)
                 (|protocol_core_n fetch_valid| s0)
                 (not (|protocol_core_n halted| s0))
                 (|protocol_core_n ctl_stall| s0)
                 (|protocol_core_n stall_run| s0))))))
(check-sat)
(pop 1)

; CHECK: core_all_65536_words_rtl_stall_matches_lean_isaWordCycles
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n executing| s0))
(assert
  (let ((op  (|protocol_core_n opcode| s0))
        (rs  (|protocol_core_n rs| s0))
        (imm (|protocol_core_n imm8| s0)))
    (let ((is_wctl (and (= op #xA) (= rs #b00)))
          (is_rctl (and (= op #x9) (= rs #b10))))
      (let ((lean_cycles
              (ite (= op #xB)
                   (bvadd ((_ zero_extend 1) imm) #b000000001)
              (ite (or (and is_wctl (or (= imm #x04) (= imm #x05)))
                       (and is_rctl (= imm #x03)))
                   #b000000010
              (ite (and is_wctl (= imm #x14))
                   #b000001001
                   #b000000001))))
            (rtl_cycles
              (ite (|protocol_core_n ctl_stall| s1)
                   #b000000010
              (ite (|protocol_core_n waiting| s1)
                   (bvadd ((_ zero_extend 1) (|protocol_core_n wait_cnt| s1)) #b000000001)
                   #b000000001))))
        (or
          (and (|protocol_core_n waiting| s1) (= (|protocol_core_n wait_cnt| s1) #x00))
          (and (|protocol_core_n ctl_stall| s1) (|protocol_core_n waiting| s1))
          (distinct rtl_cycles lean_cycles))))))
(check-sat)
(pop 1)
