; usb_ls_rx_e1_line.asm -- Low-Speed USB receive on the frozen four-engine
; ISA (issue #913, DR 0031 Step 2a): Engine 1, the line engine.
;
; DR 0031 s.5.1, assembled as firmware, plus the SE0 glitch filter that s.8
; costed by hand and left for this issue. It waits for the J->K start of
; packet, then decodes one wire bit per cell by looking for a level change
; in a polling window (NRZI, USB 2.0 s.7.1.8: a change in the cell is a 0,
; none is a 1), re-timing the window from every change it sees. Each decoded
; bit is handed to Engine 2 as one mailbox byte. No byte assembly, no
; de-stuffing and no CRC: those are Engine 2's and Engine 3's.
;
; Pins: uio[0] = D+, uio[1] = D-, read only (Engine 3 owns the drive in the
; four-engine plan; here nothing drives them).
;   Low-speed J = D- high, D+ low -> masked level 0x02
;   K            = D+ high, D- low -> 0x01
;   SE0 (EOP/reset)                 -> 0x00
;   SE1 (illegal)                   -> 0x03
;
; Registers: R0 sample / bit / event code, R1 current level (masked),
;           R2 = 0x01 (K), R3 = 0x03 (D+/D- mask).
;
; Mailbox bytes to Engine 2 (default DR 0027 ring 1 -> 2):
;   0x00 decoded wire bit 0 (a change was seen in the cell)
;   0x01 decoded wire bit 1 (no change in the cell)
;   0x80 sustained SE1 ended a packet; discard through the following confirmed SE0
;   0x81 EOP: confirmed SE0 followed by idle J
;   0x82 malformed EOP: SE0 exited on K/SE1 or the return to J was interrupted
;
; SE0 glitch filter (DR 0031 s.8, "SE0 glitches at the crossover"): USB 2.0
; s.7.1.4 lets a receiver ignore an SE0 shorter than 210 ns at a transition.
; Both SE0 branches re-read the line before believing it: in `found` the
; second read is 12 cycles (240 ns) after the IN that saw the change, in the
; idle poll 11 cycles (220 ns) after the IN that saw neither J nor K. If the
; line has a differential level again, the SE0 was a crossover glitch and the
; change is taken as an ordinary bit (same exit cycle as the unfiltered
; path), or as the start of packet. A real SE0 -- an EOP, a keep-alive, a
; reset -- lasts at least 670 ns (s.7.1.13.2.1) and is still SE0 at the
; re-read. A glitch that outlasts the re-read can look like an EOP. A
; sustained SE1 inside a packet instead reports an explicit line error.
;
; Cell timing at 50 MHz (33.333 core cycles per wire bit). W = the cycle of
; a cell's first IN. Seven polls, four cycles apart: IN at W, W+4, .., W+24.
; A change seen by the poll whose IN is at W+4(j-1) enters `found` at W+4j
; and is timed as if the edge was at W+4(j-1)-2. `found` ends 20 cycles after
; its entry on every path, so the next cell's first IN is at W+4(j-1)+24 =
; (edge estimate) + 26. With no change the cell is a 1 bit and the next
; window starts 33 (cell A) or 34 (cell B) cycles after this one, so the
; 33.333 fraction is absorbed by alternating A/B.

.cyclesec e1_init
init:
        LDI   R3, 0x03          ; D+/D- mask
        LDI   R2, 0x01          ; K
        LDI   R1, 0x02          ; bus idle is J
.endcyclesec

; ---------------------------------------------------------------------------
; Idle: 6-cycle poll for the start of packet (J -> K). Re-read a
; single-ended sample before deciding whether it is the start of a packet.
; ---------------------------------------------------------------------------
idle:
        IN    R0, UIO_IN        ; I+0
        AND   R0, R3            ; I+1  R0 = level
        XOR   R0, R2            ; I+2  R0 = level ^ 0x01: Z iff K
        BZ    sop               ; I+3
        XOR   R0, R3            ; I+4  R0 = level ^ 0x02: Z iff J
        BZ    idle              ; I+5  taken -> next IN at I+6
        JMP   idle_se0          ; I+6  neither J nor K

.cyclesec e1_idle_se0_glitch
; The idle poll saw SE0 or SE1. A J->K crossover shows SE0 for less than 210 ns:
; look again before calling it an EOP. The glitch exit lands on the same
; first cell IN (I+21) as `sop`, timed from the IN at I+0 as if it had
; seen K.
idle_se0:                       ; I+7
        WAIT  3                 ; I+7..I+10
        IN    R0, UIO_IN        ; I+11  11 cycles (220 ns) after the IN at I+0
        AND   R0, R3            ; I+12  R0 = level
        XOR   R0, R2            ; I+13  Z iff K: the crossover glitch is over and the
        BZ    idle_sop          ; I+14  packet has started after all
        XOR   R0, R3            ; I+15  R0 = level ^ 0x02: Z iff J
        BZ    idle              ; I+16  a glitch on an idle line: nothing happened
        AND   R0, R2            ; I+17  original SE1 gives 1 after XOR with J
        BNZ   wait_j            ; I+18  an illegal idle level: wait for J
        JMP   wait_j            ; I+19  keep-alive/reset outside a packet
idle_sop:                       ; I+15
        LDI   R1, 0x01          ; I+15  level is now K
        LDI   R0, 0x00          ; I+16
        WCTL  MBOX_DATA, R0     ; I+17  first SYNC symbol is the J->K change: bit 0
        WAIT  1                 ; I+18..I+19
        JMP   cellA             ; I+20 -> first IN at I+21, as `sop`
.endcyclesec

.cyclesec e1_sop
sop:
        LDI   R1, 0x01          ; S+0   level is now K
        LDI   R0, 0x00          ; S+1
        WCTL  MBOX_DATA, R0     ; S+2   first SYNC symbol is the J->K change: bit 0
        WAIT  12                ; S+3..S+15 (13 cycles)
        JMP   cellA             ; S+16 -> first IN at S+17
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
        JMP   cellB             ; W+32 -> first IN at W+33
.endcyclesec

; ---------------------------------------------------------------------------
; Cell B: entered after a 1 bit in cell A. Identical, but its own 1 bit is
; 34 cycles long, so two of them average 33.5.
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
        JMP   cellA             ; W+33 -> first IN at W+34
.endcyclesec

; ---------------------------------------------------------------------------
; A change was seen. The sample that saw it was taken at the edge itself and
; (DR 0021) nothing synchronises it, so the level is read again four cycles
; later before anything is latched from it.
; ---------------------------------------------------------------------------
.cyclesec e1_found
found:
        IN    R0, UIO_IN        ; F+0   clean re-read of the level
        AND   R0, R3            ; F+1
        BZ    se0_chk           ; F+2   Z iff SE0
        MOV   R1, R0            ; F+3   remember differential level
        XOR   R0, R3            ; F+4   Z iff SE1
        BZ    se1_chk           ; F+5
found_bit:
        LDI   R0, 0x00          ; F+6   a change in the cell is a 0 bit
        WCTL  MBOX_DATA, R0     ; F+7
        WAIT  10                ; F+8..F+18 (11 cycles)
        JMP   cellA             ; F+19 -> first IN at F+20
.endcyclesec

; ---------------------------------------------------------------------------
; The re-read in `found` saw SE0 or SE1. Sample again 12 cycles (240 ns)
; after the first change, so an SE0 crossover shorter than 210 ns can pass
; as a differential transition (USB 2.0 s.7.1.4). A confirmed SE0 is an
; EOP. SE1 at confirmation aborts the frame. A differential transition
; still exits at F+20, just like `found_bit`.
; ---------------------------------------------------------------------------
.cyclesec e1_single_ended_check
se1_chk:                        ; F+6
        NOP                     ; F+6
        JMP   single_ended      ; F+7
se0_chk:                        ; F+3
        WAIT  4                 ; F+3..F+7
single_ended:
        IN    R0, UIO_IN        ; F+8   12 cycles (240 ns) after the IN at F-4
        AND   R0, R3            ; F+9
        BZ    se0               ; F+10  SE0: check how it ends
        MOV   R1, R0            ; F+11
        XOR   R0, R3            ; F+12  Z iff SE1
        BZ    se1               ; F+13
        LDI   R0, 0x00          ; F+14  a crossover glitch: an ordinary change
        WCTL  MBOX_DATA, R0     ; F+15  bit 0
        WAIT  2                 ; F+16..F+18
        JMP   cellA             ; F+19 -> first IN at F+20
.endcyclesec

.cyclesec e1_se0
; An in-packet SE0 is only an EOP if it returns to J and J holds through
; the guard. Commit the end event after that guard, before re-arming SOP.
se0:                            ; F+11 from single_ended
        LDI   R1, 0x02          ; J
se0wait:
        IN    R0, UIO_IN
        AND   R0, R3
        BZ    se0wait           ; 3-cycle poll while the line is SE0
        XOR   R0, R1
        BNZ   bad_eop_exit      ; first non-SE0 sample must be J
        IN    R0, UIO_IN        ; J+5 from the first J sample
        AND   R0, R3
        XOR   R0, R1
        BNZ   short_j
        IN    R0, UIO_IN        ; J+9
        AND   R0, R3
        XOR   R0, R1
        BNZ   short_j
        IN    R0, UIO_IN        ; J+13
        AND   R0, R3
        XOR   R0, R1
        BNZ   short_j
        LDI   R0, 0x81          ; J+17
        WCTL  MBOX_DATA, R0     ; J+18
        JMP   idle              ; first idle poll at J+20
bad_eop_exit:
        LDI   R0, 0x82
        WCTL  MBOX_DATA, R0
        JMP   wait_j            ; K or SE1 at the end cannot start a packet
short_j:
        LDI   R0, 0x82
        WCTL  MBOX_DATA, R0
        JMP   discard_to_se0    ; a crossover inside the packet; drain its tail
.endcyclesec

.cyclesec e1_se1
se1:                            ; F+14 from single_ended
        LDI   R0, 0x80
        WCTL  MBOX_DATA, R0     ; abort once, even if SE1 spans several cells
discard_to_se0:                 ; ignore the rest of this packet
        IN    R0, UIO_IN        ; D+0
        AND   R0, R3            ; D+1
        BNZ   discard_to_se0    ; D+2
        WAIT  8                 ; D+3..D+11
        IN    R0, UIO_IN        ; D+12  240 ns on: a crossover glitch is over
        AND   R0, R3            ; D+13
        BNZ   discard_to_se0    ; D+14  not an EOP: still the damaged packet
wait_j:
        LDI   R1, 3             ; three J samples before re-arming
j_poll:
        IN    R0, UIO_IN
        AND   R0, R3
        XOR   R0, R2
        XOR   R0, R3            ; Z iff the sampled level was J
        BNZ   wait_j
        SUB   R1, R2
        BNZ   j_poll            ; J samples are seven cycles apart
        JMP   idle
.endcyclesec
