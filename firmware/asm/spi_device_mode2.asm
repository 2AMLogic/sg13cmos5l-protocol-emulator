; spi_device_mode2.asm -- bit-banged SPI device responder, mode 2 (CPOL=1, CPHA=0)
; BIT-PERIOD-CYCLES 34
;
; Issue #893 (epic #888 phase 2; roster #890): software-polled SPI device
; on DR 0030's lower-row bus pins (uio[4..7]), leaving uio[0..3] free for
; the Engine 0 SPI-flash Pmod:
;   W0 = uio[4] (0x10) = CS   (active-low input)
;   W1 = uio[5] (0x20) = MOSI (input)
;   W2 = uio[6] (0x40) = MISO (tri-state push-pull output: UIO_DIR = 0x40
;                              only while CS is low; UIO_DIR = 0x00 when CS is high)
;   W3 = uio[7] (0x80) = SCLK (input; idles at CPOL)
;
; Mode 2 (CPOL=1, CPHA=0): SCLK idles 1; leading falling (1 -> 0) samples MOSI, trailing rising (0 -> 1) launches next MISO bit.
;
; Stateful reply rule (each byte returned depends on the byte before it):
;   - Initial reply after startup: 0x5A (0x00 ^ 0x5A), stored in PM_ADDR.
;   - After each completed 8-bit MOSI byte `b`, `PM_ADDR <- b ^ 0x5A`.
;   - State carries across CS windows and across consecutive bytes inside
;     a multi-byte CS window; an aborted frame (< 8 SCLK sampling edges
;     before CS rises) jumps to `release_cs` without updating PM_ADDR.
;
; Stated fastest symmetric 50%-duty SCLK rate (measured across all phase
; offsets on the 2-FF-synchronized RTL and cycle-exact ISS):
;   - Single-byte per CS window: 34 core cycles/bit (17 low + 17 high;
;     680 ns period = 1.471 MHz at the unconfirmed 50 MHz nominal clock).
;     32 core cycles/bit (16 + 16) FAILS.
;   - Continuous zero-gap multi-byte per CS window: 36 core cycles/bit.
;
; Mid-traffic & mid-byte stop safety:
;   - `wait_cs_hi` holds UIO_DIR = 0x00 until CS is observed high, so
;     starting mid-frame while CS is already low never drives MISO.
;   - Every SCLK edge poll masks UIO_IN with 0x90 (CS | SCLK) and tests
;     `ADD R1, R1; BNZ release_cs` (0x80 + 0x80 == 0x00 mod 256 when CS=0,
;     nonzero 0x20 whenever CS=1), aborting to `release_cs` on CS rise.
;   - DR 0027 secondary-engine stop (`ENG_CTRL = 0`) or chip `rst_n = 0`
;     clears `uio_dir` to 0x00 in hardware on the next clock edge.
;   - All 8 assembler lint warnings are the CS / SCLK pin-handshake polls
;     and the 1-bit MOSI accumulator branch.

init:
        LDI   R0, 0x5A          ; initial reply seed (0x00 ^ 0x5A)
        WCTL  PM_ADDR, R0       ; persist reply state across CS windows
release_cs:
        LDI   R2, 0x00
        WCTL  UIO_DIR, R2       ; tri-state MISO immediately while CS is high
        OUT   UIO_OUT, R2       ; clear pad latch while released
        LDI   R3, 0x10          ; CS mask (W0 = uio[4])
wait_cs_hi:
        IN    R1, UIO_IN        ; mid-traffic startup guard: wait for CS == 1
        AND   R1, R3
        BZ    wait_cs_hi
        RCTL  R0, PM_ADDR       ; load next reply byte into shift register R0
        LDI   R1, 8
        WCTL  LINE_CFG, R1      ; 7-bit bit counter = 8
        MOV   R2, R0
        SHF   R2, RIGHT         ; R0 MSB (bit 7) -> bit 6 (W2 = MISO)
        LDI   R3, 0x40          ; MISO mask (W2 = uio[6])
        AND   R2, R3
        OUT   UIO_OUT, R2       ; preload MISO bit 0 before driver enable
        LDI   R2, 0x10          ; CS mask (W0 = uio[4])
wait_cs_lo:
        IN    R1, UIO_IN        ; wait for CS assertion (1 -> 0)
        AND   R1, R2
        BNZ   wait_cs_lo
        WCTL  UIO_DIR, R3       ; CS is low: enable push-pull MISO driver
bit_loop:
        LDI   R2, 0x90          ; CS | SCLK mask (uio[4] | uio[7])
        LDI   R3, 0x80          ; SCLK idle-high bit
.cyclesec spi_device_mode2_poll_lead
poll_lead:
        IN    R1, UIO_IN
        AND   R1, R2
        SUB   R1, R3
        BZ    poll_lead
        ADD   R1, R1            ; 0x80 -> 0x00 (CS=0,SCLK=0); CS=1 -> 0x20
        BNZ   release_cs
.endcyclesec
        IN    R2, UIO_IN        ; sample stable MOSI just after falling edge
        SHF   R0, LEFT
        LDI   R3, 0x20          ; MOSI mask (W1 = uio[5])
        AND   R2, R3
        BZ    mosi_zero
        LDI   R3, 0x01
        OR    R0, R3
mosi_zero:
        RCTL  R1, LINE_CFG
        LDI   R3, 0x01
        SUB   R1, R3
        BZ    byte_done
        WCTL  LINE_CFG, R1
        JMP   prep_miso
byte_done:
        LDI   R3, 0x5A
        XOR   R0, R3
        WCTL  PM_ADDR, R0
        LDI   R1, 8
        WCTL  LINE_CFG, R1
prep_miso:
        MOV   R2, R0
        SHF   R2, RIGHT
        LDI   R3, 0x40          ; MISO mask (W2 = uio[6])
        AND   R2, R3
        LDI   R3, 0x90          ; CS | SCLK mask
.cyclesec spi_device_mode2_poll_trail
poll_trail:
        IN    R1, UIO_IN
        AND   R1, R3
        BZ    poll_trail
        ADD   R1, R1
        BNZ   release_cs
.endcyclesec
        OUT   UIO_OUT, R2       ; launch next MISO bit on trailing edge
        JMP   bit_loop
