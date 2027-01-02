# Architecture and instruction set

Updated 30 December 2026 for S.6. This is submission
[deliverable D2](../../docs/submission/README.md). The design keeps the 16-opcode core frozen by
[DR 0017](../../spec/decision-records/0017-submission-isa-freeze.md) and the
four-engine allocation of [DR 0027](../../spec/decision-records/0027-multi-engine-8x4-architecture.md).
[DR 0037](../../spec/decision-records/0037-program-pages-shared-buffer-and-cycle-counter.md)
describes the ratified S.5 memory expansion.
[DR 0039](../../spec/decision-records/0039-second-buffer-pin-change-capture-and-watch-timer.md)
adds a second shared buffer, pin-change capture and a reply timer in S.6.
The timing and board results below are for S.6. See
[the verification report](verification.md) for the evidence by revision
and [the decision history](../../docs/submission/ai-use.md) for the scope of ratification.

The tables marked as checked below are compared with the assembler
([`firmware/tools/asm.py`](../../firmware/tools/asm.py)) and the independent
ISA model ([`verification/reference_models/isa.py`](../../verification/reference_models/isa.py))
by `python3 scripts/check_architecture.py`, which `npm run lint` and CI run.
See [the table contract](#the-table-contract) at the end.

## What the design is

A tiny CPU whose instructions read pins, write pins, count cycles and hit
timing, so that UART, SPI and I2C are **firmware**. There is no UART, SPI or
I2C block on the die. The one guarantee everything rests on: **no
instruction's cycle count depends on data.** Every cost is fixed by the
instruction word itself (an opcode, a `WAIT` immediate, or a control-register
index), so the clock cycle of every pin read and pin write can be computed
from the program text along any given execution path.

- Four 8-bit registers `R0`–`R3`, two flags `Z` and `C`, an 8-bit PC.
- 16 opcodes in a fixed 16-bit word. The opcode table is full.
- Four 8-bit pin ports, addressed by a 2-bit field: two readable, two
  writable.
- A control space of named registers, reached through two operand
  combinations that were 1-cycle no-ops in the original ISA (`WCTL`, `RCTL`).
  It holds the runtime `uio` direction, program-memory access, a load CRC,
  status, CRC and line coding, mailboxes, buffer controls and timers.
- 1,024 × 16-bit program memory per engine, in four pages of 256 words (four
  dedicated `RM_IHPSG13_1P_1024x16_c2_bm_bist` foundry SRAM macros across four concurrent
  `protocol_core` instances on the `8×4` die,
  [DR 0027](../../spec/decision-records/0027-multi-engine-8x4-architecture.md)),
  loaded by a serial path that needs no firmware (`ui_in[3:2]` selects bank
  `0..3`), by a boot ROM written in this ISA on Engine 0 (`SEC_PM_LO` populates
  Engines 1–3), or by any running program through the control space. At reset,
  Engine 0 owns all pins (`0xFF`) and Engines 1–3 are halted with `0x00` masks,
  so every single-engine program executes bit- and cycle-identically.
- Two independent 1,024 × 16-bit shared buffers. Together with the four
  program memories these give 12 KiB in six macros. A pin-change recorder
  can take over either buffer's write port while a program reads it.
- One shared 24-bit clock count and one 16-bit response timer. Firmware
  chooses the pins, timing, record format and interpretation.
- No private data memory, no stack, no calls, no interrupts.

## Block diagram

This view follows Engine 0, the only engine with the boot ROM. Each
of the three other engines has its own program SRAM and execution path.
The extension routes page selections, both shared buffers and the counters
to all four engines. Both capture units and the response timer can sample
either input bank.

```
          ui_in[7:0]                                   uio_in[7:0]
              |                                             |
  rst_n ----->+  MODE = ui_in[7], latched at rst_n release  |
              |                                             |
   +----------v---------------------------------------------v-----------+
   |                                                                    |
   |  serial load (MODE high): ui_in[0] -> 16-bit shift -> commit word  |
   |        |                                                           |
   |        v             fetch address (one cycle ahead)               |
   |  +--------------------------+        +-------------------------+   |
   |  | program memory           |<---+---| boot ROM (logic, a      |   |
   |  | 1024 x 16 SRAM, 1 port   |    |   | program in this ISA)    |   |
   |  | PM_CRC over every commit |    |   +------------+------------+   |
   |  +------------+-------------+    |                |                |
   |               | word             |                | word           |
   |               +-----------+------+----------------+                |
   |                           v      |                                 |
   |   next-PC mux: PC+1 / imm8 / Rs (RUN)                              |
   |                           |                                        |
   |   decode + execute, 1 cycle (WAIT n: n+1, control access: table)   |
   |   R0..R3 (8 bit)   {Z, C}   WAIT counter                           |
   |        |                                                           |
   |        +--> control space, k = imm8 (WCTL k, Rs / RCTL Rd, k)      |
   |        |    UIO_DIR UIO_OD | PM_ADDR PM_DATA_HI/LO | RUN           |
   |        |    PM_CRC BOOT_STATUS HW_ID | P1 CRC/LFSR | P2 NRZI+stuff |
   |        |                                                           |
   |        +--> OUT: uo_out register      OUT: uio_out register        |
   |                   |                        |    UIO_DIR, UIO_OD    |
   |  load phase: PM_CRC byte on uo_out         |         |             |
   |                   |                        |   pin-mode logic      |
   +-------------------|------------------------|---------|-------------+
                       v                        v         v
                   uo_out[7:0]            uio_out[7:0]  uio_oe[7:0]
```

The RTL is [`rtl/protocol_core.v`](../../rtl/protocol_core.v) (the frozen
single-engine core, control space `0x00..0x19`, and P1/P2 primitives — byte-identical
across all four engine instances),
[`rtl/protocol_engine_shim.v`](../../rtl/protocol_engine_shim.v) (zero-touch
1-cycle multi-engine and extension control-space intercepts at `0x1A..0x3F`),
[`rtl/protocol_program_memory.v`](../../rtl/protocol_program_memory.v)
(paged SRAM macro wrapper, port arbitration, serial load, `PM_CRC`),
[`rtl/protocol_extension.v`](../../rtl/protocol_extension.v) (page registers,
shared buffers, capture and timers at `0x20..0x3B`, except `0x30`),
[`rtl/protocol_boot_rom.v`](../../rtl/protocol_boot_rom.v) (generated from the
committed 232-word boot image) and the Tiny Tapeout top
[`src/tt_um_2amlogic_protocol_emulator.v`](../../src/tt_um_2amlogic_protocol_emulator.v)
(four-engine instantiation, disjoint `PIN_UO_MASK`/`PIN_UIO_MASK` pin crossbar,
single-cycle inter-engine byte mailbox, `uio_oe` pin-mode logic, load-phase
`uo_out` mux, and passive `tt_2am_owl_emblem` silicon artwork).
[`rtl/README.md`](../../rtl/README.md) maps them.

## Timing model

These are **logical** (cycle-level) statements. The section
[Logical timing and electrical evidence](#logical-timing-and-electrical-evidence)
says what has and has not been shown about delays at the pins.

- **Execute.** One instruction per cycle. Costs are in the instruction table:
  1 cycle, except `WAIT imm8` (`imm8 + 1`, so 1 to 256) and the control
  accesses the control table marks 2 or 9.
- **Fetch one cycle ahead.** The SRAM macro reads synchronously, so the
  address of the instruction that executes in cycle *N+1* is computed
  combinationally in cycle *N* by the next-PC mux and presented to the memory
  at the edge ending cycle *N* (DR 0005's fetch-ahead text, made part of
  DR 0001 by its 2026-10-11 amendment for #85). This costs nothing per
  instruction: every branch takes its target from `imm8` and reads the `Z`
  written by an earlier instruction, so a taken and an untaken `BZ`/`BNZ`
  both cost 1 cycle.
- **Fixed run-phase entry.** The first run-phase cycle only presents
  address 0; instruction 0 executes on the second. This +1 cycle happens once
  per reset and does not depend on data.
- **`IN` samples on the edge that retires it.** The value is in `Rd` from the
  next cycle.
- **`OUT` drives on the edge that retires it.** `uo_out` and `uio_out` are
  registers, not combinational paths, so a pin changes exactly one cycle after
  the `OUT` executes, never earlier.
- **Program-memory accesses stall fetch for exactly one cycle, always.** The
  macro has one port, so `WCTL PM_DATA_LO` (commit a word) and
  `RCTL PM_DATA_HI` (read a word) take a fixed 2 cycles. `WCTL RUN`
  (computed jump) also always pays one fetch cycle: 2, whatever the target.
  `WCTL CRC_BYTE` is a fixed 9 (1 + 8 stall).
- **`HALT`** retires in 1 cycle; the core then idles until reset.

The consequence is that a straight-line section's cycle count is the sum of
its instructions' table costs. The assembler computes exactly that for every
`.cyclesec` section and commits it next to the image
(`firmware/build/*.cycles.txt`).

A conditional branch may depend on data (that is its job); its cost may not.
A loop whose trip count comes from a pin is therefore a timing hazard when
it produces protocol timing. The assembler warns about it, and DR 0001 names
the legitimate case: an I2C ACK wait is a handshake, not a timing budget.

## Registers, flags and ports

- `R0`–`R3`: 8-bit general-purpose registers, cleared at reset.
- `Z`, `C`: flags, cleared at reset. Only `BZ` and `BNZ` read a flag (`Z`).
  No instruction reads `C`; it is defined so that a later revision inherits
  one meaning ([DR 0016](../../spec/decision-records/0016-isa-flag-and-shift-details.md)).
- Program memory is not data-addressable by ordinary instructions. Firmware
  reaches it only through the `PM_*` control registers.

Pin ports (checked table). `IN` and `OUT` name the port; the code rides
bits `[9:8]`.

<!-- arch-table:ports:begin -->
| Name | Code | IN | OUT | Tiny Tapeout signal |
|---|---|---|---|---|
| `UI_IN` | `00` | yes | no | `ui_in[7:0]`, dedicated inputs |
| `UIO_IN` | `01` | yes | no | `uio_in[7:0]`, bidirectional pins, input side (always readable) |
| `UO_OUT` | `10` | no | yes | `uo_out[7:0]`, dedicated outputs |
| `UIO_OUT` | `11` | no | yes | `uio_out[7:0]`, bidirectional pins, output side; direction is set by `UIO_DIR` / `UIO_OD` |
<!-- arch-table:ports:end -->

The two combinations a port's direction forbids are not wasted. `OUT` to
code `00` is `WCTL` and `IN` from code `10` is `RCTL` (the control space,
below). `OUT` to code `01` and `IN` from code `11` stay reserved 1-cycle
no-ops.

## Instruction encoding

```
 15  14  13  12 | 11  10 |  9   8  |  7   6   5   4   3   2   1   0
 ----opcode----- --Rd---  Rs / port  ---------imm8 / k / unused-------
```

Every word is 16 bits, decoded combinationally. Bits a form does not use
are 0 in assembled code. `OUT` and `WCTL` carry their **source** register
in `[11:10]` (the `Rd` field), because `[9:8]` holds the port code for every
I/O form.

Instruction table (checked). It has one row for each of the assembler's 16
opcodes and one for each of its two control-space mnemonics, which reuse the
`OUT` and `IN` opcodes.

<!-- arch-table:opcodes:begin -->
| Mnemonic | Opcode | Kind | Operands | Encoding | Cycles | Z | C | Effect |
|---|---|---|---|---|---|---|---|---|
| `NOP` | `0x0` | `none` | none | `0000 00 00 00000000` | 1 | unchanged | unchanged | nothing |
| `LDI` | `0x1` | `ldi` | `Rd, imm8` | `0001 dd 00 iiiiiiii` | 1 | unchanged | unchanged | `Rd` ← `imm8` |
| `MOV` | `0x2` | `rr` | `Rd, Rs` | `0010 dd ss 00000000` | 1 | unchanged | unchanged | `Rd` ← `Rs` |
| `ADD` | `0x3` | `rr` | `Rd, Rs` | `0011 dd ss 00000000` | 1 | zero | carry | `Rd` ← `Rd + Rs` mod 256 |
| `SUB` | `0x4` | `rr` | `Rd, Rs` | `0100 dd ss 00000000` | 1 | zero | borrow | `Rd` ← `Rd − Rs` mod 256 |
| `AND` | `0x5` | `rr` | `Rd, Rs` | `0101 dd ss 00000000` | 1 | zero | unchanged | `Rd` ← `Rd & Rs` |
| `OR` | `0x6` | `rr` | `Rd, Rs` | `0110 dd ss 00000000` | 1 | zero | unchanged | `Rd` ← `Rd` or `Rs` (bitwise) |
| `XOR` | `0x7` | `rr` | `Rd, Rs` | `0111 dd ss 00000000` | 1 | zero | unchanged | `Rd` ← `Rd ^ Rs` |
| `SHF` | `0x8` | `shf` | `Rd, LEFT` or `Rd, RIGHT` | `1000 dd 0r 00000000` | 1 | unchanged | shift-out | shift `Rd` one place, 0 fills (shift table) |
| `IN` | `0x9` | `in` | `Rd, UI_IN` or `Rd, UIO_IN` | `1001 dd pp 00000000` | 1 | unchanged | unchanged | `Rd` ← port, sampled on the retiring edge |
| `OUT` | `0xA` | `out` | `UO_OUT, Rs` or `UIO_OUT, Rs` | `1010 ss pp 00000000` | 1 | unchanged | unchanged | port register ← `Rs`; the pin changes one cycle later |
| `WAIT` | `0xB` | `wait` | `imm8` | `1011 00 00 iiiiiiii` | imm8 + 1 | unchanged | unchanged | stall; `WAIT 0` is 1 cycle, `WAIT 255` is 256 |
| `JMP` | `0xC` | `branch` | `imm8` or label | `1100 00 00 iiiiiiii` | 1 | unchanged | unchanged | `PC` ← `imm8` |
| `BZ` | `0xD` | `branch` | `imm8` or label | `1101 00 00 iiiiiiii` | 1 | unchanged | unchanged | `PC` ← `imm8` if `Z = 1`, else `PC + 1`; same cost either way |
| `BNZ` | `0xE` | `branch` | `imm8` or label | `1110 00 00 iiiiiiii` | 1 | unchanged | unchanged | `PC` ← `imm8` if `Z = 0`, else `PC + 1`; same cost either way |
| `HALT` | `0xF` | `none` | none | `1111 00 00 00000000` | 1 | unchanged | unchanged | stop; the core idles until reset |
| `WCTL` | `0xA` | `wctl` | `k, Rs` | `1010 ss 00 kkkkkkkk` | control table | unchanged | unchanged | control register `k` ← `Rs` (`OUT` to port `00`) |
| `RCTL` | `0x9` | `rctl` | `Rd, k` | `1001 dd 10 kkkkkkkk` | control table | unchanged | unchanged | `Rd` ← control register `k` (`IN` from port `10`) |
<!-- arch-table:opcodes:end -->

Legend. **Encoding**: `0`/`1` are fixed bits; `dd` is `Rd`, `ss` the source
register, `pp` the port code, `r` the shift direction, `iiiiiiii` the
immediate or branch target, `kkkkkkkk` the control index. **Z**: `zero`
means `Z` ← (8-bit result = 0). **C**: `carry` is bit 8 of the 9-bit sum,
`borrow` is 1 exactly when `Rd < Rs` unsigned (bit 8 of the 9-bit
difference), `shift-out` is the bit shifted out. `unchanged` means the
instruction does not write that flag. The flag rules are DR 0001's table as
completed by DR 0016's four rulings: `SUB`'s `C` is a borrow, `SHF` leaves
`Z`, the logic operations leave `C`, `SHF` fills with 0.

There is no immediate ALU form and no add- or subtract-with-carry: a
countdown keeps `LDI R_one, 1` outside the loop and `SUB R_count, R_one`
inside it. Delays above 256 cycles are loops with a constant trip count.

Shift table (checked). The direction is bit 8 (`Rs[0]`) of the word.

<!-- arch-table:shift:begin -->
| Direction | Rs[0] | Fill | C |
|---|---|---|---|
| `LEFT` | 1 | 0 | `Rd[7]` |
| `RIGHT` | 0 | 0 | `Rd[0]` |
<!-- arch-table:shift:end -->

## Control space

`WCTL k, Rs` writes control register `k`; `RCTL Rd, k` reads it. `k` is the
immediate, so every access's cost is fixed by the program text
([DR 0012](../../spec/decision-records/0012-control-space-and-runtime-pin-direction.md),
with DR 0015's P1/P2 indices from DR 0012's 2026-10-10 note). No control
access writes `Z` or `C`. The assembler accepts the names below or a number.

Control register map (checked). `reserved` means the map assigns nothing in
that direction (see [Reserved encodings](#reserved-encodings)).

<!-- arch-table:control:begin -->
| k | Name | W | R | Write cycles | Read cycles | Meaning |
|---|---|---|---|---|---|---|
| `0x00` | `UIO_DIR` | yes | yes | 1 | 1 | per-pin push-pull drive enable for `uio[n]` |
| `0x01` | `UIO_OD` | yes | yes | 1 | 1 | per-pin open-drain enable; wins over `UIO_DIR` |
| `0x02` | `PM_ADDR` | yes | yes | 1 | 1 | program-memory word address for the next `PM_DATA_*` access |
| `0x03` | `PM_DATA_HI` | yes | yes | 1 | 2 | W: latch the high byte. R: read `PM[PM_ADDR]`, return the high byte, latch the low byte |
| `0x04` | `PM_DATA_LO` | yes | yes | 2 | 1 | W: commit `{HI, Rs}` to `PM[PM_ADDR]`, then `PM_ADDR + 1`. R: return the latched low byte, then `PM_ADDR + 1` |
| `0x05` | `RUN` | yes | no | 2 | reserved | `PC` ← `Rs`, fetch from program memory (leaves the boot ROM; also the one computed jump) |
| `0x06` | `PM_CRC_LO` | yes | yes | 1 | 1 | R: low byte of the CRC-16/XMODEM of every committed word. W: clears all 16 bits |
| `0x07` | `PM_CRC_HI` | yes | yes | 1 | 1 | R: high byte of that CRC. W: clears all 16 bits |
| `0x08` | `BOOT_STATUS` | no | yes | reserved | 1 | bit 0: a serial load ended since reset; bit 1: this instruction was fetched from the boot ROM |
| `0x09` | `HW_ID` | no | yes | reserved | 1 | design revision, `0x01` |
| `0x10` | `CRC_CFG` | yes | yes | 1 | 1 | P1: `[4:0]` width − 1, `[5]` reflected, `[6]` read-out inversion; a write rewinds the byte pointer |
| `0x11` | `CRC_POLY` | yes | yes | 1 | 1 | P1 polynomial, one byte at the byte pointer, pointer + 1 |
| `0x12` | `CRC_STATE` | yes | yes | 1 | 1 | P1 state, one byte at the byte pointer, pointer + 1; reads masked to the width |
| `0x13` | `CRC_BIT` | yes | no | 1 | reserved | P1: one CRC/LFSR step with data bit `Rs[0]` |
| `0x14` | `CRC_BYTE` | yes | no | 9 | reserved | P1: eight steps with the bits of `Rs` (1 + 8 stall cycles, fixed) |
| `0x15` | `CRC_NEXT` | no | yes | reserved | 1 | P1 read-out: state, inverted if configured, masked, one byte, pointer + 1 |
| `0x16` | `LINE_CFG` | yes | yes | 1 | 1 | P2: `[1:0]` NRZI mode, `[3:2]` stuff rule, `[6:4]` N; write bit 7 loads the line level |
| `0x17` | `LINE_PUT` | yes | no | 1 | reserved | P2: present data bit `Rs[0]`; on a stuff slot the stuff bit goes out instead |
| `0x18` | `LINE_OUT` | no | yes | reserved | 1 | P2: bit 0 the line level, bit 1 its complement |
| `0x19` | `LINE_STUF` | no | yes | reserved | 1 | P2: bit 0 set when the last `LINE_PUT` was a stuff slot |
| `0x1A` | `ENG_CTRL` | yes | yes | 1 | 1 | DR 0027: W (Engine 0): `[5:4]` target engine, `[3:1]` secondary run mask (when `[7] = 0`). R: `{cfg_target_eng, engine_id, eng_run_mask}` |
| `0x1B` | `PIN_UO_MASK` | yes | yes | 1 | 1 | DR 0027: W (Engine 0): assign `uo_out` mask to target engine and clear those bits from other engines. R: own `uo_mask` |
| `0x1C` | `PIN_UIO_MASK` | yes | yes | 1 | 1 | DR 0027: W (Engine 0): assign `uio` mask to target engine and clear those bits from other engines. R: own `uio_mask` |
| `0x1D` | `MBOX_DATA` | yes | yes | 1 | 1 | DR 0027: W: send byte to `mbox_dest` inbox and set its valid bit. R: read own inbox byte and clear own valid bit |
| `0x1E` | `MBOX_STATUS` | yes | yes | 1 | 1 | DR 0027: W: `[1:0]` set outgoing `mbox_dest`, `[7]` clear own inbox valid. R: `{own_valid, 0, mbox_dest, mbox_valid[3:0]}` |
| `0x1F` | `SEC_PM_LO` | yes | yes | 1 | 1 | DR 0027: W (Engine 0): commit `{PM_DATA_HI, Rs}` to stopped target engine SRAM at `PM_ADDR`. R: `pm_crc[cfg_target_eng][7:0]` |
| `0x20` | `PM_PAGE` | yes | yes | 1 | 1 | DR 0037: `[1:0]` data page. `[5:4]` next `RUN` page on write, current page on read |
| `0x21` | `BUF_CFG` | yes | yes | 1 | 1 | DR 0037: Engine 0 selects writer `[1:0]` and reader `[5:4]` |
| `0x22` | `BUF_WLO` | yes | yes | 1 | 1 | DR 0037: writer sets write pointer low byte. Read latches high bits |
| `0x23` | `BUF_WHI` | yes | yes | 1 | 1 | DR 0037: writer sets write pointer bits 9:8. Read returns latched bits |
| `0x24` | `BUF_RLO` | yes | yes | 1 | 1 | DR 0037: reader sets read pointer low byte. Read latches high bits |
| `0x25` | `BUF_RHI` | yes | yes | 1 | 1 | DR 0037: reader sets read pointer bits 9:8. Read returns latched bits |
| `0x26` | `BUF_HI` | yes | yes | 1 | 1 | DR 0037: stage high byte for store or read high byte at read pointer |
| `0x27` | `BUF_LO` | yes | yes | 1 | 1 | DR 0037: store word and advance write pointer or read low byte and advance reader |
| `0x28` | `CYC_LO` | no | yes | reserved | 1 | DR 0037: read cycle count low byte and latch all upper bits |
| `0x29` | `CYC_HI` | no | yes | reserved | 1 | DR 0037: read latched bits 15:8 of cycle count |
| `0x2A` | `CAP_CFG` | yes | yes | 1 | 1 | DR 0039: Engine 0 configures Buffer-1 hardware pin-change capture mode and source |
| `0x2B` | `CAP_MASK` | yes | yes | 1 | 1 | DR 0039: Engine 0 8-bit pin mask for Buffer-1 pin-change capture |
| `0x2C` | `WATCH_CFG` | yes | yes | 1 | 1 | DR 0039: prescaled response-window and push-pull contention monitor configuration and status |
| `0x2D` | `WATCH_MASK` | yes | yes | 1 | 1 | DR 0039: 8-bit pin mask for response-window reply sense |
| `0x2E` | `WATCH_LO` | yes | yes | 1 | 1 | DR 0039: W: reload low byte. R: counter low byte and latch high byte |
| `0x2F` | `WATCH_HI` | yes | yes | 1 | 1 | DR 0039: W: reload high byte. R: latched counter high byte |
| `0x31` | `BUF2_CFG` | yes | yes | 1 | 1 | DR 0039: Engine 0 selects Buffer-2 writer `[1:0]` and reader `[5:4]` (clears `BUF2_HI` and `MSG_COUNT`) |
| `0x32` | `BUF2_WLO` | yes | yes | 1 | 1 | DR 0039: Buffer-2 writer sets write pointer low byte. Read latches high bits |
| `0x33` | `BUF2_WHI` | yes | yes | 1 | 1 | DR 0039: Buffer-2 writer sets write pointer bits 9:8. Read returns latched bits |
| `0x34` | `BUF2_RLO` | yes | yes | 1 | 1 | DR 0039: Buffer-2 reader sets read pointer low byte. Read latches high bits |
| `0x35` | `BUF2_RHI` | yes | yes | 1 | 1 | DR 0039: Buffer-2 reader sets read pointer bits 9:8. Read returns latched bits |
| `0x36` | `BUF2_HI` | yes | yes | 1 | 1 | DR 0039: stage high byte for Buffer-2 store or read high byte at Buffer-2 read pointer |
| `0x37` | `BUF2_LO` | yes | yes | 1 | 1 | DR 0039: store word to Buffer-2 and advance write pointer or read low byte and advance reader |
| `0x38` | `CYC_TOP` | no | yes | reserved | 1 | DR 0039: read bits 23:16 of cycle count latched on `CYC_LO` |
| `0x39` | `MSG_COUNT` | yes | yes | 1 | 1 | DR 0039: Buffer-2 writer increments 8-bit message counter; read returns message counter |
| `0x3A` | `CAP2_CFG` | yes | yes | 1 | 1 | DR 0039: Engine 0 configures Buffer-2 hardware pin-change capture mode and source |
| `0x3B` | `CAP2_MASK` | yes | yes | 1 | 1 | DR 0039: Engine 0 8-bit pin mask for Buffer-2 pin-change capture |
<!-- arch-table:control:end -->

`0x0A`–`0x0F`, `0x30`, and
`0x3C`–`0xFF` are unassigned. Every DR 0001/0012/0015 control register resets to 0 except
`HW_ID` (`LINE_OUT`'s complement bit therefore reads 1); DR 0027's multi-engine registers reset to Engine 0 owning all pins (`ENG_CTRL = 0x01`, Engine 0 `PIN_UO_MASK = PIN_UIO_MASK = 0xFF`, ring `mbox_dest`). Per-field detail of
P1 and P2 is in the datasheet, [`docs/info.md`](../info.md) § How it works,
and in [DR 0015](../../spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md).

### Program pages, shared buffers and timestamps

Each engine starts in page 0. Branches use the eight-bit address in the
current page. To enter page 2 at address 7, write `0x20` to `PM_PAGE`, then
write `7` to `RUN`. This leaves the data window (`PM_DATA_*`) on page 0.
[The SWD target](../../verification/records/firmware-swd-target/records/20261230-155018-3a79f60.md)
uses a 1,009-word image linked across all four pages. Serial load reaches
all 1,024 words per engine. UART boot loads up to 256 words. SPI flash and
warm start use 255 words plus a CRC. The ROM checks only page 0.

Engine 0 assigns a writer and a reader to each buffer independently.
`BUF_CFG` selects them for buffer 1 and `BUF2_CFG` for buffer 2. They can
be the same engine. The writer gets even cycles and the reader gets odd
cycles. Each register access takes one cycle. Software must space `BUF_LO`
stores at least two cycles apart and allow at least four cycles after the
read pointer moves before either byte is read. Read `BUF_HI` first because
the selected reader advances the pointer on `BUF_LO`. If the reader is
already waiting at a word, allow two cycles after observing the write
pointer advance before reading the word. Allow three cycles if the writer
may set the write pointer in the very next cycle after a store.

Apply the same schedule to `BUF2_*`. The pointers are word addresses modulo
1,024. Read a pointer's low byte before its high two bits. Writing
`BUF2_CFG` clears the staged high byte and `MSG_COUNT`. Each write to
`MSG_COUNT` by the assigned buffer 2 writer increments it modulo 256,
regardless of the data byte. Publish the count after the last store of
a message. The counter does not track free space or increment on capture.

For a consistent 24-bit time, read `CYC_LO`, `CYC_HI`, then `CYC_TOP`.
The first read snapshots both upper bytes for that engine. S.5 firmware
reading only the first two bytes still gets the low 16 bits. At 50 MHz
the full count wraps every 335.54432 ms.

### Capturing a stream while another engine reads it

Engine 0 sets `CAP_MASK` to the bits of interest, then writes `CAP_CFG`.
Bit 2 selects `ui_in` when set and `uio_in` when clear. The second recorder
uses `CAP2_MASK` and `CAP2_CFG` and writes only buffer 2. Each recorder
samples once per clock. A change on several selected pins in the same
sample gives one record. The pin byte holds the whole bank. A mask write
applies to the next sample. Enabling a steady pin creates no edge, even
if its level changed while masked. Select mode `00` to disable capture.
The reserved mode `11` also disables it.

| Mode bits 1:0 | Words in address order, high byte first | Records per ring | Minimum sustained spacing at 50 MHz |
|---|---|---:|---:|
| `01` | `{time[7:0], time[15:8]}`, then `{pins, changed_mask}` | 512 | 4 clocks (80 ns) |
| `10` | `{pins, time[7:0]}` | 1,024 | 2 clocks (40 ns) |

For example, a change on bit 4 to pin value `0x90` at count `0x1234`
writes `0x3412`, `0x9010` in mode `01`, or `0x9034` in mode `10`.
Subtract timestamps modulo 65,536 or 256. A gap of one full period is
indistinguishable from zero. The fast format wraps in 5.12 µs at 50 MHz.

Use an even start address for two-word records. To stop, write mode `00`
and wait for status bit 7 (busy) to clear before reusing the writer or
taking the final pointer snapshot. A started pair finishes as a unit.
Check bit 6 (overflow) before rearming. An edge while the writer cannot
accept a new record sets this flag, even if the pins return to the old
level before the next free slot. If a new level persists, the first free
slot records it with the later time. The change mask reflects the last
recorded values of the selected pins. Treat the timing of such a stream
as incomplete. The ring can overwrite unread data without setting overflow.
Bound the acquisition
length or keep the reader within one lap of the writer.

### Waiting for a reply

The four engines share one timer. Give it one software owner. Concurrent
writes to the same watch register favor the lowest engine number. Set
`WATCH_MASK`, write the reload bytes `WATCH_LO` and `WATCH_HI`, then write
`WATCH_CFG`. The mask selects reply pins. It does not limit contention detection.
While the timer is armed, the contention bit sets 3 clock edges after an outside
driver overrides a push-pull level held for more than 5 clocks, and 6 after the
chip changes an output that stays at the other level on the pin
([measured](../../verification/records/s6-capture-limits/records/20261231-042738-df0aa6c.md)).

| `WATCH_CFG` bits | Write | Read |
|---|---|---|
| 1:0 | `00` every clock, `01` every 16, `10` every 256, `11` disarm | Bit 0 armed, bit 1 reply seen |
| 2 | Input bank as for capture | Timed out |
| 3 | Ignored | Push-pull contention detected |
| 4 | Freeze on first reply | Selected input bank |
| 5 | Any masked pin low instead of a transition | Freeze enabled |
| 6 | Ignored | Low level enabled |

A zero reload times out immediately. Prescaling divides the countdown
only. The monitor checks for a reply every clock, including the final
tick. A reply on that tick wins. Without freeze the counter keeps running
to zero after a reply. Read `WATCH_LO` before `WATCH_HI` for a coherent
remaining count. For example, `WATCH_CFG = 0x30` freezes on a low level
at a selected `uio_in` pin with no prescaling. Recheck status before
starting a new window, which clears the previous result.

The capture and watch inputs use two sampling registers in series. Allow
two clocks for the sampled input to reach the monitor, including at the
deadline. The ordinary `IN` instruction still samples the raw port.
Contention detection checks readback on each push-pull output after its
drive state has held steady for five clocks. Toggling another pin leaves
this check active. Released and open-drain pins are excluded. This is a diagnostic after
driving a pin. Use a fixture with known, compatible pin assignments.

[Four example programs](../../firmware/examples/s6/README.md) exercise the two
recorders concurrently, store messages for playback and try a sequence
of protocol exchanges. Firmware decides which replies to accept.

### Runtime pin direction and open drain

Each `uio[n]` pin's mode comes from `UIO_OD[n]` and `UIO_DIR[n]`, both set by
firmware at run time:

| `UIO_OD[n]` | `UIO_DIR[n]` | Mode | `uio_oe[n]` |
|---|---|---|---|
| 1 | any | open drain: drives low on `uio_out[n] = 0`, releases on 1 | `~uio_out[n]` (`uio_out` here is port 11, the register `OUT` writes; the pad data of the pin is tied to 0) |
| 0 | 1 | push-pull output | 1 |
| 0 | 0 | input | 0 |

`uio_in` is always readable, so a released open-drain line reads back the
bus (I2C ACK, clock stretching, a PS/2 host pulling the clock low). At reset
`UIO_DIR = UIO_OD = 0`: every `uio` pin is an input and nothing is driven
until a program configures it. Because `uio_out` also resets to 0, an
open-drain program writes `OUT UIO_OUT` (release the lines) **before**
`WCTL UIO_OD`; `scripts/check_protocol_pin_roles.py` flags committed images
that do it the other way round. `RCTL` of `UIO_DIR`/`UIO_OD` returns the
register, not the effective `uio_oe` (DR 0012 open item 1, frozen as built).

The logic is two assignments in the top, from the core's port-11 register
`core_uio_out`: `uio_out = core_uio_out & ~uio_od` and
`uio_oe = (uio_od & ~core_uio_out) | (~uio_od & uio_dir)`. An open-drain
pin's pad data is the constant 0 and `uio_oe` alone carries the bit, so the
pad cannot drive high whatever the relative delay of the two nets
([DR 0020](../../spec/decision-records/0020-open-drain-pad-data-tied-low.md),
a conformance fix to DR 0012; issue #244). `uio_oe` is the same function of
port 11, `UIO_DIR` and `UIO_OD` as before, and no program can read the
`uio_out` pins, so nothing in this document's instruction or control tables
moved. The benches check the logical behaviour; the routed behaviour is
below.

### Program-memory access from firmware

`WCTL PM_ADDR` sets the address; `WCTL PM_DATA_HI` then `WCTL PM_DATA_LO`
commits a word and advances the address; `RCTL PM_DATA_HI` then
`RCTL PM_DATA_LO` reads one and advances. Every committed word, by this path
or by the serial load, updates `PM_CRC` (CRC-16/XMODEM, polynomial `0x1021`,
init 0, high byte of each word first). A write to the word fetched next
takes effect for fetches after the write retires; self-modifying code must
not rely on anything earlier. `WCTL RUN` jumps to `Rs` in program memory,
which is how the boot ROM hands over and how a running program can load and
start another one.

### What the control space is not

It holds pin direction, program-memory access, load integrity, identity, and
two **protocol-neutral** primitives: P1, a CRC/LFSR step with a programmable
polynomial and width, and P2, NRZI coding with a bit-stuffing counter.
DR 0015 admitted them under a four-part test: no framing, fixed latency, at
least three unrelated protocols need them, reached only through the control
space. Neither knows a frame, a start bit or an address; firmware builds
every packet. P3 (Manchester) failed the test and is not built; P4 (clock
recovery) is deferred.

## Reserved encodings

The hardware defines every encoding: a reserved write is a 1-cycle no-op
and a reserved read returns `0x00` in 1 cycle. The assembler treats them as
firmware bugs. Accesses the control map leaves unassigned are refused unless
`--allow-reserved` is given. The two I/O no-ops (`OUT` to port `01`, `IN`
from port `11`) and the control encodings spelled as plain `IN`/`OUT` are
refused with or without the flag (checked table; `error` means the assembler
refuses the line, a number is the assembled cycle count).

<!-- arch-table:reserved:begin -->
| Example | Default | With --allow-reserved | Hardware |
|---|---|---|---|
| `WCTL 0x30, R0` | error | 1 | unassigned index: 1-cycle no-op |
| `RCTL R0, 0xFF` | error | 1 | unassigned index: `0x00` in 1 cycle |
| `WCTL HW_ID, R0` | error | 1 | write to a read-only register: 1-cycle no-op |
| `RCTL R0, RUN` | error | 1 | read of a write-only register: `0x00` in 1 cycle |
| `OUT UIO_IN, R0` | error | error | `OUT` to port `01`: 1-cycle no-op |
| `IN R0, UIO_OUT` | error | error | `IN` from port `11`: 1-cycle no-op |
| `OUT UI_IN, R0` | error | error | this encoding is `WCTL`; write it as `WCTL` |
| `IN R0, UO_OUT` | error | error | this encoding is `RCTL`; write it as `RCTL` |
<!-- arch-table:reserved:end -->

## Boot and load path

How a program reaches program memory
([DR 0013](../../spec/decision-records/0013-program-loading.md), Ratified).
The datasheet [`docs/info.md`](../info.md) gives the host-side procedures and
cycle counts.

1. **Serial load (layer 1, no firmware, cannot be bricked).** Hold `MODE`
   (`ui_in[7]`) high across `rst_n` release. Each clock shifts one bit from
   `ui_in[0]`, MSB first; every 16th bit commits a word at an
   auto-incrementing address from 0. While loading, `uo_out` shows the
   running `PM_CRC` (low byte when `ui_in[1] = 0`, high byte when 1), so the
   host checks the load before it runs anything. Dropping `MODE` starts the
   run phase at address 0 with the fixed +1 entry cycle, and sets
   `BOOT_STATUS[0]`. `MODE` is latched only at reset release, so a running
   program cannot be reloaded under itself.
2. **Boot ROM (layer 2, firmware).** With `MODE` low at `rst_n` release the
   core fetches from a ROM synthesized as logic. Its content is an ordinary
   program in this ISA ([`firmware/asm/boot/boot_rom.asm`](../../firmware/asm/boot/boot_rom.asm)),
   assembled by the same assembler; [`rtl/protocol_boot_rom.v`](../../rtl/protocol_boot_rom.v)
   is generated from the committed image and checked against it in lint. It
   reads straps `ui_in[6:5]`: `00` UART load (RX `ui_in[1]`, TX `uo_out[0]`),
   `01` SPI-flash boot from a Tiny Tapeout QSPI Pmod on `uio[0..3]`, `10` warm
   start of an image already in memory if its CRC signature checks, `11` as
   `00`. Each verifies the image through `PM_CRC` before `WCTL RUN 0`, and
   never runs an image that fails. The UART receiver and the SPI controller
   here are firmware, like every other protocol on the chip.
3. **Runtime load.** Any running program can write program memory through
   `PM_*` and jump with `RUN`, for example to swap protocols.

The boot ROM is firmware, not ISA: DR 0017 does not pin its content, and
changes to it change this section's prose but not the instruction set. The
latest was PR #248 for issue #211 (merged 2026-10-11), which added the UART
frame's count-complement byte; the frame format is in
[`docs/info.md`](../info.md).

### Control-plane silicon reuse and deferred v2 loader

[DR 0032](../../spec/decision-records/0032-control-plane-silicon-reuse-and-v2-loader.md)
(`Proposed`, zero RTL/ISA changes) records why v1 reuses `Engine 0`, the
232-word `boot_rom.asm`, and the reset-latched 2-wire `ui_in[7]` + `ui_in[0]`
shift path rather than adding a dedicated hardware SPI control slave, what
runtime supervision costs on the frozen DR 0027 silicon, and what is deferred to
a v2 respin:

1. **Why v1 reuses silicon at boot and configuration:**
   - *Pad budget (counterfactual):* A hypothetical dedicated 4-wire hardware SPI
     control slave (`CS_N`, `SCK`, `MOSI`, `MISO`) permanently wired to
     bidirectional `uio` pads would consume **4 of 24 Tiny Tapeout signal pads
     (50% of `uio[7:0]`)**. The `uio` share depends on that
     placement (three `ui_in` pads plus one `uo_out` for `MISO` would use no
     `uio` pad). Instead, `boot_rom.asm`'s SPI-flash strap (`01`)
     drives `uio[0..3]` (`UIO_DIR = 0x0B`) only during boot and releases all
     `uio` pads to high-Z (`UIO_DIR = 0x00`) on both pass and fail, while the
     UART boot strap (`00`/`11`) uses dedicated `ui_in[1]` (RX) and `uo_out[0]`
     (TX) rather than `uio`, and Layer 1 serial shift uses `ui_in[7]` +
     `ui_in[0]` (neither pin has a run-phase protocol role in DR 0010 except
     `ui_in[0]` as `CAN_RXD` after load ends).
   - *Architectural thesis and determinism:* Booting via `boot_rom.asm` on
     `Engine 0` preserves the "zero fixed-function protocol blocks on the die"
     rule from cycle 1, and latching `MODE` (`ui_in[7]`) only at `rst_n` release
     (while gating `SEC_PM_LO` writes on `!eng_run_mask[t]`) avoids asynchronous
     `SCK`-to-`clk` CDC logic and cycle-stealing bus-arbitration jitter on the
     four single-port `RM_IHPSG13_1P_1024x16_c2_bm_bist` program SRAMs.
2. **Quantified v1 runtime trade-offs (frozen DR 0027 hardware):** As of
   `2026-12-29`, two separate `Engine 0` programs are committed: the flash-slot
   loader (#866, `firmware/asm/supervisor.asm`), which takes commands from the
   inter-engine mailbox, and the live host-command supervisor (#944,
   [`firmware/asm/host_supervisor.asm`](../../firmware/asm/host_supervisor.asm)),
   which takes framed UART commands on `ui_in[1]` and replies on `uo_out[0]`
   to stop, hot-load, re-mask, message and restart `Engines 1..3` without
   `rst_n` (see [`firmware/README.md`](../../firmware/README.md)). Rates here and below are
   arithmetic at a nominal `50 MHz` `clk`, not measurements: target-spec row 4
   is **unmet** (the LibreLane and klt flows both close it post-route at DR
   0007's 3 corners, but from a single nominal-RC SPEF; min/max-RC corners and
   a silicon clock are unmeasured).
   - *`3` vs `4` concurrent protocol engines and ingest speed:* Because `MODE`
     cannot re-enter serial load without a global `rst_n` and supervisor `WCTL`
     writes (`0x1A..0x1C`, `0x1F`) decode on `Engine 0` only, live non-reset
     external host control requires `Engine 0` to remain resident as supervisor,
     leaving **`3` protocol engines (`Engines 1..3`) instead of `4`** and
     ingesting commands/images at software-polled firmware rates
     (`host_supervisor.asm`: `50` cycles/bit UART, `1,000,000` baud by
     arithmetic at the unmet `50 MHz`, one command at a time; `boot_rom.asm`, at
     boot: `434` cycles/bit UART or `14`–`17` cycles/bit SPI) rather than
     the `25`–`50 MHz` shift clock of an unbuilt hardware SPI slave block (an
     unbuilt reference estimate).
     The `4`-engine case is always initiated by `Engine 0` firmware: the run
     mask resets to `4'b0001`, so loading banks `1..3` does not start them;
     `Engine 0` must write `WCTL ENG_CTRL` and then run its own protocol.
   - *Supervisor boot budget.* The SPI-flash and warm-start paths reserve
     page 0 word `255` for the CRC-16/XMODEM signature. The supervisor
     has 255 instruction words on that page, or 256 via UART. Serial load
     can fill all four pages. Once `RUN` leaves the boot ROM, `rom_exit`
     remains set until `rst_n`.
     `host_supervisor.asm` is `248` words, keeps scratch data in words
     `0xFC..0xFE` and leaves word `255` free for the signature.
   - *Stopped secondary-bank `PM_CRC` and readback limits:* While a secondary
     engine `j in 1..3` is stopped (`eng_run_mask[j] == 0`), `u_eng<j>_pm` ties
     `pm_re` to `1'b0` (`Engine 0` cannot read secondary SRAM back) and ties
     `pm_crc_clr` to `1'b0` (`PM_CRC` clears only on global `rst_n`), and
     `RCTL SEC_PM_LO` (`0x1F`) returns only `pm_crc[7:0]` (cumulative across
     reloads). `Engine 0` can verify received words at full 16-bit strength with
     P1 (`CRC-16/XMODEM`) and track the expected cumulative residue across
     reloads, but only for a bank whose program never writes PM or clears
     `PM_CRC` while running: its own `PM_DATA` writes also advance the CRC,
     unseen by `Engine 0`, which must then recover the seed (DR 0032 § 2(c))
     before the byte means anything. The 8-bit `RCTL SEC_PM_LO` readback is the sole hardware check
     of what was committed to the secondary SRAM. `host_supervisor.asm` checks
     the CRC-16 of the received frame and returns that byte to the host after a
     load; it does not itself compare it with an expected residue.
3. **Deferred v2 silicon enhancement (out of scope for frozen v1 RTL; open issue
   #946, `loom:frozen`):** For a post-submission v2 tapeout, an **unsynthesized
   architectural estimate of `~650`–`1,000` NAND2-equivalents** (component
   breakdown in DR 0032) in the top wrapper / program-memory
   shim (`0` extra package pins, `rtl/protocol_core.v` untouched) would decouple
   the 2-wire `ui_in[7]` + `ui_in[0]` shift port from global `rst_n` and add
   per-bank `PM_CRC` clear, allowing a
   `clk`-synchronous host (required, since neither pin has a synchronizer, DR
   0021; an asynchronous host is out of scope) to hot-swap stopped secondary engines (`1..3`; `Engine 0` has no stop path) out-of-band at
   **`1 bit/clk` (`50 Mbit/s` synchronous to a `50 MHz` `clk`, where `50 MHz` is
   row 4's unmet target)**. `Engines 0..3` are all free for protocols; during a
   reload the stopped target does not run and the other `3` are undisturbed. The proposed load op is an auto-incrementing stream: a 256-word
   bank is (arithmetic at that unmet clock) `81.92 us` of payload alone and `4,142` clocks (`82.84 us`) with its
   header and CRC-16, excluding the separate control packets. Loading needs
   the host to drive `ui_in[0]`, so it is unavailable while a CAN transceiver's
   `R` output is connected to that input pad (`CAN_RXD`, DR 0010). The loader
   checks the packet CRC-16 on chip and refuses to start a failed load, but no
   pin returns that verdict to the host.

## What the ISA does not do

- **No fixed-function protocol peripheral.** No UART, SPI, I2C, PS/2,
  WS2812, USB or Ethernet block. Each protocol on record is a committed
  program, graded against an independent model of that protocol. The only
  computation in the control space is the load CRC (the serial load runs no
  firmware that could compute it) and DR 0015's two protocol-neutral
  primitives.
- **No data-dependent latency.** No instruction waits for a pin, and no cost
  depends on a register. A blocking "wait for edge" was ruled out by DR 0015's
  admission test.
- **No private data memory, stack, subroutine call or interrupt.** Programs are
  flat loops over four registers; the shared buffer moves words between engines. `RUN` is the one computed jump.
- **No instruction reads `C`.** No branch-on-carry, no add-with-carry, no
  shift through carry.
- **No immediate ALU form and no shift that merges a bit.** This is why a
  full-duplex SPI byte that keeps the received bits runs slower than
  f_clk/4 (DR 0001's 2026-10-10 note): transmit with the sample taken fits
  4 cycles per bit; assembling the received byte takes 10 on DR 0010's pins.
- **No wider PC.** Branches stay inside a 256-word page; a program reaches its
  other three pages only through `PM_PAGE` and `RUN`.

## Logical timing and electrical evidence

**Logical timing** (cycle counts, the edge on which a pin changes) is what
the ISA defines. It is checked by RTL benches, by formal properties, by an
independent lockstep model and on the gate-level netlist at zero delay.

**Post-route timing.** On S.6 layout `3df15dc0b`, the worst setup slack is
[+3.8737 ns at the 50 MHz default](../../verification/records/librelane-corner-timing/records/20261230-182115-be9d350.md)
and [+0.5404 ns at 60 MHz](../../verification/records/librelane-corner-timing/records/20261230-182110-be9d350.md).
Worst hold slack is +0.1524 ns at both constraints. The figures apply at
the tile boundary. Silicon measurements are still outstanding.

- [Verification status](verification.md) separates the current layout from
  previous [delay-annotated regressions](../../verification/records/post-layout-sdf-regression/).
  The earlier firmware and boot simulations used different netlists.
- The `uio` pad model the protocol benches run on is logical and
  zero-delay: [`uio-pad-model`](../../verification/records/uio-pad-model/).
  It resolves the design's `uio_oe`/`uio_out`; it is not a characterization
  of the Tiny Tapeout IO cells.
- **Finding #244, fixed by DR 0020.** On the routed netlist with SDF delays,
  the top as first built drove an open-drain pin HIGH for part of a cycle on
  each release edge: `uio_oe[n]` was derived from `uio_out[n]` and the two
  reached the pins 50 to 210 ps apart. The pad data of an open-drain pin is
  now tied to 0. The routed-SDF I2C repeated-START run passes at all three
  corners on the fixed netlist, and the same run on the pre-fix netlist fails
  at all three with the pads driven high; both are in
  [`post-layout-sdf-regression`](../../verification/records/post-layout-sdf-regression/)
  (the pre-fix failures in the superseded `20261011-114800-e5a0bae` chain <!-- superseded-ok: frozen history of the #244 negative control -->
  and the fixed-netlist pass in the protocol record of the final layout,
  [`20270101-090931-31c84da`](../../verification/records/post-layout-sdf-regression/records/20270101-090931-31c84da.md),
  superseding the earlier 2x2 run record
  [`20261208-144827-1e3d0f2`](../../verification/records/post-layout-sdf-regression/records/20261208-144827-1e3d0f2.md) <!-- superseded-ok: the 2x2 run superseded by the 8x4 refresh; named as lineage -->;
  that chain supersedes the pre-fix one). The Tiny Tapeout
  IO cell and mux are outside the netlist, so this is the design's boundary,
  not a pad waveform. One case is left to firmware: writing `UIO_OD` on a pin
  that is push-pull and high at that moment (DR 0020, "Limits"); no committed
  program does.
- No synthesis, area or timing figure is quoted in this document. Those
  figures and the flow that produced each are in
  [`verification.md`](verification.md) and the records it cites.

## Evidence

Each line names the bench and the append-only record family. A record that a
later one supersedes stays in place; the live (not superseded) records are
the current results, and `verification.md` cites the specific ones.
[`verification.md`](verification.md) is the judge-facing account of what
each one shows, its oracle, its design level and its limits.

| Claim | Bench | Record family |
|---|---|---|
| Every opcode's result, on a numbered clock edge | [`test_protocol_emulator.py`](../../verification/test_protocol_emulator.py) | [`core-datapath`](../../verification/records/core-datapath/) |
| RTL matches an independent ISA model on every edge | [`test_isa_lockstep.py`](../../verification/test_isa_lockstep.py), [`isa.py`](../../verification/reference_models/isa.py) | [`isa-lockstep`](../../verification/records/isa-lockstep/) |
| No data-dependent latency (formal, unbounded for the harness model) | [`no_data_dependent_latency.sv`](../../verification/formal/no_data_dependent_latency.sv) | [`no-data-dependent-latency`](../../verification/records/no-data-dependent-latency/) |
| `OUT` visible one cycle later, never earlier (formal) | [`pin_write_latency.sv`](../../verification/formal/pin_write_latency.sv) | [`pin-write-latency`](../../verification/records/pin-write-latency/) |
| Control space: reset values, readback, reserved indices, fixed stalls, pin modes | [`test_control_space.py`](../../verification/test_control_space.py) | [`control-space`](../../verification/records/control-space/) |
| P1 and P2 against catalogue CRCs and an independent line decoder | [`test_primitives.py`](../../verification/test_primitives.py) | [`primitives`](../../verification/records/primitives/) |
| Serial load phase | [`test_program_memory.py`](../../verification/test_program_memory.py) | [`program-load-phase`](../../verification/records/program-load-phase/) |
| Load-phase CRC readout on `uo_out` | [`test_load_integrity.py`](../../verification/test_load_integrity.py) | [`load-integrity`](../../verification/records/load-integrity/) |
| Boot ROM: straps, warm start, refusal of bad images | [`test_boot_rom.py`](../../verification/test_boot_rom.py) | [`boot-rom`](../../verification/records/boot-rom/) |
| SPI-flash boot | [`test_boot_spi.py`](../../verification/test_boot_spi.py) | [`boot-spi`](../../verification/records/boot-spi/) |
| UART load | [`test_boot_uart.py`](../../verification/test_boot_uart.py) | [`boot-uart`](../../verification/records/boot-uart/) |
| `uio` pin modes through a logical pad model | [`test_uio_pads.py`](../../verification/test_uio_pads.py) | [`uio-pad-model`](../../verification/records/uio-pad-model/) |
| Assembler output runs as the assembler says | [`test_firmware_roundtrip.py`](../../verification/test_firmware_roundtrip.py) | [`firmware-assembler-roundtrip`](../../verification/records/firmware-assembler-roundtrip/) |
| Firmware and control space on the gate-level netlist (zero delay) | [`run-firmware-gate-level.sh`](../../flow/run-firmware-gate-level.sh) | [`firmware-gate-level`](../../verification/records/firmware-gate-level/) |
| Core test program, and the UART TX, SPI and I2C repeated-START firmware (`--suite protocols`), on the routed netlist with SDF, three corners | [`run-post-layout-sdf.sh`](../../flow/run-post-layout-sdf.sh) | [`post-layout-sdf-regression`](../../verification/records/post-layout-sdf-regression/) |

The protocols themselves (UART, SPI, I2C, WS2812, PS/2) are in the
datasheet's "Protocols as firmware" table, each with its program, bench and
record.

## Limitations and open items

- **Ratified RTL/ISA specification, with post-freeze `Proposed` firmware and
  trade-off records.** Target-spec rows 1–14 and all 23 RTL- and
  evidence-binding decision records (`DRs 0001–0005, 0007–0008, 0010,
  0012–0018, 0020–0027`) are Ratified via two-key (`RATIFY-KEY`) review
  (PR #242 / DR 0009, PR #483 / DR 0026, PR #826 / DR 0027, and Release `S.3` /
  DR 0028; `DRs 0006, 0009, 0028` are `Recorded`). Four decision records
  remain `Proposed`, none modifying `rtl/` or `src/`: pure-firmware baseline
  worksheet [DR 0011](../../spec/decision-records/0011-stretch-protocols-feasibility.md)
  (explicitly deferred past `2027-01-18`), two-engine 10BASE-T TX firmware [DR 0029](../../spec/decision-records/0029-10base-t-transmit-in-firmware.md),
  emulator pin map and flash layout
  [DR 0030](../../spec/decision-records/0030-emulator-pin-map-and-flash-layout.md),
  and control-plane silicon-reuse / deferred-v2-loader analysis
  [DR 0032](../../spec/decision-records/0032-control-plane-silicon-reuse-and-v2-loader.md).
- **Frozen, with audited amendments.** DR 0017 pins the ISA-defining files by
  SHA-256 in `spec/isa-freeze.json` (`scripts/check_isa_freeze.py` in CI).
  `rtl/protocol_core.v` retains its exact freeze hash (`d4bab243a80a…`); DR 0027
  added indices `0x1A..0x1F` via `rtl/protocol_engine_shim.v` and top-level
  crossbar/mailbox logic. The DR 0037 implementation adds `0x20..0x29`
  outside the core. DR 0039 extends the same interface through `0x3B`
  while reserving `0x30`.
- **#244**, the routed open-drain release glitch (above): fixed by ratified
  DR 0020 and formally proved glitch-free under arbitrary path skew in Lean 4,
  Yosys/SMT, and 3-corner SDF GLS.
- **#211 / PR #248**, the boot ROM's UART frame (`~(N-1)` count-complement byte
  before any word commit, DR 0013 finding F8): resolved and formally proved in
  `formal/lean/Layer5BootRom.lean`; a coordinated multi-bit
  corruption that flips count and complement consistently while also colliding
  CRC-16/XMODEM (`2^-16`) remains the mathematical CRC residual.
- **3-corner 4-state SDF & transistor-level SPICE pad coverage.** Beyond the
  `klt` routed-SDF core and 4-protocol records cited above, the 6-track silicon
  assurance suite ([`docs/silicon-assurance-audit.md`](../../docs/silicon-assurance-audit.md))
  uses the earlier S.5 layout (run `52359005000`) for 3-corner 4-state
  (`0/1/X/Z`) SDF GLS across all 16 single-engine
  protocols and all 4 concurrent multi-engine workloads. Cumulatively on S.5,
  `224/224` Track 1 runs passed (`168` post-route SDF corner runs and `56` 4-state RTL runs). It also runs
  SDF GLS across all 4 boot straps and 10 full-period (`0.0..19.8 ns`)
  reset-release offsets (Track 2, `27/27` boot-case and `30/30` offset runs
  PASS), plus `ngspice-47` PSP103
  transistor-level `sg13cmos5l_io` pad + Pmod pull-up transient audits.
- **2026-10-13 (issue #303): `IN` samples asynchronous pins directly.** There is
  no hardware two-flop input synchronizer, preserving deterministic 1-cycle `IN`
  sampling at 50 MHz (`20 ns`); per-firmware analysis and the deferred
  synchronizer option are bound in ratified
  [DR 0021](../../spec/decision-records/0021-async-input-sampling.md).
- **No fabricated silicon yet.** Shuttle tape-out is March 2027 (`ttihp27a`);
  every statement here comes from RTL/GL/SDF simulation, 8-layer formal proof,
  `ngspice` device transient analysis, or the 50 MHz Lattice ECP5 FPGA twin.

## The table contract

`scripts/check_architecture.py` reads only the five tables between
`<!-- arch-table:NAME:begin -->` and `<!-- arch-table:NAME:end -->` markers
(`ports`, `opcodes`, `shift`, `control`, `reserved`). Prose and the other
tables are free text. In a checked table:

- The header row names the columns; the checker finds them by name, so their
  order may change and extra columns (such as Effect or Meaning) are
  allowed. A missing column fails.
- Backticks are stripped from cells. A cell may not contain `|`.
- `ports`: one row per assembler port; `Code` is two binary digits; `IN` and
  `OUT` are `yes` or `no`.
- `opcodes`: one row per entry of the assembler's `OPCODES` and
  `CTL_MNEMONICS`, exactly once each. `Opcode` is `0x` and one hex digit;
  `Kind` is the assembler's operand kind; `Encoding` is 16 characters from
  `0 1 d s p r i k` (spaces ignored), where a letter run gives the field of
  the matching operand, and the letters present must be exactly the
  operands that instruction has (bits it does not use are written as the
  fixed 0/1 the assembler emits); `Cycles` is a number, `imm8 + N`, or `control table`;
  `Z` is `zero` or `unchanged`; `C` is `carry`, `borrow`, `shift-out` or
  `unchanged`.
- `shift`: rows `LEFT` and `RIGHT`; `Rs[0]` and `Fill` are 0 or 1; `C` is
  `Rd[0]` … `Rd[7]`.
- `control`: one row per entry of the assembler's `CTL_REGS`, exactly once
  each. `k` is `0x` and two hex digits; `W` and `R` are `yes` or `no`; a
  cycle cell is a number where that direction is assigned and `reserved`
  where it is not.
- `reserved`: each `Example` is one line of assembly; `Default` and
  `With --allow-reserved` are `error` or the assembled cycle count. Rows must
  cover the six reserved cases (unassigned write, unassigned read, write to
  a read-only register, read of a write-only register, `OUT` port `01`, `IN`
  port `11`).

What it compares: names, opcodes and kinds with `OPCODES`/`CTL_MNEMONICS`;
indices, permissions and per-direction latencies with `CTL_REGS` and the
reference model's `CONTROL`; ports with `PORTS`; the documented encoding and
cycle formula with words and `Instruction.cycles` the assembler produces for
every operand form (registers, both shift directions, every port, `WAIT 0`,
`WAIT 255`, branch targets, every assigned control index in each direction,
the reserved examples), and with the reference model's `static_cost`. The
assembler has no flag table, so the `Z` and `C` columns are compared with
the independent reference model's effects (`isa.py`, written from DR 0001 and
DR 0016) on representative operands: `ADD` carry, `SUB` borrow, logic
operations leaving `C`, `SHF` leaving `Z` and filling with 0. That checks
this document against existing sources; it is not a new proof of the ISA.
Every relative link in this file must resolve. The checker imports the
assembler and the model read-only and writes nothing.

Run it locally with Python 3 and nothing else:

```bash
python3 scripts/check_architecture.py
python3 scripts/test_check_architecture.py
```
