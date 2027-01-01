; Packet validator. E2 sends 0x80 + an octet, or an end marker. CRC_BYTE
; only sees complete body octets (including the received CRC). Ten scratch
; words at 0xF6..FF hold the largest legal EP0 body. A bad packet still
; tells E0 to cancel the preceding token. No unvalidated field reaches E0.
init:
        LDI R0, 0xF6
        WCTL PM_ADDR, R0
        LDI R3, 0               ; 0 = need SYNC, 1 = need PID, FF = reject
poll:
        LDI R1, 0x80
poll_tag:
        RCTL R0, MBOX_STATUS
        AND R0, R1
        BZ poll_tag
        RCTL R0, MBOX_DATA
        XOR R0, R1
        BNZ end
poll_byte:
        RCTL R0, MBOX_STATUS
        AND R0, R1
        BZ poll_byte
        RCTL R0, MBOX_DATA
        AND R3, R3
        BZ sync
        LDI R1, 1
        XOR R1, R3
        BZ pid
        LDI R1, 0xFF
        XOR R1, R3
        BZ poll
        RCTL R1, PM_ADDR
        LDI R2, 0x00
        XOR R1, R2
        BZ reject               ; never write beyond the packet buffer
        WCTL PM_DATA_LO, R0
        WCTL CRC_BYTE, R0
        RCTL R1, PM_ADDR
        LDI R2, 0xFE
        XOR R1, R2
        BNZ poll
        LDI R1, 0xC3
        XOR R1, R3
        BZ decode_setup         ; while the two CRC bytes are still on the wire
        JMP poll
sync:
        XOR R0, R1              ; R1 = 0x80
        BNZ reject
        LDI R3, 1
        JMP poll
reject:
        LDI R3, 0xFF
        JMP poll
pid:
        MOV R3, R0
        LDI R1, 0x2D            ; SETUP
        XOR R1, R0
        BZ token_crc
        LDI R1, 0x69            ; IN
        XOR R1, R0
        BZ token_crc
        LDI R1, 0xE1            ; OUT
        XOR R1, R0
        BZ token_crc
        LDI R1, 0xC3            ; DATA0
        XOR R1, R0
        BZ data_crc
        LDI R1, 0x4B            ; DATA1
        XOR R1, R0
        BZ data_crc
        LDI R1, 0xD2            ; ACK
        XOR R1, R0
        BNZ reject
        JMP poll
token_crc:
        LDI R1, 0x24
        WCTL CRC_CFG, R1
        LDI R0, 0x14
        WCTL CRC_POLY, R0
        WCTL CRC_CFG, R1
        LDI R0, 0x1F
        WCTL CRC_STATE, R0
        WCTL CRC_CFG, R1
        JMP poll
data_crc:
        LDI R1, 0x2F
        WCTL CRC_CFG, R1
        LDI R0, 1
        WCTL CRC_POLY, R0
        LDI R0, 0xA0
        WCTL CRC_POLY, R0
        WCTL CRC_CFG, R1
        LDI R0, 0xFF
        WCTL CRC_STATE, R0
        WCTL CRC_STATE, R0
        WCTL CRC_CFG, R1
        JMP poll
end:
        LDI R1, 0x41            ; qualified EOP = 0xC1 ^ 0x80
        XOR R0, R1
        BNZ invalid
        RCTL R2, PM_ADDR
        LDI R0, 0xF6
        WCTL PM_ADDR, R0
        SUB R2, R0              ; number of body bytes
        LDI R0, 0xD2
        XOR R0, R3
        BZ ack
        LDI R0, 0xC3
        XOR R0, R3
        BZ setup_data
        LDI R0, 0x4B
        XOR R0, R3
        BZ status_data
        LDI R0, 0xFF
        XOR R0, R3
        BZ invalid              ; a missing SYNC/PID also fails the length below
token:
        LDI R0, 2
        XOR R0, R2
        BNZ invalid
        RCTL R0, CRC_NEXT
        LDI R1, 6
        XOR R0, R1
        BNZ invalid
        RCTL R1, PM_DATA_HI
        RCTL R2, PM_DATA_LO     ; address and endpoint bit 0
        LDI R0, 0x80
        AND R0, R2
        BNZ invalid
        RCTL R1, PM_DATA_HI
        RCTL R0, PM_DATA_LO
        LDI R1, 7
        AND R0, R1
        BNZ invalid
        MOV R0, R3              ; raw token PID is the command
        JMP with_arg
ack:
        AND R2, R2
        BNZ invalid
        MOV R0, R3
        JMP send
status_data:
        LDI R1, 2
        JMP check_data
setup_data:
        LDI R1, 10
check_data:
        XOR R2, R1
        BNZ invalid
        RCTL R0, CRC_NEXT
        LDI R1, 1
        XOR R0, R1
        BNZ invalid
        RCTL R0, CRC_NEXT
        LDI R1, 0xB0
        XOR R0, R1
        BNZ invalid
        LDI R0, 0x4B
        XOR R0, R3
        BZ status_ok
        LDI R1, 0xF4            ; predecoded request, released only on good CRC/EOP
        WCTL PM_ADDR, R1
        RCTL R1, PM_DATA_HI
        RCTL R0, PM_DATA_LO
        RCTL R1, PM_DATA_HI
        RCTL R2, PM_DATA_LO
        JMP with_arg
status_ok:
        MOV R0, R3
        JMP send
invalid:
        LDI R0, 0xFF
        JMP send

; Standard device requests. Check the common index and length before
; decoding bmRequestType/bRequest and wValue. Both descriptors are 18
; bytes, so saturating the host's 16-bit wLength at 18 is exact.
decode_setup:
        LDI R0, 0xFA
        WCTL PM_ADDR, R0
        RCTL R1, PM_DATA_HI
        RCTL R2, PM_DATA_LO
        RCTL R1, PM_DATA_HI
        RCTL R0, PM_DATA_LO
        OR R0, R2               ; wIndex must be zero
        BNZ reject
        RCTL R1, PM_DATA_HI
        RCTL R2, PM_DATA_LO     ; wLength low
        RCTL R1, PM_DATA_HI
        RCTL R0, PM_DATA_LO     ; wLength high
        AND R0, R0
        BNZ full_length
        LDI R0, 0xE0
        AND R0, R2
        BNZ full_length
        MOV R0, R2              ; low byte 0..31
        LDI R1, 18
        SUB R0, R1
        LDI R1, 0x80            ; underflow iff shorter than descriptor
        AND R0, R1
        BNZ length_ok
full_length:
        LDI R2, 18
length_ok:
        LDI R0, 0xF6
        WCTL PM_ADDR, R0
        RCTL R1, PM_DATA_HI
        RCTL R0, PM_DATA_LO     ; bmRequestType
        RCTL R1, PM_DATA_HI
        RCTL R3, PM_DATA_LO     ; bRequest
        AND R0, R0
        BZ write_request
        LDI R1, 0x80
        XOR R0, R1
        BNZ reject
        LDI R1, 6
        XOR R3, R1
        BNZ reject
        RCTL R1, PM_DATA_HI
        RCTL R0, PM_DATA_LO     ; descriptor index
        AND R0, R0
        BNZ reject
        RCTL R1, PM_DATA_HI
        RCTL R0, PM_DATA_LO     ; descriptor type
        LDI R1, 1
        XOR R1, R0
        BZ save_request             ; 1 = device
        LDI R1, 2
        XOR R1, R0
        BZ save_request             ; 2 = configuration
        JMP reject
write_request:
        AND R2, R2
        BNZ reject             ; no data stage
        RCTL R1, PM_DATA_HI
        RCTL R2, PM_DATA_LO     ; requested address or configuration
        RCTL R1, PM_DATA_HI
        RCTL R0, PM_DATA_LO
        AND R0, R0
        BNZ reject
        MOV R0, R3
        LDI R1, 5
        XOR R1, R3
        BZ new_address
        LDI R1, 9
        XOR R1, R3
        BNZ reject
        LDI R1, 0xFE            ; valid configurations are 0 and 1
        AND R1, R2
        BNZ reject
        JMP save_request
new_address:
        LDI R1, 0x80
        AND R1, R2
        BNZ reject
save_request:
        LDI R1, 0xF4
        WCTL PM_ADDR, R1
        WCTL PM_DATA_LO, R0
        WCTL PM_DATA_LO, R2
        LDI R1, 0xFE
        WCTL PM_ADDR, R1        ; next body octet is the first CRC byte
        LDI R3, 0xC3
        JMP poll
with_arg:
        WCTL MBOX_DATA, R0      ; first the opcode, then the operand
        LDI R1, 1
wait_pop:
        RCTL R0, MBOX_STATUS
        AND R0, R1
        BNZ wait_pop
        MOV R0, R2
send:
        WCTL MBOX_DATA, R0
        JMP init
