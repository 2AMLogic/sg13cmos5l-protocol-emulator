; uart_stream.asm -- Engine 0 page 3 (data_page = 2): Radix-128 pulse quantizer
; calling uart_solve.div128_round, pb_step, record_k, and streamlined Radix-128
; 8N1 byte streamer (rem_bits = 9..1 countdown, LINE_CFG[6] = got_edge).

pb_ret: OR    R2, R2
        BZ    record_k
        RCTL  R3, MBOX_DATA
        LDI   R2, 0x80
        AND   R2, R3
        BZ    pb_quant
        LDI   R3, 0
        WCTL  MBOX_DATA, R3
        JMP   go_pull3

pb_quant:
        LDI   R3, 0x78
        AND   R3, R0
        BNZ   q_10
        MOV   R2, R1
        RCTL  R1, UIO_DIR       ; R1 = T (34..76)
        LDI   R3, 10
        WCTL  CRC_CFG, R3
        LDI   R3, page(uart_solve, 2)
        WCTL  PM_PAGE, R3
        LDI   R3, at(uart_solve.div128_round)
        WCTL  RUN, R3

; Entry from div128_round: R0 = q (0..9), R1 = T, R2 = rem - T
q_dn:   OR    R0, R0
        BZ    go_kn3
        WCTL  LINE_CFG, R0      ; q (1..9)
        ADD   R2, R1            ; rem (0..T-1)
        SHF   R1, RIGHT         ; th1 = T >> 1
        MOV   R0, R2
        SHF   R0, RIGHT
        MOV   R3, R1
        SHF   R3, RIGHT
        SUB   R0, R3            ; hd = (rem >> 1) - (th1 >> 1)
        WCTL  PM_ADDR, R0
        SUB   R2, R1            ; signed diff = rem - th1
        LDI   R1, 0x3F
        WCTL  CRC_CFG, R1
        RCTL  R1, CRC_POLY
        RCTL  R1, CRC_POLY      ; poly[1] = T >> 2 (tol)
        LDI   R3, 0x80
        AND   R3, R2
        BNZ   qd_neg
        RCTL  R0, LINE_CFG      ; q (1..9)
        LDI   R3, 0x04
        AND   R3, R0            ; q in 4..7? (R3 in {0,4}: bits 7 and 0 are 0!)
        BZ    qd_pos
        RCTL  R1, CRC_POLY      ; poly[2] = (T >> 1) if k==1 else (T >> 2)
qd_pos: SUB   R1, R2
        JMP   qd_chk
qd_neg: ADD   R1, R2            ; tol - |diff|
qd_chk: LDI   R2, 0x80
        AND   R1, R2
        LDI   R1, 1
        BZ    pb_step
        MOV   R1, R3

pb_step:
        RCTL  R0, LINE_CFG
        RCTL  R3, UIO_OD
        MOV   R2, R3
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        ADD   R0, R2
        MOV   R2, R0
        LDI   R3, 10
        SUB   R2, R3
        LDI   R3, 0x80
        AND   R3, R2
        BNZ   ps_in
ps_gap: OR    R2, R2
        BNZ   q_10
        LDI   R0, 0x80
        AND   R0, R1
        BNZ   go_kn3
q_10:   RCTL  R3, MBOX_DATA
        LDI   R0, 1
        AND   R3, R0
        BZ    go_kn3
        LDI   R0, 0
        JMP   ps_uo

ps_in:  LDI   R3, 1
        AND   R3, R1
        BZ    go_kn3
        RCTL  R1, MBOX_DATA
        LDI   R2, 0xF8
        AND   R1, R2
        BNZ   ps_nhd
        RCTL  R3, PM_ADDR
        LDI   R2, 0x3F
        WCTL  CRC_CFG, R2
        RCTL  R1, CRC_POLY
        ADD   R1, R3
        WCTL  CRC_CFG, R2
        WCTL  CRC_POLY, R1
ps_nhd: SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R0, LEFT
        RCTL  R1, LINE_CFG
        LDI   R2, at(uart_solve.q_tab0)
        ADD   R2, R1
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        OR    R0, R1
ps_uo:  RCTL  R3, UIO_OD
        LDI   R2, 0x0F
        AND   R3, R2
        OR    R3, R0
        WCTL  UIO_OD, R3

ps_inc: RCTL  R3, MBOX_DATA
        LDI   R1, 1
        ADD   R3, R1
        WCTL  MBOX_DATA, R3
        LDI   R2, V_MK
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        SUB   R0, R3
        BNZ   go_pull3

record_k:
        RCTL  R2, UIO_OD
        LDI   R0, 0x0F
        AND   R2, R0
        BZ    go_kn3
        RCTL  R1, PIN_UO_MASK
        LDI   R3, 1
        OR    R1, R3
        WCTL  PIN_UO_MASK, R1
        SUB   R2, R0
        BNZ   go_kn3
        LDI   R2, V_SH
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        OR    R2, R2
        BZ    go_kn3
        WCTL  LINE_CFG, R2
        LDI   R2, V_MK
        WCTL  PM_ADDR, R2
        RCTL  R3, PM_DATA_HI
        RCTL  R3, PM_DATA_LO    ; k
        LDI   R2, at(uart_solve.k_tab0)
        ADD   R3, R2
        WCTL  PM_ADDR, R3
        RCTL  R2, PM_DATA_HI
        AND   R2, R1
        LDI   R2, 0x10
        BZ    rk_uf
        LDI   R2, 0x11
rk_uf:  LDI   R3, V_FLAGS
        WCTL  PM_ADDR, R3
        RCTL  R0, PM_DATA_HI
        ADD   R0, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0    ; PM_ADDR -> V_BEST
        LDI   R3, 0x3F
        WCTL  CRC_CFG, R3
        RCTL  R1, CRC_POLY      ; sum_hd
        RCTL  R0, UIO_DIR       ; T
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        LDI   R3, 16
        SUB   R0, R3
        ADD   R0, R1
        RCTL  R2, LINE_CFG      ; sh_s
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R2

go_kn3: LDI   R1, at(handoff.k_next)
        JMP   go_h3

st_em2: RCTL  R0, LINE_CFG
        LDI   R1, 0x40
        AND   R0, R1
        BNZ   st_nf
st_ws:  LDI   R1, at(uart_stream.st_wsr)
        JMP   st_cp
st_wsr: OR    R2, R2
        BZ    st_ws
st_nf:  LDI   R0, 0
        WCTL  UIO_DIR, R0
        LDI   R0, 9
        WCTL  UIO_OD, R0
        LDI   R2, V_BEST
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        MOV   R2, R0
        SHF   R2, RIGHT
        ADD   R2, R0
        WCTL  MBOX_DATA, R2
st_elp: LDI   R1, at(uart_stream.st_er)
st_cp:  LDI   R0, page(uart_stream, 2)
        LDI   R2, at(uart_scan.call_pull)
        JMP   go_p1
st_er:  LDI   R3, 0x78
        AND   R3, R0
        BZ    st_nc
        LDI   R0, 7
        LDI   R1, 0x7F
        JMP   st_sv
st_nc:  OR    R2, R2
        BZ    st_elp
st_sv:  OR    R2, R2
        BZ    st_ld
        LDI   R3, 0x40
        OR    R0, R3
st_ld:  WCTL  LINE_CFG, R0
        RCTL  R3, UIO_OD
        RCTL  R2, MBOX_DATA

st_blp: SUB   R1, R2
        LDI   R0, 0x80
        AND   R0, R1
        BZ    st_sub
        RCTL  R0, LINE_CFG
        LDI   R2, 7
        AND   R2, R0
        BZ    st_bdn
        LDI   R2, 1
        SUB   R0, R2
        WCTL  LINE_CFG, R0
        LDI   R0, 0x80
        XOR   R1, R0
st_sub: MOV   R2, R3
        LDI   R0, 0x0F
        AND   R2, R0
        LDI   R0, 1
        SUB   R2, R0
        BZ    st_stp
        SUB   R3, R0
        RCTL  R0, UIO_DIR
        SHF   R0, RIGHT
        LDI   R2, 0x80
        AND   R2, R3
        OR    R0, R2
        WCTL  UIO_DIR, R0
        LDI   R2, V_BEST
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        JMP   st_blp
st_stp: LDI   R2, 0x80
        AND   R2, R3
        BZ    go_frame3
        RCTL  R0, UIO_DIR
        LDI   R3, 0x41
        LDI   R1, at(handoff.emit_byte)
        JMP   go_h3

st_bdn: SUB   R2, R1
        WCTL  MBOX_DATA, R2
        LDI   R0, 0x80
        XOR   R3, R0
        WCTL  UIO_OD, R3
        JMP   st_elp

go_pull3:
        LDI   R2, at(uart_scan.pull_edge)
go_p1:  LDI   R3, page(uart_scan, 2)
        WCTL  PM_PAGE, R3
        WCTL  RUN, R2

go_frame3:
        LDI   R1, at(handoff.abort_frame)
go_h3:  LDI   R2, page(handoff, 2)
        WCTL  PM_PAGE, R2
        WCTL  RUN, R1
