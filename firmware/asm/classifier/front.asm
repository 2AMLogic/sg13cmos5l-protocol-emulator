; front.asm -- measuring engine, page 0: turn buffered edges into a list
;
; Reads the records edge_capture.asm stores (DR 0037 buffer) and keeps a list of
; edges in its own memory: how long since the edge before, what the pins are
; now, which changed. `verification/classifier/on_chip.py` (`front_end`) is the
; exact model. When a look is due and the deciding engine is free, page `look`
; works out the measurements and sends them.
;
; Kept in registers a program has anyway (this engine owns no pins):
;   UIO_DIR, UIO_OD  stamp of the last kept edge, low and high byte
;   CRC_CFG          number of kept edges, i. Writing it also rewinds CRC_POLY
;   CRC_POLY         four bytes read and written in turn, used as scratch
;   LINE_CFG         [5:0] top bits of the time since the last kept edge when the
;                    idle loop last looked, [6] the counter has wrapped since

; Data page 2: the row to send, variables, the list. Data page 3: tables. The
; tables and starting values come from firmware/tools/gen_classifier.py. Gaps
; are kept as log8 - 28, so that every difference fits a signed byte.
.equ MA      0      ; several wires: shortest pulse of wire a
.equ LO      1      ; its longest low pulse,
.equ HI      2      ; its longest high one
.equ TMP     3
.equ GAP     4      ; longest gap since a last moved
.equ ROW     5      ; high bytes: the measurements, in on_chip.py's order
.equ M       27     ; the shortest gap: also the last measurement for one wire
.equ DONE    28     ; list entries already counted in the row
.equ WRAPS   29     ; counter wraps since the last kept edge
.equ NEXT    30     ; list length at which the next look is due
.equ SEEN    31     ; wires that have moved
.equ BUSY    32     ; {edges, mask} of the busiest wire, a; mask 0 until chosen
.equ LISTA   33     ; {gap before, pins[7:4] and changed[3:0]}
.equ LIST    64

start:  LDI   R0, 2
        WCTL  PM_PAGE, R0
        LDI   R0, 0
        WCTL  CRC_CFG, R0
        WCTL  LINE_CFG, R0
        WCTL  BUF_RLO, R0
        WCTL  BUF_RHI, R0

; ---- next record: is the write pointer past a whole one? --------------------
wait:   RCTL  R0, BUF_WLO
        LDI   R1, 0xFE
        AND   R0, R1
        RCTL  R1, BUF_RLO
        SUB   R0, R1
        BNZ   ready
        RCTL  R0, BUF_WHI
        RCTL  R1, BUF_RHI
        SUB   R0, R1
        BNZ   ready
; Nothing yet: follow the time since the last kept edge past the counter's range.
        RCTL  R0, CYC_LO
        RCTL  R0, CYC_HI
        RCTL  R1, UIO_OD
        SUB   R0, R1
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        RCTL  R1, LINE_CFG
        LDI   R2, 0x20
        AND   R2, R1
        BZ    nowrap
        LDI   R2, 0x20
        AND   R2, R0
        BNZ   nowrap
        LDI   R2, WRAPS
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        LDI   R3, 15
        SUB   R3, R2
        BZ    capped
        LDI   R3, 1
        ADD   R2, R3
        WCTL  PM_DATA_HI, R2
        WCTL  PM_DATA_LO, R2
capped: LDI   R1, 0x40
nowrap: LDI   R2, 0x40
        AND   R1, R2
        OR    R0, R1
        WCTL  LINE_CFG, R0
; ---- is a look due, and is the deciding engine free? ------------------------
due:    RCTL  R1, CRC_CFG           ; a full list is always due
        LDI   R0, LIST
        SUB   R1, R0
        BZ    ask
        LDI   R0, NEXT
        WCTL  PM_ADDR, R0
        RCTL  R0, PM_DATA_HI
        RCTL  R1, CRC_CFG
        SUB   R1, R0
        LDI   R2, 0x80
        AND   R1, R2
        BNZ   wait
ask:    RCTL  R0, MBOX_STATUS
        LDI   R1, 0x08              ; engine 3 leaves its last byte unread while it works
        AND   R0, R1
        BNZ   busy
        LDI   R0, page(look, 2)
        WCTL  PM_PAGE, R0
        LDI   R0, at(look.look)
        WCTL  RUN, R0
busy:   RCTL  R0, CRC_CFG           ; a full list has to wait for its last look
        LDI   R1, LIST
        SUB   R0, R1
        BZ    due
        JMP   wait

; ---- one record: stamp, then pins and changes -------------------------------
ready:  RCTL  R0, BUF_HI
        RCTL  R1, BUF_LO
        WCTL  CRC_POLY, R0
        WCTL  CRC_POLY, R1
        LDI   R3, 0xF0
        RCTL  R2, BUF_HI
        RCTL  R1, BUF_LO
        AND   R2, R3
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        OR    R2, R1
        WCTL  CRC_POLY, R2
        WCTL  CRC_POLY, R2          ; scratch = stamp low, stamp high, pins, pins
; An edge that undoes this one 11 cycles later would be in the buffer 32 cycles
; after the stamp. If it is there, both are a glitch.
settle: RCTL  R1, CYC_LO
        SUB   R1, R0
        LDI   R3, 0xE0
        AND   R1, R3
        BZ    settle
        RCTL  R1, BUF_WLO
        LDI   R3, 0xFE
        AND   R1, R3
        RCTL  R3, BUF_RLO
        SUB   R1, R3
        BNZ   more
        RCTL  R1, BUF_WHI
        RCTL  R3, BUF_RHI
        SUB   R1, R3
        BZ    keep
more:   RCTL  R1, BUF_HI
        SUB   R1, R0
        LDI   R3, 11
        SUB   R1, R3
        BNZ   keep
        LDI   R1, page(rare, 2)
        WCTL  PM_PAGE, R1
        LDI   R1, at(rare.glitch)
        WCTL  RUN, R1

; ---- keep it: time since the last kept edge, R0 high and R2 low -------------
keep:   RCTL  R0, CRC_POLY
        RCTL  R1, UIO_DIR
        WCTL  UIO_DIR, R0
        MOV   R2, R0
        SUB   R2, R1
        XOR   R0, R1
        LDI   R3, 0x80
        AND   R0, R3
        BNZ   differ
        AND   R3, R2
        JMP   borrow
differ: AND   R3, R1
borrow: RCTL  R0, CRC_POLY
        RCTL  R1, UIO_OD
        WCTL  UIO_OD, R0
        SUB   R0, R1
        OR    R3, R3
        BZ    nobor
        LDI   R1, 0xFF
        ADD   R0, R1
nobor:  RCTL  R1, CRC_CFG
        OR    R1, R1
        BZ    first
        RCTL  R1, LINE_CFG
        LDI   R3, 0x60
        AND   R3, R1
        BZ    inrange
        LDI   R3, page(rare, 2)
        WCTL  PM_PAGE, R3
        LDI   R3, at(rare.long)
        WCTL  RUN, R3

; ---- log8 of R0:R2, less 28, into R3 --------------------------------------------------
inrange:
        OR    R0, R0
        BZ    byte
        LDI   R1, 0xF8
        AND   R1, R0
        BNZ   mid
        SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        OR    R0, R2
        LDI   R3, 252              ; 24 - 28
        JMP   lookup
mid:    LDI   R1, 0xC0
        AND   R1, R0
        BNZ   top
        SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        OR    R0, R2
        LDI   R3, 20
        JMP   lookup
top:    LDI   R3, 36
lookup: LDI   R1, 3
        WCTL  PM_PAGE, R1
        WCTL  PM_ADDR, R0
        RCTL  R1, PM_DATA_HI
        ADD   R3, R1
        JMP   gap
byte:   LDI   R1, 3
        WCTL  PM_PAGE, R1
        WCTL  PM_ADDR, R2
        RCTL  R3, PM_DATA_HI
        RCTL  R3, PM_DATA_LO
gap:    LDI   R1, 2
        WCTL  PM_PAGE, R1
; ---- follow the shortest gap when it drops by 2 or more ---------------------
        LDI   R1, M
        WCTL  PM_ADDR, R1
        RCTL  R1, PM_DATA_HI
        SUB   R1, R3
        LDI   R2, 2
        SUB   R1, R2
        LDI   R2, 0x80
        AND   R1, R2
        BNZ   store
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3
        LDI   R1, 0                 ; DONE = 0: count the whole list again
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
        JMP   store
first:  LDI   R3, WRAPS
        WCTL  PM_ADDR, R3
        LDI   R3, 0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3
; ---- add it to the list; R3 is its log8 -------------------------------------
store:  RCTL  R1, CRC_CFG
        LDI   R2, LISTA
        ADD   R1, R2
        WCTL  PM_ADDR, R1
        WCTL  PM_DATA_HI, R3
        RCTL  R2, CRC_POLY
        WCTL  PM_DATA_LO, R2
        LDI   R1, SEEN
        WCTL  PM_ADDR, R1
        RCTL  R1, PM_DATA_HI
        LDI   R3, 0x0F
        AND   R2, R3
        OR    R2, R1
        WCTL  PM_DATA_HI, R2
        WCTL  PM_DATA_LO, R2
        RCTL  R1, CRC_CFG
        LDI   R2, 1
        ADD   R1, R2
        WCTL  CRC_CFG, R1
        LDI   R2, 0
        WCTL  LINE_CFG, R2
        JMP   due

; ---- several wires, last step: a's longest pulses over its shortest ---------
finish: LDI   R0, MA                ; MA, LO, HI
        WCTL  PM_ADDR, R0
        RCTL  R2, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        RCTL  R0, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        RCTL  R3, PM_DATA_HI
        LDI   R1, ROW+4
        WCTL  PM_ADDR, R1
        LDI   R1, 0x80
        SUB   R0, R2
        AND   R1, R0
        BZ    lofine
        LDI   R0, 0
lofine: WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R1, 0x80
        SUB   R3, R2
        AND   R1, R3
        BZ    hifine
        LDI   R3, 0
hifine: WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3
        LDI   R1, page(look, 2)
        WCTL  PM_PAGE, R1
        LDI   R1, at(look.howmany)
        WCTL  RUN, R1
