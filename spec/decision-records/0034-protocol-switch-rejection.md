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

#### 2.3 The judge

Let `held` be the accepted name (none after reset and after a rejection) and
`contrary` a one-bit count. For each byte `v` read from the mailbox:

1. **Nothing held, or a name without a conversation image held** (`i2c`,
   `spi`, `ws2812`): a protocol name is accepted (status, then the frozen
   load); `0xC0` changes nothing.
2. **`uart` or `can` held**, and `v` equals the held name: `contrary` is
   cleared. The protocol is still there.
3. **`uart` or `can` held**, and `v` differs (another name or `0xC0`): that is
   one burst of **contrary evidence**. The first only sets `contrary`. The
   second, in a later burst, **rejects**: status `0x80`, Engine 2 stopped,
   its `PIN_UIO_MASK` / `PIN_UO_MASK` cleared, `held` = none. The verdict that
   triggered the rejection never loads anything; the next name does.

So rejection needs contrary evidence from two separate bursts, and silence
never counts. The cost of the rule is one extra burst: a corrupted frame
followed by a good one leaves the held protocol alone, and two corrupted
bursts in a row drop it and name it again one burst later.

#### 2.4 The chip's own traffic is not evidence

With separate receive and transmit wires (UART) the peer's replies on `W1`
are another active wire to the classifier; on CAN the bus echoes the chip's
own acknowledge and reply frame onto `W2`. The supervisor therefore samples
`W1` (`uio[5]`, `CAN_TXD` / `TXD` of both conversation images, driven only by
the chip) in its mailbox poll and latches "low seen". **A verdict read while
that latch is set is dropped**: it is not consistent evidence and not
contrary evidence. The latch is cleared with every read. A dominant bit
lasts 50 cycles at the UART peer's rate and 400 at the CAN peer's; the poll
is 9 to 13 cycles, so no bit is missed. The rule applies to `uart` and `can`
only; the other three names never drive `W1` low and are never rejected.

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
| "Supported protocols" | The two with a conversation image: `uart` and `can`, so two ordered pairs. `i2c`, `spi` and `ws2812` are still named and loaded by their first verdict, but the chip does not switch away from them: nothing rejects them (section 2.3, rule 1). That is a limit of this record, stated, not a feature. |
| "Corrupted frame" against "one impossible pulse width can be enough" | A single corrupted frame may contain an impossible pulse. Contrary evidence must come from **two separate bursts** (section 2.3). Rejection is still faster than identification, and the two times are reported separately. |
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

1. A switch in each direction between UART and CAN: rejection (`0x80`), the
   old engine stopped, `uio_oe[7:4] == 0`, then identification of the new
   protocol and its load.
2. `W1` never at the dominant level from the rejection to the new peer's
   first fetch.
3. No rejection for silence, for one corrupted frame, or for the chip's own
   CAN traffic; and a rejection for two corrupted bursts, which is the
   negative control that the check can fail.

The firmware's status events are compared with the host model's on the same
wire, within one mailbox poll.

## Results

(Filled in by the measurement; see section 5 once it is appended.)

## Not decided here

* Making the watch pair the emulator's default layout (`firmware/flash_layout.json`),
  which re-mints the post-layout and sign-off records.
* Switching away from `i2c`, `spi` or `ws2812`, and the protocols in which
  the chip must speak first (the 2026-12-24 review note on #886).
* A serial name for the demo board's USB bridge on `uo_out[0]`; the status
  is a level on `uo_out[7:0]`.
