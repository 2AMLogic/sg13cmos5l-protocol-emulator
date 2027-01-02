; Classifier slot 2, DR 0036. W2 = RX, W1 = TX with external pull-up.
; Same 50-cycle 8N1 and XOR reply as uart_peer. Re-qualify idle after
; each exchange, verify the start centre too and drive only the reply.
; BIT-PERIOD-CYCLES 50

        LDI   R1, 0x40
idle:
        LDI   R3, 1
        LDI   R0, 100
high:
        IN    R2, UIO_IN
        AND   R2, R1
        BZ    idle
        SUB   R0, R3
        BNZ   high              ; 100 x 5 cycles high
start:
        IN    R2, UIO_IN
        AND   R2, R1
        BNZ   start
        WAIT  20
        IN    R2, UIO_IN        ; 24 cycles after detecting low
        AND   R2, R1
        BNZ   idle              ; runt start
        LDI   R3, 8             ; R0 already zero
        WAIT  45
rx:
        IN    R2, UIO_IN        ; samples 74,124,...,424
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        LDI   R2, 1
        SUB   R3, R2
        WAIT  40                ; 41 + 9 cycles to next sample
        BNZ   rx
        IN    R2, UIO_IN        ; stop sample at 474
        AND   R2, R1
        BZ    idle

        LDI   R2, 0x5A
        XOR   R0, R2
        LDI   R3, 8
        LDI   R2, 0
        OUT   UIO_OUT, R2       ; preload start while released
        WAIT  26
        LDI   R2, 0x20
        WCTL  UIO_DIR, R2       ; start after the request's stop
        WAIT  40                ; 41 + 9 cycles to data bit 0
tx:
        MOV   R2, R0
        LDI   R1, 1
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        OUT   UIO_OUT, R2
        SHF   R0, RIGHT
        SUB   R3, R1
        WAIT  37
        BNZ   tx
        WAIT  6
        LDI   R2, 0x20
        OUT   UIO_OUT, R2       ; stop
        WAIT  48
        WCTL  UIO_DIR, R3       ; R3 == 0, release after one bit
        LDI   R1, 0x40
        JMP   idle
