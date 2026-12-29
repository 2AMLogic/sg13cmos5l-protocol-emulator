; i2c_target.asm -- bit-banged I2C target (issue #876, epic #863 phase 2).
;
; The other side of the I2C controllers (`i2c_std.asm` and its siblings):
; a target at 7-bit address 0x50 with ONE 8-bit register, running forever.
; It answers the address with ACK, stores every byte of a write in the
; register and ACKs it, and on a read sends the COMPLEMENT of the register
; MSB first, so a controller that writes a byte and reads it back gets a
; different, byte-dependent value: a real round trip through this target,
; never a wiring loopback (the roster's value-dependent reply, #890). A
; byte whose bit 7 is set is a "convert" command: until the next write,
; every read is preceded by a long SCL stretch while the target is busy.
;
; Nothing here is an I2C peripheral: the ISA is the product (CLAUDE.md).
; Every edge is polled through the core's real IN path.
;
; Pin plan: DR 0030's bus row (the emulator map, issue #865), not the
; controllers' uio[2] / uio[3]:
;   UIO_OUT bit 6 = SCL (W2), UIO_OUT bit 7 = SDA (W3)
; writing 1 RELEASES a line. The setup writes the idle image 0xC0 first
; and `WCTL UIO_OD` right after it (uio_out resets to 0x00, so enabling
; open-drain first would pull both lines low for a cycle). UIO_DIR stays
; at its reset value 0x00, which with UIO_OD = 0xC0 is DR 0030's I2C pin
; mode; uio_out bits 0-5 are never enabled.
;
; ONE mask register (R3 = 0x80, SDA's own bit) tests both lines, because
; SCL sits exactly one bit below SDA on this map: `IN ... AND R3` is Z
; when SDA is low, and `IN ... SHF LEFT ... AND R3` is Z when SCL is
; low (the shift moves SCL up under the mask). That leaves R0 = byte,
; R1 = bit counter, R2 = the sample. Moving either line breaks the
; program, which is why scripts/check_protocol_pin_roles.py holds it to
; the map's wires.
;
; The register lives in control space: `WCTL PM_ADDR` / `RCTL ... PM_ADDR`
; is a one-byte scratch (the PS/2 image does the same). No PM_DATA access
; is ever made, so no program word is written; PM_ADDR resets to 0x00, so
; a read before any write returns 0xFF.
;
; How a byte is received
; ----------------------
; After START (SDA falls while SCL is high) and the START hold (SCL falls),
; each bit is sampled when SCL is seen high, then the target waits for SCL
; to fall while watching SDA: SDA may not move while SCL is high, so a move
; there is a repeated START (it fell) or a STOP (it rose). Either one
; returns to the bus-free wait at any bit of any byte, so a controller that
; restarts mid-byte resynchronises this target at its next START. The
; address byte is received the same way and then compared: (byte ^ 0xA0)
; must be 0 (write) or 1 (read). Not this address: SDA stays released for
; the ninth clock (NACK) and the target waits for the bus to go free.
;
; The ninth clock. A byte for this target is ACKed by pulling SDA low in
; the low phase after the eighth bit; the pull is held until SCL falls
; again, and SDA is released in the low phase that follows -- the only
; place I2C lets SDA move. On a read the target drives each data bit in
; the low phase, releases SDA when the eighth bit's clock falls, and
; samples the controller's answer at the ninth clock's rise: low is ACK
; (send the byte again), released is NACK (done).
;
; Clock stretching
; ----------------
; A "convert" byte (bit 7 set) makes the target hold SCL low for 513
; cycles (.cyclesec target_stretch) after the address ACK of a read, SDA
; released, before the first data bit. A controller that polls the SCL
; line (`i2c_{fast,std}_sr_poll.asm`) simply waits; one that does not
; (`i2c_{fast,std}_sr.asm`: it raises SCL and samples on its own count)
; loses clocks exactly as it would on a board, which is the SR bench's own
; finding and this bench's negative control. The committed controller
; images all write 0x5A (bit 7 clear), so they meet an unstretched target.
; The target never pulls SCL at any other time.
;
; Timing. This target has no phase budgets of its own: it follows the
; controller's clock. Each poll loop is 4 cycles, and the target settles
; SDA within about 16 cycles of an SCL fall, so a controller with t_LOW
; and t_HIGH of at least 20 cycles (400 ns at the nominal 20 ns clock,
; unconfirmed) is followed; the committed controllers run 70 / 55 cycles
; (Fast) and 258 / 242 (Standard). Every `BZ` / `BNZ` on a pin-derived
; flag is a handshake branch (DR 0001's sanctioned case); the assembler's
; lint warns on each and the bench asserts the exact count. The
; `.cyclesec` report states the one fixed interval, the stretch.

; ---------------------------------------------------------------- setup
        LDI   R3, 0xC0        ; SCL | SDA released: the bus-idle image
        OUT   UIO_OUT, R3
        WCTL  UIO_OD, R3      ; DR 0030 I2C pin mode: both lines open-drain
        LDI   R3, 0x80        ; the mask register (SDA's bit), from here on

; ------------------------------------------------------ bus free, START
idle:   IN    R2, UIO_IN
        SHF   R2, LEFT        ; SCL -> bit 7
        AND   R2, R3          ; Z when SCL is low
        BZ    idle
        IN    R2, UIO_IN
        AND   R2, R3          ; Z when SDA is low
        BZ    idle
free:   IN    R2, UIO_IN      ; both lines high: wait for SDA to fall
        AND   R2, R3          ; Z when SDA is low
        BNZ   free
        IN    R2, UIO_IN      ; ... with SCL still high, or it was data
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    idle            ; SDA fell while SCL was low: not a START
start_hold:                   ; START: hold until SCL falls
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    addr_init
        JMP   start_hold

; ------------------------------------------------- byte 1: the address
addr_init:
        LDI   R1, 0x08        ; bit counter
        LDI   R0, 0x00        ; receive accumulator
addr_rise:                    ; SCL low: wait for the rise
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z while SCL is low
        BZ    addr_rise
        IN    R2, UIO_IN      ; SCL high: the bit is on SDA
        AND   R2, R3          ; Z when SDA is low
        SHF   R0, LEFT        ; (SHF leaves Z alone)
        BNZ   addr_hi1        ; SDA was high: a fall is a START
addr_hi0:                      ; SDA was low: a rise is a STOP
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    addr_fell
        IN    R2, UIO_IN      ; SDA, with SCL seen high just before
        AND   R2, R3          ; Z when SDA is low
        BZ    addr_hi0        ; SDA still low
        IN    R2, UIO_IN      ; ... and SCL still high just after
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    addr_fell          ; a data change after the fall
        JMP   idle            ; SDA rose while SCL high: STOP
addr_hi1:                      ; SDA was high: a fall is a START
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    addr_fell1
        IN    R2, UIO_IN      ; SDA, with SCL seen high just before
        AND   R2, R3          ; Z when SDA is low
        BNZ   addr_hi1        ; SDA still high
        IN    R2, UIO_IN      ; ... and SCL still high just after
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    addr_fell1          ; a data change after the fall
        JMP   start_hold      ; SDA fell while SCL high: START
addr_fell1:
        LDI   R2, 0x01
        OR    R0, R2          ; the bit was 1
addr_fell:
        LDI   R2, 0x01
        SUB   R1, R2          ; Z when the eighth bit is in
        BNZ   addr_rise

; --------------------------------------------- address match and ACK
addr_cmp:
        LDI   R2, 0xA0        ; 0x50 << 1 | W
        XOR   R2, R0          ; 0x00 = write, 0x01 = read, else not ours
        MOV   R1, R2
        SHF   R1, RIGHT
        OR    R1, R1          ; Z when (byte ^ 0xA0) is 0 or 1
        BNZ   idle            ; another target's address: SDA stays released
        MOV   R1, R2          ; 0 = write, 1 = read: what follows the ACK
        LDI   R2, 0x40         ; ACK: SDA low while SCL is low
        OUT   UIO_OUT, R2
ack_clk:                      ; the ninth clock rises
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z while SCL is low
        BZ    ack_clk
ack_high:                     ; SDA stays low until SCL falls
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    ack_fell
        JMP   ack_high
ack_fell:
        LDI   R2, 0xC0        ; SCL is low: release SDA
        OUT   UIO_OUT, R2
        OR    R1, R1          ; Z after a write's ACK, or after a data byte
        BNZ   read_phase

; ------------------------------------- a write: data byte(s) to store
data_init:
        LDI   R1, 0x08
        LDI   R0, 0x00
rx_rise:                      ; SCL low, SDA released: the next bit
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z while SCL is low
        BZ    rx_rise
        IN    R2, UIO_IN      ; SCL high: sample SDA
        AND   R2, R3          ; Z when SDA is low
        SHF   R0, LEFT
        BNZ   rx_hi1          ; SDA was high: a fall is a START
rx_hi0:                        ; SDA was low: a rise is a STOP
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    rx_fell
        IN    R2, UIO_IN      ; SDA, with SCL seen high just before
        AND   R2, R3          ; Z when SDA is low
        BZ    rx_hi0          ; SDA still low
        IN    R2, UIO_IN      ; ... and SCL still high just after
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    rx_fell          ; a data change after the fall
        JMP   idle            ; SDA rose while SCL high: STOP
rx_hi1:                        ; SDA was high: a fall is a START
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    rx_fell1
        IN    R2, UIO_IN      ; SDA, with SCL seen high just before
        AND   R2, R3          ; Z when SDA is low
        BNZ   rx_hi1          ; SDA still high
        IN    R2, UIO_IN      ; ... and SCL still high just after
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    rx_fell1          ; a data change after the fall
        JMP   start_hold      ; SDA fell while SCL high: START
rx_fell1:
        LDI   R2, 0x01
        OR    R0, R2          ; the bit was 1
rx_fell:
        LDI   R2, 0x01
        SUB   R1, R2          ; Z when the eighth bit is in
        BNZ   rx_rise
        WCTL  PM_ADDR, R0     ; a data byte: it is the register (last wins)
        LDI   R2, 0x40         ; ... and it is ACKed (R1 is 0: back to data)
        OUT   UIO_OUT, R2
        JMP   ack_clk

; --------------------------------------------------- a read: send it
read_phase:                   ; SCL low: the read address was ACKed
        RCTL  R0, PM_ADDR     ; the register; its complement is sent
        MOV   R1, R0
        AND   R1, R3          ; Z when bit 7 is clear (no convert pending)
        BZ    tx_loop
.cyclesec target_stretch
        OUT   UIO_OUT, R3     ; clock stretching: 0x80 = SCL low, SDA released
        WAIT  255
        WAIT  255             ; 513 cycles
.endcyclesec
        LDI   R1, 0x08        ; the first bit, set while SCL is still held
        MOV   R2, R0          ; low: SDA gets its whole setup time before
        AND   R2, R3          ; the clock the target itself lets rise
        XOR   R2, R3
        OR    R2, R1
        OUT   UIO_OUT, R2     ; (R1 without bit 6: SCL stays low)
        NOP
        NOP
        NOP                   ; 60 ns, then tx_loop releases SCL
tx_loop:                      ; SCL low: put the bit on SDA
        LDI   R1, 0x48        ; bit counter (bits 0-3) with bit 6, which
                              ; keeps SCL released in every image it goes into
tx_next:                      ; and again after each clock (R1 = 0x47..0x40)
        MOV   R2, R0
        AND   R2, R3          ; bit 7 of the register
        XOR   R2, R3          ; SDA low iff the register's bit is 1: its complement
        OR    R2, R1          ; ... with SCL released
        OUT   UIO_OUT, R2
tx_rise:                      ; wait for SCL to rise
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z while SCL is low
        BZ    tx_rise
        SHF   R0, LEFT        ; the next bit to bit 7
        LDI   R2, 0x01
        SUB   R1, R2          ; count--
        LDI   R2, 0x40
        XOR   R2, R1          ; Z when the eighth bit is out
        BNZ   tx_hold         ; not the last: SDA holds until SCL falls
tx_last:                      ; the eighth bit is on the line
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    tx_release
        JMP    tx_last
tx_hold:                      ; SDA holds while SCL is high
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BZ    tx_next         ; ... and moves once it has fallen
        JMP    tx_hold
tx_release:
        LDI   R2, 0xC0        ; release SDA for the controller's ACK/NACK
        OUT   UIO_OUT, R2
tx_ack:                       ; the ninth clock rises
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z while SCL is low
        BZ    tx_ack
        IN    R2, UIO_IN
        AND   R2, R3          ; Z when SDA is low: the controller ACKs
        BNZ   idle            ; NACK: the byte is done (STOP or Sr next)
tx_more:                      ; ACK: SCL falls, then the byte goes again
        IN    R2, UIO_IN
        SHF   R2, LEFT
        AND   R2, R3          ; Z when SCL is low
        BNZ   tx_more
        JMP   read_phase
