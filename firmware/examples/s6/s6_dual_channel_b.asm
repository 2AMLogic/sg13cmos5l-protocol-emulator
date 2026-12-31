; s6_dual_channel_b.asm -- Engine 2 concurrent Channel B consumer (UIO[6] -> BUF2 -> UO[7:4])
;
; Runs concurrently with Engine 0 while CAP2_CFG hardware-timestamps UIO[6]
; edges into BUF2 (u_ext.u_sram_b). Consumes 6 Channel B edges with zero
; crosstalk from Channel A (UIO[4]) and drives edge count << 4 onto UO[7:4].

        LDI  R3, 0
poll_b:
        RCTL R0, BUF2_WLO
        RCTL R1, BUF2_RLO
        SUB  R0, R1
        BZ   poll_b
        NOP
        NOP
        NOP
        RCTL R0, BUF2_HI
        RCTL R1, BUF2_LO        ; advances BUF2_RLO + 1
        LDI  R2, 0x10
        ADD  R3, R2
        OUT  UO_OUT, R3         ; drive Channel B edge count onto UO[7:4]
        LDI  R2, 0x60
        MOV  R0, R3
        SUB  R0, R2
        BNZ  poll_b
        HALT
