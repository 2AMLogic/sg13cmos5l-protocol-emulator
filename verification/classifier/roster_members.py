"""Score answers given in roster member names (issue #891).

`roster.py` scores the five names `classify_rules.asm` can say.
`classify_roster.asm` can say all sixteen members.  This module judges such
answers by the same committed readings and reuses `roster.py`'s rates, times
and report unchanged: `roster.py` is pinned by hash in the baseline's record,
so it is extended from here and not edited.

    python3 verification/classifier/roster_members.py --check          # host model
    python3 verification/classifier/roster_members.py --results F      # an RTL run

Standard library + `classifier.{roster,roster_tree,score,traces}`.
"""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classifier import roster, roster_tree, score, traces


@dataclass(frozen=True)
class MemberResult:
    """`score.Result` for a classifier that answers in roster member names."""

    trace_id: str
    answer: Optional[str]
    commit_ns: Optional[int]
    events: tuple = ()

    def __post_init__(self):
        if self.answer is not None and self.answer not in roster.LABELS:
            raise ValueError(f"answer {self.answer!r} is not a roster member, 'unknown' or None")
        if (self.answer is None) != (self.commit_ns is None):
            raise ValueError("an answer and a commit time come together")


def read_results(path) -> list:
    """JSON lines of `MemberResult` (`score.write_results` writes them)."""
    rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    return [MemberResult(r["trace_id"], r["answer"], r["commit_ns"]) for r in rows]


def judge(trace, result) -> roster.RosterOutcome:
    """`roster.judge_roster` with the answer already a member name."""
    checked = result
    if result is not None and result.answer not in (None, traces.UNKNOWN):
        # `score.judge` knows #864's names only; any protocol name gets the same commit checks
        checked = score.Result(result.trace_id, "uart", result.commit_ns)
    base = score.judge(trace, checked)
    answer = None if base.answer is None else result.answer
    family = None if trace.label == traces.UNKNOWN else roster.FAMILY[trace.label]
    if answer is None or answer == traces.UNKNOWN:
        verdict = roster.UNKNOWN_ANSWER
        strict = score.CORRECT if family is None else score.UNKNOWN_ANSWER
    elif answer == trace.label:
        verdict, strict = roster.MEMBER, score.CORRECT
    elif roster.FAMILY[answer] == family:
        verdict, strict = roster.FAMILY_OK, score.WRONG
    else:
        verdict, strict = roster.WRONG, score.WRONG
    t_rec = bit_times = None
    if verdict in (roster.MEMBER, roster.FAMILY_OK):
        first = trace.waveform().first_edge_ns()
        if first is not None:
            t_rec = result.commit_ns - first
            bit_times = t_rec / trace.bit_time_ns
    return roster.RosterOutcome(trace.trace_id, trace.label, family, answer, verdict, base.no_answer,
                                strict, t_rec, bit_times, trace.param("kind"))


@contextmanager
def _member_vocabulary():
    """`roster.py`'s matrices and tables, with member names as the answers."""
    saved = roster.ANSWER_NAMES, roster.ANSWER_FAMILY
    roster.ANSWER_NAMES, roster.ANSWER_FAMILY = roster.LABELS, dict(roster.FAMILY)
    try:
        yield
    finally:
        roster.ANSWER_NAMES, roster.ANSWER_FAMILY = saved


def score_members(trace_set, results) -> roster.RosterReport:
    by_id = score._pair(results)
    stray = set(by_id) - {t.trace_id for t in trace_set}
    if stray:
        raise ValueError(f"results for traces that are not in the set: {sorted(stray)[:3]}")
    report = roster.RosterReport([judge(t, by_id.get(t.trace_id)) for t in trace_set])
    with _member_vocabulary():
        roster._matrices(report)
    roster._rates(report)
    roster._times(report)
    return report


def format_report(report, title: str) -> str:
    with _member_vocabulary():
        return roster.format_report(report, title)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="exit 1 unless the set's hash is the pinned one")
    parser.add_argument("--results", help="score this JSONL instead of the host model")
    parser.add_argument("--json", help="write the report as JSON here")
    parser.add_argument("--markdown", help="write the report as Markdown here")
    args = parser.parse_args(argv)

    trace_set = roster.generate_roster()
    if args.check:
        pinned = json.loads(roster.MANIFEST.read_text(encoding="utf-8"))["sets"][roster.ROSTER]
        if pinned["sha256"] != roster.set_digest(trace_set) or pinned["traces"] != len(trace_set):
            print("roster set moved", file=sys.stderr)
            return 1
    if args.results:
        results = read_results(args.results)
        title = f"{roster.ROSTER} set, results from {Path(args.results).name}"
    else:
        results = [MemberResult(t.trace_id, *roster_tree.classify(t.waveform())) for t in trace_set]
        title = f"{roster.ROSTER} set, host model tree"
    report = score_members(trace_set, results)
    text = format_report(report, title)
    print(text)
    if args.json:
        Path(args.json).write_text(json.dumps(roster.report_obj(report), indent=1, sort_keys=True) + "\n",
                                   encoding="utf-8")
    if args.markdown:
        Path(args.markdown).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
