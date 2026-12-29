; classify_learned.asm -- Engine 1 learned protocol classifier (issue #868,
; epic #862 phase 2; DR 0027 / DR 0030 passive unknown-bus listener).
;
; GENERATED FILE -- DO NOT EDIT BY HAND.
; Re-generate from `verification/classifier/learned.json` via:
;   python3 firmware/tools/gen_classify_learned.py
; Verified in CI by `python3 firmware/tools/check_firmware.py`.
; Quantised model: `score-table-firmware` (scale=2.5, margin=11,
; min_events=4, max_events=13, cap_base=243).
;
; Pin & mailbox contract (DR 0030, shared with `supervisor.asm` #866 & #867):
;   * Passively samples `UIO_IN` masked with `0xF0` (`uio[7:4]` = W0..W3).
;   * Never writes `UIO_DIR`, `UIO_OD`, or `UIO_OUT` (`uio_oe[7:4] == 0`).
;   * Sets `WCTL MBOX_STATUS, 0` at startup so `WCTL MBOX_DATA` targets
;     Engine 0 (DR 0027 resets Engine 1's mailbox destination to Engine 2).
;   * Posts non-zero verdict byte (`uart=0x02`, `can=0x04`, `i2c=0x05`,
;     `spi=0x06`, `ws2812=0x80`, `unknown=0xC0`) to `MBOX_DATA`, mirrors it
;     to `UO_OUT` (gated to 0 on Engine 1 when `PIN_UO_MASK = 0x00`), and HALTs.

        JMP   init
        LDI   R0, 63
        LDI   R0, 65
        LDI   R0, 65
        LDI   R0, 65
        LDI   R0, 65
        LDI   R0, 64
        LDI   R2, 0x08
        LDI   R1, 0x08
        LDI   R2, 0xA0
        LDI   R0, 0xA0
        LDI   R2, 0xA2
        LDI   R0, 0xA0
        LDI   R0, 0xA2
        LDI   R0, 0x21
        LDI   R0, 0x22
        LDI   R0, 0x12
        LDI   R0, 0x02
        LDI   R0, 0x02
        LDI   R0, 0x01
        LDI   R0, 0x02
        LDI   R0, 0x2A
        LDI   R1, 0x80
        LDI   R2, 0x00
        LDI   R2, 0x00
        LDI   R2, 0x80
        LDI   R1, 0x94
        LDI   R0, 0x00
init:
        LDI   R0, 0x1F
        WCTL  CRC_CFG, R0
        LDI   R0, 243
        WCTL  PM_ADDR, R0
        WCTL  CRC_POLY, R0
        LDI   R0, 0x00
        WCTL  MBOX_STATUS, R0
        LDI   R2, 120
        WCTL  LINE_CFG, R2
        LDI   R2, 1
        LDI   R3, 0xF0
        IN    R1, UIO_IN
        AND   R1, R3
        WCTL  CRC_POLY, R1
        WCTL  CRC_POLY, R0
        LDI   R0, 30
        WCTL  CRC_POLY, R0
poll_loop:
        IN    R0, UIO_IN
        XOR   R0, R1
        AND   R0, R3
        BNZ   on_change
        LDI   R0, 1
        ADD   R2, R0
        BNZ   poll_loop
on_wrap:
        LDI   R0, 0x0F
        AND   R0, R1
        LDI   R2, 15
        SUB   R0, R2
        BZ    at_15
        LDI   R0, 1
        ADD   R1, R0
wrap_cont:
        LDI   R2, 1
        JMP   poll_loop
at_15:
        RCTL  R0, PM_ADDR
        LDI   R2, 243
        SUB   R0, R2
        BNZ   score_part
        RCTL  R0, LINE_CFG
        LDI   R2, 1
        SUB   R0, R2
        BZ    emit_unknown
        WCTL  LINE_CFG, R0
        JMP   wrap_cont
on_change:
        XOR   R1, R0
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R2
        AND   R1, R3
        RCTL  R0, PM_ADDR
        OR    R0, R0
        BZ    ev_loop
        LDI   R2, 2
        JMP   poll_loop
score_part:
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
ev_loop:
        LDI   R0, 0x1F
        WCTL  CRC_CFG, R0
        RCTL  R0, CRC_POLY
        OR    R0, R0
        BZ    emit_unknown
        WCTL  PM_ADDR, R0
        RCTL  R1, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        RCTL  R3, CRC_POLY
        WCTL  LINE_CFG, R1
        LDI   R0, 0xF0
        AND   R1, R0
        XOR   R3, R1
        BZ    emit_unknown
        RCTL  R0, CRC_POLY
        OR    R3, R0
        RCTL  R0, CRC_POLY
        WCTL  CRC_STATE, R0
        WCTL  CRC_POLY, R1
        WCTL  CRC_POLY, R3
        WCTL  CRC_STATE, R2
        RCTL  R0, PM_ADDR
        WCTL  CRC_POLY, R0
        LDI   R1, 0x8D
        LDI   R0, 1
act_lp:
        ADD   R1, R0
        MOV   R2, R3
        SUB   R2, R0
        AND   R3, R2
        BNZ   act_lp
        RCTL  R0, CRC_STATE
        WCTL  CRC_STATE, R1
        RCTL  R2, CRC_STATE
        RCTL  R1, CRC_STATE
        RCTL  R0, LINE_CFG
        LDI   R3, 0x0F
        AND   R0, R3
        LDI   R3, 0
        BZ    wb_sh2
        MOV   R2, R0
        LDI   R3, 11
wb_sh2:
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        LDI   R0, 2
        ADD   R2, R0
fp_lp:
        LDI   R0, 0xFC
        AND   R0, R2
        BZ    fp_done
        SHF   R2, RIGHT
        LDI   R0, 2
        ADD   R3, R0
        JMP   fp_lp
fp_done:
        ADD   R3, R2
        LDI   R0, 2
        SUB   R3, R0
        SUB   R1, R3
        LDI   R2, 18
        BZ    got_del
        LDI   R0, 1
        ADD   R1, R0
        LDI   R2, 19
        BZ    got_del
        SUB   R1, R0
        SUB   R1, R0
        BZ    got_del
        LDI   R2, 20
got_del:
        LDI   R0, 0x1F
        WCTL  CRC_CFG, R0
        WCTL  CRC_STATE, R3
        WCTL  CRC_STATE, R2
        RCTL  R0, CRC_STATE
        WCTL  CRC_POLY, R3
        LDI   R0, 0x10
        WCTL  PM_DATA_HI, R0
col_loop:
        RCTL  R0, CRC_STATE
        WCTL  LINE_CFG, R0
        RCTL  R0, LINE_CFG
        LDI   R1, 7
        ADD   R0, R1
        WCTL  PM_ADDR, R0
        RCTL  R1, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        LDI   R3, 1
cls_loop:
        MOV   R0, R2
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        OR    R2, R1
        LDI   R1, 3
        AND   R0, R1
        WCTL  PM_ADDR, R3
        RCTL  R1, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        ADD   R1, R0
        LDI   R0, 1
        SUB   R1, R0
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_LO, R1
        RCTL  R3, PM_ADDR
        LDI   R1, 0
        LDI   R0, 6
        SUB   R0, R3
        BNZ   cls_loop
        RCTL  R0, LINE_OUT
        LDI   R1, 1
        AND   R0, R1
        BZ    col_loop
        RCTL  R0, CRC_POLY
        RCTL  R2, CRC_POLY
        LDI   R0, 247
        SUB   R2, R0
        LDI   R0, 0x80
        AND   R0, R2
        BNZ   ev_loop
        LDI   R1, 0
        LDI   R2, 0
        LDI   R0, 1
        WCTL  PM_ADDR, R0
lead_loop:
        RCTL  R0, PM_DATA_HI
        RCTL  R3, PM_DATA_LO
        SUB   R3, R2
        LDI   R0, 0x80
        AND   R0, R3
        BNZ   lead_next
        ADD   R3, R2
        MOV   R2, R3
        SUB   R3, R1
        BZ    lead_next
        LDI   R0, 0x80
        AND   R0, R3
        BNZ   lead_next
        MOV   R2, R1
        ADD   R1, R3
        RCTL  R0, PM_ADDR
        WCTL  LINE_CFG, R0
lead_next:
        RCTL  R0, PM_ADDR
        LDI   R3, 7
        SUB   R0, R3
        BNZ   lead_loop
        RCTL  R0, LINE_CFG
        LDI   R3, 7
        SUB   R3, R0
        BZ    ev_loop
        SUB   R1, R2
        LDI   R3, 11
        SUB   R1, R3
        LDI   R3, 0x80
        AND   R3, R1
        BNZ   ev_loop
        LDI   R1, 3
        SUB   R1, R0
        BNZ   emit_r0
        LDI   R0, 0x80
        JMP   emit_r0
emit_unknown:
        LDI   R0, 0xC0
emit_r0:
        WCTL  MBOX_DATA, R0
        OUT   UO_OUT, R0
        HALT
