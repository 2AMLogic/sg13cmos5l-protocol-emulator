# 0028: The Second Two-Key Ratification Act — Target-Spec Rows 13–14 and DRs 0005, 0007–0008, 0010, 0012–0018, 0020–0025

Status: **Recorded 2026-12-12** — a record of an act, not a decision. The act
is the two `RATIFY-KEY` reviews (one EE key, one market key, neither held by
the carrying pull request's author or the design's author) on the Release
`S.3` carrying pull request; this record states what that act binds and what
it leaves unbound, and it decides no design question of its own. It completes
the Batch-2 preparation worksheet
([`../ratification-batch-2.md`](../ratification-batch-2.md), issue #299) and
follows the first ratification act recorded in
[`0009-two-key-ratification-act.md`](0009-two-key-ratification-act.md) (PR #242,
which bound rows 1–12 and DRs 0001–0004), the 8x4 tile-allocation act on PR
#483 ([`0026-adopt-8x4-allocation.md`](0026-adopt-8x4-allocation.md)), and the
four-engine architecture act on PR #826
([`0027-multi-engine-8x4-architecture.md`](0027-multi-engine-8x4-architecture.md)).
Date: 2026-12-12
Issues: #299, #44

## Context

After the first two-key act (DR 0009, PR #242) bound `spec/target-spec.md`
rows 1–12 and DRs 0001–0004, and subsequent focused two-key acts bound DR 0026
(`tiles: "8x4"`, PR #483) and DR 0027 (four-engine concurrent 8x4 architecture,
PR #826), `spec/ratification-batch-2.md` catalogued the remaining eighteen
`Proposed` decision records (`DRs 0005, 0007, 0008, 0010–0018, 0020–0025`) and
two unratified target-spec rows (`row 13` and `row 14`), classifying each as
`ratify`, `amend first`, or `defer`.

Before offering the keys on this carrying pull request, all five `amend first`
items in `spec/ratification-batch-2.md` received dated `2026-12-12` notes
answering their open prerequisites from committed measurements on `main` and
Release `S.2`:

1. **`spec/decision-records/0007-row4-corner-set-under-the-macro.md`**:
   closes open item 1 (both post-route OpenSTA flows on the `8x4` 4-engine GDS
   bind fast-corner `nom_fast_1p32V_m40C` hold on pure standard-cell
   register-to-register paths — **Class A**, zero SRAM macro pins on the
   binding path, with the tightest macro hold slack > 3.3x larger) and open
   item 2 (IHP SG13CMOS5L and `ttihp27a` power `VPWR`/`VGND` at `1.20 V`
   nominal, inside `1.08–1.32 V`).
2. **`spec/decision-records/0008-open-drain-uio-oe-wiring.md`**: records that
   `DR 0012` (`UIO_DIR` / `UIO_OD` runtime registers) and `DR 0020`
   (`uio_out = core_uio_out & ~uio_od`) superseded the synthesis-time mask
   constant on `main`, while preserving and binding `DR 0008`'s three-role
   per-pin contract (`open-drain`, `push-pull`, `unused/input`), wired-AND
   `uio_oe` semantics, and external Pmod pull-up requirement (quantified in
   `ngspice-47` PSP103 `docs/data/spice_pad_audit.json`).
3. **`spec/decision-records/0014-area-beyond-2x2.md`**: records that Decision
   3's precondition ("when the 8x4 CMOS5L template lands") fired under ratified
   `DR 0026` (`1724.16 x 710.64 um`, core `1,208,172.672 um^2`), overtaking
   Decision 1–2's interim `2x2`/`3x2` hold, and that Candidate A (concurrent
   engines with dedicated SRAM, pin arbitration, and formal per-engine and
   inter-engine determinism) is built and ratified by `DR 0027` (`34.80%` core
   occupancy, `~52 min` CI `gds` runtime, `< 15%` of the 6-hour Actions limit),
   closing open items 1–4.
4. **`spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md`**:
   records shipped and verified Low-Speed USB 1.1 TX firmware
   (`firmware/asm/usb_ls_tx.asm`, `247` words, `33` cycles/bit = `1.515152
   Mbit/s`, `+1.0101%`, exercising P1 `CRC-5`/`CRC-16` and P2
   `NRZI`/bit-stuffing against `verification/reference_models/usb_ls.py`,
   3-corner 4-state SDF GLS, and `ngspice-47` differential crossover audit) and
   `DR 0027`'s allocation of control indices `0x1A..0x1F`, while P3 (`10BASE-T`
   Manchester TX) and P4 (clock-recovery RX) remain not admitted and deferred
   past `2027-01-18`.
5. **`spec/decision-records/0023-sram-macro-nwell-drc-findings.md`**: records
   the `klt 0.10.0` `8x4` 4-macro measurement (`17,936 = 4 × 4,484` findings:
   `4 × 4,352` `nwell.enclosing.pactiv.1` and `4 × 132` `nwell.space.2`, 100%
   inside the four unmodified foundry `RM_IHPSG13_1P_256x16_c2_bm_bist` `25/0`
   SRAM boundaries, `0` in user logic, routing, or passive silicon artwork, and
   `0` in `precheck` foundry KLayout SG13CMOS5L DRC), binding the 2026-10-29
   disclosed foundry-cell exception posture while T1 item 3 stays `unmet` until
   upstream `klayout-tools` ships sub-cell exception grading (#365).

## The act

The carrying pull request flips seventeen decision-record `Status:` lines under
`spec/decision-records/` to `Ratified 2026-12-12`, extends
`spec/target-spec.md`'s ratified scope to **rows 1–14** (including row 6's
`DR 0013` boot-ROM and CRC-16 clause), extends the machine-bound T1 item-6
companions (`spec/target-spec-ratified.json` and
`spec/statistical-claims-na.{md,json}`) to cover rows 13 and 14, appends the
five `no-behaviour-change` hash-chain amendments for the pinned ISA records to
`spec/isa-freeze.json`, and adds this record. It is therefore gated by
`scripts/check_ratification_gate.py` (`two-key gate (spec Status flips)` in CI):
one `ee` and one `market` `RATIFY-KEY` marker on the carrying pull request,
pinned to its head commit SHA, with releasing verdicts, distinct `reviewer=`
sessions, and neither attributable to the PR's author or design author.

As in DR 0009 § "How the keys are applied, and a known limit on independence",
the two keys are applied by two isolated review subagents (`EE-Key` and
`Market-Key`) under the operator's 2026-10-11 ruling on issue #44, posted
verbatim via `ratify-key.sh` without coordinator editing or filtering. Because
this file is committed before the reviews are posted and before the merge
commit exists, the forge record of the carrying pull request (`reviews`,
`comments`, and `merge_commit_sha`) is the authoritative proof of the act.

## What the act binds

| File | Status after the act | What binds |
|---|---|---|
| `spec/target-spec.md` | `RATIFIED` (rows 1–14) | Rows 1–12 remain bound as DR 0009 bound them (with row 7's 8x4 target bound by DR 0026); **rows 13 and 14 are now bound as targets** as written (including row 14(b)'s 2026-10-10 #166 serial-load `PM_CRC` clause), and **row 6's `DR 0013` boot-ROM / CRC-16 clause** is now bound alongside DR 0013. No Target is relaxed, and DR 0004's separation between *bound target* and *evidenced met/unmet state* is preserved. |
| `spec/decision-records/0005-program-memory-implementation.md` | `Ratified 2026-12-12` | Program memory backed by foundry `RM_IHPSG13_1P_256x16_c2_bm_bist` 256x16 SRAM macro(s) and the fetch-ahead (+1 cycle at run-phase entry) timing model, including its dated notes through 2026-12-07 (#787). |
| `spec/decision-records/0007-row4-corner-set-under-the-macro.md` | `Ratified 2026-12-12` | Row 4's three macro-characterized PVT corners (`slow_1p08V_125C`, `typ_1p20V_25C`, `fast_1p32V_m40C`/`m55C`), `1.08–1.32 V` core operating window, automatic lapse condition, and its `2026-12-12` note closing open items 1 (Class A pure-stdcell fast-corner hold binding path) and 2 (`1.20 V` nominal CMOS5L shuttle core supply). |
| `spec/decision-records/0008-open-drain-uio-oe-wiring.md` | `Ratified 2026-12-12` | Three-role per-pin contract (`open-drain`, `push-pull`, `unused/input`), wired-AND `uio_oe = ~uio_out` open-drain semantics, and external Pmod pull-up requirement, together with its `2026-12-12` note recording that `DR 0012` / `DR 0020` replaced the synthesis-time mask constant with runtime `UIO_DIR` / `UIO_OD` registers and zero-tied open-drain pad data. |
| `spec/decision-records/0010-protocol-pin-roles.md` | `Ratified 2026-12-12` | Per-protocol `ui_in`, `uo_out`, and `uio` pin-role table enforced by `scripts/check_protocol_pin_roles.py`. |
| `spec/decision-records/0012-control-space-and-runtime-pin-direction.md` | `Ratified 2026-12-12` | `WCTL`/`RCTL` control space (`0x00..0x0F`, plus the P1/P2 `0x10..0x19` dated note and `DR 0027`'s `0x1A..0x1F` extension), runtime `UIO_DIR`/`UIO_OD` pin modes, and runtime `PM_ADDR`/`PM_DATA_*`/`PM_CRC` access. |
| `spec/decision-records/0013-program-loading.md` | `Ratified 2026-12-12` | Two-layer program loader: `MODE=1` unbrickable serial shift-in with running `PM_CRC` readout on `uo_out` and `MODE=0` ISA boot ROM (`rtl/protocol_boot_rom.v`, UART count-complement + CRC-16 frame loader, SPI-flash `0x03` loader, and non-zero CRC-16 warm start). |
| `spec/decision-records/0014-area-beyond-2x2.md` | `Ratified 2026-12-12` | Candidate-area evaluation framework and its `2026-12-12` note recording that Decision 3's 8x4 precondition fired under ratified `DR 0026` and Candidate A (multi-engine concurrency) is built and ratified under `DR 0027`. |
| `spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md` | `Ratified 2026-12-12` | Four-part primitive admission test, admission of P1 (`CRC_*`, `0x10..0x15`) and P2 (`LINE_*`, `0x16..0x19`), Low-Speed USB 1.1 TX-only stretch admission (evidenced by `firmware/asm/usb_ls_tx.asm` in its `2026-12-12` note), non-admission/deferral of P3 (`10BASE-T` Manchester TX) and P4 (clock-recovery RX) past `2027-01-18`, and row-13 protocol exclusions. |
| `spec/decision-records/0016-isa-flag-and-shift-details.md` | `Ratified 2026-12-12` | Four frozen ISA flag/shift semantics: `SUB` borrow (`C = (Rd < Rs)`), `SHF` preserves `Z`, logic ops preserve `C`, and `SHF` zero-fills. |
| `spec/decision-records/0017-submission-isa-freeze.md` | `Ratified 2026-12-12` | Submission ISA freeze at `e74d2b656de35e492e6f7b3e34cbe2266b4aeff3`, pinned file set in `spec/isa-freeze.json`, append-only amendment rules, and row-13 protocol selection rules. |
| `spec/decision-records/0018-row13-protocol-choice.md` | `Ratified 2026-12-12` | Post-freeze row-13 primary protocol choice (**WS2812**, `firmware/asm/ws2812.asm`), 2026-10-11 stretch protocol choice (**PS/2 device**, `firmware/asm/ps2_device.asm`), and 2026-11-19 / 2026-11-23 **SWD probe** feasibility/measurement notes (`firmware/asm/swd_probe.asm`). |
| `spec/decision-records/0020-open-drain-pad-data-tied-low.md` | `Ratified 2026-12-12` | RTL conformance fix (`uio_out = core_uio_out & ~uio_od`) eliminating transient pad-high glitches under arbitrary `uio_out` vs `uio_oe` post-route path skew. |
| `spec/decision-records/0021-async-input-sampling.md` | `Ratified 2026-12-12` | Direct single-stage `IN` pin sampling at 50 MHz (`20 ns`), firmware double-`IN` option, and explicit deferral of a hardware two-flop input synchronizer so cycle-exact round-trip budgets stay undisturbed. |
| `spec/decision-records/0022-evidence-artifact-store.md` | `Ratified 2026-12-12` | Brokered artifact-store manifest convention (`manifests/artifacts/<experiment>-<record-id>.manifest.json`) for heavy verification outputs, fail-closed and append-only. |
| `spec/decision-records/0023-sram-macro-nwell-drc-findings.md` | `Ratified 2026-12-12` | Classification of `klt drc` `nwell.enclosing.pactiv.1` and `nwell.space.2` findings confined 100% inside unmodified foundry `RM_IHPSG13_1P_256x16_c2_bm_bist` macros (`4,484` per macro; `17,936` across 4 macros in its `2026-12-12` note) and adoption of the 2026-10-29 disclosed foundry-cell exception posture while T1 item 3 remains `unmet` pending upstream sub-cell grading. |
| `spec/decision-records/0024-lvs-reference-and-coverage.md` | `Ratified 2026-12-12` | Item-4 LVS post-route comparison reference contract and 14-requirement provenance/coverage audit (keeping T1 item 4 honestly `unmet` until every requirement is mechanically satisfied). |
| `spec/decision-records/0025-supersedes-list-form.md` | `Ratified 2026-12-12` | Evidence-record schema extension allowing `supersedes` to hold a non-empty list of record IDs for append-only collapse re-mints. |

## What the act does not bind

| File | Status | Why it is not bound here |
|---|---|---|
| `spec/decision-records/0011-stretch-protocols-feasibility.md` | `Proposed baseline 2026-10-09`, explicitly deferred | Hand-counted pure-firmware baseline schedules for Low-Speed USB and 10BASE-T carrying no verdict of their own (`DR 0015` carries the stretch-protocol verdicts and is ratified above). Per `spec/ratification-batch-2.md` (`defer`) and `CLAUDE.md` deadline discipline, `DR 0011` carries a dated `2026-12-12` deferral note leaving it `Proposed` past `2027-01-18`. |
| `0006`, `0009`, `0028` | `Recorded` | Findings of fact and ratification-act records; they decide no design rule and require no key. |
| `0001`–`0004`, `0026`, `0027` | `Ratified` (unchanged) | Already ratified by earlier two-key acts on PR #242, PR #483, and PR #826 (`0027` receives only a non-normative 1-ULP core-area arithmetic rounding correction `1,208,173.1712 -> 1,208,172.672 um^2` from `1718.40 * 703.08`, flagged as advisory note F1 by the `S.2` EE key). |
| `spec/verification-plan.md`, `spec/gap-to-submission.md` | `DRAFT` / live tracker | Operational verification plan and live progress tracker; neither claims ratification. |

## What the act does not do

- **It moves no target-spec row or `klt signoff` T1 item to `met` by fiat.**
  Ratifying rows 13–14 and DRs 0007, 0023, and 0024 binds their target wording,
  corner set, and grading contracts; every met/unmet reading continues to come
  strictly from committed evidence records and `klt signoff --check`.
- **It relaxes no ratified target or timing bound.** Every numeric bound in
  rows 1–14 stands as written (with row 7 at `8x4` per DR 0026).
- **It changes zero RTL, firmware, or gate-level bytes.** Five pinned ISA
  decision records (`spec/decision-records/0005-program-memory-implementation.md`,
  `spec/decision-records/0012-control-space-and-runtime-pin-direction.md`,
  `spec/decision-records/0013-program-loading.md`,
  `spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md`, and
  `spec/decision-records/0016-isa-flag-and-shift-details.md`) have their hashes
  updated in `spec/isa-freeze.json` via `no-behaviour-change` amendments citing
  this record (`dr: 28`, `ref: "#299"`, `invalidates_row13_evidence: false`).
  `rtl/protocol_core.v` remains byte-identical to its freeze hash
  (`d4bab243a80af56a41b8ef730bc0ecbee889f2c02f4587311d6f9f694636437a`).
