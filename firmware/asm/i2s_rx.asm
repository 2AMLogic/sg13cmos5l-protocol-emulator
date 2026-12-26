; i2s_rx.asm -- Philips I2S stereo receiver: recovers every stereo frame's
; 16-bit left and right samples (four bytes per frame) on the frozen DR 0017
; 16-opcode ISA (issue #907, split from #892 under epic #888; post-DR 0028
; addition, zero RTL or ISA changes).
;
; Pin assignment (DR 0010 `i2s_rx` and `i2s_rx_result` phases):
;
;   Inputs (all on dedicated input port `UI_IN` so a single 1-cycle `IN`
;   captures BCLK, WS, and SD simultaneously, keeping `uio[0..3]` free for
;   4-wire SPI flash, avoiding `ui_in[7]` PROG_MODE, `ui_in[6:5]` boot
;   straps, and `ui_in[0]` PROG_SER, and never driving the I2S lines):
;     WS        = ui_in[2]  (0x04)   word select / LRCLK (0 = left, 1 = right)
;     BCLK      = ui_in[3]  (0x08)   bit clock (16 core cycles/period: 8 low, 8 high)
;     SD        = ui_in[4]  (0x10)   serial audio data, MSB first, 1-BCLK WS delay
;
;   Outputs (`uo_out[7:0]` byte bus + one-hot push-pull byte strobes on
;   `uio[4..7]`, `UIO_DIR = 0xF0`, `UIO_OD = 0x00`):
;     RESULT    = uo_out[7:0]        recovered byte (L_HI, L_LO, R_HI, R_LO)
;     L_HI_STB  = uio[4]    (0x10)   2-cycle active-high strobe for left  [15:8]
;     L_LO_STB  = uio[5]    (0x20)   2-cycle active-high strobe for left  [7:0]
;     R_HI_STB  = uio[6]    (0x40)   2-cycle active-high strobe for right [15:8]
;     R_LO_STB  = uio[7]    (0x80)   2-cycle active-high strobe for right [7:0]
;
;   Each byte is written to `uo_out[7:0]` one full clock cycle BEFORE its
;   one-hot strobe rises on `uio[4..7]`, held steady across the 2-cycle
;   active-high pulse, and changed only after the strobe returns to `0x00`.
;   Only one `uio` bit toggles on any edge, preventing multi-bit skew
;   glitches across 1-ps 3-corner post-PnR SDF gate-level simulation and
;   distinguishing identical consecutive bytes (e.g. `0x0000` or `0xFFFF`).
;
; Framing & mid-stream / stop-anytime behavior:
;   - Philips I2S (`i2s_tx.asm`, `verification/reference_models/i2s.py`):
;     16 cycles/BCLK (8 low, 8 high), 32 BCLK/slot (16 data bits + 16 pad
;     bits = 256 core cycles of pad slack per slot). WS changes on BCLK's
;     falling edge one BCLK BEFORE the new slot's MSB: the first BCLK rising
;     edge observing the new WS level carries the previous slot's 32nd (pad)
;     bit, and the NEXT 16 BCLK rising edges carry bits 15..0 MSB-first.
;   - Mid-stream startup: `arm_ws1` first observes at least one BCLK rising
;     edge with `WS == 1` (absorbing any partial left slot at startup), then
;     `ws0` polls every BCLK rising edge until `WS` drops `1 -> 0` (absorbing
;     any partial right slot without emitting orphan bytes). Every left slot
;     re-aligns on `WS: 1 -> 0` (`ws0`) and every right slot re-aligns on
;     `WS: 0 -> 1` (`ws1`).
;   - Cycle budget during the 16 data BCLKs: `SD` on `ui_in[4]` (`0x10`) is
;     accumulated four bits at a time directly in bits `[7:4]` of `R0` with
;     zero per-bit right shifts and zero data-dependent branches. Every bit's
;     4-cycle rising-edge poll (`IN; MOV; AND; BZ`, skew `s in 0..3` cycles)
;     captures BCLK and SD in the SAME `IN` instruction and finishes packing
;     by cycle `13+s` (first bit of nibble) or `16+s` (with 1-cycle `WCTL
;     CRC_POLY, R0` nibble stash into DR 0015 P1's 4-byte `crc_poly` register
;     file), entering the next bit's 3-cycle `BCLK == 0` wait at cycle
;     `14..20 < 24` with >= 3 cycles of margin across all continuous phases
;     and all I2S-legal BCLK duty cycles (35%..65%).
;   - Pad slack budget: merging the 4 stashed nibbles into `(HI, LO)` and
;     publishing both strobed bytes takes 28 cycles out of the 240+ cycles of
;     remaining pad slack (15 pad BCLKs), leaving > 200 cycles to poll pad
;     BCLKs until the next WS edge.
;   - Unplugged lanes held low (`0`) or high (`1`) park silently in `arm_ws1`
;     with zero strobes. Stopping the engine at any moment (DR 0027 `ENG_CTRL`
;     or pin masks, or chip `rst_n = 0`) clears `uio_oe` and `uo_out` to 0.
;   - Runs forever (zero `HALT` instructions).

; ------------------------------------------------------------------ setup
        LDI   R1, 0x08          ; BCLK bit mask on ui_in[3] (held constant in R1)
        LDI   R0, 0x00
        OUT   UO_OUT, R0        ; clear result byte bus
        OUT   UIO_OUT, R0       ; preload uio[7:4] strobes low before UIO_DIR
        LDI   R2, 0xF0          ; L_HI_STB..R_LO_STB on uio[4..7]
        WCTL  UIO_DIR, R2       ; DR 0012: push-pull byte strobes on uio[7:4]

; ----------------------- mid-stream arm: observe WS == 1 on a BCLK rising edge
arm_ws1_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   arm_ws1_wl
arm_ws1_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    arm_ws1_wh
        LDI   R2, 0x04          ; WS mask on ui_in[2]
        AND   R3, R2
        BZ    arm_ws1_wl        ; still in left slot (WS == 0) -> keep waiting

; ------------------------ wait for WS: 1 -> 0 on a BCLK rising edge (left slot)
ws0_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   ws0_wl
ws0_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    ws0_wh
        LDI   R2, 0x04          ; WS mask on ui_in[2]
        AND   R3, R2
        BNZ   ws0_wl            ; still in right slot (WS == 1) -> next BCLK
        LDI   R0, 0x00          ; channel = 0 (left), rewinds crc_ptr to 0
        WCTL  CRC_CFG, R0

; ============================================= shared 16-bit slot capture (4 nibbles)
; Captures bits 15..0 across the next 16 BCLK rising edges (1-BCLK delay after
; the WS-transition rising edge just observed above).
capture_slot16:
; ---- Nibble 3: bits 15..12 -> crc_poly[7:0] high nibble
.cyclesec i2s_rx_bclk_low_poll
n3_b3_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n3_b3_wl
.endcyclesec
.cyclesec i2s_rx_bclk_high_sample
n3_b3_wh:
        IN    R0, UI_IN
        MOV   R2, R0
        AND   R2, R1
        BZ    n3_b3_wh
.endcyclesec
n3_b3_mask:
        LDI   R2, 0x10          ; SD mask on ui_in[4]
        AND   R0, R2

n3_b2_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n3_b2_wl
n3_b2_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n3_b2_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3

n3_b1_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n3_b1_wl
n3_b1_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n3_b1_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3

n3_b0_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n3_b0_wl
n3_b0_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n3_b0_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3
        WCTL  CRC_POLY, R0      ; stash [b15..b12, 0000] at ptr=0 -> ptr=1

; ---- Nibble 2: bits 11..8 -> crc_poly[15:8] high nibble
n2_b3_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n2_b3_wl
n2_b3_wh:
        IN    R0, UI_IN
        MOV   R2, R0
        AND   R2, R1
        BZ    n2_b3_wh
        LDI   R2, 0x10
        AND   R0, R2

n2_b2_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n2_b2_wl
n2_b2_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n2_b2_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3

n2_b1_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n2_b1_wl
n2_b1_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n2_b1_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3

n2_b0_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n2_b0_wl
n2_b0_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n2_b0_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3
        WCTL  CRC_POLY, R0      ; stash [b11..b8, 0000] at ptr=1 -> ptr=2

; ---- Nibble 1: bits 7..4 -> crc_poly[23:16] high nibble
n1_b3_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n1_b3_wl
n1_b3_wh:
        IN    R0, UI_IN
        MOV   R2, R0
        AND   R2, R1
        BZ    n1_b3_wh
        LDI   R2, 0x10
        AND   R0, R2

n1_b2_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n1_b2_wl
n1_b2_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n1_b2_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3

n1_b1_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n1_b1_wl
n1_b1_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n1_b1_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3

n1_b0_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n1_b0_wl
n1_b0_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n1_b0_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3
        WCTL  CRC_POLY, R0      ; stash [b7..b4, 0000] at ptr=2 -> ptr=3

; ---- Nibble 0: bits 3..0 -> crc_poly[31:24] (wraps ptr 3 -> 0) and stays in R0
n0_b3_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n0_b3_wl
n0_b3_wh:
        IN    R0, UI_IN
        MOV   R2, R0
        AND   R2, R1
        BZ    n0_b3_wh
        LDI   R2, 0x10
        AND   R0, R2

n0_b2_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n0_b2_wl
n0_b2_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n0_b2_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3

n0_b1_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n0_b1_wl
n0_b1_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n0_b1_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3

n0_b0_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   n0_b0_wl
n0_b0_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    n0_b0_wh
        LDI   R2, 0x10
        AND   R3, R2
        SHF   R0, LEFT
        OR    R0, R3
        WCTL  CRC_POLY, R0      ; stash [b3..b0, 0000] at ptr=3 -> wraps ptr to 0

; ===================== 16-BCLK pad slack (256 cycles): merge & publish 2 bytes
slot_done:
        RCTL  R3, CRC_POLY      ; R3 = [b15..b12, 0000] (ptr 0 -> 1)
        RCTL  R2, CRC_POLY      ; R2 = [b11..b8,  0000] (ptr 1 -> 2)
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        OR    R3, R2            ; R3 = HI byte [b15..b8]
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT         ; R0 = [0000, b3..b0]
        RCTL  R2, CRC_POLY      ; R2 = [b7..b4, 0000] (ptr 2 -> 3)
        OR    R0, R2            ; R0 = LO byte [b7..b0]
        RCTL  R2, CRC_CFG       ; 0x00 = left slot, 0x01 = right slot
        OR    R2, R2
        BNZ   pub_right

; ---- Left slot publication: L_HI (L_HI_STB=0x10), then L_LO (L_LO_STB=0x20)
pub_left:
        OUT   UO_OUT, R3        ; pre-settle L_HI on uo_out[7:0]
        LDI   R2, 0x10          ; L_HI_STB on uio[4] (1 cycle after UO_OUT)
        OUT   UIO_OUT, R2       ; L_HI_STB high (cycle 1 of 2)
        LDI   R3, 0x00          ; L_HI_STB high (cycle 2 of 2)
        OUT   UIO_OUT, R3       ; L_HI_STB low
        OUT   UO_OUT, R0        ; pre-settle L_LO on uo_out[7:0]
        LDI   R2, 0x20          ; L_LO_STB on uio[5] (1 cycle after UO_OUT)
        OUT   UIO_OUT, R2       ; L_LO_STB high (cycle 1 of 2)
        NOP                     ; L_LO_STB high (cycle 2 of 2)
        OUT   UIO_OUT, R3       ; L_LO_STB low

; ----------------------- wait for WS: 0 -> 1 on a BCLK rising edge (right slot)
ws1_wl:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   ws1_wl
ws1_wh:
        IN    R3, UI_IN
        MOV   R2, R3
        AND   R2, R1
        BZ    ws1_wh
        LDI   R2, 0x04          ; WS mask on ui_in[2]
        AND   R3, R2
        BZ    ws1_wl            ; still in left pad (WS == 0) -> next BCLK
        LDI   R0, 0x01          ; channel = 1 (right), rewinds crc_ptr to 0
        WCTL  CRC_CFG, R0
        JMP   capture_slot16

; ---- Right slot publication: R_HI (R_HI_STB=0x40), then R_LO (R_LO_STB=0x80)
pub_right:
        OUT   UO_OUT, R3        ; pre-settle R_HI on uo_out[7:0]
        LDI   R2, 0x40          ; R_HI_STB on uio[6] (1 cycle after UO_OUT)
        OUT   UIO_OUT, R2       ; R_HI_STB high (cycle 1 of 2)
        LDI   R3, 0x00          ; R_HI_STB high (cycle 2 of 2)
        OUT   UIO_OUT, R3       ; R_HI_STB low
        OUT   UO_OUT, R0        ; pre-settle R_LO on uo_out[7:0]
        LDI   R2, 0x80          ; R_LO_STB on uio[7] (1 cycle after UO_OUT)
        OUT   UIO_OUT, R2       ; R_LO_STB high (cycle 1 of 2)
        NOP                     ; R_LO_STB high (cycle 2 of 2)
        OUT   UIO_OUT, R3       ; R_LO_STB low (R_LO stays on uo_out)
        JMP   ws0_wl            ; next stereo frame forever
