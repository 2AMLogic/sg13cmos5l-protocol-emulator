# manifests/ — the block manifest that grades this block's T1 state

This directory holds this block's `klt signoff` **block manifest** (issue
#16) — the machine-readable declaration of the block's `kind` and, per T1
checklist item, the evidence envelope backing it. `klt signoff --manifest`
renders the eleven-item T1 evidence-tier checklist mechanically, with a
per-item `met`/`unmet` verdict and a `reason`, so this block's "gap to T1"
state is graded, not hand-read. This is one of the first two block manifests
in the canary fleet — `sg13g2-comparator`'s landed a few hours ahead
(`2AMLogic/sg13g2-comparator` PR #39, commit `681270b`, 2026-09-21T15:26Z,
its evidence map empty like this one's nearly is; the two repos independently
converged on the same `manifests/<block>.json`-at-repo-root convention and
the same cwd-relative evidence-path finding this README documents). The fleet
roll-up that consumes this file is `2AMLogic/2am`#956 — it grades every
block's tier in one query, consuming exactly this manifest and identifying
this block's row by its `block` field.

## Contents

| File | What it is |
|---|---|
| [`sg13cmos5l-protocol-emulator.json`](sg13cmos5l-protocol-emulator.json) | The block manifest itself. `block` (required — the fleet roll-up's row identity) and `kind` are the two declarations; `evidence` maps T1 item ids to their citations. |
| [`evidence/`](evidence/) | Added 2026-10-10 (issue #83). The audited artifacts behind T1 items 1, 2, 9 and 10 and the artifact-anchored `generic` envelope that attests each: `design-sources.txt` + `design-sources.json` (item 1), `layout-gds.json` (item 2, bound to the committed GDS directly), `testbenches.txt` + `testbenches.json` (item 9), `hygiene.txt` + `hygiene.json` (item 10). See "Items 1, 2, 9 and 10" below. |

There is no longer a vendored copy of the evidence-tiers checklist in this
directory — see "The vendored tiers doc" below for why it was retired.

## How the report is produced and where it lives

```bash
# Provisioning: klt from the shared klt_install requirement
# (scripts/setup-env.sh installs it; layout/toolchain.json's klt_install
# currently records the bare `klayout-tools` requirement -- unpinned since
# issue #371 -- and is the single klt requirement shared by the layout/
# and verification/ flows):
./scripts/setup-env.sh

# Render + CI comparison, one entry point:
scripts/signoff-report.sh --check-latest
```

When refreshing the testbench attestation or minting a baseline on a
worker with a development build, take the release version from the signoff
job's “Print the provisioned klt version” step. Set `ci_klt_version` to that
version before opening an isolated shell.

```bash
uv run --isolated --no-project --with "klayout-tools==${ci_klt_version:?}" bash --norc
```

In that shell, compare `klt version --format json`'s `grading_ruleset_id`
with the job log. Use that grader for `klt signoff --attest 9`,
`scripts/signoff-report.sh --out FILE` and the subsequent `--check-latest`.
The testbench envelope records the release's reinstall spec. Two builds can
agree on every T1 verdict while recording different exit statuses for the
same cited evidence.

`scripts/signoff-report.sh` (run it from anywhere; it `cd`s to the repo root
itself — **evidence paths inside the manifest are cwd-relative**, which is
why the runner always invokes from the repo root) runs

```bash
klt signoff --manifest manifests/sg13cmos5l-protocol-emulator.json \
            --format json
```

and, before grading, reports the producing `klt` build's identity -- `klt
version --format json`'s version, git commit, release tag and grading
ruleset, printed to stderr and carried in the rendered report's `build`
block (recorded, not asserted, since issue #371) -- and checks that the
installed `klt` exposes the `signoff` subcommand it grades with (the
runner's own check: no file declares the verb list, issue #787).
Its output is committed as an append-only evidence record under
`verification/records/signoff-baseline/` — the **committed report is the
verdict of record** for this block's T1 state; the gap-to-T1 tracker (issue
#27) points at it and must not re-derive grades by hand. `--check-latest`
re-runs the grading once and verifies the committed record still reproduces via
`klt signoff --check` (klayout-tools #2258) — the grader's own comparison,
whose freshly graded report is also the runner's output (issue #779, see
"one grading pass" below), and
which excludes the report's `build` block: the producer identity recorded
there is not compared, so a grading build verifies from any provisioning
route (clean-tree or `.dirty`-stamped, klayout-tools #2249), and a `klt`
version difference alone is not a drift. A `drifted` result means a graded
field outside the build block — an evidence artifact changed under a
citation's pinned hash,
a manifest or tiers-doc edit, a per-item verdict, or a count — landed
without a fresh record, and it fails. CI (`.github/workflows/ci.yml`'s
`signoff` job) does this on every push and PR.

### Exit-code semantics — read this before scripting around `klt signoff`

`klt signoff --manifest` exits `0` only when every rendered T1 item is
`met` (tier `T1`); it exits `3` when it ran successfully but at least one
item is `unmet` — **the normal, correct gap state for this block today, not
an error**, exactly like the issue's "an all-unmet manifest is a correct
result". Exit `1`/`2` are real errors (unreadable manifest, unparseable
tier doc, bad `--format`, …). `scripts/signoff-report.sh` maps `0` and `3`
to success for this reason; gate tiers and per-item statuses, not exit
codes.

**`--check` mode overloads `3` with the opposite meaning.**
`klt signoff --manifest … --check REPORT` re-grades and verifies the
committed report still reproduces (excluding the `build` block): `0` is
`status: "match"`, `3` is `status: "drifted"` — a graded field outside the
build block moved, a hard failure — and `1` a missing/unparseable
committed report. So the render-mode `0|3 → success` mapping above must
never be reused for a `--check` invocation: `scripts/signoff-report.sh
--check-latest` maps `--check`'s `3` to exit `1` for exactly this reason
(the trap is called out in its header).

**Non-graded checklist movement: what the live check surfaces, and what it
cannot.** Newer klt builds carry non-graded movement in the same `--check`
envelope as two optional keys — `doc_drift` (bool) and `doc_drift_fields`
(entries naming the moved `field`, e.g. an `items.N.text` wording change,
with its `committed` and `fresh` values). Measured on 2026-11-20 (issue
#502): builds `0.9.2.dev111+g978f7464fae1` and `0.9.3.dev2366+g5dc34289aca1`
both emit the fields (the first release carrying them is unverified), and
`layout/toolchain.json`'s bare `klayout-tools` requirement means the runner
meets them whenever the current release has them. On such a build
`scripts/signoff-report.sh --check-latest` surfaces the movement on **both**
outcomes: a graded match with checklist movement still exits `0` — the
summary says the graded fields matched and names the movement instead of
claiming "no drift" — and a graded drift lists the entries (prefixed
`checklist wording moved:`) alongside the graded `drifted:` lines. The
movement stays non-graded: it never trips the gate by itself. On an older
klt the keys are simply absent and the live check reports nothing extra —
and even on a new build the live check only sees movement of the **current
manifest against the latest committed record**: comparing two already-saved
reports (a refresh between records, with no live manifest behind the pair)
is beyond it, so a refresh author still compares the saved reports
themselves (issue #403).

**One grading pass under `--check-latest` (issue #779).** `klt signoff
--check` re-grades the manifest, and its JSON envelope carries that grading
as `fresh`, the full freshly graded report. `scripts/signoff-report.sh
--check-latest` takes its output — the JSON on stdout, the `--out` file and
the fresh side of `--diff-vs` — from that report, so what the runner prints
is the report the grader actually compared, and a matching check costs one
`klt signoff` grading pass where it used to cost two (the `signoff` CI job
and `npm run check:all` both run this mode). Measured 2026-12-07 on
`7ef62a390` with klt 0.10.0: the envelope's `fresh` is byte-identical to the
standalone render once serialized with two-space indentation, ASCII escapes,
kept key order and a trailing newline, which is how the runner writes it.
Two fallbacks keep the output contract: an envelope without `fresh` (an
older klt) still gets the standalone render, and so does a failed check when
`--out` asked for a file — the requested report is written even when the
check fails, as before. A failed check with no report and no `--out` renders
nothing. The gate still exits `1` on a drift, a missing record or an
unreadable committed report.

## What the manifest currently declares, and why every row is `unmet`

`kind` is declared `"digital"` (the block is a CPU implemented as RTL on a
CMOS5L standard-cell flow — no analog partition), so the Digital column of
T1 items 1, 2, 5, 7 and 11 applies: this repo is not held to schematic
capture, PVT corner sweeps, or Monte Carlo.

- **Item 7 cites the SDF-annotated post-route regression** (issue #26) —
  record `20260922-011856-87e8166`'s typ-corner
  `klt-functional-verification-nom_typ_1p20V_25C.json`
  (`verification/records/post-layout-sdf-regression/`): the committed cocotb
  bench re-run against the post-route gate-level netlist with
  `options.sdf` set, `environment.sdf.annotated: true` — exactly the
  machine-checkable shape the checklist's Digital column accepts for this
  item. The citation is fresh against the current top (the swept netlist is
  the `gds` workflow's own output at the manifest-edit commit's `src/`
  revision) and must be re-run when the top changes — issue #18's core
  integration is the next such change, and the record's provenance pin on
  `src/tt_um_2amlogic_protocol_emulator.v` is the tripwire
  (`verification/check_records.py` fails a stale record).
  - Under the pinned `klt` the citation renders
    `unmet`/`unverifiable_provenance`: the post-layout gate passes (the
    envelope is SDF-annotated — no longer the zero-delay
    `not_post_layout` this item rendered before issue #26), and the
    remaining unmet is the grader-side provenance binding — this repo
    pins the cited file's sha256 (every citation does, see below), while
    `functional-verification` envelopes carry no internal
    `provenance.input.content_hash` for the grader to compare against
    (klayout-tools #2182; the binding itself is #2097, open). Unmet
    everywhere, never silently met; the pin is enforced at the record
    layer instead.
- **Item 9 still cites the zero-delay `reset-pin-through` envelope**
  (`verification/records/reset-pin-through/artifacts/20260914-031931-7e4a21a/klt-functional-verification.json`,
  unchanged by issue #26): the cited run's testbench
  (`verification/test_protocol_emulator.py`) is committed with a
  documented cold-start invocation — the harness half of item 9; the
  protocol-specific firmware benches (#22/#23) and formal properties
  (#24) are the unmet remainder. It renders
  `unmet`/`unverifiable_provenance` at the pinned `klt` for the same
  provenance-binding reason as item 7 (below).
- **Item 7, state as of 2026-10-17 (issue #330) — corrects the explanation
  above.** Append-only; the bullets above stay as history. The
  `unverifiable_provenance` is **not** an open upstream binding
  (klayout-tools #2097/#2182 are closed; #2182 is what documents it). The
  cause, read from the grader at `f979a965` (the pin when this was read;
  `signoff.py`): a `functional-verification` envelope carries no
  `provenance` block by design, so a `content_hash` pin on it can never
  match and always renders `unmet`/`unverifiable_provenance`. Record
  `20261017-192541-fef7ac1`, at the later pin `b447d889`, renders the same
  `unverifiable_provenance` for item 7 (`signoff.py` not re-read at
  `b447d889`). `klt signoff` prints no `detail` for
  this reason, so the cause is from source, not from a quoted `detail`.
  Item 7 **stays `unmet`** and its `content_hash` pin
  (`sha256:dfb3fe29…`) stays in the manifest: dropping the pin would grade
  the item `met` without the grader checking the envelope's bytes, which
  relaxes ratified evidence and needs a `spec/` decision record first. The
  gap is a missing gradable binding for this envelope kind, filed as
  klayout-tools#3747; item 7 is re-pointed deliberately once it lands (or
  when #275 supersedes the envelope). The item 9 sentence above is also out
  of date: item 9 cites a `generic` envelope with an artifact binding and
  renders `met`. No evidence was re-run or altered, and the manifest is
  unchanged, so the latest `signoff-baseline` record still reproduces and
  no successor record is minted.
- **Item 7, state as of 2026-11-04 (issue #330) — the grader's own `detail`.**
  Append-only; the bullet above is the earlier state, and its "re-pointed once
  #3747 lands" expectation no longer holds. klayout-tools#3747 closed
  **by disclosure only**: v0.8.0 prints a `detail` for item 7 but adds no
  gradable binding. In record `20261104-075608-3504419` (`klt` build `0.8.0`,
  `c572046be644`), item 7 is `unmet` / `unverifiable_provenance` with
  `detail: {content_hash_pin: "unverifiable", content_hash_pin_note:
  "functional-verification envelopes carry no provenance.input.content_hash;
  the pin cannot be compared"}`. Item 7 **stays `unmet`**; it is not fixed.
  The `content_hash` pin stays in the manifest (dropping it needs a `spec/`
  decision record), and the remaining lever is an upstream binding, filed as
  klayout-tools#4893, or the envelope being superseded by #275. No evidence
  was re-run or altered and the manifest is unchanged, so no successor
  `signoff-baseline` record is minted.
- **Items 3 and 4 (layout evidence), state as of 2026-10-09 (issue #82)** —
  append-only; earlier states are in the superseded records. Both citations
  now point at record `20261009-054750-676f8b2`
  (`verification/records/librelane-gds-signoff-check/`), run at klt pin
  `6457a605d73e`. **Item 3 (DRC clean) is `met`** (`status: clean`, 0
  violations, same GDS `sha256:9a5eb00e…`; deck hash moved to
  `sha256:db9f44fa…`, coverage unchanged). **Item 4 (LVS clean) is still
  `unmet`/`check_errored`**: klayout-tools #2656 and #2657 are fixed (45
  top-level pins now promoted; the vector-macro connections convert), but
  the cited klt/Yosys reference now stops at three further `write_verilog`
  shapes the converter rejects (an `assign` part-select, a sized-constant
  bus `assign`, and `1'h0`/`1'h1`), filed as klayout-tools#2941. For
  information, not cited: the same run's compare against the LibreLane
  post-route reference is `status: match` with `power_connectivity.status:
  match` (`klt-lvs-asrouted.json`); whether item 4 should be defined against
  that reference rather than the pre-place-and-route klt/Yosys netlist is an
  open question for the issue owner, not decided by this note.
- **Items 3, 4 and 7, state as of 2026-10-10 (issue #158).** Append-only;
  the bullet above is the earlier state. All three citations now describe
  the layout the LibreLane flow builds for the design with the control space
  (DR 0012) and the boot ROM (DR 0013). Items 3 and 4 cite record
  `20261010-020408-5a5cddc` (`librelane-gds-signoff-check/`, the GDS of gds
  run 38014090810, `sha256:ca28f860…`). Item 7 cites
  `post-layout-sdf-regression` record `20261009-220911-1dc1842`, whose routed
  netlist is byte-identical to that run's. **Item 3 stays `met`.** **Item 4
  stays `unmet`/`check_errored`**: the converter now stops at a different
  Yosys shape (an `assign` with a concatenation on the left given a sized
  constant), added to klayout-tools#2941. The compare against the post-route
  reference is again `match` with `power_connectivity` `match`, and is again
  not cited; the open question above stands. **Item 7 stays
  `unmet`/`check_failed`** (#106). Baseline: `signoff-baseline` record
  `20261010-020408-5a5cddc`, 1 of 11.
- **Items 3, 4 and 7, state as of 2026-10-10 (issue #140, PR #188).**
  Append-only; the bullet above is the earlier state. The SPI-flash boot
  program changed the boot ROM, so the layout changed. Items 3 and 4 cite
  record `20261010-041033-fb86d71` (`librelane-gds-signoff-check/`, the GDS
  of gds run 38018615820, `sha256:60e37b52…`). Item 7 cites
  `post-layout-sdf-regression` record `20261010-020805-ed5f2d1`, whose routed
  netlist is byte-identical to that run's. **Item 3 stays `met`.** **Item 4
  stays `unmet`/`check_errored`**: the converter now stops at a multi-bit
  range slice in an instance port connection (`pm_wdata[7:0]`), the same
  grammar gap as klayout-tools#2941. The compare against the post-route
  reference is `match` with `power_connectivity` `match`, and is not cited.
  **Item 7 stays `unmet`/`check_failed`** (#106). Baseline:
  `signoff-baseline` record `20261010-044125-89cd241`, 1 of 11.
- **Items 3, 4 and 7, state as of 2026-10-10 (issue #173).** Append-only;
  the bullet above is the earlier state. A LibreLane-only drive buffer on the
  SRAM macro's `A_REN` input changed the layout. Items 3 and 4 cite record
  `20261010-070156-c914bbc` (`librelane-gds-signoff-check/`, the GDS of gds
  run 38032061275, `sha256:5de2d0ad…`). Item 7 cites
  `post-layout-sdf-regression` record `20261010-072000-c914bbc`, whose routed
  netlist is byte-identical to that run's. **Item 3 stays `met`.** **Item 4
  stays `unmet`/`check_errored`** on the same converter shape
  (`pm_wdata[7:0]`, klayout-tools#2941). The compare against the post-route
  reference is `match` with `power_connectivity` `match`, and is not cited.
  **Item 7 stays `unmet`/`check_failed`** (#106). Baseline:
  `signoff-baseline` record `20261010-080000-c914bbc`, 1 of 11.
- **Items 3, 4 and 7, state as of 2026-10-10 (issue #168).** Append-only;
  the bullet above is the earlier state. The warm start's zero-signature
  refusal (two boot-ROM words) changed the layout. Items 3 and 4 cite record
  `20261010-083721-704a3fb` (`librelane-gds-signoff-check/`, the GDS of gds
  run 38037477407, `sha256:c59b4c7a…`). Item 7 cites
  `post-layout-sdf-regression` record `20261010-083555-704a3fb`, whose routed
  netlist is byte-identical to that run's. **Item 3 stays `met`.** **Item 4
  stays `unmet`/`check_errored`** on the same converter shape
  (`pm_wdata[7:0]`, klayout-tools#2941). The compare against the post-route
  reference is `match` with `power_connectivity` `match`, and is not cited.
  **Item 7 stays `unmet`/`check_failed`** (#106). Baseline:
  `signoff-baseline` record `20261010-090628-704a3fb`, 1 of 11.
- **Item 7, state as of 2026-10-10 (issue #106).** Append-only; the bullet
  above is the earlier state. Item 7 cites `post-layout-sdf-regression`
  record `20261010-102552-d43f89c` (gds run 38044212536; routed netlist
  byte-identical to run 38037477407's, so items 3 and 4 keep their
  citations). The core bench's tests now run SDC-aligned
  (`verification/sdf_alignment.py`: the SDC's 20 ns clock, stimulus at
  +4 ns, pin reads at +16 ns) and give **12 passed, 0 failed, 1 skipped**
  (`test_alu_flags_whitebox`, no `u_core` in a flattened netlist) at all
  three corners, annotated. **Item 7 moves from `unmet`/`check_failed` to
  `unmet`/`unverifiable_provenance`**: the regression no longer fails, and
  the grader stops at the provenance binding a `functional-verification`
  envelope cannot satisfy (the reason item 9 renders, described above). It
  is not met. Baseline: `signoff-baseline` record
  `20261010-102923-d43f89c`, 1 of 11.
- **Items 1, 2, 9 and 10, state as of 2026-10-10 (issue #83).** Append-only;
  the item 9 bullet above and the "Every other item is uncited" bullet below
  are the earlier state. The klt pin moved to v0.7.0 (`0e2362bd`, which
  contains klayout-tools#2718's artifact-anchored `generic` evidence), and
  each of the four items now cites a `generic` envelope under `evidence/`
  that names the audited artifact and its hash (see "Items 1, 2, 9 and 10"
  below). **Item 1 is `met`** (`design-sources.txt`: the RTL, the boot-ROM
  chain, the synthesis request and both derived netlists, each with its
  sha256). **Item 2 is `met`**, bound directly to the routed GDS of
  `librelane-gds-signoff-check` record `20261010-083721-704a3fb`
  (`sha256:c59b4c7a…`, gds run 38037477407). **Item 9 is `met`**
  (`testbenches.txt`); it no longer cites the zero-delay `reset-pin-through`
  envelope. **Item 10 is `met`** (`hygiene.txt`; the README gained its
  "Reproducing the results" section for it). Each row carries
  `artifact_binding.input_verified: true`. Items 3, 4 and 7 are unchanged:
  item 3 stays `met`, now citing record `20261010-110300-5669077`'s DRC (the
  same GDS, re-run at the new pin); item 4 `unmet`/`check_errored`
  (klayout-tools#2941); item 7 `unmet`/`unverifiable_provenance`. Baseline:
  `signoff-baseline` record `20261010-113255-5669077`, **5 of 11**. **If PR #167 (load
  CRC) or any other design change merges, items 1 and 2 describe the
  previous design** until `design-sources.txt`, the GDS binding and their
  envelopes are refreshed with the new GDS-check record; the inventory check
  below fails the CI records job until they are.
- **Items 1, 2, 3, 4, 7 and 9, state as of 2026-10-10 (issue #139).** Append-only;
  the bullets above are the earlier states. The UART load grew the boot ROM
  to 223 words, so the design and the layout changed, and every citation that
  names their bytes moved. Item 1 (`evidence/design-sources.txt`, refreshed:
  the ROM and its assembly and hex, both netlists) and item 2 (the routed GDS
  of gds run 38054423540 at `a0f91e3`, `sha256:b71ece88…`, via
  `evidence/layout-gds.json`) are `met` against the new bytes. Items 3 and 4
  cite record `20261010-133100-a0f91e3` (`librelane-gds-signoff-check/`):
  **item 3 stays `met`**, **item 4 stays `unmet`/`check_errored`** on the same
  converter shape (`pm_wdata[7:0]`, klayout-tools#2941); the compare against
  the post-route reference is `match` with `power_connectivity` `match`, and
  is not cited. Item 7 cites `post-layout-sdf-regression` record
  `20261010-133000-a0f91e3` (12 passed, 0 failed, 1 skipped at all three
  corners, annotated): **`unmet`/`unverifiable_provenance`**, as before.
  Item 9 (`evidence/testbenches.txt`) gains the `boot-uart` bench and the
  `--boot-uart` gate-level command. Baseline: `signoff-baseline` record
  `20261010-133500-a0f91e3`, **5 of 11**, unchanged.
- **Items 1, 2, 3, 4, 7 and 9, state as of 2026-10-10 (issue #208).** Append-only;
  the bullets above are the earlier state. DR 0015's P1 and P2 and the
  LibreLane-only drive buffers on every SRAM macro input changed the design,
  so every cited artifact was re-made and re-pointed: items 2, 3 and 4 cite
  `librelane-gds-signoff-check` record `20261010-160200-9d62f29` (the GDS of
  gds run 38055685598, `sha256:830eaba1…`); item 7 cites
  `post-layout-sdf-regression` record `20261010-160000-9d62f29`, whose routed
  netlist is byte-identical to that run's; item 1's inventory carries the new
  RTL hashes and the two new derived netlists; item 9's inventory gains the
  `primitives` experiment line. **Verdicts are unchanged: items 1, 2, 3, 9
  and 10 `met`; item 4 `unmet`/`check_errored`** (klayout-tools#2941, the
  converter now stopping at the sized constant `1'h1` on the klt/Yosys
  reference, a later shape of the same issue; the compare against the
  post-route reference is `match` and is not cited); **item 7 stays
  `unmet`/`unverifiable_provenance`**. Baseline: `signoff-baseline` record
  `20261010-161100-9d62f29`, 5 of 11.
- **Items 1, 2, 3, 4, 7 and 9, state as of 2026-10-10 (PR #212, issue #208
  merged with `main`'s issue #139).** Append-only; the two bullets above are
  the two parents' states. The merged design carries both DR 0015's P1/P2
  and the 223-word UART-load boot ROM, so it had its own gds run
  (38071502150 at `f8428aa`) and every citation that names design bytes
  moved: items 2, 3 and 4 cite `librelane-gds-signoff-check` record
  `20261010-175000-f8428aa` (GDS `sha256:7cc02425…`); item 7 cites
  `post-layout-sdf-regression` record `20261010-174900-f8428aa` (12 passed,
  0 failed, 1 skipped at all three corners, annotated), whose routed netlist
  is byte-identical to that run's; item 1's inventory carries the merged RTL
  hashes and both new derived netlists; item 9's inventory lists both the
  `primitives` and `boot-uart` benches and the gate-level command with
  `--primitives --boot-uart`. **Verdicts are unchanged: items 1, 2, 3, 9 and
  10 `met`; item 4 `unmet`/`check_errored`** (klayout-tools#2941, the
  converter stopping at `1'h1` on the klt/Yosys reference; the compare against
  the post-route reference is `match` and is not cited); **item 7 stays
  `unmet`/`unverifiable_provenance`**. Baseline: `signoff-baseline` record
  `20261010-185501-f8428aa` (twin `20261010-185500-f8428aa` closes `main`'s
  fork), 5 of 11.
- **Items 1, 2, 3, 4, 7 and 9, state as of 2026-10-10 (issue #137, PR #167).** Append-only;
  the bullets above are the earlier states. DR 0013 layer 1's load-phase CRC
  readout put a `run_phase` mux on `uo_out` in the top of the merged #208/#139
  design, so the design and the layout changed (target-spec row 14(b) now
  excepts the serial-load phase, operator ruling on #166). Item 1
  (`evidence/design-sources.txt`: the top's hash and both netlists) and item
  2 (the routed GDS of gds run 38083802720 at `bce5bf4`, `sha256:2eeb61ea…`,
  via `evidence/layout-gds.json`) are `met` against the new bytes. Items 3 and
  4 cite record `20261010-205400-af36071` (`librelane-gds-signoff-check/`):
  **item 3 stays `met`**, **item 4 stays `unmet`/`check_errored`** at the same
  converter shape (`1'h1`, klayout-tools#2941); the post-route compare is
  `match` with `power_connectivity` `match`, not cited. Item 7 cites
  `post-layout-sdf-regression` record `20261010-205119-af36071` (12 passed,
  0 failed, 1 skipped at all three corners, annotated):
  **`unmet`/`unverifiable_provenance`**, as before. Item 9
  (`evidence/testbenches.txt`) gains the `load-integrity` bench and
  `--load-integrity` on the gate-level command. Baselines: `signoff-baseline`
  records `20261010-213101-af36071` and `20261010-213102-af36071` (one per
  live head), **5 of 11**, unchanged.
- **Items 1, 2, 3, 4, 7 and 9, state as of 2026-10-11 (issue #211).** Append-only;
  the bullets above are the earlier states. The UART load gained a
  count-complement check, so the boot ROM grew from 223 to 232 words and the
  design and the layout changed. Item 1 (`evidence/design-sources.txt`: the
  boot ROM, its source and image, and both netlists) and item 2 (the routed
  GDS of gds run 38108543866 at `f1b21df`, `sha256:fa416766…`, via
  `evidence/layout-gds.json`) are `met` against the new bytes. Items 3 and 4
  cite record `20261011-040500-1c19c24` (`librelane-gds-signoff-check/`):
  **item 3 stays `met`**, **item 4 stays `unmet`/`check_errored`** at the same
  converter shape (`1'h1`, klayout-tools#2941); the post-route compare is
  `match` with `power_connectivity` `match`, not cited. Item 7 cites
  `post-layout-sdf-regression` record `20261011-042235-2f504f0` (12 passed,
  0 failed, 1 skipped at all three corners, annotated):
  **`unmet`/`unverifiable_provenance`**, as before. Item 9
  (`evidence/testbenches.txt`) names the count-alias bench and the new
  gate-level netlist. Baselines: `signoff-baseline` records minted with this
  change, **5 of 11**, unchanged.
- **Items 1, 2, 3, 4, 7 and 9, state as of 2026-10-11 (issues #244 and #246).**
  Append-only; the bullets above are the earlier states. The top level ties an
  open-drain pin's pad data to 0 (DR 0020) and `src/config.json` gained five
  LibreLane timing-repair keys, so the design and the layout changed. Item 1
  (`evidence/design-sources.txt`: the top, `src/config.json` and both
  netlists) and item 2 (the routed GDS of gds run 38136727636 at `6dd0e9d`,
  `sha256:2c8fb81d…`, via `evidence/layout-gds.json`) are `met` against the
  new bytes. Items 3 and 4 cite record `20261011-144308-e5a0bae`
  (`librelane-gds-signoff-check/`): **item 3 stays `met`**, **item 4 stays
  `unmet`/`check_errored`** at the same converter shape (`1'h1`,
  klayout-tools#2941); the post-route compare is `match` with
  `power_connectivity` `match`, not cited. Item 7 cites the core-suite
  envelope of `post-layout-sdf-regression` record `20261011-114800-e5a0bae` (12
  passed, 0 failed, 1 skipped at all three corners, annotated):
  **`unmet`/`unverifiable_provenance`**, as before; the same record also
  carries the routed-SDF protocol suite (nine of nine cells pass), which the
  grader does not read. Item 9 (`evidence/testbenches.txt`) names the new
  gate-level netlist, the control-space bench's pad-data test and the SDF
  protocol suite. Baselines: `signoff-baseline` records
  `20261011-151926-96f8420` to `20261011-151929-96f8420` (one per live head),
  **5 of 11**, unchanged.
- **Items 3 and 4, state as of 2026-10-17 (issue #329).** Append-only; the
  bullets above are the earlier states. klayout-tools#2941 closed on
  2026-10-16 (PR #3305), and the `klt` pin in `layout/toolchain.json` moved to
  its merge commit `b447d889`. Items 3 and 4 now cite record
  `20261017-192526-fef7ac1` (`librelane-gds-signoff-check/`), run on the same
  GDS (`sha256:2c8fb81d…`). **Item 3 stays `met`**: `status: clean`, 0
  violations. The deck hash moved again (`sha256:7c8784c2…` to
  `sha256:bcc8d9cc…`, `released: false`) and its `coverage` block is wider: 26
  rules checked where the previous pin's checked 21 (adds the NWell
  width/space and the metal2/3/4 via-enclosure rules), plus an
  `unchecked_rules` entry for `NW.b1`. **Item 4 stays `unmet`, for a new
  reason, `check_failed`**: the converter now accepts the klt/Yosys reference
  and the compare runs, and it returns `status: mismatch` (88 errors, 0 of
  3,448 layout nets matched against 2,562; `power_connectivity` `match`). The
  reference is the pre-place-and-route Yosys netlist and the layout is the
  routed LibreLane GDS, so the two are not the same circuit; this is a
  property of the item-4 definition above, not a converter gap. The pin for
  item 4 is now the layout hash (`sha256:e1139762…`, the extracted netlist),
  because a completed `klt lvs` records its input. The compare against the
  LibreLane post-route reference stays `match` with `power_connectivity`
  `match`, informational and uncited; whether item 4 should be defined against
  it is still the open question for the issue owner. `klt extract` was not
  re-run (the frozen netlist extracted at `f979a965` is the LVS input); the
  record says so. The pin bump staled the eight live records that hash
  `layout/toolchain.json`; each is superseded by a `20261017-1925xx-fef7ac1`
  record (synthesis figures and netlists unchanged; the die-area and STA legs
  stay BLOCKED on klayout-tools#2635, which this host could not re-observe
  because its OpenROAD container runtime is unreachable). Baselines:
  `signoff-baseline` records `20261017-192534-fef7ac1` to
  `20261017-192541-fef7ac1` (one per live head), **5 of 11**, unchanged.
- **2026-10-27 (issue #356): klt moves to the PyPI release `klayout-tools==0.8.0`; item 3 goes from `met` to `unmet`.**
  Items 3 and 4 now cite the `0.8.0` envelopes of `librelane-gds-signoff-check`
  `20261027-190021-1ec5186` (same GDS and layout hashes, so the pins are
  unchanged); item 9's pin follows the edited `testbenches.txt`. The `0.8.0` deck
  checks 33 rules (26 before) and reports 4,484 violations, all inside the
  foundry SRAM macro (`nwell.enclosing.pactiv.1` 4,352, `nwell.space.2` 132), so
  item 3 renders `unmet` / `check_failed` and the met count moves from 5 to
  **4** (items 1, 2, 9, 10). Nothing waives them; keeping the old `clean`
  envelope cited would have graded stale-toolchain evidence as current. Item 4
  is unchanged (`mismatch`, 88 errors, same cause). Item 6 does not grade
  `not_applicable` with the present manifest (#348 is unblocked by the bump, not
  resolved by it). The grader's `grading_ruleset_id` moved to `sha256:46c446d8…`.
  The die-area and STA legs are still BLOCKED on the program-memory hard macro:
  klayout-tools#2635 closed today by PR #2645, which is 146 commits past
  `v0.8.0`, so it is not in this pin; `ORD-2013` was re-observed at `0.8.0`.
  Baselines: `signoff-baseline` `20261027-190041-1ec5186` to
  `20261027-190048-1ec5186` (one per live head), **4 of 11**.
- **2026-10-28 (issue #361): items 1, 9 and 10 move onto `klt signoff
  --attest` envelopes; no verdict changes.** The three hand-written
  `kind: generic` envelopes (two still stamped `klt_version` `0.7.0`) are
  replaced by tool-produced ones from `manifests/attest/item{1,9,10}.json`
  (17, 98 and 15 checks, all passed), each citing the inventory as its input
  and carrying `artifact_binding.attestation`. The pins of items 1, 9 and 10
  are the inventories' hashes. The `signoff` CI job re-attests each before the
  tier re-render. Baselines: `signoff-baseline` `20261028-183910-18198b7` to
  `20261028-183917-18198b7` (one per live head), still **4 of 11**.
- **2026-11-14 (issue #371): this repo stops pinning klayout-tools and tracks
  the fleet version; item 7 goes `unmet` -> `met`; 4 of 11 becomes 5 of 11.**
  Per the 2026-11-09 operator ruling (2AMLogic/2am#7038), `layout/toolchain.json`
  declares no klayout-tools version and `klt_last_verified_commit` is gone;
  `scripts/signoff-report.sh`'s commit-equality gate is replaced by recording
  the grading build, and CI prints `klt --version` instead of asserting one.
  Under the ruling an evidence record **keeps the version that produced it**, so
  no record was re-minted for the version move itself, and
  `verification/check_records.py` no longer compares this file's hash when
  grading provenance freshness.
  Items 9 and 10 WERE re-attested, because their envelopes pin by content hash
  files this change edits (`scripts/setup-env.sh` and `scripts/signoff-report.sh`
  for item 9; `.github/workflows/ci.yml`, `docs/environment.md`,
  `verification/check_records.py` and `manifests/evidence/testbenches.txt` for
  item 10). Both pass at klt `0.9.0`: item 9 with all 27 RTL benches green on
  the cold start, item 10 with 15 of 15 checks. `manifests/attest/item9.json`'s
  `pins.tools.klt` now names the version that produced the attestation rather
  than a repo pin, and its `cold_start` declares a `timeout_s` (the sequential
  Icarus run does not fit klt's 1800 s default on a shared worker). Item 8's pin
  follows the regenerated characterization report; item 10's pin is unchanged
  (its inventory bytes did not move).
  **The one verdict movement, recorded and not silently adopted: T1 item 7
  (Post-layout verification) goes `unmet`/`unverifiable_provenance` -> `met`.**
  The two bullets above both recorded item 7 as stuck because a
  `functional-verification` envelope carries no `provenance.input.content_hash`
  for the manifest pin to be compared against, and both said the only levers
  were an upstream binding or #275 superseding the envelope. The upstream
  binding landed: klayout-tools#4893 closed 2026-11-04, before v0.9.0 was
  tagged 2026-11-05, and the grader can now re-hash the cited evidence file.
  The same citation and the same pin (`sha256:dfb3fe29...`) render `met` with
  `content_hash_basis: "evidence_file"`, `input_verified: true`. The pin was
  NOT dropped and no ratified value was relaxed -- the grader checks more than
  it did, not less. Item 7's body-bias disclosure note is unchanged and stays
  claimant-enforced. Items 3, 4, 5, 6, 8 and 11 are byte-identical on status
  and reason; `tier` stays `null`.
  **Second recorded movement, in envelope SHAPE rather than verdict: T1 item
  1's envelope and its manifest pin changed basis.** At klt 0.8.0 item 1's
  envelope recorded `provenance.input` = the inventory, so the manifest pin
  was `manifests/attest/item1.json`'s hash (the bullet above, 2026-10-28,
  says "the pins of items 1, 9 and 10 are the inventories' hashes" -- that is
  now true of items 9 and 10 only). At 0.9.0 the envelope records
  `provenance.input.paths`, every inventoried file with its own hash, and
  `provenance.input.content_hash` is a digest over the whole set; item 1's pin
  is that digest. Nothing about item 1's evidence changed -- its re-attest is
  17 of 17 checks passed, as before -- but the committed 0.8.0-shaped envelope
  `--check`s as `drifted` against a 0.9.0 producer, so it had to be
  regenerated. `scripts/check_evidence_inventories.py` only understood the
  single-file shape and now reads both, verifying each set member against its
  own recorded hash and leaving the set digest to `klt signoff --attest
  --check`, which is what derives it;
  `scripts/test_check_evidence_inventories.py` covers the new shape.
  Baselines: `signoff-baseline` `20261114-021001-2ad8b1c` to
  `20261114-021008-2ad8b1c` (one per live head), **5 of 11**, superseding the
  `20261108-1200xx-79d0aef` heads directly.
  **Ordering note for the next person who refreshes these envelopes.** The
  baseline had to be rendered twice to get here, and only the second render
  landed. `klt signoff --attest 10` runs `npm run lint`, which runs the record
  linter, and `-o` writes nothing when a check fails (klayout-tools#5538). So
  when a file is BOTH an item-10 input and a `signoff-baseline` input --
  `manifests/evidence/testbenches.txt` and `scripts/check_evidence_inventories.py`
  both are -- editing it stales the baseline, which fails the linter, which
  blocks the attestation that has to pin the edited file. The way through is
  to mint a throwaway baseline round, re-attest item 10, then delete that
  round and mint the real one: a record added and deleted on the same branch
  leaves no append-only violation, so no scaffolding evidence lands. The
  2026-10-28 bullet's "re-mint item 10 FIRST, on a tree whose baseline still
  holds" only works when nothing else has already staled the baseline.
  A second attest-time gap found here is filed as klayout-tools#5602: a
  declared check that invokes `klt` resolves the host's klt, not the attesting
  one, because the attesting venv's `bin` is stripped from the check's `PATH`.
- **Items 1, 2, 7, 8, 9 and 10, state as of 2026-11-19 (PR #399, the rebase
  onto `main`).** Append-only; the bullets above are the earlier states. The
  branch rebased onto `main` (81 commits after the merge base), merging
  `main`'s tree: new `firmware-uart-rx` records, the firmware-midi bench set,
  DR 0010/0024, and `main`'s own baseline round
  (`20261119-16260N-3e50769`, 4 of 11 at the pre-migration grader). No
  verdict moved in the merge: the characterization report and envelope were
  regenerated on the merged tree (`scripts/characterization_report.py`; the
  regenerated report is byte-identical to the merge's own output -- the
  report's rows and the `klt_timing` provenance prose are unchanged), the
  manifest's item-8 pin follows the regenerated envelope, and T1 item 10 was
  re-attested at klt `0.9.0` because its envelope pinned pre-rebase hashes of
  `.github/workflows/ci.yml` and `verification/check_records.py` (both files
  changed on `main`; `--check` reported `drifted`; 15 of 15 checks after
  re-attest). Items 1 and 9 still re-produce (`--check` status `match`) and
  their pins are unchanged. **The round superseding both stale rounds
  (`20261114-02100N-2ad8b1c` and `20261119-16260N-3e50769`) is
  `signoff-baseline 20261119-174650` .. `20261119-174705-db962c6`, 5 of 11 at
  klt `0.9.0`** -- the same five items as the branch's 2026-11-14 round, and
  one
  more than `main`'s (item 7, the grader change already recorded above; no
  new evidence). The #5538 ordering was needed again and followed: a
  throwaway round was minted first so the record linter passed inside the
  item-10 attestation, then deleted unlanded before this round was minted.
  Both docs citing a baseline (`docs/submission/verification.md`,
  `docs/ROADMAP.md`) were re-pointed at this round in the same change.
- **Items 1, 2, 7, 8, 9 and 10, state as of 2026-11-19 (PR #399, the
  post-#461 merge).** Append-only; the bullets above are the earlier states.
  `main` moved again after the rebase round above (PR #461: the
  firmware-dmx512 bench set, DR-0010 edits and
  `scripts/check_protocol_pin_roles.py` changes), GitHub reported the PR
  `CONFLICTING`, and the claim-reconciliation pass routed it to Doctor. The
  merge changed `manifests/evidence/testbenches.txt` (both sides edited it)
  and, through the item-10 envelope, `manifests/evidence/hygiene.json`: the
  merge's conflict resolution set the envelope's `testbenches.txt` pin to the
  merged file's hash, and the committed envelope re-produces **in place**
  (`klt signoff --attest 10 --check` status `match` at klt `0.9.0`, 15 of 15
  checks) -- no re-attest, so the #5538 throwaway ordering did not apply this
  time. Items 1 and 9 also still re-produce (`--check` status `match`), and
  `scripts/characterization_report.py --check` passes on the merged tree (the
  merge changed none of its inputs; nothing was regenerated). **The round
  superseding both stale rounds (the branch's own
  `20261119-174650`..`-174705-db962c6` and `main`'s post-#461
  `20261119-174501`..`-174516-a4bb6ba`) is `signoff-baseline
  20261119-190101` .. `20261119-190132-7472e91`, 5 of 11 at klt `0.9.0`**
  -- thirty-two records, one per live record of the two stale rounds. No
  verdict moves against the branch's own round (the merge moved envelope
  bytes only); against `main`'s the one-item difference (item 7, the grader
  change recorded in the bullets above) is the rebase round's recorded
  finding, not a new one. Both docs citing a baseline
  (`docs/submission/verification.md`, `docs/ROADMAP.md`) were re-pointed at
  this round in the same change.
- **Items 1, 2, 7, 8, 9 and 10, state as of 2026-11-19 (PR #399, the second
  post-merge round, after PR #457).** Append-only; the bullets above are the
  earlier states. `main` moved once more after the post-#461 round above
  (PR #457: the protocol-catalog docs -- `docs/protocols.md`, `README.md`,
  `docs/info.md` and the two baseline-pointer edits -- plus its item-10
  envelope re-mint for the README edit and its own three baseline rounds),
  GitHub reported the PR `CONFLICTING` again, and the claim-reconciliation
  pass routed it back to Doctor. The merge's two content conflicts
  (`docs/ROADMAP.md`, `docs/submission/verification.md`) kept this branch's
  5-of-11 pointers; `manifests/evidence/hygiene.json` merged clean -- the
  merge took `main`'s re-minted envelope and its `README.md` pin matches the
  merged README byte for byte, so every item-1/2/9/10 pin verifies against
  the merged tree (`scripts/check_evidence_inventories.py` PASS) and **no
  envelope was re-attested; the #5538 throwaway ordering did not apply this
  time either**. `scripts/characterization_report.py --check` passes on the
  merged tree (the merge changed none of its inputs; nothing regenerated).
  **The round superseding both stale rounds (the branch's own
  `20261119-190101`..`-190132-7472e91`, stale on `hygiene.json` only, and
  `main`'s post-#457 `20261119-183553`..`-183624-872af7d`, graded at the
  pre-migration klt 0.8.0 and stale on the branch's pre-#457 inputs) is
  `signoff-baseline 20261119-193301` .. `20261119-193404-c99dfbf`, 5 of 11
  at klt `0.9.0`** -- sixty-four records, one per live record of the two
  stale rounds. No verdict moves against the branch's own round; against
  `main`'s the one-item difference is the same recorded grader change
  (item 7, klayout-tools#4893), not new evidence. Both docs citing a
  baseline (`docs/submission/verification.md`, `docs/ROADMAP.md`) were
  re-pointed at this round in the same change.
- **2026-11-19 (issue #348): item 6 cites the `not_applicable` form and
  renders `not_applicable`.** The manifest's item 6 now carries the
  klayout-tools #2865 form: a `not_applicable` object binding two JSON
  documents by content hash — `spec/target-spec-ratified.json` (the spec
  companion: `status: ratified`, rows `1`–`12`, **ids only**) and
  `spec/statistical-claims-na.json` (the statement: one
  `id`/`class`/`reason` entry per ratified row). The human-readable
  statement walking all fourteen rows is `spec/statistical-claims-na.md`;
  see the item-6 bullet below for the binding chain and the freeze it puts
  on `spec/target-spec.md`. No other item moves: `t1_met_count` stays 4
  (items 1, 2, 9, 10) and the report gains
  `t1_not_applicable_count: 1`; `tier` stays `null`. Baselines:
  `signoff-baseline` `20261119-183018-6d6fc00` to `20261119-183025-6d6fc00`
  (one per live head), **4 of 11 met, 1 not applicable**. Sequencing note:
  PR #399 also re-mints the baseline; whichever lands second re-mints again
  — that is this treadmill working as designed, not a conflict.
- **2026-11-19, correction to the account of PR #399's post-#457 merge.**
  Taking the branch's version of `docs/submission/verification.md` kept
  its 5-of-11 pointer and also carried forward obsolete STA text from
  `db962c6b`. That text reversed `main`'s correction in `4db5c6d6`.
  The verification matrix and limitations now cite the live klt (OpenSTA)
  result again. The netlist estimate closes setup at 20 ns and fails hold at
  all three macro-characterized corners. LibreLane closes hold after routing.
- **2026-11-19, PR #399 after the item 6 merge (#467).** The fleet advanced
  to klt `0.9.2` in 2AMLogic/2am commit `6e7c7778`. The [merged verdict](../verification/records/signoff-baseline/artifacts/20261119-203123-b9a3cc3/signoff-report.json)
  grades **5 of 11 met and 1 not applicable**. Item 6 gained the hash-bound
  statement from #348. Item 7 still verifies its existing evidence file.
  These account for the differences from the two parent rounds. The render
  at `b9a3cc37` supplies `20261119-202924-b9a3cc3` through `20261119-203123-b9a3cc3`,
  superseding all 64 branch and 56 main signoff records individually.
  Item 9 was refreshed because its inventory hashes the signoff script,
  including the rewrapped comment. klt carried the existing local-only RTL
  cold-start result and recomputed the other checks. Item 1 and item 10
  reproduced with their existing envelopes.
- **2026-11-19 (PR #399, the post-#484 round).** `main` moved twice more
  after the item 6 round above (PR #468's MIDI re-filing, three merges of
  PR #462/#452 legs, and PR #484), the claim-reconciliation pass routed the
  PR back to Doctor as `CONFLICTING`, and the conflict-only merge
  `e4ca4ab6` kept this branch's 5-of-11 doc pointers while taking main's
  `firmware-midi` testbench line and characterization row updates. The
  three manifest content-hash conflicts (`manifests/sg13cmos5l-protocol-emulator.json`
  item 8, `manifests/evidence/characterization.json`'s input pin,
  `manifests/evidence/hygiene.json`'s testbenches pin) were re-bound to the
  merged bytes -- the merged `measurements/characterization.md` and
  `manifests/evidence/testbenches.txt` hash to neither parent's pin --
  and `scripts/check_evidence_inventories.py` PASSES on the merged tree
  (no envelope was re-attested; the pins moved because their inputs are
  unions, not because any audit changed). The round superseding both live
  sets (the branch's 120 `20261119-2029xx..203123-b9a3cc3` and main's 112
  `20261119-2035xx..203629-175a284`, graded at the retired klt `0.8.0` pin)
  is `signoff-baseline 20261119-223829` .. `20261119-224220-e4ca4ab`, 232
  records, one per live predecessor, **5 of 11 met, 1 not applicable, at
  the fleet klt `0.9.2`** (the same release build, git commit
  `046ba74652fc096bd97071fc3237f7159dd40183`, as the previous branch
  round, provisioned in a throwaway venv outside the repository). The
  render is byte-identical to `20261119-203123-b9a3cc3`'s artifact -- the
  merge moved no graded field; against main's 0.8.0 round the only status
  difference remains item 7 (the recorded grader change,
  klayout-tools#4893), not new evidence. Both docs citing a baseline
  (`docs/submission/verification.md`, `docs/ROADMAP.md`) were re-pointed
  at this round in the same change.
- **2026-11-20 (issue #482): the externally-triggered red — a new
  klayout-tools release stales the baseline with no repo change and no PR
  in flight, and that is not a regression.** Since the 2026-11-14 ruling
  (issue #371) `layout/toolchain.json` declares the bare requirement
  `klayout-tools`, so CI provisions whatever release is current and the
  grader version moves when PyPI moves, not only when this repo does. A red
  `signoff` job in CI, or a local `./scripts/signoff-report.sh
  --check-latest` exiting 1, on a tree with no repo change and no PR in
  flight therefore reads as: a newer klayout-tools changed the report's
  shape. That is the documented intended signal — the `ci.yml` comment at
  the version-print step (`.github/workflows/ci.yml`) says a release that
  changes a verdict, a rule id or a report shape fails `--check` with the
  grader's own diff rather than being pre-empted by a version mismatch.
  Recognise it in one read: the `drifted:` lines name the moved fields, and
  the decisive question is whether any item **`status` or `reason`** moved.
  Worked case, observed 2026-11-19 during #399's review: the committed
  baseline, graded at fleet klt `0.9.2`, against a newer
  `0.9.3.dev1971+g49a94b0ec95d` reports
  `drifted: items.{2,3,7}.detail.content_hash_pin: committed=None
  fresh='verified'` — three `detail` additions, no status or reason moved.
  Standing response: read the `drifted:` lines first. If no status or
  reason moved, it is a pure shape addition — re-mint the baseline at the
  new release per rule 2 of the ruling (2AMLogic/2am#7038): existing
  records under `verification/records/signoff-baseline/` keep the version
  that produced them, and one fresh round supersedes the live heads
  one-for-one (as #399 did four times on 2026-11-19). If a status or a
  reason moved, it is a real finding — record it and do not re-mint over
  it; say which of the two cases held in the PR that re-mints. A version
  ceiling on `klt_install` (`klayout-tools~=0.9.0`) was considered for
  #399 and rejected as a repo-local version declaration of exactly the kind
  the ruling removes; the red is accepted instead (recorded here for the
  trade-off only, decided in `layout/toolchain.json`'s own history).
- **2026-11-20, correction to the count of #399's one-for-one rounds
  (issue #494).** The November 20 note above says one fresh round supersedes
  the live heads one-for-one "(as #399 did four times on 2026-11-19)". That
  figure is issue #482's, measured at PR #399's then head `7d081f67`, where
  exactly four complete rounds had landed: `ddfaa191`, `99648430`,
  `49733137` and `7d081f67`, whose 16, 32, 64 and 120 successors each name
  every then-live head exactly once. A fifth round landed before #399
  merged at `5cd78a4e`: `85887e10` superseded all **232** then-live heads
  one-for-one (the branch's 120 and main's 112 -- the round the post-#484
  entry above records as `signoff-baseline 20261119-223829` ..
  `20261119-224220-e4ca4ab`). A reader counting baseline commits with
  `git log` finds six, not five: `db962c6b`'s eight added records carry
  November 14 record IDs (`20261114-021001`..`-021008-2ad8b1c`; author
  date 2026-11-14, committer date 2026-11-19 from the rebase) and supersede
  November 8 predecessors that were no longer live in its rebase parent,
  so it is not a one-for-one round of the live heads. Four at #482's
  snapshot, five by the merge; the November 20 note and its standing
  response stand unchanged.
- **2026-11-20 (issue #507): the attestation-pin drift check — an edit to
  an attested file now fails `npm run lint` locally, not CI's re-attest.**
  `scripts/check_evidence_inventories.py`'s unrestricted run (the one
  `npm run lint` and the CI records job use) gained check 5: every
  per-file pin inside an envelope's `attestation.checks` is re-hashed
  against the tree, and a mismatch names the file and the re-mint command
  (`klt signoff --attest N --inventory manifests/attest/itemN.json -o
  <envelope> --skip-local-only`, then the baseline round it stales). The
  recurring case is `README.md`: it is hash-pinned T1 item-10 evidence,
  and a Guide document-maintenance PR that edits it used to pass
  everything local and fail only CI's `Re-attest T1 item 10` step (exit
  3), costing a Doctor round, an item-10 re-attest and a baseline round;
  `CLAUDE.md` now carries the rule that README changes arrive via an
  issue -> Builder PR that re-attests item 10. The `--inventory`
  restricted run an attestation itself invokes is deliberately unchanged,
  so a re-mint never trips on the very pins it is refreshing. Editing the
  checker stales both envelopes that pin it, so items 9 and 10 were
  re-attested at the fleet klt `0.9.2` (`--skip-local-only`: same checks
  and outcomes, only the checker's `content_hash` moved) — the #5538
  throwaway-baseline ordering was not needed, because `--skip-local-only`
  carries the `lint` outcome and the attestation never runs the record
  linter. **The round superseding all 2,760 live `6f54f56` heads
  one-for-one is `signoff-baseline 20261120-092144` ..
  `20261120-100743-c749775`, 5 of 11 met, 1 not applicable, at klt
  `0.9.2`**; the fresh render matches the previous round's committed
  artifact (`--check`: `match`, no checklist movement) — only the two
  envelope files' bytes moved, no graded field. Both docs citing a
  baseline (`docs/submission/verification.md`, `docs/ROADMAP.md`) were
  re-pointed at this round in the same change. **PR #506 (main's own
  README edit and item-10 re-attest) merged mid-flight, so the branch's
  round and main's `4c3027e` round were both staled by the merge; the
  round that lands is `signoff-baseline 20261120-103600` ..
  `20261120-120759-1bdad204`, 5,520 successors — one per live record of
  BOTH parent rounds — sharing one klt `0.9.2` render at the merge, which
  matches both parents' artifacts (no graded field moved; the merge
  combined the two one-line envelope re-attests, and the fresh
  re-attest on the merged tree wrote byte-identical bytes).**
- **2026-11-20 (issue #481): the "(in the pinned `klayout-tools==0.8.0`)"
  parenthetical at `spec/statistical-claims-na.md:9` is historical, and the
  hash-bound statement is deliberately left byte-identical.** The statement
  landed 2026-11-19 (`6d6fc00b`, issue #348, PR #467) while the repo still
  pinned `klayout-tools==0.8.0`, so the parenthetical was true when written;
  PR #399 (issue #371, merged hours later, `5cd78a4e`) removed the pin and
  staled it. #399's pin-prose enumeration ran 2026-11-14 against a `main`
  that did not yet have this file, so it was never on that PR's list. Read
  it as dated context, the way the rest of the repo's pin prose reads:
  klayout-tools #2865 first shipped in release 0.8.0, and this repo has not
  pinned klt since #371 (`klt-pin: historical`). **Item 6's
  `not_applicable` verdict does not depend on the parenthetical** — the
  substance is "#2865 made `not_applicable` renderable", and 0.8.0 is just
  the release it shipped in. The statement is not corrected in place
  because it is hash-bound (`statement_content_hash` in
  `spec/statistical-claims-na.json`, cited by the manifest's item 6): a
  prose edit forces a statement re-bind, a manifest re-cite and a
  signoff-baseline re-mint through the spec two-key gate, which is not
  worth it for a parenthetical the verdict does not rely on (issue #481
  option 2). The one other present-tense site the review found —
  `docs/submission/README.md`'s klt-deck provenance line — already reads
  `klt 0.8.0` — `klt-pin: historical` on current `main`; the spec file was
  the only hash-bound straggler.

- **2026-11-21 (issue #523): T1 item 11's three parts, state of. Append-only;
  the bullets above are the earlier states.** klayout-tools#2635 (no way to
  declare a hard macro) and #4193 (no partial item-11 citation) are both
  CLOSED, and the paragraph above saying the klt flow "cannot place this
  design" is history: `die-area-baseline` `20261120-021530-bbbae57` placed
  both tops through `request.macros`, and this change adds the power leg.
  **Part 1 (ERC supply) exists and was re-minted**: `librelane-erc`
  `20261121-002540-47e264ebc` supersedes `20261027-190031-1ec5186` with
  substance unchanged — the re-mint carries two mechanical changes, the
  spec stackup names renamed to the LEF spelling (`Metal1`..`Metal4`, so a
  `power.straps[].layer` matches by exact string the way item 11's grader
  requires) and a new `--deck sg13cmos5l` on the erc command (a deckless
  klt 0.9.2 run discloses the substrate-path supply short as
  `substrate_isolation_undecidable`, klayout-tools#5346, which signoff
  gates item 11 on; with the deck the substrate pass evaluates — this GDS
  draws no `nbulay` 32/0, so the substrate is shared and provably
  un-isolated). **Part 2 (P&R power grid) exists**: `power-par-pdn`
  `20261121-002216-47e264ebc` is a `klt place-and-route` run of the
  macro-backed top with a `request.power` block — `power.pdn: true`, straps
  Metal1 (followpin rail) + Metal4, `power.placed.status: "complete"` with
  `missing: []` (no warnings), both strap layers covered by the cited ERC
  spec's stackup. **Part 2's tap-cell statement is the one open gap**: the
  response renders `tapcell_master: null` with `tapless: false` —
  `sg13cmos5l_stdcell` ships no tap/endcap master (its own PDK librelane
  config says so) but is not in klt's `_NO_TAPCELL_LIBRARIES` allowlist,
  and the request-side `request.library.tapcell: null` declaration does
  not set `tapless`; filed as klayout-tools#6993. **Part 3 (LVS
  `power_connectivity.status: "match"`) still waits on #329**, unchanged.
  **The manifest's item 11 now cites parts 1 and 2** (the two-part
  evidence list), because the fleet grader renders that partial citation
  `unmet` / `power_delivery_parts_missing` with `missing_parts: ["lvs"]`
  (klayout-tools#4193, in klt since 0.9.0) — no longer `wrong_kind`, so
  the citation states exactly what exists and what is missing; verified by
  render before committing. `t1_met_count` is unchanged (5): the item is
  `unmet` either way, and #350 owns the final compound citation once #329
  lands and #6993 resolves the tap-cell statement. The round superseding
  the staled `20261120-164259-6fb3838` head is `signoff-baseline
  20261121-010127-b6c83b033`, minted in the same change; items 9 and 10 were
  re-attested first (`--skip-local-only`, same checks and outcomes) because
  item 9's inventory gained `flow/run-power-par.sh` and the
  `librelane-erc` cold-start row gained `--deck`, and item 10 pins
  `manifests/evidence/testbenches.txt`.

- **2026-12-07 (issue #799): the two docs citing a baseline no longer name
  a record id.** Append-only; the "re-pointed at this round" bullets above
  are the earlier practice. `docs/ROADMAP.md` and
  `docs/submission/verification.md` now point at
  `verification/records/signoff-baseline/records/` and say "latest record"
  (the one `scripts/signoff-report.sh --check-latest` verifies).
  `verification/check_docs_records.py` stales every cited id that a later
  record supersedes, so a hand-pinned id made each re-attesting PR edit the
  same two lines and conflict with `main` on every new baseline. A re-mint
  does not edit either doc, and an id must not be added back. The verdict
  counts in those lines remain hand-written; no check compares them with
  the record (this issue's scope was the pointer alone).

- **2026-12-11 (issue #261, ported onto current `main`): SRAM `A_DOUT`
  max-capacitance buffers in `rtl/protocol_program_memory.v`.** One
  `sg13cmos5l_buf_4` (`u_dout_buf_0..15`) is placed on each SRAM `A_DOUT` bit
  under `ifdef __librelane__` only, so every macro output pin drives a
  single-sink net and holds the macro liberty's 64 fF `max_capacitance` limit
  by construction across placements (recorded as a `no-behaviour-change`
  amendment in `spec/isa-freeze.json`). The `klt extract` 0.8.0 duplicate
  macro bus-pin regression encountered during the earlier 2026-11-19 2x2 run
  (PR #490) was filed and closed upstream as
  [`2AMLogic/klayout-tools#6843`](https://github.com/2AMLogic/klayout-tools/issues/6843)
  (resolved 2026-11-22, before fleet `klt 0.10.0`). Re-binding items 1–4 and
  7–10 plus refreshing the netlist/SDF/random-regression/signoff-baseline
  records follows the unified 8x4 GDS run.

- **2027-01-01 (issue #1140): grading evidence that is held in the artifact
  store.** Append-only; nothing above changes, and the manifest still cites
  tracked files only, so today's invocation and report are unchanged. From
  the first layout whose routed GDS or `klt drc` report is over the fleet's
  5 MB limit, those bytes are in the store and the manifest cites them by
  `artifact:` URI, in the two forms `klt signoff` reads: item 3's `file` is
  the stored report's URI (its pin is still the GDS hash), and item 2's
  envelope names the GDS as `provenance.input.path` =
  `{"path": "artifact:<key>", "scope": "repo"}`. `scripts/signoff-report.sh`
  then adds one `--artifact-manifest` per committed store manifest naming a
  cited URI, and a record carries two reports:
  - `signoff-report.json`, the report of record, graded through the broker
    from the fetched, hash-verified bytes. `--check-latest` on a worker with
    `$KLT_ARTIFACT_BROKER` replays it: a changed verdict, a pin to another
    layout (`content_hash_pin: stale`) or an object the store cannot serve
    (`artifact_unavailable`) fails the check. Both replay modes reject a
    report of record with any `artifact_unavailable` item or a missing or
    mismatched pin for a cited `artifact:` file. For the stored GDS, item 2's
    graded `artifact_binding` must quote the URI from the layout envelope
    and the same digest as the citation. Item 3 must cite a `drc` result
    for that same GDS, including when klt puts the citation under
    `detail.cited_evidence`. Both modes compare the layout pins in items
    2 and 3 independently of the DRC report object's digest. A DRC verdict of
    `unmet` / `check_failed` with its pin verified remains a valid grade.
    That check covers a tracked DRC report too, in both reports: item 3 must
    have graded the file the manifest cites, against the pinned layout, with
    the pin verified. Its verdict must follow from the quoted check: `met`
    needs `clean` or applied `foundry_cell_exceptions` equal to the ones the
    manifest asks for (cell, cell hash, rule counts, bare-cell report and
    `instances`, repeats included), a `violations` report is otherwise `check_failed`, and a cited
    report is never `no_evidence`.
    Each stored citation's row must also be `graded_by_build`, have a status
    and reason that form a verdict, and say that klt verified the pin and the
    input. The ban on `artifact_unavailable` holds even when the manifest
    cites nothing by URI.
  - `signoff-report.offline.json`, the same grading with no broker
    (`scripts/signoff-report.sh --no-broker --out FILE`), in which each
    store-held item is `unmet` / `artifact_unavailable`. Hosted CI has no
    broker, so `--check-latest` there grades and compares this one. It is
    not a skip: every item is graded, a record without the offline report
    fails, only an item citing stored evidence may be unavailable and only
    because no broker is configured (`broker_unconfigured`; a manifest klt
    refuses is an error), the two reports must agree on every item that is
    not store-held (for an unmet one, also on the file, layout hash, check
    status and pin state klt quotes, since its `citation` is null),
    and each URI the manifest cites must carry the pin the report of record
    graded it against (the offline grading cannot read that pin).

  klt evaluates such an exception from its `layout` path on disk, not from
  the object it fetched. Beside stored evidence the exception must therefore
  name `layout`, and that path's digest of record must be item 3's pin. With
  a broker, the wrapper fetches or verifies the file before klt grades
  (`verification/artifact_store.py --restore-exceptions`).

  Use `scripts/signoff-report.sh --out FILE` with the broker configured to
  write the report of record. The wrapper stops before writing if a fetch
  fails. To write the offline companion, pass `--no-broker` explicitly.
  Hosted CI selects the offline report automatically for `--check-latest`.

  Mint both on a worker with store access, after `python3
  verification/artifact_store.py --verify-custody MANIFEST` has reported
  `ok` for each entry; the record convention is in `verification/README.md`,
  "Store-held inputs". Measured against the live broker with klt `0.10.15`
  on objects already in the store (read-only; nothing was uploaded): both
  citation forms grade from the fetched bytes (`input_verified: true` for
  the envelope form) and replay as `match` in both modes; a pin to another
  layout, an unreachable broker, a store manifest with a changed digest, a
  record with no offline report, an offline report that disagrees with the
  report of record, and a re-pinned manifest with no broker each exit 1. A
  changed verdict could not be staged without writing to the store; it is
  covered by `scripts/test_signoff_report.py` with a scripted grader.

- **Every citation pins a `content_hash`**, and what it is the hash of
  depends on the cited envelope (clarified 2026-10-10, issue #168; the
  manifests on `main` have always followed this, the sentence here did
  not say it). For an envelope that records the layout it checked in
  `provenance.input.content_hash` (`klt drc`, `klt extract`, a completed
  `klt lvs`, `klt pex`), the pin is **that layout hash** -- for item 3,
  the sha256 of the GDS, not of `klt-drc.json`. `klt signoff` gates
  `manifest.content_hash == envelope.provenance.input.content_hash` and
  then re-hashes the GDS itself (`input_verified`, klayout-tools#2196);
  pinning the envelope file's own hash instead grades the item
  `stale_evidence`. For an envelope with no input hash (`klt
  functional-verification`, and a `klt` error envelope such as item 4's),
  the pin is the sha256 of the cited file itself, verifiable with
  `sha256sum`. Two honest caveats, on
  record here because the issue calls freshness "the point":
  `klt functional-verification` envelopes carry no `provenance` block (by
  design) — there is no recorded
  *input* hash to pin freshness against, so the pin names the exact file
  bytes instead, and any grader that tries to compare a pin against the
  envelope's own recorded input hash finds none and renders the item
  `unmet` (`unverifiable_provenance` on current `main`) — again unmet
  everywhere, never silently met. The append-only
  `verification/check_records.py` freshness check independently pins the
  same file's hash on the evidence record citing it, so a changed
  artifact is caught at the record layer too.
- **Every other item is uncited** (`no_evidence`) — the truthful per-item
  states are tracked in the gap-to-T1 tracker (issue #27) and its linked
  issues: no RTL yet for the ISA core (#18/#19), no layout/DRC/LVS at all
  (items 2–4, none filed yet — downstream of item 1), no timing evidence
  (#20) and an unratified spec (#17) behind item 5, no characterization
  numbers (#21) for item 8, and item 11 (`klayout-tools` #2025's
  power-delivery item), which is deliberately uncited and renders
  `no_evidence` for a tool reason, not for lack of work: its first part
  now exists (issue #350, `klt erc` supply spec `flow/erc-librelane-gds.json`,
  record `verification/records/librelane-erc/records/20261027-014500-5ee7356.md`),
  but the grader (`signoff_power_delivery.py`) grades item 11 as a compound
  of an `erc`, an `lvs` and, for an RTL-flow block, a `place-and-route`
  citation, and a list holding the `erc` part alone renders `wrong_kind`
  (tried at the pin, not committed), so there is no partial citation that
  would name the missing parts. The missing parts are: **part 3**, item 4's
  LVS with `power_connectivity.status: "match"` (waits on #329, the revised
  LVS evidence contract), and **part 2**, a `klt place-and-route` response
  with `power.pdn: true` and a `power.tapcell_master` (the klt flow cannot
  place this design, `klayout-tools`#2635; LibreLane, the flow of record per
  DR 0002, routes it and yields no `klt place-and-route`-shaped statement, so
  no LibreLane file is cited in its place). Item 11 stays `unmet` until
  both exist; track it on #351.
  Do not cite an envelope that does not actually support an item just to
  change a reason string — the tracker's linked issues are the
  per-item "why", the manifest's rendered reasons are the mechanical
  statement.
- **Item 5 stays uncited even though timing evidence now exists (2026-10-02,
  issue #20)** — this is a deliberate decision, recorded here so a later
  reader does not mistake it for an oversight. The LibreLane flow has now
  produced a real multi-corner setup/hold result for the macro-backed core
  (record
  `verification/records/librelane-corner-timing/records/20261002-095445-21a2a63.md`:
  3 corners, 0 setup and 0 hold violations at the 20 ns / 50 MHz
  constraint), so the bullet above is stale in saying there is "no timing
  evidence" behind item 5. **It is still not a citation this manifest may
  carry**, for three independent reasons, any one of which is sufficient:
  (1) **it is the wrong flow's artifact.** The cited file would be a
  LibreLane `final-metrics.json`, not a `klt sta` report — it carries no
  `klt` provenance block, no `timing_status`, and no per-corner
  schema the grader reads. Feeding it to `klt signoff` as this item's
  evidence would be substituting a LibreLane number for a klt one inside
  the klt grader, which is exactly what `CLAUDE.md` § "Two flows, one record
  of truth" forbids — and it is the "cite an envelope that does not actually
  support an item just to change a reason string" move the bullet above
  already rules out. (2) **The item cannot render `met` regardless**: its own
  checklist note reads "Both require the spec table itself to be ratified —
  verdicts against a draft spec are provisional by construction", and
  `spec/target-spec.md` is `PROPOSED — not ratified` (DR 0006, issues
  #44/#45). (3) **Coverage is partial anyway** — 3 of the 6 corners row 4
  declares, the other 3 structurally unreachable for this design (issue
  #69). So item 5 correctly remains `unmet`/`no_evidence`, the manifest is
  unchanged by that work, and no re-render was needed: `klt signoff --check`
  grades the manifest and the files it cites, and issue #20's change touches
  neither. The evidence lives in `verification/records/` and is cited from
  `spec/gap-to-submission.md` row 4, which is where a claim about row 4
  belongs; when `2AMLogic/klayout-tools#2635` closes and the klt leg can
  produce a `klt sta` report for the macro-backed core, *that* report is the
  citation this item has been waiting for.
- **Item 5 stays uncited even though the post-route klt timing report now
  exists (2026-11-21, issue #522)** — a deliberate decision, recorded here
  for the same reason as the bullet above: so a later reader does not mistake
  it for an oversight. The klt leg can now measure the macro-backed core
  post-route: record
  `verification/records/sta-corner-sweep/records/20261121-021116-a9c989e.md`
  is a `klt sta` def-mode run over the flow-of-record routed DEF with the
  run's single extracted nominal-RC SPEF, a propagated clock and the run's
  own final-SDC boundary constraints (`constraint_completeness.status:
  "complete"` for timing-endpoint coverage; electrical rules such as
  `set_max_fanout 10` are not applied by `klt sta`), and it closes setup AND
  hold at the 20 ns / 50 MHz constraint at all three macro-characterized
  corners — the artifact the bullet above was waiting for, superseding the
  netlist-estimate records whose pre-CTS hold failure was never citable. It
  is **still not a citation this manifest may carry**, for the same three
  reasons as before, of which two are unchanged and one is the one that
  moved: (1) unchanged — a citation must grade against a ratified corner set,
  and DR 0007 stays `Proposed` (its own dated note of 2026-11-21 now points
  at the new record as the evidence its ratification was waiting on; binding
  the set belongs to the key holders, not to a manifest edit); (2) unchanged
  — coverage is 3 of the 6 corners row 4 declares, the other 3 structurally
  unreachable (issue #69), and both flows read the same single nominal-RC
  SPEF across PVT corners; (3) the wrong-flow reason is GONE — this is a
  `klt sta` report with `klt` provenance, `timing_status` and the per-corner
  schema the grader reads, which is exactly why it is named here. So item 5
  correctly remains `unmet`/`no_evidence` until the corner set is bound; at
  that point the item-5 entry is the `klt sta` report together with the
  bit-exact `klt functional-verification` report, per
  `manifests/design-evidence-tiers.md`.
- **Item 5 is cited, and grades `met` (2026-12-28, issue #1080)** — the
  corner-set prerequisite the two bullets above were waiting on is closed:
  DR 0028 ratified DR 0007 on 2026-12-12, binding row 4's three
  macro-characterized PVT corners (`slow_1p08V_125C`, `typ_1p20V_25C`,
  `fast_1p32V_m40C`), so the manifest's item-5 entry is now a four-member
  list: the three post-route `klt sta` envelopes of record
  `verification/records/sta-corner-sweep/records/20261212-021630-420f513.md`
  (`artifacts/20261212-021630-420f513/sta-post-route-output-{slow_1p08V_125C,typ_1p20V_25C,fast_1p32V_m40C}.json`,
  one corner each) plus the bit-exact `klt functional-verification` envelope
  of record
  `verification/records/post-layout-sdf-regression/records/20261212-022000-420f513.md`
  that item 7 already cites (`klt-functional-verification-nom_typ_1p20V_25C.json`:
  12 passed, 0 failed, 1 skipped at the typical corner, SDF-annotated) —
  the pairing the Digital column asks for ("multi-corner STA plus a
  bit-exact functional regression"), which `klt signoff` enforces since
  klayout-tools#3741 (a digital set missing either kind is
  `unmet` / `partial_coverage`). **Verdict:** graded with klt `0.10.14`
  (release `v0.10.14`, grading ruleset `sha256:e300d8738005…`), item 5
  renders `met`, all four citations `met`, and `t1_met_count` moves
  **5 → 6** (items 1, 2, 5, 7, 9, 10); `no_evidence` leaves
  `unmet_reason_counts`; the tier stays `null` (items 3, 4, 8, 11 `unmet`,
  item 6 `not_applicable`). Per corner the grader read
  `timing_status: "constrained"`, `geometry_source: "routed"`,
  `clock_mode: "propagated"` and `constraint_completeness.status:
  "complete"` at `20.0 ns` (`50 MHz`), with setup WNS `+7.36434 / +9.90742
  / +10.54940 ns`, hold WNS `+0.56135 / +0.25776 / +0.08482 ns` and `0`
  setup, `0` hold violations (slow / typ / fast). The dev build
  `0.10.15.dev615+ga14b44f11295` grades the same verdict. **What the pins
  bind, and what they do not:** each `content_hash` is the envelope's own
  `provenance.input.content_hash` — never the sha256 of the evidence file,
  which the grader refuses as `stale_evidence` with
  `pin_is_envelope_file_hash: true` (tried at the pin, not committed) — so
  the three `sta` members share one pin, the routed DEF's recorded digest
  (`sha256:959cfd92…`), and the functional member carries item 7's existing
  RTL-source pin (`sha256:f9db3a32…`). Every citation reports
  `input_verified: null`: the DEF (`flow/sta-post-route-sweep/`) and the
  gate-level sources (`flow/post-layout-sdf/`) are git-ignored run scratch,
  the grading basis is the git index, and a file the index does not track
  is never read — so the DEF digest is compared manifest-to-envelope only
  and the artifact itself is not re-hashed (the frozen DEF and SPEF are in
  the fleet artifact broker under the record's `manifests/artifacts/`
  manifest). Measured 2026-12-28: the rendered report is byte-identical on
  a clean checkout and on the same checkout after untracked files were
  placed at the DEF and netlist paths (the grader never opened them), so
  CI's PDK-free `signoff` job reproduces it from any checkout. **Caveats
  carried forward, not relaxed** (DR 0007's Decision and dated notes):
  (1) *shared single nominal-RC SPEF* — all three PVT corners read the
  run's one extracted nominal-RC SPEF, so min-RC and max-RC interconnect
  margins remain unmeasured; (2) *fast-corner temperature pairing* —
  `fast_1p32V_m40C` standard cells pair with the SRAM macro's
  `fast_1p32V_m55C` liberty (V matched, T 15 °C apart), a known
  approximation that DR 0007's 2026-12-12 note closes through its Class A
  proof: the binding fast-corner hold path `_24128_/Q → _24128_/D` carries
  no macro pin; (3) `constraint_completeness: "complete"` is timing-endpoint
  coverage (0 unconstrained timing endpoints, 0 unclocked registers) —
  `set_max_fanout`, `set_clock_transition` and `set_timing_derate` are not
  applied by `klt sta`, while the LibreLane `stapostpnr` leg, which applies
  the latter two, agrees on `0` setup / `0` hold at every corner (recorded
  beside the klt result, never merged into it); (4) SPEF annotation reaches
  `16954 / 16957` design nets — the three unannotated nets are `VPWR`,
  `VGND` and the unconnected `ena` — so the envelope itself reports
  `annotation_complete: false` for those nets; (5) *functional coverage is
  one tracked corner* — the slow and fast SDF-annotated functional envelopes
  (12 passed / 0 failed / 1 skipped each) sit in the artifact broker, not in
  git, and `scripts/signoff-report.sh` passes no `--artifact-manifest`, so
  only the typical-corner report is cited; the grader accepts one passing
  `functional-verification` report for the functional half and does not
  read the broker. Every number above is the klt flow's own; no LibreLane
  figure stands in for a klt one.
- **Item 5 now cites the 1,024-word layout (2026-12-29, DR 0037)**: the
  bullet above describes the citation of the 256-word layout. The entry now
  names the three post-route `klt sta` envelopes of record
  `verification/records/sta-corner-sweep/records/20261228-203300-222e0d4.md`
  (gds run 52359005000, constrained at 16.6667 ns, `0` setup and `0` hold
  violations per corner; setup WNS `+0.98171 / +6.88582 / +8.45418 ns`, hold
  WNS `+0.67829 / +0.33366 / +0.13350 ns`, slow / typ / fast) and the
  functional envelope item 7 cites. The `sta` members pin the routed DEF
  `sha256:ba2a750b...`, kept compressed beside the record. Caveats (1), (3)
  and (5) above still hold. klt does not apply the constraint file's derates;
  LibreLane does, and its smaller slacks are the ones to quote.
- **Item 6 is cited in the `not_applicable` form (2026-11-19, issue #348;
  before that it was uncited by explicit statement in this README — prose
  that bound nothing)**: this block's spec table (`spec/target-spec.md`)
  has **no statistical row** — every row is a deterministic
  protocol-timing, area, or pin-budget bound — so per the checklist's own
  text ("a block whose spec has no statistical row must say so explicitly
  rather than omitting the item") and klayout-tools #2865's form, the
  manifest's item 6 carries a `not_applicable` citation binding two JSON
  documents by content hash:
  `spec/target-spec-ratified.json` (the spec companion:
  `status: "ratified"`, one row per **ratified** spec row — rows 1–12,
  carrying **ids only**, because the grader's conservative statistical scan
  refuses a spec row that so much as mentions accuracy, matching, offset,
  yield, sigma or Monte Carlo, and row 10 is *titled* "UART bit-timing
  accuracy") and `spec/statistical-claims-na.json` (the statement: one
  `id`/`class`/`reason` entry per ratified row). The human-readable
  statement walking all fourteen rows — including the unratified 13–14,
  which the hash-bound claim deliberately does **not** cover — is
  `spec/statistical-claims-na.md`. `klt signoff` renders the item
  `not_applicable`, never `met`, and counts it toward T1 separately
  (`t1_not_applicable_count`, never folded into `t1_met_count`). **The
  claim freezes `spec/target-spec.md`**, which takes frequent dated-note
  edits: the statement JSON embeds the spec markdown's sha256 and its own
  markdown's sha256, `scripts/check_statistical_claims_na.py`
  (`npm run lint`, CI's records job) fails if either embed drifts, and the
  live `signoff-baseline` records pin both markdowns — so **any edit to
  `spec/target-spec.md` or `spec/statistical-claims-na.md` needs the
  companions' embedded hashes updated and the baseline re-minted**, exactly
  like any other citation rot. When rows 13 and 14 ratify, extend the spec
  companion's `rows`, extend the statement to cover them (the grader
  requires exact agreement between the two), and re-mint.

## Items 1, 2, 9 and 10: artifact-anchored attestations (issue #83)

These four items have no `klt` verb behind them. Since klayout-tools#2718
(in the pin since v0.7.0) `klt signoff` accepts a `generic` envelope for them
only when it is bound to the artifact that was audited: the envelope
declares `"t1_item"`, names the artifact in `provenance.input.path` with its
`content_hash`, the manifest pins that same hash, and the grader re-hashes
the artifact (`artifact_binding.input_verified`). An edit to the artifact
after the attestation grades the row `unmet`/`stale_evidence`, and
`--check-latest` reports it as drift. A native envelope (`drc`, `sim`,
`functional-verification`, …) is still accepted by the grader for these
items but says nothing about them, so it must not be cited; the check below
fails if one is.

| Item | Envelope | Audited artifact | What `content_hash` pins |
|---|---|---|---|
| 1 Design sources | `evidence/design-sources.json` | `evidence/design-sources.txt` | the inventory's bytes |
| 2 Layout | `evidence/layout-gds.json` | the routed GDS in `verification/records/librelane-gds-signoff-check/artifacts/<record>/` (`{path, scope: "repo"}`) | the GDS bytes (the same value item 3 pins) |
| 9 Testbenches | `evidence/testbenches.json` | `evidence/testbenches.txt` | the inventory's bytes |
| 10 Repo hygiene | `evidence/hygiene.json` | `evidence/hygiene.txt` | the inventory's bytes |

**What the grader does not check, and what does.** `klt signoff` re-hashes
the inventory, not the files the inventory lists. So an RTL edit that leaves
`design-sources.txt` alone would still grade item 1 `met` while the
inventory describes bytes that are gone. `scripts/check_evidence_inventories.py`
(run by `npm run lint`, so by CI's records job) closes that: it re-hashes
every `sha256:` line of `design-sources.txt`, checks the symlinks, files and
README/CI headings the other inventories name, requires one `experiment`
line in `testbenches.txt` per directory under `verification/records/`, and
checks that each envelope, its artifact and the manifest pin agree.
`hygiene.txt` and `testbenches.txt` pin structure (presence of files,
sections and bench lines), not bytes, so a routine README or bench edit does
not force a re-mint; `design-sources.txt` and the GDS binding pin bytes,
because "regenerated on design change" is what items 1 and 2 claim.

**Attested envelopes for items 1, 9 and 10 (issue #361).** The envelopes
`design-sources.json`, `testbenches.json` and `hygiene.json` are produced by
`klt signoff --attest N --inventory manifests/attest/itemN.json -o
manifests/evidence/<name>.json` (klt `0.8.0`, `attestation.producer: "klt
signoff --attest"`), not written by hand. The inventories name the files
(`sources`, `testbenches`, `hygiene`) and the commands that must exit 0; the
`.txt` lists stay as the audit prose and as the byte pins, and the attested
`derived[].check` / `checks[]` commands invoke
`scripts/check_evidence_inventories.py --inventory <name>.txt`. The manifest
pin for each of these items is the envelope's `provenance.input.content_hash`,
i.e. the hash of the inventory, so editing an inventory needs a re-mint.
CI's `signoff` job runs `klt signoff --attest N --inventory ... --check
manifests/evidence/<name>.json` for N in 1, 9, 10 before the tier re-render; it
fails on a change to an inventory, to an inventoried file's bytes (the per-file
hashes are in the envelope) or to a command's outcome. Commands marked
`local_only` (the bench cold start needs iverilog; `npm run lint`) are listed
as `[SKIP]` there with their committed outcome carried through, and run in the
`rtl-benches` and `records` jobs. Two traps when re-minting: (1) a `klt
signoff --attest` path may not traverse a symlink, so item 1 names the
`rtl/` targets, not the `src/protocol_*.v` links; (2) the `lint` check fails on
any tree whose `signoff-baseline` record is stale (that record cites the item
10 envelope), so re-mint item 10 FIRST, on a tree whose baseline still holds,
then items 1 and 9, the manifest pins, and last the baseline record. Item 1's
derived-netlist freshness is the sha256 pin, not a re-synthesis compare (not
byte-stable across Yosys versions, `layout/toolchain.json` 2026-10-12).

**Refreshing after a design change** (all in the PR that changes the design):
mint the new synthesis and `librelane-gds-signoff-check` records (as
`verification/check_records.py` already requires); rewrite the affected
`sha256:` lines of `design-sources.txt` and point its netlist lines at the
new record; point `layout-gds.json` at the new GDS; recompute each changed
envelope's `content_hash` and the matching manifest pins; re-render and mint
a `signoff-baseline` record. Editing an inventory without the rest is caught
twice: `klt signoff --check` reports drift (`stale_evidence` on the row) and
`check_evidence_inventories.py` names the stale envelope.

## The vendored tiers doc — provenance and refresh rule

`manifests/design-evidence-tiers.md` is a **verbatim vendored copy** of
[`2AMLogic/klayout-tools`](https://github.com/2AMLogic/klayout-tools)'s
`docs/design-evidence-tiers.md` at commit
[`428951e03693`](https://github.com/2AMLogic/klayout-tools/commit/428951e03693)
(the commit that added T1 item 11, power delivery —
`klayout-tools`#2025's implementation landing #2057), fetched 2026-09-21.
File sha256: `275964ed6cdc3ed57566710540daa76beb26c1b67fb4b3dbf598d05b640a7ce0`.

Why vendored: the `klt` pin recorded in `layout/toolchain.json`
(`5c75708`, 2026-09-14) predates that checklist's eleventh item, and its
bundled copy of the tiers doc lists only ten T1 items — grading against it
would render no item-11 row at all, which the issue's acceptance criteria
require ("Item 11 has a row, even if `unmet`"). `--tiers-doc` is the graded
command's documented mechanism for pointing the mechanical parse at a
different copy of the checklist, so the pinned build can render all eleven
rows; an uncited item renders `unmet`/`no_evidence` in any grader, so the
pinned build's lack of item-11 *grading rules* never produces a wrong
verdict — item 11 has nothing to cite yet either way (this is a
pre-#2176 `klt`: it has no `graded_by_build` marking; a newer build would
mark it instead).

**Never hand-edit this file.** It is tool data: `klt signoff --manifest`
parses it mechanically (`klayout_tools/design_evidence_tiers.py`). Refresh
only by re-vendoring a verbatim upstream copy at a newer pinned commit,
recording the new commit here, in the same sentence style; a checklist
refresh changes the rendered report and therefore requires a fresh
append-only signoff record in the same PR (see "How the report is
produced" above), and a `klt` pin bump that brings the tool's own bundled
doc to eleven or more items may retire the vendored copy — do that
retirement in its own change, with the commit that makes it true recorded
here (append-only: never rewrite this paragraph, only add new ones).

**Retired (issue #52).** `manifests/design-evidence-tiers.md` is deleted as
of this paragraph's commit and `scripts/signoff-report.sh` no longer passes
`--tiers-doc`. The retirement trigger this section wrote above is satisfied:
`layout/toolchain.json`'s pin has moved twice since the vendoring decision
(`5c75708` → `1d964cf4ed93` under issue #20 → `c622e8addb36` / v0.6.0 under
issue #49), and the tiers doc bundled with the current pin has carried all
eleven T1 items since before `1d964cf4ed93`. `klt signoff` now resolves the
checklist from its own packaged/source copy
(`design_evidence_tiers.default_doc_path()`'s precedence order —
`$KLT_TIERS_DOC`, then the wheel-packaged `klayout_tools/data/` copy, then
the source checkout's `docs/design-evidence-tiers.md`), with no repo-local
override. Re-rendering at the current pin without `--tiers-doc` changed
exactly three things versus the prior committed report, none of them a
graded verdict: the `source_doc`/`source_doc_content_hash` fields (now
naming the pin's own copy instead of the vendored file) and item 11's
`notes[0]` prose (grew with upstream caveat/known-gap paragraphs added to
the checklist between the vendored copy's commit and the current pin) —
every item's `status`/`reason`/`citations`, `t1_item_count` (11), and
`t1_met_count` (0) are byte-identical to the prior record. The fresh
append-only signoff-baseline record this change requires is
`verification/records/signoff-baseline/records/20260927-112359-2baa6f0b.md`,
superseding `20260927-092721-91f489d4` (not the older
`20260922-012257-3dbfdc5` this retirement was originally proposed against —
that record had already been superseded by `20260927-092721-91f489d4` under
issue #49's klt pin bump by the time this retirement landed, and that
record still cited the vendored file by content hash, so it is the one this
retirement's supersession chain must extend).

**Refresh disclosure rule (issue #403).** Across the committed 0.8.0 and
0.9.0 reports, T1 item 7 changed from `unmet` to `met` and `t1_met_count`
rose from 4 to 5. Both reports name the same `source_doc` path. Its
`source_doc_content_hash` changed, as did the `text` of T1 items 3, 4, 5,
6, 8 and 11. Only item 6 changed its `notes`.

A signoff-baseline refresh record must give both full hashes whenever
`source_doc_content_hash` changes and list every changed `text` or `notes`
field by tier and item ID, alongside `grading_ruleset_id` and graded changes.
The exit status of `klt signoff --check` reflects graded drift — checklist
movement alone leaves a graded match successful. Builds that emit the
optional `doc_drift` / `doc_drift_fields` keys report that movement during
a live check even when grades match; older builds simply omit the keys
(the exit-code section's "Non-graded checklist movement" paragraph records
the observed behavior). Distinguish the three comparisons:
`scripts/signoff-report.sh --check-latest` re-grades the current manifest
against the latest committed record; its `--diff-vs <record-id>` compares
a fresh render against a chosen record; and
`scripts/signoff_movement_diff.py OLD.json NEW.json` compares two
already-saved reports — the one comparison the live check cannot make,
since no live manifest sits behind the pair. Generate the disclosure
directly from the two reports with either command below. [Upstream issue #6850](https://github.com/2AMLogic/klayout-tools/issues/6850)

```bash
scripts/signoff-report.sh --diff-vs <record-id>   # fresh render vs that
                                                  # record's committed
                                                  # artifact; no arg = the
                                                  # latest record, the same
                                                  # one --check-latest
                                                  # selects
python3 scripts/signoff_movement_diff.py OLD.json NEW.json   # any two
                                                  # report files directly
```

The comparison prints each non-graded movement (source doc/hash
before → after, per-item text/notes with old/new character counts and a
short excerpt, added/removed items keyed by tier and id — matching items
by tier+id regardless of row order) or a single "no non-graded movement"
line; it is information, not a gate, so it exits 0 whether fields moved
or matched. Paste its output into the record being minted.

## Companion links

- Fleet roll-up design (consumes this file): `2AMLogic/2am`#956.
- Checklist and grader contract:
  `klayout-tools`'s `docs/design-evidence-tiers.md` (vendored here, see
  above) and `docs/cli/signoff.md`.
- Gap-to-T1 tracker (issue #27) — the living checklist that points at
  this manifest's committed report as the verdict of record.
- Toolchain declaration: `layout/toolchain.json` (`klt_install`) — a bare
  `klayout-tools` requirement since 2026-11-14, not a pin;
  `klt_last_verified_commit` is gone with it (issue #371, per
  2AMLogic/2am#7038), and `klt_required_commands` since 2026-12-07 (issue
  #787: no program read it; each runner checks the verbs it invokes);
  provisioning: `scripts/setup-env.sh`; environment record:
  `docs/environment.md`.

## Item 8: characterization report (issue #349)

Item 8 cites `evidence/characterization.json`, a `generic` envelope bound to
`measurements/characterization.md`, which `scripts/characterization_report.py`
regenerates from the committed records and the tracker digest (`--check` runs
in `npm run lint`). The envelope's `status` is `pass` only when no spec row
fails; while any does, it says `fail` and the item renders
`unmet` / `check_failed`, as intended. `scripts/check_evidence_inventories.py`
accepts `fail` for item 8 only.
