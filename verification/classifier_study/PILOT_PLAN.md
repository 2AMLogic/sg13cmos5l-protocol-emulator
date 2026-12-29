# Pilot plan (issue #910, epic #909)

Committed before the study's test split is scored. Code: `pilot.py`,
`pilot_kernel.py`, `pilot_report.py`. The contest's held-out sets (#869, #878)
are never read; the harness fence refuses their seeds and digests.

## Data

`harness.build_protocol_study_dataset(seed=910001)`, the #864 generator with a
study-only seed.

| split | traces | SHA-256 |
|---|---|---|
| train | 2699 | `d8c0e0808c8b757e2ffb35eb2c9b9e12f4c125a78f2886fac485459cdbca2195` |
| validation | 901 | `aeea803f0ed0b6ee1e75c5c322033769652e8c53b8437d318bd87e48701ff70e` |
| test | 1400 | `a4aa6c4809e51c0ced7a01fce5ff815cf6ce04fcd2a2ac0e6a173bb47adb33b7` |

All fitting uses train, all choices use validation, test is scored once per
selected model.

## Deployed form, shared by every arm

One kernel (`pilot_kernel.py`): a per-token table of five signed 6-bit deltas,
scores from 16 saturating in 0..63, one shared threshold, commit at the first
token that reaches it (highest class index on a tie), at most 64 edges.

* **Instruction words** = the kernel's code, its six scratch words and one word
  per table cell, assembled by `firmware/tools/asm.py`.
* At 128 words the table holds up to 8 tokens; at 256 up to 32 (all of
  `PROTOCOL_SCHEMA`). Every layout includes `pulse_band`.
* The existing `export.py` score table is not used: its code alone is 139 words
  for five classes.
* Each selected model passes the exhaustive sub-step check on `isa.py` and a
  whole-image comparison on 20 validation traces. This is the reference
  simulator, not the RTL.

## Arms

| arm | how the table is obtained |
|---|---|
| `direct` | smoothed log-odds from train labels, then integer mistake-driven passes |
| `distilled` | the same from the large model's soft outputs and answers on train |
| `compressed` | the large model: prune inputs, prune units, project, quantise, override with the hand-written rule, then repair (the same passes) |
| `direct_rules` | **control**: `direct` with the same rule locked into the table |

The rule is `compress.default_rules_for_task`'s single I2C short-pulse penalty.
It is hand written and, as #918 records, approximate, not exact. Exact rules
extracted from a dense table only restate its cells, so they cannot change an
answer and are not applied.

The large model is #918's `LargeModelMethod`.

## Tuning effort

* 24 trials per arm, budget and seed. The arms of one seed and budget receive
  the **same 24 draws** of layout, scale, drift, threshold, number of passes and
  two arm-specific knobs `u`, `v` (`direct`: smoothing from `u`; `distilled`:
  temperature from `u`, smoothing from `v`; `compressed`: fraction of units kept
  from `u`).
* The large model gets 24 trials per seed. That is extra compute for the
  `distilled` and `compressed` arms and is reported.
* Selection on validation: fewest wrong + unknown, then fewest wrong, then
  lowest median time.

## Seeds, metric, intervals

* Model seeds 910101..910110 (10 per arm and budget). A seed changes the large
  model's initialisation, training order and the hyperparameter draws. All are
  scored on the same test traces.
* **Errors** = wrong names + unknown answers on known traffic, counted by
  `#864`'s scorer and reported separately and summed.
* Time to decision = the scorer's median over correctly named known traces.
* Primary comparisons (four): `distilled - direct` and `compressed - direct` at
  128 and 256 words, on the test error rate, paired by seed.
* Interval: percentile bootstrap resampling both seeds and test traces (8000
  replicates), at 98.75 % (Bonferroni over four). A seed-only t interval is
  reported beside it. The splits themselves are not resampled, so neither covers
  a different training set.

## Go or no-go

* Smallest difference worth a full study: **2 percentage points** of test error.
* A comparison shows an **effect** (either sign) if its bootstrap interval
  excludes zero and the mean is at least 2 points; **no worthwhile effect** if
  the whole interval lies within ±2 points; otherwise **unresolved**.
* **Go** if any primary comparison shows an effect. A `compressed - direct`
  effect does not count when `compressed - direct_rules` at that budget shows no
  worthwhile effect (the rule, not compression, explains it). Otherwise
  **no-go**, with unresolved comparisons named as such.
* Sample size: paired seeds needed for 80 % power at 2 points from the observed
  seed SD, and the test traces needed from the per-trace SD.

## What was tried before this plan

One development seed (data seed 910901, model seed 910999) on train and
validation only: the large model was tried at 4 and at 24 trials (validation
errors 233 and 163 of 901), and all four arms ran once. The only change made
from it was the large model's trial count. No arm's grid was tuned.
