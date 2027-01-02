# verification/ — evidence record format

**This file is the authoritative convention.** The scripts under
`verification/` (`check_records.py`) implement it; if a script and this
document ever disagree, this document wins and the script is the thing that
gets fixed. Ported, near-verbatim, from `2AMLogic/sky130-modexp`'s
`verification/README.md` per `CLAUDE.md`'s "Harness bootstrap" section
(issue #2) — that repo is this program's first digital canary and the
sibling this convention is copied from.

This directory holds this program's own cocotb testbench (distinct from the
Tiny Tapeout template's own `test/` harness — see "Two harnesses, one
design" below) and the results it produces. Results are **append-only
evidence**: once a record is written, it is never edited or deleted. A
re-run — even one that corrects a mistake — mints a new record with a new
ID; a correction references the prior record it supersedes rather than
overwriting it.

This convention exists because `CLAUDE.md` commits this repo to rules that
need a concrete schema to be checkable rather than aspirational:

- **Verification is the product.** No claim without a testbench.
- **`verification/` is append-only evidence.** Re-runs get new records;
  records are never edited or deleted.
- **Two flows, one record of truth.** Never report a synthesis or timing
  number without naming which flow (`klt`/Yosys/OpenROAD vs. the Tiny
  Tapeout LibreLane CI flow) produced it, and never let the two disagree
  silently.

## Two harnesses, one design

This repo carries **two** cocotb harnesses against the same RTL, and that is
deliberate, not duplication:

- **`test/`** — the Tiny Tapeout template's own harness, taken verbatim from
  `TinyTapeout/ttihp-verilog-template@cmos5l` (issue #2). Driven by the
  template's `gds`/`test` GitHub Actions workflows; its job is CI sign-off
  against the template's own toolchain (LibreLane, `tt-gds-action`).
- **`verification/`** (this directory) — this program's own bench, driven by
  `klt functional-verification` and feeding the append-only `records/`
  convention below. Its job is the evidence trail `CLAUDE.md` requires,
  independent of whether the Tiny Tapeout CI pipeline is green.

Both harnesses check the same behavior against the same
`src/tt_um_2amlogic_protocol_emulator.v` source (no second copy under
`rtl/`; see `rtl/README.md`) — a divergence between what `test/test.py` and
`verification/test_protocol_emulator.py` each assert about the DUT would
itself be a two-flows disagreement worth noticing, not just redundant
coverage.

## Contents

- `test_protocol_emulator.py` — this program's own cocotb testbench for
  `src/tt_um_2amlogic_protocol_emulator.v` (the harness-bootstrap stub top,
  issue #2). Driven by `klt functional-verification` (see
  `request-protocol-emulator.json`).
- `sdf_alignment.py` — the post-layout entry point for that bench (issue
  #106), used only by `flow/run-post-layout-sdf.sh`. It imports the
  bench's tests unchanged and, when the runner sets `PE_ALIGN_*` from the
  gds run's final SDC, starts the clock at the SDC period, applies each
  post-edge stimulus the SDC input delay after the clock pin edge and reads
  each pin the SDC output delay before the next edge, by rebinding the
  bench's `RisingEdge`, `ClockCycles`, `settle_read` and `CLK_PERIOD_NS`.
  `test_alu_flags_whitebox` is registered as skipped (a flattened netlist
  has no `u_core`). With the variables unset it rebinds nothing; no RTL
  request names it.
- `sdf_protocol_alignment.py` with `sdf_protocol_uart_tx.py`,
  `sdf_protocol_spi.py`, `sdf_protocol_i2c_sr.py` — the post-layout entry
  points for the UART TX, SPI and I2C repeated-START/read/stretch firmware
  benches (issue #217), used only by `flow/run-post-layout-sdf.sh --suite
  protocols`. The bench files are unchanged; the wrappers rebind the
  benches' `RisingEdge` (capture and reactive peripherals read at the drive
  offset minus 1 ns and drive at the drive offset; the load phase is
  aligned through `sdf_alignment`), monitor every `uo_out` / `uio_out` /
  `uio_oe` transition's delay after the clk pin edge (each must land
  strictly before that observe point), add an SPI timing negative control
  (every conformant DUT burst compressed to 0.9x the f_clk/4 ceiling must
  fail), and write a per-run report (`PE_SDF_PROTOCOL_REPORT`). With
  `PE_ALIGN_*` unset they patch nothing.
- `sdf_protocol_end_to_end.py` — the post-layout entry point for the cold
  power-up end-to-end bench (issue #870), used only by
  `flow/run-post-layout-sdf-end-to-end.sh`. The bench
  (`test_firmware_end_to_end.py`, record 20261227-052925-a7cf316) is
  unchanged; its tests read internal RTL signals a flattened netlist does
  not have, so the wrapper reuses its board, flash, CAN node and decoders
  through `PinBoard` and states its claims at the pins only: the name is the
  slot the supervisor reads (the 24-bit address on MOSI), loading ends at
  that transaction's CS rise, joining at the first dominant level on W1, and
  the node's own ACK sample decides. The flash model waits 1 ns
  after its change (under SDF the wrapper port a handle reads takes the
  DUT's output INTERCONNECT delay to follow it; a read in the change's own
  time step returned all zeros). Independent watchers record output
  transitions and bus enables at their own timestamps. `rst_n` is released
  at the SDC input delay. The SDC sample point bounds each output delay.
  With `PE_ALIGN_*` unset it runs on the RTL for the reference figures. Each
  report lists the checks that require internal signals.
- `test_firmware_protocol_switch.py` — the protocol-switching chain of DR
  0034 (issue #886) from cold power-up, on the board of
  `test_firmware_end_to_end.py` (which it imports unchanged) and the flash
  of `firmware/flash_layout_watch.json` (`supervisor_watch`, `classify_watch`,
  `uart_peer_watch`, `can_peer`). The CAN node gets acknowledgements and replies.
  Silence and one damaged CAN frame leave CAN held. A 1-Mbaud UART stream
  then causes rejection, pin release and UART acceptance. The status pins
  hold UART through 573 requests with starts at least 50 µs apart: 340 of
  `0x00` in groups of ten, 180 of `0xFC`, then `0x80` and a mix. Eight replies
  are disturbed on W2: three skipped, two aborted, and three whose noise
  matches the peer's own probe pulses. Two of those are consecutive, and the
  peer leaves the next request unanswered. The bench checks that the other 564
  clean requests get the correct XOR byte.
  CAN traffic then resumes with that peer loaded and causes rejection, pin
  release, a CAN acceptance and a CAN-peer load.
  A second cold boot identifies I²C and SPI with Engine 2 stopped and the
  flash reads limited to slots 0 and 1. The status events are compared with
  the host model on the recorded wires. A negative control alters the
  events. See `request-firmware-protocol-switch.json`.
- `sdf_protocol_eth_10bt.py` with `sdf_td_skew.py` — the post-layout entry
  point for the 10BASE-T transmit bench (issue #877), used only by
  `flow/run-post-layout-sdf-eth-10bt.sh`. The bench file is unchanged; the
  wrapper moves its load to the SDC input delay and its capture to the SDC
  sample point (the bench has no reactive peripheral), and a retained
  `PinDelayMonitor` timestamps every output change with its launching clk
  edge. `sdf_td_skew.py` pairs the `uo_out[0]` / `uio_out[0]` transitions one
  clk edge launched, measures their skew and each line's error from the 50 ns
  grid, and checks no transition inside a burst moves one line alone; the
  raw times are never fed to `decode()`.
- `sdf_protocol_spi_burst.py` and `sdf_protocol_random.py` — gate-level and
  post-layout entry points for the three-byte SPI mode-0 burst bench and the
  seeded constrained-random regression (issue #1098), used only by
  `flow/run-gate-sdf-burst-random.sh`. Both benches are unchanged; the
  wrappers apply the `sdf_protocol_alignment` alignment when `PE_ALIGN_*` is
  set and patch nothing at zero delay. The burst wrapper adds a grade of MOSI
  setup/hold and byte-boundary gaps from the settled board-side `uio_in` transitions,
  with the zero-setup program as its negative control.
  The bench's bounds apply to the measured picoseconds
  (`spi_burst_pin_grade.py`, self-test `test_spi_burst_pin_grade.py`).
- `test_eth_10bt_crosscheck.py` — the 10BASE-T transmit frame checked by a
  second, separately designed receiver (issue #928): the pinned, unmodified
  `vendor/gf180-eth-10-100/eth_10baset.v` (see its `README.md` for commit,
  sha256 and licence) on its own clock, fed from TD+ / TD- through the
  adapter in `duts/eth_10bt_crosscheck_top.v`, which also checks the pair.
  Driven by `request-eth-10bt-crosscheck.json`.
- `test_control_space.py` — cocotb bench for DR 0012's control space
  (issue #135) on the top: reset values, readback, the `uio_oe` pin-mode
  rule, reserved-index behaviour, the fixed 2-cycle stall and its
  data-independence, no flag side effects, a program-memory
  write-then-read round trip, code written through the control space
  executed via `RUN`, `PM_CRC` against `binascii.crc_hqx`, and the I2C
  images' open-drain preamble, and DR 0020's open-drain pad data
  (`uio_out[n] & UIO_OD[n]` is 0 on every edge, over all 8 pin-mode
  combinations on every pin, so `uio_oe & uio_out & UIO_OD` is never 1;
  issue #244). Pin-observable except for three labelled
  white-box reads, so it also runs on a gate-level netlist. Driven by
  `klt functional-verification` (see `request-control-space.json`);
  `control_space_mutants.py` is its negative-control runner.
- `test_load_integrity.py` — cocotb bench for the load-phase CRC readout
  (issue #137, DR 0013 layer 1; verification-plan §7 "Load integrity") on
  the top: during the serial load `uo_out` reads the running `PM_CRC`,
  low byte or high byte by `ui_in[1]`, equal to `binascii.crc_hqx` for
  random images of 1 to 256 words; a truncated load and a load with one
  clock edge dropped or doubled read a different CRC (every position of a
  4-word image, seeded positions in larger ones); the readout is gone
  outside the load phase; and a host that performs the readout gets the
  program running on the same edges as one that does not. Pin-only, so it
  also runs on a gate-level netlist. Driven by
  `klt functional-verification` (see `request-load-integrity.json`);
  `load_integrity_mutants.py` is its negative-control runner.
- `test_primitives.py` — cocotb bench for DR 0015's protocol-neutral
  primitives (issue #208) on the top: **P1**, the CRC / LFSR step at
  0x10–0x15, against an independent Rocksoft-model CRC written from the
  catalogue parameters (cross-checked against `zlib.crc32` and
  `binascii.crc_hqx`) and graded on the published check values of
  CRC-5/USB, CRC-16/USB, CRC-32, CRC-8/MAXIM-DOW, CRC-15/CAN and
  CRC-16/XMODEM, on random messages and on odd bit lengths through
  `CRC_BIT`; the LFSR use against polynomial arithmetic over GF(2) (PRBS7's
  full 127-state period, a 16-bit LFSR); and the register file (pointer,
  rewind, width masking, inversion, reset). **P2**, NRZI + bit stuffing at
  0x16–0x19, against an independent line decoder for USB (zero-toggles,
  a 0 after six 1s), HDLC (a 0 after five 1s, NRZ and NRZI) and CAN (the
  complement after five equal bits): decoded bits equal the data, the
  decoder's stuff slots equal the slots `LINE_STUF` flagged, no rule
  violation; plus a stuff slot ignoring `Rs`. Also the fixed latency of every
  new index (9 for `WCTL CRC_BYTE`, 1 otherwise) over four data sets, no
  flag side effects, and 0x1A–0x1F unassigned. Pin-observable except for
  labelled white-box reads, so it also runs on a gate-level netlist. Driven
  by `klt functional-verification` (`request-primitives.json`);
  `primitives_mutants.py` is its negative-control runner (fourteen single
  RTL defects, each caught by a test meant to catch it). Evidence in
  `records/protocol-primitives/`.
- `uio_pads.py` — the **silicon-true `uio` pad model** (issue #136, DR
  0012): per pin it resolves the design's `uio_oe` / `uio_out`, an
  optional pull-up or pull-down and an optional external driver (the
  peripheral model) into one line, feeds that line back on `uio_in`, and
  records contention (the design and the external driver driving opposite
  values). `i2c_board()` is the wiring the I2C benches use (pull-ups on
  SCL = `uio[2]` and SDA = `uio[3]`, the rest tied low; `spi_board()` is
  the SPI benches' wiring, issue #155) and
  `assert_i2c_open_drain()` the check each I2C run ends with: the design
  drove exactly SCL and SDA, only ever low, without contention. It
  replaces the bench-composed bus (`line = uio_out AND uio_in`, `uio_oe`
  never read) the I2C evidence was minted on until #136. Zero-delay and
  logical: not a claim about pull-up rise time, pad delay or drive
  strength. A helper module, not a bench.
- `test_uio_pads.py` — cocotb bench for the pad model itself, on the real
  top with small programs assembled in memory: input, push-pull and
  open-drain pads at the line and through the core's `IN` path, a
  peripheral holding a released line (not contention), and three real
  fights the detector must report. Driven by `klt functional-verification`
  (see `request-uio-pads.json`).
- `test_uio_pad_resolution.py` — simulator-free unit tests of the
  resolution rule (`uio_pads.resolve_pin`) against a hand-written truth
  table; run by `npm run lint`.
- `uio_pad_mutants.py` — negative controls for the pad path: five defects
  injected into a scratch copy of the top's `uio_oe` logic (the first is
  the pre-DR-0012 `uio_oe = 8'h00`), each of which the I2C benches must
  fail on. None of them changes `uio_out`, so none could change the
  verdict of the old bench-composed bus.
- `test_i2c_fast_write_timing.py` checks the shipped Fast write on the
  four-engine RTL with a 20 ns clock. Replay with
  `klt functional-verification verification/request-i2c-fast-write-timing.json`.
  Two controls must fail. The frozen 70/55 image misses the low minimum on slow
  falls, and an 80/45 image misses the high minimum at 1.5 kΩ / 200 pF. The pad model uses
  one fixed rise time and one fixed fall time on both pulled-up lines per run,
  with an unstretched clock and a reactive open-drain target. The sweep crosses
  20, 120 and 300 ns independently and includes a sub-cycle timing point.
  Each data, ACK/NACK and pre-STOP low lasts 80 cycles from pull to release.
  The fall parameter measures drive to 0.3 VDD. The bench counts the 0.3 VDD
  rising crossing at release, the earliest it can be. Thus the lower bound
  throughout the modeled range is 1,600 − 300 = 1,300 ns. Each high pays for the
  whole delay from release to 0.7 VDD. On an RC pull-up that is 1.42 times the
  30-70 % rise time, so the shortest high is 1,100 − 427 = 673 ns. The period is
  2,700 ns. The frozen 70/55 control uses 120 ns from release to 0.7 VDD
  and 120 ns from drive to 0.3 VDD. The sweep's 120 ns RC rise instead
  gives a 170.515 ns release delay.
  The bench checks START hold, STOP setup and data setup at their respective
  Table 11 thresholds and verifies the controller's ACK sample. This envelope
  describes the finite-slew RTL pad model at the nominal clock. The
  transistor-level audit (`docs/data/spice_pad_audit.json`) simulated
  the 80/55 split at all 27 qualified points (nine loads at three corners).
  The RTL bench also replays the step responses from those points.
- `test_firmware_i2c_ack.py` — the I2C write programs' ACK slots (issue
  #258), on the pad model like its sibling `test_firmware_i2c.py` (which
  it imports and leaves unchanged): statically, each ACK `IN` sits
  strictly inside the ninth SCL high and the ninth high is exactly the
  budget on both address-ACK branch paths; dynamically, early and late
  responders (one cycle after the former low-phase sample, and exactly
  t_SU;DAT ahead of the rise, set-up measured on the line) on both address
  outcomes, with SDA stable while SCL is high and the controller's own
  reading of the data ACK checked through the Z flag (white-box, RTL
  only). Driven by `klt functional-verification`
  (`request-firmware-i2c-ack.json`); `i2c_ack_schedule_mutants.py` is its
  negative-control runner (the original low-phase schedule, per grade and
  slot, assembled into scratch images, must fail the late-response test
  with an assertion). Evidence in `records/firmware-i2c/`.
- `test_boot_rom.py` — cocotb bench for DR 0013 layer 2 (issue #138) on
  the top: the boot ROM, the fetch-source switch and the warm start, and
  target-spec row 14 (c). With `MODE` low at reset the stub straps move no
  pin on a never-written memory; a canary image and random images are
  never run on any strap; a signed image warm-starts on the edge an
  independent model of the boot program predicts, with the reset register
  and flag state; seven corrupted images are rejected; a zero signature
  is refused (the all-zero image and a real image whose CRC is 0x0000,
  issue #168); and zero-padded images with signatures 0x00nn and 0xnn00
  still run. Expected numbers come from
  `BootModel`, an ISA interpreter in the bench that runs the committed
  boot image and shares no code with the RTL or the assembler.
  Pin-observable except for labelled white-box reads (the fetch source and
  the macro's read enable), so it also runs on a gate-level netlist
  (`flow/run-firmware-gate-level.sh --boot-rom`). Driven by `klt
  functional-verification` (see `request-boot-rom.json`);
  `boot_rom_mutants.py` is its negative-control runner (thirteen single defects
  in the RTL and in the boot program, each caught by a test meant to
  catch it). Evidence in `records/boot-rom/`.
- `test_boot_spi.py` — cocotb bench for DR 0013 layer 2, strap `01`, the
  SPI-flash boot (issue #140). The flash is `reference_models/spi_flash.py`,
  an independent behavioural model that answers `0x03` reads from a byte
  image and checks SPI mode 0 on every edge (its own unit tests are
  `test_spi_flash_model.py`, run by `npm run lint`); it sees only the pins
  the design drives, resolved through the pad model with the Pmod's CS
  pull-up. A clean boot is one transaction (`0x03`, address 0, 512 bytes) and
  no violation, and the design's `uio_out`/`uio_oe` equal, on every edge,
  those of `BootModel` (the ISA interpreter of `test_boot_rom.py`) running
  the committed boot image against its own flash model. A blank flash, no
  Pmod (MISO high or low), a flash of zeros, seven images one defect from
  a good one, a shifted and a truncated image, and a valid-CRC image with a
  zero signature are never run and leave every pin an input; the committed
  `uart_tx` and `spi_mode0` programs boot from the flash and are graded by
  their reference models; only `uio[0]`, `uio[1]` and `uio[3]` are ever
  driven, so the PSRAM chip selects stay with the Pmod's pull-ups. Runs on a
  gate-level netlist with `flow/run-firmware-gate-level.sh --boot-spi`.
  Driven by `klt functional-verification` (`request-boot-spi.json`);
  `boot_spi_mutants.py` rebuilds the boot chain from a mutated source per
  defect, so the bench has to see each one in the flash model's record, the
  pins or the outcome. Evidence in `records/boot-spi/`.
- `test_boot_uart.py` — cocotb bench for DR 0013 layer 2's UART load,
  strap `00` (issue #139): a framed image sent on `ui_in[1]` is accepted
  (reply `0x06` + CRC, `RUN 0`, the state a reset leaves) and corrupted
  payloads, bad CRCs, bad lengths (with a consistent count complement, so
  the CRC is what rejects them), a count whose complement does not match
  (answered `15 00 00` before any word is written, issue #211) and a wrong
  magic are never run; the
  host runs at nominal rate and at the row-10 ±2 % edges (with idle bits,
  edge jitter and the unrelated `ui_in` bits toggling), with a sweep past
  them recorded and a 12 %-off negative control; the committed `uart_tx`
  program is loaded over the UART and graded by `reference_models/uart.py`;
  a 256-word image loads and warm-starts; strap `11` and a failed warm
  start fall through to the loader. `uart_boot_host.py` is the independent
  host model (own CRC, own line timing, no import from `firmware/`); the
  bench asserts that it and `firmware/tools/loadseq.py` frame the same
  bytes. Pin-observable except labelled white-box reads (the fetch source,
  program-memory contents), so the pin checks run on a gate-level netlist
  (`flow/run-firmware-gate-level.sh --boot-uart`); the two long runs are
  RTL-only. Driven by `klt functional-verification` (see
  `request-boot-uart.json`); `boot_uart_mutants.py` is its negative-control
  runner (eight single defects in the boot ROM, each caught by a test meant
  to catch it; the eighth, the count-complement check removed, is caught by
  `test_boot_uart_count_alias.py`). Evidence in `records/boot-uart/`.
- `test_boot_uart_count_alias.py` — RTL regression for DR 0013 finding F8
  (PR #210 review), resolved by issue #211. Before #211 the count byte was
  not covered by anything, so the valid image `[0xF000, 0x13C1]`
  (`a5 01 f0 00 13 c1 00 00`) with count bit 0 flipped was **accepted and
  run** as the one-word image `[0xF000]`; the module pinned that (records
  `20261010-164351-57c5c8c` and `20261010-172329-f8428aa` in
  `records/boot-uart/`, kept as the evidence of the old behaviour). Since
  #211 the frame carries `~(N-1)` after the count, and the module asserts
  **rejection**: the F8 frame `a5 00 fe f0 00 13 c1 00 00` and every other
  single-bit flip of the count byte and of the complement byte (16 frames)
  are answered `15 00 00`, nothing is written and the core never leaves the
  ROM; the valid frame is accepted and run before them and, with no reset,
  after a rejected one. Driven by `request-boot-uart-count-alias.json`;
  evidence in `records/boot-uart/` (the records whose request is that file).
- `test_reset_power_up.py` — **gate-level only** cocotb bench for
  target-spec row 14 / `spec/verification-plan.md` section 8 (issue #131):
  reset, power-up and reselect on the LibreLane netlist. Every flop of the
  netlist is forced to X or to a seeded random value (through its own `D`
  pin and one real clock edge, so the PDK UDP holds it), the SRAM array
  gets X or random words, the design runs on that state, and only then is
  `rst_n` pulsed. Per edge: no X on a pin and every pin at its reset value
  (`[row14-b]`), every flop at its reset value in reset and none X after
  (`[row14-a]`), the fetch source never leaves the boot ROM and the SRAM is
  read only as data (`[row14-c]`); across the all-X run and 8 seeds the
  whole flop trace is bit-identical. Also: a canary SRAM image is never
  executed, and the reselect cycle (load, run, power-cycle, reset without
  reload = safe idle, power-cycle, reload, run) repeats the first run edge
  for edge. Driven by `flow/run-reset-power-up-gate-level.sh`, not by
  `klt functional-verification` (no request file: klt has no gate-level
  initial-state control). Evidence in `records/reset-power-up/`.
- `reset_coverage.py` / `reset_coverage_justifications.json` — the
  reset-coverage listing of section 8: classifies every state element of a
  netlist (from the PDK's own cell models, not names) as reset from
  `rst_n` alone or not, and fails on any non-reset element the
  justification file does not explain, or on a justification that names
  nothing. `test_reset_coverage.py` is its stdlib self-test (`npm run
  lint`).

**Host obligation after deselect (target-spec row 14; organizers'
2026-10-09 update).** Deselecting the design powers it down: the program
memory's contents are lost, and nothing on the chip restores them. After
every select the host must pulse `rst_n` and reload the program (a serial
load with `MODE` high, DR 0001 layer 1; or, once they exist, a boot
loader DR 0013 layer 2 names). A reset *without* a reload is safe but
useless: the core runs the boot ROM, which on strap 00 waits in the UART
loader (issue #139: TX idles high, no `uio` pin is driven, `uio_out` reads
its 0xFF guard) and on strap 01 halts in the SPI stub with every pin at its
reset value (on strap 10 it first checks the memory and runs it
only if it holds a signed image, which power-up contents are not, short
of DR 0013's all-zero weak case, which since #168 is refused for its zero
signature) — `test_reset_power_up.py::test_reselect` shows this on
gates. The host-side loader is issue #118.
- `test_program_memory.py` — cocotb testbench for
  `rtl/protocol_program_memory.v`, the program memory and serial
  load-phase logic (target-spec row 6, issue #19): loads known programs
  serially and reads them back through the module's fetch port, pinning
  the load protocol's DR 0001 contracts (MSB-first shift, commit-on-16th-
  bit-edge, mid-word discard, no mid-run re-entry, 256-word saturation).
  Driven by `klt functional-verification` (see
  `request-program-memory.json`).
- `program_memory_driver.py` — the shared pin driver for the two
  module-level `protocol_program_memory` benches (`test_program_memory.py`
  and `test_firmware_roundtrip.py`, issue #486): reset release with MODE
  pre-driven and the run-phase ports tied idle, the MSB-first
  one-bit-per-edge serial shift with the MODE drop on its own edge, the
  synchronous fetch read, and the post-NBA registered-output read. Each
  bench imports what it uses and keeps its own assertions;
  `test_loadseq.py` deliberately drives its own pins and imports nothing
  from here. Not a testbench itself (`klt functional-verification` never
  names it); hashed as a provenance input by both benches' records.
- `test_protocol_models.py` — constrained-random reference-model
  validation bench (verification-plan.md §4, issue #25): drives the
  `reference_models/` package's independent UART/SPI/I2C models with
  seeded constrained-random legal traffic plus deterministic negative
  controls, under a recorded seed mirrored into the request. The cocotb
  toplevel is the declared fixture `duts/model_validation_top.v` — this
  bench validates the models, not any RTL; the DUT-facing suites that will
  one day check the core's firmware through these same models are issues
  #18/#22/#23's follow-on scope. Driven by `klt functional-verification`
  (see `request-protocol-models.json`).
- `classifier/` — labelled bus recordings and the scorer for the
  classifier contest (issue #864, epic #862; `classifier/README.md`). A
  trace is up to four logical wires (`traces.py`: initial level plus
  whole-nanosecond edges, a label, the transmitter's bit time, a source
  name, an optional sample period and optional protocol switches) split
  into what a classifier sees (`trace.waveform()`: the wires and the length
  of the watch, nothing else) and the label side. `generate.py` builds the
  training and test sets from the `reference_models` encoders;
  `independent_source.py` is a second, independently written source that
  feeds 40 % of the test set and never the training set;
  `channel.py` records either through a start inside the first frame,
  swapped or unused wires, jitter and glitches; `baselines.py` holds the
  two trivial classifiers; `score.py` judges one `Result` per trace
  (trace id, answer, commit time) into a confusion matrix, Wilson-bounded
  rates and the median and 95th-percentile time to recognition, and scores
  protocol switches. `test_set.json` pins the seeds and SHA-256 of the test
  and switch sets; the traces themselves are not committed (DR 0022), and
  `test_classifier_traces.py` regenerates them and fails on any difference.
  `test_classifier_score.py` are the scorer's hand-computed cases.
  `sigrok_import.py` (issue #878) imports real-world logic-analyser
  captures from `sigrokproject/sigrok-dumps` at pinned commit
  `0ad13477abc959d37fc9a5acbd23901c371c9c76` (`https://github.com/sigrokproject/sigrok-dumps`)
  into the same `Trace` format (credit: the **sigrok project** and the
  `sigrok-dumps` capture contributors, who dedicated the public-domain
  dumps used here). Neither raw `.sr` archives nor converted real-capture
  trace sets are committed (DR 0022); instead, `sigrok_manifest.json`
  records every inspected capture's SHA-256, source folder, device group,
  public-domain licence basis, channel-to-wire map, verified label (with
  DMX512 counted as `uart`), decode evidence, and split or drop reason
  (including the `>= 3.0` samples-per-shortest-pulse drop rule and
  per-folder licence exclusions), and `final_exam_folders.txt` holds back
  disjoint device-grouped source folders per protocol before any
  classifier trains (with CAN and WS2812 reported strictly as integer
  counts, never percentages). `test_sigrok_import.py` is its offline
  synthetic-fixture and manifest self-test.
  Simulator-free: `python3 verification/test_classifier_traces.py`,
  `python3 verification/test_classifier_score.py`,
  `python3 verification/test_sigrok_import.py` (all three in `npm run lint`).
- `classifier_study/pilot.py` — the Phase 1 **pilot** of epic #909 (issue
  #910): four arms (direct, distilled, compressed, direct with the same rules)
  at 128 and 256 words, one shared kernel, 10 seeds, fixed plan in
  `classifier_study/PILOT_PLAN.md`, results in `records/classifier-pilot/`.
  Simulator-free self-test: `python3 verification/test_classifier_study.py`
  (in `npm run lint`).
- `classifier_study/` — the shared study harness for epic #909
  (*"Compress or Train Small? Fitting a Classifier into 256 Instructions"*,
  issue #917; `classifier_study/README.md`). `harness.py` defines the
  uniform `StudyMethod` / `ExportedIntegerModel` interface (`train` on
  `TrainSplits` without `test`, then `export_integer_model()`), builds
  study-only protocol trace splits from `classifier/generate.py` with seeds
  disjoint from the contest's, accepts `#920`'s `second-task-split 1`
  sequence splits (`load_second_task_dataset`), refuses `#869`'s frozen
  contest seeds and held-out sets (`ContestFenceError`), enforces trial and
  CPU-time tuning budgets (`TuningBudgetExceededError`, never silently
  shortening runs), scores protocol splits through `classifier/score.py`,
  and writes deterministic plain-data files (`result.json`, `model.json`,
  `answers.jsonl`, `program.asm`) with timing kept apart in `timing.json`.
  `export.py` generates DR 0001 / DR 0012 ISA firmware, packs 8-bit table
  entries two per 16-bit word (rounded up), measures deployable `<= 256`-word
  models directly with `firmware/tools/asm.py`, and marks `> 256`-word
  ablation candidates `modelled` (refusing any candidate over `word_budget`).
  `equivalence.py` exhaustively checks every declared update sub-step across
  all quantised inputs and states on `reference_models/isa.py::Machine`
  (against the ISA model, not the RTL; failing rather than sampling if a
  domain exceeds `max_combinations`). Includes `DirectScoreTableMethod` and
  a `tiny` configuration finishing in a few seconds. `compress.py` (issue
  #918) adds the Phase 1 unconstrained large ceiling model
  (`LargeModelMethod`), five independently toggleable compression steps
  (`prune_inputs`, `prune_units`, `apply_rules`, `quantise`, `repair`)
  logged strictly on the study `validation` split with pre-export parameter
  counts/bits kept separate from measured `firmware/tools/asm.py` instruction
  words, exhaustive enumeration for static rules and validation disagreement
  rates for approximate rules (including temporal models), the shared-rule
  control arm (`DirectWithRulesMethod` counting assembled rule code in its
  `word_budget`), `DistilledScoreTableMethod` trained on the large model's
  soft outputs on `splits.train` only, and the committed plain-data
  `phase1_step_log.json` and `phase1_rules.json` manifests (no bulk weights
  or traces, DR 0022). Simulator-free standard-library self-tests:
  `python3 verification/test_study_harness.py` and
  `python3 verification/test_classifier_compress.py` (both in `npm run lint`).
- `reference_models/` — the §4 independent reference models (pure Python,
  sharing no code with `src/`/`rtl/`): `waveform.py` (piecewise-constant
  signal abstraction), `uart.py` (8N1 + per-frame drift measurement
  against row 10's ~2% bound, on two observables: the frame's last
  in-frame edge, and since issue #97 the start-to-start pitch to a
  following frame; see the isolated-frame limitation below), `spi.py` (Motorola-convention modes 0-3 +
  row 11's f_clk/4 ceiling), `i2c.py` (NXP UM10204 Table 10 timing checks
  directly, both modes, repeated-START + clock-stretching aware), and
  `stimulus.py` (the constrained-random generators and deterministic
  negative controls).
- **UART timing: what the model can see (issue #97).** Drift is only
  measurable where the transmitter puts an edge. The last-edge
  measurement scales with the last edge's bit index, so for payload 0xFF
  (no edge after the bit-1 rise) a frame with a nominal start and first
  data bit reads 0 % drift whatever its later bits do. The frame-pitch
  measurement sees the whole frame, stop bit included, but needs a
  following frame: a short pitch always fails; a long pitch fails only on
  a stream the caller declares back to back
  (`UartDecoder(baud, back_to_back=True)`), since otherwise it is a legal
  idle gap. **An isolated frame, or one followed by idle, is graded on its
  last edge alone**: a caller that needs row 10's bound to mean something
  must use a payload with a late edge (e.g. 0x5A) or a back-to-back
  stream. `test_protocol_models.py` asserts this limitation as documented
  behaviour; the random regression sends half its multi-frame UART
  programs back to back and fails a 0xFF stream with 3-cycle-long bits on
  pitch.
- `_dut.py` — a `reset(dut)` coroutine that **no bench imports** (see the
  module's own docstring and DR 0013). Each bench resets through its own
  loader (`test_protocol_emulator.load_program`, which `test_firmware_*.py`
  import) or its own MODE-low reset (`test_boot_rom.py`). It is kept only
  because it is a hashed provenance input of the `post-layout-sdf-regression`
  and `reset-pin-through` records; deleting it is deferred to the next
  re-mint of those records.
- `request-protocol-emulator.json` — `klt functional-verification` request
  driving `test_protocol_emulator.py` against
  `src/tt_um_2amlogic_protocol_emulator.v` via Icarus.
- `request-program-memory.json` — `klt functional-verification` request
  driving `test_program_memory.py` against
  `rtl/protocol_program_memory.v` via Icarus.
- `test_firmware_roundtrip.py` — cocotb round-trip bench for the DR 0003
  firmware toolchain (issue #22): re-assembles the committed
  `firmware/asm/demo_roundtrip.asm` and checks the committed
  `firmware/build/` artifacts match byte-for-byte, serially loads the
  committed image through `protocol_program_memory`'s DR 0001 load phase,
  reads every word back through the fetch port (the assembler's encoding
  and the RTL agreeing), and cross-checks the committed cycle-accounting
  report against cycle arithmetic decoded independently from the image
  words. Driven by `klt functional-verification` (see
  `request-firmware-roundtrip.json`).
- `request-firmware-roundtrip.json` — `klt functional-verification`
  request driving `test_firmware_roundtrip.py` against
  `rtl/protocol_program_memory.v` via Icarus.
- `test_loadseq.py` / `request-loadseq.json` — issue #118: replays the
  operations `firmware/tools/loadseq.py` generates (via
  `loadseq_playback.iter_ops`, clock driven by the operations themselves, no
  reuse of the other benches' loader helpers) on `protocol_program_memory`
  and reads every word back through the fetch port: all committed
  application images, 1 word, the 256-word boundary, reload, plus byte-swap,
  bit-reversal and missing-latch-edge mutants that must read back as
  mutated. `test_loadseq_top.py` / `request-loadseq-top.json` checks the
  MODE-drop/run transition at the pins of the submitted top. Simulation
  evidence only; nothing here was run on a board.
- `request-protocol-models.json` — `klt functional-verification` request
  driving `test_protocol_models.py` against the declared fixture
  `duts/model_validation_top.v` via Icarus, carrying the recorded seed.
- `test_firmware_uart.py` — the **DUT-facing** UART bench (issue #71, part
  of #23; target-spec rows 1 and 10): loads the committed
  `firmware/build/uart_tx.hex` onto the real top over the serial
  load-phase pins (reusing `test_protocol_emulator.py`'s `load_program`,
  not a second copy of it), runs it for its statically known cycle count,
  captures the TX pin (`uo_out[0]`) every clock edge into a
  `reference_models/waveform.py` `Signal`, and hands that waveform to the
  **independent** `reference_models/uart.py` — `UartDecoder` recovers the
  bytes and measures the frame timing, `check_frame` grades it against
  row 10's drift bound. Bit-period timing is asserted in **core cycles**;
  the ns/baud mapping is arithmetic at target-spec row 4's *unconfirmed*
  clock and the bench says so. Two negative controls (the model's own
  `encode_slow_frame`, and a 1.025×-stretched copy of the DUT's own
  captured waveform) must fail `check_frame`. Its `capture_pin_bits()` /
  `CapturedPin` scaffolding is protocol-agnostic and is what the SPI and
  I2C sub-issues of #23 are expected to reuse. Driven by `klt
  functional-verification` (see `request-firmware-uart.json`); evidence in
  `records/firmware-uart/`.
- `request-firmware-uart.json` — `klt functional-verification` request
  driving `test_firmware_uart.py` against
  `src/tt_um_2amlogic_protocol_emulator.v` (plus the two `rtl/` modules
  and the vendored macro model) via Icarus.
- `test_random_regression.py` — the **seeded constrained-random DUT
  regression** (issue #93; verification-plan §4, target-spec row 8):
  `firmware_templates.py` renders assembler source from templates (UART TX
  payload/bit period, SPI mode 0-3 / bursts / rate, I2C write
  grade/address/data) from one recorded seed; the bench assembles each
  program with the DR 0003 assembler, loads it through the real load-phase
  pins, runs the core, and grades the pin waveform with the existing
  independent models. Default 20 programs per protocol; a larger sweep is
  opt-in via `RANDOM_REGRESSION_CASES=<n>`. `RANDOM_REGRESSION_ARTIFACT_DIR`
  makes it write the generated `.asm`/`.hex`/`.cycles.txt`, `verdicts.json`
  and `coverage.json` (this is how the record's artifacts were made). Mutated
  templates run on the DUT as negative controls. Covers UART TX, SPI, I2C
  write, and (issue #104) the I2C write/repeated-START/read family with
  seeded peripheral clock stretching. Issue #192 adds UART RX: the committed
  50 / 434 / 5,208 cycles-per-bit receive programs run unchanged while the
  seeded part is the stimulus on `ui_in[1]` (payload class, in-bound
  +-2 % rate error / jitter, spacing), built and graded with
  `test_firmware_uart_rx.py`'s helpers and the independent UART model
  (received byte on `uo_out`, framing flag, cycle-exact sample spacing,
  sample position in the sender's bit); these legs run last so the long
  low-baud simulation does not shift the other legs' absolute times. Its
  negative controls (a receiver with one inter-sample WAIT stretched, and a
  sender +-10 % off per bit) must be rejected for sample spacing and for a
  wrong byte / out-of-bit sample respectively. All of this is RTL,
  zero-delay evidence: not SDF, not pad electrical behaviour, and not a
  measured wall-clock baud. Both I2C
  families run on the pad model (`uio_pads.py`, issue #136). Driven by `klt
  functional-verification` (see `request-random-regression.json`, whose
  `random_seed` the bench asserts equal to its `RECORDED_SEED`); evidence in
  `records/random-regression/`.
- `flow/run-firmware-gate-level.sh` (issue #192) runs `test_firmware_uart_rx`
  by default alongside the UART TX, SPI and I2C benches on the LibreLane
  netlist (zero-delay; WAIT-counter stuck-at control). No SDF, no pad
  electrical behaviour, no measured wall-clock baud.
- `firmware_templates.py` / `test_firmware_templates.py` — the generator
  (pure Python, no simulator) and its simulator-free unit tests (determinism,
  prefix-stability of larger sweeps, bounds, zero-warning assembly, cover-bin
  reachability, seed mirrored into the request, committed firmware fresh);
  run by `npm run lint`:
  `python3 verification/test_firmware_templates.py`. To regenerate a failing
  case: `python3 verification/firmware_templates.py --seed S --out DIR`.
- `reference_models/isa.py`, `isa_lockstep_gen.py`, `test_isa_lockstep.py`,
  `test_isa_model.py`, `isa_lockstep_mutants.py`, `request-isa-lockstep.json`
  — the **ISA reference simulator and lockstep co-simulation** (issue #152;
  verification-plan §4.1). `reference_models/isa.py` is a table-driven
  instruction-set simulator written from DR 0001, DR 0012 and DR 0015 alone (it
  imports nothing from `rtl/`, `firmware/tools/asm.py` or any bench); it
  emits one trace row per clock edge. `isa_lockstep_gen.py` draws seeded,
  terminating-by-construction programs (forward-only branches plus bounded
  loops, a static edge cap, a short `RUN`-into-just-written-code tail) and
  owns the counted coverage-bucket gate. `test_isa_lockstep.py` loads each
  program over the real serial load phase and compares, on **every** edge of
  the run phase, `pc`, `R0..R3`, `Z`, `C`, `halted` (hierarchy into
  `dut.u_core`) and `uo_out` / `uio_out` / `uio_oe` (pins) against the ISS,
  including `WAIT` stall edges, two-cycle control accesses and the idle edges
  after `HALT`; a mismatch prints seed, program index, edge, field and both
  values, and `ISA_LOCKSTEP_SEED=<s> ISA_LOCKSTEP_ONLY=<i>` replays it. The
  seed set, program count and coverage thresholds live in the request
  (`options.random_seed`, `options.isa_lockstep`) and are asserted equal to
  the bench's constants. Scope: programs run from program memory after a
  serial load; boot-ROM / warm-start / SPI-boot fetch is owned by
  `test_boot_rom.py` / `test_boot_spi.py`; the compare is RTL-only
  (gate-level lockstep is deferred). The four details DR 0001 leaves open
  (SUB `C` polarity, `SHF` and `Z`, logic ops and `C`, the `SHF` fill bit)
  are labelled in `isa.OPEN_DETAILS` and ruled, as the RTL behaves, by DR
  0016 (Proposed, issue #203); `test_sub_carry_polarity_pin` checks the SUB
  `C` polarity on its own. `test_isa_model.py` is the simulator-free unit-test suite (hand-
  computed expectations; also the generator, the coverage gate and the
  ISS-vs-assembler cycle cross-check), run by `npm run lint`:
  `python3 verification/test_isa_model.py`. `isa_lockstep_mutants.py` is the
  negative-control runner (10 single-defect copies of the core, each caught by
  the lockstep). Driven by `klt functional-verification` (see
  `request-isa-lockstep.json`); evidence in `records/isa-lockstep/`.
- `test_firmware_uart_rx.py` — the DUT-facing UART **receive-path and
  low-baud** bench (issue #91, rows 1 and 10): committed `uart_rx*.asm`
  receivers (50 / 434 / 5,208 cycles per bit) driven by waveforms from
  `reference_models/uart.py` with bounded edge jitter and +-2 % rate
  error, byte and cycle-exact sample timing checked at the pins, plus the
  nested-`WAIT` `uart_tx_9600.asm` (5,208) and `uart_tx_115200.asm` (434,
  issue #281) transmitters judged by `UartDecoder`;
  negative controls included. Driven by `klt functional-verification` (see
  `request-firmware-uart-rx.json`); evidence in
  `records/firmware-uart-rx/`.
- `test_firmware_ws2812.py` — the **row-13** bench (issue #141 part 2; the
  protocol choice is DR 0018, made after DR 0017's ISA freeze): the committed
  `firmware/asm/ws2812.asm` drives a WS2812 data line on `uo_out[7]`, and
  `reference_models/ws2812.py`, a WS2812B receiver written from the datasheet
  alone, measures every high and low pulse in ns (20 ns clock = row 4's
  unconfirmed target), classifies each bit, grades every pulse against the
  datasheet windows (T0H/T1H/T0L/T1L ±150 ns, bit period 1.25 µs ±600 ns,
  reset above 50 µs), splits frames at resets, rebuilds the GRB pixels and
  compares them with the table the test loaded: the committed 8-pixel frame,
  and seeded random tables of 1 to 73 pixels (73 fills program memory). Pulse
  widths are also asserted in cycles against the committed cycle report.
  Negative controls: three mutant programs assembled in memory (T1H 32
  cycles = 640 ns, a dropped bit, a 5.5 µs reset), each rejected for its own
  reason, and the golden capture stretched ×1.2. `test_ws2812_model.py` is the
  model's simulator-free self-test (`npm run lint`). Pin-only, so it also runs
  on the gate-level netlist with `flow/run-ws2812-gate-level.sh` (its own
  runner, so the live `firmware-gate-level` records that hash
  `flow/run-firmware-gate-level.sh` stay live), whose negative control is the
  `\u_core.wait_cnt[0]` stuck-at fault. Driven by `klt
  functional-verification` (`request-firmware-ws2812.json`); evidence in
  `records/firmware-ws2812/` and `records/firmware-ws2812-gate-level/`.
- `test_firmware_can.py` and `test_firmware_can_pair.py` — the **CAN 2.0A**
  benches (issue #450 and issue #871). The first runs the committed
  `firmware/asm/can_2a.asm` on one chip against a scripted other end, graded
  by `reference_models/can_2a.py`; the second runs **two copies of the chip
  on one simulated bus, each on its own clock** (`duts/can_pair_top.v`, a
  bench-only wrapper), through a wired-AND transceiver-pair model (160 ns
  round trip, a bench-controlled transceiver enable per node) with no
  scripted other end: copy B is released first, transmits unACKed (`0x61`)
  and listens; copy A is released later and gets B's ACK (A `0x41`,
  B `0xC1`). The bus waveform is decoded by the model (each transmitter on
  its own bit time; an ACKed frame through its CRC sequence, its ACK
  checked on the bus directly). Negative controls: a listener generated
  from `gen_can_2a.py` with the wrong CRC polynomial (`0x61`/`0xC3`, no
  ACK) and B disconnected in a named wire bit (before the ACK slot: B
  `0xC5`, A `0x61`; after it: A `0x41`). `test_clock_mismatch_bounds`
  pins the measured clock-mismatch range;
  `request-firmware-can-pair-sweep.json` runs the 126-point sweep that
  measured it (evidence only, not in the per-PR gate). Driven by `klt
  functional-verification` (`request-firmware-can.json`,
  `request-firmware-can-pair.json`); evidence in `records/firmware-can/`.
  RTL simulation only.
- `test_firmware_ps2.py` — the **row-13 stretch** bench (issue #235; the
  protocol choice is the dated note of 2026-10-11 in DR 0018, made after DR
  0017's ISA freeze): the committed `firmware/asm/ps2_device.asm` plays a PS/2
  keyboard/mouse device on `uio[2]` (CLK) and `uio[3]` (DATA), open-drain,
  and the bench plays the host. `reference_models/ps2.py`, written from
  Chapweske's description alone, is a passive bus monitor: it takes the
  resolved line levels plus what the host is pulling, and grades the clock
  widths (30 to 50 µs), data setup and hold against the clock, the 50 µs
  hold-off, the inhibit-and-resend rule, the request-to-send response, the
  ACK turnaround and the release after it, and the bench's host driver too.
  The lines come from the silicon-true pad model (`uio_pads.py`, pull-ups on
  both lines, the other six `uio` pins tied low), so the bench also asserts no
  contention, only CLK and DATA enabled, and both only ever driven low.
  Scenarios: the power-up BAT frame, eight echoed host bytes, bad parity and
  stop bits answered 0xFE, inhibits after clock 1, 4, 10 and 11, a bus held
  inhibited from reset, a request to send before the BAT code is out, and a
  host that abandons its own transfer. Negative controls: seven mutant
  programs (no inhibit check, a hold-off of 18 polls, no ACK, late and early
  data, even parity, `UIO_DIR` instead of `UIO_OD`), an unchecked host parity
  (caught by the byte comparison), and the golden log re-graded with its DATA
  edges moved. `test_ps2_model.py` is the model's simulator-free self-test
  (`npm run lint`). Pin-only, so it also runs on the gate-level netlist with
  `flow/run-ps2-gate-level.sh` (its own runner), whose negative control is the
  `\u_core.wait_cnt[0]` stuck-at fault. Driven by `klt
  functional-verification` (`request-firmware-ps2.json`); evidence in
  `records/firmware-ps2/` and `records/firmware-ps2-gate-level/`.
- `test_firmware_swd.py` — the SWD **probe** bench (issue #452; the
  protocol choice is the dated note of 2026-11-19 in DR 0018, fourth
  revision, made after DR 0017's ISA freeze): the committed
  `firmware/asm/swd_probe.asm` (256 words, table-driven; issue #500
  extends it from the 227-word IDCODE-and-DP-read fallback to one AP
  memory-word read) plays the debug host on
  `uio[2]` (SWCLK) and `uio[3]` (SWDIO), push-pull with SWDIO released at
  each turnaround, and the bench plays the target.
  `reference_models/swd.py`, written from Arm's ADIv5 description and
  pyOCD's observable connection shape (constants marked "confirm" as DR
  0018 records), is an *interactive* target: it takes SWDIO at the
  turnaround rise, advances it on every subsequent rise (the
  aggressive-but-legal IHI 0031 B4.3.1 corner), releases after the response,
  and in the same pass grades the 50-clock line resets, the 0xE79E switch,
  the idle clocks, every request field (start/stop/park and the even
  request parity), the turnaround releases and re-drives, the 33-bit write
  data (value, even parity, SWDIO driven), host SWDIO stability across
  rising edges, and the eight trailing idle clocks. Its `MemAp` decodes the
  requests against a DP and one MEM-AP: SELECT and TAR have no reset value,
  the DRW read is *posted* (it returns the read buffer's previous value,
  deliberately different from the word) and only DP RDBUFF returns the
  addressed word; the MEM-AP's word-access starting state (CSW.Size = word,
  no auto-increment) is documented in the model. The lines come from the
  silicon-true pad model (`uio_pads.py`, pull-up on SWDIO as ADIv5
  requires, SWCLK pulled low, the other six `uio` pins tied low), so a
  probe that keeps SWDIO driven into a response phase is reported as
  contention. The golden run decodes the five requests (0xA5, 0xB1, 0x8B,
  0x9F, 0xBD), checks both write payloads from the pads (SELECT
  0x00000000, TAR 0x20000004, each with its even parity), and the probe's
  `uo_out` report bytes read back the IDCODE, the stale posted value
  0xA5A5C3C3 from the DRW read and the addressed word 0xCAFEF00D from
  RDBUFF, each with ACK OK (wire order 1,0,0) and even parity, with the
  per-phase SWCLK widths held to the committed figures and 356 rising
  edges. Negative controls (each rejected for its own reason): a 49-clock
  first reset, a flipped switch bit, a missing turnaround release
  (contention), an inverted request parity bit (no response), a flipped
  SELECT or TAR write-data parity bit (`write-parity`, the write discarded
  and the later access failing for it), a broken ACK-to-write-data handoff
  (`write-data-not-driven`), a 3-clock trailing idle, the ACK branch
  removed and SWDIO driven on the return turnaround cycle; and
  model-configured runs where each of the five transactions in turn is
  answered WAIT (wire 0,1,0) or FAULT (0,0,1): the probe reports the ACK,
  leaves the return turnaround released, re-drives SWDIO low and ends the
  transfer, no retry, a rejected write changes no model state and the
  memory word never appears. `test_swd_model.py` is the model's
  simulator-free self-test (`npm run lint`). Driven by `klt
  functional-verification` (`request-firmware-swd.json`); evidence in
  `records/firmware-swd/` (RTL only; no gate-level run is claimed).
- `test_firmware_modbus.py` — the Modbus RTU **server** bench (issue
  #446, multi-protocol extra credit): the committed 236-word image
  (`modbus_rtu.asm`, 8N2 at 434 cycles/bit) is loaded over the real
  serial load-phase pins and spoken to as a Modbus master — requests
  driven on `ui_in[1]`, responses captured off `uo_out[0]` with the
  RS-485 driver-enable window on `uo_out[1]`. Every response is judged
  by the independent model `reference_models/modbus_rtu.py` (its own
  table-driven CRC-16, 8N2 decoder and server behaviour for the fixed
  two-register map): bytes, per-bit slot stability against the stated
  +-2.5% bound, character pitch within 4,774+-12 cycles, the 3.5
  character response latency, and the DE discipline. Coverage: 0x03
  reads, 0x06 writes with read-back, bad CRC / wrong address /
  unsupported function / bad count / bad register all met with silence
  (with liveness proofs between), a truncated frame and the two-frame
  resync the recorded no-inter-character-timeout cut implies, and a
  retimed negative control (1.04x: bytes decode, timing fails).
  `test_modbus_rtu_model.py` is the model's simulator-free self-test
  (`npm run lint`). Driven by `klt functional-verification`
  (`request-firmware-modbus.json`); evidence in
  `records/firmware-modbus/` (RTL only; no gate-level run is claimed).
- `classifier_study/second_task/` — the **second task** of the
  compress-or-train-small study (issue #920, epic #909), a time-series
  classification unrelated to protocols. `CRITERIA.md` was committed first
  and alone; `CANDIDATES.md` scores four public datasets against it from
  their published descriptions only, with no model run and no published
  accuracy used, and chooses UCI 240 (Human Activity Recognition Using
  Smartphones); a dated note records that the archive's own licence terms
  are stricter than the repository page's. `importer.py` (standard library
  only) fetches the archive, checks it against the SHA-256 in
  `source.json`, drops overlapping windows, splits by subject with the
  source's held-out subjects as test, quantises to 16 levels with a map
  fitted on the training split, and writes the train, validation and test
  files `FORMAT.md` describes (the loader `read_split` is for #917). The
  splits live under `cache/`, are rebuilt from the committed URL, hash and
  seed, and are not committed (DR 0022). `test_second_task_import.py` is
  its simulator-free self-test on a made-up copy of the dataset's layout
  (`npm run lint`): same seed, same bytes; no group or sequence in two
  splits; overlapping windows dropped; the limits of `CRITERIA.md` refuse
  what breaks them; a wrong hash refused.
- `bus_devices/`, `test_bus_devices.py`, `test_bus_devices_i2c_spi_ws2812.py`,
  `test_firmware_bus_devices.py`, `test_firmware_bus_devices_i2c_spi_ws2812.py` —
  the **reactive simulated bus devices** (issues #879 and #884, epic #862 Phase 1):
  `bus_devices/can_node.py` (`CanBusNode`), `bus_devices/uart_terminal.py`
  (`UartTerminal`), `bus_devices/i2c_devices.py` (`I2cController`, `I2cTarget`),
  `bus_devices/spi_devices.py` (`SpiController`, `SpiDevice`), and
  `bus_devices/ws2812_strip.py` (`Ws2812Strip`) hold live edge-by-edge
  conversations on their own seeded picosecond time-bases
  (`bus_devices/timebase.py`: configurable `clock_offset_ppm` and uniform
  per-edge `jitter_ns`, independent of the core clock). To prevent circular
  validation, none of the devices imports an encoder, stuffer, or CRC routine
  from `reference_models/`; instead, `CanReceiver`, `UartDecoder`,
  `i2c.check_transfer`, `spi.check_burst`, and `Ws2812Decoder` grade device
  traffic (with `Ws2812Strip` and `Ws2812Decoder` cross-checked for receiver
  equivalence on good and malformed waveforms) and reject deliberately broken
  variants (`bad_crc`, `no_stuff`, `dominant_delimiter`, `timing_stretch`,
  `missing_stop_bit`, `rate_error_slow`, `short_stop_setup`, `overspeed_clock`,
  `short_start_hold`, `sda_change_while_scl_high`, `stuck_sda_low`,
  `wrong_cpol_idle`, `partial_byte_7bits`, `over_ceiling_sclk`,
  `bit_reversed_lsb_first`, `wrong_cpha_shift`, `rgb_order`,
  `miscalibrated_clock_40pct`). All devices remain passive while `rst_n == 0`
  or `MODE` (`ui_in[7]`) is `1`, check peer/chip replies without helping a
  broken frame, and record up to four logical wires into `waveform.Signal`-backed
  and `#864` `classifier.traces.Trace` recordings (`bus_devices/recorder.py`,
  keeping classifier `Waveform` views free of labels, bit rate, and seed
  metadata). `bus_devices/swap_demo.py` swaps the active bus device mid-run from
  CAN to UART and reports both halves. `test_bus_devices.py` and
  `test_bus_devices_i2c_spi_ws2812.py` are the simulator-free self-tests
  (`npm run lint`); `test_firmware_bus_devices.py`
  (`request-firmware-bus-devices.json`) runs `CanBusNode`, `UartTerminal`, and
  the mid-run swap against `tt_um_2amlogic_protocol_emulator`, and
  `test_firmware_bus_devices_i2c_spi_ws2812.py`
  (`request-firmware-bus-devices-i2c-spi-ws2812.json`) runs all five Phase 1
  devices against `tt_um_2amlogic_protocol_emulator`: `I2cTarget` (both UM10204
  Standard-mode 100 kHz class and Fast-mode 400 kHz class on DR 0010 Pmod
  `uio[2..3]` zero-delay `uio_pads.i2c_board` with live clock stretching on
  `i2c_{std,fast}_sr_poll.hex`; note `#821`'s finite-rise-time margin shortfall
  on fixed-count images), `I2cController` (both UM10204 Standard-mode 100 kHz
  class and Fast-mode 400 kHz class on DR 0030 bus-row `uio[6..7]` zero-delay
  `uio_pads.i2c_board` against `i2c_target.hex` with write + repeated-START +
  read complement verification and live 513-cycle SCL clock stretching),
  `SpiDevice` (all four Motorola modes `spi_mode{0..3}.hex` plus
  `spi_mode0_burst3.hex` on DR 0010 Pmod `uio[0..3]` `uio_pads.spi_board`),
  `SpiController` (all four Motorola modes against `spi_device_mode{0..3}.hex`
  on DR 0030 bus-row `uio[4..7]` at `1,000 ns`/bit = 50 core cycles/bit,
  respecting the 34/38-cycle SCLK rate ceiling and verifying stateful
  `prev_mosi ^ 0x5A` MISO replies), and `Ws2812Strip` (`ws2812.hex` on
  `uo_out[7]`), with evidence in `records/firmware-bus-devices/`.
- `formal/` — the §2 formal-properties leg (issue #24, distinct from the
  cocotb legs above: no `klt`, no PDK, no simulator — a Yosys+SMTBMC model
  checking harness). `formal/no_data_dependent_latency.sv` is
  verification-plan §2.1's property of record (a port-only SVA monitor
  over DR 0001's latency table, binding to the core-datapath signals the
  landed program memory already fixes); `formal/fixtures/` holds the
  conformant timing-contract shell and the data-dependent early-out mutant
  that qualify the property (pass / must-fail controls);
  `formal/formal_top.v` wires DUT + program source + monitor; and
  `formal/run-no-data-dependent-latency.sh` is the cold-start runner
  (requires `yosys`, `yosys-smtbmc`, `z3` on `$PATH`):
  ```bash
  ./verification/formal/run-no-data-dependent-latency.sh [artifacts-dir]
  ```
  It runs bounded model checking on the conformant fixture (expect PASS),
  the non-vacuity cover set, a k-induction attempt (informational), and
  the mutant negative control (expect FAIL with a counterexample); exit 0
  means every expectation was met. Evidence lives in
  `records/no-data-dependent-latency/`.
  Section 2.2's property of record, `formal/pin_write_latency.sv` (issue
  #116), is an independent shadow-ISA monitor of the core's two output ports
  (value, destination, cycle-exact registered timing, and hold otherwise).
  `formal/formal_top_pin_write.v` binds it to the shipped
  `rtl/protocol_core.v`. `formal/pin_write_mutants.py` writes the
  fault-injected scratch copies of the core. `formal/run-pin-write-latency.sh`
  is the cold-start runner (requires `yosys`, `yosys-smtbmc`, `yosys-abc`,
  `z3`, `python3` on `$PATH`):
  ```bash
  ./verification/formal/run-pin-write-latency.sh [artifacts-dir]
  ```
  It runs a structural output-register check, an ABC `scorr`+`pdr` proof on
  a once-per-cycle (EDGE) model and on a `clk2fflogic` (FINE) model, z3
  covers, and fifteen core mutants. Each mutant must be rejected by ABC and by
  z3. Evidence lives in `records/pin-write-latency/`.
  Both harnesses model the boot ROM of DR 0013 layer 2 (issue #138) as a
  second free program table next to program memory, so each result holds
  for every ROM image and across the fetch-source switch at `WCTL RUN`.
  `pin_write_latency`'s shadow model derives the fetch source itself.
  Section 2.3's property, `formal/i2c_ack_window.sv` (issue #259), is the
  firmware-specific ACK-window obligation for the two committed corrected
  I2C controller-write images (`firmware/build/i2c_{fast,std}.hex`, issue
  #258). It is a bus-level monitor: the address/data/ninth-clock windows come
  from its own START / SCL-rise / STOP counters on the resolved SCL and SDA
  lines, never from the core's branch decoder. `formal/formal_top_i2c_ack.v`
  runs the actual `rtl/protocol_core.v` on a constant image (a generated
  `i2c_image_rom` behind a registered fetch port), builds the lines from the
  core's real `uio_out` / `uio_dir` / `uio_od` through the top level's
  `uio_oe` formula, and adds a free, I2C-legal peripheral (ACK/NACK may change
  at any cycle of the ACK low phase, `t_SU;DAT` before the ninth rise,
  stable through the high). `formal/i2c_ack_images.py` assembles the images
  and the firmware mutants with the repository assembler;
  `formal/run-i2c-ack-window.sh` is the cold-start runner (requires `yosys`,
  `yosys-abc`, `iverilog`, `vvp`, `python3` and `git` history on `$PATH` /
  in the clone; no PDK, no z3):
  ```bash
  ./verification/formal/run-i2c-ack-window.sh [artifacts-dir]
  ```
  It runs ABC `bmc3` on the real assertions to the image's TOTAL-CYCLES + 300
  frames for both grades and both address outcomes, an informational PDR
  attempt, one run per cover, and 13 firmware mutants per grade (the original
  pre-#258 scheduling, a sample in the rise cycle, after the fall, missing,
  extra, SDA driven in the slot, an ignored address NACK). A mutant counts as
  rejected only when ABC produces an assertion counterexample on the expected
  assertion **and** an Icarus replay of the witness fails the same assertion;
  no verdict, a crash or a survivor fails the run. **The result is a bounded
  check, not an unbounded proof** (PDR does not converge); it is complete for
  the harness model only by the argument that the image ends in `HALT`, which
  holds until reset. Measured 6 min 23 s wall on one worker. It is **not** in
  the manual `formal` CI job: the early-scheduling mutants read the pre-#258
  slot text from git history, which that job's shallow checkout does not have,
  and the hosted run was not exercised. Evidence lives in
  `records/i2c-ack-window/`.
- `check_records.py` — the evidence-record linter (see "Enforcement").
- `test_check_records.py` — the linter's own self-test: one executable
  negative case per violation class named below, run against a throwaway
  fixture repo.
- `check_docs_records.py` — fails when a document under `docs/submission/`
  cites a superseded or nonexistent record id (#238). A deliberate historical
  citation carries `<!-- superseded-ok: reason -->` on its line.
- `test_check_docs_records.py` — its self-test (throwaway records tree; one
  case per violation class, plus the shipped docs).
- `_repo_utils.py` — shared `REPO_ROOT`/`run_git`/`sha256_of` helpers used by
  `check_records.py`.
- `records/` — the append-only evidence records this convention produces.

Run the klt-driven bench with:

```bash
klt functional-verification verification/request-protocol-emulator.json --format json
```

See `flow/README.md` for the synthesis-baseline leg (Yosys against
`sg13cmos5l_stdcell`, and the `klt synthesize` liberty-naming gap that leg
currently has to work around).

## What CI runs vs. what stays local

`.github/workflows/ci.yml`'s `rtl-benches` job (issue #117) runs
`scripts/run-rtl-benches.sh`: `klt functional-verification` on every
PDK-free RTL bench, as a **pass/fail gate only**. It writes nothing under
`records/` (the klt envelopes go to a deleted temp dir); records remain
deliberate local runs. The benches need `klt` (the `request-*.json` files
carry sources, defines and recorded seeds), provisioned by
`scripts/setup-env.sh` like the `signoff` job. Run it locally with
`scripts/run-rtl-benches.sh` (about 7 min serial, most of it `boot-uart`, whose host plays 2.2 million cycles of frames, plus about 3 s for the two loadseq benches and about a minute for `test_boot_spi`).

CI-covered (RTL, Icarus, no PDK): `test_protocol_emulator`,
`test_control_space`, `test_primitives`, `test_boot_rom`, `test_boot_spi`,
`test_boot_uart`,
`test_program_memory`, `test_protocol_models`, `test_firmware_uart`,
`test_firmware_spi`, `test_uio_pads`, `test_firmware_i2c`,
`test_firmware_i2c_sr`, `test_firmware_i2c_ack`, `test_firmware_roundtrip`,
`test_random_regression`, `test_isa_lockstep`, `test_load_integrity`,
`test_firmware_ws2812`, `test_firmware_ps2`, `test_loadseq` and
`test_loadseq_top` (the independent host-load replay benches, issue #225).

The bench list is `scripts/rtl-bench-inventory.txt`: every
`verification/request-*.json` is either `include`d or `exclude`d with a
reason, and `scripts/check_rtl_bench_inventory.py` (run by `npm run lint`
and at the start of the runner) fails on an unclassified new request or a
stale entry. Currently nothing is excluded.

Covered elsewhere in CI: `test_check_records.py`,
`test_firmware_templates.py`, `test_uio_pad_resolution.py` and
`test_ws2812_model.py` (`npm run lint`).

Local-only (per PR): the formal leg (`formal/`, needs yosys +
yosys-smtbmc + yosys-abc + z3), and everything needing the PDK or a
synthesized/laid-out netlist (`klt synthesize`, gate-level and post-layout
SDF regressions, STA, DRC/LVS). A green CI run is not an evidence record.

### Formal gate on a hosted runner: measured (issue #122)

The `formal` job in `ci.yml` is **manual (`workflow_dispatch`) only**; it is
not run on pull requests. Provisioning is feasible and the verdicts
reproduce; the runtime is what keeps it off the per-PR path. Measured on
`ubuntu-24.04` (image 20261004.327.1) with the pinned OSS CAD Suite
`2026-10-09` (`oss-cad-suite-linux-x64-20261009.tgz`, sha256
`20b7bd2d...a477ca0d`, verified in the job; ~750 MB, ~20 s to fetch and
unpack): Yosys 0.69+272 (git 230fb23f8), ABC 1.01, Z3 4.15.5 (the committed
records used Z3 5.1.0; the suite ships 4.15.5,
no PASS/FAIL verdict differed). Ubuntu 24.04's own apt `yosys` was not tried:
it predates the 0.67/0.69 the records were produced with.

| step (default timeouts) | run 1 | run 2 |
| --- | --- | --- |
| `run-no-data-dependent-latency.sh` (DUT=all, BMC depth 30) | 13 m 05 s | 9 m 26 s |
| `test-mutant-gate.sh` | 1 s | <1 s |
| `run-pin-write-latency.sh` (294 s in run 1's own log) | 4 m 54 s | 4 m 37 s |
| job total | ~18 m | ~14 m |

Both runs: green, `RESULT: all expectations met` from both runners, EDGE and
FINE ABC proofs closed, same PASS verdicts as the committed records, nothing
written under `records/`. Runs: <https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/38015916676>
and <https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/38017073021>.
Findings: (1) total is 14-18 min, over the ~10 min per-PR bar, and the
two depth-30 real-core/fixture BMC legs vary by ~40% between runs on
shared hosted CPUs; (2) the verdicts are not flaky, only the time is. So it
stays local per PR; dispatch the `formal` job to re-check on demand. Lowering
`BMC_DEPTH` to fit would weaken the property of record and is not done here.
This is not an evidence record.

## The `klt functional-verification` cocotb dependency (a local-environment note)

`klt functional-verification` needs `cocotb`/`cocotb-tools` importable from
`klt`'s own Python environment, not just the ambient `python3`. If `klt` is
installed as an isolated tool (e.g. `uv tool install klayout-tools`), that
isolated venv does not automatically pick up an ambient `cocotb` install --
running the command above then fails with `cocotb is not installed`, even
when `python3 -c "import cocotb"` works fine outside of `klt`.

**Fix: run `./scripts/setup-env.sh`.** It installs the same `klt`
requirement `layout/toolchain.json`'s `klt_install` records — currently the
bare `klayout-tools` requirement, unpinned since issue #371 — together with
the explicitly versioned `cocotb` and `cocotb-tools` in one
`uv tool install` call, so both cocotb packages land in `klt`'s own tool
environment, where `klt functional-verification` imports them (that is why
their versions are pinned and installed with `klt` rather than left to an
ambient `python3`). The requirement being bare, two independent installs —
this flow provisioning `klt` separately from the `layout/` DRC/LVS flow, or
the same flow at different times — can resolve different klt versions;
reading the one shared `klt_install` is what keeps both flows pointed at
the same requirement. The script also reports the resolved
`ihp-sg13cmos5l` `$PDK_ROOT` and whether `iverilog`/`yosys`/`openroad` are
on `$PATH`. See `docs/environment.md` for the full pinned-version record
and rationale. (This replaces the ad hoc
`uv tool install --with cocotb --with cocotb-tools klayout-tools` workaround
this note previously described.)

## Directory / naming convention

Each distinct claim being verified gets its own experiment directory under
`verification/records/`:

```
verification/records/
  <experiment-slug>/                 # e.g. reset-pin-through, synthesis-baseline
    records/
      <record-id>.md                 # append-only summary record
    artifacts/
      <record-id>/                   # frozen inputs/outputs for this run
        ...                          # e.g. the raw klt JSON envelope, a
                                      # netlist snapshot, a JUnit report
```

- **`<experiment-slug>`** — short, descriptive, kebab-case name for the
  claim being verified (`reset-pin-through`, `synthesis-baseline`, and
  future entries such as `gate-level-sim`, `drc-lvs`, once those legs
  exist). One directory per distinct claim, not per run.
- **`<record-id>`** — unique and traceable:
  `<YYYYMMDD>-<HHMMSS>-<short-git-sha>` (e.g. `20260914-031931-7e4a21a`).
  Re-runs mint a new `<record-id>`; nothing under `records/` or `artifacts/`
  is ever edited in place. `<short-git-sha>` is the design's git revision at
  the time the record was minted (necessarily the parent commit, since the
  commit that adds the record cannot cite its own hash).

## Record format

Each record is a markdown file, `records/<record-id>.md`, with two parts:

1. A machine-readable `<!-- record-meta ... -->` HTML-comment block
   containing JSON (invisible in a rendered preview, trivially parseable
   with the stdlib `json` module — no YAML dependency). Required keys:

   - `record_id` — must equal the filename stem.
   - `experiment` — the experiment-slug this record belongs to; it must
     equal the name of the experiment directory the record sits in.
   - `supersedes` — `null`, the `record_id` of a prior record in the
     same experiment directory this one corrects/replaces, or a non-empty
     list of such `record_id`s when one record supersedes several
     interchangeable stale leaves at once (a collapse re-mint, #472). Every
     named id must exist in the same experiment, differ from the record's
     own id, sort strictly earlier than it, and appear at most once in the
     list. Only valid, uniquely named targets receive the freshness exemption.
   - `git_revision` — the full design git revision this record was
     produced against.
   - `provenance` — the klt provenance block:
     - `klt_version`
     - `pdk.name` / `pdk.version` — the resolved PDK name/version, or
       `"n/a"` when the run has no PDK dependency (e.g. an Icarus-only
       cocotb run, which never touches a standard-cell library).
     - `deck.content_hash` — the liberty/PDK deck's content hash, or
       `"n/a"` when not applicable.
     - `inputs` — a non-empty list of `{"path": ..., "content_hash": ...}`
       for every source file this record's claim depends on (at minimum,
       the RTL under test). Hashes use klt's own `"sha256:<hex>"` format
       (exactly 64 lowercase hex digits; never empty or null). A `path` is a
       non-empty, repo-relative POSIX path with no `..` component, and for a
       live record it names a git-tracked regular file in the repo.
       An input whose bytes are held in the artifact store instead carries
       a third key, `artifact_manifest` (#1140): `path` is then the tree
       path the bytes would have had, which is not tracked, and the named
       `manifests/artifacts/*.manifest.json` holds the entry of that name.
       See "Store-held inputs" below.

2. Human-readable prose bullets, each a **required field**:

   - **Record ID** — matches the metadata block and the filename.
   - **Claim** — which spec/doc line this record substantiates.
   - **Design provenance** — `rtl` (`src/<file>.v` @ `<git-sha>`) today;
     once post-synthesis/post-P&R records exist, `netlist` (post-synthesis)
     or `layout` (post-P&R, extracted) analogous to `sky130-modexp`'s
     convention.
   - **Run configuration** — the exact tool invocation and settings: the
     toolchain (klt, simulator and cocotb versions) and the CPU count only.
     Never the run host's name, the hosting provider or the instance type
     (#789, operator ruling 2026-12-06): this is a public repository, and
     its evidence does not describe its infrastructure.
   - **Statistical convention** — sample size / seed for a randomized claim,
     or `N/A` for a single deterministic run.
   - **Result** — the measured outcome(s) and an overall pass/fail against
     the claim.
   - **klt provenance** — human-readable echo of the metadata block's
     `provenance`, including the informational case where klt did not drive
     the run (see the synthesis-baseline record's own "klt provenance"
     bullet for a worked example of that case).
   - **Links** — paths to the driver/testbench script(s), the design under
     test, and the raw artifacts under `artifacts/<record-id>/`. Artifact
     links are checked (#545): an inline Markdown link whose relative
     destination points into this experiment's `artifacts/` tree must
     resolve, from the record's own directory, to a tracked file or to a
     directory containing tracked artifacts. A citation of a log that is
     absent from the tree — or present only untracked — asserts numbers
     nothing in the tree substantiates; a shared artifact under a sibling
     record id's directory and a whole-run-directory link are legitimate
     and resolve exactly as written. A link to a store-held artifact is
     written the same way, as the tree path, and resolves through the
     run's manifest (#1140).
   - **Timestamp / author** — ISO-8601 UTC timestamp and who (human or
     agent) minted the record.
   - **Supersedes** — `none`, the prior `<record-id>` this corrects, or the
     comma-separated `<record-id>`s it collapses (matching the metadata
     `supersedes` list, #472).

## Stale records: report and re-mint

`python3 verification/remint_records.py` lists every live record whose
hashed input has changed (recorded vs current hash) and the
`verification/request-*.json` file(s) the record hashes, i.e. the request that
produced it. `--rerun [--only EXPERIMENT] [--klt CMD]` re-runs just those
requests with `klt functional-verification` and mints superseding records
(new ID, `supersedes` = the stale record, artifacts under `artifacts/<new-id>/`).
Old records are never touched. The new prose is copied from the old record
with Record ID, Design provenance, Result, Run configuration, klt provenance,
Timestamp and Supersedes rewritten. For local artifacts the Links block's
`artifacts/<old-id>/` references point to `artifacts/<new-id>/` (#588).
Provenance inputs under the predecessor's own artifact directory follow
the same files and hash the published bytes. If the predecessor stored an
output that the rerun publishes in Git, the new pin uses the tracked file
and the old run's object table stays with that run. Pins on other records
keep their paths. If the rerun cannot reproduce a pinned file such as a bench
summary, it lists the missing paths and leaves that record for a manual
re-mint without writing a successor or its artifacts.
For stored runs the new manifest replaces the previous run's manifest
pin, link and object table. The tool warns about any pins it retains on
the predecessor's local files so you can review them before committing.
**Design provenance** uses the same revision as
the new record's `git_revision`. **Run configuration** is generated from this
run -- the request(s) re-run, the toolchain the envelopes report and the CPU
count -- and never inherited, since the predecessor's may describe the worker
it ran on (#789). The klt provenance bullet reports the version and commit
from the new envelopes, using `klt --version` when an envelope omits the version.
The results XML is published with its `hostname` blanked
(see "Run-host names" below); review the Claim before committing. Records
with no request file are reported and must be re-minted by hand. Self-test:
`test_remint_records.py`.

`--collapse EXPERIMENT` (#472, mutually exclusive with `--rerun`) covers the
hand-re-minted interchangeable-leaf experiments (`signoff-baseline` today):
it mints ONE record whose `supersedes` lists every stale live leaf, instead
of one successor per leaf, so two branches that each re-mint in parallel can
no longer double the live-leaf count on merge (8 → 16 → 32 in one day was
the measured failure). It is bookkeeping only — nothing is re-run — so the
minted record's Result, Run configuration and Design provenance are
`(fill in)` placeholders that `check_records.py` rejects until the operator
who re-ran the experiment (`scripts/signoff-report.sh` for `signoff-baseline`)
fills them in; its heading and artifact links name the new record ID, and the
predecessor's design provenance is kept under Links as history. Fields are
split with the linter's own bullet recognition, including indented field
bullets. Indent continuation paragraphs after a blank line. If a blank line
after a required field is followed by an unindented block other than a field
bullet, `--collapse` cannot tell whether it continues the field and refuses
to mint. The tool also refuses to mint when a required field is missing or
appears more than once, or a kept block cites the predecessor outside an
`artifacts/` link. It
refuses any other experiment, stale leaves that hash request files (use
`--rerun`), and leaves whose input paths, claim or result are not
interchangeable.

Ordering (#558): merge or rebase onto the current `origin/main` **before**
minting, then mint once. A base merge that moves a hashed input stales every
leaf minted against the pre-merge base — PR #497 minted 344 per-leaf
successors before merging main, and the merge itself staled all of them
(~41k added lines superseded within the PR; only its 3 collapse records
stayed live). For the `COLLAPSIBLE_EXPERIMENTS` (`signoff-baseline`), that
one mint is `--collapse EXPERIMENT` — never one successor per stale live
leaf.

For a two-parent merge of `origin/main` into the PR branch, set `merge_commit`
to that merge's SHA, even if you mint at a later commit. Its second parent is
the main revision the PR branch incorporated.

```sh
merge_commit=4f59a73cd  # Example from PR #538
git rev-parse --verify "${merge_commit}^2"
```

Use the returned SHA wherever **Run configuration** or **Design provenance**
names the merged main revision. Cite a predecessor baseline separately by its
record ID and minting commit (here, `20261126-042412-9d61011` at `3329d73be`).

## Run-host names: blanked on publish, checked forward (#789)

cocotb writes the machine's name into every JUnit report, as the `hostname`
attribute of its `testsuite` element. An operator ruling of 2026-12-06 (on
PR #274) took that off the public record: a worker name, a container id or a
private instance name is infrastructure detail, and a public repository's
evidence does not describe its infrastructure. Three rules, all forward
only -- the reports already committed are append-only and hash-pinned, and
are left as they are.

- **Blanked where evidence is written, before anything digests it.**
  `verification/results_report.py` is the one implementation.
  `blank_hostname(text)` sets every `hostname` attribute to `""` and changes
  no other byte: the report is never re-serialised, and one that parses is
  checked to still parse to the same tree. `remint_records.py --rerun`
  publishes its `results_*.xml` through it and recomputes the envelope's
  `environment.results_xml.sha256` over the published bytes, so that digest
  identifies the committed file; the artifact-store manifest taken afterwards
  digests the same bytes. `flow/run-post-layout-sdf.sh` and
  `flow/run-post-layout-sdf-reset-offsets.sh` publish each run's report the
  same way: `results_icarus.xml` beside klt's own envelope, and a
  `klt-functional-verification.published.json` copy of that envelope whose
  `results_xml` names the published file and its digest. A run klt passed
  without a publishable report is fatal. The other shell runners under
  `flow/` leave their scratch reports as klt wrote them. To freeze such a
  report with its klt envelope, run
  this from the repository root with the original scratch report in place:

  ```sh
  python3 verification/results_report.py copy \
      --envelope "$run/klt-functional-verification.json" \
      --output-envelope "$artifacts/klt-functional-verification.json" \
      "$artifacts/results_icarus.xml"
  ```

  Set `run` to the scratch directory and `artifacts` to the new record's
  artifact directory inside the repository. The command checks the original
  report against its source digest when present, blanks the report, and
  writes a copy of the envelope with the published report's repo-relative
  path and SHA-256. Freeze the two output files after the command succeeds.
  For standalone XML with no accompanying envelope, use `normalize` on a
  file or scratch directory before freezing the report.

- **A record states the toolchain and the CPU count, never the host.**
  **Run configuration** names what the run used, not where it ran: no worker
  name, hosting provider or instance type. `remint_records.py` generates the
  field for the records it mints; a hand-written record follows the same
  rule.

- **Checked on new and changed files only.** `scripts/check_evidence_hostnames.py`
  fails when a file added or changed since a base commit carries a non-empty
  `hostname` attribute in an XML tag, and prints the file and line, never
  the value. Locally it is `npm run lint` (the merge-base with `origin/main`;
  uncommitted and untracked files included). In CI it is a step of the
  records job in `.github/workflows/ci.yml`, where the base is the merge
  queue's trial-merge base or, for a push to `main`, the pre-push commit, and
  a base that cannot be resolved fails instead of skipping (`--require-base`).

  ```sh
  python3 scripts/check_evidence_hostnames.py
  python3 scripts/check_evidence_hostnames.py --require-base --base-sha <commit>
  ```

  Self-test: `scripts/test_check_evidence_hostnames.py`.

## Bulk evidence bytes: artifact store, manifest in git (#344)

New runs of the heavy experiments (`librelane-gds-signoff-check`,
`post-layout-sdf-regression`, `random-regression`) do not commit their raw
outputs. `remint_records.py` (and `python3 verification/artifact_store.py
EXPERIMENT RECORD-ID FILE...` for hand-minted records) stages them in the
git-ignored `verification/.artifact-scratch/`, stores them with `klt artifact
put`, and commits only `manifests/artifacts/<experiment>-<record-id>.manifest.json`
plus a name/size/sha256 table in the record. With no `$KLT_ARTIFACT_BROKER`, no
`klt artifact put` or an unreachable broker the writer exits nonzero and commits
nothing; there is no fallback to committing bytes. `scripts/check_artifact_manifests.py`
(in `npm run lint`) rejects non-`artifact:` URIs, bucket/account names, and
stored bytes that are also committed. The append-only check rejects new files
in `verification/records/random-regression/artifacts/`. Each new
`random-regression` record must pin its own committed manifest by path and
SHA-256 in `provenance.inputs`, even if another run in the same PR supersedes
it. Records already on the base branch stay in place.
See [DR 0022](../spec/decision-records/0022-evidence-artifact-store.md) and
[`manifests/artifacts/README.md`](../manifests/artifacts/README.md).

### Store-held inputs: a layout run whose GDS and DRC report are not in git (#1140)

The fleet rule effective 2027-01-01 sends a generated file larger than 5 MB
as produced to the artifact store. Compressing it, splitting it or putting it
in Git LFS is not storing it. The next routed GDS (24 MB today) and its `klt
drc` report (94 MB) therefore go to the store, and the record that cites them
has to lint, grade and replay without either file in the checkout. Records
and artifacts committed before this stay as they are; DR 0022 still governs
every stored run, the smaller ones included.

**Naming.** A stored artifact of a recorded run is named by the tree path its
bytes would have had, `verification/records/<experiment>/artifacts/<record-id>/<file>`.
Records, links and the recipes under `flow/` spell an artifact the same way
in both storage modes, and each run has its own manifest,
`manifests/artifacts/<experiment>-<record-id>.manifest.json`. Store with

```bash
python3 verification/artifact_store.py --tree-paths EXPERIMENT RECORD-ID FILE [FILE ...]
```

which gives every entry a `media_type` and keeps the manifest only after the
live custody check below has passed. The manifest is built in the
git-ignored staging area and appears under `manifests/artifacts/` only then,
in one step, so a failed or interrupted run leaves none and can be repeated.

**In the record.** Each stored input is listed with its manifest:

```json
{"path": "verification/records/<experiment>/artifacts/<record-id>/klt-drc.json",
 "content_hash": "sha256:<64 hex>",
 "artifact_manifest": "manifests/artifacts/<experiment>-<record-id>.manifest.json"}
```

`check_records.py` checks live and superseded records alike. The artifact
path must be untracked. The run's own manifest must be a tracked regular
file directly under `manifests/artifacts/` with exactly one entry of that
name. All entries must satisfy the shared rules in
`verification/artifact_manifest.py` because klt rejects the whole manifest
if one entry is invalid. The cited entry must have `sha256` (equal to
`content_hash`), `size`, `media_type`, kind `evidence` and an `artifact:`
URI ending in the digest. The owning record must list every tree-path
entry of its run's manifest in `provenance.inputs`, and a manifest with
tree-path entries fails when that record is not tracked. It must
also give a full 40-hex `git_revision`, a tool version
(`provenance.klt_version`), a PDK name and version (`provenance.pdk`) and,
in its body, the manifest path and each object's name, size and sha256
(`artifact_store.py` prints that table). Producing commands and check
results are the **Run configuration** and **Result** fields, as always. A
later record of another experiment (an ERC run on the same layout) cites the
stored GDS through the owning run's manifest. When a tracked input changes,
`remint_records.py` refreshes tracked hashes and keeps the path, manifest
and digest of stored inputs from other runs intact. Drafting the successor
with `--collapse signoff-baseline` needs no local copy of the stored report.
Grading the evidence for the new record still requires the broker.

**Four checks, and what each one proves.**

| Check | Needs | Proves |
|---|---|---|
| `check_records.py`, `scripts/check_artifact_manifests.py` (`npm run lint`, hosted CI) | git only | the references and the schema hold, no stored bytes are also committed, and no record, artifact or manifest already on `main` was changed |
| `python3 scripts/check_artifact_manifests.py --regenerated TREE_PATH=FILE` | git only | compares the size and SHA-256 against the blob at `HEAD` or the stored entry, including for in-place regeneration |
| `python3 verification/artifact_store.py --verify-custody MANIFEST [--expect NAME=sha256:HEX]` | the broker | **custody**: the store holds each exact entry and digest. One missing, mismatched or unavailable object fails the manifest, and so does a committed manifest changed in the working tree or the index |
| `scripts/signoff-report.sh --check-latest` | the broker for the stored items | the recorded verdicts reproduce from the fetched, verified bytes; a changed verdict, a report bound to another layout or an unavailable report fails. With no broker (hosted CI) it grades and compares the record's `signoff-report.offline.json` instead, where the stored items are `artifact_unavailable`, never met; see `manifests/README.md`, 2027-01-01 |

Custody is only the third row. A schema check, `klt artifact verify
--local`, a summary table, a regenerated hash and a public download say
nothing about what the store holds. In every mode a one-byte difference
fails: a tracked input re-hashes to another digest, a stored input's
manifest entry no longer equals the record's `content_hash`, regenerated
bytes differ from either, and the store's own bytes fail the live verify.

**Reading stored bytes.** A check that needs a stored file fetches it with
`klt artifact get`, which writes a file only when its sha256 and size match
the manifest entry, and stops when the fetch or the hash fails:

```bash
python3 verification/artifact_store.py --restore-request flow/drc-librelane-gds.json
python3 verification/artifact_store.py --restore TREE_PATH [TREE_PATH ...] [--restore-to DIR]
```

`--restore-request` restores every recorded-run artifact a `klt drc`, `klt
extract` or `klt lvs` request reads (not its `output`), so the recipe is run
unchanged afterwards; `--restore` is the same for named paths (the GDS that
`klt erc` takes on its command line). Both leave a tracked file alone, so
they are a no-op for the layout of record today. Request paths are expanded
as klt expands them (`$VAR`, `~`), and an unset variable in a layout or netlist
path is an error. `./PATH` and an absolute path name the same artifact as
`PATH`. A routed GDS must be
tracked or verified against its stored entry. Only the extracted `.spice`
file in an LVS request's `layout.netlist` may come directly from the
preceding local step without a stored or tracked copy. A symlink at the tree path
of a store-held artifact is refused, whatever it points to. A restored file
sits untracked at its tree path; committing it is rejected as duplicate bytes.
Staging it is refused too, before any check reads it: a recorded run keeps its
storage mode, and its committed manifest must be unchanged in the working tree
and the index. A run whose manifest is not in `HEAD` yet can still be prepared.

Run the silicon assurance audit as `python3 scripts/run_verified_assurance.py
[audit arguments]`. Track 6 reads the live layout record's `klt-drc.json` at
its tree path and checks only that the report names the audited GDS. The
launcher first checks the report's own bytes: unchanged from git when it is
tracked, the exact sha256 and size of the stored entry when it is not
(fetching it if it is absent). It is separate from
`scripts/run_silicon_assurance.py` because live gate-level records hash that
file as an input. An audit started directly cannot be published on altered
bytes either: `scripts/check_artifact_manifests.py` compares the report digest
in `docs/data/silicon_assurance_summary.json` with the report of record.

**The first stored layout.** Nothing is in the store under this convention
yet: the layout of record is still tracked, and preparing the checks
uploaded nothing. The change that first stores a layout also (issue #1140)
publishes its GDS as a GitHub release asset (the asset may be compressed),
states the matching **uncompressed** SHA-256, links `README.md` directly to
that asset (a README edit, so item 10 is re-attested with it) and uses the
asset, or a `--restore`d copy, for any preview that read the layout from
the tree (`scripts/render_die.py` takes the GDS path as its argument). It
mints the signoff-baseline record with both reports, as `manifests/README.md`
(2027-01-01) describes.

## Append-only rule

`records/*.md` and `artifacts/**` are never edited or deleted after
creation. A re-run or correction always mints a new record with a new
`<record-id>`; a correction references the record it supersedes via the
**Supersedes** field rather than overwriting it in place. The same holds for
every `manifests/artifacts/*.manifest.json` (#1140): a stored run's bytes are
named only by its manifest, so a manifest is never edited, re-stamped or
deleted once committed, and a new run writes a new one.

## Enforcement

This convention is checked, not merely documented.
`verification/check_records.py` runs as `npm run lint` (see `package.json`).
It needs nothing but Python 3 and `git`, reads tracked files only, and fails
on:

- a record missing a required field (metadata key or prose bullet), or with
  a placeholder/empty value;
- a filename or metadata `record_id` that is not a well-formed
  `<record-id>`, or the two disagreeing;
- a record that is not at exactly
  `verification/records/<experiment>/records/<record-id>.md` (nested
  experiment directories are rejected, so a nested copy can never alias a
  real experiment by sharing its leaf name, #157), or whose experiment
  directory name does not match `[a-z0-9][a-z0-9._-]*` (so a Unicode
  look-alike cannot pose as a real experiment, #183);
- any symlink under `verification/records/`, file or directory: git versions
  only the link text, so a symlink's target could be edited after merge with
  no append-only violation (#183);
- any tracked entry under `verification/records/` whose git mode is not
  `100644` (e.g. a `160000` gitlink/submodule), reported as a validation
  error naming the path and mode rather than read (#187);
- a record whose `record-meta.experiment` differs from its directory name
  (#187);
- a `provenance.inputs[]` entry whose `content_hash` is not
  `sha256:<64 hex>`, or whose `path` is empty, absolute (e.g. `/dev/null`) or
  contains `..`; for a live record, also an input that is not a git-tracked
  regular file inside the repo. A superseded record's input file may since
  have been deleted, but its entry must still be well-formed (#183);
- a `supersedes` value that is neither a record-id string, a non-empty
  list of record-id strings, nor null; a list that names a duplicate id;
  a list entry that is not a string;
- a `supersedes` entry (scalar or list) naming a record that does not
  exist in the same experiment directory, naming the record's own ID, or
  naming an ID that does not sort strictly earlier than the record's own
  (this rules out supersession cycles); an invalid supersession exempts
  nothing. Valid siblings in the same list still exempt their targets;
- a live record whose `provenance.inputs[].content_hash` no longer matches
  the current working tree (a record is "live" unless a valid supersession
  in its own experiment directory names it; the same record ID superseded in
  a different experiment, or in a directory that merely shares the
  experiment's leaf name, does not count, #157) — **with seven exempt
  paths**, the list `FRESHNESS_EXEMPT_INPUT_PATHS` in `check_records.py`.
  Their recorded hashes stay in the record as frozen provenance but are not
  compared against the working tree. `layout/toolchain.json` is one: the
  2026-11-09 operator ruling (2AMLogic/2am#7038) retires per-repo
  klayout-tools pins in favour of one fleet version, and under it a record
  keeps the toolchain version that produced it instead of being re-minted
  when the declaration moves; comparing the hash made every edit to that
  file stale every live record citing it (issue #371). The other six are the
  decision records the submission ISA freeze pins (the
  `spec/decision-records/` entries of `pins` in `spec/isa-freeze.json`;
  DR 0017): `0001-isa.md`, `0005-program-memory-implementation.md`,
  `0012-control-space-and-runtime-pin-direction.md`, `0013-program-loading.md`,
  `0015-stretch-protocols-with-neutral-primitives.md` and
  `0016-isa-flag-and-shift-details.md`. DR 0017 pins them whole and
  classifies every edit through its append-only amendment chain
  (`scripts/check_isa_freeze.py`), and nothing a run executes reads a
  decision record. The 2026-12-06 operator ruling on issue #786 makes that
  chain the single owner of a change to a pinned record: comparing the hash
  made every amended edit re-mint each live record listing the record, for
  an identical run (54 re-mints in `isa-lockstep` for DR 0001, each the same
  request at the same seed with every test ending at the same simulated time;
  96 live records listed DR 0012 on 2026-12-07). The freeze's five other
  pins are executed by the benches and stay compared. For every exempt path
  the exemption is per-path, never per-record: every other input of a live
  record is still compared, and the path is still required to be
  well-formed and git-tracked;
- an inline Markdown link, anywhere in a record's body (indented bullets
  included), whose relative destination points into the record's own
  experiment `artifacts/` tree but does not resolve from the record's
  directory to a tracked file or a directory containing tracked artifacts
  (#545) — the PR #455 false pass: a mixed **Links** row citing two tracked
  sibling files and a `test_icarus.log` that was never committed linted
  clean. Destinations outside that tree (other paths, external URLs,
  fragments) and paths appearing only as inline code are not citations and
  are not audited; live and superseded records are both checked;
- a store-held input (`artifact_manifest`, #1140) whose path is also
  tracked, whose manifest is untracked or malformed, that the manifest does
  not name exactly once, whose entry lacks a digest, size, media type,
  `evidence` kind or `artifact:` URI, whose entry's sha256 is not the
  record's `content_hash`, or that is named by another run's manifest; and
  an owning record whose summary lacks the design revision, tool version,
  PDK version, manifest path or an object's name, size or sha256;
- **append-only violations**: any file under `verification/records/`, or
  any `manifests/artifacts/*.manifest.json`, modified, renamed, or deleted
  relative to the merge base with `origin/main`.

`verification/test_check_records.py` (also run by `npm run lint`) holds one
executable negative case per bullet above. Run it directly with
`python3 verification/test_check_records.py`.

If the checker and this document ever disagree, this document wins and the
checker is the thing that gets fixed.

## Worked example

The two records backfilled when this convention was introduced (issue #2)
illustrate the format:

- `verification/records/reset-pin-through/records/<record-id>.md` —
  the stub top's reset and registered pin-through behavior, driven by `klt
  functional-verification` against `src/tt_um_2amlogic_protocol_emulator.v`.
- `verification/records/synthesis-baseline/records/<record-id>.md` — the
  Yosys-against-`sg13cmos5l_stdcell` half of the two-flows cell-count claim,
  including the `klt synthesize` liberty-naming gap that record had to work
  around, and the explicit note that the LibreLane half is not yet captured.


## firmware-i2c-target (issue #876)

`verification/records/firmware-i2c-target/`: the committed I2C *target*
image (`firmware/asm/i2c_target.asm`, 183 words) on the real top, driven by
the reactive controller model `reference_models/i2c_controller.py` through
the pad model on DR 0030's bus row (SCL `uio[6]`, SDA `uio[7]`). The
controller waits on the SCL *line*, so the target's clock stretch is
measured (513 cycles, `.cyclesec target_stretch`), and every transfer is
graded by `check_transfer`. Bench: `test_firmware_i2c_target.py`, request
`request-firmware-i2c-target.json`. `reference_models/i2c.py` is not
modified: it is a hashed input of live records in four experiments
(including two artifact-store experiments), so the reactive controller is a
sibling module rather than an extension of the scripted encoder.

**Two-chip leg and ISA-model co-simulation (`firmware-i2c-target-pair`, issue #986):**
`verification/duts/i2c_pair_top.v` joins two unmodified copies of
`tt_um_2amlogic_protocol_emulator` (`u_controller` on DR 0010's `uio[2]` SCL /
`uio[3]` SDA and `u_target` on DR 0030's bus-row `uio[6]` SCL / `uio[7]` SDA)
onto one shared pulled-up open-drain I2C bus with independent clocks. Under
cocotb (`test_firmware_i2c_target_pair.py`, `request-firmware-i2c-target-pair.json`,
evidence in `verification/records/firmware-i2c-target-pair/`), our committed
polling controller images (`i2c_{fast,std}_sr_poll.hex`) and `i2c_target.hex`
interoperate with zero firmware edits across both speed grades (`Fast` and
`Standard`), both unstretched (`0x5A -> ~0x5A = 0xA5`) and stretched (`0xDA ->
~0xDA = 0x25`, holding SCL low >= 513 target cycles, including under `+5 ns` /
`+5,000 ppm` asynchronous board clocks), graded by `check_transfer` with
non-polling `i2c_{fast,std}_sr` stretch and foreign-address (`0x23`) NACK
negative controls. The simulator-free ISA-model co-simulation harness
`verification/i2c_target_cosim.py` (`python3 verification/i2c_target_cosim.py`,
self-test `verification/test_i2c_target_cosim.py` in `npm run lint`) runs both
the two-chip `isa.Machine` matrix and the seeded jittered/clock-order
`i2c_controller.py` co-simulation. It exercises three candidate causes of
#876's first-attempt data-phase symptom (pre-fix simultaneous `(SCL fall, SDA
change)` sampling before `i2c_target.asm`'s post-fall SCL re-check, sticky
external `UioPads` coupling after the target's first 9th-clock ACK pull, and
sequential `load_program(controller)` before `load_program(target)` overlapping
the target's 2,940-cycle serial load with the write phase).

## eth-10bt-crosscheck (issue #928)

`verification/records/eth-10bt-crosscheck/`: the 10BASE-T transmit frame of
DR 0029 (`firmware/asm/eth_10bt_{p,n}.asm` on the real top, loaded through the
serial load path) recovered by a second receiver that was designed
separately against its own model: `eth_10baset`, the 10BASE-T line side of
[2AMLogic/gf180-eth-10-100](https://github.com/2AMLogic/gf180-eth-10-100),
pinned by commit and unmodified under `vendor/gf180-eth-10-100/`. The bench
shares nothing with that design. The receiver runs on its own clock at
offsets of -100, 0 and +100 ppm and four starting phases, with its default
timers, and must recover the 64 octets (FCS included, compared by the bench
since the receiver does not check it), raise `rx_eop` once, `rx_error` never
and `link_up` from the SFD. `duts/eth_10bt_crosscheck_top.v` holds the
emulator, the adapter (a differential comparator with squelch, reduced to
logic) and the receiver, and its pair checker sticks `pair_fault` on any
non-complementary TD+ / TD- sample of a frame: a fault the receiver alone
accepts, as the `TD- never driven` control shows. Negative controls: a
corrupted bit (in both images: caught by the byte comparison; in TD+ only:
caught by the pair checker and the receiver), the TP_IDL high removed (no
end of frame), and the emulator at 20 ns (8.33 Mbit/s), which the receiver
tracks but the bench's rate check rejects. Bench:
`test_eth_10bt_crosscheck.py`, request `request-eth-10bt-crosscheck.json`.
Not shown: that receiver has not been fabricated or proven against
commercial equipment, no cable or analog behaviour is simulated, and no
link pulses are sent.
