# Classifier contest: labelled bus recordings and the scorer (issue #864)

Rules and machine learning need the same data and the same scorer, both
fixed before either is built. This directory is that contract for epic
#862: #867 and #868 train on the training set and are scored on the test
set, #869 chooses between them by `score.py`'s numbers, #878 imports real
captures into the same format, #879 records live sessions in it, and #886
scores protocol switches with it.

Nothing here touches the RTL or the ISA (DR 0017 froze it).

## The trace format (`traces.py`)

A `Trace` is one recording of the unknown bus:

| field | what it is | who may read it |
|---|---|---|
| `trace_id` | name, unique in a set: `<split>-<kind>-<gen or ind>-<index>` | the scorer |
| `wires` | 1 to 4 logical wires, each an initial level and `(time_ns, level)` edges | **the classifier** |
| `duration_ns` | how long the wires were watched | **the classifier** |
| `time_resolution_ns` | sample period of a sampled capture (1 for these sets) | **the classifier** |
| `label` | `uart`, `can`, `i2c`, `spi`, `ws2812` or `unknown` | the scorer only |
| `bit_time_ns` | the transmitter's bit time; None for `unknown` | the scorer only |
| `source` | `generator`, `independent`, `generator:switch`, or a capture folder | the record |
| `switches` | `[(first edge of the new protocol, its label)]` | the scorer only |
| `params` | the generator's parameters (kind, baud, clock offset, what the channel did) | the record |

* Wires are logical, not chip pins. The pin map is #865.
* Times are whole nanoseconds. `Wire.signal()` gives a reference-model
  `Signal` (float ns).
* **A classifier is given `trace.waveform()` and nothing else.** The
  waveform has the wires, the duration and the resolution; it has no
  label, bit time or parameter. `score.results_of` enforces that for a
  host model.
* A switch's time is always the time of an edge; `label` is the protocol
  before the first switch.
* MIDI, DMX512 and Modbus are `uart`: only their speed differs.

### Sets, bytes and the hash

`set_bytes` is a header line and one canonical JSON line per trace in
trace-id order; `set_digest` is its SHA-256. `write_traces` / `read_traces`
use that as a file (JSON lines). The traces are not committed (DR 0022);
`test_set.json` commits the generator's seed and the digest.

## The two sources and the split (`generate.py`, `independent_source.py`, `channel.py`)

| set | traces | seed | where the traffic comes from |
|---|---|---|---|
| training | 3600 | 864001 | the generator only |
| test | 1400 | 864002 | 60 % generator, 40 % independent source |
| switch | 200 | 864003 | 10 per ordered pair of known protocols, built like test traces |

Composition per set (training / test): `uart`, `can`, `i2c`, `spi`,
`ws2812` 600 / 200 each; `unknown` is noise 150 / 100, an idle line 100 /
50, a stuck line 150 / 100, DALI 100 / 75 and 1-Wire 100 / 75.

The **generator** builds on the reference models' encoders
(`uart.encode_frame`, `dmx512.encode_packet`, `can_2a.encode_frame`,
`i2c.encode_transfer`, `spi.encode_burst`, `ws2812.encode_frame`,
`dali.cells`) and an inline 1-Wire master. Its bit rates come from short
tables of common rates (`RANGES`).

The **independent source** shares no encoder code with it or with the
reference models: UART is run-length encoded, CAN's CRC is an integer
polynomial remainder and stuffing a look-back, I2C, SPI, WS2812 and the
unknown kinds are built from event lists and level runs. It covers the
five named protocols plus noise, DALI and 1-Wire, at rates outside the
training tables, and it refuses the training split. Both sources' traffic
is accepted by the reference decoders (`test_classifier_traces.py`).

The test set's rates are drawn continuously between the training table's
ends, with wider clock offsets, so a test rate meets a training one only
by chance. Every range is in `RANGES` and `UNKNOWN_RANGES`; the
probabilities of each channel effect are in `CHANNEL`.

**The channel** (`channel.finish`) then records the traffic: a start inside
the first frame (20 % / 25 %), swapped wires or unused flat wires (15 % /
25 % swap, 30 % / 40 % padding), per-edge jitter (at most a tenth of the
shortest pulse, 20 ns on I2C so SDA never moves while SCL is high), 1 to
5 glitches of 3 to 60 ns, and a tail of 1 to 20 bit times. An idle line
gets no glitch, so it stays edge-free.

Every trace is drawn from its own `random.Random`, seeded from the set's
master seed; nothing else is random and no set is iterated, so the same
seed gives byte-identical traces on any machine.

### The frozen hash

```
python3 verification/classifier/generate.py --split test --print-hash
python3 verification/classifier/generate.py --split test --check      # exit 1 on a difference
python3 verification/classifier/generate.py --split test --out DIR/traces.jsonl
```

`test_set.json` holds the digest of the test and switch sets, frozen
2026-12-24 before any classifier was tuned. `test_classifier_traces.py`
regenerates the test set and fails if the digest moved, so any change to
the generator, the independent source or the channel shows up in lint.
**Do not re-pin (`--pin`) after a classifier has been tuned on the old
set**: that is tuning on the test set. A re-freeze needs a decision record
saying why.

## The scorer (`score.py`, `baselines.py`)

A classifier returns one `Result` per trace: `(trace_id, answer,
commit_ns)` plus optional `events`, later changes of the answer as
`(time_ns, answer)`. `answer` is a protocol name, `"unknown"` or None (no
answer by the end of the trace). An RTL bench hands its answers over as
JSON lines and `read_results` reads them, so the scorer does not change
between a host model and the RTL.

| outcome | when |
|---|---|
| correct | the answer is the label. On `unknown` traffic that is `"unknown"` or no answer |
| wrong | the answer is a protocol name other than the label. A name given to `unknown` traffic is wrong |
| unknown | `"unknown"` on a known protocol. No answer by the end of the trace counts here too; the two are reported separately |

* **Time to recognition** is `commit_ns` minus the time of the first edge,
  for correct protocol names only, as the median and the nearest-rank 95th
  percentile, in µs and in the transmitter's bit times. A trace with no
  edge has no time; no time is reported for `unknown` traffic, which has
  no bit time.
* Every rate carries `k / n` and the 95 % Wilson interval. With zero
  wrong names the upper bound is `z² / (n + z²)`, under 1 % from
  `n` = 299 on; the test set has 1400 traces, so it resolves #869's 1 %.
* The **wrong-name rate is over all traces**, `unknown` ones included, as
  #869 proposes. #869 also wants its pooled median over traces both
  finalists name correctly; `score()` returns every `Outcome` so it can
  take that intersection.
* A protocol name committed before the first edge is refused; one
  committed after the end of the trace is no answer.

The two **baselines** are the floor: `AlwaysUnknown` (never wrong, never
recognises anything) and `BitWidthGuess` (the protocol whose typical
shortest pulse is nearest on a log scale; never says unknown; its table is
a few data-sheet values, not fitted to any set).

```
python3 verification/classifier/score.py --split test --baseline both
python3 verification/classifier/score.py --split test --results run.jsonl --check
python3 verification/classifier/score.py --split switch --baseline both
```

### Switches (#886)

`score_switches` scores traces with a switch. For each switch at `t` from
the old protocol to the new one: the classifier *held* the old name if
that was its answer at `t`. The **time to rejection** runs from `t` until
its answer first becomes something else (undefined when the old name was
not held or never dropped); the **time to acceptance** runs from `t` until
its answer first becomes the new name. Every committed name is checked
against the protocol on the wires at that moment. `false_rejections`
counts drops of a correct name on steady traffic per hour of it.

### The watch chain (#886)

DR [`0034`](../../spec/decision-records/0034-protocol-switch-rejection.md)
confirms those two readings as written and adds the chain they score:

* `watch.py` is the host model of `firmware/asm/watch/classify_watch.asm` (the
  frozen classifier with `HALT` replaced by `JMP start`, and its
  fewer-than-eight-edges silence timeout sent to `start` instead of to
  `unknown`; `firmware/tools/gen_classify_watch.py` holds the other 234
  words to the frozen image) and of `firmware/asm/watch/supervisor_watch.asm`
  (the loader for slots 1, 2 and 4). `posts` gives the edge of each
  classifier write. `supervise` samples the mailbox on the supervisor's
  polling clock, including the missed writes while a peer image streams.
  After an unknown verdict it can sample four UART frames on W2 at the
  peer's 50-clock bit period. `chain` returns the pin timeline within the
  recorded waveform.
* `switch_measure.py --write-switch` generates the 480 switch measurements.
  `--check-switch` reproduces the switch measurements and their table.
  `--write` also remeasures steady traffic (30 simulated minutes per
  protocol, two processes, about half an hour).
* The steady seed (`886002` in `switch_set.json`) pins the traces only for
  the generator at the same revision. The generator changed after the
  historical rows measured at `e8dd8e303`: CAN traces are now fully stuffed
  (`terminal_stuff=False` is gone) and each rate has 10 traces, not 2. The
  same seed therefore does not reproduce those earlier traces. The traffic
  is on W2, the wire the supervisor's UART framing check reads.
* `../test_firmware_protocol_switch.py` checks CAN to UART, the UART
  replies at 1 Mbaud, and UART back to CAN with the watch UART peer
  (`uart_peer_watch.asm`, DR 0034 section 7) loaded.

## The learned classifiers (#868)

Issue #868 builds both the host comparison and the one-engine firmware port
(`firmware/asm/classify_learned.asm`, 243 words).  The Part-1 host models read
a waveform through `features.events` (5-cycle poll loop, `POLL_NS = 100 ns`),
while `score-table-firmware` (`features.firmware_events`) models the exact
7-cycle (`140 ns`) unknown-bus poll loop (`UIO_IN & 0xF0`), 14-cycle (`280 ns`)
back-to-back burst capture into `PM[243..255]` (13 changes), and cycle-exact
scoring loop of `classify_learned.asm`.

* **Training is one command and nothing else**: `train.py --write` fits the
  score tables (`unigram`, `bigram`, and `firmware`), the decision tree and the
  two references from the training set and writes `learned.json` with the
  set's SHA-256; `train.py --check` refits and compares byte for byte (in
  lint).  No random draw: full-batch Adam from zero weights, a fixed iteration
  count, and a seeded `random.Random` only for the forest's bootstraps.
* **The validation split** (`split.py`) is one in five training traces by
  index, per kind.  Weights are fitted on the other four; scale, margin,
  depth and purity are chosen on the held-out fifth by (wrong names, known
  answered unknown, median time to recognition).  `compare.py` refuses the
  test split: that reading belongs to #869.
* **The models** (`models.py`): `ScoreTable` (one small integer per feature
  and class, added at each change, saturating after every add, stopping when a
  class leads by `margin`; `step` is the whole update of one change and is
  what the firmware is checked against exhaustively across every finite input),
  `DecisionTree` over the first `horizon` changes, and `Forest`, the ceiling,
  over whole-trace statistics the engine could not accumulate.
* **The one-engine firmware port (`score-table-firmware`, 243 words)**:
  pins `unknown`'s weights and bias to zero during Adam optimization so all 5
  named-protocol ternary weights (`{-1, 0, +1}`) pack into one 16-bit
  `LDI Rd, imm8` word per column (21 column words + 6 score words = 27 words /
  54 B in SRAM).  Passively observes `uio[7:4]` (`W0..W3`, `uio_oe[7:4] == 0`
  throughout), targets Engine 0 via `WCTL MBOX_STATUS, 0`, posts the shared
  canonical mailbox verdict byte (`VERDICT_MBOX_BYTES`: `uart=0x02`,
  `can=0x04`, `i2c=0x05`, `spi=0x06`, `ws2812=0x80`, `unknown=0xC0`) to
  `MBOX_DATA` (mirrored to `UO_OUT`), and executes `HALT`.  Generated from
  `learned.json` by `firmware/tools/gen_classify_learned.py` (`--check` in
  `check_firmware.py`).
* **The small tree names the fast protocols only**: at zero wrong names on
  validation it names 172 of 600 known traces (109 WS2812, 63 SPI), median
  4.1 µs, and answers the rest unknown.  It gives one wrong name on the fit
  split and one with widths moved a poll down.
* **Retraining on the firmware's own events**: with every width moved one poll
  either way, the Part-1 100 ns unigram table gives 3 or 15 wrong names on
  validation (`validation_moved` in `learned.json`, `compare.py --jitter`).
  Retraining `score-table-firmware` directly on `features.firmware_events`
  eliminates the host/firmware event mismatch (`0 / 720` wrong names on
  validation, `336 / 600` known named across all five protocols, exact
  cycle-for-cycle parity with the RTL firmware).

```
python3 verification/classifier/train.py --write
python3 verification/classifier/train.py --check
python3 verification/classifier/compare.py --split train --jitter   # validation.md
python3 verification/test_classifier_learned.py
```

`validation.md` is `compare.py --split train --jitter`'s output on the
committed weights.

## Files

| file | what |
|---|---|
| `traces.py` | the format, canonical bytes, the digest, file I/O |
| `channel.py` | the channel effects, applied after any encoder |
| `generate.py` | the generator, the sets, the splice, the command line |
| `independent_source.py` | the second source |
| `baselines.py` | the two trivial classifiers |
| `score.py` | the scorer and its command line |
| `test_set.json` | seeds and SHA-256 of the frozen sets |
| `sigrok_import.py` | real-capture `.sr` importer, licence/hash/decode audit (#878) |
| `sigrok_manifest.json` | per-capture SHA-256, licence basis, wire map, decode evidence, split/drop (#878) |
| `final_exam_folders.txt` | held-back device-grouped source folders for the final exam (#878) |
| `../test_classifier_traces.py` | format, hash, split, channel, reference decoders |
| `../test_classifier_score.py` | hand-computed scorer cases |
| `answers.py` | canonical Engine 1 -> Engine 0 mailbox verdict bytes & `uio[7:4]` (`W0..W3`) wire contract (#867) |
| `rules.py` | frozen cycle-exact rules-based classifier model matching `firmware/asm/classify_rules.asm` (#867) |
| `../test_classifier_rules.py` | answer contract, wire invariance, `isa.Machine` lockstep & training-split checks (#867) |
| `../test_firmware_classify_rules.py` | single-run 1,400-trace `--split test` RTL equivalence, 1-ps passive-bus & cold SPI-flash boot (#867) |
| `features.py` | the polling sampler, events in polls, width buckets, the running unit (#868) |
| `split.py` | the validation carve: one in five training traces by index |
| `models.py` | the score table (with `step`), the decision tree, the forest ceiling |
| `train.py` | fits everything from the training set; `--write`, `--check` |
| `compare.py` | the comparison table on fit and validation; refuses the test split |
| `learned.json` | the committed weights, margins and the training set's digest |
| `validation.md` | `compare.py --split train --jitter` on the committed weights |
| `../test_classifier_learned.py` | sampler, buckets, split, reproducibility, step, negative controls |
| `../test_sigrok_import.py` | offline `.sr` importer, split, licence, hash & count-only checks (#878) |
| `contest_protocol.json` | pre-registered qualification, anti-`AlwaysUnknown` floor, `S_both` median & 10 % tie-break (#869) |
| `watch.py` | the watch chain: `classify_watch.asm` keeping posting, `supervisor_watch.asm` judging, status on `uo_out` (#886, DR 0034) |
| `switch_measure.py` | switches and steady traffic through the watch chain; `--write`, `--check-switch`, `--check` (#886) |
| `switch_set.json` | the seeds, pairs and rates of that measurement (#886) |
| `switch_results.json`, `switch_results.md` | its numbers and table (DR 0034 section 5) (#886) |
| `../test_classifier_watch.py` | first post against the frozen answer, the judge's rules, the sets are their seeds (#886) |
| `../test_firmware_protocol_switch.py` | cold power-up RTL bench of the switching chain, `flash_layout_watch.json` (#886) |
| `../test_classifier_contest_rtl.py` | single-pass dual-engine 1,400-trace RTL contest bench (`classifier_contest_top.v`, #869) |
| `../../scripts/render_classifier_contest.py` | renders `docs/submission/classifier-contest.md` & `classifier-accuracy-vs-time.svg` (`--write`, `--check`, #869) |

## Real-world captures and the final exam (`sigrok_import.py`, issue #878)

Real logic-analyser captures come from
[`sigrokproject/sigrok-dumps`](https://github.com/sigrokproject/sigrok-dumps)
at pinned commit `0ad13477abc959d37fc9a5acbd23901c371c9c76`, credited to
the **sigrok project** and the `sigrok-dumps` contributors who released
their captures into the public domain.

* **No captures committed (DR 0022):** clone or fetch into `$TMPDIR` and
  verify every `.sr` archive against `sigrok_manifest.json` (`--check-hashes`
  or `--out`); any SHA-256 mismatch aborts with `HashMismatchError`.
* **Licence check:** each folder's documentation and companion scripts are
  checked; folders that are not clearly public domain (for example GPL
  firmware binaries flashed over JTAG, GPL test-file generators, or
  third-party broadcast audio) are left out and recorded with their
  `drop_reason`.
* **Label & sampling check:** channels are mapped to up to four logical
  wires (ignoring unrelated probes on mixed-bus harnesses) and every kept
  capture is decoded before its label is accepted (DMX512 counts as `uart`).
  Any capture with fewer than `3.0` effective samples in the protocol's
  shortest pulse (`MIN_SAMPLES_PER_PULSE = 3.0`) is dropped as `too_slow`;
  kept edge times stay exact integer multiples of `time_resolution_ns`.
* **Source-folder & device-group split:** `Trace.source` is the capture's
  directory in `sigrok-dumps`. Multi-directory captures of the same physical
  board or test rig share a `device_group` (`DEVICE_GROUPS`) so no folder or
  device appears in both training and `final_exam_folders.txt`.
* **Separate from `test_set.json`:** the final exam is scored separately and
  does not alter #864's frozen `test_set.json` hash used by #869. CAN and
  WS2812 have few independent source folders and are reported strictly as
  integer counts, never percentages.

```
python3 verification/classifier/sigrok_import.py --summary
python3 verification/classifier/sigrok_import.py --fetch-dir "$TMPDIR/sigrok-dumps" --split train --out "$TMPDIR/sigrok_train.jsonl"
python3 verification/classifier/sigrok_import.py --dumps-dir "$TMPDIR/sigrok-dumps" --split final_exam --out "$TMPDIR/sigrok_final_exam.jsonl"
```

## What a later issue should know

* **#878 (real captures):** write traces with `make_trace`, set `source`
  to the capture's folder and `time_resolution_ns` to its sample period,
  and keep edge times to multiples of that period.
* **#879 (live devices):** record with the same `make_trace`; a device
  swapped mid-run is one trace with `switches`.
* **#867 / #868:** take `trace.waveform()`; the host model and the
  firmware should quantise time the same way. Tune on the training set
  only, and commit the thresholds or weights before touching test traces.
* **#869:** `score()` on the test set, with `--check` so the set's digest
  is known to match the frozen one.

## The full-roster set (#891, epic #888)

`roster.py` extends the data and the labels to the roster of #890
(`firmware/roster.json`, the authority) and leaves everything above as it
is: #864's test-set hash, scorer and recorded results do not change.  The
readings that judge a classifier on this set are fixed in
`roster_protocol.json`. The current split, `roster-v4`, was pinned before
replay. It uses valid DS18B20 scratchpad reads, separate USB host and device
clocks with protocol-bounded turnaround, and JTAG capture bounds from the
first IR scan. It carries forward reference DALI timing, differential
10BASE-T through TP_IDL, CAN with terminal stuffing, eight-byte DATA0 for
USB SETUP, and the earlier SWD and USB idle fixes. The version is part of
each trace ID so the scorer rejects results from earlier waveforms.

* **Labels are members, not families.** The 16 roster entries that shipped on
  main are labels of their own (`MEMBERS`): MIDI, DMX512 and Modbus RTU stop
  counting as `uart`.  `10base_t` is not admitted (the roster excludes it from
  the demo) and is unknown traffic here.  Each member's **family** is the
  roster's `classifier_group`; the five names the committed firmware can
  emit map onto the same families (`ANSWER_FAMILY`), so step one of a
  two-step classifier names the family and step two the member.
* **Unknown traffic** is #864's channel faults (`noise`, `idle`, `stuck`,
  built by #864's generator) plus two protocols outside the admitted roster,
  `eth_10bt` (10BASE-T Manchester) and `usb_fs` (USB full-speed).
* **A trace is a `RosterTrace`**, a `traces.Trace` whose label may name a
  member; `Trace` validates every other field unchanged, and the canonical
  bytes and digest are #864's.
* **One generator source.** I2C, SPI and WS2812 reuse #864's builders.
  Other members use reference encoders where available,
  including DALI and CAN. The raw encodings are checked against reference
  decoders or protocol timing in `../test_classifier_roster.py`. The set is held out
  for `classify_rules.asm` (fitted on #864's `train` split only); a
  classifier *trained* on this set needs an independent source before it is
  scored on it.
* **The channel** is #864's (`channel.finish`) at #864's test probabilities.

```
python3 verification/classifier/roster.py --print-hash
python3 verification/classifier/roster.py --check                 # exit 1 on a difference
python3 verification/classifier/roster.py --check --score rules   # host model, Markdown report
python3 verification/classifier/roster.py --check --results run.jsonl  # an RTL run's answers
```

`roster_set.json` pins seed `891001`, `1,000` traces (`50` per member, `40`
per unknown kind) and the SHA-256. Keep the pin fixed after scoring.

The RTL bench replays the complete set by default. For parallel runs, set
`CLASSIFY_ROSTER_SHARD=index/count` with indices from zero to count minus one.
Each run verifies the full pin and replays every count-th trace starting at
index. Use distinct output directories and `CLASSIFY_ROSTER_RESULTS_JSONL`
paths. Before scoring, check that the combined result IDs match the pinned
set exactly once each. Missing results count as no answer in the scorer.

### The roster scorer

`score_roster` judges each trace three ways, as `roster_protocol.json` fixed
before any result existed:

| verdict | when |
|---|---|
| member | the answer is the trace's own member name |
| family | the answer names a member of the trace's family but not the member (`uart` on MIDI, `i2c` on PS/2): the signal was named, the member was not |
| wrong | the answer names a member of another family |

The scorer accepts the five firmware names and `unknown`. It maps `can` to
`can_2a` for both readings. A family-only match counts as a wrong name under
#869. The family timing includes exact and family-only matches, measured
from the first edge to the commit in µs and bit times. An answer after the
trace ends counts as no answer. The family and member rates describe this
baseline. Testing a roster-capable candidate requires extending the answer
vocabulary to cover all sixteen members.

| file | what |
|---|---|
| `roster.py` | the vocabulary, the generator, the scorer and the command line |
| `roster_protocol.json` | the readings, committed before scoring |
| `roster_set.json` | seed, composition and SHA-256 of the frozen set |
| `../test_classifier_roster.py` | vocabulary, format, pinned hash, encoders against the reference models, scorer hand cases |
| `../test_firmware_classify_roster.py` | every roster trace replayed on the RTL against `rules.classify` (`request-firmware-classify-roster.json`) |
| `roster_tree.py`, `roster_tree.json` | the roster-capable one-step candidate (DR 0038): host model and fitted tree |
| `train_roster_tree.py` | fits and chooses that tree on generator seeds other than `roster-v4`'s; `--check` refits |
| `roster_members.py` | scores answers given in member names |
| `../test_classifier_roster_tree.py` | its node encoding, image, scoring and committed tree |
| `../test_firmware_classify_roster_tree.py` | every roster trace replayed on the RTL against `roster_tree.classify` (`request-firmware-classify-roster-tree.json`) |

### Independent roster replay and peer loads (#891)

The [test-only pin](independent_roster_set.json) fixes 50 traces for each
member and 40 for each unknown kind. [These encoders](independent_traffic.py)
use #864's independent source for UART, SPI, WS2812 and noise. They build
the remaining waveforms directly, including both differential legs of
10BASE-T and USB. Only the vocabulary, composition, trace format and
scoring are shared with `roster-v4`. Neither fitter reads this set. Keep
it out of fitting, threshold choices and model selection.

The labels describe the generated transactions. A 31,250 baud UART signal
alone cannot establish MIDI. Same-family errors still count against the
1% limit. The independent traces cover clean synthetic traffic and explicit
faults. They omit the random channel cuts of `roster-v4`, and cannot
establish accuracy on physical captures.

Run from the repository root with the nominal, unconfirmed 20 ns clock.
Both host models use their committed trees. The independent scorer always
checks the pin first. Its exit status checks data integrity and, with
`--results`, exact RTL agreement. The report grades the classifiers.

```sh
python3 verification/test_independent_roster.py
python3 verification/classifier/independent_roster.py --check
python3 verification/classifier/roster_members.py --check
python3 verification/classifier/two_step.py --check
```

For the [two-step measurements](../records/firmware-classify-two-step/records/),
the stage replay uses the existing classifier bench and a modeled load.
The message repeats after 5 ms idle. Each step has four periods from its
own start. The separate first test still measures actual flash loads
on `roster-v4`. A full unsharded independent replay uses the same request.

```sh
mkdir -p verification/.klt
CLASSIFY_TWO_STEP_SET=independent-roster-v1 \
CLASSIFY_TWO_STEP_RESULTS_JSONL="$PWD/verification/.klt/stages.jsonl" \
  klt functional-verification verification/request-firmware-classify-two-step.json --format json
python3 verification/classifier/independent_roster.py --check --results verification/.klt/stages.jsonl
```

The [peer boots](../records/firmware-passive-peers/records/) use
[a separate layout](../../firmware/flash_layout_passive.json) with the
original supervisor and five-name classifier. Only external inputs and
the flash model supply traffic and programs. UART, CAN and SPI have
variants that defer output enable. The I²C target already waits for its
address. The original CAN image is the idle-high negative control.

```sh
python3 firmware/tools/gen_passive_peers.py --check
python3 verification/test_passive_peer_images.py
mkdir -p verification/.klt/boots
PASSIVE_PEER_DIR="$PWD/verification/.klt/boots" \
  klt functional-verification verification/request-firmware-passive-peers.json --format json
```
