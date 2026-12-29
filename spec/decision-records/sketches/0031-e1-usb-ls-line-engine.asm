; 0031-e1-usb-ls-line-engine.asm -- DR 0031 feasibility SKETCH, not firmware.
;
; Engine 1 of the four-engine low-speed USB receive plan in
; spec/decision-records/0031-low-speed-usb-receive-feasibility.md. It exists so
; the record's cycle counts are read from an assembler listing (DR 0003's
; firmware/tools/asm.py) and exercised in the ISA reference model by
; 0031_recount.py, not from a hand count. It is NOT a shipped program: it lives
; outside firmware/asm/, has no pin-role entry in DR 0010 and no bench, and
; Step 2 of issue #858 may restructure it.
;
; What it does: waits for the J->K start of packet, then decodes one wire bit
; per cell by looking for a level change in a polling window (NRZI: a change
; in the cell is a 0, none is a 1), re-timing the window from every change it
; sees. Each decoded bit is handed to Engine 2 as one mailbox byte. No byte
; assembly, no de-stuffing and no CRC: those are Engine 2's (DR 0031 s.5.2).
;
; Pins: uio[0] = D+, uio[1] = D- (read only; Engine 3 owns the drive).
;   Low-speed J = D- high, D+ low -> masked level 0x02
;   K            = D+ high, D- low -> 0x01
;   SE0 (EOP/reset)                 -> 0x00
;
; Registers: R0 sample / bit / event code, R1 current level (masked),
;           R2 = 0x01 (K), R3 = 0x03 (D+/D- mask).
;
; Mailbox bytes to Engine 2 (default DR 0027 ring 1 -> 2):
;   0x00 decoded wire bit 0 (a change was seen in the cell)
;   0x01 decoded wire bit 1 (no change in the cell)
;   0xFF SE0 seen (start of an EOP, a keep-alive, or a bus reset)
;   0xFE the line left SE0 (bus idle J again)
;
; Cell timing at 50 MHz (33.333 core cycles per wire bit). W = the cycle of a
; cell's first IN. Seven polls, four cycles apart: IN at W, W+4, .., W+24. A
; change seen by the poll whose IN is at W+4(j-1) enters `found` at W+4j and
; is timed as if the edge was at W+4(j-1)-2 (the middle of the four-cycle gap
; it fell in). `found` ends 20 cycles after its entry, so the next cell's
; first IN is at W+4(j-1)+24 = (edge estimate) + 26: the next window's INs
; sit at -7.3 .. +16.7 cycles around the next nominal edge, and the last one
; is 18 cycles after the edge that ends a run of six 1s. With no change at all
; the cell is a 1 bit and the next window starts 33 (cell A) or 34 (cell B)
; cycles after this one, so the 33.333 fraction is absorbed by alternating A/B.

.cyclesec e1_init
init:
        LDI   R3, 0x03          ; D+/D- mask
        LDI   R2, 0x01          ; K
        LDI   R1, 0x02          ; bus idle is J
.endcyclesec

; ---------------------------------------------------------------------------
; Idle: 6-cycle poll for the start of packet (J -> K). Not J and not K is SE0.
; ---------------------------------------------------------------------------
idle:
        IN    R0, UIO_IN        ; I0
        AND   R0, R3            ; I0+1  R0 = level
        XOR   R0, R2            ; I0+2  R0 = level ^ 0x01: Z iff K
        BZ    sop               ; I0+3
        XOR   R0, R3            ; I0+4  R0 = level ^ 0x02: Z iff J
        BZ    idle              ; I0+5  taken -> next IN at I0+6
        JMP   se0               ; I0+6  SE0 (or the illegal SE1)

.cyclesec e1_sop
sop:
        LDI   R1, 0x01          ; S+0   level is now K
        LDI   R0, 0x00          ; S+1
        WCTL  MBOX_DATA, R0     ; S+2   first SYNC symbol is the J->K change: bit 0
        WAIT  12                ; S+3..S+15 (13 cycles)
        JMP   cellA             ; S+16  -> first IN at S+17
.endcyclesec

; ---------------------------------------------------------------------------
; Cell A: entered after a seen change, and after a 1 bit in cell B.
; ---------------------------------------------------------------------------
.cyclesec e1_cell_a_window
cellA:
        IN    R0, UIO_IN        ; W+0   poll 1
        AND   R0, R3            ; W+1
        XOR   R0, R1            ; W+2   Z iff the level has not changed
        BNZ   found             ; W+3
        IN    R0, UIO_IN        ; W+4   poll 2
        AND   R0, R3            ; W+5
        XOR   R0, R1            ; W+6
        BNZ   found             ; W+7
        IN    R0, UIO_IN        ; W+8   poll 3
        AND   R0, R3            ; W+9
        XOR   R0, R1            ; W+10
        BNZ   found             ; W+11
        IN    R0, UIO_IN        ; W+12  poll 4
        AND   R0, R3            ; W+13
        XOR   R0, R1            ; W+14
        BNZ   found             ; W+15
        IN    R0, UIO_IN        ; W+16  poll 5
        AND   R0, R3            ; W+17
        XOR   R0, R1            ; W+18
        BNZ   found             ; W+19
        IN    R0, UIO_IN        ; W+20  poll 6
        AND   R0, R3            ; W+21
        XOR   R0, R1            ; W+22
        BNZ   found             ; W+23
        IN    R0, UIO_IN        ; W+24  poll 7
        AND   R0, R3            ; W+25
        XOR   R0, R1            ; W+26
        BNZ   found             ; W+27
.endcyclesec
.cyclesec e1_cell_a_one
a_one:
        LDI   R0, 0x01          ; W+28  no change anywhere in the window: bit 1
        WCTL  MBOX_DATA, R0     ; W+29
        WAIT  1                 ; W+30..W+31 (2 cycles)
        JMP   cellB             ; W+32  -> first IN at W+33
.endcyclesec

; ---------------------------------------------------------------------------
; Cell B: entered after a 1 bit in cell A. Identical, but its own 1 bit is 34
; cycles long, so two of them average 33.5.
; ---------------------------------------------------------------------------
.cyclesec e1_cell_b_window
cellB:
        IN    R0, UIO_IN        ; W+0   poll 1
        AND   R0, R3            ; W+1
        XOR   R0, R1            ; W+2
        BNZ   found             ; W+3
        IN    R0, UIO_IN        ; W+4   poll 2
        AND   R0, R3            ; W+5
        XOR   R0, R1            ; W+6
        BNZ   found             ; W+7
        IN    R0, UIO_IN        ; W+8   poll 3
        AND   R0, R3            ; W+9
        XOR   R0, R1            ; W+10
        BNZ   found             ; W+11
        IN    R0, UIO_IN        ; W+12  poll 4
        AND   R0, R3            ; W+13
        XOR   R0, R1            ; W+14
        BNZ   found             ; W+15
        IN    R0, UIO_IN        ; W+16  poll 5
        AND   R0, R3            ; W+17
        XOR   R0, R1            ; W+18
        BNZ   found             ; W+19
        IN    R0, UIO_IN        ; W+20  poll 6
        AND   R0, R3            ; W+21
        XOR   R0, R1            ; W+22
        BNZ   found             ; W+23
        IN    R0, UIO_IN        ; W+24  poll 7
        AND   R0, R3            ; W+25
        XOR   R0, R1            ; W+26
        BNZ   found             ; W+27
.endcyclesec
.cyclesec e1_cell_b_one
b_one:
        LDI   R0, 0x01          ; W+28
        WCTL  MBOX_DATA, R0     ; W+29
        WAIT  2                 ; W+30..W+32 (3 cycles)
        JMP   cellA             ; W+33  -> first IN at W+34
.endcyclesec

; ---------------------------------------------------------------------------
; A change was seen. The sample that saw it was taken at the edge itself and
; (DR 0021) nothing synchronises it, so the level is read again four cycles
; later before anything is latched from it.
; The re-read is not compared with the old level: a spurious entry here emits a
; false 0 bit, left to the CRC check (DR 0031 s.5.1).
; ---------------------------------------------------------------------------
.cyclesec e1_found
found:
        IN    R0, UIO_IN        ; F+0   clean re-read of the level
        AND   R0, R3            ; F+1
        MOV   R1, R0            ; F+2   R1 <- new level
        AND   R1, R1            ; F+3   Z iff SE0
        BZ    se0               ; F+4
        LDI   R0, 0x00          ; F+5   a change in the cell is a 0 bit
        WCTL  MBOX_DATA, R0     ; F+6
        WAIT  11                ; F+7..F+18 (12 cycles)
        JMP   cellA             ; F+19  -> first IN at F+20
.endcyclesec

; ---------------------------------------------------------------------------
; SE0: report it, wait for the line to leave SE0, report that, back to idle.
; Not timed: an EOP's SE0 lasts 1.25-1.50 us (USB 2.0 s.7.1.13.2.1) and a bus
; reset's for milliseconds; Engine 2 measures the gap between the two events.
; ---------------------------------------------------------------------------
se0:
        LDI   R0, 0xFF          ; P+0
        WCTL  MBOX_DATA, R0     ; P+1   SE0 seen
se0wait:
        IN    R0, UIO_IN
        AND   R0, R3
        BZ    se0wait           ; 3-cycle poll while the line is SE0
        LDI   R0, 0xFE          ; the line left SE0: idle J is what the bus returns to
        WCTL  MBOX_DATA, R0
        LDI   R1, 0x02
        JMP   idle
