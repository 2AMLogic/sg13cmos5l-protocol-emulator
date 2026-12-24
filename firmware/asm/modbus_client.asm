; modbus_client.asm -- Modbus RTU client on the bus row, 8N2 at 434 core
; cycles per bit, issue #893 (epic #888 phase 2; roster #890, Board A).
;
; Firmware on the frozen ISA (DR 0017), no RTL change and no hardware
; peripheral except DR 0015's P1 CRC step: the UART framing (start, 8
; data, two stops), the 3.5-character silent interval, the reply
; timeout and the retry are all instructions -- IN, OUT, WAIT,
; WCTL/RCTL and ordinary ALU ops. CRC-16/MODBUS is the P1 primitive
; (poly 0xA001 reflected, init 0xFFFF), eight steps per WCTL CRC_BYTE.
;
; BIT-PERIOD-CYCLES 434
;
; 434 cycles x 20 ns = 8.68 us = 115,207 baud at the unconfirmed 50 MHz
; nominal: the bit period of `modbus_rtu.asm`, the committed server this
; client talks to (same 8N2 framing, same slave 0x11).
;
; Pins (DR 0030 section 3, the bus row's Modbus row; DE on W0, TX on
; W1, RX on W2), all through an external RS-485 transceiver:
;   DE   uio bit 4 (driver enable, to DE and /RE together)
;   TX   uio bit 5 (the transceiver's D input; idle HIGH)
;   RX   uio bit 6 (the transceiver's R output; idle HIGH)
; The image writes UIO_DIR = 0x30 once: TX and DE are push-pull outputs
; (DR 0030's `modbus` pin mode 0x30/0x00). A stopped engine (DR 0027
; ENG_CTRL stop, or rst_n) drops UIO_DIR to 0x00, so both lines are
; released: with DE released the transceiver's driver is off and the
; bias resistors hold the bus idle, and TX -- which reads low on a
; stopped engine -- reaches no pad. Every UIO_OUT image is one of
; 0x20 (idle: TX high, DE low), 0x10 (DE high, TX low: the start bit
; and a zero data bit), 0x30 (DE high, TX high: a one data bit and the
; stop bits) or 0x20 | (bit << 5) inside the data-bit loop.
;
; Client scope (what the program implements, and what it does not):
;   - an endless loop of two requests to slave 0x11: function 0x06
;     writes a 16-bit value to holding register 0, then function 0x03
;     reads the two-register map (start 0x0000, count 0x0002). Each
;     0x06 writes a value 0x1111 larger than the last one (the first
;     is 0x1234), so every write carries a fresh value.
;   - every reply is CRC-checked (the residual over the whole frame
;     must be 0x0000); the 0x03 reply is also checked for the value the
;     client itself wrote (reply bytes 3-4 against the shadow value).
;   - a reply that fails the CRC, fails a stop-bit check, carries the
;     wrong value, or does not start within the timeout, is dropped and
;     the SAME request is sent again, for as long as it takes. The
;     client only moves on to the other function after a good reply, so
;     what it sends next is the observable verdict on the last reply.
;   - before every request the client waits for 3.5 character times of
;     continuous silence on RX (RTU framing), restarting the window
;     whenever the line is low, so a client started in the middle of
;     another node's frame transmits nothing until the bus is idle.
;   - the reply timeout is TWO silent rounds of 255 x 66 = 16,830
;     cycles each (33,660 cycles, 7.0 character times): the committed
;     server's reply starts about 19,636 cycles after the request ends
;     (firmware/README.md), and one round would expire before it.
;   - a reply ends when RX stays high for one round (16,830 cycles:
;     3.9 character times, the 3.5-character frame delimiter and a
;     little more); the reply's length is not assumed.
;   - exception responses, other functions, broadcasts and other slave
;     addresses are NOT implemented: the client issues the two requests
;     above and nothing else.
;
; No data memory exists (DR 0001), so the program memory DR 0012 exposes
; at run time IS the data memory. The serial loader stops at the last
; instruction word, so every data word is written by the program before
; it is read (the code stays below 0xE7 = 231 words):
;
;   0xE7-0xEF   the reply buffer: every received byte in the HIGH half
;               of its own word, in the order it arrived (nine bytes at
;               most: the 0x03 reply).
;   0xF0-0xF7   the request buffer, one byte per word in the HIGH half:
;               0x11, function, 0x00, 0x00, two data bytes, CRC low,
;               CRC high. For 0x06 the data are the value; for 0x03 they
;               are 0x00, 0x02.
;   0xF8        the shadow value {high, low}: what the last 0x06 wrote,
;               which the next 0x03 reply must carry back.
;
; Registers. Transmit path: R0 the byte (LSB first: the bit leaves from
;   bit 0), R1 the constant 1 (the data-bit mask and the bit counter's
;   step), R2 the pin image, R3 the DE constant 0x10. The image is built
;   with five left shifts, which move the isolated bit to the TX pin at
;   bit 5; the bit period has room for them. Receive path: R0 the shift
;   accumulator (bits enter at bit 7, shift right), R1 the constant 0x40
;   (the RX pin mask AND the bit-pair counter's step), R2 the pin
;   sample, R3 the bit-pair counter (0 + 4 x 0x40 = 0x100: zero exactly
;   after the eighth bit). Polls: R1 the RX mask, R0 the constant 1, R3
;   the 255-pass counter. LINE_CFG (P2's configuration byte, which this
;   image otherwise never uses) is the round counter of the reply wait.

        LDI   R1, 0x40          ; the RX pin mask (uio bit 6)
        LDI   R2, 0x20          ; idle image: TX high, DE low
        OUT   UIO_OUT, R2
        LDI   R2, 0x30          ; DR 0030's modbus pin mode: TX | DE
        WCTL  UIO_DIR, R2       ; push-pull (uio_out is the idle image
                                ;  already, so neither line glitches)
        LDI   R2, 0x2F          ; P1: width 16, reflected
        WCTL  CRC_CFG, R2
        LDI   R2, 0x01          ; polynomial 0xA001, low byte first
        WCTL  CRC_POLY, R2
        LDI   R2, 0xA0
        WCTL  CRC_POLY, R2
        LDI   R0, 0x12         ; the first value: 0x1234
        LDI   R3, 0x34
        LDI   R2, 0xF8
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R3   ; 0xF8 = the shadow value
        LDI   R2, 0x06         ; the first request: 0x06, register 0

; ---- build a request: R2 = function, {R0, R3} = its last two bytes -----
; One byte per word, in the high half (the transmit loop sends one byte
; per word); the low half is never read. Words 0xF0..0xF5.
build:  LDI   R1, 0xF0
        WCTL  PM_ADDR, R1
        LDI   R1, 0x11         ; the slave address
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
        WCTL  PM_DATA_HI, R2   ; the function
        WCTL  PM_DATA_LO, R2
        XOR   R1, R1           ; start address 0x0000 / register 0
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3   ; main appends the CRC at 0xF6..0xF7

; ---- main: CRC the request, wait for silence, send it, take the reply --
main:   LDI   R2, 0x2F
        WCTL  CRC_CFG, R2      ; (re)configure, and rewind P1's pointer
        LDI   R2, 0xFF
        WCTL  CRC_STATE, R2
        WCTL  CRC_STATE, R2    ; state = 0xFFFF (bytes 0 and 1)
        LDI   R2, 0xF0
        WCTL  PM_ADDR, R2
        LDI   R3, 6            ; six payload bytes, one per word
        LDI   R1, 1
crc_w:  RCTL  R0, PM_DATA_HI
        WCTL  CRC_BYTE, R0     ; 9 cycles: eight P1 steps
        RCTL  R0, PM_DATA_LO   ; dummy read; advances PM_ADDR
        SUB   R3, R1
        BNZ   crc_w            ; PM_ADDR = 0xF6 here
        LDI   R2, 0x2F
        WCTL  CRC_CFG, R2      ; rewind for the read-out
        RCTL  R0, CRC_NEXT     ; CRC low
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0   ; 0xF6 = CRC low
        RCTL  R0, CRC_NEXT     ; CRC high
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0   ; 0xF7 = CRC high
        LDI   R2, 0x2F
        WCTL  CRC_CFG, R2      ; rewind again
        LDI   R2, 0xFF
        WCTL  CRC_STATE, R2
        WCTL  CRC_STATE, R2    ; and seed 0xFFFF for the reply
        LDI   R1, 0x40
        LDI   R0, 1            ; the poll counters' step

; ---- the silent interval: 3.5 characters (16,709 cycles) with RX high --
; One pass is IN+AND+BZ+WAIT+SUB+BNZ = 86 cycles; 255 passes = 21,930.
; The count restarts at the last LOW sample, so it also covers the stop
; bits and trailing one bits of the frame before (up to 10 bit periods,
; 4,340 cycles) on top of the 16,709 owed after them. A frame in progress
; at start is waited out to its end.
idle:   LDI   R3, 0xFF
idle_w: IN    R2, UIO_IN
        AND   R2, R1
        BZ    idle             ; the bus is busy
        WAIT  80
        SUB   R3, R0
        BNZ   idle_w

; ---- transmit the eight request bytes (six payload, two CRC) -----------
tx:     LDI   R2, 0xF0
        WCTL  PM_ADDR, R2      ; transmit from the request buffer
        LDI   R1, 1             ; the data-bit mask and counter step
        LDI   R3, 0x10          ; the DE constant
        LDI   R2, 0x30          ; driver enable, TX still high
        OUT   UIO_OUT, R2
        WAIT  255               ; driver-enable setup (256 cycles)
tx_b:   LDI   R2, 8
        WCTL  LINE_CFG, R2      ; the bit counter
        RCTL  R0, PM_DATA_HI    ; the byte (2 cycles)
        RCTL  R2, PM_DATA_LO    ; advances PM_ADDR
        LDI   R3, 0x10          ; DE, TX low (the loop exit test uses R3)
        OUT   UIO_OUT, R3       ; START bit
.cyclesec modbus_client_tx_start
        WAIT  255               ; 256 + 168 + MOV..OUT(10) = 434
        WAIT  167
.endcyclesec
tx_bl:  MOV   R2, R0
        AND   R2, R1            ; the data bit, at bit 0
        SHF   R2, LEFT          ; five shifts: bit 0 -> the TX pin at
        SHF   R2, LEFT          ;  bit 5
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        LDI   R3, 0x10          ; the DE constant
        OR    R2, R3            ; image = DE | bit << 5
        OUT   UIO_OUT, R2       ; the whole loop body is one bit period:
        SHF   R0, RIGHT         ;  15 logic + 256 + 163 = 434 (the
        RCTL  R2, LINE_CFG      ;  OUT-to-OUT span: the OUT is inside)
        SUB   R2, R1
        WCTL  LINE_CFG, R2
.cyclesec modbus_client_tx_bit
        WAIT  255
        WAIT  162
        BNZ   tx_bl
.endcyclesec
        WAIT  7                 ; data bit 7: 4 + 419 + BNZ + 8 + LDI + OUT
        LDI   R2, 0x30          ;  = 434
        OUT   UIO_OUT, R2       ; STOP bit 1
.cyclesec modbus_client_tx_stop1
        WAIT  255
        WAIT  176               ; 256 + 177 + OUT = 434
.endcyclesec
        OUT   UIO_OUT, R2       ; STOP bit 2
.cyclesec modbus_client_tx_stop2
        WAIT  255               ; 256 + 167 + the 11 cycles of loop tail,
        WAIT  166               ;  reload and OUT = 434 to the next START
.endcyclesec
        LDI   R3, 0xF8          ; the pointer passes 0xF8 when the
        RCTL  R2, PM_ADDR       ;  eighth byte has been sent
        SUB   R2, R3
        BNZ   tx_b
        WAIT  150               ; driver-disable hold (~half a bit)
        LDI   R2, 0x20          ; idle image: TX high, DE low
        OUT   UIO_OUT, R2       ; the driver is released

; ---- receive the reply ---------------------------------------------------
        LDI   R1, 0x40          ; the RX pin mask again
        LDI   R0, 1             ; and the counters' step
        LDI   R2, 0xE7
        WCTL  PM_ADDR, R2      ; the reply buffer
        LDI   R2, 2
        WCTL  LINE_CFG, R2      ; two silent rounds before the first
rx_go:  LDI   R3, 0xFF          ;  character (the reply timeout)
rx_poll:IN    R2, UIO_IN
        AND   R2, R1
        BZ    rx_start          ; a start edge
        WAIT  60
        SUB   R3, R0
        BNZ   rx_poll           ; one silent round: 16,830 cycles
        RCTL  R2, LINE_CFG
        SUB   R2, R0
        WCTL  LINE_CFG, R2
        BNZ   rx_go             ; still waiting for the reply
        ; the reply is over, or never came: the residual decides
        LDI   R2, 0x2F
        WCTL  CRC_CFG, R2       ; rewind for the read-out
        RCTL  R0, CRC_NEXT
        RCTL  R2, CRC_NEXT
        OR    R0, R2            ; 0 iff the whole frame's residual is 0
        BNZ   main              ; bad CRC, truncated, or no reply: retry

; ---- a good reply: which request was it? --------------------------------
        LDI   R2, 0xF1
        WCTL  PM_ADDR, R2
        RCTL  R3, PM_DATA_HI    ; the function byte of the request sent
        LDI   R2, 0x03
        SUB   R3, R2            ; function - 3
        BNZ   was_write
        ; a 0x03 reply: its bytes 3-4 (reply words 0xEA-0xEB) are register 0,
        ; which must read back the value this client wrote
        LDI   R2, 0xEA
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R2, PM_DATA_LO    ; dummy read; advances PM_ADDR
        RCTL  R2, PM_DATA_HI    ; {R0, R2} = the value read
        LDI   R3, 0xF8
        WCTL  PM_ADDR, R3
        RCTL  R3, PM_DATA_HI
        SUB   R0, R3            ; high byte
        BNZ   main              ; not our value: read again
        RCTL  R3, PM_DATA_LO
        SUB   R2, R3            ; low byte
        BNZ   main
        ; a fresh value: += 0x1111
        LDI   R3, 0xF8
        WCTL  PM_ADDR, R3
        RCTL  R0, PM_DATA_HI
        RCTL  R2, PM_DATA_LO    ; PM_ADDR -> 0xF9
        LDI   R3, 0x11
        ADD   R0, R3
        ADD   R2, R3
        LDI   R3, 0xF8
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R2    ; the new shadow value
        MOV   R3, R2
        LDI   R2, 0x06          ; the next request: 0x06 of that value
        JMP   build
was_write:
        ; the next request: 0x03, start 0 count 2
        LDI   R0, 0x00
        LDI   R3, 0x02
        LDI   R2, 0x03
        JMP   build

; ---- one character: poll jitter up to 66 cycles, so the first sample is
; placed 618 + (0..66] cycles after the edge: 184 cycles inside bit 0
rx_start:
        WAIT  255               ; BZ + 256 + 256 + 102 + XOR + LDI + IN
        WAIT  255               ;  = 618 to the centre region of data bit 0
        WAIT  101
        XOR   R0, R0            ; the accumulator
        LDI   R3, 0             ; the bit-pair counter
.cyclesec modbus_client_rx_pair
rx_pair:IN    R2, UIO_IN         ; SAMPLE (bit centre)
        AND   R2, R1
        SHF   R2, LEFT          ; bit 6 -> bit 7
        SHF   R0, RIGHT         ; make room
        OR    R0, R2            ; insert (the loop body is 868 = 2 x 434)
        WAIT  255               ; 5 + 256 + 173 + IN(1) = 434
        WAIT  172
        IN    R2, UIO_IN         ; SAMPLE
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        ADD   R3, R1            ; count += 0x40; Z on the fourth pass
        WAIT  255               ; 6 + 256 + 171 + BNZ + IN = 434
        WAIT  170
        BNZ   rx_pair
.endcyclesec
        IN    R2, UIO_IN         ; first stop-bit SAMPLE
        AND   R2, R1
        XOR   R2, R1            ; 0 iff the stop bit read 1
        BNZ   main              ; framing error: drop the frame, retry
        WAIT  255               ; 4 + 256 + 173 + IN = 434
        WAIT  172
        IN    R2, UIO_IN         ; second stop-bit SAMPLE
        AND   R2, R1
        XOR   R2, R1
        BNZ   main              ; framing error
        WCTL  CRC_BYTE, R0      ; the byte into the residual (9 cycles)
        WCTL  PM_DATA_HI, R0    ; and into the reply buffer
        WCTL  PM_DATA_LO, R0    ; (2 cycles) PM_ADDR advances
        LDI   R0, 1             ; the counters' step again
        LDI   R2, 1
        WCTL  LINE_CFG, R2      ; one silent round ends the reply
        JMP   rx_go
