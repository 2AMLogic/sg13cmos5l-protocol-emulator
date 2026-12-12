; SPDX-License-Identifier: Apache-2.0
; formal/smt/p1_p2_primitives.smt2
;
; Layer 4 Hardware Protocol Primitives (`P1` Galois CRC/LFSR & `P2` NRZI/Bit-Stuffing)
; Direct RTL Proofs on `rtl/protocol_core.v`
; (appended after Yosys `write_smt2 -wires` output for `protocol_core`).

(declare-const s0 |protocol_core_s|)
(declare-const s1 |protocol_core_s|)
(assert (|protocol_core_h| s0))
(assert (|protocol_core_h| s1))
(assert (|protocol_core_t| s0 s1))

(define-fun smt_p1_mask ((wm1 (_ BitVec 5))) (_ BitVec 32)
  (bvlshr #xFFFFFFFF (bvsub #x0000001F ((_ zero_extend 27) wm1))))

(define-fun smt_p1_step ((st (_ BitVec 32)) (poly (_ BitVec 32))
                         (wm1 (_ BitVec 5)) (refl Bool) (d Bool)) (_ BitVec 32)
  (let ((tap (ite refl
                  (= ((_ extract 0 0) st) #b1)
                  (= ((_ extract 0 0) (bvlshr st ((_ zero_extend 27) wm1))) #b1))))
    (let ((fb (xor d tap))
          (sh (ite refl
                   (bvlshr (bvand st (smt_p1_mask wm1)) #x00000001)
                   (bvshl st #x00000001))))
      (bvxor sh (ite fb poly #x00000000)))))

; CHECK: p1_crc_mask_matches_lean_for_all_widths_1_to_32
(push 1)
(assert (distinct (|protocol_core_n crc_mask| s0)
                  (smt_p1_mask (|protocol_core_n crc_wm1| s0))))
(check-sat)
(pop 1)

; CHECK: p1_rctl_state_and_next_clear_upper_bits
(push 1)
(assert (or (= (|protocol_core_n imm8| s0) #x12)
            (= (|protocol_core_n imm8| s0) #x15)))
(assert (distinct (bvand (|protocol_core_n rctl_val| s0)
                         (bvnot (|protocol_core_n crc_mask_b| s0)))
                  #x00))
(check-sat)
(pop 1)

; CHECK: p1_crc_bit_single_step_matches_lean_p1Step
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n executing| s0))
(assert (= (|protocol_core_n opcode| s0) #xA))
(assert (= (|protocol_core_n rs| s0) #b00))
(assert (= (|protocol_core_n imm8| s0) #x13))
(assert (distinct
  (|protocol_core_n crc_state| s1)
  (smt_p1_step (|protocol_core_n crc_state| s0)
               (|protocol_core_n crc_poly| s0)
               (|protocol_core_n crc_wm1| s0)
               (|protocol_core_n crc_refl| s0)
               (= ((_ extract 0 0) (|protocol_core_n rd_val| s0)) #b1))))
(check-sat)
(pop 1)

; CHECK: p1_crc_byte_launch_and_8stall_step_matches_lean_p1Step
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (= (|protocol_core_n opcode| s0) #xA))
(assert (= (|protocol_core_n rs| s0) #b00))
(assert (= (|protocol_core_n imm8| s0) #x14))
(assert
  (or
    ; Part A: Launch cycle (cycle 1 of 9) enters 8-cycle stall without stepping crc_state
    (and (|protocol_core_n executing| s0)
         (or (not (|protocol_core_n waiting| s1))
             (distinct (|protocol_core_n wait_cnt| s1) #x08)
             (distinct (|protocol_core_n crc_state| s1) (|protocol_core_n crc_state| s0))
             (distinct (|protocol_core_n fetch_addr| s0) (|protocol_core_n pc| s0))))
    ; Part B: Each stall cycle wait_cnt in 8..1 (cycles 2..9 of 9) steps crc_state by
    ; exact bit rd_val[refl ? ~(wait_cnt[2:0]-1) : (wait_cnt[2:0]-1)] and decrements wait_cnt
    (and (|protocol_core_n run_phase| s0)
         (|protocol_core_n fetch_valid| s0)
         (not (|protocol_core_n halted| s0))
         (not (|protocol_core_n ctl_stall| s0))
         (|protocol_core_n waiting| s0)
         (bvuge (|protocol_core_n wait_cnt| s0) #x01)
         (bvule (|protocol_core_n wait_cnt| s0) #x08)
         (let ((wc (|protocol_core_n wait_cnt| s0))
               (refl (|protocol_core_n crc_refl| s0))
               (b (|protocol_core_n rd_val| s0)))
           (let ((j0 (bvsub ((_ extract 2 0) wc) #b001)))
             (let ((j (ite refl (bvnot j0) j0)))
               (let ((dbit (= ((_ extract 0 0) (bvlshr b ((_ zero_extend 5) j))) #b1)))
                 (or
                   (distinct (|protocol_core_n waiting| s1) (distinct wc #x01))
                   (and (distinct wc #x01)
                        (distinct (|protocol_core_n wait_cnt| s1) (bvsub wc #x01)))
                   (distinct (|protocol_core_n fetch_addr| s0)
                             (ite (= wc #x01)
                                  (bvadd (|protocol_core_n pc| s0) #x01)
                                  (|protocol_core_n pc| s0)))
                   (distinct (|protocol_core_n crc_state| s1)
                             (smt_p1_step (|protocol_core_n crc_state| s0)
                                          (|protocol_core_n crc_poly| s0)
                                          (|protocol_core_n crc_wm1| s0)
                                          refl
                                          dbit))
                   (distinct (|protocol_core_n crc_poly| s1) (|protocol_core_n crc_poly| s0))
                   (distinct (|protocol_core_n crc_wm1| s1)  (|protocol_core_n crc_wm1| s0))
                   (distinct (|protocol_core_n crc_refl| s1) refl)))))))))
(check-sat)
(pop 1)

; CHECK: p2_stuff_run_length_bound_and_stuf_flag_exact
(push 1)
(assert (and (|protocol_core_n rst_n| s0) (|protocol_core_n rst_n| s1)))
(assert (|protocol_core_n executing| s0))
(assert (= (|protocol_core_n opcode| s0) #xA))
(assert (= (|protocol_core_n rs| s0) #b00))
(assert (= (|protocol_core_n imm8| s0) #x17))
(assert
  (let ((cfg (|protocol_core_n line_cfg| s0))
        (cnt (|protocol_core_n line_cnt| s0)))
    (let ((rule ((_ extract 3 2) cfg))
          (n    ((_ extract 6 4) cfg)))
      (and
        (or (and (= rule #b01) (bvuge n #b001))
            (and (= rule #b10) (bvuge n #b010)))
        (bvule cnt n)
        (or
          (not (bvule (|protocol_core_n line_cnt| s1) n))
          (distinct (|protocol_core_n line_stuf| s1) (= cnt n)))))))
(check-sat)
(pop 1)

; CHECK: p2_nrzi_encode_and_differential_line_out_exact
(push 1)
(assert
  (let ((mode ((_ extract 1 0) (|protocol_core_n line_cfg| s0)))
        (lvl  (|protocol_core_n line_lvl| s0))
        (e    (|protocol_core_n line_e| s0))
        (lvln (|protocol_core_n line_lvl_n| s0)))
    (or
      (and (= mode #b01) (distinct lvln (ite e lvl (not lvl))))
      (and (= mode #b10) (distinct lvln (ite e (not lvl) lvl)))
      (and (= mode #b00) (distinct lvln e))
      (and (= (|protocol_core_n imm8| s0) #x18)
           (distinct (|protocol_core_n rctl_val| s0)
                     (concat #b000000 (concat (ite (not lvl) #b1 #b0) (ite lvl #b1 #b0))))))))
(check-sat)
(pop 1)
