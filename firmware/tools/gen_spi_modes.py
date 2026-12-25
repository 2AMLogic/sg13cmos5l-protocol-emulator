#!/usr/bin/env python3
"""Generator for the four `spi_mode{0..3}.asm` programs (issue #319).

The committed `.asm` files under `firmware/asm/` are the evidence (DR 0003);
this script is how they were written, kept so the four (CPOL, CPHA)
variants provably share one instruction stream and differ only in the SCLK
idle bit of the `LDI` images (CPOL) and in which half-period carries the data
edge (CPHA). It does not run in the verification flow.

    python3 firmware/tools/gen_spi_modes.py            # (re)write the four files
    python3 firmware/tools/gen_spi_modes.py --check    # exit 1 on drift

Pin map (uio): CS = bit 0, MOSI = bit 1, MISO = bit 2, SCLK = bit 3.
`spi_mode0_burst3.asm` has a different structure and is not generated here.

MOSI placement (issues #675 and #679): in every burst of every program MOSI
changes on the DATA edge -- the trailing edge for CPHA=0, the leading edge
for CPHA=1 -- and is held through the sampling edge, so it is stable for the
whole half-period on either side of every sampling edge. That is the
data-to-clock timing the independent model's own transmitter emits. The
earlier forms wrote the data image on the sampling edge; the independent
model decoded them because it reads the post-transition value at the edge's
own timestamp, but the MOSI level stable at each edge read `0x00`. Those
programs are kept byte for byte under `verification/fixtures/` as the
bench's negative controls.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
OUT_DIR = ROOT / "firmware" / "asm"

CS, MOSI, SCLK = 0x01, 0x02, 0x08
CEIL_BYTE = 0xA5   # ceiling-burst MOSI byte
FUNC_BYTE = 0x3C   # functional-burst MOSI byte

HEAD = '''; (issue #72, the SPI third of #23; target-spec rows 1 and 11).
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
'''

HDR_B = ''';
; Every trip count and delay here is an assemble-time literal; the
; program is straight-line (no branches at all), so the assembler's
; TOTAL-CYCLES is the exact execution length and nothing branches on
; pin data (DR 0001 "Timing model").

; ---------------------------------------------------------------- setup
'''

B1_INTRO = '''
; --------------------------------------------- burst 1: ceiling rate
; 4 cycles/bit: OUTs land 2 cycles apart (2-cycle half-periods), the
; IN (MISO sample) rides inside the loop at no timing cost.
'''

# The MOSI placement of the ceiling burst (issues #675 and #679), with the
# edge names filled in per CPHA.
B1_NOTE = ''';
; MOSI changes on the {data} edge, never on the sampling edge (issue
; #{issue}). In CPHA={cpha} a receiver samples MOSI on the {sample}
; edge and needs the data stable for some setup time before it and some
; hold time after it. The first form of this burst {old_form}, so MOSI
; had ZERO setup to the sampling edge: decodable only by a receiver that
; samples exactly at the edge. The four (SCLK, MOSI) images now sit in
; R0..R3, loaded once, and each bit is
;
;         OUT  {lead_img}
;         IN   R3, UIO_IN         ; the MISO sample (overwrites the MOSI=1 leading image)
;         OUT  {trail_img}
;         LDI  R3, lead-1 image   ; restore the MOSI=1 leading image
;
; so MOSI is stable for the whole half-period (2 cycles) before and
; after every sampling edge, the CPHA={cpha} data-to-clock timing the
; independent model's own encoder produces. The IN keeps its slot (1
; cycle after the leading edge, as before), so the f_clk/4 claim is
; unchanged: 4 cycles/bit, the sample taken, nothing kept. R3 is the
; only register the IN clobbers and it is restored in the fourth slot.
; The bench grades setup and hold at every sampling edge from the
; captured waveform, and the zero-setup program is kept as a negative
; control (verification/fixtures/{fixture0}, and
; {fixture1}).
'''


def b1_note(cpha):
    if cpha == 0:
        roles = dict(
            data="trailing", sample="leading", issue="675", cpha=0,
            old_form="raised SCLK and moved MOSI in the same OUT (LDI image /\n; OUT leading / IN / OUT trailing)",
            lead_img="leading image      ; the sampling edge, onto MOSI set one trailing edge ago",
            trail_img="trailing image     ; the trailing edge AND MOSI moves to the next bit",
            fixture0="spi_mode0_zero_setup.asm",
            fixture1="spi_mode2_zero_setup.asm for mode 2",
        )
    else:
        roles = dict(
            data="leading", sample="trailing", issue="679", cpha=1,
            old_form="wrote the data image ON the trailing edge (OUT leading\n; static / IN / OUT trailing data)",
            lead_img="leading image      ; the leading edge AND MOSI moves to this bit",
            trail_img="trailing image     ; the sampling edge, MOSI still on this bit",
            fixture0="spi_mode1_zero_setup.asm",
            fixture1="spi_mode3_zero_setup.asm for mode 3",
        )
    return B1_NOTE.format(**roles)


B2_BANNER = '''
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
'''

# CPHA=1 only: where the IN sits in the functional burst (issue #309).
NOTE = ''';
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
'''

EDGE = {
    0: ("CPHA=0 -> sampling edge is the leading edge.",
        ["This program changes MOSI on the trailing edge and holds it through",
         "the leading edge (the sampling edge for CPHA=0) in both bursts."]),
    1: ("CPHA=1 -> sampling edge is the trailing edge.",
        ["This program changes MOSI on the leading edge and holds it through",
         "the trailing edge (the sampling edge for CPHA=1) in both bursts."]),
}


def hx(v):
    return f"0x{v:02X}"


def bits(byte):
    return [(byte >> (7 - i)) & 1 for i in range(8)]


def build(cpol, cpha):
    n = cpol * 2 + cpha
    name = f"spi_mode{n}"
    idle = cpol * SCLK            # SCLK at its idle level, CS asserted
    active = (1 - cpol) * SCLK    # SCLK at its active level
    out = []

    def a(s=""):
        out.append(s)

    def raw(text):
        out.extend(text.rstrip("\n").split("\n"))

    a(f"; {name}.asm -- bit-banged SPI controller, mode {n} (CPOL={cpol}, CPHA={cpha})")
    raw(HEAD)
    edge, drive = EDGE[cpha]
    a(f";   CPOL={cpol} -> SCLK idles {cpol}; {edge}")
    for d in drive:
        a(f";   {d}")
    raw(HDR_B)
    a(f"        LDI   R2, {hx(idle | CS)}          ; CS released, SCLK at CPOL idle")
    a("        OUT   UIO_OUT, R2       ; the idle image, BEFORE the drivers are on")
    a("        LDI   R3, 0x0B          ; CS|MOSI|SCLK: the pins this program drives")
    a("        WCTL  UIO_DIR, R3       ; DR 0012: push-pull on uio[0], uio[1], uio[3]")
    a("        WAIT  13                 ; 16 cycles of driven idle before the burst")
    raw(B1_INTRO)
    ceil = bits(CEIL_BYTE)
    raw(b1_note(cpha))
    a(f"        LDI   R0, {hx(idle)}          ; trailing image: SCLK idle, MOSI 0")
    a(f"        LDI   R1, {hx(idle | MOSI)}          ; trailing image: SCLK idle, MOSI 1")
    a(f"        LDI   R2, {hx(active)}          ; leading image: SCLK active, MOSI 0")
    a(f"        LDI   R3, {hx(active | MOSI)}          ; leading image: SCLK active, MOSI 1")
    if cpha == 0:
        # The sampling edge is the leading one: MOSI must already be on
        # the bit there, so bit 0 is preloaded while SCLK is idle and
        # every trailing edge moves MOSI to the next bit.
        a("        OUT   UIO_OUT, R0          ; CS asserted (falls), SCLK still idle")
        a(f"        OUT   UIO_OUT, R{ceil[0]}          ; MOSI -> bit 0 ({ceil[0]}) while SCLK is idle")
        a("        WAIT  3                  ; 4 cycles of CS setup after the MOSI preload (>= half period)")
        a(f".cyclesec {name}_ceil")
        for i, m in enumerate(ceil):
            if i < 7:
                fall, tail = ceil[i + 1], f"MOSI -> bit {i + 1} ({ceil[i + 1]})"
            else:
                fall, tail = m, "MOSI holds (last bit)"
            a(f"        OUT   UIO_OUT, R{2 + m}          ; bit {i}: leading edge (sampling edge), MOSI {m}")
            a(f"        IN    R3, UIO_IN         ; sample MISO (bit {i}; overwrites the MOSI=1 leading image)")
            a(f"        OUT   UIO_OUT, R{fall}          ; trailing edge, {tail}")
            a(f"        LDI   R3, {hx(active | MOSI)}          ; restore the MOSI=1 leading image")
    else:
        # Mirrored: the data edge is the leading one, so bit 0 needs no
        # preload; every leading edge moves MOSI to the bit and the
        # trailing (sampling) edge writes the same bit's idle image.
        a("        OUT   UIO_OUT, R0          ; CS asserted (falls), SCLK still idle, MOSI 0")
        a("        WAIT  3                  ; 4 cycles of CS setup (>= half period)")
        a(f".cyclesec {name}_ceil")
        for i, m in enumerate(ceil):
            a(f"        OUT   UIO_OUT, R{2 + m}          ; bit {i}: leading edge, MOSI -> bit {i} ({m})")
            a(f"        IN    R3, UIO_IN         ; sample MISO (bit {i}; overwrites the MOSI=1 leading image)")
            a(f"        OUT   UIO_OUT, R{m}          ; trailing edge (sampling edge), MOSI holds bit {i} ({m})")
            a(f"        LDI   R3, {hx(active | MOSI)}          ; restore the MOSI=1 leading image")
    a(".endcyclesec")
    a("        WAIT  3                  ; 4 cycles of CS hold (>= half period)")
    a(f"        LDI   R2, {hx(idle | CS)}          ; CS released, SCLK idle")
    a("        OUT   UIO_OUT, R2          ; CS rises")
    a("        WAIT  31                 ; 32 cycles between bursts")
    raw(B2_BANNER)
    if cpha == 1:
        raw(NOTE)
    func = bits(FUNC_BYTE)
    ext = ["        AND   R3, R1            ; isolate MISO bit (uio bit 2)",
           "        SHF   R3, RIGHT         ; MISO bit -> bit 1"]
    if cpha == 0:
        a(f"        LDI   R2, {hx(idle)}          ; CS asserted, SCLK still idle")
        a("        OUT   UIO_OUT, R2          ; CS falls")
        a(f"        LDI   R2, {hx(idle | func[0] * MOSI)}          ; MOSI -> bit 0 ({func[0]}) while SCLK is idle")
        a("        OUT   UIO_OUT, R2          ; MOSI preloaded before the first sampling edge")
        a("        WAIT  3                  ; 4 cycles of CS setup after the MOSI preload (>= half period)")
        a("        LDI   R0, 0x00            ; RX accumulator, cleared")
        a("        LDI   R1, 0x04            ; MISO mask (uio_in bit 2)")
        a(f"        LDI   R2, {hx(active | func[0] * MOSI)}          ; leading image for bit 0 (MOSI held)")
        a(f".cyclesec {name}_func")
        for i in range(8):
            a(f"        OUT   UIO_OUT, R2         ; leading edge (sampling edge), MOSI holds bit {i} ({func[i]})")
            a(f"        IN    R3, UIO_IN        ; sample MISO (bit {i})")
            out.extend(ext)
            if i < 7:
                a(f"        LDI   R2, {hx(idle | func[i + 1] * MOSI)}          ; trailing image: MOSI -> bit {i + 1} ({func[i + 1]})")
                a("        OUT   UIO_OUT, R2         ; trailing edge")
            else:
                a(f"        LDI   R2, {hx(idle | func[7] * MOSI)}          ; trailing image: MOSI holds bit 7 ({func[7]})")
                a("        OUT   UIO_OUT, R2         ; trailing edge (last bit)")
            a("        SHF   R3, RIGHT         ; MISO bit -> bit 0")
            a("        SHF   R0, LEFT          ; RX accumulator <<= 1")
            a("        OR    R0, R3            ; RX accumulator |= MISO bit")
            if i < 7:
                a(f"        LDI   R2, {hx(active | func[i + 1] * MOSI)}          ; leading image for bit {i + 1} (MOSI held)")
            else:
                a(f"        LDI   R2, {hx(active)}          ; leading image (pad, never written)")
        a(".endcyclesec")
        a("        WAIT  3                  ; 4 cycles of CS hold")
    else:
        a(f"        LDI   R2, {hx(idle)}          ; CS asserted, SCLK still idle")
        a("        OUT   UIO_OUT, R2          ; CS falls")
        a("        WAIT  3                  ; 4 cycles of CS setup")
        a("        LDI   R0, 0x00            ; RX accumulator, cleared")
        a("        LDI   R1, 0x04            ; MISO mask (uio_in bit 2)")
        a(f"        LDI   R2, {hx(active | func[0] * MOSI)}          ; leading image for bit 0 (MOSI -> bit 0)")
        a(f".cyclesec {name}_func")
        a(f"        OUT   UIO_OUT, R2         ; leading edge, MOSI -> bit 0 ({func[0]})")
        a("        LDI   R3, 0x00            ; nothing received yet: clear the MISO register")
        a("        NOP                       ; (slot of the previous bit's SHF R0 / OR)")
        for i in range(8):
            a(f"        LDI   R2, {hx(idle | func[i] * MOSI)}          ; trailing image (bit {i}, MOSI held)")
            a(f"        IN    R3, UIO_IN        ; sample MISO (bit {i}), 4 cycles after the leading edge")
            a(f"        OUT   UIO_OUT, R2         ; trailing edge (sampling edge), MOSI holds bit {i} ({func[i]})")
            out.extend(ext)
            a("        SHF   R3, RIGHT         ; MISO bit -> bit 0")
            if i < 7:
                a(f"        LDI   R2, {hx(active | func[i + 1] * MOSI)}          ; leading image: MOSI -> bit {i + 1}")
                a(f"        OUT   UIO_OUT, R2         ; leading edge, MOSI -> bit {i + 1} ({func[i + 1]})")
                a(f"        SHF   R0, LEFT          ; RX accumulator <<= 1 (bit {i}'s turn)")
                a(f"        OR    R0, R3            ; RX accumulator |= MISO bit {i}")
            else:
                a(f"        LDI   R2, {hx(active | func[7] * MOSI)}          ; leading image (pad, never written)")
        a(".endcyclesec")
        a("        SHF   R0, LEFT          ; bit 7's turn (completes the RX byte)")
        a("        OR    R0, R3            ; RX accumulator |= MISO bit 7")
        a("        WAIT  1                  ; 2 more cycles: 4 cycles of CS hold in all")
    a(f"        LDI   R2, {hx(idle | CS)}          ; CS released, SCLK idle")
    a("        OUT   UIO_OUT, R2          ; CS rises")
    a("        OUT   UO_OUT, R0          ; ECHO the assembled RX byte on uo_out[7:0]")
    a("        WAIT  4                  ; hold the echo past the bench window")
    a("        HALT                   ; freeze the core with the echo held")
    return name, "\n".join(out) + "\n"


BUS_CS, BUS_MOSI, BUS_MISO, BUS_SCLK = 0x10, 0x20, 0x40, 0x80
BUS_CTL_DIR = BUS_CS | BUS_MOSI | BUS_SCLK  # 0xB0 on DR 0030's bus row


def build_device(cpol, cpha):
    """Build `spi_device_mode{0..3}.asm` for DR 0030's bus row (`uio[4..7]`, issue #893).

    All four modes assemble in 60 words (`<= 256`, `< 0xE7`), loop forever
    (`0 HALT`), wait for `CS` (`uio[4]`) high before accepting a frame, drive
    `MISO` (`uio[6]`, `UIO_DIR = 0x40`) ONLY while `CS` is low, release
    `UIO_DIR = 0x00` immediately when `CS` goes high, and answer each completed
    8-bit MOSI byte with `reply = prev_mosi ^ 0x5A` (seed `0x5A`, persisted
    across `CS` windows in `PM_ADDR`).
    """
    n = cpol * 2 + cpha
    name = f"spi_device_mode{n}"
    mb_ceil = 38 if (cpol == cpha) else 36
    lead_edge = "rising (0 -> 1)" if cpol == 0 else "falling (1 -> 0)"
    trail_edge = "falling (1 -> 0)" if cpol == 0 else "rising (0 -> 1)"
    role_desc = (
        f"leading {lead_edge} samples MOSI, trailing {trail_edge} launches next MISO bit"
        if cpha == 0
        else f"leading {lead_edge} launches MISO bit, trailing {trail_edge} samples MOSI"
    )
    lines = [
        f"; {name}.asm -- bit-banged SPI device responder, mode {n} (CPOL={cpol}, CPHA={cpha})",
        "; BIT-PERIOD-CYCLES 34",
        ";",
        "; Issue #893 (epic #888 phase 2; roster #890): software-polled SPI device",
        "; on DR 0030's lower-row bus pins (uio[4..7]), leaving uio[0..3] free for",
        "; the Engine 0 SPI-flash Pmod:",
        ";   W0 = uio[4] (0x10) = CS   (active-low input)",
        ";   W1 = uio[5] (0x20) = MOSI (input)",
        ";   W2 = uio[6] (0x40) = MISO (tri-state push-pull output: UIO_DIR = 0x40",
        ";                              only while CS is low; UIO_DIR = 0x00 when CS is high)",
        ";   W3 = uio[7] (0x80) = SCLK (input; idles at CPOL)",
        ";",
        f"; Mode {n} (CPOL={cpol}, CPHA={cpha}): SCLK idles {cpol}; {role_desc}.",
        ";",
        "; Stateful reply rule (each byte returned depends on the byte before it):",
        ";   - Initial reply after startup: 0x5A (0x00 ^ 0x5A), stored in PM_ADDR.",
        ";   - After each completed 8-bit MOSI byte `b`, `PM_ADDR <- b ^ 0x5A`.",
        ";   - State carries across CS windows and across consecutive bytes inside",
        ";     a multi-byte CS window; an aborted frame (< 8 SCLK sampling edges",
        ";     before CS rises) jumps to `release_cs` without updating PM_ADDR.",
        ";",
        "; Stated fastest symmetric 50%-duty SCLK rate (measured across all phase",
        "; offsets on the 2-FF-synchronized RTL and cycle-exact ISS):",
        ";   - Single-byte per CS window: 34 core cycles/bit (17 low + 17 high;",
        ";     680 ns period = 1.471 MHz at the unconfirmed 50 MHz nominal clock).",
        ";     32 core cycles/bit (16 + 16) FAILS.",
        f";   - Continuous zero-gap multi-byte per CS window: {mb_ceil} core cycles/bit.",
        ";",
        "; Mid-traffic & mid-byte stop safety:",
        ";   - `wait_cs_hi` holds UIO_DIR = 0x00 until CS is observed high, so",
        ";     starting mid-frame while CS is already low never drives MISO.",
        ";   - Every SCLK edge poll masks UIO_IN with 0x90 (CS | SCLK) and tests",
        ";     `ADD R1, R1; BNZ release_cs` (0x80 + 0x80 == 0x00 mod 256 when CS=0,",
        ";     nonzero 0x20 whenever CS=1), aborting to `release_cs` on CS rise.",
        ";   - DR 0027 secondary-engine stop (`ENG_CTRL = 0`) or chip `rst_n = 0`",
        ";     clears `uio_dir` to 0x00 in hardware on the next clock edge.",
        ";   - All 8 assembler lint warnings are the CS / SCLK pin-handshake polls",
        ";     and the 1-bit MOSI accumulator branch.",
        "",
        "init:",
        "        LDI   R0, 0x5A          ; initial reply seed (0x00 ^ 0x5A)",
        "        WCTL  PM_ADDR, R0       ; persist reply state across CS windows",
        "release_cs:",
        "        LDI   R2, 0x00",
        "        WCTL  UIO_DIR, R2       ; tri-state MISO immediately while CS is high",
        "        OUT   UIO_OUT, R2       ; clear pad latch while released",
        "        LDI   R3, 0x10          ; CS mask (W0 = uio[4])",
        "wait_cs_hi:",
        "        IN    R1, UIO_IN        ; mid-traffic startup guard: wait for CS == 1",
        "        AND   R1, R3",
        "        BZ    wait_cs_hi",
        "        RCTL  R0, PM_ADDR       ; load next reply byte into shift register R0",
        "        LDI   R1, 8",
        "        WCTL  LINE_CFG, R1      ; 7-bit bit counter = 8",
        "        MOV   R2, R0",
        "        SHF   R2, RIGHT         ; R0 MSB (bit 7) -> bit 6 (W2 = MISO)",
        "        LDI   R3, 0x40          ; MISO mask (W2 = uio[6])",
        "        AND   R2, R3",
    ]
    if cpha == 0:
        lines += [
            "        OUT   UIO_OUT, R2       ; preload MISO bit 0 before driver enable",
            "        LDI   R2, 0x10          ; CS mask (W0 = uio[4])",
            "wait_cs_lo:",
            "        IN    R1, UIO_IN        ; wait for CS assertion (1 -> 0)",
            "        AND   R1, R2",
            "        BNZ   wait_cs_lo",
            "        WCTL  UIO_DIR, R3       ; CS is low: enable push-pull MISO driver",
        ]
    else:
        lines += [
            "        LDI   R3, 0x10          ; CS mask (W0 = uio[4])",
            "wait_cs_lo:",
            "        IN    R1, UIO_IN        ; wait for CS assertion (1 -> 0)",
            "        AND   R1, R3",
            "        BNZ   wait_cs_lo",
            "        LDI   R3, 0x40          ; MISO mask (W2 = uio[6])",
            "        WCTL  UIO_DIR, R3       ; CS is low: enable push-pull MISO driver",
        ]

    if cpha == 0:
        if cpol == 0:
            lines += [
                "bit_loop:",
                "        LDI   R3, 0x90          ; CS | SCLK mask (uio[4] | uio[7])",
                f".cyclesec {name}_poll_lead",
                "poll_lead:",
                "        IN    R1, UIO_IN",
                "        MOV   R2, R1",
                "        AND   R1, R3",
                "        BZ    poll_lead",
                "        ADD   R1, R1            ; 0x80 -> 0x00 (CS=0,SCLK=1); CS=1 -> 0x20",
                "        BNZ   release_cs",
                ".endcyclesec",
            ]
        else:
            lines += [
                "bit_loop:",
                "        LDI   R2, 0x90          ; CS | SCLK mask (uio[4] | uio[7])",
                "        LDI   R3, 0x80          ; SCLK idle-high bit",
                f".cyclesec {name}_poll_lead",
                "poll_lead:",
                "        IN    R1, UIO_IN",
                "        AND   R1, R2",
                "        SUB   R1, R3",
                "        BZ    poll_lead",
                "        ADD   R1, R1            ; 0x80 -> 0x00 (CS=0,SCLK=0); CS=1 -> 0x20",
                "        BNZ   release_cs",
                ".endcyclesec",
                "        IN    R2, UIO_IN        ; sample stable MOSI just after falling edge",
            ]
        lines += [
            "        SHF   R0, LEFT",
            "        LDI   R3, 0x20          ; MOSI mask (W1 = uio[5])",
            "        AND   R2, R3",
            "        BZ    mosi_zero",
            "        LDI   R3, 0x01",
            "        OR    R0, R3",
            "mosi_zero:",
            "        RCTL  R1, LINE_CFG",
            "        LDI   R3, 0x01",
            "        SUB   R1, R3",
            "        BZ    byte_done",
            "        WCTL  LINE_CFG, R1",
            "        JMP   prep_miso",
            "byte_done:",
            "        LDI   R3, 0x5A",
            "        XOR   R0, R3",
            "        WCTL  PM_ADDR, R0",
            "        LDI   R1, 8",
            "        WCTL  LINE_CFG, R1",
            "prep_miso:",
            "        MOV   R2, R0",
            "        SHF   R2, RIGHT",
            "        LDI   R3, 0x40          ; MISO mask (W2 = uio[6])",
            "        AND   R2, R3",
        ]
        if cpol == 0:
            lines += [
                f".cyclesec {name}_poll_trail",
                "poll_trail:",
                "        LDI   R3, 0x90          ; CS | SCLK mask",
                "        IN    R1, UIO_IN",
                "        AND   R1, R3",
                "        LDI   R3, 0x80",
                "        SUB   R1, R3",
                "        BZ    poll_trail",
                "        ADD   R1, R1",
                "        BNZ   release_cs",
                ".endcyclesec",
                "        OUT   UIO_OUT, R2       ; launch next MISO bit on trailing edge",
                "        JMP   bit_loop",
            ]
        else:
            lines += [
                "        LDI   R3, 0x90          ; CS | SCLK mask",
                f".cyclesec {name}_poll_trail",
                "poll_trail:",
                "        IN    R1, UIO_IN",
                "        AND   R1, R3",
                "        BZ    poll_trail",
                "        ADD   R1, R1",
                "        BNZ   release_cs",
                ".endcyclesec",
                "        OUT   UIO_OUT, R2       ; launch next MISO bit on trailing edge",
                "        JMP   bit_loop",
            ]
    else:
        if cpol == 0:
            lines += [
                "bit_loop:",
                "        LDI   R3, 0x90          ; CS | SCLK mask (uio[4] | uio[7])",
                f".cyclesec {name}_poll_lead",
                "poll_lead:",
                "        IN    R1, UIO_IN",
                "        AND   R1, R3",
                "        BZ    poll_lead",
                "        ADD   R1, R1",
                "        BNZ   release_cs",
                ".endcyclesec",
                "        OUT   UIO_OUT, R2       ; launch MISO bit on leading edge",
                "        SHF   R0, LEFT",
                "        LDI   R2, 0x90          ; CS | SCLK mask",
                "        LDI   R3, 0x80",
                f".cyclesec {name}_poll_trail",
                "poll_trail:",
                "        IN    R1, UIO_IN",
                "        AND   R1, R2",
                "        SUB   R1, R3",
                "        BZ    poll_trail",
                "        ADD   R1, R1",
                "        BNZ   release_cs",
                ".endcyclesec",
                "        IN    R2, UIO_IN        ; sample stable MOSI on trailing edge",
            ]
        else:
            lines += [
                "bit_loop:",
                f".cyclesec {name}_poll_lead",
                "poll_lead:",
                "        LDI   R3, 0x90          ; CS | SCLK mask (uio[4] | uio[7])",
                "        IN    R1, UIO_IN",
                "        AND   R1, R3",
                "        LDI   R3, 0x80",
                "        SUB   R1, R3",
                "        BZ    poll_lead",
                "        ADD   R1, R1",
                "        BNZ   release_cs",
                ".endcyclesec",
                "        OUT   UIO_OUT, R2       ; launch MISO bit on leading edge",
                "        SHF   R0, LEFT",
                "        LDI   R3, 0x90          ; CS | SCLK mask",
                f".cyclesec {name}_poll_trail",
                "poll_trail:",
                "        IN    R1, UIO_IN",
                "        MOV   R2, R1",
                "        AND   R1, R3",
                "        BZ    poll_trail",
                "        ADD   R1, R1",
                "        BNZ   release_cs",
                ".endcyclesec",
            ]
        lines += [
            "        LDI   R3, 0x20          ; MOSI mask (W1 = uio[5])",
            "        AND   R2, R3",
            "        BZ    mosi_zero",
            "        LDI   R3, 0x01",
            "        OR    R0, R3",
            "mosi_zero:",
            "        RCTL  R1, LINE_CFG",
            "        LDI   R3, 0x01",
            "        SUB   R1, R3",
            "        BZ    byte_done",
            "        WCTL  LINE_CFG, R1",
            "        JMP   prep_miso",
            "byte_done:",
            "        LDI   R3, 0x5A",
            "        XOR   R0, R3",
            "        WCTL  PM_ADDR, R0",
            "        LDI   R1, 8",
            "        WCTL  LINE_CFG, R1",
            "prep_miso:",
            "        MOV   R2, R0",
            "        SHF   R2, RIGHT",
            "        LDI   R3, 0x40          ; MISO mask (W2 = uio[6])",
            "        AND   R2, R3",
            "        JMP   bit_loop",
        ]
    return name, "\n".join(lines) + "\n"


def _emit_wait(out: list[str], cycles: int) -> None:
    if cycles < 0:
        raise ValueError(f"negative wait budget {cycles}")
    rem = cycles
    while rem > 0:
        step = min(rem, 256)
        if step == 1:
            out.append("        NOP")
        else:
            out.append(f"        WAIT  {step - 1}")
        rem -= step


def build_bus_controller(cpol: int, cpha: int, cycles_per_bit: int = 34) -> tuple[str, str]:
    """Build an endless-loop bus-row (`uio[4..7]`) SPI controller for two-chip tests.

    Leaves the committed `firmware/asm/spi_mode{0..3}.asm` files untouched.
    Clocks changing bytes (`tx = (tx + 0x37) & 0xFF` starting at `0xA5`) at
    exact `cycles_per_bit` (even, `>= 28`), holds MOSI stable for a full
    half-period on either side of every sampling edge, and publishes each
    received 8-bit MISO byte on `uo_out[7:0]` after `CS` rises.
    """
    if cycles_per_bit < 28 or (cycles_per_bit % 2) != 0:
        raise ValueError(f"cycles_per_bit must be even and >= 28, got {cycles_per_bit}")
    half = cycles_per_bit // 2
    n = cpol * 2 + cpha
    name = f"spi_bus_controller_mode{n}"
    idle = cpol * BUS_SCLK
    active = (1 - cpol) * BUS_SCLK
    out = [
        f"; {name}.asm -- bus-row (uio[4..7]) endless SPI controller, mode {n}, {cycles_per_bit} cyc/bit",
        "        LDI   R0, 0xA5",
        "        WCTL  PM_ADDR, R0",
        f"        LDI   R2, {hx(idle | BUS_CS)}",
        "        OUT   UIO_OUT, R2",
        f"        LDI   R3, {hx(BUS_CTL_DIR)}",
        "        WCTL  UIO_DIR, R3",
        "        WAIT  15",
        "frame_loop:",
        "        RCTL  R0, PM_ADDR",
    ]
    if cpha == 0:
        out += [
            "        MOV   R2, R0",
            "        SHF   R2, RIGHT",
            "        SHF   R2, RIGHT",
            f"        LDI   R1, {hx(BUS_MOSI)}",
            "        AND   R2, R1",
            f"        LDI   R1, {hx(idle)}",
            "        OR    R2, R1",
            "        OUT   UIO_OUT, R2       ; CS falls, MOSI preloaded to bit 0",
            f"        LDI   R1, {hx(BUS_SCLK)}",
            "        XOR   R2, R1",
        ]
        _emit_wait(out, half - 3)
        for i in range(8):
            if i < 7:
                out += [
                    "        OUT   UIO_OUT, R2       ; leading (sampling) edge",
                    "        IN    R3, UIO_IN        ; sample MISO",
                    "        SHF   R0, LEFT",
                    "        MOV   R2, R0",
                    "        SHF   R2, RIGHT",
                    "        SHF   R2, RIGHT",
                    f"        LDI   R1, {hx(BUS_MOSI)}",
                    "        AND   R2, R1",
                    f"        LDI   R1, {hx(idle)}",
                    "        OR    R2, R1",
                ]
                _emit_wait(out, half - 10)
                out += [
                    "        OUT   UIO_OUT, R2       ; trailing (data) edge",
                    f"        LDI   R1, {hx(BUS_MISO)}",
                    "        AND   R3, R1",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        OR    R0, R3",
                    f"        LDI   R1, {hx(BUS_SCLK)}",
                    "        XOR   R2, R1",
                ]
                _emit_wait(out, half - 12)
            else:
                out += [
                    "        OUT   UIO_OUT, R2       ; bit 7 leading (sampling) edge",
                    "        IN    R3, UIO_IN        ; sample MISO bit 7",
                    "        SHF   R0, LEFT",
                    f"        LDI   R1, {hx(BUS_SCLK)}",
                    "        XOR   R2, R1            ; hold MOSI on bit 7 at trailing edge",
                ]
                _emit_wait(out, half - 5)
                out += [
                    "        OUT   UIO_OUT, R2       ; bit 7 trailing edge",
                    f"        LDI   R1, {hx(BUS_MISO)}",
                    "        AND   R3, R1",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        OR    R0, R3",
                    f"        LDI   R2, {hx(idle | BUS_CS)}",
                ]
                _emit_wait(out, half - 11)
                out.append("        OUT   UIO_OUT, R2       ; CS rises")
    else:
        out += [
            f"        LDI   R2, {hx(idle)}",
            "        OUT   UIO_OUT, R2       ; CS falls, SCLK idle, MOSI 0",
            "        MOV   R2, R0",
            "        SHF   R2, RIGHT",
            "        SHF   R2, RIGHT",
            f"        LDI   R1, {hx(BUS_MOSI)}",
            "        AND   R2, R1",
            f"        LDI   R1, {hx(active)}",
            "        OR    R2, R1",
        ]
        _emit_wait(out, half - 8)
        for i in range(8):
            if i == 0:
                out += [
                    "        OUT   UIO_OUT, R2       ; bit 0 leading (data) edge",
                    f"        LDI   R1, {hx(BUS_SCLK)}",
                    "        XOR   R2, R1",
                ]
                _emit_wait(out, half - 3)
            else:
                out += [
                    "        OUT   UIO_OUT, R2       ; leading (data) edge",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        OR    R0, R3",
                    f"        LDI   R1, {hx(BUS_SCLK)}",
                    "        XOR   R2, R1",
                ]
                _emit_wait(out, half - 8)
            if i < 7:
                out += [
                    "        OUT   UIO_OUT, R2       ; trailing (sampling) edge",
                    "        IN    R3, UIO_IN        ; sample MISO",
                    "        SHF   R0, LEFT",
                    "        MOV   R2, R0",
                    "        SHF   R2, RIGHT",
                    "        SHF   R2, RIGHT",
                    f"        LDI   R1, {hx(BUS_MOSI)}",
                    "        AND   R2, R1",
                    f"        LDI   R1, {hx(active)}",
                    "        OR    R2, R1",
                    f"        LDI   R1, {hx(BUS_MISO)}",
                    "        AND   R3, R1",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                ]
                _emit_wait(out, half - 14)
            else:
                out += [
                    "        OUT   UIO_OUT, R2       ; bit 7 trailing (sampling) edge",
                    "        IN    R3, UIO_IN        ; sample MISO bit 7",
                    "        SHF   R0, LEFT",
                    f"        LDI   R1, {hx(BUS_MISO)}",
                    "        AND   R3, R1",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        SHF   R3, RIGHT",
                    "        OR    R0, R3",
                    f"        LDI   R2, {hx(idle | BUS_CS)}",
                ]
                _emit_wait(out, half - 13)
                out.append("        OUT   UIO_OUT, R2       ; CS rises")

    out += [
        "        OUT   UO_OUT, R0        ; publish assembled MISO byte on uo_out[7:0]",
        "        RCTL  R0, PM_ADDR",
        "        LDI   R1, 0x37",
        "        ADD   R0, R1",
        "        WCTL  PM_ADDR, R0",
        "        WAIT  31",
        "        JMP   frame_loop",
    ]
    return name, "\n".join(out) + "\n"


def main(argv):
    check = "--check" in argv
    drift = False
    for builder in (build, build_device):
        for cpol in (0, 1):
            for cpha in (0, 1):
                name, text = builder(cpol, cpha)
                path = OUT_DIR / f"{name}.asm"
                if check:
                    if not path.exists() or path.read_text() != text:
                        print(f"DRIFT {path}")
                        drift = True
                else:
                    path.write_text(text)
                    print(f"wrote {path}")
    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
