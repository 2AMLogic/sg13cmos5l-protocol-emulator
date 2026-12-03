#!/usr/bin/env python3
"""Fail when a judge-facing document cites a superseded or missing record.

`docs/submission/*.md` is read by people who do not open the record tree. A
record id cited there must name a *live* record: one that no other record of
the same experiment lists in its `supersedes` field. Re-mints make older
records superseded (they are kept, append-only), so a document that cites one
quietly reports stale numbers (#238).

What counts as a citation: any record id (`YYYYMMDD-HHMMSS-<7-40 hex>`, the
grammar `check_records.py` validates) in a line of a `*.md` file directly
under the docs directory. If the id is in a link of the form
`.../records/<experiment>/records/<id>.md` the experiment comes from the
link; otherwise the id must be live in every experiment that has a record
with that id.

A link whose text names a record id, or a timestamp (`YYYYMMDD-HHMMSS`) alone,
must name the record its target points at: the text is the target's first 15
characters or the entire target id, never a shorter prefix of it (#691, #754).
Re-mints retarget the URL and used to leave the text behind, so a reader
followed one record id to another. Text without a timestamp (a word, a short
commit hash) is not checked. The text may wrap across one line break (#694); a
disagreement is reported on the line of the target. `superseded-ok` never
excuses a disagreement: a historical citation names the record it links to.

A line that deliberately tells history (for example the story of a failed
record that was later superseded) may carry the marker
`<!-- superseded-ok: <reason> -->`; the marker covers superseded ids on that
line only, never an id that does not exist, and the reason must be non-empty.

Only the records that can settle a citation are read (#672). A record may
supersede an earlier record of its own experiment only, so for each cited
(experiment, id) the check opens that experiment's records that sort after
the id, and nothing else: uncited experiments and earlier records are listed
by name at most, never parsed.

Usage:
    python3 verification/check_docs_records.py [--docs DIR] [--records DIR]
Exit codes: 0 clean, 1 at least one bad citation.
Standard library only.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from check_records import EXPERIMENT_RE, LintError, _extract_meta_block, effective_supersedes

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DOCS = REPO_ROOT / "docs" / "submission"
DEFAULT_RECORDS = REPO_ROOT / "verification" / "records"

TIMESTAMP_LEN = len("YYYYMMDD-HHMMSS")
TIMESTAMP, SUFFIX = r"\d{8}-\d{6}", r"[0-9a-f]{7,40}"
RECORD_ID = rf"{TIMESTAMP}-{SUFFIX}"
ID_RE = re.compile(rf"(?<![0-9A-Za-z-])({RECORD_ID})(?![0-9A-Za-z-])")
TEXT_ID_RE = re.compile(rf"(?<![0-9A-Za-z-])({TIMESTAMP}(?:-{SUFFIX})?)(?![0-9A-Za-z-])")
LINK_RE = re.compile(rf"records/([A-Za-z0-9_.-]+)/records/({RECORD_ID})\.md")
MD_LINK_RE = re.compile(r"\[((?:[^\[\]\n]|\n(?![ \t]*\n))*)\]\(([^)\n]*)\)")
OK_RE = re.compile(r"<!--\s*superseded-ok:\s*(\S.*?)\s*-->")


def has_record(records_root: Path, exp: str, rid: str) -> bool:
    """Whether `<exp>/records/<rid>.md` is a file of a well-named experiment."""
    if not EXPERIMENT_RE.fullmatch(exp):
        return False
    return (records_root / exp / "records" / f"{rid}.md").is_file()


def cited_ids(texts: list[tuple[str, str]], records_root: Path) -> set[tuple[str, str]]:
    """Every (experiment, id) pair the documents may consult, resolved the
    way `check_text` resolves a citation: the linked experiment for a linked
    id, otherwise every experiment that holds the id."""
    if records_root.is_dir():
        experiments = sorted(p.name for p in records_root.iterdir() if p.is_dir())
    else:
        experiments = []
    cited: set = set()
    for _, text in texts:
        for line in text.splitlines():
            linked = {rid: exp for exp, rid in LINK_RE.findall(line)}
            for rid in dict.fromkeys(ID_RE.findall(line)):
                if rid in linked:
                    cited.add((linked[rid], rid))
                else:
                    cited.update(
                        (exp, rid) for exp in experiments if has_record(records_root, exp, rid)
                    )
    return cited


def load_records(records_root: Path, cited: set[tuple[str, str]]):
    """Return (all_ids, superseded) as sets of (experiment, id), for the cited
    pairs. A citation of `rid` in `exp` is settled by the records of `exp`
    that sort after `rid` alone (`check_records.supersession_error`), so only
    those are opened; `all_ids` holds the cited pairs that exist."""
    all_ids: set = set()
    earliest: dict[str, str] = {}
    for exp, rid in sorted(cited):
        if has_record(records_root, exp, rid):
            all_ids.add((exp, rid))
            earliest[exp] = min(earliest.get(exp, rid), rid)
    superseded: set = set()
    for exp, rid in earliest.items():
        directory = records_root / exp / "records"
        stems = sorted(p.name[:-3] for p in directory.iterdir() if p.name.endswith(".md"))
        known_ids = set(stems)
        for stem in stems:
            if stem <= rid:
                continue
            path = directory / f"{stem}.md"
            try:
                meta = _extract_meta_block(path.read_text(encoding="utf-8"), path)
            except LintError:
                continue  # check_records.py reports malformed records
            if not isinstance(meta, dict):
                continue
            for target in effective_supersedes(path, meta.get("supersedes"), known_ids):
                superseded.add((exp, target))
    return all_ids, superseded


def check_text(name: str, text: str, all_ids: set, superseded: set) -> list[str]:
    errors = []
    links_by_line: dict[int, list[tuple[str, str]]] = {}
    for m in MD_LINK_RE.finditer(text):
        lineno = text.count("\n", 0, m.start(2)) + 1
        links_by_line.setdefault(lineno, []).append((m.group(1), m.group(2)))
    for lineno, line in enumerate(text.splitlines(), 1):
        ok = OK_RE.search(line)
        for label, target in links_by_line.get(lineno, ()):
            m = LINK_RE.search(target)
            if not m:
                continue
            exp, rid = m.groups()
            for tok in dict.fromkeys(TEXT_ID_RE.findall(label)):
                if tok != rid[:TIMESTAMP_LEN] and tok != rid:
                    errors.append(
                        f"{name}:{lineno}: link text `{tok}` names a different "
                        f"record than its target `{rid}` ({exp})"
                    )
        linked = {rid: exp for exp, rid in LINK_RE.findall(line)}
        for rid in dict.fromkeys(ID_RE.findall(line)):
            if rid in linked:
                homes = [linked[rid]]
            else:
                homes = sorted(e for e, i in all_ids if i == rid)
            homes = [e for e in homes if (e, rid) in all_ids]
            if not homes:
                errors.append(f"{name}:{lineno}: cites `{rid}`, which is not a record")
                continue
            for exp in homes:
                if (exp, rid) in superseded and not ok:
                    errors.append(
                        f"{name}:{lineno}: cites `{rid}` ({exp}), which a later "
                        f"record supersedes; cite the live record, or mark a "
                        f"deliberate historical citation with "
                        f"`<!-- superseded-ok: reason -->`"
                    )
        if "superseded-ok" in line and not ok:
            errors.append(f"{name}:{lineno}: `superseded-ok` marker needs a reason")
    return errors


def check(docs: Path, records: Path) -> list[str]:
    texts = [(path.name, path.read_text(encoding="utf-8")) for path in sorted(docs.glob("*.md"))]
    all_ids, superseded = load_records(records, cited_ids(texts, records))
    errors: list[str] = []
    for name, text in texts:
        errors += check_text(name, text, all_ids, superseded)
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--docs", type=Path, default=DEFAULT_DOCS)
    ap.add_argument("--records", type=Path, default=DEFAULT_RECORDS)
    args = ap.parse_args()
    errors = check(args.docs, args.records)
    for e in errors:
        print(f"FAIL: {e}")
    if errors:
        print(f"\n{len(errors)} bad record citation(s) in {args.docs}")
        return 1
    print(f"PASS: every record cited under {args.docs} is live")
    return 0


if __name__ == "__main__":
    sys.exit(main())
