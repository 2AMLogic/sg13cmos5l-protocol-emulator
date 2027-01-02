"""Replay the frozen roster candidates on the test-only independent source (#891).

    python3 verification/classifier/independent_roster.py --check

The pin is mandatory even without --check. No split or seed argument:
fitting and selection use only the existing generator and their own seeds.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classifier import independent_traffic, roster, roster_members, roster_tree, traces, two_step

MANIFEST = Path(__file__).with_name("independent_roster_set.json")
SPLIT = "independent-roster-v1"
SEED = 891_002


def generate() -> list:
    master = random.Random(SEED)
    rows = []
    for kind, count in roster.COMPOSITION.items():
        label = traces.UNKNOWN if kind in roster.UNKNOWN_KINDS else kind
        for i in range(count):
            rng = random.Random(master.getrandbits(64))
            wires, bit, duration, params = independent_traffic.traffic(kind, rng)
            rows.append(roster.RosterTrace(
                f"{SPLIT}-{kind}-{i:05d}", label,
                tuple(traces.Wire(v, tuple(edges)) for v, edges in wires),
                duration, bit_time_ns=bit, time_resolution_ns=1, source="independent",
                params=tuple(sorted(dict(params, kind=kind).items()))))
    return rows


def pin(rows) -> dict:
    return dict(split=SPLIT, seed=SEED, traces=len(rows), sha256=traces.set_digest(rows),
                composition=dict(Counter(t.param("kind") for t in rows)))


def pinned_set() -> list:
    rows = generate()
    if pin(rows) != json.loads(MANIFEST.read_text(encoding="utf-8")):
        raise ValueError("independent roster set moved")
    return rows


def decisions(report) -> dict:
    """DR 0036 numeric tests, on final answers. A family-only hit is still wrong."""
    exact, family_hits, recognized = Counter(), Counter(), set()
    members, families = Counter(), Counter()
    for o in report.outcomes:
        if o.family is None:
            continue
        members[o.label] += 1
        families[o.family] += 1
        if o.verdict == roster.MEMBER:
            exact[o.label] += 1
        if o.verdict in (roster.MEMBER, roster.FAMILY_OK):
            family_hits[o.family] += 1
            recognized.add(o.label)
    return {
        "wrong_names_pass": 100 * report.wrong_strict <= len(report.outcomes),
        "below_half_exact": [m for m in roster.MEMBERS if not members[m] or 2 * exact[m] < members[m]],
        "below_half_family": [f for f in roster.FAMILIES if not families[f] or 2 * family_hits[f] < families[f]],
        "never_recognized": [m for m in roster.MEMBERS if m not in recognized],
    }


def summary(report, title) -> str:
    checks = decisions(report)

    def verdict(failed):
        return "FAIL (" + ", ".join(failed) + ")" if failed else "PASS"

    lines = [f"## {title}", "",
             f"- At most 1% wrong names ({report.wrong_strict}/{len(report.outcomes)}) "
             + ("PASS" if checks["wrong_names_pass"] else "FAIL"),
             "- At least half exact for each member " + verdict(checks["below_half_exact"]),
             "- Minimum recognition " + verdict(checks["below_half_family"] + checks["never_recognized"]),
             "", "| Unknown traffic | False names | Explicit unknown | No answer |",
             "|---|---|---:|---:|"]
    for kind in roster.UNKNOWN_KINDS:
        counts = Counter(o.answer for o in report.outcomes if o.kind == kind)
        unknown, silent = counts.pop(traces.UNKNOWN, 0), counts.pop(None, 0)
        names = ", ".join(f"{name} {n}" for name, n in sorted(counts.items())) or "0"
        lines.append(f"| {kind} | {names} | {unknown} | {silent} |")
    return "\n".join(lines)


def replay(rows, results=None) -> str:
    one = roster_members.score_members(rows, [
        roster_members.MemberResult(t.trace_id, *roster_tree.classify(t.waveform())) for t in rows])
    trees = two_step.load_trees()
    stages = {t.trace_id: two_step.classify(t.waveform(), trees) for t in rows}
    source = "host"
    if results:
        measured = two_step.read_stages(results)
        if measured != stages:
            differing = [k for k in set(measured) | set(stages) if measured.get(k) != stages.get(k)]
            raise ValueError(f"RTL differs from two-step host on {len(differing)} rows: {sorted(differing)[:3]}")
        source, stages = "RTL", measured
    judged = two_step.scored_rows(rows, stages)
    two = two_step.score_rows(judged)
    parts = [f"# {SPLIT} replay", summary(one, "One step (host)"), summary(two, f"Two steps ({source})"),
             roster_members.format_report(one, "One step"), roster_members.format_report(two, "Two steps"),
             "### Two-step times over exact names at nominal 50 MHz",
             "| Part | Median cycles | p95 cycles | Samples |\n|---|---:|---:|---:|\n" +
             "\n".join(f"| {part} | {median:,} | {p95:,} | {n} |"
                       for part, (median, p95, n) in two_step.timing(judged).items())]
    return "\n\n".join(parts) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="verify the data pin before scoring (always on)")
    parser.add_argument("--results", type=Path, help="require exact agreement with these two-step RTL stage rows")
    parser.add_argument("--markdown", type=Path, help="save the same report here")
    args = parser.parse_args(argv)
    try:
        text = replay(pinned_set(), args.results)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    if args.markdown:
        args.markdown.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
