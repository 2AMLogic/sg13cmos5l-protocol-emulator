---
title: "Compress or Train Small? Fitting a Classifier into 256 Instructions"
working_title_status: provisional
venue: Zenodo preprint, with a post on rjwalters.info (operator, 2026-12-24)
paper_type: empirical
web_search: true
target_length: 8-10 pages excluding references
authors:
  - "Robb Walters (2AM Logic)"
authorship_note: >
  Drafted by AI agents under the author's direction, and the paper says so
  plainly. AI systems are not listed as authors. The author approves the final
  text before it is deposited or posted.
---

# Brief

## The question

A model has to fit in a hard budget of a few hundred instructions. Is it better
to train a large model and compress it, or to train a small one directly?

Two well-known results disagree. Li et al. (2020) find that large Transformers
survive compression better than small ones, and advise training large. Liu et
al. (2018) find that, for structured pruning, training the small network from
scratch does as well or better. Both study models thousands of times larger
than ours. We do not know which way it goes here, and the paper is written to
be worth reading either way.

## The setting

A classifier that names the serial protocol on a wire, running on one engine of
the chip in this repository:
256 words of 16 bits for code and tables together, four 8-bit registers, no
multiplier, and an exact cycle count for every instruction. It decides as edges
arrive, so speed and accuracy trade off against each other.

## Where things live

| What | Where |
|---|---|
| Draft, claims, literature | here |
| Study plan and issues | epic #909 (pilot #910, full study #911, paper #912) |
| Data, code, firmware | this repository, added by those issues |
| What we may claim | [`CLAIMS.md`](CLAIMS.md) |

## Rules for the draft

- `CLAIMS.md` decides what the draft may say. A result enters the text only
  after its row says *supported* and names the committed evidence.
- Missing results stay visibly missing, marked `\open{...}`. Never fill one
  with an estimate.
- The analysis plan (Section 4) is frozen by commit before the full study runs.
  Pilot data are reported as pilot data and are not pooled with it.
- The chip contest's held-out test set (#869) is never used here.
- The paper cites only what has been read. `CLAIMS.md` tracks how far.
- This is open academic work (operator, 2026-12-24). Data, code and results are
  meant to be public. Prior art means papers and open tools; patents are out of
  scope and are not searched or read.
