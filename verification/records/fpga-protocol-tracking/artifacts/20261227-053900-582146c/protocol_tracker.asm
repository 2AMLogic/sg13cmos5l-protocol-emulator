; Engine 0 protocol tracker: restart the classifier after every verdict and change
; the announced name only after 4 matching names in a row. 'unknown' (0xC0) neither
; counts nor resets. After 3 in a row against the current name it is dropped.
; UO_OUT[2:0],[7] = accepted name (0 = none), [3] toggles on accept, [6] toggles on reject.
start:
        LDI   R3, 0x00
        LDI   R2, 0x00
        OUT   UO_OUT, R3
w0:
        LDI   R1, 0x10              ; stop Engine 1
        WCTL  ENG_CTRL, R1
        LDI   R1, 0x12              ; start it again from PC 0
        WCTL  ENG_CTRL, R1
p0:
        RCTL  R0, MBOX_STATUS
        LDI   R1, 0x80
        AND   R0, R1
        BZ    p0
        RCTL  R0, MBOX_DATA
        LDI   R1, 0xC0
        SUB   R1, R0
        BZ    w0                    ; unknown: no evidence
fresh:
        MOV   R2, R0
        JMP   w1
w1:
        LDI   R1, 0x10              ; stop Engine 1
        WCTL  ENG_CTRL, R1
        LDI   R1, 0x12              ; start it again from PC 0
        WCTL  ENG_CTRL, R1
p1:
        RCTL  R0, MBOX_STATUS
        LDI   R1, 0x80
        AND   R0, R1
        BZ    p1
        RCTL  R0, MBOX_DATA
        LDI   R1, 0xC0
        SUB   R1, R0
        BZ    w1                    ; unknown: no evidence
        MOV   R1, R0
        SUB   R1, R2
        BZ    m1
        JMP   fresh
m1:
        JMP   w2
w2:
        LDI   R1, 0x10              ; stop Engine 1
        WCTL  ENG_CTRL, R1
        LDI   R1, 0x12              ; start it again from PC 0
        WCTL  ENG_CTRL, R1
p2:
        RCTL  R0, MBOX_STATUS
        LDI   R1, 0x80
        AND   R0, R1
        BZ    p2
        RCTL  R0, MBOX_DATA
        LDI   R1, 0xC0
        SUB   R1, R0
        BZ    w2                    ; unknown: no evidence
        MOV   R1, R0
        SUB   R1, R2
        BZ    m2
        JMP   fresh
m2:
        LDI   R1, 0x87              ; is a name shown, and is it another one?
        AND   R1, R3
        BZ    w3
        SUB   R1, R2
        BZ    w3
        LDI   R1, 0x48              ; drop the name, keep the strobes
        AND   R3, R1
        LDI   R1, 0x40
        XOR   R3, R1
        OUT   UO_OUT, R3            ; REJECTED
        JMP   w3
w3:
        LDI   R1, 0x10              ; stop Engine 1
        WCTL  ENG_CTRL, R1
        LDI   R1, 0x12              ; start it again from PC 0
        WCTL  ENG_CTRL, R1
p3:
        RCTL  R0, MBOX_STATUS
        LDI   R1, 0x80
        AND   R0, R1
        BZ    p3
        RCTL  R0, MBOX_DATA
        LDI   R1, 0xC0
        SUB   R1, R0
        BZ    w3                    ; unknown: no evidence
        MOV   R1, R0
        SUB   R1, R2
        BZ    m3
        JMP   fresh
m3:
        LDI   R1, 0x87
        AND   R1, R3
        SUB   R1, R2
        BZ    same
        LDI   R1, 0x48
        AND   R3, R1
        LDI   R1, 0x08
        XOR   R3, R1
        OR    R3, R2
        OUT   UO_OUT, R3            ; ACCEPTED
same:
        JMP   w3
