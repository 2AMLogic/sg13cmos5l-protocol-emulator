#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""Train on_chip_tables.json, the deciding engine's tables (needs numpy and catboost).

    python3 verification/classifier/on_chip_train.py [--check]

Signals come from generate.py's test mixture under seeds of their own; the
committed training and test sets are not touched. Each signal is captured and
measured by on_chip.py at every list length in LOOKS. generate.py's I2C addresses
are always acknowledged; `unanswered` adds buses where nobody answers. Two sets of oblivious
trees are fitted, for one moving wire and for several, their leaves rounded to
what firmware/tools/gen_classifier.py packs. The limits are the smallest at
which the calibration signals get a wrong name no more often than WRONG allows.
"""
import json
import math
import os
import random
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from catboost import CatBoostClassifier, Pool

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import on_chip  # noqa: E402
from classifier import channel, generate  # noqa: E402

OUT = HERE / "on_chip_tables.json"
MIX = generate.COMPOSITION[generate.TEST]
# (seed, times the mixture, include the independent encoders)
FIT = (("small-fit", 10, False), ("small-fit-i", 6, True))
CALIBRATE = (("small-cal", 6, True),)
SHAPES = {"single": (12, 5, on_chip.SINGLE_CLASSES), "multi": (9, 4, on_chip.MULTI_CLASSES)}
IGNORED = {"single": [12], "multi": []}    # low pulses of the longest class: training did better without
WRONG = {"single": 0.25, "multi": 0.2}    # percent of all calibration signals


UNANSWERED = 50     # signals per unit of the mixture


def unanswered(rng):
    """An I2C controller calling addresses nobody has: address, no ACK, STOP, again."""
    fast = rng.random() < 0.6
    hz = math.exp(rng.uniform(math.log(110e3 if fast else 20e3), math.log(400e3 if fast else 100e3)))
    period = 1e9 / hz
    low = rng.uniform(0.4, 0.66) * period
    high, hold, half = period - low, rng.uniform(0.02, 0.6) * low, rng.uniform(0.3, 1.0) * period
    pause = rng.choice((1, 1, 5, 30)) * rng.uniform(0.5, 2) * period
    address, scan = rng.randrange(0x08, 0x78), rng.random() < 0.5
    scl, sda, t = generate.Signal(1), generate.Signal(1), rng.uniform(1, 20) * period
    lead, first = int(t), None
    for k in range(rng.randint(3, 12)):
        value = ((address + scan * k) % 0x70 + 0x08) << 1 | (rng.random() < 0.3)
        sda.add(t, 0)
        t += half
        for bit in [value >> 7 - i & 1 for i in range(8)] + [1]:
            scl.add(t, 0)
            sda.add(t + hold, bit)
            scl.add(t + low, 1)
            t += low + high
        scl.add(t, 0)
        sda.add(t + hold, 0)
        scl.add(t + low, 1)
        t += low + half
        sda.add(t, 1)
        first = first or int(t)
        t += pause
    return channel.RawTraffic("i2c", [channel.from_signal(scl), channel.from_signal(sda)], period, lead, first, {"kind": "i2c", "scl_hz": hz})


def rows(job):
    """(label, [(kind, row) at each look]) of one signal."""
    seed, kind, i, independent = job
    source, rng = generate.source_for(generate.TEST, kind, i) if independent else generate.GENERATOR, random.Random(f"{seed}/{kind}/{i}")
    if kind == "unanswered":
        raw = unanswered(rng)
        tr = channel.finish(raw, rng, generate.impairments(generate.TEST, raw), f"unanswered-{i}", source)
    else:
        tr = generate.one(generate.TEST, kind, rng, source, i)
    phase = random.Random(f"phase/{seed}/{kind}/{i}").randrange(3)
    _, records = on_chip.capture([(w.initial, [(t / 20, v) for t, v in w.edges]) for w in tr.wires], phase)
    kept = on_chip.front_end([(int(t), s, d) for t, s, d in records])
    return tr.label, [on_chip.look(kept[:j]) for j in on_chip.LOOKS if j <= len(kept)]


def signals(pool, sets):
    """{kind of tables: signals}; unanswered addresses move two wires, so they are for the second kind only."""
    jobs = [(seed, k, i, ind) for seed, times, ind in sets for k, c in [*MIX.items(), ("unanswered", UNANSWERED)] for i in range(c * times)]
    every = list(pool.map(rows, jobs, chunksize=20))
    return {"single": [r for j, r in zip(jobs, every) if j[1] != "unanswered"], "multi": every}


def fit(kind, data):
    n, depth, classes = SHAPES[kind]
    x, y, w = [], [], []
    for label, looks in data:
        for k, row in looks:
            if k == kind:
                x.append(row)
                y.append(classes.index(label) if label in classes else len(classes) - 1)
                w.append(len(looks) ** -0.5)
    model = CatBoostClassifier(iterations=n, depth=depth, learning_rate=min(0.5, 6 / n), l2_leaf_reg=3, loss_function="MultiClass",
                               border_count=64, ignored_features=IGNORED[kind], random_seed=1, thread_count=4, verbose=False, allow_writing_files=False)
    model.fit(Pool(np.array(x, int), np.array(y), weight=np.array(w)))
    with tempfile.TemporaryDirectory() as d:
        model.save_model(os.path.join(d, "m.json"), format="json")
        raw = json.load(open(os.path.join(d, "m.json")))["oblivious_trees"]
    trees = []
    for t in raw:
        leaves = np.array(t["leaf_values"]).reshape(-1, len(classes))
        trees.append(([s["float_feature_index"] for s in t["splits"]], [math.floor(s["border"]) for s in t["splits"]],
                      (leaves - leaves[:, -1:])[:, :-1]))
    # one scale: no reachable total above 120, and all but the largest 0.5 % of leaves within 5 bits
    reach = max(max(-sum(v[:, c].min() for *_, v in trees), sum(v[:, c].max() for *_, v in trees)) for c in range(len(classes) - 1))
    scale = min(120 / reach, 15 / np.quantile(np.concatenate([np.abs(v).ravel() for *_, v in trees]), 0.995))
    return [[f, t, np.clip(np.rint(v * scale), -16, 15).astype(int).tolist()] for f, t, v in trees]


def limit(kind, trees, data):
    classes = SHAPES[kind][2]
    looks = [(label, [on_chip.scores(trees, row) for k, row in every if k == kind]) for label, every in data]

    def wrong(value):
        bad = 0
        for label, totals in looks:
            who = next((w for w in (on_chip.decide(t, value) for t in totals) if w is not None), None)
            bad += who is not None and classes[who] != label
        return 100 * bad / len(data)

    return next(v for v in range(1, 128) if wrong(v) <= WRONG[kind])


def main():
    with ProcessPoolExecutor() as pool:
        train, calibrate = signals(pool, FIT), signals(pool, CALIBRATE)
    out = {}
    for kind in SHAPES:
        trees = fit(kind, train[kind])
        out[kind] = {"limit": limit(kind, trees, calibrate[kind]), "trees": trees}
        print(kind, "limit", out[kind]["limit"])
    if "--check" in sys.argv:
        same = json.loads(OUT.read_text()) == out
        print("same tables" if same else "DIFFERENT tables")
        return 0 if same else 1
    OUT.write_text(json.dumps(out) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
