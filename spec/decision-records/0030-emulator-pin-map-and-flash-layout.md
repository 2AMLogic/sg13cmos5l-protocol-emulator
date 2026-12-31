# 0030: Emulator Pin Map and Flash Layout — the Flash, the Unknown Bus and the Status Output at Once

Status: **Proposed 2026-12-24.** Not bound by the two-key (`RATIFY-KEY`)
mechanism (DR [`0006`](0006-two-key-ratification-never-ran.md)). It changes
no RTL, no ISA file and no byte of DR [`0010`](0010-protocol-pin-roles.md)'s
ratified table; it decides where the emulator of epic #862 puts its pins and
its images, and it is checked by `scripts/check_protocol_pin_roles.py`.
Date: 2026-12-24
Issues: #865 (phase 1 of epic #862); serves #866, #867, #868, #870, #872
and #876.

**Numbering note.** 0029 is reserved by open PR #861
(`0029-10base-t-transmit-in-firmware.md`), so this record is 0030.

## Context

Epic #862: plug the chip into a bus it knows nothing about; it listens,
names the protocol, loads the matching program into another engine and
starts answering, with no computer attached. DR 0027 gives the engines, the
pin masks and the loading path. What it does not give is a pin map in which
that is possible.

Today's pins do not allow it. DR 0013's flash boot reads the flash on
`uio[0..3]` (CS, MOSI, MISO, SCK), and DR 0010's SPI and I2C profiles use the
same four pins, so a chip that is reading its flash cannot also be that SPI
or I2C bus member. UART's receive pin (`ui_in[1]`) and CAN's (`ui_in[0]`)
differ, so one unknown wire cannot reach whichever of the two is loaded.
`CAN_TXD` is on `uo_out[0]`, which is always an output and reads 0 -- the
dominant level -- for the whole boot.

## Decision

### 1. The flash hardware this map assumes

A **plain four-wire SPI flash module**: one flash chip on a breakout with
CS, MOSI (SI), MISO (SO) and SCK brought out, on the standard SPI Pmod
pinout of the **upper** `uio` row (`uio[0]` = CS, `uio[1]` = MOSI, `uio[2]` =
MISO, `uio[3]` = SCK, DR 0013's pins, unchanged). Its `/WP` and `/HOLD`
inputs (the quad-mode pins SD2 and SD3) are pulled up on the module, or its
Quad Enable bit is set, as `docs/spi-flash-boot.md` already requires for a
read to work. #872's bench kit lists such a module.

**The QSPI flash/PSRAM Pmod ([mole99/qspi-pmod](https://github.com/mole99/qspi-pmod))
does not fit this map.** It takes all eight `uio` pins: SD2 and SD3 are on
`uio[4]` and `uio[5]`, and the two PSRAM chip selects on `uio[6]` and
`uio[7]` (DR 0013 finding F4). Those four pins are this map's bus. With that
Pmod fitted, a peer pulling `uio[6]` or `uio[7]` low could select a PSRAM,
which would then share the flash's MISO (`uio[2]`) during the boot, and
`uio[4]`/`uio[5]` are the flash's own quad-mode pins (inferred from the
Pmod's pinout, as `docs/spi-flash-boot.md` notes; not measured). So the emulator runs
with a four-wire module, and DR 0010's note of 2026-10-09 (issue #196, "one
device on the `uio` header at a time") keeps describing that Pmod. The boot
program is unchanged: it issues the same `0x03` READ to either part.

### 2. The pin map

| Pins | Role in the emulator | Why |
|---|---|---|
| `uio[0]`, `uio[1]`, `uio[2]`, `uio[3]` | **Flash**: CS, MOSI, MISO, SCK | DR 0013's boot pins (the boot program drives `uio[0]`, `uio[1]`, `uio[3]` with `UIO_DIR = 0x0B`). DR 0010's SPI roles, which the boot-free single-engine images keep. |
| `uio[4]`, `uio[5]`, `uio[6]`, `uio[7]` | **The unknown bus**: wires W0, W1, W2, W3 | The lower `uio` Pmod row. Inputs from reset; no engine drives one until Engine 0 gives it to the identified protocol's engine. DR 0010 gives these four pins no role, except in the stand-alone images of section 4a. |
| `uo_out[0]` | **Status output** | DR 0010's UART TX to the demo board's USB bridge (option B): the supervisor can name the protocol it heard with no extra wiring. Engine 0's at reset. |
| `uo_out[7:1]` | Engine 0's; unassigned | Always outputs (0 during a flash boot). The supervisor may hand bits to an engine it starts; this map does not. |
| `ui_in[7]` | MODE | Read at reset release. Never a bus pin. |
| `ui_in[6:5]` | Boot strap (`01` = flash boot) | Read by the boot program's first instruction. Never a bus pin. |
| `ui_in[4:2]` | Spare inputs | No role in DR 0010 or here (`ui_in[3:2]` select the bank of a `MODE = 1` serial load only). |
| `ui_in[1]`, `ui_in[0]` | DR 0010's UART RX and CAN_RXD | Kept for the single-engine images. `CRC_BYTE_SEL` and `PROG_SER` in a load phase. Not on the bus. |

The map is usable all at once: the flash is on `uio[3:0]`, the bus on
`uio[7:4]`, the status line on `uo_out[0]`, and the straps on DIP switches.
No pin has two of those roles.

### 3. The bus row, per protocol

The wires follow Tiny Tapeout's recommended **lower-row** Pmod pinouts, the
table DR 0010 quotes (SPI: CS, MOSI, MISO, SCK; UART: CTS, TXD, RXD, RTS;
I2C: INT, RESET, SCL, SDA), so an off-the-shelf Pmod of each kind plugs into
the lower row. CAN, DALI, Modbus, PS/2, 1-Wire and SWD are placed here for
the first time, in the same order.

| Wire | Pin | SPI | UART, MIDI | I2C | CAN | Modbus | DALI | PS/2 | 1-Wire | SWD |
|---|---|---|---|---|---|---|---|---|---|---|
| W0 | `uio[4]` | CS | (CTS) | (INT) | | DE | | | | |
| W1 | `uio[5]` | MOSI | TXD | (RESET) | TXD | TX | TX | | | |
| W2 | `uio[6]` | MISO | RXD | SCL | RXD | RX | RX | CLK | DQ | SWDIO |
| W3 | `uio[7]` | SCK | (RTS) | SDA | | | | DATA | | SWCLK |

Properties the checker holds:

- **W2 is the listen wire.** Every protocol on the row has a role on W2, and
  in each it is the wire the chip samples first (RXD, MISO, SCL, RXD, RX,
  RX, CLK, DQ, SWDIO). A classifier that watches one wire watches W2; the
  classifiers of #867 and #868 may read all four, since every engine sees
  `uio_in`.
- **One wire, one electrical mode per protocol image.** `UIO_DIR` and
  `UIO_OD` per phase, derived from the roles: UART TX `0x20`/`0x00`, CAN
  `0x20`/`0x00`, DALI `0x20`/`0x00`, Modbus `0x30`/`0x00`, SPI
  `0xB0`/`0x00`, SWD `0xC0`/`0x00`, I2C `0x00`/`0xC0`, PS/2 `0x00`/`0xC0`,
  1-Wire `0x00`/`0x40`. I2C's, PS/2's and 1-Wire's pins are open-drain, which
  only `uio` provides (the curator's note on #876).
- **No protocol output is on `uo_out`.** `uo_out` has no output enable and
  cannot be undriven; every line the chip may transmit on is a `uio` pin,
  which is an input until the image that owns it says otherwise.

### 4. The bus pins stay undriven until a protocol has been identified

This is a property of the map and of DR 0027's reset state, not of a
program, and the checker reads both:

1. Every bus wire is a `uio` pin (section 2), and DR 0010 gives it no
   protocol role outside the stand-alone phases of section 4a, whose images
   the emulator never loads. So no image the emulator runs drives it.
2. `uio_mask[1..3]` reset to `8'h00` and the crossbar ANDs each secondary
   engine's `UIO_DIR` and `UIO_OD` with its own mask, so Engines 1-3 cannot
   drive any pin -- the bus included -- until Engine 0 writes `PIN_UIO_MASK`.
3. Engine 0 owns every `uio` pin at reset, but `UIO_DIR` and `UIO_OD` reset
   to `8'h00` (DR 0012; `runtime_pin_mode` checks it), and the boot program
   releases its three pins again (`UIO_DIR = 0`) before it runs the image.
   `verification/test_boot_spi.py` already holds the boot to driving only
   `uio[0]`, `uio[1]` and `uio[3]`.

So from reset through the boot and through the whole listening phase,
`uio_oe[7:4]` is 0. What each wire shows then is the other side's business,
and the bench kit must provide it:

| Wire | Idle level while undriven | Kept by |
|---|---|---|
| W2 (RXD, MISO, SCL, RXD ...) | high for UART, 1-Wire, I2C; the peer's level otherwise | the peer, or a pull-up on the bench (#872) |
| W1 (TXD to a CAN transceiver's D input) | recessive (high) | the transceiver's TXD pull-up, internal or on the bench |
| W0 (SPI CS) | high (not selected) | a pull-up, since the pin floats until the image drives it |
| W2 and W3 for I2C and PS/2 | high | the bus's own pull-ups (DR 0010, "Pull-up requirement") |

The supervisor (#866) is bound by the map, not by a test here: it writes no
`PIN_UIO_MASK` / `PIN_UO_MASK` that names a bus wire, and starts no engine
that owns one, before the classifier's answer is in. The classifier image
itself must write neither `UIO_DIR` nor `UIO_OD` with a bus bit; when it is
inventoried in this record, the checker's pin-mode check holds it to
`0x00`/`0x00`.

**Note 2026-12-24 (issue #876).** The first bus-row variant is committed:
`firmware/asm/i2c_target.asm`, the I2C target, on SCL `uio[6]` and SDA
`uio[7]` with `UIO_DIR = 0x00` / `UIO_OD = 0xC0`. It is inventoried above
with `on: "i2c"` and its own profile, `i2c_target`: the controller recipe
looks for a START the target never raises, so the target's profile holds it
to the map's wires by its idle image, its open-drain mask and every pin
sample instead. The inventory above was empty until this entry.

### 4a. Stand-alone images may use the row (2026-12-24, issue #970)

Three single-engine receivers put their byte strobes on this row:
`ws2812_rx` on `uio[5..7]` (#905, merged), `dmx512_rx` on `uio[5..7]`
(#906, PR #956) and `i2s_rx` on `uio[4..7]` (#907, PR #947). They chose it
so that `uio[0..3]` stays free for the flash. As first written, this record
gave the row no DR 0010 role at all, and the two rules met on `main`.

**Decision: such an image keeps its pins, and is barred from the emulator.**
The map's `bus.standalone_phases` names each DR 0010 phase that may have a
role on the row, with the reason. The receiver phases are `ws2812_rx`,
`i2s_rx`, `dmx512_rx` and (issue #913, DR 0035) the four-engine
`usb_ls_rx`. The host-loaded `i2c_txn` and `swd_txn` phases
use `uio[7]` to strobe result bytes. Each entry lands with its firmware because
the checker refuses a phase DR 0010 does not have.

Section 4 still holds, because it is about what the emulator runs:

- The emulator loads only the images in the flash layout. The checker
  refuses a listed phase's image in **every** slot, the boot and classifier
  slots included, and a listed phase cannot also be a protocol of section 3.
- A listed role must be a DR 0012 `runtime` pin, so the pin is still an input
  from reset until a program writes `UIO_DIR`. The reset masks of point 2
  are unchanged.
- An unlisted phase with a role on the row fails, as before, and so does a
  listed phase that has no role there.

What this gives up: "no committed image drives the row" is now "no image the
emulator loads drives the row". **Do not run a listed image with an unknown
bus wired to the lower row**: its strobes are push-pull and would fight the
bus. That is a bench rule; the checker cannot see the wiring.

The alternative was to move the strobes to `uio[0..3]`. It was not taken: it
would change verified firmware and re-run its RTL and post-layout evidence,
and it would put push-pull outputs on the flash's own pins.

### 5. The flash layout

`firmware/flash_layout.json` (`mkflash.layout/1`) places the images;
`firmware/tools/mkflash.py --layout` builds the flash and `--check` verifies
one. The geometry is this record's, and the checker holds the tool's
constants to it.

| Slot | Address | Size | Content |
|---|---|---|---|
| 0, boot | 0 | 512 bytes | The supervisor (at most 255 words), in DR 0013's boot format: words 0..254, then word 255 = the CRC-16/XMODEM of words 0..254. The boot program reads exactly this. |
| 1, classifier | 1024 | 1024 bytes | An image slot (below). |
| 2.., one per protocol | 2048, 3072, ... | 1024 bytes | An image slot per protocol of section 3, in the order of the manifest. |

**An image slot** holds words 0..255, the image padded with `0x0000` (a NOP)
to the full 256 words of an engine's program memory, then **word 256 = the
CRC-16/XMODEM of words 0..255** (poly 0x1021, init 0, no reflection, no
final XOR, high byte of each word first), then `0xFFFF` to the end of the
slot. Bytes no slot covers are `0xFF`.

Why the CRC follows the image instead of sitting in word 255: an image of
256 words has no spare word, and two committed programs are 256 words
(`i2s_tx`, `swd_probe`), the classifier may need all of them (#862's risk
note), and a slot is larger than 512 bytes anyway.

The CRC is the one the hardware accumulates. `PM_CRC` is that same
CRC-16/XMODEM over every word committed to a program memory (DR 0012), so
for a slot the supervisor of #866 can check the same value twice:

- **as it reads**: DR 0015's CRC unit (`WCTL CRC_BYTE`, configured width 16,
  poly `0x1021`, not reflected) over the bytes from MISO, compared with
  word 256 -- a full 16-bit check of what the flash sent;
- **after it writes**: the target's `RCTL SEC_PM_LO` returns the low byte of
  the target's `PM_CRC` (DR 0027), which equals word 256's low byte when the
  target's accumulator started at 0. The high byte is not readable, which is
  why the first check is the one that decides.

`mkflash.py` refuses an image over 256 words and an image whose CRC is
`0x0000`: a flash that answers nothing reads as 256 zero words, which are
their own valid CRC, and the supervisor must be able to refuse that read.
`test_mkflash.py` covers the offsets, every CRC, a damaged image, CRC word
or boot image, the erased pending slot, and that the boot image at address 0
is still one `mkflash.py --check` (and so the boot program) accepts.

Slot 0 carries the committed Engine 0 supervisor (`firmware/build/supervisor.hex`,
#866); Slot 1 (the classifier) remains **pending** (#867 or #868). A pending
slot is built erased and names its issue; the tool refuses a pending marker
whose image is on the tree and an image that is not. The ten protocol slots carry today's committed images,
all of which are on DR 0010's pins (section 6); the checker reports each
slot as "needs a bus-row variant" until the variant lands and the manifest
names it.

### 6. Which existing programs need a variant, and whether the generators can produce them

The checker derives which images are on the row from the two tables
(`emulator-map` notes, and `--format json` under `emulator_map.variants`),
so that column cannot drift from the sources. As of this record: **every
committed protocol image that could join the bus needs a variant, and none
is committed.**

**What puts a protocol on the row is fit, not identifiability by
listening**: each of its lines has a wire of section 3 in the lower-row Pmod
order, so hardware of that kind can plug into the row. That does not say the
classifier can reach it. In the roles §3 gives the chip for `spi`, `i2c`,
`dali`, `onewire` and `swd`, the chip starts the traffic (SPI and I2C master,
DALI control device, 1-Wire master, SWD host); a peer that waits to be
addressed sends nothing on W2 while §4 keeps the bus undriven, so listening to
it alone identifies nothing. Those five have a place and a layout slot; how
one of them gets selected is not decided here.
Nor does this record establish that the other protocols on the row can be
identified by listening: no classifier has been run against any of them.

The table below separates two claims that an earlier draft folded into one
"Can it produce the row variant?" column:

1. **Assembles and passes the pin recipe**: changing pin literals in a
   scratch copy, assembling with `firmware/tools/asm.py`, and running
   `scripts/check_protocol_pin_roles.py`'s DR 0010 profile recipe on this
   map's wires (what an `on` inventory row does). That is a static check on
   port names, pin-mode `WCTL` writes, initial mask `LDI`s and immediate pin
   images; **it cannot see data-path errors** where a mask register doubles
   as a loop decrement or bit isolator, where a fixed shift count assumes
   today's bit index, or where unexecuted table control words are tested with
   the pin mask.
2. **Sends and receives correct data**: running a committed program on the
   RTL against its independent protocol reference model, with an evidence
   record. **No row claims this today**: nothing of the scratch tries was
   committed, and nothing ran on the RTL or against a protocol model.

| Protocol | Committed images (DR 0010 profile) | Today's pins | On the row | Produced by | Assembles and passes the pin recipe? | Sends and receives correct data? (data-path changes and cycle budget) |
|---|---|---|---|---|---|---|
| UART TX | `uart_tx`, `uart_tx_9600`, `uart_tx_115200`, `midi_tx` | `uo_out[0]` | W1 | hand-written; `gen_uart_nested.py` (three) | **Tried on `uart_tx.asm` only.** Changing `LDI R1, 1` to `0x20`, `OUT UO_OUT` to `OUT UIO_OUT`, and writing the idle image before `WCTL UIO_DIR, 0x20` assembles (36 words, two more) and passes the static `uart_tx` pin recipe on W1. `uart_tx_9600.asm`, `uart_tx_115200.asm` and `midi_tx.asm` were not tried; no generator takes a pin option today. | **No — no RTL bench or record**, and the `R1 = 0x20` literal swap breaks the data path. In `firmware/asm/uart_tx.asm`, `R1` is the output mask, idle/STOP level, bit isolator (`AND R2, R1`) and bit-loop decrement (`SUB R3, R1` from `8`): with `R1 = 0x20`, `R3 = 8 - 32n` never reaches `0 mod 256`, and iteration `n` drives payload bit `n + 5`. `firmware/asm/uart_tx_9600.asm`, `uart_tx_115200.asm` and `midi_tx.asm` (`firmware/tools/gen_uart_nested.py`) have the same `AND R2, R1` / `SUB R3, R1` nested-delay shape (plus `WCTL PM_ADDR, R1` for table address `1` in `midi_tx.asm`). **Cycle budget:** `uart_tx.asm` is **50 cycles/bit** (measured on the committed image); **50 cycles/bit (estimate)** on the row if `R1 = 1` is kept and `R2` is shifted left five times before `OUT UIO_OUT, R2` (5 cycles absorbed by `WAIT 43` -> `WAIT 38`, with separate `0x20` loads/adjustments for the idle/STOP `OUT`s and the START->D0 / D7->STOP pads outside the loop). Row cycle and word budgets for `uart_tx_115200` (committed: 434 cycles/bit, 177 words), `midi_tx` (1,600 cycles/bit, 108 words) and `uart_tx_9600` (5,208 cycles/bit, 177 words) are **not established here** (16 unrolled bit sites x 5 inline shifts would add 80 words to the 177-word programs unless restructured). |
| UART RX, MIDI RX | `uart_rx`, `uart_rx_9600`, `uart_rx_115200`, `midi_rx` | `ui_in[1]` | W2 | hand-written; `gen_uart_nested.py` (three) | **Tried on `uart_rx.asm` only.** Changing `LDI R1, 2` to `0x40`, `IN R2, UI_IN` to `UIO_IN`, and five of the six `SHF R2, LEFT` shifts to `NOP`s (one shift reaches bit 7; five `NOP`s keep the 7-cycle slot) assembles to the same 132 words and passes the static `uart_rx` pin recipe on W2, with `bench_debug` bits 6 and 7. `uart_rx_9600.asm`, `uart_rx_115200.asm` and `midi_rx.asm` were not tried. | **No — no RTL bench or record**, and `R1 = 0x40` breaks the three nested-delay receivers. `firmware/asm/uart_rx.asm` has no outer delay loop, but in `firmware/asm/uart_rx_9600.asm`, `uart_rx_115200.asm` and `midi_rx.asm` (`firmware/tools/gen_uart_nested.py` `delay()`), `R1 = 2` is also the delay-loop decrement (`SUB R3, R1`, or `SUB R2, R1` and `rearm: LDI R1, 2` in `midi_rx.asm`): with `0x40`, `LDI R3, 60` / `SUB R3, R1` (and the other doubled pass counts) never reaches `0 mod 256`, so those programs must decouple the delay decrement from the `0x40` RX mask. **Cycle budget:** not established here (committed: 50, 434, 1,600 and 5,208 cycles/bit; `uart_rx` row **estimate**: 50 cycles/bit with the five `NOP`s). |
| SPI | `spi_mode0`..`spi_mode3`, `spi_mode0_burst3` | `uio[0..3]` = the flash | W0..W3 | `gen_spi_modes.py` (four); hand-written (burst) | **Tried on `gen_spi_modes.py` (`spi_mode0`..`3`) only.** Setting `CS, MOSI, SCLK` (`LDI` immediates) to `0x10, 0x20, 0x80`, `UIO_DIR` to `0xB0`, and the MISO mask (two `LDI R1` sites) to `0x40` regenerates the four programs at the same 142 words and passes the static `spi` pin recipe on W0..W3. `spi_mode0_burst3.asm` was not tried; `gen_spi_modes.py` writes into `firmware/asm/` and takes only `--check`, so it lacks a row option and output path. | **No — no RTL bench or record**, and the literal swap corrupts the received byte in `spi_mode0`..`spi_mode3`'s functional burst. In `firmware/tools/gen_spi_modes.py`, the functional burst follows `AND R3, R1` with two `SHF R3, RIGHT` shifts to move MISO from `uio[2]` (bit 2) to bit 0 before `SHF R0, LEFT; OR R0, R3` and the `OUT UO_OUT, R0` echo; from W2 (`uio[6]`, bit 6) two right shifts leave the bit at **bit 4**, so the assembled and echoed byte is wrong (reaching bit 0 takes six right shifts — four more — unless the accumulation is restructured). `firmware/asm/spi_mode0_burst3.asm` and the `spi_mode0`..`3` ceiling bursts overwrite the `IN R3, UIO_IN` sample on the next instruction and echo nothing, so they have no received byte to corrupt. **Cycle budget:** ceiling bursts and `spi_mode0_burst3` are **4 cycles/bit** (measured on committed images; **4 cycles/bit estimate** on the row). Functional burst is **10 cycles/bit** (measured on committed images: two 5-cycle half-periods with every slot used); four more shifts added in line give **14 cycles/bit (estimate)** unless the loop is restructured. |
| I2C | `i2c_std`, `i2c_fast`, `i2c_std_sr`, `i2c_fast_sr`, `i2c_std_sr_poll`, `i2c_fast_sr_poll` | `uio[2]`, `uio[3]` = the flash | W2, W3 | hand-written (two); `gen_i2c_sr.py` (four) | **Tried on `gen_i2c_sr.py` (four `_sr*` images) only.** Setting `SDA_ALIGN = []` and changing SCL, SDA and the released image to `0x40`, `0x80`, `0xC0` regenerates the four `_sr*` programs 24 words shorter and passes the static `i2c_gen` pin recipe on W2, W3. The two hand-written write-only images (`i2c_std.asm`, `i2c_fast.asm`) were not tried. | **No — no RTL bench or record**, and the `SDA_ALIGN = []` edit alone leaves the `_sr` / `_sr_poll` read byte wrong. Transmit alignment drops four right shifts across all six images because SDA moves from bit 3 to bit 7 (where `R0`'s MSB already sits; `i2c_std.asm` and `i2c_fast.asm` have no read byte, only transmit shifts, `stop_from_addr` pacing and ACK masks). Separate from `SDA_ALIGN`, `i2c_rd_high` in `firmware/tools/gen_i2c_sr.py` (`firmware/asm/i2c_std_sr.asm` and siblings) runs three `SHF R2, RIGHT` shifts after `AND R2, R3` to move SDA bit 3 to bit 0; from `uio[7]` (bit 7) three right shifts leave the sampled bit in **bit 4**, corrupting the byte published on `UO_OUT` (reaching bit 0 takes seven right shifts — four more — or a restructured read shift). **Cycle budget:** not established on RTL here (committed clocks measured at 500 cycles Standard / 125 cycles Fast, `+ 2` on polled rises; **estimate**: unchanged phase lengths, since `gen_i2c_sr.py` resizes each phase's `WAIT` and `i2c_rd_high` has >= 41 cycles of `WAIT` slack in Fast-mode). |
| CAN | `can_2a` | `uo_out[0]`, `ui_in[0]` | W1, W2 | `gen_can_2a.py` | **No (not tried).** TXD is `RCTL LINE_OUT`'s bit 0, written straight to `UO_OUT`; on W1 it needs four shifts per bit window, and the image is 253 words. `UIO_DIR` is its scratch register (seven writes), which reaches every `uio` pin the engine owns. | **No — no RTL bench or record.** Needs a different program shape and another scratch register (left to #870). **Cycle budget:** not established here. |
| Modbus RTU | `modbus_rtu` | `ui_in[1]`, `uo_out[0]`, `uo_out[1]` | W2, W1, W0 | hand-written | **Not tried** (hand-written; no generator). | **No — no RTL bench or record.** Needs hand-written port, pin-mode (`UIO_DIR = 0x30`) and data-path edits of the same kind as UART's (RX on W2 decoupling `R1 = 2` where it doubles as RX mask and loop decrement; TX and DE shifted onto W1 and W0). **Cycle budget:** not established here (committed: 434 cycles/bit). |
| DALI | `dali_master` | `uio[0]`, `uio[1]` = the flash | W1, W2 | hand-written | **Not tried** (hand-written; no generator). | **No — no RTL bench or record.** Needs hand-written TX pin images (`UIO_DIR = 0x20` on W1) and RX mask/shift from W2, decoupling `R1 = 1` where it doubles as the TX-high image, shifted-RX isolator and countdown decrement. **Cycle budget:** not established here. |
| PS/2 | `ps2_device` | `uio[2]`, `uio[3]` = the flash | W2, W3 | hand-written | **Not tried** (hand-written; no generator). | **No — no RTL bench or record.** Needs hand-written CLK/DATA masks (`0x40`, `0x80`, `UIO_OD = 0xC0`), bit-alignment shifts for W2/W3, and moving the internal `0x40` receive-direction flag in `R1` (which today stays off the pads only because `UIO_OD = 0x0C` leaves bit 6 disabled). **Cycle budget:** not established here. |
| 1-Wire | `onewire_master` | `uio[3]` = the flash | W2 | hand-written | **Not tried** (hand-written; no generator). | **No — no RTL bench or record.** Needs hand-written DQ mask `0x40` (`UIO_OD = 0x40` on W2) and read-slot shift adjustment (one `SHF R3, LEFT` to bit 7 instead of four from `uio[3]`). **Cycle budget:** not established here. |
| SWD | `swd_probe` | `uio[2]`, `uio[3]` = the flash | W3, W2 | hand-written | **Tried on `swd_probe.asm`.** Moving SWDIO to W2 (`uio[6]`, `0x40`) and SWCLK to W3 (`uio[7]`, `0x80`, both `0xC0`), updating the image pair / masks (`0x40`, `0x80`, `0xC0`), and changing `1`-valued table words from `LDI R2, x` (`0x18xx`) to `JMP x` (`0xC0xx`, high-byte bit 6 set; the table is never executed) assembles in 256 of 256 words (no spare words) and passes the static `swd_probe` pin recipe on W3, W2 (`prof_swd` does not inspect the table). | **No — no RTL bench or record, and control-word handling in the scratch try is unchecked** (the scratch copy was neither kept nor simulated). In `firmware/asm/swd_probe.asm`, the same `AND R3, R0` mask tests not only transmitted bit words in `sw:`/`txq:` but also the table's `0x10xx` / `0x18xx` control words at `txn:` (`0x1008` next request vs `0x1800` table end), after `txq:` (`0x1002` ACK slots follow vs `0x1800` write complete), and after `ackl:` (`0x1821` 33-slot read vs `0x1021` 33-bit write). With `R0 = 0x40`, neither `0x10xx` nor `0x18xx` has bit 6 set as written today, so all six `0x18xx` control words (`LDI R2, 33` x 3 and `LDI R2, 0` x 3) must also become `JMP 33` / `JMP 0` (`0xC021` / `0xC000`) while `0x10xx` control words stay `LDI R0, xx` (and `uo_out` response samples report `0x40`/`0x00` rather than `0x08`/`0x00`). **Cycle budget:** not established on RTL here (**estimate**: unchanged 256 words and committed 4 / 9 / 5..8-cycle SWCLK phase widths). |

Not on the row, and not in the layout, because they have no wire in section
3's table: the output-only programs (`ws2812`, `i2s_tx`, `nec_ir`,
`dmx512_tx`, `usb_ls_tx`), `nec_ir_rx` (its receiver module is on
`ui_in[4]`), the stand-alone receivers of section 4a (`ws2812_rx`,
`dmx512_rx`), and `demo_roundtrip`.

A variant is a new committed file. In this record's `inventory` it carries
`on: "<protocol>"`, and the checker runs its DR 0010 profile recipe on the
map's wires: a `uart_rx` variant must sample W2 with the W2 mask, an `spi`
variant's idle image must be `CS | SCK` on W0 and W3, and so on. It is also
held to its phase's `pin_modes` above. Until the first variant lands the
inventory is empty.

**Acceptance rule for bus-row variants.** Passing `asm.py` and the checker's
static pin recipe (`on: "<protocol>"`) proves pin-role and pin-mode hygiene
only, not data-path correctness. A bus-row variant is accepted only when the
committed program is run on the RTL in a cocotb bench and graded by its
independent protocol reference model on a whole transmitted frame and —
wherever the program consumes received data (as opposed to discarding an
unextracted pin read like `spi_mode0_burst3` and the SPI ceiling bursts) —
on a received byte, with the pass recorded in an append-only evidence record.

**Note 2026-12-27 (issue #886, DR [`0034`](0034-protocol-switch-rejection.md)).**
The switching chain's second image pair, `firmware/asm/watch/supervisor_watch.asm`
and `firmware/asm/watch/classify_watch.asm`, lives in its own layout,
`firmware/flash_layout_watch.json`, and is **not in the inventory above**: this
record's `supervisor` profile has no role for a status byte on `uo_out` or a
sample of `W1`, and the checker that enforces it (`scripts/check_protocol_pin_roles.py`)
and DR 0010's table are pinned by evidence records, so the profile is a
follow-up (DR 0034 section 6). The pair is held to section 4 by its bench:
Engine 0 writes no pin mask the frozen loader does not, the classifier writes
neither `UIO_DIR` nor `UIO_OD`, the bus row stays undriven until an acceptance
and after a rejection, and Engine 0's one new output is the status byte on
`uo_out[7:0]` (section 2's Engine 0 bits; rejected `0x80`, accepted
`0x40 | code`).

### 7. DR 0010 is not changed

DR 0010 describes the single-engine images and stays ratified as written.
This record adds a second table for the emulator's images, in its own fence
(`json emulator-map`, below), and the checker reads both. What the checker
requires of the pair: the flash pins are DR 0010's SPI pins (so the boot
program and the SPI images agree on them), and the bus wires have no load
role, no protocol role and electrical role `input` in DR 0010, apart from the
stand-alone phases of section 4a.

## What is verified, and what is not

- `python3 scripts/check_protocol_pin_roles.py` reports a fifth result,
  `emulator-map`: the map's shape, its agreement with DR 0010, the boot
  program's flash pins, the top level's reset masks and crossbar, the layout
  manifest and the tool's constants. `scripts/test_check_protocol_pin_roles.py`
  has a mutation case for each.
- `python3 firmware/tools/test_mkflash.py` covers the layout.
- **The emulator was not simulated.** That the bus wires stay at
  `uio_oe = 0` through a flash boot follows from the RTL the checker reads
  and from `test_boot_spi.py`'s existing rule; no bench yet drives a
  four-wire bus and loads an engine from the flash. That bench is #866's,
  and its pins are this record's. (That bench hashes `mkflash.py`, so its
  record was re-minted for this change: PASS, 6/6, as before.)
- The host tries of section 6 ran generators and the assembler in a
  scratch directory and the checker's static pin recipe on the result, which
  does not exercise the data path (several of those literal-only edits break
  loop decrements or bit shifts; section 6). No variant is committed, and
  none ran on the RTL or against a protocol model: a bus-row variant is
  accepted only once a cocotb RTL bench grades it against its independent
  reference model on a whole transmitted frame and, where the program
  consumes received data, a received byte, and records the result.

## Not decided here

- How a protocol in which the chip starts the traffic (`spi`, `i2c`, `dali`,
  `onewire`, `swd`; section 6) is selected, since listening to a silent peer
  cannot identify it: #866 and the epic.
- Which engine runs the classifier (the epic says Engine 1) and which the
  protocol image (Engine 2): #866 and the epic.
- Whether the supervisor hands `uo_out` bits to a started engine.
- A UART image that both listens on W2 and answers on W1; the committed
  images do one each. #870 for CAN, the epic for UART.
- A 256-word image's slot is 1024 bytes, half of it unused; a header is not
  defined and not needed, since the supervisor always reads 256 words.

## Machine-readable table

The checker parses exactly the fenced block below (info string
`json emulator-map`). `protocols` maps each protocol to its phases of DR
0010's vocabulary and each phase's roles to a wire of `bus.wires`;
`pin_modes` declares the `UIO_DIR` / `UIO_OD` each phase's roles imply, which
the checker derives again. `layout` names the manifest and the tool and
states the geometry the tool's constants must match. `bench_debug` is DR
0010's block for the row: the `uio` bits a profile's bench-debug writes may
touch, each a bus wire's bit (only `uart_rx` has any). `inventory` lists the
emulator's own files: an entry with `on` is held to the map's wires for that
protocol by its DR 0010 profile's recipe, and to this block for its debug
writes.

```json emulator-map
{
  "schema": 1,
  "flash": {
    "pins": {"CS": "uio[0]", "MOSI": "uio[1]", "MISO": "uio[2]", "SCLK": "uio[3]"},
    "boot_rom": "firmware/asm/boot/boot_rom.asm"
  },
  "bus": {
    "wires": {"W0": "uio[4]", "W1": "uio[5]", "W2": "uio[6]", "W3": "uio[7]"},
    "listen_wire": "W2",
    "standalone_phases": {
      "i2c_txn": "Standalone host-loaded I2C image with RESULT_STB on uio[7]",
      "swd_txn": "Standalone host-loaded SWD image with RESULT_STB on uio[7]",
      "dmx512_rx": "CH1_STB, CH2_STB, CH3_STB on uio[5..7]; a stand-alone receiver, never in the flash layout (section 4a)",
      "ws2812_rx": "G_STB, R_STB, B_STB on uio[5..7]; a stand-alone receiver, never in the flash layout (section 4a)",
      "i2s_rx": "L_HI_STB, L_LO_STB, R_HI_STB, R_LO_STB on uio[4..7]; a stand-alone receiver, never in the flash layout (section 4a)",
      "usb_ls_rx": "RX_STROBE on uio[4]; a stand-alone four-engine receiver, never in the flash layout (DR 0035)"
    }
  },
  "status": {"pins": ["uo_out[0]"], "owner_engine": 0},
  "top": "src/tt_um_2amlogic_protocol_emulator.v",
  "protocols": {
    "uart": {"uart_tx": {"TX": "W1"}, "uart_rx": {"RX": "W2"}},
    "spi": {"spi_transfer": {"CS": "W0", "MOSI": "W1", "MISO": "W2", "SCLK": "W3"}},
    "i2c": {"i2c_transfer": {"SCL": "W2", "SDA": "W3"}},
    "ps2": {"ps2": {"PS2_CLK": "W2", "PS2_DATA": "W3"}},
    "dali": {"dali": {"TX": "W1", "RX": "W2"}},
    "onewire": {"onewire": {"DQ": "W2"}},
    "swd": {"swd": {"SWCLK": "W3", "SWDIO": "W2"}},
    "can": {"can": {"CAN_TXD": "W1", "CAN_RXD": "W2"}},
    "modbus": {"modbus": {"RX": "W2", "TX": "W1", "DE": "W0"}}
  },
  "pin_modes": {
    "uart_tx": {"uio_dir": "0x20", "uio_od": "0x00"},
    "uart_rx": {"uio_dir": "0x00", "uio_od": "0x00"},
    "spi_transfer": {"uio_dir": "0xB0", "uio_od": "0x00"},
    "i2c_transfer": {"uio_dir": "0x00", "uio_od": "0xC0"},
    "ps2": {"uio_dir": "0x00", "uio_od": "0xC0"},
    "dali": {"uio_dir": "0x20", "uio_od": "0x00"},
    "onewire": {"uio_dir": "0x00", "uio_od": "0x40"},
    "swd": {"uio_dir": "0xC0", "uio_od": "0x00"},
    "can": {"uio_dir": "0x20", "uio_od": "0x00"},
    "modbus": {"uio_dir": "0x30", "uio_od": "0x00"}
  },
  "layout": {
    "file": "firmware/flash_layout.json",
    "tool": "firmware/tools/mkflash.py",
    "schema": "mkflash.layout/1",
    "slot_bytes": 1024,
    "boot_bytes": 512,
    "image_words": 256,
    "crc_word": 256
  },
  "bench_debug": {"uart_rx": {"port": "uio", "bits": {"SAMPLE_MARK": 6, "FRAME_ERROR": 7}}},
  "inventory": [
    {"file": "firmware/asm/can_peer.asm", "profile": "can", "on": "can",
     "patterns": ["asm_ports", "can_images", "can_sample"]},
    {"file": "firmware/asm/can_sender.asm", "profile": "can", "on": "can",
     "patterns": ["asm_ports", "can_images", "can_sample"]},
    {"file": "firmware/asm/modbus_client.asm", "profile": "modbus", "on": "modbus",
     "patterns": ["asm_ports", "modbus_images"]},
    {"file": "firmware/asm/spi_device_mode0.asm", "profile": "spi", "on": "spi",
     "patterns": ["asm_ports", "spi_device_pins"]},
    {"file": "firmware/asm/spi_device_mode1.asm", "profile": "spi", "on": "spi",
     "patterns": ["asm_ports", "spi_device_pins"]},
    {"file": "firmware/asm/spi_device_mode2.asm", "profile": "spi", "on": "spi",
     "patterns": ["asm_ports", "spi_device_pins"]},
    {"file": "firmware/asm/spi_device_mode3.asm", "profile": "spi", "on": "spi",
     "patterns": ["asm_ports", "spi_device_pins"]},
    {"file": "verification/test_firmware_spi_device.py", "profile": "bench_spi", "on": "spi",
     "patterns": ["bench_spi_device"]},
    {"file": "firmware/asm/supervisor.asm", "profile": "supervisor", "patterns": ["asm_ports", "supervisor_flash_pins"]},
    {"file": "firmware/asm/edge_capture.asm", "profile": "recorder", "patterns": ["asm_ports"]},
    {"file": "firmware/asm/classify_rules.asm", "profile": "classifier", "patterns": ["asm_ports", "classifier_bus_listen"]},
    {"file": "firmware/asm/classify_learned.asm", "profile": "classifier", "patterns": ["asm_ports", "classifier_bus_listen"]},
    {"file": "firmware/asm/i2c_target.asm", "profile": "i2c_target", "on": "i2c",
     "patterns": ["asm_ports", "i2c_target_images", "i2c_target_masks"]}
  ]
}
```
