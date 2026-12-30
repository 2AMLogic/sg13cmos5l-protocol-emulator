#!/usr/bin/env python3
"""Grade the runs of flow/run-gate-sdf-burst-random.sh (issue #1098).

Usage: grade_gate_sdf_burst_random.py <out-dir>. Writes <out-dir>/summary.json.
Exit 0 only if all eight runs (four configs x two benches) are present and
each ran and passed exactly its expected tests with its measurements. SDF runs
must also be annotated, show a nonzero pin delay and have no pin-contract
violation.
"""

import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "verification"))
import gate_sdf_slice as slc
import spi_burst_pin_grade as pins

# Normalized from the frozen 20261212-022000-420f513 inputs by the runner.
# Pin these independently of the request and envelope in a run directory.
SDF_SHA256 = {
    "nom_typ_1p20V_25C": "ae470365f7d771ad4120742adbc592628ced89e6517a5ffc60cf0bec6c0598ea",
    "nom_slow_1p08V_125C": "09b6c486969517cdf68c06061f5beea60568cc06ff35d187184abf922c73ba5b",
    "nom_fast_1p32V_m40C": "c25f16e8cfe6126a2984b7a3fce21a9a7498259509bce89c3affb1aa472211d3",
}
CONFIGS = ("gate", *SDF_SHA256)
# The design under test: the frozen netlist on gates, and under SDF the copy
# with escaped dotted instance names joined (rsa.prepare_sim_netlist).
NETLIST_SHA256 = {
    "gate": "49f333b305d3345c903000c84d627b6e1cc2d7d3b801c7d67822abb9d8c27bdf",
    "sdf": "9ec1459fc7311c67a18e212dd6b953ad3243d41269c1ad32372d25fd5a34f9c1",
}
MODULES = {"spi_burst": "sdf_protocol_spi_burst", "random": "sdf_protocol_random"}
PROTOCOLS = {"spi_burst": "spi_burst", "random": "random_regression"}
SEEDS = {"spi_burst": 1, "random": slc.SEED}
PERIOD_PS = 20000
# The bench's own bounds (test_firmware_spi_burst.py).
BURST_BYTES, NEED_CYCLES, MAX_GAP_CYCLES = 3, 2, 2
TESTS = {
    "spi_burst": {
        "test_burst3_image_is_fresh", "test_mode0_three_byte_burst_under_one_cs",
        "test_zero_setup_program_is_rejected_negative_control",
        "test_mosi_timing_grade_on_model_waveforms", "test_burst3_time_resolved_pin_grade",
    },
    "random": {
        "test_recorded_seed_matches_request", "test_uart_random_programs",
        "test_spi_random_programs", "test_i2c_random_programs",
        "test_i2c_rd_random_programs", "test_uart_rx_random_programs",
        "test_zz_write_report", "test_zzz_report_executed_slice",
        *slc.SDF_SKIPPED_TESTS,
    },
}


def _load(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def grade_run(run, config, bench):
    # A damaged envelope or report is one failed row. Keep grading the
    # other runs and publish a verdict for this invocation.
    try:
        return _grade_run(run, config, bench)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        return {"run": f"{config}-{bench}", "pass": False, "reasons": [f"malformed evidence: {exc}"]}


def _grade_run(run, config, bench):
    reasons = []
    row = {"run": f"{config}-{bench}"}
    env = _load(f"{run}/klt-functional-verification.json")
    rep = _load(f"{run}/protocol-report.json") or {}
    if env is None:
        return {**row, "reasons": ["no readable klt envelope"], "pass": False}
    try:
        with open(f"{run}/rc") as handle:
            row["rc"] = int(handle.read())
    except (OSError, ValueError):
        row["rc"] = None
    row.update({k: env.get(k) for k in ("status", "test_count", "passed_count", "failed_count", "skipped_count")})
    if row["rc"] != 0 or row["status"] != "pass":
        reasons.append(f"rc {row['rc']}, status {row['status']!r}")
    if os.path.exists(f"{run}/publish-failed"):
        reasons.append("publishing failed")

    # By name: the envelope may list one skipped test twice (the wrapper keeps
    # a second module-level reference to the last skipped copy).
    status = {}
    for test in env.get("tests") or []:
        status.setdefault(test["name"], set()).add(test["status"])
    skip = set(slc.SDF_SKIPPED_TESTS) if bench == "random" and config != "gate" else set()
    for name in sorted(TESTS[bench] | set(status)):
        want = {"skipped"} if name in skip else {"passed"}
        if name not in TESTS[bench]:
            reasons.append(f"unexpected test {name}")
        elif status.get(name) != want:
            reasons.append(f"{name}: {sorted(status.get(name, {'missing'}))}, expected {sorted(want)}")

    environment = env.get("environment") or {}
    netlist = NETLIST_SHA256["gate" if config == "gate" else "sdf"]
    sources = environment.get("sources") or [{}]
    if sources[0].get("sha256") != netlist:  # klt writes it bare
        reasons.append(f"compiled netlist is not the frozen {config} netlist: {sources[0].get('path')!r}")
    if env.get("testbench") != MODULES[bench]:
        reasons.append(f"testbench {env.get('testbench')!r}, expected {MODULES[bench]}")
    if environment.get("random_seed") != SEEDS[bench]:
        reasons.append(f"simulator seed {environment.get('random_seed')!r}, expected {SEEDS[bench]}")
    # The report lies beside the envelope: check it was captured by this run.
    # The zero-delay random run has no measurements and writes none.
    if (bench == "spi_burst" or config != "gate") and (
            rep.get("run"), rep.get("protocol")) != (row["run"], PROTOCOLS[bench]):
        reasons.append(f"protocol report is from run {rep.get('run')!r}, protocol {rep.get('protocol')!r}")

    if bench == "spi_burst":
        grade = (rep.get("measurements") or {}).get("burst3_pin_grade") or {}
        row["burst3_pin_grade"] = {}
        for name in ("committed", "zero_setup"):
            program = grade.get(name)
            problems = pins.evidence_problems(program, BURST_BYTES)
            if problems:
                reasons.extend(f"{name}: {problem}" for problem in problems)
                continue
            row["burst3_pin_grade"][name] = {k: v for k, v in program.items() if k != "edges"}
            if name == "committed":
                reasons.extend(pins.bound_violations(
                    program, PERIOD_PS, BURST_BYTES, NEED_CYCLES, MAX_GAP_CYCLES))
            elif not pins.zero_setup_rejected(program, PERIOD_PS):
                reasons.append("zero-setup control not rejected")
    else:
        doc = _load(f"{run}/random/verdicts.json") or {}
        verdicts = doc.get("verdicts") or []
        row["cases_per_family"] = slc.graded_counts(verdicts)
        reasons += slc.slice_problems(verdicts)
        if doc.get("run") != row["run"]:
            reasons.append(f"verdicts are from run {doc.get('run')!r}")
        if doc.get("seed") != slc.SEED:
            reasons.append(f"recorded seed {doc.get('seed')!r}, expected {slc.SEED}")
        reasons += slc.coverage_problems(_load(f"{run}/random/coverage.json"))
        if doc.get("cases_per_protocol") != row["cases_per_family"]:
            reasons.append(f"cases_per_protocol {doc.get('cases_per_protocol')} is not the graded counts")
        controls = doc.get("negative_controls") or []
        row["negative_controls"] = len(controls)
        expected = Counter(slc.GATE_CONTROL_NAMES if config == "gate" else ())
        observed = Counter(c.get("name") for c in controls)
        if observed != expected:
            reasons.append(f"negative controls missing {list((expected - observed).elements())}, "
                           f"unexpected {list((observed - expected).elements())}")
        reasons.extend(f"control {c.get('name')} not rejected"
                       for c in controls if c.get("model_verdict") != "FAIL")

    sdf = (env.get("environment") or {}).get("sdf") or {}
    if config == "gate" and sdf:
        reasons.append("unexpected SDF in zero-delay run")
    if config != "gate":
        file = sdf.get("file") or {}
        path = file.get("path") or ""
        digest = file.get("sha256")
        expected_digest = SDF_SHA256[config]
        if (Path(path).name != f"{config}.normalized.sdf" or digest != f"sha256:{expected_digest}"
                or (env.get("provenance") or {}).get("sdf_sha256") != expected_digest):
            reasons.append(f"normalized SDF path or digest disagrees with {config}: {path!r}, {digest!r}")
        events = rep.get("pin_events") or {}
        row["sdf_annotated"] = sdf.get("annotated")
        row["pin_events"] = events
        row["contract_violations"] = rep.get("contract_violation_count")
        row["timing_controls"] = rep.get("timing_controls")
        if row["sdf_annotated"] is not True or row["contract_violations"] != 0 \
                or not any((e.get("max_delay_ps") or 0) > 0 for e in events.values()):
            reasons.append("SDF annotation, pin delay or pin contract not met")
    return {**row, "reasons": reasons, "pass": not reasons}


def main(out):
    expected = {f"{c}-{b}": (c, b) for c in CONFIGS for b in TESTS}
    present = set(os.listdir(f"{out}/runs")) if os.path.isdir(f"{out}/runs") else set()
    rows = [grade_run(f"{out}/runs/{name}", *expected[name]) for name in sorted(expected)]
    rows += [{"run": n, "reasons": ["unexpected run"], "pass": False} for n in sorted(present - set(expected))]
    ok = all(r["pass"] for r in rows)
    with open(f"{out}/summary.json", "w") as handle:
        json.dump({"runs": rows, "pass": ok}, handle, indent=2)
    for r in rows:
        print(r["run"], "PASS" if r["pass"] else "FAIL", r.get("passed_count"), "/", r.get("test_count"), *r["reasons"], sep=" ")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
