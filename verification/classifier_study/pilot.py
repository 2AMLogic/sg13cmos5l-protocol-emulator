#!/usr/bin/env python3
"""Issue #910 pilot: is there an effect of going through a large model?

Read ``PILOT_PLAN.md`` first: it fixes the data, arms, tuning budget, metric,
intervals and the go/no-go rule.  Standard library only.

    python3 verification/classifier_study/pilot.py --config study --out DIR
    python3 verification/classifier_study/pilot.py --print-hashes
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

VERIFICATION = Path(__file__).resolve().parent.parent
for _p in (str(VERIFICATION), str(VERIFICATION.parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from classifier_study import compress, harness, pilot_report  # noqa: E402
from classifier_study import pilot_kernel as kernel  # noqa: E402

SCHEMA = kernel.SCHEMA
ARMS = ("direct", "distilled", "compressed", "direct_rules")
RULE_ARMS = ("compressed", "direct_rules")
BUDGETS = (128, 256)

CONFIGS = {
    "study": {
        "data_seed": 910_001,
        "per_kind": None,
        "model_seeds": tuple(range(910_101, 910_111)),
        "trials": 24,
        "teacher_trials": 24,
        "image_checks": 20,
        "bootstrap": 8000,
    },
    # Lint self-test only: far too small to say anything.
    "tiny": {
        "data_seed": 910_901,
        "per_kind": {"train": 3, "validation": 2, "test": 2},
        "model_seeds": (910_911,),
        "trials": 2,
        "teacher_trials": 1,
        "image_checks": 3,
        "bootstrap": 100,
    },
}


def layouts_for(budget: int):
    """Every feature subset containing `pulse_band` whose table fits."""
    cap = kernel.max_tokens(budget)
    rest = range(1, SCHEMA.num_features)
    subsets = [(0,) + tuple(f for i, f in enumerate(rest) if mask >> i & 1) for mask in range(1 << len(rest))]
    return [s for s in subsets if SCHEMA.num_tokens(s) <= cap]


def draw_trials(seed: int, budget: int, trials: int):
    """The shared hyperparameter draws: every arm gets exactly this list."""
    rng = random.Random(f"pilot-trials:{seed}:{budget}")
    layouts = layouts_for(budget)
    return [
        {
            "layout": rng.choice(layouts),
            "scale": rng.uniform(3.0, 9.0),
            "drift": rng.randrange(4),
            "threshold": rng.randint(28, 56),
            "passes": rng.choice((0, 1, 2, 4)),
            "u": rng.random(),
            "v": rng.random(),
        }
        for _ in range(trials)
    ]


def _clamp(value: float) -> int:
    return max(-32, min(31, int(round(value))))


class Data:
    """Feature streams of one split, computed once from `waveform()` only."""

    def __init__(self, split: harness.TaskSplit):
        self.split = split
        self.streams, self.labels, self.first_edge = [], [], []
        for item in split.items:
            steps = SCHEMA.extract_feature_stream(item.waveform(), max_observations=kernel.MAX_OBSERVATIONS)
            self.streams.append(steps)
            self.labels.append(item.label)
            self.first_edge.append(steps[0][1] if steps else 0)
        self._tokens = {}

    def tokens(self, layout):
        if layout not in self._tokens:
            self._tokens[layout] = [
                [(SCHEMA.encode_token(f, layout), t) for f, t in steps] for steps in self.streams
            ]
        return self._tokens[layout]


def validation_key(model: kernel.KernelModel, data: Data):
    """Fewest errors (wrong + unknown), then fewest wrong, then fastest."""
    wrong = unknown = 0
    times = []
    for stream, label, first in zip(data.tokens(model.layout), data.labels, data.first_edge):
        answer, t_ns = model.classify_tokens(stream)
        if answer is None:
            unknown += label in model.classes
        elif answer != label:
            wrong += 1
        else:
            times.append(t_ns - first)
    times.sort()
    median = times[len(times) // 2] if times else 10**12
    return (-(wrong + unknown), -wrong, -median)


def locked_cells(rules_on: bool, layout, classes):
    """`{(token, class): delta}` fixed by the hand-written rules."""
    cells = {}
    if not rules_on:
        return cells
    for rule in compress.default_rules_for_task(harness.PROTOCOLS_TASK, classes):
        bound = rule.resolve(SCHEMA, layout, classes)
        if bound is None or bound.kind != "override_delta":
            raise ValueError(f"rule {rule.name} does not fit layout {layout}")
        for token in range(SCHEMA.num_tokens(layout)):
            if token & bound.mask == bound.match:
                cells[token, bound.class_index] = bound.delta_value
    return cells


def table_from_counts(mass, num_tokens: int, alpha: float, hp, locked):
    """Smoothed per-class log-odds over token masses `mass[i] = (token_hist, probs)`."""
    k = kernel.NUM_CLASSES
    pos = [[0.0] * k for _ in range(num_tokens)]
    neg = [[0.0] * k for _ in range(num_tokens)]
    for hist, probs in mass:
        for token, count in hist.items():
            for c in range(k):
                pos[token][c] += count * probs[c]
                neg[token][c] += count * (1.0 - probs[c])
    table = [[0] * k for _ in range(num_tokens)]
    for c in range(k):
        dp = sum(row[c] for row in pos) + alpha * num_tokens
        dn = sum(row[c] for row in neg) + alpha * num_tokens
        for t in range(num_tokens):
            odds = math.log(((pos[t][c] + alpha) / dp) / ((neg[t][c] + alpha) / dn))
            table[t][c] = _clamp(hp["scale"] * odds - hp["drift"])
    for (t, c), delta in locked.items():
        table[t][c] = delta
    return table


def histograms(streams):
    out = []
    for stream in streams:
        hist = {}
        for token, _t in stream:
            hist[token] = hist.get(token, 0) + 1
        out.append(hist)
    return out


def refine(table, classes, layout, threshold, streams, targets, passes, order, locked):
    """Integer mistake-driven passes on the training streams; same for every arm."""
    free = [[(t, c) not in locked for c in range(kernel.NUM_CLASSES)] for t in range(len(table))]
    index = {name: c for c, name in enumerate(classes)}
    for _ in range(passes):
        for i in order:
            stream, target = streams[i], index.get(targets[i])
            scores = [kernel.INIT_SCORE] * kernel.NUM_CLASSES
            winner, used = 0, len(stream)
            for n, (token, _t) in enumerate(stream):
                winner = kernel.step_scores(scores, table[token], threshold)
                if winner:
                    used = n + 1
                    break
            answer = winner - 1 if winner else None
            if answer == target:
                continue
            for token, _t in stream[: used if winner else 16]:
                if target is not None and free[token][target] and table[token][target] < 31:
                    table[token][target] += 1
                if answer is not None and free[token][answer] and table[token][answer] > -32:
                    table[token][answer] -= 1
    return table


class Teacher:
    """The large model and its cached outputs on `train` only."""

    def __init__(self, splits: harness.TrainSplits, seed: int, trials: int, train: Data):
        tracker = harness.TuningTracker(harness.TuningBudget(max_trials=trials, max_cpu_seconds=3600.0))
        self.model = compress.LargeModelMethod().train_large(splits, seed=seed, budget=tracker)
        self.trials = tracker.trials_used
        outputs = [self.model._run_trajectory(item.waveform()) for item in splits.train.items]
        self.answers = [o[0] for o in outputs]
        self.scores = [o[2] for o in outputs]
        static = [u for u in self.model.units if not u.is_temporal]
        activity = {id(u): 0.0 for u in static}
        steps = 0
        for stream in train.streams:
            prev = None
            for n, (feats, _t) in enumerate(stream):
                steps += 1
                for u in static:
                    activity[id(u)] += abs(u.activate(feats, prev, n))
                prev = feats
        position = {id(u): p for p, u in enumerate(self.model.units)}
        self.ranked = sorted(
            static,
            key=lambda u: (
                -sum(abs(row[position[id(u)]]) for row in self.model.unit_weights)
                * (activity[id(u)] / max(1, steps) + 0.02),
                position[id(u)],
            ),
        )
        self.position = position

    def soft_targets(self, temperature: float):
        """Same formula as `LargeClassifierModel.predict_soft_targets`."""
        out = []
        for answer, scores in zip(self.answers, self.scores):
            logits = [s / temperature for s in scores]
            if answer is not None:
                logits[self.model.classes.index(answer)] += 1.5 / max(0.5, temperature / 4.0)
            top = max(logits)
            exps = [math.exp(x - top) for x in logits]
            total = sum(exps)
            out.append([e / total for e in exps])
        return out

    def pruned_table(self, layout, keep_fraction: float):
        """Prune inputs (layout), then units (importance), and project to a table."""
        fit = [u for u in self.ranked if set(u.required_inputs) <= set(layout)]
        floor = min(4, len(fit))
        kept = sorted(fit[: floor + round(keep_fraction * (len(fit) - floor))], key=lambda u: self.position[id(u)])
        pruned = replace(
            self.model,
            active_indices=layout,
            units=tuple(kept),
            unit_weights=tuple(tuple(row[self.position[id(u)]] for u in kept) for row in self.model.unit_weights),
        )
        by_class = pruned.project_static_table_float()
        return [list(col) for col in zip(*by_class)], len(kept)


def train_arm(arm: str, draws, classes, train: Data, val: Data, teacher, seed: int):
    """Run every draw, keep the best candidate on validation."""
    order = list(range(len(train.labels)))
    random.Random(seed).shuffle(order)
    hard = [[1.0 if label == c else 0.0 for c in classes] for label in train.labels]
    best = None
    for trial, hp in enumerate(draws):
        layout = hp["layout"]
        streams = train.tokens(layout)
        num_tokens = SCHEMA.num_tokens(layout)
        locked = locked_cells(arm in RULE_ARMS, layout, classes)
        targets = train.labels
        if arm in ("direct", "direct_rules"):
            alpha = 10.0 ** (2.0 * hp["u"] - 1.0)
            table = table_from_counts(zip(histograms(streams), hard), num_tokens, alpha, hp, locked)
        elif arm == "distilled":
            temperature = 1.0 + 11.0 * hp["u"]
            alpha = 10.0 ** (2.0 * hp["v"] - 1.0)
            soft = teacher.soft_targets(temperature)
            table = table_from_counts(zip(histograms(streams), soft), num_tokens, alpha, hp, locked)
            targets = teacher.answers
        elif arm == "compressed":
            # prune, replace with exact rules, quantise (refinement is `repair`).
            projected, _kept = teacher.pruned_table(layout, hp["u"])
            table = [
                [_clamp(hp["scale"] / 6.0 * value - hp["drift"]) for value in column] for column in projected
            ]
            for (t, c), delta in locked.items():
                table[t][c] = delta
        else:
            raise ValueError(f"unknown arm {arm!r}")
        refine(table, classes, layout, hp["threshold"], streams, targets, hp["passes"], order, locked)
        model = kernel.KernelModel(classes, layout, hp["threshold"], tuple(tuple(c) for c in table))
        key = validation_key(model, val)
        if best is None or key > best[0]:
            best = (key, trial, model)
    return best


def score_test(model, split: harness.TaskSplit):
    """The `#864` scorer, plus one error flag per test trace."""
    summary, answers = harness.evaluate_model_on_split(model, split)
    by_id = {a["trace_id"]: a["answer"] for a in answers}
    errors = []
    for item in split.items:
        answer = by_id[item.example_id]
        if item.label in model.classes:
            errors.append("0" if answer == item.label else "1")
        else:
            errors.append("0" if answer in (None, "unknown") else "1")
    times = next(t for t in summary["times"] if t["name"] == "all known")
    return summary, times, "".join(errors)


def run_seed(job):
    """All arms and budgets for one model seed."""
    config_name, seed = job
    cfg = CONFIGS[config_name]
    dataset = harness.build_protocol_study_dataset(seed=cfg["data_seed"], per_kind=cfg["per_kind"])
    splits = dataset.train_splits()
    classes = splits.train.classes
    train, val = Data(dataset.train), Data(dataset.validation)
    cpu = {}
    start = time.process_time()
    teacher = Teacher(splits, seed, cfg["teacher_trials"], train)
    cpu["teacher"] = time.process_time() - start
    teacher_summary = harness.score_model_on_split(teacher.model, dataset.test)
    rows = []
    for budget in BUDGETS:
        draws = draw_trials(seed, budget, cfg["trials"])
        for arm in ARMS:
            start = time.process_time()
            key, trial, model = train_arm(arm, draws, classes, train, val, teacher, seed)
            cpu[f"{arm}@{budget}"] = time.process_time() - start
            firmware = model.build_firmware(budget)
            combos = model.verify_substeps(budget)
            for item in dataset.validation.items[:: max(1, len(dataset.validation.items) // cfg["image_checks"])]:
                waveform = item.waveform()
                if model.run_image(firmware, waveform) != model.classify(waveform)[0]:
                    raise AssertionError(f"firmware differs from the host model on {item.example_id}")
            summary, times, errors = score_test(model, dataset.test)
            rows.append(
                {
                    "seed": seed,
                    "budget": budget,
                    "arm": arm,
                    "trials": len(draws),
                    "selected_trial": trial,
                    "layout": list(model.layout),
                    "threshold": model.threshold,
                    "words": firmware.word_count.total_words,
                    "code_words": firmware.word_count.code_words,
                    "isa_combinations": combos,
                    "model_sha256": hashlib.sha256(
                        json.dumps(model.to_dict(), sort_keys=True).encode()
                    ).hexdigest(),
                    "val_errors": -key[0],
                    "test_wrong": summary["wrong"],
                    "test_unknown": summary["unknown"],
                    "test_errors": errors.count("1"),
                    "median_us": None if times["median_ns"] is None else times["median_ns"] / 1000.0,
                    "p95_us": None if times["p95_ns"] is None else times["p95_ns"] / 1000.0,
                    "errors": errors,
                }
            )
    teacher_row = {
        "seed": seed,
        "trials": teacher.trials,
        "parameters": teacher.model.param_count,
        "test_wrong": teacher_summary["wrong"],
        "test_unknown": teacher_summary["unknown"],
    }
    return rows, teacher_row, cpu


def split_hashes(config_name: str):
    cfg = CONFIGS[config_name]
    ds = harness.build_protocol_study_dataset(seed=cfg["data_seed"], per_kind=cfg["per_kind"])
    return {
        name: {"count": len(split.items), "sha256": split.sha256}
        for name, split in (("train", ds.train), ("validation", ds.validation), ("test", ds.test))
    }


def run(config_name: str, workers: int = 1):
    """Return `(results, timing)`; `results` is deterministic for a config."""
    cfg = CONFIGS[config_name]
    jobs = [(config_name, seed) for seed in cfg["model_seeds"]]
    start = time.monotonic()
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            outputs = list(pool.map(run_seed, jobs))
    else:
        outputs = [run_seed(job) for job in jobs]
    rows = [row for output in outputs for row in output[0]]
    results = {
        "config": config_name,
        "settings": {k: v for k, v in cfg.items()},
        "splits": split_hashes(config_name),
        "teacher": [output[1] for output in outputs],
    }
    results["analysis"] = pilot_report.analyse(rows, ARMS, BUDGETS, cfg["bootstrap"])
    results["runs"] = [{k: v for k, v in row.items() if k != "errors"} for row in rows]
    cpu = {}
    for output in outputs:
        for name, seconds in output[2].items():
            cpu[name] = cpu.get(name, 0.0) + seconds
    timing = {"cpu_seconds_over_seeds": cpu, "wall_seconds": time.monotonic() - start, "workers": workers}
    return json.loads(json.dumps(results)), timing


def write_outputs(out: Path, results, timing):
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    (out / "table.md").write_text(pilot_report.table(results), encoding="utf-8")
    (out / "plot.svg").write_text(pilot_report.plot(results), encoding="utf-8")
    (out / "timing.json").write_text(json.dumps(timing, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", choices=sorted(CONFIGS), default="study")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--print-hashes", action="store_true", help="build the splits and stop (no scoring)")
    args = parser.parse_args(argv)
    if args.print_hashes:
        print(json.dumps(split_hashes(args.config), indent=2))
        return 0
    if args.out is None:
        parser.error("--out is required")
    results, timing = run(args.config, args.workers)
    write_outputs(args.out, results, timing)
    print(pilot_report.table(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
