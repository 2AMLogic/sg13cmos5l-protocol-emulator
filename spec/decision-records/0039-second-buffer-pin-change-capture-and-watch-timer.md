# 0039: Second Shared Buffer, Hardware Pin-Change Capture and Response-Window Timer

Status: **Ratified 2026-12-31** — two RATIFY-KEY reviews on PR #1128
(`docs/ratification-gate.md`). It relaxes no ratified text and makes no
target-spec row met.
Date: 2026-12-29

**Numbering note.** DR 0037 added four program pages per engine, the first
1,024-word shared buffer (`0x21..0x27`), and the 16-bit cycle counter
(`0x28..0x29`). DR 0038 covers the one-step roster candidate. This record is
0039.

## Context

- In the S.5 layout (`222e0d44c`), the passive `tt_2am_owl_emblem` macro
  occupies `288.0 x 264.6 um` (`76,204.8 um^2`) — 95.6 % of the area of an
  entire `RM_IHPSG13_1P_1024x16_c2_bm_bist` (`236.8 x 336.46 um` =
  `79,673.7 um^2`). Shrinking the passive emblem to a compact `86.4 x 83.16 um`
  (`7,185.0 um^2`) top-right corner crest frees the single-row `44.96 um` PDN
  lattice slot at `(1440.0, 37.8)`. Moving the two right-hand program
  memories one slot to the right puts the **sixth `1,024 x 16` SRAM macro**
  at `(911.72, 37.8)`, next to the first shared buffer. The six single-port
  macros hold 12 KiB. The net increase of 10,654 µm² in combined SRAM
  and artwork area is 2.24% of the S.5 macro area, or 0.87% of the
  1,724.16 × 710.64 µm tile allocation. These are footprint calculations.
- In S.5, recording input edges into the shared buffer requires dedicating an
  entire `protocol_core` engine to `edge_capture.asm`, whose software polling
  loop has a `3`-cycle (`60 ns`) idle sampling period and an `11`-cycle
  (`220 ns`) post-edge blind window. That consumes one of the four engines and
  limits gapless high-rate capture.
- Using a single 1,024-word shared buffer forces firmware to choose between
  live waveform capture/replay, two independent concurrent channels, or
  retaining a history of past received messages.
- Probing an unknown peer across candidate protocols ("send a message via
  different protocols until it gets through properly") benefits from a
  protocol-neutral cycle countdown that detects whether a masked pin transition
  or active-low acknowledgement arrives within a response window, and whether a
  push-pull output contended with an external driver.

## Decision

1. **`rtl/protocol_core.v` and `rtl/protocol_program_memory.v` do not change.**
   All new state lives in `rtl/protocol_extension.v`, decoded at control
   indices `0x2A..0x3B` by widening `CTL_EXT_MAX` in
   `rtl/protocol_engine_shim.v` from `0x2F` to `0x3F`. Every new `WCTL` and
   `RCTL` retires in **1 clock cycle** with zero stalls.
2. **A sixth `1,024 x 16` SRAM macro (`u_ext.u_sram_b`) backs a second shared
   buffer (`BUF2_*`, `0x31..0x37`)** with the exact same single-port
   even-write / odd-read fixed-latency contract as `BUF_*` (`0x21..0x27`), plus
   an 8-bit message/record commit counter (`MSG_COUNT`, `0x39`) and bits
   `[23:16]` of the extended 24-bit free-running cycle counter (`CYC_TOP`,
   `0x38`, latched on `RCTL CYC_LO`). `MSG_COUNT` is specific to this device:
   firmware adds one after it commits a message, so a reader can see that a
   message is complete without parsing the ring. It counts modulo 256 and sets
   no flag when it wraps, so a reader must poll it at least once every 255
   messages. Each buffer is 2 KiB, 4 KiB in total. A buffer used by a recorder
   is not available to firmware at the same time.
3. **Two protocol-neutral hardware pin-change timestamp writers (`CAP_*` at
   `0x2A..0x2B` for Buffer 1; `CAP2_*` at `0x3A..0x3B` for Buffer 2)** sample
   a dedicated 2-FF input synchronizer (`sync_uio` or `sync_ui`, 32 flip-flops
   in `protocol_extension.v`) on every clock cycle (`20 ns` at 50 MHz) when
   enabled by Engine 0 and write masked pin changes into their buffer's
   even-cycle write slot in either:
   - **Mode `01` (2-word full-timestamp mode, `80 ns` / 4-cycle sustained):**
     writes the exact two-word record format of `edge_capture.asm`
     (`{cyc[7:0], cyc[15:8]}` followed by `{pins[7:0], changed_mask[7:0]}`),
     holding the visible write pointer (`BUF_WLO`/`BUF_WHI`) at the record's
     starting slot until word 1 commits to SRAM so `wptr` advances atomically
     by `+2`. Writing `CAP_CFG` / `CAP2_CFG` to stop capture while a record is
     in flight drains the started record to completion before advancing the
     public write pointer (no rollback over valid ring data; `CAP_CFG[7]`
     `busy` stays `1` and software `BUF_*` writes are gated until committed,
     and `CAP_CFG[6]` `ovf` stays latched across stop and clears on re-arm); or
   - **Mode `10` (1-word fast mode, `40 ns` / 2-cycle sustained):** writes
     `{pins[7:0], cyc[7:0]}` (`1,024` edges per buffer), draining any started
     word on stop before advancing `wptr`. Because the timestamp carries only
     `cyc[7:0]`, inter-edge gaps exceeding `255` cycles (`5.10 us` at 50 MHz)
     wrap modulo `256` and require Mode `01` (or external framing) to
     disambiguate.
   - **Why DR 0021 does not cover `CAP_*` / `WATCH_*`:** [DR 0021](0021-async-input-sampling.md)
     keeps `OP_IN` sampling raw pins because a synchronizer would add latency to
     every read and reopen the frozen design. It calls the synchronizer the
     right answer, deferred. There, the pin first lands in one register bit.
     In `protocol_extension`, one pin bit drives pointer increments (`wnext`), write strobes, previous-pin
     snapshots, and `WATCH_*` state; without the 2-FF synchronizer, an edge
     inside the setup aperture could update `cap_prev` without writing a record
     or corrupt `wnext`. The synchronizer adds a constant `+2`-cycle pipeline
     latency while leaving all inter-edge timestamp deltas (`dt`) unchanged and
     keeping `OP_IN` unchanged.
   - **Overflow and circular wrap semantics:** Capture tracks both the last
     recorded pin snapshot (`cap_prev`, refreshing unmasked bits `(cap_prev &
     cap_mask) | (cap_pins & ~cap_mask)` each cycle so unmasking an already-moved
     pin on an idle bus causes no phantom record, while every Mode `01` record's
     `changed_mask` equals `(pins ^ prev_record_pins) & cap_mask`) and the
     previous cycle's synchronized sample (`cap_seen`). If a masked pin
     transition arrives while the capture writer is busy (e.g. `< 4` cycles
     after a Mode `01` edge or `< 2` cycles after an odd-cycle Mode `10` edge),
     `CAP_CFG[6]` (`ovf`) latches `1` immediately, flagging both lost pulses
     (`A -> B -> A`) and coalesced/late-timestamped transitions (`A -> B -> C`,
     which record the new steady state once the writer frees up while keeping
     `changed_mask` accurate relative to `cap_prev`). Both buffers operate as
     circular `1,024`-word rings (`wptr` wraps `1023 -> 0` without stalling or
     comparing against `rptr`; software bounds capture windows or checks
     `BUF_WLO`/`BUF_WHI` so the writer does not lap the reader).
   At reset both capture writers are off (`00`), leaving `BUF_*` and `BUF2_*`
   under pure software control.

   **Recorder limits.** Each recorder has its own ring, and both can run at these
   limits together. The pins are sampled on every clock, but a recorder stores
   changes, not samples. Changes closer together than the sustained spacing are
   lost or merged, and set `ovf`. Times are at 50 MHz.
   [Measured from both sides of each limit](../../verification/records/s6-capture-limits/records/20261231-042738-df0aa6c.md).

   | Limit, per recorder | Full (mode `01`) | Fast (mode `10`) |
   |---|---|---|
   | Kept in the ring | the latest 512 changes | the latest 1,024 changes |
   | Kept for each change | all 8 pins, changed-pin mask, 16-bit time | all 8 pins, 8-bit time |
   | Sustained spacing between changes | 4 clocks (80 ns) | 2 clocks (40 ns) |
   | Longest gap with an unambiguous time | 65,535 clocks (1.31 ms) | 255 clocks (5.10 µs) |
   | A longer gap | reads modulo 65,536, no flag | reads modulo 256, no flag |
   | Changes too close together | `ovf` = 1 until capture is re-armed | the same |
   | Ring full | overwrites the oldest change, **no flag** | the same |
   | Shortest time to fill the ring | 2,048 clocks (40.96 µs) | 2,048 clocks (40.96 µs) |

   To keep more than one ring of changes, firmware must read the write pointer and
   drain the ring before it wraps. To time a gap longer than the limit, firmware
   must also read the 24-bit cycle counter, which itself wraps after 335.5 ms.
4. **A protocol-neutral 16-bit prescaled response-window and bus-contention
   monitor (`WATCH_*`, `0x2C..0x2F`)** counts down at `1x`, `16x`, or `256x`
   clock prescale (up to `16.78M` cycles = `335.5 ms` at 50 MHz), latching
   `GOT_REPLY` on any masked synchronized input transition relative to the
   immediately preceding cycle (updating `watch_base` each cycle in transition
   mode so changes occurring while a bit is masked out do not fire a false
   reply when later unmasked; or sensing active-low ACK level when
   `WATCH_CFG[5] = 1`), `TIMED_OUT` if the window expires with no reply, and
   `CONTEND` if any non-open-drain push-pull `uio` output (`uio_oe & ~uio_od`)
   has held the same `(oe, od, out)` drive state continuously for at least `5`
   prior clock cycles (absorbing pad round-trip plus the 2-FF input
   synchronizer latency and ignoring fast pin toggling) yet still disagrees
   with `sync_uio`. The mismatch rule is specific to this device. In clocks:
   - An outside driver forces a pin whose level the chip has already held for
     more than five clocks: `CONTEND` latches on the 3rd clock edge (60 ns).
   - The chip changes its output against a pin that stays at the other level:
     `CONTEND` latches on the 6th clock edge (120 ns).
   - It checks only while the monitor is armed, never on open-drain pins, and it
     does not report a conflict on a pin that the chip drives to a new level at
     least every five clocks. It reports a logic-level conflict, not a current.
     [Measured on all eight pins](../../verification/records/s6-capture-limits/records/20261231-042738-df0aa6c.md).

None of these primitives knows about any protocol: framing, decoding, archive
formatting, protocol probing, and channel bridging remain firmware on
`protocol_core`.

### Registers (`0x2A..0x3B`, all 1-cycle WCTL / 1-cycle RCTL)

| Index | Name | Write | Read |
|---|---|---|---|
| `0x2A` | `CAP_CFG` | Engine 0: `[1:0]` mode (`00` off, `01` 2-word, `10` 1-word), `[2]` `1`=`ui_in` / `0`=`uio_in` | `[7]` busy, `[6]` coalesced overflow, `[2]` src, `[1:0]` mode |
| `0x2B` | `CAP_MASK` | Engine 0: 8-bit pin mask for Buffer-1 capture | the same |
| `0x2C` | `WATCH_CFG` | `[1:0]` prescale (`00`=1, `01`=16, `10`=256, `11`=disarm), `[2]` `ui_in`, `[4]` freeze on reply, `[5]` active-low level sense | `[6:4]` cfg `[5,4,2]`, `[3]` `CONTEND`, `[2]` `TIMED_OUT`, `[1]` `GOT_REPLY`, `[0]` `ARMED` |
| `0x2D` | `WATCH_MASK` | 8-bit pin mask for reply sense (`CONTEND` checks all push-pull `uio` pins) | the same |
| `0x2E` | `WATCH_LO` | reload low byte (updates counter when disarmed) | counter low byte, and holds counter high byte |
| `0x2F` | `WATCH_HI` | reload high byte (updates counter when disarmed) | held counter high byte |
| `0x31` | `BUF2_CFG` | Engine 0: `[1:0]` writing engine, `[5:4]` reading engine (clears `BUF2_HI` and `MSG_COUNT`) | the same |
| `0x32` | `BUF2_WLO` | writing engine: Buffer-2 write pointer low byte | low byte, and holds bits `9:8` |
| `0x33` | `BUF2_WHI` | writing engine: Buffer-2 write pointer bits `9:8` | held bits `9:8` |
| `0x34` | `BUF2_RLO` | reading engine: Buffer-2 read pointer low byte | low byte, and holds bits `9:8` |
| `0x35` | `BUF2_RHI` | reading engine: Buffer-2 read pointer bits `9:8` | held bits `9:8` |
| `0x36` | `BUF2_HI` | writing engine: high byte of next Buffer-2 word | high byte at Buffer-2 read pointer |
| `0x37` | `BUF2_LO` | writing engine: stores word to Buffer-2, `wptr2 + 1` | low byte; for reading engine, `rptr2 + 1` |
| `0x38` | `CYC_TOP` | none | bits `[23:16]` of cycle counter held by `CYC_LO` |
| `0x39` | `MSG_COUNT` | Buffer-2 writing engine: increments 8-bit message counter by 1 | 8-bit message counter |
| `0x3A` | `CAP2_CFG` | Engine 0: Buffer-2 hardware capture mode & source | `[7]` busy, `[6]` coalesced overflow, `[2]` src, `[1:0]` mode |
| `0x3B` | `CAP2_MASK` | Engine 0: 8-bit pin mask for Buffer-2 capture | the same |

The four engines share the one watch timer. Give it one software owner. If two
engines write the same `WATCH_*` register in one clock, the lowest engine number
wins.

`0x30` and `0x3C..0x3F` stay unassigned: writes do nothing and reads return `0`.
All registers reset to `0`.

## Alternatives considered

- **`RM_IHPSG13_1P_4096x8_c3_bm_bist` (`236.8 x 618.3 um`) as the sixth macro.**
  Its `618.3 um` height spans `88 %` of the `703.08 um` core height, severing
  horizontal routing channels in the upper half of the die and introducing a
  second SRAM timing model (`c3` vs `c2`). Using a sixth identical
  `1024x16_c2` macro keeps all six memories at `y in [37.8, 374.26]`, leaving
  the entire upper half of the die open for standard cells and the corner
  artwork crest.
- **Dedicated UART/SPI/I2C hardware receivers or auto-negotiators.** Rejected
  per `CLAUDE.md` ("The ISA is the product; do not build fixed-function
  peripherals"). Hardware records only pin transitions, cycle counts, and
  driver contention.
- **Keep S.5 (`5 x 1024x16`).** Complete the S.5 release first so that
  it can serve as the fallback if S.6 fails physical sign-off or misses
  the `2027-01-12` freeze.

## Consequences

- `rtl/protocol_core.v` and `rtl/protocol_program_memory.v` remain byte-for-byte
  unchanged.
- The pinned files listed in `spec/isa-freeze.json` have amendments under DR 0017
  with this number: `rtl/protocol_extension.v`, `rtl/protocol_engine_shim.v`,
  `src/tt_um_2amlogic_protocol_emulator.v`, `firmware/tools/asm.py`, and
  `verification/reference_models/isa.py`.
- The compatibility target is identical pins and timing for S.5 programs
  that use only `0x00..0x29` and leave both capture writers disabled.
  Legacy tests that used `0x2A..0x2F` as reserved indices must instead
  probe `0x30` and the gap starting at `0x3C`.
- `Lean 4` Layer 6 (`isaWordCycles`) requires zero changes because every
  `0x2A..0x3F` `WCTL` and `RCTL` retires in 1 cycle, matching the universal
  1-cycle control latency outside `{0x03, 0x04, 0x05, 0x14}`.

## Verification

Layout results are for gds run 52719069817 at `3df15dc0b`.

| Question | Evidence |
|---|---|
| Does it meet timing? | LibreLane, three corners: [+0.5404 ns setup and +0.1524 ns hold at 60 MHz](../../verification/records/librelane-corner-timing/records/20261230-182110-be9d350.md), [+3.8737 ns setup at 50 MHz](../../verification/records/librelane-corner-timing/records/20261230-182115-be9d350.md) |
| Is the layout clean? | [DRC and LVS](../../verification/records/librelane-gds-signoff-check/records/20261230-182120-be9d350.md): LVS matches the routed netlist and the Tiny Tapeout precheck passes on the PDK's own DRC deck. klt's deck reports 105,240 n-well findings, 17,540 inside each of the six unmodified foundry SRAM macros and none outside them. They are not waived |
| Do the new registers behave as specified? | [RTL benches](../../verification/records/s6-dr0039/records/20261229-231506-a45fe0b.md): 12 of 12 directed and 7 of 7 random model checks pass, and all six deliberately damaged copies fail |
| What are the recorder and contention limits? | [Limit bench](../../verification/records/s6-capture-limits/records/20261231-042738-df0aa6c.md): 6 of 6 tests, RTL simulation of `protocol_extension` |
| Does the formal proof hold? | [Formal spine](../../verification/records/formal-spine/records/20261230-194445-ab05c50.md): 69 of 69 equivalence bundles, 582 output bits. The Lean loader and concurrency models cover 256 words, and the integrated loader and core proof covers eight |
| Do the recorders work on hardware? | [Two FPGA boards](../../verification/records/fpga-s6-recorders/records/20261230-154007-e60d64a.md): 40 of 40 runs. The final sources [build the same FPGA design](../../verification/records/fpga-s6-recorders/records/20261230-182504-eaca8b6.md). FPGA, not silicon |
| Do the S.5 functions still work on hardware? | FPGA, not silicon: [6,000 of 6,000 protocol switches named](../../verification/records/fpga-follow-demo/records/20261230-190006-e60d64a.md) and [516 of 516 CAN frames acknowledged](../../verification/records/fpga-can-handshake/records/20261231-030530-373e658.md) |
