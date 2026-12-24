# Second task: how it is chosen

Status: **committed before the candidate list** (issue #920, epic #909).
This file is written first and committed on its own. The candidates and the
choice come in a later commit ([`CANDIDATES.md`](CANDIDATES.md)), scored
against what is written here and nothing else.

## What the second task is for

The study asks whether it is better to train a large model and compress it,
or to train a small one directly, when the model must fit in a few hundred
instruction words (claim 1 of `papers/compress-or-train-small/CLAIMS.md`).
Its first task names the serial protocol on a wire. One task cannot carry a
general claim, so claim 5 repeats the comparison on a task that has nothing
to do with protocols. The second task has to make the comparison possible
on a small machine, and the choice has to be made before any result exists,
otherwise the task could be picked for flattering the study.

## Procedure

1. **Commit A.** This file: the criteria, the splitting rules and the rule
   that picks one winner.
2. **Commit B.** [`CANDIDATES.md`](CANDIDATES.md): three or four candidates,
   each scored against each criterion, and the choice.
3. **Commit C.** The importer for the chosen task, its committed SHA-256 and
   the split format.

Until the choice is committed:

- A candidate is scored only from what its source publishes: the
  description, the variable or file list, and the licence. Each is read on
  the date recorded in `CANDIDATES.md`.
- No arm of the study runs on any candidate, and neither does any stand-in
  for an arm: no score table, tree, nearest neighbour or other model, however
  simple.
- Published accuracies are not used to rank candidates. No criterion below
  has a term for them.
- A candidate's data is not downloaded to be measured. The chosen archive is
  downloaded only after the choice is committed, to pin its checksum.

After commit B this file is not edited. If something in it turns out to be
wrong, a dated note is appended that says what and why, and the candidate
scores are re-read against the note in a new commit.

## Criteria

A candidate **passes** only if every criterion passes. Each is binary.

| # | Criterion | Passes when |
|---|---|---|
| C1 | Unrelated to protocols | The labels are not names of serial protocols, bus types or pin-signal families, and the data are not captures of digital bus lines. |
| C2 | Licence and access | The dataset's own page names a licence that lets anyone download, use, share and adapt the data for any purpose, with at most attribution, and the download is a direct link that needs no account, registration or personal agreement. |
| C3 | A prefix can be enough | Samples are ordered in time at a fixed rate, there is one label per sequence, the label says what happens over the whole sequence, and the description gives a reason to expect that a prefix already shows it. |
| C4 | Fits the machine | After the fixed rules below: at most **4 channels**, at most **8 classes**, and every sequence between **32 and 256 samples** long. |
| C5 | Enough data | At least **2,000** independent sequences for training, **400** for validation and **1,000** for test, from at least **10** groups. |
| C6 | Can be split without leakage | The source records, for every sequence or recording, which subject, device or session produced it. |

### C1: unrelated to protocols

The first task is protocol, bus and pin-signal recognition. The second task
must not be any of those, or claim 5 would repeat claim 1.

### C2: licence and access

The licence must be stated for that dataset, at its source, and not only for
the collection it sits in. A licence that forbids commercial use, a licence
on request, credentialed access and an unstated licence all fail. This is
open academic work and the data are meant to be public, so a stranger has to
be able to repeat the study from the source alone. The record for each
candidate gives the licence name, the URL where it is stated, the date read,
and whether the data may be redistributed (it matters for the archive in
#923).

### C3: a prefix can be enough

The study's measure combines errors with time to decision, so the model must
be allowed to answer after any prefix. That needs the label to describe the
whole sequence and not only its ending, and it needs a reason, taken from the
description of the data, to believe the first part of a sequence already
differs between classes. A source that labels every timestamp of a
continuous stream fails: the sequences would be cut by us, and their length
and overlap would be choices made after seeing the candidates.

### C4: fits the machine

One engine has 256 words of 16 bits for code and tables together, four 8-bit
registers, no multiplier and no data memory ([DR 0001](../../../spec/decision-records/0001-isa.md)).
The numbers come from that:

- **At most 4 channels.** `IN` reads one 8-bit port and there are two input
  ports, so one sample can bring 16 bits. With each channel reduced to 16
  levels (4 bits), that is 4 channels.
- **At most 8 classes.** The paper's direct method adds one small integer per
  sample from a table with an entry for each class, channel and level. At
  the coarsest quantisation the study will use, 8 levels, such a table for
  8 classes and 4 channels is 256 bytes, two entries to a word: 128 words,
  half of the memory, leaving the other half for code.
- **32 to 256 samples.** A sequence of at least 32 samples lets a model
  answer after a quarter of it and still have 8 samples to work with. At
  most 256 because the sample index has to sit in one of the four 8-bit
  registers. A class score that moves by one per sample can also overflow an
  8-bit register inside 256 samples; keeping sums in range is a problem for
  the methods, and one the study should see them solve.

Two fixed rules are applied before the count, and only these:

- **Channels.** If the source has more than 4 channels, the first group of
  channels that the source's own description names as one sensor is taken,
  in the source's order. That group must have 4 channels or fewer.
- **Classes.** Classes the source marks as transitional or as "other" are
  dropped before counting.

Channels, classes and sequences are never chosen by looking at results. The
importer does not cut or pad a sequence.

### C5: enough data

Counts are of independent sequences, by split, after the splitting rules
below.

- **Test: 1,000.** The study compares two arms on the same sequences. With
  1,000 sequences, a difference of 3 percentage points in error rate is
  detected with 80 % power at the 5 % level when 10 % of sequences give the
  arms different answers: (1.96 + 0.84)² × 0.10 / 0.03² ≈ 871. More seeds do
  not help here, because every seed is scored on the same test sequences.
- **Validation: 400.** It chooses between tuning trials, where the
  differences are larger. 400 detects 5 points under the same assumptions:
  (1.96 + 0.84)² × 0.10 / 0.05² ≈ 314.
- **Training: 2,000.** Twice the test minimum. The direct model and the
  large one are both trained on it, and a ceiling found on too little data
  would be a ceiling of the data.
- **10 groups.** So that test and validation can hold at least 3 groups
  each and training at least 4, under the splitting rules.

### C6: no leakage

Windows cut from one recording resemble each other. If windows from one
subject, device or session appear in two splits, a model can be right on
test data for the wrong reason. The source must therefore record the group
each sequence came from. A source that says how many subjects there were but
not which subject gave which sequence fails. The first task's rule is the
same: captures are split by source device, never by file.

## Splitting rules

The importer follows these, so that C5 and C6 mean the same thing for every
candidate.

- **S1.** A split is group-disjoint. A group appears in exactly one split,
  and so does every sequence.
- **S2.** If the source itself holds groups out, those groups are the test
  split. Otherwise a seeded draw takes 30 % of the groups, rounded up and at
  least 3, for test.
- **S3.** Of the remaining groups, validation takes 20 %, rounded up and at
  least 3. The rest train.
- **S4.** Where the source's windows overlap in time, only windows that
  share no samples with another kept window are kept. Sequences in a split
  are then independent in time as well as by group.
- **S5.** Values are reduced to levels by one linear map per channel, fitted
  on the training split alone and clipped at its ends. The map is written
  into the split record.
- **S6.** The same seed gives the same splits, byte for byte. The fetched
  archive is checked against a committed SHA-256 and a mismatch stops the
  import.

## Choosing one winner

If exactly one candidate passes, it is chosen. If several pass, they are
compared in this order and the first difference decides:

1. The most groups recorded by the source. A test split built from more
   groups depends less on any one of them.
2. The fewest classes, after dropping transitional ones. Smaller tables
   leave more of the 256 words for code.
3. The fewest channels in the group taken under C4.
4. The lowest repository identifier. This last step is arbitrary, and is
   there so that the outcome never depends on the author's preference.

If no candidate passes, that is recorded as a finding and the criteria are
reconsidered in a new issue, not by editing this file.

## Amendment note, 2026-12-24

Written after the choice was committed (`4f8520df5`), when the chosen
archive was downloaded to pin its checksum. The text above is unchanged.

### Licence

The archive's own `README.txt` carries terms that differ from the repository
page: "Use of this dataset in publications must be acknowledged by
referencing the following publication" (Anguita, Ghio, Oneto, Parra and
Reyes-Ortiz, *A Public Domain Dataset for Human Activity Recognition Using
Smartphones*, ESANN 2013) and "Any commercial use is prohibited." The page
states CC BY 4.0, which allows any purpose. The archive had not been
downloaded when the candidates were scored, so no score was read from it.

Re-read against this, candidate 1's C2 is **passes for this study, but not
as literally written**. The study is non-commercial and public, and it
cites, so under the stricter of the two statements anyone may still download
the data, repeat the study and share the splits with the same citation.
"For any purpose" does not hold under the stricter statement. The choice
stands with these conditions:

- The importer's record carries both statements and says that the stricter
  applies.
- Anything that redistributes the data or the splits (#923) is
  non-commercial and cites both the paper and the repository DOI.
- If C2 is to mean "any purpose" without exception, no candidate passes:
  the other three fail C2 or fail elsewhere. The criteria are then
  reconsidered in a new issue, not here.

### Channel order

C4 takes "the first group of channels that the source's own description
names as one sensor, in the source's order". The source has two orders.
Its README lists total acceleration, then body acceleration, then angular
velocity. The archive's files sort alphabetically and put body acceleration
first. The importer reads the source's order as the order of its
description, because C4 names the description as what defines the groups.
The channels are therefore the three total-acceleration axes. This reading
is fixed here, before any model has run on the data, and is not changed
afterwards.
