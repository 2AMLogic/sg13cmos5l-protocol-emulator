; 0029-e2-usb-ls-protocol-engine.asm -- DR 0029 feasibility SKETCH, not firmware.
;
; Engine 2 of the four-engine low-speed USB receive plan in
; spec/decision-records/0029-low-speed-usb-receive-feasibility.md. Assembled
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
;   - assembles bytes LSB first (SHF left, OR at bit 0), 8 bits per byte.
;
; Registers: R0 byte from the mailbox / temp, R1 byte under assembly,
;           R2 = 0x80 (bit 7: set on event bytes), R3 = bits still to come.
;
; Timing: the mailbox poll is 3 cycles; from the poll that sees a byte to the
; return to polling is 15 cycles for an ordinary bit and 18 on the byte
; boundary (the .cyclesec totals below). Engine 1 cannot write twice within
; 22 cycles (DR 0029 s.5.3), 26 cycles for any host inside the USB 2.0 jitter
; budget, so Engine 2 never loses a byte on that budget.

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
        AND    R0, R2           ; 1  Z iff a data bit
        BNZ    event            ; 1
        WCTL   CRC_BIT, R0      ; 1  covered fields only
        WCTL   LINE_PUT, R0     ; 1  P2 counts the run
        RCTL   R0, LINE_STUF    ; 1  overwrites R0 with the stuff flag
        AND    R0, R0           ; 1  Z iff the bit was not stuffed
        BNZ    stuffed          ; 1
        RCTL   R0, MBOX_DATA    ; 1  the same byte again: Engine 1 cannot have overwritten it
        SHF    R1, LEFT         ; 1
        OR     R1, R0           ; 1  bit 0 = the new bit
        LDI    R0, 1            ; 1
        SUB    R3, R0           ; 1  Z on the eighth bit
        BZ     byte_end         ; 1  -> 14 cycles from the popping RCTL
        JMP    poll             ; 1  -> 15 cycles, back to polling
.endcyclesec

.cyclesec e2_byte_end
byte_end:
        WCTL   MBOX_DATA, R1    ; 1  the completed byte leaves here (where to: Step 2)
        LDI    R3, 8            ; 1
        JMP    poll             ; 1  -> 18 cycles from the popping RCTL
.endcyclesec

.cyclesec e2_stuffed
stuffed:
        AND    R0, R0           ; the stuffed bit must be a 0; a 1 there is a stuff error
        BNZ    stuff_error      ; (not written: Step 2 discards the packet)
        JMP    poll
.endcyclesec

event:
stuff_error:
        HALT                   ; placeholders: the record does not count them
