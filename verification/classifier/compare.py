"""Score the learned candidates against each other and the baselines (issue #868).

The table the issue asks for -- wrong names, unknown rate, time to
recognition and table size -- for every host model, on the validation split
by default:

    python3 verification/classifier/compare.py
    python3 verification/classifier/compare.py --split fit         # how much is memorised
    python3 verification/classifier/compare.py --split train --matrices

The test split is refused: #869 owns the one-shot comparison there, and the
weights and margins were committed (this file's ``learned.json``) before any
of them ran on a test trace.  ``--split test`` says so and exits 2.

Also reported, because the port cares: the same models on the events a poll
phase that rounds the other way would give (``features.jitter_events``),
which is the width error the firmware's sampler cannot avoid.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classifier import baselines, features, generate, models, score, split, train, traces

SPLITS = ("validation", "fit", "train")


def summary(report: score.Report) -> dict:
    rates = {r.name: r for r in report.rates}
    times = {t.name: t for t in report.times}
    all_known = times["all known"]
    return dict(
        wrong=report.wrong, n=len(report.outcomes),
        named=rates["known traffic named correctly"].k,
        known=rates["known traffic named correctly"].n,
        unknown=rates["known traffic answered unknown"].k,
        false_names=rates["unknown traffic named (wrong)"].k,
        unknown_correct=rates["unknown traffic answered unknown"].k,
        unknown_n=rates["unknown traffic named (wrong)"].n,
        median_us=None if all_known.median_ns is None else all_known.median_ns / 1000,
        p95_us=None if all_known.p95_ns is None else all_known.p95_ns / 1000,
        median_bt=all_known.median_bt, p95_bt=all_known.p95_bt,
    )


def table_size(model) -> str:
    if isinstance(model, models.ScoreTable):
        if model.shape == "firmware":
            return f"5 x ({model.n_columns} + 1) x 2 bit = {model.table_bytes()} B (27 words)"
        weights = models.N_CLASSES * (model.n_columns + 1)
        return f"{weights} x 4 bit = {model.table_bytes()} B"
    if isinstance(model, models.DecisionTree):
        def count(node):
            return 1 if node[0] < 0 else 1 + count(node[2]) + count(node[3])
        return f"{count(model.nodes)} nodes"
    if isinstance(model, models.Forest):
        def count(node):
            return 1 if node[0] < 0 else 1 + count(node[2]) + count(node[3])
        return f"{sum(count(t) for t in model.trees)} nodes, {len(model.bins)} real inputs"
    return "-"


def candidates(doc: dict, references=None) -> dict:
    """``{name: model}`` with the baselines first, then the candidates in
    the order the issue lists them, then the two references (``Forest``
    models refitted by :func:`train.refit_references`)."""
    out = {"always-unknown (baseline)": baselines.AlwaysUnknown(),
           "bit-width (baseline)": baselines.BitWidthGuess()}
    out.update(models.candidates(doc))
    if references:
        out.update(references)
    return out


def run(trace_set, references, jitter: int = 0, doc: dict | None = None):
    """``[(name, summary, table size, results)]`` over ``trace_set``; with
    ``jitter`` every measured width is moved by that many polls first
    (the baselines read the exact waveform and do not move)."""
    if doc is None:
        doc = models.load()
    events = [features.events(t.waveform()) for t in trace_set]
    if jitter:
        events = [features.jitter_events(ev, jitter) for ev in events]
    fw_events = None
    cand_map = candidates(doc, references)
    if any(isinstance(m, models.ScoreTable) and m.shape == "firmware" for m in cand_map.values()):
        fw_events = [features.firmware_events(t.waveform(), jitter_polls=jitter) for t in trace_set]
    out = []
    for name, model in cand_map.items():
        results = []
        for idx, (trace, ev) in enumerate(zip(trace_set, events)):
            if isinstance(model, baselines.BASELINES):
                answer, commit = model.classify(trace.waveform())
            elif isinstance(model, models.ScoreTable) and model.shape == "firmware":
                answer, commit = model.classify_firmware(fw_events[idx])
            else:
                answer, commit = model.classify_events(ev)
            results.append(score.Result(trace.trace_id, answer, commit))
        out.append((name, summary(score.score(trace_set, results)), table_size(model), results))
    return out


def markdown(rows) -> str:
    out = ["| model | wrong names (of all) | known named | known answered unknown | unknown traffic named (wrong) | median time to recognition | 95th | in bit times (median / 95th) | table size |",
           "|---|---|---|---|---|---|---|---|---|"]
    for name, s, size, _ in rows:
        us = lambda v: "n/a" if v is None else f"{v:.1f} µs"
        num = lambda v: "n/a" if v is None else f"{v:.1f}"
        out.append(f"| {name} | {s['wrong']} / {s['n']} | {s['named']} / {s['known']} | {s['unknown']} / {s['known']} | "
                   f"{s['false_names']} / {s['unknown_n']} | {us(s['median_us'])} | {us(s['p95_us'])} | "
                   f"{num(s['median_bt'])} / {num(s['p95_bt'])} | {size} |")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--split", choices=SPLITS + ("test",), default="validation")
    ap.add_argument("--matrices", action="store_true", help="print each model's confusion matrix")
    ap.add_argument("--jitter", action="store_true",
                    help="also score every width moved by one poll either way")
    args = ap.parse_args(argv)
    if args.split == "test":
        print("compare.py: the test split belongs to #869's one-shot comparison; "
              "this tool reads fit, validation and train only.", file=sys.stderr)
        return 2
    training = generate.generate(generate.TRAIN)
    digest = traces.set_digest(training)
    doc = models.load()
    if doc["training"]["sha256"] != digest:
        print(f"learned.json was fitted on training set {doc['training']['sha256']}, "
              f"but the training set now hashes to {digest}; rerun train.py --write",
              file=sys.stderr)
        return 1
    fit, validation = split.carve(training)
    references = train.refit_references(train.Prepared(fit), doc)
    sets = {"validation": [validation], "fit": [fit],
            "train": [validation, fit]}[args.split]
    for part in sets:
        rows = run(part, references, doc=doc)
        label = "validation" if part is validation else "fit"
        print(f"\n## {label} split ({len(part)} traces; training set {digest[:12]})\n")
        print(markdown(rows))
        if args.matrices:
            for name, _, _, results in rows:
                report = score.score(part, results)
                print(f"\n{name}:\n\n{score.format_report(report)}\n")
    if args.jitter:
        print("\n## widths moved by one poll either way (validation split)\n")
        print("| model | wrong -1 poll | unknown -1 | wrong +1 poll | unknown +1 |")
        print("|---|---|---|---|---|")
        minus = run(validation, references, -1, doc=doc)
        plus = run(validation, references, 1, doc=doc)
        for (n1, a, _, _), (n2, b, _, _) in zip(minus, plus):
            print(f"| {n1} | {a['wrong']} | {a['unknown']} | {b['wrong']} | {b['unknown']} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
