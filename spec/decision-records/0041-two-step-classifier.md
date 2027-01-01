# 0041: A two-step classifier loads from flash and still fails the test

Status: **Proposed 2026-12-29.** Not ratified; that takes the two `RATIFY-KEY`
reviews (`docs/ratification-gate.md`). It changes no RTL, no ISA file, no
target-spec value and no reading in
[`roster_protocol.json`](../../verification/classifier/roster_protocol.json),
and makes no target-spec row met.
Date: 2026-12-29; figures corrected 2026-12-31 (see "The load time") and
2027-01-01 (see "The idle gap" and "Scoring the RTL rows")
Numbering: drafted as 0038; renumbered because `main` then used 0038 to 0040.
Issues: #891 (phase 1 of epic #888)
Follows: DR [`0038`](0038-one-step-roster-candidate.md), which admitted a
second step, and DR [`0036`](0036-two-step-identification-roster-set.md).

## The design

* **Step one** runs on Engine 1 from flash slot 1. It names one of five
  families or `unknown`. A family verdict is the byte `0x60` + family index.
* **The hand-over uses `supervisor.asm` unchanged.** It already reads that byte
  as "load slot `0x20` + index into Engine 1". Stopping an engine resets it, so
  the halted step one does not block step two.
* **Step two** names a member of the family or `unknown`.

All six images are `classify_roster.asm`'s code (196 words) with their own tree
(at most 236 words in total). Step one is fitted on family labels and each step
two on what it will hear: the bus from one load after step one's commit
(`train_two_step.py`, the one-step candidate's seeds, never `roster-v4`).

The readings are in
[`two_step_protocol.json`](../../verification/classifier/two_step_protocol.json),
committed (`b596e3341`) before the trees were fitted or scored. The one that
matters most: **the transmitter repeats its message** after 5 ms of idle.
Traffic during the load is lost, so a message sent once cannot be named by
step two.

### The load time

The fit assumed a 52,500-cycle load. In the RTL the load takes 52,485 cycles,
plus one for each set bit of the slot number, plus 0 to 3 cycles until the
supervisor's four-cycle mailbox poll sees the command. The model computes this
for each trace, and the from-flash test requires the exact cycle.

The first replay used one load time per family and left out the poll. That
started step two up to a few cycles off and changed some answers: it gave 68
wrong names where the corrected model and RTL give 63. Trees and readings are
unchanged.

### The idle gap

Until 2027-01-01 the replay returned wires to idle one clock (20 ns) after the
end of a message, so on 319 of the 1,000 traces the gap was 20 ns short of the
5 ms fixed in the readings. With the full gap six commit times move, by at most
1,140 ns, and no answer changes. A refit gives the same trees.

### Scoring the RTL rows

Until 2027-01-01 the scorer kept the last of two rows for one trace, dropped
rows for traces outside the set, and did not hold each step to its own four
periods. It now refuses duplicate, missing and stray rows and stages out of
order, and counts a commit past its step's deadline as no answer. The 1,000
RTL rows contain none of these, so no answer or count changes. The medians
below now average the two middle values, as the one-step scorer does; they were
the lower of the two (total 258,717 cycles).

## Result on `roster-v4`

The [RTL record](../../verification/records/firmware-classify-two-step/records/)
gives the replay of every trace against the host model. In that replay the test
bench loads each image and starts step two at the modelled time. Only nine
traces run from power-up with every image read from flash, and eight of those
load a second step.

| One-step condition (DR 0036) | One step (DR 0038) | Two steps | Verdict |
|---|---|---|---|
| Wrong names at most 1.00 % | 163 / 1,000 | 63 / 1,000 = 6.30 % [4.95, 7.98] | **fails** |
| Each member named exactly on at least 50 % | `spi`, `swd`, `jtag` below | `spi` 18 / 50 below | **fails** |
| Fits 256 words | 236 | 214 to 236 per image | passes |
| Minimum-recognition floor | passes | passes | passes |

| Reading | One step | Two steps |
|---|---|---|
| Known traffic, member named | 596 / 800 | 672 / 800 |
| Known traffic, family named | 656 / 800 | 717 / 800 |
| Unknown traffic named | 49 / 200 | 6 / 200 |

The load row below is therefore the model's distribution, checked to the exact
cycle on those eight loads.

The 6 unknown traces given a name are all USB full-speed. Noise, idle, stuck
and 10BASE-T got none. The 40 idle traces got no answer at all.

`spi` was called `jtag` on 30 of 50 traces. Both are clocked buses on four
wires, and the features (pulse-width histogram, shortest width, wire count,
idle level) do not say which wire does what. This was not tuned away after
scoring.

**Time**, over the 672 known traces whose member is named exactly, in cycles at
the unconfirmed 50 MHz nominal clock, measured from the first edge:

| Part | Median | p95 |
|---|---:|---:|
| Step one | 15,779 | 1,168,041 |
| Load from flash | 52,488 | 52,490 |
| Step two | 202,286 | 922,200 |
| Total | 258,736 (5.17 ms) | 2,002,108 (40.0 ms) |

The one-step candidate's median over exact member names was 0.40 ms. Step two
is slow mostly because it starts mid-message and then waits for 18 edges or
3.58 ms of silence.

## Decision (Proposed)

1. Two steps are better than one on names and much slower. Neither passes
   DR 0036's test, so **no roster classifier is selected** and the images stay
   out of `flash_layout.json`.
2. A later attempt needs a feature that tells wires apart for `spi` against
   `jtag`, fitted on data other than `roster-v4`. The same-family pairs of
   DR 0036 (`uart` with `midi` or `modbus_rtu`) account for 9 of the 63 wrong
   names, so they alone do not explain this failure. Whether any tree on these
   features can stay within ten wrong names was not tested. Changing how those
   pairs are read would need a new record before scoring.

## Not done here

* **Passive peers** (DR 0036 decision 3). No peer program was changed or shown
  to keep `uio_oe[7:4] == 0` until it validates framing. The RTL test leaves the
  peer slots erased, so it shows only that the classifiers never drive the bus.
* **An independent traffic source.** Fit, validation and `roster-v4` share one
  generator, so these figures are probably optimistic.

## Verification

* `python3 verification/test_classifier_two_step.py`
* `python3 verification/classifier/train_two_step.py --check` (refit)
* `python3 firmware/tools/gen_classify_two_step.py --check`
* `python3 verification/classifier/two_step.py --check`
* `verification/request-firmware-classify-two-step.json`
