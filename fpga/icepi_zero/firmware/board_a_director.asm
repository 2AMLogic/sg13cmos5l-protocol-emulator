; board_a_director.asm -- Engine 1 mailbox slot dispatcher for Board A self-reload
; via unmodified `firmware/asm/supervisor.asm` (#866, Issue #887, Epic #863 Phase 1).
;
; Bootstrapped into Engine 1 from SPI flash Slot 1 (`0x000400`) by Engine 0's
; `supervisor.asm` at cold power-up (`PIN_UIO_MASK = 0x00`, `PIN_UO_MASK = 0x00`,
; so Engine 1 never drives any `uio` or `uo_out` pad).
;
; Host / wrapper interface on `ui_in[4:0]` (while `ui_in[6:5] = 01` boot strap):
;   ui_in[4]   = command-request toggle bit (flip `0 <-> 1` to issue next hop)
;   ui_in[3:0] = target SPI flash slot `k` (`0` = stop Engine 2 / silence,
;                `2` = `uart_sender`, `3` = `can_sender`, `4` = `board_a_noise`, ...)
;
; On each toggle of `ui_in[4]`, Engine 1 routes its mailbox destination to
; Engine 0 (`MBOX_STATUS <- 0x00`) and posts `k` (`target = 00` -> Engine 2)
; via `WCTL MBOX_DATA`, causing `supervisor.asm` to stop Engine 2, verify-load
; Slot `k` over SPI (`uio[3:0]`), and start Engine 2 on `uio[7:4]`.

init:
        LDI   R0, 0x00
        WCTL  MBOX_STATUS, R0       ; mbox_dest_1 <- 0 (Engine 0 supervisor inbox)
        LDI   R1, 0x00              ; last observed ui_in[4] toggle state

poll_req:
        IN    R0, UI_IN
        MOV   R2, R0
        LDI   R3, 0x10
        AND   R2, R3                ; R2 = current ui_in[4] toggle bit
        MOV   R3, R2
        XOR   R3, R1
        BZ    poll_req              ; unchanged -> keep polling
        MOV   R1, R2                ; latch new toggle state
        LDI   R3, 0x0F
        AND   R0, R3                ; R0 = flash slot k (0..15, target=00 Engine 2)

wait_inbox_free:
        RCTL  R2, MBOX_STATUS       ; bit 0 = Engine 0 inbox valid
        LDI   R3, 0x01
        AND   R2, R3
        BNZ   wait_inbox_free
        WCTL  MBOX_DATA, R0         ; send command byte k to Engine 0 supervisor
        JMP   poll_req
