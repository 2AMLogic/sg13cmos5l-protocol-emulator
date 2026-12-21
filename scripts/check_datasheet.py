#!/usr/bin/env python3
"""Drift check: the firmware image tables vs the firmware tree (issues #110, #843).

Fails (exit 1) when either table disagrees with the repository.

`docs/info.md`, "Protocols as firmware": the image table between the
`<!-- firmware-images:begin -->` / `<!-- firmware-images:end -->` markers:

  1. the set of table images must equal the set of `firmware/asm/*.asm`
     stems, and each must have `firmware/build/<stem>.hex` and
     `firmware/build/<stem>.cycles.txt` (and no build artefact may exist
     without a source);
  2. each row's Words / Total cycles must equal the committed
     `<stem>.cycles.txt` header (`WORDS n`, `TOTAL-CYCLES n`);
  3. every relative link in a row (source, bench, record) must resolve to an
     existing file, and the row's source link must point at its own .asm.

`README.md`, "Verified 15-Protocol Catalog" (a submission-facing copy of the
Words column, checked the same way so the two cannot drift apart):

  4. the catalog table (header `| # | Protocol | Firmware Image(s) | Words
     ... |`) must exist;
  5. every `.asm` a row's Firmware Image(s) cell names must have a readable
     `firmware/build/<stem>.cycles.txt` `WORDS n` header;
  6. the row's Words cell must equal those reports: a single count when the
     named images are the same size, otherwise the inclusive `min–max` range.

Only the catalog table is read; other `.asm` mentions in the README are not.
It never rewrites anything. Stdlib only. Same style as the other scripts/
checkers (exit 0 clean, 1 on drift, messages on stderr/stdout).

    python3 scripts/check_datasheet.py [--root DIR]
"""
import argparse
import csv
import re
import sys
from pathlib import Path

BEGIN = "<!-- firmware-images:begin -->"
END = "<!-- firmware-images:end -->"
LINK = re.compile(r"\]\(([^)]+)\)")
IMAGE = re.compile(r"^\|\s*\[`([^`]+)`\]\(([^)]+)\)")
WORDS = re.compile(r"^WORDS (\d+)$", re.M)
PLAIN_ASM = re.compile(r"[A-Za-z0-9_]+\.asm")
CATALOG_HEADER = ("#", "Protocol", "Firmware Image(s)")
RANGE_DASH = "\u2013"


def check_info(root: Path) -> list:
    """Drift errors in docs/info.md's firmware image table (empty = in step)."""
    errs = []
    info = root / "docs" / "info.md"
    if not info.is_file():
        return [f"{info}: missing"]
    text = info.read_text()
    if BEGIN not in text or END not in text or text.index(BEGIN) > text.index(END):
        return [f"{info}: firmware-images begin/end markers missing or misordered"]
    block = text[text.index(BEGIN) + len(BEGIN):text.index(END)]
    rows = {}
    for line in block.splitlines():
        m = IMAGE.match(line.strip())
        if not m:
            continue
        name = m.group(1)
        if name in rows:
            errs.append(f"table: image `{name}` listed more than once")
        rows[name] = (m.group(2), [c.strip() for c in line.strip().strip("|").split("|")], line)

    asm = {p.stem for p in (root / "firmware" / "asm").glob("*.asm")}
    build = root / "firmware" / "build"
    hexes = {p.stem for p in build.glob("*.hex")}
    reports = {p.name[: -len(".cycles.txt")] for p in build.glob("*.cycles.txt")}

    for n in sorted(asm - set(rows)):
        errs.append(f"firmware/asm/{n}.asm is committed but has no row in docs/info.md")
    for n in sorted(set(rows) - asm):
        errs.append(f"docs/info.md lists `{n}` but firmware/asm/{n}.asm does not exist")
    for n in sorted(asm):
        if n not in hexes:
            errs.append(f"firmware/build/{n}.hex missing")
        if n not in reports:
            errs.append(f"firmware/build/{n}.cycles.txt missing")
    for n in sorted((hexes | reports) - asm):
        errs.append(f"firmware/build artefact for `{n}` has no firmware/asm/{n}.asm")

    for n, (src_link, cells, line) in sorted(rows.items()):
        if Path(src_link).name != f"{n}.asm":
            errs.append(f"`{n}`: source link {src_link} does not point at {n}.asm")
        for link in LINK.findall(line):
            if link.startswith(("http://", "https://", "#")):
                continue
            if not (info.parent / link).resolve().is_file():
                errs.append(f"`{n}`: link target {link} does not exist")
        rep = build / f"{n}.cycles.txt"
        if not rep.is_file():
            continue
        words = WORDS.search(rep.read_text())
        total = re.search(r"^TOTAL-CYCLES (\d+)$", rep.read_text(), re.M)
        # cells: image, protocol, rate, words, total cycles, bench, record
        if len(cells) < 7:
            errs.append(f"`{n}`: expected 7 columns, found {len(cells)}")
            continue
        if not words or cells[3] != words.group(1):
            errs.append(f"`{n}`: Words {cells[3]} != cycle report {words and words.group(1)}")
        if not total or cells[4] != total.group(1):
            errs.append(f"`{n}`: Total cycles {cells[4]} != cycle report {total and total.group(1)}")
    return errs


def _cells(line: str) -> list:
    """A markdown table row's cells, each stripped of padding."""
    return [c.strip() for c in line.strip().removeprefix("|").removesuffix("|").split("|")]


def _plain(cell: str) -> str:
    """A cell without its code-span backticks."""
    return cell.strip("`").strip()


def _catalog_header(lines: list) -> list:
    """Line numbers of the firmware catalog's header row."""
    found = []
    for i, line in enumerate(lines):
        if not line.startswith("|"):
            continue
        cells = [_plain(c) for c in _cells(line)]
        if len(cells) >= 4 and tuple(cells[:3]) == CATALOG_HEADER and cells[3].startswith("Words"):
            found.append(i)
    return found


def check_readme(root: Path) -> list:
    """Drift errors in README.md's firmware catalog table (empty = in step)."""
    at = "README.md"
    readme = root / at
    if not readme.is_file():
        return [f"{at}: missing"]
    lines = readme.read_text().splitlines()
    headers = _catalog_header(lines)
    if not headers:
        return [f"{at}: firmware catalog table missing (no header row `| # | Protocol | "
                "Firmware Image(s) | Words ... |`)"]
    errs = []
    if len(headers) > 1:
        errs.append(f"{at}: firmware catalog table header found more than once")
    header = headers[0]
    table = iter(lines[header + 1:])
    delimiter = _cells(next(table, ""))
    if (len(delimiter) != len(_cells(lines[header]))
            or not all(re.fullmatch(r":?-+:?", cell) for cell in delimiter)):
        return errs + [f"{at}: firmware catalog table missing a valid delimiter row after its header"]

    row_count = 0
    for lineno, line in enumerate(table, start=header + 3):
        if "|" not in line:
            break
        cells = _cells(line)
        row = cells[0]
        if not row.isdecimal():
            errs.append(f"{at} line {lineno}: expected a numbered firmware catalog row")
            continue
        row_count += 1
        if len(cells) < 4:
            errs.append(f"{at} catalog row {row}: expected at least 4 columns, found {len(cells)}")
            continue
        try:
            names = next(csv.reader([cells[2]], quotechar="`", skipinitialspace=True, strict=True))
        except csv.Error:
            errs.append(f"{at} catalog row {row}: invalid comma-separated Firmware Image(s) list: {cells[2]}")
            continue
        names = [name.strip() for name in names]
        shorthand = [n for n in names if not PLAIN_ASM.fullmatch(n)]
        if shorthand:
            errs.append(f"{at} catalog row {row}: Firmware Image(s) names "
                        + ", ".join(f"`{n}`" for n in shorthand)
                        + ", which is not a plain `<stem>.asm` basename (one committed image per name)")
            continue
        images = list(dict.fromkeys(n[:-len(".asm")] for n in names))
        if not images:
            errs.append(f"{at} catalog row {row}: no `.asm` image named in the Firmware Image(s) cell")
            continue
        listed = ", ".join(f"`{s}.asm`" for s in images)
        counts = {}
        unreadable = []
        for stem in images:
            rel = f"firmware/build/{stem}.cycles.txt"
            rep = root / rel
            words = WORDS.search(rep.read_text()) if rep.is_file() else None
            if words:
                counts[stem] = int(words.group(1))
            else:
                unreadable.append(f"{rel} missing" if not rep.is_file() else f"{rel} has no `WORDS n` header")
        if unreadable:
            errs.append(f"{at} catalog row {row} ({listed}): unreadable cycle report: "
                        + "; ".join(unreadable))
            continue
        lo, hi = min(counts.values()), max(counts.values())
        expected = str(lo) if lo == hi else f"{lo}{RANGE_DASH}{hi}"
        if _plain(cells[3]) != expected:
            detail = "" if len(counts) == 1 else " (" + ", ".join(f"{s} {c}" for s, c in counts.items()) + ")"
            errs.append(f"{at} catalog row {row} ({listed}): Words `{_plain(cells[3])}` != committed "
                        f"reports `{expected}`{detail}")
    if not row_count:
        errs.append(f"{at}: firmware catalog table has no data rows")
    return errs


def check(root: Path) -> list:
    """Return a list of human-readable drift errors (empty = in step)."""
    return check_info(root) + check_readme(root)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = ap.parse_args(argv)
    errs = check(args.root)
    for e in errs:
        print(f"check_datasheet: {e}", file=sys.stderr)
    print(f"check_datasheet: {len(errs)} drift error(s)")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
