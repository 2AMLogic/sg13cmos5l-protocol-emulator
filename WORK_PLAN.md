# Work Plan

This roadmap is generated from the current GitHub label state.

<!-- guide:plan-body:start -->
_Generated: 2026-12-26T20:57:45Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

_None._

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

- **#870**: [Epic #862] Phase 3: End to end in simulation: hear CAN, load CAN, acknowledge

## Important

`loom:important`; taken before unlabelled work.

- **#859**: Firmware: JTAG controller on the existing ISA
- **#872**: [Epic #863] Phase 1: Bench kit: parts, wiring and FPGA tools for two Icepi Zero boards *(held)*
- **#873**: [Epic #863] Phase 2: CAN handshake between two real boards *(held)*
- **#874**: [Epic #863] Phase 2: Protocol-hopping demo: board A switches at random, board B follows *(held)*
- **#875**: [Epic #863] Phase 3: Demo video and write-up section *(held)*
- **#886**: [Epic #862] Phase 2: Notice when the protocol changes, and let go of the old one
- **#887**: [Epic #863] Phase 1: Board A: hop between protocols at random, and record the truth
- **#891**: [Epic #888] Phase 1: Two-step identification, so one small classifier does not have to know 15 protocols
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target
- **#896**: [Epic #889] Phase 1: One log format for simulated and real runs *(held)*
- **#898**: [Epic #889] Phase 1: The page around the scene: what it is, why it matters, the results *(held)*
- **#901**: [Epic #889] Phase 2: Live mode: the site follows the real boards *(held)*
- **#902**: [Epic #888] Phase 3: Full roster hopping run in simulation *(held)*
- **#976**: Submission: capstone judge-package reconciliation and 60-second cold-start judge tour *(held)*
- **#980**: Silicon assurance Track 1 for the 10BASE-T images after #949 (test_silicon_assurance pins the firmware/build inventory)
- **#1022**: FPGA bench: multi-host SSH transport, stacked-Pi Pin-8 guard, and dual-pair parallel coordinator

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

- **#886**: [Epic #862] Phase 2: Notice when the protocol changes, and let go of the old one
- **#891**: [Epic #888] Phase 1: Two-step identification, so one small classifier does not have to know 15 protocols
- **#913**: Low-Speed USB receive-only: Engines 0-2 firmware graded by an independent host model on the RTL top (DR 0031 Step 2a)
- **#928**: Check 10BASE-T transmit against our own Ethernet PHY's receiver

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

_None._

## In Progress

Issues currently being built (`loom:building`).

- **#813**: Three flow runners still tell operators to install `klt` "at the exact commit layout/toolchain.json pins" — the pin was removed by #371
- **#859**: Firmware: JTAG controller on the existing ISA
- **#870**: [Epic #862] Phase 3: End to end in simulation: hear CAN, load CAN, acknowledge
- **#887**: [Epic #863] Phase 1: Board A: hop between protocols at random, and record the truth
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target
- **#918**: [Epic #909] Phase 1: The large model, and the steps that compress it
- **#980**: Silicon assurance Track 1 for the 10BASE-T images after #949 (test_silicon_assurance pins the firmware/build inventory)
- **#1020**: main fails record lint: stale provenance hashes on four signoff-baseline leaves
- **#1022**: FPGA bench: multi-host SSH transport, stacked-Pi Pin-8 guard, and dual-pair parallel coordinator
- **#1029**: Drop the per-event sequence counter from RunLogBuilder

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#941**: feat: add IEEE 1149.1 JTAG controller firmware and TAP verification
- **#1008**: feat: add 60 MHz 10BASE-T lockstep pair to Track 1 SDF assurance
- **#1014**: feat: add Board A random protocol hopper and one-way FPGA lanes
- **#1031**: feat: run Icepi bench pairs over guarded SSH connections
- **#1035**: test(e2e): hear CAN, load CAN and acknowledge a retried frame from cold power-up (#870)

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
- **#859**: Firmware: JTAG controller on the existing ISA *(curated)*
- **#870**: [Epic #862] Phase 3: End to end in simulation: hear CAN, load CAN, acknowledge *(curated)*
- **#872**: [Epic #863] Phase 1: Bench kit: parts, wiring and FPGA tools for two Icepi Zero boards *(curated)* *(held)*
- **#886**: [Epic #862] Phase 2: Notice when the protocol changes, and let go of the old one *(curated)*
- **#887**: [Epic #863] Phase 1: Board A: hop between protocols at random, and record the truth *(curated)*
- **#891**: [Epic #888] Phase 1: Two-step identification, so one small classifier does not have to know 15 protocols *(curated)*
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target *(curated)*
- **#896**: [Epic #889] Phase 1: One log format for simulated and real runs *(curated)* *(held)*
- **#898**: [Epic #889] Phase 1: The page around the scene: what it is, why it matters, the results *(curated)* *(held)*
- **#899**: [Epic #889] Phase 2: Stretch: run the real chip design in the browser *(curated)* *(held)*
- **#901**: [Epic #889] Phase 2: Live mode: the site follows the real boards *(curated)* *(held)*
- **#902**: [Epic #888] Phase 3: Full roster hopping run in simulation *(curated)* *(held)*
- **#910**: [Epic #909] Phase 1: Pilot: is there any effect at our size? *(curated)* *(held)*
- **#911**: [Epic #909] Phase 2: Full comparison across budgets, with ablations *(curated)* *(held)*
- **#913**: Low-Speed USB receive-only: Engines 0-2 firmware graded by an independent host model on the RTL top (DR 0031 Step 2a) *(curated)*
- **#918**: [Epic #909] Phase 1: The large model, and the steps that compress it *(curated)*
- **#921**: [Epic #909] Phase 2: Freeze the analysis plan before the full run *(curated)* *(held)*
- **#922**: [Epic #909] Phase 3: Results, figures and tables from one script *(curated)* *(held)*
- **#928**: Check 10BASE-T transmit against our own Ethernet PHY's receiver *(curated)*
- **#953**: Protocol-hopping roster: record jtag_probe.asm once #941 lands *(curated)* *(held)*
- **#980**: Silicon assurance Track 1 for the 10BASE-T images after #949 (test_silicon_assurance pins the firmware/build inventory) *(curated)*
- **#1020**: main fails record lint: stale provenance hashes on four signoff-baseline leaves *(curated)*
- **#1022**: FPGA bench: multi-host SSH transport, stacked-Pi Pin-8 guard, and dual-pair parallel coordinator *(curated)*

## Proposed (Architect / Hermit)

- **#1023**: Remove the duplicate 10BASE-T generator check from the lint manifest *(hermit)* *(held)*
- **#1024**: Remove the demo run log’s unused board attribution helper *(hermit)* *(held)*
- **#1025**: Reuse the demo timeline view while playback is paused *(hermit)* *(held)*
- **#1033**: Remove unused protocol and score collections from the demo timeline *(hermit)* *(held)*
- **#1038**: Remove the SPI controller’s unused MISO history reader and timestamp *(hermit)* *(held)*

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
| Important | 16 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 4 |
| In Progress (`loom:building`) | 10 |
| Held, no other bucket | 9 |
| PRs awaiting review | 5 |
| Approved PRs awaiting merge | 0 |
| Curated | 29 |
| Architect / Hermit proposals | 5 |
| Active epics | 5 |
<!-- guide:plan-body:end -->
