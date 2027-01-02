#!/usr/bin/env python3
"""Self-test for `verification/check_records.py`.

The record linter is the only thing standing between "append-only evidence"
as a documented intention and append-only evidence as an enforced property.
A linter that silently stops catching a violation class is worse than no
linter, so each violation class the convention names in
`verification/README.md` gets an executable negative test here.

Method: build a throwaway git repo in a temp dir (one baseline, copied into
a fresh directory per case) with the *real* `check_records.py` in its
`verification/` directory (the linter resolves its repo root from
`__file__`, so the copy lints the fixture repo), and run it as a subprocess
exactly the way `npm run lint` and CI do. Nothing is monkeypatched, so this
exercises the shipped entry point rather than a stand-in.

Zero dependencies beyond the Python 3 standard library and `git`.

Usage:
    python3 verification/test_check_records.py
Exit codes: 0 all cases behave as specified, 1 at least one did not.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
LINTER = SCRIPT_DIR / "check_records.py"
REPO_UTILS = SCRIPT_DIR / "_repo_utils.py"

BASE_REF = "refs/remotes/origin/main"

DUMMY_RTL = "module dut(input wire clk); endmodule\n"


def _sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        [
            "git",
            "-c",
            "user.name=record-linter-selftest",
            "-c",
            "user.email=selftest@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed in {repo}: {result.stderr.strip()}"
        )
    return result.stdout


def make_record(
    record_id: str,
    experiment: str,
    *,
    inputs: list[tuple],
    supersedes=None,
    omit_field: str | None = None,
    omit_provenance_key: str | None = None,
    links: str | None = None,
    prose_extra: str = "",
    provenance_patch: dict | None = None,
) -> str:
    """Render a record that satisfies the convention in
    `verification/README.md`, optionally omitting one required prose field
    so a negative case can be built from it. `links` overrides the default
    **Links** value and `prose_extra` appends extra prose (e.g. indented
    sub-bullets) after the field bullets, for the artifact-link cases
    (#545). An `inputs` triple `(path, content_hash, manifest)` is a
    store-held input naming its artifact-store manifest, and
    `provenance_patch` overrides provenance keys (#1140)."""
    meta = {
        "record_id": record_id,
        "experiment": experiment,
        "supersedes": supersedes,
        "git_revision": "0" * 40,
        "provenance": {
            "klt_version": "0.0.0-selftest",
            "pdk": {"name": "n/a", "version": "n/a"},
            "deck": {"content_hash": "n/a"},
            "inputs": [
                {"path": entry[0], "content_hash": entry[1],
                 **({"artifact_manifest": entry[2]} if len(entry) > 2 else {})}
                for entry in inputs
            ],
        },
    }
    meta["provenance"].update(provenance_patch or {})
    if omit_provenance_key is not None:
        meta["provenance"].pop(omit_provenance_key)
    if isinstance(supersedes, list):
        supersedes_prose = ", ".join(str(s) for s in supersedes)
    elif isinstance(supersedes, str):
        supersedes_prose = supersedes
    else:
        supersedes_prose = "none"
    fields = [
        ("Record ID", record_id),
        ("Claim", "`docs/baseline.md#the-measurement` -- fixture claim"),
        ("Design provenance", "rtl (`rtl/dut.v` @ `" + "0" * 40 + "`)"),
        ("Run configuration", "fixture run, no real simulator invoked"),
        ("Statistical convention", "N/A (fixture)"),
        ("Result", "**Overall: PASS** (fixture)"),
        ("klt provenance", "klt 0.0.0-selftest; PDK: n/a; deck content_hash: n/a"),
        ("Links", links if links is not None else "Design under test: `rtl/dut.v`"),
        ("Timestamp / author", "2026-01-01T00:00:00Z, selftest"),
        ("Supersedes", supersedes_prose),
    ]
    bullets = "\n".join(
        f"- **{name}**: {value}" for name, value in fields if name != omit_field
    )
    return (
        "<!-- record-meta\n"
        + json.dumps(meta, indent=2)
        + "\n-->\n\n"
        + f"# Record {record_id}\n\n"
        + bullets
        + "\n"
        + prose_extra
    )


def build_fixture_repo(tmp: Path) -> Path:
    """A minimal repo with one valid record committed, and `BASE_REF`
    pointing at that commit so the append-only check has a base to diff."""
    repo = tmp.resolve() / "fixture"
    (repo / "rtl").mkdir(parents=True)
    (repo / "verification" / "records" / "demo" / "records").mkdir(parents=True)

    (repo / "rtl" / "dut.v").write_text(DUMMY_RTL, encoding="utf-8")
    shutil.copyfile(LINTER, repo / "verification" / "check_records.py")
    shutil.copyfile(REPO_UTILS, repo / "verification" / "_repo_utils.py")
    shutil.copyfile(SCRIPT_DIR / "artifact_manifest.py", repo / "verification" / "artifact_manifest.py")

    record = make_record(
        "20260101-000000-abc1234",
        "demo",
        inputs=[("rtl/dut.v", _sha256_text(DUMMY_RTL))],
    )
    (
        repo / "verification" / "records" / "demo" / "records" / "20260101-000000-abc1234.md"
    ).write_text(record, encoding="utf-8")

    _git(repo, "init", "--quiet")
    _commit(repo, "fixture: initial record")
    _git(repo, "update-ref", BASE_REF, "HEAD")
    return repo


def _clone_fixture(tmp: Path, template: Path) -> Path:
    """A throwaway copy of `template`, the once-built fixture: the same
    commit and `BASE_REF` in its own `.git`, so every case still lints a
    repo nothing else touches."""
    repo = tmp.resolve() / "fixture"
    shutil.copytree(template, repo, symlinks=True)
    return repo


def run_linter(repo: Path, *extra_args: str) -> tuple[int, str]:
    result = subprocess.run(
        [
            sys.executable,
            str(repo / "verification" / "check_records.py"),
            "--require-append-only",
            *extra_args,
        ],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    return result.returncode, result.stdout + result.stderr


def record_path(repo: Path, experiment: str, record_id: str) -> Path:
    return (
        repo / "verification" / "records" / experiment / "records" / f"{record_id}.md"
    )


NEW_ID = "20260102-000000-abc1234"  # the id a case mints its "new" record under


def _commit(repo: Path, msg: str) -> None:
    """Stage everything and commit -- the fixture cases' shared epilogue."""
    _git(repo, "add", "-A")
    _git(repo, "commit", "--quiet", "-m", msg)


def _write_record(
    repo: Path,
    record_id: str = NEW_ID,
    *,
    experiment: str = "demo",
    meta_experiment: str | None = None,
    inputs: list[tuple] | None = None,
    **make_kwargs,
) -> None:
    """Render a record with `make_record` (inputs default to the fixture's
    `rtl/dut.v`; `meta_experiment` overrides the experiment baked into the
    record so it can disagree with the directory it lands in) and write it
    under `experiment`'s records directory, leaving it for a `_commit`."""
    record = make_record(
        record_id,
        meta_experiment if meta_experiment is not None else experiment,
        inputs=(
            inputs if inputs is not None else [("rtl/dut.v", _sha256_text(DUMMY_RTL))]
        ),
        **make_kwargs,
    )
    path = record_path(repo, experiment, record_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record, encoding="utf-8")


def _commit_record(
    repo: Path,
    record_id: str = NEW_ID,
    *,
    experiment: str = "demo",
    meta_experiment: str | None = None,
    inputs: list[tuple] | None = None,
    msg: str = "fixture: add record",
    **make_kwargs,
) -> None:
    """`_write_record` followed by `_commit` (#565)."""
    _write_record(
        repo,
        record_id,
        experiment=experiment,
        meta_experiment=meta_experiment,
        inputs=inputs,
        **make_kwargs,
    )
    _commit(repo, msg)


def _record_case(*record_args, **record_kwargs):
    """A mutation that is one `_commit_record(repo, *record_args,
    **record_kwargs)`, for a CASES row adding exactly one record."""
    def mutate(repo: Path) -> None:
        _commit_record(repo, *record_args, **record_kwargs)
    return mutate


def _update_rtl(repo: Path, suffix: str = "// v2\n") -> list[tuple]:
    """Overwrite the fixture's dummy Verilog with `DUMMY_RTL + suffix` and
    return the record-inputs pair citing the new content."""
    new_rtl = DUMMY_RTL + suffix
    (repo / "rtl" / "dut.v").write_text(new_rtl, encoding="utf-8")
    return [("rtl/dut.v", _sha256_text(new_rtl))]


# --- cases -----------------------------------------------------------------
# Each case mutates a fresh fixture repo and returns nothing; the harness
# asserts the expected exit code and a substring of the linter's output.


def case_valid(repo: Path) -> None:
    """Control: an untouched fixture must pass, or every negative case below
    would pass for the wrong reason."""


def case_edited_existing_record(repo: Path) -> None:
    path = record_path(repo, "demo", "20260101-000000-abc1234")
    path.write_text(
        path.read_text(encoding="utf-8").replace("fixture claim", "edited claim"),
        encoding="utf-8",
    )
    _commit(repo, "fixture: edit an existing record")


def case_deleted_existing_record(repo: Path) -> None:
    _git(
        repo,
        "rm",
        "--quiet",
        "verification/records/demo/records/20260101-000000-abc1234.md",
    )
    _commit(repo, "fixture: delete an existing record")


def case_stale_provenance_hash(repo: Path) -> None:
    _update_rtl(repo, "// the RTL changed after the record was minted\n")
    _commit(repo, "fixture: change the cited source")


def _supersede_first_record(repo: Path) -> None:
    """Edit `rtl/dut.v` and write, uncommitted, the record superseding the
    fixture's initial record with the edit cited."""
    _write_record(repo, "20260103-000000-abc1234", inputs=_update_rtl(repo),
                  supersedes="20260101-000000-abc1234")


def case_superseded_record_exempt_from_freshness(repo: Path) -> None:
    """A superseded record is frozen history: it may legitimately cite a
    source that has since changed. Only the live record must be fresh."""
    _supersede_first_record(repo)
    _commit(repo, "fixture: supersede the first record")


def case_shared_id_superseded_elsewhere_still_checked(repo: Path) -> None:
    """Record IDs are `<timestamp>-<sha>` and are NOT unique across
    experiments: a batch mint gives every experiment the same ID. The
    freshness exemption must be keyed on (experiment, record_id), so that
    superseding experiment A's copy of an ID does not also exempt experiment
    B's still-live copy of that ID (#157)."""
    _write_record(repo, "20260101-000000-abc1234", experiment="other")
    # Supersede only `demo`'s copy, then change the cited source.
    _supersede_first_record(repo)
    _commit(repo, "fixture: second experiment shares the id; demo's copy superseded")


ZEROED_HASH = "sha256:" + "0" * 64


def case_nested_copy_not_exempted_by_leaf_name(repo: Path) -> None:
    """The Judge's repro on #183: a tampered copy of a superseded record
    (every input hash zeroed) planted under a NESTED directory whose leaf name
    matches a real experiment, `verification/records/zz/demo/records/`. The
    genuine `demo` supersession must not exempt it -- and nested experiment
    directories are rejected outright, so the leaf name can never alias."""
    _supersede_first_record(repo)  # demo: B supersedes A
    old_id = "20260101-000000-abc1234"
    nested = repo / "verification" / "records" / "zz" / "demo" / "records"
    nested.mkdir(parents=True)
    (nested / f"{old_id}.md").write_text(
        make_record(old_id, "demo", inputs=[("rtl/dut.v", ZEROED_HASH)]),
        encoding="utf-8",
    )
    _commit(repo, "fixture: tampered nested copy")


def case_nested_below_inner_records_dir(repo: Path) -> None:
    """A tracked copy BELOW the inner `records/` directory is still selected
    by the discovery pathspec and named in a layout error (#723)."""
    src = record_path(repo, "demo", "20260101-000000-abc1234")
    sub = src.parent / "subdir"
    sub.mkdir()
    shutil.copyfile(src, sub / src.name)
    _commit(repo, "fixture: copy below the inner records directory")


NOTES_NAME = ":notes.txt"
NOTES_BODY = "notes\n"


def _track_non_utf8_empty(repo: Path, raw_name: bytes, msg: str) -> None:
    """Track an empty file at `raw_name` and commit staged changes.

    Linux filesystems (ext4/tmpfs) permit arbitrary non-NUL byte sequences on
    disk; macOS APFS rejects non-UTF-8 filenames in open() with EILSEQ (errno
    92). Falling back to `git update-index -z --index-info` puts the identical
    non-UTF-8 path into Git's index and commit tree so `git ls-files -z` still
    exercises the raw-bytes code path on APFS.
    """
    import errno as _errno

    _git(repo, "add", "-A")
    try:
        (repo / os.fsdecode(raw_name)).touch()
        _git(repo, "add", "-A")
    except OSError as exc:
        if exc.errno != _errno.EILSEQ:
            raise
        blob = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=repo,
            input=b"",
            capture_output=True,
            check=True,
        ).stdout.decode("ascii").strip()
        subprocess.run(
            ["git", "update-index", "-z", "--index-info"],
            cwd=repo,
            input=f"100644 {blob} 0\t".encode("ascii") + raw_name + b"\0",
            capture_output=True,
            check=True,
        )
    _git(repo, "commit", "--quiet", "-m", msg)


def case_unrelated_non_utf8_name(repo: Path) -> None:
    _track_non_utf8_empty(repo, b"unrelated-\xe9", "fixture: track an unrelated non-UTF-8 filename")


def case_untracked_whitespace_alias(repo: Path) -> None:
    (repo / " notes.txt").write_text(NOTES_BODY, encoding="utf-8")
    _commit_record(repo, inputs=[("notes.txt", _sha256_text(NOTES_BODY))])
    (repo / "notes.txt").write_text(NOTES_BODY, encoding="utf-8")


def _write_pathspec_pair(repo: Path) -> None:
    """Track `:notes.txt` and write two live records citing it with its
    correct hash; not committed (#723)."""
    (repo / NOTES_NAME).write_text(NOTES_BODY, encoding="utf-8")
    inputs = [(NOTES_NAME, _sha256_text(NOTES_BODY))]
    _write_record(repo, "20260102-000000-abc1234", inputs=inputs)
    _write_record(repo, "20260103-000000-abc1234", inputs=inputs)


def case_pathspec_input_two_records(repo: Path) -> None:
    """Two live records cite the pathspec-sensitive spelling `:notes.txt`
    (a committed regular file) with its correct hash (#723)."""
    _write_pathspec_pair(repo)
    _commit(repo, "fixture: two records citing a pathspec-sensitive name")


def case_self_supersession_rejected(repo: Path) -> None:
    """A record that lists its own ID in `supersedes` must not exempt itself
    from the freshness check (#183 review)."""
    _commit_record(repo, experiment="selfsup", inputs=[("rtl/dut.v", ZEROED_HASH)],
                   supersedes=NEW_ID, msg="fixture: record supersedes itself")


def case_supersession_cycle_rejected(repo: Path) -> None:
    """Two records that supersede each other (A -> B -> A) would each exempt
    the other. A record may only supersede a strictly earlier ID, so a cycle
    cannot be expressed (#183 review)."""
    a, b = "20260102-000000-abc1234", "20260103-000000-abc1234"
    inputs = [("rtl/dut.v", ZEROED_HASH)]
    _write_record(repo, a, experiment="cyc", inputs=inputs, supersedes=b)
    _write_record(repo, b, experiment="cyc", inputs=inputs, supersedes=a)
    _commit(repo, "fixture: supersession cycle")


def case_new_record_is_a_pure_addition(repo: Path) -> None:
    """Adding a record must NOT trip the append-only check -- otherwise the
    convention would forbid the very thing it exists to allow."""
    _commit_record(repo, "20260105-000000-abc1234", msg="fixture: add a new record")


def case_unstored_regression(repo: Path) -> None:
    # No manifest exists for this run, so checking manifest entries alone
    # would miss every one of these files.
    raw = repo / "verification/records/random-regression/artifacts" / NEW_ID
    raw.mkdir(parents=True)
    for name in ("seed-20261009.tar.gz", "results_icarus.xml", "klt-functional-verification.json"):
        (raw / name).write_bytes(b"raw output")
    _commit(repo, "fixture: publish raw regression without a manifest")


def case_historical_regression(repo: Path) -> None:
    case_unstored_regression(repo)
    _commit_record(repo, experiment="random-regression")
    _git(repo, "update-ref", BASE_REF, "HEAD")
    case_new_record_is_a_pure_addition(repo)


def case_stored_regression(repo: Path, *, pin: bool = True, supersedes=None) -> None:
    rel = f"manifests/artifacts/random-regression-{NEW_ID}.manifest.json"
    manifest = repo / rel
    manifest.parent.mkdir(parents=True)
    digest = _sha256_text("abc").removeprefix("sha256:")
    data = json.dumps({"schema_version": 1, "entries": [{
        "name": "run.log", "size": 3, "sha256": digest, "kind": "evidence",
        "uri": f"artifact:evidence/owner__repo/{digest[:2]}/{digest}",
    }]}) + "\n"
    manifest.write_text(data, encoding="utf-8")
    _commit_record(repo, experiment="random-regression", supersedes=supersedes,
                   inputs=[(rel, _sha256_text(data))] if pin else None,
                   links=f"[Run manifest](../../../../{rel})")


def case_missing_first_manifest(repo: Path) -> None:
    # A later run in the same PR supersedes this one. Both need a manifest.
    first = "20260101-000000-abc1234"
    _write_record(repo, first, experiment="random-regression")
    case_stored_regression(repo, supersedes=first)


def case_changed_regression_manifest(repo: Path) -> None:
    case_stored_regression(repo)
    path = repo / f"manifests/artifacts/random-regression-{NEW_ID}.manifest.json"
    original = path.read_text(encoding="utf-8")
    path.write_text(original.rstrip(), encoding="utf-8")
    _commit(repo, "fixture: change the manifest bytes after pinning")
    # A working-tree match must not hide a mismatch at HEAD.
    path.write_text(original, encoding="utf-8")


# --- #183 second review: symlinks, degenerate inputs, crash cases ----------


# --- #371 / 2AMLogic/2am#7038: the exempt toolchain input path -------------

TOOLCHAIN_PATH = "layout/toolchain.json"
TOOLCHAIN_PINNED = '{"klt_install": "klayout-tools==0.8.0"}\n'
TOOLCHAIN_FLEET = '{"klt_install": "klayout-tools (fleet version)"}\n'
TOOLCHAIN_INPUTS = [("rtl/dut.v", _sha256_text(DUMMY_RTL)),
                    (TOOLCHAIN_PATH, _sha256_text(TOOLCHAIN_PINNED))]


def _write_stale_toolchain_record(repo: Path) -> None:
    """Write `layout/toolchain.json` at its pinned content, a live record
    citing that pin, then the fleet spelling in its place -- uncommitted, so
    the record's toolchain hash is stale."""
    (repo / "layout").mkdir(exist_ok=True)
    (repo / "layout" / "toolchain.json").write_text(TOOLCHAIN_PINNED, encoding="utf-8")
    _write_record(repo, inputs=TOOLCHAIN_INPUTS)
    (repo / "layout" / "toolchain.json").write_text(TOOLCHAIN_FLEET, encoding="utf-8")


def case_stale_toolchain_hash_is_exempt(repo: Path) -> None:
    """The 2026-11-09 fleet-version ruling (2AMLogic/2am#7038, issue #371):
    editing `layout/toolchain.json` must NOT stale a live record that cites
    it. The recorded hash stays as frozen provenance -- a record keeps the
    toolchain version that produced it -- rather than forcing a repo-wide
    re-mint on every fleet bump."""
    _write_stale_toolchain_record(repo)
    _commit(repo, "fixture: live record citing the pin, then the fleet bump")


def case_other_input_still_checked_on_exempt_record(repo: Path) -> None:
    """The exemption is per-PATH, never a per-record opt-out: a record that
    cites the exempt toolchain file must still fail on a stale hash for any
    other input it cites."""
    _write_stale_toolchain_record(repo)
    _update_rtl(repo)
    _commit(repo, "fixture: fleet bump plus a stale ordinary input")


def case_exempt_input_hash_must_still_be_wellformed(repo: Path) -> None:
    """Exempt from the comparison, not from check 7's grammar: an empty
    content_hash on the toolchain input is still an error, so the exemption
    cannot be used to smuggle in an unverifiable entry."""
    (repo / "layout").mkdir(exist_ok=True)
    (repo / "layout" / "toolchain.json").write_text(TOOLCHAIN_PINNED, encoding="utf-8")
    _commit_record(repo, inputs=[("rtl/dut.v", _sha256_text(DUMMY_RTL)),
                                 (TOOLCHAIN_PATH, "")],
                   msg="fixture: toolchain input with an empty content_hash")


# --- #786: the six freeze-pinned decision records are exempt input paths ----

# The `spec/decision-records/` paths `spec/isa-freeze.json` pins, spelled as
# literally as in check_records.FRESHNESS_EXEMPT_INPUT_PATHS.
PINNED_DR_PATHS = (
    "spec/decision-records/0001-isa.md",
    "spec/decision-records/0005-program-memory-implementation.md",
    "spec/decision-records/0012-control-space-and-runtime-pin-direction.md",
    "spec/decision-records/0013-program-loading.md",
    "spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md",
    "spec/decision-records/0016-isa-flag-and-shift-details.md",
)
UNPINNED_DR_PATH = "spec/decision-records/0017-submission-isa-freeze.md"
DR_BEFORE = "# DR\n\nStatus: Proposed.\n"
DR_AMENDED = "# DR\n\nStatus: Proposed.\n\nDated note: amended (#786 fixture).\n"
PINNED_DR_INPUTS = [("rtl/dut.v", _sha256_text(DUMMY_RTL))] + [
    (path, _sha256_text(DR_BEFORE)) for path in PINNED_DR_PATHS
]


def _write_dr(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_stale_pinned_dr_record(repo: Path) -> None:
    """Write all six pinned DRs at their pre-amendment content, a live record
    citing them beside the RTL at those hashes, then each file's amended
    content in its place -- uncommitted, so the record's six DR hashes are
    stale while its RTL hash still matches."""
    for rel in PINNED_DR_PATHS:
        _write_dr(repo, rel, DR_BEFORE)
    _write_record(repo, inputs=PINNED_DR_INPUTS)
    for rel in PINNED_DR_PATHS:
        _write_dr(repo, rel, DR_AMENDED)


def case_stale_pinned_dr_hash_is_exempt(repo: Path) -> None:
    """The 2026-12-06 operator ruling on issue #786: an amended edit to a
    decision record the submission ISA freeze pins must NOT stale a live
    record that cites it. DR 0017's amendment chain owns the change; the
    recorded hash stays as frozen provenance of the text the record was
    minted against, and no bench reads a decision record at run time."""
    _write_stale_pinned_dr_record(repo)
    _commit(repo, "fixture: live record citing six pinned DRs, then amendments")


def case_other_input_still_checked_on_pinned_dr_record(repo: Path) -> None:
    """Per-PATH, never per-record: a record exempt for six pinned DRs must
    still fail on a stale hash for any other input it cites."""
    _write_stale_pinned_dr_record(repo)
    _update_rtl(repo)
    _commit(repo, "fixture: DR amendments plus a stale ordinary input")


def case_unpinned_dr_hash_still_fails(repo: Path) -> None:
    """The exemption is six listed paths, not the `spec/decision-records/`
    directory: DR 0017 is the freeze's own record and is not pinned, so a
    live record citing it goes stale when it changes, exactly as before."""
    _write_dr(repo, UNPINNED_DR_PATH, DR_BEFORE)
    _write_record(repo, inputs=[("rtl/dut.v", _sha256_text(DUMMY_RTL)),
                                (UNPINNED_DR_PATH, _sha256_text(DR_BEFORE))])
    _write_dr(repo, UNPINNED_DR_PATH, DR_AMENDED)
    _commit(repo, "fixture: live record citing an unpinned DR, then an edit")


def case_untracked_pinned_dr_input_still_fails(repo: Path) -> None:
    """The exemption sits behind the tracked-file check: a pinned DR that
    sits only in the working tree, with the very hash the record cites,
    is still an untracked input."""
    _commit_record(repo, inputs=[("rtl/dut.v", _sha256_text(DUMMY_RTL)),
                                 (PINNED_DR_PATHS[0], _sha256_text(DR_BEFORE))],
                   msg="fixture: cite a pinned DR before it is committed")
    _write_dr(repo, PINNED_DR_PATHS[0], DR_BEFORE)


def case_exempt_pinned_dr_hash_must_still_be_wellformed(repo: Path) -> None:
    """Exempt from the comparison, not from check 7's grammar: an empty
    content_hash on a pinned-DR input is still an error."""
    _write_dr(repo, PINNED_DR_PATHS[0], DR_BEFORE)
    _commit_record(repo, inputs=[("rtl/dut.v", _sha256_text(DUMMY_RTL)),
                                 (PINNED_DR_PATHS[0], "")],
                   msg="fixture: pinned-DR input with an empty content_hash")


def case_symlinked_record_file(repo: Path) -> None:
    """The Judge's A2: a record file that is a symlink to a file outside
    `verification/records/`. git versions only the link text, so the target
    could be edited after merge with no append-only violation."""
    (repo / "docs").mkdir()
    (repo / "docs" / "evil-record.md").write_text(
        make_record(NEW_ID, "demo", inputs=[("rtl/dut.v", _sha256_text(DUMMY_RTL))]),
        encoding="utf-8",
    )
    record_path(repo, "demo", NEW_ID).symlink_to("../../../../docs/evil-record.md")
    _commit(repo, "fixture: symlinked record file")


def case_symlinked_experiment_dir(repo: Path) -> None:
    """The Judge's A1: an experiment directory that is a symlink to a real
    one, committed together with a change that makes the real record stale."""
    (repo / "verification" / "records" / "evil").symlink_to("demo")
    case_stale_provenance_hash(repo)


def case_absolute_input_path(repo: Path) -> None:
    """An absolute path to a real file with the right hash: it passed the
    freshness check before, but it is not a repo-relative input."""
    _commit_record(
        repo,
        inputs=[(str((repo / "rtl" / "dut.v").resolve()), _sha256_text(DUMMY_RTL))],
        msg="fixture: absolute input path",
    )


def case_dotdot_escape_input_path(repo: Path) -> None:
    """A `..` path to a real file outside the repo, with the right hash."""
    outside = "outside the repo\n"
    (repo.parent / "outside.txt").write_text(outside, encoding="utf-8")
    _commit_record(repo, inputs=[("../outside.txt", _sha256_text(outside))],
                   msg="fixture: .. escape")


# --- #472: the list form of `supersedes` -------------------------------------
# One record may supersede several earlier leaves at once (a collapse
# re-mint), so parallel branches stop doubling the live-leaf count. Every
# entry obeys the same rules as the scalar form, judged per entry.


LEAF_1 = "20260101-000000-abc1234"  # the fixture repo's initial record
LEAF_2 = "20260101-000005-abc1234"
LATER = "20260103-000000-abc1234"
COLLAPSER = "20260102-000000-abc1234"


def _collapse(
    repo: Path, supersedes: list, *, extra_ids=(LEAF_2,), stale_rtl: bool = False
) -> None:
    """Write the leaf records `extra_ids`, then COLLAPSER with `supersedes`,
    in one commit. `stale_rtl` edits `rtl/dut.v` first and has COLLAPSER cite
    the edit, so every listed leaf is genuinely stale."""
    for rid in extra_ids:
        _write_record(repo, rid)
    inputs = _update_rtl(repo) if stale_rtl else None
    _write_record(repo, COLLAPSER, supersedes=supersedes, inputs=inputs)
    _commit(repo, "fixture: one record superseding several leaves")


def _collapser_case(supersedes: list, **collapse_kwargs):
    """A `_collapse` mutation for a CASES row."""
    def mutate(repo: Path) -> None:
        _collapse(repo, supersedes, **collapse_kwargs)
    return mutate


def _stale_leaf_with_sibling_list(repo: Path, siblings: list) -> None:
    """LEAF_1 is stale (rtl changed) and listed beside invalid `siblings`
    by a fresh collapser: LEAF_1's supersession must still take effect."""
    extra_ids = (LEAF_2,) if LEAF_2 in siblings else ()
    _collapse(repo, [LEAF_1, *siblings], extra_ids=extra_ids, stale_rtl=True)


def case_supersedes_list_valid_beside_int(repo: Path) -> None:
    _stale_leaf_with_sibling_list(repo, [7])


def case_supersedes_list_valid_beside_nulls(repo: Path) -> None:
    _stale_leaf_with_sibling_list(repo, [None, None])


def case_supersedes_list_valid_beside_duplicates(repo: Path) -> None:
    _stale_leaf_with_sibling_list(repo, [LEAF_1, LEAF_2])


def case_scalar_and_list_supersede_mixed(repo: Path) -> None:
    """Scalar and list supersessions coexist in one experiment, and a list
    may name a record another record already supersedes (#472 test-plan
    edge): the double-naming exempts nothing beyond the named ids, and the
    stale leaves are exempt while both naming records stay live and fresh."""
    inputs = _update_rtl(repo)
    _write_record(repo, LEAF_2)
    _write_record(repo, "20260104-000000-abc1234", inputs=inputs, supersedes=LEAF_1)
    _write_record(repo, "20260105-000000-abc1234", inputs=inputs,
                  supersedes=[LEAF_1, LEAF_2])
    _commit(repo, "fixture: scalar and list supersessions of the same leaf")


def case_stale_sibling_baseline(repo: Path) -> None:
    """Two branches supersede the same base. Only the newer record cites the merged RTL."""
    _write_record(repo, LEAF_2, supersedes=LEAF_1)
    _commit_record(repo, NEW_ID, inputs=_update_rtl(repo), supersedes=LEAF_1)


def case_merged_baseline(repo: Path, *, change_report: bool = False) -> None:
    """The merged input differs from both siblings. One new record supersedes both."""
    case_stale_sibling_baseline(repo)
    inputs = _update_rtl(repo, "// merged\n")
    report = _artifact_dir(repo, "demo", LATER) / "signoff-report.json"
    content = '{"t1_met_count": 6}\n'
    report.write_text(content, encoding="utf-8")
    inputs.append((report.relative_to(repo).as_posix(), _sha256_text(content)))
    _commit_record(repo, LATER, inputs=inputs, supersedes=[LEAF_2, NEW_ID],
                   links=f"[report](../artifacts/{LATER}/signoff-report.json)")
    if change_report:
        report.write_text('{"t1_met_count": 5}\n', encoding="utf-8")


def case_gitlink_record(repo: Path) -> None:
    """A tracked mode-160000 entry matching the record pathspec used to
    crash with FileNotFoundError / IsADirectoryError (#187)."""
    _git(
        repo,
        "update-index",
        "--add",
        "--cacheinfo",
        f"160000,{'1' * 40},verification/records/demo/records/{NEW_ID}.md",
    )
    _git(repo, "commit", "--quiet", "-m", "fixture: gitlink record")


def case_gitlink_record_empty_dir(repo: Path) -> None:
    """Uninitialised-submodule shape: an empty directory on disk."""
    case_gitlink_record(repo)
    record_path(repo, "demo", NEW_ID).mkdir()


# --- #545: a record's artifact links must resolve -----------------------------
#
# PR #455 shipped a record whose **Links** row cited `test_icarus.log`
# alongside two tracked sibling files, with the log itself absent from the
# tree; the linter passed it. The cases below pin the regression: the mixed
# row (so a dangling destination cannot hide behind siblings that resolve),
# the untracked-local-file loophole, the directory / shared-run / external
# pass forms, indented links outside **Links**, and superseded records.

LINK_ID = "20260106-000000-abc1234"  # the record under test's own run
SHARED_ID = "20260105-000000-abc1234"  # a sibling run sharing the artifacts tree


def _artifact_dir(repo: Path, experiment: str, run_id: str) -> Path:
    d = repo / "verification" / "records" / experiment / "artifacts" / run_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _mixed_links_row(run_id: str) -> str:
    return (
        f"[envelope](../artifacts/{run_id}/klt-functional-verification.json), "
        f"[results](../artifacts/{run_id}/results_icarus.xml), "
        f"[pad measurements](../artifacts/{run_id}/test_icarus.log)"
    )


def _write_mixed_artifact_record(repo: Path, *, include_log: bool = False) -> None:
    """Write the two tracked sibling artifacts of LINK_ID's run and LINK_ID's
    record whose mixed **Links** row cites them and `test_icarus.log`; the
    log is written as well only when `include_log` is set, so that the row's
    third link resolves. Not committed."""
    art = _artifact_dir(repo, "demo", LINK_ID)
    (art / "klt-functional-verification.json").write_text("{}\n", encoding="utf-8")
    (art / "results_icarus.xml").write_text("<results/>\n", encoding="utf-8")
    if include_log:
        (art / "test_icarus.log").write_text("pad measurements\n", encoding="utf-8")
    _write_record(repo, LINK_ID, links=_mixed_links_row(LINK_ID))


def case_artifact_link_missing_log_fails(repo: Path) -> None:
    """The PR #455 shape: a mixed **Links** row citing two tracked sibling
    artifacts and one log that is not in the tree at all."""
    _write_mixed_artifact_record(repo)
    _commit(repo, "fixture: record citing a missing artifact log")


def case_artifact_link_untracked_log_fails(repo: Path) -> None:
    """The log exists on disk but was never committed: an untracked local
    file cannot substantiate the citation (the linter reads the git
    inventory, not the working tree)."""
    case_artifact_link_missing_log_fails(repo)
    (
        _artifact_dir(repo, "demo", LINK_ID) / "test_icarus.log"
    ).write_text("pad measurements\n", encoding="utf-8")  # deliberately untracked


def case_artifact_link_tracked_log_passes(repo: Path) -> None:
    _write_mixed_artifact_record(repo, include_log=True)
    _commit(repo, "fixture: record with every cited artifact tracked")


def case_artifact_link_valid_forms_pass(repo: Path) -> None:
    """The legitimate forms a strict checker must not reject: a
    whole-run-directory link (`[run artifacts](../artifacts/<id>/)`, the
    `firmware-nec-ir` shape), a shared artifact under a sibling record id,
    an indented link outside **Links**, an external URL, a fragment-only
    link, a non-artifact link that does not resolve, and a would-be-dangling
    artifact path that appears only as inline code."""
    own = _artifact_dir(repo, "demo", LINK_ID)
    (own / "klt-functional-verification.json").write_text("{}\n", encoding="utf-8")
    (own / "test_icarus.log").write_text("pad measurements\n", encoding="utf-8")
    shared = _artifact_dir(repo, "demo", SHARED_ID)
    (shared / "results_icarus.xml").write_text("<results/>\n", encoding="utf-8")
    links = (
        f"[run artifacts](../artifacts/{LINK_ID}/), "
        f"[shared results](../artifacts/{SHARED_ID}/results_icarus.xml), "
        f"[spec](https://example.com/target-spec), [this record](#record), "
        f"[unrelated](../../../../README-not-committed)"
    )
    prose_extra = (
        f"  - indented bullet: [log](../artifacts/{LINK_ID}/test_icarus.log)\n"
        f"  - code span, not a link: `../artifacts/{LINK_ID}/never-committed.log`\n"
    )
    _commit_record(repo, LINK_ID, links=links, prose_extra=prose_extra,
                   msg="fixture: every legitimate artifact-link form")


def case_superseded_record_artifact_link_checked(repo: Path) -> None:
    """Supersession freezes a record's provenance hashes, not its
    citations: a superseded record's dangling artifact link still fails."""
    _write_mixed_artifact_record(repo)
    _write_record(repo, "20260107-000000-abc1234", supersedes=LINK_ID)
    _commit(repo, "fixture: supersede the record with the dangling artifact link")


CASES = [
    (
        "a gitlink record entry fails cleanly",
        case_gitlink_record,
        1,
        "has git mode 160000",
    ),
    (
        "a gitlink over an empty directory fails cleanly",
        case_gitlink_record_empty_dir,
        1,
        "has git mode 160000",
    ),
    (
        "a record whose experiment disagrees with its directory fails",
        _record_case(meta_experiment="other",
                     msg="fixture: experiment disagrees with directory"),
        1,
        "experiment `other` disagrees with its directory `demo`",
    ),
    # --- #545: artifact links must resolve ---
    (
        "a mixed Links row with one missing artifact fails",
        case_artifact_link_missing_log_fails,
        1,
        "demo/records/20260106-000000-abc1234.md: artifact link "
        "`(../artifacts/20260106-000000-abc1234/test_icarus.log)` does not resolve",
    ),
    (
        "an untracked local log does not satisfy the citation",
        case_artifact_link_untracked_log_fails,
        1,
        "demo/records/20260106-000000-abc1234.md: artifact link "
        "`(../artifacts/20260106-000000-abc1234/test_icarus.log)` does not resolve",
    ),
    (
        "a mixed Links row with every artifact tracked passes",
        case_artifact_link_tracked_log_passes,
        0,
        "PASS: all records valid",
    ),
    (
        "every legitimate artifact-link form passes",
        case_artifact_link_valid_forms_pass,
        0,
        "PASS: all records valid",
    ),
    (
        "a dangling artifact link in an indented bullet fails",
        _record_case(
            LINK_ID,
            links="Design under test: `rtl/dut.v`",
            msg="fixture: indented bullet cites a missing artifact log",
            prose_extra=(
                f"  - indented bullet: [log](../artifacts/{LINK_ID}/test_icarus.log)\n"
            ),
        ),
        1,
        "demo/records/20260106-000000-abc1234.md: artifact link "
        "`(../artifacts/20260106-000000-abc1234/test_icarus.log)` does not resolve",
    ),
    (
        "a superseded record's artifact links are still checked",
        case_superseded_record_artifact_link_checked,
        1,
        "demo/records/20260106-000000-abc1234.md: artifact link "
        "`(../artifacts/20260106-000000-abc1234/test_icarus.log)` does not resolve",
    ),
    # (name, mutation, expected_exit, expected_substring)
    ("valid record passes", case_valid, 0, "PASS: all records valid"),
    (
        "an unrelated non-UTF-8 filename leaves a valid record lintable",
        case_unrelated_non_utf8_name,
        0,
        "PASS: all records valid",
    ),
    (
        "a tracked name with a leading space cannot satisfy an untracked input",
        case_untracked_whitespace_alias,
        1,
        "input `notes.txt` is not tracked by git",
    ),
    (
        "record missing a required prose field fails",
        _record_case(omit_field="Claim", msg="fixture: record missing Claim"),
        1,
        "missing required field bullet `- **Claim**:`",
    ),
    (
        "record missing a required provenance key fails",
        _record_case(omit_provenance_key="klt_version",
                     msg="fixture: record missing klt_version"),
        1,
        "provenance missing required key `klt_version`",
    ),
    (
        "edited existing record fails (append-only)",
        case_edited_existing_record,
        1,
        "append-only violation",
    ),
    (
        "deleted existing record fails (append-only)",
        case_deleted_existing_record,
        1,
        "append-only violation",
    ),
    (
        "stale provenance hash fails",
        case_stale_provenance_hash,
        1,
        "is stale",
    ),
    (
        "superseded record is exempt from hash freshness",
        case_superseded_record_exempt_from_freshness,
        0,
        "PASS: all records valid",
    ),
    (
        "same id superseded in another experiment does not exempt a live record",
        case_shared_id_superseded_elsewhere_still_checked,
        1,
        "other/records/20260101-000000-abc1234.md: provenance hash for `rtl/dut.v` is stale",
    ),
    (
        "nested copy of a superseded record is not exempted by its leaf name",
        case_nested_copy_not_exempted_by_leaf_name,
        1,
        "nested experiment directories are not allowed",
    ),
    (
        "nested copy is also checked for freshness",
        case_nested_copy_not_exempted_by_leaf_name,
        1,
        "zz/demo/records/20260101-000000-abc1234.md: provenance hash for `rtl/dut.v` is stale",
    ),
    (
        "a record superseding itself fails",
        case_self_supersession_rejected,
        1,
        "supersedes itself",
    ),
    (
        "a self-superseding record is not exempt from freshness",
        case_self_supersession_rejected,
        1,
        "selfsup/records/20260102-000000-abc1234.md: provenance hash for `rtl/dut.v` is stale",
    ),
    (
        "a supersession cycle fails",
        case_supersession_cycle_rejected,
        1,
        "does not sort strictly earlier",
    ),
    (
        "malformed record id fails",
        _record_case("not-a-record-id", msg="fixture: malformed record id"),
        1,
        "is not a valid record-id",
    ),
    (
        "supersedes naming a nonexistent record fails",
        _record_case("20260104-000000-abc1234",
                     supersedes="20250101-000000-deadbee",
                     msg="fixture: supersedes a nonexistent record"),
        1,
        "which has no record",
    ),
    (
        "new regression outputs without a manifest fail",
        case_unstored_regression,
        1,
        "new random-regression outputs belong in the artifact store",
    ),
    (
        "the base branch's regression outputs are grandfathered",
        case_historical_regression,
        0,
        "no append-only violations",
    ),
    (
        "adding a new record is allowed",
        case_new_record_is_a_pure_addition,
        0,
        "no append-only violations",
    ),
    (
        "a symlinked record file fails",
        case_symlinked_record_file,
        1,
        "demo/records/20260102-000000-abc1234.md: is a symlink",
    ),
    (
        "a symlinked experiment directory fails",
        case_symlinked_experiment_dir,
        1,
        "verification/records/evil: is a symlink",
    ),
    (
        "a symlinked experiment directory does not hide a stale record",
        case_symlinked_experiment_dir,
        1,
        "demo/records/20260101-000000-abc1234.md: provenance hash for `rtl/dut.v` is stale",
    ),
    (
        "an empty input content_hash fails",
        _record_case(inputs=[("rtl/dut.v", "")], msg="fixture: empty hash"),
        1,
        "has content_hash ''",
    ),
    (
        "a null input content_hash fails",
        _record_case(inputs=[("rtl/dut.v", None)], msg="fixture: null hash"),
        1,
        "has content_hash None",
    ),
    (
        "an empty input path fails",
        _record_case(inputs=[("", ZEROED_HASH)], msg="fixture: empty path"),
        1,
        "has an empty or non-string path ''",
    ),
    (
        "a /dev/null input path fails",
        _record_case(inputs=[("/dev/null", _sha256_text(""))],
                     msg="fixture: /dev/null input"),
        1,
        "path `/dev/null` is absolute",
    ),
    (
        "an absolute input path fails",
        case_absolute_input_path,
        1,
        "is absolute; inputs must be repo-relative",
    ),
    (
        "a `..` input path escaping the repo fails",
        case_dotdot_escape_input_path,
        1,
        "path `../outside.txt` must be a repo-relative POSIX path with no `..` component",
    ),
    (
        "a unicode look-alike experiment name fails cleanly",
        _record_case(experiment="d\u0435mo",  # Cyrillic small ie, not Latin e
                     msg="fixture: unicode look-alike experiment"),
        1,
        "must match `[a-z0-9][a-z0-9._-]*`",
    ),
    (
        "a supersedes list with a non-string entry fails cleanly",
        _record_case(supersedes=[LEAF_1, 123],
                     msg="fixture: supersedes list with a non-string entry"),
        1,
        "list entries must be record-id strings, not int",
    ),
    # --- #472: the list form of `supersedes` ---
    (
        "a list of a valid id and nulls reports the nulls without crashing",
        case_supersedes_list_valid_beside_nulls,
        1,
        "list entries must be record-id strings, not NoneType",
    ),
    (
        "a valid id beside a non-string entry is still superseded (no stale error)",
        case_supersedes_list_valid_beside_int,
        1,
        "not int",
    ),
    (
        "a supersedes list of two valid earlier records passes",
        _collapser_case([LEAF_1, LEAF_2]),
        0,
        "PASS: all records valid",
    ),
    (
        "every id in a supersedes list is exempt from freshness",
        _collapser_case([LEAF_1, LEAF_2], stale_rtl=True),
        0,
        "PASS: all records valid",
    ),
    (
        "a supersedes list entry naming a nonexistent record fails",
        _collapser_case([LEAF_1, "20250101-000000-deadbee"]),
        1,
        "which has no record",
    ),
    (
        "a supersedes list entry naming its own record fails",
        _collapser_case([LEAF_1, COLLAPSER]),
        1,
        "supersedes itself",
    ),
    (
        "a supersedes list entry naming a later record fails",
        _collapser_case([LEAF_1, LATER], extra_ids=(LEAF_2, LATER)),
        1,
        "does not sort strictly earlier",
    ),
    (
        "a supersedes list naming the same record twice fails",
        _collapser_case([LEAF_1, LEAF_1]),
        1,
        "names duplicate id(s)",
    ),
    (
        "an empty supersedes list fails",
        _record_case(COLLAPSER, supersedes=[], msg="fixture: empty supersedes list"),
        1,
        "must not be an empty list",
    ),
    (
        "scalar and list supersessions coexist; double-naming is harmless",
        case_scalar_and_list_supersede_mixed,
        0,
        "PASS: all records valid",
    ),
    (
        "a fresh branch baseline leaves its stale sibling live after a merge",
        case_stale_sibling_baseline,
        1,
        f"demo/records/{LEAF_2}.md: provenance hash for `rtl/dut.v` is stale",
    ),
    (
        "one merged baseline supersedes both stale siblings",
        case_merged_baseline,
        0,
        "PASS: all records valid",
    ),
    (
        "the merged baseline still checks its own report for freshness",
        lambda repo: case_merged_baseline(repo, change_report=True),
        1,
        f"demo/records/{LATER}.md: provenance hash for "
        f"`verification/records/demo/artifacts/{LATER}/signoff-report.json` is stale",
    ),
    (
        "a stale layout/toolchain.json hash is exempt from freshness",
        case_stale_toolchain_hash_is_exempt,
        0,
        "PASS: all records valid",
    ),
    (
        "a stale non-exempt input still fails on a record citing the toolchain",
        case_other_input_still_checked_on_exempt_record,
        1,
        "demo/records/20260102-000000-abc1234.md: provenance hash for `rtl/dut.v` is stale",
    ),
    (
        "the exempt toolchain input must still be a tracked file",
        _record_case(inputs=TOOLCHAIN_INPUTS,
                     msg="fixture: cite a toolchain file that was never committed"),
        1,
        "input `layout/toolchain.json` no longer exists in the working tree",
    ),
    (
        "the exempt toolchain input must still carry a well-formed hash",
        case_exempt_input_hash_must_still_be_wellformed,
        1,
        "`layout/toolchain.json` has content_hash ''",
    ),
    (
        "a stale hash for a freeze-pinned decision record is exempt from freshness",
        case_stale_pinned_dr_hash_is_exempt,
        0,
        "PASS: all records valid",
    ),
    (
        "a stale non-exempt input still fails on a record citing the pinned DRs",
        case_other_input_still_checked_on_pinned_dr_record,
        1,
        "demo/records/20260102-000000-abc1234.md: provenance hash for `rtl/dut.v` is stale",
    ),
    (
        "a stale hash for an unpinned decision record still fails",
        case_unpinned_dr_hash_still_fails,
        1,
        "demo/records/20260102-000000-abc1234.md: provenance hash for "
        "`spec/decision-records/0017-submission-isa-freeze.md` is stale",
    ),
    (
        "an untracked pinned decision record still fails",
        case_untracked_pinned_dr_input_still_fails,
        1,
        "input `spec/decision-records/0001-isa.md` is not tracked by git",
    ),
    (
        "the exempt pinned decision record must still carry a well-formed hash",
        case_exempt_pinned_dr_hash_must_still_be_wellformed,
        1,
        "`spec/decision-records/0001-isa.md` has content_hash ''",
    ),
    (
        "tracked record below the inner records/ directory fails its layout check",
        case_nested_below_inner_records_dir,
        1,
        "demo/records/subdir/20260101-000000-abc1234.md: record must sit at",
    ),
    (
        "pathspec-sensitive input spelling is reported untracked per record",
        case_pathspec_input_two_records,
        1,
        "20260102-000000-abc1234.md: input `:notes.txt` is not tracked by git",
    ),
]

# --- store-held inputs (#1140) ---------------------------------------------
# The next layout record keeps its GDS and DRC report in the artifact store.
# Nothing here has a broker or the bytes: these are the offline reference and
# schema checks hosted CI runs. The tracked-file cases above are the other
# storage mode and stay as they were.

STORE_ID = "20260106-000000-abc1234"
STORE_DIR = f"verification/records/demo/artifacts/{STORE_ID}"
STORE_MANIFEST = f"manifests/artifacts/demo-{STORE_ID}.manifest.json"
STORE_OBJECTS = {
    "layout.gds": (b"\x00\x06\x00\x02routed layout stream\n", "application/octet-stream"),
    "klt-drc.json": (b'{"status": "violations", "total": 2}\n', "application/json"),
}


def _store_entry(name: str, data: bytes, media_type: str | None) -> dict:
    sha = hashlib.sha256(data).hexdigest()
    entry = {
        "sha256": sha,
        "size": len(data),
        "kind": "evidence",
        "producer": {"tool": "klt", "version": "0.0.0-selftest",
                     "loom.repo": "owner/repo", "commit": "0" * 40},
        "uri": f"artifact:evidence/owner__repo/{sha[:2]}/{sha}",
        "name": f"{STORE_DIR}/{name}",
    }
    if media_type is not None:
        entry["media_type"] = media_type
    return entry


def _write_store_manifest(repo: Path, entries: list[dict], rel: str = STORE_MANIFEST) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"schema_version": 1, "entries": entries}, indent=2) + "\n",
        encoding="utf-8",
    )


def _store_summary(entries: list[dict], manifest: str = STORE_MANIFEST) -> str:
    rows = "".join(
        f"  | `{e['name'].rsplit('/', 1)[-1]}` | {e['size']} | `{e['sha256']}` |\n"
        for e in entries
    )
    return (
        f"\nStored objects (manifest `{manifest}`; bytes are not in git):\n\n"
        f"  | name | size | sha256 |\n  |---|---|---|\n{rows}"
    )


def _stored_case(
    *,
    entries_of=lambda entries: entries,
    hashes_of=lambda hashes: hashes,
    manifest: str = STORE_MANIFEST,
    cited_manifest: str | None = None,
    commit_bytes: bool = False,
    track_manifest: bool = True,
    summary_of=lambda text: text,
    links: str | None = None,
    second_record: bool = False,
    **record_kwargs,
):
    """A mutation that mints STORE_ID's record with both outputs held in the
    store: a manifest naming each object by its intended tree path, and a
    record citing them through it. The keyword hooks each break one thing."""
    def mutate(repo: Path) -> None:
        entries = [_store_entry(n, data, mt) for n, (data, mt) in STORE_OBJECTS.items()]
        hashes = hashes_of({e["name"]: "sha256:" + e["sha256"] for e in entries})
        written = entries_of([dict(e) for e in entries])
        _write_store_manifest(repo, written, manifest)
        if commit_bytes:
            for name, (data, _) in STORE_OBJECTS.items():
                target = repo / STORE_DIR / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        cite = cited_manifest or manifest
        inputs = [("rtl/dut.v", _sha256_text(DUMMY_RTL))] + [
            (name, digest, cite) for name, digest in hashes.items()
        ]
        _write_record(
            repo, STORE_ID, inputs=inputs,
            links=links if links is not None else (
                f"[DRC](../artifacts/{STORE_ID}/klt-drc.json), "
                f"[layout](../artifacts/{STORE_ID}/layout.gds), "
                f"[run](../artifacts/{STORE_ID}/)"),
            prose_extra=summary_of(_store_summary(entries, cite)),
            **record_kwargs,
        )
        if second_record:
            # A later check of the same layout (the ERC shape): it cites the
            # stored stream through the owning run's manifest and owns nothing.
            gds = f"{STORE_DIR}/layout.gds"
            _write_record(repo, "20260107-000000-abc1234", experiment="erc",
                          inputs=[(gds, hashes[gds], cite)])
        _git(repo, "add", "-A")
        if not track_manifest:
            _git(repo, "rm", "--quiet", "--cached", manifest)
        _git(repo, "commit", "--quiet", "-m", "fixture: store-held layout record")
    return mutate


def _legacy_manifest_only(repo: Path) -> None:
    _write_store_manifest(repo, [
        {**_store_entry(n, data, mt), "name": f"verification/.artifact-scratch/{STORE_ID}/{n}"}
        for n, (data, mt) in STORE_OBJECTS.items()], STORE_MANIFEST)
    _commit_record(repo)


def case_store_manifest_without_its_record(repo: Path) -> None:
    """Both entries are committed; the layout run's own record is not."""
    _stored_case()(repo)
    _git(repo, "rm", "--quiet", f"verification/records/demo/records/{STORE_ID}.md")
    _git(repo, "commit", "--quiet", "-m", "fixture: drop the owning record")


def _one_byte_changed(hashes: dict) -> dict:
    """The record cites bytes one byte away from what the store holds."""
    data = STORE_OBJECTS["klt-drc.json"][0]
    changed = bytes([data[0] ^ 1]) + data[1:]
    name = f"{STORE_DIR}/klt-drc.json"
    return {**hashes, name: "sha256:" + hashlib.sha256(changed).hexdigest()}


def _edit_entry(index: int, **changes):
    def edit(entries: list[dict]) -> list[dict]:
        for key, value in changes.items():
            if value is None:
                entries[index].pop(key, None)
            else:
                entries[index][key] = value
        return entries
    return edit


def case_tracked_one_byte_change_fails(repo: Path) -> None:
    """The tracked storage mode's comparison, one byte away: the record
    cites a tracked artifact whose bytes then differ by a single byte."""
    art = _artifact_dir(repo, "demo", NEW_ID)
    data = STORE_OBJECTS["klt-drc.json"][0]
    (art / "klt-drc.json").write_bytes(bytes([data[0] ^ 1]) + data[1:])
    _commit_record(repo, inputs=[
        (f"verification/records/demo/artifacts/{NEW_ID}/klt-drc.json",
         "sha256:" + hashlib.sha256(data).hexdigest())])


def _commit_store_manifest_at_base(repo: Path) -> None:
    _stored_case()(repo)
    _git(repo, "update-ref", BASE_REF, "HEAD")


def case_prior_manifest_edited(repo: Path) -> None:
    """A manifest already on the base is re-stamped (the `klt artifact put
    --manifest` merge shape): prior manifests stay exactly as committed."""
    _commit_store_manifest_at_base(repo)
    doc = json.loads((repo / STORE_MANIFEST).read_text(encoding="utf-8"))
    doc["entries"][0]["producer"]["commit"] = "1" * 40
    (repo / STORE_MANIFEST).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    _commit(repo, "fixture: re-stamp a committed manifest")


def case_prior_manifest_deleted(repo: Path) -> None:
    _commit_store_manifest_at_base(repo)
    _git(repo, "rm", "--quiet", STORE_MANIFEST)
    _git(repo, "commit", "--quiet", "-m", "fixture: delete a committed manifest")


STORED_CASES = [
    (
        "a record with both outputs in the store and absent from git passes",
        _stored_case(second_record=True),
        0,
        "PASS: all records valid",
    ),
    (
        "stored mode: a one-byte change to the cited bytes fails the comparison",
        _stored_case(hashes_of=_one_byte_changed),
        1,
        "are not the bytes this record cites",
    ),
    (
        "tracked mode: a one-byte change to the cited bytes still fails",
        case_tracked_one_byte_change_fails,
        1,
        "klt-drc.json` is stale",
    ),
    (
        "stored bytes committed beside their manifest fail",
        _stored_case(commit_bytes=True),
        1,
        "is also tracked by git",
    ),
    (
        "a stored input the manifest does not name fails",
        _stored_case(entries_of=lambda entries: entries[1:]),
        1,
        "has 0 entries named by that tree path",
    ),
    (
        "a stored entry without a media type fails",
        _stored_case(entries_of=_edit_entry(0, media_type=None)),
        1,
        "`media_type` is missing",
    ),
    (
        "a stored entry without a size fails",
        _stored_case(entries_of=_edit_entry(1, size=None)),
        1,
        "`size` must be a positive integer",
    ),
    (
        "a stored entry without a producer fails, as klt refuses its manifest",
        _stored_case(entries_of=_edit_entry(0, producer=None)),
        1,
        "`producer` must be an object",
    ),
    (
        "one malformed entry makes the whole manifest unusable",
        _stored_case(entries_of=lambda entries: [*entries, {**entries[0], "name": "x", "producer": {"tool": "klt"}}]),
        1,
        "`producer` must carry exactly",
    ),
    (
        "a stored entry that is not kind `evidence` fails",
        _stored_case(entries_of=_edit_entry(0, kind="scratch")),
        1,
        "`kind` must be `evidence`",
    ),
    (
        "a stored entry with a storage location instead of an artifact URI fails",
        _stored_case(entries_of=_edit_entry(0, uri="https://example.invalid/layout.gds")),
        1,
        "`uri` must be a string starting with `artifact:`",
    ),
    (
        "a stored artifact must be named by its own run's manifest",
        _stored_case(manifest="manifests/artifacts/demo-20260101-000000-abc1234.manifest.json"),
        1,
        f"is named by the run's own manifest `{STORE_MANIFEST}`",
    ),
    (
        "a manifest that is on disk but not committed cannot back a record",
        _stored_case(track_manifest=False),
        1,
        f"manifest `{STORE_MANIFEST}` is not a tracked file",
    ),
    (
        "a malformed artifact_manifest reference fails",
        _stored_case(cited_manifest="s3://bucket/demo.manifest.json"),
        1,
        "has artifact_manifest 's3://bucket/demo.manifest.json'",
    ),
    (
        "the owning record must summarise each stored object",
        _stored_case(summary_of=lambda text: "\nStored objects: see the manifest.\n"),
        1,
        "summary of store-held",
    ),
    (
        "keeping the links but omitting the DRC input and summary row fails",
        _stored_case(hashes_of=lambda hashes: {p: h for p, h in hashes.items() if p.endswith(".gds")},
                     summary_of=lambda text: text.rsplit("  |", 1)[0]),
        1,
        f"must list `{STORE_DIR}/klt-drc.json`",
    ),
    (
        "a summary alone cannot replace all the owner's stored inputs",
        _stored_case(hashes_of=lambda hashes: {}, links="[RTL](../../../../rtl/dut.v)"),
        1,
        f"must list `{STORE_DIR}/layout.gds`",
    ),
    (
        "a run with stored tree-path artifacts needs its tracked record",
        case_store_manifest_without_its_record,
        1,
        f"stores artifacts of a run whose record `verification/records/demo/records/{STORE_ID}.md`",
    ),
    (
        "legacy staging names need no owning record",
        _legacy_manifest_only,
        0,
        "PASS: all records valid",
    ),
    (
        "legacy staging names do not impose tree-path input and summary requirements",
        _stored_case(entries_of=lambda entries: [
            {**e, "name": f"verification/.artifact-scratch/{STORE_ID}/{Path(e['name']).name}"}
            for e in entries
        ], hashes_of=lambda hashes: {}, summary_of=lambda text: "", links="legacy run"),
        0,
        "PASS: all records valid",
    ),
    (
        "the owning record must name the PDK version",
        _stored_case(provenance_patch={"pdk": None}),
        1,
        "must give the PDK `name` and `version`",
    ),
    (
        "the owning record must name the tool version",
        _stored_case(provenance_patch={"klt_version": None}),
        1,
        "must give the tool version",
    ),
    (
        "a link to an artifact neither tracked nor stored fails",
        _stored_case(links=f"[LVS](../artifacts/{STORE_ID}/klt-lvs.json)"),
        1,
        f"artifact link `(../artifacts/{STORE_ID}/klt-lvs.json)` does not resolve",
    ),
]
CASES += STORED_CASES

# The merge queue diffs against its explicit SHA. Pull requests and pushes
# use the merge base with origin/main. Exercise both CLI modes on both paths.

BASE_SHA_UNAVAILABLE = "0" * 40


def _base_sha_of_fixture(repo: Path) -> str:
    return _git(repo, "rev-parse", BASE_REF).strip()


def case_diverged_additions(repo: Path) -> None:
    """The upstream and topic commits each add a different record."""
    case_new_record_is_a_pure_addition(repo)
    _git(repo, "update-ref", BASE_REF, "HEAD")
    _git(repo, "checkout", "--quiet", "--detach", "HEAD^")
    _commit_record(repo, msg="fixture: add a record on the topic branch")


STRICT_DIFF_CASES = [
    (
        "a superseded new regression still needs its own manifest",
        case_missing_first_manifest,
        _base_sha_of_fixture,
        1,
        "missing manifests/artifacts/random-regression-20260101-000000-abc1234.manifest.json",
    ),
    (
        "a link alone does not pin a new regression manifest",
        lambda repo: case_stored_regression(repo, pin=False),
        None,
        1,
        "must pin its own manifest",
    ),
    (
        "the committed regression manifest must match the pinned bytes",
        case_changed_regression_manifest,
        _base_sha_of_fixture,
        1,
        "must pin its own manifest",
    ),
    (
        "a new regression with its own pinned manifest passes",
        case_stored_regression,
        None,
        0,
        "no append-only violations",
    ),
    (
        "an unavailable --base-sha commit fails explicitly",
        case_valid,
        lambda repo: BASE_SHA_UNAVAILABLE,
        1,
        "append-only check: base commit `" + BASE_SHA_UNAVAILABLE + "` is not available",
    ),
    (
        "an empty --base-sha fails explicitly (a payload without a base)",
        case_valid,
        lambda repo: "",
        1,
        "append-only check: base commit `` is not available",
    ),
    (
        "a record modified relative to --base-sha fails (append-only)",
        case_edited_existing_record,
        _base_sha_of_fixture,
        1,
        "append-only violation",
    ),
    (
        "adding a new record is allowed against --base-sha",
        case_new_record_is_a_pure_addition,
        _base_sha_of_fixture,
        0,
        "no append-only violations",
    ),
    (
        "the origin/main merge base rejects edits to existing records",
        case_edited_existing_record,
        None,
        1,
        "append-only violation",
    ),
    (
        "the origin/main merge base allows additions on diverged branches",
        case_diverged_additions,
        None,
        0,
        "no append-only violations relative to origin/main",
    ),
    (
        "an explicit queue SHA detects a record missing from the trial merge",
        case_diverged_additions,
        _base_sha_of_fixture,
        1,
        "append-only violation",
    ),
    (
        "adding a store manifest with its record is a pure addition",
        _stored_case(),
        None,
        0,
        "no append-only violations",
    ),
    (
        "a prior store manifest that is re-stamped fails (append-only)",
        case_prior_manifest_edited,
        None,
        1,
        f"append-only violation: `M` on {STORE_MANIFEST}",
    ),
    (
        "a prior store manifest that is deleted fails (append-only)",
        case_prior_manifest_deleted,
        _base_sha_of_fixture,
        1,
        f"append-only violation: `D` on {STORE_MANIFEST}",
    ),
]


def _linter_problems(
    exit_code: int, output: str, expected_exit: int, expected_substring: str = ""
) -> list[str]:
    """Problems with one linter run; empty means it behaved as specified."""
    problems = []
    if exit_code != expected_exit:
        problems.append(f"exit {exit_code}, expected {expected_exit}")
    if expected_substring and expected_substring not in output:
        problems.append(f"output missing {expected_substring!r}")
    if "Traceback (most recent call last)" in output:
        problems.append("linter crashed with a traceback")
    return problems


def _report_case(name: str, problems: list[str], output: str) -> bool:
    """Report one self-test case; False when it did not behave as specified."""
    if problems:
        print(f"FAIL: {name}")
        for problem in problems:
            print(f"  - {problem}")
        print("  --- linter output ---")
        for line in output.splitlines():
            print(f"  | {line}")
        return False
    print(f"OK:   {name}")
    return True


def _run_fixture(mutate, template: Path, *options: str, base_sha_of=None) -> tuple[int, str]:
    """Apply the mutation to a fresh fixture and run the requested CLI mode."""
    with tempfile.TemporaryDirectory(prefix="record-linter-selftest-") as tmpdir:
        repo = _clone_fixture(Path(tmpdir), template)
        mutate(repo)
        if base_sha_of is not None:
            options += ("--base-sha", base_sha_of(repo))
        return run_linter(repo, *options)


PROBE = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import check_records as cr
calls = {"git": [], "sha": []}
def count_git(event, args):
    if event == "subprocess.Popen" and args[0] == "git":
        calls["git"].append(args[1][1:])
sys.addaudithook(count_git)
orig_sha = cr.sha256_of
def sha(p):
    calls["sha"].append(str(p)); return orig_sha(p)
cr.sha256_of = sha
ctx = cr.InputContext()
out = []
for r in map(Path, sys.argv[2:4]):
    meta = cr._extract_meta_block(r.read_text(encoding="utf-8"), r)
    out.append(cr.check_hash_freshness(r, set(), meta, ctx))
print(json.dumps({**calls, "errors": out, "inventory": sorted(ctx.inventory)}))
"""


def pathspec_scenarios(template: Path) -> list[tuple[str, list[str], str]]:
    """Cases needing more than the linter CLI: the re-mint report on the
    pathspec fixture, and operation counts of the optimized linter (#723)."""
    results = []
    with tempfile.TemporaryDirectory(prefix="record-linter-selftest-") as tmpdir:
        repo = _clone_fixture(Path(tmpdir), template)
        for name in ("remint_records.py", "results_report.py"):
            shutil.copyfile(SCRIPT_DIR / name, repo / "verification" / name)
        _write_pathspec_pair(repo)
        (repo / NOTES_NAME).write_text("changed\n", encoding="utf-8")
        _commit(repo, "fixture: two records citing a changed pathspec-named input")
        code, out = run_linter(repo)
        problems = []
        if code != 1 or out.count("input `:notes.txt` is not tracked by git") != 2:
            problems.append("linter must report the tracking error once per record, exit 1")
        res = subprocess.run(
            [sys.executable, str(repo / "verification" / "remint_records.py")],
            cwd=repo, capture_output=True, text=True)
        rout = res.stdout + res.stderr
        if res.returncode != 0 or "no stale live records" not in rout:
            problems.append("re-mint report must print `no stale live records`, exit 0")
        results.append(("pathspec input: linter and re-mint report", problems, out + rout))

    with tempfile.TemporaryDirectory(prefix="record-linter-selftest-") as tmpdir:
        repo = _clone_fixture(Path(tmpdir), template)
        (repo / NOTES_NAME).write_text(NOTES_BODY, encoding="utf-8")
        (repo / " notes.txt").touch()
        (repo / "record\rname.txt").touch()
        ids = ["20260102-000000-abc1234", "20260103-000000-abc1234"]
        inputs = [("rtl/dut.v", _sha256_text(DUMMY_RTL)),
                  (NOTES_NAME, _sha256_text(NOTES_BODY))]
        for rid in ids:
            _write_record(repo, rid, inputs=inputs)
        _track_non_utf8_empty(repo, b"unrelated-\xe9", "fixture: two records sharing inputs")
        paths = [str(record_path(repo, "demo", rid)) for rid in ids]

        def probe() -> dict:
            res = subprocess.run(
                [sys.executable, "-c", PROBE, str(repo / "verification"), *paths],
                cwd=repo, capture_output=True, text=True)
            return json.loads(res.stdout) if res.returncode == 0 else {"fail": res.stderr}

        first = probe()
        problems = []
        if "fail" in first:
            problems.append(first["fail"])
        else:
            raw_names = subprocess.check_output(["git", "ls-files", "-z"], cwd=repo)
            expected_names = sorted(os.fsdecode(name) for name in raw_names.split(b"\0") if name)
            if first["inventory"] != expected_names:
                problems.append("inventory must preserve the exact names in the Git index")
            lookups = [c for c in first["git"] if "--error-unmatch" in c]
            if [c for c in first["git"] if c == ["ls-files", "-z"]] != [["ls-files", "-z"]]:
                problems.append("expected exactly one repository inventory call")
            if len(lookups) != 1 or lookups[0][-1] != NOTES_NAME:
                problems.append(f"expected one fallback lookup for {NOTES_NAME}, got {lookups}")
            if len([p for p in first["sha"] if p.endswith("dut.v")]) != 1:
                problems.append("expected one content hash for the ordinary input")
            if sum("is not tracked" in e for errs in first["errors"] for e in errs) != 2:
                problems.append("each record must report the untracked pathspec input")
        (repo / "rtl" / "dut.v").write_text(DUMMY_RTL + "// v2\n", encoding="utf-8")
        second = probe()
        if "fail" in second or sum(
                "rtl/dut.v` is stale" in e for errs in second["errors"] for e in errs) != 2:
            problems.append("both records must name the edited ordinary input as stale")
        results.append(("operation counts on shared inputs", problems, json.dumps(first)))
    return results


def main() -> int:
    if not LINTER.exists():
        print(f"FATAL: {LINTER} not found", file=sys.stderr)
        return 1
    if not REPO_UTILS.exists():
        print(f"FATAL: {REPO_UTILS} not found", file=sys.stderr)
        return 1

    # Per-entry rule (#472): an invalid sibling is reported but never makes
    # the valid entry's target look live (stale) again. These cases keep
    # their specialized per-record stale-ID comparisons (#542) and count in
    # the banner and summary totals.
    stale_cases = (
        ("valid id beside an int stays superseded", case_supersedes_list_valid_beside_int, set()),
        ("valid id beside nulls stays superseded", case_supersedes_list_valid_beside_nulls, set()),
        ("duplicate list leaves the uniquely named sibling superseded",
         case_supersedes_list_valid_beside_duplicates, {LEAF_1}),
    )
    diff_modes = [(), ("--append-only",)]
    total = len(stale_cases) + len(CASES) + len(diff_modes) * len(STRICT_DIFF_CASES) + 2
    failures = 0

    print(f"== check_records.py self-test ({total} cases) ==")

    # The baseline fixture is built once and cloned per case. Five mutations
    # carry two default-argument assertions each, so a mutation's plain
    # linter run is shared by every row that names it.
    runs = {}
    with tempfile.TemporaryDirectory(prefix="record-linter-selftest-") as tmpdir:
        template = build_fixture_repo(Path(tmpdir))

        for name, mutate, expected_stale in stale_cases:
            if mutate not in runs:
                runs[mutate] = _run_fixture(mutate, template)
            exit_code, output = runs[mutate]
            stale_ids = {rid for rid in (LEAF_1, LEAF_2) for line in output.splitlines()
                         if f"{rid}.md:" in line and "is stale" in line}
            problems = []
            if stale_ids != expected_stale:
                problems.append(
                    f"stale records {sorted(stale_ids)}, expected {sorted(expected_stale)}")
            problems.extend(_linter_problems(exit_code, output, expected_exit=1))
            if not _report_case(name, problems, output):
                failures += 1

        for name, mutate, expected_exit, expected_substring in CASES:
            if mutate not in runs:
                runs[mutate] = _run_fixture(mutate, template)
            exit_code, output = runs[mutate]
            problems = _linter_problems(exit_code, output, expected_exit, expected_substring)
            if not _report_case(name, problems, output):
                failures += 1

        for mode in diff_modes:
            mode_name = " ".join(mode) or "full check"
            for name, mutate, base_sha_of, expected_exit, expected_substring in STRICT_DIFF_CASES:
                exit_code, output = _run_fixture(mutate, template, *mode, base_sha_of=base_sha_of)
                problems = _linter_problems(exit_code, output, expected_exit, expected_substring)
                if mode and "== linting " in output:
                    problems.append("--append-only ran the record corpus checks")
                if not _report_case(f"{mode_name}: {name}", problems, output):
                    failures += 1

        for name, problems, output in pathspec_scenarios(template):
            if not _report_case(name, problems, output):
                failures += 1

    print()
    if failures:
        print(f"FAIL: {failures}/{total} self-test case(s) did not behave as specified")
        return 1
    print(f"PASS: all {total} self-test cases behaved as specified")
    return 0


if __name__ == "__main__":
    sys.exit(main())
