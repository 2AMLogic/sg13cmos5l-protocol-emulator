; Single-control-gear DALI responder, short address 0 (issue #895).
; Power-on actual level is 0xFE (IEC 62386-102 factory default, != 0x54).
; Accepts Direct Arc Power Control to short address 0 (0x00LL; 0xFF = MASK,
; ignored) and answers QUERY ACTUAL LEVEL (0x01A0) within 7..22 Te.
; Click interface is non-inverting: TX = uio[0] (0 sinks bus, 1 releases),
; RX = uio[1]. Both bus lines stay on uio so stopping releases uio_oe = 0x00.
; R1 = 1 throughout. Private SRAM scratch: PM[253]=byte_idx, PM[254]=addr,
; PM[255]=actual_level. Loops forever (0 HALT).
        LDI   R1, 1
        OUT   UIO_OUT, R1
        LDI   R3, 0
        WCTL  UIO_OD, R3
        WCTL  UIO_DIR, R1
        LDI   R0, 255
        WCTL  PM_ADDR, R0
        WCTL  PM_DATA_HI, R3
        LDI   R0, 0xFE
        WCTL  PM_DATA_LO, R0
        OUT   UO_OUT, R0
; Arm on one high sample so a simultaneously booted dali_master is heard.
; Assumes 16-bit forward traffic (a longer frame can have a valid suffix).
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        BZ    recover

wait_start:
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        BNZ   wait_start

start_low:
        LDI   R0, 253
        WCTL  PM_ADDR, R0
        LDI   R0, 0
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        WCTL  PM_ADDR, R1      ; leading one shifts into bit 7 after 8 bits
; wait_start polls every 4 cycles. Last rejecting sample at +18,936
; from detected fall (18,936..18,939 from the wire), before Te_min.
        LDI   R2, 75
        WAIT  179
low_guard:
        WAIT  243
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        BNZ   recover
        SUB   R2, R1
        BNZ   low_guard
        RCTL  R3, PM_ADDR      ; nonzero on start bit, zero on final zero bit
        LDI   R2, 237
        OR    R3, R3
        BZ    rise_poll
        LDI   R2, 234
rise_poll:
        WAIT  11               ; poll every 18 cycles up to Te_max
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        BNZ   rose
        SUB   R2, R1
        BNZ   rise_poll
        JMP   recover
rose:   RCTL  R3, PM_ADDR
        OR    R3, R3
        BZ    stop_high
        LDI   R0, 1            ; start mid-bit rose: RX is high

; R0 bit 0 holds the level after the last edge; bit 1 marks a boundary edge.
; Allow for edge polling (24 or 34 cycles) and the extra instructions
; at a byte boundary. Reject short runs during the 74 x 255 guard,
; then poll for a one-Te edge, guard again and poll for a two-Te edge.
rx_run: LDI   R2, 74
short_guard:
        WAIT  246
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        XOR   R3, R0
        AND   R3, R1
        BNZ   recover
        SUB   R2, R1
        BNZ   short_guard
        LDI   R2, 179
short_window:
        WAIT  15
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        XOR   R3, R0
        AND   R3, R1
        BNZ   short_edge
        SUB   R2, R1
        BNZ   short_window

        LDI   R3, 2
        AND   R3, R0
        BNZ   recover
        LDI   R2, 57
long_guard:
        WAIT  249
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        XOR   R3, R0
        BNZ   recover
        SUB   R2, R1
        BNZ   long_guard
        LDI   R2, 250
long_window:
        WAIT  26
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        XOR   R3, R0
        BNZ   mid_edge
        SUB   R2, R1
        BNZ   long_window
        JMP   recover

short_edge:
        LDI   R3, 2
        AND   R3, R0
        BNZ   mid_edge
        LDI   R3, 3
        XOR   R0, R3
        JMP   rx_run

mid_edge:
        XOR   R0, R1
        AND   R0, R1
        RCTL  R3, PM_ADDR
        LDI   R2, 0x80
        AND   R2, R3
        SHF   R3, LEFT
        OR    R3, R0
        WCTL  PM_ADDR, R3
        OR    R2, R2
        BZ    rx_run
        MOV   R0, R3           ; completed byte
        LDI   R2, 253
        WCTL  PM_ADDR, R2
        RCTL  R3, PM_DATA_HI
        RCTL  R3, PM_DATA_LO   ; PM_ADDR is now 254
        OR    R3, R3
        BNZ   second_byte
        WCTL  PM_DATA_LO, R0   ; store addr_byte in PM[254]
        LDI   R2, 253
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_LO, R1   ; PM[253] = 1 (data_byte next)
        WCTL  PM_ADDR, R1      ; reset shift sentinel
        AND   R0, R1           ; restore mid-bit level in R0
        JMP   rx_run

second_byte:
        LDI   R3, 0
        WCTL  PM_ADDR, R3      ; final zero's stop rise routes to stop_high
        MOV   R3, R0
        AND   R3, R1
        LDI   R2, 75
        BZ    final_low

; Final one merges into stop. Include another 75 x 252 high cycles
; so the last high sample is at least 5 Te_min from the mid-bit rise.
last_high:
        WAIT  245
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        BZ    recover
        SUB   R2, R1
        BNZ   last_high

stop_high:
        LDI   R3, 2            ; 2 x 151 x 251 = 75,802 cycles (>= 4 Te_min)
        WCTL  PM_ADDR, R3
stop_block:
        LDI   R2, 151
stop_poll:
        WAIT  244
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        BZ    recover
        SUB   R2, R1
        BNZ   stop_poll
        RCTL  R3, PM_ADDR
        SUB   R3, R1
        WCTL  PM_ADDR, R3
        BNZ   stop_block

; Forward frame validated: R0 = data_byte, PM[254] = addr_byte.
        LDI   R2, 254
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        OR    R2, R2           ; addr == 0x00 -> direct arc to short addr 0
        BNZ   check_query
        LDI   R3, 0xFF
        SUB   R3, R0           ; 0xFF = MASK (leave actual level unchanged)
        BZ    wait_start
        LDI   R2, 255
        WCTL  PM_ADDR, R2
        LDI   R3, 0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R0
        OUT   UO_OUT, R0
        JMP   wait_start

check_query:
        SUB   R2, R1           ; addr == 0x01 -> short addr 0 command
        BNZ   wait_start
        LDI   R3, 0xA0         ; QUERY ACTUAL LEVEL
        SUB   R0, R3
        BNZ   wait_start

        LDI   R0, 6            ; backward settling blocks (7..22 Te)
settle_block:
        LDI   R2, 158
settle_poll:
        WAIT  243
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        BZ    recover
        SUB   R2, R1
        BNZ   settle_poll
        SUB   R0, R1
        BNZ   settle_block

; Transmit 9-bit backward frame: logical-1 start bit + 8 MSB-first data bits.
        LDI   R2, 255
        WCTL  PM_ADDR, R2
        RCTL  R3, PM_DATA_HI
        RCTL  R3, PM_DATA_LO
        WCTL  PM_ADDR, R3
        LDI   R0, 0x80
        LDI   R2, 9
tx_bit: LDI   R3, 0x80
        AND   R3, R0
        BZ    tx_first_high
        LDI   R3, 0
        OUT   UIO_OUT, R3
        JMP   first_wait
tx_first_high:
        OUT   UIO_OUT, R1
first_wait:
        LDI   R3, 80
tx_a:   WAIT  255              ; backward TX first half
        SUB   R3, R1
        BNZ   tx_a
        WAIT  185
        LDI   R3, 0x80
        AND   R3, R0
        BZ    tx_second_low
        OUT   UIO_OUT, R1
        JMP   second_wait
tx_second_low:
        LDI   R3, 0
        OUT   UIO_OUT, R3
second_wait:
        LDI   R3, 80
tx_b:   WAIT  255
        SUB   R3, R1
        BNZ   tx_b
        WAIT  180
        SUB   R2, R1
        BZ    tx_stop
        SHF   R0, LEFT
        LDI   R3, 8
        SUB   R3, R2
        BNZ   tx_bit
        RCTL  R0, PM_ADDR
        JMP   tx_bit

tx_stop:
        OUT   UIO_OUT, R1
        LDI   R0, 2            ; 2 x 167 x 250 = 83,500 cycles (>= 4 Te stop)
back_stop_blk:
        LDI   R2, 167
back_stop_poll:
        WAIT  243
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        BZ    recover
        SUB   R2, R1
        BNZ   back_stop_poll
        SUB   R0, R1
        BNZ   back_stop_blk
        JMP   wait_start

; Framing error or mid-traffic boot: require >= 4.5 Te continuous idle high.
recover:
        LDI   R0, 2
idle_block:
        LDI   R2, 188
idle_poll:
        WAIT  243
        IN    R3, UIO_IN
        SHF   R3, RIGHT
        AND   R3, R1
        BZ    recover
        SUB   R2, R1
        BNZ   idle_poll
        SUB   R0, R1
        BNZ   idle_block
        JMP   wait_start

final_low:
        WAIT  116              ; account for mid-edge poll and byte handling
        JMP   low_guard
