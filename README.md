# sg13cmos5l-protocol-emulator

**A protocol emulator whose peripherals are all firmware.**

This chip has no UART, SPI, I²C, USB or CAN block. It has four tiny CPUs whose
only talent is timing: every instruction takes a fixed number of clock cycles,
whatever the data. Protocols are programs. Load a different program and the
same pins speak a different protocol.

It is our entry to the [Jane Street Protocol Emulator ASIC Competition](https://blog.janestreet.com/protocol-emulator-asic-competition/),
built for an 8×4 Tiny Tapeout slot on the open IHP SG13CMOS5L process.
AI agents designed and verified it; [how that worked](docs/submission/ai-use.md)
is part of the entry.

| | |
|---|---|
| **[Project site](https://2amlogic.github.io/sg13cmos5l-protocol-emulator/)** | Board results, the program library, the die in 3D and a signal lab in the browser |
| **[Submission guide](docs/submission/README.md)** | What the judges ask for, and where each item is |
| **[Latest release](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/releases/latest)** | The tagged design with its layout files and FPGA bitstream |
| **[Datasheet](docs/product/datasheet.pdf)** · [programming guide](docs/product/programming-guide.pdf) · [product brief](docs/product/product-brief.pdf) | The chip as a part, the 2AMPE4 |

<p align="center">
  <img src="docs/product/img/die.jpg" alt="S.6 routed die with four program memories, two shared buffers between them and the owl at the upper right" width="88%" />
</p>
<p align="center">
  <img src="site/home/die-art/s6/owl-135.webp" alt="Color owl on a black background" width="38%" /><br />
  <sub>The compact owl at the upper right of the S.6 die, as our optical model predicts it under light from one side. <a href="https://2amlogic.github.io/sg13cmos5l-protocol-emulator/#die-art">Turn the light on the site</a>.</sub>
</p>

## What is worth a look

- **Timing you can read off the source.** The assembler prints the cycle count
  of every timing-critical section. No simulation is needed to know when a pin
  will move, and a [formal proof](docs/formal-proofs.md) backs the rule.
- **Protocols we did not plan for.** We froze the instruction set, then chose
  WS2812, a PS/2 device and an SWD debug probe. All three run without a
  hardware change.
- **Four engines that cannot disturb each other.** Each has its own program
  memory and owns its own pins. One demo receives UART on one engine, forwards
  it over SPI on a second and drives WS2812 LEDs from a third, all at once.
- **Checkers that can say no.** Each protocol is graded by a separate model
  written from its specification rather than from our firmware. We also run
  deliberately broken programs, and the model has to reject them.

## Try it in a minute

These need only Python 3.9 or later:

```bash
python3 firmware/tools/asm.py firmware/asm/ws2812.asm --check   # assemble a program
less firmware/build/ws2812.cycles.txt                           # read its cycle counts
python3 firmware/tools/check_firmware.py                        # rebuild every image and compare
```

With the tools from `./scripts/setup-env.sh`, `./scripts/run-rtl-benches.sh`
runs every protocol on the RTL.

## Formal proofs

Operand data never changes how long an instruction takes: for any fixed 16-bit
instruction word, registers, flags, pin inputs and other SRAM words cannot add
or remove a clock cycle (conditional branches are the only way a program's path
can vary). That per-instruction rule is what lets firmware replace dedicated
UART, SPI or USB hardware and lets the assembler compute exact cycle counts from
source. Building on that operational model, Layer 9 proves protocol-firmware
theorems on the shipped 2-engine 10BASE-T transmitter (`eth_10bt_p.hex` /
`eth_10bt_n.hex` — 3-cycle half-bit Manchester grid, mandatory mid-bit
transitions, and `TD+`/`TD-` differential opposition across **all** $2^{8k}$
payloads for any table length $k \le 107$) and bus isolation for the Slot-1
`classify_rules.hex` classifier. While the supervisor keeps its listening mask,
the classifier cannot drive `uio[7:4]`, including during scratch SRAM writes.
Simulation tests finite frames and concrete pin traces.

| Check | Result |
|---|---|
| Lean 4 theorems (operational model + Layer 9 firmware proofs, zero `sorry`, zero custom axioms) | `167` |
| Unbounded RTL checks (`Yosys` + `Z3` SMT, plus `ABC pdr` SVA assertions) | `50` SMT + `27` PDR |
| Equivalence against the committed 8×4 routed gate-level netlist (`6` SRAMs) | `69 of 69` port bundles (`582` bits) |
| Instruction timing table matched across Lean, assembler, ISS and RTL | all `65,536` words (`+ 57` `.cycles.txt` reports, incl. boot ROM) |
| Planted hardware, firmware-proof, table and gate-level bugs caught | `28 of 28` |

With `lean`, `yosys`, `yosys-abc` and `z3` on `$PATH` (no local PDK needed —
`verify_spine.py` fetches and SHA-256-verifies `sg13cmos5l_stdcell.v` at the
pinned `IHP-Open-PDK e73adb404573…` commit automatically):

```bash
python3 formal/verify_spine.py --quick   # partial check, ~3 min on a 16-thread Linux worker (skips Lean rebuild; runs RTL, routed netlist & 20 mutants)
python3 formal/verify_spine.py           # full cold check including all 167 Lean 4 theorems & 28/28 mutants (~8 min on a 16-thread Linux worker)
```

Read **[`docs/formal-proofs.md`](docs/formal-proofs.md)** for a quoted theorem
with a plain-English reading, the Lean → RTL → routed-netlist chain diagram, and
what is *not* proved (analog timing, I/O pads, SRAM macro internals, and any
machine-checked link between the Lean model and Verilog RTL beyond the listed
cross-checks).

## Read next

| Question | Document |
|---|---|
| How does the CPU work, and what are its instructions? | [Architecture and ISA](docs/submission/architecture.md) |
| How do I write and load a program? | [Firmware guide](firmware/README.md) |
| What do the formal proofs show, and where do they stop? | [Formal proofs (one page)](docs/formal-proofs.md) |
| Why should I believe it works? | [Verification](docs/submission/verification.md) |
| What is not proven? | [What this does not show](docs/submission/verification.md#what-this-does-not-show) |
| How were AI agents used? | [AI use](docs/submission/ai-use.md) |
| What do I wire to the pins? | [Pin and wiring guide](docs/info.md) |

## The chip

The [S.6 design](docs/submission/verification.md#s6-design) gives
each of two shared buffers its own pin-change recorder. A program can
inspect one stream while another engine reads the second. The [four
examples](firmware/examples/s6/README.md) include concurrent recording,
an archive with playback and a probe that tries SPI, I²C and UART.
The [recorder traces](verification/records/fpga-s6-recorders/records/20261230-182504-eaca8b6.md)
show all 40 runs on two Icepi Zero boards and both deliberately incorrect
programs. [Build the site](site/home/README.md#hardware-demos) to replay
the timestamps offline.

| | |
|---|---|
| Engines | 4, each with 4 registers, 16 opcodes and 1,024 × 16 bits of program memory (four 256-word pages; page-local branches) |
| S.6 shared memory | Two 1,024 × 16-bit buffers (one Engine 0-selected writer and reader each). Six SRAMs total, 12 KiB including program memory |
| S.6 timing controls | 24-bit cycle count (`1.31072 ms` 16-bit / `335.54 ms` 24-bit wrap at 50 MHz), two pin-change recorders and one prescaled reply timer |
| S.6 Icepi Zero build | 50.546 MHz routed maximum at a 50 MHz constraint, 24 block RAMs ([build metrics](fpga/icepi_zero/build_metrics.json)) |
| S.6 layout | 8×4 tiles, 1,724 × 711 µm, 21,801 logic cells, 6 memories and the compact corner owl (66.5 % core utilization) |
| S.6 clock | 50 MHz, met at all three corners after routing. Worst setup slack is +3.87 ns with 4 ns input and output delays, and worst hold slack +0.15 ns. The layout is signed off at 60 MHz (+0.54 ns setup) |
| S.6 Tiny Tapeout checks | `gds`, `precheck` and `gl_test` passed ([`gds` workflow](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/workflows/gds.yaml)); the committed GDS is from run [52719069817](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/52719069817) |

The S.6 timing, chip size and 21,801 logic cells are from the Tiny Tapeout
LibreLane flow, measured after routing
([record](verification/records/librelane-corner-timing/records/20261230-182110-be9d350.md)).
Our own `klt` flow cross-checks the timing
([record](verification/records/sta-corner-sweep/records/20261230-182113-be9d350.md))
and compares [the two designs before placement](verification/records/synthesis-baseline/records/20261230-044556-f5d0cdc.md).
At a 20 ns clock target, synthesis counted 11,055 instances for S.5 and
13,574 for S.6. The S.6 total includes 13,567 standard cells, six SRAMs and
the owl. Only the standard cells contribute to the 204,988.53 um^2 synthesis area.
The routed S.6 count also includes cells added during physical design.

## Limits

- **There is no silicon yet.** The results here are simulation, formal proof,
  static analysis and runs on FPGA boards.
  On two boards S.6 named
  6,000 of 6,000 switches across five signals
  ([record](verification/records/fpga-follow-demo/records/20261230-190006-e60d64a.md)). The link logged 329 errors.
  With the S.5 design, two boards each passed all 150 cases of the example
  library at 50 MHz
  ([record](verification/records/fpga-program-library/records/20261230-182504-eaca8b6.md)).
- **Three I²C programs have too little timing margin on slow buses.** Data still
  decodes correctly, but `i2c_std`, `i2c_std_sr` and `i2c_fast_sr` can miss I²C
  minimum times when the lines rise slowly
  ([#821](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/issues/821)).
  On a slow bus use `i2c_std_sr_poll.asm`, `i2c_fast_sr_poll.asm` or
  `i2c_fast.asm` instead. There is no polling version of plain `i2c_std`.
- **Low-speed USB scope.** `usb_ls_tx` transmits packets, `usb_ls_rx_*` decodes packets (DR 0035), and the four-engine `usb_ls_ep0_*` demo answers control transfers on endpoint 0 across reset and enumeration (DR 0040), in simulation only. It has not run on a board or a real USB bus. It is not a full-function USB peripheral.
- No independent human engineer has reviewed the design.

## Protocols

Words are out of 256, one page of the 1,024-word program memory. "SDF" means simulated on the routed netlist with
extracted delays at three corners.

| # | Protocol | Firmware Image(s) | Words (`/256`) | Nominal Rate / Window (`@ 50 MHz`) | Independent Oracle | Verification Coverage |
|---:|---|---|---:|---|---|---|
| 1 | **UART 8N1 TX** | `uart_tx.asm`, `uart_tx_115200.asm`, `uart_tx_9600.asm` | `34–177` | `1 Mbaud` (`50` cyc/bit), `115.2 kbaud` (`434` cyc/bit), `9600 baud` (`5,208` cyc/bit), 8N1 (`0.003%` worst SDF drift vs `2%` bound) | `reference_models/uart.py` | RTL, Seeded Random, GL, **3-Corner 4-State SDF**, SPICE |
| 2 | **UART 8N1 RX** | `uart_rx.asm`, `uart_rx_115200.asm`, `uart_rx_9600.asm` | `132–168` | `1 Mbaud` (`50` cyc/bit), `115.2 kbaud` (`434` cyc/bit), `9600 baud` (`5,208` cyc/bit), 8N1 (`±2%` sender skew, `0 ps` cumulative drift) | `reference_models/uart.py` | RTL, Seeded Random, GL, **3-Corner 4-State SDF**, HIL |
| 3 | **SPI Controller (Modes 0–3 + Burst)** | `spi_mode0.asm`, `spi_mode1.asm`, `spi_mode2.asm`, `spi_mode3.asm`, `spi_mode0_burst3.asm` | `113–142` | `12.5 MHz` (`4` cyc/bit, `f_clk/4`) ceiling burst; `5.0 MHz` (`10` cyc/bit, `f_clk/10`) full-duplex RX-retaining | `reference_models/spi.py` + `spi_mosi_timing.py` | RTL, Seeded Random, GL, **3-Corner 4-State SDF**, SPICE, HIL |
| 4 | **I²C Controller (Std + Fast + Sr/Stretch)** | `i2c_std.asm`, `i2c_fast.asm`, `i2c_std_sr.asm`, `i2c_std_sr_poll.asm`, `i2c_fast_sr.asm`, `i2c_fast_sr_poll.asm` | `152–245` | `100 kHz` (`500` cyc, `258/242` `t_LOW`/`t_HIGH`), `400 kHz` (`125` cyc `70/55`, `i2c_fast_sr` only; misses `t_SU;STA` on slow rises, #821), `393.7 kHz` (`127` cyc `70/57` `i2c_fast_sr_poll`) & `370.4 kHz` (`135` cyc `80/55` `i2c_fast` write), 7-bit addr + ACK/NACK, clock stretch | `reference_models/i2c.py` (UM10204 Rev. 6 Table 10) | RTL, Bounded Formal ACK, Random, GL, **3-Corner SDF**, SPICE, HIL |
| 5 | **WS2812B RGB LED TX** *(Row 13 primary)* | `ws2812.asm` | `60` | `793.7 kbit/s` (`63` cyc/bit: `T0H 20`/`400 ns`, `T1H 40`/`800 ns` inside `800 kbit/s` `±150 ns` window), 24-bit GRB | `reference_models/ws2812.py` | RTL, GL, **3-Corner 4-State SDF**, SPICE, HIL |
| 6 | **PS/2 Device (Bidirectional Open-Drain)** *(Row 13 stretch)* | `ps2_device.asm` | `213` | `12.2–12.4 kHz` (`4,041–4,090` cyc/CLK) device-generated open-drain CLK, 11-bit odd-parity TX/RX, host inhibit & request-to-send | `reference_models/ps2.py` | RTL, GL, **3-Corner 4-State SDF**, SPICE |
| 7 | **ARM SWD Debug Probe** *(Row 13 post-freeze)* | `swd_probe.asm` | `256` | `5.56 MHz` (`9` cyc/SWCLK) request/write, `12.5 MHz` (`4` cyc) line reset; 5-transaction DP/MEM-AP `0xCAFEF00D` read w/ turnaround & parity | `reference_models/swd.py` (`MemAp`) | RTL, **3-Corner 4-State SDF**, SPICE |
| 8 | **Low-Speed USB 1.1 Packet TX** *(DR 0015 P1+P2)* | `usb_ls_tx.asm` | `247` | `1.515 Mbit/s` (`33` cyc/bit, `+1.01%`), P1 `CRC-5`/`CRC-16` + P2 `NRZI` + 6-ones bit-stuffing | `reference_models/usb_ls.py` | RTL, **3-Corner 4-State SDF**, SPICE differential crossover |
| 9 | **CAN 2.0A Node (TX + RX)** *(DR 0015 P1+P2)* | `can_2a.asm` | `253` | `125 kbit/s` (`400` cyc/bit, `75%` sample), 11-bit ID TX+RX, P1 `CRC-15` (`0x4599`) + P2 5-equal-bit stuffing/de-stuffing + ACK | `reference_models/can_2a.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 10 | **1-Wire Controller (Open-Drain)** | `onewire_master.asm` | `252` | `15.0–16.6 kbit/s` (`3,019–3,332` cyc/slot, `24,002`-cyc `480 µs` reset) + Reset/presence + ROM/Scratchpad + software `CRC-8/MAXIM` (`0x8C` reflected) | `reference_models/onewire.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 11 | **Modbus RTU Server (RX + TX)** | `modbus_rtu.asm` | `236` | `115.2 kbaud` (`434` cyc/bit) 8N2 + software `CRC-16/MODBUS` (`0xA001` reflected) + `≥ 3.5T` (`16,709`-cyc) silent gap + RS-485 `DE` | `reference_models/modbus_rtu.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 12 | **DMX512 Lighting Controller (TX + RX)** | `dmx512_tx.asm`, `dmx512_rx.asm` | `90–158` | `250 kbaud` (`200` cyc/bit) 8N2 with `92.18 µs` (`4,609`-cyc, `≥ 88 µs`) BREAK and `12.10 µs` (`605`-cyc, `≥ 8 µs`) MAB; RX on `ui_in[1]` publishes channels 1..3 | `reference_models/dmx512.py` | RTL, **3-Corner 4-State SDF**, SPICE (TX only) |
| 13 | **DALI Control Device (Forward TX + Backward RX)** | `dali_master.asm` | `230` | `1,200 bit/s` (`20,823–20,837` cyc / `~416.7 µs` half-bit) IEEE Manchester, 16-bit forward TX + 8-bit backward RX + 2-stop-bit idle | `reference_models/dali.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 14 | **MIDI 1.0 Serial TX** | `midi_tx.asm` | `108` | `31.25 kbaud` (`1,600` cyc/bit = `0.000%` quantization error at 50 MHz), 8N1 channel messages | `reference_models/midi.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 15 | **NEC Infrared TX & Demodulated RX** + **I²S Audio TX** | `nec_ir.asm`, `nec_ir_rx.asm`, `i2s_tx.asm` | `139–256` | `37.99 kHz` (`1,316` cyc/period, `38 kHz`-class) 32-bit pulse-distance IR TX + envelope RX; `3.125 MHz` BCLK (`16` cyc/BCLK, `48.83 kHz` `f_s`, stereo 16-bit) I²S | `reference_models/{nec_ir,i2s}.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 16 | **IEEE 1149.1 JTAG Controller** | `jtag_probe.asm` | `128` | Peak TCK during navigation `25 MHz` (`2` cyc/TCK). Steady-state scans run at `5.56 MHz` (`9` cyc/TCK) for 32-bit `IDCODE` and 16-bit IR, and `2.94 MHz` (`17` cyc/TCK) for the 1-bit delayed `BYPASS` DR (`77` total TCK rises). | `reference_models/jtag.py` | RTL, **3-Corner 4-State SDF** |

Companion receivers `ws2812_rx.asm` (`164` words), `i2s_rx.asm` (`250`
words) and `midi_rx.asm` (`218` words), the I2C target
`i2c_target.asm` (`183` words), the bus-row SPI device responders `spi_device_mode0.asm`–`spi_device_mode3.asm`
(`60` words each), the Modbus RTU client `modbus_client.asm` (`215` words), the DALI
control gear `dali_gear.asm` (`250` words), the bus-row
UART pair `uart_peer.asm` (`92` words) and `uart_sender.asm` (`120` words), the
bus-row CAN 2.0A pair `can_peer.asm` (`220` words) and `can_sender.asm` (`248`
words), the two-engine 10BASE-T transmit pair `eth_10bt_p.asm` / `eth_10bt_n.asm`
(`216` / `209` words, 60 MHz clock, [DR 0029](spec/decision-records/0029-10base-t-transmit-in-firmware.md)
Proposed, not yet in the silicon-assurance audit, #980), the multi-engine
SPI-flash loader `supervisor.asm` (`188` words), the live UART host-command
supervisor `host_supervisor.asm` (`248` words), the passive multi-protocol bus
classifiers `classify_rules.asm` (rules-based, `236` words) and
`classify_learned.asm` (learned, `243` words) and the 16-opcode coverage image
`demo_roundtrip.asm` (`27` words), the edge recorder `edge_capture.asm` (`12` words) and five
programs of up to 1,024 words (the SWD target, the UART replay and the three classifier
programs) bring the committed suite to `61` images (full per-image table in
[`docs/info.md`](docs/info.md); machine-readable rate and framing specs in
[`firmware/protocol_catalog.json`](firmware/protocol_catalog.json)).

Two multi-engine demos run on the same hardware: the
[UART to SPI and WS2812 bridge](verification/cocotb/multi_engine_bridge/test_multi_engine_bridge.py)
on three engines, and a
[controller and target pair](verification/cocotb/multi_engine_loopback/test_multi_engine_loopback.py)
on two. Both also pass on the routed netlist
([results](docs/silicon-assurance-audit.md)).

## Target specification

[`spec/target-spec.md`](spec/target-spec.md) lists the 14 targets with their
sources and current state. Most stay open until there is silicon to measure;
the [gap tracker](spec/gap-to-submission.md) says why for each.

## Reproducing the results

[`manifests/evidence/testbenches.txt`](manifests/evidence/testbenches.txt)
gives the command behind every recorded result.
[`docs/environment.md`](docs/environment.md) covers tool and PDK setup.

## Repository layout

| Path | Contents |
|---|---|
| `rtl/`, `src/` | The engine, its memory and boot ROM; the Tiny Tapeout top level |
| `firmware/` | Assembler, loader and programs |
| `verification/` | Benches, protocol models and recorded results |
| `formal/` | Proofs |
| `spec/` | Target specification and decision records |
| `fpga/`, `flow/`, `layout/`, `manifests/`, `measurements/` | FPGA build, physical-design scripts and sign-off data |

`verification/records/` is an append-only log and holds most of the files in
this repository. You can skip it unless you are checking a specific claim.

## License

Apache License 2.0 — see [LICENSE](LICENSE).
