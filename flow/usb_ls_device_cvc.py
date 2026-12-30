#!/usr/bin/env python3
"""Run the complete EP0 reset/enumeration sequence in compiled routed simulation.

CVC_BIN selects the compiled CVC executable. PDK_ROOT must contain the route's
ihp-sg13cmos5l library. See DR 0039 for the propagation-only model assumptions.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from usb_ls_rx_netlist import CORNERS, REPO, prepare, sha

sys.path.insert(0, str(REPO / "verification"))
from usb_ls_device_commands import grade_trace, write_commands

LEGS = dict(zip(("typ", "slow", "fast"), CORNERS))
HOST = REPO / "verification/duts/usb_ls_device_command_host.v"


def prepare_inputs(folder, pdk, corner):
    inputs = prepare(folder, pdk, [corner])
    manifest = inputs["doc"]
    manifest["flow"] = "LibreLane (Tiny Tapeout gds workflow, run 48902157729) netlist; compiled CVC"
    (folder / "prepare.json").write_text(json.dumps(manifest, indent=2) + "\n")
    # CVC 7 ignores $setuphold/$recrem delayed terminal outputs. With
    # propagation-only timing these terminals follow their source pins.
    # Keep every functional primitive, specify path and nonzero interconnect.
    def alias(match):
        names = re.findall(r"delayed_\w+", match[0])
        assignments = [f"assign {name} = {name.removeprefix('delayed_')};" for name in names]
        return "\n".join([match[0], *assignments])

    cells = folder / "cells.v"
    body, aliases = re.subn(r"wire\s+delayed_\w+(?:,\s*delayed_\w+)*;", alias,
                            inputs["stdcell"].read_text())
    if not aliases:
        raise ValueError("expected delayed terminal declarations in the route's cell models")
    cells.write_text(body)
    normalized = folder / "sdf" / (corner + ".normalized.sdf")
    sdf = folder / "paths.sdf"
    body, checks = re.subn(r"(?m)^  \(TIMINGCHECK\n(?:    .*\n)*?  \)\n", "", normalized.read_text())
    if not checks or "(TIMINGCHECK" in body:
        raise ValueError("unexpected SDF timing-check layout")
    sdf.write_text(body)
    stats = dict(corner=corner, cell_alias_declarations=aliases, timingcheck_blocks_removed=checks,
                 adapted_cells_sha256=sha(cells), propagation_sdf_sha256=sha(sdf),
                 iopaths=body.count("(IOPATH "), interconnects=body.count("(INTERCONNECT "))
    return inputs, cells, sdf, stats


def run(leg, out):
    folder = REPO / "flow/post-layout-sdf/usb-ls-device-cvc" / leg
    folder.mkdir(parents=True, exist_ok=True)
    pdk = Path(os.environ["PDK_ROOT"]).resolve()
    inputs, cells, sdf, stats = prepare_inputs(folder, pdk, LEGS[leg])
    write_commands(folder)
    command = [os.environ.get("CVC_BIN", "cvc64"), "+notimingchecks", HOST, inputs["sim"],
               cells, inputs["udp"], inputs["wrapper"], "+sdf_annotate", str(sdf) + "+host_tile.dut"]
    for args, log in ((command, "build.log"), (["./cvcsim"], "simulation.log")):
        with (folder / log).open("w") as output:
            subprocess.run(args, cwd=folder, stdout=output, stderr=subprocess.STDOUT, check=True)
        log_text = (folder / log).read_text()
        if " ERROR** " in log_text or " FATAL** " in log_text:
            raise RuntimeError(f"simulator diagnostic in {folder / log}")
    if "PASS entire host stream" not in log_text or "FAIL " in log_text:
        raise RuntimeError(f"host did not complete: {folder}")
    raw = (folder / "pins.txt").read_bytes()
    bus = grade_trace(raw.decode(), json.loads((folder / "expected.json").read_text()))
    if not all(0.05 < r["first_k_ns"] % 20 < 16 for r in bus["replies"]):
        raise RuntimeError(f"{leg}: expected a routed delay on every first K")
    stats.update(command_stream_sha256=sha(folder / "commands.txt"), trace_sha256=sha(folder / "pins.txt"))
    (folder / "bus.json").write_text(json.dumps(bus, indent=2) + "\n")
    (folder / "cvc.json").write_text(json.dumps(stats, indent=2) + "\n")
    if out:
        out.mkdir(parents=True, exist_ok=False)
        for name in ("prepare.json", "expected.json", "bus.json", "cvc.json"):
            shutil.copyfile(folder / name, out / name)
        (out / "pins.txt.gz").write_bytes(gzip.compress(raw, mtime=0))
    print(f"{leg}: {len(bus['replies'])} graded replies, zero contention")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("leg", choices=LEGS)
    parser.add_argument("--out", type=Path, help="fresh evidence directory inside this checkout")
    args = parser.parse_args()
    if args.out and (args.out.exists() or not args.out.resolve().is_relative_to(REPO)):
        parser.error("--out must be a fresh directory inside the checkout")
    run(args.leg, args.out)
