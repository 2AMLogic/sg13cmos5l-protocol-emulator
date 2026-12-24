; 0031-e2-usb-ls-protocol-engine.asm -- DR 0031 feasibility SKETCH, not firmware.
;
; Engine 2 of the four-engine low-speed USB receive plan in
; spec/decision-records/0031-low-speed-usb-receive-feasibility.md. Assembled
; only so the record's per-bit cycle counts come from firmware/tools/asm.py.
; NOT a shipped program: it lives outside firmware/asm/ and Step 2 of
; issue #858 may restructure it. Only the steady-state bit path and its two
; exits are written out; PID decode, CRC check, token handling, reset timing
; and the request to Engine 3 are not in this sketch.
;
; Engine 1 delivers one mailbox byte per wire bit (0x00 / 0x01) and two event
; bytes (0xFF = SE0 seen, 0xFE = line back to idle). Engine 2:
;   - removes stuffed 0s with its own P2 (LINE_CFG 0x64: NRZ mode, stuff rule
;     "after N ones", N = 6). Fed every wire bit, P2 raises LINE_STUF exactly
;     on the bit that follows six 1s, which on a valid stream is the stuffed 0.
;     TX presents data bits and P2 inserts the 0; RX presents wire bits and P2
;     flags the 0. Same counter, same state (rtl/protocol_core.v CTL_LINE_PUT).
;   - steps its own P1 one bit per de-stuffed bit (CRC_BIT, 1 cycle),
;   - assembles 8-bit bytes (SHF left, OR at bit 0; see the bit order below).
;
; Registers: R0 byte from the mailbox / temp, R1 byte under assembly,
;           R2 = 0x80 (bit 7: set on event bytes), R3 = bits still to come.
;
; The bit is read from MBOX_DATA more than once: AND writes its destination
; register, so the event test destroys R0, and RCTL LINE_STUF overwrites it.
; The data register holds the byte until Engine 1 writes the next one.
; CRC_BIT comes after the stuff test and takes R1[0], the bit just shifted in,
; so a stuffed bit never reaches P1. A stuffed bit's shift is undone with SHF
; RIGHT: at most seven bits of the byte are held then, so nothing is lost.
;
; SHF LEFT with OR at bit 0 leaves the first received bit in bit 7: the bytes
; are bit-reversed against USB's LSB-first order. Step 2 compares against
; reversed constants or reverses them.
;
; NOT in this sketch: starting P1 after the PID, and the CRC verdict at the
; field's end. The end is known only at EOP, so the verdict has to be taken at
; every byte boundary and the last one kept (DR 0031 s.5.2). The counts below
; exclude it.
;
; Timing: the mailbox poll is 3 cycles; an ordinary bit is 15 cycles from the
; popping RCTL back to the poll and the byte boundary 17 (the .cyclesec totals
; below), 15 for a stuffed bit. Engine 1's closest two writes are 14 cycles
; apart (DR 0031 s.5.3, s.5.4): 0031_recount.py part 3 runs this program
; behind Engine 1 and checks that no byte is overwritten while still needed.

.cyclesec e2_init
init:
        LDI   R2, 0x80          ; event mask
        LDI   R3, 8             ; bits in the first byte
        LDI   R0, 0x64          ; P2 as a receive de-stuffer
        WCTL  LINE_CFG, R0
        JMP   poll
.endcyclesec

; ---------------------------------------------------------------------------
; Per-bit path. `poll` is 3 cycles while the inbox is empty; a byte falls
; through into the body.
; ---------------------------------------------------------------------------
.cyclesec e2_poll
poll:
        RCTL   R0, MBOX_STATUS  ; 1
        AND    R0, R2           ; 1  Z iff inbox empty
        BZ     poll             ; 1  taken -> next RCTL in 3 cycles
.endcyclesec
.cyclesec e2_bit
        RCTL   R0, MBOX_DATA    ; 1  the byte (pops it)
        AND    R0, R2           ; 1  Z iff a data bit (R0 is destroyed)
        BNZ    event            ; 1
        RCTL   R0, MBOX_DATA    ; 1  the same byte again
        WCTL   LINE_PUT, R0     ; 1  P2 counts the run
        SHF    R1, LEFT         ; 1
        OR     R1, R0           ; 1  bit 0 = the new bit
        RCTL   R0, LINE_STUF    ; 1  overwrites R0 with the stuff flag
        AND    R0, R0           ; 1  Z iff the bit was not stuffed
        BNZ    stuffed          ; 1
        WCTL   CRC_BIT, R1      ; 1  d = R1[0]
        LDI    R0, 1            ; 1
        SUB    R3, R0           ; 1  Z on the eighth bit
        BZ     byte_end         ; 1  -> 14 cycles from the popping RCTL
        JMP    poll             ; 1  -> 15 cycles, back to polling
.endcyclesec

.cyclesec e2_byte_end
byte_end:
        WCTL   MBOX_DATA, R1    ; 1  the completed byte leaves here (where to: Step 2)
        LDI    R3, 8            ; 1
        JMP    poll             ; 1  -> 17 cycles from the popping RCTL
.endcyclesec

.cyclesec e2_stuffed
stuffed:
        LDI    R0, 1            ; 1
        AND    R0, R1           ; 1  the stuffed bit must be a 0; a 1 is a stuff error
        BNZ    stuff_error      ; 1  (not written: Step 2 discards the packet)
        SHF    R1, RIGHT        ; 1  take the stuffed bit out of the byte again
        JMP    poll             ; 1  -> 15 cycles from the popping RCTL
.endcyclesec

event:
stuff_error:
        HALT                   ; placeholders: the record does not count them
