; step_two_uart_like.asm -- two-step bus classifier, step two for the uart-like family (issue #891).
;
; GENERATED FILE -- DO NOT EDIT BY HAND.  Re-generate with
;   python3 firmware/tools/gen_classify_two_step.py
; from verification/classifier/two_step_trees.json.
; Host model: verification/classifier/two_step.py.
;
; Engine 1, flash slot 32, passive on uio[7:4]: never writes UIO_DIR,
; UIO_OD or UIO_OUT.  Posts one byte to Engine 0's mailbox, mirrors it on
; UO_OUT, halts.  The code is classify_roster.asm's; only the tree differs.

start:
        LDI   R1, 0x00
        WCTL  MBOX_STATUS, R1       ; mailbox destination <- Engine 0
        WCTL  LINE_CFG, R1          ; poll_hi <- 0
        WCTL  CRC_CFG, R1           ; crc_ptr <- 0
        WCTL  CRC_POLY, R1          ; CRC_POLY[0] (active wire mask) <- 0
        IN    R0, UIO_IN            ; initial bus state (edge 7)
        LDI   R2, 0xF0
        AND   R0, R2
        WCTL  CRC_POLY, R0          ; CRC_POLY[1] (init_bus)
        WCTL  CRC_CFG, R1           ; silence budget 0: no time-out yet
        LDI   R1, 0xEC
        WCTL  PM_ADDR, R1
        LDI   R1, 0x00

; ---- capture: classify_rules.asm's poll loop ------------------------------
.cyclesec poll_loop
poll_loop:
        LDI   R3, 0x02
        ADD   R1, R3
        BZ    poll_wrap
        WAIT  2
poll_sample:
        IN    R3, UIO_IN
        AND   R3, R2
        XOR   R3, R0
        BNZ   edge_cand
        JMP   poll_loop             ; 11 cycles per quiet poll
.endcyclesec

poll_wrap:
        RCTL  R3, LINE_CFG
        LDI   R2, 0x01
        ADD   R3, R2
        WCTL  LINE_CFG, R3
        RCTL  R2, CRC_CFG
        SUB   R2, R3
        LDI   R2, 0xF0
        BNZ   poll_sample
        JMP   stage1_done           ; silent for the whole budget

edge_cand:
        IN    R3, UIO_IN            ; confirm 80 ns later
        AND   R3, R2
        MOV   R2, R3
        XOR   R3, R0
        BZ    glitch_rej
        RCTL  R0, LINE_CFG
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R1        ; {poll_hi, poll_lo} -> PM[PM_ADDR++]
        RCTL  R0, CRC_CFG
        WCTL  CRC_CFG, R0           ; rewind crc_ptr, keep the budget
        RCTL  R1, CRC_POLY
        OR    R3, R1
        WCTL  CRC_CFG, R0
        WCTL  CRC_POLY, R3          ; active |= changed wires
        MOV   R0, R2
        RCTL  R3, PM_ADDR
        LDI   R1, 0xFE
        SUB   R1, R3
        BZ    stage1_done           ; 18 edges
        LDI   R1, 0xF4              ; 8th edge: arm the silence limit
        SUB   R3, R1
        BNZ   s1_keep_to
        LDI   R3, 0x7F              ; ~3.58 ms
        WCTL  CRC_CFG, R3
s1_keep_to:
        LDI   R1, 0x00
        WCTL  LINE_CFG, R1
        LDI   R1, 0x02
glitch_rej:
        LDI   R2, 0xF0
        JMP   poll_loop

; ---- pulse widths as fp7, and the shortest -------------------------------
stage1_done:
        RCTL  R1, PM_ADDR
        LDI   R3, 0xFF
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3        ; {0xFF, 0xFF} sentinel
        LDI   R0, 0x7F
        WCTL  LINE_CFG, R0          ; min_fp7
        LDI   R0, 0x00
        WCTL  PM_DATA_HI, R0
        LDI   R3, 0xED
        WCTL  PM_ADDR, R3

norm_min_loop:
        RCTL  R0, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        LDI   R3, 0x80
        AND   R3, R0
        BNZ   min_done
        LDI   R2, 0x00
s2_nloop:
        OR    R0, R0
        BNZ   s2_nshift
        LDI   R3, 0xF0
        AND   R3, R1
        BZ    s2_ndone
s2_nshift:
        SHF   R1, RIGHT
        LDI   R3, 0x08
        ADD   R2, R3
        LDI   R3, 0x01
        AND   R3, R0
        BZ    s2_nhi
        LDI   R3, 0x80
        OR    R1, R3
s2_nhi:
        SHF   R0, RIGHT
        JMP   s2_nloop
s2_ndone:
        ADD   R1, R2                ; fp7
        RCTL  R3, PM_ADDR
        LDI   R2, 0xFF
        ADD   R3, R2
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_LO, R1
        RCTL  R0, LINE_CFG
        SUB   R0, R1
        LDI   R3, 0x80
        AND   R3, R0
        BNZ   min_keep
        LDI   R0, 0x00
min_keep:
        ADD   R0, R1
        WCTL  LINE_CFG, R0
        JMP   norm_min_loop

; ---- histogram: bin m = min((fp7 - min) >> 2, 7) in the HI byte of 0xEC+m --
min_done:
        LDI   R3, 0xEC              ; 0xED.. already have HI = 0; clear 0xEC
        WCTL  PM_ADDR, R3
        LDI   R0, 0x00
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R2, 0xED              ; next pulse
hist_loop:
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        LDI   R3, 0x80
        AND   R3, R0
        BNZ   hist_done             ; sentinel
        RCTL  R1, LINE_CFG
        SUB   R0, R1
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        LDI   R3, 0xF8
        AND   R3, R0
        BZ    hist_bin
        LDI   R0, 0x07
hist_bin:
        LDI   R3, 0xEC
        ADD   R0, R3
        WCTL  PM_ADDR, R0
        RCTL  R3, PM_DATA_HI        ; count
        RCTL  R1, PM_DATA_LO        ; keep the low byte (it may be a pulse)
        WCTL  PM_ADDR, R0
        LDI   R0, 0x01
        ADD   R3, R0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R1
        ADD   R2, R0
        JMP   hist_loop

; ---- feature 8: number of active wires; feature 9: any of them idle high --
hist_done:
        LDI   R0, 0x00
        WCTL  CRC_CFG, R0
        RCTL  R2, CRC_POLY          ; active
        RCTL  R1, CRC_POLY          ; init_bus
        AND   R1, R2
pop_loop:
        OR    R2, R2
        BZ    pop_done
        LDI   R3, 0xF0              ; R2 & (R2 - 0x10): drop one wire
        ADD   R3, R2
        AND   R2, R3
        LDI   R3, 0x01
        ADD   R0, R3
        JMP   pop_loop
pop_done:
        LDI   R3, 0xF4
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0        ; PM_ADDR -> 0xF5
        OR    R1, R1
        BZ    idle_store
        LDI   R1, 0x01
idle_store:
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1

; ---- tree interpreter: R1 = node address ----------------------------------
        LDI   R1, 0xc4
node:
        WCTL  PM_ADDR, R1
        RCTL  R2, PM_DATA_HI        ; right child, 0 = leaf
        RCTL  R0, PM_DATA_LO        ; answer byte, or the test
        OR    R2, R2
        BZ    commit_ans
        LDI   R3, 0x01
        ADD   R1, R3                ; left child
        LDI   R3, 0x80
        AND   R3, R0
        BZ    count_test
        RCTL  R3, LINE_CFG          ; bit 7 of min - (0x80 | t): min >= t
        SUB   R3, R0
        MOV   R0, R3
        JMP   decide
count_test:
        MOV   R3, R0
        LDI   R0, 0x0F
        AND   R3, R0
        LDI   R0, 0xEC
        ADD   R3, R0                ; feature address
        RCTL  R0, PM_DATA_LO        ; the test byte again (still latched)
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT             ; threshold - 1
        WCTL  PM_ADDR, R3
        RCTL  R3, PM_DATA_HI
        SUB   R0, R3                ; bit 7 of (t - 1) - v: v >= t
decide:
        LDI   R3, 0x80
        AND   R3, R0
        BZ    node
        MOV   R1, R2
        JMP   node

commit_ans:
        WCTL  MBOX_DATA, R0
        OUT   UO_OUT, R0
        HALT

; ---- tree: .word {right child, test or answer} ---------------------------
tree:
        .word 0xCA99           ; 0xC4  min_fp7 >= 25 ? 0xCA : next
        .word 0xC707           ; 0xC5  h7 >= 1 ? 0xC7 : next
        .word 0x000C           ; 0xC6  dmx512
        .word 0xC947           ; 0xC7  h7 >= 5 ? 0xC9 : next
        .word 0x0002           ; 0xC8  uart
        .word 0x00C0           ; 0xC9  unknown
        .word 0xDC07           ; 0xCA  h7 >= 1 ? 0xDC : next
        .word 0xD660           ; 0xCB  h0 >= 7 ? 0xD6 : next
        .word 0xD1B0           ; 0xCC  min_fp7 >= 48 ? 0xD1 : next
        .word 0xD042           ; 0xCD  h2 >= 5 ? 0xD0 : next
        .word 0xC8A1           ; 0xCE  min_fp7 >= 33 ? 0xC8 : next
        .word 0x00C0           ; 0xCF  unknown
        .word 0x0007           ; 0xD0  modbus_rtu
        .word 0xD3B5           ; 0xD1  min_fp7 >= 53 ? 0xD3 : next
        .word 0x0003           ; 0xD2  midi
        .word 0xD022           ; 0xD3  h2 >= 3 ? 0xD0 : next
        .word 0xC809           ; 0xD4  idle_high >= 1 ? 0xC8 : next
        .word 0x0007           ; 0xD5  modbus_rtu
        .word 0xD9B5           ; 0xD6  min_fp7 >= 53 ? 0xD9 : next
        .word 0xD2B0           ; 0xD7  min_fp7 >= 48 ? 0xD2 : next
        .word 0x0007           ; 0xD8  modbus_rtu
        .word 0xD003           ; 0xD9  h3 >= 1 ? 0xD0 : next
        .word 0xC9CC           ; 0xDA  min_fp7 >= 76 ? 0xC9 : next
        .word 0x0007           ; 0xDB  modbus_rtu
        .word 0xDF10           ; 0xDC  h0 >= 2 ? 0xDF : next
        .word 0xC809           ; 0xDD  idle_high >= 1 ? 0xC8 : next
        .word 0x0007           ; 0xDE  modbus_rtu
        .word 0xE717           ; 0xDF  h7 >= 2 ? 0xE7 : next
        .word 0xE442           ; 0xE0  h2 >= 5 ? 0xE4 : next
        .word 0xC809           ; 0xE1  idle_high >= 1 ? 0xC8 : next
        .word 0xC8B5           ; 0xE2  min_fp7 >= 53 ? 0xC8 : next
        .word 0x0003           ; 0xE3  midi
        .word 0xD0B5           ; 0xE4  min_fp7 >= 53 ? 0xD0 : next
        .word 0xD2B0           ; 0xE5  min_fp7 >= 48 ? 0xD2 : next
        .word 0x0007           ; 0xE6  modbus_rtu
        .word 0xEA02           ; 0xE7  h2 >= 1 ? 0xEA : next
        .word 0xC8A1           ; 0xE8  min_fp7 >= 33 ? 0xC8 : next
        .word 0x00C0           ; 0xE9  unknown
        .word 0xC820           ; 0xEA  h0 >= 3 ? 0xC8 : next
        .word 0x00C0           ; 0xEB  unknown
