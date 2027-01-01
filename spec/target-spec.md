# Target Specification

Status: **RATIFIED** — rows 1–12 bound by the first two-key (`RATIFY-KEY`) act
on pull request #242 (issue #44;
[`decision-records/0009-two-key-ratification-act.md`](decision-records/0009-two-key-ratification-act.md)),
row 7's `8x4` allocation bound by the two-key act on pull request #483
([`decision-records/0026-adopt-8x4-allocation.md`](decision-records/0026-adopt-8x4-allocation.md)),
and **rows 13 and 14 (plus row 6's DR 0013 boot-ROM / CRC-16 clause) bound as
targets on 2026-12-12** by the second two-key act on the Release `S.3` carrying
pull request (issue #299;
[`decision-records/0028-second-two-key-ratification-act.md`](decision-records/0028-second-two-key-ratification-act.md)).
All **fourteen rows (1–14)** of this specification are now ratified as targets,
with DR 0004's separation of what a ratification *binds* from whether the
design has *met* it preserved intact (`spec/gap-to-submission.md` remains the
live evidence tracker). Proposed 2026-09-14 in issue #1.

> **Status text as written 2026-10-11 (DR 0009, pull request #242), preserved
> verbatim (superseded by the extended scope above, not deleted — DR 0028
> records why):**
>
> Status: **RATIFIED** — by the two `RATIFY-KEY` reviews (one EE key, one
> market key, neither held by the carrying PR's author or the design's author)
> on pull request #242 (issue #44). That PR's merge commit is the ratification
> record, and
> [`decision-records/0009-two-key-ratification-act.md`](decision-records/0009-two-key-ratification-act.md)
> is the record of the act and of what it binds. Proposed 2026-09-14 in
> issue #1.
>
> The ratification binds **rows 1–12 as targets**, exactly as
> [`decision-records/0004`](decision-records/0004-target-spec-ratification.md)
> registers them. **Rows 13 and 14 are not bound**: they were added on
> 2026-10-09, after DR 0004's register, their `State` cells say so, and they
> stay `Proposed` until an act of their own binds them. Row 6's Target cell
> carries a clause proposed 2026-10-09
> ([`decision-records/0013`](decision-records/0013-program-loading.md), the
> boot-ROM load "with every load integrity-checked (CRC-16) before it runs");
> that clause is not part of what binds here — row 6 binds as DR 0004
> registers it, and the DR 0013 clause stays `Proposed` with DR 0013 itself.
> **Nothing in the table
> below changes.** Every row's target,
> stretch entry, citable source, checking artifact and `State` reading stands
> as written, and DR 0004's separation of what a ratification *binds* from
> whether the design has *met* it is preserved: no row moves between target
> and met in either direction. The `State` column began as the one-line index of
> DR 0004's register, which is a 2026-09-21 snapshot; several cells have since
> had their evidence wording updated by dated notes (each says which issue and
> that the Target and the unmet reading are unchanged). Neither is the evidence
> state on the date of the act: the live met/unmet tracker is
> `spec/gap-to-submission.md`.
> A `[DR-4]` marker reads as *"as DR 0004 binds it"*.

> **Status text as written 2026-09-26, preserved verbatim (superseded by the
> text above, not deleted — DR 0009 records why):**
>
> Status: **PROPOSED — not ratified.** Proposed 2026-09-14 in issue #1.
> Reconciled 2026-09-26 per
> [`decision-records/0006-two-key-ratification-never-ran.md`](decision-records/0006-two-key-ratification-never-ran.md):
> the 2026-09-21 `RATIFIED` claim below rested on an act that never happened.
> The PR carrying
> [`decision-records/0004`](decision-records/0004-target-spec-ratification.md)
> was **#29**, and it merged (merge commit `8be9d1e`) with **zero**
> `RATIFY-KEY` reviews — in fact with zero PR reviews of any kind. The
> § "Ratification" section's own clause therefore fires: *"If this file's
> Status reads `RATIFIED` but the ratifying PR's record cannot show both key
> reviews, the ratification did not happen by mechanism, and this status is
> invalid until superseded by a later record that says so."* DR 0006 is that
> record.
>
> **Nothing in the table below changes.** Every row's target, stretch entry,
> citable source, checking artifact, and `State` reading stands exactly as
> written, and DR 0004's load-bearing separation — what a ratification *binds*
> versus whether the design has *met* it — is preserved intact: no row moves
> between target and met in either direction. What the reconciliation withdraws
> is only the claim that these rows *bind by mechanism*. They are this repo's
> proposed spec-of-record, unratified, and every verdict graded against them
> stays provisional by construction (T1 item 5) until two `RATIFY-KEY` reviews
> land on a carrying PR. The `[DR-4]` markers in the State column should be
> read as *"as DR 0004 proposes to bind it"*, not as a completed ratification.
> What made this a *spec* rather than a wishlist is unaffected: every row
> carries a citable source and a description of how the verification suite
> checks it, per `spec/verification-plan.md`.

> **Status line as written 2026-09-21, preserved verbatim (superseded by the
> text above, not deleted — DR 0006 records why):**
>
> Status: **RATIFIED** — proposed 2026-09-14 in issue #1; ratified
> 2026-09-21 in issue #17, via the program's two-key (EE + market) mechanism:
> the ratification act is the two `RATIFY-KEY` reviews on the PR that carries
> [`decision-records/0004-target-spec-ratification.md`](decision-records/0004-target-spec-ratification.md)
> (neither key held by that PR's author or the design's author — the marker
> convention both keys follow is documented in this repo's installed
> [`ratification/ee-key/SKILL.md`](../ratification/ee-key/SKILL.md) and
> [`ratification/market-key/SKILL.md`](../ratification/market-key/SKILL.md),
> "Output format"), and the merge commit is the ratification record. The
> ratification binds the **rows as targets** — every row's ratified state is
> explicit in the State column below and in
> [`decision-records/0004`](decision-records/0004-target-spec-ratification.md)'s
> per-row register; no row is carried as *met* unless its State says so, and
> the rows whose evidence does not exist yet (2, 10–12: no evidence at all;
> 4, 7: cell counts only, no STA or die-area number on either flow) are
> ratified as targets with that said out loud. What made it a *spec* rather
> than a wishlist before ratification still holds: every row carries a
> citable source and a description of how the verification suite checks it,
> per `spec/verification-plan.md`.

This table supersedes the draft table formerly inline in `README.md` (see
that file's "Target specification" section, now a pointer here). Rationale
for design choices that produced these numbers — not just the numbers
themselves — lives in `spec/decision-records/`.

## How to read this table

- **Target** is the committed value this spec asks the design to hit.
- **Source** is the citable origin of the bound — a competition rule, a
  platform constraint from the submission template, a protocol standard's
  timing table, or (where no external body governs the interface) a named
  decision record in this repo.
- **Checked by** names the verification artifact from
  `spec/verification-plan.md` that is expected to exercise this row. A row
  with no artifact yet is a gap, tracked in `spec/gap-to-submission.md`.
- **State** is the row's status *as ratified by
  [`0004-target-spec-ratification.md`](decision-records/0004-target-spec-ratification.md)*
  (`[DR-4]`), read as two axes: what the ratification bound, and whether the
  design has met it. `Target [DR-4] — unmet` is a binding target with no
  evidence yet (ratified *as a target*, not carried as met — this is the
  state the 2026-09-21 ratification deliberately makes explicit for rows 2
  and 10–12); `Target [DR-4] — unmet; not carried as met` adds the
  ratification record's explicit bar against rows 4 and 7 being read as met
  (no STA result / no die-area number exists on either flow); `Stretch
  target [DR-4]` marks an aim that binds nothing numeric; `Ratified
  [DR-4] — met` marks a row whose checked-by artifact exists and passes
  *for the current stub top*. The per-row statements, evidence, and tracking
  issues live in 0004's register — this column is its one-line index, and
  the live met/unmet tracker of record is `spec/gap-to-submission.md`.

## Rows

| # | Parameter | Target | Stretch | Source | Checked by | State |
|---|---|---|---|---|---|---|
| 1 | Protocols emulated in firmware | UART (8N1, 9600–1,000,000 baud), SPI (modes 0–3, controller, SCLK ≤ f_clk/4), I2C (Standard-mode 100 kHz + Fast-mode 400 kHz, controller) | — | [Jane Street Protocol Emulator ASIC Competition post](https://blog.janestreet.com/protocol-emulator-asic-competition/): "Start with UART, SPI, and I2C." *Quote made verbatim 2026-10-10 (issue #85).* | Constrained-random protocol-traffic suite (§4, verification-plan.md), one per protocol | Target [DR-4] — unmet. *Evidence wording updated 2026-10-09 (issue #142); the Target column and the unmet reading are unchanged.* *Evidence wording updated 2026-10-10 (issue #164); the Target column and the unmet reading are unchanged.* Firmware for all three protocols runs on the ISA core (`rtl/protocol_core.v`, record `verification/records/core-datapath/records/20261010-020604-ed5f2d1.md`) and is graded by the independent reference models. UART: TX at 50 cycles/bit (`verification/records/firmware-uart/records/20261010-040735-c48e4f2.md`); TX at 5,208 cycles/bit and RX at 50 / 434 / 5,208 cycles/bit (`verification/records/firmware-uart-rx/records/20261010-040736-c48e4f2.md`). SPI: controller, modes 0–3 (`verification/records/firmware-spi/records/20261010-040750-c48e4f2.md`). I2C: controller write at Standard and Fast mode (`verification/records/firmware-i2c/records/20261010-040813-c48e4f2.md`); write, repeated START and one-byte read, with clock stretching (`verification/records/firmware-i2c/records/20261010-040816-fb86d71.md`); both on a logical, zero-delay pad model that resolves SCL and SDA from the design's own `uio_oe` / `uio_out` (`verification/records/uio-pad-model/records/20261010-040848-fb86d71.md`). The constrained-random suite named in Checked by exists: 80/80 generated programs pass (UART TX, SPI, I2C write, I2C write/read) and the negative controls fail (`verification/records/random-regression/records/20261010-041004-fb86d71.md`). The directed UART TX, SPI and I2C benches also pass on the LibreLane gate-level netlist, zero-delay, with the I2C benches on the pad model (`verification/records/firmware-gate-level/records/20261010-044333-89cd241.md`). The row stays unmet: UART RX is not in the constrained-random suite; the I2C pad model is logical, not electrical, so there is no rise-time, pad-delay or drive-strength evidence and no I2C drive has reached a silicon pin; the runtime pin mode it exercises (DR 0012) and DR 0008 and DR 0001 are Proposed. Every rate is a core-cycle count; the clock is row 4's unconfirmed target, so no baud, SCLK or kHz figure is measured. *As written 2026-09-21, superseded by the wording above:* (no RTL, firmware, or protocol suite yet; DR 0001's cycle-budget sketches are the sufficiency evidence) *Dated note 2026-10-12 (issue #271, market-key finding 1; the Target column and the unmet reading are unchanged):* the "SCLK ≤ f_clk/4" in this row's SPI Target is the same ceiling as row 11 and carries the same reading; see row 11's 2026-10-12 note for the two SPI numbers. *Dated note 2026-10-12 (issue #281):* UART TX now has firmware evidence at the 434-cycle (115,200-class) period as well as 50 and 5,208 (`firmware/asm/uart_tx_115200.asm`, `verification/records/firmware-uart-rx/records/20261012-054843-243b6a4.md`); status unchanged. *Dated note 2026-11-06 (issue #386; the Target column and the unmet reading are unchanged, and the sentence above that UART RX "is not in the constrained-random suite" is superseded by this note, not rewritten):* since #192 the seeded constrained-random regression includes a `uart_rx` family over the committed 50 / 434 / 5,208 cycles-per-bit receive programs (introduced in `verification/records/random-regression/records/20261010-122208-ff79ed0.md`; newest chain tip `verification/records/random-regression/records/20261011-230719-66d2731.md`, PASS). Still unmet for the reasons above that this does not touch: the logical zero-delay I2C pad model, fixed payloads, and Proposed DRs. |
| 2 | Stretch protocols | — | Low-speed USB 1.1 (1.5 Mbit/s), 10BASE-T Ethernet (10 Mbit/s) | Same competition post: "Stretch goals include low-speed USB and 10Mbit Ethernet." *Quote made verbatim 2026-10-10 (issue #85).* | Not yet designed; enters this spec only if DR 0001's ISA can show a cycle budget for it (none shown yet — see gap tracker) | Stretch target [DR-4] — aim ratified, nothing numeric bound (no cycle-budget sketch exists; the row's own entry condition is unmet, so it commits to no value — ratified as a *target*, explicitly not met) |
| 3 | Timing determinism | No instruction's cycle latency depends on the data it operates on; every pin sample/drive and every `WAIT` lands on a cycle computable by reading the program alone | — | `spec/decision-records/0001-isa.md` (this repo's design commitment — no external body specifies CPU timing determinism) | Formal property `no_data_dependent_latency` (§2, verification-plan.md) | Target [DR-4] — unmet (a design commitment, now bound; the formal property itself is not yet written) *Dated note 2026-10-12 (issue #271, EE-key review N2; the Target column and the unmet reading are unchanged):* the formal property no longer "is not yet written" as this State cell reads from 2026-09-21. `no_data_dependent_latency` exists (`verification/formal/no_data_dependent_latency.sv`) and its live record passes on `rtl/protocol_core.v` with DR 0015's P1/P2 (`verification/records/no-data-dependent-latency/records/20261010-160900-9d62f29.md`; Yosys + Z3 bounded model check, RTL only, with a stated depth and no unbounded proof; read the record for the limits). That understated the evidence, which is the safe direction. This note does not carry the row as met. |
| 4 | Core clock | ≥ 50 MHz timing closure on CMOS5L (flow of record per DR 0002) | 100 MHz | README draft baseline (2026-09-12 standup) informed by typical Tiny Tapeout `clock_hz` operating points; no shuttle-specific clock spec exists yet for the CMOS5L TT template | Static timing analysis in the flow-of-record's sign-off run (gate-level regression, §3, verification-plan.md) | Target [DR-4] — unmet; not carried as met. *Evidence wording updated 2026-10-10 (issue #85); the Target column and the unmet reading are unchanged; the 2026-10-02 wording is kept under § "Dated notes — 2026-10-10" below.* **LibreLane flow** (post-route, 20 ns): 50 MHz closes at all 3 corners that flow emits for the macro-backed design (`nom_slow_1p08V_125C`, `nom_typ_1p20V_25C`, `nom_fast_1p32V_m40C`), with 0 setup and 0 hold violations; worst hold slack is 0.114 ns at the fast corner, and the flow reports a few max-capacitance and max-fanout violations, which are not timing violations (`verification/records/librelane-corner-timing/records/20261010-020340-ed5f2d1.md`). **klt flow**: no result at any corner; the leg is blocked on klayout-tools#2635, still open (`verification/records/sta-corner-sweep/records/20261010-042124-89cd241.md`). **Corner set**: this row's Target names none. The 6 `sg13cmos5l_stdcell` corners declared on 2026-09-21 include 3 (1.35 / 1.50 / 1.65 V) that cannot be analysed, because the program-memory macro ships no liberty above 1.32 V. [`decision-records/0007`](decision-records/0007-row4-corner-set-under-the-macro.md) (**Proposed**) proposes the 3 macro-characterized corners as the set and records the fast corner's −40 °C / −55 °C liberty pairing as a known approximation whose effect on hold is not established. The row stays unmet because no corner set is bound for it, DR 0007's open item 1 (which class the fast-corner hold path is in) is unresolved, and the klt flow has no result *Dated note 2026-10-12 (issue #271, market-key finding 3; the Target, Stretch and Source columns are unchanged):* the Source cell names no document for 50 MHz. Read it as this repo's own choice, informed by the README draft above. The Tiny Tapeout clock page the market key points to gives about 66 MHz, for the sky130 pad; that is indicative only, not CMOS5L evidence, and was not re-fetched for this note. No CMOS5L shuttle clock specification is claimed here. — **2026-11-04 (issue #377, follow-ups from the #370 key reviews; State value unchanged: unmet).** The klt-flow statements above that say the klt leg has no result are superseded by the klt record `verification/records/sta-corner-sweep/records/20261101-032923-c606644.md` (twin `20261101-032922-c606644.md`; those two older sentences are kept, not edited). **klt flow** (OpenSTA, `klt sta` verilog mode, `geometry_source: netlist_estimate`: unplaced, ideal clock, no placement, CTS or hold repair): setup at 20 ns closes at the 3 macro-characterized corners (worst +2.867 ns at `slow_1p08V_125C`); hold does not close (worst -0.2266 ns at `slow_1p08V_125C`, 23 violating endpoints per corner). Two corrections to figures quoted elsewhere: (a) the live **LibreLane flow** fast-corner hold slack is **+0.0830 ns** (record `verification/records/librelane-corner-timing/records/20261011-144900-e5a0bae.md`); the klt record's "Flow comparison" quotes the superseded +0.1156 ns (`20261002-095445-21a2a63`), and that record is not edited (append-only), its correction belongs to the re-mint tracked in #371. (b) The klt worst hold binds at `slow_1p08V_125C`, not at the fast corner; this is input to the corner-pairing question in DR 0007 open item 1. The two flows disagree on hold and that is recorded as a finding, not merged or resolved. No Target, Stretch or State value changes. |
| 5 | I/O pin budget | 8 dedicated inputs (`ui_in[7:0]`), 8 dedicated outputs (`uo_out[7:0]`), 8 bidirectional (`uio_in/out/oe[7:0]`), plus `clk`/`rst_n`/`ena` | — | [Tiny Tapeout CMOS5L template](https://github.com/TinyTapeout/ttihp-verilog-template/tree/cmos5l), `tt_um_*` wrapper interface (fixed by the template, not negotiable) | cocotb functional suite instantiates the `tt_um_*` top exactly as the template defines it | Ratified [DR-4] — met at the stub level (`src/tt_um_2amlogic_protocol_emulator.v` drives the full fixed budget; protocol pin-role assignment is deliberately a later decision record) |
| 6 | Program storage | On-chip program memory, 256 × 16-bit words (512 bytes), addressed by an 8-bit PC; loaded serially over a dedicated input pin during a reset-gated load phase; *proposed 2026-10-09 (DR 0013):* or by an on-chip boot ROM written in this ISA (UART or SPI-flash load), with every load integrity-checked (CRC-16) before it runs | Program memory backed by a Tiny Tapeout SRAM macro instead of flip-flops, if area allows | `spec/decision-records/0001-isa.md` §"Program memory sizing and loading" (sizing and load-protocol are this repo's own design call — no external spec governs it) | cocotb load-phase test (loads a known program, confirms readback via a program-dump instruction path) — not yet written, tracked in gap tracker | Target [DR-4] — unmet. *Evidence wording updated 2026-10-09 (issue #142); the Target column and the unmet reading are unchanged.* `rtl/protocol_program_memory.v` implements the 256 × 16 store on the PDK SRAM macro (the stretch, under DR 0005, Proposed) and is wired into the submitted top. The load-phase test passes 6/6: serial MSB-first load, a full 256-word program read back at every address, saturation at 256 words, and a full load of exactly 4,097 clock edges (`verification/records/program-load-phase/records/20260930-195410-ead870a.md`). Every firmware record cited in rows 1 and 10–12 loads its program over these pins. The row stays unmet: the test reads back through the core's fetch port, not the program-dump path that Checked by names (DR 0012's `PM_*` read access, not built); DR 0013's CRC check and boot ROM are not built; load time is in cycles and no clock is claimed (row 4); and DR 0005 is Proposed. *As written 2026-09-21, superseded by the wording above:* (no program-memory or load-phase RTL, and the load-phase test is unwritten; the sizing/load decision itself is bound via DR 0001) |
| 7 | Area | ≤ 2×2 Tiny Tapeout tiles (draft) | Competition maximum: 6×4 tiles today; 8×4 is possible, not confirmed | [Competition post](https://blog.janestreet.com/protocol-emulator-asic-competition/), as served 2026-10-10: "The current maximum area is 6x4 tiles per design. We are working on the possibility of scaling up to 8x4 tiles (~30% more area)."; README draft (2×2 internal target, chosen because judging rewards verification novelty, not size) | Post-synthesis area report from the flow-of-record (§3, verification-plan.md). **Open gap**: exact tile pitch for the CMOS5L TT template is not yet confirmed in this repo — see gap tracker | Target [DR-4] — unmet; not carried as met (no die-area or floorplan number exists on either flow — cell counts are not area — the 0004 register bars reading this row as met; the tile-pitch half is resolved, the area half is open) *Dated note 2026-10-09 (issue #129; the Target column is unchanged):* [`decision-records/0014`](decision-records/0014-area-beyond-2x2.md) (**Proposed**, unratified) weighs what area beyond 2×2 would buy against the organizers' stated criteria and recommends keeping 2×2 for now, with 3×2 as the next step if a multi-engine design is admitted; it commits nothing past 6×4 before the 8×4 template lands. Nothing here relaxes the row. *Dated note 2026-10-12 (issue #271, EE-key review N3 and N2, market-key finding 2; the Target, Stretch and Source columns are unchanged):* (draft) in the Target cell is the wording of the README draft the row came from. The row was ratified as a binding target on 2026-10-11 (DR 0004's register, DR 0009), so read "≤ 2×2 Tiny Tapeout tiles" as bound; the word is kept as written and is not a status. Separately, "no die-area or floorplan number exists on either flow" above understates the evidence, which is the safe direction: flow-attributed die-area numbers exist (klt flow: `verification/records/die-area-baseline/records/20260922-012402-420c370.md`, program memory alone as flip-flops, a non-fit; the tile sizes the flow of record uses: `verification/records/program-memory-macro-feasibility/records/20260925-000359-63b10d7.md`; `spec/gap-to-submission.md` row 7 has the sequence). The macro-backed top has no klt die-area result (`2AMLogic/klayout-tools#2635`) and no number is cited here for it. The row stays unmet. The organizer/tile-size question stays in issue #273. *Dated note 2026-11-19 (issue #464; DR [`0026`](decision-records/0026-adopt-8x4-allocation.md), ratified by the two-key act on its carrying PR): the Target cell's binding is superseded.* The published competition rules ("Update November 9th") direct, under Process, "Set the tile size in `info.yaml` to 8x4" and confirm, under Area, "The maximum area is 8x4 tiles per design. This is confirmed for the March 2027 shuttle, and Tiny Tapeout says the tile sizes are final", settling #273. Read row 7's Target as the **8×4 allocation** (die 1724.16 × 710.64 µm, 1,225,257.0624 µm², `flow/tt-cmos5l-reference.json`'s dated vendored `tile_sizes.yaml`): `info.yaml` carries `tiles: "8x4"` from the same PR. The words "≤ 2×2 Tiny Tapeout tiles (draft)" above stay as written — they are the text DR 0004 registered and PR #242's act bound, superseded by this note, not rewritten; the Stretch cell's "Competition maximum: 6×4 tiles today; 8×4 is possible, not confirmed" is superseded the same way. *Allocation vs. committed evidence records*: every committed LibreLane placed record cited in this repo remains a 2×2-die figure (die 419.52 × 313.74 µm, 131,620.2048 µm²; newest committed core utilization 58.55 %, `verification/records/librelane-corner-timing/records/20261011-144900-e5a0bae.md`) until the follow-up 8×4 evidence refresh (#465) and DR 0005 ratification land, while the carrying PR's `gds` / `precheck` / `gl_test` CI jobs verify the 8×4 floorplan build directly; the row stays unmet. DR 0014's recommendation to keep 2×2 is overtaken by the rules change its own condition waited on ("nothing past 6×4 before the 8×4 template lands"); what the extra area buys stays DR 0014's separate question. |
| 8 | Verification | cocotb functional suite + gate-level regression on the flow-of-record; ≥1 formal property on the timing guarantees; constrained-random protocol traffic checked against an independent reference model per protocol | Silicon bring-up on the dev board after tape-out | Competition post: "We’re particularly interested in projects with unique functionality, as well as those that demonstrate novel approaches to design and verification methodologies!" and "We are excited to see the languages and verification techniques you use, including formal methods, random constrained tests, AI-assisted verification, and more." *Quotes made verbatim 2026-10-10 (issue #85).* | `spec/verification-plan.md` in full | Target [DR-4] — partially realized (cocotb harnesses and the gate-level regression exist and pass on the stub; the formal-property and constrained-random/reference-model artifacts do not exist yet) *Dated note 2026-10-09 (issue #93; the Target column is unchanged):* the constrained-random leg now reaches the core — a seeded regression (seed 20261009, 20 programs per protocol) generates UART-TX, SPI (modes 0-3) and I2C-write (Standard + Fast) firmware from templates, assembles it with the DR 0003 assembler, runs it on the real RTL over the load-phase pins, and grades the pin waveforms with the independent reference models (60/60 pass; 4/4 mutated-template negative controls failed by the model; cover bins stated, unhit bins listed; record newest record `verification/records/random-regression/records/20261010-041004-fb86d71.md`, which supersedes the one first minted with this note). **Not covered, deferred:** UART RX and I2C read (no firmware exists), SPI multi-byte bursts under one CS, I2C clock stretching/repeated START. The formal-property leg and the gate-level regression are untouched by this note, so the row stays partially realized. *Dated note 2026-10-09 (issue #104; the Target column is unchanged):* the same seeded regression now also generates I2C write / repeated-START / controller-read programs (the polling firmware of `firmware/tools/gen_i2c_sr.py`, both speed grades, seeded address/pointer/read-payload classes) against a reactive peripheral that stretches SCL after 1-3 of three fixed sites for seeded short/medium/long durations; the independent I2C model grades every transfer, the received byte is checked at `uo_out`, non-stretched SCL phases are compared against an unstretched run, and the non-polling program under a selected schedule plus a truncated capture are failed as controls (record `verification/records/random-regression/records/` newest entry, which supersedes the 2026-10-09 #93 record because the bench inputs it hashed changed). This was first run on a bench-composed bus, not silicon open-drain pad behaviour, and takes no pin-plan decision (#94). UART RX and SPI multi-byte bursts under one CS stay deferred. *Evidence wording updated 2026-10-10 (issue #164); the Target column and the partially-realized reading are unchanged.* The I2C families of the regression now run on a logical, zero-delay pad model that resolves SCL and SDA from the design's own `uio_oe` / `uio_out`, with the runtime pin mode of DR 0012 (Proposed, unratified) (`verification/records/uio-pad-model/records/20261010-040848-fb86d71.md`; newest regression `verification/records/random-regression/records/20261010-041004-fb86d71.md`: 80/80 generated programs PASS, 14/14 negative controls FAIL as required, including the programs that leave `UIO_OD` at reset). The model is not electrical evidence (no rise time, pad delay or drive strength), the ACK-window formal property is not written, and rates are core-cycle counts at row 4's unconfirmed clock, so the row stays partially realized. |
| 9 | Submission | Open source, licensed Apache-2.0 (this repo's choice), via the Tiny Tapeout CMOS5L template, due **2027-01-18** | — | Competition post: "Your submission should be open source so others can use and build on it"; "Start with the CMOS5L Verilog template"; "Submit your design by January 18th, 2027". The post names no licence: Apache-2.0 is this repo's own choice, set in [`LICENSE`](../LICENSE). *Source restated 2026-10-10 (issue #85).* | `spec/gap-to-submission.md` tracks readiness against this date | Target [DR-4] — on track, deadline pending (license, template wiring, and the sign-off flow are green on the stub; the actual submission is due 2027-01-18) |
| 10 | UART bit-timing accuracy | Each bit sampled/driven within its nominal period at all supported bauds; cumulative per-frame drift **≤ 2 % of the nominal bit period**, that is, the timing error accumulated by the frame's last edge, as the row's reference model measures it (UART tolerates larger per-bit error than per-frame, since the receiver resynchronizes on each start bit). *Bound restated 2026-10-10 (issue #85) from "under ~2%" to a number; the value is unchanged.* | — | No standards body owns UART bit-rate tolerance, so the bound is derived, then given margin. *Basis restated 2026-10-10 (issue #85).* Maxim Integrated tutorial 2141, "Determining Clock Accuracy Requirements for UART Communications" ([archived copy](https://web.archive.org/web/20211207151039/https://www.maximintegrated.com/en/design/technical-documents/tutorials/2/2141.html)), derives the whole-link clock-mismatch budget for an 8N1 frame and a receiver clocked at 16× the bit rate: the stop bit is sampled 9.5 bit periods (152 receive clocks) after the start edge, one receive clock is lost to start-edge synchronization, and a link that can be sampled only in the middle 50 % of a bit leaves ±3 clocks, so the budget is ±3/152 (≈ ±1.97 %, which the tutorial rounds to 2 %) of rate mismatch, shared between transmitter and receiver (±5/152 ≈ ±3.3 % for a link sampled in the middle 75 %). That budget allows 3/16 of a bit (18.75 %) of accumulated error at the stop-bit sample. This row allows 2 % of a bit accumulated by the frame's last edge, which is at most 10 bit periods after the start edge, so about 0.2 % of rate error. The transmitter therefore uses about a tenth of the tighter link budget and leaves the rest to the receiver at the other end. The 2 % figure is this repo's design margin; the tutorial shows it sits inside a published budget and is not the origin of the number. | Reference-model comparison in the UART constrained-random suite (§4, verification-plan.md) measures actual vs. nominal bit timing from the cocotb waveform | Target [DR-4] — unmet. *Evidence wording updated 2026-10-09 (issue #142); the Target column and the unmet reading are unchanged.* The independent UART model measures 0.000 % frame drift on TX at 50 cycles/bit (`verification/records/firmware-uart/records/20261009-141536-dc05940.md`) and at 5,208 cycles/bit, the 9,600-baud-class end (`verification/records/firmware-uart-rx/records/20261010-040736-c48e4f2.md`). In the constrained-random suite, 20 generated TX programs at 50 / 100 / 217 / 250 cycles/bit pass `check_frame` inside the 2 % bound, every edge on a whole multiple of the bit period (`verification/records/random-regression/records/20261009-141800-dc05940.md`). The RX programs (50 / 434 / 5,208 cycles/bit) receive model frames with ±2 % per-bit rate error (`verification/records/firmware-uart-rx/records/20261010-040736-c48e4f2.md`). That is a receiver-tolerance result, not this row's transmitter drift bound. The row stays unmet: TX at the 434-cycle (115,200-class) rate is not measured, and every rate is a core-cycle count; the clock is row 4's unconfirmed target, so no baud, SCLK or kHz figure is measured. *As written 2026-09-21, superseded by the wording above:* (no evidence yet: the ~2% per-frame drift bound is adopted as a target; the UART suite that would measure it does not exist — ratified as a *target*, not carried as met) *Dated note 2026-10-12 (issue #281); the Target column and the unmet reading are unchanged, and the sentence above that TX at the 434-cycle rate "is not measured" is superseded by this note, not rewritten:* the committed firmware-only transmitter `firmware/asm/uart_tx_115200.asm` (434 core cycles/bit, one outer `WAIT` pass plus a remainder) is recovered by the independent UART model at 0.000 % frame drift with every TX edge gap a whole multiple of 434 cycles and the 1.025x re-timing control failing as required (`verification/records/firmware-uart-rx/records/20261012-054843-243b6a4.md`, klt/Icarus RTL flow only; the same bench also runs unmodified on the LibreLane gate-level netlist, see `verification/records/firmware-gate-level/`). Still core cycles, not a baud, SCLK or kHz figure (row 4's clock is unconfirmed), and the constrained-random suite's TX periods (50 / 100 / 217 / 250) do not yet include 434. *Dated note 2026-11-21 (issue #531); the unmet reading is unchanged, and the sentence above that no baud is measured is superseded by this note, not rewritten:* the SDF-annotated post-route regression now measures UART TX in time units at the row-4 20 ns SDC clock — `verification/records/post-layout-sdf-regression/records/20261121-075641-f83859c.md`: the committed TX images at 50 / 434 / 5,208 cycles/bit (nominal 1,000,000 / 115,207.4 / 9,600.6 baud) measured at all three LibreLane corners with every `uo_out[0]` transition timestamped in ps and decoded by the independent model; mean bit periods within +-1.25 ps of nominal and worst per-frame last-edge drift 0.0010 % of the bit period (bound 2 %), the 1.025x control failing as required. The row stays unmet: three TX images only, no receive-side time-unit timing, the 20 ns clock is the SDC nominal (row 4), and no pads are modelled. **2026-11-27 (issue #531).** The [current routed record](../verification/records/post-layout-sdf-regression/records/20261127-111136-4853b33.md) records the exclusive capture end for each image and corner. Both stop intervals completed in every capture. Replaying the second frame with the capture ending 1 ps before completion retained only the first byte. Ending at completion retained both bytes. The routed bench reproduced the 0.0010 % maximum last-edge drift over 18 directed TX frames. The saved-report replays retained the 2.4010 % drift excursion when the next start arrived at or just before the frame boundary, and when the pin became unknown at the frame end. Replays at exactly ±2 % passed at all three corners. After a bad first stop bit, the report retained the second byte’s 2.4010 % excursion. Shifting the capture by 20 ms preserved both decoded bytes and their drift. A half-bit stop-edge excursion measured 50 % of one bit. Row 10 remains unmet. **Cell-model precision (2026-11-26).** The frozen 1ns/10ps models yield signed last-edge residuals of +10/−10/0 ps at typical/slow/fast. The ±1.25 ps mean-period deviation divides those quantized residuals over eight or nine bits. The typical-column SDF path sums and the reviewer’s 1 ps simulation give +3/−13/−2 ps, with a worst 0.0013 % of one bit at 1 Mbaud. [Path-delay calculation](../verification/records/uart-tx-delay-precision/records/20261126-111534-115117d.md). *Dated note 2026-12-01 (issue #655; the Target, Stretch and Source columns and the unmet reading are unchanged).* The receive side and the remaining transmit rates are measured in time units on the SDF-annotated post-route netlist at all three LibreLane corners ([record 20261201-050807-cfc983b](../verification/records/post-layout-sdf-regression/records/20261201-050807-cfc983b.md), re-measured on the merged tree of #655 and #675 with every figure unchanged and superseding the 2026-12-01 SPI record as well as the 2026-11-27 record, same frozen netlist, SDC and SDFs, 20 ns SDC clock). For every committed receiver (50 / 434 / 5,208 cycles per bit, nominal 1,000,000 / 115,207.4 / 9,600.6 baud) each frame's nine sample instants -- recovered in ps at the clk edges that took them, one period before each `uio_out[1]` sample mark at the pin -- fell inside the sender's bit, with cumulative per-frame drift of **0 ps** from the first sample to the stop-bit sample at every rate and corner (bound 2 %); the stop bit read high and the received byte matched the sender in every frame. The first sample's constant offset from the bit centre, the start-detect poll's granularity rather than drift, was −2.0757 % at 50 cycles/bit, −0.2391 % at 434 and −0.02 % at 5,208, identical at the three corners; the mark's own pin delay was 830 / 1270 / 580 ps (typ/slow/fast). The control, a 1.025x re-timed sender, was still received while its drift read 19.5122 %. The constrained-random suite's transmit rates (100 / 217 / 250 cycles per bit) were measured the same way from its own template: +10/−10/0 ps residuals, worst 0.0005 % of one bit. **Pad and package timing are unavailable** -- no `sg13cmos5l_io` pad cell, TT mux or package is in the netlist; a pad-instantiated netlist with its SDF, or an IOPadIn / IOPadOut Liberty estimate, and a silicon measurement for the package are what is missing. The row remains unmet for pad and package timing and the unconfirmed row-4 clock. |
| 11 | SPI clock ceiling and modes | Controller mode, SCLK ≤ f_clk/4, all four clock-polarity/phase combinations (modes 0–3) | — | SPI has no formal owning standards body; the de facto reference is the Motorola/Freescale/NXP "SPI Block Guide" (V03.06) mode/timing conventions | SPI constrained-random suite (§4, verification-plan.md) sweeps all 4 modes against a reference SPI controller/peripheral model | Target [DR-4] — unmet. *Evidence wording updated 2026-10-09 (issue #142); the Target column and the unmet reading are unchanged.* Four directed controller programs, one per mode, run at exactly 4 core cycles per SCLK period (f_clk/4) and are graded conformant by the independent SPI model, MOSI and MISO decoded byte-exact (`verification/records/firmware-spi/records/20261009-141610-dc05940.md`). The constrained-random suite sweeps modes 0–3 round-robin over 20 generated programs at SCLK periods of 4 / 6 / 8 / 12 cycles, all model-graded PASS (`verification/records/random-regression/records/20261009-141800-dc05940.md`). The directed benches also pass on the LibreLane gate-level netlist, zero-delay (`verification/records/firmware-gate-level/records/20261009-142200-dc05940.md`). This change does not carry the row as met: the ceiling is shown as a cycle ratio only, the wall-clock ceiling at the pins also depends on pad edge rates that are not characterized (rows 10–12 dated note), and multi-byte bursts under one CS are untested. *Dated note 2026-10-11 (EE-key review on pull request #242; the Target column and the unmet reading are unchanged):* which reading of the ceiling binds is fixed as that review certifies it: `SCLK ≤ f_clk/4` applies to controller transfers that take the per-bit MISO sample without keeping it (`LDI`, `OUT`, `IN`, `OUT`, 4 cycles/bit), and a transfer that assembles and keeps the received byte runs at f_clk/8 or slower (8 cycles/bit with MISO on `uio[0]`, 10 on DR 0010's pin plan, where MISO is `uio[2]`; live record `verification/records/firmware-spi/records/20261011-041250-7af571b.md`: ceiling burst 4 cycles, functional burst 10, all four modes). This closes the question DR 0001's 2026-10-10 note reports; it neither relaxes nor rewords the Target. *As written 2026-09-21, superseded by the wording above:* (no evidence yet: modes 0–3 and the SCLK ceiling are bound as targets; the SPI suite that would check them does not exist — ratified as a *target*, not carried as met) *Dated note 2026-10-12 (issue #271, market-key finding 1 and EE-key review N1; the Target column and the unmet reading are unchanged):* the row's two SPI numbers, stated together. **SCLK ≤ f_clk/4** is the bound ceiling and applies to transfers that take the MISO sample without keeping it. A transfer that keeps the received byte runs at **f_clk/10** on DR 0010's pin plan, where MISO is `uio[2]` (10 cycles per bit; it would be f_clk/8 with MISO on `uio[0]`). At row 4's unconfirmed 50 MHz that is 5 MHz SCLK. The market key's reading is that the f_clk/10 full-duplex figure is the one a datasheet for this block must lead with; this note neither adds nor relaxes a bound. Citation correction: the live record for the 2026-10-11 note above is `verification/records/firmware-spi/records/20261011-104234-d81097f.md` (it supersedes `20261011-041250-7af571b`, cited above and kept as written). *Dated note 2026-12-03 (issue #678).* For the straight-line, three-byte mode-0 transfer at f_clk/4 that samples MISO without retaining the byte, the burst measurement supersedes the 2026-10-09 statement that multi-byte bursts under one CS are untested. The October 12 burst record, `verification/records/firmware-spi/records/20261012-110645-f047626.md` (PASS 2/2), first measured three bytes under one CS at 4 core cycles per bit, with a 2-cycle SCLK gap at each byte boundary. The October 14 record, `verification/records/firmware-spi/records/20261014-115659-25a41c3.md` (PASS 2/2), reran the same request after the mutant script changed. In both runs the program changed MOSI in the same `OUT` that raised SCLK. Changing bits had zero setup even though the model decoded them. PR #676 closed #674 by moving MOSI changes to the trailing edge, as recorded in `verification/records/firmware-spi/records/20261130-213648-a665855.md`. The current burst record, `verification/records/firmware-spi/records/20261203-111111-9b5dbdc.md` (PASS 4/4), measures at least 2 core cycles of MOSI setup and hold at each of the 24 sampling edges. The straight-line program `firmware/asm/spi_mode0_burst3.asm` clocks three bytes under one CS at 4 core cycles per bit. The independent model decodes MOSI and MISO at the RTL pins across both byte boundaries. The measured inter-byte SCLK gaps are [2, 2] core cycles, one half-period each, with no added idle cycle. This mode-0 run samples MISO without retaining the received byte. Multi-byte transfers in modes 1–3 and slower loop-based multi-byte transfers remain untested by this run. The fixes for #675 and #679 closed the corresponding zero-setup defects in the four single-byte programs (`firmware/asm/spi_mode{0..3}.asm`) and the constrained-random SPI template. Both now change MOSI on the data edge (trailing for CPHA=0, leading for CPHA=1) and hold it through the sampling edge. In all four modes, the directed bench requires at least 2 core cycles of setup and hold at every sampling edge of the 4-cycle ceiling transfer and 5 of each in the 10-cycle receive-retaining transfer (directed record `verification/records/firmware-spi/records/20261201-062411-49076b8.md`). The random bench requires both margins to reach half the programmed SCLK period at every sampling edge, with one byte per CS window. In `verification/records/random-regression/records/20261201-062448-49076b8.md` (PASS 10/10), the seeded SPI cases met both margins and the timing check rejected the zero-setup negative control (`render_spi_zero_setup`) in all four modes at half-periods of 2 and 6 core cycles. Row 11 remains `unmet`. These are zero-delay RTL measurements. A wall-clock rate at the pins still depends on the confirmed core clock and characterized pad timing. |
| 12 | I2C timing | Standard-mode (100 kHz) and Fast-mode (400 kHz), controller role, meeting `t_LOW`, `t_HIGH`, `t_HD;STA`, `t_SU;STA`, `t_SU;STO` minimums | Fast-mode Plus (1 MHz) | NXP UM10204 "I²C-bus specification and user manual," Rev. 7.0 (1 October 2021), Table 11 ("Characteristics of the SDA and SCL bus lines for Standard, Fast, and Fast-mode Plus I²C-bus devices"). *Revision updated 2026-10-10 (issue #85): Rev. 6 numbered this table 10; the five minimums named in Target have the same values in Rev. 7.0 Table 11 as in the reference model.* | Formal property on ACK-window timing plus I2C constrained-random suite (§2 and §4, verification-plan.md) against an independent I2C reference model | Target [DR-4] — unmet. *Evidence wording updated 2026-10-09 (issue #142); the Target column and the unmet reading are unchanged.* *Evidence wording updated 2026-10-10 (issue #164); the Target column and the unmet reading are unchanged.* *Evidence wording updated 2026-10-11 (issue #125); the Target column and the unmet reading are unchanged.* Controller write at both grades meets every Table 11 minimum (Table 10 in Rev. 6) the model checks, in core cycles: Fast t_LOW / t_HIGH 65 / 60 (a 125-cycle SCL period), Standard 258 / 242 (a 500-cycle SCL period, inside Table 11's 100 kHz f_SCL maximum — issue #125's `enforce_500` ruling; an earlier pacing of 235 / 200 met every phase minimum but made a 435-cycle, ≈114.9 kHz clock, over the ceiling, and its records are superseded), with the model now also bounding each data/ACK clock's full period against f_SCL (`verification/records/firmware-i2c/records/20261011-041231-7af571b.md`). Repeated START (t_SU;STA exercised), a one-byte read and SCL clock stretching pass the same model (`verification/records/firmware-i2c/records/20261010-040816-fb86d71.md`). Both run on a logical, zero-delay pad model driven through the design's real `uio_oe` (`verification/records/uio-pad-model/records/20261010-040848-fb86d71.md`). The constrained-random suite runs 20 I2C-write and 20 write/repeated-START/read programs with seeded clock stretching, all model-graded PASS (`verification/records/random-regression/records/20261010-041004-fb86d71.md`). The directed benches also pass on the LibreLane gate-level netlist, zero-delay, on the pad model (`verification/records/firmware-gate-level/records/20261010-044333-89cd241.md`). The row stays unmet: the pad model is logical, not electrical, and the runtime pin mode that drives the lines is DR 0012 (Proposed, unratified), so no open-drain drive has reached a silicon pin (DR 0008, Proposed); the ACK-window formal property named in Checked by exists only for the two committed controller-write images and only to a stated depth (see the 2026-10-11 note); pad rise times, pad delay and drive strength are not characterized; and every rate is a core-cycle count; the clock is row 4's unconfirmed target, so no baud, SCLK or kHz figure is measured. *Evidence note 2026-10-11 (issue #259, part of #243; the Target column and the unmet reading are unchanged).* Since #258 both committed controller-write images sample each ACK inside the ninth SCL high. `verification/formal/i2c_ack_window.sv` now checks that on the actual `rtl/protocol_core.v` running each committed image, with the windows derived from independent SCL/SDA counters: SDA released through the ACK slots, exactly one `IN` strictly after the ninth rise and before the ninth fall, address NACK -> STOP with no data byte, data ACK or NACK -> no further clock and STOP within the image's own bound, against a peripheral that may answer anywhere in the ACK low phase (set-up 5 / 13 core cycles before the ninth rise, stable through the high). No assertion fails in 3650 (Fast) / 11216 (Standard) clock frames on either address outcome (ABC bmc3; the image ends in `HALT`); all 12 covers are reached; 13 firmware mutants per grade, among them the original pre-#258 scheduling, are rejected on the expected assertion and replayed in Icarus (`verification/records/i2c-ack-window/records/20261011-220500-39aee71.md`; Yosys + ABC + Icarus, RTL only, no synthesis or timing flow). This is a bounded check, not an unbounded proof (PDR did not converge), zero-delay and logical, with no load phase, mid-run reset or clock stretching, and it covers the controller-write images only -- not the read, repeated-START or generated variants. It does not close the row: the electrical and pad-delay gaps above, DR 0012 unratified, and the gate-level run of the new images remain. *Evidence note 2026-10-11 (issue #276, follow-up to #272; the Target column and the unmet reading are unchanged).* The generated repeated-START / read programs `firmware/asm/i2c_fast_sr.asm` and `i2c_fast_sr_poll.asm` (generator `firmware/tools/gen_i2c_sr.py`) moved from Fast t_LOW / t_HIGH 65 / 60 to **70 / 55** core cycles, the same 125-cycle SCL period, so t_LOW has margin over UM10204's 1.3 us floor (70 cycles = 1.40 us at row 4's unconfirmed 50 MHz; 65 cycles had none). Standard-mode images are byte-identical; t_HD;STA (65), t_SU;STA (30) and t_SU;STO (60) are unchanged and polled rise phases still run 2 cycles over. Firmware change only: no ISA or RTL change, and no requirement is relaxed (70 is stricter than the floor). Any statement above that the `i2c_fast_sr*` programs run Fast 65 / 60 is superseded by this note; the controller-write `i2c_fast.asm` figure is #272's. Evidence: the superseding `verification/records/firmware-i2c/` records minted for this change. Gate-level and post-layout SDF records that hash these images are stale and are routed to the operator re-run (#275 / #262), not edited. *As written 2026-09-21, superseded by the wording above:* (no evidence yet: the UM10204 minimums are bound as targets; the formal property and I2C suite do not exist — ratified as a *target*, not carried as met) *Dated note 2026-10-12 (issue #271, EE-key review N1; the Target column and the unmet reading are unchanged):* citation correction. `verification/records/firmware-i2c/records/20261011-041231-7af571b.md`, cited above, is superseded; the live record for that claim is `verification/records/firmware-i2c/records/20261011-165717-56ebaf9.md` (via `20261011-104212-d81097f`). The superseded citation is kept as written. Item 9 of issue #271 (the row binds five of UM10204 Table 11's controller minimums, not the table) changes what is bound and is deferred; see the 2026-10-12 note below. *Controller-write evidence (issue #272; Target column and unmet disposition unchanged).* The committed `i2c_fast.asm` now spends 70 cycles low and 55 high on each data and ACK clock. At row 4’s nominal 50 MHz, that gives 1.40 µs low and 1.10 µs high, with five cycles (+100 ns, +7.7 %) of margin above the Fast-mode 1.30 µs low minimum while retaining 500 ns above the 0.60 µs high minimum. The period stays at 125 cycles. The ACK sample is 30 cycles after the rise and 25 before the fall (evidenced by the superseding `verification/records/firmware-i2c/` records minted for the 70/55 image). The bounded ACK-window rerun (`verification/formal/run-i2c-ack-window.sh`) on this write image passes both address outcomes through 3,660 Fast frames and 11,216 Standard frames with 12/12 covers per grade and 38/38 mutant/leg runs rejected and replayed (Fast STOP bound 130 = 70 + 60; superseding `verification/records/i2c-ack-window/` record minted for the 70/55 image). Gate-level and SDF evidence on the updated image is pending #275. *Evidence note 2027-01-01 (issue #1132; the Target column and the unmet reading are unchanged).* The committed `i2c_fast.asm` now spends **80 cycles low and 55 high** on each data and ACK clock, a 135-cycle period. At row 4’s nominal 50 MHz that is 1.60 µs low, 1.10 µs high and about 370 kHz, inside the 400 kHz maximum. This supersedes the 70 / 55 split and 125-cycle period given above for that image. The fixed repeated-START image `i2c_fast_sr` keeps 70 / 55 cycles. The polling image `i2c_fast_sr_poll` spends 70 / 57 cycles before stretching (127 cycles, about 393.7 kHz). The ACK sample is still 30 cycles after the rise and 25 before the fall. With RC rises up to `t_r = 300 ns` (`0.3–0.7 VDD`, `1.42 × t_r` from release to `0.7 VDD`) and drive-to-`0.3 VDD` fall delays up to `300 ns` (an RC `0.7–0.3 VDD` `t_f` of about `211 ns`) on the finite-slew RTL pad model, the low stays at or above 1,300 ns and the high at or above 673 ns (`verification/records/firmware-i2c/records/20270101-161532-31c84da.md`). The committed transistor-level pad audit (`docs/data/spice_pad_audit.json`, `ngspice-47` PSP103 across all 3 PVT corners) measures less than `16.6 ns` `t_f` (`0.7–0.3 VDD`) and `29.4 ns` from drive to `0.3 VDD` over the 27 compliant loads (`t_r <= 300 ns`), passing 9/9 compliant RC loads for this 80 / 55 write split (minima 1,605 ns low, 747 ns high) and 9/9 on SCL low and high phases only (`V_OL` and edge times; `i2c_fast_sr` misses `t_SU;STA` on slow rises, #821) for the 70 / 55 repeated-START split (versus 8/9 for the rejected 80 / 45 split, which drops to 546 ns high at 1.5 kΩ / 200 pF). The bounded ACK-window rerun passes both address outcomes through 3,860 frames (`verification/records/i2c-ack-window/records/20270101-083800-e0a2d99.md`). Silicon measurement remains open. |
| 13 | Reprogrammability beyond the designed protocol set | At least one protocol that is **not** in rows 1–2 and was not considered when the ISA was designed, implemented as firmware only (no RTL change) and passing against an independent reference model with timing checked, the same evidence bar `CLAUDE.md` sets for rows 1 and 10–12. Candidates: 1-Wire, WS2812, DMX512, Manchester/IR. The choice is recorded *after* the ISA is frozen for submission, so it cannot shape the ISA | A protocol in a **role or pin direction** the core protocols never use (for example a target-role SPI or I2C, or 1-Wire's single bidirectional open-drain line), which exercises DR 0012's runtime pin direction | Organizers' 2026-10-09 entrant update, quoted verbatim in issue #129: "Flexibility is the main thing: can the chip be reprogrammed to support protocols it wasn't designed for?" | A firmware bench per protocol with an independent reference model (`spec/verification-plan.md` §7) | Proposed 2026-10-09 — **not in DR 0004's register** (added after it); unmet, no firmware yet *Dated note 2026-10-10 (issue #141 part 2; the Target column, the Proposed status and the unmet reading are unchanged):* the protocol is **WS2812**, chosen by DR 0018 after DR 0017's freeze (merge `1696045b`), with no pinned file changed. `firmware/asm/ws2812.asm` passes an independent WS2812B model with every pulse inside its datasheet window, at RTL (`verification/records/firmware-ws2812/records/20261010-233344-21acbc8.md`) and on the gate-level netlist, zero-delay (`verification/records/firmware-ws2812-gate-level/records/20261010-233534-21acbc8.md`). The ns figures are cycles at row 4's unconfirmed clock. The stretch column is open (issue #235). *Dated note 2026-10-11 (issue #235; the Target column, the Proposed status and the unmet reading are unchanged):* the stretch protocol is the **PS/2 device**, chosen by a dated note in DR 0018 after the freeze with no pinned file changed. `firmware/asm/ps2_device.asm` passes an independent host model (and the pad model's contention check) with every graded edge inside Chapweske's limits, at RTL (`verification/records/firmware-ps2/records/20261011-054024-1623ac4.md`) and on the gate-level netlist, zero-delay (`verification/records/firmware-ps2-gate-level/records/20261011-061202-f90bef2.md`); the source is a secondary description and the pad model has zero delay. The cited records are re-runs: the gate-level record supersedes `20261011-052507-b83b06d` and the RTL record supersedes `20261011-050536-b83b06d` (both kept) because PR #247's review corrected the model's ACK-release rule (`f90bef21`: a release edge later than 50 µs after the 11th clock, with no snapshot in between, is now flagged `ack-release`); both legs were re-run with the corrected model and the results and figures are unchanged. Status is tracked in `spec/gap-to-submission.md` row 13 *Dated note 2026-12-12 (issue #299, DR [`0028`](decision-records/0028-second-two-key-ratification-act.md)):* **Ratified as a binding target [DR-28]** alongside DRs 0012, 0017 and 0018; the earlier "Proposed 2026-10-09" phrase at the start of this cell is preserved verbatim and superseded by `[DR-28]`. Primary (`ws2812.asm`), stretch (`ps2_device.asm`), and post-freeze (`swd_probe.asm`, `nec_ir_rx.asm`) protocols all pass 3-corner 4-state post-route SDF GLS on the 4-engine `8x4` submission netlist, while transistor-level `ngspice-47` PSP103 pad audits directly grade `ws2812b_800kbps` and bound the `30 mA` open-drain/push-pull/`IOPadIn` pad envelopes (`docs/silicon-assurance-audit.md`); live met/unmet tracking remains in `spec/gap-to-submission.md` row 13. |
| 14 | Reset, power-up and reselect behaviour | From `rst_n` alone, with every flop starting at an arbitrary value: (a) every state element reaches its documented reset value; (b) no `uio` pin is driven and `uo_out` holds its documented reset value until a program writes them, *amended 2026-10-10 (operator ruling on issue #166, option 1):* except during a serial load (`MODE` high at `rst_n` release, until the edge that takes `MODE` low), when `uo_out` presents `PM_CRC` per DR 0013 layer 1; (c) the core never executes program memory whose contents were not loaded and integrity-checked since power-up (DR 0013) | — | Organizers' 2026-10-09 entrant update (issue #131): "flops don't start at 0, so your design needs to use the reset signal (rst_n) to get into a known state … When your design is deselected it's powered down and loses its state" | Gate-level random-initial-state and X-propagation regression, plus a reset-coverage listing of non-reset flops with a justification for each (`spec/verification-plan.md` §8) | Proposed 2026-10-09 — **not in DR 0004's register**; unmet. Today (b) holds only because `uio_oe` is hardwired to 0, and (c) fails: `MODE` low at reset runs the SRAM from address 0 whatever it holds (DR 0013 § Context) *Dated note 2026-10-09 (issue #138; the Target column and the unmet reading are unchanged):* (c) no longer fails that way. `MODE` low at reset runs DR 0013's boot ROM, and program memory is decoded only after a boot program's CRC check passes (`verification/records/boot-rom/records/20261010-020820-0f0490a.md`, RTL; `verification/records/firmware-gate-level/records/20261010-042012-89cd241.md`, gate level). One image passes the check by arithmetic, the all-zero one (DR 0013, finding F1). (a) and (b) are unaddressed: the random-initial-state run and the reset-coverage listing of verification-plan §8 are not built, and (b) now rests on `UIO_DIR`/`UIO_OD` resetting to 0 *Dated note 2026-10-10 (issue #168; the Target column and the unmet reading are unchanged):* the all-zero image no longer passes: the warm start refuses a signature of `0x0000` (DR 0013, implementation notes of issue #168; DR 0012's `PM_CRC` seed is unchanged). *Dated note 2026-10-10 (issue #166; the Proposed status and the unmet reading are unchanged):* (b)'s Target wording is amended above by the operator's ruling on issue #166 (https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/issues/166#issuecomment-6100509020). DR 0013 layer 1 (issue #137) puts the running `PM_CRC` on `uo_out` while a serial load is in progress, low byte or high byte by `ui_in[1]`, so the host can check the load before it drops `MODE`; outside that phase (in reset, through the boot ROM's paths with `MODE` low, and from the `MODE`-drop edge on) the clause reads as before. The readout is graded per cycle on the RTL and on the routed netlist with back-annotated SDF by `verification/test_protocol_emulator.py::test_reset_and_load_leaves_pins_cleared` (records in `verification/records/core-datapath/` and `verification/records/post-layout-sdf-regression/`). Nothing else about (b) is claimed by this note. Status of this row is tracked in `spec/gap-to-submission.md` row 14 — **2026-10-13 (issue #300): reset-release timing, recovery and removal, LibreLane flow, post-route OpenSTA, 20 ns clock (no klt number).** Reset is asynchronous in all four RTL blocks. At all three corners the flow emits, every one of the 264 reset flops meets recovery (worst +14.783 / +13.355 / +14.227 ns, fast / slow / typ) and removal (worst +3.793 / +3.965 / +3.856 ns): met at the 20 ns clock, none negative. Record: `verification/records/librelane-corner-timing/records/20261013-120000-6dd0e9d.md`. This covers the STA half of 'reset release under real delays'; the SDF-annotated release-offset bench and the pads (#136) remain open. Status unchanged (Proposed; the row stays unmet for the items not covered). *Dated note 2026-10-14 (issue #305; the Proposed status and the unmet reading are unchanged):* the SDF-annotated release-offset bench has run. LibreLane post-route SDF, Icarus 13.0, 20 ns SDC clock: with `rst_n` released at -3, -1, 0, +1 and +3 ns around the nominal SDC-aligned release (4 ns after the clock pin edge), the (a)/(b) per-cycle pin assertions of `test_reset_and_load_leaves_pins_cleared` held at every offset at all three corners (15 of 15). All five offsets sit inside the recovery/removal window of the #300 note above (tightest: -3 ns against +3.79 ns of removal slack), so no expected-violation observation arises. Icarus drops SDF TIMINGCHECKs, so this shows the pins do not depend on the release moment through the post-route delays; it does not itself observe a recovery/removal violation. Record: `verification/records/post-layout-sdf-regression/records/20261014-111000-25a41c3.md`. The random-initial-state run, the reset-coverage listing and the pads (#136) remain open. *Dated note 2026-12-12 (issue #299, DR [`0028`](decision-records/0028-second-two-key-ratification-act.md)):* **Ratified as a binding target [DR-28]** alongside DR 0013 (and row 6's DR 0013 clause); the earlier "Proposed 2026-10-09" phrase at the start of this cell is preserved verbatim and superseded by `[DR-28]`. On the 4-engine `8x4` submission netlist (`gds` run `48902157729`), the gate-level random-initial-state + X-propagation regression and full reset-coverage listing pass (`verification/records/reset-power-up/`, `1,177` state elements accounted), all 3 corners close async `rst_n` recovery/removal STA plus both the 5-offset (`-3..+3 ns` from `+4 ns` SDC drive, `15/15` PASS) and 10-offset (`0.0..19.8 ns` full-period, `30/30` PASS) 4-state SDF release sweeps, and `ngspice-47` PSP103 pad transients quantify I/O pad behavior (`docs/silicon-assurance-audit.md`); live met/unmet tracking remains in `spec/gap-to-submission.md` row 14. |

## Dated notes — 2026-10-09 organizers' entrant update

On 2026-10-09 the competition organizers sent registered entrants an update
and FAQ. Its relevant statements are quoted verbatim in issues #129–#134; the
organizers say the same material will be added to the competition blog post.
No existing row's **Target** is weakened by anything below. Rows 13 and 14 are
new, and row 6 gains a load path (DR 0013). Each note says what changed in
that row's *reasoning* or *evidence obligations*. The cells above are left as
written, apart from row 6's added clause, because they are long and this is
the convention this file uses for dated notes.

- **Row 1.** The core protocol set and its settings match the organizers'
  "standard settings (common UART baud rates, SPI modes 0-3, I2C at 100 and
  400 kHz)" exactly. They add: "Running protocols concurrently, or supporting
  both controller and target roles, is a plus but not required." Target roles
  enter through row 13's stretch column. Concurrency is an area question
  (#129).
- **Row 2.** The organizers: "For USB and Ethernet, the more of the protocol
  work (line coding, CRC, clock recovery) your chip does itself, the better."
  The row's entry condition ("DR 0001's ISA can show a cycle budget") assumes
  pure firmware on today's ISA. #130 re-evaluates it with protocol-neutral ISA
  primitives in DR 0012's reserved control indices `0x10`–`0x1F`.
  *Update (DR 0015, Proposed, same day):* DR 0015 does that evaluation. With a
  CRC/LFSR step and an NRZI/bit-stuff unit, hand counts show a cycle budget
  for low-speed USB transmit, which it proposes TX-only. A Manchester
  transmit stage would give 10BASE-T transmit a budget too, but it serves
  one protocol and fails the record's admission test, so 10BASE-T is
  deferred, conditionally. Receive (clock recovery) is deferred to a
  separate record. The row's cells are unchanged and nothing numeric is
  bound; the hand counts are not measurements, the area figures are
  estimates, and the 10BASE-T edge-rate and jitter assumptions are
  unverified (#133).
- **Row 3.** This row constrains instruction *latency*, not branch
  *outcome*. DR 0001 already lets an outcome depend on data (the I2C ACK
  wait), so polling-based clock recovery is consistent with this row. Any
  hardware primitive admitted under #130 must still have a latency fixed by
  the instruction word. DR 0012's control-space accesses meet this: the
  latency is fixed per immediate index.
- **Row 5.** No change to the budget. The organizers confirm "24 digital
  pins … plus clock and reset" and 3.3 V I/O on the demo board. Pin *roles*
  should follow Tiny Tapeout's recommended Pmod pinouts
  (https://tinytapeout.com/specs/pinouts/), which DR 0010's plan does not
  (#133).
- **Row 6.** DR 0013 adds the boot-ROM path and a CRC check on every load,
  and keeps DR 0001's serial load unchanged as the recovery path. The
  "program-dump readback path" named in Checked by becomes DR 0012's `PM_*`
  read access and the `PM_CRC` exposure.
- **Row 7.** The rationale "judging rewards verification novelty, not size"
  no longer matches how the organizers describe judging: flexibility first,
  then protocols shown, unique architecture, and design and verification
  approach. They also confirm several SRAM macros are allowed, and say "Our
  planned maximum is 8x4 tiles. Design to 6x4 until the 8x4 template is
  out", with the 8×4 template expected "around mid-October" (issue #129).
  *Wording corrected 2026-10-10 (issue #85); it read "at least 6×4 tiles
  today, and 8×4 expected from mid-October".* The competition post itself
  still gives 6×4 as the current maximum and 8×4 only as a possibility. The 2×2 target stands;
  [`decision-records/0014`](decision-records/0014-area-beyond-2x2.md)
  (**Proposed**, issue #129) records what extra area would buy and
  recommends keeping 2×2 for now.
- **Row 8.** Source additionally: the organizers' "How will entries be
  judged?" answer, which says "A design with fewer protocols but a strong
  architecture and verification approach can definitely be competitive."
  Rows 13 and 14 add verification obligations (§7, §8 of the plan).
- **Row 9.** The organizers list the submission's required contents: a public
  repository with RTL, tests and a passing GDS/precheck from the Tiny Tapeout
  flow; architecture and instruction-set documentation; the assembler or
  toolchain with example programs; a verification write-up; and a description
  of how AI tools were used. A video or demo is optional. #134 tracks each one
  against a judge-facing artifact. The organizers also ask entrants to "stick
  to the Tiny Tapeout flow", which agrees with DR 0002's flow of record.
- **Rows 10–12.** The organizers: "there aren't characterized numbers for the
  pads". Any claim about pad edge rate is unverified until Tiny Tapeout
  publishes numbers. That affects row 11's SCLK ceiling at the pins (the
  f_clk/4 *core* timing is unaffected) and row 12's rise-time terms (#133).
  **Row 11's SCLK ceiling at the pins (f_clk/4 = 12.5 MHz at 50 MHz) is
  therefore unverified**, as is any 10BASE-T edge-rate assumption behind
  row 2; the core-side f_clk/4 cycle count is unaffected. The chip's pins are
  3.3 V digital only, so external parts (I2C pull-ups, transceivers, level
  shifters) go on a Pmod and must be documented (`docs/info.md`, "External
  hardware"; DR 0008 item 1; DR 0010). The numbers are tracked as an
  external dependency in `spec/gap-to-submission.md`. No row value changes.
- **State column.** The State cells of rows 1, 6 and 10–12 still say "no
  firmware" or "no RTL". `spec/gap-to-submission.md` records that firmware
  and RTL now exist and pass for most of those rows. Reconciling these cells
  against the evidence records is tracked as its own issue. This note only
  flags the drift.
  *Reconciled 2026-10-09 (issue #142):* the State cells of rows 1, 6 and
  10–12 now cite the newest evidence record for each claim. Each cell keeps
  its 2026-09-21 wording at the end, marked as superseded. No Target changed
  and no row moved to met. Those five cells are therefore no longer "left as
  written", as the introduction to these notes says.

## Dated notes — 2026-10-10 corrections from the two-key review (issue #85)

The two-key review of PR #84 (2026-10-08) did not release. Issue #85 lists
what the two keys required. The cells named below were corrected for that
review. **No Target is relaxed and no row moves to met.** Where a cell's
wording was replaced, the earlier wording is kept here, verbatim, so the
change can be read against it. Issue #85's items 1 and 4 (DR 0001's fetch
model and whether the act binds DR 0007) are questions about the scope of
the ratification act and are left to issue #44.

- **Row 4, State (item 3).** The 2026-10-02 cell gave "this spec is
  unratified" as a reason the row is unmet, which stops being true the
  moment the spec is ratified, and it did not say that the row names no
  corner set of its own. The cell now cites the newest evidence records and
  gives only reasons that hold whether or not this spec is ratified. Wording
  replaced:

  > Target [DR-4] — unmet; not carried as met. *Evidence wording updated
  > 2026-10-02 (issue #69); the Target column is unchanged.* **LibreLane
  > flow** (post-route, 20 ns): 50 MHz closes at all 3 corners that flow
  > emits for the macro-backed design, with 0 setup and 0 hold violations
  > (record
  > `verification/records/librelane-corner-timing/records/20261002-095445-21a2a63.md`).
  > That is 3 of the 6 `sg13cmos5l_stdcell` corners declared on 2026-09-21.
  > The other 3 (1.35 / 1.50 / 1.65 V) cannot be analysed for this design
  > because the program-memory macro ships no liberty above 1.32 V. **klt
  > flow**: no result (0 of 6 corners; blocked on klayout-tools#2635).
  > [`decision-records/0007`](decision-records/0007-row4-corner-set-under-the-macro.md)
  > (**Proposed**, unratified) proposes the 3 macro-characterized corners as
  > this row's corner set and records the fast corner's −40 °C / −55 °C
  > liberty pairing as a known approximation whose effect on hold is not
  > established. Three things keep this row unmet: DR 0007 is unratified,
  > this spec is unratified, and DR 0007's open item 1 is unresolved
  >
  > **2026-11-04 (issue #377, follow-ups from the #370 key reviews; State value unchanged: unmet).** The klt-flow statements above that say the klt leg has no result are superseded by the klt record `verification/records/sta-corner-sweep/records/20261101-032923-c606644.md` (twin `20261101-032922-c606644.md`; those two older sentences are kept, not edited). **klt flow** (OpenSTA, `klt sta` verilog mode, `geometry_source: netlist_estimate`: unplaced, ideal clock, no placement, CTS or hold repair): setup at 20 ns closes at the 3 macro-characterized corners (worst +2.867 ns at `slow_1p08V_125C`); hold does not close (worst -0.2266 ns at `slow_1p08V_125C`, 23 violating endpoints per corner). Two corrections to figures quoted elsewhere: (a) the live **LibreLane flow** fast-corner hold slack is **+0.0830 ns** (record `verification/records/librelane-corner-timing/records/20261011-144900-e5a0bae.md`); the klt record's "Flow comparison" quotes the superseded +0.1156 ns (`20261002-095445-21a2a63`), and that record is not edited (append-only), its correction belongs to the re-mint tracked in #371. (b) The klt worst hold binds at `slow_1p08V_125C`, not at the fast corner; this is input to the corner-pairing question in DR 0007 open item 1. The two flows disagree on hold and that is recorded as a finding, not merged or resolved. No Target, Stretch or State value changes.

- **Row 10, Target and Source (item 5).** The Source cell cited NXP AN10406
  as a UART note. AN10406 is "Accessing SD/MMC card using SPI on LPC2000"
  (Rev. 03, checked 2026-10-10) and does not mention UART or baud rate. The
  cell now derives the bound from Maxim Integrated tutorial 2141's
  clock-mismatch budget (fetched and read 2026-10-10) and says that 2 % is
  this repo's margin inside it. The Target's "under ~2%" is written as
  "≤ 2 %". That is the same value, which is the value the reference model
  already enforces (`MAX_FRAME_DRIFT_PCT = 2.0` in
  `verification/reference_models/uart.py`), so no evidence record changes.
  The derivation is arithmetic from a published tutorial, not a measurement,
  and no independent party has checked it yet. Wording replaced:

  > Target: Each bit sampled/driven within its nominal period at all
  > supported bauds; no formal tolerance body exists for UART, so this repo
  > adopts the common asynchronous-serial design practice of keeping
  > cumulative per-frame drift under ~2% of the bit period (UART tolerates
  > larger per-bit error than per-frame, since the receiver resynchronizes
  > on each start bit)
  >
  > Source: No owning standards body for UART bit-rate tolerance; general
  > practice per e.g. NXP AN10406 ("UART/USART asynchronous serial
  > communication") and common MCU datasheet guidance
- **Row 7, Stretch and Source (item 6).** The cells cited the competition
  post for an 8×4 ceiling. The post, re-read 2026-10-10, says 6×4 is the
  current maximum and 8×4 a possibility it is working on. The cells now
  quote it. The organizers' 2026-10-09 entrant email calls 8×4 the "planned
  maximum"; that is a plan, not the current rule, and the row-7 note above
  now quotes it as such. The 2×2 Target is unchanged. Wording replaced:

  > Stretch: Competition maximum is 8×4 tiles
  >
  > Source: Competition post (8×4 ceiling); README draft (2×2 internal
  > target, chosen because judging rewards verification novelty, not size)
- **Row 9, Target and Source (item 7).** The cells attributed Apache-2.0
  to the competition post. The post, re-read 2026-10-10, says only "Your
  submission should be open source" and names no licence. The cells now
  quote the post for open source, the template and the date, and say that
  Apache-2.0 is this repo's own choice (`LICENSE`). The Target still
  requires Apache-2.0, so nothing is relaxed. The Source cell also cited an
  issue in a private repository as the decision to admit this repo; that
  reference is removed, because a reader of this public spec cannot open
  it and it is not a source for the row's bound. Earlier wording, with that
  reference left out:

  > Target: Open source (Apache-2.0), via the Tiny Tapeout CMOS5L template,
  > due **2027-01-18**
  >
  > Source: Competition post (license + template + date); [reference to a
  > private-repository issue removed]
- **Rows 1, 2, 8 and 12, Source (item 8).** Rows 1, 2 and 8 put paraphrases
  of the competition post in quotation marks. They now quote the post as
  served on 2026-10-10, word for word. Row 12 cited UM10204 Rev. 6,
  Table 10. The current revision is Rev. 7.0 (1 October 2021), where the
  table is Table 11. The row now cites Rev. 7.0 Table 11; the Standard- and
  Fast-mode minimums for `t_LOW`, `t_HIGH`, `t_HD;STA`, `t_SU;STA` and
  `t_SU;STO` were read from it on 2026-10-10 (a Wayback Machine copy of
  NXP's PDF, because NXP's own URL returned 404) and are the same values
  the reference model `verification/reference_models/i2c.py` checks. The
  State cell's "Table 10" now says Table 11, with the Rev. 6 number in
  brackets. The model's own comments still say "Rev. 6, Table 10"; they
  are outside this docs-only change and still correct for Rev. 6. Wording
  replaced:

  > Row 1 Source: … "UART, SPI, I2C" named as the core set
  >
  > Row 2 Source: Same competition post: "low-speed USB and 10 Mbit
  > Ethernet are stretch"
  >
  > Row 8 Source: Competition post: judged on "novel approaches to design
  > and verification methodologies (formal methods, constrained random,
  > AI-assisted verification)"
  >
  > Row 12 Source: NXP UM10204 "I²C-bus specification and user manual,"
  > Rev. 6 (2014), Table 10 (Standard/Fast-mode AC characteristics)

- **Items 1 and 4, dated 2026-10-11 (operator ruling on issue #85).** The
  introduction above left these to issue #44. The operator has since ruled
  on #85, and both are now done outside this file. No cell here changed for
  them. **Item 1:** DR 0001 carries a dated amendment that replaces its
  "fetch and execute happen in the same cycle" sentence with DR 0005's
  fetch-ahead text, which is what the RTL does. DR 0005 is not bound into
  the act. **Item 4:** DRs 0006 and 0007 carry dated notes that agree with
  the record drafted for the act (DR 0009): the act does not bind DR 0007.
  Row 4 therefore has no ratified corner set, and DR 0007 stays `Proposed`
  until the klt flow has timing evidence for this design
  (`2AMLogic/klayout-tools#2635`). Row 4's State cell already says the klt
  leg has no result. *Dated note 2026-11-04 (issue #377):* the klt leg now has a result (hold does not close at the 3 macro-characterized corners, worst -0.2266 ns, `netlist_estimate`; record `20261101-032923-c606644`), so "no result" is no longer current. DR 0007 still stays `Proposed`. The text above is kept as written on 2026-10-12.

- **Issue #271, dated 2026-10-12: disposition of the two ratification keys' non-blocking notes on rows 1-12 (pull request #242).** Items 1-8 are the notes in the State cells of rows 1, 3, 4, 7, 11 and 12 above, the notes in DRs 0001, 0004 and 0009, and the "three amendments" and UM10204 revision corrections in `spec/README.md`, `spec/gap-to-submission.md` and `spec/verification-plan.md`. No Target, Stretch or Source cell of a Ratified row changes. **Item 9 is deferred, not done.** Binding tBUF, tSU;DAT, tHD;DAT, tVD;DAT/tVD;ACK, tr and tf (and naming f_SCL max, which the reference model already enforces) as part of row 12 extends what is bound, so it needs a decision record numbered 0021 or later and both keys. Nothing here supplies either key. **Items 10-12 are engineering notes, with no cell changed.** (10) Fast-corner hold slack on the LibreLane flow is +0.083 ns, down from +0.129 ns, in the live `verification/records/librelane-corner-timing/records/20261011-144901-e5a0bae.md`; re-check hold, not only setup, on any further netlist change. (11) Pin inputs (`ui_in`, `uio_in`) feed the core's `IN` read directly with no synchronizer (`rtl/protocol_core.v` ports 00/01); that is ample at row 4's 50 MHz target, and it must be reconsidered before a faster clock is tried. (12) The Fast-mode I2C t_LOW zero margin was a firmware change, filed and done separately (issue #276; row 12's 2026-10-11 evidence note). The tile-size question stays in issue #273.

## Ratification

> **2026-12-12 (issue #299) — the second two-key ratification act has now been
> performed on the Release `S.3` carrying pull request.** Two `RATIFY-KEY`
> reviews (one EE key, one market key, neither held by the carrying PR's author
> or the design's author) bind **rows 13 and 14** as targets, bind row 6's
> `DR 0013` boot-ROM / CRC-16 clause, and ratify DRs 0005, 0007, 0008, 0010,
> 0012–0018, and 0020–0025 (following DR 0026 on PR #483 and DR 0027 on PR
> #826). All fourteen rows of this specification are now ratified by mechanism.
> See [`decision-records/0028-second-two-key-ratification-act.md`](decision-records/0028-second-two-key-ratification-act.md).

> **2026-10-11 (issue #44) — the act described in this section has now been
> performed, on pull request #242.** Two `RATIFY-KEY` reviews, one EE key and
> one market key, neither held by that PR's author or the design's author,
> are on that PR; its merge commit is the ratification record. The first
> paragraph below still says "Ratified 2026-09-21" and names
> `loom:auto-merge-ok` as the release signal: both are preserved as written
> and both are superseded. The date of the act is that PR's merge, and the
> release signal is the two reviews themselves (`spec/README.md`, "How
> ratification works here"). The banner immediately below is also preserved
> as written; it describes PR #29. See
> [`decision-records/0009-two-key-ratification-act.md`](decision-records/0009-two-key-ratification-act.md).

> **2026-09-26 reconciliation — the act described in this section was not
> performed.** The PR carrying DR 0004 was **#29**; it merged (merge commit
> `8be9d1e`) with **zero** `RATIFY-KEY` reviews and without
> `loom:auto-merge-ok`. Everything from here to the end of this section is
> preserved verbatim as written on 2026-09-21 — read the first paragraph as
> the ratification this repo *intended*, not one it carried out. The second
> paragraph's *"it cannot substitute for the two keys"* and the third
> paragraph's *"this status is invalid until superseded by a later record that
> says so"* are the operative sentences, and they are reaffirmed, not relaxed.
> The later record is
> [`decision-records/0006-two-key-ratification-never-ran.md`](decision-records/0006-two-key-ratification-never-ran.md);
> the missing enforcement hook that let the merge happen is issue #45.

Ratified 2026-09-21 via the program's two-key mechanism (issue #17): an
**EE key** and a **market key**, neither held by the ratifying PR's author
or the design's author, each posted a `RATIFY-KEY` review on that PR; the
second key-holder's application released the PR for merge
(`loom:auto-merge-ok` + a consolidated ratification-record comment), and
the **merge commit is the ratification record**. The full per-row register
— every row's ratified state and the evidence behind it — is
[`decision-records/0004-target-spec-ratification.md`](decision-records/0004-target-spec-ratification.md);
the key skills that define the review procedure and the marker grammar each
review opens with are installed in this repo at
[`ratification/ee-key/SKILL.md`](../ratification/ee-key/SKILL.md) and
[`ratification/market-key/SKILL.md`](../ratification/market-key/SKILL.md).

An approval inside the ordinary Loom review pipeline (Judge, Champion) is a
**quality gate, not a ratification key** — it cannot substitute for the two
keys. If this file's Status reads `RATIFIED` but the ratifying PR's record
cannot show both key reviews, the ratification did not happen by mechanism,
and this status is invalid until superseded by a later record that says so.

Post-ratification, this spec binds: a change to any row here — a weaker
value, a dropped row, a reinterpreted source — is itself the kind of change
that goes through a decision record per `CLAUDE.md`'s "Spec changes go
through `spec/` with a decision record" rule, and a *relax of a
previously-ratified row to make a failing measurement pass* is the one
change the two-key review escalates rather than quietly accepts (the
relax-after-measured-FAIL check both key skills run at their Step 5).
