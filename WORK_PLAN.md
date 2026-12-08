# Work Plan

This roadmap is generated from the current GitHub label state.

<!-- guide:plan-body:start -->
_Generated: 2026-12-08T00:42:03Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

- **#796**: build: remove the unread klt_required_commands key from toolchain.json *(held: champion ratification hold)*

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

- **#265**: PR #263: netlist-dependent evidence re-mint for the A_DOUT buffers (#261) before merge *(held)*

## Important

`loom:important`; taken before unlabelled work.

- **#261**: LibreLane: max-cap on SRAM A_DOUT[5..6] is avoided by placement, not by construction
- **#272**: Firmware: Fast-mode I2C t_LOW has zero margin (65 cycles = 1.30 µs) — move slack from the high phase *(held)*
- **#273**: Adopt the contest’s 8×4 submission allocation and supersede the 2×2 layout evidence *(held)*
- **#275**: Re-run firmware gate-level and post-layout SDF regression on the 70/55 Fast-mode I2C image (#272) *(held)*
- **#465**: Supersede floorplan, die-area and T1 evidence tied to the 2×2 layout using the accepted 8×4 GDS *(held)*
- **#522**: T1 item 5: produce a post-route klt sta corner sweep (real clock tree, parasitics, complete IO constraints) as the klt timing evidence row 4 and DR 0007 are waiting on *(held)*
- **#529**: Formal: re-prove no_data_dependent_latency on a second engine and model the serial-load shift-in (characterization row 3)
- **#789**: Verification runners: blank the cocotb XML hostname and drop host descriptions from records (forward only)

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

_None._

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

_None._

## In Progress

Issues currently being built (`loom:building`).

- **#397**: gap-to-submission: reconcile rows 7 and 11 with the #286 burst evidence and the closed klayout-tools#2635
- **#460**: CI flake: gds `viewer` job intermittently fails deploying to Pages ("No artifacts named github-pages")
- **#464**: Ratify the 8×4 submission allocation and verify it with the main-template precheck
- **#488**: firmware: NEC infrared RX decode from the demodulating receiver module (follow-up to #448)
- **#529**: Formal: re-prove no_data_dependent_latency on a second engine and model the serial-load shift-in (characterization row 3)
- **#655**: Track the remaining UART row 10 timing evidence for RX, additional TX rates and pads
- **#656**: Distinguish the 3 ns observe point from the 16 ns sample point in the routed UART record
- **#684**: Re-measure the routed protocol suite on the merged tree to unblock PR #682 (merge with #681 stales both live post-layout-sdf-regression records)
- **#688**: Re-derive #397 evidence on re-timed SPI programs (PR #497 conflicts with #685)
- **#787**: layout/toolchain.json: klt_required_commands is read by nothing — nine pin paragraphs and DR 0005 open item 5 keep a list that gates no runner
- **#789**: Verification runners: blank the cocotb XML hostname and drop host descriptions from records (forward only)
- **#795**: check_lint_inventory.py does not enforce the non-test_ manifest entries, so check_firmware.py / check_datasheet.py can leave the lint manifest unnoticed

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#483**: feat(spec): adopt the 8x4 allocation the rules set (DR 0026, two-key gate) on the template main flow *(held)*
- **#543**: firmware, bench, spec, records: NEC infrared RX decoder on the frozen ISA *(held)*
- **#793**: feat: publish JUnit evidence without the run host, checked forward

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

- **#796**: build: remove the unread klt_required_commands key from toolchain.json — closes #787 *(held: champion ratification hold)*

## Proposed

Issues carrying `loom:curated`.

- **#261**: LibreLane: max-cap on SRAM A_DOUT[5..6] is avoided by placement, not by construction *(curated)*
- **#265**: PR #263: netlist-dependent evidence re-mint for the A_DOUT buffers (#261) before merge *(curated)* *(held)*
- **#324**: Delete verification/_dut.py and stale _dut docstrings at next post-layout-sdf-regression / reset-pin-through re-mint *(curated)* *(held)*
- **#329**: T1 item 4: re-run klt lvs against the gate-level reference now that klayout-tools#2941 is closed *(curated)* *(held)*
- **#365**: T1 item 3: apply foundry-cell DRC exception for the SRAM macro once klt releases grading *(curated)* *(held)*
- **#397**: gap-to-submission: reconcile rows 7 and 11 with the #286 burst evidence and the closed klayout-tools#2635 *(curated)*
- **#435**: Ratification gate on merge_group: a batched queue group attributes flips to one PR's reviews *(curated)* *(held)*
- **#460**: CI flake: gds `viewer` job intermittently fails deploying to Pages ("No artifacts named github-pages") *(curated)*
- **#464**: Ratify the 8×4 submission allocation and verify it with the main-template precheck *(curated)*
- **#488**: firmware: NEC infrared RX decode from the demodulating receiver module (follow-up to #448) *(curated)*
- **#522**: T1 item 5: produce a post-route klt sta corner sweep (real clock tree, parasitics, complete IO constraints) as the klt timing evidence row 4 and DR 0007 are waiting on *(curated)* *(held)*
- **#529**: Formal: re-prove no_data_dependent_latency on a second engine and model the serial-load shift-in (characterization row 3) *(curated)*
- **#530**: Program storage: measured silicon load/readback at a recorded clock (characterization row 6 evidence half) *(curated)* *(held)*
- **#655**: Track the remaining UART row 10 timing evidence for RX, additional TX rates and pads *(curated)*
- **#656**: Distinguish the 3 ns observe point from the 16 ns sample point in the routed UART record *(curated)*
- **#684**: Re-measure the routed protocol suite on the merged tree to unblock PR #682 (merge with #681 stales both live post-layout-sdf-regression records) *(curated)*
- **#688**: Re-derive #397 evidence on re-timed SPI programs (PR #497 conflicts with #685) *(curated)*
- **#787**: layout/toolchain.json: klt_required_commands is read by nothing — nine pin paragraphs and DR 0005 open item 5 keep a list that gates no runner *(curated)*
- **#789**: Verification runners: blank the cocotb XML hostname and drop host descriptions from records (forward only) *(curated)*
- **#795**: check_lint_inventory.py does not enforce the non-test_ manifest entries, so check_firmware.py / check_datasheet.py can leave the lint manifest unnoticed *(curated)*

## Proposed (Architect / Hermit)

- **#304**: Verification: I2C pad model has no pull-up rise time, so fixed-count firmware margins are graded as if t_r = 0 *(architect)* *(held)*
- **#404**: Dedupe the two single-protocol gate-level runners: 78 of 82 body lines are identical *(hermit)* *(held)*
- **#405**: flow/: run-ps2-gate-level.sh and run-ws2812-gate-level.sh are 74 of 80 executable lines identical — consolidate, or record why not *(hermit)* *(held)*

## Epics

_None._

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 1 |
| Very important | 1 |
| Important | 8 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 0 |
| In Progress (`loom:building`) | 12 |
| Held, no other bucket | 11 |
| PRs awaiting review | 3 |
| Approved PRs awaiting merge | 1 |
| Curated | 20 |
| Architect / Hermit proposals | 3 |
| Active epics | 0 |
<!-- guide:plan-body:end -->
