; SPDX-License-Identifier: Apache-2.0
; Single-board DR 0039 loopback for --grade s6_buffer_loopback at 50 MHz.
; Use the default wrapper (lane mode off) with idle, pulled-up UIO pads.
; Only UIO[4] (A, header 38) and UIO[6] (B, header 15) ever drive, low only.
; Neither may be wired to an external driver. UO carries the readback bytes.
;
; Record only falling edges. Stop both writers before releasing the pins
; and allow 1,024 clocks for pull-up recovery before each capture window.

        LDI  R0, 0x50
        OUT  UIO_OUT, R0        ; preload release, leave UIO_DIR at reset
        WCTL UIO_OD, R0
        LDI  R1, 0x10
        WCTL CAP_MASK, R1
        LDI  R2, 0x40
        WCTL CAP2_MASK, R2

        LDI  R3, 0              ; pulse pair counter
arm:
        WAIT 255
        WAIT 255
        WAIT 255
        WAIT 255
        IN   R2, UIO_IN
        AND  R2, R0
        SUB  R2, R0             ; both high, R2 = 0
        BNZ  fault
        LDI  R1, 2              ; one-word capture, {pins, timestamp low}
        WCTL CAP_CFG, R1
        WCTL CAP2_CFG, R1

        LDI  R1, 1
        ADD  R3, R1
        MOV  R0, R3
        SUB  R0, R1
        BZ   a_first
        SUB  R0, R1
        BZ   b_first
        JMP  both_low           ; pair 3, both fall together
a_first:
        LDI  R1, 0x40
        OUT  UIO_OUT, R1        ; pair 1, A falls 8 clocks before B
        WAIT 5
        JMP  both_low
b_first:
        LDI  R1, 0x10
        OUT  UIO_OUT, R1        ; pair 2, B falls 16 clocks before A
        WAIT 14
both_low:
        OUT  UIO_OUT, R2
        WAIT 7                  ; let synchronized samples reach both SRAMs
        WCTL CAP_CFG, R2
        WCTL CAP2_CFG, R2
        LDI  R0, 0x50
        OUT  UIO_OUT, R0        ; release both pads
        MOV  R1, R3
        LDI  R2, 3
        SUB  R1, R2
        BNZ  arm

        RCTL R0, BUF_WLO
        RCTL R1, BUF2_WLO
        LDI  R2, 0xA6
        OUT  UO_OUT, R2         ; readback clock 0
        OUT  UO_OUT, R0         ; clock 1, A record count
        OUT  UO_OUT, R1         ; clock 2, B record count
        LDI  R2, 3
        SUB  R0, R2
        BNZ  fault
        SUB  R1, R2
        BNZ  fault

read_pair:
        RCTL R0, BUF_HI
        RCTL R1, BUF_LO
        RCTL R2, BUF2_HI
        RCTL R3, BUF2_LO
        OUT  UO_OUT, R0         ; clocks 12, 24 and 36, A pin snapshot
        OUT  UO_OUT, R1         ; A timestamp low byte
        OUT  UO_OUT, R2         ; B pin snapshot
        OUT  UO_OUT, R3         ; B timestamp low byte
        RCTL R0, BUF_RLO
        LDI  R1, 3
        SUB  R0, R1
        BNZ  read_pair
        LDI  R0, 0x5A
        OUT  UO_OUT, R0         ; clock 45, success
        HALT

fault:
        LDI  R0, 0xEE
        OUT  UO_OUT, R0
        HALT
