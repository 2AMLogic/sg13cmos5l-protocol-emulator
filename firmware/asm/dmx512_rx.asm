; dmx512_rx.asm -- DMX512 (USITT DMX512-A / ANSI E1.11) receiver firmware on
; the frozen DR 0017 ISA (issue #906, split from #892 under epic #888).
; No RTL change, no hardware assist, zero HALT instructions: runs forever.
;
; What it receives, forever:
;   250 kbaud 8N2 (200 core cycles/bit, 2,200 cycles/slot at target-spec row 4's
;   nominal 50 MHz clock) DMX512 universes on RX = ui_in[1] (DR 0010's
;   dmx512_rx phase, sharing the UART / MIDI / Modbus RS-485 R pad and leaving
;   uio[0..3] free for a 4-wire SPI flash module).
;
; Pin roles (DR 0010 dmx512_rx + dmx512_rx_result, pin_modes.dmx512_rx:
; UIO_DIR = 0xE0, UIO_OD = 0x00):
;   - ui_in[1]   (input):      RX (idle HIGH, BREAK LOW, 250 kbaud 8N2)
;   - uo_out[7:0] (push-pull): RESULT[7:0] -- decoded channel byte (1..3)
;   - uio[5]     (push-pull):  CH1_STB (0x20) -- 2-cycle active-high strobe
;   - uio[6]     (push-pull):  CH2_STB (0x40) -- 2-cycle active-high strobe
;   - uio[7]     (push-pull):  CH3_STB (0x80) -- 2-cycle active-high strobe
;   - uio[4:0]   (input):      untouched (uio[0..3] free for SPI flash)
;
; Why explicit one-hot channel strobes on uio[5..7]:
;   `dmx512_tx.asm` sends channel n = 5(n-1) mod 256, so channel 1 is 0x00 --
;   identical to `uo_out`'s reset value! Pre-settling `uo_out` 2 clock cycles
;   before pulsing a 2-cycle active-high one-hot strobe on `uio[5..7]` lets an
;   external observer (and 1-ps 3-corner post-PnR SDF gate-level simulation)
;   unambiguously observe channel 1 = 0x00, repeated equal channel bytes, and
;   which channel (1, 2, or 3) is on `uo_out`, with at most one `uio` bit
;   switching on any clock edge.
;
; Stopped / reset pin safety (DR 0027):
;   Stopping the engine at any instant via DR 0027 `WCTL ENG_CTRL` (clearing
;   `eng_run_mask[j]`) or asserting chip `rst_n = 0` resets `port_uo_out`,
;   `port_uio_out`, `uio_dir`, and `uio_od` to `0x00`, releasing all `uio`
;   pads (`uio_oe == 0x00`) and clearing `uo_out == 0x00`.
;
; Timing & synchronization (in exact core clock cycles; microsecond figures are
; arithmetic at target-spec row 4's unconfirmed 50 MHz nominal clock):
;   1. BREAK threshold (`break_hunt` / `break_loop`):
;      250 passes x 12 cycles/pass = 3,000 cycles nominal (60.0 us at 50 MHz).
;      - While RX is idle high, `break_hunt` polls `ui_in[1]` every 5 cycles
;        (0..4 cycles entry skew).
;      - Once RX falls low, `break_loop` samples `ui_in[1]` every 12 cycles
;        (240 ns << 200-cycle bit / 400-cycle minimum MAB); any high sample
;        restarts `break_hunt` from 250.
;      - Every low pulse <= 2,988 cycles (59.76 us) is rejected; every low
;        pulse >= 3,004 cycles (60.08 us) is accepted.
;      - Strictly above the longest legal data low (start + eight 0 bits =
;        1,800 cycles nominal, 1,890 cycles at +5% slow sender -> >1,098 cycles
;        margin) and <= the 4,400-cycle (88.0 us) E1.11 receiver BREAK limit
;        (~1,400 cycles margin), making mid-packet startup safe.
;   2. Mark-after-break (`wait_mab` -> `sc_wait_start`):
;      3-cycle rising-edge poll (`wait_mab`), entering `sc_wait_start`'s
;      3-cycle falling-edge poll within 4..6 cycles (0.08..0.12 us) of the
;      BREAK rising edge -- >66x inside the 400-cycle (8.0 us) minimum MAB.
;   3. Per-slot 8N2 bit sampling & framing verification:
;      Stepped from the `IN` in `*_wait_start` that detects the start edge
;      (0..2 cycles poll skew):
;        +99    start-bit centre check (`ui_in[1]` must still read 0)
;        +299   D0 centre (`bit_loop` iteration 1, exact 200 cycles/bit)
;        +499   D1 centre
;        +699   D2 centre
;        +899   D3 centre
;        +1099  D4 centre
;        +1299  D5 centre
;        +1499  D6 centre
;        +1699  D7 centre (`bit_loop` iteration 8)
;        +1899  Stop Bit 1 centre check (`ui_in[1]` must read 1)
;        +2,096  Stop Bit 2 check (`ui_in[1]` must read 1; rejects 1-stop-bit
;               frames). For bit periods of 192..208 cycles (+-4%) this lies
;               after the second stop bit begins (10 x 208 = 2,080) and before
;               the next back-to-back start edge (11 x 192 = 2,112);
;               publication completes by +2,103.
;   4. Start-code & truncated-packet handling:
;      - Slot 0 (start code): if both stop bits read 1 and byte != 0x00,
;        publishes nothing and returns to `break_hunt`.
;      - Slots 1..3 (channels 1..3): each channel is published ONLY after both
;        of its stop bits read 1 (`OUT UO_OUT` at +2,099, strobe high at
;        +2,101, strobe low at +2,103). If a packet has < 3 channels and runs
;        into the next BREAK, `stop1` at +1,899 reads 0 (`slot_framing_err`),
;        publishes nothing for the missing channel, and -- when all 8 data
;        bits also read 0 (1,900 cycles of continuous low already observed) --
;        counts the remaining 92 x 12 = 1,104 low cycles (`~3,000` cycles
;        total) in `break_loop` so even an immediate minimum-width 4,400-cycle
;        BREAK after a truncated packet is recognised without dropping the
;        following packet.
;      - After channel 3 is published, jumps to `break_hunt`, ignoring slots
;        4..512 until the next >= 3,000-cycle BREAK.
;
; Registers:
;   R1 = 0x02 throughout (constant `ui_in[1]` RX bit mask AND the 2-step
;        decrement of the 8-iteration `LDI R3, 16; SUB R3, R1; BNZ` bit loops)
;   R0 = BREAK pass counter (250 / 92) or 8-bit right-shift byte accumulator
;   R2 = pin sample / strobe mask scratch
;   R3 = 1 during BREAK polling; 16..0 (step 2) during each 8-bit slot loop
;
; Lint:
;   The assembler reports 20 data-dependent-branch warnings: `break_loop`'s
;   high-reset branch, `wait_mab`, four per-slot handshake/framing branches
;   (`*_wait_start`, start-bit verify, stop-bit 1 verify, stop-bit 2 verify)
;   across the 4 slots (16), Slot 0's `0x00` start-code check, and
;   `slot_framing_err`'s all-zero BREAK-continuation check. Zero data-dependent
;   branches exist inside any `.cyclesec` bit-sampling loop.

; ------------------------------------------------------------------ setup
        LDI   R1, 0x02         ; RX bit mask on ui_in[1] (constant throughout)
        LDI   R0, 0
        OUT   UO_OUT, R0       ; clear uo_out from load-phase PM_CRC readout
        OUT   UIO_OUT, R0      ; preload uio[7:5] strobes low BEFORE UIO_DIR
        LDI   R2, 0xE0         ; CH1_STB=uio[5], CH2_STB=uio[6], CH3_STB=uio[7]
        WCTL  UIO_DIR, R2      ; DR 0012: push-pull strobes on uio[7:5]

; --------------------------- wait for BREAK (~3,000 cycles low) + MAB high
break_hunt:
        LDI   R3, 1            ; unit decrement restored on every entry
        LDI   R0, 250          ; 250 x 12 = 3,000 cycles (60.0 us at 50 MHz)
.cyclesec dmx512_rx_break_poll
break_loop:
        IN    R2, UI_IN        ; 1: poll ui_in[1] every 12 cycles
        AND   R2, R1           ; 1
        BNZ   break_hunt       ; 1: line high -> reset full 3,000-cycle timer
        WAIT  6                ; 7
        SUB   R0, R3           ; 1
        BNZ   break_loop       ; 1 -> 12 cycles per low pass
.endcyclesec

wait_mab:
        IN    R2, UI_IN        ; wait for BREAK rising edge (MAB high)
        AND   R2, R1
        BZ    wait_mab

; =============================== Slot 0: Start Code (0x00) ===============================
sc_wait_start:
        IN    R2, UI_IN        ; edge 0: detect start-bit falling edge
        AND   R2, R1
        BNZ   sc_wait_start
        WAIT  95               ; 96 -> start-bit sample at +99
        IN    R2, UI_IN        ; +99: verify start bit still low at centre
        AND   R2, R1
        BNZ   break_hunt
        LDI   R0, 0            ; clear byte accumulator
        LDI   R3, 16           ; 8 data bits x step 2 (R1 = 2)
        WAIT  194              ; 195 -> D0 sample at +299
sc_bit:
.cyclesec dmx512_rx_sc_bit
        IN    R2, UI_IN        ; 1: sample data bit centre (+299 + 200*k)
        AND   R2, R1           ; 1: isolate ui_in[1]
        SHF   R2, LEFT         ; 1
        SHF   R2, LEFT         ; 1
        SHF   R2, LEFT         ; 1
        SHF   R2, LEFT         ; 1
        SHF   R2, LEFT         ; 1
        SHF   R2, LEFT         ; 1: bit moved to MSB (bit 7)
        SHF   R0, RIGHT        ; 1: shift previous bits toward LSB
        OR    R0, R2           ; 1: insert bit at MSB
        WAIT  187              ; 188
        SUB   R3, R1           ; 1: untainted countdown by 2
        BNZ   sc_bit           ; 1 -> exact 200 cycles/bit
.endcyclesec
        IN    R2, UI_IN        ; +1,899: Stop Bit 1 centre must read high
        AND   R2, R1
        BZ    slot_framing_err
        WAIT  193              ; 194 -> Stop Bit 2 check at +2,096
        IN    R2, UI_IN        ; +2,096: Stop Bit 2 must read high
        AND   R2, R1
        BZ    stop2_framing_err
        OR    R0, R0           ; require DMX dimmer start code == 0x00
        BNZ   break_hunt       ; non-zero start code -> publish nothing

; =============================== Slot 1: Channel 1 ===============================
ch1_wait_start:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   ch1_wait_start
        WAIT  95
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   break_hunt
        LDI   R0, 0
        LDI   R3, 16
        WAIT  194
ch1_bit:
.cyclesec dmx512_rx_ch1_bit
        IN    R2, UI_IN
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        WAIT  187
        SUB   R3, R1
        BNZ   ch1_bit
.endcyclesec
        IN    R2, UI_IN        ; +1,899: Stop Bit 1
        AND   R2, R1
        BZ    slot_framing_err
        WAIT  193
        IN    R2, UI_IN        ; +2,096: Stop Bit 2
        AND   R2, R1
        BZ    stop2_framing_err
        OUT   UO_OUT, R0       ; +2,099: publish Channel 1 byte (pre-settled)
        LDI   R2, 0x20         ; CH1_STB on uio[5]
        OUT   UIO_OUT, R2      ; +2,101: assert CH1_STB (2 cycles after uo_out)
        LDI   R2, 0
        OUT   UIO_OUT, R2      ; +2,103: clear CH1_STB after 2 full cycles

; =============================== Slot 2: Channel 2 ===============================
ch2_wait_start:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   ch2_wait_start
        WAIT  95
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   break_hunt
        LDI   R0, 0
        LDI   R3, 16
        WAIT  194
ch2_bit:
.cyclesec dmx512_rx_ch2_bit
        IN    R2, UI_IN
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        WAIT  187
        SUB   R3, R1
        BNZ   ch2_bit
.endcyclesec
        IN    R2, UI_IN        ; +1,899: Stop Bit 1
        AND   R2, R1
        BZ    slot_framing_err
        WAIT  193
        IN    R2, UI_IN        ; +2,096: Stop Bit 2
        AND   R2, R1
        BZ    stop2_framing_err
        OUT   UO_OUT, R0       ; +2,099: publish Channel 2 byte (pre-settled)
        LDI   R2, 0x40         ; CH2_STB on uio[6]
        OUT   UIO_OUT, R2      ; +2,101: assert CH2_STB
        LDI   R2, 0
        OUT   UIO_OUT, R2      ; +2,103: clear CH2_STB after 2 full cycles

; =============================== Slot 3: Channel 3 ===============================
ch3_wait_start:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   ch3_wait_start
        WAIT  95
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   break_hunt
        LDI   R0, 0
        LDI   R3, 16
        WAIT  194
ch3_bit:
.cyclesec dmx512_rx_ch3_bit
        IN    R2, UI_IN
        AND   R2, R1
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R0, RIGHT
        OR    R0, R2
        WAIT  187
        SUB   R3, R1
        BNZ   ch3_bit
.endcyclesec
        IN    R2, UI_IN        ; +1,899: Stop Bit 1
        AND   R2, R1
        BZ    slot_framing_err
        WAIT  193
        IN    R2, UI_IN        ; +2,096: Stop Bit 2
        AND   R2, R1
        BZ    stop2_framing_err
        OUT   UO_OUT, R0       ; +2,099: publish Channel 3 byte (pre-settled)
        LDI   R2, 0x80         ; CH3_STB on uio[7]
        OUT   UIO_OUT, R2      ; +2,101: assert CH3_STB
        LDI   R2, 0
        OUT   UIO_OUT, R2      ; +2,103: clear CH3_STB after 2 full cycles
        JMP   break_hunt       ; ignore channels 4..512 until next BREAK

; -------------------- framing-error / early-BREAK recovery --------------------
slot_framing_err:
        LDI   R3, 1            ; restore unit step for break_loop
        OR    R0, R0           ; all 8 data bits 0 => low for ~1,900 cycles so far
        BNZ   break_hunt       ; non-zero data => low started late, need full 3,000
        LDI   R0, 92           ; ~1,900 + 92 x 12 = ~3,004 total low cycles
        JMP   break_loop

stop2_framing_err:
        LDI   R3, 1            ; low started after Stop Bit 1 (+1,899)
        LDI   R0, 250          ; require full 250 x 12 = 3,000 low cycles from here
        JMP   break_loop
