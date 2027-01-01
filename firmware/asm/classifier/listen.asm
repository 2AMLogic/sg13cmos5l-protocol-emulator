; listen.asm -- engine 0: name what is on the wires, again after every pause
;
; UO_OUT[2:0]: 0 no answer yet, 2 uart, 3 ws2812, 4 can, 5 i2c, 6 spi, 7 unknown.
; After about 17 ms without an edge the name is dropped and the three classifier
; engines start over. Starting an engine again does not reset its memory, so the
; measuring engine's variables (front.asm) are set back first.
;
; R2 = pins at the last change, R3 and PM_ADDR = low and high byte of the
; number of quiet passes since.
start:  LDI   R0, 0
        OUT   UO_OUT, R0
        LDI   R1, 0x21              ; only engine 0 runs; engine 2 is the target
        WCTL  ENG_CTRL, R1
        LDI   R1, 2                 ; page 2 of its memory, while it is stopped
        WCTL  PM_PAGE, R1
        LDI   R1, LISTA
        LDI   R2, 1
        WCTL  PM_DATA_HI, R0
clear:  SUB   R1, R2
        WCTL  PM_ADDR, R1
        WCTL  SEC_PM_LO, R0
        BNZ   clear
        LDI   R1, M
        WCTL  PM_ADDR, R1
        LDI   R1, FIRST_M
        WCTL  PM_DATA_HI, R1
        WCTL  SEC_PM_LO, R0
        LDI   R1, NEXT
        WCTL  PM_ADDR, R1
        LDI   R1, FIRST_LOOK
        WCTL  PM_DATA_HI, R1
        WCTL  SEC_PM_LO, R0

        LDI   R0, 0x20              ; buffer: engine 0 writes, only to rewind it
        WCTL  BUF_CFG, R0
        LDI   R0, 0
        WCTL  BUF_WLO, R0
        WCTL  BUF_WHI, R0
        LDI   R0, 0x21              ; engine 1 writes, engine 2 reads
        WCTL  BUF_CFG, R0
        RCTL  R0, MBOX_DATA         ; an old answer
        IN    R2, UIO_IN
        LDI   R0, 0x0F
        WCTL  ENG_CTRL, R0
first:  IN    R0, UIO_IN
        XOR   R0, R2
        BZ    first

moved:  IN    R2, UIO_IN
        LDI   R3, 0
        WCTL  PM_ADDR, R3
loop:   RCTL  R0, MBOX_STATUS
        LDI   R1, 0x80
        AND   R0, R1
        BNZ   answer
        IN    R0, UIO_IN
        XOR   R0, R2
        BNZ   moved
        LDI   R1, 1
        ADD   R3, R1
        BNZ   loop
        RCTL  R0, PM_ADDR
        ADD   R0, R1
        WCTL  PM_ADDR, R0
        BNZ   loop
        JMP   start

answer: RCTL  R0, MBOX_DATA
        LDI   R1, 0x40
        AND   R1, R0
        BNZ   unk
        LDI   R1, 0x80
        AND   R1, R0
        BZ    put
        LDI   R0, 3
        JMP   put
unk:    LDI   R0, 7
put:    OUT   UO_OUT, R0
        JMP   loop
