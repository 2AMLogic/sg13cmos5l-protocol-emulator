#!/usr/bin/env python3
"""Fail on a new or changed file that carries a non-empty `hostname` attribute.

cocotb writes the run host's name into every JUnit report it produces. The
normalised value is an empty attribute, `<testsuite hostname="">`; the raw
report names the machine instead. Committed as evidence on a public
repository, that is infrastructure detail -- worker names, container ids,
private instance names -- which an operator ruling of 2026-12-06 on PR #274
took off the public record (#789).

What it does
    Compares the working tree with a base commit and fails on every file
    that was added or changed in between -- committed or not, untracked files
    included -- when an XML start tag in it carries a `hostname` attribute
    whose value is not empty. `verification/results_report.py` blanks the
    attribute at the evidence-writing boundary; this check is what stops a
    report that bypassed it. Only the attribute counts: a shell
    `$(hostname)`, an uppercase environment assignment or a Python keyword
    argument of the same name is not a report.

    Forward only: the reports already on main are append-only and
    hash-pinned, so they are left as they are and never scanned. "New or
    changed" is decided by the base:

    * `--base-sha SHA` is used as it is, with no merge-base -- a merge
      queue's trial-merge base (`github.event.merge_group.base_sha`), or for
      a push to main the pre-push commit (`github.event.before`; by the time
      the job runs `origin/main` has already advanced to HEAD, so a
      merge-base diff would be empty and see nothing);
    * otherwise the merge-base of `--base-ref` (default `origin/main`) and
      HEAD, which is the local command.

    A base that cannot be resolved is a printed SKIP (exit 0), or a failure
    under `--require-base`. CI passes `--require-base`, so the check never
    passes silently against the wrong base.

    Vendored tooling (`.loom/`, `.claude/`, `.agents/`) is a resync copy of
    another repository and is not scanned. A failure prints `path:line`
    only: the host name does not reach a CI log either.

Fixing a failure
    Follow the JUnit publication procedure in verification/README.md to
    freeze a new report with its matching envelope, or normalize standalone
    XML. Previously committed evidence is append-only.

Usage
    python3 scripts/check_evidence_hostnames.py                        # local
    python3 scripts/check_evidence_hostnames.py --base-sha <commit>    # CI
    python3 scripts/check_evidence_hostnames.py --require-base --base-sha <commit>

Zero dependencies beyond the Python 3 standard library and `git`.
Exit codes: 0 pass (or SKIP), 1 a file failed or a required base is missing,
2 usage, Git or file-read error.
"""

from __future__ import annotations

import argparse
import os
import stat
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "verification"))
from results_report import hostname_spans  # noqa: E402

# Vendored tooling, overwritten on resync from its own repository.
EXCLUDED_DIRS = (".loom/", ".claude/", ".agents/")

# A NUL byte in this prefix marks a file as binary: no report is one.
_SNIFF = 8192


class CheckError(Exception):
    pass


def _git(repo: Path, *args: str, allow_missing: bool = False) -> bytes:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)
    except OSError as exc:
        raise CheckError(f"could not start git {args[0]}: {exc.strerror}") from exc
    if allow_missing and proc.returncode == 1:
        return b""
    if proc.returncode != 0:
        raise CheckError(f"git {args[0]} exited {proc.returncode}")
    return proc.stdout


def resolve_base(repo: Path, base_ref: str, base_sha: str | None) -> str | None:
    """`base_sha` resolved to a commit when given (used directly, no
    merge-base), else the merge-base of `base_ref` and HEAD. None when
    neither resolves; a git failure that is not "no such ref" raises."""
    if base_sha is not None:
        out = _git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options",
                   f"{base_sha}^{{commit}}", allow_missing=True)
        return os.fsdecode(out).strip() or None
    if not _git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options",
                base_ref, allow_missing=True):
        return None
    return os.fsdecode(_git(repo, "merge-base", "--", base_ref, "HEAD")).strip() or None


def changed_paths(repo: Path, base: str) -> set[str]:
    """Paths added or changed between `base` and the working tree (so an
    uncommitted edit counts), plus every untracked file; vendored tooling
    is left out. A deleted path is not a file anybody can read."""
    changed = _git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=ACMT",
                   "-z", base, "--")
    untracked = _git(repo, "ls-files", "-z", "--others", "--exclude-standard")
    paths = os.fsdecode(changed + untracked).split("\0")
    return {p for p in paths if p and not p.startswith(EXCLUDED_DIRS)}


def hostname_lines(text: str) -> list[int]:
    """Line numbers of the non-empty `hostname` attributes in `text`."""
    lines = []
    offset, line = 0, 1
    for start, _ in hostname_spans(text):
        line += text.count("\n", offset, start)
        lines.append(line)
        offset = start
    return lines


def scan(repo: Path, paths: set[str]) -> dict[str, list[int]]:
    """Map each offending file to the line numbers of its attributes."""
    hits: dict[str, list[int]] = {}
    for rel in sorted(paths):
        path = repo / rel
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                continue
            data = path.read_bytes()
        except OSError as exc:
            raise CheckError(f"could not read {rel!r}: {exc.strerror}") from exc
        if b"\0" in data[:_SNIFF] or b"hostname" not in data:
            continue
        lines = hostname_lines(data.decode("utf-8", errors="replace"))
        if lines:
            hits[rel] = lines
    return hits


def _format_lines(lines: list[int], limit: int = 5) -> str:
    shown = ", ".join(str(n) for n in lines[:limit])
    more = len(lines) - limit
    return f"{shown} (+{more} more)" if more > 0 else shown


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--base-ref",
        default="origin/main",
        help="ref whose merge-base with HEAD is the pre-change state (default: origin/main)",
    )
    parser.add_argument(
        "--base-sha",
        help="explicit base commit, used with no merge-base (merge queue: "
             "github.event.merge_group.base_sha; push to main: "
             "github.event.before); overrides --base-ref",
    )
    parser.add_argument(
        "--require-base",
        action="store_true",
        help="fail instead of SKIP when the base cannot be resolved",
    )
    parser.add_argument("--repo", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    label = args.base_sha if args.base_sha is not None else args.base_ref
    try:
        base = resolve_base(args.repo, args.base_ref, args.base_sha)
        if base is None:
            if args.require_base:
                print(
                    f"FAIL: base `{label}` could not be resolved; refusing to pass "
                    "with no pre-change state to compare against (--require-base)",
                    file=sys.stderr,
                )
                return 1
            print(f"SKIP: base `{label}` could not be resolved; no new or changed file compared")
            return 0
        paths = changed_paths(args.repo, base)
        hits = scan(args.repo, paths)
    except CheckError as exc:
        print(f"ERROR: hostname check: {exc}", file=sys.stderr)
        return 2

    if hits:
        print(
            f"FAIL: {len(hits)} new or changed file(s) carry a non-empty `hostname` "
            f"attribute (the normalised value is empty) relative to `{label}`:",
            file=sys.stderr,
        )
        for path, lines in hits.items():
            print(f"  {path}: line {_format_lines(lines)}", file=sys.stderr)
        print(
            "See verification/README.md for publishing a report with its matching "
            "envelope or normalizing standalone XML.",
            file=sys.stderr,
        )
        return 1

    print(
        f"OK: no `hostname` attribute outside the normalised value in the "
        f"{len(paths)} file(s) added or changed relative to `{label}` ({base[:12]})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
