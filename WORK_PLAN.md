# Work Plan

This roadmap is generated from the current GitHub label state.

<!-- guide:plan-body:start -->
_Generated: 2026-12-28T07:14:26Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

_None._

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

- **#870**: [Epic #862] Phase 3: End to end in simulation: hear CAN, load CAN, acknowledge *(held)*

## Important

`loom:important`; taken before unlabelled work.

- **#872**: [Epic #863] Phase 1: Bench kit: parts, wiring and FPGA tools for two Icepi Zero boards *(held)*
- **#873**: [Epic #863] Phase 2: CAN handshake between two real boards *(held)*
- **#874**: [Epic #863] Phase 2: Protocol-hopping demo: board A switches at random, board B follows *(held)*
- **#875**: [Epic #863] Phase 3: Demo video and write-up section *(held)*
- **#886**: [Epic #862] Phase 2: Notice when the protocol changes, and let go of the old one
- **#891**: [Epic #888] Phase 1: Two-step identification, so one small classifier does not have to know 15 protocols
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target
- **#898**: [Epic #889] Phase 1: The page around the scene: what it is, why it matters, the results
- **#901**: [Epic #889] Phase 2: Live mode: the site follows the real boards *(held)*
- **#902**: [Epic #888] Phase 3: Full roster hopping run in simulation *(held)*
- **#976**: Submission: capstone judge-package reconciliation and 60-second cold-start judge tour *(held)*

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

_None._

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

_None._

## In Progress

Issues currently being built (`loom:building`).

- **#813**: Three flow runners still tell operators to install `klt` "at the exact commit layout/toolchain.json pins" — the pin was removed by #371
- **#886**: [Epic #862] Phase 2: Notice when the protocol changes, and let go of the old one
- **#891**: [Epic #888] Phase 1: Two-step identification, so one small classifier does not have to know 15 protocols
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target
- **#913**: Low-Speed USB receive-only: Engines 0-2 firmware graded by an independent host model on the RTL top (DR 0031 Step 2a)
- **#918**: [Epic #909] Phase 1: The large model, and the steps that compress it
- **#1029**: Drop the per-event sequence counter from RunLogBuilder

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#995**: feat: add Phase 1 large model, compression steps, and rule verifier
- **#1034**: refactor: sort run-log events by captured timestamp alone
- **#1051**: Full-roster set and the one-step classifier result: one classifier cannot name the roster (#891)
- **#1053**: Watch a held protocol, reject it on a name, say so on uo_out, name it again (#886)
- **#1059**: Low-speed USB receive-only on the four-engine ISA: firmware, host model, RTL bench, DR 0034 (Part of #913)
- **#1062**: Connect to SWD targets the way ARM IHI 0031G requires
- **#1063**: Make the project page a full contest entry

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

_None._

## Proposed

Issues carrying `loom:curated`.

- **#329**: T1 item 4: re-run klt lvs against the gate-level reference now that klayout-tools#2941 is closed *(curated)* *(held)*
- **#365**: T1 item 3: apply foundry-cell DRC exception for the SRAM macro once klt releases grading *(curated)* *(held)*
- **#435**: Ratification gate on merge_group: a batched queue group attributes flips to one PR's reviews *(curated)* *(held)*
- **#509**: Retire the SRAM blackbox source workaround in the two klt synthesis recipes *(curated)* *(held)*
- **#530**: Program storage: measured silicon load/readback at a recorded clock (characterization row 6 evidence half) *(curated)* *(held)*
- **#813**: Three flow runners still tell operators to install `klt` "at the exact commit layout/toolchain.json pins" — the pin was removed by #371 *(curated)*
- **#870**: [Epic #862] Phase 3: End to end in simulation: hear CAN, load CAN, acknowledge *(curated)* *(held)*
- **#872**: [Epic #863] Phase 1: Bench kit: parts, wiring and FPGA tools for two Icepi Zero boards *(curated)* *(held)*
- **#886**: [Epic #862] Phase 2: Notice when the protocol changes, and let go of the old one *(curated)*
- **#891**: [Epic #888] Phase 1: Two-step identification, so one small classifier does not have to know 15 protocols *(curated)*
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target *(curated)*
- **#898**: [Epic #889] Phase 1: The page around the scene: what it is, why it matters, the results *(curated)*
- **#899**: [Epic #889] Phase 2: Stretch: run the real chip design in the browser *(curated)* *(held)*
- **#901**: [Epic #889] Phase 2: Live mode: the site follows the real boards *(curated)* *(held)*
- **#902**: [Epic #888] Phase 3: Full roster hopping run in simulation *(curated)* *(held)*
- **#910**: [Epic #909] Phase 1: Pilot: is there any effect at our size? *(curated)* *(held)*
- **#911**: [Epic #909] Phase 2: Full comparison across budgets, with ablations *(curated)* *(held)*
- **#913**: Low-Speed USB receive-only: Engines 0-2 firmware graded by an independent host model on the RTL top (DR 0031 Step 2a) *(curated)*
- **#918**: [Epic #909] Phase 1: The large model, and the steps that compress it *(curated)*
- **#921**: [Epic #909] Phase 2: Freeze the analysis plan before the full run *(curated)* *(held)*
- **#922**: [Epic #909] Phase 3: Results, figures and tables from one script *(curated)* *(held)*
- **#1060**: SWD host transactions skip the DPIDR read, debug power-up and access size that real targets need *(curated)* *(held)*

## Proposed (Architect / Hermit)

- **#1023**: Remove the duplicate 10BASE-T generator check from the lint manifest *(hermit)* *(held)*
- **#1024**: Remove the demo run log’s unused board attribution helper *(hermit)* *(held)*
- **#1025**: Reuse the demo timeline view while playback is paused *(hermit)* *(held)*
- **#1033**: Remove unused protocol and score collections from the demo timeline *(hermit)* *(held)*
- **#1038**: Remove the SPI controller’s unused MISO history reader and timestamp *(hermit)* *(held)*
- **#1041**: Remove unused classifier waveform and bytes forwarding methods from RecordedTrace *(hermit)* *(held)*
- **#1056**: Stop retaining completed virtual-bus tasks in DiscreteEventSim *(hermit)* *(held)*

## Epics

- **#862**: Epic: identify an unknown bus, then become its peer
- **#863**: Epic: two-board hardware demo
- **#888**: Epic: hop between every protocol we support
- **#889**: Epic: a demo site that shows the chip thinking
- **#909**: Epic: study - train large and compress, or train small?

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 0 |
| Very important | 1 |
| Important | 11 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 0 |
| In Progress (`loom:building`) | 7 |
| Held, no other bucket | 9 |
| PRs awaiting review | 7 |
| Approved PRs awaiting merge | 0 |
| Curated | 22 |
| Architect / Hermit proposals | 7 |
| Active epics | 5 |
<!-- guide:plan-body:end -->
