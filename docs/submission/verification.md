# How this design was verified

## S.6 design

The [new recorders and timer](architecture.md#capturing-a-stream-while-another-engine-reads-it)
sit outside the four processor cores. We verified S.6 in RTL, formal proof,
post-route gate-level and 3-corner SDF simulation, and on two Icepi Zero boards
on 29–30 December 2026.

| Check | Observation |
|---|---|
| [Independent capture and timer bench](../../verification/records/s6-dr0039/records/20261229-231506-a45fe0b.md) | Seven tests passed. The bench compares pin history with recorded values and timestamps, including dense inputs and a delayed output loop. |
| [Extension and firmware bench](../../verification/test_s6_dr0039_extensions.py) | Twelve tests passed. They cover pointer wrap, recording during reads, mid-record stops, mask changes and the last timer tick. The [firmware replay](../../verification/s6_firmware_replay.py) compared outputs, output enables and engine run masks on 99,005 clocks across 29 scenarios. |
| [Package pins](../../verification/test_s6_pins.py) | The loopback returned all six timestamps with one, two and three clocks of input delay. WATCH accepted a reply on the last tick. A reply one tick later gave a timeout. Both tests passed on RTL and a local KLT/Yosys zero-delay gate netlist. |
| [Icepi Zero build](../../fpga/icepi_zero/build_metrics.json) | The complete design used 24 block RAMs with zero inferred latches. ECP5 static timing gave 50.546 MHz at the board's 50 MHz constraint. |
| [Serial bridge loopback](../../fpga/icepi_zero/README.md#test-both-recorders-through-the-fpga-bridge) | In Icarus, both recorders returned three samples. The simulated B minus A falling-edge intervals were +8, −16 and 0 clocks. Substituting a timestamp from the other recorder failed the check even with a valid program CRC. |
| [Two FPGA boards](../../verification/records/fpga-s6-recorders/records/20261230-182504-eaca8b6.md) | Each Icepi Zero drove and read back its own two pins at 50 MHz. All 40 runs (20 per board) returned 173/181, 229/213 and 5/5 modulo 256. The grader rejected the program that reported A’s time in place of B’s on both boards. |
| [CAN handshake](../../verification/records/fpga-can-handshake/records/20261231-030530-373e658.md) | Two Icepi Zero boards ran on independent 50 MHz clocks. The receiver acknowledged all 516 copies of one frame. With the receiver in reset, the sender saw no acknowledgment in 516 trials. The boards used jumpers without transceivers. |

The live FPGA measurements use the final S.6 bitstream (`58905641…`) with the
corrected link receiver (`lane_link.v`). In the 6,000-switch test, Board B named
all 6,000 switches with zero wrong names, 329 link errors and 231 failed reply
checks out of 13,216,889 ([record](../../verification/records/fpga-follow-demo/records/20261230-190006-e60d64a.md)).

The [boot test](../../verification/test_firmware_end_to_end.py) includes
a noise pattern that the classifier mistakes for CAN. It selects the CAN
program and drives W1. When connecting to unknown sources, isolate the
output pins. A classification result alone cannot make a bus safe to drive.

The [RTL regression](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/commit/a45fe0b97)
contains 143 records that share 63 distinct Icarus reports. All 358 tests
passed. We counted each report once. These runs cover the test cases listed
in the reports. Some records also describe earlier timing, board or fault
injection experiments. Those results belong to the builds that ran them.

[Regrade the two boards offline](../../fpga/icepi_zero/check_s6_record.py)
with `python3 fpga/icepi_zero/check_s6_record.py`. It expands the saved
traces, checks the loaded programs and compares the six timestamps with
the output enables. It ignores the saved verdicts.

[Run the firmware and RTL checks](../../firmware/examples/s6/README.md#run-the-checks).
An overflow flag warns that a timestamp may be late or a pulse may be
missing. A writer can also lap a reader without that flag. The numbers
above do not establish S.6 silicon timing or error-free capture outside
the stated spacing and ring capacity.

## Protocol tests by revision

Both revisions use the [same four processor cores](architecture.md) with
1,024 program words each. [S.5](../../spec/decision-records/0037-program-pages-shared-buffer-and-cycle-counter.md)
has one shared buffer. S.6 adds a second buffer, two recorders and a
response timer. The S.6 RTL tests cover the
[classifier](../../verification/records/classifier-chip-exam/records/20261229-231835-8777d4a.md)
and [UART replay](../../verification/records/firmware-classifier-replay-uart/records/20261230-162548-7ca6295.md).
Both exams were repeated on S.6 and gave the same answers as on S.5. Each board and layout record identifies its build.

### Follow a word across two boards

The probe on one Icepi Zero wrote `0xCAFEBABE` to address `0x20000004`
on another. The target stored the word in its shared buffer. A posted
SWD read followed by a read of `RDBUFF` returned the original word.
Both boards ran our design over a three-wire link. The SWD clock was
156.25 kHz for this test.

| Evidence | What was checked |
|---|---|
| [S.6 SWD target in RTL](../../verification/records/firmware-swd-target/records/20261230-155018-3a79f60.md) | Five tests passed on a 1,009-word image, linked across four pages and loaded through the serial pins. |
| [Two Icepi Zero boards, S.6](../../verification/records/fpga-twoboard-host-txn/records/20261230-213000-4f54cc5.md) | Four I²C and eight SWD cases passed, including clock stretching, WAIT and FAULT. A decoder reconstructed requests, replies and data from the pins. All 37 damaged traces failed as intended. |
| [Single board and logic analyzer, S.6](../../verification/records/fpga-16-protocol-saleae/records/20261231-161727-b93efb21e.md) | At 50 MHz all 16 internal traces passed their checks. Eight external Saleae captures passed at 100 MS/s. The NEC infrared capture filled the internal trace memory after 30 of 32 bits. The external analyzer captured all 32. Regrading includes 92 damaged or mismatched traces, all rejected. |
| [S.6 classifier at the RTL pins](../../verification/records/classifier-chip-exam/records/20261229-231835-8777d4a.md) | It named 92.33% of 3,000 signals from five protocols, 82.9% of 2,000 UART messages sent without pauses, and 97.5% of 1,200 CAN and WS2812 devices that repeat themselves. It assigned a wrong name to 13 of 4,200 inputs including noise, to 11 of the 2,000 messages and to 1 of the 1,200 devices. Median recognition time on the five protocols was 157 µs. Within the mixture UART scored 83.3% and CAN scored 84.2%. These are the third set of tables. The first failed on UART without pauses. The second passed its simulated exams and then missed most CAN and WS2812 signals on real boards. This test asks the chip to identify traffic, a different task from generating the 16 protocols above. |
| [S.6 UART replay from the first byte](../../verification/records/firmware-classifier-replay-uart/records/20261230-162548-7ca6295.md) | Once the classifier names a UART signal, a fourth engine reads the message back from the shared buffer. In two exams of 400 signals each, 431 came back complete and none came back with a wrong byte. The other 369 ended in an explicit LOST status with no wrong byte before it (239), or were not named UART (130). RTL simulation, undamaged 8N1 and 8N2 signals. A glitch longer than 15 clock cycles inside a bit can still produce a wrong byte. Long messages without pauses stay complete up to 115,200 baud. |
| [Classifier on two FPGA boards, S.6](../../verification/records/fpga-chip-classifier/records/20261230-182504-eaca8b6.md) | Re-run on the final S.6 image with full reply checksums retained: Board B named 4,422 of 4,560 UART, CAN, I²C and SPI signals with 0 wrong names, and all 800 WS2812 signals within 79 to 110% of the nominal bit time. Of 1,600 UART signals without pauses it named 1,169 and gave 0 a wrong name. S.5 named 4,442 and 1,168 of the same signals. The senders are our own firmware, and we used them when choosing the tables' settings. This is an FPGA result, not silicon. |

The FPGA tests establish behavior between our own implementations.
Interoperability with third-party targets and fabricated chips remains
untested.

### Physical implementation

[Tiny Tapeout run 52719069817](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/52719069817)
at `3df15dc0b` passed GDS generation, hosted precheck and gate-level testing. The viewer
job was skipped on the feature branch. The 8×4 layout uses 21,801 standard
cells and seven macros at 66.5% core utilization. Six macros are `1024x16` memories.
The seventh holds the [compact corner owl and wordmark](../../art/README.md).
The flow reports zero routing, antenna, LVS and power-grid violations.

| Post-route static timing | Worst setup, slow | Worst hold, fast |
|---|---:|---:|
| [50 MHz default](../../verification/records/librelane-corner-timing/records/20261230-182115-be9d350.md) | +3.8737 ns | +0.1524 ns |
| [60 MHz layout constraint](../../verification/records/librelane-corner-timing/records/20261230-182110-be9d350.md) | +0.5404 ns | +0.1524 ns |

All three corners meet setup and hold. Engine 0's program SRAM drives
the critical path. The [reset checks](../../verification/records/librelane-corner-timing/records/20261230-182111-be9d350.md)
assume synchronous `rst_n` release. The [independent klt sweep](../../verification/records/sta-corner-sweep/records/20261230-182113-be9d350.md)
also closes at 60 MHz. Its +1.43056 ns slow setup slack omits LibreLane's
5% derates and clock transition constraint. Use the smaller LibreLane margin.

With default activity at the typical corner and 60 MHz, [OpenROAD](../../verification/records/librelane-pdn-bridge/records/20261230-182112-be9d350.md)
estimates 16.4 mW, a 27.8 mV worst supply drop and a 30.5 mV worst ground
rise. The timing and power figures are pre-silicon estimates.

**Delay-annotated simulation.** With the layout's extracted delays at 50 MHz,
the chip starts from power-up, hears a CAN node it was not told about, loads the
CAN program from flash and acknowledges the frame. With UART traffic it loads
the UART program instead. All six cases pass at all three corners
([end to end](../../verification/records/post-layout-sdf-regression/records/20261230-182246-be9d350.md)).
The [core and reset benches](../../verification/records/post-layout-sdf-regression/records/20261230-182240-be9d350.md)
and the [UART, SPI and I²C benches](../../verification/records/post-layout-sdf-regression/records/20270101-090931-31c84da.md)
pass there too. An earlier CAN run failed because the simulated SRAM had no
output delay. The SRAM outputs now use their delays from the layout. The
simulator applies no setup or hold checks; the static timing above does.

### Reproduce the checks

From the repository root, run `python3 scripts/check_architecture.py` for
the instruction and register tables and `scripts/run-rtl-benches.sh` for
RTL. [FPGA instructions](../../fpga/icepi_zero/README.md) describe the
board setup. The linked capture records give the regrading commands,
input hashes and raw traces. The [formal guide](../formal-verification.md)
describes dependencies for `python3 formal/verify_spine.py`. Check each
proof's revision before applying a result to a different netlist.

## Earlier evidence for the 256-word design

The rest of this report documents Release `S.3` and its dated follow-ups.
Its netlist, clock margins, image counts and delay-annotated simulations
belong to the earlier design. The submitted design is covered above. For updated RTL records by protocol, see
[the firmware table](../info.md#protocols-as-firmware).

### Earlier classifier test on real captures

The [earlier test record](../../verification/records/classifier-contest/records/20261228-224547-46eac0b.md) <!-- superseded-ok: this version includes the 76 real captures absent from the later report -->
includes 76 held-out logic analyzer captures from `sigrokproject/sigrok-dumps`
at `0ad13477`. This table preserves that comparison. The [regenerated
contest report](classifier-contest.md) uses the newer 1,400-trace test
record. Neither classifier met the original qualification criteria.

| Real-capture slice (`sigrok-dumps` `final_exam`) | Captures | `classify_rules.asm` (correct / unknown / wrong) | `classify_learned.asm` (correct / unknown / wrong) |
|---|---:|---|---|
| `uart` | 20 | 8/20 (40.0%) correct, 12 unknown, 0 wrong | 2/20 (10.0%) correct, 18 unknown, 0 wrong |
| `can` (count only) | 6 | 0 correct, 6 unknown, 0 wrong (of 6) | 0 correct, 6 unknown, 0 wrong (of 6) |
| `i2c` | 31 | 30/31 (96.8%) correct, 1 unknown, 0 wrong | 6/31 (19.4%) correct, 25 unknown, 0 wrong |
| `spi` | 7 | 0/7 (0.0%) correct, 6 unknown, 1 wrong | 1/7 (14.3%) correct, 6 unknown, 0 wrong |
| `ws2812` (count only) | 1 | 1 correct, 0 unknown, 0 wrong (of 1) | 1 correct, 0 unknown, 0 wrong (of 1) |
| `unknown` (IR, USB, 1-Wire) | 11 | 8/11 abstained, 3 false ID | 9/11 abstained, 2 false ID |
| **All held-back real captures** | **76** | **39/65 known named, 4/76 wrong**, unconditioned med 90.66 µs (`S_both` med 165.68 µs, `n=7`) | **10/65 known named, 2/76 wrong**, unconditioned med 189.08 µs (`S_both` med 175.42 µs, `n=7`) |

### Scope of the earlier release

First written before ratification (issue #214) and refreshed through all four two-key
(`RATIFY-KEY`) ratification acts: PR #242 ([DR 0009](../../spec/decision-records/0009-two-key-ratification-act.md)),
PR #483 ([DR 0026](../../spec/decision-records/0026-adopt-8x4-allocation.md)),
PR #826 ([DR 0027](../../spec/decision-records/0027-multi-engine-8x4-architecture.md)),
and Release `S.3` ([DR 0028](../../spec/decision-records/0028-second-two-key-ratification-act.md)).
Deliverable D4 of [`docs/submission/README.md`](README.md).

- **Reviewed:** `8×4` 4-engine + `tt_2am_owl_emblem` submission candidate
  (`IHP-Open-PDK e73adb4045731ddec21634146d536380057f6a26`, `ttihp27a`, LibreLane
  `3.1.0rc1`, `gds` run [`48902157729`](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/48902157729)).
  Companion deep-dive reports cover the 8-layer formal spine
  ([`docs/formal-verification.md`](../formal-verification.md)), the 6-track
  3-corner 4-state SDF + transistor-level `ngspice` pad assurance suite
  ([`docs/silicon-assurance-audit.md`](../silicon-assurance-audit.md)), the
  board-level Digital Twin HIL ([`docs/digital-twin-hil.md`](../digital-twin-hil.md)),
  and the 50 MHz Lattice ECP5 FPGA hardware twin
  ([`fpga/icepi_zero/README.md`](../../fpga/icepi_zero/README.md)).
- **Frozen & fully ratified.** The submission ISA is frozen mechanically by
  ratified [DR 0017](../../spec/decision-records/0017-submission-isa-freeze.md)
  (`spec/isa-freeze.json`, enforced in CI by `scripts/check_isa_freeze.py`),
  with `rtl/protocol_core.v` byte-identical to its freeze hash (`d4bab243a80a…`).
  All **14 rows** of [`spec/target-spec.md`](../../spec/target-spec.md) and all
  **23 active decision records** (`DRs 0001–0005, 0007–0008, 0010, 0012–0018,
  0020–0027`) are **Ratified** (only pure-firmware baseline worksheet DR 0011
  stays `Proposed`, explicitly deferred past `2027-01-18`).
- **Governance.** Ratifying a row binds it as a target; it never marks a row
  met by fiat ([`spec/gap-to-submission.md`](../../spec/gap-to-submission.md)).
  No spec row was relaxed to obtain a passing result.
- **No fabricated silicon yet.** Shuttle tape-out is March 2027 (`ttihp27a`).
  Every figure below is a simulation, a mechanized/hardware formal proof, a
  transistor-level SPICE transient audit, an FPGA hardware twin measurement, or
  a physical STA/DRC/LVS/IR-drop sign-off report.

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
| Netlist level | The same benches on the LibreLane routed netlist | The same oracles; zero-delay, then SDF-annotated for the benches listed once in section 5 |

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
| **STA** | **LibreLane** post-route OpenSTA, 20 ns clock, three corners; separately **klt**/OpenSTA (`klt sta`, def mode over the flow-of-record 8x4 routed DEF + its single nominal-RC SPEF) at the three macro-characterized corners | n/a | The LibreLane post-route numbers are the timing of record. The klt leg is a second OpenSTA analysis of the same 8x4 post-route DEF and shared single nominal-RC SPEF (propagated clock, timing-endpoint-complete 42-port SDC boundary constraints; not an independent timing engine or parasitic extraction, and electrical rules such as `set_max_fanout 16`, `set_clock_transition 0.15` and `set_timing_derate` are not applied): setup and hold both close at 60 MHz (16.67 ns) at all three corners ([record](../../verification/records/sta-corner-sweep/records/20261228-203300-222e0d4.md)). A residual numeric offset vs LibreLane (klt the more optimistic) comes from the SDC derates and clock transition omitted by `klt sta`'s request schema; recorded as a finding, never merged (section 3.6). <!-- superseded-ok: timing and area comparison for the earlier four-memory layout --> |
| **Physical signoff** | The Tiny Tapeout `gds`/`precheck` workflow (LibreLane); klt DRC/extract/LVS as a second opinion | n/a | See section 6. |
| **Synthesis area** | **klt/Yosys** flow (`synthesis-baseline`) and, separately, LibreLane's own synthesis | n/a | Two flows, two numbers, never merged. |

The pad model used by the I2C and SPI evidence is **logical and zero-delay**
(`verification/uio_pads.py`). Per pin, `uio_oe` and `uio_out` drive a resolved
line with an optional pull-up, and `uio_in` reads the resolved line. It is
useful because it exercises the design's own `uio_oe`; it says nothing about
pull-up rise time or pad drive strength.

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
| Control space: reset values, readback, reserved indices, fixed stalls, I2C images use `UIO_OD` open-drain | Bench plus mutants | RTL | [control-space 20261212-023000](../../verification/records/control-space/records/20261212-023000-420f513.md): PASS 10/10 | `klt functional-verification verification/request-control-space.json --format json`; `python3 verification/control_space_mutants.py --out <dir>` | Zero-delay; gate-level copy in 3.5. <!-- superseded-ok: RTL test inputs and counts for the 256-word release --> |
| `no_data_dependent_latency` holds on the shipped core, from either instruction source | Independent SVA monitor over DR 0001's latency table | **Formal**, unbounded for the harness model (ABC `scorr; pdr -a`, 8/8 assertions proved), cross-checked by BMC depth 30 | [no-data-dependent-latency 20261013-003554](../../verification/records/no-data-dependent-latency/records/20261013-003554-0a242d7.md): PASS, 14 covers reached, the three real-core mutants disproved by the same PDR flow (supersedes the bounded-only [20261010-160900](../../verification/records/no-data-dependent-latency/records/20261010-160900-9d62f29.md) <!-- superseded-ok: the bounded-only record this one supersedes, cited as history -->) | `./verification/formal/run-no-data-dependent-latency.sh <dir>`; `verification/formal/test-mutant-gate.sh` | **Unbounded only for the harness model**: a free 8-word program table and an 8-word ROM table, with `serial_loaded` a constant per trace; the serial-load shift-in is not modelled. z3 k-induction still does not close (informational). This record postdates the review date above (issue #293). |
| `pin_write_latency`: an `OUT` is visible one cycle later, never earlier, nothing else moves an output | Independent shadow-ISA monitor | **Formal**, ABC `scorr`+`pdr` | [pin-write-latency 20261010-161000](../../verification/records/pin-write-latency/records/20261010-161000-9d62f29.md): 6/6 (EDGE) and 8/8 (FINE) proved; 15 of 15 mutants rejected | `./verification/formal/run-pin-write-latency.sh <dir>` | **Unbounded only within the harness model**, and resting on one engine; the scorr-independent bounded cross-check reached only 9 cycles (EDGE) and 14 samples (FINE). Serial shift-in is not modelled. |

### 3.2 Protocol firmware, directed benches

Each bench loads a committed program over the real serial load pins, runs it on
`tt_um_2amlogic_protocol_emulator`, and hands the captured pin waveform to an
independent model.

| Claim | Oracle | Record | Repro | Limits |
|---|---|---|---|---|
| UART TX (three rates) | `reference_models/uart.py` | [firmware-uart 20261212-033903](../../verification/records/firmware-uart/records/20261212-033903-420f513.md): PASS 3/3 | `klt functional-verification verification/request-firmware-uart.json --format json` | Cycles, not baud: the clock is unconfirmed (row 4). <!-- superseded-ok: RTL test inputs and counts for the 256-word release --> |
| UART RX (50 / 434 / 5,208 cycles per bit) on `ui_in[1]`, bounded jitter and ±2 % rate error, cycle-exact sample spacing; `ui_in[0]` has no effect | The model's encoder/decoder | [firmware-uart-rx 20261212-033904](../../verification/records/firmware-uart-rx/records/20261212-033904-420f513.md): PASS 11/11 (adds the 434-cycle `uart_tx_115200` transmitter, issue #281) | `... request-firmware-uart-rx.json ...` | RTL, cycles not baud. <!-- superseded-ok: RTL test inputs and counts for the 256-word release --> |
| SPI modes 0-3, CS/MOSI/SCLK on `uio[0]/[1]/[3]`, MISO `uio[2]` | `reference_models/spi.py` | [firmware-spi 20261212-033843](../../verification/records/firmware-spi/records/20261212-033843-420f513.md): PASS 5/5 -- MOSI setup and hold graded at every sampling edge of both bursts in all four modes, minimum half the SCLK period (issues #675, #679); CPHA=1 functional-burst MISO-delay margin: [firmware-spi 20261212-033847](../../verification/records/firmware-spi/records/20261212-033847-420f513.md): PASS 2/2 | `... request-firmware-spi.json ...` | Pad model is logical, zero-delay. <!-- superseded-ok: RTL test inputs and counts for the 256-word release --> |
| I2C Standard and Fast, write; write / repeated START / read with clock stretching | `reference_models/i2c.py` (checks against NXP UM10204 AC limits) | [firmware-i2c 20261212-024828](../../verification/records/firmware-i2c/records/20261212-024828-420f513.md): PASS 4/4; [Sr/stretch 20261212-024840](../../verification/records/firmware-i2c/records/20261212-024840-420f513.md): PASS 5/5 | `... request-firmware-i2c.json ...`, `... request-firmware-i2c-sr.json ...` | Runs through the design's own `uio_oe` (issue #136). Standard mode uses 500 cycles per ordinary data/ACK clock (258 low / 242 high; 10 us, i.e. 100 kHz at a *nominal* 50 MHz, arithmetic only) so the UM10204 100 kHz f_SCL maximum is bounded by the model; ruled `enforce_500` on #125, 2026-10-10. Fast is 125 cycles (70 low / 55 high, #272). <!-- superseded-ok: RTL test inputs and counts for the 256-word release --> |
| Reference models are sound on their own, including a 2.5 %-slow UART negative control and frame-pitch grading | Self-validation with random stimulus | [protocol-reference-models 20261127-071837](../../verification/records/protocol-reference-models/records/20261127-071837-c9ac5e0.md): PASS 13/13 | `... request-protocol-models.json ...` | UART model documents an isolated-frame blind spot, asserted by a test. |
| Pad model resolves the real `uio_oe`/`uio_out`; five pad-path RTL defects are caught by both I2C benches | `verification/uio_pads.py` + `test_uio_pad_resolution.py` | [uio-pad-model 20261212-034010](../../verification/records/uio-pad-model/records/20261212-034010-420f513.md): 5/5, 4/4, 5/5 | `... request-uio-pads.json ...`; `python3 verification/uio_pad_mutants.py --out <dir>` | **Logical, zero-delay pad model**: no electrical behaviour. <!-- superseded-ok: RTL test inputs and counts for the 256-word release --> |

### 3.3 Constrained-random regression

| Claim | Oracle | Record | Repro | Limits |
|---|---|---|---|---|
| One recorded seed, `20261009`: 20 generated programs per family for UART TX, SPI, I2C write, I2C write/Sr/read with seeded stretching, and UART RX, each assembled with the DR 0003 assembler and graded by the independent models | `reference_models/{uart,spi,i2c}.py` | [random-regression 20261212-021750](../../verification/records/random-regression/records/20261212-021750-420f513.md): PASS 10/10 (collapsed single live record superseding all 24 prior leaves) | `klt functional-verification verification/request-random-regression.json --format json` | RTL only. **Not run on gates or with SDF.** 20 cases per family is the shared-host default; `RANDOM_REGRESSION_CASES=<n>` appends more. <!-- superseded-ok: RTL test inputs and counts for the 256-word release --> |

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
| Serial program-load path and loader pin sequence | CRC-16/XMODEM from `binascii`; loader generator tests | [firmware-loadseq 20261224-160830](../../verification/records/firmware-loadseq/records/20261224-160830-f32faa8.md): 6/6 and 3/3 | `... request-loadseq.json ...`, `... request-loadseq-top.json ...`; `python3 firmware/tools/test_loadseq.py` | The `PM_CRC` readout on `uo_out` (DR 0013 layer 1, #167 merged) is built and graded against `binascii.crc_hqx` by [load-integrity 20261212-034001](../../verification/records/load-integrity/records/20261212-034001-420f513.md): PASS 9/9, RTL (pin-only on gates in 3.5). <!-- superseded-ok: boot and load tests of the earlier 256-word memories --> |
| Boot ROM: with `MODE` low the core runs the ROM and never decodes program memory unless a boot program verified the image; warm start refuses signature `0x0000` | Independent ISA prediction of the idle state; ROM mutants | [boot-rom 20261212-022152](../../verification/records/boot-rom/records/20261212-022152-420f513.md): PASS 7/7, 13 of 13 mutants caught | `... request-boot-rom.json ...`; `python3 verification/boot_rom_mutants.py --out <dir>` | RTL. DR 0013 is Proposed. <!-- superseded-ok: boot and load tests of the earlier 256-word memories --> |
| SPI-flash boot reads one clean mode-0 `0x03` transaction, runs only a signed image, blank/zero/corrupt flash never reaches `RUN` | `reference_models/spi_flash.py` | [boot-spi 20261224-172701](../../verification/records/boot-spi/records/20261224-172701-c47f080.md): PASS 6/6, 12 of 12 mutants caught (the mutant run is the prior record's) | `... request-boot-spi.json ...`; `python3 verification/boot_spi_mutants.py --out <dir>` | RTL. A model of one flash behaviour, not a part datasheet. <!-- superseded-ok: boot and load tests of the earlier 256-word memories --> |
| UART load at nominal rate and ±2 %, corrupted payloads, bad CRCs, a count whose complement does not match (#211) and a wrong magic never reach `RUN`; a loaded `uart_tx` program is graded by its own model | `uart_boot_host.py` | [boot-uart 20261212-022329](../../verification/records/boot-uart/records/20261212-022329-420f513.md): PASS 8/8, 8 of 8 ROM mutants caught (earlier frame: [20261010-132617](../../verification/records/boot-uart/records/20261010-132617-8372c57.md), 8/8, 7 of 7 <!-- superseded-ok: the pre-#211 frame, kept as history -->) | `... request-boot-uart.json ...`; `python3 verification/boot_uart_mutants.py --out <dir>` | Finding F8 and its residue: next row. |
| DR 0013 finding F8, resolved by #211: the frame carries `~(N-1)` after the count and the loader checks it before committing a word; F8's single count-bit flip and every other single-bit flip of the count and complement bytes are answered `15 00 00` and never reach `RUN`; the valid frame still loads and runs | The bench asserts rejection (before #211 it pinned the acceptance, [20261010-164351](../../verification/records/boot-uart/records/20261010-164351-57c5c8c.md) <!-- superseded-ok: the pre-#211 acceptance bench, cited as history -->) | [boot-uart count alias 20261212-022330](../../verification/records/boot-uart/records/20261212-022330-420f513.md): PASS 1/1; the `complement-check-removed` ROM mutant makes it fail | `klt functional-verification verification/request-boot-uart-count-alias.json --format json` | RTL only, not on gates. Residue: a corruption that changes count and complement consistently (two or more bit errors placed to match) and also aliases the CRC is not rejected. No spec was relaxed. |
| Reset and power-up (row 14 a, b, c) on the final layout's netlist: 1,776 state elements (1,769 flip-flops and 7 macros; 1,136 reset from `rst_n` alone + 640 justified); X and seeded random power-up states agree; reselect reproduces the first run | Reset-coverage listing; the same bench across seeds | [reset-power-up 20261230-182252](../../verification/records/reset-power-up/records/20261230-182252-be9d350.md): 5/5, every negative control failing as required | `PDK_ROOT=<pdk> ./flow/run-reset-power-up-gate-level.sh` | Zero-delay. The host's reload obligation after deselect is in `verification/README.md`. |

### 3.5 Gate level and post-route

| Claim | Oracle | Level / flow | Record | Repro | Limits |
|---|---|---|---|---|---|
| The directed firmware benches (UART TX and RX, SPI, I2C, I2C repeated START), control space, boot ROM, SPI boot, primitives, UART boot (pin-only) and load integrity (pin-only) pass on the final layout's netlist: 79 tests in eleven modules; each module fails on its own stuck-at fault, and three also with `uio_oe[3]` disconnected | The same oracles as RTL | **Zero-delay**, LibreLane netlist of gds run 52719069817 (`3df15dc0b`) | [firmware-gate-level 20270101-090933](../../verification/records/firmware-gate-level/records/20270101-090933-31c84da.md): 20 golden cases passed in this replay and 59 were carried forward from the unchanged S.6 benches. All 14 fault configurations were detected, 6 in this replay | `PDK_ROOT=<pdk> ./flow/run-firmware-gate-level.sh --full --control-space --boot-rom --boot-spi --primitives --boot-uart --load-integrity` | `test_boot_uart` is pin-only on gates (white-box reads and two long runs are skipped). No SDF, no SRAM timing, no pad characterization. Not the constrained-random regression. |
| The core bench (12 pin-observing tests, 1 skipped) and the five-offset reset-release sweep pass at all three corners with real post-route delay, at 60 and 50 MHz | Same bench file, drive/sample aligned to the SDC (`verification/sdf_alignment.py`) | **SDF-annotated**, final LibreLane netlist + SDF | [post-layout-sdf-regression 20261230-182240](../../verification/records/post-layout-sdf-regression/records/20261230-182240-be9d350.md): 12 passed, 0 failed, 1 skipped in each of 6 runs; all reset-release offsets pass | `KLT_BIN=<klt> PDK_ROOT=<pdk> ./flow/run-post-layout-sdf.sh --from <download>`, where `<download>` is the `GDS_logs` and `tt_submission` artifacts of gds run 52719069817 | The skipped test is white-box and is *skipped, not passed*. Icarus checks no setup or hold time; static timing does. |
| UART TX (6 rates), UART RX (3 rates), SPI modes 0-3 and I2C write / repeated START / read / clock stretch pass in all twelve (corner, protocol) cells with real post-route delay; the SPI timing negative control fails in 20/20 re-grades at every corner | `reference_models/{uart,spi,i2c}.py` through the SDF wrappers | **SDF-annotated**, final LibreLane netlist + SDF of gds run 52719069817 | [post-layout-sdf-regression 20270101-090931](../../verification/records/post-layout-sdf-regression/records/20270101-090931-31c84da.md): twelve of twelve cells pass | `KLT_BIN=<klt> PDK_ROOT=<pdk> ./flow/run-post-layout-sdf.sh --suite protocols --from <download>` | The bench drives inputs 6 ns after the clock edge and reads pins at 5 ns. The constrained-random regression has no SDF run. |

All cited gate-level records and the runners' `NETLIST` defaults
(`flow/run-{firmware,ps2,reset-power-up,ws2812}-gate-level.sh`) name the same frozen copy
of the final netlist, gds run 52719069817 at `3df15dc0b`
(`post-layout-sdf-regression/artifacts/20261230-182240-be9d350/`).

### 3.6 Earlier timing, area and signoff by flow

| Figure | Flow | Record |
|---|---|---|
| 20 ns (50 MHz) closes at all three corners, 0 setup and 0 hold violations. Worst setup +6.706 ns (`nom_slow_1p08V_125C`), worst hold +0.0691 ns (`nom_fast_1p32V_m40C`). Max-slew, max-cap and max-fanout violations: 0 at every corner. | **LibreLane**, post-route OpenSTA (8x4) | [librelane-corner-timing 20261212-021620](../../verification/records/librelane-corner-timing/records/20261212-021620-420f513.md) <!-- superseded-ok: timing and area comparison for the earlier four-memory layout --> |
| Top: 9,974 instances (9,969 stdcells + 4 SRAMs + owl emblem), 144,590.7078 um^2 | **klt/Yosys** synthesis (typ corner deck, 20 ns recipe) | [synthesis-baseline 20261212-021610](../../verification/records/synthesis-baseline/records/20261212-021610-420f513.md) <!-- superseded-ok: timing and area comparison for the earlier four-memory layout --> |
| Placed standard-cell area 231,693 um^2 (16,892 instances, 22.73 % stdcell util; 34.80 % of 8x4 core with 4 SRAMs + owl emblem); LibreLane's own synthesis step reports 13,061 cells, 178,779.83 um^2 | **LibreLane** (8x4) | the corner-timing record above |
| klt STA over the three macro-characterized corners (def mode over the flow-of-record 8x4 routed DEF + its shared single nominal-RC SPEF, propagated clock, timing-endpoint-complete 42-port SDC boundary constraints) | klt (OpenSTA) | [sta-corner-sweep 20261212-021630](../../verification/records/sta-corner-sweep/records/20261212-021630-420f513.md): setup and hold both close at 20 ns at all three — setup WNS +7.36434 / +9.90742 / +10.54940 ns, hold WNS +0.56135 / +0.25776 / +0.08482 ns (slow / typ / fast), 0 setup and 0 hold violating endpoints at each (implied Fmax 79.14 MHz internal at slow; 99.08 / 105.81 MHz at typ / fast are I/O-budget dependent on `ui_in[1]` → `uo_out[5]` under 4 ns I/O delays; `complete` covers timing endpoints, and electrical checks `max_transition` / `max_capacitance` pass with 0 violations while `set_max_fanout 16`, `set_clock_transition 0.15` and `set_timing_derate` are not applied by `klt sta`, and min/max-RC margins are unmeasured). Produced by `klt 0.10.0` over IHP-Open-PDK `e73adb404573` on 8x4 gds run 48902157729; LibreLane and klt agree on the 0-violation timing verdict. <!-- superseded-ok: timing and area comparison for the earlier four-memory layout --> |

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
- **I2C ACK window (row 12).** The bounded proof for the 80/55 Fast write
  covers both address outcomes through 3,860 frames, reaches all 12 covers
  and detects all 13 firmware mutants. The archived Standard proof covers
  11,216 frames. [ACK-window record](../../verification/records/i2c-ack-window/records/20270101-083800-e0a2d99.md).
  At a 20 ns core period, the Fast write holds SCL low for at least 1,300 ns
  and high for at least 673 ns in the finite-slew simulation across RC rises
  up to `t_r = 300 ns` (charging the full `1.42 × t_r` RC delay from release
  to `0.7 VDD` against the high) and drive-to-`0.3 VDD` fall delays up to
  `300 ns` (an RC `0.7–0.3 VDD` `t_f` of about `211 ns`; the simulated
  `sg13cmos5l_io` pads measure less than `16.6 ns` `t_f` and `29.4 ns` from
  drive to `0.3 VDD`). The silicon-assurance
  audit also decodes the repaired write at all three routed SDF corners and
  matches the RTL at every sample. Its SDF measurements use digital pins.
  [Silicon-assurance results](../data/silicon_assurance_summary.json).
  [Fast-write timing record](../../verification/records/firmware-i2c/records/20270101-161532-31c84da.md).
  The committed three-corner `ngspice-47` PSP103 pad audit passes all `9/9`
  UM10204-compliant RC loads (`t_r <= 300 ns`) for both this `80/55` write split
  (`min t_LOW = 1,605.1 ns`, `min t_HIGH = 746.6 ns` at `1.5 kΩ / 200 pF`) and,
  on SCL low and high phases only (`i2c_fast_sr` misses `t_SU;STA` on slow
  rises, #821), the `70/55` repeated-START split (`8/9` for the rejected
  `80/45` split, `546.3 ns` high at `1.5 kΩ / 200 pF`).
  [SPICE pad measurements](../data/spice_pad_audit.json).

## 5. Delay annotation on the earlier layout

From [`post-layout-sdf-regression 20261212-022010`](../../verification/records/post-layout-sdf-regression/records/20261212-022010-420f513.md) <!-- superseded-ok: evidence for the earlier 256-word layout -->
(8x4 4-engine + owl emblem + buffered-`A_DOUT` routed protocol suite) and the
header of `flow/run-post-layout-sdf.sh`:

- **SRAM timing is omitted.** The macro runs as a zero-delay `FUNCTIONAL`
  model, and the runner removes its SDF `CELL` block. Three-corner STA
  checks design paths using the SRAM macro’s characterized pin delays and
  timing constraints. Timing inside the memory array remains unverified.
  [STA corner sweep](../../verification/records/sta-corner-sweep/records/20261212-021630-420f513.md). <!-- superseded-ok: timing and area comparison for the earlier four-memory layout -->
- **Timing checks are not applied.** Icarus drops SDF `TIMINGCHECK` entries
  (`partial: true`), so the cell models' `$setuphold` checks run against
  their 0 ns placeholders.
- **Which benches run with SDF is stated here, once.** Two runs exist, both
  on the 8x4 routed netlist with SDF delays at all three corners. The
  `post-layout-sdf-regression` cocotb records run the core bench (12
  passed, 1 skipped per corner) and five reset-release offsets (15/15)
  ([20261212-022000](../../verification/records/post-layout-sdf-regression/records/20261212-022000-420f513.md)), <!-- superseded-ok: evidence for the earlier 256-word layout -->
  and four protocol benches, UART TX (6 rates), UART RX (3 rates), SPI and I2C
  repeated-START firmware
  ([20261212-022010](../../verification/records/post-layout-sdf-regression/records/20261212-022010-420f513.md), <!-- superseded-ok: evidence for the earlier 256-word layout -->
  #217 / #655 harness; twelve of twelve (corner, protocol) cells).

  The cumulative S.5 audit (layout run `52359005000`) has two tracks for SDF simulation
  ([`docs/silicon-assurance-audit.md`](../silicon-assurance-audit.md),
  `scripts/run_silicon_assurance.py`, summary
  [`docs/data/silicon_assurance_summary.json`](../data/silicon_assurance_summary.json)).

  - **Track 1** covers all 54 loadable images in the current S.5 matrix.
    It combines multiple runs of 52 single-engine images across 16 protocols (`156/156` corner runs) and the
    10BASE-T pair inside one of 4 multi-engine workloads (`12/12`).
    The earlier 250-word DALI gear took the cumulative S.5 count to 228/228.
    Those four results do not cover the revised 248-word program. Its
    [S.6 RTL bench](../../verification/test_firmware_dali_gear.py) runs separately.
    The gear has no routed S.6 result (layout run `52719069817`).
    The other six images need several program pages or the shared buffer and have
    their own zero-delay benches. At the output strobe
    (16 ns at 50 MHz, 12.666 ns at 60 MHz), every sampled driven output
    was known and matched the 4-state RTL reference. Each workload passed its
    reference-model checks. The single-engine images also matched the ISS.
  - **Track 2** runs only at the three SDF corners. Nine cases across four
    boot paths check outcomes including payload execution, rejection of
    corrupt images, and fallback to idle (`27/27`). For each of ten `rst_n`
    release offsets (`30/30`), the bench requires zero X errors, the first
    `0xA5` banner within one cycle of cycle 2329, and both `0x5A` and `0xA0`.

  Both suites use Icarus. The S.5 audit pins its own netlist, SDC and three
  raw corner SDFs by SHA-256. The silicon-assurance normalizer
  additionally drops 15 interconnects to antenna diodes per corner. Both
  suites use functional SRAM models with the clock-to-output delays from the
  SDF, and omit SDF timing checks. The
  silicon-assurance summary lives outside the append-only record series.
  CI checks its schema and provenance (`scripts/test_silicon_assurance.py`)
  without rerunning the simulations. The constrained-random regression runs
  only at RTL.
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
- The signoff grader marks T1 item 7 (post-layout simulation) as met.
  Section 6 explains how the grader verifies the cited evidence.

## 6. Physical signoff on the earlier layout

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
  returns `mismatch` (94 layout errors on the 8x4 4-engine netlist), because that reference
  is the pre-place-and-route netlist and the layout is routed; the
  compare against the run's own post-route netlist is `match`
  ([librelane-gds-signoff-check 20261212-021600](../../verification/records/librelane-gds-signoff-check/records/20261212-021600-420f513.md)). <!-- superseded-ok: evidence for the earlier 256-word layout -->
- The T1 verdict of record is `tier: null`, **6 of 11 items met** (items 1, 2, 5, 7, 9, 10) and **1 `not_applicable`**, most recently graded by klt `0.10.14`
  (the latest [`signoff-baseline`](../../verification/records/signoff-baseline/records/) record, the one
  `scripts/signoff-report.sh --check-latest` verifies).
  Item 3 moved from met to unmet at the klt `0.8.0` deck (`klt-pin: historical`) and remains `unmet` pending upstream sub-cell foundry-exception grading ([DR 0023](../../spec/decision-records/0023-sram-macro-nwell-drc-findings.md)); item 7
  moved to met at klt `0.9.0` because the grader gained a way to verify its citation's bytes
  (klayout-tools#4893), not because new evidence was produced — see that record's Result.
  Item 5 moved to met once DR 0028 ratified the row-4 corner set (DR 0007) and the manifest cited the
  three post-route `klt sta` corner envelopes with the bit-exact SDF regression ([sta-corner-sweep 20261230-182113](../../verification/records/sta-corner-sweep/records/20261230-182113-be9d350.md),
  [post-layout-sdf-regression 20261230-182240](../../verification/records/post-layout-sdf-regression/records/20261230-182240-be9d350.md)), all on the 1,024-word layout;
  the caveats that record carries (one nominal-RC SPEF shared across corners, the fast-corner macro temperature pairing) still stand.
  Item 6 is `not_applicable` under the hash-bound statement covering **all 14 ratified rows (1–14)** (`spec/statistical-claims-na.md`, #348 and DR 0028).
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
- Which benches have an SDF-annotated run is stated once, in section 5. The
  constrained-random regression has none, and the SRAM macro is simulated
  without its timing in every SDF run.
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
- Row 13 (D6) has firmware and evidence, but the row is still **Proposed and
  unmet** in `spec/target-spec.md`. Primary column, WS2812 ([`row13-ws2812.md`](row13-ws2812.md)) passes an independent WS2812B
  model at RTL ([firmware-ws2812 20261212-033928](../../verification/records/firmware-ws2812/records/20261212-033928-420f513.md): 6/6) <!-- superseded-ok: RTL test inputs and counts for the 256-word release -->
  and on the final layout's netlist, zero-delay
  ([firmware-ws2812-gate-level 20261230-182250](../../verification/records/firmware-ws2812-gate-level/records/20261230-182250-be9d350.md): 6/6, wait-counter stuck-at fails 5 of 6).
  Its only SDF-annotated run is the silicon-assurance run (section 5).
  The [two-board demo](../../verification/records/fpga-follow-demo/records/20261230-190006-e60d64a.md)
  used a separate WS2812 sender. The [later FPGA capture](row13-ws2812.md)
  covers `ws2812.asm` itself. Stretch column, a PS/2
  device on two open-drain lines (#235, closed; [`row13-ps2.md`](row13-ps2.md)),
  passes an independent host model at RTL
  ([firmware-ps2 20261224-095006](../../verification/records/firmware-ps2/records/20261224-095006-7a106c4.md): 18/18) <!-- superseded-ok: RTL test inputs and counts for the 256-word release -->
  and on the final layout's netlist, zero-delay
  ([firmware-ps2-gate-level 20261230-182251](../../verification/records/firmware-ps2-gate-level/records/20261230-182251-be9d350.md));
  the pad model has zero delay; its only SDF-annotated run is the
  silicon-assurance run (section 5). See the [later FPGA trace](row13-ps2.md).
- For target-spec row 2, Track 1 (section 5) tests low-speed USB transmit.
  The receiver model decoded the `usb_ls_tx` firmware's SETUP and DATA0
  packets at all three SDF corners. The four-engine low-speed USB receiver
  passed all 12 [S.6 RTL cases](../../verification/records/firmware-usb-ls-rx/records/20261230-215252-dde9668.md)
  and all 20 host-model tests. On the
  [routed S.6 netlist](../../verification/records/firmware-usb-ls-rx/records/20270102-011535-454954a.md)
  it passed all 12 gate tests and the timing runs at three SDF corners.
  A separate four-engine demo answers a modelled host on endpoint 0, from
  reset through enumeration
  ([DR 0040](../../spec/decision-records/0040-low-speed-usb-endpoint-zero.md)).
  It passed in [RTL and zero-delay gates](../../verification/records/firmware-usb-ls-device/records/20270102-011534-454954a.md)
  and, in Icarus with SDF delays, a [shorter transfer replay at three corners](../../verification/records/usb-ls-device-routed-enumeration/records/20270102-011538-454954a.md).
  With [the same full command stream](../../verification/records/usb-ls-device-full-comparison/records/20270102-011537-454954a.md),
  Icarus returned all 30 replies and the complete 18-byte device descriptor
  at each corner. A second simulator, CVC, failed at all three. The reason is
  [in the simulator](../../verification/records/usb-ls-device-cvc-port/records/20261231-051802-b6a8ed2.md): it
  loses input changes inside the SRAM model. With that connection written another
  way, and nothing else changed, CVC also returns all 30 replies at each corner.
  USB has not run on the FPGA boards or on an
  electrical bus. Both USB records, DR 0035 and DR 0040, are still Proposed. The physical 10BASE-T link and receiver remain deferred under DR 0015.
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
  three macro-characterized corners (typical/fast implied Fmax 99.08 / 105.81 MHz
  bind on the `ui_in[1]` → `uo_out[5]` I/O budget). The run stamps the PDK
  commit (`e73adb404573`). LibreLane supplies the timing of record; the two OpenSTA
  runs over the same routed DEF and nominal SPEF agree on the 0-violation timing
  verdict, and section 3.6 records the residual numeric offset (the SDC derates
  and clock transition omitted by `klt sta`'s request schema, klayout-tools #7025 → #7014/#7015;
  adoption tracked in #556) rather than a hold
  disagreement. [klt STA record](../../verification/records/sta-corner-sweep/records/20261212-021630-420f513.md) <!-- superseded-ok: timing and area comparison for the earlier four-memory layout -->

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

PDK legs take `PDK_ROOT` at **`IHP-Open-PDK e73adb4045731ddec21634146d536380057f6a26`**
(matching `ttihp27a` and all live `8×4` `klt 0.10.0` records; 118 commits ahead
of `klayout-tools`'s `f7bca32694fe` fetch-script pin, issue #290); the formal
legs run via `python3 formal/verify_spine.py` using Lean 4 + the OSS CAD Suite
release pinned in `.github/workflows/ci.yml`. The SDF and LibreLane legs start
from a `gds` run's artifacts (`gh run download`), and the transistor-level pad
and Pmod transient audit runs via `python3 scripts/run_spice_pad_audit.py`
(`ngspice-47` PSP103, documented in [`docs/silicon-assurance-audit.md`](../silicon-assurance-audit.md)).

## Extended Formal, SDF, SPICE, HIL & FPGA Assurance (Releases `S.1`–`S.3`)

In addition to the `klt` record families in Section 3 above, Releases `S.1`–`S.3`
added four complementary verification layers:

1. **8-Layer Formal Spine ([`docs/formal-verification.md`](../formal-verification.md), `python3 formal/verify_spine.py`)**:
   `109` Lean 4 theorems (`0 sorry`, `0` custom axioms) + unbounded `rIC3` /
   `ABC pdr` / `Z3` model checking across the full 256-word SRAM address space,
   mid-run reset, 4,097-edge serial shift-in, and 4-engine crossbar/timing
   non-interference + `47/47` post-PnR gate-level equivalence assertions +
   `21/21` synthetic mutant kills.
2. **6-Track Silicon Assurance ([`docs/silicon-assurance-audit.md`](../silicon-assurance-audit.md), `python3 scripts/run_silicon_assurance.py`)**:
   4-state (`0/1/X/Z`) 3-corner post-route SDF GLS across all 16 protocol
   families, all 4 multi-engine concurrent workloads, all 4 boot modes, and 10
   asynchronous `rst_n` release offsets. Cumulative S.5 results include
   `224/224` Track 1 runs PASS: `168`
   SDF corner runs and `56` 4-state RTL reference runs, plus Track 2 `27/27`
   boot-case and `30/30` offset corner runs PASS, plus `ngspice-47`
   PSP103 transistor-level `sg13cmos5l_io` pad + Pmod pull-up transient audits
   (`docs/data/spice_pad_audit.json`).
3. **Digital Twin HIL ([`docs/digital-twin-hil.md`](../digital-twin-hil.md), `python3 scripts/run_digital_twin_hil.py`)**:
   Zero-mock co-simulation of the Tiny Tapeout demo-board RP2040 MCU, QSPI flash
   image (`mkflash.py`), and external protocol endpoints hot-swapping 6 single-
   and multi-engine workloads across resets.
4. **Lattice ECP5 Hardware Twin ([`fpga/icepi_zero/README.md`](../../fpga/icepi_zero/README.md), `.github/workflows/fpga.yaml`)**:
   50 MHz `Yosys + nextpnr-ecp5 + ecppack` bitstream (`LFE5U-25F-6BG256C`) of
   the unmodified top RTL + USB-UART runner (`fpga/icepi_zero/run_icepi_zero.py`).
   Run on physical boards from 2026-12-27 to 2026-12-31 UTC (FPGA, not silicon):

   | Test | Result | Record |
   |---|---|---|
   | Board B follows Board A's random protocol switches, 1,024-word design | 30,601 of 30,601 switches named, 0 wrong, 0 dropped while playing | [fpga-follow-demo 20261228-232500](../../verification/records/fpga-follow-demo/records/20261228-232500-af2423f.md) <!-- superseded-ok: the longer run, made before the CAN programs were corrected --> |
   | Same, earlier 256-word design | 20,000 of 20,000 named | same record |
   | S.6 with the corrected CAN programs (#1074) | 6,000 of 6,000 switches named, 0 wrong, 0 dropped while playing | [fpga-follow-demo 20261230-190006](../../verification/records/fpga-follow-demo/records/20261230-190006-e60d64a.md) |
   | S.6 CAN 2.0A between boards, 125 kbit/s | 516 of 516 acknowledged, 0 of 516 acknowledged with the receiver in reset | [fpga-can-handshake 20261231-030530](../../verification/records/fpga-can-handshake/records/20261231-030530-373e658.md) |
   | Example protocol library at 50 MHz, S.5 chip | all 150 cases pass on each of two boards | [fpga-program-library 20261230-182504](../../verification/records/fpga-program-library/records/20261230-182504-eaca8b6.md) |
   | One board tracks held-out signals, 1,040 segments, 256-word design | 0 wrong names on known protocols; 21 of 140 changes to UART missed | [fpga-protocol-tracking 20261228-234600](../../verification/records/fpga-protocol-tracking/records/20261228-234600-af2423f.md) |

   In the two-board demo the link between the boards stretches pulses shorter
   than its 480 ns frame, so the WS2812 "0" pulse (400 ns) arrives as about
   480 ns: Board B did not see true WS2812 timing.

   Not covered: third-party devices, CAN transceivers, clock mismatch (the
   boards differ by under 0.5 ppm), and the ASIC's asynchronous inputs, because
   the wrapper adds an input synchroniser (DR 0021).

## Remaining post-submission / post-tape-out items

- **Fabricated silicon characterization (March 2027 `ttihp27a` shuttle):**
  Measure real wall-clock oscillator frequency, load/readback, and pad edge
  rates on physical silicon (`measurements/`, tracked in #530).
- **I²C timing margin on slow buses (#821):** `i2c_std.asm`, `i2c_std_sr.asm`
  and `i2c_fast_sr.asm` miss UM10204 minimum times once the pull-up rise time
  reaches 120 ns, and by up to 1,000 ns at the 1,000 ns Standard-mode limit
  (`t_SU;STA`, `t_SU;STO`, `t_HIGH`). Every transfer still decoded correctly in
  that [RTL sweep](../../verification/records/i2c-rise-time/records/20270101-161533-31c84da.md).
  On slow buses use `i2c_std_sr_poll.asm` in Standard mode, which meets the
  minimums at 0, 120 and 1,000 ns, and `i2c_fast.asm` or
  `i2c_fast_sr_poll.asm` in Fast mode, which meet them at 0, 120 and 300 ns.
