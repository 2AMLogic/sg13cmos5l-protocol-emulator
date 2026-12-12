# How this design was verified

Status: **current report.** First written before ratification; refreshed
after the two-key act of 2026-10-11 (PR #242), which ratified the target
spec's rows 1-12 and DRs 0001-0004. The submission ISA is frozen
mechanically (DR 0017, itself still Proposed). Deliverable D4
of [`docs/submission/README.md`](README.md). Issue #214.

- **Reviewed:** `main` as of 2026-10-11, at `a9ac6940` (this PR's
  merge-base; the newest cited record, `isa-lockstep`
  `20261011-182004-080e6be` <!-- superseded-ok: the record live at the main this page reviews; re-minted for issue #271 when DR 0001 gained dated notes -->, landed with PR #242's merge `72f48153`). Every
  record cited below is a file on `main` at `a9ac6940`, and issue and PR
  states are as of that date. Nothing here is a new measurement: this
  document reads the existing evidence, it does not run anything.
- **Frozen; partly ratified.** The submission ISA is frozen mechanically by
  [DR 0017](../../spec/decision-records/0017-submission-isa-freeze.md): it
  pins the 11 ISA-defining files in `spec/isa-freeze.json`, and
  `scripts/check_isa_freeze.py` (part of `npm run lint`) refuses any change to
  them that does not carry an amendment. DR 0001 (the ISA) is **Ratified**
  by the two-key act; DR 0017 itself, DR 0012 (control space), DR 0013
  (program loading) and DR 0016 (flag and shift details) are still
  **Proposed**.
  DR 0013's UART-load finding F8 was resolved by #211 (closed 2026-10-11,
  PR #248 merged): a boot-ROM change, which DR 0017 does not pin, plus a
  dated DR 0013 entry carried by a `no-behaviour-change` freeze amendment
  (section 3.4). A change to the RTL makes the records for it stale, and they
  are then re-minted, not edited.
- **Governance.** The target spec's rows 1-12 (as DR 0004 registers them)
  and DRs 0001-0004 are **Ratified** as targets by the two `RATIFY-KEY`
  reviews on PR #242 (EE key `approve`, market key `adequate-for-catalog`,
  both at the PR's head; merged 2026-10-11T20:57Z as `72f48153`; issue #44
  closed), recorded in
  [DR 0009](../../spec/decision-records/0009-two-key-ratification-act.md).
  Earlier, the first claimed ratification never happened
  ([DR 0006](../../spec/decision-records/0006-two-key-ratification-never-ran.md)),
  and the first real act, PR #84, was refused and closed unmerged. Rows 13
  and 14 and every other decision record (DR 0005, 0007, 0008, 0010-0018,
  0020) stay **Proposed**, so a "pass" against them is evidence against a
  proposed contract. Ratifying a row binds it as a target; it does not mark
  it met. No spec
  row was relaxed to obtain a result, and no row's grade is changed by this
  document (see [Spec grades](#spec-grades-are-unchanged)).
- **No silicon.** Nothing has been taped out or measured. Every figure is a
  simulation, a formal proof over a stated model, or a tool report.

If you read one section, read [What this does not show](#what-this-does-not-show).

## 1. The method in one page

The ISA is the product: UART, SPI and I2C are **firmware** on one core, and no
protocol has a dedicated block in RTL. So the evidence has to show two
things: (1) the core obeys its timing contract, and (2) real firmware, run on
that core, produces waveforms that an *independent* checker accepts.

| Layer | What it is | Oracle (written independently of the RTL) |
|---|---|---|
| Instruction level | Every opcode and control-space register, per clock edge | A table-driven ISA simulator written from DR 0001/0012 (`verification/reference_models/isa.py`), compared in lockstep |
| Timing contract | No data-dependent latency; pin writes land one cycle after the `OUT` | Formal monitors (SVA) written from DR 0001's text, checked with Yosys/ABC/Z3 |
| Protocol level | Committed firmware drives pins; a model grades the waveform | `verification/reference_models/{uart,spi,i2c,spi_flash}.py`, validated on their own (13/13, `protocol-reference-models`) |
| Load and boot | Serial load, boot ROM, SPI-flash and UART boot, reset/power-up | An independent UART host (`uart_boot_host.py`), SPI-flash model, CRC-16/XMODEM from `binascii`, and a reset-coverage listing |
| Netlist level | The same benches on the LibreLane routed netlist | The same oracles; zero-delay, then SDF-annotated for the core bench and the UART TX, SPI and I2C repeated-START firmware |

Two rules make a pass worth citing:

- **A bench that cannot fail proves nothing.** Every family below has
  fault-injected negative controls (mutated firmware, mutated RTL, stuck-at
  netlist faults), each required to be *rejected* by the same oracle. The
  controls are listed in section 3.
- **Records are append-only.** A result is superseded by a later record that
  says why, never edited. `python3 verification/check_records.py` (in
  `npm run lint`) enforces append-only against `origin/main` and recomputes
  the hash of every input cited by every live record, so a record whose
  source has since changed fails the lint. `python3 verification/check_docs_records.py`
  (also in `npm run lint`) applies the same rule to this directory: a document
  under `docs/submission/` that cites a superseded record, or a record that does
  not exist, fails it.

## 2. Which flow produced which evidence

Per project rules, a number is never reported without its flow. The levels are
not interchangeable, so the matrix in section 3 names one for every row.

| Level | Flow | Delays | What it can and cannot show |
|---|---|---|---|
| **RTL simulation** | Icarus 13.0 + cocotb 2.1.0, via `klt functional-verification` | none | Function and cycle counts. No synthesis or timing information. |
| **Formal** | Yosys + `yosys-smtbmc`/Z3, and `yosys-abc` (`scorr` + `pdr`) | none | Proofs hold for the *harness model* only (section 4). |
| **Zero-delay gate level** | Icarus + cocotb on the **LibreLane** routed netlist (`flow/run-firmware-gate-level.sh`, `flow/run-reset-power-up-gate-level.sh`) | none | Catches synthesis divergence (X-propagation, inferred state). Says nothing about timing. |
| **SDF-annotated routed simulation** | Same netlist with the LibreLane post-route SDF, three PVT corners (`flow/run-post-layout-sdf.sh`) | back-annotated, with omissions (section 5) | Does a bench's outcome change with real delay. The core bench, five reset-release offsets, and four protocol benches (section 5). |
| **STA** | **LibreLane** post-route OpenSTA, 20 ns clock, three corners; separately **klt**/OpenSTA (`klt sta`, def mode over the flow-of-record 8x4 routed DEF + its single nominal-RC SPEF) at the three macro-characterized corners | n/a | The LibreLane post-route numbers are the timing of record. The klt leg is a second OpenSTA analysis of the same 8x4 post-route DEF and shared single nominal-RC SPEF (propagated clock, timing-endpoint-complete 42-port SDC boundary constraints; not an independent timing engine or parasitic extraction, and electrical rules such as `set_max_fanout 16`, `set_clock_transition 0.15` and `set_timing_derate` are not applied): setup and hold both close at 20 ns at all three corners ([record](../../verification/records/sta-corner-sweep/records/20261211-203700-8902fe6.md)). A residual numeric offset vs LibreLane (klt the more optimistic) comes from the SDC derates and clock transition omitted by `klt sta`'s request schema; recorded as a finding, never merged (section 3.6). |
| **Physical signoff** | The Tiny Tapeout `gds`/`precheck` workflow (LibreLane); klt DRC/extract/LVS as a second opinion | n/a | See section 6. |
| **Synthesis area** | **klt/Yosys** flow (`synthesis-baseline`) and, separately, LibreLane's own synthesis | n/a | Two flows, two numbers, never merged. |

The pad model used by the I2C and SPI evidence (`verification/uio_pads.py`) is
**logical and zero-delay by default** (`rise_time_ns=0.0`, `fall_time_ns=0.0`).
Per pin, `uio_oe` and `uio_out` drive a resolved line with an optional pull-up,
and `uio_in` reads the resolved line, so all zero-delay benches stay unchanged.
Since issue #304, the same model supports optional per-pin transport delays
(`rise_time_ns` on passive pull-up release and `fall_time_ns` on active
pull-low, with inertial glitch rejection after settled-value contention),
exercised on RTL by `uio-pad-model` and swept across all six committed I2C
images in `i2c-rise-time` (separate from the transistor-level `ngspice-47` pad
transients in `docs/data/spice_pad_audit.json`).

## 3. Claim matrix

Records are the live ones on `main` at `a9ac6940`. "Repro" is the exact command from
the record's *Run configuration*; the one-line cold start for the RTL benches is
`scripts/run-rtl-benches.sh` after `./scripts/setup-env.sh`. The index of every
command, bench and pinned tool is
[`manifests/evidence/testbenches.txt`](../../manifests/evidence/testbenches.txt).

### 3.1 Instruction set and timing contract

| Claim | Oracle | Level / flow | Record | Repro | Limits |
|---|---|---|---|---|---|
| All 16 opcodes and the DR 0012 control space match the ISS on every edge of 400 seeded programs (32,471 edges); counted coverage gate met | `reference_models/isa.py` | RTL, Icarus | [isa-lockstep 20261011-182004](../../verification/records/isa-lockstep/records/20261011-182004-080e6be.md) <!-- superseded-ok: the record live at the main this page reviews; re-minted for issue #271 when DR 0001 gained dated notes -->: PASS 4/4 | `klt functional-verification verification/request-isa-lockstep.json --format json` | Programs run from program memory after a serial load; boot-ROM fetch is not in scope. Reads RTL hierarchy, so no gate-level lockstep. The four details DR 0001 leaves open are ruled by DR 0016, which is **Proposed**. |
| ISS lockstep catches single-defect cores | Ten mutant cores (`isa_lockstep_mutants.py`) | RTL | same record | `python3 verification/isa_lockstep_mutants.py --out <dir>` | The mutant list is the record's; a defect outside it is not claimed. |
| Control space: reset values, readback, reserved indices, fixed stalls, I2C images use `UIO_OD` open-drain | Bench plus mutants | RTL | [control-space 20261211-204829](../../verification/records/control-space/records/20261211-204829-8902fe6.md): PASS 10/10 | `klt functional-verification verification/request-control-space.json --format json`; `python3 verification/control_space_mutants.py --out <dir>` | Zero-delay; gate-level copy in 3.5. |
| `no_data_dependent_latency` holds on the shipped core, from either instruction source | Independent SVA monitor over DR 0001's latency table | **Formal**, unbounded for the harness model (ABC `scorr; pdr -a`, 8/8 assertions proved), cross-checked by BMC depth 30 | [no-data-dependent-latency 20261013-003554](../../verification/records/no-data-dependent-latency/records/20261013-003554-0a242d7.md): PASS, 14 covers reached, the three real-core mutants disproved by the same PDR flow (supersedes the bounded-only [20261010-160900](../../verification/records/no-data-dependent-latency/records/20261010-160900-9d62f29.md) <!-- superseded-ok: the bounded-only record this one supersedes, cited as history -->) | `./verification/formal/run-no-data-dependent-latency.sh <dir>`; `verification/formal/test-mutant-gate.sh` | **Unbounded only for the harness model**: a free 8-word program table and an 8-word ROM table, with `serial_loaded` a constant per trace; the serial-load shift-in is not modelled. z3 k-induction still does not close (informational). This record postdates the review date above (issue #293). |
| `pin_write_latency`: an `OUT` is visible one cycle later, never earlier, nothing else moves an output | Independent shadow-ISA monitor | **Formal**, ABC `scorr`+`pdr` | [pin-write-latency 20261010-161000](../../verification/records/pin-write-latency/records/20261010-161000-9d62f29.md): 6/6 (EDGE) and 8/8 (FINE) proved; 15 of 15 mutants rejected | `./verification/formal/run-pin-write-latency.sh <dir>` | **Unbounded only within the harness model**, and resting on one engine; the scorr-independent bounded cross-check reached only 9 cycles (EDGE) and 14 samples (FINE). Serial shift-in is not modelled. |

### 3.2 Protocol firmware, directed benches

Each bench loads a committed program over the real serial load pins, runs it on
`tt_um_2amlogic_protocol_emulator`, and hands the captured pin waveform to an
independent model.

| Claim | Oracle | Record | Repro | Limits |
|---|---|---|---|---|
| UART TX (three rates) | `reference_models/uart.py` | [firmware-uart 20261211-212437](../../verification/records/firmware-uart/records/20261211-212437-8902fe6.md): PASS 3/3 | `klt functional-verification verification/request-firmware-uart.json --format json` | Cycles, not baud: the clock is unconfirmed (row 4). |
| UART RX (50 / 434 / 5,208 cycles per bit) on `ui_in[1]`, bounded jitter and ±2 % rate error, cycle-exact sample spacing; `ui_in[0]` has no effect | The model's encoder/decoder | [firmware-uart-rx 20261211-212438](../../verification/records/firmware-uart-rx/records/20261211-212438-8902fe6.md): PASS 11/11 (adds the 434-cycle `uart_tx_115200` transmitter, issue #281) | `... request-firmware-uart-rx.json ...` | RTL, cycles not baud. |
| SPI modes 0-3, CS/MOSI/SCLK on `uio[0]/[1]/[3]`, MISO `uio[2]` | `reference_models/spi.py` | [firmware-spi 20261211-225824](../../verification/records/firmware-spi/records/20261211-225824-29399d1.md): PASS 5/5 -- MOSI setup and hold graded at every sampling edge of both bursts in all four modes, minimum half the SCLK period (issues #675, #679); CPHA=1 functional-burst MISO-delay margin: [firmware-spi 20261211-225828](../../verification/records/firmware-spi/records/20261211-225828-29399d1.md): PASS 2/2 | `... request-firmware-spi.json ...` | Pad model is logical, zero-delay. |
| I2C Standard and Fast, write; write / repeated START / read with clock stretching | `reference_models/i2c.py` (checks against NXP UM10204 AC limits) | [firmware-i2c 20261211-225439](../../verification/records/firmware-i2c/records/20261211-225439-29399d1.md): PASS 4/4; [Sr/stretch 20261211-225451](../../verification/records/firmware-i2c/records/20261211-225451-29399d1.md): PASS 5/5 | `... request-firmware-i2c.json ...`, `... request-firmware-i2c-sr.json ...` | Runs through the design's own `uio_oe` (issue #136). Standard mode uses 500 cycles per ordinary data/ACK clock (258 low / 242 high; 10 us, i.e. 100 kHz at a *nominal* 50 MHz, arithmetic only) so the UM10204 100 kHz f_SCL maximum is bounded by the model; ruled `enforce_500` on #125, 2026-10-10. Fast is 125 cycles (70 low / 55 high, #272). |
| Reference models are sound on their own, including a 2.5 %-slow UART negative control and frame-pitch grading | Self-validation with random stimulus | [protocol-reference-models 20261127-071837](../../verification/records/protocol-reference-models/records/20261127-071837-c9ac5e0.md): PASS 13/13 | `... request-protocol-models.json ...` | UART model documents an isolated-frame blind spot, asserted by a test. |
| Pad model resolves the real `uio_oe`/`uio_out`, exercises per-pin `rise_time_ns`/`fall_time_ns` slew and inertial glitch rejection on RTL (#304); five pad-path RTL defects are caught by both I2C benches | `verification/uio_pads.py` + `test_uio_pad_resolution.py` + `test_uio_pads_slew.py` | [uio-pad-model 20261212-022834](../../verification/records/uio-pad-model/records/20261212-022834-fd7fd16.md): 7/7, 4/4, 5/5 | `... request-uio-pads.json ...`; `python3 verification/uio_pad_mutants.py --out <dir>` | Zero-delay by default; finite-slew mode is a linear transport delay (not an analog RC circuit). |
| I2C pull-up rise-time sweep across all six committed images (`i2c_fast` 70/55, `i2c_std` 258/242, `i2c_*_sr`, `i2c_*_sr_poll`) at `t_r = 0, 120 ns` and UM10204 max (`300 ns` Fast, `1000 ns` Std) | `reference_models/i2c.py` (binary single-edge) + `i2c_rise_time.py` (UM10204 `0.3/0.7 V_DD` thresholds + `t_SU;DAT`) | [i2c-rise-time 20261212-034823](../../verification/records/i2c-rise-time/records/20261212-034823-f3337f9.md): PASS 4/4 (54 sweep runs + negative controls, RTL simulation only) | `klt functional-verification verification/request-firmware-i2c-rise-time.json --format json`; `python3 verification/test_i2c_rise_time.py` | **RTL simulation only** (no synthesis, gate-level or SDF flow; nominal 20 ns clock). `i2c_fast` (70/55) and both `*_sr_poll` images pass both graders at the tested rise-time points (0 and 120 ns in both modes, 300 ns in Fast-mode, and 1000 ns in Standard-mode) with equal SCL/SDA rise delays and zero fall delay. The Fast write control measured 1280 ns SCL low against a 1300 ns minimum with 120 ns rise and fall delays. **Findings filed as #821** (no spec relaxed): fixed-count `i2c_fast_sr` fails `t_SU;STA` (`-120 / -300 ns` at `120 / 300 ns`), `i2c_std` fails `0.7->0.3 V_DD` `t_SU;STO` (`-20 / -900 ns`) and `t_HIGH` (`-160 ns` at `1000 ns`), and `i2c_std_sr` fails `t_SU;STA`, `t_SU;STO` and `t_HIGH`. Gate-level/SDF rise-time extension is a follow-on (#304 dated note 2026-12-12). |

### 3.3 Constrained-random regression

| Claim | Oracle | Record | Repro | Limits |
|---|---|---|---|---|
| One recorded seed, `20261009`: 20 generated programs per family for UART TX, SPI, I2C write, I2C write/Sr/read with seeded stretching, and UART RX, each assembled with the DR 0003 assembler and graded by the independent models | `reference_models/{uart,spi,i2c}.py` | [random-regression 20261211-230540](../../verification/records/random-regression/records/20261211-230540-29399d1.md): PASS 10/10 (collapsed single live record superseding all 24 prior leaves) | `klt functional-verification verification/request-random-regression.json --format json` | RTL only. **Not run on gates or with SDF.** 20 cases per family is the shared-host default; `RANDOM_REGRESSION_CASES=<n>` appends more. |

The collapsed live record cites the seeded run over the current RTL and firmware templates. Its artifact manifest links the verification envelope, test results and a replay archive containing the generated programs, verdicts and coverage bins.

**Deterministic seed replay.** `RECORDED_SEED` is mirrored into the request's
`random_seed` and asserted equal by the first test. Each case draws from its own
RNG seeded by `seed:protocol:index`, so case *i* of a larger sweep is
byte-identical to case *i* of the default one. Every failure message leads
with `seed=<S> protocol=<p> index=<i>`, and
`python3 verification/firmware_templates.py --seed S --out DIR` regenerates the
failing `.asm` byte for byte.

### 3.4 Load, boot and reset

| Claim | Oracle | Record | Repro | Limits |
|---|---|---|---|---|
| Serial program-load path and loader pin sequence | CRC-16/XMODEM from `binascii`; loader generator tests | [firmware-loadseq 20261211-205437](../../verification/records/firmware-loadseq/records/20261211-205437-8902fe6.md): 6/6 and 3/3 | `... request-loadseq.json ...`, `... request-loadseq-top.json ...`; `python3 firmware/tools/test_loadseq.py` | The `PM_CRC` readout on `uo_out` (DR 0013 layer 1, #167 merged) is built and graded against `binascii.crc_hqx` by [load-integrity 20261211-212515](../../verification/records/load-integrity/records/20261211-212515-8902fe6.md): PASS 9/9, RTL (pin-only on gates in 3.5). |
| Boot ROM: with `MODE` low the core runs the ROM and never decodes program memory unless a boot program verified the image; warm start refuses signature `0x0000` | Independent ISA prediction of the idle state; ROM mutants | [boot-rom 20261211-204325](../../verification/records/boot-rom/records/20261211-204325-8902fe6.md): PASS 7/7, 13 of 13 mutants caught | `... request-boot-rom.json ...`; `python3 verification/boot_rom_mutants.py --out <dir>` | RTL. DR 0013 is Proposed. |
| SPI-flash boot reads one clean mode-0 `0x03` transaction, runs only a signed image, blank/zero/corrupt flash never reaches `RUN` | `reference_models/spi_flash.py` | [boot-spi 20261211-224803](../../verification/records/boot-spi/records/20261211-224803-29399d1.md): PASS 6/6, 12 of 12 mutants caught | `... request-boot-spi.json ...`; `python3 verification/boot_spi_mutants.py --out <dir>` | RTL. A model of one flash behaviour, not a part datasheet. |
| UART load at nominal rate and ±2 %, corrupted payloads, bad CRCs, a count whose complement does not match (#211) and a wrong magic never reach `RUN`; a loaded `uart_tx` program is graded by its own model | `uart_boot_host.py` | [boot-uart 20261211-213242](../../verification/records/boot-uart/records/20261211-213242-8902fe6.md): PASS 8/8, 8 of 8 ROM mutants caught (earlier frame: [20261010-132617](../../verification/records/boot-uart/records/20261010-132617-8372c57.md), 8/8, 7 of 7 <!-- superseded-ok: the pre-#211 frame, kept as history -->) | `... request-boot-uart.json ...`; `python3 verification/boot_uart_mutants.py --out <dir>` | Finding F8 and its residue: next row. |
| DR 0013 finding F8, resolved by #211: the frame carries `~(N-1)` after the count and the loader checks it before committing a word; F8's single count-bit flip and every other single-bit flip of the count and complement bytes are answered `15 00 00` and never reach `RUN`; the valid frame still loads and runs | The bench asserts rejection (before #211 it pinned the acceptance, [20261010-164351](../../verification/records/boot-uart/records/20261010-164351-57c5c8c.md) <!-- superseded-ok: the pre-#211 acceptance bench, cited as history -->) | [boot-uart count alias 20261211-213243](../../verification/records/boot-uart/records/20261211-213243-8902fe6.md): PASS 1/1; the `complement-check-removed` ROM mutant makes it fail | `klt functional-verification verification/request-boot-uart-count-alias.json --format json` | RTL only, not on gates. Residue: a corruption that changes count and complement consistently (two or more bit errors placed to match) and also aliases the CRC is not rejected. No spec was relaxed. |
| Reset and power-up (row 14 a, b, c) on the LibreLane 8x4 netlist: every flop's `RESET_B` is `rst_n` alone (264 flops; one SRAM macro unreset, justified); X and seeded random power-up states agree; reselect reproduces the first run | Reset-coverage listing; the same bench across seeds | [reset-power-up 20261211-230510](../../verification/records/reset-power-up/records/20261211-230510-29399d1.md): 5/5, every negative control failing as required | `PDK_ROOT=<pdk> ./flow/run-reset-power-up-gate-level.sh` | Zero-delay. The host's reload obligation after deselect is in `verification/README.md`. |

### 3.5 Gate level and post-route

| Claim | Oracle | Level / flow | Record | Repro | Limits |
|---|---|---|---|---|---|
| The directed firmware benches (UART TX 3, UART RX 11, SPI 5, I2C 4, I2C Sr 5), control space (10), boot ROM (7), SPI boot (6), primitives (11), UART boot (8, pin-only) and load integrity (9, pin-only) pass on the 8x4 routed netlist; each of the eleven modules fails on its own stuck-at fault (and the SPI/I2C modules on a `uio_oe[3]` stuck-at-0) | The same oracles as RTL | **Zero-delay**, LibreLane 8x4 netlist of gds run 48857420657 (`fa1aee61f`) | [firmware-gate-level 20261211-230520](../../verification/records/firmware-gate-level/records/20261211-230520-29399d1.md): 25 rows, `as_required` on every row | `PDK_ROOT=<pdk> ./flow/run-firmware-gate-level.sh --full --control-space --boot-rom --boot-spi --primitives --boot-uart --load-integrity` | `test_boot_uart` is pin-only on gates (white-box reads and two long runs are skipped). No SDF, no SRAM timing, no pad characterization. Not the constrained-random regression. |
| The core bench (12 pin-observing tests, 1 skipped) and the five-offset reset-release sweep (15/15) pass at all three corners with real post-route delay | Same bench file, drive/sample aligned to the SDC (`verification/sdf_alignment.py`) | **SDF-annotated**, LibreLane 8x4 netlist + SDF | [post-layout-sdf-regression 20261211-204000](../../verification/records/post-layout-sdf-regression/records/20261211-204000-8902fe6.md): 12 passed, 0 failed, 1 skipped at each corner; 15/15 reset-release offsets | `KLT_BIN=<klt> PDK_ROOT=<pdk> ./flow/run-post-layout-sdf.sh --from <download>`, where `<download>` is the `GDS_logs` and `tt_submission` artifacts of gds run 48857420657 | Section 5. The skipped test is white-box and is *skipped, not passed*. |
| UART TX (6 rates), UART RX (3 rates), SPI modes 0-3 and I2C write / repeated START / read / clock stretch (70/55 Fast-mode `t_LOW`) pass in all twelve (corner, protocol) cells with real post-route delay; the SPI timing negative control fails in 20/20 re-grades | `reference_models/{uart,spi,i2c}.py` through the SDF wrappers | **SDF-annotated**, LibreLane 8x4 netlist + SDF of gds run 48857420657 | [post-layout-sdf-regression 20261211-230530](../../verification/records/post-layout-sdf-regression/records/20261211-230530-29399d1.md): runner exit 0, twelve of twelve cells pass (UART TX 5/5 across 6 rates, UART RX 12/12 across 3 rates, SPI 5/5, I2C Sr 5/5) | `KLT_BIN=<klt> PDK_ROOT=<pdk> ./flow/run-post-layout-sdf.sh --suite protocols --from <download>` | Section 5. Boot programs, PS/2, WS2812 and the random regression have no SDF run. |

The `fa1aee61f` 8x4 + buffered-`A_DOUT` netlist is current for the design (gds run 48857420657,
`tiles: "8x4"`, DR 0026, and the #261 SRAM `A_DOUT` max-capacitance buffers): all
cited gate-level records and the runners' `NETLIST` defaults
(`flow/run-{firmware,ps2,reset-power-up,ws2812}-gate-level.sh`) name the same frozen copy
(`post-layout-sdf-regression/artifacts/20261211-204000-8902fe6/`).

### 3.6 Timing, area and signoff (numbers, by flow)

| Figure | Flow | Record |
|---|---|---|
| 20 ns (50 MHz) closes at all three corners, 0 setup and 0 hold violations. Worst setup +6.692 ns (`nom_slow_1p08V_125C`), worst hold +0.0892 ns (`nom_fast_1p32V_m40C`). Max-slew, max-cap and max-fanout violations: 0 at every corner. | **LibreLane**, post-route OpenSTA (8x4) | [librelane-corner-timing 20261211-203600](../../verification/records/librelane-corner-timing/records/20261211-203600-8902fe6.md) |
| Top: 2,474 instances, 34,700.1732 um^2 | **klt/Yosys** synthesis (typ corner deck, 20 ns recipe) | [synthesis-baseline 20261211-203510](../../verification/records/synthesis-baseline/records/20261211-203510-8902fe6.md) |
| Placed standard-cell area 55,459 um^2 (4,227 instances; 6.92 % of 8x4 core with SRAM); LibreLane's own synthesis step reports 3,425 cells, 45,582.98 um^2 | **LibreLane** (8x4) | the corner-timing record above |
| klt STA over the three macro-characterized corners (def mode over the flow-of-record 8x4 routed DEF + its shared single nominal-RC SPEF, propagated clock, timing-endpoint-complete 42-port SDC boundary constraints) | klt (OpenSTA) | [sta-corner-sweep 20261211-203700](../../verification/records/sta-corner-sweep/records/20261211-203700-8902fe6.md): setup and hold both close at 20 ns at all three — setup WNS +7.33700 / +10.83760 / +11.14480 ns, hold WNS +0.69239 / +0.32963 / +0.12683 ns (slow / typ / fast), 0 setup and 0 hold violating endpoints at each (implied Fmax 78.97 MHz internal at slow; 109.14 / 112.93 MHz at typ / fast are I/O-budget dependent on `ui_in[1]` → `uo_out[6]/[5]` under 4 ns I/O delays; `complete` covers timing endpoints, and electrical checks `max_transition` / `max_capacitance` pass with 0 violations while `set_max_fanout 16`, `set_clock_transition 0.15` and `set_timing_derate` are not applied by `klt sta`, and min/max-RC margins are unmeasured). Produced by `klt 0.10.0` over IHP-Open-PDK `e73adb404573` on 8x4 gds run 48857420657; LibreLane and klt agree on the 0-violation timing verdict. |

The two area numbers come from different synthesis tools and are reported side
by side; a mismatch is a finding, not a figure to choose between.

## 4. Formal scope, stated plainly

- **Which engine proves what.** `pin_write_latency`: ABC `scorr` + `pdr` proves
  the properties for the harness model without a depth bound. The
  `scorr`-independent bounded cross-check is shallow (9 cycles EDGE, 14
  samples FINE). So the *unbounded* claim rests on one engine and on the
  harness being faithful. `no_data_dependent_latency` is likewise proved
  without a depth bound for the harness model by ABC `scorr` + `pdr` (issue
  #293); BMC at depth 30 is its cross-check, and z3 k-induction on it still
  does not close (informational), which the record explains.
- **What the harness is.** A free 8-word program table behind a registered
  fetch (plus a free 8-word ROM table), a mode-pin phase model with a
  free-length load window, reset synchronised to the clock. It does not model
  the serial shift-in, and it does not model the real 256-word macro.
- **Property teeth.** Mutants of the real core are rejected, including a
  falling-edge variant that passes the once-per-cycle model and fails only the
  between-edge model, which is why a once-per-cycle result is not a claim about
  behaviour between edges.
- **I2C ACK window (row 12).** The property was pending at the October 11 review.
  The controller-write images now pass bounded checks (`verification/formal/run-i2c-ack-window.sh`)
  on both address outcomes through 3,660 Fast and 11,216 Standard frames, reaching
  12/12 covers per grade and rejecting/replaying all 38 mutant/leg runs
  (`verification/records/i2c-ack-window/`). The 70/55 Fast-mode write image
  is also verified at zero-delay gate level and under 3-corner SDF on the 8x4 netlist.

## 5. SDF-annotated run: what the annotation does and does not cover

From [`post-layout-sdf-regression 20261211-230530`](../../verification/records/post-layout-sdf-regression/records/20261211-230530-29399d1.md)
(8x4 + buffered-`A_DOUT` routed protocol suite) and the
header of `flow/run-post-layout-sdf.sh`:

- **SRAM timing is omitted.** The macro runs as a zero-delay `FUNCTIONAL`
  model; the runner removes its SDF `CELL` block. Its read timing is
  LibreLane STA evidence only.
- **Timing checks are not applied.** Icarus drops SDF `TIMINGCHECK` entries
  (`partial: true`), so the cell models' `$setuphold` checks run against
  their 0 ns placeholders.
- **The core bench, five reset-release offsets, and four protocol benches run.**
  UART TX (6 rates), UART RX (3 rates), SPI and I2C repeated-START firmware
  benches run on the 8x4 routed netlist with SDF delays at all three corners
  ([record](../../verification/records/post-layout-sdf-regression/records/20261211-230530-29399d1.md),
  #217 / #655 harness). The boot programs, PS/2, WS2812 and the
  constrained-random regression have no SDF run.
- **C-flag semantics** have no post-layout evidence: the white-box test is
  skipped.
- **Stimulus alignment.** Four offsets are recorded in `alignment_ps` across all
  protocol reports (#656): `clock_period` `20000 ps` (SDC `20 ns`), `drive_offset`
  `4000 ps` (`4 ns`, SDC `set_input_delay 4`), `sample_offset` `16000 ps` (`16 ns`,
  period minus SDC `set_output_delay 4`, external receiver SDC sample point used
  for pin-contract checks), and `observe_offset` `3000 ps` (`3 ns`, `drive_offset`
  minus `1000 ps`, where protocol benches and reactive peripherals read before
  driving at `4000 ps`). UART TX and UART RX timing are measured directly from
  raw `PinDelayMonitor(retain=True)` pin-transition timestamps in ps.
- **A tool workaround** (line-buffered simulator stdout, klayout-tools#2996) is
  disclosed in the record that introduced it
  ([20261010-205119-af36071](../../verification/records/post-layout-sdf-regression/records/20261010-205119-af36071.md) <!-- superseded-ok: the record that needed the workaround, cited as history -->),
  and changes nothing in the simulation.
- The grader still renders T1 item 7 unmet on a provenance-binding limit (see
  `manifests/README.md`), even though the regression passes.

## 6. Physical signoff and its limits

- The Tiny Tapeout `gds` workflow (LibreLane) is the flow of record for the
  submitted GDS (DR 0002). All four jobs (`gds`, `precheck`, `gl_test`,
  `viewer`) were green on the final top's run 38136727636 at `6dd0e9d` (a
  run of the PR branch that became PR #260), as cited by the records above.
  `main`'s own `gds` runs since PR #260 merged build the same design files
  and are green too, for example run 38166393534 at `cd47c724`. D1 stays Partial until that run is linked as
  the run of record from the tracker's D1 row and the root `README.md`.
- The klt DRC is `violations` on that GDS at klt `0.8.0`: 4,484 findings, all inside the foundry SRAM macro (`nwell.enclosing.pactiv.1` 4,352, `nwell.space.2` 132), none in the logic or routing. They are NEW rules in the `0.8.0` deck (the earlier pin's deck graded `clean` on the same bytes). This document does not waive them; whether macro-internal findings count against T1 item 3 is open. The klt-flow LVS check against the
  klt/Yosys reference is `unmet / check_failed`: since klayout-tools#2941
  closed, the converter accepts the reference and the compare runs, and it
  returns `mismatch` (90 layout errors on the 8x4 netlist), because that reference
  is the pre-place-and-route netlist and the layout is routed; the
  compare against the run's own post-route netlist is `match`
  ([librelane-gds-signoff-check 20261211-203500](../../verification/records/librelane-gds-signoff-check/records/20261211-203500-8902fe6.md)).
- The T1 verdict of record is `tier: null`, **5 of 11 items met** (items 1, 2, 7, 9, 10) and **1 `not_applicable`**, graded by klt `0.10.0`
  (the latest [`signoff-baseline`](../../verification/records/signoff-baseline/records/) record, the one
  `scripts/signoff-report.sh --check-latest` verifies).
  Item 3 moved from met to unmet at the klt `0.8.0` deck (`klt-pin: historical`) and has not moved back; item 7
  moved to met at klt `0.9.0` because the grader gained a way to verify its citation's bytes
  (klayout-tools#4893), not because new evidence was produced — see that record's Result.
  Item 6 is `not_applicable` under the hash-bound statement for ratified rows 1–12 (#348).
- The template's `gl_test` job checks results with `! grep failure results.xml`
  on the `ihp-cmos5l` branch, which would not match an `<error>` element. The
  repository-owned gate (#215, #216; `scripts/check_test_results.py
  test/results.xml`) runs in that job after `gl_sim` and passed on the runs
  cited above — first on run 38083802720, then on the final run 38136727636 —
  closing tracker risk R2's caveat (b); see the tracker's 2026-10-11 R2
  update.

## What this does not show

- No measured silicon, no electrical pad characterization, no measured
  wall-clock baud. Cycle counts are exact; baud and frequency are arithmetic at
  a *nominal* 50 MHz that target-spec row 4 does not confirm.
- The constrained-random regression is RTL-only. Gate-level and SDF runs use
  the directed benches.
- Only three firmware benches (UART TX, SPI, I2C repeated START) have an
  SDF-annotated run; the boot programs, UART RX, PS/2, WS2812 and the
  constrained-random regression do not, and the SRAM macro is simulated
  without its timing.
- Both formal properties are unbounded only for their harness models
  (section 4). Neither covers a protocol.
- The UART load rejects every single-bit flip of the count and its
  complement (F8, resolved by #211, closed), but a coordinated corruption
  that changes count and complement consistently and also aliases the CRC is
  not rejected (section 3.4). The zero-filler recovery behaviour (F6) is an
  exact consequence of the CRC, documented in DR 0013.
- Row 14 is graded **unmet** in `spec/target-spec.md`; its dated notes pre-date
  the gate-level reset bench. The records show (a), (b) and the reselect cycle
  passing on the routed netlist, but this document does not upgrade the row.
- Standard-mode I2C runs at 500 cycles per data/ACK clock (#125, ruled `enforce_500`); the kHz figure is arithmetic at an unconfirmed 50 MHz.
- **I2C pull-up rise-time sweep (2026-12-12, #304):** [i2c-rise-time 20261212-034823](../../verification/records/i2c-rise-time/records/20261212-034823-f3337f9.md) uses linear transport delays in RTL simulation. `i2c_fast` (70/55) and both `*_sr_poll` images pass at the tested rise-time points (0 and 120 ns in both modes, 300 ns in Fast-mode, and 1000 ns in Standard-mode) with equal SCL/SDA rise delays and zero fall delay. The Fast write control measured 1280 ns SCL low against a 1300 ns minimum with 120 ns rise and fall delays. Fixed-count `i2c_fast_sr`, `i2c_std` and `i2c_std_sr` exhibit margin shortfalls tracked in #821.
- Row 13 (D6) has firmware and evidence, but the row is still **Proposed and
  unmet** in `spec/target-spec.md`. Primary column, WS2812 ([`row13-ws2812.md`](row13-ws2812.md)) passes an independent WS2812B
  model at RTL ([firmware-ws2812 20261211-212454](../../verification/records/firmware-ws2812/records/20261211-212454-8902fe6.md): 6/6)
  and on the LibreLane 8x4 netlist, zero-delay
  ([firmware-ws2812-gate-level 20261211-204105](../../verification/records/firmware-ws2812-gate-level/records/20261211-204105-8902fe6.md): 6/6, wait-counter stuck-at fails 5 of 6).
  There is no SDF run of it, no board and no video. Stretch column, a PS/2
  device on two open-drain lines (#235, closed; [`row13-ps2.md`](row13-ps2.md)),
  passes an independent host model at RTL
  ([firmware-ps2 20261211-225736](../../verification/records/firmware-ps2/records/20261211-225736-29399d1.md): 18/18)
  and on the LibreLane 8x4 netlist, zero-delay
  ([firmware-ps2-gate-level 20261211-230500](../../verification/records/firmware-ps2-gate-level/records/20261211-230500-29399d1.md));
  the pad model has zero delay, and there is no SDF run and no board.
- Target-spec row 2's stretch protocols (low-speed USB, 10BASE-T; DR 0015)
  are not designed or tested. This is separate from row 13's stretch column
  above.
- Ratification binds targets, not results: rows 1-12 and DRs 0001-0004 are
  Ratified (PR #242, DR 0009). Against those targets, rows 1, 3, 4, 6, 7,
  10, 11 and 12 are still graded unmet, row 8 partially realized, row 9 on
  track and row 5 met at the stub level (the State column of
  `spec/target-spec.md` is the source). Rows 13 and 14 and DRs 0005,
  0007, 0008, 0010-0018 and 0020 are Proposed. The two keys are agent skills
  under separate forge identities, both dispatched by one coordinating
  session (DR 0009's recorded limit on independence); no independent human
  engineering review has taken place.
- The macro-backed klt die-area run is at placement stage only (#389). For STA, klt (OpenSTA)
  `0.10.0` has measured the 8x4 + buffered-`A_DOUT` design both as a pre-CTS, pre-route netlist estimate
  (hold failing at all three macro-characterized corners) and, since issue #522,
  post-route: `klt sta` def mode over the flow-of-record 8x4 routed DEF with the
  run's single extracted nominal-RC SPEF, a propagated clock and the run's own
  final-SDC boundary constraints (timing-endpoint `complete` across all 42 ports; electrical rules
  such as `set_max_fanout 16`, `set_clock_transition 0.15` and `set_timing_derate` are not applied by `klt sta`, and min/max-RC
  parasitic corners are unmeasured). Setup and hold both close at 20 ns at all
  three macro-characterized corners (typical/fast implied Fmax 109.14 / 112.93 MHz
  bind on the `ui_in[1]` → `uo_out[6]/[5]` I/O budget). The run stamps the PDK
  commit (`e73adb404573`). LibreLane supplies the timing of record; the two OpenSTA
  runs over the same routed DEF and nominal SPEF agree on the 0-violation timing
  verdict, and section 3.6 records the residual numeric offset (the SDC derates
  and clock transition omitted by `klt sta`'s request schema, klayout-tools #7025 → #7014/#7015;
  adoption tracked in #556) rather than a hold
  disagreement. [klt STA record](../../verification/records/sta-corner-sweep/records/20261211-203700-8902fe6.md)

## Spec grades are unchanged

This document cites evidence; it does not regrade. In particular
`spec/target-spec.md` rows 1, 3, 4, 8 and 14 are still worded **unmet** or
**partially realized** there, and some of that wording predates the records
(`testbenches.txt` notes the same for rows 3 and 14). Updating spec wording is a
spec change and goes through a decision record.

## Reproducing

```bash
./scripts/setup-env.sh                  # klt at the layout/toolchain.json pin, cocotb 2.1.0
scripts/run-rtl-benches.sh              # every PDK-free RTL bench
python3 verification/check_records.py   # append-only + hash-freshness lint of all records
npm run lint                            # the full set of record and inventory checks
scripts/signoff-report.sh --check-latest
```

PDK legs take `PDK_ROOT` at IHP-Open-PDK `2bbec755dc67`; the formal legs need
the OSS CAD Suite release pinned in `.github/workflows/ci.yml`. The SDF and
LibreLane legs start from a `gds` run's artifacts (`gh run download`). The
multi-corner and Monte Carlo SPICE grids that fleet hosts must not run locally
do not occur in this document's evidence: nothing here is a SPICE result.

## Outstanding work

- Re-link the final `gds` run (D1).
- SDF-annotated runs for the boot programs, UART RX, PS/2, WS2812 and the
  constrained-random regression (UART TX, SPI and I2C repeated START have
  them; #217 closed 2026-10-11).
- Run the constrained-random regression at gate level.
- Row 13: an SDF-annotated run of the WS2812 and PS/2 benches, a board, and a
  video. Both columns have firmware and evidence; the row stays Proposed and
  unmet.
- Ratification of what the 2026-10-11 act left unbound: rows 13 and 14, and
  DRs 0005, 0007, 0008, 0010-0018 and 0020, which are Proposed (DR 0012, 0013, 0016
  and 0017 define parts of the ISA and its load path).
- `spec/verification-plan.md` still says "None of the artifacts described below
  exist yet"; its dated notes are the history, and this document is the
  current reading of them.
