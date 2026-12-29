; eng0_uart_peer_supervisor.asm -- the bench's Engine 0 for the stop test of
; `uart_peer.asm` (issue #885, DR 0027 / DR 0030). Not a protocol image and
; not inventoried: it exists so that a program, not the bench, stops the
; peer.
;
;   1. Hand the two bus wires the UART peer uses -- W1 (uio[5], TXD) and W2
;      (uio[6], RXD) -- to Engine 1 with PIN_UIO_MASK, before Engine 1 runs
;      (DR 0030 section 4: no bus wire is driven until Engine 0 gives it).
;   2. Start Engines 0 and 1 (ENG_CTRL run mask 0b0011). Engine 1 runs
;      `uart_peer`; Engine 0 owns no uio pin after step 1 and drives none.
;   3. Watch the peer's TXD on uio_in[5] for the LOW of a reply's start bit,
;      then wait three bit times (150 cycles) -- inside the reply's data
;      bits, whose first reply (to 0x5A) is 0x00, every data bit LOW.
;   4. Stop Engine 1 (ENG_CTRL run mask 0b0001) mid-frame, then idle.
;
; The bench checks what the pins do from there: Engine 1's core resets, so
; its UIO_DIR, UIO_OD and port registers return to 0 and every uio pin is
; released while the reply is still on the line.

        LDI   R2, 0x90          ; CFG_TARGET_ONLY | target = 1
        WCTL  ENG_CTRL, R2
        LDI   R2, 0x60          ; W1 (uio[5]) + W2 (uio[6])
        WCTL  PIN_UIO_MASK, R2  ; Engine 1 owns them; Engine 0 keeps 0x9F
        LDI   R2, 0x03          ; run mask 0b0011: Engines 0 and 1
        WCTL  ENG_CTRL, R2
        LDI   R1, 0x20          ; the peer's TXD, as uio_in[5]
wait_low:
        IN    R2, UIO_IN
        AND   R2, R1
        BNZ   wait_low          ; a reply's start bit
        WAIT  149               ; 150 cycles: three bit times into the reply
        LDI   R2, 0x01          ; run mask 0b0001: Engine 1 stops here
        WCTL  ENG_CTRL, R2
hold:
        WAIT  255
        JMP   hold
