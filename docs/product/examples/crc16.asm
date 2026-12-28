; CRC-16/XMODEM of the two bytes 0x31 0x32, using the P1 unit
        LDI   R0, 0x0F          ; width 16, not reflected, no inversion
        WCTL  CRC_CFG, R0       ; also rewinds the byte pointer
        LDI   R0, 0x21          ; polynomial 0x1021, low byte first
        WCTL  CRC_POLY, R0
        LDI   R0, 0x10
        WCTL  CRC_POLY, R0
        LDI   R0, 0x31
        WCTL  CRC_BYTE, R0      ; always 9 cycles
        LDI   R0, 0x32
        WCTL  CRC_BYTE, R0
        LDI   R0, 0x0F
        WCTL  CRC_CFG, R0       ; rewind the pointer before reading
        RCTL  R1, CRC_NEXT      ; low byte
        RCTL  R2, CRC_NEXT      ; high byte
        OUT   UO_OUT, R1
        OUT   UO_OUT, R2
        HALT
