#!/usr/bin/env python3
"""Grade the runs of flow/run-gate-sdf-burst-random.sh (issue #1098).

Usage: grade_gate_sdf_burst_random.py <out-dir>. Writes <out-dir>/summary.json.
Exit 0 only if every run passed; SDF runs must also be annotated, show a
nonzero pin delay and have no pin-contract violation.
"""

import glob, json, os, sys
SDF_SKIPPED = {"test_negative_controls_mutated_templates_fail",
               "test_i2c_rd_negative_controls", "test_uart_rx_negative_controls"}
out = sys.argv[1]
rows, ok_all = [], True
for run in sorted(glob.glob(f"{out}/runs/*")):
    name = os.path.basename(run)
    env = json.load(open(f"{run}/klt-functional-verification.json"))
    rep = json.load(open(f"{run}/protocol-report.json")) if os.path.exists(f"{run}/protocol-report.json") else {}
    row = {"run": name, "rc": int(open(f"{run}/rc").read())}
    row.update({k: env.get(k) for k in ("status", "test_count", "passed_count", "failed_count", "skipped_count")})
    # By name: the envelope may list one skipped test twice (the wrapper keeps
    # a second module-level reference to the last skipped copy).
    skipped = {t["name"] for t in env.get("tests", []) if t["status"] == "skipped"}
    ok = row["rc"] == 0 and row["status"] == "pass" and skipped == (SDF_SKIPPED if name.endswith("-random") and not name.startswith("gate-") else set()) \
        and not os.path.exists(f"{run}/publish-failed")
    if not name.startswith("gate-"):
        sdf = (env.get("environment") or {}).get("sdf") or {}
        events = rep.get("pin_events", {})
        row["sdf_annotated"] = sdf.get("annotated")
        row["pin_events"] = events
        row["contract_violations"] = rep.get("contract_violation_count")
        row["timing_controls"] = rep.get("timing_controls")
        ok = ok and row["sdf_annotated"] is True and row["contract_violations"] == 0 \
            and any((e.get("max_delay_ps") or 0) > 0 for e in events.values())
    row["pass"] = ok
    ok_all &= ok
    rows.append(row)
json.dump({"runs": rows, "pass": ok_all}, open(f"{out}/summary.json", "w"), indent=2)
for r in rows:
    print(r["run"], "PASS" if r["pass"] else "FAIL", r["passed_count"], "/", r["test_count"])
sys.exit(0 if ok_all else 1)
