; spi_mode0_burst3.asm -- bit-banged SPI controller, mode 0 (CPOL=0,
; CPHA=0), THREE bytes clocked under ONE chip-select assertion
; (issue #286; the multi-byte-burst caveat of target-spec row 11).
;
; Every other committed SPI program clocks one byte per CS-low window.
; Real peripherals (flash reads, ADCs, displays) clock several bytes
; under one CS, and the byte boundary is where a bit-banged controller
; most plausibly loses the f_clk/4 cadence (reloading the MOSI byte, loop
; overhead). This program is the byte-boundary evidence, core alone: no
; peripheral hardware, the ISA only.
;
; Pin map, setup and idle/CS framing are spi_mode0.asm's (DR 0010 SPI Pmod
; plan: uio[0]=CS, uio[1]=MOSI, uio[2]=MISO, uio[3]=SCLK).
;
; Straight-line, NOT a loop (decision, issue #286). At the 4 cycle/bit
; ceiling each bit is exactly four 1-cycle instructions, and a loop would
; need a per-bit MOSI-bit extraction, a counter and a branch, none of
; which fits the budget (spi_mode0.asm's functional burst needs 10). The
; byte reload costs ZERO extra cycles: the SCLK half-period across a byte
; boundary is the same 2 cycles as inside a byte. The bench MEASURES that
; from the captured edges rather than assuming it
; (verification/test_firmware_spi_burst.py).
;
; MOSI changes on the TRAILING edge, never on the sampling edge (issue
; #674). In CPHA=0 a receiver samples MOSI on the leading (rising) edge
; and needs the data stable for some setup time before it and some hold
; time after it. The first form of this program raised SCLK and moved
; MOSI in the same OUT (LDI image / OUT leading / IN / OUT trailing), so
; MOSI had ZERO setup to the sampling edge: decodable only by a receiver
; that samples exactly at the edge. The four (SCLK, MOSI) images now sit
; in R0..R3, loaded once, and each bit is
;
;         OUT  leading image     ; SCLK rises onto MOSI set one trailing edge ago
;         IN   R3, UIO_IN        ; the MISO sample (overwrites the MOSI=1 image)
;         OUT  trailing image    ; SCLK falls AND MOSI moves to the next bit
;         LDI  R3, 0x0A          ; restore the MOSI=1 leading image
;
; so MOSI changes at the trailing edge and is stable for the whole
; half-period (2 cycles) before and after every sampling edge, which is
; the CPHA=0 data-to-clock timing the independent model's own encoder
; produces. The IN keeps its slot (1 cycle after the leading edge, as
; before), so the f_clk/4 ceiling claim is unchanged: 4 cycles/bit, the
; sample taken, nothing kept. R3 is the only register the IN clobbers
; and it is restored in the fourth slot, so the leading image is in place
; whenever the next bit needs it. The bench grades setup and hold at
; every sampling edge from the captured waveform, and the zero-setup
; program is kept as a negative control
; (verification/fixtures/spi_mode0_burst3_zero_setup.asm).
;
; MOSI bytes 0xA5, 0x3C, 0xD2 (distinct); the bench peripheral drives
; MISO bytes 0xC3, 0x5A, 0x96. MISO is sampled (IN) every bit; at this
; rate there is no room to extract it, so the received bits are judged
; from the pins by the independent model, not echoed on uo_out.
; 3 x 32 = 96 burst cycles in one .cyclesec section.

; ---------------------------------------------------------------- setup
        LDI   R2, 0x01          ; CS released, SCLK at CPOL idle
        OUT   UIO_OUT, R2       ; the idle image, BEFORE the drivers are on
        LDI   R3, 0x0B          ; CS|MOSI|SCLK: the pins this program drives
        WCTL  UIO_DIR, R3       ; DR 0012: push-pull on uio[0], uio[1], uio[3]
        WAIT  13                ; 16 cycles of driven idle before the burst

; ------------------------------------------- one CS window, three bytes
        LDI   R0, 0x00          ; trailing image: SCLK low, MOSI 0
        LDI   R1, 0x02          ; trailing image: SCLK low, MOSI 1
        LDI   R2, 0x08          ; leading image: SCLK high, MOSI 0
        LDI   R3, 0x0A          ; leading image: SCLK high, MOSI 1
        OUT   UIO_OUT, R0       ; CS asserted (falls), SCLK still idle
        OUT   UIO_OUT, R1       ; MOSI -> byte 0 bit 0 (1) while SCLK is idle
        WAIT  3                 ; 4 cycles of CS setup (>= half period)
.cyclesec spi_mode0_burst3
        OUT   UIO_OUT, R3      ; byte 0 bit 0 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 0 bit 0 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 0 bit 0 trailing edge, MOSI -> bit 1 (0)
        LDI   R3, 0x0A         ; byte 0 bit 0 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 0 bit 1 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 0 bit 1 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R1      ; byte 0 bit 1 trailing edge, MOSI -> bit 2 (1)
        LDI   R3, 0x0A         ; byte 0 bit 1 restore the MOSI=1 leading image
        OUT   UIO_OUT, R3      ; byte 0 bit 2 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 0 bit 2 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 0 bit 2 trailing edge, MOSI -> bit 3 (0)
        LDI   R3, 0x0A         ; byte 0 bit 2 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 0 bit 3 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 0 bit 3 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 0 bit 3 trailing edge, MOSI -> bit 4 (0)
        LDI   R3, 0x0A         ; byte 0 bit 3 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 0 bit 4 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 0 bit 4 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R1      ; byte 0 bit 4 trailing edge, MOSI -> bit 5 (1)
        LDI   R3, 0x0A         ; byte 0 bit 4 restore the MOSI=1 leading image
        OUT   UIO_OUT, R3      ; byte 0 bit 5 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 0 bit 5 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 0 bit 5 trailing edge, MOSI -> bit 6 (0)
        LDI   R3, 0x0A         ; byte 0 bit 5 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 0 bit 6 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 0 bit 6 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R1      ; byte 0 bit 6 trailing edge, MOSI -> bit 7 (1)
        LDI   R3, 0x0A         ; byte 0 bit 6 restore the MOSI=1 leading image
        OUT   UIO_OUT, R3      ; byte 0 bit 7 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 0 bit 7 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 0 bit 7 trailing edge, MOSI -> bit 8 (0)
        LDI   R3, 0x0A         ; byte 0 bit 7 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 1 bit 0 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 1 bit 0 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 1 bit 0 trailing edge, MOSI -> bit 9 (0)
        LDI   R3, 0x0A         ; byte 1 bit 0 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 1 bit 1 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 1 bit 1 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R1      ; byte 1 bit 1 trailing edge, MOSI -> bit 10 (1)
        LDI   R3, 0x0A         ; byte 1 bit 1 restore the MOSI=1 leading image
        OUT   UIO_OUT, R3      ; byte 1 bit 2 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 1 bit 2 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R1      ; byte 1 bit 2 trailing edge, MOSI -> bit 11 (1)
        LDI   R3, 0x0A         ; byte 1 bit 2 restore the MOSI=1 leading image
        OUT   UIO_OUT, R3      ; byte 1 bit 3 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 1 bit 3 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R1      ; byte 1 bit 3 trailing edge, MOSI -> bit 12 (1)
        LDI   R3, 0x0A         ; byte 1 bit 3 restore the MOSI=1 leading image
        OUT   UIO_OUT, R3      ; byte 1 bit 4 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 1 bit 4 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R1      ; byte 1 bit 4 trailing edge, MOSI -> bit 13 (1)
        LDI   R3, 0x0A         ; byte 1 bit 4 restore the MOSI=1 leading image
        OUT   UIO_OUT, R3      ; byte 1 bit 5 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 1 bit 5 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 1 bit 5 trailing edge, MOSI -> bit 14 (0)
        LDI   R3, 0x0A         ; byte 1 bit 5 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 1 bit 6 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 1 bit 6 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 1 bit 6 trailing edge, MOSI -> bit 15 (0)
        LDI   R3, 0x0A         ; byte 1 bit 6 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 1 bit 7 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 1 bit 7 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R1      ; byte 1 bit 7 trailing edge, MOSI -> bit 16 (1)
        LDI   R3, 0x0A         ; byte 1 bit 7 restore the MOSI=1 leading image
        OUT   UIO_OUT, R3      ; byte 2 bit 0 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 2 bit 0 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R1      ; byte 2 bit 0 trailing edge, MOSI -> bit 17 (1)
        LDI   R3, 0x0A         ; byte 2 bit 0 restore the MOSI=1 leading image
        OUT   UIO_OUT, R3      ; byte 2 bit 1 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 2 bit 1 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 2 bit 1 trailing edge, MOSI -> bit 18 (0)
        LDI   R3, 0x0A         ; byte 2 bit 1 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 2 bit 2 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 2 bit 2 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R1      ; byte 2 bit 2 trailing edge, MOSI -> bit 19 (1)
        LDI   R3, 0x0A         ; byte 2 bit 2 restore the MOSI=1 leading image
        OUT   UIO_OUT, R3      ; byte 2 bit 3 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 2 bit 3 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 2 bit 3 trailing edge, MOSI -> bit 20 (0)
        LDI   R3, 0x0A         ; byte 2 bit 3 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 2 bit 4 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 2 bit 4 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 2 bit 4 trailing edge, MOSI -> bit 21 (0)
        LDI   R3, 0x0A         ; byte 2 bit 4 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 2 bit 5 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 2 bit 5 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R1      ; byte 2 bit 5 trailing edge, MOSI -> bit 22 (1)
        LDI   R3, 0x0A         ; byte 2 bit 5 restore the MOSI=1 leading image
        OUT   UIO_OUT, R3      ; byte 2 bit 6 leading edge (sampling edge), MOSI 1
        IN    R3, UIO_IN       ; byte 2 bit 6 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 2 bit 6 trailing edge, MOSI -> bit 23 (0)
        LDI   R3, 0x0A         ; byte 2 bit 6 restore the MOSI=1 leading image
        OUT   UIO_OUT, R2      ; byte 2 bit 7 leading edge (sampling edge), MOSI 0
        IN    R3, UIO_IN       ; byte 2 bit 7 sample MISO (overwrites the MOSI=1 image)
        OUT   UIO_OUT, R0      ; byte 2 bit 7 trailing edge, MOSI holds (last bit)
        LDI   R3, 0x0A         ; byte 2 bit 7 restore the MOSI=1 leading image
.endcyclesec
        WAIT  3                 ; 4 cycles of CS hold (>= half period)
        LDI   R2, 0x01          ; CS released, SCLK idle
        OUT   UIO_OUT, R2       ; CS rises
        WAIT  4                 ; hold past the bench window
        HALT                    ; freeze the core
