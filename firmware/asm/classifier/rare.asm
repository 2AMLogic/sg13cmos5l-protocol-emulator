; rare.asm -- measuring engine, page 2: data, then code that runs less often
;
; Words 0 to 96 are the data front.asm names; gen_classifier.py puts them here.
.tables

; ---- a change 11 cycles after this one (low bytes): does it undo it? --------
; Scratch is rewound. In range means the high bytes agree too.
glitch: RCTL  R3, BUF_LO            ; next stamp's high byte; pointer on to its pins
        RCTL  R1, CRC_POLY
        RCTL  R1, CRC_POLY
        SUB   R3, R1
        MOV   R1, R0
        LDI   R2, 11
        ADD   R1, R2
        XOR   R1, R0
        AND   R1, R0
        LDI   R2, 0x80
        AND   R1, R2                ; did low byte + 11 carry?
        BZ    nocarry
        LDI   R2, 1
        SUB   R3, R2
nocarry:
        RCTL  R2, CRC_POLY
        RCTL  R2, CRC_POLY          ; pins and changes; scratch rewound again
        OR    R3, R3
        BNZ   nope
        MOV   R1, R2                ; undone: pins after = pins ^ changed
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        XOR   R1, R2
        LDI   R3, 0xF0
        AND   R1, R3
        RCTL  R2, BUF_HI
        AND   R2, R3
        SUB   R1, R2
        BNZ   nope
        RCTL  R1, BUF_LO            ; skip both
        LDI   R1, page(front, 2)
        WCTL  PM_PAGE, R1
        LDI   R1, at(front.wait)
        WCTL  RUN, R1
nope:   RCTL  R1, BUF_RLO           ; back to the start of that record
        LDI   R2, 0xFE
        AND   R1, R2
        WCTL  BUF_RLO, R1
        LDI   R1, page(front, 2)
        WCTL  PM_PAGE, R1
        LDI   R1, at(front.keep)
        WCTL  RUN, R1

; ---- the idle loop saw the time run on (R1 = LINE_CFG, R0:R2 = stamps apart) -
; The loop looks a little early or late: settle which wraps belong to this gap.
long:   LDI   R3, WRAPS
        WCTL  PM_ADDR, R3
        LDI   R3, 0x20
        AND   R3, R1
        BZ    early
        LDI   R3, 0xC0              ; last seen in the top half (or just short of it)
        AND   R3, R0
        RCTL  R1, PM_DATA_HI
        BNZ   settled
        LDI   R3, 1                 ; and now near the bottom: one more
        ADD   R1, R3
        JMP   settled
early:  LDI   R3, 0x3F
        AND   R3, R1
        RCTL  R1, PM_DATA_HI
        BNZ   settled
        LDI   R3, 0xFF              ; the wrap it saw had not quite come
        SUB   R3, R0
        BNZ   settled
        LDI   R3, 0xFF
        ADD   R1, R3
settled:
        LDI   R3, 0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3
        LDI   R3, page(front, 2)
        WCTL  PM_PAGE, R3
        LDI   R3, at(front.inrange)
        OR    R1, R1
        BZ    enter
        LDI   R3, 0xF8
        AND   R3, R1
        BNZ   huge
        SHF   R1, LEFT              ; 65,536 to 524,287 cycles
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        OR    R0, R1
        LDI   R3, 60                ; 88 - 28
        LDI   R1, at(front.lookup)
        WCTL  RUN, R1
huge:   LDI   R3, 124
        LDI   R1, at(front.gap)
        WCTL  RUN, R1
enter:  WCTL  RUN, R3

; ---- several wires: which moved most in the first 8 edges? ------------------
choose: LDI   R1, DONE              ; what was counted for one wire does not hold
        WCTL  PM_ADDR, R1
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R3, 1
wire:   LDI   R2, 0
        LDI   R0, LISTA
        WCTL  PM_ADDR, R0
edge:   RCTL  R1, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        AND   R1, R3
        BZ    still
        LDI   R1, 1
        ADD   R2, R1
still:  RCTL  R1, PM_ADDR
        LDI   R0, LISTA+8
        SUB   R1, R0
        BNZ   edge
        LDI   R0, BUSY
        WCTL  PM_ADDR, R0
        RCTL  R0, PM_DATA_HI
        SUB   R0, R2
        LDI   R1, 0x80
        AND   R0, R1
        BZ    less
        WCTL  PM_DATA_HI, R2
        WCTL  PM_DATA_LO, R3
less:   SHF   R3, LEFT
        LDI   R1, 0x10
        XOR   R1, R3
        BNZ   wire
        LDI   R1, page(look, 2)
        WCTL  PM_PAGE, R1
        LDI   R1, at(look.multi)
        WCTL  RUN, R1

; ---- a pulse of a ended: R2 its length, R0 whether a is high now ------------
pulse:  LDI   R3, 0x80
        LDI   R1, MA
        WCTL  PM_ADDR, R1
        RCTL  R1, PM_DATA_HI
        SUB   R1, R2
        AND   R1, R3
        BNZ   notmin
        WCTL  PM_DATA_HI, R2
        WCTL  PM_DATA_LO, R2
notmin: LDI   R1, LO
        OR    R0, R0
        BNZ   waslow
        LDI   R1, HI
waslow: WCTL  PM_ADDR, R1
        RCTL  R1, PM_DATA_HI
        SUB   R1, R2
        AND   R1, R3
        BZ    notmax
        WCTL  PM_DATA_HI, R2
        WCTL  PM_DATA_LO, R2
notmax: LDI   R1, TMP
        WCTL  PM_ADDR, R1
        RCTL  R3, PM_DATA_HI
        LDI   R1, page(look, 2)
        WCTL  PM_PAGE, R1
        LDI   R2, at(look.bump)
        LDI   R1, ROW+1
        WCTL  RUN, R2
