#!/usr/bin/env python3
"""Run the serial-loaded shared-bus EP0 test on the frozen LibreLane netlist.

PDK_ROOT points to the directory containing ihp-sg13cmos5l at the route's
revision e73adb4045731ddec21634146d536380057f6a26. One leg per invocation.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import time

from usb_ls_rx_netlist import CORNERS, REPO, TOP, prepare, public_text, publish, results_report, sha

LEGS = dict(zip(("typ", "slow", "fast"), CORNERS))


def run(leg, out, timing_controls=False):
    pdk = Path(os.environ["PDK_ROOT"]).resolve()
    name = f"{leg}-timing-controls" if timing_controls else leg
    run_dir = REPO / "flow/post-layout-sdf/usb-ls-device" / name
    run_dir.mkdir(parents=True, exist_ok=True)
    corner = LEGS.get(leg)
    prep = prepare(run_dir, pdk, [corner] if corner else [])
    request = {
        "schema": "klt.functional_verification.request/1", "engine": "icarus",
        "sources": [os.path.relpath(prep[k], run_dir) for k in ("sim", "stdcell", "udp", "wrapper")],
        "hdl_toplevel": TOP,
        "testbench": {
            "module": "usb_ls_device_timing_controls" if timing_controls else "test_usb_ls_device",
            "search_path": str(REPO / "verification"),
        },
        "options": {"timescale": ["1ns", "1ps"], "coverage": False, "random_seed": 1},
    }
    if corner:
        request["options"]["sdf"] = {"file": f"sdf/{corner}.normalized.sdf", "corner": "typ"}
    else:
        request["options"]["defines"] = {"FUNCTIONAL": "1"}
    request_path = run_dir / "request.json"
    request_path.write_text(json.dumps(request, indent=2) + "\n")
    report = run_dir / "bus.json"
    report.unlink(missing_ok=True)
    envelope = run_dir / "klt.json"
    start = time.monotonic()
    with envelope.open("w") as stdout, (run_dir / "console.txt").open("w") as stderr:
        rc = subprocess.run([os.environ.get("KLT_BIN", "klt"), "functional-verification",
                             str(request_path), "--format", "json"],
                            env=dict(os.environ, PE_USB_DEVICE_REPORT=str(report)),
                            stdout=stdout, stderr=stderr).returncode
    doc = json.loads(envelope.read_text())
    tests = [(t["name"], t["status"]) for t in doc.get("tests", [])]
    expected = (["test_first_k_controls"] if timing_controls else ["test_enumeration", "test_images"])
    if rc or doc["status"] != "pass" or sorted(tests) != [(t, "passed") for t in expected]:
        raise RuntimeError(f"{name}: klt exit {rc}, tests {tests}, see {run_dir}")
    bus = json.loads(report.read_text())
    if timing_controls:
        if set(bus) != {"early", "late"}:
            raise RuntimeError(f"{name}: missing timing control")
        replies = bus.values()
    else:
        if not bus["replies"] or bus["contention"] or set(bus["timing_controls"]) != {"early", "late"}:
            raise RuntimeError(f"{name}: incomplete bus report")
        replies = bus["replies"]
    if corner:
        sdf = doc["environment"]["sdf"]
        if not sdf["annotated"] or sdf["file"]["sha256"] != prep["doc"]["sdf"][corner]["normalized_sha256"]:
            raise RuntimeError(f"{leg}: selected SDF did not annotate")
        if not all(0.05 < r["first_k_ns"] % 20 < 16 for r in replies):
            raise RuntimeError(f"{leg}: expected a routed delay on every first K")
    if out:
        out.mkdir(parents=True, exist_ok=False)
        xml, frozen = out / "results_icarus.xml", out / "klt-functional-verification.json"
        if publish(envelope, xml, frozen, REPO, results_report):
            raise RuntimeError("could not publish matching JUnit report")
        xml.write_text(public_text(xml, pdk))
        published = json.loads(public_text(frozen, pdk))
        published["environment"]["results_xml"]["sha256"] = sha(xml)
        frozen.write_text(json.dumps(published, indent=2) + "\n")
        for path in (report, run_dir / "prepare.json", request_path):
            (out / path.name).write_text(public_text(path, pdk))
    print(f"{name}: {len(replies)} graded replies, {time.monotonic() - start:.1f} s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("leg", choices=["gates", *LEGS])
    parser.add_argument("--timing-controls", action="store_true",
                        help="inject early/late ACKs through a serial-loaded test supervisor")
    parser.add_argument("--out", type=Path, help="fresh evidence directory inside the checkout")
    args = parser.parse_args()
    if args.out and (args.out.exists() or not args.out.resolve().is_relative_to(REPO)):
        parser.error("--out must be a new directory inside the checkout")
    run(args.leg, args.out, args.timing_controls)
