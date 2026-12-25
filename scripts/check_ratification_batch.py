#!/usr/bin/env python3
"""Offline: verify every decision record cited in RTL exists and is Ratified.

Originally added in issue #299 alongside the second ratification batch
worksheet (`spec/ratification-batch-2.md`, executed 2026-12-12 in DR 0028), and
narrowed in issue #954 (operator ruling 2026-12-24, option `reduce`) after that
batch act closed so new `Proposed` decision records do not require editing an
executed worksheet.

What it checks
    Every decision record cited by number in the RTL (`rtl/*.v`, `src/*.v`,
    symlinks resolved once) exists under `spec/decision-records/` and has a
    start-of-line `Status:` classified as `Ratified` (via
    `check_ratification_gate`). A citation is `DR 0012`, `DR-0012`,
    `DRs 0001, 0005 and 0012`, `decision record 0012` or a
    `decision-records/0012-...` path.

Uncited `Proposed` records do not fail this lint; `main()` prints the live list
of still-`Proposed` records on stdout so they remain visible in `npm run lint`
output (and `spec/decision-records/README.md` indexes the current set). This
script never mutates any `Status:` line; ratification remains a two-key human
act (`docs/ratification-gate.md`).

Usage: python3 scripts/check_ratification_batch.py
Exit codes: 0 ok, 1 problems found, 2 usage error. Standard library only.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_ratification_gate  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
DR_DIR = REPO_ROOT / "spec" / "decision-records"
RTL_GLOBS = ("rtl/*.v", "src/*.v")

CITE_LIST_RE = re.compile(r"\bDRs?[\s-]*(\d{4}(?:\s*(?:,|/|and|&)\s*\d{4})*)")
CITE_PROSE_RE = re.compile(r"\bdecision[\s-]records?\s+(\d{4})", re.IGNORECASE)
CITE_PATH_RE = re.compile(r"decision-records/(\d{4})-")
PROPOSED_VALUE_RE = re.compile(r"^proposed\b")


def rtl_citations(text: str) -> set[str]:
    out: set[str] = set()
    for m in CITE_LIST_RE.finditer(text):
        out.update(re.findall(r"\d{4}", m.group(1)))
    out.update(CITE_PROSE_RE.findall(text))
    out.update(CITE_PATH_RE.findall(text))
    return out


def dr_state(text: str) -> str:
    """`ratified`, `proposed` or `other`, read from every start-of-line `Status:`.

    Delegates to `check_ratification_gate`, so this classifier and the gate parse
    a `Status:` line the same way: `ratified` when any `Status:` line asserts
    ratification (`Ratified` or `In force`, not negated), else `proposed` when
    any leads with `Proposed`, else `other`.
    """
    if check_ratification_gate.asserts_ratified(text):
        return "ratified"
    for m in check_ratification_gate.STATUS_LINE_RE.finditer(text):
        value = check_ratification_gate.normalize_status_value(m.group("value"))
        if PROPOSED_VALUE_RE.match(value):
            return "proposed"
    return "other"


def check(dr_states: dict[str, str], cited: dict[str, set[str]]) -> list[str]:
    """`cited` maps DR number -> files citing it; `dr_states` maps number -> state."""
    errs: list[str] = []
    for num in sorted(cited):
        files = sorted(cited[num])
        state = dr_states.get(num)
        if state is None:
            errs.append(f"DR {num} is cited in {files} but no such record exists")
        elif state != "ratified":
            detail = (
                "is Proposed, not Ratified"
                if state == "proposed"
                else "is not Ratified"
            )
            errs.append(f"DR {num} is cited in {files} but {detail}")
    return errs


def load_states(dr_dir: Path) -> dict[str, str]:
    return {
        p.name[:4]: dr_state(p.read_text(encoding="utf-8"))
        for p in sorted(dr_dir.glob("[0-9][0-9][0-9][0-9]-*.md"))
    }


def load_citations(root: Path) -> dict[str, set[str]]:
    cited: dict[str, set[str]] = {}
    seen: set[Path] = set()
    for pattern in RTL_GLOBS:
        for p in sorted(root.glob(pattern)):
            real = p.resolve()
            if real in seen:
                continue
            seen.add(real)
            for num in rtl_citations(real.read_text(encoding="utf-8")):
                cited.setdefault(num, set()).add(str(real.relative_to(root.resolve())))
    return cited


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.parse_args(argv)
    states = load_states(DR_DIR)
    cited = load_citations(REPO_ROOT)
    errs = check(states, cited)
    for e in errs:
        print(f"ERROR: {e}")
    if errs:
        return 1
    proposed = [
        f"DR {num}" for num, state in sorted(states.items()) if state == "proposed"
    ]
    proposed_note = ", ".join(proposed) if proposed else "none"
    print(
        f"ok: all {len(cited)} RTL-cited DRs are Ratified; "
        f"still Proposed (uncited): {proposed_note}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
