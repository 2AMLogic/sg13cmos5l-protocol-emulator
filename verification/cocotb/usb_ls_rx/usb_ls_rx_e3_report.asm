; usb_ls_rx_e3_report.asm -- Low-Speed USB receive on the frozen four-engine
; ISA (issue #913, DR 0031 Step 2a): Engine 3, the CRC checker and reporter.
;
; Engine 2 hands on every assembled byte as two self-describing messages --
; the low nibble as 0x80 | nibble, then the high nibble as the nibble -- and
; the packet end as an event message 0xC0 | code (0xC1 EOP, 0xC2 idle again,
; 0xC4 EOP with a byte half assembled, 0xC8 EOP after a bit-stuffing error).
; Nothing else reaches this engine, so there is no tag to tell from a byte:
; every message carries its type in bits [7:6].
;
; This engine owns the report pins: uo_out[7:0] (RX_DATA) and uio[4:3]
; (RX_STROBE, RX_STATUS). A report is one value on RX_DATA with RX_STROBE
; toggled on the next cycle; RX_STATUS is low for a byte of the packet and
; high for the packet's verdict. Bytes are reported in Engine 2's order, the
; first received bit in bit 7 (bit-reversed against USB's LSB-first order),
; SYNC first. Verdict codes:
;   0xA0 CRC good        0xA1 CRC bad           0xA2 bit-stuffing error
;   0xA3 truncated       0xA4 no CRC field (handshake PID; PID checked only)
;   0xA5 EOP before the PID was complete
;   0xA6 PID rejected: the complement check failed, or the type is not one
;        of OUT IN SOF SETUP DATA0 DATA1 ACK NAK STALL (USB 2.0 s.8.3.1)
;   0xA7 malformed frame: SYNC is not 00000001, or the bytes after the PID
;        do not fit the packet type (handshake 0, token 2, DATA 2..10)
;
; The CRC field gate (DR 0031 s.5.2) is structural here. P1 is stepped a
; whole byte at a time (`WCTL CRC_BYTE`, 9 cycles) from the bytes Engine 2
; hands on, starting after the PID: a dribble bit never completes a byte,
; so it never reaches P1, and the verdict is taken once, at the EOP. P1 runs
; in its normal (MSB-first) form, POLY 0x8005 (16 wide, DATA0/DATA1) or 0x05
; (5 wide, token), seed all ones, and a good packet leaves it at the USB
; 2.0 s.8.3.5 receiver residual: 0x800D for CRC-16, 0x0C for CRC-5. A
; bit-reversed byte stepped MSB-first presents the wire bits in their order.
;
; Registers: R0 message / byte, R1 scratch (the low nibble between the two
;           halves of a byte), R2 = 0x80 (inbox-valid mask; the PID byte
;           while it is dispatched), R3 = state: [1:0] packet phase (0 SYNC,
;           1 PID, 2 no CRC field, 3 CRC field), [2] the next nibble is the
;           high one, [3] the report strobe, [4] CRC-5 rather than CRC-16, [5]
;           the packet was rejected at its PID and the rest of it is discarded
;           up to its EOP,
; [7:6] the bytes after the PID (saturating at 3).
;
; Timing: nothing here is tight. Engine 2's two nibbles of a byte are five
; cycles apart and nothing follows the second for at least 33 wire-bit times
; (an EOP message follows the last byte by at least 26 cycles, after Engine
; 2's WAIT), so this engine only has to pop each message before the next.

.cyclesec e3_init
init:
        LDI    R2, 0x80          ; inbox-valid mask
        LDI    R3, 0x00          ; SYNC phase, low nibble next, strobe 0
        LDI    R1, 0x18          ; drive uio[4:3]
        WCTL   UIO_DIR, R1
        XOR    R1, R1            ; flags low
        OUT    UIO_OUT, R1
        OUT    UO_OUT, R1
.endcyclesec

; ---------------------------------------------------------------------------
; Inbox poll and message decode.
; ---------------------------------------------------------------------------
.cyclesec e3_poll
poll:
        RCTL   R0, MBOX_STATUS   ; 1
        AND    R0, R2            ; 1  Z iff inbox empty
        BZ     poll              ; 1  taken -> next RCTL in 3 cycles
        RCTL   R0, MBOX_DATA     ; 1  the message (pops it)
        AND    R2, R0            ; 1  R2 = 0x80 & message: Z iff bit 7 is clear, the
        BZ     msg_hi            ; 1  high nibble. R0 (the message) and R1 (the
        LDI    R2, 0x40          ; 1  low nibble of a byte in progress) both survive;
        AND    R2, R0            ; 1  the mask register is the scratch, and is
        BZ     msg_lo            ; 1  reloaded where each handler needs it again
        JMP    msg_event         ; 1  0xC0 | code
.endcyclesec

.cyclesec e3_msg_lo
msg_lo:                          ; 0x80 | low nibble
        LDI    R2, 0x80          ; 1  the inbox mask again
        LDI    R1, 0x0F          ; 1
        AND    R1, R0            ; 1  R1 = the low nibble, kept for the high one
        LDI    R0, 0x04          ; 1
        OR     R3, R0            ; 1  the next nibble is the high one
        JMP    poll              ; 1
.endcyclesec

.cyclesec e3_msg_hi
msg_hi:                          ; R0 = high nibble, R1 = low nibble
        LDI    R2, 0x80          ; 1  the inbox mask again
        SHF    R0, LEFT          ; 1
        SHF    R0, LEFT          ; 1
        SHF    R0, LEFT          ; 1
        SHF    R0, LEFT          ; 1
        OR     R0, R1            ; 1  R0 = the byte, first received bit in bit 7
        LDI    R1, 0xFB          ; 1
        AND    R3, R1            ; 1  the next nibble is the low one
        LDI    R1, 0x20          ; 1
        AND    R1, R3            ; 1  Z unless the packet was rejected at its PID
        BNZ    poll              ; 1  discard the rest of it, byte by byte
        LDI    R1, 0x03          ; 1
        AND    R1, R3            ; 1  R1 = packet phase
        AND    R1, R1            ; 1
        BZ     ph_sync           ; 1
        SHF    R1, RIGHT         ; 1  1 -> 0; 2, 3 -> 1
        AND    R1, R1            ; 1
        BZ     ph_pid            ; 1
        LDI    R1, 0x01          ; 1
        AND    R1, R3            ; 1  Z iff phase 2 (no CRC field)
        BZ     ph_nocrc          ; 1
        JMP    ph_crc            ; 1
.endcyclesec

; ---------------------------------------------------------------------------
; Byte 0, SYNC: report it; the next byte is the PID.
; ---------------------------------------------------------------------------
.cyclesec e3_ph_sync
ph_sync:
        MOV    R2, R0            ; keep the byte; R2 is the mask again below
        OUT    UO_OUT, R0        ; report the byte
        LDI    R0, 0x08          ; strobe mask
        XOR    R3, R0            ; toggle the strobe
        MOV    R1, R3
        AND    R1, R0            ; R1 = strobe << 3
        SHF    R1, LEFT          ; R1 = strobe << 4
        OUT    UIO_OUT, R1
        LDI    R1, 0x01
        OR     R3, R1            ; phase = PID
        XOR    R2, R1            ; Z iff the byte is SYNC (0x01 bit-reversed)
        BNZ    bad_frame
        LDI    R2, 0x80
        JMP    poll
.endcyclesec

; A bad SYNC, or a data field over 10 bytes: the verdict at once, then discard
; the rest of the packet up to its EOP.
.cyclesec e3_bad_frame
bad_frame:
        LDI    R2, 0x80
        LDI    R1, 0x20
        OR     R3, R1
        LDI    R0, 0xA7
        JMP    verdict
.endcyclesec

; ---------------------------------------------------------------------------
; Byte 1, PID (bit-reversed: type nibble in bits [7:4]). bit 7 = 0 is a
; handshake (reserved types are rejected after the report): no CRC field. bit 6 = 0 is a token
; (OUT, IN, SOF, SETUP: CRC-5 over the 11 address/endpoint bits); bit 6 = 1
; is DATA0/DATA1 (CRC-16 over the payload). P1 is configured here, where
; this engine has the whole payload's worth of cycles to spare.
; ---------------------------------------------------------------------------
.cyclesec e3_ph_pid
ph_pid:
        MOV    R2, R0            ; keep the byte; R2 is the mask again at pid_report
        LDI    R1, 0x80
        AND    R1, R0            ; Z iff bit 7 = 0
        BZ     pid_nocrc
        LDI    R1, 0x40
        AND    R1, R0            ; Z iff bit 6 = 0
        BZ     pid_token
pid_data:                        ; CRC-16/USB
        LDI    R1, 0x74          ; P2: stuff after 7 ones, the byte counter
        WCTL   LINE_CFG, R1      ; (clears its run count)
        LDI    R1, 0x0F          ; 16 wide, normal step, no read-out inversion
        WCTL   CRC_CFG, R1       ; rewinds the byte pointer
        LDI    R1, 0x05
        WCTL   CRC_POLY, R1      ; POLY = 0x8005
        LDI    R1, 0x80
        WCTL   CRC_POLY, R1
        LDI    R1, 0x0F
        WCTL   CRC_CFG, R1       ; rewind
        LDI    R1, 0xFF
        WCTL   CRC_STATE, R1     ; STATE = 0xFFFF
        WCTL   CRC_STATE, R1
        LDI    R1, 0x0F
        WCTL   CRC_CFG, R1       ; rewind
        LDI    R1, 0xFB
        AND    R3, R1            ; bit 4 = 0: CRC-16
        LDI    R1, 0x02
        OR     R3, R1            ; phase = 3 (CRC field)
        JMP    pid_report
pid_token:                       ; CRC-5/USB
        LDI    R1, 0x04          ; 5 wide, normal, no inversion
        WCTL   CRC_CFG, R1
        LDI    R1, 0x05
        WCTL   CRC_POLY, R1      ; POLY = 0x05
        LDI    R1, 0x04
        WCTL   CRC_CFG, R1       ; rewind
        LDI    R1, 0x1F
        WCTL   CRC_STATE, R1     ; STATE = 0x1F
        LDI    R1, 0x04
        WCTL   CRC_CFG, R1       ; rewind
        LDI    R1, 0x12          ; bit 4 = 1 (CRC-5); phase = 3
        OR     R3, R1
        JMP    pid_report
pid_nocrc:
        LDI    R1, 0x03
        XOR    R3, R1            ; phase 1 -> 2 (no CRC field)
pid_report:                      ; R0 = the PID byte, untouched
        OUT    UO_OUT, R0
        LDI    R0, 0x08
        XOR    R3, R0            ; toggle the strobe
        MOV    R1, R3
        AND    R1, R0
        SHF    R1, LEFT
        OUT    UIO_OUT, R1
        MOV    R1, R2            ; the PID complement check: high nibble ^ low nibble = 0xF
        SHF    R1, RIGHT
        SHF    R1, RIGHT
        SHF    R1, RIGHT
        SHF    R1, RIGHT         ; R1 = high nibble
        XOR    R1, R2            ; R1[3:0] = high ^ low
        LDI    R0, 0x0F
        AND    R1, R0
        XOR    R1, R0            ; Z iff the complement checks
        BNZ    pid_bad
        ; Supported types only. R2 is the PID byte, type bit 0 in bit 7, so the
        ; rejected high nibbles are 00xx (types 0 4 8 C), 0110 (6), 111x (7 F).
        LDI    R0, 0xC0
        AND    R0, R2
        BZ     pid_bad
        LDI    R0, 0xF0
        AND    R0, R2
        LDI    R1, 0x60
        XOR    R0, R1
        BZ     pid_bad
        LDI    R0, 0xE0
        AND    R0, R2
        LDI    R1, 0xE0
        XOR    R0, R1
        BZ     pid_bad
        LDI    R2, 0x80          ; the inbox mask again
        JMP    poll
pid_bad:
        LDI    R2, 0x80
        LDI    R1, 0x20          ; discard the rest of this packet up to its EOP
        OR     R3, R1
        LDI    R0, 0xA6
        JMP    verdict
.endcyclesec

; ---------------------------------------------------------------------------
; Bytes 2.., the body.
; ---------------------------------------------------------------------------
; The field length is counted here: R3[7:6] counts the bytes after the PID,
; saturating at 3, and from the fourth on each byte is also a 1 put into this
; engine's P2 (stuff after 7 ones, set up at a DATA PID), so LINE_STUF rises
; on the eleventh: more than 8 payload bytes and a CRC-16.
.cyclesec e3_ph_body
ph_crc:                          ; a byte of the CRC-covered field
        WCTL   CRC_BYTE, R0      ; 8 steps, MSB first = wire order (9 cycles)
ph_nocrc:
        OUT    UO_OUT, R0
        LDI    R0, 0x08
        XOR    R3, R0            ; toggle the strobe
        MOV    R1, R3
        AND    R1, R0
        SHF    R1, LEFT
        OUT    UIO_OUT, R1
        LDI    R0, 0xC0
        MOV    R1, R3
        AND    R1, R0
        XOR    R1, R0            ; Z iff the count is already 3
        BZ     count_more
        LDI    R0, 0x40
        ADD    R3, R0
        JMP    poll
count_more:
        LDI    R0, 0x01
        WCTL   LINE_PUT, R0
        RCTL   R0, LINE_STUF
        AND    R0, R0
        BNZ    bad_frame
        JMP    poll
.endcyclesec

; ---------------------------------------------------------------------------
; An event message (the poll's last BZ falls through into it).
; ---------------------------------------------------------------------------
.cyclesec e3_msg_event
msg_event:                       ; R0 = 0xC0 | code
        LDI    R2, 0x80          ; 1  the inbox mask again
        LDI    R1, 0x0F          ; 1
        AND    R1, R0            ; 1  R1 = code
        LDI    R0, 0x02          ; 1
        AND    R0, R1            ; 1  Z unless code 2
        BNZ    poll              ; 1  idle again: nothing to do
        LDI    R0, 0x20          ; 1  any EOP code (1, 4, 8) on a packet that was
        AND    R0, R3            ; 1  already rejected at its PID is silent
        BNZ    eop_discard       ; 1
        LDI    R0, 0x01          ; 1
        AND    R0, R1            ; 1  Z iff bit 0 clear
        BNZ    eop_clean         ; 1  code 1: EOP
        LDI    R0, 0x04          ; 1
        AND    R0, R1            ; 1
        BNZ    eop_trunc         ; 1  code 4: EOP, truncated
        JMP    eop_reject        ; 1  code 8: EOP after a stuff error
eop_discard:
        LDI    R0, 0xDF          ; clear the flag; the strobe is kept
        AND    R3, R0
        JMP    poll
.endcyclesec

; ---------------------------------------------------------------------------
; EOP. Phase 0 with no byte at all is a keep-alive EOP or a reset: nothing
; is reported. Phase 3 takes the CRC residual over the bytes received.
; ---------------------------------------------------------------------------
.cyclesec e3_eop_clean
eop_clean:
        LDI    R1, 0x03          ; 1
        AND    R1, R3            ; 1  packet phase
        AND    R1, R1            ; 1
        BZ     poll              ; 1  nothing before the EOP: a keep-alive
        SHF    R1, RIGHT         ; 1  1 -> 0; 2, 3 -> 1
        AND    R1, R1            ; 1
        BZ     eop_incomplete    ; 1  the PID byte was not finished
        LDI    R1, 0x01          ; 1
        AND    R1, R3            ; 1  Z iff phase 2
        BZ     eop_nocrc         ; 1  a handshake: no CRC field
        LDI    R1, 0x10          ; 1
        AND    R1, R3            ; 1  Z iff CRC-16
        BZ     res16             ; 1
res5:                            ; a token is exactly 2 bytes after its PID
        LDI    R0, 0xC0
        AND    R0, R3
        LDI    R1, 0x80
        XOR    R0, R1
        BNZ    bad_len           ; CRC-5 residual: 0x0C, then 0x00 (masked to 5 bits)
        RCTL   R0, CRC_NEXT      ; 1
        LDI    R1, 0x0C          ; 1
        XOR    R0, R1            ; 1
        BNZ    crc_bad           ; 1
        RCTL   R0, CRC_NEXT      ; 1
        AND    R0, R0            ; 1
        BNZ    crc_bad           ; 1
        JMP    crc_ok            ; 1
.endcyclesec

.cyclesec e3_res16
res16:                           ; DATA has at least its 2 CRC bytes
        LDI    R1, 0x80
        AND    R1, R3
        BZ     bad_len           ; CRC-16 residual: 0x0D, then 0x80
        RCTL   R0, CRC_NEXT      ; 1
        LDI    R1, 0x0D          ; 1
        XOR    R0, R1            ; 1
        BNZ    crc_bad           ; 1
        RCTL   R0, CRC_NEXT      ; 1
        LDI    R1, 0x80          ; 1
        XOR    R0, R1            ; 1
        BNZ    crc_bad           ; 1
crc_ok:
        LDI    R0, 0xA0
        JMP    verdict
crc_bad:
        LDI    R0, 0xA1
        JMP    verdict
eop_nocrc:                       ; a handshake is its PID and nothing else
        LDI    R0, 0xC0
        AND    R0, R3
        BNZ    bad_len
        LDI    R0, 0xA4
        JMP    verdict
bad_len:
        LDI    R0, 0xA7
        JMP    verdict
eop_incomplete:
        LDI    R0, 0xA5
        JMP    verdict
eop_trunc:
        LDI    R0, 0xA3
        JMP    verdict
eop_reject:
        LDI    R0, 0xA2
.endcyclesec

; ---------------------------------------------------------------------------
; The verdict: one report with RX_STATUS high, then back to the SYNC phase
; with the strobe kept.
; ---------------------------------------------------------------------------
.cyclesec e3_verdict
verdict:                         ; R0 = verdict code
        OUT    UO_OUT, R0        ; 1
        LDI    R0, 0x08          ; 1
        XOR    R3, R0            ; 1  toggle the strobe
        MOV    R1, R3            ; 1
        AND    R1, R0            ; 1
        SHF    R1, LEFT          ; 1
        OR     R1, R0            ; 1  RX_STATUS high
        OUT    UIO_OUT, R1       ; 1
        LDI    R0, 0x28          ; 1
        AND    R3, R0            ; 1  phase 0, low nibble, CRC-16; keep the strobe and
        JMP    poll              ; 1  the PID-reject flag (the EOP that follows clears it)
.endcyclesec
