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
;   `UIO_OUT` resets to 0x00, which would drive SE0, so e3_setup loads idle J
;   (0x02) into it inside the reply pad, while `UIO_DIR` is still 0 (released,
;   the reset default). Turning the drivers on then puts J on a bus that is
;   already J: no edge.
;   The drivers are turned on last, after the pad: the host still drives J for
;   one bit time after its EOP (DR 0031 s.6).
;
; Registers in this sketch: R0 request / data, R1 constants, R2 = 0x80,
; R3 CRC_CFG value.
;
; From the cycle the request is read (T) to the first K on the pads:
; 53 cycles of set-up (e3_setup), which include the 31-cycle pad to the start
; time (ahead of the UIO_DIR write; its first two cycles preload J),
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
        LDI    R1, 0x65
        WCTL   LINE_CFG, R1     ; T+2  P2: NRZI toggle-on-0, stuff after 6 ones, level 0 = J
        LDI    R3, 0x6F
        WCTL   CRC_CFG, R3      ; T+4  P1: CRC-16/USB (width-1 15, reflected, inverted read-out)
        LDI    R0, 0x01
        WCTL   CRC_POLY, R0     ; T+6
        LDI    R0, 0xA0
        WCTL   CRC_POLY, R0     ; T+8 reflected 0x8005 = 0xA001
        WCTL   CRC_CFG, R3      ; T+9 rewind the byte pointer
        LDI    R0, 0xFF
        WCTL   CRC_STATE, R0
        WCTL   CRC_STATE, R0    ; T+12 seed 0xFFFF
        WCTL   CRC_CFG, R3      ; T+13 rewind
        LDI    R0, 0xE5
        WCTL   PM_ADDR, R0      ; T+15 packet table (as usb_ls_tx.asm's)
        RCTL   R1, PM_DATA_HI   ; T+16..T+17
        RCTL   R0, PM_DATA_LO   ; T+18 R0 = 0x80: SYNC
        LDI    R2, 8            ; T+19 bits in SYNC
        LDI    R1, 0x02         ; T+20 reply pad, T+20..T+50 (31 cycles, DR 0031 s.6)
        OUT    UIO_OUT, R1      ; T+21 preload J while the pins are still released
        WAIT   28               ; T+22..T+50 (29 cycles)
        LDI    R1, 0x03        ; T+51
        WCTL   UIO_DIR, R1      ; T+52 drive D+/D-: J, after the host has released (DR 0031 s.6)
.endcyclesec

.cyclesec e3_first_bit
        WCTL   LINE_PUT, R0     ; S+0 (= T+53) first SYNC symbol is a 0: J -> K
        RCTL   R1, LINE_OUT     ; S+1
        OUT    UIO_OUT, R1      ; S+2  K on the pads from the next clock edge
        RCTL   R3, LINE_STUF    ; S+3  (usb_ls_tx.asm's slot continues from here)
.endcyclesec

        JMP    txpoll           ; placeholder: the sketch ends the slot here
