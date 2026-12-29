#!/usr/bin/env python3
"""Generate the roster-capable classifier candidate from
`verification/classifier/roster_tree.json` (issue #891):
`firmware/asm/roster/classify_roster.asm` and its program image
`firmware/roster_tree/classify_roster.hex`.

The capture, feature and tree-interpreter code is fixed text below; only the
tree words differ with the model.  `verification/classifier/roster_tree.py`
is the host model of the same program.

The tree is data (`.word` lines, one per node).  `asm.py` has no data
directive, and records pin its hash, so this script assembles the code with
`asm.py` and appends the data words itself.  That is also why both outputs
sit outside `firmware/asm/*.asm` and `firmware/build/`.

    python3 firmware/tools/gen_classify_roster.py            # write
    python3 firmware/tools/gen_classify_roster.py --check    # exit 1 if stale

Standard library only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "verification"))
sys.path.insert(0, str(ROOT / "firmware" / "tools"))

import asm  # noqa: E402
from classifier import roster_tree  # noqa: E402

OUT = ROOT / "firmware" / "asm" / "roster" / "classify_roster.asm"
HEX = ROOT / "firmware" / "roster_tree" / "classify_roster.hex"

#: The image must leave the runtime edge buffer (0xEC..0xFE) and word 0xFF
#: (the flash CRC) alone.
MAX_WORDS = 0xEC

HEADER = """\
; classify_roster.asm -- roster-capable one-step bus classifier (issue #891).
;
; GENERATED FILE -- DO NOT EDIT BY HAND.  Re-generate with
;   python3 firmware/tools/gen_classify_roster.py
; from verification/classifier/roster_tree.json (checked by check_firmware.py).
; Host model: verification/classifier/roster_tree.py.
;
; Engine 1, passive on uio[7:4]: never writes UIO_DIR, UIO_OD or UIO_OUT.
; Posts one answer byte to Engine 0's mailbox, mirrors it on UO_OUT, halts.
; It can answer all 16 roster members and unknown (0xC0). See DR 0037
; for the one-step test of this candidate.
;
; Runtime use of program memory: 0xEC..0xFE hold the edge times, then the
; pulse widths; the high bytes of 0xEC..0xF5 then hold the ten features.
; Code and tree words are never written.
"""

CODE = """
start:
        LDI   R1, 0x00
        WCTL  MBOX_STATUS, R1       ; mailbox destination <- Engine 0
        WCTL  LINE_CFG, R1          ; poll_hi <- 0
        WCTL  CRC_CFG, R1           ; crc_ptr <- 0
        WCTL  CRC_POLY, R1          ; CRC_POLY[0] (active wire mask) <- 0
        IN    R0, UIO_IN            ; initial bus state (edge 7)
        LDI   R2, 0xF0
        AND   R0, R2
        WCTL  CRC_POLY, R0          ; CRC_POLY[1] (init_bus)
        WCTL  CRC_CFG, R1           ; silence budget 0: no time-out yet
        LDI   R1, 0xEC
        WCTL  PM_ADDR, R1
        LDI   R1, 0x00

; ---- capture: classify_rules.asm's poll loop ------------------------------
.cyclesec poll_loop
poll_loop:
        LDI   R3, 0x02
        ADD   R1, R3
        BZ    poll_wrap
        WAIT  2
poll_sample:
        IN    R3, UIO_IN
        AND   R3, R2
        XOR   R3, R0
        BNZ   edge_cand
        JMP   poll_loop             ; 11 cycles per quiet poll
.endcyclesec

poll_wrap:
        RCTL  R3, LINE_CFG
        LDI   R2, 0x01
        ADD   R3, R2
        WCTL  LINE_CFG, R3
        RCTL  R2, CRC_CFG
        SUB   R2, R3
        LDI   R2, 0xF0
        BNZ   poll_sample
        JMP   stage1_done           ; silent for the whole budget

edge_cand:
        IN    R3, UIO_IN            ; confirm 80 ns later
        AND   R3, R2
        MOV   R2, R3
        XOR   R3, R0
        BZ    glitch_rej
        RCTL  R0, LINE_CFG
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R1        ; {poll_hi, poll_lo} -> PM[PM_ADDR++]
        RCTL  R0, CRC_CFG
        WCTL  CRC_CFG, R0           ; rewind crc_ptr, keep the budget
        RCTL  R1, CRC_POLY
        OR    R3, R1
        WCTL  CRC_CFG, R0
        WCTL  CRC_POLY, R3          ; active |= changed wires
        MOV   R0, R2
        RCTL  R3, PM_ADDR
        LDI   R1, 0xFE
        SUB   R1, R3
        BZ    stage1_done           ; 18 edges
        LDI   R1, 0xF4              ; 8th edge: arm the silence limit
        SUB   R3, R1
        BNZ   s1_keep_to
        LDI   R3, 0x7F              ; ~3.58 ms
        WCTL  CRC_CFG, R3
s1_keep_to:
        LDI   R1, 0x00
        WCTL  LINE_CFG, R1
        LDI   R1, 0x02
glitch_rej:
        LDI   R2, 0xF0
        JMP   poll_loop

; ---- pulse widths as fp7, and the shortest -------------------------------
stage1_done:
        RCTL  R1, PM_ADDR
        LDI   R3, 0xFF
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3        ; {0xFF, 0xFF} sentinel
        LDI   R0, 0x7F
        WCTL  LINE_CFG, R0          ; min_fp7
        LDI   R0, 0x00
        WCTL  PM_DATA_HI, R0
        LDI   R3, 0xED
        WCTL  PM_ADDR, R3

norm_min_loop:
        RCTL  R0, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        LDI   R3, 0x80
        AND   R3, R0
        BNZ   min_done
        LDI   R2, 0x00
s2_nloop:
        OR    R0, R0
        BNZ   s2_nshift
        LDI   R3, 0xF0
        AND   R3, R1
        BZ    s2_ndone
s2_nshift:
        SHF   R1, RIGHT
        LDI   R3, 0x08
        ADD   R2, R3
        LDI   R3, 0x01
        AND   R3, R0
        BZ    s2_nhi
        LDI   R3, 0x80
        OR    R1, R3
s2_nhi:
        SHF   R0, RIGHT
        JMP   s2_nloop
s2_ndone:
        ADD   R1, R2                ; fp7
        RCTL  R3, PM_ADDR
        LDI   R2, 0xFF
        ADD   R3, R2
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_LO, R1
        RCTL  R0, LINE_CFG
        SUB   R0, R1
        LDI   R3, 0x80
        AND   R3, R0
        BNZ   min_keep
        LDI   R0, 0x00
min_keep:
        ADD   R0, R1
        WCTL  LINE_CFG, R0
        JMP   norm_min_loop

; ---- histogram: bin m = min((fp7 - min) >> 2, 7) in the HI byte of 0xEC+m --
min_done:
        LDI   R3, 0xEC              ; 0xED.. already have HI = 0; clear 0xEC
        WCTL  PM_ADDR, R3
        LDI   R0, 0x00
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        LDI   R2, 0xED              ; next pulse
hist_loop:
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        LDI   R3, 0x80
        AND   R3, R0
        BNZ   hist_done             ; sentinel
        RCTL  R1, LINE_CFG
        SUB   R0, R1
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        LDI   R3, 0xF8
        AND   R3, R0
        BZ    hist_bin
        LDI   R0, 0x07
hist_bin:
        LDI   R3, 0xEC
        ADD   R0, R3
        WCTL  PM_ADDR, R0
        RCTL  R3, PM_DATA_HI        ; count
        RCTL  R1, PM_DATA_LO        ; keep the low byte (it may be a pulse)
        WCTL  PM_ADDR, R0
        LDI   R0, 0x01
        ADD   R3, R0
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R1
        ADD   R2, R0
        JMP   hist_loop

; ---- feature 8: number of active wires; feature 9: any of them idle high --
hist_done:
        LDI   R0, 0x00
        WCTL  CRC_CFG, R0
        RCTL  R2, CRC_POLY          ; active
        RCTL  R1, CRC_POLY          ; init_bus
        AND   R1, R2
pop_loop:
        OR    R2, R2
        BZ    pop_done
        LDI   R3, 0xF0              ; R2 & (R2 - 0x10): drop one wire
        ADD   R3, R2
        AND   R2, R3
        LDI   R3, 0x01
        ADD   R0, R3
        JMP   pop_loop
pop_done:
        LDI   R3, 0xF4
        WCTL  PM_ADDR, R3
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0        ; PM_ADDR -> 0xF5
        OR    R1, R1
        BZ    idle_store
        LDI   R1, 0x01
idle_store:
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1

; ---- tree interpreter: R1 = node address ----------------------------------
        LDI   R1, {base:#04x}
node:
        WCTL  PM_ADDR, R1
        RCTL  R2, PM_DATA_HI        ; right child, 0 = leaf
        RCTL  R0, PM_DATA_LO        ; answer byte, or the test
        OR    R2, R2
        BZ    commit_ans
        LDI   R3, 0x01
        ADD   R1, R3                ; left child
        LDI   R3, 0x80
        AND   R3, R0
        BZ    count_test
        RCTL  R3, LINE_CFG          ; bit 7 of min - (0x80 | t): min >= t
        SUB   R3, R0
        MOV   R0, R3
        JMP   decide
count_test:
        MOV   R3, R0
        LDI   R0, 0x0F
        AND   R3, R0
        LDI   R0, 0xEC
        ADD   R3, R0                ; feature address
        RCTL  R0, PM_DATA_LO        ; the test byte again (still latched)
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT             ; threshold - 1
        WCTL  PM_ADDR, R3
        RCTL  R3, PM_DATA_HI
        SUB   R0, R3                ; bit 7 of (t - 1) - v: v >= t
decide:
        LDI   R3, 0x80
        AND   R3, R0
        BZ    node
        MOV   R1, R2
        JMP   node

commit_ans:
        WCTL  MBOX_DATA, R0
        OUT   UO_OUT, R0
        HALT

; ---- tree: .word {right child, test or answer} ---------------------------
tree:
"""


def code_words() -> int:
    """Words before the tree."""
    return len(asm.assemble_text(CODE.replace("{base:#04x}", "0x00"), source_name="<code>").words)


def image(text: str) -> list:
    """The program words of a rendered source: the code, then its `.word`s."""
    code, data = [], []
    for line in text.splitlines():
        parts = line.split(";", 1)[0].split()
        if parts and parts[0] == ".word":
            data.append(int(parts[1], 16))
        elif data and parts:
            raise ValueError(f"code after the data words: {line!r}")
        else:
            code.append(line)
    return list(asm.assemble_text("\n".join(code) + "\n", source_name="classify_roster").words) + data


def render_hex(text: str) -> str:
    return "".join(f"{word:04X}\n" for word in image(text))


def render(tree: dict) -> str:
    base = code_words()
    words = roster_tree.layout(tree, base)
    if base + len(words) > MAX_WORDS:
        raise ValueError(f"image is {base} + {len(words)} words; the limit is {MAX_WORDS}")
    missing = roster_tree.missing_answers(words)
    if missing:
        raise ValueError(f"image is missing answers: {', '.join(missing)}")
    lines = [HEADER + CODE.replace("{base:#04x}", f"{base:#04x}")]
    for offset, (right, low) in enumerate(words):
        if right:
            if low & 0x80:
                note = f"min_fp7 >= {low & 0x7F}"
            else:
                note = f"{roster_tree.FEATURES[low & 0x0F]} >= {(low >> 4) + 1}"
            note += f" ? 0x{right:02X} : next"
        else:
            note = roster_tree.BYTE_TO_ANSWER[low]
        lines.append(f"        .word 0x{(right << 8) | low:04X}           ; 0x{base + offset:02X}  {note}\n")
    return "".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if the committed .asm is stale")
    args = parser.parse_args(argv)
    text = render(roster_tree.load_tree())
    outputs = ((OUT, text), (HEX, render_hex(text)))
    if args.check:
        stale = [p for p, want in outputs if not p.exists() or p.read_text(encoding="utf-8") != want]
        for path in stale:
            print(f"gen_classify_roster: {path.relative_to(ROOT)} is stale", file=sys.stderr)
        if not stale:
            print("gen_classify_roster: up to date")
        return 1 if stale else 0
    for path, content in outputs:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} and {HEX.relative_to(ROOT)}: {len(image(text))} words")
    return 0


if __name__ == "__main__":
    sys.exit(main())
