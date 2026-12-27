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
`firmware-supervisor 20261224-191558-732e32e`).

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
3. One corrupted frame, a 200 µs dominant pulse: no rejection.
4. UART traffic: rejected `0x80`, Engine 2 stopped, `uio_oe[7:4] == 0`,
   `W1` never dominant from the rejection to the new peer's first fetch;
   then accepted `0x42` and Slot 2 loaded.
5. CAN again with `uart_peer` still loaded: **not detected** (section 5.4,
   finding 2), pinned with its evidence.

The firmware's status events are compared with the host model's on the same
wire, within one mailbox poll. A negative control shows the comparison fails
on altered events.

The order is CAN first because of finding 2: with the committed `uart_peer`
a switch from UART to CAN produces no single-wire verdict to judge.

## 5. Results (2026-12-27)

Everything in this section was measured after sections 2 and 3 were committed
(`9745234fc`), by `verification/classifier/switch_measure.py` on the host
model of section 1 and 2 (`watch.py`, at the 20 ns clock) and by
`verification/test_firmware_protocol_switch.py` on the RTL. Nothing above was
edited to fit them; where a reading was not met, a dated note under it says so.

**Note 2026-12-27 (after review).** Sections 5.1 to 5.3 are regenerated with
the corrected images (notes under 2.2 to 2.4) and with a corrected scorer:
every drop of a correctly held name after the switch is counted, a rejection
of an earlier wrong name is counted separately as a correction, and steady
traffic counts every drop, not at most one per trace. The first version
attributed `switch-uart-to-uart-00003` to a `can` to `can` rate change; it was
a correction of a wrong `can` name on a `uart` to `uart` trace.

Regenerated switch-set numbers (supersede the 5.1 table and its discussion
where they differ; 5.2 was **not** regenerated):

| switch | traces | time to rejection: defined | median µs | 95th µs | time to acceptance: defined | median µs | 95th µs |
|---|---|---|---|---|---|---|---|
| can to can | 120 | 0 | n/a | n/a | 30 | 213.9 | 2135.9 |
| can to uart | 120 | 8 | 9897.4 | 26260.0 | 29 | 5026.4 | 51001.0 |
| uart to can | 120 | 10 | 809.8 | 1433.8 | 39 | 325.4 | 4045.0 |
| uart to uart | 120 | 0 | n/a | n/a | 22 | 2606.3 | 63462.9 |

Wrong names on the switched traces: 45 of 348 committed names, over 480 traces.
Same protocol at a new rate (240 traces): 0 drops of a correctly held name after the switch, 1 rejections correcting an earlier wrong name.


### 5.1 Switches (host model, 120 per pair, seeds in `classifier/switch_set.json`)

| switch | traces | time to rejection: defined | median µs | 95th µs | time to acceptance: defined | median µs | 95th µs |
|---|---|---|---|---|---|---|---|
| `uart` to `can` | 120 | 10 | 809.8 | 1,433.8 | 36 | 270.2 | 4,045.0 |
| `can` to `uart` | 120 | 8 | 9,897.4 | 26,260.0 | 29 | 5,026.4 | 51,001.0 |
| `uart` to `uart`, new rate | 120 | 0 | n/a | n/a | 22 | 2,606.3 | 63,462.9 |
| `can` to `can`, new rate | 120 | **1** | n/a | n/a | 26 | 162.6 | 2,135.9 |

Wrong names on the switched traces: **45 of 341** committed names over 480
traces. The table is `classifier/switch_results.md`.

* **Rejection and acceptance are each defined on a minority of the traces.**
  The halves are test-like traces of a few milliseconds, and the chain needs
  two bursts naming the new protocol to reject and one more to accept. On
  the switch set the frozen classifier names the new protocol on well under
  half of its bursts, so most traces end first. Where defined, a `uart` to
  `can` switch is rejected in 0.81 ms (median) and accepted 0.27 ms after the
  switch (before a rejection, when nothing was held); a `can` to `uart`
  switch takes 9.9 ms and 5.0 ms.
* **Wrong names are 13 % of the committed names.** Every acceptance commits a
  name, and the frozen classifier's `uart`/`can` confusions (DR 0033: 9 of
  200 continuous-baud UART traces named `can`) are now committed on every
  burst that makes one. DR 0033's 1 % gate is not met here and not claimed.
* **Reading not met: a new bit rate.** Section 3 reads that a switch to the
  same protocol at a new rate must not be rejected. One of the 240
  same-protocol traces was: a `can` segment at a new rate was named `uart`
  twice in a row. The reading stands as the requirement; the chain meets it
  on 239 of 240.

### 5.2 Steady traffic (host model, `switch_results.md`)

| traffic | traces | false rejections | simulated hours |
|---|---|---|---|
| UART 9,600 / 19,200 / 38,400 baud | 2 each | 0 | 0.0333 each |
| CAN 125 / 500 / 1,000 kbit/s | 2 each | 0 | 0.0333 each |

**0 false rejections in 0.2000 h** of simulated clean traffic: the 95 %
upper bound is about **15 per hour**.

**Note 2026-12-27 (amends the reading).** Section 3 asks for at least 30
simulated minutes per protocol. The set has 6: the cycle-exact model runs at
about one seventy-fifth of real time on the slow UART rates (fifteen minutes
for twelve simulated minutes), so 30 minutes per protocol is a local run
(`STEADY_SECONDS` in `switch_measure.py`), not a per-PR check. The upper
bound above is what six minutes per protocol buy.

### 5.3 RTL (`klt functional-verification`, Icarus Verilog 13.0, 20 ns clock)

Record [`firmware-end-to-end/20261227-192319-560d128`](../../verification/records/firmware-end-to-end/records/20261227-192319-560d128.md),
`verification/request-firmware-protocol-switch.json`: **PASS, 3/3**. CAN
accepted `0x44` at 3.400260 ms; silence and one damaged CAN frame did not
reject it; UART rejected `0x80` at 17.100760 ms with the bus row already
released, and accepted `0x42` at 17.676260 ms. The switch back to CAN did not
complete in 12 ms (finding 2): **#886's two-direction requirement is not met.**

The firmware's status events match the host model's on the same wire (order,
bytes, and times within 2 µs). The negative control removes, moves and
mislabels a rejection in the firmware's events and the comparison fails on
each.

### 5.4 Findings

1. **`0xC0` carries no evidence** (note of 2026-12-27 under section 2.3): on
   steady 19,200 baud UART about one burst in three or four is `0xC0`, with
   runs of five; counting them as contrary rejected a protocol that had not
   changed every few milliseconds.
2. **A switch from UART to CAN is not detected with the committed
   `uart_peer`.** Still loaded, it takes the CAN edges for start bits and
   answers on `W1`, which feeds the CAN transceiver; every classifier burst
   then has two wires, so the verdicts are `i2c` (vetoed as the chip's own
   traffic) or `0xC0`, and no single-wire verdict reaches the judge. On the
   RTL, in 12 ms of CAN traffic the chip transmitted 126 more W1-low intervals and the classifier posted only `0x05` (vetoed as its own two-wire traffic) and `0xC0`; the status stayed `0x42`. The veto of section 2.4 is
   necessary (without it those `i2c` verdicts reject the held protocol at
   once) but not sufficient. The fix is a UART peer that stays silent on
   traffic that is not UART (#885), or a classifier that watches `W2` only
   while a peer runs; neither is done here. A switch in the other direction
   works because `can_peer` is silent on UART traffic (DR 0033's rule).
3. **A switch to traffic the classifier cannot name is not detected.** The
   old peer stays loaded; by DR 0033's rule it is passive until a valid
   frame comes.
4. **The classifier's verdicts on continuous traffic are noisy**, and this
   record does not change the classifier. A classifier built to judge every
   burst would shorten both times and cut the wrong names.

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

The judge's state byte, in `LINE_CFG[6:0]`: bits 3:0 the held name code, bit 5
the contrary flag, bit 6 the own-traffic latch. `supervisor_watch.asm` is 255
words, the Slot-0 ceiling.

## Not decided here

* Making the watch pair the emulator's default layout (`firmware/flash_layout.json`),
  which re-mints the post-layout and sign-off records, and the
  `supervisor_watch` inventory profile of section 6.
* Switching away from `i2c`, `spi` or `ws2812`, and the protocols in which
  the chip must speak first (the 2026-12-24 review note on #886).
* A serial name for the demo board's USB bridge on `uo_out[0]`; the status
  is a level on `uo_out[7:0]`.
