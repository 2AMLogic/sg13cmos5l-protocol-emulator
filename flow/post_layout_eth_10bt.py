#!/usr/bin/env python3
"""The 10BASE-T transmit protocol (`eth_10bt`) of the post-layout SDF suite
(issue #877), as a runtime extension of `post_layout_protocols`.

Why an extension and not an inventory entry: `flow/post_layout_protocols.py`
and `flow/run-post-layout-sdf.sh` are provenance inputs of live evidence
records (`verification/check_records.py` fails a live record whose cited
source changed), so they are not edited for a new bench -- the same reason
`flow/run-post-layout-sdf-reset-offsets.sh` goes through the runner unchanged.
`flow/run-post-layout-sdf-eth-10bt.sh` therefore drives the pinned runner for
acquisition, normalization and the SDC alignment, and grades with this
module, which registers `eth_10bt` in the pinned grader's own registries
(`PROTOCOLS`, `MEASUREMENT_GRADERS`, `DEFAULT_ORDER`) for this process only
and reuses its `grade` and `aggregate` unchanged. Nothing here is imported by
the pinned runner, and the pinned self-test never sees `eth_10bt`.

What `eth_10bt` adds over the other protocols:

- a clock of its own: always 60 MHz, whatever clock the core-suite runs use.
  The layout is built and signed off at 60 MHz (16.667 ns; record
  `verification/records/librelane-corner-timing/records/20261228-203500-222e0d4.md`),
  which makes a half-bit exactly 3 cycles. The protocol runs at the bench's
  own even-picosecond period, 16,666 ps, with the input and output delays
  the runner derived from the SDC (`alignment`); the run's report must say so (`grade`).
- the TD+/TD- skew measurement (`td_skew`, verification/sdf_td_skew.py): every
  clk-edge-launched pair of `uo_out[0]` / `uio_out[0]` transitions with its
  skew, the maximum of them held to the corner's STA bound, each line's edge
  error from the 50 ns grid and from the bench-clock grid, no single-line
  transition inside the burst, and `uio_oe[0]` driven across it. A skew
  above its bound is a finding and a failure, never a pass.
- the corner (`PE_SDF_CORNER`, which the runner exports): the skew doc must
  name the corner it is graded for.

Zero dependencies beyond the Python 3 standard library. Subcommands:

    alignment --period S --drive D --sample A   the PE_ALIGN_* assignments (ns)
    grade --corner C --envelope F --rc N --report F [--elapsed S]
          [--output-delay D] --out F
    aggregate --entries-dir D --corners C... --alignment F --renames F
             --macro-types T... --normalization F... --out F

Exit codes: 0 pass, 1 a graded failure, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import post_layout_protocols as plp  # noqa: E402

PROTOCOL = "eth_10bt"
MEASUREMENT = "eth_10bt_td_skew"

#: The period this protocol runs at, ns: the bench's own even-picosecond
#: 60 MHz clock (a cocotb `Clock` period must be whole ps, and the wrapper
#: fails on any other period). The SDC's 16.6667 ns
#: rounded down; the sample point is this period less the SDC's output delay.
CLOCK_PERIOD_NS = 16.666

STA_RECORD = "verification/records/librelane-corner-timing/records/20261228-203500-222e0d4.md"

SPEC = {
    "testbench_module": "sdf_protocol_eth_10bt",
    "bench_module": "test_multi_engine_eth_10bt",
    "expected_tests": (
        "test_frame",
        "test_repeated_frames_stay_in_lockstep",
        "test_mutants_are_rejected",
        # the wrapper's own test (issue #877): TD+/TD- skew per launching
        # clk edge and each line's error from the 50 ns grid, in ps
        "test_td_skew_and_edge_error_in_time_units",
    ),
    # the bench's bursts: one frame, three repeated, five mutants; the
    # wrapper's skew test adds one
    "min_captures": 10,
    "required_controls": {},
    "required_measurements": {MEASUREMENT: {"kind": "td_skew"}},
    "bench_controls": (
        "the bench's five firmware mutants (payload bit flipped on TD+ alone, TD- one "
        "cycle late, short TP_IDL, wrong CRC seed, wrong CRC polynomial) must each "
        "fail the independent receiver on the routed capture"
    ),
}

#: What this simulation does not time or show, beyond the suite's own SRAM /
#: pad limits (`post_layout_protocols.limitations`).
LIMITS = {
    "clock": (
        "16.666 ns (60 MHz; the bench's own even-picosecond period, the STA record's "
        "16.6667 ns rounded), the period the layout is signed off at: " + STA_RECORD
    ),
    "observe_point": (
        "no reactive peripheral: the bench samples at the SDC sample point (the "
        "period less the output delay) and every transition must reach the pin strictly before it; the "
        "suite's drive-offset-minus-1 ns observe contract does not apply to it"
    ),
    "skew_scope": (
        "TD+/TD- skew is the time between the uo_out[0] and uio_out[0] transitions one clk "
        "pin edge launched, at the tt_um_* boundary only: no Tiny Tapeout mux, pad, "
        "package, board, transformer or link partner; no edge rate, jitter or analog level"
    ),
    "sta_bound": (
        "the per-corner largest-possible-skew figures of the STA record above, as the "
        "wrapper's STA_SKEW_BOUND_PS; a measurement above its bound is recorded as a "
        "finding and fails the run, never a pass"
    ),
    "edge_error": (
        "each line's distance from the 50 ns grid anchored at that line's own first "
        "transition, on the raw pin times; the 50 ns figure carries the bench clock's "
        "2 ps per half-bit (16,666 ps x 3 against 50,000 ps), the clock-grid figure does "
        "not. The decode itself grades the per-cycle sample grid"
    ),
}


def _is_number(value) -> bool:
    return plp._is_number(value)


def grade_td_skew_measurement(name, required, doc) -> list:
    """Why the 10BASE-T wrapper's TD+/TD- skew entry does not satisfy its
    protocol's requirement (issue #877): present, with every clk-edge-launched
    TD+/TD- pair timestamped with its skew, the maximum skew equal to the
    largest of them, the per-line edge errors from the 50 ns grid and from
    the bench-clock grid, the STA bound the corner is held to, no single-line
    transition inside the burst, and the skew within that bound."""
    if not isinstance(doc, dict):
        return [f"measurement {name} missing from the protocol report"]
    reasons = []
    pairs = doc.get("pairs")
    if not isinstance(pairs, list) or not pairs:
        reasons.append(f"measurement {name} carries no TD+/TD- pair")
        pairs = []
    skews = []
    for index, pair in enumerate(pairs):
        missing = [field for field in ("edge_ps", "t_p_ps", "t_n_ps", "skew_ps")
                   if not _is_number(pair.get(field))]
        if missing:
            reasons.append(f"measurement {name}: pair {index} is missing {missing}")
        else:
            skews.append(pair["skew_ps"])
    if skews and doc.get("max_skew_ps") != max(skews):
        reasons.append(
            f"measurement {name}: max_skew_ps {doc.get('max_skew_ps')} is not the largest "
            f"pair skew {max(skews)}"
        )
    for grid in ("edge_error_50ns_ps", "edge_error_clock_ps"):
        errors = doc.get(grid)
        if not isinstance(errors, dict) or not all(_is_number(errors.get(p)) for p in ("td_p", "td_n")):
            reasons.append(f"measurement {name} is missing the per-line edge error {grid}")
    bound = doc.get("sta_bound_ps")
    if not _is_number(bound) or bound <= 0:
        reasons.append(f"measurement {name} names no STA skew bound for its corner (sta_bound_ps)")
    within = doc.get("within_sta_bound")
    if not isinstance(within, bool):
        reasons.append(f"measurement {name} does not state whether the skew is within the STA bound")
    elif skews and within != (max(skews) <= (bound if _is_number(bound) else float("inf"))):
        reasons.append(f"measurement {name}: within_sta_bound {within} disagrees with its own figures")
    elif within is False:
        reasons.append(
            f"FINDING: TD+/TD- skew {doc.get('max_skew_ps')} ps is above the STA bound {bound} ps"
        )
    inside = []
    if pairs and isinstance(doc.get("unpaired"), list):
        first, last = doc.get("burst_start_ps"), doc.get("burst_end_ps")
        if not (_is_number(first) and _is_number(last)):
            first = min(pairs[0].get("t_p_ps") or 0, pairs[0].get("t_n_ps") or 0)
            last = max(pairs[-1].get("t_p_ps") or 0, pairs[-1].get("t_n_ps") or 0)
        inside = [u for u in doc["unpaired"] if isinstance(u, dict) and first < (u.get("t_ps") or 0) < last]
    if inside:
        reasons.append(
            f"measurement {name}: {len(inside)} transition(s) inside the burst moved one line alone"
        )
    if doc.get("failures"):
        reasons.append(f"measurement {name}: {doc['failures']}")
    return reasons


def register() -> None:
    """Put `eth_10bt` in the pinned grader's registries (this process only)."""
    plp.PROTOCOLS[PROTOCOL] = SPEC
    plp.MEASUREMENT_GRADERS["td_skew"] = grade_td_skew_measurement
    if PROTOCOL not in plp.DEFAULT_ORDER:
        plp.DEFAULT_ORDER = plp.DEFAULT_ORDER + (PROTOCOL,)


def alignment(period_ns, drive_ns, sample_ns) -> dict:
    """The three `PE_ALIGN_*` numbers (ns) `eth_10bt` runs at, from the
    SDC-derived `(period, drive, sample)`: this protocol's own period with the
    SDC's output delay (`period - sample`) unchanged, so its sample point moves
    with the period. The input delay is rounded up to a whole ns, which the
    wrappers require: inputs arrive later, which is the strict direction."""
    output_delay = period_ns - sample_ns
    return {"period": CLOCK_PERIOD_NS, "drive": float(math.ceil(drive_ns)),
            "sample": round(CLOCK_PERIOD_NS - output_delay, 3)}


def grade(corner, envelope, run_rc, report, elapsed_s=None, output_delay_ns=None) -> dict:
    """The pinned `grade` on `eth_10bt`, plus what is this protocol's own: the
    report ran at this protocol's period and sample point (`output_delay_ns`:
    the SDC's output delay, which with this protocol's period fixes the
    sample point; `None` skips that one check), and the skew doc names the
    corner it is graded for."""
    entry = plp.grade(PROTOCOL, corner, envelope, run_rc, report, elapsed_s)
    reasons = entry["reasons"]
    if isinstance(report, dict) and report.get("alignment_ps"):
        got = report["alignment_ps"]
        entry["alignment_ps"] = got
        if got.get("clock_period") != round(CLOCK_PERIOD_NS * 1000):
            reasons.append(
                f"report ran at clock_period {got.get('clock_period')} ps, this protocol's "
                f"period is {round(CLOCK_PERIOD_NS * 1000)} ps"
            )
        elif output_delay_ns is not None and got.get("sample_offset") != round(
                (CLOCK_PERIOD_NS - output_delay_ns) * 1000
        ):
            reasons.append(
                f"report ran at sample_offset {got.get('sample_offset')} ps; this protocol's "
                f"period less the SDC's {output_delay_ns} ns output delay is "
                f"{round((CLOCK_PERIOD_NS - output_delay_ns) * 1000)} ps"
            )
    doc = report.get("measurements") if isinstance(report, dict) else None
    doc = doc.get(MEASUREMENT) if isinstance(doc, dict) else None
    if isinstance(doc, dict) and doc.get("corner") != corner:
        reasons.append(f"measurement {MEASUREMENT} names corner {doc.get('corner')!r}, not {corner!r}")
    entry["verdict"] = "pass" if not reasons else "fail"
    return entry


def aggregate(entries, corners, sdc_alignment, macro_types, normalization_reports, renames) -> dict:
    """The pinned `aggregate` over `eth_10bt` alone, with this protocol's
    limits and the clock it ran at beside the SDC's alignment."""
    limits = plp.limitations(macro_types, normalization_reports, renames)
    limits["eth_10bt"] = dict(LIMITS)
    doc = plp.aggregate(entries, corners, [PROTOCOL], sdc_alignment, limits)
    doc["protocol"] = PROTOCOL
    doc["clock_overrides"] = {PROTOCOL: CLOCK_PERIOD_NS}
    return doc


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError, TypeError):
        return None


def _write(path, doc):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, indent=2)
        handle.write("\n")


def main(argv=None) -> int:
    register()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("alignment")
    p.add_argument("--period", type=float, required=True, help="the SDC clock period, ns")
    p.add_argument("--drive", type=float, required=True, help="the SDC input delay, ns")
    p.add_argument("--sample", type=float, required=True, help="the SDC sample point, ns")

    p = sub.add_parser("grade")
    p.add_argument("--corner", required=True)
    p.add_argument("--envelope", required=True)
    p.add_argument("--rc", type=int, required=True)
    p.add_argument("--report", required=True)
    p.add_argument("--elapsed", type=int, default=None)
    p.add_argument("--output-delay", type=float, default=None, help="the SDC output delay, ns")
    p.add_argument("--out", required=True)

    p = sub.add_parser("aggregate")
    p.add_argument("--entries-dir", required=True)
    p.add_argument("--corners", nargs="+", required=True)
    p.add_argument("--alignment", required=True)
    p.add_argument("--renames", required=True)
    p.add_argument("--macro-types", nargs="*", default=[])
    p.add_argument("--normalization", nargs="*", default=[])
    p.add_argument("--out", required=True)

    args = parser.parse_args(argv)
    if args.cmd == "alignment":
        if not 0 <= args.drive < args.sample < args.period:
            print(
                f"FATAL: SDC alignment drive={args.drive} sample={args.sample} "
                f"period={args.period} is not 0 <= drive < sample < period", file=sys.stderr,
            )
            return 2
        got = alignment(args.period, args.drive, args.sample)
        for name, key in (("PE_ALIGN_CLK_PERIOD_NS", "period"),
                          ("PE_ALIGN_DRIVE_OFFSET_NS", "drive"),
                          ("PE_ALIGN_SAMPLE_OFFSET_NS", "sample")):
            print(f"{name}={got[key]!r}")
        return 0
    if args.cmd == "grade":
        entry = grade(args.corner, _load_json(args.envelope), args.rc, _load_json(args.report),
                      args.elapsed, args.output_delay)
        _write(args.out, entry)
        for reason in entry["reasons"]:
            print(f"   FAIL {args.corner}/{PROTOCOL}: {reason}", file=sys.stderr)
        return 0 if entry["verdict"] == "pass" else 1
    if args.cmd == "aggregate":
        entries = []
        for path in sorted(Path(args.entries_dir).glob("*.json")):
            doc = _load_json(path)
            if isinstance(doc, dict):
                entries.append(doc)
        sdc_alignment = _load_json(args.alignment)
        renames = (_load_json(args.renames) or {}).get("renames") or []
        norms = [(n, _load_json(n)) for n in args.normalization]
        doc = aggregate(entries, args.corners, sdc_alignment, [t for t in args.macro_types if t], norms, renames)
        _write(args.out, doc)
        for line in doc["problems"] + doc["failures"]:
            print(f"   {line}", file=sys.stderr)
        return 0 if doc["overall"] == "pass" else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
