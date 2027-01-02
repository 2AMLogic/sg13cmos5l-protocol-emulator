#!/usr/bin/env python3
"""Fail-closed writer around `klt artifact put` for evidence bytes (issue #344).

Raw simulation and signoff outputs for a new run are staged in the git-ignored
`verification/.artifact-scratch/<record-id>/`, stored through the fleet's
artifact broker, and only a manifest (`manifests/artifacts/<experiment>-<record-id>
.manifest.json`) plus a Markdown summary (name, size, sha256 per object) is
committed. There is no fallback to committing bytes: if `$KLT_ARTIFACT_BROKER`
is unset, `klt` has no `artifact put`, or the broker is unreachable, this
raises `ArtifactStoreError` (the CLI exits nonzero) and leaves no manifest.
The broker URL is read from the environment by klt and is never written here.

Tree-path runs (issue #1140). A layout run whose routed GDS and DRC report
go to the store names each object by the tree path its bytes would have had
in git, `verification/records/<experiment>/artifacts/<record-id>/<file>`, so
a record, a link and a flow recipe spell the artifact the same way in both
storage modes. `store(..., tree_paths=True)` does that, gives every entry a
`media_type`, and does not accept custody until a live, broker-backed
`klt artifact verify` has reported `ok` for each exact entry and digest.

Custody is the live check and nothing else. `verify_custody()` fails on a
missing, mismatched or unavailable object even when every other entry is
fine. A schema check, `klt artifact verify --local`, a summary table, a
regenerated hash or a public download says nothing about what the store
holds, and none of them is consulted.

`restore()` is how a check that needs stored bytes gets them: `klt artifact
get MANIFEST#NAME`, which writes a file only when its sha256 and size verify.
It is run before DRC, extraction, LVS, ERC or the assurance audit reads a
store-held layout or report, puts the file at its tree path, where those
checks already look, and stops the run when the fetch or the hash fails.
A recorded run keeps its storage mode: staging a copy of a stored object, or
editing the committed manifest to match other bytes, is refused, not read.

CLI:
    python3 verification/artifact_store.py EXPERIMENT RECORD-ID FILE [FILE ...]
    python3 verification/artifact_store.py --tree-paths EXPERIMENT RECORD-ID FILE [FILE ...]
    python3 verification/artifact_store.py --verify-custody MANIFEST [--expect NAME=sha256:HEX ...]
    python3 verification/artifact_store.py --restore TREE_PATH [TREE_PATH ...] [--restore-to DIR]
    python3 verification/artifact_store.py --restore-request REQUEST.json [REQUEST.json ...]
    python3 verification/artifact_store.py --restore-exceptions BLOCK_MANIFEST
The first two print the Markdown summary on success. `--restore-request`
restores every store-held artifact a `klt drc` / `klt extract` / `klt lvs`
request reads, so the recipe under `flow/` is run unchanged afterwards; it is
a no-op while those inputs are tracked. `--restore-exceptions` does the same
for the layouts klt opens to evaluate item 3's `foundry_cell_exceptions`, which
it reads from disk even when a broker is configured. Library use:
`preflight()` before a long run, then `store(...)`.

Zero dependencies beyond the Python 3 standard library and klt.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from _repo_utils import REPO_ROOT
from artifact_manifest import RECORDS_DIR, in_head, manifest_errors, manifest_of_record_error, repo_name
from artifact_manifest import run_manifest_for as _run_manifest_rel

SCRATCH = REPO_ROOT / "verification" / ".artifact-scratch"
MANIFEST_DIR = REPO_ROOT / "manifests" / "artifacts"

# `klt artifact put` guesses a media type from the file name and leaves the
# field out when it cannot (a `.gds` stream). A tree-path entry must carry
# one, so the writer states it.
MEDIA_TYPES = {
    ".json": "application/json",
    ".gz": "application/gzip",
    ".xml": "application/xml",
    ".md": "text/markdown",
    ".csv": "text/csv",
}
TEXT_SUFFIXES = {".v", ".sv", ".spice", ".sp", ".cdl", ".sdf", ".spef", ".def",
                 ".lef", ".lib", ".log", ".txt", ".rpt", ".tcl", ".sdc"}

# A variable reference as `os.path.expandvars` (and so klt) reads one. `$12`
# is a generated net or cell name, not a variable.
ENV_REF_RE = re.compile(r"\$(?:([A-Za-z_]\w*)|\{([^}]*)\})", re.ASCII)
# The request keys that name a layout or a netlist to check.
LAYOUT_KEYS = {"file", "layout", "reference", "netlist"}


class ArtifactStoreError(RuntimeError):
    """The store is unavailable or refused; nothing was committed or written."""


def media_type_of(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in MEDIA_TYPES:
        return MEDIA_TYPES[suffix]
    return "text/plain" if suffix in TEXT_SUFFIXES else "application/octet-stream"


def tree_name(experiment: str, record_id: str, file: Path) -> str:
    """The intended tree path of one stored artifact of a recorded run."""
    return f"{RECORDS_DIR}/{experiment}/artifacts/{record_id}/{file.name}"


def run_manifest_for(name: str) -> Path | None:
    """The manifest that names the tree path `name`, or None when `name` is
    not an artifact path of a recorded run."""
    rel = _run_manifest_rel(name)
    return REPO_ROOT / rel if rel is not None else None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def preflight(klt: list[str] | None = None) -> None:
    """Raise `ArtifactStoreError` unless the broker env is set and klt can put."""
    klt = klt or ["klt"]
    if not os.environ.get("KLT_ARTIFACT_BROKER"):
        raise ArtifactStoreError("$KLT_ARTIFACT_BROKER is unset; refusing to store or commit evidence")
    try:
        proc = subprocess.run([*klt, "artifact", "put", "--help"], capture_output=True, text=True)
    except OSError as exc:
        raise ArtifactStoreError(f"cannot run klt: {exc}") from exc
    if proc.returncode != 0:
        raise ArtifactStoreError("this klt has no `artifact put`; upgrade klt (klayout-tools 7e3561f or later)")


def scratch_dir(record_id: str) -> Path:
    """A fresh (empty) git-ignored staging directory for one run's raw outputs."""
    path = SCRATCH / record_id
    if path.exists() and any(path.iterdir()):
        raise ArtifactStoreError(f"{path} is not empty; refusing to reuse a staging dir")
    path.mkdir(parents=True, exist_ok=True)
    return path


def manifest_path(experiment: str, record_id: str) -> Path:
    return MANIFEST_DIR / f"{experiment}-{record_id}.manifest.json"


def _read_entries(manifest: Path) -> list[dict]:
    try:
        errors, entries = manifest_errors(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ArtifactStoreError(f"unreadable manifest {manifest}: {exc}") from exc
    if errors:
        raise ArtifactStoreError(f"unusable manifest {manifest}: {'; '.join(errors)}")
    return entries


def _put(cmd: list[str], manifest: Path) -> None:
    """Run one `klt artifact put` into the staged `manifest`; raise on failure."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO_ROOT)
    except OSError as exc:
        raise ArtifactStoreError(f"`klt artifact put` failed ({exc}); no manifest written") from exc
    if proc.returncode != 0 or not manifest.is_file():
        detail = (proc.stderr.strip() or proc.stdout.strip())[-400:]
        raise ArtifactStoreError(f"`klt artifact put` failed ({detail}); no manifest written")


def store(experiment: str, record_id: str, files: list[Path],
          klt: list[str] | None = None, *, tree_paths: bool = False) -> tuple[Path, list[dict]]:
    """Store `files`; return (manifest path, manifest entries). On any failure
    raise `ArtifactStoreError` and leave no manifest behind.

    The manifest is built in a private directory under the git-ignored
    staging area and appears under `manifests/artifacts/` in one step, after
    everything else has succeeded. A run that fails or is interrupted
    therefore never leaves one there and can simply be repeated (`klt artifact
    put` of bytes the store already holds is harmless).

    With `tree_paths`, each entry is named by its intended tree path and
    carries a media type, and the manifest is published only after a live
    custody check of every entry (`verify_custody`)."""
    klt = klt or ["klt"]
    preflight(klt)
    if not files:
        raise ArtifactStoreError("no files to store")
    manifest = manifest_path(experiment, record_id)
    if manifest.exists():
        raise ArtifactStoreError(f"{manifest} already exists; refusing to overwrite")
    expect = {}
    if tree_paths:
        names = [tree_name(experiment, record_id, f) for f in files]
        if len(set(names)) != len(names):
            raise ArtifactStoreError("two files share a name; each stored artifact needs its own tree path")
        # Hashed before the puts: a file that changes underneath them then
        # fails the custody check instead of being stored as it happened to be.
        try:
            expect = {name: sha256_file(file) for file, name in zip(files, names)}
        except OSError as exc:
            raise ArtifactStoreError(f"cannot read a file to store: {exc}") from exc
    SCRATCH.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".manifest-", dir=SCRATCH) as staging:
        staged = Path(staging) / manifest.name
        put = [*klt, "artifact", "put", "--manifest", str(staged), "--format", "json"]
        if tree_paths:
            for file, name in zip(files, names):
                _put([*put, "--name", name, "--media-type", media_type_of(file), str(file)], staged)
        else:
            _put([*put, *[str(f) for f in files]], staged)
        entries = _read_entries(staged)
        if tree_paths:
            verify_custody(staged, klt, expect=expect)
        manifest.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(staged, manifest)  # atomic, and fails when the name is taken
        except FileExistsError as exc:
            raise ArtifactStoreError(
                f"{manifest} was written by another run; refusing to overwrite") from exc
        except OSError as exc:
            raise ArtifactStoreError(f"cannot publish {manifest}: {exc}") from exc
    return manifest, entries


def verify_custody(manifest: Path, klt: list[str] | None = None,
                   expect: dict[str, str] | None = None) -> list[dict]:
    """Live custody check: the store holds every entry of `manifest`.

    Runs the broker-backed `klt artifact verify` (stat, fetch and re-hash of
    each object) and requires `ok` for each exact `(name, sha256, size)` the
    manifest lists. `expect` maps entry names to the digests the caller is
    about to cite; each must be an entry of the manifest. A manifest already
    committed must still be the committed version: an entry deleted from the
    working copy would otherwise never be asked about. Raises
    `ArtifactStoreError` naming every entry that is missing, mismatched,
    unavailable or unreported -- one bad entry fails the whole manifest.
    Returns the verify report's entries."""
    klt = klt or ["klt"]
    if not os.environ.get("KLT_ARTIFACT_BROKER"):
        raise ArtifactStoreError(
            "$KLT_ARTIFACT_BROKER is unset; custody is established only by a live "
            "broker-backed verify (a local or offline check does not count)")
    manifest = Path(os.path.abspath(manifest))  # klt runs from the repo root
    rel = repo_name(REPO_ROOT, manifest)
    if rel is not None:
        try:
            error = manifest_of_record_error(REPO_ROOT, rel)
        except OSError as exc:
            raise ArtifactStoreError(f"custody not established for {manifest.name}: {exc}") from exc
        if error:
            raise ArtifactStoreError(f"custody not established for {manifest.name}: {error}")
    entries = _read_entries(manifest)
    wanted = [(e.get("name"), e.get("sha256"), e.get("size")) for e in entries]
    problems = [
        f"{name}: expected sha256:{digest.removeprefix('sha256:')} is not an entry of the manifest"
        for name, digest in (expect or {}).items()
        if (name, digest.removeprefix("sha256:")) not in {(n, s) for n, s, _ in wanted}
    ]
    # Never `--local`: that re-hashes files in a checkout and asks the store nothing.
    cmd = [*klt, "artifact", "verify", str(manifest), "--format", "json"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO_ROOT)
    except OSError as exc:
        raise ArtifactStoreError(f"cannot run klt: {exc}") from exc
    try:
        report = json.loads(proc.stdout)
        reported = report["entries"] if isinstance(report, dict) else None
    except (ValueError, KeyError):
        reported = None
    if not isinstance(reported, list):
        detail = (proc.stderr.strip() or proc.stdout.strip())[-400:]
        raise ArtifactStoreError(
            f"custody not established for {manifest.name}: `klt artifact verify` exited "
            f"{proc.returncode} with no per-entry report ({detail})")
    if report.get("mode") == "local":
        raise ArtifactStoreError(
            f"custody not established for {manifest.name}: the verify ran in local mode and "
            f"asked the store nothing")
    status = {
        (r.get("name"), r.get("sha256"), r.get("size")): r.get("status")
        for r in reported if isinstance(r, dict)
    }
    for key in wanted:
        if status.get(key) != "ok":
            problems.append(f"{key[0]} sha256:{key[1]}: {status.get(key) or 'not reported by the verify'}")
    problems.extend(
        f"{key[0]} sha256:{key[1]}: reported by the verify but not an entry of the manifest"
        for key in status if key not in wanted)
    if proc.returncode != 0 or report.get("status") != "ok":
        problems.append(f"`klt artifact verify` exited {proc.returncode}, status {report.get('status')!r}")
    if problems:
        raise ArtifactStoreError(
            f"custody not established for {manifest.name}: " + "; ".join(problems))
    return reported


def is_tracked(rel_path: str) -> bool:
    proc = subprocess.run(["git", "--literal-pathspecs", "ls-files", "-z", "--error-unmatch", "--", rel_path],
                          cwd=REPO_ROOT, capture_output=True)
    return proc.returncode == 0 and bool(proc.stdout)


def _canonical(name: str) -> str:
    """The repository-relative name git and the manifests are both asked about."""
    canonical = repo_name(REPO_ROOT, name)
    if canonical is None:
        raise ArtifactStoreError(f"{name} does not name a path inside this repository")
    return canonical


def _manifest_of_record(name: str) -> Path | None:
    """`run_manifest_for(name)`, refusing a changed copy of a committed one."""
    manifest = run_manifest_for(name)
    if manifest is not None:
        try:
            error = manifest_of_record_error(REPO_ROOT, manifest.relative_to(REPO_ROOT).as_posix())
        except OSError as exc:
            raise ArtifactStoreError(f"{name}: {exc}") from exc
        if error:
            raise ArtifactStoreError(f"{name}: {error}; restore it before reading stored evidence")
    return manifest


def has_stored_entry(name: str) -> bool:
    """A run may store only some outputs, or use legacy staging names."""
    name = _canonical(name)
    manifest = _manifest_of_record(name)
    return manifest is not None and manifest.is_file() and any(
        entry["name"] == name for entry in _read_entries(manifest))


def stored_entry(name: str) -> tuple[Path, dict]:
    """`(manifest, entry)` for the tree path `name`, from the run's own
    manifest. Raises `ArtifactStoreError` when no single entry names it."""
    name = _canonical(name)
    manifest = _manifest_of_record(name)
    if manifest is None:
        raise ArtifactStoreError(
            f"{name} is not a `{RECORDS_DIR}/<experiment>/artifacts/<record-id>/<file>` path")
    if not manifest.is_file():
        raise ArtifactStoreError(f"{name} is not in git and has no manifest {manifest.name}")
    named = [e for e in _read_entries(manifest) if e.get("name") == name]
    if len(named) != 1:
        raise ArtifactStoreError(f"{manifest.name} has {len(named)} entries named {name}; need exactly one")
    return manifest, named[0]


def _committed_mode(name: str) -> bool:
    """Whether git, not the store, holds the evidence named `name`.

    The index alone does not decide: `git add` of a local file over a stored
    object, or beside the committed manifest of a run that never stored it,
    would otherwise replace the evidence of record with unchecked bytes."""
    stored = has_stored_entry(name)
    if not is_tracked(name):
        return False
    if stored:
        raise ArtifactStoreError(
            f"{name} is both tracked by git and held in the artifact store; "
            f"unstage it (`git rm --cached`) and restore the stored object")
    manifest = run_manifest_for(name)
    if (manifest is not None and not in_head(REPO_ROOT, name)
            and in_head(REPO_ROOT, manifest.relative_to(REPO_ROOT).as_posix())):
        raise ArtifactStoreError(
            f"{name} is staged, but its run is already recorded in {manifest.name} without it")
    return True


def _refuse_symlink(path: Path, name: str) -> None:
    """`path` ends in the tree path `name`. Nothing on that part of it may be
    a symlink: a check would then read, or a restore write, some other file."""
    link = path
    for _ in Path(name).parts:
        if link.is_symlink():
            raise ArtifactStoreError(
                f"{name}: {link} is a symlink; a store-held artifact is a regular file at its tree path")
        link = link.parent


def restore(name: str, klt: list[str] | None = None, dest_root: Path | None = None) -> Path:
    """Return a verified local file for the tree path `name`, in any spelling
    (`./x` or an absolute path is the same artifact as `x`).

    A tracked file is returned as it is (the committed storage mode), unless
    the run's manifest says the store holds it (`_committed_mode`). A
    store-held one is fetched with `klt artifact get MANIFEST#NAME`, which
    writes only bytes whose sha256 and size match the manifest entry; the
    result is re-hashed here as well. It lands at its tree path, or under
    `dest_root` when given. Any fetch or hash failure raises
    `ArtifactStoreError` -- the caller stops, it does not read something else."""
    klt = klt or ["klt"]
    name = _canonical(name)
    if _committed_mode(name):
        path = REPO_ROOT / name
        if not path.is_file():
            raise ArtifactStoreError(f"{name} is tracked but missing from this checkout")
        return path
    manifest, entry = stored_entry(name)
    dest = (dest_root if dest_root is not None else REPO_ROOT) / name
    _refuse_symlink(dest, name)

    def verified() -> bool:
        return (dest.is_file() and dest.stat().st_size == entry.get("size")
                and sha256_file(dest) == entry.get("sha256"))

    if verified():
        return dest  # restored earlier and still the stored bytes
    if dest.exists():
        raise ArtifactStoreError(
            f"{dest} exists but is not the stored object sha256:{entry.get('sha256')}; "
            f"remove it before restoring")
    if not os.environ.get("KLT_ARTIFACT_BROKER"):
        raise ArtifactStoreError(
            f"{name} is held in the artifact store and $KLT_ARTIFACT_BROKER is unset; "
            f"it cannot be read here")
    cmd = [*klt, "artifact", "get", f"{manifest}#{name}", "-o", str(dest), "--format", "json"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO_ROOT)
    except OSError as exc:
        raise ArtifactStoreError(f"cannot run klt: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr.strip() or proc.stdout.strip())[-400:]
        raise ArtifactStoreError(f"`klt artifact get` failed for {name} ({detail})")
    if not verified():
        dest.unlink(missing_ok=True)
        raise ArtifactStoreError(
            f"{name}: the fetched bytes are not the stored object sha256:{entry.get('sha256')}")
    return dest


def _expand(value: str, keys: tuple[str, ...], request: Path) -> str:
    """`value` with `$VAR` and `~` expanded as klt expands a request path. An
    unset variable in a layout or netlist path is an error: nothing here can
    say which file it names. Elsewhere (a PDK path, say) it is left to klt."""
    unset = [name for name in (a or b for a, b in ENV_REF_RE.findall(value)) if name not in os.environ]
    if unset and keys and keys[-1] in LAYOUT_KEYS:
        raise ArtifactStoreError(
            f"{request}: `{'.'.join(keys)}` path {value!r} needs unset ${', $'.join(unset)}; "
            f"export it or use a literal path")
    return os.path.expanduser(os.path.expandvars(value))


def _request_inputs(request: Path) -> dict[str, bool]:
    """Map each recorded input to whether it may be a local LVS intermediate.

    Every string value of the request that names, from the request's own
    directory, `verification/records/<experiment>/artifacts/<record-id>/...`
    -- except under an `output` key, which names what the run writes. Variables
    and `~` are expanded as klt does (`_expand`). Otherwise the path
    is taken as the request spells it, so a symlink at a tree path cannot hide
    which artifact was asked for (`restore` refuses the link). A value that
    only reaches a tree path through a symlink elsewhere counts as well."""
    try:
        doc = json.loads(request.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ArtifactStoreError(f"unreadable request {request}: {exc}") from exc
    root = REPO_ROOT.resolve()
    found: dict[str, bool] = {}
    lvs = isinstance(doc, dict) and doc.get("schema") == "klt.lvs.request/1"

    def walk(value, keys=()) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, (*keys, k))
        elif isinstance(value, list):
            for v in value:
                walk(v, keys)
        elif isinstance(value, str) and "output" not in keys and value:
            spelled = request.parent.resolve() / _expand(value, keys, request)
            for path in (Path(os.path.normpath(spelled)), spelled.resolve()):
                if not path.is_relative_to(root):
                    continue
                rel = path.relative_to(root).as_posix()
                if run_manifest_for(rel) is not None:
                    # A reference, or any other use of the same path, still
                    # needs evidence even if it also appears as the layout.
                    local = lvs and keys == ("layout", "netlist") and path.suffix == ".spice"
                    found[rel] = found.get(rel, True) and local

    walk(doc)
    return found


def request_inputs(request: Path) -> list[str]:
    """The artifacts of recorded runs a klt request reads, as tree paths."""
    return list(_request_inputs(request))


def restore_request(request: Path, klt: list[str] | None = None) -> list[Path]:
    """Make every recorded-run artifact `request` reads available at its tree
    path: tracked files are left alone, store-held ones are fetched and
    verified (`restore`). Only the extracted SPICE layout feeding LVS may
    come from an earlier local step without a stored or tracked copy."""
    paths = []
    for name, intermediate in _request_inputs(request).items():
        path = REPO_ROOT / name
        if intermediate and path.is_file() and not is_tracked(name) and not has_stored_entry(name):
            _refuse_symlink(path, name)
            paths.append(path)
        else:
            paths.append(restore(name, klt))
    return paths


def restore_exceptions(block_manifest: Path, klt: list[str] | None = None) -> list[Path]:
    """Make the files klt opens for item 3's `foundry_cell_exceptions` the
    evidence of record before it grades.

    klt fetches a cited report or layout from the store, but evaluates an
    exception from the `layout` path on disk, unchecked. That file is restored
    or verified here (`restore`), and must be the stream item 3 is pinned to.
    The bare-cell files are restored when a run stored them; klt checks those
    against the exception's own hashes."""
    try:
        doc = json.loads(block_manifest.read_text(encoding="utf-8"))
        cited = doc["evidence"].get("3")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ArtifactStoreError(f"unreadable block manifest {block_manifest}: {exc}") from exc
    paths = []
    for entry in cited if isinstance(cited, list) else [cited]:
        exceptions = entry.get("foundry_cell_exceptions") if isinstance(entry, dict) else None
        for exc in exceptions if isinstance(exceptions, list) else []:
            if not isinstance(exc, dict) or not isinstance(exc.get("layout"), str) or not exc["layout"]:
                raise ArtifactStoreError(
                    f"{block_manifest}: item 3: a foundry-cell exception beside store-held evidence "
                    f"must name its `layout`")
            layout = restore(exc["layout"], klt)
            if f"sha256:{sha256_file(layout)}" != entry.get("content_hash"):
                raise ArtifactStoreError(
                    f"{exc['layout']}: a foundry-cell exception reads this layout, but item 3 is "
                    f"pinned to {entry.get('content_hash')}")
            paths.append(layout)
            for field in ("bare_cell_layout", "bare_cell_report"):
                name = repo_name(REPO_ROOT, exc[field]) if isinstance(exc.get(field), str) else None
                if name is not None and has_stored_entry(name):
                    paths.append(restore(name, klt))
    return paths


def summary_markdown(manifest: Path, entries: list[dict]) -> str:
    """A Markdown table (name, size, sha256 per object) for the record body."""
    rel = manifest.relative_to(REPO_ROOT) if manifest.is_relative_to(REPO_ROOT) else manifest
    lines = [f"Stored objects (manifest `{rel}`; bytes are not in git, fetch with "
             f"`klt artifact get`):", "", "| name | size | sha256 |", "|---|---|---|"]
    lines += [f"| `{e['name']}` | {e['size']} | `{e['sha256']}` |" for e in entries]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("args", nargs="*", metavar="ARG",
                    help="EXPERIMENT RECORD-ID FILE [FILE ...], or the tree paths of --restore")
    ap.add_argument("--klt", default="klt", help="klt command (default: klt)")
    ap.add_argument("--tree-paths", action="store_true",
                    help="name each stored file by its intended tree path and verify custody live")
    ap.add_argument("--verify-custody", metavar="MANIFEST", type=Path,
                    help="live broker-backed custody check of every entry of MANIFEST")
    ap.add_argument("--expect", metavar="NAME=sha256:HEX", action="append", default=[],
                    help="with --verify-custody: an entry name and digest that must be in the manifest")
    ap.add_argument("--restore", action="store_true",
                    help="fetch each store-held TREE_PATH with `klt artifact get` (tracked paths are left alone)")
    ap.add_argument("--restore-to", metavar="DIR", type=Path,
                    help="with --restore: restore under DIR instead of at the tree path")
    ap.add_argument("--restore-request", action="store_true",
                    help="restore every store-held artifact each klt REQUEST.json reads")
    ap.add_argument("--restore-exceptions", metavar="BLOCK_MANIFEST", type=Path,
                    help="restore or verify the layouts item 3's foundry_cell_exceptions read")
    args = ap.parse_args(argv)
    klt = shlex.split(args.klt)
    try:
        if args.verify_custody is not None:
            if args.args or args.restore or args.tree_paths:
                ap.error("--verify-custody takes a manifest and optional --expect only")
            expect = {}
            for spec in args.expect:
                name, sep, digest = spec.partition("=")
                if not sep or not name or not digest:
                    ap.error(f"--expect needs NAME=sha256:HEX, got {spec!r}")
                expect[name] = digest
            for entry in verify_custody(args.verify_custody, klt, expect):
                print(f"ok  {entry.get('sha256')}  {entry.get('size')}  {entry.get('name')}")
            print(f"custody established: {args.verify_custody} ({len(expect)} expected digest(s) present)")
            return 0
        if args.restore_exceptions is not None:
            if args.args or args.restore or args.restore_request or args.tree_paths or args.expect or args.restore_to:
                ap.error("--restore-exceptions takes one block manifest only")
            for path in restore_exceptions(args.restore_exceptions, klt):
                print(path)
            return 0
        if args.restore_request:
            if not args.args or args.restore or args.tree_paths or args.expect or args.restore_to:
                ap.error("--restore-request takes one or more klt request files")
            for request in args.args:
                for path in restore_request(Path(request), klt):
                    print(path)
            return 0
        if args.restore:
            if not args.args or args.tree_paths or args.expect:
                ap.error("--restore takes one or more tree paths")
            for name in args.args:
                print(restore(name, klt, args.restore_to))
            return 0
        if args.expect or args.restore_to:
            ap.error("--expect needs --verify-custody; --restore-to needs --restore")
        if len(args.args) < 3:
            ap.error("EXPERIMENT RECORD-ID FILE [FILE ...] are required")
        experiment, record_id, *files = args.args
        manifest, entries = store(experiment, record_id, [Path(f) for f in files], klt,
                                  tree_paths=args.tree_paths)
    except ArtifactStoreError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(summary_markdown(manifest, entries), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
