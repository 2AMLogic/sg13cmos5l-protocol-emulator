; i2c_fast.asm -- bit-banged I2C controller, Fast-mode phase budget
; (issue #73, part of #23).
;
; Implements `spec/decision-records/0001-isa.md` section "Per-protocol
; cycle-budget sketch -> I2C (controller, Fast-mode 400 kHz)": SCL period
; 125 cycles at the target 50 MHz core clock. DR 0001's sketch allocates
; low = 65 (the UM10204 Table 10 Fast-mode t_LOW minimum, 1.3 us, with zero
; margin) / high = 60; this program runs low = 80 / high = 55 (issue #1132,
; see "Cycle accounting"), a 135-cycle clock of about 370 kHz. 400 kHz is a
; maximum, not a required rate. t_HIGH's minimum is 30 cycles. Standard-mode
; is the sibling program `i2c_std.asm` -- same instruction stream, larger
; phase literals.
;
; Pin plan: DR 0010's target plan, the standard Tiny Tapeout I2C Pmod
; (upper row), adopted by issue #155:
;   UIO_OUT bit 2 = SCL (controller side of the open-drain line, uio[2])
;   UIO_OUT bit 3 = SDA (controller side, uio[3])
; Open-drain convention: writing 1 RELEASES the line (pull-up wins),
; writing 0 asserts it low. On silicon that convention is DR 0012's
; open-drain pin mode: the setup below writes 0x0C to the UIO_OD control
; register (`WCTL UIO_OD`, SCL|SDA), after which uio_oe[n] = ~uio_out[n]
; on those two pins -- a 0 drives the pad low, a 1 releases it. The OUT of
; 0x0C comes BEFORE the WCTL on purpose: uio_out resets to 0x00, so
; enabling open-drain first would pull both lines low for a cycle. Until
; the WCTL retires both pins are inputs (DR 0012's reset state), i.e.
; released. The bench runs this program on a pad model that resolves
; each line from uio_oe/uio_out, a pull-up and the peripheral, and reads
; it back on uio_in (verification/uio_pads.py, issue #136): the bus it
; grades goes low only where this program's pad is enabled and driving 0.
;
; The 0x08 mask (R1) does double duty: it extracts the current data bit
; (R0's MSB, moved to bit 3 by four `SHF R3, RIGHT`) AND is exactly the
; "SCL low, SDA released" ACK-slot pin value, because SDA sits on bit 3.
; The four shifts are the cost of SDA not being bit 7 (on the earlier
; plan, SDA on uio[7], R0's MSB was already in place); each high phase
; pays for them out of its WAIT, so every phase length is unchanged. The
; 0x04 constant (R2) is the SCL bit OR-ed in for the high phase. With
; R0 = byte and R3 = temp all four
; registers are live; there is no room for a loop counter, so the eight
; data clocks per byte are UNROLLED (the evidence record carries this as
; an ISA finding: DR 0001's blessed constant-trip-count loop needs a
; fifth live value -- byte, mask, SCL constant, temp, counter -- and this
; ISA has four registers).
;
; Transfer shape (one write transfer, address 0x50, one data byte 0x5A):
;   START -> 0xA0 (0x50<<1 | write) -> ACK -> 0x5A -> ACK -> STOP
; The address ACK slot is the one place this program branches on pin data
; (`IN` + `AND` + `BNZ` on the sampled SDA): a NACK from the peripheral
; skips the data byte and goes straight to STOP. That is DR 0001's one
; explicitly-sanctioned data-dependent branch (an I2C ACK wait is a
; protocol handshake, not a timing budget), and the assembler's
; data-dependent-latency lint reports it as a WARNING -- exactly one per
; program, expected, and asserted by the bench. The data byte's ACK slot
; samples the same way but does not branch: the transfer ends after one
; byte either way, so a branch there would be decorative. Both ACK samples
; are taken in the middle of the ninth SCL HIGH phase (issue #258), where
; I2C guarantees SDA is stable; the ACK low phases carry no sample.
;
; Cycle accounting (DR 0001's opcode table: every instruction is 1 cycle
; except WAIT imm8 = imm8 + 1). Each measured window is the span between
; two OUT retirements; because every OUT's new value is visible on the
; pin exactly one cycle after it retires, the +1 visibility delay cancels
; in every window. `.cyclesec` convention in this file: a phase's section
; opens AT the OUT that starts the phase and closes before the OUT that
; ends it, so the section's cycle count IS the phase's measured length:
;
;   data-clock low phase   OUT(fall) + WAIT 77 (=78) + OR        = 80
;   data-clock high phase  OUT(rise) + SHF + WAIT 46 (=47)
;                          + MOV + 4x SHF + AND                  = 55
;   last bit's high phase  OUT(rise) + WAIT 52 (=53) + MOV       = 55
;                            (no SHF/AND: the ACK prep is one MOV)
;   ACK low phase          OUT(fall) + WAIT 77 (=78) + LDI       = 80
;                            (no sample in the low phase, issue #258)
;   address ACK high       OUT(rise) + WAIT 28 (=29) + IN + AND
;                          + WAIT 14 (=15) + BNZ, then either
;                          LDI + MOV + 4x SHF + AND (ACK, falls
;                          through)                               = 55
;                          or LDI + WAIT 5 (=6) at stop_from_addr
;                          (NACK, branch taken)                   = 55
;                            (IN at high offset 30 on both paths)
;   data ACK high          OUT(rise) + WAIT 28 (=29) + IN + AND
;                          + WAIT 21 (=22) + LDI                  = 55
;   START hold             OUT(START) + WAIT 56 (=57) + LDI
;                          + MOV + 4x SHF + AND                  = 65
;                            (UM10204 t_HD;STA minimum: 30 cycles)
;   STOP setup             OUT(SCL rise) + WAIT 57 (=58) + LDI   = 60
;                            (UM10204 t_SU;STO minimum: 30 cycles)
;
; Issue #1132: each 135-cycle clock allocates 80 cycles low and 55 high,
; so f_SCL is at most 370.4 kHz at 20 ns/core cycle. The modeled 0.3 VDD
; low is 1600 ns minus bus fall time. The 0.7 VDD high is 1100 ns minus the
; delay from release to 0.7 VDD. On an RC pull-up that delay is 1.20 RC, or
; 1.42 times the 30-70 % rise time, because the line first needs 0.36 RC to
; reach 0.3 VDD. Both phases meet the Table 11 floors with 300 ns on either
; edge, including the low before STOP. Both ACK samples remain at high
; offset 30.
;
; Every timing-critical delay is an assemble-time literal. Nothing that
; produces protocol timing branches on pin data -- the single BNZ is the
; sanctioned ACK handshake, and its outcome chooses WHAT is transmitted
; next (data byte vs STOP), never how long a phase lasts.

; ---------------------------------------------------------------- setup
        LDI   R1, 0x08        ; bit mask / "SCL low, SDA released" pins
        LDI   R2, 0x04        ; SCL bit, OR-ed in for the high phase
        LDI   R3, 0x0C        ; both lines released: bus idle
        OUT   UIO_OUT, R3
        WCTL  UIO_OD, R3      ; DR 0012: SCL|SDA open-drain (after the OUT)
        WAIT  255             ; > 1 SCL period of guaranteed idle

; --------------------------------------------------------------- START
        LDI   R3, 0x04        ; SCL high, SDA low
.cyclesec i2c_start
        OUT   UIO_OUT, R3     ; START: SDA falls while SCL high
        WAIT  56              ; 57 cycles
        LDI   R0, 0xA0        ; address byte 0x50<<1|W, MSB first
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1          ; R3 = SDA(bit 1 = 1), SCL low
.endcyclesec                   ; t_HD;STA = 65 cycles
; ---------------------------------------------- address byte 0xA0, MSB first
.cyclesec i2c_abit1_low
        OUT   UIO_OUT, R3     ; SCL falls; SDA rises (bit 1 = 1) in low
        WAIT  77              ; 78 cycles
        OR    R3, R2          ; raise SCL, SDA unchanged
.endcyclesec                   ; t_LOW = 80
.cyclesec i2c_abit1_high
        OUT   UIO_OUT, R3     ; SCL rises: bit 1 sampled on the line
        SHF   R0, LEFT        ; bit 2 into position
        WAIT  46              ; 47 cycles
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1          ; R3 = SDA(bit 2), SCL low
.endcyclesec                   ; t_HIGH = 55
.cyclesec i2c_abit2_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_abit2_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_abit3_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_abit3_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_abit4_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_abit4_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_abit5_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_abit5_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_abit6_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_abit6_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_abit7_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_abit7_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_abit8_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_abit8_high
        OUT   UIO_OUT, R3     ; last address clock rises
        WAIT  52              ; 53 cycles (the ACK prep is one MOV)
        MOV   R3, R1          ; 0x08: SDA released for the ACK slot
.endcyclesec                   ; t_HIGH = 55
; ------------------------------------- address ACK slot (the branch point)
; Issue #258: the ACK bit is sampled INSIDE the ninth SCL high, never in
; its low phase. The peripheral may put its ACK on SDA anywhere in the low
; phase (UM10204 only asks for t_SU;DAT before the rise), so a sample
; taken in the low phase can read a legal but late ACK as a NACK. Until
; #258 the IN sat 22 cycles into this low phase.
.cyclesec i2c_ack1_low
        OUT   UIO_OUT, R3     ; SCL falls; SDA released for the peripheral
        WAIT  77              ; 78 cycles, no sample: the peripheral may
                               ; answer anywhere in this low phase
        LDI   R3, 0x0C        ; SCL high, SDA released
.endcyclesec                   ; t_LOW = 80
.cyclesec i2c_ack1_high
        OUT   UIO_OUT, R3     ; SCL rises: ACK/NACK must now hold on SDA
                               ; for the whole high phase
        WAIT  28              ; 29 cycles
        IN    R3, UIO_IN      ; sample the bus at high offset 30: 30
                               ; cycles after the rise, 25 before the
                               ; fall (taints R3; the rise pins in R3 are
                               ; already on the pads)
        AND   R3, R1          ; isolate SDA (bit 3); sets Z. Nothing from
                               ; here to the BNZ writes the flags (WAIT
                               ; does not)
        WAIT  14              ; 15 cycles: the BNZ is at offset 47,
                               ; then either path takes seven cycles
        BNZ   stop_from_addr  ; SDA read 1 = NACK -> STOP. The one
                               ; sanctioned data-dependent branch; the
                               ; assembler warns about exactly this line
        LDI   R0, 0x5A        ; the data byte (ACK path)
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1          ; R3 = SDA(bit 1 = 0), SCL low
.endcyclesec                   ; t_HIGH = 55
; ------------------------------------------------ data byte 0x5A, MSB first
.cyclesec i2c_dbit1_low
        OUT   UIO_OUT, R3     ; SCL falls; SDA falls (bit 1 = 0) in low
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_dbit1_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_dbit2_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_dbit2_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_dbit3_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_dbit3_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_dbit4_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_dbit4_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_dbit5_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_dbit5_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_dbit6_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_dbit6_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_dbit7_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_dbit7_high
        OUT   UIO_OUT, R3
        SHF   R0, LEFT
        WAIT  46
        MOV   R3, R0
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT       ; R0's MSB -> SDA (bit 3)
        AND   R3, R1
.endcyclesec
.cyclesec i2c_dbit8_low
        OUT   UIO_OUT, R3
        WAIT  77
        OR    R3, R2
.endcyclesec
.cyclesec i2c_dbit8_high
        OUT   UIO_OUT, R3     ; last data clock rises
        WAIT  52              ; 53 cycles
        MOV   R3, R1          ; 0x08: SDA released for the ACK slot
.endcyclesec                   ; t_HIGH = 55
; ------------------------------- data ACK slot (sampled, not branched on:
; ------------------------------- the transfer ends after one byte either
; ------------------------------- way -- the branch lives on the address
; ------------------------------- ACK, where its outcome changes the rest)
.cyclesec i2c_ack2_low
        OUT   UIO_OUT, R3     ; SCL falls; SDA released for the peripheral
        WAIT  77              ; 78 cycles, no sample (as i2c_ack1_low)
        LDI   R3, 0x0C        ; SCL high, SDA released
.endcyclesec                   ; t_LOW = 80
.cyclesec i2c_ack2_high
        OUT   UIO_OUT, R3     ; SCL rises
        WAIT  28              ; 29 cycles
        IN    R3, UIO_IN      ; sample at high offset 30, as the address ACK
        AND   R3, R1          ; isolate SDA; sets Z (no branch reads it: the
                               ; Z flag holds this reading to HALT)
        WAIT  21              ; 22 cycles
        LDI   R3, 0x08        ; SDA released, SCL still high
.endcyclesec                   ; t_HIGH = 55
; ------------------------------------------------- STOP from the data ACK
.cyclesec i2c_stop_data_low
        OUT   UIO_OUT, R3     ; SCL falls; SDA still released
        LDI   R3, 0x00        ; SDA low during the low period
        OUT   UIO_OUT, R3     ; SDA falls (while SCL low)
        WAIT  75              ; 76 cycles: pads this low period
        LDI   R3, 0x04        ; SCL high, SDA low
.endcyclesec                   ; 80: the full pre-STOP low period, SCL
                               ; fall to (exclusive) the SCL rise
.cyclesec i2c_stop_data
        OUT   UIO_OUT, R3     ; SCL rises: STOP setup begins
        WAIT  57              ; 58 cycles
        LDI   R3, 0x0C        ; SDA released
.endcyclesec                   ; t_SU;STO = 60
        OUT   UIO_OUT, R3     ; SDA rises while SCL high: STOP
        WAIT  255             ; hold the bus idle
        HALT
; ------------------------------------- STOP from a NACKed address (jumped
; ---------- to from i2c_ack1_high's BNZ: same sequence, own copy, so the
; ---------- taken-branch path needs no extra JMP whose cycle would then
; ---------- have to be subtracted from a phase budget. LDI + WAIT 5 land
; ---------- the SCL fall exactly 55 cycles after the ACK clock's rise.)
stop_from_addr:
        LDI   R3, 0x08        ; SDA released, SCL still high
        WAIT  5               ; 6 cycles (the 4 the ACK path spends on SHFs)
.cyclesec i2c_stop_addr_low
        OUT   UIO_OUT, R3     ; SCL falls (at ACK-rise + 55 exactly)
        LDI   R3, 0x00        ; SDA low during the low period
        OUT   UIO_OUT, R3
        WAIT  75
        LDI   R3, 0x04
.endcyclesec                   ; 80 (same shape as i2c_stop_data_low)
.cyclesec i2c_stop_addr
        OUT   UIO_OUT, R3     ; SCL rises: STOP setup begins
        WAIT  57
        LDI   R3, 0x0C
.endcyclesec                   ; t_SU;STO = 60
        OUT   UIO_OUT, R3     ; SDA rises while SCL high: STOP
        WAIT  255
        HALT
