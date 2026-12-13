#!/usr/bin/env python3
"""Self-test for `scripts/check_test_results.py`.

`npm run test` (half of `npm run check:ci`, this repo's own build gate) is
only as trustworthy as this script's ability to tell a passing cocotb run
from a failing one -- exactly the property the line it replaced
(`! grep -q failure results.xml`) never had, in either direction (see the
script's own docstring and the issue it closes). Each fixture case below is
one required distinction from the issue's minimum test list: a genuine
failure, a genuine pass, and a missing file -- plus the fail-closed cases
from issue #215: a zero summary attribute contradicting a nested
failure/error, a zero-test or fully skipped run, and a negative counter.

Method (the same shape as `verification/test_check_records.py` and
`scripts/test_check_ratification_gate.py`): write a fixture `results.xml` to
a temp dir and run the *real* shipped script as a subprocess against it.
Nothing is monkeypatched or mocked.

Zero dependencies beyond the Python 3 standard library.

Usage:
    python3 scripts/test_check_test_results.py
Exit codes: 0 all cases behave as specified, 1 at least one did not.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from functools import partial
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
CHECKER = SCRIPT_DIR / "check_test_results.py"

# --------------------------------------------------------------- fixture XML

#: A wholly passing run, cocotb 2.1.0+ shape: the summary attributes are
#: present on <testsuite> and both read zero.
PASSING_ATTRIBUTE_SHAPE = """<testsuites name="results">
  <testsuite name="all" package="all" tests="1" failures="0" errors="0" skipped="0">
    <testcase name="test_project" classname="test" time="0.01" />
  </testsuite>
</testsuites>
"""

#: A failing run, cocotb 2.1.0+ shape: failures="1" is the exact attribute
#: name substring-matched (wrongly) by the line this script replaces.
FAILING_ATTRIBUTE_SHAPE = """<testsuites name="results">
  <testsuite name="all" package="all" tests="1" failures="1" errors="0" skipped="0">
    <testcase name="test_project" classname="test" time="0.01">
      <failure error_type="AssertionError" error_msg="boom" />
    </testcase>
  </testsuite>
</testsuites>
"""

#: A wholly passing run, cocotb 2.0.1 shape (this repo's pinned version, per
#: `test/requirements.txt`): no failures=/errors= summary attribute at all.
PASSING_NO_ATTRIBUTE_SHAPE = """<testsuites name="results">
  <testsuite name="all" package="all">
    <property name="random_seed" value="123" />
    <testcase name="test_project" classname="test" file="test.py" lineno="24" time="0.01" />
  </testsuite>
</testsuites>
"""

#: A failing run, cocotb 2.0.1 shape: no summary attribute, but the failing
#: <testcase> carries a nested <failure> element -- the actual live signal
#: this repo's pinned cocotb writes today (verified against a real run).
FAILING_NO_ATTRIBUTE_SHAPE = """<testsuites name="results">
  <testsuite name="all" package="all">
    <testcase name="test_project" classname="test" time="0.01" />
    <testcase name="test_force_failure" classname="test" time="0.02">
      <failure error_type="AssertionError" error_msg="forced failure" />
    </testcase>
  </testsuite>
</testsuites>
"""

#: An errors="…" (not failures) count must also fail -- errors and failures
#: are independent JUnit fields, both gate the run.
ERROR_ONLY_SHAPE = """<testsuites name="results">
  <testsuite name="all" package="all" tests="1" failures="0" errors="1" skipped="0">
    <testcase name="test_project" classname="test" time="0.01">
      <error error_type="SimulatorCrash" error_msg="boom" />
    </testcase>
  </testsuite>
</testsuites>
"""

#: Two <testsuite> elements: only the second has a failure. The check must
#: look at every testsuite, not just the first.
MULTI_SUITE_ONE_FAILS = """<testsuites name="results">
  <testsuite name="all" tests="1" failures="0" errors="0">
    <testcase name="a" classname="test" time="0.01" />
  </testsuite>
  <testsuite name="other" tests="1" failures="1" errors="0">
    <testcase name="b" classname="test" time="0.01">
      <failure error_type="AssertionError" error_msg="boom" />
    </testcase>
  </testsuite>
</testsuites>
"""

TRUNCATED_XML = """<testsuites name="results">
  <testsuite name="all" package="all" tests="1" failures="0" errors="0">
    <testcase name="test_project" classname="test" time="0.01" />
"""

EMPTY_TESTSUITES = """<testsuites name="results">
</testsuites>
"""

#: Contradictory summary: errors="0" on the suite, but the testcase carries a
#: nested <error>. The nested signal must not be hidden by the zero attribute.
CONTRADICTORY_ERRORS_ATTR = """<testsuite tests="1" failures="0" errors="0"><testcase name="crashed"><error message="crash"/></testcase></testsuite>
"""

#: Same contradiction on the failures axis.
CONTRADICTORY_FAILURES_ATTR = """<testsuites name="results">
  <testsuite name="all" tests="2" failures="0" errors="0" skipped="0">
    <testcase name="a" classname="test" time="0.01" />
    <testcase name="b" classname="test" time="0.01">
      <failure error_type="AssertionError" error_msg="boom" />
    </testcase>
  </testsuite>
</testsuites>
"""

#: A zero-test suite: all counters zero, no testcases. Nothing ran.
ZERO_TEST_SUITE = """<testsuite tests="0" failures="0" errors="0"/>
"""

#: Every testcase skipped: nothing was executed, so nothing was demonstrated.
ALL_SKIPPED = """<testsuites name="results">
  <testsuite name="all" tests="2" failures="0" errors="0" skipped="2">
    <testcase name="a" classname="test" time="0.0"><skipped /></testcase>
    <testcase name="b" classname="test" time="0.0"><skipped /></testcase>
  </testsuite>
</testsuites>
"""

#: A negative counter is malformed and must fail, not be summed into a total
#: that could cancel a real failure elsewhere.
NEGATIVE_FAILURES = """<testsuites name="results">
  <testsuite name="all" tests="1" failures="-1" errors="0">
    <testcase name="a" classname="test" time="0.01" />
  </testsuite>
</testsuites>
"""

NEGATIVE_TESTS = """<testsuites name="results">
  <testsuite name="all" tests="-1" failures="0" errors="0">
    <testcase name="a" classname="test" time="0.01" />
  </testsuite>
</testsuites>
"""

#: An empty auxiliary suite alongside a suite with an executed, passing case
#: (and one skipped case) is a legitimate pass.
MULTI_SUITE_WITH_EMPTY_AUXILIARY = """<testsuites name="results">
  <testsuite name="aux" tests="0" failures="0" errors="0" />
  <testsuite name="all" tests="2" failures="0" errors="0" skipped="1">
    <testcase name="a" classname="test" time="0.01" />
    <testcase name="b" classname="test" time="0.0"><skipped /></testcase>
  </testsuite>
</testsuites>
"""

SUMMARY_ONLY_FAILURE = """<testsuites name="results">
  <testsuite name="all" tests="1" failures="1" errors="0" skipped="0">
    <testcase name="test_project" classname="test" time="0.01" />
  </testsuite>
</testsuites>
"""

SUMMARY_ONLY_ERROR = """<testsuites name="results">
  <testsuite name="all" tests="1" failures="0" errors="1" skipped="0">
    <testcase name="test_project" classname="test" time="0.01" />
  </testsuite>
</testsuites>
"""


def _reset_xml(
    *,
    executed: int = 5,
    skipped: int = 0,
    failed_names: tuple[str, ...] = (),
    suite_failures: str = "0",
    suite_errors: str = "0",
) -> str:
    names = [
        "test_netlist_state_elements",
        "test_power_up_all_x",
        "test_power_up_random_seeds",
        "test_uninitialised_program_memory",
        "test_reselect",
        "test_extra_case",
    ]
    total = executed + skipped
    lines = [
        '<testsuites name="results">',
        (
            f'  <testsuite name="test_reset_power_up" tests="{total}" failures="{suite_failures}" '
            f'errors="{suite_errors}" skipped="{skipped}">'
        ),
    ]
    for i in range(total):
        name = names[i] if i < len(names) else f"test_case_{i}"
        if i >= executed:
            lines.append(f'    <testcase name="{name}" classname="test_reset_power_up" time="0.0"><skipped /></testcase>')
        elif name in failed_names:
            lines.append(
                f'    <testcase name="{name}" classname="test_reset_power_up" time="0.01">'
                f'<failure error_type="AssertionError" error_msg="failed {name}" /></testcase>'
            )
        else:
            lines.append(f'    <testcase name="{name}" classname="test_reset_power_up" time="0.01" />')
    lines.append("  </testsuite>")
    lines.append("</testsuites>")
    return "\n".join(lines) + "\n"


FIVE_EXECUTED_PASSING = _reset_xml(executed=5, skipped=0)
FOUR_EXECUTED_ONE_SKIPPED = _reset_xml(executed=4, skipped=1)
FIVE_SKIPPED = _reset_xml(executed=0, skipped=5)
FIVE_EXECUTED_ONE_SKIPPED = _reset_xml(executed=5, skipped=1)
FIVE_SUMMARY_ONLY_FAILURE = _reset_xml(executed=5, skipped=0, suite_failures="1")
FIVE_SUMMARY_ONLY_ERROR = _reset_xml(executed=5, skipped=0, suite_errors="1")
FIVE_ONE_FAILED = _reset_xml(executed=5, skipped=0, failed_names=("test_power_up_all_x",), suite_failures="1")
FIVE_NEGATIVE_FAILURES = _reset_xml(executed=5, skipped=0, suite_failures="-1")


def _invoke(*args: str, cwd: str | Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), *args],
        cwd=cwd, capture_output=True, text=True, check=False,
    )


def _run(results_xml: str | None) -> tuple[int, str]:
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "results.xml"
        if results_xml is not None:
            path.write_text(results_xml, encoding="utf-8")
        result = _invoke(str(path))
        return result.returncode, result.stdout + result.stderr


# --------------------------------------------------------------------- cases


XML_CASES = (
    # Case name, results.xml contents, exit code, required output substrings.
    ("case_passing_attribute_shape", PASSING_ATTRIBUTE_SHAPE, 0, ("PASS",)),
    ("case_failing_attribute_shape", FAILING_ATTRIBUTE_SHAPE, 1, ("FAIL", "failures=1")),
    # cocotb 2.0.1 reports failures only in nested testcase elements.
    ("case_passing_no_attribute_shape", PASSING_NO_ATTRIBUTE_SHAPE, 0, ("PASS",)),
    ("case_failing_no_attribute_shape", FAILING_NO_ATTRIBUTE_SHAPE, 1, ("FAIL", "failures=1")),
    ("case_error_only_shape", ERROR_ONLY_SHAPE, 1, ("FAIL", "errors=1")),
    ("case_multi_suite_one_fails", MULTI_SUITE_ONE_FAILS, 1, ("FAIL", "total: failures=1")),
    ("case_missing_file", None, 1, ("FAIL", "does not exist")),
    ("case_empty_file", "", 1, ("FAIL",)),
    ("case_truncated_xml", TRUNCATED_XML, 1, ("FAIL",)),
    ("case_no_testsuite_element", "<notjunit/>\n", 1, ("FAIL", "no <testsuite>")),
    ("case_empty_testsuites_root", EMPTY_TESTSUITES, 1, ("FAIL", "no <testsuite>")),
    # Issue #215: zero summary counters can hide nested errors or failures.
    ("case_contradictory_errors_attr_fails", CONTRADICTORY_ERRORS_ATTR, 1,
     ("FAIL", "total: failures=0 errors=1")),
    ("case_contradictory_failures_attr_fails", CONTRADICTORY_FAILURES_ATTR, 1,
     ("FAIL", "total: failures=1 errors=0")),
    ("case_zero_test_suite_fails", ZERO_TEST_SUITE, 1, ("FAIL", "no executed")),
    ("case_all_skipped_fails", ALL_SKIPPED, 1, ("FAIL", "no executed")),
    ("case_negative_failures_counter_fails", NEGATIVE_FAILURES, 1, ("FAIL", "negative")),
    ("case_negative_tests_counter_fails", NEGATIVE_TESTS, 1, ("FAIL", "negative")),
    ("case_multi_suite_with_empty_auxiliary_passes", MULTI_SUITE_WITH_EMPTY_AUXILIARY, 0,
     ("PASS", "executed=1")),
    ("case_summary_only_failure_fails", SUMMARY_ONLY_FAILURE, 1, ("FAIL", "failures=1")),
    ("case_summary_only_error_fails", SUMMARY_ONLY_ERROR, 1, ("FAIL", "errors=1")),
    ("case_four_executed_one_skipped_passes_without_count", FOUR_EXECUTED_ONE_SKIPPED, 0,
     ("PASS", "executed=4")),
)


def _check_xml_case(
    xml: str | None, expected_code: int, substrings: tuple[str, ...],
) -> tuple[bool, str]:
    code, out = _run(xml)
    return code == expected_code and all(s in out for s in substrings), out


def case_too_many_arguments_is_a_usage_error() -> tuple[bool, str]:
    """More than one positional argument is a usage error (exit 2), distinct
    from a check failure (exit 1)."""
    result = _invoke("/definitely/does/not/exist/results.xml", "extra-argument")
    return (result.returncode == 2), result.stdout + result.stderr


def case_default_path_resolves_to_repo_root() -> tuple[bool, str]:
    """No path argument resolves to `<repo root>/test/results.xml` -- not
    `<cwd>/test/results.xml` -- so the script behaves the same whether
    invoked from `npm run test` (cwd `test/`) or from the repo root."""
    repo_root = CHECKER.resolve().parent.parent
    result = _invoke(cwd=tempfile.gettempdir())
    expected_path = str(repo_root / "test" / "results.xml")
    return (expected_path in result.stdout), result.stdout + result.stderr


# ------------------------------------------- gds.yaml gl_test integration (#216)

GDS_WORKFLOW = SCRIPT_DIR.parent / ".github" / "workflows" / "gds.yaml"
GL_RESULTS_PATH = "test/results.xml"


def _gl_job_text() -> str:
    text = GDS_WORKFLOW.read_text(encoding="utf-8")
    start = text.index("\n  gl_test:")
    end = text.find("\n  viewer:", start)
    return text[start:end if end != -1 else len(text)]


def _run_in_workspace(results_xml: str | None) -> tuple[int, str]:
    """Run the exact workflow command (relative path, cwd = workspace root)."""
    with tempfile.TemporaryDirectory() as ws:
        (Path(ws) / "test").mkdir()
        if results_xml is not None:
            (Path(ws) / GL_RESULTS_PATH).write_text(results_xml, encoding="utf-8")
        result = _invoke(GL_RESULTS_PATH, cwd=ws)
        return result.returncode, result.stdout + result.stderr


def case_gl_workflow_path_matrix() -> tuple[bool, str]:
    """The workflow's exact invocation (relative test/results.xml) passes a
    good run and fails error-only, failure, contradictory, malformed, empty,
    all-skipped and missing results."""
    expect = (
        (PASSING_ATTRIBUTE_SHAPE, 0), (PASSING_NO_ATTRIBUTE_SHAPE, 0),
        (ERROR_ONLY_SHAPE, 1), (FAILING_ATTRIBUTE_SHAPE, 1),
        (CONTRADICTORY_ERRORS_ATTR, 1), (NEGATIVE_TESTS, 1),
        ("<testsuites><testsuite", 1), ("", 1), (ALL_SKIPPED, 1), (None, 1),
    )
    bad = []
    for xml, want in expect:
        code, out = _run_in_workspace(xml)
        if code != want:
            bad.append(f"want {want} got {code} for {xml!r}: {out}")
    return (not bad), "\n".join(bad)


def case_gl_workflow_stale_result_cannot_satisfy_gate() -> tuple[bool, str]:
    """A stale passing results.xml passes the checker (it cannot know), so the
    workflow must delete it before simulation; once deleted, the gate fails."""
    job = _gl_job_text()
    rm_at = job.find("rm -f test/results.xml")
    sim_at = job.find("tt-gds-action/gl_test@")
    if not (0 <= rm_at < sim_at):
        return False, "gl_test must `rm -f test/results.xml` before the action step"
    with tempfile.TemporaryDirectory() as ws:
        (Path(ws) / "test").mkdir()
        stale = Path(ws) / GL_RESULTS_PATH
        stale.write_text(PASSING_ATTRIBUTE_SHAPE, encoding="utf-8")
        stale.unlink()  # what the workflow's first step does
        result = _invoke(GL_RESULTS_PATH, cwd=ws)
    return (result.returncode == 1), result.stdout + result.stderr


def case_gl_workflow_step_conditions_preserve_sim_verdict() -> tuple[bool, str]:
    """Structural checks on the gl_test job text (no YAML dependency)."""
    job = _gl_job_text()
    problems = []
    if "continue-on-error" in job:
        problems.append("continue-on-error must not appear in gl_test")
    if "id: gl_sim" not in job:
        problems.append("simulation step needs `id: gl_sim`")
    if "check_test_results.py test/results.xml" not in job:
        problems.append("checker must be invoked with explicit test/results.xml")
    if "!cancelled()" not in job:
        problems.append("validation step must use !cancelled()")
    if "steps.gl_sim.outcome == 'success'" not in job or "steps.gl_sim.outcome == 'failure'" not in job:
        problems.append("validation must run on gl_sim success or failure only")
    if "always()" in job.split("Validate GL results")[1]:
        problems.append("validation must not use always() (would run when cancelled)")
    return (not problems), "; ".join(problems)


def case_expect_executed_flag() -> tuple[bool, str]:
    cases = (
        ("five_executed_passes", FIVE_EXECUTED_PASSING, "5", 0, ("PASS", "executed=5")),
        ("four_executed_one_skipped_fails", FOUR_EXECUTED_ONE_SKIPPED, "5", 1, ("FAIL", "executed=4")),
        ("five_skipped_fails", FIVE_SKIPPED, "5", 1, ("FAIL", "no executed")),
        ("summary_only_failure_fails", FIVE_SUMMARY_ONLY_FAILURE, "5", 1, ("FAIL", "failures=1")),
        ("one_failed_testcase_fails", FIVE_ONE_FAILED, "5", 1, ("FAIL", "failures=1")),
    )
    bad = []
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "results.xml"
        for name, xml, expected, want_rc, substrings in cases:
            path.write_text(xml, encoding="utf-8")
            res = _invoke("--expect-executed", expected, str(path))
            out = res.stdout + res.stderr
            if res.returncode != want_rc or not all(s in out for s in substrings):
                bad.append(f"{name}: want rc={want_rc} substrings={substrings}, got rc={res.returncode}: {out}")
        for invalid in ("0", "-1", "abc"):
            res = _invoke("--expect-executed", invalid, str(path))
            if res.returncode != 2:
                bad.append(f"invalid --expect-executed {invalid!r}: want rc=2, got rc={res.returncode}")
    return (not bad), "\n".join(bad)


FAKE_MAKE = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

plan = json.loads(Path(os.environ["FAKE_MAKE_PLAN"]).read_text(encoding="utf-8"))
cwd = Path.cwd()
args = {}
for tok in sys.argv[1:]:
    if "=" in tok:
        k, v = tok.split("=", 1)
        args[k] = v
mod = args.get("COCOTB_TEST_MODULES", "")
tag = cwd.parent.name if os.environ.get("FAKE_MAKE_MODE") == "firmware" else cwd.name
entry = plan.get(f"{tag}:{mod}") or plan.get(tag) or plan.get("default")
if entry is None:
    sys.stderr.write(f"no plan entry for tag={tag!r} mod={mod!r}\\n")
    sys.exit(99)
xml = entry.get("xml")
if xml is not None:
    (cwd / "results.xml").write_text(xml, encoding="utf-8")
summary_path = os.environ.get("RESET_POWER_UP_SUMMARY")
if summary_path and "bench_summary" in entry:
    Path(summary_path).write_text(json.dumps(entry["bench_summary"]), encoding="utf-8")
sys.exit(int(entry.get("rc", 0)))
"""

SYNTHETIC_STDCELL_V = """module sg13cmos5l_dfrbpq_1 (Q, D, CLK, RESET_B);
  output Q;
  input D, CLK, RESET_B;
  ihp_dff_r (Q, D, CLK, RESET_B);
endmodule
module sg13cmos5l_buf_1 (X, A);
  output X;
  input A;
  buf (X, A);
endmodule
"""

SYNTHETIC_FIRMWARE_NETLIST = """module tt_um_2amlogic_protocol_emulator (clk, rst_n, uio_oe);
 input clk;
 input rst_n;
 output [7:0] uio_oe;
 wire \\u_core.wait_cnt[0] ;
 sg13cmos5l_buf_1 u_wait (.X(uio_oe[0]), .A(\\u_core.wait_cnt[0] ));
 sg13cmos5l_buf_1 u_pad (.Y(uio_oe[3]), .A(clk));
endmodule
"""

SYNTHETIC_RESET_NETLIST = """module tt_um_2amlogic_protocol_emulator (input clk, input rst_n, output [7:0] uio_oe);
  wire \\u_core.uio_dir[0] ;
  wire \\u_core.rom_exit ;
  sg13cmos5l_dfrbpq_1 u_dir0 (.Q(\\u_core.uio_dir[0] ), .D(1'b0), .CLK(clk), .RESET_B(rst_n));
  sg13cmos5l_buf_1 u_rom (.X(uio_oe[0]), .A(\\u_core.rom_exit ));
endmodule
"""


def _write_exec(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _setup_runner_workspace(tmp: Path, runner_name: str, netlist_text: str) -> tuple[Path, Path, dict[str, str]]:
    repo = tmp / "repo"
    (repo / "flow").mkdir(parents=True)
    (repo / "scripts").mkdir()
    (repo / "verification").mkdir()
    shutil.copy2(REPO_ROOT / "flow" / runner_name, repo / "flow" / runner_name)
    shutil.copy2(CHECKER, repo / "scripts" / "check_test_results.py")
    if runner_name == "run-reset-power-up-gate-level.sh":
        shutil.copy2(REPO_ROOT / "verification" / "reset_coverage.py", repo / "verification" / "reset_coverage.py")
        (repo / "verification" / "reset_coverage_justifications.json").write_text(
            json.dumps({"justifications": []}), encoding="utf-8"
        )
    pdk_verilog = tmp / "pdk" / "ihp-sg13cmos5l" / "libs.ref" / "sg13cmos5l_stdcell" / "verilog"
    pdk_verilog.mkdir(parents=True)
    (pdk_verilog / "sg13cmos5l_stdcell.v").write_text(SYNTHETIC_STDCELL_V, encoding="utf-8")
    netlist = tmp / "netlist.v"
    netlist.write_text(netlist_text, encoding="utf-8")
    fake_bin = tmp / "bin"
    fake_bin.mkdir()
    _write_exec(fake_bin / "iverilog", "#!/bin/sh\nexit 0\n")
    _write_exec(fake_bin / "cocotb-config", "#!/bin/sh\nexit 0\n")
    _write_exec(fake_bin / "make", FAKE_MAKE)
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    env["PDK_ROOT"] = str(tmp / "pdk")
    env["FAKE_MAKE_PLAN"] = str(tmp / "plan.json")
    env["FAKE_MAKE_MODE"] = "firmware" if "firmware" in runner_name else "reset"
    return repo, netlist, env


def _run_firmware_runner(plan: dict) -> tuple[int, dict, str]:
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        repo, netlist, env = _setup_runner_workspace(tmp, "run-firmware-gate-level.sh", SYNTHETIC_FIRMWARE_NETLIST)
        (tmp / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        res = subprocess.run(
            ["bash", str(repo / "flow" / "run-firmware-gate-level.sh"), "--netlist", str(netlist)],
            cwd=repo, env=env, capture_output=True, text=True, check=False,
        )
        summary = json.loads((repo / "flow" / "firmware-gate-level" / "summary.json").read_text(encoding="utf-8"))
        return res.returncode, summary, res.stdout + res.stderr


def _run_reset_runner(plan: dict) -> tuple[int, dict, str]:
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        repo, netlist, env = _setup_runner_workspace(tmp, "run-reset-power-up-gate-level.sh", SYNTHETIC_RESET_NETLIST)
        (tmp / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        res = subprocess.run(
            ["bash", str(repo / "flow" / "run-reset-power-up-gate-level.sh"), "--netlist", str(netlist)],
            cwd=repo, env=env, capture_output=True, text=True, check=False,
        )
        summary = json.loads((repo / "flow" / "reset-power-up" / "summary.json").read_text(encoding="utf-8"))
        return res.returncode, summary, res.stdout + res.stderr


def case_firmware_runner_golden_and_negative_control_matrix() -> tuple[bool, str]:
    base_plan = {
        "pass": {"xml": PASSING_ATTRIBUTE_SHAPE, "rc": 0},
        "pass:test_firmware_spi": {"xml": PASSING_NO_ATTRIBUTE_SHAPE, "rc": 0},
        "mutant": {"xml": FAILING_NO_ATTRIBUTE_SHAPE, "rc": 2},
        "mutant-pad": {"xml": FAILING_ATTRIBUTE_SHAPE, "rc": 2},
    }
    rc, summary, out = _run_firmware_runner(base_plan)
    if rc != 0 or not all(r["as_required"] for r in summary["runs"]):
        return False, f"baseline firmware pass failed: rc={rc}, summary={summary}, out={out}"
    golden_uart = next(r for r in summary["runs"] if r["kind"] == "golden" and r["module"] == "test_firmware_uart")
    if golden_uart["result"] != "tests=1 failed=0 unparsed=0 rc=0":
        return False, f"unexpected golden summary format: {golden_uart}"
    mutant_uart = next(r for r in summary["runs"] if r["kind"] == "negative-control" and r["module"] == "test_firmware_uart")
    if mutant_uart["result"] != "tests=2 failed=1 unparsed=0 rc=2":
        return False, f"unexpected mutant summary format: {mutant_uart}"

    golden_rejects = (
        ("all_skipped", {"xml": ALL_SKIPPED, "rc": 0}),
        ("truncated_xml", {"xml": TRUNCATED_XML, "rc": 0}),
        ("missing_xml", {"xml": None, "rc": 0}),
        ("negative_failures", {"xml": NEGATIVE_FAILURES, "rc": 0}),
        ("summary_only_failure", {"xml": SUMMARY_ONLY_FAILURE, "rc": 0}),
        ("summary_only_error", {"xml": SUMMARY_ONLY_ERROR, "rc": 0}),
        ("failed_testcase_rc0", {"xml": FAILING_NO_ATTRIBUTE_SHAPE, "rc": 0}),
        ("contradictory_failures_attr", {"xml": CONTRADICTORY_FAILURES_ATTR, "rc": 0}),
        ("passing_xml_nonzero_rc", {"xml": PASSING_ATTRIBUTE_SHAPE, "rc": 2}),
    )
    bad = []
    for label, entry in golden_rejects:
        plan = dict(base_plan)
        plan["pass:test_firmware_uart"] = entry
        rc, summary, _ = _run_firmware_runner(plan)
        row = next(r for r in summary["runs"] if r["kind"] == "golden" and r["module"] == "test_firmware_uart")
        if rc == 0 or row["as_required"]:
            bad.append(f"firmware golden {label}: expected reject, got rc={rc}, row={row}")

    mutant_rejects = (
        ("mutant_zero_rc", {"xml": FAILING_NO_ATTRIBUTE_SHAPE, "rc": 0}),
        ("mutant_summary_only_no_failed_tc", {"xml": SUMMARY_ONLY_FAILURE, "rc": 2}),
        ("mutant_passing_xml", {"xml": PASSING_ATTRIBUTE_SHAPE, "rc": 2}),
        ("mutant_missing_xml", {"xml": None, "rc": 2}),
    )
    for label, entry in mutant_rejects:
        plan = dict(base_plan)
        plan["mutant:test_firmware_uart"] = entry
        rc, summary, _ = _run_firmware_runner(plan)
        row = next(r for r in summary["runs"] if r["kind"] == "negative-control" and r["module"] == "test_firmware_uart")
        if rc == 0 or row["as_required"]:
            bad.append(f"firmware {label}: expected reject, got rc={rc}, row={row}")
    return (not bad), "\n".join(bad)


def case_reset_runner_golden_and_negative_control_matrix() -> tuple[bool, str]:
    base_plan = {
        "golden": {"xml": FIVE_EXECUTED_PASSING, "rc": 0},
        "mutant-noreset": {
            "xml": _reset_xml(
                executed=5,
                failed_names=("test_power_up_all_x", "test_power_up_random_seeds"),
                suite_failures="2",
            ),
            "rc": 2,
            "bench_summary": {
                "failures": {
                    "test_power_up_all_x": "pin leaked X [row14-b]",
                    "test_power_up_random_seeds": "pin leaked random [row14-b]",
                }
            },
        },
        "mutant-romexit": {
            "xml": _reset_xml(
                executed=5,
                failed_names=("test_uninitialised_program_memory",),
                suite_failures="1",
            ),
            "rc": 2,
            "bench_summary": {
                "failures": {
                    "test_uninitialised_program_memory": "fetched from SRAM [row14-c]",
                }
            },
        },
    }
    rc, summary, out = _run_reset_runner(base_plan)
    if rc != 0 or not all(r["as_required"] for r in summary["runs"]):
        return False, f"baseline reset pass failed: rc={rc}, summary={summary}, out={out}"
    golden_row = next(r for r in summary["runs"] if r["kind"] == "golden" and r["name"] == "test_reset_power_up")
    if golden_row["detail"] != "tests=5 failed=0 unparsed=0 rc=0 failing=":
        return False, f"unexpected reset golden detail format: {golden_row}"
    noreset_row = next(r for r in summary["runs"] if r["name"].endswith("leaking to uio_oe"))
    if noreset_row["detail"] != "tests=5 failed=2 unparsed=0 rc=2 failing=test_power_up_all_x,test_power_up_random_seeds":
        return False, f"unexpected reset mutant detail format: {noreset_row}"

    golden_rejects = (
        ("five_skipped", {"xml": FIVE_SKIPPED, "rc": 0}),
        ("four_executed_one_skipped", {"xml": FOUR_EXECUTED_ONE_SKIPPED, "rc": 0}),
        ("five_executed_one_skipped", {"xml": FIVE_EXECUTED_ONE_SKIPPED, "rc": 0}),
        ("truncated_xml", {"xml": TRUNCATED_XML, "rc": 0}),
        ("missing_xml", {"xml": None, "rc": 0}),
        ("negative_failures", {"xml": FIVE_NEGATIVE_FAILURES, "rc": 0}),
        ("summary_only_failure", {"xml": FIVE_SUMMARY_ONLY_FAILURE, "rc": 0}),
        ("summary_only_error", {"xml": FIVE_SUMMARY_ONLY_ERROR, "rc": 0}),
        ("one_failed_testcase_rc0", {"xml": FIVE_ONE_FAILED, "rc": 0}),
        ("passing_xml_nonzero_rc", {"xml": FIVE_EXECUTED_PASSING, "rc": 2}),
    )
    bad = []
    for label, entry in golden_rejects:
        plan = dict(base_plan)
        plan["golden"] = entry
        rc, summary, _ = _run_reset_runner(plan)
        row = next(r for r in summary["runs"] if r["kind"] == "golden" and r["name"] == "test_reset_power_up")
        if rc == 0 or row["as_required"]:
            bad.append(f"reset golden {label}: expected reject, got rc={rc}, row={row}")

    plan_bad_msg = dict(base_plan)
    plan_bad_msg["mutant-noreset"] = {
        **base_plan["mutant-noreset"],
        "bench_summary": {"failures": {"test_power_up_all_x": "pin leaked X [row14-b]"}},
    }
    rc, summary, _ = _run_reset_runner(plan_bad_msg)
    row = next(r for r in summary["runs"] if r["name"].endswith("leaking to uio_oe"))
    if rc == 0 or row["as_required"]:
        bad.append(f"reset mutant-noreset missing second named failure: expected reject, got rc={rc}, row={row}")

    plan_wrong_clause = dict(base_plan)
    plan_wrong_clause["mutant-romexit"] = {
        **base_plan["mutant-romexit"],
        "bench_summary": {"failures": {"test_uninitialised_program_memory": "wrong clause [row14-b]"}},
    }
    rc, summary, _ = _run_reset_runner(plan_wrong_clause)
    row = next(r for r in summary["runs"] if r["name"].endswith("boot ROM bypassed at reset"))
    if rc == 0 or row["as_required"]:
        bad.append(f"reset mutant-romexit wrong clause: expected reject, got rc={rc}, row={row}")

    return (not bad), "\n".join(bad)


CLI_AND_WORKFLOW_CASES = (
    case_too_many_arguments_is_a_usage_error,
    case_default_path_resolves_to_repo_root,
    case_expect_executed_flag,
    case_gl_workflow_path_matrix,
    case_gl_workflow_stale_result_cannot_satisfy_gate,
    case_gl_workflow_step_conditions_preserve_sim_verdict,
    case_firmware_runner_golden_and_negative_control_matrix,
    case_reset_runner_golden_and_negative_control_matrix,
)


def main() -> int:
    if not CHECKER.exists():
        print(f"FATAL: {CHECKER} not found", file=sys.stderr)
        return 1

    cases = [
        (name, partial(_check_xml_case, xml, expected_code, substrings))
        for name, xml, expected_code, substrings in XML_CASES
    ]
    cases.extend((case.__name__, case) for case in CLI_AND_WORKFLOW_CASES)
    print(f"== check_test_results.py self-test ({len(cases)} cases) ==")
    failures = 0
    for name, case in cases:
        try:
            ok, detail = case()
        except Exception as exc:  # noqa: BLE001 -- report, don't abort the suite
            ok, detail = False, f"raised {type(exc).__name__}: {exc}"
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] {name}")
        if not ok:
            failures += 1
            print("        " + detail.replace("\n", "\n        "))

    print()
    if failures:
        print(f"FAIL: {failures}/{len(cases)} self-test case(s) did not behave as specified")
        return 1
    print(f"PASS: all {len(cases)} self-test cases behaved as specified")
    return 0


if __name__ == "__main__":
    sys.exit(main())
