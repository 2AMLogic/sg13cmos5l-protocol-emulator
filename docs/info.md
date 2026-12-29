<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

This is a tiny CPU whose entire instruction set exists to read pins, write
pins, count cycles, and hit timing exactly — so that a serial protocol
(UART, SPI, I2C to start) is *firmware* rather than fixed logic. There is
deliberately **no** UART, SPI or I2C block on the die.

The core (`rtl/protocol_core.v`) has four 8-bit registers `R0`–`R3`, a 2-bit
`{Z, C}` flag register, and 16 opcodes in a fixed 16-bit word
(`[15:12]` opcode, `[11:10]` `Rd`, `[9:8]` `Rs`/port, `[7:0]` `imm8`):
`NOP LDI MOV ADD SUB AND OR XOR SHF IN OUT WAIT JMP BZ BNZ HALT`. Pins are
four addressable 8-bit ports — `ui_in` and `uio_in` readable by `IN`,
`uo_out` and `uio_out` writable by `OUT`. The direction of each
bidirectional pin is set by firmware at run time, through the control
space below; after reset every one is an input.

**Control space.** Ratified [DR 0012](../spec/decision-records/0012-control-space-and-runtime-pin-direction.md)
defines two operand combinations that address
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

`0x10`–`0x19` implement the two protocol-neutral primitives in ratified
[DR 0015](../spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md). **P1** is
a CRC / LFSR step with a programmable polynomial, and **P2** implements NRZI coding
with a bit-stuffing counter. Neither knows a frame; the firmware builds the
packet and uses them for the line coding and the CRC. They are checked
against the published CRC catalogue values (CRC-5/USB, CRC-16/USB, CRC-32,
CRC-8/MAXIM, CRC-15/CAN), a PRBS7 sequence, and an independent USB / HDLC /
CAN line decoder (`verification/test_primitives.py`).

Any other index is reserved: a write does nothing and a read returns 0, in
one cycle, and the assembler refuses it unless given `--allow-reserved`.
Every control register resets to 0 except `HW_ID` (and `LINE_OUT`, which
reads its complement bit as 1). No control access changes a
flag. `OUT` to port `01` and `IN` from port `11` remain no-ops.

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

Programs live in a 256×16-bit SRAM macro and are loaded serially over two
pins. Hold `ui_in[7]` (MODE) high across the release of `rst_n` to enter
**load phase**: each clock edge shifts one bit from `ui_in[0]`, MSB first,
and every 16th bit commits one word at an auto-incrementing address from 0.
Drop MODE to enter **run phase**, which resets the program counter to 0 and
begins executing. MODE is latched only at reset release, so a running
program cannot be reprogrammed out from under itself — re-entering load
phase needs a fresh `rst_n` pulse with MODE high.

**The load can be checked before anything runs**
(ratified [DR 0013](../spec/decision-records/0013-program-loading.md), layer 1). For
as long as the design is in load phase, `uo_out` shows the running
`PM_CRC` of the words committed so far: its low byte while `ui_in[1]` is 0
and its high byte while `ui_in[1]` is 1. The host compares the two bytes
with its own CRC-16/XMODEM of the image and drops MODE only if they match;
the procedure is under "How to run a protocol". From the edge that takes
MODE low onward, `uo_out` is the program's port again and `ui_in[1]` is an
ordinary input. The readout changes nothing else about loading: the same
pins, the same edges, and a host that ignores `uo_out` loads exactly as
before. The remaining pins (`ui_in[6:2]`, `uio`) are untouched by loading.

**After power-up or reselect, pulse `rst_n` and reload the image.** SRAM
contents are unspecified after power loss. Use a serial load with MODE high,
or set MODE low and select UART load (strap `00`) or SPI-flash boot
(strap `01`).

**With MODE low at reset the core starts in the boot ROM** (DR 0013,
layer 2). The ROM is
synthesized logic. Its 232 words use the 256-word fetch address space
documented in DR 0013's boot-image size update, and its contents
are a program in this same instruction set
([`firmware/asm/boot/boot_rom.asm`](../firmware/asm/boot/boot_rom.asm));
`rtl/protocol_boot_rom.v` is generated from the committed image. The boot
program's first instruction reads two straps on `ui_in[6:5]`:

| `ui_in[6:5]` | Boot program | Today |
|---|---|---|
| `00` | UART load | implemented (issue #139) |
| `01` | SPI-flash boot: read 512 bytes from a QSPI Pmod flash, check, run | implemented |
| `10` | warm start while powered: run a retained image after its CRC check passes | implemented |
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

**Warm start (strap `10`).** An `rst_n` pulse restarts the core without
erasing SRAM while the design stays selected and powered. The ROM runs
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
[DR 0001](../spec/decision-records/0001-isa.md) for the full opcode table and the
per-protocol cycle budgets. DR 0009 ratified the ISA. DR 0028 ratified
DR 0005's SRAM-macro implementation and DR 0012's runtime pin direction.
[First ratification act](../spec/decision-records/0009-two-key-ratification-act.md) ·
[Second ratification act](../spec/decision-records/0028-second-two-key-ratification-act.md)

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

Every program committed under [`firmware/asm/`](../firmware/asm), with its
committed image in [`firmware/build/`](../firmware/build). There is no
protocol hardware: each row is a program for the core above. Candidate
protocols beyond the built set — every seed protocol ranked by sourced
demand and fit — are cataloged in [`protocols.md`](protocols.md).

**What the numbers are.** *Words* and *Total cycles* are the DR 0003
assembler's static count over the instruction stream (the committed
`<image>.cycles.txt`; valid because every instruction's latency is fixed).
*Rate* is the cycle budget the bench **measured at the pin** against an
independent reference model, in **RTL simulation (Icarus 13.0 driven by
`klt functional-verification` — the klt flow)**. The cycle count is the
claim; any baud/MHz reading is arithmetic at target-spec row 4's 50 MHz
clock, which is **unconfirmed as a measured rate**: `klt sta` closes setup
and hold at 20 ns at the three macro-characterized corners on the
flow-of-record post-route geometry — def mode (OpenSTA) over the LibreLane
routed DEF with the run's single nominal-RC extracted SPEF and timing-endpoint
boundary constraints from the final SDC, run at `klt 0.10.0` and stamped with
the PDK commit `e73adb404573`
([record](../verification/records/sta-corner-sweep/records/20261212-021630-420f513.md),
superseding the pre-CTS netlist estimate whose hold failed at all three).
[DR 0007](../spec/decision-records/0007-row4-corner-set-under-the-macro.md)
binds those three corners. Row 4 remains unmet pending min/max-RC extraction
and silicon clock measurements. Nothing in this table was run on
the Tiny Tapeout LibreLane flow or on silicon (see the
"Evidence not yet in hand" section below).

The table is mechanically checked against `firmware/asm/`,
`firmware/build/` and the cited paths by `scripts/check_datasheet.py`
(run in CI); a program added or removed without a row here fails the build.

<!-- firmware-images:begin -->
| Image | Protocol and mode | Rate (cycles, klt-flow RTL sim) | Words | Total cycles | Bench | Record |
|---|---|---|---|---|---|---|
| [`uart_tx`](../firmware/asm/uart_tx.asm) | UART TX, 8N1, frames 0x5A then 0xA5 | 50 per bit | 34 | 979 | [`test_firmware_uart.py`](../verification/test_firmware_uart.py) | [firmware-uart 20261212-033904-420f513](../verification/records/firmware-uart/records/20261212-033904-420f513.md) |
| [`uart_rx`](../firmware/asm/uart_rx.asm) | UART RX, 8N1 | 50 per bit | 132 | 488 | [`test_firmware_uart_rx.py`](../verification/test_firmware_uart_rx.py) | [firmware-uart-rx 20261212-033905-420f513](../verification/records/firmware-uart-rx/records/20261212-033905-420f513.md) |
| [`uart_rx_115200`](../firmware/asm/uart_rx_115200.asm) | UART RX, 8N1, 115200-baud class | 434 per bit | 168 | 3878 | [`test_firmware_uart_rx.py`](../verification/test_firmware_uart_rx.py) | [firmware-uart-rx 20261212-033905-420f513](../verification/records/firmware-uart-rx/records/20261212-033905-420f513.md) |
| [`uart_rx_9600`](../firmware/asm/uart_rx_9600.asm) | UART RX, 8N1, 9600-baud class (nested `WAIT`) | 5208 per bit | 168 | 2791 | [`test_firmware_uart_rx.py`](../verification/test_firmware_uart_rx.py) | [firmware-uart-rx 20261212-033905-420f513](../verification/records/firmware-uart-rx/records/20261212-033905-420f513.md) |
| [`uart_tx_115200`](../firmware/asm/uart_tx_115200.asm) | UART TX, 8N1, 115,200-class (one outer pass + `WAIT`), frames 0x5A then 0xA5 | 434 per bit | 177 | 8882 | [`test_firmware_uart_rx.py`](../verification/test_firmware_uart_rx.py) | [firmware-uart-rx 20261212-033905-420f513](../verification/records/firmware-uart-rx/records/20261212-033905-420f513.md) |
| [`uart_tx_9600`](../firmware/asm/uart_tx_9600.asm) | UART TX, 8N1, 9600-baud class (nested `WAIT`), frames 0x5A then 0xA5 | 5208 per bit | 177 | 6578 | [`test_firmware_uart_rx.py`](../verification/test_firmware_uart_rx.py) | [firmware-uart-rx 20261212-033905-420f513](../verification/records/firmware-uart-rx/records/20261212-033905-420f513.md) |
| [`uart_peer`](../firmware/asm/uart_peer.asm) | UART peer that holds a conversation (issue #885, part): on the DR 0030 bus row (RXD `uio[6]` = W2, TXD `uio[5]` = W1, `UIO_DIR = 0x20`), answers every clean 8N1 frame with the byte XOR 0x5A, forever; needs 500 cycles (one frame time) with no low level before it arms, at start and after every framing error | 50 per bit; first sample 73 cycles after the detecting `IN`; reply 35 cycles after the stop-bit sample | 92 | 669 | [`test_firmware_uart_peer.py`](../verification/test_firmware_uart_peer.py) | [firmware-uart-peer 20261224-170011-bc94a84](../verification/records/firmware-uart-peer/records/20261224-170011-bc94a84.md) |
| [`uart_sender`](../firmware/asm/uart_sender.asm) | The peer's other end (issue #885, part): sends 0x5A, then v + 1 after every right reply and v again after a failed one (no reply within 1000 cycles, a framing error, or the wrong byte), forever; a two-cycle pulse on `uo_out[1]` (good) or `uo_out[0]` (failed) is its own verdict | 50 per bit; reply timeout 1000 cycles (20 bit times) | 120 | 730 | [`test_firmware_uart_peer.py`](../verification/test_firmware_uart_peer.py) | [firmware-uart-peer 20261224-170011-bc94a84](../verification/records/firmware-uart-peer/records/20261224-170011-bc94a84.md) |
| [`midi_tx`](../firmware/asm/midi_tx.asm) | MIDI DIN TX, note-on, CC and note-off | 1600 per bit | 108 | 3424 | [`test_firmware_midi.py`](../verification/test_firmware_midi.py) | [MIDI timing 20261212-024846-420f513](../verification/records/firmware-midi/records/20261212-024846-420f513.md) |
| [`midi_rx`](../firmware/asm/midi_rx.asm) | MIDI DIN RX, channel monitor with running status | 1600 per bit | 218 | 2872 | [`test_firmware_midi.py`](../verification/test_firmware_midi.py) | [MIDI timing 20261212-024846-420f513](../verification/records/firmware-midi/records/20261212-024846-420f513.md) |
| [`spi_mode0`](../firmware/asm/spi_mode0.asm) | SPI controller, CPOL 0 / CPHA 0 | 4 per SCLK period (ceiling burst), 10 per bit (functional burst) | 142 | 202 | [`test_firmware_spi.py`](../verification/test_firmware_spi.py) | [firmware-spi 20261212-033844-420f513](../verification/records/firmware-spi/records/20261212-033844-420f513.md) |
| [`spi_mode1`](../firmware/asm/spi_mode1.asm) | SPI controller, CPOL 0 / CPHA 1 | 4 per SCLK period (ceiling burst), 10 per bit (functional burst) | 141 | 199 | [`test_firmware_spi.py`](../verification/test_firmware_spi.py), [`test_firmware_spi_miso_delay.py`](../verification/test_firmware_spi_miso_delay.py) | [firmware-spi 20261212-033843-420f513](../verification/records/firmware-spi/records/20261212-033843-420f513.md), [firmware-spi 20261212-033847-420f513](../verification/records/firmware-spi/records/20261212-033847-420f513.md) |
| [`spi_mode2`](../firmware/asm/spi_mode2.asm) | SPI controller, CPOL 1 / CPHA 0 | 4 per SCLK period (ceiling burst), 10 per bit (functional burst) | 142 | 202 | [`test_firmware_spi.py`](../verification/test_firmware_spi.py) | [firmware-spi 20261212-033844-420f513](../verification/records/firmware-spi/records/20261212-033844-420f513.md) |
| [`spi_mode3`](../firmware/asm/spi_mode3.asm) | SPI controller, CPOL 1 / CPHA 1 | 4 per SCLK period (ceiling burst), 10 per bit (functional burst) | 141 | 199 | [`test_firmware_spi.py`](../verification/test_firmware_spi.py), [`test_firmware_spi_miso_delay.py`](../verification/test_firmware_spi_miso_delay.py) | [firmware-spi 20261212-033843-420f513](../verification/records/firmware-spi/records/20261212-033843-420f513.md), [firmware-spi 20261212-033847-420f513](../verification/records/firmware-spi/records/20261212-033847-420f513.md) |
| [`spi_mode0_burst3`](../firmware/asm/spi_mode0_burst3.asm) | SPI controller, CPOL 0 / CPHA 0, three bytes under one CS | 4 per SCLK period across all 24 bits; inter-byte SCLK gap 2 cycles (= the half-period, 0 extra); MOSI stable 2 cycles (the half-period) before and after every sampling edge | 113 | 136 | [`test_firmware_spi_burst.py`](../verification/test_firmware_spi_burst.py) | [firmware-spi 20261212-033848-420f513](../verification/records/firmware-spi/records/20261212-033848-420f513.md) |
| [`spi_device_mode0`](../firmware/asm/spi_device_mode0.asm) | SPI device on the bus row (`uio[4]` CS, `uio[5]` MOSI, `uio[6]` MISO, `uio[7]` SCLK), CPOL 0 / CPHA 0, `reply = prev_mosi ^ 0x5A` (seed `0x5A` across CS windows), MISO tri-stated whenever CS is high (issue #893) | 34 per bit single-byte/CS (38 continuous multi-byte/CS) | 60 | 60 | [`test_firmware_spi_device.py`](../verification/test_firmware_spi_device.py) | [firmware-spi-device 20261225-032115-d0777b2](../verification/records/firmware-spi-device/records/20261225-032115-d0777b2.md) |
| [`spi_device_mode1`](../firmware/asm/spi_device_mode1.asm) | SPI device on the bus row (`uio[4]` CS, `uio[5]` MOSI, `uio[6]` MISO, `uio[7]` SCLK), CPOL 0 / CPHA 1, `reply = prev_mosi ^ 0x5A` (seed `0x5A` across CS windows), MISO tri-stated whenever CS is high (issue #893) | 34 per bit single-byte/CS (36 continuous multi-byte/CS) | 60 | 60 | [`test_firmware_spi_device.py`](../verification/test_firmware_spi_device.py) | [firmware-spi-device 20261225-032115-d0777b2](../verification/records/firmware-spi-device/records/20261225-032115-d0777b2.md) |
| [`spi_device_mode2`](../firmware/asm/spi_device_mode2.asm) | SPI device on the bus row (`uio[4]` CS, `uio[5]` MOSI, `uio[6]` MISO, `uio[7]` SCLK), CPOL 1 / CPHA 0, `reply = prev_mosi ^ 0x5A` (seed `0x5A` across CS windows), MISO tri-stated whenever CS is high (issue #893) | 34 per bit single-byte/CS (36 continuous multi-byte/CS) | 60 | 60 | [`test_firmware_spi_device.py`](../verification/test_firmware_spi_device.py) | [firmware-spi-device 20261225-032115-d0777b2](../verification/records/firmware-spi-device/records/20261225-032115-d0777b2.md) |
| [`spi_device_mode3`](../firmware/asm/spi_device_mode3.asm) | SPI device on the bus row (`uio[4]` CS, `uio[5]` MOSI, `uio[6]` MISO, `uio[7]` SCLK), CPOL 1 / CPHA 1, `reply = prev_mosi ^ 0x5A` (seed `0x5A` across CS windows), MISO tri-stated whenever CS is high (issue #893) | 34 per bit single-byte/CS (38 continuous multi-byte/CS) | 60 | 60 | [`test_firmware_spi_device.py`](../verification/test_firmware_spi_device.py) | [firmware-spi-device 20261225-032115-d0777b2](../verification/records/firmware-spi-device/records/20261225-032115-d0777b2.md) |
| [`i2c_fast`](../firmware/asm/i2c_fast.asm) | I2C controller, Fast-mode budget, write only | 125 per SCL clock (low 70 + high 55) | 245 | 3360 | [`test_firmware_i2c.py`](../verification/test_firmware_i2c.py), [`test_firmware_i2c_ack.py`](../verification/test_firmware_i2c_ack.py) | [firmware-i2c 20261212-024852-420f513](../verification/records/firmware-i2c/records/20261212-024852-420f513.md) |
| [`i2c_std`](../firmware/asm/i2c_std.asm) | I2C controller, Standard-mode budget, write only | 500 per SCL clock (low 258 + high 242) | 245 | 10916 | [`test_firmware_i2c.py`](../verification/test_firmware_i2c.py), [`test_firmware_i2c_ack.py`](../verification/test_firmware_i2c_ack.py) | [firmware-i2c 20261212-024852-420f513](../verification/records/firmware-i2c/records/20261212-024852-420f513.md) |
| [`i2c_fast_sr`](../firmware/asm/i2c_fast_sr.asm) | I2C controller, Fast-mode budget, write + repeated START + read, no pin-dependent branch | 125 per SCL clock (low 70 + high 55) | 152 | 1879 | [`test_firmware_i2c_sr.py`](../verification/test_firmware_i2c_sr.py) | [firmware-i2c 20261212-024843-420f513](../verification/records/firmware-i2c/records/20261212-024843-420f513.md) |
| [`i2c_fast_sr_poll`](../firmware/asm/i2c_fast_sr_poll.asm) | as `i2c_fast_sr`, polls SCL (tolerates clock stretching) | 127 per SCL clock unstretched (low 70 + high 57) | 192 | 1899 | [`test_firmware_i2c_sr.py`](../verification/test_firmware_i2c_sr.py) | [firmware-i2c 20261212-024843-420f513](../verification/records/firmware-i2c/records/20261212-024843-420f513.md) |
| [`i2c_std_sr`](../firmware/asm/i2c_std_sr.asm) | I2C controller, Standard-mode budget, write + repeated START + read, no pin-dependent branch | 500 per SCL clock (low 258 + high 242) | 152 | 5885 | [`test_firmware_i2c_sr.py`](../verification/test_firmware_i2c_sr.py) | [firmware-i2c 20261212-024843-420f513](../verification/records/firmware-i2c/records/20261212-024843-420f513.md) |
| [`i2c_std_sr_poll`](../firmware/asm/i2c_std_sr_poll.asm) | as `i2c_std_sr`, polls SCL (tolerates clock stretching) | 502 per SCL clock unstretched (low 258 + high 244) | 192 | 5905 | [`test_firmware_i2c_sr.py`](../verification/test_firmware_i2c_sr.py) | [firmware-i2c 20261212-024843-420f513](../verification/records/firmware-i2c/records/20261212-024843-420f513.md) |
| [`i2c_target`](../firmware/asm/i2c_target.asm) | I2C **target** at address `0x50` on the DR 0030 bus row (SCL `uio[6]`, SDA `uio[7]`, open-drain): one register, read returns its complement, stretches SCL 513 cycles after a byte with bit 7 set | follows the controller clock; `target_stretch` 513 | 183 | 693 | [`test_firmware_i2c_target.py`](../verification/test_firmware_i2c_target.py) | [firmware-i2c-target 20261224-170741-5eef7d0](../verification/records/firmware-i2c-target/records/20261224-170741-5eef7d0.md) |
| [`ws2812`](../firmware/asm/ws2812.asm) | WS2812 / WS2812B LED data on `uo_out[7]`, GRB pixels from a table in program memory (target-spec row 13) | 63 per bit (T0H 20, T1H 40); reset 15,499 or more | 60 | 377 | [`test_firmware_ws2812.py`](../verification/test_firmware_ws2812.py) | [firmware-ws2812 20261212-033928-420f513](../verification/records/firmware-ws2812/records/20261212-033928-420f513.md) |
| [`ws2812_rx`](../firmware/asm/ws2812_rx.asm) | WS2812 / WS2812B single-wire **receiver** on `ui_in[1]` (idle low): `> 50 us` reset sync, pixel-0 24-bit GRB decode, `(G, R, B)` published on `uo_out[7:0]` with one-hot `G_STB`/`R_STB`/`B_STB` strobes on `uio[5..7]` (`UIO_DIR = 0xE0`), forever (post-DR 0028, issue #905) | bit sample +28 after 3-cycle rising-edge poll (560..620 ns inside 550..650 ns); reset poll 10 x 248 (~49.7 us) | 164 | 196 | [`test_firmware_ws2812_rx.py`](../verification/test_firmware_ws2812_rx.py) | [firmware-ws2812-rx 20261224-092800-41f3658](../verification/records/firmware-ws2812-rx/records/20261224-092800-41f3658.md) |
| [`dali_master`](../firmware/asm/dali_master.asm) | DALI control device, short address zero, direct arc and query with byte result | 20,823–20,837 per observed isolated half-bit | 230 | 3870 | [`test_firmware_dali.py`](../verification/test_firmware_dali.py) | [firmware-dali 20261212-023025-420f513](../verification/records/firmware-dali/records/20261212-023025-420f513.md) |
| [`ps2_device`](../firmware/asm/ps2_device.asm) | PS/2 keyboard/mouse device on `uio[2]` (CLK) and `uio[3]` (DATA), open-drain: sends 0xAA, ACKs and echoes host bytes, abandons a frame the host inhibits (target-spec row 13, stretch column) | clock low about 2,006 and high about 2,035..2,083 cycles; 50 us hold-off about 4,016 | 213 | 951 | [`test_firmware_ps2.py`](../verification/test_firmware_ps2.py) | [firmware-ps2 20261224-095006-7a106c4](../verification/records/firmware-ps2/records/20261224-095006-7a106c4.md) |
| [`ps2_host`](../firmware/asm/ps2_host.asm) | PS/2 keyboard/mouse host on `uio[2]` (CLK) and `uio[3]` (DATA), open-drain: `>= 100 us` CLK-low inhibit + RTS, sends a fresh non-`0xFE` byte each round, receives and verifies the device's echoed reply on `uo_out`, retries on `0xFE`/timeout (issue #903, epic #888) | 7,000-cycle inhibit + 1,000-cycle RTS (`160 us` total CLK low at 50 MHz); 64,000-cycle per-edge timeout | 235 | 1675 | [`test_firmware_ps2_host.py`](../verification/test_firmware_ps2_host.py) | [firmware-ps2-host 20261224-095006-7a106c4](../verification/records/firmware-ps2-host/records/20261224-095006-7a106c4.md) |
| [`dmx512_tx`](../firmware/asm/dmx512_tx.asm) | DMX512 (USITT DMX512-A) universe transmitter on `uo_out[0]` through an external RS-485 transceiver: BREAK, mark-after-break, 0x00 start code, then 512 channel slots, forever (multi-protocol extra credit, issue #445) | 200 per bit 8N2 (slot 2,200); BREAK 4,609; mark-after-break 605 | 90 | 7873 | [`test_firmware_dmx512.py`](../verification/test_firmware_dmx512.py) | [firmware-dmx512 20261212-024745-420f513](../verification/records/firmware-dmx512/records/20261212-024745-420f513.md) |
| [`dmx512_rx`](../firmware/asm/dmx512_rx.asm) | DMX512 (USITT DMX512-A / E1.11) **receiver** on `ui_in[1]` (the RS-485 transceiver's R output): idle BREAK hunt (~3,000 cycles nominal, rejects <= 2,988, accepts >= 3,004), fresh 2,400-cycle low poll after a failed first stop, MAB rising-edge arm within 6 cycles, `0x00` start-code & dual stop-bit verification, channels 1..3 published on `uo_out[7:0]` (`dmx512_rx_result`) with 2-cycle one-hot push-pull strobes on `uio[5..7]`, forever (post-DR 0028 addition, issue #906) | 200 per bit 8N2 (samples +99 start, +299..+1,699 data, +1,899 stop 1, +2,096 stop 2); BREAK poll 12 x 250 = 3,000 | 158 | 2840 | [`test_firmware_dmx512_rx.py`](../verification/test_firmware_dmx512_rx.py) | [firmware-dmx512-rx 20261226-123240-a18ead7](../verification/records/firmware-dmx512-rx/records/20261226-123240-a18ead7.md) |
| [`nec_ir`](../firmware/asm/nec_ir.asm) | NEC infrared remote transmitter on `uo_out[7]` through a transistor to an IR LED: 38 kHz-class carrier, leader, 32 pulse-distance bits from a one-word-per-bit table, final mark, 60 ms idle, forever; the receiver-module input `ui_in[4]` is board wiring (multi-protocol extra credit, issue #448; the RX decode is `nec_ir_rx` below) | carrier 1,316/period (439 high); leader 449,195 + 225,000; marks 28,075; spaces 28,125 / 84,375; idle 3,000,000 | 164 | 10941 | [`test_firmware_nec_ir.py`](../verification/test_firmware_nec_ir.py) | [firmware-nec-ir 20261212-024954-420f513](../verification/records/firmware-nec-ir/records/20261212-024954-420f513.md) |
| [`nec_ir_rx`](../firmware/asm/nec_ir_rx.asm) | NEC infrared remote **receiver** on `ui_in[4]` (the demodulating receiver module's envelope, idle high): leader/repeat classifier, 32 mid-space samples, on-frame complement checks; each valid frame publishes its address byte then command byte on `uo_out` (the `nec_ir_rx_result` phase), repeats / bad complements / truncated, leader-only or overlong frames write nothing (multi-protocol extra credit, issue #488) | leader-width probe 100,000 (hunt) / 100,152 (fe); frame/repeat split 125,000; bit sample 40,783 (fe) / 40,781 (wh) after observed mark end (decision interval 30,938..50,625); 1-space silence check 97,267 (fe) / 97,265 (wh) | 139 | 3301 | [`test_firmware_nec_ir_rx.py`](../verification/test_firmware_nec_ir_rx.py) | [firmware-nec-ir-rx 20261212-025457-420f513](../verification/records/firmware-nec-ir-rx/records/20261212-025457-420f513.md) |
| [`swd_probe`](../firmware/asm/swd_probe.asm) | SWD debug **probe** (host) on `uio[2]` (SWCLK) and `uio[3]` (SWDIO), push-pull with SWDIO released at each turnaround: line reset, 0xE79E switch, then IDCODE read, SELECT and TAR writes, the posted AP DRW read and the DP RDBUFF read of one AP memory word (table-driven; reported sample-by-sample on `uo_out`; multi-protocol extra credit, issues #452 and #500) | SWCLK high/low 1/3 (resets), 7/2 (switch, requests, write data), response high 1; 356 rising edges | 256 | 261 | [`test_firmware_swd.py`](../verification/test_firmware_swd.py) | [firmware-swd 20261227-214102-a9a091e](../verification/records/firmware-swd/records/20261227-214102-a9a091e.md) |
| [`modbus_rtu`](../firmware/asm/modbus_rtu.asm) | Modbus RTU server (slave 0x11, functions 0x03 and 0x06, two holding registers), 8N2, RX `ui_in[1]`, TX `uo_out[0]`, driver enable `uo_out[1]` through an external RS-485 transceiver (multi-protocol extra credit, issue #446) | 434 per bit (115,207-class baud at the unconfirmed 50 MHz) | 236 | 4540 | [`test_firmware_modbus.py`](../verification/test_firmware_modbus.py) | [firmware-modbus 20261224-173736-565765d](../verification/records/firmware-modbus/records/20261224-173736-565765d.md) |
| [`modbus_client`](../firmware/asm/modbus_client.asm) | Modbus RTU client on the bus row (writes holding register 0 of slave 0x11 with 0x06, reads it back with 0x03, resends until a good reply), 8N2, driver enable `uio[4]`, TX `uio[5]`, RX `uio[6]` through an external RS-485 transceiver (issue #893) | 434 per bit (115,207-class baud at the unconfirmed 50 MHz) | 215 | 4382 | [`test_firmware_modbus_client.py`](../verification/test_firmware_modbus_client.py) | [firmware-modbus-client 20261224-175046-07575ee](../verification/records/firmware-modbus-client/records/20261224-175046-07575ee.md) |
| [`can_2a`](../firmware/asm/can_2a.asm) | CAN 2.0A node on `uo_out[0]` (CAN_TXD) and `ui_in[0]` (CAN_RXD) through an external CAN transceiver: transmits a standard data frame (ID 0x5A5, DLC 3) with bitwise arbitration and retransmission, receives a DLC-3 frame with de-stuffing, the remainder-zero CRC-15 check and a conditional dominant ACK (multi-protocol extra credit, issue #450) | 400 per bit, sample point 300 (75%); SOF poll 11; idle detect 20 recessive bits | 253 | 8851 | [`test_firmware_can.py`](../verification/test_firmware_can.py) | [firmware-can 20261226-223819-0e98092](../verification/records/firmware-can/records/20261226-223819-0e98092.md); two copies on one bus, issue #871: [20261226-224307-0e98092](../verification/records/firmware-can/records/20261226-224307-0e98092.md) |
| [`can_peer`](../firmware/asm/can_peer.asm) | CAN 2.0A peer that holds a conversation (issue #885): on the DR 0030 bus row (`CAN_RXD` `uio[6]` = W2, `CAN_TXD` `uio[5]` = W1, `UIO_DIR = 0x20`), never transmits first, waits 4,800 consecutive recessive cycles (12 bit times) at start and after any stuff, CRC-15, CRC-delimiter, arbitration or missing-ACK fault, then receives each valid `REQ_ID = 0x321` (`DLC = 1`) frame, drives dominant ACK, and replies with `REP_ID = 0x322` (`DLC = 1`) carrying `(rx_byte + 1) & 0xFF`, forever | 400 per bit, sample point 300 (75%); idle gate 4,800 cycles (240 x 20-cycle polls) | 220 | 3154 | [`test_firmware_can_peer.py`](../verification/test_firmware_can_peer.py) | [firmware-can-peer 20261228-223256-55c50b8](../verification/records/firmware-can-peer/records/20261228-223256-55c50b8.md) |
| [`can_sender`](../firmware/asm/can_sender.asm) | The CAN peer's matching sender (issue #885): transmits `REQ_ID = 0x321` (`DLC = 1`) starting at `0xFE`, drives dominant ACK on valid `REP_ID = 0x322` replies, pulses `uo_out[1]` (good) and advances `v <- (v + 1) & 0xFF` on each verified reply, and pulses `uo_out[0]` (failed) and resends `v` after a 5,000-cycle reply timeout or a bad-CRC / wrong-byte reply, forever | 400 per bit, sample point 300 (75%); reply timeout 5,000 cycles (12.5 bit times) | 248 | 3196 | [`test_firmware_can_peer.py`](../verification/test_firmware_can_peer.py) | [firmware-can-peer 20261228-223256-55c50b8](../verification/records/firmware-can-peer/records/20261228-223256-55c50b8.md) |
| [`i2s_tx`](../firmware/asm/i2s_tx.asm) | I2S (Philips) stereo audio transmitter on `uo_out[6]` (BCLK), `uo_out[5]` (WS) and `uo_out[7]` (SD) to an external 3-wire I2S DAC (TI PCM5102A): 16-bit samples in 32-BCLK slots (64 BCLK/frame), one-BCLK WS-to-MSB delay, streaming a 16-frame table in program memory forever (multi-protocol extra credit, issue #451) | 16 per BCLK (8 low + 8 high); 512 per slot; 1,024 per frame | 256 | 306 | [`test_firmware_i2s.py`](../verification/test_firmware_i2s.py) | [firmware-i2s 20261212-024836-420f513](../verification/records/firmware-i2s/records/20261212-024836-420f513.md) |
| [`i2s_rx`](../firmware/asm/i2s_rx.asm) | I2S (Philips) stereo audio **receiver** on `ui_in[2]` (`RX_WS`), `ui_in[3]` (`RX_BCLK`) and `ui_in[4]` (`RX_SD`): mid-stream WS-edge synchronization, one-BCLK WS-to-MSB delay, 16-bit signed stereo recovery in 32-BCLK slots, publishing `(L_HI, L_LO, R_HI, R_LO)` on `uo_out[7:0]` (`i2s_rx_result`) with 1-cycle pre-setup and 2-cycle active-high one-hot push-pull byte strobes on `uio[4..7]`, forever (post-DR 0028, issue #907) | 16 per BCLK (8 low + 8 high; 35%–65% duty); 512 per slot; 1,024 per frame | 250 | 250 | [`test_firmware_i2s_rx.py`](../verification/test_firmware_i2s_rx.py) | [firmware-i2s-rx 20261224-101026-41f3658](../verification/records/firmware-i2s-rx/records/20261224-101026-41f3658.md) |
| [`onewire_master`](../firmware/asm/onewire_master.asm) | 1-Wire bus master on `uio[3]` (DQ, open-drain), one DS18B20: reset + presence, Read ROM and Read Scratchpad with the Dallas CRC-8 checked, Convert T polled, temperature + status published on `uo_out` (multi-protocol extra credit, issue #447) | reset low 24,002; write-1 low about 102, write-0 low about 3,077; read low about 99, sample about 449 after the fall; slot 3,019..3,332 fall to fall | 252 | 9356 | [`test_firmware_onewire.py`](../verification/test_firmware_onewire.py) | [firmware-onewire 20261224-113255-b310f09](../verification/records/firmware-onewire/records/20261224-113255-b310f09.md) |
| [`onewire_device`](../firmware/asm/onewire_device.asm) | 1-Wire DS18B20 temperature-sensor device on `uio[3]` (DQ, open-drain): endless loop (0 `HALT`), silent until >= 480 us reset low, presence pulse, Read ROM (`0x33`), Skip ROM + Convert T (`0x44`), and Skip ROM + Read Scratchpad (`0xBE`) with temperature advancing +0.3125 C per read and live DR 0015 P1 CRC-8/MAXIM (issue #904) | reset accept 23,976 (21-cycle poll); presence delay about 1,503, low 6,003; write sample about 1,505 after fall; read-0 hold about 1,259 | 239 | 1708 | [`test_firmware_onewire_device.py`](../verification/test_firmware_onewire_device.py) | [firmware-onewire 20261224-114116-b310f09](../verification/records/firmware-onewire/records/20261224-114116-b310f09.md) |
| [`usb_ls_tx`](../firmware/asm/usb_ls_tx.asm) | Low-Speed USB 1.1 transmitter on `uo_out[0]` (`USB_DP`, D+) and `uo_out[1]` (`USB_DM`, D-): `SETUP` token (ADDR `0x3F`, ENDP `0`, live P1 CRC-5 `0x0E`) + `DATA0` 8-byte `GET_DESCRIPTOR` payload (`80 06 FF 01 00 00 12 00`, live P1 CRC-16 `0xFBF4`) with P2 NRZI zero-toggles, live 6-ones bit stuffing, and 2-bit `SE0` EOPs (DR 0015 P1 + P2) | 33 per bit (+1.0101% vs 1.50 Mbit/s at the unconfirmed 50 MHz); EOP `SE0` 66; idle `J` 165 | 247 | 1352 | [`test_firmware_usb_ls.py`](../verification/test_firmware_usb_ls.py) | [firmware-usb-ls 20261228-182734-13007e6](../verification/records/firmware-usb-ls/records/20261228-182734-13007e6.md) |
| [`host_supervisor`](../firmware/asm/host_supervisor.asm) | Live Engine 0 UART host-command supervisor on `ui_in[1]` (RX) and `uo_out[0]` (TX): stop-and-wait 8N1 framed command link (`0xA5` sync, command/complement, DR 0015 P1 `CRC-16/XMODEM`, `ACK`/`NAK` reply) to stop/start, hot-load (`SEC_PM_LO`), re-mask (`PIN_UO_MASK`/`PIN_UIO_MASK`), and exchange mailbox bytes (`MBOX_DATA`/`MBOX_STATUS`) with secondary Engines 1..3 without reset (DR 0027, issue #944) | 50 per bit (1,000,000 baud at the unconfirmed 50 MHz) | 248 | 466 | [`test_firmware_host_supervisor.py`](../verification/test_firmware_host_supervisor.py) | [firmware-host-supervisor 20261225-225734-a509c0b](../verification/records/firmware-host-supervisor/records/20261225-225734-a509c0b.md) |
| [`eth_10bt_p`](../firmware/asm/eth_10bt_p.asm) | 10BASE-T transmit, `TD+` on `uo_out[0]` from Engine 0, in lockstep with `eth_10bt_n` on Engine 1: 10 Mbit/s Manchester frame (preamble, SFD, broadcast IPv4/UDP, live P1 CRC-32 FCS, TP_IDL), through an external magnetics interface; repeats about every 14 ms (DR 0029, Proposed) | 6 per bit, 3 per Manchester half-bit, at 60 MHz | 216 | 499 | [`test_multi_engine_eth_10bt.py`](../verification/test_multi_engine_eth_10bt.py) | [post-layout-sdf-regression 20261229-031012-c0f585f](../verification/records/post-layout-sdf-regression/records/20261229-031012-c0f585f.md) |
| [`eth_10bt_n`](../firmware/asm/eth_10bt_n.asm) | 10BASE-T transmit, `TD-` on `uio[0]` from Engine 1 (push-pull, `UIO_DIR = 0x01`): the complemented schedule of `eth_10bt_p` | 6 per bit, 3 per Manchester half-bit, at 60 MHz | 209 | 488 | [`test_multi_engine_eth_10bt.py`](../verification/test_multi_engine_eth_10bt.py) | [post-layout-sdf-regression 20261229-031012-c0f585f](../verification/records/post-layout-sdf-regression/records/20261229-031012-c0f585f.md) |
| [`supervisor`](../firmware/asm/supervisor.asm) | Engine 0 multi-engine SPI-flash runtime loader (DR 0027 / DR 0030, issue #866): bootstraps Slot 1 into Engine 1 (`PIN_UIO_MASK = 0x00`), polls mailbox `MBOX_STATUS` bit 7 / `MBOX_DATA` for `(target, slot)` commands, streams 256 words + word 256 CRC-16/XMODEM over SPI `0x03` READ on `uio[0..3]` into stopped target SRAM (`SEC_PM_LO`), refuses bad or `0x0000` CRCs with `uio_oe[7:4] == 0`, assigns `PIN_UIO_MASK = 0xF0` (`W0..W3`), and starts target (`ENG_CTRL`) | 52,495 core cycles mailbox send to target first instruction (SPI read 11 per bit) | 188 | 204 | [`test_firmware_supervisor.py`](../verification/test_firmware_supervisor.py) | [firmware-supervisor 20261224-191558-732e32e](../verification/records/firmware-supervisor/records/20261224-191558-732e32e.md) |
| [`classify_rules`](../firmware/asm/classify_rules.asm) | Engine 1 passive multi-protocol rules-based bus classifier (DR 0027 / DR 0030, issue #867): samples unknown traffic on `uio[7:4]` (`W0..W3`) with zero `UIO_DIR`/`UIO_OD`/`UIO_OUT` writes (`uio_oe[7:4] == 0`), classifies `uart` (`0x02`), `can` (`0x04`), `i2c` (`0x05`), `spi` (`0x06`), `ws2812` (`0x80`), or `unknown` (`0xC0`), posts verdict to Engine 0 via `MBOX_DATA` (mirrored on `UO_OUT`), and executes `HALT` (`1,400/1,400` exact `(answer, commit_ns)` match vs `classifier/rules.py`) | poll loop 11 (+4 glitch confirm); fastest verified: SPI 6.25/SCLK, CAN 50/bit, WS2812 62.5/bit, UART 108.5/bit, I2C 125/SCL | 236 | 243 | [`test_firmware_classify_rules.py`](../verification/test_firmware_classify_rules.py) | [firmware-classify-rules 20261226-224403-0e98092](../verification/records/firmware-classify-rules/records/20261226-224403-0e98092.md) |
| [`classify_learned`](../firmware/asm/classify_learned.asm) | Engine 1 passive learned unknown-bus classifier (DR 0030, issue #868): samples `uio[7:4]` (`W0..W3`, `uio_oe == 0x00`) into `PM[243..255]`, scores a 21-column packed ternary score table (`27` words = `54 B`), posts DR 0030 mailbox verdict byte (`0x02`/`0x04`/`0x05`/`0x06`/`0x80`/`0xC0`) to Engine 0, mirrors on `uo_out`, and `HALT`s | 14 per bit (NRZ burst capture); 7 per quiet poll | 243 | 250 | [`test_firmware_classify_learned.py`](../verification/test_firmware_classify_learned.py) | [firmware-classify-learned 20261226-224403-0e98092](../verification/records/firmware-classify-learned/records/20261226-224403-0e98092.md) |
| [`jtag_probe`](../firmware/asm/jtag_probe.asm) | IEEE 1149.1 JTAG controller (probe/host) on the Digilent 6-pin upper `uio` row (`TMS = uio[0]`, `TDI = uio[1]`, `TDO = uio[2]`, `TCK = uio[3]`; `UIO_DIR = 0x0B`): `Test-Logic-Reset` (5 `TMS=1` rises), 32-bit `IDCODE` read, 16-bit all-ones `BYPASS` IR load (`MAX_IR_LEN = 16`), and 9-bit `0x4B` `BYPASS` DR scan streamed onto `uo_out` (issue #859) | Peak navigation TCK 2 cycles (25 MHz at the assumed 50 MHz core clock). Steady IDCODE/IR and BYPASS DR scans take 9 and 17 cycles/TCK. TCK is high for 1 cycle. TDO is sampled 4..6 cycles after the fall and 4..10 before the rise (77 rising edges). | 128 | 128 | [`test_firmware_jtag.py`](../verification/test_firmware_jtag.py) | [firmware-jtag 20261226-075711-9570eec](../verification/records/firmware-jtag/records/20261226-075711-9570eec.md) |
| [`demo_roundtrip`](../firmware/asm/demo_roundtrip.asm) | none (assembler and load-phase round-trip coverage program) | n/a | 27 | 30 | [`test_firmware_roundtrip.py`](../verification/test_firmware_roundtrip.py) | [firmware-assembler-roundtrip 20261224-160829-f32faa8](../verification/records/firmware-assembler-roundtrip/records/20261224-160829-f32faa8.md) |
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
[RTL evidence record](../verification/records/firmware-host-txn/records/20261228-192912-23ed0fd.md)
lists the image digest and result of every request.

Notes, all from the cited records:

- UART: the RTL TX waveform has a 50-cycle bit period and 0.000 % drift
  against the programmed period (target-spec row 10). Connector timing
  also depends on the reference clock, pad and package.
- SPI: at a 50 MHz core clock, all four modes transmit at 12.5 MHz
  (4 cycles/bit) and retain the received byte at 5 MHz (10 cycles/bit).
  The independent model decoded both data streams byte-exactly. In every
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
- With ideal pull-ups and a nominal 20 ns clock period, the sampled I2C transfers
  passed the applicable controller timing checks in [target-spec row 12](../spec/target-spec.md#rows)
  (UM10204 Rev. 7.0, Table 11). The `_sr` images meet the repeated-START setup
  minimum (`t_SU;STA`) in exactly 30 cycles in Fast mode and 235 in Standard mode.
  The `_sr` transfer decodes `data=[0x5a, 0xa1, 0xb4]`,
  `acks=[True, True, True, False]` and publishes `0xB4` on `uo_out`.
  Since #125 the reference model checks each data/ACK clock against the mode's
  minimum SCL period. The fixed-count write and repeated-START images use
  500 cycles (10,000 ns) in Standard mode and 125 cycles (2,500 ns) in Fast
  mode. Without stretching, `i2c_std_sr_poll` takes 502 cycles (10,040 ns)
  and `i2c_fast_sr_poll` takes 127 cycles (2,540 ns). A finite pull-up rise
  time or a peripheral holding SCL low can extend either polling period. [Sampled digital results](data/silicon_assurance_summary.json)
  The only data-dependent branches are the sanctioned ACK/poll handshakes, which the
  assembler reports as warnings (1 per write-only image, 10 per `_poll`
  image).

  Row 12 remains unmet. In the ngspice pad audit, the Standard-mode
  258-low/242-high clock at 50 MHz missed the 4,000 ns SCL-high minimum
  at slow, typical and fast corners on two loads within the 1,000 ns rise-time
  limit: 3,715.3–3,726.5 ns at 4.7 kΩ / 200 pF and 3,797.1–3,819.2 ns at
  2.2 kΩ / 400 pF. The Fast-mode 70/55 clock passed all nine loads within
  its 300 ns rise-time limit at all three corners. This simulation drove
  the pad with a periodic clock. Per-image START, STOP and clock margins on
  the four-engine submission with finite rise and fall times remain open.
  [Pad audit](data/spice_pad_audit.json#L1320) · [Firmware timing follow-up (#821)](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/issues/821)
- The SPI images set `UIO_DIR` to `0x0B` (CS, MOSI and SCLK push-pull)
  right after writing their idle image; the I2C images set `UIO_OD` to
  `0x0C` (SCL and SDA open-drain) right after releasing both lines. The
  SPI and I2C benches run on a pad model
  ([`uio_pads.py`](../verification/uio_pads.py),
  [record](../verification/records/uio-pad-model/records/20261212-034011-420f513.md))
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
  netlist, zero-delay ([gate-level record](../verification/records/firmware-ws2812-gate-level/records/20261222-101101-e1840b6.md)). Three mutant programs (a
  short T1H, a dropped bit, a short reset) are rejected. In the separate
  routed SDF run, the checker decoded eight GRB pixels with zero reported
  pulse-timing violations at each corner. WS2812 supplies the primary
  example for ratified row 13. [WS2812 evidence](submission/row13-ws2812.md)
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
  ([record](../verification/records/firmware-ps2/records/20261224-095006-7a106c4.md)) and on the LibreLane netlist, zero-delay
  ([gate-level record](../verification/records/firmware-ps2-gate-level/records/20261224-101659-7a106c4.md)): CLK low 40.12 to 40.14 µs and CLK high 40.70
  to 41.66 µs (limits 30 to 50), data change 20.34 µs before the falling edge
  (5 to 25), hold-off 80.2 µs or more (50), all at the 20 ns target clock.
  Eight negative controls (no inhibit check, a short hold-off, no ACK, late
  and early data, even parity, push-pull pads, an unchecked host parity) are
  rejected. Only the timing on the two lines is graded; the keyboard and mouse
  command sets are not implemented, and the model does not cover a host that
  never releases DATA after the ACK. PS/2 supplies the stretch example.
  Row 13 remains unmet pending silicon clock and pad measurements.
  [PS/2 evidence](submission/row13-ps2.md)

  The pins are the standard I2C Pmod row, so
  an I2C-wired board needs no jumper; the pad model has zero delay and ideal
  pull-ups, so no pull-up rise time is claimed.

## How to run a protocol

Prerequisites for the Python-only steps: Python 3 (>= 3.9), nothing else.
The simulation steps use Icarus and the fleet `klt` release. Run
`./scripts/setup-env.sh` to install `klayout-tools` (see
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
   1..256 words; blank lines are skipped and anything else that is not
   exactly four hex digits, an empty file, or more than 256 words is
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
   `protocol_program_memory` and reads every word of all 16 committed
   application images, a 1-word image, the 256-word boundary and a reload
   back through the fetch port; `verification/request-loadseq-top.json`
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

## Pins

Target-spec row 5 fixes the pin budget. DR 0028 ratified the protocol pin
roles in DR 0010, including the SPI and I2C assignments from #155 and UART
receive from #178. [Protocol pin roles](../spec/decision-records/0010-protocol-pin-roles.md)

The top-level RTL (`src/tt_um_2amlogic_protocol_emulator.v`) defines the following signals.

| Pin | Role |
|---|---|
| `ui_in[7]` | MODE: high across `rst_n` release selects load phase; low runs the boot ROM |
| `ui_in[6:5]` | straps, read once by the boot ROM's program when MODE is low at reset (`00`/`11` UART load, `01` SPI-flash boot, `10` warm start). The read is an ordinary `IN`, not strap hardware; a loaded program sees these as plain input bits |
| `ui_in[0]` | serial program data in load phase, MSB first (no run-phase role; UART RX is `ui_in[1]`) |
| `ui_in[1]` | serial-load phase (MODE high at reset, until it drops): selects which `PM_CRC` byte `uo_out` shows (0 = low, 1 = high). Otherwise an ordinary input read by `IN`; the boot ROM's UART load (strap `00`) uses it as RX |
| `uo_out[7:0]` | serial-load phase: the selected `PM_CRC` byte. Run phase (including the boot ROM, whose UART TX is `uo_out[0]`): written by `OUT`. 0 in reset |
| `uio_oe[7:0]` | set by firmware: `UIO_OD[n]` → open-drain (`uio_oe[n]` is the complement of the port-11 bit a program wrote with `OUT`), else `UIO_DIR[n]` → push-pull, else input. **0 after reset**: every bidirectional pin is an input until a program writes `UIO_DIR` or `UIO_OD` |
| `uio_out[7:0]` | the pad data: the port-11 register written by `OUT`, except on an open-drain pin, where it is tied to 0 so the pad can only pull low or release ([DR 0020](../spec/decision-records/0020-open-drain-pad-data-tied-low.md)). Reaches a pin only where `uio_oe` enables it |

The committed firmware uses these pins for each protocol family.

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
The routed-netlist results below cover the core boundary. Connector timing
still requires silicon measurements.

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

## Evidence not yet in hand

- **Tiny Tapeout LibreLane flow.** The routed-netlist SDF regression of the
  submitted 8×4 4-engine + owl emblem core ([record](../verification/records/post-layout-sdf-regression/records/20261213-135200-1e8d71c.md),
  LibreLane run 48902157729 at `5566c9eb5`, with DR 0027's 4 homogeneous protocol engines, `tt_2am_owl_emblem`, DR 0015's P1 and P2, the UART-load boot ROM with its count-complement check, the load check's readout, DR 0020's open-drain pad data and #261's SRAM `A_DOUT` buffers) passes at all three corners: 12 of the core
  bench's 13 tests pass and the white-box flag test is skipped (it reads
  core internals a flattened netlist does not have), so the C flag has no
  post-layout evidence; the five-offset reset-release sweep also passes 15/15. One of the 12 grades the load check's readout every
  cycle of a serial load: `uo_out` shows the `PM_CRC` byte `ui_in[1]`
  selects, and 0 in reset and after the MODE drop. The bench runs at the flow's own constraint: a
  20 ns clock, inputs changed 4 ns after each edge, outputs read 4 ns
  before the next. The SRAM runs as a zero-delay model there (its read
  timing is LibreLane STA evidence only), setup/hold is checked only
  against the cell models' 0 ns placeholder limits, not the SDF's
  characterised ones.
  The klt protocol suite runs four firmware benches with delays ([protocol record](../verification/records/post-layout-sdf-regression/records/20261229-031014-c0f585f.md)): UART TX (6 rates),
  UART RX (3 rates), SPI modes 0-3 and the I2C write / repeated-START / read / clock-stretch
  programs (including the 70/55 Fast-mode `t_LOW` split) pass at all three corners, with every run-phase output transition measured
  1.01 to 2.70 ns after the clock pin edge with the submission PDK (`e73adb404573`). On the I2C run the open-drain pads
  only ever pull low. On the netlist before DR 0020 the same run fails at
  every corner: `uio_out` reached the pins 50 to 210 ps before `uio_oe` and
  the pads drove SCL and SDA high for that window on each release (issue
  #244). These measurements are at the routed core boundary. In the separate
  silicon-assurance suite, PS/2 and WS2812 each passed at all three SDF corners
  in Track 1. Track 2 passed 27/27 boot cases and 30/30 reset-release cases
  (ten offsets at three corners). [Silicon-assurance scorecard](silicon-assurance-audit.md#executive-scorecard)

  LibreLane timing and area evidence on the 8×4 (`1724.16 × 710.64 µm`) allocation is in
  [`librelane-corner-timing`](../verification/records/librelane-corner-timing/records/20261212-021620-420f513.md):
  zero setup, hold, max-slew, max-capacitance and max-fanout violations at all three corners at 20 ns, with the
  worst setup slack +6.71 ns at the slow corner (the binding path is an SRAM read into address/decode)
  and the worst hold slack +0.069 ns at the fast corner. Buffering each SRAM `A_DOUT[15:0]` bit with `sg13cmos5l_buf_4` under `SYNTHESIS` (#261) eliminates the SRAM output max-capacitance dependency by construction.
  The placed standard-cell area on the 8×4 die is 231,693 µm² (16,892 instances, 22.73 % stdcell util; LibreLane flow), 34.80 %
  of the 8×4 core (`1,208,170 µm²` in the [LibreLane final metrics](../verification/records/librelane-corner-timing/artifacts/20261212-021620-420f513/final-metrics.json), field `design__core__area`) together with the four 28,127 µm² SRAM macros and the passive `tt_2am_owl_emblem` artwork macro (`188,713 µm²` total macro area).
  The standalone klt synthesis baseline (Yosys 0.71+post) reports 9,974
  instances and 144,591 µm² of standard cells. Synthesis for the independent
  klt placement run (Yosys 0.67+post) reports 9,735 instances and
  145,623.90 µm² of standard cells. Both instance counts include the five macros.
  [Standalone synthesis baseline](../verification/records/synthesis-baseline/records/20261212-021610-420f513.md) ·
  [Placement-run synthesis results](../verification/records/die-area-baseline/artifacts/20261213-152328-9049965/die-area-par-results.json)
  Firmware, the control-space, boot-ROM, SPI-flash-boot, UART-load, primitive and load-integrity benches on that 8×4 netlist at zero delay:
  [`firmware-gate-level`](../verification/records/firmware-gate-level/records/20261213-222450-046eb56.md).
  A separate SDF bench ran the two 10BASE-T transmit images at a 16,666 ps
  (60 MHz) clock at all three corners. [10BASE-T record](../verification/records/post-layout-sdf-regression/records/20261229-031012-c0f585f.md)
- **klt synthesis and timing.** `klt sta` now runs on the macro-backed 8×4 design
  post-route: def mode (OpenSTA) over the flow-of-record 8×4 routed DEF with the
  run's single nominal-RC extracted SPEF and timing-endpoint-complete 42-port final-SDC
  boundary constraints reports 0 setup and 0 hold violations at the three
  corners, agreeing with LibreLane's post-route analysis on the timing verdict
  ([record](../verification/records/sta-corner-sweep/records/20261212-021630-420f513.md);
  electrical DRV rules such as `set_max_fanout 16`, `set_clock_transition 0.15` and `set_timing_derate` are not applied by `klt sta`).
  A residual numeric offset (klt the more optimistic; the SDC's derates and
  clock transition omitted by `klt sta`'s request schema, klayout-tools #7025 → #7014/#7015)
  is recorded as a finding in the same record, not merged
  away; the earlier pre-CTS, pre-route netlist estimate's hold failure is
  superseded history. The klt place-and-route leg stops at placement (#389).
- **Silicon:** none.
- **Pads.** The digital I2C bench uses a logical, zero-delay pad model to
  check when `uio_oe` pulls each line low or releases it. Track 3 separately
  simulated the CMOS5L pad cells with external pull-ups and bus capacitance.
  In 9 of 15 resistor/load pairs, the worst 30%–70% rise time across three
  corners met the 300 ns Fast-mode limit. Silicon pad measurements remain open.
  [Digital pad bench](../verification/records/uio-pad-model/records/20261212-034011-420f513.md) ·
  [Track 3 pad audit](silicon-assurance-audit.md#key-analog--protocol-pad-findings)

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
network (or a 3.3 V USB transceiver); USB RX and 10BASE-T remain deferred per
DR 0015 (DR 0011 holds the current-ISA baseline).

**SPI pad timing.** At a 50 MHz core clock the firmware transmits at up to
12.5 MHz and retains received data at up to 5 MHz. Track 3 simulated the
12.5 MHz push-pull waveform with 15–50 pF loads across three corners.
The achievable connector rate still requires a silicon measurement.
[Track 3 pad audit](silicon-assurance-audit.md#key-analog--protocol-pad-findings)

### An instrument built around this chip (concept, 2026-12-27)

[workbench-io](https://github.com/2AMLogic/workbench-io) is a separate
open-hardware project that uses this design as its engine. It is planned as an
instrument that talks to a circuit board over I2C, SPI, SWD, JTAG and UART at
the board's own voltage, and adds slow analog output. Changing the program
changes the protocol on the same pins. The emulator sits on a small
daughterboard, so the first version can run this design unmodified on an FPGA,
and a packaged chip can replace it later.

**It is a concept: nothing in it has been designed in detail, built or
tested.** The [concept document](https://github.com/2AMLogic/workbench-io/blob/main/docs/concept.md)
lists the open questions. It is not part of this submission's evidence, and no
claim here depends on it.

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
