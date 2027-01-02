#!/usr/bin/env python3
"""Self-test for verification/artifact_store.py (issue #1140).

Covers the three things a store-held layout run depends on, each against a
scripted `klt` standing in for the broker-backed client:

  * the writer names each object by its intended tree path, gives it a media
    type and keeps the manifest only after a live custody check;
  * custody needs `ok` for each exact entry and digest from the broker-backed
    verify -- a missing, mismatched or unavailable object fails even when the
    other entry is fine, and a local verify, a truncated report or an unset
    broker establishes nothing;
  * a check that needs stored bytes gets them through `klt artifact get` and
    stops on a fetch or hash failure; a tracked file is read as it is.

The fixture klt keeps objects as files named by sha256 in a directory, so a
test removes or corrupts one to make the store lose or damage it. Nothing
here contacts a real broker. Standard library and `git` only.

Run: python3 verification/test_artifact_store.py
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent

FAKE_KLT = r'''#!/usr/bin/env python3
import hashlib, json, os, sys
from pathlib import Path

args = sys.argv[1:]
store = Path(os.environ["FAKE_STORE"])
mode = os.environ.get("FAKE_MODE", "")
with open(os.environ["FAKE_KLT_LOG"], "a") as f:
    f.write(json.dumps(args) + "\n")
if args[:3] == ["artifact", "put", "--help"]:
    raise SystemExit(0)
if args[:1] != ["artifact"]:
    raise SystemExit(2)
if not os.environ.get("KLT_ARTIFACT_BROKER"):
    sys.stderr.write("klt artifact: no broker configured\n")
    raise SystemExit(1)


def opt(flag):
    return args[args.index(flag) + 1] if flag in args else None


def sha(data):
    return hashlib.sha256(data).hexdigest()


if args[1] == "put":
    manifest = Path(opt("--manifest"))
    flagged = {opt(f) for f in ("--manifest", "--format", "--name", "--media-type")}
    files = [a for a in args[2:] if not a.startswith("--") and a not in flagged]
    doc = json.loads(manifest.read_text()) if manifest.exists() else {"schema_version": 1, "entries": []}
    for file in files:
        data = Path(file).read_bytes()
        digest = sha(data)
        (store / digest).write_bytes(data)
        entry = {"sha256": digest, "size": len(data), "kind": "evidence",
                 "producer": {"tool": "klt", "version": "fixture", "loom.repo": "owner/repo", "commit": None},
                 "uri": "artifact:evidence/owner__repo/%s/%s" % (digest[:2], digest),
                 "name": opt("--name") or file}
        if opt("--media-type"):
            entry["media_type"] = opt("--media-type")
        doc["entries"].append(entry)
    manifest.write_text(json.dumps(doc, indent=2) + "\n")
    raise SystemExit(0)

if args[1] == "verify":
    if mode == "refuse":
        sys.stderr.write("klt artifact verify: broker_refused: 503 fleet_unavailable\n")
        raise SystemExit(1)
    entries = json.loads(Path(args[2]).read_text())["entries"]
    out = []
    for e in entries:
        obj = store / e["sha256"]
        if not obj.exists():
            status = "missing"
        elif len(obj.read_bytes()) != e["size"]:
            status = "size_mismatch"
        elif sha(obj.read_bytes()) != e["sha256"]:
            status = "hash_mismatch"
        else:
            status = "ok"
        out.append({"sha256": e["sha256"], "name": e.get("name"), "size": e["size"], "status": status})
    if mode == "drop-last":
        out = out[:-1]
    failed = sum(1 for r in out if r["status"] != "ok")
    report = {"schema_version": 1, "manifest": args[2], "status": "failed" if failed else "ok",
              "entry_count": len(out), "failed_count": failed, "entries": out}
    if mode == "local" or "--local" in args:
        report["mode"] = "local"
    print(json.dumps(report))
    raise SystemExit(3 if failed else 0)

if args[1] == "get":
    manifest, _, selector = args[2].partition("#")
    entry = next(e for e in json.loads(Path(manifest).read_text())["entries"] if e.get("name") == selector)
    obj = store / entry["sha256"]
    if not obj.exists():
        sys.stderr.write("klt artifact get: not_found\n")
        raise SystemExit(1)
    data = obj.read_bytes()
    if mode != "unchecked-get" and sha(data) != entry["sha256"]:
        sys.stderr.write("klt artifact get: hash_mismatch\n")
        raise SystemExit(1)
    out = Path(opt("-o"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    raise SystemExit(0)
raise SystemExit(2)
'''

RUN_ID = "20270102-000000-abc1234"
EXPERIMENT = "layout-check"
GDS = b"\x00\x06\x00\x02routed layout stream\n"
DRC = b'{"status": "violations", "total": 2}\n'
RUN_DIR = f"verification/records/{EXPERIMENT}/artifacts/{RUN_ID}"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class StoreFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="artifact-store-selftest-")
        tmp = Path(self._tmp.name).resolve()
        self.repo = tmp / "repo"
        (self.repo / "verification").mkdir(parents=True)
        for name in ("artifact_store.py", "_repo_utils.py", "artifact_manifest.py"):
            shutil.copyfile(SCRIPT_DIR / name, self.repo / "verification" / name)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        self.objects = tmp / "objects"
        self.objects.mkdir()
        self.log = tmp / "klt-calls.jsonl"
        self.log.touch()
        klt = tmp / "klt-fixture"
        klt.write_text(FAKE_KLT, encoding="utf-8")
        klt.chmod(0o755)
        self.klt = [str(klt)]
        self._env = dict(os.environ)
        os.environ.update(KLT_ARTIFACT_BROKER="http://broker.invalid", FAKE_STORE=str(self.objects),
                          FAKE_KLT_LOG=str(self.log))
        os.environ.pop("FAKE_MODE", None)
        # The module resolves its repo root from its own path: load the copy.
        sys.modules.pop("_repo_utils", None)
        sys.path.insert(0, str(self.repo / "verification"))
        spec = importlib.util.spec_from_file_location(
            "artifact_store_under_test", self.repo / "verification" / "artifact_store.py")
        self.store = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.store)
        self.staged = tmp / "staged"
        self.staged.mkdir()
        (self.staged / "layout.gds").write_bytes(GDS)
        (self.staged / "klt-drc.json").write_bytes(DRC)

    def tearDown(self) -> None:
        sys.path.remove(str(self.repo / "verification"))
        sys.modules.pop("_repo_utils", None)
        os.environ.clear()
        os.environ.update(self._env)
        self._tmp.cleanup()

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                       cwd=self.repo, check=True, capture_output=True)

    def calls(self) -> list[list[str]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def verbs(self) -> list[str]:
        return [c[1] for c in self.calls() if c[:1] == ["artifact"] and "--help" not in c]

    def put_run(self) -> Path:
        manifest, _ = self.store.store(
            EXPERIMENT, RUN_ID, [self.staged / "layout.gds", self.staged / "klt-drc.json"],
            self.klt, tree_paths=True)
        return manifest

    def assert_no_custody(self, fragment: str, manifest: Path, **kwargs) -> str:
        with self.assertRaises(self.store.ArtifactStoreError) as caught:
            self.store.verify_custody(manifest, self.klt, **kwargs)
        self.assertIn(fragment, str(caught.exception))
        return str(caught.exception)


class WriterTests(StoreFixture):
    def test_tree_path_run_is_named_typed_and_verified_before_it_is_kept(self) -> None:
        manifest = self.put_run()
        self.assertEqual(manifest, self.repo / "manifests" / "artifacts" / f"{EXPERIMENT}-{RUN_ID}.manifest.json")
        entries = {e["name"]: e for e in json.loads(manifest.read_text())["entries"]}
        self.assertEqual(sorted(entries), [f"{RUN_DIR}/klt-drc.json", f"{RUN_DIR}/layout.gds"])
        gds, drc = entries[f"{RUN_DIR}/layout.gds"], entries[f"{RUN_DIR}/klt-drc.json"]
        self.assertEqual((gds["sha256"], gds["size"], gds["media_type"], gds["kind"]),
                         (sha(GDS), len(GDS), "application/octet-stream", "evidence"))
        self.assertEqual((drc["sha256"], drc["media_type"]), (sha(DRC), "application/json"))
        self.assertTrue(gds["uri"].startswith("artifact:") and gds["uri"].endswith("/" + sha(GDS)))
        # Custody was checked live, after the last put and not in local mode.
        self.assertEqual(self.verbs(), ["put", "put", "verify"])
        self.assertNotIn("--local", self.calls()[-1])

    def test_a_run_the_store_does_not_hold_leaves_no_manifest(self) -> None:
        real_verify = self.store.verify_custody

        def lose_then_verify(manifest, klt=None, expect=None):
            (self.objects / sha(DRC)).unlink()  # the store loses one object after the put
            return real_verify(manifest, klt, expect)

        self.store.verify_custody = lose_then_verify
        with self.assertRaises(self.store.ArtifactStoreError) as caught:
            self.put_run()
        self.assertIn("klt-drc.json", str(caught.exception))
        self.assertIn("missing", str(caught.exception))
        self.assertFalse((self.repo / "manifests" / "artifacts" / f"{EXPERIMENT}-{RUN_ID}.manifest.json").exists())

    def assert_nothing_published(self) -> None:
        self.assertEqual(list((self.repo / "manifests").rglob("*.json")), [])
        self.assertEqual(list(self.store.SCRATCH.glob("*")) if self.store.SCRATCH.exists() else [], [])

    def test_a_source_that_cannot_be_read_publishes_nothing_and_can_be_retried(self) -> None:
        real_hash = self.store.sha256_file

        def unreadable(path):
            raise OSError("source went away")

        self.store.sha256_file = unreadable
        with self.assertRaises(self.store.ArtifactStoreError) as caught:
            self.put_run()
        self.assertIn("source went away", str(caught.exception))
        self.assert_nothing_published()
        self.store.sha256_file = real_hash
        self.assertTrue(self.put_run().is_file())

    def test_an_interrupted_run_never_shows_an_unverified_manifest(self) -> None:
        real_put, real_verify = self.store._put, self.store.verify_custody
        final = self.store.manifest_path(EXPERIMENT, RUN_ID)

        def observed_put(cmd, manifest):
            real_put(cmd, manifest)
            self.assertFalse(final.exists())  # at no point before custody

        def interrupted(*args, **kwargs):
            self.assertFalse(final.exists())
            raise KeyboardInterrupt

        self.store._put, self.store.verify_custody = observed_put, interrupted
        with self.assertRaises(KeyboardInterrupt):
            self.put_run()
        self.assert_nothing_published()
        self.store.verify_custody = real_verify
        self.assertEqual(self.put_run(), final)  # a retry is not blocked

    def test_a_source_changed_during_the_put_is_not_accepted(self) -> None:
        real_put = self.store._put

        def change_then_put(cmd, manifest):
            (self.staged / "klt-drc.json").write_bytes(DRC + b" ")
            real_put(cmd, manifest)

        self.store._put = change_then_put
        with self.assertRaises(self.store.ArtifactStoreError) as caught:
            self.put_run()
        self.assertIn("is not an entry of the manifest", str(caught.exception))
        self.assert_nothing_published()

    def test_a_manifest_published_meanwhile_is_not_overwritten(self) -> None:
        final = self.store.manifest_path(EXPERIMENT, RUN_ID)
        real_verify = self.store.verify_custody

        def other_run_wins(*args, **kwargs):
            real_verify(*args, **kwargs)
            final.parent.mkdir(parents=True, exist_ok=True)
            final.write_text("the other run's manifest")

        self.store.verify_custody = other_run_wins
        with self.assertRaises(self.store.ArtifactStoreError) as caught:
            self.put_run()
        self.assertIn("refusing to overwrite", str(caught.exception))
        self.assertEqual(final.read_text(), "the other run's manifest")

    def test_two_files_with_one_name_are_refused_before_anything_is_sent(self) -> None:
        other = self.staged / "again"
        other.mkdir()
        (other / "layout.gds").write_bytes(b"another stream\n")
        with self.assertRaises(self.store.ArtifactStoreError):
            self.store.store(EXPERIMENT, RUN_ID, [self.staged / "layout.gds", other / "layout.gds"],
                             self.klt, tree_paths=True)
        self.assertEqual(self.verbs(), [])

    def test_the_staging_form_is_unchanged(self) -> None:
        manifest, entries = self.store.store(EXPERIMENT, RUN_ID, [self.staged / "klt-drc.json"], self.klt)
        self.assertEqual(self.verbs(), ["put"])  # one put, as before; no tree path, no verify
        self.assertEqual(entries[0]["name"], str(self.staged / "klt-drc.json"))
        self.assertTrue(manifest.is_file())

    def test_no_broker_stores_nothing(self) -> None:
        del os.environ["KLT_ARTIFACT_BROKER"]
        with self.assertRaises(self.store.ArtifactStoreError):
            self.put_run()
        self.assertEqual(self.verbs(), [])


class CustodyTests(StoreFixture):
    def test_every_entry_ok_establishes_custody(self) -> None:
        manifest = self.put_run()
        report = self.store.verify_custody(manifest, self.klt, expect={
            f"{RUN_DIR}/layout.gds": "sha256:" + sha(GDS), f"{RUN_DIR}/klt-drc.json": sha(DRC)})
        self.assertEqual(sorted(r["status"] for r in report), ["ok", "ok"])
        self.assertEqual(self.store.main(["--klt", self.klt[0], "--verify-custody", str(manifest)]), 0)

    def test_a_missing_object_fails_even_though_the_other_entry_is_valid(self) -> None:
        manifest = self.put_run()
        (self.objects / sha(DRC)).unlink()
        message = self.assert_no_custody("klt-drc.json", manifest)
        self.assertIn("missing", message)
        self.assertNotIn("layout.gds", message)  # the valid entry is not blamed
        self.assertEqual(self.store.main(["--klt", self.klt[0], "--verify-custody", str(manifest)]), 1)

    def test_a_one_byte_change_in_the_store_fails(self) -> None:
        manifest = self.put_run()
        (self.objects / sha(GDS)).write_bytes(bytes([GDS[0] ^ 1]) + GDS[1:])
        self.assertIn("hash_mismatch", self.assert_no_custody("layout.gds", manifest))

    def test_an_unreachable_store_fails(self) -> None:
        manifest = self.put_run()
        os.environ["FAKE_MODE"] = "refuse"
        self.assert_no_custody("no per-entry report", manifest)

    def test_no_broker_fails_without_asking_klt(self) -> None:
        manifest = self.put_run()
        before = len(self.calls())
        del os.environ["KLT_ARTIFACT_BROKER"]
        self.assert_no_custody("KLT_ARTIFACT_BROKER is unset", manifest)
        self.assertEqual(len(self.calls()), before)

    def test_a_local_verify_is_not_custody(self) -> None:
        manifest = self.put_run()
        os.environ["FAKE_MODE"] = "local"
        self.assert_no_custody("local mode", manifest)

    def test_an_entry_the_verify_did_not_report_fails(self) -> None:
        manifest = self.put_run()
        os.environ["FAKE_MODE"] = "drop-last"  # status ok, but over one entry only
        self.assert_no_custody("not reported by the verify", manifest)

    def test_a_digest_the_manifest_does_not_hold_fails(self) -> None:
        manifest = self.put_run()
        wrong = sha(bytes([GDS[0] ^ 1]) + GDS[1:])
        self.assert_no_custody("is not an entry of the manifest", manifest,
                               expect={f"{RUN_DIR}/layout.gds": "sha256:" + wrong})

    def test_an_entry_dropped_from_a_committed_manifest_is_not_overlooked(self) -> None:
        manifest = self.put_run()
        self.git("add", str(manifest))
        self.git("commit", "-qm", "record the stored run")
        original = manifest.read_text()
        cli = ["--klt", self.klt[0], "--verify-custody"]
        (self.objects / sha(DRC)).write_bytes(b"corrupt")
        doc = json.loads(original)
        doc["entries"] = doc["entries"][:1]  # leaves the layout, which is fine
        manifest.write_text(json.dumps(doc, indent=2) + "\n")
        self.assert_no_custody("differs from the committed manifest", manifest)
        dotted = f"{manifest.parent}/../artifacts/{manifest.name}"
        self.assertEqual(self.store.main([*cli, dotted]), 1)
        link = Path(self._tmp.name) / "elsewhere.json"
        link.symlink_to(manifest)
        self.assertEqual(self.store.main([*cli, str(link)]), 1)
        self.git("add", str(manifest))
        manifest.write_text(original)
        self.assert_no_custody("staged changes", manifest)
        self.git("reset", "-q", "--hard")
        self.assert_no_custody("klt-drc.json", manifest)  # the store is still corrupt
        (self.objects / sha(DRC)).write_bytes(DRC)
        self.assertEqual(self.store.main([*cli, str(manifest)]), 0)


class RestoreTests(StoreFixture):
    def test_assurance_ignores_a_legacy_manifest_without_the_requested_report(self) -> None:
        # Like the live bare-macro comparison, this run stored other DRC
        # outputs using staging paths. Only the later run has klt-drc.json.
        experiment = "librelane-gds-signoff-check"
        legacy = "20261029-041827-063c7fd"
        other = self.staged / "klt-drc-block.json"
        other.write_bytes(b'{"status": "violations", "total": 4484}\n')
        self.store.store(experiment, legacy, [other], self.klt)
        base = self.repo / "verification/records" / experiment
        (base / "records").mkdir(parents=True)
        for rid in (legacy, RUN_ID):
            (base / "records" / f"{rid}.md").write_text('<!-- record-meta {"supersedes": null} -->')
        report = base / "artifacts" / RUN_ID / "klt-drc.json"
        report.parent.mkdir(parents=True)
        report.write_bytes(DRC)
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-qm", "two live runs"], cwd=self.repo, check=True)

        launcher = self.repo / "scripts/run_verified_assurance.py"
        launcher.parent.mkdir()
        shutil.copyfile(SCRIPT_DIR.parent / "scripts" / launcher.name, launcher)
        launcher.with_name("run_silicon_assurance.py").write_text("def main(): return 0\n")

        def audit(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, str(launcher), *args], cwd=self.repo,
                                  text=True, capture_output=True)

        result = audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.strip(), f"verified {report}")
        self.assertEqual(audit("--klt-drc=other.json").returncode, 2)
        untracked, _ = self.store.store(experiment, RUN_ID, [other], self.klt)
        self.assertEqual(audit().returncode, 1)
        untracked.unlink()
        report.unlink()
        self.assertEqual(audit().returncode, 1)

    def test_a_stored_object_is_fetched_and_verified(self) -> None:
        self.put_run()
        path = self.store.restore(f"{RUN_DIR}/layout.gds", self.klt)
        self.assertEqual(path, self.repo / RUN_DIR / "layout.gds")
        self.assertEqual(path.read_bytes(), GDS)
        self.assertEqual(self.verbs()[-1], "get")
        # A second call finds the verified file and does not fetch again.
        self.store.restore(f"{RUN_DIR}/layout.gds", self.klt)
        self.assertEqual(self.verbs().count("get"), 1)

    def test_restore_elsewhere_keeps_the_tree_clean(self) -> None:
        self.put_run()
        scratch = Path(self._tmp.name) / "scratch"
        path = self.store.restore(f"{RUN_DIR}/klt-drc.json", self.klt, scratch)
        self.assertEqual(path.read_bytes(), DRC)
        self.assertFalse((self.repo / RUN_DIR).exists())

    def test_a_fetch_failure_stops(self) -> None:
        self.put_run()
        (self.objects / sha(DRC)).unlink()
        with self.assertRaises(self.store.ArtifactStoreError) as caught:
            self.store.restore(f"{RUN_DIR}/klt-drc.json", self.klt)
        self.assertIn("klt artifact get` failed", str(caught.exception))
        self.assertFalse((self.repo / RUN_DIR / "klt-drc.json").exists())
        self.assertEqual(self.store.main(["--klt", self.klt[0], "--restore", f"{RUN_DIR}/klt-drc.json"]), 1)

    def test_a_hash_failure_stops_and_leaves_no_file(self) -> None:
        self.put_run()
        (self.objects / sha(DRC)).write_bytes(DRC[:-2] + b"X\n")
        with self.assertRaises(self.store.ArtifactStoreError):
            self.store.restore(f"{RUN_DIR}/klt-drc.json", self.klt)
        os.environ["FAKE_MODE"] = "unchecked-get"  # a client that wrote unverified bytes
        with self.assertRaises(self.store.ArtifactStoreError) as caught:
            self.store.restore(f"{RUN_DIR}/klt-drc.json", self.klt)
        self.assertIn("not the stored object", str(caught.exception))
        self.assertFalse((self.repo / RUN_DIR / "klt-drc.json").exists())

    def test_no_broker_cannot_read_a_stored_object(self) -> None:
        self.put_run()
        del os.environ["KLT_ARTIFACT_BROKER"]
        with self.assertRaises(self.store.ArtifactStoreError) as caught:
            self.store.restore(f"{RUN_DIR}/layout.gds", self.klt)
        self.assertIn("KLT_ARTIFACT_BROKER is unset", str(caught.exception))

    def test_a_foreign_file_at_the_tree_path_is_not_overwritten(self) -> None:
        self.put_run()
        target = self.repo / RUN_DIR / "layout.gds"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"some other stream\n")
        with self.assertRaises(self.store.ArtifactStoreError):
            self.store.restore(f"{RUN_DIR}/layout.gds", self.klt)
        self.assertEqual(target.read_bytes(), b"some other stream\n")

    def test_a_tracked_file_is_read_as_it_is(self) -> None:
        tracked = self.repo / "verification/records/layout-check/artifacts/20270101-000000-abc1234/layout.gds"
        tracked.parent.mkdir(parents=True)
        tracked.write_bytes(GDS)
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)
        path = self.store.restore(tracked.relative_to(self.repo).as_posix(), self.klt)
        self.assertEqual(path, tracked)
        self.assertEqual(self.verbs(), [])  # the committed mode never asks the store

    def restore_codes(self) -> list[int]:
        """Exit codes of the CLI for DRC, extraction and a direct restore."""
        codes = []
        for verb in ("drc", "extract"):
            request = self.write_request({"schema": f"klt.{verb}.request/1", "file": f"../{RUN_DIR}/layout.gds"})
            codes.append(self.store.main(["--klt", self.klt[0], "--restore-request", str(request)]))
        codes.append(self.store.main(["--klt", self.klt[0], "--restore", f"{RUN_DIR}/layout.gds"]))
        return codes

    def test_staging_a_changed_restored_layout_does_not_make_it_evidence(self) -> None:
        manifest = self.put_run()
        for committed in (False, True):  # a run being prepared, then a recorded one
            with self.subTest(committed=committed):
                if committed:
                    self.git("add", str(manifest))
                    self.git("commit", "-qm", "record the stored run")
                self.assertEqual(self.restore_codes(), [0, 0, 0])
                layout = self.repo / RUN_DIR / "layout.gds"
                layout.write_bytes(bytes([GDS[0] ^ 1]) + GDS[1:])
                self.assertEqual(self.restore_codes(), [1, 1, 1])
                self.git("add", str(layout))
                self.assertEqual(self.restore_codes(), [1, 1, 1])
                self.git("rm", "-q", "--cached", str(layout))
                layout.unlink()

    def test_every_spelling_of_a_staged_layout_is_the_same_artifact(self) -> None:
        self.put_run()
        name = f"{RUN_DIR}/layout.gds"
        spellings = [name, f"./{name}", str(self.repo / name), f"/{self.repo / name}",
                     name.replace("/artifacts/", "//artifacts/./"), f"verification/../{name}"]
        alias = Path(self._tmp.name) / "alias"
        alias.symlink_to(self.repo)
        spellings.append(str(alias / name))

        def codes() -> list[int]:
            return [self.store.main(["--klt", self.klt[0], "--restore", s]) for s in spellings]

        self.assertEqual(codes(), [0] * len(spellings))
        layout = self.repo / name
        layout.write_bytes(bytes([GDS[0] ^ 1]) + GDS[1:])
        self.git("add", str(layout))
        self.assertEqual(codes(), [1] * len(spellings))
        for outside in ("../layout.gds", "/etc/hostname"):
            with self.assertRaises(self.store.ArtifactStoreError):
                self.store.restore(outside, self.klt)

    def test_a_dotdot_through_a_symlink_is_refused(self) -> None:
        self.put_run()
        other = Path(self._tmp.name) / "other" / "sub"
        other.mkdir(parents=True)
        (self.repo / "jump").symlink_to(other)  # jump/.. is not the repo root
        with self.assertRaises(self.store.ArtifactStoreError):
            self.store.restore(f"jump/../{RUN_DIR}/layout.gds", self.klt)

    def test_a_request_path_is_expanded_as_klt_expands_it(self) -> None:
        self.put_run()
        layout = self.repo / RUN_DIR / "layout.gds"
        layout.parent.mkdir(parents=True)
        os.environ.update(LAYOUT_RUN=str(layout.parent), HOME=str(self.repo), RUN_ID=RUN_ID)
        spellings = [f"../{RUN_DIR}/layout.gds", "$LAYOUT_RUN/layout.gds", "${LAYOUT_RUN}/layout.gds",
                     f"~/{RUN_DIR}/layout.gds", f"../{RUN_DIR.replace(RUN_ID, '$RUN_ID')}/layout.gds"]
        for data, code in ((b"the previous layout\n", 1), (GDS, 0)):
            layout.write_bytes(data)
            for spelled in spellings:
                for doc in ({"file": spelled}, {"schema": "klt.lvs.request/1", "layout": {"file": spelled}}):
                    with self.subTest(code=code, doc=doc):
                        request = self.write_request(doc)
                        self.assertEqual(self.store.request_inputs(request), [f"{RUN_DIR}/layout.gds"])
                        self.assertEqual(
                            self.store.main(["--klt", self.klt[0], "--restore-request", str(request)]), code)

    def test_an_unset_variable_in_a_layout_path_stops(self) -> None:
        os.environ.pop("LAYOUT_RUN", None)
        for spelled in ("$LAYOUT_RUN/layout.gds", "${LAYOUT_RUN}/layout.gds"):
            for doc in ({"file": spelled}, {"layout": {"netlist": spelled}}, {"reference": {"netlist": spelled}}):
                with self.subTest(doc=doc), self.assertRaises(self.store.ArtifactStoreError) as caught:
                    self.store.restore_request(self.write_request(doc), self.klt)
                self.assertIn("unset $LAYOUT_RUN", str(caught.exception))
        # Generated net names are not variables, and a PDK path is klt's to refuse.
        os.environ.pop("PDK_ROOT", None)
        request = self.write_request({"same_nets": [["$12", "vss"]], "abstract_cell_lef": ["$PDK_ROOT/a.lef"]})
        self.assertEqual(self.store.restore_request(request, self.klt), [])

    def block(self, pin: str = "sha256:" + sha(GDS), **over) -> list[str]:
        """`--restore-exceptions` over a block manifest with one exception."""
        exception = {"cell": "ram", "layout": f"{RUN_DIR}/layout.gds", "bare_cell_layout": "pdk/ram.gds", **over}
        block = self.repo / "block.json"
        block.write_text(json.dumps({"evidence": {"3": {
            "file": "artifact:x", "content_hash": pin,
            "foundry_cell_exceptions": [{k: v for k, v in exception.items() if v is not None}]}}}))
        return ["--klt", self.klt[0], "--restore-exceptions", str(block)]

    def test_an_exception_layout_is_the_pinned_stream_before_klt_reads_it(self) -> None:
        self.put_run()
        layout = self.repo / RUN_DIR / "layout.gds"
        self.assertEqual(self.store.main(self.block()), 0)  # absent: fetched
        self.assertEqual(layout.read_bytes(), GDS)
        layout.write_bytes(bytes([GDS[0] ^ 1]) + GDS[1:])
        self.assertEqual(self.store.main(self.block()), 1)  # mismatched: refused
        self.assertEqual(self.store.main(self.block(layout=f"./{RUN_DIR}/layout.gds")), 1)
        layout.unlink()
        self.assertEqual(self.store.main(self.block(pin="sha256:" + sha(DRC))), 1)
        self.assertEqual(self.store.main(self.block(layout=f"{RUN_DIR}/klt-drc.json")), 1)
        self.assertEqual(self.store.main(self.block(layout=None)), 1)
        bare = self.repo / RUN_DIR / "klt-drc.json"
        bare.unlink()
        self.assertEqual(self.store.main(self.block(bare_cell_report=f"{RUN_DIR}/klt-drc.json")), 0)
        self.assertEqual(bare.read_bytes(), DRC)  # a stored bare-cell report comes too

    def test_a_committed_manifest_cannot_be_edited_to_match_other_bytes(self) -> None:
        manifest = self.put_run()
        self.git("add", str(manifest))
        self.git("commit", "-qm", "record the stored run")
        original = manifest.read_text()
        layout = self.repo / RUN_DIR / "layout.gds"
        layout.parent.mkdir(parents=True)
        changed = bytes([GDS[0] ^ 1]) + GDS[1:]
        layout.write_bytes(changed)
        manifest.write_text(original.replace(sha(GDS), sha(changed)))
        self.assertEqual(self.restore_codes(), [1, 1, 1])  # working tree
        self.git("add", str(manifest))
        self.assertEqual(self.restore_codes(), [1, 1, 1])  # working tree and index
        layout.write_bytes(GDS)
        manifest.write_text(original)
        self.assertEqual(self.restore_codes(), [1, 1, 1])  # index only
        self.git("rm", "-qf", "--cached", str(manifest))
        manifest.unlink()
        self.git("add", str(layout))
        self.assertEqual(self.restore_codes(), [1, 1, 1])  # removed, with the layout staged instead
        self.git("reset", "-q", "--hard")
        self.assertEqual(self.restore_codes(), [0, 0, 0])

    def test_a_staged_file_cannot_join_a_recorded_run(self) -> None:
        manifest, _ = self.store.store(EXPERIMENT, RUN_ID, [self.staged / "klt-drc.json"],
                                       self.klt, tree_paths=True)
        layout = self.repo / RUN_DIR / "layout.gds"
        layout.parent.mkdir(parents=True)
        layout.write_bytes(b"unrelated layout")
        self.git("add", str(layout))
        self.assertEqual(self.restore_codes(), [0, 0, 0])  # a new run that commits its layout
        self.git("rm", "-q", "--cached", str(layout))
        self.git("add", str(manifest))
        self.git("commit", "-qm", "record the run without a layout")
        self.git("add", str(layout))
        self.assertEqual(self.restore_codes(), [1, 1, 1])

    def test_a_path_neither_tracked_nor_stored_stops(self) -> None:
        with self.assertRaises(self.store.ArtifactStoreError):
            self.store.restore(f"{RUN_DIR}/layout.gds", self.klt)

    def write_request(self, doc: dict) -> Path:
        request = self.repo / "flow" / "request.json"
        request.parent.mkdir(exist_ok=True)
        request.write_text(json.dumps(doc), encoding="utf-8")
        return request

    def test_a_request_gets_its_stored_layout_and_leaves_its_output_alone(self) -> None:
        self.put_run()
        request = self.write_request({
            "schema": "klt.extract.request/1", "deck": "sg13cmos5l",
            "file": f"../{RUN_DIR}/layout.gds",
            "output": f"../{RUN_DIR}/layout-gate-level.spice",
            "abstract_cell_lef": ["$PDK_ROOT/lef/cells.lef"]})
        self.assertEqual(self.store.request_inputs(request), [f"{RUN_DIR}/layout.gds"])
        self.assertEqual(self.store.main(["--klt", self.klt[0], "--restore-request", str(request)]), 0)
        self.assertEqual((self.repo / RUN_DIR / "layout.gds").read_bytes(), GDS)
        self.assertFalse((self.repo / RUN_DIR / "layout-gate-level.spice").exists())

    def test_a_local_gds_cannot_replace_a_missing_manifest_entry(self) -> None:
        self.store.store(EXPERIMENT, RUN_ID, [self.staged / "klt-drc.json"],
                         self.klt, tree_paths=True)
        layout = self.repo / RUN_DIR / "layout.gds"
        layout.parent.mkdir(parents=True)
        layout.write_bytes(b"unrelated layout")
        for verb in ("drc", "extract"):
            with self.subTest(verb=verb):
                request = self.write_request({"schema": f"klt.{verb}.request/1",
                                              "file": f"../{RUN_DIR}/layout.gds"})
                with self.assertRaises(self.store.ArtifactStoreError):
                    self.store.restore_request(request, self.klt)
        self.assertNotIn("get", self.verbs())

    def test_an_unverified_lvs_reference_is_not_the_extracted_layout(self) -> None:
        run = self.repo / RUN_DIR
        run.mkdir(parents=True)
        (run / "reference.spice").write_text("* unverified reference\n")
        request = self.write_request({"schema": "klt.lvs.request/1",
                                      "reference": {"netlist": f"../{RUN_DIR}/reference.spice"}})
        with self.assertRaises(self.store.ArtifactStoreError):
            self.store.restore_request(request, self.klt)

    def test_a_symlink_at_a_tree_path_is_refused_not_followed(self) -> None:
        self.put_run()
        previous = self.repo / "previous.gds"
        previous.write_bytes(b"the previous layout\n")
        request = self.write_request({"file": f"../{RUN_DIR}/layout.gds"})
        layout = self.repo / RUN_DIR / "layout.gds"
        layout.parent.mkdir(parents=True)
        right = self.repo / "right.gds"
        right.write_bytes(GDS)  # even a link to the right bytes can be repointed
        for target in (previous, right, self.repo / "dangling.gds"):
            with self.subTest(target=target.name):
                layout.unlink(missing_ok=True)
                layout.symlink_to(target)
                self.assertEqual(self.store.request_inputs(request)[0], f"{RUN_DIR}/layout.gds")
                self.assertEqual(self.store.main(["--klt", self.klt[0], "--restore-request", str(request)]), 1)
                self.assertEqual(self.store.main(
                    ["--klt", self.klt[0], "--restore", f"{RUN_DIR}/layout.gds"]), 1)
                self.assertTrue(layout.is_symlink())
        self.assertNotIn("get", self.verbs())

    def test_a_symlinked_run_directory_is_refused(self) -> None:
        self.put_run()
        elsewhere = self.repo / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "layout.gds").write_bytes(b"the previous layout\n")
        run = self.repo / RUN_DIR
        run.parent.mkdir(parents=True)
        run.symlink_to(elsewhere)
        request = self.write_request({"file": f"../{RUN_DIR}/layout.gds"})
        self.assertEqual(self.store.main(["--klt", self.klt[0], "--restore-request", str(request)]), 1)

    def test_an_unstored_local_input_may_not_be_a_symlink(self) -> None:
        run = self.repo / RUN_DIR
        run.mkdir(parents=True)
        (self.repo / "other.spice").write_text("* some other netlist\n")
        (run / "layout.spice").symlink_to(self.repo / "other.spice")
        request = self.write_request({"schema": "klt.lvs.request/1",
                                      "layout": {"netlist": f"../{RUN_DIR}/layout.spice"}})
        with self.assertRaises(self.store.ArtifactStoreError) as caught:
            self.store.restore_request(request, self.klt)
        self.assertIn("is a symlink", str(caught.exception))

    def test_a_request_over_tracked_and_local_inputs_asks_the_store_nothing(self) -> None:
        run = self.repo / "verification/records/layout-check/artifacts/20270101-000000-abc1234"
        run.mkdir(parents=True)
        (run / "reference.v").write_text("module top; endmodule\n")
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)
        (run / "layout-gate-level.spice").write_text("* extracted by the step before\n")
        rel = run.relative_to(self.repo).as_posix()
        request = self.write_request({"schema": "klt.lvs.request/1",
                                      "layout": {"netlist": f"../{rel}/layout-gate-level.spice"},
                                      "reference": {"netlist": f"../{rel}/reference.v"}})
        self.assertEqual(len(self.store.restore_request(request, self.klt)), 2)
        self.assertEqual(self.verbs(), [])

    def test_a_request_whose_stored_input_cannot_be_fetched_stops(self) -> None:
        self.put_run()
        (self.objects / sha(GDS)).unlink()
        request = self.write_request({"file": f"../{RUN_DIR}/layout.gds"})
        with self.assertRaises(self.store.ArtifactStoreError):
            self.store.restore_request(request, self.klt)
        missing = self.write_request({"file": f"../{RUN_DIR}/never-made.gds"})
        with self.assertRaises(self.store.ArtifactStoreError) as caught:
            self.store.restore_request(missing, self.klt)
        self.assertIn(f"has 0 entries named {RUN_DIR}/never-made.gds", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
