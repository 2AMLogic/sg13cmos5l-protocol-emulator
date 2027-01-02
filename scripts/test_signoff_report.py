#!/usr/bin/env python3
"""Self-test for scripts/signoff-report.sh --check-latest's reporting of the
optional doc_drift / doc_drift_fields check-envelope keys (issue #502), its
reuse of the check envelope's `fresh` report as the render -- one grading
pass (issue #779) -- and --diff-vs baseline selection and output protection
(issue #403), and its grading of store-held evidence with and without an
artifact broker (issue #1140). Drives the shell entry point with a fixture klt whose
responses are scripted per case and which logs every `klt signoff` argv, so
a test can count grading passes; the repo's own latest committed
signoff-baseline record supplies the --check target (the fixture ignores
it). Also checks the committed testbench attestation's release provenance
and the selected baseline's characterization and testbench evidence.
Standard library only.
"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = Path(__file__).resolve().parent / "signoff-report.sh"

# The fixture stands in for every klt invocation the runner makes. The
# --check envelope is fully scripted from the environment per test case, so
# the wrapper's envelope handling is what is under test, not klt. Every
# `klt signoff` argv is appended to $KLT_FIXTURE_LOG as one JSON line.
FIXTURE_KLT = r'''#!/usr/bin/env python3
import json, os, sys

args = sys.argv[1:]
if args[:1] == ["version"]:
    print(json.dumps({
        "version": "0.9.3.selftest",
        "git_commit": "0000000000000000000000000000000000000000",
        "git_tag": None,
        "is_release": False,
        "grading_ruleset_id": "sha256:self-test",
    }))
    raise SystemExit(0)
if args[:1] == ["--help"]:
    print("usage: klt [--help] {version,signoff,...}  (signoff: grade/compare)")
    raise SystemExit(0)
if args[:1] == ["signoff"]:
    log = os.environ.get("KLT_FIXTURE_LOG")
    if log:
        with open(log, "a") as f:
            f.write(json.dumps(args) + "\n")
    env_log = os.environ.get("KLT_FIXTURE_ENV_LOG")
    if env_log:
        with open(env_log, "a") as f:
            f.write(("broker" if os.environ.get("KLT_ARTIFACT_BROKER") else "no-broker") + "\n")
    if "--check" in args:
        expected = os.environ.get("KLT_FIXTURE_CHECK_PATH")
        if expected and not os.path.samefile(expected, args[args.index("--check") + 1]):
            sys.exit("unexpected --check artifact")
        sys.stdout.write(os.environ["KLT_FIXTURE_CHECK_STDOUT"])
        raise SystemExit(int(os.environ.get("KLT_FIXTURE_CHECK_RC", "0")))
    sys.stdout.write(os.environ.get(
        "KLT_FIXTURE_RENDER_STDOUT",
        '{"schema_version": 1, "status": "self-test render", "items": []}'))
    raise SystemExit(int(os.environ.get("KLT_FIXTURE_RENDER_RC", "0")))
if args[:2] == ["artifact", "get"]:  # the one object a test restores
    os.makedirs(os.path.dirname(args[args.index("-o") + 1]), exist_ok=True)
    with open(args[args.index("-o") + 1], "wb") as f:
        f.write(b"routed stream\n")
    raise SystemExit(0)
sys.stderr.write("klt fixture: unexpected argv %r\n" % (args,))
raise SystemExit(2)
'''

RENDER_REPORT = '{"schema_version": 1, "status": "self-test render", "items": []}'

# The report a klt build returns in its --check envelope as `fresh`. It is
# deliberately not RENDER_REPORT, so a test can tell which grading pass
# produced the wrapper's output.
FRESH_REPORT = {
    "schema_version": 1,
    "status": "graded by the check",
    "source_doc": "check fresh",
    "items": [],
}
FRESH_REPORT_TEXT = json.dumps(FRESH_REPORT, indent=2) + "\n"
GRADED_DRIFT = [{"field": "t1_met_count", "committed": 1, "fresh": 2}]


def run_wrapper(envelope, check_rc, render_rc=0, *, args=("--check-latest",),
                script=SCRIPT, check_path="", broker=None, render_report=RENDER_REPORT):
    """Run the signoff wrapper against a scripted klt.

    `envelope` is what the fixture's --check prints; None prints nothing
    (a klt that reports its failure on stderr only). The result is the
    completed process with two attributes added. `signoff_calls` is the argv
    of every `klt signoff` grading invocation, in order; `broker_seen` says,
    per invocation, whether klt was handed an artifact broker. `broker`
    sets ("URL") or removes ("") $KLT_ARTIFACT_BROKER for the run; None
    leaves the caller's environment as it is.
    """
    with tempfile.TemporaryDirectory() as d:
        klt = Path(d) / "klt-fixture"
        klt.write_text(FIXTURE_KLT)
        klt.chmod(0o755)
        log = Path(d) / "signoff-calls.jsonl"
        env_log = Path(d) / "signoff-env.log"
        env = dict(
            os.environ,
            KLT_BIN=str(klt),
            KLT_FIXTURE_LOG=str(log),
            KLT_FIXTURE_ENV_LOG=str(env_log),
            KLT_FIXTURE_CHECK_STDOUT="" if envelope is None else json.dumps(envelope),
            KLT_FIXTURE_CHECK_RC=str(check_rc),
            KLT_FIXTURE_CHECK_PATH=str(check_path),
            KLT_FIXTURE_RENDER_STDOUT=render_report,
            KLT_FIXTURE_RENDER_RC=str(render_rc),
        )
        if broker is not None:
            env.pop("KLT_ARTIFACT_BROKER", None)
            if broker:
                env["KLT_ARTIFACT_BROKER"] = broker
        res = subprocess.run(
            [str(script), *map(str, args)],
            cwd=str(REPO_ROOT), env=env, capture_output=True,
            text=True, timeout=300)
        res.signoff_calls = (
            [json.loads(line) for line in log.read_text().splitlines()]
            if log.exists() else [])
        res.broker_seen = (
            [line == "broker" for line in env_log.read_text().splitlines()]
            if env_log.exists() else [])
        return res


def grading_passes(res):
    """(checks, standalone renders): the grading passes the wrapper ran."""
    checks = sum(1 for argv in res.signoff_calls if "--check" in argv)
    return checks, len(res.signoff_calls) - checks


class AttestationProvenanceTests(unittest.TestCase):
    def setUp(self):
        manifest_path = REPO_ROOT / "manifests/sg13cmos5l-protocol-emulator.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.evidence = manifest["evidence"]
        envelope_path = REPO_ROOT / self.evidence["9"]["file"]
        self.envelope = json.loads(envelope_path.read_text(encoding="utf-8"))

    def _latest_t1_item(self, item_id):
        # Use the wrapper's selected report. After a merge it may belong
        # to a different branch or be shared with an earlier record.
        result = run_wrapper({"status": "match", "fresh": FRESH_REPORT}, check_rc=0)
        self.assertEqual(result.returncode, 0, result.stderr)
        check, = result.signoff_calls
        report_path = REPO_ROOT / check[check.index("--check") + 1]
        report = json.loads(report_path.read_text(encoding="utf-8"))
        return next(row for row in report["items"] if row["tier"] == "T1" and row["id"] == item_id)

    def test_latest_baseline_cites_current_characterization(self):
        item = self._latest_t1_item(8)
        # An unmet item still cites the report it graded in its failure detail.
        cited = item["citation"] or item["detail"]["cited_evidence"]
        self.assertEqual(cited["content_hash"], self.evidence["8"]["content_hash"])

    def test_latest_baseline_cites_current_testbench_attestation(self):
        item = self._latest_t1_item(9)
        binding = item["citation"]["artifact_binding"]
        for field in ("check_count", "passed_count"):
            with self.subTest(field=field):
                self.assertEqual(binding["attestation"][field], self.envelope["attestation"][field])
        self.assertEqual(binding["content_hash"], self.evidence["9"]["content_hash"])

    def test_testbench_attestation_can_be_regenerated_from_a_release(self):
        provenance = self.envelope["provenance"]
        version = provenance["klt_version"]
        self.assertRegex(version, r"^[0-9]+\.[0-9]+\.[0-9]+$")
        self.assertEqual(provenance["klt_reinstall_spec"], f"klayout-tools=={version}")


class CheckLatestTests(unittest.TestCase):
    def assert_doc_entry(self, err, field, committed, fresh):
        self.assertIn(
            f"checklist wording moved: {field}: "
            f"committed={committed!r} fresh={fresh!r}", err)

    def test_doc_only_match_reports_every_entry_and_exits_zero(self):
        envelope = {
            "status": "match",
            "doc_drift": True,
            "doc_drift_fields": [
                {"field": "items.0.text",
                 "committed": "wording v1", "fresh": "wording v2"},
                {"field": "items.2.text",
                 "committed": "other v1", "fresh": "other v2"},
            ],
            "drift": [],
        }
        res = run_wrapper(envelope, check_rc=0)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("graded fields match", res.stderr)
        self.assertNotIn("-- no drift (", res.stderr)
        self.assertNotIn("drifted:", res.stderr)
        self.assert_doc_entry(res.stderr, "items.0.text", "wording v1", "wording v2")
        self.assert_doc_entry(res.stderr, "items.2.text", "other v1", "other v2")
        report = json.loads(res.stdout)
        self.assertEqual(report["status"], "self-test render")

    def test_mixed_drift_reports_both_categories_and_exits_one(self):
        envelope = {
            "status": "drifted",
            "doc_drift": True,
            "doc_drift_fields": [
                {"field": "items.0.text", "committed": "a", "fresh": "b"},
            ],
            "drift": [
                {"field": "items.2.detail.cited_evidence.exit_status",
                 "committed": 3, "fresh": 0},
                {"field": "items.3.detail.cited_evidence.exit_status",
                 "committed": 3, "fresh": 0},
            ],
        }
        res = run_wrapper(envelope, check_rc=3)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("no longer reproduces", res.stderr)
        for entry in envelope["drift"]:
            self.assertIn(f"drifted: {entry['field']}: committed=3 fresh=0", res.stderr)
        self.assert_doc_entry(res.stderr, "items.0.text", "a", "b")

    def test_graded_only_drift_without_optional_keys_keeps_diagnostic(self):
        envelope = {
            "status": "drifted",
            "drift": [
                {"field": "t1_met_count", "committed": 1, "fresh": 2},
            ],
        }
        res = run_wrapper(envelope, check_rc=3)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("no longer reproduces", res.stderr)
        self.assertIn(
            "drifted: t1_met_count: committed=1 fresh=2", res.stderr)
        self.assertNotIn("checklist wording moved", res.stderr)

    def test_drift_hint_qualifies_collapse_and_covers_grader_only_drift(self):
        envelope = {
            "status": "drifted",
            "drift": [
                {"field": "items.2.detail.content_hash_pin",
                 "committed": None, "fresh": "verified"},
            ],
        }
        res = run_wrapper(envelope, check_rc=3)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("origin/main", res.stderr)
        self.assertIn("scripts/signoff-report.sh --out FILE", res.stderr)
        self.assertIn(
            "python3 verification/remint_records.py --collapse signoff-baseline",
            res.stderr,
        )
        self.assertIn("hashed inputs made interchangeable live leaves stale", res.stderr)
        self.assertIn("grader-only drift", res.stderr)
        self.assertIn("manifests/README.md", res.stderr)
        self.assertIn("status or reason", res.stderr)
        self.assertIn(
            "drifted: items.2.detail.content_hash_pin: "
            "committed=None fresh='verified'",
            res.stderr,
        )

    def test_clean_modern_match_with_empty_doc_fields(self):
        envelope = {
            "status": "match", "doc_drift": False,
            "doc_drift_fields": [], "drift": [],
        }
        res = run_wrapper(envelope, check_rc=0)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("-- no drift (", res.stderr)
        self.assertNotIn("checklist wording moved", res.stderr)
        self.assertEqual(json.loads(res.stdout)["status"], "self-test render")

    def test_legacy_match_without_optional_keys(self):
        envelope = {"status": "match", "drift": []}
        res = run_wrapper(envelope, check_rc=0)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("-- no drift (", res.stderr)
        self.assertNotIn("checklist wording moved", res.stderr)
        self.assertEqual(json.loads(res.stdout)["status"], "self-test render")

    def test_doc_drift_flag_without_field_details_still_acknowledged(self):
        envelope = {"status": "match", "doc_drift": True, "drift": []}
        res = run_wrapper(envelope, check_rc=0)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("graded fields match", res.stderr)
        self.assertNotIn("-- no drift (", res.stderr)
        self.assertIn(
            "checklist wording moved: grader set doc_drift "
            "but supplied no field details", res.stderr)

    # --- the check's own `fresh` report is the render (issue #779) ---

    def test_matching_check_prints_the_graders_own_report_in_one_grading_pass(self):
        envelope = {"status": "match", "drift": [], "fresh": FRESH_REPORT}
        res = run_wrapper(envelope, check_rc=0)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(grading_passes(res), (1, 0))
        self.assertEqual(res.stdout, FRESH_REPORT_TEXT)
        self.assertIn("replaces the standalone render", res.stderr)
        self.assertNotIn("rendered OK", res.stderr)
        self.assertIn("-- no drift (", res.stderr)

    def test_match_with_wording_movement_also_prints_the_graders_own_report(self):
        envelope = {
            "status": "match",
            "doc_drift": True,
            "doc_drift_fields": [
                {"field": "items.0.text", "committed": "wording v1", "fresh": "wording v2"},
            ],
            "drift": [],
            "fresh": FRESH_REPORT,
        }
        res = run_wrapper(envelope, check_rc=0)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(grading_passes(res), (1, 0))
        self.assertEqual(res.stdout, FRESH_REPORT_TEXT)
        self.assert_doc_entry(res.stderr, "items.0.text", "wording v1", "wording v2")

    def test_match_envelope_without_fresh_report_falls_back_to_the_standalone_render(self):
        envelope = {"status": "match", "drift": []}
        res = run_wrapper(envelope, check_rc=0)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(grading_passes(res), (1, 1))
        self.assertEqual([("--check" in argv) for argv in res.signoff_calls],
                         [True, False])
        self.assertEqual(res.stdout, RENDER_REPORT)

    def test_match_envelope_whose_fresh_is_not_a_report_falls_back_to_the_render(self):
        for fresh in ["not a report", None, []]:
            with self.subTest(fresh=fresh):
                res = run_wrapper({"status": "match", "drift": [], "fresh": fresh},
                                  check_rc=0)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(grading_passes(res), (1, 1))
                self.assertEqual(res.stdout, RENDER_REPORT)

    def test_drifted_check_reports_both_categories_without_a_standalone_render(self):
        envelope = {
            "status": "drifted",
            "doc_drift": True,
            "doc_drift_fields": [
                {"field": "items.0.text", "committed": "a", "fresh": "b"},
            ],
            "drift": GRADED_DRIFT,
            "fresh": FRESH_REPORT,
        }
        res = run_wrapper(envelope, check_rc=3)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(grading_passes(res), (1, 0))
        self.assertEqual(res.stdout, "")
        self.assertIn("no longer reproduces", res.stderr)
        self.assertIn("drifted: t1_met_count: committed=1 fresh=2", res.stderr)
        self.assert_doc_entry(res.stderr, "items.0.text", "a", "b")

    def test_drifted_check_without_fresh_report_needs_no_standalone_render(self):
        envelope = {"status": "drifted", "drift": GRADED_DRIFT}
        res = run_wrapper(envelope, check_rc=3)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(grading_passes(res), (1, 0))
        self.assertEqual(res.stdout, "")
        self.assertIn("drifted: t1_met_count: committed=1 fresh=2", res.stderr)

    def test_unreadable_committed_report_fails_without_a_standalone_render(self):
        res = run_wrapper(None, check_rc=1)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(grading_passes(res), (1, 0))
        self.assertEqual(res.stdout, "")
        self.assertIn("klt signoff --check exitted 1", res.stderr)


class CheckLatestOutTests(unittest.TestCase):
    """--out with --check-latest serves the requested report whether the
    check passes or fails (issue #779: without a second grading pass when
    the check carried its own report)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "new.json"

    def run_out(self, envelope, check_rc):
        return run_wrapper(envelope, check_rc,
                           args=("--check-latest", "--out", self.out))

    def test_out_receives_the_graders_own_report(self):
        res = self.run_out({"status": "match", "drift": [], "fresh": FRESH_REPORT}, 0)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(grading_passes(res), (1, 0))
        self.assertEqual(self.out.read_text(), FRESH_REPORT_TEXT)
        self.assertEqual(res.stdout, "")

    def test_drifted_check_still_serves_out_with_its_own_report_and_fails(self):
        res = self.run_out(
            {"status": "drifted", "drift": GRADED_DRIFT, "fresh": FRESH_REPORT}, 3)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(grading_passes(res), (1, 0))
        self.assertEqual(self.out.read_text(), FRESH_REPORT_TEXT)
        self.assertIn("no longer reproduces", res.stderr)

    def test_failed_check_does_not_reuse_the_envelope_report(self):
        # Exit 1 is a failure to verify: its envelope is not a grading pass
        # the output can be trusted to, `fresh` key or not.
        res = self.run_out({"status": "error", "fresh": FRESH_REPORT}, 1)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(grading_passes(res), (1, 1))
        self.assertEqual(self.out.read_text(), RENDER_REPORT)

    def test_drifted_check_without_a_report_serves_out_from_the_standalone_render(self):
        res = self.run_out({"status": "drifted", "drift": GRADED_DRIFT}, 3)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(grading_passes(res), (1, 1))
        self.assertEqual(self.out.read_text(), RENDER_REPORT)

    def test_unreadable_baseline_still_serves_out_and_fails(self):
        res = self.run_out(None, 1)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(grading_passes(res), (1, 1))
        self.assertEqual(self.out.read_text(), RENDER_REPORT)
        self.assertIn("klt signoff --check exitted 1", res.stderr)
        self.assertEqual(res.stdout, "")


class ComparisonInputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        scripts = self.root / "scripts"
        scripts.mkdir()
        self.script = scripts / SCRIPT.name
        shutil.copy2(SCRIPT, self.script)
        shutil.copy2(SCRIPT.with_name("signoff_movement_diff.py"), scripts)
        baseline = self.root / "verification/records/signoff-baseline"
        self.record_id = "20261120-110738-b5f7c15"
        artifact_id = "20261119-090000-abcdef0"
        self.report = baseline / "artifacts" / artifact_id / "signoff-report.json"
        self.report.parent.mkdir(parents=True)
        self.original = b'{"items": [], "source_doc": "older checklist"}'
        self.report.write_bytes(self.original)
        records = baseline / "records"
        records.mkdir()
        self.record = records / (self.record_id + ".md")
        self.record.write_text(
            f"- **Links**: [Rendered verdict](../artifacts/{artifact_id}/signoff-report.json)\n")
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)

    def invoke(self, *args, envelope=None):
        return run_wrapper({"status": "match"} if envelope is None else envelope, 0,
                           args=args, script=self.script, check_path=self.report)

    def test_record_id_and_default_compare_the_linked_shared_report(self):
        path = self.invoke("--diff-vs", self.report)
        self.assertEqual(path.returncode, 0, path.stderr)
        self.assertIn("moved source_doc: older checklist", path.stdout)
        for args in [("--diff-vs", self.record_id), ("--diff-vs",),
                     ("--check-latest", "--diff-vs")]:
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, path.stdout)

    def test_report_link_and_legacy_directory_select_the_same_artifact_as_path(self):
        directory = f"artifacts/{self.report.parent.name}/"
        report_link = f"[Rendered verdict](../{directory}signoff-report.json)"
        older_directory = f"`artifacts/{self.record_id}/`"
        path = self.invoke("--diff-vs", self.report)
        self.assertEqual(path.returncode, 0, path.stderr)
        for links in [f"{report_link}\n  - See also `{directory}`.",
                      f"{older_directory}\n  - {report_link}",
                      f"Committed artifacts: `{directory}`"]:
            with self.subTest(links=links):
                self.record.write_text(f"- **Links**: {links}\n")
                by_id = self.invoke("--diff-vs", self.record_id)
                self.assertEqual(by_id.returncode, 0, by_id.stderr)
                self.assertEqual(by_id.stdout, path.stdout)

    def test_check_latest_diff_vs_compares_the_graders_own_report(self):
        envelope = {"status": "match", "drift": [], "fresh": FRESH_REPORT}
        result = self.invoke("--check-latest", "--diff-vs", envelope=envelope)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(grading_passes(result), (1, 0))
        self.assertIn("moved source_doc: older checklist -> check fresh",
                      result.stdout)
        self.assertNotIn("rendered OK", result.stderr)

    def test_check_latest_diff_vs_serves_out_from_the_same_single_pass(self):
        out = self.root / "new.json"
        envelope = {"status": "match", "drift": [], "fresh": FRESH_REPORT}
        result = self.invoke("--check-latest", "--diff-vs", "--out", out,
                             envelope=envelope)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(grading_passes(result), (1, 0))
        self.assertIn("moved source_doc: older checklist -> check fresh",
                      result.stdout)
        self.assertEqual(out.read_text(), FRESH_REPORT_TEXT)
        self.assertEqual(self.report.read_bytes(), self.original)

    def test_check_latest_diff_vs_without_fresh_report_keeps_the_standalone_render(self):
        for extra in [(), ("--out", self.root / "fallback.json")]:
            with self.subTest(extra=extra):
                result = self.invoke("--check-latest", "--diff-vs", *extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(grading_passes(result), (1, 1))
                self.assertIn("moved source_doc: older checklist", result.stdout)
                self.assertNotIn("check fresh", result.stdout)
        self.assertEqual((self.root / "fallback.json").read_text(), RENDER_REPORT)

    def test_missing_baseline_record_fails_before_any_check_or_output(self):
        subprocess.run(["git", "rm", "-q", "--cached",
                        str(self.record.relative_to(self.root))],
                       cwd=self.root, check=True)
        out = self.root / "new.json"
        for args in [("--check-latest",), ("--check-latest", "--out", out)]:
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("no signoff-baseline evidence record committed",
                              result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertFalse(out.exists())
                self.assertEqual([a for a in result.signoff_calls if "--check" in a], [])

    def test_unreadable_baseline_report_fails_before_any_check_or_output(self):
        self.report.unlink()
        out = self.root / "new.json"
        for args in [("--check-latest",), ("--check-latest", "--out", out)]:
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("has no report artifact", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertFalse(out.exists())
                self.assertEqual([a for a in result.signoff_calls if "--check" in a], [])

    def test_distinct_output_receives_the_fresh_render(self):
        out = self.root / "new.json"
        result = self.invoke("--diff-vs", self.record_id, "--out", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("moved source_doc: older checklist", result.stdout)
        self.assertEqual(out.read_text(), RENDER_REPORT)
        self.assertEqual(self.report.read_bytes(), self.original)

    def test_out_cannot_overwrite_a_comparison_input(self):
        symlink = self.root / "report-symlink"
        symlink.symlink_to(self.report)
        hardlink = self.root / "report-hardlink"
        os.link(self.report, hardlink)
        for args, out in [(("--diff-vs", self.report), self.report),
                          (("--diff-vs", self.report), symlink),
                          (("--diff-vs", self.record_id), hardlink),
                          (("--check-latest",), hardlink)]:
            with self.subTest(args=args, out=out):
                result = self.invoke(*args, "--out", out)
                self.assertEqual(self.report.read_bytes(), self.original)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("--out", result.stderr)
                self.assertEqual(result.stdout, "")


def _report(rows):
    """A tier report with one row per `(id, status, reason, citation)`; a
    fifth member is the row's `detail`."""
    return {"schema_version": 1, "items": [
        {"tier": "T1", "id": row[0], "partition": None, "status": row[1],
         "reason": row[2], "citation": row[3], "graded_by_build": True, **({"detail": row[4]} if len(row) > 4 else {})}
        for row in rows]}


class StoreHeldEvidenceTests(unittest.TestCase):
    """The block manifest cites a routed GDS and its DRC report that are held
    in the artifact store (issue #1140). With store access the wrapper grades
    them through the broker against the report of record; without a broker it
    grades and compares the record's offline report, and never passes by
    skipping. The repo's own manifest cites tracked files only, so the tests
    above are the other storage mode."""

    RECORD = "20270102-000000-abcdef0"
    RUN = "verification/records/librelane-gds-signoff-check/artifacts/20270102-000000-abc1234"
    STORE_MANIFEST = ("manifests/artifacts/"
                      "librelane-gds-signoff-check-20270102-000000-abc1234.manifest.json")
    BLOCK = "manifests/sg13cmos5l-protocol-emulator.json"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        scripts = self.root / "scripts"
        scripts.mkdir()
        self.script = scripts / SCRIPT.name
        for name in (SCRIPT.name, "signoff_movement_diff.py", "check_artifact_manifests.py"):
            shutil.copy2(SCRIPT.with_name(name), scripts)
        (self.root / "verification").mkdir()
        for name in ("artifact_manifest.py", "artifact_store.py", "_repo_utils.py"):
            shutil.copy2(REPO_ROOT / "verification" / name, self.root / "verification")

        def entry(file, data, media_type):
            sha = hashlib.sha256(data).hexdigest()
            return {"sha256": sha, "size": len(data), "kind": "evidence",
                    "producer": {"tool": "klt", "version": "0", "loom.repo": "owner/repo", "commit": None},
                    "media_type": media_type,
                    "uri": f"artifact:evidence/owner__repo/{sha[:2]}/{sha}",
                    "name": f"{self.RUN}/{file}"}

        self.gds = entry("layout.gds", b"routed stream\n", "application/octet-stream")
        self.drc = entry("klt-drc.json", b'{"status": "violations"}\n', "application/json")
        pin = "sha256:" + self.gds["sha256"]
        self.write(self.STORE_MANIFEST, {"schema_version": 1, "entries": [self.gds, self.drc]})
        self.write("manifests/evidence/layout-gds.json", {
            "kind": "generic", "status": "pass", "t1_item": 2,
            "provenance": {"input": {"content_hash": pin,
                                     "path": {"path": self.gds["uri"], "scope": "repo"}}}})
        self.write("reports/sta.json", {"status": "pass"})
        self.evidence = {
            "2": {"file": "manifests/evidence/layout-gds.json", "content_hash": pin},
            "3": {"file": self.drc["uri"], "content_hash": pin},
            "5": {"file": "reports/sta.json", "content_hash": pin},
        }
        self.write(self.BLOCK, {"block": "b", "kind": "digital", "evidence": self.evidence})
        artifacts = f"verification/records/signoff-baseline/artifacts/{self.RECORD}"
        self.report = self.root / artifacts / "signoff-report.json"
        self.offline = self.root / artifacts / "signoff-report.offline.json"
        self.layout_row = ("2", "met", None, {
            **self.evidence["2"], "kind": "generic", "check_status": "pass", "input_verified": True,
            "artifact_binding": {"path": {"path": self.gds["uri"], "scope": "repo"},
                                 "content_hash": pin, "input_verified": True}})
        self.tracked_row = ("5", "met", None, {"file": "reports/sta.json"})
        # klt quotes an unmet check's citation under detail.cited_evidence,
        # with the pin it verified against the fetched bytes.
        self.drc_row = ("3", "unmet", "check_failed", None, {
            "cited_evidence": {"file": self.drc["uri"], "kind": "drc", "content_hash": pin,
                               "check_status": "violations", "exit_status": 3},
            "content_hash_pin": "verified"})
        self.write(self.report.relative_to(self.root), _report([
            self.layout_row, self.drc_row, self.tracked_row]))
        # What klt 0.10.15 renders with $KLT_ARTIFACT_BROKER unset.
        absent = "broker_unconfigured: no artifact broker configured: pass --broker or set $KLT_ARTIFACT_BROKER"
        self.write(self.offline.relative_to(self.root), _report([
            (item, "unmet", "artifact_unavailable", None, {"artifact": e["uri"], "problem": absent})
            for item, e in (("2", self.gds), ("3", self.drc))] + [self.tracked_row]))
        record = self.root / f"verification/records/signoff-baseline/records/{self.RECORD}.md"
        record.parent.mkdir(parents=True)
        record.write_text(
            f"- **Links**: [Signoff report](../artifacts/{self.RECORD}/signoff-report.json), "
            f"[offline](../artifacts/{self.RECORD}/signoff-report.offline.json)\n")
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.git_add()

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel, doc):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, indent=2) + "\n")

    def git_add(self):
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)

    def invoke(self, *args, broker, check_path, envelope=None, check_rc=0, **fixture):
        if envelope is None:
            fresh = json.loads(check_path.read_text()) if check_path.exists() else FRESH_REPORT
            envelope = {"status": "match", "fresh": fresh}
        return run_wrapper(envelope, check_rc, args=args or ("--check-latest",),
                           script=self.script, check_path=check_path, broker=broker, **fixture)

    def assert_store_args(self, result):
        for argv in result.signoff_calls:
            self.assertEqual(argv[-2:], ["--artifact-manifest", self.STORE_MANIFEST], argv)

    def test_with_store_access_the_report_of_record_is_replayed_through_the_broker(self):
        result = self.invoke(broker="http://broker.invalid", check_path=self.report)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(grading_passes(result), (1, 0))
        self.assert_store_args(result)
        self.assertEqual(result.broker_seen, [True])
        self.assertIn("grading through the artifact broker", result.stderr)
        self.assertEqual(result.stdout, self.report.read_text())

    def test_a_changed_verdict_wrong_layout_or_unavailable_report_fails_the_replay(self):
        for field, fresh in [("items.3.status", "met"),
                             ("items.3.reason", "stale_evidence"),
                             ("items.3.reason", "artifact_unavailable")]:
            with self.subTest(field=field, fresh=fresh):
                envelope = {"status": "drifted", "fresh": FRESH_REPORT,
                            "drift": [{"field": field, "committed": "check_failed", "fresh": fresh}]}
                result = self.invoke(broker="http://broker.invalid", check_path=self.report,
                                     envelope=envelope, check_rc=3)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"drifted: {field}", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_without_a_broker_the_offline_report_is_graded_and_compared(self):
        result = self.invoke(broker="", check_path=self.offline)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(grading_passes(result), (1, 0))  # graded, not skipped
        self.assert_store_args(result)
        self.assertEqual(result.broker_seen, [False])
        self.assertIn("NOT verified from bytes", result.stderr)

    def test_no_broker_flag_grades_offline_on_a_host_that_has_a_broker(self):
        result = self.invoke("--check-latest", "--no-broker",
                             broker="http://broker.invalid", check_path=self.offline)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.broker_seen, [False])
        out = self.root / "offline.json"
        rendered = self.invoke("--no-broker", "--out", out,
                               broker="http://broker.invalid", check_path=self.offline,
                               render_report=self.offline.read_text())
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertEqual(rendered.broker_seen, [False])
        self.assert_store_args(rendered)
        self.assertEqual(out.read_bytes(), self.offline.read_bytes())

    def test_an_offline_drift_fails(self):
        envelope = {"status": "drifted", "fresh": FRESH_REPORT, "drift": [
            {"field": "items.5.status", "committed": "met", "fresh": "unmet"}]}
        result = self.invoke(broker="", check_path=self.offline, envelope=envelope, check_rc=3)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("drifted: items.5.status", result.stderr)

    def test_without_a_broker_a_record_with_no_offline_report_is_not_a_pass(self):
        subprocess.run(["git", "rm", "-q", "--cached", str(self.offline.relative_to(self.root))],
                       cwd=self.root, check=True)
        for on_disk in (True, False):
            with self.subTest(on_disk=on_disk):
                if not on_disk:
                    self.offline.unlink()
                result = self.invoke(broker="", check_path=self.offline)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("no committed offline report", result.stderr)
                self.assertIn("not a pass", result.stderr)
                self.assertEqual(result.signoff_calls, [])
                self.assertEqual(result.stdout, "")

    def test_the_two_reports_must_agree_on_every_tracked_item(self):
        self.write(self.report.relative_to(self.root), _report([
            self.layout_row,
            self.drc_row,
            ("5", "unmet", "check_failed", {"file": "reports/sta.json"})]))
        self.git_add()
        result = self.invoke(broker="", check_path=self.offline)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("item 5: `status` differs", result.stderr)
        self.assertEqual(result.signoff_calls, [])

    def test_an_offline_report_that_grades_nothing_as_store_held_fails(self):
        self.write(self.offline.relative_to(self.root), _report([
            self.layout_row,
            self.drc_row,
            self.tracked_row]))
        self.git_add()
        result = self.invoke(broker="", check_path=self.offline)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("no store-held (artifact_unavailable) item", result.stderr)

    def repin(self, pin):
        self.evidence["3"]["content_hash"] = pin
        self.write(self.BLOCK, {"block": "b", "kind": "digital", "evidence": self.evidence})
        self.git_add()

    def test_without_a_broker_a_manifest_pinned_to_another_layout_fails(self):
        """The offline grading cannot read a store-held report's pin, so a
        manifest re-pointed at another layout would match the offline report.
        The pin the report of record graded is what binds it here."""
        good = self.evidence["3"]["content_hash"]
        self.repin(good[:-1] + ("0" if good[-1] != "0" else "1"))  # one hex digit
        result = self.invoke(broker="", check_path=self.offline)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("a different layout", result.stderr)
        self.assertIn(self.drc["uri"], result.stderr)
        self.assertEqual(result.signoff_calls, [])
        self.repin(good)
        result = self.invoke(broker="", check_path=self.offline)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("NOT checked by this run", result.stderr)

    def assert_rejected_in_both_modes(self, diagnostic):
        for broker, target in [("", self.offline), ("http://broker.invalid", self.report)]:
            with self.subTest(broker=broker):
                # Even a grader matching the saved report cannot vindicate a skipped grade.
                result = self.invoke(broker=broker, check_path=target)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(diagnostic, result.stderr)
                self.assertNotIn("no drift", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_unavailable_layout_fails_even_when_the_drc_pin_is_verified(self):
        self.write(self.report.relative_to(self.root), _report([
            ("2", "unmet", "artifact_unavailable", None), self.drc_row, self.tracked_row]))
        self.git_add()
        self.assert_rejected_in_both_modes("item 2: artifact_unavailable")

    def test_item_3_requires_a_drc_citation_even_when_the_pin_is_verified(self):
        out = self.root / "rendered.json"
        for status in ("unmet", "met"):
            for kind in ("erc", None, "drc"):
                with self.subTest(status=status, kind=kind):
                    quote = dict(self.drc_row[4]["cited_evidence"], kind=kind)
                    if status == "unmet":
                        row = ("3", "unmet", "check_failed", None,
                               {"cited_evidence": quote, "content_hash_pin": "verified"})
                    else:
                        row = ("3", "met", None, dict(quote, check_status="clean", exit_status=0))
                    self.write(self.report, _report([self.layout_row, row, self.tracked_row]))
                    self.git_add()
                    out.unlink(missing_ok=True)
                    result = self.invoke("--out", out, broker="http://broker.invalid",
                                         check_path=self.report, render_report=self.report.read_text())
                    if kind == "drc":
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(out.read_bytes(), self.report.read_bytes())
                    else:
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertFalse(out.exists())
                        self.assert_rejected_in_both_modes("expected a drc citation")

    def test_individually_verified_items_must_use_the_same_layout(self):
        # Change the input pin in *both* the block manifest and the graded
        # DRC citation. The offline companion has only URIs, no input pins.
        other = "sha256:" + hashlib.sha256(b"another routed layout").hexdigest()
        self.repin(other)
        report = json.loads(self.report.read_text())
        report["items"][1]["detail"]["cited_evidence"]["content_hash"] = other
        self.write(self.report, report)
        self.git_add()
        self.assert_rejected_in_both_modes("layout_stream_mismatch")
        out = self.root / "offline.json"
        minted = self.invoke("--no-broker", "--out", out, broker="", check_path=self.offline,
                             render_report=self.offline.read_text())
        self.assertEqual(minted.returncode, 1, minted.stderr)
        self.assertIn("layout_stream_mismatch", minted.stderr)
        self.assertFalse(out.exists())

    def test_an_unrelated_detail_cannot_supply_the_drc_citation(self):
        report = json.loads(self.report.read_text())
        detail = report["items"][1]["detail"]
        detail["other"] = detail.pop("cited_evidence")
        self.write(self.report, report)
        self.git_add()
        self.assert_rejected_in_both_modes(f"does not quote {self.drc['uri']}")

    def test_a_stored_layout_with_a_tracked_check_still_requires_drc(self):
        check = "reports/check.json"
        self.evidence["3"]["file"] = check
        self.write(self.BLOCK, {"block": "b", "kind": "digital", "evidence": self.evidence})
        for kind in ("drc", "erc"):
            with self.subTest(kind=kind):
                self.write(check, {"kind": kind})
                for path in (self.report, self.offline):
                    doc = json.loads(path.read_text())
                    doc["items"][1] = _report([self.drc_row])["items"][0]
                    doc["items"][1]["detail"]["cited_evidence"].update(file=check, kind=kind)
                    self.write(path, doc)
                self.git_add()
                if kind == "drc":
                    result = self.invoke(broker="", check_path=self.offline)
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assert_rejected_in_both_modes("expected a drc citation")

    def cite_tracked_drc(self):
        """Mixed storage: the layout is stored, its DRC report is in git.
        Both reports then carry the same graded item 3."""
        self.evidence["3"]["file"] = "reports/klt-drc.json"
        self.write(self.BLOCK, {"block": "b", "kind": "digital", "evidence": self.evidence})
        self.write("reports/klt-drc.json", {"status": "violations"})
        for path in (self.report, self.offline):
            self.edit_drc(path, lambda row: row["detail"]["cited_evidence"].update(file="reports/klt-drc.json"),
                          graded=True)

    def edit_drc(self, path, change, *, graded=False):
        doc = json.loads(path.read_text())
        if graded:
            doc["items"][1] = _report([self.drc_row])["items"][0]
        change(doc["items"][1])
        self.write(path, doc)
        self.git_add()

    def test_a_tracked_drc_report_must_be_graded_against_the_stored_layout(self):
        """klt grades a failing DRC report unmet/check_failed with a null
        citation whichever layout it read. Only the quoted evidence differs."""
        self.cite_tracked_drc()
        for broker, target in (("", self.offline), ("http://broker.invalid", self.report)):
            result = self.invoke(broker=broker, check_path=target)
            self.assertEqual(result.returncode, 0, result.stderr)  # a verified failure is a grade
        other = "sha256:" + hashlib.sha256(b"another routed layout").hexdigest()
        stale = {"content_hash_pin": "stale"}
        for name, detail, quote, diagnostic in [
            ("another layout, as klt grades it", stale, {"content_hash": other}, "a different layout"),
            ("another layout, pin edited", {}, {"content_hash": other}, "a different layout"),
            ("stale pin alone", stale, {}, "'stale', not 'verified'"),
            ("another report", {}, {"file": "reports/other-drc.json"}, "does not cite there"),
            ("unverified layout", {}, {"input_verified": False}, "`input_verified`"),
        ]:
            for path in (self.offline, self.report):
                with self.subTest(name=name, report=path.name):
                    original = path.read_text()

                    def change(row):
                        row["detail"].update(detail)
                        row["detail"]["cited_evidence"].update(quote)

                    self.edit_drc(path, change)
                    result = self.invoke(broker="", check_path=self.offline)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(f"{path.relative_to(self.root)}: item 3: ", result.stderr)
                    self.assertIn(diagnostic, result.stderr)
                    self.assertEqual(result.signoff_calls, [])
                    path.write_text(original)
                    self.git_add()

    def test_unmet_rows_of_the_two_reports_must_grade_the_same_evidence(self):
        quote = {"file": "reports/sta.json", "kind": "sta", "check_status": "failed",
                 "exit_status": 3, "content_hash": "sha256:" + "ab" * 32}
        for change in ({}, {"content_hash": "sha256:" + "cd" * 32}, {"file": "reports/old.json"}):
            with self.subTest(change=change):
                for path, graded in ((self.report, quote), (self.offline, {**quote, **change})):
                    doc = json.loads(path.read_text())
                    doc["items"][2] = _report([("5", "unmet", "check_failed", None, {
                        "cited_evidence": graded, "content_hash_pin": "verified"})])["items"][0]
                    self.write(path, doc)
                self.git_add()
                result = self.invoke(broker="", check_path=self.offline)
                self.assertEqual(result.returncode, int(bool(change)), result.stderr)
                for field in change:
                    self.assertIn(f"item 5: graded `{field}` differs", result.stderr)

    def test_the_drc_verdict_must_follow_from_the_cited_check(self):
        quote = self.drc_row[4]["cited_evidence"]

        def met(**over):
            return lambda row: row.update(status="met", reason=None, detail=None, citation={**quote, **over})

        applied = [{"cell": "pad", "rules": {"M1.a": 2}}]
        asked = [{**applied[0], "layout": self.gds["name"]}]
        rejected = [
            (lambda row: row.update(reason="no_evidence"), "no_evidence"),
            (lambda row: row.update(reason="partial_coverage"), "the cited check is 'violations'"),
            (lambda row: row["detail"]["cited_evidence"].update(check_status="clean"), "check is 'clean'"),
            (met(), "no foundry-cell exception"),
            # An exception the manifest does not ask for was not applied by klt.
            (met(foundry_cell_exceptions=applied), "no foundry-cell exception"),
        ]
        original = self.report.read_text()
        for stored in (True, False):
            if not stored:
                self.report.write_text(original)
                self.cite_tracked_drc()
                quote = {**quote, "file": "reports/klt-drc.json"}
                original = self.report.read_text()
            for number, (change, diagnostic) in enumerate(rejected):
                with self.subTest(stored=stored, number=number):
                    self.report.write_text(original)
                    self.edit_drc(self.report, change)
                    self.assert_rejected_in_both_modes(diagnostic)
        # A clean report and a documented exception are both valid met grades.
        self.evidence["3"]["foundry_cell_exceptions"] = asked
        self.write(self.BLOCK, {"block": "b", "kind": "digital", "evidence": self.evidence})
        for change in (met(check_status="clean", exit_status=0), met(foundry_cell_exceptions=applied)):
            for path in (self.report, self.offline):
                self.edit_drc(path, change, graded=True)
            result = self.invoke(broker="", check_path=self.offline)
            self.assertEqual(result.returncode, 0, result.stderr)

    def except_ram(self, **over):
        """Item 3 met under one exception. `over` edits the block manifest's
        record only; both reports stay as they were graded."""
        quoted = {"cell": "ram", "cell_hash": "sha256:" + "ab" * 32, "rules": {"M1.a": 2, "M2.b": 1},
                  "bare_cell_report": "reports/ram-drc.json", "instances": 6}
        citation = {**self.drc_row[4]["cited_evidence"], "foundry_cell_exceptions": [quoted]}
        self.write(self.report, _report([self.layout_row, ("3", "met", None, citation), self.tracked_row]))
        asked = {**quoted, "bare_cell_layout": "pdk/ram.gds", "layout": self.gds["name"], **over}
        self.evidence["3"]["foundry_cell_exceptions"] = [{k: v for k, v in asked.items() if v is not None}]
        self.write(self.BLOCK, {"block": "b", "kind": "digital", "evidence": self.evidence})
        self.git_add()

    def test_a_met_drc_must_have_been_graded_under_the_manifest_s_exceptions(self):
        self.except_ram()
        result = self.invoke(broker="", check_path=self.offline)
        self.assertEqual(result.returncode, 0, result.stderr)
        for change in ({"instances": 5}, {"instances": None}, {"cell": "rom"}, {"rules": {"M1.a": 2}},
                       {"rules": {"M1.a": 3, "M2.b": 1}}, {"cell_hash": "sha256:" + "cd" * 32},
                       {"bare_cell_report": "reports/other.json"}):
            with self.subTest(change=change):
                self.except_ram(**change)
                self.assert_rejected_in_both_modes("exception that differs from the manifest's")
        self.except_ram()
        self.evidence["3"]["foundry_cell_exceptions"] *= 2  # the same record twice
        self.write(self.BLOCK, {"block": "b", "kind": "digital", "evidence": self.evidence})
        self.git_add()
        self.assert_rejected_in_both_modes("exception that differs from the manifest's")

    def test_an_exception_must_read_the_pinned_layout(self):
        self.except_ram(layout=None)
        self.assert_rejected_in_both_modes("must name its `layout`")
        self.except_ram(layout=self.drc["name"])
        self.assert_rejected_in_both_modes("is not the layout the item is pinned to")
        self.write("other.gds", {"tracked": "another stream"})
        self.except_ram(layout="other.gds")
        self.assert_rejected_in_both_modes("is not the layout the item is pinned to")

    def test_broker_grading_secures_the_exception_layout_first(self):
        self.except_ram()
        layout = self.root / self.gds["name"]
        out = self.root / "minted.json"
        mint = {"broker": "http://broker.invalid", "check_path": self.report,
                "render_report": self.report.read_text()}
        for args in (("--check-latest",), ("--out", out)):
            with self.subTest(args=args[0]):
                layout.parent.mkdir(parents=True, exist_ok=True)
                layout.write_bytes(b"Routed stream\n")  # one byte away
                result = self.invoke(*args, **mint)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("nothing was graded", result.stderr)
                self.assertEqual(result.signoff_calls, [])
                layout.unlink()
                result = self.invoke(*args, **mint)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(layout.read_bytes(), b"routed stream\n")
                layout.unlink()
                out.unlink(missing_ok=True)

    def test_a_stored_layout_cannot_be_met_by_a_failing_envelope(self):
        doc = json.loads(self.report.read_text())
        doc["items"][0]["citation"]["check_status"] = "fail"
        self.write(self.report, doc)
        self.git_add()
        self.assert_rejected_in_both_modes("the cited generic check is 'fail'")

    def test_an_offline_report_cannot_serve_as_the_report_of_record(self):
        shutil.copyfile(self.offline, self.report)
        self.git_add()
        self.assert_rejected_in_both_modes("item 3: artifact_unavailable")
        self.repin("sha256:" + "ab" * 32)
        self.assert_rejected_in_both_modes("item 3: artifact_unavailable")

    def test_a_pin_the_report_of_record_does_not_quote_fails(self):
        self.write(self.report.relative_to(self.root), _report([
            self.layout_row, ("3", "unmet", "check_failed", None), self.tracked_row]))
        self.git_add()
        self.assert_rejected_in_both_modes(f"does not quote {self.drc['uri']}")

    def test_the_layout_envelope_must_quote_the_stored_input_and_its_pin(self):
        original = self.report.read_text()
        for change in ("missing citation", "missing binding", "wrong URI", "wrong pin"):
            with self.subTest(change=change):
                report = json.loads(original)
                row = report["items"][0]
                if change == "missing citation":
                    row["citation"] = None
                elif change == "missing binding":
                    del row["citation"]["artifact_binding"]
                elif change == "wrong URI":
                    row["citation"]["artifact_binding"]["path"]["path"] = self.drc["uri"]
                else:
                    row["citation"]["artifact_binding"]["content_hash"] = "sha256:" + "ab" * 32
                self.write(self.report.relative_to(self.root), report)
                self.git_add()
                self.assert_rejected_in_both_modes(self.gds["uri"])

    def test_a_uri_without_its_pin_is_insufficient(self):
        report = json.loads(self.report.read_text())
        del report["items"][1]["detail"]["cited_evidence"]["content_hash"]
        self.write(self.report.relative_to(self.root), report)
        self.git_add()
        self.assert_rejected_in_both_modes(f"does not quote {self.drc['uri']}")

    def test_minting_offline_requires_explicit_no_broker(self):
        out = self.root / "signoff-report.json"
        result = self.invoke("--out", out, broker="", check_path=self.report)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("--no-broker", result.stderr)
        self.assertFalse(out.exists())

    def test_offline_replay_cannot_overwrite_the_report_of_record(self):
        before = self.report.read_bytes()
        result = self.invoke("--check-latest", "--out", self.report, broker="", check_path=self.offline)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("comparison input", result.stderr)
        self.assertEqual(self.report.read_bytes(), before)

    def test_unavailable_fresh_report_from_check_is_not_published(self):
        out = self.root / "signoff-report.json"
        envelope = {"status": "drifted", "fresh": json.loads(self.offline.read_text())}
        result = self.invoke("--check-latest", "--out", out, broker="http://broker.invalid",
                             check_path=self.report, envelope=envelope, check_rc=3)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("artifact_unavailable", result.stderr)
        self.assertEqual(grading_passes(result), (1, 0))
        self.assertFalse(out.exists())

    def test_broker_render_rejects_unavailable_evidence_before_writing(self):
        out = self.root / "signoff-report.json"

        def render(report):
            return run_wrapper(None, 0, render_rc=3, args=("--out", out),
                               script=self.script, broker="http://broker.invalid",
                               render_report=report.read_text())

        # Both are klt exit 3. Only the first has a real DRC verdict.
        graded = render(self.report)
        self.assertEqual(graded.returncode, 0, graded.stderr)
        self.assertEqual(out.read_bytes(), self.report.read_bytes())
        unavailable = render(self.offline)
        self.assertEqual(unavailable.returncode, 1, unavailable.stderr)
        self.assertIn("artifact_unavailable", unavailable.stderr)
        self.assertEqual(out.read_bytes(), self.report.read_bytes())

    def test_an_edited_verdict_or_verification_field_fails(self):
        """The offline grading cannot see the bytes, so every field that says
        klt verified them is checked in the report of record itself."""
        original = self.report.read_text()

        def edit(change):
            report = json.loads(original)
            change(*report["items"][:2])
            self.write(self.report.relative_to(self.root), report)
            self.git_add()

        for change, diagnostic in [
            (lambda gds, drc: drc.pop("status"), "has no T1 verdict"),
            (lambda gds, drc: drc.update(status="met"), "has no T1 verdict"),
            (lambda gds, drc: drc.update(status="met", reason=None), "does not quote"),
            (lambda gds, drc: drc.update(graded_by_build=False), "is not `graded_by_build`"),
            (lambda gds, drc: drc.pop("graded_by_build"), "is not `graded_by_build`"),
            (lambda gds, drc: drc["detail"].update(content_hash_pin="stale"), "'stale', not 'verified'"),
            (lambda gds, drc: drc["detail"].pop("content_hash_pin"), "None, not 'verified'"),
            (lambda gds, drc: drc["detail"]["cited_evidence"].update(input_verified=False), "`input_verified`"),
            (lambda gds, drc: gds["citation"].update(input_verified=False), "`input_verified`"),
            (lambda gds, drc: gds["citation"]["artifact_binding"].update(input_verified=False), "`input_verified`"),
            (lambda gds, drc: gds["citation"]["artifact_binding"].pop("input_verified"), "`input_verified`"),
        ]:
            with self.subTest(diagnostic=diagnostic):
                edit(change)
                self.assert_rejected_in_both_modes(diagnostic)
        edit(lambda gds, drc: drc["detail"]["cited_evidence"].update(input_verified=None))  # as klt writes it
        self.assertEqual(self.invoke(broker="", check_path=self.offline).returncode, 0)

    def test_an_offline_gap_is_accepted_only_for_an_absent_broker(self):
        original = self.offline.read_text()
        for field, value, diagnostic in [
            ("problem", "invalid_manifest: manifest m.json entry 0: missing producer", "other than an absent broker"),
            ("problem", "broker_unreachable: timed out", "other than an absent broker"),
            ("problem", None, "other than an absent broker"),
            ("artifact", self.gds["uri"] + "0", "not for stored evidence the manifest cites there"),
        ]:
            with self.subTest(field=field, value=value):
                offline = json.loads(original)
                offline["items"][1]["detail"][field] = value
                self.write(self.offline.relative_to(self.root), offline)
                self.git_add()
                result = self.invoke(broker="", check_path=self.offline)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(diagnostic, result.stderr)
                self.assertEqual(result.signoff_calls, [])
                # Nor can such a companion be minted.
                out = self.root / "offline.json"
                minted = self.invoke("--no-broker", "--out", out, broker="", check_path=self.offline,
                                     render_report=self.offline.read_text())
                self.assertEqual(minted.returncode, 1, minted.stderr)
                self.assertFalse(out.exists())

    def test_a_manifest_klt_refuses_fails_even_with_a_regenerated_companion(self):
        for entry in (self.gds, self.drc):
            with self.subTest(entry=entry["name"]):
                entries = [{k: v for k, v in e.items() if e is not entry or k != "producer"}
                           for e in (self.gds, self.drc)]
                self.write(self.STORE_MANIFEST, {"schema_version": 1, "entries": entries})
                offline = json.loads(self.offline.read_text())
                for row in offline["items"][:2]:
                    row["detail"]["problem"] = "invalid_manifest: entry: missing producer"
                self.write(self.offline.relative_to(self.root), offline)
                self.git_add()
                for broker in ("", "http://broker.invalid"):
                    result = self.invoke(broker=broker, check_path=self.offline)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("`producer` must be an object", result.stderr)
                    self.assertEqual(result.signoff_calls, [])

    def test_a_large_layout_envelope_is_still_discovered(self):
        envelope = self.root / "manifests/evidence/layout-gds.json"
        envelope.write_text(envelope.read_text() + " " * (1 << 20))
        self.evidence.pop("3")
        self.write(self.BLOCK, {"block": "b", "kind": "digital", "evidence": self.evidence})
        for path in (self.report, self.offline):
            rows = json.loads(path.read_text())
            rows["items"][1] = _report([("3", "unmet", "no_evidence", None)])["items"][0]  # not cited now
            self.write(path, rows)
        self.git_add()
        result = self.invoke(broker="", check_path=self.offline)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_store_args(result)

    def test_an_unavailable_grade_fails_when_nothing_is_cited_by_uri(self):
        """Discovery can miss a citation; the report says what was not graded."""
        self.write(self.BLOCK, {"block": "b", "kind": "digital", "evidence": {"5": self.evidence["5"]}})
        shutil.copyfile(self.offline, self.report)
        self.git_add()
        out = self.root / "signoff-report.json"
        for broker in ("", "http://broker.invalid"):
            with self.subTest(broker=broker):
                result = self.invoke(broker=broker, check_path=self.report)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("item 2: artifact_unavailable", result.stderr)
                rendered = self.invoke("--out", out, broker=broker, check_path=self.report,
                                       render_report=self.offline.read_text())
                self.assertEqual(rendered.returncode, 1, rendered.stderr)
                self.assertFalse(out.exists())

    def test_a_cited_uri_no_manifest_names_fails_before_any_grading(self):
        self.evidence["3"]["file"] = "artifact:evidence/owner__repo/ab/" + "ab" * 32
        self.write(self.BLOCK, {"block": "b", "kind": "digital", "evidence": self.evidence})
        self.git_add()
        for broker in ("http://broker.invalid", ""):
            with self.subTest(broker=broker):
                result = self.invoke(broker=broker, check_path=self.report)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("no tracked manifest", result.stderr)
                self.assertEqual(result.signoff_calls, [])


class RequiredChecksTests(unittest.TestCase):
    """Ruleset 27340322 requires four status checks on `main`. Each must
    still be reported for pull requests and merge groups, and the two that
    grade evidence must not be skippable: GitHub counts a skipped required
    check as passed, so a skipped grade would read as success (issue #1140)."""

    REQUIRED = {
        ".github/workflows/ci.yml": [
            "evidence records (lint + append-only)",
            "klt signoff manifest re-run",
            "RTL cocotb benches (no PDK)",
        ],
        ".github/workflows/ratification-gate.yml": ["two-key gate (spec Status flips)"],
    }

    @staticmethod
    def jobs(text):
        """`{job name: job block}` for a workflow file, by indentation."""
        _, _, body = text.partition("\njobs:\n")
        blocks, current = {}, []
        for line in body.splitlines():
            if line.startswith("  ") and not line.startswith("   ") and line.rstrip().endswith(":"):
                current = []
                blocks[line.strip()[:-1]] = current
            current.append(line)
        named = {}
        for block in blocks.values():
            for line in block:
                if line.startswith("    name: "):
                    named[line[len("    name: "):].strip()] = "\n".join(block)
        return named

    def test_the_four_required_checks_report_on_pull_requests_and_merge_groups(self):
        for workflow, names in self.REQUIRED.items():
            text = (REPO_ROOT / workflow).read_text(encoding="utf-8")
            triggers = text.partition("\non:\n")[2].partition("\n\n")[0]
            for event in ("pull_request:", "merge_group:"):
                self.assertIn(f"  {event}", triggers, f"{workflow} no longer runs on {event}")
            jobs = self.jobs(text)
            for name in names:
                self.assertIn(name, jobs, f"{workflow} lost the required check {name!r}")

    def test_the_grading_jobs_cannot_be_skipped(self):
        jobs = self.jobs((REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
        for name in ("evidence records (lint + append-only)", "klt signoff manifest re-run"):
            block = jobs[name]
            self.assertNotIn("\n    if:", block, f"{name!r} must run unconditionally")
            self.assertNotIn("continue-on-error", block, f"{name!r} must fail when a step fails")
        signoff = jobs["klt signoff manifest re-run"]
        self.assertIn("scripts/signoff-report.sh --check-latest", signoff)
        # The aggregate bench check runs even when a shard failed, and fails then.
        benches = jobs["RTL cocotb benches (no PDK)"]
        self.assertIn("if: ${{ always() }}", benches)
        self.assertIn('[ "$RESULT" = success ]', benches)


class TrackedEvidenceInvocationTests(unittest.TestCase):
    def test_tracked_evidence_is_graded_with_the_unchanged_invocation(self):
        """The current manifest cites tracked files only: no store manifest
        is passed and the broker setting is left alone, with or without one."""
        for broker in ("http://broker.invalid", ""):
            with self.subTest(broker=broker):
                res = run_wrapper({"status": "match", "fresh": FRESH_REPORT}, 0, broker=broker)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(len(res.signoff_calls), 1)
                argv = res.signoff_calls[0]
                self.assertEqual(argv[:6], ["signoff", "--manifest",
                                            "manifests/sg13cmos5l-protocol-emulator.json",
                                            "--format", "json", "--check"])
                self.assertEqual(len(argv), 7)
                self.assertNotIn("store-held evidence", res.stderr)
                self.assertEqual(res.broker_seen, [bool(broker)])


if __name__ == "__main__":
    unittest.main()
