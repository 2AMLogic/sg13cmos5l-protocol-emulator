#!/usr/bin/env python3
"""Self-test for the 10BASE-T transmit leg of the post-layout SDF suite
(issue #877), without a routed run.

Two layers, both runnable on any host with Python 3 and bash:

1. `flow/post_layout_eth_10bt.py` directly: the per-protocol alignment, the
   runtime registration into the pinned grader's registries (and that the
   pinned module, imported fresh, does not know `eth_10bt`), per-run grading
   (every way an eth run must fail on top of the pinned grader's own checks:
   the SDC's period or sample point instead of this protocol's, a skew doc
   for another corner, no pair, a pair without its timestamps, a maximum that
   is not the largest pair, the STA bound absent, the skew above the bound,
   a single-line transition inside the burst, a missing edge error), and
   aggregation (the limits and the clock override beside the SDC's
   alignment). Plus inventory checks against the committed bench, wrapper and
   runner, and the wrapper's STA bounds against the record they come from.

2. The real `flow/run-post-layout-sdf-eth-10bt.sh`, copied into a temporary
   repo root with the pinned runner beside it and a fake `klt` (`KLT_BIN`),
   over a synthetic `--from` artifact set: the pinned runner still runs the
   core suite once per corner at the SDC's alignment; eth_10bt then runs once
   per corner, serially, at this protocol's alignment with the corner
   exported; `--suite` / `--protocol` are refused; a failing cell (a
   not-annotated run, a report at the SDC's period, a report missing) fails
   the run while every corner still runs; the published JUnit report has its
   `hostname` blanked; a passed run without a report is fatal.

Zero dependencies beyond the Python 3 standard library.

Usage:
    python3 flow/test_post_layout_eth_10bt.py
Exit codes: 0 all cases pass, 1 otherwise.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

FLOW = Path(__file__).resolve().parent
REPO = FLOW.parent
sys.path.insert(0, str(FLOW))

import post_layout_protocols as pinned  # noqa: E402
import test_post_layout_protocols as base  # noqa: E402

#: Before `post_layout_eth_10bt` is imported: the pinned inventory does not
#: know this protocol, which is why the pinned self-test and the pinned
#: runner are untouched by it.
PINNED_KNOWS_ETH = "eth_10bt" in pinned.PROTOCOLS
PINNED_KNOWS_TD_SKEW = "td_skew" in pinned.MEASUREMENT_GRADERS

import post_layout_eth_10bt as eth  # noqa: E402

eth.register()

CORNERS = ("corner_a", "corner_b")
PERIOD_PS = 16666
SDC = (20.0, 4.0, 16.0)  # period, drive, sample (ns) of the synthetic SDC


def good_td_skew(corner):
    return {
        "units": {"time": "ps", "skew": "ps between paired TD+/TD- transitions"},
        "clock_period_ps": PERIOD_PS, "cycles_per_half_bit": 3, "half_bit_ps": 50000,
        "aligned": True, "corner": corner, "sta_bound_ps": 4310, "sta_record": "rec.md",
        "burst_start_ps": 1_000_000, "burst_end_ps": 1_400_000,
        "td_p_transitions": 7, "td_n_transitions": 7,
        "pairs": [{"edge_ps": 100_000 * (i + 1), "t_p_ps": 100_000 * (i + 1) + 1_500,
                   "t_n_ps": 100_000 * (i + 1) + 1_500 + 300 + i, "skew_ps": 300 + i}
                  for i in range(6)],
        "unpaired": [{"pin": "uio_out", "t_ps": 1_000_000, "edge_ps": 50_000},
                     {"pin": "uo_out", "t_ps": 1_400_000, "edge_ps": 1_398_500}],
        "oe_changes": [{"t_ps": 990_000, "level": 1, "edge_ps": 989_000}],
        "max_skew_ps": 305, "within_sta_bound": True,
        "edge_error_50ns_ps": {"td_p": 14, "td_n": 14},
        "edge_error_clock_ps": {"td_p": 0, "td_n": 0},
        "failures": [],
    }


def good_report(corner="corner_a"):
    return {
        "schema": "pe.sdf_protocol_report/1",
        "protocol": "eth_10bt",
        "bench_module": "test_multi_engine_eth_10bt",
        "alignment_ps": {"clock_period": PERIOD_PS, "drive_offset": 4000,
                         "sample_offset": PERIOD_PS - 4000, "observe_offset": PERIOD_PS - 4000},
        "captures": 10, "captured_cycles": 31_000,
        "pin_events": {
            "uo_out": {"count": 10, "zero_delay": 0, "min_delay_ps": 1480, "max_delay_ps": 1500},
            "uio_out": {"count": 10, "zero_delay": 0, "min_delay_ps": 1510, "max_delay_ps": 1650},
            "uio_oe": {"count": 1, "zero_delay": 0, "min_delay_ps": 1560, "max_delay_ps": 1560},
        },
        "contract_violation_count": 0, "contract_violations": [], "timing_controls": {},
        "measurements": {"eth_10bt_td_skew": good_td_skew(corner)},
    }


class RegistrationTests(unittest.TestCase):
    def test_the_pinned_inventory_does_not_know_eth_on_its_own(self):
        self.assertFalse(PINNED_KNOWS_ETH)
        self.assertFalse(PINNED_KNOWS_TD_SKEW)

    def test_register_extends_every_registry_once(self):
        self.assertEqual(pinned.PROTOCOLS["eth_10bt"], eth.SPEC)
        self.assertIs(pinned.MEASUREMENT_GRADERS["td_skew"], eth.grade_td_skew_measurement)
        self.assertEqual(pinned.select([]), ["uart_tx", "uart_rx", "spi", "i2c_sr", "eth_10bt"])
        before = pinned.DEFAULT_ORDER
        eth.register()
        self.assertIs(pinned.DEFAULT_ORDER, before)
        self.assertEqual(pinned.run_matrix(["a"], []), [("a", "uart_tx"), ("a", "uart_rx"), ("a", "spi"),
                                                       ("a", "i2c_sr"), ("a", "eth_10bt")])
        self.assertEqual(pinned.run_matrix(["a"], ["eth_10bt"]), [("a", "eth_10bt")])


class AlignmentTests(unittest.TestCase):
    def test_this_protocols_period_with_the_sdc_io_delays(self):
        got = eth.alignment(*SDC)
        self.assertEqual(got, {"period": 16.666, "drive": 4.0, "sample": 12.666})
        # whole ps: a cocotb Clock period must be; the sample point is the
        # period less the SDC's output delay, and the float repr is exact
        self.assertEqual(round(got["sample"] * 1000), PERIOD_PS - 4000)
        self.assertEqual(repr(got["sample"]), "12.666")
        self.assertEqual(eth.alignment(10.0, 2.0, 8.0), {"period": 16.666, "drive": 2.0, "sample": 14.666})

    def test_cli_prints_shell_assignments_and_guards_the_sdc(self):
        proc = subprocess.run(
            [sys.executable, str(FLOW / "post_layout_eth_10bt.py"), "alignment",
             "--period", "20.0", "--drive", "4.0", "--sample", "16.0"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "PE_ALIGN_CLK_PERIOD_NS=16.666\n"
                                      "PE_ALIGN_DRIVE_OFFSET_NS=4.0\n"
                                      "PE_ALIGN_SAMPLE_OFFSET_NS=12.666\n")
        proc = subprocess.run(
            [sys.executable, str(FLOW / "post_layout_eth_10bt.py"), "alignment",
             "--period", "20.0", "--drive", "16.0", "--sample", "4.0"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("0 <= drive < sample < period", proc.stderr)


class GradeTests(unittest.TestCase):
    def grade(self, envelope="good", rc=0, report="good", corner="corner_a", output_delay=4.0):
        env = base.good_envelope("eth_10bt") if envelope == "good" else envelope
        rep = good_report(corner) if report == "good" else report
        return eth.grade(corner, env, rc, rep, 12, output_delay)

    def assertFailsWith(self, entry, fragment):
        self.assertEqual(entry["verdict"], "fail")
        self.assertTrue(any(fragment in r for r in entry["reasons"]),
                        f"no reason containing {fragment!r} in {entry['reasons']}")

    def test_a_complete_run_passes_and_keeps_its_alignment(self):
        entry = self.grade()
        self.assertEqual(entry["verdict"], "pass", entry["reasons"])
        self.assertTrue(entry["sdf_annotated"])
        self.assertEqual(entry["alignment_ps"]["clock_period"], PERIOD_PS)
        self.assertEqual(entry["protocol"], "eth_10bt")
        self.assertEqual(entry["tests"], {name: "passed" for name in eth.SPEC["expected_tests"]})

    def test_the_pinned_graders_own_failures_still_apply(self):
        self.assertFailsWith(self.grade(rc=1), "klt exited 1")
        self.assertFailsWith(self.grade(envelope=None), "missing result")
        env = base.good_envelope("eth_10bt")
        env["environment"]["sdf"]["annotated"] = False
        self.assertFailsWith(self.grade(envelope=env), "environment.sdf.annotated")
        env = base.good_envelope("eth_10bt")
        env["tests"][-1]["status"] = "skipped"
        env["skipped_count"] = 1
        self.assertFailsWith(self.grade(envelope=env), "test_td_skew_and_edge_error_in_time_units skipped")
        rep = good_report()
        rep["captures"] = 9
        self.assertFailsWith(self.grade(report=rep), "9 capture(s), at least 10")
        rep = good_report()
        rep["contract_violation_count"] = 1
        self.assertFailsWith(self.grade(report=rep), "not before the observe point")

    def test_a_run_at_the_sdc_period_or_sample_point_is_not_this_protocol(self):
        rep = good_report()
        rep["alignment_ps"].update(clock_period=20000, sample_offset=16000)
        entry = self.grade(report=rep)
        self.assertFailsWith(entry, "this protocol's period is 16666 ps")
        rep = good_report()
        rep["alignment_ps"]["sample_offset"] = 16000
        self.assertFailsWith(self.grade(report=rep), "period less the SDC's 4.0 ns output delay is 12666 ps")
        # no output delay given: the sample point is not checked, the period still is
        self.assertEqual(self.grade(report=good_report(), output_delay=None)["verdict"], "pass")

    def test_the_skew_doc_must_name_its_corner(self):
        self.assertFailsWith(self.grade(report=good_report("corner_b")), "names corner 'corner_b', not 'corner_a'")

    def check_fails(self, mutate, fragment):
        rep = good_report()
        mutate(rep["measurements"]["eth_10bt_td_skew"])
        self.assertFailsWith(self.grade(report=rep), fragment)

    def test_skew_measurement_requirements(self):
        rep = good_report()
        del rep["measurements"]
        self.assertFailsWith(self.grade(report=rep), "measurement eth_10bt_td_skew missing")
        self.check_fails(lambda m: m.update(pairs=[]), "carries no TD+/TD- pair")
        self.check_fails(lambda m: m["pairs"][2].pop("edge_ps"), "pair 2 is missing ['edge_ps']")
        self.check_fails(lambda m: m.update(max_skew_ps=300), "is not the largest pair skew 305")
        self.check_fails(lambda m: m.pop("edge_error_50ns_ps"), "missing the per-line edge error")
        self.check_fails(lambda m: m["edge_error_clock_ps"].pop("td_n"), "missing the per-line edge error")
        self.check_fails(lambda m: m.update(sta_bound_ps=None), "names no STA skew bound")
        self.check_fails(lambda m: m.pop("within_sta_bound"),
                         "does not state whether the skew is within the STA bound")
        self.check_fails(lambda m: m.update(within_sta_bound=False), "disagrees with its own figures")

    def test_skew_above_the_sta_bound_is_a_finding_and_a_failure(self):
        def over(m):
            m["pairs"][3]["skew_ps"] = 4400
            m["max_skew_ps"] = 4400
            m["within_sta_bound"] = False
        self.check_fails(over, "FINDING: TD+/TD- skew 4400 ps is above the STA bound 4310 ps")

    def test_one_line_alone_inside_the_burst_and_wrapper_failures(self):
        def stray(m):
            m["unpaired"].insert(1, {"pin": "uo_out", "t_ps": 1_200_000, "edge_ps": 1_198_500})
        self.check_fails(stray, "1 transition(s) inside the burst moved one line alone")
        self.check_fails(lambda m: m.update(failures=["uio_oe[0] is not driven at the burst start"]),
                         "uio_oe[0] is not driven")

    def test_cli_grade_writes_the_entry_and_exits_1_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp) / "report.json"
            env = Path(tmp) / "envelope.json"
            rep.write_text(json.dumps(good_report()))
            env.write_text(json.dumps(base.good_envelope("eth_10bt")))
            out = Path(tmp) / "entry.json"
            cmd = [sys.executable, str(FLOW / "post_layout_eth_10bt.py"), "grade", "--corner", "corner_a",
                   "--envelope", str(env), "--rc", "0", "--report", str(rep), "--out", str(out)]
            proc = subprocess.run(cmd + ["--output-delay", "4.0"], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(out.read_text())["verdict"], "pass")
            proc = subprocess.run(cmd + ["--output-delay", "5.0"], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("the SDC's 5.0 ns output delay is 11666 ps", proc.stderr)


class AggregateTests(unittest.TestCase):
    ALIGN = {"clock_period_ns": 20.0, "drive_offset_ns": 4.0, "sample_offset_ns": 16.0}

    def entries(self, corners=CORNERS, bad=()):
        out = []
        for corner in corners:
            rc = 1 if (corner, "eth_10bt") in bad else 0
            out.append(eth.grade(corner, base.good_envelope("eth_10bt"), rc, good_report(corner), 9, 4.0))
        return out

    def test_all_pass(self):
        doc = eth.aggregate(self.entries(), CORNERS, self.ALIGN, [], [], [])
        self.assertEqual(doc["overall"], "pass")
        self.assertEqual(doc["matrix"], {"eth_10bt": {c: "pass" for c in CORNERS}})
        self.assertEqual(doc["protocols"], ["eth_10bt"])
        self.assertEqual(doc["protocol"], "eth_10bt")
        self.assertEqual(doc["clock_overrides"], {"eth_10bt": 16.666})
        self.assertEqual(doc["alignment"], self.ALIGN)
        self.assertIn("STA", doc["limitations"]["eth_10bt"]["sta_bound"])
        self.assertIn("no Tiny Tapeout mux", doc["limitations"]["eth_10bt"]["skew_scope"])
        self.assertIn("the period the layout is signed off at", doc["limitations"]["eth_10bt"]["clock"])
        self.assertEqual({r["alignment_ps"]["clock_period"] for r in doc["runs"]}, {PERIOD_PS})

    def test_one_failing_corner_fails_and_a_missing_one_too(self):
        doc = eth.aggregate(self.entries(bad={("corner_b", "eth_10bt")}), CORNERS, self.ALIGN, [], [], [])
        self.assertEqual(doc["overall"], "fail")
        self.assertEqual(doc["matrix"]["eth_10bt"], {"corner_a": "pass", "corner_b": "fail"})
        doc = eth.aggregate(self.entries()[:1], CORNERS, self.ALIGN, [], [], [])
        self.assertEqual(doc["overall"], "fail")
        self.assertEqual(doc["matrix"]["eth_10bt"]["corner_b"], "missing")


class InventoryTests(unittest.TestCase):
    def cocotb_tests(self, path):
        names = []
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.AsyncFunctionDef):
                for deco in node.decorator_list:
                    if "cocotb.test" in ast.unparse(deco):
                        names.append(node.name)
        return names

    def literal(self, path, name):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == name for t in node.targets):
                return ast.literal_eval(node.value)
        self.fail(f"{name} not assigned at module level in {path}")

    def test_wrapper_names_the_bench_and_covers_exactly_its_tests_and_its_own(self):
        spec = eth.SPEC
        bench = REPO / "verification" / f"{spec['bench_module']}.py"
        wrapper = REPO / "verification" / f"{spec['testbench_module']}.py"
        text = wrapper.read_text(encoding="utf-8")
        self.assertIn(f"import {spec['bench_module']} as bench", text)
        self.assertIn('PROTOCOL = "eth_10bt"', text)
        self.assertEqual(sorted(self.cocotb_tests(bench) + self.cocotb_tests(wrapper)),
                         sorted(spec["expected_tests"]))

    def test_the_period_is_the_benches_own_even_picosecond_clock(self):
        bench = REPO / "verification" / f"{eth.SPEC['bench_module']}.py"
        self.assertEqual(self.literal(bench, "CLK_PS"), round(eth.CLOCK_PERIOD_NS * 1000))
        self.assertEqual(self.literal(bench, "CLK_PS") % 2, 0)

    def test_wrapper_holds_the_records_sta_bounds_and_corner_variable(self):
        wrapper = REPO / "verification" / "sdf_protocol_eth_10bt.py"
        # the "Largest possible skew" column of record 20261228-203500-222e0d4
        self.assertEqual(self.literal(wrapper, "STA_SKEW_BOUND_PS"),
                         {"nom_slow_1p08V_125C": 4570, "nom_typ_1p20V_25C": 3490,
                          "nom_fast_1p32V_m40C": 3410})
        self.assertEqual(self.literal(wrapper, "ENV_CORNER"), "PE_SDF_CORNER")
        record = REPO / "verification/records/librelane-corner-timing/records/20261228-203500-222e0d4.md"
        self.assertIn("| `slow_1p08V_125C` | 2.86 to 7.22 | 2.65 to 4.94 | 4.57 |", record.read_text())
        self.assertIn("| `fast_1p32V_m40C` | 1.24 to 4.57 | 1.16 to 2.10 | 3.41 |", record.read_text())

    def test_runner_goes_through_the_pinned_runner_and_exports_the_corner(self):
        text = (FLOW / "run-post-layout-sdf-eth-10bt.sh").read_text(encoding="utf-8")
        self.assertIn('"${REPO_ROOT}/flow/run-post-layout-sdf.sh" "$@"', text)
        self.assertIn('PE_SDF_CORNER="$corner"', text)
        self.assertIn('PE_SDF_PROTOCOL_REPORT="$report"', text)
        self.assertIn('post_layout_eth_10bt.py', text)
        self.assertIn("results_report.py", text)

    def test_the_pinned_harness_files_are_not_touched_by_this_leg(self):
        # the reason this leg is a sibling runner: these are provenance
        # inputs of live records
        for name in ("run-post-layout-sdf.sh", "post_layout_protocols.py",
                     "test_post_layout_protocols.py", "run-firmware-gate-level.sh"):
            self.assertNotIn("eth_10bt", (FLOW / name).read_text(encoding="utf-8"), name)
        self.assertNotIn("eth_10bt", (REPO / "verification/sdf_protocol_alignment.py").read_text())
        self.assertNotIn("eth_10bt", (REPO / "verification/sdf_alignment.py").read_text())

    def test_results_file_is_gitignored_and_the_self_tests_are_linted(self):
        self.assertIn("flow/post-layout-sdf-eth-10bt-results.json",
                      (REPO / ".gitignore").read_text(encoding="utf-8").split())
        manifest = (REPO / "scripts/lint-manifest.txt").read_text(encoding="utf-8")
        for command in ("python3 flow/test_post_layout_eth_10bt.py",
                        "python3 verification/test_sdf_td_skew.py"):
            self.assertIn(command + "\n", manifest)


# The pinned fake klt, with the two things this leg adds to what a run
# carries: the corner the runner exported is the corner its skew doc names
# (PE_SDF_CORNER, as the real wrapper does), and every start is logged with
# that corner, so a runner that forgets to export it is caught.
_LOG_ANCHOR = '                        "request": req}) + "\\n")'
assert _LOG_ANCHOR in base.FAKE_KLT
FAKE_KLT = base.FAKE_KLT.replace(_LOG_ANCHOR, (
    '                        "corner_env": os.environ.get("PE_SDF_CORNER"),\n'
    '                        "request": req}) + "\\n")'))
_REPORT_ANCHOR = ('if report is not None and action != "no_report" and os.environ.get("PE_SDF_PROTOCOL_REPORT"):\n'
                  '    with open(os.environ["PE_SDF_PROTOCOL_REPORT"], "w") as h:\n'
                  '        json.dump(report, h)\n')
assert _REPORT_ANCHOR in FAKE_KLT
FAKE_KLT = FAKE_KLT.replace(_REPORT_ANCHOR, (
    'if report is not None and action != "no_report" and os.environ.get("PE_SDF_PROTOCOL_REPORT"):\n'
    '    if os.environ.get("PE_SDF_CORNER"):\n'
    '        for m in (report.get("measurements") or {}).values():\n'
    '            if isinstance(m, dict) and "corner" in m:\n'
    '                m["corner"] = os.environ["PE_SDF_CORNER"]\n'
    '    with open(os.environ["PE_SDF_PROTOCOL_REPORT"], "w") as h:\n'
    '        json.dump(report, h)\n'))

TOP, MACRO, HOSTNAME = base.TOP, base.MACRO, base.HOSTNAME


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pe877-"))
        self.root = self.tmp / "repo"
        (self.root / "flow").mkdir(parents=True)
        for name in ("run-post-layout-sdf-eth-10bt.sh", "run-post-layout-sdf.sh", "sram_output_delay.py", "_klt.sh",
                     "post_layout_protocols.py", "post_layout_eth_10bt.py"):
            shutil.copy2(FLOW / name, self.root / "flow" / name)
        (self.root / "verification").mkdir()
        for name in ("results_report.py", "_repo_utils.py"):
            shutil.copy2(REPO / "verification" / name, self.root / "verification" / name)
        (self.root / "verification" / "sdf_alignment.py").write_text("import test_bench\n")
        (self.root / "verification" / "test_bench.py").write_text("# fake\n")
        (self.root / "rtl" / "vendor").mkdir(parents=True)
        (self.root / "rtl" / "vendor" / f"{MACRO}.v").write_text(f"module {MACRO}(); endmodule\n")
        cells = self.tmp / "pdk" / "ihp-sg13cmos5l" / "libs.ref" / "sg13cmos5l_stdcell" / "verilog"
        cells.mkdir(parents=True)
        for name in ("sg13cmos5l_stdcell.v", "sg13cmos5l_udp.v"):
            (cells / name).write_text("// fake\n")
        art = self.tmp / "art"
        (art / "tt_submission").mkdir(parents=True)
        (art / "tt_submission" / f"{TOP}.v").write_text(textwrap.dedent(f"""\
            module {TOP}(input clk, output [7:0] uo_out);
              {MACRO} \\u_prog_mem.u_sram  (.A_CLK(clk));
            endmodule
            """))
        final = art / "GDS_logs" / "runs" / "r" / "final"
        for corner in CORNERS:
            (final / "sdf" / corner).mkdir(parents=True)
            (final / "sdf" / corner / f"{TOP}__{corner}.sdf").write_text(base.sdf_text(corner))
        (final / "sdc").mkdir(parents=True)
        (final / "sdc" / f"{TOP}.sdc").write_text(
            "create_clock -name clk -period 20.0 [get_ports {clk}]\n"
            "set_input_delay 4.0 -clock [get_clocks {clk}] -add_delay [get_ports {ui_in[0]}]\n"
            "set_output_delay 4.0 -clock [get_clocks {clk}] -add_delay [get_ports {uo_out[0]}]\n"
        )
        self.art = art
        klt = self.tmp / "klt"
        klt.write_text(FAKE_KLT)
        klt.chmod(klt.stat().st_mode | stat.S_IEXEC)
        self.klt = klt
        (self.tmp / "answers.json").write_text(json.dumps({
            "sdf_alignment": {"envelope": {
                "status": "pass", "testbench": "sdf_alignment", "test_count": 1, "passed_count": 1,
                "failed_count": 0, "skipped_count": 0,
                "tests": [{"name": "t", "status": "passed"}],
                "environment": {"sdf": {"annotated": True}}}, "report": None},
            "sdf_protocol_eth_10bt": {"envelope": base.good_envelope("eth_10bt"),
                                      "report": good_report()},
        }))
        self.plan({})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def plan(self, plan):
        (self.tmp / "plan.json").write_text(json.dumps(plan))

    def run_runner(self, *args):
        env = dict(os.environ, KLT_BIN=str(self.klt), FAKE_KLT_ROOT=str(self.tmp),
                   FAKE_KLT_HOSTNAME=HOSTNAME)
        for key in ("PE_ALIGN_CLK_PERIOD_NS", "PE_ALIGN_DRIVE_OFFSET_NS",
                    "PE_ALIGN_SAMPLE_OFFSET_NS", "PE_SDF_PROTOCOL_REPORT", "PE_SDF_CORNER"):
            env.pop(key, None)
        return subprocess.run(
            ["bash", str(self.root / "flow" / "run-post-layout-sdf-eth-10bt.sh"),
             "--from", str(self.art), *args],
            capture_output=True, text=True, env=env, timeout=300,
        )

    def calls(self):
        path = self.tmp / "klt.log"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def starts(self):
        return [e for e in self.calls() if e["event"] == "start"]

    def results(self):
        return json.loads((self.root / "flow" / "post-layout-sdf-eth-10bt-results.json").read_text())

    def test_core_suite_then_eth_per_corner_serially_with_each_alignment(self):
        proc = self.run_runner()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        starts = self.starts()
        # the pinned runner sweeps every corner's core suite first; the
        # eth_10bt runs follow, one per corner, in the same order
        self.assertEqual([(e["corner"], e["module"]) for e in starts],
                         [(c, "sdf_alignment") for c in CORNERS]
                         + [(c, "sdf_protocol_eth_10bt") for c in CORNERS])
        self.assertEqual([e["event"] for e in self.calls()], ["start", "end"] * (2 * len(CORNERS)))
        core, eth_runs = starts[:len(CORNERS)], starts[len(CORNERS):]
        self.assertTrue(all(e["align"] == ["20.0", "4.0", "16.0"] and e["report"] is None
                            and e["corner_env"] is None for e in core))
        for e in eth_runs:
            self.assertEqual(e["align"], ["16.666", "4.0", "12.666"])
            self.assertEqual(e["corner_env"], e["corner"])
            self.assertTrue(e["report"].endswith(f"{e['corner']}-eth-10bt/protocol-report.json"))
        doc = self.results()
        self.assertEqual(doc["overall"], "pass")
        self.assertEqual(doc["matrix"], {"eth_10bt": {c: "pass" for c in CORNERS}})
        self.assertEqual(doc["clock_overrides"], {"eth_10bt": 16.666})
        self.assertEqual(doc["alignment"]["clock_period_ns"], 20.0)
        self.assertTrue(doc["limitations"]["sram"]["present"])
        self.assertIn("eth_10bt", doc["limitations"])
        for corner in CORNERS:
            run_dir = self.root / "flow" / "post-layout-sdf" / f"{corner}-eth-10bt"
            request = json.loads((run_dir / "request.json").read_text())
            self.assertEqual(request["testbench"]["module"], "sdf_protocol_eth_10bt")
            self.assertTrue(request["options"]["sdf"]["file"].endswith(f"{corner}.normalized.sdf"))

    def test_subset_of_corners_and_refused_flags(self):
        proc = self.run_runner("corner_b")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([e["corner"] for e in self.starts()], ["corner_b", "corner_b"])
        for flag in ("--suite", "--protocol"):
            (self.tmp / "klt.log").unlink(missing_ok=True)
            proc = self.run_runner(f"{flag}", "protocols")
            self.assertEqual(proc.returncode, 1)
            self.assertIn(f"this runner takes no {flag}", proc.stderr)
            self.assertEqual(self.starts(), [])

    def check_failure(self, action, corner, fragment):
        self.plan({f"{corner}/sdf_protocol_eth_10bt": action})
        proc = self.run_runner()
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("FATAL: eth_10bt is not a pass at every corner", proc.stderr)
        self.assertEqual(len(self.starts()), 2 * len(CORNERS), "every cell still runs after a failure")
        doc = self.results()
        self.assertEqual(doc["overall"], "fail")
        self.assertEqual(doc["matrix"]["eth_10bt"],
                         {c: "fail" if c == corner else "pass" for c in CORNERS})
        bad = [r for r in doc["runs"] if r["verdict"] == "fail"]
        self.assertTrue(any(fragment in reason for reason in bad[0]["reasons"]), bad[0]["reasons"])

    def test_not_annotated_fails_only_its_corner(self):
        self.check_failure("not_annotated", "corner_b", "environment.sdf.annotated")

    def test_a_missing_report_fails_only_its_corner(self):
        self.check_failure("no_report", "corner_a", "no parsable protocol report")

    def test_a_klt_error_exit_fails_only_its_corner(self):
        self.check_failure("rc1", "corner_b", "klt exited 1")

    def test_a_passed_run_without_a_report_is_fatal(self):
        self.plan({"corner_b/sdf_protocol_eth_10bt": "no_xml"})
        proc = self.run_runner()
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("FATAL: klt exited 0 but its results XML was not published", proc.stderr)
        self.assertEqual(len(self.starts()), 2 * len(CORNERS))

    def test_published_report_has_the_hostname_blanked(self):
        proc = self.run_runner()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for corner in CORNERS:
            run_dir = self.root / "flow" / "post-layout-sdf" / f"{corner}-eth-10bt"
            published = run_dir / "results_icarus.xml"
            self.assertTrue(published.is_file())
            raw = (self.tmp / "raw" / f"{corner}__sdf_protocol_eth_10bt.xml").read_text()
            carrying = f'hostname="{HOSTNAME}"'
            self.assertIn(carrying, raw)
            self.assertEqual(published.read_text(), raw.replace(carrying, 'hostname=""'))
            envelope = json.loads((run_dir / "klt-functional-verification.published.json").read_text())
            results_xml = envelope["environment"]["results_xml"]
            self.assertEqual(results_xml["path"], published.relative_to(self.root).as_posix())
            self.assertEqual(results_xml["sha256"],
                             "sha256:" + hashlib.sha256(published.read_text().encode()).hexdigest())


if __name__ == "__main__":
    unittest.main()
