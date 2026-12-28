#!/usr/bin/env python3
"""Self-test for Phase 1 large model, modular compression, rules, and distillation (#918).

Standard library only so it runs inside `npm run lint`.  Covers:
- unconstrained large model ceiling trained through the `#917` study harness
  using only unlabelled `waveform` inputs, recording tuning trials and compute,
  and logging parameter count + parameter bits before firmware export,
- five independently toggleable compression steps (`prune_inputs`,
  `prune_units`, `apply_rules`, `quantise`, `repair`) with validation-only step
  logs that never mix parameter counts/bits with measured `asm.py` words and
  never touch `#869`'s contest held-out sets or the study `test` split,
- exhaustive enumeration classifying rules into `"exact"` (0 disagreements
  across every quantised input and state of the replaced sub-computation) vs
  `"approximate"` (recording validation disagreement rate, including protocol
  heuristics broken by jitter/glitches),
- shared rule interface giving `DirectWithRulesMethod` the exact same rules
  with assembled rule instructions counted in its `word_budget` and checked on
  `verification/reference_models/isa.py::Machine`,
- `DistilledScoreTableMethod` trained on the large model's soft outputs on
  `splits.train` only,
- task-agnostic execution on `#920` `second-task-split 1` data with
  task-supplied rules,
- CLI reproducibility across two runs with one seed and consistency of the
  committed plain-data `phase1_step_log.json` and `phase1_rules.json` (no bulk
  weights or traces per DR 0022).
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

VERIFICATION_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIFICATION_DIR.parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

from classifier import generate as contest_generate, traces  # noqa: E402
from classifier_study import compress, equivalence, export, harness  # noqa: E402


def _write_second_task_fixture(root: Path) -> Path:
    """Write tiny `second-task-split 1` files matching #920's FORMAT.md."""
    root.mkdir(parents=True, exist_ok=True)
    classes = ("WALKING", "SITTING", "LAYING")
    channels = ("acc_x", "acc_y", "acc_z")
    patterns = {
        0: (14, 2, 10),
        1: (7, 8, 7),
        2: (1, 14, 2),
    }
    split_groups = {
        "train": ("g1", "g2", "g3"),
        "validation": ("g4", "g5"),
        "test": ("g6", "g7"),
    }
    for split_name, groups in split_groups.items():
        lines = [
            "# format second-task-split 1",
            "# task synthetic-har",
            f"# split {split_name}",
            "# seed 20261224",
            f"# channels {len(channels)} {' '.join(channels)}",
            "# levels 16",
            f"# classes {len(classes)} {' '.join(classes)}",
            "# columns seq_id group class n samples",
        ]
        rows = []
        idx = 0
        for group in groups:
            for cls_id, base in patterns.items():
                for rep in range(3):
                    seq_id = f"{split_name}-{idx:05d}"
                    idx += 1
                    n_steps = 12
                    vals = []
                    for step in range(n_steps):
                        spike = 6 * ((step + rep) % 2) if cls_id == 0 else ((step + rep) % 2)
                        vals.extend(
                            min(15, max(0, b + (spike if ch_i == 0 else (step % 2)) - (cls_id == 2)))
                            for ch_i, b in enumerate(base)
                        )
                    sample_text = " ".join(str(v) for v in vals)
                    rows.append((seq_id, f"{seq_id} {group} {cls_id} {n_steps} {sample_text}"))
        for _, row in sorted(rows, key=lambda item: item[0]):
            lines.append(row)
        (root / f"{split_name}.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    return root


class LargeModelAndDistillationTests(unittest.TestCase):
    def setUp(self):
        self.ds = harness.build_protocol_study_dataset(
            seed=918_101,
            per_kind={"train": 2, "validation": 1, "test": 1},
        )

    def test_large_model_ceiling_uses_only_waveform_and_records_tuning_budget(self):
        for forbidden_seed in contest_generate.SEEDS.values():
            tracker = harness.TuningTracker(harness.TuningBudget(max_trials=2, max_cpu_seconds=30.0))
            with self.assertRaises(harness.ContestFenceError):
                compress.LargeModelMethod().train_large(
                    self.ds.train_splits(), seed=forbidden_seed, budget=tracker
                )

        tracker = harness.TuningTracker(harness.TuningBudget(max_trials=3, max_cpu_seconds=30.0))
        large = compress.LargeModelMethod().train_large(
            self.ds.train_splits(), seed=918_101, budget=tracker
        )
        self.assertEqual(tracker.trials_used, 3)
        self.assertGreaterEqual(tracker.cpu_seconds, 0.0)
        self.assertEqual(large.train_split_sha256, self.ds.train.sha256)
        self.assertGreater(large.param_count, 300)
        self.assertEqual(large.param_bits, large.param_count * 64)
        self.assertFalse(large.is_exportable_firmware())

        def digest(model):
            entry, _, _ = compress._snapshot_step_entry(
                step_index=0, step_name="large_ceiling", enabled=True, state=model,
                val_split=self.ds.validation, word_budget=256,
            )
            return entry.model_sha256

        self.assertEqual(digest(large), digest(replace(large)))
        weights = large.unit_weights
        changed = ((weights[0][0] + 1, *weights[0][1:]), *weights[1:])
        self.assertNotEqual(digest(large), digest(replace(large, unit_weights=changed)))
        self.assertNotEqual(digest(large), digest(replace(large, thresholds=(1.0,) * len(large.classes))))
        units = (replace(large.units[0], cond_pairs=((0, 1),)), *large.units[1:])
        self.assertNotEqual(digest(large), digest(replace(large, units=units)))

        val_score = harness.score_model_on_split(large, self.ds.validation)
        self.assertEqual(val_score["total"], len(self.ds.validation.items))

        # Soft targets form a valid normalized probability distribution over classes.
        probs = large.predict_soft_targets(self.ds.train.items[0].waveform())
        self.assertEqual(set(probs.keys()), set(self.ds.train.classes))
        self.assertAlmostEqual(sum(probs.values()), 1.0, places=6)
        self.assertTrue(all(0.0 <= p <= 1.0 for p in probs.values()))

    def test_run_study_scores_and_measures_the_host_only_ceiling(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "program.asm").write_text("old firmware")
            run = harness.run_study(
                dataset=self.ds, method=compress.LargeModelMethod(), seed=918001,
                word_budget=1024, tuning_budget=harness.TuningBudget(2, 45), out_dir=out,
            )
            result = json.loads((out / "result.json").read_text())
            self.assertEqual(run.score, harness.score_model_on_split(run.model, self.ds.test))
            self.assertEqual(result["validation_score"], harness.score_model_on_split(run.model, self.ds.validation))
            self.assertEqual(result["model_parameters"], {
                "param_count": run.model.param_count, "param_bits": run.model.param_bits,
            })
            self.assertGreater(run.model.param_count, 0)
            self.assertEqual(result["tuning"]["trials_used"], 2)
            self.assertIsNone(run.word_count)
            self.assertIsNone(run.firmware)
            self.assertIsNone(run.equivalence)
            self.assertIsNone(result["firmware_sha256"])
            self.assertFalse((out / "program.asm").exists())

    def test_distilled_model_trains_on_large_model_outputs_on_train_only(self):
        teacher_tracker = harness.TuningTracker(
            harness.TuningBudget(max_trials=2, max_cpu_seconds=30.0)
        )
        teacher = compress.LargeModelMethod().train_large(
            self.ds.train_splits(), seed=918_102, budget=teacher_tracker
        )

        train_wfs = {id(it.waveform()) for it in self.ds.train.items}
        # Note: protocol `tr.waveform()` builds a fresh `Waveform` per call, so
        # track canonical wire signatures rather than object `id`.
        def wf_sig(wf):
            wires = getattr(wf, "wires", None)
            if wires is not None:
                return tuple((w.initial, tuple(w.edges)) for w in wires)
            return wf.steps

        allowed_sigs = {wf_sig(it.waveform()) for it in self.ds.train.items}
        val_sigs = {wf_sig(it.waveform()) for it in self.ds.validation.items} - allowed_sigs
        test_sigs = {wf_sig(it.waveform()) for it in self.ds.test.items} - allowed_sigs
        del train_wfs

        queried_sigs = []
        orig_predict = teacher.predict_soft_targets

        class SpyTeacher:
            train_split_sha256 = teacher.train_split_sha256
            classes = teacher.classes
            task = teacher.task

            def predict_soft_targets(self, waveform, temperature: float = 1.0):
                sig = wf_sig(waveform)
                queried_sigs.append(sig)
                return orig_predict(waveform, temperature=temperature)

        student_tracker = harness.TuningTracker(
            harness.TuningBudget(max_trials=3, max_cpu_seconds=30.0)
        )
        distill_method = compress.DistilledScoreTableMethod(teacher=SpyTeacher(), num_tokens=8)
        student = distill_method.train(
            self.ds.train_splits(),
            seed=918_102,
            budget=student_tracker,
            word_budget=256,
        ).export_integer_model()

        self.assertGreater(len(queried_sigs), 0)
        self.assertTrue(set(queried_sigs).issubset(allowed_sigs))
        self.assertTrue(set(queried_sigs).isdisjoint(val_sigs))
        self.assertTrue(set(queried_sigs).isdisjoint(test_sigs))

        fw = student.build_firmware(word_budget=256)
        self.assertTrue(fw.word_count.deployable)
        self.assertEqual(fw.word_count.count_kind, "measured")
        self.assertLessEqual(fw.word_count.total_words, 256)
        eq = equivalence.check_equivalence(fw)
        self.assertTrue(eq.passed)

        # Changing the teacher's soft outputs on train data changes the distilled weights.
        class InvertedTeacher:
            train_split_sha256 = teacher.train_split_sha256
            classes = teacher.classes
            task = teacher.task

            def predict_soft_targets(self, waveform, temperature: float = 1.0):
                raw = orig_predict(waveform, temperature=temperature)
                inv = {k: 1.0 - v + 1e-3 for k, v in raw.items()}
                z = sum(inv.values())
                return {k: v / z for k, v in inv.items()}

        inv_tracker = harness.TuningTracker(
            harness.TuningBudget(max_trials=3, max_cpu_seconds=30.0)
        )
        inv_student = compress.DistilledScoreTableMethod(
            teacher=InvertedTeacher(), num_tokens=8
        ).train(
            self.ds.train_splits(), seed=918_102, budget=inv_tracker, word_budget=256
        )
        self.assertNotEqual(student.to_dict()["weights"], inv_student.to_dict()["weights"])

        # Refuse a teacher trained on a different training split.
        class WrongSplitTeacher:
            train_split_sha256 = "0" * 64
            classes = teacher.classes
            task = teacher.task

            def predict_soft_targets(self, waveform, temperature: float = 1.0):
                return orig_predict(waveform, temperature=temperature)

        bad_tracker = harness.TuningTracker(
            harness.TuningBudget(max_trials=2, max_cpu_seconds=30.0)
        )
        with self.assertRaises(ValueError):
            compress.DistilledScoreTableMethod(teacher=WrongSplitTeacher(), num_tokens=8).train(
                self.ds.train_splits(), seed=918_102, budget=bad_tracker, word_budget=256
            )


class ModularStepsAndRuleExactnessTests(unittest.TestCase):
    def setUp(self):
        self.ds = harness.build_protocol_study_dataset(
            seed=918_201,
            per_kind={"train": 2, "validation": 1, "test": 1},
        )

    def test_temporal_disagreement_uses_actual_history(self):
        # The static projection is entirely zero. Only steps after the first
        # observation of a trace can activate a previous-band unit.
        schema = compress.PROTOCOL_SCHEMA
        units = tuple(
            compress.HiddenUnitSpec(i, f"previous_{i}", "temporal", (0,), prev_coarse=i)
            for i in range(4)
        )
        classes = self.ds.train.classes
        model = compress.LargeClassifierModel(
            method_name="temporal", task=schema.task, classes=classes, schema=schema,
            active_indices=(0,), units=units, unit_weights=((1.0,) * 4,) * len(classes),
            init_score=16, max_score=63, thresholds=(63,) * len(classes),
            train_split_sha256=self.ds.train.sha256,
        )
        rule = compress.CompressionRule(
            name="zero", kind="override_delta", description="zero first class",
            replaced_part="first class delta", mask=0, match=0, class_name=classes[0], delta_value=0,
        )
        config = compress.CompressionConfig(custom_task_rules=(rule,), max_extracted_exact_rules=0)
        _, (proof,), _ = compress._step_apply_rules(model, self.ds.train_splits(), config, 256)
        self.assertEqual(proof.exactness, "approximate")
        self.assertIsNone(proof.enumerated_combinations)
        self.assertIsNone(proof.enumerated_disagreements)
        self.assertEqual(proof.to_dict()["enumeration_status"], "unavailable_temporal_state")
        lengths = [len(schema.extract_feature_stream(item.waveform())) for item in self.ds.validation.items]
        expected = sum(min(n - 1, 47) for n in lengths if n)
        self.assertGreater(expected, 0)
        self.assertEqual(proof.validation_steps_checked, sum(lengths))
        self.assertEqual(proof.validation_step_disagreements, expected)
        self.assertEqual(proof.validation_disagreement_rate, expected / sum(lengths))

    def test_rule_ablation_leaves_pruning_unchanged(self):
        for budget in (176, 184, 192, 208, 256):
            kept = []
            for flag in (True, False):
                res = compress.run_compression_pipeline(
                    self.ds.train_splits(), seed=918_001, word_budget=budget,
                    config=compress.CompressionConfig(
                        apply_rules=flag, max_extracted_exact_rules=0, custom_task_rules=()
                    ),
                )
                kept.append([e.to_dict()["model_sha256"] for e in res.step_entries])
            self.assertEqual(kept[0], kept[1], msg=f"budget {budget}")

    def test_split_roles_are_enforced_at_the_training_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_second_task_fixture(Path(tmp))
            (root / "validation.txt").write_bytes((root / "test.txt").read_bytes())
            with self.assertRaises(harness.ContestFenceError):
                harness.load_second_task_train_splits(root)

    def test_standalone_rule_verifier_requires_validation_split(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_second_task_fixture(Path(tmp))
            for role in ("train", "test"):
                split = harness.read_second_task_split(root / f"{role}.txt")
                rule = compress.CompressionRule(
                    name="override", kind="override_delta", description="fixed delta",
                    replaced_part="score delta", mask=0, match=0,
                    class_name=split.classes[0], delta_value=2,
                )
                waveform = mock.Mock(side_effect=AssertionError("held-out waveform read"))
                split = replace(
                    split, items=tuple(replace(item, waveform_fn=waveform) for item in split.items)
                )
                schema = compress.schema_for_task(split.task)
                active = (0,)
                with self.assertRaises(harness.ContestFenceError):
                    compress.verify_rule_by_enumeration(
                        rule=rule, schema=schema, active_indices=active, classes=split.classes,
                        before_quantised_weights=((0,) * schema.num_tokens(active),) * len(split.classes),
                        validation_split=split,
                    )
                waveform.assert_not_called()

    def test_protocol_paths_never_build_the_test_split(self):
        original = harness._generate_study_protocol_traces

        def guarded(split_name, **kwargs):
            self.assertNotEqual(split_name, "test")
            return original(split_name, **kwargs)

        with mock.patch.object(harness, "_generate_study_protocol_traces", guarded):
            self.assertEqual(compress.main(["--check-committed"]), 0)
            with tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(compress.main(["--out", tmp]), 0)

    def test_each_arm_times_only_its_own_training(self):
        now = [0.0]
        real_budget = harness.TuningBudget
        original = compress.DirectWithRulesMethod.train

        def slow_direct(method, *args, **kwargs):
            out = original(method, *args, **kwargs)
            now[0] += 5.0
            return out

        def fake_budget(**kwargs):
            return real_budget(cpu_clock=lambda: now[0], wall_clock=lambda: now[0], **kwargs)

        with mock.patch.object(compress.DirectWithRulesMethod, "train", slow_direct), \
                mock.patch.object(harness, "TuningBudget", fake_budget):
            _log, _rules, timing, *_ = compress.build_phase1_artifacts(
                dataset=self.ds, seed=918_001, word_budget=256, max_trials=4,
                max_cpu_seconds=45.0, config_name="tiny",
                compression_config=compress.CompressionConfig(),
            )
        for clock in ("cpu", "wall"):
            self.assertEqual(timing[f"direct_with_rules_{clock}_seconds"], 5.0)
            self.assertEqual(timing[f"distilled_student_{clock}_seconds"], 0.0)
            self.assertEqual(timing[f"ceiling_{clock}_seconds"], 0.0)

    def test_isa_verification_does_not_spend_tuning_budget(self):
        now = [0.0]
        real_budget = harness.TuningBudget
        real_check = equivalence.check_equivalence

        def slow_verification(firmware):
            result = real_check(firmware)
            now[0] += 30.0
            return result

        def fake_budget(**kwargs):
            return real_budget(cpu_clock=lambda: now[0], wall_clock=lambda: now[0], **kwargs)

        with mock.patch.object(equivalence, "check_equivalence", slow_verification), \
                mock.patch.object(harness, "TuningBudget", fake_budget):
            log, _, timing, result, *_ = compress.build_phase1_artifacts(
                dataset=self.ds, seed=918001, word_budget=256, max_trials=4,
                max_cpu_seconds=45.0, config_name="tiny",
                compression_config=compress.CompressionConfig(),
            )
            for clock in ("cpu", "wall"):
                self.assertEqual(timing[f"compression_pipeline_{clock}_seconds"], 0.0)
                self.assertEqual(timing[f"compression_isa_verification_{clock}_seconds"], 60.0)
                for arm in ("direct_with_rules", "distilled_student"):
                    self.assertEqual(timing[f"{arm}_{clock}_seconds"], 0.0)
                    self.assertEqual(timing[f"{arm}_isa_verification_{clock}_seconds"], 30.0)
            self.assertTrue(all(e.isa_equivalence_passed for e in result.step_entries if e.exportable))
            self.assertTrue(log["controls"]["direct_with_same_rules"]["isa_equivalence_passed"])
            self.assertTrue(log["controls"]["distilled_from_large"]["isa_equivalence_passed"])

            # The shared StudyMethod entry point receives an external, live
            # tracker. Its caller can still enforce the same tuning cap.
            tracker = harness.TuningTracker(fake_budget(
                max_trials=4, max_cpu_seconds=45.0, max_wall_seconds=45.0
            ))
            compress.CompressedModelMethod().train(self.ds.train_splits(), 918001, tracker, 256)
            tracker.check_time()
            self.assertEqual(tracker.cpu_seconds, 0.0)
            self.assertEqual(tracker.wall_seconds, 0.0)

            real_prune = compress._step_prune_inputs

            def slow_prune(*args, **kwargs):
                now[0] += 46.0
                return real_prune(*args, **kwargs)

            tracker = harness.TuningTracker(fake_budget(max_trials=4, max_cpu_seconds=45.0))
            with mock.patch.object(compress, "_step_prune_inputs", slow_prune):
                with self.assertRaises(harness.TuningBudgetExceededError):
                    compress.CompressedModelMethod().train(
                        self.ds.train_splits(), 918001, tracker, 256
                    )

    def test_exact_integer_rule_reports_effect_on_active_float_model(self):
        seed = 918015
        splits = harness.build_protocol_train_splits(seed=seed, per_kind=harness.TINY_PER_KIND)
        result = compress.run_compression_pipeline(
            splits, seed=seed, config=compress.CompressionConfig(exact_rules_only=True)
        )
        (proof,) = result.rule_verifications
        manifest = proof.to_dict()
        self.assertEqual(proof.exactness, "exact")
        self.assertEqual(proof.enumerated_disagreements, 0)
        self.assertEqual(proof.validation_step_disagreements, 0)
        self.assertEqual(manifest["validation_representation"], "quantised_score_table")
        self.assertEqual(
            manifest["active_model_validation"],
            {
                "representation": "floating_point_hidden_model",
                "examples_checked": 20,
                "prediction_disagreements": 1,
                "prediction_disagreement_rate": 0.05,
            },
        )
        steps = {e.step_name: e for e in result.step_entries}
        # On this fixture the floating-point override changes the I2C commit time.
        def i2c_time(step):
            return next(t["median_ns"] for t in steps[step].validation_score["times"] if t["name"] == "i2c")

        self.assertNotEqual(i2c_time("prune_units"), i2c_time("apply_rules"))

    def test_rule_application_uses_the_repaired_table(self):
        seed = 918001
        splits = harness.build_protocol_train_splits(seed=seed, per_kind=harness.TINY_PER_KIND)
        config = compress.CompressionConfig(
            step_order=("prune_inputs", "prune_units", "quantise", "repair", "apply_rules"),
            max_extracted_exact_rules=0, custom_task_rules=(),
        )
        result = compress.run_compression_pipeline(splits, seed=seed, config=config)
        quantised, repaired, ruled = result.step_entries[-3:]
        self.assertTrue(repaired.improved)
        self.assertNotEqual(quantised.model_sha256, repaired.model_sha256)
        self.assertEqual(repaired.model_sha256, ruled.model_sha256)
        self.assertEqual(repaired.validation_score, ruled.validation_score)
        self.assertEqual(result.applied_rules, ())

        state = result.final_state_model
        table = state.quantised_table
        projected = state.project_quantised_table()
        c, tok = next(
            (c, tok)
            for c, row in enumerate(table) for tok, delta in enumerate(row)
            if delta != projected[c][tok]
        )
        rule = compress.CompressionRule(
            name="repaired_cell", kind="override_delta", description="constant repaired delta",
            replaced_part=f"cell {c}, {tok}", mask=len(table[0]) - 1, match=tok,
            class_name=state.classes[c], delta_value=table[c][tok],
        )
        with_rule, (proof,), rejected = compress._step_apply_rules(
            state, splits, replace(config, custom_task_rules=(rule,), exact_rules_only=True), 256,
        )
        self.assertEqual(rejected, ())
        self.assertEqual(proof.before_quantised_weights, table)
        self.assertEqual(proof.exactness, "exact")
        self.assertEqual(with_rule.quantised_table, table)
        self.assertEqual(proof.active_model_validation["prediction_disagreements"], 0)

    def test_rule_proof_requires_the_full_firmware_score_domain(self):
        classes = self.ds.train.classes
        rule = compress.CompressionRule(
            name="uart_increment", kind="override_delta", description="fixed UART update",
            replaced_part="UART delta", mask=0, match=0, class_name="uart", delta_value=7,
        )
        kwargs = {
            "rule": rule, "schema": compress.PROTOCOL_SCHEMA, "active_indices": (1,), "classes": classes,
            "before_quantised_weights": ((0, 0),) * len(classes), "validation_split": self.ds.validation,
        }
        for cap in (-1, 0, 62, 64):
            with self.subTest(max_score=cap), self.assertRaisesRegex(ValueError, "max_score"):
                compress.verify_rule_by_enumeration(**kwargs, max_score=cap)
        for initial in (-1, 64, 16.5):
            with self.subTest(init_score=initial), self.assertRaisesRegex(ValueError, "init_score"):
                compress.verify_rule_by_enumeration(**kwargs, init_score=initial)
        with self.assertRaisesRegex(ValueError, "num_classes"):
            compress.verify_rule_by_enumeration(**dict(
                kwargs, classes=(), before_quantised_weights=(), rule=replace(rule, kind="skip_step")
            ))
        proof = compress.verify_rule_by_enumeration(**kwargs)
        self.assertEqual(proof.exactness, "approximate")
        self.assertEqual(proof.enumerated_combinations, 2 * len(classes) * 64)
        self.assertEqual(proof.enumerated_disagreements, 2 * 63)
        # A pre-export table can exceed the firmware's eight-class layout.
        classes = tuple(f"class-{i}" for i in range(9))
        wide = compress.verify_rule_by_enumeration(**{
            **kwargs, "classes": classes, "before_quantised_weights": ((0, 0),) * len(classes),
            "rule": replace(rule, kind="skip_step"),
        })
        self.assertEqual((wide.exactness, wide.enumerated_combinations), ("exact", 2 * 9 * 64))

    def test_truncated_table_gets_neither_proof_nor_firmware(self):
        rule = compress.CompressionRule(
            name="odd", kind="override_delta", description="d", replaced_part="p",
            mask=1, match=1, class_name="e", delta_value=7,
        )
        kwargs = dict(
            rule=rule, schema=compress.PROTOCOL_SCHEMA, active_indices=(1,),
            classes=("a", "b", "c", "d", "e"), validation_split=self.ds.validation,
        )
        for table in (((0, 0),) * 4, ((0,),) * 5):
            with self.assertRaises(ValueError):
                compress.verify_rule_by_enumeration(before_quantised_weights=table, **kwargs)
            with self.assertRaises(ValueError):
                compress.generate_ruled_score_table_firmware(
                    num_classes=5, num_tokens=2, init_score=16, max_score=63,
                    thresholds=(32,) * 5, weights=table, word_budget=256,
                    resolved_rules=(rule.resolve(
                        compress.PROTOCOL_SCHEMA, (1,), ("a", "b", "c", "d", "e")),),
                )

    def test_rule_proof_is_incremental_over_accepted_rules(self):
        classes = ("A", "B")
        rules = [
            compress.CompressionRule(
                name=f"set_{v}", kind="override_delta", description="d", replaced_part="p",
                mask=3, match=0, class_name="A", delta_value=v,
            )
            for v in (31, -7)
        ]
        first = rules[0].resolve(compress.PROTOCOL_SCHEMA, (0,), classes)
        kwargs = dict(
            rule=rules[1], schema=compress.PROTOCOL_SCHEMA, active_indices=(0,),
            classes=classes, before_quantised_weights=((-7, 0, 0, 0), (0, 0, 0, 0)),
            validation_split=self.ds.validation,
        )
        self.assertEqual(compress.verify_rule_by_enumeration(**kwargs).exactness, "exact")
        composed = compress.verify_rule_by_enumeration(prior_rules=(first,), **kwargs)
        self.assertEqual(composed.exactness, "approximate")
        self.assertGreater(composed.enumerated_disagreements, 0)

    def test_committed_check_replays_the_stored_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(compress, "COMMITTED_STEP_LOG_PATH", Path(tmp) / "l.json"), \
                    mock.patch.object(compress, "COMMITTED_RULES_PATH", Path(tmp) / "r.json"):
                self.assertEqual(compress.main(["--disable-step", "repair", "--write-committed"]), 0)
                self.assertEqual(compress.main(["--check-committed"]), 0)

    def test_step_orders_that_discard_a_built_table_are_refused(self):
        for order in (
            ("prune_inputs", "quantise", "prune_units", "apply_rules", "repair"),
            ("quantise", "prune_inputs", "prune_units", "apply_rules", "repair"),
            ("prune_inputs", "apply_rules", "prune_units", "quantise", "repair"),
        ):
            with self.assertRaises(ValueError):
                compress.CompressionConfig(step_order=order)

    def test_ordered_remaps_preserve_reachable_columns_and_decisions(self):
        schema = compress.PROTOCOL_SCHEMA
        active = (0,)
        classes = ("A", "B")
        table = ((5, 5, 5, 5), (0, 0, 0, 0))
        rules = tuple(
            compress.CompressionRule(
                name=f"remap_{src}", kind="remap_token", description="equal columns",
                replaced_part=f"column {src}", mask=3, match=src, target_token=dst,
            )
            for src, dst in ((1, 2), (0, 1))
        )
        resolved = tuple(rule.resolve(schema, active, classes) for rule in rules)
        for rule in rules:
            proof = compress.verify_rule_by_enumeration(
                rule=rule, schema=schema, active_indices=active, classes=classes,
                before_quantised_weights=table, validation_split=self.ds.validation,
            )
            self.assertEqual(proof.enumerated_disagreements, 0)

        original = compress.RuledIntegerScoreTableModel(
            method_name="original", task=schema.task, classes=classes, schema=schema,
            active_indices=active, init_score=16, max_score=63, thresholds=(21, 63),
            weights=table,
        )
        baked = compress._bake_rules_into_table(table, resolved)
        model = replace(original, rules=rules, resolved_rules=resolved, weights=baked)
        self.assertEqual(compress._locked_cell_mask(2, 4, resolved), [[True, False, False, False]] * 2)
        for raw in range(4):
            skipped, dest = compress.apply_token_rules(raw, resolved)
            self.assertFalse(skipped)
            for c in range(2):
                delta = compress.apply_delta_override_rules(dest, c, baked[c][dest], resolved)
                for score in range(64):
                    self.assertEqual(min(63, score + delta), min(63, score + table[c][raw]))
            self.assertEqual(model.classify_token_stream([(raw, 10)]), ("A", 10))
            self.assertEqual(model.classify_token_stream([(raw, 10)]), original.classify_token_stream([(raw, 10)]))
        self.assertTrue(equivalence.check_equivalence(model.build_firmware(256)).passed)

    def test_exact_skip_still_arbitrates_thresholds(self):
        schema = compress.PROTOCOL_SCHEMA
        active = (1,)
        classes = ("A", "B")
        table = ((0, 0), (0, 0))
        rule = compress.CompressionRule(
            name="skip_all", kind="skip_step", description="skip zero updates",
            replaced_part="zero score table", mask=0, match=0,
        )
        proof = compress.verify_rule_by_enumeration(
            rule=rule, schema=schema, active_indices=active, classes=classes,
            before_quantised_weights=table, validation_split=self.ds.validation,
        )
        self.assertEqual(proof.enumerated_combinations, 256)
        self.assertEqual(proof.enumerated_disagreements, 0)
        original = compress.RuledIntegerScoreTableModel(
            method_name="original", task=schema.task, classes=classes, schema=schema,
            active_indices=active, init_score=16, max_score=63, thresholds=(16, 63),
            weights=table,
        )
        ruled = replace(original, rules=(rule,), resolved_rules=(proof.resolved_rule,))
        waveform = self.ds.validation.items[0].waveform()
        first_time = schema.extract_token_stream(waveform, active)[0][1]
        expected = ("A", first_time)
        for model in (original, ruled):
            firmware = model.build_firmware(256)
            self.assertTrue(equivalence.check_equivalence(firmware).passed)
            self.assertEqual(model.classify(waveform), expected)
            self.assertEqual(model.run_firmware_on_isa(firmware, waveform), expected)
        hidden = compress.LargeClassifierModel(
            method_name="hidden", task=schema.task, classes=classes, schema=schema,
            active_indices=active, units=(), unit_weights=((), ()), init_score=16.0,
            max_score=63.0, thresholds=(16.0, 63.0),
            train_split_sha256=self.ds.train.sha256,
        )
        self.assertEqual(hidden.classify(waveform), expected)
        self.assertEqual(
            replace(hidden, rules=(rule,), resolved_rules=(proof.resolved_rule,)).classify(waveform),
            expected,
        )

    def test_budget_failure_keeps_scored_state_but_refuses_export(self):
        splits = self.ds.train_splits()
        result = compress.run_compression_pipeline(splits, seed=918_201, word_budget=100)
        self.assertIsNone(result.exported_model)
        self.assertIsNone(result.exported_firmware)
        self.assertFalse(result.step_entries[-1].exportable)
        self.assertEqual(result.step_entries[-1].validation_score["total"], len(splits.validation.items))
        self.assertTrue(result.final_state_model.is_exportable_firmware())
        self.assertGreater(result.final_state_model.to_exported_integer_model().build_firmware(256).word_count.total_words, 100)
        tracker = harness.TuningTracker(harness.TuningBudget(max_trials=4, max_cpu_seconds=45))
        with self.assertRaises(export.WordBudgetExceededError):
            compress.CompressedModelMethod().train(splits, 918_201, tracker, word_budget=100)

    def test_rule_selection_respects_budgets_above_hardware_limit(self):
        seed = 918001
        splits = harness.build_protocol_train_splits(seed=seed, per_kind=harness.TINY_PER_KIND)
        rules = tuple(
            compress.CompressionRule(
                name=f"{cls}_{band}", kind="override_delta",
                description="fixed penalty", replaced_part="score delta",
                feature_equals=(("pulse_band", band),), class_name=cls, delta_value=-7,
            )
            for cls in splits.train.classes for band in (0, 1)
        )
        config = compress.CompressionConfig(max_extracted_exact_rules=0, custom_task_rules=rules)
        for cap in (256, 257, 307):
            with self.subTest(word_budget=cap):
                result = compress.run_compression_pipeline(
                    splits, seed=seed, word_budget=cap, config=config
                )
                words = result.exported_firmware.word_count
                self.assertLessEqual(words.total_words, cap)
                if cap < 307:
                    self.assertEqual(len(result.applied_rules), 5)
                    self.assertTrue(words.deployable)
                    self.assertEqual(words.total_words, 247)
                else:
                    self.assertEqual(result.applied_rules, rules)
                    self.assertFalse(words.deployable)
                    self.assertEqual(words.count_kind, "modelled")

    def test_each_compression_step_can_be_switched_off_independently(self):
        full_res = compress.run_compression_pipeline(
            self.ds.train_splits(),
            seed=918_201,
            word_budget=256,
            tuning_budget=harness.TuningBudget(max_trials=4, max_cpu_seconds=30.0),
            config=compress.CompressionConfig(),
        )
        self.assertEqual(
            tuple(s.step_name for s in full_res.step_entries),
            ("large_ceiling", "prune_inputs", "prune_units", "apply_rules", "quantise", "repair"),
        )

        # Verify column separation & validation-only scoring across all entries.
        for entry in full_res.step_entries:
            self.assertEqual(entry.validation_score["split"], "validation")
            self.assertIsInstance(entry.param_count, int)
            self.assertIsInstance(entry.param_bits, int)
            d = entry.to_dict()
            self.assertIn("model_parameters", d)
            self.assertIn("firmware_words", d)
            if not entry.exportable:
                self.assertIsNone(entry.measured_firmware_words)
                self.assertIsNone(d["firmware_words"]["measured_total_words"])
            else:
                self.assertIsNotNone(entry.measured_firmware_words)
                self.assertLessEqual(entry.measured_firmware_words, 256)
                self.assertEqual(d["firmware_words"]["count_kind"], "measured")

        # Pre-quantise steps are not firmware-exportable; quantise & repair are.
        by_name = {s.step_name: s for s in full_res.step_entries}
        self.assertFalse(by_name["large_ceiling"].exportable)
        self.assertFalse(by_name["prune_inputs"].exportable)
        self.assertFalse(by_name["prune_units"].exportable)
        self.assertFalse(by_name["apply_rules"].exportable)
        self.assertTrue(by_name["quantise"].exportable)
        self.assertTrue(by_name["repair"].exportable)
        self.assertLess(by_name["prune_inputs"].param_count, by_name["large_ceiling"].param_count)
        self.assertLess(by_name["prune_units"].param_count, by_name["prune_inputs"].param_count)
        self.assertEqual(by_name["apply_rules"].param_count, by_name["prune_units"].param_count)
        self.assertEqual(by_name["apply_rules"].param_bits, by_name["prune_units"].param_bits)
        self.assertGreater(by_name["apply_rules"].covered_table_cells, 0)
        self.assertEqual(by_name["quantise"].covered_table_cells, by_name["apply_rules"].covered_table_cells)
        self.assertEqual(by_name["repair"].covered_table_cells, by_name["quantise"].covered_table_cells)
        self.assertLess(by_name["quantise"].param_bits, by_name["apply_rules"].param_bits)
        table = full_res.exported_model.weights
        self.assertEqual(by_name["quantise"].param_count, sum(map(len, table)) + len(table) + 1)

        # Toggle each of the 5 steps OFF one at a time.
        for disabled in ("prune_inputs", "prune_units", "apply_rules", "quantise", "repair"):
            cfg = compress.CompressionConfig.with_step_disabled(disabled)
            res = compress.run_compression_pipeline(
                self.ds.train_splits(),
                seed=918_201,
                word_budget=256,
                tuning_budget=harness.TuningBudget(max_trials=4, max_cpu_seconds=30.0),
                config=cfg,
            )
            ran_names = tuple(s.step_name for s in res.step_entries if s.enabled)
            self.assertNotIn(disabled, ran_names)
            skipped = [s for s in res.step_entries if s.step_name == disabled]
            self.assertEqual(len(skipped), 1)
            self.assertFalse(skipped[0].enabled)
            self.assertEqual(res.large_ceiling_model, full_res.large_ceiling_model)
            self.assertEqual(res.ceiling_max_trials, full_res.ceiling_max_trials)
            self.assertEqual(res.step_entries[:skipped[0].step_index], full_res.step_entries[:skipped[0].step_index])

            if disabled == "prune_inputs":
                # All 4 input features (32 tokens) stay active, using more firmware words.
                self.assertEqual(res.final_num_active_inputs, 4)
                self.assertGreater(
                    res.step_entries[-1].measured_firmware_words,
                    full_res.step_entries[-1].measured_firmware_words,
                )
            elif disabled == "prune_units":
                # Temporal hidden units stay active, so model is not single-table firmware.
                self.assertFalse(res.step_entries[-1].exportable)
                self.assertIsNone(res.step_entries[-1].measured_firmware_words)
            elif disabled == "apply_rules":
                self.assertEqual(len(res.rule_verifications), 0)
                self.assertTrue(res.step_entries[-1].exportable)
                self.assertEqual(res.exported_firmware.word_count.deployable, True)
            elif disabled == "quantise":
                self.assertFalse(res.step_entries[-1].exportable)
                self.assertEqual(
                    res.step_entries[-1].param_bits,
                    res.step_entries[-1].param_count * 64,
                )
            elif disabled == "repair":
                self.assertEqual(res.repair_trials_used, 0)
                self.assertEqual(res.trials_used, full_res.ceiling_trials_used)
                self.assertTrue(res.step_entries[-1].exportable)
                self.assertIsNotNone(res.exported_model)

    def test_exact_rule_matches_replaced_part_on_every_input_and_state_and_approximate_logs_disagreement(self):
        res = compress.run_compression_pipeline(
            self.ds.train_splits(),
            seed=918_201,
            word_budget=256,
            tuning_budget=harness.TuningBudget(max_trials=4, max_cpu_seconds=30.0),
            config=compress.CompressionConfig(),
        )
        self.assertGreaterEqual(len(res.rule_verifications), 2)

        exact_rules = [rv for rv in res.rule_verifications if rv.exactness == "exact"]
        approx_rules = [rv for rv in res.rule_verifications if rv.exactness == "approximate"]
        self.assertGreaterEqual(len(exact_rules), 1, "expected at least one exact rule")
        self.assertGreaterEqual(len(approx_rules), 1, "expected at least one approximate domain rule")

        # Independently brute-force check every rule marked "exact" across all
        # quantised inputs (0..M-1) and states (class 0..K-1, score 0..63).
        for rv in exact_rules:
            self.assertEqual(rv.enumerated_disagreements, 0)
            self.assertGreater(rv.enumerated_combinations, 0)
            self.assertEqual(rv.validation_disagreement_rate, 0.0)
            self.assertTrue(rv.rule.replaced_part)
            before_table = rv.before_quantised_weights
            num_classes = len(before_table)
            num_tokens = len(before_table[0])
            for tok in range(num_tokens):
                skipped, eff_tok = compress.apply_token_rules(
                    tok, (rv.resolved_rule,)
                )
                for c in range(num_classes):
                    for score in range(64):
                        expected = max(0, min(63, score + before_table[c][tok]))
                        if skipped:
                            actual = score
                        else:
                            delta = compress.apply_delta_override_rules(
                                eff_tok, c, before_table[c][eff_tok], (rv.resolved_rule,)
                            )
                            actual = max(0, min(63, score + delta))
                        self.assertEqual(
                            actual,
                            expected,
                            msg=f"rule {rv.rule.name} claimed exact but differed at tok={tok}, c={c}, score={score}",
                        )

        # Approximate rules must report >0 enumerated disagreements and a numeric validation rate.
        for rv in approx_rules:
            self.assertGreater(rv.enumerated_disagreements, 0)
            self.assertIsNotNone(rv.validation_disagreement_rate)
            self.assertGreaterEqual(rv.validation_disagreement_rate, 0.0)
            self.assertLessEqual(rv.validation_disagreement_rate, 1.0)
            self.assertTrue(rv.rule.replaced_part)

        # Verify deployed compressed firmware passes exhaustive isa.py equivalence
        # and full-stream execution on isa.py::Machine.
        self.assertIsNotNone(res.exported_model)
        self.assertIsNotNone(res.exported_firmware)
        eq = equivalence.check_equivalence(res.exported_firmware)
        self.assertTrue(eq.passed)
        for item in self.ds.validation.items[:6]:
            wf = item.waveform()
            self.assertEqual(
                res.exported_model.run_firmware_on_isa(res.exported_firmware, wf),
                res.exported_model.classify(wf),
            )

        # Negative control: mutating an exact rule by +1 delta must flip it to "approximate".
        sample_exact = exact_rules[0]
        base_weights = [list(row) for row in sample_exact.before_quantised_weights]
        perturbed_rule = compress.CompressionRule(
            name="deliberately_off_by_one",
            kind="override_delta",
            description="Perturbed delta to verify enumerator rejects non-exact rule",
            replaced_part="score_delta_subtable[class=0, tok==0]",
            source="test",
            mask=len(base_weights[0]) - 1,
            match=0,
            class_name=self.ds.train.classes[0],
            delta_value=max(-31, min(30, base_weights[0][0] + 1)),
        )
        check_perturbed = compress.verify_rule_by_enumeration(
            rule=perturbed_rule,
            schema=res.schema,
            active_indices=res.active_indices,
            classes=self.ds.train.classes,
            before_quantised_weights=tuple(tuple(r) for r in base_weights),
            validation_split=self.ds.validation,
        )
        self.assertEqual(check_perturbed.exactness, "approximate")
        self.assertGreater(check_perturbed.enumerated_disagreements, 0)

    def test_rule_citing_a_pruned_feature_is_dropped_not_given_a_substitute_condition(self):
        schema = compress.PROTOCOL_SCHEMA
        classes = self.ds.train.classes
        rules = compress.default_rules_for_task(harness.PROTOCOLS_TASK, classes)
        i2c = next(r for r in rules if r.name == "i2c_sub350ns_pulse_penalty")

        kept = i2c.resolve(schema, (0, 1, 2, 3), classes)
        self.assertEqual((kept.mask, kept.match), (24, 0))  # exactly pulse_band==0
        for active in ((1, 2), (1,)):  # pulse_band (feature 0) pruned away
            self.assertIsNone(i2c.resolve(schema, active, classes))
            self.assertIn("pulse_band", i2c.drop_reason(schema, active, classes))

        # A raw token condition must not be truncated into a different token.
        raw = compress.CompressionRule(
            name="raw_tok_17",
            kind="skip_step",
            description="skip token 17",
            replaced_part="score_update_column[tok==17]",
            mask=31,
            match=17,
        )
        self.assertIsNone(raw.resolve(schema, (0, 1, 2), classes))

        # The direct control must keep every supplied rule, even on explicit layouts.
        tracker = harness.TuningTracker(harness.TuningBudget(max_trials=2, max_cpu_seconds=30.0))
        shared = (i2c, replace(i2c, name="two_wires", feature_equals=(("multi_wire", 1),)))
        for layout, missing in (((0,), "multi_wire"), ((1,), "pulse_band")):
            # Put the compatible rule first to also exercise partial resolution.
            ordered = sorted(shared, key=lambda r: r.feature_equals[0][0] == missing)
            incompatible = ordered[-1]
            with self.subTest(layout=layout), self.assertRaisesRegex(ValueError, incompatible.name):
                compress.DirectWithRulesMethod(rules=ordered, active_indices=layout).train(
                    self.ds.train_splits(), seed=918_302, budget=tracker, word_budget=256
                )
        self.assertEqual(tracker.trials_used, 0)

        # Rules are bound to a token layout, so pruning inputs after them is refused.
        with self.assertRaises(ValueError):
            compress.CompressionConfig(
                step_order=("apply_rules", "prune_inputs", "prune_units", "quantise", "repair")
            )

    def test_all_three_rule_kinds_execute_on_isa_and_fail_mutant_controls(self):
        schema = compress.PROTOCOL_SCHEMA
        active_indices = (0, 1)  # 4 * 2 = 8 tokens
        classes = self.ds.train.classes
        # Construct an 8-token table where tok 0 is all zeros (exact skip_step),
        # tok 7 equals tok 6 across all classes (exact remap_token), and
        # class 'uart' has delta -5 on tok 2..3 (exact override_delta).
        base_table = [
            [0, 3, -5, -5, 4, 2, 6, 6],
            [0, -2, 4, 1, -3, 5, -1, -1],
            [0, 5, -2, 3, 1, -4, 2, 2],
            [0, -4, 6, -1, 2, 3, -3, -3],
            [0, 1, -3, 4, -5, 2, 4, 4],
        ]
        table_tup = tuple(tuple(r) for r in base_table)
        rules = (
            compress.CompressionRule(
                name="skip_tok0",
                kind="skip_step",
                description="Skip zero-delta token 0",
                replaced_part="score_update_column[tok==0]",
                source="extracted",
                mask=7,
                match=0,
            ),
            compress.CompressionRule(
                name="remap_tok7_to_6",
                kind="remap_token",
                description="Remap token 7 to identical token 6",
                replaced_part="score_update_column[tok==7 -> tok==6]",
                source="extracted",
                mask=7,
                match=7,
                target_token=6,
            ),
            compress.CompressionRule(
                name="const_uart_band1",
                kind="override_delta",
                description="Constant -5 delta for uart at pulse_band==1",
                replaced_part="score_delta_subtable[class=uart, pulse_band==1]",
                source="extracted",
                feature_equals=(("pulse_band", 1),),
                class_name="uart",
                delta_value=-5,
            ),
        )
        resolved = tuple(
            r for r in (rule.resolve(schema, active_indices, classes) for rule in rules) if r is not None
        )
        for rule in rules:
            rv = compress.verify_rule_by_enumeration(
                rule=rule,
                schema=schema,
                active_indices=active_indices,
                classes=classes,
                before_quantised_weights=table_tup,
                validation_split=self.ds.validation,
            )
            self.assertEqual(rv.exactness, "exact", msg=rule.name)
            self.assertEqual(rv.enumerated_disagreements, 0)

        model = compress.RuledIntegerScoreTableModel(
            method_name="test-all-rule-kinds",
            task="protocols",
            classes=classes,
            schema=schema,
            active_indices=active_indices,
            init_score=16,
            max_score=63,
            thresholds=(28, 28, 28, 28, 28),
            weights=table_tup,
            rules=rules,
            resolved_rules=resolved,
        )
        fw = model.build_firmware(word_budget=256)
        self.assertTrue(fw.word_count.deployable)
        eq = equivalence.check_equivalence(fw)
        self.assertTrue(eq.passed)

        for item in self.ds.validation.items[:4]:
            wf = item.waveform()
            self.assertEqual(model.run_firmware_on_isa(fw, wf), model.classify(wf))

        # Negative controls: corrupt each of the 3 rule kinds in `.asm` and confirm
        # exhaustive `isa.py::Machine` equivalence catches each defect.
        mut_skip = fw.asm_source.replace("LDI   R3, 1\n        JMP   rules_done", "LDI   R3, 0\n        JMP   rules_done", 1)
        self.assertNotEqual(mut_skip, fw.asm_source)
        with self.assertRaises(equivalence.EquivalenceFailure):
            equivalence.check_equivalence(
                export.build_firmware(mut_skip, fw.table_bytes, word_budget=256, substeps=fw.substeps)
            )

        mut_remap = fw.asm_source.replace("LDI   R0, 6", "LDI   R0, 5", 1)
        self.assertNotEqual(mut_remap, fw.asm_source)
        with self.assertRaises(equivalence.EquivalenceFailure):
            equivalence.check_equivalence(
                export.build_firmware(mut_remap, fw.table_bytes, word_budget=256, substeps=fw.substeps)
            )

        mut_ov = fw.asm_source.replace(f"LDI   R1, {(-5) & 0xFF}", f"LDI   R1, {(-4) & 0xFF}", 1)
        self.assertNotEqual(mut_ov, fw.asm_source)
        with self.assertRaises(equivalence.EquivalenceFailure):
            equivalence.check_equivalence(
                export.build_firmware(mut_ov, fw.table_bytes, word_budget=256, substeps=fw.substeps)
            )


class SharedRulesDirectControlAndSecondTaskTests(unittest.TestCase):
    def test_later_edges_preserve_the_first_commit_on_host_and_isa(self):
        seed = 918001
        splits = harness.build_protocol_train_splits(seed=seed, per_kind=harness.TINY_PER_KIND)
        rule = compress.CompressionRule(
            name="uart_pulse", kind="override_delta", description="commit on first pulse",
            replaced_part="UART delta", feature_equals=(("pulse_band", 0),),
            class_name="uart", delta_value=31,
        )
        direct = compress.DirectWithRulesMethod(rules=(rule,), active_indices=(0,)).train(
            splits, seed, harness.TuningTracker(harness.TuningBudget(2, 45)), word_budget=256
        )
        # A known score table exercises the tokenizer shared by distilled and plain integer arms.
        integer = harness.IntegerScoreTableModel(
            method_name="first-edge", task=splits.task, classes=("uart",), num_tokens=4,
            init_score=16, max_score=63, thresholds=(40,), weights=((31, 0, 0, 0),),
        )
        for model in (direct, integer):
            fw = model.build_firmware(256)
            for continuation in ((), ((5100, 0),), ((5100, 0), (5200, 1))):
                waveform = traces.Waveform((traces.Wire(0, ((100, 1), *continuation)),), duration_ns=10000)
                with self.subTest(arm=model.method_name, continuation=continuation):
                    self.assertEqual(model.classify(waveform), ("uart", 100))
                    self.assertEqual(model.run_firmware_on_isa(fw, waveform), ("uart", 100))
                    limited = direct.schema.extract_feature_stream(waveform, max_observations=1)
                    self.assertEqual(limited, [((0, 0, 0, 0), 100)])

    def test_raw_rule_uses_the_same_feature_bits_in_both_arms(self):
        seed = 918_001
        splits = harness.build_protocol_study_dataset(seed=seed, per_kind=harness.TINY_PER_KIND).train_splits()
        rule = compress.CompressionRule(
            name="uart_jump", kind="override_delta", description="penalise UART",
            replaced_part="UART delta", mask=1, match=1, class_name="uart", delta_value=-15,
        )
        config = compress.CompressionConfig(max_extracted_exact_rules=0, custom_task_rules=(rule,))
        result = compress.run_compression_pipeline(splits, seed=seed, config=config)
        compressed = result.exported_model
        tracker = harness.TuningTracker(harness.TuningBudget(max_trials=2, max_cpu_seconds=30.0))
        direct = compress.DirectWithRulesMethod(rules=result.applied_rules).train(
            splits, seed, tracker, word_budget=256
        )
        self.assertEqual(compressed.active_indices, (0, 1, 2))
        self.assertEqual(direct.active_indices, compressed.active_indices)
        for features in ((0, 0, 1, 0), (0, 0, 0, 1)):
            for model in (compressed, direct):
                tok = model.schema.encode_token(features, model.active_indices)
                delta = compress.apply_delta_override_rules(tok, model.classes.index("uart"), 0, model.resolved_rules)
                self.assertEqual(delta, -15 if features[2] else 0)
        self.assertIsNone(result.applied_rules[0].resolve(direct.schema, (0, 1, 2, 3), direct.classes))
        with self.assertRaises(ValueError):
            compress.DirectWithRulesMethod(rules=result.applied_rules, active_indices=(0, 1, 2, 3)).train(
                splits, seed, tracker, word_budget=256
            )

        # Even a feature-named predicate can carry a layout-dependent destination.
        remap = replace(
            rule, kind="remap_token", feature_equals=(("asym_jump", 1),), target_token=2
        ).bind_layout(compressed.active_indices)
        self.assertIsNone(remap.resolve(direct.schema, (0, 1, 2, 3), direct.classes))
        self.assertEqual(remap.resolve(direct.schema, direct.active_indices, direct.classes).target_token, 2)
        self.assertIsNone(replace(remap, target_token=16).resolve(direct.schema, direct.active_indices, direct.classes))

    def test_direct_model_accepts_same_rules_with_rule_code_counted_in_word_budget(self):
        ds = harness.build_protocol_study_dataset(
            seed=918_301,
            per_kind={"train": 2, "validation": 1, "test": 1},
        )
        comp = compress.run_compression_pipeline(
            ds.train_splits(),
            seed=918_301,
            word_budget=256,
            tuning_budget=harness.TuningBudget(max_trials=3, max_cpu_seconds=30.0),
        )
        shared_rules = comp.applied_rules
        self.assertGreater(len(shared_rules), 0)

        # Compare firmware code words at fixed active_indices with and without the shared rules.
        t_plain = harness.TuningTracker(harness.TuningBudget(max_trials=3, max_cpu_seconds=30.0))
        plain_model = compress.DirectWithRulesMethod(
            rules=(),
            active_indices=comp.active_indices,
        ).train(ds.train_splits(), seed=918_301, budget=t_plain, word_budget=256)
        fw_plain = plain_model.build_firmware(word_budget=256)

        t_ruled = harness.TuningTracker(harness.TuningBudget(max_trials=3, max_cpu_seconds=30.0))
        ruled_model = compress.DirectWithRulesMethod(
            rules=shared_rules,
            active_indices=comp.active_indices,
        ).train(ds.train_splits(), seed=918_301, budget=t_ruled, word_budget=256)
        fw_ruled = ruled_model.build_firmware(word_budget=256)

        self.assertGreater(ruled_model.rule_code_words, 0)
        self.assertEqual(
            fw_ruled.word_count.code_words,
            fw_plain.word_count.code_words + ruled_model.rule_code_words,
        )
        self.assertTrue(equivalence.check_equivalence(fw_ruled).passed)

        # One word short of the 16-token ruled firmware, DirectWithRulesMethod
        # must shrink its table so code_words + table_words <= tight_budget,
        # while still running every shared rule.
        tight_budget = fw_ruled.word_count.total_words - 1

        t_auto = harness.TuningTracker(harness.TuningBudget(max_trials=3, max_cpu_seconds=30.0))
        auto_ruled = compress.DirectWithRulesMethod(rules=shared_rules).train(
            ds.train_splits(), seed=918_301, budget=t_auto, word_budget=tight_budget
        )
        fw_auto = auto_ruled.build_firmware(word_budget=tight_budget)
        self.assertLessEqual(fw_auto.word_count.total_words, tight_budget)
        self.assertLess(auto_ruled.num_tokens, plain_model.num_tokens)
        self.assertGreater(auto_ruled.rule_code_words, 0)
        self.assertEqual(auto_ruled.rules, shared_rules)
        self.assertTrue(equivalence.check_equivalence(fw_auto).passed)

        # A budget below every layout that can express all shared rules fails
        # rather than shrinking further by dropping or rewriting a rule.
        t_small = harness.TuningTracker(harness.TuningBudget(max_trials=2, max_cpu_seconds=30.0))
        with self.assertRaises(export.WordBudgetExceededError):
            compress.DirectWithRulesMethod(rules=shared_rules).train(
                ds.train_splits(),
                seed=918_301,
                budget=t_small,
                word_budget=fw_plain.word_count.total_words + 2,
            )

        # Budget too small even for minimum table + rule code must fail WordBudgetExceededError.
        impossible_budget = fw_plain.word_count.code_words + ruled_model.rule_code_words - 1
        t_imp = harness.TuningTracker(harness.TuningBudget(max_trials=2, max_cpu_seconds=30.0))
        with self.assertRaises(export.WordBudgetExceededError):
            compress.DirectWithRulesMethod(rules=shared_rules).train(
                ds.train_splits(), seed=918_301, budget=t_imp, word_budget=impossible_budget
            )

    def test_second_task_cli_needs_only_train_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            split_dir = _write_second_task_fixture(Path(tmp) / "har_splits")
            (split_dir / "test.txt").unlink()
            out = Path(tmp) / "out"
            self.assertEqual(compress.main(["--second-task-dir", str(split_dir), "--out", str(out)]), 0)
            log = json.loads((out / "step_log.json").read_text())
            self.assertEqual(set(log["settings"]["splits"]), {"train", "validation"})
            self.assertEqual(log["settings"]["task"], "synthetic-har")

    def test_second_task_pipeline_runs_with_task_supplied_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            split_dir = _write_second_task_fixture(Path(tmp) / "har_splits")
            ds = harness.load_second_task_dataset(split_dir)

            comp = compress.run_compression_pipeline(
                ds.train_splits(),
                seed=918_302,
                word_budget=256,
                tuning_budget=harness.TuningBudget(max_trials=3, max_cpu_seconds=30.0),
            )
            self.assertEqual(comp.task, "synthetic-har")
            self.assertGreater(len(comp.rule_verifications), 0)
            self.assertTrue(comp.step_entries[-1].exportable)
            self.assertLessEqual(comp.step_entries[-1].measured_firmware_words, 256)
            self.assertTrue(equivalence.check_equivalence(comp.exported_firmware).passed)

            # Both CompressedModelMethod, DirectWithRulesMethod, and DistilledScoreTableMethod
            # work end-to-end through #917's harness.run_study on the second task.
            for method in (
                compress.CompressedModelMethod(),
                compress.DirectWithRulesMethod(rules=comp.applied_rules),
                compress.DistilledScoreTableMethod(),
            ):
                outcome = harness.run_study(
                    dataset=ds,
                    method=method,
                    seed=918_302,
                    word_budget=256,
                    tuning_budget=harness.TuningBudget(max_trials=4, max_cpu_seconds=30.0),
                )
                self.assertTrue(outcome.word_count.deployable, msg=method.name)
                self.assertTrue(outcome.equivalence.passed, msg=method.name)


class ReproducibilityAndCommittedArtifactsTests(unittest.TestCase):
    def test_manifest_replay_uses_the_independent_dataset_seed(self):
        seed, dataset_seed = 918001, 918002
        splits = harness.build_protocol_train_splits(seed=dataset_seed, per_kind=harness.TINY_PER_KIND)
        args = {
            "dataset": splits, "seed": seed, "word_budget": 256, "max_trials": 2,
            "max_cpu_seconds": 45.0, "config_name": "tiny", "compression_config": compress.CompressionConfig(),
        }
        with self.assertRaisesRegex(ValueError, "master seed"):
            compress.build_phase1_artifacts(**args, dataset_seed=seed)
        log, rules, *_ = compress.build_phase1_artifacts(**args)
        self.assertNotEqual(splits.train.seed, dataset_seed)
        self.assertEqual(log["settings"]["dataset_seed"], dataset_seed)
        self.assertEqual(log["settings"]["seed"], seed)
        for role in ("train", "validation"):
            self.assertEqual(log["settings"]["splits"][role]["sha256"], getattr(splits, role).sha256)
        with tempfile.TemporaryDirectory() as tmp:
            log_path, rules_path = Path(tmp) / "log.json", Path(tmp) / "rules.json"
            with mock.patch.object(compress, "COMMITTED_STEP_LOG_PATH", log_path), \
                    mock.patch.object(compress, "COMMITTED_RULES_PATH", rules_path):
                rules_path.write_text(json.dumps(rules))
                log_path.write_text(json.dumps(log))
                compress.check_committed_manifests()
                for doc, path in ((log, log_path), (rules, rules_path)):
                    doc["settings"]["dataset_seed"] = seed
                    path.write_text(json.dumps(doc))
                with self.assertRaisesRegex(AssertionError, "dataset_seed.*train split"):
                    compress.check_committed_manifests()

    def test_cli_reproduces_step_log_and_rules_byte_identically_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            out1 = Path(tmp) / "run1"
            out2 = Path(tmp) / "run2"

            rc1 = compress.main(["--config", "tiny", "--seed", "918001", "--out", str(out1)])
            self.assertEqual(rc1, 0)

            proc = subprocess.run(
                [
                    sys.executable,
                    str(VERIFICATION_DIR / "classifier_study" / "compress.py"),
                    "--config",
                    "tiny",
                    "--seed",
                    "918001",
                    "--out",
                    str(out2),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

            deterministic_files = (
                "step_log.json",
                "rules.json",
                "compressed_model.json",
                "distilled_model.json",
                "direct_with_rules_model.json",
                "compressed_program.asm",
            )
            for fname in deterministic_files:
                b1 = (out1 / fname).read_bytes()
                b2 = (out2 / fname).read_bytes()
                self.assertEqual(b1, b2, msg=f"{fname} differed across runs")

            step_log = json.loads((out1 / "step_log.json").read_text(encoding="utf-8"))
            # The ceiling reports its own search, not the pipeline total.
            ceiling = step_log["ceiling"]
            by_arm = step_log["settings"]["tuning_trials_by_arm"]
            pipeline = step_log["pipeline_tuning_trials"]
            steps = {e["step_name"]: e for e in step_log["steps"]}
            self.assertEqual(ceiling["tuning_trials_used"], 2)
            self.assertEqual(ceiling["tuning_max_trials"], 2)
            self.assertEqual(by_arm["ceiling"], 2)
            self.assertEqual(by_arm["repair"], 2)
            self.assertEqual(pipeline, {"used": 4, "max": 4})
            self.assertEqual(steps["large_ceiling"]["tuning_trials_used"], 2)
            self.assertEqual(steps["repair"]["tuning_trials_used"], 2)
            self.assertIs(steps["repair"]["improved"], False)
            self.assertIsNone(steps["quantise"]["improved"])
            rules_doc = json.loads((out1 / "rules.json").read_text(encoding="utf-8"))
            self.assertTrue(step_log["commit"])
            self.assertEqual(step_log["settings"]["seed"], 918001)
            self.assertNotIn("weights", step_log)
            self.assertNotIn('"cpu_seconds"', json.dumps(step_log))
            self.assertTrue(rules_doc["commit"])
            self.assertEqual(rules_doc["settings"]["seed"], 918001)
            self.assertGreater(len(rules_doc["rules"]), 0)

            # Committed plain-data step log and rule manifest exist, carry no bulk
            # weights/traces (DR 0022), and match `--check-committed`.
            committed_log = VERIFICATION_DIR / "classifier_study" / "phase1_step_log.json"
            committed_rules = VERIFICATION_DIR / "classifier_study" / "phase1_rules.json"
            self.assertTrue(committed_log.is_file())
            self.assertTrue(committed_rules.is_file())
            self.assertLess(committed_log.stat().st_size, 65_536)
            self.assertLess(committed_rules.stat().st_size, 65_536)

            rc_check = compress.main(["--check-committed"])
            self.assertEqual(rc_check, 0)


if __name__ == "__main__":
    unittest.main()
