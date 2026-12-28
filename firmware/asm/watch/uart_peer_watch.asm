;   uart_peer_watch.asm -- uart_peer.asm for the watch layout (issue #886,
; DR 0034 section 7): a returning slower bus stops drawing replies.
;
; A slower protocol on the same wire looks to this peer like lone low pulses:
; one dominant bit of 125 kbit/s CAN is 8 us low, which reads as a clean 8N1
; byte 0x80. Replying to each one puts a second wire (W1) into the
; classifier's burst, and the protocol that replaced UART is then never named.
; 0x80 is also an ordinary byte of a UART conversation, so the byte alone
; cannot decide. The rule, with a flag in PM_ADDR (0 = armed, as at reset):
;
;   * a byte with a further edge (not 0xFF << k) is answered, and arms;
;   * a lone-pulse byte (0x00, 0x80, 0xC0, 0xE0, 0xF0, 0xF8, 0xFC, 0xFE,
;     0xFF) is answered only while armed; answering 0x80 disarms;
;   * a framing error disarms;
;   * after a dropped byte, a next start edge about 1066 cycles after the
;     stop sample arms again. That is uart_sender.asm retrying on its reply
;     timeout (window: about 945 to 1105 cycles). 125 kbit/s CAN edges are
;     multiples of 400 cycles apart, so none lands there.
;
; Answers go out on the same cycle as from uart_peer.asm.
;
; ---- uart_peer.asm's own header, unchanged ----
; uart_peer.asm -- 8N1 UART peer: answers every byte with that byte XOR
; 0x5A, forever (issue #885, epic #862 phase 1).
;
; The ISA is the product -- no UART peripheral exists; the peer is IN
; (pin read), WAIT (cycle count), OUT (pin write) and ordinary ALU ops,
; on the DR 0030 bus row (0030-emulator-pin-map-and-flash-layout.md,
; section 3):
;
; BIT-PERIOD-CYCLES 50
;
;   RXD (W2)   uio[6], read through UIO_IN; idle HIGH, kept by the
;               other end or a pull-up on the bench
;   TXD (W1)   uio[5], written through UIO_OUT; push-pull,
;               UIO_DIR = 0x20, UIO_OD left at its reset 0
;
; Nominal 1,000,000 baud at the target 50 MHz clock of target-spec
; row 4 -- arithmetic at an unconfirmed clock; the claim is the cycle
; count, the same 50 cycles/bit as uart_tx.asm and uart_rx.asm.
;
; The conversation, half duplex with one byte outstanding:
;
;   1. IDLE WINDOW. At start, and after every framing error, the line
;      must show no low level for 500 cycles (100 polls of 5 cycles:
;      one whole 10-bit frame time). A frame in progress puts a start
;      edge on the line within 10 bit times of the last one, so a
;      peer started in the middle of traffic waits for that traffic
;      to end instead of taking a data bit for a start bit. Every low
;      sample restarts the window.
;   2. RECEIVE. A 3-cycle poll finds the start edge; the first data
;      bit is sampled 73 cycles after the detecting IN (the centre of bit 0
;      to within about +-1.5 cycles); every later sample is exactly
;      50 cycles after the one before, and nothing between samples
;      branches on pin data. After a clean frame step 2 runs again at
;      once: the verified stop bit is the proof that the line is sane.
;   3. FRAME CHECK. The stop bit must read 1. A stop bit that reads 0
;      is a framing error: the byte is dropped and step 1 runs again.
;   4. REPLY. The clean byte XOR 0x5A goes out LSB-first, beginning
;      after the rest of the stop bit plus a 10-cycle guard (a sender
;      re-arms its edge detect in that time: it cannot receive while
;      it sends, either). The reply's stop bit is held a full bit time
;      before step 2 runs again.
;
; An echo cannot be mistaken for this peer: a wiring loop returns the
; byte unchanged, and the reply has bits 1, 3, 4 and 6 of the byte toggled.
;
; Stopping (DR 0027). Engine 0 stops this engine with ENG_CTRL at any
; moment, mid-frame included. The engine's core resets, so UIO_DIR,
; UIO_OD and both port registers return to 0 and every uio pin is
; released: TXD floats, and the pull-up on W1 (the transceiver's or
; the bench kit's, DR 0030 section 4) holds it HIGH, the level the
; peer itself drives between frames. Nothing is left driven.
;
; There is no sample-mark or frame-error output: on the bus row every
; uio bit is a flash pin or a bus wire.
;
; Registers: R0 = shift accumulator (bits enter at bit 7, shift right,
;            so d0 lands in bit 0 after 8 samples); then the reply
;            byte and the transmit shift register
;            R1 = 0x40 (the RXD mask) while receiving; 0x5A for one
;            instruction; 8 (the bit count) while transmitting
;            R2 = pin sample / pin image / scratch
;            R3 = constant 1 (loop decrement; transmit data-bit mask)
;
; Timing, all in core cycles (DR 0001: every instruction 1 cycle, WAIT
; imm8 = imm8 + 1):
;
;   receive bit span   IN + AND + SHF + SHF + OR + WAIT 44 (45) = 50,
;                      sample IN to sample IN
;   transmit bit span  MOV + AND + 5 SHF + OUT + SHF + SUB
;                      + WAIT 38 (39) + BNZ               = 50, OUT to OUT
;   START -> D0        WAIT 41 (42) after the START OUT
;   D7 -> STOP         WAIT 5 (6) after the loop's fall-through BNZ
;
; The only pin-dependent branches are the idle-window and start-edge
; handshakes and the stop-bit choice, all taken after the last sample
; of a frame or before the first, never between samples (DR 0001
; 'Timing model'); the assembler's data-dependent-latency lint warns
; on each.

        LDI   R1, 0x40          ; RXD mask, loop-decrement share: see the register note
        LDI   R3, 0x01          ; the constant 1 (no SUBI in the ISA)
        LDI   R2, 0x20          ; the TXD idle image: the line idles HIGH
        OUT   UIO_OUT, R2       ; write it before the pin is enabled (uio_out resets to 0)
        WCTL  UIO_DIR, R2       ; drive TXD (uio[5]) push-pull; UIO_OD stays 0

; ---- 1. the idle window (start of program, and after a framing error)
idle:
        LDI   R0, 100           ; the idle window: 100 polls x 5 cycles = 500 cycles,
                               ; one whole 10-bit frame time with no low level
idle_l:
        IN    R2, UIO_IN
        AND   R2, R1
        BZ    idle              ; a low level: the window starts again
        SUB   R0, R3
        BNZ   idle_l
; ---- 2. start-edge detect: loop while the line is high
poll:
        IN    R2, UIO_IN
        AND   R2, R1
        BNZ   poll
        XOR   R0, R0            ; a fresh accumulator
        WAIT  68            ; 69 cycles -> the first sample IN retires 73
                               ; cycles after the detecting IN, ~1.5 bit periods
sample0:

; ---- data bit 0
        IN    R2, UIO_IN        ; SAMPLE (bit centre)
        AND   R2, R1            ; RXD is bit 6: nothing else survives
        SHF   R2, LEFT          ; move the sampled bit up to bit 7 (one shift from bit 6)
        SHF   R0, RIGHT         ; make room at bit 7
        OR    R0, R2            ; insert
        WAIT  44            ; 45 cycles: the span to the next sample is 50

; ---- data bit 1
        IN    R2, UIO_IN        ; SAMPLE (bit centre)
        AND   R2, R1            ; RXD is bit 6: nothing else survives
        SHF   R2, LEFT          ; move the sampled bit up to bit 7 (one shift from bit 6)
        SHF   R0, RIGHT         ; make room at bit 7
        OR    R0, R2            ; insert
        WAIT  44            ; 45 cycles: the span to the next sample is 50

; ---- data bit 2
        IN    R2, UIO_IN        ; SAMPLE (bit centre)
        AND   R2, R1            ; RXD is bit 6: nothing else survives
        SHF   R2, LEFT          ; move the sampled bit up to bit 7 (one shift from bit 6)
        SHF   R0, RIGHT         ; make room at bit 7
        OR    R0, R2            ; insert
        WAIT  44            ; 45 cycles: the span to the next sample is 50

; ---- data bit 3
        IN    R2, UIO_IN        ; SAMPLE (bit centre)
        AND   R2, R1            ; RXD is bit 6: nothing else survives
        SHF   R2, LEFT          ; move the sampled bit up to bit 7 (one shift from bit 6)
        SHF   R0, RIGHT         ; make room at bit 7
        OR    R0, R2            ; insert
        WAIT  44            ; 45 cycles: the span to the next sample is 50

; ---- data bit 4
        IN    R2, UIO_IN        ; SAMPLE (bit centre)
        AND   R2, R1            ; RXD is bit 6: nothing else survives
        SHF   R2, LEFT          ; move the sampled bit up to bit 7 (one shift from bit 6)
        SHF   R0, RIGHT         ; make room at bit 7
        OR    R0, R2            ; insert
        WAIT  44            ; 45 cycles: the span to the next sample is 50

; ---- data bit 5
        IN    R2, UIO_IN        ; SAMPLE (bit centre)
        AND   R2, R1            ; RXD is bit 6: nothing else survives
        SHF   R2, LEFT          ; move the sampled bit up to bit 7 (one shift from bit 6)
        SHF   R0, RIGHT         ; make room at bit 7
        OR    R0, R2            ; insert
        WAIT  44            ; 45 cycles: the span to the next sample is 50

; ---- data bit 6
        IN    R2, UIO_IN        ; SAMPLE (bit centre)
        AND   R2, R1            ; RXD is bit 6: nothing else survives
        SHF   R2, LEFT          ; move the sampled bit up to bit 7 (one shift from bit 6)
        SHF   R0, RIGHT         ; make room at bit 7
        OR    R0, R2            ; insert
        WAIT  44            ; 45 cycles: the span to the next sample is 50

; ---- data bit 7
        IN    R2, UIO_IN        ; SAMPLE (bit centre)
        AND   R2, R1            ; RXD is bit 6: nothing else survives
        SHF   R2, LEFT          ; move the sampled bit up to bit 7 (one shift from bit 6)
        SHF   R0, RIGHT         ; make room at bit 7
        OR    R0, R2            ; insert
        WAIT  44            ; 45 cycles: the span to the next sample is 50

; ---- 3. the stop bit (bit 7's WAIT 44 above spans to this sample)
        IN    R2, UIO_IN        ; SAMPLE the stop bit
        AND   R2, R1            ; Z iff the stop bit read 0
        BZ    framing           ; framing error: the line is not trusted;
                               ; wait out a whole frame time

; ---- 4. the reply
        LDI   R2, 0xFF
        XOR   R2, R0            ; x = NOT byte
        MOV   R1, R2
        ADD   R1, R3            ; x + 1 (R3 = 1)
        AND   R1, R2            ; Z iff x = 2^k - 1: the byte is one low pulse
        BNZ   edges
        RCTL  R2, PM_ADDR       ; a lone pulse: answered only while armed
        AND   R2, R3
        BNZ   drop
        LDI   R2, 0x80
        XOR   R2, R0
        BNZ   lone
        WCTL  PM_ADDR, R3       ; 0x80 answered: disarm
        JMP   reply
lone:
        WAIT  0             ; 1 cycle: every path reaches reply together
        JMP   reply
edges:
        LDI   R2, 0
        WCTL  PM_ADDR, R2       ; more than one pulse: a UART frame, arm
        WAIT  4             ; 5 cycles
        JMP   reply
reply:
        LDI   R1, 0x5A
        XOR   R0, R1            ; the reply byte
        WAIT  13            ; 14 cycles: with the 14-cycle check above, the
                               ; same START OUT cycle as uart_peer.asm
        LDI   R1, 8             ; data-bit trip count (assemble-time literal)
        LDI   R2, 0
        OUT   UIO_OUT, R2       ; START bit (anchor)
        WAIT  41            ; 42 cycles -> the first data bit lands exactly
                               ; 50 cycles after the start bit
        .cyclesec uart_peer_bit
tx_bit:
        MOV   R2, R0            ; isolate the next bit (d0 first)
        AND   R2, R3            ; R3 = 1: the data-bit mask
        SHF   R2, LEFT          ; move it up to bit 5
        SHF   R2, LEFT          ; move it up to bit 5
        SHF   R2, LEFT          ; move it up to bit 5
        SHF   R2, LEFT          ; move it up to bit 5
        SHF   R2, LEFT          ; TXD is bit 5
        OUT   UIO_OUT, R2       ; drive the data bit (anchor)
        SHF   R0, RIGHT         ; next bit into position
        SUB   R1, R3            ; count down (never pin data)
        WAIT  38            ; 39 cycles: pads the body to 50 cycles
        BNZ   tx_bit
        .endcyclesec
        WAIT  5             ; 6 cycles -> STOP lands 50 cycles after D7
        LDI   R2, 0x20
        OUT   UIO_OUT, R2       ; STOP bit (TXD idle HIGH)
        WAIT  46            ; 47 cycles: the rest of the STOP bit
        LDI   R1, 0x40          ; the RXD mask for the next frame
        JMP   poll              ; a clean frame: re-arm at once

; ---- a dropped byte: watch for the next start edge and time it
drop:
        LDI   R1, 0x40          ; restore the RXD mask
        LDI   R0, 219           ; 219 polls x 5 cycles = 1095 cycles
dpoll:
        IN    R2, UIO_IN
        AND   R2, R1
        BZ    dstart
        SUB   R0, R3
        BNZ   dpoll
        JMP   poll              ; quiet for longer than a sender's timeout
dstart:
        LDI   R2, 0xE0
        AND   R2, R0            ; Z iff under 32 polls were left
        BNZ   dearly
        WCTL  PM_ADDR, R2       ; R2 = 0: a sender's retry, arm
dearly:
        XOR   R0, R0            ; a fresh accumulator
        WAIT  64            ; -> the first sample about 73 cycles after the
                               ; detecting IN
        JMP   sample0

framing:
        WCTL  PM_ADDR, R3       ; disarm
        JMP   idle
