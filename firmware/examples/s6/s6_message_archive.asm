; s6_message_archive.asm -- DR 0039 2-KB past-message history archive in BUF2
;
; UI_IN[7] strobes two nibbles, high first. UI_IN[6:4] tags the first
; strobe. The test fixture holds the first strobe for 14 clocks, the second
; for 48, and leaves 10 low clocks after each. Tag 7 queries a physical
; slot 0..15 in one strobe. An unwritten slot returns 0xFF and halts.
;
; Each stored message occupies 2 words (4 bytes) in BUF2 (up to 512 messages =
; 2,048 bytes in u_ext.u_sram_b while BUF stays 100% free for live capture):
;   word 0 (even addr 2*i):     {proto_tag_and_hi_nibble, payload_byte}
;   word 1 (odd  addr 2*i + 1): {crc8_check, cyc_lo_timestamp}
; MSG_COUNT acknowledges each commit modulo 256. After 512 records the
; write pointer wraps and the next message replaces slot 0.

        LDI  R0, 0x00
        WCTL BUF2_CFG, R0       ; Engine 0 writes & reads BUF2, clears MSG_COUNT
        LDI  R0, 0x07           ; 8-bit CRC-8/ATM (width=8 -> wm1=7)
        WCTL CRC_CFG, R0
        LDI  R0, 0x07
        WCTL CRC_POLY, R0

wait_hi:
        IN   R0, UI_IN
        MOV  R1, R0
        LDI  R2, 0x80
        AND  R1, R2
        BZ   wait_hi            ; wait for strobe high

        ; Check if tag (bits 6:4) == 7 (0x70) -> historical query request!
        MOV  R1, R0
        LDI  R2, 0x70
        AND  R1, R2
        SUB  R1, R2
        BZ   do_query

        ; Otherwise R0 holds {1, tag[2:0], hi_nib[3:0]}. Wait for strobe drop.
        MOV  R3, R0
drop1:  IN   R1, UI_IN
        LDI  R2, 0x80
        AND  R1, R2
        BNZ  drop1

        ; Wait for second strobe carrying low nibble in bits 3:0.
wait_lo:
        IN   R0, UI_IN
        MOV  R1, R0
        LDI  R2, 0x80
        AND  R1, R2
        BZ   wait_lo

        LDI  R2, 0x0F
        AND  R0, R2             ; R0 = lo_nib
        MOV  R1, R3
        AND  R1, R2             ; R1 = hi_nib
        SHF  R1, LEFT
        SHF  R1, LEFT
        SHF  R1, LEFT
        SHF  R1, LEFT
        OR   R1, R0             ; R1 = full 8-bit payload byte!

        ; Compute CRC-8 over payload byte and snapshot CYC_LO timestamp.
        LDI  R0, 0x07
        WCTL CRC_CFG, R0
        LDI  R0, 0x00
        WCTL CRC_STATE, R0
        LDI  R0, 0x07
        WCTL CRC_CFG, R0        ; rewind crc_ptr to byte 0 after clearing CRC_STATE[7:0]
        WCTL CRC_BYTE, R1

        ; Store word 0 = {header_R3 & 0x7F, payload_R1} into BUF2
        LDI  R2, 0x7F
        AND  R3, R2
        WCTL BUF2_HI, R3
        WCTL BUF2_LO, R1

        ; Store word 1 = {CRC_NEXT, CYC_LO} into BUF2 and bump MSG_COUNT
        RCTL R2, CRC_NEXT
        WCTL BUF2_HI, R2
        RCTL R0, CYC_LO
        WCTL BUF2_LO, R0
        WCTL MSG_COUNT, R1

        ; Emit current MSG_COUNT on UO_OUT as live ack, wait strobe drop
        RCTL R0, MSG_COUNT
        OUT  UO_OUT, R0

        ; Until the one-shot query, use RLO to count valid query slots.
        ; Saturate at 16 so MSG_COUNT rollover cannot hide stored records.
        RCTL R1, BUF2_RLO
        LDI  R2, 16
        SUB  R1, R2
        BZ   drop2
        WCTL BUF2_RLO, R0
drop2:  IN   R1, UI_IN
        LDI  R2, 0x80
        AND  R1, R2
        BNZ  drop2
        JMP  wait_hi

do_query:
        ; R0[3:0] = requested message index i -> BUF2 word address = 2 * i
        LDI  R2, 0x0F
        AND  R0, R2
        RCTL R1, BUF2_RLO
        MOV  R3, R0
        SUB  R3, R1             ; index - valid_count lies in [-16, 15]
        LDI  R2, 0x80
        AND  R3, R2
        BZ   unwritten          ; never expose uninitialized SRAM
        SHF  R0, LEFT
        LDI  R2, 0x00
        WCTL BUF2_RHI, R2
        WCTL BUF2_RLO, R0
        NOP
        NOP
        NOP
        ; UO_OUT holds header for 1 clock, payload for 4, CRC for 1,
        ; then timestamp until reset. Equal adjacent bytes are valid.
        RCTL R1, BUF2_HI
        RCTL R2, BUF2_LO
        OUT  UO_OUT, R1
        OUT  UO_OUT, R2
        NOP
        RCTL R1, BUF2_HI
        RCTL R2, BUF2_LO
        OUT  UO_OUT, R1
        OUT  UO_OUT, R2
        HALT

unwritten:
        LDI  R0, 0xFF           ; outside the valid header range 0x00..0x6F
        OUT  UO_OUT, R0
        HALT
