; supervisor.asm -- Engine 0 multi-engine SPI-flash runtime loader (issue #866,
; epic #862 phase 1; DR 0027 control space on DR 0030's pin map & flash layout).
;
; Booted into Engine 0 from Slot 0 (`address = 0x000000`, 512 bytes: at most
; 255 program words + word 255 CRC-16/XMODEM, `firmware/tools/mkflash.py`) by
; the on-chip SPI-flash boot ROM (`boot_rom.asm`, strap `ui_in[6:5] = 01`).
;
; Pin map (DR 0030, `spec/decision-records/0030-emulator-pin-map-and-flash-layout.md`):
;   uio[0] = CS   (flash chip select, active low, push-pull output on Engine 0)
;   uio[1] = MOSI (flash serial input, push-pull output on Engine 0)
;   uio[2] = MISO (flash serial output, input)
;   uio[3] = SCK  (flash serial clock, mode 0 idle low, push-pull output on Engine 0)
;   uio[4..7] = unknown-bus wires W0..W3 (`BUS_UIO_MASK = 0xF0`): undriven at
;               reset (`uio_oe[7:4] == 0`), never driven by Engine 0 or by the
;               classifier on Engine 1 (`CLASSIFIER_UIO_MASK = 0x00`), and
;               handed via `PIN_UIO_MASK` (`0x1C`) to a protocol engine (Engine
;               2 or Engine 3) only AFTER its 256-word flash image passes a
;               full 16-bit non-zero CRC-16/XMODEM check.
;
; Cold power-up sequence (zero testbench memory writes):
;   1. Configures Engine 0's DR 0015 hardware CRC-16/XMODEM unit once
;      (`CRC_CFG = 0x0F`: width 16, MSB-first, no final XOR; `CRC_POLY =
;      0x1021`, written low byte `0x21` then high byte `0x10`).
;   2. Issues internal bootstrap command `0x41` (`target = Engine 1`, `slot = 1`
;      at `address = 0x000400`, DR 0030's classifier slot). If Slot 1 holds a
;      valid non-zero CRC-16 image, Engine 1 starts from `PC = 0` with
;      `PIN_UIO_MASK = 0x00` and `PIN_UO_MASK = 0x00` (`uio_oe[7:4] == 0`); if
;      Slot 1 is erased (`0xFFFF`, pending #867/#868) or corrupt, Engine 1
;      stays stopped with pins undriven and Engine 0 still enters `poll_mbox`.
;   3. Polls `MBOX_STATUS` (`0x1E`) bit 7 (inbox 0 valid flag, so command byte
;      `0x00` is handled unambiguously) and pops `cmd` via `RCTL MBOX_DATA`
;      (`0x1D`).
;
; Mailbox command byte encoding (`cmd`):
;   cmd[7:6] = target engine selector:
;              00 -> Engine 2 (default protocol engine: plain slot k = 1..63
;                    loads Slot k into Engine 2; 0x00 stops Engine 2)
;              01 -> Engine 1 (classifier engine; keeps PIN_UIO_MASK = 0x00)
;              10 -> Engine 2 (explicit Engine 2)
;              11 -> Engine 3 (secondary protocol engine; gets PIN_UIO_MASK = 0xF0)
;   cmd[5:0] = flash slot index k (0..63; flash byte address = 1024 * k):
;              k == 0    -> stop chosen target engine (preserving all sibling
;                           running engines in `ENG_CTRL[3:1]`) and clear its
;                           `PIN_UIO_MASK` / `PIN_UO_MASK` to `0x00`.
;              k = 1..63 -> stop target engine first, clear its pin masks to
;                           `0x00`, stream 256 words (512 bytes, high byte
;                           first) from SPI flash `0x03` READ at `1024 * k`
;                           into stopped target SRAM (`PM_ADDR`, `PM_DATA_HI`,
;                           `SEC_PM_LO`) while folding every byte through
;                           `WCTL CRC_BYTE` (DR 0015, 9 cycles/byte), read
;                           word 256 (16-bit CRC-16/XMODEM), release flash pins
;                           (`CS` high, `UIO_DIR = 0x00`, `UIO_OUT = 0x00`),
;                           refuse `0x0000` or mismatched CRCs (leaving target
;                           stopped with `uio_oe[7:4] == 0`), and on match
;                           assign `PIN_UIO_MASK` (`0xF0` for protocol Engines
;                           2/3, `0x00` for classifier Engine 1) and set
;                           target's run bit in `ENG_CTRL`.
;
; Hardware hazards accounted for (DR 0027, curator notes on #866):
;   * `RCTL ENG_CTRL` returns `cfg_target_eng` in bits `[7:6]`, whereas
;     `WCTL ENG_CTRL` treats bit `[7] == 1` as target-select-only (suppressing
;     `eng_run_mask` updates). Every read-modify-write masks `ENG_CTRL` with
;     `0x0E` (or per-target sibling keep mask `0x0C`/`0x0A`/`0x06`) so bit 7 is
;     always 0 when updating `eng_run_mask` and sibling running engines never
;     drop a cycle.
;   * Target `PM_CRC` (`RCTL SEC_PM_LO`) exposes only `[7:0]` and cannot be
;     cleared by Engine 0 while target is stopped, so it accumulates across
;     rejected loads. Full 16-bit verification uses Engine 0's own DR 0015
;     `CRC_STATE` reset to `0x0000` before every slot stream.
;   * `24-bit address = 1024 * k = k << 10`: clocked MSB-first after `0x03` as
;     6 zero bits (`A[23:18]`), 8 bits of `k[7:0]` (`A[17:10]`), and 10 zero
;     bits (`A[9:0]`), with MOSI set while SCK is low (`>= 40 ns` setup/hold).
;
; Assembler lint: 10 data-dependent-branch warnings, all intended and none
; pacing a protocol pin -- 5 on mailbox polling, command decoding and SPI
; address-bit selection (the linter treats the mailbox as external input), 1 on
; the fixed 256-word `PM_ADDR` counter wrap, 2 on the engine selected in
; `ENG_CTRL`, and 2 on the MISO-sampled CRC-16 verdict (`BZ` zero, `BNZ` mismatch).

init:
        LDI   R0, 0x0F              ; W=16 (wm1=15), MSB-first, no xorout, ptr<-0
        WCTL  CRC_CFG, R0
        LDI   R0, 0x21              ; CRC-16/XMODEM poly low byte (0x1021)
        WCTL  CRC_POLY, R0
        LDI   R0, 0x10              ; CRC-16/XMODEM poly high byte
        WCTL  CRC_POLY, R0
        LDI   R0, 0x41              ; power-up bootstrap: target=Engine 1, slot=1
        JMP   handle_cmd

poll_mbox:
        RCTL  R0, MBOX_STATUS       ; bit 7 = Engine 0 inbox valid
        LDI   R1, 0x80
        AND   R0, R1
        BZ    poll_mbox             ; wait on valid bit so cmd 0x00 is legal
        RCTL  R0, MBOX_DATA         ; pop cmd byte and clear inbox 0 valid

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
        BZ    poll_mbox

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
