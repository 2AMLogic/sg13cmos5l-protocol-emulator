; Cycle-locked ARM ADIv5 SWD debug target (issue #895).
; Pins (DR 0010 `swd` phase): SWCLK = uio[2] (input only, never driven),
; SWDIO = uio[3] (tri-state push-pull: UIO_DIR = 0x00 released, 0x08 driven
; during ACK and read-data phases; UIO_OD = 0x00 throughout).
;
; Matches committed `firmware/asm/swd_probe.asm` timing on the frozen ISA:
;   - Line reset (>=50 SWCLK highs with SWDIO=1, 4 cycles/clock) + 16-bit
;     0xE79E JTAG-to-SWD switch (verified via P1 CRC-8 poly 0x1D = 0xDC) +
;     second line reset + >=2 idle-low clocks.
;   - 8-bit request decode via 16-word table at PM[240..255] with even-parity
;     check, stop=0 check, and 3-sample stop->park edge resynchronisation
;     (0-cycle integer jitter per transaction; >+-200 ppm drift tolerance).
;   - Serves DPIDR (0xDDDDDDDD), DP SELECT=0x00000000, AP TAR=0x20000004,
;     posted AP DRW (initial 0xEEEEEEEE, then previous MEM word while advancing
;     the 3-bit word counter in LINE_CFG[5:3]), and DP RDBUFF (0x22222222,
;     0x33333333, ..., cycling across 8 distinct even-parity 32-bit words).
;   - Loops forever (256 words: 235 code + 5 pad NOP + 16 table, 0 HALT).

boot:
        LDI   R0, 0x00
        WCTL  LINE_CFG, R0
        LDI   R0, 0x07
        WCTL  CRC_CFG, R0
        LDI   R0, 0x1D
        WCTL  CRC_POLY, R0

conn_reset:
        LDI   R1, 0x08
        OUT   UIO_OUT, R1
        LDI   R0, 0x00
        WCTL  UIO_DIR, R0
        LDI   R3, 0x04
wait_clk:
        IN    R0, UIO_IN
        AND   R0, R3
        BZ    wait_clk
        LDI   R2, 1
        LDI   R3, 37
chk_lr1:
        IN    R0, UIO_IN
        AND   R0, R1
        BZ    conn_reset
        SUB   R3, R2
        BNZ   chk_lr1
        LDI   R3, 6
wait_sw0:
        IN    R0, UIO_IN
        AND   R0, R1
        BZ    got_sw0
        SUB   R3, R2
        BNZ   wait_sw0
        JMP   conn_reset

got_sw0:
        LDI   R0, 0x07
        WCTL  CRC_CFG, R0
        LDI   R0, 0x00
        WCTL  CRC_STATE, R0
        LDI   R3, 15
        WAIT  2
sw_loop:
        IN    R0, UIO_IN
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        WCTL  CRC_BIT, R0
        WAIT  1
        SUB   R3, R2
        BNZ   sw_loop
        LDI   R0, 0x07
        WCTL  CRC_CFG, R0
        RCTL  R0, CRC_STATE
        LDI   R3, 0xDC
        SUB   R0, R3
        BNZ   conn_reset
        LDI   R3, 37
chk_lr2:
        IN    R0, UIO_IN
        AND   R0, R1
        BZ    conn_reset
        SUB   R3, R2
        BNZ   chk_lr2
        LDI   R3, 8
wait_idle:
        IN    R0, UIO_IN
        AND   R0, R1
        BZ    got_idle
        SUB   R3, R2
        BNZ   wait_idle
        JMP   conn_reset
got_idle:
        WAIT  4
        IN    R0, UIO_IN
        AND   R0, R1
        BNZ   conn_reset
wait_req1:
        IN    R0, UIO_IN
        AND   R0, R1
        BZ    wait_req1
        JMP   txn_body

txn_next:
        IN    R0, UIO_IN
        AND   R0, R1
        BZ    conn_reset

txn_body:
        LDI   R3, 0x0F
        LDI   R1, 1
        LDI   R2, 4
        WAIT  5
req_loop:
        IN    R0, UIO_IN
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        AND   R0, R1
        SHF   R3, LEFT
        OR    R3, R0
        SUB   R2, R1
        BNZ   req_loop
        IN    R2, UIO_IN
        LDI   R1, 0x08
        WCTL  PM_ADDR, R3
        RCTL  R0, PM_DATA_HI
        XOR   R2, R0
        AND   R2, R1
        BNZ   conn_reset
        RCTL  R3, PM_DATA_LO
        IN    R0, UIO_IN
        AND   R0, R1
        BNZ   conn_reset
        NOP
        IN    R0, UIO_IN
        IN    R2, UIO_IN
        AND   R0, R1
        BNZ   d_is_2
        AND   R2, R1
        BNZ   d_is_1
        IN    R0, UIO_IN
        AND   R0, R1
        BZ    conn_reset
        JMP   aligned
d_is_2:
        NOP
d_is_1:
        WAIT  2
aligned:
        OR    R3, R3
        BZ    conn_reset
        WAIT  3
        WCTL  UIO_DIR, R1
        LDI   R0, 0x00
        LDI   R1, 0x00
        WAIT  2
        OUT   UIO_OUT, R0      ; drive ACK[1..2] = 0
        WCTL  RUN, R3

h_dpidr:
        LDI   R2, 0x68
        WAIT  14
        JMP   do_read

h_drw:
        LDI   R1, 1
        JMP   h_rd_97
h_rdbuff:
        WAIT  1
h_rd_97:
        RCTL  R3, LINE_CFG
        LDI   R0, 0x04
        AND   R0, R3
        BNZ   rdb_mem
        LDI   R2, 0x70
        WAIT  8
        JMP   do_read
rdb_mem:
        LDI   R2, 0x38
        AND   R2, R3
        LDI   R0, 0x08
        ADD   R2, R0
        WAIT  6

do_read:
        LDI   R3, 8
nib_loop:
        MOV   R0, R2
        OUT   UIO_OUT, R0
        SHF   R0, RIGHT
        WAIT  5
        OUT   UIO_OUT, R0
        SHF   R0, RIGHT
        WAIT  5
        OUT   UIO_OUT, R0
        SHF   R0, RIGHT
        WAIT  5
        OUT   UIO_OUT, R0
        LDI   R0, 1
        SUB   R3, R0
        WAIT  2
        BNZ   nib_loop
        LDI   R0, 0x00         ; even read parity = 0
        OUT   UIO_OUT, R0
        WAIT  4
        OR    R1, R1
        WCTL  UIO_DIR, R3      ; release SWDIO for return turnaround
        BZ    rd_pad
        RCTL  R2, LINE_CFG
        MOV   R0, R2
        LDI   R3, 0x03
        AND   R0, R3
        XOR   R0, R3
        BNZ   drw_clr
        LDI   R0, 0x08
        ADD   R2, R0           ; advance RDBUFF word counter
        LDI   R0, 0x04
        OR    R2, R0
        JMP   drw_save
drw_clr:
        LDI   R0, 0x7B
        AND   R2, R0
        WAIT  2
drw_save:
        WCTL  LINE_CFG, R2
        JMP   rd_pad3
rd_pad:
        WAIT  12
rd_pad3:
        WAIT  1
rd_out:
        LDI   R1, 0x08
        OUT   UIO_OUT, R1
        JMP   txn_next
        NOP

h_tar:
        RCTL  R2, LINE_CFG
        LDI   R3, 0x3E
        LDI   R0, 0x01
        AND   R0, R2
        SHF   R0, LEFT
        WAIT  1
        JMP   do_write
h_select:
        LDI   R3, 0x00
        LDI   R0, 0x01
        WAIT  5
do_write:
        WCTL  PM_ADDR, R0
        LDI   R0, 0x07
        WCTL  CRC_CFG, R0
        LDI   R0, 0x00
        WCTL  CRC_STATE, R0
        WAIT  1
        WCTL  UIO_DIR, R0
        LDI   R1, 0x08
        OUT   UIO_OUT, R1
        LDI   R2, 0
        LDI   R1, 32
        WAIT  12
wbit_loop:
        IN    R0, UIO_IN
        XOR   R2, R0
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        WCTL  CRC_BIT, R0
        LDI   R0, 1
        SUB   R1, R0
        BNZ   wbit_loop
        IN    R0, UIO_IN
        XOR   R2, R0
        LDI   R1, 0x08
        AND   R2, R1
        BNZ   w_bad_par
        LDI   R0, 0x07
        WCTL  CRC_CFG, R0
        RCTL  R0, CRC_STATE
        SUB   R0, R3
        RCTL R2, LINE_CFG
        RCTL  R0, PM_ADDR
        BNZ   w_mismatch
        OR    R2, R0
        NOP
        NOP
        JMP   w_save_cfg
w_mismatch:
        LDI   R3, 0x7F
        XOR   R0, R3
        AND   R2, R0
        NOP
w_save_cfg:
        WCTL  LINE_CFG, R2
        JMP   txn_next
w_bad_par:
        WAIT  11
        JMP   txn_next

; Pad to PM[240] (0xF0) for 16-entry request dispatch table.
        NOP
        NOP
        NOP
        NOP
        NOP

; Request dispatch table at PM[240..255], indexed by {APnDP, RnW, A2, A3}:
; high byte encodes expected request parity (R2=0x18 -> 1, R0=0x10 -> 0);
; low byte holds handler PC (0 -> unsupported register, ignored).
req_tbl:
        LDI   R0, 0            ; 0x0: DP ABORT write (unsupported)
        LDI   R2, 187          ; 0x1: DP SELECT write (0xB1 -> h_select)
        LDI   R2, 0            ; 0x2: DP CTRL/STAT write (unsupported)
        LDI   R0, 0            ; 0x3: DP WCR/RESEND write (unsupported)
        LDI   R2, 118          ; 0x4: DP DPIDR read (0xA5 -> h_dpidr)
        LDI   R0, 0            ; 0x5: DP RESEND/DLCR read (unsupported)
        LDI   R0, 0            ; 0x6: DP CTRL/STAT read (unsupported)
        LDI   R2, 123          ; 0x7: DP RDBUFF read (0xBD -> h_rdbuff)
        LDI   R2, 0            ; 0x8: AP CSW write (unsupported)
        LDI   R0, 0            ; 0x9: AP BD2/IDR write (unsupported)
        LDI   R0, 180          ; 0xA: AP TAR write (0x8B -> h_tar)
        LDI   R2, 0            ; 0xB: AP DRW write (unsupported)
        LDI   R0, 0            ; 0xC: AP CSW read (unsupported)
        LDI   R2, 0            ; 0xD: AP BD2/IDR read (unsupported)
        LDI   R2, 0            ; 0xE: AP TAR read (unsupported)
        LDI   R0, 121          ; 0xF: AP DRW read (0x9F -> h_drw)
