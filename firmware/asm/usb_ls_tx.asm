; usb_ls_tx.asm -- Low-Speed USB 1.1 transmitter on the frozen ISA
; (DR 0015 P1 CRC/LFSR + P2 NRZI/bit-stuffing end-to-end; DR 0017 frozen ISA).
;
; Pins (DR 0010 `usb_ls_tx` phase, dedicated push-pull outputs on `uo_out`):
;   uo_out[0] = USB_DP (D+)
;   uo_out[1] = USB_DM (D-)
;   uo_out[7:2] = 0, every uio[7:0] left as input (UIO_DIR = UIO_OD = 0x00).
;
; Low-Speed USB 1.1 section 7.1.7.1 differential polarity:
;   Idle / J : D- = 1, D+ = 0  -> uo_out = 0x02
;   K        : D- = 0, D+ = 1  -> uo_out = 0x01
;   SE0 (EOP): D- = 0, D+ = 0  -> uo_out = 0x00
;   SE1      : D- = 1, D+ = 1  -> never driven (illegal)
;
; In `rtl/protocol_core.v`, `RCTL Rd, LINE_OUT` returns `{6'b0, ~line_lvl, line_lvl}`.
; Loading `LINE_CFG = 0x65` sets:
;   [1:0] = 01  NRZI zero-toggles (transition on 0, hold on 1)
;   [3:2] = 01  stuff a 0 bit after N consecutive 1s
;   [6:4] = 6   N = 6 (USB 1.1 section 7.1.9)
;   [7]   = 0   initial line_lvl = 0 -> LINE_OUT = 0x02 = {D-=1, D+=0} = Low-Speed J
; Thus `RCTL R1, LINE_OUT` followed by `OUT UO_OUT, R1` drives {USB_DM, USB_DP}
; directly with zero bit-swapping overhead.
;
; Timing: deterministic 33 core cycles/bit on EVERY path:
;   - normal unstuffed bit,
;   - byte / field boundary reload (including RCTL PM_DATA_HI/LO and CRC_NEXT),
;   - P2 hardware bit-stuffing slot (`LINE_STUF == 1`, data bit not consumed),
;   - trailing stuff bit after the final CRC bit when the CRC ends in six 1s,
;   - EOP = 2 bit times (66 cycles) of SE0 followed by >= 1 bit time of driven J.
; At target-spec row 4's nominal 50 MHz clock (20 ns/cycle, unconfirmed on klt STA),
; 33 cycles/bit is 660 ns/bit = 1.51515 Mbit/s (+1.0101% vs 1.50000 Mbit/s, inside
; USB 1.1 section 7.1.11's +-1.50% Low-Speed transmit data-rate tolerance).
;
; Transaction transmitted from the host-replaceable program-memory table at `packet_table`:
;   1. Initial Low-Speed idle J (5 bit times = 165 cycles).
;   2. Packet 1 -- SETUP token (SYNC 0x80, PID 0x2D, ADDR 0x3F = 63, ENDP 0x0):
;      live CRC-5/USB (poly 0x05 -> reflected 0x14, seed 0x1F, xorout 0x1F -> 0x0E)
;      computed on-die by P1 over the 11 unstuffed ADDR/ENDP bits; P2 NRZI-encodes
;      and inserts 1 live stuffed 0 bit after six consecutive 1s; Low-Speed EOP
;      (66 cycles SE0 + J) and inter-packet idle J (5 bit times = 165 cycles).
;   3. Packet 2 -- DATA0 packet (SYNC 0x80, PID 0xC3, 8-byte standard USB Setup
;      GET_DESCRIPTOR(Device, index=0xFF, wLength=18) payload `80 06 FF 01 00 00 12 00`):
;      live CRC-16/USB (poly 0x8005 -> reflected 0xA001, seed 0xFFFF, xorout 0xFFFF
;      -> 0xFBF4, wire bytes F4 FB) computed on-die by P1 over the 64 unstuffed
;      payload bits; P2 NRZI-encodes and inserts 2 live stuffed 0 bits (one inside
;      payload byte 0xFF and one inside the CRC-16 trailer); Low-Speed EOP
;      (66 cycles SE0 + idle J) and HALT.

; ---------------------------------------------------------------------------
; Prologue: drive Low-Speed idle J (uo_out = 0x02), configure P1 (CRC-5) & P2
; ---------------------------------------------------------------------------
setup:
        LDI   R1, 0x02          ; Low-Speed idle J: D- = 1 (bit 1), D+ = 0 (bit 0)
        OUT   UO_OUT, R1        ; drive idle J before configuring primitives
        LDI   R3, 0x64          ; P1 CRC-5/USB: width-1 = 4, reflected, xorout-inv
        WCTL  CRC_CFG, R3
        LDI   R0, 0x14          ; reflected 5-bit poly 0x05 -> 0b10100 = 0x14
        WCTL  CRC_POLY, R0
        WCTL  CRC_CFG, R3       ; rewind byte pointer to 0
        LDI   R0, 0x1F          ; seed = 0x1F
        WCTL  CRC_STATE, R0
        LDI   R0, 0x65          ; P2: NRZI toggle-on-0, stuff-0-after-6-ones, lvl=0 (J)
        WCTL  LINE_CFG, R0
        LDI   R0, 229           ; packet_table base address in program memory (0xE5)
        WCTL  PM_ADDR, R0
        RCTL  R3, PM_DATA_HI    ; 2 cycles: marker byte (0x10)
        RCTL  R0, PM_DATA_LO    ; 1 cycle: R0 = 0x80 (Token SYNC), PM_ADDR++
        LDI   R2, 8             ; 8 bits in SYNC
        WAIT  146               ; 147 cycles -> 15 + 147 + 3 = 165 cycles (5 bit times) idle J

; ---------------------------------------------------------------------------
; Packet 1, phase A: Token SYNC + PID (no CRC_BIT), 33 cycles/bit
; ---------------------------------------------------------------------------
.cyclesec usb_tok_hdr_stuf
tok_hdr_loop:
        WCTL  LINE_PUT, R0      ; s0  (1) present data bit to P2
        RCTL  R1, LINE_OUT      ; s1  (1) R1 = {D-, D+}
        OUT   UO_OUT, R1        ; s2  (1) drive differential bus on cycle 2 of slot
        RCTL  R3, LINE_STUF     ; s3  (1) 1 if P2 emitted a stuffed 0
        AND   R3, R3            ; s4  (1) Z = 1 when data bit was consumed
        BZ    tok_hdr_consume   ; s5  (1) -> 6 cycles
        WAIT  25                ; s6..s31 (26 cycles)
        JMP   tok_hdr_loop      ; s32 (1) -> 6 + 26 + 1 = 33 cycles
.endcyclesec

.cyclesec usb_tok_hdr_bit
tok_hdr_consume:
        SHF   R0, RIGHT         ; s6  (1) next LSB into bit 0
        LDI   R3, 1             ; s7  (1)
        SUB   R2, R3            ; s8  (1) Z = 1 on 8th bit of byte
        BZ    tok_hdr_byteend   ; s9  (1) -> 10 cycles
        WAIT  21                ; s10..s31 (22 cycles)
        JMP   tok_hdr_loop      ; s32 (1) -> 10 + 22 + 1 = 33 cycles
.endcyclesec

tok_hdr_byteend:
        RCTL  R3, PM_DATA_HI    ; s10..s11 (2) next table entry high byte
        RCTL  R0, PM_DATA_LO    ; s12 (1) next byte (PID), PM_ADDR++
        AND   R3, R3            ; s13 (1) Z = 1 on NOP end-of-header sentinel
        BZ    tok_hdr_done      ; s14 (1) -> 15 cycles
        LDI   R2, 8             ; s15 (1) 8 bits in PID
        WAIT  15                ; s16..s31 (16 cycles)
        JMP   tok_hdr_loop      ; s32 (1) -> 15 + 1 + 16 + 1 = 33 cycles

tok_hdr_done:
        RCTL  R3, PM_DATA_HI    ; s15..s16 (2) read Token {ENDP[0], ADDR[6:0]} entry
        RCTL  R0, PM_DATA_LO    ; s17 (1) R0 = {ENDP[0], ADDR[6:0]}, PM_ADDR++
        LDI   R2, 8             ; s18 (1) first 8 of the 11 ADDR/ENDP bits
        WAIT  12                ; s19..s31 (13 cycles)
        JMP   tok_data_loop     ; s32 (1) -> 15 + 4 + 13 + 1 = 33 cycles

; ---------------------------------------------------------------------------
; Packet 1, phase B: Token 11-bit ADDR + ENDP (8 + 3 bits, live P1 CRC_BIT)
; ---------------------------------------------------------------------------
.cyclesec usb_tok_data_stuf
tok_data_loop:
        WCTL  LINE_PUT, R0      ; s0  (1)
        RCTL  R1, LINE_OUT      ; s1  (1)
        OUT   UO_OUT, R1        ; s2  (1)
        RCTL  R3, LINE_STUF     ; s3  (1)
        AND   R3, R3            ; s4  (1)
        BZ    tok_data_consume  ; s5  (1) -> 6 cycles (CRC_BIT skipped on stuff slot!)
        WAIT  25                ; s6..s31 (26 cycles)
        JMP   tok_data_loop     ; s32 (1) -> 33 cycles
.endcyclesec

.cyclesec usb_tok_data_bit
tok_data_consume:
        WCTL  CRC_BIT, R0       ; s6  (1) fold unstuffed bit into P1 CRC-5
        SHF   R0, RIGHT         ; s7  (1)
        LDI   R3, 1             ; s8  (1)
        SUB   R2, R3            ; s9  (1)
        BZ    tok_data_end      ; s10 (1) -> 11 cycles
        WAIT  20                ; s11..s31 (21 cycles)
        JMP   tok_data_loop     ; s32 (1) -> 11 + 21 + 1 = 33 cycles
.endcyclesec

tok_data_end:
        RCTL  R3, PM_DATA_HI    ; s11..s12 (2) ENDP[3:1] entry or NOP sentinel
        RCTL  R0, PM_DATA_LO    ; s13 (1) R0 = ENDP[3:1], PM_ADDR++
        AND   R3, R3            ; s14 (1) Z = 1 after the 3-bit ENDP[3:1] pass
        BZ    tok_to_crc5       ; s15 (1) -> 16 cycles
        LDI   R2, 3             ; s16 (1) remaining 3 bits of ENDP[3:1]
        WAIT  14                ; s17..s31 (15 cycles)
        JMP   tok_data_loop     ; s32 (1) -> 16 + 1 + 15 + 1 = 33 cycles

tok_to_crc5:
        LDI   R3, 0x64          ; s16 (1) rewind P1 byte pointer to 0
        WCTL  CRC_CFG, R3       ; s17 (1)
        RCTL  R0, CRC_NEXT      ; s18 (1) R0[4:0] = inverted reflected CRC-5/USB
        LDI   R2, 5             ; s19 (1) 5 bits in CRC-5
        WAIT  11                ; s20..s31 (12 cycles)
        JMP   tok_crc_loop      ; s32 (1) -> 16 + 4 + 12 + 1 = 33 cycles

; ---------------------------------------------------------------------------
; Packet 1, phase C: Token 5-bit CRC-5 + trailing-stuff check + Low-Speed EOP
; ---------------------------------------------------------------------------
tok_crc_loop:
        WCTL  LINE_PUT, R0      ; s0  (1)
        RCTL  R1, LINE_OUT      ; s1  (1)
        OUT   UO_OUT, R1        ; s2  (1)
        RCTL  R3, LINE_STUF     ; s3  (1)
        AND   R3, R3            ; s4  (1)
        BZ    tok_crc_consume   ; s5  (1) -> 6 cycles
        WAIT  25                ; s6..s31 (26 cycles)
        JMP   tok_crc_loop      ; s32 (1) -> 33 cycles

tok_crc_consume:
        SHF   R0, RIGHT         ; s6  (1)
        LDI   R3, 1             ; s7  (1)
        SUB   R2, R3            ; s8  (1)
        BZ    tok_crc_done      ; s9  (1) -> 10 cycles
        WAIT  21                ; s10..s31 (22 cycles)
        JMP   tok_crc_loop      ; s32 (1) -> 33 cycles

tok_crc_done:
        WCTL  LINE_PUT, R0      ; s10 (1) probe P2 in case CRC ended with six 1s
        RCTL  R3, LINE_STUF     ; s11 (1)
        AND   R3, R3            ; s12 (1)
        BZ    tok_eop_no_trail  ; s13 (1) -> 14 cycles
        RCTL  R1, LINE_OUT      ; s14 (1) trailing stuffed-0 image
        WAIT  19                ; s15..s34 (20 cycles)
        OUT   UO_OUT, R1        ; s35 (= s2 + 33) drive trailing stuffed 0
        XOR   R1, R1            ; +1  SE0 = 0x00
        WAIT  29                ; +30 (31 cycles)
        JMP   tok_eop_se0       ; +1  -> lands on tok_eop_se0 OUT at +33

tok_eop_no_trail:
        XOR   R1, R1            ; s14 (1) SE0 = 0x00
        WAIT  19                ; s15..s34 (20 cycles)
tok_eop_se0:
        OUT   UO_OUT, R1        ; s35 (= s2 + 33) EOP SE0 begins (66 cycles = 2 bit times)
        WAIT  63                ; 64 cycles
        LDI   R1, 0x02          ; 1 cycle: Low-Speed J (D- = 1, D+ = 0)
        OUT   UO_OUT, R1        ; cycle 66: EOP J begins, followed by inter-packet idle J

; ---------------------------------------------------------------------------
; Inter-packet idle J (5 bit times = 165 cycles): configure P1 (CRC-16) & P2
; ---------------------------------------------------------------------------
        LDI   R3, 0x6F          ; P1 CRC-16/USB: width-1 = 15, reflected, xorout-inv
        WCTL  CRC_CFG, R3
        LDI   R0, 0x01          ; reflected 16-bit poly 0x8005 -> 0xA001, low byte
        WCTL  CRC_POLY, R0
        LDI   R0, 0xA0          ; high byte
        WCTL  CRC_POLY, R0
        WCTL  CRC_CFG, R3       ; rewind byte pointer to 0
        LDI   R0, 0xFF          ; seed = 0xFFFF
        WCTL  CRC_STATE, R0
        WCTL  CRC_STATE, R0
        LDI   R0, 0x65          ; P2: reset run count, NRZI toggle-on-0, stuff-6, lvl=0 (J)
        WCTL  LINE_CFG, R0
        RCTL  R3, PM_DATA_HI    ; 2 cycles: read DATA0 SYNC entry
        RCTL  R0, PM_DATA_LO    ; 1 cycle: R0 = 0x80 (DATA0 SYNC), PM_ADDR++
        LDI   R2, 8             ; 8 bits in SYNC
        WAIT  145               ; 146 cycles -> 16 + 146 + 3 = 165 cycles (5 bit times) idle J

; ---------------------------------------------------------------------------
; Packet 2, phase A: DATA0 SYNC + PID (no CRC_BIT), 33 cycles/bit
; ---------------------------------------------------------------------------
data_hdr_loop:
        WCTL  LINE_PUT, R0      ; s0  (1)
        RCTL  R1, LINE_OUT      ; s1  (1)
        OUT   UO_OUT, R1        ; s2  (1)
        RCTL  R3, LINE_STUF     ; s3  (1)
        AND   R3, R3            ; s4  (1)
        BZ    data_hdr_consume  ; s5  (1) -> 6 cycles
        WAIT  25                ; s6..s31 (26 cycles)
        JMP   data_hdr_loop     ; s32 (1) -> 33 cycles

data_hdr_consume:
        SHF   R0, RIGHT         ; s6  (1)
        LDI   R3, 1             ; s7  (1)
        SUB   R2, R3            ; s8  (1)
        BZ    data_hdr_byteend  ; s9  (1) -> 10 cycles
        WAIT  21                ; s10..s31 (22 cycles)
        JMP   data_hdr_loop     ; s32 (1) -> 33 cycles

data_hdr_byteend:
        RCTL  R3, PM_DATA_HI    ; s10..s11 (2)
        RCTL  R0, PM_DATA_LO    ; s12 (1) PID, PM_ADDR++
        AND   R3, R3            ; s13 (1) Z = 1 on NOP end-of-header sentinel
        BZ    data_hdr_done     ; s14 (1) -> 15 cycles
        LDI   R2, 8             ; s15 (1)
        WAIT  15                ; s16..s31 (16 cycles)
        JMP   data_hdr_loop     ; s32 (1) -> 33 cycles

data_hdr_done:
        RCTL  R3, PM_DATA_HI    ; s15..s16 (2) first payload byte or NOP (0-byte ZLP)
        RCTL  R0, PM_DATA_LO    ; s17 (1) R0 = payload[0], PM_ADDR++
        AND   R3, R3            ; s18 (1) Z = 1 if payload is empty (ZLP)
        BZ    data_zlp_crc16    ; s19 (1) -> 20 cycles
        LDI   R2, 8             ; s20 (1)
        WAIT  10                ; s21..s31 (11 cycles)
        JMP   data_pay_loop     ; s32 (1) -> 20 + 1 + 11 + 1 = 33 cycles

data_zlp_crc16:
        LDI   R3, 0x6F          ; s20 (1) rewind P1 byte pointer to 0
        WCTL  CRC_CFG, R3       ; s21 (1)
        RCTL  R0, CRC_NEXT      ; s22 (1) CRC-16 low byte (0x00 for ZLP)
        LDI   R2, 8             ; s23 (1)
        WAIT  7                 ; s24..s31 (8 cycles)
        JMP   crc16_lo_loop     ; s32 (1) -> 20 + 4 + 8 + 1 = 33 cycles

; ---------------------------------------------------------------------------
; Packet 2, phase B: DATA0 payload bytes (live P1 CRC_BIT on unstuffed bits)
; ---------------------------------------------------------------------------
.cyclesec usb_data_pay_stuf
data_pay_loop:
        WCTL  LINE_PUT, R0      ; s0  (1)
        RCTL  R1, LINE_OUT      ; s1  (1)
        OUT   UO_OUT, R1        ; s2  (1)
        RCTL  R3, LINE_STUF     ; s3  (1)
        AND   R3, R3            ; s4  (1)
        BZ    data_pay_consume  ; s5  (1) -> 6 cycles (CRC_BIT skipped on stuff slot!)
        WAIT  25                ; s6..s31 (26 cycles)
        JMP   data_pay_loop     ; s32 (1) -> 33 cycles
.endcyclesec

.cyclesec usb_data_pay_bit
data_pay_consume:
        WCTL  CRC_BIT, R0       ; s6  (1) fold unstuffed payload bit into P1 CRC-16
        SHF   R0, RIGHT         ; s7  (1)
        LDI   R3, 1             ; s8  (1)
        SUB   R2, R3            ; s9  (1)
        BZ    data_pay_byteend  ; s10 (1) -> 11 cycles
        WAIT  20                ; s11..s31 (21 cycles)
        JMP   data_pay_loop     ; s32 (1) -> 11 + 21 + 1 = 33 cycles
.endcyclesec

.cyclesec usb_data_pay_reload
data_pay_byteend:
        RCTL  R3, PM_DATA_HI    ; s11..s12 (2) next payload entry or NOP sentinel
        RCTL  R0, PM_DATA_LO    ; s13 (1) R0 = next payload byte, PM_ADDR++
        AND   R3, R3            ; s14 (1) Z = 1 on NOP end-of-payload sentinel
        BZ    data_to_crc16     ; s15 (1) -> 16 cycles
        LDI   R2, 8             ; s16 (1)
        WAIT  14                ; s17..s31 (15 cycles)
        JMP   data_pay_loop     ; s32 (1) -> 16 + 1 + 15 + 1 = 33 cycles
.endcyclesec

data_to_crc16:
        LDI   R3, 0x6F          ; s16 (1) rewind P1 byte pointer to 0
        WCTL  CRC_CFG, R3       ; s17 (1)
        RCTL  R0, CRC_NEXT      ; s18 (1) CRC-16 low byte, ptr -> 1
        LDI   R2, 8             ; s19 (1) 8 bits in CRC-16 low byte
        WAIT  11                ; s20..s31 (12 cycles)
        JMP   crc16_lo_loop     ; s32 (1) -> 16 + 4 + 12 + 1 = 33 cycles

; ---------------------------------------------------------------------------
; Packet 2, phase C: DATA0 16-bit CRC-16/USB (CRC_NEXT x 2) + EOP + HALT
; ---------------------------------------------------------------------------
crc16_lo_loop:
        WCTL  LINE_PUT, R0      ; s0  (1)
        RCTL  R1, LINE_OUT      ; s1  (1)
        OUT   UO_OUT, R1        ; s2  (1)
        RCTL  R3, LINE_STUF     ; s3  (1)
        AND   R3, R3            ; s4  (1)
        BZ    crc16_lo_consume  ; s5  (1) -> 6 cycles
        WAIT  25                ; s6..s31 (26 cycles)
        JMP   crc16_lo_loop     ; s32 (1) -> 33 cycles

crc16_lo_consume:
        SHF   R0, RIGHT         ; s6  (1)
        LDI   R3, 1             ; s7  (1)
        SUB   R2, R3            ; s8  (1)
        BZ    crc16_lo_end      ; s9  (1) -> 10 cycles
        WAIT  21                ; s10..s31 (22 cycles)
        JMP   crc16_lo_loop     ; s32 (1) -> 33 cycles

crc16_lo_end:
        RCTL  R0, CRC_NEXT      ; s10 (1) CRC-16 high byte (ptr == 1 -> 2)
        LDI   R2, 8             ; s11 (1) 8 bits in CRC-16 high byte
        WAIT  19                ; s12..s31 (20 cycles)
        JMP   crc16_hi_loop     ; s32 (1) -> 10 + 2 + 20 + 1 = 33 cycles

crc16_hi_loop:
        WCTL  LINE_PUT, R0      ; s0  (1)
        RCTL  R1, LINE_OUT      ; s1  (1)
        OUT   UO_OUT, R1        ; s2  (1)
        RCTL  R3, LINE_STUF     ; s3  (1)
        AND   R3, R3            ; s4  (1)
        BZ    crc16_hi_consume  ; s5  (1) -> 6 cycles
        WAIT  25                ; s6..s31 (26 cycles)
        JMP   crc16_hi_loop     ; s32 (1) -> 33 cycles

crc16_hi_consume:
        SHF   R0, RIGHT         ; s6  (1)
        LDI   R3, 1             ; s7  (1)
        SUB   R2, R3            ; s8  (1)
        BZ    crc16_hi_done     ; s9  (1) -> 10 cycles
        WAIT  21                ; s10..s31 (22 cycles)
        JMP   crc16_hi_loop     ; s32 (1) -> 33 cycles

crc16_hi_done:
        WCTL  LINE_PUT, R0      ; s10 (1) probe P2 in case CRC-16 ended with six 1s
        RCTL  R3, LINE_STUF     ; s11 (1)
        AND   R3, R3            ; s12 (1)
        BZ    data_eop_no_trail ; s13 (1) -> 14 cycles
        RCTL  R1, LINE_OUT      ; s14 (1) trailing stuffed-0 image
        WAIT  19                ; s15..s34 (20 cycles)
        OUT   UO_OUT, R1        ; s35 (= s2 + 33) drive trailing stuffed 0
        XOR   R1, R1            ; +1  SE0 = 0x00
        WAIT  29                ; +30 (31 cycles)
        JMP   data_eop_se0      ; +1  -> lands on data_eop_se0 OUT at +33

data_eop_no_trail:
        XOR   R1, R1            ; s14 (1) SE0 = 0x00
        WAIT  19                ; s15..s34 (20 cycles)
data_eop_se0:
        OUT   UO_OUT, R1        ; s35 (= s2 + 33) EOP SE0 begins (66 cycles = 2 bit times)
        WAIT  63                ; 64 cycles
        LDI   R1, 0x02          ; 1 cycle: Low-Speed J (D- = 1, D+ = 0)
        OUT   UO_OUT, R1        ; cycle 66: EOP J begins and holds idle J
        WAIT  98                ; hold >= 3 bit times (99 cycles) of J before HALT
        HALT                    ; hold Low-Speed idle J indefinitely

; ---------------------------------------------------------------------------
; Host-replaceable transaction table (one byte per `LDI R0, imm8` = 0x10bb,
; `NOP` = 0x0000 as field/section delimiter, never executed as code).
; ---------------------------------------------------------------------------
packet_table:
        LDI   R0, 0x80          ; Token SYNC (00000001b LSB-first -> KJKJKJKK)
        LDI   R0, 0x2D          ; Token PID: SETUP (0xD, ~0xD = 0x2 -> 0x2D)
        NOP                     ; end of Token header
        LDI   R0, 0x3F          ; Token {ENDP[0]=0, ADDR[6:0]=0x3F} (8 bits; 6 ones -> stuff!)
        LDI   R0, 0x00          ; Token ENDP[3:1] = 0x0 (3 bits)
        NOP                     ; end of Token 11-bit payload -> P1 CRC-5/USB (0x0E)
        LDI   R0, 0x80          ; DATA0 SYNC
        LDI   R0, 0xC3          ; DATA0 PID (0x3, ~0x3 = 0xC -> 0xC3)
        NOP                     ; end of DATA0 header
        LDI   R0, 0x80          ; Setup[0] bmRequestType = 0x80 (Device-to-Host, Standard, Device)
        LDI   R0, 0x06          ; Setup[1] bRequest      = 0x06 (GET_DESCRIPTOR)
        LDI   R0, 0xFF          ; Setup[2] wValueL       = 0xFF (descriptor index; 8 ones -> stuff!)
        LDI   R0, 0x01          ; Setup[3] wValueH       = 0x01 (DEVICE descriptor type)
        LDI   R0, 0x00          ; Setup[4] wIndexL       = 0x00
        LDI   R0, 0x00          ; Setup[5] wIndexH       = 0x00
        LDI   R0, 0x12          ; Setup[6] wLengthL      = 0x12 (18-byte device descriptor)
        LDI   R0, 0x00          ; Setup[7] wLengthH      = 0x00
        NOP                     ; end of DATA0 payload -> P1 CRC-16/USB (0xFBF4, wire F4 FB)
