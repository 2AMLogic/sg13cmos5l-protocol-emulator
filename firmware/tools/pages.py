#!/usr/bin/env python3
"""Join up to four assembled pages into one engine image (DR 0037).

The PC is 8 bits, so each page is its own `asm.py` program of at most 256
words and branches stay inside it. A program moves between pages with RUN.
This tool adds two spellings to the assembler's language for that, both of
which become plain `LDI`s:

    LDI R0, page(name)      PM_PAGE value that makes the next RUN enter `name`
                            and leaves the data page at 0
    LDI R0, at(name.label)  address of `label` in page `name`

A page is named by its file, without `.asm`. The image is the pages in the
order given; every page but the last is filled to 256 words with HALT.

    python3 firmware/tools/pages.py OUT.hex PAGE0.asm [PAGE1.asm ...] [--check]
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asm  # noqa: E402

PAGE_WORDS = asm.WORD_COUNT
HALT = 0xF000
REF = re.compile(r"\b(page|at)\(\s*([A-Za-z_]\w*)(?:\.([A-Za-z_]\w*))?\s*\)")


def _substitute(text, page, names, labels):
    """Replace page()/at() outside comments. `labels` None means first pass."""
    def value(m, line_no):
        kind, name, label = m.groups()
        if name not in names:
            raise asm.AsmError(line_no, f"{page}: no page named {name!r}")
        if (kind == "at") != (label is not None):
            raise asm.AsmError(line_no, f"{page}: write page(name) or at(name.label)")
        if kind == "page":
            return str(names.index(name) << 4)
        if labels is None:
            return "0"
        if label not in labels[name]:
            raise asm.AsmError(line_no, f"{page}: page {name!r} has no label {label!r}")
        return str(labels[name][label])

    out = []
    for line_no, line in enumerate(text.splitlines(), 1):
        code, sep, comment = line.partition(";")
        out.append(REF.sub(lambda m: value(m, line_no), code) + sep + comment)
    return "\n".join(out) + "\n"


def link(pages):
    """`pages`: [(name, source text)]. Returns (words, {name: asm.Program})."""
    names = [n for n, _ in pages]
    if not 1 <= len(names) <= 4 or len(set(names)) != len(names):
        raise ValueError("one to four pages with different names")

    def assemble(labels):
        return {n: asm.assemble_text(_substitute(t, n, names, labels), n) for n, t in pages}

    programs = assemble(None)
    programs = assemble({n: p.labels for n, p in programs.items()})
    words = []
    for i, n in enumerate(names):
        w = programs[n].words
        words += w + ([HALT] * (PAGE_WORDS - len(w)) if i < len(names) - 1 else [])
    return words, programs


def main(argv):
    check = "--check" in argv
    args = [a for a in argv if a != "--check"]
    if len(args) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out, sources = Path(args[0]), [Path(a) for a in args[1:]]
    try:
        words, programs = link([(p.stem, p.read_text(encoding="utf-8")) for p in sources])
    except (asm.AsmError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    text = "".join(f"{w:04X}\n" for w in words)
    if check:
        if not out.exists() or out.read_text() != text:
            print(f"{out}: does not match its sources", file=sys.stderr)
            return 1
    else:
        out.write_text(text)
    print(f"{out}: " + ", ".join(f"{n} {len(p.words)}" for n, p in programs.items()) + f" words; image {len(words)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
