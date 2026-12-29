"""The learned host models of issue #868, run from committed weights.

Every model here takes a ``Waveform`` and returns ``(answer, commit_ns)``
like the baselines, so ``score.results_of`` runs it.  All of them read the
waveform through ``features.events``: the changes a polling engine would
measure, with widths in polls.  There are three, in the order the issue asks
for them:

* :class:`ScoreTable` -- one small integer per feature and class, added at
  each change; it stops when one class leads the next by ``margin``.  This
  is the candidate for the chip.  Its ``step`` is the whole update for one
  change, so a firmware can be checked against it change by change, for
  every input and state, and not only on test traces.  The ``bigram`` shape
  adds a previous-bucket-by-bucket table, to show what the sequence of
  widths is worth over the widths alone.
* :class:`DecisionTree` -- a small tree over the first ``horizon`` changes.
  It commits only from a leaf pure enough on the fit split; otherwise it
  answers "unknown".  Also a candidate: a tree is a walk through code.
* :class:`Forest` -- many unrestricted trees over whole-trace statistics
  with fractions and real-valued widths.  It is the ceiling: it is not a
  candidate for the chip and only shows what the limits cost.

The weights are not here; ``train.py`` fits them and writes
``learned.json``, and :func:`load` reads it back.  Nothing in this module
touches the test set; ``compare.py`` refuses it.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from classifier import features, traces

VERDICT_MBOX_BYTES = features.VERDICT_MBOX_BYTES
MBOX_BYTE_VERDICTS = features.MBOX_BYTE_VERDICTS

CLASSES = traces.KNOWN + (traces.UNKNOWN,)
UNKNOWN_INDEX = CLASSES.index(traces.UNKNOWN)
N_CLASSES = len(CLASSES)
#: In-SRAM score order of ``classify_learned.asm`` at ``PM[1..5]`` (followed
#: by ``unknown`` at ``PM[6]`` = 64): after reading ``PM[1 + k]`` via
#: ``RCTL PM_DATA_LO``, ``PM_ADDR`` is ``2, 3, 4, 5, 6``, matching DR 0030's
#: flash slot indices directly for ``uart`` (2), ``can`` (4), ``i2c`` (5), and
#: ``spi`` (6), while ``3`` maps to ``0x80`` (``ws2812``).
FW_KNOWN_ORDER = (0, 4, 1, 2, 3)
FW_SCORE_BIAS = 64

#: The unigram table's columns per class: width bucket by direction (64),
#: one or several wires moved (2), the width against the previous one by
#: direction (14: first, same, double, triple, half, third, other) and the
#: width as a multiple of the running time unit by direction (20: none, 1
#: to 6, 7 to 8, 9 to 11, 12 and more).  The bias is kept apart.
N_WIDTH_DIR = features.N_WIDTH_BUCKETS * 2
N_BITS = 2
N_RATIO = 7
N_MULTIPLE = 10
UNIGRAM_COLUMNS = N_WIDTH_DIR + N_BITS + (N_RATIO + N_MULTIPLE) * 2
#: The bigram shape adds previous bucket by bucket, with ``NO_EVENT`` as
#: the previous bucket of the first change.
N_BIGRAM = (features.N_WIDTH_BUCKETS + 1) * features.N_WIDTH_BUCKETS
BIGRAM_COLUMNS = UNIGRAM_COLUMNS + N_BIGRAM

SHAPES = {"unigram": UNIGRAM_COLUMNS, "bigram": BIGRAM_COLUMNS,
          "firmware": features.FW_COLUMNS}

(RATIO_FIRST, RATIO_SAME, RATIO_DOUBLE, RATIO_TRIPLE, RATIO_HALF, RATIO_THIRD,
 RATIO_OTHER) = range(N_RATIO)
TOLERANCE = 1


def ratio_class(previous, width: int) -> int:
    """How this width stands to the previous one, within the poll's
    rounding."""
    if previous is None:
        return RATIO_FIRST
    if abs(width - previous) <= TOLERANCE:
        return RATIO_SAME
    if abs(width - 2 * previous) <= 2 * TOLERANCE:
        return RATIO_DOUBLE
    if abs(width - 3 * previous) <= 3 * TOLERANCE:
        return RATIO_TRIPLE
    if abs(2 * width - previous) <= 2 * TOLERANCE:
        return RATIO_HALF
    if abs(3 * width - previous) <= 3 * TOLERANCE:
        return RATIO_THIRD
    return RATIO_OTHER


MULTIPLE_EDGES = (0, 1, 2, 3, 4, 5, 6, 8, 11, 15)


def multiple_class(multiple: int) -> int:
    """The class of a width's rounded multiple of the running unit: 0 with
    no unit, then 1 to 6 each alone, 7 to 8, 9 to 11, and 12 and more."""
    if multiple <= 0:
        return 0
    for i, edge in enumerate(MULTIPLE_EDGES[1:], 1):
        if multiple <= edge:
            return i
    return len(MULTIPLE_EDGES) - 1


def columns(ev, i: int, wb=None, shape: str = "unigram"):
    """The table columns change ``i`` of ``ev`` touches (without the bias)."""
    if shape == "firmware":
        if isinstance(ev, features.FirmwareEvents):
            return ev.columns[i]
        wb_i = wb[i]
        prev_wb = wb[i - 1] if i else features.FW_INITIAL_PREV_WB
        c_del, _ = features.firmware_delta_column(prev_wb, wb_i)
        c_act = features.FW_N_WIDTH_BUCKETS + min(max(ev.active[i], 1), features.FW_N_ACTIVE) - 1
        return (wb_i, c_del, c_act)
    direction = ev.dirs[i]
    out = [wb[i] * 2 + direction,
           N_WIDTH_DIR + (ev.bits[i] > 1),
           N_WIDTH_DIR + N_BITS + ratio_class(ev.widths[i - 1] if i else None, ev.widths[i]) * 2
           + direction,
           N_WIDTH_DIR + N_BITS + N_RATIO * 2 + multiple_class(ev.multiples[i]) * 2 + direction]
    if shape == "bigram":
        previous_wb = wb[i - 1] if i else features.NO_EVENT
        out.append(UNIGRAM_COLUMNS + previous_wb * features.N_WIDTH_BUCKETS + wb[i])
    return tuple(out)


def firmware_lead_decision(scores, margin: int) -> tuple[bool, str | None, int]:
    """``(committed, answer, cycles)`` matching ``lead_loop`` in
    ``classify_learned.asm`` over centered ``scores`` (``PM[c] = 64 + s``)."""
    fw_scores = [FW_SCORE_BIAS + scores[c] for c in FW_KNOWN_ORDER] + [FW_SCORE_BIAS]
    cyc = 4
    r1_best = 0
    r2_sec = 0
    line_cfg = 0
    for idx, s in enumerate(fw_scores):
        pm_after = 2 + idx
        cyc += 7
        if s >= r2_sec:
            cyc += 4
            r2_sec = s
            if s != r1_best:
                cyc += 3
                if s > r1_best:
                    cyc += 4
                    r2_sec = r1_best
                    r1_best = s
                    line_cfg = pm_after
        cyc += 4
    cyc += 4
    if line_cfg == 7:
        return False, None, cyc
    cyc += 6
    if r1_best - r2_sec < margin:
        return False, None, cyc
    cyc += 3
    if line_cfg == 3:
        return True, "ws2812", cyc + 3
    return True, MBOX_BYTE_VERDICTS[line_cfg], cyc + 1


def clamp(x: int, limit: int) -> int:
    return -limit if x < -limit else limit if x > limit else x


def leader(scores):
    """``(class, lead)``: the class with the highest score and how far it is
    ahead of the next one (``0 .. 2 * limit``, so a firmware comparing 8-bit
    scores must compare unsigned or saturate the difference rather than use
    a signed byte subtraction that wraps above 127)."""
    best = second = None
    for c, s in enumerate(scores):
        if best is None or s > scores[best]:
            second = best
            best = c
        elif second is None or s > scores[second]:
            second = c
    return best, scores[best] - scores[second]


# ------------------------------------------------------------------ table
class ScoreTable:
    """The additive score table, in the integers the firmware would add.

    ``weights[class]`` is one row of ``shape`` columns and ``bias`` one
    start value per class.  Each change adds its columns to every class one
    at a time, in the order :func:`columns` gives them, and saturates to
    ``-limit .. limit`` after every add (an 8-bit signed register, so no sum
    wraps).  After ``min_events`` changes, a protocol
    that leads the next class by ``margin`` is committed at that change.
    "unknown" is never committed early: a trace no protocol wins by its end
    is answered "unknown" then.
    """

    name = "score-table"

    def __init__(self, weights, bias, margin: int, shape: str = "unigram", min_events: int = 4,
                 max_events: int = 48, limit: int = 127, table_name: str = None):
        if len(weights) != N_CLASSES or any(len(row) != SHAPES[shape] for row in weights):
            raise ValueError(f"the {shape} table needs {N_CLASSES} rows of {SHAPES[shape]}")
        if len(bias) != N_CLASSES:
            raise ValueError("one bias per class")
        if not 0 <= margin <= 2 * limit:
            raise ValueError("margin out of range")
        self.weights = [list(row) for row in weights]
        self.bias = list(bias)
        self.margin = margin
        self.shape = shape
        self.min_events = min_events
        self.max_events = max_events
        self.limit = limit
        self.n_columns = SHAPES[shape]
        self.table_name = table_name or f"{self.name}-{shape}"

    def start(self):
        """The scores before any change: the bias."""
        return list(self.bias)

    def step_columns(self, scores, cols) -> list:
        """The scores after adding ``cols`` in order with per-add saturation."""
        out = []
        for c in range(N_CLASSES):
            row = self.weights[c]
            s = scores[c]
            for col in cols:
                s = clamp(s + row[col], self.limit)
            out.append(s)
        return out

    def step(self, scores, ev, i: int, wb=None) -> list:
        """The scores after change ``i``.  This is the firmware's update."""
        return self.step_columns(scores, columns(ev, i, wb, self.shape))

    def run(self, ev):
        """``(scores, events used, stopped)``: the scores where the table
        stopped, after how many changes, and whether the margin stopped it."""
        if self.shape == "firmware" and isinstance(ev, features.FirmwareEvents):
            scores = self.start()
            n = min(len(ev), self.max_events)
            for i in range(n):
                scores = self.step(scores, ev, i)
                if i + 1 >= self.min_events:
                    won, _, _ = firmware_lead_decision(scores, self.margin)
                    if won:
                        return scores, i + 1, True
            return scores, n, False
        wb = features.buckets(ev)
        scores = self.start()
        n = min(len(ev), self.max_events)
        for i in range(n):
            scores = self.step(scores, ev, i, wb)
            if i + 1 >= self.min_events:
                best, lead = leader(scores)
                if best != UNKNOWN_INDEX and lead >= self.margin:
                    return scores, i + 1, True
        return scores, n, False

    def classify_firmware(self, fw_ev: features.FirmwareEvents):
        """Cycle-exact classification matching ``classify_learned.asm``."""
        if not len(fw_ev):
            return traces.UNKNOWN, fw_ev.timeout_ns
        scores = self.start()
        add_edge = 0
        n = min(len(fw_ev), self.max_events)
        for i in range(n):
            cur_edge = fw_ev.base_edges[i] + add_edge
            scores = self.step(scores, fw_ev, i)
            if i + 1 >= self.min_events:
                won, ans, lead_cyc = firmware_lead_decision(scores, self.margin)
                add_edge += lead_cyc
                if won:
                    commit_ns = (cur_edge + lead_cyc) * features.CYCLE_NS
                    if commit_ns <= fw_ev.duration_ns:
                        return ans, commit_ns
                    return traces.UNKNOWN, fw_ev.duration_ns
        end_ns = (fw_ev.base_edges[n - 1] + add_edge + fw_ev.end_unknown_cycles) * features.CYCLE_NS
        return traces.UNKNOWN, min(end_ns, fw_ev.duration_ns)

    def classify(self, waveform):
        if self.shape == "firmware":
            return self.classify_firmware(features.firmware_events(waveform))
        return self.classify_events(features.events(waveform))

    def classify_events(self, ev):
        if self.shape == "firmware" and isinstance(ev, features.FirmwareEvents):
            return self.classify_firmware(ev)
        if not len(ev):
            return traces.UNKNOWN, ev.duration_ns
        scores, used, stopped = self.run(ev)
        if stopped:
            return CLASSES[leader(scores)[0]], ev.times[used - 1]
        return traces.UNKNOWN, ev.duration_ns

    def table_bytes(self, bits_per_weight: int = 4) -> int:
        if self.shape == "firmware":
            # 6 initial score words + 21 packed 16-bit column words in SRAM.
            return 2 * (N_CLASSES + self.n_columns)
        return math.ceil(N_CLASSES * (self.n_columns + 1) * bits_per_weight / 8)


# ------------------------------------------------------------------- tree
class DecisionTree:
    """A CART tree over the first ``horizon`` changes.

    ``nodes`` is a nested list: ``[feature, value, left, right, counts]``
    for a fork and ``[-1, class, purity, counts]`` for a leaf.  A fork is
    taken left when the feature is at most the value.  ``counts`` are the
    fit traces that reached the node by class.  Prediction stops at depth
    ``depth`` (a pruned view of the same tree) and commits the node's
    majority class only when its purity is at least ``purity``; a trace
    with fewer changes than the horizon is judged at its end.  A trace
    with exactly ``horizon`` changes is also timed at the end of the capture,
    not at its last change, so its time to recognition is an upper bound.
    """

    name = "decision-tree"

    def __init__(self, nodes, horizon: int, depth: int, purity: float, table_name=None):
        self.nodes = nodes
        self.horizon = horizon
        self.depth = depth
        self.purity = purity
        self.table_name = table_name or f"{self.name}-h{horizon}-d{depth}-p{purity:g}"

    def leaf(self, x):
        """``[class, purity]`` of the leaf ``x`` ends in at ``depth``: a
        fork cut off by the depth cap is read as a leaf of its counts."""
        node = self.nodes
        for _ in range(self.depth):
            if node[0] < 0:
                return node[1], node[2]
            node = node[2] if x[node[0]] <= node[1] else node[3]
        if node[0] < 0:
            return node[1], node[2]
        counts = node[4]
        top = max(counts)
        return counts.index(top), top / sum(counts)

    @staticmethod
    def inputs(ev: features.Events, horizon: int):
        """The tree's inputs: width bucket, direction, wires moved, the
        width's multiple of the running unit and its ratio to the previous
        width, for each of the first ``horizon`` changes, then how many
        there were.  A change that never came reads the largest bucket
        and minus one elsewhere."""
        x = []
        for i in range(horizon):
            if i < len(ev):
                x += [features.width_bucket(ev.widths[i]), ev.dirs[i], ev.bits[i], ev.multiples[i],
                      ratio_class(ev.widths[i - 1] if i else None, ev.widths[i])]
            else:
                x += [features.NO_EVENT, -1, -1, -1, -1]
        x.append(min(len(ev), horizon))
        return x

    def classify(self, waveform):
        return self.classify_events(features.events(waveform))

    def classify_events(self, ev: features.Events):
        if not len(ev):
            return traces.UNKNOWN, ev.duration_ns
        answer, purity = self.leaf(self.inputs(ev, self.horizon))
        used = min(len(ev), self.horizon)
        if purity < self.purity:
            return traces.UNKNOWN, ev.duration_ns
        t = ev.times[used - 1] if used < len(ev) else ev.duration_ns
        return CLASSES[answer], t


# ----------------------------------------------------------------- forest
def real_width(w: int) -> float:
    """A width in polls as a number a tree may threshold: its square root
    keeps the small buckets apart without a logarithm."""
    return math.sqrt(w)


def rich_inputs(ev: features.Events, max_events: int = 256):
    """Whole-trace statistics for the ceiling: bucket, direction and
    wire-count histograms, the multiples of the running unit, a bigram's
    most common frequency, spread and periodicity of the widths, and how
    well they fit multiples of the shortest.  Real numbers, divisions and
    as many of them as please: the opposite of what the engine can afford.
    A line that never moved gives all zeros."""
    n = len(ev)
    widths = ev.widths[:max_events]
    m = max(len(widths), 1)
    wb = features.buckets(ev)[:max_events]
    out = [n, real_width(n), ev.active[-1] if n else 0]
    hist = [0] * features.N_WIDTH_BUCKETS
    for b in wb:
        hist[b] += 1
    out += [c / m for c in hist]
    wd = [0] * (2 * features.N_WIDTH_BUCKETS)
    for b, d in zip(wb, ev.dirs):
        wd[2 * b + d] += 1
    out += [c / m for c in wd]
    mh = [0] * (2 * 16)
    for q, d in zip(ev.multiples[:max_events], ev.dirs[:max_events]):
        mh[2 * q + d] += 1
    out += [c / m for c in mh]
    out.append(sum(b > 1 for b in ev.bits[:max_events]) / m)
    out.append(sum(ev.dirs[:max_events]) / m)
    if n:
        out += [real_width(min(widths)), real_width(max(widths)),
                sum(map(real_width, widths)) / n]
        mean = sum(map(real_width, widths)) / n
        out.append(sum((real_width(w) - mean) ** 2 for w in widths) / n)
    else:
        out += [0.0] * 4
    bigram = {}
    for a, b in zip(wb, wb[1:]):
        key = a * features.N_WIDTH_BUCKETS + b
        bigram[key] = bigram.get(key, 0) + 1
    top = sorted(bigram.values(), reverse=True)[:3]
    out.append(top[0] / m if top else 0.0)
    out.append(sum(top) / m if top else 0.0)
    counts = {}
    for w in widths:
        counts[w] = counts.get(w, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    out += [real_width(len(counts)), ranked[0][1] / m if ranked else 0.0,
            ranked[1][1] / m if len(ranked) > 1 else 0.0]
    out.append(sum(abs(b - a) <= 1 for a, b in zip(widths, widths[1:])) / m)
    if n and min(widths) >= 2:
        unit = min(widths)
        gaps = [abs(w - unit * round(w / unit)) for w in widths]
        out += [sum(g <= 1 for g in gaps) / n, real_width(max(round(w / unit) for w in widths)),
                sum(gaps) / n / unit]
    else:
        out += [0.0] * 3
    out.append(sum(ratio_class(widths[i - 1], widths[i]) == RATIO_SAME
                   for i in range(1, len(widths))) / m)
    out.append(real_width(features.units(widths)[-1]) if widths else 0.0)
    return out


N_RICH = len(rich_inputs(features.Events([0], [1], [1], [1], [1], [1], [0], 1)))


class Forest:
    """Bagged CART trees on :func:`rich_inputs`, each on a bootstrap of the
    fit split and a random subset of the inputs, voting by mean class
    probability.  The ceiling; ``trees`` hold binned inputs and
    ``bins[f]`` are the cut points that bin input ``f``."""

    name = "forest"

    def __init__(self, trees, bins, min_events: int = 4, table_name=None):
        self.trees = trees
        self.bins = bins
        self.min_events = min_events
        self.table_name = table_name or self.name

    def bin(self, x):
        import bisect
        return [bisect.bisect_left(cuts, v) for cuts, v in zip(self.bins, x)]

    def probabilities(self, x):
        binned = self.bin(x)
        total = [0.0] * N_CLASSES
        for root in self.trees:
            node = root
            while node[0] >= 0:
                node = node[2] if binned[node[0]] <= node[1] else node[3]
            counts = node[3]
            n = sum(counts)
            for c in range(N_CLASSES):
                total[c] += counts[c] / n
        return [t / len(self.trees) for t in total]

    def classify(self, waveform):
        return self.classify_events(features.events(waveform))

    def classify_events(self, ev: features.Events):
        if not len(ev):
            return traces.UNKNOWN, ev.duration_ns
        p = self.probabilities(rich_inputs(ev))
        best = max(range(N_CLASSES), key=p.__getitem__)
        if best == UNKNOWN_INDEX:
            return traces.UNKNOWN, ev.duration_ns
        return CLASSES[best], ev.duration_ns


# ------------------------------------------------------------ the weights
WEIGHTS = Path(__file__).with_name("learned.json")


def score_table(spec: dict) -> ScoreTable:
    """The :class:`ScoreTable` a ``score_table`` or ``score_table_bigram``
    entry of ``learned.json`` describes."""
    return ScoreTable(spec["weights"], spec["bias"], spec["margin"], spec["shape"],
                      spec["min_events"], spec["max_events"], spec["limit"], spec["name"])


def decision_tree(spec: dict) -> DecisionTree:
    return DecisionTree(spec["nodes"], spec["horizon"], spec["depth"], spec["purity"], spec["name"])


def load(path=None) -> dict:
    """The committed weights, parsed."""
    return json.loads(Path(path or WEIGHTS).read_text())


def candidates(doc: dict) -> dict:
    """``{name: model}`` for the candidates a chip could run (including the
    one-engine firmware table) and the bigram variant."""
    out = {}
    for key in ("score_table", "score_table_firmware", "score_table_bigram", "decision_tree"):
        if doc.get(key):
            model = score_table(doc[key]) if key.startswith("score_table") else decision_tree(doc[key])
            out[model.table_name] = model
    return out
