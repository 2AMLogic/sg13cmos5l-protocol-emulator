#!/usr/bin/env python3
"""Self-test for the classifier study harness (issue #917, epic #909).

Standard library only so it runs inside `npm run lint`.  Covers:
- the uniform method interface (`train` -> `export_integer_model`),
- measured word counts via `firmware/tools/asm.py` plus packed byte tables
  (two 8-bit entries per 16-bit word, rounded up), odd table-byte counts,
  exact 256- vs 257-word boundaries, and modelled counts above 256 words,
- scoring through `#864`'s `verification/classifier/score.py` and refusal of
  the contest's held-out sets and seeds (`#869`),
- trial and CPU-time tuning budgets (refusing exceeded budgets without
  silently shortening runs),
- exhaustive `isa.py::Machine` update-step equivalence across every quantised
  input and state, plus negative controls on deliberately mutated firmware
  and refusal when the state space exceeds the enumeration cap,
- edge-free traces, CLI reproducibility across two runs with one seed
  (models, answers, scores and word counts byte-identical; timing kept apart),
- compatibility of the task/split interface with `#920`'s second-task split
  format (`second-task-split 1`).
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

VERIFICATION_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIFICATION_DIR.parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

from classifier import generate as contest_generate  # noqa: E402
from classifier import score as contest_score  # noqa: E402
from classifier import traces as contest_traces  # noqa: E402
from reference_models import isa  # noqa: E402

from classifier_study import equivalence, export, harness  # noqa: E402


def _write_second_task_fixture(root: Path) -> Path:
    """Write tiny `second-task-split 1` files matching #920's FORMAT.md."""
    root.mkdir(parents=True, exist_ok=True)
    classes = ("WALKING", "SITTING", "LAYING")
    channels = ("acc_x", "acc_y", "acc_z")
    patterns = {
        0: (14, 2, 8),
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
                        jitter = (step + rep) % 2
                        vals.extend(min(15, max(0, b + jitter - (cls_id == 2))) for b in base)
                    sample_text = " ".join(str(v) for v in vals)
                    rows.append((seq_id, f"{seq_id} {group} {cls_id} {n_steps} {sample_text}"))
        for _, row in sorted(rows, key=lambda item: item[0]):
            lines.append(row)
        (root / f"{split_name}.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    return root


class WordCountAndExportTests(unittest.TestCase):
    def test_pack_table_words_and_odd_table_bytes_readback_on_isa(self):
        self.assertEqual(export.pack_table_words(b""), ())
        self.assertEqual(export.pack_table_words(bytes([0xAB])), (0xAB00,))
        self.assertEqual(export.pack_table_words(bytes([0x12, 0x34])), (0x1234,))
        odd = bytes([0x11, 0x22, 0x33, 0x44, 0x55])
        packed = export.pack_table_words(odd)
        self.assertEqual(len(packed), 3)
        self.assertEqual(packed, (0x1122, 0x3344, 0x5500))

        # Verify DR 0012 firmware reads back all 5 bytes (both high and low,
        # including the odd trailing byte at index 4) from program memory.
        asm_src = "\n".join([
            "        IN    R0, UI_IN",
            "        MOV   R1, R0",
            "        SHF   R1, RIGHT",
            "        LDI   R2, 14",
            "        ADD   R1, R2",
            "        WCTL  PM_ADDR, R1",
            "        LDI   R2, 1",
            "        AND   R0, R2",
            "        RCTL  R1, PM_DATA_HI",
            "        RCTL  R2, PM_DATA_LO",
            "        BZ    keep_hi",
            "        MOV   R1, R2",
            "keep_hi:",
            "        OUT   UO_OUT, R1",
            "        HALT",
        ])
        # Adjust table base to code_words (14 instructions above).
        fw = export.build_firmware(asm_src, odd, word_budget=256)
        self.assertEqual(fw.word_count.code_words, 14)
        self.assertEqual(fw.word_count.table_bytes, 5)
        self.assertEqual(fw.word_count.table_words, 3)
        self.assertEqual(fw.word_count.total_words, 17)
        self.assertTrue(fw.word_count.deployable)
        self.assertEqual(fw.word_count.count_kind, "measured")

        for idx, expected_byte in enumerate(odd):
            _, machine = isa.run(
                fw.image,
                inputs=lambda _edge, b=idx: (b, 0),
                max_edges=64,
            )
            self.assertEqual(machine.row.uo_out, expected_byte)

    def test_modelled_line_counter_matches_assembler_for_fitting_programs(self):
        asm_src = """
        ; Leading comment and blank line

start:  also_start:
        LDI   R0, 0x10   ; load constant
.cyclesec body
        LDI   R1, 1
loop_head:
        SUB   R0, R1
        BNZ   loop_head
.endcyclesec
label_only:
        OUT   UO_OUT, R0
        HALT
"""
        for table_len in (0, 1, 2, 7, 16):
            table = bytes((i * 17) & 0xFF for i in range(table_len))
            measured = export.build_firmware(asm_src, table, word_budget=256)
            modelled_code = export.count_instruction_lines(asm_src)
            self.assertEqual(modelled_code, measured.word_count.code_words)
            self.assertEqual(
                modelled_code + len(export.pack_table_words(table)),
                measured.word_count.total_words,
            )

    def test_exact_256_and_257_word_boundaries_and_ablation_budgets(self):
        # 1) Pure code + odd-byte table landing on 256 vs 257 words.
        code_200 = "\n".join(["        NOP"] * 199 + ["        HALT"])
        table_111_bytes = bytes(range(111))  # 56 words -> 200 + 56 = 256 words
        table_113_bytes = bytes(range(113))  # 57 words -> 200 + 57 = 257 words

        fw_256 = export.build_firmware(code_200, table_111_bytes, word_budget=256)
        self.assertEqual(fw_256.word_count.total_words, 256)
        self.assertTrue(fw_256.word_count.deployable)
        self.assertEqual(fw_256.word_count.count_kind, "measured")
        self.assertEqual(len(fw_256.image), 256)

        with self.assertRaises(export.WordBudgetExceededError):
            export.build_firmware(code_200, table_113_bytes, word_budget=256)

        # Pure 257-instruction program is also refused under deployable budget 256.
        code_257 = "\n".join(["        NOP"] * 256 + ["        HALT"])
        with self.assertRaises(export.WordBudgetExceededError):
            export.build_firmware(code_257, b"", word_budget=256)

        # Over-budget deployable model at 128 words is refused too.
        with self.assertRaises(export.WordBudgetExceededError):
            export.build_firmware(code_200, b"", word_budget=128)

        # 2) Under ablation budgets above 256 (512 and 1024), >256 programs are
        # counted and marked "modelled" rather than deployable.
        fw_257_ablation = export.build_firmware(code_200, table_113_bytes, word_budget=512)
        self.assertEqual(fw_257_ablation.word_count.total_words, 257)
        self.assertFalse(fw_257_ablation.word_count.deployable)
        self.assertEqual(fw_257_ablation.word_count.count_kind, "modelled")
        self.assertIsNone(fw_257_ablation.image)

        code_400 = "\n".join(["        NOP"] * 399 + ["        HALT"])
        fw_512 = export.build_firmware(code_400, bytes(224), word_budget=512)
        self.assertEqual(fw_512.word_count.total_words, 512)
        self.assertEqual(fw_512.word_count.count_kind, "modelled")

        with self.assertRaises(export.WordBudgetExceededError):
            export.build_firmware(code_400, bytes(225), word_budget=512)

        code_900 = "\n".join(["        NOP"] * 899 + ["        HALT"])
        fw_1024 = export.build_firmware(code_900, bytes(248), word_budget=1024)
        self.assertEqual(fw_1024.word_count.total_words, 1024)
        self.assertEqual(fw_1024.word_count.count_kind, "modelled")


class ContestFenceAndBudgetTests(unittest.TestCase):
    def test_refuses_contest_seeds_and_held_out_sets(self):
        for forbidden_seed in contest_generate.SEEDS.values():
            with self.assertRaises(harness.ContestFenceError):
                harness.build_protocol_study_dataset(
                    seed=forbidden_seed,
                    per_kind={"train": 2, "validation": 1, "test": 1},
                )

        # Refuse a split bearing the contest held-out test set's pinned digest.
        pinned_test_sha = contest_generate.pinned()["sets"]["test"]["sha256"]
        pinned_switch_sha = contest_generate.pinned()["sets"]["switch"]["sha256"]
        safe_ds = harness.build_protocol_study_dataset(
            seed=917_100,
            per_kind={"train": 1, "validation": 1, "test": 1},
        )
        tampered_hash = harness.TaskSplit(
            task="protocols",
            split_name="test",
            seed=917_100,
            items=safe_ds.test.items,
            classes=safe_ds.test.classes,
            sha256=pinned_test_sha,
        )
        with self.assertRaises(harness.ContestFenceError):
            harness.assert_not_contest_split(tampered_hash)

        tampered_switch = harness.TaskSplit(
            task="protocols",
            split_name="switch",
            seed=917_100,
            items=safe_ds.test.items,
            classes=safe_ds.test.classes,
            sha256=pinned_switch_sha,
        )
        with self.assertRaises(harness.ContestFenceError):
            harness.assert_not_contest_split(tampered_switch)

        # Refuse actual contest test-set traces (even a small slice or file).
        rng_trace = contest_traces.make_trace(
            "test-uart-gen-00000",
            "uart",
            [(1, [(1000, 0), (2000, 1)])],
            5000,
            bit_time_ns=1000.0,
            source="generator",
        )
        with self.assertRaises(harness.ContestFenceError):
            harness.TaskSplit.from_protocol_traces("test", seed=917_200, trace_list=[rng_trace])

        with tempfile.TemporaryDirectory() as tmp:
            contest_file = Path(tmp) / "contest_slice.jsonl"
            contest_traces.write_traces([rng_trace], contest_file)
            with self.assertRaises(harness.ContestFenceError):
                harness.load_protocol_split_file(contest_file, split_name="test", seed=917_200)

    def test_refuses_over_budget_deployable_model_in_harness(self):
        ds = harness.build_protocol_study_dataset(
            seed=917_101,
            per_kind={"train": 2, "validation": 1, "test": 1},
        )

        class BloatedMethod(harness.StudyMethod):
            name = "bloated"

            def train(self, splits, seed, budget, word_budget):
                with budget.trial():
                    pass
                return _BloatedModel()

        class _BloatedModel(harness.ExportedIntegerModel):
            method_name = "bloated"

            def export_integer_model(self):
                return self

            def to_dict(self):
                return {"method": "bloated"}

            def classify(self, waveform):
                return (None, None)

            def build_firmware(self, word_budget):
                asm_src = "\n".join(["        NOP"] * 200 + ["        HALT"])
                return export.build_firmware(asm_src, bytes(114), word_budget=word_budget)

        with self.assertRaises(export.WordBudgetExceededError):
            harness.run_study(
                dataset=ds,
                method=BloatedMethod(),
                seed=917_101,
                word_budget=256,
                tuning_budget=harness.TuningBudget(max_trials=2, max_cpu_seconds=10.0),
            )

    def test_refuses_exceeded_trial_and_cpu_tuning_budgets(self):
        ds = harness.build_protocol_study_dataset(
            seed=917_102,
            per_kind={"train": 2, "validation": 1, "test": 1},
        )

        test_self = self

        class GreedyTrialsMethod(harness.StudyMethod):
            name = "greedy-trials"

            def train(self, splits, seed, budget, word_budget):
                # Also verify test split is structurally absent during training.
                test_self.assertFalse(hasattr(splits, "test"))
                for _ in range(budget.max_trials + 1):
                    with budget.trial():
                        pass
                raise AssertionError("unreachable")

        with self.assertRaises(harness.TuningBudgetExceededError):
            harness.run_study(
                dataset=ds,
                method=GreedyTrialsMethod(),
                seed=917_102,
                word_budget=256,
                tuning_budget=harness.TuningBudget(max_trials=3, max_cpu_seconds=10.0),
            )

        # Deterministic simulated CPU clock exceeding max_cpu_seconds fails the run.
        fake_cpu = [0.0]

        def clock_fn() -> float:
            return fake_cpu[0]

        class SlowCpuMethod(harness.StudyMethod):
            name = "slow-cpu"

            def train(self, splits, seed, budget, word_budget):
                with budget.trial():
                    fake_cpu[0] += 2.5
                return harness.DirectScoreTableMethod().train(splits, seed, budget, word_budget)

        with self.assertRaises(harness.TuningBudgetExceededError):
            harness.run_study(
                dataset=ds,
                method=SlowCpuMethod(),
                seed=917_102,
                word_budget=256,
                tuning_budget=harness.TuningBudget(
                    max_trials=4,
                    max_cpu_seconds=1.0,
                    cpu_clock=clock_fn,
                ),
            )


class EquivalenceAndEdgeCaseTests(unittest.TestCase):
    def test_equivalence_passes_and_fails_on_deliberately_wrong_update_steps(self):
        ds = harness.build_protocol_study_dataset(
            seed=917_201,
            per_kind={"train": 3, "validation": 2, "test": 2},
        )
        method = harness.DirectScoreTableMethod(num_tokens=8)
        tracker = harness.TuningTracker(harness.TuningBudget(max_trials=2, max_cpu_seconds=30.0))
        model = method.train(ds.train_splits(), seed=917_201, budget=tracker, word_budget=256).export_integer_model()
        fw = model.build_firmware(word_budget=256)

        eq_report = equivalence.check_equivalence(fw)
        self.assertTrue(eq_report.passed)
        self.assertGreater(eq_report.combinations_checked, 1000)
        self.assertIn("isa.py", eq_report.target)
        self.assertIn("not RTL", eq_report.target)

        # Mutant 1: wrong saturation clamp constant (62 instead of 63).
        mutant_clamp_asm = fw.asm_source.replace("LDI   R3, 63", "LDI   R3, 62", 1)
        self.assertNotEqual(mutant_clamp_asm, fw.asm_source)
        mutant_clamp_fw = export.build_firmware(
            mutant_clamp_asm, fw.table_bytes, word_budget=256, substeps=fw.substeps
        )
        with self.assertRaises(equivalence.EquivalenceFailure):
            equivalence.check_equivalence(mutant_clamp_fw)

        # Mutant 2: flipped byte-parity branch in packed table lookup.
        mutant_parity_asm = fw.asm_source.replace("BZ    pick_weight_hi", "BNZ   pick_weight_hi", 1)
        self.assertNotEqual(mutant_parity_asm, fw.asm_source)
        mutant_parity_fw = export.build_firmware(
            mutant_parity_asm, fw.table_bytes, word_budget=256, substeps=fw.substeps
        )
        with self.assertRaises(equivalence.EquivalenceFailure):
            equivalence.check_equivalence(mutant_parity_fw)

        # Mutant 3: altered table delta byte in firmware image without model change.
        bad_table = bytearray(fw.table_bytes)
        bad_table[-1] = (bad_table[-1] + 5) & 0xFF
        mutant_table_fw = export.build_firmware(
            fw.asm_source, bytes(bad_table), word_budget=256, substeps=fw.substeps
        )
        with self.assertRaises(equivalence.EquivalenceFailure):
            equivalence.check_equivalence(mutant_table_fw)

        # Exhaustive cap: refuses to sample when combinations exceed max_combinations.
        with self.assertRaises(equivalence.EquivalenceLimitError):
            equivalence.check_equivalence(fw, max_combinations=50)

        # Machine reset template preserves exact fresh-primed Machine attributes.
        fresh = isa.Machine(fw.image)
        fresh.step(0, 0)  # prime
        fresh.pc = 10
        reused = isa.Machine(fw.image)
        reused.step(5, 3)
        reused.step(1, 2)
        equivalence._reset_machine_from_template(reused, dict(fresh.pm), fresh.crc, 10)
        state = lambda m: {**vars(m), "ext": vars(m.ext)}
        self.assertEqual(state(reused), state(fresh))

    def test_trace_with_no_edge_and_full_stream_isa_match(self):
        ds = harness.build_protocol_study_dataset(
            seed=917_202,
            per_kind={"train": 3, "validation": 2, "test": 2},
        )
        method = harness.DirectScoreTableMethod(num_tokens=8)
        tracker = harness.TuningTracker(harness.TuningBudget(max_trials=2, max_cpu_seconds=30.0))
        model = method.train(ds.train_splits(), seed=917_202, budget=tracker, word_budget=256).export_integer_model()
        fw = model.build_firmware(word_budget=256)

        no_edge_unknown = contest_traces.make_trace(
            "study-test-idle-gen-00000",
            "unknown",
            [(1, []), (0, [])],
            1_000_000,
            bit_time_ns=None,
            source="generator",
        )
        no_edge_uart = contest_traces.make_trace(
            "study-test-uart-gen-00000",
            "uart",
            [(1, [])],
            1_000_000,
            bit_time_ns=8680.5,
            source="generator",
        )
        self.assertIsNone(no_edge_unknown.waveform().first_edge_ns())
        self.assertEqual(model.classify(no_edge_unknown.waveform()), (None, None))
        self.assertEqual(model.classify(no_edge_uart.waveform()), (None, None))

        # Score via #864's scorer on edge-free traces.
        results = contest_score.results_of(model, [no_edge_unknown, no_edge_uart])
        report = contest_score.score([no_edge_unknown, no_edge_uart], results)
        self.assertEqual(report.wrong, 0)
        self.assertEqual(report.no_answer["unknown"], 1)
        self.assertEqual(report.no_answer["uart"], 1)

        # Full-program execution from PC=0 to HALT on isa.py::Machine matches
        # the exported integer model on both edge-free and active traces.
        check_traces = [no_edge_unknown, no_edge_uart, *(item.raw for item in ds.test.items[:6])]
        for tr in check_traces:
            wf = tr.waveform()
            model_ans, model_t = model.classify(wf)
            fw_ans, fw_t = model.run_firmware_on_isa(fw, wf)
            self.assertEqual((fw_ans, fw_t), (model_ans, model_t), msg=tr.trace_id)


class ReproducibilityAndSecondTaskTests(unittest.TestCase):
    def test_tiny_configuration_cli_gives_same_result_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            out1 = Path(tmp) / "run1"
            out2 = Path(tmp) / "run2"

            rc1 = harness.main(["--config", "tiny", "--seed", "917001", "--out", str(out1)])
            self.assertEqual(rc1, 0)

            proc = subprocess.run(
                [
                    sys.executable,
                    str(VERIFICATION_DIR / "classifier_study" / "harness.py"),
                    "--config",
                    "tiny",
                    "--seed",
                    "917001",
                    "--out",
                    str(out2),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

            for deterministic_file in ("result.json", "model.json", "answers.jsonl", "program.asm"):
                b1 = (out1 / deterministic_file).read_bytes()
                b2 = (out2 / deterministic_file).read_bytes()
                self.assertEqual(b1, b2, msg=f"{deterministic_file} differed across runs")

            result = json.loads((out1 / "result.json").read_text(encoding="utf-8"))
            self.assertTrue(result["commit"])
            self.assertEqual(result["settings"]["seed"], 917001)
            self.assertEqual(result["settings"]["config"], "tiny")
            self.assertTrue(result["word_count"]["deployable"])
            self.assertLessEqual(result["word_count"]["total_words"], 256)
            # Odd table bytes exercised by the default tiny configuration too (5 * 9 = 45 bytes).
            self.assertEqual(result["word_count"]["table_bytes"] % 2, 1)
            self.assertTrue(result["equivalence"]["passed"])
            self.assertNotIn('"cpu_seconds"', json.dumps(result))
            self.assertNotIn('"wall_seconds"', json.dumps(result))

            timing = json.loads((out1 / "timing.json").read_text(encoding="utf-8"))
            self.assertIn("cpu_seconds", timing)
            self.assertIn("wall_seconds", timing)

    def test_second_task_split_interface_runs_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            split_dir = _write_second_task_fixture(Path(tmp) / "second_task_splits")
            out_dir = Path(tmp) / "second_task_out"

            ds = harness.load_second_task_dataset(split_dir)
            self.assertEqual(ds.task, "synthetic-har")
            self.assertEqual(ds.train.classes, ("WALKING", "SITTING", "LAYING"))

            outcome = harness.run_study(
                dataset=ds,
                method=harness.DirectScoreTableMethod(num_tokens=8),
                seed=917_303,
                word_budget=256,
                tuning_budget=harness.TuningBudget(max_trials=3, max_cpu_seconds=30.0),
                out_dir=out_dir,
            )
            self.assertTrue(outcome.word_count.deployable)
            self.assertTrue(outcome.equivalence.passed)
            self.assertGreater(outcome.score["total"], 0)
            self.assertTrue((out_dir / "result.json").is_file())


if __name__ == "__main__":
    unittest.main()
