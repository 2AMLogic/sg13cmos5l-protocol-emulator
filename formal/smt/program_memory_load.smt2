; SPDX-License-Identifier: Apache-2.0
; formal/smt/program_memory_load.smt2
;
; Layer 2 Unbounded Induction Suite on `rtl/protocol_program_memory.v`
; (appended after Yosys `write_smt2 -wires` output for `protocol_program_memory`).
;
; Proves reset postconditions, load/run mutual exclusion + single-port SRAM
; read/write exclusion, `run_phase` sticky monotonicity (no mid-run reprogram race),
; 16th-bit commit exactness, mid-word discard on `MODE` drop, 1,024-word `full`
; saturation (`wr_addr` never wraps), and `CRC-16/XMODEM` step identity.

(declare-const s0 |protocol_program_memory_s|)
(declare-const s1 |protocol_program_memory_s|)
(assert (|protocol_program_memory_h| s0))
(assert (|protocol_program_memory_h| s1))
(assert (|protocol_program_memory_t| s0 s1))

; Helper: 16-round CRC-16/XMODEM (poly 0x1021, MSB-first) matching Lean `crc16Word`
(define-fun smt_crc16_bit ((c (_ BitVec 16)) (d (_ BitVec 1))) (_ BitVec 16)
  (let ((fb (bvxor ((_ extract 15 15) c) d)))
    (bvxor (concat ((_ extract 14 0) c) #b0)
           (ite (= fb #b1) #x1021 #x0000))))

(define-fun smt_crc16_word ((c (_ BitVec 16)) (w (_ BitVec 16))) (_ BitVec 16)
  (let ((c0  (smt_crc16_bit c   ((_ extract 15 15) w))))
  (let ((c1  (smt_crc16_bit c0  ((_ extract 14 14) w))))
  (let ((c2  (smt_crc16_bit c1  ((_ extract 13 13) w))))
  (let ((c3  (smt_crc16_bit c2  ((_ extract 12 12) w))))
  (let ((c4  (smt_crc16_bit c3  ((_ extract 11 11) w))))
  (let ((c5  (smt_crc16_bit c4  ((_ extract 10 10) w))))
  (let ((c6  (smt_crc16_bit c5  ((_ extract 9  9)  w))))
  (let ((c7  (smt_crc16_bit c6  ((_ extract 8  8)  w))))
  (let ((c8  (smt_crc16_bit c7  ((_ extract 7  7)  w))))
  (let ((c9  (smt_crc16_bit c8  ((_ extract 6  6)  w))))
  (let ((c10 (smt_crc16_bit c9  ((_ extract 5  5)  w))))
  (let ((c11 (smt_crc16_bit c10 ((_ extract 4  4)  w))))
  (let ((c12 (smt_crc16_bit c11 ((_ extract 3  3)  w))))
  (let ((c13 (smt_crc16_bit c12 ((_ extract 2  2)  w))))
  (let ((c14 (smt_crc16_bit c13 ((_ extract 1  1)  w))))
             (smt_crc16_bit c14 ((_ extract 0  0)  w))))))))))))))))))

; CHECK: pm_reset_clears_all_loader_state
(push 1)
(assert (not (|protocol_program_memory_n rst_n| s0)))
(assert (not (and
  (not (|protocol_program_memory_n started| s1))
  (not (|protocol_program_memory_n load_active| s1))
  (not (|protocol_program_memory_n run_phase| s1))
  (= (|protocol_program_memory_n shift_reg| s1) #x0000)
  (= (|protocol_program_memory_n bit_cnt| s1) #x0)
  (= (|protocol_program_memory_n wr_addr| s1) #b0000000000)
  (not (|protocol_program_memory_n full| s1))
  (= (|protocol_program_memory_n pm_crc| s1) #x0000)
  (not (|protocol_program_memory_n serial_loaded| s1)))))
(check-sat)
(pop 1)

; CHECK: pm_load_run_mutex_and_single_port_rw_exclusion
(push 1)
(assert (=> (not (|protocol_program_memory_n started| s0))
            (and (not (|protocol_program_memory_n load_active| s0))
                 (not (|protocol_program_memory_n run_phase| s0)))))
(assert (not (and (|protocol_program_memory_n load_active| s0)
                  (|protocol_program_memory_n run_phase| s0))))
(assert (not (and
  (not (and (|protocol_program_memory_n mem_wen| s0)
            (|protocol_program_memory_n mem_ren| s0)))
  (=> (not (|protocol_program_memory_n started| s1))
      (and (not (|protocol_program_memory_n load_active| s1))
           (not (|protocol_program_memory_n run_phase| s1))))
  (not (and (|protocol_program_memory_n load_active| s1)
            (|protocol_program_memory_n run_phase| s1))))))
(check-sat)
(pop 1)

; CHECK: pm_run_phase_sticky_monotonic_no_reprogram_race
(push 1)
(assert (and (|protocol_program_memory_n rst_n| s0) (|protocol_program_memory_n rst_n| s1)))
(assert (|protocol_program_memory_n started| s0))
(assert (|protocol_program_memory_n run_phase| s0))
(assert (not (|protocol_program_memory_n load_active| s0)))
(assert (not (and
  (|protocol_program_memory_n started| s1)
  (|protocol_program_memory_n run_phase| s1)
  (not (|protocol_program_memory_n load_active| s1))
  (not (|protocol_program_memory_n load_wen| s0)))))
(check-sat)
(pop 1)

; CHECK: pm_commit_on_16th_bit_exact
(push 1)
(assert (and (|protocol_program_memory_n rst_n| s0) (|protocol_program_memory_n rst_n| s1)))
(assert (|protocol_program_memory_n started| s0))
(assert (|protocol_program_memory_n load_active| s0))
(assert (not (|protocol_program_memory_n run_phase| s0)))
(assert (|protocol_program_memory_n mode_pin| s0))
(assert (|protocol_program_memory_n load_en| s0))
(assert (= (|protocol_program_memory_n bit_cnt| s0) #xF))
(assert (not (|protocol_program_memory_n full| s0)))
(assert (not (and
  (|protocol_program_memory_n load_wen| s0)
  (|protocol_program_memory_n mem_wen| s0)
  (= (|protocol_program_memory_n mem_addr| s0) (|protocol_program_memory_n wr_addr| s0))
  (= (|protocol_program_memory_n mem_din| s0)
     (concat ((_ extract 14 0) (|protocol_program_memory_n shift_reg| s0))
             (ite (|protocol_program_memory_n serial_in| s0) #b1 #b0)))
  (= (|protocol_program_memory_n bit_cnt| s1) #x0)
  (ite (= (|protocol_program_memory_n wr_addr| s0) #b1111111111)
       (and (|protocol_program_memory_n full| s1)
            (= (|protocol_program_memory_n wr_addr| s1) #b1111111111))
       (and (not (|protocol_program_memory_n full| s1))
            (= (|protocol_program_memory_n wr_addr| s1)
               (bvadd (|protocol_program_memory_n wr_addr| s0) #b0000000001)))))))
(check-sat)
(pop 1)

; CHECK: pm_mid_word_discard_on_mode_drop
(push 1)
(assert (and (|protocol_program_memory_n rst_n| s0) (|protocol_program_memory_n rst_n| s1)))
(assert (|protocol_program_memory_n started| s0))
(assert (|protocol_program_memory_n load_active| s0))
(assert (not (|protocol_program_memory_n run_phase| s0)))
(assert (not (|protocol_program_memory_n mode_pin| s0)))
(assert (not (|protocol_program_memory_n pm_crc_clr| s0)))
(assert (not (and
  (not (|protocol_program_memory_n mem_wen| s0))
  (not (|protocol_program_memory_n load_active| s1))
  (|protocol_program_memory_n run_phase| s1)
  (= (|protocol_program_memory_n serial_loaded| s1)
     (or (|protocol_program_memory_n serial_loaded| s0)
         (|protocol_program_memory_n any_word_committed| s0)))
  (= (|protocol_program_memory_n pm_crc| s1) (|protocol_program_memory_n pm_crc| s0)))))
(check-sat)
(pop 1)

; CHECK: pm_banked_unselected_holds_state_steady
(push 1)
(assert (and (|protocol_program_memory_n rst_n| s0) (|protocol_program_memory_n rst_n| s1)))
(assert (|protocol_program_memory_n started| s0))
(assert (|protocol_program_memory_n load_active| s0))
(assert (not (|protocol_program_memory_n run_phase| s0)))
(assert (|protocol_program_memory_n mode_pin| s0))
(assert (not (|protocol_program_memory_n load_en| s0)))
(assert (not (|protocol_program_memory_n pm_crc_clr| s0)))
(assert (not (and
  (not (|protocol_program_memory_n load_wen| s0))
  (not (|protocol_program_memory_n load_commit| s0))
  (not (|protocol_program_memory_n mem_wen| s0))
  (|protocol_program_memory_n load_active| s1)
  (= (|protocol_program_memory_n shift_reg| s1) (|protocol_program_memory_n shift_reg| s0))
  (= (|protocol_program_memory_n bit_cnt| s1) (|protocol_program_memory_n bit_cnt| s0))
  (= (|protocol_program_memory_n wr_addr| s1) (|protocol_program_memory_n wr_addr| s0))
  (= (|protocol_program_memory_n full| s1) (|protocol_program_memory_n full| s0))
  (= (|protocol_program_memory_n any_word_committed| s1) (|protocol_program_memory_n any_word_committed| s0))
  (= (|protocol_program_memory_n pm_crc| s1) (|protocol_program_memory_n pm_crc| s0)))))
(check-sat)
(pop 1)

; CHECK: pm_1024_word_saturation_never_wraps
(push 1)
(assert (and (|protocol_program_memory_n rst_n| s0) (|protocol_program_memory_n rst_n| s1)))
(assert (|protocol_program_memory_n started| s0))
(assert (|protocol_program_memory_n load_active| s0))
(assert (not (|protocol_program_memory_n run_phase| s0)))
(assert (|protocol_program_memory_n full| s0))
(assert (|protocol_program_memory_n mode_pin| s0))
(assert (not (|protocol_program_memory_n pm_crc_clr| s0)))
(assert (not (and
  (not (|protocol_program_memory_n load_wen| s0))
  (not (|protocol_program_memory_n mem_wen| s0))
  (|protocol_program_memory_n full| s1)
  (= (|protocol_program_memory_n wr_addr| s1) (|protocol_program_memory_n wr_addr| s0))
  (= (|protocol_program_memory_n pm_crc| s1) (|protocol_program_memory_n pm_crc| s0)))))
(check-sat)
(pop 1)

; CHECK: pm_crc16_xmodem_hardware_matches_lean_and_self_residue_zero
(push 1)
(assert (and (|protocol_program_memory_n rst_n| s0) (|protocol_program_memory_n rst_n| s1)))
(assert (|protocol_program_memory_n mem_wen| s0))
(assert (or
  (distinct (|protocol_program_memory_n pm_crc| s1)
            (smt_crc16_word (|protocol_program_memory_n pm_crc| s0)
                            (|protocol_program_memory_n mem_din| s0)))
  (distinct (smt_crc16_word (|protocol_program_memory_n mem_din| s0)
                            (|protocol_program_memory_n mem_din| s0))
            #x0000)))
(check-sat)
(pop 1)
