; spi_mode3.asm -- bit-banged SPI controller, mode 3 (CPOL=1, CPHA=1)
; (issue #72, the SPI third of #23; target-spec rows 1 and 11).
;
; Implements DR 0001's SPI cycle-budget sketch ("SPI (controller,
; mode 0, SCLK <= f_clk/4)") extended to all four (CPOL, CPHA)
; combinations. At the ceiling rate the SCLK period is exactly 4 core
; cycles (SCLK = f_clk/4), so each phase gets a 2-cycle budget, with
; zero added WAIT -- the same budget the sketch states. The sketch's
; literal 4-instruction loop is not writable in this ISA (its SHF
; comment presumes one shift both assembling the sampled MISO bit and
; advancing the MOSI bit through the port image; the real SHF shifts
; one register, fills with 0, and there is no immediate ALU form), so
; this program keeps the sketch's BUDGET with the four (SCLK, MOSI)
; images held in R0..R3 and the fourth slot of every bit spent
; restoring the one the IN overwrites (CPHA=0, modes 0 and 2: issue
; #675; CPHA=1, modes 1 and 3, the roles mirrored: issue #679), with
; the IN (the MISO sample) in the loop as the sketch requires. See the
; evidence record for the dated ISA note this files per #72's
; acceptance criterion 5.
;
; Pin map: DR 0010's target plan, the standard Tiny Tapeout SPI Pmod
; (upper row), adopted by issue #155:
;   uio[0] = CS   (active low; driven by this program)
;   uio[1] = MOSI (driven)
;   uio[2] = MISO (peripheral-driven; sampled by IN on uio_in)
;   uio[3] = SCLK (the Pmod's SCK; idles at CPOL; driven)
; The three controller outputs are push-pull through DR 0012's pin-mode
; register: the setup writes the idle image to UIO_OUT and only THEN
; 0x0B (CS|MOSI|SCLK) to UIO_DIR. uio_out resets to 0x00, so enabling
; the drivers first would assert CS for a cycle. Until the WCTL retires
; every uio pin is an input (DR 0012's reset state). MISO stays an input.
; The received byte is still published on uo_out[7:0].
;
; Two bursts per program, both full-duplex (an IN samples MISO every
; bit), both graded by the independent model in
; verification/test_firmware_spi.py:
;   1. ceiling burst: exactly 4 cycles/bit (SCLK = f_clk/4), MOSI
;      byte 0xA5. Where MOSI moves is what a receiver with a setup
;      requirement sees: MOSI changes on the DATA edge -- the trailing
;      edge for CPHA=0 (modes 0 and 2, issue #675), the leading edge
;      for CPHA=1 (modes 1 and 3, issue #679) -- and is held through
;      the sampling edge, so MOSI is stable for the whole 2-cycle
;      half-period before and after every sampling edge: the
;      data-to-clock timing the independent model's own transmitter
;      emits, which the bench grades from the captured waveform
;      (verification/spi_mosi_timing.py). The model samples only on
;      the mode-correct edges and reads the post-transition value, so
;      the byte decodes either way; the earlier forms wrote the data
;      image ON the sampling edge (zero setup, the MOSI stable at the
;      edge reading 0x00) and are kept as the bench's negative controls.
;   2. functional burst: 10 cycles/bit, MOSI byte 0x3C, slower so
;      the loop can also EXTRACT and ASSEMBLE the received MISO bits
;      (IN + AND + 2 x SHF + SHF + OR per bit; that extraction cannot fit
;      in the 4-cycle ceiling budget). MOSI moves on the data edge here
;      too and is held through the sampling edge (issue #679): stable
;      for the whole 5-cycle half-period on either side. MISO sits on
;      uio bit 2, so the isolated bit takes two right shifts to reach
;      bit 0 before it is ORed into the accumulator. On the earlier plan
;      (MISO on uio bit 0) it took none and the burst ran at 8
;      cycles/bit; the two extra instructions per bit do not fit in 8.
;      After CS releases, the assembled byte 0x5A-expected is echoed on
;      uo_out[7:0] (bench-checked: the echo window reuses uo_out as a
;      readout bus once the burst is over).
;
; Mode timing (Motorola numbering, per verification/reference_models/
; spi.py -- the model is the authority, not this comment):
;   CPOL=1 -> SCLK idles 1; CPHA=1 -> sampling edge is the trailing edge.
;   This program changes MOSI on the leading edge and holds it through
;   the trailing edge (the sampling edge for CPHA=1) in both bursts.
;
; Every trip count and delay here is an assemble-time literal; the
; program is straight-line (no branches at all), so the assembler's
; TOTAL-CYCLES is the exact execution length and nothing branches on
; pin data (DR 0001 "Timing model").

; ---------------------------------------------------------------- setup
        LDI   R2, 0x09          ; CS released, SCLK at CPOL idle
        OUT   UIO_OUT, R2       ; the idle image, BEFORE the drivers are on
        LDI   R3, 0x0B          ; CS|MOSI|SCLK: the pins this program drives
        WCTL  UIO_DIR, R3       ; DR 0012: push-pull on uio[0], uio[1], uio[3]
        WAIT  13                 ; 16 cycles of driven idle before the burst

; --------------------------------------------- burst 1: ceiling rate
; 4 cycles/bit: OUTs land 2 cycles apart (2-cycle half-periods), the
; IN (MISO sample) rides inside the loop at no timing cost.
;
; MOSI changes on the leading edge, never on the sampling edge (issue
; #679). In CPHA=1 a receiver samples MOSI on the trailing
; edge and needs the data stable for some setup time before it and some
; hold time after it. The first form of this burst wrote the data image ON the trailing edge (OUT leading
; static / IN / OUT trailing data), so MOSI
; had ZERO setup to the sampling edge: decodable only by a receiver that
; samples exactly at the edge. The four (SCLK, MOSI) images now sit in
; R0..R3, loaded once, and each bit is
;
;         OUT  leading image      ; the leading edge AND MOSI moves to this bit
;         IN   R3, UIO_IN         ; the MISO sample (overwrites the MOSI=1 leading image)
;         OUT  trailing image     ; the sampling edge, MOSI still on this bit
;         LDI  R3, lead-1 image   ; restore the MOSI=1 leading image
;
; so MOSI is stable for the whole half-period (2 cycles) before and
; after every sampling edge, the CPHA=1 data-to-clock timing the
; independent model's own encoder produces. The IN keeps its slot (1
; cycle after the leading edge, as before), so the f_clk/4 claim is
; unchanged: 4 cycles/bit, the sample taken, nothing kept. R3 is the
; only register the IN clobbers and it is restored in the fourth slot.
; The bench grades setup and hold at every sampling edge from the
; captured waveform, and the zero-setup program is kept as a negative
; control (verification/fixtures/spi_mode1_zero_setup.asm, and
; spi_mode3_zero_setup.asm for mode 3).
        LDI   R0, 0x08          ; trailing image: SCLK idle, MOSI 0
        LDI   R1, 0x0A          ; trailing image: SCLK idle, MOSI 1
        LDI   R2, 0x00          ; leading image: SCLK active, MOSI 0
        LDI   R3, 0x02          ; leading image: SCLK active, MOSI 1
        OUT   UIO_OUT, R0          ; CS asserted (falls), SCLK still idle, MOSI 0
        WAIT  3                  ; 4 cycles of CS setup (>= half period)
.cyclesec spi_mode3_ceil
        OUT   UIO_OUT, R3          ; bit 0: leading edge, MOSI -> bit 0 (1)
        IN    R3, UIO_IN         ; sample MISO (bit 0; overwrites the MOSI=1 leading image)
        OUT   UIO_OUT, R1          ; trailing edge (sampling edge), MOSI holds bit 0 (1)
        LDI   R3, 0x02          ; restore the MOSI=1 leading image
        OUT   UIO_OUT, R2          ; bit 1: leading edge, MOSI -> bit 1 (0)
        IN    R3, UIO_IN         ; sample MISO (bit 1; overwrites the MOSI=1 leading image)
        OUT   UIO_OUT, R0          ; trailing edge (sampling edge), MOSI holds bit 1 (0)
        LDI   R3, 0x02          ; restore the MOSI=1 leading image
        OUT   UIO_OUT, R3          ; bit 2: leading edge, MOSI -> bit 2 (1)
        IN    R3, UIO_IN         ; sample MISO (bit 2; overwrites the MOSI=1 leading image)
        OUT   UIO_OUT, R1          ; trailing edge (sampling edge), MOSI holds bit 2 (1)
        LDI   R3, 0x02          ; restore the MOSI=1 leading image
        OUT   UIO_OUT, R2          ; bit 3: leading edge, MOSI -> bit 3 (0)
        IN    R3, UIO_IN         ; sample MISO (bit 3; overwrites the MOSI=1 leading image)
        OUT   UIO_OUT, R0          ; trailing edge (sampling edge), MOSI holds bit 3 (0)
        LDI   R3, 0x02          ; restore the MOSI=1 leading image
        OUT   UIO_OUT, R2          ; bit 4: leading edge, MOSI -> bit 4 (0)
        IN    R3, UIO_IN         ; sample MISO (bit 4; overwrites the MOSI=1 leading image)
        OUT   UIO_OUT, R0          ; trailing edge (sampling edge), MOSI holds bit 4 (0)
        LDI   R3, 0x02          ; restore the MOSI=1 leading image
        OUT   UIO_OUT, R3          ; bit 5: leading edge, MOSI -> bit 5 (1)
        IN    R3, UIO_IN         ; sample MISO (bit 5; overwrites the MOSI=1 leading image)
        OUT   UIO_OUT, R1          ; trailing edge (sampling edge), MOSI holds bit 5 (1)
        LDI   R3, 0x02          ; restore the MOSI=1 leading image
        OUT   UIO_OUT, R2          ; bit 6: leading edge, MOSI -> bit 6 (0)
        IN    R3, UIO_IN         ; sample MISO (bit 6; overwrites the MOSI=1 leading image)
        OUT   UIO_OUT, R0          ; trailing edge (sampling edge), MOSI holds bit 6 (0)
        LDI   R3, 0x02          ; restore the MOSI=1 leading image
        OUT   UIO_OUT, R3          ; bit 7: leading edge, MOSI -> bit 7 (1)
        IN    R3, UIO_IN         ; sample MISO (bit 7; overwrites the MOSI=1 leading image)
        OUT   UIO_OUT, R1          ; trailing edge (sampling edge), MOSI holds bit 7 (1)
        LDI   R3, 0x02          ; restore the MOSI=1 leading image
.endcyclesec
        WAIT  3                  ; 4 cycles of CS hold (>= half period)
        LDI   R2, 0x09          ; CS released, SCLK idle
        OUT   UIO_OUT, R2          ; CS rises
        WAIT  31                 ; 32 cycles between bursts

; ------------------------------------------- burst 2: functional rate
; 10 cycles/bit (OUTs 5 cycles apart): the same full-duplex shape plus
; MISO extraction and assembly -- R0 accumulates the received byte,
; MSB first, and is echoed on uo_out after CS releases. MISO is uio
; bit 2, so the isolated bit is shifted right twice (one SHF in each
; half-period) before it is ORed in at bit 0.
;
; MOSI placement (issue #679): the data edge carries the bit and the
; sampling edge holds it, as in the ceiling burst. Each bit's two OUTs
; write the (SCLK, MOSI) images of THIS bit -- the leading image
; SCLK-active|MOSI-bit and the trailing image SCLK-idle|MOSI-bit --
; each loaded by the LDI in the slot before it; the bit's data moves at
; the data edge and stays through the sampling edge, so MOSI is stable
; for the whole 5-cycle half-period on either side of every sampling
; edge (the bench grades it with the same grade as the ceiling burst,
; minimum 5 cycles). The earlier form wrote the sampling edge's image
; with the data bit and the other edge's image with MOSI low: zero
; setup at every 1 bit. Every OUT is at its original cycle.
;
; IN placement (issue #309, DR 0021 open item 1): in a CPHA=1 mode the
; leading edge is where the peripheral LAUNCHES MISO and the trailing
; edge is where it is SAMPLED. The IN is therefore instruction 5 of the
; 10-instruction bit -- immediately before the trailing OUT (instruction
; 6), 4 core cycles after the launch edge -- not instruction 2, 1 cycle
; after it. The extraction (AND, SHF, SHF) follows the trailing edge and
; the previous bit's SHF R0 / OR fill the slots after the leading edge, so
; the accumulation lags the sample by one bit; bit 7's SHF R0 / OR run
; after the section, inside the CS-hold cycles. Every OUT is at its
; original cycle.
        LDI   R2, 0x08          ; CS asserted, SCLK still idle
        OUT   UIO_OUT, R2          ; CS falls
        WAIT  3                  ; 4 cycles of CS setup
        LDI   R0, 0x00            ; RX accumulator, cleared
        LDI   R1, 0x04            ; MISO mask (uio_in bit 2)
        LDI   R2, 0x00          ; leading image for bit 0 (MOSI -> bit 0)
.cyclesec spi_mode3_func
        OUT   UIO_OUT, R2         ; leading edge, MOSI -> bit 0 (0)
        LDI   R3, 0x00            ; nothing received yet: clear the MISO register
        NOP                       ; (slot of the previous bit's SHF R0 / OR)
        LDI   R2, 0x08          ; trailing image (bit 0, MOSI held)
        IN    R3, UIO_IN        ; sample MISO (bit 0), 4 cycles after the leading edge
        OUT   UIO_OUT, R2         ; trailing edge (sampling edge), MOSI holds bit 0 (0)
        AND   R3, R1            ; isolate MISO bit (uio bit 2)
        SHF   R3, RIGHT         ; MISO bit -> bit 1
        SHF   R3, RIGHT         ; MISO bit -> bit 0
        LDI   R2, 0x00          ; leading image: MOSI -> bit 1
        OUT   UIO_OUT, R2         ; leading edge, MOSI -> bit 1 (0)
        SHF   R0, LEFT          ; RX accumulator <<= 1 (bit 0's turn)
        OR    R0, R3            ; RX accumulator |= MISO bit 0
        LDI   R2, 0x08          ; trailing image (bit 1, MOSI held)
        IN    R3, UIO_IN        ; sample MISO (bit 1), 4 cycles after the leading edge
        OUT   UIO_OUT, R2         ; trailing edge (sampling edge), MOSI holds bit 1 (0)
        AND   R3, R1            ; isolate MISO bit (uio bit 2)
        SHF   R3, RIGHT         ; MISO bit -> bit 1
        SHF   R3, RIGHT         ; MISO bit -> bit 0
        LDI   R2, 0x02          ; leading image: MOSI -> bit 2
        OUT   UIO_OUT, R2         ; leading edge, MOSI -> bit 2 (1)
        SHF   R0, LEFT          ; RX accumulator <<= 1 (bit 1's turn)
        OR    R0, R3            ; RX accumulator |= MISO bit 1
        LDI   R2, 0x0A          ; trailing image (bit 2, MOSI held)
        IN    R3, UIO_IN        ; sample MISO (bit 2), 4 cycles after the leading edge
        OUT   UIO_OUT, R2         ; trailing edge (sampling edge), MOSI holds bit 2 (1)
        AND   R3, R1            ; isolate MISO bit (uio bit 2)
        SHF   R3, RIGHT         ; MISO bit -> bit 1
        SHF   R3, RIGHT         ; MISO bit -> bit 0
        LDI   R2, 0x02          ; leading image: MOSI -> bit 3
        OUT   UIO_OUT, R2         ; leading edge, MOSI -> bit 3 (1)
        SHF   R0, LEFT          ; RX accumulator <<= 1 (bit 2's turn)
        OR    R0, R3            ; RX accumulator |= MISO bit 2
        LDI   R2, 0x0A          ; trailing image (bit 3, MOSI held)
        IN    R3, UIO_IN        ; sample MISO (bit 3), 4 cycles after the leading edge
        OUT   UIO_OUT, R2         ; trailing edge (sampling edge), MOSI holds bit 3 (1)
        AND   R3, R1            ; isolate MISO bit (uio bit 2)
        SHF   R3, RIGHT         ; MISO bit -> bit 1
        SHF   R3, RIGHT         ; MISO bit -> bit 0
        LDI   R2, 0x02          ; leading image: MOSI -> bit 4
        OUT   UIO_OUT, R2         ; leading edge, MOSI -> bit 4 (1)
        SHF   R0, LEFT          ; RX accumulator <<= 1 (bit 3's turn)
        OR    R0, R3            ; RX accumulator |= MISO bit 3
        LDI   R2, 0x0A          ; trailing image (bit 4, MOSI held)
        IN    R3, UIO_IN        ; sample MISO (bit 4), 4 cycles after the leading edge
        OUT   UIO_OUT, R2         ; trailing edge (sampling edge), MOSI holds bit 4 (1)
        AND   R3, R1            ; isolate MISO bit (uio bit 2)
        SHF   R3, RIGHT         ; MISO bit -> bit 1
        SHF   R3, RIGHT         ; MISO bit -> bit 0
        LDI   R2, 0x02          ; leading image: MOSI -> bit 5
        OUT   UIO_OUT, R2         ; leading edge, MOSI -> bit 5 (1)
        SHF   R0, LEFT          ; RX accumulator <<= 1 (bit 4's turn)
        OR    R0, R3            ; RX accumulator |= MISO bit 4
        LDI   R2, 0x0A          ; trailing image (bit 5, MOSI held)
        IN    R3, UIO_IN        ; sample MISO (bit 5), 4 cycles after the leading edge
        OUT   UIO_OUT, R2         ; trailing edge (sampling edge), MOSI holds bit 5 (1)
        AND   R3, R1            ; isolate MISO bit (uio bit 2)
        SHF   R3, RIGHT         ; MISO bit -> bit 1
        SHF   R3, RIGHT         ; MISO bit -> bit 0
        LDI   R2, 0x00          ; leading image: MOSI -> bit 6
        OUT   UIO_OUT, R2         ; leading edge, MOSI -> bit 6 (0)
        SHF   R0, LEFT          ; RX accumulator <<= 1 (bit 5's turn)
        OR    R0, R3            ; RX accumulator |= MISO bit 5
        LDI   R2, 0x08          ; trailing image (bit 6, MOSI held)
        IN    R3, UIO_IN        ; sample MISO (bit 6), 4 cycles after the leading edge
        OUT   UIO_OUT, R2         ; trailing edge (sampling edge), MOSI holds bit 6 (0)
        AND   R3, R1            ; isolate MISO bit (uio bit 2)
        SHF   R3, RIGHT         ; MISO bit -> bit 1
        SHF   R3, RIGHT         ; MISO bit -> bit 0
        LDI   R2, 0x00          ; leading image: MOSI -> bit 7
        OUT   UIO_OUT, R2         ; leading edge, MOSI -> bit 7 (0)
        SHF   R0, LEFT          ; RX accumulator <<= 1 (bit 6's turn)
        OR    R0, R3            ; RX accumulator |= MISO bit 6
        LDI   R2, 0x08          ; trailing image (bit 7, MOSI held)
        IN    R3, UIO_IN        ; sample MISO (bit 7), 4 cycles after the leading edge
        OUT   UIO_OUT, R2         ; trailing edge (sampling edge), MOSI holds bit 7 (0)
        AND   R3, R1            ; isolate MISO bit (uio bit 2)
        SHF   R3, RIGHT         ; MISO bit -> bit 1
        SHF   R3, RIGHT         ; MISO bit -> bit 0
        LDI   R2, 0x00          ; leading image (pad, never written)
.endcyclesec
        SHF   R0, LEFT          ; bit 7's turn (completes the RX byte)
        OR    R0, R3            ; RX accumulator |= MISO bit 7
        WAIT  1                  ; 2 more cycles: 4 cycles of CS hold in all
        LDI   R2, 0x09          ; CS released, SCLK idle
        OUT   UIO_OUT, R2          ; CS rises
        OUT   UO_OUT, R0          ; ECHO the assembled RX byte on uo_out[7:0]
        WAIT  4                  ; hold the echo past the bench window
        HALT                   ; freeze the core with the echo held
