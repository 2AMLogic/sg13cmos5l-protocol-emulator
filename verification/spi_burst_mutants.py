#!/usr/bin/env python3
"""Negative controls for the multi-byte SPI burst (issue #286, target-spec
row 11's multi-byte caveat; issue #674, MOSI setup at the sampling edge):
`test_firmware_spi_burst.py`'s `test_mode0_three_byte_burst_under_one_cs`.

A bench that cannot fail cannot cite its passes. Following
`boot_spi_mutants.py`, this runner copies the sources the bench needs into
a scratch tree, injects ONE defect into the copy of
`firmware/asm/spi_mode0_burst3.asm`, rebuilds the copy's image with
`firmware/tools/asm.py`, and runs the UNMODIFIED bench on it through
`klt functional-verification`, requiring a parsed result with at least one
failed test, including the test meant to catch that defect. `firmware/`,
`rtl/` and `src/` in the repository are never edited. Each substitution
must apply exactly as many times as stated, so a later edit to the
program cannot silently turn a negative control into a second positive
run.

Five defects sit at a byte boundary of the one-CS burst (the place a
bit-banged controller most plausibly loses a bit or the f_clk/4 cadence):
a bit dropped, a bit repeated (at each of the two boundaries), and one
extra cycle of inter-byte gap. The sixth (issue #674) puts one bit's MOSI
change back on the sampling edge -- the zero-setup defect of the pre-#674
program -- with the SCLK cadence, the cycle count and the model's own
decode all intact, so only the bench's MOSI setup/hold grade can catch it.

Usage:
    python3 verification/spi_burst_mutants.py [--out DIR] [--only NAME]

Needs `klt` (with cocotb) and `iverilog` on PATH, like the bench itself.
Runs one simulation at a time. Writes `summary.json` and one directory per
mutant under --out (default: a temporary directory, removed on exit).
Exit 0 = the golden run passed and every mutant was caught as required.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from _mutant_runner import run
ASM = "firmware/asm/spi_mode0_burst3.asm"
REQUEST = "verification/request-firmware-spi-burst.json"

T_BURST = "test_mode0_three_byte_burst_under_one_cs"


def bit_block(byte: int, bit: int, rise: str, mosi: int, fall: str, nxt) -> str:
    """The four source lines of one bit, exactly as the committed program has
    them: `rise`/`fall` are the leading-/trailing-image registers, `mosi` the
    bit and `nxt` the next bit's value (None for the last bit, whose trailing
    edge holds MOSI)."""
    tail = (f"MOSI -> bit {8 * byte + bit + 1} ({nxt})" if nxt is not None
            else "MOSI holds (last bit)")
    return (
        f"        OUT   UIO_OUT, {rise}      ; byte {byte} bit {bit} leading edge (sampling edge), MOSI {mosi}\n"
        f"        IN    R3, UIO_IN       ; byte {byte} bit {bit} sample MISO (overwrites the MOSI=1 image)\n"
        f"        OUT   UIO_OUT, {fall}      ; byte {byte} bit {bit} trailing edge, {tail}\n"
        f"        LDI   R3, 0x0A         ; byte {byte} bit {bit} restore the MOSI=1 leading image\n"
    )


# Images (uio[3]=SCLK, uio[1]=MOSI, CS low): R0 = 0x00 and R1 = 0x02 are the
# trailing images for a next bit of 0 / 1, R2 = 0x08 and R3 = 0x0A the
# leading images for a bit of 0 / 1. 0xA5 = 1010 0101: byte 0 bit 7 is a 1
# (leading image R3); 0x3C = 0011 1100: byte 1 bit 0 is a 0, so byte 0 bit
# 7's trailing edge moves MOSI to 0 (R0); byte 1 bit 7 is a 0 (R2) and byte
# 2 (0xD2) bit 0 is a 1 (R1 on the trailing edge).
B0_LAST = bit_block(0, 7, "R3", 1, "R0", 0)
B1_LAST = bit_block(1, 7, "R2", 0, "R1", 1)
B1_FIRST = bit_block(1, 0, "R2", 0, "R0", 0)
# The same bit holding MOSI high through its trailing edge: byte 1 bit 0's
# leading image (R2, MOSI 0) then moves MOSI on the sampling edge itself.
B0_LAST_SETUP_LOST = B0_LAST.replace(
    f"        OUT   UIO_OUT, R0      ; byte 0 bit 7 trailing edge, MOSI -> bit 8 (0)\n",
    "        OUT   UIO_OUT, R1      ; MUTANT: MOSI stays 1 here and moves on bit 8's sampling edge\n",
)

# (name, what the defect is, [(old, new, count)], tests that must catch it)
MUTANTS = [
    ("drop-bit-at-boundary-0-1",
     "the last bit of byte 0 is not clocked: 23 SCLK periods, every later bit shifts one place",
     [(B0_LAST, "", 1)],
     {T_BURST}),
    ("repeat-bit-at-boundary-0-1",
     "the last bit of byte 0 is clocked twice: 25 SCLK periods, every later bit shifts one place",
     [(B0_LAST, B0_LAST + B0_LAST, 1)],
     {T_BURST}),
    ("drop-bit-at-boundary-1-2",
     "the last bit of byte 1 is not clocked",
     [(B1_LAST, "", 1)],
     {T_BURST}),
    ("repeat-bit-at-boundary-1-2",
     "the last bit of byte 1 is clocked twice",
     [(B1_LAST, B1_LAST + B1_LAST, 1)],
     {T_BURST}),
    ("extra-cycle-between-bytes",
     "one NOP between byte 0 and byte 1: the inter-byte SCLK gap is 3 cycles, not the 2-cycle half-period",
     [(B1_FIRST, "        NOP                     ; MUTANT: one extra cycle at the byte boundary\n" + B1_FIRST, 1)],
     {T_BURST}),
    ("mosi-setup-lost-at-boundary-0-1",
     "byte 0 bit 7's trailing edge keeps MOSI high instead of moving it to byte 1 bit 0 (0): "
     "MOSI changes on byte 1 bit 0's sampling edge (no setup, no hold there -- the pre-#674 defect) "
     "while the cycle count, the SCLK cadence and the model's decode stay intact",
     [(B0_LAST, B0_LAST_SETUP_LOST, 1)],
     {T_BURST}),
]


def rebuild(tree: Path) -> None:
    cmd = [sys.executable, "firmware/tools/asm.py", ASM, "--out-dir", "firmware/build"]
    proc = subprocess.run(cmd, cwd=tree, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"{cmd}: {proc.stderr[-400:]}")


def main(argv=None) -> int:
    return run(__doc__, argv, bench="verification/test_firmware_spi_burst.py", mutants=MUTANTS,
               request=REQUEST, file=ASM, rebuild=rebuild,
               result_message="golden passes and every mutant is caught by a test meant to catch it")


if __name__ == "__main__":
    sys.exit(main())
