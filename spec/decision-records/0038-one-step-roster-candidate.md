# 0038: A roster-capable one-step candidate fails the one-step test

Status: **Proposed 2026-12-28.** Not ratified; that takes the two `RATIFY-KEY`
reviews (`docs/ratification-gate.md`). It changes no RTL, no ISA file and no
target-spec value, relaxes no ratified text and no reading fixed in
[`roster_protocol.json`](../../verification/classifier/roster_protocol.json),
and makes no target-spec row met.
Date: 2026-12-28
Numbering: merged as 0037 in PR #1079; renumbered on 2026-12-29 because PR #1089
had used 0037 in the frozen chip source. Records made before that say DR 0037.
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
on seeds 200 to 209 (`train_roster_tree.py`). Selection requires the encoded
tree to emit every member and `unknown` and scores only commits made by the
trace deadline. The unweighted fit lacked JTAG. The selected candidate gives
JTAG fit rows four times the weight and uses a leaf-purity threshold of 0.0.
It meets the minimum-recognition floor on validation, with 1,583 wrong names
and 6,156 exact member names on 10,000 traces. Commit `53482180d` fixed the
refit before the corrected candidate was scored on `roster-v4`.

**What "held out" means here.** `roster-v4` took no part in the fit or the
choice. It does come from the same generator, and the features were designed
knowing the baseline's published `roster-v4` failures. No independent source
exists, so these figures are probably optimistic for real buses. DR 0036
requires an independent source for a classifier trained *on* this set; this
one was not.

## Result on `roster-v4`

The RTL gave the host model's answer and commit time on all 1,000 traces
(see the [RTL replay record](../../verification/records/firmware-classify-roster-tree/records/20261229-140900-444d979.md)).

| One-step condition (DR 0036) | Result | Verdict |
|---|---|---|
| Wrong names at most 1.00 % | 163 / 1,000 = 16.30 % [14.14, 18.72] | **fails** |
| Each member named exactly on at least 50 % | `spi` 15 / 50, `swd` 10 / 50, `jtag` 17 / 50 | **fails** |
| Fits 256 words and matches its host model on the RTL | 236 words, 1,000 / 1,000 | passes |
| Minimum-recognition floor | every family at least 50 %, and every member named at member or family level at least once | passes |

| Reading | Candidate | Five-name baseline (DR 0036) |
|---|---|---|
| Wrong names, all traces | 163 / 1,000 | 380 / 1,000 |
| Known traffic, member named | 596 / 800 | 157 / 800 |
| Known traffic, family named | 656 / 800 | 363 / 800 |
| Unknown traffic named | 49 / 200 | 63 / 200 |

Unknown traffic named, by kind: noise 5 / 40, idle 0 / 40, stuck 3 / 40,
10BASE-T 14 / 40, USB full-speed 27 / 40.

**Time to acceptance**, first edge to mailbox commit, at the unconfirmed
50 MHz nominal clock. Over the 596 exact member names, the median was
403,384.5 ns and the nearest-rank p95 was 24,295,407 ns. NEC IR and DALI
dominate the tail (medians 25.1 ms and 10.3 ms), because the capture waits
for 18 edges or 3.58 ms of silence. Per-member times are in the record.

## Decision (Proposed)

1. **The one-step test fails** on two of its three conditions: the wrong-name
   rate and the 50 % exact-member threshold for `spi`, `swd` and `jtag`.
   Under the committed reading, a second step is admitted.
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
