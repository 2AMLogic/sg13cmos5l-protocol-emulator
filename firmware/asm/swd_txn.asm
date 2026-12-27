; swd_txn.asm -- SWD debug PROBE (host) for a HOST-SUPPLIED memory access:
; read one word, or write one word, at a word-aligned address (issue #1045).
;
; One program serves every request. The request lives in a table at the end
; of the image, and the host tool firmware/tools/host_txn.py builds an image
; for a request by replacing that table in this program's committed image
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
; clocks its responses back on SWDIO. Pins (DR 0010's swd phase): SWCLK =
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
;   DP SELECT write   0xB1, data 0x00000000
;   AP TAR write      0x8B, data = the address
;   AP DRW read       0x9F  (POSTED: returns the previous read-buffer value)
;   DP RDBUFF read    0xBD  (returns the addressed word)
; A write request replaces the last two with AP DRW write 0xBB, data = the
; value.
;
; The result frame, as tagged pairs [tag][value], each byte strobed:
;   0x01 b   one response slot of a reported read, 0x00 or 0x01, in wire
;            order: 32 data bits LSB first, then the parity bit (33 pairs)
;   0x02 s   the status, always the last pair: 0x00 OK, 0x10 WAIT, 0x11
;            FAULT, 0x12 no valid ACK (a silent target's 1,1,1 or the invalid
;            1,0,1 / 1,1,0).
; On a WAIT, FAULT or bad ACK the probe drives no write data, issues no
; further request and reports no data byte. The host tool assembles the
; word, checks the read parity and refuses a mismatch as an error (the
; four 8-bit registers leave the probe no room for a parity accumulator).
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
;                         0x00 / 0x01; n = 0xA1 the slots are clocked but not
;                         reported (the posted DRW read's stale buffer)
;   LDI R2, d    0x18dd  send the byte d LSB first (write data, the switch)
;   LDI R3, 0x04 / 0x0C  0x1C04 / 0x1C0C  send one bit: the write parity
;   LDI R3, 0x80 0x1C80  the second line reset + two idle clocks (after the
;                         switch)
;   LDI R3, 0x00 0x1C00  the end of the table
; A write's data is four LDI R2 words (LSB first) and the parity word; the
; parity is the even parity over the 32 data bits, sent after them.
;
; Timing, in core cycles (DR 0001: every instruction is 1 cycle; the
; PM_DATA_HI read is a fixed 2). Every SWCLK rising edge is one OUT; SWDIO
; changes only while SWCLK is low, on the OUT that lowers it, and is stable
; across every rising edge. The response is sampled in the SWCLK-low phase
; BEFORE the rise the target may advance SWDIO on (IHI 0031 B4.3.1). The
; byte loop's SWCLK high is 7 cycles and its low 8; the receive loop samples
; 12 cycles into a 17-cycle low phase. ADIv5 sets no minimum for a
; host-generated clock, and the model records the widths.
;
; Registers. R0 = 0x08, the SWDIO mask and the SWCLK-low / SWDIO-high image
; (the byte loop flips it to 0x04 for one SWCLK-high image and back); R1 =
; the bit counter, the byte counter, and the SWCLK-high image 0x0C between
; transactions; R2 = the table operand / the byte being sent / the received
; byte; R3 = scratch. Only bits 2, 3 and 7 of an image reach a pad.
;
; Lint. The assembler's data-dependent-latency lint reports the ACK branches
; (the documented handshake case) and the branches on table bytes read from
; program memory (the program's own constant table).

; ------------------------------------------------------------ setup (5)
        LDI   R0, 0x08         ; SWCLK-low / SWDIO-high image; the SWDIO mask
        LDI   R1, 0x0C         ; SWCLK-high / SWDIO-high image
        OUT   UIO_OUT, R0      ; SWDIO high while SWCLK is low; strobe low
        LDI   R3, 0x8C
        WCTL  UIO_DIR, R3      ; push-pull on SWCLK, SWDIO and the strobe pin
        LDI   R2, 50

; ------------------------- line reset 1: >= 50 cycles, SWDIO high (5)
        LDI   R3, 1
lr1:
        OUT   UIO_OUT, R1      ; SWCLK rises
        OUT   UIO_OUT, R0      ; SWCLK falls
        SUB   R2, R3
        BNZ   lr1
        LDI   R3, 0xCE         ; TABLE: the address of the first table word
        WCTL  PM_ADDR, R3

; ================= the engine: one table word per step (18)
step:
        RCTL  R3, PM_DATA_HI   ; the kind (latches the low byte)
        RCTL  R2, PM_DATA_LO   ; the operand
        MOV   R1, R3           ; keep the kind
        AND   R3, R0           ; kind bit 3: 0 request / response, 1 byte / bit
        BNZ   step_hi
        LDI   R3, 0x04
        AND   R1, R3           ; kind bit 2
        BNZ   do_response      ; 0x14
        LDI   R1, 8            ; 0x10: a request byte in R2
        LDI   R0, 0x01         ; the bit mask for the byte loop
        JMP   txq
step_hi:
        LDI   R3, 0x04
        AND   R1, R3
        BNZ   do_bit           ; 0x1C
        LDI   R1, 8            ; 0x18: a raw byte in R2
        LDI   R0, 0x01         ; the bit mask for the byte loop
        JMP   txq

; ---------------- a one-bit word: parity bit, the reset macro, or the end (15)
do_bit:
        MOV   R1, R2
        LDI   R3, 0x80
        AND   R1, R3
        BNZ   reset2           ; 0x1C80
        OR    R2, R2
        BZ    done             ; 0x1C00: the end of the table
        MOV   R1, R2
        AND   R1, R0           ; the SWCLK-low image with the parity bit
        OUT   UIO_OUT, R1      ; SWDIO = the parity bit (SWCLK low)
        OUT   UIO_OUT, R2      ; SWCLK rises (R2 = 0x04 / 0x0C)
        OUT   UIO_OUT, R1      ; SWCLK falls
        JMP   step

; ---------- the second line reset (SWDIO high) and two idle clocks (17)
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

; ---- the transmit byte loop: 8 bits LSB first, R2, count R1 (15)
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

; ------ after a request: turnaround, ACK; R2 = the response slot count (22)
do_response:                    ; SWCLK is high on the park bit
        OUT   UIO_OUT, R0      ; the park bit's fall (SWDIO still driven high)
        LDI   R3, 0x84
        WCTL  UIO_DIR, R3      ; release SWDIO while SWCLK is low
        LDI   R1, 0x0C         ; the SWCLK-high image (SWDIO released)
        OUT   UIO_OUT, R1      ; the clocked turnaround cycle
        OUT   UIO_OUT, R0      ; SWCLK low for sampling
        IN    R3, UIO_IN       ; ACK slot 0: a 1 is OK's first bit
        AND   R3, R0
        BZ    ack_wf           ; WAIT or FAULT
        OUT   UIO_OUT, R1
        OUT   UIO_OUT, R0
        IN    R3, UIO_IN       ; ACK slot 1: OK is 1,0,0
        AND   R3, R0
        BNZ   ack_bad
        OUT   UIO_OUT, R1
        OUT   UIO_OUT, R0
        IN    R3, UIO_IN       ; ACK slot 2
        AND   R3, R0
        BNZ   ack_bad
        OUT   UIO_OUT, R1
        OUT   UIO_OUT, R0
        OR    R2, R2
        BZ    wr_ret           ; a write: no data phase
        JMP   do_read

 ;-------- a read: 33 response slots (32 data + parity), each reported (31)
do_read:                        ; R2 = 0x21 (report the slots) or 0xA1 (discard)
        MOV   R1, R2
        LDI   R3, 0x80
        AND   R1, R3
        LDI   R2, 33
        LDI   R1, 0x04          ; the quiet loop's SWCLK-high image
        BNZ   rx_slot           ; quiet: no report
rx_rep:
        IN    R3, UIO_IN        ; sample while SWCLK is low
        AND   R3, R0            ; 0x08 or 0
        SHF   R3, RIGHT         ; the bit -> bit 0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        MOV   R1, R3            ; the bit
        LDI   R3, 0x04
        OUT   UIO_OUT, R3       ; SWCLK rises
        OUT   UIO_OUT, R0       ; SWCLK falls
        LDI   R3, 0x01          ; the slot's pair [0x01][bit]
        OUT   UO_OUT, R3
        LDI   R3, 0x88
        OUT   UIO_OUT, R3
        LDI   R3, 0x08
        OUT   UIO_OUT, R3
        OUT   UO_OUT, R1
        LDI   R3, 0x88
        OUT   UIO_OUT, R3
        LDI   R3, 0x08
        OUT   UIO_OUT, R3
        LDI   R3, 0x01
        SUB   R2, R3
        BNZ   rx_rep
        JMP   rx_done
rx_slot:
        IN    R3, UIO_IN
        OUT   UIO_OUT, R1       ; rise
        OUT   UIO_OUT, R0       ; fall
        LDI   R3, 0x01
        SUB   R2, R3
        BNZ   rx_slot
rx_done:
        LDI   R3, 0x04
        OUT   UIO_OUT, R3       ; the return turnaround cycle, SWDIO released
        OUT   UIO_OUT, R0
        LDI   R3, 0x8C
        WCTL  UIO_DIR, R3       ; re-drive SWDIO (its image is high)
        JMP   step

; -------- a write's OK ACK: the return turnaround, re-drive, then its data (6)
wr_ret:
        OUT   UIO_OUT, R1      ; the return turnaround cycle
        OUT   UIO_OUT, R0
        LDI   R3, 0x8C
        WCTL  UIO_DIR, R3
        JMP   step

; ------ WAIT / FAULT: two ACK slots + the turnaround released, end (22)
ack_wf:
        OUT   UIO_OUT, R1
        OUT   UIO_OUT, R0
        IN    R3, UIO_IN       ; ACK slot 1: 1 for WAIT, 0 for FAULT
        AND   R3, R0
        MOV   R2, R3
        OUT   UIO_OUT, R1
        OUT   UIO_OUT, R0
        OUT   UIO_OUT, R1      ; ACK slot 2's rise
        OUT   UIO_OUT, R0
        OUT   UIO_OUT, R1      ; the return turnaround cycle, SWDIO released
        OUT   UIO_OUT, R0
        LDI   R3, 0x8C
        WCTL  UIO_DIR, R3
        OR    R2, R2
        BZ    fault
        LDI   R0, 0x10         ; STATUS_WAIT
        JMP   tail
fault:
        LDI   R0, 0x11         ; STATUS_FAULT
        JMP   tail

; ------ no valid ACK: back off 35 slots released, then the turnaround (14)
ack_bad:
        LDI   R2, 35
erl:
        IN    R3, UIO_IN
        OUT   UIO_OUT, R1
        OUT   UIO_OUT, R0
        LDI   R3, 0x01
        SUB   R2, R3
        BNZ   erl
        OUT   UIO_OUT, R1
        OUT   UIO_OUT, R0
        LDI   R3, 0x8C
        WCTL  UIO_DIR, R3
        LDI   R0, 0x12         ; STATUS_NO_ACK
        JMP   tail

done:
        LDI   R0, 0x00         ; STATUS_OK

; --------------- trailing idle x8, SWDIO low before SWCLK stops (11)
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

; ---------------- the status pair [0x02][R0]; SWCLK and SWDIO low (13)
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
; ---- DP SELECT write: request 0xB1, data 0x00000000, parity 0
        LDI   R0, 0xB1
        LDI   R1, 0x00         ; a write: no data phase from the target
        LDI   R2, 0x00
        LDI   R2, 0x00
        LDI   R2, 0x00
        LDI   R2, 0x00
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
        LDI   R1, 0xA1         ; the posted read's stale buffer: clocked, not reported
        LDI   R0, 0xBD
        LDI   R1, 0x21         ; the result: 33 slots reported
        LDI   R3, 0x00         ; the end of the table
