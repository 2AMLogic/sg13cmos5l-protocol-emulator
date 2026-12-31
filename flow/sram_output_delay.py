#!/usr/bin/env python3
"""Give the simulated SRAM macros their clock-to-output delay from the SDF.

Icarus cannot annotate the vendor SRAM model (its one whole-bus path registers
no per-bit path, and its timed branch reads delayed nets Icarus never drives),
so the post-layout runs use the vendor's functional model. On its own that
model answers in zero time. The layout's SRAM takes at least 2.6 ns, and hold
at the flip-flops it feeds relies on that: with a zero-delay SRAM, read data
can beat the clock to a flip-flop, a failure the chip does not have.

This module closes the gap for every runner that simulates with an SDF:

* `core_model(path)` is the vendor core model with its one output assignment
  replaced by 16 buffers named b0..b15, each with an annotatable path. The
  memory array, its name and everything else are the vendor's.
* `sdf_cells(...)` turns a macro CELL block of the SDF into one CELL per
  buffer, carrying that bit's rise and fall delays unchanged.

The macro's setup and hold checks and pulse widths stay with static timing.
"""
import re
import sys

CORE_FILE = "RM_IHPSG13_1P_core_behavioral_bm_bist.v"
CORE_INSTANCE = "i_SRAM_1P_behavioral_bm_bist"
BUFFER = "pe_sram_dout"
BITS = 16
ASSIGN = re.compile(r"^assign\s+A_DOUT\s*=\s*dr_r\s*;", re.M)
IOPATH = re.compile(r"\(IOPATH\s+A_CLK\s+A_DOUT\[(\d+)\]\s+(\([^()]*\)\s+\([^()]*\))\)")


def core_model(path):
    """The vendor core model's text with annotatable output buffers."""
    text = open(path, encoding="utf-8").read()
    buffers = "\n".join(f"{BUFFER} b{i} (.A(dr_r[{i}]), .X(A_DOUT[{i}]));" for i in range(BITS))
    text, n = ASSIGN.subn(buffers, text)
    if n != 1:
        raise ValueError(f"{path}: expected one 'assign A_DOUT = dr_r;', found {n}")
    return (f"// {CORE_FILE} with its output assignment replaced by annotatable buffers\n"
            f"// (flow/sram_output_delay.py); the SDF supplies their delays.\n{text}\n"
            f"`timescale 1ns/1ps\nmodule {BUFFER} (input wire A, output wire X);\n  buf (X, A);\n"
            "  specify\n    (A => X) = (0, 0);\n  endspecify\nendmodule\n")


def sdf_cells(block, sim_instance):
    """SDF lines for one macro: `block` is its CELL block's lines."""
    delays = {int(bit): value for bit, value in IOPATH.findall("\n".join(block))}
    if sorted(delays) != list(range(BITS)):
        raise ValueError(f"{sim_instance}: the SDF has A_CLK to A_DOUT delays for bits {sorted(delays)}, not 0..{BITS - 1}")
    out = []
    for bit in range(BITS):
        out += [" (CELL", f'  (CELLTYPE "{BUFFER}")', f"  (INSTANCE {sim_instance}.{CORE_INSTANCE}.b{bit})",
                "  (DELAY", "   (ABSOLUTE", f"    (IOPATH A X {delays[bit]})", "   )", "  )", " )"]
    return out


if __name__ == "__main__":
    print(core_model(sys.argv[1]))
