; s6_dual_channel_a.asm -- Engine 0 supervisor + Channel A consumer (UIO[4] -> BUF1 -> UO[3:0])
;
; Configures disjoint pin ownership (Engine 0 owns UO[3:0], Engine 2 owns UO[7:4]),
; assigns BUF1 reader = Engine 0 and BUF2 reader = Engine 2, arms BOTH hardware
; 40 ns pin-change timestamp DMA writers simultaneously:
;   - CAP_CFG  (BUF1): 1-word 40 ns fast capture on UIO[4] (CAP_MASK = 0x10)
;   - CAP2_CFG (BUF2): 1-word 40 ns fast capture on UIO[6] (CAP2_MASK = 0x40)
; Starts Engine 2 concurrently (Engines 1 and 3 stay completely free!), then
; counts 6 captured edges on Channel A (UIO[4]) and emits edge count 1..6 on UO[3:0].

        ; Give UO[7:4] to Engine 2, keep UO[3:0] on Engine 0
        LDI  R0, 0x21           ; target = Engine 2, eng_run_mask = 0001
        WCTL ENG_CTRL, R0
        LDI  R0, 0xF0
        WCTL PIN_UO_MASK, R0

        ; BUF1 reader = Engine 0 (0x00); BUF2 reader = Engine 2 (0x20)
        LDI  R0, 0x00
        WCTL BUF_CFG, R0
        LDI  R0, 0x20
        WCTL BUF2_CFG, R0

        ; Arm Channel A hardware capture on UIO[4] and Channel B on UIO[6]
        LDI  R0, 0x10
        WCTL CAP_MASK, R0
        LDI  R0, 0x40
        WCTL CAP2_MASK, R0
        LDI  R0, 0x02           ; 1-word 40 ns capture on uio_in
        WCTL CAP_CFG, R0
        WCTL CAP2_CFG, R0

        ; Launch Engine 2 concurrently (eng_run_mask = 0101 -> 0x05)
        LDI  R0, 0x05
        WCTL ENG_CTRL, R0

        LDI  R3, 0              ; Channel A edge counter (target = 6)
poll_a:
        RCTL R0, BUF_WLO
        RCTL R1, BUF_RLO
        SUB  R0, R1
        BZ   poll_a
        NOP
        NOP
        NOP
        RCTL R0, BUF_HI         ; captured uio_in[7:0] snapshot
        RCTL R1, BUF_LO         ; captured cyc[7:0], advances BUF_RLO + 1
        LDI  R2, 1
        ADD  R3, R2
        OUT  UO_OUT, R3         ; drive Channel A edge count onto UO[3:0]
        LDI  R2, 6
        MOV  R0, R3
        SUB  R0, R2
        BNZ  poll_a
        HALT
