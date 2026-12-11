; nec_ir_rx.asm -- NEC infrared remote-control RECEIVER, firmware on the
; frozen ISA (issue #488, follow-up to the #448 transmitter; catalog #443).
; No RTL change, no hardware assist: the receiver is IN (pin read), WAIT
; (cycle count), the four ALU ops and DR 0012's PM_DATA_* scratch.
;
; What it receives, forever: the demodulated envelope a 38 kHz
; demodulating receiver module (idle HIGH, active LOW) puts on IR_RX =
; ui_in[4] (DR 0010's nec_ir_rx role). A frame is the leader (9 ms mark +
; 4.5 ms space), 32 bits -- address, ~address, command, ~command, least
; significant bit first -- each a 562.5-us-class mark followed by a
; 562.5-us (0) or 1,687.5-us (1) space, and a final mark. A repeat code
; is the leader, a 2.25 ms space and one bit-class mark.
;
; The decoding rule. Every bit is sampled ONCE, mid-space, at a fixed cycle
; offset after the `IN` that observed the bit's mark end:
;   - bit 0 (via `fe`, 5-cycle inner poll / 9-cycle outer wrap every 256th
;     poll -> 0..8 cycles of poll skew): 40,783 cycles (815.66 us at 50 MHz)
;   - bits 1..31 and the 33rd trailing-silence sample (via `wh`, 3-cycle
;     poll -> 0..2 cycles of poll skew): 40,781 cycles (815.62 us at 50 MHz)
;
;   sample LOW  -> the next mark is already running -> the space was
;                  0-class -> the bit is 0
;   sample HIGH -> the space is still running       -> the bit is 1
;
; Why ~815.6 us and not the ~1.1 ms of the issue text. With every width
; at the +-10% edge of the model's TIMING_TOL_PCT windows at once, a 0's
; next mark runs [506.25, 1012.5] us after the mark ends and a 1's space
; runs at least 1518.75 us. A single sample decodes EVERY +-10% frame
; (including any mix of edges) iff it sits inside [618.75, 1012.5] us --
; 1100 us is past 1012.5 and misreads a 0 whose mark and space are both
; -10%, so the acceptance criterion (edges must decode) forces the
; earlier point; 40,781..40,783 cycles (+ poll skew) sit near the midpoint
; of the [30,937.5 .. 50,625]-cycle decision interval, >9,830 cycles inside
; both endpoints.
;
; The other fixed instants (stepped from the observing `IN`, plus poll skew):
;
;   leader width probe   100,000 cycles after a mark STARTS (at `hunt`,
;                        0..2 cycles skew), and ~100,152 cycles (78 x 1,284)
;                        at `fe` (first-data-mark wait, 0..516 cycles `fb`
;                        skew): LOW = the mark is still running = leader-
;                        class (a bit mark ends by 61,875; a leader runs at
;                        least 405,000), so `fe` jumps to `cle` to classify
;                        the fresh leader instead of swallowing it as bit 0;
;                        HIGH at `hunt` = bit-class, skip it and keep hunting.
;   leader/repeat split  125,000 cycles after the leader mark ends (0..2
;                        cycles `cle` skew). LOW = a bit-class mark is
;                        running = the 2.25 ms repeat space just ended
;                        (every +-10% repeat's mark covers 125,000: it
;                        starts by 123,750 and ends at 126,562.5 or later);
;                        HIGH = the 4.5 ms frame space (still >= 202,500).
;   silence check         97,267 cycles after `fe`'s observing `IN` (bit 0
;                        when 1) and 97,265 cycles after `wh`'s observing
;                        `IN` (bits 1..31 when 1, plus the 33rd post-final-
;                        mark check). Every +-10% 1-space's next mark covers
;                        both offsets (starts by 92,812.5, ends at 101,250.0
;                        or later), so LOW = the frame continues; HIGH =
;                        silence -- either a truncated frame or the trailing
;                        silence after the 32nd bit. The check doubles as
;                        the frame's bit counter in disguise (below).
;
; The bit counter is program memory. Each sampled bit is accumulated into
; a byte in R0 (bits enter at bit 7, the accumulator shifts right, the
; first bit lands at bit 0 after 8 shifts -- the uart_rx recipe) and the
; PARTIAL byte is spilled to PM[PM_ADDR] with WCTL PM_DATA_LO (which
; commits {HI, LO} and auto-increments PM_ADDR). Word SCRATCH+7 therefore
; holds the complete address, +15 ~address, +23 command, +31 ~command,
; and after the 32nd bit PM_ADDR = SCRATCH+32. The 33rd sample then runs
; into the trailing silence, reads HIGH, spills word 33 and hits the
; silence check -- which now reads HIGH (silence) and leaves the loop
; through `anom`: if PM_ADDR reads SCRATCH+33 (177) the frame was whole,
; otherwise (a mid-frame silence) it was broken and is discarded. No
; register is spent on counting. Before either spill, the loop checks
; the next PM_ADDR against the exclusive end (177). It starts at 144
; and advances by one per spill, so reaching 177 discards an overlong
; frame before a write can leave words 144..176. Wait for an idle gap
; longer than any bit space before looking for a fresh leader.
;
; Result reporting (the nec_ir_rx_result phase, DR 0010): a valid frame
; writes the ADDRESS byte to uo_out first and the COMMAND byte one cycle
; later (97,302 and 97,303 cycles after `wh`'s observing `IN` on the final
; mark end); the last value stays until the next valid frame. A bad
; complement, a repeat code, a truncated frame, a leader-only transmission
; and an overlong frame write NOTHING (discarded at the complement/count
; check, or before entering the loop); a repeat never alters the previous
; result. The two writes are the only OUTs besides the boot-time clear.
;
; The frame is discarded unless addr ^ ~addr == 0xFF AND cmd ^ ~cmd ==
; 0xFF, the model's own complement rule. Divergence, documented (#569):
; the reference model latches a complete frame only when trailing silence
; reaches FRAME_SILENCE_MIN_NS = 4,500,000 ns x 0.90 = 4,050,000 ns
; (4.050 ms, inclusive), whereas this program commits via the 33rd
; sample's 1-space silence check 97,265 cycles (1,945.30 us at 50 MHz,
; plus 0..2 cycles of `wh` poll skew; result writes at 97,302/97,303
; cycles = 1,946.04/1,946.06 us) after the final mark ends -- an artifact
; of reusing the 1-space silence check as frame termination. A frame
; followed by ~1.95..4.050 ms of silence before the next event can
; publish here while remaining unlatched (`complete=True, latched=False`)
; in the model; the bench drives >= 5.0 ms inter-frame gaps.
;
; Registers: R1 = 0x10 (the IR_RX mask on ui_in[4]), R3 = 1 (the loop
; decrement, later reused to hold the command byte), R0 the byte
; accumulator / counter scratch, R2 the delay counter / sample scratch.
; The only pin read is ui_in bit 4; uo_out is written at boot (0) and
; twice per valid frame. No uio pin is touched and no pin-mode register
; is written.
;
; Cycle accounting. Every delay below is a fixed-trip-count loop plus
; pads, stepped from the observing poll's `IN` to the sampling `IN`, so
; every sample instant is data-independent (the poll's granularity is
; the only jitter). WCTL PM_DATA_LO takes 2 cycles (DR 0012) and is
; counted in the silence-check delay.
;
; Lint. The assembler reports seventeen data-dependent-branch warnings:
; twelve pin-handshake / mark-bound branches (sync0, hunt, the width
; probe, cle, the split probe, fb, fe's inner pin poll and outer PM_ADDR
; bound, the silence check, wh, quiet, rep), the mid-space sample branch
; itself (pulse-distance encoding's own data dependence), the scratch-full
; guard and three readback branches (anom's word count and the two
; complement checks). None makes a sample instant depend on frame data
; (DR 0001 'Timing model').

; ------------------------------------------------------------------ setup
        LDI   R1, 0x10        ; the IR_RX mask (ui_in bit 4)
        LDI   R3, 1           ; the loop decrement
        LDI   R0, 0           ;
        OUT   UO_OUT, R0      ; result bus starts at 0
        WCTL  PM_DATA_HI, R0  ; every spill word's high byte latched to 0

; -------------------------------- idle: wait for an idle-high line at boot
sync0:  IN    R2, UI_IN       ; a receiver module idles high
        AND   R2, R1
        BZ    sync0

; ------------------------------------------------- hunt a leader-class mark
; Any mark found while hunting is width-probed 100,000 cycles after its
; start: bit-class marks (which end by 61,875) are skipped and the hunt
; resumes; a leader-class mark (which runs at least 405,000) is still low
; at the probe and is waited out to its end.
hunt:   IN    R2, UI_IN       ; wait for a mark (line low)
        AND   R2, R1
        BNZ   hunt
        LDI   R2, 194         ; 194 x 514 = 99,716
.cyclesec nec_ir_rx_hunt_probe
hw:     WAIT  255             ; 256
        WAIT  255             ; 256
        SUB   R2, R3          ; 1
        BNZ   hw              ; 1   514 per iteration
.endcyclesec
        WAIT  255             ; 256  pads: 99,720 + 280 = 100,000
        WAIT  23              ; 24   from the observing IN
        IN    R2, UI_IN       ; still low = the mark is leader-class
        AND   R2, R1
        BNZ   hunt            ; already high = bit-class: skip, hunt on

; --------------------- classify the space: a 4.5 ms frame space or a repeat
cle:    IN    R2, UI_IN       ; wait out the leader mark (line high)
        AND   R2, R1
        BZ    cle
        LDI   R2, 243         ; 243 x 514 = 124,902
.cyclesec nec_ir_rx_split_probe
cw:     WAIT  255             ; 256
        WAIT  255             ; 256
        SUB   R2, R3          ; 1
        BNZ   cw              ; 1   514 per iteration
.endcyclesec
        WAIT  92              ; 93   124,907 + 93 = 125,000
        IN    R2, UI_IN       ; low = a bit mark is running = repeat space
        AND   R2, R1
        BZ    rep             ; high = the frame's leader space

; ---------------------------------------------------------- frame: bit 0 on
; Wait for bit 0's mark, bounded to ~4.97 ms after the leader mark ended:
; the leader space is at most 4.95 ms (247,500 cycles), 125,003 of which
; are already spent, and 240 polls at 517 cycles reach 248,566. On timeout
; jump straight to `hunt` (never through `rep`, lest a leader starting in
; the final 514-cycle wait be waited out there).
        LDI   R0, 240
fb:     IN    R2, UI_IN       ; line low = bit 0's mark (or a fresh leader)
        AND   R2, R1
        BZ    fe_init
        WAIT  255             ; 256
        WAIT  255             ; 256   517 cycles per poll
        SUB   R0, R3
        BNZ   fb
        JMP   hunt            ; timed out with line idle: hunt the next leader

; ------------------------------------------------- a repeat: no result write
rep:    IN    R2, UI_IN       ; the repeat's bit mark is running
        AND   R2, R1
        BZ    rep             ; wait it out
        JMP   hunt            ; then hunt the next leader; uo_out untouched

; Wait out bit 0's mark, recognizing a leader-length mark if a leader-only
; transmission was followed immediately (within 4.95 ms) by the next frame's
; 9 ms leader. 78 outer x 256 inner polls (255 x 5 + 9 = 1,284 cycles/outer)
; = 100,152 cycles (~2.003 ms): well past the 61,875-cycle bit-mark ceiling
; and well inside the 405,000-cycle leader-mark floor, so `cle` still sees
; the fresh leader low and classifies its space normally.
fe_init:
        LDI   R0, 78
        WCTL  PM_ADDR, R0
        LDI   R0, 0
fe:     IN    R2, UI_IN       ; wait out bit 0's mark (line high)
        AND   R2, R1
        BNZ   fe_ok
        SUB   R0, R3
        BNZ   fe              ; 5-cycle inner poll (255 of 256)
        RCTL  R2, PM_ADDR
        SUB   R2, R3
        WCTL  PM_ADDR, R2
        BNZ   fe              ; 9-cycle outer wrap on the 256th poll
        JMP   cle             ; still low past ~100,152 cycles: fresh leader
fe_ok:  LDI   R2, 144         ; SCRATCH: the spill region, 33 words (144..176)
        WCTL  PM_ADDR, R2
        LDI   R0, 0           ; byte accumulator, bits enter at bit 7

; ------------------------------------------------------- the 32 bits (x33)
loop:   RCTL  R2, PM_ADDR     ; next spill address, shared by both bit paths
        LDI   R3, 177         ; one past the last scratch word (144 + 33)
        SUB   R2, R3
        LDI   R3, 1           ; restore the decrement (LDI preserves Z)
        BZ    drain           ; scratch full: discard through the inter-frame gap
        LDI   R2, 158         ; 158 x 258 = 40,764
.cyclesec nec_ir_rx_sample_wait
sd:     WAIT  255             ; 256
        SUB   R2, R3          ; 1
        BNZ   sd              ; 1   258 per iteration
.endcyclesec
        WAIT  6               ; 7    sample IN at +40,783 (fe) / +40,781 (wh)
        IN    R2, UI_IN       ; SAMPLE mid-space: low = 0, high = 1
        AND   R2, R1
        BZ    bit0

; bit = 1: enter it at bit 7, spill, then the silence check (+56,484 cycles)
        LDI   R2, 0x80        ; the 1 enters at bit 7 (R2 was 0x10)
        SHF   R0, RIGHT       ; make room at bit 7
        OR    R0, R2          ; the bit enters
        WCTL  PM_DATA_LO, R0  ; spill the partial byte (2 cycles); PM_ADDR++
        LDI   R2, 218         ; 218 x 258 = 56,244
.cyclesec nec_ir_rx_silence_wait
an:     WAIT  255             ; 256
        SUB   R2, R3          ; 1
        BNZ   an              ; 1   258 per iteration
.endcyclesec
        WAIT  230             ; 231  +56,484 after sample IN -> +97,267 (fe) / +97,265 (wh)
        IN    R2, UI_IN       ; high = silence: the frame ended or broke
        AND   R2, R1
        BNZ   anom            ; low = the next mark runs: the frame lives
wh:     IN    R2, UI_IN       ; wait out the running mark (line high)
        AND   R2, R1
        BZ    wh
        JMP   loop

; bit = 0: the sample sat inside the next mark; enter the 0 and wait it out
bit0:   SHF   R0, RIGHT       ; make room; the 0 enters as nothing
        WCTL  PM_DATA_LO, R0  ; spill the partial byte; PM_ADDR++
        JMP   wh              ; wait out the same running mark as on the 1 path

; The rest of an overlong frame can still contain ordinary bit marks.
; Require 200 consecutive high polls spaced 517 cycles apart: ~2.068 ms
; at 50 MHz, longer than the longest legal bit space (1.85625 ms) and
; shorter than the model's minimum inter-frame silence (4.050 ms).
drain:  LDI   R0, 200
quiet:  IN    R2, UI_IN
        AND   R2, R1
        BZ    drain           ; another mark resets the idle timer
        WAIT  255
        WAIT  255
        SUB   R0, R3
        BNZ   quiet
        JMP   hunt

; ------------------------------------------- frame end: count, check, report
anom:   RCTL  R2, PM_ADDR     ; SCRATCH + words spilled (33 = whole frame)
        LDI   R1, 177         ; SCRATCH + 33 (144 + 33)
        SUB   R2, R1
        BNZ   resync          ; broken frame: discard, write nothing
        LDI   R2, 151         ; SCRATCH + 7: the address byte
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R0, PM_DATA_LO  ; R0 = addr
        LDI   R2, 159         ; SCRATCH + 15: the inverted address byte
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        RCTL  R2, PM_DATA_LO  ; R2 = ~addr
        MOV   R1, R0          ; R1 = addr (kept for the result write)
        XOR   R0, R2          ; addr ^ ~addr
        LDI   R2, 0xFF
        XOR   R0, R2          ; zero iff the pair is complementary
        BNZ   resync          ; bad complement: discard, write nothing
        LDI   R2, 167         ; SCRATCH + 23: the command byte
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R0, PM_DATA_LO  ; R0 = cmd
        LDI   R2, 175         ; SCRATCH + 31: the inverted command byte
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        RCTL  R2, PM_DATA_LO  ; R2 = ~cmd
        MOV   R3, R0          ; R3 = cmd (kept for the result write)
        XOR   R0, R2
        LDI   R2, 0xFF
        XOR   R0, R2
        BNZ   resync          ; bad complement: discard, write nothing
        OUT   UO_OUT, R1      ; RESULT write 1: the ADDRESS byte
        OUT   UO_OUT, R3      ; RESULT write 2: the COMMAND byte
        JMP   resync

; The discard/report paths above leave R1 and R3 holding readback
; scratch (SCRATCH+33, the address/command bytes); hunt's polls and delay
; loops need the mask and the unit decrement back before they run.
resync: LDI   R1, 0x10
        LDI   R3, 1
        JMP   hunt
