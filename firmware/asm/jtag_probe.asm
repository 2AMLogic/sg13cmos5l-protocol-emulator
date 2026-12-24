; jtag_probe.asm -- IEEE 1149.1 JTAG controller (probe/host) on the frozen ISA
; (issue #859). Zero RTL or ISA changes: base DR 0001 instructions plus DR 0012
; runtime pin direction (`UIO_DIR = 0x0B`, `UIO_OD = 0x00` untouched).
;
; Role & Digilent 6-pin JTAG / Pmod header pinout (upper `uio` row, Pins 1..6):
;   Pin 1 = uio[0] = TMS  (mask 0x01, push-pull output from controller)
;   Pin 2 = uio[1] = TDI  (mask 0x02, push-pull output -> target TAP TDI input)
;   Pin 3 = uio[2] = TDO  (mask 0x04, input <- target TAP TDO output)
;   Pin 4 = uio[3] = TCK  (mask 0x08, push-pull output from controller)
;   Pin 5 = GND
;   Pin 6 = 3V3 / VDD (target VREF on a 6-pin Digilent JTAG-HS2 header)
; IEEE 1149.1 names TDI and TDO from the target TAP's perspective, matching the
; Digilent JTAG-HS2 cable silkscreen (`TMS, TDI, TDO, TCK, GND, VDD`), so Pins
; 1..5 wire 1-to-1 to a 3.3 V target's 6-pin Digilent JTAG header.
;
; Supported IR length ceiling: MAX_IR_LEN = 16 bits.
; Shifting 16 ones (`TDI = 1`) through `Shift-IR` loads the mandatory all-ones
; `BYPASS` instruction into any single IEEE 1149.1 TAP (or series chain) whose
; total instruction-register length is between 2 and 16 bits inclusive.
;
; End-to-end controller sequence:
;   1. Test-Logic-Reset: 5 rising TCK edges with TMS = 1 (forces any 16-state
;      TAP into Test-Logic-Reset and selects IDCODE on TAPs that implement it).
;   2. IDCODE DR scan: navigate Test-Logic-Reset -> Run-Test/Idle ->
;      Select-DR-Scan -> Capture-DR -> Shift-DR, shift out 32 bits of IDCODE
;      LSB first (31 clocks with TMS = 0, 32nd clock with TMS = 1 -> Exit1-DR),
;      streaming each masked TDO observation (0x04 or 0x00) on `uo_out` with
;      zero data-dependent branches.
;   3. BYPASS IR scan: navigate Exit1-DR -> Update-DR -> Select-DR-Scan ->
;      Select-IR-Scan -> Capture-IR -> Shift-IR, shift 16 ones (TDI = 1; 15
;      clocks with TMS = 0, 16th clock with TMS = 1 -> Exit1-IR), streaming
;      each masked TDO observation (observing the mandatory `...01` IR capture
;      followed by shifted-in ones when `ir_length < 16`) on `uo_out`.
;   4. BYPASS DR scan: navigate Exit1-IR -> Update-IR (latches all-ones BYPASS)
;      -> Select-DR-Scan -> Capture-DR (captures mandatory 0 into the 1-bit
;      BYPASS DR) -> Shift-DR, shift the non-palindromic 8-bit pattern `0x4B`
;      (LSB first: 1,1,0,1,0,0,1,0) plus one flush clock (9 Shift-DR clocks
;      total, 9th with TMS = 1 -> Exit1-DR), observing `[0] + bits_lsb(0x4B)`
;      (the captured 0 followed by `0x4B` delayed by 1 TCK bit) on `uo_out`.
;   5. Clean park: navigate Exit1-DR -> Update-DR -> Run-Test/Idle, rest with
;      TCK = 0, TMS = 0, TDI = 0, and HALT.
;
; Signal & sampling discipline (core cycles; 1 cycle = 20 ns only at target-spec
; row 4's unconfirmed 50 MHz core clock):
;   - TMS and TDI change ONLY while TCK is already low (never on the same `OUT`
;     that raises or lowers TCK), giving >= 1 core cycle of setup before every
;     TCK rising edge and >= 1 core cycle of hold after every TCK falling edge.
;   - TCK high pulse width is 1 core cycle across every phase.
;   - IEEE 1149.1 TAPs update TDO on the FALLING edge of TCK. Every `IN R3,
;     UIO_IN` samples TDO in the TCK-low window BEFORE the next rising TCK edge:
;       * IDCODE / Shift-IR loops (TCK high = 1 cycle, TCK low = 8 cycles,
;         period = 9 cycles): TDO is sampled 4 cycles after TCK falls and
;         4 cycles before TCK rises (centre of the 8-cycle TCK-low phase).
;       * BYPASS pattern loop (TCK high = 1 cycle, TCK low = 16 cycles,
;         period = 17 cycles): TDO is sampled 4 cycles after TCK falls on bit 0
;         (5 cycles on bits 1..8) and 10 cycles before TCK rises.
;   - Zero data-dependent branches: 0 assembler lint warnings.

; ------------------------------------------------------- setup (4 words)
        LDI   R0, 0x01         ; idle image: TCK=0, TDI=0, TMS=1
        LDI   R1, 0x0B         ; UIO_DIR: TCK(3), TDI(1), TMS(0) out; TDO(2) in
        OUT   UIO_OUT, R0      ; preload idle image before enabling pad drivers
        WCTL  UIO_DIR, R1      ; enable push-pull drivers on TCK, TDI, TMS

; --------------------- 1. Test-Logic-Reset: 5x TMS=1 clocks (7 words)
        LDI   R1, 0x09         ; TCK=1, TDI=0, TMS=1
        LDI   R2, 5            ; 5 rising TCK edges -> Test-Logic-Reset
        LDI   R3, 1
tlr_loop:
.cyclesec tlr_bit
        OUT   UIO_OUT, R1      ; TCK rises (TMS=1)
        OUT   UIO_OUT, R0      ; TCK falls (TMS=1)
        SUB   R2, R3
        BNZ   tlr_loop
.endcyclesec

; -------- 2a. Navigate Test-Logic-Reset -> Shift-DR (4 clocks, 13 words)
        LDI   R2, 0x00         ; TCK=0, TDI=0, TMS=0
        LDI   R3, 0x08         ; TCK=1, TDI=0, TMS=0
        OUT   UIO_OUT, R2      ; set TMS=0 while TCK=0
        OUT   UIO_OUT, R3      ; rise 1 (TMS=0): Test-Logic-Reset -> Run-Test/Idle
        OUT   UIO_OUT, R2      ; fall
        OUT   UIO_OUT, R0      ; set TMS=1 while TCK=0
        OUT   UIO_OUT, R1      ; rise 2 (TMS=1): Run-Test/Idle -> Select-DR-Scan
        OUT   UIO_OUT, R0      ; fall
        OUT   UIO_OUT, R2      ; set TMS=0 while TCK=0
        OUT   UIO_OUT, R3      ; rise 3 (TMS=0): Select-DR-Scan -> Capture-DR
        OUT   UIO_OUT, R2      ; fall
        OUT   UIO_OUT, R3      ; rise 4 (TMS=0): Capture-DR -> Shift-DR (captures IDCODE)
        OUT   UIO_OUT, R2      ; fall (Shift-DR: TAP enables TDO with IDCODE[0])

; -------- 2b. Shift out 32-bit IDCODE LSB-first onto uo_out (20 words)
        LDI   R0, 0x04         ; TDO mask (uio[2])
        LDI   R1, 0x08         ; TCK=1, TDI=0, TMS=0
        LDI   R2, 31           ; bits 0..30 remain in Shift-DR (TMS=0)
idcode_loop:
.cyclesec idcode_bit
        IN    R3, UIO_IN       ; sample TDO in TCK-low (4 cycles after TCK fall)
        AND   R3, R0           ; isolate TDO (0x04 or 0x00)
        OUT   UO_OUT, R3       ; report sampled IDCODE bit
        LDI   R3, 0x00         ; TCK=0, TDI=0, TMS=0
        OUT   UIO_OUT, R1      ; TCK rises (shifts IDCODE right by 1)
        OUT   UIO_OUT, R3      ; TCK falls (TAP updates TDO on falling edge)
        LDI   R3, 1
        SUB   R2, R3
        BNZ   idcode_loop
.endcyclesec
        ; Bit 31 (32nd IDCODE bit): sample in TCK-low, then exit Shift-DR -> Exit1-DR
        IN    R3, UIO_IN       ; sample IDCODE[31] in TCK-low (4 cycles after fall)
        AND   R3, R0           ; isolate TDO
        OUT   UO_OUT, R3       ; report IDCODE[31]
        LDI   R2, 0x01         ; TCK=0, TDI=0, TMS=1
        OUT   UIO_OUT, R2      ; set TMS=1 while TCK=0
        LDI   R3, 0x09         ; TCK=1, TDI=0, TMS=1
        OUT   UIO_OUT, R3      ; 32nd rise (TMS=1): Shift-DR -> Exit1-DR
        OUT   UIO_OUT, R2      ; fall (Exit1-DR: TAP tri-states TDO)

; -------- 3a. Navigate Exit1-DR -> Shift-IR (5 clocks, 16 words)
        OUT   UIO_OUT, R3      ; rise 1 (TMS=1): Exit1-DR -> Update-DR
        OUT   UIO_OUT, R2      ; fall
        OUT   UIO_OUT, R3      ; rise 2 (TMS=1): Update-DR -> Select-DR-Scan
        OUT   UIO_OUT, R2      ; fall
        OUT   UIO_OUT, R3      ; rise 3 (TMS=1): Select-DR-Scan -> Select-IR-Scan
        OUT   UIO_OUT, R2      ; fall
        LDI   R2, 0x00         ; TCK=0, TDI=0, TMS=0
        LDI   R3, 0x08         ; TCK=1, TDI=0, TMS=0
        OUT   UIO_OUT, R2      ; set TMS=0 while TCK=0
        OUT   UIO_OUT, R3      ; rise 4 (TMS=0): Select-IR-Scan -> Capture-IR
        OUT   UIO_OUT, R2      ; fall
        OUT   UIO_OUT, R3      ; rise 5 (TMS=0): Capture-IR -> Shift-IR (captures ...01)
        OUT   UIO_OUT, R2      ; fall (Shift-IR: TAP enables TDO with IR[0]=1)
        LDI   R2, 0x02         ; TCK=0, TDI=1, TMS=0
        OUT   UIO_OUT, R2      ; set TDI=1 while TCK=0 for all-ones BYPASS load

; -------- 3b. Shift 16 ones (BYPASS, MAX_IR_LEN=16) in Shift-IR (19 words)
        LDI   R1, 0x0A         ; TCK=1, TDI=1, TMS=0 (R0 still holds 0x04)
        LDI   R2, 15           ; bits 0..14 remain in Shift-IR (TMS=0, TDI=1)
ir_loop:
.cyclesec ir_bit
        IN    R3, UIO_IN       ; sample TDO in TCK-low (4 cycles after TCK fall)
        AND   R3, R0           ; isolate TDO (0x04 or 0x00)
        OUT   UO_OUT, R3       ; report sampled IR bit
        LDI   R3, 0x02         ; TCK=0, TDI=1, TMS=0
        OUT   UIO_OUT, R1      ; TCK rises (shifts TDI=1 into IR MSB)
        OUT   UIO_OUT, R3      ; TCK falls (TAP updates TDO on falling edge)
        LDI   R3, 1
        SUB   R2, R3
        BNZ   ir_loop
.endcyclesec
        ; Bit 15 (16th IR bit): sample in TCK-low, then exit Shift-IR -> Exit1-IR
        IN    R3, UIO_IN       ; sample 16th IR bit in TCK-low (4 cycles after fall)
        AND   R3, R0           ; isolate TDO
        OUT   UO_OUT, R3       ; report 16th IR bit
        LDI   R2, 0x03         ; TCK=0, TDI=1, TMS=1
        OUT   UIO_OUT, R2      ; set TMS=1, TDI=1 while TCK=0
        LDI   R3, 0x0B         ; TCK=1, TDI=1, TMS=1
        OUT   UIO_OUT, R3      ; 16th rise (TMS=1, TDI=1): Shift-IR -> Exit1-IR
        OUT   UIO_OUT, R2      ; fall (Exit1-IR: TAP tri-states TDO)

; -------- 4a. Navigate Exit1-IR -> Update-IR -> Shift-DR (4 clocks, 14 words)
        LDI   R2, 0x01         ; TCK=0, TDI=0, TMS=1
        LDI   R3, 0x09         ; TCK=1, TDI=0, TMS=1
        OUT   UIO_OUT, R2      ; clear TDI=0 while TCK=0, keep TMS=1
        OUT   UIO_OUT, R3      ; rise 1 (TMS=1): Exit1-IR -> Update-IR
        OUT   UIO_OUT, R2      ; fall (Update-IR: latches all-ones BYPASS!)
        OUT   UIO_OUT, R3      ; rise 2 (TMS=1): Update-IR -> Select-DR-Scan
        OUT   UIO_OUT, R2      ; fall
        LDI   R2, 0x00         ; TCK=0, TDI=0, TMS=0
        LDI   R3, 0x08         ; TCK=1, TDI=0, TMS=0
        OUT   UIO_OUT, R2      ; set TMS=0 while TCK=0
        OUT   UIO_OUT, R3      ; rise 3 (TMS=0): Select-DR-Scan -> Capture-DR
        OUT   UIO_OUT, R2      ; fall
        OUT   UIO_OUT, R3      ; rise 4 (TMS=0): Capture-DR -> Shift-DR (captures 0)
        OUT   UIO_OUT, R2      ; fall (Shift-DR: TAP enables TDO with captured 0)

; ---- 4b. Shift 0x4B + 1 flush bit through 1-bit BYPASS DR (28 words)
        LDI   R1, 0x4B         ; non-palindromic 8-bit test pattern (LSB-first)
        LDI   R2, 8            ; 8 pattern bits in Shift-DR (TMS=0)
bypass_loop:
.cyclesec bypass_bit
        LDI   R0, 0x04         ; TDO mask (uio[2])
        IN    R3, UIO_IN       ; sample TDO in TCK-low (4..5 cycles after fall)
        AND   R3, R0           ; isolate TDO (0x04 or 0x00)
        OUT   UO_OUT, R3       ; report sampled BYPASS bit
        MOV   R3, R1           ; extract LSB of remaining pattern
        LDI   R0, 0x01
        AND   R3, R0           ; R3 = 0x00 or 0x01
        SHF   R3, LEFT         ; R3 = TDI image (0x00 or 0x02), TCK=0, TMS=0
        OUT   UIO_OUT, R3      ; set TDI while TCK=0
        LDI   R0, 0x08         ; TCK bit mask (uio[3])
        OR    R0, R3           ; R0 = TCK=1 | TDI, TMS=0
        OUT   UIO_OUT, R0      ; TCK rises (shifts TDI into 1-bit BYPASS DR)
        OUT   UIO_OUT, R3      ; TCK falls (TDI steady; TAP updates TDO)
        SHF   R1, RIGHT        ; advance pattern to next bit
        LDI   R3, 1
        SUB   R2, R3
        BNZ   bypass_loop
.endcyclesec
        ; 9th BYPASS bit (pattern[7] delayed by 1 TCK) + exit Shift-DR -> Exit1-DR
        LDI   R0, 0x04         ; TDO mask (uio[2])
        IN    R3, UIO_IN       ; sample pattern[7] in TCK-low (5 cycles after fall)
        AND   R3, R0           ; isolate TDO
        OUT   UO_OUT, R3       ; report 9th BYPASS bit
        LDI   R2, 0x01         ; TCK=0, TDI=0, TMS=1
        OUT   UIO_OUT, R2      ; set TMS=1, TDI=0 while TCK=0
        LDI   R3, 0x09         ; TCK=1, TDI=0, TMS=1
        OUT   UIO_OUT, R3      ; 9th rise (TMS=1): Shift-DR -> Exit1-DR
        OUT   UIO_OUT, R2      ; fall (Exit1-DR: TAP tri-states TDO)

; ---------------- 5. Return to Run-Test/Idle and HALT (8 words)
        OUT   UIO_OUT, R3      ; rise 1 (TMS=1): Exit1-DR -> Update-DR
        OUT   UIO_OUT, R2      ; fall
        LDI   R2, 0x00         ; TCK=0, TDI=0, TMS=0
        LDI   R3, 0x08         ; TCK=1, TDI=0, TMS=0
        OUT   UIO_OUT, R2      ; set TMS=0 while TCK=0
        OUT   UIO_OUT, R3      ; rise 2 (TMS=0): Update-DR -> Run-Test/Idle
        OUT   UIO_OUT, R2      ; fall (parked in Run-Test/Idle: TCK=0, TMS=0, TDI=0)
        HALT
