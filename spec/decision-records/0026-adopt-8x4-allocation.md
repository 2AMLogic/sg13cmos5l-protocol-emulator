# 0026: Adopt the 8×4 Submission Allocation the Competition Rules Set

Status: **Ratified** — by the two `RATIFY-KEY` reviews (one EE key, one
market key, neither held by the carrying PR's author or the design's
author) on pull request #483 (issue #464). That PR's merge commit is the
ratification record, the same act shape [`0009`](0009-two-key-ratification-act.md)
records for DRs 0001–0004. This file was written before either review: it
names no review URLs and no merge hash, because the reviews are posted on
the PR that carries it and those facts are read from the forge (DR 0009
§ "The act"). The `two-key gate (spec Status flips)` check on the carrying
PR holds it red until both keys release, which is the mechanism, not a
defect. A new file born `Ratified` is a flip the gate documents
([`docs/ratification-gate.md`](../../docs/ratification-gate.md) § "What
counts as a flip").
Date: 2026-11-19
Issues: #464 (this decision); closes the tile-size question in #273;
supersedes row 7's Target as [`0004`](0004-target-spec-ratification.md)
registers it and pull request #242 ratified it; revisits
[`0014`](0014-area-beyond-2x2.md)'s recommendation.

## Context

Row 7's binding Target has been "≤ 2×2 Tiny Tapeout tiles" since DR 0004's
register (2026-09-21), ratified by the two-key act on PR #242 (DR 0009).
Everything area-related this repo has measured since — the flip-flop
non-fit, the SRAM-macro path, the 2×2 placed figures — was measured against
that target. DR 0014 (Proposed 2026-10-09) recommended keeping 2×2 and
committed nothing past 6×4 "before the 8×4 template lands"; its own source,
the organizers' 2026-10-09 entrant update, then said "Design to 6x4 until
the 8x4 template is out."

That condition is now settled in the published competition rules. The
[competition post](https://blog.janestreet.com/protocol-emulator-asic-competition/)
carries an "Update November 9th" that states, under **The rules → Process**:

> Set the tile size in `info.yaml` to 8x4.

and under **The rules → Area**:

> The maximum area is 8x4 tiles per design. This is confirmed for the
> March 2027 shuttle, and Tiny Tapeout says the tile sizes are final.

The earlier 6×4 wording is retired. The same Process rule states that the
Tiny Tapeout IHP template's main branch now targets CMOS5L directly, so the
`cmos5l`-branch workflow pin this repository inherited is superseded by the
shuttle's `ttihp27a` tag. Issue #273's tile-size question is answered by
those published rules, and this record binds the `tiles: "8x4"` target
through the repository's two-key ratification path.

## The decision

1. **Row 7's binding Target is superseded: the design is submitted at the
   8×4 allocation.** `info.yaml` declares `tiles: "8x4"` in the same PR as
   this record, so the file never disagrees with the spec it is bound to.
   The allocation's geometry, per this repo's dated vendored reference
   (`flow/tt-cmos5l-reference.json`, from Tiny Tapeout `tt-support-tools`
   `tech/ihp-sg13cmos5l/tile_sizes.yaml`): die **1724.16 × 710.64 µm**
   (1,225,257.0624 µm²). Row 7's Target cell keeps its ratified words
   ("≤ 2×2 Tiny Tapeout tiles (draft)") as written — ratified history is not
   rewritten — and carries a dated note naming this record as the
   supersession, exactly as the spec's own header text was preserved
   verbatim under a superseding act (DR 0009). The row's Stretch cell
   ("Competition maximum: 6×4 tiles today; 8×4 is possible, not confirmed")
   is superseded the same way: the Area rule now confirms 8×4 for the
   March 2027 shuttle.

2. **The submission wiring moves to the template's main-branch `ttihp27a`
   flow.** Upstream `TinyTapeout/ttihp-verilog-template` lists `8x4` among
   the valid `tiles` values on `main` and pins every workflow in the family
   to `TinyTapeout/tt-gds-action@ttihp27a`. That annotated tag — resolved via
   `git ls-remote https://github.com/TinyTapeout/tt-gds-action.git 'refs/tags/ttihp27a^{}'`
   (as of the 2026-12-11 rebase) and verified to carry `pdk: ihp-sg13cmos5l`
   plus the `precheck` / `gl_test` / `viewer` / `docs` / `fpga/ice40up5k`
   subactions — resolves to commit
   **`715292c32fb10dbb8efe8e4378e66828e6977c05`**, which all six family
   references in `.github/workflows/{gds,docs,fpga}.yaml` now pin
   (`scripts/check_action_pins.py` enforces a single immutable 40-hex SHA
   across all family refs). The repo's own deliberate deviations from the
   template are preserved: explicit `pdk: ihp-sg13cmos5l`, the `main`-only
   branch guard on `viewer` (`if: github.ref == 'refs/heads/main'`, issue
   #460 / PR #480), and the repository-owned gate-level JUnit validator in
   `gl_test` (`scripts/check_test_results.py`, `docs/submission/README.md`
   R2(b)).

3. **Allocation vs. committed evidence records, kept distinct.** Every
   committed LibreLane placed evidence record on `main` at this PR's base
   remains a 2×2-die record (die 419.52 × 313.74 µm, 131,620.2048 µm²;
   newest committed core utilization **58.55 %** in
   `verification/records/librelane-corner-timing/records/20261011-144900-e5a0bae.md`
   after the #244/#246 primitive and boot-ROM additions, superseding the
   earlier 44.51 % figure in row 7's 2026-10-10 note). On the carrying PR
   itself, the `gds`, `precheck`, and `gl_test` CI jobs build and verify the
   8×4 floorplan directly (`1724.16 × 710.64 µm`, where the single-macro
   design occupies ~6.8 % of the 8×4 core), demonstrating that the fixed
   SRAM macro placement in `src/config.json` (`(91.2, 173.88)`, site
   multiples) and the Metal4 PDN bridge lattice in `src/pdn_cfg.tcl` remain
   DRC- and LVS-clean inside the larger 8×4 core box. Because the committed
   geometry-bound records under `verification/records/` have not yet been
   superseded by 8×4 runs (#465) and DR 0005 (SRAM macro) remains
   `Proposed`, row 7's status in `spec/target-spec.md` and
   `spec/gap-to-submission.md` stays **unmet** in this PR.

## What this record does not decide

- **No use of the extra area in this PR.** DR 0014's question — what area
  beyond 2×2 buys, and whether to spend it on additional engines or SRAM —
  stays a separate architectural decision. Nothing in this PR alters RTL,
  firmware, or macro count.
- **No relaxation of any other row.** Rows other than 7's Target are
  untouched, and no row's met/unmet reading changes.
- **No organizer query required.** The published "Update November 9th"
  competition rules settle #273 directly.

## Ratification

This record binds only through the two-key act on its carrying PR, per
[`spec/README.md`](../README.md) § "How ratification works here" and
DR 0004 § "The binding process": one `RATIFY-KEY: ee` review with a
releasing verdict and one `RATIFY-KEY: market` review with a releasing
verdict, from distinct reviewers, neither attributable to the PR's author or
the design's author. Until the act completes, this PR stays unmerged and
nothing in it binds; if it is closed unmerged, row 7's target stands as
PR #242 ratified it and `info.yaml` stays `"2x2"`.
