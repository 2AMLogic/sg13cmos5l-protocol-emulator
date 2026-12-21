# sg13cmos5l-protocol-emulator

**A four-engine, cycle-exact programmable protocol-emulation ASIC on the [IHP SG13CMOS5L](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/dev/ihp-sg13cmos5l) open PDK** — built in public by AI agents for the [Jane Street Protocol Emulator ASIC Competition](https://blog.janestreet.com/protocol-emulator-asic-competition/) (deadline **2027-01-18**, March 2027 [Tiny Tapeout](https://tinytapeout.com/) `ttihp27a` shuttle, `8×4` tile allocation).

**The ISA is the product.** There is zero fixed-function UART, SPI, I²C, USB, CAN, WS2812, SWD, or IR peripheral hardware anywhere in the RTL. Instead, four byte-identical 16-opcode pin-timing engines (`rtl/protocol_core.v`), each paired with its own dedicated `256 × 16`-bit foundry SRAM macro (`RM_IHPSG13_1P_256x16_c2_bm_bist`), execute deterministic firmware whose instruction cycle latency is mathematically independent of operand data. One chip emulates **15 distinct serial protocols** in single-engine firmware (100% bit- and cycle-compatible at reset) and bridges or loops back multiple protocols **concurrently across four engines with zero cross-engine timing jitter** ([DR 0027](spec/decision-records/0027-multi-engine-8x4-architecture.md)).

<p align="center">
  <img src="https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/releases/download/layout-latest/overview.png" alt="8x4 4-Engine IHP SG13CMOS5L Routed Die Layout" width="88%" />
</p>
<p align="center">
  <img src="https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/releases/download/layout-latest/artwork-zoom.png" alt="Passive Metal2/Metal3 2AM Owl + Waveform Silicon Artwork Zoom" width="62%" />
</p>

---

## 60-Second Judge Quickstart

Steps 1–4 require **only Python 3.9+ standard library** (zero external packages or PDK install):

```bash
# 1. Verify the architecture & ISA spec tables match the assembler and ISS byte-for-byte
python3 scripts/check_architecture.py

# 2. Verify all 23 committed firmware images, boot ROM chain, pin roles, and ISA freeze
python3 firmware/tools/check_firmware.py
python3 scripts/check_isa_freeze.py
python3 scripts/check_protocol_pin_roles.py

# 3. Assemble an example program and inspect its static cycle-budget table
python3 firmware/tools/asm.py firmware/asm/ws2812.asm --check
python3 firmware/tools/test_asm.py

# 4. Verify every append-only evidence record's schema and SHA-256 input provenance
python3 verification/check_records.py
```

With the verification & synthesis tools installed (`./scripts/setup-env.sh` + Icarus Verilog 13.0 / OSS CAD Suite / `ngspice`):

```bash
./scripts/run-rtl-benches.sh                 # All PDK-free RTL cocotb protocol & multi-engine benches
python3 scripts/run_digital_twin_hil.py      # Board-level RP2040 + QSPI flash + multi-protocol HIL twin
python3 formal/verify_spine.py               # 8-layer Lean 4 (0 sorry) + Z3/rIC3/ABC + post-PnR LEC + 21/21 mutants
python3 scripts/run_spice_pad_audit.py       # Transistor-level ngspice PSP103 SG13CMOS5L I/O pad & Pmod audit
./fpga/icepi_zero/build.sh                   # Synthesize, PnR & pack LFE5U-25F bitstream for Icepi Zero ECP5 hardware
npm run lint                                 # All 83 mechanical repository, evidence, spec & hygiene gates
./scripts/signoff-report.sh --check-latest   # Re-grade the klt T1 sign-off manifest
```

---

## Submission Deliverables (`D1`–`D7`)

Tracked in [`docs/submission/README.md`](docs/submission/README.md) — all seven deliverables are **Ready**:

| # | Deliverable | Entry Point | Status |
|---|---|---|---|
| **D1** | `8×4` submission GDS and Tiny Tapeout checks | [Run 48902157729](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/48902157729), [`layout-latest` release](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/releases/tag/layout-latest), [silicon assurance audit](docs/silicon-assurance-audit.md) | **Ready**. `gds`, `precheck` and `gl_test` passed at `5566c9eb5`. The run skipped `viewer`. |
| **D2** | Architecture & 16-opcode ISA manual (mechanically checked against assembler + ISS) | [`docs/submission/architecture.md`](docs/submission/architecture.md) | **Ready** |
| **D3** | Python assembler, QSPI flash packager, loader & 23 firmware programs | [`firmware/README.md`](firmware/README.md), [`firmware/tools/asm.py`](firmware/tools/asm.py), [`firmware/tools/mkflash.py`](firmware/tools/mkflash.py) | **Ready** |
| **D4** | Verification write-up, claim-to-record matrix & explicit pre-silicon limits | [`docs/submission/verification.md`](docs/submission/verification.md), [`docs/formal-verification.md`](docs/formal-verification.md), [`docs/silicon-assurance-audit.md`](docs/silicon-assurance-audit.md) | **Ready** |
| **D5** | Honest account of AI-agent engineering, two-key governance & upstream tool fixes | [`docs/submission/ai-use.md`](docs/submission/ai-use.md) | **Ready** |
| **D6** | Post-freeze unplanned protocols (`WS2812`, `PS/2` device, `SWD` probe), Digital Twin HIL & Icepi Zero ECP5 FPGA twin | [`docs/submission/row13-ws2812.md`](docs/submission/row13-ws2812.md), [`docs/submission/row13-ps2.md`](docs/submission/row13-ps2.md), [`docs/digital-twin-hil.md`](docs/digital-twin-hil.md), [`fpga/icepi_zero/README.md`](fpga/icepi_zero/README.md) | **Ready** |
| **D7** | Required external Pmod & transceiver hardware parts list | [`docs/info.md`](docs/info.md) | **Ready** |

---

## Physical Implementation Summary (`8×4` IHP SG13CMOS5L, `ttihp27a`)

Per [`spec/decision-records/0002-flow-of-record.md`](spec/decision-records/0002-flow-of-record.md), every physical metric names the flow that produced it (the Tiny Tapeout **LibreLane** sign-off flow vs. this program's **klt** flow; never averaged or conflated). Both flows run against **`IHP-Open-PDK e73adb4045731ddec21634146d536380057f6a26`**.

| Parameter | Measured Value | Flow / Provenance |
|---|---|---|
| **Tile allocation & die size** | **`8×4` tiles**, `1,724.16 × 710.64 µm` (`1,225,257.06 µm²` die). LibreLane reports `1,208,170 µm²` of core area. | LibreLane `3.1.0rc1` (`ttihp27a`, `design__core__area` in [final metrics](verification/records/librelane-corner-timing/artifacts/20261212-021620-420f513/final-metrics.json), [DR 0026](spec/decision-records/0026-adopt-8x4-allocation.md)) |
| **Placed cells & hard macros** | **`16,892` logic stdcells** (`1,172` flip-flops across `4` engines) + **`4 × RM_IHPSG13_1P_256x16_c2_bm_bist` SRAMs** + **`1 × tt_2am_owl_emblem`** (`Metal2`/`Metal3` passive silicon artwork); **`34.80%`** total core occupancy (`22.73%` stdcell density) | LibreLane post-route (`gds` run [`48902157729`](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/48902157729), [`20261212-021620-420f513`](verification/records/librelane-corner-timing/records/20261212-021620-420f513.md)) |
| **Independent `klt` synthesis & placement** | `9,735` synthesized instances including four SRAMs and one owl macro. The `145,623.90 µm²` synthesis area covers standard cells only. The utilization-sized placement die measures `843,238 µm²` (`68.82%` of the `8×4` die at `41.13%` placed utilization, `stage_reached: place`). The estimated occupied area is `28.33%` of the `1,208,172.672 µm²` margin-model reference core. | `klt 0.10.0` Yosys / OpenROAD on submission PDK `e73adb404573` ([placement record](verification/records/die-area-baseline/records/20261213-152328-9049965.md)) |
| **50 MHz (`20 ns`) 3-corner post-route STA (flow of record)** | **0 setup, 0 hold, 0 `max_slew`, 0 `max_cap`, 0 `max_fanout` violations** across all 3 macro-characterized corners ([DR 0007](spec/decision-records/0007-row4-corner-set-under-the-macro.md)): setup WNS **`+6.706 / +9.815 / +10.489 ns`** (`75.2 MHz` slow-corner implied Fmax), hold WNS **`+0.5230 / +0.2339 / +0.0691 ns`** (slow / typ / fast, with `0.95`/`1.05` OCV derate) | LibreLane post-route OpenSTA ([`20261212-021620-420f513`](verification/records/librelane-corner-timing/records/20261212-021620-420f513.md)) |
| **50 MHz (`20 ns`) 3-corner post-route STA (`klt` cross-check)** | **0 setup and 0 hold violations** across all 3 corners on the routed DEF + shared nominal-RC SPEF (complete 42-port SDC constraints): setup WNS **`+7.364 / +9.907 / +10.549 ns`**, hold WNS **`+0.5614 / +0.2578 / +0.0848 ns`** | `klt 0.10.0` `def`-mode OpenSTA ([`20261212-021630-420f513`](verification/records/sta-corner-sweep/records/20261212-021630-420f513.md)) |
| **Whole-die `Metal4` PDN & IR-drop** | `203` vertical `Metal4` strap columns (`224` custom `2.81 µm` SRAM `VDD!`/`VDDARRAY!`/`VSS!` bridge segments); worst `VPWR` IR drop **`6.95 mV` (`0.58%` of `1.20 V`)**, `0` PSM violations | LibreLane OpenROAD PSM ([`20261212-021625-420f513`](verification/records/librelane-pdn-bridge/records/20261212-021625-420f513.md)) |
| **Physical sign-off (DRC / LVS / Antenna)** | **`0` foundry KLayout SG13CMOS5L DRC** (`precheck`), **`0` Netgen LVS**, **`0` `klt lvs` post-route**, **`0` Antenna**, **`0` TritonRoute DRC** *(note: `klt drc`'s own deck reports `17,936 = 4 × 4,484` `nwell` findings confined 100% inside the 4 unmodified foundry SRAM macros; `0` in user logic, routing, or owl artwork — [DR 0023](spec/decision-records/0023-sram-macro-nwell-drc-findings.md))* | Tiny Tapeout `precheck` + LibreLane + `klt 0.10.0` ([`20261212-021600-420f513`](verification/records/librelane-gds-signoff-check/records/20261212-021600-420f513.md)) |

---

## Verified 15-Protocol Catalog & 4-Engine Concurrency Workloads

Every protocol below runs as pure firmware on the frozen 16-opcode ISA (`rtl/protocol_core.v` untouched since [DR 0017](spec/decision-records/0017-submission-isa-freeze.md)'s freeze commit `e74d2b656de3`) and is graded waveform-by-waveform against an independent Python reference model with negative controls:

| # | Protocol | Firmware Image(s) | Words (`/256`) | Nominal Rate / Window (`@ 50 MHz`) | Independent Oracle | Verification Coverage |
|---:|---|---|---:|---|---|---|
| 1 | **UART 8N1 TX** | `uart_tx.asm`, `uart_tx_115200.asm`, `uart_tx_9600.asm` | `34–177` | `1 Mbaud`, `115.2 kbaud`, `9600 baud` (`0.003%` worst SDF drift vs `2%` bound) | `reference_models/uart.py` | RTL, Seeded Random, GL, **3-Corner 4-State SDF**, SPICE |
| 2 | **UART 8N1 RX** | `uart_rx.asm`, `uart_rx_115200.asm`, `uart_rx_9600.asm` | `132–168` | `1 Mbaud`, `115.2 kbaud`, `9600 baud` (`±2%` sender skew, `0 ps` cumulative drift) | `reference_models/uart.py` | RTL, Seeded Random, GL, **3-Corner 4-State SDF**, HIL |
| 3 | **SPI Controller (Modes 0–3 + Burst)** | `spi_mode0.asm`, `spi_mode1.asm`, `spi_mode2.asm`, `spi_mode3.asm`, `spi_mode0_burst3.asm` | `113–142` | `12.5 MHz` (`f_clk/4`) TX ceiling; `5.0 MHz` (`f_clk/10`) full-duplex RX-retaining | `reference_models/spi.py` + `spi_mosi_timing.py` | RTL, Seeded Random, GL, **3-Corner 4-State SDF**, SPICE, HIL |
| 4 | **I²C Controller (Std + Fast + Sr/Stretch)** | `i2c_std.asm`, `i2c_fast.asm`, `i2c_std_sr.asm`, `i2c_std_sr_poll.asm`, `i2c_fast_sr.asm`, `i2c_fast_sr_poll.asm` | `152–245` | Fixed-count clocks use 500 cycles (100 kHz Standard) or 125 cycles (400 kHz Fast). With ideal pull-ups and no stretching, polling takes 502 cycles (Standard) or 127 (Fast). Finite rise time or clock stretching can extend either period. | `reference_models/i2c.py` (UM10204 Rev. 7 Table 11) | RTL, Bounded Formal ACK, Random, GL, **3-Corner SDF**, SPICE, HIL |
| 5 | **WS2812B RGB LED TX** *(Row 13 primary)* | `ws2812.asm` | `60` | `800 kbit/s` (`T0H 400 ns`, `T1H 800 ns`, `±150 ns` window) | `reference_models/ws2812.py` | RTL, GL, **3-Corner 4-State SDF**, SPICE, HIL |
| 6 | **PS/2 Device (Bidirectional Open-Drain)** *(Row 13 stretch)* | `ps2_device.asm` | `213` | `12.5 kHz` device-generated open-drain CLK, host inhibit & request-to-send | `reference_models/ps2.py` | RTL, GL, **3-Corner 4-State SDF**, SPICE |
| 7 | **ARM SWD Debug Probe** *(Row 13 post-freeze)* | `swd_probe.asm` | `256` | Table-driven 5-transaction DP/MEM-AP `0xCAFEF00D` read w/ turnaround & parity | `reference_models/swd.py` (`MemAp`) | RTL, **3-Corner 4-State SDF**, SPICE |
| 8 | **Low-Speed USB 1.1 Packet TX** *(DR 0015 P1+P2)* | `usb_ls_tx.asm` | `247` | `1.515 Mbit/s` (`33` cyc/bit, `+1.01%`), `CRC-5`/`CRC-16` + `NRZI` + bit-stuffing | `reference_models/usb_ls.py` | RTL, **3-Corner 4-State SDF**, SPICE differential crossover |
| 9 | **CAN 2.0A Frame TX** *(P1 CRC-15 + P2 stuff)* | `can_2a.asm` | `253` | `1 Mbit/s` (`50` cyc/bit), `CRC-15` (`0x4599`) + 5-equal-bit dynamic stuffing | `reference_models/can_2a.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 10 | **1-Wire Controller (Open-Drain)** *(P1 CRC-8)* | `onewire_master.asm` | `252` | Reset/presence + ROM command + `CRC-8/MAXIM` (`0x31` reflected) | `reference_models/onewire.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 11 | **Modbus RTU Frame TX** *(P1 CRC-16)* | `modbus_rtu.asm` | `236` | `1 Mbaud` 8N1 + hardware-assisted `CRC-16/MODBUS` (`0x8005` reflected) + `3.5T` gap | `reference_models/modbus_rtu.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 12 | **DMX512 Lighting Controller TX** | `dmx512_tx.asm` | `90` | `250 kbaud` 8N2 (`200` cyc/bit) with `≥ 88 µs` BREAK and `≥ 8 µs` MAB | `reference_models/dmx512.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 13 | **DALI Forward Frame TX (Manchester)** | `dali_master.asm` | `230` | `1200 bit/s` IEEE Manchester (`416.67 µs` half-bit) + 2-stop-bit idle | `reference_models/dali.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 14 | **MIDI 1.0 Serial TX** | `midi_tx.asm` | `108` | `31.25 kbaud` (`1,600` cyc/bit = `0.000%` quantization error at 50 MHz) | `reference_models/midi.py` | RTL, **3-Corner 4-State SDF**, SPICE |
| 15 | **NEC Infrared TX & Demodulated RX** + **I²S Audio TX** | `nec_ir.asm`, `nec_ir_rx.asm`, `i2s_tx.asm` | `139–256` | `38 kHz` carrier burst TX + envelope RX decoder; `1.5625 MHz` stereo 16-bit I²S | `reference_models/{nec_ir,i2s}.py` | RTL, **3-Corner 4-State SDF**, SPICE |

*(Count convention: NEC IR TX/RX share one protocol family alongside I²S TX for **15 distinct protocol families** across **20 single-engine protocol `.asm` programs**, plus `boot/boot_rom.asm`, `demo_roundtrip.asm`, and **3 multi-engine concurrent workloads**.)*

### Four-Engine Concurrent Workloads ([DR 0027](spec/decision-records/0027-multi-engine-8x4-architecture.md))

At reset, Engine 0 owns all pins (`PIN_UO_MASK = PIN_UIO_MASK = 0xFF`) and Engines 1–3 are halted with `0x00` masks. Through control registers `0x1A..0x1F` (`ENG_CTRL`, `PIN_UO_MASK`, `PIN_UIO_MASK`, `MBOX_DATA`, `MBOX_STATUS`, `SEC_PM_LO`), firmware partitions pins disjointly and exchanges single-cycle bytes across engines:

1. **Live Zero-Jitter Multi-Protocol Bridge (`multi_bridge_e{0,1,2}.asm`)**: Engine 0 receives asynchronous UART commands on `ui_in[1]` and forwards decoded bytes via `MBOX_DATA` to Engine 1, which bursts SPI Mode 0 frames on `uio[3:0]` while Engine 2 simultaneously streams continuous 800 kHz WS2812B GRB pulses on `uo_out[2]` with **0 cycles of cross-engine jitter** (verified at RTL, Digital Twin HIL, Icepi Zero FPGA twin, and 3-corner 4-state SDF GLS).
2. **Single-Die Controller + Target Loopback (`multi_loopback_e{0..3}.asm`)**: Engine 0 (SPI Controller) ↔ Engine 1 (SPI Target) and Engine 2 (I²C Controller) ↔ Engine 3 (I²C Target) execute full-duplex and open-drain ACK transactions concurrently on one die.
3. **Quad-Engine Worst-Case Switching & Contention-Free Torture (`multi_quad_torture.asm`)**: All four engines execute simultaneously across disjoint output/open-drain masks at all three SDF corners with zero bus contention and zero X/Z corruption.

---

## Multi-Layer Verification & Silicon Assurance

1. **8-Layer Silicon-to-Host Formal Spine ([`docs/formal-verification.md`](docs/formal-verification.md), `python3 formal/verify_spine.py`)**:
   - **Lean 4 Mechanized Proofs (`109` theorems, `0 sorry`, `0` custom axioms)**: 16-opcode ISA & control-space operational semantics, static cycle-table equivalence over all committed `.asm` basic blocks, GF(2) polynomial division isomorphism for P1 CRC + P2 NRZI/bit-stuffing invertibility, UART boot-ROM count-complement + CRC-16 safety, open-drain `UIO_OD` glitch freedom under arbitrary path skew, and **4-engine timing non-interference + pairwise-disjoint pin ownership**.
   - **Unbounded Hardware Model Checking & Post-PnR Equivalence (`Yosys` + `Z3` + `rIC3` + `ABC pdr`)**: Unbounded proofs of `no_data_dependent_latency` across the full 256-word SRAM address space, mid-run reset, and 4,097-edge `MODE=1` serial shift-in; unbounded `pin_write_latency` (`clk2fflogic`); unbounded 4-engine crossbar disjointness & non-interference on the real `tt_um_2amlogic_protocol_emulator` RTL; **47/47 miter equivalence assertions** against the post-PnR gate-level netlist (`49f333b3…`); and **21/21 synthetic RTL/firmware mutant kills**.
2. **6-Track Post-PnR & Transistor-Level Silicon Assurance ([`docs/silicon-assurance-audit.md`](docs/silicon-assurance-audit.md))**:
   - **4-State (`0/1/X/Z`) 3-Corner SDF GLS (`140/140` checks PASS)**: Exercises all 15 protocol families, all 3 multi-engine concurrent workloads, all 4 boot modes, and 10 full-period (`0.0..19.8 ns`) + 5 SDC-relative (`-3..+3 ns`) swept asynchronous `rst_n` release offsets across `nom_slow_1p08V_125C`, `nom_typ_1p20V_25C`, and `nom_fast_1p32V_m40C`.
   - **Transistor-Level `ngspice-47` PSP103 Pad & Pmod Audit (`docs/data/spice_pad_audit.json`)**: Simulates full foundry `sg13cmos5l_io` CMOS/open-drain pad circuits (`1.2 V` core / `3.3 V` I/O) with package parasitics and external Pmod loads across PVT corners (`I²C` `4.7 kΩ` / `2.2 kΩ` pull-ups up to `400 pF`, `12.5 MHz` SPI push-pull slew `t_r = 0.728..1.258 ns`, and `ttihp27a` `30 mA` `33 Ω` `USB-LS` differential crossover `V_CRS = 1.469..1.815 V` inside `[1.30, 2.00] V`).
3. **Zero-Mock Digital Twin HIL & Icepi Zero ECP5 FPGA Hardware Twin**:
   - [`docs/digital-twin-hil.md`](docs/digital-twin-hil.md) (`scripts/run_digital_twin_hil.py`): Co-simulates the Tiny Tapeout demo-board RP2040 host, multi-slot QSPI flash image (`mkflash.py`), and external protocol endpoints hot-swapping 6 single- and multi-engine workloads across resets on the unmodified top RTL.
   - [`fpga/icepi_zero/README.md`](fpga/icepi_zero/README.md) (`.github/workflows/fpga.yaml`): Synthesizes, places, routes, and packs the unmodified `tt_um_2amlogic_protocol_emulator` top onto a Lattice ECP5 (`LFE5U-25F-6BG256C`) bitstream (`icepi_zero.bit`) closing at **`52.98 MHz`** (`+1.123 ns` slack vs. `50.0 MHz`, `8,092` `TRELLIS_COMB` / `33.32%`, `11` `DP16KD`, `0` latches) with USB-UART host bridge (`scripts/run_icepi_zero.py`) for live bench capture or `--sim-loopback`.

---

## Target specification

- **All 14 target-spec rows and all 23 active decision records are ratified by two-key (`RATIFY-KEY`) review** ([`spec/target-spec.md`](spec/target-spec.md), [`docs/ratification-gate.md`](docs/ratification-gate.md)):
  - **First act (PR #242, [DR 0009](spec/decision-records/0009-two-key-ratification-act.md))**: Bound rows 1–12 and DRs 0001–0004 (after [DR 0006](spec/decision-records/0006-two-key-ratification-never-ran.md) caught and withdrew an unreviewed early claim and PR #84 was properly refused by both keys).
  - **8×4 & 4-Engine acts (PR #483 / [DR 0026](spec/decision-records/0026-adopt-8x4-allocation.md); PR #826 / [DR 0027](spec/decision-records/0027-multi-engine-8x4-architecture.md))**: Bound the final `8×4` `ttihp27a` die allocation and the zero-`protocol_core.v`-touch 4-engine concurrent architecture.
  - **Batch-2 act ([DR 0028](spec/decision-records/0028-second-two-key-ratification-act.md), [`spec/ratification-batch-2.md`](spec/ratification-batch-2.md))**: Bound target-spec rows 13–14 (plus row 6's DR 0013 clause) and DRs `0005, 0007, 0008, 0010, 0012–0018, 0020–0025`. Only baseline arithmetic worksheet [DR 0011](spec/decision-records/0011-stretch-protocols-feasibility.md) stays `Proposed`, explicitly deferred past `2027-01-18` per [DR 0015](spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md).
- **Honest pre-silicon boundary**: Nothing has been fabricated on silicon yet (shuttle tape-out is March 2027). Ratifying a target binds the bar; it never marks a row met by fiat ([`spec/gap-to-submission.md`](spec/gap-to-submission.md), [`measurements/characterization.md`](measurements/characterization.md)). In Icarus SDF GLS, foundry SRAM macros execute in `FUNCTIONAL` mode (their internal timing arcs are verified by 3-corner post-route OpenSTA) and simulator `$setuphold` checks are dropped by Icarus (`partial: true`). Reproducing PDK-backed `klt` records uses **`IHP-Open-PDK e73adb4045731ddec21634146d536380057f6a26`** (matching `ttihp27a`, 118 commits ahead of `klayout-tools`'s `f7bca32694fe` fetch-script pin; earlier 2×2 historical records used `2bbec755dc67` or `607e18d4` — see [`docs/environment.md`](docs/environment.md)).

---

## Reproducing the results

Every committed evidence record under [`verification/records/`](verification/records/) is indexed with its exact cold-start reproduction command in [`manifests/evidence/testbenches.txt`](manifests/evidence/testbenches.txt), and tool/PDK setup (`./scripts/setup-env.sh`, Icarus Verilog 13.0, OSS CAD Suite, `ngspice`, and `IHP-Open-PDK e73adb4045731ddec21634146d536380057f6a26`) is documented in [`docs/environment.md`](docs/environment.md).

---

## Repository Layout

```text
src/            Tiny Tapeout top wrapper, 4-engine crossbar/mailbox & LibreLane config/PDN
rtl/            Frozen 16-opcode ISA core, engine shim, banked SRAM program memory & boot ROM
art/            Precheck-clean passive Metal2/Metal3 2AM Owl + Waveform silicon artwork macro
firmware/       Python assembler, flash image builder, 23 .asm programs & static cycle tables
formal/         Lean 4 mechanized proofs (109 theorems, 0 sorry), SMT/IC3/LEC harnesses & runner
fpga/           Lattice ECP5 (Icepi Zero LFE5U-25F) 50 MHz synthesis/PnR flow & USB-UART bridge
spec/           Ratified target specification, ISA freeze manifest & Decision Records 0001–0028
verification/   cocotb testbenches, 15 independent reference models & append-only evidence trail
flow/           klt Yosys/OpenROAD synthesis, post-route STA, die-area, ERC & 3-corner SDF runners
manifests/      klt signoff T1 block manifest, brokered artifact manifests & evidence inventories
measurements/   Generated pre-silicon characterization report (silicon bench slot post-tape-out)
docs/           Tiny Tapeout datasheet (info.md), judge submission package & assurance audits
```

## License

Apache License 2.0 — see [LICENSE](LICENSE).
