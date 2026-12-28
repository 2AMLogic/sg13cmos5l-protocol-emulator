; usb_ls_rx_e2_protocol.asm -- Low-Speed USB receive on the frozen four-engine
; ISA (issue #913, DR 0031 Step 2a): Engine 2, the protocol engine.
;
; Engine 1 delivers one mailbox byte per wire bit (0x00 / 0x01), or one
; end event (0x80 = sustained SE1, 0x81 = qualified EOP, 0x82 = malformed EOP).
; Engine 2:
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
;       0xC4 malformed EOP or EOP with a byte half assembled (truncation)
;       0xC8 EOP after a bit-stuffing error (the packet was being discarded)
;       0xD0 sustained SE1 ended the packet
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
; goes into R1 before the event test, so at EOP R1[1] holds the last
; de-stuffed bit. The event test preserves R0 and wire bits restore the
; inbox mask in R2 before continuing. Only wire bits reach P2. LINE_STUF
; still describes the last *wire* bit. Reset all packet state in one place.
;
; Timing (the .cyclesec totals below): the mailbox poll is 3 cycles, an
; ordinary bit 14 from the popping RCTL back to the poll, a stuffed bit 15,
; and the byte boundary 26. The next event cannot overtake the final
; byte's high nibble (DR 0035 s.3).

.cyclesec e2_init
init:
        LDI   R2, 0x80          ; event mask
        LDI   R3, 8             ; bits in the first byte
        LDI   R1, 0             ; empty assembly register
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
        SHF    R1, LEFT         ; 1
        OR     R1, R0           ; 1  bit 0 = the new bit
        AND    R2, R0           ; 1  Z iff a data bit (R0 retains the code)
        BNZ    event            ; 1
        LDI    R2, 0x80         ; 1  restore the inbox mask
        WCTL   LINE_PUT, R1     ; 1  P2 counts the run from the new bit in R1[0]
        RCTL   R0, LINE_STUF    ; 1  overwrites R0 with the stuff flag
        AND    R0, R0           ; 1  Z iff the bit was not stuffed
        BNZ    stuffed          ; 1
        LDI    R0, 1            ; 1
        SUB    R3, R0           ; 1  Z on the eighth bit
        BZ     byte_end         ; 1  -> 13 cycles from the popping RCTL
        JMP    poll             ; 1  -> 14 cycles, back to polling
.endcyclesec

.cyclesec e2_byte_end
byte_end:                       ; 14
        LDI    R0, 0x0F         ; 14
        AND    R0, R1           ; 15  R0 = low nibble
        OR     R0, R2           ; 16  tagged 0x80
        WCTL   MBOX_DATA, R0    ; 17
        WAIT   1                ; 18..19  the two nibbles are 7 cycles apart: Engine 3,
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
        JMP    poll             ; 1  -> 15 cycles from the popping RCTL
.endcyclesec

; ---------------------------------------------------------------------------
; A stuff error. Discard the rest of the packet up to the end event,
; then report the first error and reset.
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
        JMP    ev_stuff
.endcyclesec

; ---------------------------------------------------------------------------
; At a byte boundary, probe P2 with a dummy 0: a flagged slot means the
; transmitter owed a stuffed 0 before EOP. One bit past the boundary is
; dribble only if the last wire bit was an unstuffed 1. In that case the
; dribble itself may take P2's run to six. That run ends with this packet.
; ---------------------------------------------------------------------------
.cyclesec e2_event
event:                          ; 5 clocks after the popping RCTL
        LDI    R2, 0x81
        XOR    R0, R2
        BZ     ev_eop
        LDI    R2, 0x02         ; 0x82 ^ 0x81 = 3, 0x80 ^ 0x81 = 1
        AND    R0, R2
        BNZ    ev_trunc         ; malformed EOP
        JMP    ev_se1
ev_eop:
        LDI    R0, 0x08         ; on a byte boundary?
        XOR    R0, R3           ; Z iff R3 = 8
        BZ     ev_aligned
        LDI    R0, 0x07         ; exactly one bit past it?
        XOR    R0, R3
        BNZ    ev_trunc
        RCTL   R0, LINE_STUF
        AND    R0, R0
        BNZ    ev_trunc         ; the last wire bit was a stuffed transition
        LDI    R0, 0x02
        AND    R0, R1
        BZ     ev_trunc         ; the last wire bit was an ordinary transition
ev_clean:
        LDI    R0, 0xC1         ; EOP
ev_report:
        WCTL   MBOX_DATA, R0
        JMP    init
ev_aligned:
        WCTL   LINE_PUT, R0     ; R0 = 0; probes a pending stuff slot
        RCTL   R0, LINE_STUF
        AND    R0, R0
        BZ     ev_clean
ev_stuff:
        LDI    R0, 0xC8
        JMP    ev_report
ev_trunc:
        LDI    R0, 0xC4
        JMP    ev_report
ev_se1:
        LDI    R0, 0xD0
        JMP    ev_report
.endcyclesec
