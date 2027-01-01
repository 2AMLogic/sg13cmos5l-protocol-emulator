# 0037: Program Pages, a Shared Buffer and a Cycle Counter

Status: **Ratified 2026-12-30** — two RATIFY-KEY reviews on PR #1089
(`docs/ratification-gate.md`). It relaxes no ratified text and makes no
target-spec row met.
Date: 2026-12-28

**Numbering note.** 0034 to 0036 are claimed by open pull requests, so this
record is 0037.

## Context

- The routed four-engine layout uses about 30 % of its logic area, and its four
  256-word memories are small next to the die.
- The two classifier programs fill an engine: 236 and 243 of 256 words. Neither
  met the 1 % limit on wrong names in DR 0033's contest.
- A host that has to recognize an unknown signal loses what arrives while it
  decides, because an engine has four registers and no data memory of its own.
- Measuring an interval costs an engine a counting loop, which sets how short an
  edge it can see.

The operator asked for the larger version on 2026-12-28. The design on `main` at
that date is the fallback and does not depend on this record.

## Decision

1. **Program memory is 1,024 words per engine**, in four pages of 256. The PC
   stays 8 bits and `rtl/protocol_core.v` does not change. A program changes page
   only through `RUN`: it writes the page to `PM_PAGE[5:4]`, then the address to
   `RUN`. Branches stay inside a page.
2. **A fifth 1,024 x 16 memory gives the engines a shared 2 KB buffer.** One engine writes
   it and one reads it. Engine 0 chooses both, and they may be the same engine.
3. **A free-running 16-bit cycle counter** can be read by every engine. At
   50 MHz it wraps every 1.31072 ms. Firmware can count wraps for longer
   intervals, as the UART replay program does.

None of the three knows about a protocol, so this stays inside the rule that
protocols are firmware.

### Registers

Every access takes one cycle. "Engine" registers exist once per engine.

| Index | Name | Write | Read |
|---|---|---|---|
| `0x20` | `PM_PAGE` (engine) | `[1:0]` page for `PM_DATA_*`; `[5:4]` page the next `RUN` enters | `[1:0]` data page; `[5:4]` page now executing |
| `0x21` | `BUF_CFG` | Engine 0 only: `[1:0]` writing engine, `[5:4]` reading engine | the same |
| `0x22` | `BUF_WLO` | writing engine: write pointer low byte | low byte, and holds the high bits |
| `0x23` | `BUF_WHI` | writing engine: write pointer bits 9:8 | the held bits |
| `0x24` | `BUF_RLO` | reading engine: read pointer low byte | low byte, and holds the high bits |
| `0x25` | `BUF_RHI` | reading engine: read pointer bits 9:8 | the held bits |
| `0x26` | `BUF_HI` | writing engine: high byte of the next word | high byte at the read pointer |
| `0x27` | `BUF_LO` | writing engine: stores the word, pointer + 1 | low byte; for the reading engine, pointer + 1 |
| `0x28` | `CYC_LO` | none | counter low byte, and holds the high byte |
| `0x29` | `CYC_HI` | none | the held byte |

`0x2A` to `0x2F` stay unassigned: writes do nothing and reads return 0. All
registers reset to 0. An engine reset clears that engine's page and held values.

A runtime `SEC_PM_LO` load (DR 0027, index `0x1F`) carries an 8-bit address. It
writes into the page named by Engine 0's `PM_PAGE[1:0]`, because a stopped
target engine takes Engine 0's data page.

### Timing rules for programs

The buffer has one port. The writer has it on even cycles and the reader on odd
ones, so neither can delay the other and every latency is fixed.

- Two `BUF_LO` writes are at least 2 cycles apart.
- `BUF_HI` and `BUF_LO` are read at least 4 cycles after the read pointer moves.
- After a store, the write pointer reads as moved only once the word is in the
  memory. A reader whose pointer has been at that word for 4 cycles may read it
  2 cycles after seeing the move.
- One case needs 3 cycles. If the writer sets the write pointer in the very next
  cycle after a store, the new pointer reads back at once, which can be 1 cycle
  before the word is in the memory. A reader that cannot rule this out waits
  3 cycles after seeing the move. No committed program sets the pointer there.

A stored word keeps its address, so the write pointer may be moved in the very
next cycle, with the 3-cycle rule above for the reader. A store that has executed completes even if its engine is stopped.

### What a loaded program can still rely on

Engine programs of up to 256 words behave as before, cycle for cycle: they start
in page 0 and never leave it unless they write `PM_PAGE`. Two things do change:

- A serial load saturates after 1,024 words, not 256.
- `0x20` to `0x29` no longer read 0 or ignore writes.

The boot ROM's warm-start check still covers page 0 only.

## Alternatives considered

- **A 10-bit PC with long branches.** It needs new instruction encodings, and the
  16-opcode table is full. It would also change the core, which every proof and
  record rests on.
- **512-word memories.** They fit more easily, but leave no room for several
  stored protocol programs beside a supervisor.
- **A buffer with a request and grant.** Access time would depend on the other
  engine, which breaks the fixed-latency rule.
- **Keep 256 words.** This is the fallback design.

## Consequences

- The pinned files listed in `spec/isa-freeze.json` have amendments under DR 0017
  with this number: `rtl/protocol_program_memory.v`, `rtl/protocol_engine_shim.v`,
  `src/tt_um_2amlogic_protocol_emulator.v`, `firmware/tools/asm.py`,
  `verification/reference_models/isa.py`, and the new `rtl/protocol_extension.v`.
  They do not invalidate row 13's evidence: no instruction, latency or existing
  register changes for a program that leaves the new indices alone.
- Row 13's programs use none of these registers and stay inside page 0. Their
  records still name the RTL they ran on, so they must be rerun on this design
  before it can replace the fallback.
- Every synthesis, layout, equivalence, gate-level and FPGA record belongs to the
  fallback design. None of them may be quoted for this one.
- Evidence so far is RTL simulation only: `verification/test_memory_expansion.py`
  and the existing benches. A review on 2026-12-28 found four defects in the first
  version (a write landing at a moved pointer, a read before any store returning
  power-up contents, a stale high byte after an engine reset, a torn read pointer).
  Each has a test.
- This design replaces the fallback only if its layout passes the Tiny Tapeout
  checks and its evidence is complete in time for 2027-01-18.

This record also supersedes, in part, two frozen records, each of which carries a
dated note and a DR 0017 amendment:

- `spec/decision-records/0001-isa.md`, "Program memory sizing and loading": the size (256 words becomes 1,024
  per engine, in four pages) and the load limit (word 256 becomes word 1,024).
- `spec/decision-records/0005-program-memory-implementation.md`,
  decisions 1 and 3: the macro (256x16 becomes 1024x16) and the preserved
  program size.

## Evidence as of 2026-12-30

The list under "Consequences" describes 2026-12-28, before this design had a
layout. Since then the layout was built by the Tiny Tapeout flow (gds run
[52359005000](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/52359005000)
at `222e0d44c`), and the evidence was made again on it. That flow, LibreLane, is
the sign-off flow and the only one in which this design fits. The klt/OpenROAD
flow needs 1,602,380 um², 130.8 % of the 8×4 tile, at the 40 % utilization its
study asks for ([record](../../verification/records/die-area-baseline/records/20261228-122400-02a0f10.md)).
That is an area estimate without clock tree, routing or fill, not a fit test.

| Question | Record |
|---|---|
| Does it meet timing? | [LibreLane, 60 MHz constraint](../../verification/records/librelane-corner-timing/records/20261228-203000-222e0d4.md): +0.0955 ns setup, +0.1153 ns hold. This holds with the clock-tree change in `src/pnr.sdc`: it removes the delay chain that the clock-tree step puts in front of the memories, before any timing repair. All checks after it see the real tree |
| Is the layout clean? | [DRC and LVS](../../verification/records/librelane-gds-signoff-check/records/20261228-204000-222e0d4.md): LVS matches and the Tiny Tapeout precheck passes on the PDK's own DRC deck. klt's deck reports 87,700 n-well findings, 17,540 inside each of the five unmodified foundry SRAM macros and none outside them. They are not waived |
| Do the new registers behave as specified? | [Memory expansion bench](../../verification/records/memory-expansion/records/20261230-161857-e721289.md) |
| Do the older programs still behave, cycle for cycle? | [Lockstep on the netlist](../../verification/records/lockstep-gate-level/records/20261229-050000-ecf7a74.md), [silicon assurance](../../docs/silicon-assurance-audit.md) |
| Does the formal proof hold? | [Formal spine](../../verification/records/formal-spine/records/20261230-190043-e1219dd.md). Two parts have a smaller scope: the Lean loader and concurrency models cover 256 words, and the integrated loader and core proof covers eight. A separate simulation loaded all 1,024 words |
| Does it run on hardware? | [FPGA program library](../../verification/records/fpga-program-library/records/20261230-181604-af8fb6a.md). FPGA, not silicon |
| Was the new memory worth it? | [Classifier exam](../../verification/records/classifier-chip-exam/records/20261229-021500-1db34e3.md): 92.33 % of 3,000 signals from the five protocols named; a wrong name for 13 of 4,200 inputs (0.31 %) once noise and other unknown signals are included |
| What can the 2 KB buffer retain with one engine recording incoming edges? | [UART replay](../../verification/records/firmware-classifier-replay-uart/records/20261230-161633-85236c9.md): of 800 undamaged signals 431 came back complete from the first byte, none with a wrong byte |

The classifier uses the pages, the buffer and the cycle counter
together. It misses fast UART sent without pauses more often: 82.9 % named.
The UART replay is a demonstrator, not a receiver to build on: it shows what one
buffer keeps while the chip is still deciding which protocol it hears. It does
not replace the UART receive program, which has its own, tested rates.
