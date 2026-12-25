# Work Plan

This roadmap is generated from the current GitHub label state.

<!-- guide:plan-body:start -->
_Generated: 2026-12-25T15:00:10Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

_None._

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

_None._

## Important

`loom:important`; taken before unlabelled work.

- **#858**: Stretch: feasibility go/no-go for low-speed USB receive and device enumeration in firmware
- **#859**: Firmware: JTAG controller on the existing ISA
- **#869**: [Epic #862] Phase 2: Run the contest and choose the classifier
- **#870**: [Epic #862] Phase 3: End to end in simulation: hear CAN, load CAN, acknowledge *(held)*
- **#872**: [Epic #863] Phase 1: Bench kit: parts, wiring and FPGA tools for two Icepi Zero boards *(held)*
- **#873**: [Epic #863] Phase 2: CAN handshake between two real boards *(held)*
- **#874**: [Epic #863] Phase 2: Protocol-hopping demo: board A switches at random, board B follows *(held)*
- **#875**: [Epic #863] Phase 3: Demo video and write-up section *(held)*
- **#876**: [Epic #863] Phase 2: I²C target firmware, the third protocol for the hopping demo
- **#882**: [Epic #880] Phase 1: Prove a protocol, not only the processor: Lean theorems about shipped firmware
- **#886**: [Epic #862] Phase 2: Notice when the protocol changes, and let go of the old one *(held)*
- **#887**: [Epic #863] Phase 1: Board A: hop between protocols at random, and record the truth
- **#891**: [Epic #888] Phase 1: Two-step identification, so one small classifier does not have to know 15 protocols *(held)*
- **#892**: [Epic #888] Phase 2: Receivers for WS2812, DMX512 and I²S *(held)*
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target
- **#896**: [Epic #889] Phase 1: One log format for simulated and real runs *(held)*
- **#898**: [Epic #889] Phase 1: The page around the scene: what it is, why it matters, the results *(held)*
- **#901**: [Epic #889] Phase 2: Live mode: the site follows the real boards *(held)*
- **#902**: [Epic #888] Phase 3: Full roster hopping run in simulation *(held)*
- **#907**: [Epic #888] Phase 2: I²S receiver firmware
- **#944**: Live host-command supervisor firmware on Engine 0: reconfigure Engines 1-3 at runtime without reset
- **#976**: Submission: capstone judge-package reconciliation and 60-second cold-start judge tour *(held)*
- **#980**: Silicon assurance Track 1 for the 10BASE-T images after #949 (test_silicon_assurance pins the firmware/build inventory)
- **#1005**: main: check_datasheet fails (firmware image count 36 vs 38 after the 10BASE-T move)

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

_None._

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

_None._

## In Progress

Issues currently being built (`loom:building`).

- **#813**: Three flow runners still tell operators to install `klt` "at the exact commit layout/toolchain.json pins" — the pin was removed by #371
- **#858**: Stretch: feasibility go/no-go for low-speed USB receive and device enumeration in firmware
- **#859**: Firmware: JTAG controller on the existing ISA
- **#869**: [Epic #862] Phase 2: Run the contest and choose the classifier
- **#876**: [Epic #863] Phase 2: I²C target firmware, the third protocol for the hopping demo
- **#882**: [Epic #880] Phase 1: Prove a protocol, not only the processor: Lean theorems about shipped firmware
- **#887**: [Epic #863] Phase 1: Board A: hop between protocols at random, and record the truth
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target
- **#906**: [Epic #888] Phase 2: DMX512 receiver firmware
- **#907**: [Epic #888] Phase 2: I²S receiver firmware
- **#918**: [Epic #909] Phase 1: The large model, and the steps that compress it
- **#942**: Remove the obsolete klt envelope input-path normalizer and its self-test
- **#944**: Live host-command supervisor firmware on Engine 0: reconfigure Engines 1-3 at runtime without reset
- **#980**: Silicon assurance Track 1 for the 10BASE-T images after #949 (test_silicon_assurance pins the firmware/build inventory)
- **#1005**: main: check_datasheet fails (firmware image count 36 vs 38 after the 10BASE-T move)
- **#1007**: Finish 1 ps silicon assurance refresh (classify_learned, modbus_client, onewire_device) and record the cell library used (remainder of #982)

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#929**: DR 0031: low-speed USB receive feasibility — cycle budgets and go/no-go (#858)
- **#947**: feat: add Philips I2S stereo receiver firmware and verification
- **#956**: feat: add DMX512 receiver firmware and RTL/SDF verification
- **#957**: feat: add Engine 0 live UART host-command supervisor firmware
- **#972**: feat: add DALI control gear and cycle-locked SWD target firmware
- **#978**: feat: I2C target firmware, reactive controller model and RTL bench (issue #876)
- **#995**: feat: add Phase 1 large model, compression steps, and rule verifier
- **#1003**: feat: complete Layer 9 10BASE-T and passive-listen Lean proofs
- **#1006**: fix: reconcile check_datasheet counts and 10BASE-T catalog entries
- **#1008**: feat: add 60 MHz 10BASE-T lockstep pair to Track 1 SDF assurance
- **#1012**: feat: pin stdcell Verilog SHA-256 and refresh Track 1 SDF to 1 ps
- **#1013**: feat: run held-out RTL classifier contest and record DR 0033
- **#1014**: feat: add Board A random protocol hopper and one-way FPGA lanes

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
- **#858**: Stretch: feasibility go/no-go for low-speed USB receive and device enumeration in firmware *(curated)*
- **#859**: Firmware: JTAG controller on the existing ISA *(curated)*
- **#869**: [Epic #862] Phase 2: Run the contest and choose the classifier *(curated)*
- **#872**: [Epic #863] Phase 1: Bench kit: parts, wiring and FPGA tools for two Icepi Zero boards *(curated)* *(held)*
- **#876**: [Epic #863] Phase 2: I²C target firmware, the third protocol for the hopping demo *(curated)*
- **#882**: [Epic #880] Phase 1: Prove a protocol, not only the processor: Lean theorems about shipped firmware *(curated)*
- **#884**: [Epic #862] Phase 1: Bus simulator: I²C, SPI and WS2812 devices *(curated)* *(held)*
- **#886**: [Epic #862] Phase 2: Notice when the protocol changes, and let go of the old one *(curated)* *(held)*
- **#887**: [Epic #863] Phase 1: Board A: hop between protocols at random, and record the truth *(curated)*
- **#891**: [Epic #888] Phase 1: Two-step identification, so one small classifier does not have to know 15 protocols *(curated)* *(held)*
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target *(curated)*
- **#896**: [Epic #889] Phase 1: One log format for simulated and real runs *(curated)* *(held)*
- **#898**: [Epic #889] Phase 1: The page around the scene: what it is, why it matters, the results *(curated)* *(held)*
- **#899**: [Epic #889] Phase 2: Stretch: run the real chip design in the browser *(curated)* *(held)*
- **#901**: [Epic #889] Phase 2: Live mode: the site follows the real boards *(curated)* *(held)*
- **#902**: [Epic #888] Phase 3: Full roster hopping run in simulation *(curated)* *(held)*
- **#906**: [Epic #888] Phase 2: DMX512 receiver firmware *(curated)*
- **#907**: [Epic #888] Phase 2: I²S receiver firmware *(curated)*
- **#910**: [Epic #909] Phase 1: Pilot: is there any effect at our size? *(curated)* *(held)*
- **#911**: [Epic #909] Phase 2: Full comparison across budgets, with ablations *(curated)* *(held)*
- **#918**: [Epic #909] Phase 1: The large model, and the steps that compress it *(curated)*
- **#921**: [Epic #909] Phase 2: Freeze the analysis plan before the full run *(curated)* *(held)*
- **#922**: [Epic #909] Phase 3: Results, figures and tables from one script *(curated)* *(held)*
- **#928**: Check 10BASE-T transmit against our own Ethernet PHY's receiver *(curated)* *(held)*
- **#944**: Live host-command supervisor firmware on Engine 0: reconfigure Engines 1-3 at runtime without reset *(curated)*
- **#953**: Protocol-hopping roster: record jtag_probe.asm once #941 lands *(curated)* *(held)*
- **#980**: Silicon assurance Track 1 for the 10BASE-T images after #949 (test_silicon_assurance pins the firmware/build inventory) *(curated)*
- **#986**: I2C target: run our controller images against it on a two-chip bus, and commit the ISA-model co-simulation (#876 follow-up) *(curated)* *(held)*
- **#1005**: main: check_datasheet fails (firmware image count 36 vs 38 after the 10BASE-T move) *(curated)*
- **#1007**: Finish 1 ps silicon assurance refresh (classify_learned, modbus_client, onewire_device) and record the cell library used (remainder of #982) *(curated)*

## Proposed (Architect / Hermit)

_None._

## Epics

- **#862**: Epic: identify an unknown bus, then become its peer
- **#863**: Epic: two-board hardware demo
- **#880**: Epic: show the proofs and the logic optimization
- **#888**: Epic: hop between every protocol we support
- **#889**: Epic: a demo site that shows the chip thinking
- **#909**: Epic: study - train large and compress, or train small?

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 0 |
| Very important | 0 |
| Important | 24 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 0 |
| In Progress (`loom:building`) | 16 |
| Held, no other bucket | 10 |
| PRs awaiting review | 13 |
| Approved PRs awaiting merge | 0 |
| Curated | 36 |
| Architect / Hermit proposals | 0 |
| Active epics | 6 |
<!-- guide:plan-body:end -->
