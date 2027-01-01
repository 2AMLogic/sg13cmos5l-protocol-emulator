; Engine 0. Engine 1 logs edges in the shared ring while Engine 2 classifies.
; The read pointer starts at word zero. No pin on the observed bus is driven.
; Bound the entire burst to less than 384 edges, before the 512-edge ring can lap.
        LDI   R0, 0x01
        WCTL  BUF_CFG, R0
        LDI   R0, 0x07
        WCTL  ENG_CTRL, R0
        IN    R3, UIO_IN

listen: RCTL  R0, BUF_WLO
        RCTL  R0, BUF_WHI
        LDI   R1, 3
        SUB   R0, R1
        BZ    full
        RCTL  R0, MBOX_STATUS
        LDI   R1, 0x80
        AND   R0, R1
        BZ    listen
        RCTL  R0, MBOX_DATA
        OUT   UO_OUT, R0           ; protocol verdict before replay
        LDI   R1, 0xC0
        SUB   R0, R1
        BZ    stop
        OUT   UO_OUT, R3           ; sampled idle level
        LDI   R2, 0xA5
        LDI   R3, 0x5A

poll:   RCTL  R0, BUF_WLO         ; snapshot pointer, round down to whole pairs
        RCTL  R1, BUF_WHI
        LDI   R2, 3
        SUB   R1, R2
        BZ    full
        LDI   R2, 0xFE
        AND   R0, R2
        RCTL  R1, BUF_RLO
        SUB   R0, R1
        BNZ   ready
        RCTL  R0, BUF_WHI
        RCTL  R1, BUF_RHI
        SUB   R0, R1
        BZ    poll

ready:  LDI   R2, 0xA5
        OUT   UO_OUT, R2
        OUT   UO_OUT, R3           ; A5, 5A sync marker
        RCTL  R0, BUF_HI
        OUT   UO_OUT, R0           ; low counter byte
        RCTL  R0, BUF_LO
        OUT   UO_OUT, R0           ; high counter byte, advance
        WAIT  3
        RCTL  R0, BUF_HI
        OUT   UO_OUT, R0           ; sampled pins
        RCTL  R0, BUF_LO
        OUT   UO_OUT, R0           ; changed wires
        JMP   poll

full:   LDI   R0, 0xEE
        OUT   UO_OUT, R0
stop:   HALT
