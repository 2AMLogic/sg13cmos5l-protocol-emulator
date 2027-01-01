# 0034: Protocol Switching: Rejection on Contrary Evidence, Two Status Events, and the Readings Behind the Switch Measurement

Status: **Proposed 2026-12-27.** Not ratified; that takes the two `RATIFY-KEY`
reviews (`docs/ratification-gate.md`). It changes no RTL, no ISA file and no
target-spec value, relaxes no ratified text, and makes no target-spec row met.
Date: 2026-12-27
Issues: #886 (epic #862 phase 3); consumes #866 (`supervisor.asm`), #869 and
DR [`0033`](0033-classifier-contest-and-selection.md) (`classify_rules.asm`),
#885 (`uart_peer`, `can_peer`); feeds #874.

**Readings before results.** Sections 2 and 3 are committed before any
measurement of this record is run. Section 5 (results) is added afterwards
and may not change a reading; a reading that the measurement shows to be
wrong is amended by a dated note that says so, never by editing the reading.

## Context

The demo changes protocol at random times. Once the chip has named a bus and
loaded a peer, naming the protocol once is not enough: the chip has to
notice that its answer has become wrong, say so, drop the peer, and name the
bus again.

DR [`0033`](0033-classifier-contest-and-selection.md) selects
`firmware/asm/classify_rules.asm` (236 of 256 words) as the default
classifier and records that it answers once and executes `HALT`. The
supervisor of #866 (`firmware/asm/supervisor.asm`, 188 of the 255 words a
Slot-0 boot image may use) loads whatever slot the classifier's byte names.
Neither watches after the first answer.

Two facts of the hardware shape the design:

* **The frozen images carry frozen evidence.** `classify_rules.hex` and
  `supervisor.hex` are hashed inputs of the live records
  `classifier-contest`, `firmware-classify-rules`, `firmware-classify-learned`,
  `firmware-supervisor`, `firmware-end-to-end`, `post-layout-sdf-regression`
  and `signoff-baseline`. Editing either image re-mints all of them, two of
  them by hand on a routed netlist. So the switching chain is a **second
  pair of images**, `classify_watch.asm` and `supervisor_watch.asm`, in a
  second layout, `firmware/flash_layout_watch.json`; the frozen images and
  their records stay as they are. Making the watch pair the emulator's default
  layout is a follow-up that re-mints those records on purpose.
* **A stopped engine releases its `uio` pins.** On DR [`0030`](0030-emulator-pin-map-and-flash-layout.md)'s
  map every protocol output is a `uio` pin (`CAN_TXD` and UART `TXD` on `W1`),
  and DR [`0027`](0027-multi-engine-8x4-architecture.md) resets a stopped
  engine's `UIO_DIR`. Stopping the peer therefore releases `W1`, and the
  transceiver's TXD pull-up (DR 0030 section 4) or the bench kit's holds it
  at the idle, recessive level. The chip never drives `W1` low while no peer
  runs; it also does not drive it high (section 2.4).

## Decision (Proposed)

### 1. The classifier keeps watching (`classify_watch.asm`)

`classify_watch.asm` is `classify_rules.asm` with two instructions changed
and nothing else (`firmware/tools/gen_classify_watch.py`, `--check` in lint,
holds the rest of the image byte for byte):

| Where | `classify_rules.asm` | `classify_watch.asm` | Effect |
|---|---|---|---|
| `commit_ans` | `HALT` | `JMP start` | after posting a verdict the classifier starts a new burst |
| `stage1_done`, fewer than 8 edges at the silence timeout | `BZ commit_unknown` | `BZ start` | silence is not posted |

* Every verdict the frozen classifier reaches on a burst of at least eight
  edges is reached on the same edge and posted as the same byte
  (`uart = 0x02`, `can = 0x04`, `i2c = 0x05`, `spi = 0x06`, `ws2812 = 0x80`,
  `unknown = 0xC0`). The image still uses 236 words.
* **Silence posts nothing.** A line that stays idle, or shows fewer than
  eight edges before the 3.58 ms silence budget runs out, restarts the burst
  without a verdict. On an idle line at power-up the frozen classifier
  answered `0xC0` at 3.58 ms; the watch image keeps listening. Every other
  first answer is unchanged.
* **A stuck-low line still posts `0xC0`** (`s1_timeout`, the frozen rule).
  A dominant level held past the silence budget is not silence; it counts as
  contrary evidence like any other `unknown` on a full burst.

### 2. The supervisor judges and acts (`supervisor_watch.asm`)

`supervisor_watch.asm` is `supervisor.asm` with the loader untouched and a
verdict judge added in front of `handle_cmd`. Its state is the 7-bit
`LINE_CFG` register, which the loader never writes.

#### 2.1 Messages

No new byte. The classifier sends one byte per burst it judged; the
supervisor reads the same meanings as before (`classifier/answers.py`).

#### 2.2 Status on pins

Engine 0 writes a status byte to `uo_out[7:0]` (DR 0030: Engine 0's at
reset). It is a level that holds until the next event, so both events can be
seen on the pins and on a scope:

| `uo_out` | Event |
|---|---|
| `0x00` | nothing identified yet |
| `0x80` | **rejected**: the held protocol was dropped, its engine stopped and its pins released |
| `0x40 \| code` | **accepted, with this name**: `uart 0x42`, `can 0x44`, `i2c 0x45`, `spi 0x46`, `ws2812 0x47` |

The accepted byte is written when the verdict is read, before the load; the
load itself is the frozen loader's (52,495 cycles, record
`firmware-supervisor 20261224-191558-732e32e`). <!-- superseded-ok: loader timing in the original 2026-12-27 design -->

**Note 2026-12-27 (review of #886).** The first image wrote `0x80` before
stopping the engine, so the status said "rejected" while the old peer still
drove `W1`. `0x80` is now written after Engine 2 is stopped and its pins are
released; the loader differs from `supervisor.asm` in that one exit branch.

#### 2.3 The judge

Let `held` be the accepted name (none after reset and after a rejection) and
`contrary` a one-bit count. For each byte `v` read from the mailbox:

1. **Nothing held, or `i2c` or `ws2812` held**: a protocol name is accepted
   (status, then the frozen load); `0xC0` changes nothing. `i2c` (the chip
   is the master and clocks the listen wire itself) and `ws2812` (output
   only) are held and never rejected: the judge skips them, which the code
   states as "the name code's bit 0 is set" (`i2c 5`, `ws2812 7`).
2. **`uart`, `can` or `spi` held**, and `v` equals the held name: `contrary`
   is cleared. The protocol is still there.
3. **`uart`, `can` or `spi` held**, and `v` is **another protocol's name**: that is
   one burst of **contrary evidence**. The first only sets `contrary`. The
   second, with no verdict naming the held protocol in between, **rejects**:
   status `0x80`, Engine 2 stopped, its `PIN_UIO_MASK` / `PIN_UO_MASK`
   cleared, `held` = none. The verdict that triggered the rejection never
   loads anything; the next name does.
4. **`uart`, `can` or `spi` held**, and `v` is `0xC0`: no evidence either way. The
   contrary flag is neither set nor cleared.

So rejection needs the new protocol to be **named**, in two separate bursts,
and neither silence nor an unrecognised burst ever counts.

**Note 2026-12-27 (why rule 4 reads as it does).** The reading first written
here counted `0xC0` as contrary evidence. The host model of section 1 shows
why that cannot stand: on steady 19,200 baud UART the frozen burst
segmentation (a burst ends after 84.5 µs without an edge once eight are in)
cuts frames mid-frame, and about one burst in three or four is `0xC0`, with
runs of five in a row; two consecutive `0xC0` would reject a protocol that
had not changed every few milliseconds. The same bursts are `0xC0` in the
frozen classifier; they were never meant to be read one after another.
`0xC0` therefore carries no evidence. The price is stated in the results: a
switch to traffic the classifier cannot name is not detected, and the old
peer stays loaded (passive, by DR 0033's rule, until a valid frame comes).

**Note 2026-12-27 (amends rule 1, review of #886).** "Held and never
rejected" let one wrong `i2c` or `ws2812` name disable switching until reset.
The watch layout has no image for either (so no `i2c` master clocks the listen
wire here). A held `i2c` or `ws2812` is now treated as rule 1 treats nothing
held: the next protocol name is accepted and replaces it, with no `0x80`
(nothing was running), and `0xC0` changes nothing.

#### 2.4 The chip's own traffic is not evidence

With separate receive and transmit wires (UART) the peer's replies on `W1`
are another active wire to the classifier; on CAN the bus echoes the chip's
own acknowledge and reply frame onto `W2`. The supervisor therefore samples
`W1` (`uio[5]`, `CAN_TXD` / `TXD` of both conversation images, driven only by
the chip) in its mailbox poll and latches "low seen". **A verdict naming
`i2c` or `spi` read while that latch is set is dropped.** A burst with `W1`
in it has two wires, and the frozen classifier calls a two-wire burst `i2c`
or `spi` and nothing else, so only those two names can be the chip's own
doing; a single-wire name or `0xC0` cannot come from such a burst and is
evidence as usual. The latch is cleared with every read. A dominant bit
lasts 50 cycles at the UART peer's rate and 400 at the CAN peer's; the poll
is 8 to 11 cycles, so no bit is missed. The rule applies while `uart`, `can`
or `spi` is held; `i2c` and `ws2812` are never rejected.

**Note 2026-12-27.** The first version of this rule dropped every verdict
read while the latch was set. On the RTL that made a switch from UART to CAN
undetectable: `uart_peer`, still loaded, takes the CAN edges for start bits
and answers on `W1`, so the latch was set for every `can` verdict and none
was judged. The veto is therefore limited to the two names our own wire can
produce.

**Note 2026-12-27 (defect, review of #886).** The first image latched on the
wrong level: it set the latch when `W1` read high (idle) and not when it read
low, so it vetoed every `i2c` and `spi` verdict while idle. The branch is
corrected and `test_classifier_watch.py` drives both levels.

The supervisor does **not** hold `W1` high itself. DR 0030 section 4 keeps
the bus row undriven until a protocol engine owns it, and a released `W1`
is held recessive by the pull-up that section requires. The RTL bench checks
the pin's level, not its owner.

#### 2.5 One mailbox byte per engine, no queue

Engine 0 polls every 9 to 13 cycles, so no verdict is lost while the
supervisor is judging. During a load (about 1.05 ms) it is not polling, and
the last verdict written wins. That can only happen right after an
acceptance, when `contrary` is clear, so the surviving verdict sets it at
most to one; a rejection is never lost, because a rejection is followed by
no load. The cost is that one contrary burst in a load window is not
counted, which delays a rejection by one burst and never causes one.

**Amendment 2026-12-28 (watch layout and timing).** Only verdicts `0x02`
and `0x04` select a conversation image. I²C, SPI and WS2812 display their
name while Engine 2 stays stopped. The next name may immediately replace
them. The loader selects Engine 1 for bootstrap and Engine 2 for a peer.
The interval from the accepted peer status to resumed polling is 52,387
clocks. A slot-zero release after rejection takes the short stop path.

The frozen classifier gives inconclusive answers on a 1-Mbaud UART sync
stream. On `0xC0`, the supervisor checks for a falling edge on W2 and
samples four consecutive 8N1 frames at 50 clocks per bit, with one idle
cell between frames. The eight data bits can vary. Two samples inside each
data bit must agree, stop and idle must be high, and the other wires must be
high at the pin checks. Success supplies one UART identification. A mismatch
or timeout returns to the mailbox with no evidence. This qualification
applies to that frame spacing and rate. The frozen classifier continues
to supply its ordinary verdicts at other rates.

The model follows mailbox reads during judging, probing and loading on the
same clock. The latest post before a pop wins. A post on the pop edge
survives for the following poll. Each measurement ends at the waveform's
final observed edge. An unfinished probe, load or pending mailbox entry
cannot publish a later pin event into that trace.

### 3. Readings for the measurement (committed before it runs)

| Open point | Reading |
|---|---|
| "Supported protocols" | The two with a conversation image: `uart` and `can`, so two ordered pairs. `i2c` and `ws2812` are still named and loaded by their first verdict, but the chip does not switch away from them: nothing rejects them (section 2.3, rule 1). That is a limit of this record, stated, not a feature. `spi` is judged like `uart` and `can` (rule 3) but has no conversation image and is not measured. |
| "Corrupted frame" against "one impossible pulse width can be enough" | A single corrupted frame may contain an impossible pulse, and the frozen classifier answers `0xC0` to it. **Contrary evidence is a burst named as another protocol, from two separate bursts** (section 2.3; amended by the note there, before any measurement of section 5). An `0xC0` never counts. Rejection and identification are reported separately; with this classifier they are nearly the same act, and the two times are expected to be close. |
| Start of both times | The first edge of the new protocol on the wire: the switch time of the trace, as `score_switches` defines it and as #874 measures. |
| Same protocol at a new bit rate | **Not rejected.** A rate the classifier still names is consistent evidence. The peer images run at fixed rates, so nothing else follows. Measured as two extra pairs, `uart` to `uart` and `can` to `can` at a new rate, in which the rejection count must be zero. |
| Where 100 switches per pair are run | On the cycle-exact host model (`classifier/watch.py`), **120 switches per ordered pair**, seeds in `classifier/switch_set.json`. The firmware is compared with the model on the RTL for **one switch per pair** (four cold power-ups, `test_firmware_protocol_switch.py`). The two counts are reported separately. |
| "False rejections per hour" | The count and the simulated bus time behind it, over long steady traces (at least 30 minutes of simulated traffic per protocol, seeds committed). Zero seen is reported with its 95 % upper bound, about 3 divided by the hours. |
| `score_switches` (proposed in `classifier/README.md`) | **Confirmed** as written: the chain held the old name if its answer at the switch was that name; the time to rejection runs to the first later answer (here `unknown`, at the `0x80` event); the time to acceptance runs to the first later answer equal to the new name (the `0x40 \| code` event); a committed name unlike the segment it was committed in is a wrong name. |
| `false_rejections` (proposed) | **Confirmed**, with the amendment above: the hours come from long steady traces, not from the frozen test set, whose traces are milliseconds long. |
| DR 0033's 1 % gate | **Not claimed for this record.** DR 0033 records that neither classifier met the gate on five protocols and limits the claim to `i2c`, `spi` and `ws2812`. Wrong names and false rejections are reported here as measured. |

**Amended 2027-01-01 (reviews of #1094 and #1139).** Two readings above are
superseded:

- "Supported protocols": under the section 2.5 amendment the watch supervisor
  holds only UART and CAN. I²C, SPI and WS2812 display their name, load no
  image and are not held.
- "One switch per pair" on the RTL: `test_firmware_protocol_switch.py` runs the
  two handoffs, CAN to UART and UART to CAN, in one cold boot (section 5.6).
  The two rate-change pairs are measured on the host model only.

Clock basis for every time: the `klt functional-verification` Icarus RTL
run at the 20 ns nominal period, and the cycle-exact host model at the same
period. 50 MHz is target-spec row 4, unconfirmed on silicon (DR 0033).

### 4. What the RTL bench shows (`verification/test_firmware_protocol_switch.py`)

Cold power-up with only a flash (`firmware/flash_layout_watch.json`: Slot 0
`supervisor_watch`, Slot 1 `classify_watch`, Slot 2 `uart_peer`, Slot 4
`can_peer`) and pull-ups on the bus row.

1. CAN traffic from an error-passive node: accepted `0x44`, Slot 4 loaded,
   the node acknowledged and answered, and no rejection while the chip's own
   acknowledge and reply frames are on the bus (section 2.4).
2. 4.5 ms of silence: no rejection, Engine 2 keeps running.
3. One 125 kbit/s CAN frame with one bit inverted leaves CAN held.
4. UART traffic: rejected `0x80`, Engine 2 stopped, `uio_oe[7:4] == 0`,
   `W1` never dominant from the rejection to the new peer's first fetch;
   then accepted `0x42` and Slot 2 loaded.
5. CAN again with `uart_peer` still loaded. Capture eight complete classifier
   writes and compare them to the judge's decisions on the observed wires
   (section 5.4).

The firmware's status events are compared with the host model's on the same
wire, within one core clock. A negative control shows the comparison fails
on altered events.

The order is CAN first so that the bench exercises a successful handoff
before measuring the reverse direction with `uart_peer` installed.

**Update 2027-01-01 (section 7).** Step 4 exercises the loaded UART peer
with requests spaced 50 µs apart, some in groups of ten with a pause between
groups. It disturbs a request and its immediate retry in two runs, then a
single request after recovery. Step 5 resumes CAN with
`uart_peer_watch` still installed and checks rejection with the bus row
released, CAN acceptance and the CAN-peer load.

## 5. Results

**Note 2026-12-28.** Sections 5.1 to 5.4 report the images before section 7.
Sections 5.5 and 5.6 supersede 5.2 to 5.4; the switch table of 5.1 is
unchanged.

### 5.1 Switches (2026-12-28)

The corrected host model runs through each trace's observed duration. It
also follows the silence branch at the instruction edge and allows an
unsupported name to be replaced immediately. The load-time and end-of-trace
changes both affect the number of names committed.

| Switch | Traces | Rejections timed | Median µs | Acceptances timed | Median µs |
|---|---:|---:|---:|---:|---:|
| UART to CAN | 120 | 10 | 810.6 | 42 | 262.5 |
| CAN to UART | 120 | 8 | 9898.1 | 29 | 5026.8 |
| UART rate change | 120 | 0 | — | 22 | 2606.8 |
| CAN rate change | 120 | 0 | — | 36 | 180.7 |

There were 45 wrong names among 357 committed names. Rejection is timed
only when the old name was held at the switch. Acceptance can be timed on
a different subset, including traces where nothing was held at the switch.
The 240 rate-change traces produced zero drops of a correctly held name
and one correction of a wrong name. The [generated table](../../verification/classifier/switch_results.md)
also reports the 95th percentiles.

### 5.2 Historical steady traffic (2026-12-27)

At `e8dd8e303`, the earlier supervisor and scorer reported zero false
rejections in 0.2000 simulated hours. The scorer counted at most one per
trace. Each rate contributed two 60 s traces with zero drops, or six
minutes per protocol across UART at 9,600, 19,200 and 38,400 baud and CAN
at 125, 500 and 1,000 kbit/s. The six original rows are in `steady_per_rate`
in the [historical measurement record](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/e8dd8e30328ad1efee6255555d4bbd9d769613f9/verification/classifier/switch_results.json).
Section 5.5 reports the current measurement separately.

### 5.3 RTL

The cold-boot bench runs the CAN node, switches to 1-Mbaud UART, and checks
a request (`0xA6`) and reply (`0xFC`) through the installed UART peer.
A separate cold boot presents I²C and SPI bursts and checks the status,
flash transactions, Engine 2 run bit and pin mask for each identification.

All four Icarus tests passed at the 20 ns clock. CAN appeared at 3.395060 ms,
rejection at 15.578180 ms and UART at 15.753860 ms on the pins. The ordered
flash reads were slots 0, 1, 4 and 2. The event comparison admits one clock.
[Cold-boot RTL record](../../verification/records/firmware-end-to-end/records/20261228-044907-1d1f26d.md) <!-- superseded-ok: pre-watch peer demonstration, superseded by section 5.6 -->

### 5.4 Findings before the watch UART peer

The CAN-to-UART handoff is covered at the installed peer rate. On the
reverse switch the UART peer responds to CAN edges on W1. Of eight complete
RTL classifier bursts, four posted I²C (`0x05`) with transitions on both W1
and W2, and four posted unknown (`0xC0`). The supervisor model on those pins
vetoed all four two-wire names as its own traffic. UART remained on the
status pins. Section 5.6 repeats the test with the watch UART peer.
The short switch corpus also ends before many identifications and
rejections. Its measured wrong-name rate exceeds the DR 0033 1% gate.

### 5.5 Final images: switches and steady traffic (2027-01-01)

The classifier, supervisor and host model are those of `612753fde`. The host model has no conversation peer. Section 5.6
measures the peer on the RTL.
Word counts: `classify_watch` 236 of 256, `supervisor_watch` 254 of 255,
`uart_peer_watch` 154.

**Host model**, 120 seeded switches per ordered pair. "Held" counts the
switches at which the old name was on the pins, the only ones a rejection
can be timed on. Every miss is a trace that ended, or never produced the
event, within its recorded length.

| Switch | Rejections seen / held (missed) | Median, 95th µs | Acceptances seen / switches (missed) | Median, 95th µs |
|---|---|---|---|---|
| UART to CAN | 10 / 38 (28) | 810.6, 1434.5 | 42 / 120 (78) | 262.5, 2733.1 |
| CAN to UART | 8 / 55 (47) | 9898.1, 26260.8 | 29 / 120 (91) | 5026.8, 51001.2 |

Wrong names: 45 of 357 committed names over 480 traces (including the 240
rate-change traces, with no drop of a correctly held name). The misses are
large. The seeded traces are milliseconds long, so these counts do not say
how often a switch is detected on traffic that keeps running.

**Steady traffic**, seed 886002, clean channel, 10 traces of 60 s per rate.
All six rates were remeasured with `switch_measure.py --write`, with the
traffic on W2 and the other wires high. An earlier run on 2027-01-01 had it
on W0, where the supervisor's UART framing check (section 2.5, amendment)
can never match, so that run did not exercise the check. On W2 it does match
now and then: `test_steady_traffic_reaches_the_framing_check` replays one
second of 1 Mbit/s CAN in which the supervisor counts contrary evidence and
keeps CAN. The committed results hold drops and hours only, so this record
claims no rate for such misreadings. An earlier text gave counts per rate;
they are withdrawn because no committed script produced them. The CAN
generator includes the final stuff bit when required, following the
2026-12-29 correction. The switch corpus keeps its recorded encoding.
The scorer counts every drop of a correctly held name.

| Protocol | Rates (baud) | Simulated hours | Drops | Drops/h | 95% upper bound/h |
|---|---|---:|---:|---:|---:|
| UART | 9,600 / 19,200 / 38,400 | 0.50 | 0 | 0 | 6.0 |
| CAN | 125,000 / 500,000 / 1,000,000 | 0.50 | 0 | 0 | 6.0 |
| Combined | All six | 1.00 | 0 | 0 | 3.0 |

Both protocols reach the thirty minutes specified in section 3. The
[per-rate results](../../verification/classifier/switch_results.json)
include the full simulated durations. This clean-channel model does not
explain the CAN drop observed on the boards in #1055.

### 5.6 Both directions on the RTL (2027-01-01)

One observation per direction, from the first edge of the new protocol on
W2, `klt functional-verification` with Icarus 13.0 at the 20 ns clock
(S.6, commit `cbfd683d5`):

| Switch | Rejection µs | Acceptance µs |
|---|---:|---:|
| CAN to UART | 197.9 | 373.6 |
| UART to CAN | 3096.1 | 3665.1 |

With CAN disconnected, the bench sent 573 requests: 340 of `0x00` in groups
of ten, 180 of `0xFC`, and 53 more. It disturbed eight replies on W2. Three
were skipped (W2 low before the start bit) and two aborted (W2 low during it,
read as `0xFF`). In the other three, two 0.5 µs lows covered exactly the samples of
the peer's own probe pulses, so the peer took them for an echo and the reply
read as `0xFE`. One of these stood alone and cost nothing more. The other two
were consecutive, and the peer also left the next request unanswered (section 7).
The remaining 564 clean requests got the correct XOR byte, and the status pins
held UART until CAN traffic resumed. With the previous peer, silent for 128
low episodes after one echo, the same bench fails: nothing is answered
after the first echo, and UART is rejected.
The handoff to CAN is slower than with that peer (1436.3 and 2005.2 µs),
because the silence now has to build up.
Across both handoffs the pins showed `0x44, 0x80, 0x42, 0x80, 0x44`.
Each transition was within one clock of the model on the captured wires.
[Cold-boot record](../../verification/records/firmware-end-to-end/records/20270101-164313-cbfd683.md)

The CAN node sends three frames per step. A probe with twelve queued frames
from cold boot, with no switch, ended in repeated node bit errors after
`can_peer` had answered some of them. The cause (peer or node model) is not
determined and nothing here claims back-to-back CAN traffic.

## 6. Where the pair lives, and the pin-role checker

`firmware/asm/watch/classify_watch.asm` and `firmware/asm/watch/supervisor_watch.asm`
are built into `firmware/watch/` like every image (outside `firmware/build/`, whose image count is signed-off evidence) (`gen_classify_watch.py --check`
and `test_classifier_watch.py` hold the sources to their hex and cycle
reports), but they are **not in the inventory** of DR
[`0030`](0030-emulator-pin-map-and-flash-layout.md). That inventory's
`supervisor` profile, enforced by `scripts/check_protocol_pin_roles.py`, allows
`UIO_OUT` writes and `UIO_IN` reads masked to the flash's MISO only; it has
no role for a status byte on `uo_out` (which DR 0030 section 2 gives the
supervisor) or for a sample of `W1`, and the checker and DR 0010's table are
hashed by evidence records. A `supervisor_watch` profile is the follow-up,
with those records re-minted on purpose. Until then the pair's bench holds it
to DR 0030 section 4: Engine 0 writes no pin mask the frozen loader does not,
the classifier writes neither `UIO_DIR` nor `UIO_OD`, the bus row stays
undriven until an acceptance and after a rejection, and Engine 0's one new
output is the status byte on `uo_out[7:0]`.

The judge stores an installed peer's code and the contrary flag (bit 5) in
`LINE_CFG`. R3 holds the W1-low latch between mailbox reads.
`supervisor_watch.asm` uses 254 of the 255 boot-image words.

## 7. The watch UART peer (`uart_peer_watch.asm`, added 2026-12-28)

**Cause of the undetected switch (section 5.4).** One dominant bit of
125 kbit/s CAN holds the wire low for 8 µs. At 1 Mbaud `uart_peer` reads
that as a start bit, seven zeros, a one and a good stop bit: byte `0x80`.
It replied on W1, the burst then had two wires, and the classifier could
name it only I²C, SPI or unknown.

**Decision (Proposed).** The watch layout's Slot 2 uses the turn-taking rule
of the UART conversation and the transceiver wiring in section 2.4. The UART
sender has one byte outstanding and holds W2 high while waiting for its reply.
The CAN transceiver feeds the shared bus back onto W2, including every
dominant bit the chip drives on W1.

After a good stop bit, `uart_peer_watch.asm` starts the XOR reply on the
same clock as `uart_peer.asm`. It asks the wire two questions:

1. **Is the line free?** It samples W2 four clocks before its start bit. If
   W2 is low, someone else is driving, and it skips the reply.
2. **Is this our own echo?** It samples W2 again 25 clocks into the start
   bit. If W2 is high, it completes the reply. If W2 is low, it drives W1
   high, low once more and high again, and samples W2 25 clocks
   after each edge. Only if W2 follows every edge is it a transceiver.

If W2 does not follow, the low was noise: after 5 µs of idle the peer receives
again, so the sender's retry is answered. If W2 does follow, it was either a
transceiver or noise that happened to match, and one exchange cannot tell
them apart. So the silence builds up. The peer holds W1 high and listens for
0 low episodes after the first echo, then 1, 3, 7, 15, 31, 63 and
127 after each further one. A start bit that reads back high proves that no transceiver is
connected, and resets the count. On CAN every probe is echoed, so the peer
soon leaves the classifier clean traffic. On UART one matching disturbance
costs one reply. No decision depends on the width of a received pulse.

The two probe pulses are 0.58 and 0.54 µs long. Counting from the start bit,
W1 changes at clocks 0, 29, 58 and 85, so its last edge is at 1.70 µs. The
last sample, which confirms the echo, is at clock 110 (2.20 µs). Both fit in
one recessive bit at 125 kbit/s, and neither pulse is as long as a UART start
bit. The peer drives W1 throughout (`UIO_DIR` bit 5 set, `UIO_OD` clear): high
is recessive at the transceiver's input, and the pin itself is released only
when the supervisor stops the engine. The 25-clock spacing (0.5 µs) allows for a
transceiver loop delay of up to 0.255 µs.

While quiet, the peer returns to receiving after 256 consecutive high
samples spaced 1 µs apart, or after the low episodes above, never more than
127. The bench's CAN node leaves shorter gaps between attempts, giving the
classifier clean CAN traffic on W2. The bound lets UART that returns to the
same wires without a long idle be answered again. The level is kept in the
engine's `PM_ADDR` and the episodes left in `LINE_CFG`, neither of which the
peer uses otherwise. The supervisor still requires two contrary verdicts to
reject.

The ISA tests compare the transmit edges for all 256 byte values to the
original peer and run the shipped sender through a full cycle of values,
including lost replies and disturbed retries. They move the noise across all
the samples. With UART already accepted, they run grouped retries of `0x00`,
`0x80` and `0xFC` while the watch chain judges the peer's own pins, and UART
stays selected throughout. Ten matching disturbances in a row cost at most
15 of 80 exchanges. An image that is silent for 127 low episodes after the
first echo loses UART in the same check, and one without the episode bound
never answers again. On 20 seeded three-frame CAN traces with transceiver
feedback, W1 carries only probe pulses, at most seven probes a trace.

**Limits.** The check depends on transceiver feedback reaching W2 within
the 25-clock sampling interval. Noise that is high, low, high, low and high
at the five samples is taken for an echo. Each disturbed reply costs the sender
one retry. Matching ones in a row cost more, in the tests up to 3 exchanges for
two and 15 for ten, and noise on every reply still stops the conversation.
On the host model a long unbroken run of such noise can also end it: with no
replies on W1, some request bytes look like CAN, and the chip drops UART and
may then name CAN. The review of #1075 found this.
A CAN bus sees up to eight two-pulse probes while the silence builds up, more
than with the previous peer, and the handoff takes longer. A bus that stays
busy draws another probe after every 127 low episodes, and one returning
after a long idle may see one too. W1 is driven high from the peer's first
instructions, before it has checked the line, as in `uart_peer.asm`. The reverse
handoff measurement covers the 125 kbit/s transceiver configuration of
section 5.6.

**Revision history (2026-12-28).** The first watch peer suppressed every
lone-pulse byte and stalled the shipped sender at `0x80`. Its successor
used a payload flag and a retry window. A valid `0x80` then suppressed
all 48 following `0xFC` requests at 50 µs spacing, and the chip accepted
CAN while the CAN node was disconnected. The third based the reply decision
on W2 during the sender's agreed idle period, but went silent after one low
sample: a single corrupted stop bit then locked out a sender retrying at its
normal cadence, and the chip accepted CAN. The 2026-12-29 revision added
the second strike and bounded silence. With two consecutive disturbances
and repeated `0xFC` requests, that wait still let the supervisor reject
UART while CAN was disconnected. The first 2027-01-01 revision added a
short-pulse check. A `0x00` request holds W2 low for 9 µs, longer than a CAN
bit, so grouped `0x00` retries still lost UART the same way. The second
2027-01-01 revision stopped inferring the bus from pulse widths and tested for
the echo itself. It went silent for 128 low episodes after one echo, so two
0.5 µs lows placed on one reply's samples made the chip reject UART and accept
CAN (found in the review of #1075). The third 2027-01-01 revision builds the
silence up instead.

## Not decided here

* Making the watch pair the emulator's default layout (`firmware/flash_layout.json`),
  which re-mints the post-layout and sign-off records, and the
  `supervisor_watch` inventory profile of section 6.
* Switching away from `i2c`, `spi` or `ws2812`, and the protocols in which
  the chip must speak first (the 2026-12-24 review note on #886).
* A serial name for the demo board's USB bridge on `uo_out[0]`; the status
  is a level on `uo_out[7:0]`.
