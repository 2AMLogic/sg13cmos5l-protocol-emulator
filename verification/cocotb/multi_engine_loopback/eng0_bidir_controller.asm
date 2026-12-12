; eng0_bidir_controller.asm -- Multi-Engine Demo B (DR 0027): Engine 0
; concurrent push-pull + open-drain bidirectional controller on uio[1:0].
;
; Pin configuration:
;   Engine 0: PIN_UIO_MASK = 0x03, PIN_UO_MASK = 0x7F
;     uio[0] (0x01): push-pull (UIO_DIR = 0x01) 8N1 UART TX at 40 cycles/bit
;     uio[1] (0x02): DR 0020 glitch-free open-drain (UIO_OD = 0x02, external
;                    pull-up on board), pulled low across start + 8 data bits
;                    and released high during stop/idle.
;     uo_out[6:0]:   verified round-trip counter (1..4, then 0x44 on pass,
;                    0x7F on any mismatch).
;   Engine 1: PIN_UIO_MASK = 0x00, PIN_UO_MASK = 0x80
;     Concurrently samples uio_in[1:0] on the same die, toggles uo_out[7],
;     and returns (decoded_byte ^ 0x5A) over MBOX_DATA (1 -> 0).

        LDI   R0, 0x00
        OUT   UO_OUT, R0

        ; Preload idle-high image BEFORE enabling uio drivers (DR 0012 / 0020)
        LDI   R0, 0x03          ; uio[0]=1 driven high, uio[1]=1 OD released
        OUT   UIO_OUT, R0
        LDI   R0, 0x01
        WCTL  UIO_DIR, R0       ; push-pull on uio[0]
        LDI   R0, 0x02
        WCTL  UIO_OD, R0        ; glitch-free open-drain on uio[1]

        ; Partition pins: Engine 1 gets uo_out[7] (0x80) and uio_mask = 0x00;
        ; Engine 0 keeps uo_out[6:0] (0x7F) and uio_mask = 0x03.
        LDI   R0, 0x90          ; CFG_TARGET_ONLY | target=1
        WCTL  ENG_CTRL, R0
        LDI   R0, 0x80
        WCTL  PIN_UO_MASK, R0
        LDI   R0, 0x00
        WCTL  PIN_UIO_MASK, R0

        LDI   R0, 0x80          ; CFG_TARGET_ONLY | target=0
        WCTL  ENG_CTRL, R0
        LDI   R0, 0x7F
        WCTL  PIN_UO_MASK, R0
        LDI   R0, 0x03
        WCTL  PIN_UIO_MASK, R0

        ; Start Engine 1 alongside Engine 0 (eng_run_mask = 0b0011)
        LDI   R0, 0x03
        WCTL  ENG_CTRL, R0
        WAIT  29                ; allow Engine 1 to arm sync/poll on uio_in[1:0]

        LDI   R0, 0x46          ; word address (70) of `vectors` table below
        WCTL  PM_ADDR, R0

next_frame:
        RCTL  R1, PM_DATA_HI    ; 0x10 for vector entry, 0xF0 for HALT marker
        RCTL  R0, PM_DATA_LO    ; R0 = byte to transmit; PM_ADDR++
        LDI   R2, 0x80
        AND   R1, R2
        BNZ   all_passed

        ; Start bit (40 cycles): uio[0]=0 (push-pull low), uio[1]=0 (OD low)
        LDI   R2, 0x00
        OUT   UIO_OUT, R2       ; s0 of start bit
        LDI   R3, 0x08          ; s1: 8 data bits
        LDI   R1, 0x01          ; s2
        AND   R1, R0            ; s3: bit 0 on uio[0], uio[1] kept low (0)
        SHF   R0, RIGHT         ; s4
        WAIT  34                ; s5: 35 cycles -> s40

tx_bit:
.cyclesec loop_tx_bit
        OUT   UIO_OUT, R1       ; s0   drive data bit on uio[0], OD uio[1]=0
        LDI   R2, 0x01          ; s1
        SUB   R3, R2            ; s2
        BZ    tx_stop           ; s3
        LDI   R1, 0x01          ; s4
        AND   R1, R0            ; s5
        SHF   R0, RIGHT         ; s6
        WAIT  31                ; s7   32 cycles -> s39
        JMP   tx_bit            ; s39  -> s40 (40 cycles/bit exact)
.endcyclesec

tx_stop:
        WAIT  34                ; s4   35 cycles -> s39
        LDI   R2, 0x03          ; s39  stop bit=1 on uio[0], release OD uio[1]=1
        OUT   UIO_OUT, R2       ; s40  exact 40-cycle bit-7 width
        WAIT  39                ; 40 cycles stop bit

wait_reply:
        RCTL  R1, MBOX_STATUS   ; bit 7 = Engine 0 own inbox-valid flag
        LDI   R2, 0x80
        AND   R1, R2
        BZ    wait_reply
        RCTL  R1, MBOX_DATA     ; 1-cycle pop of Engine 1's reply

        ; Read expected reply (byte ^ 0x5A) and progress badge from table
        RCTL  R2, PM_DATA_HI
        RCTL  R0, PM_DATA_LO    ; R0 = expected reply
        XOR   R1, R0
        BNZ   mismatch
        RCTL  R2, PM_DATA_HI
        RCTL  R0, PM_DATA_LO    ; R0 = verified frame count (1..4)
        OUT   UO_OUT, R0
        WAIT  19                ; inter-frame idle gap on uio[1:0]
        JMP   next_frame

all_passed:
        LDI   R0, 0x44          ; bit 6 pass flag | 4 verified frames
        OUT   UO_OUT, R0
        HALT

mismatch:
        LDI   R0, 0x7F          ; error code on uo_out[6:0]
        OUT   UO_OUT, R0
        HALT

; ---- 4-frame vector table (address 56): (tx_byte, tx_byte ^ 0x5A, count)
vectors:
        LDI   R0, 0xA5
        LDI   R0, 0xFF
        LDI   R0, 0x01
        LDI   R0, 0x3C
        LDI   R0, 0x66
        LDI   R0, 0x02
        LDI   R0, 0x96
        LDI   R0, 0xCC
        LDI   R0, 0x03
        LDI   R0, 0x0F
        LDI   R0, 0x55
        LDI   R0, 0x04
        HALT                    ; end marker (0xF000)
