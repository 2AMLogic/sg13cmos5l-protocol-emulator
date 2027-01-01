#!/usr/bin/env python3
"""Characterize late resolution of the routed USB IN capture cell with ngspice.

Requires IHP-Open-PDK e73adb4045731ddec21634146d536380057f6a26 (including
the SG13G2 model files linked from SG13CMOS5L), and its psp103.va compiled
to OSDI. Results are deterministic circuit simulations at the cell terminals.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import itertools
import json
import math
from pathlib import Path
import subprocess
import tempfile

CORNERS = {"typ": ("mos_tt", 1.20, 25), "slow": ("mos_ss", 1.08, 125),
           "fast": ("mos_ff", 1.32, -40)}
# Full linear D and CLK ramp durations (ps) and external Q load (fF).
CONDITIONS = [(100, 100, 5), (500, 300, 40)]
CLOCK_PS = 3000
CELL = "sg13cmos5l_dfrbpq_1"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def simulate(tmp, args, corner, condition, rising, phase_ps, step_ps):
    mos, vdd, temp = CORNERS[corner]
    data_ramp, clk_ramp, load = condition
    a, b = (0, vdd) if rising else (vdd, 0)
    data_mid = CLOCK_PS + phase_ps
    clk_lo, clk_hi = CLOCK_PS - clk_ramp / 2, CLOCK_PS + clk_ramp / 2
    # A first rising clock initializes either polarity. The second samples
    # exactly one D edge; phase is D(50%) minus CLK(50%). Hold CLK high to
    # observe the late tail without an unrelated third capture.
    deck = f"""USB IN capture, {corner} D {a} -> {b}
.lib "{args.models}" {mos}
.include "{args.cells}"
.temp {temp}
Vpower vdd 0 {vdd}
Vrst rst 0 pwl(0 0 400p 0 500p {vdd})
Vclk clk 0 pwl(0 0 1000p 0 1100p {vdd} 1600p {vdd} 1700p 0 {clk_lo}p 0 {clk_hi}p {vdd})
Vdata d 0 pwl(0 {a} {data_mid-data_ramp/2:.12f}p {a} {data_mid+data_ramp/2:.12f}p {b})
Xbit q clk d rst vdd 0 {CELL}
Cload q 0 {load}f
.option reltol=1e-6 vntol=1e-8 abstol=1e-14
.control
set num_threads=1
set wr_singlescale
set numdgt=15
tran {step_ps}p 10n 0 {step_ps}p
wrdata traces.dat v(q) v(xbit.net4) v(xbit.net5)
quit
.endc
.end
"""
    (tmp / "capture.sp").write_text(deck)
    trace = tmp / "traces.dat"
    trace.unlink(missing_ok=True)
    proc = subprocess.run([args.ngspice, "-b", "capture.sp"], cwd=tmp, capture_output=True, text=True)
    if proc.returncode or not trace.is_file():
        raise RuntimeError(proc.stdout[-1600:] + proc.stderr[-1600:])
    rows = [tuple(map(float, line.split())) for line in trace.read_text().splitlines()]
    final = int(rows[-1][1] > vdd / 2)
    # Q and both internal storage nodes must settle to their rail on *both*
    # capture outcomes. A late excursion back to the old level counts.
    rail = final * vdd
    last_unsettled = 0.0
    for previous, current in zip(rows, rows[1:]):
        if previous[0] >= CLOCK_PS * 1e-12 and any(abs(v - rail) > vdd / 10 for v in previous[1:]):
            last_unsettled = current[0] * 1e12 - CLOCK_PS
    if any(abs(v - rail) > vdd / 10 for v in rows[-1][1:]):
        raise RuntimeError("unresolved at end of observation")
    return {"phase_ps": phase_ps, "captured_new": final == int(rising),
            "settle_ps": round(last_unsettled, 3)}


def sweep(args, case):
    corner, condition, rising, step = case
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)
        (tmp / ".spiceinit").write_text(f"osdi '{args.osdi}'\n")
        points = []
        def measure(phase):
            point = simulate(tmp, args, corner, condition, rising, phase, step)
            points.append(point)
            return point["captured_new"]

        # Check both sides on a uniform grid first; then bisect the unique
        # decision transition. Retain *all* phase and resolution measurements.
        grid = list(range(-800, 801, 100))
        outcomes = [measure(p) for p in grid]
        if outcomes != sorted(outcomes, reverse=True) or not outcomes[0] or outcomes[-1]:
            raise RuntimeError(f"unbracketed or nonmonotone capture: {case}, {outcomes}")
        index = outcomes.index(False)
        lo, hi = grid[index - 1], grid[index]
        for _ in range(23):
            mid = (lo + hi) / 2
            if measure(mid):
                lo = mid
            else:
                hi = mid
        return dict(corner=corner, ramp_d_ps=condition[0], ramp_clk_ps=condition[1],
                    load_ff=condition[2], edge="rising" if rising else "falling",
                    max_step_ps=step, decision_bracket_ps=[lo, hi], samples=points)



def characterize(runs):
    """Report measured tail slopes separately from the conditional extrapolation."""
    for run in runs:
        midpoint = sum(run["decision_bracket_ps"]) / 2
        points = [(abs(p["phase_ps"] - midpoint), p) for p in run["samples"]]
        slopes = {}
        for captured, side in ((True, "new"), (False, "old")):
            # Secant in T vs log(1/phase distance), away from the final
            # bisection bin. Use both sides: resolving to old can also be late.
            fit = sorted((d, p["settle_ps"]) for d, p in points
                         if p["captured_new"] == captured and 0.00005 < d < 0.3)
            (near, t_near), (far, t_far) = fit[0], fit[-1]
            slopes[side] = round((t_near - t_far) / math.log(far / near), 3)
        run["tail_slope_ps"] = slopes
        run["max_settle_ps"] = max(p["settle_ps"] for _, p in points)
        run["max_distance_late_at_1ns_ps"] = max(
            (d for d, p in points if p["settle_ps"] >= 1000), default=0)
    # Envelope for this deterministic cell model only. The 1 ns anchor,
    # slope, phase distribution and STA budget are specified in DR 0039.
    if (max(r["max_distance_late_at_1ns_ps"] for r in runs) >= 5
            or max(max(r["tail_slope_ps"].values()) for r in runs) >= 125):
        raise ValueError("results exceed the DR 0039 extrapolation assumptions")
    width_ps = 10 * math.exp(-(6000 - 1000) / 250)
    failures_per_second = width_ps * 1e-12 * 50e6 * 8e6
    return dict(width_at_6ns_ps=width_ps, mtbf_seconds=1 / failures_per_second,
                expected_late_events_per_50ms=0.05 * failures_per_second)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdk", type=Path, required=True, help="ihp-sg13cmos5l directory")
    parser.add_argument("--osdi", type=Path, required=True)
    parser.add_argument("--ngspice", default="ngspice")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("--out must be a fresh file")
    args.osdi = args.osdi.resolve(strict=True)
    args.models = (args.pdk / "libs.tech/ngspice/models/cornerMOSlv.lib").resolve(strict=True)
    args.cells = (args.pdk / "libs.ref/sg13cmos5l_stdcell/spice/sg13cmos5l_stdcell.spice").resolve(strict=True)
    cases = itertools.product(CORNERS, CONDITIONS, (False, True), (5, 2))
    with ThreadPoolExecutor(args.jobs) as pool:
        runs = list(pool.map(lambda case: sweep(args, case), cases))
    model_hashes = {p.name: digest(p) for p in (
        args.models, args.models.with_name("sg13g2_moslv_mod.lib"), args.cells)}
    result = dict(cell=CELL, model_sha256=model_hashes, osdi_sha256=digest(args.osdi),
                  extrapolation=characterize(runs), runs=runs)
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
