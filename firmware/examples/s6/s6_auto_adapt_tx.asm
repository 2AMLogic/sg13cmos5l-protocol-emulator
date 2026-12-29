; s6_auto_adapt_tx.asm -- DR 0039 closed-loop adaptation demo at 50 MHz.
;
; Try to send 0xA5 on a fixture with known, compatible pin assignments.
; The SPI probe drives push-pull outputs before it can detect contention.
;   1. SPI mode 0, UIO[3:0] = SCLK, MISO, MOSI, CS_N. Accept a MISO
;      transition during the probe only if push-pull readback stays clean.
;   2. Fast-mode I2C write to address 0x52, UIO[3:2] = SDA, SCL. Require
;      pull-ups, an idle bus, no clock stretching, and both target ACKs.
;   3. UART 8N1 on UO[0] (10 clocks/bit). A fixture replies on UIO[4]
;      with 0x55 (2 clocks/bit). Verify all ten edges captured into BUF1.
;
; BUF2[0] = {result, WATCH_LO}, MSG_COUNT = 1. At HALT UO_OUT switches
; from TX to result = {protocol, WATCH_CFG[3:0]}. Expect 0x12, 0x22 or
; 0x32 on success, 0xF4 on timeout, 0xF2 on a malformed UART reply.

        LDI  R0, 0x00
        WCTL BUF2_CFG, R0

        ; SPI mode 0. Idle CS_N high and SCLK low before enabling drivers.
        LDI  R0, 0x01
        OUT  UIO_OUT, R0
        LDI  R0, 0x0B
        WCTL UIO_DIR, R0
        LDI  R0, 0x04           ; WATCH_MASK selects MISO for the reply.
        WCTL WATCH_MASK, R0
        LDI  R0, 132            ; through the last falling edge and pad readback
        WCTL WATCH_LO, R0
        LDI  R0, 0
        WCTL WATCH_HI, R0

        LDI  R1, 0xA5           ; bit-reversed payload (0xA5 is symmetric)
        LDI  R2, 8
        LDI  R3, 0x02           ; preload first MOSI bit before arming
        WCTL WATCH_CFG, R0      ; 1x, edge mode, keep checking contention
spi_bit:
        OUT  UIO_OUT, R3        ; CS_N low, change MOSI with falling SCLK
        LDI  R0, 8
        OR   R0, R3
        WAIT 4
        OUT  UIO_OUT, R0        ; rising SCLK, sample MOSI
        SHF  R1, RIGHT
        LDI  R0, 1
        MOV  R3, R1
        AND  R3, R0
        SHF  R3, LEFT
        SUB  R2, R0
        BNZ  spi_bit
        OUT  UIO_OUT, R3        ; final falling edge with CS_N still low
        WAIT 1
        LDI  R0, 0x01
        OUT  UIO_OUT, R0        ; deselect before releasing the drivers
        LDI  R1, 0
        WCTL UIO_DIR, R1
        RCTL R0, WATCH_CFG
        MOV  R1, R0
        LDI  R2, 0x0A
        AND  R1, R2
        LDI  R2, 0x02           ; GOT_REPLY and no CONTEND
        SUB  R1, R2
        LDI  R3, 0x10
        BZ   got_winner

        ; I2C. A 1 in UIO_OUT releases that open-drain line.
        LDI  R0, 0x0C
        OUT  UIO_OUT, R0
        WCTL UIO_OD, R0
        WAIT 64
        IN   R1, UIO_IN
        AND  R1, R0
        SUB  R1, R0
        LDI  R2, 0
        BNZ  i2c_release        ; skip a busy bus
        LDI  R0, 0x04
        OUT  UIO_OUT, R0        ; START
        WAIT 30
        LDI  R0, 0
        OUT  UIO_OUT, R0        ; pull SCL low

        LDI  R1, 0xA4           ; address 0x52, write
i2c_byte:
        LDI  R2, 8
i2c_bit:
        LDI  R3, 0x80
        MOV  R0, R1
        AND  R0, R3
        BZ   i2c_zero
        LDI  R0, 8
        JMP  i2c_data
i2c_zero:
        LDI  R0, 0
        NOP                     ; balance both data paths
i2c_data:
        OUT  UIO_OUT, R0        ; SDA changes with SCL low
        WAIT 57
        LDI  R3, 4
        OR   R0, R3
        OUT  UIO_OUT, R0        ; SCL high after at least 70 low clocks
        LDI  R3, 8
        AND  R0, R3
        LDI  R3, 1
        SUB  R2, R3
        WAIT 54
        OUT  UIO_OUT, R0        ; SCL low after 60 high clocks
        BZ   i2c_ack
        SHF  R1, LEFT
        JMP  i2c_bit

i2c_ack:
        LDI  R0, 0x08
        OUT  UIO_OUT, R0        ; release SDA before the ninth SCL pulse
        WCTL WATCH_MASK, R0
        LDI  R0, 48
        WCTL WATCH_LO, R0
        WAIT 61
        LDI  R0, 0x0C
        OUT  UIO_OUT, R0        ; release SCL
        LDI  R0, 0x30
        WCTL WATCH_CFG, R0      ; active-low SDA, freeze on ACK
        WAIT 55
        LDI  R0, 0x08
        OUT  UIO_OUT, R0        ; end ACK pulse before changing SDA
        RCTL R0, WATCH_CFG
        LDI  R2, 2
        AND  R2, R0
        BZ   i2c_stop           ; address or data NACK
        AND  R1, R1             ; after 7 shifts only the last bit remains
        BNZ  i2c_stop           ; payload 0xA5 ends in 1, address ends in 0
        LDI  R1, 0xA5
        JMP  i2c_byte

i2c_stop:
        LDI  R1, 0
        OUT  UIO_OUT, R1        ; SDA low
        WAIT 64
        LDI  R1, 0x04
        OUT  UIO_OUT, R1        ; SCL high
        WAIT 30
        LDI  R1, 0x0C
        OUT  UIO_OUT, R1        ; STOP
i2c_release:
        LDI  R1, 0
        WCTL UIO_OD, R1
        AND  R2, R2
        LDI  R3, 0x20
        BNZ  got_winner

        ; UART. Capture RX transitions from idle through the reply.
        LDI  R0, 1
        OUT  UO_OUT, R0
        WAIT 4
        LDI  R0, 0x10
        WCTL CAP_MASK, R0
        LDI  R0, 2
        WCTL CAP_CFG, R0
        LDI  R0, 0
        OUT  UO_OUT, R0         ; start bit
        WAIT 3
        LDI  R1, 0xA5
        LDI  R2, 8
        LDI  R3, 1
uart_bit:
        MOV  R0, R1
        AND  R0, R3
        OUT  UO_OUT, R0         ; 10 clocks/bit, LSB first
        SHF  R1, RIGHT
        WAIT 3
        SUB  R2, R3
        BNZ  uart_bit
        WAIT 1
        OUT  UO_OUT, R3         ; stop bit
        LDI  R0, 0x10
        WCTL WATCH_MASK, R0
        LDI  R0, 120
        WCTL WATCH_LO, R0
        WAIT 2
        LDI  R0, 0x10
        WCTL WATCH_CFG, R0      ; sample RX from the end of the stop bit

uart_wait:
        RCTL R0, WATCH_CFG
        MOV  R1, R0
        LDI  R2, 1
        AND  R1, R2
        BNZ  uart_wait
        WAIT 23                 ; allow a full reply and pending SRAM writes
        RCTL R1, CAP_CFG
        LDI  R2, 0
        WCTL CAP_CFG, R2
        LDI  R3, 0xF0
        LDI  R2, 2
        AND  R0, R2
        BZ   uart_done          ; timeout
        SUB  R1, R2
        BNZ  uart_done          ; reject overflow or pending capture
        RCTL R1, BUF_WLO
        LDI  R2, 10
        SUB  R1, R2
        BNZ  uart_done          ; require exactly ten transitions
        RCTL R1, BUF_HI
        LDI  R2, 0x10
        AND  R1, R2
        BNZ  uart_done          ; first transition must be a falling edge
        RCTL R1, BUF_LO
uart_edge:
        LDI  R2, 2
        ADD  R1, R2             ; expected timestamp modulo 256
        NOP
        RCTL R2, BUF_LO
        SUB  R2, R1
        BNZ  uart_done          ; 0x55 changes every two clocks
        RCTL R2, BUF_RLO
        LDI  R0, 10
        SUB  R2, R0
        BNZ  uart_edge
        LDI  R3, 0x30
uart_done:
        RCTL R0, WATCH_CFG

got_winner:
        LDI  R2, 0x0F
        AND  R0, R2
        OR   R3, R0
        RCTL R1, WATCH_LO
        WCTL BUF2_HI, R3
        WCTL BUF2_LO, R1
        WCTL MSG_COUNT, R3
        OUT  UO_OUT, R3
        HALT
