; eng1_bidir_target.asm -- Multi-Engine Demo B (DR 0027): Engine 1 concurrent
; on-die target receiver on uio_in[1:0] (PIN_UO_MASK = 0x80, PIN_UIO_MASK = 0).
;
; Concurrently samples Engine 0's push-pull 8N1 UART waveform on uio_in[0]
; (40 cycles/bit) AND open-drain frame-envelope signal on uio_in[1] (resolved
; through the external pull-up pad), toggles uo_out[7] (0x80) on every valid
; frame, and returns (decoded_byte ^ 0x5A) to Engine 0 in 1 clock cycle via
; WCTL MBOX_DATA (route 1 -> 0).

        LDI   R3, 0x00
        OUT   UO_OUT, R3        ; uo_out[7] initially low

        ; Route Engine 1 outgoing mailbox writes back to Engine 0 (dest = 0)
        LDI   R1, 0x00
        WCTL  MBOX_STATUS, R1

sync:
        IN    R2, UIO_IN        ; wait until BOTH uio_in[0]==1 and OD uio_in[1]==1
        LDI   R1, 0x03
        AND   R2, R1
        XOR   R2, R1
        BNZ   sync

poll:
        IN    R2, UIO_IN        ; 4-cycle start detect: wait for uio_in[1:0] == 00
        LDI   R1, 0x03
        AND   R2, R1
        BNZ   poll

        LDI   R1, 0x08          ; 8 data bits
        WAIT  54                ; 55 + 1 = 56 cycles -> centre of data bit 0 (~60)

rx_bit:
.cyclesec target_rx_bit
        IN    R2, UIO_IN        ; s0   sample uio_in[0] at bit centre
        SHF   R2, LEFT          ; s1
        SHF   R2, LEFT          ; s2
        SHF   R2, LEFT          ; s3
        SHF   R2, LEFT          ; s4
        SHF   R2, LEFT          ; s5
        SHF   R2, LEFT          ; s6
        SHF   R2, LEFT          ; s7   R2 = (uio_in[0] << 7)
        SHF   R0, RIGHT         ; s8
        OR    R0, R2            ; s9   insert sampled bit into R0[7]
        LDI   R2, 0x01          ; s10
        SUB   R1, R2            ; s11  R1 <- R1 - 1
        BZ    rx_stop           ; s12
        WAIT  25                ; s13  26 cycles -> s39
        JMP   rx_bit            ; s39  -> s40 (40 cycles/bit exact)
.endcyclesec

rx_stop:
        WAIT  26                ; s13  27 cycles -> s40 (centre of stop bit)
        IN    R2, UIO_IN        ; s40  verify push-pull stop=1 AND OD pull-up=1
        LDI   R1, 0x03
        AND   R2, R1
        XOR   R2, R1
        BNZ   sync              ; framing/open-drain fault -> drop & resync
        LDI   R2, 0x5A
        XOR   R0, R2            ; reply = decoded_byte ^ 0x5A
        WCTL  MBOX_DATA, R0     ; 1-cycle return to Engine 0
        LDI   R2, 0x80
        XOR   R3, R2
        OUT   UO_OUT, R3        ; toggle Engine 1 status output on uo_out[7]
        JMP   poll
