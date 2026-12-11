; eng0_uart_rx_supervisor.asm -- Multi-Engine Demo A (DR 0027): Engine 0
; supervisor + 8N1 UART receiver (100 core cycles/bit on ui_in[1]).
;
; Responsibilities:
;   1. Partition uo_out[7:0] disjointly across Engines 0, 1, and 2 via
;      ENG_CTRL (0x1A) + PIN_UO_MASK (0x1B):
;        Engine 1 <- 0x0E (uo_out[3:1]: CS_n, MOSI, SCLK for SPI Mode 0)
;        Engine 2 <- 0x10 (uo_out[4]:   DOUT for WS2812 800 kHz)
;        Engine 0 <- 0x01 (uo_out[0]:   UART RX frame-ack toggle)
;      (leaving uo_out[7:5] unassigned = 0).
;   2. Release Engines 1 and 2 concurrently via WCTL ENG_CTRL (0x07).
;   3. Receive live external 8N1 UART frames on ui_in[1] at 100 cycles/bit
;      (500 kbaud at the 50 MHz nominal clock), forward each valid decoded
;      byte in 1 clock cycle to Engine 1 via WCTL MBOX_DATA (0x1D, default
;      ring route 0 -> 1), and toggle uo_out[0] as a pin-observable ack.

        LDI   R3, 0x00
        OUT   UO_OUT, R3        ; clear Engine 0 output latch

        ; Grant uo_out[3:1] (0x0E) to Engine 1 (steals 0x0E from Engine 0)
        LDI   R2, 0x90          ; CFG_TARGET_ONLY | (target = 1)
        WCTL  ENG_CTRL, R2
        LDI   R2, 0x0E
        WCTL  PIN_UO_MASK, R2

        ; Grant uo_out[4] (0x10) to Engine 2 (steals 0x10 from Engine 0)
        LDI   R2, 0xA0          ; CFG_TARGET_ONLY | (target = 2)
        WCTL  ENG_CTRL, R2
        LDI   R2, 0x10
        WCTL  PIN_UO_MASK, R2

        ; Narrow Engine 0's own mask to uo_out[0] (0x01)
        LDI   R2, 0x80          ; CFG_TARGET_ONLY | (target = 0)
        WCTL  ENG_CTRL, R2
        LDI   R2, 0x01
        WCTL  PIN_UO_MASK, R2

        ; Start Engines 0, 1, and 2 concurrently (eng_run_mask = 0b0111)
        LDI   R2, 0x07
        WCTL  ENG_CTRL, R2

        LDI   R1, 0x02          ; RX bit mask on ui_in[1]
sync:
        IN    R2, UI_IN         ; wait for idle-high UART RX line
        AND   R2, R1
        BZ    sync
poll:
        IN    R2, UI_IN         ; 3-cycle start-bit falling-edge poll
        AND   R2, R1
        BNZ   poll
        WAIT  145               ; 146 cycles -> centre of data bit 0 (~150 cyc)

; ---- data bit 0 (100 cycles to data bit 1 sample)
.cyclesec uart_rx_bit0
        IN    R2, UI_IN
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        WAIT  89
.endcyclesec

; ---- data bit 1
        IN    R2, UI_IN
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        WAIT  89

; ---- data bit 2
        IN    R2, UI_IN
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        WAIT  89

; ---- data bit 3
        IN    R2, UI_IN
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        WAIT  89

; ---- data bit 4
        IN    R2, UI_IN
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        WAIT  89

; ---- data bit 5
        IN    R2, UI_IN
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        WAIT  89

; ---- data bit 6
        IN    R2, UI_IN
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        WAIT  89

; ---- data bit 7
        IN    R2, UI_IN
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        WAIT  89

; ---- stop bit check + 1-cycle mailbox forward to Engine 1
        IN    R2, UI_IN
        AND   R2, R1
        BZ    sync              ; framing error (stop bit low): drop & resync
        WCTL  MBOX_DATA, R0     ; 1-cycle push to Engine 1 (mbox_dest[0] = 1)
        LDI   R2, 0x01
        XOR   R3, R2
        OUT   UO_OUT, R3        ; toggle uo_out[0] frame-ack
        JMP   poll
