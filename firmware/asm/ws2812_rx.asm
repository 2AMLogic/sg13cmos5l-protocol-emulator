; ws2812_rx.asm -- WS2812 / WS2812B single-wire LED-strip RECEIVER on the
; frozen DR 0017 16-opcode ISA (issue #905, companion to row 13's #141
; transmitter `firmware/asm/ws2812.asm`; post-DR 0028 addition).
;
; Zero RTL or ISA changes: uses only DR 0001 base instructions (`IN`, `OUT`,
; `WAIT`, `LDI`, `AND`, `OR`, `SUB`, `SHF`, `JMP`, `BZ`, `BNZ`) plus DR 0012's
; runtime pin-direction (`UIO_DIR`) and program-memory scratch (`PM_ADDR`,
; `PM_DATA_HI`, `PM_DATA_LO`).
;
; Pin assignment (DR 0010 `ws2812_rx` and `ws2812_rx_result` phases):
;   - `ui_in[1]`   (`RX`, mask 0x02, dedicated input): WS2812 data line (idle
;                  LOW). Matches `uart_rx`, `midi_rx`, and `modbus_rtu` so one
;                  fixed incoming single-wire lane feeds every 1-wire receiver,
;                  leaves `uio[0..3]` free for 4-wire SPI flash, avoids
;                  `ui_in[7]` (`PROG_MODE`), `ui_in[6:5]` (boot straps),
;                  `ui_in[3:2]` (`MODE=1` `BANK_ID`), and `ui_in[0]` (`PROG_SER`),
;                  and can NEVER drive the bus wire during reset, boot, run,
;                  or stop.
;   - `uo_out[7:0]` (`RESULT[7:0]`, push-pull): decoded first-pixel byte stream
;                  published in WS2812B wire order (`G`, then `R`, then `B`).
;   - `uio[5]`     (`G_STB`, mask 0x20, runtime push-pull via `UIO_DIR = 0xE0`):
;                  2-cycle active-high strobe while `uo_out[7:0]` holds `G`.
;   - `uio[6]`     (`R_STB`, mask 0x40, runtime push-pull via `UIO_DIR = 0xE0`):
;                  2-cycle active-high strobe while `uo_out[7:0]` holds `R`.
;   - `uio[7]`     (`B_STB`, mask 0x80, runtime push-pull via `UIO_DIR = 0xE0`):
;                  2-cycle active-high strobe while `uo_out[7:0]` holds `B`
;                  (`B` remains held on `uo_out[7:0]` until the next frame).
;
;   Each byte is written to `uo_out` one full clock cycle BEFORE its one-hot
;   strobe rises on `uio[7:5]`, held steady across the 2-cycle strobe pulse,
;   and changed only after the strobe has returned to 0. Only one `uio` bit
;   toggles on any edge, preventing multi-bit skew glitches in 1-ps SDF gate-
;   level simulation and distinguishing identical consecutive bytes such as
;   `(0x00, 0x00, 0x00)` or `(0xFF, 0xFF, 0xFF)`.
;
; Stop-anytime & unplugged-lane behavior:
;   - Stopping the engine at any moment (Engine 0 clearing `PIN_UIO_MASK` /
;     `eng_run_mask[j]` via DR 0027 `ENG_CTRL`, or asserting chip `rst_n = 0`)
;     resets `uio_dir` to `0x00` (`uio_oe = 0x00`), leaving zero `uio` pads
;     driven; `ui_in[1]` is an input-only pad and is never driven.
;   - Unplugged lane reading LOW (`0`, e.g. IcePi Zero `ui_ext_in` pull-down,
;     matching WS2812's low idle): completes the reset wait and parks silently
;     in `bit0_wait`, publishing zero strobes and leaving `uo_out = 0x00`.
;   - Unplugged lane reading HIGH (`1`, e.g. an external pull-up lane or a
;     mid-frame stuck-high disconnect): `reset_loop` (and bounded `wf`) sees
;     high and loops in `reset_wait` without ever arming or publishing.
;
; Timing at target-spec row 4's nominal 50 MHz clock (20 ns/cycle):
;   WS2812B datasheet windows (`verification/reference_models/ws2812.py`):
;     T0H = 250 ..  550 ns  (12.5 .. 27.5 cycles)
;     T1H = 650 ..  950 ns  (32.5 .. 47.5 cycles)
;     T0L = 700 .. 1000 ns  (35.0 .. 50.0 cycles)
;     T1L = 300 ..  600 ns  (15.0 .. 30.0 cycles)
;     bit = 650 .. 1850 ns  (32.5 .. 92.5 cycles; min violation-free = 950 ns)
;     RES >= 50,000 ns      (>= 2,500.0 cycles)
;
;   1. Reset-latch synchronization (`reset_wait` / `post_pub_reset`):
;      10-cycle poll loop (`200 ns < T0H_min = 250 ns`, so no high pulse can
;      slip between polls). Any high reading restarts `reset_wait` (248 passes
;      = 2,480 cycles, plus setup/guard = ~49.7 us: 49x longer than `T0L_max`
;      = 1.0 us and strictly below the 50.000 us closed reset floor so even a
;      minimum-width 50.000 us reset arms cleanly before the next frame's first
;      rising edge). After the 30-cycle `G, R, B` publication of pixel 0,
;      `post_pub_reset` counts the remaining 241 passes so 1-pixel frames at
;      `RES = 50.000 us` also arm in time, while any pixel `1..N-1` high pulse
;      in a multi-pixel frame triggers `BNZ reset_wait` and requires a full
;      uninterrupted reset after pixel `N-1`.
;   2. Bit sampling (`bit0_wait` / `r_next` -> `bit_sample`):
;      Both `bit0_wait` (preceded by a 3-cycle low guard `IN`) and the
;      unrolled 24-poll `r_next` poll `ui_in[1]` every 3 cycles (60 ns -> 0..2
;      cycles of poll skew) and reach `bit_sample` at offset +3 cycles from
;      the detecting `IN`. `SHF R0, LEFT` (1 cycle) + `WAIT 23` (24 cycles)
;      places the sampling `IN` at exact offset **+28 cycles** (560 ns) after
;      the detecting `IN`, i.e. `(560, 620] ns` after the physical rising edge
;      (centered at `580..620 ns` for synchronous signals), strictly inside the
;      `(550, 650) ns` datasheet decision window!
;   3. Bit counting via program-memory scratch (`SCRATCH = 176..199`):
;      Each bit spills the partial accumulator `R0` with `WCTL PM_DATA_LO, R0`
;      (auto-incrementing `PM_ADDR`), so `PM[183] = G`, `PM[191] = R`,
;      `PM[199] = B`, and `PM_ADDR == 200` terminates pixel 0 without spending
;      a general-purpose register on a bit counter. Truncated `< 24`-bit
;      bursts time out in `r_next` (~2.1 us < 50 us) and jump to `reset_wait`
;      without publishing.

; ------------------------------------------------------------------ setup
        LDI   R1, 0x02         ; RX bit mask on ui_in[1] (held constant)
        LDI   R3, 1            ; unit decrement / LSB bit-1 mask
        LDI   R0, 0
        OUT   UO_OUT, R0       ; clear result bus
        OUT   UIO_OUT, R0      ; preload uio[7:5] strobes low before UIO_DIR
        WCTL  PM_DATA_HI, R0   ; high byte of every scratch spill word is 0
        LDI   R2, 0xE0         ; G_STB=uio[5], R_STB=uio[6], B_STB=uio[7]
        WCTL  UIO_DIR, R2      ; DR 0012: push-pull strobes on uio[7:5]

; --------------------------- wait for WS2812 reset low (> 50 us nominal)
reset_wait:
        LDI   R0, 248          ; 248 x 10 = 2,480 cycles (+ arm/guard < 2,500)
.cyclesec ws2812_rx_reset_poll
reset_loop:
        IN    R2, UI_IN        ; poll every 10 cycles (200 ns < T0H_min 250 ns)
        AND   R2, R1
        BNZ   reset_wait       ; line high -> restart full reset wait
        WAIT  4                ; 5 cycles
        SUB   R0, R3
        BNZ   reset_loop       ; 10 cycles per pass
.endcyclesec

; Arm pixel-0 scratch pointer BEFORE entering the 3-cycle rising-edge poll
; so bit 0 and bits 1..23 share the exact +28-cycle sample path.
        LDI   R2, 176          ; SCRATCH base (words 176..199 = 24 bit spills)
        WCTL  PM_ADDR, R2
        LDI   R0, 0            ; clear byte accumulator
        IN    R2, UI_IN        ; 3-cycle guard: line must still be low here
        AND   R2, R1
        BNZ   reset_wait       ; rose during exit -> reject, wait fresh reset

; ----------------------------------------- bit 0 rising-edge poll (3 cyc)
bit0_wait:
        IN    R2, UI_IN        ; c0: detecting IN for bit 0
        AND   R2, R1           ; c1
        BZ    bit0_wait        ; c2 (falls through at c3 when RX == 1)

; ------------------------------------- fixed +28-cycle mid-bit sample path
bit_sample:
.cyclesec ws2812_rx_sample_delay
        SHF   R0, LEFT         ; c3 (1 cyc): shift accumulator left
        WAIT  23               ; c4..c27 (24 cyc): total 25-cycle section
.endcyclesec
        IN    R2, UI_IN        ; c28: SAMPLE (low -> 0, high -> 1)
        AND   R2, R1           ; c29
        BZ    bit_is_0         ; c30

; bit == 1: set LSB, spill to PM[PM_ADDR++], then wait for T1H falling edge
        OR    R0, R3           ; c31 (R3 == 1)
        WCTL  PM_DATA_LO, R0   ; c32..c33 (2 cyc); PM_ADDR++
; Bounded 8-poll falling-edge wait (c34..c57, up to 1.14 us > T1H_max 950 ns)
        IN    R2, UI_IN
        AND   R2, R1
        BZ    bit_check_end
        IN    R2, UI_IN
        AND   R2, R1
        BZ    bit_check_end
        IN    R2, UI_IN
        AND   R2, R1
        BZ    bit_check_end
        IN    R2, UI_IN
        AND   R2, R1
        BZ    bit_check_end
        IN    R2, UI_IN
        AND   R2, R1
        BZ    bit_check_end
        IN    R2, UI_IN
        AND   R2, R1
        BZ    bit_check_end
        IN    R2, UI_IN
        AND   R2, R1
        BZ    bit_check_end
        IN    R2, UI_IN
        AND   R2, R1
        BZ    bit_check_end
        JMP   reset_wait       ; stuck high (> 1.14 us) -> abort frame

; bit == 0: line was already low at c28; spill partial byte directly
bit_is_0:
        WCTL  PM_DATA_LO, R0   ; c31..c32 (2 cyc); PM_ADDR++

; Check whether 24 bits (SCRATCH + 24 = 200) have been captured
bit_check_end:
        RCTL  R2, PM_ADDR      ; 1 cyc
        LDI   R3, 200          ; 176 + 24 = 200
        SUB   R2, R3
        LDI   R3, 1            ; restore unit constant (LDI preserves Z)
        BZ    publish          ; 24th bit complete -> publish (G, R, B)

; ------------ bits 1..23: unrolled 24-poll 3-cycle rising-edge detector
; Covers up to c38 + 24*3 = 110 cycles (2.20 us > 1.85 us max bit period),
; while aborting truncated < 24-bit frames cleanly to `reset_wait`.
r_next:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   bit_sample
        JMP   reset_wait       ; no next bit within ~2.2 us -> truncated frame

; ---------------------- publish first pixel's (G, R, B) with uio strobes
publish:
        LDI   R2, 183          ; SCRATCH + 7: Green byte
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        OUT   UO_OUT, R0       ; G settled on uo_out[7:0]
        LDI   R2, 0x20         ; G_STB on uio[5]
        OUT   UIO_OUT, R2
        LDI   R2, 0
        OUT   UIO_OUT, R2

        LDI   R2, 191          ; SCRATCH + 15: Red byte
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        OUT   UO_OUT, R0       ; R settled on uo_out[7:0]
        LDI   R2, 0x40         ; R_STB on uio[6]
        OUT   UIO_OUT, R2
        LDI   R2, 0
        OUT   UIO_OUT, R2

        LDI   R2, 199          ; SCRATCH + 23: Blue byte
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        OUT   UO_OUT, R0       ; B settled on uo_out[7:0] (and held)
        LDI   R2, 0x80         ; B_STB on uio[7]
        OUT   UIO_OUT, R2
        LDI   R2, 0
        OUT   UIO_OUT, R2

; Account for the >= 42 cycles already spent low after bit 23's fall on a
; 1-pixel frame; if pixels 1..N-1 follow, their high pulses hit `BNZ reset_wait`.
post_pub_reset:
        LDI   R0, 241
        JMP   reset_loop
