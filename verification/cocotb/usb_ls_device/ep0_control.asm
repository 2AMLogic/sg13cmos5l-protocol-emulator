; Endpoint zero on the serial-loaded four-engine top. E0 owns the control
; transfer and uo_out[0] (selected configuration). E1 is the unmodified
; DR 0035 line reader. E2 alone owns the pair and E3 validates packets.
; RAM at F0..F5: address, transfer phase, descriptor pointer/pending
; value, remaining length, transmit PID base, saved transaction context.
; Phase bit 0 allows IN; bit 7 allows OUT status. Read = 0x81, completed
; read = 0x80, IN status = 3/5/9 (empty descriptor/address/config), idle = 0.
; R3 remembers the last matching token, or D2 while waiting for host ACK.
start:
        LDI R0, 0xA0            ; select E2 without starting any engines
        WCTL ENG_CTRL, R0
        LDI R0, 3
        WCTL PIN_UIO_MASK, R0
        LDI R0, 2
        WCTL MBOX_STATUS, R0    ; E0 -> E2
bus_defaults:
        LDI R1, 0xF0
        WCTL PM_ADDR, R1
        LDI R3, 0
        WCTL PM_DATA_LO, R3     ; address zero
        WCTL PM_DATA_LO, R3     ; idle transfer
        OUT UO_OUT, R3          ; unconfigured
start_rx:
        LDI R0, 0x0F
        WCTL ENG_CTRL, R0
poll:
        IN R0, UIO_IN
        LDI R1, 3
        AND R0, R1
        BZ measure_se0
        LDI R1, 0x80
        RCTL R0, MBOX_STATUS
        AND R0, R1
        BZ poll
        RCTL R2, MBOX_DATA      ; packet opcode
        LDI R0, 0xFF
        XOR R0, R2
        BZ forget_token
        LDI R0, 0xD2
        XOR R0, R2
        BZ host_ack
        LDI R0, 0x4B
        XOR R0, R2
        BZ out_status
operand:
        RCTL R0, MBOX_STATUS
        AND R0, R1
        BZ operand
        RCTL R0, MBOX_DATA
        LDI R1, 0x20            ; all three token PIDs have bit 5 set
        AND R1, R2
        BNZ token

; The committed SETUP DATA0 follows a matching SETUP token. Install the
; transfer, then ACK it. Address and configuration changes remain pending.
        LDI R1, 0x2D
        XOR R1, R3
        BNZ forget_token
        LDI R1, 0xF1
        WCTL PM_ADDR, R1
        LDI R1, 3               ; descriptor type 1/2, or write request 5/9
        MOV R3, R2
        SUB R3, R1
        LDI R1, 0x80
        AND R3, R1
        BZ write_setup
        AND R0, R0
        BZ empty_read
        LDI R1, 0x81            ; phase = read
        WCTL PM_DATA_LO, R1
        LDI R1, 1
        XOR R1, R2
        BZ device
        LDI R1, 0xD6            ; E2 configuration_descriptor
        JMP descriptor
device:
        LDI R1, 0xC4            ; E2 device_descriptor
descriptor:
        WCTL PM_DATA_LO, R1
        WCTL PM_DATA_LO, R0     ; min(wLength, descriptor length)
        LDI R1, 0xD0            ; data stage starts with DATA1
        WCTL PM_DATA_LO, R1
        JMP send_ack
empty_read:
        LDI R2, 3               ; no-data request, IN status, no state change
write_setup:
        WCTL PM_DATA_LO, R2
        WCTL PM_DATA_LO, R0     ; pending value
send_ack:
        LDI R3, 0
        LDI R0, 0xE0
        JMP reply

token:
        LDI R1, 0xF0
        WCTL PM_ADDR, R1
        RCTL R1, PM_DATA_HI
        RCTL R1, PM_DATA_LO
        XOR R1, R0
        BNZ forget_token
        MOV R3, R2
        LDI R0, 0x2D
        XOR R0, R2
        BZ new_setup
        LDI R0, 0x69
        XOR R0, R2
        BNZ poll                ; OUT: wait for a DATA1 ZLP
        RCTL R0, PM_DATA_HI
        RCTL R0, PM_DATA_LO     ; phase
        LDI R1, 1
        AND R1, R0
        BZ forget_token         ; idle or completed OUT status
        LDI R1, 0x81
        XOR R0, R1
        BNZ status_in
        RCTL R2, PM_DATA_HI
        RCTL R2, PM_DATA_LO     ; E2 descriptor pointer
        RCTL R0, PM_DATA_HI
        RCTL R0, PM_DATA_LO
        AND R0, R0
        BZ forget_token         ; entire requested prefix has been ACKed
        LDI R1, 0xF8
        AND R1, R0
        BZ short_in
        LDI R0, 8               ; max packet size
short_in:
        RCTL R1, PM_DATA_HI
        RCTL R1, PM_DATA_LO
        OR R0, R1               ; command = current PID base + packet size
        JMP expect_ack
status_in:
        LDI R0, 0xD0            ; DATA1 zero-length status
expect_ack:
        LDI R3, 0xD2
reply:
        LDI R1, 0x0D            ; hold E1 in reset throughout our own packet
        WCTL ENG_CTRL, R1
        WCTL MBOX_DATA, R0
        LDI R1, 4
wait_command:
        RCTL R0, MBOX_STATUS
        AND R0, R1
        BNZ wait_command
        WCTL MBOX_DATA, R2      ; address for E2 before SYNC finishes
        LDI R1, 0x80
wait_release:
        RCTL R0, MBOX_STATUS
        AND R0, R1
        BZ wait_release
        RCTL R0, MBOX_DATA      ; E2 released both pins after EOP J
        LDI R0, 0x0F
        WCTL ENG_CTRL, R0       ; restart E1 in time to see host SYNC
        AND R3, R3
        BZ poll                 ; a device ACK requires no response

; Wait for the first decoded wire bit, rather than the validated ACK's EOP.
; E2 reports it only for the first packet after our data response. The
; 90 six-clock polls, plus the EOP J slot and re-arm, put the deadline
; between 16 and 18 bit times after EOP. A late start arrives at the normal
; poll as FF, the same as a rejected packet, and cannot re-arm host ACK.
        LDI R2, 90
wait_ack_start:
        RCTL R0, MBOX_STATUS
        AND R0, R1             ; R1 = mailbox valid mask
        BNZ ack_started
        LDI R0, 1
        SUB R2, R0
        BNZ wait_ack_start
        JMP forget_token       ; keep the transfer pending for an IN retry
ack_started:
        RCTL R0, MBOX_DATA      ; consume the start marker; E3 grades the packet
        JMP poll

new_setup:
        LDI R0, 0
        WCTL PM_DATA_LO, R0     ; a new SETUP aborts the prior transfer
        JMP poll
forget_token:
        LDI R3, 0
        JMP poll

; Only a host ACK following our IN advances data or commits a pending write.
host_ack:
        XOR R2, R3
        BNZ forget_token
        LDI R3, 0
        LDI R1, 0xF1
        WCTL PM_ADDR, R1
        RCTL R0, PM_DATA_HI
        RCTL R0, PM_DATA_LO
        RCTL R2, PM_DATA_HI
        RCTL R2, PM_DATA_LO     ; pointer or pending value
        LDI R1, 0x81
        XOR R1, R0
        BZ advance
        LDI R1, 5
        XOR R1, R0
        BZ commit_address
        LDI R1, 9
        XOR R1, R0
        BNZ finish
        OUT UO_OUT, R2          ; configuration 0/1
        JMP finish
commit_address:
        LDI R1, 0xF0
        WCTL PM_ADDR, R1
        WCTL PM_DATA_LO, R2
        JMP finish
advance:
        RCTL R0, PM_DATA_HI
        RCTL R0, PM_DATA_LO     ; remaining
        RCTL R1, PM_DATA_HI
        RCTL R1, PM_DATA_LO     ; previous PID
        LDI R3, 0x10
        XOR R1, R3              ; DATA1 <-> DATA0
        LDI R3, 8
        ADD R2, R3
        SUB R0, R3
        LDI R3, 0x80
        AND R3, R0
        BZ save_advance
        LDI R0, 0
save_advance:
        LDI R3, 0xF2
        WCTL PM_ADDR, R3
        WCTL PM_DATA_LO, R2
        WCTL PM_DATA_LO, R0
        WCTL PM_DATA_LO, R1
        JMP forget_token
out_status:
        LDI R0, 0xE1
        XOR R0, R3
        BNZ forget_token
        LDI R0, 0xF1
        WCTL PM_ADDR, R0
        RCTL R0, PM_DATA_HI
        RCTL R0, PM_DATA_LO
        LDI R1, 0x80
        AND R0, R1
        BZ forget_token
        LDI R0, 0xF1
        WCTL PM_ADDR, R0
        WCTL PM_DATA_LO, R1     ; keep ACKing duplicate OUT status until SETUP/reset
        JMP send_ack
finish:
        LDI R0, 0xF1
        WCTL PM_ADDR, R0
        WCTL PM_DATA_LO, R3     ; R3 = 0 after host ACK
        JMP poll

; Sample both pins every five clocks (seven across the outer loop).
; 128 groups of 256 subtractions by 3 qualify continuous sampled SE0.
; Any differential/SE1 sample abandons the count, including a keep-alive J.
measure_se0:
        LDI R0, 0xF5
        WCTL PM_ADDR, R0
        WCTL PM_DATA_LO, R3
        LDI R3, 3
        LDI R1, 0
        LDI R2, 0x80
count_se0:
        IN R0, UIO_IN
        AND R0, R3
        BNZ resume
        SUB R1, R3
        BNZ count_se0
        SUB R2, R3
        BNZ count_se0
        LDI R0, 1
        WCTL ENG_CTRL, R0       ; reset secondary engines
        LDI R0, 0x82
        WCTL MBOX_STATUS, R0    ; discard any pending packet event
        LDI R0, 0
        OUT UO_OUT, R0
hold_reset:
        IN R0, UIO_IN
        AND R0, R3
        BZ hold_reset
        JMP bus_defaults
resume:
        LDI R0, 0xF5
        WCTL PM_ADDR, R0
        RCTL R3, PM_DATA_HI
        RCTL R3, PM_DATA_LO
        JMP poll
