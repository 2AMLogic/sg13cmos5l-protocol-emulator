# Work Log Archive — 2026-09

Sections moved byte-for-byte from [WORK_LOG.md](../WORK_LOG.md) by `loom-daemon work-docs archive`.

### 2026-09-30

- **PR #59**: RTL: ISA core datapath per DR 0001 + SRAM-macro program memory per DR 0005 (first RTL in this repo)
- **PR #48**: feat: enforce the two-key RATIFY-KEY gate on spec Status flips
- **Issue #45** (closed): The two-key ratification mechanism has no enforcement hook: a spec Status flip can merge with zero RATIFY-KEY reviews
- **Issue #18** (closed): RTL: core datapath per DR 0001 — registers, pin ports, fetch/execute (first RTL in this repo)

### 2026-09-27

- **PR #58**: chore: retire vendored manifests/design-evidence-tiers.md
- **PR #57**: fix: verify signoff baseline via klt signoff --check at v0.6.0 pin
- **PR #56**: chore: replace CI compileall file list with directory form
- **PR #55**: refactor: dedupe flow runners' klt preamble into flow/_klt.sh
- **PR #54**: fix: replace vacuous test-result assertion in npm run test
- **Issue #53** (closed): Replace ci.yml's hand-enumerated compileall file list with directories: it has drifted and skips 2 of 18 scripts
- **Issue #52** (closed): Retire the vendored manifests/design-evidence-tiers.md: the pinned klt now bundles all 11 T1 items
- **Issue #50** (closed): npm run test always exits 1: '! grep -q failure results.xml' matches the failures="0" attribute name
- **Issue #49** (closed): CI job 'klt signoff manifest re-run' has been red on main since before 2026-09-26: a dirty-build fingerprint, not a real drift
- **Issue #47** (closed): Deduplicate the flow runners' klt preamble and netlist-path resolution into one sourced flow/ helper

### 2026-09-26

- **PR #46**: spec: record that the two-key ratification act never ran; reconcile every Status line

### 2026-09-25

- **PR #43**: spec: add DR 0005 taking the SRAM-macro path for program memory
- **Issue #39** (closed): Decision record: program-memory implementation vs the ratified area budget (rows 6/7) — the FF 256x16 memory cannot fit any legal tile count

### 2026-09-23

- **PR #42**: docs: embed fleet burndown chart in README
- **Issue #41** (closed): README: embed the fleet burndown chart (one line)

### 2026-09-22

- **PR #40**: feat(formal): add no_data_dependent_latency formal property with qualification harness
- **PR #37**: feat: add independent UART/SPI/I2C reference models with constrained-random validation (plan section 4)
- **PR #36**: feat(flow): measure the first die-area number via klt place-and-route (row 7)
- **PR #35**: feat(verification): SDF-annotated post-route functional regression (T1 item 7)
- **PR #34**: feat: add DR 0003 firmware assembler with RTL round-trip bench
- **Issue #26** (closed): T1 item 7: the passing gl_test is zero-delay — an SDF-annotated regression is what item 7 actually requires
- **Issue #25** (closed): Verification plan section 4: constrained-random suites and reference models (T1 item 5's bit-exact functional suite)
- **Issue #24** (closed): Verification plan section 2: write the formal properties, starting with no_data_dependent_latency (target-spec row 3)
- **Issue #22** (closed): Firmware: create firmware/ and the assembler per DR 0003 (neither exists)
- **Issue #21** (closed): Target-spec row 7: no die-area number exists on either flow — the <=2x2 tile budget is unverified

### 2026-09-21

- **PR #31**: feat(flow): declare the CMOS5L sta corner set and wire a klt sta corner sweep
- **PR #30**: feat: add 256x16 program memory with serial load-phase protocol and cocotb load test
- **PR #29**: spec: ratify target spec and DRs; install the two-key reviewer variant
- **PR #28**: feat: grade this block's T1 state mechanically via a klt signoff block manifest
- **Issue #19** (closed): RTL: 256x16 program memory + serial load-phase shift-in logic (target-spec row 6)
- **Issue #17** (closed): Ratify the target spec and DR 0001/0002/0003 via the two-key mechanism (T1 item 5's precondition) — and install the ratification tree this repo lacks
- **Issue #16** (closed): Commit a klt signoff block manifest so this block's T1 state is graded, not hand-read

### 2026-09-14

- **PR #15**: feat: add scripts/setup-env.sh to pin klt + cocotb + PDK
- **PR #14**: docs: close out issue #2 — gds workflow now green end to end
- **PR #13**: fix: remove dead venv-reexec code from verification/_repo_utils.py
- **PR #12**: fix: add missing sg13cmos5l_udp.v to gate-level test sources
- **PR #11**: docs: backfill LibreLane cell count for the synthesis-baseline record
- **PR #9**: docs: reconcile gap-to-submission tracker with the landed harness bootstrap (Part of #2)
- **PR #7**: Bootstrap Tiny Tapeout template + klt/cocotb harness (issue #2)
- **PR #4**: docs: ratify target spec, ISA/flow/firmware decision records
- **Issue #10** (closed): Investigate gl_test and viewer job failures in the gds GitHub Actions workflow
- **Issue #8** (closed): Remove dead venv-reexec code in verification/_repo_utils.py: cites nonexistent files/issues
- **Issue #6** (closed): Add scripts/setup-env.sh to pin klt + cocotb + PDK for the verification/ harness
- **Issue #5** (closed): Backfill LibreLane cell count for the harness-bootstrap stub's synthesis-baseline record
- **Issue #2** (closed): Harness bootstrap: Tiny Tapeout CMOS5L template wiring + cocotb bench and synthesis baseline ported from sky130-modexp
- **Issue #1** (closed): Ratify the target spec: protocol emulator ISA — draft spec, ISA / flow-of-record / firmware-toolchain decision records, verification plan, gap-to-submission tracker
