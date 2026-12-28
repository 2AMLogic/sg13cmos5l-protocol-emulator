; dp_ap.asm -- SWD target page 1: ADIv5 DP / MEM-AP decode and DR 0037 SRAM read.
;
; Decodes validated 8-bit requests against DP and MEM-AP (APSEL=0, APBANKSEL=0)
; using precomputed TAR metadata from commit.cm_tar, prepares RESP_W0..1 or
; WRITE_KIND, and dispatches to wire_io (page 2).

decode:
        LDI   R0, at(commit.v_req_byte)
        WCTL  PM_ADDR, R0
        RCTL  R0, PM_DATA_HI
        MOV   R1, R0
        LDI   R2, 0x02
        AND   R1, R2           ; APnDP (bit 1)
        BNZ   is_ap

; =========================================================================
; DP requests (APnDP == 0)
; =========================================================================
        MOV   R1, R0
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        LDI   R2, 0x03
        AND   R1, R2           ; R1 = reg (0..3)
        MOV   R2, R0
        LDI   R3, 0x04
        AND   R2, R3
        BNZ   dp_read

        OR    R1, R1
        BZ    dp_w_abort
        LDI   R2, 1
        SUB   R1, R2
        BZ    dp_w_ctrl
        SUB   R1, R2
        BZ    dp_w_select
        JMP   fault_set_stk

dp_w_abort:
        LDI   R0, 1
        JMP   arm_write
dp_w_ctrl:
        LDI   R0, 2
        JMP   arm_write
dp_w_select:
        LDI   R0, 3
arm_write:
        LDI   R2, at(commit.v_write_kind)
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R0, page(wire_io, 3)
        WCTL  PM_PAGE, R0
        LDI   R0, at(wire_io.send_ok_write)
        WCTL  RUN, R0

dp_read:
        OR    R1, R1
        BZ    dp_r_dpidr
        LDI   R2, 1
        SUB   R1, R2
        BZ    dp_r_ctrl
        SUB   R1, R2
        BZ    dp_r_rdbuff_ok
        LDI   R2, at(commit.v_err_flags)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        OR    R0, R0
        BNZ   go_fault
dp_r_rdbuff_ok:
        LDI   R3, at(commit.v_rdbuff_w0)
        LDI   R1, 1
        JMP   copy_to_resp_r1

dp_r_dpidr:
        LDI   R3, at(commit.v_dpidr_w0)
        LDI   R1, 1
        JMP   copy_to_resp_r1

dp_r_ctrl:
        LDI   R2, at(commit.v_err_flags)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        MOV   R1, R0
        LDI   R2, 0x04
        AND   R1, R2
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT         ; 0x04 -> 0x20 (STICKYERR)
        LDI   R2, 0x08
        AND   R0, R2
        SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R0, LEFT         ; 0x08 -> 0x80 (WDATAERR)
        OR    R0, R1
        LDI   R2, at(commit.v_resp_w0)
        WCTL  PM_ADDR, R2
        LDI   R1, 0x00
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R0
        LDI   R3, 0xF0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R1
        JMP   go_ok_read

; =========================================================================
; AP requests (APnDP == 1)
; =========================================================================
is_ap:
        LDI   R2, at(commit.v_err_flags)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        OR    R1, R1
        BNZ   go_fault
        LDI   R2, at(commit.v_select_ok)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        LDI   R2, 1
        SUB   R1, R2
        BNZ   fault_set_stk

        MOV   R1, R0
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        LDI   R2, 0x03
        AND   R1, R2
        MOV   R2, R0
        LDI   R3, 0x04
        AND   R2, R3
        BNZ   ap_read

        OR    R1, R1
        BZ    ap_w_csw
        LDI   R2, 1
        SUB   R1, R2
        BZ    ap_w_tar
        SUB   R1, R2
        BZ    fault_set_stk
        LDI   R3, 0            ; DRW write
        JMP   drw_check

ap_w_csw:
        LDI   R0, 4
        JMP   arm_write
ap_w_tar:
        LDI   R0, 5
        JMP   arm_write

ap_read:
        OR    R1, R1
        BZ    ap_r_csw
        LDI   R2, 1
        SUB   R1, R2
        BZ    ap_r_tar
        SUB   R1, R2
        BZ    fault_set_stk
        LDI   R3, 1            ; DRW read
        JMP   drw_check

ap_r_csw:
        LDI   R3, at(commit.v_csw_w0)
        JMP   posted_reg_read
ap_r_tar:
        LDI   R3, at(commit.v_tar_w0)
posted_reg_read:
        ; 1. Save source reg addr (R3) in BUF_RLO (8-bit R/W), copy old RDBUFF -> RESP
        WCTL  BUF_RLO, R3
        LDI   R0, at(commit.v_rdbuff_w0)
        WCTL  PM_ADDR, R0
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        RCTL  R3, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R2
        ; 2. Copy source reg -> RDBUFF
        RCTL  R3, BUF_RLO
        WCTL  PM_ADDR, R3
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        RCTL  R3, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        WCTL  BUF_WLO, R0
        LDI   R0, at(commit.v_rdbuff_w0)
        WCTL  PM_ADDR, R0
        RCTL  R0, BUF_WLO
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R2
        JMP   go_ok_read

drw_check:
        ; Precomputed v_tar_ok is 1 iff TAR is valid, word-aligned, in 0x2000_0000..0x2000_07FC
        LDI   R2, at(commit.v_tar_ok)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        OR    R0, R0
        BZ    fault_set_stk
        LDI   R2, at(commit.v_wait_pend)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        OR    R0, R0
        BZ    drw_ready
        LDI   R0, 0x00
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R0, page(wire_io, 3)
        WCTL  PM_PAGE, R0
        LDI   R0, at(wire_io.send_wait)
        WCTL  RUN, R0

drw_ready:
        OR    R3, R3
        BNZ   drw_do_read
        LDI   R0, 6            ; WRITE_KIND = 6 (DRW)
        JMP   arm_write

drw_do_read:
        ; Posted DRW read: copy old RDBUFF -> RESP (< 20 cycles) with R1=3 (post-fetch SRAM)
        LDI   R3, at(commit.v_rdbuff_w0) ; POSTED_RDBUFF_SRC
        LDI   R1, 3
        JMP   copy_to_resp_r1

; Called by wire_io after Rise 46 (return turnaround) of a posted DRW read
finish_drw_fetch:
        LDI   R2, at(commit.v_tar_bma)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        RCTL  R3, PM_DATA_HI
        WCTL  PM_ADDR, R1
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        OR    R3, R3
        BZ    rd_bm_lo
        MOV   R0, R1
rd_bm_lo:
        AND   R0, R2
        BZ    drw_unwritten

        LDI   R2, at(commit.v_tar_bhi)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        WCTL  BUF_RHI, R1
        WCTL  BUF_RLO, R0
        WAIT  3
        RCTL  R1, BUF_HI
        RCTL  R0, BUF_LO
        LDI   R2, at(commit.v_rdbuff_w0)
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R0
        WAIT  3
        RCTL  R1, BUF_HI
        RCTL  R0, BUF_LO
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R0
        JMP   fetch_done

drw_unwritten:
        LDI   R2, at(commit.v_rdbuff_w0)
        WCTL  PM_ADDR, R2
        LDI   R0, 0x00
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
fetch_done:
        LDI   R0, page(conn, 3)
        WCTL  PM_PAGE, R0
        LDI   R0, at(conn.active)
        WCTL  RUN, R0

copy_to_resp_r1:
        WCTL  BUF_RLO, R1      ; save read mode (1 or 3) across PM_DATA reads
        WCTL  PM_ADDR, R3
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        RCTL  R3, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        WCTL  BUF_WLO, R0
        LDI   R0, at(commit.v_resp_w0)
        WCTL  PM_ADDR, R0
        RCTL  R0, BUF_WLO
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R2
        RCTL  R1, BUF_RLO
        JMP   go_ok_read_r1

go_ok_read:
        LDI   R1, 1
go_ok_read_r1:
        LDI   R0, page(wire_io, 3)
        WCTL  PM_PAGE, R0
        LDI   R0, at(wire_io.send_ok_read_r1)
        WCTL  RUN, R0

fault_set_stk:
        LDI   R2, at(commit.v_err_flags)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        LDI   R1, 0x04
        OR    R0, R1
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
go_fault:
        LDI   R0, page(wire_io, 3)
        WCTL  PM_PAGE, R0
        LDI   R0, at(wire_io.send_fault)
        WCTL  RUN, R0
