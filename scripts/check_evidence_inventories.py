#!/usr/bin/env python3
"""Freshness checker for the T1 item 1/2/9/10 attestations (issue #83).

`klt signoff` grades items 1, 2, 9 and 10 from artifact-anchored `generic`
envelopes under `manifests/evidence/` (klayout-tools#2718): each envelope
names one audited file and its sha256, the manifest pins the same hash, and
the grader re-hashes that one file. It does NOT read the file. So for an
inventory (a text file listing other files), the grader only notices an edit
to the inventory itself -- an RTL change that leaves `design-sources.txt`
untouched would still grade item 1 `met` while the inventory describes bytes
that no longer exist. That is the gap this script closes: it reads every
inventory and checks that what it says is still true of the tree.

Inventory directives (one per line, at column 0; every other line is prose):

    sha256:<64 hex>  <path>       the file's bytes are exactly these
    link  <path> -> <target>      <path> is a symlink to <target>
    file  <path>                  the file exists (content not pinned)
    heading  <path> :: <line>     the file has a line equal to <line>
                                  (leading/trailing blanks ignored)
    experiment  <name>            (testbenches.txt) a bench line for the
                                  evidence directory verification/records/<name>

Checks:

1. Every directive in every `manifests/evidence/*.txt` holds.
2. The `experiment` lines of `testbenches.txt` name exactly the experiment
   directories under `verification/records/` -- a new kind of recorded
   measurement cannot land without a bench line, and a line cannot outlive
   its directory.
3. Every `manifests/evidence/*.json` is a passing `generic` envelope with an
   integer `t1_item` in {1, 2, 8, 9, 10} (item 8 may also be `fail`), whose `provenance.input` names a file (or, for a file-set envelope such as klt 0.9.0's item 1, a list of them under `paths`)
   that re-hashes to its `content_hash`, and the manifest cites that envelope
   for that item with the same pin. An envelope whose input is an
   `artifact:` URI (issue #1140: the routed GDS of item 2 held in the
   artifact store) has no file to re-hash here; the URI must be named by a
   manifest under `manifests/artifacts/` whose entry stores exactly that
   `content_hash`. That is a reference check, offline -- the bytes are
   verified where the store is reachable.
4. The manifest cites items 1, 2, 8, 9 and 10 only through such envelopes (no
   native envelope, which would carry no information about the item).
5. Every per-file pin inside an envelope's `attestation.checks` (each entry
   with a `path` and a `content_hash`) still matches the tree (issue #507).
   `klt signoff --attest` hashes every inventoried file into those pins, but
   the grader only re-reads them at `--check` time, so an edit to an attested
   file -- `README.md` is the recurring case -- otherwise lands green here and
   fails later in CI's re-attest step. A mismatch names the file and the
   re-mint command. Like checks 2-4 this runs only in the unrestricted run:
   the restricted (`--inventory`) run is what an attestation itself invokes,
   and it must not trip mid re-mint on the very pins it is refreshing.

Zero dependencies beyond the Python 3 standard library.

Attested use (issue #361): `klt signoff --attest 1|10` runs this script as a
freshness / audit command (manifests/attest/item*.json). Those commands pass
`--inventory NAME` (repeatable), which runs only check 1 on the named
`manifests/evidence/NAME` files and skips checks 2-4. Checks 3-4 compare the
envelopes with the manifest, and an attestation run is what produces those
envelopes, so running them inside it would fail on the very re-mint it is part
of. The unrestricted run (`npm run lint`, CI records job) keeps all four.

Usage:
    python3 scripts/check_evidence_inventories.py [--repo-root DIR] [--inventory NAME]...

Exit codes: 0 pass, 1 a check failed, 2 usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent
EVIDENCE_DIR = "manifests/evidence"
MANIFEST = "manifests/sg13cmos5l-protocol-emulator.json"
RECORDS_DIR = "verification/records"
ARTIFACT_MANIFEST_DIR = "manifests/artifacts"
BOUND_ITEMS = {1, 2, 8, 9, 10}
# Item 8 is the generated characterization report; its envelope honestly says
# `fail` while any spec row fails, so it may be `pass` or `fail`.
FAILABLE_ITEMS = {8}

SHA_LINE = re.compile(r"^sha256:([0-9a-f]{64})\s+(\S+)\s*$")
LINK_LINE = re.compile(r"^link\s+(\S+)\s+->\s+(\S+)\s*$")
FILE_LINE = re.compile(r"^file\s+(\S+)\s*$")
HEADING_LINE = re.compile(r"^heading\s+(\S+)\s+::\s+(.+?)\s*$")
EXPERIMENT_LINE = re.compile(r"^experiment\s+(\S+)")
DIRECTIVE_START = re.compile(r"^(sha256:|link\s|file\s|heading\s|experiment\s)")


def sha256_hex(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inside(root: Path, rel: str) -> Path | None:
    """`root/rel` if it is a repo-relative path that stays inside root."""
    if rel.startswith("/") or ".." in rel.split("/"):
        return None
    return root / rel


def check_inventory(root: Path, inv: Path) -> tuple[list[str], set[str]]:
    errors: list[str] = []
    experiments: set[str] = set()
    name = inv.relative_to(root).as_posix()
    for n, line in enumerate(inv.read_text(encoding="utf-8").splitlines(), 1):
        where = f"{name}:{n}"
        if not DIRECTIVE_START.match(line):
            continue
        if m := SHA_LINE.match(line):
            want, rel = m.groups()
            p = inside(root, rel)
            if p is None or not p.is_file():
                errors.append(f"{where}: `{rel}` is not a file in the tree")
            elif (got := sha256_hex(p)) != want:
                errors.append(
                    f"{where}: `{rel}` changed since the inventory was written "
                    f"(listed sha256:{want[:12]}..., now sha256:{got[:12]}...)"
                )
        elif m := LINK_LINE.match(line):
            rel, target = m.groups()
            p = inside(root, rel)
            if p is None or not p.is_symlink():
                errors.append(f"{where}: `{rel}` is not a symlink")
            elif (got := p.readlink().as_posix()) != target:
                errors.append(f"{where}: `{rel}` points at `{got}`, inventory says `{target}`")
        elif m := FILE_LINE.match(line):
            rel = m.group(1)
            p = inside(root, rel)
            if p is None or not p.is_file():
                errors.append(f"{where}: `{rel}` is not a file in the tree")
        elif m := HEADING_LINE.match(line):
            rel, heading = m.groups()
            p = inside(root, rel)
            if p is None or not p.is_file():
                errors.append(f"{where}: `{rel}` is not a file in the tree")
            elif heading.strip() not in (
                ln.strip() for ln in p.read_text(encoding="utf-8").splitlines()
            ):
                errors.append(f"{where}: `{rel}` no longer has the line `{heading}`")
        elif m := EXPERIMENT_LINE.match(line):
            experiments.add(m.group(1))
        else:
            errors.append(f"{where}: malformed directive: {line!r}")
    return errors, experiments


def recorded_experiments(root: Path) -> set[str]:
    base = root / RECORDS_DIR
    if not base.is_dir():
        return set()
    return {d.name for d in base.iterdir() if (d / "records").is_dir()}


def envelope_input(root: Path, env_path: Path, inp) -> Path | None:
    path = inp.get("path") if isinstance(inp, dict) else None
    if isinstance(path, str):
        return inside(env_path.parent, path) if not path.startswith("/") else None
    if isinstance(path, dict) and path.get("scope") == "repo" and isinstance(path.get("path"), str):
        return inside(root, path["path"])
    return None


def envelope_input_set(root: Path, env_path: Path, inp) -> list[tuple[Path, str]] | None:
    """An envelope's cited input(s) as `(file, expected_sha256)` pairs, or
    `None` if `provenance.input` is not a shape we recognise.

    `klt signoff --attest` emits two shapes, and both appear under
    `manifests/evidence/`:

    * **one cited file** -- `provenance.input.path` naming the attestation
      inventory or the audited artifact, with `provenance.input.content_hash`
      the sha256 of exactly that file. Items 2, 8, 9 and 10 use this.
    * **a cited file SET** -- `provenance.input.paths`, a list of
      `{path, content_hash}` entries, with `provenance.input.content_hash` a
      digest klt computes over the whole set rather than any one file. klt
      0.9.0 produces this for T1 item 1, whose inventory names source/derived
      file sets instead of a single artifact; an envelope minted at 0.9.0 is
      therefore unreadable by the single-file rule alone (issue #371, the move
      to the fleet klayout-tools version).

    For the set shape this verifies every member against its own recorded
    hash. The set digest itself is klt's, and `klt signoff --attest --check`
    is what re-derives it -- this script deliberately does not reimplement
    another tool's hashing rule.
    """
    if not isinstance(inp, dict):
        return None
    paths = inp.get("paths")
    if paths is None:
        target = envelope_input(root, env_path, inp)
        want = inp.get("content_hash")
        if target is None or not isinstance(want, str):
            return None
        return [(target, want)]
    if not isinstance(paths, list) or not paths:
        return None
    pairs: list[tuple[Path, str]] = []
    for entry in paths:
        if not isinstance(entry, dict):
            return None
        target = envelope_input(root, env_path, entry)
        want = entry.get("content_hash")
        if target is None or not isinstance(want, str):
            return None
        pairs.append((target, want))
    return pairs


def stored_input_uri(inp) -> str | None:
    """The `artifact:` URI an envelope names as its single input, or None."""
    if not isinstance(inp, dict) or "paths" in inp:
        return None
    path = inp.get("path")
    if isinstance(path, dict):
        path = path.get("path")
    return path if isinstance(path, str) and path.startswith("artifact:") else None


def check_stored_input(root: Path, rel: str, uri: str, want) -> list[str]:
    """A store-held input (issue #1140): `uri` must be named by a committed
    store manifest whose entry records the envelope's `content_hash`."""
    import check_artifact_manifests as cam  # sibling script; stdlib only

    owners = []
    for manifest in sorted((root / ARTIFACT_MANIFEST_DIR).glob("*.manifest.json")):
        try:
            _, entries = cam.manifest_errors(manifest.read_text(encoding="utf-8"))
        except OSError:
            continue
        owners += [(manifest.relative_to(root).as_posix(), e) for e in entries if e["uri"] == uri]
    if not owners:
        return [
            f"{rel}: provenance.input names `{uri}`, which no manifest under "
            f"{ARTIFACT_MANIFEST_DIR}/ names -- a store-held input is cited through "
            f"its committed manifest"
        ]
    return [
        f"{rel}: the envelope records {want} for `{uri}`, but `{manifest}` stores "
        f"sha256:{entry['sha256']} under it -- refresh the envelope, the manifest pin "
        f"and the signoff record together"
        for manifest, entry in owners
        if want != f"sha256:{entry['sha256']}"
    ]


def check_attestation_pins(root: Path, rel: str, item: int, env: dict) -> list[str]:
    """Check 5: every per-file pin in an envelope's `attestation.checks` still
    holds (issue #507).

    `klt signoff --attest --check` re-hashes these files in CI, so a drifted
    pin is a real gate failure -- but before this check the unrestricted run
    passed on a drifted tree, so the drift surfaced only as a late CI failure
    instead of a local `npm run lint` one. Entries without both a `path` and a
    `content_hash` (command outcomes, environment pins) carry no file pin and
    are skipped.
    """
    errors: list[str] = []
    checks = (env.get("attestation") or {}).get("checks")
    if not isinstance(checks, list):
        return errors
    for entry in checks:
        if not isinstance(entry, dict):
            continue
        path = entry.get("path")
        want = entry.get("content_hash")
        if not isinstance(path, str) or not isinstance(want, str):
            continue
        target = inside(root, path)
        if target is None or not target.is_file():
            errors.append(
                f"{rel}: attestation check pins `{path}`, which is not a file in "
                f"the tree -- re-attest item {item} per manifests/README.md"
            )
            continue
        if (got := f"sha256:{sha256_hex(target)}") != want:
            errors.append(
                f"{rel}: `{path}` changed since the envelope attested it "
                f"(pinned sha256:{want.removeprefix('sha256:')[:12]}..., "
                f"now sha256:{got.removeprefix('sha256:')[:12]}...) -- an edit to "
                f"an attested file must land together with a re-attest of item "
                f"{item}: klt signoff --attest {item} "
                f"--inventory manifests/attest/item{item}.json -o {rel} "
                f"--skip-local-only, then the signoff-baseline round it stales "
                f"(the re-mint order is manifests/README.md)"
            )
    return errors


def check_envelopes(root: Path, manifest: dict) -> tuple[list[str], set[int]]:
    errors: list[str] = []
    bound: set[int] = set()
    evidence = manifest.get("evidence", {}) if isinstance(manifest, dict) else {}
    for env_path in sorted((root / EVIDENCE_DIR).glob("*.json")):
        rel = env_path.relative_to(root).as_posix()
        try:
            env = json.loads(env_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{rel}: not readable JSON ({exc})")
            continue
        item = env.get("t1_item")
        allowed = ("pass", "fail") if item in FAILABLE_ITEMS else ("pass",)
        if env.get("kind") != "generic" or env.get("status") not in allowed:
            errors.append(f"{rel}: expected kind `generic`, status {' or '.join(f'`{s}`' for s in allowed)}")
        if not isinstance(item, int) or isinstance(item, bool) or item not in BOUND_ITEMS:
            errors.append(f"{rel}: t1_item must be one of {sorted(BOUND_ITEMS)}, got {item!r}")
            continue
        inp = (env.get("provenance") or {}).get("input") or {}
        want = inp.get("content_hash")
        uri = stored_input_uri(inp)
        pairs = [] if uri is not None else envelope_input_set(root, env_path, inp)
        if uri is not None:
            errors += check_stored_input(root, rel, uri, want)
        elif pairs is None or any(not target.is_file() for target, _ in pairs):
            errors.append(
                f"{rel}: provenance.input does not name a file (or file set) in the tree"
            )
        else:
            for target, expected in pairs:
                if expected != f"sha256:{sha256_hex(target)}":
                    errors.append(
                        f"{rel}: `{target.relative_to(root).as_posix()}` no longer hashes to the "
                        f"hash the envelope records for it -- refresh the envelope, the manifest "
                        f"pin and the signoff record together"
                    )
        errors += check_attestation_pins(root, rel, item, env)
        cite = evidence.get(str(item))
        if not isinstance(cite, dict) or cite.get("file") != rel:
            errors.append(f"{rel}: the manifest does not cite this envelope for item {item}")
        elif cite.get("content_hash") != want:
            errors.append(
                f"{rel}: the manifest pins {cite.get('content_hash')} for item {item}, "
                f"the envelope records {want}"
            )
        else:
            bound.add(item)
    for item in sorted(BOUND_ITEMS):
        cite = evidence.get(str(item))
        if cite is not None and item not in bound:
            errors.append(
                f"{MANIFEST}: item {item} is cited, but not through a valid envelope under "
                f"{EVIDENCE_DIR}/ (a native envelope says nothing about this item)"
            )
    return errors, bound


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo-root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument(
        "--inventory",
        action="append",
        default=[],
        metavar="NAME",
        help=f"check only {EVIDENCE_DIR}/NAME (repeatable); skips checks 2-4",
    )
    args = ap.parse_args(argv)
    root = args.repo_root.resolve()

    errors: list[str] = []
    inventories = sorted((root / EVIDENCE_DIR).glob("*.txt"))
    if args.inventory:
        names = {i.name: i for i in inventories}
        unknown = sorted(set(args.inventory) - set(names))
        if unknown:
            print(f"FAIL: no such inventory under {EVIDENCE_DIR}/: {', '.join(unknown)}")
            return 1
        inventories = [names[n] for n in sorted(set(args.inventory))]
        for inv in inventories:
            errors += check_inventory(root, inv)[0]
        if errors:
            print("FAIL: evidence inventories do not describe the tree:")
            for e in errors:
                print(f"  - {e}")
            return 1
        print(f"PASS: {len(inventories)} inventories hold (restricted run: {', '.join(i.name for i in inventories)})")
        return 0
    tb_experiments: set[str] | None = None
    for inv in inventories:
        errs, exps = check_inventory(root, inv)
        errors += errs
        if inv.name == "testbenches.txt":
            tb_experiments = exps
    if tb_experiments is not None:
        on_disk = recorded_experiments(root)
        for missing in sorted(on_disk - tb_experiments):
            errors.append(
                f"{EVIDENCE_DIR}/testbenches.txt: no `experiment {missing}` line for "
                f"{RECORDS_DIR}/{missing}/ -- name its bench and cold-start command"
            )
        for extra in sorted(tb_experiments - on_disk):
            errors.append(
                f"{EVIDENCE_DIR}/testbenches.txt: `experiment {extra}` names no directory "
                f"under {RECORDS_DIR}/"
            )

    try:
        manifest = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"{MANIFEST}: not readable JSON ({exc})")
        manifest = {}
    env_errors, bound = check_envelopes(root, manifest)
    errors += env_errors

    if errors:
        print("FAIL: evidence inventories do not describe the tree:")
        for e in errors:
            print(f"  - {e}")
        return 1
    print(
        f"PASS: {len(inventories)} inventories hold; items "
        f"{', '.join(str(i) for i in sorted(bound)) or 'none'} bound through "
        f"{EVIDENCE_DIR}/"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
