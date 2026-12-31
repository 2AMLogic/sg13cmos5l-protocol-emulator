; wire_io.asm -- SWD target page 2: unified turnaround + ACK driver, 33-bit
; read shift-out, and 33-bit write shift-in.
;
; Pin ownership (DR 0030 bus row):
;   SWDIO = uio[6] (0x40), SWCLK = uio[7] (0x80).
;   UIO_DIR is set to 0x40 ONLY on the host-to-target turnaround rising edge
;   (after setting OUT UIO_OUT first) and returned to 0x00 on the final
;   response rising edge, before the target-to-host return turnaround rise.

; R0[2:0] = 3-bit ACK (LSB first: OK=0x01, WAIT=0x02, FAULT=0x04),
; R1 = mode after ACK[2] is placed on wire (0 = no read data, 1 = read data, 2 = write data)
send_wait:
        LDI   R0, 0x02
        LDI   R1, 0
        JMP   drive_ack
send_fault:
        LDI   R0, 0x04
        LDI   R1, 0
        JMP   drive_ack
send_ok_read:
        LDI   R1, 1
send_ok_read_r1:
        LDI   R0, 0x01
        JMP   drive_ack
send_ok_write:
        LDI   R0, 0x01
        LDI   R1, 2

drive_ack:
        LDI   R2, at(commit.v_wpar_bad)
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
        LDI   R1, 3            ; 3 ACK bits (driven on Rises 9, 10, 11)
        LDI   R3, 0x80
ack_w0:
        IN    R2, UIO_IN
        AND   R2, R3
        BNZ   ack_w0
ack_w1:
        IN    R2, UIO_IN
        AND   R2, R3
        BZ    ack_w1
        LDI   R2, 0x01
        AND   R2, R0
        BZ    ack_b0
        LDI   R2, 0x40
ack_b0:
        OUT   UIO_OUT, R2
        LDI   R2, 0x40
        WCTL  UIO_DIR, R2      ; enables SWDIO output on Rise 9 (no-op on Rises 10, 11)
        SHF   R0, RIGHT
        LDI   R2, 1
        SUB   R1, R2
        BNZ   ack_w0

        ; Reload mode: 1 or 3 = OK read (bit 0 == 1); 0 or 2 = release on Rise 12
        LDI   R2, at(commit.v_wpar_bad)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        LDI   R2, 1
        AND   R2, R1
        BNZ   do_read_data

        ; Mode 0 (WAIT/FAULT) or Mode 2 (OK write): Rise 12 releases SWDIO, Rise 13 is return turnaround
        LDI   R3, 0x80
rel_w0:
        IN    R0, UIO_IN
        AND   R0, R3
        BNZ   rel_w0
rel_w1:
        IN    R0, UIO_IN
        AND   R0, R3
        BZ    rel_w1
        LDI   R0, 0x00
        WCTL  UIO_DIR, R0
        OUT   UIO_OUT, R0
rt_w0:
        IN    R0, UIO_IN
        AND   R0, R3
        BNZ   rt_w0
rt_w1:
        IN    R0, UIO_IN
        AND   R0, R3
        BZ    rt_w1
        OR    R1, R1
        BNZ   do_write_data    ; mode == 2 -> receive 33 write bits!
        JMP   back_active      ; mode == 0 -> WAIT/FAULT complete!

; =========================================================================
; 32-bit read data + even parity (Rises 12..44 drive bits, Rise 45 releases,
; Rise 46 is return turnaround)
; =========================================================================
do_read_data:
        LDI   R2, at(commit.v_scratch)
        WCTL  PM_ADDR, R2
        LDI   R0, 0x00
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R1, 0            ; byte index 0..3
rd_byte_loop:
        LDI   R2, at(commit.v_resp_w0)
        MOV   R0, R1
        SHF   R0, RIGHT
        ADD   R2, R0
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        LDI   R3, 0x01
        AND   R3, R1
        BZ    rd_have_byte
        MOV   R0, R2
rd_have_byte:
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        LDI   R2, 8
        OR    R1, R2
        LDI   R3, 0x80
rd_bit_w0:
        IN    R2, UIO_IN
        AND   R2, R3
        BNZ   rd_bit_w0
rd_bit_w1:
        IN    R2, UIO_IN
        AND   R2, R3
        BZ    rd_bit_w1
        LDI   R2, 0x01
        AND   R2, R0
        BZ    rd_drv0
        LDI   R2, 0x40
rd_drv0:
        OUT   UIO_OUT, R2
        SHF   R0, RIGHT
        LDI   R3, at(commit.v_scratch)
        WCTL  PM_ADDR, R3
        RCTL  R3, PM_DATA_HI
        XOR   R3, R2
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3
        LDI   R3, 0x80
        LDI   R2, 1
        SUB   R1, R2
        LDI   R2, 0x0F
        AND   R2, R1
        BNZ   rd_bit_w0

        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        LDI   R2, 1
        ADD   R1, R2
        LDI   R2, 4
        SUB   R2, R1
        BNZ   rd_byte_loop

        ; Rise 44 -> drive even parity; Rise 45 -> release; Rise 46 -> return turnaround
        LDI   R2, at(commit.v_scratch)
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        LDI   R3, 0x80
rd_p_w0:
        IN    R0, UIO_IN
        AND   R0, R3
        BNZ   rd_p_w0
rd_p_w1:
        IN    R0, UIO_IN
        AND   R0, R3
        BZ    rd_p_w1
        OUT   UIO_OUT, R1
rd_rel_w0:
        IN    R0, UIO_IN
        AND   R0, R3
        BNZ   rd_rel_w0
rd_rel_w1:
        IN    R0, UIO_IN
        AND   R0, R3
        BZ    rd_rel_w1
        LDI   R0, 0x00
        WCTL  UIO_DIR, R0
        OUT   UIO_OUT, R0
rd_rt_w0:
        IN    R0, UIO_IN
        AND   R0, R3
        BNZ   rd_rt_w0
rd_rt_w1:
        IN    R0, UIO_IN
        AND   R0, R3
        BZ    rd_rt_w1
        LDI   R2, at(commit.v_wpar_bad)
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        LDI   R2, 3
        SUB   R0, R2
        BNZ   back_active
        LDI   R0, page(dp_ap, 3)
        WCTL  PM_PAGE, R0
        LDI   R0, at(dp_ap.finish_drw_fetch)
        WCTL  RUN, R0

; =========================================================================
; 32-bit write data + parity (Rises 14..46) -> jump to commit.apply
; =========================================================================
do_write_data:
        LDI   R2, at(commit.v_wpar_bad)
        WCTL  PM_ADDR, R2
        LDI   R0, 0x00
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R1, 0            ; byte index 0..3
wr_byte_loop:
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        LDI   R2, 8
        OR    R1, R2
        LDI   R0, 0x00
        LDI   R3, 0x80
wr_bit_w0:
        IN    R2, UIO_IN
        AND   R2, R3
        BNZ   wr_bit_w0
wr_bit_w1:
        IN    R2, UIO_IN
        AND   R2, R3
        BZ    wr_bit_w1
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3
        SHF   R0, RIGHT
        OR    R0, R2
        LDI   R3, at(commit.v_wpar_bad)
        WCTL  PM_ADDR, R3
        RCTL  R3, PM_DATA_HI
        XOR   R3, R2
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3
        LDI   R3, 0x80
        LDI   R2, 1
        SUB   R1, R2
        LDI   R2, 0x0F
        AND   R2, R1
        BNZ   wr_bit_w0

        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        LDI   R2, 0x01
        AND   R2, R1
        BNZ   wr_odd_byte
        LDI   R2, at(commit.v_scratch)
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        JMP   wr_next_byte
wr_odd_byte:
        LDI   R2, at(commit.v_scratch)
        WCTL  PM_ADDR, R2
        RCTL  R3, PM_DATA_HI
        MOV   R2, R1
        SHF   R2, RIGHT
        LDI   R1, at(commit.v_wdata_w0)
        ADD   R2, R1
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R3
        SUB   R2, R1
        SHF   R2, LEFT
        LDI   R1, 1
        ADD   R2, R1
        MOV   R1, R2
wr_next_byte:
        LDI   R2, 1
        ADD   R1, R2
        LDI   R2, 4
        SUB   R2, R1
        BNZ   wr_byte_loop

        ; Rise 46: 33rd write bit = even parity bit
        LDI   R3, 0x80
wr_p_w0:
        IN    R0, UIO_IN
        AND   R0, R3
        BNZ   wr_p_w0
wr_p_w1:
        IN    R0, UIO_IN
        AND   R0, R3
        BZ    wr_p_w1
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3
        LDI   R3, at(commit.v_wpar_bad)
        WCTL  PM_ADDR, R3
        RCTL  R0, PM_DATA_HI
        XOR   R0, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R0, page(commit, 3)
        WCTL  PM_PAGE, R0
        LDI   R0, at(commit.apply)
        WCTL  RUN, R0

back_active:
        LDI   R0, page(conn, 3)
        WCTL  PM_PAGE, R0
        LDI   R0, at(conn.active)
        WCTL  RUN, R0
