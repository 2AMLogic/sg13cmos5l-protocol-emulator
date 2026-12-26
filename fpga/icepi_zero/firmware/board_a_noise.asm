; board_a_noise.asm -- Deterministic non-protocol bus-row noise generator for
; Board A noise slots (Issue #887, Epic #863 Phase 1).
;
; Drives W1 (`uio[5]`, `UIO_DIR = 0x20`, `UIO_OD = 0x00`), routed across
; Board A's one-way lane mux (`LANE_MUX_UART_CROSS`) onto `a2b[2]` -> Board B's
; DR 0030 listen wire `W2` (`uio[6]`).
;
; Waveform properties:
;   - Starts HIGH (`0x20` preloaded before `WCTL UIO_DIR, 0x20`).
;   - Emits 5 fast 42-cycle LOW / 42-cycle HIGH pulse pairs (420 cycles),
;     followed by a 140-cycle LOW break spanning `[420..560]` cycles after the
;     burst's first falling edge, 4 asymmetric 35-cycle HIGH / 39-cycle LOW
;     glitches, and a 200-cycle HIGH gap (total continuous HIGH gap = 260 cycles
;     < 500-cycle UART idle recovery window and << 4,800-cycle CAN idle window).
;   - Deterministically rejected by `UartDecoder(1_000_000)`, `uart_peer.asm`,
;     `CanReceiver(8000.0)`, `can_peer.asm`, and `classify_rules.asm` (`0xC0`
;     unknown), with zero RTL or ISA changes.

        LDI   R2, 0x20          ; idle HIGH on W1 (uio[5])
        OUT   UIO_OUT, R2       ; preload HIGH before enabling UIO_DIR
        WCTL  UIO_DIR, R2       ; drive W1 push-pull; UIO_OD remains 0x00
        LDI   R3, 1

burst_loop:
        WAIT  59                ; 60-cycle HIGH lead-in (260 cycles total with tail)
        LDI   R0, 5
fast_pairs_a:
        LDI   R1, 0x00
        OUT   UIO_OUT, R1       ; LOW 42 cycles
        WAIT  39
        OUT   UIO_OUT, R2       ; HIGH 42 cycles
        WAIT  37
        SUB   R0, R3
        BNZ   fast_pairs_a

        ; 140-cycle LOW break across [480..620] cycles (8N1 STOP sample @ 533..535 reads 0)
        LDI   R1, 0x00
        OUT   UIO_OUT, R1
        WAIT  138
        OUT   UIO_OUT, R2

        LDI   R0, 4
fast_pairs_b:
        WAIT  32                ; HIGH ~35 cycles
        LDI   R1, 0x00
        OUT   UIO_OUT, R1       ; LOW ~39 cycles
        WAIT  35
        OUT   UIO_OUT, R2
        SUB   R0, R3
        BNZ   fast_pairs_b

        WAIT  198               ; 199-cycle HIGH tail -> < 500 cycles combined with lead-in
        JMP   burst_loop
