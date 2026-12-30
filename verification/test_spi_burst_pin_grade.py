#!/usr/bin/env python3
"""Simulator-free regression tests for the gate/SDF graders of issue #1098."""

import contextlib
import copy
import fcntl
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "flow"))

import gate_sdf_slice as slc
import grade_gate_sdf_burst_random as grader
import spi_burst_pin_grade as pins
from uio_pads import spi_board

T = 20000
CS, SCLK, MOSI = 0, 1, 2


def trace(glitches=(), hold=2 * T, release_after=4 * T, late_mosi=False):
    """A 24-edge mode-0 burst; `glitches` are `(t, width, bit, level)`."""
    steps = [(0, CS, "1"), (0, SCLK, "0"), (0, MOSI, "0"), (10 * T, CS, "0")]
    for k in range(24):
        rise = (14 + 4 * k) * T
        steps += [(rise - 2 * T, SCLK, "0"), (rise - 2 * T - (2 * T - hold), MOSI, str(k % 2)),
                  (rise, SCLK, "1")]
    last = (14 + 4 * 23) * T
    steps += [(last + 2 * T, SCLK, "0"), (last + release_after, CS, "1")]
    if late_mosi:
        steps.append((last + 3 * T, MOSI, "0"))
    for t, width, bit, level in glitches:
        old = [s for s in sorted(steps, key=lambda s: s[0]) if s[1] == bit and s[0] <= t][-1][2]
        steps += [(t, bit, level), (t + width, bit, old)]
    levels, events = ["x"] * 3, []
    for t, bit, level in sorted(steps, key=lambda s: s[0]):
        levels[bit] = level
        event = {"t_ps": t, "edge_ps": t // T * T, "value": "".join(reversed(levels))}
        if events and events[-1]["t_ps"] == t:
            events[-1] = event
        else:
            events.append(event)
    return events


def broken(events):
    try:
        grade = pins.grade_pins(events, T, CS, SCLK, MOSI)
    except AssertionError as exc:
        return [str(exc)]
    return pins.bound_violations(grade, T, 3, 2, 2)


def test_cs_driver_release():
    # uio_out is unchanged during a 200 ps loss of CS output enable.
    # The peripheral sees the board's pull-up take effect.
    pads = spi_board(None, cs=CS, sclk=SCLK, mosi=MOSI, miso=3).start_headless()
    resolved = []
    for event in trace():
        t, value = event["t_ps"], int(event["value"], 2)
        resolved.append({**event, "value": pads.update_design(t / 1000, 0b111, value)})
        if t == 14 * T:
            for delay, enable in ((100, 0b110), (300, 0b111)):
                level = pads.update_design((t + delay) / 1000, enable, value)
                resolved.append({**event, "t_ps": t + delay, "value": level})
    assert any("CS assertion" in r for r in broken(resolved))


def write_doc(path, doc):
    path.write_text(json.dumps(doc), encoding="utf-8")


def envelope(bench, config):
    skips = slc.SDF_SKIPPED_TESTS if config != "gate" and bench == "random" else ()
    env = {"status": "pass", "tests": [
        {"name": n, "status": "skipped" if n in skips else "passed"}
        for n in grader.TESTS[bench]
    ]}
    netlist = grader.NETLIST_SHA256["gate" if config == "gate" else "sdf"]
    env["testbench"] = grader.MODULES[bench]
    env["environment"] = {"random_seed": grader.SEEDS[bench],
                          "sources": [{"path": "dut.v", "sha256": f"sha256:{netlist}"}]}
    if config != "gate":
        digest = grader.SDF_SHA256[config]
        env["environment"]["sdf"] = {"annotated": True, "file": {
            "path": f"sdf/{config}.normalized.sdf", "sha256": f"sha256:{digest}"}}
        env["provenance"] = {"sdf_sha256": digest}
    return env


def test_evidence(out, verdicts):
    run = Path(out)
    (run / "rc").write_text("0")
    report = run / "protocol-report.json"
    klt = run / "klt-functional-verification.json"
    committed = pins.grade_pins(trace(), T, CS, SCLK, MOSI)
    mutant = pins.grade_pins(trace(hold=T // 2), T, CS, SCLK, MOSI)
    programs = {"committed": committed, "zero_setup": mutant}

    def burst_grade(programs):
        write_doc(report, {"run": "gate-spi_burst", "protocol": "spi_burst",
                           "measurements": {"burst3_pin_grade": programs}})
        return grader.grade_run(run, "gate", "spi_burst")

    write_doc(klt, envelope("spi_burst", "gate"))
    assert burst_grade(programs)["pass"]
    # A genuine RTL run compiles other sources; a report from another run.
    rtl = envelope("spi_burst", "gate")
    rtl["environment"]["sources"] = [{"path": "src/tt_um.v", "sha256": "sha256:" + "0" * 64}]
    write_doc(klt, rtl)
    assert not burst_grade(programs)["pass"]
    write_doc(klt, envelope("spi_burst", "gate"))
    for label in ("nom_slow_1p08V_125C-spi_burst", None):
        write_doc(report, {"run": label, "protocol": "spi_burst",
                           "measurements": {"burst3_pin_grade": programs}})
        assert not grader.grade_run(run, "gate", "spi_burst")["pass"], label
    for program in programs:
        for corrupt in ("absent", "short", "index", "unordered", "interval", "minimum"):
            bad = copy.deepcopy(programs)
            edges = bad[program]["edges"]
            if corrupt == "absent":
                del bad[program]["edges"]
            elif corrupt == "short":
                edges.pop()
            elif corrupt == "index":
                edges[1]["index"] = 0
            elif corrupt == "unordered":
                edges[1]["sclk_rise_ps"] = edges[0]["sclk_rise_ps"]
            elif corrupt == "interval":
                del edges[0]["setup_ps"]
            else:
                bad[program]["min_hold_ps"] += 1
            assert not burst_grade(bad)["pass"], (program, corrupt)

    controls = [{"name": name, "model_verdict": "FAIL"} for name in slc.GATE_CONTROL_NAMES]
    assert len(controls) == len(set(slc.GATE_CONTROL_NAMES)) == 25
    (run / "random").mkdir()
    doc = {"run": "gate-random", "seed": slc.SEED, "cases_per_protocol": slc.SLICE,
           "verdicts": verdicts, "negative_controls": controls}
    coverage_file = run / "random/coverage.json"
    write_doc(coverage_file, slc.coverage(slc.selected_cases()))
    verdict_file = run / "random/verdicts.json"
    write_doc(verdict_file, doc)
    write_doc(klt, envelope("random", "gate"))
    assert grader.grade_run(run, "gate", "random")["pass"]
    for change in ({"seed": slc.SEED + 1}, {"run": "nom_fast_1p32V_m40C-random"}):
        write_doc(verdict_file, {**doc, **change})
        assert not grader.grade_run(run, "gate", "random")["pass"], change
    write_doc(verdict_file, doc)
    coverage_file.unlink()
    assert not grader.grade_run(run, "gate", "random")["pass"]
    write_doc(coverage_file, slc.coverage(slc.selected_cases()[1:]))
    assert not grader.grade_run(run, "gate", "random")["pass"]
    write_doc(coverage_file, slc.coverage(slc.selected_cases()))
    for bad_controls in (controls[:1], controls[:-1] + controls[:1], controls + controls[:1]):
        write_doc(verdict_file, {**doc, "negative_controls": bad_controls})
        assert not grader.grade_run(run, "gate", "random")["pass"]

    fast = "nom_fast_1p32V_m40C"
    sdf_report = {"run": f"{fast}-random", "protocol": "random_regression",
                  "pin_events": {"uio_oe": {"max_delay_ps": 100}}, "contract_violation_count": 0}
    write_doc(verdict_file, {**doc, "run": f"{fast}-random", "negative_controls": []})
    write_doc(report, sdf_report)
    write_doc(klt, envelope("random", fast))
    assert grader.grade_run(run, fast, "random")["pass"]
    for corner in grader.SDF_SHA256:
        if corner != fast:
            assert not grader.grade_run(run, corner, "random")["pass"]
    bad = envelope("random", fast)
    bad["environment"]["sdf"]["file"]["sha256"] = "sha256:" + "0" * 64
    write_doc(klt, bad)
    assert not grader.grade_run(run, fast, "random")["pass"]
    # The slow run's report beside the fast run's envelope.
    write_doc(klt, envelope("random", fast))
    write_doc(report, {**sdf_report, "run": "nom_slow_1p08V_125C-random"})
    assert not grader.grade_run(run, fast, "random")["pass"]


def test_retry():
    root = Path(HERE).parent
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        out = Path(tmp)
        (out / ".run-gate-sdf-burst-random").touch()
        summary = out / "summary.json"
        write_doc(summary, {"pass": True})
        def retry():
            return subprocess.run([root / "flow/run-gate-sdf-burst-random.sh", out],
                                  env={**os.environ, "KLT_BIN": str(out / "missing-klt")},
                                  capture_output=True, text=True)

        lock = os.open(out, os.O_RDONLY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            assert retry().returncode == 2
            assert summary.exists(), "competing retry disturbed the active run"
        finally:
            os.close(lock)
        result = retry()
        assert result.returncode == 1 and "not found" in result.stderr
        assert not summary.exists(), "failed retry left the previous PASS in place"


def main():
    assert broken(trace()) == [], broken(trace())
    # X on MOSI straddling a sampling edge; CS high across the final rise.
    assert broken(trace([(22 * T - 100, 200, MOSI, "x")]))
    assert broken(trace([(106 * T - 100, 200, CS, "1")]))
    # CS glitch between two rises; MOSI X inside a setup interval.
    assert broken(trace([(20 * T, 200, CS, "1")]))
    assert broken(trace([(21 * T, 200, MOSI, "x")]))
    # An extra CS assertion entirely in idle still reaches the peripheral.
    assert broken(trace([(5 * T, 200, CS, "0")]))
    assert broken(trace([(112 * T, 200, CS, "0")]))
    test_cs_driver_release()
    # A later MOSI transition cannot extend the last bit's hold beyond CS release.
    early = pins.grade_pins(trace(release_after=39900, late_mosi=True), T, CS, SCLK, MOSI)
    assert early["edges"][-1]["hold_ps"] == 39900
    assert any("hold" in r for r in pins.bound_violations(early, T, 3, 2, 2))
    # Pin skew: 150 ps short of two periods fails although launch cycles are 2.
    assert any("hold" in r for r in broken(trace(hold=2 * T - 150)))
    grade = pins.grade_pins(trace(), T, CS, SCLK, MOSI)
    grade["boundary_gaps"][0]["gap_ps"] += 170
    assert pins.bound_violations(grade, T, 3, 2, 2)

    verdicts = [{"name": f"{f}{i}", "protocol": f, "index": i, "verdict": "PASS"}
                for f, n in slc.SLICE.items() for i in range(n)]
    assert slc.slice_problems(verdicts) == []
    assert slc.graded_counts(verdicts) == slc.SLICE
    assert slc.slice_problems(verdicts[1:])

    with tempfile.TemporaryDirectory() as out:
        test_evidence(out, verdicts)
    test_retry()

    # An empty or partial matrix never passes.
    with tempfile.TemporaryDirectory() as out, contextlib.redirect_stdout(io.StringIO()):
        os.mkdir(f"{out}/runs")
        assert grader.main(out) == 1
        os.mkdir(f"{out}/runs/gate-spi_burst")
        assert grader.main(out) == 1
    print("test_spi_burst_pin_grade: ok")


if __name__ == "__main__":
    main()
