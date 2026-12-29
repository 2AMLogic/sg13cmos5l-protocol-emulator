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
    ) -> ExportedIntegerModel | HostOnlyModel:
        ...
```

- `TrainSplits` carries the training and validation splits. Protocol builders
  also retain the master seed as `dataset_seed`. Manifest replay regenerates
  both splits from that seed and checks their recorded digests. The model's
  tuning seed is recorded separately as `seed`.
- For firmware arms, `trained.export_integer_model()` returns an `ExportedIntegerModel` with
  pure-integer parameters (`to_dict()`), `classify(waveform) -> (answer,
  commit_ns)`, and `build_firmware(word_budget) -> FirmwareArtifact`.
- Pass `method=LargeModelMethod()` to `run_study` to score the host-only
  ceiling on the usual validation and test splits. Read the test score from
  `outcome.score` and the size from `outcome.model.param_count` and
  `outcome.model.param_bits`. The saved `result.json` carries both scores
  and `model_parameters`. Firmware, word count and the ISA check are
  inapplicable to this arm.
- `DirectScoreTableMethod` is the built-in standard-library direct arm (an
  integer score table with per-class thresholds and clamped 6-bit scores).
- Protocol splits import `#864`'s generator (`verification/classifier/generate.py`)
  and scorer (`verification/classifier/score.py`) directly rather than copying
  them.  Second-task splits (`load_second_task_dataset(dir)` /
  `read_second_task_split(path)`) likewise import
  `classifier_study.second_task.importer.read_split`.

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
  `timing.json`. Exceeding the cap raises `TuningBudgetExceededError` and
  fails the run — it never silently shortens the trial loop, which would make
  results vary with host speed. The cap covers fitting and model selection;
  post-selection ISA verification CPU and wall times are recorded separately.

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

## Phase 1: Large model, modular compression, rules, and distillation (`compress.py`, issue #918)

Reproduce the committed Phase 1 step-by-step log and rule manifest:

```bash
out_dir="$(mktemp -d)"
python3 verification/classifier_study/compress.py \
    --config tiny \
    --seed 918001 \
    --out "$out_dir"

# Verify the committed plain-data step log and rule manifest reproduce identically:
python3 verification/classifier_study/compress.py --check-committed
```

Running `compress.py` twice with the same `--seed` writes byte-identical
`step_log.json`, `rules.json`, `compressed_model.json`, `distilled_model.json`,
`direct_with_rules_model.json`, and `compressed_program.asm` (keeping
non-deterministic CPU/wall clock times separate in `timing.json`).

### Conventions settled for Phase 1

1. **Pre-export size vs. firmware words (never mixed in one column):** models
   that cannot yet be exported to single-engine DR 0001 ISA firmware (floating-point
   parameters, active temporal hidden units, or `> 256` words) record
   `model_parameters.param_count` and `model_parameters.param_bits` (`64` bits
   per `float64` parameter and `6` bits per quantised integer parameter)
   with `firmware_words.measured_total_words = null`. A temporal model retains
   floating-point ReLU projections after quantisation. The hidden model counts
   all readout and projection parameters. The dense table counts every stored
   entry. Both include the initial score and class thresholds.
   `covered_table_cells` counts unique unreachable or overridden cells in the
   projected table. Per-rule `matched_table_cells` can overlap. A rule leaves
   the hidden weights in place. `model_sha256` includes the predictive state,
   including the hidden units, weights and thresholds before table export.
   Starting from the first step that exports to `<= 256` words (`quantise`,
   then `repair`), `firmware_words.measured_total_words` logs the real
   `firmware/tools/asm.py` instruction count plus packed byte tables
   (`count_kind = "measured"`), alongside `isa.py::Machine` exhaustive
   equivalence results. A table that exceeds the requested budget remains
   available for validation in `final_state_model`. The budgeted method raises
   `WordBudgetExceededError` if firmware construction fails.
2. **Validation-only step log:** every score in `step_log.json` is evaluated on
   the study `validation` split (`TrainSplits`: `train` and `validation` only).
   Neither the study `test` split nor the contest's held-out sets (`#869`) or
   `final_exam_folders.txt` (`#878`) are ever read while choosing or logging
   compression steps.
3. **Ceiling model:** `LargeModelMethod` (`LargeClassifierModel`, 106 hidden
   units for the protocol schema, spanning joint, marginal, pairwise, seeded ReLU, and temporal bigram /
   horizon units) sees only the unlabelled `waveform` (wires or sequence
   channels), records `trials_used` and `cpu_seconds`/`wall_seconds` through
   `TuningTracker`, and flags explicitly in `step_log.json` whenever a smaller
   compressed model beats the unconstrained model on validation.
   Every protocol tokenizer emits an observation at the first edge, even
   when more edges follow. Schema features start at pulse band 0, with the
   observed wire index supplying the wire-slot bit. Width and asymmetry
   features use only intervals observed by the decision time.
   The search budgets are **not equal**: the ceiling and `repair` share one
   `max_trials` (up to 2 trials are reserved for `repair`), while the
   direct-with-rules and distilled arms each get their own tracker.
   Disabling repair leaves its reservation unused, so the ceiling and all
   preceding steps use the same trials and produce the same results.
   `ceiling.tuning_trials_used` / `tuning_max_trials` are the ceiling's own,
   the shared total is `pipeline_tuning_trials`, and
   `settings.tuning_trials_by_arm` lists every arm. Read the "beats the
   ceiling" flag with that in mind: at `--config tiny` (`n = 20` validation
   traces and `tuning_trials_used: 2`), the large arm is too noisy and
   under-tuned to act as a strict upper bound, so a compressed step can
   exceed its validation score. Each step entry records the trials it spent
   (`tuning_trials_used`) and, when `repair` ran, whether it `improved`.
   Per-step snapshots, including their exhaustive ISA checks, are reporting
   work outside the compression tuning allowance. `timing.json` records
   ISA verification CPU and wall seconds separately for each of the
   compressed, direct-with-rules and distilled arms.
4. **Independent step switches (`--disable-step`):** each of the five steps —
   `prune_inputs`, `prune_units`, `apply_rules`, `quantise`, and `repair` —
   can be switched on and off independently (`CompressionConfig` or repeatable
   `--disable-step <step>`), and `step_log.json` records which steps ran and in
   what order. Pruning reserves rule words whether or not `apply_rules` is on,
   so that ablation starts from the same layout. Orders that would prune after
   `apply_rules` or `quantise` are refused. Protocol runs generate only the
   `train` and `validation` splits, and a split must declare the role it fills.
   If `apply_rules` runs after quantisation or repair, the current integer
   table is used for extraction, proof and rule baking.
5. **Enumeration-verified `"exact"` vs `"approximate"` rules:** every rule in
   `rules.json` (`skip_step`, `remap_token`, or `override_delta`) names
   `replaced_part`. For a static table, `verify_rule_by_enumeration` checks
   **every** quantised `(input_token, class_index, score)` combination:
   - `"exact"` requires `enumerated_disagreements == 0` across 100% of
     combinations. Static proofs cover integer scores 0 through 63, the full
     firmware domain, with at least one token and one class.
   - Otherwise the rule is marked `"approximate"` and its empirical
     `validation_disagreement_rate` on the validation split is recorded (for
     example, a domain heuristic penalising sub-350 ns pulses in I²C is broken
     by channel glitches and is therefore classified `"approximate"`, never
     assumed `"exact"` from protocol datasheet folklore).
   - The proof is incremental: each candidate is compared as the accepted
     earlier rules alone against those rules followed by the candidate.
     `validation_representation` identifies the quantised model used for
     the proof's validation-step statistics. Before quantisation the actual
     model can still contain floating-point weights, so each accepted rule also
     records `active_model_validation`: the representation scored at
     `apply_rules`, the number of validation examples, and disagreements
     in (answer, commit time) before and after adding that rule. This can
     be nonzero even for a rule admitted by `--exact-rules-only`.
   - With temporal units, `enumeration_status` is `unavailable_temporal_state`,
     both enumeration counts are null and the rule is classified as
     `"approximate"`. Validation compares the two updates at the same incoming
     score on the quantised pre-rule trajectory, including the raw previous
     observation and step index.
   - Token rules run in order. Baking and repair use the final destinations
     of all non-skipped inputs, so a remap can still reach a column whose own
     raw token maps elsewhere.
   - A `skip_step` skips the table lookup and contributes zero score deltas.
     Both the Python model and the ISA firmware still arbitrate thresholds
     on the unchanged scores at that observation. This makes a zero-delta
     skip preserve decisions even when the initial score meets a threshold.
   - A rule that cites a pruned input is dropped, never given a substitute
     condition. Every dropped candidate is listed with its reason under
     `rejected_rules` in `rules.json`.
     Rule selection enforces the requested total word cap, including for
     modelled budgets above 256. Hardware deployability is determined
     separately by the assembled instruction and packed-table count.
   - An override is stored twice in an exportable model: baked into the dense
     table and again as instructions. The rule code words in a size comparison
     include the cost of that duplicate encoding.
6. **Shared rules for the direct control (`DirectWithRulesMethod`):**
   `DirectWithRulesMethod(rules=...)` accepts the exact same `CompressionRule`
   list as the compressed arm, compiles those rules into real DR 0001 / DR 0012
   ISA instructions assembled by `asm.py`, counts `rule_code_words` inside its
   `word_budget`, and verifies all rule + score sub-steps on
   `isa.py::Machine`. Raw masks and remap destinations carry their originating
   `token_layout` (ordered feature indices). The direct arm uses that layout
   for these rules. Feature-named predicates alone can use any fitting layout
   that retains every cited input. An explicit layout must support every
   supplied rule. Training raises a `ValueError` naming an incompatible rule
   before fitting.
7. **Distillation (`DistilledScoreTableMethod`):** trains a budget-compliant
   integer score table on `LargeClassifierModel.predict_soft_targets` queried
   on `splits.train` **only** (enforcing matching `train_split_sha256`).
8. **Task-agnostic second task (`#920`):** pass `--second-task-dir DIR` to run
   the identical ceiling, compression, rule-verification, direct-with-rules,
   and distillation pipeline on `second-task-split 1` time-series splits with
   task-supplied rules. Phase 1 opens only `train.txt` and `validation.txt`.
   The full study harness also loads `test.txt` for evaluation.
9. **Plain-data repository hygiene (DR 0022):** `phase1_step_log.json` and
   `phase1_rules.json` commit only summary metrics, SHA-256 digests, rule
   specifications, git commit, and settings — never bulk weights or trace files.
10. **Shared with `#868` contest hybrid:** `RuledIntegerScoreTableModel`
    exposes the same `classify(waveform) -> (answer, commit_ns)` interface as
    `verification/classifier/models.py`, so `#868`'s compressed-hybrid contest
    candidate can import `run_compression_pipeline`, `CompressionRule`, and
    `verify_rule_by_enumeration` directly.

## Files

| File | Purpose |
|---|---|
| `harness.py` | Method/split interfaces, contest fence, tuning budget, `#864` scoring, reproducible CLI |
| `export.py` | ISA firmware generation, packed byte tables, measured (`asm.py`) and modelled word counts |
| `equivalence.py` | Exhaustive update-step checker on `verification/reference_models/isa.py::Machine` |
| `compress.py` | Phase 1 large ceiling model, modular compression steps, rule enumerator, direct-with-rules control, and distillation (#918) |
| `phase1_step_log.json` | Committed plain-data step-by-step size and validation-score log (`--seed 918001 --config tiny`) |
| `phase1_rules.json` | Committed plain-data rule manifest with `replaced_part` and `"exact"`/`"approximate"` enumeration results |
| `pilot.py`, `pilot_kernel.py`, `pilot_report.py`, `PILOT_PLAN.md` | #910 pilot: `python3 verification/classifier_study/pilot.py --config study --workers 2 --out DIR` reproduces the results table and plot |
| `second_task/` | UCI HAR (`UCI 240`) second-task selection, `second-task-split 1` format, and importer (#920) |
| `README.md` | One-command invocation and study rules |
| `../test_classifier_study.py` | Pilot kernel, report and same-seed self-test (`npm run lint`) |
| `../test_study_harness.py` | Standard-library harness self-test (`npm run lint`) |
| `../test_classifier_compress.py` | Standard-library Phase 1 compression, rule-exactness, control, and distillation self-test (`npm run lint`) |
