; conn.asm -- SWD target page 0: connection state machine and request receiver.
;
; Implements an ARM ADIv5 SW-DP + MEM-AP target on DR 0030's bus row:
;   SWDIO = W2 = uio[6] (0x40), push-pull during target response phases only;
;   SWCLK = W3 = uio[7] (0x80), always an input (host-generated clock).
; UIO_OD is never written (remains 0x00). UIO_DIR is 0x00 whenever the target
; listens or is in turnaround/protocol-error state, and 0x40 only while driving
; ACK or read-response bits on SWDIO.

start:
        LDI   R0, 0x00
        OUT   UIO_OUT, R0
        WCTL  UIO_DIR, R0
        WCTL  BUF_CFG, R0      ; Engine 0 owns read and write ports of DR 0037 buffer
        LDI   R0, 3
        WCTL  PM_PAGE, R0      ; data page = 3 (commit), next RUN page = 0
        LDI   R3, 0x80         ; permanent SWCLK mask (uio[7])

; -------------------------------------------------------------------------
; Unified line-reset loop (`v_swd_mode`: 0=dormant, 1=post-switch, 2=error-wait)
; Entered at `drop_dormant` (clears mode=0, R1=0) or `r2_w0` (keeps mode, R1=run).
; -------------------------------------------------------------------------
drop_dormant:
        LDI   R0, at(commit.v_swd_mode)
        WCTL  PM_ADDR, R0
        LDI   R0, 0x00
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
reset1:
        LDI   R1, 0
r2_w0:
        IN    R2, UIO_IN
        AND   R2, R3
        BNZ   r2_w0
r2_w1:
        IN    R2, UIO_IN
        MOV   R0, R2
        AND   R2, R3
        BZ    r2_w1
        SHF   R0, LEFT         ; SWDIO (uio[6]) -> bit 7
        AND   R0, R3
        BZ    r_low
        LDI   R2, 50
        SUB   R2, R1
        BZ    r2_w0            ; saturate at 50
        LDI   R2, 1
        ADD   R1, R2
        JMP   r2_w0

r_low:
        LDI   R2, at(commit.v_swd_mode)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI   ; 0 = dormant, 1 = post-switch, 2 = active/error-wait
        LDI   R2, 50
        SUB   R2, R1
        BNZ   r_short
        OR    R0, R0
        BNZ   r2_after50       ; mode 1 or 2 with >= 50 highs -> idle or re-switch
        LDI   R0, 0x00         ; mode 0 with >= 50 highs -> must see 0xE79E switch!
        LDI   R1, 7
        JMP   sw_lo_w0
r_short:
        LDI   R2, 2
        SUB   R0, R2
        BNZ   drop_dormant     ; mode 0 or mode 1 (< 50 second reset) -> dormant!
        LDI   R1, 0            ; mode 2 (error wait) -> keep waiting for 50 highs
        JMP   r2_w0

; -------------------------------------------------------------------------
; Shared 0xE79E switch verifier
; -------------------------------------------------------------------------
sw_lo_w0:
        IN    R2, UIO_IN
        AND   R2, R3
        BNZ   sw_lo_w0
sw_lo_w1:
        IN    R2, UIO_IN
        AND   R2, R3
        BZ    sw_lo_w1
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3
        SHF   R0, RIGHT
        OR    R0, R2
        LDI   R2, 1
        SUB   R1, R2
        BNZ   sw_lo_w0
        LDI   R2, 0x9E
        XOR   R0, R2           ; 0x00 iff low byte == 0x9E
        WCTL  BUF_WLO, R0
        LDI   R0, 0x00
        LDI   R1, 8
sw_hi_w0:
        IN    R2, UIO_IN
        AND   R2, R3
        BNZ   sw_hi_w0
sw_hi_w1:
        IN    R2, UIO_IN
        AND   R2, R3
        BZ    sw_hi_w1
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3
        SHF   R0, RIGHT
        OR    R0, R2
        LDI   R2, 1
        SUB   R1, R2
        BNZ   sw_hi_w0
        LDI   R2, 0xE7
        XOR   R0, R2
        RCTL  R1, BUF_WLO
        OR    R0, R1
        BNZ   drop_dormant
        LDI   R2, at(commit.v_swd_mode)
        WCTL  PM_ADDR, R2
        LDI   R0, 0x01
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R1, 0
        JMP   r2_w0

; -------------------------------------------------------------------------
; Post-50-highs bit 1 check for mode 1 and mode 2
; -------------------------------------------------------------------------
r2_after50:
r2_b1_w0:
        IN    R2, UIO_IN
        AND   R2, R3
        BNZ   r2_b1_w0
r2_b1_w1:
        IN    R2, UIO_IN
        MOV   R0, R2
        AND   R2, R3
        BZ    r2_b1_w1
        SHF   R0, LEFT
        AND   R0, R3
        BZ    enter_active     ; 0, 0 -> >= 2 idle low clocks
        LDI   R0, 0x80         ; b0=0, b1=1 -> check remaining 14 bits of 0xE79E
        LDI   R1, 6
        JMP   sw_lo_w0

enter_active:
        LDI   R2, at(commit.v_swd_mode)
        WCTL  PM_ADDR, R2
        LDI   R0, 0x02
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        JMP   active

; -------------------------------------------------------------------------
; apply_dp: commit DP ABORT (1), CTRL/STAT (2), SELECT (3), or AP CSW (4)
; after write-data parity succeeded, then fall straight into active!
; -------------------------------------------------------------------------
apply_dp:
        LDI   R2, at(commit.v_write_kind)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        LDI   R2, 1
        SUB   R0, R2
        BZ    cm_abort
        SUB   R0, R2
        BZ    active           ; 2 = CTRL/STAT write accepted
        SUB   R0, R2
        BZ    cm_select
        ; 4 = CSW write
        LDI   R2, at(commit.v_wdata_w0)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        MOV   R2, R0
        LDI   R3, 0x07
        AND   R2, R3
        LDI   R3, 0x02
        SUB   R2, R3
        BNZ   csw_bad
        LDI   R2, at(commit.v_csw_w0)
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R0
        JMP   active
csw_bad:
        LDI   R2, at(commit.v_err_flags)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        LDI   R1, 0x04
        OR    R0, R1
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        JMP   active

cm_abort:
        LDI   R2, at(commit.v_wdata_w0)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        MOV   R1, R0
        LDI   R2, 0x01
        AND   R1, R2
        BZ    ab_flags
        LDI   R2, at(commit.v_wait_pend)
        WCTL  PM_ADDR, R2
        LDI   R1, 0x00
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
ab_flags:
        LDI   R2, 0x0C
        AND   R0, R2
        LDI   R2, 0xFF
        XOR   R0, R2
        LDI   R2, at(commit.v_err_flags)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        AND   R1, R0
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
        JMP   active

cm_select:
        LDI   R2, at(commit.v_wdata_w0)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        RCTL  R3, PM_DATA_HI
        LDI   R2, 0xF0
        AND   R0, R2
        OR    R0, R3
        LDI   R1, 1
        BZ    sel_store
        LDI   R1, 2
sel_store:
        LDI   R2, at(commit.v_select_ok)
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1

; -------------------------------------------------------------------------
; active: connected SWD idle / 8-bit request receiver
; -------------------------------------------------------------------------
active:
        LDI   R3, 0x80
act_w0:
        IN    R2, UIO_IN
        AND   R2, R3
        BNZ   act_w0
act_w1:
        IN    R2, UIO_IN
        MOV   R0, R2
        AND   R2, R3
        BZ    act_w1
        SHF   R0, LEFT
        AND   R0, R3
        BZ    act_w0           ; idle clock (SWDIO = 0)
        LDI   R0, 0x80
        LDI   R1, 0x17         ; high_run = 1, rem = 7
req_w0:
        IN    R2, UIO_IN
        AND   R2, R3
        BNZ   req_w0
req_w1:
        IN    R2, UIO_IN
        AND   R2, R3
        BZ    req_w1
        SHF   R0, RIGHT
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3
        BZ    req_b0
        OR    R0, R2
        LDI   R2, 0x10
        ADD   R1, R2
        JMP   req_step
req_b0:
        LDI   R2, 0x0F
        AND   R1, R2
req_step:
        LDI   R2, 0x01
        SUB   R1, R2
        LDI   R2, 0x0F
        AND   R2, R1
        BNZ   req_w0

        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT        ; R1 = trailing high_run (0..8)

        ; Framing: stop (bit 6) == 0, park (bit 7) == 1
        MOV   R2, R0
        LDI   R3, 0xC0
        AND   R2, R3
        LDI   R3, 0x80
        XOR   R2, R3
        BNZ   r2_w0

        ; Request even parity: b1 ^ b2 ^ b3 ^ b4 ^ b5 == 0
        MOV   R2, R0
        SHF   R2, RIGHT
        MOV   R3, R2
        SHF   R3, RIGHT
        XOR   R2, R3
        MOV   R3, R2
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        XOR   R2, R3
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        XOR   R2, R3
        LDI   R3, 0x01
        AND   R2, R3
        LDI   R3, 0x80
        BNZ   r2_w0            ; bad request parity -> silent ACK_NONE + wait reset

        LDI   R2, at(commit.v_req_byte)
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R0, page(dp_ap, 3)
        WCTL  PM_PAGE, R0
        LDI   R0, at(dp_ap.decode)
        WCTL  RUN, R0
