; eng2_ws2812_tx.asm -- Multi-Engine Demo A (DR 0027): Engine 2 zero-jitter
; WS2812 / WS2812B 800 kHz controller on uo_out[4] (uo_mask = 0x10).
;
; Collects 3 GRB bytes per pixel from Engine 1 over MBOX_DATA (0x1D) into
; Engine 2's private 256x16 SRAM (PM[0xE0..0xE2], end marker 0xF000 at
; PM[0xE3]) while holding DOUT low for >= 2,880 cycles (>= 57.6 us > 50 us
; WS2812B reset threshold), then shifts all 24 bits back-to-back at exact
; 63-cycle bit cadence (T0H = 20 cyc = 400 ns, T1H = 40 cyc = 800 ns,
; bit = 63 cyc = 1260 ns) with zero data-dependent branches.

        LDI   R1, 0x00
        OUT   UO_OUT, R1        ; DOUT (uo_out[4]) idle low

        ; Write end-of-pixel marker 0xF000 (HALT) once at PM[0xE3]
        LDI   R1, 0xE3
        WCTL  PM_ADDR, R1
        LDI   R1, 0xF0
        WCTL  PM_DATA_HI, R1
        LDI   R1, 0x00
        WCTL  PM_DATA_LO, R1

frame_reset:
        LDI   R1, 0x00
        OUT   UO_OUT, R1        ; keep DOUT low throughout >= 50 us latch
        LDI   R1, 0xE0
        WCTL  PM_ADDR, R1       ; pixel buffer PM[0xE0..0xE2]
        LDI   R1, 0x10
        WCTL  PM_DATA_HI, R1    ; data entry high byte (0x10 = LDI R0, byte)
        LDI   R3, 0x03          ; 3 GRB bytes per pixel
        LDI   R2, 160           ; >= 160 * 18 = 2,880 cycles (>= 57.6 us > 50 us)

latch_poll:
        OR    R3, R3
        BZ    skip_mbox
        RCTL  R0, MBOX_STATUS   ; bit 7 = Engine 2 own inbox-valid flag
        LDI   R1, 0x80
        AND   R0, R1
        BZ    no_mbox
        RCTL  R0, MBOX_DATA     ; 1-cycle pop of GRB byte from Engine 1
        WCTL  PM_DATA_LO, R0    ; 2 cycles: PM[PM_ADDR] <- 0x1000|R0, PM_ADDR++
        LDI   R1, 0x01
        SUB   R3, R1
        JMP   tick_latch
skip_mbox:
        WAIT  9
        JMP   tick_latch
no_mbox:
        WAIT  5
tick_latch:
        OR    R2, R2
        BZ    check_ready
        LDI   R1, 0x01
        SUB   R2, R1
check_ready:
        OR    R2, R2
        BNZ   latch_poll        ; enforce >= 57.6 us low reset window
        OR    R3, R3
        BNZ   latch_poll        ; wait until all 3 GRB bytes are buffered

        ; Prime first byte (G) from PM[0xE0]
        LDI   R1, 0xE0
        WCTL  PM_ADDR, R1
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        LDI   R2, 0x10          ; DOUT high image on uo_out[4]
        LDI   R3, 0x01          ; bit counter: 8 left-shifts -> 0x00

bit:
.cyclesec eng2_ws2812_bit
        OUT   UO_OUT, R2        ; s0   DOUT rises (0x10)
        LDI   R1, 0x80          ; s1
        AND   R1, R0            ; s2   0x80 if bit=1 else 0x00
        SHF   R1, RIGHT         ; s3
        SHF   R1, RIGHT         ; s4
        SHF   R1, RIGHT         ; s5   0x10 if bit=1 else 0x00
        SHF   R0, LEFT          ; s6   next bit into bit 7
        WAIT  12                ; s7   13 cycles -> s20
        OUT   UO_OUT, R1        ; s20  T0H = 20 cyc (400 ns): falls if bit=0
        XOR   R1, R1            ; s21  R1 = 0x00
        WAIT  17                ; s22  18 cycles -> s40
        OUT   UO_OUT, R1        ; s40  T1H = 40 cyc (800 ns): falls if bit=1
        SHF   R3, LEFT          ; s41
        OR    R3, R3            ; s42  Z = 1 after 8th bit
        BZ    next_byte         ; s43
        WAIT  17                ; s44  18 cycles -> s62
        JMP   bit               ; s62  -> s63 (63 cycles/bit exact)
.endcyclesec

next_byte:
.cyclesec eng2_ws2812_byte_tail
        RCTL  R1, PM_DATA_HI    ; s44  2 cycles: 0x10 (data) or 0xF0 (end)
        RCTL  R0, PM_DATA_LO    ; s46  1 cycle: next GRB byte, PM_ADDR++
        LDI   R3, 0x80          ; s47
        AND   R1, R3            ; s48  Z = 0 on 0xF0 end marker
        LDI   R3, 0x01          ; s49  reset bit counter (LDI preserves Z)
        BNZ   frame_reset       ; s50  after 24th bit -> latch & collect next
        WAIT  10                ; s51  11 cycles -> s62
        JMP   bit               ; s62  -> s63 (63 cycles/bit across bytes)
.endcyclesec
