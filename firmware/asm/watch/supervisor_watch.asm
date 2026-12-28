; supervisor_watch.asm -- Engine 0 loader that judges what the classifier
; keeps posting (issue #886, epic #862 phase 3; DR 0034 section 2).
;
; On power-up, load slot 1 into Engine 1. The classifier posts one byte per
; burst: UART 2, CAN 4, I2C 5, SPI 6, WS2812 0x80 or unknown 0xC0.
; Only slots 2 and 4 contain conversation images in flash_layout_watch.json.
; Stream and CRC-check those images before granting Engine 2 the bus pins.
;
; Engine 0 publishes the accepted name (0x40 | code; WS2812 uses code 7).
; A name without a peer leaves Engine 2 stopped and can be replaced on the
; next identification. LINE_CFG holds a peer code in the low nibble and a
; contrary-evidence flag in bit 5. Two contrary names reject the peer; a
; consistent name clears the flag. Publish 0x80 only after stopping Engine 2
; and releasing both pin masks. The next identification can install a peer.
;
; W1 is the chip's own TX pin. A low sampled between mailbox reads vetoes
; I2C/SPI contrary evidence, since TX can add a second wire to the burst.
; An unknown byte alone has no weight. At the installed UART peer's rate,
; the supervisor can independently identify four clean 8N1 frames on W2
; (50 clocks/bit, one idle cell after each stop). Silence cannot qualify.
;
init:
        LDI   R0, 0x0F              ; W=16 (wm1=15), MSB-first, no xorout, ptr<-0
        WCTL  CRC_CFG, R0
        LDI   R0, 0x21              ; CRC-16/XMODEM poly low byte (0x1021)
        WCTL  CRC_POLY, R0
        LDI   R0, 0x10              ; CRC-16/XMODEM poly high byte
        WCTL  CRC_POLY, R0
        LDI   R0, 1                 ; bootstrap classifier from slot 1
        LDI   R3, 0x10              ; select stopped Engine 1
        JMP   stop_target

poll_new:
        LDI   R3, 0                 ; W1-low latch for the next mailbox read
poll_mbox:
        IN    R1, UIO_IN            ; W1 low = the chip itself is transmitting
        LDI   R2, 0x20
        AND   R1, R2
        BNZ   poll_own_done         ; idle high: nothing to latch
        LDI   R3, 1                 ; remember our transmission until a verdict
poll_own_done:
        RCTL  R0, MBOX_STATUS       ; bit 7 = Engine 0 inbox valid
        LDI   R1, 0x80
        AND   R0, R1
        BZ    poll_mbox             ; wait on valid bit so cmd 0x00 is legal
        RCTL  R0, MBOX_DATA         ; pop cmd byte and clear inbox 0 valid

        LDI   R1, 0xC0
        SUB   R1, R0
        BNZ   judge
        ; An unknown byte asks for a passive framing check on the peer RX pin.
        ; Qualify four consecutive 8N1 frames with one idle cell between them.
        ; Their data may differ. Sample data twice within each 50-clock bit
        ; and check W0/W1/W3 remain high. Every mismatch returns to polling.
        LDI   R2, 0xF0
        IN    R1, UIO_IN
        AND   R1, R2
        XOR   R1, R2
        BNZ   poll_new             ; acquire a high-to-low edge, never a level
        LDI   R0, 24
sync_edge:
        IN    R1, UIO_IN
        AND   R1, R2
        XOR   R1, R2
        BNZ   sync_start
        LDI   R3, 1
        SUB   R0, R3
        BNZ   sync_edge
        JMP   poll_new
sync_start:
        LDI   R3, 4                 ; frames to qualify
        WAIT  4                     ; first sample 10 clocks after edge detection
sync_frame:
        IN    R1, UIO_IN            ; start bit low on W2 only
        AND   R1, R2
        LDI   R2, 0xB0
        XOR   R1, R2
        BNZ   poll_new
        WAIT  43
        LDI   R0, 8
sync_data:
        IN    R1, UIO_IN            ; validate other bus pins early in the bit
        LDI   R2, 0xB0
        AND   R2, R1
        LDI   R1, 0xB0
        XOR   R1, R2
        BNZ   poll_new
        IN    R1, UIO_IN            ; W2 must be stable across the cell interior
        WAIT  21
        IN    R2, UIO_IN
        XOR   R1, R2
        LDI   R2, 0xF0
        AND   R1, R2
        BNZ   poll_new
        LDI   R1, 1
        SUB   R0, R1
        WAIT  12
        BNZ   sync_data             ; 50 clocks per data bit
        IN    R1, UIO_IN            ; stop high
        AND   R1, R2
        XOR   R1, R2
        BNZ   poll_new
        WAIT  45
        IN    R1, UIO_IN            ; inter-frame idle high
        AND   R1, R2
        XOR   R1, R2
        BNZ   poll_new
        LDI   R1, 1
        SUB   R3, R1
        BZ    sync_uart
        WAIT  41
        JMP   sync_frame
sync_uart:
        LDI   R0, 2
judge:
        RCTL  R1, LINE_CFG          ; {contrary, installed peer code}
        LDI   R2, 0x0F
        AND   R2, R1
        BZ    judge_identify
        SUB   R2, R0                ; Z iff the verdict names the held protocol
        BZ    judge_consistent
        OR    R3, R3                ; were we transmitting since the last verdict?
        BZ    judge_foreign
        LDI   R2, 0x06              ; a burst with our W1 in it has two wires: the
        SUB   R2, R0                ; classifier can only call that i2c or spi
        BZ    poll_new             ; so a multi-wire name is not evidence
        LDI   R2, 0x05
        SUB   R2, R0
        BZ    poll_new
judge_foreign:
        LDI   R2, 0x20
        MOV   R3, R1                ; R3 (own) is spent: reuse it for the flag
        AND   R3, R2                ; a first contrary burst already seen?
        BNZ   judge_reject
        OR    R1, R2                ; first contrary burst: remember it
        WCTL  LINE_CFG, R1
        JMP   poll_new

judge_consistent:
        WCTL  LINE_CFG, R0          ; verdict == held code (2 or 4): contrary clear
        JMP   poll_new

judge_reject:
        LDI   R0, 0x00              ; slot 0 for Engine 2: stop it and release its pins
        WCTL  LINE_CFG, R0          ; nothing held; `released` publishes it
        JMP   handle_cmd

released:                           ; Engine 2 is stopped and its pins are released
        LDI   R1, 0x80
        OUT   UO_OUT, R1            ; status: rejected, only after the release
        JMP   poll_new

judge_identify:
        LDI   R2, 0x0F
        AND   R2, R0                ; name code: the byte itself, except ws2812
        BNZ   judge_named
        LDI   R2, 0x07              ; ws2812 (0x80) -> code 7
judge_named:
        LDI   R1, 0x40
        OR    R1, R2
        OUT   UO_OUT, R1            ; status: accepted, with this name
        ; Exactly raw commands 2 and 4 pass: cmd - 2 must be 0 or 2.
        ; Identification is reached only with Engine 2 already stopped.
        LDI   R1, 0xFE
        ADD   R1, R0
        LDI   R3, 0xFD
        AND   R1, R3
        BNZ   poll_new              ; name only, no transaction or pin grant
        WCTL  LINE_CFG, R2          ; remember the installed peer
handle_cmd:
        LDI   R3, 0x22              ; stop/select Engine 2, keep classifier running
stop_target:
        WCTL  ENG_CTRL, R3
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

        ; Each installed address has a single set bit: 0x400, 0x800 or
        ; 0x1000. Send 13/12/11 zeros, a one, then 10/11/12 zeros. Both
        ; loops count in fours (R3 is also the SCK-low pin image).
        LDI   R1, 6
        AND   R1, R0
        SHF   R1, LEFT              ; slots 1/2/4 -> offsets 0/4/8
        LDI   R0, 40
        ADD   R0, R1                ; suffix clocks times four
        LDI   R1, 92
        SUB   R1, R0                ; prefix clocks times four
        LDI   R2, 0x08
spi_adr_hi:
        OUT   UIO_OUT, R2
        OUT   UIO_OUT, R3
        SUB   R1, R3
        BNZ   spi_adr_hi
        LDI   R1, 0x06              ; MOSI high for the one address bit
        OUT   UIO_OUT, R1
        LDI   R2, 0x0E
        OUT   UIO_OUT, R2
        OUT   UIO_OUT, R1
        OUT   UIO_OUT, R3
        LDI   R2, 0x08
spi_adr_lo:
        OUT   UIO_OUT, R2
        OUT   UIO_OUT, R3
        SUB   R0, R3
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
        BZ    poll_new             ; refuse 0x0000 CRC word
        LDI   R2, 0x0F
        WCTL  CRC_CFG, R2           ; rewind crc_ptr <- 0 (crc_state preserved)
        RCTL  R2, CRC_STATE         ; R2 = computed CRC[7:0]
        RCTL  R3, CRC_STATE         ; R3 = computed CRC[15:8]
        XOR   R0, R2                ; low-byte CRC diff
        XOR   R1, R3                ; high-byte CRC diff
        OR    R0, R1
        BNZ   poll_new             ; CRC mismatch: leave target stopped

        ; CRC verified. Assign pins (0xF0 bus row for Engine 2,
        ; 0x00 for classifier Engine 1) and set target run bit in ENG_CTRL.
        RCTL  R0, ENG_CTRL
        LDI   R2, 0x80              ; readback bit 7 distinguishes target 2 from 1
        AND   R0, R2
        LDI   R2, 0x12              ; select and start classifier
        BZ    start_commit
        LDI   R2, 0xF0
        WCTL  PIN_UIO_MASK, R2      ; only a verified conversation image gets the bus
        LDI   R2, 0x26              ; start Engine 2 alongside Engine 1
start_commit:
        WCTL  ENG_CTRL, R2
        JMP   poll_new
