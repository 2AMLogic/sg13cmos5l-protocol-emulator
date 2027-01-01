; usb_ls_rx_e0_supervisor.asm -- Low-Speed USB receive on the frozen
; four-engine ISA (issue #913, DR 0031 Step 2a): Engine 0, the DR 0027
; supervisor of the receive-only plan.
;
; Hands the report pins to Engine 3 -- all of uo_out (RX_DATA[7:0]) and
; uio[4:3] (RX_STROBE, RX_STATUS) -- and starts Engines 1..3, whose program
; memories the banked MODE=1 serial load (DR 0027 path A, ui_in[3:2] bank
; select) has already filled. Then halts.
;
; Engines: 1 = line engine (usb_ls_rx_e1_line.asm), 2 = protocol engine
; (usb_ls_rx_e2_protocol.asm), 3 = reporter (usb_ls_rx_e3_report.asm).
; Mailbox routes are the reset-default ring 1 -> 2 -> 3: nothing writes
; MBOX_STATUS. uio[1:0] (USB_DM, USB_DP) are inputs only; no engine writes
; UIO_DIR for them, and Engine 0 drives no pin at all after this section
; (uo_mask[0] and uio_mask[0] both clear).

.cyclesec e0_setup
        LDI    R0, 0xB0         ; cfg_target_eng = 3 (bits [5:4]); bit 7 = target only
        WCTL   ENG_CTRL, R0
        LDI    R0, 0x18         ; uio[4:3] -> Engine 3
        WCTL   PIN_UIO_MASK, R0
        LDI    R0, 0xFF         ; uo_out[7:0] -> Engine 3
        WCTL   PIN_UO_MASK, R0
        LDI    R0, 0x0F         ; run mask 1111 (bit 7 clear): Engines 1..3 start
        WCTL   ENG_CTRL, R0
        HALT
.endcyclesec
