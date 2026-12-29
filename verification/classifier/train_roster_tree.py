"""Fit the roster-capable one-step tree (issue #891) into `roster_tree.json`.

    python3 verification/classifier/train_roster_tree.py --write
    python3 verification/classifier/train_roster_tree.py --check   # exit 1 on a difference

**`roster-v4` is never generated or read here.**  Traffic comes from
`roster.py`'s generator at other seeds: `FIT_SEEDS` to grow the trees,
`VALIDATION_SEEDS` to choose among them.  It is the same generator as
`roster-v4`'s, so `roster-v4` is held out from the fit but is not an
independent source.

Fitting: CART (Gini), grown best-split-first.  A split is kept only if the
tree, with same-answer sibling leaves merged and identical right subtrees
shared, still fits the program memory left by the fixed code.  One tree is
grown per leaf-purity threshold in `PURITIES`: a leaf whose majority label
has a smaller share answers `unknown`. If the unweighted, zero-purity tree
cannot emit some names, refit with those labels upweighted on fit data.

A candidate must have a leaf for every member and `unknown` in its encoded
image. Validation uses the same commit deadline as the host model. Of the
eligible trees that meet DR 0036's
minimum-recognition floor (every family named on at least 50 % of its member
traces, every member named at least once), the one with the fewest wrong
names by #869's rule, then the most members named exactly on at least half of
their traces.  If none meets the floor, the fewest unmet floor conditions
come first.

Standard library only; deterministic.
"""

from __future__ import annotations

import argparse
import heapq
import json
import sys
from multiprocessing import Pool
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "firmware" / "tools"))

from classifier import roster, roster_tree, traces

FIT_SEEDS = tuple(range(100, 140))
VALIDATION_SEEDS = tuple(range(200, 210))
PURITIES = (0.0, 0.5, 0.7, 0.8, 0.9)
MIN_LEAF = 5
COVERAGE_WEIGHTS = (2, 4)

CLASSES = roster.LABELS
FEATURE_NAMES = roster_tree.FEATURES + ("min_fp7",)
MAX_THRESHOLD = {name: 8 for name in roster_tree.FEATURES}
MAX_THRESHOLD["min_fp7"] = 0x7F


def rows_of_seed(seed: int) -> list:
    """Cache the capture, features and deadline once per trace."""
    return [(trace.label, roster_tree.prepare(trace.waveform()))
            for trace in roster.generate_roster(seed)]


def best_split(X, y, rows):
    """`(gain, feature index, threshold)`: rows with `x >= threshold` go right."""
    total = [0] * len(CLASSES)
    for r in rows:
        total[y[r]] += 1
    n = len(rows)
    base = sum(c * c for c in total) / n
    best = None
    for f, name in enumerate(FEATURE_NAMES):
        by_value: dict = {}
        for r in rows:
            counts = by_value.get(X[r][f])
            if counts is None:
                counts = by_value[X[r][f]] = [0] * len(CLASSES)
            counts[y[r]] += 1
        values = sorted(by_value)
        left = [0] * len(CLASSES)
        nl = 0
        for low, high in zip(values, values[1:]):
            for k, c in enumerate(by_value[low]):
                left[k] += c
                nl += c
            threshold = min(high, MAX_THRESHOLD[name])
            if threshold <= low or nl < MIN_LEAF or n - nl < MIN_LEAF:
                continue
            gain = (sum(c * c for c in left) / nl
                    + sum((t - c) * (t - c) for t, c in zip(total, left)) / (n - nl) - base)
            if gain > 1e-9 and (best is None or gain > best[0]):
                best = (gain, f, threshold)
    return best


class Node:
    def __init__(self, rows):
        self.rows = rows
        self.split = None          # (feature index, threshold, left, right)


def export(node, y, purity: float) -> dict:
    if node.split is None:
        counts = [0] * len(CLASSES)
        for r in node.rows:
            counts[y[r]] += 1
        top = max(range(len(CLASSES)), key=lambda k: (counts[k], -k))
        answer = CLASSES[top] if counts[top] >= purity * len(node.rows) else traces.UNKNOWN
        return {"answer": answer}
    f, threshold, left, right = node.split
    a, b = export(left, y, purity), export(right, y, purity)
    if a == b:
        return a
    return {"feature": FEATURE_NAMES[f], "threshold": threshold, "left": a, "right": b}


def grow(X, y, purity: float, budget: int) -> dict:
    root = Node(list(range(len(y))))
    heap: list = []
    order = 0

    def push(node):
        nonlocal order
        found = best_split(X, y, node.rows)
        if found:
            heapq.heappush(heap, (-found[0], order, node, found))
            order += 1

    push(root)
    while heap:
        _, _, node, (_, f, threshold) = heapq.heappop(heap)
        left = Node([r for r in node.rows if X[r][f] < threshold])
        right = Node([r for r in node.rows if X[r][f] >= threshold])
        node.split = (f, threshold, left, right)
        if len(roster_tree.layout(export(root, y, purity), 0)) > budget:
            node.split = None
            continue
        push(left)
        push(right)
    return export(root, y, purity)


def validate(tree: dict, rows) -> dict:
    """Score validation answers committed by the end of their traces."""
    named = {m: [0, 0, 0] for m in roster.MEMBERS}          # total, exact, family
    wrong = 0
    for label, prepared in rows:
        answer, _ = roster_tree.classify_prepared(tree, prepared)
        answered = answer not in (None, traces.UNKNOWN)
        if label != traces.UNKNOWN:
            named[label][0] += 1
            named[label][1] += answer == label
            if answered and roster.FAMILY[answer] == roster.FAMILY[label]:
                named[label][2] += 1
        if answered and answer != label:
            wrong += 1
    unmet = sum(f == 0 for _, _, f in named.values())
    for family in roster.FAMILIES:
        total = sum(named[m][0] for m in roster.MEMBERS if roster.FAMILY[m] == family)
        hit = sum(named[m][2] for m in roster.MEMBERS if roster.FAMILY[m] == family)
        unmet += 2 * hit < total
    return {
        "traces": len(rows), "wrong": wrong, "unmet_floor_conditions": unmet,
        "member_named_exactly": sum(e for _, e, _ in named.values()),
        "known_traces": sum(t for t, _, _ in named.values()),
        "members_at_least_half": sum(t > 0 and 2 * e >= t for t, e, _ in named.values()),
    }


def choice_key(report: dict):
    return (report["unmet_floor_conditions"], report["wrong"], -report["members_at_least_half"])


def select_candidate(candidates):
    eligible = [candidate for candidate in candidates if not candidate[1]["missing_answers"]]
    if not eligible:
        raise ValueError("no candidate can emit every roster member and unknown")
    return min(eligible, key=lambda candidate: (
        choice_key(candidate[1]), candidate[1]["coverage_weight"], candidate[1]["purity"]
    ))


def build(jobs: int = 2) -> dict:
    import gen_classify_roster

    base = gen_classify_roster.code_words()
    budget = gen_classify_roster.MAX_WORDS - base
    with Pool(jobs) as pool:
        parts = pool.map(rows_of_seed, FIT_SEEDS + VALIDATION_SEEDS)
    fit = [row for part in parts[:len(FIT_SEEDS)] for row in part]
    validation = [row for part in parts[len(FIT_SEEDS):] for row in part]
    usable = [(label, (*prepared.values, prepared.min_fp7))
              for label, prepared in fit if prepared is not None]
    X = [x for _, x in usable]
    y = [CLASSES.index(label) for label, _ in usable]

    def evaluate(tree, purity, weight):
        words = roster_tree.layout(tree, base)
        report = validate(tree, validation)
        report.update(purity=purity, coverage_weight=weight, tree_words=len(words),
                      missing_answers=roster_tree.missing_answers(words))
        return tree, report

    candidates = [evaluate(grow(X, y, purity, budget), purity, 1) for purity in PURITIES]
    missing = candidates[0][1]["missing_answers"]  # zero-purity, unweighted fit
    if missing:
        extra = [index for index, (label, _) in enumerate(usable) if label in missing]
        for weight in COVERAGE_WEIGHTS:
            # Replicate fit rows to give the missing labels more weight in CART.
            weighted_X = X + [X[index] for index in extra] * (weight - 1)
            weighted_y = y + [y[index] for index in extra] * (weight - 1)
            candidates.extend(evaluate(grow(weighted_X, weighted_y, purity, budget), purity, weight)
                              for purity in PURITIES)
    tree, chosen = select_candidate(candidates)
    return {
        "issue": 891,
        "fit_seeds": list(FIT_SEEDS), "validation_seeds": list(VALIDATION_SEEDS),
        "fit_traces": len(fit), "tree_word_budget": budget,
        "upweighted_labels": missing, "candidates": [report for _, report in candidates],
        "chosen_purity": chosen["purity"], "chosen_coverage_weight": chosen["coverage_weight"],
        "tree": tree,
    }


def canonical(doc: dict) -> str:
    return json.dumps(doc, indent=1, sort_keys=True) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true")
    group.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    text = canonical(build())
    if args.check:
        if roster_tree.TREE_JSON.read_text(encoding="utf-8") != text:
            print("roster_tree.json differs from a refit", file=sys.stderr)
            return 1
        print("roster_tree.json matches a refit")
        return 0
    roster_tree.TREE_JSON.write_text(text, encoding="utf-8")
    print(json.dumps(json.loads(text)["candidates"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
