#!/usr/bin/env python3
"""Reproduce or check the 4-leg S.6 routed SPI Mode-0 3-byte burst timing run.

Usage:
  python3 run_s6_spi_burst.py --check
  PDK_ROOT=/path/to/pdk python3 run_s6_spi_burst.py --run <scratch-dir>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
sys.path[:0] = [str(REPO / d) for d in ("flow", "scripts", "verification")]


# The gate report is byte-identical to the one already in the artifact store, so it is not committed twice.
GATE_REPORT = "bc4ce566a9caf47125abafed21953e8338ffca1c133b3d0ad3b69d2774c08fcc"
STORE = REPO / "manifests/artifacts/spi-burst-gate-sdf-20261230-141746-374e62de.manifest.json"


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def check_published() -> int:
    summary = json.loads((HERE / "summary.json").read_text(encoding="utf-8"))
    assert summary["gds_run_id"] == 52719069817
    assert summary["alignment"] == {
        "clock_period_ns": 20.0,
        "drive_offset_ns": 6.0,
        "sample_offset_ns": 16.0,
    }
    expected = {
        "gate": (0, 5, 40000, 40000, 40000),
        "nom_typ_1p20V_25C": (3, 4, 39734, 40246, 40050),
        "nom_slow_1p08V_125C": (3, 4, 39575, 40385, 40081),
        "nom_fast_1p32V_m40C": (3, 4, 39814, 40156, 40040),
    }
    for cfg, (rc, passed, setup_ps, hold_ps, gap_ps) in expected.items():
        env_p = HERE / f"{cfg}-klt-functional-verification.published.json"
        xml_p = HERE / f"{cfg}-results_icarus.xml"
        rep_p = HERE / f"{cfg}-protocol-report.json"
        env_doc = json.loads(env_p.read_text(encoding="utf-8"))
        assert env_doc["environment"]["results_xml"]["path"] == str(xml_p.relative_to(REPO))
        assert env_doc["environment"]["results_xml"]["sha256"] == sha256_file(xml_p)
        assert env_doc["passed_count"] == passed and env_doc["test_count"] == 5
        row = summary["runs"][cfg]
        assert row["rc"] == rc and row["contract_violation_count"] == 0
        if cfg == "gate" and not rep_p.exists():
            entries = json.loads(STORE.read_text(encoding="utf-8"))["entries"]
            assert any(e["sha256"] == GATE_REPORT and e["name"] == "./gate-protocol-report.json" for e in entries)
            continue
        rep_doc = json.loads(rep_p.read_text(encoding="utf-8"))
        c = rep_doc["measurements"]["burst3_pin_grade"]["committed"]
        z = rep_doc["measurements"]["burst3_pin_grade"]["zero_setup"]
        assert (c["min_setup_ps"], c["min_hold_ps"]) == (setup_ps, hold_ps)
        assert [g["gap_ps"] for g in c["boundary_gaps"]] == [gap_ps, gap_ps]
        assert z["min_setup_cycles"] == 0.0 or z["min_hold_cycles"] == 0.0
    print("OK: all 4 S.6 spi_burst envelopes, XML digests, and pin-timing tables verified")
    return 0


def run_fresh(scratch: Path) -> int:
    from usb_ls_rx_netlist import CORNERS, FROZEN, TOP, prepare

    pdk = Path(os.environ.get("PDK_ROOT") or (Path.home() / "share/pdk")).resolve()
    align = {"clock_period_ns": 20.0, "drive_offset_ns": 6.0, "sample_offset_ns": 16.0}
    scratch.mkdir(parents=True, exist_ok=True)
    prep = prepare(scratch, pdk, CORNERS)
    raw = FROZEN / f"{TOP}.v"
    macros = sorted((REPO / "rtl/vendor").glob("RM_*.v"))
    owl = REPO / "art/tt_2am_owl_emblem.v"
    klt_bin = os.environ.get("KLT_BIN", "klt")
    configs = ("gate", *CORNERS)

    def run_cfg(cfg: str):
        rdir = scratch / "runs" / f"{cfg}-spi_burst"
        rdir.mkdir(parents=True, exist_ok=True)
        opts = {"coverage": False, "timescale": ["1ns", "1ps"], "random_seed": 1}
        env = dict(os.environ, PE_RUN_ID=f"{cfg}-spi_burst",
                   PE_SDF_PROTOCOL_REPORT=str(rdir / "protocol-report.json"))
        if cfg == "gate":
            sources = [raw, prep["stdcell"], prep["udp"], *macros, owl]
            opts["defines"] = {"FUNCTIONAL": "1"}
            for k in ("PE_ALIGN_CLK_PERIOD_NS", "PE_ALIGN_DRIVE_OFFSET_NS", "PE_ALIGN_SAMPLE_OFFSET_NS"):
                env.pop(k, None)
        else:
            sources = [prep["sim"], prep["stdcell"], prep["udp"], prep["wrapper"]]
            sdf = scratch / "sdf" / f"{cfg}.normalized.sdf"
            opts["sdf"] = {"file": os.path.relpath(sdf, rdir), "corner": "typ"}
            env.update(
                PE_ALIGN_CLK_PERIOD_NS=repr(align["clock_period_ns"]),
                PE_ALIGN_DRIVE_OFFSET_NS=repr(align["drive_offset_ns"]),
                PE_ALIGN_SAMPLE_OFFSET_NS=repr(align["sample_offset_ns"]),
            )
        req = {
            "schema": "klt.functional_verification.request/1",
            "engine": "icarus",
            "sources": [str(s) for s in sources],
            "hdl_toplevel": TOP,
            "testbench": {"module": "sdf_protocol_spi_burst", "search_path": str(REPO / "verification"), "testcase": None},
            "options": opts,
        }
        (rdir / "request.json").write_text(json.dumps(req, indent=2) + "\n", encoding="utf-8")
        p = subprocess.run([klt_bin, "functional-verification", str(rdir / "request.json"), "--format", "json"],
                           capture_output=True, text=True, env=env, check=False)
        rep = json.loads((rdir / "protocol-report.json").read_text(encoding="utf-8"))
        c = rep["measurements"]["burst3_pin_grade"]["committed"]
        return cfg, p.returncode, c["min_setup_ps"], c["min_hold_ps"], [g["gap_ps"] for g in c["boundary_gaps"]]

    with ThreadPoolExecutor(4) as pool:
        for row in pool.map(run_cfg, configs):
            print(row)
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="verify committed S.6 spi_burst artifacts")
    ap.add_argument("--run", type=Path, help="re-run all 4 legs in scratch directory")
    args = ap.parse_args()
    if args.run:
        sys.exit(run_fresh(args.run.resolve()))
    sys.exit(check_published())
