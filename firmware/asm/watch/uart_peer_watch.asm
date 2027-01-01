; uart_peer_watch.asm -- 8N1 UART peer: answers every byte with that byte XOR
; 0x5A while the sender waits on separate UART wires (issues #885, #886).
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
;   START -> D0        42 cycles of echo check and padding after START OUT
;   D7 -> STOP         WAIT 5 (6) after the loop's fall-through BNZ
;
; Watch layout (DR 0034 section 7). A CAN transceiver returns everything we
; drive on TXD to RXD; a UART sender does not. So RXD low just before our
; START means someone else is driving: skip this reply. RXD low during our
; START is either that transceiver or noise. Ask the wire: drive TXD high,
; low once more, then high again. An RXD that does not follow all three edges
; was noise: the sender's retry is answered. An RXD that does is an echo, and
; each further echo with no clean START in between doubles our silence, so
; that Engine 1 can judge clean CAN traffic while noise that happens to match
; once costs one reply. This peer does not name a protocol.

        LDI   R1, 0x40          ; RXD mask, loop-decrement share: see the register note
        LDI   R3, 0x01          ; the constant 1 (no SUBI in the ISA)
        LDI   R2, 0x20          ; the TXD idle image: the line idles HIGH
        OUT   UIO_OUT, R2       ; write it before the pin is enabled (uio_out resets to 0)
        WCTL  UIO_DIR, R2       ; drive TXD (uio[5]) push-pull; UIO_OD stays 0
        WCTL  PM_ADDR, R3       ; echo strike level 1: none since the last clean START
        WAIT  1                 ; the frozen peer's 3-clock poll phase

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
        BZ    idle              ; framing error: the line is not trusted;
                               ; wait out a whole frame time

; ---- 4. the reply
        LDI   R1, 0x5A
        XOR   R0, R1            ; the reply byte
        LDI   R1, 0x40          ; RXD mask for the samples below
        WAIT  24            ; 25 cycles: the rest of the stop bit plus a
                               ; 10-cycle guard, to the START OUT
        IN    R2, UIO_IN        ; START - 4: is the line still ours to use?
        AND   R2, R1
        BZ    rearm             ; low: someone else drives it, so no reply
        LDI   R2, 0
        OUT   UIO_OUT, R2       ; START bit (anchor)
        WAIT  23                ; sample at START + 25 clocks
        IN    R2, UIO_IN
        AND   R2, R1
        BZ    echo
        WCTL  PM_ADDR, R3       ; no echo, so no transceiver: clear the strikes
        LDI   R1, 8             ; transmit bit count
        WAIT  12                ; D0 still lands 50 clocks after START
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

; RXD read high before our START and low in the middle of it. Repeat the
; question with two more edges, 25 clocks (0.5 us) before each sample: a
; transceiver's loop delay is at most 0.255 us. Edges end at 1.70 us, samples
; at 2.20 us: inside one 125 kbit/s bit, and neither is a UART start bit.
echo:
        LDI   R2, 0x20
        OUT   UIO_OUT, R2       ; drive TXD high: an echo goes high
        WAIT  23
        IN    R2, UIO_IN
        AND   R2, R1
        BZ    rearm             ; still low: not our echo
        LDI   R2, 0
        OUT   UIO_OUT, R2       ; low again: an echo goes low
        WAIT  23
        IN    R0, UIO_IN        ; the reply byte is dropped: R0 is free
        LDI   R2, 0x20
        OUT   UIO_OUT, R2       ; drive high before judging the sample
        AND   R0, R1
        BNZ   rearm             ; stayed high: not our echo
        WAIT  21
        IN    R2, UIO_IN
        AND   R2, R1
        BNZ   deaf              ; high, low, high, low, high: an echo
; Noise: wait for 50 polls x 5 cycles = 5 us with no low level, then receive.
; The sender's retry is answered.
rearm:
        LDI   R0, 50
rearm_l:
        IN    R2, UIO_IN
        AND   R2, R1            ; R1 still holds the RXD mask
        BZ    rearm
        SUB   R0, R3
        BNZ   rearm_l
        JMP   poll

; RXD followed every edge. Either a transceiver shares this line or noise
; happened to match, and one exchange cannot tell them apart. So the silence
; starts at nothing and doubles: the Nth echo in a row with no clean START in
; between is followed by 0, 1, 3, 7, ... 127 low episodes of silence. On CAN
; every probe echoes, so we are soon quiet enough for Engine 1 to judge clean
; traffic. On UART one clean START resets the count. PM_ADDR holds the strike
; level 1, 2, 4, ... 128; LINE_CFG (7 bits) counts the episodes left.
deaf:
        RCTL  R2, PM_ADDR
        MOV   R0, R2
        SUB   R0, R3            ; level - 1 low episodes of silence
        SHF   R2, LEFT          ; the next echo in a row doubles the level
        OR    R2, R2            ; SHF sets no Z
        BZ    capped            ; 128 is the last level
        WCTL  PM_ADDR, R2
capped:
        WCTL  LINE_CFG, R0
        OR    R0, R0
        BZ    rearm             ; first echo: only this reply is lost
quiet:
        LDI   R0, 0             ; 256 consecutive high samples at 1 us spacing
quiet_sample:
        IN    R2, UIO_IN
        AND   R2, R1
        BZ    busy
        WAIT  44
        SUB   R0, R3
        BNZ   quiet_sample
        JMP   poll              ; UART can resume after idle, on any byte
busy:
        RCTL  R2, LINE_CFG
        SUB   R2, R3            ; one low episode less
        BZ    rearm
        WCTL  LINE_CFG, R2
busy_l:
        IN    R2, UIO_IN
        AND   R2, R1
        BZ    busy_l            ; count the episode once
        JMP   quiet
