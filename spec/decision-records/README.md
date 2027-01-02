# Decision Records (`spec/decision-records/`)

Numbered architecture and governance decision records for
`sg13cmos5l-protocol-emulator`.

Each record's own `Status:` header line is authoritative. Ratification is a
two-key human act (`RATIFY-KEY` EE + Market reviews on the carrying pull
request, enforced by [`docs/ratification-gate.md`](../../docs/ratification-gate.md)
and `scripts/check_ratification_gate.py`; see [`spec/README.md`](../README.md)
§ "How ratification works here"). `scripts/check_ratification_batch.py` (in
`npm run lint`) enforces that every decision record cited in `rtl/*.v` or
`src/*.v` exists and is `Ratified`, and prints the live list of uncited
`Proposed` records on stdout without requiring edits to the closed
[`spec/ratification-batch-2.md`](../ratification-batch-2.md) worksheet
(issue #954, operator ruling 2026-12-24).

## Still `Proposed` (unratified, uncited by `rtl/` or `src/`)

| Record | Current state | Scope & disposition |
|---|---|---|
| [`0011-stretch-protocols-feasibility.md`](0011-stretch-protocols-feasibility.md) | `Proposed baseline 2026-10-09` (explicitly deferred) | Hand-counted pure-firmware USB-LS and 10BASE-T baseline schedules carrying no verdict (ratified DR 0015 carries the stretch-protocol verdicts); explicitly deferred past `2027-01-18` per its 2026-12-12 note and DR 0028. |
| [`0029-10base-t-transmit-in-firmware.md`](0029-10base-t-transmit-in-firmware.md) | `Proposed 2026-12-24` | Lockstep two-engine 10BASE-T differential frame transmit in firmware (`eth_10bt_p.asm` / `eth_10bt_n.asm` at 60 MHz, 0 RTL/ISA changes), replacing DR 0015's deferral of 10BASE-T TX only. |
| [`0030-emulator-pin-map-and-flash-layout.md`](0030-emulator-pin-map-and-flash-layout.md) | `Proposed 2026-12-24` | Identify-then-join emulator pin map (`uio[3:0]` SPI flash, lower `uio` Pmod bus row, `uo_out[0]` status) and multi-image flash layout (checked by `scripts/check_protocol_pin_roles.py`), with 0 RTL/ISA changes. |
| [`0031-low-speed-usb-receive-feasibility.md`](0031-low-speed-usb-receive-feasibility.md) | `Proposed 2026-12-24` | Low-speed USB 1.1 receive feasibility on the frozen four-engine ISA: cycle budgets counted from assembled sketches (`sketches/0031-*.asm`, `0031_recount.py`), turnaround budget, and go/no-go verdicts for Step 2 (#913, #914), with 0 RTL/ISA changes (DR 0015 deferral untouched). |
| [`0032-control-plane-silicon-reuse-and-v2-loader.md`](0032-control-plane-silicon-reuse-and-v2-loader.md) | `Proposed 2026-12-24` | Quantitative trade-off record for v1 control-plane silicon reuse (`Engine 0` + `boot_rom.asm` + reset-latched 2-wire shift, 0 RTL/ISA changes) and deferred post-submission v2 out-of-band 2-wire hot-swap loader (#946, `loom:frozen`). |
| [`0033-classifier-contest-and-selection.md`](0033-classifier-contest-and-selection.md) | `Proposed 2026-12-25` | Pre-registered held-out RTL classifier contest between `classify_rules.asm` (#867) and `classify_learned.asm` (#868) on the frozen #864 `1,400`-trace test set (plus #878 companion real captures) and default classifier selection for Epic #862 Phase 3 (#870), with 0 RTL/ISA changes. |
| [`0034-protocol-switch-rejection.md`](0034-protocol-switch-rejection.md) | `Proposed 2026-12-27` | Protocol switching for the emulator (#886). The watch classifier and supervisor keep listening after the first answer, exclude the chip's own traffic, and require contrary evidence from two bursts to reject a held protocol. The watch UART peer checks for its start bit on the CAN receive wire. The record defines the rejection and acceptance status bytes and reports both switch latencies using the existing RTL and ISA. |
| [`0035-low-speed-usb-receive-only.md`](0035-low-speed-usb-receive-only.md) | `Proposed 2026-12-28` | Low-speed USB receive-only on the frozen four-engine ISA (DR 0031 Step 2a, #913): the four engine programs, the report pins, the structural CRC field gate, the SE0 glitch filter counted, the input envelope, the unresolved `IN` costed, and the amendment of DR 0015 for low-speed receive only. No RTL/ISA change. |
| [`0036-two-step-identification-roster-set.md`](0036-two-step-identification-roster-set.md) | `Proposed 2026-12-27` | Full-roster set and five-name baseline for #891. On `roster-v4`, `classify_rules.asm` gives 38.00 % wrong names and 45.38 % family recall. The architecture decision awaits a roster-capable candidate. |
| [`0038-one-step-roster-candidate.md`](0038-one-step-roster-candidate.md) | `Proposed 2026-12-28` | The roster-capable one-step candidate for #891 gave 16.30 % wrong names on `roster-v4`. The one-step test fails and DR 0036 admits step two. |
| [`0039-second-buffer-pin-change-capture-and-watch-timer.md`](0039-second-buffer-pin-change-capture-and-watch-timer.md) | `Ratified 2026-12-31` | A second shared buffer, pin-change recorders and a response timer for S.6 |
| [`0040-low-speed-usb-endpoint-zero.md`](0040-low-speed-usb-endpoint-zero.md) | `Proposed 2026-12-30` | Shared-pair EP0 enumeration with a digital host, counted turnaround, bus reset and transistor-level input characterization (#914). |
| [`0041-two-step-classifier.md`](0041-two-step-classifier.md) | `Proposed 2026-12-29` | The two-step candidate for #891, loaded from flash with no RTL change, gave 6.30 % wrong names on `roster-v4` (one step: 16.30 %). It still fails the 1.00 % limit and `spi` misses the 50 % threshold. |

## `Ratified` decision records

* **Batch 1 (PR #242, recorded in [`0009-two-key-ratification-act.md`](0009-two-key-ratification-act.md)):**
  `0001` (ISA), `0002` (flow of record), `0003` (firmware toolchain),
  `0004` (target-spec ratification register for rows 1–12).
* **Dedicated architecture acts:**
  `0026` (`8×4` tile allocation, PR #483),
  `0027` (4-engine concurrent `8×4` architecture, PR #826),
  `0037` (program pages, shared buffer and cycle counter, PR #1089),
  `0039` (second shared buffer, pin-change capture and response timer, PR #1128).
* **Batch 2 (Release `S.3` carrying PR, recorded in [`0028-second-two-key-ratification-act.md`](0028-second-two-key-ratification-act.md)):**
  `0005` (program-memory SRAM macro), `0007` (row-4 3-corner macro set),
  `0008` (open-drain `uio_oe` wiring), `0010` (protocol pin roles),
  `0012` (control space and runtime pin direction), `0013` (program loading and boot ROM),
  `0014` (area beyond `2×2`), `0015` (stretch protocols with neutral primitives),
  `0016` (ISA flag and shift details), `0017` (submission ISA freeze),
  `0018` (row-13 protocol choice), `0020` (open-drain pad data tied low),
  `0021` (async input sampling), `0022` (evidence artifact store),
  `0023` (SRAM macro NWell DRC findings), `0024` (LVS reference and coverage),
  `0025` (`supersedes` list form), plus target-spec rows 13 and 14.

## `Recorded` findings & act records (need no ratification key)

* [`0006-two-key-ratification-never-ran.md`](0006-two-key-ratification-never-ran.md) — 2026-09-26 finding of fact reconciling pre-gate `Ratified` claims to `Proposed`.
* [`0009-two-key-ratification-act.md`](0009-two-key-ratification-act.md) — record of the 2026-10-11 first two-key ratification act (PR #242).
* [`0028-second-two-key-ratification-act.md`](0028-second-two-key-ratification-act.md) — record of the 2026-12-12 second batch two-key ratification act (citing [`../ratification-batch-2.md`](../ratification-batch-2.md)).

*(Number `0019` is unused on `main`.)*
