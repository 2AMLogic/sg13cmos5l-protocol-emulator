# flow

Synthesis and place-and-route recipes (Yosys, OpenROAD), driven through klt
-- this program's own digital flow, distinct from the Tiny Tapeout template's
LibreLane flow (`src/config.json`, `.github/workflows/gds.yaml`). Per
`CLAUDE.md`'s two-flows rule, every synthesis/timing number this repo
reports names which flow produced it, and a disagreement between the two is
recorded rather than silently resolved.

## Contents

- `_klt.sh` — sourced-not-executed helper shared by the bash runners
  below (`run-sta-corner-sweep.sh`, `run-die-area-par.sh`,
  `run-power-par.sh`, `run-post-layout-sdf.sh`): `klt_resolve`,
  `klt_require_verbs`, `klt_export_pdk_root`, and `klt_response_path`
  (the `{path, scope}` / `2AMLogic/klayout-tools#2073` unwrap, named in
  exactly this one place — issue #47).
- `_gate_level_run.sh` — the shared executable body of the two
  single-protocol gate-level runners (`run-ps2-gate-level.sh`,
  `run-ws2812-gate-level.sh`), sourced-not-executed like `_klt.sh` (issue
  #404): the netlist/PDK/tool checks, the `\u_core.wait_cnt[0]` stuck-at-0
  fault injection, the two `test/Makefile GATES=yes` runs, the
  `results.xml` count parse and the `summary.json` writer, parameterised
  on the runner's `SCRATCH`, `NETLIST`, `MODULE` and protocol label. One
  runner file per protocol stays, because each experiment's live record
  hashes its runner.
- `synthesize-protocol-emulator.json` — a `klt.synthesize.request/1` recipe
  synthesizing `src/tt_um_2amlogic_protocol_emulator.v` against
  `sg13cmos5l_stdcell` via Yosys.
- `synthesize-program-memory.json` — the same recipe shape for
  `rtl/protocol_program_memory.v` (the 1024x16-bit program memory +
  serial load-phase logic, issue #19): same `klt.synthesize.request/1`
  schema, same cell library and corner, same 20 ns (50 MHz) clock
  constraint. Its results feed
  `verification/records/program-load-phase/` like any other run.
- `run-sta-corner-sweep.sh` — a standalone multi-corner static-timing
  runner (`klt sta`, verilog mode) over **one freshly synthesized gate-level
  netlist** of a recipe's output, at all six `sg13cmos5l_stdcell`
  liberty corners the PDK ships. This is the target-spec row-4 / T1
  item-5 corner-sweep leg (issue #20): the corner list in the script **is**
  the declared corner set this block is held to — the target spec and its
  decision records are now ratified (issue #17 / PR #29, so T1 item 5's
  verdicts are no longer provisional-on-a-draft), and folding the corner
  matrix into a spec decision record is tracked there. Every number it
  reports is a `geometry_source: "netlist_estimate"`
  number (cell delays + the liberty's own default `1k`/`top` wire-load
  model, never routing parasitics) — see the script's header for the
  environment requirements (`PDK_ROOT` must be exported for the common
  docker-wrapped `openroad`; `KLT_BIN` can point at a pinned install).
  Since issue #522 it parses the flow-of-record SDC's uniform 42-port IO
  delays into its request (`input_delay_ns`/`output_delay_ns` via
  `flow/sdc_constraints.py`), so timing-endpoint
  `constraint_completeness.status` is `complete`; see its header for the
  `--sdc` override.
- `run-sta-post-route-sweep.sh` — the post-route sibling of the runner
  above (issue #522, T1 item 5): a standalone multi-corner `klt sta` in
  **def mode** over the **flow-of-record post-route geometry** -- the
  routed DEF, the single nominal-RC extracted SPEF and the final SDC of
  the LibreLane `gds` workflow run (`--run-id <id>` downloads them,
  `--from <dir>` takes a download). One run per macro-characterized corner
  over the same frozen DEF/SPEF bytes: `geometry_source: "routed"`,
  `propagated_clock`, SPEF annotation verified across all linked signal
  nets (allowing only structurally unannotated `VGND`, `VPWR` and unused
  `ena`), and boundary constraints strictly parsed from the run's own SDC
  by `flow/sdc_constraints.py` (all 18 non-clock input ports and all 24
  output ports required, active `set_propagated_clock`, scalar or
  `-setup`/`-hold` clock uncertainty, driving cell, output load -- the
  same source `run-post-layout-sdf.sh` aligns to). Post-run invariants
  fail the run if any corner is not routed/propagated/constrained/complete
  on timing endpoints or fails SPEF annotation checks; negative slack
  stays a measured result. The SDC's `set_max_fanout` electrical rule is
  recorded in `electrical_rules_not_applied` (not applied by `klt sta`),
  and at `klt 0.9.2` `set_timing_derate`/`set_clock_transition` were not
  expressible in the `klt sta` request schema (2AMLogic/klayout-tools#7025,
  closed as a duplicate of #7014/#7015, which landed upstream after 0.9.2;
  adoption tracked in #556) and are recorded in
  `constraints-derived.json`, not applied -- the LibreLane figure and
  this klt figure stay separately labelled wherever both are quoted.
  Evidence: `verification/records/sta-corner-sweep/` (record
  `20261121-021116-a9c989e` is the post-route measurement of record).
- `sdc_constraints.py` — strict stdlib parser and validator for the
  flow-of-record post-route SDC and post-route `klt sta` SPEF/timing
  responses, shared by `run-sta-post-route-sweep.sh` and
  `run-sta-corner-sweep.sh` with unit tests in `test_sdc_constraints.py`.
- `run-die-area-par.sh` — the target-spec row-7 die-area leg (issue #21):
  synthesizes both existing tops fresh (`rtl/protocol_program_memory.v`
  and the stub `src/tt_um_2amlogic_protocol_emulator.v`), runs
  `klt place-and-route` on each with `target_stage: "place"` (floorplan at
  a stated utilization **through legalized placement** — one stage past
  the floorplan minimum issue #21's dependency note asks for, so the
  utilization figure is a placed one), then hands the requests and responses
  to `die_area_summary.py` (next entry), which writes
  `flow/die-area-par-results.json`. **Reference windows, not a tile pitch**
  (issue #752): the summary compares klt's measured die area against two
  windows looked up by name in `flow/tt-cmos5l-reference.json` — the `2x2`
  row-7 target and the `8x4` competition maximum — each the area
  `(urx − llx) × (ury − lly)` of the DIE_AREA the flow of record hardens a
  `tiles` value into, and sets the occupied-core estimate (core area ×
  placed utilization) against the `2x2` reference core. Until 2026-12 the
  runner instead multiplied the template comment's ≈167 × 108 µm tile by a
  tile count (issue #39 found the constant superseded; PR #689's review
  found the runner still emitting it), reading a die that is 1.23× the 2×2
  window as 2.24× a 72,144 µm² "budget"; the records up to
  `20261120-021531-bbbae57` stand as history of the measurement, not of
  that comparison. First P&R run of
  this flow against this PDK — the enabling pin verification is
  `layout/toolchain.json`'s 2026-09-22 paragraph (`klt place-and-route`
  verified live at that pin). `cts`/`route` are **not** reached:
  `sg13cmos5l_stdcell` has no verified CTS-buffer/routing-layer/antenna
  table entry in klt at this pin (a klayout-tools capability gap, recorded
  in the die-area record — not worked around). Same environment
  requirements as the corner sweep (`PDK_ROOT`, `KLT_BIN`,
  docker-wrapped `openroad`).
- `die_area_summary.py` — the JSON writer behind `run-die-area-par.sh`
  (issue #752): reads each design's request and klt responses out of the
  runner's scratch directory and owns every decision in the summary that
  has to be testable without a PDK — the per-name window lookup and
  rectangle area, the reference core (the feasibility probe's own
  `core_box` margin model, imported so the two cannot drift, over the SITE
  dimensions read from the stdcell LEF), the occupied-core estimate
  `core_area_um2 * utilization_pct_at_stage / 100`, and the comparisons,
  each labelled with its window and units. It refuses to emit the retired
  pitch-derived fields (`RETIRED_KEYS`). Self-test without a PDK, klt or
  OpenROAD: `python3 flow/test_die_area_summary.py` (in `npm run lint`),
  which replays the archived responses of record
  `20261120-021531-bbbae57` through the writer and through the real
  runner over a fake `klt`.
- `run-power-par.sh` — the T1 item-11 part-2 power-PDN leg (issue #523):
  a separate `klt place-and-route` run of the macro-backed top
  (`tt_um_2amlogic_protocol_emulator`) carrying a `request.power` block,
  so the response states the grid the klt flow builds (`power.pdn`, the
  tap-cell statement, every `straps[].layer`, the DEF-measured
  `power.placed` audit). `run-die-area-par.sh` above is deliberately
  untouched — its byte-stable die-area numbers are the measurement of
  record — and this runner's floorplan/synthesis inputs are a copy of
  that runner's for the top only. Two steps: a probe (the same request
  minus `request.library`, rejected up front with the missing-input
  diagnostic — `sg13cmos5l_stdcell` has no built-in klt power table) and
  the full run (`power` + `library`: explicit Metal1 followpin rail +
  Metal4 straps mirroring `src/pdn_cfg.tcl`/`src/config.json`, nothing
  above Metal4; `power_pins` for the cells' VDD/VSS and the macro's
  VDD!/VDDARRAY!/VSS!; `tapcell: null` per the PDK's own "no endcap and
  welltie cells in ihp-sg13cmos5l"; PDK `FILL_CELLS` fillers, inert at
  `target_stage: "place"`). The summary cross-checks every strap layer
  against the ERC spec's stackup (`flow/erc-librelane-gds.json`, whose
  stackup names use the LEF spelling for exactly this comparison). Same
  environment requirements as the die-area runner (`PDK_ROOT`, `KLT_BIN`,
  docker-wrapped `openroad`).
- `drc-librelane-gds.json`, `extract-librelane-gds.json`,
  `lvs-librelane-gds-*.json` and the `klt erc` run on the same GDS read the
  layout of record by its tree path under
  `verification/records/librelane-gds-signoff-check/artifacts/<record-id>/`.
  When that layout is held in the artifact store (issue #1140), fetch it
  first: `python3 verification/artifact_store.py --restore-request
  flow/<request>.json` for a request, `--restore <tree path>` for the GDS
  `klt erc` takes on its command line. Each uses `klt artifact get`, writes a
  file only when its sha256 and size verify, and exits nonzero otherwise. It
  is a no-op while the files are tracked, so it is safe to run every time.
- `run-post-layout-sdf.sh` — the T1 item-7 post-route SDF regression
  runner (issue #26): downloads the `gds` workflow's `tt_submission` +
  `GDS_logs` artifacts (or takes `--from <dir>`), freezes the final
  **post-route gate-level netlist** and the **per-corner SDFs** LibreLane's
  post-route STA stage emits, and re-runs this repo's own committed cocotb
  bench (`verification/test_protocol_emulator.py`, via
  `testbench.search_path`) against that netlist with `options.sdf` set —
  one `klt functional-verification` run per emitted corner, each required
  to report `environment.sdf.annotated: true` and `status: "pass"`. Since
  issue #106 the bench file is the same but the testbench module is
  `verification/sdf_alignment.py`, which runs the bench's tests at the
  clock period, input delay and output delay of the gds run's own final
  SDC (read by the runner, frozen as `alignment.json`): stimulus at +input
  delay after each clock pin edge, pin reads at period minus output delay.
  The white-box `test_alu_flags_whitebox` is reported skipped there (no
  `u_core` scope in a flattened netlist). The
  SDF normalization it applies for Icarus 13.0 (header `min::max` triplets
  filled, klayout-tools#1880; all-zero INTERCONNECTs onto assign-aliased
  ports dropped, klayout-tools#2285) is mechanically audited per corner in
  a `*.normalization.json` report; original and normalized bytes are both
  frozen by the evidence record
  (`verification/records/post-layout-sdf-regression/`). Environment:
  `klt` installed via `./scripts/setup-env.sh` (`layout/toolchain.json`
  declares the unpinned `klayout-tools` requirement since issue #371;
  `KLT_BIN` honored), Icarus >= 13.0, a resolvable `ihp-sg13cmos5l` PDK,
  and `gh` for `--run-id` mode. **Protocol suite (issue #217, opt-in):** `--suite protocols`
  (optionally `--protocol uart_tx|spi|i2c_sr`, repeatable) keeps the same
  acquisition, normalization and SDC alignment but runs the committed UART
  TX, SPI modes 0-3 and I2C write / repeated START / read / stretch benches
  through `verification/sdf_protocol_{uart_tx,spi,i2c_sr}.py`, one klt run
  per (corner, protocol), strictly serial. Each run is graded by
  `post_layout_protocols.py` and the matrix, with the SRAM (zero-delay
  FUNCTIONAL) and pad (zero-delay model) limitations, goes to
  `flow/post-layout-sdf-protocol-results.json`; any failed, missing or
  unannotated cell exits non-zero. `--suite core` (the default) is
  unchanged. Self-test without a routed run:
  `python3 flow/test_post_layout_protocols.py` (in `npm run lint`).
- `run-post-layout-sdf-eth-10bt.sh` — the 10BASE-T transmit bench
  (`verification/test_multi_engine_eth_10bt.py` through
  `verification/sdf_protocol_eth_10bt.py`) on the same post-route netlist and
  SDFs, per corner, at 60 MHz (issue #877). It goes through
  `run-post-layout-sdf.sh` unchanged, as `run-post-layout-sdf-reset-offsets.sh`
  does, because that runner is a provenance input of live evidence records,
  and then runs the bench once more per corner at this protocol's own period
  (16,666 ps; the SDC says 20 ns, the layout closes at 16.667 ns in STA record
  `20261224-075836-a6c2ee3`) with the SDC's input and output delays unchanged.
  Graded by `post_layout_eth_10bt.py`, which registers `eth_10bt` in the
  pinned grader's registries for its own process only: the frame decoded,
  the mutants rejected, and the TD+/TD- skew of every clk-edge-launched pair
  of pin transitions held to the corner's STA bound (`PE_SDF_CORNER`). Writes
  `flow/post-layout-sdf-eth-10bt-results.json` (gitignored).
- `run-post-layout-sdf-end-to-end.sh` — the cold power-up end-to-end chain
  (`verification/test_firmware_end_to_end.py` through its pin-only wrapper
  `verification/sdf_protocol_end_to_end.py`: hear CAN, load the CAN program,
  acknowledge a retried frame; hear UART, load the UART program) on the
  post-route netlist and SDFs, per corner, at the SDC's own period (issue
  #870). It does not go through `run-post-layout-sdf.sh`: that runner's
  rename guard refuses on today's tree (`test_firmware_classify_learned.py`
  reads `u_eng1_pm.u_sram`), and it is a provenance input of live records,
  so this runner reuses the preparation transforms
  `scripts/run_silicon_assurance.py` already carries (`prepare_sim_netlist`,
  `normalize_sdf_text`, which mirror the pinned runner's) and writes the
  same klt request shape. One klt run per (corner, case); `--rtl` runs the
  wrapper on the RTL for the reference figures every corner's pin-visible
  split is held to (`--reference`, `post_layout_end_to_end.py`, tolerance a
  quarter cycle); `--jobs 2` runs two cells at once. Graded by
  `post_layout_end_to_end.py`: the klt envelope annotated and passed, the
  one expected test, and the wrapper's report saying what the case requires
  at the pins (the slots read, the bus row, the node's own record, every
  output transition before the SDC sample point). Writes
  `flow/post-layout-sdf/end-to-end/{routed,rtl}/results.json` (gitignored).
  Self-test without a routed run: `python3 flow/test_post_layout_end_to_end.py`
  (in `npm run lint`). Run the short-pulse and deadline test with Icarus
  and cocotb 2.1 using `python3 verification/test_end_to_end_pins.py`.
  When archiving a routed cell, use `python3 flow/post_layout_end_to_end.py
  publish --envelope "$cell/klt-functional-verification.published.json"
  --dst "$archive/results_icarus.xml" --output-envelope
  "$archive/klt-functional-verification.published.json" --repo-root "$PWD"`
  from the repository root. Run this after copying the other artifacts
  so the envelope names and hashes the final XML.
- `run-reset-power-up-gate-level.sh` — target-spec row 14 /
  `spec/verification-plan.md` section 8 (issue #131): reset, power-up and
  reselect on the **LibreLane gate-level netlist** (default: the frozen
  copy under `verification/records/post-layout-sdf-regression/`),
  zero-delay, Icarus + cocotb through `test/Makefile` `GATES=yes`, the same
  plumbing `run-firmware-gate-level.sh` uses. It runs the reset-coverage
  listing (`verification/reset_coverage.py` against
  `verification/reset_coverage_justifications.json`) and the bench
  `verification/test_reset_power_up.py` (every flop forced to X or to a
  seeded random value, 8 recorded seeds, the SRAM array random or X, then
  `rst_n`), then three negative controls that must fail: a flop whose
  reset is tied off and which drives `uio_oe[0]` (bench and coverage
  check), a stale justification entry (coverage check), and the boot ROM
  bypassed at reset (bench). The netlist file is never edited; the
  mutants are copies, diffed into the scratch dir. Produces no synthesis
  or timing number of either flow. Needs `PDK_ROOT`, `iverilog` and
  `cocotb-config` (a throwaway venv is enough). Scratch:
  `flow/reset-power-up/` (gitignored). Evidence:
  `verification/records/reset-power-up/`.
- `run-sram-macro-feasibility.py` — the issue #39 program-memory feasibility
  probe: does an SRAM macro implementing DR 0001's ratified 256×16 program
  memory exist for this PDK, and does it fit a legal Tiny Tapeout CMOS5L tile
  allocation? Stdlib-only Python plus three read-only klt verbs
  (`pdk find`, `stats`, `layers`). It resolves the PDK, reports whether
  `libs.ref/sg13cmos5l_sram` exists **and how** (it is a symlink into the
  SG13G2 tree — load-bearing, see the record), reads the whole `RM_IHPSG13_1P_*`
  family's footprints out of their LEF `SIZE` statements, cross-checks the
  selected macro's GDS layer inventory against the **competition precheck's
  own** CMOS5L layer allowlist (resolved through the PDK's `.lyp` exactly as
  `precheck.load_layers()` does), and re-derives the tile budget for every
  legal `tiles` value. **It runs no synthesis, P&R, STA or DRC and claims no
  utilization/timing/routability result.** Evidence:
  `verification/records/program-memory-macro-feasibility/`.
- `tt-cmos5l-reference.json` — the upstream constants that probe depends on,
  vendored with repo/ref/blob-sha provenance rather than transcribed:
  `tech/ihp-sg13cmos5l/tile_sizes.yaml` (the **DIE_AREA per `tiles` value the
  flow of record actually hardens into** — not the template comment's
  order-of-magnitude 167 × 108 µm tile), `precheck/tech_data.py`'s
  `valid_layers_ihp_sg13cmos5l` allowlist, this repo's own `src/config.json`
  margins, and how `tt-gds-action@ihp-cmos5l` materializes the PDK. Read by
  `run-sram-macro-feasibility.py` (every `tiles` value) and, since issue
  #752, by `die_area_summary.py` (the `2x2` and `8x4` windows). Both
  upstream files are taken at the `ihp-sg13cmos5l` branch of
  `TinyTapeout/tt-support-tools`, which is the ref
  `tt-gds-action@ihp-cmos5l` defaults `tools-ref` to — i.e. the ref this
  repo's `gds` workflow really runs. Keep it append-only: re-vendor under a
  new provenance stamp, never edit a value under an old one.
- *(removed)* `run_synthesize_direct_yosys.py` — the historical direct-Yosys
  stopgap runner for the recipes above, written while
  `2AMLogic/klayout-tools#1786` (liberty-naming) was open. That gap closed
  2026-09-14; with `layout/toolchain.json`'s klt pin at 1d964cf4 or later,
  plain `klt synthesize` drives the synthesis leg itself (verified live
  2026-09-21, issue #20), and `run-sta-corner-sweep.sh` uses it that way.
  The script was **retired from the active path** on 2026-09-21 and
  **deleted** on 2026-10-07 (issue #32). It had been kept until then only
  because records hashed it as an input. Those records are all superseded
  now, and `verification/check_records.py` does not re-hash a superseded
  record's inputs: `synthesis-baseline` `20260914-032200-7e4a21a` →
  `20260914-203044-45af1c2` → `20260930-195410-ead870a`, and
  `program-load-phase` `20260921-185910-248bf61` →
  `20260930-195410-ead870a`. Neither successor lists the script as an
  input. The superseded records still cite it by path and content hash as
  frozen history. Recover the bytes with
  `git show 01c0095:flow/run_synthesize_direct_yosys.py` if you need them.
  Mentions in `_klt.sh` / `run-sta-corner-sweep.sh` comments stay on
  purpose, because live records hash those files whole.

Run the (now-canonical) synthesis leg with:

```bash
klt synthesize flow/synthesize-protocol-emulator.json --pdk ihp-sg13cmos5l --format json
```

Run the STA corner sweep with:

```bash
./flow/run-sta-corner-sweep.sh                 # all 6 shipped corners
KLT_BIN=.venv/bin/klt ./flow/run-sta-corner-sweep.sh   # pinned local install
```

Both write scratch under `flow/.klt/`, `flow/sta-sweep/`,
`flow/sta-corners/`, and `flow/sta-corner-sweep-results.json` (all
gitignored); the evidence record under
`verification/records/sta-corner-sweep/artifacts/` freezes the copies
that constitute the claim.

Run the die-area leg (issue #21) with:

```bash
./flow/run-die-area-par.sh
KLT_BIN=.venv/bin/klt ./flow/run-die-area-par.sh       # pinned local install
```

It writes scratch under `flow/.klt/`, `flow/par-scratch/`, and
`flow/die-area-par-results.json` (all gitignored); the evidence record
under `verification/records/die-area-baseline/artifacts/` freezes the
copies that constitute the claim.

Each design in `flow/die-area-par-results.json` reports three utilization
figures under `place_and_route`. The `requested_utilization_pct` comes from
the request's `floorplan.utilization_pct` (40% for both designs).
`floorplan_utilization_pct` is klt's measurement at the named `floorplan`
stage. `utilization_pct_at_stage` is klt's measurement at `stage_reached`
(legalized placement for this run). The measured `die_area_um2` and
`core_area_um2` also come from the placement response.
`occupied_core_area_um2_estimate` equals `core_area_um2 × utilization_pct_at_stage / 100`.

Each entry in `die_area_vs_reference_windows[]` gives the window's
`window`, `role`, `units` and `window_die_area_um2`, plus the measured
die's `ratio` and `percent` of that area. `occupied_core_vs_reference_core`
compares the occupied-core estimate with the `window_core_area_um2` of
the `2x2` window. At the top level:
`reference_geometry` (the `source`, the vendored provenance of the table,
the `site`, and each window's `die_um`, `die_area_um2`, `core_um` and
`core_area_um2`), `floorplan_inputs` (read back from the request the
runner sent to klt), `scope` (the `conclusion_stage`: a utilization-sized
floorplan at legalized placement, not a fixed-window fit) and
`denominators` (the request, the measured utilization, the die/window
ratios and the occupied-core ratio do not share one). The writer refuses
the retired fields (`tile_budget` and all it held). Without a PDK,
`python3 flow/test_die_area_summary.py` (in `npm run lint`) replays the
archived responses of record `20261120-021531-bbbae57` through the writer
and the real runner over a fake `klt`.

Run the program-memory macro feasibility probe (issue #39) with:

```bash
./flow/run-sram-macro-feasibility.py
KLT_BIN=.venv/bin/klt ./flow/run-sram-macro-feasibility.py   # pinned local install
```

It needs only a resolvable `ihp-sg13cmos5l` PDK and `klt` — no `openroad`, no
docker — and writes `flow/sram-macro-feasibility-results.json` (gitignored);
`verification/records/program-memory-macro-feasibility/artifacts/` freezes the
copy that constitutes the claim.

See `verification/README.md` for the append-only evidence-record convention
these runs feed, and the root `README.md` / `CLAUDE.md` for why this flow
and the Tiny Tapeout LibreLane flow (`.github/workflows/gds.yaml`) are kept
as two independently-recorded flows rather than one.
