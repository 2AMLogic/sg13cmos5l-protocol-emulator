; s6_auto_adapt_tx.asm -- DR 0039 closed-loop automatic protocol adaptation
;
; Attempts to deliver payload byte 0xA5 to an unknown external peer by trying
; three candidate wire protocols in order, using WATCH_* (0x2C..0x2F) + CAP_*
; (0x2A..0x2B) to verify whether the message got through properly:
;
;   Candidate 1 (ID 0x01): Push-pull SPI burst on UIO[1]=MOSI, UIO[3]=SCLK,
;     UIO[0]=CS_N, watching UIO[2]=MISO for peer reply transition (and checking
;     UIO[1] push-pull contention).
;   Candidate 2 (ID 0x02): Open-drain I2C frame on UIO[2]=SCL, UIO[3]=SDA,
;     checking active-low target ACK on UIO[3] during the 9th SCL high window.
;   Candidate 3 (ID 0x03): UART 8N1 frame on UO[0]=TX (16 cycles/bit fast sim
;     baud), watching UIO[4]=RX via WATCH_CFG + CAP_CFG for peer ACK byte.
;
; Archives `{winning_proto_id, status}` into BUF2 (`MSG_COUNT = 1`), drives
; `{winning_proto_id}` onto UO_OUT[7:4] | status[3:0], and HALTs.

        LDI  R0, 0x00
        WCTL BUF2_CFG, R0

        ; ==============================================================
        ; Candidate 1: SPI Mode 0 probe (CS_N=UIO[0], MOSI=UIO[1], MISO=UIO[2], SCLK=UIO[3])
        ; Also monitors UIO[1] for push-pull bus contention while driving!
        ; ==============================================================
        LDI  R0, 0x01
        OUT  UIO_OUT, R0        ; CS_N=1 idle
        LDI  R0, 0x0B           ; UIO[3,1,0] push-pull outputs, UIO[2] input
        WCTL UIO_DIR, R0
        LDI  R0, 0x00
        WCTL UIO_OD, R0

        ; Arm WATCH on UIO[2]=MISO (0x04) for peer reply; any driven push-pull pin is checked for CONTEND
        LDI  R0, 0x04
        WCTL WATCH_MASK, R0
        LDI  R0, 48
        WCTL WATCH_LO, R0
        LDI  R0, 0
        WCTL WATCH_HI, R0
        LDI  R0, 0x00           ; 1x prescale, uio_in, edge mode, keep counting to catch contention
        WCTL WATCH_CFG, R0

        ; Assert CS_N=0 and clock 4 bits (0xA = 1010) on MOSI/SCLK
        LDI  R0, 0x02           ; CS_N=0, MOSI=1, SCLK=0
        OUT  UIO_OUT, R0
        WAIT 1
        LDI  R0, 0x0A           ; SCLK=1
        OUT  UIO_OUT, R0
        WAIT 1
        LDI  R0, 0x00           ; CS_N=0, MOSI=0, SCLK=0
        OUT  UIO_OUT, R0
        WAIT 1
        LDI  R0, 0x08           ; SCLK=1
        OUT  UIO_OUT, R0
        WAIT 1
        LDI  R0, 0x02           ; MOSI=1, SCLK=0
        OUT  UIO_OUT, R0
        WAIT 1
        LDI  R0, 0x0A           ; SCLK=1
        OUT  UIO_OUT, R0
        WAIT 1
        LDI  R0, 0x01           ; CS_N=1 release
        OUT  UIO_OUT, R0

spi_wait:
        RCTL R0, WATCH_CFG
        MOV  R1, R0
        LDI  R2, 0x01           ; ARMED?
        AND  R1, R2
        BNZ  spi_wait

        ; Release push-pull drivers before checking result
        LDI  R1, 0x00
        WCTL UIO_DIR, R1
        ; Success requires GOT_REPLY (bit 1 = 0x02) AND NOT CONTEND (bit 3 = 0x08)
        MOV  R1, R0
        LDI  R2, 0x0A
        AND  R1, R2
        LDI  R2, 0x02
        SUB  R1, R2
        LDI  R3, 0x10           ; proto 1 tag (0x10)
        BZ   got_winner

        ; ==============================================================
        ; Candidate 2: Open-Drain I2C Start + Address + ACK check (SCL=UIO[2], SDA=UIO[3])
        ; ==============================================================
        LDI  R0, 0x0C           ; SCL=1, SDA=1 released
        OUT  UIO_OUT, R0
        WCTL UIO_OD, R0         ; open-drain on UIO[3:2]
        WAIT 3
        LDI  R0, 0x04           ; START: SDA=0 while SCL=1
        OUT  UIO_OUT, R0
        WAIT 3
        LDI  R0, 0x00           ; SCL=0, SDA=0
        OUT  UIO_OUT, R0
        WAIT 3
        ; Clock 2 address bits + release SDA high for 9th-clock ACK slot
        LDI  R0, 0x08           ; SDA=1, SCL=0
        OUT  UIO_OUT, R0
        WAIT 2
        LDI  R0, 0x0C           ; SDA=1 released, SCL=1 (ACK window!)
        OUT  UIO_OUT, R0

        ; Arm WATCH in active-low ACK level mode (bit 5 = 0x20, freeze bit 4 = 0x10 -> 0x30)
        LDI  R0, 0x08           ; watch SDA = UIO[3]
        WCTL WATCH_MASK, R0
        LDI  R0, 16
        WCTL WATCH_LO, R0
        LDI  R0, 0
        WCTL WATCH_HI, R0
        LDI  R0, 0x30
        WCTL WATCH_CFG, R0

i2c_wait:
        RCTL R0, WATCH_CFG
        MOV  R1, R0
        LDI  R2, 0x01
        AND  R1, R2
        BNZ  i2c_wait

        ; Issue I2C STOP and release open-drain pins
        LDI  R1, 0x04
        OUT  UIO_OUT, R1
        WAIT 2
        LDI  R1, 0x0C
        OUT  UIO_OUT, R1
        LDI  R1, 0x00
        WCTL UIO_OD, R1

        MOV  R1, R0
        LDI  R2, 0x02           ; GOT_REPLY (SDA pulled low by target!)
        AND  R1, R2
        LDI  R3, 0x20           ; proto 2 tag (0x20)
        BNZ  got_winner

        ; ==============================================================
        ; Candidate 3: UART 8N1 TX (0xA5) on UO[0] + CAP_CFG & WATCH on UIO[4]
        ; ==============================================================
        LDI  R0, 0x01
        OUT  UO_OUT, R0         ; UART TX idle high
        WAIT 4
        ; Enable hardware 1-word 40ns capture on UIO[4] into BUF1!
        LDI  R0, 0x10
        WCTL CAP_MASK, R0
        LDI  R0, 0x02           ; 1-word fast capture on uio_in
        WCTL CAP_CFG, R0

        ; Send start bit (0), data bits of 0xA5 (LSB first: 1,0,1,0,0,1,0,1), stop bit (1) at 8 cyc/bit
        LDI  R0, 0x00
        OUT  UO_OUT, R0
        WAIT 6
        LDI  R1, 0xA5
        LDI  R2, 8
        LDI  R3, 1
uart_bit:
        MOV  R0, R1
        AND  R0, R3
        OUT  UO_OUT, R0
        SHF  R1, RIGHT
        WAIT 3
        SUB  R2, R3
        BNZ  uart_bit
        LDI  R0, 0x01           ; stop bit high
        OUT  UO_OUT, R0

        ; Arm WATCH on UIO[4] (0x10) with freeze-on-reply (0x10), window = 120 cycles
        LDI  R0, 0x10
        WCTL WATCH_MASK, R0
        LDI  R0, 120
        WCTL WATCH_LO, R0
        LDI  R0, 0
        WCTL WATCH_HI, R0
        LDI  R0, 0x10
        WCTL WATCH_CFG, R0

uart_wait:
        RCTL R0, WATCH_CFG
        MOV  R1, R0
        LDI  R2, 0x01
        AND  R1, R2
        BNZ  uart_wait

        MOV  R1, R0
        LDI  R2, 0x02
        AND  R1, R2
        LDI  R3, 0x30           ; proto 3 tag (0x30)
        BNZ  got_winner
        LDI  R3, 0xF0           ; all 3 protocols timed out (0xF0)

got_winner:
        ; Record {winner_tag | status[3:0], remaining_watch_lo} into BUF2 archive
        LDI  R2, 0x0F
        AND  R0, R2
        OR   R3, R0
        RCTL R1, WATCH_LO
        WCTL BUF2_HI, R3
        WCTL BUF2_LO, R1
        WCTL MSG_COUNT, R3
        OUT  UO_OUT, R3
        HALT
