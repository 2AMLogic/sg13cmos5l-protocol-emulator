; SPDX-License-Identifier: Apache-2.0
; formal/smt/boot_rom_safety.smt2
;
; Layer 5 Boot-ROM Count-Complement, CRC Guard & Unverified-SRAM Isolation Proofs
; on `rtl/protocol_boot_rom.v` + `rtl/protocol_core.v`
; (appended after Yosys `write_smt2 -wires` output for BOTH `protocol_boot_rom` and `protocol_core`).

(declare-const r0 |protocol_boot_rom_s|)
(declare-const c0 |protocol_core_s|)
(assert (|protocol_boot_rom_h| r0))
(assert (|protocol_core_h| c0))

(define-fun rom_at ((a (_ BitVec 8)) (expected (_ BitVec 16))) Bool
  (=> (= (|protocol_boot_rom_n addr| r0) a)
      (= (|protocol_boot_rom_n word| r0) expected)))

; CHECK: boot_rom_unique_wctl_run_at_0xA7
(push 1)
(assert
  (let ((a (|protocol_boot_rom_n addr| r0))
        (w (|protocol_boot_rom_n word| r0)))
    (let ((is_wctl_run (and (= ((_ extract 15 12) w) #xA)
                            (= ((_ extract 9 8) w) #b00)
                            (= ((_ extract 7 0) w) #x05))))
      (distinct is_wctl_run (= a #xA7)))))
(check-sat)
(pop 1)

; CHECK: boot_rom_outside_image_and_spi_fail_halt
(push 1)
(assert (bvuge (|protocol_boot_rom_n addr| r0) #xE7))
(assert (distinct (|protocol_boot_rom_n word| r0) #xF000))
(check-sat)
(pop 1)

; CHECK: boot_rom_f8_complement_algebra_and_h_comp_words_exact
(push 1)
(declare-const f8_count (_ BitVec 8))
(declare-const f8_comp  (_ BitVec 8))
(assert (or
  (distinct (= (bvadd (bvxor f8_comp f8_count) #x01) #x00)
            (= f8_comp (bvnot f8_count)))
  (not (rom_at #x7F #x9A00))
  (not (rom_at #x80 #x7200))
  (not (rom_at #x81 #x3100))
  (not (rom_at #x82 #x1015))
  (not (rom_at #x83 #xE040))
  (not (rom_at #x84 #x1C02))
  (not (rom_at #x85 #xC00F))
))
(check-sat)
(pop 1)

; CHECK: boot_rom_warm_and_spi_zero_sig_and_crc_guard_words_exact
(push 1)
(assert (not (and
  (rom_at #x9E #x6100)
  (rom_at #x9F #xD009)
  (rom_at #xA0 #x9207)
  (rom_at #xA1 #x9606)
  (rom_at #xA2 #x6100)
  (rom_at #xA3 #xE009)
  (rom_at #xA4 #x6F00)
  (rom_at #xA5 #x1C00)
  (rom_at #xA6 #x8C00)
  (rom_at #xA7 #xA805)
  (rom_at #xDA #x9207)
  (rom_at #xDB #x9606)
  (rom_at #xDC #x6100)
  (rom_at #xDD #xE0E7)
  (rom_at #xDE #x18FF)
  (rom_at #xDF #xA802)
  (rom_at #xE0 #x9A03)
  (rom_at #xE1 #x9204)
  (rom_at #xE2 #x6200)
  (rom_at #xE3 #xD0E7)
  (rom_at #xE6 #xC0A4)
  (rom_at #xE7 #xF000)
)))
(check-sat)
(pop 1)

; CHECK: core_fetch_rom_isolates_unverified_sram_pm_fetch
(push 1)
(assert (|protocol_core_n fetch_rom| c0))
(assert (distinct
  (|protocol_core_n pm_fetch| c0)
  (and (|protocol_core_n ctl_stall| c0) (|protocol_core_n stall_run| c0))))
(check-sat)
(pop 1)
