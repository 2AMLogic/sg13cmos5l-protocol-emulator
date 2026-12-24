# The split format

The importer writes four files into one directory: `train.txt`,
`validation.txt`, `test.txt` and `manifest.json`. This is the format the
study harness (#917) reads. It needs only the standard library, and
`importer.read_split(path)` in this directory already reads it, so the
harness can import that function instead of writing another parser.

Nothing here is committed. The files are rebuilt from the committed URL,
SHA-256 and seed, and the directory is in `.gitignore` (DR 0022).

## A split file

ASCII, one header and one sequence per line. The header lines start with
`#`, each `# key value`, and come first:

```
# format second-task-split 1
# task uci-har
# split validation
# seed 20261224
# channels 3 total_acc_x total_acc_y total_acc_z
# levels 16
# classes 6 WALKING WALKING_UPSTAIRS WALKING_DOWNSTAIRS SITTING STANDING LAYING
# columns seq_id group class n samples
```

After them, one line per sequence, sorted by `seq_id`:

```
seq_id group class n v0 v1 v2 ... 
```

| Field | Meaning |
|---|---|
| `seq_id` | Unique over all three files: the source's part and the window's row there, for example `test-00123`. The part is the source's (`train` or `test`), not the study's split: the source's `train` part is divided between the study's `train` and `validation` splits. |
| `group` | The subject who produced the window, as the source numbers it. A group is in exactly one of the three files. |
| `class` | An index into the header's `classes`, starting at 0. |
| `n` | The number of samples. Every sequence of this task has 128. |
| values | `n × channels` levels in time order: all channels of sample 0, then all channels of sample 1, and so on. Each is 0 to `levels − 1`. |

Samples arrive at 50 Hz, so a decision after `k` samples is a decision
after `k / 50` seconds. A model may answer after any prefix; what it does
with the rest is the study's business.

`read_split(path)` returns the header with `format`, `task`, `split`,
`seed`, `levels`, and with `channels` and `classes` as lists, and a list of
`(seq_id, group, class, samples)` in which `samples` is the flat list of
levels. It raises `ValueError` for a line whose count, range or header is
wrong.

## The manifest

`manifest.json` holds what a reader needs to judge the splits without
opening them. It is written with sorted keys, and holds no time and no
local path, so two runs of one seed give the same bytes.

| Key | Holds |
|---|---|
| `format`, `task` | The format above, and `uci-har`. |
| `source` | The name, page, download URL, DOI, archive SHA-256 and size, and both licence statements from `source.json`. |
| `seed`, `levels` | The seed of the group draw and the number of levels per channel. |
| `channels`, `channel_rule` | The channels taken, and the rule that fixed them. |
| `classes` | Class names in the order of `class`. |
| `samples_per_sequence`, `sample_rate_hz` | 128 and 50. |
| `quantiser` | Per channel, the `lo` and `hi` of the linear map (rule S5), fitted on the training split. |
| `windows_read`, `windows_kept` | Per source part, how many windows the source holds and how many survive rule S4. |
| `windows_dropped_as_overlapping` | Per source part, how many windows were dropped for sharing a run of a given length. |
| `splits` | Per split: the file name, the SHA-256 of its text, the number of sequences, the groups, and the sequences per class. |

## What the importer refuses

It writes nothing and exits 1 when:

- the archive does not hash to the SHA-256 in `source.json`;
- the source's files disagree in the number of windows, a value is not a
  number, or a label has no name;
- a group appears in two parts of the source;
- the data break a limit of `CRITERIA.md`: more than 4 channels, more than
  8 classes, a window outside 32 to 256 samples (C4), or fewer than 10
  groups, 2,000 training, 400 validation or 1,000 test sequences (C5).
