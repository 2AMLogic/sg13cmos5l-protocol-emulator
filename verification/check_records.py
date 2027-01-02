#!/usr/bin/env python3
"""Evidence-record linter for `verification/records/`.

This is the enforcement half of the convention documented in
`verification/README.md` -- **that document is authoritative**; if this
script and the README ever disagree, fix the script.

Zero dependencies beyond the Python 3 standard library and `git`. Reads
tracked files only (`git ls-files`), so untracked scratch runs are never
linted.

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
5. **Append-only** -- every path under `verification/records/`, and every
   artifact-store manifest `manifests/artifacts/*.manifest.json` (#1140: a
   stored record's evidence is named only by its manifest, so a prior
   manifest must stay exactly as committed), must be
   either untracked-before (a pure addition) or unchanged, relative to the
   merge-base with `origin/main` (or `--base-ref`). Any modification,
   rename, or deletion fails. New random-regression summaries must pin their
   own artifact-store manifests (DR 0022). If the base cannot be resolved, this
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
   history, but the artifact it cites must still be in the tree. A cited
   artifact held in the artifact store (check 9) resolves through its
   manifest instead: the link names the intended tree path, and the entry
   of that name in `manifests/artifacts/<experiment>-<record-id>.manifest.json`
   is what substantiates it.
9. **Store-held inputs** (#1140) -- a `provenance.inputs[]` entry may carry
   `artifact_manifest`, naming a tracked `manifests/artifacts/*.manifest.json`.
   The bytes are then in the fleet artifact store and NOT in git: `path` is
   the intended tree path and must not be tracked, the manifest must hold
   exactly one entry whose `name` is that path (and a manifest with such
   entries needs its run's record, tracked), and the entry must carry
   `sha256` (equal to the input's `content_hash`), `size`, `media_type`,
   kind `evidence` and an `artifact:` URI ending in the digest. A path under
   `verification/records/<experiment>/artifacts/<record-id>/` must be named
   by that run's own manifest, `<experiment>-<record-id>.manifest.json`, so
   every revision has its own manifest. The record that owns stored
   objects must list every tree-path entry in its inputs and summarise
   them with a full `git_revision`, a tool version
   (`provenance.klt_version`) and a PDK name and version
   (`provenance.pdk`), and in its body the manifest path and, per stored
   object, its name, size and sha256. This is the offline half, run in
   hosted CI with no broker and no bytes: it validates the reference and
   the schema. It proves nothing about custody -- that the store really
   holds those bytes is the live check `verification/artifact_store.py
   --verify-custody`, which needs the broker. Applies to live and
   superseded records alike: a manifest is append-only, so the reference
   stays checkable. An input without `artifact_manifest` is compared
   against the tracked file exactly as before (check 4).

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
import hashlib
import json
import os
import posixpath
import re
import stat
import subprocess
import sys
from pathlib import Path

from _repo_utils import REPO_ROOT, run_git, sha256_of
from artifact_manifest import entry_errors, manifest_errors, run_manifest_for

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

# Store-held inputs (check 9, #1140). A manifest lives directly under
# `manifests/artifacts/`; the entry of a stored object is named by the tree
# path the bytes would have had, so records, links and flow recipes keep one
# spelling in both storage modes.
ARTIFACT_MANIFEST_DIR = "manifests/artifacts"
ARTIFACT_MANIFEST_RE = re.compile(
    r"^manifests/artifacts/[A-Za-z0-9][A-Za-z0-9._-]*\.manifest\.json$"
)
# The append-only pathspecs (check 5): the records tree, plus every store
# manifest (not the directory's README, which is documentation).
APPEND_ONLY_PATHSPECS = (
    "verification/records/",
    ":(glob)manifests/artifacts/*.manifest.json",
)
_GIT_REVISION_RE = re.compile(r"^[0-9a-f]{40}$")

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


def symlink_error(path: Path) -> str | None:
    """Reject a record that is, or is reached through, a symlink on disk
    anywhere below `RECORDS_ROOT` (file or directory)."""
    try:
        rel = path.relative_to(RECORDS_ROOT)
    except ValueError:
        return None
    current = RECORDS_ROOT
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            return (
                f"{path}: `{current.relative_to(REPO_ROOT)}` is a symlink; "
                f"records must not be, or sit under, a symlink"
            )
    return None


def _is_tracked(rel_path: str) -> bool:
    # A pathspec can match arbitrary filename bytes. Only a nonempty match matters.
    result = subprocess.run(
        ["git", "ls-files", "-z", "--error-unmatch", "--", rel_path],
        cwd=REPO_ROOT, capture_output=True,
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


def stored_entry_errors(entry: dict) -> list[str]:
    """Why a manifest entry cannot stand for a store-held input, or []: the
    shared entry rules, plus the `media_type` a tree-path entry needs (#1140)."""
    problems = entry_errors(entry)
    media_type = entry.get("media_type")
    if not isinstance(media_type, str) or not media_type.strip():
        problems.append("`media_type` is missing")
    return problems


class StoreIndex:
    """Lazy reader of the tracked artifact-store manifests (check 9). Reads a
    manifest at most once, when checking its owner or a citation.
    `inventory`, when given, is the repo-wide tracked-file set.
    Without it each question asks Git."""

    def __init__(self, inventory: frozenset[str] | None = None) -> None:
        self.inventory = inventory
        self._entries: dict[str, tuple[list[dict], str | None]] = {}

    def is_tracked(self, rel_path: str) -> bool:
        if self.inventory is not None:
            return rel_path in self.inventory
        return _is_tracked(rel_path)

    def entries(self, manifest_rel: str) -> tuple[list[dict], str | None]:
        """`(entries, problem)` for a manifest path; `problem` says why the
        manifest cannot be used (untracked, unreadable, malformed)."""
        if manifest_rel not in self._entries:
            self._entries[manifest_rel] = self._load(manifest_rel)
        return self._entries[manifest_rel]

    def _load(self, manifest_rel: str) -> tuple[list[dict], str | None]:
        if not ARTIFACT_MANIFEST_RE.match(manifest_rel):
            return [], (f"`{manifest_rel}` is not a manifest path of the form "
                        f"`{ARTIFACT_MANIFEST_DIR}/<name>.manifest.json`")
        target = REPO_ROOT / manifest_rel
        if target.is_symlink() or not target.is_file() or not self.is_tracked(manifest_rel):
            return [], f"manifest `{manifest_rel}` is not a tracked file"
        try:
            errors, entries = manifest_errors(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return [], f"manifest `{manifest_rel}` is not readable ({exc})"
        if errors:  # klt refuses the whole file over one bad entry
            return [], f"manifest `{manifest_rel}` is unusable -- " + "; ".join(errors)
        return entries, None

    def named(self, manifest_rel: str, name: str) -> list[dict]:
        return [e for e in self.entries(manifest_rel)[0] if e.get("name") == name]

    def holds(self, rel_path: str) -> bool:
        """True when `rel_path` (a file or a directory of a recorded run's
        artifacts) is named by that run's own manifest."""
        # A file names its run directly; a run directory does through any
        # path below it.
        manifest_rel = run_manifest_for(rel_path) or run_manifest_for(rel_path + "/x")
        if manifest_rel is None:
            return False
        names = [e.get("name") for e in self.entries(manifest_rel)[0]]
        return any(
            isinstance(n, str) and (n == rel_path or n.startswith(rel_path + "/"))
            for n in names
        )


def artifact_link_errors(
    path: Path,
    text: str,
    tracked_files: frozenset[str],
    tracked_dirs: frozenset[str],
    store: StoreIndex | None = None,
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
        if resolved != artifacts_root:
            if store is None:
                store = StoreIndex()
            if store.holds(resolved):
                continue  # store-held: named by the run's own manifest (check 9)
        errors.append(
            f"{path}: artifact link `({dest})` does not resolve to a tracked "
            f"file or artifact directory from this record (`{resolved}` is not "
            f"in the tree); a record's artifact citation must be committed "
            f"evidence -- an untracked local file does not satisfy it, and a "
            f"store-held artifact must be named by its run's manifest under "
            f"`{ARTIFACT_MANIFEST_DIR}/`"
        )
    return errors


def input_error(path: Path, item) -> str | None:
    """Why a `provenance.inputs[]` entry is not re-checkable, or None. Applies
    to every record, superseded or live (#183 review)."""
    prefix = f"{path}: record-meta.provenance.inputs entry"
    if not isinstance(item, dict) or "path" not in item or "content_hash" not in item:
        return f"{prefix} needs `path` and `content_hash`"
    rel_path = item["path"]
    content_hash = item["content_hash"]
    if not isinstance(content_hash, str) or not CONTENT_HASH_RE.match(content_hash):
        return (
            f"{prefix} `{rel_path}` has content_hash {content_hash!r}; "
            f"expected `sha256:` followed by 64 lowercase hex digits"
        )
    if not isinstance(rel_path, str) or not rel_path.strip():
        return f"{prefix} has an empty or non-string path {rel_path!r}"
    if rel_path.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel_path):
        return f"{prefix} path `{rel_path}` is absolute; inputs must be repo-relative"
    if "\\" in rel_path or ".." in rel_path.split("/") or "\0" in rel_path:
        return (
            f"{prefix} path `{rel_path}` must be a repo-relative POSIX path "
            f"with no `..` component"
        )
    if "artifact_manifest" in item:
        manifest_rel = item["artifact_manifest"]
        if not isinstance(manifest_rel, str) or not ARTIFACT_MANIFEST_RE.match(manifest_rel):
            return (
                f"{prefix} `{rel_path}` has artifact_manifest {manifest_rel!r}; "
                f"expected `{ARTIFACT_MANIFEST_DIR}/<name>.manifest.json`"
            )
    return None


def is_stored_input(item) -> bool:
    """A well-formed input whose bytes are held in the artifact store."""
    return isinstance(item, dict) and "artifact_manifest" in item


def stored_input_errors(path: Path, item: dict, store: StoreIndex) -> list[str]:
    """Check 9 for one (already well-formed) store-held input: the offline
    reference and schema check. No broker, no bytes."""
    rel_path = item["path"]
    manifest_rel = item["artifact_manifest"]
    prefix = f"{path}: store-held input `{rel_path}`"
    errors = []
    if store.is_tracked(rel_path):
        errors.append(
            f"{prefix} is also tracked by git; stored evidence bytes are never "
            f"committed alongside their manifest (drop `artifact_manifest` to "
            f"cite the tracked file, or remove the file)"
        )
    own = run_manifest_for(rel_path)
    if own is not None and manifest_rel != own:
        errors.append(
            f"{prefix} names manifest `{manifest_rel}`; an artifact of that run "
            f"is named by the run's own manifest `{own}`"
        )
    _, problem = store.entries(manifest_rel)
    if problem:
        errors.append(f"{prefix}: {problem}")
        return errors
    named = store.named(manifest_rel, rel_path)
    if len(named) != 1:
        errors.append(
            f"{prefix}: manifest `{manifest_rel}` has {len(named)} entries named "
            f"by that tree path; exactly one is required"
        )
        return errors
    entry = named[0]
    problems = stored_entry_errors(entry)
    if problems:
        errors.append(f"{prefix}: its entry in `{manifest_rel}` is unusable -- " + "; ".join(problems))
        return errors
    if f"sha256:{entry['sha256']}" != item["content_hash"]:
        errors.append(
            f"{prefix}: recorded {item['content_hash']}, but `{manifest_rel}` "
            f"stores sha256:{entry['sha256']} under that name (the stored bytes "
            f"are not the bytes this record cites)"
        )
    return errors


def stored_summary_errors(path: Path, text: str, meta: dict, store: StoreIndex,
                          declared: set[str]) -> list[str]:
    """The record that owns store-held objects (inputs under its own
    `artifacts/<record-id>/`) is the only description of them in git, so its
    summary must identify the design revision, the tool and PDK versions and,
    per object, the name, size and sha256 (DR 0022; #1140). The producing
    commands and the check results are the `Run configuration` and `Result`
    fields every record already needs."""
    # Start from the run's manifest, even if the record omitted every
    # stored input and link. Legacy staging names have no tree-path owner.
    experiment = experiment_key(path)
    manifest_rel = f"{ARTIFACT_MANIFEST_DIR}/{experiment}-{path.stem}.manifest.json"
    if not store.is_tracked(manifest_rel):
        return []
    own_prefix = f"{RECORDS_ROOT_POSIX}/{experiment}/artifacts/{path.stem}/"
    entries, _ = store.entries(manifest_rel)
    own = [entry for entry in entries if entry["name"].startswith(own_prefix)]
    if not own:
        return []
    provenance = meta.get("provenance")
    if not isinstance(provenance, dict):
        return []  # already reported by lint_record_local
    errors = []
    prefix = f"{path}: a record with store-held artifacts"
    if not isinstance(meta.get("git_revision"), str) or not _GIT_REVISION_RE.match(meta["git_revision"]):
        errors.append(f"{prefix} must give the design revision as a full 40-hex `git_revision`")
    klt_version = provenance.get("klt_version")
    if not isinstance(klt_version, str) or not klt_version.strip():
        errors.append(f"{prefix} must give the tool version in `provenance.klt_version`")
    pdk = provenance.get("pdk")
    if not (
        isinstance(pdk, dict)
        and all(isinstance(pdk.get(k), str) and pdk[k].strip() for k in ("name", "version"))
    ):
        errors.append(f"{prefix} must give the PDK `name` and `version` in `provenance.pdk`")
    body = re.sub(r"<!--\s*record-meta\s*.*?-->", "", text, count=1, flags=re.DOTALL)
    for entry in own:
        if entry["name"] not in declared:
            errors.append(f"{prefix} must list `{entry['name']}` from `{manifest_rel}` "
                          "in `provenance.inputs`")
        name = posixpath.basename(entry["name"])
        size = entry["size"]
        missing = [
            label for label, present in (
                (f"the manifest path `{manifest_rel}`", manifest_rel in body),
                (f"the name `{name}`", name in body),
                (f"the size {size}", re.search(rf"\b(?:{size}|{size:,})\b", body)),
                (f"the sha256 {entry['sha256']}", entry["sha256"] in body),
            ) if not present
        ]
        if missing:
            errors.append(
                f"{path}: summary of store-held `{entry['name']}` is incomplete -- "
                f"the record body must state " + ", ".join(missing)
            )
    return errors


def unowned_manifest_errors(store: StoreIndex, tracked: frozenset[str]) -> list[str]:
    """Check 9, from the manifest's side: every run that stored objects under
    its tree paths needs its tracked record. `stored_summary_errors` starts at
    a record, so it cannot notice that there is none. Entries with legacy
    staging names have no tree-path owner and ask for nothing."""
    errors = []
    for manifest_rel in sorted(p for p in tracked if ARTIFACT_MANIFEST_RE.match(p)):
        owners = set()
        for entry in store.entries(manifest_rel)[0]:
            if run_manifest_for(entry["name"]) == manifest_rel:
                experiment, _, record_id = entry["name"].removeprefix(RECORDS_ROOT_POSIX + "/").split("/")[:3]
                owners.add(f"{RECORDS_ROOT_POSIX}/{experiment}/records/{record_id}.md")
        errors.extend(f"{manifest_rel}: stores artifacts of a run whose record `{owner}` is not tracked"
                      for owner in sorted(owners - tracked))
    return errors


_ORDINARY_PATH_RE = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")


class InputContext:
    """Per-run caches for provenance-input checks: one repo-wide tracked-file
    inventory, a per-spelling cache of Git's pathspec answer, the resolved repo
    root, and a content-hash cache (#723)."""

    def __init__(self) -> None:
        # Git emits filesystem bytes. Text mode would translate CR and reject
        # undecodable bytes even in filenames unrelated to any record.
        out = subprocess.run(
            ["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True
        ).stdout
        self.inventory = frozenset(os.fsdecode(name) for name in out.split(b"\0") if name)
        self.tracked_by_spelling: dict[str, bool] = {}
        self.root = REPO_ROOT.resolve()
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
            self.tracked_by_spelling[rel_path] = _is_tracked(rel_path)
        return self.tracked_by_spelling[rel_path]

    def sha256(self, rel_path: str) -> str:
        if rel_path not in self.hashes:
            self.hashes[rel_path] = sha256_of(REPO_ROOT / rel_path)
        return self.hashes[rel_path]


def live_input_error(
    path: Path, rel_path: str, ctx: InputContext | None = None
) -> str | None:
    """A live record's (already well-formed) input must name a git-tracked
    regular file that resolves inside the repo. `ctx`, when given, supplies
    the shared per-run caches; without it every call asks Git."""
    src = REPO_ROOT / rel_path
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
    store: StoreIndex | None = None,
) -> tuple[list[str], dict | None]:
    """Every per-record check on an on-layout, non-symlink record whose
    `text` is already read. Returns `(errors, meta)`; `meta` is None when the
    record-meta block could not be parsed. `store`, when given, shares the
    manifest cache across records."""
    errors = []
    stem = path.stem
    if store is None:
        store = StoreIndex()

    # Check 8 runs before any early return on metadata: a record with a
    # broken artifact citation is wrong even when its metadata is too (#545).
    errors.extend(artifact_link_errors(path, text, tracked_files, tracked_dirs, store))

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
    stored_paths = set()
    for item in inputs:
        problem = input_error(path, item)
        if problem:
            errors.append(problem)
        elif is_stored_input(item):
            stored_paths.add(item["path"])
            errors.extend(stored_input_errors(path, item, store))
    errors.extend(stored_summary_errors(path, text, meta, store, stored_paths))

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
    store: StoreIndex | None = None,
) -> list[str]:
    link = symlink_error(path)
    if link:
        return [link]  # never read through a symlink
    layout = layout_error(path)
    if layout:
        return [layout]  # experiment identity is meaningless off-layout
    text = path.read_text(encoding="utf-8")
    errors, meta = lint_record_local(path, text, tracked_files, tracked_dirs, store)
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
        if is_stored_input(item):
            # Store-held: there is no tracked file to re-hash. The recorded
            # hash is compared with the manifest entry by lint_record
            # (check 9), for live and superseded records alike.
            continue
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


def regression_manifest_errors(record: Path) -> list[str]:
    """Check both sides of a new run's pin at HEAD, even if a later run
    in the same diff already supersedes it and skips freshness checks."""
    manifest = f"manifests/artifacts/random-regression-{record.stem}.manifest.json"
    try:
        data = subprocess.check_output(
            ["git", "cat-file", "blob", f"HEAD:{manifest}"],
            cwd=REPO_ROOT, stderr=subprocess.PIPE,
        )
    except subprocess.CalledProcessError:
        return [f"{record}: missing {manifest} at HEAD (DR 0022)"]

    try:
        text = run_git("cat-file", "blob", f"HEAD:{record}")
        inputs = _extract_meta_block(text, record)["provenance"]["inputs"]
    except (subprocess.CalledProcessError, UnicodeError, LintError, KeyError, TypeError):
        return [f"{record}: cannot read the committed provenance inputs"]
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    if isinstance(inputs, list) and any(
        isinstance(item, dict) and item.get("path") == manifest
        and item.get("content_hash") == digest for item in inputs
    ):
        return []
    return [f"{record}: a new random-regression record must pin its own manifest "
            f"`{manifest}` with {digest} (DR 0022)"]


def check_append_only(
    base_ref: str, require: bool, base_sha: str | None = None
) -> list[str]:
    """Append-only diff of HEAD against `base_sha` when given (a merge-queue
    trial merge: `github.event.merge_group.base_sha`, used directly with no
    merge-base), else against the merge-base of `base_ref` and HEAD. `require`
    upgrades an unresolvable base from a printed SKIP to a returned error."""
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
            "diff", "--name-status", merge_base, "HEAD", "--", *APPEND_ONLY_PATHSPECS
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or str(exc)).strip()
        return _fail_or_skip(f"append-only check: `git diff` failed ({detail})", require)

    errors = []
    regression = Path(RECORDS_ROOT_POSIX) / "random-regression"
    for line in diff.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        if status.startswith("A"):
            # Apply DR 0022 only to additions, preserving pre-store history.
            added = Path(parts[1].lstrip('"'))
            if added.is_relative_to(regression / "artifacts"):
                errors.append(
                    f"{parts[1]}: new random-regression outputs belong in the artifact "
                    "store (DR 0022). Commit only the manifest and record summary."
                )
            elif added.parent == regression / "records" and added.suffix == ".md":
                errors.extend(regression_manifest_errors(added))
            continue
        paths = parts[1:]
        errors.append(
            f"append-only violation: `{status}` on {', '.join(paths)} "
            f"relative to {label} -- records, artifacts and artifact-store "
            f"manifests must only be added"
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
    ctx = InputContext()
    store = StoreIndex(ctx.inventory)
    for error in unowned_manifest_errors(store, ctx.inventory):
        print(f"  - {error}")
        all_errors.append(error)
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
            path, text, tracked_files, tracked_dirs, store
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

    for path in record_files:
        if path in metas_by_path:
            meta = metas_by_path[path]
            errors = list(local_errors[path])
            if meta is not None:
                errors += supersession_errors(path, meta, all_ids_by_experiment)
            errors += check_hash_freshness(path, superseded, meta, ctx)
        else:
            errors = lint_record(path, all_ids_by_experiment, tracked_files, tracked_dirs, store)
            errors += check_hash_freshness(path, superseded, ctx=ctx)
        if errors:
            print(f"FAIL: {path.relative_to(REPO_ROOT)}")
            for e in errors:
                print(f"  - {e}")
        else:
            print(f"OK:   {path.relative_to(REPO_ROOT)}")
        all_errors.extend(errors)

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
