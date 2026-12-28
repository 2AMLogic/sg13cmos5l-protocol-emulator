# 0036: Full-roster identification with the five-name baseline

This record was first filed as 0034. It was renumbered when #886's
protocol-switch record took that number on `main` (0035 is taken by open
PR #1059). The `20261227-170850-397bea4` evidence record still says
"DR 0034" and means this record.

Status: **Proposed 2026-12-27.** Not ratified; that takes the two `RATIFY-KEY`
reviews (`docs/ratification-gate.md`). It changes no RTL, no ISA file and no
target-spec value (DR [`0017`](0017-submission-isa-freeze.md) froze the ISA),
relaxes no ratified text, and makes no target-spec row met.
Date: 2026-12-27
Issues: #891 (phase 1 of epic #888); consumes #864 (frozen test set and
scorer), #866 (`supervisor.asm`), #867 (`classify_rules.asm`), #890
(`firmware/roster.json`); follows DR [`0033`](0033-classifier-contest-and-selection.md).

## Context

Epic #888 wants the chip to join a bus it has not been told about: listen,
name the protocol, load the matching program and answer. DR 0033 chose
`classify_rules.asm` (236 words) as the default classifier and found that
neither finalist names five protocols within the 1 % wrong-name limit. The
roster of #890 has sixteen protocols on `main`. Each engine has space for
256 words.

Issue #891 asks whether a single classifier can name the roster. If a
roster-capable candidate fails the agreed test, the proposed alternative
is a family classifier followed by a member classifier loaded from flash.
This record establishes the test set and measures the existing five-name
firmware against it.

## Readings and versioned set

Commit `397bea4bd` fixed the original readings. Commit `fea99bc2d`
pinned `roster-v2` with corrected SWD transfers and resets, JTAG scan
timing and full-speed USB idle polarity. Commit `ed98e1d33` pinned
`roster-v3` before replay. It corrects the DALI half-bit and frame
bounds, gives 1-Wire its first command-frame bounds, generates both
10BASE-T legs through TP_IDL and idle, adds the required CAN terminal
stuff bit, and sends an eight-byte DATA0 in each USB SETUP transaction.
Commit `98a756cfe` pinned `roster-v4` with standard-speed DS18B20
transactions that read a CRC-checked scratchpad, separate host and device
USB packet clocks and bounded turnaround at both speeds, and JTAG capture
bounds from entry into the first Shift-IR through its Update-IR latch.
Each split uses distinct trace IDs. With `--check`, the CLI verifies the
pin before either host or RTL scoring. The scorer maps the firmware name
`can` to `can_2a` for both readings and times every correct family decision.

| Open point | Reading |
|---|---|
| One-step test | A roster-capable candidate must fit in 256 words, match its host model on every RTL trace, give at most 1.00 % wrong names by #869's rule and name each member exactly on at least 50 % of its traces. |
| Minimum recognition | a classifier that always answers `unknown` fails too: every family named on at least 50 % of its member traces, and every member named at least once at member or family level |
| Name for an indistinguishable pair | Name the signal from its pulse shape. A different member of the same family earns family credit and counts as a wrong name under #869. |
| Time to acceptance | Measure from the first edge to the final member name. Report member and family timing separately for this baseline. For two steps, report the first commit, load and second commit separately. |
| Step-two answer | may be `unknown`, including when step one named the wrong family |
| Unknown | #864's three channel faults and two protocols outside the admitted roster, 10BASE-T and USB full-speed; any protocol name given to them is wrong by both rules |

**The set.** `verification/classifier/roster_set.json` pins `roster-v4` at seed `891001`, `1,000`
traces, SHA-256 `51de17fa422b82fe4c0bec4df950b54f26d7255bead361002fce2c725f2d3345`.
Fifty traces per admitted member and forty per unknown kind. With zero wrong
names the 95 % Wilson upper bound falls below 1 % at 381 traces and reaches
0.38 % at 1,000. MIDI, DMX512 and Modbus RTU have their own labels. The set
includes plain UART at 31,250 baud alongside MIDI. This split preserves
#864's test-set hash, scorer and recorded results.

**Admitted roster.** The sixteen `families` entries of `firmware/roster.json`
with `shipped_on_main` true. `10base_t` did not ship and is unknown traffic
here. `jtag` (#859) and `usb_ls` (#858) are admitted: both issues are closed
and their images are on `main`; the roster's exclusion reasons for them are
about the two-board hopping demo, not their wire format. Families are the
roster's `classifier_group`.

**Limitation.** The set has one generator source and no independent second
source. It is held out for `classify_rules.asm`, whose thresholds were fitted
on #864's `train` split only. Any classifier *trained* on this set needs an
independent source before it is scored on it.

## Five-name baseline on the full roster

The 236-word `classify_rules.asm` emits `uart`, `can`, `i2c`, `spi`,
`ws2812` or `unknown`. The RTL matched the host model on all 1,000
`(answer, commit_ns)` pairs ([replay record](../../verification/records/firmware-classify-rules/records/20261228-155735-98a756c.md)).
The [full matrix](../../verification/records/firmware-classify-rules/artifacts/20261228-155735-98a756c/rtl-rules-report.md) separates
explicit `unknown` from no answer. Both count as unknown below.

| Reading | Result |
|---|---|
| Wrong names, all traces (#869) | 380 / 1,000 = 38.00 % [35.04, 41.05] |
| Wrong family, all traces | 174 / 1,000 = 17.40 % [15.18, 19.87] |
| Known traffic, member named | 157 / 800 = 19.62 % [17.02, 22.52] |
| Known traffic, family named | 363 / 800 = 45.38 % [41.96, 48.84] |
| Unknown traffic named | 63 / 200 = 31.50 % [25.46, 38.23] (40 / 40 10BASE-T, 23 / 40 USB full-speed, 0 / 120 channel faults) |

| Member | Family | Member named | Family named | Answered unknown | What the firmware said |
|---|---|---|---|---|---|
| `uart` | uart-like | `11 / 50` | `11 / 50` | `38 / 50` | `uart` 11, `can` 1 |
| `midi` | uart-like | `0 / 50` | `25 / 50` | `25 / 50` | `uart` 25 |
| `dmx512` | uart-like | `0 / 50` | `37 / 50` | `13 / 50` | `uart` 37 |
| `modbus_rtu` | uart-like | `0 / 50` | `10 / 50` | `40 / 50` | `uart` 10 |
| `can_2a` | bit-stuffed | `6 / 50` | `6 / 50` | `44 / 50` | `can` 6 |
| `usb_ls` | bit-stuffed | `0 / 50` | `0 / 50` | `0 / 50` | **`i2c` 50** |
| `i2c` | clocked | `50 / 50` | `50 / 50` | `0 / 50` | `i2c` 50 |
| `spi` | clocked | `44 / 50` | `44 / 50` | `6 / 50` | `spi` 44 |
| `i2s` | clocked | `0 / 50` | `48 / 50` | `2 / 50` | `spi` 37, `i2c` 11 |
| `ps2` | clocked | `0 / 50` | `41 / 50` | `8 / 50` | `i2c` 41, `uart` 1 |
| `swd` | clocked | `0 / 50` | `19 / 50` | `17 / 50` | `i2c` 19, **`ws2812` 14** |
| `jtag` | clocked | `0 / 50` | `26 / 50` | `24 / 50` | `spi` 26 |
| `ws2812` | single-wire-pulses | `46 / 50` | `46 / 50` | `4 / 50` | `ws2812` 46 |
| `onewire` | single-wire-pulses | `0 / 50` | `0 / 50` | `40 / 50` | `uart` 10 |
| `nec_ir` | single-wire-pulses | `0 / 50` | `0 / 50` | `46 / 50` | `uart` 4 |
| `dali` | manchester | `0 / 50` | `0 / 50` | `19 / 50` | `uart` 31 |

The firmware can emit five of the sixteen member names. The 380
wrong names include 206 family-only matches and 174 wrong families.
All 40 differential 10BASE-T captures were called I2C.
The baseline exceeds the 1 % wrong-name limit and misses the recognition
floor. It names the clocked family on 228 / 300 traces, the bit-stuffed
family on 6 / 100 and the Manchester family on 0 / 50.

### What the wire cannot tell apart

* **MIDI and UART at 31,250 baud, 8N1** carry the same signal. The firmware
  says `uart` on `25 / 50` MIDI traces and on `11 / 50` UART traces, and
  the framing alone cannot distinguish them. The name for this signal is
  "UART 31,250" until the bytes support a MIDI interpretation.
* **Modbus RTU and UART at the same baud with one-bit gaps** draw the same
  line when frames are back to back. The 3.5-character silence and the CRC-16
  provide evidence for Modbus framing. The firmware returned `unknown`
  on 40 / 50 Modbus traces.

Other pairs have observable framing differences. DMX512 has a BREAK
(`uart` on 37 / 50). PS/2 device data changes while CLK is high, just as
I2C SDA can change while SCL is high. Look for PS/2's 11 falling-edge
samples with odd parity and a stop bit, or I2C START and STOP around
eight-bit groups with ACK (`i2c` on 41 / 50 PS/2 traces). I2S has a
continuous 50 % clock (`spi` on 37 / 50). SWD turns one data wire around
while JTAG uses separate TDI and TDO (`i2c` on 19 / 50 SWD traces,
`spi` on 26 / 50 JTAG traces).

### Time to acceptance

The elapsed time starts at the first wire edge and ends at the mailbox
commit. The first edge may fall between clock ticks. The table gives
equivalent cycles at the unconfirmed 50 MHz nominal clock (20 ns per
cycle, `firmware/roster.json`). Family timing includes member matches.

| Correct answer | Samples | Median cycles | p95 cycles | Median µs | p95 µs |
|---|---:|---:|---:|---:|---:|
| Exact member | 157 | 1,884.65 | 57,609.25 | 37.693 | 1,152.185 |
| Any correct family | 363 | 2,390.4 | 43,326.6 | 47.808 | 866.532 |
| Clocked | 228 | 1,842.525 | 31,451.85 | 36.8505 | 629.037 |
| UART-like | 83 | 24,336.8 | 99,313.3 | 486.736 | 1,986.266 |
| Bit-stuffed | 6 | 3,269.775 | 4,896.75 | 65.3955 | 97.935 |
| Single-wire pulses | 46 | 1,435.675 | 1,539.7 | 28.7135 | 30.794 |

The #866 supervisor bench measured **52,495 cycles (1.0499 ms)** from
mailbox verdict to target start ([load record](../../verification/records/firmware-supervisor/records/20261224-162701-496bb7b.md)).
That load would fall between the two commits. Traffic during the load
is missed. The second commit and total two-step time remain unmeasured.

## Decision (Proposed)

1. Use `roster-v4` and the fixed readings for #891. Keep the architecture
   choice open. Extend the answer vocabulary and evaluate a roster-capable
   one-step candidate before deciding whether to add the second classifier.
2. Name the signal for indistinguishable pairs. Report "UART 31,250" until
   the bytes support a MIDI interpretation.
3. Require every peer loaded by a classifier verdict to stay passive
   (`uio_oe[7:4] == 0`) until it validates framing. This covers `0x02`
   (UART), `0x04` (CAN), `0x05` (I2C) and `0x06` (SPI). The baseline
   routed all 50 USB low-speed traces to I2C. The planned post-load RTL
   test must replay that case through the supervisor and flash model,
   verify slot 5 loads, and check that the I2C peer stays passive on USB.
   Exercise the other loadable verdicts with invalid and valid framing too.
4. If a roster-capable candidate fails the agreed test and #891 proceeds
   with two steps, use separate training data and an independent test
   source. The RTL test must load each second classifier from flash after
   the first verdict, without testbench writes into program memory.

## Verification

* `python3 verification/test_classifier_roster.py` checks the vocabulary,
  trace format, pinned hash, encoders and scorer. The SWD and JTAG tests
  compare sampled target responses with their reference models. Regressions
  cover JTAG cuts during Shift-IR, 1-Wire reset recovery and scratchpad
  reads, USB directional clocks and turnaround at both speeds, and pin
  mismatches in both scoring modes. They also cover DALI Manchester timing
  and cuts, differential Ethernet through idle, and CAN terminal stuffing.
* `verification/request-firmware-classify-roster.json` replayed all 1,000
  traces across sixteen RTL runs with `classify_rules.hex`. Every answer and
  commit time matched `rules.classify`. The bus stayed passive and the
  comparator and bus-driving negative controls passed. The separate
  702/1000 run passed with one JTAG trace that produced no answer.
* The replay bench loads the trigger shim and classifier only. The
  roster-capable candidate, independent source and post-load tests
  remain future work under #891.
