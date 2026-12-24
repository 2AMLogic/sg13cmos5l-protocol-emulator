; 0029-e0-usb-ls-supervisor.asm -- DR 0029 feasibility SKETCH, not firmware.
;
; Engine 0 of the four-engine low-speed USB receive plan in
; spec/decision-records/0029-low-speed-usb-receive-feasibility.md: the DR 0027
; supervisor. Assembled only for the record's word count (firmware/tools/asm.py).
; NOT a shipped program. It hands uio[1:0] to Engine 3, starts Engines 1..3
; (their program memories were filled by the banked serial load, DR 0027
; path A, so each already shows `serial_loaded`) and stops.

.cyclesec e0_setup
        LDI    R0, 0xB0         ; cfg_target_eng = 3 (bits [5:4]); bit 7 = target only
        WCTL   ENG_CTRL, R0
        LDI    R0, 0x03
        WCTL   PIN_UIO_MASK, R0 ; Engine 3 owns uio[1:0]; Engine 0 keeps uio[7:2] undriven
        LDI    R0, 0x0F
        WCTL   ENG_CTRL, R0     ; run mask 1111 (bit 7 clear): Engines 1..3 start
        HALT
.endcyclesec
