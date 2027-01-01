; uart_scan.asm -- Engine 0 page 1 (data_page = 2): shared call_pull + pull_edge
; clean reader, 24-bit CYC epoch unwrapper, 3-byte V_PREV subtractor, and
; CRC_BIT 24-bit >> sh_s scaler outputting Radix-128 (R0=hi7, R1=lo7 < 128).
; Preserves CRC_POLY[0..3], UIO_DIR, UIO_OD, MBOX_DATA, and PIN_UO_MASK!

call_pull:
        LDI   R2, V_RET
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R1

pull_edge:
        LDI   R3, 0x3F
        WCTL  CRC_CFG, R3
        RCTL  R2, CYC_LO
        RCTL  R1, CYC_HI        ; R1 = shi_live (latched BEFORE wptr check!)
        WCTL  CRC_STATE, R2
        WCTL  CRC_STATE, R1
        WAIT  6
        RCTL  R0, BUF_WLO
        RCTL  R3, BUF_WHI
        LDI   R2, 0xFE
        AND   R0, R2
        RCTL  R2, BUF_RLO
        XOR   R0, R2
        RCTL  R2, BUF_RHI
; The 512-edge ring has four pages of 128 edges each. The reader can
; follow the writer through any page, including 3 and the wrap to 0.
; Stop when the writer is three pages ahead (257..511 edges pending).
; During the initial handoff the unread prefix still starts at zero.
        SUB   R3, R2            ; write page - read page
        OR    R0, R3
        BZ    pe_live
pe_chk: LDI   R2, 3
        AND   R3, R2            ; modulo 4, valid across BUF_W wrap
        SUB   R3, R2
        BZ    go_lap1

pe_rd:  WAIT  15
        RCTL  R0, BUF_HI
        RCTL  R1, BUF_LO        ; R1 = shi (moves rptr; >= 4 cyc before next BUF_HI!)
        LDI   R3, 0x3F
        WCTL  CRC_CFG, R3
        WCTL  CRC_STATE, R0
        WCTL  CRC_STATE, R1
        RCTL  R2, BUF_HI
        RCTL  R3, BUF_LO
        WCTL  CRC_STATE, R2
        WCTL  CRC_STATE, R3
        LDI   R0, at(uart_scan.pe_settle)
        JMP   unwrap_rec

pl_aft: LDI   R2, V_WMASK
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        OR    R2, R2
        BZ    pe_ret
        LDI   R3, 0x06
        JMP   gs_cfg

pe_settle:
        RCTL  R0, BUF_WLO
        RCTL  R1, BUF_WHI
        LDI   R2, 0xFE
        AND   R0, R2
        RCTL  R2, BUF_RLO
        RCTL  R3, BUF_RHI
        XOR   R0, R2
        XOR   R1, R3
        OR    R0, R1
        BZ    pe_keep

pe_peek:
        WAIT  2
        RCTL  R0, BUF_HI        ; R0 = slo1
        RCTL  R1, CRC_STATE     ; R1 = slo0 (crc_ptr == 0 from ut_dn -> 1!)
        LDI   R3, at(handoff.glitch_rare)
        JMP   go_h1

pe_rew: RCTL  R1, BUF_RLO
        LDI   R2, 0xFE
        AND   R1, R2
        WCTL  BUF_RLO, R1
pe_keep:
        LDI   R3, 0x3F
        WCTL  CRC_CFG, R3
        RCTL  R0, CRC_STATE
        RCTL  R0, CRC_STATE
        RCTL  R0, CRC_STATE
        RCTL  R1, CRC_STATE     ; crc_ptr == 0
        LDI   R2, 0xF0
        AND   R1, R2
        BZ    pull_edge
        LDI   R2, V_WMASK
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        OR    R2, R2
        BNZ   pe_lck
        SUB   R2, R1
        AND   R2, R1
        AND   R0, R2
        BNZ   go_frame1
        WCTL  PM_DATA_HI, R2
        WCTL  PM_DATA_LO, R2
pe_lck: AND   R1, R2
        BZ    pull_edge
        LDI   R2, V_NCLEAN
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        LDI   R3, 1
        ADD   R0, R3
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0

go_sub_prev:
        LDI   R3, 0x07
gs_cfg: WCTL  LINE_CFG, R3
        LDI   R2, V_CUR
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R2, PM_DATA_LO    ; PM_ADDR -> V_PREV!
        RCTL  R2, CRC_STATE
        RCTL  R2, CRC_STATE
        WCTL  CRC_STATE, R0
        RCTL  R2, CRC_STATE     ; crc_ptr == 0
sp_lp:  RCTL  R0, CRC_STATE
        RCTL  R1, PM_DATA_HI
        RCTL  R3, LINE_CFG
        LDI   R2, 1
        AND   R2, R3
        BZ    sp_nu
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        JMP   sp_su
sp_nu:  RCTL  R2, PM_DATA_LO
sp_su:  MOV   R2, R0
        SUB   R2, R1
        XOR   R0, R1
        LDI   R3, 0x80
        AND   R0, R3
        BNZ   sp_df
        AND   R3, R2
        JMP   sp_bw
sp_df:  AND   R3, R1
sp_bw:  RCTL  R0, LINE_CFG
        LDI   R1, 0x40
        AND   R1, R0
        BZ    sp_nb
        XOR   R0, R1
        OR    R2, R2
        BNZ   sp_dc
        LDI   R3, 0x80
sp_dc:  LDI   R1, 1
        SUB   R2, R1
sp_nb:  SHF   R3, RIGHT
        LDI   R1, 2
        SUB   R0, R1
        OR    R0, R3
        WCTL  LINE_CFG, R0
        RCTL  R3, CRC_STATE
        RCTL  R3, CRC_STATE
        RCTL  R3, CRC_STATE
        WCTL  CRC_STATE, R2
        LDI   R1, 6
        AND   R1, R0
        BNZ   sp_lp
        RCTL  R2, PM_DATA_HI    ; V_SH -> sh_s
        LDI   R3, 0x37          ; 24-bit reflected mask (ignores CRC_STATE[3]!)
s24_lp: WCTL  CRC_CFG, R3
        OR    R2, R2
        BZ    s24_dn
        RCTL  R0, CRC_STATE
        WCTL  CRC_BIT, R0
        LDI   R1, 1
        SUB   R2, R1
        JMP   s24_lp
s24_dn: RCTL  R1, CRC_STATE
        RCTL  R0, CRC_STATE
        RCTL  R2, CRC_STATE
        LDI   R3, 0xC0
        AND   R3, R0
        OR    R2, R3
        BNZ   s24_cl
        SHF   R0, LEFT
        LDI   R2, 0x80
        AND   R2, R1
        BZ    s24_nz
        XOR   R1, R2
        LDI   R2, 1
        OR    R0, R2
        JMP   s24_rt
s24_cl: LDI   R0, 0x7F
        LDI   R1, 0x7F
s24_nz: MOV   R2, R0
        OR    R2, R1
        BNZ   s24_rt
        LDI   R1, 1
s24_rt: RCTL  R2, LINE_CFG
        LDI   R3, 1
        AND   R2, R3
pe_ret: LDI   R3, V_RET
        WCTL  PM_ADDR, R3
        RCTL  R3, PM_DATA_HI
        WCTL  PM_PAGE, R3
        RCTL  R3, PM_DATA_LO
        WCTL  RUN, R3

unwrap_rec:
        WCTL  CRC_CFG, R0
        LDI   R2, V_META_CNT
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        LDI   R2, V_RAW_IDX
        WCTL  PM_ADDR, R2
        RCTL  R3, PM_DATA_HI
        SUB   R0, R3
        BZ    ut_seq_go
        LDI   R0, 1
        ADD   R0, R3
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        MOV   R2, R3
        SHF   R2, RIGHT
        LDI   R0, META_BASE
        ADD   R2, R0
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        LDI   R2, 1
        AND   R3, R2
        BZ    uw_got
        RCTL  R0, PM_DATA_LO
uw_got: XOR   R0, R2            ; R2 is still 1 on both paths
        AND   R2, R0
        SHF   R0, RIGHT
        LDI   R3, 0x80
        AND   R3, R1
        BZ    uw_nb
        SUB   R0, R2
uw_nb:  LDI   R2, V_CUR
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        SUB   R0, R2
        LDI   R3, 0x7F
        AND   R0, R3
        ADD   R0, R2
        JMP   ut_dn
pe_live:
        LDI   R0, at(uart_scan.pl_aft)
ut_seq: WCTL  CRC_CFG, R0
ut_seq_go:
        LDI   R2, V_CUR
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        WCTL  PM_ADDR, R0
        MOV   R0, R1
        SUB   R0, R2
        XOR   R2, R1
        LDI   R3, 0x80
        AND   R2, R3
        BZ    ut_sb
        MOV   R0, R1
        XOR   R0, R3
ut_sb:  AND   R3, R0
        RCTL  R0, PM_ADDR
        BZ    ut_dn
        LDI   R2, 1
        ADD   R0, R2
ut_dn:  LDI   R2, V_CUR
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R1
        RCTL  R2, CRC_CFG
        LDI   R0, 0x3F
        WCTL  CRC_CFG, R0
        WCTL  RUN, R2

go_lap1:
        LDI   R3, at(handoff.abort_lap)
        JMP   go_h1
go_frame1:
        LDI   R3, at(handoff.abort_frame)
go_h1:  LDI   R2, page(handoff, 2)
        WCTL  PM_PAGE, R2
        WCTL  RUN, R3
