; usb_ls_rx_e2_protocol.asm -- Low-Speed USB receive on the frozen four-engine
; ISA (issue #913, DR 0031 Step 2a): Engine 2, the protocol engine.
;
; Engine 1 delivers one mailbox byte per wire bit (0x00 / 0x01) and two event
; bytes (0x81 = SE0 seen, 0x80 = line back to idle). Engine 2:
;   - removes stuffed 0s with its own P2 (LINE_CFG 0x64: NRZ mode, stuff
;     rule "after N ones", N = 6). Fed every wire bit, P2 raises LINE_STUF
;     exactly on the bit that follows six 1s, which inside a valid packet is
;     the stuffed 0 (USB 2.0 s.7.1.9). A 1 there is a seventh 1: a bit-stuffing
;     error (s.7.1.9.1), and the rest of the packet is discarded. Dribble adds
;     one bit, so it cannot make a seventh 1 (DR 0031 s.5.2).
;   - assembles 8-bit bytes (SHF left, OR at bit 0: the first received bit
;     ends in bit 7, i.e. the bytes are bit-reversed against USB's LSB-first
;     order; Engine 3 and the bench compare them that way),
;   - hands every byte to Engine 3 as two self-describing messages: the low
;     nibble as 0x80 | nibble, then the high nibble as the nibble itself.
;     Every message carries its type in bits [7:6] (00 high nibble, 10 low
;     nibble, 11 event), so Engine 3 never has to tell a byte from a tag.
;   - reports the packet end to Engine 3 as an event message 0xC0 | code:
;       0xC1 EOP, on a byte boundary or after one dribble bit
;       0xC4 EOP with a byte half assembled (a truncated packet)
;       0xC8 EOP after a bit-stuffing error (the packet was being discarded)
;
; No CRC here. DR 0031 s.5.2 planned the CRC on this engine with a field gate
; taken at every byte boundary; this issue puts the CRC on Engine 3, which
; steps P1 a whole byte at a time from the bytes this engine hands on, so
; the dribble bit -- which never completes a byte -- never reaches P1. That
; is the field gate (DR 0035 s.4).
;
; Registers: R0 byte from the mailbox / temp, R1 byte under assembly,
;           R2 = 0x80 (bit 7: set on event bytes), R3 = bits still to come.
;
; MBOX_DATA is read once per byte (DR 0031 s.5.4: the read pops). The bit
; goes to P2 and into R1 before the event test, because AND destroys R0. An
; event byte therefore also reaches P2 and R1: `init` rewrites LINE_CFG and
; reloads R3, and R1[0] still tells 0x81 (1) from 0x80 (0) at `event`,
; with the wire bit before it still in R1[1].
;
; Timing (the .cyclesec totals below): the mailbox poll is 3 cycles, an
; ordinary bit 13 from the popping RCTL back to the poll, a stuffed bit 14,
; and the byte boundary 23 -- under the 27-cycle bound of DR 0031 s.5.4. The
; event path waits before it reports, so Engine 3 has finished the last
; byte of the packet before the EOP message arrives.

.cyclesec e2_init
init:
        LDI   R2, 0x80          ; event mask
        LDI   R3, 8             ; bits in the first byte
        LDI   R0, 0x64          ; P2 as a receive de-stuffer (clears its run count)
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
        RCTL   R0, MBOX_DATA    ; 1  the byte (pops it; the only read)
        WCTL   LINE_PUT, R0     ; 1  P2 counts the run (bit 0; see `event`)
        SHF    R1, LEFT         ; 1
        OR     R1, R0           ; 1  bit 0 = the new bit
        AND    R0, R2           ; 1  Z iff a data bit (R0 is destroyed)
        BNZ    event            ; 1
        RCTL   R0, LINE_STUF    ; 1  overwrites R0 with the stuff flag
        AND    R0, R0           ; 1  Z iff the bit was not stuffed
        BNZ    stuffed          ; 1
        LDI    R0, 1            ; 1
        SUB    R3, R0           ; 1  Z on the eighth bit
        BZ     byte_end         ; 1  -> 12 cycles from the popping RCTL
        JMP    poll             ; 1  -> 13 cycles, back to polling
.endcyclesec

.cyclesec e2_byte_end
byte_end:                       ; 13
        LDI    R0, 0x0F         ; 13
        AND    R0, R1           ; 14  R0 = low nibble
        OR     R0, R2           ; 15  tagged 0x80
        WCTL   MBOX_DATA, R0    ; 16
        WAIT   2                ; 17..19  the two nibbles are 8 cycles apart: Engine 3,
        SHF    R1, RIGHT        ; 20      polling every 3, pops the first at most 6
        SHF    R1, RIGHT        ; 21      cycles after it is written
        SHF    R1, RIGHT        ; 22
        SHF    R1, RIGHT        ; 23  R1 = high nibble, tagged 0x00
        WCTL   MBOX_DATA, R1    ; 24
        LDI    R3, 8            ; 25
        JMP    poll             ; 26  -> 26 cycles from the popping RCTL
.endcyclesec

.cyclesec e2_stuffed
stuffed:
        LDI    R0, 1            ; 1
        AND    R0, R1           ; 1  the stuffed bit must be a 0; a 1 is a stuff error
        BNZ    reject           ; 1  a seventh 1: stuff error
        SHF    R1, RIGHT        ; 1  take the stuffed bit out of the byte again
        JMP    poll             ; 1  -> 14 cycles from the popping RCTL
.endcyclesec

; ---------------------------------------------------------------------------
; A stuff error. Discard the rest of the packet, up to its SE0 event byte.
; The line-left-SE0 byte that follows it goes through the normal event
; path, which only runs `init`.
; ---------------------------------------------------------------------------
.cyclesec e2_reject_poll
reject:
        RCTL   R0, MBOX_STATUS  ; 1
        AND    R0, R2           ; 1  Z iff inbox empty
        BZ     reject           ; 1
.endcyclesec
.cyclesec e2_reject_bit
        RCTL   R0, MBOX_DATA    ; 1  the byte (pops it)
        AND    R0, R2           ; 1  Z iff a data bit
        BZ     reject           ; 1  discard it
        WAIT   7                ; 1..8   let Engine 3 take the last byte first
        LDI    R0, 0xC8         ; EOP after a bit-stuffing error
        WCTL   MBOX_DATA, R0
        JMP    init
.endcyclesec

; ---------------------------------------------------------------------------
; An event byte. Per-packet state is reset in `init`: its WCTL LINE_CFG is
; the only thing that clears P2's run count, and R3 may hold a dribble bit.
; Without it a count of 6 left by one packet drops a bit of the next.
;
; 0x80 (line left SE0) goes straight to `init`: the next packet's SYNC may be
; only one bit time of idle away and the mailbox holds one byte.
;
; 0x81 (SE0) reports the packet end, after a WAIT so that Engine 3 has popped
; the last byte's high nibble before the message lands. EOP is clean on a byte
; boundary (R3 = 8) or after exactly one dribble bit (R3 = 7 and that bit, now
; R1[1], is a 1); anything else is a truncated packet.
; ---------------------------------------------------------------------------
.cyclesec e2_event
event:                          ; 7   the BNZ at cycle 6 of `e2_bit` was taken
        LDI    R0, 0x01
        AND    R0, R1           ; Z iff R1[0] = 0: the line left SE0
        BZ     init             ; nothing to report: the next SYNC is close
        WAIT   7                ; let Engine 3 take the last byte first
        LDI    R0, 0x08         ; on a byte boundary?
        XOR    R0, R3           ; Z iff R3 = 8
        BZ     ev_clean
        LDI    R0, 0x07         ; exactly one bit past it?
        XOR    R0, R3
        BNZ    ev_trunc
        LDI    R0, 0x02         ; that bit, under the event byte: a dribble is
        AND    R0, R1           ; the line held (a 1); a transition (0) is not
        BZ     ev_trunc
ev_clean:
        LDI    R0, 0xC1         ; EOP
        WCTL   MBOX_DATA, R0
        JMP    init
ev_trunc:
        LDI    R0, 0xC4         ; EOP with a byte half assembled
        WCTL   MBOX_DATA, R0
        JMP    init
.endcyclesec
