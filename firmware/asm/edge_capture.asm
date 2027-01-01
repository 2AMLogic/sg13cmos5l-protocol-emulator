; edge_capture.asm -- record every edge on uio[7:0] into the shared buffer (DR 0037)
;
; Runs on the engine BUF_CFG names as writer. It never drives a pin. Each change
; becomes two words:
;     word 0   cycle counter, low byte in [15:8] and high byte in [7:0]
;     word 1   the pins after the change in [15:8], which pins changed in [7:0]
; The buffer is a ring of 512 edges. The write pointer moves past word 1 last, so
; a reader that sees an even pointer has whole records.
;
; Timing: idle, the pins are sampled every 3 cycles (60 ns at 50 MHz). The next
; sample after a recorded change is 11 cycles (220 ns) after the last. The
; counter is read 4 cycles after the sample. A pulse that comes and goes between
; two samples is not seen.
;
; R0 = pins at the last sample, R1 = pins that changed, R2 = time byte. R3 unused.

        IN   R0, UIO_IN
idle:   IN   R1, UIO_IN
        XOR  R1, R0
        BZ   idle
.cyclesec record
        XOR  R0, R1
        RCTL R2, CYC_LO
        WCTL BUF_HI, R2
        RCTL R2, CYC_HI
        WCTL BUF_LO, R2
        WCTL BUF_HI, R0
        WCTL BUF_LO, R1
        JMP  idle
.endcyclesec
