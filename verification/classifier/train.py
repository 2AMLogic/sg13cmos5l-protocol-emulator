"""Fit the learned models of issue #868 from the training set, reproducibly.

One command fits everything and writes the weights beside this file::

    python3 verification/classifier/train.py --write
    python3 verification/classifier/train.py --check      # exit 1 on any difference

``--check`` refits from scratch and compares the whole file byte for byte,
so the committed weights are known to come from the committed script, the
committed seed and the committed training set, and from nothing else.  The
file records the training set's SHA-256 (``generate.py --split train
--print-hash``) beside the weights.

What is fitted, from the fit split only (``split.py``)
------------------------------------------------------
* the **score table**, twice: over single-change features and with a
  previous-bucket-by-bucket table added.  A multinomial logistic regression
  over the counts of each change's columns, trained on the score after
  every prefix of four to ``MAX_EVENTS`` changes, so that the classes part
  early and not only at the end of a trace.  Full-batch Adam from zero
  weights, a fixed number of iterations: no random draw anywhere.  The
  weights are then rounded to small integers at a scale and given a stop
  margin, both chosen on the validation split.
* the **decision tree**, a CART tree over the first ``horizon`` changes at
  each horizon, with its depth and leaf-purity threshold chosen on the
  validation split.
* the **forest**, the ceiling: bagged trees over whole-trace statistics,
  from a seeded ``random.Random`` for the bootstraps and the input subsets.

The choice on the validation split is by ``(wrong names, known traffic
answered unknown, median time to recognition)``, in that order: a wrong name
costs more than silence, and speed only breaks ties.  The host always samples
at phase zero, so the tables are chosen on the widths as measured.  The file
also records how each chosen table stands with every width moved one poll
either way (``validation_moved``): that is the rounding the firmware's poll
phase will choose and the host cannot predict, and it is a finding for the
port, not a number the host model runs on.  The test set is never
read: this script does not generate it and ``compare.py`` refuses it.

Standard library only; the weights are byte-identical on the CI platform,
and ``--check`` is the gate.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import random
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classifier import features, generate, models, score, split, traces

TRAINING_SEED = generate.SEEDS[generate.TRAIN]
FOREST_SEED = 868_001
MIN_EVENTS = 4
MAX_EVENTS = 96
ITERATIONS = 48
LEARNING_RATE = 0.05
L2 = 1e-4
WEIGHT_LIMIT = 7
SCALES = (3, 4, 6, 8, 12, 16)
MARGINS = (8, 16, 24, 32, 48, 64, 80, 96, 112)
HORIZONS = (8, 16, 32, 64)
TREE_DEPTH = 8
TREE_MIN_LEAF = 20
TREE_DEPTHS = (3, 4, 5, 6, 7, 8)
PURITIES = (0.0, 0.9, 0.95, 0.98, 0.99)
FOREST_TREES = 12
FOREST_DEPTH = 10
FOREST_MIN_LEAF = 4
FOREST_SHARE = 0.5
FOREST_BINS = 16

#: Hyper-parameters for the one-engine firmware score table
#: (``classify_learned.asm``, 243 words: ternary weights ``{-1, 0, +1}`` for
#: the 5 named classes with ``unknown`` pinned to 0 so all 5 weights pack into
#: one 16-bit ``LDI Rd, imm8`` word per column).
FW_ITERATIONS = 64
FW_LEARNING_RATE = 0.08
FW_WEIGHT_LIMIT = 1
FW_SCORE_LIMIT = 63
FW_SCALES = (1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0)
FW_MARGINS = tuple(range(3, 24))


# --------------------------------------------------------------- the data
JITTERS = (-1, 0, 1)


class Prepared:
    """The measured events of every trace of a set, computed once, and
    the same events with every width moved one poll either way (the
    rounding a poll phase chooses, ``features.jitter_events``)."""

    def __init__(self, trace_set):
        self.traces = list(trace_set)
        self.events = [features.events(t.waveform()) for t in self.traces]
        self.buckets = [features.buckets(ev) for ev in self.events]
        self.labels = [models.CLASSES.index(t.label) for t in self.traces]
        self.moved = {d: [features.jitter_events(ev, d) for ev in self.events] for d in JITTERS}

    def results(self, model, delta: int = 0):
        out = []
        for trace, ev in zip(self.traces, self.moved[delta]):
            answer, commit = model.classify_events(ev)
            out.append(score.Result(trace.trace_id, answer, commit))
        return out

    def report(self, model, delta: int = 0):
        return score.score(self.traces, self.results(model, delta))


def criterion(report) -> tuple:
    """``(wrong names, known answered unknown, median time to
    recognition in ns)``; smaller is better."""
    rates = {r.name: r for r in report.rates}
    times = {t.name: t for t in report.times}
    return (rates["wrong name, all traces"].k, rates["known traffic answered unknown"].k,
            times["all known"].median_ns or 0)


# ---------------------------------------------------------- score table
def softmax(logits):
    top = max(logits)
    exp = [math.exp(x - top) for x in logits]
    total = sum(exp)
    return [e / total for e in exp]


def table_columns(ev, wb, shape, max_events):
    return [models.columns(ev, i, wb, shape) for i in range(min(len(ev), max_events))]


def fit_table(data, shape, iterations=ITERATIONS, lr=LEARNING_RATE, l2=L2):
    """Float weights ``[class][column]`` and bias by full-batch Adam on the
    mean cross-entropy of the scores after every prefix of ``MIN_EVENTS`` to
    ``MAX_EVENTS`` changes.  ``data`` holds ``(columns per change, label)``
    per trace.  The gradient of a prefix sum is a suffix sum of the
    prefix errors, so one pass forward and one back cost the same as the
    forward pass."""
    n_col = models.SHAPES[shape]
    weights = [[0.0] * n_col for _ in range(models.N_CLASSES)]
    bias = [0.0] * models.N_CLASSES
    m_w = [[0.0] * n_col for _ in range(models.N_CLASSES)]
    v_w = [[0.0] * n_col for _ in range(models.N_CLASSES)]
    m_b = [0.0] * models.N_CLASSES
    v_b = [0.0] * models.N_CLASSES
    classes = range(models.N_CLASSES)
    for it in range(1, iterations + 1):
        g_w = [[0.0] * n_col for _ in classes]
        g_b = [0.0] * models.N_CLASSES
        count = 0
        for cols, y in data:
            logits = bias[:]
            errors = []
            for i, cols_i in enumerate(cols):
                for k in classes:
                    row = weights[k]
                    s = logits[k]
                    for col in cols_i:
                        s += row[col]
                    logits[k] = s
                if i + 1 >= MIN_EVENTS:
                    p = softmax(logits)
                    errors.append((i, [p[k] - (k == y) for k in classes]))
                    count += 1
            suffix = [0.0] * models.N_CLASSES
            j = len(errors) - 1
            for i in range(len(cols) - 1, -1, -1):
                if j >= 0 and errors[j][0] == i:
                    e = errors[j][1]
                    for k in classes:
                        suffix[k] += e[k]
                        g_b[k] += e[k]
                    j -= 1
                for k in classes:
                    q = suffix[k]
                    if q:
                        row = g_w[k]
                        for col in cols[i]:
                            row[col] += q
        # Adam step on the mean gradient, with L2 on the weights only.
        b1, b2, eps = 0.9, 0.999, 1e-8
        c1 = 1 - b1 ** it
        c2 = 1 - b2 ** it

        def adam(g, m, v, extra_l2=0.0):
            m = b1 * m + (1 - b1) * g
            v = b2 * v + (1 - b2) * g * g
            return m, v, lr * (m / c1) / (math.sqrt(v / c2) + eps)

        for k in classes:
            m, v, step = adam(g_b[k] / count, m_b[k], v_b[k])
            m_b[k], v_b[k] = m, v
            bias[k] -= step
            row, g_row = weights[k], g_w[k]
            for col in range(n_col):
                g = g_row[col] / count + l2 * row[col]
                m, v, step = adam(g, m_w[k][col], v_w[k][col])
                m_w[k][col], v_w[k][col] = m, v
                row[col] -= step
    return weights, bias


def quantise(weights, bias, scale, limit=WEIGHT_LIMIT):
    """Small integers: ``clamp(round(w * scale))`` to ``-limit .. limit``,
    so that with the default ``WEIGHT_LIMIT`` a 4-bit signed cell holds
    every weight and bias."""
    q = lambda x: models.clamp(int(round(x * scale)), limit)
    return [[q(x) for x in row] for row in weights], [q(x) for x in bias]


def select_table(float_weights, bias, shape, validation: Prepared):
    """The scale and margin with the best criterion on the validation
    split, with the quantised model's report."""
    best = None
    for scale in SCALES:
        weights, bias_q = quantise(float_weights, bias, scale)
        for margin in MARGINS:
            table = models.ScoreTable(weights, bias_q, margin, shape, MIN_EVENTS, MAX_EVENTS)
            key = criterion(validation.report(table))
            if best is None or key < best[0]:
                best = (key, scale, margin, weights, bias_q)
    if best is None:
        raise ValueError("no scale and margin scored")
    key, scale, margin, weights, bias_q = best
    table = models.ScoreTable(weights, bias_q, margin, shape, MIN_EVENTS, MAX_EVENTS)
    # recorded, not chosen on: how the chosen table stands when every width
    # is moved one poll either way, which is the firmware's rounding
    moved = [list(criterion(validation.report(table, d))) for d in JITTERS]
    return dict(shape=shape, scale=scale, margin=margin, min_events=MIN_EVENTS, max_events=MAX_EVENTS,
                limit=127, weights=weights, bias=bias_q, validation=list(key), validation_moved=moved)


class FirmwarePrepared:
    """Cycle-accurate firmware events for every trace of a set, plus +/-1 poll
    width-moved variants."""

    def __init__(self, trace_set):
        self.traces = list(trace_set)
        self.moved = {
            d: [features.firmware_events(t.waveform(), jitter_polls=d) for t in self.traces]
            for d in JITTERS
        }
        self.events = self.moved[0]
        self.labels = [models.CLASSES.index(t.label) for t in self.traces]

    def results(self, model: models.ScoreTable, delta: int = 0):
        out = []
        for trace, fw_ev in zip(self.traces, self.moved[delta]):
            answer, commit = model.classify_firmware(fw_ev)
            out.append(score.Result(trace.trace_id, answer, commit))
        return out

    def report(self, model: models.ScoreTable, delta: int = 0):
        return score.score(self.traces, self.results(model, delta))


def fit_firmware_table(data, iterations=FW_ITERATIONS, lr=FW_LEARNING_RATE, l2=L2):
    """Full-batch Adam for the 21-column firmware table with ``unknown``
    (index ``UNKNOWN_INDEX == 5``) pinned to zero weights and zero bias during
    optimisation so 5 ternary weights fit in one 16-bit ``LDI Rd, imm8`` word."""
    n_col = models.SHAPES["firmware"]
    known_indices = [k for k in range(models.N_CLASSES) if k != models.UNKNOWN_INDEX]
    weights = [[0.0] * n_col for _ in range(models.N_CLASSES)]
    bias = [0.0] * models.N_CLASSES
    m_w = [[0.0] * n_col for _ in range(models.N_CLASSES)]
    v_w = [[0.0] * n_col for _ in range(models.N_CLASSES)]
    m_b = [0.0] * models.N_CLASSES
    v_b = [0.0] * models.N_CLASSES
    for it in range(1, iterations + 1):
        g_w = [[0.0] * n_col for _ in range(models.N_CLASSES)]
        g_b = [0.0] * models.N_CLASSES
        count = 0
        for cols, y in data:
            logits = bias[:]
            errors = []
            for i, cols_i in enumerate(cols):
                for k in known_indices:
                    row = weights[k]
                    s = logits[k]
                    for col in cols_i:
                        s += row[col]
                    logits[k] = s
                if i + 1 >= MIN_EVENTS:
                    p = softmax(logits)
                    errors.append((i, [p[k] - (k == y) for k in range(models.N_CLASSES)]))
                    count += 1
            if not errors:
                continue
            suffix = [0.0] * models.N_CLASSES
            j = len(errors) - 1
            for i in range(len(cols) - 1, -1, -1):
                if j >= 0 and errors[j][0] == i:
                    e = errors[j][1]
                    for k in known_indices:
                        suffix[k] += e[k]
                        g_b[k] += e[k]
                    j -= 1
                for k in known_indices:
                    q = suffix[k]
                    if q:
                        row = g_w[k]
                        for col in cols[i]:
                            row[col] += q
        b1, b2, eps = 0.9, 0.999, 1e-8
        c1 = 1 - b1 ** it
        c2 = 1 - b2 ** it
        for k in known_indices:
            g = g_b[k] / count
            m_b[k] = b1 * m_b[k] + (1 - b1) * g
            v_b[k] = b2 * v_b[k] + (1 - b2) * g * g
            bias[k] -= lr * (m_b[k] / c1) / (math.sqrt(v_b[k] / c2) + eps)
            row, g_row = weights[k], g_w[k]
            for col in range(n_col):
                g = g_row[col] / count + l2 * row[col]
                m_w[k][col] = b1 * m_w[k][col] + (1 - b1) * g
                v_w[k][col] = b2 * v_w[k][col] + (1 - b2) * g * g
                row[col] -= lr * (m_w[k][col] / c1) / (math.sqrt(v_w[k][col] / c2) + eps)
    return weights, bias


def select_firmware_table(float_weights, bias, validation: FirmwarePrepared):
    """Choose ``(scale, margin)`` for the ternary one-engine firmware table on
    the validation split."""
    best = None
    for scale in FW_SCALES:
        weights, bias_q = quantise(float_weights, bias, scale, limit=FW_WEIGHT_LIMIT)
        weights[models.UNKNOWN_INDEX] = [0] * models.SHAPES["firmware"]
        bias_q[models.UNKNOWN_INDEX] = 0
        for margin in FW_MARGINS:
            table = models.ScoreTable(weights, bias_q, margin, "firmware",
                                      MIN_EVENTS, features.FW_MAX_EVENTS, FW_SCORE_LIMIT,
                                      "score-table-firmware")
            key = criterion(validation.report(table))
            if best is None or key < best[0]:
                best = (key, scale, margin, weights, bias_q)
    if best is None:
        raise ValueError("no firmware scale and margin scored")
    key, scale, margin, weights, bias_q = best
    table = models.ScoreTable(weights, bias_q, margin, "firmware",
                              MIN_EVENTS, features.FW_MAX_EVENTS, FW_SCORE_LIMIT,
                              "score-table-firmware")
    moved = [list(criterion(validation.report(table, d))) for d in JITTERS]
    return dict(
        name="score-table-firmware",
        shape="firmware",
        scale=scale,
        margin=margin,
        min_events=MIN_EVENTS,
        max_events=features.FW_MAX_EVENTS,
        cap_base=features.FW_CAP_BASE,
        poll_ns=features.FW_POLL_NS,
        change_cycles=features.FW_CHANGE_CYCLES,
        weight_limit=FW_WEIGHT_LIMIT,
        limit=FW_SCORE_LIMIT,
        columns=models.SHAPES["firmware"],
        table_bytes=table.table_bytes(),
        weights=weights,
        bias=bias_q,
        validation=list(key),
        validation_moved=moved,
    )


# ----------------------------------------------------------------- trees
def gini(counts) -> float:
    n = sum(counts)
    return 1.0 - sum((c / n) ** 2 for c in counts if c) if n else 0.0


def class_counts(y, rows):
    counts = [0] * models.N_CLASSES
    for r in rows:
        counts[y[r]] += 1
    return counts


def leaf_of(counts):
    """``[-1, class, purity, counts]``: a leaf voting its majority class."""
    top = max(counts)
    total = sum(counts)
    return [-1, counts.index(top), top / total if total else 0.0, counts]


def cart(X, y, rows, max_depth, min_leaf, use=None):
    """One CART tree by Gini reduction with histogram splits over the
    integer inputs ``X``; ``use`` limits the inputs a fork may test.  Ties
    go to the first input, so the result depends on nothing random.  A
    fork is ``[feature, value, left, right, counts]``, left when the
    feature is at most ``value``; its counts let a depth cap read it as
    a leaf."""
    use = range(len(X[0])) if use is None else use
    counts = class_counts(y, rows)

    def build(rows, depth, counts):
        if depth >= max_depth or len(rows) < 2 * min_leaf or max(counts) == len(rows):
            return leaf_of(counts)
        parent = gini(counts)
        best = None
        for f in use:
            hist = {}
            for r in rows:
                h = hist.get(X[r][f])
                if h is None:
                    h = hist[X[r][f]] = [0] * models.N_CLASSES
                h[y[r]] += 1
            if len(hist) < 2:
                continue
            left = [0] * models.N_CLASSES
            n_left = 0
            for value in sorted(hist)[:-1]:
                h = hist[value]
                for k, c in enumerate(h):
                    left[k] += c
                n_left += sum(h)
                n_right = len(rows) - n_left
                if n_left < min_leaf or n_right < min_leaf:
                    continue
                right = [c - l for c, l in zip(counts, left)]
                gain = parent - (gini(left) * n_left + gini(right) * n_right) / len(rows)
                if best is None or gain > best[0] + 1e-12:
                    best = (gain, f, value, list(left), list(right))
        if best is None:
            return leaf_of(counts)
        _, f, value, left, right = best
        rows_left = [r for r in rows if X[r][f] <= value]
        rows_right = [r for r in rows if X[r][f] > value]
        return [f, value, build(rows_left, depth + 1, left), build(rows_right, depth + 1, right),
                counts]

    return build(rows, 0, counts)


def fit_tree(prepared: Prepared, horizon):
    X = [models.DecisionTree.inputs(ev, horizon) for ev in prepared.events]
    return cart(X, prepared.labels, list(range(len(X))), TREE_DEPTH, TREE_MIN_LEAF)


def select_tree(nodes, validation: Prepared, horizon):
    """The depth and purity with the best criterion on the validation
    split for a tree fitted at ``horizon``."""
    best = None
    for depth in TREE_DEPTHS:
        for purity in PURITIES:
            tree = models.DecisionTree(nodes, horizon, depth, purity)
            key = criterion(validation.report(tree))
            if best is None or key < best[0]:
                best = (key, depth, purity)
    return best


# ---------------------------------------------------------------- forest
def binned_rich(prepared: Prepared):
    """``(bins, inputs)``: every trace's :func:`rich_inputs`, each input
    cut into at most ``FOREST_BINS`` quantile bins of the fit split."""
    X = [models.rich_inputs(ev) for ev in prepared.events]
    bins = []
    for f in range(len(X[0])):
        values = sorted({x[f] for x in X})
        bins.append(sorted({values[min(len(values) - 1, (len(values) * b) // FOREST_BINS)]
                            for b in range(1, FOREST_BINS)}))
    return bins, [[bisect.bisect_left(cuts, v) for cuts, v in zip(bins, x)] for x in X]


def fit_forest(prepared: Prepared, seed=FOREST_SEED):
    """``(trees, bins)``: bagged trees over the binned rich inputs, each on
    a bootstrap of the fit split and a seeded half of the inputs."""
    bins, B = binned_rich(prepared)
    y = prepared.labels
    n_features = len(B[0])
    rng = random.Random(seed)
    trees = []
    for _ in range(FOREST_TREES):
        rows = [rng.randrange(len(y)) for _ in y]
        use = sorted(rng.sample(range(n_features), int(n_features * FOREST_SHARE)))
        trees.append(cart(B, y, rows, FOREST_DEPTH, FOREST_MIN_LEAF, use))
    return trees, bins


def fit_statistic_tree(prepared: Prepared):
    """One tree of the forest's depth over all the binned rich inputs: what
    a single tree does on whole-trace statistics, which a walk through
    code could not accumulate."""
    bins, B = binned_rich(prepared)
    return [cart(B, prepared.labels, list(range(len(B))), FOREST_DEPTH, FOREST_MIN_LEAF)], bins


# ------------------------------------------------------------------ build
def _walk(trees):
    """Every node of every tree, depth first."""
    stack = list(trees)
    while stack:
        node = stack.pop()
        yield node
        if node[0] >= 0:
            stack.extend((node[2], node[3]))


def refit_references(fit_p: Prepared, doc: dict) -> dict:
    """``{name: Forest}`` for the two references, refitted on the fit split
    and checked against the digests in ``doc``."""
    out = {}
    for key, fitted in (("statistic_tree", fit_statistic_tree(fit_p)), ("forest", fit_forest(fit_p))):
        trees, bins = fitted
        digest = hashlib.sha256(canonical(trees).encode()).hexdigest()
        if digest != doc[key]["sha256"]:
            raise ValueError(f"the refitted {doc[key]['name']} differs from the committed digest; "
                             "rerun train.py --write")
        out[doc[key]["name"]] = models.Forest(trees, bins, table_name=doc[key]["name"])
    return out


def canonical(doc) -> str:
    return json.dumps(doc, indent=1, sort_keys=True) + "\n"


def build(iterations=ITERATIONS):
    """Fit everything from the training set and return the document."""
    training = generate.generate(generate.TRAIN)
    digest = traces.set_digest(training)
    fit, validation = split.carve(training)
    fit_p, val_p = Prepared(fit), Prepared(validation)
    doc = dict(
        format_version=1, issue=868, training=dict(seed=TRAINING_SEED, sha256=digest,
                                                   traces=len(training)),
        validation=dict(rule=f"index % {split.VALIDATION_MOD} == {split.VALIDATION_REM}",
                        traces=len(validation), fit_traces=len(fit)),
        measurement=dict(poll_ns=features.POLL_NS, count_max=features.COUNT_MAX,
                         width_edges=list(features.WIDTH_EDGES)),
        selection=dict(criterion=["wrong names", "known answered unknown", "median time to recognition"],
                       on="the widths as measured (validation_moved: also one poll either way)",
                       jitters=list(JITTERS), scales=list(SCALES), margins=list(MARGINS), horizons=list(HORIZONS),
                       depths=list(TREE_DEPTHS), purities=list(PURITIES)),
        training_hyper=dict(min_events=MIN_EVENTS, max_events=MAX_EVENTS, iterations=iterations,
                            learning_rate=LEARNING_RATE, l2=L2, weight_limit=WEIGHT_LIMIT,
                            tree_depth=TREE_DEPTH, tree_min_leaf=TREE_MIN_LEAF,
                            forest=dict(seed=FOREST_SEED, trees=FOREST_TREES, depth=FOREST_DEPTH,
                                        min_leaf=FOREST_MIN_LEAF, share=FOREST_SHARE, bins=FOREST_BINS)),
    )
    for key, shape in (("score_table", "unigram"), ("score_table_bigram", "bigram")):
        data = [(table_columns(ev, wb, shape, MAX_EVENTS), y)
                for ev, wb, y in zip(fit_p.events, fit_p.buckets, fit_p.labels)]
        weights, bias = fit_table(data, shape, iterations)
        spec = select_table(weights, bias, shape, val_p)
        spec["name"] = f"score-table-{shape}"
        spec["columns"] = models.SHAPES[shape]
        spec["table_bytes"] = math.ceil(models.N_CLASSES * (models.SHAPES[shape] + 1) * 4 / 8)
        doc[key] = spec
        print(f"{spec['name']}: scale {spec['scale']} margin {spec['margin']} "
              f"validation {spec['validation']}, moved {spec['validation_moved']}", flush=True)
    fw_iters = FW_ITERATIONS if iterations == ITERATIONS else iterations
    fit_fw, val_fw = FirmwarePrepared(fit), FirmwarePrepared(validation)
    fw_data = [(list(ev.columns), y) for ev, y in zip(fit_fw.events, fit_fw.labels)]
    fw_weights, fw_bias = fit_firmware_table(fw_data, fw_iters)
    fw_spec = select_firmware_table(fw_weights, fw_bias, val_fw)
    doc["score_table_firmware"] = fw_spec
    print(f"{fw_spec['name']}: scale {fw_spec['scale']} margin {fw_spec['margin']} "
          f"validation {fw_spec['validation']}, moved {fw_spec['validation_moved']}", flush=True)
    tree_choice = None
    for horizon in HORIZONS:
        nodes = fit_tree(fit_p, horizon)
        key, depth, purity = select_tree(nodes, val_p, horizon)
        print(f"tree horizon {horizon}: depth {depth} purity {purity} validation {key}", flush=True)
        if tree_choice is None or key < tuple(tree_choice["validation"]):
            tree_choice = dict(nodes=nodes, horizon=horizon, depth=depth, purity=purity,
                               validation=list(key), name="decision-tree")
    doc["decision_tree"] = tree_choice
    # The two references are not candidates for the chip and are large, so
    # the file keeps their digest and their reading, not their trees;
    # ``compare.py`` refits them and checks the digest.
    for key, name, fitted in (("statistic_tree", "tree-on-statistics", fit_statistic_tree(fit_p)),
                              ("forest", "forest", fit_forest(fit_p))):
        trees, bins = fitted
        model = models.Forest(trees, bins, table_name=name)
        doc[key] = dict(name=name, validation=list(criterion(val_p.report(model))),
                        sha256=hashlib.sha256(canonical(trees).encode()).hexdigest(),
                        nodes=sum(1 for _ in _walk(trees)))
        print(f"{name}: validation {doc[key]['validation']}", flush=True)
    return doc


def write(doc, path=models.WEIGHTS):
    Path(path).write_text(canonical(doc), encoding="utf-8")


def check(path=models.WEIGHTS, iterations=ITERATIONS) -> bool:
    """Rebuild and compare with the committed file byte for byte."""
    committed = Path(path).read_text(encoding="utf-8")
    rebuilt = canonical(build(iterations))
    if rebuilt == committed:
        print(f"{path}: reproduced byte for byte")
        return True
    a, b = committed.splitlines(), rebuilt.splitlines()
    shown = 0
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            print(f"line {i + 1}: committed {x!r}, rebuilt {y!r}")
            shown += 1
            if shown == 5:
                break
    if len(a) != len(b) and not shown:
        print(f"committed has {len(a)} lines, rebuilt {len(b)}")
    print(f"{path}: DIFFERS", file=sys.stderr)
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--write", action="store_true", help="fit and write learned.json")
    ap.add_argument("--check", action="store_true", help="refit and compare with learned.json")
    ap.add_argument("--out", type=Path, default=None, help="write here instead of learned.json")
    ap.add_argument("--iterations", type=int, default=ITERATIONS,
                    help="table iterations (fewer is faster and differs)")
    args = ap.parse_args(argv)
    if not args.write and not args.check:
        ap.error("pass --write or --check")
    if args.write:
        doc = build(args.iterations)
        write(doc, args.out or models.WEIGHTS)
        print(f"wrote {args.out or models.WEIGHTS}")
    if args.check:
        return 0 if check(args.out or models.WEIGHTS, args.iterations) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
