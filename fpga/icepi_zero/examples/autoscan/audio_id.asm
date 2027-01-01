; Passive stereo framing probe. UIO0 BCLK, UIO1 WS, UIO2 SD.
; Observe eight complete slots after acquiring a WS rising edge.
; 50 MHz core, BCLK = core / 16. All timing paths within a slot
; have fixed length unless a clock, WS or padding error aborts.
; R2 expected sampled BCLK and WS bits. R3 sticky evidence:
;   bit 0  SD high at position 0, exactly aligned MSB
;   bit 1  SD high at position 15, possible left-justified LSB
;   bit 3  SD high at position 16, possible Philips 16-bit LSB
;   bit 2  activity in positions 17..23, excluding 16-bit data
;   bit 4  SD high at position 24, Philips 24-bit LSB
; Idle control registers PM_ADDR and LINE_CFG are local counters.
; No UIO outputs or control changes on the measured bus.

        LDI R3, 0
        LDI R2, 3
        LDI R1, 8
        WCTL LINE_CFG, R1
        LDI R1, 2
idle:   IN R0, UIO_IN
        AND R0, R1
        BNZ idle
align:  IN R0, UIO_IN
        AND R0, R1
        BZ align
        WAIT 4

; First sample 8..10 clocks after the WS transition. Verify the
; opposite clock level after each bit, before sampling the next one.
slot:   IN R0, UIO_IN
        XOR R0, R2
        LDI R1, 3
        AND R1, R0
        BNZ reject
        LDI R1, 4
        AND R0, R1
        SHF R0, RIGHT
        SHF R0, RIGHT
        OR R3, R0
        IN R0, UIO_IN
        LDI R1, 1
        AND R0, R1
        BNZ reject
        LDI R1, 14
        WCTL PM_ADDR, R1

; Positions 1..14 are ordinary payload in all three formats.
body:   IN R0, UIO_IN
        XOR R0, R2
        LDI R1, 3
        AND R0, R1
        BNZ reject
        WAIT 2
        IN R0, UIO_IN
        LDI R1, 1
        AND R0, R1
        BNZ reject
        RCTL R0, PM_ADDR
        SUB R0, R1
        WCTL PM_ADDR, R0
        BNZ body

; Position 15.
        IN R0, UIO_IN
        XOR R0, R2
        LDI R1, 3
        AND R1, R0
        BNZ reject
        LDI R1, 4
        AND R0, R1
        SHF R0, RIGHT
        OR R3, R0
        IN R0, UIO_IN
        LDI R1, 1
        AND R0, R1
        BNZ reject
        WAIT 2

; Position 16.
        IN R0, UIO_IN
        XOR R0, R2
        LDI R1, 3
        AND R1, R0
        BNZ reject
        LDI R1, 4
        AND R0, R1
        SHF R0, LEFT
        OR R3, R0
        IN R0, UIO_IN
        LDI R1, 1
        AND R0, R1
        BNZ reject
        LDI R1, 7
        WCTL PM_ADDR, R1
        NOP

; Positions 17..23.
extra:  IN R0, UIO_IN
        XOR R0, R2
        LDI R1, 3
        AND R1, R0
        BNZ reject
        LDI R1, 4
        AND R0, R1
        OR R3, R0
        IN R0, UIO_IN
        LDI R1, 1
        AND R0, R1
        BNZ reject
        RCTL R0, PM_ADDR
        SUB R0, R1
        WCTL PM_ADDR, R0
        BNZ extra

; Position 24.
        IN R0, UIO_IN
        XOR R0, R2
        LDI R1, 3
        AND R1, R0
        BNZ reject
        LDI R1, 4
        AND R0, R1
        SHF R0, LEFT
        SHF R0, LEFT
        OR R3, R0
        IN R0, UIO_IN
        LDI R1, 1
        AND R0, R1
        BNZ reject
        LDI R1, 6
        WCTL PM_ADDR, R1

; Positions 25..30 and 31 must all read zero on SD.
pad:    IN R0, UIO_IN
        XOR R0, R2
        LDI R1, 7
        AND R0, R1
        BNZ reject
        WAIT 2
        IN R0, UIO_IN
        LDI R1, 1
        AND R0, R1
        BNZ reject
        RCTL R0, PM_ADDR
        SUB R0, R1
        WCTL PM_ADDR, R0
        BNZ pad

        IN R0, UIO_IN
        XOR R0, R2
        LDI R1, 7
        AND R0, R1
        BNZ reject
        LDI R1, 2
        XOR R2, R1
        NOP
        IN R0, UIO_IN
        LDI R1, 1
        AND R0, R1
        BNZ reject
        RCTL R0, LINE_CFG
        SUB R0, R1
        WCTL LINE_CFG, R0
        BNZ slot

; An aligned MSB requires activity at 15 and silence thereafter.
; Philips requires a silent position 0 and an observable final bit
; at 16 or 24. Do not infer a width from trailing zeros alone.
        LDI R0, 1
        AND R0, R3
        BZ philips
        LDI R0, 3
        XOR R0, R3
        BNZ reject
        LDI R0, 3
        JMP report
philips:
        LDI R0, 16
        AND R0, R3
        BNZ wide
        LDI R0, 12
        AND R3, R0
        LDI R0, 8
        XOR R0, R3
        BNZ reject
        LDI R0, 1
        JMP report
wide:   LDI R0, 2
report: OUT UO_OUT, R0
reject: HALT
