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

### 2026-10-29

- **PR #366**: records: reproduce SRAM-macro DRC findings on the bare macro
- **PR #362**: docs: classify SRAM-macro DRC findings, propose waiver options

### 2026-10-28

- **PR #363**: feat: attest T1 items 1, 9, 10 with klt signoff --attest inventories
- **Issue #361** (closed): T1 grading: attest items 1, 9, 10 with klt signoff --attest instead of hand-written text-list envelopes

### 2026-10-27

- **PR #357**: build: pin klayout-tools to release 0.8.0 and re-mint evidence (item 3 now unmet)
- **Issue #356** (closed): Bump klayout-tools pin b447d8899760 → 0.8.0
- **PR #354**: test: klt erc supply spec and report on the LibreLane GDS
- **PR #352**: feat: generate pre-silicon characterization report and bind it to T1 item 8
- **Issue #349** (closed): T1 item 8 (Characterization report): aggregate per-row results with Fmax, area and power across corners

### 2026-10-25

- **Issue #100** (closed): Auditor Capability Request: Python interpreter unavailable for tool-light validation

### 2026-10-23

- **PR #345**: feat: store bulk evidence in the artifact store, commit manifests
- **Issue #344** (closed): Adopt the common artifact store for sim evidence (manifests in git, bytes via klt artifact)

### 2026-10-21

- **PR #316**: test: run firmware artifact parser self-test in npm run lint
- **Issue #315** (closed): test_firmware_artifacts.py never runs: needs pytest (removed in #62) and isn't in npm run lint

### 2026-10-20

- **PR #340**: docs: correct boot ROM size and cap in rtl/README.md
- **Issue #339** (closed): rtl/README.md: stale boot ROM claim (says 30 words, cap 128; actual 232 words, cap 256)
- **PR #301**: Tooling: manifest-driven lint runner + self-test wiring inventory (#296)
- **Issue #296** (closed): Tooling: replace the 38-command npm lint && chain with a manifest runner that reports all failures and enforces self-test wiring

### 2026-10-17

- **PR #331**: docs: diagnose item 7 unverifiable_provenance cause in manifests README (partial #330)
- **PR #332**: Bump klt pin to b447d889; item 4 LVS now runs and returns mismatch
- **PR #323**: docs: correct README claim that _dut.py is imported by a bench
- **PR #322**: refactor(firmware): generate the four SPI mode programs from one script
- **PR #321**: refactor(firmware): generate nested-WAIT UART programs from one script
- **Issue #325** (closed): Delete unused verification/_dut.py at next re-mint of its hashing records
- **Issue #320** (closed): verification/_dut.py has no caller but README says benches import it; fix doc now, delete at next re-mint
- **Issue #319** (closed): Generate the four SPI mode firmware variants from one generator (as gen_i2c_sr.py does for I2C)
- **Issue #318** (closed): Generate the four nested-WAIT UART firmware variants from one generator (as gen_i2c_sr.py does for I2C)

### 2026-10-14

- **PR #312**: Firmware: SPI modes 1/3 functional-burst IN placed 4 cycles after the MISO launch edge (#309)
- **PR #311**: refactor(verification): share mutant-runner scaffolding across ten *_mutants.py scripts
- **PR #310**: Verification: rst_n release-offset bench under SDF back-annotation (row 14) (#305)
- **Issue #309** (closed): Firmware: SPI modes 1/3 functional burst samples MISO one core cycle after the peripheral's launch edge
- **Issue #305** (closed): Verification: rst_n release-offset bench under SDF back-annotation (row 14, split from #300)
- **Issue #295** (closed): Consolidate duplicated runner scaffolding across ten verification/*_mutants.py scripts

### 2026-10-13

- **PR #308**: Record rst_n recovery/removal timing at all reset flops (#300)
- **PR #307**: Spec: DR 0021 direct sampling of asynchronous pins by IN (#303)
- **PR #302**: Spec: second ratification batch worksheet and RTL-citation checker (#299)
- **PR #298**: Formal: unbounded proof for no_data_dependent_latency on the real core (#293)
- **PR #297**: CI: wire test_check_docs_issue_states.py into npm run lint
- **Issue #303** (closed): Spec: no decision record covers direct (unsynchronized) sampling of asynchronous pins by IN
- **Issue #300** (closed): Verification: no evidence for rst_n release timing under real delays (row 14 recovery/removal gap has no open issue)
- **Issue #299** (closed): Spec: prepare the second ratification batch (the still-Proposed DRs and rows 13-14 the shipped design depends on) ahead of 2027-01-18
- **Issue #294** (closed): CI: wire scripts/test_check_docs_issue_states.py into npm run lint (the only unwired script self-test)
- **Issue #293** (closed): Formal: close the unbounded proof for no_data_dependent_latency (row 3)

### 2026-10-12

- **PR #292**: Bump klt pin to f979a965 (klayout-tools#2720) with re-minted evidence
- **PR #291**: docs: point PDK link at IHP-Open-PDK subtree and note klt/TT PDK revision split
- **PR #288**: Firmware: SPI mode-0 three-byte burst under one CS, graded against the reference model (#286)
- **PR #287**: ci: scheduled digest issue-state check; fix gap digest row 10
- **PR #284**: Firmware: 434 cycles/bit UART transmitter with drift evidence (#281)
- **PR #283**: Add a checked current-reading digest atop gap-to-submission.md
- **PR #279**: docs(spec): dispose of the ratification keys' non-blocking notes on rows 1-12 (#271)
- **Issue #289** (closed): Bump klt pin to a klayout-tools commit containing #2720 (IHP-Open-PDK fetch)
- **Issue #286** (closed): Firmware: SPI multi-byte burst under one CS (target-spec row 11 caveat) graded against the reference model
- **Issue #285** (closed): CI: run the digest issue-state check on a schedule — the gap digest already cites a closed issue as open
- **Issue #282** (closed): Add a checked current-reading digest atop gap-to-submission.md
- **Issue #281** (closed): Firmware: UART transmitter at 434 cycles/bit (115,200-class) with drift evidence
- **Issue #271** (closed): spec: the ratification keys' non-blocking notes on rows 1–12 (PR #242)
- **Issue #243** (closed): Formal: prove ACK-window sampling and NACK handling for shipped I2C firmware
- **PR #277**: Move the generated i2c_fast_sr* programs to the 70/55 Fast split (#276)
- **PR #240**: docs: cite live evidence records in docs/submission; lint superseded citations (#238)
- **Issue #276** (closed): Move the generated i2c_fast_sr* programs to the 70/55 Fast split (zero t_LOW margin at 65/60)
- **Issue #238** (closed): docs/submission/verification.md cites superseded evidence records (§3.2/§3.3)

### 2026-10-11

- **PR #270**: Prove corrected I2C controller-write ACK windows and address-NACK STOP (#259)
- **PR #269**: docs: R3 update, what the precheck DRC covers (#257)
- **PR #268**: ci: pin tt-gds-action to a commit SHA and lint it (R2)
- **PR #242**: spec: two-key act — flip target spec and DRs 0001-0004 to Ratified (#44)
- **Issue #259** (closed): Prove corrected I2C controller-write ACK windows and address-NACK STOP
- **Issue #257** (closed): Confirm precheck is a sufficient DRC gate: in-flow Magic/KLayout DRC are both off (submission risk R3)
- **Issue #231** (closed): Pin tt-gds-action to a commit SHA and lint against floating refs (submission risk R2)
- **Issue #44** (closed): Two-key ratification has never run: zero RATIFY-KEY reviews exist, so target-spec + DRs 0001-0004 are 'Ratified' by assertion
- **PR #264**: Sample I2C controller-write ACK inside the ninth SCL high
- **PR #260**: Open-drain pad data tied low (DR 0020) and LibreLane timing repair: slow-corner margin +5.8 ns, no slew violations (#244, #246)
- **PR #255**: docs(submission): reconcile D2/D3 and add judge quickstart (#251)
- **PR #253**: fix: portable bench list read and README timing wording (#241)
- **PR #250**: docs: judge-facing architecture and ISA document with a drift checker (#230)
- **PR #249**: spec: DR 0001 dated amendment for run-time uio direction (#44, ruling 3)
- **PR #248**: boot: UART frame carries a count-complement byte checked before any word is committed (#211, DR 0013 F8)
- **PR #247**: firmware: PS/2 device on open-drain CLK/DATA for row 13's stretch column (#235)
- **PR #245**: Opt-in protocol suite for the routed SDF runner (harness increment of #217)
- **PR #239**: spec: DR 0001 fetch-ahead amendment; DRs 0006/0007 agree with DR 0009 (#85 items 1, 4)
- **PR #229**: Include independent host-load replay benches in the RTL CI gate
- **PR #227**: Pace Standard-mode I2C at 500-cycle clocks and bound the full SCL period (#125)
- **Issue #258** (closed): Move Standard/Fast controller-write ACK samples into ninth SCL high
- **Issue #252** (closed): Review scoped shell-assignment resolution in worktree write guard
- **Issue #251** (closed): Reconcile submission D2/D3 readiness and link the judge toolchain quickstart
- **Issue #246** (closed): LibreLane: slow-corner setup margin fell to +1.9 ns and two max-slew violations appeared with the 232-word boot ROM (#211)
- **Issue #244** (closed): Open-drain uio pins drive HIGH for ~100 ps on release under routed delay (uio_oe derived from uio_out)
- **Issue #241** (closed): run-rtl-benches.sh uses mapfile (bash ≥4): breaks local runs under macOS's bash 3.2; README wording nit
- **Issue #235** (closed): Row 13 stretch: a protocol in a role or pin direction the core protocols never use (PS/2, SWD target, MDIO PHY side)
- **Issue #230** (closed): Submission D2: write the judge-facing architecture and ISA document
- **Issue #225** (closed): Include independent host-load replay benches in the RTL CI gate
- **Issue #217** (closed): Run protocol firmware waveform checks on the routed SDF corner sweep
- **Issue #211** (closed): UART load: count byte is outside the CRC; a one-bit count flip can ACK and RUN a truncated image (DR 0013 F8)
- **Issue #125** (closed): I2C Standard-mode: reconcile the 435-cycle firmware clock with the proposed 100 kHz target
- **Issue #85** (closed): spec: fix the eight findings that stopped the two-key ratification of PR #84 (fetch model, SPI sketch, row 10 source and four other citations)
- **PR #236**: Row 13: WS2812 chosen after the ISA freeze (DR 0018), firmware + independent WS2812B model at RTL and gate level (#141)
- **PR #234**: DR 0013 layer 1 after the #166 ruling: loadseq zero refusal, readout load roles (#218)
- **Issue #218** (closed): DR 0013 layer 1 after the #166 ruling: loadseq refuses all-zero images, record the CRC-0 gap, findings 3 and 4
- **Issue #141** (closed): Row 13: freeze the submission ISA, then demonstrate a protocol the chip was not designed for (WS2812 / 1-Wire / DMX512)

### 2026-10-10

- **PR #233**: spec: freeze the submission ISA (DR 0017) with a sha256 check (#141 part 1)
- **PR #232**: Buffer all SRAM macro inputs in the LibreLane flow (#201)
- **PR #228**: Gate gl_test on repository-owned GL results validation
- **PR #221**: Submission D4: judge-facing verification write-up
- **PR #212**: Build DR 0015's P1 (CRC/LFSR step) and P2 (NRZI + bit-stuff) in control space 0x10-0x19 (#208)
- **PR #167**: feat: show PM_CRC on uo_out during the serial load so the host can verify before running (DR 0013 layer 1)
- **PR #224**: CI: cancel in-progress only for pull_request events
- **PR #222**: docs: judge-facing AI-use narrative (submission D5)
- **PR #220**: Reject contradictory and empty JUnit results in check_test_results.py
- **PR #210**: Boot firmware: UART load over the demo board's USB bridge (strap 00) with an independent host model (#139)
- **PR #209**: Add UART RX to the constrained-random regression and gate-level firmware run (#192)
- **PR #207**: spec: DR 0016 rules the four ISA details DR 0001 leaves open (Proposed)
- **PR #206**: Bind T1 items 1, 2, 9 and 10 to audited artifacts; klt pin to v0.7.0 (#83)
- **PR #172**: feat: fail lint on a new file with an absolute home-directory path
- **Issue #223** (closed): CI: preserve started main verification runs during merge bursts
- **Issue #219** (closed): Re-mint stale evidence records and signoff baseline for PR #212 after #139 merge
- **Issue #216** (closed): Gate the Tiny Tapeout gl_test job on repository-owned XML result validation
- **Issue #214** (closed): Submission D4: distill current verification evidence into a judge-facing write-up
- **Issue #208** (closed): Build DR 0015's admitted primitives P1 (CRC/LFSR step) and P2 (NRZI + bit-stuff) in control space 0x10–0x1F
- **Issue #201** (closed): LibreLane max-slew violation on an SRAM macro input pin (A_DIN[0], then A_WEN) after the UART-load ROM re-roll
- **Issue #137** (closed): DR 0013 layer 1: expose PM_CRC on uo_out during serial load so the host can verify before running
- **Issue #215** (closed): Reject contradictory and empty JUnit results in check_test_results.py
- **Issue #213** (closed): Submission D5: write the judge-facing AI-use narrative
- **Issue #203** (closed): Spec: DR 0001 leaves SUB's C polarity (an RTL pin) and three SHF/logic flag details open; ratify or mark unspecified
- **Issue #192** (closed): Verification: add UART RX to the constrained-random regression and gate-level firmware run
- **Issue #166** (closed): DR 0013 layer 1: rule on the four findings from the #137 build (row 14(b) vs the uo_out readout, CRC init 0, doubled-edge wording, DR 0010 load roles)
- **Issue #139** (closed): Boot firmware: UART load over the demo board's USB bridge (TT option B pins) with an independent host model
- **Issue #86** (closed): Two committed LVS error records contain an absolute home-directory path
- **Issue #83** (closed): signoff: bind T1 items 1, 2, 9 and 10 to audited artifacts (klayout-tools#2718 landed)
- **PR #202**: Run the post-layout SDF bench at the SDC's IO timing: 12 pass + 1 skip at all corners (#106)
- **PR #204**: Verification: independent ISA reference simulator with per-edge lockstep co-simulation (#152)
- **PR #200**: Warm start refuses a zero signature (DR 0013 F1, option 4)
- **PR #199**: Repair the SRAM A_REN max-slew with a LibreLane-only drive buffer (#173)
- **PR #198**: spec: fix six of the PR #84 two-key findings (SPI sketch, row 4 State, rows 1/2/7/8/9/10/12 citations)
- **PR #197**: docs: one device on the uio header at a time (#196)
- **PR #188**: feat: SPI-flash boot from the Tiny Tapeout QSPI Pmod (DR 0013 strap 01) with an independent flash model (#140)
- **PR #194**: Add stale-record report and re-mint helper (#193)
- **PR #191**: Host-side direct-load pin-sequence generator and RTL replay (#118)
- **PR #190**: Move UART RX from ui_in[0] to ui_in[1] (DR 0010 target pin plan)
- **PR #189**: check_records.py hardening: gitlinks and meta.experiment (#187)
- **PR #186**: CI: measure formal gate on hosted runner; keep manual-dispatch (#122)
- **PR #185**: verification: re-run klt DRC/LVS on the current GDS and re-point signoff items 3, 4, 7 (#158)
- **PR #183**: check_records.py: key the freshness exemption on (experiment, record_id) and re-mint the 3 hidden-stale records
- **PR #181**: Move SPI and I2C firmware to the Tiny Tapeout Pmod pins (DR 0010 target; part of #155)
- **PR #180**: spec: target-spec rows 1, 8, 12 cite live I2C records and the pad model (#164)
- **PR #179**: feat: grade UART frame pitch so 0xFF frames cannot hide drift (#97)
- **PR #176**: Reset/power-up/reselect: gate-level X and seeded-random init bench, reset-coverage listing (row 14)
- **PR #175**: spec: DR 0012 area figures, I2C preamble order, and the RTL's choices
- **PR #174**: fix(asm): WCTL RUN makes every address a control-state merge point (#161)
- **PR #163**: test: run the I2C evidence through the real uio_oe on a silicon-true pad model
- **Issue #106** (closed): Post-layout SDF: make the core bench drive/sample alignment SDF-aware (annotated run passes 1/13)
- **Issue #152** (closed): Verification: independent ISA reference simulator with lockstep co-simulation against the core RTL
- **Issue #168** (closed): DR 0013 warm start: the all-zero image verifies (CRC seed 0x0000); decide seed, magic word, or accept
- **Issue #173** (closed): LibreLane max-slew violation is on the SRAM macro's A_REN pin (new with the boot ROM read gate, #138)
- **Issue #196** (closed): Design: the QSPI flash Pmod (strap 01) and the SPI/I2C profiles share uio[0..3]; decide the rule and record it in DR 0010/0013 and info.md
- **Issue #124** (closed): Auditor: retain detached scratch checkout force-op guard
- **Issue #140** (closed): Boot firmware: SPI-flash boot from the Tiny Tapeout QSPI Pmod with an independent flash model
- **Issue #193** (closed): Records: re-mint helper and stale-record report for check_records.py freshness failures
- **Issue #187** (closed): check_records.py hardening: clean error for gitlinks under records/, check meta.experiment against directory
- **Issue #184** (closed): Re-mint PR #181's stale evidence records after rebasing onto main
- **Issue #178** (closed): Move UART RX from ui_in[0] to ui_in[1] (DR 0010 target pin plan; UART half of #155)
- **Issue #177** (closed): Re-mint the records that hash firmware/tools/asm.py on the post-#163/#175 tree (follow-up to PR #174)
- **Issue #164** (closed): target-spec rows 1, 8 and 12: State cells still cite superseded I2C records and say uio_oe is fixed to 0
- **Issue #161** (closed): asm lint: a WCTL RUN landing between a control-register rewrite and its readback is not treated as tainted
- **Issue #159** (closed): DR 0012: correct the area estimate, state the I2C preamble order, and decide the points the RTL had to choose
- **Issue #158** (closed): Signoff manifest, klt DRC/LVS and the gap tracker still describe the layout from before the control space
- **Issue #157** (closed): check_records.py: freshness exemption keyed on record ID alone hides stale live records in other experiments
- **Issue #155** (closed): Move firmware profiles to the Tiny Tapeout-aligned pin plan after #135 (UART RX ui_in[1], SPI and I2C on the uio Pmod rows)
- **Issue #136** (closed): Verification: silicon-true uio pad model; re-run I2C evidence through the real uio_oe (today silicon cannot drive an I2C line)
- **Issue #131** (closed): Verification: prove every flop reaches a known state from rst_n alone (gate-level X/random-init run; post-deselect safe idle)
- **Issue #123** (closed): Auditor: guard rejects scoped worktree writes through shell variables
- **Issue #122** (closed): CI: assess provisioning the formal mutant gate
- **Issue #118** (closed): Host-side program loader: generate the load-phase pin sequence from firmware images for a physical Tiny Tapeout board (none exists)
- **Issue #97** (closed): UART reference model: drift check is blind to frames with no late edge (e.g. payload 0xFF)

### 2026-10-09

- **PR #171**: spec: reconcile DR 0015 with the baseline-only DR 0011
- **PR #170**: docs(spec): record in DR 0010 that the UART RX debug writes drive no pad under DR 0012
- **PR #169**: feat: boot ROM, fetch-source switch and warm start; MODE-low no longer runs uninitialized SRAM (DR 0013 layer 2)
- **Issue #156** (closed): DR 0015 still describes DR 0011 as a defer verdict; reconcile it with the baseline-only DR 0011
- **Issue #154** (closed): UART RX bench-debug writes to UIO_OUT would pull uio[0]/uio[7] low under an open-drain mask
- **Issue #138** (closed): DR 0013 layer 2: boot ROM + fetch-source switch + warm start; MODE-low no longer runs uninitialized SRAM (row 14c)
- **PR #162**: refactor(verification): share firmware hex and cycle-report parsers
- **PR #160**: feat: implement DR 0012 control space with runtime uio direction
- **PR #128**: docs(spec): DR 0011 current-ISA baseline schedules for low-speed USB and 10BASE-T (verdict in DR 0015)
- **PR #148**: docs(spec): required external parts, TT Pmod pinout alignment, pad-speed claims unverified
- **PR #151**: spec: reconcile target-spec State cells (rows 1, 6, 10-12) with the evidence records
- **PR #153**: spec: DR 0015, stretch protocols with protocol-neutral ISA primitives (Proposed)
- **PR #150**: docs: judge-facing submission tracker (#134)
- **PR #149**: Pin roles: inventory UART RX/low-baud firmware in DR 0010 and run the checker in lint
- **PR #147**: spec: DR 0014, what area beyond 2x2 buys (Proposed)
- **PR #127**: formal: pin_write_latency on the real core (verification-plan 2.2)
- **PR #146**: spec: land the target-spec / verification-plan / tracker half of #144
- **PR #144**: spec: respond to the organizers' 2026-10-09 entrant update (DR 0012 control space, DR 0013 loading, rows 13-14)
- **PR #96**: Firmware: UART receive path and low-baud (9600) with RX bench (rows 1, 10)
- **Issue #115** (closed): Consolidate firmware-bench hex and cycle-report parsers while preserving caller semantics
- **Issue #135** (closed): RTL: implement DR 0012's control space (WCTL/RCTL, runtime uio direction, program-memory access, PM_CRC, RUN) + assembler + formal + bench
- **Issue #109** (closed): Decision record: admit or defer the stretch protocols (low-speed USB, 10BASE-T) against the ISA cycle budget — row 2's entry condition is unevaluated
- **Issue #133** (closed): I/O: required external parts on a Pmod (I2C pull-ups close DR 0008 item 1), align pinout with TT recommended Pmods, mark pad-speed claims unverified
- **Issue #142** (closed): Spec: reconcile target-spec State cells (rows 1, 6, 10-12) with the evidence records — they still read 'no firmware'
- **Issue #130** (closed): Stretch protocols: rescope DR 0011 around protocol-neutral ISA primitives (CRC/LFSR, NRZI/bit-stuff, Manchester, clock recovery) instead of a plain defer
- **Issue #134** (closed): Submission tracker: map each required deliverable (arch/ISA doc, toolchain+examples, verification + AI-use write-ups, unplanned-protocol demo) to a judge-facing artifact
- **Issue #143** (closed): check_protocol_pin_roles.py fails on main: four UART firmware files missing from DR 0010's inventory; checker not in lint
- **Issue #129** (closed): Area: decide what tiles beyond 2×2 buy in flexibility (6×4 guaranteed, 8×4 expected mid-Oct) — revisit row 7 / DR 0005 Axis 2
- **Issue #116** (closed): Formal: complete deferred pin_write_latency checks on the real core outputs
- **Issue #132** (closed): Loader is submission-critical: program is lost on every deselect — re-tier #118 and target the demo board's MCU
- **Issue #91** (closed): Firmware: UART receive path and low-baud (9600) case with RX jitter bench (rows 1, 10)
- **Issue #82** (closed): T1 item 4: re-run klt lvs on the routed GDS now that klayout-tools#2656 and #2657 are fixed
- **Issue #90** (closed): Formal: run no_data_dependent_latency against the real rtl/protocol_core.v (row 3's remaining scope is tracked nowhere)
- **Issue #92** (closed): Firmware: I2C repeated-START (t_SU;STA), controller-read and clock-stretch cases (row 12 reason a)
- **Issue #93** (closed): Verification §4: seeded constrained-random regression of generated firmware on the real core, graded by the independent models
- **Issue #94** (closed): Decision record: pin roles for ui_in/uo_out/uio per protocol (row 5; unblocks DR 0008's open-drain mask) plus a drift checker
- **Issue #101** (closed): Auditor guard telemetry: worktree-write-confinement-unresolved-var false positives
- **Issue #102** (closed): Post-layout: refresh SDF regression evidence for the SRAM-backed ISA core
- **Issue #103** (closed): CI: discover all committed firmware images for freshness checks
- **Issue #104** (closed): Verification: seed I2C read and clock-stretch scenarios on the real core
- **Issue #108** (closed): Verification: run the committed UART/SPI/I2C firmware against the synthesized gate-level netlist (verification-plan §3 is only smoke-tested today)
- **Issue #110** (closed): Docs: docs/info.md datasheet documents none of the shipped protocol firmware, with a drift check against the committed images
- **Issue #114** (closed): Consolidate duplicated firmware-bench repository-root discovery
- **Issue #117** (closed): CI: run the RTL-level cocotb benches (no PDK) on every PR — today only the template's 8-instruction test and the record linter gate merges
- **PR #89**: T1 item 4: bump klt pin to 6457a605 and re-run LVS on the routed GDS (#82)
- **PR #95**: Formal: run no_data_dependent_latency on the real protocol_core (#90)
- **PR #98**: feat(verification): seeded constrained-random DUT regression of generated firmware (#93)
- **PR #99**: Firmware: I2C repeated-START, controller-read and clock-stretch cases (#92)
- **PR #105**: ci: discover all committed firmware images for freshness checks
- **PR #107**: Post-layout: SDF regression of the SRAM-backed ISA core (annotated, bench fails 1/13) (#102)
- **PR #111**: Verification: seed I2C read and clock-stretch scenarios on the real core
- **PR #112**: docs: protocol datasheet with firmware table, run recipes, provisional pins, drift check
- **PR #113**: feat(verification): firmware benches on the LibreLane gate-level netlist (#108)
- **PR #119**: refactor(verification): share firmware-bench repo-root discovery
- **PR #120**: spec: Proposed DR 0010 protocol pin roles plus drift checker
- **PR #121**: ci: run the RTL-level cocotb benches (no PDK) on every PR

