# Work Plan

This roadmap is generated from the current GitHub label state.

<!-- guide:plan-body:start -->
_Generated: 2027-01-01T12:25:36Z (snapshot; compare against live labels)_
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
- **#1132**: I2C Fast mode: lengthen SCL low time to the 1,300 ns minimum (1,280 ns measured) *(held)*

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
- **#898**: [Epic #889] Phase 1: The page around the scene: what it is, why it matters, the results
- **#1081**: Prevent recurrent stale signoff-baseline merges on main via merge.treeChecks and full multi-leaf signoff-baseline re-mint
- **#1140**: Accept a store-held layout where records and checks read a layout over 5 MB from the checkout

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#1075**: Detect the switch back from UART to CAN and finish the two-way handoff (#886)
- **#1091**: Demo plays a recorded run; recognition section and derived figures on the home page *(held)*
- **#1094**: Two-step classifier loaded from flash: better than one step, still fails the test (#891)
- **#1139**: fix(i2c): lengthen Fast-mode controller write SCL low time to >= 1,300 ns (#1132)
- **#1141**: Accept a store-held layout in records, grading and checks (#1140)

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides), and PRs marked `*(draft: not queued)*` are drafts the Champion queue skips.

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
- **#875**: [Epic #863] Phase 3: Demo video and write-up section *(curated)* *(held)*
- **#886**: [Epic #862] Phase 2: Notice when the protocol changes, and let go of the old one *(curated)*
- **#891**: [Epic #888] Phase 1: Two-step identification, so one small classifier does not have to know 15 protocols *(curated)*
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target *(curated)*
- **#898**: [Epic #889] Phase 1: The page around the scene: what it is, why it matters, the results *(curated)*
- **#901**: [Epic #889] Phase 2: Live mode: the site follows the real boards *(curated)* *(held)*
- **#922**: [Epic #909] Phase 3: Results, figures and tables from one script *(curated)* *(held)*
- **#1081**: Prevent recurrent stale signoff-baseline merges on main via merge.treeChecks and full multi-leaf signoff-baseline re-mint *(curated)*
- **#1104**: asm.py crashes on zero-padded decimal .word data *(curated)* *(held)*
- **#1130**: Provide a broker-equipped verification session for assembler evidence on #1104 *(curated)* *(held)*
- **#1132**: I2C Fast mode: lengthen SCL low time to the 1,300 ns minimum (1,280 ns measured) *(curated)* *(held)*
- **#1140**: Accept a store-held layout where records and checks read a layout over 5 MB from the checkout *(curated)*

## Proposed (Architect / Hermit)

- **#1101**: Remove unused browser simulation worker telemetry *(hermit)* *(held)*
- **#1102**: Consolidate reactive bus oscillator scaling and retire the unused percentage constructor *(hermit)* *(held)*
- **#1121**: Reuse the follow-demo simulation's recorded reply lengths *(hermit)*
- **#1122**: Share waveform-to-pin scheduling across classifier RTL benches *(hermit)*
- **#1124**: Remove unused lane-level snapshots from demo playback views *(hermit)*
- **#1125**: Trim unused fields from decoded simulator observations *(hermit)*
- **#1126**: Skip non-byte events when drawing demo byte sprites *(hermit)*
- **#1127**: Copy LargeClassifierModel states with dataclasses.replace in the compression steps *(hermit)*
- **#1131**: Build replay lane waveforms directly in one event pass *(hermit)*
- **#1134**: Define the classifier study’s common ISA proof substeps once *(hermit)*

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
| Important | 12 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 0 |
| In Progress (`loom:building`) | 7 |
| Held, no other bucket | 9 |
| PRs awaiting review | 5 |
| Approved PRs awaiting merge | 0 |
| Curated | 20 |
| Architect / Hermit proposals | 10 |
| Active epics | 5 |
<!-- guide:plan-body:end -->
