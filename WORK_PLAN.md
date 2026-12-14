# Work Plan

This roadmap is generated from the current GitHub label state.

<!-- guide:plan-body:start -->
_Generated: 2026-12-14T18:29:27Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

- **#838**: docs(spec): state gap row 8 coverage per level and single-source the SDF bench set in verification.md *(held)*
- **#842**: chore(loom): resync installed Loom to v0.20.136 *(held)*

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

_None._

## Important

`loom:important`; taken before unlabelled work.

_None._

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

_None._

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

_None._

## In Progress

Issues currently being built (`loom:building`).

- **#813**: Three flow runners still tell operators to install `klt` "at the exact commit layout/toolchain.json pins" — the pin was removed by #371
- **#834**: Share the pinned OSS CAD Suite installer between formal and FPGA CI
- **#836**: Row 8 claims 3-corner SDF coverage of all 15 protocols, and verification.md section 5 contradicts itself on UART RX
- **#843**: Check README firmware catalog word counts against committed cycle reports (13 of 15 rows stale)

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#833**: docs(flow): drop retired klt pin text from two runners, with the coupled re-mints
- **#844**: fix: correct README firmware catalog word counts and lint the table

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

- **#835**: chore(ci): share pinned OSS CAD Suite installer in formal and FPGA *(held: sequenced)*
- **#838**: docs(spec): state gap row 8 coverage per level and single-source the SDF bench set in verification.md *(held)*
- **#842**: chore(loom): resync installed Loom to v0.20.136 *(held)*

## Proposed

Issues carrying `loom:curated`.

- **#329**: T1 item 4: re-run klt lvs against the gate-level reference now that klayout-tools#2941 is closed *(curated)* *(held)*
- **#365**: T1 item 3: apply foundry-cell DRC exception for the SRAM macro once klt releases grading *(curated)* *(held)*
- **#435**: Ratification gate on merge_group: a batched queue group attributes flips to one PR's reviews *(curated)* *(held)*
- **#509**: Retire the SRAM blackbox source workaround in the two klt synthesis recipes *(curated)* *(held)*
- **#530**: Program storage: measured silicon load/readback at a recorded clock (characterization row 6 evidence half) *(curated)* *(held)*
- **#813**: Three flow runners still tell operators to install `klt` "at the exact commit layout/toolchain.json pins" — the pin was removed by #371 *(curated)*
- **#836**: Row 8 claims 3-corner SDF coverage of all 15 protocols, and verification.md section 5 contradicts itself on UART RX *(curated)*
- **#843**: Check README firmware catalog word counts against committed cycle reports (13 of 15 rows stale) *(curated)*

## Proposed (Architect / Hermit)

- **#404**: Dedupe the two single-protocol gate-level runners: 78 of 82 body lines are identical *(hermit)* *(held)*

## Epics

_None._

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 2 |
| Very important | 0 |
| Important | 0 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 0 |
| In Progress (`loom:building`) | 4 |
| Held, no other bucket | 4 |
| PRs awaiting review | 2 |
| Approved PRs awaiting merge | 3 |
| Curated | 8 |
| Architect / Hermit proposals | 1 |
| Active epics | 0 |
<!-- guide:plan-body:end -->
