; Engine 0 loads a three-word program into Engine 1, hands it uo_out[0]
; and starts it. The program: LDI R0,1 / OUT UO_OUT,R0 / HALT
        LDI   R1, 0x00
        LDI   R0, 0x10          ; target Engine 1, Engines 1-3 stopped
        WCTL  ENG_CTRL, R0
        WCTL  PM_ADDR, R1       ; word 0 = 0x1001
        LDI   R2, 0x10
        WCTL  PM_DATA_HI, R2
        LDI   R2, 0x01
        WCTL  SEC_PM_LO, R2     ; commit to Engine 1's memory
        WCTL  PM_ADDR, R2       ; set the address again for every word
        LDI   R2, 0xA2
        WCTL  PM_DATA_HI, R2    ; word 1 = 0xA200
        WCTL  SEC_PM_LO, R1
        LDI   R2, 0x02
        WCTL  PM_ADDR, R2
        LDI   R2, 0xF0
        WCTL  PM_DATA_HI, R2    ; word 2 = 0xF000
        WCTL  SEC_PM_LO, R1
        LDI   R2, 0x01
        WCTL  PIN_UO_MASK, R2   ; Engine 1 now owns uo_out[0]
        LDI   R0, 0x12          ; target Engine 1, run bit 1 set
        WCTL  ENG_CTRL, R0
        HALT
