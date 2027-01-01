# Signal lab

From the repository root, run `python3 site/home/build.py --out site/home/preview`.
Open `site/home/preview/demo/identify.html`. The built lab works from disk.

## Try a trace

Use **Save visible trace** in the signal lab, then run the following from
`fpga/icepi_zero/examples`.

```sh
python3 -m autoscan signal.json
python3 -m autoscan.trial
python3 -m unittest discover -s autoscan -t . -p 'test_*.py'
```

The CLI accepts only `{"n":1,"events":[[0,1],[100,0],[101,1]]}` shaped input.
The wire count is `n`. Each pair gives a 50 MHz timestamp and the packed levels
on all connected wires. Wire zero is the low bit. Begin at tick zero and
provide one pair per change. Simultaneous changes belong in one pair.

`detect.identify` tests the same wire rules on every observation. It leaves
ties visible and falls back to generic serial or pulse evidence when possible.
No source name, duration, training record or reference payload reaches the
detector. Pin selection and ordering are known on this bench. The hand-written
rules use timing and framing assumptions, including some specific to the test
traffic. A match indicates a compatible profile. For example, several
measurement functions have indistinguishable input pulses.

`structure.test` checks repeated intervals on the busiest wire independently.
`trial.score` exercises 18 traffic generators with and without channel
impairments and includes 5,000 randomly timed controls. The seed is separate
from the contest exams. These are development tests of the host software.

## Dense UART and CAN traffic

Run `python3 -m autoscan.dense` for the small regression, or
`python3 -m autoscan.dense --seed 541993 --repeats 20` for a second draw.
This is a single-wire host test. It does not score the firmware classifier,
decode the UART payload for accuracy or update the frozen exams.

The UART generator sends twelve characters per burst, text and binary,
with one or two stop bits and zero to three additional idle cells. It
uses twelve rates from 1,200 to 1,000,000 baud with up to 1.5% transmitter
clock offset. The CAN generator uses the existing CAN 2.0A reference encoder
at five rates with up to 0.5% offset. It covers zero to eight data bytes
with and without acknowledgment, and repeats the test after flipping one CRC
bit and reapplying bit stuffing. Each source is quantized at 50 MHz with
and without independent edge displacement up to 4% of a bit period.

The scanner tries integer lengths for the first six runs and estimates a
CAN bit period from their total. It checks stuffing through the terminal
bit and tests the CRC delimiter. When high CRC bits merge into idle and
no ACK edge establishes their duration, the report states its assumption
about the final level. A damaged CAN frame can also satisfy the timing of
asynchronous characters. The scanner withholds the UART fallback on a
recognizable CAN frame ending with a bad CRC. Generic pulse descriptions
remain possible. Valid UART traffic can also fit application protocols such
as Modbus by coincidence. Inspect the full answer counts for each rate.

## CAN sender and peer in simulation

Run `python3 -m autoscan.can_loopback` to connect the committed
`can_sender.hex` and `can_peer.hex` in two ISA models. Both share a
50 MHz clock. Each sees the wired-AND bus after eight cycles. The sender
starts at `0xFE` and the peer replies with the next byte, wrapping at 255.

The check follows all 256 exchanges at 125 kbit/s. It compares the driver
and time of each transition against a reference encoding, allowing the
receiver's one-bit ACK pulse to shift by up to a quarter of a bit. Then it
gives the host scanner only the resolved edges of each frame and checks
the CAN label and identifier. The scanner gets separate frames here, so
this does not test how it finds a frame in a continuous capture.

Fifteen of the 512 frames require a stuff bit after the CRC. The short
regression in `autoscan.test_dense` runs the first five exchanges and
checks synthetic omissions and inversions for all fifteen cases. Without
an ACK, omitting a final recessive stuff bit leaves exactly the same
transitions as a valid frame. The scanner reports the assumption about
the final high level in those cases.

## What the two boards did

The [archive](../../../../site/sample/autoscan.json) contains raw bridge replies.
`report.build` checks both units, their program and stimulus hashes, timing,
serial replies and agreement. It then tries eight prefixes per trace and
recomputes the randomized tests. The browser shows the resulting decisions.

* `scan` uses a three-instruction observer on 170 repeatable input streams.
  The fixture holds each source tick for three clocks. It repeats a boundary
  level when paging and samples banks of at most eight wires on separate
  passes. See `common.project` for the bench connections.
* `native` runs seven transmitters at the actual 50 MHz clock. I²S and SENT
  receivers consume the captured TX transitions in separate executions.
* `chip` runs two additional firmware classifiers. They cover three stereo
  framing cases and three teleprinter cases, with one abstention test per
  program. The [shared-buffer demo](../recognize.py) is a separate experiment.
* `extra` adds four native diagnostic waveforms and five sampler cases. It also
  reads synthetic card columns. H/V sync alone cannot establish a raster or
  electrical interface. The Token Ring program sends one free token.
* `frame` runs the SPI byte monitor. The host checks the returned bytes and
  interprets file headers. Transfers contain at most 250 bytes each.
* `poly` runs all four engines concurrently and checks the rising and falling
  edges of an original 3:4:5:7 pattern across three complete cycles.

The 186 rows include alternate, malformed and quiet cases. Their profiles
include codes, measurements and shared wire families. These are internal
digital FPGA recordings. External peripherals, analog signaling and the
contest verification scores have separate evidence.

## Repeat the recordings

Follow the [isolated bench directions](../README.md#repeat-on-an-isolated-board)
for `build/replay.bit`. Use a fresh `OUT` and the appropriate PORT and UNIT for
each board. Run from `fpga/icepi_zero/examples` with assertions enabled.

```sh
capture_signal_lab() {
  module=$1
  name=$2
  shift 2
  python3 -m "autoscan.$module" --port "$PORT" --unit "$UNIT" \
    --bitstream build/replay.bit --out "$OUT/$name$UNIT.json" "$@"
}
capture_signal_lab observe scan
capture_signal_lab native native
capture_signal_lab decisions chip --sampler "$OUT/scan$UNIT.json" --native "$OUT/native$UNIT.json"
capture_signal_lab payloads frame
capture_signal_lab extra extra
capture_signal_lab pulse poly
```

To regrade a combined archive, create an object keyed by `A` and `B`.
Within each board use `scan`, `native`, `chip`, `frame`, `extra` and `poly` as
keys for the corresponding JSON objects. The archived sampler inputs depend
on the separately verified `site/sample/icepi.json` fixture. Changing that
fixture or its bitstream requires a consistent new recording set.
