# How AI was used to build this design

## What the checks caught on the 1,024-word design

On 28 December 2026 we compared the published register table with the
assembler and the independent instruction model. The
[architecture check](../../scripts/check_architecture.py) exposed ten missing
controls. One test also used `0x20` as an example of an unassigned address.
That address now selects program pages. S.5 reserved `0x2A` after the
counter. In [S.6](architecture.md) it selects the first recorder.
The gap at `0x30` and addresses from `0x3C` remain reserved.

A second example comes from the [FPGA trace audit](../../verification/records/fpga-16-protocol-saleae/records/20261231-161727-b93efb21e.md).
Counting JTAG clock edges let a corrupted bit pass. The revised checker
also reads the shifted bits and checks the timing. The team reran it on
the same archived traces and rejected all 92 damaged or mismatched cases
across the protocol suite. A [separate two-board decoder](../../verification/records/fpga-twoboard-host-txn/records/20261230-213000-4f54cc5.md)
reconstructed transactions from the pins and rejected all 37 damaged
examples. Both endpoints used our firmware. These results leave third-party
interoperability open.

## Summary

AI agents (driven by the [Loom](https://github.com/rjwalters/loom) orchestrator
and attended multi-agent engineering sessions) wrote the specification, the
decision records, the RTL, the passive silicon artwork, the assembler and
firmware, the Lean and RTL proofs, simulation benches, independent
reference models, the Digital Twin HIL and Lattice ECP5 FPGA twin,
the CI checks, and the documentation, including
this file. A human operator set the architectural and governance direction,
adjudicated operator-reserved decisions, and held the credentials agents do not
hold.

**Release S.3 ratified target rows 1–14 and 23 decision records
(`DRs 0001–0005, 0007–0008, 0010, 0012–0018, 0020–0027`)** via
two-key (`RATIFY-KEY`) review. Early in the project, the two-key mechanism did
not run when first claimed ([DR 0006](../../spec/decision-records/0006-two-key-ratification-never-ran.md)),
and when first executed on PR #84 both keys refused release. Subsequent fixes
and four completed two-key acts — PR #242 ([DR 0009](../../spec/decision-records/0009-two-key-ratification-act.md),
rows 1–12 and DRs 0001–0004), PR #483 ([DR 0026](../../spec/decision-records/0026-adopt-8x4-allocation.md),
`8×4` `ttihp27a` allocation), PR #826 ([DR 0027](../../spec/decision-records/0027-multi-engine-8x4-architecture.md),
4-engine concurrent architecture), and Release `S.3`
([DR 0028](../../spec/decision-records/0028-second-two-key-ratification-act.md),
rows 13–14 and DRs `0005, 0007–0008, 0010, 0012–0018, 0020–0025`) — bound the
specification at that release. [DR 0037](../../spec/decision-records/0037-program-pages-shared-buffer-and-cycle-counter.md)
covers the later memory expansion and was ratified on PR #1089. Ratifying a target
and demonstrating it are separate decisions.

## Who acted, as the forge records it

| Actor | What the record shows |
|---|---|
| `loom-fleet-dispatch[bot]` (GitHub App) | Opened 99 of the 130 merged PRs, and posts the Loom role comments (Curator, Champion, Judge, Doctor) on issues and PRs. |
| `rjwalters` (the operator's account) | Opened the other 31 merged PRs. Their bodies carry the Claude Code footer (for example #160, #163, #198, #207), so agent sessions run under the operator's account also open PRs. The forge record does not separate which actions under this account were typed by the human. |
| `2am-ee-key[bot]`, `2am-market-key[bot]` | Separate GitHub Apps that hold the two ratification keys. They have posted formal reviews on two PRs: #84 (both requested changes) and #242 (first the market key approved and the EE key requested changes; at the final head both approved, and it merged). |
| Git commit author names | These come from host git configuration (`Robb Walters`, `Loom CI`, `Loom Auditor`, and others). They do not record which role, or whether a human, produced a commit. |

Two things follow. First, one App identity both authors and approves most
work, so "reviewed by a different agent" means a different session and role
prompt, not a different forge principal. Second, PRs #84 and #242, the two two-key acts, are the only
PRs in the repository's history with a formal GitHub review, and only the
key Apps posted them. Judge verdicts are posted as PR comments.

## The development loop

**Intended workflow** (Loom's role definitions, and
[`spec/verification-plan.md` § 5](../../spec/verification-plan.md#5-ai-agent-evidence-process)):

1. A Curator or Architect writes an issue. A Champion checks it against a
   fixed rubric and promotes it (`loom:issue`).
2. A Builder claims it and works in an isolated git worktree. It opens a PR
   with `Closes #N` and `loom:review-requested`.
3. A Judge reviews the PR against the issue's acceptance criteria. It either
   approves or requests changes. A Doctor addresses requested changes.
4. A Champion merges an approved PR. CI must be green.
5. Any change to the spec goes through a decision record in `spec/`. A
   decision record binds only after two-key ratification.

**One observed instance, end to end:** issue #139 (UART boot loader), PR #210.

- The Judge requested changes with a concrete counterexample. A one-bit flip
  in the frame's count byte was still accepted, because the count lies
  outside the CRC.
- The Doctor reproduced the counterexample on the RTL and accepted the
  finding. It added a bench that pins the behaviour, and recorded it as
  finding F8 in
  [DR 0013](../../spec/decision-records/0013-program-loading.md). The
  wire-format fix is a spec change, so the Doctor did not slip it in.
- The Judge's re-review then failed the PR on a mechanical point: the CI
  record check found a stale hash and a missing provenance line.
- The Doctor re-minted the
  [record](../../verification/records/boot-uart/records/20261010-223341-e74d2b6.md) <!-- superseded-ok: the record that PR #210's review actually re-minted, cited as history -->.
  The Judge checked the hashes byte for byte and approved, and the PR merged.
- The fix went to the operator as a ranked decision (#211). The operator
  chose a count-complement byte; the frame became `0xA5`, `N-1`, `~(N-1)`,
  payload, CRC-16, the boot ROM checks the complement before it commits a
  word, and the bench that had pinned the acceptance now asserts rejection of
  every single-bit flip of the count and complement bytes (DR 0013, dated
  entry 2026-10-11).

Steps 1 to 4 are visible in issue and PR comments throughout the history. We
have not audited every merged PR for a Judge verdict. Step 5's ratification
half is the part that did not work until 2026-10-11; see below.

## Checks that are mechanical

These run without anyone's judgement. A failure blocks a green CI run.

| Check | Where | What it enforces |
|---|---|---|
| Evidence records (lint + append-only) | `records` job in [`ci.yml`](../../.github/workflows/ci.yml), [`verification/check_records.py`](../../verification/check_records.py) | Record schema and input hashes. Records are never edited or deleted, and a stale record must be re-minted, not patched. The convention is [`verification/README.md`](../../verification/README.md). |
| RTL cocotb benches (no PDK) | `rtl-benches` job, [`scripts/run-rtl-benches.sh`](../../scripts/run-rtl-benches.sh) | Every PDK-free bench passes on every PR. |
| klt signoff manifest | `signoff` job, [`manifests/`](../../manifests/README.md) | The T1 evidence-tier grade is re-rendered by a tool from the committed manifest, not written by hand. |
| Two-key gate | [`ratification-gate.yml`](../../.github/workflows/ratification-gate.yml), [`docs/ratification-gate.md`](../ratification-gate.md) | No `spec/` `Status:` line can flip to `Ratified` unless the carrying PR has both `RATIFY-KEY` reviews. Each review must come from a distinct reviewer, and neither may come from the PR's author. |
| Tiny Tapeout sign-off & ECP5 FPGA twin | [`gds.yaml`](../../.github/workflows/gds.yaml), [`test.yaml`](../../.github/workflows/test.yaml), [`fpga.yaml`](../../.github/workflows/fpga.yaml) | The competition's LibreLane `8×4` `gds`, `precheck`, `gl_test`, and `viewer` jobs plus the 50 MHz Lattice ECP5 (`LFE5U-25F`) bitstream build and loopback test. |

Two limits apply. The formal gate (`formal` job) runs only on manual
dispatch, not on every PR. As recorded on #44 on 2026-10-08, the two-key gate
reports but is not a required check on `main`.

## How evidence is kept honest

- **No claim without a recorded run.** There are 36 record kinds under
  [`verification/records/`](../../verification/records/), indexed in
  [`manifests/evidence/testbenches.txt`](../../manifests/evidence/testbenches.txt).
  Each record names its command, tool versions and input hashes.
- **Failures are recorded, not hidden.** PR #107 committed a post-layout run
  that **failed** 12 of 13 tests at every corner, and left every assertion
  unchanged:
  [record](../../verification/records/post-layout-sdf-regression/records/20261009-103407-9716a9e.md) <!-- superseded-ok: history of the failed-then-fixed record chain -->.
  The cause was diagnosed as stimulus and sampling racing the routed delays.
  The failure was kept. As the design moved on, it was re-run on each later
  netlist and re-recorded five more times, still failing 12 of 13, each record
  superseding the one before by reference. PR #202 then drove the unmodified
  bench file at the flow's own SDC timing, on the design current at the time,
  which gave 12 passes and 1 skip:
  [record](../../verification/records/post-layout-sdf-regression/records/20261010-102552-d43f89c.md) <!-- superseded-ok: history of the failed-then-fixed record chain -->.
  That record supersedes the last failing one
  ([`704a3fb`](../../verification/records/post-layout-sdf-regression/records/20261010-083555-704a3fb.md) <!-- superseded-ok: history of the failed-then-fixed record chain -->),
  whose netlist it shares. That core regression used GDS run 38044212536
  (netlist SHA-256 `027f17bd…`). The S.6 six-SRAM 1,024-word design ran UART TX,
  UART RX, SPI and I²C on the final netlist from GDS run 52719069817 (`7603db69…`).
  All four protocols passed at all three corners. [Protocol regression
  record](../../verification/records/post-layout-sdf-regression/records/20261231-161727-b93efb21e.md).
- **Independent references.** Protocol firmware is graded against separately
  written reference models
  ([record](../../verification/records/protocol-reference-models/records/20261127-071837-c9ac5e0.md)).
  The core is checked edge by edge against an independent instruction-set
  simulator written from the decision records (PR #204,
  [record](../../verification/records/isa-lockstep/records/20261011-182004-080e6be.md) <!-- superseded-ok: the record live at the main this page reviews; re-minted for issue #271 when DR 0001 gained dated notes -->).
  The control space is checked with mutants
  ([record](../../verification/records/control-space/records/20261231-161229-b93efb2.md)).
- **Two flows, both named.** Every number is attributed either to the
  competition's LibreLane flow or to this program's klt flow, per
  [DR 0002](../../spec/decision-records/0002-flow-of-record.md).

## Agent verdict versus operator decision

An agent's approval is a quality verdict. It does not bind the spec, and it
does not stand in for a decision reserved to the operator. The ratification
history is the case where this mattered.

| Date | Event |
|---|---|
| 2026-09-21 | PR #29 flipped five `Status:` lines to `Ratified` and merged with **zero** reviews. A sweep comment on the PR had just stood the merge down for lack of key reviews, and the PR merged 4 min 37 s later. The Judge's approval was the only gate, and it was treated as enough. |
| 2026-09-26 | [DR 0006](../../spec/decision-records/0006-two-key-ratification-never-ran.md) (PR #46, issue #44) recorded that the act never happened, and reset every affected status to `Proposed`. The original text was kept in place. DR 0006 ratified nothing, and it routed the question of whether separate agent sessions count as independent key holders to the operator instead of answering it. |
| 2026-09-30 | PR #48 added the two-key gate, so that the next attempt would fail CI rather than rely on a PR comment (issue #45). |
| 2026-10-02 | A comment on #44 under the operator's account recorded that the independence question had been settled at fleet level: keys are held by dedicated GitHub Apps, not the dispatch identity. That ruling lived outside this repository until DR 0009 recorded it. |
| 2026-10-08 | The ceremony ran on PR #84. The EE key answered `request-changes`; it had written its own Icarus testbench and found statements in DR 0001 that the RTL contradicts. The market key answered `uncompetitive`, because row 10's cited source does not support the row. **Release was refused.** |
| 2026-10-10 | PR #198 fixed six of the findings. Issue #85 lists all eight. |
| 2026-10-11 | Issue #85 closed (03:24Z). The second act opened as draft PR #242 (03:31Z). PR #84 was closed unmerged (06:02Z). On #242 the market key approved (07:29Z) and the EE key requested changes (07:33Z); its branch addressed the EE findings (`080e6be8`, 18:13Z). At the head `26297b9e` the EE key answered `approve` (20:51Z) and the market key `adequate-for-catalog` (20:53Z); PR #242 merged as `72f48153` (20:57Z) and #44 closed. The target spec's rows 1-12 and DRs 0001-0004 are **Ratified**; [DR 0009](../../spec/decision-records/0009-two-key-ratification-act.md) records what binds, and that one coordinating session dispatched both key agents (a recorded limit on independence). |
| 2026-12-11 | PR #483 ratified [DR 0026](../../spec/decision-records/0026-adopt-8x4-allocation.md) (`tiles: "8x4"`, `ttihp27a` SHA pin) after independent `EE-Key` (`approve`) and `Market-Key` (`competitive`) reviews verified the published November 9th competition rule update and `8×4` `gds`/`precheck` sign-off. |
| 2026-12-12 | PR #826 ratified [DR 0027](../../spec/decision-records/0027-multi-engine-8x4-architecture.md) (4-engine concurrent `8×4` architecture keeping `rtl/protocol_core.v` byte-identical, `0` `max_slew`/`max_cap`/`max_fanout`, `+6.706 ns` setup / `+0.0691 ns` hold) with `EE-Key` `approve` and `Market-Key` `competitive` reviews; two advisory doc polish items (`F1` 1-ULP core-area rounding, `F2` `Metal2`/`Metal3` owl-artwork prose) were folded into Release `S.3`. |
| 2026-12-12 | The Release `S.3` carrying PR executed Batch-2 ratification ([DR 0028](../../spec/decision-records/0028-second-two-key-ratification-act.md), [`spec/ratification-batch-2.md`](../../spec/ratification-batch-2.md)): after answering all five `amend first` prerequisites from committed `8×4` measurements, `EE-Key` and `Market-Key` reviews bound target-spec rows 13–14 and DRs `0005, 0007–0008, 0010, 0012–0018, 0020–0025`, leaving only baseline worksheet DR 0011 explicitly deferred past `2027-01-18`. |

As of this writing the key reviewers are agent skills
([`ratification/ee-key/SKILL.md`](../../ratification/ee-key/SKILL.md),
[`ratification/market-key/SKILL.md`](../../ratification/market-key/SKILL.md))
running under separate identities. **No independent human engineering review
of this design has taken place, and we do not claim one.**

Other operator decisions on record:

- Closing PR #38 (a flip-flop program memory at 1306 % utilisation) in favour
  of the SRAM macro.
- The `loom:operator-only` hold on #44.
- Holding the key-App credentials, which fleet workers do not have.

## Upstream tooling friction

When `klt` (klayout-tools) lacked something or got it wrong, agents filed a
public issue at `2AMLogic/klayout-tools` describing the tool gap without
design detail. Representative issues:

- Fixed upstream:
  - no IHP CMOS5L platform entry, and standard-cell naming assumptions that
    rejected the library ([#1784](https://github.com/2AMLogic/klayout-tools/issues/1784),
    [#1786](https://github.com/2AMLogic/klayout-tools/issues/1786))
  - an extraction deck that read pin labels from one layer purpose only
    ([#2656](https://github.com/2AMLogic/klayout-tools/issues/2656))
  - SDF-annotation parsing problems
    ([#1136](https://github.com/2AMLogic/klayout-tools/issues/1136),
    [#1880](https://github.com/2AMLogic/klayout-tools/issues/1880),
    [#2285](https://github.com/2AMLogic/klayout-tools/issues/2285))
  - signoff items that accepted any passing envelope
    ([#2718](https://github.com/2AMLogic/klayout-tools/issues/2718))
  - gate-level Verilog constructs that the LVS reference converter rejected
    ([#2941](https://github.com/2AMLogic/klayout-tools/issues/2941), fixed
    2026-10-16; the klt/Yosys reference now compares, and returns a real
    `mismatch` rather than a converter error)
  - request schemas could not declare a hard macro (LEF + liberty + GDS)
    ([#2635](https://github.com/2AMLogic/klayout-tools/issues/2635), closed
    2026-10-27). The klt STA leg has since run on the macro-backed design,
    first as a pre-CTS netlist estimate (hold failing at all three
    macro-characterized corners) and since issue #522 post-route -- `klt
    sta` def mode (OpenSTA) over the flow-of-record routed DEF and its
    single nominal-RC extracted SPEF with timing-endpoint-complete SDC
    boundary constraints. The current sweep closes setup and hold at 60 MHz
    at all three corners
    ([record](../../verification/records/sta-corner-sweep/records/20261230-182113-be9d350.md)).
    The GDS still comes from LibreLane alone — the klt place-and-route leg
    stops at placement (#389) — and the earlier klt-vs-LibreLane hold
    disagreement is closed as a geometry-stage artifact (no CTS, no routing,
    no hold repair), recorded in the same record with the residual numeric
    offset attributed to the SDC derate and clock-transition directives
    `klt sta`'s request schema does not yet apply (klayout-tools
    [#7025](https://github.com/2AMLogic/klayout-tools/issues/7025), closed
    as a duplicate of
    [#7014](https://github.com/2AMLogic/klayout-tools/issues/7014)/[#7015](https://github.com/2AMLogic/klayout-tools/issues/7015),
    which landed upstream after `0.9.2`; adoption tracked in #556).
- Still open:
  - no control over gate-level power-up state
    ([#2998](https://github.com/2AMLogic/klayout-tools/issues/2998))
  - a remaining log-interleaving case
    ([#2996](https://github.com/2AMLogic/klayout-tools/issues/2996)). The
    workaround for it is disclosed in the
    [record](../../verification/records/post-layout-sdf-regression/records/20261010-205119-af36071.md) <!-- superseded-ok: the record that needed the workaround, cited as history -->
    that needed it.

## Limitations of AI-generated verification

- **Correlated authorship.** The same model family wrote the RTL, the benches,
  the reference models and the ISA simulator. Agents writing "independently"
  from the same decision record can share a misreading of it. Formal
  properties, mutants, Judge counterexamples, and the EE key's own testbench
  reduce this risk; they do not remove it.
- **No human or silicon ground truth.** Nothing has been fabricated on silicon
  yet (shuttle tape-out is March 2027). While `ngspice-47` PSP103 device
  simulations now audit `sg13cmos5l_io` pad + Pmod pull-up waveforms
  ([`docs/silicon-assurance-audit.md`](../silicon-assurance-audit.md)), the
  cocotb protocol benches use the logical/RC-calibrated
  [pad model](../../verification/records/uio-pad-model/records/20261231-161225-b93efb2.md),
  and Icarus SDF GLS simulates the four SRAM macros as zero-delay `FUNCTIONAL`
  models (relying on 3-corner post-route OpenSTA for SRAM timing arcs).
- **Coordinated two-key dispatch.** Although all 14 target-spec rows and 23
  active decision records are ratified by distinct non-author review sessions
  enforced by `scripts/check_ratification_gate.py`, both key sessions are
  dispatched by an attended coordinator (the independence limit recorded in
  DR 0009 and DR 0028), not by an external human review board.
- **Review rigour varies.** Judge verdicts are prompts applied by agents, and
  the 2026-09-21 merge shows a pipeline can approve what its own rules forbid.
  The fix was a mechanical gate, not more prose.

Open gaps against the spec are tracked in
[`spec/gap-to-submission.md`](../../spec/gap-to-submission.md).
