; i2c_txn.asm -- bit-banged I2C controller for a HOST-SUPPLIED transaction:
; write N bytes to a 7-bit address, then read M bytes (issue #1045).
;
; One program serves every request. The request lives in a table at the end
; of the image, and the host tool firmware/tools/host_txn.py builds an
; image for a request by assembling this template and replacing its table.
; The code is identical across requests.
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
; Pins (DR 0010's i2c_txn phase, the plan of i2c_fast.asm / i2c_std.asm): SCL =
; uio[2] (0x04), SDA = uio[3] (0x08), both open-drain (UIO_OD = 0x0C,
; writing 1 releases the line). uio[7] (0x80) is the RESULT STROBE, push-pull,
; idle low: it pulses for one cycle under every result byte on uo_out.
;
; The result frame, as tagged pairs [tag][value], each byte strobed:
;   0x01 b   a read data byte, in bus order (first byte first)
;   0x02 s   the status, always the last pair: 0x00 OK, 0x01 NACK on the
;            address (write or read phase), 0x02 NACK on a write data byte,
;            0x03 the bus was held low: no START, or no STOP, on the wire.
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
; Fast-mode budgets at the 50 MHz target clock: at least 70 cycles low
; and 55 high. After releasing SCL, poll the resolved line before timing
; the high phase, sampling SDA, or issuing a START or STOP. During a
; stretch the peripheral controls the duration of the low phase.
;
; R0 holds the transmit or receive byte, R1 the bit count, R2 and R3 the
; pin images and masks. A transmit byte is complemented before shifting,
; so the image after its last bit releases SDA for the peripheral's ACK.
;
; Lint: the assembler's data-dependent-latency lint reports the ACK branches
; (BNZ nak_a, the #258 sanctioned handshake) and the branches on
; table bytes read from program memory (the program's own constant table).

; ------------------------------------------------------------ setup
        LDI   R3, 0x0C         ; bus idle: SCL high, SDA released, strobe low
        OUT   UIO_OUT, R3
        WCTL  UIO_OD, R3       ; SCL|SDA open-drain (after the OUT); uio[7] push-pull
        LDI   R3, 0x80
        WCTL  UIO_DIR, R3      ; push-pull only on the strobe pin
        WAIT  255              ; bus free before the START
        LDI   R3, 0xDA         ; TABLE: the address of the first table word
        WCTL  PM_ADDR, R3

; --------------------------------------- START, address (write phase)
        LDI   R2, 0x04
start_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    start_wait_scl
        LDI   R2, 0x08         ; a START needs SDA high first: a held line
        IN    R3, UIO_IN       ; would turn every later ACK and bit into 0
        AND   R3, R2
        BZ    bus_fault
        LDI   R3, 0x04         ; SCL high, SDA low
        OUT   UIO_OUT, R3      ; START: SDA falls while SCL high
        WAIT  62               ; t_HD;STA = 65 to the SCL fall
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; SCL falls; SDA stays low
        RCTL  R2, PM_DATA_HI   ; the address word (latches its low byte)
        RCTL  R0, PM_DATA_LO   ; R0 = the address byte, W form

; ----------------- a byte to send: R0 raw, SCL low, SDA released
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

; ------------------------------- transmit one byte, MSB first
tx_bit:
        WAIT  66               ; the SCL fall was the previous OUT
        LDI   R2, 0x04
        OR    R3, R2
        OUT   UIO_OUT, R3      ; release SCL after the low hold
tx_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2            ; R2 still holds the SCL mask
        BZ    tx_wait_scl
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
        OUT   UIO_OUT, R3      ; SCL falls, SDA = the next bit       (t_HIGH >= 55)
        BNZ   tx_bit
        ; after the eighth bit R0 = 0, so R3 = 0x08: SDA released for the ACK

; --------------------- sample the peripheral ACK during resolved SCL high
ack_a:
        WAIT  66               ; t_LOW = 70 (the fall was 1 cycle ago)
        LDI   R2, 0x04
        OR    R3, R2
        OUT   UIO_OUT, R3      ; SCL rises
ack_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    ack_wait_scl
        WAIT  28
        LDI   R3, 0x08         ; sample SDA alone, in the resolved high phase
        IN    R2, UIO_IN
        AND   R2, R3
        BNZ   nak_a
        WAIT  21
        LDI   R3, 0x08
        OUT   UIO_OUT, R3      ; SCL falls, SDA released            (t_HIGH >= 55)

; ------------------------ the next table word (SCL low, SDA released)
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
        LDI   R2, 0x04
restart_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    restart_wait_scl
        WAIT  25               ; t_SU;STA >= 30
        LDI   R2, 0x08         ; SDA must be high for a repeated START
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    bus_fault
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
        WAIT  21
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

; ------------------------------- receive a byte: SCL low, SDA released
read_loop:
        LDI   R1, 8
        LDI   R0, 0x00         ; the received byte
        LDI   R3, 0x08         ; SCL low (next_word leaves the kind bit in R3)

; --------------------------- receive eight bits, MSB first
rx_bit:
        OUT   UIO_OUT, R3      ; SCL low, SDA released
        WAIT  68
        LDI   R3, 0x0C
        OUT   UIO_OUT, R3      ; release SCL after the low hold
        LDI   R3, 0x04
rx_wait_scl:
        IN    R2, UIO_IN
        AND   R2, R3
        BZ    rx_wait_scl
        WAIT  28
        LDI   R3, 0x08
        IN    R2, UIO_IN
        AND   R2, R3           ; SDA at bit 3
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT        ; SDA at bit 0
        SHF   R0, LEFT
        OR    R0, R2
        LDI   R3, 0x01
        SUB   R1, R3
        LDI   R3, 0x08
        WAIT  14
        BNZ   rx_bit
        OUT   UIO_OUT, R3      ; the eighth bit's fall, SDA released (t_HIGH >= 56)

; ---------------- the controller's ACK / NACK slot + the byte's report
rd_slot:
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
        WAIT  43               ; keep the ACK/NACK low phase at least 70 cycles
        OUT   UIO_OUT, R3      ; SCL rises: the ACK / NACK clock
rd_ack_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2           ; R2 = SCL
        BZ    rd_ack_wait_scl
        WAIT  53
        LDI   R3, 0x08
        OUT   UIO_OUT, R3      ; SCL falls, SDA released
        OR    R1, R1           ; Z = the last byte
        BZ    ok_stop
        JMP   next_word        ; consume the next byte's marker

; --------------- SDA held low where a (repeated) START must begin
bus_fault:
        LDI   R0, 0x03         ; STATUS_BUS_HELD
        LDI   R3, 0x0C
        OUT   UIO_OUT, R3      ; release both lines
        JMP   status_report

; ------------------------------------------------------------- STOP
ok_stop:
        LDI   R0, 0x00         ; STATUS_OK

; ---------------- STOP from SCL low / SDA released; R0 = status
stop_seq:
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; SDA low while SCL is low
        WAIT  67
        LDI   R3, 0x04
        OUT   UIO_OUT, R3      ; release SCL
stop_wait_scl:
        IN    R2, UIO_IN
        AND   R2, R3
        BZ    stop_wait_scl
        WAIT  58               ; t_SU;STO >= 60
        LDI   R3, 0x0C
        OUT   UIO_OUT, R3      ; STOP
        WAIT  30               ; SDA rise time, then confirm the STOP
        IN    R2, UIO_IN
        AND   R2, R3
        XOR   R2, R3           ; Z: SCL and SDA both resolved high
        BZ    status_report
        LDI   R0, 0x03         ; STATUS_BUS_HELD: no STOP on the wire

; ---------------- the status pair [0x02][R0]; the bus is idle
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
