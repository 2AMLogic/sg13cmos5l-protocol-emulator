#!/usr/bin/env python3
"""Self-test for scripts/check_evidence_hostnames.py.

Each case builds a throwaway git repository, so nothing here depends on the
state of this one. The report carrying a run-host name is assembled at run
time: a literal one in this file would make the file fail the very check it
tests (this file is itself "new" while the change is uncommitted).

Run: python3 scripts/test_check_evidence_hostnames.py
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_evidence_hostnames as ceh  # noqa: E402

XML = "verification/records/demo/artifacts/20270101-000000-abcdef0/results_icarus.xml"
# A run-host name no real machine has, never written whole in this file.
HOST = "dispatch-" + "box-7"


def attribute(value: str) -> str:
    """The testsuite attribute as cocotb writes it, with `value`."""
    return "hostname=" + json.dumps(value)


def junit(attr: str) -> str:
    """A cocotb-style JUnit report whose testsuite (line 3) carries `attr`
    (`""` for none)."""
    return (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<testsuites name="cocotb tests">\n'
        f'<testsuite name="test_demo" tests="2" failures="0" {attr}>\n'
        '<testcase classname="test_demo" name="test_a" time="0.010" />\n'
        "</testsuite>\n</testsuites>\n"
    )


CLEAN = junit(attribute(""))
SINGLE_QUOTED_CLEAN = junit("hostname=" + repr(""))


class EvidenceHostnameCheck(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        self.git("init", "-q", "-b", "main")
        self.write("base.txt", "base\n")
        self.commit()
        self.base = self.git("rev-parse", "HEAD").strip()
        self.git("update-ref", "refs/remotes/origin/main", self.base)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
             "-c", "commit.gpgsign=false", *args],
            check=True, capture_output=True, text=True,
        ).stdout

    def write(self, rel: str, text: str) -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, message: str = "c") -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def run_main(self, *args: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = ceh.main(["--repo", str(self.repo), *args])
            except SystemExit as exc:  # argparse's usage error: the process exits 2
                code = exc.code
        return code, out.getvalue() + err.getvalue()

    # --- negative cases: the check must fail -------------------------------

    def test_new_report_with_a_hostname_fails_without_echoing_it(self) -> None:
        self.write(XML, junit(attribute(HOST)))
        self.commit()
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(f"{XML}: line 3", output)
        self.assertNotIn(HOST, output)

    def test_changed_report_with_a_hostname_fails(self) -> None:
        self.write(XML, CLEAN)
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write(XML, junit(attribute(HOST)))
        self.commit()
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(f"{XML}: line 3", output)

    def test_uncommitted_change_with_a_hostname_fails(self) -> None:
        self.write(XML, CLEAN)
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write(XML, junit(attribute(HOST)))
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(f"{XML}: line 3", output)

    def test_untracked_report_with_a_hostname_fails(self) -> None:
        self.write(XML, junit(attribute(HOST)))
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(f"{XML}: line 3", output)

    def test_record_quoting_a_tag_with_a_hostname_fails(self) -> None:
        rec = "verification/records/demo/records/20270101-000000-abcdef0.md"
        self.write(rec, "# Record\n\nThe run wrote " + junit(attribute(HOST)).splitlines()[2] + "\n")
        self.commit()
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(f"{rec}: line 3", output)

    def test_quoted_greater_than_preserves_tag_context(self) -> None:
        report = junit(attribute(HOST)).replace('name="test_demo"', 'name="pulse > 0"')
        record = "verification/records/demo/records/quoted.md"
        self.write(XML, report)
        self.write(record, "# Record\n\n```xml\n" + report.splitlines()[2] + "\n```\n")
        code, output = self.run_main("--require-base", "--base-sha", self.base)
        self.assertEqual(code, 1)
        self.assertIn(f"{XML}: line 3", output)
        self.assertIn(f"{record}: line 4", output)
        self.assertNotIn(HOST, output)

    def test_attribute_examples_in_comments_cdata_and_values_pass(self) -> None:
        tag = "<testsuite " + attribute(HOST) + ">"
        report = junit(attribute("")).replace(
            '<testsuite name="test_demo"',
            "<testsuite name='example " + attribute(HOST) + "'",
        ).replace("</testsuite>", f"<!-- {tag} --><system-out><![CDATA[{tag}]]></system-out></testsuite>")
        self.write(XML, report)
        self.assertEqual(self.run_main()[0], 0)

    def test_single_quoted_hostname_fails(self) -> None:
        self.write(XML, junit("hostname=" + repr(HOST)))
        self.commit()
        self.assertEqual(self.run_main()[0], 1)

    def test_whitespace_only_hostname_fails(self) -> None:
        self.write(XML, junit(attribute(" ")))
        self.commit()
        self.assertEqual(self.run_main()[0], 1)

    def test_attribute_on_its_own_line_reports_that_line(self) -> None:
        self.write(XML, "<testsuite\n   name='t'\n   " + attribute(HOST) + ">\n</testsuite>\n")
        self.commit()
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(f"{XML}: line 3", output)

    def test_several_offending_files_are_all_listed(self) -> None:
        self.write(XML, junit(attribute(HOST)))
        self.write("docs/run.txt", junit(attribute(HOST)))
        self.commit()
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(XML, output)
        self.assertIn("docs/run.txt", output)

    def test_base_sha_is_used_directly_even_after_the_base_ref_advanced(self) -> None:
        # A push to main: by the time the job runs origin/main is HEAD, so a
        # merge-base diff is empty; the pre-push commit still sees the change.
        self.write(XML, junit(attribute(HOST)))
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        code, output = self.run_main()
        self.assertEqual(code, 0)
        code, output = self.run_main("--base-sha", self.base)
        self.assertEqual(code, 1)
        self.assertIn(f"{XML}: line 3", output)

    def test_unresolvable_base_fails_under_require_base(self) -> None:
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        code, output = self.run_main("--require-base")
        self.assertEqual(code, 1)
        self.assertIn("origin/main", output)
        code, output = self.run_main("--base-sha", "f" * 40, "--require-base")
        self.assertEqual(code, 1)
        self.assertIn("f" * 40, output)

    def test_bad_git_invocation_is_an_error_not_a_pass(self) -> None:
        self.assertEqual(self.run_main("--base-sha", "--output=/dev/null")[0], 2)

    def test_corrupt_index_fails_the_scan(self) -> None:
        (self.repo / ".git/index").write_bytes(b"invalid index")
        code, output = self.run_main("--base-sha", self.base)
        self.assertEqual(code, 2)
        self.assertIn("git diff", output)

    def test_untracked_path_enumeration_failure_fails_the_scan(self) -> None:
        run = subprocess.run

        def run_git(args, **kwargs):
            if "ls-files" in args:
                return subprocess.CompletedProcess(args, 128, b"", HOST.encode())
            return run(args, **kwargs)

        with patch("check_evidence_hostnames.subprocess.run", side_effect=run_git):
            code, output = self.run_main("--base-sha", self.base)
        self.assertEqual(code, 2)
        self.assertIn("git ls-files", output)
        self.assertNotIn(HOST, output)

    def test_report_read_error_fails_without_echoing_contents(self) -> None:
        self.write(XML, junit(attribute(HOST)))
        with patch.object(Path, "read_bytes", side_effect=PermissionError(13, "Permission denied")):
            code, output = self.run_main("--require-base", "--base-sha", self.base)
        self.assertEqual(code, 2)
        self.assertIn(XML, output)
        self.assertNotIn(HOST, output)

    # --- positive cases: the check must pass -------------------------------

    def test_unchanged_baseline_with_hostnames_passes(self) -> None:
        self.write(XML, junit(attribute(HOST)))
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write("verification/records/demo/records/20270102-000000-abcdef0.md", "# Record\n")
        self.commit()
        code, output = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("OK", output)
        self.assertNotIn(XML, output)

    def test_new_report_with_an_empty_hostname_passes(self) -> None:
        self.write(XML, CLEAN)
        self.commit()
        code, output = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("OK", output)

    def test_single_quoted_empty_hostname_passes(self) -> None:
        self.write(XML, SINGLE_QUOTED_CLEAN)
        self.commit()
        self.assertEqual(self.run_main()[0], 0)

    def test_report_without_a_hostname_attribute_passes(self) -> None:
        self.write(XML, junit(""))
        self.commit()
        self.assertEqual(self.run_main()[0], 0)

    def test_unresolvable_base_skips_without_require_base(self) -> None:
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        code, output = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("SKIP", output)

    def test_vendored_tooling_is_not_scanned(self) -> None:
        for d in (".loom", ".claude", ".agents"):
            self.write(f"{d}/docs/example.xml", junit(attribute(HOST)))
        self.commit()
        self.assertEqual(self.run_main()[0], 0)

    def test_binary_file_is_skipped(self) -> None:
        path = self.repo / XML
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x00\x00" + junit(attribute(HOST)).encode("utf-8"))
        self.commit()
        self.assertEqual(self.run_main()[0], 0)

    def test_deleted_file_is_not_reported(self) -> None:
        self.write(XML, junit(attribute(HOST)))
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        (self.repo / XML).unlink()
        self.assertEqual(self.run_main()[0], 0)

    def test_occurrences_that_are_not_an_attribute_pass(self) -> None:
        self.write("flow/run.sh", 'host="$(hostname)"\nHOSTNAME="box"\nexport HOSTNAME\n')
        self.write("tool.py", "connect(" + attribute(HOST) + ")\n")
        self.write("notes.md", "The testsuite element's " + "host" + "name attribute is blanked.\n")
        self.write("config.ini", "[runner]\n" + attribute(HOST) + "\n")
        self.commit()
        self.assertEqual(self.run_main()[0], 0)

    def test_clean_tree_passes(self) -> None:
        code, output = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("0 file(s)", output)


if __name__ == "__main__":
    unittest.main(verbosity=1)
