#!/usr/bin/env python3
"""Self-test for scripts/check_lint_inventory.py (issue #296): runs it against a
temporary git repo. Standard library only."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "check_lint_inventory.py"
LAST = "python3 scripts/check_ratification_gate.py --base-ref origin/main"
FW = "python3 firmware/tools/check_firmware.py"
DS = "python3 scripts/check_datasheet.py"


def make_repo(d, manifest, exempt, files):
    root = Path(d)
    files = dict(files)
    files["scripts/lint-manifest.txt"] = manifest
    files["scripts/lint-self-test-exemptions.txt"] = exempt
    for p, t in files.items():
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_text(t)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    return root


def run(root):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(root)],
                          capture_output=True, text=True)


BASE = {"scripts/test_run_lint.py": "", "scripts/check_ratification_gate.py": "",
        "firmware/tools/check_firmware.py": "", "scripts/check_datasheet.py": ""}
MAN = "python3 scripts/test_run_lint.py\n"
GOOD = MAN + FW + "\n" + DS + "\n" + LAST + "\n"


class T(unittest.TestCase):
    def test_pass(self):
        with tempfile.TemporaryDirectory() as d:
            r = run(make_repo(d, GOOD, "", BASE))
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_unwired_stdlib_fails_but_cocotb_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            files = dict(BASE, **{"v/test_new.py": "import unittest\n",
                                  "v/test_bench.py": "import cocotb\n"})
            r = run(make_repo(d, GOOD, "", files))
            self.assertEqual(r.returncode, 1)
            self.assertIn("v/test_new.py", r.stderr)
            self.assertNotIn("test_bench", r.stderr)

    def test_vendored_anvil_selftests_are_ignored_but_lookalikes_are_not(self):
        with tempfile.TemporaryDirectory() as d:
            files = dict(BASE, **{".anvil/skills/x/tests/test_x.py": "import unittest\n"})
            r = run(make_repo(d, GOOD, "", files))
            self.assertEqual(r.returncode, 0, r.stderr)
        with tempfile.TemporaryDirectory() as d:
            files = dict(BASE, **{"v/.anvil/test_x.py": "import unittest\n"})
            r = run(make_repo(d, GOOD, "", files))
            self.assertEqual(r.returncode, 1)
            self.assertIn("v/.anvil/test_x.py", r.stderr)

    def test_exemption_needs_reason(self):
        with tempfile.TemporaryDirectory() as d:
            files = dict(BASE, **{"v/test_new.py": ""})
            r = run(make_repo(d, GOOD, "v/test_new.py ::\n", files))
            self.assertEqual(r.returncode, 1)
            r = run(make_repo(d, GOOD, "v/test_new.py :: why\n", files))
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_required_command_removed_fails_and_names_it(self):
        for dropped, kept in ((FW, DS), (DS, FW)):
            with self.subTest(dropped=dropped), tempfile.TemporaryDirectory() as d:
                r = run(make_repo(d, MAN + kept + "\n" + LAST + "\n", "", BASE))
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(f"FAIL manifest does not run required command {dropped.split()[1]}",
                              r.stderr)
                self.assertNotIn(kept.split()[1], r.stderr)
                self.assertNotIn("missing file", r.stderr)

    def test_required_command_in_comment_or_other_command_does_not_count(self):
        script = DS.split()[1]
        for line in ("# " + DS, "python3 scripts/check_other.py " + script):
            with self.subTest(line=line), tempfile.TemporaryDirectory() as d:
                files = dict(BASE, **{"scripts/check_other.py": ""})
                r = run(make_repo(d, MAN + FW + "\n" + line + "\n" + LAST + "\n", "", files))
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(f"FAIL manifest does not run required command {script}", r.stderr)
                self.assertNotIn("missing file", r.stderr)


class InvokedScripts(unittest.TestCase):
    def test_only_the_script_a_python_command_is_pointed_at(self):
        sys.path.insert(0, str(HERE))
        import check_lint_inventory as inv
        self.assertEqual(
            inv.invoked_scripts(["python3 a.py b.py", "cat b.py", "python3 -m c",
                                 "./venv/bin/python3.12 d.py --x", "echo"]),
            {"a.py", "d.py"})


if __name__ == "__main__":
    unittest.main()
