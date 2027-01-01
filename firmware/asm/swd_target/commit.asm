; commit.asm -- SWD target page 3: TAR/DRW write commit + DP/MEM-AP state.
;
; Code occupies the lower part of page 3; DP/MEM-AP registers and the 32-word
; (512-bit, 16 bits/word) RAM validity bitmap sit immediately after `HALT`
; and are never executed.

apply:
        LDI   R2, at(commit.v_wpar_bad)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        OR    R0, R0
        BNZ   wr_bad_parity

        LDI   R2, at(commit.v_write_kind)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        LDI   R2, 5
        SUB   R0, R2
        BZ    cm_tar
        LDI   R2, 1
        SUB   R0, R2
        BZ    cm_drw
        ; WRITE_KIND in 1..4 (ABORT, CTRL/STAT, SELECT, CSW) -> conn.apply_dp
        LDI   R0, page(conn, 3)
        WCTL  PM_PAGE, R0
        LDI   R0, at(conn.apply_dp)
        WCTL  RUN, R0

wr_bad_parity:
        LDI   R2, at(commit.v_err_flags)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        LDI   R1, 0x08         ; WDATAERR
        OR    R0, R1
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        JMP   back_active

cm_tar:
        LDI   R2, at(commit.v_wdata_w0)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI   ; tar1
        RCTL  R0, PM_DATA_LO   ; tar0
        RCTL  R3, PM_DATA_HI   ; tar3
        RCTL  R2, PM_DATA_LO   ; tar2
        LDI   R0, at(commit.v_tar_w1)
        WCTL  PM_ADDR, R0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R2
        LDI   R0, at(commit.v_wdata_w0)
        WCTL  PM_ADDR, R0
        RCTL  R1, PM_DATA_HI   ; tar1
        RCTL  R0, PM_DATA_LO   ; tar0
        LDI   R2, at(commit.v_tar_w0)
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R0

        ; Validate TAR: word-aligned, tar1 < 8, tar2 == 0, tar3 == 0x20
        LDI   R2, 0x03
        AND   R2, R0
        BNZ   tar_invalid
        LDI   R2, 0xF8
        AND   R2, R1
        BNZ   tar_invalid
        LDI   R2, at(commit.v_tar_w1)
        WCTL  PM_ADDR, R2
        RCTL  R3, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        OR    R2, R2
        BNZ   tar_invalid
        LDI   R2, 0x20
        SUB   R3, R2
        BNZ   tar_invalid

        ; Set v_tar_ok = 1 and v_wait_pend = (tar1 >> 2) & 1
        LDI   R2, at(commit.v_tar_ok)
        WCTL  PM_ADDR, R2
        LDI   R3, 1
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3
        MOV   R2, R1
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        LDI   R3, 0x01
        AND   R2, R3
        LDI   R3, at(commit.v_wait_pend)
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_HI, R2
        WCTL  PM_DATA_LO, R2

        ; Precompute v_tar_bhi:blo = TAR[10:2] << 1
        MOV   R2, R0
        SHF   R2, RIGHT
        MOV   R3, R1
        LDI   R0, 0x01
        AND   R3, R0
        BZ    tar_no_b7
        LDI   R3, 0x80
        OR    R2, R3
tar_no_b7:
        MOV   R3, R1
        SHF   R3, RIGHT
        LDI   R0, at(commit.v_tar_bhi)
        WCTL  PM_ADDR, R0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R2

        ; Precompute 32-word (16-bit/word) bitmap pointer:
        ;   bma = v_ram_bmap + ((tar1 << 2) | (tar0 >> 6))
        ;   bms = tar0 & 0x20 (0 = LO byte, 0x20 = HI byte)
        ;   bmm = 1 << ((tar0 >> 2) & 7)
        LDI   R0, at(commit.v_tar_w0)
        WCTL  PM_ADDR, R0
        RCTL  R1, PM_DATA_HI   ; tar1 (0..7)
        RCTL  R0, PM_DATA_LO   ; tar0
        MOV   R2, R0
        LDI   R3, 0x20
        AND   R2, R3
        LDI   R3, at(commit.v_tar_bms)
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_HI, R2
        WCTL  PM_DATA_LO, R2

        SHF   R1, LEFT
        SHF   R1, LEFT
        MOV   R2, R0
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        OR    R1, R2
        LDI   R2, at(commit.v_ram_bmap)
        ADD   R1, R2           ; R1 = bitmap word address
        LDI   R3, 0x01
        MOV   R2, R0
        LDI   R0, 0x04
        AND   R0, R2
        BZ    bm_s1
        SHF   R3, LEFT
bm_s1:
        LDI   R0, 0x08
        AND   R0, R2
        BZ    bm_s2
        SHF   R3, LEFT
        SHF   R3, LEFT
bm_s2:
        LDI   R0, 0x10
        AND   R0, R2
        BZ    bm_s3
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
bm_s3:
        LDI   R0, at(commit.v_tar_bma)
        WCTL  PM_ADDR, R0
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R3
        JMP   back_active

tar_invalid:
        LDI   R2, at(commit.v_tar_ok)
        WCTL  PM_ADDR, R2
        LDI   R0, 0x00
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R2, at(commit.v_wait_pend)
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        JMP   back_active

cm_drw:
        LDI   R2, at(commit.v_tar_bhi)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        WCTL  BUF_WHI, R1
        WCTL  BUF_WLO, R0
        LDI   R2, at(commit.v_wdata_w0)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        WCTL  BUF_HI, R1
        WCTL  BUF_LO, R0
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        WCTL  BUF_HI, R1
        WCTL  BUF_LO, R0

        ; Set valid bit in 32-word (16-bit/word) RAM_BMAP
        LDI   R2, at(commit.v_tar_bma)
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI   ; bitmap word addr
        RCTL  R3, PM_DATA_LO   ; bitmap bit mask
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI   ; HI byte
        RCTL  R0, PM_DATA_LO   ; LO byte
        ; Test v_tar_bms without clobbering R0/R1/R3 (reload R2 after)
        LDI   R2, at(commit.v_tar_bms)
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        OR    R2, R2
        BZ    wr_bm_lo
        OR    R1, R3
        JMP   wr_bm_store
wr_bm_lo:
        OR    R0, R3
wr_bm_store:
        LDI   R2, at(commit.v_tar_bma)
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R0

back_active:
        LDI   R0, page(conn, 3)
        WCTL  PM_PAGE, R0
        LDI   R0, at(conn.active)
        WCTL  RUN, R0
        HALT

; =========================================================================
; Data area (page 3, never executed)
; =========================================================================
v_swd_mode:   .word 0x0000
v_req_byte:   .word 0x0000
v_err_flags:  .word 0x0000
v_select_ok:  .word 0x0000
v_tar_ok:     .word 0x0000
v_wait_pend:  .word 0x0000
v_write_kind: .word 0x0000
v_wpar_bad:   .word 0x0000
v_scratch:    .word 0x0000
v_tar_bhi:    .word 0x0000   ; HI = buf_hi (0..3), LO = buf_lo (0..254)
v_tar_bma:    .word 0x0000   ; HI = bitmap addr,   LO = bitmap mask
v_tar_bms:    .word 0x0000   ; HI = 0x00 (LO byte) or 0x20 (HI byte)
v_dpidr_w0:   .word 0x0477   ; 0x4BA00477
v_dpidr_w1:   .word 0x4BA0
v_csw_w0:     .word 0x0002   ; 0x00000002
v_csw_w1:     .word 0x0000
v_tar_w0:     .word 0x0000
v_tar_w1:     .word 0x0000
v_rdbuff_w0:  .word 0xC3C3   ; 0xA5A5C3C3 posted_initial
v_rdbuff_w1:  .word 0xA5A5
v_resp_w0:    .word 0x0000
v_resp_w1:    .word 0x0000
v_wdata_w0:   .word 0x0000
v_wdata_w1:   .word 0x0000

; 32 words = 512-bit RAM validity bitmap (16 bits per word)
v_ram_bmap:
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
        .word 0x0000
