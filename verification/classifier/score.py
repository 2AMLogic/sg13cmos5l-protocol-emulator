"""The scorer of the classifier contest (issue #864; the rule it feeds is #869).

The scorer reads a set of traces and one result per trace, and judges
them the same way whether a host model or firmware on the RTL produced
the results.

The result format
-----------------
``Result`` is ``(trace_id, answer, commit_ns)`` plus optional ``events``:
the first answer committed (a protocol name, ``"unknown"`` or None for no
answer), the time it was committed, and any later changes of that answer
as ``(time_ns, answer)`` pairs.  ``read_results`` reads the same thing
from JSON lines, which is how an RTL bench hands its answers over:

    {"trace_id": "test-uart-gen-00000", "answer": "uart", "commit_ns": 123456}

What counts as what
-------------------
* **Correct**: the answer is the label.  On "unknown" traffic that means
  answering "unknown" or not answering.
* **Wrong**: the answer is a protocol name other than the label.  A name
  given to "unknown" traffic is wrong, and so is any name given to a
  switched trace's segment other than the segment's own.
* **Unknown**: "unknown" on a known protocol.  No answer by the end of the
  trace counts as unknown too; the two are reported separately and
  summed in the matrix's "unknown" column.
* **Time to recognition**: ``commit_ns`` minus the time of the first
  edge, for correct protocol names only.  It is reported in microseconds
  and in the transmitter's bit times, as the median and the 95th
  percentile (nearest rank: the smallest value at or above 95 % of the
  samples).  A trace with no edge has no time, and no time is reported
  for "unknown" traffic, whose bit time does not exist.
* **Intervals**: the 95 % Wilson score interval on every proportion,
  with the counts beside it.

``score`` refuses a trace with a switch in it; ``score_switches`` scores
those (time to rejection of the old name and time to acceptance of the
new one, measured from the switch, and ``false_rejections`` counts
rejections on traffic whose protocol did not change).

    python3 verification/classifier/score.py --split test --baseline both
    python3 verification/classifier/score.py --split test --results run.jsonl
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classifier import baselines, generate, traces

CORRECT, WRONG, UNKNOWN_ANSWER = "correct", "wrong", "unknown"
Z95 = 1.959963984540054


@dataclass(frozen=True)
class Result:
    """One classifier's verdict on one trace.

    ``answer`` is a name in ``ANSWERS`` or None.  With an answer,
    ``commit_ns`` is when it was committed, in the trace's own time.
    ``events`` are later changes of the answer, in order, each strictly
    after the one before.
    """

    trace_id: str
    answer: Optional[str]
    commit_ns: Optional[int]
    events: tuple = ()

    def __post_init__(self):
        if not isinstance(self.trace_id, str) or not self.trace_id:
            raise ValueError("a result needs a trace_id")
        if self.answer is not None and self.answer not in traces.ANSWERS:
            raise ValueError(f"answer {self.answer!r} is not a protocol name, 'unknown' or None")
        if self.answer is None:
            if self.commit_ns is not None:
                raise ValueError("a result with no answer has no commit time")
        elif isinstance(self.commit_ns, bool) or not isinstance(self.commit_ns, int) or self.commit_ns < 0:
            raise ValueError(f"commit_ns must be a whole number of nanoseconds, not {self.commit_ns!r}")
        previous = self.commit_ns if self.commit_ns is not None else -1
        for event in self.events:
            try:
                t, answer = event
            except (TypeError, ValueError):
                raise ValueError(f"event {event!r} is not a (time_ns, answer) pair") from None
            if isinstance(t, bool) or not isinstance(t, int) or t <= previous:
                raise ValueError("events must be whole nanoseconds in increasing order after the answer")
            if answer not in traces.ANSWERS:
                raise ValueError(f"event answer {answer!r} is not a protocol name or 'unknown'")
            previous = t


def results_of(model, trace_set) -> list:
    """Run a host classifier (anything with ``classify(waveform)``) over a
    set; the model is shown ``trace.waveform()`` and nothing else."""
    out = []
    for trace in trace_set:
        answer, commit_ns = model.classify(trace.waveform())
        out.append(Result(trace.trace_id, answer, commit_ns))
    return out


def _result_obj(result: Result) -> dict:
    return {
        "trace_id": result.trace_id,
        "answer": result.answer,
        "commit_ns": result.commit_ns,
        "events": [[t, a] for t, a in result.events],
    }


def write_results(results, path) -> None:
    """Write results as JSON lines, one per trace."""
    Path(path).write_text(
        "".join(json.dumps(_result_obj(r), sort_keys=True) + "\n" for r in results)
    )


def read_results(data: str) -> list:
    """Read results from JSON lines (a file or a bench's output).  Blank
    lines are ignored; a malformed line is a ``ValueError``."""
    out = []
    for n, line in enumerate(data.splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            out.append(Result(obj["trace_id"], obj["answer"], obj["commit_ns"],
                              tuple((e[0], e[1]) for e in obj.get("events", []))))
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"result line {n} is malformed: {e}") from e
    return out


def read_results_from(path) -> list:
    return read_results(Path(path).read_text())


# ------------------------------------------------------------ statistics
def wilson(k: int, n: int) -> tuple:
    """The 95 % Wilson score interval for ``k`` out of ``n``; (None, None)
    when ``n`` is zero.  With zero counts the bounds are
    ``(0, z^2 / (n + z^2))``, and that upper bound is under 1 % from
    ``n`` = 299 on; with every count it is ``(n / (n + z^2), 1)``."""
    if n == 0:
        return (None, None)
    if k == 0:
        return (0.0, Z95 * Z95 / (n + Z95 * Z95))
    if k == n:
        return (n / (n + Z95 * Z95), 1.0)
    z2 = Z95 * Z95
    p = k / n
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = Z95 * (p * (1 - p) / n + z2 / (4 * n * n)) ** 0.5 / (1 + z2 / n)
    return (centre - half, centre + half)


def percentile(values, pct: int):
    """Nearest-rank percentile: the smallest value at or above ``pct``
    percent of the samples, or None with no samples."""
    if not values:
        return None
    ordered = sorted(values)
    rank = -(-(pct * len(ordered)) // 100)
    return ordered[min(rank, len(ordered)) - 1]


@dataclass(frozen=True)
class Rate:
    name: str
    k: int
    n: int
    lo: Optional[float]
    hi: Optional[float]

    @property
    def value(self):
        return self.k / self.n if self.n else None


@dataclass(frozen=True)
class Times:
    name: str
    n: int
    median_ns: Optional[float]
    p95_ns: Optional[float]
    median_bt: Optional[float]
    p95_bt: Optional[float]


@dataclass(frozen=True)
class Outcome:
    trace_id: str
    label: str
    answer: Optional[str]
    verdict: str
    no_answer: bool
    t_rec_ns: Optional[int]
    bit_times: Optional[float]


@dataclass
class Report:
    outcomes: list
    matrix: dict = field(default_factory=dict)
    no_answer: dict = field(default_factory=dict)
    rates: list = field(default_factory=list)
    times: list = field(default_factory=list)

    @property
    def wrong(self) -> int:
        return sum(o.verdict == WRONG for o in self.outcomes)


def judge(trace: traces.Trace, result: Optional[Result]) -> Outcome:
    """Classify one result against one trace.  ``answer`` is None when the
    classifier gave no answer by the end of the trace."""
    answer = None
    commit = None
    if result is not None and result.answer is not None:
        answer, commit = result.answer, result.commit_ns
        first = trace.waveform().first_edge_ns()
        if answer in traces.KNOWN and first is not None and commit < first:
            raise ValueError(
                f"{trace.trace_id}: {answer!r} committed at {commit} ns, before the first edge"
            )
        if commit > trace.duration_ns:
            answer = None
    no_answer = answer is None
    if trace.label == traces.UNKNOWN:
        verdict = WRONG if answer in traces.KNOWN else CORRECT
    elif answer == trace.label:
        verdict = CORRECT
    elif answer in traces.KNOWN:
        verdict = WRONG
    else:
        verdict = UNKNOWN_ANSWER
    t_rec = bit_times = None
    if verdict == CORRECT and trace.label != traces.UNKNOWN:
        first = trace.waveform().first_edge_ns()
        if first is not None:
            t_rec = commit - first
            bit_times = t_rec / trace.bit_time_ns
    return Outcome(trace.trace_id, trace.label, answer, verdict, no_answer, t_rec, bit_times)


def _pair(results) -> dict:
    by_id = {}
    for r in results:
        if r.trace_id in by_id:
            raise ValueError(f"two results for trace {r.trace_id}")
        by_id[r.trace_id] = r
    return by_id


def score(trace_set, results) -> Report:
    """Score a classifier's results over a set of traces.

    A trace with no result counts as no answer.  Traces that switch
    protocol are refused: ``score_switches`` scores those."""
    if any(t.switches for t in trace_set):
        raise ValueError("a trace with a protocol switch is scored by score_switches, not score")
    by_id = _pair(results)
    known_ids = {t.trace_id for t in trace_set}
    stray = set(by_id) - known_ids
    if stray:
        raise ValueError(f"results for traces that are not in the set: {sorted(stray)[:3]}")
    report = Report([judge(t, by_id.get(t.trace_id)) for t in trace_set])
    _matrix(report)
    _rates(report)
    _times(report)
    return report


def _matrix(report):
    """Rows are labels, columns answers; the "unknown" column holds both
    an "unknown" answer and no answer, and ``no_answer`` counts the
    latter alone."""
    for label in traces.ANSWERS:
        report.matrix[label] = {a: 0 for a in traces.ANSWERS}
        report.no_answer[label] = 0
    for o in report.outcomes:
        report.matrix[o.label][traces.UNKNOWN if o.no_answer else o.answer] += 1
        report.no_answer[o.label] += o.no_answer


def _count(report, label, verdict):
    return sum(o.label == label and o.verdict == verdict for o in report.outcomes)


def _times_for(report, name, label_match) -> Times:
    rows = [o for o in report.outcomes if o.verdict == CORRECT and o.t_rec_ns is not None
            and label_match(o.label)]
    ns = [o.t_rec_ns for o in rows]
    bt = [o.bit_times for o in rows]
    return Times(name, len(rows), _med(ns), percentile(ns, 95), _med(bt), percentile(bt, 95))


def _med(values):
    return statistics.median(values) if values else None


def _rates(report):
    total = len(report.outcomes)
    out = [Rate("wrong name, all traces", report.wrong, total, *wilson(report.wrong, total))]
    n_known = sum(o.label != traces.UNKNOWN for o in report.outcomes)
    for label in traces.KNOWN:
        n = sum(o.label == label for o in report.outcomes)
        k = _count(report, label, CORRECT)
        u = n - k - _count(report, label, WRONG)
        out.append(Rate(f"{label} named correctly", k, n, *wilson(k, n)))
        out.append(Rate(f"{label} answered unknown", u, n, *wilson(u, n)))
    k_all = sum(o.verdict == CORRECT and o.label != traces.UNKNOWN for o in report.outcomes)
    u_all = sum(o.label != traces.UNKNOWN and o.verdict == UNKNOWN_ANSWER for o in report.outcomes)
    out.append(Rate("known traffic named correctly", k_all, n_known, *wilson(k_all, n_known)))
    out.append(Rate("known traffic answered unknown", u_all, n_known, *wilson(u_all, n_known)))
    out.append(Rate("known traffic named wrong", report.wrong - _count(report, traces.UNKNOWN, WRONG),
                    n_known, *wilson(report.wrong - _count(report, traces.UNKNOWN, WRONG), n_known)))
    n_unknown = total - n_known
    named = _count(report, traces.UNKNOWN, WRONG)
    out.append(Rate("unknown traffic named (wrong)", named, n_unknown, *wilson(named, n_unknown)))
    out.append(Rate("unknown traffic answered unknown", n_unknown - named, n_unknown,
                    *wilson(n_unknown - named, n_unknown)))
    report.rates = out


def _times(report):
    report.times = [_times_for(report, label, lambda l, label=label: l == label) for label in traces.KNOWN]
    report.times.append(_times_for(report, "all known", lambda l: l != traces.UNKNOWN))


# ---------------------------------------------------------------- output
def _pct(rate: Rate) -> str:
    if rate.value is None:
        return "n/a"
    return f"{100 * rate.value:.2f} % [{100 * rate.lo:.2f}, {100 * rate.hi:.2f}]"


def _us(ns) -> str:
    return "n/a" if ns is None else f"{ns / 1000:.1f}"


def _num(x) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def format_report(report: Report) -> str:
    """The report as three Markdown tables: the confusion matrix, the
    rates with their intervals and counts, and the time to recognition."""
    out = []
    out.append("| label \\ answer | " + " | ".join(traces.ANSWERS) + " | no answer (of the unknown) |")
    out.append("|---|" + "---|" * (len(traces.ANSWERS) + 1))
    for label in traces.ANSWERS:
        row = report.matrix[label]
        out.append(f"| {label} | " + " | ".join(str(row[a]) for a in traces.ANSWERS)
                   + f" | {report.no_answer[label]} |")
    out.append("")
    out.append("| rate | value % [95 % Wilson] | k / n |")
    out.append("|---|---|---|")
    for rate in report.rates:
        out.append(f"| {rate.name} | {_pct(rate)} | {rate.k} / {rate.n} |")
    out.append("")
    out.append("| time to recognition (correct names only) | n | median µs | 95th µs | median bit times | 95th bit times |")
    out.append("|---|---|---|---|---|---|")
    for t in report.times:
        out.append(f"| {t.name} | {t.n} | {_us(t.median_ns)} | {_us(t.p95_ns)} | "
                   f"{_num(t.median_bt)} | {_num(t.p95_bt)} |")
    return "\n".join(out)


# ---------------------------------------------------------------- switches
@dataclass(frozen=True)
class PairTimes:
    name: str
    n: int
    defined: int
    median_ns: Optional[float]
    p95_ns: Optional[float]


@dataclass(frozen=True)
class SwitchReport:
    pairs: list
    wrong: int
    committed: int
    n: int


def _timeline(result: Optional[Result]) -> list:
    """``[(time_ns, answer)]``: every answer the classifier committed, in
    order; each replaced the one before."""
    if result is None or result.answer is None:
        return []
    return [(result.commit_ns, result.answer)] + list(result.events)


def _answer_at(timeline, t: int) -> Optional[str]:
    current = None
    for tt, answer in timeline:
        if tt > t:
            break
        current = answer
    return current


def score_switches(trace_set, results) -> SwitchReport:
    """Score traces that change protocol (#886).

    For each switch at time ``t`` from the old protocol to the new one:
    the classifier *held* the old name if that was its answer at ``t``.
    The **time to rejection** runs from ``t`` until its answer first
    becomes something else; it is undefined when the old name was not
    held or was never dropped.  The **time to acceptance** runs from
    ``t`` until its answer first becomes the new name; undefined when
    that never happens.  Every committed protocol name that differs from
    the protocol on the wires at that moment is a wrong name.
    """
    by_id = _pair(results)
    totals, reject, accept = {}, {}, {}
    wrong = committed = 0
    for trace in trace_set:
        if not trace.switches:
            raise ValueError(f"{trace.trace_id} has no switch: score it with score()")
        timeline = _timeline(by_id.get(trace.trace_id))
        segments = [(0, trace.label)] + list(trace.switches)
        for t, answer in timeline:
            if answer in traces.KNOWN:
                committed += 1
                wrong += answer != [label for start, label in segments if start <= t][-1]
        for index, (t, new_label) in enumerate(trace.switches):
            key = f"{segments[index][1]} to {new_label}"
            totals[key] = totals.get(key, 0) + 1
            reject.setdefault(key, [])
            accept.setdefault(key, [])
            old = segments[index][1]
            if _answer_at(timeline, t) == old:
                later = [tt for tt, answer in timeline if tt > t and answer != old]
                if later:
                    reject[key].append(later[0] - t)
            taken = [tt for tt, answer in timeline if tt >= t and answer == new_label]
            if taken:
                accept[key].append(taken[0] - t)
    pairs = []
    for key in sorted(totals):
        pairs.append(_pair_times(f"{key}: reject", totals[key], reject[key]))
        pairs.append(_pair_times(f"{key}: accept", totals[key], accept[key]))
    return SwitchReport(pairs, wrong, committed, len(trace_set))


def _pair_times(name, n, values) -> PairTimes:
    return PairTimes(name, n, len(values), _med(values), percentile(values, 95))


def false_rejections(trace_set, results) -> tuple:
    """``(count, hours)``: how often a classifier dropped a protocol name
    it had got right on traffic whose protocol did not change, over the
    total duration in hours of the traces with no switch."""
    by_id = _pair(results)
    count = 0
    ns = 0
    for trace in trace_set:
        if trace.switches:
            continue
        ns += trace.duration_ns
        timeline = _timeline(by_id.get(trace.trace_id))
        if trace.label != traces.UNKNOWN and timeline and timeline[0][1] == trace.label:
            count += any(answer != trace.label for _, answer in timeline[1:])
    return (count, ns / 3.6e12)


def format_switch_report(report: SwitchReport, steady=None) -> str:
    out = ["| switch | traces | defined | median µs | 95th µs |", "|---|---|---|---|---|"]
    for p in report.pairs:
        out.append(f"| {p.name} | {p.n} | {p.defined} | {_us(p.median_ns)} | {_us(p.p95_ns)} |")
    out.append("")
    out.append(f"Wrong names on switched traces: {report.wrong} of {report.committed} "
               f"committed names, over {report.n} traces.")
    if steady is not None:
        count, hours = steady
        if hours:
            out.append(f"False rejections on steady traffic: {count} in {hours:.3f} h "
                       f"({count / hours:.3f} per hour; with none seen, the 95 % upper bound "
                       f"is about {3.0 / hours:.3f} per hour).")
        else:
            out.append("False rejections on steady traffic: no steady traffic in this set.")
    return "\n".join(out)


# -------------------------------------------------------------------- CLI
def _main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Score a classifier on a trace set.")
    parser.add_argument("--split", choices=(generate.TRAIN, generate.TEST, generate.SWITCH),
                        default=generate.TEST)
    parser.add_argument("--results", help="JSON lines from a classifier run (default: the baselines)")
    parser.add_argument("--baseline", choices=("always-unknown", "bit-width", "both"), default="both")
    parser.add_argument("--check", action="store_true",
                        help="first verify that the set matches the hash pinned in test_set.json")
    args = parser.parse_args(argv)
    trace_set = generate.set_for(args.split)
    if args.check:
        frozen = generate.pinned()["sets"].get(args.split)
        if frozen is None or frozen["sha256"] != traces.set_digest(trace_set):
            print(f"{args.split}: the regenerated set does not match the pinned hash", file=sys.stderr)
            return 1
    if args.results:
        runs = [(f"results from {args.results}", read_results_from(args.results))]
    else:
        models = {"always-unknown": baselines.AlwaysUnknown, "bit-width": baselines.BitWidthGuess}
        chosen = list(models) if args.baseline == "both" else [args.baseline]
        runs = [(models[name].name, results_of(models[name](), trace_set)) for name in chosen]
    steady = [t for t in trace_set if not t.switches]
    switched = [t for t in trace_set if t.switches]
    for name, results in runs:
        print(f"## {name} on the {args.split} set ({len(trace_set)} traces)\n")
        if steady:
            print(format_report(score(steady, results)))
        if switched:
            print(format_switch_report(score_switches(switched, results),
                                       false_rejections(steady, results) if steady else None))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
