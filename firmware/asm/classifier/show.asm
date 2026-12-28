; show.asm -- engine 0: start the classifier, put its answer on the output pins
;
; UO_OUT stays 0 until engine 3 answers, then holds the code (decide.asm).
        LDI   R0, 0x21              ; buffer: engine 1 writes, engine 2 reads
        WCTL  BUF_CFG, R0
        LDI   R0, 0x0F
        WCTL  ENG_CTRL, R0
wait:   RCTL  R0, MBOX_STATUS
        LDI   R1, 0x80
        AND   R0, R1
        BZ    wait
        RCTL  R0, MBOX_DATA
        OUT   UO_OUT, R0
        HALT
