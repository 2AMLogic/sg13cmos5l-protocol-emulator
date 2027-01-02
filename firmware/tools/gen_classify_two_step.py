#!/usr/bin/env python3
"""Generate the two-step classifier images from
`verification/classifier/two_step_trees.json` (issue #891):
`firmware/asm/two_step/*.asm` and `firmware/two_step/*.hex`.

The code is `gen_classify_roster.CODE` byte for byte; only the tree words
differ.  `step_one` goes in flash slot 1 and `step_two_<family>` in slots
0x20..0x24 (`verification/classifier/two_step.py`).

    python3 firmware/tools/gen_classify_two_step.py            # write
    python3 firmware/tools/gen_classify_two_step.py --check    # exit 1 if stale

Standard library only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "verification"))
sys.path.insert(0, str(ROOT / "firmware" / "tools"))

import gen_classify_roster as one_step  # noqa: E402
from classifier import roster_tree, two_step  # noqa: E402

ASM_DIR = ROOT / "firmware" / "asm" / "two_step"
HEX_DIR = ROOT / "firmware" / "two_step"

HEADER = """\
; {name}.asm -- two-step bus classifier, {role} (issue #891).
;
; GENERATED FILE -- DO NOT EDIT BY HAND.  Re-generate with
;   python3 firmware/tools/gen_classify_two_step.py
; from verification/classifier/two_step_trees.json.
; Host model: verification/classifier/two_step.py.
;
; Engine 1, flash slot {slot}, passive on uio[7:4]: never writes UIO_DIR,
; UIO_OD or UIO_OUT.  Posts one byte to Engine 0's mailbox, mirrors it on
; UO_OUT, halts.  The code is classify_roster.asm's; only the tree differs.
"""


def image_name(family=None) -> str:
    return "step_one" if family is None else "step_two_" + family.replace("-", "_")


def slot(family=None) -> int:
    return 1 if family is None else two_step.FIRST_SLOT + two_step.FAMILIES.index(family)


def render(trees: dict, family=None) -> str:
    base = one_step.code_words()
    if family is None:
        words = two_step.step_one_words(trees["step_one"], base)
        role = "step one (names the family)"
        names = {two_step.step_one_byte(f): f"{f}: load slot 0x{slot(f):02X}" for f in two_step.FAMILIES}
        names[roster_tree.ANSWER_BYTES["unknown"]] = "unknown"
    else:
        words = roster_tree.layout(trees["step_two"][family], base)
        role = f"step two for the {family} family"
        names = roster_tree.BYTE_TO_ANSWER
    if base + len(words) > one_step.MAX_WORDS:
        raise ValueError(f"image is {base} + {len(words)} words; the limit is {one_step.MAX_WORDS}")
    lines = [HEADER.format(name=image_name(family), role=role, slot=slot(family))
             + one_step.CODE.replace("{base:#04x}", f"{base:#04x}")]
    for offset, (right, low) in enumerate(words):
        if right:
            test = (f"min_fp7 >= {low & 0x7F}" if low & 0x80 else
                    f"{roster_tree.FEATURES[low & 0x0F]} >= {(low >> 4) + 1}")
            note = f"{test} ? 0x{right:02X} : next"
        else:
            note = names[low]
        lines.append(f"        .word 0x{(right << 8) | low:04X}           ; 0x{base + offset:02X}  {note}\n")
    return "".join(lines)


def outputs() -> list:
    trees = two_step.load_trees()
    out = []
    for family in (None,) + two_step.FAMILIES:
        text = render(trees, family)
        out.append((ASM_DIR / f"{image_name(family)}.asm", text))
        out.append((HEX_DIR / f"{image_name(family)}.hex", one_step.render_hex(text)))
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if a committed file is stale")
    args = parser.parse_args(argv)
    if args.check:
        stale = [p for p, want in outputs() if not p.exists() or p.read_text(encoding="utf-8") != want]
        for path in stale:
            print(f"gen_classify_two_step: {path.relative_to(ROOT)} is stale", file=sys.stderr)
        if not stale:
            print("gen_classify_two_step: up to date")
        return 1 if stale else 0
    for path, content in outputs():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        if path.suffix == ".hex":
            print(f"wrote {path.relative_to(ROOT)}: {len(content.split())} words")
    return 0


if __name__ == "__main__":
    sys.exit(main())
