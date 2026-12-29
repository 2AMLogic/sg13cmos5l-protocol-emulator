; onewire_device.asm -- 1-Wire (Dallas/Maxim) DS18B20 temperature-sensor
; DEVICE speaking on one open-drain pulled-up DQ wire (`uio[3]`, mask 0x08,
; DR 0010 `onewire` profile: `UIO_DIR = 0x00`, `UIO_OD = 0x08`; issue #904,
; split from #894, epic #888).
;
; Firmware only on the frozen DR 0017 ISA (zero RTL or ISA changes):
;   - Runs forever (0 `HALT` instructions).
;   - Starts safely mid-traffic: leaves DQ released (`uio_oe == 0x00`) and
;     drives nothing until observing a continuous `>= 480 us` reset low
;     sampled every 21 cycles (`0.42 us` at 50 MHz, `< 1.0 us` minimum inter-
;     slot recovery, so back-to-back write-0 slots never alias as a reset).
;   - Answers reset release with a presence pulse (`~30 us` delay, `120 us`
;     low, centered in the DS18B20 datasheet `15..60 us` / `60..240 us`
;     windows and covering `onewire_master.asm`'s `70.04 us` sample).
;   - Handles:
;       * `Read ROM (0x33)` -> 8-byte DS18B20 ROM (`28 8E 2F 43 01 0C 00 FE`,
;         family `0x28`, valid Dallas CRC-8 `0xFE`);
;       * `Skip ROM (0xCC)` + `Convert T (0x44)` -> two busy `0` read slots
;         followed by ready `1` read slots until the next reset;
;       * `Skip ROM (0xCC)` + `Read Scratchpad (0xBE)` -> 9-byte scratchpad
;         (`[T_LSB, 0x01, 0x4B, 0x46, 0x7F, 0xFF, 0xFF, 0xFF, CRC8]`) whose
;         temperature LSB (`PM_ADDR`) advances by `+5` (`+0.3125 C`, period
;         256 distinct readings) on each read and whose 9th byte is computed
;         live by DR 0015's hardware P1 CRC-8/MAXIM (`CRC_CFG = 0x27` 8-bit
;         reflected, `CRC_POLY = 0x8C`, `WCTL CRC_BYTE` + `RCTL CRC_NEXT`).
;   - Recovers cleanly if a controller aborts mid-command or mid-reply with a
;     `>= 480 us` reset, and releases DQ (`uio_oe == 0x00`) immediately when
;     stopped via DR 0027 `ENG_CTRL` or chip `rst_n`.
;
; Storage:
;   PM_ADDR   persistent temperature LSB across resets (init `0x91` = +25.0625 C)
;   LINE_CFG  7-bit per-core scratch: Write-0 partial command byte in `rx_byte`
;             (bit 7 is 0 right after `SHF R0, RIGHT`), or reply byte step
;             `0..17` in `tx_byte` (private to each core across Engines 0..3).

; ------------------------------------------------------------- setup
        LDI   R1, 0x08
        OUT   UIO_OUT, R1      ; DQ released (1) before enabling UIO_OD
        WCTL  UIO_OD, R1       ; open-drain on uio[3] (DQ) alone
        LDI   R3, 0x27
        WCTL  CRC_CFG, R3      ; P1 width=8 (7), reflected (0x20), no xorout, ptr=0
        LDI   R3, 0x8C
        WCTL  CRC_POLY, R3     ; P1 CRC-8/MAXIM reflected polynomial 0x8C
        LDI   R3, 0x91
        WCTL  PM_ADDR, R3      ; initial temperature LSB (+25.0625 C w/ MSB 0x01)

; ---------------------- hunt for >= 480 us continuous reset low
hunt_reset:
        LDI   R1, 0x08
        OUT   UIO_OUT, R1      ; ensure DQ is released on every re-entry
rst_wait_low:
        IN    R0, UIO_IN
        AND   R0, R1
        BNZ   rst_wait_low     ; 3-cycle (60 ns) falling-edge poll
        LDI   R2, 218          ; 218 outer passes -> 23,976 cycles (~479.52 us)
rst_out:
        LDI   R1, 0x08
        LDI   R3, 40           ; 5 inner samples * 8 = 40
rst_in:
        WAIT  15               ; 16 cycles
        IN    R0, UIO_IN       ; +1: sampled every 21 cycles (0.42 us < 1 us rec)
        AND   R0, R1           ; +1
        BNZ   hunt_reset       ; +1: rose before 480 us -> not a reset, stay silent
        SUB   R3, R1           ; +1: R3 -= 8
        BNZ   rst_in           ; +1
        LDI   R0, 1
        SUB   R2, R0
        BNZ   rst_out          ; 110 cycles per outer pass

; ---------------------- reset release + presence pulse
        LDI   R1, 0x08
rst_wait_rel:
        IN    R0, UIO_IN
        AND   R0, R1
        BZ    rst_wait_rel     ; wait for master to release reset low
        LDI   R3, 6
pd_dly: WAIT  246
        LDI   R0, 1
        SUB   R3, R0
        BNZ   pd_dly           ; 6 * 250 = 1,500 cycles (~30.0 us; limit 15..60 us)
        LDI   R0, 0
        OUT   UIO_OUT, R0      ; pull DQ low: presence pulse
        LDI   R3, 24
pd_low: WAIT  246
        LDI   R0, 1
        SUB   R3, R0
        BNZ   pd_low           ; 24 * 250 = 6,000 cycles (~120.0 us; limit 60..240 us)
        LDI   R1, 0x08
        OUT   UIO_OUT, R1      ; release DQ
        WAIT  99               ; 2.0 us post-presence settle (~152 us < 480 us window)

; ---------------------- receive command byte (ROM cmd or function cmd)
cmd_rom:
        LDI   R2, 8            ; 8 bits, phase 0 (ROM command)
        JMP   rx_go
cmd_fn:
        LDI   R2, 24           ; 8 bits, phase 16 (Function command after 0xCC)
rx_go:
        LDI   R0, 0
rx_bit:
        LDI   R1, 0x08
rx_wfall:
        IN    R3, UIO_IN       ; wait for write-slot falling edge
        AND   R3, R1
        BNZ   rx_wfall
        LDI   R3, 6
rx_sdly:
        WAIT  246
        LDI   R1, 1
        SUB   R3, R1
        BNZ   rx_sdly          ; sample at ~30.1 us after fall (datasheet 15..60 us)
        LDI   R1, 0x08
        IN    R3, UIO_IN
        AND   R3, R1           ; nonzero = write-1, zero = write-0
        SHF   R0, RIGHT        ; LSB-first shift (bit 7 becomes 0; Z preserved)
        BZ    rx_got0
        LDI   R3, 0x80
        OR    R0, R3           ; write-1 (DQ already high): set bit 7
        JMP   rx_next
rx_got0:
        WCTL  LINE_CFG, R0     ; save 7-bit partial byte (bit 7 is 0!)
        LDI   R3, 250          ; poll up to 105.0 us (~135.1 us total > 120 us write-0)
rx_w0r:
        WAIT  13               ; 14 cycles
        LDI   R1, 0x08
        IN    R0, UIO_IN       ; sample every 21 cycles (0.42 us < 1.0 us recovery)
        AND   R0, R1
        BNZ   rx_w0ok          ; write-0 released cleanly
        LDI   R0, 1
        SUB   R3, R0
        BNZ   rx_w0r
        LDI   R2, 156          ; still low past 135 us -> measure remaining to 480 us
        JMP   rst_out
rx_w0ok:
        RCTL  R0, LINE_CFG     ; restore partial command byte
rx_next:
        LDI   R1, 1
        SUB   R2, R1
        LDI   R3, 7
        AND   R3, R2
        BNZ   rx_bit

; ---------------------- decode ROM / function command
        OR    R2, R2
        BNZ   fn_disp
        LDI   R3, 0xCC         ; Skip ROM
        SUB   R3, R0
        BZ    cmd_fn
        LDI   R3, 0x33         ; Read ROM
        SUB   R3, R0
        BZ    do_read_rom
        JMP   hunt_reset
fn_disp:
        LDI   R3, 0x44         ; Convert T
        SUB   R3, R0
        BZ    do_convert_t
        LDI   R3, 0xBE         ; Read Scratchpad
        SUB   R3, R0
        BZ    do_read_scr
        JMP   hunt_reset

; ---------------------- command handlers & byte feeders
do_convert_t:
        LDI   R0, 0xFC         ; LSB-first: two busy `0` read slots, then six `1`s
        LDI   R3, 0            ; step 0 = Convert T endless `1` tail
        WCTL  LINE_CFG, R3
        JMP   tx_byte

do_read_rom:
        LDI   R0, 0x28         ; ROM[0]: DS18B20 family code 0x28
        LDI   R3, 1            ; step 1..8 = ROM bytes 0..7
        WCTL  LINE_CFG, R3
        JMP   tx_byte

do_read_scr:
        LDI   R3, 0x27
        WCTL  CRC_CFG, R3      ; rewind P1 byte pointer to 0
        LDI   R3, 0
        WCTL  CRC_STATE, R3    ; clear P1 CRC-8 accumulator to 0x00
        RCTL  R0, PM_ADDR      ; current temperature LSB (byte 0)
        MOV   R3, R0
        LDI   R1, 5
        ADD   R3, R1           ; advance temperature by +0.3125 C for the next read
        WCTL  PM_ADDR, R3
        LDI   R3, 9            ; step 9..17 = scratchpad bytes 0..8
        WCTL  LINE_CFG, R3
        WCTL  CRC_BYTE, R0     ; fold byte 0 into live P1 CRC-8 (9 cycles)
        JMP   tx_byte

; ---------------------- transmit one byte over 8 read time slots (LSB first)
tx_byte:
        LDI   R2, 8
tx_bit:
        LDI   R1, 0x08
tx_wfall:
        IN    R3, UIO_IN       ; 3-cycle (60 ns) poll for read-slot falling edge
        AND   R3, R1
        BNZ   tx_wfall
        MOV   R3, R0
        LDI   R1, 1
        AND   R3, R1           ; test current LSB (sets Z)
        SHF   R0, RIGHT        ; shift next bit down (SHF preserves Z)
        BNZ   tx_one
        LDI   R3, 0
        OUT   UIO_OUT, R3      ; bit 0: pull DQ low ~0.18 us after fall (<< 15 us t_RDV)
        LDI   R3, 5
tx0_hold:
        WAIT  246
        LDI   R1, 1
        SUB   R3, R1
        BNZ   tx0_hold         ; hold low 25.0 us (>= 15 us t_RDV, <= 60 us slot)
        LDI   R1, 0x08
        OUT   UIO_OUT, R1      ; release DQ at ~25.2 us
        WAIT  49               ; 1.0 us post-release settle (~26.2 us)
        IN    R3, UIO_IN
        AND   R3, R1
        BNZ   tx_next          ; DQ high -> read-0 slot complete
        LDI   R2, 206          ; still low at 26.2 us -> mid-reply reset!
        JMP   rst_out
tx_one:
        LDI   R3, 3
tx1_wait:
        WAIT  246
        LDI   R1, 1
        SUB   R3, R1
        BNZ   tx1_wait         ; 15.0 us
        WAIT  47               ; sample at ~16.1 us (> 15 us max read-init low)
        LDI   R1, 0x08
        IN    R3, UIO_IN
        AND   R3, R1
        BNZ   tx_next          ; DQ high -> read-1 slot complete
        LDI   R2, 210          ; still low at 16.1 us -> mid-reply reset!
        JMP   rst_out
tx_next:
        LDI   R1, 1
        SUB   R2, R1
        BNZ   tx_bit

; ---------------------- advance multi-byte reply sequence
        RCTL  R2, LINE_CFG     ; current step S (0..17)
        OR    R2, R2
        BZ    conv_tail        ; S == 0: Convert T -> keep serving 0xFF until reset
        LDI   R1, 1
        SUB   R2, R1
        BZ    rom1             ; S == 1 -> ROM[1]
        SUB   R2, R1
        BZ    rom2             ; S == 2 -> ROM[2]
        SUB   R2, R1
        BZ    rom3             ; S == 3 -> ROM[3]
        SUB   R2, R1
        BZ    rom4             ; S == 4 -> ROM[4]
        SUB   R2, R1
        BZ    rom5             ; S == 5 -> ROM[5]
        SUB   R2, R1
        BZ    rom6             ; S == 6 -> ROM[6]
        SUB   R2, R1
        BZ    rom7             ; S == 7 -> ROM[7] (CRC)
        SUB   R2, R1
        BZ    hunt_reset       ; S == 8 -> Read ROM finished
        SUB   R2, R1
        BZ    scr1             ; S == 9 -> Scratchpad[1] (T_MSB)
        SUB   R2, R1
        BZ    scr2             ; S == 10 -> Scratchpad[2] (TH)
        SUB   R2, R1
        BZ    scr3             ; S == 11 -> Scratchpad[3] (TL)
        SUB   R2, R1
        BZ    scr4             ; S == 12 -> Scratchpad[4] (Config)
        SUB   R2, R1
        BZ    scr_ff           ; S == 13 -> Scratchpad[5] (0xFF)
        SUB   R2, R1
        BZ    scr_ff           ; S == 14 -> Scratchpad[6] (0xFF)
        SUB   R2, R1
        BZ    scr_ff           ; S == 15 -> Scratchpad[7] (0xFF)
        SUB   R2, R1
        BZ    scr_crc          ; S == 16 -> Scratchpad[8] (live P1 CRC-8)
        JMP   hunt_reset       ; S == 17 -> Read Scratchpad finished

conv_tail:
        LDI   R0, 0xFF
        JMP   tx_byte

rom1:   LDI   R0, 0x8E
        JMP   rom_send
rom2:   LDI   R0, 0x2F
        JMP   rom_send
rom3:   LDI   R0, 0x43
        JMP   rom_send
rom4:   LDI   R0, 0x01
        JMP   rom_send
rom5:   LDI   R0, 0x0C
        JMP   rom_send
rom6:   LDI   R0, 0x00
        JMP   rom_send
rom7:   LDI   R0, 0xFE
rom_send:
        RCTL  R3, LINE_CFG
        LDI   R1, 1
        ADD   R3, R1
        WCTL  LINE_CFG, R3
        JMP   tx_byte

scr1:   LDI   R0, 0x01         ; temperature MSB (+25..+31 C band)
        JMP   scr_send
scr2:   LDI   R0, 0x4B         ; TH = 75 C
        JMP   scr_send
scr3:   LDI   R0, 0x46         ; TL = 70 C
        JMP   scr_send
scr4:   LDI   R0, 0x7F         ; 12-bit configuration register
        JMP   scr_send
scr_ff: LDI   R0, 0xFF         ; reserved bytes 5..7
scr_send:
        RCTL  R3, LINE_CFG
        LDI   R1, 1
        ADD   R3, R1
        WCTL  LINE_CFG, R3
        WCTL  CRC_BYTE, R0     ; fold byte into live P1 CRC-8 (9 cycles)
        JMP   tx_byte

scr_crc:
        LDI   R3, 0x27
        WCTL  CRC_CFG, R3      ; rewind P1 byte pointer to byte 0
        RCTL  R0, CRC_NEXT     ; read live Dallas CRC-8 over bytes 0..7
        LDI   R3, 17
        WCTL  LINE_CFG, R3
        JMP   tx_byte
