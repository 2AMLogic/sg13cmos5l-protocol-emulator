; eng0_can_peer_supervisor.asm -- the bench's Engine 0 for the mid-frame stop
; test of `can_peer.asm` (issue #885, DR 0027 / DR 0030). Not a protocol image
; and not inventoried: it exists so that an Engine 0 program, not the bench,
; stops the CAN peer while it is actively driving CAN_TXD dominant mid-frame.
;
;   1. Hand the two bus wires the CAN peer uses -- W1 (uio[5], CAN_TXD) and W2
;      (uio[6], CAN_RXD) -- to Engine 1 with PIN_UIO_MASK before Engine 1 runs
;      (DR 0030 section 4: no bus wire is driven until Engine 0 gives it).
;   2. Start Engines 0 and 1 (ENG_CTRL run mask 0b0011). Engine 1 runs
;      `can_peer`; Engine 0 owns no bus-row uio pin and drives none.
;   3. Watch Engine 1's CAN_TXD on uio_in[5] (0x20):
;      - wait for its first dominant LOW (the peer's 1-bit ACK on request 1),
;      - wait for its return to recessive HIGH at the end of that ACK slot,
;      - wait for its second dominant LOW (the peer's reply SOF),
;      - wait 1792 cycles (~4.5 bit times at 400 cycles/bit), landing inside
;        ID[7] = 0 of REP_ID = 0x322 (0b011_0010_0010), where CAN_TXD is
;        actively driven dominant LOW.
;   4. Stop Engine 1 (ENG_CTRL run mask 0b0001) mid-reply, then idle.
;
; From the next cycle Engine 1's core resets (DR 0027): its UIO_DIR returns to
; 0, uio_oe[7:4] drops to 0, and the W1 pull-up releases CAN_TXD to recessive
; HIGH instead of jamming the shared CAN bus dominant.

        LDI   R2, 0x90          ; CFG_TARGET_ONLY | target = 1
        WCTL  ENG_CTRL, R2
        LDI   R2, 0x60          ; W1 (uio[5], CAN_TXD) + W2 (uio[6], CAN_RXD)
        WCTL  PIN_UIO_MASK, R2  ; Engine 1 owns them; Engine 0 keeps 0x9F
        LDI   R2, 0x03          ; run mask 0b0011: Engines 0 and 1
        WCTL  ENG_CTRL, R2
        LDI   R1, 0x20          ; Engine 1's CAN_TXD, observed on uio_in[5]
wait_ack_low:
        IN    R2, UIO_IN
        AND   R2, R1
        BNZ   wait_ack_low      ; peer's dominant ACK pulse on request 1
wait_ack_end:
        IN    R2, UIO_IN
        AND   R2, R1
        BZ    wait_ack_end      ; end of ACK slot (EOF + IFS recessive)
wait_rep_sof:
        IN    R2, UIO_IN
        AND   R2, R1
        BNZ   wait_rep_sof      ; peer's reply SOF falling edge
        WAIT  255               ; +256 cycles
        WAIT  255               ; +512 cycles
        WAIT  255               ; +768 cycles
        WAIT  255               ; +1024 cycles
        WAIT  255               ; +1280 cycles
        WAIT  255               ; +1536 cycles
        WAIT  255               ; +1792 cycles (~4.5 bits: inside ID[7] = 0)
        LDI   R2, 0x01          ; run mask 0b0001: Engine 1 stops mid-frame
        WCTL  ENG_CTRL, R2
hold:
        WAIT  255
        JMP   hold
