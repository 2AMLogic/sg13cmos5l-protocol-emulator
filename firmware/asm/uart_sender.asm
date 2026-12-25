; uart_sender.asm -- 8N1 UART sender: sends a fresh value, checks the
; reply, forever (issue #885, epic #862 phase 1). The other end of
; uart_peer.asm.
;
; The ISA is the product -- no UART peripheral exists; the sender is
; IN, WAIT, OUT and ordinary ALU ops on the DR 0030 bus row
; (0030-emulator-pin-map-and-flash-layout.md, section 3):
;
; BIT-PERIOD-CYCLES 50
;
;   RXD (W2)   uio[6], read through UIO_IN; idle HIGH
;   TXD (W1)   uio[5], written through UIO_OUT; push-pull,
;               UIO_DIR = 0x20, UIO_OD left at its reset 0
;   status     UO_OUT: a two-cycle pulse on bit 1 after an exchange
;               whose reply was right, on bit 0 after one that failed
;               (no reply in time, a framing error, or the wrong byte)
;
; 50 core cycles per bit, as uart_tx.asm / uart_rx.asm: 1,000,000 baud
; at the target 50 MHz clock of target-spec row 4, arithmetic at an
; unconfirmed clock; the claim is the cycle count.
;
; The conversation, half duplex with one byte outstanding:
;
;   1. IDLE WINDOW (at start, and after a framing error on the reply
;      line): no low level for 500 cycles, one whole 10-bit frame
;      time, so a sender started in the middle of traffic waits for
;      it to end. Every low sample restarts the window.
;   2. SEND v: START, 8 data bits LSB-first, STOP, 50 cycles each.
;   3. WAIT FOR THE REPLY with a timeout: the start-edge poll gives
;      up after 1000 cycles (200 polls of 5 cycles: 20 bit times).
;   4. CHECK: a stop bit that reads 1, and the byte equal to v XOR
;      0x5A. Right: v becomes v + 1 (mod 256) and the next exchange
;      sends that fresh value. Failed: the same v is sent again.
;      A lost reply therefore never stops the sender, and no value is
;      skipped: the wire always carries 0x5A, 0x5B, ... in order.
;
; The value lives in PM_ADDR, a plain read/write register this program
; otherwise never touches (it reads no table): the four registers are
; all busy while a reply is received.
;
; Stopping (DR 0027): Engine 0 stops this engine with ENG_CTRL at any
; moment; its core resets and every uio pin is released. The pull-up
; on W1 holds TXD HIGH (idle) while it floats.
;
; Registers: R0 = the byte being sent (transmit shift register); the
;            reply accumulator; the timeout count while polling
;            R1 = 0x40 (RXD mask); 8 (bit count) while transmitting
;            R2 = pin sample / pin image / scratch
;            R3 = constant 1 (decrement; transmit data-bit mask)
;
; Timing as in uart_peer.asm (receive and transmit spans of exactly 50
; cycles; the first sample 73 cycles after the detecting IN).

        LDI   R1, 0x40          ; RXD mask, loop-decrement share: see the register note
        LDI   R3, 0x01          ; the constant 1 (no SUBI in the ISA)
        LDI   R2, 0x20          ; the TXD idle image: the line idles HIGH
        OUT   UIO_OUT, R2       ; write it before the pin is enabled (uio_out resets to 0)
        WCTL  UIO_DIR, R2       ; drive TXD (uio[5]) push-pull; UIO_OD stays 0

        LDI   R0, 0x5A          ; the first value (its reply is 0x00)
        WCTL  PM_ADDR, R0       ; v lives here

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

; ---- 2. send v
send:
        RCTL  R0, PM_ADDR       ; v
        LDI   R1, 8             ; data-bit trip count (assemble-time literal)
        LDI   R2, 0
        OUT   UIO_OUT, R2       ; START bit (anchor)
        WAIT  41            ; 42 cycles -> the first data bit lands exactly
                               ; 50 cycles after the start bit
        .cyclesec uart_sender_bit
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

; ---- 3. wait for the reply, with a timeout
        LDI   R1, 0x40          ; the RXD mask
        LDI   R0, 200           ; 200 polls x 5 cycles = 1000 cycles
        WAIT  46            ; 47 cycles: the rest of the STOP bit
rpoll:
        IN    R2, UIO_IN
        AND   R2, R1
        BZ    rstart            ; the reply's start edge
        SUB   R0, R3
        BNZ   rpoll
        JMP   fail              ; no reply in 20 bit times
rstart:
        XOR   R0, R0            ; a fresh accumulator
        WAIT  68            ; 69 cycles -> the first sample 73 cycles
                               ; after the detecting IN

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

; ---- 4. check the reply (bit 7's WAIT 44 above spans to this sample)
        IN    R2, UIO_IN        ; SAMPLE the stop bit
        AND   R2, R1            ; Z iff the stop bit read 0
        BZ    rx_framing_error  ; stop bit 0: the exchange failed
        LDI   R1, 0x5A
        RCTL  R2, PM_ADDR       ; v
        XOR   R2, R1            ; what the peer must have sent: v XOR 0x5A
        XOR   R2, R0            ; Z iff the reply is that byte
        BNZ   fail
        WAIT  30            ; 31 cycles: the peer's stop bit ends and it
                               ; re-arms before the next START
        RCTL  R0, PM_ADDR       ; v + 1 (mod 256): a fresh value
        ADD   R0, R3
        WCTL  PM_ADDR, R0
        LDI   R2, 0x02
        OUT   UO_OUT, R2        ; status pulse: a good exchange
        LDI   R2, 0x00
        OUT   UO_OUT, R2
        JMP   send
fail:
        WAIT  30            ; let a late or foreign frame finish
        LDI   R2, 0x01
        OUT   UO_OUT, R2        ; status pulse: a failed exchange
        LDI   R2, 0x00
        OUT   UO_OUT, R2
        JMP   send              ; the same v again
rx_framing_error:
        LDI   R2, 0x01
        OUT   UO_OUT, R2        ; status pulse: a failed exchange
        LDI   R2, 0x00
        OUT   UO_OUT, R2
        JMP   idle              ; idle window, then v again
