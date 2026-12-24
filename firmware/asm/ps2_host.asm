; ps2_host.asm -- PS/2 keyboard/mouse HOST (issue #903, epic #888; pairs with
; firmware/asm/ps2_device.asm on the post-freeze DR 0017 ISA).
;
; Firmware only: base DR 0001 instructions plus DR 0012's runtime open-drain
; pin mode (UIO_OD) and PM_ADDR read/write used as a one-byte store for the
; current outgoing conversation byte. No DR 0015 primitive and no hardware
; assist of any kind.
;
; The role. The host owns the bus schedule while the device owns the clock:
; both lines are open-drain with external pull-ups on the standard I2C Pmod
; row -- CLK = uio[2] (mask 0x04), DATA = uio[3] (mask 0x08), UIO_OD = 0x0C
; (DR 0010 ps2 profile, DR 0020 open-drain pad data tied low). Writing a 1 to
; a bit of UIO_OUT releases that pad (uio_oe = 0), a 0 pulls it low
; (uio_oe = 1, uio_out = 0). Resetting the core clears UIO_OD and UIO_DIR to
; 0x00 immediately, releasing all pads even if stopped mid-frame.
;
; Source of the protocol rules and limits: Adam Chapweske, "The PS/2
; Mouse/Keyboard Protocol" (1999), the same specification cited by
; ps2_device.asm and verification/reference_models/ps2.py.
;
; What it does. Runs forever, holding a continuous byte-by-byte conversation
; with a PS/2 device:
;   1. Inhibits communication by pulling CLK low with DATA released (0x08)
;      for 140 us (7,000 cycles at the 50 MHz target clock, >= 100 us), which
;      cleanly aborts any in-progress device frame if the host started in the
;      middle of traffic.
;   2. Applies Request-to-Send by pulling DATA low while keeping CLK low
;      (0x00) for a further 20 us (1,000 cycles; 160 us total CLK inhibit),
;      then releases CLK while holding DATA low (0x04, the start bit).
;   3. Clocks out 8 data bits LSB-first, 1 odd-parity bit, and 1 stop bit (1,
;      DATA released = 0x0C) on the device's 10 falling CLK edges (changing
;      DATA only while CLK is low), checks the device's active-low ACK on the
;      11th falling CLK edge, and waits for CLK and DATA to return high.
;   4. Receives the device's 11-clock reply frame on falling CLK edges
;      (start = 0, 8 data bits LSB-first, odd parity, stop = 1) with a
;      bounded ~1.28 ms per-edge timeout so a missing reply or silent device
;      never hangs the host.
;   5. Verifies the echoed byte matches the sent byte. On a valid echo,
;      publishes the verified byte on uo_out, advances to a fresh byte (+0x37
;      mod 256, full 255-value cycle, skipping 0xFE so a data echo is never
;      ambiguous with a 0xFE resend request), pauses 20 us idle, and repeats.
;      On any timeout, missing ACK, framing/parity error, 0xFE resend reply,
;      or unsolicited startup 0xAA BAT byte that does not match the sent byte,
;      publishes 0xFE on uo_out, releases both lines, and retries the same
;      byte after a fresh >= 100 us CLK inhibit.
;
; Registers in the shared 11-pulse engine (wait_fall / wait_rise):
;   R0 = remaining TX byte (shifted right) or assembled RX byte (shifted right)
;   R1 = direction flag in bit 7 (0x00 = TX, 0x80 = RX) | pulses remaining
;   R2 = timeout / delay loop counter
;   R3 = pin image and bit-isolation scratch
;   PM_ADDR = current conversation byte to transmit and verify

; ------------------------------------------------------------- setup
        LDI   R3, 0x0C
        OUT   UIO_OUT, R3      ; release CLK and DATA before enabling drivers
        WCTL  UIO_OD, R3       ; open-drain on CLK (uio[2]) and DATA (uio[3])
        LDI   R0, 0x01         ; initial conversation byte (never 0xFE)
        WCTL  PM_ADDR, R0

; ----------------------- inhibit (>= 100 us) + request-to-send (RTS)
send_round:
        LDI   R3, 0x08
        OUT   UIO_OUT, R3      ; CLK low, DATA released: inhibit >= 100 us
        LDI   R2, 28           ; 28 x 250 = 7,000 cycles (140.0 us at 20 ns)
w_inh:  WAIT  245
        LDI   R3, 1
        SUB   R2, R3
        BNZ   w_inh

        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; CLK low, DATA low: RTS setup (20.0 us)
        LDI   R2, 4            ; 4 x 250 = 1,000 cycles (160.0 us total CLK low)
w_rts:  WAIT  245
        LDI   R3, 1
        SUB   R2, R3
        BNZ   w_rts

        LDI   R3, 0x04
        OUT   UIO_OUT, R3      ; release CLK, hold DATA low (start bit / RTS)
        RCTL  R0, PM_ADDR      ; load current byte to transmit
        LDI   R1, 12           ; pulse 12->11 waits for CLK high after RTS release
        JMP   wait_rise

; ------------------------- shared bounded wait for CLK falling edge
; Reaction latency <= 256 cycles (5.12 us vs 30..50 us CLK low width);
; timeout = 250 x 256 = 64,000 cycles (1.28 ms at 20 ns).
wait_fall:
        LDI   R2, 250
wf_lp:  IN    R3, UIO_IN
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT         ; CLK (bit 2) -> bit 7
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT        ; R3 = CLK (0 or 1)
        OR    R3, R3           ; SHF leaves Z alone
        BZ    got_fall
        WAIT  235
        LDI   R3, 1
        SUB   R2, R3
        BNZ   wf_lp
        JMP   round_err

got_fall:
        LDI   R3, 0x80
        AND   R3, R1
        BNZ   rx_act           ; bit 7 set: device-to-host receive pulse

; ----------------------------- host-to-device action while CLK is low
; R1 = 11..4: 8 data bits LSB-first; R1 = 3: odd parity; R1 = 2: stop (1);
; R1 = 1: 11th pulse, device pulls DATA low for ACK.
tx_act:
        LDI   R3, 1
        SUB   R3, R1
        BZ    tx_ack
        LDI   R3, 2
        SUB   R3, R1
        BZ    tx_stop
        LDI   R3, 3
        SUB   R3, R1
        BZ    tx_par

        LDI   R3, 1            ; data bit: bit 0 of R0 moved to DATA (bit 3)
        AND   R3, R0
        SHF   R0, RIGHT
tx_drive_bit:
        ADD   R3, R3
        ADD   R3, R3
        ADD   R3, R3           ; bit 0 -> bit 3 (PS2_DATA)
        LDI   R2, 0x04
        OR    R3, R2           ; keep PS2_CLK released
        OUT   UIO_OUT, R3
        JMP   wait_rise

tx_stop:
        LDI   R3, 0x0C
        OUT   UIO_OUT, R3      ; stop bit = 1: release DATA (and CLK)
        JMP   wait_rise

tx_par:                        ; odd parity: 1 when tx_byte has an even number of 1s
        RCTL  R0, PM_ADDR
        MOV   R3, R0
        MOV   R2, R3
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        XOR   R3, R2
        MOV   R2, R3
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        XOR   R3, R2
        MOV   R2, R3
        SHF   R2, RIGHT
        XOR   R3, R2           ; bit 0 = even parity of tx_byte
        LDI   R2, 1
        AND   R3, R2
        XOR   R3, R2           ; bit 0 = odd parity bit
        JMP   tx_drive_bit

tx_ack:                        ; 11th falling edge: device must hold DATA low
        IN    R3, UIO_IN
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT         ; DATA (bit 3) -> bit 7
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT        ; R3 = DATA (0 or 1)
        OR    R3, R3
        BNZ   round_err        ; DATA remained high: missing ACK
        JMP   wait_rise

; ------------------------- device-to-host sample on CLK falling edge
; R1 = 0x8B (start=0), 0x8A..0x83 (8 data bits LSB-first), 0x82 (odd parity),
; 0x81 (stop=1).
rx_act:
        IN    R3, UIO_IN
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT         ; DATA (bit 3) -> bit 7
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT        ; R3 = DATA (0 or 1)

        LDI   R2, 0x8B
        SUB   R2, R1
        BZ    rx_start_chk
        LDI   R2, 0x82
        SUB   R2, R1
        BZ    rx_par_chk
        LDI   R2, 0x81
        SUB   R2, R1
        BZ    rx_stop_chk

        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT         ; R3 = DATA << 7
        SHF   R0, RIGHT
        OR    R0, R3           ; shift LSB-first data bit into R0
        JMP   wait_rise

rx_start_chk:
        OR    R3, R3
        BNZ   round_err        ; start bit must be 0
        JMP   wait_rise

rx_stop_chk:
        OR    R3, R3
        BZ    round_err        ; stop bit must be 1
        JMP   wait_rise

rx_par_chk:                    ; R0 holds rx_byte, R3 holds sampled parity (0/1)
        MOV   R1, R0
        MOV   R2, R1
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        XOR   R1, R2
        MOV   R2, R1
        SHF   R2, RIGHT
        SHF   R2, RIGHT
        XOR   R1, R2
        MOV   R2, R1
        SHF   R2, RIGHT
        XOR   R1, R2           ; bit 0 of R1 = XOR of 8 data bits
        XOR   R3, R1           ; bit 0 of R3 = XOR of data + parity (1 = odd)
        LDI   R2, 1
        AND   R3, R2
        BZ    round_err        ; even number of ones: parity error
        LDI   R1, 0x82         ; restore R1 for pulse 10's rising-edge wait
        JMP   wait_rise

; ------------------------- shared bounded wait for CLK rising edge
wait_rise:
        LDI   R2, 250
wr_lp:  IN    R3, UIO_IN
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT         ; CLK (bit 2) -> bit 7
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT        ; R3 = CLK (0 or 1)
        OR    R3, R3
        BNZ   got_rise
        WAIT  235
        LDI   R3, 1
        SUB   R2, R3
        BNZ   wr_lp
        JMP   round_err

got_rise:
        LDI   R3, 1
        SUB   R1, R3           ; count completed clock pulse
        LDI   R3, 0x7F
        AND   R3, R1
        BNZ   wait_fall        ; more pulses remain in this frame

        OR    R1, R1
        BNZ   verify_echo      ; R1 == 0x80: 11-pulse RX frame complete

; ------------ TX 11th rising edge complete: wait for ACK DATA release
        LDI   R2, 250
wa_lp:  IN    R3, UIO_IN
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT
        SHF   R3, LEFT         ; DATA (bit 3) -> bit 7
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT        ; R3 = DATA (0 or 1)
        OR    R3, R3
        BNZ   rx_begin
        WAIT  235
        LDI   R3, 1
        SUB   R2, R3
        BNZ   wa_lp
        JMP   round_err

rx_begin:
        LDI   R0, 0
        LDI   R1, 0x8B         ; 0x80 (RX) | 11 pulses
        JMP   wait_fall

; -------------------- verify echoed byte and advance to next fresh value
verify_echo:
        RCTL  R1, PM_ADDR
        SUB   R1, R0
        BNZ   round_err        ; 0xFE resend request or wrong echo: retry byte

        OUT   UO_OUT, R0       ; publish verified echoed byte on uo_out
        LDI   R3, 0x37
        ADD   R0, R3           ; fresh byte each round (gcd(55, 256) = 1)
        LDI   R3, 0xFE
        SUB   R3, R0
        BNZ   save_next
        LDI   R3, 0x37
        ADD   R0, R3           ; skip 0xFE so data never aliases resend
save_next:
        WCTL  PM_ADDR, R0
        LDI   R2, 4            ; 20 us idle before next round's inhibit
w_idl:  WAIT  245
        LDI   R3, 1
        SUB   R2, R3
        BNZ   w_idl
        JMP   send_round

; -------------------- timeout / framing / 0xFE resend recovery
round_err:
        LDI   R3, 0x0C
        OUT   UIO_OUT, R3      ; release both open-drain pads immediately
        LDI   R3, 0xFE
        OUT   UO_OUT, R3       ; mark retry/error on uo_out (distinct from data)
        JMP   send_round
