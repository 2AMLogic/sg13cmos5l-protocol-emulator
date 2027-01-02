#!/usr/bin/env python3
"""Self-test for `scripts/check_evidence_inventories.py` (issue #83).

Builds a small throwaway tree (a manifest, an inventory with one directive of
each kind, its envelope, one recorded experiment), confirms the REAL shipped
checker passes on it, then applies one mutation per case and asserts the
checker fails naming the right thing. Nothing is monkeypatched: the checker
runs as a subprocess with `--repo-root`.

Zero dependencies beyond the Python 3 standard library.

Usage:
    python3 scripts/test_check_evidence_inventories.py
Exit codes: 0 all cases behave as specified, 1 at least one did not.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

CHECKER = Path(__file__).resolve().parent / "check_evidence_inventories.py"
MANIFEST = "manifests/sg13cmos5l-protocol-emulator.json"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def bind(root: Path, item: int, inv_rel: str, env_name: str) -> None:
    """(Re)write the envelope for `inv_rel` and the manifest pin to match."""
    h = "sha256:" + sha((root / inv_rel).read_bytes())
    env = {
        "schema_version": 1,
        "kind": "generic",
        "status": "pass",
        "t1_item": item,
        "provenance": {"input": {"path": Path(inv_rel).name, "content_hash": h}},
    }
    write(root, f"manifests/evidence/{env_name}", json.dumps(env))
    mpath = root / MANIFEST
    manifest = json.loads(mpath.read_text()) if mpath.exists() else {"evidence": {}}
    manifest["evidence"][str(item)] = {"file": f"manifests/evidence/{env_name}", "content_hash": h}
    write(root, MANIFEST, json.dumps(manifest))


def build(root: Path) -> None:
    write(root, "rtl/core.v", "module core; endmodule\n")
    os.symlink("../rtl/core.v", root / "src_core.v")
    write(root, "README.md", "# block\n\n## License\n")
    write(root, "verification/records/demo/records/.keep", "")
    inv = (
        "# design sources\n"
        f"sha256:{sha(b'module core; endmodule' + chr(10).encode())}  rtl/core.v\n"
        "link  src_core.v -> ../rtl/core.v\n"
        "file  README.md\n"
        "heading  README.md :: ## License\n"
        "experiment  demo  (bench: a prose tail is allowed)\n"
    )
    write(root, "manifests/evidence/testbenches.txt", inv)
    bind(root, 9, "manifests/evidence/testbenches.txt", "testbenches.json")
    bind_hygiene(root)


def bind_hygiene(root: Path) -> None:
    """An item-10 envelope whose `attestation.checks` hash-pin files -- the
    shape `klt signoff --attest 10` writes and issue #507's drift check reads.
    The clean case covers fresh pins; the mutations below drift them."""
    write(root, "manifests/evidence/hygiene.txt", "# hygiene inventory\n")
    inv_h = "sha256:" + sha((root / "manifests/evidence/hygiene.txt").read_bytes())
    env = {
        "schema_version": 1,
        "kind": "generic",
        "status": "pass",
        "t1_item": 10,
        "attestation": {
            "checks": [
                {
                    "check": "present",
                    "role": "hygiene",
                    "path": "README.md",
                    "passed": True,
                    "content_hash": "sha256:" + sha((root / "README.md").read_bytes()),
                },
                {
                    "check": "command",
                    "role": "audit",
                    "name": "lint",
                    "argv": ["npm", "run", "lint"],
                    "cwd": ".",
                    "exit_status": 0,
                    "passed": True,
                    "local_only": True,
                },
            ]
        },
        "provenance": {"input": {"path": "hygiene.txt", "content_hash": inv_h}},
    }
    write(root, "manifests/evidence/hygiene.json", json.dumps(env))
    mpath = root / MANIFEST
    manifest = json.loads(mpath.read_text())
    manifest["evidence"]["10"] = {
        "file": "manifests/evidence/hygiene.json",
        "content_hash": inv_h,
    }
    write(root, MANIFEST, json.dumps(manifest))


def edit_readme_but_keep_inventory_headings(root: Path) -> None:
    """Edit README.md in a way no .txt inventory directive notices (the file
    and its headings are intact) -- only the attestation pin can catch it."""
    write(root, "README.md", "# block\n\n## License\n\n## Added\n")


ARGS: list[str] = []


def run(root: Path) -> tuple[int, str]:
    p = subprocess.run(
        [sys.executable, str(CHECKER), "--repo-root", str(root), *ARGS],
        capture_output=True, text=True,
    )
    return p.returncode, p.stdout + p.stderr


def case(name, mutate, expect_rc, expect_text) -> bool:
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        build(root)
        mutate(root)
        rc, out = run(root)
    ok = rc == expect_rc and expect_text in out
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f"\n  rc={rc}\n{out}"))
    return ok


def edit_inventory(root: Path) -> None:
    p = root / "manifests/evidence/testbenches.txt"
    p.write_text(p.read_text() + "# an added prose line\n")


def edit_and_rebind(root: Path) -> None:
    write(root, "rtl/core.v", "module core2; endmodule\n")
    bind(root, 9, "manifests/evidence/testbenches.txt", "testbenches.json")


def native_cite(root: Path) -> None:
    m = json.loads((root / MANIFEST).read_text())
    m["evidence"]["10"] = {"file": "verification/records/demo/drc.json", "content_hash": "sha256:" + "0" * 64}
    write(root, MANIFEST, json.dumps(m))


def wrong_item(root: Path) -> None:
    p = root / "manifests/evidence/testbenches.json"
    env = json.loads(p.read_text())
    env["t1_item"] = 10
    p.write_text(json.dumps(env))


# --- klt 0.9.0's file-SET envelope shape (issue #371) ----------------------
# `klt signoff --attest 1` at the fleet klayout-tools version records every
# inventoried file under `provenance.input.paths`, each with its own hash, and
# makes `provenance.input.content_hash` a digest over the whole set rather
# than the sha256 of any single file. The checker must verify each member
# against its own recorded hash, and must not read the set digest as if it
# were one file's.


def bind_set(root: Path, item: int, rels: list[str], env_name: str, set_digest: str) -> None:
    env = {
        "schema_version": 1,
        "kind": "generic",
        "status": "pass",
        "t1_item": item,
        "provenance": {
            "input": {
                "paths": [
                    {
                        "path": {"path": rel, "scope": "repo"},
                        "content_hash": "sha256:" + sha((root / rel).read_bytes()),
                    }
                    for rel in rels
                ],
                "content_hash": set_digest,
            }
        },
    }
    write(root, f"manifests/evidence/{env_name}", json.dumps(env))
    mpath = root / MANIFEST
    manifest = json.loads(mpath.read_text())
    manifest["evidence"][str(item)] = {
        "file": f"manifests/evidence/{env_name}",
        "content_hash": set_digest,
    }
    write(root, MANIFEST, json.dumps(manifest))


SET_DIGEST = "sha256:" + "a" * 64


def add_set_envelope(root: Path) -> None:
    bind_set(root, 1, ["rtl/core.v", "README.md"], "design-sources.json", SET_DIGEST)


def set_envelope_member_stale(root: Path) -> None:
    add_set_envelope(root)
    # Edit a member AFTER the envelope recorded its hash. The inventory .txt
    # does not list rtl/core.v for item 1 here, so only the set member check
    # can catch this.
    write(root, "README.md", "# block\n\n## License\n\n## Added\n")


def set_envelope_empty_paths(root: Path) -> None:
    add_set_envelope(root)
    p = root / "manifests/evidence/design-sources.json"
    env = json.loads(p.read_text())
    env["provenance"]["input"]["paths"] = []
    p.write_text(json.dumps(env))


GDS_BYTES = b"routed layout stream\n"


def add_stored_layout(root: Path, *, cited: bytes = GDS_BYTES, with_manifest: bool = True) -> None:
    """Item 2 bound to a routed GDS held in the artifact store (issue #1140):
    the envelope names the object by its `artifact:` URI, and only the store
    manifest is in the tree. `cited` is what the envelope and the block
    manifest pin; the store holds GDS_BYTES."""
    digest = sha(GDS_BYTES)
    uri = f"artifact:evidence/owner__repo/{digest[:2]}/{digest}"
    pin = "sha256:" + sha(cited)
    env = {"schema_version": 1, "kind": "generic", "status": "pass", "t1_item": 2,
           "provenance": {"input": {"content_hash": pin, "path": {"path": uri, "scope": "repo"}}}}
    write(root, "manifests/evidence/layout-gds.json", json.dumps(env))
    manifest = json.loads((root / MANIFEST).read_text())
    manifest["evidence"]["2"] = {"file": "manifests/evidence/layout-gds.json", "content_hash": pin}
    write(root, MANIFEST, json.dumps(manifest))
    if with_manifest:
        name = "verification/records/layout/artifacts/20270102-000000-abc1234/layout.gds"
        write(root, "manifests/artifacts/layout-20270102-000000-abc1234.manifest.json", json.dumps({
            "schema_version": 1, "entries": [{
                "sha256": digest, "size": len(GDS_BYTES), "kind": "evidence", "name": name,
                "media_type": "application/octet-stream", "producer": {"tool": "klt", "version": "0.0.0-selftest", "loom.repo": "owner/repo", "commit": None},
                "uri": uri}]}))


CASES = [
    ("clean tree passes", lambda r: None, 0, "PASS"),
    ("layout envelope bound to a store-held GDS passes (issue #1140)", add_stored_layout, 0, "PASS"),
    ("store-held GDS that no manifest names fails (issue #1140)",
     lambda r: add_stored_layout(r, with_manifest=False), 1, "which no manifest under manifests/artifacts/ names"),
    ("store-held GDS one byte away from the cited one fails (issue #1140)",
     lambda r: add_stored_layout(r, cited=b"Routed layout stream\n"), 1,
     f"stores sha256:{sha(GDS_BYTES)} under it"),
    ("listed file edited", lambda r: write(r, "rtl/core.v", "module core2; endmodule\n"), 1, "`rtl/core.v` changed"),
    ("source edit not cured by re-binding the envelope alone", edit_and_rebind, 1, "`rtl/core.v` changed"),
    ("listed file removed", lambda r: (r / "README.md").unlink(), 1, "`README.md` is not a file"),
    ("symlink retargeted", lambda r: ((r / "src_core.v").unlink(), os.symlink("../x.v", r / "src_core.v")), 1, "points at `../x.v`"),
    ("heading dropped", lambda r: write(r, "README.md", "# block\n"), 1, "no longer has the line `## License`"),
    ("new experiment without a bench line", lambda r: write(r, "verification/records/new/records/.keep", ""), 1, "no `experiment new` line"),
    ("inventory edited, envelope not refreshed", edit_inventory, 1, "no longer hashes to the hash the envelope records for it"),
    ("item cited through a native envelope", native_cite, 1, "item 10 is cited, but not through a valid envelope"),
    ("envelope declares another item", wrong_item, 1, "does not cite this envelope for item 10"),
    ("file-set envelope (klt 0.9.0 item 1) passes", add_set_envelope, 0, "PASS"),
    ("file-set envelope with a stale member fails", set_envelope_member_stale, 1,
     "no longer hashes to the hash the envelope records for it"),
    ("file-set envelope with an empty paths list fails", set_envelope_empty_paths, 1,
     "does not name a file (or file set) in the tree"),
    ("attested file edited, envelope not re-attested (issue #507)",
     edit_readme_but_keep_inventory_headings, 1,
     "`README.md` changed since the envelope attested it"),
    ("attestation drift names the re-mint command (issue #507)",
     edit_readme_but_keep_inventory_headings, 1,
     "klt signoff --attest 10 --inventory manifests/attest/item10.json -o manifests/evidence/hygiene.json"),
    ("attested file removed fails the pin check (issue #507)",
     lambda r: (r / "README.md").unlink(), 1,
     "attestation check pins `README.md`, which is not a file"),
]


# The restricted run (`--inventory NAME`, issue #361) is what the klt
# attestation inventories invoke: it checks the named .txt only, so a stale
# envelope/manifest pin (which the attestation is about to refresh) must not
# fail it, while an edited listed file still must.
RESTRICTED = [
    ("restricted run passes on a clean tree", lambda r: None, 0, "restricted run"),
    ("restricted run ignores a stale envelope", edit_inventory, 0, "restricted run"),
    ("restricted run still catches an edited file", lambda r: write(r, "rtl/core.v", "module core2; endmodule\n"), 1, "`rtl/core.v` changed"),
    ("restricted run ignores a drifted attestation pin (issue #507)",
     edit_readme_but_keep_inventory_headings, 0, "restricted run"),
    ("restricted run on an unknown inventory", lambda r: None, 1, "no such inventory"),
]


def main() -> int:
    results = [case(*c) for c in CASES]
    ARGS[:] = ["--inventory", "testbenches.txt"]
    results += [case(*c) for c in RESTRICTED[:4]]
    ARGS[:] = ["--inventory", "nope.txt"]
    results += [case(*c) for c in RESTRICTED[4:]]
    ARGS[:] = []
    print(f"{sum(results)}/{len(results)} cases as specified")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
