#!/usr/bin/env python3
"""Write the eight klt requests of flow/run-gate-sdf-burst-random.sh (#1098).

Usage: prepare_gate_sdf_burst_random.py <out-dir>. Needs PDK_ROOT. Reuses the
repository's netlist preparation and SDF normalization; refuses to continue if
a prepared file differs from the digest the grader pins.
"""

import hashlib
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / d) for d in ("flow", "scripts", "verification")]
import grade_gate_sdf_burst_random as grader
import run_silicon_assurance as rsa
from usb_ls_rx_netlist import FROZEN, TOP, alignment


def write(path, text, digest):
    if hashlib.sha256(text.encode()).hexdigest() != digest:
        sys.exit(f"FATAL: {path.name} does not have the digest the grader pins")
    path.write_text(text, encoding="utf-8")


def main(out):
    out = Path(out)
    prep = out / "prepared"
    prep.mkdir(parents=True)
    cells = Path(os.environ["PDK_ROOT"]) / "ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog"
    cells = [cells / "sg13cmos5l_stdcell.v", cells / "sg13cmos5l_udp.v"]
    macros = sorted((REPO / "rtl/vendor").glob("RM_*.v"))
    owl = REPO / "art/tt_2am_owl_emblem.v"
    raw = FROZEN / f"{TOP}.v"
    text, renames, _ = rsa.prepare_sim_netlist(
        raw.read_text(encoding="utf-8"), prune_zero_port_physical_cells=False)
    sim = prep / f"{TOP}.sim.v"
    write(sim, text, grader.NETLIST_SHA256["sdf"])
    # FUNCTIONAL scoped to the SRAM models; the std cells keep specify blocks.
    wrapper = prep / "macro-models.sim.v"
    wrapper.write_text("".join(
        ["`define FUNCTIONAL 1\n", *(f'`include "{m}"\n' for m in macros),
         "`undef FUNCTIONAL\n", f'`include "{owl}"\n']), encoding="utf-8")
    for corner, digest in grader.SDF_SHA256.items():
        sdf, _ = rsa.normalize_sdf_text(
            (FROZEN / f"{corner}.sdf").read_text(encoding="utf-8"), renames)
        write(prep / f"{corner}.normalized.sdf", sdf, digest)

    for bench, module in grader.MODULES.items():
        for config in grader.CONFIGS:
            run = out / "runs" / f"{config}-{bench}"
            run.mkdir(parents=True)
            options = {"coverage": False, "timescale": ["1ns", "1ps"],
                       "random_seed": grader.SEEDS[bench]}
            if config == "gate":
                sources = [raw, *cells, *macros, owl]
                options["defines"] = {"FUNCTIONAL": "1"}
            else:
                sources = [sim, *cells, wrapper]
                sdf = prep / f"{config}.normalized.sdf"
                options["sdf"] = {"file": os.path.relpath(sdf, run), "corner": "typ"}
            request = {
                "schema": "klt.functional_verification.request/1", "engine": "icarus",
                "sources": [str(s) for s in sources], "hdl_toplevel": TOP,
                "testbench": {"module": module, "search_path": str(REPO / "verification"),
                              "testcase": None},
                "options": options,
            }
            (run / "request.json").write_text(json.dumps(request, indent=2) + "\n", encoding="utf-8")
    values = alignment((FROZEN / f"{TOP}.sdc").read_text(encoding="utf-8"))
    (prep / "alignment.env").write_text("".join(
        f"export PE_ALIGN_{k}_NS={values[v]!r}\n" for k, v in (
            ("CLK_PERIOD", "clock_period_ns"), ("DRIVE_OFFSET", "drive_offset_ns"),
            ("SAMPLE_OFFSET", "sample_offset_ns"))), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1])
