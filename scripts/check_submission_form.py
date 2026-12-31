#!/usr/bin/env python3
"""Verify docs/submission/form-answers.md against form constraints and the repo tree (issue #991).

Checks (offline, Python 3 standard library only):
  1. Required prepared answers (Q8, Q9, Q12-Q17, Q19, Q28, Q29, Q31) and
     operator-owned placeholder blocks (Q2-Q6, Q10, Q21, Q30, Q33-Q37) are
     present once with well-formed `<!-- form-answer:Q<n>:begin/end -->`
     markers and a single fenced `text` block; prepared answers contain no
     unresolved `<...>` placeholders while operator-owned blocks carry explicit
     placeholders (no invented personal data or self-referential commit SHA).
  2. Each `max 100 words` inline answer (Q12-Q16) is non-empty, has at most
     100 whitespace-delimited words, and matches the live Google Form regex
     `^\\s*\\S+(\\s+\\S+){0,102}\\s*$`.
  3. Every relative Markdown link, every
     `github.com/2AMLogic/sg13cmos5l-protocol-emulator/(blob|tree)/<ref>/<path>`
     URL, and every repository-relative file or directory path cited in prose,
     code spans, or answer blocks exists in the working tree.
  4. Every `src/config.json` key that deviates (added, modified, or removed)
     from the upstream `TinyTapeout/ttihp-verilog-template` (`cmos5l` branch)
     baseline is disclosed in Q28 or Q31, alongside `CLOCK_PERIOD`,
     `src/pdn_cfg.tcl`, and the pinned `TinyTapeout/tt-gds-action` SHA in
     `.github/workflows/gds.yaml`. Q28 also lists the configured SRAM
     instances and reports the SRAM and power connection counts.
  5. Q29 discloses root `LICENSE` (Apache-2.0), `site/vendor/three/LICENSE`
     (MIT), and the `tt_2am_owl_emblem` license and trademark notice in
     `art/owl/NOTICE` (operator decision #992).
  6. `docs/submission/README.md` links to `form-answers.md`.

Usage:
    python3 scripts/check_submission_form.py [--root DIR] [--doc PATH] [--config PATH] [--readme PATH]
Exit codes: 0 pass, 1 check failed, 2 usage/read error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
DOC_REL = Path("docs") / "submission" / "form-answers.md"
README_REL = Path("docs") / "submission" / "README.md"
CONFIG_REL = Path("src") / "config.json"
GDS_WORKFLOW_REL = Path(".github") / "workflows" / "gds.yaml"

MAX_INLINE_WORDS = 100
FORM_WORD_RE = re.compile(r"^\s*\S+(\s+\S+){0,102}\s*$")

INLINE_WORD_LIMIT_IDS: tuple[str, ...] = ("Q12", "Q13", "Q14", "Q15", "Q16")
REQUIRED_ANSWER_IDS: tuple[str, ...] = (
    "Q8",
    "Q9",
    "Q12",
    "Q13",
    "Q14",
    "Q15",
    "Q16",
    "Q17",
    "Q19",
    "Q28",
    "Q29",
    "Q31",
)
OPERATOR_PLACEHOLDER_IDS: tuple[str, ...] = (
    "Q2",
    "Q3",
    "Q4",
    "Q5",
    "Q6",
    "Q10",
    "Q21",
    "Q30",
    "Q33",
    "Q34",
    "Q35",
    "Q36",
    "Q37",
)

# Vendored baseline from TinyTapeout/ttihp-verilog-template, branch `cmos5l`,
# commit 231f26a58b8d2efbab25bef24b29c94362a431a3, path `src/config.json`
# (retrieved 2026-12-24; comment `"//"` keys excluded).
UPSTREAM_TT_CMOS5L_CONFIG: dict[str, object] = {
    "PL_TARGET_DENSITY_PCT": 60,
    "CLOCK_PERIOD": 20,
    "PL_RESIZER_HOLD_SLACK_MARGIN": 0.1,
    "GRT_RESIZER_HOLD_SLACK_MARGIN": 0.05,
    "RUN_LINTER": 1,
    "LINTER_INCLUDE_PDK_MODELS": 1,
    "CLOCK_PORT": "clk",
    "RUN_KLAYOUT_XOR": 0,
    "RUN_KLAYOUT_DRC": 0,
    "DESIGN_REPAIR_BUFFER_OUTPUT_PORTS": 0,
    "TOP_MARGIN_MULT": 1,
    "BOTTOM_MARGIN_MULT": 1,
    "LEFT_MARGIN_MULT": 6,
    "RIGHT_MARGIN_MULT": 6,
    "FP_SIZING": "absolute",
    "GRT_ALLOW_CONGESTION": 1,
    "FP_IO_HLENGTH": 2,
    "FP_IO_VLENGTH": 2,
    "FP_PDN_VPITCH": 50.0,
    "FP_PDN_VWIDTH": 2.1,
    "RUN_CTS": 1,
    "FP_PDN_MULTILAYER": 0,
    "MAGIC_DEF_LABELS": 0,
    "MAGIC_WRITE_LEF_PINONLY": 1,
}

REPO_TOP_DIRS: tuple[str, ...] = (
    "art",
    "docs",
    "firmware",
    "flow",
    "formal",
    "fpga",
    "layout",
    "manifests",
    "measurements",
    "rtl",
    "scripts",
    "site",
    "spec",
    "src",
    "test",
    "verification",
    ".github",
)
REPO_ROOT_FILES: frozenset[str] = frozenset(
    {"LICENSE", "README.md", "CLAUDE.md", "AGENTS.md", "info.yaml", "package.json"}
)
EXTERNAL_PATH_PREFIXES: tuple[str, ...] = (
    "TinyTapeout/",
    "2AMLogic/",
    "IHP-GmbH/",
    "rjwalters/",
    "ihp-sg13cmos5l/",
    "ihp-sg13g2/",
    "libs.tech/",
    "libs.ref/",
)

BEGIN_MARKER_RE = re.compile(r"<!--\s*form-answer:(Q\d+):begin\s*-->")
BLOCK_RE = re.compile(
    r"<!--\s*form-answer:(Q\d+):begin\s*-->(.*?)<!--\s*form-answer:(Q\d+):end\s*-->",
    re.S,
)
FENCE_RE = re.compile(r"```[A-Za-z0-9_-]*\n(.*?)```", re.S)
PLACEHOLDER_RE = re.compile(r"<[A-Z][A-Z0-9_][^>\n]*>")
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
GH_REPO_URL_RE = re.compile(
    r"https?://github\.com/2AMLogic/sg13cmos5l-protocol-emulator/"
    r"(blob|tree)/([^/\s)`\"']+)/([^\s)#?`\"']+)"
)
URL_RE = re.compile(r"https?://[^\s)`\"']+")
CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
PATH_WITH_EXT_RE = re.compile(
    r"^(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\."
    r"(?:py|md|asm|hex|v|sv|tcl|json|jsonl|yaml|yml|txt|sh|mjs|js|css|html|lean|smt2|gds|lef|lib|sdc|sdf|drc|png)$"
)
GDS_ACTION_SHA_RE = re.compile(
    r"uses:\s*TinyTapeout/tt-gds-action(?:[/A-Za-z0-9_-]*)@([0-9a-f]{40})"
)


def deviating_config_keys(
    actual: dict[str, object],
    baseline: dict[str, object] = UPSTREAM_TT_CMOS5L_CONFIG,
) -> list[str]:
    """Return every non-comment config key added, changed, or removed vs template."""
    filtered = {k: v for k, v in actual.items() if k != "//"}
    deviations: set[str] = set()
    for k, v in filtered.items():
        if k not in baseline:
            deviations.add(k)
        else:
            base_v = baseline[k]
            if type(v) is not type(base_v) or v != base_v:
                deviations.add(k)
    for k in baseline:
        if k not in filtered:
            deviations.add(k)
    return sorted(deviations)


def check_macro_disclosure(q28: str, config: dict) -> list[str]:
    """Catch a packet that names the right keys but describes an older layout."""
    errors: list[str] = []
    instances = {
        name
        for cell, macro in config.get("MACROS", {}).items()
        if cell.startswith("RM_IHPSG13_")
        for name in macro.get("instances", {})
    }
    if not instances:
        return ["Q28: no IHP SRAM instances found in src/config.json"]
    if not re.search(rf"\b{len(instances)}\s+SRAM instances\b", q28):
        errors.append(f"Q28: expected {len(instances)} SRAM instances from MACROS")
    for name in sorted(instances):
        if not re.search(rf"(?<![\w.]){re.escape(name)}\b", q28):
            errors.append(f"Q28: missing SRAM instance {name}")
    count = len(config.get("PDN_MACRO_CONNECTIONS", []))
    if not re.search(rf"\bPDN_MACRO_CONNECTIONS\b[^\n\d]*{count}\s+entries\b", q28):
        errors.append(f"Q28: expected {count} entries for PDN_MACRO_CONNECTIONS")
    return errors


def parse_answer_blocks(text: str) -> tuple[dict[str, str], list[str]]:
    """Extract `{qid: fenced_body}` from `form-answer` blocks and report syntax errors."""
    errors: list[str] = []
    answers: dict[str, str] = {}
    begins = BEGIN_MARKER_RE.findall(text)
    blocks = list(BLOCK_RE.finditer(text))
    if len(begins) != len(blocks):
        errors.append("unbalanced or misordered `<!-- form-answer:Q<n>:begin/end -->` markers")
    for m in blocks:
        qid, inner, end_qid = m.group(1), m.group(2), m.group(3)
        if qid != end_qid:
            errors.append(f"{qid}: begin marker closed by {end_qid}")
            continue
        if qid in answers:
            errors.append(f"{qid}: duplicate answer block")
            continue
        fences = list(FENCE_RE.finditer(inner))
        if len(fences) != 1:
            errors.append(f"{qid}: expected exactly 1 fenced code block inside answer markers, found {len(fences)}")
            continue
        body = fences[0].group(1)
        if body.endswith("\n"):
            body = body[:-1]
        answers[qid] = body
    return answers, errors


def _is_within_root(root: Path, candidate: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _verify_repo_rel_token(root: Path, raw_tok: str, where: str, errors: list[str]) -> None:
    tok = raw_tok.strip()
    if tok.startswith("./"):
        tok = tok[2:]
    if not tok or tok.startswith(("dir::", "pdk_dir::")):
        return
    if any(tok.startswith(p) for p in EXTERNAL_PATH_PREFIXES):
        return
    if "<" in tok or ">" in tok:
        return
    # Strip trailing #anchor or :line if present on a file citation.
    base_tok = tok.split("#", 1)[0]
    if ":" in base_tok and not base_tok.endswith("/"):
        head, tail = base_tok.rsplit(":", 1)
        if tail.isdigit():
            base_tok = head

    is_top_dir = any(
        base_tok == f"{d}/" or base_tok.startswith(f"{d}/") for d in REPO_TOP_DIRS
    )
    is_root_file = base_tok in REPO_ROOT_FILES
    is_ext_path = bool(PATH_WITH_EXT_RE.match(base_tok))

    if not (is_top_dir or is_root_file or is_ext_path):
        return

    if any(ch in base_tok for ch in ("*", "?", "{", "}")):
        errors.append(f"{where}: glob or brace pattern `{raw_tok}` is not a concrete working-tree path")
        return

    target = root / base_tok.rstrip("/")
    if not _is_within_root(root, target):
        errors.append(f"{where}: path `{raw_tok}` escapes repository root")
        return
    if base_tok.endswith("/"):
        if not target.is_dir():
            errors.append(f"{where}: directory `{base_tok}` does not exist in the working tree")
    else:
        if not target.is_file():
            errors.append(f"{where}: file `{base_tok}` does not exist in the working tree")


def _clean_token(tok: str) -> str:
    tok = tok.strip().strip("`\"'")
    while tok and tok[0] in "([{":
        tok = tok[1:]
    while tok and tok[-1] in ")]}.,;:!?":
        tok = tok[:-1]
    # Handle em-dash or en-dash glued to a path token, e.g. `foo.asm—plus`.
    for sep in ("\u2014", "\u2013"):
        if sep in tok:
            for part in tok.split(sep):
                if "/" in part:
                    return part.strip("`\"'()[]{}.,;:!?")
    return tok.strip("`\"'")


def check_paths_and_links(root: Path, doc_path: Path, text: str) -> list[str]:
    """Verify relative markdown links, GitHub blob/tree links, and bare repo paths."""
    errors: list[str] = []
    if _is_within_root(root, doc_path):
        doc_dir = doc_path.parent
    else:
        doc_dir = root / DOC_REL.parent

    # 1. Markdown links
    for lineno, line in enumerate(text.splitlines(), 1):
        for _label, target in MD_LINK_RE.findall(line):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            rel_part = target.split("#", 1)[0]
            if not rel_part:
                continue
            resolved = doc_dir / rel_part.rstrip("/")
            if not _is_within_root(root, resolved):
                errors.append(f"line {lineno}: link `{target}` escapes repository root")
                continue
            if rel_part.endswith("/"):
                if not resolved.is_dir():
                    errors.append(f"line {lineno}: relative link `{target}` does not exist")
            else:
                if not resolved.is_file():
                    errors.append(f"line {lineno}: relative link `{target}` does not exist")

    # 2. GitHub blob/tree URLs for this repository
    for lineno, line in enumerate(text.splitlines(), 1):
        for kind, _ref, raw_path in GH_REPO_URL_RE.findall(line):
            rel_path = raw_path.rstrip(".,;:)")
            if "<" in rel_path or ">" in rel_path:
                errors.append(f"line {lineno}: GitHub {kind} URL contains placeholder in path `{rel_path}`")
                continue
            resolved = root / rel_path.rstrip("/")
            if not _is_within_root(root, resolved):
                errors.append(f"line {lineno}: GitHub {kind} URL path `{rel_path}` escapes repository root")
                continue
            if kind == "tree":
                if not resolved.is_dir():
                    errors.append(f"line {lineno}: GitHub tree URL path `{rel_path}` does not exist")
            else:
                if not resolved.is_file():
                    errors.append(f"line {lineno}: GitHub blob URL path `{rel_path}` does not exist")

    # 3. Code spans and plain-text tokens (with URLs and markdown link targets stripped)
    seen_per_line: set[tuple[int, str]] = set()
    for lineno, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("<!--"):
            continue
        for span in CODE_SPAN_RE.findall(line):
            for piece in span.split():
                cleaned = _clean_token(piece)
                if cleaned and not cleaned.startswith(("http://", "https://")):
                    key = (lineno, cleaned)
                    if key not in seen_per_line:
                        seen_per_line.add(key)
                        _verify_repo_rel_token(root, cleaned, f"line {lineno}", errors)

        stripped = URL_RE.sub(" ", line)
        stripped = MD_LINK_RE.sub(r"\1", stripped)
        for piece in stripped.split():
            cleaned = _clean_token(piece)
            if not cleaned:
                continue
            # Bare root filenames like "LICENSE" in plain English prose are checked
            # when in code spans or when containing '/'; inside Q28/Q29 we check
            # LICENSE explicitly below.
            if "/" not in cleaned and cleaned not in {"info.yaml"}:
                continue
            key = (lineno, cleaned)
            if key not in seen_per_line:
                seen_per_line.add(key)
                _verify_repo_rel_token(root, cleaned, f"line {lineno}", errors)

    return errors


def _pinned_gds_action_sha(root: Path) -> str | None:
    wf = root / GDS_WORKFLOW_REL
    if not wf.is_file():
        return None
    m = GDS_ACTION_SHA_RE.search(wf.read_text(encoding="utf-8"))
    return m.group(1) if m else None


def check_submission_form(
    repo_root: Path,
    *,
    doc_path: Path | None = None,
    config_path: Path | None = None,
    readme_path: Path | None = None,
    max_inline_words: int = MAX_INLINE_WORDS,
) -> list[str]:
    """Run all submission-packet checks and return a list of human-readable errors."""
    root = repo_root.resolve()
    doc = doc_path or (root / DOC_REL)
    cfg_file = config_path or (root / CONFIG_REL)
    readme = readme_path or (root / README_REL)

    errors: list[str] = []
    if not doc.is_file():
        return [f"{doc}: missing submission form packet"]
    if not cfg_file.is_file():
        return [f"{cfg_file}: missing LibreLane config"]
    if not readme.is_file():
        return [f"{readme}: missing submission README"]

    text = doc.read_text(encoding="utf-8")
    readme_text = readme.read_text(encoding="utf-8")
    cfg_data = json.loads(cfg_file.read_text(encoding="utf-8"))

    if "form-answers.md" not in readme_text:
        errors.append(f"{README_REL}: does not link to `form-answers.md`")

    answers, parse_errors = parse_answer_blocks(text)
    errors.extend(parse_errors)

    # 1. Prepared answers and operator placeholders
    for qid in REQUIRED_ANSWER_IDS:
        if qid not in answers:
            errors.append(f"{qid}: missing required answer block")
            continue
        body = answers[qid]
        if not body.strip():
            errors.append(f"{qid}: answer is empty")
        if PLACEHOLDER_RE.search(body):
            errors.append(f"{qid}: prepared answer contains unresolved `<...>` placeholder")

    for qid in OPERATOR_PLACEHOLDER_IDS:
        if qid not in answers:
            errors.append(f"{qid}: missing operator placeholder block")
            continue
        body = answers[qid]
        if not body.strip():
            errors.append(f"{qid}: operator placeholder block is empty")
        elif not PLACEHOLDER_RE.search(body):
            errors.append(f"{qid}: operator-owned field must carry an explicit `<...>` placeholder")

    if "Q19" in answers and answers["Q19"].strip() != "Yes, built on GitHub Actions":
        errors.append(
            f"Q19: expected exact radio option 'Yes, built on GitHub Actions', got {answers['Q19'].strip()!r}"
        )

    # 2. Strict <= 100 words + Google Form regex on Q12-Q16
    for qid in INLINE_WORD_LIMIT_IDS:
        if qid not in answers:
            continue
        body = answers[qid]
        words = body.split()
        if len(words) > max_inline_words:
            errors.append(
                f"{qid}: answer exceeds {max_inline_words} whitespace-delimited words "
                f"({len(words)} > {max_inline_words})"
            )
        if not FORM_WORD_RE.fullmatch(body):
            errors.append(
                f"{qid}: answer does not match Google Form regex {FORM_WORD_RE.pattern}"
            )

    # 3. Working-tree path and GitHub link verification
    errors.extend(check_paths_and_links(root, doc, text))

    # 4. Dynamic src/config.json deviation disclosure in Q28 / Q31
    q28 = answers.get("Q28", "")
    errors.extend(check_macro_disclosure(q28, cfg_data))
    q31 = answers.get("Q31", "")
    q28_q31 = f"{q28}\n{q31}"
    for key in deviating_config_keys(cfg_data, UPSTREAM_TT_CMOS5L_CONFIG):
        if not re.search(rf"\b{re.escape(key)}\b", q28_q31):
            errors.append(
                f"Q28/Q31: deviating src/config.json key `{key}` is not disclosed in Q28 or Q31"
            )
    if not re.search(r"\bCLOCK_PERIOD\b", q28_q31):
        errors.append("Q28/Q31: `CLOCK_PERIOD` is not disclosed in Q28 or Q31")
    if "src/pdn_cfg.tcl" not in q28:
        errors.append("Q28: custom `src/pdn_cfg.tcl` is not disclosed in Q28")
    action_sha = _pinned_gds_action_sha(root)
    if action_sha and action_sha not in q28:
        errors.append(
            f"Q28: pinned TinyTapeout/tt-gds-action SHA `{action_sha}` from {GDS_WORKFLOW_REL} is not disclosed in Q28"
        )

    # 5. License & owl-emblem disclosure in Q29
    q29 = answers.get("Q29", "")
    for rel in ("LICENSE", "site/vendor/three/LICENSE", "art/owl/NOTICE", "art/README.md"):
        if not (root / rel).is_file():
            errors.append(f"Q29: required license/notice file `{rel}` missing from repository")
    if not re.search(r"\bLICENSE\b", q29) or not re.search(r"Apache[- ]2\.0|Apache License", q29):
        errors.append("Q29: root `LICENSE` (Apache-2.0) is not disclosed")
    if "site/vendor/three/LICENSE" not in q29 or not re.search(r"\bMIT\b", q29):
        errors.append("Q29: `site/vendor/three/LICENSE` (MIT) is not disclosed")
    if "tt_2am_owl_emblem" not in q29:
        errors.append("Q29: `tt_2am_owl_emblem` macro is not named")
    if "art/owl/NOTICE" not in q29:
        errors.append("Q29: `art/owl/NOTICE` is not linked/cited")
    if "#992" not in q29:
        errors.append("Q29: operator licensing decision `#992` is not referenced")

    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--doc", type=Path, default=None)
    ap.add_argument("--config", type=Path, default=None)
    ap.add_argument("--readme", type=Path, default=None)
    args = ap.parse_args(argv)

    try:
        errors = check_submission_form(
            args.root,
            doc_path=args.doc,
            config_path=args.config,
            readme_path=args.readme,
        )
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: check_submission_form: {exc}", file=sys.stderr)
        return 2

    if errors:
        for err in errors:
            print(f"FAIL: {err}", file=sys.stderr)
        print(f"check_submission_form: {len(errors)} error(s)", file=sys.stderr)
        return 1

    doc = args.doc or (args.root.resolve() / DOC_REL)
    answers, _ = parse_answer_blocks(doc.read_text(encoding="utf-8"))
    counts = ", ".join(f"{q}={len(answers[q].split())}w" for q in INLINE_WORD_LIMIT_IDS)
    print(f"PASS: submission form packet verified ({counts})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
