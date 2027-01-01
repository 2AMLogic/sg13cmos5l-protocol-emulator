# Work Log

Chronological record of merged pull requests and closed issues, newest first.

> **Provenance correction (2026-11-15, issue #415).** 165 entries in this log belonged to a
> different project and have been removed per-entry by the commit that carries this note.
> They all entered in one misdirected write, commit `329b5a18` ("docs: update WORK_LOG,
> WORK_PLAN, and README", merged as PR #373, merge `caa257dc`, 2026-11-02); the bytes remain
> in git history — this note supersedes them rather than destroying them, per the
> append-only rule. The mechanical two-signal sweep (identity against the live issue/PR
> list, provenance against `329b5a18`) also flags exactly one entry that is deliberately
> **retained** as this project's own: `- **Issue #44**` (in the 2026-10-11 section,
> introduced by `dacc38c4`, not by `329b5a18`; its logged title is an exact prefix of
> issue #44's current title, which was renamed after it was logged). Do not delete it to
> make a re-run of the sweep report zero.

## Archives

- [2026-10](work_log/WORK_LOG_2026-10.md)
- [2026-09](work_log/WORK_LOG_2026-09.md)

## Entries

### 2027-01-01

- **PR #1138**: Show S.6 chip art one grating period at a time
- **Issue #1041** (closed): Remove unused classifier waveform and bytes forwarding methods from RecordedTrace
- **Issue #1038** (closed): Remove the SPI controller’s unused MISO history reader and timestamp
- **PR #1111**: refactor: remove redundant RecordedTrace classifier methods
- **PR #1061**: docs: describe workbench-io as designed, not only a concept
- **Issue #1056** (closed): Stop retaining completed virtual-bus tasks in DiscreteEventSim
- **PR #1123**: Stop retaining completed virtual-bus tasks in DiscreteEventSim
- **PR #1137**: Add Listen buttons that lead to the Black Page recording

### 2026-12-31

- **PR #1136**: Show the S.6 contest demos and decode a simulated Ethernet packet
- **PR #1135**: Record the S.6 form answers and use the contest site link
- **PR #1133**: Fix the S.6 review notes and split the RTL bench job
- **Issue #1068** (closed): Skip the discarded analyzer parse in Board A hop rehearsals
- **PR #1113**: perf: defer parsing saved Board A traces to truth generation
- **Issue #1108** (closed): Use one lookup for Board B accepted-protocol codes
- **PR #1116**: Use one lookup for Board B accepted-protocol codes
- **PR #1128**: Second shared buffer, pin-change recorders and reply timer: DR 0039 (S.6)
- **Issue #1097** (closed): Bench bridge: raw link modes are acknowledged as framed mode
- **PR #1089**: Memory expansion: 1,024-word programs, a shared buffer and DR 0037 (S.5)

### 2026-12-30

- **Issue #1105** (closed): Share pin-to-edge conversion between the RLE and board-twin run-log exporters
- **PR #1115**: Share pin-to-edge conversion between the RLE and board-twin run-log exporters
- **Issue #1023** (closed): Remove the duplicate 10BASE-T generator check from the lint manifest
- **PR #1114**: Remove duplicate 10BASE-T generator check from lint
- **Issue #1073** (closed): Share the score-table assembly tail between the plain and rule-enabled study renderers
- **PR #1120**: Share the score-table assembly tail between the plain and rule-enabled study renderers
- **Issue #1025** (closed): Reuse the demo timeline view while playback is paused
- **PR #1112**: perf(site): reuse the playback view while paused
- **Issue #1071** (closed): Share the classifier study full-image ISA execution loop
- **PR #1119**: Share the classifier study full-image ISA execution loop
- **Issue #1106** (closed): Stop building discarded trace lines in the WebAssembly tests
- **PR #1118**: Format the WebAssembly cycle trace only in the Node CLI
- **Issue #1103** (closed): Compare packed browser simulation samples directly
- **PR #1117**: perf: compare packed simulation samples directly
- **Issue #1024** (closed): Remove the demo run log’s unused board attribution helper
- **PR #1109**: Remove unused board attribution from the demo run log
- **Issue #1033** (closed): Remove unused protocol and score collections from the demo timeline
- **PR #1110**: Remove unused protocol and score collections from the demo timeline
- **Issue #1098** (closed): verification: run seeded constrained-random regression and 3-byte SPI Mode-0 burst on 8x4 3-corner SDF
- **PR #1100**: verification: gate-level and 3-corner SDF evidence for SPI burst and random-regression slice (#1098)
- **Issue #914** (closed): Low-Speed USB enumeration: reset, GET_DESCRIPTOR, SET_ADDRESS, SET_CONFIGURATION on the RTL top (DR 0031 Step 2b)
- **PR #1107**: Enumerate USB low-speed endpoint zero on the shared pair
- **Issue #899** (closed): [Epic #889] Phase 2: Stretch: run the real chip design in the browser
- **PR #1096**: Run a visitor's own assembly program in the browser build (#899)
- **Issue #913** (closed): Low-speed USB receive-only: pin roles, inventory and gate/SDF evidence (DR 0035 Step 2a remainder)
- **PR #1087**: feat: verify four-engine low-speed USB receive on the routed netlist

### 2026-12-29

- **PR #1095**: chore(loom): resync installed Loom to v0.20.203
- **PR #1093**: Run the real design in the browser: WebAssembly build, models, cycle check, on-demand panel (#899)
- **PR #1079**: Roster-capable one-step classifier candidate: fails the one-step test (#891)
- **PR #1090**: docs: demo video shot list, script and write-up (part of #875)
- **PR #1092**: Pilot: is there any effect at our size? (no-go, unresolved) (#910)
- **PR #1083**: T1 item 5: cite the post-route 3-corner klt sta sweep and SDF regression (t1_met_count 5 → 6)
- **PR #1088**: docs: state the #944 host supervisor as committed in architecture.md
- **PR #1086**: chore(loom): resync installed Loom to v0.20.200
- **PR #1078**: Handle the CAN stuff bit that follows the last CRC bit (#1074)
- **PR #1072**: Add the interactive color owl to the contest page
- **PR #1082**: chore(loom): resync installed Loom to v0.20.199
- **Issue #910** (closed): [Epic #909] Phase 1: Pilot: is there any effect at our size?
- **Issue #1080** (closed): T1 item 5: wire post-route klt sta 3-corner sweep and functional-verification envelopes into manifests/sg13cmos5l-protocol-emulator.json
- **Issue #1085** (closed): docs/submission/architecture.md:436 still calls #944 open; check_docs_issue_states fails npm run lint on main
- **Issue #1074** (closed): can_peer mishandles a stuff bit after the last CRC bit: some CAN payloads are never acknowledged

### 2026-12-28

- **PR #1059**: Low-speed USB receive-only on the four-engine ISA: firmware, host model, RTL bench, DR 0034 (Part of #913)
- **PR #1062**: Connect to SWD targets the way ARM IHI 0031G requires
- **PR #1070**: site: read the replay load lookahead in place instead of slicing
- **PR #1051**: Full-roster test set and five-name classifier baseline (#891)
- **PR #1046**: docs: license the owl artwork files under Apache-2.0, trademark reserved
- **PR #1069**: chore(loom): resync installed Loom to v0.20.196
- **PR #1066**: fix: refresh the signoff baseline for merged testbench and hygiene evidence
- **PR #995**: feat: add Phase 1 large model, compression steps, and rule verifier
- **PR #1063**: Make the project page a full contest entry
- **PR #1053**: Watch a held protocol, reject it on a name, say so on uo_out, name it again (#886)
- **PR #1034**: refactor: sort run-log events by captured timestamp alone
- **Issue #1076** (closed): main: signoff-baseline record 20261228-090120-12a0fe9 has a stale testbenches.json hash, failing the evidence records check
- **Issue #1060** (closed): SWD host transactions skip the DPIDR read, debug power-up and access size that real targets need
- **Issue #1067** (closed): Eliminate transition-array copies in replay load lookahead
- **Issue #992** (closed): Operator decision: owl emblem in the submitted GDS is not Apache-2.0, but Tiny Tapeout terms §4.1 require compatibility
- **Issue #1065** (closed): main fails record lint: two stale signoff-baseline records after #1053 and #1063
- **Issue #918** (closed): [Epic #909] Phase 1: The large model, and the steps that compress it
- **Issue #1029** (closed): Drop the per-event sequence counter from RunLogBuilder
- **PR #1058**: site: a public home page with the test results and documents
- **PR #1047**: feat(#1045): host-supplied I2C and SWD transactions
- **PR #1057**: docs: add the FPGA board results to the submission, datasheet and brief
- **PR #1042**: records: first CAN handshake between real Icepi Zero boards (#873)
- **PR #1055**: Real-board results: CAN handshake, protocol-switching demo and tracking (FPGA, #873, #874, #886)
- **Issue #1020** (closed): main fails record lint: stale provenance hashes on four signoff-baseline leaves
- **Issue #1045** (closed): Host-supplied transactions for the I2C and SWD controller programs

### 2026-12-27

- **PR #1054**: Refresh the two stale signoff baselines after the #1043 and #1044 merges
- **PR #1049**: docs: datasheet, programming guide and product brief
- **PR #1048**: docs: link workbench-io, the instrument planned around this chip
- **PR #1044**: feat: export Board A hopper captures as unified run logs
- **PR #1043**: evidence: end-to-end chain on the routed netlist at three SDF corners, at the pins (#870)
- **PR #1014**: feat: add Board A random protocol hopper and one-way FPGA lanes
- **PR #1035**: test(e2e): hear CAN, load CAN and acknowledge a retried frame from cold power-up (#870)
- **PR #1040**: test: check 10BASE-T transmit against gf180-eth-10-100's receiver (#928)
- **PR #1008**: feat: add 60 MHz 10BASE-T lockstep pair to Track 1 SDF assurance
- **Issue #1052** (closed): Refresh two stale signoff baselines after the #1043 and #1044 merges
- **Issue #896** (closed): [Epic #889] Phase 1: One log format for simulated and real runs
- **Issue #887** (closed): [Epic #863] Phase 1: Board A: hop between protocols at random, and record the truth
- **Issue #953** (closed): Protocol-hopping roster: record jtag_probe.asm once #941 lands
- **Issue #928** (closed): Check 10BASE-T transmit against our own Ethernet PHY's receiver
- **Issue #980** (closed): Silicon assurance Track 1 for the 10BASE-T images after #949 (test_silicon_assurance pins the firmware/build inventory)

### 2026-12-26

- **PR #1031**: feat: run Icepi bench pairs over guarded SSH connections
- **PR #941**: feat: add IEEE 1149.1 JTAG controller firmware and TAP verification
- **PR #1003**: feat: complete Layer 9 10BASE-T and passive-listen Lean proofs
- **PR #1037**: chore(loom): resync installed Loom to v0.20.187
- **PR #1036**: feat: add the I2S receiver to the protocol roster
- **PR #1032**: refactor: share the Icepi Zero single-board response reader
- **PR #956**: feat: add DMX512 receiver firmware and RTL/SDF verification
- **PR #1028**: site: select demo episodes in one forward pass instead of a rescan per switch
- **PR #1018**: feat: widen Icepi Zero flash BRAM to 16 KiB and add stdlib serial
- **PR #1016**: test: verify two-chip I2C target with controller images & ISA co-sim
- **PR #1026**: chore(loom): resync installed Loom to v0.20.186
- **PR #957**: feat: add Engine 0 live UART host-command supervisor firmware
- **Issue #1022** (closed): FPGA bench: multi-host SSH transport, stacked-Pi Pin-8 guard, and dual-pair parallel coordinator
- **Issue #859** (closed): Firmware: JTAG controller on the existing ISA
- **Issue #880** (closed): Epic: show the proofs and the logic optimization
- **Issue #882** (closed): [Epic #880] Phase 1: Prove a protocol, not only the processor: Lean theorems about shipped firmware
- **Issue #892** (closed): [Epic #888] Phase 2: Receivers for WS2812, DMX512 and I²S
- **Issue #1030** (closed): Reuse the Icepi Zero byte cursor for single-board simulation
- **Issue #906** (closed): [Epic #888] Phase 2: DMX512 receiver firmware
- **Issue #1027** (closed): Remove full event rescans when building demo episodes
- **Issue #1017** (closed): FPGA bench: 16 KiB BRAM SPI flash, legacy openFPGALoader fallback, and stdlib termios serial
- **Issue #986** (closed): I2C target: run our controller images against it on a two-chip bus, and commit the ISA-model co-simulation (#876 follow-up)
- **Issue #944** (closed): Live host-command supervisor firmware on Engine 0: reconfigure Engines 1-3 at runtime without reset

### 2026-12-25

- **PR #947**: feat: add Philips I2S stereo receiver firmware and verification
- **PR #1019**: chore(loom): resync installed Loom to v0.20.184
- **PR #1012**: feat: pin stdcell Verilog SHA-256 and refresh Track 1 SDF to 1 ps
- **PR #1015**: feat: wire I2cController and SpiController to RTL bus-row targets
- **PR #929**: DR 0031: low-speed USB receive feasibility — cycle budgets and go/no-go (#858)
- **PR #1006**: fix: reconcile check_datasheet counts and 10BASE-T catalog entries
- **PR #1013**: feat: run held-out RTL classifier contest and record DR 0033
- **PR #968**: Remove the obsolete klt envelope input-path normalizer and its self-test
- **PR #978**: feat: I2C target firmware, reactive controller model and RTL bench (issue #876)
- **Issue #907** (closed): [Epic #888] Phase 2: I²S receiver firmware
- **Issue #1007** (closed): Finish 1 ps silicon assurance refresh (classify_learned, modbus_client, onewire_device) and record the cell library used (remainder of #982)
- **Issue #884** (closed): [Epic #862] Phase 1: Bus simulator: I²C, SPI and WS2812 devices
- **Issue #858** (closed): Stretch: feasibility go/no-go for low-speed USB receive and device enumeration in firmware
- **Issue #1005** (closed): main: check_datasheet fails (firmware image count 36 vs 38 after the 10BASE-T move)
- **Issue #869** (closed): [Epic #862] Phase 2: Run the contest and choose the classifier
- **Issue #942** (closed): Remove the obsolete klt envelope input-path normalizer and its self-test
- **Issue #876** (closed): [Epic #863] Phase 2: I²C target firmware, the third protocol for the hopping demo
- **PR #1011**: feat: add bus-row CAN 2.0A peer and sender conversation pair
- **PR #1000**: feat: add passive rules-based protocol classifier firmware and model
- **PR #999**: fix: parse foundry DRC report and log 1 ps gate-level events
- **PR #943**: feat: add logic optimization study and Z3 equivalence proof
- **PR #1009**: feat: add bus-row 4-mode SPI device firmware and update roster
- **PR #974**: feat(firmware): UART peer and sender that hold a conversation on the bus row (Part of #885)
- **PR #1010**: refactor: narrow ratification batch lint to ratified RTL citations
- **PR #1004**: feat: add 243-word Engine 1 learned bus classifier firmware
- **PR #977**: feat(firmware): Modbus RTU client on the bus row, with two-chip bench
- **PR #987**: feat: move 10BASE-T images to firmware/asm/ with a DR 0010 profile
- **PR #951**: docs: record control-plane silicon-reuse trade-offs and v2 loader
- **Issue #885** (closed): [Epic #862] Phase 1: Protocol images that hold a conversation: UART echo and CAN listener
- **Issue #867** (closed): [Epic #862] Phase 2: Rules-based classifier (flow chart)
- **Issue #982** (closed): Silicon assurance runner: foundry DRC result is hard-coded, and picosecond timing is logged in whole nanoseconds
- **Issue #883** (closed): [Epic #880] Phase 1: Logic optimization study: how small can this design get, with proof it is unchanged?
- **Issue #893** (closed): [Epic #888] Phase 2: SPI device and Modbus client
- **Issue #994** (closed): main is red again: signoff-baseline record 20261224-141600-0473f39 has 5 stale provenance hashes
- **Issue #954** (closed): Retire the executed batch-2 worksheet checks from the ratification lint, keeping the RTL-citation check
- **Issue #868** (closed): [Epic #862] Phase 2: Learned classifier small enough for one engine
- **Issue #945** (closed): Decision record and architecture section: control-plane silicon reuse trade-offs and deferred v2 out-of-band loader
- **Issue #949** (closed): Move the 10BASE-T images to firmware/asm/ with a DR 0010 pin-role profile

### 2026-12-24

- **PR #989**: docs: fix quick-start steps, protocol rates, and pad-audit figures
- **PR #959**: feat: add reactive I2C, SPI, and WS2812 bus simulator devices
- **PR #1001**: study: remove the pre-#920 fallback split reader
- **PR #1002**: fix(formal): initialise eth_tables before the exporter branch in verify_lean_spine
- **PR #990**: fix(flash,bench): mkflash --layout --check compares each slot with its image; CAN stays off the flash pins (#984)
- **PR #948**: feat: add PS/2 host firmware and two-chip device conversation bench
- **PR #934**: docs: link the sign-off gds run from the README and fix the tracker's README citations
- **PR #993**: docs: add regex-verified submission form packet and lint check
- **PR #966**: feat: add 1-Wire DS18B20 device firmware and two-chip bench
- **PR #988**: docs: record bus-row data-path gaps and RTL grading rule in DR 0030
- **PR #955**: formal: Layer 9 firmware timing spine, part 1 (eth_10bt_p chunk theorems + image cross-check)
- **PR #965**: classifier: learned host models with reproducible training (Part of #868)
- **PR #962**: feat: add classifier study harness, word counter, and ISA checker
- **PR #932**: site: the main three.js scene: two chips, live wires, an engine being reprogrammed (#897)
- **PR #973**: feat: require board attribution on run-log engine_load events
- **PR #983**: feat: add cycle-verified structured protocol DSL for DR 0017 ISA
- **PR #979**: feat: add Engine 0 SPI-flash runtime engine loader firmware
- **PR #967**: chore(signoff): re-mint the T1 baseline on main, superseding the stale baseline leaves
- **PR #971**: fix(ci): get main green: bus-row rule for stand-alone receivers, with the re-minted baseline
- **PR #964**: docs(papers): apply the literature findings to the compress-or-train-small draft
- **PR #939**: verification: two CAN nodes on one simulated bus, each on its own clock (issue #871)
- **PR #931**: feat: add WS2812 receiver firmware and RTL/SDF verification
- **PR #938**: study: choose the second task (UCI HAR) and add its importer (#920)
- **PR #963**: feat: add sigrok-dumps capture importer and final-exam split
- **PR #930**: DR 0030: emulator pin map and flash layout, mkflash --layout, checker emulator-map layer (#865)
- **PR #958**: eth-10bt: run both 10BASE-T images on the routed netlist with SDF (#877)
- **PR #961**: docs: name the flow behind the README cell count, fix the I2C _poll pointer, and stop calling 35 RTL runs SDF
- **PR #952**: docs: update 10BASE-T exclusion and STA clock note in roster.json
- **PR #915**: feat: add unified run-log format, exporters, trimmer, and checker
- **PR #937**: docs(papers): literature search, source notes and related work for compress-or-train-small
- **PR #933**: feat(fpga): add two-board Icepi Zero bench kit and turnkey runner
- **PR #925**: Start the compress-or-train-small paper, and install Anvil's paper skill
- **PR #935**: feat: add clean-machine quick formal verifier and proofs guide
- **PR #936**: [Epic #862] Phase 1: labelled bus recordings and a scorer for the classifier contest
- **PR #919**: feat: add reactive CAN and UART bus simulator devices and benches
- **PR #908**: chore(loom): resync installed Loom to v0.20.176
- **PR #926**: feat: add protocol-hopping roster and DR 0010 pin/source checker
- **PR #861**: 10BASE-T transmit in firmware on the frozen ISA
- **PR #860**: Rewrite the README for first-time readers and remove unsupported claims
- **PR #835**: chore(ci): share pinned OSS CAD Suite installer in formal and FPGA
- **Issue #981** (closed): Judge-facing docs: the quick-start demo drops a bit, and CAN, Modbus, I2S and pad-audit figures are wrong
- **Issue #996** (closed): Remove the pre-#920 fallback split reader from the classifier study harness
- **Issue #997** (closed): formal/verify_spine.py: verify_lean_spine(run_exporter=False) raises UnboundLocalError on eth_tables
- **Issue #984** (closed): Demo flash: layout check accepts swapped images, and the bench tools hold 4 KiB of a 12 KiB layout
- **Issue #894** (closed): [Epic #888] Phase 2: PS/2 host and 1-Wire device
- **Issue #903** (closed): [Epic #888] Phase 2: PS/2 host firmware, a conversation with our device image
- **Issue #927** (closed): docs/submission: D1 and D3 rows cite README content that the rewrite removed
- **Issue #991** (closed): Submission form packet: regex-verified <=100-word answers, flow/SRAM disclosures, and license check
- **Issue #904** (closed): [Epic #888] Phase 2: 1-Wire DS18B20 device firmware, a conversation with our controller image
- **Issue #985** (closed): DR 0030: UART TX and SPI bus-row variants need data-path changes the pin check cannot see
- **Issue #917** (closed): [Epic #909] Phase 1: Study harness: train, count the real size, and score every method the same way
- **Issue #897** (closed): [Epic #889] Phase 1: The main scene: two chips, live wires, and an engine being reprogrammed (three.js)
- **Issue #975** (closed): Toolchain: cycle-verified structured protocol DSL compiling to frozen DR 0017 assembly
- **Issue #866** (closed): [Epic #862] Phase 1: Supervisor firmware: load a program from flash into a stopped engine and start it
- **Issue #960** (closed): main is red: stale signoff-baseline provenance hashes fail record lint and the signoff re-run
- **Issue #970** (closed): main is red: DR 0030 bus row (uio[4..7]) conflicts with ws2812_rx strobes (#905); also blocks #947
- **Issue #916** (closed): [Epic #909] Phase 1: Read the sources in full, and search for earlier work
- **Issue #871** (closed): [Epic #863] Phase 1: Two chips in one simulation, with different clocks, completing a CAN handshake
- **Issue #905** (closed): [Epic #888] Phase 2: WS2812 receiver firmware
- **Issue #920** (closed): [Epic #909] Phase 1: Choose the second task
- **Issue #878** (closed): [Epic #862] Phase 1: Real-world captures as training data and a final exam
- **Issue #865** (closed): [Epic #862] Phase 1: Pin map and flash layout that leave the unknown bus free
- **Issue #877** (closed): 10BASE-T transmit: run both images on the routed netlist
- **Issue #924** (closed): README/ROADMAP: name the flow behind the cell count, fix the I²C _poll pointer, and stop calling 35 RTL runs SDF
- **Issue #950** (closed): roster.json: 10BASE-T exclusion_reason cites PR #861 as unmerged and DR 0015 as deferring TX
- **Issue #881** (closed): [Epic #880] Phase 1: Put the formal proofs in front of the judges
- **Issue #864** (closed): [Epic #862] Phase 1: Labelled bus recordings and a scorer for the classifier contest
- **Issue #879** (closed): [Epic #862] Phase 1: Bus simulator: devices that hold a real conversation with the chip
- **Issue #890** (closed): [Epic #888] Phase 1: Roster: which end of each protocol we can play, and what the hopping demo needs
- **Issue #940** (closed): test flake: `RTL cocotb benches (no PDK)` job dies mid-`run-rtl-benches.sh` with no log blob (runner lost)
- **Issue #834** (closed): Share the pinned OSS CAD Suite installer between formal and FPGA CI

### 2026-12-23

- **PR #852**: Bump Repo Skills 0.29.20 -> 0.29.29

### 2026-12-22

- **PR #854**: chore(loom): resync installed Loom to v0.20.165
- **PR #853**: refactor(flow): share one gate-level runner body between the PS/2 and WS2812 wrappers and re-mint their records
- **PR #850**: chore(loom): resync installed Loom to v0.20.164
- **Issue #404** (closed): Dedupe the two single-protocol gate-level runners: 78 of 82 body lines are identical

### 2026-12-17

- **PR #848**: Bump Repo Skills 0.27.8 -> 0.29.20

### 2026-12-16

- **PR #846**: chore(loom): resync installed Loom to v0.20.144
- **PR #838**: docs(spec): state gap row 8 coverage per level and single-source the SDF bench set in verification.md
- **PR #842**: chore(loom): resync installed Loom to v0.20.136
- **Issue #836** (closed): Row 8 claims 3-corner SDF coverage of all 15 protocols, and verification.md section 5 contradicts itself on UART RX

### 2026-12-14

- **PR #844**: fix: correct README firmware catalog word counts and lint the table
- **Issue #843** (closed): Check README firmware catalog word counts against committed cycle reports (13 of 15 rows stale)

### 2026-12-13

- **PR #841**: fix(flow): use check_test_results.py for gate-level golden verdicts
- **PR #839**: docs(submission): correct SDF coverage in three submission docs
- **Issue #840** (closed): Reuse the cocotb golden verdict for firmware and reset evidence
- **Issue #837** (closed): Submission docs beyond verification.md still say the boot programs, UART RX, PS/2 and WS2812 have no SDF run

### 2026-12-12

- **Issue #27** (closed): Create the gap-to-T1 / bronze tracker — this is the only canary in the fleet without one
- **Issue #275** (closed): Re-run firmware gate-level and post-layout SDF regression on the 70/55 Fast-mode I2C image (#272)
- **Issue #290** (closed): Re-mint klt-flow evidence and re-stamp PDK statements on IHP-Open-PDK f7bca326
- **Issue #304** (closed): Verification: I2C pad model has no pull-up rise time, so fixed-count firmware margins are graded as if t_r = 0
- **PR #830**: fix(formal): escape && in run-serial-load-shift-in.sh awk sub() replacement
- **PR #827**: feat(s3): Batch-2 two-key ratification (DR 0028), 52.98 MHz ECP5 FPGA closure & Release S.3 submission package
- **PR #826**: feat(s2): 4-engine concurrent architecture (DR 0027), CMOS5L owl artwork, Digital Twin HIL & Icepi Zero ECP5 FPGA
- **PR #818**: feat(s1): 7-layer Lean 4 + SMT/IC3 formal spine and 6-track post-PnR silicon assurance (#529, #582, #304)
- **Issue #824** (closed): Verify row 3 timing across the full SRAM address space and mid-run reset
- **Issue #677** (closed): klt post-route STA times every PVT corner against one nominal SPEF, with the fast-corner hold margin at +0.103 ns
- **Issue #582** (closed): Formal gate: add the serial-load shift-in runner to the dispatch-only formal job
- **Issue #529** (closed): Formal: re-prove no_data_dependent_latency on a second engine and model the serial-load shift-in (characterization row 3)
- **Issue #405** (closed): flow/: run-ps2-gate-level.sh and run-ws2812-gate-level.sh are 74 of 80 executable lines identical — consolidate, or record why not

### 2026-12-11

- **PR #490**: feat(s0): buffer SRAM A_DOUT, Fast-mode I2C 70/55, post-route STA, UART SDF, gap-digest & 8x4 evidence refresh (#261, #272, #522, #655, #688, #656)
- **PR #816**: feat(firmware): add Low-Speed USB 1.1 TX firmware, model, and RTL bench (15th protocol)
- **PR #543**: firmware, bench, spec, records: NEC infrared RX decoder on the frozen ISA
- **PR #483**: feat(spec): adopt the 8x4 allocation the rules set (DR 0026, two-key gate) on the template main flow
- **PR #815**: fix(ci): support session-pinned RATIFY-KEY PR comments and macOS APFS self-tests
- **PR #480**: ci: run gds viewer job only on main
- **PR #800**: fix: lint inventory now requires the firmware and datasheet checks
- **Issue #556** (closed): Refresh the klayout-tools #7014/#7015 'open' wording in the regenerated timing docs at the next re-mint
- **Issue #465** (closed): Supersede floorplan, die-area and T1 evidence tied to the 2×2 layout using the accepted 8×4 GDS
- **Issue #684** (closed): Re-measure the routed protocol suite on the merged tree to unblock PR #682 (merge with #681 stales both live post-layout-sdf-regression records)
- **Issue #656** (closed): Distinguish the 3 ns observe point from the 16 ns sample point in the routed UART record
- **Issue #696** (closed): Retire #397 and PR #497 once PR #689 lands (superseded, and #397 dropped from the row 7/11 owner lists)
- **Issue #397** (closed): gap-to-submission: reconcile rows 7 and 11 with the #286 burst evidence and the closed klayout-tools#2635
- **Issue #688** (closed): Re-derive #397 evidence on re-timed SPI programs (PR #497 conflicts with #685)
- **Issue #655** (closed): Track the remaining UART row 10 timing evidence for RX, additional TX rates and pads
- **Issue #522** (closed): T1 item 5: produce a post-route klt sta corner sweep (real clock tree, parasitics, complete IO constraints) as the klt timing evidence row 4 and DR 0007 are waiting on
- **Issue #272** (closed): Firmware: Fast-mode I2C t_LOW has zero margin (65 cycles = 1.30 µs) — move slack from the high phase
- **Issue #265** (closed): PR #263: netlist-dependent evidence re-mint for the A_DOUT buffers (#261) before merge
- **Issue #261** (closed): LibreLane: max-cap on SRAM A_DOUT[5..6] is avoided by placement, not by construction
- **Issue #569** (closed): Record the NEC RX trailing-silence tolerance divergence in a decision record
- **Issue #464** (closed): Ratify the 8×4 submission allocation and verify it with the main-template precheck
- **Issue #488** (closed): firmware: NEC infrared RX decode from the demodulating receiver module (follow-up to #448)
- **Issue #273** (closed): Adopt the contest’s 8×4 submission allocation and supersede the 2×2 layout evidence
- **Issue #460** (closed): CI flake: gds `viewer` job intermittently fails deploying to Pages ("No artifacts named github-pages")
- **Issue #795** (closed): check_lint_inventory.py does not enforce the non-test_ manifest entries, so check_firmware.py / check_datasheet.py can leave the lint manifest unnoticed

### 2026-12-08

- **PR #812**: docs(flow): reword stale klt_required_commands text in the three flow runners, with the coupled re-mints
- **PR #811**: docs(flow): reword stale klt_required_commands text in signoff-report.sh (part of #801)
- **Issue #801** (closed): Reword the stale klt_required_commands references left by #787 (four files, each gated on its own re-mint)
- **PR #796**: build: remove the unread klt_required_commands key from toolchain.json
- **Issue #787** (closed): layout/toolchain.json: klt_required_commands is read by nothing — nine pin paragraphs and DR 0005 open item 5 keep a list that gates no runner
- **PR #809**: chore(loom): resync installed Loom to v0.20.112
- **PR #808**: fix: blank hostnames in SDF runner JUnit reports and re-mint records
- **PR #793**: feat: publish JUnit evidence without the run host, checked forward
- **Issue #789** (closed): Verification runners: blank the cocotb XML hostname and drop host descriptions from records (forward only)

### 2026-12-07

- **PR #806**: chore(loom): resync installed Loom to v0.20.108
- **PR #798**: ci: run only the append-only diff after record lint
- **PR #802**: docs: stop hand-pinning the T1 signoff-baseline record id in two prose docs
- **PR #803**: ci: parallelize PDK-free RTL cocotb benches with isolated outdirs
- **PR #794**: fix(records): stop re-minting evidence for freeze-pinned DR edits
- **PR #797**: chore(loom): resync installed Loom to v0.20.103
- **PR #792**: ci: run firmware and datasheet checks once in the records job
- **Issue #791** (closed): Run only the append-only diff in the strict evidence CI step
- **Issue #805** (closed): records: signoff-baseline supersession mints one record per superseded record (33,261 files on main, 31,749 on one date); growth is unbounded
- **Issue #804** (closed): ci: Actions runs conclude startup_failure with zero check-runs; required contexts never report (observed 2026-12-07 19:17-19:30Z)
- **Issue #799** (closed): The T1-verdict-of-record signoff-baseline pointer is hand-pinned in two prose docs, so every evidence-touching PR conflicts with main
- **Issue #786** (closed): Evidence freshness re-mints live records for edits to ISA-frozen decision records: 54 identical-digest re-mints for DR 0001 notes, and DR 0012 now exposes 96 live records
- **Issue #788** (closed): ci.yml: the records job runs six stdlib checks twice — drop the "Firmware assembler tests" and "Datasheet image table" steps, whose commands all run again in its npm run lint step
- **PR #783**: perf(signoff): reuse klt --check's fresh report in --check-latest
- **PR #785**: chore(loom): resync installed Loom to v0.20.101
- **PR #781**: chore: drop T1 item 9's klt entry and re-mint the signoff baseline
- **PR #780**: fix: normalize the SHF direction in the pin-role parser
- **Issue #774** (closed): klt 0.10.0 gates T1 item 9 on the inventory's klt entry: every fleet release re-reds the signoff job until it is advanced
- **Issue #779** (closed): Reuse the fresh report from klt signoff --check
- **Issue #765** (closed): Normalize SHF direction once so DALI accepts lowercase right
- **Issue #642** (closed): Publish refreshed routed and random-regression evidence for the UART decoder fix on #539

### 2026-12-06

- **Issue #262** (closed): Re-run the firmware gate-level suite on the post-#258 I2C images

### 2026-12-05

- **PR #776**: chore(loom): resync installed Loom to v0.20.92
- **Issue #678** (closed): spec/target-spec.md row 11 State cell still says multi-byte bursts under one CS are untested
- **PR #680**: docs: append a dated note to target-spec row 11 for the single-CS burst record
- **Issue #773** (closed): CI: T1 item-9 re-attest drifts under fleet klt 0.10.0 (committed envelope pins 0.9.2), failing every PR's signoff job
- **PR #775**: chore: re-attest T1 item 9 at fleet klt 0.10.0 and re-mint the signoff baseline

### 2026-12-04

- **PR #772**: Install Repo Skills 0.27.8
- **Issue #770** (closed): Consolidate the historical zero-setup fixture in the simulator-free SPI tests
- **PR #771**: refactor: share the historical zero-setup SPI waveform across modes and periods
- **Issue #752** (closed): Use the flow-of-record die bounds in the klt area runner
- **Issue #767** (closed): Use the derived pin-mode profiles to select firmware for runtime checks
- **PR #768**: refactor: select runtime pin-mode firmware by the derived pin modes
- **Issue #755** (closed): manifests/evidence/testbenches.txt still marks the die-area-baseline and sta-corner-sweep benches BLOCKED on klayout-tools#2635
- **PR #760**: docs(evidence): index the die-area and STA benches as runnable and re-attest item 10
- **Issue #762** (closed): Remove unused address and cycle bookkeeping from the CAN firmware generator
- **PR #764**: refactor: drop the unused address and cycle bookkeeping from the CAN firmware generator
- **Issue #756** (closed): README's die-area record link points at the superseded 20261120-021531-bbbae57
- **PR #761**: docs: link the README to the corrected die-area record

### 2026-12-03

- **Issue #754** (closed): docs cite superseded signoff-baseline 20261201-214135-7ce27e41; its 8-hex id is invisible to check_docs_records.py
- **PR #758**: fix: widen the docs record-citation grammar to 7-40 hex digits and realign the four stale signoff and SDF citations
- **Issue #757** (closed): Use one helper to assert a single pin-role diagnostic for interrupted IN sequences
- **PR #759**: test: fold sample_case into recipe_gap_case with a one-error check
- **PR #753**: fix(flow): compare the die-area summary against the flow-of-record windows
- **Issue #749** (closed): Reuse the shared MOSI waveform builder in the three-byte SPI bench
- **PR #750**: refactor: use the shared MOSI waveform builder in the SPI burst bench
- **Issue #742** (closed): Simplify scripts/test_check_protocol_pin_roles.py: lazy Fixture with reset(), return stdout from expect_fail(), and dedupe table-move / WCTL-index cases
- **PR #746**: refactor: lazy Fixture with reset and case dedupe in pin-role self-test
- **Issue #744** (closed): Simplify verification/test_check_records.py: share template git fixture, cache duplicate linter runs, collapse multi-commit mutations, and fold boilerplate cases
- **PR #747**: refactor: clone a shared baseline fixture and commit once per case in the record-linter self-test
- **Issue #739** (closed): Simplify verification/test_remint_records.py: share template git fixtures, collapse leaf-edit commits, and dedupe results_xml cases
- **PR #743**: refactor: share git fixture templates in the remint records self-test
- **Issue #721** (closed): Read generator f-strings once in the pin-role checker so the idle write cannot displace START
- **PR #722**: fix: read each generator f-string once in the pin-role checker
- **Issue #740** (closed): CI: evidence records (lint + append-only) failing on main in check_records.py and test_check_records.py
- **PR #741**: fix: ask Git for pathspec-spelled inputs in the re-mint report
- **Issue #736** (closed): Fix vacuous recovery-short check and simplify helpers in verification/test_onewire_model.py
- **PR #738**: test: exercise 1-Wire recovery timing on the next falling edge
- **Issue #725** (closed): Fix vacuous arbitration-silence check and drop 1.08M wasted idle cycles in firmware/tools/test_gen_can_2a.py
- **PR #731**: test: verify the CAN arbitration retry and stop at TX status
- **Issue #734** (closed): Simplify scripts/test_check_ratification_gate.py: share template git fixtures, drop vacuous review lambdas, and fold single-file cases
- **PR #735**: refactor: share template git fixtures in ratification gate self-test
- **Issue #723** (closed): Eliminate triple record reads and per-input git subprocesses in verification/check_records.py
- **PR #730**: perf: read each record once and share one tracked-input inventory in the record linter

### 2026-12-02

- **Issue #724** (closed): Scope live_records by experiment and batch tracked-file/hash checks in verification/remint_records.py
- **PR #729**: perf: scope record discovery and hash shared inputs once per report
- **Issue #659** (closed): Normalize IN and OUT port names once so DALI checks every pin access
- **PR #728**: fix: canonicalize port names in the pin-role parser
- **Issue #726** (closed): Simplify scripts/test_check_isa_freeze.py: share template git fixture, dedupe run_main assertions, and reuse amend() for pin/unpin
- **PR #727**: refactor: reuse the baseline Git fixture in ISA freeze tests
- **Issue #580** (closed): Dedupe 11 identical start_clock helpers in cocotb benches into verification/_dut.py
- **Issue #714** (closed): Dedupe open-issue classification, memoize gh_lookup, and unify CLI error handling in scripts/check_docs_issue_states.py
- **PR #715**: refactor: dedupe check_docs_issue_states, memoize gh lookups
- **Issue #716** (closed): Simplify scripts/test_check_protocol_pin_roles.py: context-manager Fixture, cached clean baseline, shared anchor helper, and 25 single-edit cases
- **PR #717**: refactor: share fixture setup and baseline in pin-role self-test
- **Issue #711** (closed): Dedupe WCTL control-register matching in check_protocol_pin_roles.py onto one shared helper
- **PR #713**: fix: match WCTL control-register operands by index in the pin-role checker
- **Issue #708** (closed): Dedupe record rendering and meta-header rewriting in verification/remint_records.py
- **PR #710**: refactor: dedupe the re-mint record renderers; re-attest item 9 and re-mint the signoff baseline
- **Issue #709** (closed): Update docs/ROADMAP.md row-4 line after PR #538 (reverted during conflict merge)
- **Issue #702** (closed): Dedupe first-LDI mask, required IN/AND sample, and bench-bit helpers in check_protocol_pin_roles.py
- **PR #706**: fix: dedupe pin-role checks; SPI MISO checked on the table's port

### 2026-12-01

- **Issue #701** (closed): Reuse check_gap_digest and check_records parsers in characterization_report.py and check_docs_records.py
- **PR #704**: refactor: read the gap digest and record-meta through the shared check_gap_digest and check_records parsers
- **Issue #690** (closed): SpiCeilingControlGateTests detects the #686 regression only ~60% of runs (allocator-dependent)
- **PR #703**: test: make SpiCeilingControlGateTests deterministic and re-mint the staled SDF record chain
- **Issue #707** (closed): docs: update stale link labels for post-layout-sdf-regression in docs/submission/verification.md
- **Issue #700** (closed): Reuse check_ratification_gate status parser in check_ratification_batch.py
- **PR #705**: refactor: use check_ratification_gate for batch DR Status parsing
- **Issue #686** (closed): SPI ceiling control's run count varies with Python object-address reuse (id(sclk) in captured), not with the design
- **PR #687**: fix: retain captured signals in routed SPI ceiling-control gate
- **Issue #698** (closed): Dedupe bench-pin and I2C nearest-write helpers and drop dead parameters in check_protocol_pin_roles.py
- **PR #699**: refactor: take the i2c idle/START sites by position and share one bench-pin helper in the pin-role checker
- **Issue #694** (closed): check_docs_records label-vs-target rule misses a markdown link wrapped across two lines
- **PR #695**: fix: check wrapped markdown link text against its record target
- **Issue #691** (closed): Submission-doc record links: 11 display labels name a different record id than the URL they point at
- **PR #693**: fix: fail check_docs_records when a link's text names another record than its target, and realign the 22 drifted labels
- **Issue #683** (closed): Share the BIT-PERIOD-CYCLES header reader and hex-image parse in firmware_artifacts
- **PR #692**: refactor: share the BIT-PERIOD-CYCLES header reader and route the four bypassing hex loads through parse_hex_image
- **Issue #679** (closed): SPI: MOSI also moves on the sampling edge in the CPHA=1 ceiling bursts, every 10-cycle functional burst and the random SPI template (zero setup, ungraded)
- **PR #685**: fix: move MOSI to the data edge in the CPHA=1 SPI ceiling bursts and every functional burst, and grade it
- **Issue #675** (closed): SPI single-byte CPHA=0 ceiling bursts (modes 0 and 2) move MOSI on the sampling edge: zero setup, not graded
- **PR #681**: fix: move MOSI to the trailing edge in the CPHA=0 SPI ceiling bursts and grade its setup

### 2026-11-30

- **Issue #674** (closed): SPI mode-0 ceiling burst drives MOSI with zero setup to the rising SCLK edge (row 11)
- **PR #676**: fix: re-time the SPI ceiling burst for MOSI setup and grade it
- **Issue #531** (closed): UART: measure bit period and per-frame drift in time units from the SDF-annotated post-route netlist (characterization row 10)
- **PR #539**: measure UART TX bit period and per-frame drift in time units from the SDF post-route netlist (row 10)
- **PR #661**: chore(loom): resync installed Loom to v0.20.59
- **Issue #672** (closed): Skip uncited experiments and non-superseding history in check_docs_records.py
- **PR #673**: refactor: read only the records that can settle a citation in the docs record check
- **Issue #669** (closed): Dedupe the swd/can IN-AND sample checks in check_protocol_pin_roles.py
- **PR #671**: refactor: dedupe the swd/can IN-then-AND sample checks into sample_masks

### 2026-11-29

- **Issue #668** (closed): check_protocol_pin_roles: the CAN UIO_DIR setup check accepts a WAIT between the LDI and the WCTL and rejects a MOV
- **PR #670**: fix: reject a WAIT between the LDI and the first WCTL UIO_DIR at the pin-role setup check
- **Issue #665** (closed): check_protocol_pin_roles: the ps2 shift-signature scan and the dali RX tail check accept a WAIT-separated IN/recipe and reject a MOV-separated one
- **PR #667**: fix: honour the instruction-gap flag in the ps2 shift scan and the dali RX tail check
- **Issue #664** (closed): check_protocol_pin_roles: the swd_sample / can_sample requirement checks accept a WAIT-separated IN/AND and reject a MOV-separated one
- **PR #666**: fix: reject a WAIT between the IN and its AND at the pin-role sample checks
- **Issue #662** (closed): Pin-role checker honours the new instruction-gap adjacency model at only one of six sites
- **PR #663**: fix: honour the instruction-gap flag at every pin-role adjacency site
- **Issue #644** (closed): Pin-role checker skips an adjacent I2C mask when the ALU register uses mixed case
- **PR #645**: fix: compare adjacent LDI/ALU mask registers case-insensitively

### 2026-11-27

- **Issue #657** (closed): Simplify scripts/test_check_test_results.py: dedupe subprocess.run sites and table-drive 18 XML cases
- **PR #658**: refactor: table-drive XML fixtures in the results checker self-test
- **Issue #649** (closed): Trim the ratification gate docstring and point readers to the authoritative guide
- **PR #651**: docs: trim ratification gate docstring to pointer and usage recipes
- **Issue #653** (closed): Pin-role checker still compares register operands case-sensitively outside check_mask_sites
- **PR #654**: fix: normalize register operands in the pin-role checker
- **Issue #648** (closed): Simplify verification/test_remint_records.py: remove unused TOOL and dedupe fixture, commit, and lint boilerplate
- **PR #650**: refactor: share fixture, commit and lint helpers in remint self-test
- **Issue #652** (closed): Reuse decoded character starts in the Modbus RTU spacing check
- **Issue #643** (closed): Reduce boilerplate in 63 single-edit pin-role tests
- **PR #647**: refactor: register single-edit pin-role cases with a shared helper
- **Issue #641** (closed): Share the repeated bus setup in three CAN receive tests
- **PR #646**: refactor: share the nominal CAN receive stimulus
- **Issue #638** (closed): Pin-role checker silently skips an IN/AND sample site whose mask register is overwritten
- **PR #640**: fix: report an IN/AND sample whose mask register is overwritten

### 2026-11-26

- **Issue #635** (closed): Reuse the nearest register write when checking firmware pin-mode masks
- **PR #637**: fix: flag a pin-mode mask whose register is overwritten before WCTL
- **Issue #636** (closed): I2C clock-stretch check credits an SCL poll mask from an overwritten R3
- **PR #639**: fix: credit the I2C SCL poll mask only from R3's nearest writer
- **Issue #629** (closed): Remove the unsupported 100-cycle CAN timing solver claim
- **PR #632**: docs: replace CAN solver claim with recorded 400-cycle timing
- **Issue #633** (closed): Submission docs scan misreads “open question” as the state of closed issue #500
- **PR #634**: docs: reword row 13 sentence so the state scan stops misreading #500
- **Issue #546** (closed): DALI receiver: upper tolerance bound on the start-low and final-zero-low paths is looser than the model's maximum
- **PR #609**: fix: bound DALI receiver upper sampling window on start and final-zero lows
- **Issue #622** (closed): Sync the upstream Loom resolver fix for config tiers over 128 KiB
- **PR #623**: fix: stream config tiers to jq on stdin in config-resolver.sh
- **Issue #625** (closed): Skip uncited experiments when building the characterization report
- **PR #628**: refactor: resolve live records only for the experiments the report cites
- **Issue #626** (closed): Pin-role self-test has no case for the table.phases vocabulary diagnostics
- **PR #630**: test: verify CAN and Modbus phase vocabulary diagnostics
- **Issue #631** (closed): Champion: Merge-Risk Hold Digest
- **Issue #624** (closed): Remove the duplicate list of protocol phase names from the pin-role checker
- **PR #627**: refactor: replace pin-role checker's PHASES tuple with PHASE_VOCAB
- **Issue #620** (closed): Simplify check_ports so firmware profiles specify each required port set once
- **PR #621**: refactor: simplify check_ports to one required port set per direction
- **Issue #617** (closed): signoff-baseline record 20261126-070604 names the wrong merged main revision in its Run configuration
- **PR #619**: docs: identify the merged main revision in re-minted records
- **Issue #616** (closed): Simplify the pin-role classification test and exercise missing-file routing
- **PR #618**: test: exercise missing-file routing in the pin-role self-test
- **Issue #614** (closed): Remove unused SPI result-pin lookups from six firmware checks
- **PR #615**: refactor: request only consumed pin ports through one phase lookup
- **Issue #612** (closed): Remove remaining pre-#371 klt pin wording from manifests/README.md and verification/README.md
- **PR #613**: docs: describe the bare klt_install requirement in setup and signoff notes
- **Issue #610** (closed): Remove obsolete pinning instructions from setup-env.sh help
- **PR #611**: scripts: replace setup-env.sh's stale pin-era help with a usage message

### 2026-11-25

- **Issue #604** (closed): Avoid copying the verification tree for each datasheet drift test
- **PR #605**: test: symlink the verification tree in the datasheet drift fixture
- **Issue #607** (closed): firmware/README.md: DALI 'Backward EOF to next forward' row quotes the superseded run's figures
- **PR #608**: docs: correct DALI backward-EOF interval to live record figures
- **Issue #596** (closed): remint_records.py: a re-mint does not repair an H1 that already names a grand-predecessor
- **PR #606**: fix: rewrite re-mint H1 when predecessor heading names a grand-predecessor
- **Issue #449** (closed): Firmware: DALI on the existing ISA (multi-protocol extra credit)
- **PR #455**: feat: send DALI commands and decode ballast replies in firmware

### 2026-11-24

- **Issue #589** (closed): remint_records.py: a plain re-mint leaves the predecessor's record ID as the new record's H1 heading
- **PR #592**: fix: rewrite the # Record heading to the new ID on a plain re-mint
- **Issue #602** (closed): docs/protocols.md: CAN 2.0A row's Built verdict gives 400 cycles/bit without naming the 125 kbit/s it implies
- **PR #603**: docs: name the 125 kbit/s rate in the CAN 2.0A Built verdict cell
- **Issue #594** (closed): docs(verification): test_firmware_onewire.py module docstring says three negative controls; five exist
- **PR #598**: docs(verification): name all five onewire bench mutants and re-mint the record
- **Issue #600** (closed): docs: four built Build-table rows still read "Build — #N" with estimated word counts
- **PR #601**: docs: mark MIDI, DMX512, CAN 2.0A and SWD catalog rows Built with assembled word counts
- **Issue #597** (closed): docs: protocol catalog's "Program memory (est.)" column still shows estimates for already-built rows
- **PR #599**: docs: carry assembled word counts in the catalog Build table's program-memory column
- **Issue #588** (closed): firmware-swd records: re-minted Links point at the superseded run's artifacts (remint --rerun does not retarget Links)
- **PR #591**: fix: retarget artifact links on --rerun re-mints; supersede the stale-linked firmware-swd records
- **Issue #470** (closed): docs: add the 1-Wire row to the protocol catalog once #443 lands
- **PR #595**: docs: mark the 1-Wire catalog row built with the 252-word master
- **Issue #585** (closed): SWD probe: two stale count annotations (asm section comment, row13 line-reset row)
- **PR #593**: docs: fix SWD second-reset annotations and re-mint firmware-swd record
- **Issue #447** (closed): Firmware: 1-Wire on the existing ISA (multi-protocol extra credit)
- **PR #471**: feat(firmware): 1-Wire bus master for one DS18B20 on the frozen ISA
- **Issue #581** (closed): Modbus bench: negative-control scale documented as 1.051x, code uses 1.04
- **PR #583**: fix: correct Modbus bench docstring retime factor to 1.04x and re-mint record
- **Issue #587** (closed): Simplify firmware/tools/test_gen_can_2a.py: reuse reference_models/isa.py and can_2a.py (~295 LOC, zero re-mint)
- **PR #590**: refactor: reuse reference ISA and CAN 2.0A models in test_gen_can_2a
- **Issue #500** (closed): Firmware: SWD probe AP memory-word read via the table-driven write shape (follow-up to #452)
- **PR #572**: firmware: table-driven SWD probe reads one AP memory word
- **Issue #584** (closed): Add negative mutation cases for prof_can's CAN_UIO_DIR_WRITE_SITES / CAN_UIO_DIR_SETUP checks
- **PR #586**: test: add CAN UIO_DIR scratch mutation cases to the pin-roles self-test
- **Issue #574** (closed): CAN docs: correct UIO_DIR CRC-check hold duration in firmware/README.md and DR 0010
- **PR #576**: docs: correct CAN CRC-check UIO_DIR hold duration in firmware README and DR 0010
- **Issue #446** (closed): Firmware: Modbus RTU on the existing ISA (multi-protocol extra credit)
- **PR #541**: firmware: Modbus RTU server on the frozen ISA
- **Issue #536** (closed): Re-check characterization owner links against the live tracker; owner openness is verified once and never again
- **PR #577**: Add on-demand owner audit for characterization sources
- **Issue #520** (closed): remint_records --collapse: three continuation shapes escape the interchangeable-leaf field comparison
- **PR #534**: fix: refuse ambiguous field continuations during record collapse
- **Issue #451** (closed): Firmware: I2S on the existing ISA (multi-protocol extra credit)
- **PR #578**: feat: add Philips I2S stereo transmitter firmware and RTL bench

### 2026-11-23

- **Issue #571** (closed): Tracker #351 item 8 cites the unlanded signoff record 20261120-230840-879ad91
- **Issue #450** (closed): Firmware: CAN 2.0A on the existing ISA (multi-protocol extra credit)
- **PR #537**: firmware: CAN 2.0A node on the frozen ISA (arbitrated TX, RX with CRC-15 and ACK)
- **Issue #524** (closed): T1 item 8: map failing characterization rows to open evidence issues or ratification waits
- **PR #532**: feat: map every failing characterization row to an open owner or ratification wait


### 2026-11-23

- **PR #568**: fix: name withheld changed segments in signoff_movement_diff excerpts
- **PR #566**: refactor: consolidate test_check_records fixture boilerplate into shared _commit/_commit_record/_update_rtl/_run_fixture helpers
- **PR #559**: docs: require merge-first, --collapse re-minting of stale signoff leaves
- **Issue #565** (closed): Simplify verification/test_check_records.py: unify layered record-commit and fixture helpers (~290 LOC)
- **Issue #558** (closed): Re-mint signoff records against post-merge live leaves, not pre-merge ones
- **Issue #503** (closed): signoff_movement_diff: excerpt truncation is silent — say how many changed segments were withheld
- **PR #564**: Reuse the control-space harness helpers in the primitives bench and re-mint the affected evidence
- **PR #563**: refactor(verification): drop dead DMX512 model API and reuse shared bench helpers
- **PR #562**: refactor: factor test_check_ratification_gate.py boilerplate into shared helpers
- **Issue #561** (closed): Simplify scripts/test_check_ratification_gate.py: factor duplicated flip, review, and CLI boilerplate (~220 LOC)
- **Issue #560** (closed): Simplify DMX512 verification model and bench: remove dead check_packet and reuse shared helpers (~55 LOC)
- **Issue #557** (closed): Reuse control-space harness helpers in verification/test_primitives.py (~50 LOC)
- **PR #549**: refactor: share record-linter self-test reporting and count all 51 cases
- **Issue #542** (closed): Share record-linter self-test reporting and count all 51 cases
- **PR #489**: refactor: share the program-memory pin driver between the two benches
- **Issue #486** (closed): Share the program-memory pin driver across the load-phase and assembler round-trip benches

### 2026-11-22

- **PR #555**: refactor: emit i2c pair instruction stream from one shared builder
- **Issue #554** (closed): Simplify firmware/tools/gen_i2c_pair.py: emit the 12 repeated bit blocks from a loop and keep SLOTS prose-only (~280 LOC)
- **PR #553**: fix: anchor remint results_xml on REPO_ROOT and fail on a missing XML
- **Issue #552** (closed): remint_records.py resolves klt's repo-scoped results_xml path against the caller's cwd, and a miss is silent
- **PR #551**: Reuse the shared serial loader in the boot-ROM, boot-SPI and primitives benches and re-mint the affected evidence
- **PR #550**: docs: qualify the refresh rule's movement disclosure by klt build and tell the three comparisons apart
- **PR #548**: records: lint a record's artifact links against the git inventory
- **Issue #545** (closed): Record linter does not resolve a record's cited artifact links
- **Issue #540** (closed): Reuse the serial loader in the boot ROM, SPI boot and primitives benches
- **PR #527**: fix: restore missing signoff-baseline artifact files cited by 15 records
- **Issue #521** (closed): Restore the missing artifact files cited by 15 signoff-baseline records
- **Issue #508** (closed): manifests/README.md: PR #498's refresh-disclosure paragraph will contradict #505's live-check paragraph once both land

### 2026-11-21

- **Issue #547** (closed): signoff-baseline refresh: per-leaf re-mint added 11,043 records (1.3M lines) where --collapse exists to mint one
- **Issue #544** (closed): check_protocol_pin_roles.py: express the 'explicit zero pin-mode write' allowance as a rule, not a profile name
- **PR #535**: feat: produce T1 item 11 part 2 power-grid evidence (run-power-par.sh, deck-bearing ERC re-mint, signoff round)
- **PR #533**: docs: extend roadmap Proposed range to DR 0025 and finish its collapse history
- **PR #528**: refactor: pass the pin role into the shared TX firmware and bench checks
- **Issue #526** (closed): Reuse the transmit pin checks for NEC infrared
- **Issue #523** (closed): T1 item 11 part 2: klt place-and-route with a power grid on the macro-backed top (power.pdn, tap cell statement, strap layers)
- **Issue #511** (closed): Update the roadmap’s Proposed range and finish DR 0025’s collapse history
- **PR #498**: feat(signoff): add --diff-vs non-graded movement comparison for baseline refreshes
- **Issue #403** (closed): signoff baseline: name the tiers-doc (source_doc_content_hash) movement when the klt version moves, as the 0.8.0->0.9.0 refresh did not

### 2026-11-21

- **PR #(this PR)**: firmware: CAN 2.0A node on the frozen ISA (issue #450): arbitrated transmit, receive with de-stuffing/CRC-15/ACK

### 2026-11-20

- **PR #477**: feat: collapse parallel evidence re-mints via a list-form supersedes
- **Issue #472** (closed): Evidence hygiene: signoff-baseline leaf count doubles on every concurrent merge (8 to 16 to 32 in one day)
- **PR #518**: docs: mark the STATISTICAL_TEXT_RE mirror comment's klt source as historical
- **Issue #517** (closed): docs: check_statistical_claims_na.py's mirror comment still reads "at the pinned klayout-tools==0.8.0"
- **PR #516**: docs(manifests): record the klt 0.8.0 pin parenthetical in the item-6 statement as historical
- **Issue #481** (closed): docs(spec): spec/statistical-claims-na.md still says "the pinned klayout-tools==0.8.0" after #371 removes the pin
- **PR #513**: feat(records): fail lint on attested-file drift; README is item-10 evidence
- **Issue #507** (closed): Guide README refreshes trip the T1 item-10 attestation gate (README.md is hash-pinned evidence)
- **PR #501**: firmware: SWD debug probe on the frozen ISA (issue #452)
- **PR #505**: fix: report klt checklist-wording movement in signoff --check-latest
- **PR #495**: fix(flow): declare the program-memory SRAM macro in the die-area P&R request and record the first measured die area
- **Issue #452** (closed): Firmware: SWD probe on the existing ISA (multi-protocol extra credit)
- **Issue #502** (closed): Show checklist wording changes reported by klt in signoff --check-latest
- **Issue #389** (closed): Follow-up to #371: die-area P&R (ORD-2013 / request.macros) and die-area-baseline re-mint
- **PR #499**: Re-mint sta-corner-sweep at fleet klt 0.9.2 with a stamped PDK and the live LibreLane hold figure
- **PR #496**: docs: correct #399's one-for-one round count to four at review, five by merge
- **PR #493**: docs: record the externally-triggered signoff-baseline red and its standing response
- **PR #492**: fix: bound the Git root search in the envelope input-path normalizer
- **PR #487**: firmware: NEC infrared remote transmitter on the frozen ISA
- **PR #399**: build: track the fleet klayout-tools version instead of pinning one, and delete the re-mint loop that enforced the pin
- **Issue #494** (closed): Clarify the four rounds at review and five by merge in the PR #399 baseline note
- **Issue #491** (closed): Bound the Git root search in the signoff envelope normalizer
- **Issue #482** (closed): signoff baseline will drift on an unchanged tree at the next klayout-tools release that changes the report shape (post-#371 unpinned klt)
- **Issue #448** (closed): Firmware: NEC infrared on the existing ISA (multi-protocol extra credit)
- **Issue #394** (closed): Re-run the macro-backed klt sta sweep at the fleet klayout-tools version, stamping the PDK and correcting the Flow comparison (#377)
- **Issue #371** (closed): chore: pin a klt containing request.macros (PR #2645) and re-mint the records it stales

### 2026-11-19

- **PR #484**: refactor: share the UART and DMX512 TX pin checks
- **Issue #479** (closed): Share the UART and DMX512 TX pin checks
- **PR #476**: chore: ignore .loom/account-ranking.* token-pool runtime artifacts
- **PR #474**: docs: claim CAN 2.0A demand lead only on the SE proxy
- **PR #469**: docs: align signoff-baseline citation label with the linked record id
- **PR #468**: records: re-file MIDI evidence in a firmware-midi family, pin UART RX rows
- **PR #467**: feat(spec): record T1 item 6 as not applicable with a hash-bound statement
- **PR #461**: firmware: DMX512 universe transmitter on the frozen ISA
- **PR #457**: docs: protocol catalog ranked by sourced demand and fit
- **PR #456**: docs: record the SWD probe examination in DR 0018 (agreed fallback fits)
- **PR #454**: feat: send and monitor MIDI channel messages on the protocol core
- **Issue #478** (closed): signoff-baseline live-record set inflates on every merge: 56 live records, 54 of them redundant copies
- **Issue #475** (closed): gitignore: Loom token-pool ranking artifact .loom/account-ranking.codex trips check-main-clean.sh
- **Issue #473** (closed): docs: protocols.md calls CAN 2.0A the highest-demand build row, contradicting its own demand table
- **Issue #466** (closed): docs: signoff-baseline citation in submission/verification.md labels a superseded record id
- **Issue #462** (closed): MIDI evidence record filed under the firmware-uart-rx experiment heads characterization rows 1 and 10
- **Issue #445** (closed): Firmware: DMX512 on the existing ISA (multi-protocol extra credit)
- **Issue #444** (closed): Firmware: MIDI on the existing ISA (multi-protocol extra credit)
- **Issue #443** (closed): Docs: protocol catalog (docs/protocols.md), every candidate protocol ranked by sourced demand and fit
- **Issue #360** (closed): T1 item 3 (DRC clean): resolve the 4,484 nwell findings in the SRAM macro under the klt 0.8.0 deck
- **Issue #348** (closed): T1 item 6 (Monte Carlo): record "not applicable" as a hash-bound statement covering every ratified spec row
- **Issue #278** (closed): Re-stamp SG13CMOS5L PDK pin from klayout-tools (IHP-Open-PDK dev f7bca326)
- **PR #459**: fix: characterization_report --check misses the stale item 8 manifest pin
- **Issue #458** (closed): characterization_report.py regeneration leaves the top-manifest item 8 pin stale; --check still passes

### 2026-11-18

- **Issue #440** (closed): WORK_PLAN omits operator-held curated issues with no priority label (#435 is invisible)
- **PR #437**: docs: state the merge-group group-size-1 precondition in the ratification gate doc
- **PR #434**: ci: report the required checks on merge_group commits (merge queue readiness)
- **Issue #432** (closed): Merge queue: add the merge_group trigger and adapt the PR-metadata gates

### 2026-11-17

- **PR #427**: chore(loom): resync installed Loom to v0.19.1306

### 2026-11-16

- **PR #423**: chore(loom): resync installed Loom to v0.19.1302

### 2026-11-15

- **PR #421**: test: assert run_inventory reads METADATA_PROFILES so the mapping cannot go dead
- **PR #420**: docs: excise 165 foreign WORK_LOG entries from 329b5a18 and backfill 7 suppressed items
- **PR #418**: docs: restate provisional pin-role preamble around DR 0010's Proposed status
- **PR #417**: test: declare the profile->layer mapping as METADATA_PROFILES with a structure guard
- **PR #395**: docs: roadmap as of 2026-11-13
- **Issue #419** (closed): METADATA_PROFILES guard does not pin the run_inventory dispatch site to the constant
- **Issue #416** (closed): docs/info.md: pin-role status says issue #94 is "still open"; it closed 2026-10-09
- **Issue #415** (closed): WORK_LOG.md carries another project's history (54 SXT-* lines), so the Guide's presence check skips this repo's merged PRs
- **Issue #413** (closed): Test the profile→layer mapping for run_inventory's missing-file diagnostic (currently unreachable through main, so untested)
- **PR #412**: refactor: hoist prof_* read prologues into run_inventory; drop dead pins_of and top_text
- **Issue #409** (closed): Simplify scripts/check_protocol_pin_roles.py: hoist the 19 identical read/None-guard prologues into run_inventory (~53 LOC)

### 2026-11-14

- **PR #410**: docs: re-point 20 superseded record citations in info.md at their live heads
- **PR #408**: docs(spec): add DR 0024 defining the LVS reference, coverage and evidence audit
- **Issue #398** (closed): Docs: README and submission write-ups still say the klt STA leg is blocked on klayout-tools#2635 and claims nothing
- **Issue #396** (closed): Draft the decision record for the T1 item 4 (LVS) evidence contract authorized on #329
- **Issue #400** (closed): docs/info.md cites 21 superseded evidence records; check_docs_records.py only runs over docs/submission
- **Issue #411** (closed): Remove two dead members of Checker in scripts/check_protocol_pin_roles.py: pins_of (0 callers) and top_text (0 readers)
- **PR #406**: refactor(lint): declare the Checker's 10 late-created attributes in __init__
- **Issue #401** (closed): Simplify scripts/check_protocol_pin_roles.py: 10 undeclared instance attributes make the Checker order-dependent
- **PR #407**: docs: state the recorded klt STA result instead of a closed-upstream blocker

### 2026-11-10

- **PR #387**: docs: retire closed UART RX and 434-cycle TX blockers from gap digest
- **Issue #386** (closed): gap-to-submission: reconcile rows 1 and 10 with the #281 and #192 UART evidence

### 2026-11-04

- **PR #384**: lint: enforce --require-implemented for protocol pin role check
- **Issue #382** (closed): Enforce or remove advisory [implementation] layer in check_protocol_pin_roles.py
- **PR #381**: docs(manifests): quote grader detail for T1 item 7
- **Issue #330** (closed): T1 item 7: find and fix why the SDF-annotated regression grades unverifiable_provenance
- **PR #378**: docs(spec): append dated klt hold result and LibreLane hold correction to row 4
- **Issue #377** (closed): Row 4 record consistency follow-ups from the #370 key reviews
- **PR #370**: feat(flow): declare SRAM macro in klt sta sweep and record macro-backed klt result
- **Issue #20** (closed): T1 item 5: no timing evidence exists — both flows reported cell counts only, so >=50 MHz is unconfirmed (need a klt sta corner sweep)

### 2026-11-03

- **PR #375**: refactor(firmware): generate i2c_fast/i2c_std asm from one template
- **Issue #374** (closed): Generate i2c_fast.asm / i2c_std.asm from one template like the _sr variants

