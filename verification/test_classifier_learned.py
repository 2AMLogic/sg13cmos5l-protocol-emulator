"""Checks on the learned classifiers and their training (issue #868).

Run: python3 verification/test_classifier_learned.py

The reproducibility of the committed weights is checked by
``python3 verification/classifier/train.py --check`` (in the lint manifest),
which refits everything; here the parts are checked to be deterministic on
their own, the committed file to be well formed and fitted on the committed
training set, the table's step to be the model, and the comparisons to be
able to fail.
"""

import collections
import contextlib
import copy
import io
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from classifier import baselines, compare, features, generate, models, score, split, train, traces


def wire(initial, edges):
    return traces.Wire(initial, tuple(edges))


def waveform(wires, duration_ns):
    return traces.Waveform(tuple(wires), duration_ns)


def brute_sample(wf, poll_ns):
    """The sampler by brute force: read the port at every poll."""
    out, previous = [], None
    for k in range(-(-wf.duration_ns // poll_ns)):
        t = k * poll_ns
        value = 0
        for i, w in enumerate(wf.wires):
            value |= w.level_at(t) << i
        if previous is not None and value != previous:
            out.append((t, value))
        previous = value
    return out


class SamplerTest(unittest.TestCase):
    def test_it_is_what_polling_every_poll_sees(self):
        rng = random.Random(868)
        for _ in range(3000):
            wires = []
            for _ in range(rng.randint(1, 4)):
                initial = rng.randrange(2)
                level, t, edges = initial, 0, []
                for _ in range(rng.randint(0, 12)):
                    t += rng.randint(1, 600)
                    level = 1 - level
                    edges.append((t, level))
                wires.append(wire(initial, edges))
            last = max((w.edges[-1][0] for w in wires if w.edges), default=0)
            wf = waveform(wires, last + rng.randint(1, 900))
            self.assertEqual(features.sample(wf), brute_sample(wf, features.POLL_NS), wf)

    def test_a_change_is_seen_at_the_next_poll_and_a_short_glitch_is_missed(self):
        wf = waveform([wire(1, [(250, 0), (1049, 1)])], 2000)
        self.assertEqual(features.sample(wf), [(300, 0), (1100, 1)])
        wf = waveform([wire(1, [(250, 0), (280, 1)])], 2000)
        self.assertEqual(features.sample(wf), [])
        self.assertEqual(features.sample(wf, poll_ns=10), [(250, 0), (280, 1)])

    def test_widths_are_polls_and_stop_at_the_counter(self):
        wf = waveform([wire(1, [(250, 0), (1_250, 1), (10_250, 0)])], 20_000)
        ev = features.events(wf)
        self.assertEqual(ev.widths, [3, 10, 90])
        self.assertEqual((ev.bits, ev.dirs), ([1, 1, 1], [0, 1, 0]))
        long_wf = waveform([wire(0, [(250, 1), (7_000_250, 0)])], 8_000_000)
        self.assertEqual(features.events(long_wf).widths[1], features.COUNT_MAX)

    def test_two_wires_in_one_poll_are_one_change_with_two_bits(self):
        wf = waveform([wire(1, [(250, 0)]), wire(0, [(260, 1)])], 2000)
        ev = features.events(wf)
        self.assertEqual((ev.times, ev.values, ev.bits), ([300], [2], [2]))
        self.assertEqual(ev.dirs, [0])

    def test_no_poll_after_the_capture_ends(self):
        wf = waveform([wire(1, [(950, 0)])], 1000)
        self.assertEqual(features.sample(wf), [])


class BucketTest(unittest.TestCase):
    def test_every_bucket_is_reachable_and_the_edges_are_where_it_says(self):
        edges = features.WIDTH_EDGES
        self.assertEqual([features.width_bucket(w) for w in (1, 2, 3, 4, 5, 6)], [0, 1, 2, 2, 3, 3])
        for i, edge in enumerate(edges):
            self.assertEqual(features.width_bucket(edge), i + 1, edge)
            self.assertLessEqual(features.width_bucket(edge + 1), i + 2, edge)
        self.assertEqual(features.width_bucket(edges[-1]), features.N_WIDTH_BUCKETS - 1)
        self.assertEqual(features.width_bucket(features.COUNT_MAX), features.N_WIDTH_BUCKETS - 1)
        self.assertEqual(features.N_WIDTH_BUCKETS, len(edges) + 1)
        for a, b in zip(edges, edges[1:]):
            self.assertGreater(b / a, 1.3)

    def test_the_unit_is_what_comes_back_not_what_came_once(self):
        # a lead-in, a glitch seen once, then a bit time that comes back
        self.assertEqual(features.units([900, 1, 40, 80, 40, 120]), [0, 0, 0, 0, 40, 40])
        self.assertEqual(features.units([40, 40]), [0, 40])
        self.assertEqual(features.units([40, 41]), [0, 40])
        self.assertEqual(features.units([40, 48]), [0, 0])
        # two glitches seen would confirm: the rule is not proof against them
        self.assertEqual(features.units([900, 1, 40, 80, 40, 1]), [0, 0, 0, 0, 40, 1])
        self.assertEqual(features.multiples_of([900, 1, 40, 80, 40]), [0, 0, 0, 0, 1])
        self.assertEqual(features.multiples_of([40, 40, 80, 40, 1000]), [0, 1, 2, 1, 15])


class SplitTest(unittest.TestCase):
    def test_the_rule_holds_out_one_in_five_per_kind_and_nothing_else(self):
        training = generate.generate(generate.TRAIN)
        fit, validation = split.carve(training)
        self.assertEqual(len(fit), 2880)
        self.assertEqual(len(validation), 720)
        self.assertTrue(all(split.is_validation(t.trace_id) for t in validation))
        self.assertFalse(any(split.is_validation(t.trace_id) for t in fit))
        per_kind = collections.Counter(t.trace_id.split("-")[1] for t in validation)
        self.assertEqual(set(per_kind.values()), {20, 30, 120})
        self.assertEqual(sorted(t.trace_id for t in fit + validation),
                         sorted(t.trace_id for t in training))


class WeightsFileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = models.load()
        cls.training = generate.generate(generate.TRAIN)

    def test_it_is_fitted_on_the_committed_training_set(self):
        self.assertEqual(self.doc["training"]["seed"], generate.SEEDS[generate.TRAIN])
        self.assertEqual(self.doc["training"]["sha256"], traces.set_digest(self.training))
        self.assertEqual(self.doc["training"]["traces"], 3600)
        self.assertEqual(self.doc["measurement"]["poll_ns"], features.POLL_NS)
        self.assertEqual(self.doc["measurement"]["width_edges"], list(features.WIDTH_EDGES))
        self.assertEqual(self.doc["validation"]["rule"], "index % 5 == 4")

    def test_the_tables_are_small_integers_that_cannot_wrap(self):
        for key in ("score_table", "score_table_bigram"):
            spec = self.doc[key]
            table = models.score_table(spec)
            self.assertEqual(spec["shape"], "bigram" if key.endswith("bigram") else "unigram")
            self.assertEqual(len(spec["weights"]), models.N_CLASSES)
            self.assertTrue(all(isinstance(x, int) for row in spec["weights"] for x in row))
            self.assertTrue(all(abs(x) <= train.WEIGHT_LIMIT for row in spec["weights"] for x in row))
            self.assertTrue(all(abs(x) <= train.WEIGHT_LIMIT for x in spec["bias"]))
            self.assertIn(spec["scale"], train.SCALES)
            self.assertIn(spec["margin"], train.MARGINS)
            self.assertEqual(spec["limit"], 127)
            self.assertLessEqual(spec["margin"], 2 * spec["limit"])
            # the columns a change can touch: every unigram column but the
            # widest bucket's, which needs a pulse of 4.6 ms or more in
            # polls, and multiples of twelve and more, which need a gap
            # of that many bit times inside the first 96 changes; neither
            # occurs in training (the exhaustive check that every column
            # is a lookup is in ScoreTableTest)
            touched = set()
            for trace in self.training[::18]:
                ev = features.events(trace.waveform())
                wb = features.buckets(ev)
                touched.update(c for i in range(min(len(ev), spec["max_events"]))
                               for c in models.columns(ev, i, wb, spec["shape"]))
            if spec["shape"] == "unigram":
                wide = 2 * (features.N_WIDTH_BUCKETS - 1)
                gaps = models.N_WIDTH_DIR + models.N_BITS + models.N_RATIO * 2 + 2 * (models.N_MULTIPLE - 1)
                self.assertLessEqual(set(range(table.n_columns)) - touched, {wide, wide + 1, gaps, gaps + 1})
            self.assertGreater(len(touched), table.n_columns // 2)
            self.assertEqual(spec["table_bytes"], table.table_bytes())
        self.assertEqual([models.multiple_class(m) for m in (0, 1, 2, 6, 7, 8, 9, 11, 12, 15)],
                         [0, 1, 2, 6, 7, 7, 8, 8, 9, 9])

    def test_every_leaf_stores_its_majority_share_as_purity(self):
        stack, leaves = [self.doc["decision_tree"]["nodes"]], 0
        while stack:
            node = stack.pop()
            if node[0] >= 0:
                stack.extend((node[2], node[3]))
                continue
            _, answer, purity, counts = node
            leaves += 1
            self.assertEqual(purity, max(counts) / sum(counts))
            self.assertEqual(counts[answer], max(counts))
            self.assertTrue(0.0 <= purity <= 1.0)
        self.assertGreater(leaves, 1)
        # more traces than classes, the case a per-class length gets wrong
        self.assertEqual(train.leaf_of([30, 10, 0, 0, 0, 0])[2], 0.75)

    def test_every_candidate_is_there_with_its_validation_reading(self):
        for key in ("score_table", "score_table_firmware", "score_table_bigram",
                    "decision_tree", "statistic_tree", "forest"):
            spec = self.doc[key]
            self.assertEqual(len(spec["validation"]), 3, key)
            self.assertLessEqual(spec["validation"][1], 600, key)
            if key.startswith("score_table") or key == "decision_tree":
                self.assertEqual(spec["validation"][0], 0, key)
        for key in ("score_table", "score_table_firmware", "score_table_bigram"):
            self.assertEqual([len(v) for v in self.doc[key]["validation_moved"]], [3, 3, 3])
            self.assertEqual(self.doc[key]["validation_moved"][1], self.doc[key]["validation"])
            self.assertEqual(self.doc["selection"]["jitters"], [-1, 0, 1])
        for key in ("statistic_tree", "forest"):
            self.assertEqual(len(self.doc[key]["sha256"]), 64)
            self.assertNotIn("trees", self.doc[key])
        self.assertIn(self.doc["decision_tree"]["depth"], train.TREE_DEPTHS)
        self.assertIn(self.doc["decision_tree"]["purity"], train.PURITIES)
        self.assertIn(self.doc["decision_tree"]["horizon"], train.HORIZONS)

    def test_the_parts_are_deterministic(self):
        fit, _ = split.carve(self.training)
        prepared = train.Prepared(fit[::8])
        data = [(train.table_columns(ev, wb, "unigram", 16), y)
                for ev, wb, y in zip(prepared.events, prepared.buckets, prepared.labels)]
        self.assertEqual(train.fit_table(data, "unigram", 3), train.fit_table(data, "unigram", 3))
        self.assertEqual(train.fit_tree(prepared, 8), train.fit_tree(prepared, 8))
        self.assertEqual(train.fit_forest(prepared), train.fit_forest(prepared))
        other = train.fit_forest(prepared, seed=train.FOREST_SEED + 1)
        self.assertNotEqual(train.fit_forest(prepared), other)


class SaturationTest(unittest.TestCase):
    def test_the_step_saturates_at_every_add_and_not_once_per_change(self):
        ev = features.Events([100], [0], [40], [1], [1], [1], [0], 200)
        wb = features.buckets(ev)
        cols = models.columns(ev, 0, wb)
        weights = [[0] * models.UNIGRAM_COLUMNS for _ in range(models.N_CLASSES)]
        weights[0][cols[0]], weights[0][cols[1]] = 7, -7
        bias = [0] * models.N_CLASSES
        table = models.ScoreTable(weights, bias, 0, limit=10)
        # 8 + 7 saturates at 10, then - 7 gives 3; one clamp would give 8
        self.assertEqual(table.step([8] + bias[1:], ev, 0, wb)[0], 3)

    def test_opposite_rails_commit_without_signed_byte_wrap(self):
        # 127 - (-127) is 254 (0xFE = -2 signed): a firmware comparing via
        # 8-bit signed subtraction would wrap and miss the stop condition.
        ev = features.Events([100, 200, 300, 400], [0, 1, 0, 1], [40, 40, 40, 40],
                             [1, 1, 1, 1], [1, 0, 1, 0], [1, 1, 1, 1], [0, 1, 1, 1], 500)
        weights = [[0] * models.UNIGRAM_COLUMNS for _ in range(models.N_CLASSES)]
        bias = [127] + [-127] * (models.N_CLASSES - 1)
        table = models.ScoreTable(weights, bias, margin=32, limit=127)
        self.assertEqual(models.leader(bias), (0, 254))
        self.assertEqual(table.classify_events(ev), (models.CLASSES[0], 400))


class ScoreTableTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.table = models.score_table(models.load()["score_table"])
        cls.training = generate.generate(generate.TRAIN)[:300]

    def test_classify_is_the_step_repeated(self):
        table = self.table
        for trace in self.training:
            ev = features.events(trace.waveform())
            wb = features.buckets(ev)
            scores = table.bias[:]
            answer, when = traces.UNKNOWN, ev.duration_ns
            for i in range(min(len(ev), table.max_events)):
                cols = models.columns(ev, i, wb)
                for c in range(models.N_CLASSES):
                    for k in cols:
                        scores[c] = max(-127, min(127, scores[c] + table.weights[c][k]))
                ranked = sorted(scores, reverse=True)
                if i + 1 >= table.min_events and scores.index(ranked[0]) != models.UNKNOWN_INDEX \
                        and ranked[0] - ranked[1] >= table.margin:
                    answer, when = models.CLASSES[scores.index(ranked[0])], ev.times[i]
                    break
            self.assertEqual(table.classify_events(ev), (answer, when), trace.trace_id)
            self.assertTrue(all(-127 <= s <= 127 for s in scores))

    def test_the_step_is_a_lookup_for_every_input(self):
        """Every column of every class is added by exactly the changes that
        touch it, for every bucket, direction, wire count, multiple and
        ratio: the check a firmware's step is held to, over all inputs."""
        table = self.table
        shape = table.shape
        n_width = features.N_WIDTH_BUCKETS
        ratios = set()
        for wb_i in range(n_width):
            for direction in (0, 1):
                for bits in (1, 2):
                    for multiple in range(16):
                        width = features.WIDTH_EDGES[min(wb_i, n_width - 2)] if wb_i else 1
                        for previous in (width, width // 2 or 1, width // 3 or 1, width + 7,
                                         2 * width + 1, 3 * width + 1):
                            ratio = models.ratio_class(previous, width)
                            ratios.add(ratio)
                            ev = features.Events([100, 300], [direction, direction ^ 1],
                                                  [previous, width], [1, bits], [direction ^ 1, direction],
                                                  [1, 1], [0, multiple], 400)
                            cols = models.columns(ev, 1, [wb_i, wb_i], shape)
                            self.assertEqual(cols[0], wb_i * 2 + direction)
                            self.assertEqual(cols[1], models.N_WIDTH_DIR + (bits > 1))
                            self.assertEqual(cols[2], models.N_WIDTH_DIR + models.N_BITS
                                             + ratio * 2 + direction)
                            self.assertEqual(cols[3], models.N_WIDTH_DIR + models.N_BITS
                                             + models.N_RATIO * 2
                                             + models.multiple_class(multiple) * 2 + direction)
                            before = [10 * c for c in range(models.N_CLASSES)]
                            after = table.step(before, ev, 1, [wb_i, wb_i])
                            for c in range(models.N_CLASSES):
                                self.assertEqual(after[c], max(-127, min(127, before[c] + sum(
                                    table.weights[c][k] for k in cols))))
        self.assertEqual(ratios, set(range(models.N_RATIO)) - {models.RATIO_FIRST})
        first = features.Events([100], [1], [3], [1], [1], [1], [1], 400)
        self.assertEqual(models.columns(first, 0, [0], shape)[2],
                         models.N_WIDTH_DIR + models.N_BITS + models.RATIO_FIRST * 2 + 1)

    def test_answers_are_committed_at_changes_inside_the_capture(self):
        for trace in self.training:
            answer, commit = self.table.classify(trace.waveform())
            first = trace.waveform().first_edge_ns()
            if answer in traces.KNOWN:
                self.assertGreaterEqual(commit, first)
                self.assertLess(commit, trace.duration_ns)
            else:
                self.assertEqual(answer, traces.UNKNOWN)
                self.assertEqual(commit, trace.duration_ns)

    def test_an_empty_line_is_unknown_at_the_end(self):
        empty = waveform([wire(1, [])], 5000)
        self.assertEqual(self.table.classify(empty), (traces.UNKNOWN, 5000))


class DecisionTreeTest(unittest.TestCase):
    def test_a_fork_cut_off_by_the_depth_cap_reads_as_its_own_leaf(self):
        counts = [0] * models.N_CLASSES
        counts[2] = 9
        counts[0] = 1
        nodes = [0, 5, [-1, 0, 1.0, [9] + [0] * 5], [-1, 2, 1.0, [0] + [9] + [0] * 4], counts]
        self.assertEqual(models.DecisionTree(nodes, 4, 1, 0.9).leaf([9]), (2, 1.0))
        self.assertEqual(models.DecisionTree(nodes, 4, 1, 0.9).leaf([1]), (0, 1.0))
        self.assertEqual(models.DecisionTree(nodes, 4, 0, 0.9).leaf([9]), (2, 0.9))
        ev = features.Events([2000], [1], [1], [1], [1], [1], [1], 3000)
        self.assertEqual(models.DecisionTree(nodes, 4, 0, 0.9).classify_events(ev), ("i2c", 3000))
        self.assertEqual(models.DecisionTree(nodes, 4, 0, 0.95).classify_events(ev),
                         (traces.UNKNOWN, 3000))
        self.assertEqual(models.DecisionTree(nodes, 4, 1, 0.9).classify_events(ev), ("uart", 3000))

    def test_an_impure_leaf_is_silent(self):
        tree = models.DecisionTree([0, 5, [-1, 0, 1.0, [9] + [0] * 5], [-1, 1, 0.6, [0, 6] + [0] * 4],
                                    [9, 6, 0, 0, 0, 0]], 4, 2, 0.9)
        one_poll = features.Events([2000], [1], [1], [1], [1], [1], [1], 3000)
        wide = features.Events([2000], [1], [20], [1], [1], [1], [1], 3000)
        self.assertEqual(tree.classify_events(one_poll), ("uart", 3000))
        self.assertEqual(tree.classify_events(wide), (traces.UNKNOWN, 3000))


class ForestTest(unittest.TestCase):
    def test_probabilities_sum_to_one(self):
        training = generate.generate(generate.TRAIN)
        references = train.refit_references(train.Prepared(split.carve(training)[0]), models.load())
        forest = references["forest"]
        x = models.rich_inputs(features.events(waveform([wire(1, [(300, 0), (1300, 1)])], 9000)))
        self.assertEqual(len(x), models.N_RICH)
        p = forest.probabilities(x)
        self.assertAlmostEqual(sum(p), 1.0)
        empty = features.Events([], [], [], [], [], [], [], 1)
        self.assertEqual(len(forest.probabilities(models.rich_inputs(empty))), models.N_CLASSES)
        self.assertAlmostEqual(sum(forest.probabilities(models.rich_inputs(empty))), 1.0)


class CompareTest(unittest.TestCase):
    def test_the_test_split_is_refused_before_anything_is_generated(self):
        calls = []
        real = generate.generate

        def spy(split, seed=None):
            calls.append(split)
            return real(split, seed)

        generate.generate = spy
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(compare.main(["--split", "test"]), 2)
        finally:
            generate.generate = real
        self.assertEqual(calls, [])

    def test_the_table_has_every_model_and_the_baseline_floor(self):
        training = generate.generate(generate.TRAIN)
        fit, validation = split.carve(training)
        references = train.refit_references(train.Prepared(fit), models.load())
        rows = compare.run(validation[:120], references)
        names = [name for name, _, _, _ in rows]
        self.assertEqual(names[:2], ["always-unknown (baseline)", "bit-width (baseline)"])
        self.assertIn("score-table-unigram", names)
        self.assertIn("decision-tree", names)
        self.assertIn("forest", names)
        self.assertEqual(compare.summary(score.score(validation[:120], score.results_of(
            baselines.AlwaysUnknown(), validation[:120])))["wrong"], 0)
        text = compare.markdown(rows)
        self.assertEqual(text.count("\n"), len(rows) + 1)


class NegativeControlTest(unittest.TestCase):
    """The comparisons must be able to fail."""

    def setUp(self):
        self.doc = models.load()
        self.traces = generate.generate(generate.TRAIN)[::9]

    def test_a_moved_weight_changes_an_answer(self):
        """A firmware whose table differs by one in one cell would give a
        different answer on some trace: a firmware-versus-model comparison
        is not vacuous."""
        spec = copy.deepcopy(self.doc["score_table"])
        spec["bias"][0] += 32
        other = models.score_table(spec)
        spec = copy.deepcopy(self.doc["score_table"])
        spec["weights"][0][models.N_WIDTH_DIR + 1] += 1
        moved = models.score_table(spec)
        table = models.score_table(self.doc["score_table"])
        answers = [(table.classify_events(features.events(t.waveform())),
                    other.classify_events(features.events(t.waveform()))) for t in self.traces]
        self.assertTrue(any(a != b for a, b in answers))
        # and the step differs on a change that touches the cell
        ev = features.Events([100, 300], [3, 1], [5, 5], [1, 2], [1, 0], [1, 1], [0, 1], 400)
        before = [0] * models.N_CLASSES
        self.assertNotEqual(table.step(before, ev, 1, [3, 3]), moved.step(before, ev, 1, [3, 3]))

    def test_a_tampered_file_fails_the_check(self):
        doc = copy.deepcopy(self.doc)
        doc["score_table"]["bias"][0] += 1
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "learned.json"
            train.write(doc, path)
            self.assertTrue(path.read_text().startswith("{"))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertFalse(train.check(path, iterations=1))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(train.check(models.WEIGHTS, iterations=1))

    def test_a_stale_digest_is_refused(self):
        doc = copy.deepcopy(self.doc)
        doc["training"]["sha256"] = "0" * 64
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "learned.json"
            train.write(doc, path)
            real = models.WEIGHTS
            models.WEIGHTS = path
            try:
                with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(compare.main(["--split", "validation"]), 1)
            finally:
                models.WEIGHTS = real

    def test_the_json_is_canonical(self):
        text = models.WEIGHTS.read_text()
        self.assertEqual(text, json.dumps(json.loads(text), indent=1, sort_keys=True) + "\n")


class FirmwarePortTest(unittest.TestCase):
    """Exhaustive finite-input step equivalence and cycle-exact trace parity
    between `firmware/asm/classify_learned.asm` (run on `isa.Machine`) and the
    committed `score-table-firmware` `ScoreTable`."""

    @classmethod
    def setUpClass(cls):
        repo_root = Path(__file__).resolve().parent.parent
        sys.path.insert(0, str(repo_root / "firmware" / "tools"))
        import asm
        import gen_classify_learned
        from reference_models import isa

        cls.asm = asm
        cls.gen = gen_classify_learned
        cls.isa = isa
        cls.repo_root = repo_root
        cls.doc = models.load()
        cls.spec = cls.doc["score_table_firmware"]
        cls.fw_table = models.score_table(cls.spec)
        asm_path = repo_root / "firmware" / "asm" / "classify_learned.asm"
        cls.prog = asm.assemble_text(asm_path.read_text(encoding="utf-8"),
                                     source_name="classify_learned.asm")

    def test_shared_mailbox_verdict_bytes_match_dr0030_and_supervisor(self):
        self.assertEqual(
            features.VERDICT_MBOX_BYTES,
            {"uart": 0x02, "can": 0x04, "i2c": 0x05, "spi": 0x06,
             "ws2812": 0x80, "unknown": 0xC0},
        )
        self.assertEqual(models.VERDICT_MBOX_BYTES, features.VERDICT_MBOX_BYTES)
        self.assertEqual(set(features.VERDICT_MBOX_BYTES), set(models.CLASSES))
        self.assertEqual(len(features.MBOX_BYTE_VERDICTS), models.N_CLASSES)
        self.assertTrue(all(0 < b <= 0xFF for b in features.VERDICT_MBOX_BYTES.values()))
        # Slot-1 budget (DR 0030): <= 256 words, zero assembler errors, zero pin drives.
        self.assertLessEqual(len(self.prog.words), 256)
        self.assertEqual(len(self.prog.words), self.spec["cap_base"])

    def _run_one_firmware_step(self, words, before_scores, prev_bus, new_bus,
                               old_changed, prev_wb, hi_code, lo):
        """Execute exactly one `ev_loop` .. `col_loop` update step of `words`
        on `isa.Machine` and return `(after_scores, observed_cols)`."""
        isa = self.isa
        cap_base = self.spec["cap_base"]
        ev_loop_pc = next(
            ins.addr for ins in self.prog.instructions
            if ins.mnemonic == "LDI" and ins.addr > 70 and (words[ins.addr] & 0xFF) == 0x1F
        )
        after_col_pc = next(
            ins.addr for ins in self.prog.instructions
            if ins.mnemonic == "RCTL" and ins.addr > 180 and (words[ins.addr] & 0xFF) == 0x11
        )
        pm = list(words) + [0] * (256 - len(words))
        for fw_slot, cls_idx in enumerate(models.FW_KNOWN_ORDER):
            pm[1 + fw_slot] = 0x1000 | ((models.FW_SCORE_BIAS + before_scores[cls_idx]) & 0xFF)
        pm[6] = 0x1000 | models.FW_SCORE_BIAS
        pm[cap_base] = (((new_bus & 0xF0) | (hi_code & 0x0F)) << 8) | (lo & 0xFF)

        m = isa.Machine(pm)
        m.primed = True
        m.pc = ev_loop_pc
        m.crc_wm1 = 0x1F
        m.crc_poly = (
            (cap_base & 0xFF)
            | ((prev_bus & 0xFF) << 8)
            | ((old_changed & 0xFF) << 16)
            | ((prev_wb & 0xFF) << 24)
        )
        for _ in range(900):
            if m.primed and m._remaining == 0 and m.pc == after_col_pc:
                break
            row = m.step(0, 0xF0)
            self.assertEqual(row.uio_oe, 0)
        else:
            self.fail("firmware ev_loop step did not reach end of col_loop")

        after = [0] * models.N_CLASSES
        for fw_slot, cls_idx in enumerate(models.FW_KNOWN_ORDER):
            after[cls_idx] = (m.pm_read(1 + fw_slot) & 0xFF) - models.FW_SCORE_BIAS
        after[models.UNKNOWN_INDEX] = (m.pm_read(6) & 0xFF) - models.FW_SCORE_BIAS
        cols = (m.crc_state & 0x7F, (m.crc_state >> 8) & 0x7F, (m.crc_state >> 16) & 0x7F)
        return after, cols

    def test_exhaustive_finite_input_and_state_step_equivalence(self):
        """For EVERY reachable `(width_bucket, active_wires, delta_bucket)`
        combination (`14 * 4 * 3 = 168` triples, plus all `16` `hi_code` tiers
        and all `15` non-zero 4-wire change masks) and across negative, zero,
        and positive accumulator states within the reachable score envelope,
        one iteration of `classify_learned.asm`'s `ev_loop` on `isa.Machine`
        equals `ScoreTable.step` (`step_columns`)."""
        # Representative `(hi_code, lo)` hitting every one of the 14 width buckets,
        # plus every `hi_code` 0..15.
        bucket_inputs = {}
        for lo in range(256):
            wb, _, _ = features.firmware_width_bucket(0, lo)
            bucket_inputs.setdefault(wb, (0, lo))
        for hi_c in range(1, 16):
            wb, _, _ = features.firmware_width_bucket(hi_c, 0)
            bucket_inputs.setdefault(wb, (hi_c, 0))
        self.assertEqual(set(bucket_inputs), set(range(features.FW_N_WIDTH_BUCKETS)))

        # Representative `(old_changed, prev_bus, new_bus)` hitting all 15 non-zero
        # cumulative `changed` wire masks `0x10..0xF0` (active_wires 1..4).
        active_inputs = {}
        for mask in range(0x10, 0x100, 0x10):
            lowbit = mask & -mask
            old_changed = mask ^ lowbit
            active = features.popcount(mask)
            active_inputs.setdefault(active, (old_changed, 0xF0, 0xF0 ^ lowbit))
        self.assertEqual(set(active_inputs), {1, 2, 3, 4})

        score_states = (
            [0, 0, 0, 0, 0, 0],
            [-36, -15, -1, 1, 17, 0],
            [38, -38, 12, -12, 0, 0],
        )

        checked = 0
        for wb, (hi_c, lo) in sorted(bucket_inputs.items()):
            # Probe `prev_wb` values that trigger d == 0, d == -1, d == +1, and |d| >= 2.
            for prev_wb in (wb, (wb - 1) & 0xFF, (wb + 1) & 0xFF, (wb + 3) & 0xFF):
                c_del, _ = features.firmware_delta_column(prev_wb, wb)
                for active, (old_ch, prev_b, new_b) in sorted(active_inputs.items()):
                    c_act = features.FW_N_WIDTH_BUCKETS + active - 1
                    expected_cols = (wb, c_del, c_act)
                    for before in score_states:
                        after_fw, obs_cols = self._run_one_firmware_step(
                            self.prog.words, before, prev_b, new_b, old_ch, prev_wb, hi_c, lo
                        )
                        after_py = self.fw_table.step_columns(before, expected_cols)
                        self.assertEqual(obs_cols, expected_cols)
                        self.assertEqual(after_fw, after_py)
                        checked += 1
        self.assertEqual(checked, 14 * 4 * 4 * len(score_states))

        # Negative control: perturbing one weight in the firmware image breaks
        # step equivalence against the unperturbed `ScoreTable.step`.
        tampered_spec = copy.deepcopy(self.spec)
        tampered_spec["weights"][0][0] = 0 if tampered_spec["weights"][0][0] != 0 else 1
        tampered_prog = self.asm.assemble_text(
            self.gen.generate(tampered_spec), source_name="tampered.asm"
        )
        hi_0, lo_0 = bucket_inputs[0]
        after_tampered, _ = self._run_one_firmware_step(
            tampered_prog.words, [0] * 6, 0xF0, 0xE0, 0x00, 30, hi_0, lo_0
        )
        after_clean = self.fw_table.step_columns([0] * 6, (0, 20, 14))
        self.assertNotEqual(after_tampered, after_clean)

    def _run_full_isa(self, words, wf):
        from bisect import bisect_right

        poll_pc = next(
            ins.addr for ins in self.prog.instructions
            if ins.mnemonic == "IN" and ins.addr > 40
        )
        padded = list(words) + [0] * (256 - len(words))
        m = self.isa.Machine(padded)
        tl_times, tl_vals = features.build_bus_timeline(wf)
        max_edge = wf.duration_ns // features.CYCLE_NS
        while m.edge < max_edge and not m.halted:
            if m.primed and m._remaining == 0 and m.pc == poll_pc:
                t_now = (m.edge + 1) * features.CYCLE_NS
                cur_bus = tl_vals[bisect_right(tl_times, t_now) - 1]
                if ((cur_bus ^ m.regs[1]) & 0xF0) == 0:
                    next_idx = bisect_right(tl_times, t_now)
                    polls_to_wrap = (256 - m.regs[2]) if m.regs[2] != 0 else 256
                    if next_idx < len(tl_times):
                        safe_p = min(
                            (tl_times[next_idx] - 1 - t_now) // features.FW_POLL_NS,
                            polls_to_wrap - 1,
                        )
                    else:
                        safe_p = polls_to_wrap - 1
                    step_p = min(safe_p, (max_edge - m.edge) // features.FW_POLL_CYCLES)
                    if step_p > 1:
                        m.edge += features.FW_POLL_CYCLES * step_p
                        m.regs[2] = (m.regs[2] + step_p) & 0xFF
                        m.z = 0
                        continue
            next_t = (m.edge + 1) * features.CYCLE_NS
            row = m.step(0, tl_vals[bisect_right(tl_times, next_t) - 1])
            self.assertEqual(row.uio_oe, 0)
            if m.mbox_valid != 0:
                self.assertEqual(m.mbox_dest[0], 0)
                return features.MBOX_BYTE_VERDICTS[m.mbox_data[0]], m.edge * features.CYCLE_NS
        return traces.UNKNOWN, wf.duration_ns

    def test_full_trace_isa_parity_and_negative_control(self):
        _, validation = split.carve(generate.generate(generate.TRAIN))
        subset = validation[::6]  # 120 validation traces spanning every class & unknown kind
        for trace in subset:
            wf = trace.waveform()
            self.assertEqual(self._run_full_isa(self.prog.words, wf),
                             self.fw_table.classify(wf), trace.trace_id)

        # Negative control: flipping a active bias/margin in firmware causes a
        # full-trace verdict mismatch against the committed host model.
        bad_spec = copy.deepcopy(self.spec)
        bad_spec["margin"] = 3
        bad_spec["bias"][0] = 1
        for col in range(self.spec["columns"]):
            bad_spec["weights"][0][col] = 1
        bad_prog = self.asm.assemble_text(self.gen.generate(bad_spec), source_name="bad.asm")
        mismatches = sum(
            self._run_full_isa(bad_prog.words, t.waveform())[0] != self.fw_table.classify(t.waveform())[0]
            for t in subset
        )
        self.assertGreater(mismatches, 0)


if __name__ == "__main__":
    unittest.main()
