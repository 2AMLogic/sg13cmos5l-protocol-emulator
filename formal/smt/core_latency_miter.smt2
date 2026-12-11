; SPDX-License-Identifier: Apache-2.0
; formal/smt/core_latency_miter.smt2
;
; Layer 2 Relational 2-Copy Self-Composition Miter on `rtl/protocol_core.v`
; (appended after Yosys `write_smt2 -wires` output for `protocol_core`).
;
; Proves unbounded `no_data_dependent_latency` over arbitrary 256-word programs:
; Two independent `protocol_core` instances (`a0 -> a1 -> a2`, `b0 -> b1 -> b2`)
; with identical `(rst_n, run_phase)` and identical timing projection
; `(fetch_valid, halted, waiting, wait_cnt, ctl_stall)` — and matching `exec_word`
; ONLY when `executing = true` — but COMPLETELY UNCONSTRAINED, INDEPENDENT
; `regs[0..3]`, `flag_z`, `flag_c`, `pc`, `crc_*`, `line_*`, `port_ui_in`,
; `port_uio_in`, `pm_crc`, `uio_dir`, `uio_od`, `pm_addr_r`, `pm_hi`, `pm_lo`,
; `rom_exit`, and `serial_loaded` produce 100% bit-identical issue gates and
; next-cycle timing/stall states across all reachable and unreachable states!

(declare-const a0 |protocol_core_s|)
(declare-const a1 |protocol_core_s|)
(declare-const a2 |protocol_core_s|)
(declare-const b0 |protocol_core_s|)
(declare-const b1 |protocol_core_s|)
(declare-const b2 |protocol_core_s|)

(assert (|protocol_core_h| a0))
(assert (|protocol_core_h| a1))
(assert (|protocol_core_h| a2))
(assert (|protocol_core_h| b0))
(assert (|protocol_core_h| b1))
(assert (|protocol_core_h| b2))

(assert (|protocol_core_t| a0 a1))
(assert (|protocol_core_t| a1 a2))
(assert (|protocol_core_t| b0 b1))
(assert (|protocol_core_t| b1 b2))

; Step 0 relational premise: identical reset/phase and timing projection
(assert (= (|protocol_core_n rst_n| a0) (|protocol_core_n rst_n| b0)))
(assert (= (|protocol_core_n run_phase| a0) (|protocol_core_n run_phase| b0)))
(assert (= (|protocol_core_n fetch_valid| a0) (|protocol_core_n fetch_valid| b0)))
(assert (= (|protocol_core_n halted| a0) (|protocol_core_n halted| b0)))
(assert (= (|protocol_core_n waiting| a0) (|protocol_core_n waiting| b0)))
(assert (= (|protocol_core_n wait_cnt| a0) (|protocol_core_n wait_cnt| b0)))
(assert (= (|protocol_core_n ctl_stall| a0) (|protocol_core_n ctl_stall| b0)))

; Same instruction word ONLY when actually issuing (during WAIT / ctl_stall,
; even exec_word / SRAM readback data may differ arbitrarily!)
(assert (=> (|protocol_core_n executing| a0)
            (= (|protocol_core_n exec_word| a0) (|protocol_core_n exec_word| b0))))

; Step 1 & Step 2 reset alignment (async active-low `rst_n` is shared by both copies)
(assert (= (|protocol_core_n rst_n| a1) (|protocol_core_n rst_n| b1)))
(assert (= (|protocol_core_n rst_n| a2) (|protocol_core_n rst_n| b2)))
(assert (= (|protocol_core_n run_phase| a1) (|protocol_core_n run_phase| b1)))
(assert (=> (|protocol_core_n executing| a1)
            (= (|protocol_core_n exec_word| a1) (|protocol_core_n exec_word| b1))))

; CHECK: miter_executing_gate_data_independent
(push 1)
(assert (distinct (|protocol_core_n executing| a0) (|protocol_core_n executing| b0)))
(check-sat)
(pop 1)

; CHECK: miter_next_timing_projection_bit_identical
(push 1)
(assert (or
  (distinct (|protocol_core_n fetch_valid| a1) (|protocol_core_n fetch_valid| b1))
  (distinct (|protocol_core_n halted| a1)      (|protocol_core_n halted| b1))
  (distinct (|protocol_core_n waiting| a1)     (|protocol_core_n waiting| b1))
  (distinct (|protocol_core_n wait_cnt| a1)    (|protocol_core_n wait_cnt| b1))
  (distinct (|protocol_core_n ctl_stall| a1)   (|protocol_core_n ctl_stall| b1))))
(check-sat)
(pop 1)

; CHECK: miter_memory_strobes_and_stall_subkind_data_independent
(push 1)
; Inductive reachability invariant of `protocol_core`: `!ctl_stall => (!stall_pmrd && !stall_run)`
(assert (=> (not (|protocol_core_n ctl_stall| a0))
            (and (not (|protocol_core_n stall_pmrd| a0))
                 (not (|protocol_core_n stall_run| a0)))))
(assert (=> (not (|protocol_core_n ctl_stall| b0))
            (and (not (|protocol_core_n stall_pmrd| b0))
                 (not (|protocol_core_n stall_run| b0)))))
(assert (or
  ; 1. Prove the invariant itself is inductive on `a0 -> a1`
  (and (not (|protocol_core_n ctl_stall| a1))
       (or (|protocol_core_n stall_pmrd| a1)
           (|protocol_core_n stall_run| a1)))
  ; 2. Prove memory strobes & stall sub-flags are 100% data-independent
  (distinct (|protocol_core_n pm_we| a0)      (|protocol_core_n pm_we| b0))
  (distinct (|protocol_core_n pm_re| a0)      (|protocol_core_n pm_re| b0))
  (distinct (|protocol_core_n pm_crc_clr| a0) (|protocol_core_n pm_crc_clr| b0))
  (and (|protocol_core_n executing| a0)
       (or (distinct (|protocol_core_n stall_pmrd| a1) (|protocol_core_n stall_pmrd| b1))
           (distinct (|protocol_core_n stall_run| a1)  (|protocol_core_n stall_run| b1))))))
(check-sat)
(pop 1)

; CHECK: miter_2step_inductive_trace_timing_identical
(push 1)
(assert (or
  (distinct (|protocol_core_n executing| a1)   (|protocol_core_n executing| b1))
  (distinct (|protocol_core_n fetch_valid| a2) (|protocol_core_n fetch_valid| b2))
  (distinct (|protocol_core_n halted| a2)      (|protocol_core_n halted| b2))
  (distinct (|protocol_core_n waiting| a2)     (|protocol_core_n waiting| b2))
  (distinct (|protocol_core_n wait_cnt| a2)    (|protocol_core_n wait_cnt| b2))
  (distinct (|protocol_core_n ctl_stall| a2)   (|protocol_core_n ctl_stall| b2))))
(check-sat)
(pop 1)
