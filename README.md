# sg13cmos5l-protocol-emulator

A Protocol emulator ASIC on the [IHP SG13CMOS5L](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/dev/ihp-sg13cmos5l) open PDK,
designed by AI agents driving
[klayout-tools](https://github.com/2AMLogic/klayout-tools) and the open-source
flow — cocotb + Icarus for verification, Yosys and OpenROAD for implementation.

It is a tiny CPU whose instruction set is built for exactly one job — reading
pins, writing pins, counting cycles, and hitting timing precisely — so that a
real serial protocol (UART, SPI, I2C to start; low-speed USB and 10 Mbit
Ethernet as stretch goals, not built; see
[DR 0015](spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md)
for the proposed verdict) is implemented in firmware running on the chip
rather than in fixed logic. One chip, many protocols, chosen at run time by
the program it loads. The catalog of candidate protocols beyond the built
set — every seed protocol ranked by sourced demand and fit, with the ranked
build shortlist — is
[`docs/protocols.md`](docs/protocols.md). It is this program's entry in the
[Jane Street Protocol Emulator ASIC Competition](https://blog.janestreet.com/protocol-emulator-asic-competition/)
(submissions due 2027-01-18, targeting the March 2027 CMOS5L shuttle via
[Tiny Tapeout](https://tinytapeout.com/)), and it is built in public from the
first commit because the competition asks for exactly that.

![fleet burndown](https://raw.githubusercontent.com/2AMLogic/2am/main/fleet-metrics/charts/sg13cmos5l-protocol-emulator.svg)

## Status

**Implementation and verification are underway.** The two-key review ratified
target-spec rows 1–12. Rows 13 and 14 remain proposed. The repository contains the
ISA core, SRAM-backed 256×16 program memory, a Python assembler, and UART TX/RX, four-mode
SPI controller, and Standard/Fast-mode I2C controller firmware with DUT-facing
benches. See [`rtl/README.md`](rtl/README.md) and
[`firmware/README.md`](firmware/README.md) for the implemented design.

DR 0012's control space is implemented: `WCTL`/`RCTL` provide runtime pin
direction and open-drain control, program-memory access, CRC-16/XMODEM over
committed words, and a fixed-latency `RUN` jump. The
[control-space evidence](verification/records/control-space/records/20261009-210912-a46a399.md)
records the RTL bench and mutant checks. The
[logical, zero-delay I2C pad model](verification/records/uio-pad-model/records/20261010-025453-865cf4a.md)
now resolves the bus through the design's own `uio_oe` and `uio_out`; it does
not characterize electrical pad timing. The
[DR 0013 boot ROM](verification/records/boot-rom/records/20261010-004726-197191d.md)
is implemented, with UART and SPI-flash boot loaders
([UART record](verification/records/boot-uart/records/20261211-213242-8902fe6.md);
the count-byte aliasing of
[DR 0013 finding F8](verification/records/boot-uart/records/20261010-164351-57c5c8c.md)
is now rejected by a count-complement byte,
[record](verification/records/boot-uart/records/20261211-213243-8902fe6.md), #211;
[SPI-flash record](verification/records/boot-spi/records/20261211-224803-29399d1.md);
#139, #140). During serial load, the host can read both bytes of the running CRC on
`uo_out` before switching to run mode ([load-integrity evidence](verification/records/load-integrity/records/20261211-212515-8902fe6.md)).

The competition's LibreLane flow has routed the macro-backed core in the 8×4
Tiny Tapeout submission allocation (`1724.16 × 710.64 µm`, DR 0026). Its [committed PDN/area record](verification/records/librelane-pdn-bridge/records/20261211-203605-8902fe6.md)
reports die area 1,225,257 µm² (6.92 % core occupancy, 0 max-cap, max-slew and max-fanout violations) and passing `gds`, `precheck`, `gl_test`, and
`viewer` jobs. LibreLane timing evidence covers three macro-supported corners
at the 20 ns (50 MHz) constraint; the remaining timing/specification gaps are
tracked in [`spec/gap-to-submission.md`](spec/gap-to-submission.md).

Post-route `klt sta` (`klt 0.10.0`, IHP-Open-PDK `e73adb404573`, def mode over the
routed DEF and nominal-RC SPEF with propagated clock) also closes both setup and
hold at 20 ns across all three macro-characterized corners, superseding the
pre-CTS netlist estimate whose hold failed without CTS/hold repair. LibreLane
provides the post-route timing of record. The [STA record](verification/records/sta-corner-sweep/records/20261211-203700-8902fe6.md)
compares the two measurements. Issue #389 (macro-backed klt place-and-route) is closed; its
[die-area record](verification/records/die-area-baseline/records/20261211-203610-8902fe6.md)
holds the utilization-sized placement measurement (160,268 µm², 13.08 % of the 8×4 die).
Evidence from the two flows is recorded separately under
[`spec/decision-records/0002-flow-of-record.md`](spec/decision-records/0002-flow-of-record.md).
Nothing has been taped out or measured on silicon. Low-speed USB and
10 Mbit Ethernet remain stretch goals and are not built. The proposed verdict
is in [DR 0015](spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md)
(unratified): low-speed USB transmit-only with protocol-neutral primitives,
10BASE-T and all receive deferred. The hand-counted current-ISA baseline it
starts from is [DR 0011](spec/decision-records/0011-stretch-protocols-feasibility.md).

## Built agent-native

Every specification, decision record, testbench, and line of documentation in
this repo is produced by AI agents working from the proposed spec and an
append-only evidence trail — not human-authored work that agents merely
assisted with. Verification is the product: every claim traces to a recorded
result. Where the agents hit friction with the open-source tooling — most often
[klayout-tools](https://github.com/2AMLogic/klayout-tools) — that friction gets
filed as a public issue against the tool itself, so the fix benefits everyone
using IHP SG13CMOS5L, not just this repo.

The full account is in
[`docs/submission/ai-use.md`](docs/submission/ai-use.md). It covers the agent
workflow as observed, which checks are mechanical, which decisions belong to
the operator, the two-key ratification history, and the limits of agent review and
AI-generated verification.

## Target specification

The full target-spec table — every commitment, its source citation, and
what verification artifact checks it — lives in
[`spec/target-spec.md`](spec/target-spec.md) (Status: **RATIFIED**, as
targets; the per-row register is
[`spec/decision-records/0004-target-spec-ratification.md`](spec/decision-records/0004-target-spec-ratification.md)).
The table's rows 1–12 and decision records 0001–0004 are ratified by the program's
two-key (`RATIFY-KEY`) mechanism: one EE-key review and one market-key
review, neither held by the author, on pull request #242, whose merge commit
is the ratification record
([`spec/decision-records/0009-two-key-ratification-act.md`](spec/decision-records/0009-two-key-ratification-act.md),
issue #44). An earlier `RATIFIED` claim, dated 2026-09-21, was an assertion
rather than an act and was withdrawn; that history is in
[`spec/decision-records/0006-two-key-ratification-never-ran.md`](spec/decision-records/0006-two-key-ratification-never-ran.md).
Ratification binds those rows as targets. It does not make any row met.
Rows 13 and 14 (added 2026-10-09, after DR 0004's register) and decision
records 0005, 0007, 0008 and 0010–0018 are not bound by it and are still
`Proposed`.
Design decisions behind those targets (the ISA, which flow produces the submitted
GDS, the firmware toolchain) are recorded in
[`spec/decision-records/`](spec/decision-records/). The judge-facing
architecture and instruction-set document, distilled from those records and
checked against the assembler by `python3 scripts/check_architecture.py`, is
[`docs/submission/architecture.md`](docs/submission/architecture.md)
(provisional; the records it describes are Proposed). What's judged and how
it's checked is in [`spec/verification-plan.md`](spec/verification-plan.md).
Current status against every row and the 2027-01-18 deadline is tracked in
[`spec/gap-to-submission.md`](spec/gap-to-submission.md).

This block's evidence-tier (T1) state against the `klayout-tools` checklist
is graded, not hand-read: `klt signoff --manifest` renders it from the
committed block manifest at
[`manifests/sg13cmos5l-protocol-emulator.json`](manifests/sg13cmos5l-protocol-emulator.json)
(see [`manifests/README.md`](manifests/README.md) for how the report is
produced and where the committed verdict of record lives; the gap-to-T1
tracker is issue #27).

The `flow/` directory description below names Yosys and OpenROAD because that
is this program's klt iteration flow. The competition's submitted GDS uses the
Tiny Tapeout template's LibreLane flow, as described in the proposed
[`flow-of-record decision`](spec/decision-records/0002-flow-of-record.md).

## Reproducing the results

A judge-facing account of how the design was verified, with the claim-to-record
matrix, the negative controls, and what is not covered, is
[`docs/submission/verification.md`](docs/submission/verification.md).

Every recorded result lives under
[`verification/records/`](verification/records/), one directory per kind of
measurement, and each record's *Run configuration* names the exact command
that produced it. The index of all of them, with the bench, the cold-start
command and the recorded tool and PDK revisions, is
[`manifests/evidence/testbenches.txt`](manifests/evidence/testbenches.txt);
CI fails if a new kind of record appears without a line there. In short:

```bash
./scripts/setup-env.sh          # installs klayout-tools and the pinned cocotb packages
scripts/run-rtl-benches.sh      # every PDK-free RTL bench (Icarus + cocotb)
npm run lint                    # evidence-record, firmware and inventory checks (manifest: scripts/lint-manifest.txt, runner: scripts/run_lint.py; runs every entry, reports all failures)
scripts/signoff-report.sh --check-latest   # re-grade the T1 checklist
```

For synthesis, DRC/LVS, gate-level simulation and post-layout simulation,
set `PDK_ROOT` to the IHP-Open-PDK installation used by the record you are
reproducing: the live 8×4 LibreLane (`ttihp27a`) and `klt`-flow PDK records
both use IHP-Open-PDK `e73adb4045731ddec21634146d536380057f6a26` (118 commits
ahead of `f7bca32694fe`, which `klayout-tools`'s `scripts/fetch-ihp-sg13cmos5l.sh`
currently pins; earlier 2×2 records name `2bbec755dc67` (the gds runs), `607e18d4` (the dispatch host's checkout, e.g. synthesis record `20261010-172400-f8428aa`) or `f7bca32694fe` in
their own provenance; reproduce a historical run at the revision its own record names). The Tiny Tapeout `gds` workflow provisions the LibreLane
PDK independently, so the two flows' revisions are always attributed separately.
The formal checks use the OSS CAD Suite release pinned in
[`.github/workflows/ci.yml`](.github/workflows/ci.yml). For the fleet klt
version and PDK lookup instructions, see [the environment record](docs/environment.md).

## Repo layout

```
src/           Verilog sources, at the path the Tiny Tapeout template expects
info.yaml      Tiny Tapeout project metadata (top module, pinout, tile count)
test/          the Tiny Tapeout template's own cocotb harness (gds/test CI)
docs/          the Tiny Tapeout template's project datasheet source
flow/          synthesis + place-and-route (Yosys, OpenROAD), driven through klt
layout/        GDS + DRC/LVS reports (klayout-tools driven)
manifests/     the klt signoff block manifest that grades this block's T1 state
measurements/  silicon characterization (empty until tape-out)
rtl/           ISA core and SRAM-backed program memory; see rtl/README.md
firmware/      assembler, protocol programs, and committed build artifacts
spec/          proposed spec + decision records and ratification history
verification/  this program's own cocotb bench + append-only evidence records
```

`src/`/`info.yaml`/`test/`/`docs/`/the `.github/workflows/{gds,test,fpga,docs}.yaml`
files are based on the [Tiny Tapeout CMOS5L
template](https://github.com/TinyTapeout/ttihp-verilog-template/tree/cmos5l)
(issue #2), with documented core, PDN, and test-harness changes; the original
verification harness was ported from
[`2AMLogic/sky130-modexp`](https://github.com/2AMLogic/sky130-modexp).

The `gds` workflow — the LibreLane sign-off flow, and the only thing here that
builds a GDS — has passed end to end (`gds`/`precheck`/`gl_test`/
`viewer` all succeed) for the macro-backed ISA core, as recorded in the
[PDN/area evidence](verification/records/librelane-pdn-bridge/records/20261001-085017-21a2a63.md).
The earlier harness-bootstrap flow failed
before doing any work, on a confirmed upstream bug in the Tiny Tapeout action
it calls ([`TinyTapeout/tt-gds-action#52`](https://github.com/TinyTapeout/tt-gds-action/issues/52)),
which also skipped `precheck`/`gl_test`/`viewer`; that symptom stopped
reproducing on its own, and a
separate template gap that broke `gl_test` and a missing GitHub Pages setting
that broke `viewer` have both been fixed. Full write-up, including the
still-open upstream-issue caveat: [`layout/README.md`](layout/README.md).

## License

Apache License 2.0 — see [LICENSE](LICENSE).
