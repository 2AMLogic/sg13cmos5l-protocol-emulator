#!/usr/bin/env python3
"""Self-test for scripts/signoff-report.sh --check-latest's reporting of the
optional doc_drift / doc_drift_fields check-envelope keys (issue #502), its
reuse of the check envelope's `fresh` report as the render -- one grading
pass (issue #779) -- and --diff-vs baseline selection and output protection
(issue #403). Drives the shell entry point with a fixture klt whose
responses are scripted per case and which logs every `klt signoff` argv, so
a test can count grading passes; the repo's own latest committed
signoff-baseline record supplies the --check target (the fixture ignores
it). Also checks the committed testbench attestation's release provenance
and the selected baseline's characterization and testbench evidence.
Standard library only.
"""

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
                script=SCRIPT, check_path=""):
    """Run the signoff wrapper against a scripted klt.

    `envelope` is what the fixture's --check prints; None prints nothing
    (a klt that reports its failure on stderr only). The result is the
    completed process with one attribute added, `signoff_calls`: the argv
    of every `klt signoff` grading invocation, in order.
    """
    with tempfile.TemporaryDirectory() as d:
        klt = Path(d) / "klt-fixture"
        klt.write_text(FIXTURE_KLT)
        klt.chmod(0o755)
        log = Path(d) / "signoff-calls.jsonl"
        env = dict(
            os.environ,
            KLT_BIN=str(klt),
            KLT_FIXTURE_LOG=str(log),
            KLT_FIXTURE_CHECK_STDOUT="" if envelope is None else json.dumps(envelope),
            KLT_FIXTURE_CHECK_RC=str(check_rc),
            KLT_FIXTURE_CHECK_PATH=str(check_path),
            KLT_FIXTURE_RENDER_STDOUT=RENDER_REPORT,
            KLT_FIXTURE_RENDER_RC=str(render_rc),
        )
        res = subprocess.run(
            [str(script), *map(str, args)],
            cwd=str(REPO_ROOT), env=env, capture_output=True,
            text=True, timeout=300)
        res.signoff_calls = (
            [json.loads(line) for line in log.read_text().splitlines()]
            if log.exists() else [])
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
        citation = self._latest_t1_item(9)["citation"]
        binding = citation["artifact_binding"]
        for field in ("check_count", "passed_count"):
            with self.subTest(field=field):
                self.assertEqual(binding["attestation"][field], self.envelope["attestation"][field])
        with self.subTest(field="summary"):
            self.assertEqual(binding["summary"], self.envelope["summary"])
        for name, source in (("citation", citation), ("artifact_binding", binding)):
            with self.subTest(field=f"{name}.content_hash"):
                self.assertEqual(source["content_hash"], self.evidence["9"]["content_hash"])

    def test_testbench_attestation_covers_merged_inventory(self):
        # Two branches can have equal totals while checking different files.
        inventory = json.loads((REPO_ROOT / self.envelope["source"]).read_text(encoding="utf-8"))
        attestation = self.envelope["attestation"]
        checks = attestation["checks"]
        for kind, field in (("present", "path"), ("dependency_binding", "testbench")):
            with self.subTest(check=kind):
                self.assertCountEqual(
                    [row[field] for row in checks if row["check"] == kind],
                    inventory["testbenches"],
                )
        self.assertEqual(attestation["check_count"], len(checks))
        self.assertEqual(attestation["passed_count"], sum(row["passed"] for row in checks))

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


if __name__ == "__main__":
    unittest.main()
