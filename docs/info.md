<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

Four programmable engines share the pins. Load UART on one engine, SPI
on another and record pin changes while both run. Each engine
has its own 1,024-word program memory. The engines can exchange bytes
through mailboxes or pass longer messages through two shared 1,024-word
buffers in S.6. Firmware determines the protocol.

The core (`rtl/protocol_core.v`) has four 8-bit registers `R0`–`R3`, a 2-bit
`{Z, C}` flag register, and 16 opcodes in a fixed 16-bit word
(`[15:12]` opcode, `[11:10]` `Rd`, `[9:8]` `Rs`/port, `[7:0]` `imm8`):
`NOP LDI MOV ADD SUB AND OR XOR SHF IN OUT WAIT JMP BZ BNZ HALT`. Pins are
four addressable 8-bit ports — `ui_in` and `uio_in` readable by `IN`,
`uo_out` and `uio_out` writable by `OUT`. The direction of each
bidirectional pin is set by firmware at run time, through the control
space below; after reset every one is an input.

**Control space.** See the [checked ISA reference](submission/architecture.md)
for the complete bit fields and timing rules. Two operand combinations that used to be no-ops address
control registers, with the register index in `imm8`: `WCTL k, Rs` (`OUT`
to port `00`) writes one and `RCTL Rd, k` (`IN` from port `10`) reads one.

| `k` | Name | Access | Cycles | Meaning |
|---|---|---|---|---|
| `0x00` | `UIO_DIR` | R/W | 1 | per-pin push-pull drive enable for `uio[n]` |
| `0x01` | `UIO_OD` | R/W | 1 | per-pin open-drain enable: drives low when `uio_out[n]` is 0, releases when 1; wins over `UIO_DIR` |
| `0x02` | `PM_ADDR` | R/W | 1 | program-memory word address |
| `0x03` | `PM_DATA_HI` | R/W | W 1, R 2 | W: latch the high byte. R: read the word at `PM_ADDR`, return its high byte, latch its low byte |
| `0x04` | `PM_DATA_LO` | R/W | W 2, R 1 | W: commit `{high latch, Rs}` at `PM_ADDR`, then `PM_ADDR` + 1. R: return the latched low byte, then `PM_ADDR` + 1 |
| `0x05` | `RUN` | W | 2 | jump: program counter ← `Rs` |
| `0x06`, `0x07` | `PM_CRC_LO`, `PM_CRC_HI` | R, W clears | 1 | CRC-16/XMODEM (poly `0x1021`, init 0) over every word committed to program memory, by the serial load or by `PM_DATA_LO`; high byte of each word first |
| `0x08` | `BOOT_STATUS` | R | 1 | bit 0: a serial load completed since reset. Bit 1: the instruction reading it was fetched from the boot ROM (so a loaded program always reads 0 there) |
| `0x09` | `HW_ID` | R | 1 | design revision byte, `0x01` |
| `0x10` | `CRC_CFG` | R/W | 1 | P1 configuration: bits 4:0 width − 1 (1 to 32 bits), bit 5 reflected (LSB first), bit 6 read-out inversion. A write rewinds the byte pointer |
| `0x11` | `CRC_POLY` | R/W | 1 | P1 polynomial, one byte per access at the byte pointer (byte 0 first), pointer + 1. Normal form for normal mode, bit-reversed for reflected mode |
| `0x12` | `CRC_STATE` | R/W | 1 | P1 register, one byte per access at the byte pointer, pointer + 1; reads mask to the width |
| `0x13` | `CRC_BIT` | W | 1 | one CRC/LFSR step with data bit `Rs[0]` |
| `0x14` | `CRC_BYTE` | W | **9** | eight steps with the bits of `Rs` (LSB first if reflected), 1 + 8 stall cycles |
| `0x15` | `CRC_NEXT` | R | 1 | the register, complemented if inversion is on, masked to the width, one byte at the pointer, pointer + 1 |
| `0x16` | `LINE_CFG` | R/W | 1 | P2 configuration: bits 1:0 NRZI (01 toggle on 0, 10 toggle on 1, else none), bits 3:2 stuffing (01 a 0 after N ones, 10 the complement after N equal bits), bits 6:4 N; bit 7 sets the line level. A write clears the run count |
| `0x17` | `LINE_PUT` | W | 1 | present data bit `Rs[0]`; on a stuff slot the stuff bit goes out instead and the data bit is not consumed |
| `0x18` | `LINE_OUT` | R | 1 | bit 0 the line level, bit 1 its complement (one `OUT` drives a differential pair) |
| `0x19` | `LINE_STUF` | R | 1 | bit 0: the last `LINE_PUT` was a stuff slot, so present the same bit again |
| `0x1A` | `ENG_CTRL` | R/W | 1 | Engine 0 selects a target and controls which other engines run |
| `0x1B`, `0x1C` | `PIN_UO_MASK`, `PIN_UIO_MASK` | R/W | 1 | Engine 0 assigns output pins to the target. Each engine reads its own masks |
| `0x1D` | `MBOX_DATA` | R/W | 1 | Send a byte or read the local inbox and clear its valid bit |
| `0x1E` | `MBOX_STATUS` | R/W | 1 | Set the destination, clear the local valid bit or read mailbox status |
| `0x1F` | `SEC_PM_LO` | R/W | 1 | Engine 0 commits a word to a stopped engine. A read returns the target's low CRC byte |
| `0x20` | `PM_PAGE` | R/W | 1 | Data page in bits 1:0. Bits 5:4 select the next `RUN` page on write and show the current page on read |
| `0x21` | `BUF_CFG` | R/W | 1 | Engine 0 selects a writer in bits 1:0 and a reader in bits 5:4 |
| `0x22`, `0x23` | `BUF_WLO`, `BUF_WHI` | R/W | 1 | Write pointer, low byte then high two bits |
| `0x24`, `0x25` | `BUF_RLO`, `BUF_RHI` | R/W | 1 | Read pointer, low byte then high two bits |
| `0x26`, `0x27` | `BUF_HI`, `BUF_LO` | R/W | 1 | Transfer high byte first. The writer commits or reader advances on the low byte |
| `0x28`, `0x29` | `CYC_LO`, `CYC_HI` | R | 1 | Bits 7:0 and 15:8 of the cycle count. Reading the low byte snapshots both upper bytes |
| `0x2A`, `0x2B` | `CAP_CFG`, `CAP_MASK` | R/W | 1 | Engine 0 selects capture mode, source and pins for buffer 1 |
| `0x2C`, `0x2D` | `WATCH_CFG`, `WATCH_MASK` | R/W | 1 | Arm or disarm the reply timer, read status and select reply pins |
| `0x2E`, `0x2F` | `WATCH_LO`, `WATCH_HI` | R/W | 1 | Write reload or read remaining count, low byte first |
| `0x31`–`0x37` | `BUF2_CFG` through `BUF2_LO` | R/W | 1 | Buffer 2 mirrors the controls at `0x21`–`0x27` |
| `0x38` | `CYC_TOP` | R | 1 | Bits 23:16 saved by reading `CYC_LO` |
| `0x39` | `MSG_COUNT` | R/W | 1 | Buffer 2 writer increments on write, modulo 256. Writing `BUF2_CFG` clears it |
| `0x3A`, `0x3B` | `CAP2_CFG`, `CAP2_MASK` | R/W | 1 | Engine 0 selects capture mode, source and pins for buffer 2 |

`0x10`–`0x19` implement DR 0015's protocol-neutral primitives, **P1**,
a CRC / LFSR step with a programmable polynomial, and **P2**, NRZI coding
with a bit-stuffing counter. Neither knows a frame; the firmware builds the
packet and uses them for the line coding and the CRC. They are checked
against the published CRC catalogue values (CRC-5/USB, CRC-16/USB, CRC-32,
CRC-8/MAXIM, CRC-15/CAN), a PRBS7 sequence, and an independent USB / HDLC /
CAN line decoder (`verification/test_primitives.py`).

Indices `0x0A`–`0x0F`, `0x30` and `0x3C`–`0xFF` are reserved. Writes do nothing
and reads return zero in one cycle. The assembler requires `--allow-reserved`
for these indices. At reset Engine 0 owns all pins and runs alone. Mailbox
destinations form a ring and the new page, buffer and counter registers
reset to zero. Control accesses leave both flags unchanged. `OUT` to port
`01` and `IN` from port `11` remain no-ops.

**Timing is the product, so it is fixed by construction.** Every instruction
retires in exactly one cycle, with two kinds of exception, both fixed by
the instruction word itself and never by a register or a pin: `WAIT imm8`
stalls `imm8 + 1` cycles, the three control accesses marked 2 in the
table above take exactly 2 (the program memory has one port, so a data
access to it stalls instruction fetch for one cycle, always), and
`WCTL CRC_BYTE` takes exactly 9. A conditional branch costs the
same one cycle taken or not taken. So the exact clock cycle of any pin read
or pin write is computable from the instruction stream alone, without
simulating anything. An `IN` samples its port on the edge that retires it;
an `OUT`'s value appears on the pin exactly one cycle later, from a
register rather than a combinational path.

Each engine's programs live in its own 1,024×16-bit SRAM macro, in four pages
of 256 words, and are loaded serially over two pins. A program stays inside
one page until it writes the next page to `PM_PAGE[5:4]` and then the
entry address to `RUN`. Bits `[1:0]` select the data page
([DR 0037](../spec/decision-records/0037-program-pages-shared-buffer-and-cycle-counter.md)).
The [S.6 extension](../spec/decision-records/0039-second-buffer-pin-change-capture-and-watch-timer.md)
gives each shared buffer one writer and one reader. The writer may be a
pin-change recorder. Read `CYC_LO`, `CYC_HI`, then `CYC_TOP` for one 24-bit
timestamp. The [programming guide](product/programming-guide.pdf) covers
buffer scheduling and the [architecture guide](submission/architecture.md#capturing-a-stream-while-another-engine-reads-it)
gives the record formats, overflow limits and reply timer settings.

Hold `ui_in[7]` (MODE) high across the release of `rst_n` to enter
**load phase**: each clock edge shifts one bit from `ui_in[0]`, MSB first,
and every 16th bit commits one word. Pins `ui_in[3:2]` select an engine.
Each engine starts at address zero and accepts at most 1,024 words.
Drop MODE to enter **run phase**, which resets the program counter to 0 and
begins executing. MODE is latched only at reset release, so a running
program cannot be reprogrammed out from under itself — re-entering load
phase needs a fresh `rst_n` pulse with MODE high.

**The load can be checked before anything runs**
(`spec/decision-records/0013-program-loading.md` layer 1, Proposed). For
as long as the design is in load phase, `uo_out` shows the running
`PM_CRC` of the words committed so far: its low byte while `ui_in[1]` is 0
and its high byte while `ui_in[1]` is 1. The host compares the two bytes
with its own CRC-16/XMODEM of the image and drops MODE only if they match;
the procedure is under "How to run a protocol". From the edge that takes
MODE low onward, `uo_out` is the program's port again and `ui_in[1]` is an
ordinary input. The readout changes nothing else about loading: the same
pins, the same edges, and a host that ignores `uo_out` loads exactly as
before. Pins `ui_in[6:4]` and `uio` are unused during serial load.

**With MODE low at reset the core does not run program memory. It runs a
boot ROM** (`spec/decision-records/0013-program-loading.md` layer 2,
Proposed). After a power-up or a reselect the SRAM holds nothing a host put
there, so the core fetches from a small on-chip ROM instead. The ROM is
synthesized logic, 232 words (DR 0013 proposed a cap of 128; the UART
load alone is 138 words and does not fit it, finding F4, so the cap is one
256-word page until the record decides), and its contents
are a program in this same instruction set
([`firmware/asm/boot/boot_rom.asm`](../firmware/asm/boot/boot_rom.asm));
`rtl/protocol_boot_rom.v` is generated from the committed image. The boot
program's first instruction reads two straps on `ui_in[6:5]`:

| `ui_in[6:5]` | Boot program | Today |
|---|---|---|
| `00` | UART load, up to 256 words in page 0 | implemented (issue #139) |
| `01` | SPI-flash boot: read 512 bytes from a QSPI Pmod flash, check, run | implemented |
| `10` | warm start checks only page 0 (255 words and a CRC) | implemented |
| `11` | reserved, behaves as `00` | implemented, as `00` |

Neither boot program is a stub. The SPI-flash
boot makes `uio[0]` (CS0), `uio[1]` (MOSI) and `uio[3]` (SCK) outputs and
reads `uio[2]` (MISO): the Tiny Tapeout QSPI Pmod's pinout. It reads 512
bytes from flash address 0 with the single-bit `0x03` command (SPI mode 0),
writes them to program memory, checks word 255 against the CRC of words
0-254 exactly as the warm start does (and refuses a signature of
`0x0000`), then releases every pin and runs the image from address 0 after
58,793 cycles, or halts with every pin an input. How to put an image on the
flash: [spi-flash-boot.md](spi-flash-boot.md). 

**UART load (strap `00`).** The demo board's USB-UART bridge, Tiny Tapeout
"option B": RX `ui_in[1]`, TX `uo_out[0]`, 8N1, 434 core cycles per bit (115,200
baud if the core clock is the 50 MHz of target-spec row 4, which is unconfirmed;
the cycle count is the claim). Send `0xA5`, `N-1` (N is 1 to 256), the
count's complement `~(N-1)` (that is, `0xFF - (N-1)`), `2N` image bytes with
the high byte of each word first, then the CRC-16/XMODEM of the image bytes
(high byte first; the CRC does not cover the first three bytes). The chip
checks the complement first: if it does not match it answers `0x15 00 00` at
once, while you are still sending, writes nothing, and waits for the next
`0xA5`, so read the reply as it arrives and, on `0x15`, finish or abandon the
frame and pulse `rst_n` before resending. Otherwise the chip writes the
words, checks its CRC against yours, and answers `0x06` plus its CRC (high
byte first) and runs the image from address 0, or answers `0x15` plus its CRC
and waits for the next `0xA5`. It never runs an image that failed. `python3 firmware/tools/loadseq.py IMAGE.hex --uart -o
FRAME` writes the frame. TX idles high from the first instruction of the
loader; no `uio` pin is driven, though `uio_out` reads `0xFF` while the loader
waits (it uses `UIO_DIR` as storage under a guard, DR 0013 finding F5). A
loader that has lost sync (a wrong length) reads stray bytes as a frame
whenever one is `0xA5`: pulse `rst_n`, or send non-zero filler until it answers
`0x15` (zero filler is read as a valid, longer image). A corrupted count
byte, or a corrupted complement, is rejected before anything is written
(every single-bit flip of either is in the RTL regression; DR 0013 finding
F8, resolved by issue #211). Not ruled out: a corruption that changes the
count and its complement consistently (at least two bit errors placed to
match) and also makes the CRC of the shorter or longer stream match. The loaded program starts
in the state a warm start leaves, with `PM_CRC` holding the image's CRC. In RTL
simulation the loader accepted hosts up to 5 % slow and 4 % fast
(`verification/records/boot-uart/`). 

The warm
start is for an `rst_n` pulse while the design stays selected. It runs
program memory from address 0 only if word 255 equals the CRC-16/XMODEM of
words 0–254 (high byte of each word first); otherwise it falls through to
the UART load. A passing warm start executes the image's first
instruction exactly 2,325 cycles after the boot program's own first
instruction, with `R0`–`R3`, `Z` and `C` at their reset values and
`BOOT_STATUS` reading `0x00`. Like the SPI-flash boot, the warm start
refuses a signature of `0x0000`: 256 zero words are their own valid CRC,
so an SRAM that powered up all-zero would otherwise pass (DR 0013, Finding
F1, closed by issue #168). The cost is the image whose real CRC is
`0x0000`, about 1 in 65,536: change one filler word and re-sign it, as
`firmware/tools/mkflash.py` already requires. Hold the straps steady for at least three
clocks after `rst_n` is released; the boot program samples them once.
Only a `WCTL RUN` leaves the ROM, and nothing re-enters it without a reset.

`HALT` idles the core until the next reset. See the root
[README](../README.md) for the target specification, and
`spec/decision-records/0001-isa.md` for the full opcode table and the
per-protocol cycle budgets. Note that DR 0001 and DR 0005 (the SRAM-macro
program memory) are both `Proposed`, not ratified.

## How to test

Load a program into Engine 0 over the serial load-phase pins, then watch
`uo_out`. The shortest self-contained one is three instructions:
`LDI R0, 0xA5`, `OUT UO_OUT, R0`, `HALT` — encoded `0x10A5`, `0xA200` and
`0xF000`. With `ena = 1`, `uio_in = 0x00`, `ui_in[7]` (`MODE`) high,
`ui_in[3:2] = 00` (selecting Engine 0's SRAM bank) and `ui_in[0] = 0`
(`ui_in = 0x80`), hold `rst_n` low for `10` clocks, then release `rst_n`:
clock `1` rising edge with `ui_in = 0x80` to latch `MODE` high (the first
post-reset edge latches `MODE` without shifting a bit), shift the `48` bits
MSB-first on `ui_in[0]` (`ui_in = 0x80 | bit`, keeping `ui_in[7] = 1` and
`ui_in[3:2] = 00`, one bit per clock), then drop `ui_in[7]` (`ui_in = 0x00`)
and clock `1` rising edge to enter run phase (`uo_out` switches from
load-phase `PM_CRC` back to `0x00`). `uo_out` reads `0xA5` `3` clocks later
(`1` fetch-ahead priming clock, `1` for `LDI`, `1` for `OUT`); `HALT` retires
on the next clock, so `uo_out` holds `0xA5` across `64` further clocks and
indefinitely until the next reset.

[`scripts/test_info_quickstart.py`](../scripts/test_info_quickstart.py) parses
and simulates that exact pin and clock-edge sequence on the 4-state RTL under
Icarus Verilog (and `test_run_entry_fetch_ahead_costs_exactly_one_cycle` in
[`verification/test_protocol_emulator.py`](../verification/test_protocol_emulator.py)
loads the same three words). Two committed cocotb regression benches use the
same serial load sequence over longer programs:

- `test/test.py` — the Tiny Tapeout template's own harness, run by the
  `test` and `gds` workflows (the latter also re-runs it against the
  post-synthesis gate-level netlist). It loads an 8-instruction program and
  checks the reset state, the one-cycle `OUT` latency, `WAIT 3`'s four
  cycles, an `IN`+`ADD` round trip through a pin, `HALT`, and that a mid-run
  MODE-high reprogram attempt does nothing. A second case exercises the
  control space from the pins: register reset values and readback, the
  `uio_oe` pin modes, a program written into memory by firmware and then
  run, and `PM_CRC` against Python's `binascii.crc_hqx`. A third exercises
  the boot ROM: MODE low with straps `00` leaves no `uio` pin driven and TX idle high, a signed image
  warm-starts on the predicted edge, and the same image with one flipped
  bit is never run. A fourth performs the load check described under "How
  to run a protocol": it reads the CRC from `uo_out` before dropping MODE,
  for a good load and for a load one clock edge short.
- `verification/test_protocol_emulator.py` — this program's own klt-driven
  bench (`klt functional-verification`), which exercises all 16 opcodes as
  loaded firmware and asserts each result on a *numbered* clock edge derived
  from the ISA's own cycle table, so a timing regression fails rather than
  merely shifting. See `verification/README.md`; the append-only evidence
  record is `verification/records/core-datapath/`.

## Protocols as firmware

The table pairs each top-level [assembly source](../firmware/asm) with its
[assembled image](../firmware/build). Multi-page programs are linked with
[`pages.py`](../firmware/tools/pages.py). The
[SWD target](../verification/records/firmware-swd-target/records/20261230-155018-3a79f60.md)
occupies 1,009 words across four pages. The
[on-chip classifier](../verification/records/classifier-chip-exam/records/20261229-231835-8777d4a.md)
splits the work across three engines. The
[UART replay](../verification/records/firmware-classifier-replay-uart/records/20261230-162548-7ca6295.md)
adds the fourth: it reads a UART message back from the shared buffer, from the
first byte, once the classifier has named the signal. Candidate
protocols beyond the built set — every seed protocol ranked by sourced
demand and fit — are cataloged in [`protocols.md`](protocols.md).

**Reading the table.** *Words* and *Total cycles* come from the assembler's
static report (`<image>.cycles.txt`). They count each instruction once.
*Rate* gives the cycle budget observed in RTL simulation for a pin event,
such as one bit. Multiply cycles by 20 ns at the default 50 MHz.
[Post-route timing](../verification/records/librelane-corner-timing/records/20261230-182115-be9d350.md)
covers the tile at three corners. Silicon rates remain unmeasured.

The table is mechanically checked against `firmware/asm/`,
`firmware/build/` and the cited paths by `scripts/check_datasheet.py`
(run in CI); a program added or removed without a row here fails the build.

<!-- firmware-images:begin -->
| Image | Protocol and mode | Rate (cycles, klt-flow RTL sim) | Words | Total cycles | Bench | Record |
|---|---|---|---|---|---|---|
| [`uart_tx`](../firmware/asm/uart_tx.asm) | UART TX, 8N1, frames 0x5A then 0xA5 | 50 per bit | 34 | 979 | [`test_firmware_uart.py`](../verification/test_firmware_uart.py) | [firmware-uart 20261230-155020-3a79f60](../verification/records/firmware-uart/records/20261230-155020-3a79f60.md) |
| [`uart_rx`](../firmware/asm/uart_rx.asm) | UART RX, 8N1 | 50 per bit | 132 | 488 | [`test_firmware_uart_rx.py`](../verification/test_firmware_uart_rx.py) | [firmware-uart-rx 20261230-155023-3a79f60](../verification/records/firmware-uart-rx/records/20261230-155023-3a79f60.md) |
| [`uart_rx_115200`](../firmware/asm/uart_rx_115200.asm) | UART RX, 8N1, 115200-baud class | 434 per bit | 168 | 3878 | [`test_firmware_uart_rx.py`](../verification/test_firmware_uart_rx.py) | [firmware-uart-rx 20261230-155023-3a79f60](../verification/records/firmware-uart-rx/records/20261230-155023-3a79f60.md) |
| [`uart_rx_9600`](../firmware/asm/uart_rx_9600.asm) | UART RX, 8N1, 9600-baud class (nested `WAIT`) | 5208 per bit | 168 | 2791 | [`test_firmware_uart_rx.py`](../verification/test_firmware_uart_rx.py) | [firmware-uart-rx 20261230-155023-3a79f60](../verification/records/firmware-uart-rx/records/20261230-155023-3a79f60.md) |
| [`uart_tx_115200`](../firmware/asm/uart_tx_115200.asm) | UART TX, 8N1, 115,200-class (one outer pass + `WAIT`), frames 0x5A then 0xA5 | 434 per bit | 177 | 8882 | [`test_firmware_uart_rx.py`](../verification/test_firmware_uart_rx.py) | [firmware-uart-rx 20261230-155023-3a79f60](../verification/records/firmware-uart-rx/records/20261230-155023-3a79f60.md) |
| [`uart_tx_9600`](../firmware/asm/uart_tx_9600.asm) | UART TX, 8N1, 9600-baud class (nested `WAIT`), frames 0x5A then 0xA5 | 5208 per bit | 177 | 6578 | [`test_firmware_uart_rx.py`](../verification/test_firmware_uart_rx.py) | [firmware-uart-rx 20261230-155023-3a79f60](../verification/records/firmware-uart-rx/records/20261230-155023-3a79f60.md) |
| [`uart_peer`](../firmware/asm/uart_peer.asm) | UART peer that holds a conversation (issue #885, part): on the DR 0030 bus row (RXD `uio[6]` = W2, TXD `uio[5]` = W1, `UIO_DIR = 0x20`), answers every clean 8N1 frame with the byte XOR 0x5A, forever; needs 500 cycles (one frame time) with no low level before it arms, at start and after every framing error | 50 per bit; first sample 73 cycles after the detecting `IN`; reply 35 cycles after the stop-bit sample | 92 | 669 | [`test_firmware_uart_peer.py`](../verification/test_firmware_uart_peer.py) | [firmware-uart-peer 20261230-155021-3a79f60](../verification/records/firmware-uart-peer/records/20261230-155021-3a79f60.md) |
| [`uart_sender`](../firmware/asm/uart_sender.asm) | The peer's other end (issue #885, part): sends 0x5A, then v + 1 after every right reply and v again after a failed one (no reply within 1000 cycles, a framing error, or the wrong byte), forever; a two-cycle pulse on `uo_out[1]` (good) or `uo_out[0]` (failed) is its own verdict | 50 per bit; reply timeout 1000 cycles (20 bit times) | 120 | 730 | [`test_firmware_uart_peer.py`](../verification/test_firmware_uart_peer.py) | [firmware-uart-peer 20261230-155021-3a79f60](../verification/records/firmware-uart-peer/records/20261230-155021-3a79f60.md) |
| [`midi_tx`](../firmware/asm/midi_tx.asm) | MIDI DIN TX, note-on, CC and note-off | 1600 per bit | 108 | 3424 | [`test_firmware_midi.py`](../verification/test_firmware_midi.py) | [MIDI timing 20261230-155000-3a79f60](../verification/records/firmware-midi/records/20261230-155000-3a79f60.md) |
| [`midi_rx`](../firmware/asm/midi_rx.asm) | MIDI DIN RX, channel monitor with running status | 1600 per bit | 218 | 2872 | [`test_firmware_midi.py`](../verification/test_firmware_midi.py) | [MIDI timing 20261230-155000-3a79f60](../verification/records/firmware-midi/records/20261230-155000-3a79f60.md) |
| [`spi_mode0`](../firmware/asm/spi_mode0.asm) | SPI controller, CPOL 0 / CPHA 0 | 4 per SCLK period (ceiling burst), 10 per bit (functional burst) | 142 | 202 | [`test_firmware_spi.py`](../verification/test_firmware_spi.py) | [firmware-spi 20261230-155011-3a79f60](../verification/records/firmware-spi/records/20261230-155011-3a79f60.md) |
| [`spi_mode1`](../firmware/asm/spi_mode1.asm) | SPI controller, CPOL 0 / CPHA 1 | 4 per SCLK period (ceiling burst), 10 per bit (functional burst) | 141 | 199 | [`test_firmware_spi.py`](../verification/test_firmware_spi.py), [`test_firmware_spi_miso_delay.py`](../verification/test_firmware_spi_miso_delay.py) | [firmware-spi 20261230-155010-3a79f60](../verification/records/firmware-spi/records/20261230-155010-3a79f60.md), [firmware-spi 20261230-155014-3a79f60](../verification/records/firmware-spi/records/20261230-155014-3a79f60.md) |
| [`spi_mode2`](../firmware/asm/spi_mode2.asm) | SPI controller, CPOL 1 / CPHA 0 | 4 per SCLK period (ceiling burst), 10 per bit (functional burst) | 142 | 202 | [`test_firmware_spi.py`](../verification/test_firmware_spi.py) | [firmware-spi 20261230-155011-3a79f60](../verification/records/firmware-spi/records/20261230-155011-3a79f60.md) |
| [`spi_mode3`](../firmware/asm/spi_mode3.asm) | SPI controller, CPOL 1 / CPHA 1 | 4 per SCLK period (ceiling burst), 10 per bit (functional burst) | 141 | 199 | [`test_firmware_spi.py`](../verification/test_firmware_spi.py), [`test_firmware_spi_miso_delay.py`](../verification/test_firmware_spi_miso_delay.py) | [firmware-spi 20261230-155010-3a79f60](../verification/records/firmware-spi/records/20261230-155010-3a79f60.md), [firmware-spi 20261230-155014-3a79f60](../verification/records/firmware-spi/records/20261230-155014-3a79f60.md) |
| [`spi_mode0_burst3`](../firmware/asm/spi_mode0_burst3.asm) | SPI controller, CPOL 0 / CPHA 0, three bytes under one CS | 4 per SCLK period across all 24 bits; inter-byte SCLK gap 2 cycles (= the half-period, 0 extra); MOSI stable 2 cycles (the half-period) before and after every sampling edge | 113 | 136 | [`test_firmware_spi_burst.py`](../verification/test_firmware_spi_burst.py) | [firmware-spi 20261230-155008-3a79f60](../verification/records/firmware-spi/records/20261230-155008-3a79f60.md) |
| [`spi_device_mode0`](../firmware/asm/spi_device_mode0.asm) | SPI device on the bus row (`uio[4]` CS, `uio[5]` MOSI, `uio[6]` MISO, `uio[7]` SCLK), CPOL 0 / CPHA 0, `reply = prev_mosi ^ 0x5A` (seed `0x5A` across CS windows), MISO tri-stated whenever CS is high (issue #893) | 34 per bit single-byte/CS (38 continuous multi-byte/CS) | 60 | 60 | [`test_firmware_spi_device.py`](../verification/test_firmware_spi_device.py) | [firmware-spi-device 20261230-155015-3a79f60](../verification/records/firmware-spi-device/records/20261230-155015-3a79f60.md) |
| [`spi_device_mode1`](../firmware/asm/spi_device_mode1.asm) | SPI device on the bus row (`uio[4]` CS, `uio[5]` MOSI, `uio[6]` MISO, `uio[7]` SCLK), CPOL 0 / CPHA 1, `reply = prev_mosi ^ 0x5A` (seed `0x5A` across CS windows), MISO tri-stated whenever CS is high (issue #893) | 34 per bit single-byte/CS (36 continuous multi-byte/CS) | 60 | 60 | [`test_firmware_spi_device.py`](../verification/test_firmware_spi_device.py) | [firmware-spi-device 20261230-155015-3a79f60](../verification/records/firmware-spi-device/records/20261230-155015-3a79f60.md) |
| [`spi_device_mode2`](../firmware/asm/spi_device_mode2.asm) | SPI device on the bus row (`uio[4]` CS, `uio[5]` MOSI, `uio[6]` MISO, `uio[7]` SCLK), CPOL 1 / CPHA 0, `reply = prev_mosi ^ 0x5A` (seed `0x5A` across CS windows), MISO tri-stated whenever CS is high (issue #893) | 34 per bit single-byte/CS (36 continuous multi-byte/CS) | 60 | 60 | [`test_firmware_spi_device.py`](../verification/test_firmware_spi_device.py) | [firmware-spi-device 20261230-155015-3a79f60](../verification/records/firmware-spi-device/records/20261230-155015-3a79f60.md) |
| [`spi_device_mode3`](../firmware/asm/spi_device_mode3.asm) | SPI device on the bus row (`uio[4]` CS, `uio[5]` MOSI, `uio[6]` MISO, `uio[7]` SCLK), CPOL 1 / CPHA 1, `reply = prev_mosi ^ 0x5A` (seed `0x5A` across CS windows), MISO tri-stated whenever CS is high (issue #893) | 34 per bit single-byte/CS (38 continuous multi-byte/CS) | 60 | 60 | [`test_firmware_spi_device.py`](../verification/test_firmware_spi_device.py) | [firmware-spi-device 20261230-155015-3a79f60](../verification/records/firmware-spi-device/records/20261230-155015-3a79f60.md) |
| [`i2c_fast`](../firmware/asm/i2c_fast.asm) | I2C controller, Fast-mode budget, write only | 135 per SCL clock (low 80 + high 55) | 245 | 3560 | [`test_firmware_i2c.py`](../verification/test_firmware_i2c.py), [`test_firmware_i2c_ack.py`](../verification/test_firmware_i2c_ack.py), [`test_i2c_fast_write_timing.py`](../verification/test_i2c_fast_write_timing.py) | [firmware-i2c 20270101-161532-31c84da](../verification/records/firmware-i2c/records/20270101-161532-31c84da.md) |
| [`i2c_std`](../firmware/asm/i2c_std.asm) | I2C controller, Standard-mode budget, write only | 500 per SCL clock (low 258 + high 242) | 245 | 10916 | [`test_firmware_i2c.py`](../verification/test_firmware_i2c.py), [`test_firmware_i2c_ack.py`](../verification/test_firmware_i2c_ack.py) | [firmware-i2c 20270101-161624-b209bf6](../verification/records/firmware-i2c/records/20270101-161624-b209bf6.md) |
| [`i2c_fast_sr`](../firmware/asm/i2c_fast_sr.asm) | I2C controller, Fast-mode budget, write + repeated START + read, no pin-dependent branch | 125 per SCL clock (low 70 + high 55) | 152 | 1879 | [`test_firmware_i2c_sr.py`](../verification/test_firmware_i2c_sr.py) | [firmware-i2c 20270101-161551-b209bf6](../verification/records/firmware-i2c/records/20270101-161551-b209bf6.md) |
| [`i2c_fast_sr_poll`](../firmware/asm/i2c_fast_sr_poll.asm) | as `i2c_fast_sr`, polls SCL (tolerates clock stretching) | 127 per SCL clock unstretched (low 70 + high 57) | 192 | 1899 | [`test_firmware_i2c_sr.py`](../verification/test_firmware_i2c_sr.py) | [firmware-i2c 20270101-161551-b209bf6](../verification/records/firmware-i2c/records/20270101-161551-b209bf6.md) |
| [`i2c_std_sr`](../firmware/asm/i2c_std_sr.asm) | I2C controller, Standard-mode budget, write + repeated START + read, no pin-dependent branch | 500 per SCL clock (low 258 + high 242) | 152 | 5885 | [`test_firmware_i2c_sr.py`](../verification/test_firmware_i2c_sr.py) | [firmware-i2c 20270101-161551-b209bf6](../verification/records/firmware-i2c/records/20270101-161551-b209bf6.md) |
| [`i2c_std_sr_poll`](../firmware/asm/i2c_std_sr_poll.asm) | as `i2c_std_sr`, polls SCL (tolerates clock stretching) | 502 per SCL clock unstretched (low 258 + high 244) | 192 | 5905 | [`test_firmware_i2c_sr.py`](../verification/test_firmware_i2c_sr.py) | [firmware-i2c 20270101-161551-b209bf6](../verification/records/firmware-i2c/records/20270101-161551-b209bf6.md) |
| [`i2c_target`](../firmware/asm/i2c_target.asm) | I2C **target** at address `0x50` on the DR 0030 bus row (SCL `uio[6]`, SDA `uio[7]`, open-drain): one register, read returns its complement, stretches SCL 513 cycles after a byte with bit 7 set | follows the controller clock; `target_stretch` 513 | 183 | 693 | [`test_firmware_i2c_target.py`](../verification/test_firmware_i2c_target.py) | [firmware-i2c-target 20270101-161702-b209bf6](../verification/records/firmware-i2c-target/records/20270101-161702-b209bf6.md) |
| [`ws2812`](../firmware/asm/ws2812.asm) | WS2812 / WS2812B LED data on `uo_out[7]`, GRB pixels from a table in program memory (target-spec row 13) | 63 per bit (T0H 20, T1H 40); reset 15,499 or more | 60 | 377 | [`test_firmware_ws2812.py`](../verification/test_firmware_ws2812.py) | [firmware-ws2812 20261230-155025-3a79f60](../verification/records/firmware-ws2812/records/20261230-155025-3a79f60.md) |
| [`ws2812_rx`](../firmware/asm/ws2812_rx.asm) | WS2812 / WS2812B single-wire **receiver** on `ui_in[1]` (idle low): `> 50 us` reset sync, pixel-0 24-bit GRB decode, `(G, R, B)` published on `uo_out[7:0]` with one-hot `G_STB`/`R_STB`/`B_STB` strobes on `uio[5..7]` (`UIO_DIR = 0xE0`), forever (post-DR 0028, issue #905) | bit sample +28 after 3-cycle rising-edge poll (560..620 ns inside 550..650 ns); reset poll 10 x 248 (~49.7 us) | 164 | 196 | [`test_firmware_ws2812_rx.py`](../verification/test_firmware_ws2812_rx.py) | [firmware-ws2812-rx 20261230-155026-3a79f60](../verification/records/firmware-ws2812-rx/records/20261230-155026-3a79f60.md) |
| [`dali_master`](../firmware/asm/dali_master.asm) | DALI control device, short address zero, direct arc and query with byte result | 20,823–20,837 per observed isolated half-bit | 230 | 3870 | [`test_firmware_dali.py`](../verification/test_firmware_dali.py) | [firmware-dali 20261230-162653-fff3f8f](../verification/records/firmware-dali/records/20261230-162653-fff3f8f.md) |
| [`dali_gear`](../firmware/asm/dali_gear.asm) | DALI control gear, short address zero: stores direct arc levels and answers `QUERY ACTUAL LEVEL` with the stored level; power-on level `0xFE` | 20,825–20,836 per reply half-bit; reply starts 312,865–312,882 after the last data bit (16-bit forward traffic only) | 248 | 3434 | [`test_firmware_dali_gear.py`](../verification/test_firmware_dali_gear.py) | [firmware-dali 20270102-051924-76b2eaf](../verification/records/firmware-dali/records/20270102-051924-76b2eaf.md) |
| [`ps2_device`](../firmware/asm/ps2_device.asm) | PS/2 keyboard/mouse device on `uio[2]` (CLK) and `uio[3]` (DATA), open-drain: sends 0xAA, ACKs and echoes host bytes, abandons a frame the host inhibits (target-spec row 13, stretch column) | clock low about 2,006 and high about 2,035..2,083 cycles; 50 us hold-off about 4,016 | 213 | 951 | [`test_firmware_ps2.py`](../verification/test_firmware_ps2.py) | [firmware-ps2 20261230-155006-3a79f60](../verification/records/firmware-ps2/records/20261230-155006-3a79f60.md) |
| [`ps2_host`](../firmware/asm/ps2_host.asm) | PS/2 keyboard/mouse host on `uio[2]` (CLK) and `uio[3]` (DATA), open-drain: `>= 100 us` CLK-low inhibit + RTS, sends a fresh non-`0xFE` byte each round, receives and verifies the device's echoed reply on `uo_out`, retries on `0xFE`/timeout (issue #903, epic #888) | 7,000-cycle inhibit + 1,000-cycle RTS (`160 us` total CLK low at 50 MHz); 64,000-cycle per-edge timeout | 235 | 1675 | [`test_firmware_ps2_host.py`](../verification/test_firmware_ps2_host.py) | [firmware-ps2-host 20261230-155007-3a79f60](../verification/records/firmware-ps2-host/records/20261230-155007-3a79f60.md) |
| [`dmx512_tx`](../firmware/asm/dmx512_tx.asm) | DMX512 (USITT DMX512-A) universe transmitter on `uo_out[0]` through an external RS-485 transceiver: BREAK, mark-after-break, 0x00 start code, then 512 channel slots, forever (multi-protocol extra credit, issue #445) | 200 per bit 8N2 (slot 2,200); BREAK 4,609; mark-after-break 605 | 90 | 7873 | [`test_firmware_dmx512.py`](../verification/test_firmware_dmx512.py) | [firmware-dmx512 20261230-154836-3a79f60](../verification/records/firmware-dmx512/records/20261230-154836-3a79f60.md) |
| [`dmx512_rx`](../firmware/asm/dmx512_rx.asm) | DMX512 (USITT DMX512-A / E1.11) **receiver** on `ui_in[1]` (the RS-485 transceiver's R output): idle BREAK hunt (~3,000 cycles nominal, rejects <= 2,988, accepts >= 3,004), fresh 2,400-cycle low poll after a failed first stop, MAB rising-edge arm within 6 cycles, `0x00` start-code & dual stop-bit verification, channels 1..3 published on `uo_out[7:0]` (`dmx512_rx_result`) with 2-cycle one-hot push-pull strobes on `uio[5..7]`, forever (post-DR 0028 addition, issue #906) | 200 per bit 8N2 (samples +99 start, +299..+1,699 data, +1,899 stop 1, +2,096 stop 2); BREAK poll 12 x 250 = 3,000 | 158 | 2840 | [`test_firmware_dmx512_rx.py`](../verification/test_firmware_dmx512_rx.py) | [firmware-dmx512-rx 20261230-154837-3a79f60](../verification/records/firmware-dmx512-rx/records/20261230-154837-3a79f60.md) |
| [`nec_ir`](../firmware/asm/nec_ir.asm) | NEC infrared remote transmitter on `uo_out[7]` through a transistor to an IR LED: 38 kHz-class carrier, leader, 32 pulse-distance bits from a one-word-per-bit table, final mark, 60 ms idle, forever; the receiver-module input `ui_in[4]` is board wiring (multi-protocol extra credit, issue #448; the RX decode is `nec_ir_rx` below) | carrier 1,316/period (439 high); leader 449,195 + 225,000; marks 28,075; spaces 28,125 / 84,375; idle 3,000,000 | 164 | 10941 | [`test_firmware_nec_ir.py`](../verification/test_firmware_nec_ir.py) | [firmware-nec-ir 20261230-155003-3a79f60](../verification/records/firmware-nec-ir/records/20261230-155003-3a79f60.md) |
| [`nec_ir_rx`](../firmware/asm/nec_ir_rx.asm) | NEC infrared remote **receiver** on `ui_in[4]` (the demodulating receiver module's envelope, idle high): leader/repeat classifier, 32 mid-space samples, on-frame complement checks; each valid frame publishes its address byte then command byte on `uo_out` (the `nec_ir_rx_result` phase), repeats / bad complements / truncated, leader-only or overlong frames write nothing (multi-protocol extra credit, issue #488) | leader-width probe 100,000 (hunt) / 100,152 (fe); frame/repeat split 125,000; bit sample 40,783 (fe) / 40,781 (wh) after observed mark end (decision interval 30,938..50,625); 1-space silence check 97,267 (fe) / 97,265 (wh) | 139 | 3301 | [`test_firmware_nec_ir_rx.py`](../verification/test_firmware_nec_ir_rx.py) | [firmware-nec-ir-rx 20261230-170039-2d8c8cd](../verification/records/firmware-nec-ir-rx/records/20261230-170039-2d8c8cd.md) |
| [`swd_probe`](../firmware/asm/swd_probe.asm) | SWD debug **probe** (host) on `uio[2]` (SWCLK) and `uio[3]` (SWDIO), push-pull with SWDIO released at each turnaround: line reset, 0xE79E switch, then IDCODE read, SELECT and TAR writes, the posted AP DRW read and the DP RDBUFF read of one AP memory word (table-driven; reported sample-by-sample on `uo_out`; multi-protocol extra credit, issues #452 and #500) | SWCLK high/low 1/3 (resets), 7/2 (switch, requests, write data), response high 1; 356 rising edges | 256 | 261 | [`test_firmware_swd.py`](../verification/test_firmware_swd.py) | [firmware-swd 20261230-155017-3a79f60](../verification/records/firmware-swd/records/20261230-155017-3a79f60.md) |
| [`modbus_rtu`](../firmware/asm/modbus_rtu.asm) | Modbus RTU server (slave 0x11, functions 0x03 and 0x06, two holding registers), 8N2, RX `ui_in[1]`, TX `uo_out[0]`, driver enable `uo_out[1]` through an external RS-485 transceiver (multi-protocol extra credit, issue #446) | 434 per bit (115,207-class baud at the unconfirmed 50 MHz) | 236 | 4540 | [`test_firmware_modbus.py`](../verification/test_firmware_modbus.py) | [firmware-modbus 20261230-155001-3a79f60](../verification/records/firmware-modbus/records/20261230-155001-3a79f60.md) |
| [`modbus_client`](../firmware/asm/modbus_client.asm) | Modbus RTU client on the bus row (writes holding register 0 of slave 0x11 with 0x06, reads it back with 0x03, resends until a good reply), 8N2, driver enable `uio[4]`, TX `uio[5]`, RX `uio[6]` through an external RS-485 transceiver (issue #893) | 434 per bit (115,207-class baud at the unconfirmed 50 MHz) | 215 | 4382 | [`test_firmware_modbus_client.py`](../verification/test_firmware_modbus_client.py) | [firmware-modbus-client 20261230-155002-3a79f60](../verification/records/firmware-modbus-client/records/20261230-155002-3a79f60.md) |
| [`can_2a`](../firmware/asm/can_2a.asm) | CAN 2.0A node on `uo_out[0]` (CAN_TXD) and `ui_in[0]` (CAN_RXD) through an external CAN transceiver: transmits a standard data frame (ID 0x5A5, DLC 3) with bitwise arbitration and retransmission, receives a DLC-3 frame with de-stuffing, the remainder-zero CRC-15 check and a conditional dominant ACK (multi-protocol extra credit, issue #450) | 400 per bit, sample point 300 (75%); SOF poll 11; idle detect 20 recessive bits | 253 | 8851 | [`test_firmware_can.py`](../verification/test_firmware_can.py) | [firmware-can 20261230-154833-3a79f60](../verification/records/firmware-can/records/20261230-154833-3a79f60.md); two copies on one bus, issue #871: [20261230-154831-3a79f60](../verification/records/firmware-can/records/20261230-154831-3a79f60.md) |
| [`can_peer`](../firmware/asm/can_peer.asm) | CAN 2.0A peer that holds a conversation (issue #885): on the DR 0030 bus row (`CAN_RXD` `uio[6]` = W2, `CAN_TXD` `uio[5]` = W1, `UIO_DIR = 0x20`), never transmits first, waits 4,800 consecutive recessive cycles (12 bit times) at start and after any stuff, CRC-15, CRC-delimiter, arbitration or missing-ACK fault, then receives each valid `REQ_ID = 0x321` (`DLC = 1`) frame, drives dominant ACK, and replies with `REP_ID = 0x322` (`DLC = 1`) carrying `(rx_byte + 1) & 0xFF`, forever | 400 per bit, sample point 300 (75%); idle gate 4,800 cycles (240 x 20-cycle polls) | 220 | 3154 | [`test_firmware_can_peer.py`](../verification/test_firmware_can_peer.py) | [firmware-can-peer 20270102-013042-d8de436](../verification/records/firmware-can-peer/records/20270102-013042-d8de436.md) |
| [`can_sender`](../firmware/asm/can_sender.asm) | The CAN peer's matching sender (issue #885): transmits `REQ_ID = 0x321` (`DLC = 1`) starting at `0xFE`, drives dominant ACK on valid `REP_ID = 0x322` replies, pulses `uo_out[1]` (good) and advances `v <- (v + 1) & 0xFF` on each verified reply, and pulses `uo_out[0]` (failed) and resends `v` after a 5,000-cycle reply timeout or a bad-CRC / wrong-byte reply, forever | 400 per bit, sample point 300 (75%); reply timeout 5,000 cycles (12.5 bit times) | 248 | 3196 | [`test_firmware_can_peer.py`](../verification/test_firmware_can_peer.py) | [firmware-can-peer 20270102-013042-d8de436](../verification/records/firmware-can-peer/records/20270102-013042-d8de436.md) |
| [`i2s_tx`](../firmware/asm/i2s_tx.asm) | I2S (Philips) stereo audio transmitter on `uo_out[6]` (BCLK), `uo_out[5]` (WS) and `uo_out[7]` (SD) to an external 3-wire I2S DAC (TI PCM5102A): 16-bit samples in 32-BCLK slots (64 BCLK/frame), one-BCLK WS-to-MSB delay, streaming a 16-frame table in program memory forever (multi-protocol extra credit, issue #451) | 16 per BCLK (8 low + 8 high); 512 per slot; 1,024 per frame | 256 | 306 | [`test_firmware_i2s.py`](../verification/test_firmware_i2s.py) | [firmware-i2s 20261230-154957-3a79f60](../verification/records/firmware-i2s/records/20261230-154957-3a79f60.md) |
| [`i2s_rx`](../firmware/asm/i2s_rx.asm) | I2S (Philips) stereo audio **receiver** on `ui_in[2]` (`RX_WS`), `ui_in[3]` (`RX_BCLK`) and `ui_in[4]` (`RX_SD`): mid-stream WS-edge synchronization, one-BCLK WS-to-MSB delay, 16-bit signed stereo recovery in 32-BCLK slots, publishing `(L_HI, L_LO, R_HI, R_LO)` on `uo_out[7:0]` (`i2s_rx_result`) with 1-cycle pre-setup and 2-cycle active-high one-hot push-pull byte strobes on `uio[4..7]`, forever (post-DR 0028, issue #907) | 16 per BCLK (8 low + 8 high; 35%–65% duty); 512 per slot; 1,024 per frame | 250 | 250 | [`test_firmware_i2s_rx.py`](../verification/test_firmware_i2s_rx.py) | [firmware-i2s-rx 20261230-154958-3a79f60](../verification/records/firmware-i2s-rx/records/20261230-154958-3a79f60.md) |
| [`onewire_master`](../firmware/asm/onewire_master.asm) | 1-Wire bus master on `uio[3]` (DQ, open-drain), one DS18B20: reset + presence, Read ROM and Read Scratchpad with the Dallas CRC-8 checked, Convert T polled, temperature + status published on `uo_out` (multi-protocol extra credit, issue #447) | reset low 24,002; write-1 low about 102, write-0 low about 3,077; read low about 99, sample about 449 after the fall; slot 3,019..3,332 fall to fall | 252 | 9356 | [`test_firmware_onewire.py`](../verification/test_firmware_onewire.py) | [firmware-onewire 20261230-155005-3a79f60](../verification/records/firmware-onewire/records/20261230-155005-3a79f60.md) |
| [`onewire_device`](../firmware/asm/onewire_device.asm) | 1-Wire DS18B20 temperature-sensor device on `uio[3]` (DQ, open-drain): endless loop (0 `HALT`), silent until >= 480 us reset low, presence pulse, Read ROM (`0x33`), Skip ROM + Convert T (`0x44`), and Skip ROM + Read Scratchpad (`0xBE`) with temperature advancing +0.3125 C per read and live DR 0015 P1 CRC-8/MAXIM (issue #904) | reset accept 23,976 (21-cycle poll); presence delay about 1,503, low 6,003; write sample about 1,505 after fall; read-0 hold about 1,259 | 239 | 1708 | [`test_firmware_onewire_device.py`](../verification/test_firmware_onewire_device.py) | [firmware-onewire 20261230-155004-3a79f60](../verification/records/firmware-onewire/records/20261230-155004-3a79f60.md) |
| [`usb_ls_tx`](../firmware/asm/usb_ls_tx.asm) | Low-Speed USB 1.1 transmitter on `uo_out[0]` (`USB_DP`, D+) and `uo_out[1]` (`USB_DM`, D-): `SETUP` token (ADDR `0x3F`, ENDP `0`, live P1 CRC-5 `0x0E`) + `DATA0` 8-byte `GET_DESCRIPTOR` payload (`80 06 FF 01 00 00 12 00`, live P1 CRC-16 `0xFBF4`) with P2 NRZI zero-toggles, live 6-ones bit stuffing, and 2-bit `SE0` EOPs (DR 0015 P1 + P2) | 33 per bit (+1.0101% vs 1.50 Mbit/s at the unconfirmed 50 MHz); EOP `SE0` 66; idle `J` 165 | 247 | 1352 | [`test_firmware_usb_ls.py`](../verification/test_firmware_usb_ls.py) | [firmware-usb-ls 20261230-155024-3a79f60](../verification/records/firmware-usb-ls/records/20261230-155024-3a79f60.md) |
| [`host_supervisor`](../firmware/asm/host_supervisor.asm) | Live Engine 0 UART host-command supervisor on `ui_in[1]` (RX) and `uo_out[0]` (TX): stop-and-wait 8N1 framed command link (`0xA5` sync, command/complement, DR 0015 P1 `CRC-16/XMODEM`, `ACK`/`NAK` reply) to stop/start, hot-load (`SEC_PM_LO`), re-mask (`PIN_UO_MASK`/`PIN_UIO_MASK`), and exchange mailbox bytes (`MBOX_DATA`/`MBOX_STATUS`) with secondary Engines 1..3 without reset (DR 0027, issue #944) | 50 per bit (1,000,000 baud at the unconfirmed 50 MHz) | 248 | 466 | [`test_firmware_host_supervisor.py`](../verification/test_firmware_host_supervisor.py) | [firmware-host-supervisor 20261230-154840-3a79f60](../verification/records/firmware-host-supervisor/records/20261230-154840-3a79f60.md) |
| [`eth_10bt_p`](../firmware/asm/eth_10bt_p.asm) | 10BASE-T transmit, `TD+` on `uo_out[0]` from Engine 0, in lockstep with `eth_10bt_n` on Engine 1: 10 Mbit/s Manchester frame (preamble, SFD, broadcast IPv4/UDP, live P1 CRC-32 FCS, TP_IDL), through an external magnetics interface; repeats about every 14 ms (DR 0029, Proposed) | 6 per bit, 3 per Manchester half-bit, at 60 MHz | 216 | 499 | [`test_multi_engine_eth_10bt.py`](../verification/test_multi_engine_eth_10bt.py) | [post-layout-sdf-regression 20261230-182242-be9d350](../verification/records/post-layout-sdf-regression/records/20261230-182242-be9d350.md) |
| [`eth_10bt_n`](../firmware/asm/eth_10bt_n.asm) | 10BASE-T transmit, `TD-` on `uio[0]` from Engine 1 (push-pull, `UIO_DIR = 0x01`): the complemented schedule of `eth_10bt_p` | 6 per bit, 3 per Manchester half-bit, at 60 MHz | 209 | 488 | [`test_multi_engine_eth_10bt.py`](../verification/test_multi_engine_eth_10bt.py) | [post-layout-sdf-regression 20261230-182242-be9d350](../verification/records/post-layout-sdf-regression/records/20261230-182242-be9d350.md) |
| [`supervisor`](../firmware/asm/supervisor.asm) | Engine 0 multi-engine SPI-flash runtime loader (DR 0027 / DR 0030, issue #866): bootstraps Slot 1 into Engine 1 (`PIN_UIO_MASK = 0x00`), polls mailbox `MBOX_STATUS` bit 7 / `MBOX_DATA` for `(target, slot)` commands, streams 256 words + word 256 CRC-16/XMODEM over SPI `0x03` READ on `uio[0..3]` into stopped target SRAM (`SEC_PM_LO`), refuses bad or `0x0000` CRCs with `uio_oe[7:4] == 0`, assigns `PIN_UIO_MASK = 0xF0` (`W0..W3`), and starts target (`ENG_CTRL`) | 52,495 core cycles mailbox send to target first instruction (SPI read 11 per bit) | 188 | 204 | [`test_firmware_supervisor.py`](../verification/test_firmware_supervisor.py) | [firmware-supervisor 20261230-155016-3a79f60](../verification/records/firmware-supervisor/records/20261230-155016-3a79f60.md) |
| [`classify_rules`](../firmware/asm/classify_rules.asm) | Engine 1 passive multi-protocol rules-based bus classifier (DR 0027 / DR 0030, issue #867): samples unknown traffic on `uio[7:4]` (`W0..W3`) with zero `UIO_DIR`/`UIO_OD`/`UIO_OUT` writes (`uio_oe[7:4] == 0`), classifies `uart` (`0x02`), `can` (`0x04`), `i2c` (`0x05`), `spi` (`0x06`), `ws2812` (`0x80`), or `unknown` (`0xC0`), posts verdict to Engine 0 via `MBOX_DATA` (mirrored on `UO_OUT`), and executes `HALT` (`1,400/1,400` exact `(answer, commit_ns)` match vs `classifier/rules.py`) | poll loop 11 (+4 glitch confirm); fastest verified: SPI 6.25/SCLK, CAN 50/bit, WS2812 62.5/bit, UART 108.5/bit, I2C 125/SCL | 236 | 243 | [`test_firmware_classify_rules.py`](../verification/test_firmware_classify_rules.py) | [firmware-classify-rules 20261230-163320-3715706](../verification/records/firmware-classify-rules/records/20261230-163320-3715706.md) |
| [`classify_learned`](../firmware/asm/classify_learned.asm) | Engine 1 passive learned unknown-bus classifier (DR 0030, issue #868): samples `uio[7:4]` (`W0..W3`, `uio_oe == 0x00`) into `PM[243..255]`, scores a 21-column packed ternary score table (`27` words = `54 B`), posts DR 0030 mailbox verdict byte (`0x02`/`0x04`/`0x05`/`0x06`/`0x80`/`0xC0`) to Engine 0, mirrors on `uo_out`, and `HALT`s | 14 per bit (NRZ burst capture); 7 per quiet poll | 243 | 250 | [`test_firmware_classify_learned.py`](../verification/test_firmware_classify_learned.py) | [firmware-classify-learned 20261230-163318-3715706](../verification/records/firmware-classify-learned/records/20261230-163318-3715706.md) |
| [`jtag_probe`](../firmware/asm/jtag_probe.asm) | IEEE 1149.1 JTAG controller (probe/host) on the Digilent 6-pin upper `uio` row (`TMS = uio[0]`, `TDI = uio[1]`, `TDO = uio[2]`, `TCK = uio[3]`; `UIO_DIR = 0x0B`): `Test-Logic-Reset` (5 `TMS=1` rises), 32-bit `IDCODE` read, 16-bit all-ones `BYPASS` IR load (`MAX_IR_LEN = 16`), and 9-bit `0x4B` `BYPASS` DR scan streamed onto `uo_out` (issue #859) | Peak navigation TCK 2 cycles (25 MHz at the assumed 50 MHz core clock). Steady IDCODE/IR and BYPASS DR scans take 9 and 17 cycles/TCK. TCK is high for 1 cycle. TDO is sampled 4..6 cycles after the fall and 4..10 before the rise (77 rising edges). | 128 | 128 | [`test_firmware_jtag.py`](../verification/test_firmware_jtag.py) | [firmware-jtag 20261230-154959-3a79f60](../verification/records/firmware-jtag/records/20261230-154959-3a79f60.md) |
| [`demo_roundtrip`](../firmware/asm/demo_roundtrip.asm) | none (assembler and load-phase round-trip coverage program) | n/a | 27 | 30 | [`test_firmware_roundtrip.py`](../verification/test_firmware_roundtrip.py) | [firmware-assembler-roundtrip 20261230-154828-3a79f60](../verification/records/firmware-assembler-roundtrip/records/20261230-154828-3a79f60.md) |
| [`edge_capture`](../firmware/asm/edge_capture.asm) | Timestamp changes on `UIO_IN` and log them in the shared buffer | 3 cycles between idle samples, 11 after a change | 12 | 12 | [`test_firmware_edge_capture.py`](../verification/test_firmware_edge_capture.py) | [firmware-edge-capture 20261229-232117-04528d4](../verification/records/firmware-edge-capture/records/20261229-232117-04528d4.md) |
<!-- firmware-images:end -->

### Host-supplied I2C and SWD transactions

[`host_txn.py`](../firmware/tools/host_txn.py) builds one image per request
from the [I2C](../firmware/templates/i2c_txn.asm) or
[SWD](../firmware/templates/swd_txn.asm) source template. Generated images are
RTL-tested and kept outside the committed firmware image inventory.

I2C uses SCL on `uio[2]` and SDA on `uio[3]`. It accepts static 7-bit addresses
`0x08`–`0x77` and supports 0–16 write bytes followed by 0–16 read bytes. SWD
uses SWCLK on `uio[2]` and SWDIO on `uio[3]` for a single word-aligned 32-bit
read or write. Run one protocol at a time.

Before the first SWD read or write, run `swd status` and then `swd connect`.
`status` clears old error flags and reads CTRL/STAT without writing the power
requests. Its decoder fails while a power acknowledgment is still high after
its request cleared; repeat `status` until it succeeds, because `connect`
must not request that power again before then (ARM IHI 0031G, B2.3.2). It also
fails while a debug reset request is set without its acknowledgment, because
`connect` clears that request and must not do so early (B2.4).
`connect` clears old error flags and requests debug and system power. Both
commands choose the ABORT mask from DPIDR.MIN, clearing STICKYCMP only on full
debug ports (B1.1). The connect decoder requires clear sticky flags, no debug
reset request, both power requests and acknowledgments, and normal transfer
controls (`ORUNDETECT`, `TRNMODE`, and `TRNCNT` all zero).
Run connect again while power-up is pending. Repeat status until it succeeds,
then run connect after a sticky error, a FAULT, power loss, an unexpected
reset request or transfer control, or a power acknowledgment still high
after its request cleared.
Power stays on between requests. Every SWD request
starts with a line reset and a DPIDR read, as ARM IHI 0031G
(B4.3.3) requires, and every read or write sets the access port to 32-bit
accesses. The upper bits of that setting depend on the target: the default,
`0x23000002`, is the usual value for a Cortex-M, and `--csw` replaces it.

```sh
python3 firmware/tools/host_txn.py i2c --address 0x50 --write 0x5a --read 1 --out /tmp/i2c-request.hex
python3 firmware/tools/host_txn.py swd status --out /tmp/swd-status.hex
python3 firmware/tools/host_txn.py swd connect --out /tmp/swd-connect.hex
python3 firmware/tools/host_txn.py swd read --address 0x20000004 --out /tmp/swd-request.hex
python3 firmware/tools/host_txn.py decode i2c --read 1 --bytes '01 b4 02 00'
```

Load the generated image through the serial load-phase interface. Each byte
of the reply appears on `uo_out[7:0]` with a rising strobe on `uio[7]`.
`0x01` precedes a data byte or SWD read bit, and `0x02` precedes the final
status byte. The decoder returns data only after a complete successful reply.
I2C waits for SCL to rise after a stretch. A peripheral holding SCL low
indefinitely leaves the reply incomplete. SWD reports a parity error
(`0x13`) on either the posted read or RDBUFF. A write requires an explicit
32-bit value, including for a write of zero, and succeeds only after a
following RDBUFF read is accepted; a WAIT there leaves it unconfirmed. I2C
reports `0x03` when a held-low line prevents the START or the STOP.
The [RTL bench](../verification/test_firmware_host_txn.py) checks the bus,
reply and image digests against the protocol models. The
[RTL evidence record](../verification/records/firmware-host-txn/records/20261230-154917-3a79f60.md)
lists the image digest and result of every request.

Notes, all from the cited records:

- UART: bit period exactly 50 cycles, 0.000 % drift against the 2 % bound
  (target-spec row 10), measured at the pin.
- SPI: SCLK period exactly 4 cycles on the ceiling burst in all four modes;
  both data streams decoded byte-exact by the independent model. In every
  burst of every program MOSI changes on the data edge -- the trailing edge
  for CPHA=0 (modes 0 and 2, issue #675), the leading edge for CPHA=1
  (modes 1 and 3, issue #679) -- and is measured, from the captured
  waveform, stable for at least half the SCLK period before and after every
  sampling edge: 2 cycles on the ceiling burst and 5 on the 10-cycle
  functional burst, whose MOSI moved on its sampling edge in all four
  modes until #679. The MOSI level stable at the edges decodes the payload;
  the earlier programs, kept as fixtures, decode `0x00` there and are
  rejected by the grade. All four images are 141 or 142 words; the CPHA=0
  ones run 202 cycles, the CPHA=1 ones 199.
- I2C: every UM10204 Table 10 minimum is met in exact cycles by the
  reference model, `t_SU;STA` included (`_sr`: 30 cycles Fast, 235
  Standard); the `_sr` transfer decodes `data=[0x5a, 0xa1, 0xb4]`,
  `acks=[True, True, True, False]` and publishes `0xB4` on `uo_out`. The
  `_poll` rise phases are budget + 2 cycles by construction. Since issue
  #125 the reference model also bounds every data/ACK clock's complete
  period by Table 10's f_SCL maximum (10000 ns Standard, 2500 ns Fast at the
  nominal 20 ns clock), and the Standard programs pace 500-cycle clocks
  (they were 435 cycles, ~114.9 kHz at the nominal clock, until then);
  the kHz figures are arithmetic at the unconfirmed clock. The only
  data-dependent branches are the sanctioned ACK/poll handshakes, which the
  assembler reports as warnings (1 per write-only image, 10 per `_poll`
  image).
- The SPI images set `UIO_DIR` to `0x0B` (CS, MOSI and SCLK push-pull)
  right after writing their idle image; the I2C images set `UIO_OD` to
  `0x0C` (SCL and SDA open-drain) right after releasing both lines. The
  SPI and I2C benches run on a pad model
  ([`uio_pads.py`](../verification/uio_pads.py),
  [record](../verification/records/uio-pad-model/records/20270101-161705-b209bf6.md))
  that resolves each line from the design's `uio_oe` and `uio_out`, a
  pull-up and the peripheral, and reads it back on `uio_in`; the lines the
  reference model grades are those. With `UIO_OD` left at reset the I2C
  images put no transfer on the bus, and the benches require that. See
  Pins.
- WS2812 (target-spec row 13; *dated note 2026-10-10, issue #141 part 2*):
  `ws2812` was written **after** the ISA was frozen (DR 0017, freeze merge
  `1696045b`; the protocol was chosen by DR 0018 in a commit of its own,
  before any WS2812 file existed), and no ISA-defining file changed to build
  it (it added no freeze amendment; the one on `main`, #234's DR 0013 note,
  is a `no-behaviour-change` that does not invalidate row-13 evidence). An independent WS2812B
  model measured every pulse on `uo_out[7]`: T0H 20, T1H 40, T0L 43 and T1L
  23 cycles, 63 per bit (400 / 800 / 860 / 460 / 1260 ns at the 20 ns
  target), each at least 140 ns inside its datasheet window, and a reset of
  at least 15,499 cycles. It decoded the loaded GRB frame, the committed 8
  pixels and seeded 1- to 73-pixel frames, at RTL and on the LibreLane
  netlist, zero-delay ([gate-level record](../verification/records/firmware-ws2812-gate-level/records/20261230-182250-be9d350.md)). Three mutant programs (a
  short T1H, a dropped bit, a short reset) are rejected. This is primary-column
  evidence only, and row 13 stays Proposed and unmet. The stretch column (a
  role or pin direction the core protocols never use) is not done: issue #235.
  The write-up is [`submission/row13-ws2812.md`](submission/row13-ws2812.md).
- PS/2 device (target-spec row 13, **stretch column**; *dated note 2026-10-11,
  issue #235*): `ps2_device` plays a PS/2 keyboard/mouse device on `uio[2]`
  (CLK) and `uio[3]` (DATA), both open-drain with pull-ups, and a host drives
  the same two lines. It was written **after** the ISA was frozen (DR 0017,
  freeze merge `1696045b`; the protocol was chosen by a dated note in DR 0018
  in a commit of its own, before any PS/2 file existed), and no ISA-defining
  file changed to build it (`scripts/check_isa_freeze.py`: 2 amendments, the
  same as before). It does what the core protocols never do: it generates a
  clock on a line the host may hold low (it abandons a frame the host
  inhibits, releases DATA and sends the frame again after 50 µs of CLK high),
  it turns DATA around for the ACK of a host-to-device byte, and it reads a
  line the host drives on a clock it generates. An independent host model
  written from Chapweske's description graded every edge on the pads, at RTL
  ([record](../verification/records/firmware-ps2/records/20261230-155006-3a79f60.md)) and on the LibreLane netlist, zero-delay
  ([gate-level record](../verification/records/firmware-ps2-gate-level/records/20261230-182251-be9d350.md)): CLK low 40.12 to 40.14 µs and CLK high 40.70
  to 41.66 µs (limits 30 to 50), data change 20.34 µs before the falling edge
  (5 to 25), hold-off 80.2 µs or more (50), all at the 20 ns target clock.
  Eight negative controls (no inhibit check, a short hold-off, no ACK, late
  and early data, even parity, push-pull pads, an unchecked host parity) are
  rejected. Only the timing on the two lines is graded; the keyboard and mouse
  command sets are not implemented, and the model does not cover a host that
  never releases DATA after the ACK. This is stretch-column evidence only:
  row 13 stays Proposed and unmet. The pins are the standard I2C Pmod row, so
  an I2C-wired board needs no jumper; the pad model has zero delay and ideal
  pull-ups, so no pull-up rise time is claimed.

## How to run a protocol

Prerequisites for the Python-only steps: Python 3 (>= 3.9), nothing else.
The simulation steps need `klt` at the `layout/toolchain.json` pin plus
Icarus, provisioned by `./scripts/setup-env.sh` (see
[`verification/README.md`](../verification/README.md)).

1. **Check the images are the ones built from source** (Python only):
   `python3 firmware/tools/check_firmware.py`. To rebuild one:
   `python3 firmware/tools/asm.py firmware/asm/uart_tx.asm`.
2. **The loader.** In simulation the benches load an image with their own
   cocotb coroutines: `load_program(dut, words)` in
   [`verification/test_protocol_emulator.py`](../verification/test_protocol_emulator.py)
   (the top-level reference; `test/test.py` has the same sequence) and
   `reset_release`/`load_words` in
   [`verification/test_firmware_roundtrip.py`](../verification/test_firmware_roundtrip.py)
   (module level); `_dut.py` has only `reset()`. Images are one 4-hex-digit
   word per line of `firmware/build/<image>.hex`. The load-phase protocol,
   for anyone wiring their own driver:
   - set `ui_in[7]` (MODE) high, `ui_in[3:2] = 00` (Engine 0's SRAM bank),
     `ui_in[0]` low (`ui_in = 0x80`); pulse `rst_n` low for 10 clocks and
     release it;
   - clock one edge with MODE still high (the edge that latches MODE);
   - for each word in file order, for bit 15 down to 0, put the bit on
     `ui_in[0]` (keeping `ui_in[7]` high) and clock once;
   - **check the load** (optional, and the reason to do it is below). With
     `ui_in[7]` still high: set `ui_in[1]` low and read `uo_out`, the CRC's
     low byte; set `ui_in[1]` high and read `uo_out`, the high byte. No
     clock edge is needed between the two reads, since `ui_in[1]` selects
     the byte directly. Compare with the CRC-16/XMODEM of the image as
     big-endian bytes, word 0 first (polynomial `0x1021`, initial value 0,
     no reflection, no final XOR; in Python,
     `binascii.crc_hqx(image_bytes, 0)`). **On a mismatch, do not drop
     MODE:** pulse `rst_n` with MODE high and load again. Reset clears the
     CRC;
   - drop `ui_in[7]` to enter run phase, on its own edge. The first
     instruction retires two edges later (fetch-ahead, DR 0005); execution
     then follows the cycle report exactly.

   Reading the CRC with the clock stopped is simplest, and this load path
   already needs a host that drives `clk`. A host that cannot stop the
   clock has 15 edges after the last bit in which the readout is stable
   (the CRC moves only on the edge that commits a word); whatever is on
   `ui_in[0]` during those edges is a partial word, discarded when MODE
   drops. A 16th edge would commit one more word and change the CRC.

   What the check catches: a load that stopped early, and a clock edge the
   chip missed or saw twice, because either one shifts or shortens what
   was committed. `verification/test_load_integrity.py` tries every
   single-edge fault position of a 4-word image and seeded positions in
   16- to 256-word images. What it cannot promise: the CRC is 16 bits, so
   about one corrupted load in 65,536 reads as good; and because it starts
   from 0, an image that is all zero words reads `0x0000` at any length.
   One doubled edge is correctly reported as a match: a repeat of the last
   bit of the image (or of any bit in a run of equal bits reaching the end
   of the image) leaves every word intact, and the spare bit is discarded.

   While the load is in progress `uo_out` carries CRC bytes, not its reset
   value 0. Target-spec row 14(b) excepts the serial-load phase for exactly
   this (amended 2026-10-10 by the operator's ruling on issue #166).
   Anything wired to `uo_out` sees those bytes change every 16 clocks until
   MODE drops, at which point `uo_out` returns to 0 until the program's
   first `OUT`, so a peripheral on `uo_out` (a UART peer on `uo_out[0]`,
   for one) must tolerate them or be held off during a load. The boot ROM's
   paths (MODE low at reset) never show the readout.

   **Host-side generator (no simulator).**
   [`firmware/tools/loadseq.py`](../firmware/tools/loadseq.py) turns an image
   into exactly that pin sequence, stdlib Python only:

   ```
   python3 firmware/tools/loadseq.py firmware/build/uart_tx.hex                    # JSON
   python3 firmware/tools/loadseq.py firmware/build/uart_tx.hex --format python    # VERSION/WORDS/STEPS
   ```

   Format version 1, one step per clock cycle, `(ui_in, uio_in, rst_n, ena)`
   held while `clk` is low: 10 steps with MODE high and `rst_n` low, one
   MODE-latching step (`rst_n` high, no bit), 16 steps per word (MSB first,
   `ui_in = 0x80 | bit`), one MODE-drop step (`ui_in = 0`); `uio_in = 0`,
   `ena = 1` throughout, 12 + 16N steps, never padded. The input must hold
   1..1,024 words; blank lines are skipped and anything else that is not
   exactly four hex digits, an empty file, or more than 1,024 words is
   rejected (exit status 2, nothing emitted).
   [`firmware/tools/loadseq_playback.py`](../firmware/tools/loadseq_playback.py)
   (MicroPython-compatible, imports nothing) plays the steps on a board
   adapter with `set_ui_in`, `set_uio_in`, `set_rst_n`, `set_ena`,
   `set_clk` and `wait_us`; each step sets the inputs with `clk` low, waits
   `setup_us`, raises `clk`, waits `high_us`, lowers it, waits `low_us`
   (all configurable and positive). The adapter's owner must stop the
   board's automatic clock before playback and keep manual clock control
   through the MODE-drop step. After a re-select, replay the whole sequence
   (SRAM contents are not assumed to survive). `MockAdapter` shows the
   contract; no board binding ships.
   Evidence, RTL simulation only (Icarus 13.0 via `klt
   functional-verification`): `verification/request-loadseq.json` replays
   the generated operations (independently of the cocotb loaders above) on
   `protocol_program_memory` and checks readback through the fetch port.
   The [load bench](../verification/test_loadseq.py) includes one word,
   one full 256-word page and a full 1,024-word image, plus reset and
   reload. `verification/request-loadseq-top.json`
   checks the MODE/run transition on the submitted top. Also
   `python3 firmware/tools/test_loadseq.py`; `check_firmware.py` regenerates
   each application image's sequence in memory and replays it through an
   independent model of the load protocol.
3. **Run and grade a protocol in simulation** (klt flow). Each request
   loads the committed image through step 2's sequence and grades the pins
   against the independent reference model:
   - UART: `klt functional-verification verification/request-firmware-uart.json --format json`
   - SPI, all four modes: `klt functional-verification verification/request-firmware-spi.json --format json`
   - SPI, three bytes under one CS (mode 0): `klt functional-verification verification/request-firmware-spi-burst.json --format json`
   - I2C write, Fast and Standard: `klt functional-verification verification/request-firmware-i2c.json --format json`
   - I2C write/repeated-START/read and clock stretch: `klt functional-verification verification/request-firmware-i2c-sr.json --format json`
   - Assembler/load round trip: `klt functional-verification verification/request-firmware-roundtrip.json --format json`
4. **What to expect on the wire** (as graded by the records above):
   - UART: `uo_out[0]` idles high, then a start bit, 8 data bits LSB first
     and a stop bit, 50 cycles each, for 0x5A then 0xA5.
   - SPI: `uio[0]` CS falls, `uio[3]` SCLK idles at CPOL and toggles
     with a 4-cycle period carrying MOSI byte 0xA5 on `uio[1]`, then a
     10-cycle-per-bit burst carrying 0x3C; MISO is read from `uio[2]`;
     after CS releases the assembled received byte is echoed on `uo_out`.
   - I2C: START, address 0xA0 and ACK, data 0x5A and ACK, STOP (write-only
     images); the `_sr` images add repeated START, 0xA1, one read byte and
     a controller NACK, and publish the received byte on `uo_out`.

Not in this recipe: playback of the generated sequence on a physical chip
has not been demonstrated. `loadseq.py` produces and simulation-verifies the
pin sequence, but no board adapter ships and no silicon exists to run it on.

## Pins (PROVISIONAL)

**Status: provisional.** The pin-role decision record is DR 0010
([issue #94](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/issues/94)),
which is **Proposed** and unratified; target-spec row 5 fixes only the
template's pin *budget*, not roles. This section documents what the
committed firmware **observably uses** and the RTL's current limitation.
The roles below match DR 0010's proposed target pin plan (SPI and I2C
moved in #155, UART receive in #178), but until DR 0010 is ratified this
is not a ratified pin plan and the roles can still change. *(Restated
2026-11-15, issue #416; the provisional verdict and the pin tables are
unchanged.)*

Fixed by the RTL (`src/tt_um_2amlogic_protocol_emulator.v`), not provisional:

| Pin | Role |
|---|---|
| `ui_in[7]` | MODE: high across `rst_n` release selects load phase; low runs the boot ROM |
| `ui_in[6:5]` | straps, read once by the boot ROM's program when MODE is low at reset (`00`/`11` UART load, `01` SPI-flash boot, `10` warm start). The read is an ordinary `IN`, not strap hardware; a loaded program sees these as plain input bits |
| `ui_in[0]` | serial program data in load phase, MSB first (no run-phase role; UART RX is `ui_in[1]`) |
| `ui_in[1]` | serial-load phase (MODE high at reset, until it drops): selects which `PM_CRC` byte `uo_out` shows (0 = low, 1 = high). Otherwise an ordinary input read by `IN`; the boot ROM's UART load (strap `00`) uses it as RX |
| `uo_out[7:0]` | serial-load phase: the selected `PM_CRC` byte. Run phase (including the boot ROM, whose UART TX is `uo_out[0]`): written by `OUT`. 0 in reset |
| `uio_oe[7:0]` | set by firmware: `UIO_OD[n]` → open-drain (`uio_oe[n]` is the complement of the port-11 bit a program wrote with `OUT`), else `UIO_DIR[n]` → push-pull, else input. **0 after reset**: every bidirectional pin is an input until a program writes `UIO_DIR` or `UIO_OD` |
| `uio_out[7:0]` | the pad data: the port-11 register written by `OUT`, except on an open-drain pin, where it is tied to 0 so the pad can only pull low or release ([DR 0020](../spec/decision-records/0020-open-drain-pad-data-tied-low.md)). Reaches a pin only where `uio_oe` enables it |

Observed in committed firmware (provisional, per image family):

| Family | Signal | Pin | Reaches a pin in the current RTL? |
|---|---|---|---|
| UART | TX | `uo_out[0]` | yes (dedicated output) |
| SPI | CS (active low) | `uio[0]` | yes in RTL, push-pull (`UIO_DIR` = `0x0B`); verified through a logical pad model at RTL and on the gate-level netlist, zero delay |
| SPI | MOSI | `uio[1]` | as CS |
| SPI | MISO | `uio[2]` (`uio_in[2]`) | yes (input) |
| SPI | SCLK (Pmod SCK) | `uio[3]` | as CS |
| SPI, I2C `_sr` | result byte echo | `uo_out[7:0]` after the transfer | yes |
| I2C | SCL (1 = released) | `uio[2]` (port 11 bit 2) | yes in RTL, open-drain (`UIO_OD` = `0x0C`; the pad data is tied to 0 and `uio_oe` carries the bit, DR 0020); verified through a logical pad model at RTL, on the gate-level netlist at zero delay, and on the routed netlist with SDF delays (the repeated-START programs) |
| I2C | SDA (1 = released) | `uio[3]` (`uio_out[3]`) | as SCL |
| I2C | SCL / SDA sampled | `uio_in[2]` / `uio_in[3]` | yes (input) |
| JTAG | TMS / TDI / TCK | `uio[0]` / `uio[1]` / `uio[3]` | yes in RTL and 3-corner 4-state SDF, push-pull (`UIO_DIR` = `0x0B`, `UIO_OD` = `0x00`; Digilent 6-pin JTAG Pmod Pins 1, 2, 4) |
| JTAG | TDO sampled / bit stream | `uio[2]` (`uio_in[2]`, Pin 3) / `uo_out[7:0]` (`0x04` or `0x00`) | yes (input / dedicated output) |

SPI and I2C are on the upper `uio` row as Tiny Tapeout's standard SPI and
I2C Pmods wire it (DR 0010's target plan, moved by issue #155). The two
rows overlap on `uio[2]` and `uio[3]`; one image, so one protocol, is loaded
per run, and each image sets its own pin modes.

Consequences, stated rather than papered over: the UART output is on a
dedicated output and needs no `uio_oe`. The SPI outputs are written to
`uio_out` and reach the pins as push-pull once the image's `WCTL UIO_DIR`
has run; the I2C outputs reach them as open-drain once the image's `WCTL
UIO_OD` has run, and an I2C bus needs external pull-ups, which this design
does not provide. What is verified today is the `uio_oe` logic
(`verification/test_control_space.py`) and, for the SPI and I2C images,
the lines that logic produces on a pad model: the benches resolve each
line from `uio_oe`/`uio_out`, the board's pulls and the peripheral, and
grade those lines (records above). That model is logical and zero-delay;
it is not a pad cell, and says nothing about rise time or drive strength.
No pin claim here is backed by silicon or by the LibreLane flow.

### The emulator's pin map (DR 0030, Proposed; issue #865)

The identify-then-join emulator of epic #862 needs the flash, the unknown
bus and a status output at the same time, which the single-engine plan
above does not allow (its SPI and I2C images use the flash's pins). DR 0030
([Proposed, not ratified](../spec/decision-records/0030-emulator-pin-map-and-flash-layout.md))
places them apart:

| Pins | Role in the emulator |
|---|---|
| `uio[0]`..`uio[3]` | The flash: CS, MOSI, MISO, SCK, on a plain four-wire SPI flash module |
| `uio[4]`..`uio[7]` | The unknown bus, the lower Pmod row: W0, W1, W2 (the listen wire), W3 |
| `uo_out[0]` | Status output: the supervisor's UART TX to the demo board's USB bridge |
| `ui_in[7]`, `ui_in[6:5]` | MODE and the boot strap, on DIP switches: never bus pins |

The bus wires follow Tiny Tapeout's lower-row pinouts (SPI CS, MOSI, MISO,
SCK; UART CTS, TXD, RXD, RTS; I2C INT, RESET, SCL, SDA), so Pmods of each
kind plug into the lower row. Every line the chip may transmit on is a
`uio` pin, and every bus wire is an input from reset: `uio_oe[7:4]` stays 0
until Engine 0 gives a wire to the identified protocol's engine and that
image sets its pin mode, so the bus is not driven while the chip listens.
**No committed image uses the row yet**: every protocol image that could
join the bus is on the pins above and needs a bus-row variant (DR 0030,
section 6). Nothing of this has been simulated; what exists is the map, the
checker's `emulator-map` result and the flash layout's tool.

## Physical layout

The timing and power results below cover the six-memory S.6 design.

The [Tiny Tapeout run for `3df15dc0b`](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/52719069817)
passed GDS generation, hosted precheck and the gate-level test. The
8×4 layout contains 21,801 standard cells, six 1,024×16 memories and the
[compact corner owl and wordmark](../art/README.md) at 66.5% core utilization.

| Static timing at the tile boundary | Worst setup, slow | Worst hold, fast |
|---|---:|---:|
| [50 MHz default](../verification/records/librelane-corner-timing/records/20261230-182115-be9d350.md) | +3.8737 ns | +0.1524 ns |
| [60 MHz layout constraint](../verification/records/librelane-corner-timing/records/20261230-182110-be9d350.md) | +0.5404 ns | +0.1524 ns |

The [reset analysis](../verification/records/librelane-corner-timing/records/20261230-182111-be9d350.md)
assumes synchronous release of `rst_n`. The independent
[`klt sta` sweep](../verification/records/sta-corner-sweep/records/20261230-182113-be9d350.md)
also closes at 60 MHz with different constraints. Use the LibreLane margins
above. The [power-grid analysis](../verification/records/librelane-pdn-bridge/records/20261230-182112-be9d350.md)
estimates 16.4 mW total power, worst-case supply drop of 27.8 mV and ground rise of 30.5 mV
at the typical corner with default switching activity at 60 MHz.

## S.6 board measurements

On Icepi Zero boards at 50 MHz, [16 internal traces and eight external
captures](../verification/records/fpga-16-protocol-saleae/records/20261231-161727-b93efb21e.md)
passed their checks. For NEC infrared the internal buffer held 30 data bits.
The Saleae captured all 32.
Two boards also passed [four I²C and eight SWD cases](../verification/records/fpga-twoboard-host-txn/records/20270101-225947-869bd81.md).
Both endpoints used this design.

For the [recorder test](../verification/records/fpga-s6-recorders/records/20261230-182504-eaca8b6.md)
each board drove two open-drain pins and read the events back from the
two buffers. The differences between the timestamps were +8, −16 and
0 clocks on every run. All 40 trials matched. Both controls loaded with
valid CRCs and deliberately reported a wrong timestamp.

## Evidence not yet in hand

- **Silicon.** The FPGA runs exercise firmware and digital I/O. Fabricated
  chip frequency, pad behavior, power and the optical appearance of the
  artwork remain unmeasured.
- **Board timing.** The static timing bounds exclude the shuttle multiplexer,
  I/O pads and board. The [logical pad model](../verification/records/uio-pad-model/records/20270101-161707-b209bf6.md)
  checks drive and release. Pad simulations have separate assumptions in the
  [silicon assurance audit](silicon-assurance-audit.md).
- **Simulation scope.** See [verification status](submission/verification.md)
  for which delay-annotated tests have evidence on this layout.

## External hardware

The chip has digital pins only: 3.3 V I/O on the Tiny Tapeout demo board, no
analog pads. Anything else goes on a Pmod
([Pmods and demo board](https://tinytapeout.com/specs/pcb-etr/)).

**Required for I2C:**

- A pull-up resistor from each of `uio[2]` (SCL) and `uio[3]` (SDA) to 3.3 V.
  A standard Tiny Tapeout I2C Pmod carries them. The design releases an I2C
  line by tri-stating the pad, so the line reads high only with a pull-up.
  No pull-up is assumed to exist on the demo board itself.
  (The RTL drives these two pads open-drain once an I2C image has written
  `0x0C` to DR 0012's runtime `UIO_OD` register; see Pins above. That is
  verified through a logical pad model with a pull-up on each line, at
  RTL and on the gate-level netlist; without the pull-ups the model's
  lines float, as a real bus would.)

**Wiring today.** Tiny Tapeout's
[recommended pinouts](https://tinytapeout.com/specs/pinouts/) cover two
things: a UART bridged to USB by the demo board's MCU (option A: RX
`ui_in[3]`, TX `uo_out[4]`; option B: RX `ui_in[1]`, TX `uo_out[0]`), and
Pmods that put UART, SPI or I2C on one four-pin `uio` row. Against those:

- **UART transmit** is on `uo_out[0]`, which is option B's TX. It reaches the
  host over the board's USB bridge with no extra wiring.
- **UART receive** is on `ui_in[1]`, option B's RX (moved from `ui_in[0]` in
  #178). It reaches the host over the same USB bridge with no extra wiring.
  `ui_in[0]` is the program-load pin only; the receiver never reads it.
- **SPI** (CS `uio[0]`, MOSI `uio[1]`, MISO `uio[2]`, SCK `uio[3]`) and
  **I2C** (SCL `uio[2]`, SDA `uio[3]`) are on the upper `uio` row exactly as
  the standard SPI and I2C Pmods wire it. An unmodified Pmod plugs in; no
  wire adapter is needed.
- **JTAG controller** (`jtag_probe.asm`, issue #859) uses the same upper `uio`
  row (`UIO_DIR = 0x0B`, `UIO_OD = 0x00`) in standard **Digilent 6-pin JTAG /
  JTAG-HS2 header order** (`Pin 1 = TMS = uio[0]`, `Pin 2 = TDI = uio[1]`,
  `Pin 3 = TDO = uio[2]`, `Pin 4 = TCK = uio[3]`, `Pin 5 = GND`,
  `Pin 6 = 3V3 / VDD`). Because IEEE 1149.1 names `TDI` and `TDO` from the
  target TAP's perspective and this chip acts as the JTAG controller/probe,
  Pins 1–5 wire 1-to-1 straight across to a 3.3 V target's 6-pin Digilent JTAG
  header (leave Pin 6 disconnected if the target is self-powered, or insert a
  level shifter for non-3.3 V TAPs).

All three protocols now follow the recommended pinouts (DR 0010, "Target pin
plan"): SPI and I2C moved in #155 and UART receive in #178.

**Required for the SPI-flash boot (strap `01`):** a Tiny Tapeout QSPI
flash/PSRAM Pmod in the bidirectional header, with an image written to its
flash ([spi-flash-boot.md](spi-flash-boot.md)). The boot drives only
`uio[0]`, `uio[1]` and `uio[3]`; the Pmod's pull-ups hold the two PSRAM chip
selects (`uio[6]`, `uio[7]`) deselected. Without it, strap `01` reads zeros or
ones, rejects them and halts. A plain four-wire SPI flash module on the same
four pins works as well, and is what the emulator's pin map (DR 0030)
requires, since it puts the unknown bus on `uio[4..7]` (Pins above).

**Not required:** UART and SPI at 3.3 V with 3.3 V peers need no extra parts
beyond that wiring.

**Levels and other buses.** A 5 V peer needs level shifting on a Pmod. A
differential bus needs external passive termination / pull-ups or a transceiver
on a Pmod: Low-Speed USB 1.1 TX (`usb_ls_tx.asm`, `USB_DP = uo_out[0]`,
`USB_DM = uo_out[1]`) drives 3.3 V digital `J`/`K`/`SE0` levels that feed
off-chip 24–44 Ω series resistors plus the USB Low-Speed pull-up/pull-down
network (or a 3.3 V USB transceiver); full USB and the
physical 10BASE-T link and receiver remain deferred per DR 0015 (DR 0011 holds the current-ISA baseline).

**Pad speed is unverified.** CMOS5L has no silicon yet and no pad
characterization; Tiny Tapeout is checking whether SG13G2-derived numbers
exist. Any claim of a maximum toggle rate at the pins, including the SPI SCLK
ceiling of f_clk/4 (12.5 MHz at 50 MHz), holds for the core's cycle timing
only, not at the pad.

### An instrument built around this chip (design, 2026-12-27)

[workbench-io](https://github.com/2AMLogic/workbench-io) is a separate
open-hardware project that uses this design as its engine: an instrument that
talks to a circuit board over I2C, SPI, SWD, JTAG and UART at the board's own
voltage. Changing the program changes the protocol on the same pins. The
emulator sits on a small daughterboard, so the first version can run this
design unmodified on an FPGA, and a packaged chip can replace it later.

The repository holds:

| Part | State |
|---|---|
| [Main board and daughterboard adapter](https://github.com/2AMLogic/workbench-io/tree/main/hardware) | Schematics and routed boards in KiCad |
| [Housing](https://github.com/2AMLogic/workbench-io/blob/main/docs/housing.md) | 3D model of a base, lid and slot cover, checked for fit against the board model |
| [Controller firmware](https://github.com/2AMLogic/workbench-io/tree/main/firmware) | Runs on a simulated board. In that simulation this repository's RTL runs the images from `host_txn.py`, reading and writing simulated I2C and SWD targets |
| [Control software](https://github.com/2AMLogic/workbench-io/tree/main/software/mockup) | Clickable mockup that replays recordings from that simulation |

**Nothing has been built, printed or tried on a real target.** It is not part
of this submission's evidence, and no claim here depends on it.

### One device on the `uio` header at a time (decided in #196, 2026-10-09)

The QSPI flash/PSRAM Pmod uses the whole `uio` header: `uio[0]` CS0 (flash),
`uio[1]` SD0/MOSI, `uio[2]` SD1/MISO, `uio[3]` SCK, `uio[4]` SD2, `uio[5]`
SD3, `uio[6]` CS1 (RAM A), `uio[7]` CS2 (RAM B). The SPI Pmod (CS `uio[0]`,
MOSI `uio[1]`, MISO `uio[2]`, SCK `uio[3]`) and the I2C Pmod (SCL `uio[2]`,
SDA `uio[3]`) sit on the same four pins. The rule is therefore **one device
on the `uio` header at a time**. With the flash Pmod fitted (strap `01`),
after the boot hands over:

- A **user SPI program talks to the flash**, not to a separate peripheral.
- **No I2C peripheral can share the header.** An I2C program toggles the
  flash's MISO and SCK lines; CS0 is held high by the Pmod pull-up, so the
  flash should ignore them, but the bus is not usable.
- **UART** (`ui_in[1]`, `uo_out[0]`) is unaffected.
- **A user SPI program can ERASE OR OVERWRITE THE BOOT IMAGE.** A write
  enable (`0x06`) followed by an erase or program opcode in a later CS-low
  burst rewrites the flash, including address 0. The shipped `spi_mode0`
  sends `0xA5` and `0x3C`, one byte per burst; neither is a write enable, so
  the shipped images cannot arm a write (opcodes recalled, not re-read from
  the flash datasheet).

To use a different SPI device, **remove the flash Pmod after boot** (or boot
with strap `00`/`10` instead): the SPI profile's CS is `uio[0]`, the same pin
as the flash's CS0, so driving it low also selects the flash, and holding CS0
high does not help. Holding CS0 high (or leaving it on the Pmod pull-up)
isolates the flash only from a program that does not drive `uio[0]`, such as
I2C on `uio[2..3]`; the flash's MISO and SCK lines are still on those pins,
so the bus is loaded by the Pmod and is not verified as usable. The SPI and I2C Pmods also come in a bottom-row variant
on `uio[4..7]`; moving a profile there is a possible future option and is
not done here. See [spi-flash-boot.md](spi-flash-boot.md).

*2026-12-24, issue #865:* the rule stands for that Pmod. The emulator's pin
map (DR 0030, Proposed; Pins above) keeps the flash on `uio[0..3]` and puts
the unknown bus on `uio[4..7]`, so it needs a plain four-wire flash module
instead of the QSPI Pmod, whose quad-mode pins and PSRAM selects are those
four pins. No single-engine profile moves.
