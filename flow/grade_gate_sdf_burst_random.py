#!/usr/bin/env python3
"""Grade the runs of flow/run-gate-sdf-burst-random.sh (issue #1098).

Usage: grade_gate_sdf_burst_random.py <out-dir>. Writes <out-dir>/summary.json.
Exit 0 only if all eight runs (four configs x two benches) are present and
each ran and passed exactly its expected tests with its measurements. SDF runs
must also be annotated, show a nonzero pin delay and have no pin-contract
violation.
"""

import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "verification"))
import gate_sdf_slice as slc
import spi_burst_pin_grade as pins

CONFIGS = ("gate", "nom_typ_1p20V_25C", "nom_slow_1p08V_125C", "nom_fast_1p32V_m40C")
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

    if bench == "spi_burst":
        grade = (rep.get("measurements") or {}).get("burst3_pin_grade") or {}
        if not {"committed", "zero_setup"} <= set(grade):
            reasons.append("burst pin grade missing")
        else:
            row["burst3_pin_grade"] = {
                k: {f: v for f, v in g.items() if f != "edges"} for k, g in grade.items()
            }
            reasons += pins.bound_violations(
                grade["committed"], PERIOD_PS, BURST_BYTES, NEED_CYCLES, MAX_GAP_CYCLES)
            if not pins.zero_setup_rejected(grade["zero_setup"], PERIOD_PS):
                reasons.append("zero-setup control not rejected")
    else:
        doc = _load(f"{run}/random/verdicts.json") or {}
        verdicts = doc.get("verdicts") or []
        row["cases_per_family"] = slc.graded_counts(verdicts)
        reasons += slc.slice_problems(verdicts)
        if doc.get("cases_per_protocol") != row["cases_per_family"]:
            reasons.append(f"cases_per_protocol {doc.get('cases_per_protocol')} is not the graded counts")
        controls = doc.get("negative_controls") or []
        row["negative_controls"] = len(controls)
        if config == "gate" and not controls:
            reasons.append("no negative-control verdicts")
        reasons += [f"control {c['name']} not rejected" for c in controls if c.get("model_verdict") != "FAIL"]

    if config != "gate":
        sdf = (env.get("environment") or {}).get("sdf") or {}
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
