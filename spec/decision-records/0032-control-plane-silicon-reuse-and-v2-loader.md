# 0032: Control-Plane Silicon Reuse Trade-Offs and Deferred v2 Out-of-Band Loader

Status: **Proposed 2026-12-24.** Not ratified; that takes the two `RATIFY-KEY`
reviews (`docs/ratification-gate.md`). It changes no RTL, no ISA file and no
target-spec value, relaxes no ratified text, and makes no target-spec row met.
Date: 2026-12-24
Issues: #945; deferred post-submission v2 silicon tracked in #946
(`loom:frozen`); supervisor firmware issues #866 (closed;
`firmware/asm/supervisor.asm`) and #944 (open).

**Numbering note.** At authoring time (`2026-12-24`), `origin/main` carries DRs
`0001`–`0018` and `0020`–`0029` (`0019` is an intentional gap; see
[`../README.md`](../README.md)), PR #930 (open at authoring time, since merged)
reserved `0030`
(`0030-emulator-pin-map-and-flash-layout.md`), and open PR #929 reserves `0031`
(`0031-low-speed-usb-receive-feasibility.md`). This record is therefore **0032**.

## Context

A protocol-emulator ASIC built around the thesis that **the 16-opcode ISA is the
product and every target protocol is firmware** (`CLAUDE.md`,
DR [`0001`](0001-isa.md)) invites a natural hardware-review question on its
control and configuration plane:

1. How do host commands and fresh protocol images enter the chip, and why does
   v1 reuse `Engine 0`, `boot_rom.asm`, and the reset-latched 2-wire shift path
   instead of adding a dedicated hardware SPI control slave?
2. What are the exact quantitative runtime costs of reusing `Engine 0` and the
   DR [`0027`](0027-multi-engine-8x4-architecture.md) control registers
   (`0x1A`–`0x1F`) when reconfiguring secondary engines without asserting global
   `rst_n`?
3. If a post-submission v2 silicon respin were taped out, what minimal RTL
   change would remove those runtime bottlenecks without adding package pins or
   altering `rtl/protocol_core.v`?

Today those mechanics sit across DR [`0010`](0010-protocol-pin-roles.md),
DR [`0012`](0012-control-space-and-runtime-pin-direction.md),
DR [`0013`](0013-program-loading.md), and
DR [`0027`](0027-multi-engine-8x4-architecture.md). This record consolidates the
v1 control-plane trade-off analysis against the committed RTL
(`src/tt_um_2amlogic_protocol_emulator.v`, `rtl/protocol_program_memory.v`,
`rtl/protocol_core.v`) and boot firmware (`firmware/asm/boot/boot_rom.asm`), and
records the deferred v2 out-of-band 2-wire hot-swap loader (#946,
`loom:frozen`) under `CLAUDE.md` deadline discipline (`2027-01-18` submission
freeze, DR [`0017`](0017-submission-isa-freeze.md)).

## Decision (proposed)

1. **Retain the frozen v1 silicon-reuse control plane unchanged for the
   `2027-01-18` submission** (`0` bytes changed in `rtl/` or `src/`, preserving
   every SHA-256 pin in `spec/isa-freeze.json` and all post-layout GDS/SDF/STA
   sign-off evidence).
2. **Document the exact v1 runtime supervisor trade-offs** so judge-facing
   architecture docs state both what silicon reuse saves at boot and what
   resident `Engine 0` supervision costs during live non-reset operation.
3. **Defer the out-of-band 2-wire run-phase shift loader to post-submission v2
   silicon** (tracked in issue #946, `loom:frozen`), rather than reopening the
   ratified v1 RTL before `2027-01-18`.

## Analysis

**Clock basis for every rate and time in this record.** All `Mbit/s`,
`kbit/s` and `us` figures are arithmetic on cycle counts (or `1 bit/clk`) at a
nominal `50 MHz` `clk`. No flow and no silicon measured them. `50 MHz` is
target-spec row 4, which is **unmet; not carried as met**. Both flows close
`20 ns` setup and hold post-route at the 3 corners DR
[`0007`](0007-row4-corner-set-under-the-macro.md) binds: the **LibreLane flow**
(record
[`20261212-021620-420f513`](../../verification/records/librelane-corner-timing/records/20261212-021620-420f513.md))
and the **klt flow** (`klt sta` `def` mode, record
[`20261212-021630-420f513`](../../verification/records/sta-corner-sweep/records/20261212-021630-420f513.md),
which does not apply the SDC's timing derates, clock transition or max fanout).
The row stays unmet because that is pre-silicon static timing from a single
nominal-RC SPEF: min/max-RC interconnect corners and a taped-out silicon clock
are unmeasured ([`gap-to-submission.md`](../gap-to-submission.md) row 4).


### 1. Why v1 reuses silicon instead of adding a dedicated hardware SPI control slave

#### (a) Counterfactual pad saving on Tiny Tapeout's 24-pin user interface

The Tiny Tapeout user module exposes exactly **24 signal pads**: 8 dedicated
inputs (`ui_in[7:0]`), 8 dedicated outputs (`uo_out[7:0]`), and 8 bidirectional
pads (`uio[7:0]`).

- **Counterfactual assumption stated explicitly:** Saying that silicon reuse
  saves **4 of 24 Tiny Tapeout signal pads (50% of bidirectional `uio[7:0]`)**
  assumes a hypothetical dedicated 4-wire hardware SPI control slave (`CS_N`,
  `SCK`, `MOSI`, `MISO`) permanently wired onto four `uio` pads so it could
  both receive commands/images and return readback/CRC status. (An input-only
  3-wire write-only slave on `ui_in` would avoid `uio` but could return no
  in-band MISO status without also claiming a `uo_out` or `uio` pad; by
  contrast, the shipped UART boot loader uses dedicated pins `ui_in[1]` RX and
  `uo_out[0]` TX — Tiny Tapeout USB-UART bridge option B — and consumes zero
  `uio` pads.) The `50%` of `uio` figure depends on that placement: a 4-wire
  slave on three `ui_in` pads plus one `uo_out` pad (`MISO`) would still take
  4 of the 24 signal pads, but **no** `uio` pad.
- **How v1 avoids permanent control-pad ownership:**
  * **Layer 1 banked serial shift (`MODE = ui_in[7]` high at `rst_n` release):**
    All four `protocol_program_memory` banks latch `ui_in[7]` on the first
    rising `clk` edge after `rst_n` release (`!started` in
    `rtl/protocol_program_memory.v`). While `ui_in[7]` remains high, only the
    bank selected by `load_en = (ui_in[3:2] == BANK_ID)` shifts `ui_in[0]`
    MSB-first at `1 bit/clk` and updates its `PM_CRC`; `uo_out[7:0]` outputs the
    `PM_CRC` byte, selected by `ui_in[1]`, of the bank that most recently
    committed a word (selecting a bank without completing a 16-bit word does
    not move the readout). Once
    `ui_in[7]` drops low to start `run_phase`, `uo_out[7:0]` reverts to the
    disjoint `PIN_UO_MASK` crossbar. Under DR [`0010`](0010-protocol-pin-roles.md),
    `ui_in[7]` (`PROG_MODE`) has **no protocol role in the run phase**, and
    `ui_in[0]` (`PROG_SER`) has **no protocol role in the run phase** except in
    the CAN profile (`CAN_RXD`, after loading has ended).
  * **Layer 2 firmware boot ROM (`MODE = ui_in[7]` low at `rst_n` release):**
    `Engine 0` fetches from the 232-word synthesized `boot_rom.asm`
    (`rtl/protocol_boot_rom.v`, addresses `0x00..0xE7`). Under strap
    `ui_in[6:5] == 2'b01` (SPI-flash boot from the Tiny Tapeout QSPI Pmod on
    `uio[0..3]`), `boot_rom.asm` drives `CS0` (`uio[0]`), `MOSI` (`uio[1]`), and
    `SCK` (`uio[3]`) via `UIO_DIR = 8'h0B` (`uio[2]` `MISO` input) for the
    `0x03` read (the whole strap-`01` boot, boot program's first instruction to
    the image's first, is a fixed 58,793 cycles: `boot-spi` record
    [`20261122-005918-d262032`](../../verification/records/boot-spi/records/20261122-005918-d262032.md),
    with the bench re-run in
    [`20261224-091005-7a106c4`](../../verification/records/boot-spi/records/20261224-091005-7a106c4.md)), and then **releases every `uio` pad back to
    high-Z input (`UIO_DIR = 8'h00`, `UIO_OUT = 8'h00`, so `uio_oe[7:0] == 8'h00`)
    on both pass (before `WCTL RUN`) and fail (before `HALT`)**. Under straps
    `00`/`11` (UART boot on `ui_in[1]` / `uo_out[0]`), `boot_rom.asm` holds
    `UIO_OUT = 8'hFF` and `UIO_OD = 8'hFF` (`uio_oe == 8'h00`) during receive
    and clears `UIO_DIR`, `UIO_OD`, and `UIO_OUT` to `8'h00` before handover.
    No silicon control block holds any of `uio[7:0]` in the run phase. On a
    physical demo board, released pads do not make the header free: DR 0013
    Finding F4 decides one device on the `uio` header at a time. After a strap
    `01` hand-over a user SPI program talks to the flash, no I2C peripheral can
    share the header, and UART is unaffected. To use another SPI device, remove
    the QSPI Pmod after boot (or boot with strap `00`/`10`). Holding CS0 high
    does not isolate it, because the SPI profile's CS is `uio[0]`, the flash's
    own CS0; that only isolates the flash from a program that leaves `uio[0]`
    alone, such as I2C.

#### (b) Preserving the "zero fixed-function protocol blocks" thesis from cycle 1

`CLAUDE.md` forbids fixed-function protocol peripherals in RTL unless a decision
record proves the ISA cannot meet the requirement. Building a synthesized SPI
slave or hardware UART framing block solely to load or command the chip would
put a fixed-function serial peripheral on the die while claiming serial
protocols are firmware. Executing `boot_rom.asm` on `Engine 0` demonstrates the
thesis from the first clock edge after reset: the chip boots itself over 8N1
UART (`434` cycles/bit) or SPI Mode 0 flash (`14`–`17` cycles/bit,
`<= f_clk/14`) using ordinary ISA instructions, while Layer 1 (`MODE = 1` shift
+ `PM_CRC`) provides an unbrickable recovery path that parses no protocol frame
at all (DR [`0013`](0013-program-loading.md) § Integrity).

#### (c) Zero asynchronous CDC or single-port SRAM arbitration jitter

Each engine executes out of a single-port `RM_IHPSG13_1P_256x16_c2_bm_bist`
`256 × 16` foundry SRAM macro clocked by `clk` with 1-cycle synchronous
fetch-ahead (DR [`0005`](0005-program-memory-implementation.md)). A dedicated
hardware SPI slave clocked by an external asynchronous `SCK` would require:

- clock-domain crossing (CDC) synchronization from `SCK` into `clk` (with its
  own metastability and verification surface; compare
  DR [`0021`](0021-async-input-sampling.md)); and
- port arbitration on the single-port SRAM (`A_ADDR`, `A_WEN`, `A_REN`). Any
  host write allowed to steal a cycle from a running engine's SRAM would stall
  instruction fetch on host-arrival edges, violating DR 0001's core timing
  invariant (`no_data_dependent_latency.sv`, target-spec row 3).

In v1, `MODE` (`ui_in[7]`) is latched only at `rst_n` release and runtime
secondary-SRAM writes (`sec_pm_we_1..3` on `WCTL SEC_PM_LO`, `0x1F`) are gated
by `!eng_run_mask[t]` in `src/tt_um_2amlogic_protocol_emulator.v`. Load and
instruction fetch are mutually exclusive on every SRAM port by construction,
introducing zero fetch-port arbitration jitter. The load path needs no CDC
logic because the v1 load host drives `clk` itself (DR
[`0013`](0013-program-loading.md)); the pins themselves are unsynchronized
(DR [`0021`](0021-async-input-sampling.md)).

---

### 2. Quantified v1 runtime trade-offs on the frozen DR 0027 hardware

> **Implementation status note (`2026-12-24`):** The SPI-flash slot loader
> (issue #866) is committed as `firmware/asm/supervisor.asm` (`188` words). It
> takes command bytes from the inter-engine mailbox, not from an external host,
> and never reads `SEC_PM_LO`: it checks the `CRC-16/XMODEM` of the bytes it
> received from flash. The live host-command supervisor (issue #944, open) is
> not committed. The figures below describe the architectural cost that a
> resident supervisor on `Engine 0` entails on the frozen DR 0027 hardware
> (`src/tt_um_2amlogic_protocol_emulator.v`).

#### (a) Concurrent protocol capacity (`3` vs `4` engines) and ingest rate

- **`3` remaining protocol engines instead of `4`:** Because `ui_in[7]`
  (`PROG_MODE`) is ignored once `run_phase` rises (`rtl/protocol_program_memory.v`)
  and supervisor `WCTL` writes to `ENG_CTRL` (`0x1A`), `PIN_UO_MASK` (`0x1B`),
  `PIN_UIO_MASK` (`0x1C`), and `SEC_PM_LO` (`0x1F`) are decoded exclusively from
  `Engine 0` (`eng0_ext_wctl` in `src/tt_um_2amlogic_protocol_emulator.v`),
  reconfiguring `Engines 1..3` at runtime without pulsing global `rst_n`
  requires **`Engine 0` to remain resident as a supervisor**. That leaves **`3`
  engines (`Engines 1..3`)** available for concurrent protocol waveforms rather
  than all **`4`**. The `4`-engine case is always initiated by `Engine 0`
  firmware: `eng_run_mask` resets to `4'b0001`, and only `Engine 0`'s
  `WCTL ENG_CTRL` raises bits `1..3` (DR 0027 `eng_active[j]`). `Engines 1..3`
  must also be loaded, either at reset via banked `MODE = 1` serial shift on
  `ui_in[3:2]` (which sets `eng_pm_loaded[j]` but starts none of them) or by
  `Engine 0` writing `SEC_PM_LO`. `Engine 0` then runs a protocol loop of its
  own without listening for further live host commands.
- **Software-polled ingest vs unbuilt hardware SPI rates:** A resident
  `Engine 0` supervisor must poll and shift incoming host or flash bits in
  firmware — for scale, `boot_rom.asm` receives 8N1 UART at `434` cycles/bit
  (`115.2 kbit/s` arithmetic at a `50 MHz` `clk`) and reads SPI flash at
  `14`–`17` cycles/bit (`~2.9`–`3.6 Mbit/s` at `50 MHz`), and straight-line
  `spi_mode0.asm` receives at `10` cycles/bit (`5 Mbit/s` at `50 MHz`) — rather
  than the **`25`–`50 MHz` shift clock typical of an unbuilt dedicated hardware
  SPI slave block** (an architectural reference estimate for a block that was
  not built; `50 MHz` is target-spec row 4's clock target, unmet as stated under
  *Clock basis* above).

#### (b) `255`/`256`-word `Engine 0` SRAM instruction budget

Once `boot_rom.asm` executes `WCTL RUN`, `rom_exit` in `rtl/protocol_core.v`
latches high until global `rst_n`: `Engine 0` cannot call back into boot-ROM
routines and has no stack or subroutine call instruction. Any resident
supervisor on `Engine 0` must fit inside one `256 × 16` SRAM macro
(`u_prog_mem.u_sram`, 8-bit `PC`):

- **`255` usable instruction words (`0x00..0xFE`)** when booted from signed SPI
  flash (`strap 01`) or verified by warm start (`strap 10`), where word `255`
  (`0xFF`) is reserved for the `CRC-16/XMODEM` signature (`mkflash.py`, DR 0013
  open item 1 and Finding F1 refusal of `0x0000`); or
- **`256` instruction words (`0x00..0xFF`)** when loaded unsigned via Layer 1
  (`MODE = 1`) serial shift or Layer 2 (straps `00`/`11`) UART boot.

Within those `255` or `256` words (and four 8-bit registers `R0`–`R3`), a
resident supervisor must fit its host/flash bit-bang transport, command
decode, `PM_ADDR` / `PM_DATA_HI` / `SEC_PM_LO` write loop, P1 CRC state
management, disjoint pin-mask updates, and `ENG_CTRL` start/stop sequencing.

#### (c) Secondary-bank `PM_CRC` accumulation, no SRAM readback, and 8-bit `RCTL SEC_PM_LO`

In `src/tt_um_2amlogic_protocol_emulator.v`, each secondary program-memory
instance `u_eng<j>_pm` (`j in 1..3`) is wired as:

```verilog
.pm_we      (eng_run_mask[j] ? eng<j>_pm_we      : sec_pm_we_<j>),
.pm_re      (eng_run_mask[j] ? eng<j>_pm_re      : 1'b0),
.pm_addr    (eng_run_mask[j] ? eng<j>_pm_addr    : pm_addr),
.pm_wdata   (eng_run_mask[j] ? eng<j>_pm_wdata   : pm_wdata),
.pm_crc_clr (eng_run_mask[j] ? eng<j>_pm_crc_clr : 1'b0),
```

and `RCTL Rd, SEC_PM_LO` (`0x1F`) returns `target_pm_crc_lo`, which muxes only
the low byte `eng<t>_pm_crc[7:0]` (`t = cfg_target_eng`). Three exact limits
follow on v1 hardware:

1. **No stopped secondary-SRAM readback (`pm_re == 1'b0`):** While Engine `j`
   is stopped (`eng_run_mask[j] == 0`), `pm_re` on `u_eng<j>_pm` is tied to
   `1'b0`. `Engine 0` can write words via `WCTL SEC_PM_LO`, but **cannot read a
   secondary engine's SRAM words back** to verify what was stored.
2. **Non-clearing secondary `PM_CRC` (`pm_crc_clr == 1'b0` while stopped):**
   While `eng_run_mask[j] == 0`, `pm_crc_clr` on `u_eng<j>_pm` is tied to
   `1'b0`. A stopped secondary bank's 16-bit `PM_CRC` therefore **clears only
   on global `rst_n`** (unless Engine `j` itself executes
   `WCTL PM_CRC_LO`/`PM_CRC_HI` while running). Across successive runtime
   reloads of bank `j`, `eng<j>_pm_crc` accumulates the running `CRC-16/XMODEM`
   over every word committed to bank `j` since reset. That includes words
   Engine `j` writes itself while running (`WCTL PM_DATA_LO`, the DR 0012
   data-memory idiom): the bank's CRC advances on
   `mem_wen = load_wen || run_wen`, where `run_wen = run_phase_r && pm_we`
   (`rtl/protocol_program_memory.v`). `Engine 0` never sees those words.
3. **Scope and limit of `Engine 0` P1 `CRC-16/XMODEM` verification:** `Engine 0`
   can configure its P1 primitive (`CRC_CFG`..`CRC_NEXT`, `0x10..0x15`,
   width 16, polynomial `0x1021`, `WCTL CRC_BYTE` = 9 fixed cycles/byte) both to
   check incoming host frames at full 16-bit `CRC-16/XMODEM` strength and to
   maintain bank `j`'s cumulative 16-bit CRC seed across reloads so the
   expected post-load `pm_crc[j][7:0]` byte is known. **That tracking holds
   only for a bank whose program, during its run phase, neither writes PM nor
   clears `PM_CRC`.** For any other bank (`modbus_rtu.asm` and
   `nec_ir_rx.asm` write PM, for example) the tracked seed is wrong once the
   program has done either, and the 8-bit readback cannot be compared with
   anything until `Engine 0` recovers the seed. The hardware permits that:
   reading `SEC_PM_LO` before and after each of two known probe writes to the
   stopped bank determines all 16 bits (one probe leaves two candidates;
   checked over all 65,536 seeds against the `crc16_word` polynomial step). It
   costs further `Engine 0` instructions, and no committed firmware does it.
   Also, **P1 checks only
   the words `Engine 0` received in registers — it cannot observe the secondary
   SRAM macro itself**. The **cumulative 8-bit `RCTL SEC_PM_LO` (`pm_crc[7:0]`)
   readback is the sole hardware check of what was committed to `u_eng<j>_pm`**,
   giving at best an 8-bit (`2^-8`) hardware commit check, and only when the
   seed is known, (versus full
   16-bit `PM_CRC_HI:PM_CRC_LO` on `Engine 0` or Layer 1 `uo_out`).

---

### 3. Deferred v2 silicon design: out-of-band 2-wire hot-swap loader (#946)

Per `CLAUDE.md` deadline discipline (`2027-01-18` submission deadline) and the
DR [`0017`](0017-submission-isa-freeze.md) ISA/RTL freeze, **this enhancement
is out of scope for v1 and touches zero v1 RTL files**. It is recorded here and
tracked in issue #946 (`loom:frozen`) for a post-submission v2 tapeout.

- **Estimated hardware footprint (`~650`–`1,000` NAND2-equivalents,
  unsynthesized estimate; `0` extra pins; `0` bytes changed in
  `rtl/protocol_core.v`):** The v2 loader adds a run-phase command/framing state
  machine around the existing 16-bit serial shift path in
  `rtl/protocol_program_memory.v` and `src/tt_um_2amlogic_protocol_emulator.v`.
  No v2 RTL has been written or synthesized; the range is a hand count. One
  NAND2-equivalent is the area of `sg13cmos5l_nand2_1` (`7.2576 um^2`, PDK
  LEF), which makes a `sg13cmos5l_dfrbpq_1` flip-flop `6.75`, a `mux2_1` `2.5`
  and a `mux4_1` `5.25`:

  | Component (assumed) | NAND2-equivalents |
  |---|---|
  | `47`–`63` new flip-flops: packet header/data shift register (`14` bits if `data16` reuses a bank's `shift_reg`, else `30`, taking `op` as `4` bits), CRC-16 guard (`16`), bit, word and state counters (`17`) | `320`–`430` |
  | Hold/load `mux2` in front of those flip-flops | `120`–`160` |
  | CRC-16 guard XORs and residue/compare check | `25`–`55` |
  | `4:1` mux for the upper `PM_CRC` byte (`8` bits) | `40` |
  | Per-bank write-address and counter load/clear | `40`–`80` |
  | Command decode, FSM next-state, per-bank stop/clear/start gating and load-failed bit | `100`–`200` |
  | Input synchronizers on `ui_in[7]` / `ui_in[0]` (`clk`-synchronous host only; see below) | `0` |
  | **Total** (rounded) | **`~650`–`1,000`** |

  The range excludes clock-tree, timing-repair and drive buffers.
- **Zero extra package pins by decoupling `ui_in[7]` + `ui_in[0]` from global
  `rst_n`:** Under DR [`0010`](0010-protocol-pin-roles.md), `ui_in[7]`
  (`PROG_MODE`) has no run-phase protocol role and `ui_in[0]` (`PROG_SER`) is
  unused in the run phase by every committed profile except CAN (`CAN_RXD`).
  Decoupling the 2-wire shift loader from global `rst_n` lets an external host
  assert `ui_in[7]` during `run_phase` (when nothing else drives `ui_in[0]`)
  to shift a framed, CRC-16-guarded supervisor packet
  (`{target_engine, op, addr_or_mask, data16}`) on `ui_in[0]` at **`1 bit/clk`**.
  Driven by a host synchronous to a `50 MHz` `clk`, `1 bit/clk` equals
  **`50 Mbit/s`** on the wire (`50 MHz` is target-spec row 4's clock target,
  unmet; see *Clock basis* above).
- **Load op: an auto-incrementing stream, not one packet per word:** The load
  command sends one header (`target_engine` 2 bits, `op` 4 bits, start address
  8 bits, word count in `data16`: `30` bits), then the words back to back, then
  one CRC-16 over header and payload. A full 256-word bank is `4,096` payload
  clocks (`81.92 us` at `50 MHz`, **payload only**) and `30 + 4,096 + 16 =
  4,142` clocks (`82.84 us`) framed, excluding inter-packet gaps and the
  separate stop, clear, mask and start packets (`46` clocks each). Words reach
  SRAM before the trailing CRC is checked, which is safe only because the target
  engine stays stopped until a later start command; a failed check must block
  that start. (A packet per word, at `46` bits each, would instead take `11,776`
  clocks = `235.52 us`.) The field widths are assumptions for this estimate,
  not a ratified format.
- **Hot-swap scope: `Engines 1..3` only:** The v2 loader can stop one secondary
  engine `t in 1..3` (`eng_run_mask[t] <= 0`), pulse an explicit per-bank
  `pm_crc_clr[t]` without asserting global `rst_n`, stream up to `256` words
  into `u_eng<t>_pm` while `t` is stopped (keeping single-port SRAM load and
  fetch mutually exclusive per bank), update the disjoint `PIN_UO_MASK` /
  `PIN_UIO_MASK`, and restart it. **`Engine 0` is not a target.** It has no stop
  path (`eng_run_mask <= {eng0_wdata[3:1], 1'b1}` forces bit 0), its bank has no
  stopped-bank loader mux, and `rom_exit` clears only on global `rst_n`. Adding
  those would be further RTL, outside the estimate above, with restart
  semantics still to be designed, so `Engine 0`'s program is replaced only
  through a global reset. **`Engine 0` no longer needs to stay resident as a
  supervisor**, so all **`4` engines can run concurrent protocols** while a
  stopped secondary engine is reloaded out-of-band, with no disturbance or cycle
  jitter on the running engines. This assumes `Engine 0`'s program does not
  write `ENG_CTRL` while the loader is in use.
- **Integrity check and its limit:** The loader itself compares the packet's
  trailing CRC-16 with the header and payload it received, and on a mismatch
  refuses to start that engine. **The verdict does not reach the host:** once
  `run_phase` is high, `uo_out` carries `core_uo_out`, not the `PM_CRC` byte,
  and this design adds no return pin. It is write-only, the same limit § 1(a)
  notes for an input-only 3-wire slave. A host that needs an acknowledgement
  must give up an output pad or rely on firmware on a running engine to report
  it, and neither is designed or estimated here. The upper `PM_CRC` byte mux in
  the table serves a control-space read by an engine, not a host path.
- **CDC and pin limits:** The loader adds no CDC logic **only if the host
  sources `clk`, or is clocked from it, and meets setup and hold on `ui_in[7]`
  and `ui_in[0]`**: the chip has no synchronizer on either pin (DR
  [`0021`](0021-async-input-sampling.md)), and unlike the v1 reset-time latch of
  `MODE`, a run-phase loader samples both on every clock. An asynchronous host
  is out of scope for this design and for the gate estimate above; supporting
  one would need input synchronizers and a re-derived bit-framing scheme and
  load rate. `ui_in[0]` is a dedicated input pad that the CAN profile wires to
  the transceiver's `R` output (`CAN_RXD`, sampled by the engine; DR 0010). The
  host and the transceiver cannot both drive it, so run-phase loading is
  unavailable while a CAN transceiver is connected to that pin.

### Summary comparison

| Dimension | v1 reset-time load (shipped, DR 0013 + DR 0027) | v1 live resident `Engine 0` supervisor (frozen HW; #866 slot loader committed, #944 open) | Hypothetical dedicated 4-wire HW SPI slave (rejected counterfactual) | Deferred v2 out-of-band 2-wire loader (#946, `loom:frozen`, unbuilt) |
|---|---|---|---|---|
| Dedicated run-phase `uio` pads consumed | **`0`** (`boot_rom.asm` releases `uio[0..3]` to hi-Z on pass/fail; UART uses `ui_in[1]`/`uo_out[0]`) | **`0` hardware pads** (firmware uses chosen host pins, e.g. `ui_in[1]`/`uo_out[0]` or flash `uio[0..3]`) | **`4` of `24` signal pads** (`50%` of `uio[7:0]`, counterfactual `CS_N`/`SCK`/`MOSI`/`MISO` all on `uio`; other placements take fewer `uio` pads) | **`0` extra pads** (reuses `ui_in[7]` + `ui_in[0]`, unused in run phase outside CAN `ui_in[0]`) |
| Fixed-function protocol RTL on die | **Zero** | **Zero** | **1 SPI slave peripheral** (violates `CLAUDE.md` thesis) | **Zero** (`1 bit/clk` shift framing; no SPI/UART clock domain only with a `clk`-synchronous host, asynchronous host out of scope) |
| Concurrent protocol engines during live host control | **`4`**, once `Engine 0` firmware enables `Engines 1..3` via `WCTL ENG_CTRL` (the banked load alone runs only `Engine 0`; reloading via `MODE=1` resets all 4) | **`3`** (`Engines 1..3`; `Engine 0` stays resident as supervisor in `255`/`256`-word SRAM) | `4` (only with dual-port RAM or stopped-bank gating + CDC) | **`4`** (`Engines 0..3` all free for protocols; a stopped target among `Engines 1..3` is reloaded out-of-band) |
| External host load rate | `1 bit/clk` (`50 Mbit/s` sync to a nominal `50 MHz` `clk` in `MODE=1`; row 4 unmet); `115.2 kbit/s` UART / `~3.6 Mbit/s` SPI in ROM | Software-polled firmware rates (e.g. `434` cyc/bit UART or `10`–`17` cyc/bit SPI) | `25`–`50 MHz` asynchronous `SCK` (**unbuilt reference estimate**; requires CDC) | **`1 bit/clk`** (**`50 Mbit/s`** from a `clk`-synchronous host at a nominal `50 MHz`; row 4 unmet) |
| Secondary-bank `PM_CRC` clear & hardware commit check | Cleared by `rst_n`; full 16-bit `PM_CRC` on `uo_out` (`MODE=1`) | Stopped `pm_crc_clr == 0`, `pm_re == 0`; cumulative **8-bit** `RCTL SEC_PM_LO` (`pm_crc[7:0]`) + P1 16-bit RX check; expected byte needs a known seed (§ 2(c)) | Design-dependent | Per-bank `pm_crc_clr` without `rst_n`; on-chip packet CRC-16 check gates start, **no host-visible verdict** (**`~650`–`1,000` NAND2-equivalents, unsynthesized estimate**) |

## Alternatives considered

1. **Add a dedicated 4-wire hardware SPI control slave on `uio` in v1.**
   Rejected: consumes 4 of 24 user signal pads (50% of `uio[7:0]`) under the
   4-wire `uio` counterfactual, introduces a fixed-function protocol peripheral
   in RTL against `CLAUDE.md`, and requires asynchronous `SCK`-to-`clk` CDC plus
   SRAM port arbitration.
2. **Slip the decoupled 2-wire run-phase shift loader into `rtl/` before
   `2027-01-18`.** Rejected: `rtl/` and `src/` are frozen under DR 0017 / DR 0028
   with evidence recorded against that RTL that a change would have to
   regenerate: LibreLane-flow post-route timing and SDF simulation at 3
   corners (the SDF benches run through `klt functional-verification`); the
   LibreLane `gds`/`precheck` workflow; klt LVS, which matches the LibreLane
   post-route netlist but not the klt/Yosys reference; and the formal proofs.
   This is not a clean sign-off: klt DRC reports `violations` (all inside the
   SRAM macro,
   [DR 0023](0023-sram-macro-nwell-drc-findings.md)), and target-spec row 4 is
   unmet. Reopening top-level and program-memory RTL weeks before the
   deadline violates `CLAUDE.md` deadline discipline for an optimization that v1
   already covers functionally (either 4 engines started by `Engine 0` firmware
   after loading, or 3 dynamic engines + resident `Engine 0` supervisor firmware).
3. **Leave the control-plane trade-off undocumented.** Rejected: hardware
   reviewers naturally evaluate why configuration is firmware-assisted in v1 and
   whether the secondary `PM_CRC` / 3-of-4 live-engine trade-offs were
   deliberate.

## Consequences

- **Zero RTL, firmware, or freeze-pin changes.** `rtl/`, `src/`,
  `spec/isa-freeze.json`, and every ratified decision record's `Status:` line
  remain untouched.
- **Submission architecture clarity.** [`docs/submission/architecture.md`](../../docs/submission/architecture.md)
  gains a concise control-plane trade-off subsection next to `## Boot and load path`
  citing this record, and updates its `Proposed`-records summary in
  `## Limitations and open items`.
- **Clean post-submission v2 handoff.** Issue #946 (`loom:frozen`) holds the
  deferred v2 RTL work and formal non-interference proof requirements until
  post-submission v2 development opens.
