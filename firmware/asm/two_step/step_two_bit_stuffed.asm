; step_two_bit_stuffed.asm -- two-step bus classifier, step two for the bit-stuffed family (issue #891).
;
; GENERATED FILE -- DO NOT EDIT BY HAND.  Re-generate with
;   python3 firmware/tools/gen_classify_two_step.py
; from verification/classifier/two_step_trees.json.
; Host model: verification/classifier/two_step.py.
;
; Engine 1, flash slot 33, passive on uio[7:4]: never writes UIO_DIR,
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
        .word 0xD118           ; 0xC4  nwires >= 2 ? 0xD1 : next
        .word 0xCF06           ; 0xC5  h6 >= 1 ? 0xCF : next
        .word 0xC807           ; 0xC6  h7 >= 1 ? 0xC8 : next
        .word 0x0004           ; 0xC7  can_2a
        .word 0xC791           ; 0xC8  min_fp7 >= 17 ? 0xC7 : next
        .word 0xCB90           ; 0xC9  min_fp7 >= 16 ? 0xCB : next
        .word 0x0004           ; 0xCA  can_2a
        .word 0xCD40           ; 0xCB  h0 >= 5 ? 0xCD : next
        .word 0x00C0           ; 0xCC  unknown
        .word 0xCC09           ; 0xCD  idle_high >= 1 ? 0xCC : next
        .word 0x0004           ; 0xCE  can_2a
        .word 0xCC22           ; 0xCF  h2 >= 3 ? 0xCC : next
        .word 0x0004           ; 0xD0  can_2a
        .word 0xCC07           ; 0xD1  h7 >= 1 ? 0xCC : next
        .word 0xD460           ; 0xD2  h0 >= 7 ? 0xD4 : next
        .word 0x00C0           ; 0xD3  unknown
        .word 0xE451           ; 0xD4  h1 >= 6 ? 0xE4 : next
        .word 0xCC06           ; 0xD5  h6 >= 1 ? 0xCC : next
        .word 0xE012           ; 0xD6  h2 >= 2 ? 0xE0 : next
        .word 0xDD03           ; 0xD7  h3 >= 1 ? 0xDD : next
        .word 0xCC41           ; 0xD8  h1 >= 5 ? 0xCC : next
        .word 0xDC05           ; 0xD9  h5 >= 1 ? 0xDC : next
        .word 0xDC04           ; 0xDA  h4 >= 1 ? 0xDC : next
        .word 0x00C0           ; 0xDB  unknown
        .word 0x0010           ; 0xDC  usb_ls
        .word 0xDC13           ; 0xDD  h3 >= 2 ? 0xDC : next
        .word 0xDC70           ; 0xDE  h0 >= 8 ? 0xDC : next
        .word 0x00C0           ; 0xDF  unknown
        .word 0xDC70           ; 0xE0  h0 >= 8 ? 0xDC : next
        .word 0xCC22           ; 0xE1  h2 >= 3 ? 0xCC : next
        .word 0xDC13           ; 0xE2  h3 >= 2 ? 0xDC : next
        .word 0x00C0           ; 0xE3  unknown
        .word 0xEA13           ; 0xE4  h3 >= 2 ? 0xEA : next
        .word 0xDC05           ; 0xE5  h5 >= 1 ? 0xDC : next
        .word 0xCC71           ; 0xE6  h1 >= 8 ? 0xCC : next
        .word 0xCC03           ; 0xE7  h3 >= 1 ? 0xCC : next
        .word 0xDC14           ; 0xE8  h4 >= 2 ? 0xDC : next
        .word 0x00C0           ; 0xE9  unknown
        .word 0xCC05           ; 0xEA  h5 >= 1 ? 0xCC : next
        .word 0x0010           ; 0xEB  usb_ls
