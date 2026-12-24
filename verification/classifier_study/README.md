# Classifier study harness (`verification/classifier_study/`, issue #917)

Shared training, word-counting, equivalence-checking, and scoring harness for
epic #909 (*"Compress or Train Small? Fitting a Classifier into 256
Instructions"*, `papers/compress-or-train-small/`).

Nothing here modifies the RTL, `verification/reference_models/isa.py`, or
`firmware/tools/asm.py` (all pinned by `spec/isa-freeze.json`, DR 0017), and
no bulk traces, weights, or run outputs are committed to git (DR 0022).  The
package and its tiny test configuration use the Python standard library only
so `verification/test_study_harness.py` runs inside `npm run lint`.

## One-command reproducible run

```bash
out_dir="$(mktemp -d)"
python3 verification/classifier_study/harness.py \
    --config tiny \
    --seed 917001 \
    --out "$out_dir"
```

Running the command twice with the same `--seed` produces byte-identical
`result.json`, `model.json`, `answers.jsonl`, and `program.asm`.  Timing
measurements (`cpu_seconds`, `wall_seconds`, `equivalence_wall_seconds`) are
written separately to `timing.json` so deterministic artefacts can be
compared directly byte for byte.

Options:
- `--config {tiny,study}` — `tiny` finishes in a few seconds on a laptop;
  `study` uses full study-sized protocol splits.
- `--seed N` — fixed integer seed (must be disjoint from `#864` / `#869`'s
  contest seeds `864001`, `864002`, `864003`).
- `--word-budget W` — instruction-word cap including packed tables (default
  `256`; `<= 256` is deployable and measured via `asm.py`; `> 256`, such as
  `512` and `1024` in `#911`, is marked `modelled`).
- `--max-trials K` and `--max-cpu-seconds S` — enforced tuning budget.
- `--second-task-dir DIR` — run the same pipeline on a `#920` second-task
  split directory (`train.txt`, `validation.txt`, `test.txt` in
  `second-task-split 1` format).

## Method and split interface (`harness.py`)

Every study arm (`#918` large/distilled/compressed models, `#910` pilot arms,
`#911` full comparison) implements `StudyMethod`:

```python
class StudyMethod:
    name = "my-method"

    def train(
        self,
        splits: TrainSplits,
        seed: int,
        budget: TuningTracker,
        word_budget: int,
    ) -> ExportedIntegerModel:
        ...
```

- `TrainSplits` carries `train` and `validation` (`TaskSplit`) only; it holds
  no reference to the evaluation `test` split.
- `trained.export_integer_model()` returns an `ExportedIntegerModel` with
  pure-integer parameters (`to_dict()`), `classify(waveform) -> (answer,
  commit_ns)`, and `build_firmware(word_budget) -> FirmwareArtifact`.
- `DirectScoreTableMethod` is the built-in standard-library direct arm (an
  integer score table with per-class thresholds and clamped 6-bit scores).
- Protocol splits import `#864`'s generator (`verification/classifier/generate.py`)
  and scorer (`verification/classifier/score.py`) directly rather than copying
  them.  Second-task splits (`load_second_task_dataset(dir)` /
  `read_second_task_split(path)`) import
  `classifier_study.second_task.importer.read_split` when `#920` is present
  (with a matching standard-library reader before `#920` lands).

## Contest test-set fence (`#869`)

The study harness refuses (`ContestFenceError`):
1. Any seed in `verification/classifier/generate.py`'s `SEEDS` or
   `verification/classifier/test_set.json` (`864001`, `864002`, `864003`).
2. Any trace set or split whose SHA-256 matches a frozen contest digest in
   `verification/classifier/test_set.json` (`test` or `switch`).
3. Any trace carrying a contest held-out `test-*` or `switch-*` ID prefix, or
   an attempt to load `verification/classifier/test_set.json` as a split.

## Word-counting rules (`export.py`)

`firmware/tools/asm.py` stops at 256 words and has no data-word directive.
`export.build_firmware(asm_source, table_bytes, word_budget=...)` measures
size without modifying `asm.py`:

1. **Table packing:** 8-bit table entries are packed two per 16-bit word,
   `(hi << 8) | lo`, rounded up (`table_words = (len(table_bytes) + 1) // 2`;
   an odd trailing byte occupies the high byte with `0x00` in the low byte).
   Firmware reads both bytes back at run time through DR 0012's `WCTL PM_ADDR`,
   `RCTL PM_DATA_HI`, and `RCTL PM_DATA_LO`.
2. **Deployable models (`total_words <= 256`):** `asm.py` assembles
   `asm_source` to give `code_words = len(program.instructions)`.
   `total_words = code_words + table_words`, `image = tuple(program.words) +
   packed_table_words`, `deployable = True`, and `count_kind = "measured"`.
   Any mutable program-memory scratch slots used by the generated score-table
   program are emitted as `NOP` words inside `asm_source`, so `asm.py` counts
   them in `code_words` and `len(image) == total_words` with zero hidden words.
3. **Ablation budgets above 256 (`512`, `1024` in `#911`):** when
   `total_words > 256` under a `word_budget > 256`, `count_instruction_lines`
   counts instruction lines under `asm.py`'s exact comment, label, and
   `.cyclesec`/`.endcyclesec` rules (`test_study_harness.py` checks equality
   with `asm.py` for programs that fit), adds `table_words`, and marks
   `deployable = False`, `count_kind = "modelled"`.
4. **Budget enforcement:** whenever `total_words > word_budget` (including
   257 words under a 256-word deployable budget), `WordBudgetExceededError` is
   raised.

## Tuning budget (`harness.py`)

- **Trials (`max_trials`)** are the deterministic, repeatable cutoff: every
  hyperparameter evaluation enters `with budget.trial():`, and attempting
  trial `max_trials + 1` raises `TuningBudgetExceededError`.
- **Compute time (`max_cpu_seconds`, optional `max_wall_seconds`)** is
  measured via `time.process_time()` (and `time.monotonic()`) and recorded in
  `timing.json`.  Exceeding the cap raises `TuningBudgetExceededError` and
  fails the run — it never silently shortens the trial loop, which would make
  results vary with host speed.

## Exhaustive update-step equivalence (`equivalence.py`)

For every deployable (`<= 256`-word) candidate, `equivalence.check_equivalence`
executes each declared update sub-step (`.cyclesec` address range resolved by
`asm.py`) on `verification/reference_models/isa.py::Machine` across **every**
combination in the Cartesian product of its quantised input and state domains,
comparing the architectural outputs and updated program-memory state with the
exported integer model:

- **Target:** `verification/reference_models/isa.py::Machine` (the ISA
  reference simulator, **not** the Verilog RTL).
- **No sampling:** if the total combinations exceed `max_combinations`,
  `EquivalenceLimitError` is raised.  Any discrepancy raises
  `EquivalenceFailure` naming the sub-step, input, state, expected value, and
  observed `isa.py` value.

## Files

| File | Purpose |
|---|---|
| `harness.py` | Method/split interfaces, contest fence, tuning budget, `#864` scoring, reproducible CLI |
| `export.py` | ISA firmware generation, packed byte tables, measured (`asm.py`) and modelled word counts |
| `equivalence.py` | Exhaustive update-step checker on `verification/reference_models/isa.py::Machine` |
| `README.md` | One-command invocation and study rules |
| `../test_study_harness.py` | Standard-library self-test (`npm run lint`) |
