#!/usr/bin/env python3
"""Join up to four assembled pages into one engine image (DR 0037).

The PC is 8 bits, so each page is its own `asm.py` program of at most 256
words and branches stay inside it. A program moves between pages with RUN.
This tool adds two spellings to the assembler's language for that, both of
which become plain `LDI`s:

    LDI R0, page(name)      PM_PAGE value that makes the next RUN enter `name`
                            and sets the data page to 0
    LDI R0, page(name, 2)   the same with data page 2
    LDI R0, at(name.label)  address of `label` in page `name`

`.equ NAME value` in any page names a number for all of them; `NAME` or
`NAME+3` may then stand where a number does. Labels in any page must have
names distinct from these global constants, and a constant may not be named
like a control register (`RUN`, `run`, ...).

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
REF = re.compile(r"\b(page|at)\(\s*([A-Za-z_]\w*)(?:\.([A-Za-z_]\w*))?\s*(?:,\s*([0-3])\s*)?\)")


EQU = re.compile(r"^\s*\.equ\s+([A-Za-z_]\w*)\s+(\w+)\s*$")


def _constants(pages):
    """All .equ names, and the page texts without those lines."""
    equ, texts = {}, []
    for name, text in pages:
        out = []
        for line_no, line in enumerate(text.splitlines(), 1):
            m = EQU.match(line.partition(";")[0])
            if m:
                if m[1] in equ:
                    raise asm.AsmError(line_no, f"{name}: {m[1]!r} is defined twice")
                if m[1].upper() in asm.CTL_REGS:  # substitution would retarget WCTL/RCTL
                    raise asm.AsmError(line_no, f"{name}: {m[1]!r} is a control register name")
                try:
                    equ[m[1]] = int(m[2], 0)
                except ValueError:
                    raise asm.AsmError(line_no, f"{name}: bad number {m[2]!r}") from None
                line = ""
            out.append(line)
        texts.append("\n".join(out))
    return equ, texts


def _substitute(text, page, names, labels, equ):
    """Replace page(), at() and .equ names outside comments. `labels` None means first pass."""
    named = re.compile(r"\b(" + "|".join(map(re.escape, equ)) + r")\b(?:\+(\d+))?(\s*:)?") if equ else None

    def constant(m, line_no):
        name, offset, colon = m.groups()
        if colon:
            raise asm.AsmError(line_no, f"{page}: label {name!r} is also a global constant")
        return str(equ[name] + int(offset or 0))

    def value(m, line_no):
        kind, name, label, data = m.groups()
        if name not in names:
            raise asm.AsmError(line_no, f"{page}: no page named {name!r}")
        if (kind == "at") != (label is not None) or (kind == "at" and data):
            raise asm.AsmError(line_no, f"{page}: write page(name) or at(name.label)")
        if kind == "page":
            return str(names.index(name) << 4 | int(data or 0))
        if labels is None:
            return "0"
        if label not in labels[name]:
            raise asm.AsmError(line_no, f"{page}: page {name!r} has no label {label!r}")
        return str(labels[name][label])

    out = []
    for line_no, line in enumerate(text.splitlines(), 1):
        code, sep, comment = line.partition(";")
        code = REF.sub(lambda m: value(m, line_no), code)
        if named:
            code = named.sub(lambda m: constant(m, line_no), code)
        out.append(code + sep + comment)
    return "\n".join(out) + "\n"


def _run_entries(programs):
    """Possible RUN destinations, including numeric and computed addresses.

    An immediate load in the same straight-line block can determine the
    destination. A jump into that block can bypass the load, so split at
    ordinary branch targets and at each newly discovered RUN destination.
    """
    entries = [set() for _ in programs]
    branches = [{i.word & 255 for i in p.instructions if i.mnemonic in ("BZ", "BNZ", "JMP")}
                for p in programs]
    while True:
        counts = [len(e) for e in entries]
        for page, program in enumerate(programs):
            regs = [None] * 4
            dest_page = None
            for ins in program.instructions:
                if ins.addr in branches[page] or ins.addr in entries[page]:
                    regs = [None] * 4
                    dest_page = None
                rd = (ins.word >> 10) & 3
                imm = ins.word & 255
                if asm.is_run(ins):
                    pages = range(len(programs)) if dest_page is None else (dest_page,)
                    for dest in pages:
                        if dest < len(programs):
                            if regs[rd] is None:
                                entries[dest].update(range(len(programs[dest].instructions)))
                            else:
                                entries[dest].add(regs[rd])
                elif ins.mnemonic == "WCTL" and imm == asm.CTL_REGS["PM_PAGE"][0]:
                    dest_page = None if regs[rd] is None else (regs[rd] >> 4) & 3
                elif ins.mnemonic == "LDI":
                    regs[rd] = imm
                elif ins.mnemonic == "MOV":
                    regs[rd] = regs[(ins.word >> 8) & 3]
                elif ins.mnemonic in asm.FLAG_SETTING_OPS or ins.mnemonic in ("SHF", "IN", "RCTL"):
                    regs[rd] = None
        if counts == [len(e) for e in entries]:
            return entries


def link(pages):
    """`pages`: [(name, source text)]. Returns (words, {name: asm.Program})."""
    names = [n for n, _ in pages]
    if not 1 <= len(names) <= 4 or len(set(names)) != len(names):
        raise ValueError("one to four pages with different names")

    equ, texts = _constants(pages)

    def assemble(labels):
        return {n: asm.assemble_text(_substitute(t, n, names, labels, equ), n) for n, t in zip(names, texts)}

    programs = assemble(None)
    programs = assemble({n: p.labels for n, p in programs.items()})
    ordered = list(programs.values())
    for program, entries in zip(ordered, _run_entries(ordered)):
        if entries:
            asm.lint_data_dependent_branches(program, entries)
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
    # Advisory: some of these branches are intentional handshakes.
    for source, p in zip(sources, programs.values()):
        for warning in p.warnings:
            print(f"warning: {source}: {warning}", file=sys.stderr)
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
