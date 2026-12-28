; decide.asm -- deciding engine, page 0: add up the tables, name the protocol
;
; Receives a row from look.asm, evaluates it (`on_chip.py`, `scores`) and, once
; one protocol leads all others and "unknown" by the limit (`decide`), posts its
; code to engine 0 and stops. Codes: uart 0x02, can 0x04, i2c 0x05, spi 0x06,
; ws2812 0x80, and 0xC0 for unknown after the last look.
;
; Pages 1 and 2: six one-wire tables each, 5 tests {address of the measurement,
; 127 - limit} and 32 leaves {c[5:3], a[4:0], b[4:0], c[2:0]}: a score for each of
; three protocols, with an offset so that none is negative. Page 3: nine tables of
; 4 tests and 16 leaves for several wires. Each page ends with a copy of its row.
; gen_classifier.py writes them and proves that no total leaves a signed byte.

.equ END     222    ; first address after the tables in every page
; page 3, after the tables: what differs between one wire and several
.equ ONE     222    ; {first page, leaves}, {row address, first table},
.equ SEVERAL 230    ;   {start of totals a and b, of c}, {limit, -}, 4 codes
.equ TOTALS  238    ; the three totals, twice over
.equ HEAD    244    ; {first byte of the message, ONE or SEVERAL}

        RCTL  R0, MBOX_DATA         ; started again: drop what the last run left unread
get:    RCTL  R0, MBOX_STATUS
        LDI   R1, 0x80
        AND   R0, R1
        BZ    get
        LDI   R0, 3
        WCTL  PM_PAGE, R0
        LDI   R0, HEAD
        WCTL  PM_ADDR, R0
        RCTL  R2, MBOX_DATA
        LDI   R1, SEVERAL
        LDI   R0, 0x10              ; 24 values for one wire, 8 for several
        AND   R0, R2
        BZ    which
        LDI   R1, ONE
which:  WCTL  PM_DATA_HI, R2
        WCTL  PM_DATA_LO, R1
        WCTL  PM_ADDR, R1
        RCTL  R0, PM_DATA_HI
        WCTL  UIO_DIR, R0           ; page
        RCTL  R0, PM_DATA_LO
        WCTL  LINE_CFG, R0          ; leaves per table
        RCTL  R3, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        WCTL  UIO_OD, R0            ; first table

; The row goes to pages 1 and 2, or to page 3 (and the unused end of page 0).
take:   RCTL  R0, MBOX_STATUS
        LDI   R1, 0x80
        AND   R0, R1
        BZ    take
        RCTL  R2, MBOX_DATA
        WCTL  PM_DATA_HI, R2
        RCTL  R1, UIO_DIR
        WCTL  PM_PAGE, R1
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_LO, R2
        LDI   R0, 3
        XOR   R1, R0
        WCTL  PM_PAGE, R1
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_LO, R2
        LDI   R0, 1
        ADD   R3, R0
        BNZ   take                  ; the row ends at address 255

        LDI   R0, 3
        WCTL  PM_PAGE, R0
        LDI   R0, HEAD
        WCTL  PM_ADDR, R0
        RCTL  R0, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        LDI   R1, 2
        ADD   R0, R1
        WCTL  PM_ADDR, R0
        RCTL  R2, UIO_DIR
        RCTL  R3, UIO_OD            ; R3 walks through the tables
        RCTL  R0, PM_DATA_HI
        WCTL  UIO_DIR, R0           ; total a
        WCTL  UIO_OD, R0            ; total b
        RCTL  R0, PM_DATA_LO
        WCTL  CRC_CFG, R0
        WCTL  CRC_POLY, R0
        WCTL  CRC_POLY, R0          ; second scratch byte: total c
        WCTL  PM_PAGE, R2

table:  LDI   R0, 0
        RCTL  R1, LINE_CFG
        LDI   R2, 16
        XOR   R1, R2
        BZ    test1                 ; 16 leaves: one test fewer
.tests 5
        ADD   R0, R3                ; the leaf
        WCTL  PM_ADDR, R0
        RCTL  R1, LINE_CFG
        ADD   R3, R1
        WCTL  CRC_CFG, R1
        WCTL  CRC_POLY, R3
        RCTL  R1, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        RCTL  R3, CRC_POLY
        LDI   R0, 7
        AND   R0, R2
        ADD   R3, R0
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        LDI   R0, 0x1F
        AND   R0, R1
        XOR   R1, R0
        SHF   R1, RIGHT
        SHF   R1, RIGHT
        ADD   R3, R1
        RCTL  R1, UIO_DIR
        ADD   R1, R0
        WCTL  UIO_DIR, R1
        RCTL  R1, UIO_OD
        ADD   R1, R2
        WCTL  UIO_OD, R1
        WCTL  CRC_CFG, R1
        RCTL  R2, CRC_POLY
        WCTL  CRC_POLY, R3
        MOV   R3, R2
        LDI   R1, END
        SUB   R2, R1
        BNZ   table
        RCTL  R0, PM_PAGE           ; page 1 done: page 2 from its start
        LDI   R1, 1
        SUB   R0, R1
        BNZ   added
        LDI   R1, 2
        WCTL  PM_PAGE, R1
        LDI   R3, 0
        JMP   table

; ---- does one lead 0 ("unknown") and both others by the limit? --------------
added:  LDI   R0, 3
        WCTL  PM_PAGE, R0
        LDI   R0, HEAD
        WCTL  PM_ADDR, R0
        RCTL  R0, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        LDI   R1, 3
        ADD   R0, R1
        WCTL  PM_ADDR, R0
        RCTL  R0, PM_DATA_HI
        WCTL  LINE_CFG, R0          ; the limit
        WCTL  CRC_CFG, R0
        RCTL  R3, CRC_POLY
        RCTL  R3, CRC_POLY
        LDI   R0, TOTALS
        WCTL  PM_ADDR, R0
total:  RCTL  R0, UIO_DIR
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        RCTL  R0, UIO_OD
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3
        RCTL  R0, PM_ADDR
        LDI   R1, TOTALS+6
        SUB   R0, R1
        BNZ   total
        LDI   R3, TOTALS
class:  WCTL  PM_ADDR, R3
        RCTL  R0, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        LDI   R2, 0x80
        AND   R2, R0
        BNZ   other
        RCTL  R1, LINE_CFG
        SUB   R0, R1                ; its total less the limit
        LDI   R2, 0x80
        AND   R2, R0
        BNZ   other
        RCTL  R1, PM_DATA_HI
        LDI   R2, 0x80
        AND   R2, R1
        BNZ   beats1                ; below 0: beaten already
        MOV   R2, R0
        SUB   R2, R1
        LDI   R1, 0x80
        AND   R2, R1
        BNZ   other
beats1: RCTL  R1, PM_DATA_LO
        RCTL  R1, PM_DATA_HI
        LDI   R2, 0x80
        AND   R2, R1
        BNZ   done
        SUB   R0, R1
        LDI   R1, 0x80
        AND   R0, R1
        BZ    done
other:  LDI   R1, 1
        ADD   R3, R1
        LDI   R1, TOTALS+3
        SUB   R1, R3
        BNZ   class
done:   LDI   R0, page(answer, 3)   ; R3 says which one, or none
        WCTL  PM_PAGE, R0
        LDI   R0, at(answer.answer)
        WCTL  RUN, R0
