; supervisor_watch.asm -- Engine 0 loader that judges what the classifier
; keeps posting (issue #886, epic #862 phase 3; DR 0034 section 2).
;
; The loader is firmware/asm/supervisor.asm (#866) unchanged from `handle_cmd`
; on: DR 0030 pin map and flash layout, DR 0027 control space, cold SPI-flash
; boot from Slot 0 (<= 255 words + word 255 CRC-16/XMODEM), Slot 1 bootstrapped
; into Engine 1 at power-up, CRC-16/XMODEM-verified 256-word images streamed
; into a stopped Engine 2 or 3. Its header documents that half; it applies
; here word for word.
;
; What this image adds is a judge in front of `handle_cmd`:
;   * The classifier (classify_watch.asm on Engine 1) posts one byte per burst
;     it judged: uart 0x02, can 0x04, i2c 0x05, spi 0x06, ws2812 0x80 or
;     unknown 0xC0. Silence posts nothing.
;   * State is LINE_CFG[6:0], which the loader never writes: [3:0] the held
;     name code (0 none; 2 uart, 4 can, 5 i2c, 6 spi, 7 ws2812), [5] one burst
;     of contrary evidence seen, [6] the chip's own transmit wire W1 read low.
;   * Nothing held, or i2c or ws2812 held (no image behind either in the watch
;     layout): a name is accepted (status, then the frozen load), replacing
;     what was held; 0xC0 changes nothing (DR 0034 section 2.3).
;   * uart, can or spi held: the same name again clears the contrary flag, and
;     unknown (0xC0) is no evidence either way. A burst NAMED as another
;     protocol is contrary evidence; the second one, with no verdict naming
;     the held protocol in between, rejects: Engine 2 stopped,
;     its pin masks cleared, nothing held, and only then status 0x80. The
;     rejecting verdict loads nothing; the next name does.
;   * Our own transmit wire makes a second wire in the classifier's burst, and
;     a burst with two wires can only be called i2c or spi. W1 (uio[5],
;     CAN_TXD / TXD of both conversation images, driven only by the chip) is
;     sampled in the mailbox poll; an i2c or spi verdict read while a low was
;     seen since the previous read is dropped. A single-wire name or 0xC0
;     cannot come from such a burst and is judged as usual.
;   * Status on uo_out[7:0] (Engine 0's): 0x00 nothing, 0x80 rejected,
;     0x40 | code accepted with this name (0x42 uart, 0x44 can, 0x45 i2c,
;     0x46 spi, 0x47 ws2812). A level that holds until the next event.
;
; Engine 0 never drives a bus wire: it writes no PIN_UIO_MASK that names one
; before an acceptance, and never drives W1 (DR 0030 section 4; a released
; W1 is held recessive by the transceiver's or the bench's pull-up).

init:
        LDI   R0, 0x0F              ; W=16 (wm1=15), MSB-first, no xorout, ptr<-0
        WCTL  CRC_CFG, R0
        LDI   R0, 0x21              ; CRC-16/XMODEM poly low byte (0x1021)
        WCTL  CRC_POLY, R0
        LDI   R0, 0x10              ; CRC-16/XMODEM poly high byte
        WCTL  CRC_POLY, R0
        LDI   R0, 0x41              ; power-up bootstrap: target=Engine 1, slot=1
                                    ; (LINE_CFG resets to 0: nothing held, no evidence)
        JMP   handle_cmd

poll_mbox:
        IN    R1, UIO_IN            ; W1 low = the chip itself is transmitting
        LDI   R2, 0x20
        AND   R1, R2
        BNZ   poll_own_done         ; idle high: nothing to latch
        LDI   R2, 0x40
        RCTL  R1, LINE_CFG          ; latch it (bit 6) until the next verdict is read
        OR    R1, R2
        WCTL  LINE_CFG, R1
poll_own_done:
        RCTL  R0, MBOX_STATUS       ; bit 7 = Engine 0 inbox valid
        LDI   R1, 0x80
        AND   R0, R1
        BZ    poll_mbox             ; wait on valid bit so cmd 0x00 is legal
        RCTL  R0, MBOX_DATA         ; pop cmd byte and clear inbox 0 valid

judge:
        RCTL  R1, LINE_CFG          ; R1 = {own, contrary, held[3:0]}
        MOV   R3, R1
        LDI   R2, 0x40
        AND   R3, R2                ; R3 = own-traffic latch
        LDI   R2, 0xBF
        AND   R1, R2                ; the latch is consumed by this read
        WCTL  LINE_CFG, R1
        LDI   R2, 0x0F
        AND   R2, R1                ; R2 = held name code
        BZ    judge_identify        ; nothing held: a name is accepted
        LDI   R2, 0x01
        AND   R2, R1                ; i2c (5) or ws2812 (7) held: the code's bit 0 is set
        BNZ   judge_identify        ; no image behind it: the next name replaces it
        LDI   R2, 0x0F
        AND   R2, R1                ; R2 = held (uart 2 or can 4)
        SUB   R2, R0                ; Z iff the verdict names the held protocol
        BZ    judge_consistent
        LDI   R2, 0xC0
        SUB   R2, R0
        BZ    poll_mbox             ; unknown is no evidence either way (DR 0034 2.3)
        OR    R3, R3                ; were we transmitting since the last verdict?
        BZ    judge_foreign
        LDI   R2, 0x06              ; a burst with our W1 in it has two wires: the
        SUB   R2, R0                ; classifier can only call that i2c or spi
        BZ    poll_mbox             ; so a multi-wire name is not evidence
        LDI   R2, 0x05
        SUB   R2, R0
        BZ    poll_mbox
judge_foreign:
        LDI   R2, 0x20
        MOV   R3, R1                ; R3 (own) is spent: reuse it for the flag
        AND   R3, R2                ; a first contrary burst already seen?
        BNZ   judge_reject
        OR    R1, R2                ; first contrary burst: remember it
        WCTL  LINE_CFG, R1
        JMP   poll_mbox

judge_consistent:
        WCTL  LINE_CFG, R0          ; verdict == held code (2, 4, 6): contrary clear
        JMP   poll_mbox

judge_reject:
        LDI   R0, 0x00              ; slot 0 for Engine 2: stop it and release its pins
        WCTL  LINE_CFG, R0          ; nothing held; `released` publishes it
        JMP   handle_cmd

released:                           ; Engine 2 is stopped and its pins are released
        RCTL  R1, LINE_CFG
        OR    R1, R1
        BNZ   poll_mbox             ; ws2812 (cmd 0x80, slot 0): status already says so
        LDI   R1, 0x80
        OUT   UO_OUT, R1            ; status: rejected, only after the release
        JMP   poll_mbox

judge_identify:
        LDI   R1, 0xC0
        SUB   R1, R0
        BZ    poll_mbox             ; unknown: nothing to accept
        LDI   R2, 0x0F
        AND   R2, R0                ; name code: the byte itself, except ws2812
        BNZ   judge_named
        LDI   R2, 0x07              ; ws2812 (0x80) -> code 7
judge_named:
        WCTL  LINE_CFG, R2          ; held <- code, contrary and own clear
        LDI   R1, 0x40
        OR    R1, R2
        OUT   UO_OUT, R1            ; status: accepted, with this name
        JMP   handle_cmd

handle_cmd:
        MOV   R1, R0
        LDI   R2, 0x3F
        AND   R0, R2                ; R0 = slot index k (0..63)
        LDI   R2, 0xC0
        AND   R1, R2                ; R1 = target selector (cmd[7:6] << 6)
        LDI   R2, 0x40
        SUB   R2, R1
        BZ    sel_eng1              ; 01 -> Engine 1
        LDI   R2, 0xC0
        SUB   R2, R1
        BZ    sel_eng3              ; 11 -> Engine 3
        ; 00 (default) or 10 -> Engine 2
        LDI   R1, 0x0A              ; sibling run-bit keep mask (Engines 1 & 3)
        LDI   R2, 0x20              ; cfg_target_eng = 2 (bit 7 = 0)
        JMP   stop_target
sel_eng1:
        LDI   R1, 0x0C              ; sibling run-bit keep mask (Engines 2 & 3)
        LDI   R2, 0x10              ; cfg_target_eng = 1 (bit 7 = 0)
        JMP   stop_target
sel_eng3:
        LDI   R1, 0x06              ; sibling run-bit keep mask (Engines 1 & 2)
        LDI   R2, 0x30              ; cfg_target_eng = 3 (bit 7 = 0)

stop_target:
        RCTL  R3, ENG_CTRL
        AND   R3, R1                ; clear target run bit + bits [7:4,0], keep siblings
        OR    R3, R2                ; select target with bit 7 = 0
        WCTL  ENG_CTRL, R3          ; atomically stop & select target engine
        LDI   R3, 0x00
        WCTL  PIN_UIO_MASK, R3      ; release target uio pins while stopped/loading
        WCTL  PIN_UO_MASK, R3       ; release target uo_out pins
        OR    R0, R0                ; slot == 0 -> stop/release complete
        BZ    released

        ; Reset Engine 0 CRC-16 accumulator to 0x0000 and target PM_ADDR to 0.
        LDI   R1, 0x0F
        WCTL  CRC_CFG, R1           ; rewind crc_ptr <- 0
        LDI   R1, 0x00
        WCTL  CRC_STATE, R1         ; crc_state[7:0]  <- 0x00
        WCTL  CRC_STATE, R1         ; crc_state[15:8] <- 0x00
        WCTL  PM_ADDR, R1           ; target word address <- 0

        ; Begin SPI mode 0 transaction on uio[0..3]: CS high before UIO_DIR=0x0B.
        LDI   R2, 0x01
        OUT   UIO_OUT, R2           ; CS0 high, SCK low, MOSI 0
        LDI   R2, 0x0B
        WCTL  UIO_DIR, R2           ; drive CS0 (0), MOSI (1), SCK (3)
        LDI   R3, 0x04              ; CS0 low, MOSI 0, SCK low (also MISO mask & step 4)
        LDI   R2, 0x08              ; CS0 low, MOSI 0, SCK high
        OUT   UIO_OUT, R3           ; CS0 falls (SCK low)

        ; Clock out 8-bit READ opcode 0x03 (6 zero bits, then two 1 bits).
        LDI   R1, 24                ; 6 * 4
spi_cmd0:
        OUT   UIO_OUT, R2           ; SCK rises
        OUT   UIO_OUT, R3           ; SCK falls
        SUB   R1, R3
        BNZ   spi_cmd0
        LDI   R1, 0x06              ; CS0 low, MOSI 1, SCK low
        LDI   R2, 0x0E              ; CS0 low, MOSI 1, SCK high
        OUT   UIO_OUT, R1           ; MOSI = 1 while SCK low
        OUT   UIO_OUT, R2           ; SCK rises (cmd bit 1 = 1)
        OUT   UIO_OUT, R1           ; SCK falls (MOSI held)
        OUT   UIO_OUT, R2           ; SCK rises (cmd bit 0 = 1 -> 0x03)
        OUT   UIO_OUT, R1           ; SCK falls (MOSI held)
        OUT   UIO_OUT, R3           ; MOSI = 0 while SCK low

        ; Clock out 24-bit byte address = 1024 * slot = {6'b0, slot[7:0], 10'b0}.
        LDI   R2, 0x08
        LDI   R1, 24                ; A[23:18] = 6 zero bits
spi_adr_hi:
        OUT   UIO_OUT, R2           ; SCK rises
        OUT   UIO_OUT, R3           ; SCK falls
        SUB   R1, R3
        BNZ   spi_adr_hi

        LDI   R1, 8                 ; A[17:10] = slot[7:0], MSB first
spi_adr_k:
        MOV   R2, R0
        LDI   R3, 0x80
        AND   R2, R3                ; Z = 1 if bit 7 is 0
        LDI   R2, 0x04              ; CS0 low, MOSI 0, SCK low
        BZ    spi_adr_k_out
        LDI   R2, 0x06              ; CS0 low, MOSI 1, SCK low
spi_adr_k_out:
        OUT   UIO_OUT, R2           ; set MOSI while SCK is low
        LDI   R3, 0x08
        OR    R2, R3                ; SCK high with MOSI unchanged
        OUT   UIO_OUT, R2           ; SCK rises
        XOR   R2, R3                ; SCK low with MOSI held
        OUT   UIO_OUT, R2           ; SCK falls
        SHF   R0, LEFT
        LDI   R3, 1
        SUB   R1, R3
        BNZ   spi_adr_k

        LDI   R3, 0x04              ; restore R3 = 0x04 (CS0 low, MOSI 0, SCK low)
        OUT   UIO_OUT, R3           ; MOSI = 0 while SCK low
        LDI   R2, 0x08
        LDI   R1, 40                ; A[9:0] = 10 zero bits (10 * 4 = 40)
spi_adr_lo:
        OUT   UIO_OUT, R2           ; SCK rises
        OUT   UIO_OUT, R3           ; SCK falls (32nd fall presents data bit 0)
        SUB   R1, R3
        BNZ   spi_adr_lo

        ; Stream 256 words (512 bytes, high byte then low byte) into stopped
        ; target SRAM via PM_DATA_HI + SEC_PM_LO, folding every byte into
        ; Engine 0's DR 0015 CRC-16/XMODEM unit (`WCTL CRC_BYTE`).
spi_word:
        LDI   R1, 32                ; 8 bits of high byte (steps of R3 = 4)
.cyclesec spi_read_bit
spi_hi_bit:
        LDI   R2, 0x08
        OUT   UIO_OUT, R2           ; SCK rises: sample MISO
        IN    R2, UIO_IN
        OUT   UIO_OUT, R3           ; SCK falls: flash advances MISO
        AND   R2, R3                ; isolate uio[2] (0x04 or 0x00)
        SHF   R2, RIGHT
        SHF   R2, RIGHT             ; 0x01 or 0x00
        SHF   R0, LEFT
        OR    R0, R2
        SUB   R1, R3
        BNZ   spi_hi_bit            ; 11 cycles per bit
.endcyclesec
        WCTL  PM_DATA_HI, R0        ; latch word high byte
        WCTL  CRC_BYTE, R0          ; step 8 bits into CRC-16 (9 cycles)

        LDI   R1, 32                ; 8 bits of low byte
spi_lo_bit:
        LDI   R2, 0x08
        OUT   UIO_OUT, R2           ; SCK rises
        IN    R2, UIO_IN
        OUT   UIO_OUT, R3           ; SCK falls
        AND   R2, R3
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R0, LEFT
        OR    R0, R2
        SUB   R1, R3
        BNZ   spi_lo_bit
        WCTL  SEC_PM_LO, R0         ; commit {PM_DATA_HI, R0} to stopped target SRAM
        WCTL  CRC_BYTE, R0          ; step 8 bits into CRC-16 (9 cycles)
        RCTL  R2, PM_ADDR
        LDI   R1, 1
        ADD   R2, R1                ; 0..255 -> wraps to 0 after word 255 (Z = 1)
        WCTL  PM_ADDR, R2
        BNZ   spi_word

        ; Read word 256 (16-bit expected CRC-16/XMODEM: high byte then low byte).
        LDI   R1, 64                ; 16 bits (steps of R3 = 4)
spi_crc_bit:
        LDI   R2, 0x08
        OUT   UIO_OUT, R2           ; SCK rises
        IN    R2, UIO_IN
        OUT   UIO_OUT, R3           ; SCK falls
        AND   R2, R3
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R0, LEFT
        OR    R0, R2
        SUB   R1, R3
        BZ    spi_crc_done
        LDI   R2, 32                ; after 8 bits, R0 holds CRC high byte
        XOR   R2, R1
        BNZ   spi_crc_bit
        WCTL  PM_ADDR, R0           ; stash CRC high byte in Engine 0 PM_ADDR
        JMP   spi_crc_bit

spi_crc_done:
        ; Deselect flash (CS0 high while SCK is low) and release uio[3:0] to
        ; inputs BEFORE judging the CRC so no pin stays driven on failure.
        LDI   R2, 0x01
        OUT   UIO_OUT, R2           ; CS0 rises
        LDI   R2, 0x00
        WCTL  UIO_DIR, R2           ; uio[3:0] back to inputs
        OUT   UIO_OUT, R2           ; uio_out back to 0x00

        ; Full 16-bit CRC-16/XMODEM & non-zero signature check.
        RCTL  R1, PM_ADDR           ; R1 = expected CRC high byte, R0 = low byte
        WCTL  PM_ADDR, R2           ; restore PM_ADDR = 0x00
        MOV   R2, R0
        OR    R2, R1
        BZ    poll_mbox             ; refuse 0x0000 CRC word
        LDI   R2, 0x0F
        WCTL  CRC_CFG, R2           ; rewind crc_ptr <- 0 (crc_state preserved)
        RCTL  R2, CRC_STATE         ; R2 = computed CRC[7:0]
        RCTL  R3, CRC_STATE         ; R3 = computed CRC[15:8]
        XOR   R0, R2                ; low-byte CRC diff
        XOR   R1, R3                ; high-byte CRC diff
        OR    R0, R1
        BNZ   poll_mbox             ; CRC mismatch: leave target stopped

        ; CRC verified! Assign pins (0xF0 bus row for protocol Engines 2/3,
        ; 0x00 for classifier Engine 1) and set target run bit in ENG_CTRL.
        RCTL  R0, ENG_CTRL          ; {cfg_target_eng[1:0], 2'b00, eng_run_mask[3:0]}
        MOV   R1, R0
        LDI   R2, 0x0E
        AND   R0, R2                ; preserve live sibling run bits (bit 7 = 0)
        LDI   R2, 0xC0
        AND   R1, R2                ; cfg_target_eng << 6
        LDI   R2, 0x40
        SUB   R2, R1
        BZ    start_eng1            ; Engine 1 (classifier): keep PIN_UIO_MASK = 0x00
        LDI   R2, 0xF0
        WCTL  PIN_UIO_MASK, R2      ; Engine 2 or 3: assign unknown-bus wires uio[7:4]
        LDI   R2, 0xC0
        SUB   R2, R1
        BZ    start_eng3
        LDI   R2, 0x24              ; cfg_target_eng = 2 (0x20) | run_mask[2] (0x04)
        JMP   start_commit
start_eng1:
        LDI   R2, 0x12              ; cfg_target_eng = 1 (0x10) | run_mask[1] (0x02)
        JMP   start_commit
start_eng3:
        LDI   R2, 0x38              ; cfg_target_eng = 3 (0x30) | run_mask[3] (0x08)
start_commit:
        OR    R0, R2
        WCTL  ENG_CTRL, R0          ; start target engine, preserving running siblings
        JMP   poll_mbox
