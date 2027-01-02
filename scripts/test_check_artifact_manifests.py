#!/usr/bin/env python3
"""Self-test for scripts/check_artifact_manifests.py.

Run: python3 scripts/test_check_artifact_manifests.py
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_artifact_manifests as cam  # noqa: E402

PAYLOAD = b"raw simulation output\n"
SHA = hashlib.sha256(PAYLOAD).hexdigest()


def entry(**over) -> dict:
    e = {
        "sha256": SHA,
        "size": len(PAYLOAD),
        "kind": "evidence",
        "producer": {"tool": "klt", "version": "0.0.0-selftest", "loom.repo": "owner/repo", "commit": None},
        "uri": f"artifact:evidence/owner__repo/{SHA[:2]}/{SHA}",
        "name": "out.log",
    }
    e.update(over)
    return e


class ArtifactManifestCheck(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        (self.repo / "manifests" / "artifacts").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def add(self, rel: str, data: bytes | str) -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        subprocess.run(["git", "add", "-f", rel], cwd=self.repo, check=True)

    def manifest(self, entries: list, name: str = "bench-run.manifest.json", **top) -> None:
        doc = {"schema_version": 1, "entries": entries}
        doc.update(top)
        self.add(f"manifests/artifacts/{name}", json.dumps(doc))

    def errors(self) -> list[str]:
        return cam.check(self.repo)

    def test_good_manifest_passes(self) -> None:
        self.manifest([entry()])
        self.assertEqual(self.errors(), [])

    def test_no_manifests_passes(self) -> None:
        self.assertEqual(self.errors(), [])

    def test_non_artifact_uri_fails(self) -> None:
        self.manifest([entry(uri="https://example.invalid/x/" + SHA)])
        self.assertTrue(any("artifact:" in e for e in self.errors()))

    def test_bucket_uri_fails(self) -> None:
        self.manifest([entry(uri="s3://bucket/" + SHA)])
        self.assertTrue(any("s3://" in e for e in self.errors()))

    def test_bad_schema_fails(self) -> None:
        self.manifest([entry(sha256="XYZ"), entry(size=-1, kind="x", name="")])
        errs = self.errors()
        self.assertTrue(any("sha256" in e for e in errs))
        self.assertTrue(any("size" in e for e in errs))
        self.assertTrue(any("kind" in e for e in errs))
        self.assertTrue(any("name" in e for e in errs))

    def test_wrong_schema_version_and_empty_fail(self) -> None:
        self.add("manifests/artifacts/a.manifest.json", json.dumps({"schema_version": 2, "entries": [entry()]}))
        self.add("manifests/artifacts/b.manifest.json", json.dumps({"schema_version": 1, "entries": []}))
        self.add("manifests/artifacts/c.manifest.json", "{not json")
        self.assertEqual(len(self.errors()), 3)

    def test_uri_not_ending_in_sha_fails(self) -> None:
        self.manifest([entry(uri="artifact:evidence/other")])
        self.assertTrue(any("end in" in e for e in self.errors()))

    def test_committed_stored_bytes_fail(self) -> None:
        self.manifest([entry()])
        self.add("verification/records/x/artifacts/r/out.log", PAYLOAD)
        errs = self.errors()
        self.assertEqual(len(errs), 1)
        self.assertIn("bytes are also committed", errs[0])

    def test_same_size_different_bytes_passes(self) -> None:
        self.manifest([entry()])
        self.add("other.log", b"x" * len(PAYLOAD))
        self.assertEqual(self.errors(), [])

    def test_tracked_file_in_scratch_fails(self) -> None:
        self.add(cam.SCRATCH_DIR + "/r/a.log", "anything")
        self.assertTrue(any("staging dir" in e for e in self.errors()))

    def test_an_entry_klt_refuses_fails(self) -> None:
        good = entry()
        no_producer = {k: v for k, v in good.items() if k != "producer"}
        short_producer = entry(producer={"tool": "klt"})
        for bad, message in [(no_producer, "`producer` must be an object"),
                             (short_producer, "`producer` must carry exactly"),
                             (entry(size=0), "`size` must be a positive integer"),
                             (entry(note="x"), "unknown field(s) note"),
                             (entry(media_type=3), "`media_type` must be a string")]:
            with self.subTest(message=message):
                self.manifest([bad, good])
                self.assertTrue(any(message in e for e in self.errors()), self.errors())

    def test_the_published_audit_must_name_the_report_of_record(self) -> None:
        name = f"{self.RUN}/klt-drc.json"
        report = self.tree_entry("klt-drc.json", b"{}\n")
        for stored in (False, True):
            with self.subTest(stored=stored):
                if stored:
                    subprocess.run(["git", "rm", "-qf", name], cwd=self.repo, check=True)
                    self.manifest([report], name=self.RUN_MANIFEST)
                else:
                    self.add(name, b"{}\n")
                for digest, ok in [(report["sha256"], True), ("0" + report["sha256"][1:], False)]:
                    self.add(cam.ASSURANCE_SUMMARY, json.dumps({"tracks": [{"klt": {
                        "source_artifact": name, "source_sha256": digest, "bound_gds_sha256": "ab" * 32}}]}))
                    errs = [e for e in self.errors() if "the audit read" in e]
                    self.assertEqual(not errs, ok, errs)
        self.add(cam.ASSURANCE_SUMMARY, json.dumps({
            "source_artifact": "gone.json", "source_sha256": SHA, "bound_gds_sha256": "ab" * 32}))
        self.assertTrue(any("neither tracked nor store-held" in e for e in self.errors()))

    # --- tree-path entries, cited manifests, regenerated bytes (issue #1140) --

    RUN = "verification/records/layout-check/artifacts/20270102-000000-abc1234"
    RUN_MANIFEST = "layout-check-20270102-000000-abc1234.manifest.json"

    def tree_entry(self, file: str = "layout.gds", data: bytes = PAYLOAD, **over) -> dict:
        sha = hashlib.sha256(data).hexdigest()
        e = entry(sha256=sha, size=len(data), name=f"{self.RUN}/{file}",
                  uri=f"artifact:evidence/owner__repo/{sha[:2]}/{sha}",
                  media_type="application/octet-stream")
        e.update(over)
        return e

    def test_tree_path_entry_in_its_own_manifest_passes(self) -> None:
        self.manifest([self.tree_entry(), self.tree_entry("klt-drc.json", b"{}\n")],
                      name=self.RUN_MANIFEST)
        self.assertEqual(self.errors(), [])

    def test_tree_path_entry_in_another_runs_manifest_fails(self) -> None:
        self.manifest([self.tree_entry()], name="layout-check-20270101-000000-abc1234.manifest.json")
        self.assertTrue(any("own manifest" in e and self.RUN_MANIFEST in e for e in self.errors()))

    def test_tree_path_entry_needs_media_type_and_a_unique_name(self) -> None:
        bare = self.tree_entry()
        del bare["media_type"]
        self.manifest([bare, self.tree_entry(data=b"other bytes\n")], name=self.RUN_MANIFEST)
        errs = self.errors()
        self.assertTrue(any("media_type" in e for e in errs))
        self.assertTrue(any("more than one entry" in e for e in errs))

    def test_tree_path_entry_over_a_tracked_file_fails(self) -> None:
        # Different bytes, so the duplicate-bytes rule alone would not see it.
        self.manifest([self.tree_entry()], name=self.RUN_MANIFEST)
        self.add(f"{self.RUN}/layout.gds", b"some other committed stream\n")
        self.assertTrue(any("never both" in e for e in self.errors()))

    def test_malformed_tree_path_fails(self) -> None:
        self.manifest([self.tree_entry(name="verification/records/layout-check/loose.gds")],
                      name=self.RUN_MANIFEST)
        self.assertTrue(any("must be named" in e for e in self.errors()))

    def block_manifest(self, evidence: dict) -> Path:
        self.add("manifests/block.json", json.dumps({"block": "b", "kind": "digital",
                                                     "evidence": evidence}))
        return self.repo / "manifests/block.json"

    def assert_manifest_rejected(self, rel: str) -> None:
        # A bare entry name has no run-specific naming rule. Its manifest
        # must still be covered by the append-only check before grading.
        self.assertTrue(any(rel in e for e in self.errors()))
        block = self.block_manifest({"3": {"file": entry()["uri"], "content_hash": "sha256:" + SHA}})
        errors, manifests = cam.cited_manifests(self.repo, block)
        self.assertTrue(any(rel in e for e in errors), errors)
        self.assertEqual(manifests, [])

    def test_nested_manifest_cannot_supply_a_citation(self) -> None:
        self.manifest([entry()], name="sub/x.manifest.json")
        self.assert_manifest_rejected("manifests/artifacts/sub/x.manifest.json")

    def test_manifest_cannot_link_to_mutable_bytes(self) -> None:
        self.add("other.json", json.dumps({"schema_version": 1, "entries": [entry()]}))
        rel = "manifests/artifacts/x.manifest.json"
        (self.repo / rel).symlink_to("../../other.json")
        subprocess.run(["git", "add", rel], cwd=self.repo, check=True)
        self.assert_manifest_rejected(rel)

    def test_cited_by_names_nothing_for_tracked_evidence(self) -> None:
        self.manifest([self.tree_entry()], name=self.RUN_MANIFEST)
        self.add("reports/drc.json", "{}")
        block = self.block_manifest({"3": {"file": "reports/drc.json", "content_hash": "sha256:" + SHA}})
        self.assertEqual(cam.cited_manifests(self.repo, block), ([], []))

    def test_item_3_can_report_no_evidence_only_when_uncited(self) -> None:
        report = self.repo / "report.json"
        row = {"tier": "T1", "id": 3, "status": "unmet", "reason": "no_evidence",
               "graded_by_build": True, "citation": None, "detail": None}
        block = self.block_manifest({})
        for change in ({"status": "met"}, {"reason": "check_failed"}, {"graded_by_build": False}):
            with self.subTest(change=change):
                report.write_text(json.dumps({"items": [{**row, **change}]}))
                self.assertTrue(cam.report_errors(self.repo, block, report, None))

        report.write_text(json.dumps({"items": [row]}))
        self.assertEqual(cam.report_errors(self.repo, block, report, None), [])
        self.assertEqual(cam.report_errors(self.repo, block, None, report), [])

        self.add("reports/drc.json", "{}")
        block = self.block_manifest({"3": {"file": "reports/drc.json", "content_hash": "sha256:" + SHA}})
        for saved, offline in ((report, None), (None, report)):
            errors = cam.report_errors(self.repo, block, saved, offline)
            self.assertTrue(any("expected a drc citation" in e for e in errors), errors)

    def test_cited_by_resolves_a_cited_report_and_an_envelope_input(self) -> None:
        gds, drc = self.tree_entry(), self.tree_entry("klt-drc.json", b"{}\n")
        self.manifest([gds, drc], name=self.RUN_MANIFEST)
        other = hashlib.sha256(b"another run\n").hexdigest()
        self.manifest([entry(sha256=other, uri=f"artifact:evidence/owner__repo/{other[:2]}/{other}")],
                      name="unrelated.manifest.json")
        self.add("manifests/evidence/layout-gds.json", json.dumps({
            "kind": "generic", "provenance": {"input": {
                "content_hash": "sha256:" + gds["sha256"],
                "path": {"path": gds["uri"], "scope": "repo"}}}}))
        block = self.block_manifest({
            "2": {"file": "manifests/evidence/layout-gds.json", "content_hash": "sha256:" + gds["sha256"]},
            "3": {"file": drc["uri"], "content_hash": "sha256:" + gds["sha256"]},
            "5": [{"file": "reports/missing.json", "content_hash": "sha256:" + SHA}],
        })
        self.assertEqual(cam.cited_uris(self.repo, block),
                         [drc["uri"], gds["uri"]])
        self.assertEqual(cam.cited_manifests(self.repo, block),
                         ([], [f"manifests/artifacts/{self.RUN_MANIFEST}"]))

    def test_cited_by_reads_an_envelope_of_any_size_or_spelling(self) -> None:
        gds = self.tree_entry()
        self.manifest([gds], name=self.RUN_MANIFEST)
        envelope = json.dumps({"provenance": {"input": {"path": {"path": gds["uri"], "scope": "repo"}}}})
        block = self.block_manifest({"2": {"file": "layout.json", "content_hash": "sha256:" + gds["sha256"]}})
        for text in (envelope, envelope + " " * (1 << 20), envelope.replace("artifact:", "\\u0061rtifact:")):
            with self.subTest(size=len(text)):
                self.add("layout.json", text)
                self.assertEqual(cam.cited_uris(self.repo, block), [gds["uri"]])
        self.add("layout.json", envelope[:-1])  # names a stored input, but cannot be read
        errors, _ = cam.cited_manifests(self.repo, block)
        self.assertTrue(any("not valid JSON" in e for e in errors), errors)

    def test_cited_by_fails_when_the_cited_manifest_holds_a_malformed_entry(self) -> None:
        gds = self.tree_entry()
        self.manifest([gds, self.tree_entry("klt-drc.json", b"{}\n", producer=None)], name=self.RUN_MANIFEST)
        errors, _ = cam.cited_manifests(self.repo, self.block_manifest(
            {"3": {"file": gds["uri"], "content_hash": "sha256:" + SHA}}))
        self.assertTrue(any("producer" in e for e in errors), errors)

    def test_cited_by_fails_on_a_uri_no_manifest_names(self) -> None:
        self.manifest([self.tree_entry()], name=self.RUN_MANIFEST)
        block = self.block_manifest({"3": {"file": "artifact:evidence/owner__repo/ab/" + "ab" * 32,
                                           "content_hash": "sha256:" + SHA}})
        errors, manifests = cam.cited_manifests(self.repo, block)
        self.assertEqual(manifests, [])
        self.assertTrue(any("no tracked manifest" in e for e in errors))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cam.main(["--repo", str(self.repo), "--cited-by", str(block)]), 1)

    def regenerate(self, data: bytes) -> Path:
        out = self.repo / "regenerated.bin"  # untracked scratch output
        out.write_bytes(data)
        return out

    def test_regenerated_bytes_match_the_stored_entry_offline(self) -> None:
        self.manifest([self.tree_entry()], name=self.RUN_MANIFEST)
        ok, message = cam.compare_regenerated(self.repo, f"{self.RUN}/layout.gds", self.regenerate(PAYLOAD))
        self.assertTrue(ok, message)
        self.assertIn("stored entry", message)

    def test_one_byte_change_fails_against_the_stored_entry(self) -> None:
        self.manifest([self.tree_entry()], name=self.RUN_MANIFEST)
        changed = bytes([PAYLOAD[0] ^ 1]) + PAYLOAD[1:]
        ok, message = cam.compare_regenerated(self.repo, f"{self.RUN}/layout.gds", self.regenerate(changed))
        self.assertFalse(ok)
        self.assertIn("differ", message)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cam.main(["--repo", str(self.repo), "--regenerated",
                                       f"{self.RUN}/layout.gds={self.repo / 'regenerated.bin'}"]), 1)

    def commit_layout(self) -> str:
        name = f"{self.RUN}/layout.gds"
        self.add(name, PAYLOAD)
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                        "commit", "-qm", "layout of record"], cwd=self.repo, check=True)
        return name

    def test_regenerated_bytes_match_the_tracked_file(self) -> None:
        name = self.commit_layout()
        ok, message = cam.compare_regenerated(self.repo, name, self.regenerate(PAYLOAD))
        self.assertTrue(ok, message)
        self.assertIn("tracked file", message)

    def test_one_byte_change_fails_against_the_tracked_file(self) -> None:
        name = self.commit_layout()
        changed = PAYLOAD[:-1] + bytes([PAYLOAD[-1] ^ 1])
        ok, _ = cam.compare_regenerated(self.repo, name, self.regenerate(changed))
        self.assertFalse(ok)

    def test_in_place_regeneration_cannot_change_the_reference(self) -> None:
        name = self.commit_layout()
        target = self.repo / name
        changed = PAYLOAD[:-1] + bytes([PAYLOAD[-1] ^ 1])
        target.write_bytes(changed)
        for staged in (False, True):
            if staged:
                subprocess.run(["git", "add", name], cwd=self.repo, check=True)
            for output in (target, self.regenerate(changed)):
                with self.subTest(staged=staged, output=output), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cam.main(["--repo", str(self.repo), "--regenerated",
                                               f"{name}={output}"]), 1)

    def test_an_edited_manifest_cannot_change_the_stored_reference(self) -> None:
        name = f"{self.RUN}/layout.gds"
        rel = f"manifests/artifacts/{self.RUN_MANIFEST}"
        changed = bytes([PAYLOAD[0] ^ 1]) + PAYLOAD[1:]
        digest = hashlib.sha256(changed).hexdigest()
        edited = self.tree_entry(sha256=digest, size=len(changed),
                                 uri=f"artifact:evidence/owner__repo/{digest[:2]}/{digest}")

        def compare(data: bytes) -> int:
            with contextlib.redirect_stdout(io.StringIO()):
                return cam.main(["--repo", str(self.repo), "--regenerated", f"{name}={self.regenerate(data)}"])

        self.manifest([self.tree_entry()], name=self.RUN_MANIFEST)
        self.assertEqual(compare(PAYLOAD), 0)  # a run being prepared
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                        "commit", "-qm", "stored run"], cwd=self.repo, check=True)
        self.assertEqual((compare(PAYLOAD), compare(changed)), (0, 1))
        original = (self.repo / rel).read_text()
        self.manifest([edited], name=self.RUN_MANIFEST)  # staged
        self.assertEqual(compare(changed), 1)
        subprocess.run(["git", "reset", "-q"], cwd=self.repo, check=True)  # working tree only
        self.assertEqual(compare(changed), 1)
        # Nor can another manifest take the run's place.
        subprocess.run(["git", "rm", "-qf", rel], cwd=self.repo, check=True)
        self.manifest([edited], name="other.manifest.json")
        self.assertEqual(compare(changed), 1)
        subprocess.run(["git", "rm", "-qf", "manifests/artifacts/other.manifest.json"], cwd=self.repo, check=True)
        self.add(rel, original)
        self.assertEqual(compare(PAYLOAD), 0)

    def test_regenerated_bytes_with_nothing_of_record_fail(self) -> None:
        ok, message = cam.compare_regenerated(self.repo, f"{self.RUN}/layout.gds", self.regenerate(PAYLOAD))
        self.assertFalse(ok)
        self.assertIn("nothing to compare", message)

    def test_main_exit_codes(self) -> None:
        self.manifest([entry()])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cam.main(["--repo", str(self.repo)]), 0)
            self.manifest([entry(uri="s3://b/" + SHA)], name="bad.manifest.json")
            self.assertEqual(cam.main(["--repo", str(self.repo)]), 1)


if __name__ == "__main__":
    unittest.main()
