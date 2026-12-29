; uart_solve.asm -- Engine 0 page 2 (also data_page = 2; words 226..255 = RAM):
; Radix-128 pmin scan, pre-shift sh_chk (R1 = k passed in), shared div128_round,
; kl_tx (preserving R1 = k), and 1-based k_tab0 / q_tab0 tables.

scan_start:
        LDI   R0, 0
        LDI   R2, V_SH
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0    ; PM_ADDR -> V_PMIN!
scan_again:
        LDI   R0, 0x7F
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R0, page(uart_solve, 2)
        LDI   R1, at(uart_solve.sc_ret)
        LDI   R2, at(handoff.call_rew)
        JMP   go_p0_2

sc_ret: LDI   R3, V_NCLEAN
        WCTL  PM_ADDR, R3
        RCTL  R3, PM_DATA_HI
        OR    R2, R2
        BZ    sc_done
        LDI   R2, 1
        SUB   R3, R2
        BZ    go_pull2
        SUB   R3, R2
        AND   R2, R3
        BNZ   go_pull2
        LDI   R2, 0x7F
        SUB   R2, R0
        BNZ   sc_cmp
        LDI   R2, V_SH
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        LDI   R1, 3
        ADD   R0, R1
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0    ; PM_ADDR -> V_PMIN!
        JMP   scan_again
sc_cmp: LDI   R2, V_PMIN
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        RCTL  R3, PM_DATA_LO
        SUB   R2, R0
        BNZ   sc_mchk
        MOV   R2, R3
        SUB   R2, R1
sc_mchk:
        LDI   R3, 0x80
        AND   R2, R3
        BNZ   sc_nxt
sc_stmin:
        LDI   R2, V_PMIN
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R1
sc_nxt: LDI   R2, V_NCLEAN
        WCTL  PM_ADDR, R2
        RCTL  R3, PM_DATA_HI
        LDI   R1, MAX_CLEAN
        SUB   R1, R3
        BNZ   go_pull2

sc_done:
        MOV   R1, R3
        LDI   R0, 0xFC
        AND   R0, R1
        BNZ   k_init
        LDI   R2, at(handoff.abort_unsure)
        JMP   go_p0_2

k_init:
        LDI   R3, 1
        SUB   R1, R3
        LDI   R2, V_MK
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R1    ; m_pulses
        LDI   R1, 6
        WCTL  PM_DATA_LO, R1    ; k = 6, PM_ADDR -> V_FLAGS!
        LDI   R0, 0
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        WCTL  PIN_UO_MASK, R0

; Entry from k_init or handoff.k_next: R1 = k (6..1)!
k_loop:
        RCTL  R2, PIN_UO_MASK
        SHF   R2, LEFT
        WCTL  PIN_UO_MASK, R2
        LDI   R0, at(uart_solve.k_tab0)
        ADD   R1, R0
        WCTL  PM_ADDR, R1
        RCTL  R2, PM_DATA_HI
        RCTL  R2, PM_DATA_LO    ; thr = 19 * k
        WCTL  LINE_CFG, R2

sh_chk: LDI   R2, V_PMIN
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        SHF   R1, RIGHT
        LDI   R2, 1
        AND   R2, R0
        BZ    sr_n
        LDI   R2, 0x40
        OR    R1, R2
sr_n:   SHF   R0, RIGHT
        LDI   R2, 0x7E
        AND   R2, R0
        BNZ   sr_w
        MOV   R3, R1
        SHF   R3, RIGHT
        OR    R0, R0
        BZ    sh_c0
        LDI   R2, 0x40
        OR    R3, R2
sh_c0:  RCTL  R2, LINE_CFG      ; thr
        SUB   R3, R2
        LDI   R2, 0x80
        AND   R3, R2
        BNZ   sh_ok
sr_w:   LDI   R2, V_SH
        WCTL  PM_ADDR, R2
        RCTL  R3, PM_DATA_HI
        LDI   R2, 1
        ADD   R3, R2
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3    ; PM_ADDR -> V_PMIN!
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R1
        JMP   sh_chk

sh_ok:  LDI   R2, V_PMIN
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R2, PM_DATA_LO    ; PM_ADDR -> V_MK!
        RCTL  R1, PM_DATA_HI
        RCTL  R1, PM_DATA_LO    ; R1 = k
        LDI   R3, 80
        WCTL  CRC_CFG, R3

div128_round:
        MOV   R3, R1
        WCTL  PM_ADDR, R0
        LDI   R0, 1
        ADD   R3, R0
        SHF   R3, RIGHT
        RCTL  R0, PM_ADDR
        ADD   R2, R3
        LDI   R3, 0x80
        AND   R3, R2
        BZ    dv_go
        XOR   R2, R3
        LDI   R3, 1
        ADD   R0, R3
dv_go:  RCTL  R3, CRC_CFG
        WCTL  LINE_CFG, R3
dv_lp:  RCTL  R3, LINE_CFG
        OR    R3, R3
        BZ    dv_q10
        SUB   R2, R1
        LDI   R3, 0x80
        AND   R3, R2
        BZ    dv_inc
        OR    R0, R0
        BZ    dv_end
        XOR   R2, R3
        LDI   R3, 1
        SUB   R0, R3
dv_inc: RCTL  R3, LINE_CFG
        WCTL  PM_ADDR, R0
        LDI   R0, 1
        SUB   R3, R0
        WCTL  LINE_CFG, R3
        RCTL  R0, PM_ADDR
        JMP   dv_lp
dv_end: RCTL  R0, CRC_CFG
        RCTL  R3, LINE_CFG
        SUB   R0, R3            ; R0 = q
        RCTL  R3, CRC_CFG
        WCTL  PM_ADDR, R2
        LDI   R2, 80
        SUB   R3, R2
        RCTL  R2, PM_ADDR
        BNZ   dv_qdn

; Preserves R1 = k (1..6) on jump to handoff.kl_ini!
kl_tx:  LDI   R3, V_SH
        WCTL  PM_ADDR, R3
        RCTL  R2, PM_DATA_HI    ; R2 = sh_s
        LDI   R3, 50
        OR    R2, R2
        BZ    kl_tm
        LDI   R3, 11
        SUB   R2, R3
        LDI   R3, 0x80
        AND   R2, R3
        BZ    go_kn2
        LDI   R3, 34
kl_tm:  MOV   R2, R0
        SUB   R2, R3
        LDI   R3, 0x80
        AND   R2, R3
        BNZ   go_kn2
        LDI   R2, at(handoff.kl_ini)
        JMP   go_p0_2
go_kn2: LDI   R2, at(handoff.k_next)
go_p0_2:
        LDI   R3, page(handoff, 2)
        WCTL  PM_PAGE, R3
        WCTL  RUN, R2

dv_q10: LDI   R3, at(uart_stream.q_10)
        JMP   go_p3_2
dv_qdn: LDI   R3, at(uart_stream.q_dn)
go_p3_2:
        LDI   R2, page(uart_stream, 2)
        WCTL  PM_PAGE, R2
        RCTL  R2, PM_ADDR
        WCTL  RUN, R3
go_pull2:
        LDI   R2, at(uart_scan.pull_edge)
        LDI   R3, page(uart_scan, 2)
        WCTL  PM_PAGE, R3
k_tab0: WCTL  RUN, R2
        .word 0x0613
        .word 0x0426
        .word 0x0839
        .word 0x004C
        .word 0x005F
q_tab0: .word 0x0172
        .word 0x0700
        .word 0x0E00
        .word 0x0D00
        .word 0x0E00
        .word 0x0B00
        .word 0x0C00
        .word 0x0F00
        .word 0x0E00
        .word 0x0D00
