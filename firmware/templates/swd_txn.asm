; swd_txn.asm -- SWD debug PROBE (host) for a HOST-SUPPLIED memory access:
; read one word, or write one word, at a word-aligned address (issue #1045).
;
; One program serves every request. The request lives in a table at the end
; of the image, and the host tool firmware/tools/host_txn.py builds an image
; for a request by assembling this template and replacing its table
; (table patching: the code never changes). The table committed here is the
; default request: read the word at 0x20000004 -- the access of swd_probe.asm
; (issues #452, #500), whose table-driven shape this program keeps and
; generalises: a byte-shift transmit loop replaces the one-word-per-bit table,
; so a 33-bit write phase costs five table words instead of 33, which is what
; makes a DRW write fit beside the TAR write.
;
; Firmware only: base DR 0001 instructions plus DR 0012's runtime pin mode
; (UIO_DIR) and its program-memory read port (PM_ADDR / PM_DATA_*). No DR
; 0015 primitive and no hardware assist of any kind.
;
; The role. The chip is the probe (host) and generates SWCLK; the target
; clocks its responses back on SWDIO. Pins (DR 0010's swd_txn phase): SWCLK =
; uio[2] (0x04), SWDIO = uio[3] (0x08), push-pull while driven; SWDIO is
; released (its UIO_DIR bit cleared) for the turnaround cycles and every
; target-driven response phase, as ADIv5 requires; the board supplies a
; pull-up on SWDIO. uio[7] (0x80) is the RESULT STROBE, push-pull, idle low:
; it pulses for one cycle under every result byte on uo_out.
;
; The schedule: a line reset (>= 50 SWCLK cycles, SWDIO high), the 16-bit
; JTAG-to-SWD switch 0xE79E LSB first, a second line reset, two idle clocks
; with SWDIO low, then the table's transactions, each an 8-bit request, one
; clocked turnaround cycle, the 3-bit ACK, and then either 33 read bits (32
; data + parity) from the target or 33 write bits from the probe, then eight
; idle clocks with SWDIO low before SWCLK stops. The default read request:
;   DP DPIDR read     0xA5  (the only valid request after a line reset, ARM
;                            IHI 0031G B4.3.3; checked, not reported)
;   DP SELECT write   0xB1, data 0x00000000
;   AP CSW write      0xA3, data 0x23000002 (word accesses, no increment)
;   AP TAR write      0x8B, data = the address
;   AP DRW read       0x9F  (POSTED: returns the previous read-buffer value)
;   DP RDBUFF read    0xBD  (returns the addressed word)
; The target must have debug power: connect reads DPIDR, clears sticky
; errors with ABORT, writes SELECT, writes CTRL/STAT 0x50000000, and reports
; CTRL/STAT. ABORT uses 0x1C on a minimal DP (DPIDR.MIN = 1), and 0x1E on a
; full DP to clear STICKYCMP as well (IHI 0031G B1.1). Status omits the
; CTRL/STAT write so the host can poll a power-down or debug reset.
; A write request replaces the last two with AP DRW write 0xBB, data = the
; value, then DP RDBUFF read 0xBD (checked, not reported). The DRW ACK comes
; before the payload, so only this read shows that the write completed: a
; target that discarded it answers FAULT, one still busy answers WAIT. WAIT
; is reported and not retried, so the write is then unconfirmed.
;
; The result frame, as tagged pairs [tag][value], each byte strobed:
;   0x01 b   one response slot of a reported read, 0x00 or 0x01, in wire
;            order: 32 data bits LSB first, then the parity bit (33 pairs)
;   0x02 s   the status, always the last pair: 0x00 OK, 0x10 WAIT, 0x11
;            FAULT, 0x12 no valid ACK (any encoding other than OK, WAIT or FAULT),
;            0x13 parity error on either read response.
; On a WAIT, FAULT or bad ACK the probe drives no write data, issues no
; further request and reports no data byte. The host tool assembles the
; word and checks its reported parity. The probe checks even parity over
; all 33 slots of every read, including reads whose bits are suppressed.
; A run that stops before the status pair is truncated.
;
; The table. Every table word is an LDI the program never executes, read
; through DR 0012's PM_ADDR / PM_DATA_* port: the HIGH byte is the kind (the
; LDI's destination register), the LOW byte the operand. host_txn.py writes
; the same words. The engine reads one word per step:
;   LDI R0, r    0x10rr  send the request byte r, then the turnaround + ACK
;   LDI R1, n    0x14nn  the ACK was OK: n = 0 a write (nothing follows from
;                         the target); n = 0x21 a read whose 33 response slots
;                         (32 data + parity) are each reported as a data byte
;                         0x00 / 0x01; n = 0xA1 the slots are checked for even parity but not
;                         reported; n = 0xE1 also checks DPIDR.MIN. For
;                         MIN=1 skip the next eight words (full-DP ABORT
;                         and the skip word following it).
;   LDI R2, d    0x18dd  send the byte d LSB first (write data, the switch)
;   LDI R3, 0x04 / 0x0C  0x1C04 / 0x1C0C  send one bit: the write parity
;   LDI R3, 0x80 0x1C80  the second line reset + two idle clocks (after the
;                         switch)
;   LDI R3, 0x87 0x1C87  skip seven table words (minimal-DP ABORT)
;   LDI R3, 0x00 0x1C00  the end of the table
; A write's data is four LDI R2 words (LSB first) and the parity word; the
; parity is the even parity over the 32 data bits, sent after them.
;
; Timing, in core cycles (DR 0001: every instruction is 1 cycle; the
; PM_DATA_HI read is a fixed 2). Every SWCLK rising edge is one OUT; SWDIO
; changes only while SWCLK is low, on the OUT that lowers it, and is stable
; across every rising edge. The response is sampled in the SWCLK-low phase
; BEFORE the rise the target may advance SWDIO on (IHI 0031 B4.3.1). The
; independent model records high/low widths throughout the transfer.
;
; R0 normally holds the SWDIO mask (0x08). The transmit loop uses it for
; bit extraction, and the receive loop uses it to strobe data and mask its
; counter. R1 accumulates the ACK or the running read parity (bit 3) and,
; in DPIDR mode, the MIN flag (bit 7). R2 holds the table operand or slot
; count (6 bits plus mode flags); R3 is scratch.
;
; ------------------------------------------------------------ setup
        LDI   R0, 0x08         ; SWCLK-low / SWDIO-high image; the SWDIO mask
        LDI   R1, 0x0C         ; SWCLK-high / SWDIO-high image
        OUT   UIO_OUT, R0      ; SWDIO high while SWCLK is low; strobe low
        LDI   R3, 0x8C
        WCTL  UIO_DIR, R3      ; push-pull on SWCLK, SWDIO and the strobe pin
        LDI   R2, 50

; ------------------------- line reset 1: >= 50 cycles, SWDIO high
        LDI   R3, 1
lr1:
        OUT   UIO_OUT, R1      ; SWCLK rises
        OUT   UIO_OUT, R0      ; SWCLK falls
        SUB   R2, R3
        BNZ   lr1
        LDI   R3, 0xD3         ; TABLE: the address of the first table word
        WCTL  PM_ADDR, R3

; ================= the engine: one table word per step
step:
        RCTL  R3, PM_DATA_HI   ; the kind (latches the low byte)
        MOV   R1, R3           ; keep the kind
        AND   R3, R0           ; kind bit 3: 0 request / response, 1 byte / bit
        BNZ   step_hi
        LDI   R3, 0x04
        AND   R1, R3           ; kind bit 2
        BNZ   do_response      ; 0x14
        JMP   tx_byte          ; 0x10: request
step_hi:
        LDI   R3, 0x04
        AND   R1, R3
        BNZ   do_bit           ; 0x1C
tx_byte:
        RCTL  R2, PM_DATA_LO   ; request or raw data
        LDI   R1, 8
        LDI   R0, 0x01         ; the bit mask for the byte loop
        JMP   txq

; ---------------- a one-bit word: parity bit, the reset macro, or the end
do_bit:
        RCTL  R2, PM_DATA_LO
        MOV   R1, R2
        LDI   R3, 0x80
        AND   R1, R3
        BNZ   reset_or_skip    ; 0x1C80 or 0x1C87
        OR    R2, R2
        BZ    done             ; 0x1C00: the end of the table
        MOV   R1, R2
        AND   R1, R0           ; the SWCLK-low image with the parity bit
        OUT   UIO_OUT, R1      ; SWDIO = the parity bit (SWCLK low)
        OUT   UIO_OUT, R2      ; SWCLK rises (R2 = 0x04 / 0x0C)
        OUT   UIO_OUT, R1      ; SWCLK falls
        JMP   step

reset_or_skip:
        SUB   R2, R3           ; strip 0x80, leaving the skip length
        BZ    reset2           ; 0x1C80: line reset
        RCTL  R1, PM_ADDR
        ADD   R1, R2
        WCTL  PM_ADDR, R1
        JMP   step

; ---------- the second line reset (SWDIO high) and two idle clocks
reset2:
        OUT   UIO_OUT, R0      ; SWDIO high, SWCLK low
        LDI   R1, 0x0C
        LDI   R2, 50
        LDI   R3, 1
lr2:
        OUT   UIO_OUT, R1
        OUT   UIO_OUT, R0
        SUB   R2, R3
        BNZ   lr2
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; SWDIO low
        LDI   R3, 0x04
        OUT   UIO_OUT, R3      ; idle rise 1
        LDI   R3, 0x00
        OUT   UIO_OUT, R3
        LDI   R3, 0x04
        OUT   UIO_OUT, R3      ; idle rise 2
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; SWCLK and SWDIO low
        JMP   step

; ---- the transmit byte loop: 8 bits LSB first, R2, count R1
; R0 is 0x01 here (the bit mask) and is flipped to 0x04 for the SWCLK-high
; image; the call sites load it and the exit restores the 0x08 mask.
txq:
        MOV   R3, R2
        AND   R3, R0           ; the bit
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT         ; -> bit 3: the SWCLK-low image
        OUT   UIO_OUT, R3      ; SWDIO = the bit (SWCLK low)
        SHF   R0, LEFT
        SHF   R0, LEFT         ; 0x04
        OR    R3, R0
        OUT   UIO_OUT, R3      ; SWCLK rises
        SHF   R0, RIGHT
        SHF   R0, RIGHT        ; 0x01 again
        SHF   R2, RIGHT        ; the next bit
        LDI   R3, 0x01
        SUB   R1, R3
        BNZ   txq
        LDI   R0, 0x08         ; the SWDIO mask again
        JMP   step

; ------ after a request: turnaround, then sample all three ACK slots
do_response:
        OUT   UIO_OUT, R0      ; park bit falls while SWDIO is still driven high
        LDI   R3, 0x84
        WCTL  UIO_DIR, R3      ; release SWDIO before the turnaround rise
        LDI   R3, 0x04
        OUT   UIO_OUT, R3
        OUT   UIO_OUT, R0
        LDI   R1, 0            ; shift the ACK in from SWDIO (pin 3), LSB first
        LDI   R2, 3
ack_slot:
        SHF   R1, RIGHT
        IN    R3, UIO_IN
        AND   R3, R0
        OR    R1, R3
        LDI   R3, 0x04
        OUT   UIO_OUT, R3
        OUT   UIO_OUT, R0
        LDI   R3, 1
        SUB   R2, R3
        BNZ   ack_slot
        SHF   R1, RIGHT        ; the three samples now occupy bits 2..0
        SUB   R1, R3           ; ACK - 1: OK
        BZ    ack_ok
        SUB   R1, R3           ; ACK - 2: WAIT
        BZ    ack_wait
        LDI   R3, 2
        SUB   R1, R3           ; ACK - 4: FAULT
        BZ    ack_fault

        ; Invalid ACK: one turnaround plus 33 possible data/parity clocks.
        ; Keep SWDIO released throughout, including on a rejected write.
        LDI   R2, 34
backoff:
        LDI   R3, 0x04
        OUT   UIO_OUT, R3
        OUT   UIO_OUT, R0
        LDI   R3, 1
        SUB   R2, R3
        BNZ   backoff
        LDI   R2, 0x12         ; STATUS_NO_ACK
        JMP   error_reclaim

ack_ok:
        RCTL  R2, PM_DATA_LO   ; 0 = write, 0x21 = report, 0xA1 = suppress, 0xE1 = DPIDR mode
        OR    R2, R2
        BZ    return_turn
        LDI   R1, 0            ; running XOR of all 33 masked SWDIO samples
rx_slot:
        IN    R3, UIO_IN
        AND   R3, R0
        XOR   R1, R3
        LDI   R0, 0xD1         ; DPIDR mode with 17 slots left: bit 16 (MIN)
        XOR   R0, R2
        BNZ   rx_clock
        OR    R3, R3
        BZ    rx_clock
        LDI   R0, 0x80
        OR    R1, R0           ; save MIN separately from the parity in bit 3
rx_clock:
        LDI   R0, 0x04
        OUT   UIO_OUT, R0      ; clock this sample
        LDI   R0, 0x08
        OUT   UIO_OUT, R0
        LDI   R0, 0x80
        AND   R0, R2           ; bit 7 suppresses this read's data
        BNZ   rx_next
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT        ; RDBUFF sample -> reported bit
        LDI   R0, 0x01
        OUT   UO_OUT, R0
        LDI   R0, 0x88
        OUT   UIO_OUT, R0
        LDI   R0, 0x08
        OUT   UIO_OUT, R0
        OUT   UO_OUT, R3
        LDI   R0, 0x88
        OUT   UIO_OUT, R0
        LDI   R0, 0x08
        OUT   UIO_OUT, R0
rx_next:
        LDI   R0, 1
        SUB   R2, R0
        LDI   R0, 0x3F
        AND   R0, R2           ; remaining slots, excluding both mode bits
        LDI   R0, 0x08
        BNZ   rx_slot
        LDI   R3, 0x08
        AND   R3, R1           ; reject bad parity before acting on MIN
        BNZ   parity_error
        OR    R1, R1
        BZ    return_turn      ; ordinary read or full DP
        RCTL  R2, PM_ADDR
        LDI   R3, 8            ; skip the full-DP ABORT and its skip word
        ADD   R2, R3
        WCTL  PM_ADDR, R2

return_turn:
        LDI   R3, 0x04
        OUT   UIO_OUT, R3
        OUT   UIO_OUT, R0
        LDI   R3, 0x8C
        WCTL  UIO_DIR, R3
        JMP   step

ack_wait:
        LDI   R2, 0x10         ; STATUS_WAIT
        JMP   error_turn
ack_fault:
        LDI   R2, 0x11         ; STATUS_FAULT
        JMP   error_turn
parity_error:
        LDI   R2, 0x13         ; STATUS_PARITY
error_turn:
        LDI   R3, 0x04
        OUT   UIO_OUT, R3      ; return turnaround with SWDIO released
        OUT   UIO_OUT, R0
error_reclaim:
        LDI   R3, 0x8C
        WCTL  UIO_DIR, R3
        MOV   R0, R2
        JMP   tail

done:
        LDI   R0, 0x00         ; STATUS_OK

; --------------- trailing idle x8, SWDIO low before SWCLK stops
tail:
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; SWDIO low
        LDI   R2, 8
        LDI   R3, 1
idle:
        LDI   R3, 0x04
        OUT   UIO_OUT, R3      ; rise
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; fall
        LDI   R3, 0x01
        SUB   R2, R3
        BNZ   idle

; ---------------- the status pair [0x02][R0]; SWCLK and SWDIO low
        LDI   R3, 0x02         ; tag STATUS
        OUT   UO_OUT, R3
        LDI   R3, 0x80
        OUT   UIO_OUT, R3
        LDI   R3, 0x00
        OUT   UIO_OUT, R3
        OUT   UO_OUT, R0       ; the status
        LDI   R3, 0x80
        OUT   UIO_OUT, R3
        LDI   R3, 0x00
        OUT   UIO_OUT, R3
        HALT

; ===================================================================
; The table: the default request, a read of the word at 0x20000004.
; host_txn.py replaces the words after the switch with the host's request.
; ===================================================================
        LDI   R2, 0x9E         ; the switch 0xE79E, LSB first: byte 0
        LDI   R2, 0xE7         ; byte 1
        LDI   R3, 0x80         ; the second line reset + two idle clocks
; ---- DP DPIDR read: request 0xA5, parity checked, word suppressed
        LDI   R0, 0xA5
        LDI   R1, 0xA1
; ---- DP SELECT write: request 0xB1, data 0x00000000, parity 0
        LDI   R0, 0xB1
        LDI   R1, 0x00         ; a write: no data phase from the target
        LDI   R2, 0x00
        LDI   R2, 0x00
        LDI   R2, 0x00
        LDI   R2, 0x00
        LDI   R3, 0x04         ; parity bit 0
; ---- AP CSW write: request 0xA3, data = 0x23000002, parity 0
        LDI   R0, 0xA3
        LDI   R1, 0x00
        LDI   R2, 0x02
        LDI   R2, 0x00
        LDI   R2, 0x00
        LDI   R2, 0x23
        LDI   R3, 0x04         ; parity bit 0
; ---- AP TAR write: request 0x8B, data = 0x20000004, parity 0
        LDI   R0, 0x8B
        LDI   R1, 0x00
        LDI   R2, 0x04
        LDI   R2, 0x00
        LDI   R2, 0x00
        LDI   R2, 0x20
        LDI   R3, 0x04         ; parity bit 0
; ---- AP DRW read (posted) 0x9F, then DP RDBUFF read 0xBD
        LDI   R0, 0x9F
        LDI   R1, 0xA1         ; the posted read: check parity, suppress the stale word
        LDI   R0, 0xBD
        LDI   R1, 0x21         ; the result: 33 slots reported
        LDI   R3, 0x00         ; the end of the table
