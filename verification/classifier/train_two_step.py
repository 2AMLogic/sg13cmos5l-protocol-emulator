"""Fit the two-step trees (issue #891) into `two_step_trees.json`.

    python3 verification/classifier/train_two_step.py --write
    python3 verification/classifier/train_two_step.py --check   # exit 1 on a difference

`roster-v4` is never generated or read here: the seeds are
`train_roster_tree.py`'s, and so are the CART, the word budget and the
coverage weights.  Step one is fitted on the family of each fit trace as seen
on the repeating bus.  Each step-two tree is fitted on what that image would
see: the bus from `NOMINAL_LOAD_CYCLES` after step one's commit, over the
traces of its family and the traces step one wrongly routes to it (labelled
`unknown`).  Candidates are chosen on the validation seeds: fewest wrong
labels, then most exact ones, then the smallest weight and purity.

Standard library only; deterministic.
"""

from __future__ import annotations

import argparse
import sys
from multiprocessing import Pool
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "firmware" / "tools"))

from classifier import roster, roster_tree, traces, two_step
from classifier import train_roster_tree as base_train

FIT, VALIDATION = base_train.FIT_SEEDS, base_train.VALIDATION_SEEDS
_STEP_ONE: dict = {}


def one_rows(seed: int) -> list:
    """`(label, prepared)` of each trace on the repeating bus, from its start."""
    return [(t.label, roster_tree.prepare(two_step.step_one_view(t.waveform())))
            for t in roster.generate_roster(seed)]


def two_rows(job) -> list:
    """`(family, label, prepared)` for every step-two image a trace can reach."""
    seed, tree = job
    out = []
    for t in roster.generate_roster(seed):
        wf = t.waveform()
        answer, commit = roster_tree.classify_with(tree, two_step.step_one_view(wf))
        if commit is None:
            continue
        said = None if answer == traces.UNKNOWN else roster.FAMILY[answer]
        true = None if t.label == traces.UNKNOWN else roster.FAMILY[t.label]
        start = commit + two_step.NOMINAL_LOAD_CYCLES * two_step.CLK_NS
        prepared = roster_tree.prepare(two_step.step_two_view(wf, start))
        for family in {said, true} - {None}:
            out.append((family, t.label if family == true else traces.UNKNOWN, prepared))
    return out


def fit_tree(fit: list, validation: list, wanted: list, budget: int):
    """The chosen `(tree, report)` for rows `(label, prepared)`; the tree can
    answer every label in `wanted`."""
    usable = [(label, (*p.values, p.min_fp7)) for label, p in fit if p is not None]
    X = [x for _, x in usable]
    y = [base_train.CLASSES.index(label) for label, _ in usable]
    candidates = []
    for weight in (1,) + base_train.COVERAGE_WEIGHTS:
        extra = []
        if weight > 1:
            missing = candidates[0][1]["missing"] or wanted
            extra = [i for i, (label, _) in enumerate(usable) if label in missing] * (weight - 1)
        for purity in base_train.PURITIES:
            tree = base_train.grow(X + [X[i] for i in extra], y + [y[i] for i in extra], purity, budget)
            said = [roster_tree.classify_prepared(tree, p)[0] or traces.UNKNOWN for _, p in validation]
            words = roster_tree.layout(tree, 0)
            emitted = {roster_tree.BYTE_TO_ANSWER[low] for right, low in words if not right}
            candidates.append((tree, {
                "purity": purity, "coverage_weight": weight, "tree_words": len(words),
                "traces": len(validation),
                "wrong": sum(a != label for a, (label, _) in zip(said, validation)),
                "exact": sum(a == label != traces.UNKNOWN for a, (label, _) in zip(said, validation)),
                "missing": sorted(set(wanted) - emitted),
            }))
    eligible = [c for c in candidates if not c[1]["missing"]]
    if not eligible:
        raise ValueError(f"no candidate emits all of {wanted}")
    return min(eligible, key=lambda c: (c[1]["wrong"], -c[1]["exact"],
                                        c[1]["coverage_weight"], c[1]["purity"]))


def build(jobs: int = 2) -> dict:
    import gen_classify_roster

    budget = gen_classify_roster.MAX_WORDS - gen_classify_roster.code_words()

    def as_family(rows):
        return [(label if label == traces.UNKNOWN else two_step.REPRESENTATIVE[roster.FAMILY[label]], p)
                for label, p in rows]

    with Pool(jobs) as pool:
        parts = pool.map(one_rows, FIT + VALIDATION)
        fit = as_family(r for part in parts[:len(FIT)] for r in part)
        validation = as_family(r for part in parts[len(FIT):] for r in part)
        wanted = list(two_step.REPRESENTATIVE.values()) + [traces.UNKNOWN]
        tree, report = fit_tree(fit, validation, wanted, budget)
        doc = {"issue": 891, "fit_seeds": list(FIT), "validation_seeds": list(VALIDATION),
               "tree_word_budget": budget, "step_one": {"chosen": report, "tree": tree},
               "step_two": {}}
        parts = pool.map(two_rows, [(seed, tree) for seed in FIT + VALIDATION])
    for family in two_step.FAMILIES:
        def mine(chunk):
            return [(label, p) for part in chunk for f, label, p in part if f == family]
        wanted = [m for m in roster.MEMBERS if roster.FAMILY[m] == family] + [traces.UNKNOWN]
        tree, report = fit_tree(mine(parts[:len(FIT)]), mine(parts[len(FIT):]), wanted, budget)
        doc["step_two"][family] = {"chosen": report, "tree": tree}
        print(family, report, file=sys.stderr, flush=True)
    return doc


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true")
    group.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    doc = build()
    text = base_train.canonical(doc)
    if args.check:
        if two_step.TREES_JSON.read_text(encoding="utf-8") != text:
            print("two_step_trees.json differs from a refit", file=sys.stderr)
            return 1
        print("two_step_trees.json matches a refit")
        return 0
    two_step.TREES_JSON.write_text(text, encoding="utf-8")
    print(doc["step_one"]["chosen"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
