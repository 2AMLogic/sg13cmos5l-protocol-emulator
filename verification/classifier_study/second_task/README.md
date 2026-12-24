# The second task

The study in epic #909 compares training a large model and compressing it
with training a small one directly, on a classifier that must fit in a few
hundred instruction words. Its first task names the serial protocol on a
wire. The second task has nothing to do with protocols, so that the result
can be claimed for more than one kind of data. It is **Human Activity
Recognition Using Smartphones** (UCI 240): name the activity, among six,
from 2.56 s of three-axis acceleration at 50 Hz.

## How it was chosen

The order is the point. The task was fixed before any result could exist.

| Commit | Holds |
|---|---|
| `346abb397` | [`CRITERIA.md`](CRITERIA.md): the criteria, the splitting rules, and the rule for one winner. |
| `4f8520df5` | [`CANDIDATES.md`](CANDIDATES.md): four candidates scored against them, and the choice. |
| `cebe7b886` | A dated note on the criteria: the archive's own licence terms, and which channel order C4 means. |
| this commit | `importer.py`, `source.json`, [`FORMAT.md`](FORMAT.md), the self-test, and this file. |

No arm of the study, and no stand-in for one, ran on any candidate before
the choice. No published accuracy was used to rank them.

## Run it

```bash
python3 verification/classifier_study/second_task/importer.py
```

It downloads the archive (61 MB) into `cache/raw/`, checks it against the
SHA-256 in `source.json`, and writes `cache/splits/`. With the archive
already cached it takes about seven seconds. Options:

- `--source-dir DIR`: read an extracted copy of the dataset instead.
- `--seed N`: the seed of the group draw. The default, `20261224`, is the
  one the study uses.
- `--levels Q`: levels per channel. The default is 16.
- `--out DIR`, `--cache DIR`: where the splits and the archive go.

[`FORMAT.md`](FORMAT.md) describes the files. The study harness (#917)
should import `read_split` from `importer.py` rather than parse them again.

## What the default run gives

Two runs from an empty cache, each downloading the archive, gave the same
bytes (2026-12-24):

| Split | Sequences | Subjects | SHA-256 of the split file |
|---|---|---|---|
| train | 2,915 | 16 | `5ccae0ccf812c6923d954f8e48290677730593721abf9f86fab56a1b07386630` |
| validation | 903 | 5 | `d67a40876d201d6eb9c6b5144db8faadc4142a5acbca0f60b3b950b4e0c6cd6c` |
| test | 1,532 | 9 | `be8d6a45b36fae37af3a48cb0ea756a709e80a37a327a9ad6b99520bfd72f9ac` |

`manifest.json` hashes to
`17949d0d60afd952a7234461edb1403eea7d05000f47deef3b859227f2f94023`.
Every count is above the minimum of C5 (2,000, 400 and 1,000 sequences
from at least 10 groups).

- **Test** is the nine subjects the source itself held out. **Validation**
  is five of the other 21, drawn by the seed. **Train** is the other 16.
- Each sequence is 128 samples of `total_acc_x`, `total_acc_y`,
  `total_acc_z`, each sample reduced to 16 levels by a linear map fitted
  on the training split.
- The source's windows overlap by half. Only windows that share no samples
  with another kept window are kept (rule S4), which is why 10,299 windows
  become 5,350 sequences.

## Two things found while building the importer

- **One pair of windows shares a single sample.** Windows of one subject
  usually overlap by 64 samples or not at all. Between two windows of
  subject 17 the second starts at the last sample of the first. The
  importer therefore looks for any shared run, not only for the documented
  half, and drops that window. The manifest counts it under
  `windows_dropped_as_overlapping`.
- **The archive's licence terms are stricter than the repository's.** The
  page says CC BY 4.0. The `README.txt` inside the archive forbids
  commercial use and asks for a citation. The importer records both and
  treats the stricter as the one that applies. See
  [`CANDIDATES.md`](CANDIDATES.md#note-added-2026-12-24) and the amendment
  note in [`CRITERIA.md`](CRITERIA.md).

## Using the data

- The use is non-commercial.
- Cite the repository: Anguita, D., Ghio, A., Oneto, L., Parra, X. and
  Reyes-Ortiz, J. L. *A Public Domain Dataset for Human Activity
  Recognition Using Smartphones*. ESANN 2013, and the dataset's DOI
  `10.24432/C54S4K`.
- Nothing derived from the data is committed (DR 0022). The archive, the
  splits and the cache are in `.gitignore`.

## If the source changes

The importer refuses an archive that does not hash to the committed
SHA-256. That is deliberate: a new archive is new data, and the study's
results belong to the old one. To move on, download the new archive
yourself, compare it with the old (the manifest gives the old hash), write
a dated note in [`CRITERIA.md`](CRITERIA.md) saying what changed and why
the new archive is acceptable, and commit the new hash in `source.json`.
