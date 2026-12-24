; 0031-e3-usb-ls-response-start.asm -- DR 0031 feasibility SKETCH, not firmware.
;
; Engine 3 of the four-engine low-speed USB receive plan in
; spec/decision-records/0031-low-speed-usb-receive-feasibility.md: the
; transmitter. Assembled only so the record's turnaround budget comes from
; firmware/tools/asm.py. NOT a shipped program: only the start of a reply is
; written out (idle poll, bus drive on, primitives configured, first SYNC
; bit). The 33-cycle bit slots, the EOP and the release of the bus are the
; committed transmitter's (firmware/asm/usb_ls_tx.asm, counted there), with
; `UO_OUT` replaced by `UIO_OUT` and two `UIO_DIR` writes added.
;
; Pins: Engine 3 owns uio[1:0] (Engine 0 wrote PIN_UIO_MASK = 0x03 for it).
;   uio[0] = D+, uio[1] = D-, the same positions the TX profile uses on
;   uo_out, so `RCTL LINE_OUT` -> {D-, D+} needs no swapping.
;   `UIO_OUT` holds idle J (0x02) from Engine 3's own init and is never
;   anything else while `UIO_DIR` = 0 (released, the reset default), so
;   turning the drivers on puts J on a bus that is already J: no edge.
;
; Registers in this sketch: R0 request / data, R1 constants, R2 = 0x80,
; R3 CRC_CFG value.
;
; From the cycle the request is read (T) to the first K on the pads:
; 25 cycles of set-up (e3_setup), then the pad to the chosen start time,
; then 4 (e3_first_bit): the OUT is at S+2 and the pad follows it one cycle
; later (DR 0001 "Drive on edge").

.cyclesec e3_poll
txpoll:
        RCTL   R0, MBOX_STATUS  ; 1
        AND    R0, R2           ; 1  Z iff inbox empty
        BZ     txpoll           ; 1  3-cycle poll
.endcyclesec

.cyclesec e3_setup
        RCTL   R0, MBOX_DATA    ; T+0  the request code (which packet to send)
        LDI    R1, 0x03
        WCTL   UIO_DIR, R1      ; T+2  drive D+/D-: J on a J bus
        LDI    R1, 0x65
        WCTL   LINE_CFG, R1     ; T+4  P2: NRZI toggle-on-0, stuff after 6 ones, level 0 = J
        LDI    R3, 0x6F
        WCTL   CRC_CFG, R3      ; T+6  P1: CRC-16/USB (width-1 15, reflected, inverted read-out)
        LDI    R0, 0x01
        WCTL   CRC_POLY, R0     ; T+8
        LDI    R0, 0xA0
        WCTL   CRC_POLY, R0     ; T+10 reflected 0x8005 = 0xA001
        WCTL   CRC_CFG, R3      ; T+11 rewind the byte pointer
        LDI    R0, 0xFF
        WCTL   CRC_STATE, R0
        WCTL   CRC_STATE, R0    ; T+14 seed 0xFFFF
        WCTL   CRC_CFG, R3      ; T+15 rewind
        LDI    R0, 0xE5
        WCTL   PM_ADDR, R0      ; T+17 packet table (as usb_ls_tx.asm's)
        RCTL   R1, PM_DATA_HI   ; T+18..T+19
        RCTL   R0, PM_DATA_LO   ; T+20 R0 = 0x80: SYNC
        LDI    R2, 8            ; T+21 bits in SYNC
        WAIT   2                ; T+22..T+24 (3 cycles): the pad to the chosen start time
.endcyclesec

.cyclesec e3_first_bit
        WCTL   LINE_PUT, R0     ; S+0 (= T+25) first SYNC symbol is a 0: J -> K
        RCTL   R1, LINE_OUT     ; S+1
        OUT    UIO_OUT, R1      ; S+2  K on the pads from the next clock edge
        RCTL   R3, LINE_STUF    ; S+3  (usb_ls_tx.asm's slot continues from here)
.endcyclesec

        JMP    txpoll           ; placeholder: the sketch ends the slot here
