#!/usr/bin/env python3
"""Self-test for scripts/check_isa_freeze.py.

Each case gets its own copy of a two-commit git repository with a freeze
manifest, a freeze record and the files they pin. `npm run lint` also runs
the checker against the real repository.

Run: python3 scripts/test_check_isa_freeze.py
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_isa_freeze as cif  # noqa: E402

RECORD = "spec/decision-records/0017-submission-isa-freeze.md"
CORE = "rtl/core.v"
ISA = "spec/decision-records/0001-isa.md"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def git(repo: Path, *args: str) -> str:
    config = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(
        ["git", "-C", str(repo), *config, *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def write_manifest(repo: Path, manifest: dict) -> None:
    write(repo / cif.MANIFEST_REL, json.dumps(manifest, indent=2) + "\n")


def write_record(repo: Path, pins: list[dict]) -> None:
    rows = "\n".join(f"| `{p['path']}` | `{p['sha256']}` |" for p in pins)
    write(repo / RECORD, f"# 0017\n\nMachine-readable: `{cif.MANIFEST_REL}`.\n\n{rows}\n")


class IsaFreezeCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        repo = cls._template = Path(tmp.name)
        git(repo, "init", "-q", "-b", "main")
        write(repo / CORE, "module core; endmodule\n")
        write(repo / ISA, "# 0001\nopcodes\n")
        commit(repo, "base")
        cls._base_manifest = {
            "schema": "isa-freeze/v1",
            "record": RECORD,
            "freeze_base_commit": git(repo, "rev-parse", "HEAD").strip(),
            "first_amending_dr": 18,
            "pins": [
                {"path": CORE, "sha256": sha("module core; endmodule\n"), "why": "the core"},
                {"path": ISA, "sha256": sha("# 0001\nopcodes\n"), "why": "the opcodes"},
            ],
            "amendments": [],
        }
        write_manifest(repo, cls._base_manifest)
        write_record(repo, cls._base_manifest["pins"])
        commit(repo, "freeze")

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = shutil.copytree(self._template, Path(tmp.name) / "repo")
        self.manifest = copy.deepcopy(self._base_manifest)

    def assert_check(self, expected: int, *needles: str, base_ref: str = "no-such-ref") -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cif.main(["--repo", str(self.repo), "--base-ref", base_ref])
        output = out.getvalue() + err.getvalue()
        self.assertEqual(code, expected, output)
        for needle in needles:
            self.assertIn(needle, output)

    def amend(self, rel: str, new_text: str | None = None, dr: int | None = 18, *, op: str = "modify", **over) -> None:
        entry = {"path": rel, "kind": "isa-change", "invalidates_row13_evidence": False}
        if dr is not None:
            entry["dr"] = dr
        if op != "modify":
            entry["op"] = op
        if op != "pin":
            for previous in reversed(self.manifest["amendments"]):
                if previous["path"] == rel:
                    entry["sha256_before"] = previous["sha256_after"]
                    break
            else:
                entry["sha256_before"] = next(p["sha256"] for p in self.manifest["pins"] if p["path"] == rel)
        if op != "unpin":
            assert new_text is not None, f"{op} needs new file contents"
            entry["sha256_after"] = sha(new_text)
        entry.update(over)
        self.manifest["amendments"].append(entry)
        if new_text is not None:
            write(self.repo / rel, new_text)
        write_manifest(self.repo, self.manifest)

    def write_dr(self, number: int, mentions: str) -> None:
        write(self.repo / f"spec/decision-records/{number:04d}-amend.md", f"# {number:04d}\n\nAmends `{mentions}`.\n")

    # -- cases -----------------------------------------------------------
    def test_clean_tree_passes(self) -> None:
        self.assert_check(0, "OK: 2 ISA-defining file(s)")

    def test_unamended_edit_fails(self) -> None:
        write(self.repo / CORE, "module core; wire x; endmodule\n")
        self.assert_check(1, f"{CORE}: sha256", "0018 or later")

    def test_edit_with_later_dr_passes(self) -> None:
        self.write_dr(18, CORE)
        self.amend(CORE, "module core; wire x; endmodule\n")
        self.assert_check(0, "1 amendment(s)")

    def test_chained_amendments_pass_and_break(self) -> None:
        self.write_dr(18, CORE)
        self.write_dr(19, CORE)
        self.amend(CORE, "v2\n", dr=18)
        self.amend(CORE, "v3\n", dr=19, kind="conformance-fix")
        self.assert_check(0)
        self.manifest["amendments"][1]["sha256_before"] = sha("something else\n")
        write_manifest(self.repo, self.manifest)
        self.assert_check(1, "does not continue the chain")

    def test_amendment_citing_earlier_dr_fails(self) -> None:
        self.write_dr(16, CORE)
        self.amend(CORE, "v2\n", dr=16)
        self.assert_check(1, "below 0018")

    def test_amendment_citing_missing_dr_fails(self) -> None:
        self.amend(CORE, "v2\n", dr=18)
        self.assert_check(1, "no decision record 0018")

    def test_amending_dr_must_name_the_path(self) -> None:
        self.write_dr(18, "some/other/file.v")
        self.amend(CORE, "v2\n", dr=18)
        self.assert_check(1, "does not name the amended path")

    def test_amendment_needs_row13_answer_and_kind(self) -> None:
        self.write_dr(18, CORE)
        self.amend(CORE, "v2\n", dr=18, kind="tweak", invalidates_row13_evidence="maybe")
        self.assert_check(1, "kind must be one of", "invalidates_row13_evidence must be true or false")

    def note(self, ref: str = "#218", **over) -> None:
        """A dated note on a pinned record, amended by an issue/PR ref only."""
        fields = {"kind": "no-behaviour-change", "ref": ref, "summary": "dated note"}
        fields.update(over)
        self.amend(ISA, "# 0001\nopcodes\n\n> Dated note.\n", dr=None, **fields)

    def test_notes_only_change_with_issue_ref_passes(self) -> None:
        self.note("#218")
        self.assert_check(0)

    def test_notes_only_change_with_cross_repo_ref_passes(self) -> None:
        self.note("2AMLogic/sg13cmos5l-protocol-emulator#84")
        self.assert_check(0)

    def test_isa_change_with_issue_ref_fails(self) -> None:
        self.amend(CORE, "v2\n", dr=None, kind="isa-change", ref="#218")
        self.assert_check(1, "kind isa-change needs a decision record")

    def test_conformance_fix_with_issue_ref_fails(self) -> None:
        self.amend(CORE, "v2\n", dr=None, kind="conformance-fix", ref="#218")
        self.assert_check(1, "kind conformance-fix needs a decision record")

    def test_notes_only_change_cannot_invalidate_row13(self) -> None:
        self.note(invalidates_row13_evidence=True)
        self.assert_check(1, "cannot invalidate row 13 evidence")

    def test_malformed_ref_fails(self) -> None:
        for bad in ("218", "#0", "https://github.com/o/r/pull/218", "#218 and more", ""):
            with self.subTest(ref=bad):
                self.manifest["amendments"] = []
                write(self.repo / ISA, "# 0001\nopcodes\n")
                self.note(bad)
                self.assert_check(1, "must be an issue or PR reference")

    def test_ref_only_amendment_needs_summary(self) -> None:
        self.note(summary=" ")
        self.assert_check(1, "'summary'")

    def test_notes_only_change_with_no_citation_fails(self) -> None:
        self.amend(ISA, "# 0001\nopcodes\nfix\n", dr=None, kind="no-behaviour-change", summary="typo")
        self.assert_check(1, "cite a decision record (dr) or an issue/PR reference (ref)")

    def test_editing_a_pin_instead_of_amending_fails(self) -> None:
        # Re-pinning in the manifest and the record together still fails:
        # the pin no longer matches the freeze commit.
        write(self.repo / CORE, "v2\n")
        self.manifest["pins"][0]["sha256"] = sha("v2\n")
        write_manifest(self.repo, self.manifest)
        write_record(self.repo, self.manifest["pins"])
        self.assert_check(1, "pin does not match the file at freeze commit")

    def test_record_and_manifest_must_agree(self) -> None:
        wrong = [dict(p) for p in self.manifest["pins"]]
        wrong[1]["sha256"] = sha("other\n")
        write_record(self.repo, wrong)
        self.assert_check(1, "pin different hashes")

    def test_symlink_pin_fails(self) -> None:
        write(self.repo / "rtl/real.v", "module core; endmodule\n")
        (self.repo / "src").mkdir()
        os.symlink("../rtl/real.v", self.repo / "src" / "core.v")
        git(self.repo, "add", "-A")
        self.manifest["pins"].append({"path": "src/core.v", "sha256": sha("module core; endmodule\n"), "why": "x"})
        write_manifest(self.repo, self.manifest)
        write_record(self.repo, self.manifest["pins"])
        self.assert_check(1, "symlink")

    def test_untracked_or_missing_pin_fails(self) -> None:
        self.manifest["pins"].append({"path": "rtl/new.v", "sha256": sha("x\n"), "why": "x"})
        write_manifest(self.repo, self.manifest)
        write_record(self.repo, self.manifest["pins"])
        self.assert_check(1, "rtl/new.v: pinned but not tracked")

    def test_bad_manifest_shapes_fail(self) -> None:
        self.manifest["freeze_base_commit"] = "e74d2b6"
        self.manifest["pins"][0]["path"] = "../escape.v"
        write_manifest(self.repo, self.manifest)
        self.assert_check(1, "full 40-hex commit", "repo-relative POSIX path")

    def test_unreadable_manifest_exits_2(self) -> None:
        write(self.repo / cif.MANIFEST_REL, "{not json")
        self.assert_check(2, "not valid JSON")

    def test_missing_freeze_commit_is_a_note_not_a_failure(self) -> None:
        # Rewrite the freezing commit itself, so the manifest's first
        # committed version already names the absent commit.
        self.manifest["freeze_base_commit"] = "0" * 40
        write_manifest(self.repo, self.manifest)
        git(self.repo, "commit", "-q", "-a", "--amend", "-m", "freeze")
        self.assert_check(0, "NOTE: freeze commit")

    # -- shrinking or rewriting the pinned set (PR #233 review) ----------
    def drop_pin(self, rel: str, *, from_manifest: bool = True, from_record: bool = False) -> None:
        kept = [p for p in self.manifest["pins"] if p["path"] != rel]
        if from_manifest:
            self.manifest["pins"] = kept
            write_manifest(self.repo, self.manifest)
        if from_record:
            write_record(self.repo, kept)

    def test_removing_a_manifest_pin_fails_with_file_unchanged(self) -> None:
        self.drop_pin(CORE)
        self.assert_check(1, f"{CORE}: pinned in {RECORD} but not in")

    def test_removing_a_manifest_pin_fails_with_file_changed(self) -> None:
        # The reviewer's repro: drop CORE from the manifest, change CORE,
        # leave the record alone.
        self.drop_pin(CORE)
        write(self.repo / CORE, "module core; wire changed; endmodule\n")
        self.assert_check(1, f"{CORE}: pinned in {RECORD} but not in")

    def test_removing_a_record_row_fails(self) -> None:
        self.drop_pin(CORE, from_manifest=False, from_record=True)
        write(self.repo / CORE, "module core; wire changed; endmodule\n")
        self.assert_check(1, f"{CORE}: pinned in {cif.MANIFEST_REL} but missing from {RECORD}")

    def test_removing_a_pin_from_both_fails_against_first_commit(self) -> None:
        self.drop_pin(CORE, from_manifest=True, from_record=True)
        write(self.repo / CORE, "module core; wire changed; endmodule\n")
        self.assert_check(1, f"removed {CORE}")
        # Committing the removal does not move the anchor.
        commit(self.repo, "drop the pin")
        self.assert_check(1, "as first committed")

    def test_rehashing_a_pin_in_both_and_committing_fails(self) -> None:
        write(self.repo / CORE, "v2\n")
        self.manifest["pins"][0]["sha256"] = sha("v2\n")
        write_manifest(self.repo, self.manifest)
        write_record(self.repo, self.manifest["pins"])
        commit(self.repo, "re-pin")
        self.assert_check(1, f"re-hashed {CORE}")

    def test_changing_the_freeze_commit_fails(self) -> None:
        self.manifest["freeze_base_commit"] = "0" * 40
        write_manifest(self.repo, self.manifest)
        self.assert_check(1, "freeze_base_commit: changed")

    def test_duplicate_record_row_fails(self) -> None:
        write_record(self.repo, self.manifest["pins"] + [self.manifest["pins"][0]])
        self.assert_check(1, "appears twice in the pin table")

    def test_unpin_by_amendment_with_dr_passes(self) -> None:
        self.write_dr(18, CORE)
        self.amend(CORE, op="unpin")
        write(self.repo / CORE, "moved away\n")
        self.assert_check(0, "OK: 1 ISA-defining file(s)")

    def test_unpin_with_only_a_ref_fails(self) -> None:
        self.amend(CORE, op="unpin", dr=None, kind="no-behaviour-change", ref="#218", summary="x")
        self.assert_check(1, "op unpin changes the pinned set and needs a decision record")

    def test_pin_a_new_file_by_amendment_is_then_checked(self) -> None:
        self.write_dr(18, "rtl/new.v")
        self.amend("rtl/new.v", "new\n", op="pin")
        commit(self.repo, "pin new")
        self.assert_check(0, "OK: 3 ISA-defining file(s)")
        write(self.repo / "rtl/new.v", "changed\n")
        self.assert_check(1, "rtl/new.v: sha256")

    def test_amendments_on_the_base_ref_are_append_only(self) -> None:
        self.write_dr(18, CORE)
        self.amend(CORE, "v2\n", dr=18)
        commit(self.repo, "amend on main")
        git(self.repo, "checkout", "-q", "-b", "topic")
        self.assert_check(0, base_ref="main")
        # Rewrite the landed amendment and the file to match: still refused.
        self.manifest["amendments"][0]["sha256_after"] = sha("v3\n")
        write(self.repo / CORE, "v3\n")
        write_manifest(self.repo, self.manifest)
        self.assert_check(1, "amendments are append-only", base_ref="main")
        # Appending instead passes.
        self.manifest["amendments"][0]["sha256_after"] = sha("v2\n")
        self.amend(CORE, "v3\n", dr=18)
        self.assert_check(0, base_ref="main")


if __name__ == "__main__":
    unittest.main()
