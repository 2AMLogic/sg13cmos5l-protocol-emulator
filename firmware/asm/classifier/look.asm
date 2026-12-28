; look.asm -- measuring engine, page 1: the measurements, and sending them
;
; `on_chip.py` row_single and row_multi are the exact models. The row is brought
; up to date from the first list entry not counted yet; when the shortest gap has
; changed, from the start. That is the replay: it needs no signal, only the list.

; R0 = R1 = list length i
look:   RCTL  R1, CRC_CFG
        MOV   R0, R1
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        ADD   R0, R1
        LDI   R2, 1
        ADD   R0, R2
        LDI   R1, NEXT              ; next look at i + i/8 + 1
        WCTL  PM_ADDR, R1
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        RCTL  R0, PM_DATA_HI        ; SEEN
        MOV   R1, R0
        SUB   R1, R2
        AND   R1, R0
        BNZ   multi

; ---- one wire: scratch = M-1, pin mask, M-1, pin mask -----------------------
single: SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R0, LEFT
        LDI   R1, M
        WCTL  PM_ADDR, R1
        RCTL  R1, PM_DATA_HI
        SUB   R1, R2
        WCTL  CRC_POLY, R1
        WCTL  CRC_POLY, R0
        WCTL  CRC_POLY, R1
        WCTL  CRC_POLY, R0
        LDI   R0, 0
; ---- both: carry on after entry DONE, or clear everything and start again ----
begin:  LDI   R3, DONE
        WCTL  PM_ADDR, R3
        RCTL  R3, PM_DATA_HI
        OR    R3, R3
        BNZ   resume
        LDI   R1, ROW+1
        WCTL  PM_ADDR, R1
        WCTL  PM_DATA_HI, R3
clear:  WCTL  PM_DATA_LO, R3
        RCTL  R1, PM_ADDR
        LDI   R2, MA
        SUB   R1, R2
        BNZ   clear
        LDI   R1, 126
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
resume: LDI   R1, LISTA
        ADD   R3, R1
        OR    R0, R0
        BNZ   wires
; ---- one wire, one entry ----------------------------------------------------
count:  WCTL  PM_ADDR, R3
        RCTL  R0, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        RCTL  R2, CRC_POLY
        SUB   R0, R2                ; r = gap - M + 1
        LDI   R2, 0xE0
        AND   R2, R0
        MOV   R2, R0
        BZ    inside
        LDI   R2, 31
inside: WCTL  PM_ADDR, R2
        RCTL  R2, CRC_POLY
        AND   R2, R1                ; is the wire high now?
        LDI   R1, 3
        WCTL  PM_PAGE, R1
        RCTL  R2, PM_DATA_HI        ; histogram address for a low pulse
        LDI   R1, 2
        WCTL  PM_PAGE, R1
        BZ    fell
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        LDI   R1, 1
        ADD   R2, R1
        WCTL  PM_DATA_HI, R2
        WCTL  PM_DATA_LO, R2
        LDI   R1, ROW+1
        JMP   longer
fell:   LDI   R1, 9                 ; and for a high one
        ADD   R2, R1
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        LDI   R1, 1
        ADD   R2, R1
        WCTL  PM_DATA_HI, R2
        WCTL  PM_DATA_LO, R2
        LDI   R1, ROW+2
longer: WCTL  PM_ADDR, R1
        RCTL  R2, PM_DATA_HI
        SUB   R2, R0
        LDI   R1, 0x80
        AND   R2, R1
        BZ    counted
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
counted:
        LDI   R1, 1
        ADD   R3, R1
        RCTL  R1, CRC_CFG
        LDI   R2, LISTA
        ADD   R1, R2
        SUB   R1, R3
        BNZ   count
        LDI   R1, 0xFF
        ADD   R3, R1
        WCTL  PM_ADDR, R3           ; the last edge again: its level
        RCTL  R0, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        RCTL  R1, CRC_POLY
        RCTL  R1, CRC_POLY
        AND   R0, R1
        BZ    islow
        LDI   R0, 1
islow:  LDI   R1, ROW+3
        WCTL  PM_ADDR, R1
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R3, ROW+23
        JMP   send

; ---- several wires, last word of the row: how many moved -----------------------
howmany:
        LDI   R1, SEEN
        WCTL  PM_ADDR, R1
        RCTL  R1, PM_DATA_HI
        LDI   R0, 0
        LDI   R2, 0xFF
again:  MOV   R3, R1                ; drop the lowest bit set, count it
        ADD   R3, R2
        SUB   R0, R2
        AND   R1, R3
        BNZ   again
        LDI   R1, ROW+6
        WCTL  PM_ADDR, R1
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R3, ROW+8

; ---- send ROW up to address R3: first the count, bit 7 set on the last look --
; One value more than the row: engine 3 leaves it unread until it has decided.
send:   LDI   R1, DONE
        WCTL  PM_ADDR, R1
        RCTL  R0, CRC_CFG
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        RCTL  R0, BUF_RLO           ; n = records read, at most 127
        SHF   R0, RIGHT
        RCTL  R1, BUF_RHI
        OR    R1, R1
        BZ    few
        LDI   R0, 127
few:    LDI   R1, ROW
        WCTL  PM_ADDR, R1
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        WCTL  PM_ADDR, R1
        MOV   R0, R3
        SUB   R0, R1
        RCTL  R1, CRC_CFG
        LDI   R2, LIST
        SUB   R1, R2
        BNZ   byte
        LDI   R1, 0x80
        OR    R0, R1
byte:   RCTL  R1, MBOX_STATUS
        LDI   R2, 0x08
        AND   R1, R2
        BNZ   byte
        WCTL  MBOX_DATA, R0
        RCTL  R1, PM_ADDR
        SUB   R1, R3
        BZ    sent
        RCTL  R0, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        JMP   byte
sent:   RCTL  R0, CRC_CFG
        WCTL  CRC_CFG, R0           ; rewind the scratch bytes
        LDI   R1, LIST
        SUB   R0, R1
        BZ    stop
        LDI   R1, page(front, 2)
        WCTL  PM_PAGE, R1
        LDI   R1, at(front.wait)
        WCTL  RUN, R1
stop:   HALT

; ---- several wires ----------------------------------------------------------
multi:  LDI   R1, BUSY
        WCTL  PM_ADDR, R1
        RCTL  R0, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        OR    R0, R0
        BNZ   chosen
        LDI   R1, page(rare, 2)
        WCTL  PM_PAGE, R1
        LDI   R1, at(rare.choose)
        WCTL  RUN, R1
chosen: WCTL  CRC_POLY, R0          ; scratch = a, a<<4, a, a<<4
        MOV   R1, R0
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        SHF   R1, LEFT
        WCTL  CRC_POLY, R1
        WCTL  CRC_POLY, R0
        WCTL  CRC_POLY, R1
        JMP   begin                 ; R0 is not 0
wires:  WCTL  PM_ADDR, R3
        RCTL  R1, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        LDI   R2, GAP
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        SUB   R2, R1
        WCTL  PM_DATA_HI, R1
        LDI   R1, 0x80
        AND   R1, R2
        BZ    shorter
        WCTL  PM_DATA_LO, R1
shorter:
        RCTL  R1, CRC_POLY
        AND   R1, R0
        RCTL  R2, CRC_POLY
        BNZ   isa
        AND   R2, R0                ; another wire moved: is a high?
        LDI   R1, ROW+2
        BNZ   bump
        LDI   R1, ROW+3
bump:   WCTL  PM_ADDR, R1
        RCTL  R1, PM_DATA_HI
        LDI   R2, 1
        ADD   R1, R2
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
        ADD   R3, R2
        RCTL  R1, CRC_CFG
        LDI   R2, LISTA
        ADD   R1, R2
        SUB   R1, R3
        BNZ   wires
        LDI   R1, page(front, 2)
        WCTL  PM_PAGE, R1
        LDI   R1, at(front.finish)
        WCTL  RUN, R1
isa:    AND   R0, R2                ; R0: a is high now
        LDI   R1, TMP
        WCTL  PM_ADDR, R1
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3        ; then PM_ADDR is GAP
        RCTL  R2, PM_DATA_HI
        LDI   R1, 0
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
        LDI   R1, ROW+1
        WCTL  PM_ADDR, R1
        RCTL  R1, PM_DATA_HI
        OR    R1, R1
        LDI   R1, ROW+1
        BZ    bump                  ; a's first edge ends no pulse
        LDI   R1, page(rare, 2)
        WCTL  PM_PAGE, R1
        LDI   R1, at(rare.pulse)
        WCTL  RUN, R1
