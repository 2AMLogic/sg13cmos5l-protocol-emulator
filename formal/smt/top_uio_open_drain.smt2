; SPDX-License-Identifier: Apache-2.0
; formal/smt/top_uio_open_drain.smt2
;
; Layer 7 Top-Level Open-Drain Glitch Freedom & Pin Mux Proofs
; on `src/tt_um_2amlogic_protocol_emulator.v`
; (appended after Yosys `write_smt2 -wires` output for `tt_um_2amlogic_protocol_emulator`).
;
; Proves:
; 1. `uio_od[i] = 1 -> uio_out[i] = 0` unconditionally.
; 2. `(uio_out & uio_oe & uio_od) == 8'h00` unconditionally (no active-high drive).
; 3. Arbitrary 2-state transport skew `(s_out, s_oe)` with `uio_od` held high on pin `i`
;    NEVER drives `uio_out(s_out)[i] = 1 && uio_oe(s_oe)[i] = 1` simultaneously!
; 4. Hardware reset puts all 8 bidirectional pads into high-Z input mode (`uio_oe == 8'h00`)
;    and drives `uo_out == 8'h00`.
; 5. Load-phase `uo_out` CRC byte mux vs `run_phase` `core_uo_out` isolation.

(declare-const s0 |tt_um_2amlogic_protocol_emulator_s|)
(declare-const s1 |tt_um_2amlogic_protocol_emulator_s|)
(declare-const s_skew |tt_um_2amlogic_protocol_emulator_s|)

(assert (|tt_um_2amlogic_protocol_emulator_h| s0))
(assert (|tt_um_2amlogic_protocol_emulator_h| s1))
(assert (|tt_um_2amlogic_protocol_emulator_h| s_skew))
(assert (|tt_um_2amlogic_protocol_emulator_t| s0 s1))

; CHECK: top_uio_od_forces_uio_out_low
(push 1)
(assert (distinct
  (bvand (|tt_um_2amlogic_protocol_emulator_n uio_out| s0)
         (|tt_um_2amlogic_protocol_emulator_n uio_od| s0))
  #x00))
(check-sat)
(pop 1)

; CHECK: top_uio_open_drain_never_drives_high
(push 1)
(assert (distinct
  (bvand (bvand (|tt_um_2amlogic_protocol_emulator_n uio_out| s0)
                (|tt_um_2amlogic_protocol_emulator_n uio_oe| s0))
         (|tt_um_2amlogic_protocol_emulator_n uio_od| s0))
  #x00))
(check-sat)
(pop 1)

; CHECK: top_uio_arbitrary_2state_skew_glitch_free
(push 1)
; Even when `uio_out` is sampled from `s0` (delay d_out) and `uio_oe` is sampled
; from a completely independent state `s_skew` (delay d_oe), any pin `i` with
; `uio_od(s0)[i] = 1` NEVER sees `uio_out(s0)[i] = 1 && uio_oe(s_skew)[i] = 1`!
(assert (distinct
  (bvand (bvand (|tt_um_2amlogic_protocol_emulator_n uio_out| s0)
                (|tt_um_2amlogic_protocol_emulator_n uio_oe| s_skew))
         (|tt_um_2amlogic_protocol_emulator_n uio_od| s0))
  #x00))
(check-sat)
(pop 1)

; CHECK: top_reset_all_uio_high_z_and_uo_zero
(push 1)
(assert (not (|tt_um_2amlogic_protocol_emulator_n rst_n| s0)))
(assert (or
  (distinct (|tt_um_2amlogic_protocol_emulator_n uio_oe| s1)  #x00)
  (distinct (|tt_um_2amlogic_protocol_emulator_n uio_out| s1) #x00)
  (distinct (|tt_um_2amlogic_protocol_emulator_n uo_out| s1)  #x00)))
(check-sat)
(pop 1)

; CHECK: top_uo_out_run_phase_isolation_and_load_crc_mux
(push 1)
(assert (or
  (and (|tt_um_2amlogic_protocol_emulator_n run_phase| s0)
       (distinct (|tt_um_2amlogic_protocol_emulator_n uo_out| s0)
                 (|tt_um_2amlogic_protocol_emulator_n core_uo_out| s0)))
  (and (not (|tt_um_2amlogic_protocol_emulator_n run_phase| s0))
       (distinct (|tt_um_2amlogic_protocol_emulator_n uo_out| s0)
                 (ite (= ((_ extract 1 1) (|tt_um_2amlogic_protocol_emulator_n ui_in| s0)) #b1)
                      ((_ extract 15 8) (|tt_um_2amlogic_protocol_emulator_n pm_crc| s0))
                      ((_ extract 7 0)  (|tt_um_2amlogic_protocol_emulator_n pm_crc| s0)))))))
(check-sat)
(pop 1)
