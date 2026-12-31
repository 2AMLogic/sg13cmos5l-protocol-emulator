# `site/wasm/` — the real design in the browser (issue #899, epic #889 phase 2)

The chip's RTL, unmodified, compiled to WebAssembly and stepped in a worker: a
visitor chooses what board A sends and watches board B, which is not told
anything, boot from its flash, listen and (or not) name the protocol. It is a
simulation, labelled as one, and whatever the run produced is what the page shows.

## What is here

| Path | Role |
|---|---|
| `chip.js`, `chip.wasm` | the build: `src/` + `rtl/` + `rtl/board_pair.v`, Verilator `--cc` then Emscripten. Pinned by `SHA256SUMS`. |
| `rtl/board_pair.v` | Two copies of `tt_um_2amlogic_protocol_emulator` with the DR 0030 pull-ups, a serial NOR flash each (`spi_flash_model`, cycle-based `0x03` READ), and the selected UART or CAN wiring. The flash images go in through a write port during reset. |
| `rtl/board_pair_tb.v` | the normal simulation: Icarus Verilog on the same Verilog with the per-cycle input words of a stimulus, writing two 64-bit words per cycle. |
| `harness.cpp` | the WebAssembly side: one `board_pair`, stepped one clock at a time through the same words; the pins word after every clock. |
| `make_stimulus.py` | The stimulus (`{can_shared, rst_n_b, rst_n_a, ui_in_b, ui_in_a}` per cycle) and flash images from the committed firmware. `--images` writes what the page fetches. |
| `check_cycle.py` | **the cycle check**: Icarus Verilog against the WebAssembly build, every cycle, plus negative controls. |
| `check_images.py` | `images/` is the committed firmware and `SHA256SUMS` matches (in `npm run lint`). |
| `run_node.mjs` | runs `chip.js` under node over a stimulus, for the cycle check. |
| `build.sh` | the build, with the Emscripten version pinned (`EMSDK_VERSION`). |
| `images/` | `flash_watch.hex` (`mkflash` on `firmware/flash_layout_watch.json`) and board A's sender images, byte for byte from `firmware/build/`. |
| `LICENSE.*` | the licences of everything linked into `chip.wasm` and `chip.js`. |
| `../js/sim.js`, `../js/sim-worker.js`, `../js/sim-stimulus.js` | the panel, the worker, and the pure stimulus and decoding it shares with the tests. |
| `../js/asm.js` | the assembler behind **Your own program**. |

## The two boards

- **Board A** comes out of reset with MODE high and takes its program over the serial load-phase pins,
  one bit per clock, MSB first, exactly as `test_protocol_emulator.load_program` shifts it in; then
  MODE drops. Its flash is erased and never read.
- **Board B** comes out of reset with MODE low and boot strap `01`, and boots from the flash of
  `firmware/flash_layout_watch.json` (DR 0034): boot ROM (58,760 clocks on the flash pins), the
  supervisor loading slot 1 (52,339 clocks), then the classifier on `W2`. Its `uo_out` is the status
  byte of DR 0034 section 2.2.
- **The wires** follow the FPGA bench. Each board transmits on `W1` (`uio[5]`, pulled high when
  undriven) and receives on `W2` (`uio[6]`). UART crosses each transmitter to the other receiver.
  CAN feeds the AND of both transmitters to both receivers, so either board can drive a dominant
  zero. Stimulus bit 18 selects the external connection. The directional scene traces show each
  board's own transmitter contribution.

Both boards share one 50 MHz clock, `clk`. The run is 500,000 clocks after board A's load (10 ms),
the length of the committed stimulus.

## The cycle check

```sh
python3 site/wasm/check_cycle.py                 # ~2 min: Icarus twice, node twice
python3 site/wasm/check_cycle.py --only can
node --test site/tests/wasm.test.mjs
```

For each stimulus (`uart`: board A runs `uart_sender`; `can`: `can_sender`) it runs Icarus Verilog
on `board_pair.v` and the unmodified RTL and the committed WebAssembly build under node over the
same input words, and requires every line equal: the pins word
`{uio_in_b, uio_in_a, uio_out_b, uio_oe_b, uo_out_b, uio_out_a, uio_oe_a, uo_out_a}` -- every
top-level output of both chips and the lines their pads resolved to -- and board B's observation
word (`mbox_valid`, `mbox_data_0`, `eng_run_mask`, the Engine 2 pin masks, the secondary-SRAM loaded
flags, Engine 0's and Engine 2's fetch state, and the engine and address of each secondary SRAM
write committed by B). The site tests independently check both receivers against the transmitter
output and enable pins on every clock. The cycle checker requires the comparison to fail on a
flipped `uo_out_a` bit, a flipped mailbox bit, and a dropped cycle. The words are packed in
`board_pair.v` (`pins`, `ob_b`) and printed whole: Icarus Verilog 13.0 resolves a `$display`
argument whose name ends in another argument's name to the other one (`uo_out_a, uio_oe_a,
uo_out_a` by name prints `uo_out_a` twice), so the testbench never passes the pins by name.

The 2026-12-29 run used the [DR 0039](../../spec/decision-records/0039-second-buffer-pin-change-capture-and-watch-timer.md)
RTL with six 1,024 × 16 SRAMs per board, four for engine programs and two for shared buffers.
The tools were Icarus Verilog 13.0, Verilator 5.054, Emscripten 6.0.13 and Node.js 26.

| stimulus | cycles | result |
|---|---|---|
| `can` | 503,979 | identical on every cycle; controls fail as they must |
| `uart` | 501,931 | identical on every cycle; controls fail as they must |

The two demo senders leave the new capture and watch controls off. A separate Node.js test
loads `firmware/examples/s6/s6_message_archive.hex` into board A. It archives two messages,
checks both `MSG_COUNT` acknowledgements and reads the first record's header, payload and CRC-8
back from the second buffer. This catches an older browser build that still passes both demos.

## What the two runs show (and the finding)

Read from board B's `uo_out` and board A's `uo_out` in the trace:

- **`can`**: board A's `can_sender` sends a frame, gets no acknowledge (board B is still booting),
  and retries every 12 bit times. Board B finishes its boot at clock 111,168, names **CAN at clock
  162,778 (3.256 ms)**, status `0x44`, loads slot 4 (`can_peer`, flash pins active from clock
  162,801 to 215,140), and drives `W1` from clock 215,168. The scene marks E2 loading at the first
  SRAM write (163,133). The last of the 256 writes is at 214,898, and the supervisor enables E2 at
  215,163 after checking the image CRC. Board A reports 10 failed exchanges, then 5 answered in the
  committed 10 ms. The first answer (`uo_out[1]` pulse) is at 286,782.
- **`uart`**: board A's `uart_sender` sends one 8N1 frame at 1 Mbaud, waits 1,000 clocks for a reply,
  fails, and sends it again (324 failed exchanges in the 10 ms). **Board B's status never leaves
  `0x00`**: in 20 ms it names nothing.
  This is a property of the committed firmware, not of the build: the host model of the chain
  (`verification/classifier/watch.py`) over the same wire posts `0xC0` (unknown) every ~4,620 clocks,
  because the watch classifier needs a burst of at least eight edges that then ends, and the
  supervisor's framing check (`_sync_probe`) needs four back-to-back 8N1 frames, which a sender
  waiting for a reply between frames never gives. Recorded here as the curator asked; nothing in the
  page says otherwise (the option carries this note). The FPGA board A of #887 does send such
  traffic; a committed RTL program for board A that does is not in this repository.

## Build

```sh
site/wasm/build.sh                 # writes chip.js, chip.wasm and the licences here
site/wasm/build.sh --out DIR       # or there
```

After rebuilding in place, update the digests and check the firmware images.

```sh
(cd site/wasm && shasum -a 256 chip.js chip.wasm images/*.hex > SHA256SUMS)
python3 site/wasm/check_images.py
```

Emscripten `6.0.13` is pinned in `build.sh` and installed on first use into
`<repo>/target-wasm/emsdk` (git-ignored). `EMSDK_DIR` selects another SDK. On every build the
script checks that SDK's `em++ -dumpversion` against `EMSDK_VERSION` before generating the model.
Verilator is whatever `verilator` is on `PATH` (5.054 for the committed build).
Verilator runs with `--no-timing`: the 1,024x16 macro model checks one tie-off after a zero delay
(`#0`), and the cycle check shows that nothing else depends on it.
Two things in Verilator's headers have no wasm32 branch and are handled on the `em++` command line
and in `harness.cpp`: `VL_IGNORE_UNKNOWN_ARCH` (its documented no-op for `VL_CPU_RELAX`), and the
three pthread affinity functions Emscripten declares but does not define. The build is
reproducible on one host (two builds, same digests); CI makes it again from a clean checkout with
the pinned OSS CAD Suite's Verilator and runs the cycle check on that too.

## Serve and preview

The panel is on the scene's page; it fetches `chip.js`, `chip.wasm` and `images/` only when the
visitor presses **Run the simulation** (`site/tests/wasm.test.mjs` holds that nothing on the page
names the build before then). The worker batches clocks with `sim_run`, which stops on a change of
any pin or of any observed field but the program counters; the same test runs the worker and compares
its event stream with the build stepped clock by clock. From the repository root:

```sh
python3 -m http.server 8080 --directory site
# http://127.0.0.1:8080/   then "Run the real design" at the bottom of the panel
python3 site/home/build.py --out /tmp/home && python3 -m http.server 8081 --directory /tmp/home
# http://127.0.0.1:8081/demo/   the same, as the `viewer` job publishes it
```

`site/tests/check_network_local.py` records the page's requests in headless Chrome against a local
server. `site/tests/check_run_source.py` runs the published layout in Chromium, holds the initial
recording until CAN finishes, and scrubs the selected run through its E2 load.

## The slowdown figure

The worker measures the run: clocks stepped against wall time, as a fraction of the 50 MHz clock,
shown while it runs and when it ends (between 0.0065x and 0.0078x real time, 130 to 155x slower,
on the dispatch worker under node; the page measures its own). The committed 10 ms takes one to
three seconds there.

## The visitor's own program

The card's third choice, **Your own program**, takes assembly source for board A. `../js/asm.js`, a
port of the assembly pass of `firmware/tools/asm.py`, assembles it in the page (imported when the
visitor first runs their own program); only the words reach the worker, and no request carries the
source. A rejected source is reported with its line number and nothing runs. `asm.py` is the
authority: `site/tests/wasm.test.mjs` requires the same words for every `firmware/asm/**/*.asm` it
assembles, and the same rejected line for the others and for a set of bad sources. The port has no
cycle report, no data-dependent-latency warnings and no `--allow-reserved`.

The visitor picks the wires (crossed, or the shared bus). Nothing is known about what their program
sends, so the card and the scene call it "your program", count no exchanges, take no timing measures
and call no name from board B right or wrong. Board B is unchanged.

A visitor's traffic can make board B name a protocol its flash has no program for (the example in
the box, a square wave with a period of 102 clocks at 50 MHz (about 490.2 kHz), is named WS2812).
The status is shown as read, and the scene keeps B listening, not loading.
