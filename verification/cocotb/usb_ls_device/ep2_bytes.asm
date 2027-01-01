; Engine 2. E1 supplies 0/1 wire bits and DR 0035 end codes. E3 gets
; 0x80 followed by a USB-order byte, or a single clean/bad end marker.
; During a reply E0 holds E1 reset and uses this inbox to select a packet.
; E2 alone owns D+/D-. Its normal receive direction is high impedance.
init:
        LDI R0, 0x64
        WCTL LINE_CFG, R0       ; NRZ, stuff after six ones
        LDI R2, 0x80
        LDI R3, 8
poll:
        RCTL R0, MBOX_STATUS
        AND R0, R2
        BZ poll
        RCTL R0, MBOX_DATA
        AND R2, R0
        BNZ event
wire_bit:
        WCTL LINE_PUT, R0
        RCTL R2, LINE_STUF
        AND R2, R2
        BNZ stuffed
        SHF R1, RIGHT           ; USB sends bit 0 first
        AND R0, R0
        BZ placed
        LDI R0, 0x80
        OR R1, R0
placed:
        LDI R0, 1
        SUB R3, R0
        LDI R2, 0x80
        BNZ poll
        WCTL MBOX_DATA, R2
        WAIT 6
        WCTL MBOX_DATA, R1
        LDI R3, 8
        JMP poll
stuffed:
        LDI R2, 0x80
        AND R0, R0
        BZ poll
discard:
        RCTL R0, MBOX_STATUS
        AND R0, R2
        BZ discard
        RCTL R0, MBOX_DATA
        AND R0, R2
        BZ discard
bad:
        LDI R0, 0xC4
report:
        WCTL MBOX_DATA, R0
        JMP init
event:
        LDI R2, 0x40
        AND R2, R0
        BNZ transmit
        LDI R2, 0x81
        XOR R0, R2
        BNZ bad
        LDI R0, 8
        XOR R0, R3
        BZ aligned
        LDI R0, 7
        XOR R0, R3
        BNZ bad
        RCTL R0, LINE_STUF      ; only a held (unstuffed one) dribble is legal
        AND R0, R0
        BNZ bad
        LDI R0, 0x80
        AND R0, R1
        BZ bad
        JMP clean
aligned:
        WCTL LINE_PUT, R0       ; if six ones ended the byte, a slot was owed
        RCTL R0, LINE_STUF
        AND R0, R0
        BNZ bad
clean:
        LDI R0, 0xC1
        JMP report

; Command 0xE0 = ACK, 0xC0+n = DATA0(n), 0xD0+n = DATA1(n).
; On data replies E0 supplies a descriptor address during SYNC. CRC-16
; is live, including on arbitrary prefixes and zero-length status packets.
.cyclesec tx_start
transmit:
        RCTL R1, ENG_CTRL       ; E0 alone can stop E1 and grant a TX slot
        LDI R2, 2
        AND R1, R2
        BNZ bad                 ; a corrupt line-engine event cannot enable the pads
        MOV R3, R0
        LDI R1, 0x6F
        WCTL CRC_CFG, R1
        LDI R0, 0x01
        WCTL CRC_POLY, R0
        LDI R0, 0xA0
        WCTL CRC_POLY, R0
        WCTL CRC_CFG, R1
        LDI R0, 0xFF
        WCTL CRC_STATE, R0
        WCTL CRC_STATE, R0
        WCTL CRC_CFG, R1
        LDI R0, 0x65
        WCTL LINE_CFG, R0       ; NRZI, J seed, stuff after six ones
        LDI R1, 2
        OUT UIO_OUT, R1         ; preload J with both enables still clear
        LDI R1, 3
        WCTL UIO_DIR, R1
        LDI R0, 0x80
        LDI R2, 8
.endcyclesec
.cyclesec tx_slot
bit:
        WCTL LINE_PUT, R0       ; s0
        RCTL R1, LINE_OUT
        OUT UIO_OUT, R1         ; s2 on every slot
        RCTL R1, LINE_STUF
        AND R1, R1
        BNZ stuff_slot
        SHF R0, RIGHT
        LDI R1, 1
        SUB R2, R1
        BZ next_byte            ; s9
        WAIT 21
        JMP bit
.endcyclesec
stuff_slot:
        WAIT 25
        JMP bit
next_byte:
        LDI R1, 0xF0            ; s10
        AND R1, R3
        BNZ special
        AND R3, R3
        BZ crc_low
        RCTL R1, PM_DATA_HI     ; s15..16
        RCTL R0, PM_DATA_LO
        WCTL CRC_BYTE, R0       ; s18..26
        LDI R1, 1
        SUB R3, R1
        LDI R2, 8
        WAIT 1
        JMP bit
crc_low:
        RCTL R0, CRC_NEXT       ; s15
        LDI R3, 0x10
        LDI R2, 8
        WAIT 13
        JMP bit
special:
        LDI R1, 0x80            ; s13
        AND R1, R3
        BNZ after_sync
        LDI R1, 0x10
        AND R1, R3
        BZ end_packet
        RCTL R0, CRC_NEXT       ; s19
        LDI R3, 0x20
        LDI R2, 8
        WAIT 9
        JMP bit
after_sync:
        LDI R1, 0x20            ; s16
        AND R1, R3
        BNZ ack_pid
        RCTL R1, MBOX_DATA      ; s19, descriptor address from E0
        WCTL PM_ADDR, R1
        LDI R1, 0x10
        AND R1, R3
        BZ data0
        LDI R0, 0x4B            ; DATA1
        JMP length
data0:
        LDI R0, 0xC3
        NOP
length:
        LDI R1, 0x0F            ; s26
        AND R3, R1
        LDI R2, 8
        WAIT 2
        JMP bit
ack_pid:
        LDI R0, 0xD2            ; s19
        LDI R3, 0x60            ; end the packet with bit 6 marking a handshake
        LDI R2, 8
        RCTL R1, MBOX_DATA      ; consume the unused address on handshakes
        WAIT 8
        JMP bit
end_packet:
        WCTL LINE_PUT, R0       ; s19, check for a final owed transition
        RCTL R1, LINE_STUF
        AND R1, R1
        BZ no_trail
        RCTL R1, LINE_OUT       ; s23
        WAIT 10
        OUT UIO_OUT, R1         ; s35
        LDI R1, 0
        WAIT 29
        JMP se0
no_trail:
        LDI R1, 0               ; s23
        WAIT 10
se0:
        OUT UIO_OUT, R1
        WAIT 63
        LDI R1, 2
        OUT UIO_OUT, R1         ; two 33-clock SE0 bits, then one J
        LDI R0, 0
        WCTL MBOX_STATUS, R0    ; E2 -> E0
        WAIT 29
        WCTL UIO_DIR, R0        ; release both pins exactly 33 clocks after J
        WCTL MBOX_DATA, R0      ; tell supervisor to re-arm E1
        LDI R0, 0x40
        AND R3, R0
        BNZ resume_rx          ; only DATA replies need a host ACK
        LDI R2, 0x80
wait_sop:
        RCTL R0, MBOX_STATUS
        AND R0, R2
        BZ wait_sop
        RCTL R1, MBOX_DATA      ; first decoded SYNC bit from E1
        LDI R0, 0xFF
        WCTL MBOX_DATA, R0      ; E2 -> E0: first packet started
        LDI R0, 3
        WCTL MBOX_STATUS, R0    ; subsequent bytes and EOP go to E3
        LDI R0, 0x64
        WCTL LINE_CFG, R0
        LDI R3, 8
        MOV R0, R1
        JMP wire_bit
resume_rx:
        LDI R0, 3
        WCTL MBOX_STATUS, R0    ; E2 -> E3 for reception
        JMP init

; Each descriptor byte is the low byte of a data word read via PM_DATA_LO.
; No string indices. One vendor-specific interface with only endpoint zero.
.cyclesec device_descriptor
device_descriptor:
        LDI R0, 0x12
        LDI R0, 0x01
        LDI R0, 0x00
        LDI R0, 0x02
        LDI R0, 0x00
        LDI R0, 0x00
        LDI R0, 0x00
        LDI R0, 0x08
        LDI R0, 0x09
        LDI R0, 0x12
        LDI R0, 0x01
        LDI R0, 0x00
        LDI R0, 0x00
        LDI R0, 0x01
        LDI R0, 0x00
        LDI R0, 0x00
        LDI R0, 0x00
        LDI R0, 0x01
.endcyclesec
.cyclesec configuration_descriptor
configuration_descriptor:
        LDI R0, 0x09
        LDI R0, 0x02
        LDI R0, 0x12
        LDI R0, 0x00
        LDI R0, 0x01
        LDI R0, 0x01
        LDI R0, 0x00
        LDI R0, 0x80
        LDI R0, 0x19
        LDI R0, 0x09
        LDI R0, 0x04
        LDI R0, 0x00
        LDI R0, 0x00
        LDI R0, 0x00
        LDI R0, 0xFF
        LDI R0, 0x00
        LDI R0, 0x00
        LDI R0, 0x00
.endcyclesec
