# 0010: Protocol Pin Roles — `ui_in`, `uo_out` and `uio` Assignments per Firmware Profile

Status: **Ratified 2026-12-12** — by the two `RATIFY-KEY` reviews (one EE key,
one market key, neither held by the carrying pull request's author or the
design's author) on the Release `S.3` carrying pull request (issue #299;
[`0028-second-two-key-ratification-act.md`](0028-second-two-key-ratification-act.md)).
Ratified as written. It edits no spec row and makes no target-spec row met by
fiat.
Date: 2026-10-09
Issue: #94

> **Status text as written 2026-10-09, preserved verbatim (superseded by the
> line above, not deleted — DR 0028 records why):**
>
> Status: **Proposed 2026-10-09.** It goes to ratification through the
> program's two-key (`RATIFY-KEY`) mechanism on the PR that carries it
> (`spec/README.md`, "How ratification works here"; DR
> [`0004`](0004-target-spec-ratification.md) and
> [`0006`](0006-two-key-ratification-never-ran.md)). It binds only when that
> PR's history shows **two** `RATIFY-KEY` reviews, one EE key and one market
> key, neither held by this record's author, and the merge commit is the
> ratification act. That mechanism has never run in this repository, so for
> now this record is a proposal, the same way DRs 0001–0005, 0007 and 0008 are.
> It does **not** make target-spec row 5 or row 12 met, edits no spec row, and
> nothing in it may be cited as though it did.

**Numbering note.** Issue #94 asked for "the next free number across main and
open PR reservations". At filing time main carries DRs 0001–0008 and open
PR #84 reserves 0009 (`0009-two-key-ratification-act.md`); this record is
therefore **0010**. PR #96 (UART receive profiles) adds firmware files but no
decision record.

## Context

`spec/target-spec.md` row 5 (I/O pin budget) is only structurally met, and
`spec/gap-to-submission.md` row 5 says "assigning protocol roles to specific
pins is a later decision record". This is that record. It matters now because

- [DR 0008](0008-open-drain-uio-oe-wiring.md) fixes the *mechanism* for
  open-drain `uio` pins (per-pin `uio_oe` behind a synthesis-time mask) and
  explicitly defers the mask's *value* to this record;
- the committed firmware and benches already assume a pin plan ad hoc
  (`uo_out[0]` UART TX, `uo_out[0..2]` SPI CS/SCLK/MOSI, `uio[0]` SPI MISO
  and I2C SCL, `uio[7]` I2C SDA), with nothing keeping the plan and the
  record of it in step; and
- `info.yaml` and the template `docs/info.md` pin table cannot be finalised
  for submission (row 9, due 2027-01-18) until the roles are decided.

`info.yaml` today describes the ports generically — "ISA output port 10 bit
3" — because the *silicon* does not decide what a pin means; the loaded
firmware does (DR 0001). That stays true. This record decides the **default
pin plan the shipped firmware profiles, benches and submission documents
share**, and the electrical role each physical pad must be able to play to
support it.

## Decision (proposed): preserve every current firmware allocation

No firmware pin moves. The plan below is exactly what the committed sources
already do; the new content is the electrical column, the open-drain mask and
the mechanical check.

**Update 2026-10-09 (issue #155).** The SPI and I2C profiles have moved to
the target plan ("Target pin plan" below): SPI on the standard SPI Pmod, I2C
on the standard I2C Pmod, both on the upper `uio` row. As that section said
it would, the "Run phase" table, the open-drain mask, the "today" table and
the machine-readable table are rewritten to describe the moved profiles;
what they said before is in this file's history (PRs #148, #149, #170). The UART
RX move followed in #178 (below). The Status line above is unchanged; this
record is still Proposed.

**Update 2026-11-21 (issue #446).** The Modbus RTU server image adds a
`modbus` phase: `RX` on `ui_in[1]` (the uart_rx profile's pad, fed by the
RS-485 transceiver's R output), `TX` on `uo_out[0]` (the uart_tx/dmx512
pad, to the transceiver's D input) and the transceiver's driver-enable on
`uo_out[1]` (`DE`, DE and /RE tied). No `uio` pin is touched: the image
writes neither `UIO_DIR` nor `UIO_OD`, so it has no `pin_modes` entry.
See "Modbus RTU server" below.

### Load phase (reset released with `ui_in[7]` high)

| Pin | Role |
|---|---|
| `ui_in[7]` | `PROG_MODE` — high at reset release enters the serial load phase; during load high = shifting, low = enter run phase |
| `ui_in[0]` | `PROG_SER` — serial program bit, MSB-first, one bit per rising clock edge |
| `ui_in[1]` | `CRC_BYTE_SEL` — selects which byte of the running `PM_CRC` `uo_out` shows: 0 = low byte, 1 = high byte (DR 0013 layer 1, #137; added to this table by #218) |
| `uo_out[7:0]` | `CRC_READOUT` — outside the run phase `uo_out` is the selected `PM_CRC` byte, not the core's port-10 register (DR 0013 layer 1, #137; added to this table by #218) |

All other pins have no load role. In the run phase `ui_in[7:0]` is ISA input
port 00; since #178 the only protocol role on it is UART RX on `ui_in[1]`.
`ui_in[0]` (`PROG_SER`) carries no protocol role in the run phase.

### Run phase, per firmware profile

| Pin | Electrical | UART TX | UART RX | UART RX result | SPI transfer | SPI result | I2C transfer | I2C result |
|---|---|---|---|---|---|---|---|---|
| `uo_out[0]` | push-pull | `TX` | unused | `RESULT[0]` | unused | `RESULT[0]` | unused | `RESULT[0]` |
| `uo_out[1..7]` | push-pull | unused | unused | `RESULT[n]` | unused | `RESULT[n]` | unused | `RESULT[n]` |
| `uio[0]` | runtime: push-pull in SPI images | unused | unused | unused | `CS` (active low) | unused | unused | unused |
| `uio[1]` | runtime: push-pull in SPI images | unused | unused | unused | `MOSI` | unused | unused | unused |
| `uio[2]` | runtime: input in SPI images, **open-drain** in I2C images | unused | unused | unused | `MISO` (sampled) | unused | `SCL` | unused |
| `uio[3]` | runtime: push-pull in SPI images, **open-drain** in I2C images | unused | unused | unused | `SCLK` (the Pmod's SCK) | unused | `SDA` | unused |
| `uio[4..7]` | input | unused | unused | unused | unused | unused | unused | unused |
| `ui_in[0]` | input (`PROG_SER` in the load phase only) | unused | unused | unused | unused | unused | unused | unused |
| `ui_in[1]` | input | unused | `RX` (sampled, idle high) | unused | unused | unused | unused | unused |
| `ui_in[2..6]` | input | unused | unused | unused | unused | unused | unused | unused |

"Result publication" is the cycle-exact convention the SPI functional burst
and the I2C read-back programs already use: the received byte is written to
`uo_out[7:0]` after the transfer so the bench can compare it, which is why
every `uo_out` bit carries a `RESULT[n]` role in those two phases. `uo_out[0]`
is therefore time-multiplexed by firmware profile (UART TX, result bit 0);
both roles are push-pull outputs, so there is no electrical conflict. SPI
writes its CS / MOSI / SCLK images to `uio_out` and samples MISO on
`uio_in[2]`. I2C open-drain intent is written to `uio_out` (SCL bit 2, SDA
bit 3, writing 1 releases) and sampled from `uio_in`; the SCL-polling
variants read the peripheral's SCL level on `uio_in[2]`.

"Runtime" is DR 0012's pin mode: a `uio` pin's electrical role is whatever
the loaded image writes to `UIO_DIR` / `UIO_OD`, so one pad can be push-pull
SCLK in an SPI image and open-drain SDA in an I2C image. Each SPI image writes
`UIO_DIR = 0x0B` (CS | MOSI | SCLK) after its idle image; each I2C image
writes `UIO_OD = 0x0C` (SCL | SDA) after releasing both lines. The UART
images write neither.

### Open-drain mask and derivation

DR 0008's three-role contract is `uio_oe = PUSH_PULL_MASK | (OPEN_DRAIN_MASK &
~uio_out)`, with both masks fixed at synthesis. Deriving them from the table
above, only pins with a *fixed* electrical role count:

| uio pin | Electrical role | Reason |
|---|---|---|
| `uio[0..3]` | runtime | SPI and I2C roles, set per image (DR 0012) |
| `uio[4..7]` | input | no protocol role |

`OPEN_DRAIN_MASK = 0x00`, `PUSH_PULL_MASK = 0x00`. A synthesis-time mask
cannot serve the moved profiles at all: `uio[3]` is push-pull for SPI and
open-drain for I2C. That is why the moves waited for DR 0012 (#135), whose
runtime registers the top level has. The per-profile register values are
declared in the table's `pin_modes` block instead:

| Profile | `UIO_DIR` | `UIO_OD` |
|---|---|---|
| UART | `0x00` | `0x00` |
| SPI | `0x0B` (CS, MOSI, SCLK) | `0x00` |
| I2C | `0x00` | `0x0C` (SCL, SDA) |

The checker recomputes both fixed masks and every `pin_modes` value from the
per-pin roles and fails if the table's declared values differ. The dedicated
outputs `uo_out[7:0]` are always driven (`push_pull`); `ui_in[7:0]` are
inputs. (Before #155 the table had `uio[0]` and `uio[7]` open-drain, mask
`0x81`.)

### Pull-up requirement

Releasing an open-drain pin is hi-Z; the line reads high only with an
external pull-up. I2C needs a pull-up on `uio[2]` (SCL) and `uio[3]` (SDA) —
typically the bus's own (an I2C Pmod usually carries them). Before #155 these
were `uio[0]` and `uio[7]`. Whether the Tiny Tapeout demo board provides pull-ups
on `uio` is **not verified** here (DR 0008 open item 1 stands); the
submission's user-facing `docs/info.md` must name the requirement.

**Update 2026-10-09 (issue #133), appended; the text above stands as
written.** DR 0008 item 1 is answered: pull-ups are external, on a Pmod, and
documented in `docs/info.md` ("External hardware"). The board is not assumed
to provide any.

### Alignment with Tiny Tapeout's recommended pinouts (issue #133)

Source: <https://tinytapeout.com/specs/pinouts/>, read 2026-10-09. The page
makes two kinds of recommendation.

**Pmod rows.** Each protocol uses one four-pin row of the `uio` Pmod,
"preferably the upper row" (`uio[0..3]`) or the lower (`uio[4..7]`):

| Protocol | Upper row | Lower row |
|---|---|---|
| UART | (CTS) `uio[0]`, TXD `uio[1]`, RXD `uio[2]`, (RTS) `uio[3]` | `uio[4..7]`, same order |
| SPI | CS `uio[0]`, MOSI `uio[1]`, MISO `uio[2]`, SCK `uio[3]` | `uio[4..7]`, same order |
| I2C | (INT) `uio[0]`, (RESET) `uio[1]`, SCL `uio[2]`, SDA `uio[3]` | `uio[4..7]`, same order |

**UART to USB.** The demo board's MCU bridges a UART to the host's USB serial
port on dedicated pins, with no Pmod. There are two options, named from the
design's side:

| Option | RX (into the design) | TX (out of the design) |
|---|---|---|
| A | `ui_in[3]` | `uo_out[4]` |
| B | `ui_in[1]` | `uo_out[0]` |

#### Today's assignments against the recommendations

These are the pins the committed firmware, benches and the machine-readable
table below use today (rewritten by #155 for SPI and I2C and by #178 for UART RX):

| Protocol | Today | Recommended | Works unmodified? |
|---|---|---|---|
| UART | TX `uo_out[0]`, RX `ui_in[1]` (`uart_rx` phase, added by #143; moved from `ui_in[0]` by #178) | USB bridge option B: TX `uo_out[0]`, RX `ui_in[1]` | **Yes**, option B's TX and RX |
| SPI | CS `uio[0]`, MOSI `uio[1]`, MISO `uio[2]`, SCLK `uio[3]` (#155) | CS `uio[0]`, MOSI `uio[1]`, MISO `uio[2]`, SCK `uio[3]` | **Yes**, the standard SPI Pmod, upper row |
| I2C | SCL `uio[2]`, SDA `uio[3]` (#155) | SCL `uio[2]`, SDA `uio[3]` (upper row) | **Yes**, the standard I2C Pmod, upper row (with its pull-ups) |

Consequence today: the UART profiles, transmit and receive, reach the host
over the board's USB bridge with no extra wiring, and an off-the-shelf SPI or
I2C Pmod plugs into the upper `uio` row. No firmware profile needs a jumper
wire (#178 moved UART RX).

#### Target pin plan (proposed, issue #133)

This is the decision #143 left to #133. It is Proposed, like the rest of this
record. The shipped firmware profiles **will** follow Tiny Tapeout's
recommended pinouts:

| Protocol | Target pins | Recommendation followed |
|---|---|---|
| UART | RX `ui_in[1]`, TX `uo_out[0]` | UART to USB, option B |
| SPI | CS `uio[0]`, MOSI `uio[1]`, MISO `uio[2]`, SCK `uio[3]` | standard SPI Pmod, upper row |
| I2C | SCL `uio[2]`, SDA `uio[3]` | standard I2C Pmod, upper row |

Why these:

- **UART option B** is what DR 0013's boot ROM already uses, so the boot
  loader and the UART profiles share one RX and one TX pin. TX needs no move.
  Moving RX off `ui_in[0]` also ends its sharing with `PROG_SER`, the serial
  load pin.
- **The upper Pmod row** is the one the pinouts page prefers. SPI and I2C
  overlap on `uio[2]` and `uio[3]`, which is by the page's design: one row
  carries one protocol, and only one firmware image is loaded per run.

**Update 2026-10-09 (issue #155): SPI and I2C have moved.** The paragraph
below describes the change that recorded this plan, and is left as written.
#155 made the SPI and I2C moves in one PR, with the firmware, benches,
generator and this record's tables. **Update 2026-10-10 (issue #178): UART RX
has moved too** (`ui_in[0]` to `ui_in[1]`), with the RX firmware, its bench,
its evidence records and this record's tables in one PR.

**No pin moves in the change that records this plan.** The "Run phase" table
above, the machine-readable table and the open-drain mask all still describe
today's assignments, and the checker still holds the committed firmware and
benches to them. The moves wait for two reasons:

1. **SPI and I2C on `uio` need DR 0012's runtime pin direction (#135).**
   `uio_oe` is hardwired to `8'h00` today, so no `uio` pin can be driven: SPI
   could not drive CS, MOSI or SCK there, and I2C could not pull SCL or SDA
   low. DR 0008's mask is also fixed at synthesis, so it could not serve both
   plans. DR 0012's `UIO_DIR` and `UIO_OD` registers let each firmware image
   set its own directions.
2. **Moving UART RX from `ui_in[0]` to `ui_in[1]` changes committed firmware,
   benches and evidence.** It does not depend on #135, but it invalidates the
   UART receive evidence records, so it is done with the other moves rather
   than alone.

The moves are tracked in **#155**, which is blocked on #135. Each move edits
the firmware, its bench and the machine-readable table in one PR, so the
checker stays green. The files are listed under "Follow-up edits", items 3
to 5. When #155 lands, this section's "today" table and the "Run phase" table
are rewritten to the target plan, and the `uio[0]` sharing below goes away
(MISO moves to `uio[2]`, SCL to `uio[2]` in a different image).

**Note (2026-10-09, issue #196): the target plan collides with the DR 0013
flash boot.** The QSPI flash/PSRAM Pmod used by strap `01` takes `uio[0..7]`,
so the SPI profile's `uio[0..3]` and the I2C profile's `uio[2]`/`uio[3]` are
the flash's own CS0, MOSI, MISO and SCK. Decided: one device on the `uio`
header at a time, with no pin change. A booted SPI program talks to the
flash and can overwrite the boot image; no I2C peripheral can share the
header. To use another SPI device, remove the flash Pmod after boot (CS0
is the SPI CS, so holding it high does not help). The SPI and I2C Pmods' bottom-row variants (`uio[4..7]`) are a
possible future option only. See DR 0013 finding F4 and `docs/info.md`.

### Shared pads on the upper row: `uio[2]` and `uio[3]` (since #155)

The standard SPI and I2C Pmods overlap: `uio[2]` is SPI `MISO` and I2C `SCL`,
`uio[3]` is SPI `SCLK` and I2C `SDA`. That is by Tiny Tapeout's design (one
row, one protocol) and it is electrically sound here because the pin mode is
per image (DR 0012) and one image is loaded per run:

1. **SPI images** write `UIO_DIR = 0x0B` and never `UIO_OD`: `uio[3]` is a
   push-pull SCLK, and `uio[2]` stays an input that follows the peripheral's
   MISO.
2. **I2C images** write `UIO_OD = 0x0C` and never `UIO_DIR`: both pins are
   open-drain, released on a 1, and pulled up by the Pmod.
3. Both registers reset to 0, so whatever ran before a reset, every `uio`
   pin is an input until the new image writes its own mode.

The checker holds every SPI, I2C, PS/2 and 1-Wire image to its profile's
`pin_modes` and reports any pin-mode write the profile does not declare. The section below
is the analysis of the pre-#155 plan and is kept as history.

### SPI `MISO` and I2C `SCL` both on `uio[0]` — electrical compatibility (pre-#155 plan)

This is a real conflict, stated rather than hidden. DR 0008 fixes a pin's
electrical role at synthesis time, so `uio[0]` cannot be push-pull for one
firmware image and open-drain for another. The reuse is nonetheless
electrically sound when `uio[0]` is the open-drain pad:

1. **SPI never drives `uio[0]`.** No SPI profile executes an `OUT UIO_OUT`;
   `MISO` is only *sampled* (`IN Rn, UIO_IN`). With `uio_out[0] = 1` the
   open-drain pad is released and `uio_in[0]` is a plain input that follows
   whatever the SPI peripheral drives on MISO.
2. **The two protocols are never in one firmware image** (one program is
   loaded per run), so the pad is never SCL and MISO at once.
3. **External pull-up on a MISO line is benign**: a push-pull SPI peripheral
   overrides it; a tri-state one reads as a defined high between transfers.

Condition that is **not met today**: `rtl/protocol_core.v` resets
`port_uio_out` to `8'h00`. Under the 0x81 mask that value *asserts* both
`uio[0]` and `uio[7]` low from reset, so MISO would be clamped low and an I2C
bus held low until the first `OUT`. The RTL follow-up must reset the
open-drain bits of `uio_out` to 1 (released), or SPI/UART firmware must
release them first. The checker reports this as an unmet prerequisite.

A second condition is **not met today**: the UART receive programs write
`UIO_OUT` with bits 0 and 7 at 0, which re-asserts both pads after reset
whatever the reset value is. See "UART receive" below.

**Fallback if the ratifying keys reject the sharing**: move `MISO` to a
dedicated input (e.g. `ui_in[1]`), which removes the conflict at the cost of
the follow-up edits listed below. That is a different allocation; adopting it
means editing this table, and the checker fails the committed firmware and
benches until those edits land (see "Checker behaviour").

### Host-supplied transactions (issue #1045)

The standalone `i2c_txn` and `swd_txn` templates present each reply byte on
`uo_out[7:0]` and pulse `RESULT_STB` on `uio[7]`. Both enable the push-pull
strobe after preloading its idle-low value. I2C releases SCL and SDA through
`UIO_OD`. SWD releases SWDIO during turnaround and target responses by
clearing that bit of `UIO_DIR`, leaving SWCLK and the strobe driven.

## Machine-readable table

The checker parses exactly the fenced block below (info string
`json pin-roles`); nothing is inferred from the prose. `phases` lists the
roles each phase must place exactly once. Every pin carries
`electrical_role` (`input` / `push_pull` / `open_drain`, or `runtime` for a
`uio` pin whose role the firmware image sets through DR 0012, issue #155),
`load_role`, and a `protocol_roles` entry for every phase — `"unused"` is
written explicitly. `pin_modes` declares, per profile, the `UIO_DIR` and
`UIO_OD` values the runtime pins' roles imply; the checker derives them
again and holds every SPI and I2C image to them.
`bench_debug` declares writes that are not pin roles but are still checked bit
by bit; only the `uart_rx` profile has any (see "UART receive").
`metadata_class: generic_isa_capability` records that `info.yaml`'s labels are
ISA capability descriptions, not claims that a protocol assignment is
implemented. `inventory` lists every file the checker reads and the
extraction patterns it runs on it; a pattern the script does not implement,
a missing file, or a committed `firmware/asm/*.asm` file absent from the
inventory is a hard failure.

```json pin-roles
{
  "schema": 1,
  "open_drain_mask": "0x00",
  "push_pull_mask": "0x00",
  "pin_modes": {
    "uart": {
      "uio_dir": "0x00",
      "uio_od": "0x00"
    },
    "spi": {
      "uio_dir": "0x0B",
      "uio_od": "0x00"
    },
    "i2c": {
      "uio_dir": "0x00",
      "uio_od": "0x0C"
    },
    "ps2": {
      "uio_dir": "0x00",
      "uio_od": "0x0C"
    },
    "dali": {
      "uio_dir": "0x01",
      "uio_od": "0x00"
    },
    "onewire": {
      "uio_dir": "0x00",
      "uio_od": "0x08"
    },
    "swd": {
      "uio_dir": "0x0C",
      "uio_od": "0x00"
    },
    "dmx512_rx": {
      "uio_dir": "0xE0",
      "uio_od": "0x00"
    },
    "i2s_rx": {
      "uio_dir": "0xF0",
      "uio_od": "0x00"
    },
    "jtag": {
      "uio_dir": "0x0B",
      "uio_od": "0x00"
    },
    "ws2812_rx": {
      "uio_dir": "0xE0",
      "uio_od": "0x00"
    },
    "eth_10bt_n": {
      "uio_dir": "0x01",
      "uio_od": "0x00"
    },
    "usb_ls_rx_report": {
      "uio_dir": "0x18",
      "uio_od": "0x00"
    },
    "i2c_txn": {
      "uio_dir": "0x80",
      "uio_od": "0x0C"
    },
    "swd_txn": {
      "uio_dir": "0x8C",
      "uio_od": "0x00"
    },
    "usb_ls_device_tx": {
      "uio_dir": "0x03",
      "uio_od": "0x00"
    }
  },
  "bench_debug": {
    "uart_rx": {
      "port": "uio",
      "bits": {
        "SAMPLE_MARK": 1,
        "FRAME_ERROR": 2
      }
    }
  },
  "phases": {
    "uart_tx": [
      "TX"
    ],
    "uart_rx": [
      "RX"
    ],
    "uart_rx_result": [
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "spi_transfer": [
      "CS",
      "SCLK",
      "MOSI",
      "MISO"
    ],
    "spi_result": [
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "i2c_transfer": [
      "SCL",
      "SDA"
    ],
    "i2c_result": [
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "ws2812": [
      "DIN"
    ],
    "ps2": [
      "PS2_CLK",
      "PS2_DATA"
    ],
    "dali": [
      "TX",
      "RX"
    ],
    "dali_result": [
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "onewire": [
      "DQ"
    ],
    "onewire_result": [
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "dmx512": [
      "TX"
    ],
    "i2s": [
      "BCLK",
      "WS",
      "SD"
    ],
    "nec_ir_tx": [
      "IR_TX"
    ],
    "nec_ir_rx": [
      "IR_RX"
    ],
    "nec_ir_rx_result": [
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "swd": [
      "SWCLK",
      "SWDIO"
    ],
    "can": [
      "CAN_TXD",
      "CAN_RXD"
    ],
    "modbus": [
      "RX",
      "TX",
      "DE"
    ],
    "usb_ls_tx": [
      "USB_DP",
      "USB_DM"
    ],
    "usb_ls_rx": [
      "RX_DP",
      "RX_DM",
      "RX_STATUS",
      "RX_STROBE"
    ],
    "usb_ls_rx_result": [
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "dmx512_rx": [
      "RX",
      "CH1_STB",
      "CH2_STB",
      "CH3_STB"
    ],
    "dmx512_rx_result": [
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "host_supervisor": [
      "RX",
      "TX"
    ],
    "i2s_rx": [
      "RX_WS",
      "RX_BCLK",
      "RX_SD",
      "L_HI_STB",
      "L_LO_STB",
      "R_HI_STB",
      "R_LO_STB"
    ],
    "i2s_rx_result": [
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "jtag": [
      "TMS",
      "TDI",
      "TDO",
      "TCK"
    ],
    "ws2812_rx": [
      "RX",
      "G_STB",
      "R_STB",
      "B_STB"
    ],
    "ws2812_rx_result": [
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "eth_10bt": [
      "TD+",
      "TD-"
    ],
    "i2c_txn": [
      "SCL",
      "SDA",
      "RESULT_STB",
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "swd_txn": [
      "SWCLK",
      "SWDIO",
      "RESULT_STB",
      "RESULT[0]",
      "RESULT[1]",
      "RESULT[2]",
      "RESULT[3]",
      "RESULT[4]",
      "RESULT[5]",
      "RESULT[6]",
      "RESULT[7]"
    ],
    "usb_ls_device": [
      "DEV_DP",
      "DEV_DM",
      "CONFIGURED"
    ]
  },
  "pins": [
    {
      "pin": "ui_in[0]",
      "port": "ui_in",
      "bit": 0,
      "electrical_role": "input",
      "load_role": "PROG_SER",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "CAN_RXD",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": "PROG_SER during the load phase; CAN_RXD (run phase) is the CAN transceiver's R output read by the issue #450 image -- the load phase ends before any protocol image runs, so the two roles never coincide"
    },
    {
      "pin": "ui_in[1]",
      "port": "ui_in",
      "bit": 1,
      "electrical_role": "input",
      "load_role": "CRC_BYTE_SEL",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "RX",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "RX",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "RX",
        "dmx512_rx_result": "unused",
        "host_supervisor": "RX",
        "i2s_rx": "unused",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "RX",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "ui_in[2]",
      "port": "ui_in",
      "bit": 2,
      "electrical_role": "input",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "RX_WS",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "ui_in[3]",
      "port": "ui_in",
      "bit": 3,
      "electrical_role": "input",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "RX_BCLK",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "ui_in[4]",
      "port": "ui_in",
      "bit": 4,
      "electrical_role": "input",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "IR_RX",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "RX_SD",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": "One image runs at a time: nec_ir_rx samples IR_RX and i2s_rx samples RX_SD on dedicated input ui_in[4]"
    },
    {
      "pin": "ui_in[5]",
      "port": "ui_in",
      "bit": 5,
      "electrical_role": "input",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "ui_in[6]",
      "port": "ui_in",
      "bit": 6,
      "electrical_role": "input",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "ui_in[7]",
      "port": "ui_in",
      "bit": 7,
      "electrical_role": "input",
      "load_role": "PROG_MODE",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "uo_out[0]",
      "port": "uo_out",
      "bit": 0,
      "electrical_role": "push_pull",
      "load_role": "CRC_READOUT",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "TX",
        "uart_rx": "unused",
        "uart_rx_result": "RESULT[0]",
        "spi_transfer": "unused",
        "spi_result": "RESULT[0]",
        "i2c_transfer": "unused",
        "i2c_result": "RESULT[0]",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "RESULT[0]",
        "onewire": "unused",
        "onewire_result": "RESULT[0]",
        "dmx512": "TX",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "RESULT[0]",
        "swd": "unused",
        "can": "CAN_TXD",
        "modbus": "TX",
        "usb_ls_tx": "USB_DP",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "RESULT[0]",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "RESULT[0]",
        "host_supervisor": "TX",
        "i2s_rx": "unused",
        "i2s_rx_result": "RESULT[0]",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "RESULT[0]",
        "eth_10bt": "TD+",
        "i2c_txn": "RESULT[0]",
        "swd_txn": "RESULT[0]",
        "usb_ls_device": "CONFIGURED"
      },
      "shared_pin_rationale": "One image runs on Engine 0 at a time: the UART/DMX512 transmitters, the Engine 0 live UART host-command supervisor (host_supervisor TX, issue #944), the Low-Speed USB 1.1 transmitter (USB_DP), the CAN node (issue #450) and the 10BASE-T transmitter's TD+ (issue #949) each drive this pad from their own image; the result[0] role belongs to the echo images"
    },
    {
      "pin": "uo_out[1]",
      "port": "uo_out",
      "bit": 1,
      "electrical_role": "push_pull",
      "load_role": "CRC_READOUT",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "RESULT[1]",
        "spi_transfer": "unused",
        "spi_result": "RESULT[1]",
        "i2c_transfer": "unused",
        "i2c_result": "RESULT[1]",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "RESULT[1]",
        "onewire": "unused",
        "onewire_result": "RESULT[1]",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "RESULT[1]",
        "swd": "unused",
        "can": "unused",
        "modbus": "DE",
        "usb_ls_tx": "USB_DM",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "RESULT[1]",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "RESULT[1]",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "RESULT[1]",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "RESULT[1]",
        "eth_10bt": "unused",
        "i2c_txn": "RESULT[1]",
        "swd_txn": "RESULT[1]",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": "One image runs at a time: Modbus DE (issue #446) and Low-Speed USB 1.1 D- (USB_DM) each drive this pad from their own image; the result[1] role belongs to the echo images"
    },
    {
      "pin": "uo_out[2]",
      "port": "uo_out",
      "bit": 2,
      "electrical_role": "push_pull",
      "load_role": "CRC_READOUT",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "RESULT[2]",
        "spi_transfer": "unused",
        "spi_result": "RESULT[2]",
        "i2c_transfer": "unused",
        "i2c_result": "RESULT[2]",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "RESULT[2]",
        "onewire": "unused",
        "onewire_result": "RESULT[2]",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "RESULT[2]",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "RESULT[2]",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "RESULT[2]",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "RESULT[2]",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "RESULT[2]",
        "eth_10bt": "unused",
        "i2c_txn": "RESULT[2]",
        "swd_txn": "RESULT[2]",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "uo_out[3]",
      "port": "uo_out",
      "bit": 3,
      "electrical_role": "push_pull",
      "load_role": "CRC_READOUT",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "RESULT[3]",
        "spi_transfer": "unused",
        "spi_result": "RESULT[3]",
        "i2c_transfer": "unused",
        "i2c_result": "RESULT[3]",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "RESULT[3]",
        "onewire": "unused",
        "onewire_result": "RESULT[3]",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "RESULT[3]",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "RESULT[3]",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "RESULT[3]",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "RESULT[3]",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "RESULT[3]",
        "eth_10bt": "unused",
        "i2c_txn": "RESULT[3]",
        "swd_txn": "RESULT[3]",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "uo_out[4]",
      "port": "uo_out",
      "bit": 4,
      "electrical_role": "push_pull",
      "load_role": "CRC_READOUT",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "RESULT[4]",
        "spi_transfer": "unused",
        "spi_result": "RESULT[4]",
        "i2c_transfer": "unused",
        "i2c_result": "RESULT[4]",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "RESULT[4]",
        "onewire": "unused",
        "onewire_result": "RESULT[4]",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "RESULT[4]",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "RESULT[4]",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "RESULT[4]",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "RESULT[4]",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "RESULT[4]",
        "eth_10bt": "unused",
        "i2c_txn": "RESULT[4]",
        "swd_txn": "RESULT[4]",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "uo_out[5]",
      "port": "uo_out",
      "bit": 5,
      "electrical_role": "push_pull",
      "load_role": "CRC_READOUT",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "RESULT[5]",
        "spi_transfer": "unused",
        "spi_result": "RESULT[5]",
        "i2c_transfer": "unused",
        "i2c_result": "RESULT[5]",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "RESULT[5]",
        "onewire": "unused",
        "onewire_result": "RESULT[5]",
        "dmx512": "unused",
        "i2s": "WS",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "RESULT[5]",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "RESULT[5]",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "RESULT[5]",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "RESULT[5]",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "RESULT[5]",
        "eth_10bt": "unused",
        "i2c_txn": "RESULT[5]",
        "swd_txn": "RESULT[5]",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "uo_out[6]",
      "port": "uo_out",
      "bit": 6,
      "electrical_role": "push_pull",
      "load_role": "CRC_READOUT",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "RESULT[6]",
        "spi_transfer": "unused",
        "spi_result": "RESULT[6]",
        "i2c_transfer": "unused",
        "i2c_result": "RESULT[6]",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "RESULT[6]",
        "onewire": "unused",
        "onewire_result": "RESULT[6]",
        "dmx512": "unused",
        "i2s": "BCLK",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "RESULT[6]",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "RESULT[6]",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "RESULT[6]",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "RESULT[6]",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "RESULT[6]",
        "eth_10bt": "unused",
        "i2c_txn": "RESULT[6]",
        "swd_txn": "RESULT[6]",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "uo_out[7]",
      "port": "uo_out",
      "bit": 7,
      "electrical_role": "push_pull",
      "load_role": "CRC_READOUT",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "RESULT[7]",
        "spi_transfer": "unused",
        "spi_result": "RESULT[7]",
        "i2c_transfer": "unused",
        "i2c_result": "RESULT[7]",
        "ws2812": "DIN",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "RESULT[7]",
        "onewire": "unused",
        "onewire_result": "RESULT[7]",
        "dmx512": "unused",
        "i2s": "SD",
        "nec_ir_tx": "IR_TX",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "RESULT[7]",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "RESULT[7]",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "RESULT[7]",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "RESULT[7]",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "RESULT[7]",
        "eth_10bt": "unused",
        "i2c_txn": "RESULT[7]",
        "swd_txn": "RESULT[7]",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "uio[0]",
      "port": "uio",
      "bit": 0,
      "electrical_role": "runtime",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "CS",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "TX",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "RX_DP",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "unused",
        "jtag": "TMS",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "TD-",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "DEV_DP"
      },
      "shared_pin_rationale": "The SPI image drives CS and the DALI image its TX line, each push-pull from its own image; the 10BASE-T TD- image (Engine 1, issue #949) drives its line push-pull here with UIO_DIR bit 0 set. One image runs at a time, and DR 0012 sets the mode per image"
    },
    {
      "pin": "uio[1]",
      "port": "uio",
      "bit": 1,
      "electrical_role": "runtime",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "MOSI",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "RX",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "RX_DM",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "unused",
        "jtag": "TDI",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "DEV_DM"
      },
      "shared_pin_rationale": "The SPI image drives MOSI and the JTAG controller image (#859) drives TDI (both push-pull, UIO_DIR bit 1 = 1). The DALI image samples the isolated receiver here with UIO_DIR bit 1 clear. One image runs at a time."
    },
    {
      "pin": "uio[2]",
      "port": "uio",
      "bit": 2,
      "electrical_role": "runtime",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "MISO",
        "spi_result": "unused",
        "i2c_transfer": "SCL",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "PS2_CLK",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "SWCLK",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "unused",
        "jtag": "TDO",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "SCL",
        "swd_txn": "SWCLK",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": "Standard SPI, I2C and Digilent 6-pin JTAG Pmod rows overlap here by Tiny Tapeout's design: one row carries one protocol and one firmware image is loaded per run. The SPI and JTAG (#859) images leave the pin an input (UIO_DIR bit 2 = 0, UIO_OD bit 2 = 0) and sample MISO / TDO on uio_in[2]; the I2C and PS/2 images make it open-drain SCL / PS2_CLK (UIO_OD bit 2); the SWD image drives it push-pull as SWCLK (UIO_DIR bit 2). DR 0012 sets the mode per image, so no image sees the other's role."
    },
    {
      "pin": "uio[3]",
      "port": "uio",
      "bit": 3,
      "electrical_role": "runtime",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "SCLK",
        "spi_result": "unused",
        "i2c_transfer": "SDA",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "PS2_DATA",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "DQ",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "SWDIO",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "RX_STATUS",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "unused",
        "i2s_rx_result": "unused",
        "jtag": "TCK",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "SDA",
        "swd_txn": "SWDIO",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": "Push-pull SCLK (SCK) in the SPI images and push-pull TCK in the JTAG controller image (#859) (UIO_DIR bit 3), open-drain SDA / PS2_DATA / DQ in the I2C, PS/2 and 1-Wire images (UIO_OD bit 3), and SWDIO in the SWD images -- push-pull while the probe drives it (UIO_DIR bit 3), released for the target's response phases (added by #452): several electrical roles on one pad, legal only because DR 0012 sets the pin mode at run time per image and one image is loaded per run. No role exists while another profile runs."
    },
    {
      "pin": "uio[4]",
      "port": "uio",
      "bit": 4,
      "electrical_role": "runtime",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "RX_STROBE",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "unused",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "L_HI_STB",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "unused",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "uio[5]",
      "port": "uio",
      "bit": 5,
      "electrical_role": "runtime",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "CH1_STB",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "L_LO_STB",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "G_STB",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "uio[6]",
      "port": "uio",
      "bit": 6,
      "electrical_role": "runtime",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "CH2_STB",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "R_HI_STB",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "R_STB",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "unused",
        "swd_txn": "unused",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    },
    {
      "pin": "uio[7]",
      "port": "uio",
      "bit": 7,
      "electrical_role": "runtime",
      "load_role": "none",
      "metadata_class": "generic_isa_capability",
      "protocol_roles": {
        "uart_tx": "unused",
        "uart_rx": "unused",
        "uart_rx_result": "unused",
        "spi_transfer": "unused",
        "spi_result": "unused",
        "i2c_transfer": "unused",
        "i2c_result": "unused",
        "ws2812": "unused",
        "ps2": "unused",
        "dali": "unused",
        "dali_result": "unused",
        "onewire": "unused",
        "onewire_result": "unused",
        "dmx512": "unused",
        "i2s": "unused",
        "nec_ir_tx": "unused",
        "nec_ir_rx": "unused",
        "nec_ir_rx_result": "unused",
        "swd": "unused",
        "can": "unused",
        "modbus": "unused",
        "usb_ls_tx": "unused",
        "usb_ls_rx": "unused",
        "usb_ls_rx_result": "unused",
        "dmx512_rx": "CH3_STB",
        "dmx512_rx_result": "unused",
        "host_supervisor": "unused",
        "i2s_rx": "R_LO_STB",
        "i2s_rx_result": "unused",
        "jtag": "unused",
        "ws2812_rx": "B_STB",
        "ws2812_rx_result": "unused",
        "eth_10bt": "unused",
        "i2c_txn": "RESULT_STB",
        "swd_txn": "RESULT_STB",
        "usb_ls_device": "unused"
      },
      "shared_pin_rationale": ""
    }
  ],
  "inventory": [
    {
      "file": "firmware/asm/midi_tx.asm",
      "profile": "uart_tx",
      "patterns": [
        "asm_ports",
        "uart_tx_mask"
      ]
    },
    {
      "file": "firmware/asm/uart_tx.asm",
      "profile": "uart_tx",
      "patterns": [
        "asm_ports",
        "uart_tx_mask"
      ]
    },
    {
      "file": "firmware/asm/uart_tx_9600.asm",
      "profile": "uart_tx",
      "patterns": [
        "asm_ports",
        "uart_tx_mask"
      ]
    },
    {
      "file": "firmware/asm/uart_tx_115200.asm",
      "profile": "uart_tx",
      "patterns": [
        "asm_ports",
        "uart_tx_mask"
      ]
    },
    {
      "file": "firmware/asm/uart_peer.asm",
      "profile": "uart_row",
      "patterns": [
        "asm_ports",
        "uart_row_masks"
      ]
    },
    {
      "file": "firmware/asm/uart_sender.asm",
      "profile": "uart_row",
      "patterns": [
        "asm_ports",
        "uart_row_masks"
      ]
    },
    {
      "file": "firmware/asm/midi_rx.asm",
      "profile": "uart_rx",
      "patterns": [
        "asm_ports",
        "uart_rx_mask",
        "uart_rx_debug"
      ]
    },
    {
      "file": "firmware/asm/uart_rx.asm",
      "profile": "uart_rx",
      "patterns": [
        "asm_ports",
        "uart_rx_mask",
        "uart_rx_debug"
      ]
    },
    {
      "file": "firmware/asm/uart_rx_115200.asm",
      "profile": "uart_rx",
      "patterns": [
        "asm_ports",
        "uart_rx_mask",
        "uart_rx_debug"
      ]
    },
    {
      "file": "firmware/asm/uart_rx_9600.asm",
      "profile": "uart_rx",
      "patterns": [
        "asm_ports",
        "uart_rx_mask",
        "uart_rx_debug"
      ]
    },
    {
      "file": "firmware/asm/spi_mode0.asm",
      "profile": "spi",
      "patterns": [
        "asm_ports",
        "spi_images",
        "spi_miso_mask"
      ]
    },
    {
      "file": "firmware/asm/spi_mode1.asm",
      "profile": "spi",
      "patterns": [
        "asm_ports",
        "spi_images",
        "spi_miso_mask"
      ]
    },
    {
      "file": "firmware/asm/spi_mode2.asm",
      "profile": "spi",
      "patterns": [
        "asm_ports",
        "spi_images",
        "spi_miso_mask"
      ]
    },
    {
      "file": "firmware/asm/spi_mode3.asm",
      "profile": "spi",
      "patterns": [
        "asm_ports",
        "spi_images",
        "spi_miso_mask"
      ]
    },
    {
      "file": "firmware/asm/spi_mode0_burst3.asm",
      "profile": "spi",
      "patterns": [
        "asm_ports",
        "spi_images"
      ]
    },
    {
      "file": "firmware/asm/i2c_fast.asm",
      "profile": "i2c",
      "patterns": [
        "asm_ports",
        "i2c_idle_start",
        "i2c_alu_masks",
        "i2c_in_masks"
      ]
    },
    {
      "file": "firmware/asm/i2c_std.asm",
      "profile": "i2c",
      "patterns": [
        "asm_ports",
        "i2c_idle_start",
        "i2c_alu_masks",
        "i2c_in_masks"
      ]
    },
    {
      "file": "firmware/asm/i2c_fast_sr.asm",
      "profile": "i2c",
      "patterns": [
        "asm_ports",
        "i2c_idle_start",
        "i2c_alu_masks",
        "i2c_in_masks"
      ]
    },
    {
      "file": "firmware/asm/i2c_fast_sr_poll.asm",
      "profile": "i2c",
      "patterns": [
        "asm_ports",
        "i2c_idle_start",
        "i2c_alu_masks",
        "i2c_in_masks",
        "i2c_poll_mask"
      ]
    },
    {
      "file": "firmware/asm/i2c_std_sr.asm",
      "profile": "i2c",
      "patterns": [
        "asm_ports",
        "i2c_idle_start",
        "i2c_alu_masks",
        "i2c_in_masks"
      ]
    },
    {
      "file": "firmware/asm/i2c_std_sr_poll.asm",
      "profile": "i2c",
      "patterns": [
        "asm_ports",
        "i2c_idle_start",
        "i2c_alu_masks",
        "i2c_in_masks",
        "i2c_poll_mask"
      ]
    },
    {
      "file": "firmware/asm/demo_roundtrip.asm",
      "profile": "demo",
      "patterns": [
        "asm_ports"
      ]
    },
    {
      "file": "firmware/asm/ws2812.asm",
      "profile": "ws2812",
      "patterns": [
        "asm_ports",
        "ws2812_din"
      ]
    },
    {
      "file": "firmware/asm/dali_master.asm",
      "profile": "dali",
      "patterns": [
        "asm_ports",
        "dali_levels"
      ]
    },
    {
      "file": "firmware/asm/dali_gear.asm",
      "profile": "dali",
      "patterns": [
        "asm_ports",
        "dali_levels"
      ]
    },
    {
      "file": "firmware/asm/ps2_device.asm",
      "profile": "ps2",
      "patterns": [
        "asm_ports",
        "ps2_images",
        "ps2_shifts"
      ]
    },
    {
      "file": "firmware/asm/ps2_host.asm",
      "profile": "ps2",
      "patterns": [
        "asm_ports",
        "ps2_host_images",
        "ps2_host_shifts"
      ]
    },
    {
      "file": "firmware/tools/gen_i2c_sr.py",
      "profile": "i2c_gen",
      "patterns": [
        "gen_strings",
        "i2c_idle_start",
        "i2c_alu_masks",
        "i2c_poll_mask"
      ]
    },
    {
      "file": "firmware/tools/asm.py",
      "profile": "isa_ports",
      "patterns": [
        "isa_port_table"
      ]
    },
    {
      "file": "verification/test_firmware_uart.py",
      "profile": "bench_uart",
      "patterns": [
        "bench_uart_tx"
      ]
    },
    {
      "file": "verification/test_firmware_spi.py",
      "profile": "bench_spi",
      "patterns": [
        "bench_spi_consts"
      ]
    },
    {
      "file": "verification/test_firmware_i2c.py",
      "profile": "bench_i2c",
      "patterns": [
        "bench_i2c_consts"
      ]
    },
    {
      "file": "verification/test_firmware_i2c_sr.py",
      "profile": "bench_i2c_sr",
      "patterns": [
        "bench_i2c_sr_consts"
      ]
    },
    {
      "file": "verification/test_firmware_ws2812.py",
      "profile": "bench_ws2812",
      "patterns": [
        "bench_ws2812"
      ]
    },
    {
      "file": "verification/test_firmware_dali.py",
      "profile": "bench_dali",
      "patterns": [
        "bench_dali"
      ]
    },
    {
      "file": "verification/test_firmware_dali_gear.py",
      "profile": "bench_dali",
      "patterns": [
        "bench_dali"
      ]
    },
    {
      "file": "firmware/asm/i2s_tx.asm",
      "profile": "i2s",
      "patterns": [
        "asm_ports",
        "i2s_images"
      ]
    },
    {
      "file": "verification/test_firmware_i2s.py",
      "profile": "bench_i2s",
      "patterns": [
        "bench_i2s"
      ]
    },
    {
      "file": "verification/test_firmware_ps2.py",
      "profile": "bench_ps2",
      "patterns": [
        "bench_ps2"
      ]
    },
    {
      "file": "verification/test_firmware_ps2_host.py",
      "profile": "bench_ps2",
      "patterns": [
        "bench_ps2"
      ]
    },
    {
      "file": "firmware/asm/onewire_master.asm",
      "profile": "onewire",
      "patterns": [
        "asm_ports",
        "onewire_images",
        "onewire_in_mask"
      ]
    },
    {
      "file": "verification/test_firmware_onewire.py",
      "profile": "bench_onewire",
      "patterns": [
        "bench_onewire"
      ]
    },
    {
      "file": "firmware/asm/onewire_device.asm",
      "profile": "onewire",
      "patterns": [
        "asm_ports",
        "onewire_images",
        "onewire_in_mask",
        "onewire_device"
      ]
    },
    {
      "file": "verification/test_firmware_onewire_device.py",
      "profile": "bench_onewire",
      "patterns": [
        "bench_onewire"
      ]
    },
    {
      "file": "firmware/templates/i2c_txn.asm",
      "profile": "i2c_txn",
      "patterns": [
        "asm_ports"
      ]
    },
    {
      "file": "firmware/templates/swd_txn.asm",
      "profile": "swd_txn",
      "patterns": [
        "asm_ports"
      ]
    },
    {
      "file": "firmware/asm/swd_probe.asm",
      "profile": "swd",
      "patterns": [
        "asm_ports",
        "swd_images",
        "swd_sample"
      ]
    },
    {
      "file": "verification/test_firmware_swd.py",
      "profile": "bench_swd",
      "patterns": [
        "bench_swd"
      ]
    },
    {
      "file": "firmware/asm/modbus_rtu.asm",
      "profile": "modbus",
      "patterns": [
        "asm_ports",
        "modbus_images"
      ]
    },
    {
      "file": "verification/test_firmware_modbus.py",
      "profile": "bench_modbus",
      "patterns": [
        "bench_modbus"
      ]
    },
    {
      "file": "firmware/asm/dmx512_tx.asm",
      "profile": "dmx512",
      "patterns": [
        "asm_ports",
        "uart_tx_mask"
      ]
    },
    {
      "file": "verification/test_firmware_dmx512.py",
      "profile": "bench_dmx512",
      "patterns": [
        "bench_uart_tx"
      ]
    },
    {
      "file": "firmware/asm/nec_ir.asm",
      "profile": "nec_ir",
      "patterns": [
        "asm_ports",
        "uart_tx_mask"
      ]
    },
    {
      "file": "verification/test_firmware_nec_ir.py",
      "profile": "bench_nec_ir",
      "patterns": [
        "bench_uart_tx"
      ]
    },
    {
      "file": "firmware/asm/nec_ir_rx.asm",
      "profile": "nec_ir_rx",
      "patterns": [
        "asm_ports",
        "nec_ir_rx_mask"
      ]
    },
    {
      "file": "verification/test_firmware_nec_ir_rx.py",
      "profile": "bench_nec_ir_rx",
      "patterns": [
        "bench_nec_ir_rx"
      ]
    },
    {
      "file": "verification/test_protocol_emulator.py",
      "profile": "bench_load",
      "patterns": [
        "bench_load_pins"
      ]
    },
    {
      "file": "src/tt_um_2amlogic_protocol_emulator.v",
      "profile": "top",
      "patterns": [
        "top_load_wiring",
        "top_uio_oe",
        "top_port_passthrough"
      ]
    },
    {
      "file": "rtl/protocol_core.v",
      "profile": "core",
      "patterns": [
        "core_uio_out_reset"
      ]
    },
    {
      "file": "info.yaml",
      "profile": "info",
      "patterns": [
        "info_pinout"
      ]
    },
    {
      "file": "firmware/asm/can_2a.asm",
      "profile": "can",
      "patterns": [
        "asm_ports",
        "can_images",
        "can_sample"
      ]
    },
    {
      "file": "verification/test_firmware_can.py",
      "profile": "bench_can",
      "patterns": [
        "bench_can"
      ]
    },
    {
      "file": "firmware/asm/usb_ls_tx.asm",
      "profile": "usb_ls_tx",
      "patterns": [
        "asm_ports",
        "usb_ls_images"
      ]
    },
    {
      "file": "verification/test_firmware_usb_ls.py",
      "profile": "bench_usb_ls",
      "patterns": [
        "bench_usb_ls"
      ]
    },
    {
      "file": "verification/cocotb/usb_ls_rx/usb_ls_rx_e0_supervisor.asm",
      "profile": "usb_ls_rx_sup",
      "patterns": [
        "asm_ports",
        "usb_ls_rx_handoff"
      ]
    },
    {
      "file": "verification/cocotb/usb_ls_rx/usb_ls_rx_e1_line.asm",
      "profile": "usb_ls_rx_line",
      "patterns": [
        "asm_ports",
        "usb_ls_rx_pair"
      ]
    },
    {
      "file": "verification/cocotb/usb_ls_rx/usb_ls_rx_e2_protocol.asm",
      "profile": "usb_ls_rx_proto",
      "patterns": [
        "asm_ports",
        "usb_ls_rx_nopins"
      ]
    },
    {
      "file": "verification/cocotb/usb_ls_rx/usb_ls_rx_e3_report.asm",
      "profile": "usb_ls_rx_report",
      "patterns": [
        "asm_ports",
        "usb_ls_rx_report_images"
      ]
    },
    {
      "file": "verification/cocotb/usb_ls_rx/test_usb_ls_rx.py",
      "profile": "bench_usb_ls_rx",
      "patterns": [
        "bench_usb_ls_rx"
      ]
    },
    {
      "file": "firmware/asm/dmx512_rx.asm",
      "profile": "dmx512_rx",
      "patterns": [
        "asm_ports",
        "dmx512_rx_mask",
        "dmx512_rx_strobes"
      ]
    },
    {
      "file": "verification/test_firmware_dmx512_rx.py",
      "profile": "bench_dmx512_rx",
      "patterns": [
        "bench_dmx512_rx"
      ]
    },
    {
      "file": "firmware/asm/host_supervisor.asm",
      "profile": "host_supervisor",
      "patterns": [
        "asm_ports",
        "host_supervisor_link"
      ]
    },
    {
      "file": "verification/test_firmware_host_supervisor.py",
      "profile": "bench_host_supervisor",
      "patterns": [
        "bench_host_supervisor"
      ]
    },
    {
      "file": "firmware/asm/i2s_rx.asm",
      "profile": "i2s_rx",
      "patterns": [
        "asm_ports",
        "i2s_rx_masks",
        "i2s_rx_strobes"
      ]
    },
    {
      "file": "verification/test_firmware_i2s_rx.py",
      "profile": "bench_i2s_rx",
      "patterns": [
        "bench_i2s_rx"
      ]
    },
    {
      "file": "firmware/asm/jtag_probe.asm",
      "profile": "jtag",
      "patterns": [
        "asm_ports",
        "jtag_images",
        "jtag_sample"
      ]
    },
    {
      "file": "verification/test_firmware_jtag.py",
      "profile": "bench_jtag",
      "patterns": [
        "bench_jtag"
      ]
    },
    {
      "file": "firmware/asm/ws2812_rx.asm",
      "profile": "ws2812_rx",
      "patterns": [
        "asm_ports",
        "ws2812_rx_mask",
        "ws2812_rx_strobes"
      ]
    },
    {
      "file": "verification/test_firmware_ws2812_rx.py",
      "profile": "bench_ws2812_rx",
      "patterns": [
        "bench_ws2812_rx"
      ]
    },
    {
      "file": "firmware/asm/eth_10bt_p.asm",
      "profile": "eth_10bt_p",
      "patterns": [
        "asm_ports",
        "eth_10bt_p_images"
      ]
    },
    {
      "file": "firmware/asm/eth_10bt_n.asm",
      "profile": "eth_10bt_n",
      "patterns": [
        "asm_ports",
        "eth_10bt_n_images"
      ]
    },
    {
      "file": "verification/test_multi_engine_eth_10bt.py",
      "profile": "bench_eth_10bt",
      "patterns": [
        "bench_eth_10bt"
      ]
    },
    {
      "file": "verification/cocotb/usb_ls_device/ep0_control.asm",
      "profile": "usb_ls_device_control",
      "patterns": [
        "asm_ports",
        "usb_ls_device_handoff"
      ]
    },
    {
      "file": "verification/cocotb/usb_ls_device/ep2_bytes.asm",
      "profile": "usb_ls_device_tx",
      "patterns": [
        "asm_ports",
        "usb_ls_device_drive"
      ]
    },
    {
      "file": "verification/cocotb/usb_ls_device/ep3_packets.asm",
      "profile": "usb_ls_rx_proto",
      "patterns": [
        "asm_ports",
        "usb_ls_rx_nopins"
      ]
    },
    {
      "file": "verification/test_usb_ls_device.py",
      "profile": "bench_usb_ls_device",
      "patterns": [
        "bench_usb_ls_device"
      ]
    },
    {
      "file": "verification/duts/usb_ls_device_command_host.v",
      "profile": "bench_usb_ls_device_hdl",
      "patterns": [
        "bench_usb_ls_device_hdl"
      ]
    }
  ]
}
```

### What each extraction pattern reads

| Pattern | Site |
|---|---|
| `asm_ports` | the set of `OUT` / `IN` port names; must match the ports of the table's pins for the profile |
| `uart_tx_mask` | first `LDI R1, imm` in `uart_tx.asm` / `uart_tx_9600.asm` (the TX bit mask and idle level) and every `LDI` immediately feeding `AND`/`OR`/`XOR` |
| `uart_rx_mask` | first `LDI R1, imm` in `uart_rx*.asm` (the RX bit mask), every `LDI` immediately feeding `AND`/`OR`/`XOR`, and, as `spi_miso_mask`, the mask of each `IN Rx, <RX port>` sample; at least one such sample site must exist |
| `dmx512_rx_mask` | first `LDI R1, imm` in `dmx512_rx.asm` equals the `dmx512_rx.RX` bit mask (`0x02` on `ui_in[1]`), and every `IN Rx, UI_IN` sample is isolated by `AND Rx, Ry` whose nearest `LDI Ry` is that mask (post-DR 0028 addition, #906) |
| `dmx512_rx_strobes` | in `dmx512_rx.asm`: every `OUT UIO_OUT` writes `0x00` or one of the one-hot `CH1_STB` / `CH2_STB` / `CH3_STB` masks on `uio[5..7]` in `(CH1, CH2, CH3)` order (`UIO_DIR = 0xE0` checked by `runtime_pin_mode`), and three computed `(CH1, CH2, CH3)` `OUT UO_OUT` writes reach `dmx512_rx_result` (#906) |
| `usb_ls_device_handoff` | E0's pair-mask assignment selects E2 and its configuration byte uses `uo_out[0]` |
| `usb_ls_device_drive` | E2 preloads J, enables the shared pair, writes EOP J and releases both pins |
| `bench_usb_ls_device`, `bench_usb_ls_device_hdl` | Python D+/D− indices and the compiled host's resolved inputs, output enables, drivers and pulls agree with the device phase |
| `bench_dmx512_rx` | the DMX512 RX bench's `RX_PIN, RX_BIT` and `CH1_STB_BIT, CH2_STB_BIT, CH3_STB_BIT` constants name the table's `dmx512_rx` pins (#906) |
| `nec_ir_rx_mask` | in `nec_ir_rx.asm`: the first `LDI R1, imm` is the IR_RX bit mask, each `IN Rx, UI_IN` sample is masked by an `AND Rx, Ry` whose nearest `LDI Ry` is that mask, and at least one `OUT UO_OUT` carries a computed (non-constant) byte — the decoded result (added by #488) |
| `uart_rx_debug` | every `OUT UIO_OUT, Rx` in `uart_rx*.asm`: the source must be an `LDI` constant, a `SUB` countdown followed by `BNZ` (zero on loop exit), or the frame-error shape `IN`/`AND`/`XOR`/`SHF LEFT` on the RX mask register. Values are limited to 0 and the two `bench_debug.uart_rx` bits, both bits must be written, and one `OUT` to the result port must carry a non-constant value |
| `spi_images` | each `LDI R2, imm` immediately followed by `OUT <port>, R2`, where `<port>` is the output port the table puts CS/SCLK/MOSI on (`UIO_OUT` since #155): the first is the idle image (CS high, SCLK at CPOL), every image may use only CS/SCLK/MOSI bits, and no constant image goes to any other port |
| `spi_miso_mask` | for `IN Rx, UIO_IN`, the nearest `LDI Ry` before the next `AND Rx, Ry` must equal the MISO bit mask |
| `i2c_idle_start` | the `LDI R3` feeding the first two `OUT UIO_OUT, R3`: bus-idle = SCL\|SDA, START = SCL |
| `i2c_alu_masks` | an `LDI Rn, imm` immediately followed by `AND`/`OR`/`XOR` using `Rn` must be the SCL or SDA mask (counter, data and timing literals are not pin masks and are not counted) |
| `i2c_in_masks` | as `spi_miso_mask`, SDA mask for ACK/read sampling, SCL mask for `pollN:` sites |
| `i2c_poll_mask` | the `LDI R3, imm` before each `pollN: IN` equals the SCL mask |
| `gen_strings` | the instruction string literals of `firmware/tools/gen_i2c_sr.py`, parsed with `ast` and the same line grammar as assembly |
| `ws2812_din` | first `LDI R2, imm` in `ws2812.asm` (the DIN pin image, which is also the bit-7 mask) equals the `ws2812` DIN pin's mask; an `AND Rx, R2` bit-isolation site exists; `R2` is never reloaded; every `OUT UO_OUT` is from `R1` or `R2` (added by #141) |
| `ws2812_rx_mask` | first `LDI R1, imm` in `ws2812_rx.asm` equals the `ws2812_rx.RX` bit mask (`0x02` on `ui_in[1]`), and every `IN Rx, UI_IN` sample is isolated by `AND Rx, Ry` whose nearest `LDI Ry` is that mask (post-DR 0028 addition, #905) |
| `ws2812_rx_strobes` | in `ws2812_rx.asm`: every `OUT UIO_OUT` writes `0x00` or one of the one-hot `G_STB` / `R_STB` / `B_STB` masks on `uio[5..7]` in `(G, R, B)` order (`UIO_DIR = 0xE0` checked by `runtime_pin_mode`), and three computed `(G, R, B)` `OUT UO_OUT` writes reach `ws2812_rx_result` (#905) |
| `bench_ws2812_rx` | the WS2812 RX bench's `RX_PIN, RX_BIT` and `G_STB_BIT, R_STB_BIT, B_STB_BIT` constants name the table's `ws2812_rx` pins (#905) |
| `i2s_images` | in `i2s_tx.asm`: every `OUT UO_OUT` is from `R1` (the pin image); every `LDI` immediately feeding `AND`/`OR`/`XOR` is one of the `i2s` profile's SD, BCLK or WS masks (or the table-base constant that is ORed into `PM_ADDR` and written straight back with `WCTL PM_ADDR`); every `LDI R1, imm` is 0, the WS mask or the SD mask (or the table base written to `PM_ADDR`); all three masks are used and an `AND Rx, R0` SD-isolation site exists (added by #451) |
| `ps2_images` | in `ps2_device.asm`: every `LDI R3, imm` that feeds `OUT UIO_OUT, R3` is the released image `CLK | DATA`; every `LDI R3, imm` that feeds `OR R3, R1` is the `CLK` mask; no `LDI R1, imm` sets the `CLK` bit, and `LDI R1` at `tx_stop` is the `DATA` mask; every run of `ADD Rx, Rx` is as long as the `DATA` bit number (it moves a bit into place); `WCTL UIO_OD` writes the `ps2` profile's `pin_modes` value (added by #235) |
| `ps2_shifts` | each `IN Rx, UIO_IN` in `ps2_device.asm` is followed by one of three shift recipes, whose counts the checker derives from the table: the bus state (`DATA << 1 | CLK`, which needs `CLK` one bit below `DATA`), the `CLK` bit alone, or the `DATA` bit moved to bit 7 (added by #235) |
| `ps2_host_images` | in `ps2_host.asm`: the first `LDI R3, imm` is the released image `CLK | DATA`; every `OUT UIO_OUT` comes from `R3`; every constant `LDI R3, imm` feeding `OUT UIO_OUT, R3` is one of the four open-drain states `{0, CLK, DATA, CLK | DATA}` (and all four appear); every `LDI R2, imm` feeding `OR R3, R2` is `CLK`; every run of `ADD Rx, Rx` equals the `DATA` bit number; `WCTL UIO_OD` writes `pin_modes.ps2` (added by #903, post-DR 0028) |
| `ps2_host_shifts` | each `IN Rx, UIO_IN` in `ps2_host.asm` is immediately followed by the shift recipe isolating `CLK` alone (`(7 - cb)` left, 7 right) or `DATA` alone (`(7 - db)` left, 7 right), and both appear (added by #903, post-DR 0028) |
| `swd_images` | in `swd_probe.asm`: the preloaded image registers hold the SWDIO-high pair (R0 = SWDIO, R1 = SWCLK\|SWDIO), every `LDI` immediately feeding `OUT UIO_OUT` is one of the four SWCLK x SWDIO images, every `OUT UIO_OUT` reads R0/R1 (the preloaded pair) or R3 (a per-bit image), every `WCTL UIO_DIR` value is SWCLK alone (SWDIO released) or SWCLK\|SWDIO (both driven), and `WCTL UIO_OD` never appears (added by #452) |
| `swd_sample` | each `IN Rx, UIO_IN` in `swd_probe.asm` is followed by `AND Rx, R0`, the SWDIO-mask register that isolates the sampled bit (added by #452) |
| `modbus_images` | in `modbus_rtu.asm`: the first `LDI R1, imm` is the `RX` bit mask, each `IN Rx, UI_IN` sample has its `AND Rx, Ry` mask from the nearest `LDI Ry`, and every `OUT UO_OUT, Rx` is a recognised image -- a constant (`LDI`: the idle `TX`, driver-enable `DE`, or stop `TX\|DE` image) or the isolated-TX-bit OR of a driver image -- whose values use only the TX and DE bits (added by #446) |
| `bench_modbus` | the Modbus bench's `RX_BIT` and `TX_BIT, DE_BIT` constants name the table's `modbus` pins (added by #446) |
| `usb_ls_images` | in `usb_ls_tx.asm`: `USB_DP` and `USB_DM` sit on `uo_out[1:0]`, the first `LDI R1, imm` is the Low-Speed idle-`J` image (`USB_DM`, `D- = 1, D+ = 0`), every `OUT UO_OUT` comes from `R1` (written by `RCTL R1, LINE_OUT`, `LDI R1` of `0`/idle-`J`, or `XOR R1, R1` for `SE0`), every `WCTL LINE_CFG` configures NRZI zero-toggles + 6-ones stuffing with the initial line level matching Low-Speed idle `J`, and neither `UIO_DIR` nor `UIO_OD` is written |
| `bench_usb_ls` | the Low-Speed USB bench's `DP_PIN, DP_BIT` and `DM_PIN, DM_BIT` constants name the table's `usb_ls_tx` pins |
| `host_supervisor_link` | in `host_supervisor.asm`: TX idle/start/data/stop on `host_supervisor.TX` (`uo_out[0]`), RX start-edge polls and data-bit shift isolation on `host_supervisor.RX` (`ui_in[1]`), on-chip `PIN_UO_MASK` bit-0 guard preserving Engine 0's `uo_out[0]` TX pin, and neither `UIO_DIR` nor `UIO_OD` written (added by #944) |
| `bench_host_supervisor` | the supervisor bench's `RX_PIN, RX_BIT` and `TX_PIN, TX_BIT` constants name the table's `host_supervisor` pins (added by #944) |
| `i2s_rx_masks` | in `i2s_rx.asm`: the first `LDI R1, imm` is the `RX_BCLK` bit mask on `ui_in` (and `R1` is never reloaded), every `LDI` immediately feeding `AND`/`OR`/`XOR` is one of the `i2s_rx` sampled input masks (`RX_WS`, `RX_BCLK`, `RX_SD`), every `IN Rx, UI_IN` sample is masked by an `AND` with one of those three masks, and all three masks are sampled (added by #907) |
| `i2s_rx_strobes` | in `i2s_rx.asm`: `WCTL UIO_DIR` matches `pin_modes.i2s_rx` (`0xF0`, after preloading `UIO_OUT` with `0x00`, with no `WCTL UIO_OD`), every `OUT UIO_OUT` writes either `0x00` or one of the four one-hot push-pull byte strobes in `(L_HI_STB, L_LO_STB, R_HI_STB, R_LO_STB)` order, and at least four `OUT UO_OUT` sites carry computed stereo sample bytes (added by #907) |
| `bench_i2s_rx` | the I2S receiver bench's `WS_PIN/WS_BIT`, `BCLK_PIN/BCLK_BIT`, `SD_PIN/SD_BIT` and `L_HI_STB_BIT, L_LO_STB_BIT, R_HI_STB_BIT, R_LO_STB_BIT` constants name the table's `i2s_rx` pins (added by #907) |
| `jtag_images` | in `jtag_probe.asm`: the preloaded setup registers hold `R0 = TMS` (`TCK=0, TDI=0, TMS=1`) and `R1 = TMS\|TDI\|TCK` (`UIO_DIR = 0x0B`), every `OUT UIO_OUT` uses only `TMS\|TDI\|TCK` bits (never `TDO` or `uio[7:4]`) and exercises all three outputs, `WCTL UIO_DIR` writes `TMS\|TDI\|TCK` after the initial `OUT UIO_OUT`, and `WCTL UIO_OD` never appears (post-DR 0028 addition, #859) |
| `jtag_sample` | each `IN Rx, UIO_IN` in `jtag_probe.asm` is immediately followed by `AND Rx, R0` with `R0` holding the `TDO` bit mask (`0x04`) (post-DR 0028 addition, #859) |
| `bench_jtag` | the JTAG bench's `TMS_BIT, TDI_BIT, TDO_BIT, TCK_BIT` constants name the table's `jtag` pins (post-DR 0028 addition, #859) |
| `eth_10bt_p_images` | in `eth_10bt_p.asm`: every `OUT` goes to the TD+ pin's port (`UO_OUT`) from `R0` or `R1` (the octet and its complement, the two registers the line alternates between), no pin is read, `WCTL PIN_UO_MASK` and `WCTL PIN_UIO_MASK` (DR 0027's per-engine pin masks, by name or by index) are each loaded with the table's `eth_10bt` `TD+` / `TD-` masks by their nearest `LDI`, and neither `UIO_DIR` nor `UIO_OD` is written (added by #949) |
| `eth_10bt_n_images` | in `eth_10bt_n.asm`: every `OUT` goes to the TD- pin's port (`UIO_OUT`) from `R0` or `R1`, no pin is read, and `WCTL UIO_OD` never appears; `UIO_DIR = 0x01`, written after the idle image, is `pin_modes.eth_10bt_n` and is checked by `runtime_pin_mode` (added by #949) |
| `bench_eth_10bt` | the 10BASE-T bench's `P_PIN, P_BIT` and `N_PIN, N_BIT` constants name the table's `eth_10bt` `TD+` and `TD-` pins (added by #949) |
| `onewire_device` | in `onewire_device.asm`: the 1-Wire DS18B20 responder shares the `onewire` profile (`DQ` open-drain on `uio[3]`, `UIO_OD = 0x08`) and touches zero `uo_out` pins (`OUT UO_OUT` is forbidden rather than required) (added by #904) |
| `bench_*` | the named module-level constants and capture specs of each bench (`TX_PIN/TX_BIT`, `CS_BIT…`, `MISO_PIN/MISO_BIT`, `SCL_PIN/SDA_PIN`, `DIN_PIN/DIN_BIT` (#141), `CLK_BIT/DATA_BIT` (#235), `SWCLK_BIT/SWDIO_BIT` (#452), `BCLK_PIN/BCLK_BIT`, `WS_PIN/WS_BIT`, `SD_PIN/SD_BIT` (#451); since issue #136 also `LINE_PIN`, `CAPTURE_SPECS`, the `i2c_board(dut, scl=SCL_BIT, sda=SDA_BIT)` wiring of the pad model, and every `pads.*` call naming a pad as `SCL_BIT`/`SDA_BIT`, in place of the removed `_RELEASED`, `_ACK_PULL`, `(sda_drive << N)` and `per_scl`/`per_sda`; since issue #155 the SPI bench's `CAPTURE_SPECS` port and bit for CS/SCLK/MOSI, `LINE_PIN`, the `spi_board(dut, cs=CS_BIT, sclk=SCLK_BIT, mosi=MOSI_BIT, miso=MISO_BIT)` wiring and its `pads.*` calls by named bit; since issue #488 the NEC IR RX bench's `RX_PIN/RX_BIT`), and `load_program`'s `ui_in` assignments |
| `top_load_wiring` / `top_uio_oe` / `top_port_passthrough` | `.mode_pin(ui_in[n])`, `.serial_in(ui_in[n])`, `assign uio_oe = …;`, whole-bus `.port_*` connections |
| `core_uio_out_reset` | the `port_uio_out <= 8'hXX;` reset literal |
| `isa_port_table` | `firmware/tools/asm.py` port codes 00/01/10/11 |
| `info_pinout` | the 24 `ui[n]` / `uo[n]` / `uio[n]` keys, their direction sections and generic labels |

Coverage was originally the tree as of this record: eleven committed
assembly files (`uart_tx`, `spi_mode0–3`, `i2c_fast`, `i2c_std` and the four
`*_sr`/`*_sr_poll` variants) plus `demo_roundtrip`, the generator, and four
benches. Because the checker fails on any uninventoried `firmware/asm/*.asm`,
the UART receive and low-baud programs of issue #91 (PR #96) were added
afterwards by #143 (see "UART receive" below). The checker runs in
`npm run lint`, so the next unregistered firmware file fails its PR.

### UART receive (added by #143)

`uart_rx.asm`, `uart_rx_115200.asm` and `uart_rx_9600.asm` sample RX on
`ui_in[1]` (since #178; it was `ui_in[0]`) and write the received byte to all of `uo_out`. The table records
that as the `uart_rx` phase (`RX` on `ui_in[1]`, a sampled role) and the
`uart_rx_result` phase (`RESULT[n]` on `uo_out[n]`), checked by the `uart_rx`
profile. `uart_tx_9600.asm` is the low-baud transmitter and uses the existing
`uart_tx` profile (TX on `uo_out[0]`). `uart_tx_115200.asm` (issue #281, the
115,200-class transmitter) is inventoried the same way.

RX shares no pin with the `PROG_SER` load pin any more. #143 recorded RX on
`ui_in[0]`, shared with `PROG_SER` (the two never overlapped in time: the
loader shifts the program in while `PROG_MODE` is high, and the RX programs
sampled only after the MODE drop). The UART boot program of DR 0013 uses RX
on `ui_in[1]` (Tiny Tapeout option B). #133's target plan put RX on
`ui_in[1]` too, and #178 made the move. `ui_in[0]` is `PROG_SER` in the load
phase only; the RX programs never read it, and the bench toggles it
mid-frame to prove that.

**Register consequence of the move (#178).** `R1` is the RX bit mask and the
program's constant: it is now 2, not 1. The same register is the sample-mark
value, the XOR mask and the delay-loop decrement, so those follow it: the
debug bits are `uio_out[1]` (sample mark) and `uio_out[2]` (frame-error
flag), the outer delay counts are doubled (decrement 2), and each data-bit
sample has six `SHF LEFT` plus a `NOP` where it had seven `SHF LEFT` (bit 1
needs six shifts to reach bit 7). Word count, total cycles and every `WAIT`
count are unchanged, so the sample instants are the same.

**Bench-debug writes to `uio_out`.** The RX programs also write `UIO_OUT`: a
sample mark on `uio_out[1]` and a frame-error flag on `uio_out[2]` (they were
`uio_out[0]` and `uio_out[1]` until #178 moved RX). These are
observability aids for the bench, **not** pin roles, and the table assigns no
`uart_rx` role on `uio`. They are still checked. The table's `bench_debug`
block declares the two bits, and the `uart_rx_debug` pattern requires every
`OUT UIO_OUT` in an RX program to be one of three shapes: a constant, a
countdown register that has reached zero, or the frame-error computation. The
only values allowed are `0x00`, the mark bit and the frame-error bit. The
received byte on `UIO_OUT` fails, and at least one `OUT` to the result port
must carry a computed value, so the byte cannot be rerouted off `uo_out`.

Since #178 the two debug bits sit on the SPI profile's MOSI (`uio[1]`) and
MISO/I2C-SCL (`uio[2]`) pins. That changes nothing below: a UART RX image writes no
pin-mode register, so neither pin is driven while it runs.

**These writes drive no pad (#154, resolved by DR 0012).** The top level is
[DR 0012](0012-control-space-and-runtime-pin-direction.md)'s pin-mode rule
since #135: `uio_oe = (uio_od & ~uio_out) | (~uio_od & uio_dir)` (since
[DR 0020](0020-open-drain-pad-data-tied-low.md), issue #244, the same rule is
built from the core's port-11 register `core_uio_out`, and an open-drain pin's
pad data is tied to 0). `UIO_OD` and
`UIO_DIR` both reset to `0x00`, so every `uio` pin is an input until a program
writes one of them. The three RX programs execute no `WCTL`, so their
`uio_out` values never reach a pad, whatever bits they hold.

#154 offered three ways to deal with these writes: remove them, move them, or
rely on the runtime mask. **This record takes the third.** The debug writes
stay, no firmware changes, and the cycle-exact RX timing in
`verification/test_firmware_uart_rx.py` is untouched.

The checker holds the condition. For each RX image it reports an unmet
prerequisite under `[implementation]` if the image also writes a pin-mode
register (`WCTL UIO_OD` or `WCTL UIO_DIR`, by name or as index `0x00` /
`0x01`). An RX image that gains such a write fails `--require-implemented`.
That is the general rule of #159, section 4: a program that writes `UIO_OUT`
for bench-debug reasons is harmless only while it executes no `WCTL`.

What this replaced: under DR 0008's fixed synthesis-time mask
(`uio_oe = 8'h81 & ~uio_out`), a 0 in `uio_out[0]` or `uio_out[7]` asserts the
pad low. Every debug write leaves bit 7 at 0, and leaves bit 0 at 0 except
during a sample mark, so a loaded RX image would have held `uio[7]` (SDA) low
for the whole run and `uio[0]` (SCL / SPI MISO) low except during each sample
mark. That mask was not built. If it is ever built in place of DR 0012's
registers, the debug writes must be removed or moved first; the checker still
reports them as an unmet prerequisite for that top-level shape.

### WS2812, row 13 (added by #141)

`ws2812.asm` is row 13's program (DR [0018](0018-row13-protocol-choice.md),
Proposed). It drives one WS2812 data line, `DIN`, on `uo_out[7]`, push-pull,
and reads no pin. The table records that as the `ws2812` phase (`DIN` on
`uo_out[7]`, a driven role), checked by the `ws2812` profile, and the bench's
`DIN_PIN, DIN_BIT` by the `bench_ws2812` profile. The other seven `uo_out`
bits stay 0 while it runs. The run-phase table above is not widened for this
phase: `uo_out[7]` is `unused` in every other phase, so the phase shares no
pin.

Why `uo_out[7]` and not `uo_out[0]`: the program uses one register, `0x80`,
both as the DIN-high pin image and as the mask that isolates bit 7 of the
byte being sent, which is the next bit out (most significant first). A pin
at bit 0 would need a second constant. Like every `uo_out` pin, `uo_out[7]`
carries the load-phase `PM_CRC` readout (DR 0013 layer 1) while a serial load
is in progress, so a strip on it sees CRC bits until `MODE` drops. The
program then holds DIN low for more than 280 µs before its first frame, which
a WS2812B treats as a reset.

### MIDI 1.0 (#444)

The two MIDI images reuse the UART pin roles because MIDI DIN carries an
idle-high 8N1 stream on the logic side of its current loop. Load one image
at a time.

| Image | Wire pin | Result and observability |
|---|---|---|
| `midi_tx.asm` | `uo_out[0]` TX to MIDI OUT | Idle high after the last byte |
| `midi_rx.asm` | `ui_in[1]` RX from MIDI IN | Status and two data bytes on `uo_out[7:0]`. The UART sample mark and frame error use the same internal `uio_out` bits as `uart_rx`. |

Both images leave the bidirectional pads as inputs. The
[firmware wiring table](../../firmware/README.md#midi-10-din) connects the
dedicated headers to an external optoisolated DIN interface.

### PS/2 device, row 13 stretch column (added by #235)

`ps2_device.asm` is the stretch column's program (DR [0018](0018-row13-protocol-choice.md),
dated note of 2026-10-11, Proposed). It is a PS/2 keyboard/mouse **device**: CLK
on `uio[2]` and DATA on `uio[3]`, both open-drain, the standard I2C Pmod row
with its pull-ups. The table records that as the `ps2` phase (`PS2_CLK`,
`PS2_DATA`, driven open-drain roles) and as a `ps2` entry in `pin_modes`
(`UIO_DIR` 0x00, `UIO_OD` 0x0C). The pins are the same two pads that carry SPI
`MISO`/`SCLK` and I2C `SCL`/`SDA` in other images, so their existing
`shared_pin_rationale` covers PS/2 too: one row carries one protocol and DR
0012 sets the mode per image. The bench's `CLK_BIT, DATA_BIT` constants are
checked by the `bench_ps2` profile. The program reads both lines and the
checker's `ps2_shifts` pattern holds each read's bit-isolation shifts to the
table; as with the other profiles, the bench grades what the program does on
the pads.

### 1-Wire master, multi-protocol extra credit (added by #447)

`onewire_master.asm` is the 1-Wire entry of the multi-protocol extra-credit
catalog (#443). It is a 1-Wire **bus master** for one DS18B20: a single
open-drain DQ line on `uio[3]` (the I2C Pmod's SDA position, the row that
carries pull-ups), with the external 4.7 kΩ pull-up the `firmware/README.md`
wiring table names. The table records that as the `onewire` phase (`DQ`, a
driven open-drain role) plus the `onewire_result` phase (`RESULT[n]` on all
of `uo_out`, the received-byte publication convention the I2C/SPI programs
use), and as an `onewire` entry in `pin_modes` (`UIO_DIR` 0x00, `UIO_OD`
0x08). `uio[3]`'s existing `shared_pin_rationale` covers 1-Wire the same way
it covers the other profiles: one row, one protocol, one image, DR 0012 sets
the mode. The `onewire_images` pattern holds every pin image the program
writes to 0 or the DQ mask, `onewire_in_mask` holds each DQ sample's mask to
the DQ bit, and the bench's `DQ_BIT` and pad-model calls are checked by the
`bench_onewire` profile. The bus itself -- every reset, presence and slot
timing -- is graded by the independent DS18B20 model
(`verification/reference_models/onewire.py`), not by these patterns.
### DMX512 transmitter, multi-protocol extra credit (added by #445)

`dmx512_tx.asm` is the DMX512 (USITT DMX512-A) universe transmitter (issue
#445, catalog #443). It drives one RS-485 send line through an external
3.3 V transceiver (a TI THVD1450 on a TX-only Pmod adapter, DE and /RE
tied high), `TX` on `uo_out[0]` — the same pad as the UART profiles' TX,
push-pull, and unused in every other phase. The table records that as the
`dmx512` phase (`TX` on `uo_out[0]`, a driven role), checked by the
`dmx512` profile (the same shape as `uart_tx`: the first `LDI R1, imm` is
the pin mask, every ALU-mask LDI is a pin mask, an `AND Rx, R1` isolation
site exists), and the bench's `TX_PIN, TX_BIT` by the `bench_dmx512`
profile. The program reads no pin and writes no pin-mode register, so
like the UART and WS2812 images it has no `pin_modes` entry.

### NEC infrared transmitter, multi-protocol extra credit (added by #448)

`nec_ir.asm` is the NEC infrared remote-control transmitter (issue #448,
catalog #443). It drives the 38 kHz-class carrier on `IR_TX` = `uo_out[7]`
through a transistor and series resistor to an IR LED — the same pad as
the WS2812 profile's DIN (one image runs at a time; the uo_out[7] choice
is deliberate: the carrier-high image and the bit-7 mask are one constant,
the `ws2812_din` trick). The receiving side is board wiring, not firmware
in this image: a 38 kHz demodulating receiver module's output (idle high,
active low) connects to `IR_RX` = `ui_in[4]`, recorded as the `nec_ir_rx`
phase (a sampled role) so the pin plan for the pair is stated once here.
The RX decode runs in the separate `nec_ir_rx.asm` image (#488); this TX
image reads no pin,
and the `nec_ir` profile (the `dmx512` shape: the first `LDI R1, imm` is
the carrier-high image, every ALU-mask LDI is a pin mask, an `AND Rx, R1`
isolation site exists) allows no IN port. The bench's `TX_PIN, TX_BIT` is
checked by the `bench_nec_ir` profile. Like its siblings the program
writes no pin-mode register, so no `pin_modes` entry.

### NEC infrared receiver, multi-protocol extra credit (added by #488)

`nec_ir_rx.asm` is the receiver half (issue #488, the follow-up #448
deferred to): it decodes the demodulating receiver module's envelope on
`IR_RX` = `ui_in[4]` — the `nec_ir_rx` phase's sampled role, first
exercised by a committed image — and publishes each valid frame on all of
`uo_out`, recorded as the `nec_ir_rx_result` phase (`RESULT[n]` on
`uo_out[n]`, the `uart_rx_result` precedent: the result bus is
time-multiplexed by firmware profile, push-pull in every phase, no
electrical conflict). The publication order is **address byte first,
command byte second**, a few cycles apart; the command stays on the bus
until the next valid frame. No flag bit is needed. A bad complement
(either pair), a repeat code, and a truncated or mid-frame-silence broken
frame write **nothing** — the frame is discarded at the complement check
or never reaches it — so a repeat leaves the previous result intact; the
issue chose this policy and the firmware implements it without a word of
slack being spent on a flag. The `nec_ir_rx` profile holds the image to
the table (the `LDI R1` mask, the `IN/AND` sample sites, a computed byte
reaching `nec_ir_rx_result`'s port, no other port touched) and the bench's
`RX_PIN, RX_BIT` by the `bench_nec_ir_rx` profile. The program writes no
pin-mode register, so like its siblings it has no `pin_modes` entry; the
139-word image stores samples in program-memory words 144 through 176 using
DR 0012's `PM_DATA_*`. Once full, it discards an overlong frame and waits
for an idle gap before accepting another leader; a leader-length mark seen
during the first-data-mark wait (`fe`, ≥ 100,152 cycles) re-enters leader
classification (`cle`) rather than being consumed as bit 0. Stepped on
`verification/reference_models/isa.py::Machine` from the `IN` observing
each mark end, bit 0 (`fe`, 0..8 cycles poll skew) samples at 40,783 cycles
and checks 1-space silence at 97,267 cycles; bits 1..31 and the 33rd
post-final-mark termination sample (`wh`, 0..2 cycles poll skew) sample at
40,781 cycles and check 1-space silence at 97,265 cycles (1.94530 ms at the
nominal 50 MHz), publishing the valid frame's address and command `OUT`s at
97,302 and 97,303 cycles (1.94604 / 1.94606 ms) because the 1-space silence
check doubles as frame termination. By contrast, `NecIrDecoder` latches a
complete frame inclusively at `FRAME_SILENCE_MIN_NS` = 4,500,000 ns × 0.90
= 4,050,000 ns (4.050 ms after the final carrier fall); the ~1.95–4.050 ms
window is an artifact of that counter reuse, and the bench drives ≥ 5.0 ms
inter-frame gaps (#569).

### SWD probe, multi-protocol extra credit (added by #452)

`swd_probe.asm` is the SWD debug **probe** (host) program (issue #452, DR
[0018](0018-row13-protocol-choice.md), dated note of 2026-11-19, Proposed):
SWCLK on `uio[2]` and SWDIO on `uio[3]`, the same two pads that carry SPI
`MISO`/`SCLK`, I2C `SCL`/`SDA` and PS/2 `CLK`/`DATA` in other images, so
their existing `shared_pin_rationale` covers SWD too. The table records the
`swd` phase (`SWCLK`, a driven push-pull role; `SWDIO`, a driven push-pull
role that is also sampled -- the probe releases it for the target's response
phases) and an `swd` entry in `pin_modes` (`UIO_DIR` 0x0C, `UIO_OD` 0x00):
the base mode drives both pads push-pull, and the program clears SWDIO's
`UIO_DIR` bit at each turnaround cycle and sets it back when it re-drives
(DR 0012's runtime pin direction, exercised in both directions by one
image). The bench's `SWCLK_BIT, SWDIO_BIT` constants are checked by the
`bench_swd` profile, the pin images by `swd_images`, and each response
sample's bit isolation by `swd_sample`. The board supplies a pull-up on
SWDIO, as ADIv5 requires, so the released line rests high.

### CAN 2.0A node, multi-protocol extra credit (added by #450)

`can_2a.asm` is the classic-CAN node (issue #450, multi-protocol extra
credit, catalog #443): CAN_TXD on `uo_out[0]` -- the pad the UART and
DMX512 transmitters also use, so its existing one-image-at-a-time
rationale covers CAN -- and CAN_RXD on `ui_in[0]`, the serial-load
PROG_SER pad during the load phase and the CAN transceiver's R output
during the run phase (the load phase ends before any protocol image
runs, so the two roles never coincide; both are recorded on the pin).
The table records the `can` phase (`CAN_TXD`, a driven push-pull role;
`CAN_RXD`, a sampled role). Both CAN lines sit on the dedicated ports, so
the image needs no pin-mode value for them -- but, unlike the DMX512 and
NEC images, it **does write `UIO_DIR`**, as scratch storage: the byte-
boundary dispatch walks it 0x05 down to 0x00, and it holds the ACK /
status flag and, briefly, a CRC byte (7 `WCTL UIO_DIR` sites; DR 0012's
register is the only spare 8-bit state on a 4-register ISA, the trick
DR 0013's boot loader also uses). The image writes neither `UIO_OD` nor
`UIO_OUT`, so `uio_od = 0`, `uio_out = 0` and `uio_oe = uio_dir`: every
set `UIO_DIR` bit drives that `uio` pad low -- `uio[0..2]` through every
transmitted frame (0x05..0x01), and any pad for about 480 cycles (~1.2 bit
times, `firmware/build/can_2a.cycles.txt` addresses 0xC7-0xD2) while the
non-zero CRC byte of a CRC-error frame is parked there (0x00 on a valid frame). Those pads carry the SPI / I2C / SWD roles
and the QSPI Pmod header, so nothing may be connected to the `uio` pads
while this image runs. The `pin_modes` schema holds one `uio_dir` value
per profile and cannot express a varying one, so `can` has no
`pin_modes` entry; this paragraph is the record, and `prof_can` pins the
write-site count and the setup value so the image cannot drift from it. The bench's `TX_PIN, TX_BIT` and `RX_BIT` constants
are checked by the `bench_can` profile, the pin images (every `OUT
UO_OUT` reads R1, the `RCTL LINE_OUT` pair register, or R3, the recessive
constant) by `can_images`, and each sample's bit isolation by
`can_sample`.

### Modbus RTU server, multi-protocol extra credit (added by #446)

`modbus_rtu.asm` is the Modbus RTU **server** program (issue #446): all
three line-side signals go through an external RS-485 transceiver, so the
pads carry the transceiver's digital sides -- `RX` is `ui_in[1]` (sampled,
idle high; the uart_rx profile's pad), `TX` is `uo_out[0]` (idle high on
the line while DE is low; the uart_tx and dmx512 profiles' pad) and `DE`
is `uo_out[1]`, the driver-enable wired to the transceiver's DE and /RE
together: high while this server transmits its response, low while it
listens. The table records the `modbus` phase with those three roles; all
three are push-pull or input roles on pads that already play those parts
in other images, and the image never writes `UIO_DIR` or `UIO_OD` (no
`pin_modes` entry: every `uio` pin stays an input). The bench's
`RX_BIT` and `TX_BIT, DE_BIT` constants are checked by the `bench_modbus`
profile, the RX mask's `LDI` and each sample's `IN`/`AND` site plus the
role-clean `uo_out` images (idle, driver-enable, stop, or the isolated TX
bit OR a driver image) by `modbus_images`.

### I2S transmitter, multi-protocol extra credit (added by #451)

*Amendment note, 2026-11-23 (the record's Status is unchanged).*
`i2s_tx.asm` is an I2S (Philips) controller that streams 16-bit stereo
samples to a DAC (issue #451, catalog #443). It drives three signals on
dedicated outputs and reads nothing: `SD` on `uo_out[7]` (the same pad as
the WS2812 profile's DIN and the NEC profile's IR_TX), `WS` on `uo_out[5]`
and `BCLK` on `uo_out[6]`, all push-pull, each unused in every other phase
but the `RESULT[n]` readout phases that already cover all of `uo_out`. The
table records that as the `i2s` phase (`BCLK`, `WS`, `SD`, driven roles),
checked by the `i2s` profile and the `i2s_images` pattern, and the bench's
`BCLK_PIN/BCLK_BIT`, `WS_PIN/WS_BIT`, `SD_PIN/SD_BIT` by the `bench_i2s`
profile. The program writes no pin-mode register (every pin is a dedicated
output), so like the UART, WS2812, DMX512 and NEC images it has **no**
`pin_modes` entry. The three pins are the upper three `uo_out` bits so that
SD, which is isolated from the shifted byte by one `AND` with 0x80, needs no
move into place; WS and BCLK are single-bit ORs.

## Checker behaviour

`scripts/check_protocol_pin_roles.py` (tests:
`scripts/test_check_protocol_pin_roles.py`) reports four separate results:

1. **schema** — 24 pins, no duplicates / unknown ports / out-of-range bits,
   consistent electrical roles, declared masks equal the derived masks,
   supported extraction patterns, complete inventory.
2. **metadata-capability** — `info.yaml` keys, directions, generic labels and
   load labels, plus the top-level `PROG_MODE`/`PROG_SER` wiring. A metadata
   description that names a concrete protocol role the table does not assign
   to that pin fails. Passing here says the metadata is a correct *generic
   capability* statement; it is not evidence of any protocol implementation.
3. **concrete-firmware-bench** — every assembly variant, the generator and
   the benches use the pins the table assigns. Mismatches name the file, line
   and pin. There is no allow-mismatch switch or wildcard. If an allocation
   in this table is changed to move a pin, this result **fails** until the
   follow-up firmware and bench edits land; that is the intended outcome.
4. **implementation** — proposed electrical roles not wired in the top level
   and unmet prerequisites. On the committed tree it lists nothing. The top
   level is DR 0012's pin-mode rule (#135), so an open-drain role is wired by
   the firmware image that uses it: each I2C image releases the lines and
   then sets `UIO_OD`, since #155 each SPI image writes its idle image
   and then sets `UIO_DIR`, and the PS/2 and 1-Wire images release DQ and
   set `UIO_OD` (#447). The UART receive programs' bench-debug writes to
   `UIO_OUT` are not listed, because those programs write no pin-mode
   register (see "UART receive" above). They would be listed if one did.

Default success means results 1–3 agree with this Proposed record, **not**
that silicon implements every electrical role. `--require-implemented` also
fails while result 4 lists anything. It passes today.

## Follow-up edits (separate issues after the keys accept this record)

None is made by this PR; the PR touches no RTL, firmware, `info.yaml` or
target-spec row.

1. **RTL** (`src/tt_um_2amlogic_protocol_emulator.v`, `rtl/protocol_core.v`):
   `assign uio_oe = 8'h00 | (8'h81 & ~uio_out)` per DR 0008, reset the
   open-drain bits of `port_uio_out` to 1, and model the mask in the I2C
   bench so the composed bus is silicon-true. Re-measure on the flow of record
   (DR 0002), flow-attributed. **Superseded:** DR 0012 (#135) landed a
   runtime mask instead of this assign, so this follow-up is not built. Its
   prerequisite, that the UART receive programs' debug writes to `UIO_OUT`
   be removed or moved, is closed by #154 without a firmware change (see
   "UART receive" above). It applies again only if this fixed assign is built.
2. **`info.yaml`** and the template `docs/info.md`: add the protocol-profile
   pin table and the pull-up statement; these are generic ISA labels today.
3. **Done by #155.** **When SPI moves** (#155, or the `MISO` fallback above): `firmware/asm/spi_mode0–3.asm`
   (`IN … UIO_IN` and the MISO mask), `verification/test_firmware_spi.py`
   (`MISO_PIN`/`MISO_BIT`, the `dut.uio_in` driver), `firmware_templates.py`
   if it embeds the SPI template, and this table.
4. **Done by #155.** **When I2C SCL/SDA move** (#155): `firmware/asm/i2c_*.asm`,
   `firmware/tools/gen_i2c_sr.py` (and regenerate the `*_sr` files),
   `verification/test_firmware_i2c.py` (`SCL_*`/`SDA_*`; since issue
   #136 these are the only place the I2C benches name the pins --
   `verification/test_firmware_i2c_sr.py` and the pad model
   `verification/uio_pads.py` take them from there).
5. **If UART TX moves**: `firmware/asm/uart_tx.asm`,
   `firmware/asm/uart_tx_9600.asm` and `verification/test_firmware_uart.py`.
   **UART RX has moved** to `ui_in[1]` (#178): `firmware/asm/uart_rx*.asm`
   (the `LDI R1` mask, which also sets the debug bits and the delay-loop
   step) and `verification/test_firmware_uart_rx.py` (its `set_rx` driver and
   mark / flag bits). A further RX move edits those same places.
6. **If load pins move**: the top-level `.mode_pin`/`.serial_in`,
   `verification/test_protocol_emulator.py::load_program`, `info.yaml`.

## Not decided here

- Ratification (this record is Proposed; no Status line is flipped).
- The RTL change, the pad wiring, and whether the demo board has pull-ups.
- Any target-spec row's target or state; row 5 and row 12 are not edited.
- The pin moves themselves. #133 proposes the target plan ("Target pin
  plan": UART RX to `ui_in[1]`, SPI and I2C onto the upper `uio` Pmod row),
  so *whether* the pins move is no longer open. *Making* the moves is #155,
  after #135. #155 moved SPI and I2C and #178 moved UART RX to `ui_in[1]`, so
  this record's tables now carry the target plan for all three protocols.

## 2026-10-10 (issue #218): load-phase readout roles

DR 0013 layer 1 (#137) puts the running `PM_CRC` on `uo_out` outside the run
phase, selected by `ui_in[1]`. The table now records both as load roles:
`ui_in[1]` is `CRC_BYTE_SEL` and `uo_out[7:0]` are `CRC_READOUT` (the schema's
`load_role` vocabulary gains the two names). Both are load-phase roles only;
in the run phase `ui_in[1]` is still UART RX and `uo_out` is still the core's
register, so no run-phase role moves. `scripts/check_protocol_pin_roles.py`
no longer special-cases the readout mux: it derives the requirement from the
table, so a table that declares `CRC_READOUT` demands the top's
`assign uo_out = run_phase ? <core net> : ...` mux selected by the
`CRC_BYTE_SEL` pin, and a table that declares none demands a direct connection.
`info.yaml` is a flow input and is not edited here; its labels stay generic.
No Status line is flipped.

## Cross-references

[DR 0001](0001-isa.md) (ISA, ports, timing), [DR 0004](0004-target-spec-ratification.md)
and [DR 0006](0006-two-key-ratification-never-ran.md) (ratification rules),
[DR 0008](0008-open-drain-uio-oe-wiring.md) (mechanism this record instantiates),
[DR 0012](0012-control-space-and-runtime-pin-direction.md) (runtime pin
direction the target plan needs), [DR 0013](0013-program-loading.md) (boot
UART on option B), issues #94 (this), #133 (target pin plan), #155 (the pin
moves), #135 (DR 0012 RTL), #75 (open-drain), #23 (firmware epic), #104 (I2C on the
real core; physical pad wiring explicitly out of scope there).

## Update of 2026-11-19 — DALI control device (#449)

The DALI image uses the upper bidirectional Pmod row. It preloads the idle
high level on `uio[0]` (TX) before enabling its push-pull driver. The isolated
interface returns the bus level on `uio[1]` (RX). The other six pins are
inputs. A valid backward frame publishes its byte on `uo_out[7:0]`.
The `dali_levels` inventory pattern checks the TX levels and RX bit extraction.
The `bench_dali` pattern checks the bench's TX and RX assignments.

## Update of 2026-12-11 — Low-Speed USB 1.1 transmitter (DR 0015 P1 + P2)

`usb_ls_tx.asm` drives a Low-Speed USB 1.1 differential pair on dedicated
push-pull outputs: `USB_DP` (`D+`) on `uo_out[0]` and `USB_DM` (`D-`) on
`uo_out[1]`. Under USB 1.1 §7.1.7.1 Low-Speed signaling, idle `J` is
`D- = 1, D+ = 0` (`0x02`), `K` is `D- = 0, D+ = 1` (`0x01`), and `SE0` is
`D- = 0, D+ = 0` (`0x00`). Because DR 0015's P2 `RCTL Rd, LINE_OUT` returns
`{6'b0, ~line_lvl, line_lvl}`, initializing `LINE_CFG = 0x65` (`line_lvl = 0`,
NRZI zero-toggles, 6-ones stuffing) aligns `LINE_OUT` directly with
`{USB_DM, USB_DP}` so one `OUT UO_OUT, R1` drives both lines with zero bit
swapping. Every `uio` pad stays an input (`UIO_DIR = UIO_OD = 0x00`), so
`usb_ls_tx` needs no `pin_modes` entry. The `usb_ls_images` and `bench_usb_ls`
patterns hold the firmware and cocotb bench to this assignment.

## Update of 2026-12-29 — Low-Speed USB 1.1 receive-only (DR 0035, #913)

The `usb_ls_rx` phase covers the four-engine receiver whose images sit beside
their bench in `verification/cocotb/usb_ls_rx/`. The host drives D+ on
`uio[0]` and D− on `uio[1]` (`RX_DP`, `RX_DM`: inputs, never driven). Engine 3
reports on `uo_out[7:0]` (`usb_ls_rx_result`), `RX_STATUS` on `uio[3]` and
`RX_STROBE` on `uio[4]`, so the report image writes `UIO_DIR = 0x18`
(`pin_modes.usb_ls_rx_report`) and `UIO_OD = 0`. Both report lines idle low,
`uio_out`'s reset value, so there is no idle image to write before the driver
is enabled; the checker requires the first `OUT UIO_OUT` to write 0 instead.
Engine 0 hands `uio[4:3]` and `uo_out` to Engine 3 (`usb_ls_rx_handoff`),
Engine 1 samples the pair (`usb_ls_rx_pair`), Engine 2 touches no pin
(`usb_ls_rx_nopins`), and the bench's `RX_*_BIT` constants are held to the
table (`bench_usb_ls_rx`). `uio[4]` is on DR 0030's bus row, so the phase is in
that map's `bus.standalone_phases`: no flash slot may carry these images.

## Post-DR 0028 update of 2026-12-24 — Philips I2S stereo receiver (#907)

*Post-freeze firmware addition on the ratified DR 0017 ISA (zero RTL, `src/`,
or `info.yaml` changes; this record's `Status: Ratified` header is unchanged).*
`i2s_rx.asm` (250 words, zero `HALT` instructions) receives 16-bit stereo
Philips I2S frames at `i2s_tx.asm`'s 16-cycle-per-BCLK, 32-BCLK-per-slot rate
with all three inputs placed on dedicated input port `UI_IN` so a single
1-cycle `IN` captures `RX_WS` (`ui_in[2]`, `0x04`), `RX_BCLK` (`ui_in[3]`,
`0x08`), and `RX_SD` (`ui_in[4]`, `0x10`) simultaneously while keeping
`uio[0..3]` free for 4-wire SPI flash and avoiding `ui_in[7]` (`PROG_MODE`),
`ui_in[6:5]` (boot straps), and `ui_in[0]` (`PROG_SER`). Recovered stereo bytes
are published in big-endian `(L_HI, L_LO, R_HI, R_LO)` order on `uo_out[7:0]`
(`i2s_rx_result` phase) one clock cycle ahead of 2-cycle active-high one-hot
push-pull strobes on `uio[4..7]` (`L_HI_STB = uio[4]`, `L_LO_STB = uio[5]`,
`R_HI_STB = uio[6]`, `R_LO_STB = uio[7]`; `pin_modes.i2s_rx` sets
`UIO_DIR = 0xF0`, `UIO_OD = 0x00` after preloading `UIO_OUT = 0x00`, so
`uio[4..7]` move to `"electrical_role": "runtime"` and stay inputs at reset and
in every profile that leaves `UIO_DIR[7:4] = 0`). The `i2s_rx_masks`,
`i2s_rx_strobes`, and `bench_i2s_rx` patterns hold `firmware/asm/i2s_rx.asm`
and `verification/test_firmware_i2s_rx.py` to this assignment.

## Update of 2026-12-24 — 1-Wire DS18B20 device responder (#904, post-DR 0028)

`firmware/asm/onewire_device.asm` (issue #904, split from #894, epic #888;
appended after DR 0028 ratification with the `Status:` header untouched) is
the 1-Wire DS18B20 temperature-sensor **device** peer for
`onewire_master.asm`. It speaks on the same single open-drain `DQ` line
(`uio[3]`, `onewire` phase, `pin_modes.onewire`: `UIO_DIR = 0x00`,
`UIO_OD = 0x08`, written after releasing `UIO_OUT = 0x08`) so two chips can
converse on one pulled-up wire and stopping the engine via DR 0027
`ENG_CTRL` or `rst_n` immediately clears `uio_od` and releases `DQ`
(`uio_oe = 0x00`). Unlike `onewire_master.asm`, the responder replies purely
on `DQ` and never writes `uo_out`; the `onewire_device` pattern holds
`onewire_device.asm` to `onewire_images` (`0x00` or `0x08` on `UIO_OUT`),
`onewire_in_mask` (`0x08` on `UIO_IN`), and zero `UO_OUT` accesses, while
`verification/test_firmware_onewire_device.py` is checked by `bench_onewire`.

## Update of 2026-12-24 — DMX512 receiver, post-DR 0028 addition (#906)

*Post-ratification note (2026-12-24, issue #906): this `dmx512_rx` firmware
profile is a post-[DR 0028](0028-second-two-key-ratification-act.md) addition
on the frozen DR 0017 ISA and was **not** part of DR 0028's 2026-12-12
ratification act. This record's `Status:` line above is unchanged.*

`dmx512_rx.asm` receives 250 kbaud 8N2 (`200` core cycles/bit) DMX512 packets
on `RX` = `ui_in[1]` — the same dedicated input pad used by `uart_rx`,
`midi_rx` and `modbus_rtu` (reusing the RS-485 transceiver's `R` output while
leaving `uio[0..3]` free for a 4-wire SPI flash module and avoiding
`ui_in[7]` `PROG_MODE`, `ui_in[6:5]` boot straps, `ui_in[3:2]` `BANK_ID`, and
`ui_in[0]` `PROG_SER`). While hunting from idle it qualifies a BREAK by requiring `250 x 12 = 3,000`
cycles nominal (`60.0 us` at 50 MHz: rejects `<= 2,988` cycles, accepts `>=
3,004` cycles — strictly above the `1,800`-cycle `0x00` data low and `<=
4,400`-cycle `88 us` E1.11 receiver limit), arms start-code detection within
`6` cycles of the BREAK rising edge (`<< 400`-cycle `8 us` minimum MAB),
rejects non-zero start codes, verifies both stop bits read high before
publishing each byte, and publishes channels `1..3` in slot order on
`uo_out[7:0]` (`dmx512_rx_result`), qualified by 2-cycle pre-settled data
setup and 2-cycle active-high one-hot push-pull strobes `CH1_STB` = `uio[5]`,
`CH2_STB` = `uio[6]`, `CH3_STB` = `uio[7]` (`pin_modes.dmx512_rx`:
`UIO_DIR = 0xE0`, `UIO_OD = 0x00`; `uio[4]` remains a pure input). After a low first stop, the receiver
discards the byte and polls RX for 200 consecutive low samples at 12-cycle
spacing. This fits within an 88 us BREAK even when it began at the slot start.
A sampled high returns the receiver to the 250-poll hunt. Stopping
the engine at any instant under DR 0027 (`WCTL ENG_CTRL`) or asserting chip
`rst_n = 0` clears `uio_oe` to `0x00` and `uo_out` to `0x00`. The
`dmx512_rx_mask`, `dmx512_rx_strobes` and `bench_dmx512_rx` patterns hold
`firmware/asm/dmx512_rx.asm` and `verification/test_firmware_dmx512_rx.py` to
this assignment.

## Update of 2026-12-24 — PS/2 host firmware (#903, post-DR 0028)

*Post-[DR 0028](0028-second-two-key-ratification-act.md) inventory addition
(this record's `Status:` line above is unchanged).* `ps2_host.asm` implements
the PS/2 host counterpart to `ps2_device.asm` on the same two open-drain upper
Pmod pins as the ratified `ps2` phase: `PS2_CLK` on `uio[2]` (`0x04`) and
`PS2_DATA` on `uio[3]` (`0x08`), releasing both lines (`0x0C`) before writing
`WCTL UIO_OD, 0x0C` (`pin_modes.ps2`: `UIO_DIR = 0x00`, `UIO_OD = 0x0C`) and
publishing each verified echoed conversation byte (or `0xFE` retry marker) on
`uo_out[7:0]`. No pin role, electrical role, or `pin_modes` entry changes. The
`ps2_host_images`, `ps2_host_shifts`, and `bench_ps2`
(`verification/test_firmware_ps2_host.py`) inventory entries hold the host
firmware and its cocotb bench to the ratified `ps2` pin assignments.

## Update of 2026-12-24 — WS2812 receiver, post-DR 0028 addition (#905)

*Post-ratification note (2026-12-24, issue #905): this `ws2812_rx` firmware
profile is a post-[DR 0028](0028-second-two-key-ratification-act.md) addition
on the frozen DR 0017 ISA and was **not** part of DR 0028's 2026-12-12
ratification act. This record's `Status:` line above is unchanged.*

`ws2812_rx.asm` receives single-wire WS2812 / WS2812B LED data (idle low) on
`RX` = `ui_in[1]` — the same dedicated input pad used by `uart_rx`, `midi_rx`
and `modbus_rtu`, leaving `uio[0..3]` free for a 4-wire SPI flash module,
avoiding `ui_in[7]` (`PROG_MODE`), `ui_in[6:5]` (boot straps), `ui_in[3:2]`
(`MODE=1` `BANK_ID`) and `ui_in[0]` (`PROG_SER`), and guaranteeing the chip
can never drive the WS2812 wire during reset, boot, run or stop. After waiting
for a WS2812 reset/latch low (`> 50 us` nominal at 50 MHz), it samples the
first pixel's 24 bits (`G7..G0 R7..R0 B7..B0`, MSB-first) at a fixed `+28`-cycle
offset after the 3-cycle rising-edge-detecting `IN` (`560..620 ns`, strictly
separating `T0H <= 550 ns` from `T1H >= 650 ns`) and publishes `(G, R, B)` in
wire order on `uo_out[7:0]` (`ws2812_rx_result`), qualified by one-hot
push-pull strobes `G_STB` = `uio[5]`, `R_STB` = `uio[6]`, `B_STB` = `uio[7]`
(`pin_modes.ws2812_rx`: `UIO_DIR = 0xE0`, `UIO_OD = 0x00`; `uio[4]` remains a
pure input). Stopping the engine at any instant (DR 0027 `ENG_CTRL` /
`PIN_UIO_MASK` or chip `rst_n = 0`) clears `uio_oe` to `0x00`, and an unplugged
lane reading continuously low (`0`) or continuously high (`1`) publishes
nothing. The `ws2812_rx_mask`, `ws2812_rx_strobes` and `bench_ws2812_rx`
patterns hold `firmware/asm/ws2812_rx.asm` and
`verification/test_firmware_ws2812_rx.py` to this assignment.

## Update of 2026-12-24 — IEEE 1149.1 JTAG controller (#859)

*Post-DR 0028 addition: this dated update is appended after the 2026-12-12
DR 0028 ratification act and is **not** part of the DR 0028 ratification.
The `Status:` line at the top of this record is unchanged.*

`jtag_probe.asm` implements an IEEE 1149.1 JTAG controller (probe/host) on
the upper bidirectional Pmod row (`uio[3:0]`), matching the Digilent 6-pin
100-mil JTAG header and Digilent JTAG-HS2 cable silkscreen order (`Pins 1..6`):

| Pmod / JTAG-HS2 Pin | Pad | Signal | Direction (from controller ASIC) | Electrical role |
|---|---|---|---|---|
| Pin 1 | `uio[0]` | `TMS` | Output (`0x01`) | Push-pull (`UIO_DIR[0] = 1`) |
| Pin 2 | `uio[1]` | `TDI` | Output (`0x02`, drives target TAP `TDI` input) | Push-pull (`UIO_DIR[1] = 1`) |
| Pin 3 | `uio[2]` | `TDO` | Input (`0x04`, reads target TAP `TDO` output) | Input (`UIO_DIR[2] = 0`, `UIO_OD[2] = 0`) |
| Pin 4 | `uio[3]` | `TCK` | Output (`0x08`) | Push-pull (`UIO_DIR[3] = 1`) |
| Pin 5 | `GND` | `GND` | Common ground | Supply return |
| Pin 6 | `3V3` | `VCC` / `VDD` | 3.3 V rail (`VREF` on JTAG-HS2) | Leave Pin 6 unconnected for self-powered targets; level-shift for non-3.3 V TAPs |

IEEE 1149.1 names `TDI` and `TDO` from the **target TAP's** perspective, so as
a controller/probe (the same role as a Digilent JTAG-HS2 cable) our chip
drives `TDI` on `uio[1]` (Pin 2) and samples `TDO` on `uio[2]` (Pin 3): Pins
1–5 wire 1-to-1 to a 3.3 V target board's 6-pin Digilent JTAG header, using
the same direction mask (`UIO_DIR = 0x0B`, `UIO_OD = 0x00`) as the standard
SPI Pmod upper row. `jtag_probe.asm` preloads `TCK = 0, TDI = 0, TMS = 1`
(`0x01`) before enabling `UIO_DIR = 0x0B`, never touches `UIO_OD`, samples
`TDO` in the `TCK`-low phase before each rising `TCK` edge, and streams each
masked `TDO` observation (`0x04` or `0x00`) onto `uo_out`. The `jtag_images`,
`jtag_sample`, and `bench_jtag` extraction patterns hold the firmware and
`verification/test_firmware_jtag.py` to this pin plan.

## Post-DR 0028 Amendment Note (2026-12-24, issue #944) — Engine 0 live UART host-command supervisor

*Amendment note, 2026-12-24 (the record's Status line above is unchanged).* `host_supervisor.asm` runs continuously on Engine 0 (`0` `HALT` instructions, 248 words) under [DR 0027](0027-multi-engine-8x4-architecture.md) to stop, hot-load (`SEC_PM_LO`), re-mask (`PIN_UO_MASK` / `PIN_UIO_MASK`), message (`MBOX_DATA` / `MBOX_STATUS`), and restart secondary Engines `1..3` during run phase without pulsing `rst_n`. Its two-wire stop-and-wait host link uses Tiny Tapeout USB-UART Option B ([DR 0013](0013-program-loading.md), [DR 0030](0030-pin-architecture.md)): `RX` on `ui_in[1]` (8N1 LSB-first at 50 core cycles/bit) and `TX` on `uo_out[0]` (push-pull, idle high). Engine 0 writes neither `UIO_DIR` nor `UIO_OD` (`0x00`), so `host_supervisor` has no `pin_modes` entry, and on-chip `OP_SET_MASKS` rejects any request with `PIN_UO_MASK[0] == 1` (`NAK`) so Engine 0 never loses its `uo_out[0]` TX reply pin while `firmware/tools/host_link.py` tracks running siblings' masks on the host. A host that bypasses the helper can take pins from a running sibling and mute its outputs. The `host_supervisor_link` and `bench_host_supervisor` patterns hold the firmware and multi-engine cocotb bench to this assignment.

## Update of 2026-12-24 — 10BASE-T transmit images, DR 0029 item 1 (#949)

*Post-ratification note (2026-12-24, issue #949): this `eth_10bt` firmware
profile is a post-[DR 0028](0028-second-two-key-ratification-act.md) addition
on the frozen DR 0017 ISA and was **not** part of DR 0028's 2026-12-12
ratification act. This record's `Status:` line above is unchanged, and so is
DR [0029](0029-10base-t-transmit-in-firmware.md)'s (Proposed).*

DR 0029 item 1 ships 10BASE-T transmit as two images in lockstep, one per
engine: `eth_10bt_p.asm` has Engine 0 drive `TD+` and `eth_10bt_n.asm` has
Engine 1 drive `TD-`. The images move to `firmware/asm/` from
`verification/cocotb/multi_engine_eth_10bt/` once they have routed-netlist
runs (#877), and every file under `firmware/asm/` needs a profile here. The
table records that as the `eth_10bt` phase: `TD+` on `uo_out[0]`, a driven
push-pull role on the pad that the UART / DMX512 / Modbus transmitters, the
Low-Speed USB `USB_DP` and the CAN node also use, and `TD-` on `uio[0]`, a
driven push-pull role on the runtime pad that is SPI `CS` and DALI `TX` in
other images. Both pins' `shared_pin_rationale` covers the new phase the way
it covers the others: one image (here, one pair of images) runs at a time,
and DR 0012 sets the mode per image. No pin is read. The run-phase table
above is not widened for this phase.

The two images are held by two inventory profiles because they differ in
what they write to the pin-mode registers:

- `eth_10bt_p` (`eth_10bt_p_images`): the TD+ image drives a dedicated
  output, so it writes neither `UIO_DIR` nor `UIO_OD` and has no `pin_modes`
  entry. It does configure both engines' DR 0027 pin masks before it starts
  Engine 1: `WCTL PIN_UO_MASK` is the table's `TD+` mask and `WCTL
  PIN_UIO_MASK` the `TD-` mask (both `0x01`), each taken from its nearest
  `LDI`, by register name or by the index the assembler accepts.
- `eth_10bt_n` (`eth_10bt_n_images`): the TD- image drives a runtime pin, so
  it is an entry in `pin_modes`: `UIO_DIR` `0x01`, `UIO_OD` `0x00`. It
  writes its idle level to `UIO_OUT` first and then `UIO_DIR = 0x01`
  (uio[0] a push-pull output), as `runtime_pin_mode` requires, and
  `UIO_OD` never appears.

The bench's `P_PIN, P_BIT` and `N_PIN, N_BIT` are checked by the
`bench_eth_10bt` profile. The frame itself -- Manchester timing, the FCS,
TP_IDL and the lockstep of the pair -- is graded by the independent receiver
(`verification/reference_models/ethernet_10bt.py`), not by these patterns.


## Low-speed USB endpoint zero on the shared pair (#914)

In the `usb_ls_device` phase, the banked loader starts E0's control program,
the DR 0035 E1 line reader, E2's byte/line driver and E3's packet validator.
E0 assigns `uio[0]` (D+) and `uio[1]` (D−) to E2 and reads both for bus
reset. E1 samples the same pair. E2 preloads J, enables both push-pull
drivers for its reply, drives two SE0 bits and one J bit, then releases both
pins. Its drive/release `UIO_DIR` values are 0x03/0x00. `UIO_OD` resets
to zero. The model pulls D− up and D+ down when both drivers release.
E0 publishes configuration 0 or 1 on `uo_out[0]`. The serial loader's
`uo_out` CRC readback precedes this run phase.

## Update of 2027-01-01 — DALI control gear (#895)

*Post-DR 0028 inventory addition; the ratified `Status:` line above is
unchanged and no ratified pin assignment moves.*

`firmware/asm/dali_gear.asm` and `verification/test_firmware_dali_gear.py`
reuse the ratified `dali` and `dali_result` phases under the existing `dali`
and `bench_dali` profiles: `TX` push-pull on `uio[0]` (`UIO_DIR = 0x01`), `RX`
input on `uio[1]`, and the stored level on `uo_out[7:0]`. Stopping the gear's
engine returns `uio_oe` to `0x00`, so it never holds the shared bus low.
