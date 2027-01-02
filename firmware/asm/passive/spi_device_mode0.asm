; Classifier slot 6, DR 0036. W0 /CS, W1 MOSI, W2 MISO, W3 SCLK.
; Two-byte mode 0 transaction. No seed byte driven on /CS assertion.
; Sample one command MSB first with /CS low throughout. Only after
; its eighth falling edge return command XOR 0x5A during byte two.
; Polling requires stable setup, both half-clocks and /CS gaps.
; Exercised at 50 cycles per half-clock. No maximum rate claimed.

release:
        LDI   R0, 0
        WCTL  UIO_DIR, R0
        LDI   R3, 0x90          ; /CS and SCLK
idle:
        IN    R1, UIO_IN
        AND   R1, R3
        LDI   R2, 0x10
        XOR   R1, R2
        BNZ   idle              ; /CS high, SCLK low
select:
        IN    R1, UIO_IN
        AND   R1, R3
        BZ    selected
        XOR   R1, R2
        BZ    select
        JMP   idle              ; wrong polarity at selection
selected:
        LDI   R3, 8
rx_rise:
        IN    R1, UIO_IN
        MOV   R2, R1
        LDI   R1, 0x90
        AND   R1, R2
        BZ    rx_rise
        ADD   R1, R1            ; doubled 0x80 wraps, /CS high does not
        BNZ   release
        SHF   R0, LEFT
        LDI   R1, 0x20
        AND   R2, R1
        BZ    rx_fall
        LDI   R1, 1
        OR    R0, R1
rx_fall:
        IN    R1, UIO_IN
        LDI   R2, 0x90
        AND   R1, R2
        BZ    next
        ADD   R1, R1
        BZ    rx_fall
        JMP   release
next:
        LDI   R1, 1
        SUB   R3, R1
        BNZ   rx_rise
        LDI   R1, 0x5A
        XOR   R0, R1
        LDI   R3, 8
tx:
        MOV   R1, R0
        SHF   R1, RIGHT
        LDI   R2, 0x40
        AND   R1, R2
        OUT   UIO_OUT, R1
        IN    R1, UIO_IN
        LDI   R2, 0x90
        AND   R1, R2
        BNZ   release           ; still selected and clock low?
        LDI   R2, 0x40
        WCTL  UIO_DIR, R2
tx_rise:
        IN    R1, UIO_IN
        LDI   R2, 0x90
        AND   R1, R2
        BZ    tx_rise
        ADD   R1, R1
        BNZ   release
tx_fall:
        IN    R1, UIO_IN
        AND   R1, R2
        BZ    sent
        ADD   R1, R1
        BZ    tx_fall
        JMP   release
sent:
        SHF   R0, LEFT
        LDI   R1, 1
        SUB   R3, R1
        BNZ   tx
        JMP   release
