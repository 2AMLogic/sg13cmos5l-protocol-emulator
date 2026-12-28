; 1 MHz square wave on uo_out[0]: 25 cycles between edges at 50 MHz
        LDI   R0, 0
        LDI   R1, 1
loop:
.cyclesec half_period
        XOR   R0, R1            ; 1   flip bit 0
        OUT   UO_OUT, R0        ; 1   the pin moves one cycle later
        WAIT  21                ; 22  (immediate + 1)
        JMP   loop              ; 1
.endcyclesec
