#!/usr/bin/env python3
"""Evidence-record linter for `verification/records/`.

This is the enforcement half of the convention documented in
`verification/README.md` -- **that document is authoritative**; if this
script and the README ever disagree, fix the script.

Zero dependencies beyond the Python 3 standard library and `git`. Reads
tracked files only (`git ls-files`), so untracked scratch runs are never
linted. Outside a git work tree -- a plain extract of a tree, which is what
`loom-daemon merge-pr tree-checks` runs its checks in (`git archive` of the
trial merge, no `.git`) -- every file on disk is by construction a tracked
entry of that tree. Reconstruct a temporary Git index from the archive
entries (including the empty directories Git emits for gitlinks) and use
the same Git pathspecs and mode checks as in a checkout. The append-only
check, which needs a base to diff against, prints its usual SKIP (#1081).

Checks, per record `verification/records/<experiment>/records/<record-id>.md`:

1. **Filename / Record ID grammar** -- the filename stem and the metadata
   block's `record_id` must both match `YYYYMMDD-HHMMSS-<7-40 hex chars>`
   and must agree with each other.
2. **Required fields present** -- the `<!-- record-meta ... -->` JSON block
   must be valid JSON with the required keys (see `REQUIRED_META_KEYS`), and
   every field in `REQUIRED_PROSE_FIELDS` must appear as a non-empty
   top-level markdown bullet (`- **Field**: <non-empty value>`).
0. **Layout** -- a record must sit at exactly
   `verification/records/<experiment>/records/<record-id>.md`. The tracked
   pathspec (`**`) also matches nested directories, so a nested path such as
   `verification/records/zz/<experiment>/records/<id>.md` is rejected
   outright: a nested copy must never alias a real experiment (#157).
   Experiments are identified everywhere by their path relative to
   `verification/records/`, never by a directory's leaf name. The experiment
   directory name must match `[a-z0-9][a-z0-9._-]*`, so a Unicode look-alike
   cannot pose as a real experiment (#183 review).
3. **Supersedes integrity** -- a non-null `supersedes` value is either a
   record-id string or a non-empty list of them (#472). Every named record
   must exist in the same experiment directory, must not be the record's
   own ID, must sort strictly earlier than the record's own ID (IDs lead
   with a timestamp), and must be named at most once. The ordering rule
   makes supersession cycles (A supersedes B, B supersedes A) impossible.
   An entry that breaks any of these rules is an error and exempts nothing
   (#157); valid sibling entries in the same list still exempt theirs.
4. **Provenance hash freshness** -- for every record that is *not*
   superseded by another record (a "live" record), every
   `provenance.inputs[].content_hash` is recomputed from the working tree
   and must match. A live record whose cited source has since changed is a
   stale record -- exactly the case this check exists to catch. Superseded
   records are exempt (they are frozen history, not a claim about current
   sources). "Superseded" means superseded by a record in the SAME
   experiment directory: record IDs are not unique across experiments (a
   batch mint stamps one ID on many), so the exemption is keyed on
   `(experiment, record_id)`, never on the ID alone (#157).
   Some input paths are exempt from the *comparison* (but not from the
   well-formedness and tracked-file checks): `layout/toolchain.json`, per
   the 2026-11-09 fleet-version ruling (2AMLogic/2am#7038), and the six
   decision records the submission ISA freeze pins, per the 2026-12-06
   ruling on issue #786 -- see `FRESHNESS_EXEMPT_INPUT_PATHS` for the
   reasons. Every other input of a live record is still compared.
5. **Append-only** -- every path under `verification/records/` must be
   either untracked-before (a pure addition) or unchanged, relative to the
   merge-base with `origin/main` (or `--base-ref`). Any modification,
   rename, or deletion fails. If the base cannot be resolved, this
   check prints SKIP unless `--require-append-only` is given, in which
   case it fails.
6. **No symlinks** -- no tracked entry under `verification/records/` may
   be a symlink (git mode `120000`), and no record may be reached through a
   symlinked file or directory on disk. git stores only a symlink's link
   text, so editing its target never shows in the append-only diff while
   the linter would read the edited target as the record (#183 review).
7. **Inputs are re-checkable** -- every `provenance.inputs[]` entry needs a
   `content_hash` of the form `sha256:<64 lowercase hex>` and a `path` that
   is a non-empty, repo-relative POSIX path with no `..` component (no
   absolute paths such as `/dev/null`). For a live record the path must also
   name a git-tracked regular file inside the repo. An empty or null hash or
   path would otherwise skip freshness forever (#183 review). Superseded
   records are frozen history: their inputs must still be well-formed, but
   the file may since have been deleted.
8. **Artifact links resolve** (#545) -- every inline Markdown link in a
   record body whose relative destination, resolved from the record's own
   directory, points into the record's experiment `artifacts/` tree must
   name a git-tracked regular file, or a directory that contains tracked
   artifacts (a whole run directory, or another record id's directory in a
   shared run -- links are resolved exactly as written). A record that
   cites a measurement log absent from the tree asserts numbers nothing in
   the tree substantiates, and an untracked local file does not satisfy the
   citation. Destinations outside the experiment's `artifacts/` tree --
   paths elsewhere in the repo, external URLs, fragments -- and paths that
   appear only as inline code are out of scope: this check substantiates
   artifact citations, it does not audit general Markdown. It applies to
   live and superseded records alike; a superseded record is frozen
   history, but the artifact it cites must still be in the tree.
9. **One live baseline** (#1081) -- in an experiment that states ONE current
   verdict for the whole block (`SINGLE_LIVE_RECORD_EXPERIMENTS`,
   `signoff-baseline`), exactly one record may be live, and a tree that
   carries the block's signoff manifest must have one. Two branches can
   each pass every check above alone and add a timestamped record; their
   conflict-free merge then leaves both live, neither naming the other, and
   each pinning the evidence inventory of its own branch. Liveness is the
   effective supersession over the whole checked tree -- every on-layout
   record, historical ones included -- exactly as check 4 computes it, so
   the fix is one record whose `supersedes` lists every live ID
   (`verification/remint_records.py --refresh-baseline`). Every other
   experiment may legitimately carry many live records.

Usage:
    python3 verification/check_records.py
    python3 verification/check_records.py --require-append-only
    python3 verification/check_records.py --base-ref origin/main
    python3 verification/check_records.py --require-append-only --base-sha <commit>
    python3 verification/check_records.py --append-only --require-append-only

Exit codes: 0 pass, 1 a check failed.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
import json
import os
import posixpath
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

# A script running in a pristine archive must not generate inventory entries
# of its own by importing its sibling.
if __name__ == "__main__":
    sys.dont_write_bytecode = True

from _repo_utils import REPO_ROOT, run_git, sha256_of

RECORDS_ROOT = REPO_ROOT / "verification" / "records"

# The same root as a repo-relative POSIX path, for resolving link
# destinations against the git inventory (#545).
RECORDS_ROOT_POSIX = RECORDS_ROOT.relative_to(REPO_ROOT).as_posix()

RECORD_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{7,40}$")
EXPERIMENT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
CONTENT_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

# Input paths whose recorded `content_hash` is kept as frozen provenance but is
# NOT compared against the working tree (check 4). Each entry, with its reason:
#
#   `layout/toolchain.json` -- the operator ruling of 2026-11-09
#   (2AMLogic/2am#7038) retires per-repo klayout-tools pins: chip repos track
#   one fleet version (`PIN_KLAYOUT_TOOLS_VERSION` in 2AMLogic/2am
#   `infra/aws/batch-image-pins.env`), and under rule 2 an evidence record
#   *keeps the version that produced it* rather than being re-minted whenever
#   the toolchain declaration moves. Comparing this file's hash made the
#   opposite true: any edit to it staled every live record that cites it (nine
#   of them as of 2026-11-14), forcing a repo-wide re-mint on every bump --
#   the per-chip loop the ruling exists to delete, and what turned PR #390's
#   CI red (issue #371).
#
#   the six `spec/decision-records/` paths pinned in `spec/isa-freeze.json` --
#   the operator ruling of 2026-12-06 on issue #786 (option a). DR 0017 pins
#   those records whole and classifies every edit in its append-only amendment
#   chain (`scripts/check_isa_freeze.py`), yet this check made each amended
#   edit also re-mint every live record listing the DR -- one bench re-run
#   each, for an identical run, since nothing a run executes reads a
#   decision record (54 DR 0001 re-mints in `isa-lockstep`, each an
#   identical re-run; 96 live records listed DR 0012 on 2026-12-07). The
#   amendment chain is now the one owner of a change to a pinned record. The
#   five other pins (RTL, top, assembler, reference model) are executed by
#   the benches and stay compared. Dated note in DR 0017's Consequences.
#
# The exemption is deliberately per-path and not a per-record opt-out: every
# OTHER input of every live record is still compared, so a stale RTL, netlist
# or GDS hash still fails. Records already citing these files keep their
# (now inert) entry unedited; new records simply need not list them.
FRESHNESS_EXEMPT_INPUT_PATHS = frozenset({
    "layout/toolchain.json",
    "spec/decision-records/0001-isa.md",
    "spec/decision-records/0005-program-memory-implementation.md",
    "spec/decision-records/0012-control-space-and-runtime-pin-direction.md",
    "spec/decision-records/0013-program-loading.md",
    "spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md",
    "spec/decision-records/0016-isa-flag-and-shift-details.md",
})

# Experiments that state ONE current verdict for the whole block, so exactly
# one of their records may be live on any tree (#1081). `signoff-baseline` is
# the T1 grading of the committed manifest and evidence: two branches each
# pass CI alone, each adds a timestamped record, and their conflict-free
# merge leaves both live -- neither names the other, each pins the evidence
# inventory of its own branch, and the linter had no rule against it (#960,
# #994, #1020, #1052, #1065, #1076 were each a repair of one such merge).
# The remedy is one record whose `supersedes` lists every live ID, which
# `verification/remint_records.py --refresh-baseline` mints from a fresh
# render. Every other experiment records distinct runs and may carry as many
# live records as it has benches.
SINGLE_LIVE_RECORD_EXPERIMENTS = frozenset({
    "signoff-baseline",
})
# A tree that carries the block's signoff manifest has a verdict to state, so
# each of those experiments must also have a live record there.
BLOCK_SIGNOFF_MANIFEST = "manifests/sg13cmos5l-protocol-emulator.json"

REQUIRED_META_KEYS = (
    "record_id",
    "experiment",
    "supersedes",
    "git_revision",
    "provenance",
)
REQUIRED_PROVENANCE_KEYS = ("klt_version", "pdk", "deck", "inputs")

REQUIRED_PROSE_FIELDS = (
    "Record ID",
    "Claim",
    "Design provenance",
    "Run configuration",
    "Statistical convention",
    "Result",
    "klt provenance",
    "Links",
    "Timestamp / author",
    "Supersedes",
)

_PLACEHOLDER_VALUES = {"", "tbd", "todo", "fixme", "(fill in)", "(fill me in)"}


class LintError(Exception):
    pass


def experiment_key(path: Path) -> str:
    """The experiment a record belongs to, as its directory path relative
    to `RECORDS_ROOT` (e.g. `die-area-baseline`). Never the leaf name alone:
    `zz/die-area-baseline` and `die-area-baseline` are different keys, so a
    nested copy cannot alias a real experiment (#157)."""
    return path.parent.parent.relative_to(RECORDS_ROOT).as_posix()


def layout_error(path: Path) -> str | None:
    """Records must sit at exactly `<experiment>/records/<id>.md` under
    `RECORDS_ROOT`. Anything deeper (or shallower) is rejected (#157)."""
    try:
        parts = path.relative_to(RECORDS_ROOT).parts
    except ValueError:
        return f"{path}: record is not under {RECORDS_ROOT}"
    if len(parts) != 3 or parts[1] != "records":
        return (
            f"{path}: record must sit at "
            f"`verification/records/<experiment>/records/<record-id>.md`; "
            f"nested experiment directories are not allowed"
        )
    if not EXPERIMENT_RE.match(parts[0]):
        return (
            f"{path}: experiment directory {parts[0]!r} must match "
            f"`[a-z0-9][a-z0-9._-]*` (ASCII only, so a look-alike name such "
            f"as a Cyrillic letter or zero-width space cannot pose as a real "
            f"experiment)"
        )
    return None


def supersedes_ids(supersedes) -> list[str]:
    """Extract string targets, including repeats, from either schema form."""
    if isinstance(supersedes, list):
        return [entry for entry in supersedes if isinstance(entry, str)]
    if isinstance(supersedes, str) and supersedes != "none":
        return [supersedes]
    return []


def supersedes_type_errors(path: Path, supersedes) -> list[str]:
    if supersedes is None or isinstance(supersedes, str):
        return []
    if not isinstance(supersedes, list):
        return [f"{path}: record-meta `supersedes` must be a record-id string, a "
                f"non-empty list of record-id strings, or null, not {type(supersedes).__name__}"]
    if not supersedes:
        return [f"{path}: record-meta `supersedes` must not be an empty list; "
                f"supersede nothing with null"]

    errors = []
    kinds = sorted({type(e).__name__ for e in supersedes if not isinstance(e, str)})
    if kinds:
        errors.append(f"{path}: record-meta `supersedes` list entries must be "
                      f"record-id strings, not {', '.join(kinds)}")
    duplicates = sorted(e for e, count in Counter(supersedes_ids(supersedes)).items() if count > 1)
    if duplicates:
        errors.append(f"{path}: record-meta `supersedes` names duplicate id(s) "
                      f"{', '.join(duplicates)}; each superseded record is listed at most once")
    return errors


def effective_supersedes(path: Path, supersedes, known_ids: set[str]) -> set[str]:
    """Valid, uniquely named earlier targets within this experiment."""
    return {
        target for target, count in Counter(supersedes_ids(supersedes)).items()
        if count == 1 and supersession_error(path, target, known_ids) is None
    }


def supersession_error(path: Path, supersedes, known_ids: set) -> str | None:
    """Why one target ID named by `path`'s `supersedes` value is invalid, or
    None if it is a valid supersession that may exempt that target from
    freshness. Callers with a whole `supersedes` value (which may be a list,
    #472) iterate `supersedes_ids` and check each entry; the per-entry rules
    are the same for the string and list forms."""
    stem = path.stem
    if supersedes not in known_ids:
        return (
            f"{path}: supersedes `{supersedes}`, which has no record "
            f"in `{path.parent.parent.name}/records/`"
        )
    if supersedes == stem:
        return f"{path}: supersedes itself (`{supersedes}`); a record cannot supersede its own ID"
    if not str(supersedes) < stem:
        return (
            f"{path}: supersedes `{supersedes}`, which does not sort strictly "
            f"earlier than this record's ID `{stem}`; a record may only supersede "
            f"an earlier record (this also rules out supersession cycles)"
        )
    return None


def _is_git_work_tree() -> bool:
    """Whether `REPO_ROOT` is inside a git work tree, so that `git ls-files`
    describes its tracked files."""
    result = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    return result.returncode == 0 and result.stdout.strip() == "true"


IN_GIT_WORK_TREE = _is_git_work_tree()


def _archive_index_entries() -> bytes:
    """Build index-info entries from a lossless Git archive extract.

    Git archives regular files with their executable bit, symlinks as links,
    and gitlinks as empty directories. Git has no tracked empty directories,
    so represent an empty directory conservatively as mode 160000. Object
    IDs are immaterial to ls-files; the placeholder is never dereferenced.
    """
    entries = []
    for dirpath, dirnames, filenames in os.walk(REPO_ROOT, followlinks=False):
        here = Path(dirpath)
        if here != REPO_ROOT and not dirnames and not filenames:
            entries.append(("160000", here))
        for name in [*filenames, *(d for d in dirnames if (here / d).is_symlink())]:
            path = here / name
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                entries.append(("120000", path))
            elif stat.S_ISREG(mode):
                entries.append(("100755" if mode & stat.S_IXUSR else "100644", path))
            else:
                raise LintError(f"{path}: unsupported entry in trial tree")
    return b"".join(
        f"{mode} {'1' * 40}\t".encode() + os.fsencode(path.relative_to(REPO_ROOT)) + b"\0"
        for mode, path in entries
    )


@contextmanager
def archive_git_index():
    """Make Git's own inventory/pathspec queries available in a trial extract.

    The daemon provides archive entries, not the original tree object or an
    index. The temporary repository contains just an index; no file is
    added to the trial tree or read into Git's object store.
    """
    entries = _archive_index_entries()
    with tempfile.TemporaryDirectory(prefix="record-linter-index-") as tmp:
        subprocess.run(["git", "init", "--bare", "--quiet", "--template=",
                        "--object-format=sha1", tmp], check=True, capture_output=True)
        git_env = {"GIT_DIR": tmp, "GIT_WORK_TREE": str(REPO_ROOT),
                   "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        subprocess.run(["git", "update-index", "-z", "--index-info"],
                       cwd=REPO_ROOT, env=dict(os.environ, **git_env),
                       input=entries, check=True, capture_output=True)
        previous = {key: os.environ.get(key) for key in git_env}
        os.environ.update(git_env)
        try:
            yield
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def _tracked_record_files() -> list[Path]:
    # `-z`: without it git octal-quotes non-ASCII paths (core.quotePath), and
    # a look-alike directory name would crash the linter instead of being
    # linted (#183 review).
    out = run_git("ls-files", "-z", "--", "verification/records/**/records/*.md")
    return sorted(REPO_ROOT / name for name in out.split("\0") if name)


def _tracked_records_entries() -> list[tuple[str, str]]:
    """One `git ls-files -s -z` scan of everything tracked under
    `verification/records/`, as `(mode, path)` pairs. Shared by the
    symlink/mode check and the artifact-link inventory (#545) so the full
    corpus costs one git process, not one per record or link."""
    out = run_git("ls-files", "-s", "-z", "--", "verification/records/")
    entries = []
    for entry in out.split("\0"):
        if not entry:
            continue
        info, _, name = entry.partition("\t")
        entries.append((info.split(" ")[0], name))
    return entries


def tracked_symlink_errors(entries: list[tuple[str, str]] | None = None) -> list[str]:
    """Every tracked entry under `verification/records/` with git mode
    `120000` (a symlink). git versions only the link text, so the target can
    be edited after merge with no append-only violation (#183 review).
    `entries`, when given, is a scan from `_tracked_records_entries()` so
    callers that also need the artifact-link inventory pay for one scan."""
    if entries is None:
        entries = _tracked_records_entries()
    errors = []
    for mode, name in entries:
        if mode == "120000":
            errors.append(
                f"{REPO_ROOT / name}: is a symlink; nothing under "
                f"verification/records/ may be a symlink (its target could be "
                f"edited with no append-only violation)"
            )
        elif mode != "100644":
            errors.append(
                f"{REPO_ROOT / name}: has git mode {mode}; every tracked entry "
                f"under verification/records/ must be a regular file (mode "
                f"100644), not a gitlink, executable or other special entry"
            )
    return errors


def symlink_error(path: Path, source_root: Path | None = None) -> str | None:
    """Reject a record that is, or is reached through, a symlink on disk
    anywhere below `RECORDS_ROOT` (file or directory)."""
    try:
        rel = path.relative_to(RECORDS_ROOT)
    except ValueError:
        return None
    root = source_root or REPO_ROOT
    current = root / RECORDS_ROOT.relative_to(REPO_ROOT)
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            return (
                f"{path}: `{current.relative_to(root)}` is a symlink; "
                f"records must not be, or sit under, a symlink"
            )
    return None


def _is_tracked(rel_path: str, repo_root: Path | None = None) -> bool:
    # A pathspec can match arbitrary filename bytes. Only a nonempty match matters.
    result = subprocess.run(
        ["git", "ls-files", "-z", "--error-unmatch", "--", rel_path],
        cwd=repo_root or REPO_ROOT, capture_output=True,
    )
    return result.returncode == 0 and bool(result.stdout)


# Inline code spans are data, not citations: a path in backticks is prose
# about a path, so spans are blanked before links are scanned (#545).
_CODE_SPAN_RE = re.compile(r"`[^`\n]*`")
# `[text](dest)` / `![alt](dest)`, with an optional whitespace and a
# double-quoted title before the closing paren. Deliberately the simple
# destination grammar (no spaces or angle brackets): the corpus writes no
# other form, and accepting only what the corpus writes keeps the check
# exact on historical records.
_INLINE_LINK_DEST_RE = re.compile(r"!?\[[^\]]*\]\(\s*([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


def _tracked_artifact_targets(
    entries: list[tuple[str, str]],
) -> tuple[frozenset[str], frozenset[str]]:
    """`(files, dirs)` -- every tracked regular file under
    `verification/records/`, plus every directory prefix that contains one,
    as repo-relative POSIX paths. A link resolves only against these: an
    untracked or missing target cannot substantiate a record's claim
    (#545)."""
    files = frozenset(name for mode, name in entries if mode == "100644")
    dirs = set()
    for name in files:
        current = posixpath.dirname(name)
        while current:
            dirs.add(current)
            current = posixpath.dirname(current)
    return files, frozenset(dirs)


def artifact_link_errors(
    path: Path,
    text: str,
    tracked_files: frozenset[str],
    tracked_dirs: frozenset[str],
) -> list[str]:
    """Every inline Markdown link in `text` whose relative destination
    points into THIS record's experiment `artifacts/` tree must resolve,
    from the record's own directory, to a tracked regular file or to a
    directory containing tracked artifacts (#545). Links resolve exactly as
    written, so a shared artifact under a sibling record id's directory and
    a whole-run-directory link are judged as they read. Everything else --
    external URLs, fragment-only links, destinations outside the
    experiment's `artifacts/` tree, and anything inside an inline code span
    -- is out of scope: this check substantiates artifact citations, it
    does not audit general Markdown."""
    try:
        record_dir = path.parent.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return []
    artifacts_root = f"{RECORDS_ROOT_POSIX}/{experiment_key(path)}/artifacts"
    prefix = artifacts_root + "/"
    errors = []
    for match in _INLINE_LINK_DEST_RE.finditer(_CODE_SPAN_RE.sub(" ", text)):
        dest = match.group(1)
        bare = dest.split("#", 1)[0].strip()
        if not bare or _SCHEME_RE.match(bare) or bare.startswith(("//", "/", "#")):
            continue  # fragment-only or non-repository destination
        resolved = posixpath.normpath(posixpath.join(record_dir, bare))
        if resolved != artifacts_root and not resolved.startswith(prefix):
            continue  # outside this experiment's artifacts/ tree: not a citation
        if resolved in tracked_files or resolved in tracked_dirs:
            continue
        errors.append(
            f"{path}: artifact link `({dest})` does not resolve to a tracked "
            f"file or artifact directory from this record (`{resolved}` is not "
            f"in the tree); a record's artifact citation must be committed "
            f"evidence -- an untracked local file does not satisfy it"
        )
    return errors


def input_error(path: Path, item) -> str | None:
    """Why a `provenance.inputs[]` entry is not re-checkable, or None. Applies
    to every record, superseded or live (#183 review)."""
    prefix = f"{path}: record-meta.provenance.inputs entry"
    if not isinstance(item, dict) or "path" not in item or "content_hash" not in item:
        return f"{prefix} needs `path` and `content_hash`"
    content_hash = item["content_hash"]
    if not isinstance(content_hash, str) or not CONTENT_HASH_RE.match(content_hash):
        return (
            f"{prefix} `{item['path']}` has content_hash {content_hash!r}; "
            f"expected `sha256:` followed by 64 lowercase hex digits"
        )
    return input_path_error(prefix, item["path"])


def input_path_error(prefix: str, rel_path) -> str | None:
    """Validate an input spelling before resolving or hashing it."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        return f"{prefix} has an empty or non-string path {rel_path!r}"
    if rel_path.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel_path):
        return f"{prefix} path `{rel_path}` is absolute; inputs must be repo-relative"
    if "\\" in rel_path or ".." in rel_path.split("/") or "\0" in rel_path:
        return (
            f"{prefix} path `{rel_path}` must be a repo-relative POSIX path "
            f"with no `..` component"
        )
    return None


_ORDINARY_PATH_RE = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")


class InputContext:
    """Per-run caches for provenance-input checks: one repo-wide tracked-file
    inventory, a per-spelling cache of Git's pathspec answer, the resolved repo
    root, and a content-hash cache (#723). A refresh may supply its pinned
    snapshot as the repo root."""

    def __init__(self, repo_root: Path | None = None) -> None:
        self.repo_root = repo_root or REPO_ROOT
        # Git emits filesystem bytes. Text mode would translate CR and reject
        # undecodable bytes even in filenames unrelated to any record.
        out = subprocess.run(
            ["git", "ls-files", "-z"], cwd=self.repo_root, capture_output=True, check=True
        ).stdout
        self.inventory = frozenset(os.fsdecode(name) for name in out.split(b"\0") if name)
        self.tracked_by_spelling: dict[str, bool] = {}
        self.root = self.repo_root.resolve()
        self.hashes: dict[str, str] = {}

    def is_tracked(self, rel_path: str) -> bool:
        # An exact inventory hit on an ordinary spelling is a literal filename
        # and cannot be pathspec syntax; every other spelling asks Git with the
        # original string so `:notes.txt`, `*`, `?`, `[` keep Git's meaning.
        parts = rel_path.split("/")
        if (
            rel_path in self.inventory
            and _ORDINARY_PATH_RE.fullmatch(rel_path)
            and "." not in parts
            and ".." not in parts
        ):
            return True
        if rel_path not in self.tracked_by_spelling:
            self.tracked_by_spelling[rel_path] = _is_tracked(rel_path, self.repo_root)
        return self.tracked_by_spelling[rel_path]

    def sha256(self, rel_path: str) -> str:
        if rel_path not in self.hashes:
            self.hashes[rel_path] = sha256_of(self.repo_root / rel_path)
        return self.hashes[rel_path]


def archive_attribute_errors(ctx: InputContext) -> list[str]:
    """The archive must carry every tracked entry and its original bytes.

    The trial extract cannot recover a file hidden by export-ignore, or
    its original bytes after export-subst. Check tracked attribute files
    in CI as well as in the archive, including rules that might only match
    paths added by a sibling branch.
    """
    errors = []
    for name in sorted(ctx.inventory):
        if posixpath.basename(name) != ".gitattributes":
            continue
        path = REPO_ROOT / name
        if path.is_symlink() or not path.is_file():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            line = line.lstrip()
            if line.startswith("#"):
                continue
            # Attribute patterns may be C-style double quoted. Skip the
            # pattern, then examine only the whitespace-delimited attributes.
            match = re.match(r'(?:"(?:[^"\\]|\\.)*"|\S+)\s+(.*)', line)
            if match and any(
                attr.split("=", 1)[0] in {"export-ignore", "export-subst"}
                for attr in match[1].split()
            ):
                errors.append(f"{name}:{number}: archive export attributes can hide or "
                              "alter tracked paths in the trial merge; a lossless archive is required")
    return errors


def live_input_error(
    path: Path, rel_path: str, ctx: InputContext | None = None
) -> str | None:
    """A live record's (already well-formed) input must name a git-tracked
    regular file that resolves inside the repo. `ctx`, when given, supplies
    the shared per-run caches; without it every call asks Git."""
    src = (ctx.repo_root if ctx else REPO_ROOT) / rel_path
    try:
        resolved = src.resolve(strict=True)
    except (FileNotFoundError, RuntimeError, OSError):
        return f"{path}: input `{rel_path}` no longer exists in the working tree"
    root = ctx.root if ctx else REPO_ROOT.resolve()
    if not resolved.is_relative_to(root):
        return f"{path}: input `{rel_path}` resolves outside the repo ({resolved})"
    if not stat.S_ISREG(resolved.stat().st_mode):
        return f"{path}: input `{rel_path}` is not a regular file"
    tracked = ctx.is_tracked(rel_path) if ctx else _is_tracked(rel_path)
    if not tracked:
        return f"{path}: input `{rel_path}` is not tracked by git"
    return None


def _extract_meta_block(text: str, path: Path) -> dict:
    match = re.search(r"<!--\s*record-meta\s*(.*?)-->", text, re.DOTALL)
    if not match:
        raise LintError(f"{path}: missing `<!-- record-meta ... -->` block")
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise LintError(f"{path}: record-meta block is not valid JSON: {exc}") from exc


def _extract_prose_fields(text: str) -> dict:
    """Map required-field name -> value of its top-level bullet
    (`- **Field**: value`). A field is "present" if either the bullet line
    itself has content after the colon, or -- for fields whose detail lives
    in an indented sub-list (e.g. `Result`, `Links`) -- at least one
    indented, non-blank line follows before the next top-level bullet or a
    blank line breaks the block."""
    lines = text.splitlines()
    fields: dict[str, str] = {}
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        m = re.match(r"^-\s+\*\*(.+?)\*\*:\s*(.*)$", stripped)
        if not m:
            i += 1
            continue
        name = m.group(1).strip()
        value = m.group(2).strip()
        j = i + 1
        sub_content = []
        while j < len(lines):
            nxt = lines[j]
            if not nxt.strip():
                break  # blank line ends this field's block
            if re.match(r"^-\s+\*\*.+?\*\*:", nxt.strip()) and not nxt.startswith((" ", "\t")):
                break  # next top-level bullet
            if nxt.startswith((" ", "\t")):
                sub_content.append(nxt.strip())
                j += 1
                continue
            break
        if not value and sub_content:
            value = " ".join(sub_content)
        fields[name] = value
        i = j if j > i + 1 else i + 1
    return fields


def lint_record_local(
    path: Path,
    text: str,
    tracked_files: frozenset[str] = frozenset(),
    tracked_dirs: frozenset[str] = frozenset(),
) -> tuple[list[str], dict | None]:
    """Every per-record check on an on-layout, non-symlink record whose
    `text` is already read. Returns `(errors, meta)`; `meta` is None when the
    record-meta block could not be parsed."""
    errors = []
    stem = path.stem

    # Check 8 runs before any early return on metadata: a record with a
    # broken artifact citation is wrong even when its metadata is too (#545).
    errors.extend(artifact_link_errors(path, text, tracked_files, tracked_dirs))

    experiment = experiment_key(path)  # .../<experiment>/records/<id>.md

    if not RECORD_ID_RE.match(stem):
        errors.append(f"{path}: filename `{path.name}` is not a valid record-id")

    try:
        meta = _extract_meta_block(text, path)
    except LintError as exc:
        errors.append(str(exc))
        return errors, None  # nothing further to check without metadata

    for key in REQUIRED_META_KEYS:
        if key not in meta:
            errors.append(f"{path}: record-meta missing required key `{key}`")

    if "experiment" in meta and meta["experiment"] != experiment:
        errors.append(
            f"{path}: record-meta experiment `{meta['experiment']}` "
            f"disagrees with its directory `{experiment}`"
        )

    if meta.get("record_id") != stem:
        errors.append(
            f"{path}: record-meta record_id `{meta.get('record_id')}` "
            f"disagrees with filename `{stem}`"
        )

    provenance = meta.get("provenance", {})
    if not isinstance(provenance, dict):
        errors.append(f"{path}: record-meta `provenance` must be an object")
        provenance = {}
    for key in REQUIRED_PROVENANCE_KEYS:
        if key not in provenance:
            errors.append(f"{path}: record-meta.provenance missing required key `{key}`")

    inputs = provenance.get("inputs")
    if not inputs or not isinstance(inputs, list):
        errors.append(f"{path}: record-meta.provenance.inputs is missing, empty or not a list")
        inputs = []
    for item in inputs:
        problem = input_error(path, item)
        if problem:
            errors.append(problem)

    prose = _extract_prose_fields(text)
    for field in REQUIRED_PROSE_FIELDS:
        value = prose.get(field)
        if value is None:
            errors.append(f"{path}: missing required field bullet `- **{field}**:`")
        elif value.strip().lower() in _PLACEHOLDER_VALUES:
            errors.append(f"{path}: required field `{field}` is empty/placeholder")

    supersedes = meta.get("supersedes")
    errors.extend(supersedes_type_errors(path, supersedes))
    return errors, meta


def lint_record(
    path: Path,
    all_record_ids_by_experiment: dict,
    tracked_files: frozenset[str] = frozenset(),
    tracked_dirs: frozenset[str] = frozenset(),
) -> list[str]:
    link = symlink_error(path)
    if link:
        return [link]  # never read through a symlink
    layout = layout_error(path)
    if layout:
        return [layout]  # experiment identity is meaningless off-layout
    text = path.read_text(encoding="utf-8")
    errors, meta = lint_record_local(path, text, tracked_files, tracked_dirs)
    if meta is not None:
        errors.extend(supersession_errors(path, meta, all_record_ids_by_experiment))
    return errors


def supersession_errors(path: Path, meta: dict, all_record_ids_by_experiment: dict) -> list[str]:
    """The cross-record half of linting: every `supersedes` target must be a
    known, strictly earlier record in this record's experiment."""
    errors = []
    experiment = experiment_key(path)
    known_ids = all_record_ids_by_experiment.get(experiment, set())
    for target in dict.fromkeys(supersedes_ids(meta.get("supersedes"))):
        problem = supersession_error(path, target, known_ids)
        if problem:
            errors.append(problem)
    return errors


_UNREAD = object()


def check_hash_freshness(
    path: Path,
    superseded: set,
    meta=_UNREAD,
    ctx: InputContext | None = None,
) -> list[str]:
    """`superseded` holds `(experiment, record_id)` pairs, where
    `experiment` is the experiment's path relative to `RECORDS_ROOT`
    (`experiment_key`). Record IDs are not unique across experiments (a batch
    mint stamps one ID on many), and leaf directory names are not unique
    across nesting, so the exemption is keyed on the full relative path plus
    the ID: superseding one record never exempts any other (#157).
    `meta` is the record's already-parsed record-meta (None if it failed to
    parse); when omitted the record is read here. `ctx` shares caches."""
    errors = []
    if symlink_error(path):
        return errors  # already reported by lint_record; never read through it
    if layout_error(path) is None and (experiment_key(path), path.stem) in superseded:
        return errors  # frozen history, exempt from freshness
    if meta is _UNREAD:
        try:
            meta = _extract_meta_block(path.read_text(encoding="utf-8"), path)
        except LintError:
            meta = None
    if meta is None:
        return errors  # already reported by lint_record

    provenance = meta.get("provenance")
    inputs = provenance.get("inputs") if isinstance(provenance, dict) else None
    for item in inputs if isinstance(inputs, list) else []:
        if input_error(path, item):
            continue  # malformed input: already an error from lint_record
        rel_path = item["path"]
        recorded_hash = item["content_hash"]
        problem = live_input_error(path, rel_path, ctx)
        if problem:
            errors.append(problem)
            continue
        if rel_path in FRESHNESS_EXEMPT_INPUT_PATHS:
            # Recorded for provenance, not asserted -- see
            # FRESHNESS_EXEMPT_INPUT_PATHS (2AMLogic/2am#7038 issue #371;
            # issue #786).
            continue
        current_hash = ctx.sha256(rel_path) if ctx else sha256_of(REPO_ROOT / rel_path)
        if current_hash != recorded_hash:
            errors.append(
                f"{path}: provenance hash for `{rel_path}` is stale -- "
                f"recorded {recorded_hash}, current {current_hash} "
                f"(source changed since this record; mint a new record)"
            )
    return errors


def _fail_or_skip(msg: str, require: bool) -> list[str]:
    """An append-only precondition failed: an error under `require`, else a
    printed SKIP."""
    if require:
        return [msg]
    print(f"SKIP: {msg}")
    return []


def check_append_only(
    base_ref: str, require: bool, base_sha: str | None = None
) -> list[str]:
    """Append-only diff of HEAD against `base_sha` when given (a merge-queue
    trial merge: `github.event.merge_group.base_sha`, used directly with no
    merge-base), else against the merge-base of `base_ref` and HEAD. `require`
    upgrades an unresolvable base from a printed SKIP to a returned error."""
    if not IN_GIT_WORK_TREE:
        return _fail_or_skip("append-only check: trial tree has no Git history", require)
    label = base_sha if base_sha is not None else base_ref
    try:
        if base_sha is not None:
            merge_base = run_git(
                "rev-parse", "--verify", "--quiet", f"{base_sha}^{{commit}}"
            )
        else:
            merge_base = run_git("merge-base", base_ref, "HEAD")
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or str(exc)).strip()
        if base_sha is not None:
            msg = (
                f"append-only check: base commit `{base_sha}` is not available "
                f"({detail or 'unresolvable'})"
            )
        else:
            msg = f"append-only check: could not resolve base ref `{base_ref}` ({detail})"
        return _fail_or_skip(msg, require)

    try:
        diff = run_git(
            "diff", "--name-status", merge_base, "HEAD", "--", "verification/records/"
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or str(exc)).strip()
        return _fail_or_skip(f"append-only check: `git diff` failed ({detail})", require)

    errors = []
    for line in diff.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        if status.startswith("A"):
            continue  # pure addition -- allowed
        paths = parts[1:]
        errors.append(
            f"append-only violation: `{status}` on {', '.join(paths)} "
            f"relative to {label} -- records/artifacts must only be added"
        )
    if not errors:
        print(f"OK: no append-only violations relative to {label} ({merge_base[:12]})")
    return errors


def report_append_only(args: argparse.Namespace) -> list[str]:
    print("== append-only check ==")
    errors = check_append_only(args.base_ref, args.require_append_only, args.base_sha)
    for error in errors:
        print(f"  - {error}")
    return errors


def live_record_ids(metas_by_path: dict, superseded: set) -> dict[str, list[str]]:
    """`experiment -> sorted record ids` of every on-layout record no valid
    supersession names: the live records of the checked tree. Liveness here
    is check 4's, over the whole tree -- a record superseded by any record
    in its experiment, historical ones included, is not live, whatever a
    branch added or left out. A record whose metadata does not parse
    (`None` in `metas_by_path`) is already an error and still counts: an
    unreadable baseline is a baseline, not an absence."""
    live: dict[str, list[str]] = {}
    for path in metas_by_path:
        if (experiment_key(path), path.stem) not in superseded:
            live.setdefault(experiment_key(path), []).append(path.stem)
    return {experiment: sorted(ids) for experiment, ids in live.items()}


def single_live_record_errors(live: dict[str, list[str]],
                              required: bool = False) -> list[str]:
    """Check 9 (#1081): every `SINGLE_LIVE_RECORD_EXPERIMENTS` experiment
    with two or more live records, one error naming every live id, and
    (when `required`) every such experiment with none. The
    records are each valid on their own -- that is how the fork passed two
    CI runs -- so the error is the experiment's, not a record's, and says
    what one record must name to end it."""
    errors = []
    for experiment in sorted(SINGLE_LIVE_RECORD_EXPERIMENTS):
        ids = live.get(experiment, [])
        if required and not ids:
            errors.append(
                f"verification/records/{experiment}: no live record, but the "
                f"tree carries `{BLOCK_SIGNOFF_MANIFEST}`, which requires "
                f"exactly one current baseline (#1081)"
            )
        if len(ids) < 2:
            continue
        listed = ", ".join(f"`{i}`" for i in ids)
        errors.append(
            f"verification/records/{experiment}: {len(ids)} live records "
            f"({listed}) in an experiment that carries exactly one current "
            f"baseline; each branch passed alone and none of them "
            f"supersedes another, so this tree forks the baseline. Mint "
            f"ONE record whose `supersedes` lists every live id -- "
            f"`python3 verification/remint_records.py --refresh-baseline` "
            f"-- never one successor per leaf (#1081)"
        )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--append-only",
        action="store_true",
        help="run only the Git diff check, skipping record content validation",
    )
    parser.add_argument(
        "--base-ref",
        default="origin/main",
        help="ref to diff against for the append-only check (default: origin/main)",
    )
    parser.add_argument(
        "--require-append-only",
        action="store_true",
        help="fail (instead of SKIP) if the append-only base ref cannot be resolved",
    )
    parser.add_argument(
        "--base-sha",
        default=None,
        help=(
            "explicit base commit for the append-only diff (merge queue: "
            "github.event.merge_group.base_sha); overrides --base-ref, which "
            "is then unused; an unavailable commit fails under "
            "--require-append-only"
        ),
    )
    args = parser.parse_args()

    if args.append_only:
        return int(bool(report_append_only(args)))
    if IN_GIT_WORK_TREE:
        return lint_tree(args)
    with archive_git_index():
        return lint_tree(args)


def lint_tree(args: argparse.Namespace) -> int:
    all_errors: list[str] = []

    # NOTE: an empty/absent records tree must NOT short-circuit -- deleting
    # every record is itself the most severe append-only violation there is,
    # and reporting only "the directory is gone" would let it through with a
    # misleading diagnosis. Record it as an error and keep going so the
    # append-only check below still runs and names the deleted paths.
    record_files = _tracked_record_files() if RECORDS_ROOT.exists() else []
    if not RECORDS_ROOT.exists():
        all_errors.append(f"{RECORDS_ROOT.relative_to(REPO_ROOT)} does not exist")
    elif not record_files:
        all_errors.append(
            "no tracked records under verification/records/**/records/*.md"
        )

    # One scan feeds both the symlink/mode check and the artifact-link
    # targets: the whole corpus costs one git process, not one per link
    # (#545).
    records_entries = _tracked_records_entries() if RECORDS_ROOT.exists() else []
    if RECORDS_ROOT.exists():
        all_errors.extend(tracked_symlink_errors(records_entries))
    tracked_files, tracked_dirs = _tracked_artifact_targets(records_entries)

    print(f"== linting {len(record_files)} record(s) ==")
    for error in all_errors:
        print(f"  - {error}")

    # A tracked gitlink / special entry is already reported above by mode;
    # never read it (it may be an empty directory or absent on disk).
    # Symlinks stay in: lint_record reports them without reading through.
    record_files = [p for p in record_files if p.is_file() or p.is_symlink()]

    # Pass 1 reads each on-layout record once: per-record checks run while
    # the text is in memory, which is then dropped (#723).
    all_ids_by_experiment: dict[str, set] = {}
    metas_by_path: dict[Path, dict | None] = {}
    local_errors: dict[Path, list[str]] = {}
    for path in record_files:
        if layout_error(path):
            continue  # reported by lint_record; never a supersession target
        if symlink_error(path):
            continue  # reported by lint_record; never a supersession target
        all_ids_by_experiment.setdefault(experiment_key(path), set()).add(path.stem)
        text = path.read_text(encoding="utf-8")
        local_errors[path], metas_by_path[path] = lint_record_local(
            path, text, tracked_files, tracked_dirs
        )
        del text

    # Only a VALID supersession exempts its target: an on-layout record that
    # names an existing, strictly earlier record in its own experiment. A
    # self-supersession, a cycle, or a nested record exempts nothing (#157);
    # in the list form each entry is judged on its own, so an invalid entry
    # cannot exempt its target or cancel a valid sibling (#472).
    superseded = set()
    for path, meta in metas_by_path.items():
        experiment = experiment_key(path)
        known_ids = all_ids_by_experiment.get(experiment, set())
        supersedes = meta.get("supersedes") if meta else None
        for target in effective_supersedes(path, supersedes, known_ids):
            superseded.add((experiment, target))

    ctx = InputContext()
    archive_errors = archive_attribute_errors(ctx)
    for error in archive_errors:
        print(f"FAIL: {error}")
    all_errors.extend(archive_errors)
    for path in record_files:
        if path in metas_by_path:
            meta = metas_by_path[path]
            errors = list(local_errors[path])
            if meta is not None:
                errors += supersession_errors(path, meta, all_ids_by_experiment)
            errors += check_hash_freshness(path, superseded, meta, ctx)
        else:
            errors = lint_record(path, all_ids_by_experiment, tracked_files, tracked_dirs)
            errors += check_hash_freshness(path, superseded, ctx=ctx)
        if errors:
            print(f"FAIL: {path.relative_to(REPO_ROOT)}")
            for e in errors:
                print(f"  - {e}")
        else:
            print(f"OK:   {path.relative_to(REPO_ROOT)}")
        all_errors.extend(errors)

    # Check 9 is an experiment's property, so it is reported once, after the
    # per-record results: each live record above may read OK alone.
    fork_errors = single_live_record_errors(
        live_record_ids(metas_by_path, superseded),
        required=(REPO_ROOT / BLOCK_SIGNOFF_MANIFEST).is_file())
    for error in fork_errors:
        print(f"FAIL: {error}")
    all_errors.extend(fork_errors)

    print()
    all_errors.extend(report_append_only(args))

    print()
    if all_errors:
        print(f"FAIL: {len(all_errors)} record-lint error(s)")
        return 1
    print("PASS: all records valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
