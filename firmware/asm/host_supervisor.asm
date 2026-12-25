; host_supervisor.asm -- Live runtime host-command supervisor on Engine 0 (#944).
;
; Runs continuously on Engine 0 (0 HALT instructions; <= 255 words so word 255
; stays free for mkflash.py CRC-16/XMODEM signing) on the frozen DR 0017 /
; DR 0027 ISA, letting an external host stop, hot-load, re-mask, message, and
; restart secondary Engines 1..3 during run phase without pulsing rst_n and
; without disturbing active timed protocols running on sibling engines.
;
; Host UART link (Tiny Tapeout USB-UART Option B, DR 0010 / DR 0013 / DR 0030):
;   RX = ui_in[1]   (mask 0x02, idle high, 8N1 LSB-first)
;   TX = uo_out[0]  (mask 0x01, idle high, 8N1 LSB-first, reserved by Engine 0)
;   Bit period = exactly 50 core clock cycles per bit (1,000,000 baud at the
;   target 50 MHz core clock; the 50-cycle period is the architectural contract).
;   Stop-and-wait discipline: the host sends one framed command and waits for
;   Engine 0's 3-byte reply before sending the next command.
;
; Wire protocol:
;   Short command (7 bytes, opcodes 0..5):
;     0xA5 | CMD | ~CMD | ARG0 | ARG1 | CRC_HI | CRC_LO
;   Streamed secondary-SRAM load (7 + 2*N bytes, opcode 6, N = 1..256 words):
;     0xA5 | CMD | ~CMD | (N-1) | ~(N-1) | 2*N word bytes (MSB first) | CRC_HI | CRC_LO
;
;   CMD encoding:
;     bits [7:6] = 2'b00 (non-zero rejected with NAK)
;     bits [5:4] = target engine (1..3 for secondary ops; 0..3 for PING/MBOX_RECV)
;     bits [3:0] = opcode:
;       0x0 = OP_PING       -> reply [0x06, ENG_CTRL, MBOX_STATUS]
;       0x1 = OP_STOP       -> clear target bit in ENG_CTRL[3:1], preserve siblings
;       0x2 = OP_START      -> set target bit in ENG_CTRL[3:1], preserve siblings
;       0x3 = OP_SET_MASKS  -> ARG0=PIN_UO_MASK (bit 0 must be 0!), ARG1=PIN_UIO_MASK
;       0x4 = OP_MBOX_SEND  -> route MBOX_STATUS=target, write ARG0 to MBOX_DATA
;       0x5 = OP_MBOX_RECV  -> pop Engine 0 inbox if valid: [0x06, pre_MBOX_STATUS, data]
;       0x6 = OP_LOAD_WORDS -> stream N words via PM_ADDR/PM_DATA_HI/SEC_PM_LO into
;                              stopped target 1..3, checking full CRC-16/XMODEM in
;                              Engine 0 via DR 0015 P1 (WCTL CRC_BYTE) BEFORE any
;                              enable or pin assignment; on bad CRC, scrub PM_t[0]=HALT
;                              and reply NAK 0x15.
;
; Pin-mask safety (DR 0027 / Curator note #2):
;   On-chip firmware refuses OP_SET_MASKS if UO_MASK[0] == 1 (preserving Engine 0's
;   uo_out[0] TX reply pin); firmware/tools/host_link.py tracks sibling engine masks
;   on the host to prevent stealing pins from running siblings.
;
; Engine 0 runtime scratch words (above code, below word 0xFF mkflash signature):
;   0xFC = {CMD, B3}   0xFD = {ARG0, ARG1}   0xFE = {STATUS_BYTE, DATA_BYTE}

        LDI   R1, 0x01              ; HOST_TX_MASK = uo_out[0]
        OUT   UO_OUT, R1            ; TX idle high; uio_dir = uio_od = 0x00 at reset
        LDI   R0, 0x0F              ; P1 CRC-16/XMODEM: width-1=15, normal, xorout=0
        WCTL  CRC_CFG, R0           ; also rewinds crc_ptr = 0
        LDI   R0, 0x21
        WCTL  CRC_POLY, R0          ; poly[7:0]  = 0x21
        LDI   R0, 0x10
        WCTL  CRC_POLY, R0          ; poly[15:8] = 0x10 (0x1021)
        LDI   R3, 0                 ; receiver phase P0 (hunt 0xA5)

rx_next:
        LDI   R1, 0x02              ; HOST_RX_MASK = ui_in[1]
rx_idle:
        IN    R2, UI_IN
        AND   R2, R1
        BZ    rx_idle               ; wait for line idle HIGH before start edge
rx_poll:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   rx_poll               ; 3-cycle start-edge poll (falls on start bit 0)
        LDI   R1, 0x80              ; 8-bit one-hot bit counter
        WAIT  35                    ; 3 + 36 + 36 (in rx_bit) = 75 cyc (1.5 bits) to bit 0
.cyclesec uart_rx_bit
rx_bit:
        WAIT  35                    ; 36 cycles
        IN    R2, UI_IN             ; SAMPLE at middle of data bit (50 cycles/bit)
        SHF   R2, RIGHT             ; ui_in[1] -> bit 0 ...
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT              ; ... -> bit 7, all other ui_in bits cleared
        SHF   R0, RIGHT
        OR    R0, R2                ; assemble 8N1 byte LSB-first in R0
        SHF   R1, RIGHT
        OR    R1, R1                ; Z=1 after 8th data bit
        BNZ   rx_bit                ; 36 + 14 = 50 cycles per bit
.endcyclesec

        ; Exits at ~8.78 bit times (61 cycles before next back-to-back start edge).
        ; Phases ordered by handler length so every branch returns well within stop bit.
        OR    R3, R3
        BZ    h_sync                ; P0: 0xA5 sync hunt
        WCTL  CRC_BYTE, R0          ; P1..P8: fold byte into P1 CRC-16/XMODEM (9 cyc)
        LDI   R1, 1
        SUB   R3, R1
        BZ    h_word_hi             ; P1: LOAD_WORDS high byte
        SUB   R3, R1
        BZ    h_word_lo             ; P2: LOAD_WORDS low byte
        SUB   R3, R1
        BZ    h_b4                  ; P3: ARG1 or ~COUNT_M1
        SUB   R3, R1
        BZ    h_cmd_comp            ; P4: ~CMD
        SUB   R3, R1
        BZ    h_b3                  ; P5: ARG0 or COUNT_M1
        SUB   R3, R1
        BZ    h_cmd                 ; P6: CMD
        SUB   R3, R1
        BZ    h_crc_hi              ; P7: CRC_HI
        JMP   h_crc_lo              ; P8: CRC_LO -> verify & execute

h_sync:
        LDI   R1, 0xA5
        XOR   R1, R0
        BNZ   rx_next               ; ignore non-sync bytes, stay in P0 (R3=0)
        LDI   R0, 0x0F
        WCTL  CRC_CFG, R0           ; rewind P1 crc_ptr = 0
        WCTL  CRC_STATE, R1         ; R1 is 0x00: crc_state[7:0]  = 0x00
        WCTL  CRC_STATE, R1         ; R1 is 0x00: crc_state[15:8] = 0x00
        WCTL  CRC_CFG, R0           ; rewind P1 crc_ptr = 0 for h_crc_lo readback
        LDI   R3, 6                 ; advance to P6 (CMD)
        JMP   rx_next

h_cmd:
        WCTL  PM_ADDR, R0           ; hold full 8-bit CMD across ~CMD
        LDI   R3, 4                 ; next: P4 (~CMD)
        JMP   rx_next

h_cmd_comp:
        RCTL  R2, PM_ADDR           ; R2 = CMD
        XOR   R0, R2                ; 0xFF iff ~CMD == CMD ^ 0xFF
        ADD   R0, R1                ; R1 = 1 from dispatch -> Z=1 iff valid
        BNZ   nak_bad_comp
        LDI   R0, 0x80              ; default cfg_target_eng = 0 (preserve eng_run_mask)
        WCTL  ENG_CTRL, R0
        LDI   R0, 0xFC
        WCTL  PM_ADDR, R0
        WCTL  PM_DATA_HI, R2        ; pm_hi = CMD for PM[0xFC]
        LDI   R3, 5                 ; next: P5 (ARG0 or COUNT_M1)
        JMP   rx_next

h_b3:
        WCTL  PM_DATA_LO, R0        ; PM[0xFC] = {CMD, B3}, PM_ADDR -> 0xFD
        WCTL  PM_DATA_HI, R0        ; pm_hi = ARG0 for PM[0xFD]
        LDI   R3, 3                 ; next: P3 (ARG1 or ~COUNT_M1)
        JMP   rx_next

h_b4:
        WCTL  PM_DATA_LO, R0        ; PM[0xFD] = {ARG0, ARG1}
        LDI   R2, 0xFC
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI        ; R2 = CMD, pm_lo = COUNT_M1 (full 8-bit!)
        LDI   R3, 0x0F
        AND   R3, R2                ; R3 = opcode
        LDI   R1, 0x06              ; OP_LOAD_WORDS
        SUB   R3, R1
        LDI   R3, 7                 ; next for short cmd: P7 (CRC_HI)
        BNZ   rx_next
        RCTL  R1, PM_DATA_LO        ; R1 = COUNT_M1 (pm_lo stays COUNT_M1!)
        XOR   R0, R1                ; 0xFF iff ~COUNT_M1 == COUNT_M1 ^ 0xFF
        LDI   R1, 1
        ADD   R0, R1
        BNZ   nak_bad_comp
        LDI   R0, 0xC0
        AND   R0, R2                ; CMD[7:6] == 0?
        BNZ   init_pm0
        LDI   R0, 0x80
        OR    R2, R0                ; CFG_TARGET_ONLY | (target << 4)
        WCTL  ENG_CTRL, R2
init_pm0:
        LDI   R0, 0x00
        WCTL  PM_ADDR, R0           ; target SRAM word address = 0
        LDI   R3, 1                 ; next: P1 (WORD_HI)
        JMP   rx_next

h_word_hi:
        WCTL  PM_DATA_HI, R0
        LDI   R3, 2                 ; next: P2 (WORD_LO)
        JMP   rx_next

h_word_lo:
        WCTL  SEC_PM_LO, R0         ; commit {pm_hi, R0} to stopped target SRAM[PM_ADDR]
        RCTL  R1, PM_ADDR           ; current word address k (0..255)
        RCTL  R2, PM_DATA_LO        ; R2 = COUNT_M1 (from pm_lo), AND PM_ADDR := k + 1
        SUB   R2, R1                ; Z=1 iff k == COUNT_M1
        LDI   R3, 1                 ; loop: P1 (WORD_HI)
        BNZ   rx_next
        LDI   R3, 7                 ; done: P7 (CRC_HI)
        JMP   rx_next

h_crc_hi:
        LDI   R3, 8                 ; next: P8 (CRC_LO)
        JMP   rx_next

h_crc_lo:
        RCTL  R0, CRC_STATE
        RCTL  R1, CRC_STATE
        OR    R0, R1
        BNZ   crc_bad               ; P1 CRC-16/XMODEM residue != 0 -> reject

        LDI   R3, 0xFC
        WCTL  PM_ADDR, R3
        RCTL  R2, PM_DATA_HI        ; R2 = CMD
        RCTL  R3, PM_DATA_LO        ; advance PM_ADDR -> 0xFD ({ARG0, ARG1})
        LDI   R0, 0xC0
        AND   R0, R2
        BNZ   nak_cmd               ; CMD[7:6] must be 0

        MOV   R1, R2
        LDI   R3, 0x0F
        AND   R1, R3                ; R1 = opcode (0..15), Z=1 iff OP_PING
        BZ    ack_eng_mbox          ; 0x0: OP_PING
        XOR   R2, R1                ; R2 = target << 4 (0x00..0x30)
        LDI   R3, 5
        SUB   R3, R1
        BZ    do_mbox_recv          ; 0x5: OP_MBOX_RECV

        ; Opcodes 1, 2, 3, 4, 6 require secondary target in 1..3.
        OR    R2, R2
        BZ    nak_cmd
        MOV   R3, R2
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT             ; R3 = target (1..3)
        WCTL  MBOX_STATUS, R3       ; route Engine 0 mailbox -> target 1..3
        MOV   R0, R3
        ADD   R0, R0                ; 2, 4, or 6
        LDI   R3, 6
        SUB   R3, R0
        BNZ   got_mask
        LDI   R0, 8                 ; R0 = 1 << target (0x02, 0x04, or 0x08)
got_mask:
        LDI   R3, 1
        SUB   R1, R3
        BZ    do_stop               ; 0x1: OP_STOP
        SUB   R1, R3
        BZ    do_start              ; 0x2: OP_START
        SUB   R1, R3
        BZ    do_set_masks          ; 0x3: OP_SET_MASKS
        SUB   R1, R3
        BZ    do_mbox_send          ; 0x4: OP_MBOX_SEND
        LDI   R3, 2
        SUB   R1, R3
        BZ    do_load_done          ; 0x6: OP_LOAD_WORDS

nak_cmd:
        LDI   R2, 0xE2              ; ERR_BAD_CMD
        JMP   send_nak
nak_bad_comp:
        LDI   R2, 0xE1              ; ERR_BAD_COMP
send_nak:
        RCTL  R1, ENG_CTRL
        LDI   R0, 0x15              ; NAK
        JMP   reply

crc_bad:
        LDI   R0, 0x00
        WCTL  PM_ADDR, R0
        LDI   R1, 0xF0
        WCTL  PM_DATA_HI, R1
        WCTL  SEC_PM_LO, R0         ; scrub stopped target PM_t[0] = 0xF000 (HALT)
        LDI   R2, 0xE3              ; ERR_BAD_CRC
        JMP   send_nak

ack_eng_mbox:
        RCTL  R2, MBOX_STATUS
        JMP   ack_eng_r1

do_mbox_send:
        RCTL  R0, PM_DATA_HI        ; PM[0xFD].hi = ARG0 (DATA_BYTE)
        WCTL  MBOX_DATA, R0
        JMP   ack_eng_mbox

do_stop:
        LDI   R3, 0x0F
        XOR   R0, R3                ; ~(1 << target) & 0x0F
        RCTL  R1, ENG_CTRL
        AND   R1, R0                ; clear target run bit
        JMP   write_eng

do_start:
        RCTL  R1, ENG_CTRL          ; cfg_target_eng is 0 -> bits [7:4] are 0
        OR    R1, R0                ; set target run bit
write_eng:
        OR    R1, R2                ; R2 = target << 4 (bit 7 = 0 updates run mask)
        WCTL  ENG_CTRL, R1
        JMP   ack_eng_mbox

do_set_masks:
        RCTL  R0, PM_DATA_HI        ; PM[0xFD].hi = PIN_UO_MASK
        RCTL  R1, PM_DATA_LO        ; PM[0xFD].lo = PIN_UIO_MASK
        LDI   R3, 0x01              ; HOST_TX_MASK (uo_out[0])
        AND   R3, R0
        BNZ   nak_cmd               ; refuse taking Engine 0's uo_out[0] TX reply pin
        LDI   R3, 0x80
        OR    R2, R3
        WCTL  ENG_CTRL, R2          ; CFG_TARGET_ONLY | (target << 4)
        WCTL  PIN_UO_MASK, R0
        WCTL  PIN_UIO_MASK, R1
        RCTL  R2, PIN_UO_MASK       ; Engine 0's remaining uo_mask_0
        JMP   ack_eng_r1

do_load_done:
        RCTL  R1, ENG_CTRL
        AND   R1, R0                ; Z=0 iff target is currently RUNNING
        BNZ   nak_cmd               ; report a running target; RTL already gated every SEC_PM_LO write
        RCTL  R2, SEC_PM_LO         ; target SRAM's low PM_CRC byte
ack_eng_r1:
        RCTL  R1, ENG_CTRL
        JMP   ack_reply

do_mbox_recv:
        RCTL  R1, MBOX_STATUS       ; pre-pop MBOX_STATUS (bit 7 = mbox_valid[0])
        LDI   R2, 0x00
        LDI   R0, 0x80
        AND   R0, R1
        BZ    ack_reply
        RCTL  R2, MBOX_DATA         ; pop Engine 0 inbox -> R2
ack_reply:
        LDI   R0, 0x06              ; ACK

reply:
        LDI   R3, 0xFE
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_HI, R1        ; PM[0xFE].hi = STATUS_BYTE
        WCTL  PM_DATA_LO, R2        ; PM[0xFE].lo = DATA_BYTE
        WCTL  PM_ADDR, R3           ; state 0xFE: transmitting VERDICT
.cyclesec uart_tx_frame
tx_byte:
        LDI   R2, 0x01              ; HOST_TX_MASK = uo_out[0]
        LDI   R3, 0x00
        OUT   UO_OUT, R3            ; START bit = 0
        LDI   R1, 0x80
        WAIT  45                    ; 1 + 46 + 3 = 50 cycles to bit 0 OUT
tx_bit:
        MOV   R3, R0
        AND   R3, R2
        OUT   UO_OUT, R3            ; DATA bit, LSB-first
        SHF   R0, RIGHT
        SHF   R1, RIGHT
        OR    R1, R1
        WAIT  42
        BNZ   tx_bit                ; 7 + 43 = 50 cycles per bit
        WAIT  1                     ; match MOV + AND (2 cycles) before STOP OUT
        OUT   UO_OUT, R2            ; STOP bit = 1
        WAIT  44                    ; >= 50 cycles total stop-bit hold
.endcyclesec
        RCTL  R3, PM_ADDR           ; 0xFE after b0, 0xFF after b1, 0x00 after b2
        OR    R3, R3
        BZ    rx_next               ; 0x00 -> all 3 bytes sent, R3=0 (P0)
        LDI   R1, 1
        ADD   R3, R1                ; Z=1 iff R3 was 0xFF (after b1); R3 := 0xFF after b0
        BNZ   tx_b1
        RCTL  R0, PM_DATA_LO        ; b1: R0 = DATA_BYTE, PM_ADDR 0xFF -> 0x00
        JMP   tx_byte
tx_b1:
        RCTL  R0, PM_DATA_HI        ; b0: PM[0xFE].hi = STATUS_BYTE, pm_lo = DATA_BYTE
        WCTL  PM_ADDR, R3           ; next state = 0xFF
        JMP   tx_byte
