# Work Plan

This roadmap is generated from the current GitHub label state.

<!-- guide:plan-body:start -->
_Generated: 2026-12-24T13:17:34Z (snapshot; compare against live labels)_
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
- **#865**: [Epic #862] Phase 1: Pin map and flash layout that leave the unknown bus free
- **#866**: [Epic #862] Phase 1: Supervisor firmware: load a program from flash into a stopped engine and start it *(held)*
- **#867**: [Epic #862] Phase 2: Rules-based classifier (flow chart)
- **#868**: [Epic #862] Phase 2: Learned classifier small enough for one engine
- **#869**: [Epic #862] Phase 2: Run the contest and choose the classifier *(held)*
- **#870**: [Epic #862] Phase 3: End to end in simulation: hear CAN, load CAN, acknowledge *(held)*
- **#871**: [Epic #863] Phase 1: Two chips in one simulation, with different clocks, completing a CAN handshake
- **#872**: [Epic #863] Phase 1: Bench kit: parts, wiring and FPGA tools for two Icepi Zero boards *(held)*
- **#873**: [Epic #863] Phase 2: CAN handshake between two real boards *(held)*
- **#874**: [Epic #863] Phase 2: Protocol-hopping demo: board A switches at random, board B follows *(held)*
- **#875**: [Epic #863] Phase 3: Demo video and write-up section *(held)*
- **#876**: [Epic #863] Phase 2: I²C target firmware, the third protocol for the hopping demo *(held)*
- **#877**: 10BASE-T transmit: run both images on the routed netlist
- **#878**: [Epic #862] Phase 1: Real-world captures as training data and a final exam
- **#882**: [Epic #880] Phase 1: Prove a protocol, not only the processor: Lean theorems about shipped firmware
- **#883**: [Epic #880] Phase 1: Logic optimization study: how small can this design get, with proof it is unchanged?
- **#885**: [Epic #862] Phase 1: Protocol images that hold a conversation: UART echo and CAN listener *(held)*
- **#886**: [Epic #862] Phase 2: Notice when the protocol changes, and let go of the old one *(held)*
- **#887**: [Epic #863] Phase 1: Board A: hop between protocols at random, and record the truth *(held)*
- **#891**: [Epic #888] Phase 1: Two-step identification, so one small classifier does not have to know 15 protocols *(held)*
- **#892**: [Epic #888] Phase 2: Receivers for WS2812, DMX512 and I²S *(held)*
- **#893**: [Epic #888] Phase 2: SPI device and Modbus client *(held)*
- **#894**: [Epic #888] Phase 2: PS/2 host and 1-Wire device *(held)*
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target
- **#896**: [Epic #889] Phase 1: One log format for simulated and real runs
- **#897**: [Epic #889] Phase 1: The main scene: two chips, live wires, and an engine being reprogrammed (three.js)
- **#898**: [Epic #889] Phase 1: The page around the scene: what it is, why it matters, the results *(held)*
- **#901**: [Epic #889] Phase 2: Live mode: the site follows the real boards *(held)*
- **#902**: [Epic #888] Phase 3: Full roster hopping run in simulation *(held)*
- **#903**: [Epic #888] Phase 2: PS/2 host firmware, a conversation with our device image
- **#905**: [Epic #888] Phase 2: WS2812 receiver firmware
- **#907**: [Epic #888] Phase 2: I²S receiver firmware
- **#944**: Live host-command supervisor firmware on Engine 0: reconfigure Engines 1-3 at runtime without reset
- **#945**: Decision record and architecture section: control-plane silicon reuse trade-offs and deferred v2 out-of-band loader
- **#960**: main is red: stale signoff-baseline provenance hashes fail record lint and the signoff re-run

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
- **#865**: [Epic #862] Phase 1: Pin map and flash layout that leave the unknown bus free
- **#867**: [Epic #862] Phase 2: Rules-based classifier (flow chart)
- **#868**: [Epic #862] Phase 2: Learned classifier small enough for one engine
- **#871**: [Epic #863] Phase 1: Two chips in one simulation, with different clocks, completing a CAN handshake
- **#877**: 10BASE-T transmit: run both images on the routed netlist
- **#878**: [Epic #862] Phase 1: Real-world captures as training data and a final exam
- **#882**: [Epic #880] Phase 1: Prove a protocol, not only the processor: Lean theorems about shipped firmware
- **#883**: [Epic #880] Phase 1: Logic optimization study: how small can this design get, with proof it is unchanged?
- **#884**: [Epic #862] Phase 1: Bus simulator: I²C, SPI and WS2812 devices
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target
- **#896**: [Epic #889] Phase 1: One log format for simulated and real runs
- **#897**: [Epic #889] Phase 1: The main scene: two chips, live wires, and an engine being reprogrammed (three.js)
- **#903**: [Epic #888] Phase 2: PS/2 host firmware, a conversation with our device image
- **#904**: [Epic #888] Phase 2: 1-Wire DS18B20 device firmware, a conversation with our controller image
- **#905**: [Epic #888] Phase 2: WS2812 receiver firmware
- **#906**: [Epic #888] Phase 2: DMX512 receiver firmware
- **#907**: [Epic #888] Phase 2: I²S receiver firmware
- **#916**: [Epic #909] Phase 1: Read the sources in full, and search for earlier work
- **#917**: [Epic #909] Phase 1: Study harness: train, count the real size, and score every method the same way
- **#920**: [Epic #909] Phase 1: Choose the second task
- **#924**: README/ROADMAP: name the flow behind the cell count, fix the I²C _poll pointer, and stop calling 35 RTL runs SDF
- **#927**: docs/submission: D1 and D3 rows cite README content that the rewrite removed
- **#942**: Remove the obsolete klt envelope input-path normalizer and its self-test
- **#944**: Live host-command supervisor firmware on Engine 0: reconfigure Engines 1-3 at runtime without reset
- **#945**: Decision record and architecture section: control-plane silicon reuse trade-offs and deferred v2 out-of-band loader
- **#960**: main is red: stale signoff-baseline provenance hashes fail record lint and the signoff re-run

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#929**: DR 0031: low-speed USB receive feasibility — cycle budgets and go/no-go (#858)
- **#930**: DR 0030: emulator pin map and flash layout, mkflash --layout, checker emulator-map layer (#865)
- **#931**: feat: add WS2812 receiver firmware and RTL/SDF verification
- **#934**: docs: link the sign-off gds run from the README and fix the tracker's README citations
- **#938**: study: choose the second task (UCI HAR) and add its importer (#920)
- **#939**: verification: two CAN nodes on one simulated bus, each on its own clock (issue #871)
- **#941**: feat: add IEEE 1149.1 JTAG controller firmware and TAP verification
- **#943**: feat: add logic optimization study and Z3 equivalence proof
- **#947**: feat: add Philips I2S stereo receiver firmware and verification
- **#948**: feat: add PS/2 host firmware and two-chip device conversation bench
- **#951**: docs: record control-plane silicon-reuse trade-offs and v2 loader
- **#955**: formal: Layer 9 firmware timing spine, part 1 (eth_10bt_p chunk theorems + image cross-check)
- **#956**: feat: add DMX512 receiver firmware and RTL/SDF verification
- **#957**: feat: add Engine 0 live UART host-command supervisor firmware
- **#958**: eth-10bt: run both 10BASE-T images on the routed netlist with SDF (#877)
- **#959**: feat: add reactive I2C, SPI, and WS2812 bus simulator devices
- **#961**: docs: name the flow behind the README cell count, fix the I2C _poll pointer, and stop calling 35 RTL runs SDF
- **#962**: feat: add classifier study harness, word counter, and ISA checker
- **#963**: feat: add sigrok-dumps capture importer and final-exam split
- **#966**: feat: add 1-Wire DS18B20 device firmware and two-chip bench
- **#967**: chore(signoff): re-mint the T1 baseline on merged main, superseding three stale leaves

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
- **#865**: [Epic #862] Phase 1: Pin map and flash layout that leave the unknown bus free *(curated)*
- **#866**: [Epic #862] Phase 1: Supervisor firmware: load a program from flash into a stopped engine and start it *(curated)* *(held)*
- **#867**: [Epic #862] Phase 2: Rules-based classifier (flow chart) *(curated)*
- **#868**: [Epic #862] Phase 2: Learned classifier small enough for one engine *(curated)*
- **#869**: [Epic #862] Phase 2: Run the contest and choose the classifier *(curated)* *(held)*
- **#871**: [Epic #863] Phase 1: Two chips in one simulation, with different clocks, completing a CAN handshake *(curated)*
- **#872**: [Epic #863] Phase 1: Bench kit: parts, wiring and FPGA tools for two Icepi Zero boards *(curated)* *(held)*
- **#877**: 10BASE-T transmit: run both images on the routed netlist *(curated)*
- **#878**: [Epic #862] Phase 1: Real-world captures as training data and a final exam *(curated)*
- **#882**: [Epic #880] Phase 1: Prove a protocol, not only the processor: Lean theorems about shipped firmware *(curated)*
- **#883**: [Epic #880] Phase 1: Logic optimization study: how small can this design get, with proof it is unchanged? *(curated)*
- **#884**: [Epic #862] Phase 1: Bus simulator: I²C, SPI and WS2812 devices *(curated)*
- **#885**: [Epic #862] Phase 1: Protocol images that hold a conversation: UART echo and CAN listener *(curated)* *(held)*
- **#886**: [Epic #862] Phase 2: Notice when the protocol changes, and let go of the old one *(curated)* *(held)*
- **#887**: [Epic #863] Phase 1: Board A: hop between protocols at random, and record the truth *(curated)* *(held)*
- **#891**: [Epic #888] Phase 1: Two-step identification, so one small classifier does not have to know 15 protocols *(curated)* *(held)*
- **#893**: [Epic #888] Phase 2: SPI device and Modbus client *(curated)* *(held)*
- **#895**: [Epic #888] Phase 2: DALI control gear and SWD target *(curated)*
- **#896**: [Epic #889] Phase 1: One log format for simulated and real runs *(curated)*
- **#897**: [Epic #889] Phase 1: The main scene: two chips, live wires, and an engine being reprogrammed (three.js) *(curated)*
- **#898**: [Epic #889] Phase 1: The page around the scene: what it is, why it matters, the results *(curated)* *(held)*
- **#899**: [Epic #889] Phase 2: Stretch: run the real chip design in the browser *(curated)* *(held)*
- **#901**: [Epic #889] Phase 2: Live mode: the site follows the real boards *(curated)* *(held)*
- **#902**: [Epic #888] Phase 3: Full roster hopping run in simulation *(curated)* *(held)*
- **#903**: [Epic #888] Phase 2: PS/2 host firmware, a conversation with our device image *(curated)*
- **#904**: [Epic #888] Phase 2: 1-Wire DS18B20 device firmware, a conversation with our controller image *(curated)*
- **#905**: [Epic #888] Phase 2: WS2812 receiver firmware *(curated)*
- **#906**: [Epic #888] Phase 2: DMX512 receiver firmware *(curated)*
- **#907**: [Epic #888] Phase 2: I²S receiver firmware *(curated)*
- **#910**: [Epic #909] Phase 1: Pilot: is there any effect at our size? *(curated)* *(held)*
- **#911**: [Epic #909] Phase 2: Full comparison across budgets, with ablations *(curated)* *(held)*
- **#916**: [Epic #909] Phase 1: Read the sources in full, and search for earlier work *(curated)*
- **#917**: [Epic #909] Phase 1: Study harness: train, count the real size, and score every method the same way *(curated)*
- **#918**: [Epic #909] Phase 1: The large model, and the steps that compress it *(curated)* *(held)*
- **#920**: [Epic #909] Phase 1: Choose the second task *(curated)*
- **#921**: [Epic #909] Phase 2: Freeze the analysis plan before the full run *(curated)* *(held)*
- **#922**: [Epic #909] Phase 3: Results, figures and tables from one script *(curated)* *(held)*
- **#924**: README/ROADMAP: name the flow behind the cell count, fix the I²C _poll pointer, and stop calling 35 RTL runs SDF *(curated)*
- **#927**: docs/submission: D1 and D3 rows cite README content that the rewrite removed *(curated)*
- **#928**: Check 10BASE-T transmit against our own Ethernet PHY's receiver *(curated)* *(held)*
- **#944**: Live host-command supervisor firmware on Engine 0: reconfigure Engines 1-3 at runtime without reset *(curated)*
- **#945**: Decision record and architecture section: control-plane silicon reuse trade-offs and deferred v2 out-of-band loader *(curated)*
- **#949**: Move the 10BASE-T images to firmware/asm/ with a DR 0010 pin-role profile *(curated)* *(held)*
- **#953**: Protocol-hopping roster: record jtag_probe.asm once #941 lands *(curated)* *(held)*
- **#960**: main is red: stale signoff-baseline provenance hashes fail record lint and the signoff re-run *(curated)*

## Proposed (Architect / Hermit)

- **#954**: Retire the executed batch-2 worksheet checks from the ratification lint, keeping the RTL-citation check *(hermit)* *(held)*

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
| Important | 37 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 0 |
| In Progress (`loom:building`) | 29 |
| Held, no other bucket | 9 |
| PRs awaiting review | 21 |
| Approved PRs awaiting merge | 0 |
| Curated | 53 |
| Architect / Hermit proposals | 1 |
| Active epics | 6 |
<!-- guide:plan-body:end -->
