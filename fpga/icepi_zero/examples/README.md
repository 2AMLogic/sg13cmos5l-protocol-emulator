# Icepi Zero recordings for the contest demo

The [contest builder](../../../site/home/README.md) checks both archives without access to a board. View a measured trace in `demo/captures.html` or stop the playhead at the protocol decision in `demo/recognition.html`. Either built page also works from disk.

## Check the evidence offline

Run these from the repository root with assertions enabled. No external Python packages are required for the archives.

```sh
python3 fpga/icepi_zero/examples/capture_examples.py --regrade site/sample/icepi.json
python3 fpga/icepi_zero/examples/bundle.py --check site/sample/recognition.json
python3 fpga/icepi_zero/examples/test_recognition.py
python3 fpga/icepi_zero/examples/test_flow_cases.py
node --test site/tests/*.test.mjs
python3 site/home/build.py --check
```

The last classifier test can also run Verilator. With Verilator installed, `python3 fpga/icepi_zero/examples/bridge_refs.py` reruns all 150 library cases on the serially loaded chip RTL. The bridge reads both bytes of PM_CRC before dropping MODE. Three programs expose the free-running cycle counter, so their absolute readings include two extra clocks. The tool regenerates [those three traces](icp2_stamps.json), checks the stamps independently and compares all other cases against the original [RTL captures](../../../firmware/examples/protocols/records). The recorded hardware values stay unchanged.

## What the boards did

* The [standard build](../build.sh) ran the 58 programs that generate their own signals on board A.
* [The replay fixture](replay_top.v) ran all 150 cases across 120 programs at 50 MHz on each of two boards. The host loads the firmware and digital inputs. Expected outputs stay on the host. The same ASIC top and host bridge execute the program and record UO, UIO and output enables. Only the clock and USB UART reach package pins. These are internal digital tests, with no attached peripheral.
* [Three-engine recognition](replay_rules.asm) ran on the same fixture. Engine 1 records edges. Engine 2 identifies the unknown bus. Engine 0 reads the shared buffer from the beginning and continues as new edges arrive. A host decoder uses only those readouts, plus the protocol decision, duration and bench settings. See the [extended decision flow](../../../docs/classifier-flowchart.md#recognize-and-replay).
* [The 60 MHz experiment](engine60/README.md) uses one engine with a fixed ROM. The check covers its clock, each WS2812 pulse and the pixel value. It does not qualify the four-engine design at 60 MHz.

The [raw library archive](../../../site/sample/icepi.json) stores each board's UTC start and finish times, bitstream SHA-256, bridge identification, image hashes and unmodified ICP2 replies. The unit labels are assigned by the operator. The [recognition archive](../../../site/sample/recognition.json) includes both ring readouts, the independent 60 MHz recordings and a derived view that the builder recomputes. Neither archive needs private bench identifiers.

## Repeat on an isolated board

Use the [board procedure](../README.md), including the GPIO input check on a stacked host. Load each bitstream into volatile SRAM only, verify its hash and use an idle ICP2 v3 port. The collector records the hash of the local bitstream supplied by the operator. The bridge verifies the firmware image CRC. It does not report the bitstream hash. Use a fresh output directory. Run the following from `fpga/icepi_zero/examples/` with `PORT` set to a serial port, `OUT` to that directory and `UNIT` to `A` or `B`.

```sh
# Standard firmware bench on A, after loading ../build/icepi_zero.bit
python3 capture_examples.py --port "$PORT" --unit A --fixture stock \
  --bitstream ../build/icepi_zero.bit --out "$OUT/stock.json"

# Build, then load build/replay.bit separately on each board
./build.sh
python3 capture_examples.py --port "$PORT" --unit "$UNIT" --fixture replay \
  --bitstream build/replay.bit --out "$OUT/library-$UNIT.json"
python3 recognize.py --port "$PORT" --unit "$UNIT" \
  --bitstream build/replay.bit --out "$OUT/ring-$UNIT.json"

# Build, then load engine60/build/engine60.bit separately on each board
./engine60/build.sh
python3 engine60/measure.py --port "$PORT" --unit "$UNIT" \
  --bitstream engine60/build/engine60.bit --out "$OUT/pixel-$UNIT.json"
```

The scripts query and hold the chip in reset. They do not program the FPGA. The replay fixture uses the bridge's optional image-staging command as a volatile input RAM write, with no SPI device attached. Both PLL and native clock builds must pass their own post-route checks. Read the actual clock constraint in `report.json`. The board LPF overrides the fallback frequency for the direct 50 MHz input.

After collecting both boards, build new archives for comparison in the output directory.

```sh
python3 capture_examples.py --archive "$OUT/stock.json" "$OUT/library-A.json" \
  "$OUT/library-B.json" --out "$OUT/icepi.json"
python3 bundle.py --boards "$OUT/ring-A.json" "$OUT/ring-B.json" \
  --pixels "$OUT/pixel-A.json" "$OUT/pixel-B.json" --out "$OUT/recognition.json"
```

## Capture and windowing

The input RAM holds up to 4,096 little-endian words. Word zero selects the start of the observation window. Each later word contains duration minus one in the high half, UI, then UIO. A duration field of `FFFF` holds the last state. Edge 1 sees the first state. The bridge captures an initial state at clock zero plus the requested run clocks.

The trace RAM holds 2,048 run-length records. The two SD cases each use six executions, restarting the same firmware and stimulus from the beginning. The fixture masks only the observation path before each selected window. The grader compares every transition and state in the 128-clock overlaps before assembling the timeline. It also checks page checksums, EXEC status, sample counts, CRCs, program identity, the protocol-specific decoder and exact agreement with RTL. A failed comparison cannot produce a graded archive.

The 60 MHz coarse rate check takes the median of five differences between 48-million-clock and 18-million-clock executions. Both durations exceed a transport round trip. An initial trial with a near-instantaneous baseline hid the short execution inside serial transport latency. The timing comparison complements the PLL configuration and the digital recording. It is not a calibrated oscillator measurement.
