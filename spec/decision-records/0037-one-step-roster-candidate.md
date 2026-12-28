# 0037: A roster-capable one-step candidate fails the one-step test

Status: **Proposed 2026-12-28.** Not ratified; that takes the two `RATIFY-KEY`
reviews (`docs/ratification-gate.md`). It changes no RTL, no ISA file and no
target-spec value, relaxes no ratified text and no reading fixed in
[`roster_protocol.json`](../../verification/classifier/roster_protocol.json),
and makes no target-spec row met.
Date: 2026-12-28
Issues: #891 (phase 1 of epic #888)
Follows: DR [`0036`](0036-two-step-identification-roster-set.md), decision 1,
which asked for this candidate before the choice between one step and two.

## The candidate

`firmware/asm/roster/classify_roster.asm` (236 words) can answer all sixteen
roster members and `unknown`. It has three parts.

* **Capture.** `classify_rules.asm`'s poll loop and glitch filter. It has no
  time-out before the 8th edge and a 3.58 ms silence limit after it, instead
  of about 84 µs, so slow protocols reach the classifier.
* **Features.** An 8-bin histogram of pulse widths relative to the shortest,
  the shortest width, the number of wires that moved, and whether any of them
  started high.
* **Tree.** One program word per node, walked by an interpreter. 196 words
  are code, which leaves 40 words for the tree.

The tree is fitted on `roster.py`'s generator at seeds 100 to 139 and chosen
on seeds 200 to 209 (`train_roster_tree.py`). The choice rule is in that
script: among trees meeting the minimum-recognition floor, fewest wrong names.
The model was committed (`bc7874629`) before it was scored on `roster-v4`.
The later change to the host model corrected commit times by one cycle and
changed no tree and no capture rule.

**What "held out" means here.** `roster-v4` took no part in the fit or the
choice. It does come from the same generator, and the features were designed
knowing the baseline's published `roster-v4` failures. No independent source
exists, so these figures are probably optimistic for real buses. DR 0036
requires an independent source for a classifier trained *on* this set; this
one was not.

## Result on `roster-v4`

The RTL gave the host model's answer and commit time on all 1,000 traces
(see the `firmware-classify-roster-tree` record).

| One-step condition (DR 0036) | Result | Verdict |
|---|---|---|
| Wrong names at most 1.00 % | 134 / 1,000 = 13.40 % [11.43, 15.65] | **fails** |
| Each member named exactly on at least 50 % | `swd` 14 / 50, `jtag` 0 / 50; the other 14 pass | **fails** |
| Fits 256 words and matches its host model on the RTL | 236 words, 1,000 / 1,000 | passes |
| Minimum-recognition floor | every family at least 50 %, every member at least once | passes |

| Reading | Candidate | Five-name baseline (DR 0036) |
|---|---|---|
| Wrong names, all traces | 134 / 1,000 | 380 / 1,000 |
| Known traffic, member named | 585 / 800 | 157 / 800 |
| Known traffic, family named | 644 / 800 | 363 / 800 |
| Unknown traffic named | 33 / 200 | 63 / 200 |

Unknown traffic named, by kind: noise 4 / 40, idle 0 / 40, stuck 2 / 40,
10BASE-T 7 / 40, USB full-speed 20 / 40.

**Time to acceptance**, first edge to mailbox commit, at the unconfirmed
50 MHz nominal clock. Over the 585 exact member names: median 399,964 ns,
nearest-rank p95 24,294,847 ns. NEC IR and DALI dominate the tail (medians
25.1 ms and 10.3 ms), because the capture waits for 18 edges or 3.58 ms of
silence. Per-member times are in the record.

## Decision (Proposed)

1. **The one-step test fails** on two of its three conditions: the wrong-name
   rate, and the 50 % floor for `swd` and `jtag`. Cutting those two members
   does not repair the first: the other 900 traces still hold 113 wrong
   names. Under the committed reading, a second step is admitted.
2. **This is one candidate, not a proof.** It does not show that no 256-word
   classifier can pass. A later one-step candidate that passes would reopen
   the choice.
3. **The second step is not expected to meet 1.00 % by itself.** It reads the
   same wire, so the pairs DR 0036 lists stay alike by pulse shape, and a
   same-family wrong member still counts. Its design should settle this
   before it is scored.
4. **Do not load this candidate as the flash classifier.** Its bytes are flash
   slot numbers, so `supervisor.asm` would load peers for ten members, on an
   answer that is wrong more than one time in ten, and DR 0036 decision 3
   (peers stay passive until they validate framing) is not yet tested.
   `dmx512`, `i2s`, `nec_ir`, `jtag` and `usb_ls` use slot numbers past the
   layout, where the CRC check of erased flash leaves the engine stopped.

## Not done here

The second step, its flash slots and the post-load RTL test, the two-step
time, the passive-peer test, and an independent source remain under #891.

## Verification

* `python3 verification/test_classifier_roster_tree.py`
* `python3 verification/classifier/train_roster_tree.py --check` (refit)
* `python3 firmware/tools/gen_classify_roster.py --check`
* `python3 verification/classifier/roster_members.py --check`
* `verification/request-firmware-classify-roster-tree.json`
