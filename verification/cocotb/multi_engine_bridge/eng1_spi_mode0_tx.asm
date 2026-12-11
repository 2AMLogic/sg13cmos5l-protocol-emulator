; eng1_spi_mode0_tx.asm -- Multi-Engine Demo A (DR 0027): Engine 1 zero-jitter
; SPI Mode 0 (CPOL=0, CPHA=0) controller on uo_out[3:1] (uo_mask = 0x0E).
;
; Pin assignment (owned exclusively by Engine 1):
;   uo_out[1] (0x02) = SCLK  (CPOL=0, 32 core cycles/bit: 16 high, 16 low)
;   uo_out[2] (0x04) = MOSI  (MSB-first; changes on SCLK falling edge, held
;                             16 cycles before and 16 cycles after SCLK rise)
;   uo_out[3] (0x08) = CS_n  (active low, idles high)
;
; Flow:
;   Polls MBOX_STATUS (0x1E) bit 7 for bytes forwarded from Engine 0, pops
;   each byte in 1 cycle via RCTL MBOX_DATA (0x1D), forwards a copy in 1 cycle
;   to Engine 2 via WCTL MBOX_DATA (default ring route 1 -> 2), and shifts out
;   an 8-bit SPI Mode 0 burst with zero data-dependent branches.

        LDI   R2, 0x08          ; CS_n = 1, MOSI = 0, SCLK = 0
        OUT   UO_OUT, R2

poll_mbox:
        RCTL  R1, MBOX_STATUS   ; bit 7 = Engine 1 own inbox-valid flag
        LDI   R2, 0x80
        AND   R1, R2
        BZ    poll_mbox
        RCTL  R0, MBOX_DATA     ; 1-cycle pop from Engine 1 inbox
        WCTL  MBOX_DATA, R0     ; 1-cycle forward to Engine 2 (dest 1 -> 2)

        ; Preload MSB (bit 7) onto MOSI (uo_out[2]) as CS_n asserts low
        LDI   R3, 0x01          ; bit counter: 8 left-shifts -> 0x00
        LDI   R1, 0x80
        AND   R1, R0
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT         ; R1 = {CS_n=0, MOSI=bit7, SCLK=0}
        SHF   R0, LEFT
        OUT   UO_OUT, R1        ; CS_n falls, MOSI preloaded 16 cyc before SCLK rise
        LDI   R2, 0x02
        OR    R2, R1            ; R2 = {CS_n=0, MOSI=bit7, SCLK=1}
        WAIT  13                ; 14 + 2 = 16 cycles CS_n & MOSI setup

spi_bit:
.cyclesec eng1_spi_bit
        OUT   UO_OUT, R2        ; s0   SCLK rises (sampling edge); MOSI held
        SHF   R3, LEFT          ; s1
        OR    R3, R3            ; s2   Z = 1 on 8th bit
        BZ    spi_last_fall     ; s3
        LDI   R1, 0x80          ; s4
        AND   R1, R0            ; s5
        SHF   R1, RIGHT         ; s6
        SHF   R1, RIGHT         ; s7
        SHF   R1, RIGHT         ; s8
        SHF   R1, RIGHT         ; s9
        SHF   R1, RIGHT         ; s10  R1 = {CS_n=0, MOSI=next_bit, SCLK=0}
        SHF   R0, LEFT          ; s11
        WAIT  3                 ; s12  4 cycles -> s16
        OUT   UO_OUT, R1        ; s16  SCLK falls (16 cyc high); MOSI -> next_bit
        LDI   R2, 0x02          ; s17
        OR    R2, R1            ; s18  R2 = {CS_n=0, MOSI=next_bit, SCLK=1}
        WAIT  11                ; s19  12 cycles -> s31
        JMP   spi_bit           ; s31  -> s32 (32 cycles/bit exact)
.endcyclesec

spi_last_fall:
        WAIT  11                ; s4   12 cycles -> s16
        OUT   UO_OUT, R1        ; s16  8th SCLK falling edge (16 cyc high); MOSI held
        WAIT  14                ; s17  15 cycles (+ LDI = 16 cyc CS_n hold)
        LDI   R2, 0x08          ; CS_n = 1, MOSI = 0, SCLK = 0
        OUT   UO_OUT, R2        ; CS_n deasserts
        WAIT  15                ; 16 cycles minimum CS_n high idle between frames
        JMP   poll_mbox
