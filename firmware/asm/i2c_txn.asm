; i2c_txn.asm -- bit-banged I2C controller for a HOST-SUPPLIED transaction:
; write N bytes to a 7-bit address, then read M bytes (issue #1045).
;
; One program serves every request. The request lives in a table at the end
; of the image, and the host tool firmware/tools/host_txn.py builds an
; image for a request by replacing that table in this program's committed
; image (table patching: the code never changes, so every request's image is
; the committed code plus a request table the tool writes deterministically).
; The table committed here is the default request: address 0x50, write
; 0x5A, read one byte -- the transaction of the fixed programs
; i2c_{fast,std}_sr*.asm, which this program generalises.
;
; The transfer: START, ADDR+W, ACK, N data bytes each followed by the
; peripheral's ACK, then either STOP (M = 0) or a repeated START, ADDR+R,
; ACK, M bytes driven by the peripheral -- the controller ACKs every byte but
; the last and NACKs the last -- then STOP. Every ACK slot is SAMPLED in the
; middle of the ninth SCL high phase (the #258 fix): a NACK on the address
; or on any write byte ends the transfer with STOP and an error status.
;
; Pins (DR 0010's I2C row, the plan of i2c_fast.asm / i2c_std.asm): SCL =
; uio[2] (0x04), SDA = uio[3] (0x08), both open-drain (UIO_OD = 0x0C,
; writing 1 releases the line). uio[7] (0x80) is the RESULT STROBE, push-pull,
; idle low: it pulses for one cycle under every result byte on uo_out.
;
; The result frame, as tagged pairs [tag][value], each byte strobed:
;   0x01 b   a read data byte, in bus order (first byte first)
;   0x02 s   the status, always the last pair: 0x00 OK, 0x01 NACK on the
;            address (write or read phase), 0x02 NACK on a write data byte.
; A run that stops before the status pair is a truncated result.
;
; The table. Every table word is an LDI the program never executes (the NEC
; IR and SWD programs' shape), read through DR 0012's PM_ADDR / PM_DATA_*
; port: the HIGH byte is the kind (the LDI's destination register), the LOW
; byte the value. host_txn.py writes the same words.
;   LDI R0, a    0x10aa  an address byte; the first is the W form (7-bit
;                         address << 1), the one after the M word the R form
;   LDI R1, d    0x14dd  a write data byte (N of them, 0..16)
;   LDI R2, M    0x18MM  end of the write data; M = the read byte count
;   LDI R3, k    0x1C0k  per read byte: k = 1 the controller ACKs this byte,
;                         k = 0 it is the last byte and the controller NACKs
; So the table is: address W, N write bytes, M, address R, M markers.
; Lengths: 0..16 write bytes and 0..16 read bytes; a longer request does not
; fit the 256-word store and host_txn.py refuses it before building anything.
;
; Timing, in core cycles, the Fast-mode (400 kHz class) budget of
; gen_i2c_sr.py: every ordinary data clock is t_LOW 70 + t_HIGH 55 (the
; transmit loop; the receive loop's high is 56), t_HD;STA 65, t_SU;STA 30 (the
; UM10204 Table 10 minimum), t_SU;STO 60. Phases that read the table or
; report a byte are longer than the minimum (the controller may hold SCL low;
; no data clock's high phase is shorter than its budget): the ninth clock's
; low phase before a write byte is 85, and the read byte's report stretches
; its ACK slot's low phase to 97. At the target-spec row 4 clock of 50 MHz
; (unconfirmed) 125 cycles is 2.5 us.
;
; Registers: R0 = the byte (~byte while transmitting, inverted sense while
; receiving), R1 = the 8-bit counter, R2 = scratch (masks, 1), R3 = the pin
; image for the next OUT. The inverted-data trick of i2c_fast.asm: R0 = ~byte
; shifted left, so after eight shifts it is 0 and the pin recipe yields SDA
; released for the ACK slot without a branch.
;
; Lint: the assembler's data-dependent-latency lint reports the ACK branches
; (BZ nak_a, the #258 sanctioned handshake) and the branches on
; table bytes read from program memory (the program's own constant table).

; ------------------------------------------------------------ setup (8)
        LDI   R3, 0x0C         ; bus idle: SCL high, SDA released, strobe low
        OUT   UIO_OUT, R3
        WCTL  UIO_OD, R3       ; SCL|SDA open-drain (after the OUT); uio[7] push-pull
        LDI   R3, 0x8C
        WCTL  UIO_DIR, R3      ; enable SCL, SDA and the strobe pin
        WAIT  255              ; bus free before the START
        LDI   R3, 0xBD         ; TABLE: the address of the first table word
        WCTL  PM_ADDR, R3

; --------------------------------------- START, address (write phase) (7)
        LDI   R3, 0x04         ; SCL high, SDA low
        OUT   UIO_OUT, R3      ; START: SDA falls while SCL high
        WAIT  62               ; t_HD;STA = 65 to the SCL fall
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; SCL falls; SDA stays low
        RCTL  R2, PM_DATA_HI   ; the address word (latches its low byte)
        RCTL  R0, PM_DATA_LO   ; R0 = the address byte, W form

; ----------------- a byte to send: R0 raw, SCL low, SDA released (14)
send_byte:
        LDI   R2, 0xFF
        XOR   R0, R2           ; ~byte
        LDI   R1, 8            ; the bit counter
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT        ; the MSB -> bit 3 (SDA)
        LDI   R2, 0x08
        AND   R3, R2
        XOR   R3, R2           ; R3 = SDA(bit), SCL low
        OUT   UIO_OUT, R3      ; SDA = the MSB while SCL is low
        JMP   tx_bit

; ------------------------------- the transmit bit loop: t_LOW 70, t_HIGH 55
tx_bit:
        WAIT  66               ; the SCL fall was the previous OUT
        LDI   R2, 0x04
        OR    R3, R2
        OUT   UIO_OUT, R3      ; SCL rises                         (t_LOW = 70)
        WAIT  42
        SHF   R0, LEFT         ; the next bit to the MSB
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        LDI   R2, 0x08
        AND   R3, R2
        XOR   R3, R2           ; the next bit's low image
        LDI   R2, 0x01
        SUB   R1, R2
        OUT   UIO_OUT, R3      ; SCL falls, SDA = the next bit       (t_HIGH = 55)
        BNZ   tx_bit
        ; after the eighth bit R0 = 0, so R3 = 0x08: SDA released for the ACK

; --------------------- an address ACK slot: sample mid-high (12)
ack_a:
        WAIT  66               ; t_LOW = 70 (the fall was 1 cycle ago)
        LDI   R2, 0x04
        OR    R3, R2
        OUT   UIO_OUT, R3      ; SCL rises
        WAIT  28               ; 30 cycles into the high phase
        IN    R2, UIO_IN
        AND   R2, R3           ; R3 = 0x0C: keeps SCL (1) and SDA
        XOR   R2, R3           ; Z = SDA released = NACK
        BZ    nak_a
        WAIT  20
        LDI   R3, 0x08
        OUT   UIO_OUT, R3      ; SCL falls, SDA released            (t_HIGH = 55)

; ------------------------ the next table word (SCL low, SDA released) (13)
next_word:
        RCTL  R3, PM_DATA_HI   ; the kind (latches the low byte)
        RCTL  R2, PM_DATA_LO   ; the value
        MOV   R1, R3           ; keep the kind
        LDI   R3, 0x08
        AND   R3, R1           ; kind bit 3: 0 a byte to send, 1 M / a marker
        BNZ   have_reads
        MOV   R0, R2           ; a write data byte, or the R-form address
        JMP   send_byte
have_reads:
        LDI   R3, 0x04
        AND   R3, R1           ; kind bit 2: 1 a read marker, 0 the M word
        BNZ   read_loop
        OR    R2, R2           ; R2 = M
        BZ    ok_stop          ; M = 0: nothing to read
        ; the repeated START (SCL low, SDA released); the next table word
        ; is the R-form address byte
        WAIT  55               ; t_LOW = 70 before the rise
        LDI   R3, 0x0C
        OUT   UIO_OUT, R3      ; SCL rises
        WAIT  28               ; t_SU;STA = 30
        LDI   R3, 0x04
        OUT   UIO_OUT, R3      ; repeated START: SDA falls while SCL high
        WAIT  59               ; t_HD;STA = 65 to the SCL fall
        RCTL  R2, PM_DATA_HI   ; the R-form address word
        RCTL  R0, PM_DATA_LO
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; SCL falls
        JMP   send_byte

; One ACK slot (ack_a) serves every byte the controller sends. On a NACK
; the status is told apart by the kind of the table word that supplied the
; byte (the word before the pointer): LDI R0 (0x10) an address, LDI R1
; (0x14) a write data byte.
nak_a:
        WAIT  20
        LDI   R3, 0x08
        OUT   UIO_OUT, R3      ; SCL falls
        RCTL  R2, PM_ADDR
        LDI   R3, 0x01
        SUB   R2, R3
        WCTL  PM_ADDR, R2      ; back to the sent byte's word
        RCTL  R2, PM_DATA_HI   ; its kind
        LDI   R0, 0x01         ; STATUS_ADDR_NACK
        LDI   R3, 0x04
        AND   R3, R2           ; kind bit 2: 1 a write data byte
        BZ    stop_seq
        LDI   R0, 0x02         ; STATUS_DATA_NACK
        JMP   stop_seq

; ------------------------------- receive a byte: SCL low, SDA released (5)
read_loop:
        LDI   R1, 8
        LDI   R0, 0x00         ; the accumulator (inverted sense)
        LDI   R3, 0x08         ; SCL low (next_word leaves the kind bit in R3)

; --------------------------- the receive bit loop: t_LOW 70, t_HIGH 56 (18)
rx_bit:
        OUT   UIO_OUT, R3      ; SCL low, SDA released
        WAIT  68
        LDI   R3, 0x0C
        OUT   UIO_OUT, R3      ; SCL rises                          (t_LOW = 70)
        WAIT  28
        IN    R2, UIO_IN       ; 30 cycles into the high phase
        AND   R2, R3
        XOR   R2, R3           ; ~SDA at bit 3
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT        ; ~SDA at bit 0
        SHF   R0, LEFT
        OR    R0, R2
        LDI   R3, 0x01
        SUB   R1, R3
        LDI   R3, 0x08
        WAIT  14
        BNZ   rx_bit
        OUT   UIO_OUT, R3      ; the eighth bit's fall, SDA released (t_HIGH = 56)

; ---------------- the controller's ACK / NACK slot + the byte's report (36)
rd_slot:
        LDI   R2, 0xFF
        XOR   R0, R2           ; the byte
        RCTL  R2, PM_ADDR      ; the pointer is past this byte's marker
        LDI   R3, 0x01
        SUB   R2, R3
        WCTL  PM_ADDR, R2      ; back to the marker
        RCTL  R2, PM_DATA_HI
        RCTL  R2, PM_DATA_LO   ; the marker again (the pointer is past it)
        MOV   R1, R2           ; R1 = 0 for the last byte
        OR    R2, R2
        BNZ   rd_ack_img
        LDI   R3, 0x08         ; NACK: SDA stays released
        JMP   rd_report
rd_ack_img:
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; ACK: SDA low while SCL is low
rd_report:
        LDI   R2, 0x01         ; tag DATA
        OUT   UO_OUT, R2
        LDI   R2, 0x80
        OR    R3, R2
        OUT   UIO_OUT, R3      ; strobe
        XOR   R3, R2
        OUT   UIO_OUT, R3
        OUT   UO_OUT, R0       ; the byte
        OR    R3, R2
        OUT   UIO_OUT, R3
        XOR   R3, R2
        OUT   UIO_OUT, R3
        LDI   R2, 0x04
        OR    R3, R2           ; SCL high, SDA held: low = ACK, released = NACK
        OR    R1, R1           ; Z = the last byte
        WAIT  40               ; the low phase to 70
        OUT   UIO_OUT, R3      ; SCL rises: the ACK / NACK clock
        WAIT  53
        LDI   R3, 0x08
        OUT   UIO_OUT, R3      ; SCL falls, SDA released            (t_HIGH = 55)
        BZ    rd_last
        JMP   next_word        ; consume the next byte's marker

; ------------------------------------------------------------- STOP (9)
rd_last:
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; SDA low while SCL is low
        WAIT  64
        LDI   R3, 0x04
        OUT   UIO_OUT, R3      ; SCL rises                          (t_LOW = 70)
        WAIT  56
        LDI   R3, 0x0C
        OUT   UIO_OUT, R3      ; STOP: SDA rises while SCL high     (t_SU;STO = 60)
        LDI   R0, 0x00         ; STATUS_OK
        JMP   status_report

ok_stop:
        LDI   R0, 0x00         ; STATUS_OK
        JMP   stop_seq

; ---------------- STOP from SCL low / SDA released; R0 = status (7)
stop_seq:
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; SDA low while SCL is low
        WAIT  63
        LDI   R3, 0x04
        OUT   UIO_OUT, R3      ; SCL rises
        WAIT  56               ; t_SU;STO = 60
        LDI   R3, 0x0C
        OUT   UIO_OUT, R3      ; STOP

; ---------------- the status pair [0x02][R0]; the bus is idle (13)
status_report:
        LDI   R2, 0x02         ; tag STATUS
        OUT   UO_OUT, R2
        LDI   R2, 0x80
        OR    R3, R2
        OUT   UIO_OUT, R3
        XOR   R3, R2
        OUT   UIO_OUT, R3
        OUT   UO_OUT, R0       ; the status
        OR    R3, R2
        OUT   UIO_OUT, R3
        XOR   R3, R2
        OUT   UIO_OUT, R3
        HALT

; ===================================================================
; The table: the default request (address 0x50, write 0x5A, read 1 byte).
; host_txn.py replaces these words with the host's request.
; ===================================================================
        LDI   R0, 0xA0         ; the address byte: 0x50 << 1
        LDI   R1, 0x5A         ; write byte 1
        LDI   R2, 0x01         ; end of the write data; M = 1
        LDI   R0, 0xA1         ; the address byte, R form
        LDI   R3, 0x00         ; read byte 1: the last one (NACK)
