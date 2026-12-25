; classify_rules.asm -- Passive multi-protocol bus classifier (issue #867,
; epic #862 phase 2; DR 0027 Engine 1 classifier on DR 0030's uio[7:4] bus row).
;
; Passively observes unknown traffic on `uio[7:4]` (`W0..W3`, `BUS_UIO_MASK =
; 0xF0`) without EVER writing `UIO_DIR`, `UIO_OD`, or `UIO_OUT` (`uio_oe[7:4]`
; remains `0` throughout), identifies `uart` (`0x02`), `can` (`0x04`), `i2c`
; (`0x05`), `spi` (`0x06`), `ws2812` (`0x80`), or `unknown` (`0xC0`), posts the
; non-zero verdict byte to Engine 0's mailbox (`WCTL MBOX_STATUS` dest `0`,
; `WCTL MBOX_DATA` `0x1D`, directly compatible with `firmware/asm/supervisor.asm`),
; mirrors the verdict on `UO_OUT` for single-engine gate-level verification,
; and executes `HALT`.
;
; Image budget & warm-restart safety:
;   * 236 program words (`0x00..0xEB`), leaving `0xEC..0xFD` for 18 16-bit edge
;     records (`17` inter-edge pulses), `0xFE` for the `{0xFF, 0xFF}` sentinel,
;     and word `0xFF` (`255`) completely untouched for single-image `mkflash.py`
;     CRC-16/XMODEM signing (`<= 255` words).
;   * Executable instructions (`0x00..0xEB`) are never overwritten at runtime,
;     so restarting Engine 1 via `ENG_CTRL` (`eng_run_mask[1]`) behaves bit-
;     and cycle-identically to a cold reset + reload.
;
; Stage 1 -- Fixed-period 11-cycle (220 ns at 50 MHz) polling & 80 ns glitch
;            rejection:
;   * Polls `UIO_IN & 0xF0` every 11 core cycles (`R1 += 2`, wrapping every
;     128 polls = 28.16 us into `LINE_CFG`).
;   * Any transition on `uio[7:4]` is re-sampled 4 cycles (`80 ns`) later;
;     pulses `< 80 ns` are rejected as channel glitches without disturbing the
;     pulse timer.
;   * Confirmed edges store raw `{poll_hi, poll_lo}` into `PM[0xEC..0xFD]` in
;     constant time (zero variable-shift deadtime inside Stage 1) and OR the
;     changed-wire mask into `CRC_POLY[0]` (`active`).
;   * Initial watch budget is `0x7F` wraps (`~3.58 ms`); after 8 confirmed
;     edges (`PM_ADDR == 0xF4`), the post-burst silence timeout tightens to
;     `0x03` wraps (`~84.5 us`) so short bursts commit promptly without ever
;     guessing a protocol on idle/stuck timeouts.
;
; Stage 2 -- `fp7` logarithmic pulse normalization & decision tree:
;   * Converts the 17 inter-edge durations `PM[0xED..end]` in place into 7-bit
;     piecewise-linear log2 micro-floats `fp7 = 8 * exp + mant` (+8 per octave),
;     tracking `min_fp7` (`LINE_CFG`) and `or_fp7` (`CRC_CFG`).
;   * Multi-wire (`popcount(active) >= 2`): rejects timed-out or wide-gap
;     (`or_fp7 >= 64`) noise; classifies 2-wire (`SCL`, `SDA`) as `i2c` (`0x05`)
;     and 3/4-wire (`CS`, `SCLK`, `MOSI`[, `MISO`]) as `spi` (`0x06`).
;   * Single-wire (`popcount(active) == 1`):
;       - Idle-low (`(init_bus & active) == 0`) sub-microsecond bursts
;         (`(or_fp7 & 0x70) == 0`) -> `ws2812` (`0x80`); idle-high sub-us
;         Manchester bursts (e.g. DALI) -> `unknown` (`0xC0`).
;       - NRZ harmonic & CAN 5-equal-bit stuffing scan (`m = (fp7 - min_fp7) >> 2`):
;         counts `3T..5T` pulses (`m in 3..5`) in `R1` (`s35`), flags unstuffed
;         UART runs (`LOW 6T..10T` or `HIGH 6T..7T`) in `R2[0]` (`uart_sig`),
;         flags CAN `>= 14T` recessive `EOF + IFS + gap` (`HIGH m in 8..9`) in
;         `R2[5]` (`can_eof`), and rejects non-harmonic outliers (`m >= 10`) as
;         `unknown` (`0xC0`).

start:
        LDI   R1, 0x00
        WCTL  MBOX_STATUS, R1       ; mailbox destination <- Engine 0
        WCTL  LINE_CFG, R1          ; poll_hi <- 0
        WCTL  CRC_CFG, R1           ; crc_ptr <- 0
        WCTL  CRC_POLY, R1          ; CRC_POLY[0] (active wire mask) <- 0x00
        IN    R0, UIO_IN            ; sample initial bus state (edge 7 after reset)
        LDI   R2, 0xF0
        AND   R0, R2                ; isolate uio[7:4] (W0..W3)
        WCTL  CRC_POLY, R0          ; CRC_POLY[1] (init_bus) <- R0
        WCTL  CRC_POLY, R1          ; CRC_POLY[2] (to_flag)  <- 0x00
        LDI   R1, 0x7F              ; initial idle watch budget (~3.58 ms)
        WCTL  CRC_CFG, R1
        LDI   R1, 0xec              ; BUF_FIRST = 0xEC (18 edge slots 0xEC..0xFD)
        WCTL  PM_ADDR, R1
        LDI   R1, 0x00

.cyclesec poll_loop
poll_loop:
        LDI   R3, 0x02
        ADD   R1, R3
        BZ    poll_wrap
        WAIT  2
poll_sample:
        IN    R3, UIO_IN
        AND   R3, R2
        XOR   R3, R0
        BNZ   edge_cand
        JMP   poll_loop             ; 11 core cycles per steady-state poll
.endcyclesec

poll_wrap:
        RCTL  R3, LINE_CFG
        LDI   R2, 0x01
        ADD   R3, R2
        WCTL  LINE_CFG, R3
        RCTL  R2, CRC_CFG
        SUB   R2, R3
        LDI   R2, 0xF0
        BNZ   poll_sample

s1_timeout:
        SUB   R0, R2                ; any bus wire stuck low at timeout -> unknown
        BNZ   commit_unknown
        LDI   R3, 0x01              ; record to_flag = 1 in CRC_POLY[2]
        WCTL  CRC_CFG, R3
        RCTL  R0, CRC_POLY
        RCTL  R0, CRC_POLY
        WCTL  CRC_POLY, R3
        JMP   stage1_done

edge_cand:
        IN    R3, UIO_IN            ; confirm sample +4 cycles (+80 ns) after poll_sample
        AND   R3, R2
        MOV   R2, R3
        XOR   R3, R0
        BZ    glitch_rej            ; < 80 ns glitch rejected
        RCTL  R0, LINE_CFG
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R1        ; store {poll_hi, poll_lo} at PM[PM_ADDR]++
        RCTL  R0, CRC_CFG
        WCTL  CRC_CFG, R0           ; rewind crc_ptr <- 0 preserving timeout budget
        RCTL  R1, CRC_POLY
        OR    R3, R1
        WCTL  CRC_CFG, R0
        WCTL  CRC_POLY, R3          ; CRC_POLY[0] |= changed_wires
        MOV   R0, R2
        RCTL  R3, PM_ADDR
        LDI   R1, 0xfe
        SUB   R1, R3
        BZ    stage1_done           ; 18 edges captured -> analyze immediately
        LDI   R1, 0xf4              ; after 8th edge (0xEC + 8 = 0xF4), tighten timeout
        SUB   R3, R1
        BNZ   s1_keep_to
        LDI   R3, 0x03              ; post-burst silence budget (~84.5 us)
        WCTL  CRC_CFG, R3
s1_keep_to:
        LDI   R1, 0x00
        WCTL  LINE_CFG, R1
        LDI   R1, 0x02
glitch_rej:
        LDI   R2, 0xF0
        JMP   poll_loop

stage1_done:
        RCTL  R1, PM_ADDR
        LDI   R3, 0xFF
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3        ; write {0xFF, 0xFF} sentinel at PM[end]
        LDI   R3, 0xec
        SUB   R1, R3                ; R1 = n_edges
        LDI   R3, 0xF8
        AND   R3, R1                ; require >= 8 confirmed edges
        BZ    commit_unknown
        LDI   R0, 0x7F
        WCTL  LINE_CFG, R0          ; LINE_CFG (min_fp7) <- 0x7F
        LDI   R0, 0x00
        WCTL  CRC_CFG, R0           ; CRC_CFG  (or_fp7)  <- 0x00
        WCTL  PM_DATA_HI, R0        ; clear pm_hi latch for in-place fp7 writeback
        LDI   R3, 0xed              ; BUF_PULSE1 = 0xED (skip lead-in slot 0xEC)
        WCTL  PM_ADDR, R3

norm_min_loop:
        RCTL  R0, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        LDI   R3, 0x80
        AND   R3, R0
        BNZ   min_done              ; sentinel reached
        LDI   R2, 0x00
s2_nloop:
        OR    R0, R0
        BNZ   s2_nshift
        LDI   R3, 0xF0
        AND   R3, R1
        BZ    s2_ndone
s2_nshift:
        SHF   R1, RIGHT
        LDI   R3, 0x08
        ADD   R2, R3
        LDI   R3, 0x01
        AND   R3, R0
        BZ    s2_nhi
        LDI   R3, 0x80
        OR    R1, R3
s2_nhi:
        SHF   R0, RIGHT
        JMP   s2_nloop
s2_ndone:
        ADD   R1, R2                ; R1 = fp7 (0..0x7F)
        RCTL  R3, PM_ADDR
        LDI   R2, 0xFF
        ADD   R3, R2
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_LO, R1        ; write fp7 in place and advance PM_ADDR
        RCTL  R2, CRC_CFG
        OR    R2, R1
        WCTL  CRC_CFG, R2           ; or_fp7 |= fp7
        RCTL  R0, LINE_CFG
        SUB   R0, R1
        LDI   R3, 0x80
        AND   R3, R0
        BNZ   min_keep
        LDI   R0, 0x00
min_keep:
        ADD   R0, R1
        WCTL  LINE_CFG, R0          ; min_fp7 = min(min_fp7, fp7)
        JMP   norm_min_loop

min_done:
        RCTL  R1, CRC_CFG           ; R1 = or_fp7
        WCTL  CRC_CFG, R1           ; rewind crc_ptr <- 0
        RCTL  R2, CRC_POLY          ; R2 = active wire mask (crc_ptr -> 1)
        MOV   R3, R2
        LDI   R0, 0xF0
        ADD   R3, R0                ; R3 = active - 0x10
        AND   R3, R2                ; clear lowest set bit of active
        BZ    single_wire           ; popcount(active) == 1
        LDI   R2, 0x40
        AND   R2, R1                ; reject wide-gap multi-wire noise (or_fp7 >= 64)
        BNZ   commit_unknown
        RCTL  R2, CRC_POLY          ; skip init_bus (crc_ptr -> 2)
        RCTL  R2, CRC_POLY          ; R2 = to_flag  (crc_ptr -> 3)
        OR    R2, R2
        BNZ   commit_unknown        ; reject timed-out partial multi-wire noise
        ADD   R0, R3                ; R0 = 0xF0 + R3 = R3 - 0x10
        AND   R0, R3                ; clear second lowest set bit of active
        BNZ   commit_spi            ; popcount(active) >= 3 -> SPI (0x06)
        LDI   R0, 0x05              ; popcount(active) == 2 -> I2C (0x05)
        JMP   commit_ans
commit_spi:
        LDI   R0, 0x06
        JMP   commit_ans

single_wire:
        RCTL  R3, CRC_POLY          ; R3 = init_bus (crc_ptr -> 2)
        AND   R3, R2                ; R3 = init_bus & active (0 if idle-low, !=0 if idle-high)
        LDI   R2, 0x70
        AND   R2, R1                ; all pulses < 16 in fp7?
        BNZ   sw_nrz
        OR    R3, R3
        LDI   R0, 0x80              ; idle-low sub-us pulse train -> WS2812 (0x80)
        BZ    commit_ans
        JMP   commit_unknown        ; idle-high sub-us pulse train (e.g. DALI) -> unknown

sw_nrz:
        OR    R3, R3
        LDI   R2, 0x80              ; R2[7] = polarity of Pulse 1 (1 = HIGH, 0 = LOW)
        BZ    nrz_go
        LDI   R2, 0x00
nrz_go:
        LDI   R1, 0x00              ; R1 = count of 3T..5T pulses (s35)
        LDI   R3, 0xed
        WCTL  PM_ADDR, R3

nrz_loop:
        RCTL  R3, PM_DATA_HI
        RCTL  R3, PM_DATA_LO
        LDI   R0, 0x80
        AND   R0, R3
        BNZ   nrz_verdict
        RCTL  R0, LINE_CFG
        SUB   R3, R0                ; d = fp7 - min_fp7
        SHF   R3, RIGHT
        SHF   R3, RIGHT             ; m = d >> 2
        LDI   R0, 0x03
        SUB   R3, R0                ; m < 3 (1T..2T) -> valid in both UART and CAN
        LDI   R0, 0x80
        AND   R0, R3
        BNZ   nrz_flip
        LDI   R0, 0x03
        SUB   R3, R0                ; 3 <= m <= 5 (3T..5T) -> valid stuffed run
        LDI   R0, 0x80
        AND   R0, R3
        BZ    nrz_ge24
        LDI   R0, 0x01
        ADD   R1, R0
        JMP   nrz_flip

nrz_ge24:
        LDI   R0, 0x80
        AND   R0, R2
        BZ    nrz_lo24
        OR    R3, R3                ; HIGH pulse m == 6 (6T..7T, impossible in CAN) -> UART
        LDI   R0, 0x01
        BZ    nrz_set
        SUB   R3, R0                ; m == 7 guard band
        BZ    nrz_flip
        LDI   R0, 0xFC              ; HIGH m >= 12 -> non-harmonic outlier (1-Wire/stuck)
        AND   R0, R3
        BNZ   commit_unknown
        LDI   R0, 0x20              ; HIGH m in 8..11 (>= 14T CAN EOF + IFS + gap)
        JMP   nrz_set

nrz_lo24:
        LDI   R0, 0xFC              ; LOW m >= 10 -> break/stuck/1-Wire reset -> unknown
        AND   R0, R3
        BNZ   commit_unknown
        LDI   R0, 0x01              ; LOW m in 6..9 (6T..10T, violates CAN 5-bit stuff) -> UART
nrz_set:
        OR    R2, R0
nrz_flip:
        LDI   R0, 0x80
        XOR   R2, R0
        JMP   nrz_loop

nrz_verdict:
        RCTL  R0, LINE_CFG          ; R0 = min_fp7
        LDI   R3, 17
        SUB   R0, R3                ; min_fp7 < 17 (> ~500 kbit/s, above UART ceiling)
        LDI   R3, 0x80
        AND   R3, R0
        BNZ   v_can_chk
        LDI   R3, 0x01
        AND   R3, R2                ; unstuffed >= 6T signature observed -> UART (0x02)
        BNZ   commit_uart
        LDI   R3, 28
        SUB   R0, R3                ; min_fp7 >= 45 (< ~45 kbaud, below 50 kbit/s CAN floor) -> UART
        LDI   R3, 0x80
        AND   R0, R3
        BZ    commit_uart
        LDI   R0, 0x20
        AND   R0, R2                ; CAN >= 14T recessive EOF+IFS observed -> CAN check
        BNZ   v_can_no_to
        JMP   commit_unknown

v_can_chk:
        LDI   R0, 0xFC
        AND   R0, R1                ; require s35 >= 4 stuffed 3T..5T pulses
        BZ    commit_unknown
v_can_no_to:
        RCTL  R0, CRC_POLY          ; R0 = CRC_POLY[2] (to_flag)
        OR    R0, R0
        LDI   R0, 0x04              ; CAN 2.0A (0x04) when full 18-edge burst captured
        BZ    commit_ans

commit_unknown:
        LDI   R0, 0xC0              ; unknown / unrecognized (target=Eng3, slot=0 no-load)
        JMP   commit_ans
commit_uart:
        LDI   R0, 0x02              ; UART 8N1 (target=Eng2, slot=2)
commit_ans:
        WCTL  MBOX_DATA, R0
        OUT   UO_OUT, R0
        HALT
