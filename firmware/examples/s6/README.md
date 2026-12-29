# S.6 firmware examples

These four images target the [DR 0039 candidate](../../../spec/decision-records/0039-second-buffer-pin-change-capture-and-watch-timer.md)
at 50 MHz. Each image fits in page 0. The two channel images run together.
Use the [register reference](../../../docs/submission/architecture.md#capturing-a-stream-while-another-engine-reads-it)
for the capture and timer settings.

## Run the checks

Run the following from the repository root. The Python checks reassemble
each source, compare both checked-in outputs and decode the fixture signals
from the instruction model. The two KLT commands run RTL simulations.

```sh
python3 firmware/tools/test_s6_examples.py
out=$(mktemp -d)
klt functional-verification verification/request-s6-dr0039.json --outdir "$out/examples"
klt functional-verification verification/request-capture-watch-model.json --outdir "$out/capture"
```

The [pin-only bench](../../../verification/test_s6_pins.py) uses the same
[loopback program](../../../fpga/icepi_zero/examples/s6_buffer_loopback.asm)
as the two FPGA boards. It also tests a reply at the timeout boundary.
Run it from the repository root with Icarus and cocotb.

```sh
(cd test && PYTHONPATH=../verification make -B COCOTB_TEST_MODULES=test_s6_pins)
```

For a zero-delay gate simulation, set `PDK_ROOT` and append
`GATES=yes GATE_LEVEL_NETLIST=/absolute/path/to/top.v` to the make command.
The simulated pin delay is counted in clock cycles. Neither run measures
analog pad timing.

## Listen on two pins

Load [channel A](s6_dual_channel_a.asm) into engine 0 and
[channel B](s6_dual_channel_b.asm) into engine 2. Engine 0 configures both
recorders and starts engine 2. Drive six changes on each of `UIO[4]` and
`UIO[6]` after both channels are armed. Space changes on the same pin by
at least two clocks. Each pin has its own ring. Simultaneous edges produce
two independent records with matching timestamps.

Each consumer increments its own output nibble after reading a record.
When both reach six the output is `0x66`. The counters show software
progress. They can lag behind capture. The example only compares the low
pointer bytes because the run is bounded to six records per channel.

## Record and play back a message

Load [the archive](s6_message_archive.asm) into engine 0. Buffer 1 stays
free. On `UI_IN`, hold `0x94` for 14 clocks, zero for 10, `0x8A` for 48,
then zero for 10. This writes tag 1 and payload `0x4A`. The program emits
the count on `UO_OUT`. Repeat with `0xAA` and `0x85` to store tag 2 and
payload `0xA5`. Expect counts 1 and 2.

Hold `0xF0` to query slot 0. The output shows header `0x14` for one clock,
payload `0x4A` for four, CRC-8 `0xF1` for one, then the low timestamp byte
until reset. Sample by clock so repeated bytes remain visible. The query
halts the program. An unwritten slot gives `0xFF`.

The archive stores 512 two-word messages in a ring. The query nibble
addresses physical slots 0–15. Message 513 replaces slot 0. The 8-bit
commit count wraps twice per lap, so it cannot by itself tell whether a
slot has been written.

## Try three exchanges on a known fixture

[The probe](s6_auto_adapt_tx.asm) tries the same byte, `0xA5`, on three
interfaces. Its first step actively drives push-pull pins. Connect it only
to a compatible fixture. A mismatch flag cannot prevent drive conflicts.
This is an active exchange with a defined peer, distinct from passive
protocol identification.

| Step | Pins | Peer behavior | Successful result |
|---|---|---|---|
| SPI mode 0 | `UIO[3:0]` = SCLK, MISO, MOSI, CS active low | MISO changes during the window and stable push-pull outputs read back correctly | `0x12` |
| I²C write | `UIO[3:2]` = SDA, SCL with pull-ups | Idle bus, address `0x52` and payload both acknowledged, no clock stretching | `0x22` |
| UART 8N1 | `UO[0]` TX, `UIO[4]` RX | Receive at 10 clocks per bit. Reply with `0x55` at two clocks per bit | `0x32` |

The UART fixture starts the reply 112 clocks after the falling start edge.
The receiver checks the first edge, ten transitions and their spacing. A
timeout returns `0xF4`. A reply with the wrong cadence returns `0xF2`.
Once the program halts, `UO_OUT` holds the result and buffer 2 word 0
contains the result in its high byte and the low timer byte in its low
byte. `MSG_COUNT` reads 1.
