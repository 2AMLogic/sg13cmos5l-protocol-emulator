; One passive SENT fast-channel frame on UIO0. No UIO drivers.
; UO high nibble 8 = status, 9..E = six data nibbles, F = wire CRC.
; Terminal UO is 1 (CRC good), 2 (CRC bad), 3 (timing error).
; Falling edges alone define symbol durations. No pause pulse expected.
;
; The 16-bit counter runs across serial loading. Subtract successive
; timestamps before decoding, so its initial phase and wrap do not matter.
; PM[255] holds {last counter low, last counter high}. PM[254] holds
; {clocks per tick minus 128, next symbol index}. Both are scratch.

        LDI R0, 254
        WCTL PM_ADDR, R0
        LDI R0, 0
        WCTL PM_DATA_HI, R0
        WCTL PM_DATA_LO, R0

; SAE J2716 recommended fast-channel CRC-4, seed 5, polynomial x4+x3+x2+1.
        LDI R3, 3
        WCTL CRC_CFG, R3
        LDI R0, 13
        WCTL CRC_POLY, R0
        WCTL CRC_CFG, R3
        LDI R0, 5
        WCTL CRC_STATE, R0

        LDI R1, 1
idle:   IN R0, UIO_IN
        AND R0, R1
        BZ idle
first:  IN R0, UIO_IN
        AND R0, R1
        BNZ first
        RCTL R0, CYC_LO
        RCTL R2, CYC_HI
; Ignore a brief low while the talker acquires the idle level.
; Keep the timestamp at the first falling edge, before qualifying it.
        WAIT 127
        IN R3, UIO_IN
        AND R3, R1
        BNZ first
        WCTL PM_DATA_HI, R0
        WCTL PM_DATA_LO, R2

; Require the wire to return high and fall again. Time out well before
; the low 15 bits of the counter could wrap over a single interval.
next:   LDI R1, 1
        LDI R2, 0
low:    IN R0, UIO_IN
        AND R0, R1
        BNZ high
        SUB R2, R1
        BNZ low
        JMP invalid
high:   LDI R2, 0
        LDI R3, 8
poll:   IN R0, UIO_IN
        AND R0, R1
        BZ edge
        SUB R2, R1
        BNZ poll
        SUB R3, R1
        BNZ poll
        JMP invalid

; Form elapsed = R1 * 128 + R0. Seven-bit low limbs let bit 7
; signal a borrow even on a core without a carry-conditional branch.
edge:   RCTL R0, CYC_LO
        RCTL R1, CYC_HI
        WAIT 127
        IN R2, UIO_IN
        LDI R3, 1
        AND R2, R3
        BNZ invalid
        LDI R2, 255
        WCTL PM_ADDR, R2
        RCTL R2, PM_DATA_HI
        RCTL R3, PM_DATA_LO
        SUB R1, R3
        LDI R3, 255
        WCTL PM_ADDR, R3
        WCTL PM_DATA_HI, R0
        RCTL R3, CYC_HI
        WCTL PM_DATA_LO, R3
        SHF R1, LEFT
        LDI R3, 128
        AND R3, R0
        BZ old
        LDI R3, 1
        ADD R1, R3
old:    LDI R3, 128
        AND R3, R2
        BZ diff
        LDI R3, 1
        SUB R1, R3
diff:   LDI R3, 127
        AND R0, R3
        AND R2, R3
        SUB R0, R2
        LDI R3, 128
        AND R3, R0
        BZ norm
        LDI R3, 127
        AND R0, R3
        LDI R3, 1
        SUB R1, R3

; Add half of the divisor for nearest-integer decoding. The first
; interval is divided by 56. Later intervals use the measured tick.
norm:   LDI R2, 254
        WCTL PM_ADDR, R2
        RCTL R2, PM_DATA_HI
        LDI R3, 28
        OR R2, R2
        BZ round
        MOV R3, R2
        SHF R3, RIGHT
        LDI R2, 64
        ADD R3, R2
round:  ADD R0, R3
        LDI R3, 128
        AND R3, R0
        BZ choose
        LDI R3, 127
        AND R0, R3
        LDI R3, 1
        ADD R1, R3
choose: OR R2, R2
        BNZ symbol

; Calibration. Remove 128 * 56 clocks, then count remaining groups
; of 56 clocks. Accept 135..165 clocks per tick around nominal 150.
        LDI R3, 56
        SUB R1, R3
        LDI R3, 128
        AND R3, R1
        BNZ invalid
cal:    LDI R3, 56
        SUB R0, R3
        LDI R3, 128
        AND R3, R0
        BZ more
        LDI R3, 127
        AND R0, R3
        LDI R3, 1
        SUB R1, R3
        LDI R3, 128
        AND R3, R1
        BNZ calibrated
more:   LDI R3, 1
        ADD R2, R3
        LDI R3, 38
        XOR R3, R2
        BZ invalid
        JMP cal
calibrated:
        MOV R0, R2
        LDI R3, 7
        SUB R0, R3
        LDI R3, 128
        AND R0, R3
        BNZ invalid
        WCTL PM_DATA_HI, R2
        LDI R3, 1
        WCTL PM_DATA_LO, R3
        JMP next

; Subtract one measured tick at a time. Start at -12 so that
; subtracting 12..27 whole ticks leaves the recovered nibble.
symbol: LDI R2, 244
divide: RCTL R3, PM_DATA_HI
        SUB R0, R3
        LDI R3, 128
        AND R3, R0
        BZ upper
        LDI R3, 127
        AND R0, R3
        LDI R3, 1
        SUB R1, R3
upper:  LDI R3, 1
        SUB R1, R3
        LDI R3, 128
        AND R3, R1
        BNZ got
        LDI R3, 1
        ADD R2, R3
        LDI R3, 16
        XOR R3, R2
        BZ invalid
        JMP divide
got:    LDI R3, 240
        AND R3, R2
        BNZ invalid

; Advance the scratch counter and tag this nibble with its position.
        RCTL R0, PM_DATA_HI
        RCTL R1, PM_DATA_LO
        LDI R3, 254
        WCTL PM_ADDR, R3
        WCTL PM_DATA_HI, R0
        LDI R3, 1
        ADD R1, R3
        WCTL PM_DATA_LO, R1
        LDI R3, 2
        SUB R1, R3
        MOV R0, R1
        SHF R0, LEFT
        SHF R0, LEFT
        SHF R0, LEFT
        SHF R0, LEFT
        LDI R3, 128
        OR R0, R3
        OR R0, R2
        OUT UO_OUT, R0
        OR R1, R1
        BZ next

; Exclude status. Each data nibble advances the LFSR by four zero
; bits then XORs in the nibble. On the last pass the XOR compares
; the transmitted CRC with the remainder after four final zero bits.
        LDI R0, 0
        WCTL CRC_BIT, R0
        WCTL CRC_BIT, R0
        WCTL CRC_BIT, R0
        WCTL CRC_BIT, R0
        LDI R3, 3
        WCTL CRC_CFG, R3
        RCTL R0, CRC_STATE
        XOR R0, R2
        LDI R2, 7
        SUB R1, R2
        BZ verdict
        WCTL CRC_CFG, R3
        WCTL CRC_STATE, R0
        JMP next
verdict:
        OR R0, R0
        BNZ bad
        LDI R0, 1
        OUT UO_OUT, R0
        HALT
bad:    LDI R0, 2
        OUT UO_OUT, R0
        HALT
invalid:
        LDI R0, 3
        OUT UO_OUT, R0
        HALT
