# 0034: Two-Step Identification — the Full-Roster Set, the One-Step Result, and What the Wire Cannot Tell Apart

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
roster of #890 has sixteen protocols on `main`, and a 256-word program is
unlikely to tell them apart.

Issue #891 asks for the first step of a two-step design: a small classifier
that names the **family** of the signal from its shape, then a second,
family-specific classifier that names the **member** once the family is
known; and it asks first whether one classifier can do it all.

## What was fixed before any result existed

`verification/classifier/roster_protocol.json` and the generator and scorer
`verification/classifier/roster.py` were committed (commit `397bea4bd`) before
any classifier was run on the new set. The readings, as proposed on #891 or
amended there:

| Open point | Reading |
|---|---|
| When one classifier cannot do it all | any of: the wrong-name rate over all roster traces by #869's rule is above 1.00 %; any admitted member is named exactly on under 50 % of its traces; the image does not fit in 256 words or does not match its host model on the RTL |
| Minimum recognition | a classifier that always answers `unknown` fails too: every family named on at least 50 % of its member traces, and every member named at least once at member or family level |
| Name for an indistinguishable pair | a classifier that sees only pulse shapes names the **signal**. An answer that names a member of the trace's own family counts as *family named* (the signal was named, the member was not); under #869's rule the same answer is a wrong name, and both rates are reported |
| Time to acceptance | from the first edge to the final answer: the family for one step, the member for two. Two steps report step one's commit, the load, and step two's commit each |
| Step-two answer | may be `unknown`, including when step one named the wrong family |
| Unknown | #864's three channel faults and two protocols outside the admitted roster, 10BASE-T and USB full-speed; any protocol name given to them is wrong by both rules |

**The set.** `verification/classifier/roster_set.json`: seed `891001`, `1,000`
traces, SHA-256 `b587c6e7c4d51af3a7aa1494f739e1808bedc841dadea774276d83682f139499`.
Fifty traces per admitted member and forty per unknown kind. MIDI, DMX512 and
Modbus RTU are labels of their own here; plain UART at 31,250 baud is in the
set beside MIDI on purpose. #864's test-set hash, scorer and recorded results
are unchanged: nothing under `generate.py`, `score.py`, `traces.py` or
`channel.py` was edited.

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

## The one-step result

`classify_rules.asm` (`236 / 256` words) on the `roster` set. The numbers are
the host model's (`verification/classifier/rules.py`); the RTL replay of every
trace gave the same `(answer, commit_ns)` on every trace
([`firmware-classify-rules`](../../verification/records/firmware-classify-rules/records/20261227-170850-397bea4.md)),
so they are the firmware's numbers too.

| Reading | Result | Verdict |
|---|---|---|
| Wrong names, all `1,000` traces (#869's rule) | `321 / 1,000` = `32.10 %` `[29.28, 35.06]` | **fails** (limit `1.00 %`) |
| Wrong family, all `1,000` traces | `109 / 1,000` = `10.90 %` `[9.12, 12.98]` | — |
| Known traffic, member named | `157 / 800` = `19.62 %` | — |
| Known traffic, family named (member or family) | `363 / 800` = `45.38 %` `[41.96, 48.84]` | **fails** the 50 % floor |
| Unknown traffic named (wrong) | `39 / 200` = `19.50 %` (`16 / 40` 10BASE-T, `23 / 40` USB full-speed, `0 / 120` on the channel faults) | — |

| Member | Family | Member named | Family named | Answered unknown | What the firmware said |
|---|---|---|---|---|---|
| `uart` | uart-like | `11 / 50` | `11 / 50` | `38 / 50` | `uart` 11, `can` 1 |
| `midi` | uart-like | `0 / 50` | `25 / 50` | `25 / 50` | `uart` 25 |
| `dmx512` | uart-like | `0 / 50` | `37 / 50` | `13 / 50` | `uart` 37 |
| `modbus_rtu` | uart-like | `0 / 50` | `10 / 50` | `40 / 50` | `uart` 10 |
| `can_2a` | bit-stuffed | `6 / 50` | `6 / 50` | `44 / 50` | `can` 6 |
| `usb_ls` | bit-stuffed | `0 / 50` | `0 / 50` | `0 / 50` | **`i2c` 50** |
| `i2c` | clocked | `50 / 50` | `50 / 50` | `0 / 50` | `i2c` 50 |
| `spi` | clocked | `44 / 50` | `44 / 50` | `1 / 50` | `spi` 44 |
| `i2s` | clocked | `0 / 50` | `48 / 50` | `0 / 50` | `spi` 37, `i2c` 11 |
| `ps2` | clocked | `0 / 50` | `41 / 50` | `7 / 50` | `i2c` 41, `uart` 1 |
| `swd` | clocked | `0 / 50` | `23 / 50` | `0 / 50` | `i2c` 23, **`ws2812` 13** |
| `jtag` | clocked | `0 / 50` | `22 / 50` | `0 / 50` | `spi` 22 |
| `ws2812` | single-wire-pulses | `46 / 50` | `46 / 50` | `4 / 50` | `ws2812` 46 |
| `onewire` | single-wire-pulses | `0 / 50` | `0 / 50` | `50 / 50` | `unknown` 50 |
| `nec_ir` | single-wire-pulses | `0 / 50` | `0 / 50` | `46 / 50` | `uart` 4 |
| `dali` | manchester | `0 / 50` | `0 / 50` | `43 / 50` | `can` 1 |

### Verdict on "one classifier can do it all"

**It cannot.** By the readings fixed beforehand: the wrong-name rate is
`32.10 %`, and eleven of the sixteen members are named exactly on `0 / 50`
traces. Even at family level it fails the floor: `45.38 %` of known traffic,
with the `manchester` family (`dali`) never named and the `bit-stuffed`
family named on `6 / 100` while USB low-speed is called `i2c` on every trace.

Cutting members cannot repair this without giving up the epic: a list that
keeps only what the firmware already names is `{uart, can_2a, i2c, spi,
ws2812}`, which is #869's five and DR 0033's cut, not the roster. The second
step is admitted.

### What the wire cannot tell apart

Honest pairs, as the readings define them:

* **MIDI and UART at 31,250 baud, 8N1** carry the same signal. The firmware
  says `uart` on `25 / 50` MIDI traces and on `11 / 50` UART traces, and
  cannot do better: only the bytes differ. The name for this signal is
  "UART 31,250"; MIDI is assumed only when the bytes show it.
* **Modbus RTU and UART at the same baud with one-bit gaps** draw the same
  line when frames are back to back. The 3.5-character silence and the CRC-16
  are the only tells, and neither is a pulse shape. Here the firmware mostly
  answers `unknown` (`40 / 50`) because the silence outlasts its post-burst
  timeout.

Distinguishable in principle, but not by the pulse shapes this firmware
reads: DMX512 from UART by its BREAK (`uart` on `37 / 50`); I2C from PS/2 by
SDA moving while SCL is high (`i2c` on `41 / 50` PS/2); I2S from SPI by the
continuous 50 % clock (`spi` on `37 / 50` I2S); SWD from JTAG by the data
turnaround (`i2c` on `23 / 50` SWD, `spi` on `22 / 50` JTAG).

### Time to acceptance

From the first edge, at the unconfirmed 50 MHz nominal clock (20 ns per
cycle, `firmware/roster.json` `clock_assumption`; cycle counts are the
primary figures):

* **One step**, where the answer is right: all known traffic named at family
  level, median `33.6 µs`, 95th `1152.2 µs` (`n = 151`); the `clocked` family
  median `45.2 µs`, 95th `287.9 µs` (`n = 94`); the `uart-like` family
  median `1902.6 µs`, 95th `3638.6 µs` (`n = 11`); WS2812 median `28.7 µs`.
* **Two steps** add the load: `supervisor.asm` (#866) starts the target
  engine **52,495 core cycles (`1.0499 ms`)** after the mailbox verdict
  ([`firmware-supervisor`](../../verification/records/firmware-supervisor/records/20261224-162701-496bb7b.md)).
  So two steps cost at least step one's commit plus `1.05 ms` plus step two's
  own commit. Step two is not built; its time is not measured, and traffic
  during the load is missed.

## Decision (Proposed)

1. Record `one_step_cannot`: `classify_rules.asm` fails the one-step readings
   on the full roster (`32.10 %` wrong names, `45.38 %` family recall), and
   the **second step is admitted** for #891. No threshold is relaxed.
2. Keep `classify_rules.asm` as step one for now, with its family answers
   read through the roster's families: it names `i2c`, `spi` and `ws2812`
   well and the `clocked` family on `228 / 300`, but it must not be trusted
   with `usb_ls` (called `i2c` on every trace) or `swd` (called `ws2812` on
   `13 / 50`), and it names `39 / 200` unknown-traffic traces, 10BASE-T and
   USB full-speed among them. Any peer it loads on a `0x02`, `0x04` or `0x06`
   verdict stays passive until it sees valid framing, as DR 0033 §2 already
   requires.
3. Name the signal, not the member, for the two indistinguishable pairs, and
   say so in the status output: "UART 31,250", not "MIDI", unless the bytes
   are checked.
4. Build step two per family, with its own training data and an independent
   source, in a later part of #891; its RTL test loads it from the flash
   model after step one answers, with no testbench writes into program memory.

## What is verified, and what is not

* `python3 verification/test_classifier_roster.py`: the vocabulary against
  `firmware/roster.json`, the trace format, the pinned hash, every encoder
  against its reference model or its timing definition, and the scorer's hand
  cases.
* `verification/request-firmware-classify-roster.json`: every one of the
  `1,000` traces replayed on the RTL with `classify_rules.hex`; `1,000 / 1,000`
  exact `(answer, commit_ns)` agreement with `rules.classify`, `0` passive-bus
  violations, comparator and bus-driving negative controls.
* Not built: step two, its flash slot, its load, its time. Not done: an
  independent source for this set.
