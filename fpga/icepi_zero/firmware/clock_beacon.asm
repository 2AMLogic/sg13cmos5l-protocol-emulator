; clock_beacon.asm -- toggles UO_OUT[0] at a fixed number of its own clock cycles
; (about 10 ms), so that the other board's event log can time this board's clock.
        LDI   R0, 0x00
        LDI   R1, 0x01
beat:
        XOR   R0, R1
        OUT   UO_OUT, R0
        LDI   R2, 8
outer:
        LDI   R3, 240
inner:
        WAIT  255
        SUB   R3, R1
        BNZ   inner
        SUB   R2, R1
        BNZ   outer
        JMP   beat
