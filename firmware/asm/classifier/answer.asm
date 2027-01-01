; answer.asm -- deciding engine, page 3: post the answer or ask for the next row
;
; R3 = TOTALS + number of the protocol, 3 for none. The rest of the page is data.
answer: LDI   R1, HEAD
        WCTL  PM_ADDR, R1
        RCTL  R0, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        ADD   R1, R3
        LDI   R2, TOTALS
        SUB   R1, R2
        LDI   R2, 4
        ADD   R1, R2
        WCTL  PM_ADDR, R1
        RCTL  R2, PM_DATA_HI        ; its code
        LDI   R1, 0x40
        AND   R1, R2
        BZ    post
        LDI   R1, 0x80              ; unknown: only an answer after the last look
        AND   R1, R0
        BNZ   post
        RCTL  R0, MBOX_DATA         ; free for the next row
        LDI   R1, page(decide, 0)
        WCTL  PM_PAGE, R1
        LDI   R1, at(decide.get)
        WCTL  RUN, R1
post:   WCTL  MBOX_DATA, R2
        HALT
.tables
