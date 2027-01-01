"""Host model and scorer of the two-step classifier (issue #891).

Step one names the family and step two, loaded from flash into the same
engine, names the member.  Both run `classify_roster.asm`'s capture, features
and tree interpreter (`roster_tree.py`); only the tree words differ, so this
module adds the answer bytes, the repeating bus and the hand-over.  The
readings are `two_step_protocol.json`.

    python3 verification/classifier/two_step.py --check           # score the host model
    python3 verification/classifier/two_step.py --results F       # score an RTL run's stage rows

Standard library + `classifier.{answers,roster,roster_members,roster_tree,traces}`.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import statistics
import sys
from bisect import bisect_right
from pathlib import Path
from typing import NamedTuple, Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classifier import answers, roster, roster_members, roster_tree, score, traces

HERE = Path(__file__).resolve().parent
TREES_JSON = HERE / "two_step_trees.json"

CLK_NS = roster_tree.CLK_PERIOD_NS
GAP_NS = 5_000_000
HORIZON_PERIODS = 4

#: Step-two images, in flash slot order (slot = `FIRST_SLOT + index`).
FAMILIES = ("uart-like", "bit-stuffed", "clocked", "single-wire-pulses", "manchester")
FIRST_SLOT = 0x20
#: `cmd[7:6] = 01`: `supervisor.asm` loads the slot into Engine 1.
ENGINE1_SELECT = 0x40
#: Step one is fitted with `roster.LABELS`; each family is spelled by one member.
REPRESENTATIVE = {f: next(m for m in roster.MEMBERS if roster.FAMILY[m] == f) for f in FAMILIES}

#: The load the trees were fitted with (`train_two_step.py`).
NOMINAL_LOAD_CYCLES = 52_500
#: `supervisor.asm` polls its mailbox every `POLL_CYCLES`; the loop's phase is
#: fixed by the boot load of step one.  Each set bit of the slot index makes the
#: address clocking one cycle longer.  Measured from flash on the RTL, where
#: `test_firmware_classify_two_step.py` requires the exact figure.
LOAD_BASE_CYCLES = 52_485
POLL_CYCLES = 4
POLL_PHASE = 1


def load_cycles(family: str, one_cycles: int) -> int:
    """Cycles from step one's mailbox commit (`one_cycles` after step one
    started) to step two's first cycle."""
    slot = FIRST_SLOT + FAMILIES.index(family)
    return LOAD_BASE_CYCLES + bin(slot).count("1") + (POLL_PHASE - one_cycles) % POLL_CYCLES


def step_one_byte(family: Optional[str]) -> int:
    if family is None:
        return answers.UNKNOWN_BYTE
    return ENGINE1_SELECT | (FIRST_SLOT + FAMILIES.index(family))


def step_one_words(tree: dict, base: int) -> list:
    """`roster_tree.layout` with each representative member's byte replaced by
    its family's load command."""
    byte = {roster_tree.ANSWER_BYTES[m]: step_one_byte(f) for f, m in REPRESENTATIVE.items()}
    byte[answers.UNKNOWN_BYTE] = answers.UNKNOWN_BYTE
    return [(right, low if right else byte[low]) for right, low in roster_tree.layout(tree, base)]


# ------------------------------------------------------------- the repeating bus
def period_ns(waveform: traces.Waveform) -> int:
    return waveform.duration_ns + GAP_NS


def view(waveform: traces.Waveform, start_ns: int, length_ns: int) -> traces.Waveform:
    """What a listener that starts at `start_ns` of the repeating stream sees."""
    period = period_ns(waveform)
    first, last = start_ns // period, (start_ns + length_ns) // period
    wires = []
    for wire in waveform.wires:
        one = [e for e in wire.edges if e[0] < waveform.duration_ns]
        if one and one[-1][1] != wire.initial:
            one.append((waveform.duration_ns, wire.initial))   # the full gap is idle
        times = [t for t, _ in one]
        offset = start_ns - first * period
        at = bisect_right(times, offset)
        initial = one[at - 1][1] if at else wire.initial
        edges = []
        for k in range(first, last + 1):
            shift = k * period - start_ns
            edges.extend((t + shift, v) for t, v in (one[at:] if k == first else one)
                         if t + shift <= length_ns)
        wires.append(traces.Wire(initial, tuple(edges)))
    return traces.Waveform(tuple(wires), length_ns, waveform.time_resolution_ns)


def step_one_view(waveform: traces.Waveform) -> traces.Waveform:
    return view(waveform, 0, HORIZON_PERIODS * period_ns(waveform))


def step_two_view(waveform: traces.Waveform, start_ns: int) -> traces.Waveform:
    return view(waveform, start_ns, HORIZON_PERIODS * period_ns(waveform))


# ----------------------------------------------------------------- the model
def load_trees(path: Path = TREES_JSON) -> dict:
    doc = json.loads(path.read_text(encoding="utf-8"))
    return {"step_one": doc["step_one"]["tree"],
            "step_two": {f: doc["step_two"][f]["tree"] for f in FAMILIES}}


class TwoStep(NamedTuple):
    family: Optional[str]            # step one's verdict; None: unknown or nothing
    one_ns: Optional[int]            # step one's commit, stream time
    start_ns: Optional[int]          # step two's first cycle, stream time
    answer: Optional[str]            # the final answer
    commit_ns: Optional[int]         # the final commit, stream time


NO_ANSWER = TwoStep(None, None, None, None, None)


def classify(waveform: traces.Waveform, trees: dict) -> TwoStep:
    answer, one_ns = roster_tree.classify_with(trees["step_one"], step_one_view(waveform))
    if answer is None:
        return NO_ANSWER
    if answer == traces.UNKNOWN:
        return TwoStep(None, one_ns, None, traces.UNKNOWN, one_ns)
    family = roster.FAMILY[answer]
    start = one_ns + load_cycles(family, one_ns // CLK_NS) * CLK_NS
    answer, rel = roster_tree.classify_with(trees["step_two"][family], step_two_view(waveform, start))
    return TwoStep(family, one_ns, start, answer, None if rel is None else start + rel)


# ------------------------------------------------------------- stage rows
def write_stages(rows: dict, path) -> None:
    """`{trace_id: TwoStep}` as JSON lines.  `roster_members.read_results`
    reads the same file, ignoring the stage fields."""
    Path(path).write_text("".join(json.dumps({"trace_id": t, **g._asdict()}, sort_keys=True) + "\n"
                                  for t, g in rows.items()), encoding="utf-8")


def read_stages(path) -> dict:
    """`{trace_id: TwoStep}`.  Two rows for one trace are a `ValueError`, so
    overlapping shards cannot be scored by whichever row comes last."""
    stages = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row["trace_id"] in stages:
            raise ValueError(f"two results for trace {row['trace_id']}")
        stages[row["trace_id"]] = TwoStep(*(row[k] for k in TwoStep._fields))
    return stages


# ------------------------------------------------------------- scoring
def within_deadlines(waveform: traces.Waveform, got: TwoStep) -> TwoStep:
    """`got` as `two_step_protocol.json` reads it: each step has
    `HORIZON_PERIODS` periods from its own start, and a later commit is no
    answer.  Stages that cannot follow one another are a `ValueError`."""
    horizon = HORIZON_PERIODS * period_ns(waveform)
    if got.one_ns is None:
        if got != NO_ANSWER:
            raise ValueError(f"a later stage without step one's commit: {got}")
        return got
    if got.one_ns < 0:
        raise ValueError(f"step one commits before it starts: {got}")
    if got.family is None:
        if got != TwoStep(None, got.one_ns, None, traces.UNKNOWN, got.one_ns):
            raise ValueError(f"no family, but not step one's `unknown`: {got}")
    elif got.family not in FAMILIES:
        raise ValueError(f"{got.family!r} is not a family")
    elif got.start_ns is None or got.start_ns <= got.one_ns:
        raise ValueError(f"step two does not start after step one's commit: {got}")
    elif (got.answer is None) != (got.commit_ns is None):
        raise ValueError(f"an answer and a commit time come together: {got}")
    elif got.commit_ns is not None and got.commit_ns < got.start_ns:
        raise ValueError(f"step two commits before it starts: {got}")
    if got.one_ns > horizon:
        return NO_ANSWER
    if got.family is not None and got.commit_ns is not None and got.commit_ns > got.start_ns + horizon:
        return got._replace(answer=None, commit_ns=None)
    return got


def scored_rows(trace_set, stages: dict) -> list:
    """`[(trace, TwoStep)]` that every table is built from.  `stages` must hold
    exactly the traces of the set."""
    ids = {t.trace_id for t in trace_set}
    if set(stages) != ids:
        raise ValueError(f"results are not for exactly this set: missing {sorted(ids - set(stages))[:3]}, "
                         f"not in the set {sorted(set(stages) - ids)[:3]}")
    rows = []
    for trace in trace_set:
        try:
            rows.append((trace, within_deadlines(trace.waveform(), stages[trace.trace_id])))
        except ValueError as e:
            raise ValueError(f"{trace.trace_id}: {e}") from e
    return rows


def scoring_trace(trace):
    """The trace as the repeating bus, long enough for both steps."""
    wf = trace.waveform()
    length = (2 * HORIZON_PERIODS + 1) * period_ns(wf)
    stream = view(wf, 0, length)
    return dataclasses.replace(trace, wires=stream.wires, duration_ns=length)


def score_rows(rows):
    """`roster_members.score_members` on the repeating bus."""
    return roster_members.score_members(
        [scoring_trace(t) for t, _ in rows],
        [roster_members.MemberResult(t.trace_id, g.answer, g.commit_ns) for t, g in rows])


def summary(values: list) -> tuple:
    """`(median, p95, samples)` by `score.py`'s conventions: the median
    averages the two middle values, p95 is nearest-rank."""
    return statistics.median(values), score.percentile(values, 95), len(values)


def timing(rows) -> dict:
    """`{part: (median, p95, samples)}` in cycles over `(trace, TwoStep)` whose
    known member is named exactly (DR 0038's population)."""
    parts = {"step one": [], "load": [], "step two": [], "total": []}
    for trace, got in rows:
        if trace.label == traces.UNKNOWN or got.answer != trace.label:
            continue
        first = trace.waveform().first_edge_ns()
        parts["step one"].append((got.one_ns - first) / CLK_NS)
        parts["load"].append((got.start_ns - got.one_ns) / CLK_NS)
        parts["step two"].append((got.commit_ns - got.start_ns) / CLK_NS)
        parts["total"].append((got.commit_ns - first) / CLK_NS)
    return {name: summary(v) for name, v in parts.items() if v}


def unknown_timing(rows) -> dict:
    """Explicit `unknown` answers, from the first edge, by the step that gave
    them and whether the trace is unknown traffic."""
    groups = {}
    for trace, got in rows:
        first = trace.waveform().first_edge_ns()
        if got.answer != traces.UNKNOWN or first is None:
            continue
        key = (("step one" if got.family is None else "step two")
               + (", correct" if trace.label == traces.UNKNOWN else ", on known traffic"))
        groups.setdefault(key, []).append((got.commit_ns - first) / CLK_NS)
    return {k: summary(v) for k, v in sorted(groups.items())}


def format_rows(rows, title: str) -> str:
    """The report over `scored_rows`."""
    text = roster_members.format_report(score_rows(rows), title)
    text += "\n\nTimes over known members named exactly, cycles (median, p95, samples):\n"
    text += "".join(f"  {k}: {m:.0f}, {p:.0f}, {n}\n" for k, (m, p, n) in timing(rows).items())
    text += "\nTimes to an explicit unknown, cycles (median, p95, samples):\n"
    text += "".join(f"  {k}: {m:.0f}, {p:.0f}, {n}\n" for k, (m, p, n) in unknown_timing(rows).items())
    text += "\nStep-one verdicts by true label:\n"
    for label in roster.LABELS:
        said = [g.family or ("unknown" if g.answer else "no answer") for t, g in rows if t.label == label]
        text += f"  {label}: " + ", ".join(f"{k} {said.count(k)}" for k in sorted(set(said))) + "\n"
    return text


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="exit 1 unless the set's hash is the pinned one")
    parser.add_argument("--results", help="score this JSONL instead of the host model")
    parser.add_argument("--markdown", help="write the report as Markdown here")
    args = parser.parse_args(argv)

    trace_set = roster.generate_roster()
    if args.check:
        pinned = json.loads(roster.MANIFEST.read_text(encoding="utf-8"))["sets"][roster.ROSTER]
        if pinned["sha256"] != roster.set_digest(trace_set):
            print("roster set moved", file=sys.stderr)
            return 1
    if args.results:
        source = f"results from {Path(args.results).name}"
        stages = read_stages(args.results)
    else:
        source = "host model"
        trees = load_trees()
        stages = {t.trace_id: classify(t.waveform(), trees) for t in trace_set}
    text = format_rows(scored_rows(trace_set, stages), f"{roster.ROSTER} set, two steps, {source}")
    print(text)
    if args.markdown:
        Path(args.markdown).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
