#!/usr/bin/env python3
"""Run `scripts/run_silicon_assurance.py` on the DRC report of record (#1140).

Track 6 of the audit reads the live `librelane-gds-signoff-check` record's
`klt-drc.json` at its tree path and binds it to the audited GDS by a field
inside the report. It does not hash the report itself, so a local copy of a
store-held report that was altered anywhere else would pass.

This is the way to run the audit. Before it starts, each live record's report
goes through `artifact_store.restore`: a tracked report must be unchanged from
git, a store-held one is fetched when absent, and a copy already on disk must
have the exact sha256 and size of its manifest entry. Any failure stops here.
All arguments go to the audit unchanged, except `--klt-drc-json`, which would
read some other file and is refused.

An audit run directly still cannot be published on altered bytes:
`scripts/check_artifact_manifests.py` (`npm run lint`) compares the digest in
`docs/data/silicon_assurance_summary.json` with the report of record.

The check is not inside `run_silicon_assurance.py` because live gate-level
records hash that file as an input; editing it stales simulations it does not
change.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "verification"))

import artifact_store  # noqa: E402

EXPERIMENT = "librelane-gds-signoff-check"
META_RE = re.compile(r"<!--\s*record-meta\s*(\{.*?\})\s*-->", re.S)


def live_record_ids(root: Path) -> list[str]:
    """Records of the layout check that no other record supersedes."""
    ids, superseded = [], set()
    for record in sorted((root / "verification/records" / EXPERIMENT / "records").glob("*.md")):
        ids.append(record.stem)
        meta = META_RE.search(record.read_text(encoding="utf-8"))
        old = json.loads(meta.group(1)).get("supersedes") if meta else None
        superseded.update([old] if isinstance(old, str) else old or [])
    return [rid for rid in ids if rid not in superseded]


def verified_reports(klt: list[str] | None = None) -> list[Path]:
    """Every live record's `klt-drc.json`, each checked against git or its
    stored entry. Raises `ArtifactStoreError` on the first that is not."""
    root = artifact_store.REPO_ROOT
    reports = []
    for rid in live_record_ids(root):
        name = f"verification/records/{EXPERIMENT}/artifacts/{rid}/klt-drc.json"
        manifest = artifact_store.run_manifest_for(name)
        manifest_rel = manifest.relative_to(root).as_posix()
        # Check for deletions before deciding this run never had a report.
        committed = ["git", "diff", "--quiet", "HEAD", "--", name, manifest_rel]
        if subprocess.run(committed, cwd=root).returncode:
            raise artifact_store.ArtifactStoreError(f"{name} or its manifest differs from the committed file")
        # git diff does not see untracked files. A local manifest cannot
        # establish which bytes the audit is supposed to read.
        if manifest.is_symlink() or (manifest.exists() and not artifact_store.is_tracked(manifest_rel)):
            raise artifact_store.ArtifactStoreError(f"{manifest} must be a tracked regular file")
        if (root / name).exists() or artifact_store.has_stored_entry(name):
            reports.append(artifact_store.restore(name, klt))
    return reports


def main() -> int:
    # The audit's argparse parser also accepts abbreviated long options.
    if any(arg.startswith("--") and "--klt-drc-json".startswith(arg.partition("=")[0])
           for arg in sys.argv[1:]):
        print("ERROR: --klt-drc-json bypasses the report of record", file=sys.stderr)
        return 2
    try:
        for report in verified_reports():
            print(f"verified {report}", file=sys.stderr)
    except artifact_store.ArtifactStoreError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    import run_silicon_assurance

    return run_silicon_assurance.main()


if __name__ == "__main__":
    sys.exit(main())
